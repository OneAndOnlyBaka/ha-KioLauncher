# SPDX-License-Identifier: GPL-3.0-or-later
"""Timers that are also shown on other tablets, and can be held or ended there.

Each tablet counts down and rings by itself. A timer on another tablet is a copy under a name made from the original, so
that it is known as one also after a restart of Home Assistant.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
from math import ceil
from time import monotonic
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .const import OPT_TIMERS_ON
from .tablet import Tablet

if TYPE_CHECKING:
    from .house import House

COPY = "copy_"
_NAME = 40
# What the others are told when this has happened on one.
_ORDERS = {"paused": "pause", "resumed": "resume", "cancelled": "cancel", "stopped": "cancel", "extended": "set"}
_SETTLE = timedelta(milliseconds=500)
# For so long a tablet may take to show a copy it was told of.
_PATIENCE = 15.0


class _Original(NamedTuple):
    tablet: str
    timer: str


def copy_id(tablet_id: str, timer: str) -> str:
    """Return the name of a copy."""
    return COPY + sha256(f"{tablet_id}/{timer}".encode()).hexdigest()[:12]


def seconds_left(timer: dict[str, Any], now: datetime) -> int:
    """Return how long a timer of the signed list still runs, at least a second."""
    if (ends := dt_util.parse_datetime(str(timer.get("ends_at", "")))) is not None:
        return max(1, ceil((ends - now).total_seconds()))
    left = 0
    for part in str(timer.get("remaining", "")).split(":"):
        left = left * 60 + (int(part) if part.isdecimal() else 0)
    return max(1, left)


class Timers:
    """Keeps the copies in step."""

    def __init__(self, house: House) -> None:
        """Listen to the tablets."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._originals: dict[str, _Original] = {}
        # When a copy was ordered; None once the tablet has shown it.
        self._copies: dict[tuple[str, str], float | None] = {}
        self._due = False
        house.listen("timers", self._on_list)
        house.listen("online", self._on_list)
        house.listen("timer", self._on_event)

    @callback
    def shown_on(self, tablet: Tablet) -> list[Tablet]:
        """Return the other tablets that show its timers."""
        chosen = self._house.pick(tablet.entry.options.get(OPT_TIMERS_ON) or [])
        return [other for other in chosen if other is not tablet]

    @callback
    def _on_list(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self.look()

    @callback
    def look(self) -> None:
        """Make and remove copies, in a moment."""
        if not self._due:
            self._due = True
            async_call_later(self.hass, _SETTLE, self._settle)

    @callback
    def _settle(self, now: datetime) -> None:
        self._due = False
        # Every copy there should be, by tablet. What belongs to a tablet that is away stays as it is.
        wanted: dict[str, set[str]] = {}
        unsure: set[str] = set()
        for tablet in self._house.tablets.values():
            others = self.shown_on(tablet)
            if not tablet.online or tablet.timers is None:
                unsure |= {other.entry.entry_id for other in others}
                continue
            for timer in tablet.timers:
                ident = str(timer.get("id"))
                if ident.startswith(COPY):
                    continue
                copy = copy_id(tablet.id, ident)
                self._originals[copy] = _Original(tablet.entry.entry_id, ident)
                for other in others:
                    wanted.setdefault(other.entry.entry_id, set()).add(copy)
                    self._keep(tablet, other, timer, copy)
        for who, tablet in self._house.tablets.items():
            self._clear(tablet, wanted.get(who, set()), who in unsure)

    @callback
    def _keep(self, tablet: Tablet, other: Tablet, timer: dict[str, Any], copy: str) -> None:
        if not other.online or other.timers is None:
            return
        key = (other.entry.entry_id, copy)
        if any(known.get("id") == copy for known in other.timers):
            self._copies[key] = None
            return
        ordered = self._copies.get(key, -_PATIENCE)
        if ordered is None:
            # It was there. Somebody has ended it while this tablet could not hear of it.
            self._copies.pop(key)
            tablet.tell("timer/command", {"command": "cancel", "id": timer["id"]})
            return
        # One that rings is not begun anew elsewhere.
        if timer.get("ringing") or monotonic() - ordered < _PATIENCE:
            return
        self._copies[key] = monotonic()
        name = str(timer.get("name") or "") or tablet.area_name or tablet.name
        other.tell("timer/set", {"id": copy, "name": name[:_NAME], "duration": seconds_left(timer, dt_util.utcnow())})
        if timer.get("paused"):
            other.tell("timer/command", {"command": "pause", "id": copy})

    @callback
    def _clear(self, tablet: Tablet, wanted: set[str], unsure: bool) -> None:
        who = tablet.entry.entry_id
        for timer in tablet.timers or ():
            ident = str(timer.get("id"))
            if not ident.startswith(COPY) or ident in wanted:
                continue
            original = self._originals.get(ident)
            owner = self._house.by_entry(original.tablet) if original else None
            # After a restart nobody knows whose it is, so it stays as long as it may belong to a tablet that is away.
            if (owner is not None and (not owner.online or owner.timers is None)) or (original is None and unsure):
                continue
            tablet.tell("timer/command", {"command": "cancel", "id": ident})
        for key in [key for key in self._copies if key[0] == who and key[1] not in wanted]:
            owner = self._house.by_entry(self._originals[key[1]].tablet) if key[1] in self._originals else None
            # What was ended while its tablet is away is still to be ended there.
            if owner is None or owner.online:
                self._copies.pop(key)

    @callback
    def _on_event(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        """Do on the others what was done on one."""
        kind, ident = fields.get("event_type"), str(fields.get("id"))
        order = _ORDERS.get(str(kind))
        if order is None:
            return
        original = self._originals.get(ident) if ident.startswith(COPY) else _Original(tablet.entry.entry_id, ident)
        if original is None or (owner := self._house.by_entry(original.tablet)) is None:
            return
        copy = copy_id(owner.id, original.timer)
        for other in {owner, *self.shown_on(owner)} - {tablet}:
            name = original.timer if other is owner else copy
            if not any(timer.get("id") == name for timer in other.timers or ()):
                continue
            if order == "set":
                self._extend(other, name, fields)
            else:
                # Ended for good, and no longer something to be missed.
                if order == "cancel":
                    self._copies.pop((other.entry.entry_id, copy), None)
                other.tell("timer/command", {"command": order, "id": name})
        if order == "cancel" and owner.online:
            self._copies.pop((tablet.entry.entry_id, copy), None)

    @callback
    def _extend(self, other: Tablet, ident: str, fields: dict[str, Any]) -> None:
        left = fields.get("left")
        known = next(timer for timer in other.timers or () if timer.get("id") == ident)
        if not isinstance(left, int):
            return
        other.tell("timer/set", {"id": ident, "name": str(known.get("name") or ""), "duration": max(1, ceil(left / 1000))})
        if known.get("paused"):
            other.tell("timer/command", {"command": "pause", "id": ident})
