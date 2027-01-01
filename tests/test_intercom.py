# SPDX-License-Identifier: GPL-3.0-or-later
"""The intercom of the house with tablets that sign, and its doors."""

import asyncio

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher.const import DOMAIN
from custom_components.kiolauncher.exchange import party_id
from custom_components.kiolauncher.tablet import now_ms
from tests.conftest import add_part, walk

ALWAYS = {"reachable": "always", "calls": "always", "doors": "always"}


async def take_part(hass, tablet, *more, **fields):
    flows = hass.config_entries.options
    result = await walk(flows, tablet.entry.entry_id, {}, "intercom", {"on": True, **ALWAYS, **fields}, *more)
    assert result["type"] == "create_entry", result
    hass.data["kiolauncher"].changed()
    await hass.async_block_till_done()


@pytest.fixture
async def both(hass, house):
    """Two tablets that take part."""
    made, one, other, first, second = house
    await take_part(hass, first, name="Cook")
    await take_part(hass, second)
    return made, one, other, first, second


async def add_door(hass, house, where=None, **fields):
    fields = {"name": "Street", "buttons": ["Open", "Light"], **fields}
    result = await add_part(hass, house, "door", fields, {"ring_time": 45, **(where or {})})
    if result["type"] == "menu":
        result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    return next(iter(house.intercom.doors().values()))


def told(fake, command):
    return [sent for sent in fake.heard("intercom/command") if sent["command"] == command]


async def test_the_list_of_whom_to_call(hass, both):
    _, one, other, first, second = both
    a, b = party_id(first.topic), party_id(second.topic)
    assert told(one, "targets")[-1]["targets"] == [{"id": b, "name": "Hall"}]
    assert told(other, "targets")[-1]["targets"] == [{"id": a, "name": "Cook"}]
    # Who is away or wants to be left alone is not on it.
    other.say("availability", "offline")
    await hass.async_block_till_done()
    assert told(one, "targets")[-1]["targets"] == []
    other.say("availability", "online")
    await hass.async_block_till_done()
    assert told(one, "targets")[-1]["targets"] == [{"id": b, "name": "Hall"}]
    await take_part(hass, second, {"entity": "input_boolean.day"}, reachable="entity")
    hass.states.async_set("input_boolean.day", "off")
    await hass.data["kiolauncher"].intercom._on_minute(dt_util.now())
    await hass.async_block_till_done()
    assert told(one, "targets")[-1]["targets"] == []
    # It can still call out.
    assert told(other, "targets")[-1]["targets"] == [{"id": a, "name": "Cook"}]


async def test_one_that_never_took_part_is_left_to_the_blueprint(hass, house):
    _, one, _, first, _ = house
    hass.data["kiolauncher"].changed()
    await hass.async_block_till_done()
    assert one.heard("intercom/command") == []
    await take_part(hass, first)
    await take_part(hass, first, on=False)
    assert told(one, "targets")[-1]["targets"] == []


async def test_a_call(hass, both):
    _, one, other, first, second = both
    a, b = party_id(first.topic), party_id(second.topic)
    one.say("intercom/event", '{"event_type":"call","id":"c0","target":"' + b + '"}')
    await hass.async_block_till_done()
    assert told(other, "ring") == []
    one.report("intercom/event", {"event_type": "call", "id": "c1", "target": b})
    await hass.async_block_till_done()
    ring = told(other, "ring")[-1]
    assert (ring["id"], ring["name"], ring["panel"]) == (f"c1.{a}.{b}", "Cook", True)
    assert told(one, "reached")
    other.report("intercom/signal", {"id": ring["id"], "type": "offer", "sdp": "v=0"})
    await hass.async_block_till_done()
    assert told(one, "signal")[-1]["id"] == "c1"


async def test_who_is_put_on_hold_hears_of_it(hass, both):
    _, one, other, first, second = both
    a, b = party_id(first.topic), party_id(second.topic)
    before = now_ms()
    for kind, on in (("held", True), ("resumed", False)):
        one.report("intercom/event", {"event_type": kind, "id": "c1", "target": b, "peer": b})
        await hass.async_block_till_done()
        hold = told(other, "hold")[-1]
        # Without a time the launcher does not take it.
        assert before <= hold.pop("at") <= now_ms()
        assert hold == {"command": "hold", "on": on, "from": a, "id": f"c1.{a}.{b}"}


