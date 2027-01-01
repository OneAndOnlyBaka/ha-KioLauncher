# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentences about appointments. They are listened for only while a tablet has a calendar, and answered only there."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.util import dt as dt_util

from . import agenda
from .appointment import appointment, days
from .words import reply

if TYPE_CHECKING:
    from homeassistant.components.conversation import ConversationInput

    from .house import House
    from .sentences import Sentences
    from .tablet import Tablet

_WEEKDAY = {
    "de": "(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonnabend|Sonntag)",
    "en": "(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)",
}
# Named one by one: "what's on TV" is not for us.
_DAY = {
    "de": "(heute|übermorgen|(heute|morgen) (früh|Morgen|Vormittag|Mittag|Nachmittag|Abend|Nacht)|morgen"
          f"|[(am|diesen|kommenden|nächsten|am nächsten)] {_WEEKDAY['de']} [(Vormittag|Nachmittag|Abend)]"
          "|[(am|an|dieses|nächstes|am nächsten)] Wochenende|[in] (diese|dieser|nächste|der nächsten) Woche|am {date})",
    "en": "(today|tonight|the day after tomorrow|(this|tomorrow) (morning|afternoon|evening|night)|tomorrow"
          f"|[(on|this|next)] {_WEEKDAY['en']} [(morning|afternoon|evening)]"
          "|[(on|over)] (this|the|next) weekend|(this|next) week|on {date})",
}  # fmt: skip
_ASK = {
    "de": ["was steht [{day}] [(alles|so)] an",
           "was (steht|ist|habe ich|hab ich|haben wir) [{day}] (im|in meinem|in unserem|auf dem) Kalender [{day}]",
           "was (habe|hab|haben) (ich|wir) {day} vor", "was ist {day} (los|geplant)",
           "(welche|was für) Termine (habe ich|hab ich|haben wir|gibt es|stehen|sind) [{day}] [(an|geplant)]",
           "(habe|hab|haben) (ich|wir) {day} [(einen|noch|noch einen|irgendwelche)] Termin[e]",
           "(zeig|zeige|nenn|nenne|sag|sage|lies) [(mir|uns)] (meine|unsere) Termine [(für|von)] [{day}] [vor]",
           "(meine|unsere) Termine",
           "[(meine|unsere)] Termine [(für|von)] {day}", "wie sieht (mein|unser) Tag aus"],
    "en": ["(what is|what's) (on|planned|scheduled|happening|going on|coming up) [for] {day}",
           "(what is|what's) on [(my|our|the)] (calendar|agenda|schedule) [for] [{day}]",
           "what do (I|we) have [(on|planned|scheduled|going on)] [for] {day}",
           "(what|which) (appointments|events|meetings) (do I have|do we have|are there|are) [(planned|scheduled)] [for] [{day}]",
           "do (I|we) have (any|an) (appointment|appointments|event|events|meeting|meetings) [for] [{day}]",
           "(show|read|tell|list) [me] (my|our) (appointments|events|meetings|agenda) [for] [{day}]",
           "what does my day look like", "how does my day look"],
}  # fmt: skip
_NEXT = {
    "de": ["(wann|was) ist (mein|unser|der) nächste[r] Termin",
           "(wann|was) (habe|hab|haben) (ich|wir) (den|meinen|unseren) nächsten Termin", "[(mein|unser)] nächste[r] Termin",
           "was steht als nächstes an"],
    "en": ["(when is|when's|what is|what's) [(my|our|the)] next (appointment|event|meeting)",
           "(what is|what's) next on (my|our|the) (calendar|agenda|schedule)", "[my] next (appointment|meeting)"],
}  # fmt: skip
# "Drag", "machen wir" and "neue" are what speech recognition often makes of it.
_ENTER = {
    "de": ["(trag|trage|trägt|tragt|drag|drage) {what} ein",
           "(trag|trage|trägt|tragt|drag|drage|schreib|schreibe|setz|setze|pack|packe) {what}"
           " (in|auf) (den|meinen|unseren) Kalender [ein]",
           "(trag|trage|trägt|tragt|drag|drage|schreib|schreibe|setz|setze|pack|packe) {what}"
           " (in|auf) (den|meinen|unseren) Kalender [ein] {when}",
           "(erstell|erstelle|mach|mache|macht|machen|leg|lege|plan|plane|setz|setze|füg|füge)"
           " [(mir|wir|uns)] [(einen|nen|den)] [neuen] Termin {what}",
           "[einen] [(neuer|neuen)] Termin {what} (eintragen|anlegen|erstellen|hinzufügen)", "(neuer|neue|neuen) Termin {what}"],
    "en": ["(add|put|enter) {what} (to|on|in|into) (my|our|the) calendar [{when}]",
           "(create|add|make|schedule|set up|book|enter) [(me|us)] (an|a|a new|the) (appointment|event|meeting) {what}",
           "new (appointment|event|meeting) {what}"],
}  # fmt: skip
# Spoken at once. More nobody remembers.
_MOST = 6
# "Trag morgen Milch in die Einkaufsliste ein" is for Home Assistant.
_LIST = re.compile(r"\b(einkaufs|to-?do-?)?liste?\b", re.IGNORECASE)
_AHEAD = timedelta(days=28)


def with_days(texts: dict[str, list[str]]) -> dict[str, list[str]]:
    """Put the days that can be said into sentences."""
    return {language: [text.replace("{day}", _DAY[language]) for text in part] for language, part in texts.items()}


