# SPDX-License-Identifier: GPL-3.0-or-later
"""What can be changed after the setup, for one tablet and for all. Home Assistant lets only administrators in."""

from __future__ import annotations

from typing import Any, override

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector as sel

from . import quiet
from .const import (
    CONF_ROLE,
    OPT_ANNOUNCE_VOLUME,
    OPT_DIRECTORY,
    OPT_EVERYBODY,
    OPT_INTERCOM,
    OPT_PHONES,
    OPT_QUIET,
    OPT_RING_TIME,
    OPT_SIP_NUMBER,
    OPT_SOUND,
    OPT_TIMERS_ON,
    OPT_UPDATES,
    OPT_VOICE,
    ROLE_ALARM_CLOCK,
)
from .house import the_house
from .intercom import RING_TIME
from .numbers import is_number
from .voice import KEEP
from .words import word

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


RULES = ("reachable", "calls", "doors")


class TabletOptions(OptionsFlow):
    """One tablet."""

    def __init__(self) -> None:
        """Begin with nothing chosen."""
        # What is being changed, where it is stored, and the rules that still need their times or their entity.
        self._key = ""
        self._data: dict[str, Any] = {}
        self._rest: dict[str, Any] = {}
        self._old: dict[str, Any] = {}
        self._open: list[str] = []

    @override
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask what it is about."""
        tablet = the_house(self.hass).by_entry(self.config_entry.entry_id)
        telephone = ["directory"] if tablet and "sip_targets" in tablet.config else []
        return self.async_show_menu(step_id="init", menu_options=["messages", "voice", "timers", "intercom", *telephone])

    async def async_step_messages(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask when the tablet is to be left alone."""
        options = self.config_entry.options
        old = dict(options.get(OPT_QUIET) or {})
        if user_input is not None:
            rest: dict[str, Any] = {OPT_ANNOUNCE_VOLUME: None}
            if (volume := user_input.get(OPT_ANNOUNCE_VOLUME)) is not None:
                rest[OPT_ANNOUNCE_VOLUME] = int(volume)
            rule = {"mode": user_input["quiet"], "then": user_input["then"]}
            return await self._ask(OPT_QUIET, {"quiet": rule}, {"quiet": old}, rest)
        percent = sel.NumberSelector(sel.NumberSelectorConfig(min=0, max=100, step=1, unit_of_measurement="%"))
        volume = vol.Optional(OPT_ANNOUNCE_VOLUME, description=suggested(options.get(OPT_ANNOUNCE_VOLUME)))
        schema = vol.Schema(
            {
                vol.Required("quiet", default=old.get("mode", quiet.NEVER)): choice(
                    [quiet.NEVER, quiet.TIMES, quiet.ENTITY, quiet.ALWAYS], "quiet"
                ),
                vol.Required("then", default=old.get("then", WAIT)): choice([WAIT, SILENT], "then"),
                volume: percent,
            }
        )
        return self.async_show_form(step_id="messages", data_schema=schema)

    async def async_step_intercom(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask who may reach whom, and when."""
        old = dict(self.config_entry.options.get(OPT_INTERCOM) or {})
        if user_input is not None:
            data = {name: user_input[name] for name in ("on", "name", "whom") if user_input.get(name)}
            rules = {name: {"mode": user_input[name]} for name in RULES}
            return await self._ask(OPT_INTERCOM, data | rules, old, {})
        house = the_house(self.hass)
        others = [
            sel.SelectOptionDict(value=entry.entry_id, label=entry.title)
            for entry in house.tablet_entries() if entry.entry_id != self.config_entry.entry_id
        ]
        others += [sel.SelectOptionDict(value=ident, label=group.title) for ident, group in house.groups().items()]
        known = {option["value"] for option in others}
        modes = choice([quiet.ALWAYS, quiet.TIMES, quiet.ENTITY, quiet.NEVER], "when")
        # An alarm clock in a bedroom is not to be rung at, unless somebody wants it.
        first = quiet.NEVER if self.config_entry.options.get(CONF_ROLE) == ROLE_ALARM_CLOCK else quiet.ALWAYS
        schema: dict[Any, Any] = {
            vol.Required("on", default=old.get("on", False)): sel.BooleanSelector(),
            vol.Optional("name", description=suggested(old.get("name"))): sel.TextSelector(),
            vol.Optional("whom", default=[ident for ident in old.get("whom", []) if ident in known]): sel.SelectSelector(
                sel.SelectSelectorConfig(options=others, multiple=True)
            ),
        }
        schema |= {vol.Required(name, default=(old.get(name) or {}).get("mode", first)): modes for name in RULES}
        return self.async_show_form(step_id="intercom", data_schema=vol.Schema(schema))

    async def async_step_voice(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask who answers, and when the microphone waits for the wake word."""
        old = dict(self.config_entry.options.get(OPT_VOICE) or {})
        if user_input is not None:
            data: dict[str, Any] = {"locked": user_input["locked"], "wake": {"mode": user_input["wake"]}}
            if pipeline := user_input.get("pipeline"):
                # What Home Assistant calls "preferred" is an empty field at the tablet.
                data["pipeline"] = "" if pipeline == "preferred" else pipeline
            return await self._ask(OPT_VOICE, data, old, {})
        pipeline = vol.Optional("pipeline", description=suggested(old["pipeline"] or "preferred" if "pipeline" in old else None))
        modes = [KEEP, quiet.ALWAYS, quiet.TIMES, quiet.ENTITY, quiet.NEVER]
        schema = vol.Schema(
            {
                pipeline: sel.AssistPipelineSelector(),
                vol.Required("wake", default=(old.get("wake") or {}).get("mode", KEEP)): choice(modes, "wake"),
                vol.Required("locked", default=old.get("locked", KEEP)): choice([KEEP, "yes", "no"], "locked"),
            }
        )
        return self.async_show_form(step_id="voice", data_schema=schema)

    async def async_step_timers(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask where its timers are shown, too."""
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(data={**options, OPT_TIMERS_ON: user_input[OPT_TIMERS_ON]})
        others = [
            sel.SelectOptionDict(value=entry.entry_id, label=entry.title)
            for entry in the_house(self.hass).tablet_entries() if entry.entry_id != self.config_entry.entry_id
        ]
        known = {option["value"] for option in others}
        old = [ident for ident in options.get(OPT_TIMERS_ON, []) if ident in known]
        field = sel.SelectSelector(sel.SelectSelectorConfig(options=others, multiple=True))
        return self.async_show_form(step_id="timers", data_schema=vol.Schema({vol.Required(OPT_TIMERS_ON, default=old): field}))

    async def async_step_directory(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for its number, and whose numbers it is to have."""
        options = self.config_entry.options
        errors: dict[str, str] = {}
        if user_input is not None:
            number = user_input.get(OPT_SIP_NUMBER, "").strip().replace(" ", "")
            if number and not is_number(number):
                errors[OPT_SIP_NUMBER] = "number_form"
            else:
                directory = {"on": user_input["on"], "who": user_input.get("who", [])}
                return self.async_create_entry(data={**options, OPT_SIP_NUMBER: number, OPT_DIRECTORY: directory})
        others = [
            sel.SelectOptionDict(value=ident, label=f"{name} ({number})")
            for ident, (name, number) in the_house(self.hass).directory.entries().items() if ident != self.config_entry.entry_id
        ]
        known = {option["value"] for option in others}
        old = options.get(OPT_DIRECTORY) or {}
        schema = vol.Schema(
            {
                vol.Optional(OPT_SIP_NUMBER, description=suggested(options.get(OPT_SIP_NUMBER))): sel.TextSelector(),
                vol.Required("on", default=old.get("on", False)): sel.BooleanSelector(),
                vol.Optional("who", default=[ident for ident in old.get("who", []) if ident in known]): sel.SelectSelector(
                    sel.SelectSelectorConfig(options=others, multiple=True)
                ),
            }
        )
        return self.async_show_form(step_id="directory", data_schema=schema, errors=errors)

    async def _ask(self, key: str, data: dict[str, Any], old: dict[str, Any], rest: dict[str, Any]) -> ConfigFlowResult:
        """Go on with the rules that need more than a choice."""
        self._key, self._data, self._old, self._rest = key, data, old, rest
        self._open = [
            name for name, rule in data.items() if isinstance(rule, dict) and rule.get("mode") in (quiet.TIMES, quiet.ENTITY)
        ]
        return await self._next()

    async def _next(self) -> ConfigFlowResult:
        if self._open:
            return self._form(self._data[self._open[0]]["mode"])
        chosen = {name: value for name, value in ({**self.config_entry.options} | self._rest).items() if value is not None}
        # Quiet time is stored by itself, the rules of the intercom together.
        return self.async_create_entry(data=chosen | {self._key: self._data.get(self._key, self._data)})

    def _form(self, mode: str) -> ConfigFlowResult:
        name = self._open[0]
        old = dict(self._old.get(name) or {})
        schema = times_schema(old) if mode == quiet.TIMES else entity_schema(old)
        return self.async_show_form(
            step_id=mode, data_schema=schema, description_placeholders={"what": word(self.hass, name)}
        )

    async def async_step_times(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask between which times."""
        return await self._take(user_input)

    async def async_step_entity(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which entity decides."""
        return await self._take(user_input)

    async def _take(self, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        if user_input is None:
            return self._form(self._data[self._open[0]]["mode"])
        self._data[self._open.pop(0)] |= user_input
        return await self._next()


class HouseOptions(OptionsFlow):
    """All tablets."""

    @override
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for what is common to all of them."""
        if user_input is not None:
            kept = {key: value for key, value in self.config_entry.options.items() if key != OPT_SOUND}
            user_input[OPT_RING_TIME] = int(user_input[OPT_RING_TIME])
            # An emptied name means that nobody can call everybody, which is not the same as never asked.
            return self.async_create_entry(data=kept | {OPT_EVERYBODY: ""} | user_input)
        options = self.config_entry.options
        phones = sel.DeviceSelector(sel.DeviceSelectorConfig(integration="mobile_app", multiple=True))
        schema = vol.Schema(
            {
                vol.Optional(OPT_PHONES, default=list(options.get(OPT_PHONES, []))): phones,
                vol.Optional(OPT_SOUND, description=suggested(options.get(OPT_SOUND))): sel.TextSelector(),
                vol.Optional(OPT_EVERYBODY, description=suggested(options.get(OPT_EVERYBODY, word(self.hass, "everybody")))): (
                    sel.TextSelector()
                ),
                vol.Required(OPT_RING_TIME, default=options.get(OPT_RING_TIME, RING_TIME)): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=10, max=80, step=5, unit_of_measurement="s")
                ),
                vol.Required(OPT_UPDATES, default=options.get(OPT_UPDATES, True)): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=schema, description_placeholders={"example": "/local/gong.mp3"}
        )
