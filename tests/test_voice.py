# SPDX-License-Identifier: GPL-3.0-or-later
"""The voice assistant of a tablet, and the sentences that come along."""

import json
from datetime import timedelta

import pytest
from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity, async_should_expose
from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.core import Context
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher import repairs, sentences, voice
from custom_components.kiolauncher.const import DOMAIN
from custom_components.kiolauncher.music import Item
from custom_components.kiolauncher.pages import Page
from custom_components.kiolauncher.spoken import DAYS, next_ring
from tests.conftest import add_part, walk

WORD = {"assist_device": "", "assist_wake_word": False, "assist_enabled": True}
WORD |= {"assist_when_locked": False, "assist_pipeline": ""}


def told(one, config):
    """Take the settings over as the tablet would, and return what was set since the last time."""
    new = one.heard("config/set")[one.__dict__.setdefault("seen", 0) :]
    one.seen += len(new)
    for fields in new:
        config |= fields
    one.say("config", json.dumps(config))
    return new


async def choose(hass, tablet, *answers):
    result = await walk(hass.config_entries.options, tablet.entry.entry_id, {}, "voice", *answers)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()


async def test_it_knows_its_device(hass, add_tablet):
    one, tablet = await add_tablet()
    config = dict(WORD)
    told(one, config)
    await hass.async_block_till_done()
    assert told(one, config) == [{"assist_device": tablet.device.id}]
    # Refused, or changed at the tablet: it is not said again and again.
    one.say("config", "{}")
    one.say("config", '{"assist_device": "other"}')
    await hass.async_block_till_done()
    assert told(one, config) == []


async def test_the_microphone_opens_only_when_somebody_chose_it(hass, add_tablet):
    one, tablet = await add_tablet()
    config = WORD | {"assist_device": tablet.device.id}
    told(one, config)
    hass.states.async_set("input_boolean.home", "off")
    await choose(hass, tablet, {"wake": "entity", "locked": "no", "pipeline": "preferred"}, {"entity": "input_boolean.home"})
    assert told(one, config) == []
    hass.states.async_set("input_boolean.home", "on")
    await hass.async_block_till_done()
    assert told(one, config) == [{"assist_wake_word": True}]
    # Somebody at the tablet switches it off, and so it stays.
    config["assist_wake_word"] = False
    told(one, config)
    tablet.voice.look()
    await hass.async_block_till_done()
    assert told(one, config) == []
    # Nor does it open after a restart.
    await hass.config_entries.async_reload(tablet.entry.entry_id)
    await hass.async_block_till_done()
    one.say("availability", "online")
    told(one, config)
    await hass.async_block_till_done()
    assert told(one, config) == []
    hass.states.async_set("input_boolean.home", "off")
    await hass.async_block_till_done()
    hass.states.async_set("input_boolean.home", "on")
    await hass.async_block_till_done()
    assert told(one, config) == [{"assist_wake_word": True}]
    # Another choice for the tablet does not open it either.
    config["assist_wake_word"] = False
    told(one, config)
    entry = hass.config_entries.async_get_entry(tablet.entry.entry_id)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "announce_volume": 30})
    await hass.async_block_till_done()
    assert told(one, config) == []
    await choose(hass, tablet, {"wake": "never", "locked": "yes"})
    assert told(one, config) == [{"assist_when_locked": True}]


def take_alarms(monkeypatch, fake, tablet):
    """Have the tablet keep the alarms it is told, and report them as the launcher does."""
    send = tablet.send

    async def sent(what, payload):
        await send(what, payload)
        if getattr(fake, "deaf", False):
            return
        if what.startswith("set/alarm_"):
            what, payload = "alarm/set", {"id": what.removeprefix("set/alarm_"), "enabled": payload == "ON"}
        if what != "alarm/set":
            return
        alarms = {alarm["id"]: alarm for alarm in tablet.alarms or ()}
        new = {"enabled": True, "days": []} | alarms.pop(payload["id"], {}) | payload
        if new.pop("skip_next", False):
            new["skip"] = next_ring(new, dt_util.now()).date().isoformat()
        kept = [] if payload.get("delete") else [new]
        fake.report("signed/alarms", {"alarms": [*alarms.values(), *kept]})

    monkeypatch.setattr(tablet, "send", sent)