class CalendarTalk:
    """Answers what is planned, and enters appointments."""

    def __init__(self, house: House, sentences: Sentences) -> None:
        """Begin without listening."""
        self._house = house
        self._sentences = sentences
        self._stops: list[CALLBACK_TYPE] = []

    @callback
    def look(self) -> None:
        """Listen exactly while a tablet has a calendar: an AI agent may know calendars of its own."""
        wanted = any(self._house.agenda.rule(tablet) for tablet in self._house.tablets.values())
        if not wanted:
            self.stop()
        elif not self._stops:
            self._stops = [
                self._sentences.register(texts, act)
                for texts, act in ((with_days(_ASK), self._ask), (_NEXT, self._next), (_ENTER, self._enter))
            ]

    @callback
    def stop(self) -> None:
        """Listen no longer."""
        for stop in self._stops:
            stop()
        self._stops = []

    def _rule(self, given: ConversationInput, tablet: Tablet | None) -> dict[str, Any] | None:
        """Return what the tablet that was spoken to may tell. Nobody hears of appointments anywhere else."""
        if not given.device_id or (own := self._sentences.own(given, tablet)) is None:
            return None
        return self._house.agenda.rule(own)

    def _still(self, given: ConversationInput, tablet: Tablet | None, calendars: list[str]) -> dict[str, Any] | None:
        """Return the rule as it is now: while the calendars were asked somebody may have chosen to tell less."""
        rule = self._rule(given, tablet)
        return rule if rule and rule["calendars"] == calendars else None

    async def _ask(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        language, now = given.language, dt_util.now()
        wanted = days(given.text, language, now.date())
        if "date" in slots and wanted is None:
            return await self._sentences.pass_or(given, "no_day")
        if not (rule := self._rule(given, tablet)):
            return await self._sentences.pass_or(given, "no_calendar")
        calendars = rule["calendars"]
        first = wanted.first if wanted else now.date()
        number, hours = (wanted.number, wanted.hours) if wanted else (1, (0, 24))
        start = dt_util.start_of_local_day(first)
        # Not by adding hours: a day may have 23 of them.
        end = dt_util.start_of_local_day(first + timedelta(days=number))
        found = await self._house.agenda.ask(calendars, start, end, given.context)
        if not (rule := self._still(given, tablet, calendars)):
            return reply(language, "failed")
        from_hour = start.replace(hour=hours[0])
        to_hour = end if hours[1] == 24 else start.replace(hour=hours[1])
        found = [
            one for one in found
            if agenda.may_be_told(one, rule) and one.start < end and one.end > max(start, now)
            and (one.whole_day or hours == (0, 24) or (one.start < to_hour and one.end > from_hour))
        ]
        if number > 1:
            if not found:
                return reply(language, "nothing_then")
            return agenda.upper(self._listed(found, rule, language, now, first))
        day = agenda.day_name(language, first, now.date())
        if not found:
            return agenda.upper(reply(language, "nothing_on", day=day))
        return f"{agenda.upper(day)}: {self._listed(found, rule, language, now, None)}"

    def _listed(
        self, found: list[agenda.Appointment], rule: dict[str, Any], language: str, now: datetime, first: date | None
    ) -> str:
        """Return them in one sentence, each with its day if they are of several, beginning with `first`."""
        told = []
        for one in found[:_MOST]:
            at = agenda.when(one, language, now.date(), first) if first else "" if one.whole_day else f"{one.start:%H:%M}"
            told.append(f"{at} {agenda.name(one, rule, language)}".strip())
        if (more := len(found) - _MOST) > 0:
            told.append(reply(language, "and_more", number=more))
        return "; ".join(told) + "."

    async def _next(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        language, now = given.language, dt_util.now()
        if not (rule := self._rule(given, tablet)):
            return await self._sentences.pass_or(given, "no_calendar")
        calendars = rule["calendars"]
        found = await self._house.agenda.ask(calendars, now, now + _AHEAD, given.context)
        if not (rule := self._still(given, tablet, calendars)):
            return reply(language, "failed")
        # What goes on already is not the next one; what is for the whole day has begun in the night.
        ahead = [one for one in found if agenda.may_be_told(one, rule) and (one.start > now or one.start.date() == now.date())]
        ahead = [one for one in ahead if one.whole_day or one.start > now]
        # Somebody who asks when wants to hear a time, if there is one on that day.
        if timed := [one for one in ahead if not one.whole_day and one.start.date() == ahead[0].start.date()]:
            ahead = timed
        if not ahead:
            return reply(language, "no_next")
        one = ahead[0]
        return reply(language, "next_is", title=agenda.name(one, rule, language), when=agenda.when(one, language, now.date()))

    async def _enter(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        language, now = given.language, dt_util.now()
        text = f"{slots.get('what', '')} {slots.get('when', '')}".strip()
        if _LIST.search(text) or (said := appointment(text, language, now)) is None:
            words = given.text.casefold()
            about = any(word in words for word in ("termin", "appointment", "event", "meeting", "kalender", "calendar"))
            # "Trag Milch ein" is for the shopping list.
            return reply(language, "no_day") if about else await self._sentences.pass_or(given, "no_day")
        if not (rule := self._rule(given, tablet)):
            return await self._sentences.pass_or(given, "no_calendar")
        if not (calendar := rule.get("write")):
            return reply(language, "no_entering")
        if said.missing or said.start is None or said.end is None:
            wrong = {"title": "no_title", "series": "no_series", "over": "time_over"}
            return reply(language, wrong.get(said.missing or "", "no_day"))
        try:
            await self._house.agenda.enter(calendar, said.title, said.start, said.end, given.context)
        except agenda.NoAnswer:
            return reply(language, "not_sure")
        start = said.start if isinstance(said.start, datetime) else dt_util.start_of_local_day(said.start)
        one = agenda.Appointment(said.title, start, start, not isinstance(said.start, datetime))
        return reply(language, "entered", title=said.title, when=agenda.when(one, language, now.date()))
