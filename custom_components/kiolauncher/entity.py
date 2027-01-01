# SPDX-License-Identifier: GPL-3.0-or-later
"""What the entities have in common."""

from __future__ import annotations

from typing import override

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, DOOR_MODEL, HOUSE_ID
from .house import House, the_house
from .tablet import Tablet


class TabletEntity(Entity):
    """An entity on the device the MQTT integration has made for the tablet."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, house: House, tablet: Tablet, key: str) -> None:
        """Join the tablet's device; describing one of our own would make a second."""
        self.house, self.tablet = house, tablet
        self._attr_unique_id = f"{tablet.id}_{key}"
        self._attr_translation_key = key
        self.device_entry = tablet.device

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the tablet."""
        self.async_on_remove(self.tablet.on_change(self.async_write_ha_state))


class HouseEntity(Entity):
    """An entity for all tablets or for a group of them."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, house: House, group: str, name: str, key: str) -> None:
        """Make the device for the group."""
        self.house, self.group_id = house, group
        self._attr_unique_id = f"{group}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, group)}, name=name, manufacturer="KioLauncher", entry_type=DeviceEntryType.SERVICE
        )

    @property
    def tablets(self) -> list[Tablet]:
        """The tablets that are meant."""
        return self.house.members(self.group_id)

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the tablets."""
        self.async_on_remove(self.house.on_change(self.async_write_ha_state))


def add_for_groups(
    hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback, *kinds: type[HouseEntity]
) -> None:
    """Add these entities for the house and for each group."""
    house = the_house(hass)
    add([kind(house, HOUSE_ID, entry.title) for kind in kinds])  # type: ignore[call-arg]
    for subentry_id, subentry in house.groups().items():
        add([kind(house, subentry_id, subentry.title) for kind in kinds], config_subentry_id=subentry_id)  # type: ignore[call-arg]


class DoorEntity(Entity):
    """An entity of a door."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, house: House, door: ConfigSubentry, key: str) -> None:
        """Make the device for the door."""
        self.house, self.door = house, door
        self._attr_unique_id = f"{door.subentry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, door.subentry_id)}, name=door.title, manufacturer="KioLauncher", model=DOOR_MODEL
        )


def add_for_doors(hass: HomeAssistant, add: AddConfigEntryEntitiesCallback, kind: type[DoorEntity]) -> None:
    """Add an entity for each door."""
    house = the_house(hass)
    for ident, door in house.intercom.doors().items():
        add([kind(house, door)], config_subentry_id=ident)  # type: ignore[call-arg, arg-type]