@pytest.fixture
async def talk(hass, house, monkeypatch):
    """Two tablets, and a voice assistant that can be spoken to."""
    made, one, other, first, second = house
    hass.config.components.add("homeassistant")
    assert await async_setup_component(hass, "conversation", {})
    await hass.async_block_till_done()
    made.sentences.stop()
    made.sentences.start()
    for fake, tablet in ((one, first), (other, second)):
        take_alarms(monkeypatch, fake, tablet)
    monkeypatch.setattr(sentences, "_REPORT", 0.05)

    async def say(text, device=None, language="de"):
        result = await conversation.async_converse(hass, text, None, Context(), language=language, device_id=device)
        return result.response.speech["plain"]["speech"]

    return made, one, other, first, second, say


NOTHING_RINGS = "Gerade klingelt kein Wecker."


async def test_what_rings_by_voice(hass, talk):
    _made, one, other, first, _second, say = talk
    here = first.device.id
    # It is told all the same: it may have begun to ring while Home Assistant was starting.
    assert await say("Wecker aus", here) == NOTHING_RINGS
    assert one.heard("alarm/command") == [{"command": "dismiss"}]
    assert await say("Stopp", here) == NOTHING_RINGS
    one.report("alarm/event", {"event_type": "ringing", "id": "a", "name": ""})
    assert await say("Noch 10 Minuten", here) == "Okay."
    assert await say("snooze for five minutes", here, "en") == "Okay."
    assert await say("schlummern", here) == "Okay."
    assert await say("Schlummern für 90 Minuten", here) == "Ich habe nicht verstanden, wie viele Minuten."
    assert await say("Stopp den Timer", here) == "Diesen Timer konnte ich nicht finden"
    assert await say("Stop.", here, "en") == "Okay."
    assert await say("Turn off my alarm!", here, "en") == "Okay."
    assert one.heard("alarm/command")[1:] == [
        {"command": "snooze", "minutes": 10}, {"command": "snooze", "minutes": 5}, {"command": "snooze"},
        {"command": "dismiss"}, {"command": "dismiss"},
    ]  # fmt: skip
    one.report("alarm/event", {"event_type": "dismissed", "id": "a", "name": ""})
    assert await say("Wecker aus", here) == NOTHING_RINGS
    timers = [{"id": "tea", "ringing": True}, {"id": "egg", "ringing": False}]
    one.report("signed/timers", {"timers": timers})
    assert await say("Stopp", here) == "Okay."
    assert one.heard("timer/command") == [{"command": "stop", "id": "tea"}]
    # Home Assistant does not know this one, as it was set at the tablet.
    one.report("signed/timers", {"timers": timers[1:]})
    assert await say("Stopp den Timer", here) == await say("Cancel the timer", here, "en") == "Okay."
    one.report("signed/timers", {"timers": [{"id": "egg"}, {"id": "rice"}]})
    assert await say("Brich den Timer ab", here) != "Okay."
    assert await say("Alle Timer löschen", here) == "Okay."
    ended = [fields["id"] for fields in one.heard("timer/command")[1:] if fields["command"] == "cancel"]
    assert ended == ["egg", "egg", "egg", "rice"]
    assert other.heard("alarm/command") == other.heard("timer/command") == []


