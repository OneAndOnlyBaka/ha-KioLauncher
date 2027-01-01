# SPDX-License-Identifier: GPL-3.0-or-later
"""Takes away what a tablet that is gone has left at the broker.

The broker keeps its entities and their last states for ever, so Home Assistant would go on showing a device nobody has any more.
"""

from __future__ import annotations

import asyncio
import json
import logging

from homeassistant.components import mqtt
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .keyfile import is_base
from .tablet import discovery_node

_LOGGER = logging.getLogger(__name__)

# What the launcher has the broker keep. Named one by one: with a topic of its own there may be more below it that is not ours.
_KEPT = ("availability", "config", "alarms", "timers", "state/+", "signed/+")
# The broker sends what it keeps right after it was asked.
_WAIT = 2.0


def _is_ours(payload: str, topic: str) -> bool:
    try:
        return bool(json.loads(payload)["availability_topic"] == f"{topic}/availability")
    except KeyError, TypeError, ValueError:
        return False


async def remove(hass: HomeAssistant, topic: str, device_id: str) -> None:
    """Have the broker forget the tablet. Without a connection to it everything stays as it is."""
    if not is_base(topic):
        return
    found: set[str] = set()

    @callback
    def note(message: mqtt.ReceiveMessage) -> None:
        if not message.retain or not message.payload:
            return
        # With a name of its own another device may announce itself under the same one.
        if message.topic.startswith("homeassistant/") and not _is_ours(str(message.payload), topic):
            return
        found.add(message.topic)

    asked = [f"homeassistant/+/{discovery_node(topic, device_id)}/+/config", *(f"{topic}/{what}" for what in _KEPT)]
    stops = []
    try:
        for what in asked:
            stops.append(await mqtt.async_subscribe(hass, what, note, 1))
        await asyncio.sleep(_WAIT)
        if any(entry.data.get("topic") == topic for entry in hass.config_entries.async_entries(DOMAIN)):
            # Set up again just now.
            return
        # First the entities, or they would show for a moment that they know nothing.
        for what in sorted(found, key=lambda one: (not one.startswith("homeassistant/"), one)):
            await mqtt.async_publish(hass, what, "", qos=1, retain=True)
    except HomeAssistantError as err:
        _LOGGER.warning("The broker still keeps what a removed tablet has left: %s", err)
    finally:
        for stop in stops:
            stop()
