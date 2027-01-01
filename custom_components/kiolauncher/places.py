# SPDX-License-Identifier: GPL-3.0-or-later
"""Under which addresses a tablet may reach Home Assistant and the broker."""

from __future__ import annotations

import ipaddress
import socket
from contextlib import suppress

from homeassistant.components import mqtt, network
from homeassistant.core import HomeAssistant
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.http import current_request
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util.package import is_docker_env
from yarl import URL

from .const import CONF_BROKER, CONF_HA_URL

# How Home Assistant OS calls its Mosquitto app.
_APP = "core-mosquitto"
# Where Docker and Podman put the networks between containers.
BETWEEN_CONTAINERS = [ipaddress.ip_network(net) for net in ("172.16.0.0/12", "10.88.0.0/13")]


def usable(host: str | None) -> bool:
    """Return whether a tablet can do something with this name: not one that holds only in a container or here."""
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # "mosquitto" and "core-mosquitto" are names between containers.
        return "." in host and not host.endswith(".localhost")
    return not (address.is_loopback or address.is_unspecified)


def inside_container(host: str | None) -> bool:
    """Return whether this is most likely the address of the container, which nobody outside can use."""
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return is_docker_env() and any(address in net for net in BETWEEN_CONTAINERS)


def _of_others(hass: HomeAssistant, domain: str, key: str) -> str | None:
    entries = [entry for entry in hass.config_entries.async_entries(domain) if entry.data.get(key)]
    return max(entries, key=lambda entry: entry.created_at).data[key] if entries else None


def _seen_here(hass: HomeAssistant) -> list[URL]:
    """Return the addresses Home Assistant knows of itself, the most likely one first."""
    urls = [URL(url) for url in (hass.config.internal_url, hass.config.external_url) if url]
    # What the browser uses right now works at least for the browser.
    if (request := current_request.get()) is not None:
        urls.append(request.url.origin())
    urls = [url for url in urls if usable(url.host)]
    if not urls:
        # Its own guess. With a network of its own, a container guesses an address that holds only inside.
        with suppress(NoURLAvailableError):
            url = URL(get_url(hass, allow_external=False, allow_cloud=False))
            urls = [url] if usable(url.host) and not inside_container(url.host) else []
    return urls


def suggest_home_assistant(hass: HomeAssistant, domain: str) -> str:
    """Return an address for Home Assistant, or nothing rather than one that cannot work."""
    if known := _of_others(hass, domain, CONF_HA_URL):
        return known
    urls = _seen_here(hass)
    encrypted = [url for url in urls if url.scheme == "https"]
    return str((encrypted or urls)[0]).rstrip("/") if urls else ""


def suggest_broker(hass: HomeAssistant, domain: str) -> str:
    """Return an address for the broker, or nothing."""
    if known := _of_others(hass, domain, CONF_BROKER):
        return known["host"]
    for entry in hass.config_entries.async_entries(mqtt.DOMAIN):
        if usable(host := entry.data.get(mqtt.CONF_BROKER)):
            return host
    # A broker known by the name of its container runs on the same computer more often than not.
    return next((url.host for url in _seen_here(hass) if url.host), "")


async def is_mosquitto_app(hass: HomeAssistant, host: str) -> bool:
    """Return whether the broker at this address is the app of this Home Assistant OS, and not another one somewhere else."""
    ours = {entry.data.get(mqtt.CONF_BROKER) for entry in hass.config_entries.async_entries(mqtt.DOMAIN)}
    if not is_hassio(hass) or _APP not in ours:
        return False
    try:
        found = {str(at[4][0]) for at in await hass.loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError, UnicodeError:
        return False
    own = {str(address) for address in await network.async_get_announce_addresses(hass)}
    return bool(found) and found <= own
