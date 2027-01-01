# SPDX-License-Identifier: GPL-3.0-or-later
"""Appointments of the calendars in Home Assistant: as lines on the clock, as reminders, and for the voice assistant.

Which calendars a tablet has, and which of their appointments count there, is chosen in its options. Titles are private:
they go to the tablets that were chosen and nowhere else, neither into the log nor into a report.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Context, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_state_report_event, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import messages
from .const import CONF_KEY, DOMAIN, OPT_CALENDAR
from .tablet import Tablet
from .words import reply

if TYPE_CHECKING:
    from .house import House

_LOGGER = logging.getLogger(__name__)

MOST_LINES = 3
MOST_DAYS = 14
# The kinds of appointments, and how somebody is reminded.
ALL, TIMED, WHOLE_DAY = "all", "timed", "all_day"
OFF, CARD, SPOKEN, BOTH = "off", "card", "spoken", "both"
IMPORTANT = "important"

_DAY = timedelta(days=1)
# Some calendars ask a server each time. A change Home Assistant knows of is read at once.
_READ_AGAIN = timedelta(minutes=10)
_READ_WITHIN = 20
# A line goes by itself if nobody is there any more to take it away.
_SPARE = 90
# How late a reminder may still come, and how long its card stays after the beginning.
_LATE = timedelta(minutes=5)
_STAYS = timedelta(minutes=10)
_PLACE = 120
_TITLE = 200
# More than anybody has in two weeks.
_MOST = 2000
# Longer than any description somebody writes. What comes after it is not searched.
_NOTES = 50_000
_YEARS = range(1900, 2200)
_LINE = "kio_calendar_{}"
# A calendar can be somebody else's. The launcher keeps twenty cards and drops the oldest. Both for each calendar of a tablet,
# so that one of them cannot use up what the others need.
_MOST_AT_ONCE = 3
_MOST_AN_HOUR = 12
_HOUR = timedelta(hours=1)
# How soon a calendar is read again that says it has been looked at, and how long what it said before is good for anything.
_READ_SOON = timedelta(seconds=50)
_STALE = timedelta(hours=6)
# Characters nobody sees, and tags that end a word.
_UNSEEN = re.compile(
    "[\u00ad\u0600-\u0605\u061c\u06dd\u070f\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\U000e0001-\U000e007f]+"
)
_BREAKS = re.compile(r"</?(br|p|div|li|ul|ol|tr|td|th|table|hr|h[1-6])\b[^<>]*>", re.IGNORECASE)


class NoAnswer(HomeAssistantError):
    """Nobody knows whether the calendar has done it."""


def _clean(text: str) -> str:
    """Return a text in one line, without what controls how it is written."""
    text = "".join(" " if unicodedata.category(char) in ("Cc", "Cs") else char for char in text)
    return " ".join(re.sub("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text).split())


def _plain(text: str) -> str:
    """Return a text as it is compared: a word must not be missed because it is written in another way."""
    text = unicodedata.normalize("NFKC", _UNSEEN.sub("", text)).casefold()
    return " ".join(_UNSEEN.sub("", unicodedata.normalize("NFKC", text)).split())


def _searched(text: str) -> tuple[str, ...]:
    """Return what a word is looked for in: the text as it is, and as it reads if it is written in HTML."""
    shown = html.unescape(re.sub(r"<[^<>]*>", "", _BREAKS.sub(" ", text)))
    return tuple(dict.fromkeys((_plain(text), _plain(shown))))


@dataclass(frozen=True)
class Appointment:
    """One appointment. For a whole day `start` and `end` are the beginning of a day, the end being the day after."""

    title: str
    start: datetime
    end: datetime
    whole_day: bool = False
    place: str = ""
    searched: tuple[str, ...] = ()
    # It has more text than was searched.
    unsearched: bool = False
    # The calendar it is from.
    source: str = ""

    def has(self, words: Iterable[str]) -> bool:
        """Return whether one of these is in its title, its place or its description."""
        return any(plain in text for word in words if (plain := _plain(word)) for text in self.searched)


def read(given: Mapping[str, Any], source: str = "") -> Appointment | None:
    """Read what Home Assistant says about an appointment."""
    begin, end = str(given.get("start") or ""), str(given.get("end") or "")
    whole_day = len(begin) == 10
    try:
        if whole_day:
            first, last = (dt_util.start_of_local_day(date.fromisoformat(text)) for text in (begin, end))
        else:
            first, last = (dt_util.as_local(datetime.fromisoformat(text)) for text in (begin, end))
    except (ValueError, OverflowError):
        return None
    if first.year not in _YEARS or last.year not in _YEARS:
        return None
    title, place, notes = (str(given.get(key) or "") for key in ("summary", "location", "description"))
    text = f"{title}\n{place}\n{notes}"
    return Appointment(
        messages.shorten(_clean(title[:_NOTES]), _TITLE), first, last, whole_day, _clean(place[:_NOTES]),
        _searched(text[:_NOTES]), len(text) > _NOTES, source,
    )  # fmt: skip


def _read_all(given: list[Mapping[str, Any]], source: str) -> list[Appointment]:
    return [one for fields in given[:_MOST] if (one := read(fields, source))]


def merged(found: Iterable[Appointment]) -> list[Appointment]:
    """Return them in order, the same one in two calendars once. A word that is in one of the two counts for it."""
    same: dict[tuple[str, datetime], list[Appointment]] = {}
    for one in found:
        same.setdefault((one.title, one.start), []).append(one)
    made = [
        replace(
            ones[0], searched=tuple(dict.fromkeys(text for one in ones for text in one.searched)),
            unsearched=any(one.unsearched for one in ones),
        ) if len(ones) > 1 else ones[0]
        for ones in same.values()
    ]  # fmt: skip
    return sorted(made, key=lambda one: (one.start, not one.whole_day))


def may_be_told(one: Appointment, rule: Mapping[str, Any]) -> bool:
    """Return whether this tablet may know of an appointment at all."""
    never = [word for word in rule.get("never", ()) if word.strip()]
    # If not everything could be looked at, it may be there.
    return not never or not (one.unsearched or one.has(never))


def counts(one: Appointment, rule: Mapping[str, Any]) -> bool:
    """Return whether an appointment is one of those the clock and the reminders of a tablet are about."""
    if not may_be_told(one, rule) or rule.get("kind", ALL) == (TIMED if one.whole_day else WHOLE_DAY):
        return False
    only = [word for word in rule.get("only", ()) if word.strip()]
    return not only or one.has(only) or is_important(one, rule)


def is_important(one: Appointment, rule: Mapping[str, Any]) -> bool:
    """Return whether it has one of the words for what matters."""
    return one.has(rule.get("important", ()))


def name(one: Appointment, rule: Mapping[str, Any], language: str) -> str:
    """Return what it is called on a tablet, which may be allowed to show only when it is."""
    return (one.title if rule.get("titles", True) else "") or reply(language, "appointment")


def day_name(language: str, day: date, today: date) -> str:
    """Return a day as people call it."""
    ahead = (day - today).days
    if ahead in (0, 1):
        return reply(language, ("today", "tomorrow")[ahead])
    weekday = reply(language, "weekdays").split(",")[day.weekday()]
    if 0 < ahead < 7:
        return weekday
    return reply(language, "on_date", weekday=weekday, day=day.day, month=reply(language, "months").split(",")[day.month - 1])


def upper(text: str) -> str:
    """Return it as the beginning of a line."""
    return text[:1].upper() + text[1:]


def when(one: Appointment, language: str, today: date, first: date | None = None) -> str:
    """Return the day of an appointment, with the time if it has one. What goes on already is named by the first day asked for."""
    first = first or today
    day = day_name(language, max(one.start.date(), first), today)
    return day if one.whole_day or one.start.date() < first else f"{day} {one.start:%H:%M}"


def upcoming(found: Iterable[Appointment], now: datetime, rule: Mapping[str, Any]) -> list[Appointment]:
    """Return the next ones for the clock. What matters is not pushed out by what does not."""
    last = now.date() + timedelta(days=int(rule.get("days", 2)))

    def is_next(one: Appointment) -> bool:
        if one.end <= now or one.start.date() >= last or not counts(one, rule):
            return False
        # Two weeks of holiday would fill a line all the time.
        return one.start.date() >= now.date() or (not one.whole_day and one.end - one.start < _DAY)

    wanted = sorted((one for one in found if is_next(one)), key=lambda one: not is_important(one, rule))
    return sorted(wanted[: int(rule.get("lines", 0))], key=lambda one: one.start)


def _mac(tablet: Tablet, *parts: str) -> str:
    """Return a hash that only says something to who has the key of the tablet: a title could be guessed otherwise."""
    return hmac.new(str(tablet.entry.data[CONF_KEY]).encode(), json.dumps(parts).encode(), hashlib.sha256).hexdigest()[:24]


def _shown_as(tablet: Tablet, one: Appointment, rule: Mapping[str, Any], language: str) -> str:
    """Return a hash of what somebody learns from the card for an appointment."""
    return _mac(tablet, name(one, rule, language), one.place if rule.get("titles", True) else "", one.start.isoformat())


def lines(
    found: Iterable[Appointment], now: datetime, rule: Mapping[str, Any], language: str
) -> list[tuple[dict[str, Any], datetime]]:
    """Return the items for the clock, and until when each of them is right."""
    made = []
    midnight = dt_util.start_of_local_day(now.date() + _DAY)
    for one in upcoming(found, now, rule):
        text = f"{upper(when(one, language, now.date()))} {name(one, rule, language)}"
        fields = {"message": text, "icon": "mdi:calendar", "tone": "info" if is_important(one, rule) else "neutral"}
        # At midnight "tomorrow" is called "today".
        made.append((fields, min(one.end, midnight)))
    return made


def due(one: Appointment, now: datetime, rule: Mapping[str, Any]) -> datetime | None:
    """Return until when the reminder for an appointment stands, or None if this is not the time for one."""
    if not counts(one, rule) or (rule.get("about") == IMPORTANT and not is_important(one, rule)):
        return None
    if not one.whole_day:
        begin = one.start - timedelta(minutes=int(rule.get("before", 15)))
        return one.start + _STAYS if begin <= now < max(one.start, begin + _LATE) else None
    if not (evening := rule.get("evening")) or one.start.date() != now.date() + _DAY:
        return None
    try:
        return one.start if now.time() >= time.fromisoformat(str(evening)) else None
    except ValueError:
        return None


# An appointment, until when its reminder stands, and the hash by which it is remembered.
type _Due = tuple[Appointment, datetime, str]


class Agenda:
    """Reads the calendars, and brings what is in them to the tablets."""

    def __init__(self, house: House) -> None:
        """Begin without any."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        # What each calendar held, and when it was asked. None: ask again.
        self._found: dict[str, list[Appointment]] = {}
        self._asked: dict[str, datetime | None] = {}
        self._read: dict[str, datetime] = {}
        # Those that may hold something new.
        self._news: set[str] = set()
        # What is on the clock of each tablet.
        self._shown: dict[str, list[tuple[dict[str, Any], datetime]]] = {}
        self._online: set[str] = set()
        # The cards of each tablet that may still be there, by id: hashes of what it shows and of its reminder, and until when.
        self._cards: dict[str, dict[str, tuple[str, str, float]]] = {}
        # When it was reminded in the last hour, for each tablet and calendar.
        self._sent: dict[tuple[str, str], list[datetime]] = {}
        # Which tablets have lines on their clock, and of what was reminded until it is over. Only a keyed hash, no titles.
        self._written: set[str] = set()
        self._store: Store[dict[str, Any]] = Store(house.hass, 1, f"{DOMAIN}.reminders", private=True)
        self._reminded: dict[str, float] = {}
        self._watching: tuple[set[str], CALLBACK_TYPE] | None = None
        self._lock = asyncio.Lock()
        self._started = False
        self._is_waiting = False

    @staticmethod
    def rule(tablet: Tablet) -> dict[str, Any]:
        """Return what was chosen for a tablet; empty without a calendar."""
        rule = dict(tablet.entry.options.get(OPT_CALENDAR) or {})
        return rule if rule.get("calendars") else {}

    async def start(self, entry: ConfigEntry) -> None:
        """Look every minute as long as the entry for all tablets is loaded."""
        kept = await self._store.async_load() or {}
        self._reminded, self._written = dict(kept.get("reminded", {})), set(kept.get("written", ()))
        self._cards = {
            ident: {card: (str(shown), str(said), float(until)) for card, (shown, said, until) in cards.items()}
            for ident, cards in kept.get("cards", {}).items()
        }
        self._started = True
        entry.async_on_unload(async_track_time_change(self.hass, self._on_minute, second=0))
        entry.async_on_unload(self._house.on_change(self._on_tablets))
        entry.async_on_unload(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry))
        entry.async_on_unload(self._stop)
        self.look()

    @callback
    def _stop(self) -> None:
        self._started = False
        if self._watching:
            self._watching[1]()
            self._watching = None

    @callback
    def look(self) -> None:
        """Take into account at once what was chosen or has changed."""
        if not self._started:
            return
        wanted = {ident for tablet in self._house.tablets.values() for ident in self.rule(tablet).get("calendars", ())}
        if self._watching is None or self._watching[0] != wanted:
            if self._watching:
                self._watching[1]()
            stops = [
                async_track_state_change_event(self.hass, wanted, self._on_calendar),
                async_track_state_report_event(self.hass, wanted, self._on_report),
            ]

            @callback
            def stop() -> None:
                for one in stops:
                    one()

            self._watching = wanted, stop
        # One that waits for its turn sees everything that has changed until then.
        if (wanted or self._written or self._cards) and not self._is_waiting:
            self._is_waiting = True
            self.hass.async_create_task(self._work())

    @callback
    def _on_tablets(self) -> None:
        """Give a tablet that was away its lines again."""
        online = {tablet.id for tablet in self._house.tablets.values() if tablet.online}
        back, self._online = online - self._online, online
        if back:
            for ident in back:
                self._shown.pop(ident, None)
            self.look()

    @callback
    def _on_calendar(self, event: Event[Any]) -> None:
        self._asked[event.data["entity_id"]] = None
        self.look()

    @callback
    def _on_report(self, event: Event[Any]) -> None:
        """It was looked at, and its next appointment is still the same. That says nothing about the others."""
        ident = event.data["entity_id"]
        self._news.add(ident)
        asked = self._asked.get(ident)
        # Otherwise within the next minute.
        if asked is None or dt_util.now() - asked >= _READ_SOON:
            self.look()

    async def _on_minute(self, now: datetime) -> None:
        if self._written or self._cards or any(self.rule(tablet) for tablet in self._house.tablets.values()):
            await self._work()

    async def ask(
        self, calendars: Iterable[str], start: datetime, end: datetime, context: Context | None = None
    ) -> list[Appointment]:
        """Ask calendars for what is between two times, in order. Fails if one of them does not answer."""
        found: list[Appointment] = []
        for ident in calendars:
            # "There is nothing" would be wrong if nobody has looked.
            if (state := self.hass.states.get(ident)) is None or state.state == "unavailable":
                raise HomeAssistantError("A calendar is not available")
            fields = {"entity_id": ident, "start_date_time": start.isoformat(), "end_date_time": end.isoformat()}
            try:
                async with asyncio.timeout(_READ_WITHIN):
                    answer = await self.hass.services.async_call(
                        "calendar", "get_events", fields, blocking=True, return_response=True, context=context
                    )
            except TimeoutError as err:
                raise HomeAssistantError("A calendar does not answer") from err
            part: Any = (answer or {}).get(ident) or {}
            # It may be a lot of text, and everything else would have to wait for it.
            found += await self.hass.async_add_executor_job(_read_all, list(part.get("events", ())), ident)
        return merged(found)

    async def _refresh(self, calendars: Iterable[str], now: datetime) -> None:
        """Read again what may have changed, all at the same time: one that hangs does not hold up the others."""

        async def refresh(ident: str) -> None:
            self._asked[ident] = now
            self._news.discard(ident)
            try:
                self._found[ident] = await self.ask([ident], today, today + timedelta(days=MOST_DAYS + 1))
                self._read[ident] = now
            except Exception as err:
                # Whatever a calendar does wrong, what was read before is most likely still right.
                _LOGGER.debug("A calendar could not be read (%s)", type(err).__name__)
                # But not for ever, and not if there is no such calendar any more.
                if self.hass.states.get(ident) is None or now - self._read.get(ident, now) > _STALE:
                    self._found.pop(ident, None)

        today = dt_util.start_of_local_day(now)
        old = []
        for ident in calendars:
            asked = self._asked.get(ident)
            wait = _READ_SOON if ident in self._news else _READ_AGAIN
            if not asked or now - asked >= wait or asked.date() != now.date():
                old.append(ident)
        await asyncio.gather(*(refresh(ident) for ident in old))

    async def _work(self) -> None:
        async with self._lock:
            self._is_waiting = False
            wanted = {ident for tablet in self._house.tablets.values() for ident in self.rule(tablet).get("calendars", ())}
            await self._refresh(sorted(wanted), dt_util.now())
            now = dt_util.now()
            for tablet in list(self._house.tablets.values()):
                if not tablet.online or not self._is_here(tablet):
                    continue
                # Only now: while the calendars were read, somebody may have chosen to show less.
                rule = self.rule(tablet)
                found = merged(one for ident in rule.get("calendars", ()) for one in self._found.get(ident, ()))
                try:
                    await self._write(tablet, rule, found, now)
                    await self._take_back(tablet, rule, found, now)
                    await self._remind(tablet, rule, found, now)
                except Exception as err:
                    # Without the broker, or something nobody thought of: the other tablets get theirs all the same.
                    _LOGGER.debug("%s was not told its appointments (%s)", tablet.id, type(err).__name__)

    def _is_here(self, tablet: Tablet) -> bool:
        return self._house.by_entry(tablet.entry.entry_id) is tablet

    def _check(self, tablet: Tablet, rule: dict[str, Any]) -> None:
        """Stop if something was chosen while the broker took its time. What is to be done then waits already."""
        if not self._is_here(tablet) or self.rule(tablet) != rule:
            raise HomeAssistantError("Something else was chosen")

    async def _write(self, tablet: Tablet, rule: dict[str, Any], found: list[Appointment], now: datetime) -> None:
        """Bring the lines on the clock up to date. Each has its place, so that the next appointment stays on top."""
        before = self._shown.get(tablet.id)
        if not rule and tablet.id not in self._written:
            return
        wanted = lines(found, now, rule, self.hass.config.language) if rule.get("lines") else []
        if wanted == before and rule:
            return
        # Before it is sent: if the tablet goes away meanwhile, this is forgotten, and it gets everything again.
        self._shown[tablet.id] = wanted
        self._note_written(tablet.id, True)
        try:
            for number in range(MOST_LINES):
                new = wanted[number] if number < len(wanted) else None
                # After a start nobody knows what is still there.
                old = before[number] if before and number < len(before) else None
                if new == old and before is not None:
                    continue
                ident = _LINE.format(number + 1)
                self._check(tablet, rule)
                if new:
                    left = max(1, int((new[1] - now).total_seconds())) + _SPARE
                    await tablet.send("clock/item", messages.item(new[0] | {"timeout": left}, ident))
                else:
                    await tablet.send("clock/item", {"id": ident})
        except BaseException:
            self._shown.pop(tablet.id, None)
            raise
        if not rule:
            self._shown.pop(tablet.id, None)
            self._note_written(tablet.id, False)

    @callback
    def _note_written(self, ident: str, is_there: bool) -> None:
        """Remember who has lines: one that is away while its calendars are taken from it has to lose them later."""
        if (ident in self._written) != is_there:
            (self._written.add if is_there else self._written.discard)(ident)
            self._save()

    @callback
    def forget(self, tablet: Tablet) -> None:
        """Take everything off a tablet that is no longer ours to look after."""
        self._shown.pop(tablet.id, None)
        if tablet.online and (tablet.id in self._written or tablet.id in self._cards):
            self.hass.async_create_task(self._clear(tablet))

    async def _clear(self, tablet: Tablet) -> None:
        """Do so after what is on its way. What cannot be sent now is done when the tablet is back."""
        async with self._lock:
            try:
                if tablet.id in self._written:
                    for number in range(MOST_LINES):
                        await tablet.send("clock/item", {"id": _LINE.format(number + 1)})
                    self._note_written(tablet.id, False)
                for card, (_shown, said, _until) in list(self._cards.get(tablet.id, {}).items()):
                    await self._house.courier.take_back([tablet], card)
                    self._drop_card(tablet, card)
                    # If its entry was only loaded again, it is due again.
                    self._reminded.pop(said, None)
            except HomeAssistantError as err:
                _LOGGER.debug("%s could not be cleared (%s)", tablet.id, type(err).__name__)

    @callback
    def _drop_card(self, tablet: Tablet, card: str) -> None:
        cards = self._cards.get(tablet.id, {})
        cards.pop(card, None)
        if not cards:
            self._cards.pop(tablet.id, None)
        self._save()

    async def _take_back(self, tablet: Tablet, rule: dict[str, Any], found: list[Appointment], now: datetime) -> None:
        """Remove cards, also waiting ones, that would not be sent like this any more."""
        if not (cards := self._cards.get(tablet.id)):
            return
        language = self.hass.config.language
        known = {_shown_as(tablet, one, rule, language) for one in found if counts(one, rule)}
        wants_cards = rule.get("remind") in (CARD, BOTH)
        # After a start a calendar may not be there yet, which does not mean that its appointments are gone.
        is_sure = all(ident in self._found for ident in rule.get("calendars", ()))
        for card, (shown, _said, until) in list(cards.items()):
            if until > now.timestamp():
                if wants_cards and (shown in known or not is_sure):
                    continue
                await self._house.courier.take_back([tablet], card)
            self._drop_card(tablet, card)

    async def _remind(self, tablet: Tablet, rule: dict[str, Any], found: list[Appointment], now: datetime) -> None:
        if rule.get("remind", OFF) == OFF:
            return
        now_due: dict[str, list[_Due]] = {}
        for one in found:
            if until := due(one, now, rule):
                said = _mac(tablet, one.title, one.start.isoformat())
                if said not in self._reminded:
                    now_due.setdefault(one.source, []).append((one, until, said))
        for source, those in now_due.items():
            those.sort(key=lambda this: not is_important(this[0], rule))
            await self._remind_of(tablet, rule, source, those, now)

    async def _remind_of(self, tablet: Tablet, rule: dict[str, Any], source: str, those: list[_Due], now: datetime) -> None:
        """Remind of what is due in one calendar. Somebody else's must not push a doorbell off the tablet."""
        recent = self._sent[tablet.id, source] = [at for at in self._sent.get((tablet.id, source), ()) if now - at < _HOUR]
        if len(recent) >= _MOST_AN_HOUR:
            return
        told, rest = those[:_MOST_AT_ONCE], those[_MOST_AT_ONCE:]
        language, how = self.hass.config.language, rule["remind"]
        more = upper(reply(language, "and_more", number=len(rest))) if rest else ""
        spoken = []
        try:
            for one, until, said in told:
                self._check(tablet, rule)
                title, at = name(one, rule, language), when(one, language, now.date())
                is_last = one is told[-1][0]
                if how in (CARD, BOTH):
                    place = f" · {messages.shorten(one.place, _PLACE)}" if one.place and rule.get("titles", True) else ""
                    note = f"\n{more}" if more and is_last else ""
                    fields = {"title": title, "message": upper(at) + place + note, "timeout": min(until - now, _DAY)}
                    card = f"kio_calendar_{secrets.token_hex(8)}"
                    await self._house.courier.send([tablet], messages.message(fields), ident=card)
                    shown = _shown_as(tablet, one, rule, language)
                    self._cards.setdefault(tablet.id, {})[card] = shown, said, until.timestamp()
                spoken.append(reply(language, "reminder", title=title, when=at))
                recent.append(now)
                self._keep([(one, until, said), *(rest if is_last else [])], now)
                if more and is_last:
                    spoken.append(f"{more}.")
        finally:
            # Also if the broker went away in between: these are not told again.
            if spoken and how in (SPOKEN, BOTH) and self._is_here(tablet) and self.rule(tablet) == rule:
                text = messages.shorten(" ".join(spoken), messages.MAX_ANNOUNCEMENT)
                # It may have to wait for the end of a call.
                self.hass.async_create_background_task(self._speak(tablet, text), "kiolauncher reminder")

    async def _speak(self, tablet: Tablet, text: str) -> None:
        try:
            await self._house.announce([tablet], messages.announcement({"message": text}))
        except HomeAssistantError as err:
            _LOGGER.debug("A reminder was not spoken on %s (%s)", tablet.id, type(err).__name__)

    @callback
    def _keep(self, done: list[_Due], now: datetime) -> None:
        """Remember them, so that a start of Home Assistant does not remind of them again."""
        self._reminded = {old: until for old, until in self._reminded.items() if until > now.timestamp()}
        self._reminded |= {ident: (one.start + _DAY).timestamp() for one, _until, ident in done}
        self._save()

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"reminded": self._reminded, "written": sorted(self._written), "cards": self._cards}, 1
        )

    @callback
    def _on_registry(self, event: Event[Any]) -> None:
        """Follow a calendar that gets another name, and let go of one that is removed: another one may take its name."""
        if not str(event.data["entity_id"]).startswith("calendar."):
            return
        if event.data["action"] == "remove":
            old, new = event.data["entity_id"], None
        elif old := event.data.get("old_entity_id"):
            new = event.data["entity_id"]
        else:
            return
        found = self._found.pop(old, None)
        self._asked.pop(old, None)
        if new and found is not None:
            self._found[new], self._read[new] = found, self._read.pop(old, dt_util.now())
        for entry in self._house.tablet_entries():
            rule = dict(entry.options.get(OPT_CALENDAR) or {})
            if old not in rule.get("calendars", ()) and old != rule.get("write"):
                continue
            moved = [new if ident == old else ident for ident in rule.get("calendars", ())]
            rule["calendars"] = [ident for ident in moved if ident]
            if rule.get("write") == old:
                rule["write"] = new
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_CALENDAR: rule})

    async def enter(self, calendar: str, title: str, start: datetime | date, end: datetime | date, context: Context) -> None:
        """Put an appointment into a calendar."""
        kind = "date_time" if isinstance(start, datetime) else "date"
        fields = {"entity_id": calendar, "summary": title, f"start_{kind}": start.isoformat(), f"end_{kind}": end.isoformat()}
        if (state := self.hass.states.get(calendar)) is None or state.state == "unavailable":
            raise HomeAssistantError("The calendar is not available")
        try:
            async with asyncio.timeout(_READ_WITHIN):
                await self.hass.services.async_call("calendar", "create_event", fields, blocking=True, context=context)
        except TimeoutError as err:
            raise NoAnswer("The calendar does not answer") from err
        self._asked[calendar] = None
        self.look()
