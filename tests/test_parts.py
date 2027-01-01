# SPDX-License-Identifier: GPL-3.0-or-later
"""Options, groups and messages written once, and what follows from them on the tablets."""

import asyncio

import pytest
from homeassistant.data_entry_flow import InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.trigger import async_initialize_triggers, async_validate_trigger_config

from custom_components.kiolauncher import templates
from custom_components.kiolauncher.const import DOMAIN, HOUSE

ENTITY = "binary_sensor.window"


@pytest.fixture
async def house(hass, add_tablet):
    """Two tablets and the entry for both, which the first one has made."""
    one, first = await add_tablet()
    other, second = await add_tablet("m4n5b6v7", "Hall")
    await hass.async_block_till_done()
    made = hass.data[HOUSE]
    assert made.entry is not None
    return made, one, other, first, second


async def walk(flows, handler, context, *answers):
    """Go through an assistant; a text chooses from a menu."""
    result = await flows.async_init(handler, context=context)
    for answer in answers:
        given = {"next_step_id": answer} if isinstance(answer, str) else answer
        result = await flows.async_configure(result["flow_id"], given)
    return result


async def add_part(hass, house, kind, *answers):
    result = await walk(hass.config_entries.subentries, (house.entry.entry_id, kind), {"source": "user"}, *answers)
    await hass.async_block_till_done()
    return result


async def call(hass, action, fields, answer=False):
    return await hass.services.async_call(DOMAIN, action, fields, blocking=True, return_response=answer)


async def test_quiet_times(hass, house):
    made, one, _, first, _ = house
    flows = hass.config_entries.options
    result = await walk(flows, first.entry.entry_id, {}, {"quiet": "times", "then": "silent", "announce_volume": 30})
    assert result["step_id"] == "times"
    result = await flows.async_configure(result["flow_id"], {"from": "00:00:00", "until": "00:00:00"})
    assert result["type"] == "create_entry"
    assert first.entry.options["quiet"] == {"mode": "times", "then": "silent", "from": "00:00:00", "until": "00:00:00"}
    assert first.entry.options["announce_volume"] == 30
    assert made.courier.is_quiet(first)
    await call(hass, "send_message", {"device_id": first.device.id, "message": "Psst"})
    assert one.heard("notify")[-1]["wake"] is False
    await walk(flows, first.entry.entry_id, {}, {"quiet": "never", "then": "wait"})
    assert "announce_volume" not in first.entry.options
    assert not made.courier.is_quiet(first)


async def test_quiet_while_something_is_on(hass, house):
    made, _, _, first, _ = house
    flows = hass.config_entries.options
    result = await walk(flows, first.entry.entry_id, {}, {"quiet": "entity", "then": "wait"}, {"entity": "input_boolean.sleep"})
    assert result["type"] == "create_entry"
    assert not made.courier.is_quiet(first)
    hass.states.async_set("input_boolean.sleep", "on")
    assert made.courier.is_quiet(first)


async def test_options_for_all(hass, house):
    made, *_ = house
    fields = {"phones": [], "sound": "/local/gong.mp3", "check_updates": False}
    assert (await walk(hass.config_entries.options, made.entry.entry_id, {}, fields))["type"] == "create_entry"
    await hass.async_block_till_done()
    assert made.entry.options == fields
    await walk(hass.config_entries.options, made.entry.entry_id, {}, {"phones": [], "check_updates": True})
    await hass.async_block_till_done()
    assert made.entry.options == {"phones": [], "check_updates": True}


