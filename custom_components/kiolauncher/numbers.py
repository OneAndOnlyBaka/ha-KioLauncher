# SPDX-License-Identifier: GPL-3.0-or-later
"""The directory of the house: who has which number at the telephone system.

Numbers are only ever proposed. A tablet takes them after somebody there has accepted them, for a familiar name with
another number is easily called. Codes that open a door are never part of it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Any, TypedDict

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import DOMAIN, OPT_DIRECTORY, OPT_SIP_NUMBER, SUB_PHONE
from .tablet import Tablet
from .templates import chosen

if TYPE_CHECKING:
    from .house import House

# What a tablet takes at most.
_TARGETS = 8
_DOORS = 6
_NAME = 40
# Several changes in a row make one question at the tablet.
_SETTLE = timedelta(seconds=5)
_NUMBER = re.compile(r"[A-Za-z0-9+*#_.-]{1,64}")


class _Asked(TypedDict):
    what: str
    result: str | None


def is_number(text: str) -> bool:
    """Return whether this can be called. Stricter than the tablet, which also takes whole SIP addresses."""
    return _NUMBER.fullmatch(text) is not None


def doors_of(config: dict[str, Any]) -> dict[int, dict[str, str]]:
    """Return the doors at the telephone system as a tablet has them, by their places."""
    found = {1: {name: str(config.get(f"sip_door_{name}") or "") for name in ("name", "number", "call")}}
    for door in config.get("sip_more_doors") or []:
        if isinstance(door, dict) and door.get("slot") in range(2, _DOORS + 1):
            found[door["slot"]] = {name: str(door.get(name) or "") for name in ("name", "number", "call")}
    return {slot: door for slot, door in found.items() if any(door.values())}


def missing(config: dict[str, Any], targets: list[str], doors: dict[str, str]) -> dict[str, Any]:
    """Return what a tablet would have to change to have these; nothing if it has them all.

    `doors` are names by number. What a tablet has besides is left alone. Numbers it seems to have are never said back to
    it: what it reports of its settings is not signed, and with our signature somebody else's number would look like ours.
    """
    wanted: dict[str, Any] = {}
    if targets and targets != config.get("sip_targets"):
        wanted["targets"] = targets
    known, changes = doors_of(config), []
    free = [slot for slot in range(1, _DOORS + 1) if slot not in known]
    for number, name in doors.items():
        slot = next((slot for slot, door in known.items() if number in (door["number"], door["call"])), None)
        if slot is not None:
            if known[slot]["name"] != name:
                changes.append({"slot": slot, "name": name})
        elif free:
            changes.append({"slot": free.pop(0), "name": name, "number": number, "call": ""})
    return wanted | ({"doors": changes} if changes else {})


class Directory:
    """Proposes numbers to the tablets that want them."""

    def __init__(self, house: House) -> None:
        """Listen to what becomes of them."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._store: Store[dict[str, _Asked]] = Store(self.hass, 1, f"{DOMAIN}.numbers")
        self._asked: dict[str, _Asked] | None = None
        self._due = False
        # Came back a moment ago, and so has forgotten what it was asked.
        self._back: set[str] = set()
        house.listen("numbers", self._on_result)
        house.listen("config", self._on_tablet)
        house.listen("online", self._on_online)

    def entries(self) -> dict[str, tuple[str, str]]:
        """Return name and number of everybody in the directory, by the entry or subentry they come from."""
        house, found = self._house, {}
        for tablet in house.tablets.values():
            if number := tablet.entry.options.get(OPT_SIP_NUMBER):
                found[tablet.entry.entry_id] = (tablet.area_name or tablet.name, number)
        for ident, part in (house.entry.subentries if house.entry else {}).items():
            if part.subentry_type == SUB_PHONE:
                found[ident] = (part.title, part.data["number"])
        return found

    def wanted(self, tablet: Tablet) -> dict[str, Any]:
        """Return what there is to propose to a tablet."""
        choice = tablet.entry.options.get(OPT_DIRECTORY) or {}
        if not choice.get("on") or "sip_targets" not in tablet.config:
            return {}
        who = choice.get("who")
        own = tablet.entry.entry_id
        names = sorted(
            {f"{name.replace('=', ' ')[:_NAME]}={number}" for ident, (name, number) in self.entries().items()
             if ident != own and (not who or ident in who)},
            key=str.casefold,
        )
        doors = {}
        for door in self._house.intercom.doors().values():
            numbers = [number for number in door.data.get("sip", ()) if number.isdecimal()]
            if numbers and tablet in chosen(self._house, door.data.get("tablets", ())):
                doors[numbers[0]] = door.title[:_NAME]
        return missing(tablet.config, names[:_TARGETS], doors)

    @callback
    def _on_tablet(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self.look()

    @callback
    def _on_online(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self._back.add(tablet.id)
        self.look()

    @callback
    def look(self) -> None:
        """Propose what has changed, in a moment."""
        if not self._due:
            self._due = True
            async_call_later(self.hass, _SETTLE, self.propose)

    async def propose(self, now: datetime | None = None) -> None:
        """Ask at each tablet that lacks something. What somebody has refused is not asked again until it changes."""
        self._due = False
        if self._asked is None:
            self._asked = await self._store.async_load() or {}
        for tablet in list(self._house.tablets.values()):
            if not tablet.online or not (wanted := self.wanted(tablet)):
                continue
            what = sha256(repr(wanted).encode()).hexdigest()[:16]
            asked = self._asked.get(tablet.id)
            # Without an answer it is asked again once the tablet comes back: a proposal does not survive a restart there.
            if asked and asked["what"] == what and (asked["result"] is not None or tablet.id not in self._back):
                continue
            self._back.discard(tablet.id)
            self._asked[tablet.id] = {"what": what, "result": None}
            await tablet.send("numbers/propose", {"id": f"directory-{what}", **wanted})
        self._store.async_delay_save(lambda: self._asked or {}, 1)

    @callback
    def _on_result(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        asked = (self._asked or {}).get(tablet.id)
        if asked and fields.get("id") == f"directory-{asked['what']}":
            asked["result"] = str(fields.get("result"))
            self._store.async_delay_save(lambda: self._asked or {}, 1)
