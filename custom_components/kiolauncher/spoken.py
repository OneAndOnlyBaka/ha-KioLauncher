# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers and times of day as people say them, in figures or words. German and English."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

_DE = ["null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf"]
_DE += ["dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn"]
_DE_TENS = {"zwanzig": 20, "dreißig": 30, "vierzig": 40, "fünfzig": 50, "sechzig": 60}
_DE_TENS |= {"siebzig": 70, "achtzig": 80, "neunzig": 90}
_EN = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
_EN += ["thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def _german() -> dict[str, int]:
    words = {word: value for value, word in enumerate(_DE)} | _DE_TENS
    words |= {"ein": 1, "eine": 1, "einer": 1, "einem": 1, "hundert": 100}
    for tens, value in _DE_TENS.items():
        for unit in range(1, 10):
            words[f"{'ein' if unit == 1 else _DE[unit]}und{tens}"] = value + unit
    return words | {word.replace("ß", "ss"): value for word, value in words.items() if "ß" in word}


def _english() -> dict[str, int]:
    words = {word: value for value, word in enumerate(_EN)} | _EN_TENS | {"a": 1, "an": 1, "hundred": 100}
    return words | {f"{tens}-{_EN[unit]}": value + unit for tens, value in _EN_TENS.items() for unit in range(1, 10)}


_WORDS = {"de": _german(), "en": _english()}
LATER = {"abends", "abend", "nachmittags", "nachmittag", "pm", "evening", "afternoon", "nachts", "nacht", "night"}
_NIGHT = {"nachts", "nacht", "night"}
EARLY = {"früh", "morgens", "vormittags", "am", "morning"}
_SKIP = {"uhr", "um", "o'clock", "oclock", "the", "in", "at", "this", "den", "und", "and", "of"}


def _tokens(text: str) -> list[str]:
    text = re.sub(r"\b([ap])\.? ?m\b\.?", r" \1m ", text.casefold().replace("dreissig", "dreißig").replace("’", "'"))
    text = re.sub(r"(\d)[:.](\d\d)", r"\1 \2", text)
    return [word.strip(".,!?") for word in re.sub(r"(\d)([a-zäöü])", r"\1 \2", text).split()]


def _values(tokens: list[str], words: dict[str, int]) -> list[int] | None:
    """Return the numbers in a row of words, or None if one of them is none. "twenty five" is one number."""
    found: list[int] = []
    tens = False
    for token in tokens:
        value = int(token) if token.isascii() and token.isdigit() else words.get(token.replace("ss", "ß"), words.get(token))
        if value is None:
            return None
        if tens and 0 < value < 10:
            found[-1] += value
        else:
            found.append(value)
        tens = value in range(20, 100, 10) and not token.isdigit()
    return found


def number(text: str, language: str) -> int | None:
    """Return a number of minutes or the like."""
    words = _WORDS.get(language.partition("-")[0], _WORDS["en"])
    if (found := _values(_tokens(text), words)) is None or not found:
        return None
    if len(found) == 1:
        return found[0]
    # "one hundred twenty"
    if found[:2] == [1, 100]:
        found = found[1:]
    return sum(found) if found[0] == 100 and len(found) <= 2 else None


def _minutes(hour: int, minute: int) -> int | None:
    return hour * 60 + minute if 0 <= hour <= 24 and 0 <= minute < 60 else None


def clock(text: str, language: str) -> tuple[int, int] | None:
    """Return hour and minute of a time of day, or None if it is none."""
    german = language.partition("-")[0] == "de"
    words = _WORDS["de" if german else "en"]
    tokens = _tokens(text)
    later, early = bool(LATER & set(tokens)), bool(EARLY & set(tokens))
    tokens = [token for token in tokens if token not in LATER | EARLY | _SKIP]
    if tokens in (["mittag"], ["mittags"], ["noon"]):
        return 12, 0
    if tokens in (["mitternacht"], ["midnight"]):
        return 0, 0
    made = _relative(tokens, words, german)
    if made is None:
        values = _values(tokens, words)
        if values is None or not 1 <= len(values) <= 2:
            return None
        if len(values) == 1 and values[0] > 99:
            # "730", as some write what they have heard.
            values = list(divmod(values[0], 100))
        made = _minutes(values[0], values[1] if len(values) == 2 else 0)
    if made is None:
        return None
    hour, minute = made // 60, made % 60
    night = bool(_NIGHT & set(_tokens(text)))
    if night and hour == 12:
        hour = 0
    elif later and hour < 12 and not (hour < 6 and night):
        hour += 12
    elif early and hour == 12 and not german:
        hour = 0
    return hour % 24, minute


def _relative(tokens: list[str], words: dict[str, int], german: bool) -> int | None:
    """Return the minute of the day for "half past seven", "viertel vor acht" and the like."""
    for near, sign in (("nach", 1), ("vor", -1)) if german else (("past", 1), ("after", 1), ("to", -1), ("before", -1)):
        if near not in tokens:
            continue
        place = tokens.index(near)
        before, after = tokens[:place], tokens[place + 1 :]
        if before in (["viertel"], ["quarter"], ["a", "quarter"]):
            span = [15]
        elif before == ["half"] and sign > 0:
            span = [30]
        else:
            span = _values([token for token in before if token not in ("minuten", "minutes", "minute")], words) or []
        base = _relative(after, words, german) if german else None
        if base is None:
            hours = _values(after, words)
            base = _minutes(hours[0], 0) if hours and len(hours) == 1 else None
        if len(span) != 1 or base is None or span[0] > 59:
            return None
        return int((base + sign * span[0]) % 1440)
    if german and len(tokens) == 2 and tokens[0] in ("halb", "viertel", "dreiviertel"):
        hours = _values(tokens[1:], words)
        if hours and 1 <= hours[0] <= 24:
            return hours[0] * 60 - {"halb": 30, "viertel": 45, "dreiviertel": 15}[tokens[0]]
    return None


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_NAMES = {
    "de": ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"),
    "en": ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
}
_DAILY = {"täglich", "daily", "everyday"}
_WORKDAYS = {"werktags", "wochentags", "wochentage", "werktage", "werktagen", "wochentagen", "weekdays", "weekday", "workdays"}
_WEEKEND = {"wochenende", "wochenenden", "wochenends", "weekend", "weekends"}
_EVERY = {"jeden", "jede", "jedes", "every", "each"}
_UNTIL = {"bis", "to", "through", "until", "till"}
# What holds a sentence together and says nothing about when.
_GLUE = {"für", "auf", "am", "an", "den", "dem", "der", "im", "for", "on", "the", "and", "und", "bitte", "please", "von", "from"}
_TODAY = {"heute": 0, "today": 0, "tonight": 0, "morgen": 1, "tomorrow": 1, "übermorgen": 2}
_HOURS, _MINUTES = {"stunde", "stunden", "hour", "hours"}, {"minute", "minuten", "minutes"}


@dataclass(frozen=True)
class When:
    """When an alarm is to ring. Without days and date it is the next time the clock shows this."""

    hour: int
    minute: int
    days: tuple[str, ...] = ()
    date: date | None = None


def _span(tokens: list[str], words: dict[str, int]) -> int | None:
    """Return the minutes of "20 minutes", "einer halben Stunde" or "an hour and a half"."""
    total = 0
    part: list[str] = []
    for token in tokens:
        if token in _HOURS | _MINUTES:
            size = 60 if token in _HOURS else 1
            half = [word for word in part if word in ("halbe", "halben", "half")]
            plain = [word for word in part if word not in ("halbe", "halben", "half", "und", "and", "einer", "eine", "a", "an")]
            if half:
                # "half an hour", "two and a half hours"
                more = _values(plain, words) if plain else [0]
                if size == 1 or not more or len(more) != 1:
                    return None
                total += 30 + more[0] * size
            elif part in (["anderthalb"], ["eineinhalb"]) and size == 60:
                total += 90
            elif not plain and part:
                total += size
            elif (found := _values(plain, words)) and len(found) == 1:
                total += found[0] * size
            else:
                return None
            part = []
        else:
            part.append(token)
    if part == ["and", "a", "half"] and total:
        return total + 30
    return total if total and not part else None


def span(text: str, language: str) -> int | None:
    """Return the minutes of "an hour and a half"."""
    return _span(_tokens(text), _WORDS["de" if language.partition("-")[0] == "de" else "en"])


def _weekdays(tokens: list[str], names: tuple[str, ...]) -> tuple[list[int], bool, list[str]]:
    """Return the days that are named, whether they come again and again, and what else was said."""
    found: list[int] = []
    again, until = False, False
    rest: list[str] = []
    for token in tokens:
        day = token if token in names else token.removesuffix("s")
        if day in names:
            number = names.index(day)
            if until and found:
                found += [(found[-1] + step) % 7 for step in range(1, (number - found[-1]) % 7)]
            again = again or until or token != day
            until = False
            found.append(number)
        elif token in _UNTIL and found and not set(rest) - _GLUE:
            until = True
        elif token in _DAILY:
            found, again = list(range(7)), True
        elif token in _WORKDAYS:
            found, again = list(range(5)), True
        elif token in _WEEKEND:
            found, again = [5, 6], True
        elif token in _EVERY:
            again = True
        elif again and token in ("tag", "day", "morgen", "morning", "abend", "evening") and not found:
            found = list(range(7))
            rest += [] if token in ("tag", "day") else ["abends" if token in ("abend", "evening") else "früh"]
        else:
            rest.append(token)
    # "From Monday to half past seven" is nothing.
    return list(dict.fromkeys(found)), (again or len(found) > 1) and bool(found), [*rest, *(["?"] if until else [])]


def when(text: str, language: str, now: datetime) -> When | None:
    """Return when somebody wants to be woken, or None if that was not said."""
    german = language.partition("-")[0] == "de"
    words = _WORDS["de" if german else "en"]
    tokens = _tokens(text)
    if tokens and tokens[0] == "in" and (span := _span(tokens[1:], words)):
        if span >= 1440:
            return None
        # Never earlier than was said.
        at = now + timedelta(minutes=span, seconds=59)
        return When(at.hour, at.minute, (), at.date())
    if not german:
        # "day after tomorrow"
        text = text.casefold().replace("day after tomorrow", "übermorgen")
        tokens = _tokens(text)
    found, again, tokens = _weekdays(tokens, _NAMES["de" if german else "en"])
    day: date | None = None
    rest: list[str] = []
    for token in tokens:
        if token in _TODAY and day is None:
            day = now.date() + timedelta(days=_TODAY[token])
            if token == "tonight":
                rest.append("night")
        elif token not in _GLUE or (token == "am" and not german):
            rest.append(token)
    if (at_clock := clock(" ".join(rest), language)) is None:
        return None
    hour, minute = at_clock
    if again:
        return None if day else When(hour, minute, tuple(DAYS[number] for number in sorted(found)))
    if found:
        ahead = (found[0] - now.weekday()) % 7
        if ahead == 0 and at_clock <= (now.hour, now.minute):
            ahead = 7
        day = now.date() + timedelta(days=ahead)
    elif day == now.date() and at_clock <= (now.hour, now.minute):
        # The night of today reaches into tomorrow. Any other time of today that is over cannot be meant.
        if hour >= 6 or not {"night", "nacht", "nachts", "midnight", "mitternacht"} & set(rest):
            return None
        day += timedelta(days=1)
    return When(hour, minute, (), day)


def next_ring(alarm: dict[str, Any], now: datetime) -> datetime | None:
    """Return when an alarm rings next as far as the tablet has told, or None if it does not."""
    if not alarm.get("enabled"):
        return None
    try:
        hour, minute = (int(part) for part in str(alarm.get("time")).split(":"))
        first = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        return None
    days, pause = alarm.get("days") or [], alarm.get("pause") or {}
    for ahead in range(400):
        at = first + timedelta(days=ahead)
        day = at.date().isoformat()
        if at <= now or (alarm.get("date") and not days and day != alarm["date"]):
            continue
        if days and (DAYS[at.weekday()] not in days or day == alarm.get("skip")):
            continue
        if days and pause and str(pause.get("from") or "") <= day <= str(pause.get("until")):
            continue
        return at
    return None