async def test_group(hass, house):
    made, one, other, first, second = house
    tablets = [second.entry.entry_id]
    result = await add_part(hass, made, "group", {"name": "Upstairs", "tablets": []})
    assert result["errors"] == {"tablets": "no_tablets"}
    result = await add_part(hass, made, "group", {"name": "Upstairs", "tablets": tablets})
    assert result["type"] == "create_entry"
    result = await add_part(hass, made, "group", {"name": "upstairs ", "tablets": tablets})
    assert result["errors"] == {"name": "name_taken"}
    group = next(iter(made.groups()))
    assert made.members(group) == [second]
    entities = er.async_get(hass)
    switch = next(
        entry for entry in er.async_entries_for_config_entry(entities, made.entry.entry_id)
        if entry.config_subentry_id == group and entry.translation_key == "displays"
    )
    await call(hass, "send_message", {"device_id": switch.device_id, "message": "Hello"})
    assert other.heard("notify")[-1]["message"] == "Hello"
    assert one.heard("notify") == []
    context = {"source": "reconfigure", "subentry_id": group}
    both = [first.entry.entry_id, second.entry.entry_id]
    result = await walk(
        hass.config_entries.subentries, (made.entry.entry_id, "group"), context, {"name": "Upstairs", "tablets": both}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert set(made.members(group)) == {first, second}


@pytest.mark.parametrize("language", ["en", "de"])
def test_the_ready_ones_fit(hass, language):
    hass.states.async_set("sensor.thing", "12.7", {"friendly_name": "Küche"})
    for key, data in templates.ready(language).items():
        built = templates.payload(data, templates.fields(hass, data | {"entity": "sensor.thing"}), "x")
        assert "Küche" in str(built), key
        assert "{" not in (built.get("text") or built["title"] + built["message"])


async def window(hass, house, **when):
    """A line on the clock while the window is open."""
    text = {"name": "Window", "kind": "clock", "message": "{{ name }}: {{ state }}", "tone": "warning"}
    result = await add_part(hass, house, "message", {"start": "own"}, text, {"entity": ENTITY, **when})
    assert result["step_id"] == "check", result
    shown = result["description_placeholders"]
    await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done()
    return shown


async def test_a_line_comes_and_goes_with_its_occasion(hass, house):
    made, one, other, *_ = house
    hass.states.async_set(ENTITY, "off", {"friendly_name": "Bath"})
    assert (await window(hass, made))["text"] == "Bath: off"
    assert one.heard("clock/item") == []
    hass.states.async_set(ENTITY, "on", {"friendly_name": "Bath"})
    await hass.async_block_till_done()
    line = one.heard("clock/item")[-1]
    assert (line["text"], line["tone"]) == ("Bath: on", "warning")
    assert other.heard("clock/item") == [line]
    # A new name is shown, a mere repetition is not sent.
    hass.states.async_set(ENTITY, "on", {"friendly_name": "Bath room"})
    hass.states.async_set(ENTITY, "on", {"friendly_name": "Bath room", "battery": 3})
    await hass.async_block_till_done()
    assert [sent["text"] for sent in one.heard("clock/item")] == ["Bath: on", "Bath room: on"]
    # One that was away gets it again.
    one.say("availability", "offline")
    one.say("availability", "online")
    await hass.async_block_till_done()
    assert len(one.heard("clock/item")) == 3
    assert len(other.heard("clock/item")) == 2
    # Not known is not over.
    hass.states.async_set(ENTITY, "unavailable")
    await hass.async_block_till_done()
    assert len(other.heard("clock/item")) == 2
    hass.states.async_set(ENTITY, "off")
    await hass.async_block_till_done()
    assert other.heard("clock/item")[-1] == {"id": line["id"]}


async def test_an_occasion_that_is_over_too_soon(hass, house):
    made, one, *_ = house
    await window(hass, made, **{"for": {"minutes": 10}})
    hass.states.async_set(ENTITY, "on")
    await hass.async_block_till_done()
    hass.states.async_set(ENTITY, "off")
    await hass.async_block_till_done()
    assert one.heard("clock/item") == []


async def test_a_card_does_not_come_again_after_a_restart(hass, house):
    made, one, *_ = house
    hass.states.async_set("sensor.cell", "50")
    text = {"name": "Cell", "kind": "card", "title": "Cell", "message": "{{ state }} %", "progress": "{{ state }}"}
    when = {"entity": "sensor.cell", "below": 20}
    await add_part(hass, made, "message", {"start": "own"}, text, when, "save")
    hass.states.async_set("sensor.cell", "19")
    await hass.async_block_till_done()
    assert one.heard("notify")[-1]["message"] == "19 %"
    hass.states.async_set("sensor.cell", "18")
    await hass.async_block_till_done()
    assert one.heard("notify")[-1] == {"id": one.heard("notify")[0]["id"], "update": True, "progress": 18}
    await hass.config_entries.async_reload(made.entry.entry_id)
    await hass.async_block_till_done()
    assert len(one.heard("notify")) == 2
    hass.states.async_set("sensor.cell", "60")
    await hass.async_block_till_done()
    assert one.heard("notify")[-1]["message"] == ""


async def test_what_cannot_be_read(hass, house):
    made, *_ = house
    with pytest.raises(InvalidData):
        await add_part(hass, made, "message", {"start": "own"}, {"name": "A", "kind": "card", "message": "{{ name"})
    result = await add_part(hass, made, "message", {"start": "own"}, {"name": "A", "kind": "card"})
    assert result["errors"] == {"message": "empty_message"}
    fields = {"name": "A", "kind": "card", "message": "x"}
    result = await add_part(hass, made, "message", {"start": "own"}, fields, {"state": "on", "below": 3})
    assert result["errors"] == {"below": "state_or_below"}


async def test_sent_by_name(hass, house):
    made, one, other, first, second = house
    text = {"name": "Parcel", "kind": "card", "title": "Parcel for {{ who }}", "message": "{{ 1 + 1 }}", "buttons": ["OK"]}
    when = {"tablets": [second.entry.entry_id]}
    result = await add_part(hass, made, "message", {"start": "parcel"}, text, when, "test")
    assert "Hall" in result["description_placeholders"]["sent"]
    assert other.heard("notify")[-1]["id"] == "template_test"
    await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done()
    sent = await call(hass, "send_template", {"template": "parcel", "variables": {"who": "Anna"}}, True)
    card = other.heard("notify")[-1]
    assert (card["title"], card["message"], card["id"]) == ("Parcel for Anna", "2", sent["message_id"])
    assert one.heard("notify") == []
    # Elsewhere, and with a text that is taken as it is.
    await call(hass, "send_template", {"template": "Parcel", "device_id": first.device.id, "message": "{{ 1 }}"})
    assert one.heard("notify")[-1]["message"] == "{{ 1 }}"
    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, "send_template", {"template": "Letter"})
    assert raised.value.translation_key == "no_template"


