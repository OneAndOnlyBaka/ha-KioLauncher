# SPDX-License-Identifier: GPL-3.0-or-later
"""The intercom of the house: whom each tablet may call and when, and the doors."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from . import messages, quiet
from .const import OPT_EVERYBODY, OPT_INTERCOM, OPT_RING_TIME, SUB_DOOR
from .exchange import ALL, Commands, Exchange, group_id, party_id
from .tablet import Tablet, now_ms
from .templates import chosen, span
from .words import word

if TYPE_CHECKING:
    from .house import House

RING_TIME = 45
# What a tablet takes at most.
_TARGETS = 12
# A lock needs a moment.
_CONFIRM_WITHIN = 10
_OPEN = ("on", "open", "opening", "unlocked")
# The longest conversation, and a little more.
_KEEP = 3700
# Seconds within which a door that rings again is the same ring.
_SAME_RING = 3


@dataclass(eq=False)
class Ring:
    """A door that rings, or that somebody speaks with."""

    id: str
    door: ConfigSubentry
    command: dict[str, Any]
    where: set[Tablet]
    talking: set[Tablet] = field(default_factory=set)
    answered: bool = False
    # Somebody chose the tablets, so the others have not heard it.
    aimed: bool = False
    # Other tablets are still to ring.
    more_due: bool = False
    begun: float = field(default_factory=monotonic)
    # When somebody pushed first, however often they have pushed again since.
    first: float = field(default_factory=monotonic)
    stops: list[CALLBACK_TYPE] = field(default_factory=list)


type DoorEar = Callable[[str, str, dict[str, Any]], None]


def door_key(subentry_id: str) -> str:
    """Return what a door is called in the id of a ring, so that a button counts after a restart as well."""
    return "d" + sha256(subentry_id.encode()).hexdigest()[:8]


class Intercom:
    """Knows who may reach whom just now."""

    def __init__(self, house: House) -> None:
        """Listen to the tablets."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._told: dict[Tablet, list[dict[str, str]]] = {}
        self._rings: dict[str, Ring] = {}
        self._ears: list[DoorEar] = []
        # For which door a tablet shows cameras while the telephone rings.
        self._shown: dict[Tablet, str] = {}
        house.listen("intercom", self._on_event)
        house.listen("signal", self._on_signal)
        house.listen("online", self._on_online)
        house.listen("signed_call", self._on_phone)
        house.listen("signed_caller", self._on_phone)
        house.on_change(self._on_change)
        async_track_time_interval(self.hass, self._on_minute, timedelta(minutes=1))

    # Who and when

    @staticmethod
    def takes_part(tablet: Tablet) -> bool:
        """Return whether somebody wants the intercom on this tablet."""
        return bool((tablet.entry.options.get(OPT_INTERCOM) or {}).get("on"))

    def _holds(self, tablet: Tablet, what: str) -> bool:
        def state(entity_id: str) -> str | None:
            return found.state if (found := self.hass.states.get(entity_id)) else None

        rule = (tablet.entry.options.get(OPT_INTERCOM) or {}).get(what)
        return self.takes_part(tablet) and quiet.holds(rule, dt_util.now(), state, quiet.ALWAYS)

    def _name(self, tablet: Tablet) -> str:
        own = (tablet.entry.options.get(OPT_INTERCOM) or {}).get("name")
        return str(own or tablet.area_name or tablet.name)[:60]

    def _parties(self) -> dict[str, Tablet]:
        return {party_id(tablet.topic): tablet for tablet in self._house.tablets.values() if self.takes_part(tablet)}

    def _may_call(self, caller: Tablet, called: Tablet) -> bool:
        if caller is called or not called.online or not self._holds(called, "reachable") or not self._holds(caller, "calls"):
            return False
        whom = (caller.entry.options.get(OPT_INTERCOM) or {}).get("whom")
        return not whom or called in chosen(self._house, whom)

    def _exchange(self) -> Exchange:
        parties = self._parties()
        groups = {
            group_id(ident): {party_id(tablet.topic) for tablet in self._house.members(ident)} for ident in self._house.groups()
        }
        shared = [door for door in self.doors().values() if door.data.get("bring_in") and door.data.get("camera")]
        entry = self._house.entry
        return Exchange(
            {ident: self._name(tablet) for ident, tablet in parties.items()},
            groups | {ALL: set(parties)},
            {door.data["camera"]: door.title for door in shared},
            int((entry.options if entry else {}).get(OPT_RING_TIME, RING_TIME)),
            lambda caller, called: self._may_call(parties[caller], parties[called]),
        )

    def targets(self, tablet: Tablet) -> list[dict[str, str]]:
        """Return whom a tablet can call now. Who cannot be reached is not on the list."""
        free = {ident: other for ident, other in self._parties().items() if self._may_call(tablet, other)}
        listed = [{"id": ident, "name": self._name(other)} for ident, other in free.items()]
        listed.sort(key=lambda target: target["name"].casefold())
        several = []
        for ident, group in self._house.groups().items():
            if len([member for member in self._house.members(ident) if member in free.values()]) > 1:
                several.append({"id": group_id(ident), "name": group.title[:60]})
        everybody = (self._house.entry.options if self._house.entry else {}).get(OPT_EVERYBODY)
        name = word(self.hass, "everybody") if everybody is None else everybody
        if len(free) > 1 and name:
            several.append({"id": ALL, "name": name[:60]})
        return listed[: _TARGETS - len(several[:_TARGETS])] + several[:_TARGETS]

    @callback
    def _on_change(self) -> None:
        for tablet in [*self._told]:
            if tablet not in self._house.tablets.values():
                del self._told[tablet]
        for tablet in self._house.tablets.values():
            if not tablet.online:
                continue
            # One that never took part may still be looked after by the blueprint of the launcher.
            if not self.takes_part(tablet) and not self._told.get(tablet):
                continue
            if (targets := self.targets(tablet)) != self._told.get(tablet):
                self._told[tablet] = targets
                self._send([(tablet, {"command": "targets", "targets": targets})])

    async def _on_minute(self, now: datetime) -> None:
        self._on_change()

    @callback
    def _on_online(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self._told.pop(tablet, None)
        self._on_change()

    def _send(self, commands: Iterable[tuple[Tablet, dict[str, Any]]]) -> None:
        async def send(pairs: list[tuple[Tablet, dict[str, Any]]]) -> None:
            for tablet, command in pairs:
                await tablet.send("intercom/command", command)

        # One after the other: an offer must not overtake its ring.
        self.hass.async_create_task(send(list(commands)))

    # Between tablets

    def _pass_on(self, commands: Commands) -> None:
        parties = self._parties()
        self._send((parties[ident], command) for ident, command in commands if ident in parties)

    @callback
    def _on_signal(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        if self.takes_part(tablet):
            self._pass_on(self._exchange().signal(party_id(tablet.topic), fields))

    @callback
    def _on_event(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        first, _, rest = str(fields.get("id", "")).partition(".")
        door = next((door for door in self.doors().values() if door_key(door.subentry_id) == first), None)
        if door and rest:
            self._at_door(door, tablet, fields)
        elif self.takes_part(tablet):
            self._pass_on(self._exchange().event(party_id(tablet.topic), fields))

    # Doors

    @callback
    def doors(self) -> dict[str, ConfigSubentry]:
        """Return the doors somebody has added."""
        entry: ConfigEntry | None = self._house.entry
        return {ident: part for ident, part in (entry.subentries if entry else {}).items() if part.subentry_type == SUB_DOOR}

    @callback
    def on_door(self, ear: DoorEar) -> CALLBACK_TYPE:
        """Hear of what happens at the doors: the door, what it is and more about it."""
        self._ears.append(ear)
        return lambda: self._ears.remove(ear)

    @callback
    def _tell(self, door: ConfigSubentry, what: str, tablet: Tablet | None = None, **more: Any) -> None:
        for ear in list(self._ears):
            ear(door.subentry_id, what, {"tablet": tablet} | more)

    def _may_ring(self, tablet: Tablet) -> bool:
        return tablet.online and self._holds(tablet, "doors")

    async def ring(self, door: ConfigSubentry, tablets: Iterable[Tablet] | None = None) -> list[Tablet]:
        """Ring at the tablets of a door, or at these. Returns where it rings."""
        data = door.data
        # An automation that rings when the bell of this very door says so would never end.
        rings = (ring for ring in self._rings.values() if ring.door.subentry_id == door.subentry_id and not ring.aimed)
        before = next((ring for ring in rings if not ring.answered), None) if tablets is None else None
        if before and monotonic() - before.begun < _SAME_RING:
            return list(before.where)
        wanted = chosen(self._house, data.get("tablets", ())) if tablets is None else tablets
        if before:
            # Somebody pushed again: the same call rings on, instead of a second one beside it.
            self._close(before)
            wanted = {*wanted, *before.where}
        where = [tablet for tablet in wanted if self._may_ring(tablet)]
        timeout = int(data.get("ring_time", RING_TIME))
        ident = before.id if before else f"{door_key(door.subentry_id)}.{now_ms()}"
        command: dict[str, Any] = {
            "command": "ring", "id": ident, "name": door.title[:60], "timeout": timeout,
            "actions": [{"id": f"b{number}", "label": label} for number, label in enumerate(data.get("buttons", ()), 1)],
            "media": messages.pictures(data.get("cameras")),
        }
        if camera := data.get("camera"):
            command["camera"] = camera
        ring = self._rings[ident] = Ring(ident, door, command, set(where), aimed=tablets is not None)
        if before:
            ring.first = before.first
        for tablet in where:
            await tablet.send("intercom/command", command)
        self._tell(door, "ring")
        after = messages.seconds(span(data.get("more_after")) or 0) if data.get("more_tablets") and tablets is None else 0
        if 0 < after < timeout - 5 or (after and not where):
            ring.more_due = True
            # Counted from the first push, or an impatient visitor keeps the others from ringing.
            waited = monotonic() - ring.first if before else 0
            delay = max(0, after - waited) if where else 0

            async def more(now: datetime) -> None:
                ring.more_due = False
                await self._ring_more(ring, max(10, int(timeout - delay)))

            ring.stops.append(async_call_later(self.hass, delay, more))

        @callback
        def nobody(now: datetime) -> None:
            if not ring.answered:
                self._tell(door, "unanswered")
                self._close(ring)

        ring.stops.append(async_call_later(self.hass, timeout + 2, nobody))
        return where

    async def _ring_more(self, ring: Ring, seconds: int) -> None:
        if ring.answered or ring.id not in self._rings:
            return
        for tablet in chosen(self._house, ring.door.data["more_tablets"]):
            if tablet not in ring.where and self._may_ring(tablet):
                ring.where.add(tablet)
                await tablet.send("intercom/command", ring.command | {"timeout": seconds})

    @callback
    def _close(self, ring: Ring) -> None:
        self._rings.pop(ring.id, None)
        for stop in ring.stops:
            stop()

    def _where(self, door: ConfigSubentry) -> set[Tablet]:
        """Return all tablets a door may ever ring at."""
        more = chosen(self._house, door.data["more_tablets"]) if door.data.get("more_tablets") else []
        return {*chosen(self._house, door.data.get("tablets", ())), *more}

    @callback
    def _at_door(self, door: ConfigSubentry, tablet: Tablet, fields: dict[str, Any]) -> None:
        ident, kind = str(fields["id"]), fields.get("event_type")
        ring = self._rings.get(ident)
        where = ring.where if ring else self._where(door)
        if tablet not in where:
            return
        if kind == "action":
            labels = list(door.data.get("buttons", ()))
            number = str(fields.get("action", ""))[1:]
            if number.isdecimal() and 0 < int(number) <= len(labels):
                self._tell(door, "button", tablet, button=int(number), label=labels[int(number) - 1])
                if number == "1" and (entity := door.data.get("confirm")):
                    self._confirm(tablet, ident, entity)
        elif kind == "answered":
            self._send((other, {"command": "end", "id": ident, "reason": "taken"}) for other in where - {tablet})
            if ring:
                ring.answered = True
                ring.talking.add(tablet)
                for stop in ring.stops:
                    stop()
                ring.stops = [async_call_later(self.hass, _KEEP, callback(lambda now: self._close(ring)))]
            self._tell(door, "answered", tablet)
        elif kind == "ended":
            self._tell(door, "failed" if fields.get("reason") == "failed" else "ended", tablet)
            if ring:
                ring.talking.discard(tablet)
                if not ring.talking:
                    self._close(ring)
        elif kind in ("declined", "busy") and ring and not ring.answered:
            ring.where.discard(tablet)
            if not ring.where and not ring.more_due:
                self._tell(door, "unanswered")
                self._close(ring)

    def _confirm(self, tablet: Tablet, ident: str, entity_id: str) -> None:
        """Say on the card of the door whether it has really opened."""
        stops: list[CALLBACK_TYPE] = []

        def is_open() -> bool:
            return (state := self.hass.states.get(entity_id)) is not None and state.state in _OPEN

        @callback
        def done(opened: bool) -> None:
            for stop in stops:
                stop()
            text = word(self.hass, "opened" if opened else "not_opened")
            self._send([(tablet, {"command": "note", "id": ident, "text": text})])

        @callback
        def changed(event: Event[Any]) -> None:
            if is_open():
                done(True)

        if is_open():
            done(True)
            return
        stops.append(async_track_state_change_event(self.hass, [entity_id], changed))
        stops.append(async_call_later(self.hass, _CONFIRM_WITHIN, callback(lambda now: done(False))))

    # Doors at the telephone system

    @callback
    def _on_phone(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        """Show the cameras of a door that rings by telephone. The one set at the tablet comes first anyway."""
        phase, caller = tablet.signed.get("call"), tablet.signed.get("caller", "").strip().casefold()
        if phase in (None, "", "idle"):
            if door_id := self._shown.pop(tablet, None):
                tablet.tell("notify", {"id": door_id, "message": ""})
            return
        if phase != "ringing" or not caller or tablet in self._shown:
            return
        for door in self.doors().values():
            if caller not in [str(number).strip().casefold() for number in door.data.get("sip", ())]:
                continue
            cameras = [camera for camera in (door.data.get("camera"), *door.data.get("cameras", ())) if camera]
            if cameras:
                ident = self._shown[tablet] = f"{door_key(door.subentry_id)}.phone"
                card = {"id": ident, "title": door.title, "message": "", "media": messages.pictures(cameras), "call": "only"}
                tablet.tell("notify", card | {"wake": False})
            self._tell(door, "ring")
            return
