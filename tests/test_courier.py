# SPDX-License-Identifier: GPL-3.0-or-later
"""Messages and announcements on their way to tablets that sign as the launcher does."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher.const import DOMAIN, HOUSE

ALWAYS_QUIET = {"quiet": {"mode": "always"}}


@pytest.fixture
async def two(hass, add_tablet):
    """A tablet in the kitchen and one in the hall."""
    areas = ar.async_get(hass)
    kitchen, hall = areas.async_create("Kitchen"), areas.async_create("Hall")
    one, first = await add_tablet(area=kitchen.id)
    other, second = await add_tablet("m4n5b6v7", "Hall", area=hall.id)
    await hass.async_block_till_done()
    return one, other, first, second


def everywhere(*tablets):
    return {"device_id": [tablet.device.id for tablet in tablets]}


async def call(hass, action, fields, answer=False):
    return await hass.services.async_call(DOMAIN, action, fields, blocking=True, return_response=answer)


async def test_answered_once_gone_everywhere(hass, two):
    one, other, first, second = two
    heard = []
    hass.data[HOUSE].courier.on_answer(lambda tablet, fields: heard.append((tablet, fields["action"])))
    fields = {**everywhere(first, second), "message": "Open?", "buttons": ["Yes"], "wait_for_answer": True}
    asked = asyncio.ensure_future(call(hass, "send_message", fields, True))
    await asyncio.sleep(0.01)
    card = one.heard("notify")[0]
    assert card["actions"] == [{"id": "yes", "label": "Yes"}]
    assert other.heard("notify") == [card]
    other.report("notify/response", {"event_type": "action", "id": card["id"], "action": "yes"})
    # A moment later, before the card was gone.
    one.report("notify/response", {"event_type": "action", "id": card["id"], "action": "yes"})
    assert await asked == {"message_id": card["id"], "button": "yes", "tablet": "Hall"}
    await hass.async_block_till_done()
    assert one.heard("notify")[1:] == [{"id": card["id"], "message": ""}]
    assert len(other.heard("notify")) == 1
    assert heard == [(second, "yes")]


async def test_closing_a_question_leaves_it_to_the_others(hass, two):
    one, other, first, second = two
    await call(hass, "send_message", {**everywhere(first, second), "message": "Open?", "buttons": ["Yes"], "message_id": "q"})
    one.report("notify/response", {"event_type": "dismissed", "id": "q"})
    await hass.async_block_till_done()
    assert len(other.heard("notify")) == 1
    # A mere notice has been read then.
    await call(hass, "send_message", {**everywhere(first, second), "message": "Read me", "message_id": "n"})
    one.report("notify/response", {"event_type": "dismissed", "id": "n"})
    await hass.async_block_till_done()
    assert other.heard("notify")[-1] == {"id": "n", "message": ""}


async def test_nobody_answers(hass, two):
    one, other, first, second = two
    fields = {**everywhere(first, second), "message": "Open?", "buttons": ["Yes"], "wait_for_answer": True, "message_id": "q"}
    asked = asyncio.ensure_future(call(hass, "send_message", fields, True))
    await asyncio.sleep(0.01)
    assert one.heard("notify")[0]["timeout"] == 300
    one.report("notify/response", {"event_type": "timeout", "id": "q"})
    assert not asked.done()
    other.report("notify/response", {"event_type": "timeout", "id": "q"})
    assert await asked == {"message_id": "q", "button": None, "tablet": None}


@pytest.mark.parametrize(
    ("target", "to_kitchen", "to_hall"),
    [({"area_id": "kitchen"}, 1, 0), ({"area_id": ["hall", "kitchen"]}, 1, 1), ({"entity_id": "select.hall_display_page"}, 0, 1)],
)
async def test_where_a_message_goes(hass, two, target, to_kitchen, to_hall):
    one, other, _, second = two
    if "entity_id" in target:
        from homeassistant.helpers import entity_registry as er

        target = {"entity_id": er.async_get(hass).async_get_entity_id("select", DOMAIN, f"{second.id}_display_page")}
    await call(hass, "send_message", {**target, "message": "Hello"})
    assert (len(one.heard("notify")), len(other.heard("notify"))) == (to_kitchen, to_hall)


async def test_everybody_through_the_house(hass, two):
    one, other, *_ = two
    from homeassistant.helpers import device_registry as dr

    house = hass.data[HOUSE].entry
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "house"), house.entry_id)
    await call(hass, "send_message", {"device_id": device.id, "message": "Hello"})
    assert len(one.heard("notify")) == len(other.heard("notify")) == 1
    with pytest.raises(ServiceValidationError):
        await call(hass, "send_message", {"area_id": "nowhere", "message": "Hello"})
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "send_message", {"device_id": device.id, "buttons": ["A"]})
    assert err.value.translation_key == "empty_message"


async def test_quiet_times(hass, two):
    _, other, first, second = two
    courier = hass.data[HOUSE].courier
    hass.config_entries.async_update_entry(second.entry, options=ALWAYS_QUIET)
    await call(hass, "send_message", {**everywhere(first, second), "message": "Later"})
    assert other.heard("notify") == []
    await call(hass, "send_message", {**everywhere(second), "message": "Fire", "urgent": True})
    assert [card["message"] for card in other.heard("notify")] == ["Fire"]
    await courier._on_minute(dt_util.utcnow())
    assert len(other.heard("notify")) == 1
    hass.config_entries.async_update_entry(second.entry, options={})
    await courier._on_minute(dt_util.utcnow())
    assert other.heard("notify")[-1]["message"] == "Later"
    hass.config_entries.async_update_entry(second.entry, options={"quiet": {"mode": "always", "then": "silent"}})
    await call(hass, "send_message", {**everywhere(second), "message": "Softly"})
    assert other.heard("notify")[-1]["wake"] is False


async def test_what_was_answered_elsewhere_does_not_come_after_the_quiet_time(hass, two):
    one, other, first, second = two
    hass.config_entries.async_update_entry(second.entry, options=ALWAYS_QUIET)
    await call(hass, "send_message", {**everywhere(first, second), "message": "Open?", "buttons": ["Yes"], "message_id": "q"})
    one.report("notify/response", {"event_type": "action", "id": "q", "action": "yes"})
    await hass.async_block_till_done()
    hass.config_entries.async_update_entry(second.entry, options={})
    await hass.data[HOUSE].courier._on_minute(dt_util.utcnow())
    assert all(card["message"] == "" for card in other.heard("notify"))


async def test_only_where_somebody_is(hass, two):
    from homeassistant.helpers import entity_registry as er

    one, other, first, second = two
    fields = {**everywhere(first, second), "message": "Tea", "only_where_somebody_is": True}
    await call(hass, "send_message", fields)
    assert len(one.heard("notify")) == len(other.heard("notify")) == 1
    entity = er.async_get(hass).async_get_or_create("binary_sensor", "test", "motion", suggested_object_id="hall_motion")
    er.async_get(hass).async_update_entity(entity.entity_id, area_id="hall")
    hass.states.async_set(entity.entity_id, "on", {"device_class": "motion"})
    await call(hass, "send_message", fields)
    assert (len(one.heard("notify")), len(other.heard("notify"))) == (1, 2)


async def test_the_phone_helps_out(hass, two, monkeypatch):
    one, other, first, second = two
    sent = []

    async def notify(call):
        sent.append(dict(call.data))

    hass.services.async_register("notify", "mobile_app_x", notify, supports_response=SupportsResponse.NONE)
    courier = hass.data[HOUSE].courier
    monkeypatch.setattr(courier, "_services", lambda sending: ["mobile_app_x"])
    hass.config_entries.async_update_entry(courier._house.entry, options={"phones": ["phone"], "check_updates": False})
    await hass.async_block_till_done()
    for fake in (one, other):
        fake.say("availability", "offline")
    fields = {**everywhere(first, second), "message": "Open?", "buttons": ["No", "Yes"], "message_id": "q"}
    await call(hass, "send_message", {**fields, "phones_after": timedelta(minutes=1)})
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    button = sent[0]["data"]["actions"][1]
    assert button["title"] == "Yes"
    secret = button["action"].split("|")[1]
    assert secret != "q"
    heard = []
    courier.on_answer(lambda tablet, fields: heard.append((tablet, fields["action"])))
    for action in (f"KIO|{secret}|9", "KIO|ü|0", "KIO|q|1", "KIO|x|1", f"OTHER|{secret}|1", f"KIO|{secret}|1", f"KIO|{secret}|0"):
        hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    await hass.async_block_till_done()
    assert heard == [(None, "yes")]
    assert sent[-1]["message"] == "clear_notification"
    assert one.heard("notify")[-1] == {"id": "q", "message": ""}


async def test_where_an_announcement_was_heard(hass, two):
    one, other, first, second = two
    hass.config_entries.async_update_entry(second.entry, options=ALWAYS_QUIET)
    hass.config_entries.async_update_entry(first.entry, options={"announce_volume": 35})
    asked = asyncio.ensure_future(call(hass, "announce", {**everywhere(first, second), "message": "Dinner"}, True))
    await asyncio.sleep(0.01)
    spoken = one.heard("announce")[0]
    assert (spoken["message"], spoken["volume"]) == ("Dinner", 35)
    one.say("announce/result", f'{{"id":"{spoken["id"]}","heard":true}}')
    await asyncio.sleep(0)
    assert not asked.done()
    one.report("announce/result", {"id": spoken["id"], "heard": True})
    assert await asked == {"heard": ["Kitchen"], "not_heard": {"Hall": "quiet"}}
    asked = asyncio.ensure_future(call(hass, "announce", {**everywhere(second), "message": "Fire", "urgent": True}, True))
    await asyncio.sleep(0.01)
    other.report("announce/result", {"id": other.heard("announce")[0]["id"], "heard": False, "problem": "in a call"})
    assert await asked == {"heard": [], "not_heard": {"Hall": "in a call"}}


async def test_a_language_is_named_as_the_voice_names_it(hass, two):
    one, _, first, _ = two
    hass.config.components.add("tts")
    voice = SimpleNamespace(supported_languages=["en_US", "de_DE"])
    with (
        patch("homeassistant.components.tts.helper.get_engine_instance", return_value=voice),
        patch("custom_components.kiolauncher.speech._voice", return_value="tts.voice"),
    ):
        asked = asyncio.ensure_future(call(hass, "announce", {**everywhere(first), "message": "Essen", "language": "de"}, True))
        await asyncio.sleep(0.01)
        spoken = one.heard("announce")[0]
        assert (spoken["language"], spoken["engine"]) == ("de_DE", "tts.voice")
        one.report("announce/result", {"id": spoken["id"], "heard": True})
        await asked
        with pytest.raises(ServiceValidationError, match="does not speak pl"):
            await call(hass, "announce", {**everywhere(first), "message": "Obiad", "language": "pl"}, True)


async def test_timers_and_alarms(hass, two):
    one, _, first, _ = two
    here = everywhere(first)
    await call(hass, "start_timer", {**here, "duration": "00:09:00", "name": "Pasta"})
    await call(hass, "control_timer", {**here, "command": "add", "name": "Pasta", "duration": 60})
    await call(hass, "control_timer", {**here, "command": "cancel_all"})
    with pytest.raises(ServiceValidationError):
        await call(hass, "control_timer", {**here, "command": "pause"})
    assert one.heard("timer/set") == [{"duration": 540, "name": "Pasta", "id": "pasta"}]
    assert one.heard("timer/command") == [{"command": "add", "id": "pasta", "duration": 60}, {"command": "cancel_all"}]
    await call(hass, "set_alarm", {**here, "name": "Work", "time": "06:30:00", "days": ["mon"]})
    await call(hass, "delete_alarm", {**here, "alarm_id": "work"})
    assert one.heard("alarm/set") == [
        {"id": "work", "time": "06:30", "name": "Work", "days": ["mon"]}, {"id": "work", "delete": True},
    ]
