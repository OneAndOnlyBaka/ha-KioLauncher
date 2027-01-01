# SPDX-License-Identifier: GPL-3.0-or-later
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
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


@pytest.mark.parametrize(
    ("container", "address", "proposed"),
    [
        (True, "http://10.89.3.11:8123", ""),
        (True, "http://172.18.0.4:8123", ""),
        (True, "http://192.0.2.7:8123", "http://192.0.2.7:8123"),
        (False, "http://172.18.0.4:8123", "http://172.18.0.4:8123"),
    ],
)
async def test_an_address_inside_a_container_is_not_proposed(
    hass: HomeAssistant, container: bool, address: str, proposed: str
) -> None:
    """A network between containers ends at the computer; nobody at a tablet could use it."""
    with (
        patch.object(places, "get_url", return_value=address),
        patch.object(places, "is_docker_env", return_value=container),
    ):
        assert places.suggest_home_assistant(hass, DOMAIN) == proposed


@pytest.mark.parametrize(
    ("supervised", "known_as", "host", "is_app"),
    [
        (True, "core-mosquitto", "192.0.2.7", True),
        (True, "core-mosquitto", "192.0.2.77", False),
        (True, "core-mosquitto", "no such name", False),
        (True, "192.0.2.7", "192.0.2.7", False),
        (False, "core-mosquitto", "192.0.2.7", False),
    ],
)
async def test_only_the_app_of_this_computer_counts(hass, broker, monkeypatch, supervised, known_as, host, is_app):
    async def own(hass):
        return ["192.0.2.7", "2001:db8::7"]

    monkeypatch.setattr(places, "is_hassio", lambda hass: supervised)
    monkeypatch.setattr(places.network, "async_get_announce_addresses", own)
    hass.config_entries.async_update_entry(broker.entry, data={"broker": known_as})
    assert await places.is_mosquitto_app(hass, host) is is_app