async def test_alarms_by_voice(hass, talk):
    _made, one, other, first, _second, say = talk
    here = first.device.id
    tomorrow = (dt_util.now() + timedelta(days=1)).date().isoformat()
    for text, language, answer, ident, days, day in (
        ("Weck mich um halb acht", "de", "Der Wecker klingelt um 07:30 Uhr.", "0730", "", None),
        ("wake me up tomorrow at 6:15 am", "en", "The alarm is set: tomorrow, 06:15.", "0615", "", tomorrow),
        ("Stell einen Wecker für morgen früh um 7", "de", "Der Wecker ist gestellt: morgen, 07:00 Uhr.", "0700", "", tomorrow),
        ("Weck mich jeden Tag um 7 Uhr", "de", "Der Wecker ist gestellt: jeden Tag, 07:00 Uhr.", "0700_0123456",
         "mon tue wed thu fri sat sun", None),
        ("Set an alarm for 8 am on weekends", "en", "The alarm is set: Saturday, Sunday, 08:00.", "0800_56", "sat sun", None),
        ("Set a 5 am alarm", "en", "The alarm rings at 05:00.", "0500", "", None),
        ("Weg mich um 4 Uhr.", "de", "Der Wecker klingelt um 04:00 Uhr.", "0400", "", None),
        ("Stell ein Wecker für 3 Uhr", "de", "Der Wecker klingelt um 03:00 Uhr.", "0300", "", None),
        ("Wecker morgen um 9", "de", "Der Wecker ist gestellt: morgen, 09:00 Uhr.", "0900", "", tomorrow),
    ):  # fmt: skip
        assert await say(text, here, language) == answer
        time = f"{ident[:2]}:{ident[2:4]}"
        ident += f"_{day.replace('-', '')}" if day else ""
        made = {"id": f"voice_{ident}", "time": time, "enabled": True, "days": days.split(), "date": day}
        assert one.heard("alarm/set")[-1] == made
    count = len(one.heard("alarm/set"))
    assert await say("Weck mich um bald", here) == "Ich habe die Uhrzeit nicht verstanden."
    assert await say("Stell den Wecker aus", here) == NOTHING_RINGS
    assert await say("Sleeptimer dreißig Minuten", here) == "Der Sleeptimer endet in 30 Minuten."
    assert await say("Sleeptimer aus", here) == "Der Sleeptimer ist aus."
    assert one.heard("set/sleep_timer") == ["30", "0"]
    assert len(one.heard("alarm/set")) == count
    assert other.heard("alarm/set") == []


async def test_asking_for_alarms_and_taking_them_away(hass, talk):
    _made, one, _other, first, _second, say = talk
    here = first.device.id

    def has(*alarms):
        one.report("signed/alarms", {"alarms": [{"enabled": True, "days": []} | alarm for alarm in alarms]})

    has()
    assert await say("Welche Wecker sind gestellt", here) == "Es ist kein Wecker gestellt."
    assert await say("Lösche alle Wecker", here) == "Es ist kein Wecker gestellt."
    daily = {"id": "work", "time": "06:30", "days": ["mon", "tue"]}
    monday = (dt_util.now() + timedelta(days=(7 - dt_util.now().weekday()) % 7 + 7)).date().isoformat()
    once = {"id": "voice_0700", "time": "07:00", "date": monday}
    has(once, daily, {"id": "off", "time": "05:00", "enabled": False})
    assert await say("Wann klingelt mein Wecker?", here) == "Deine Wecker: 06:30, Montag, Dienstag; 07:00, Montag."
    assert await say("What alarms are set", here, "en") == "Your alarms: 06:30, Monday, Tuesday; 07:00, Monday."
    assert (await say("Lösche den Wecker", here)).startswith("Es sind mehrere Wecker gestellt: 06:30")
    assert await say("Lösche den Wecker um 9 Uhr", here) == "Um diese Zeit ist kein Wecker gestellt."
    assert one.heard("alarm/set") == []
    assert await say("Cancel my 7 am alarm", here, "en") == "Off: 07:00, Monday."
    assert await say("Wecker um halb sieben aus", here) == "Aus: 06:30, Montag, Dienstag."
    has(once, daily)
    assert await say("Löschet den nächsten Wecker.", here) == "Aus: 06:30, Montag, Dienstag."
    assert one.heard("alarm/set") == [{"id": "voice_0700", "delete": True}] + [{"id": "work", "enabled": False}] * 2
    has(once, daily)
    assert await say("Delete all alarms", here, "en") == "Off: 06:30, Monday, Tuesday; 07:00, Monday."
    assert len(one.heard("alarm/set")) == 5
    rang = {"id": "voice_0500", "time": "05:00", "enabled": False}
    has(daily, rang, rang | {"id": "mine"}, rang | {"id": "voice_0500_01", "days": ["mon", "tue"]})
    await say("Weck mich um 4 Uhr", here)
    assert [fields["id"] for fields in one.heard("alarm/set")[5:]] == ["voice_0500", "voice_0400"]
    has(daily)
    assert await say("Cancel my alarm", here, "en") == "Off: 06:30, Monday, Tuesday."


