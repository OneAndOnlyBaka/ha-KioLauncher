# SPDX-License-Identifier: GPL-3.0-or-later
"""What is added to the entry for all tablets: groups, and messages written once."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigSubentryFlow, SubentryFlowResult
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers import selector as sel

from . import messages, templates
from .const import SUB_TEMPLATE
from .house import the_house
from .messages import Unfit
from .options import choice, suggested

OWN = "own"
TEXT = sel.TextSelector()
LONG_TEMPLATE = sel.TemplateSelector()


class _Part(ConfigSubentryFlow):
    """What the assistants for the parts have in common."""

    def _tablets(self, groups: bool) -> sel.SelectSelector:
        house = the_house(self.hass)
        options = [sel.SelectOptionDict(value=entry.entry_id, label=entry.title) for entry in house.tablet_entries()]
        if groups:
            options += [sel.SelectOptionDict(value=ident, label=group.title) for ident, group in house.groups().items()]
        return sel.SelectSelector(sel.SelectSelectorConfig(options=options, multiple=True))

    def _is_taken(self, name: str) -> bool:
        """Whether another part of this kind has the name. It is what actions and people call it by."""
        own = self._get_reconfigure_subentry().subentry_id if self.source == SOURCE_RECONFIGURE else None
        return any(
            other.subentry_type == self._subentry_type and other.title.casefold() == name.casefold() and ident != own
            for ident, other in self._get_entry().subentries.items()
        )

    def _store(self, name: str, data: dict[str, Any]) -> SubentryFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_and_abort(self._get_entry(), self._get_reconfigure_subentry(), title=name, data=data)
        return self.async_create_entry(title=name, data=data)


class GroupFlow(_Part):
    """Several tablets under one name."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for name and tablets."""
        return await self._ask("user", {}, "", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change them."""
        old = self._get_reconfigure_subentry()
        return await self._ask("reconfigure", dict(old.data), old.title, user_input)

    async def _ask(
        self, step: str, old: dict[str, Any], name: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            name, old = user_input["name"].strip(), {"tablets": user_input["tablets"]}
            if not name:
                errors["name"] = "no_name"
            elif self._is_taken(name):
                errors["name"] = "name_taken"
            elif not old["tablets"]:
                errors["tablets"] = "no_tablets"
            else:
                return self._store(name, old)
        known = {entry.entry_id for entry in the_house(self.hass).tablet_entries()}
        tablets = [ident for ident in old.get("tablets", []) if ident in known]
        schema = vol.Schema(
            {vol.Required("name", default=name): TEXT, vol.Required("tablets", default=tablets): self._tablets(groups=False)}
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)


class TemplateFlow(_Part):
    """A message written once."""

    def __init__(self) -> None:
        """Begin with an empty one."""
        self._name = ""
        self._data: dict[str, Any] = {"kind": templates.CARD}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask what to begin with: a ready one, one of their own, or nothing."""
        ready = await self.hass.async_add_executor_job(templates.ready, self.hass.config.language)
        own = {ident: part for ident, part in self._get_entry().subentries.items() if part.subentry_type == SUB_TEMPLATE}
        if user_input is not None:
            start = user_input["start"]
            if start in ready:
                self._data = dict(ready[start])
                self._name = self._data.pop("name")
            elif start in own:
                self._data = dict(own[start].data)
            return await self.async_step_text()
        options = [sel.SelectOptionDict(value=key, label=fields["name"]) for key, fields in ready.items()]
        options += [sel.SelectOptionDict(value=ident, label=part.title) for ident, part in own.items()]
        empty = "Leer" if self.hass.config.language.startswith("de") else "Empty"
        options.append(sel.SelectOptionDict(value=OWN, label=empty))
        start = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Required("start"): start}))

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change one."""
        old = self._get_reconfigure_subentry()
        self._name, self._data = old.title, dict(old.data)
        return await self.async_step_text()

    async def async_step_text(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask what it says."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._name = user_input["name"].strip()
            kept = {key: value for key, value in self._data.items() if key not in templates.TEXT_FIELDS}
            self._data = kept | {key: user_input[key] for key in templates.TEXT_FIELDS if user_input.get(key)}
            if not self._name:
                errors["name"] = "no_name"
            elif self._is_taken(self._name):
                errors["name"] = "name_taken"
            else:
                errors = self._check()
            if not errors:
                return await self.async_step_when()
        old = self._data
        schema = vol.Schema(
            {
                vol.Required("name", default=self._name): TEXT,
                vol.Required("kind", default=old["kind"]): choice(templates.KINDS, "kind"),
                vol.Optional("title", description=suggested(old.get("title"))): LONG_TEMPLATE,
                vol.Optional("message", description=suggested(old.get("message"))): LONG_TEMPLATE,
                vol.Optional("buttons", default=old.get("buttons", [])): sel.TextSelector(sel.TextSelectorConfig(multiple=True)),
                vol.Optional("cameras", default=old.get("cameras", [])): sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="camera", multiple=True)
                ),
                vol.Optional("icon", description=suggested(old.get("icon"))): sel.IconSelector(),
                vol.Optional("tone", default=old.get("tone", "neutral")): choice(messages.TONES, "tone"),
                vol.Optional("progress", description=suggested(old.get("progress"))): LONG_TEMPLATE,
            }
        )
        return self.async_show_form(
            step_id="text", data_schema=schema, errors=errors,
            description_placeholders={"name": "{{ name }}", "state": "{{ state }}"},
        )

    def _check(self) -> dict[str, str]:
        """Look for what the form does not see by itself."""
        try:
            messages.buttons(self._data.get("buttons"))
        except Unfit as err:
            return {"buttons": err.key}
        if not (self._data.get("title") or self._data.get("message")):
            return {"message": "empty_message"}
        return {}

    async def async_step_when(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask on which tablets, and when by itself."""
        names = ("tablets", "entity", "state", "below", "for", "timeout", "urgent", "only_where_somebody_is", "phones_after")
        errors: dict[str, str] = {}
        if user_input is not None:
            kept = {key: value for key, value in self._data.items() if key not in names}
            self._data = kept | {key: user_input[key] for key in names if user_input.get(key) not in (None, "", [], False)}
            if self._data.get("state") and "below" in self._data:
                errors["below"] = "state_or_below"
            else:
                return await self.async_step_check()
        old = self._data
        duration = sel.DurationSelector()
        schema: dict[Any, Any] = {
            vol.Optional("tablets", default=self._known(old.get("tablets", []))): self._tablets(groups=True),
            vol.Optional("entity", description=suggested(old.get("entity"))): sel.EntitySelector(),
            vol.Optional("state", description=suggested(old.get("state"))): TEXT,
            vol.Optional("below", description=suggested(old.get("below"))): sel.NumberSelector(
                sel.NumberSelectorConfig(mode=sel.NumberSelectorMode.BOX, step="any")
            ),
            vol.Optional("for", description=suggested(old.get("for"))): duration,
            vol.Optional("timeout", description=suggested(old.get("timeout"))): duration,
        }
        if old["kind"] == templates.CARD:
            schema |= {
                vol.Optional("urgent", default=old.get("urgent", False)): sel.BooleanSelector(),
                vol.Optional("only_where_somebody_is", default=old.get("only_where_somebody_is", False)): sel.BooleanSelector(),
                vol.Optional("phones_after", description=suggested(old.get("phones_after"))): duration,
            }
        return self.async_show_form(step_id="when", data_schema=vol.Schema(schema), errors=errors)

    def _known(self, ids: list[str]) -> list[str]:
        house = the_house(self.hass)
        known = {entry.entry_id for entry in house.tablet_entries()} | set(house.groups())
        return [ident for ident in ids if ident in known]

    async def async_step_check(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show what it says now."""
        return self._show_check("")

    def _show_check(self, sent: str) -> SubentryFlowResult:
        title = text = ""
        try:
            made = templates.fields(self.hass, self._data)
            built = templates.payload(self._data, made, "preview")
            title, text = str(built.get("title") or "–"), str(built.get("message") or built.get("text") or "–")
        except TemplateError as err:
            sent = sent or str(err)
        except Unfit as err:
            sent = sent or err.key
        return self.async_show_menu(
            step_id="check",
            menu_options=["save", "test", "text"],
            description_placeholders={"title": title, "text": text, "sent": sent},
        )

    async def async_step_test(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Send it for a try."""
        house = the_house(self.hass)
        tablets = [tablet for tablet in templates.chosen(house, self._data.get("tablets", ())) if tablet.online]
        try:
            made = templates.fields(self.hass, self._data, instead={"timeout": 60})
            built = templates.payload(self._data, made, "template_test")
            # Somebody is looking at the tablet for it, so neither quiet times nor empty rooms hold it back.
            data = self._data | {"urgent": True, "only_where_somebody_is": False, "phones_after": None}
            await templates.show(house, data, built, "template_test", tablets)
        except (HomeAssistantError, Unfit) as err:
            return self._show_check(str(err))
        return self._show_check("→ " + (", ".join(tablet.name for tablet in tablets) or "–"))

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Keep it."""
        return self._store(self._name, self._data)

