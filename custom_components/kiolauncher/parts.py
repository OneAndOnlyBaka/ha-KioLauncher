# SPDX-License-Identifier: GPL-3.0-or-later
"""What is added to the entry for all tablets: groups, and messages written once."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigSubentryFlow, SubentryFlowResult
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers import selector as sel

from . import messages, templates, words
from .const import SUB_TEMPLATE
from .house import the_house
from .intercom import RING_TIME
from .messages import Unfit
from .numbers import is_number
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

    def _known(self, ids: list[str]) -> list[str]:
        house = the_house(self.hass)
        known = {entry.entry_id for entry in house.tablet_entries()} | set(house.groups())
        return [ident for ident in ids if ident in known]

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


class PhoneFlow(_Part):
    """An ordinary telephone, for the directory."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for name and number."""
        return await self._ask("user", "", "", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change them."""
        old = self._get_reconfigure_subentry()
        return await self._ask("reconfigure", old.title, old.data["number"], user_input)

    async def _ask(self, step: str, name: str, number: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            name, number = user_input["name"].strip(), user_input["number"].strip().replace(" ", "")
            if not name or "=" in name:
                errors["name"] = "no_name"
            elif self._is_taken(name):
                errors["name"] = "name_taken"
            elif not is_number(number):
                errors["number"] = "number_form"
            else:
                return self._store(name, {"number": number})
        schema = vol.Schema({vol.Required("name", default=name): TEXT, vol.Required("number", default=number): TEXT})
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)


class TemplateFlow(_Part):
    """A message written once."""

    def __init__(self) -> None:
        """Begin with an empty one."""
        self._name = ""
        self._data: dict[str, Any] = {"kind": templates.CARD}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask what to begin with: a ready one, one of their own, or nothing."""
        ready = words.templates(self.hass.config.language)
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
        options.append(sel.SelectOptionDict(value=OWN, label=words.word(self.hass, "empty")))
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



class DoorFlow(_Part):
    """A door with a bell."""

    def __init__(self) -> None:
        """Begin with an empty one."""
        self._name = ""
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask what there is at the door."""
        errors: dict[str, str] = {}
        names = ("camera", "cameras", "sip", "buttons", "confirm")
        if user_input is not None:
            self._name = user_input["name"].strip()
            kept = {key: value for key, value in self._data.items() if key not in names}
            self._data = kept | {key: user_input[key] for key in names if user_input.get(key)}
            if not self._name:
                errors["name"] = "no_name"
            elif self._is_taken(self._name):
                errors["name"] = "name_taken"
            else:
                try:
                    self._data["buttons"] = [button["label"] for button in messages.buttons(self._data.get("buttons"))]
                except Unfit as err:
                    errors["buttons"] = err.key
            if not errors:
                return await self.async_step_where()
        old = self._data
        several = sel.TextSelector(sel.TextSelectorConfig(multiple=True))
        openers = sel.EntitySelectorConfig(domain=["lock", "cover", "binary_sensor"])
        schema = vol.Schema(
            {
                vol.Required("name", default=self._name): TEXT,
                vol.Optional("camera", description=suggested(old.get("camera"))): sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="camera")
                ),
                vol.Optional("cameras", default=old.get("cameras", [])): sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="camera", multiple=True)
                ),
                vol.Optional("sip", default=old.get("sip", [])): several,
                vol.Optional("buttons", default=old.get("buttons", [])): several,
                vol.Optional("confirm", description=suggested(old.get("confirm"))): sel.EntitySelector(openers),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change one."""
        old = self._get_reconfigure_subentry()
        self._name, self._data = old.title, dict(old.data)
        return await self.async_step_user()

    async def async_step_where(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask where it rings."""
        names = ("tablets", "ring_time", "more_tablets", "more_after", "bring_in")
        errors: dict[str, str] = {}
        if user_input is not None:
            kept = {key: value for key, value in self._data.items() if key not in names}
            self._data = kept | {key: user_input[key] for key in names if user_input.get(key)}
            self._data["ring_time"] = int(user_input["ring_time"])
            if self._data.get("more_tablets") and not self._data.get("more_after"):
                errors["more_after"] = "no_time"
            elif self._data.get("more_tablets") and messages.seconds(templates.span(self._data["more_after"]) or 0) > (
                self._data["ring_time"] - 10
            ):
                errors["more_after"] = "too_late"
            elif self._data.get("camera"):
                return await self.async_step_camera()
            else:
                return self._store(self._name, self._data)
        old = self._data
        tablets = self._tablets(groups=True)
        schema = vol.Schema(
            {
                vol.Optional("tablets", default=self._known(old.get("tablets", []))): tablets,
                vol.Required("ring_time", default=old.get("ring_time", RING_TIME)): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=10, max=300, step=5, unit_of_measurement="s")
                ),
                vol.Optional("more_tablets", default=self._known(old.get("more_tablets", []))): tablets,
                vol.Optional("more_after", description=suggested(old.get("more_after"))): sel.DurationSelector(),
                vol.Optional("bring_in", default=old.get("bring_in", False)): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="where", data_schema=schema, errors=errors)

    async def async_step_camera(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Say what the camera can do, and what is missing."""
        # Each finding has a text of its own, so each is a step.
        found = self._look_at(self._data["camera"])
        return self.async_show_menu(
            step_id=f"camera_{found}", menu_options=["save", "again"], description_placeholders={"camera": self._data["camera"]}
        )

    def _look_at(self, entity_id: str) -> str:
        # Without any camera Home Assistant may not even have what this needs.
        if "camera" not in self.hass.config.components:
            return "gone"
        from homeassistant.components.camera.const import StreamType
        from homeassistant.components.camera.helper import get_camera_from_entity_id

        try:
            camera = get_camera_from_entity_id(self.hass, entity_id)
        except HomeAssistantError:
            return "gone"
        able = camera.camera_capabilities
        if not able.frontend_stream_types:
            return "picture"
        if StreamType.WEB_RTC not in able.frontend_stream_types:
            return "silent"
        if able.two_way_audio:
            return "talks"
        return "labs" if camera.camera_entity_capabilities.two_way_audio else "listens"

    async def async_step_again(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Look again, after somebody has changed something."""
        return await self.async_step_camera()

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Keep it."""
        return self._store(self._name, self._data)


def _camera_steps() -> None:
    for found in ("gone", "picture", "silent", "talks", "listens", "labs"):
        setattr(DoorFlow, f"async_step_camera_{found}", DoorFlow.async_step_camera)


_camera_steps()


class AlarmFlow(_Part):
    """An alarm that is the same on several tablets."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask which alarm of which tablet."""
        house = the_house(self.hass)
        taken = {(part.data["origin"], part.data["alarm"]) for part in house.alarms.parts().values()}
        found = {}
        for who, tablet in house.tablets.items():
            for alarm in tablet.alarms or ():
                ident = str(alarm.get("id"))
                if (who, ident) not in taken and not ident.startswith("all_"):
                    name = str(alarm.get("name") or "")
                    label = " ".join(part for part in (name, str(alarm.get("time"))) if part)
                    found[f"{who}/{ident}"] = (who, ident, name or str(alarm.get("time")), f"{tablet.name}: {label}")
        if not found:
            return self.async_abort(reason="no_alarms")
        if user_input is not None:
            who, ident, name, _ = found[user_input["alarm"]]
            if self._is_taken(name):
                name = f"{name} ({house.tablets[who].name})"
            return self._keep(name, {"origin": who, "alarm": ident}, user_input)
        options = [sel.SelectOptionDict(value=key, label=label) for key, (*_, label) in found.items()]
        alarm = sel.SelectSelector(sel.SelectSelectorConfig(options=options))
        everywhere = [entry.entry_id for entry in house.tablet_entries()]
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required("alarm"): alarm} | self._fields(everywhere, True))
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change the tablets."""
        old = self._get_reconfigure_subentry()
        if user_input is not None:
            return self._keep(old.title, {name: old.data[name] for name in ("origin", "alarm")}, user_input)
        fields = self._fields(self._known(old.data["tablets"]), old.data["together"])
        return self.async_show_form(step_id="reconfigure", data_schema=vol.Schema(fields))

    def _fields(self, tablets: list[str], together: bool) -> dict[Any, Any]:
        return {
            vol.Required("tablets", default=tablets): self._tablets(groups=False),
            vol.Required("together", default=together): sel.BooleanSelector(),
        }

    def _keep(self, name: str, which: dict[str, Any], given: dict[str, Any]) -> SubentryFlowResult:
        return self._store(name, which | {"tablets": given["tablets"], "together": given["together"]})