async def test_a_door_rings_until_somebody_answers(hass, both):
    made, one, other, *_ = both
    seen = []
    made.intercom.on_door(lambda door, what, fields: seen.append((what, fields.get("label"))))
    door = await add_door(hass, made)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, door.subentry_id), made.entry.entry_id)
    assert device is not None
    fields = {"door": device.id}
    assert await hass.services.async_call(DOMAIN, "ring", fields, blocking=True, return_response=True) == {
        "tablets": ["Kitchen", "Hall"]
    }
    ring = told(one, "ring")[-1]
    assert (ring["name"], [button["label"] for button in ring["actions"]]) == ("Street", ["Open", "Light"])
    one.report("intercom/event", {"event_type": "answered", "id": ring["id"]})
    await hass.async_block_till_done()
    assert told(other, "end")[-1] == {"command": "end", "id": ring["id"], "reason": "taken"}
    assert told(one, "end") == []
    one.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b2"})
    one.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b9"})
    # Too old: somebody may have held it back.
    one.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b1"}, time=1)
    one.report("intercom/event", {"event_type": "ended", "id": ring["id"], "reason": "hung_up"})
    await hass.async_block_till_done()
    assert seen == [("ring", None), ("answered", None), ("button", "Light"), ("ended", None)]
    # After a restart of Home Assistant a button still counts.
    made.intercom._rings.clear()
    other.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b1"})
    assert seen[-1] == ("button", "Open")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "ring", {"door": "Cellar"}, blocking=True)


async def test_a_button_counts_only_from_a_tablet_of_the_door(hass, both):
    made, one, other, first, _ = both
    seen = []
    made.intercom.on_door(lambda door, what, fields: seen.append(what))
    door = await add_door(hass, made, {"tablets": [first.entry.entry_id]})
    await made.intercom.ring(door)
    ring = told(one, "ring")[-1]
    assert told(other, "ring") == []
    other.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b1"})
    made.intercom._rings.clear()
    other.report("intercom/event", {"event_type": "action", "id": ring["id"], "action": "b1"}, time=None)
    assert seen == ["ring"]


async def test_others_ring_if_nobody_answers(hass, both, monkeypatch):
    made, one, other, first, second = both
    later = []

    def call_later(hass, delay, act):
        later.append((delay, act))
        return lambda: None

    monkeypatch.setattr("custom_components.kiolauncher.intercom.async_call_later", call_later)
    where = {"tablets": [first.entry.entry_id], "more_tablets": [second.entry.entry_id], "more_after": {"seconds": 15}}
    door = await add_door(hass, made, where)
    await made.intercom.ring(door)
    assert [delay for delay, _ in later] == [15, 47]
    one.report("intercom/event", {"event_type": "declined", "id": told(one, "ring")[-1]["id"]})
    await later[0][1](dt_util.utcnow())
    assert told(other, "ring")[-1]["timeout"] == 30


async def test_pushing_again_does_not_keep_the_others_from_ringing(hass, both, monkeypatch):
    made, _, _, first, second = both
    later = []

    def call_later(hass, delay, act):
        later.append(delay)
        return lambda: None

    monkeypatch.setattr("custom_components.kiolauncher.intercom.async_call_later", call_later)
    where = {"tablets": [first.entry.entry_id], "more_tablets": [second.entry.entry_id], "more_after": {"seconds": 15}}
    door = await add_door(hass, made, where)
    await made.intercom.ring(door)
    for waited in (10, 20):
        (ring,) = made.intercom._rings.values()
        ring.begun, ring.first = ring.begun - 10, ring.first - 10
        later.clear()
        await made.intercom.ring(door)
        assert later[0] == pytest.approx(max(0, 15 - waited), abs=0.5)


async def test_a_ring_at_one_tablet_does_not_keep_the_bell_from_the_others(hass, both):
    made, one, other, first, _ = both
    door = await add_door(hass, made)
    await made.intercom.ring(door, [first])
    assert told(other, "ring") == []
    await made.intercom.ring(door)
    await made.intercom.ring(door)
    assert (len(told(one, "ring")), len(told(other, "ring"))) == (2, 1)