async def test_only_the_alarm_that_was_meant_is_taken_away(hass, talk):
    _made, one, _other, first, _second, say = talk
    here, now = first.device.id, dt_util.now()
    day = [(now + timedelta(days=ahead)).date() for ahead in range(4)]
    every = {"id": "voice_0700_0123456", "time": "07:00", "enabled": True, "days": list(DAYS)}
    once = {"id": "voice_0700_1", "time": "07:00", "enabled": True, "days": [], "date": day[3].isoformat()}

    def has(*alarms):
        one.report("signed/alarms", {"alarms": list(alarms)})

    has(every, once)
    for text in ("Lösche alle Wecker außer dem um 7", "Lösche alle Wecker für morgen", "Lösche den nächsten Wecker am Freitag"):
        assert (await say(text, here)).startswith("Es sind mehrere Wecker gestellt")
    assert await say("Cancel my alarm for the day after tomorrow at 8", here, "en") == "There is no alarm at that time."
    assert await say("Cancel my alarm for weekdays at 7", here, "en") == "There is no alarm at that time."
    assert one.heard("alarm/set") == []
    # It rings on that day for the first time only if today's has passed.
    first_ring = next_ring(every, now)
    said = "heute" if first_ring.date() == day[0] else "morgen"
    assert await say(f"Lösche den Wecker {said} um 7 Uhr", here) == f"Aus: 07:00, {said}."
    assert one.heard("alarm/set") == [{"id": every["id"], "skip_next": True}]


async def test_alarms_are_switched_by_their_name(hass, talk):
    _made, one, _other, first, _second, say = talk
    here = first.device.id
    early = {"id": "early", "name": "Früh", "time": "05:15", "enabled": False, "days": ["mon", "tue"]}
    night = {"id": "night", "name": "Spät-Schicht", "time": "21:00", "enabled": True, "days": ["fri"]}

    def has(*alarms):
        one.report("signed/alarms", {"alarms": list(alarms)})

    def switched(ident):
        return one.heard(f"set/alarm_{ident}")

    has(early, night)
    for text, language, on in (
        ("Schalte den Wecker Früh ein", "de", True), ("Schalte den Wecker Früh aus.", "de", False),
        ("Stell den Wecker früh an", "de", True), ("Deaktiviere den Wecker Früh", "de", False),
        ("Wecker Früh einschalten", "de", True), ("Wecker Früh ausschalten", "de", False),
        ("Turn on the Früh alarm", "en", True), ("Turn the Früh alarm off", "en", False),
        ("Turn my alarm called Früh on", "en", True), ("Lösche den Wecker Früh", "de", False),
    ):  # fmt: skip
        answer = {"de": ("Aus", "An", "Montag, Dienstag"), "en": ("Off", "On", "Monday, Tuesday")}[language]
        assert await say(text, here, language) == f"{answer[on]}: 05:15, {answer[2]}.", text
        assert switched("early")[-1] == ("ON" if on else "OFF")
    assert len(switched("early")) == 10
    assert await say("Mach den Wecker für die Spätschicht aus", here) == "Aus: 21:00, Freitag."
    assert await say("Schalte den Wecker Garten ein", here) == "Ich kenne keinen Wecker mit diesem Namen oder dieser Uhrzeit."
    assert await say("Turn off the house alarm", here, "en") == "I know no alarm with this name or time."
    assert one.heard("alarm/set") == []
    # By its time, and a new one where there is none.
    assert await say("Schalte den Wecker um 21 Uhr ein", here) == "An: 21:00, Freitag."
    assert await say("Schalte den Wecker um 7 ein", here) == "Der Wecker klingelt um 07:00 Uhr."
    assert await say("Stell den Wecker auf 21 Uhr ein", here) == "Der Wecker klingelt um 21:00 Uhr."
    assert [fields["id"] for fields in one.heard("alarm/set")] == ["voice_0700", "voice_2100"]
    # Two of that name.
    has(early, early | {"id": "other", "time": "06:00"})
    assert (await say("Schalte den Wecker Früh ein", here)).startswith("Es sind mehrere Wecker gestellt: 05:15")
    assert len(switched("early")) == 10
    # Its day is over.
    has(early | {"days": [], "date": "2020-01-01"})
    assert (await say("Schalte den Wecker Früh ein", here)).startswith("An: 05:15, ")
    assert one.heard("alarm/set")[-1] == {"id": "early", "enabled": True, "date": None}
    # While it rings it is only to be quiet.
    has(early | {"enabled": True})
    one.report("alarm/event", {"event_type": "ringing", "id": "early", "name": "Früh"})
    assert await say("Schalte den Wecker Früh aus", here) == "Okay."
    assert one.heard("alarm/command") == [{"command": "dismiss"}]
    assert len(switched("early")) == 10
    one.report("alarm/event", {"event_type": "dismissed", "id": "early", "name": "Früh"})
    one.deaf = True
    assert await say("Schalte den Wecker Früh aus", here) == "Das hat nicht geklappt."


