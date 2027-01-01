# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers and times of day as people say them, in figures or words. German and English."""

from __future__ import annotations

import re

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
_LATER = {"abends", "abend", "nachmittags", "nachmittag", "pm", "evening", "afternoon", "nachts", "night"}
_EARLY = {"früh", "morgens", "vormittags", "am", "morning"}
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
    later, early = bool(_LATER & set(tokens)), bool(_EARLY & set(tokens))
    tokens = [token for token in tokens if token not in _LATER | _EARLY | _SKIP]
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
    if later and hour < 12 and not (hour < 6 and {"nachts", "night"} & set(_tokens(text))):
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