async def test_who_pushes_again_does_not_call_twice(hass, both, monkeypatch):
    made, one, other, *_ = both
    door = await add_door(hass, made)
    await made.intercom.ring(door)
    first = told(one, "ring")[-1]["id"]
    one.report("intercom/event", {"event_type": "declined", "id": first})
    await hass.async_block_till_done()
    monkeypatch.setattr("custom_components.kiolauncher.intercom._SAME_RING", 0)
    await made.intercom.ring(door)
    assert [ring["id"] for ring in told(other, "ring")] == [first, first]
    # Whoever has sent the visitor away hears that they are still there.
    assert [ring["id"] for ring in told(one, "ring")] == [first, first]
    assert list(made.intercom._rings) == [first]
    one.report("intercom/event", {"event_type": "answered", "id": first})
    await hass.async_block_till_done()
    monkeypatch.setattr("custom_components.kiolauncher.intercom.now_ms", lambda: 1)
    await made.intercom.ring(door)
    assert told(other, "ring")[-1]["id"] != first


async def test_times_for_doors(hass, both):
    made, one, other, first, _ = both
    await take_part(hass, first, doors="never")
    door = await add_door(hass, made)
    assert [tablet.name for tablet in await made.intercom.ring(door)] == ["Hall"]
    assert told(one, "ring") == []
    assert told(other, "ring")


async def test_says_whether_the_door_is_open(hass, both):
    made, one, *_ = both
    hass.states.async_set("lock.street", "locked")
    door = await add_door(hass, made, confirm="lock.street")
    await made.intercom.ring(door)
    one.report("intercom/event", {"event_type": "action", "id": told(one, "ring")[-1]["id"], "action": "b1"})
    await hass.async_block_till_done()
    assert told(one, "note") == []
    hass.states.async_set("lock.street", "unlocked")
    await hass.async_block_till_done()
    assert told(one, "note") == [{"command": "note", "id": told(one, "ring")[-1]["id"], "text": "The door is open."}]


async def test_says_so_if_the_door_stays_shut(hass, both, monkeypatch):
    made, one, *_ = both
    monkeypatch.setattr("custom_components.kiolauncher.intercom._CONFIRM_WITHIN", 0.05)
    hass.states.async_set("lock.street", "locked")
    door = await add_door(hass, made, confirm="lock.street")
    await made.intercom.ring(door)
    one.report("intercom/event", {"event_type": "action", "id": told(one, "ring")[-1]["id"], "action": "b1"})
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert [note["text"] for note in told(one, "note")] == ["The door has not confirmed that it is open."]


async def test_an_old_call_is_put_away(hass, both, monkeypatch):
    made, one, *_ = both
    monkeypatch.setattr("custom_components.kiolauncher.intercom._KEEP", 0.05)
    door = await add_door(hass, made)
    await made.intercom.ring(door)
    one.report("intercom/event", {"event_type": "answered", "id": told(one, "ring")[-1]["id"]})
    await hass.async_block_till_done()
    assert made.intercom._rings
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert not made.intercom._rings


async def test_cameras_while_a_door_calls_by_telephone(hass, both):
    made, one, other, *_ = both
    await add_door(hass, made, sip=["20", "Street door"], cameras=["camera.garden"])
    one.report("signed/caller", {"state": "street door"})
    one.report("signed/call", {"state": "ringing"})
    await hass.async_block_till_done()
    card = one.heard("notify")[-1]
    assert (card["call"], card["media"]) == ("only", [{"camera": "camera.garden"}])
    one.report("signed/call", {"state": "idle"})
    await hass.async_block_till_done()
    assert one.heard("notify")[-1] == {"id": card["id"], "message": ""}
    other.report("signed/caller", {"state": "Grandma"})
    other.report("signed/call", {"state": "ringing"})
    await hass.async_block_till_done()
    assert other.heard("notify") == []


async def test_the_door_assistant(hass, both):
    made, *_ = both
    late = {"ring_time": 30, "more_tablets": [both[3].entry.entry_id], "more_after": {"seconds": 25}}
    result = await add_part(hass, made, "door", {"name": "Street", "camera": "camera.none"}, late)
    assert result["errors"] == {"more_after": "too_late"}
    flows = hass.config_entries.subentries
    result = await flows.async_configure(result["flow_id"], {"ring_time": 30, "more_tablets": []})
    assert result["step_id"] == "camera_gone"
    result = await flows.async_configure(result["flow_id"], {"next_step_id": "again"})
    assert result["step_id"] == "camera_gone"