async def test_an_alarm_is_promised_only_if_the_tablet_has_it(hass, talk):
    _made, one, _other, first, _second, say = talk
    here = first.device.id
    one.deaf = True
    assert await say("Weck mich um 7", here) == "Das hat nicht geklappt."
    one.report("signed/alarms", {"alarms": [{"id": "a", "time": "07:00", "enabled": True, "days": []}]})
    assert await say("Lösche alle Wecker", here) == "Das hat nicht geklappt."
    one.report("alarm/event", {"event_type": "ringing", "id": "a", "name": ""})
    assert await say("Stopp", here) == "Okay."
    # Deleted while it rang.
    one.report("signed/alarms", {"alarms": []})
    assert await say("Stopp", here) == NOTHING_RINGS
    before = len(one.heard("alarm/set"))
    one.say("availability", "offline")
    assert await say("Weck mich um 7", here) == "Das hat nicht geklappt."
    assert len(one.heard("alarm/set")) == before


async def test_the_display_by_voice(hass, talk, monkeypatch):
    _made, one, other, first, second, say = talk
    here = first.device.id
    one.say("state/display", '{"state":"ON","brightness":70}')
    assert await say("Macht das Display heller.", here) == "Okay."
    assert await say("dim the screen", here, "en") == "Okay."
    assert await say("Bildschirm auf fünfzig Prozent", here) == "Okay."
    assert await say("Set the brightness of the screen", here, "en") != "Okay."
    assert await say("Schalte den Bildschirm aus", here) == "Okay."
    assert await say("turn on the display", here, "en") == "Okay."
    values = [90, 50, 50]
    assert one.heard("set/display") == [*({"state": "ON", "brightness": value} for value in values), "OFF", "ON"]
    area = ar.async_get(hass).async_create("Küche")
    dr.async_get(hass).async_update_device(second.device.id, area_id=area.id)
    assert await say("Schalte das Display in der Küche aus", here) == "Okay."
    assert other.heard("set/display") == ["OFF"]
    # It needs the accessibility service, and says so.
    one.say("state/accessibility", "OFF")
    send = first.send

    async def refuse(what, payload):
        await send(what, payload)
        one.say("command/error", "set/display: the accessibility service of the launcher is off")

    monkeypatch.setattr(first, "send", refuse)
    assert (await say("Display aus", here)).startswith("Das Display lässt sich nicht ausschalten.")
    monkeypatch.setattr(first, "send", send)
    monkeypatch.setattr(sentences, "_REFUSAL", 0)
    assert await say("Display aus", here) == "Okay."
    assert await say("Nachtmodus an", here) == await say("turn off night mode", here, "en") == "Okay."
    assert one.heard("set/night_mode") == ["ON", "OFF"]
    assert await say("Geh zum Startbildschirm", here) == await say("go home", here, "en") == "Okay."
    assert one.heard("set/show") == ["apps", "apps"]


