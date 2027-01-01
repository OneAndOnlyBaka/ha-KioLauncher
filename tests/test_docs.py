# SPDX-License-Identifier: GPL-3.0-or-later
"""What the guide shows to copy is taken by Home Assistant."""

import re
from pathlib import Path
from urllib.parse import unquote

import probatio as vol
import pytest
import yaml
from homeassistant.helpers import config_validation as cv

from custom_components.kiolauncher.actions import _ACTIONS

ROOT = Path(__file__).parent.parent
EXAMPLES = [yaml.safe_load(text) for text in re.findall(r"```yaml\n(.*?)```", (ROOT / "docs/guide.md").read_text(), re.DOTALL)]


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example["action"])
def test_example(example):
    cv.SERVICE_SCHEMA(dict(example))
    fields = _ACTIONS[example["action"].removeprefix("kiolauncher.")][1]
    vol.Schema(fields)(example["data"] | example.get("target", {}))


def test_every_blueprint_can_be_imported():
    linked = re.findall(r"blueprint_url=([^)]+)", (ROOT / "README.md").read_text())
    names = {path.name for path in (ROOT / "blueprints/automation/kiolauncher").glob("*.yaml")}
    assert {unquote(url).rsplit("/", 1)[1] for url in linked} == names
    assert all("/blob/main/blueprints/automation/kiolauncher/" in unquote(url) for url in linked)
