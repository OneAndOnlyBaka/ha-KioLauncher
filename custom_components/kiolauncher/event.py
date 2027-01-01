# SPDX-License-Identifier: GPL-3.0-or-later
"""What happens at a door."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import DoorEntity, add_for_doors
from .house import House

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add one for each door."""
    add_for_doors(hass, add, Bell)


class Bell(DoorEntity, EventEntity):
    """The bell, and what came of it."""

    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = ["ring", "answered", "unanswered", "button", "ended", "failed"]  # noqa: RUF012

    def __init__(self, house: House, door: ConfigSubentry) -> None:
        """Name it."""
        super().__init__(house, door, "bell")

    @override
    async def async_added_to_hass(self) -> None:
        """Hear of the door."""
        self.async_on_remove(self.house.intercom.on_door(self._on_door))

    @callback
    def _on_door(self, door_id: str, what: str, fields: dict[str, Any]) -> None:
        if door_id == self.door.subentry_id:
            tablet = fields["tablet"]
            self._trigger_event(what, {**fields, "tablet": tablet.name} if tablet else {})
            self.async_write_ha_state()