async def test_what_is_said_elsewhere_is_not_for_the_tablet(hass, talk, speaker):
    _made, one, other, _first, _second, say = talk
    for text in ("Display aus", "Nachtmodus an", "Startseite", "Spiel Musik", "Was läuft gerade", "Stopp"):
        assert await say(text, speaker) != "Okay."
    for what in ("set/display", "set/night_mode", "set/show", "alarm/command"):
        assert one.heard(what) == other.heard(what) == []


@pytest.fixture
def speaker(hass, house):
    """A loudspeaker that is no tablet."""
    entry = hass.config_entries.async_entries("mqtt")[0]
    return dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "speaker")}).id


async def test_music_by_voice(hass, talk, monkeypatch):
    made, one, _other, first, _second, say = talk
    here, played, resumed = first.device.id, [], []

    async def play(tablets, wanted):
        played.append(([tablet.id for tablet in tablets], wanted))

    async def resume(call):
        resumed.append(call.data["entity_id"])

    assert await say("Spiel Musik", here) == "Hier gibt es keine Musik zum Abspielen."
    hass.services.async_register("media_player", "media_play", resume)
    monkeypatch.setattr(made.music, "ready", lambda tablet: True)
    monkeypatch.setattr(made.music, "player_of", lambda tablet: "media_player.hall")
    monkeypatch.setattr(made.music, "play", play)
    made.music.items = [Item("Calm", "library://playlist/1", "playlist"), Item("News", "library://radio/1", "radio")]
    one.say("config", '{"player_entity": "media_player.hall"}')
    hass.states.async_set("media_player.hall", "idle")
    assert await say("Spiel etwas Musik", here) == "Das ist Calm."
    assert await say("play the radio", here, "en") == "This is News."
    assert played == [([first.id], "library://playlist/1"), ([first.id], "library://radio/1")]
    assert await say("Was läuft gerade?", here) == "Gerade läuft nichts."
    hass.states.async_set("media_player.hall", "playing", {"media_title": "Song", "media_artist": "[unknown]"})
    assert await say("Was läuft gerade?", here) == "Das ist Song."
    hass.states.async_set("media_player.hall", "paused", {"media_title": "Song", "media_artist": "Band"})
    assert await say("Musik an", here) == "Okay."
    assert len(resumed) == 1
    hass.states.async_set("media_player.hall", "playing", {"media_title": "Song", "media_artist": "Band"})
    assert await say("what song is this", here, "en") == "This is Song by Band."


async def test_display_and_alarms_are_no_lights_and_switches_of_the_room(hass, add_tablet):
    assert await async_setup_component(hass, "homeassistant", {})
    _one, tablet = await add_tablet()
    registry = er.async_get(hass)
    entry = hass.config_entries.async_entries("mqtt")[0]

    def add(domain, platform="mqtt"):
        return registry.async_get_or_create(domain, platform, "x", config_entry=entry, device_id=tablet.device.id).entity_id

    light, alarm, page, other = add("light"), add("switch"), add("select"), add("switch", "other")
    await hass.async_block_till_done()
    shown = {entity: async_should_expose(hass, "conversation", entity) for entity in (light, alarm, other)}
    assert shown == {light: False, alarm: False, other: True}
    assert "conversation" not in registry.async_get(page).options
    # Whoever wants it otherwise has the last word.
    async_expose_entity(hass, "conversation", light, True)
    tablet.voice.look()
    assert async_should_expose(hass, "conversation", light)
    # Nobody can be used to what has just come.
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"voice_taken_{tablet.id}") is None


