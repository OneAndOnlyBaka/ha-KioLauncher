# SPDX-License-Identifier: GPL-3.0-or-later
"""Notes about problems, backups and the report: what is said when, what is kept, and what never gets in."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.kiolauncher import archive as archive_module
from custom_components.kiolauncher import health as module
from custom_components.kiolauncher.const import DOMAIN
from custom_components.kiolauncher.diagnostics import async_get_config_entry_diagnostics
from custom_components.kiolauncher.settings import only_from
from custom_components.kiolauncher.tablet import now_ms
from tests.conftest import walk

CONFIG = {
    "color_theme": "ocean", "clock_style": "digital", "assist_enabled": True, "motion_enabled": True,
    "sip_targets": ["Grandma=600"],    "sip_door_buttons": ["Open=#1234"], "ha_url": "https://home.example.org",
    "dashboard_url": "https://home.example.org/private-view",
    "background": "https://user:pw@pictures.example/a.jpg", "device_name": "Bedroom of Ada", "photo_seconds": 30,
}


@pytest.fixture
def clock(monkeypatch):
    """A clock that is set by hand."""
    now = [1000.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    return now


def issues(hass):
    return {ident for domain, ident in ir.async_get(hass).issues if domain == DOMAIN}


async def well(hass, house):
    made, one, other, *_ = house
    for fake in (one, other):
        fake.report("state/signature", {"state": "OK"})
        fake.report("signed/alarms", {"alarms": [], "changed": {}, "deleted": {}})
    await hass.async_block_till_done()
    made.health.look()
    assert issues(hass) == set()


async def test_only_what_lasts_is_said(hass, house, clock):
    made, one, *_ = house
    await well(hass, house)
    one.say("availability", "offline")
    made.health.look()
    clock[0] += 3500
    made.health.look()
    assert issues(hass) == set()
    clock[0] += 200
    made.health.look()
    assert issues(hass) == {f"away_{one.id}"}
    one.say("availability", "online")
    made.health.look()
    assert issues(hass) == set()


async def test_says_at_once_why_a_display_stays_on(hass, house, clock):
    made, one, *_ = house
    await well(hass, house)
    why = "set/display: the accessibility service of the launcher is off, without it the display cannot be switched off"
    one.say("command/error", why)
    assert issues(hass) == set()
    one.say("state/accessibility", "OFF")
    for other in ("set/night_mode: expected ON or OFF", "set/display: not signed"):
        one.say("command/error", other)
    one.say("command/error", "set/display: the launcher is not allowed to change the brightness")
    assert issues(hass) == set()
    one.say("command/error", why)
    assert issues(hass) == {f"accessibility_{one.id}"}
    one.say("state/accessibility", "ON")
    made.health.look()
    assert issues(hass) == set()


async def test_what_can_be_wrong(hass, house, clock):
    made, one, *_ = house
    await well(hass, house)

    def after_a_while():
        made.health.look()
        clock[0] += 700
        made.health.look()
        return {ident.rpartition("_")[0] for ident in issues(hass)}

    one.say("state/battery", "9")
    one.say("state/charging", "ON")
    # Off from the beginning is a choice and no problem.
    one.say("state/accessibility", "OFF")
    assert after_a_while() == set()
    one.say("state/charging", "OFF")
    one.say("state/accessibility", "ON")
    one.say("state/accessibility", "OFF")
    assert after_a_while() == {"battery", "accessibility"}
    one.say("state/battery", "60")
    one.say("state/accessibility", "ON")
    one.report("signed/alarms", {"alarms": [], "changed": {}, "deleted": {}}, now_ms() - 90_000)
    assert after_a_while() == {"clock"}
    one.report("signed/alarms", {"alarms": [], "changed": {}, "deleted": {}})
    one.say("state/signature", '{"state":"OK","t":1,"s":"00"}')
    assert after_a_while() == {"key"}


async def test_an_exception_stays_visible(hass, add_tablet):
    _, tablet = await add_tablet(plain=["broker"])
    await hass.async_block_till_done()
    made = hass.data[DOMAIN]
    made.health.look()
    assert f"plain_{tablet.id}" in issues(hass)
    await hass.config_entries.async_remove(tablet.entry.entry_id)
    await hass.async_block_till_done()
    assert f"plain_{tablet.id}" not in issues(hass)


@pytest.mark.parametrize(("days", "said"), [(10, True), (100, False)])
async def test_a_certificate_that_expires(hass, add_tablet, monkeypatch, days, said):
    async def expires(host, port):
        assert (host, port) == ("broker.example", 8883)
        return datetime.now(UTC) + timedelta(days=days)

    monkeypatch.setattr(module.broker, "expires", expires)
    await add_tablet(broker={"host": "broker.example", "port": 8883})
    await hass.async_block_till_done()
    made = hass.data[DOMAIN]
    await made.health._look_at_certificates()
    made.health.look()
    assert (issues(hass) == {"certificate_7b97b36cd77b"}) is said


async def test_the_old_blueprint(hass, house, monkeypatch):
    made, _, _, first, _ = house
    hass.config.components.add("automation")
    monkeypatch.setattr("homeassistant.components.automation.blueprint_in_automation", lambda *_: "kiolauncher/intercom.yaml")
    hass.states.async_set("automation.bell", "on", {"friendly_name": "Bell"})
    made.health.look()
    assert "old_intercom" not in issues(hass)
    hass.config_entries.async_update_entry(first.entry, options={"intercom": {"on": True}})
    made.health.look()
    assert ir.async_get(hass).async_get_issue(DOMAIN, "old_intercom").translation_placeholders["names"] == "Bell"
    hass.states.async_set("automation.bell", "off")
    made.health.look()
    assert "old_intercom" not in issues(hass)


async def test_backups(hass, house, monkeypatch):
    made, one, _, first, _ = house
    day = [now_ms()]
    monkeypatch.setattr(archive_module, "now_ms", lambda: day[0])
    alarm = {"id": "a", "time": "07:00"}
    one.say("config", json.dumps(CONFIG))
    made.archive.look()
    # Without its signed list it could be anybody.
    assert made.archive.of(first.entry) == []
    one.report("signed/alarms", {"alarms": [alarm], "changed": {}, "deleted": {}})
    for turn in range(14):
        one.say("config", json.dumps(CONFIG | {"photo_seconds": 30 + turn}))
        made.archive.look()
        # Not twice on one day, and not without a change.
        one.say("config", json.dumps(CONFIG | {"photo_seconds": 500}))
        made.archive.look()
        day[0] += 25 * 60 * 60 * 1000
    states = made.archive.of(first.entry)
    assert [state["settings"]["photo_seconds"] for state in states] == list(range(43, 33, -1))
    assert set(states[0]["settings"]) == {"color_theme", "clock_style", "photo_seconds"}
    # Put the oldest one back: only what is different is sent.
    one.report("signed/alarms", {"alarms": [{"id": "new", "time": "08:00"}], "changed": {}, "deleted": {}})
    flows = hass.config_entries.options
    result = await walk(flows, first.entry.entry_id, {}, "backup", {"state": str(states[-1]["at"])})
    assert result["type"] == "create_entry"
    assert one.heard("config/set")[-1] == {"photo_seconds": 34}
    assert one.heard("alarm/set") == [alarm]


def test_no_other_server():
    given = {"background": "https://other.example/a.jpg", "rest_dashboard_url": "https://home.example.org/x", "mode": "desk"}
    assert only_from("https://home.example.org", given) == {"rest_dashboard_url": "https://home.example.org/x", "mode": "desk"}
    assert only_from(None, given) == {"mode": "desk"}
    assert only_from("https://home.example.org", {"background": "/local/a.jpg"}) == {"background": "/local/a.jpg"}


async def test_the_report_has_nothing_private(hass, house):
    made, one, _, first, _ = house
    places = {"ha_url": "https://home.example.org", "broker": {"host": "broker.example", "port": 8883}}
    options = {
        "quiet": {"mode": "entity", "entity": "schedule.ada"},
        "intercom": {"on": True, "name": "Ada", "calls": {"mode": "always"}},
    }
    hass.config_entries.async_update_entry(first.entry, data={**first.entry.data, "user_id": "user-1", **places}, options=options)
    one.say("config", json.dumps(CONFIG))
    one.say("state/ip_address", "192.0.2.44")
    one.say("state/battery", "80")
    for entry in (first.entry, made.entry):
        text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
        private = (
            "4f4f", one.id, "user-1", "example", "Ada", "Grandma", "600", "#1234", "192.0.2", "Kitchen", "private-view", "pw",
        )
        assert [word for word in private if word in text] == []
        assert '"battery": "80"' in text
        assert '"sip_door_buttons": true' in text
