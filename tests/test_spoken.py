# SPDX-License-Identifier: GPL-3.0-or-later
"""Times and numbers as they are spoken."""

from datetime import date, datetime

import pytest

from custom_components.kiolauncher.spoken import clock, next_ring, number, when


@pytest.mark.parametrize(
    ("text", "time"),
    [
        ("7", (7, 0)), ("7 Uhr", (7, 0)), ("7:30", (7, 30)), ("7.30 Uhr", (7, 30)), ("7 Uhr 30", (7, 30)), ("sieben", (7, 0)),
        ("sieben Uhr fünfunddreißig", (7, 35)), ("halb acht", (7, 30)), ("viertel nach sieben", (7, 15)),
        ("Viertel vor acht.", (7, 45)),
        ("dreiviertel acht", (7, 45)), ("fünf vor halb acht", (7, 25)), ("zehn nach 6", (6, 10)), ("8 Uhr abends", (20, 0)),
        ("sechs Uhr früh", (6, 0)), ("Mitternacht", (0, 0)), ("24 Uhr", (0, 0)), ("halb eins", (0, 30)),
        ("zwei Uhr nachts", (2, 0)),
        ("ein Uhr", (1, 0)), ("sechs Uhr dreissig", (6, 30)), ("25 Uhr", None), ("7 Uhr 70", None), ("bald", None), ("", None),
        ("7 8 9", None), ("vor", None),
    ],
)  # fmt: skip
def test_german_times(text, time):
    assert clock(text, "de") == time


@pytest.mark.parametrize(
    ("text", "time"),
    [
        ("7", (7, 0)), ("7:30", (7, 30)), ("7 am", (7, 0)), ("7 a.m.", (7, 0)), ("7pm", (19, 0)), ("seven thirty", (7, 30)),
        ("seven thirty five", (7, 35)), ("half past seven", (7, 30)), ("quarter to eight", (7, 45)),
        ("a quarter past 6", (6, 15)),
        ("ten to eight", (7, 50)), ("7 o'clock", (7, 0)), ("noon", (12, 0)), ("12 am", (0, 0)), ("12 pm", (12, 0)),
        ("730", (7, 30)),
        ("six in the morning", (6, 0)), ("soon", None), ("seven eight nine", None),
    ],
)  # fmt: skip
def test_english_times(text, time):
    assert clock(text, "en-GB") == time


def test_numbers():
    german = {"30": 30, "dreißig": 30, "eine": 1, "fünfundvierzig": 45, "hundert": 100, "viel": None}
    english = {"30": 30, "forty five": 45, "forty-five": 45, "one hundred twenty": 120, "a": 1, "": None}
    assert {text: number(text, "de") for text in german} == german
    assert {text: number(text, "en") for text in english} == english


# A Friday.
NOW = datetime(2027, 1, 1, 20, 30, 10)
ALL = "mon tue wed thu fri sat sun"


