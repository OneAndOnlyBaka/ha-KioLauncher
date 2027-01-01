# SPDX-License-Identifier: GPL-3.0-or-later
"""The voice assistant of a tablet, and the sentences that come along."""

import json
from datetime import timedelta

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher.pages import Page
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


@pytest.fixture
async def talk(hass, house):
    """Two tablets, and a voice assistant that can be spoken to."""
    made, one, other, first, second = house
    hass.config.components.add("homeassistant")
    assert await async_setup_component(hass, "conversation", {})
    await hass.async_block_till_done()
    made.sentences.stop()
    made.sentences.start()

    async def say(text, device=None, language="de"):
        result = await conversation.async_converse(hass, text, None, Context(), language=language, device_id=device)
        return result.response.speech["plain"]["speech"]

    return made, one, other, first, second, say


async def test_alarms_by_voice(hass, talk):
    _made, one, other, first, _second, say = talk
    here = first.device.id
    assert await say("Wecker aus", here) == "Okay."
    assert await say("schlummern", here) == "Okay."
    assert await say("Turn off the alarm!", here, "en") == "Okay."
    assert [fields["command"] for fields in one.heard("alarm/command")] == ["dismiss", "snooze", "dismiss"]
    assert await say("Weck mich um halb acht", here) == "Der Wecker klingelt um 07:30 Uhr."
    assert await say("wake me up tomorrow at 6:15 am", here, "en") == "The alarm rings at 06:15."
    tomorrow = (dt_util.now() + timedelta(days=1)).date().isoformat()
    assert one.heard("alarm/set") == [
        {"id": "voice_0730", "time": "07:30", "enabled": True, "date": None},
        {"id": "voice_0615", "time": "06:15", "enabled": True, "date": tomorrow},
    ]
    assert await say("Weck mich um bald", here) == "Ich habe die Uhrzeit nicht verstanden."
    assert await say("Sleeptimer dreißig Minuten", here) == "Der Sleeptimer endet in 30 Minuten."
    assert await say("Sleeptimer aus", here) == "Der Sleeptimer ist aus."
    assert one.heard("set/sleep_timer") == ["30", "0"]
    assert other.heard("alarm/set") == []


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
    assert await say("zeig mir die Uhr", here) == "Okay."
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
