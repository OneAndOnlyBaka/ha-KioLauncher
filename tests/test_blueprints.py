# SPDX-License-Identifier: GPL-3.0-or-later
"""The blueprints: Home Assistant takes them, and they do what they say with a tablet."""

import asyncio
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.core import callback
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict

from tests.conftest import add_part

FOLDER = Path(__file__).parent.parent / "blueprints/automation/kiolauncher"


@pytest.mark.parametrize("file", sorted(FOLDER.glob("*.yaml")), ids=lambda file: file.stem)
def test_home_assistant_takes_it(file):
    blueprint = Blueprint(load_yaml_dict(file), expected_domain="automation", path=file.name, schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    assert blueprint.metadata["source_url"].endswith(f"/blob/main/blueprints/automation/kiolauncher/{file.name}")


@pytest.fixture
async def automate(hass, tmp_path, monkeypatch):
    """Returns a function that makes an automation from a blueprint."""
    place = tmp_path / "blueprints" / "automation"
    place.mkdir(parents=True)
    (place / "kiolauncher").symlink_to(FOLDER)
    hass.config.components.update({"websocket_api", "blueprint", "trace", "labs"})
    monkeypatch.setattr("homeassistant.components.websocket_api.async_register_command", lambda *_: None)
    calls = []

    @callback
    def note(call):
        calls.append((f"{call.domain}.{call.service}", dict(call.data)))

    for domain, name in (("light", "turn_on"), ("light", "turn_off"), ("switch", "turn_on"), ("switch", "turn_off")):
        hass.services.async_register(domain, name, note)

    async def make(blueprint, **given):
        fields = {"alias": "Try", "use_blueprint": {"path": f"kiolauncher/{blueprint}.yaml", "input": given}}
        assert await async_setup_component(hass, "automation", {"automation": [fields]})
        await hass.async_block_till_done()
        assert hass.states.get("automation.try").state == "on"
        return calls

    return make


async def test_doorbell(hass, house, automate):
    made, _, _, first, _ = house
    await add_part(hass, made, "door", {"name": "Gate", "buttons": ["Open"]}, {"ring_time": 30})
    rung = []

    async def ring(door, tablets=None):
        rung.append((door.title, tablets))
        return ["x"]

    made.intercom.ring = ring
    from homeassistant.helpers import device_registry as dr

    door = next(iter(made.intercom.doors()))
    device = next(found for found in dr.async_get(hass).devices if any(door == ident[1] for ident in found.identifiers))
    action = [{"action": "switch.turn_on", "target": {"entity_id": "switch.opener"}}]
    bell = [{"trigger": "state", "entity_id": "binary_sensor.bell", "to": "on"}]
    calls = await automate("doorbell", bell=bell, door=device.id, action_1=action)
    hass.states.async_set("binary_sensor.bell", "on")
    await hass.async_block_till_done()
    assert rung == [("Gate", None)]
    assert calls == []
    # What a button does, and nothing else: it must not ring again.
    for button in (1, 2):
        made.intercom._tell(made.intercom.doors()[door], "button", first, button=button, label="Open")
        await hass.async_block_till_done()
    assert calls == [("switch.turn_on", {"entity_id": ["switch.opener"]})]
    assert len(rung) == 1


async def test_show_view(hass, house, automate):
    _, one, other, first, _ = house
    when = [{"trigger": "state", "entity_id": "binary_sensor.car", "to": "on"}]
    await automate("show_view", when=when, page="clock", tablets={"device_id": [first.device.id]}, duration={"seconds": 0})
    hass.states.async_set("binary_sensor.car", "on")
    await hass.async_block_till_done()
    assert one.heard("set/show") == ["clock"]
    assert other.heard("set/show") == []


async def test_warning(hass, house, automate):
    _, one, other, first, second = house
    for name in ("cellar", "bath"):
        hass.states.async_set(f"binary_sensor.{name}", "off", {"friendly_name": name.title()})
    await automate(
        "warning", sensors=["binary_sensor.cellar", "binary_sensor.bath"], speak=False,
        tablets={"device_id": [first.device.id, second.device.id]},
    )
    for name in ("cellar", "bath"):
        hass.states.async_set(f"binary_sensor.{name}", "on", {"friendly_name": name.title()})
        await hass.async_block_till_done()
    assert [card["message"] for card in one.heard("notify")] == ["Cellar: please look at once.", "Bath: please look at once."]
    hass.states.async_set("binary_sensor.cellar", "off")
    await hass.async_block_till_done()
    assert len(other.heard("notify")) == 2
    hass.states.async_set("binary_sensor.bath", "off")
    await hass.async_block_till_done()
    assert other.heard("notify")[-1]["message"] == ""


async def test_a_spoken_warning_is_one_card_and_holds_up_no_other(hass, house, automate):
    _, one, _, first, _ = house
    for name in ("cellar", "bath"):
        hass.states.async_set(f"binary_sensor.{name}", "off", {"friendly_name": name.title()})
    sensors = ["binary_sensor.cellar", "binary_sensor.bath"]
    await automate("warning", sensors=sensors, tablets={"device_id": [first.device.id]})
    for name in ("cellar", "bath"):
        # The tablet does not say yet that it has spoken: somebody is on the phone there.
        hass.states.async_set(f"binary_sensor.{name}", "on", {"friendly_name": name.title()})
        for _ in range(20):
            await asyncio.sleep(0)
    cards = one.heard("notify")
    assert {card["id"] for card in cards} == {cards[0]["id"]}
    assert cards[-1] | {"id": ""} == {
        "id": "", "title": "Warning", "message": "Bath: please look at once.", "wake": True,
        "actions": [{"id": "ok", "label": "OK"}],
    }
    for name in ("cellar", "bath"):
        hass.states.async_set(f"binary_sensor.{name}", "off")
    for _ in range(20):
        await asyncio.sleep(0)
    assert one.heard("notify")[-1]["message"] == ""
    for said in one.heard("announce"):
        one.report("announce/result", {"id": said["id"], "heard": True})
    await hass.async_block_till_done()


async def test_gentle_charging(hass, house, automate):
    calls = await automate("gentle_charging", battery="sensor.battery", socket="switch.plug")
    for level, wanted in (("85", ["off"]), ("60", []), ("40", ["on"]), ("unavailable", ["on"])):
        calls.clear()
        hass.states.async_set("sensor.battery", level)
        await hass.async_block_till_done()
        assert [name.removeprefix("switch.turn_") for name, _ in calls] == wanted, level


async def test_display(hass, house, automate):
    hass.states.async_set("binary_sensor.a", "off")
    hass.states.async_set("binary_sensor.b", "on")
    calls = await automate(
        "display_presence", sensors=["binary_sensor.a", "binary_sensor.b"], displays=["light.tablet"], wait={"seconds": 0}
    )
    for name, state, wanted in (("a", "on", ["on"]), ("a", "off", []), ("b", "off", ["off"])):
        calls.clear()
        hass.states.async_set(f"binary_sensor.{name}", state)
        await hass.async_block_till_done()
        assert [name.removeprefix("light.turn_") for name, _ in calls] == wanted
