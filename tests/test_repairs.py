# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.kiolauncher import access, config_flow, keyfile, repairs, traces
from custom_components.kiolauncher.const import DOMAIN
from custom_components.kiolauncher.leftovers import Leftovers


@pytest.mark.parametrize("delete", [True, False])
async def test_a_removed_tablet_leaves_nothing_behind_if_somebody_says_so(hass, broker, add_tablet, tmp_path: Path, delete):
    file = tmp_path / "custom_templates" / keyfile.NAME
    await hass.auth.async_create_user("The first one is the owner")
    user_id, token = await access.create(hass, "KioLauncher Kitchen")
    assert token
    fake, tablet = await add_tablet(user_id=user_id)
    other, _ = await add_tablet("m4n5b6v7", "Hall")
    await hass.config_entries.async_remove(tablet.entry.entry_id)
    await hass.async_block_till_done()
    (issue,) = [one for one in ir.async_get(hass).issues.values() if one.translation_key == "removed"]
    # This is what gets into a file of diagnostics.
    assert not {"Kitchen", "k3m8p2q7", user_id} & set(str(issue.to_json()).replace("'", "_").split("_"))
    left = Leftovers(hass)
    await left.load()
    assert left.get(issue.issue_id)["topic"] == fake.topic
    assert await hass.auth.async_get_user(user_id)
    flow = await repairs.async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass, flow.flow_id, flow.handler = hass, "1", DOMAIN
    assert (await flow.async_step_init({"issue_id": issue.issue_id}))["type"] == "form"
    broker.kept = {"homeassistant/light/kiolauncher_k3m8p2q7/display/config": announced("kiolauncher/k3m8p2q7")}
    await flow.async_step_confirm({"delete": delete})
    assert bool(broker.kept) is not delete
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue.issue_id) is None
    assert (fake.topic in keyfile.keys(file.read_text())) is not delete
    assert other.topic in keyfile.keys(file.read_text())
    assert (await hass.auth.async_get_user(user_id) is None) is delete


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    """The broker here has nothing to wait for."""
    monkeypatch.setattr(traces, "_WAIT", 0)


def announced(topic):
    return json.dumps({"name": "x", "availability_topic": f"{topic}/availability"})


async def test_the_broker_forgets_the_tablet_and_nothing_else(hass, broker):
    others = {
        "homeassistant/light/kiolauncher_m4n5b6v7/display/config": announced("kiolauncher/m4n5b6v7"),
        "kiolauncher/m4n5b6v7/state/display": "ON",
        "homeassistant/light/hall/display/config": announced("hall"),
        "homeassistant/status": "online",
    }
    gone = {
        "homeassistant/light/kiolauncher_k3m8p2q7/display/config": announced("kiolauncher/k3m8p2q7"),
        "kiolauncher/k3m8p2q7/availability": "offline",
        "kiolauncher/k3m8p2q7/state/display": "ON",
        "kiolauncher/k3m8p2q7/signed/alarms": "{}",
    }
    broker.kept = others | gone
    await traces.remove(hass, "kiolauncher/k3m8p2q7", "k3m8p2q7")
    assert broker.kept == others
    assert broker.sent[0][0].startswith("homeassistant/")
    assert not broker.ears
    # With a topic of its own something else may have the same name, as an ESPHome device called "hall".
    stays = {
        "hall/lamp": "ON",
        "homeassistant/light/hall/lamp/config": '{"availability_topic": "hall/status"}',
        "homeassistant/light/hall/other/config": "[]",
    }
    broker.kept = stays | {"hall/state/display": "ON", "homeassistant/light/hall/display/config": announced("hall")}
    await traces.remove(hass, "hall", "k3m8p2q7")
    assert broker.kept == stays


async def test_nothing_is_taken_from_a_tablet_in_use_or_from_everybody(hass, broker, add_tablet):
    fake, tablet = await add_tablet()
    broker.kept = {f"{fake.topic}/state/display": "ON", "other/state/display": "ON"}
    await traces.remove(hass, fake.topic, tablet.id)
    await traces.remove(hass, "+", "k3m8p2q7")
    assert len(broker.kept) == 2


async def test_only_an_account_we_made_is_removed(hass):
    owner = await hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    await access.remove(hass, owner.id)
    assert await hass.auth.async_get_user(owner.id)
    assert await access.add_token(hass, owner.id) is None
    user_id, first = await access.create(hass, "Tablet")
    second = await access.add_token(hass, user_id)
    # The tablet has the first one until it was sent the second.
    assert hass.auth.async_validate_access_token(first).user.id == user_id
    await access.keep_token(hass, user_id, second)
    assert hass.auth.async_validate_access_token(first) is None
    assert hass.auth.async_validate_access_token(second).user.id == user_id


@pytest.mark.parametrize("known", [True, False])
async def test_a_tablet_that_comes_back_takes_up_its_user(hass, add_tablet, known):
    await hass.auth.async_create_user("The first one is the owner")
    user_id, _ = await access.create(hass, "KioLauncher Kitchen")
    fake, tablet = await add_tablet(user_id=user_id)
    await hass.config_entries.async_remove(tablet.entry.entry_id)
    await hass.async_block_till_done()
    flow = config_flow.KioLauncherFlow()
    flow.hass = hass
    data = {"device_id": "k3m8p2q7", "topic": fake.topic}
    await flow._take_up(data, goes_on=known)
    # With a new account the one of before would stay good for years, and nobody would know of it.
    assert data.get("user_id") == (user_id if known else None)
    assert (await hass.auth.async_get_user(user_id) is not None) is known
    assert not [one for one in ir.async_get(hass).issues.values() if one.translation_key == "removed"]


@pytest.mark.parametrize("known", [True, False])
async def test_a_tablet_added_by_hand_is_known_by_its_topic(hass, add_tablet, known):
    await hass.auth.async_create_user("The first one is the owner")
    user_id, _ = await access.create(hass, "KioLauncher Kitchen")
    fake, tablet = await add_tablet(user_id=user_id)
    await hass.config_entries.async_remove(tablet.entry.entry_id)
    await hass.async_block_till_done()
    flow = config_flow.KioLauncherFlow()
    flow.hass = hass
    data = {"device_id": "kitchen", "topic": fake.topic if known else "kiolauncher/other"}
    await flow._take_up(data, goes_on=True)
    assert data.get("user_id") == (user_id if known else None)
    assert await hass.auth.async_get_user(user_id)


async def test_what_is_in_use_stays_on_record(hass, house):
    await hass.auth.async_create_user("The first one is the owner")
    user_id, _ = await access.create(hass, "KioLauncher Kitchen")
    fake = house[1]
    left = house[0].leftovers
    await left.add("before", fake.topic, "Kitchen", user_id)
    (ident,) = left._left
    flow = await repairs.async_create_fix_flow(hass, ident, None)
    flow.hass, flow.flow_id, flow.handler = hass, "1", DOMAIN
    await flow.async_step_confirm({"delete": True})
    assert left.get(ident)
    assert await hass.auth.async_get_user(user_id)
    await flow.async_step_confirm({"delete": False})
    assert left.get(ident) is None
