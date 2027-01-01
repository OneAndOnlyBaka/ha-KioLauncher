# SPDX-License-Identifier: GPL-3.0-or-later
"""What can be changed after the setup, for one tablet and for all. Home Assistant lets only administrators in."""

from __future__ import annotations

from typing import Any, override

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector as sel

from . import quiet
from .const import OPT_ANNOUNCE_VOLUME, OPT_PHONES, OPT_QUIET, OPT_SOUND, OPT_UPDATES

WAIT = "wait"
SILENT = "silent"


def choice(options: list[str], key: str) -> sel.SelectSelector:
    """Return a choice whose names are in the translations."""
    return sel.SelectSelector(sel.SelectSelectorConfig(options=options, translation_key=key))


def suggested(value: Any) -> dict[str, Any]:
    """Return what fills a field in and still lets somebody empty it."""
    return {"suggested_value": value}


def times_schema(rule: dict[str, Any]) -> vol.Schema:
    """Ask between which times."""
    return vol.Schema(
        {
            vol.Required("from", default=rule.get("from", "22:00:00")): sel.TimeSelector(),
            vol.Required("until", default=rule.get("until", "07:00:00")): sel.TimeSelector(),
        }
    )


def entity_schema(rule: dict[str, Any]) -> vol.Schema:
    """Ask which entity decides."""
    domains = ["binary_sensor", "calendar", "input_boolean", "schedule", "switch"]
    entity = vol.Required("entity", description=suggested(rule.get("entity")))
    return vol.Schema({entity: sel.EntitySelector(sel.EntitySelectorConfig(domain=domains))})


class TabletOptions(OptionsFlow):
    """One tablet."""

    def __init__(self) -> None:
        """Begin with nothing chosen."""
        self._chosen: dict[str, Any] = {}
        self._rule: dict[str, Any] = {}

    @property
    def _old(self) -> dict[str, Any]:
        return dict(self.config_entry.options.get(OPT_QUIET) or {})

    @override
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask when the tablet is to be left alone."""
        options = self.config_entry.options
        if user_input is not None:
            self._rule = {"mode": user_input["quiet"], "then": user_input["then"]}
            self._chosen = {key: value for key, value in options.items() if key != OPT_ANNOUNCE_VOLUME}
            if (volume := user_input.get(OPT_ANNOUNCE_VOLUME)) is not None:
                self._chosen[OPT_ANNOUNCE_VOLUME] = int(volume)
            if self._rule["mode"] == quiet.TIMES:
                return await self.async_step_times()
            if self._rule["mode"] == quiet.ENTITY:
                return await self.async_step_entity()
            return self._save()
        percent = sel.NumberSelector(sel.NumberSelectorConfig(min=0, max=100, step=1, unit_of_measurement="%"))
        volume = vol.Optional(OPT_ANNOUNCE_VOLUME, description=suggested(options.get(OPT_ANNOUNCE_VOLUME)))
        schema = vol.Schema(
            {
                vol.Required("quiet", default=self._old.get("mode", quiet.NEVER)): choice(
                    [quiet.NEVER, quiet.TIMES, quiet.ENTITY, quiet.ALWAYS], "quiet"
                ),
                vol.Required("then", default=self._old.get("then", WAIT)): choice([WAIT, SILENT], "then"),
                volume: percent,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

    async def async_step_times(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask between which times."""
        if user_input is None:
            return self.async_show_form(step_id="times", data_schema=times_schema(self._old))
        self._rule |= user_input
        return self._save()

    async def async_step_entity(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which entity decides."""
        if user_input is None:
            return self.async_show_form(step_id="entity", data_schema=entity_schema(self._old))
        self._rule |= user_input
        return self._save()

    def _save(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._chosen | {OPT_QUIET: self._rule})


class HouseOptions(OptionsFlow):
    """All tablets."""

    @override
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for what is common to all of them."""
        if user_input is not None:
            kept = {key: value for key, value in self.config_entry.options.items() if key != OPT_SOUND}
            return self.async_create_entry(data=kept | {key: value for key, value in user_input.items() if value != ""})
        options = self.config_entry.options
        phones = sel.DeviceSelector(sel.DeviceSelectorConfig(integration="mobile_app", multiple=True))
        schema = vol.Schema(
            {
                vol.Optional(OPT_PHONES, default=list(options.get(OPT_PHONES, []))): phones,
                vol.Optional(OPT_SOUND, description=suggested(options.get(OPT_SOUND))): sel.TextSelector(),
                vol.Required(OPT_UPDATES, default=options.get(OPT_UPDATES, True)): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=schema, description_placeholders={"example": "/local/gong.mp3"}
        )