async def test_who_used_them_by_voice_is_told_once(hass, add_tablet, monkeypatch):
    assert await async_setup_component(hass, "homeassistant", {})
    _one, tablet = await add_tablet()
    issues, ident = ir.async_get(hass), f"voice_taken_{tablet.id}"
    registry, entry = er.async_get(hass), hass.config_entries.async_entries("mqtt")[0]
    made = [
        registry.async_get_or_create(domain, "mqtt", key, config_entry=entry, device_id=tablet.device.id).entity_id
        for domain, key in (("light", "a"), ("switch", "b"), ("switch", "c"))
    ]
    await hass.async_block_till_done()
    # As if they had been there for long before us, and somebody had taken the last one back.
    monkeypatch.setattr(voice, "_IN_USE", timedelta(days=-1))
    for entity_id in made:
        registry.async_update_entity_options(entity_id, DOMAIN, None)
        async_expose_entity(hass, "conversation", entity_id, entity_id != made[2])
    tablet.voice.look()
    issue = issues.async_get_issue(DOMAIN, ident)
    assert issue.translation_placeholders == {"name": "Kitchen", "entities": f"`{made[0]}`, `{made[1]}`"}
    assert issue.is_persistent and issue.is_fixable
    assert isinstance(await repairs.async_create_fix_flow(hass, ident, None), ConfirmRepairFlow)
    ir.async_delete_issue(hass, DOMAIN, ident)
    tablet.voice.look()
    assert issues.async_get_issue(DOMAIN, ident) is None


async def test_which_tablet_is_meant(hass, talk):
    *_, say = talk
    assert await say("Wecker aus") == "Ich weiß nicht, welches Tablet gemeint ist."


async def test_pages_by_voice(hass, talk):
    made, one, other, first, second, say = talk
    made.showing.pages = [Page("House: Cameras (all)", "/house/cameras", ()), Page("House: Living | room", "/house/living", ())]
    for act in list(made.showing._changed):
        act()
    here = first.device.id
    assert await say("Show me the cameras all", here, "en") == "Okay."
    assert await say("zeigt mir die Uhr", here) == "Okay."
    assert await say("Zeig mir House Living room in Hall", here) == "Okay."
    assert one.heard("set/show") == [{"page": "dashboard", "path": "/house/cameras"}, "clock"]
    assert other.heard("set/show") == [{"page": "dashboard", "path": "/house/living"}]
    area = ar.async_get(hass).async_create("Küche")
    dr.async_get(hass).async_update_device(second.device.id, area_id=area.id)
    assert await say("zeig die Uhr in der Küche", here) == "Okay."
    assert other.heard("set/show")[-1] == "clock"
    await add_part(hass, made, "group", {"name": "Oben", "tablets": [first.entry.entry_id]})
    assert await say("zeig die Kacheln auf Oben", here) == "Okay."
    assert one.heard("set/show")[-1] == "apps"
    # Everything else stays Home Assistant's business.
    before = len(one.heard("set/show")) + len(other.heard("set/show"))
    await say("zeig mir das Wetter", here)
    assert len(one.heard("set/show")) + len(other.heard("set/show")) == before


async def test_telling_everybody(hass, talk, monkeypatch):
    made, _one, _other, first, _second, say = talk
    seen = []

    async def announce(tablets, payload, **more):
        seen.append(([tablet.name for tablet in tablets], payload["message"]))
        return {tablet.name: "heard" for tablet in tablets}

    monkeypatch.setattr(made, "announce", announce)
    assert await say("Sag allen, das Essen ist fertig", first.device.id) == "Ich habe es allen gesagt."
    assert await say("tell everyone dinner is ready", None, "en") == "I have told everybody."
    assert seen[0][0] == ["Hall"] and "Essen ist fertig" in seen[0][1]
    assert sorted(seen[1][0]) == ["Hall", "Kitchen"]
