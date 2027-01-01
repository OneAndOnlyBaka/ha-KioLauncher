# SPDX-License-Identifier: GPL-3.0-or-later
"""Tells of a new launcher. Android lets nobody but the person at the tablet install it."""

from __future__ import annotations

from typing import override

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import REPOSITORY
from .entity import TabletEntity
from .house import House, the_house
from .tablet import Tablet

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the hint."""
    add([Launcher(the_house(hass), entry.runtime_data)])


class Launcher(TabletEntity, UpdateEntity):
    """The launcher on a tablet."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_title = "KioLauncher"
    _attr_release_url = f"https://github.com/{REPOSITORY}/releases/latest"

    def __init__(self, house: House, tablet: Tablet) -> None:
        """Name it."""
        super().__init__(house, tablet, "launcher")

    @override
    async def async_added_to_hass(self) -> None:
        """Follow what GitHub says as well."""
        await super().async_added_to_hass()
        self.async_on_remove(self.house.on_change(self.async_write_ha_state))

    @property
    @override
    def installed_version(self) -> str | None:
        return self.tablet.states.get("version")

    @property
    @override
    def latest_version(self) -> str | None:
        return self.house.newest or self.installed_version
