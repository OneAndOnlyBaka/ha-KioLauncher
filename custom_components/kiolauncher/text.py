# SPDX-License-Identifier: GPL-3.0-or-later
"""A field to type an announcement into."""

from __future__ import annotations

from typing import override

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import HouseEntity, add_for_groups
from .house import House

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the field."""
    add_for_groups(hass, entry, add, Announcement)


class Announcement(HouseEntity, TextEntity):
    """Speaks what is typed. What was said is not kept as a state."""

    _attr_native_max = 255
    _attr_native_min = 0
    _attr_native_value = ""

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "announcement")

    @override
    async def async_set_value(self, value: str) -> None:
        """Speak it; nobody has to wait until it is over."""
        if text := value.strip():
            self.hass.async_create_background_task(
                self.house.announce(self.tablets, {"message": text, "wake": True}), "kiolauncher announcement"
            )
        self.async_write_ha_state()
