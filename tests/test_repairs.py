# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.kiolauncher import access, keyfile, repairs
from custom_components.kiolauncher.const import DOMAIN


@pytest.mark.parametrize("delete", [True, False])
async def test_a_removed_tablet_leaves_nothing_behind_if_somebody_says_so(hass, add_tablet, tmp_path: Path, delete):
    file = tmp_path / "custom_templates" / keyfile.NAME
    await hass.auth.async_create_user("The first one is the owner")
    user_id, token = await access.create(hass, "KioLauncher Kitchen")
    assert token
    fake, tablet = await add_tablet(user_id=user_id)
    other, _ = await add_tablet("m4n5b6v7", "Hall")
    await hass.config_entries.async_remove(tablet.entry.entry_id)
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "removed_k3m8p2q7")
    assert issue.is_persistent
    assert await hass.auth.async_get_user(user_id)
    flow = await repairs.async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass, flow.flow_id, flow.handler = hass, "1", DOMAIN
    assert (await flow.async_step_init())["type"] == "form"
    await flow.async_step_init({"delete": delete})
    assert (fake.topic in keyfile.keys(file.read_text())) is not delete
    assert other.topic in keyfile.keys(file.read_text())
    assert (await hass.auth.async_get_user(user_id) is None) is delete


async def test_only_an_account_we_made_is_removed(hass):
    owner = await hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    await access.remove(hass, owner.id)
    assert await hass.auth.async_get_user(owner.id)
    assert await access.renew(hass, owner.id) is None
    user_id, first = await access.create(hass, "Tablet")
    second = await access.renew(hass, user_id)
    assert hass.auth.async_validate_access_token(first) is None
    assert hass.auth.async_validate_access_token(second).user.id == user_id
