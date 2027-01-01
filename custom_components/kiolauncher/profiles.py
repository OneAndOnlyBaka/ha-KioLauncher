# SPDX-License-Identifier: GPL-3.0-or-later
"""Profiles: the same look on several tablets, taken from one of them.

A profile is given to a tablet once, when somebody saves it or asks for it, or when a tablet that was away comes back. What is
changed at a tablet later stays: it is shown as a difference and never overwritten by itself.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import CONF_HA_URL, DOMAIN, OPT_OWN_GROUPS, SUB_PROFILE
from .settings import GROUPS, only_from
from .tablet import Tablet

if TYPE_CHECKING:
    from .house import House

_LOGGER = logging.getLogger(__name__)


class Profiles:
    """Knows which profile belongs to which tablet, and who still lacks it."""

    def __init__(self, house: House) -> None:
        """Begin."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._store: Store[dict[str, str]] = Store(self.hass, 1, f"{DOMAIN}.profiles")
        # By tablet: which version of which profile it was given.
        self._given: dict[str, str] = {}

    @callback
    def parts(self) -> dict[str, ConfigSubentry]:
        """Return the profiles."""
        entry = self._house.entry
        return {ident: part for ident, part in (entry.subentries if entry else {}).items() if part.subentry_type == SUB_PROFILE}

    @callback
    def of(self, entry_id: str) -> ConfigSubentry | None:
        """Return the profile of a tablet."""
        return next((part for part in self.parts().values() if entry_id in part.data["tablets"]), None)

    @callback
    def give(self, profile: str | None, tablets: list[str]) -> None:
        """Take tablets out of the other profiles: each has one."""
        entry = self._house.entry
        assert entry is not None
        for ident, other in self.parts().items():
            rest = [one for one in other.data["tablets"] if one not in tablets]
            if ident != profile and rest != list(other.data["tablets"]):
                self.hass.config_entries.async_update_subentry(entry, other, data={**other.data, "tablets": rest})

    @callback
    def differences(self, tablet: Tablet, data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        """Return by group what the tablet has otherwise than its profile, without the groups it is to have for itself."""
        if data is None:
            part = self.of(tablet.entry.entry_id)
            if part is None:
                return {}
            data = dict(part.data)
        own = tablet.entry.options.get(OPT_OWN_GROUPS, ())
        wanted = only_from(tablet.entry.data.get(CONF_HA_URL), data["settings"])
        found = {}
        for group in data["groups"]:
            # A setting this launcher does not have is none that differs.
            other = {
                name: wanted[name] for name in GROUPS[group]
                if name in wanted and name in tablet.config and tablet.config[name] != wanted[name]
            }
            if other and group not in own:
                found[group] = other
        return found

    async def apply(self, tablet: Tablet) -> bool:
        """Give a tablet its profile. Returns whether it is there to take it."""
        part = self.of(tablet.entry.entry_id)
        if part is None or not tablet.online or not tablet.config:
            return False
        if changes := {name: value for group in self.differences(tablet).values() for name, value in group.items()}:
            await tablet.send("config/set", changes)
        self._given[tablet.id] = f"{part.subentry_id}/{part.data['version']}"
        self._store.async_delay_save(lambda: self._given, 2)
        return True

    async def start(self, entry: ConfigEntry) -> None:
        """Give profiles to those who were away when they were saved."""
        self._given = await self._store.async_load() or {}
        entry.async_on_unload(self._house.on_change(self.look))
        self.look()

    @callback
    def look(self) -> None:
        """See who still lacks the version somebody has saved."""
        for tablet in self._house.tablets.values():
            part = self.of(tablet.entry.entry_id)
            if part is None or not tablet.online or not tablet.config:
                continue
            version = f"{part.subentry_id}/{part.data['version']}"
            if self._given.get(tablet.id) != version:
                # At once, or the next change would ask again.
                self._given[tablet.id] = version
                self.hass.async_create_task(self._apply(tablet))

    async def _apply(self, tablet: Tablet) -> None:
        try:
            await self.apply(tablet)
        except HomeAssistantError as err:
            _LOGGER.debug("%s was not given its profile: %s", tablet.id, err)
            self._given.pop(tablet.id, None)
