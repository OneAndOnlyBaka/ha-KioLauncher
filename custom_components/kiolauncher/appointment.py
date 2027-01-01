# SPDX-License-Identifier: GPL-3.0-or-later
"""Days and appointments as people say them: "tomorrow at 3 dentist", "was steht nächste Woche an". German and English."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import spoken

_LONGEST_TITLE = 120
# Nobody says more than this, and searching it takes longer the more there is.
_LONGEST = 300
_FURTHEST_YEARS = 20
_LONGEST_SPAN = 7 * 1440
_HOUR = timedelta(hours=1)

_MONTHS = {
    "de": ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"),
    "en": ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
           "december"),
}  # fmt: skip
_ORDINALS = {
    "de": ("ersten", "zweiten", "dritten", "vierten", "fünften", "sechsten", "siebten", "achten", "neunten", "zehnten",
           "elften", "zwölften", "dreizehnten", "vierzehnten", "fünfzehnten", "sechzehnten", "siebzehnten", "achtzehnten",
           "neunzehnten", "zwanzigsten", "einundzwanzigsten", "zweiundzwanzigsten", "dreiundzwanzigsten",
           "vierundzwanzigsten", "fünfundzwanzigsten", "sechsundzwanzigsten", "siebenundzwanzigsten", "achtundzwanzigsten",
           "neunundzwanzigsten", "dreißigsten", "einunddreißigsten"),
    "en": ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
           "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
           "twentieth", "twenty-first", "twenty-second", "twenty-third", "twenty-fourth", "twenty-fifth", "twenty-sixth",
           "twenty-seventh", "twenty-eighth", "twenty-ninth", "thirtieth", "thirty-first"),
}  # fmt: skip
_WEEKDAYS = {
    "de": ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag", "sonnabend"),
    "en": ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
}
# The part of a day: what the clock understands for it, and the hours it lasts when somebody asks about it.
_PARTS = {
    "früh": ("früh", 0, 12), "morgen": ("früh", 0, 12), "vormittag": ("früh", 0, 12), "mittag": ("nachmittags", 11, 15),
    "nachmittag": ("nachmittags", 12, 18), "abend": ("abends", 17, 24), "nacht": ("nachts", 20, 24),
    "morning": ("am", 0, 12), "noon": ("pm", 11, 15), "afternoon": ("pm", 12, 18), "evening": ("pm", 17, 24),
    "night": ("night", 17, 24),
}  # fmt: skip
_PART = {"de": "früh|morgen|vormittag|mittag|nachmittag|abend|nacht", "en": "morning|noon|afternoon|evening|night"}
_ALREADY = spoken.EARLY | spoken.LATER | {"mittag", "mittags", "noon", "mitternacht", "midnight"}

_SERIES = re.compile(
    r"\b(jede[nrsm]?|täglich|wöchentlich|monatlich|jährlich|every|each|daily|weekly|monthly|yearly)\b", re.IGNORECASE
)
_CALENDAR = re.compile(
    r"\b(?:in|im|auf|zu|to|on|into)\s+(?:(?:den|dem|meinen|meinem|unseren|unserem|the|my|our)\s+)?(?:termin)?(?:kalender|calendar)\b",
    re.IGNORECASE,
)
_SPAN = re.compile(
    r"\b(für|for|in)\s+((?:[\w½-]+\s+){1,4}?(?:stunden?|minuten?|hours?|minutes?)(?:\s+and\s+a\s+half)?)\b", re.IGNORECASE
)
# What may stand before a time of day, between two of them, and what cannot be the end of one.
_AT = {"um", "ab", "gegen", "at", "@"}
_FROM = {"von", "from"}
_TILL = {"bis", "to", "until", "till"}
_LOOSE = {"in", "the", "den", "und", "and", "of", "at", "this", "um"}
_LEAD = {
    "ein", "einen", "eine", "nen", "neuen", "neuer", "den", "die", "das", "dass", "termin", "beim", "bei", "der", "dem", "zum",
    "zur", "für", "namens", "bitte", "und", "am", "an", "um", "a", "the", "new", "appointment", "event", "called",
    "named", "for", "to", "that", "please", "and", "on", "at", "mir", "uns", "me", "us",
}  # fmt: skip
_TRAIL = {
    "ein", "an", "am", "um", "von", "für", "den", "dem", "im", "in", "bitte", "und", "auf", "hinzu",
    "on", "at", "for", "from", "to", "please", "and", "the",
}  # fmt: skip


@dataclass(frozen=True)
class Days:
    """The days somebody asks about, and between which hours."""

    first: date
    number: int = 1
    hours: tuple[int, int] = (0, 24)


@dataclass(frozen=True)
class Said:
    """An appointment as it was said. Without a time it is for the whole day; `missing` says what is not there."""

    title: str = ""
    start: datetime | date | None = None
    end: datetime | date | None = None
    missing: str | None = None


def _key(language: str) -> str:
    return "de" if language.partition("-")[0] == "de" else "en"


class _NoSuchDay(ValueError):
    """A date was said that does not exist, or is too far away to be meant."""


def _in_year(month: int, day: int, year: str | None, today: date) -> date:
    """Return a date; without a year the next time there is one."""
    try:
        if year:
            if int(year) > today.year + _FURTHEST_YEARS:
                raise _NoSuchDay
            return date(int(year), month, day)
        made = date(today.year, month, day)
        return made if made >= today else date(today.year + 1, month, day)
    except ValueError as err:
        raise _NoSuchDay from err


def _ordinal(text: str, key: str) -> int:
    text = text.casefold().replace("dreissig", "dreißig")
    digits = re.match(r"\d+", text)
    return int(digits[0]) if digits else _ORDINALS[key].index(text) + 1


def _find_date(text: str, key: str, today: date) -> tuple[date, re.Match[str]] | None:
    """Find "5. Januar", "5.1." or "January 5th"."""
    months = "|".join(_MONTHS[key])
    ordinals = "|".join(sorted(_ORDINALS[key], key=len, reverse=True))
    if key == "de":
        named = rf"\b(?:(?:am|den|dem)\s+)*(\d{{1,2}}\.?|{ordinals})\s*({months})(?:\s+(\d{{4}})\b)?"
        if found := re.search(named, text, re.IGNORECASE):
            day, month, year = found[1], found[2], found[3]
        elif found := re.search(r"\b(?:(?:am|den|dem)\s+)*(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4})\b)?", text, re.IGNORECASE):
            return _in_year(int(found[2]), int(found[1]), found[3], today), found
        else:
            return None
    else:
        day_of = rf"(\d{{1,2}}(?:st|nd|rd|th)?|{ordinals})"
        before = re.search(rf"\b(?:on\s+)?(?:the\s+)?{day_of}\s+(?:of\s+)?({months})\b(?:,?\s+(\d{{4}})\b)?", text, re.IGNORECASE)
        after = re.search(rf"\b(?:on\s+)?({months})\s+(?:the\s+)?{day_of}\b(?!:)(?:,?\s+(\d{{4}})\b)?", text, re.IGNORECASE)
        if before:
            found, day, month, year = before, before[1], before[2], before[3]
        elif after:
            found, day, month, year = after, after[2], after[1], after[3]
        else:
            return None
    return _in_year(_MONTHS[key].index(month.casefold()) + 1, _ordinal(day, key), year, today), found


def _find_day(text: str, language: str, today: date) -> tuple[date, str | None, re.Match[str]] | None:
    """Find a single day, and the part of it that was named with it."""
    key = _key(language)
    if dated := _find_date(text, key, today):
        return dated[0], None, dated[1]
    if key == "de":
        near = rf"\b(?P<day>heute|übermorgen|morgen)(?:\s+(?P<part>{_PART[key]})s?)?\b"
        lead = r"(?:(?:am|an|diesen|diesem|kommenden|nächsten|den)\s+)*"
        later = r"\bin\s+(?P<count>\w+)\s+(?P<unit>tag|woche)(?:en|n)?\b"
    else:
        this = rf"this(?=\s+(?:{_PART[key]})\b)"
        near = rf"\b(?:the\s+)?(?P<day>day after tomorrow|today|tomorrow|tonight|{this})(?:\s+(?P<part>{_PART[key]}))?\b"
        lead = r"(?:(?:on|this|next|coming|the)\s+)*"
        later = r"\bin\s+(?P<count>\w+)\s+(?P<unit>day|week)s?\b"
    names = "|".join(_WEEKDAYS[key])
    if found := re.search(rf"\b{lead}(?P<day>{names})(?:\s*(?P<part>{_PART[key]})s?)?\b", text, re.IGNORECASE):
        # Saturday has two names in German.
        number = {7: 5}.get(at := _WEEKDAYS[key].index(found["day"].casefold()), at)
        return today + timedelta(days=(number - today.weekday()) % 7), found["part"], found
    if found := re.search(near, text, re.IGNORECASE):
        said = found["day"].casefold()
        ahead = {"morgen": 1, "tomorrow": 1, "übermorgen": 2, "day after tomorrow": 2}.get(said, 0)
        return today + timedelta(days=ahead), "night" if said == "tonight" else found["part"], found
    if (found := re.search(later, text, re.IGNORECASE)) and (count := spoken.number(found["count"], language)):
        size = 1 if found["unit"].casefold() in ("tag", "day") else 7
        if count * size <= 3650:
            return today + timedelta(days=count * size), None, found
    return None


def days(text: str, language: str, today: date) -> Days | None:
    """Return the days a question is about, or None if it names none."""
    if len(text) > _LONGEST:
        return None
    low = text.casefold()
    if re.search(r"\b(woche|week)\b", low) and not re.search(r"\bin (einer|a|one) (woche|week)\b", low):
        monday = today - timedelta(days=today.weekday())
        if re.search(r"\b(nächste[rn]?|kommende[rn]?|next)\b", low):
            return Days(monday + timedelta(days=7), 7)
        return Days(today, 7 - today.weekday())
    if re.search(r"\b(wochenende|weekend)\b", low):
        saturday = today + timedelta(days=5 - today.weekday())
        if re.search(r"\b(nächste[sn]?|next)\b", low) and today.weekday() >= 5:
            saturday += timedelta(days=7)
        first = max(today, saturday)
        return Days(first, (saturday - first).days + 2)
    try:
        found = _find_day(text, language, today)
    except _NoSuchDay:
        return None
    if found is None:
        return None
    part = _PARTS[found[1].casefold()] if found[1] else None
    return Days(found[0], 1, part[1:] if part else (0, 24))


def is_only_day(text: str, language: str, today: date) -> bool:
    """Return whether a text is a day and nothing else: "Friday in London" is more."""
    try:
        found = _find_day(text[:_LONGEST], language, today)
    except _NoSuchDay:
        return False
    return found is not None and not re.search(r"\w", _cut_out(text, found[2]))


def _cut_out(text: str, found: re.Match[str]) -> str:
    return re.sub(rf"\b(?:{'|'.join(_PARTS)})s?\b", "", text[: found.start()] + text[found.end() :], flags=re.IGNORECASE)


def _run(words: list[str], start: int, language: str, part: str | None) -> tuple[time, int] | None:
    """Return the time of day that begins at a word, and the word after it: the longest row of words that is one."""
    for end in range(min(len(words), start + 6), start, -1):
        if words[end - 1].casefold().strip(".,") in _LOOSE:
            continue
        said = " ".join(words[start:end])
        known = set(re.findall(r"[^\W\d]+", said.casefold().replace(".", "")))
        more = f" {_PARTS[part.casefold()][0]}" if part and not known & _ALREADY else ""
        if (found := spoken.clock(said + more, language)) is None:
            continue
        hour, minute = found
        if 1 <= hour <= 6 and not more and not known & _ALREADY and not said.startswith("0"):
            # Hardly anybody has an appointment at three in the night.
            hour += 12
        return time(hour, minute), end
    return None


def _find_times(words: list[str], language: str, part: str | None) -> tuple[time, time | None, int, int] | None:
    """Find when it begins and ends, and which words say so."""
    plain = [word.casefold().strip(".,") for word in words]
    for at, word in enumerate(plain):
        if word not in _AT | _FROM and not _is_time(words, at):
            continue
        begin = at + 1 if word in _AT | _FROM else at
        if (first := _run(words, begin, language, part)) is None:
            continue
        start, after = first
        if after < len(words) and plain[after] in _TILL and (second := _run(words, after + 1, language, part)):
            end = second[0]
            later = "pm" in "".join(plain[after : second[1]]).replace(".", "")
            if later and start.hour < 12 and start.hour + 12 <= end.hour:
                # "From 3 to 4 pm"
                start = start.replace(hour=start.hour + 12)
            return start, end, at, second[1]
        if word not in _FROM:
            return start, None, at, after
    return None


def _is_time(words: list[str], at: int) -> bool:
    """Return whether a time begins here that nothing announces: "15 Uhr", "15:30", "3 pm", "noon"."""
    rest = " ".join(words[at : at + 3]).casefold()
    forms = r"\d{1,2}([:.]\d\d)?\s*(uhr|[ap]\.?m\b)|\d{1,2}:\d\d\b|(mittags|mitternachts?|noon|midnight)\b|\w+ uhr\b"
    return bool(re.match(forms, rest))


def _title(words: list[str], key: str) -> str:
    words = [word.strip(",;") for word in words if word.strip(",;.!?")]
    while words and words[0].casefold() in _LEAD:
        words = words[1:]
    while words and words[-1].casefold() in _TRAIL:
        words = words[:-1]
    if words and words[0].casefold() in ("mit", "with"):
        words = ["Termin" if key == "de" else "Appointment", *words]
    title = " ".join(words).strip(" .,!?\"'„“”")
    return (title[:1].upper() + title[1:])[:_LONGEST_TITLE]


def _cut(text: str, found: re.Match[str]) -> str:
    return f"{text[: found.start()]} {text[found.end() :]}"


def appointment(text: str, language: str, now: datetime) -> Said | None:
    """Read an appointment. None if it says neither when nor that it is about a calendar."""
    if len(text) > _LONGEST:
        return None
    try:
        return _appointment(text, language, now)
    except _NoSuchDay:
        return Said(missing="when")


def _appointment(text: str, language: str, now: datetime) -> Said | None:
    key = _key(language)
    about = bool(_CALENDAR.search(text))
    text = _CALENDAR.sub(" ", text).strip(" .,!?")
    if _SERIES.search(text):
        return Said(missing="series")
    lasts: timedelta | None = None
    start: datetime | None = None
    for found in reversed(list(_SPAN.finditer(text))):
        if minutes := spoken.span(found[2], language):
            if minutes > _LONGEST_SPAN:
                raise _NoSuchDay
            if found[1].casefold() == "in":
                start = (now + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
            else:
                lasts = timedelta(minutes=minutes)
            text = _cut(text, found)
    day, part, weekday = None, None, False
    if start is None and (named := _find_day(text, language, now.date())):
        day, part = named[0], named[1]
        weekday = named[2].groupdict().get("day", "").casefold() in _WEEKDAYS[key]
        text = _cut(text, named[2])
        if day < now.date():
            return Said(missing="over")
    if part is None and (alone := re.search(rf"\b(?:am|in the)\s+({_PART[key]})\b", text, re.IGNORECASE)):
        part = alone[1]
        text = _cut(text, alone)
    words = text.split()
    end_time: time | None = None
    if start is None:
        times = _find_times(words, language, part)
        if times is None and part and part.casefold() in ("mittag", "noon"):
            times = time(12), None, 0, 0
        if times is None and day is None:
            return Said(_title(words, key), missing="when") if about else None
        if times is None:
            assert day is not None
            title = _title(words, key)
            return Said(title, day, day + timedelta(days=1), None if title else "title")
        begin, end_time = times[0], times[1]
        words = words[: times[2]] + words[times[3] :]
        if weekday and day == now.date() and begin <= now.time():
            # "On Friday at 9", said on a Friday at noon.
            day += timedelta(days=7)
        start = _place(begin, day, now)
        if start is None:
            return Said(missing="over")
    title = _title(words, key)
    end = start + (lasts or _HOUR)
    if end_time:
        end = start.replace(hour=end_time.hour, minute=end_time.minute)
        if end <= start:
            end += timedelta(days=1)
    return Said(title, start, end, None if title else "title")


def _place(begin: time, day: date | None, now: datetime) -> datetime | None:
    """Return when it begins, or None if that is over."""
    at = now.replace(hour=begin.hour, minute=begin.minute, second=0, microsecond=0)
    if day is None:
        return at if at > now else at + timedelta(days=1)
    at = at.replace(year=day.year, month=day.month, day=day.day)
    if at > now:
        return at
    if day == now.date() and begin.hour < 12 and at + timedelta(hours=12) > now:
        # "Today at 7", said in the afternoon.
        return at + timedelta(hours=12)
    return None
