# SPDX-License-Identifier: GPL-3.0-or-later
"""The assistant for a profile: whose look it is, what belongs to it, and who gets it."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import SOURCE_RECONFIGURE, SubentryFlowResult
from homeassistant.helpers import selector as sel

from .house import the_house
from .options import several_groups, suggested
from .parts import TEXT, Part
from .settings import GROUPS, kept
from .tablet import now_ms
from .words import word


class ProfileFlow(Part):
    """The same look on several tablets."""

    def __init__(self) -> None:
        """Begin with an empty one."""
        self._name = ""
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for everything."""
        return await self._ask("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change it, or take the look over anew."""
        if user_input is None:
            old = self._get_reconfigure_subentry()
            self._name, self._data = old.title, dict(old.data)
        return await self._ask("reconfigure", user_input)

    async def _ask(self, step: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        house = the_house(self.hass)
        there = {ident: tablet.name for ident, tablet in house.tablets.items() if tablet.config}
        errors: dict[str, str] = {}
        if user_input is not None:
            self._name = user_input["name"].strip()
            self._data |= {"groups": user_input["groups"], "tablets": user_input["tablets"]}
            if source := user_input.get("source"):
                self._data["settings"] = kept(house.tablets[source].config)
            if not self._name:
                errors["name"] = "no_name"
            elif self._is_taken(self._name):
                errors["name"] = "name_taken"
            elif not user_input["groups"]:
                errors["groups"] = "no_groups"
            else:
                return await self.async_step_check()
        elif step == "user" and not there:
            return self.async_abort(reason="nobody_there")
        options = [sel.SelectOptionDict(value=ident, label=name) for ident, name in there.items()]
        source_field = sel.SelectSelector(sel.SelectSelectorConfig(options=options))
        # Without one a profile that exists keeps what it has.
        source = vol.Required("source") if step == "user" else vol.Optional("source", description=suggested(None))
        schema = vol.Schema(
            {
                vol.Required("name", default=self._name): TEXT,
                source: source_field,
                vol.Required("groups", default=self._data.get("groups", list(GROUPS))): several_groups(),
                vol.Required("tablets", default=self._known(self._data.get("tablets", []))): self._tablets(groups=False),
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    async def async_step_check(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Say what will change where, before it does."""
        house = the_house(self.hass)
        if user_input is not None:
            own = self._get_reconfigure_subentry().subentry_id if self.source == SOURCE_RECONFIGURE else None
            house.profiles.give(own, self._data["tablets"])
            return self._store(self._name, self._data | {"version": now_ms()})
        lines = []
        for entry in house.tablet_entries():
            if entry.entry_id not in self._data["tablets"]:
                continue
            tablet = house.by_entry(entry.entry_id)
            if tablet is None or not tablet.online:
                what = word(self.hass, "profile_later")
            else:
                found = house.profiles.differences(tablet, self._data)
                what = ", ".join(word(self.hass, f"group_{group}") for group in found) or word(self.hass, "profile_same")
            lines.append(f"- {entry.title}: {what}")
        return self.async_show_form(
            step_id="check", data_schema=vol.Schema({}), last_step=True,
            description_placeholders={"changes": "\n".join(lines) or "–"},
        )
