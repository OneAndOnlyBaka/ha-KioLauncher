# SPDX-License-Identifier: GPL-3.0-or-later
"""Display and night mode of several tablets at once."""

from __future__ import annotations

import json
from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import HouseEntity, add_for_groups
from .house import House
from .tablet import Tablet
from .voice import hide

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the switches."""
    add_for_groups(hass, entry, add, Displays, NightMode)


class _Several(HouseEntity, SwitchEntity):
    """On while it is on at one of them."""

    topic: str

    @override
    async def async_added_to_hass(self) -> None:
        """Keep it from the voice assistant, see `hide`."""
        await super().async_added_to_hass()
        hide(self.hass, self.entity_id)

    def _is_on(self, tablet: Tablet) -> bool | None:
        value = tablet.states.get(self.topic)
        return None if value is None else value == "ON"

    @property
    @override
    def is_on(self) -> bool | None:
        known = [on for tablet in self.tablets if tablet.online and (on := self._is_on(tablet)) is not None]
        return any(known) if known else None

    async def _set(self, state: str) -> None:
        for tablet in self.tablets:
            await tablet.send(f"set/{self.topic}", state)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch all on."""
        await self._set("ON")

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch all off."""
        await self._set("OFF")


class Displays(_Several):
    """The displays."""

    topic = "display"

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "displays")

    @override
    def _is_on(self, tablet: Tablet) -> bool | None:
        try:
            return json.loads(tablet.states["display"])["state"] == "ON"
        except KeyError, TypeError, ValueError:
            return None


class NightMode(_Several):
    """The night mode."""

    topic = "night_mode"

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "night_mode")
