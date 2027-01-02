# SPDX-License-Identifier: GPL-3.0-or-later
"""What can be changed after the setup, for one tablet and for all. Home Assistant lets only administrators in."""

from __future__ import annotations

import asyncio
from typing import Any, override

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector as sel

from . import agenda, quiet, speech
from .archive import day_of
from .const import (
    CONF_ROLE,
    OPT_ANNOUNCE_VOLUME,
    OPT_CALENDAR,
    OPT_DIRECTORY,
    OPT_EVERYBODY,
    OPT_INTERCOM,
    OPT_OWN_GROUPS,
    OPT_PHONES,
    OPT_PLAYER_ROOM,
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
from .music import MUSIC_ASSISTANT
from .numbers import is_number
from .settings import GROUPS
from .tablet import Tablet
from .voice import KEEP
from .words import reply, word

WAIT = "wait"
SILENT = "silent"
# Seconds until the player app of a tablet has reached Music Assistant, and that Home Assistant.
_APPEARS = 8
# The clock with the photos, and the one instead if somebody does not want it any more.
PHOTOS = "photos"
_OTHER_CLOCK = "forest"


def choice(options: list[str], key: str) -> sel.SelectSelector:
    """Return a choice whose names are in the translations."""
    return sel.SelectSelector(sel.SelectSelectorConfig(options=options, translation_key=key))


def several_groups() -> sel.SelectSelector:
    """Ask for groups of settings."""
    return sel.SelectSelector(
        sel.SelectSelectorConfig(
            options=list(GROUPS), multiple=True, translation_key="settings", mode=sel.SelectSelectorMode.LIST
        )
    )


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


def player_fields(given: dict[str, Any]) -> dict[Any, Any]:
    """Ask for the player of a tablet."""
    players = sel.EntitySelector(sel.EntitySelectorConfig(integration=MUSIC_ASSISTANT, domain="media_player"))
    return {
        vol.Optional("player", description=suggested(given.get("player"))): players,
        vol.Required("autostart", default=given.get("autostart", True)): sel.BooleanSelector(),
        vol.Required(OPT_PLAYER_ROOM, default=given.get(OPT_PLAYER_ROOM, True)): sel.BooleanSelector(),
    }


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
        options_of = self.config_entry.options
        tablet = the_house(self.hass).by_entry(self.config_entry.entry_id)
        music = ["music"] if tablet and the_house(self.hass).music.source() else []
        profile = ["profile"] if the_house(self.hass).profiles.of(self.config_entry.entry_id) else []
        photos = ["photos"] if tablet and "photo_seconds" in tablet.config else []
        backup = ["backup"] if tablet and tablet.online and the_house(self.hass).archive.of(self.config_entry) else []
        telephone = ["directory"] if tablet and "sip_targets" in tablet.config else []
        calendar = ["calendar"] if self.hass.states.async_entity_ids("calendar") or options_of.get(OPT_CALENDAR) else []
        options = ["messages", "voice", "timers", *calendar, *music, *photos, *profile, "intercom", *telephone, *backup]
        return self.async_show_menu(step_id="init", menu_options=options)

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

    async def async_step_calendar(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which calendars the tablet has."""
        old = dict(self.config_entry.options.get(OPT_CALENDAR) or {})
        if user_input is not None:
            if not user_input.get("calendars"):
                rest = {key: value for key, value in self.config_entry.options.items() if key != OPT_CALENDAR}
                return self.async_create_entry(data=rest)
            self._data = user_input | {"lines": int(user_input["lines"]), "days": int(user_input["days"])}
            return await self.async_step_calendar_which()
        able = ["calendar.CalendarEntityFeature.CREATE_EVENT"]
        # A calendar that is gone would keep the form from being sent.
        known = [ident for ident in old.get("calendars", []) if self.hass.states.get(ident)]
        write = old.get("write") if self.hass.states.get(str(old.get("write"))) else None
        schema = vol.Schema(
            {
                # Not as a default: that would come back when somebody empties the field.
                vol.Optional("calendars", description=suggested(known)): sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="calendar", multiple=True)
                ),
                vol.Required("lines", default=old.get("lines", 2)): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=0, max=agenda.MOST_LINES, step=1)
                ),
                vol.Required("days", default=old.get("days", 2)): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=1, max=agenda.MOST_DAYS, step=1)
                ),
                vol.Required("titles", default=old.get("titles", True)): sel.BooleanSelector(),
                vol.Optional("write", description=suggested(write)): sel.EntitySelector(
                    sel.EntitySelectorConfig(filter=[{"domain": "calendar", "supported_features": able}])
                ),
            }
        )
        return self.async_show_form(step_id="calendar", data_schema=schema, last_step=False)

    async def async_step_calendar_which(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask by what the appointments are known that count."""
        old = dict(self.config_entry.options.get(OPT_CALENDAR) or {})
        if user_input is not None:
            for key in ("only", "never", "important"):
                words = (" ".join(word.split()) for word in user_input.get(key, []))
                self._data[key] = list(dict.fromkeys(word for word in words if word))
            self._data["kind"] = user_input["kind"]
            return await self.async_step_calendar_remind()
        words = sel.TextSelector(sel.TextSelectorConfig(multiple=True))
        schema = vol.Schema(
            {
                vol.Required("kind", default=old.get("kind", agenda.ALL)): choice(
                    [agenda.ALL, agenda.TIMED, agenda.WHOLE_DAY], "calendar_kind"
                ),
                vol.Optional("only", description=suggested(old.get("only", []))): words,
                vol.Optional("important", description=suggested(old.get("important", []))): words,
                vol.Optional("never", description=suggested(old.get("never", []))): words,
            }
        )
        return self.async_show_form(step_id="calendar_which", data_schema=schema, last_step=False)

    async def async_step_calendar_remind(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whether and when it reminds of them."""
        options = self.config_entry.options
        old = dict(options.get(OPT_CALENDAR) or {})
        if user_input is not None:
            rule = self._data | user_input | {"before": int(user_input["before"])}
            return self.async_create_entry(data={**options, OPT_CALENDAR: rule})
        minutes = sel.NumberSelector(sel.NumberSelectorConfig(min=0, max=1440, step=1, unit_of_measurement="min", mode="box"))
        schema = vol.Schema(
            {
                vol.Required("remind", default=old.get("remind", agenda.OFF)): choice(
                    [agenda.OFF, agenda.CARD, agenda.SPOKEN, agenda.BOTH], "calendar_remind"
                ),
                vol.Required("about", default=old.get("about", agenda.ALL)): choice(
                    [agenda.ALL, agenda.IMPORTANT], "calendar_about"
                ),
                vol.Required("before", default=old.get("before", 15)): minutes,
                vol.Optional("evening", description=suggested(old.get("evening"))): sel.TimeSelector(),
            }
        )
        return self.async_show_form(step_id="calendar_remind", data_schema=schema)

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

    async def async_step_music(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which player of Music Assistant is this tablet."""
        house = the_house(self.hass)
        if (tablet := house.by_entry(self.config_entry.entry_id)) is None or not tablet.online:
            return self.async_abort(reason="not_online")
        music, errors = house.music, {}
        if user_input is not None:
            player = user_input.get("player", "")
            if not await tablet.change({"player_entity": player, "player_autostart": user_input["autostart"]}):
                errors = {"base": "only_there"}
            elif not (user_input["try"] and player):
                return self.async_create_entry(
                    data={**self.config_entry.options, OPT_PLAYER_ROOM: user_input[OPT_PLAYER_ROOM] and player}
                )
            else:
                language = self.hass.config.language
                text = reply(language, "here_is", name=tablet.name)
                if not await speech.on_speakers(self.hass, [player], text, language):
                    # Without a voice there is nothing to hear, and that must not look like the wrong tablet.
                    errors = {"try": "no_voice"}
            given = user_input
        else:
            player = music.player_of(tablet) or await self._find_player(tablet)
            given = {
                "player": player, "autostart": tablet.config.get("player_autostart", True) or not music.player_of(tablet),
                OPT_PLAYER_ROOM: bool(self.config_entry.options.get(OPT_PLAYER_ROOM, True)),
            }
        schema = player_fields(given) | {vol.Required("try", default=False): sel.BooleanSelector()}
        return self.async_show_form(
            step_id="music", data_schema=vol.Schema(schema), errors=errors,
            description_placeholders={"name": tablet.name, "server": music.server()},
        )

    async def _find_player(self, tablet: Tablet) -> str | None:
        """Start the player app, and see which player appears."""
        music = the_house(self.hass).music
        before = set(music.players())
        await tablet.send("set/player_start", "PRESS")
        for _ in range(_APPEARS):
            if player := music.guess(tablet.name, tablet.area_name, before):
                return player
            await asyncio.sleep(1)
        return None

    async def async_step_photos(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask how the photos are shown. Which ones is a matter of the album."""
        house = the_house(self.hass)
        if (tablet := house.by_entry(self.config_entry.entry_id)) is None or not tablet.online:
            return self.async_abort(reason="not_online")
        shown, errors = tablet.config.get("clock_style") == PHOTOS, {}
        given = {
            "show": shown, "seconds": tablet.config["photo_seconds"], "captions": tablet.config.get("photo_captions", True),
        }
        if user_input is not None:
            wanted = {"photo_seconds": int(user_input["seconds"]), "photo_captions": user_input["captions"]}
            if user_input["show"] != shown:
                wanted["clock_style"] = PHOTOS if user_input["show"] else _OTHER_CLOCK
            if await tablet.change(wanted):
                return self.async_create_entry(data=dict(self.config_entry.options))
            given, errors = user_input, {"base": "only_there"}
        seconds = sel.NumberSelector(sel.NumberSelectorConfig(min=10, max=3600, step=1, unit_of_measurement="s", mode="box"))
        schema = vol.Schema(
            {
                vol.Required("show", default=given["show"]): sel.BooleanSelector(),
                vol.Required("seconds", default=given["seconds"]): seconds,
                vol.Required("captions", default=given["captions"]): sel.BooleanSelector(),
            }
        )
        album = house.albums.of(self.config_entry.entry_id)
        return self.async_show_form(
            step_id="photos", data_schema=schema, errors=errors, description_placeholders={"album": album.title if album else "–"}
        )

    async def async_step_profile(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask what it keeps for itself."""
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(data={**options, OPT_OWN_GROUPS: user_input[OPT_OWN_GROUPS]})
        part = the_house(self.hass).profiles.of(self.config_entry.entry_id)
        schema = vol.Schema({vol.Required(OPT_OWN_GROUPS, default=options.get(OPT_OWN_GROUPS, [])): several_groups()})
        return self.async_show_form(
            step_id="profile", data_schema=schema,
            description_placeholders={"profile": part.title if part else "–"},
        )

    async def async_step_backup(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which state the tablet is to get back."""
        house = the_house(self.hass)
        if (tablet := house.by_entry(self.config_entry.entry_id)) is None or not tablet.online:
            return self.async_abort(reason="not_online")
        states, errors = {str(state["at"]): state for state in house.archive.of(self.config_entry)}, {}
        if user_input is not None:
            if await house.archive.put_back(tablet, states[user_input["state"]]):
                return self.async_create_entry(data=dict(self.config_entry.options))
            errors = {"base": "only_there"}
        options = [sel.SelectOptionDict(value=at, label=day_of(state)) for at, state in states.items()]
        which = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="backup", data_schema=vol.Schema({vol.Required("state"): which}), errors=errors)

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
