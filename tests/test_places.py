# SPDX-License-Identifier: GPL-3.0-or-later
from types import SimpleNamespace

import pytest
from homeassistant.helpers.http import current_request
from yarl import URL

from custom_components.kiolauncher import places
from custom_components.kiolauncher.const import DOMAIN


@pytest.mark.parametrize(
    ("host", "fine"),
    [
        ("192.0.2.4", True), ("broker.example", True), ("homeassistant.local", True), ("2001:db8::1", True), ("127.0.0.1", False),
        ("localhost", False), ("core-mosquitto", False), ("mosquitto", False), ("0.0.0.0", False), ("::1", False), ("", False),
        (None, False),
    ],
)
def test_what_a_tablet_can_use(host, fine):
    assert places.usable(host) is fine


async def test_suggestions(hass, broker, add_tablet):
    hass.config_entries.async_update_entry(broker.entry, data={"broker": "core-mosquitto"})
    token = current_request.set(SimpleNamespace(url=URL("http://192.0.2.7:8123/api/x")))
    try:
        assert places.suggest_home_assistant(hass, DOMAIN) == "http://192.0.2.7:8123"
        assert places.suggest_broker(hass, DOMAIN) == "192.0.2.7"
        hass.config.external_url = "https://home.example.org"
        assert places.suggest_home_assistant(hass, DOMAIN) == "https://home.example.org"
        hass.config_entries.async_update_entry(broker.entry, data={"broker": "192.0.2.8"})
        assert places.suggest_broker(hass, DOMAIN) == "192.0.2.8"
        # What works for one tablet works for the next.
        await add_tablet(broker={"host": "192.0.2.9", "port": 8883}, ha_url="https://other.example.org")
        assert places.suggest_broker(hass, DOMAIN) == "192.0.2.9"
        assert places.suggest_home_assistant(hass, DOMAIN) == "https://other.example.org"
    finally:
        current_request.reset(token)
