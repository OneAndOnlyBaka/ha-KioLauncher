# SPDX-License-Identifier: GPL-3.0-or-later
"""Rings for a try."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import DoorEntity, add_for_doors
from .house import House

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add one for each door."""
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
