# SPDX-License-Identifier: GPL-3.0-or-later
"""Times and numbers as they are spoken."""

import pytest

from custom_components.kiolauncher.spoken import clock, number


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
