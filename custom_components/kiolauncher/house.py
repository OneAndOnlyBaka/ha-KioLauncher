# SPDX-License-Identifier: GPL-3.0-or-later
"""All tablets together."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from functools import partial
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from . import keyfile
from .const import CONF_KEY, CONF_TOPIC, DOMAIN, HOUSE, HOUSE_ID
from .downloads import DownloadView
from .mosquitto import Certificate
from .tablet import Heard, Tablet

_LOGGER = logging.getLogger(__name__)


@callback
def the_house(hass: HomeAssistant) -> House:
    """Return what knows all tablets. The assistant needs it before the first entry has loaded the integration."""
    if HOUSE not in hass.data:
        hass.data[HOUSE] = House(hass)
        hass.http.register_view(DownloadView())
    return hass.data[HOUSE]


class House:
    """Knows the tablets whose entries are loaded, and what belongs to more than one of them."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin without any."""
        self.hass = hass
        self.tablets: dict[str, Tablet] = {}
        # What an assistant has made for a broker, by its flow.
        self.downloads: dict[str, Certificate] = {}
        self._ears: dict[str, list[Heard]] = {}
        self._changed: list[CALLBACK_TYPE] = []

    @property
    def entry(self) -> ConfigEntry | None:
        """The entry with what is common to all tablets."""
        return self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, HOUSE_ID)

    @callback
    def tablet_entries(self) -> list[ConfigEntry]:
        """Return the entries of all tablets, loaded or not."""
        return [entry for entry in self.hass.config_entries.async_entries(DOMAIN) if entry.unique_id != HOUSE_ID]

    def by_entry(self, entry_id: str) -> Tablet | None:
        """Return the tablet of an entry, if it is loaded."""
        return self.tablets.get(entry_id)

    def pick(self, entry_ids: Iterable[str]) -> list[Tablet]:
        """Return the loaded ones of these."""
        return [tablet for entry_id in entry_ids if (tablet := self.tablets.get(entry_id))]

    async def add(self, tablet: Tablet) -> None:
        """Take up a tablet whose entry is being loaded."""
        self.tablets[tablet.entry.entry_id] = tablet
        for event in self._ears:
            self._pass_on(tablet, event)
        tablet.entry.async_on_unload(tablet.on_change(self.changed))
        # Also if the rest of the loading fails.
        tablet.entry.async_on_unload(partial(self.remove, tablet))
        await self.update_key_file()
        self.changed()

    @callback
    def remove(self, tablet: Tablet) -> None:
        """Forget a tablet whose entry is unloaded."""
        self.tablets.pop(tablet.entry.entry_id, None)
        self.changed()

    @callback
    def listen(self, event: str, ear: Heard) -> CALLBACK_TYPE:
        """Hear of an event of any tablet, now or later."""
        if event not in self._ears:
            self._ears[event] = []
            for tablet in self.tablets.values():
                self._pass_on(tablet, event)
        self._ears[event].append(ear)
        return lambda: self._ears[event].remove(ear)

    @callback
    def _pass_on(self, tablet: Tablet, event: str) -> None:
        def ear(of: Tablet, fields: dict) -> None:
            for other in list(self._ears[event]):
                other(of, fields)

        tablet.entry.async_on_unload(tablet.listen(event, ear))

    @callback
    def on_change(self, act: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Hear that something about the tablets has changed."""
        self._changed.append(act)
        return lambda: self._changed.remove(act)

    @callback
    def changed(self) -> None:
        """Tell those who show something about all of them."""
        for act in list(self._changed):
            act()

    async def update_key_file(self, gone: str | None = None) -> None:
        """Keep the keys of all tablets in the file the templates sign with."""
        wanted = {entry.data[CONF_TOPIC]: entry.data[CONF_KEY] for entry in self.tablet_entries()}
        wanted.pop(gone, None)
        try:
            changed = await self.hass.async_add_executor_job(
                partial(keyfile.update, Path(self.hass.config.config_dir), wanted, {gone} if gone else set())
            )
        except keyfile.UnknownFile, OSError:
            _LOGGER.exception("The file for signing could not be brought up to date")
            ir.async_create_issue(
                self.hass, DOMAIN, "key_file", is_fixable=False, severity=ir.IssueSeverity.ERROR,
                translation_key="key_file", translation_placeholders={"path": f"custom_templates/{keyfile.NAME}"},
            )
            return
        ir.async_delete_issue(self.hass, DOMAIN, "key_file")
        if changed:
            await self.hass.services.async_call("homeassistant", "reload_custom_templates", blocking=True)
