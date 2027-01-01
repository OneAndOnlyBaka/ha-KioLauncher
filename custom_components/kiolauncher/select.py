# SPDX-License-Identifier: GPL-3.0-or-later
"""What a tablet shows, chosen by name."""

from __future__ import annotations

from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, HOUSE_ID, PAGE_CLOCK, PAGE_TILES
from .entity import HouseEntity, TabletEntity, add_for_groups
from .house import House, the_house
from .tablet import Tablet

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the choice."""
    if entry.unique_id == HOUSE_ID:
        add_for_groups(hass, entry, add, HousePage)
    else:
        add([TabletPage(the_house(hass), entry.runtime_data)])


class TabletPage(TabletEntity, SelectEntity):
    """The page on one tablet."""

    def __init__(self, house: House, tablet: Tablet) -> None:
        """Name it."""
        super().__init__(house, tablet, "display_page")

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the dashboards as well."""
        await super().async_added_to_hass()
        self.async_on_remove(self.house.showing.on_change(self.async_write_ha_state))

    @property
    @override
    def available(self) -> bool:
        return self.tablet.online

    @property
    @override
    def options(self) -> list[str]:
        return [PAGE_CLOCK, PAGE_TILES, *(page.name for page in self.house.showing.pages)]

    @property
    @override
    def current_option(self) -> str | None:
        return self.house.showing.current(self.tablet)

    @override
    async def async_select_option(self, option: str) -> None:
        """Show it."""
        await self.house.showing.show(self.tablet, option)


class HousePage(HouseEntity, SelectEntity):
    """The page on several tablets; without a value while they differ."""

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "display_page")

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the dashboards as well."""
        await super().async_added_to_hass()
        self.async_on_remove(self.house.showing.on_change(self.async_write_ha_state))

    @property
    @override
    def options(self) -> list[str]:
        return [PAGE_CLOCK, PAGE_TILES, *(page.name for page in self.house.showing.pages)]

    @property
    @override
    def current_option(self) -> str | None:
        shown = {self.house.showing.current(tablet) for tablet in self.tablets if tablet.online}
        return shown.pop() if len(shown) == 1 else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Show it everywhere."""
        if not (tablets := [tablet for tablet in self.tablets if tablet.online]):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_tablet_online")
        for tablet in tablets:
            await self.house.showing.show(tablet, option)