@pytest.mark.parametrize(
    ("language", "text", "time", "days", "day"),
    [
        ("de", "auf 7 Uhr", (7, 0), "", None), ("de", "um 7 Uhr morgens", (7, 0), "", None),
        ("de", "morgen früh um 7", (7, 0), "", 2), ("de", "morgen um halb sieben", (6, 30), "", 2),
        ("de", "für übermorgen um 9", (9, 0), "", 3), ("de", "heute Abend um 11", (23, 0), "", 1),
        ("de", "in 20 Minuten", (20, 51), "", 1), ("de", "in einer Stunde", (21, 31), "", 1),
        ("de", "in einer halben Stunde", (21, 1), "", 1), ("de", "in vier Stunden", (0, 31), "", 2),
        ("de", "in 1 Stunde und 10 Minuten", (21, 41), "", 1), ("de", "in anderthalb Stunden", (22, 1), "", 1),
        ("de", "jeden Tag um 7 Uhr", (7, 0), ALL, None), ("de", "täglich um 7", (7, 0), ALL, None),
        ("de", "jeden Morgen um 7", (7, 0), ALL, None), ("de", "jeden Abend um 9", (21, 0), ALL, None),
        ("de", "montags bis freitags um 6 Uhr 15", (6, 15), "mon tue wed thu fri", None),
        ("de", "von Montag bis Freitag um 6:15", (6, 15), "mon tue wed thu fri", None),
        ("de", "werktags um viertel nach sechs", (6, 15), "mon tue wed thu fri", None),
        ("de", "am Wochenende um 9", (9, 0), "sat sun", None), ("de", "jeden Montag um 8", (8, 0), "mon", None),
        ("de", "Samstag bis Montag um 8", (8, 0), "mon sat sun", None),
        ("de", "dienstags und donnerstags um 8", (8, 0), "tue thu", None),
        ("de", "für Montag um 8 Uhr", (8, 0), "", 4), ("de", "am Freitag um 8", (8, 0), "", 8),
        ("de", "Freitag um 22 Uhr", (22, 0), "", 1),
        ("en", "for 7 am", (7, 0), "", None), ("en", "for 6:30 tomorrow", (6, 30), "", 2),
        ("en", "for tomorrow at 6:30 am", (6, 30), "", 2), ("en", "tomorrow morning at 7", (7, 0), "", 2),
        ("en", "the day after tomorrow at 9", (9, 0), "", 3), ("en", "tonight at 11", (23, 0), "", 1),
        ("en", "tonight at 1 am", (1, 0), "", 2), ("en", "tonight at midnight", (0, 0), "", 2),
        ("en", "tonight at 12", (0, 0), "", 2),
        ("de", "heute Nacht um 1", (1, 0), "", 2), ("de", "heute um Mitternacht", (0, 0), "", 2),
        ("de", "um 12 Uhr nachts", (0, 0), "", None),
        ("en", "in 20 minutes", (20, 51), "", 1), ("en", "in half an hour", (21, 1), "", 1),
        ("en", "in two and a half hours", (23, 1), "", 1), ("en", "in an hour and a half", (22, 1), "", 1),
        ("en", "every day at 7", (7, 0), ALL, None), ("en", "every morning at 7", (7, 0), ALL, None),
        ("en", "for weekdays at 6:15 am", (6, 15), "mon tue wed thu fri", None),
        ("en", "monday to friday at quarter to seven", (6, 45), "mon tue wed thu fri", None),
        ("en", "on Mondays at 8", (8, 0), "mon", None), ("en", "for Monday at 8 am", (8, 0), "", 4),
    ],
)  # fmt: skip
def test_when_to_wake(language, text, time, days, day):
    found = when(text, language, NOW)
    assert found is not None
    assert (found.hour, found.minute) == time
    assert found.days == tuple(days.split())
    assert found.date == (date(2027, 1, day) if day else None)


@pytest.mark.parametrize(
    "text",
    ["bald", "", "aus", "scharf", "jeden Tag", "nicht um 7", "in 2 Tagen", "in 30 Stunden", "in", "Montag bis um 7", "heute um 7",
     "jeden morgen morgen um 7"],
)
def test_what_is_no_time_to_wake(text):
    assert when(text, "de", NOW) is None


@pytest.mark.parametrize(
    ("alarm", "at"),
    [
        ({}, "01-02 07:00"), ({"time": "21:00"}, "01-01 21:00"), ({"enabled": False}, None), ({"time": "soon"}, None),
        ({"date": "2027-01-04"}, "01-04 07:00"), ({"date": "2027-01-01"}, None),
        ({"days": ["mon", "sat"]}, "01-02 07:00"), ({"days": ["mon", "sat"], "skip": "2027-01-02"}, "01-04 07:00"),
        ({"days": ["mon"], "pause": {"from": "2027-01-01", "until": "2027-01-09"}}, "01-11 07:00"),
        ({"days": ["mon"], "pause": {"until": "2027-01-04"}}, "01-11 07:00"),
    ],
)  # fmt: skip
def test_when_it_rings_next(alarm, at):
    found = next_ring({"time": "07:00", "enabled": True, "days": []} | alarm, NOW)
    assert (f"{found:%m-%d %H:%M}" if found else None) == at
