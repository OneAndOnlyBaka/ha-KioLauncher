# SPDX-License-Identifier: GPL-3.0-or-later
"""The part of the assistant about intercom, telephone, music and photos. Everything goes to the tablet directly."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import selector as sel

from . import quiet
from .api import SetupClient
from .const import OPT_INTERCOM, OPT_PLAYER_ROOM, OPT_SIP_NUMBER, ROLE_ALARM_CLOCK
from .house import the_house
from .options import choice, player_fields, suggested

_TEXT = sel.TextSelector()
_SECRET = sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD))
_LINES = sel.TextSelector(sel.TextSelectorConfig(multiple=True))
# A name, and the keys after the last equals sign.
_BUTTON = re.compile(r".*[^=\s].*=\s*[0-9*#A-Da-d]{1,16}")
_BUTTONS = 6
_TRANSPORTS = ["tls", "tcp", "udp"]
_DOORS = 6
# Seconds until a telephone system has let somebody in or not.
_SIGN_IN = 20


def door_fields(slot: int) -> dict[str, str]:
    """Return what the settings of a door at the telephone system are called on the tablet."""
    prefix = "sip_door_" if slot == 1 else f"door{slot}_"
    return {name: prefix + name for name in ("name", "number", "call", "buttons")}


class TalkSteps(ConfigFlow):
    """Asks for the intercom and the telephone. The rest of the assistant goes on when it is done."""

    _client: SetupClient | None
    _info: dict[str, Any]
    _name: str
    _plain: set[str]
    _role: str

    def __init__(self) -> None:
        """Begin with nothing asked."""
        # The settings as the tablet has them, and what is to be changed.
        self._there: dict[str, Any] = {}
        # It was set up before: what it has is the answer to begin with.
        self._runs = False
        self._talk: dict[str, Any] = {}
        self._intercom: bool | None = None
        self._phone: dict[str, Any] = {}
        self._phone_cert: str | None = None
        self._phone_cert_accepted: str | None = None
        self._number: str | None = None
        self._slot = 0
        self._player_room: bool | None = None
        self._photos: bool | None = None

    @property
    def _had_photos(self) -> bool:
        """Whether the tablet was told before to take its photos from here."""
        raise NotImplementedError

    def old_options(self) -> dict[str, Any]:
        """Return what was chosen for this tablet before."""
        raise NotImplementedError

    async def async_step_apply(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Go on with the rest."""
        raise NotImplementedError

    def _value(self, name: str, default: Any = "") -> Any:
        value = (self._there.get(name) or {}).get("value")
        return default if value is None else value

    # The intercom

    async def async_step_intercom(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whether the tablet takes part."""
        assert self._client is not None
        self._there = await self._client.settings()
        if "intercom_enabled" not in self._there:
            return await self._ask_for_phone()
        if user_input is not None:
            self._intercom = user_input["on"]
            self._talk["intercom_enabled"] = self._intercom
            return await (self.async_step_microphone() if self._intercom else self._ask_for_phone())
        old = self.old_options().get(OPT_INTERCOM)
        if old:
            on = old.get("on", False)
        else:
            on = self._value("intercom_enabled") is True if self._runs else self._role != ROLE_ALARM_CLOCK
        return self.async_show_form(
            step_id="intercom", data_schema=vol.Schema({vol.Required("on", default=on): sel.BooleanSelector()})
        )

    async def async_step_microphone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say what only somebody at the tablet can do."""
        assert self._client is not None
        if (await self._client.status()).get("permissions", {}).get("microphone", True):
            return await self._ask_for_phone()
        return self.async_show_menu(step_id="microphone", menu_options=["microphone", "without_microphone"])

    async def async_step_without_microphone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Go on; who calls is heard all the same."""
        return await self._ask_for_phone()

    def sound_options(self) -> dict[str, Any]:
        """Return what the integration keeps about all this."""
        made: dict[str, Any] = {} if self._player_room is None else {OPT_PLAYER_ROOM: self._player_room}
        if self._number is not None:
            made[OPT_SIP_NUMBER] = self._number
        if self._intercom is not None:
            old = self.old_options().get(OPT_INTERCOM)
            # An alarm clock can call, but nobody rings at it unless somebody wants that.
            first = quiet.NEVER if self._role == ROLE_ALARM_CLOCK else quiet.ALWAYS
            rules = {"reachable": {"mode": first}, "calls": {"mode": quiet.ALWAYS}, "doors": {"mode": first}}
            made[OPT_INTERCOM] = (dict(old) if old else rules) | {"on": self._intercom}
        return made

    # The telephone

    async def _ask_for_phone(self) -> ConfigFlowResult:
        if "sip_server" not in self._there:
            return await self.async_step_music()
        return self.async_show_menu(step_id="phone", menu_options=["phone_account", "no_phone"])

    async def async_step_phone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer the telephone."""
        return await self._ask_for_phone()

    async def async_step_no_phone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Leave the telephone as it is."""
        self._phone = {}
        self._plain.discard("phone")
        # An account that works without encryption goes on working, and stays visible as the exception it is.
        if self._value("sip_enabled", False) and self._value("sip_transport") in ("tcp", "udp"):
            self._plain.add("phone")
        return await self.async_step_music()

    async def async_step_phone_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the account at the telephone system."""
        errors: dict[str, str] = {}
        stored = bool((self._there.get("sip_password") or {}).get("stored"))
        if user_input is not None:
            server = user_input["server"].strip()
            password = user_input.get("password", "")
            self._phone = {
                "sip_enabled": True, "sip_server": server, "sip_user": user_input["username"].strip(),
                "sip_transport": user_input["transport"],
            }
            if password:
                self._phone["sip_password"] = password
            self._number = user_input.get("number", "").strip()
            self._plain.discard("phone")
            # The tablet forgets the password when the server changes: it was meant for the other one.
            if not password and (not stored or server != self._value("sip_server")):
                errors["password"] = "no_password"
            elif user_input["transport"] != "tls":
                return await self.async_step_plain_phone()
            else:
                return await self.async_step_phone_doors()
        given = self._phone
        schema = vol.Schema(
            {
                vol.Required("server", default=given.get("sip_server", self._value("sip_server"))): _TEXT,
                vol.Required("username", default=given.get("sip_user", self._value("sip_user"))): _TEXT,
                vol.Optional("password"): _SECRET,
                # Encrypted is offered even if it is not what the tablet has now.
                vol.Required("transport", default=given.get("sip_transport", "tls")): choice(_TRANSPORTS, "transport"),
                vol.Optional("number", description=suggested(self._number or self.old_options().get(OPT_SIP_NUMBER))): _TEXT,
            }
        )
        return self.async_show_form(step_id="phone_account", data_schema=schema, errors=errors)

    async def async_step_plain_phone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Make somebody confirm that calls go without encryption."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                self._plain.add("phone")
                return await self.async_step_phone_doors()
            errors["confirm"] = "not_confirmed"
        schema = vol.Schema({vol.Required("confirm", default=False): sel.BooleanSelector()})
        return self.async_show_form(step_id="plain_phone", data_schema=schema, errors=errors)

    async def async_step_phone_doors(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the doors at the telephone system, to change one or to add one."""
        names = [self._door(slot, "name") or self._door(slot, "number") for slot in range(1, _DOORS + 1)]
        return self.async_show_menu(
            step_id="phone_doors",
            menu_options=["doors_done", *(["phone_door"] if "sip_door_number" in self._there else [])],
            description_placeholders={"doors": ", ".join(name for name in names if name) or "–"},
        )

    def _door(self, slot: int, name: str) -> Any:
        field = door_fields(slot)[name]
        return self._phone.get(field, self._value(field, [] if name == "buttons" else ""))

    async def async_step_phone_door(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which door."""
        if user_input is not None:
            self._slot = int(user_input["slot"])
            return await self.async_step_phone_door_fields()
        names = {slot: self._door(slot, "name") or self._door(slot, "number") or "–" for slot in range(1, _DOORS + 1)}
        options = [sel.SelectOptionDict(value=str(slot), label=f"{slot}: {name}") for slot, name in names.items()]
        # The first place that is free.
        free = next((option["value"] for option in options if option["label"].endswith(": –")), "1")
        schema = vol.Schema({vol.Required("slot", default=free): sel.SelectSelector(sel.SelectSelectorConfig(options=options))})
        return self.async_show_form(step_id="phone_door", data_schema=schema)

    async def async_step_phone_door_fields(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for its numbers, and the keys it expects."""
        errors: dict[str, str] = {}
        if user_input is not None:
            lines = [line.strip() for line in user_input.get("buttons", []) if line.strip()]
            fields = door_fields(self._slot)
            self._phone |= {fields[name]: user_input.get(name, "").strip() for name in ("name", "number", "call")}
            self._phone[fields["buttons"]] = lines
            if not all(_BUTTON.fullmatch(line) for line in lines) or len(lines) > _BUTTONS:
                errors["buttons"] = "button_form"
            else:
                return await self.async_step_phone_doors()
        schema = vol.Schema(
            {
                vol.Optional("name", description=suggested(self._door(self._slot, "name"))): _TEXT,
                vol.Optional("number", description=suggested(self._door(self._slot, "number"))): _TEXT,
                vol.Optional("call", description=suggested(self._door(self._slot, "call"))): _TEXT,
                vol.Optional("buttons", default=list(self._door(self._slot, "buttons"))): _LINES,
            }
        )
        return self.async_show_form(step_id="phone_door_fields", data_schema=schema, errors=errors)

    async def async_step_doors_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Go on."""
        return await self.async_step_music()

    # Music

    async def async_step_music(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which player of Music Assistant is this tablet, if there is a Music Assistant."""
        music = the_house(self.hass).music
        if "player_entity" not in self._there or music.source() is None:
            return await self.async_step_photos()
        if user_input is not None:
            self._player_room = user_input[OPT_PLAYER_ROOM] and user_input.get("player", "")
            self._talk |= {"player_entity": user_input.get("player", ""), "player_autostart": user_input["autostart"]}
            return await self.async_step_photos()
        known = self._value("player_entity")
        given = {
            "player": known or music.guess(self._name, None),
            "autostart": self._value("player_autostart", True) if known else True,
            OPT_PLAYER_ROOM: bool(self.old_options().get(OPT_PLAYER_ROOM, True)),
        }
        return self.async_show_form(
            step_id="music", data_schema=vol.Schema(player_fields(given)),
            description_placeholders={"name": self._name, "server": music.server()},
        )

    # Photos

    async def async_step_photos(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whether the clock with the photos takes them from here."""
        if "photos" not in self._info or "media_source" not in self.hass.config.components:
            return await self.async_step_apply()
        if user_input is not None:
            self._photos = user_input["photos"]
            return await self.async_step_apply()
        # Photos somebody has chosen at the tablet are not replaced without being asked to.
        wanted = self._had_photos or (self._info["photos"] == "none" and not self._runs)
        schema = vol.Schema({vol.Required("photos", default=wanted): sel.BooleanSelector()})
        return self.async_show_form(step_id="photos", data_schema=schema)

    async def async_step_no_photos(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Leave the photos as they are."""
        self._photos = None
        return await self.async_step_apply()

    async def async_step_phone_certificate(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the certificate of the telephone system for somebody to compare."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                self._phone_cert_accepted = self._phone_cert
                return await self.async_step_apply()
            errors["confirm"] = "not_confirmed"
        schema = vol.Schema({vol.Required("confirm", default=False): sel.BooleanSelector()})
        return self.async_show_form(
            step_id="phone_certificate", data_schema=schema, errors=errors,
            description_placeholders={"fingerprint": self._phone_cert or ""},
        )

    async def send_phone(self, client: SetupClient) -> tuple[str, str] | None:
        """Bring the telephone to the tablet and wait until it is signed in. Returns what is wrong, and more about it."""
        if not self._phone:
            return None
        await client.change(self._phone)
        state: dict[str, Any] = {}
        for second in range(_SIGN_IN):
            state = (await client.status()).get("phone", {})
            if state.get("state") == "ready":
                return None
            if shown := state.get("certificate"):
                if shown != self._phone_cert_accepted:
                    self._phone_cert = shown
                    return "phone_certificate", ""
                # As with the broker: with another certificate the password has to be given again.
                secret = {"sip_password": self._phone["sip_password"]} if "sip_password" in self._phone else {}
                await client.change({"sip_cert": shown} | secret)
            elif state.get("state") == "failed" and second > 5:
                break
            await asyncio.sleep(1)
        return "phone_failed", str(state.get("reason") or "")
