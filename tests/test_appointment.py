# SPDX-License-Identifier: GPL-3.0-or-later
"""Days and appointments as they are spoken. Now is Wednesday, 6 January 2027, 14:10."""

from datetime import date, datetime

import pytest

from custom_components.kiolauncher.appointment import Days, appointment, days

NOW = datetime(2027, 1, 6, 14, 10)


def at(day, hour, minute=0, month=1, year=2027):
    return datetime(year, month, day, hour, minute)


@pytest.mark.parametrize(
    ("text", "title", "start", "end"),
    [
        ("morgen um 15 Uhr Zahnarzt", "Zahnarzt", at(7, 15), at(7, 16)),
        ("Zahnarzt morgen um 15 Uhr", "Zahnarzt", at(7, 15), at(7, 16)),
        ("morgen 15 Uhr Zahnarzt in den Kalender", "Zahnarzt", at(7, 15), at(7, 16)),
        ("am Freitag um halb vier Friseur", "Friseur", at(8, 15, 30), at(8, 16, 30)),
        ("beim Zahnarzt am Montagabend um 8", "Zahnarzt", at(11, 20), at(11, 21)),
        ("mit Anna heute um 7", "Termin mit Anna", at(6, 19), at(6, 20)),
        ("Essen mit Oma am Sonntag von 12 bis 14 Uhr", "Essen mit Oma", at(10, 12), at(10, 14)),
        ("am 12. Januar um 10 Uhr 30 Elternabend", "Elternabend", at(12, 10, 30), at(12, 11, 30)),
        ("am fünften Februar Geburtstag von Max", "Geburtstag von Max", date(2027, 2, 5), date(2027, 2, 6)),
        ("am 3.1. Ausflug", "Ausflug", date(2028, 1, 3), date(2028, 1, 4)),
        ("übermorgen Müll rausbringen", "Müll rausbringen", date(2027, 1, 8), date(2027, 1, 9)),
        ("Yoga morgen früh um 7 für anderthalb Stunden", "Yoga", at(7, 7), at(7, 8, 30)),
        ("in zwei Stunden Kuchen holen", "Kuchen holen", at(6, 16, 10), at(6, 17, 10)),
        ("in zwei Wochen um 9 Uhr TÜV", "TÜV", at(20, 9), at(20, 10)),
        ("um 16 Uhr in der Stadt treffen", "In der Stadt treffen", at(6, 16), at(6, 17)),
        ("um 9 Uhr Anruf", "Anruf", at(7, 9), at(7, 10)),
        ("nächsten Mittwoch um 18:15 Chor", "Chor", at(13, 18, 15), at(13, 19, 15)),
        ("am Mittwoch um 9 Uhr Friseur", "Friseur", at(13, 9), at(13, 10)),
        ("morgen Mittag Essen mit Jo", "Essen mit Jo", at(7, 12), at(7, 13)),
        ("heute Nacht um 23 Uhr bis 1 Uhr Sternschnuppen", "Sternschnuppen", at(6, 23), at(7, 1)),
    ],
)
def test_german(text, title, start, end):
    said = appointment(text, "de", NOW if "nächsten Mittwoch" not in text else NOW.replace(day=7))
    assert (said.missing, said.title, said.start, said.end) == (None, title, start, end)


@pytest.mark.parametrize(
    ("text", "title", "start", "end"),
    [
        ("dentist tomorrow at 3", "Dentist", at(7, 15), at(7, 16)),
        ("tomorrow at 3 pm dentist", "Dentist", at(7, 15), at(7, 16)),
        ("dentist to my calendar for Friday at 9 am", "Dentist", at(8, 9), at(8, 10)),
        ("with Anna on Monday from 3 to 4:30 p.m.", "Appointment with Anna", at(11, 15), at(11, 16, 30)),
        ("called parents' evening on January 12th at half past seven in the evening", "Parents' evening",
         at(12, 19, 30), at(12, 20, 30)),
        ("the 5th of February birthday of Max", "Birthday of Max", date(2027, 2, 5), date(2027, 2, 6)),
        ("yoga the day after tomorrow at 6 for two hours", "Yoga", at(8, 18), at(8, 20)),
        ("dinner tonight at 8", "Dinner", at(6, 20), at(6, 21)),
        ("lunch tomorrow at noon", "Lunch", at(7, 12), at(7, 13)),
        ("swimming tomorrow morning at 6", "Swimming", at(7, 6), at(7, 7)),
    ],
)  # fmt: skip
def test_english(text, title, start, end):
    said = appointment(text, "en", NOW)
    assert (said.missing, said.title, said.start, said.end) == (None, title, start, end)


@pytest.mark.parametrize(
    ("text", "language", "missing"),
    [
        ("morgen um 15 Uhr", "de", "title"), ("Zahnarzt in den Kalender", "de", "when"),
        ("jeden Montag um 9 Sport", "de", "series"),
        ("heute um 13 Uhr Mittagessen", "de", "over"), ("dentist to my calendar", "en", "when"),
        ("sport every monday at 9", "en", "series"),
    ],
)  # fmt: skip
def test_what_is_missing(text, language, missing):
    assert appointment(text, language, NOW).missing == missing


def test_what_is_not_about_an_appointment():
    assert appointment("Milch", "de", NOW) is None
    assert appointment("milk", "en", NOW) is None


@pytest.mark.parametrize(
    ("text", "language", "wanted"),
    [
        ("was steht heute an", "de", Days(date(2027, 1, 6))), ("was steht morgen an", "de", Days(date(2027, 1, 7))),
        ("was steht heute Abend an", "de", Days(date(2027, 1, 6), 1, (17, 24))),
        ("was habe ich am Freitag vor", "de", Days(date(2027, 1, 8))),
        ("was steht diese Woche an", "de", Days(date(2027, 1, 6), 5)),
        ("was steht in der nächsten Woche an", "de", Days(date(2027, 1, 11), 7)),
        ("was steht in einer Woche an", "de", Days(date(2027, 1, 13))),
        ("was steht am Wochenende an", "de", Days(date(2027, 1, 9), 2)),
        ("was steht am 24. Dezember an", "de", Days(date(2027, 12, 24))),
        ("what's on tomorrow morning", "en", Days(date(2027, 1, 7), 1, (0, 12))),
        ("what's on this morning", "en", Days(date(2027, 1, 6), 1, (0, 12))),
        ("what do I have planned next week", "en", Days(date(2027, 1, 11), 7)),
        ("what's planned for the day after tomorrow", "en", Days(date(2027, 1, 8))),
        ("what's on TV", "en", None), ("was steht auf der Liste", "de", None), ("am 31. Februar", "de", None),
    ],
)  # fmt: skip
def test_days(text, language, wanted):
    assert days(text, language, NOW.date()) == wanted


def test_the_weekend_has_begun():
    assert days("am Wochenende", "de", date(2027, 1, 10)) == Days(date(2027, 1, 10), 1)
    assert days("nächstes Wochenende", "de", date(2027, 1, 10)) == Days(date(2027, 1, 16), 2)