async def test_triggers(hass, house):
    _, one, other, first, _ = house
    seen = []

    async def act(variables, context=None):
        seen.append(variables["trigger"])

    configs = [
        {"trigger": "kiolauncher.message_answered", "options": {"button": "yes"}},
        {"trigger": "kiolauncher.alarm", "options": {"what": "ringing"}, "target": {"device_id": first.device.id}},
    ]
    configs = await async_validate_trigger_config(hass, cv.TRIGGER_SCHEMA(configs))
    stop = await async_initialize_triggers(hass, configs, act, DOMAIN, "test", lambda *args, **more: None)
    asked = {"device_id": [first.device.id], "message": "?", "buttons": ["Yes", "No"], "message_id": "q"}
    await call(hass, "send_message", asked)
    one.say("notify/response", '{"event_type": "action", "id": "q", "action": "yes"}')
    await hass.async_block_till_done()
    assert seen == []
    one.report("notify/response", {"event_type": "action", "id": "q", "action": "yes"})
    await hass.async_block_till_done()
    assert (seen[-1]["message_id"], seen[-1]["button"], seen[-1]["tablet"]) == ("q", "yes", "Kitchen")
    other.report("alarm/event", {"event_type": "ringing", "id": "work"})
    await hass.async_block_till_done()
    assert len(seen) == 1
    one.report("alarm/event", {"event_type": "ringing", "id": "work"})
    await hass.async_block_till_done()
    assert seen[-1]["event"]["id"] == "work"
    stop()


async def test_entities(hass, house, caplog):
    made, one, other, *_ = house
    names = hass.states.async_entity_ids(["select", "switch", "text", "sensor"])
    assert len(names) >= 9, sorted(names)
    assert "Detected that custom integration" not in caplog.text
    text = next(entity_id for entity_id in names if entity_id.startswith("text."))
    saying = asyncio.ensure_future(
        hass.services.async_call("text", "set_value", {"entity_id": text, "value": "Dinner"}, blocking=True)
    )
    await asyncio.sleep(0.01)
    for fake in (one, other):
        said = fake.heard("announce")[-1]
        assert said["message"] == "Dinner"
        fake.report("announce/result", {"id": said["id"], "heard": fake is one, **({} if fake is one else {"problem": "busy"})})
    await saying
    await asyncio.sleep(0.01)
    assert made.last_announcement == {"Kitchen": "heard", "Hall": "busy"}


