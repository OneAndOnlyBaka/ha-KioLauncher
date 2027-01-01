# SPDX-License-Identifier: GPL-3.0-or-later
"""Alarms that are the same on several tablets.

Each tablet keeps the alarm itself and rings without us. Here is only decided which change was the last one and who
still lacks it. The time of a change comes from the tablet on which somebody made it. When in doubt an alarm rings once too
often: one that is missing counts as deleted only if a tablet says that somebody deleted it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from hashlib import sha256
from time import monotonic
from typing import TYPE_CHECKING, Any, TypedDict

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SUB_ALARM
from .tablet import Tablet, now_ms

if TYPE_CHECKING:
    from .house import House

# What is kept the same. The tone is a file of the tablet, and how loud the music gets depends on its room.
SHARED = ("name", "time", "enabled", "days", "date", "skip", "pause", "snooze_minutes", "insist", "music", "shuffle")
# What a tablet takes over once, with the alarm itself.
_AT_FIRST = ("music_volume",)
# Changes come in groups, and a tablet needs a moment to report what it was told.
_SETTLE = timedelta(seconds=1)
_AGAIN = 15.0
# While an alarm begins to ring it is left alone: the clocks of two tablets are not the same to the second.
_RINGING = 90.0
# For so long an alarm that begins to ring elsewhere, or a tablet that comes back, is told that somebody has got up.
_OVER = 120.0
_LONG_OVER = 900.0
# So far apart clocks may be: with more neither side takes the signatures of the other.
_CLOCKS = 60_000


class Record(TypedDict):
    """What an alarm is, and when it became so."""

    value: dict[str, Any] | None
    at: int
    deleted: bool


@dataclass
class Report:
    """What one tablet says of an alarm."""

    alarm: dict[str, Any] | None
    changed: int = 0
    deleted: bool = False


def shared(alarm: dict[str, Any], today: date, now: str) -> dict[str, Any]:
    """Return what is kept the same of an alarm, without what has passed: each tablet tidies that up at its own time."""
    value = {name: alarm.get(name) for name in SHARED}
    days = value["days"] = list(value["days"] or [])
    pause = value["pause"]
    moment = (today.isoformat(), now)
    if value["skip"] and (value["skip"], str(value["time"])) <= moment:
        value["skip"] = None
    if not days or (pause and str(pause.get("until")) < today.isoformat()):
        value["pause"] = None
    day = value["date"]
    if not days and day and (day, str(value["time"])) <= moment:
        value["enabled"] = False
    return value


def decide(
    record: Record | None, reports: dict[str, Report], today: date, now: str, latest: int
) -> tuple[Record, dict[str, bool]]:
    """Return what the alarm is now, and which tablets have to be told: true to set it, false to delete it."""
    record = Record(value=None, at=-1, deleted=False) if record is None else record.copy()
    values = {who: shared(report.alarm, today, now) for who, report in reports.items() if report.alarm is not None}
    # Deleting is final: nobody wants an alarm back that somebody has thrown away.
    if record["deleted"] or any(report.alarm is None and report.deleted for report in reports.values()):
        record["deleted"] = True
        return record, dict.fromkeys(values, False)
    if record["value"] is not None:
        record["value"] = shared(record["value"], today, now)
    for who, value in values.items():
        # Hardly later than now, or a clock that is wrong would win for ever.
        at = min(reports[who].changed, latest)
        if at > record["at"]:
            if value != record["value"]:
                record["value"] = value
            record["at"] = at
    if record["value"] is None:
        return record, {}
    return record, {who: True for who in reports if values.get(who) != record["value"]}


@dataclass
class _Over:
    """Somebody has ended or snoozed the alarm, and these tablets have not said yet that they did, too."""

    command: str
    at: float
    open: set[str] = field(default_factory=set)
    minutes: int | None = None


class Alarms:
    """Keeps the alarms the same that somebody has chosen for it."""

    def __init__(self, house: House) -> None:
        """Listen to the tablets."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._store: Store[dict[str, Record]] = Store(self.hass, 1, f"{DOMAIN}.alarms")
        self._records: dict[str, Record] | None = None
        self._told: dict[tuple[str, str], tuple[float, str]] = {}
        self._rang: dict[str, float] = {}
        self._over: dict[str, _Over] = {}
        self._due = False
        self._waiting = False
        house.listen("alarms", self._on_list)
        house.listen("online", self._on_online)
        house.listen("alarm", self._on_event)

    @callback
    def parts(self) -> dict[str, ConfigSubentry]:
        """Return the alarms that are kept the same."""
        entry = self._house.entry
        return {ident: part for ident, part in (entry.subentries if entry else {}).items() if part.subentry_type == SUB_ALARM}

    @staticmethod
    def id_on(part: ConfigSubentry, tablet: str) -> str:
        """Return what the alarm is called on a tablet. The one it comes from had the name before us."""
        if tablet == part.data["origin"]:
            return str(part.data["alarm"])
        return f"all_{sha256(part.subentry_id.encode()).hexdigest()[:12]}"

    @callback
    def _tablets(self, part: ConfigSubentry) -> list[Tablet]:
        return self._house.pick(part.data["tablets"])

    @callback
    def _on_list(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self.look()

    @callback
    def _on_online(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        now = monotonic()
        for ident, part in self.parts().items():
            over = self._over.get(ident)
            if over and tablet.entry.entry_id in over.open and now - over.at < _LONG_OVER:
                self._say_over(part, tablet, over)
        self.look()

    @callback
    def look(self) -> None:
        """Bring the alarms in step, in a moment."""
        if not self._due:
            self._due = True
            async_call_later(self.hass, _SETTLE, self.settle)

    async def settle(self, now: datetime | None = None) -> None:
        """Find out who lacks what, and tell them."""
        self._due = False
        if self._records is None:
            self._records = await self._store.async_load() or {}
        parts = self.parts()
        before = dict(self._records)
        self._records = {ident: record for ident, record in before.items() if ident in parts}
        for ident, part in parts.items():
            self._settle(ident, part)
        if self._records != before:
            self._store.async_delay_save(lambda: self._records or {}, 1)

    @callback
    def _settle(self, ident: str, part: ConfigSubentry) -> None:
        assert self._records is not None
        if (wait := self._rang.get(ident, -_RINGING) + _RINGING - monotonic()) > 0:
            self._wait(wait)
            return
        tablets = {tablet.entry.entry_id: tablet for tablet in self._tablets(part) if tablet.alarms is not None}
        reports = {who: self._report(part, tablet) for who, tablet in tablets.items()}
        clock = dt_util.now()
        record, orders = decide(self._records.get(ident), reports, clock.date(), f"{clock:%H:%M}", now_ms() + _CLOCKS)
        self._records[ident] = record
        source = next((report.alarm for report in reports.values() if report.alarm), None)
        for who, keep in orders.items():
            self._tell(ident, part, tablets[who], record, keep, None if reports[who].alarm else source)
        if record["deleted"] and self._is_gone(part):
            entry = self._house.entry
            assert entry is not None
            self.hass.config_entries.async_remove_subentry(entry, ident)

    @callback
    def _wait(self, seconds: float) -> None:
        """Look again later, without keeping what comes up before."""

        @callback
        def again(now: datetime) -> None:
            self._waiting = False
            self.look()

        if not self._waiting:
            self._waiting = True
            async_call_later(self.hass, seconds, again)

    def _report(self, part: ConfigSubentry, tablet: Tablet) -> Report:
        ident = self.id_on(part, tablet.entry.entry_id)
        alarm = next((alarm for alarm in tablet.alarms or () if alarm.get("id") == ident), None)
        return Report(alarm, tablet.changed_alarms.get(ident, 0), ident in tablet.deleted_alarms)

    @callback
    def _is_gone(self, part: ConfigSubentry) -> bool:
        """Whether no tablet has it any more, as far as there still is such a tablet."""
        for entry in self._house.tablet_entries():
            if entry.entry_id not in part.data["tablets"]:
                continue
            tablet = self._house.by_entry(entry.entry_id)
            if tablet is None or tablet.alarms is None or self._report(part, tablet).alarm is not None:
                return False
        return True

    @callback
    def _tell(
        self, ident: str, part: ConfigSubentry, tablet: Tablet, record: Record, keep: bool, source: dict[str, Any] | None
    ) -> None:
        if not tablet.online:
            return
        who = tablet.entry.entry_id
        command: dict[str, Any] = {"id": self.id_on(part, who)}
        if keep:
            assert record["value"] is not None
            # In the order of the launcher, which reads one after the other.
            command |= record["value"] | {"changed": max(record["at"], 0)}
            if source is not None:
                command |= {name: source[name] for name in _AT_FIRST if name in source}
        else:
            command["delete"] = True
        said, now = repr(command), monotonic()
        at, what = self._told.get((ident, who), (-_AGAIN, ""))
        if what == said and now - at < _AGAIN:
            self._wait(_AGAIN - (now - at))
            return
        self._told[ident, who] = (now, said)
        tablet.tell("alarm/set", command)

    @callback
    def _on_event(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        """Hear of an alarm that rings or was ended. What somebody does at one tablet counts for all, if they want that."""
        who, kind, now = tablet.entry.entry_id, fields.get("event_type"), monotonic()
        for ident, part in self.parts().items():
            if who not in part.data["tablets"] or fields.get("id") != self.id_on(part, who):
                continue
            over = self._over.get(ident)
            if kind == "ringing":
                self._rang[ident] = now
                if over and who in over.open and now - over.at < _OVER:
                    self._say_over(part, tablet, over)
            elif kind in ("snoozed", "dismissed"):
                command = "snooze" if kind == "snoozed" else "dismiss"
                if over and who in over.open:
                    over.open.discard(who)
                    # It has only done what we told it.
                    if over.command == command:
                        return
                # Nobody has answered it: then it does the same on the others by itself.
                if not part.data.get("together", True) or fields.get("answered") is not True:
                    return
                others = {other for other in part.data["tablets"] if other != who}
                minutes = fields.get("minutes") if command == "snooze" else None
                self._over[ident] = _Over(command, now, others, minutes if isinstance(minutes, int) else None)
                for other in self._house.pick(others):
                    if other.online:
                        self._say_over(part, other, self._over[ident])

    @callback
    def _say_over(self, part: ConfigSubentry, tablet: Tablet, over: _Over) -> None:
        order: dict[str, Any] = {"command": over.command, "id": self.id_on(part, tablet.entry.entry_id)}
        if over.minutes:
            order["minutes"] = over.minutes
        tablet.tell("alarm/command", order)
