# SPDX-License-Identifier: GPL-3.0-or-later
"""What a tablet shows and plays, chosen by name."""

from __future__ import annotations

from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .acting import acting_for
from .const import DOMAIN, HOUSE_ID, PAGE_CLOCK, PAGE_TILES
from .entity import HouseEntity, TabletEntity, add_for_groups
from .house import House, the_house
from .music import MUSIC_ASSISTANT, OFF
from .tablet import Tablet

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the choice."""
    if entry.unique_id == HOUSE_ID:
        add_for_groups(hass, entry, add, HousePage)
        if hass.config_entries.async_entries(MUSIC_ASSISTANT):
            add_for_groups(hass, entry, add, HouseMusic)
        return
    house, tablet = the_house(hass), entry.runtime_data
    add([TabletPage(house, tablet)])
    added = False

    @callback
    def look() -> None:
        """Offer music as soon as the tablet has a player, which may be long after the setup."""
        nonlocal added
        if not added and house.music.player_of(tablet):
            added = True
            add([TabletMusic(house, tablet)])

    entry.async_on_unload(house.music.on_change(look))
    entry.async_on_unload(tablet.on_change(look))
    look()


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


class TabletMusic(TabletEntity, SelectEntity):
    """The station or playlist on one tablet."""

    def __init__(self, house: House, tablet: Tablet) -> None:
        """Name it."""
        super().__init__(house, tablet, "music")

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the player and the library as well."""
        await super().async_added_to_hass()
        self.async_on_remove(self.house.music.on_change(self.async_write_ha_state))

    @property
    @override
    def available(self) -> bool:
        return self.house.music.ready(self.tablet)

    @property
    @override
    def options(self) -> list[str]:
        return [OFF, *(item.name for item in self.house.music.items)]

    @property
    @override
    def current_option(self) -> str | None:
        return self.house.music.current(self.tablet)

    @override
    async def async_select_option(self, option: str) -> None:
        """Play it, or stop."""
        await _play(self.house, [self.tablet], option, self._context)


class HouseMusic(HouseEntity, SelectEntity):
    """The music on several tablets, in time with each other; without a value while they differ."""

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "music")

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the players and the library as well."""
        await super().async_added_to_hass()
        self.async_on_remove(self.house.music.on_change(self.async_write_ha_state))

    @property
    @override
    def available(self) -> bool:
        return any(self.house.music.ready(tablet) for tablet in self.tablets)

    @property
    @override
    def options(self) -> list[str]:
        return [OFF, *(item.name for item in self.house.music.items)]

    @property
    @override
    def current_option(self) -> str | None:
        playing = {self.house.music.current(tablet) for tablet in self.tablets if self.house.music.ready(tablet)}
        return playing.pop() if len(playing) == 1 else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Play it everywhere, or stop."""
        await _play(self.house, self.tablets, option, self._context)


async def _play(house: House, tablets: list[Tablet], option: str, context: Context | None) -> None:
    with acting_for(context):
        if option == OFF:
            await house.music.stop(tablets)
        else:
            await house.music.play(tablets, option)
