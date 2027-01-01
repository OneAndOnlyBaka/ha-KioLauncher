# SPDX-License-Identifier: GPL-3.0-or-later
"""Profiles: what goes along, who gets it when, and what stays as somebody has set it."""

import json

from homeassistant.helpers import entity_registry as er

from tests.conftest import add_part, walk

LOOK = {
    "color_theme": "ocean", "clock_style": "digital", "night_start": "22:00", "tiles": ["a"],
    "assist_enabled": True, "sip_targets": ["A=1"],
}
OTHER = {
    "color_theme": "forest", "clock_style": "analog", "night_start": "23:00", "tiles": ["b"],
    "assist_enabled": False, "sip_targets": [],
}


async def test_a_profile(hass, house):
    made, one, other, first, second = house
    one.say("config", json.dumps(LOOK))
    other.say("config", json.dumps(OTHER))
    other.say("availability", "offline")
    fields = {
        "name": "House", "source": first.entry.entry_id, "groups": ["look", "clock", "night"],
        "tablets": [first.entry.entry_id, second.entry.entry_id],
    }
    result = await walk(hass.config_entries.subentries, (made.entry.entry_id, "profile"), {"source": "user"}, fields)
    assert result["step_id"] == "check"
    assert result["description_placeholders"]["changes"] == "- Kitchen: no change\n- Hall: as soon as it is connected"
    await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert one.heard("config/set") == other.heard("config/set") == []
    # It was away, and gets it when it is back. Nothing about microphone, numbers, or what was not chosen.
    other.say("availability", "online")
    await hass.async_block_till_done()
    assert other.heard("config/set") == [{"color_theme": "ocean", "clock_style": "digital", "night_start": "22:00"}]
    other.say("config", json.dumps(OTHER | {"color_theme": "ocean", "clock_style": "digital", "night_start": "22:00"}))
    assert made.profiles.differences(second) == {}
    # What somebody changes there stays, is shown, and goes only when asked for.
    other.say("config", json.dumps(OTHER | {"night_start": "22:00"}))
    other.say("availability", "offline")
    other.say("availability", "online")
    await hass.async_block_till_done()
    assert len(other.heard("config/set")) == 1
    condition = er.async_get(hass).async_get_entity_id("sensor", "kiolauncher", f"{other.id}_condition")
    assert hass.states.get(condition).attributes["differs_in"] == ["look", "clock"]
    assert hass.states.get(condition).attributes["profile"] == "House"
    await walk(hass.config_entries.options, second.entry.entry_id, {}, "profile", {"own_groups": ["clock"]})
    button = er.async_get(hass).async_get_entity_id("button", "kiolauncher", "house_apply_profiles")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert other.heard("config/set")[1:] == [{"color_theme": "ocean"}]


async def test_one_profile_for_each(hass, house):
    made, one, _, first, second = house
    one.say("config", json.dumps(LOOK))
    fields = {"source": first.entry.entry_id, "groups": ["look"]}
    both = [first.entry.entry_id, second.entry.entry_id]
    await add_part(hass, made, "profile", fields | {"name": "A", "tablets": both}, {})
    await add_part(hass, made, "profile", fields | {"name": "B", "tablets": both[1:]}, {})
    assert [made.profiles.of(ident).title for ident in both] == ["A", "B"]
    # Changed without a source it keeps its look; saving it gives it again.
    ident = made.profiles.of(both[0]).subentry_id
    context = {"source": "reconfigure", "subentry_id": ident}
    result = await walk(
        hass.config_entries.subentries, (made.entry.entry_id, "profile"), context,
        {"name": "A", "groups": ["look"], "tablets": both[:1]}, {},
    )
    assert result["type"] == "abort"
    assert made.profiles.of(both[0]).data["settings"]["color_theme"] == "ocean"
