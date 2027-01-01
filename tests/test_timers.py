# SPDX-License-Identifier: GPL-3.0-or-later
"""Timers that other tablets show, too, and those spoken to a tablet."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.components import intent as intent_part
from homeassistant.setup import async_setup_component

from custom_components.kiolauncher import timers
from custom_components.kiolauncher.timers import copy_id, seconds_left
from custom_components.kiolauncher.voice import change_timer
from tests.conftest import walk
from tests.launcher import Launcher
from tests.test_alarms import work

NOW = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)


def test_what_is_left():
    assert seconds_left({"ends_at": "2027-06-01T12:01:00Z", "remaining": "1:00"}, NOW) == 60
    assert seconds_left({"ends_at": "2027-06-01T11:00:00Z"}, NOW) == 1
    assert seconds_left({"remaining": "1:02:03", "paused": True}, NOW) == 3723
    assert seconds_left({"remaining": "what"}, NOW) == 1


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(timers, "_SETTLE", timedelta(0))


@pytest.fixture
async def pair(hass, quick, house):
    made, one, other, first, second = house
    a, b = Launcher(one), Launcher(other)
    a.come()
    b.come()
    chosen = {"timers_on": [second.entry.entry_id]}
    result = await walk(hass.config_entries.options, first.entry.entry_id, {}, "timers", chosen)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    return made, a, b


async def test_held_and_ended_from_everywhere(hass, pair):
    _made, a, b = pair
    name = copy_id(a.fake.id, "pasta")
    a.timer_set({"id": "pasta", "name": "Pasta", "duration": 540})
    await work(hass, a, b)
    assert b.timers[name]["name"] == "Pasta" and 538 <= b.left(b.timers[name]) <= 540
    b.timer_command({"command": "pause", "id": name})
    await work(hass, a, b)
    assert a.timers["pasta"]["held"] is not None
    a.timer_command({"command": "resume", "id": "pasta"})
    await work(hass, a, b)
    assert b.timers[name]["held"] is None
    b.timer_command({"command": "add", "id": name, "duration": 60})
    await work(hass, a, b)
    assert 597 <= a.left(a.timers["pasta"]) <= 601
    b.timer_command({"command": "cancel", "id": name})
    await work(hass, a, b)
    assert not a.timers and not b.timers
    # Its own timers the other keeps for itself, and nothing was sent twice.
    b.timer_set({"id": "tea", "duration": 60})
    await work(hass, a, b)
    assert not a.timers and list(b.timers) == ["tea"]
    assert len(a.log) < 6 and len(b.log) < 6


async def test_the_name_of_the_room_if_it_has_none(hass, pair):
    _, a, b = pair
    a.timer_set({"id": "timer_1", "duration": 60})
    await work(hass, a, b)
    assert next(iter(b.timers.values()))["name"] == "Kitchen"


async def test_while_one_is_away(hass, pair, monkeypatch):
    _, a, b = pair
    name = copy_id(a.fake.id, "pasta")
    a.timer_set({"id": "pasta", "duration": 540})
    await work(hass, a, b)
    a.go()
    await work(hass, a, b)
    # It goes on there, as nobody knows better.
    assert name in b.timers
    b.timer_command({"command": "cancel", "id": name})
    await work(hass, a, b)
    assert "pasta" in a.timers
    a.come()
    await work(hass, a, b)
    assert not a.timers and not b.timers
    # The other way round.
    b.go()
    a.timer_set({"id": "pasta", "duration": 540})
    await work(hass, a, b)
    b.come()
    await work(hass, a, b)
    assert name in b.timers
    b.go()
    a.timer_command({"command": "cancel", "id": "pasta"})
    await work(hass, a, b)
    b.come()
    await work(hass, a, b)
    assert not b.timers


async def test_after_a_restart_of_home_assistant(hass, pair):
    made, a, b = pair
    a.timer_set({"id": "pasta", "duration": 540})
    await work(hass, a, b)
    made.timers._originals.clear()
    made.timers._copies.clear()
    first = made.by_entry(next(iter(made.tablets)))
    first.timers = None
    b.tell_timers()
    await work(hass, a, b)
    assert b.timers
    a.timers.clear()
    a.tell_timers()
    await work(hass, a, b)
    assert not b.timers


async def test_a_ringing_one_is_silenced_everywhere(hass, pair):
    _, a, b = pair
    name = copy_id(a.fake.id, "pasta")
    a.timer_set({"id": "pasta", "duration": 1})
    await work(hass, a, b)
    a.timers["pasta"]["ringing"] = b.timers[name]["ringing"] = True
    b.timer_command({"command": "cancel", "id": name})
    await work(hass, a, b)
    assert not a.timers and not b.timers


async def test_a_spoken_timer(hass, add_tablet, quick):
    assert await async_setup_component(hass, "intent", {})
    one, tablet = await add_tablet()
    a = Launcher(one)
    a.come()
    manager = hass.data[intent_part.const.TIMER_DATA]
    timer_id = manager.start_timer(tablet.device.id, None, 5, None, language="en", name="Pasta")
    await work(hass, a)
    name, timer = next(iter(a.timers.items()))
    assert name.startswith("voice_") and timer["name"] == "Pasta" and 298 <= a.left(timer) <= 300
    await change_timer(manager, "pause_timer", timer_id)
    await work(hass, a)
    assert a.timers[name]["held"] is not None
    a.timer_command({"command": "resume", "id": name})
    await work(hass, a)
    assert manager.timers[timer_id].is_active
    a.timer_command({"command": "add", "id": name, "duration": 60})
    await work(hass, a)
    assert manager.timers[timer_id].seconds_left > 350
    a.timer_command({"command": "cancel", "id": name})
    await work(hass, a)
    assert not manager.timers
    timer_id = manager.start_timer(tablet.device.id, None, None, 30, language="en")
    await work(hass, a)
    assert len(a.timers) == 1
    await change_timer(manager, "cancel_timer", timer_id)
    await work(hass, a)
    assert not a.timers
