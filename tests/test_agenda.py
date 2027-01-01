# SPDX-License-Identifier: GPL-3.0-or-later
"""Appointments on the clock, as reminders and by voice. Now is Wednesday, 6 January 2027, 14:10."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher import agenda
from custom_components.kiolauncher.diagnostics import async_get_config_entry_diagnostics
from tests.conftest import walk
from tests.test_voice import talk  # noqa: F401

NOW = datetime(2027, 1, 6, 14, 10, tzinfo=UTC)
RULE = {"calendars": ["calendar.home"], "lines": 3, "days": 3, "titles": True}


def event(title, day, start=None, end=None, **more):
    if start is None:
        begin = f"2027-01-{day:02d}"
        return {"summary": title, "start": begin, "end": end or f"2027-01-{day + 1:02d}", **more}
    begin = datetime.fromisoformat(f"2027-01-{day:02d}T{start}+00:00")
    return {"summary": title, "start": begin.isoformat(), "end": (begin + timedelta(hours=end or 1)).isoformat(), **more}


def one(*args, **more):
    return agenda.read(event(*args, **more))


class Calendars:
    """What Home Assistant answers about its calendars."""

    def __init__(self, hass, monkeypatch):
        self.hass, self.now, self.events, self.asked, self.made = hass, NOW, {"calendar.home": []}, 0, []
        self.broken = False
        monkeypatch.setattr(dt_util, "now", lambda *_: self.now)
        hass.states.async_set("calendar.home", "off", {"supported_features": 1})
        hass.states.async_set("calendar.work", "off")
        hass.services.async_register("calendar", "get_events", self._get, supports_response=SupportsResponse.ONLY)
        hass.services.async_register("calendar", "create_event", self._create)

    async def _get(self, call):
        self.asked += 1
        if self.broken:
            raise HomeAssistantError("no")
        first, last = (dt_util.as_utc(datetime.fromisoformat(call.data[f"{end}_date_time"])) for end in ("start", "end"))
        found = [given for given in self.events.get(call.data["entity_id"], []) if (made := agenda.read(given))
                 and made.start < last and made.end > first]  # fmt: skip
        return {call.data["entity_id"]: {"events": found}}

    async def _create(self, call):
        self.made.append(dict(call.data))


@pytest.fixture
def calendars(hass, monkeypatch):
    return Calendars(hass, monkeypatch)


async def choose(hass, tablet, **rule):
    options = {key: value for key, value in tablet.entry.options.items() if key != "calendar"}
    if rule.pop("on", True):
        options["calendar"] = RULE | rule
    hass.config_entries.async_update_entry(tablet.entry, options=options)
    await hass.async_block_till_done()


async def look(hass, made, now=None, calendars=None):
    if now:
        calendars.now = now
    await made.agenda._work()
    await hass.async_block_till_done()


def texts(fake, since=0):
    return [item.get("text", "-") for item in fake.heard("clock/item")[since:]]


# Which ones count


@pytest.mark.parametrize(
    ("rule", "wanted"),
    [
        ({}, ["Zahnarzt", "Biotonne", "Chor"]),
        ({"kind": "timed"}, ["Zahnarzt", "Chor"]),
        ({"kind": "all_day"}, ["Biotonne"]),
        ({"only": ["arzt"]}, ["Zahnarzt"]),
        ({"only": ["#TABLET"]}, ["Chor"]),
        ({"only": ["hauptstr"]}, ["Zahnarzt"]),
        ({"never": ["#tablet", "bio"]}, ["Zahnarzt"]),
        ({"only": ["arzt"], "important": ["tonne"]}, ["Zahnarzt", "Biotonne"]),
        ({"only": ["arzt"], "important": ["arzt"], "never": ["arzt"]}, []),
        ({"only": ["  "]}, ["Zahnarzt", "Biotonne", "Chor"]),
        # What matters is not pushed out, and they stay in order.
        ({"lines": 2, "important": ["chor"]}, ["Zahnarzt", "Chor"]),
        ({"days": 1}, ["Zahnarzt"]),
        ({"lines": 0}, []),
    ],
)
def test_which_ones_count(rule, wanted):
    found = [
        one("Zahnarzt", 6, "15:00", location="Hauptstraße 1"), one("Biotonne", 7),
        one("Chor", 8, "18:00", description="x #tablet"),
        one("Vorbei", 6, "09:00"), one("Ferien", 1, None, "2027-01-20"),
    ]  # fmt: skip
    assert [this.title for this in agenda.upcoming(found, NOW, RULE | rule)] == wanted


def test_what_is_wrong_is_left_out():
    assert agenda.read({"summary": "x"}) is None
    assert agenda.read({"start": "2027-01-06", "end": "soon"}) is None


def test_days_have_names():
    def name(day, language="de", month=1):
        return agenda.day_name(language, datetime(2027, month, day).date(), NOW.date())

    assert [name(6), name(7), name(8), name(13)] == ["heute", "morgen", "Freitag", "Mittwoch, 13. Januar"]
    assert name(1, "pl", 3) == "poniedziałek, 1 marca"


# On the clock


async def test_lines_on_the_clock(hass, house, calendars):
    made, here, other, first, _second = house
    calendars.events["calendar.home"] = [event("Dentist", 6, "15:00"), event("Bin", 7), event("Chor", 8, "18:00")]
    await choose(hass, first, important=["bin"])
    assert texts(here) == ["Today 15:00 Dentist", "Tomorrow Bin", "Friday 18:00 Chor"]
    items = here.heard("clock/item")
    assert [item["tone"] for item in items] == ["neutral", "info", "neutral"]
    # Gone by themselves when they are over, or called by another name.
    assert [item["timeout"] for item in items] == [110 * 60 + 90, 590 * 60 + 90, 590 * 60 + 90]
    # Nobody else gets to know, and nothing is said twice.
    await look(hass, made)
    assert other.heard("clock/item") == [] and len(here.heard("clock/item")) == 3
    await look(hass, made, NOW.replace(hour=16, minute=0), calendars)
    assert texts(here, 3) == ["Tomorrow Bin", "Friday 18:00 Chor", "-"]
    await look(hass, made, NOW.replace(day=7, hour=0, minute=0), calendars)
    assert texts(here, 6) == ["Today Bin", "Tomorrow 18:00 Chor"]
    # Back after it was away.
    here.say("availability", "offline")
    here.say("availability", "online")
    await hass.async_block_till_done()
    assert texts(here, 8) == ["Today Bin", "Tomorrow 18:00 Chor", "-"]
    await choose(hass, first, titles=False)
    assert texts(here, 11) == ["Today Appointment", "Tomorrow 18:00 Appointment"]
    # Switched off: gone at once.
    await choose(hass, first, on=False)
    assert texts(here, 13) == ["-", "-"]


async def test_a_change_is_read_at_once_and_a_failure_changes_nothing(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Dentist", 6, "15:00")]
    await choose(hass, first)
    asked = calendars.asked
    await look(hass, made, NOW + timedelta(minutes=5), calendars)
    assert calendars.asked == asked
    await look(hass, made, NOW + timedelta(minutes=11), calendars)
    assert calendars.asked == asked + 1
    calendars.broken = True
    await look(hass, made, NOW + timedelta(minutes=30), calendars)
    assert texts(here) == ["Today 15:00 Dentist", "-", "-"]
    calendars.broken = False
    calendars.events["calendar.home"].append(event("Call", 6, "14:50"))
    hass.states.async_set("calendar.home", "off", {"message": "Call"})
    await hass.async_block_till_done()
    assert texts(here, 3) == ["Today 14:50 Call", "Today 15:00 Dentist"]


# Reminders


async def test_reminders(hass, house, calendars):
    made, here, other, first, _second = house
    calendars.events["calendar.home"] = [
        event("Dentist", 6, "15:00", location="Main Street 1"), event("Secret", 6, "15:00"), event("Bin", 7),
        event("Call", 6, "15:30"),
    ]  # fmt: skip
    rule = {"remind": "both", "before": 30, "evening": "18:00:00", "never": ["secret"]}
    await choose(hass, first, **rule)
    assert here.heard("notify") == []
    await look(hass, made, NOW.replace(minute=30), calendars)
    (card,) = here.heard("notify")
    assert (card["title"], card["message"], card["timeout"]) == ("Dentist", "Today 15:00 · Main Street 1", 40 * 60)
    (said,) = here.heard("announce")
    assert said["message"] == "Reminder: Dentist, today 15:00."
    # Once only, also after Home Assistant was started again.
    await look(hass, made, NOW.replace(minute=40), calendars)
    made.agenda._reminded = json.loads(json.dumps(made.agenda._reminded))
    await look(hass, made, NOW.replace(minute=41), calendars)
    assert len(here.heard("notify")) == 1
    assert "Dentist" not in json.dumps(made.agenda._reminded)
    # Away when it was time: as soon as it is back, if it is not too late.
    here.say("availability", "offline")
    await look(hass, made, NOW.replace(hour=15, minute=0), calendars)
    assert len(here.heard("notify")) == 1
    here.say("availability", "online")
    await look(hass, made, NOW.replace(hour=15, minute=10), calendars)
    assert here.heard("notify")[1]["title"] == "Call"
    await look(hass, made, NOW.replace(hour=18, minute=0), calendars)
    assert here.heard("notify")[2]["message"] == "Tomorrow"
    assert len(here.heard("notify")) == 3 and other.heard("notify") == []


async def test_a_moved_appointment_is_told_again_and_only_what_matters(hass, house, calendars):
    _made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:20"), event("Lunch", 6, "14:20")]
    await choose(hass, first, remind="card", about="important", important=["doctor"], titles=False)
    assert [(card["title"], card["message"]) for card in here.heard("notify")] == [("Appointment", "Today 14:20")]
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:25")]
    hass.states.async_set("calendar.home", "on")
    await hass.async_block_till_done()
    first_card, gone, second_card = here.heard("notify")
    assert gone == {"id": first_card["id"], "message": ""} and second_card["message"] == "Today 14:25"
    assert here.heard("announce") == []


async def test_quiet_times_count(hass, house, calendars):
    _made, here, _other, first, _second = house
    hass.config_entries.async_update_entry(first.entry, options={"quiet": {"mode": "always", "then": "wait"}})
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:20")]
    await choose(hass, first, remind="both")
    assert here.heard("notify") == here.heard("announce") == []


async def test_a_card_goes_when_less_may_be_shown(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:20")]
    await choose(hass, first, remind="card", lines=0)
    (card,) = here.heard("notify")
    # Nobody can find out what it is by trying titles.
    assert card["id"] not in json.dumps(made.agenda._reminded)
    await choose(hass, first, remind="card", lines=0, never=["doctor"])
    assert here.heard("notify")[1:] == [{"id": card["id"], "message": ""}]
    assert made.agenda._cards == {}


async def test_a_waiting_card_is_not_sent_when_it_may_not_be_shown_any_more(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:20")]
    hass.config_entries.async_update_entry(first.entry, options={"quiet": {"mode": "always", "then": "wait"}})
    await choose(hass, first, remind="card")
    await choose(hass, first, remind="card", titles=False)
    hass.config_entries.async_update_entry(first.entry, options={**first.entry.options, "quiet": {"mode": "never"}})
    await made.courier._on_minute(calendars.now)
    assert "Doctor" not in json.dumps(here.heard("notify"))


async def test_somebody_elses_calendar_cannot_flood_a_tablet(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event(f"Spam {number}", 6, "14:20") for number in range(500)]
    calendars.events["calendar.home"].append(event("Mine", 6, "14:20"))
    await choose(hass, first, remind="both", important=["mine"], lines=0)
    cards = here.heard("notify")
    assert [card["title"] for card in cards] == ["Mine", "Spam 0", "Spam 1"]
    assert cards[2]["message"] == "Today 14:20\nAnd 498 more"
    assert len(here.heard("announce")) == 1
    # One that is called something else every time.
    for number in range(30):
        calendars.events["calendar.home"] = [event(f"In {number} minutes", 6, "14:20")]
        made.agenda._asked.clear()
        await look(hass, made)
    assert len([card for card in here.heard("notify") if card["message"]]) == 12


async def test_one_calendar_does_not_silence_another(hass, house, calendars):
    made, here, _other, first, _second = house
    await choose(hass, first, calendars=["calendar.home", "calendar.work"], remind="card", lines=0)
    for number in range(6):
        calendars.events["calendar.home"] = [event(f"Spam {number} {part}", 6, "14:20") for part in range(3)]
        made.agenda._asked.clear()
        await look(hass, made)
    calendars.events["calendar.work"] = [event("Doctor", 6, "14:20")]
    made.agenda._asked.clear()
    await look(hass, made)
    titles = [card["title"] for card in here.heard("notify") if card.get("title")]
    assert len(titles) == 13 and titles[-1] == "Doctor"


async def test_one_that_is_added_while_another_goes_on(hass, house, calendars):
    """Home Assistant shows the next appointment of a calendar only. That stays the same then."""
    made, here, _other, first, _second = house
    await choose(hass, first, remind="card")
    calendars.events["calendar.home"] = [event("Plumber", 6, "14:20")]
    hass.states.async_set("calendar.home", "off", {"supported_features": 1})
    await hass.async_block_till_done()
    # Just read. In the next minute it is done again, and not only after ten.
    await look(hass, made, NOW + timedelta(minutes=1), calendars)
    assert texts(here)[-1] == "Today 14:20 Plumber" and here.heard("notify")[0]["title"] == "Plumber"


async def test_cards_are_known_after_a_start(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Doctor", 6, "14:20", location="Main Street")]
    await choose(hass, first, remind="card", lines=0)
    await made.agenda._store._async_handle_write_data()
    kept = json.dumps(await made.agenda._store.async_load())
    assert "Doctor" not in kept and "Main Street" not in kept
    hass.states.async_remove("calendar.home")
    await hass.config_entries.async_reload(made.entry.entry_id)
    made.agenda._found.clear()
    await look(hass, made)
    # Not read yet is not gone.
    assert len(here.heard("notify")) == 1
    hass.states.async_set("calendar.home", "on")
    await hass.async_block_till_done()
    assert len(here.heard("notify")) == 1
    await choose(hass, first, remind="card", lines=0, titles=False)
    assert here.heard("notify")[1:] == [{"id": here.heard("notify")[0]["id"], "message": ""}]


async def test_a_calendar_that_is_gone_is_forgotten(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Dentist", 6, "15:00")]
    await choose(hass, first)
    hass.states.async_remove("calendar.home")
    await hass.async_block_till_done()
    await look(hass, made)
    assert texts(here)[-1] == "-" and made.agenda._found == {}


async def test_lines_go_from_a_tablet_that_was_away(hass, house, calendars):
    made, here, _other, first, _second = house
    calendars.events["calendar.home"] = [event("Dentist", 6, "15:00")]
    await choose(hass, first)
    here.say("availability", "offline")
    await choose(hass, first, on=False)
    count = len(here.heard("clock/item"))
    here.say("availability", "online")
    await hass.async_block_till_done()
    assert texts(here, count) == ["-", "-", "-"] and made.agenda._written == set()
    # And when nobody looks after it any more.
    await choose(hass, first)
    count = len(here.heard("clock/item"))
    await hass.config_entries.async_unload(first.entry.entry_id)
    await hass.async_block_till_done()
    assert texts(here, count) == ["-", "-", "-"]


async def test_one_that_is_broken_does_not_stop_the_others(hass, house, calendars, monkeypatch):
    _made, here, other, first, second = house
    old = {"summary": "x", "start": "0001-01-01T01:00:00+00:00", "end": "2027-02-01T00:00:00+00:00"}
    odd = {"summary": "x", "start": "9999-12-31T00:00:00+00:00", "end": "9999-12-31T23:59:00-12:00"}
    calendars.events["calendar.home"] = [odd, old, event("Bad \ud800 title\u202e", 6, "14:20"), event("Dentist", 6, "15:00")]

    async def broken(*_):
        raise RuntimeError

    monkeypatch.setattr(first, "send", broken)
    await choose(hass, first)
    await choose(hass, second, remind="card")
    assert texts(other)[:2] == ["Today 14:20 Bad title", "Today 15:00 Dentist"]
    assert other.heard("notify")[0]["title"] == "Bad title" and here.heard("clock/item") == []


async def test_a_calendar_gets_another_name_or_is_gone(hass, house, calendars):
    _made, _here, _other, first, _second = house
    registry = er.async_get(hass)
    registry.async_get_or_create("calendar", "local", "1", suggested_object_id="club")
    await choose(hass, first, calendars=["calendar.club", "calendar.home"], write="calendar.club")
    registry.async_update_entity("calendar.club", new_entity_id="calendar.choir")
    await hass.async_block_till_done()
    assert first.entry.options["calendar"]["calendars"] == ["calendar.choir", "calendar.home"]
    assert first.entry.options["calendar"]["write"] == "calendar.choir"
    registry.async_remove("calendar.choir")
    await hass.async_block_till_done()
    assert first.entry.options["calendar"]["calendars"] == ["calendar.home"]
    assert first.entry.options["calendar"]["write"] is None


@pytest.mark.parametrize(
    "notes",
    ["streng\nvertraulich", "Streng\u00a0 Vertraulich", "<b>streng</b>&nbsp;ver\u00adtraulich", "<p>streng</p><p>vertraulich</p>",
     "x" * 40_000 + " streng vertraulich", "stre\u200bng vertraulich",
     "<b>stre</b>ng<br>vertraulich", "x" * 60_000],
)  # fmt: skip
def test_never_finds_it_however_it_is_written(notes):
    assert not agenda.may_be_told(one("x", 7, description=notes), {"never": ["Streng vertraulich"]})


def test_letters_made_of_two_signs():
    assert one("A\u0308rztin", 7).has(["ärztin"]) and one("Ärztin", 7).has(["a\u0308rztin"])
    assert not one("Dentist", 7).has(["\u200b", " "])


def test_a_sign_nobody_sees_between_two_that_belong_together():
    assert one("A\u00ad\u0308rztin", 7).has(["ärztin"])


def test_the_same_in_two_calendars():
    plain, marked = one("Chor", 7), one("Chor", 7, description="privat")
    for both in ([plain, marked], [marked, plain]):
        (made,) = agenda.merged(both)
        assert not agenda.may_be_told(made, {"never": ["privat"]})


# By voice


async def test_asking_by_voice(hass, talk, calendars):  # noqa: F811
    _made, _one, _other, first, second, say = talk
    here = first.device.id
    calendars.events["calendar.home"] = [
        event("Zahnarzt", 6, "15:00"), event("Früh", 6, "08:00"), event("Biotonne", 7), event("Chor", 7, "18:00"),
        event("Geheim", 6, "16:00", description="privat"), event("Oma", 12, "10:00"), event("Ferien", 1, None, "2027-01-20"),
    ]  # fmt: skip
    # As long as no tablet has a calendar these sentences are for somebody else.
    assert "Kalender" not in await say("Was steht heute an?", here)
    # "Only" and the number of lines are for the clock. What is private is never told.
    await choose(hass, first, never=["privat"], only=["chor"], lines=0)
    for text in ("Was steht heute an?", "was steht an", "Was steht heute in meinem Kalender", "Welche Termine habe ich heute?",
                 "Habe ich heute noch einen Termin?", "Was habe ich heute vor", "Zeig mir meine Termine"):  # fmt: skip
        assert await say(text, here) == "Heute: Ferien; 15:00 Zahnarzt.", text
    for text in ("What's on my calendar today?", "what do I have planned today", "Do I have any appointments today",
                 "what's on today"):  # fmt: skip
        assert await say(text, here, "en") == "Today: Ferien; 15:00 Zahnarzt.", text
    assert await say("Was steht morgen Abend an?", here) == "Morgen: Ferien; Biotonne; 18:00 Chor."
    assert await say("Was steht am 12. Januar an?", here) == "Dienstag: Ferien; 10:00 Oma."
    assert await say("Was steht am 3. Mai an?", here) == "Montag, 3. Mai steht nichts im Kalender."
    assert await say("Was steht nächste Woche an", here) == "Montag Ferien; Dienstag 10:00 Oma."
    assert await say("Wann ist mein nächster Termin?", here) == "Als Nächstes: Zahnarzt, heute 15:00."
    assert await say("when is my next appointment", here, "en") == "Next: Zahnarzt, today 15:00."
    calendars.events["calendar.home"].append(event("Umzug", 7, "11:00", 4))
    assert "Umzug" in await say("Was steht morgen Nachmittag an?", here)
    assert "Umzug" not in await say("Was steht morgen Abend an?", here)
    # Another tablet has none, and a phone is not told what only a tablet was given.
    assert await say("Was steht heute an?", second.device.id) == "Für dieses Tablet ist kein Kalender ausgewählt."
    assert "Zahnarzt" not in await say("Was steht heute an?")
    await choose(hass, first, titles=False)
    assert "Zahnarzt" not in await say("Was steht heute an?", here)
    calendars.broken = True
    assert await say("Was steht heute an?", here) == "Das hat nicht geklappt."


async def test_entering_by_voice(hass, talk, calendars):  # noqa: F811
    _made, _one, _other, first, _second, say = talk
    here = first.device.id
    await choose(hass, first)
    assert await say("Trag morgen um 15 Uhr Zahnarzt ein", here) == "Für neue Termine ist kein Kalender ausgewählt."
    await choose(hass, first, write="calendar.home")
    assert await say("Trag morgen um 15 Uhr Zahnarzt ein", here) == "Eingetragen: Zahnarzt, morgen 15:00."
    assert await say("Mach mir einen Termin beim Friseur am Freitag um halb vier", here) == "Eingetragen: Friseur, Freitag 15:30."
    assert await say("Drage am Montag um 15 Uhr zahnarzt ein.", here) == "Eingetragen: Zahnarzt, Montag 15:00."
    calendars.made.pop()
    assert await say("Trage übermorgen Müll in den Kalender ein", here) == "Eingetragen: Müll, Freitag."
    assert await say("Add dentist to my calendar tomorrow at 3 pm", here, "en") == "Entered: Dentist, tomorrow 15:00."
    said = await say("Create an appointment with Anna on Monday at 9 am", here, "en")
    assert said == "Entered: Appointment with Anna, Monday 09:00."
    assert calendars.made[:3] == [
        {"entity_id": "calendar.home", "summary": "Zahnarzt", "start_date_time": "2027-01-07T15:00:00+00:00",
         "end_date_time": "2027-01-07T16:00:00+00:00"},
        {"entity_id": "calendar.home", "summary": "Friseur", "start_date_time": "2027-01-08T15:30:00+00:00",
         "end_date_time": "2027-01-08T16:30:00+00:00"},
        {"entity_id": "calendar.home", "summary": "Müll", "start_date": "2027-01-08", "end_date": "2027-01-09"},
    ]  # fmt: skip
    assert await say("Erstelle einen Termin Checkliste morgen um 9", here) == "Eingetragen: Checkliste, morgen 09:00."
    count = len(calendars.made)
    for text in ("am 31. Dezember 9999 Party", "am 31. Februar um 9 Uhr Party", "in 99999999999999 Minuten Party",
                 "Party morgen um 9 für 99999 Stunden"):  # fmt: skip
        assert await say(f"Erstelle einen Termin {text}", here) == "Ich habe den Tag oder die Uhrzeit nicht verstanden.", text
    assert await say("Erstelle einen Termin am 5. Januar 2020 Zahnarzt", here) == "Diese Zeit ist schon vorbei."
    said = await say("Erstelle einen Termin morgen " + "am " * 3000, here)
    assert said == "Ich habe den Tag oder die Uhrzeit nicht verstanden."
    assert await say("Mach einen Termin morgen um 15 Uhr", here) == (
        "Sag auch, was es ist, zum Beispiel: morgen um 15 Uhr Zahnarzt."
    )
    assert "wiederholen" in await say("Erstelle einen Termin jeden Montag um 9 Sport", here)
    assert await say("Erstelle einen Termin Sport", here) == "Ich habe den Tag oder die Uhrzeit nicht verstanden."
    await say("Trag Milch ein", here)
    await say("Trag morgen Milch in die Einkaufsliste ein", here)
    assert len(calendars.made) == count


async def test_a_calendar_that_does_not_answer(hass, talk, calendars, monkeypatch):  # noqa: F811
    _made, _one, _other, first, _second, say = talk
    await choose(hass, first, write="calendar.home")

    async def wait(call):
        await asyncio.sleep(1)

    hass.services.async_register("calendar", "create_event", wait)
    monkeypatch.setattr(agenda, "_READ_WITHIN", 0.01)
    assert (await say("Trag morgen um 15 Uhr Zahnarzt ein", first.device.id)).startswith("Der Kalender antwortet nicht.")


# What is chosen


async def test_the_options(hass, house, calendars):
    _made, _here, _other, first, _second = house
    flow = hass.config_entries.options
    first_page = {"calendars": ["calendar.home"], "lines": 2.0, "days": 3.0, "titles": True, "write": "calendar.home"}
    which = {"kind": "timed", "only": [" #tablet "], "important": ["Doctor", "Doctor", ""], "never": []}
    remind = {"remind": "card", "about": "important", "before": 20.0, "evening": "18:00:00"}
    result = await walk(flow, first.entry.entry_id, {}, "calendar", first_page, which, remind)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    rule = first.entry.options["calendar"]
    assert rule == first_page | which | remind | {"only": ["#tablet"], "important": ["Doctor"]}
    assert type(rule["lines"]) is type(rule["before"]) is int
    report = json.dumps(await async_get_config_entry_diagnostics(hass, first.entry))
    assert '"calendars": 1' in report
    assert not [word for word in ("calendar.home", "Doctor", "#tablet") if word in report]
    # Emptied fields stay empty.
    again = {"kind": "all"}, {"remind": "off", "about": "all", "before": 5}
    result = await walk(flow, first.entry.entry_id, {}, "calendar", first_page, *again)
    assert result["data"]["calendar"]["only"] == result["data"]["calendar"]["important"] == []
    result = await walk(flow, first.entry.entry_id, {}, "calendar", {"lines": 2, "days": 3, "titles": True})
    assert result["type"] == "create_entry" and "calendar" not in result["data"]
    await walk(flow, first.entry.entry_id, {}, "calendar", first_page, which, remind)
    # A calendar that is gone does not keep the form from being sent.
    hass.states.async_remove("calendar.home")
    result = await walk(flow, first.entry.entry_id, {}, "calendar", {"lines": 2, "days": 3, "titles": True})
    assert result["type"] == "create_entry" and "calendar" not in result["data"]
