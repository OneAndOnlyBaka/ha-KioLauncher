# SPDX-License-Identifier: GPL-3.0-or-later
"""How the tablets are, at a glance."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_PLAIN, HOUSE_ID
from .entity import HouseEntity, TabletEntity, add_for_groups
from .house import House, the_house
from .tablet import Tablet

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    """Add the sensors."""
    if entry.unique_id == HOUSE_ID:
        add_for_groups(hass, entry, add, Reachable, LastAnnouncement)
    else:
        add([Condition(the_house(hass), entry.runtime_data)])


class Condition(TabletEntity, SensorEntity):
    """The one thing about a tablet that needs a look first, or that all is well."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["fine", "offline", "wrong_key", "unsigned", "unencrypted"]  # noqa: RUF012
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, house: House, tablet: Tablet) -> None:
        """Name it."""
        super().__init__(house, tablet, "condition")

    @property
    @override
    def native_value(self) -> str:
        if not self.tablet.online:
            return "offline"
        if self.tablet.key_fits is False:
            return "wrong_key"
        if self.tablet.key_fits and not self.tablet.signs:
            return "unsigned"
        return "unencrypted" if self.tablet.entry.data.get(CONF_PLAIN) else "fine"

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        profiles = self.house.profiles
        profile = profiles.of(self.tablet.entry.entry_id)
        return {
            "version": self.tablet.states.get("version"),
            "role": self.tablet.entry.options.get("role"),
            "profile": profile.title if profile else None,
            "differs_in": list(profiles.differences(self.tablet)),
        }


class Reachable(HouseEntity, SensorEntity):
    """How many tablets are there."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it."""
        super().__init__(house, group, name, "reachable")

    @property
    @override
    def native_value(self) -> int:
        return sum(tablet.online for tablet in self.tablets)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "tablets": len(self.tablets),
            "not_reachable": [tablet.name for tablet in self.tablets if not tablet.online],
            "without_room": [tablet.name for tablet in self.tablets if tablet.area_id is None],
        }


class LastAnnouncement(HouseEntity, SensorEntity):
    """Where the last announcement was to be heard."""

    def __init__(self, house: House, group: str, name: str) -> None:
        """Name it; only for the house, a group hears the same ones."""
        super().__init__(house, group, name, "last_announcement")

    @property
    def _outcome(self) -> dict[str, str]:
        ours = {tablet.name for tablet in self.tablets}
        return {name: came for name, came in (self.house.last_announcement or {}).items() if name in ours}

    @property
    @override
    def native_value(self) -> str | None:
        outcome = self._outcome
        return f"{sum(came == 'heard' for came in outcome.values())}/{len(outcome)}" if outcome else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        outcome = self._outcome
        return {
            "heard": [name for name, came in outcome.items() if came == "heard"],
            "not_heard": {name: came for name, came in outcome.items() if came != "heard"},
        }
