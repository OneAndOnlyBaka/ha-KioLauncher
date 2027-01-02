# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from custom_components.kiolauncher import keyfile
from custom_components.kiolauncher.const import DOMAIN, HOUSE
from custom_components.kiolauncher.tablet import now_ms
from tests.conftest import KEY, FakeTablet, make_entry


async def test_a_tablet_is_asked_to_try_the_key(add_tablet, tmp_path: Path):
    fake, tablet = await add_tablet()
    assert fake.heard("set/check_signature") == ["PRESS"]
    assert tablet.online
    assert tablet.key_fits is None
    fake.report("state/signature", {"state": "OK"}, now_ms() - 10**9)
    assert tablet.key_fits
    fake.key = "0" * 64
    fake.report("state/signature", {"state": "OK"})
    assert tablet.key_fits is False
    assert fake.topic in keyfile.keys((tmp_path / "custom_templates" / keyfile.NAME).read_text())


async def test_only_what_it_signed_counts(add_tablet):
    fake, tablet = await add_tablet()
    heard = []
    tablet.listen("answer", lambda of, fields: heard.append(fields))
    fake.say("notify/response", '{"event_type":"action","id":"door","action":"open"}')
    fake.report("notify/response", {"event_type": "action", "id": "door"}, now_ms() - 61_000)
    sealed = fake.sealed("notify/response", {"event_type": "action", "id": "door", "action": "open"})
    fake.say("announce/result", sealed)
    assert heard == []
    # As one that was put at the broker to be heard again after a start.
    fake.broker.say(f"{fake.topic}/notify/response", sealed, True)
    assert heard == []
    fake.say("notify/response", sealed)
    fake.say("notify/response", sealed)
    assert heard == [{"event_type": "action", "id": "door", "action": "open"}]


async def test_lists_and_states(add_tablet):
    fake, tablet = await add_tablet()
    changes = []
    tablet.on_change(lambda: changes.append(1))
    fake.say("signed/alarms", '{"alarms":[]}')
    assert tablet.alarms is None
    assert not tablet.signs
    now = now_ms()
    fake.report("signed/alarms", {"alarms": [{"id": "a"}]}, now)
    fake.report("signed/alarms", {"alarms": []}, now - 5)
    fake.report("signed/timers", {"timers": "x"})
    fake.report("signed/timers", {"timers": [1]})
    assert tablet.alarms == [{"id": "a"}]
    assert tablet.timers is None
    fake.report("signed/call", {"state": "ringing"})
    assert tablet.signed == {"call": "ringing"}
    fake.say("state/page", "clock")
    fake.say("config", '{"mode":"wall"}')
    fake.say("config", "no json")
    fake.say("config", "[]")
    assert tablet.states == {"page": "clock"}
    assert tablet.config == {"mode": "wall"}
    assert len(changes) == 4


async def test_a_list_from_a_few_minutes_ago_shows_that_it_signs(add_tablet):
    fake, tablet = await add_tablet()
    topic, minute = f"{fake.topic}/signed/alarms", 60_000
    for minutes, signs in ((15, False), (4, True)):
        fake.broker.say(topic, fake.sealed("signed/alarms", {"alarms": [{"id": "a"}]}, now_ms() - minutes * minute), True)
        assert tablet.signs is signs
        # It may have changed since then, so nobody goes by it.
        assert tablet.alarms is None


async def test_the_house_hears_of_all_tablets(hass, add_tablet):
    one, first = await add_tablet()
    house = hass.data[HOUSE]
    heard = []
    stop = house.listen("answer", lambda of, fields: heard.append((of.id, fields["id"])))
    two, second = await add_tablet("m4n5b6v7", "Hall")
    one.report("notify/response", {"id": "1"})
    two.report("notify/response", {"id": "2"})
    assert heard == [("k3m8p2q7", "1"), ("m4n5b6v7", "2")]
    assert house.pick([second.entry.entry_id, "gone"]) == [second]
    assert first.name == "Kitchen"
    await hass.config_entries.async_unload(second.entry.entry_id)
    assert second.entry.state is ConfigEntryState.NOT_LOADED
    assert list(house.tablets.values()) == [first]
    stop()
    one.report("notify/response", {"id": "3"})
    assert len(heard) == 2


async def test_an_event_does_not_count_again_after_a_reload(hass, add_tablet):
    fake, tablet = await add_tablet()
    heard = []
    hass.data[HOUSE].listen("answer", lambda of, fields: heard.append(fields["id"]))
    sealed = fake.sealed("notify/response", {"event_type": "action", "id": "door", "action": "open"})
    fake.say("notify/response", sealed)
    await hass.config_entries.async_reload(tablet.entry.entry_id)
    await hass.async_block_till_done()
    fake.say("notify/response", sealed)
    fake.report("notify/response", {"event_type": "action", "id": "other", "action": "open"})
    assert heard == ["door", "other"]


async def test_a_tablet_with_a_topic_of_its_own(hass, add_tablet):
    area = ar.async_get(hass).async_create("Hall")
    fake, tablet = await add_tablet(topic="firehd8", area=area.id)
    assert fake.topic == tablet.topic == "firehd8"
    assert (tablet.name, tablet.area_id, tablet.online) == ("Kitchen", area.id, True)
    await tablet.send("notify", {"message": "Hello"})
    assert fake.heard("notify") == [{"message": "Hello"}]


@pytest.mark.parametrize("topic", ["firehd8", "Wall_1"])
async def test_an_entry_that_took_the_topic_for_the_id_is_put_right(hass, broker, topic):
    """Builds up to 1.0.0-feature.3 stored it like this, and it was never loaded."""
    registry = dr.async_get(hass)
    registry.async_get_or_create(
        config_entry_id=broker.entry.entry_id, identifiers={("mqtt", "kiolauncher_k3m8p2q7")}, name="Kitchen"
    )
    entry = make_entry(DOMAIN, {"device_id": topic, "topic": topic, "key": KEY}, None, topic, "Kitchen")
    await hass.config_entries.async_add(entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.unique_id == topic
    FakeTablet(broker, "k3m8p2q7", topic=topic).announce()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED, entry.reason
    assert (entry.unique_id, entry.data["device_id"], entry.data["topic"]) == ("k3m8p2q7", "k3m8p2q7", topic)


async def test_an_entry_does_not_become_a_second_one_of_the_same_tablet(hass, broker, add_tablet):
    await add_tablet()
    FakeTablet(broker, "k3m8p2q7", topic="firehd8").announce()
    entry = make_entry(DOMAIN, {"device_id": "firehd8", "topic": "firehd8", "key": KEY}, None, "firehd8", "Old")
    await hass.config_entries.async_add(entry)
    assert (entry.state, entry.unique_id) == (ConfigEntryState.SETUP_RETRY, "firehd8")
