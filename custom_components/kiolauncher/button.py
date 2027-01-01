# SPDX-License-Identifier: GPL-3.0-or-later
"""Rings for a try, and gives profiles again."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import DoorEntity, HouseEntity, add_for_doors, add_for_groups
from .house import House

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add one for each door, and one for all tablets and each group."""
    add_for_groups(hass, entry, add, ProfileButton)
    add_for_doors(hass, add, RingButton)


class RingButton(DoorEntity, ButtonEntity):
    """Rings as if somebody stood at the door."""

    def __init__(self, house: House, door: ConfigSubentry) -> None:
        """Name it."""
        super().__init__(house, door, "ring")

    @override
    async def async_press(self) -> None:
        """Ring."""
        if not await self.house.intercom.ring(self.door):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="rings_nowhere")


class ProfileButton(HouseEntity, ButtonEntity):
    """Makes the tablets look again as their profiles say."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "apply_profiles")

    @override
    async def async_press(self) -> None:
        """Give every tablet its profile."""
        for tablet in self.tablets:
            await self.house.profiles.apply(tablet)
