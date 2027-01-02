# SPDX-License-Identifier: GPL-3.0-or-later
"""The assistant that sets a tablet up through its setup page and switches that off afterwards."""

from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, override

import probatio as vol
from homeassistant.components import mqtt
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import (
    SOURCE_MQTT,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
)
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.data_entry_flow import AbortFlow, UnknownFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component
from yarl import URL

from . import access, broker, keyfile, known, mosquitto, pages, places
from .album_steps import AlbumFlow
from .albums import TABLET
from .api import CertificateChanged, Refused, SessionOver, SetupClient, SetupError
from .archive import day_of
from .const import (
    CONF_AREA,
    CONF_BROKER,
    CONF_DEVICE_ID,
    CONF_HA_URL,
    CONF_KEY,
    CONF_PHOTOS,
    CONF_PLAIN,
    CONF_ROLE,
    CONF_TOPIC,
    CONF_USER,
    DOMAIN,
    HOUSE_ID,
    ROLE_DESK,
    ROLE_SETTINGS,
    ROLE_WALL,
    ROLES,
    SUB_ALARM,
    SUB_ALBUM,
    SUB_DOOR,
    SUB_GROUP,
    SUB_PHONE,
    SUB_PROFILE,
    SUB_TEMPLATE,
)
from .downloads import DOWNLOAD_URL
from .house import the_house
from .options import HouseOptions, TabletOptions
from .pairing import is_device_id, is_hex64, normalize_code
from .parts import AlarmFlow, DoorFlow, GroupFlow, PhoneFlow, TemplateFlow
from .profile_steps import ProfileFlow
from .signing import Seen, Signer
from .tablet import discovery_node, mqtt_device, now_ms
from .talk_steps import TalkSteps

_LOGGER = logging.getLogger(__name__)

# The page goes off after ten minutes without use.
_STAY = timedelta(minutes=3)
_WAIT = 40
_CONNECTED = ("connected", "connected_old")
# So many tablets are offered at once because they are at the broker. Whoever may write there could announce any number.
_OFFERS = 10
# At these steps an assistant has not reached a tablet yet.
_NOTHING_YET = ("found", "pair", "by_hand")

TEXT = sel.TextSelector()
SECRET = sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD))
PORT = sel.NumberSelector(sel.NumberSelectorConfig(min=1, max=65535, mode=sel.NumberSelectorMode.BOX))
CONFIRM = {vol.Required("confirm", default=False): sel.BooleanSelector()}


class Trouble(Exception):
    """Something does not work yet; the text is a key of the translations."""

    def __init__(self, key: str, detail: str = "") -> None:
        """Keep what is wrong."""
        super().__init__(key)
        self.key = key
        self.detail = detail


def host_of(typed: str) -> str:
    """Return the address from what somebody typed or copied, which may be the whole one of the page."""
    typed = typed.strip()
    if "//" in typed:
        try:
            return URL(typed).host or typed
        except ValueError:
            return typed
    return typed.strip("[]/")


class KioLauncherFlow(TalkSteps, domain=DOMAIN):
    """Sets up a tablet."""

    VERSION = 1

    def __init__(self) -> None:
        """Begin with nothing known."""
        super().__init__()
        self._client: SetupClient | None = None
        self._let_go: CALLBACK_TYPE | None = None
        self._host = ""
        self._info: dict[str, Any] = {}
        self._status: dict[str, Any] = {}
        # The entry this tablet has already.
        self._entry: ConfigEntry | None = None
        self._name = ""
        self._area: str | None = None
        self._role = ROLE_WALL
        # What it has already: it was set up before, so nothing changes that nobody has chosen here.
        self._present_role: str | None = None
        self._present_name = ""
        # Whether Home Assistant may change settings, if somebody was asked.
        self._remote: bool | None = None
        self._topic = "kiolauncher/"
        self._broker: dict[str, Any] = {}
        self._seen: str | None = None
        self._accepted: str | None = None
        self._offered: str | None = None
        # Certificates somebody has compared, or that need no comparing.
        self._trusted: set[str] = set()
        self._login: tuple[str, str] = ("", "")
        self._new_login: tuple[str, str, str] | None = None
        self._certificate: mosquitto.Certificate | None = None
        self._ha_url = ""
        self._dashboard = ""
        self._token = ""
        # Typed in, and not made here.
        self._pasted = False
        self._user_id: str | None = None
        # Whether that user is the login at the broker as well.
        self._app_login = False
        # Whether the broker is the Mosquitto app of this Home Assistant OS.
        self._at_app = False
        # Every user made here that still exists, and the one whose login or token the tablet has by now.
        self._made: set[str] = set()
        self._used: str | None = None
        self._sending: asyncio.Task[None] | None = None
        self._closed = False
        self._plain: set[str] = set()
        self._keep = False
        self._key: tuple[str, str] | None = None
        self._task: asyncio.Task[None] | None = None
        self._trouble: Trouble | None = None
        self._stored = False
        # The new tablet takes the place of the one in the entry, and has not been told yet.
        self._replaces = False

    @override
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return what can be changed later."""
        return HouseOptions() if config_entry.unique_id == HOUSE_ID else TabletOptions()

    @override
    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        """Return what can be added to the entry for all tablets."""
        if config_entry.unique_id != HOUSE_ID:
            return {}
        return {
            SUB_ALARM: AlarmFlow, SUB_ALBUM: AlbumFlow, SUB_DOOR: DoorFlow, SUB_GROUP: GroupFlow, SUB_PHONE: PhoneFlow,
            SUB_PROFILE: ProfileFlow, SUB_TEMPLATE: TemplateFlow,
        }

    @property
    def _had_photos(self) -> bool:
        return bool(self._entry and self._entry.data.get(CONF_PHOTOS))

    @override
    def old_options(self) -> dict[str, Any]:
        """Return what was chosen for this tablet before."""
        return dict(self._entry.options) if self._entry else {}

    # Getting in

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which way: with the setup page, or a tablet that is set up already."""
        return self.async_show_menu(step_id="user", menu_options=["pair", "by_hand"])

    async def async_step_import(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Create the entry for what is common to all tablets."""
        await self.async_set_unique_id(HOUSE_ID)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=data["title"], data={})

    @override
    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """A tablet whose setup page is on has announced itself."""
        device_id = discovery_info.properties.get("id")
        if not is_device_id(device_id):
            return self.async_abort(reason="not_a_tablet")
        self._host = discovery_info.host
        # The offer from the broker is the same tablet, but does not know the address.
        for flow in self._offers():
            if flow["context"].get("unique_id") == device_id and flow.get("step_id") == "found":
                self.hass.config_entries.flow.async_abort(flow["flow_id"])
        # One that is set up already may come again: somebody has switched its page on for that.
        await self.async_set_unique_id(device_id)
        self.context["title_placeholders"] = {"name": self._title_of(device_id)}
        return await self.async_step_pair()

    @override
    async def async_step_mqtt(self, discovery_info: MqttServiceInfo) -> ConfigFlowResult:
        """A tablet that was set up without the integration is at the broker."""
        topic = discovery_info.topic.removesuffix("/availability")
        device_id = topic.removeprefix("kiolauncher/")
        if discovery_info.payload != "online" or not is_device_id(device_id):
            return self.async_abort(reason="not_a_tablet")
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured()
        self._async_abort_entries_match({CONF_TOPIC: topic})
        if len(self._offers()) > _OFFERS:
            return self.async_abort(reason="too_many")
        self._topic = topic
        self.context["title_placeholders"] = {"name": self._title_of(device_id)}
        return await self.async_step_found()

    def _offers(self) -> list[ConfigFlowResult]:
        """Return the tablets that are offered because they are at the broker, this one included."""
        return self.hass.config_entries.flow.async_progress_by_handler(
            DOMAIN, include_uninitialized=True, match_context={"source": SOURCE_MQTT}
        )

    def _abort_if_taken(self, unique_id: str, topic: str) -> None:
        """Leave if somebody adds or has added this tablet elsewhere. Finishing here would end that, and take back its user."""
        others = self._async_in_progress(match_context={"unique_id": unique_id})
        if any(flow.get("step_id") not in _NOTHING_YET for flow in others):
            raise AbortFlow("already_in_progress")
        self._abort_if_unique_id_configured()
        self._async_abort_entries_match({CONF_TOPIC: topic})

    async def async_step_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which way for a tablet that works already."""
        return self.async_show_menu(
            step_id="found", menu_options=["pair", "by_hand"],
            description_placeholders={"name": known.as_text(self.context["title_placeholders"]["name"])},
        )

    def _is_reopened(self, step_id: str) -> bool:
        """Say whether an offer was closed at the form of one way and is opened again: both ways are open then."""
        # Home Assistant asks for the step an offer was left at. Coming from the menu, the step before is the menu.
        was_there = self.cur_step is not None and self.cur_step.get("step_id") == step_id
        return was_there and self.source == SOURCE_MQTT and self._client is None

    def _title_of(self, device_id: str) -> str:
        entry = next((entry for entry in the_house(self.hass).tablet_entries() if entry.unique_id == device_id), None)
        return entry.title if entry else self._known_name(f"kiolauncher/{device_id}", device_id) or device_id

    def _known_name(self, topic: str, device_id: str) -> str | None:
        """Return what the tablet is called in Home Assistant."""
        device = mqtt_device(self.hass, discovery_node(topic, device_id))
        return (device.name_by_user or device.name) if device else None

    @override
    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Go through the assistant again for a tablet."""
        self._entry = self._get_reconfigure_entry()
        if self._entry.unique_id == HOUSE_ID:
            return self.async_abort(reason="nothing_to_do")
        self._host = self._entry.data.get("host", "")
        return await self.async_step_pair()

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address and the code the tablet shows."""
        if user_input is None and self._is_reopened("pair"):
            return await self.async_step_found()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = host_of(user_input["host"])
            code = normalize_code(user_input["code"])
            if code is None:
                errors["code"] = "code_form"
            else:
                try:
                    return await self._pair(code)
                except SetupError as err:
                    errors["host" if err.key in ("cannot_connect", "not_a_tablet") else "base"] = err.key
        schema = vol.Schema({vol.Required("host", default=self._host or vol.UNDEFINED): TEXT, vol.Required("code"): TEXT})
        return self.async_show_form(step_id="pair", data_schema=schema, errors=errors)

    async def _pair(self, code: str) -> ConfigFlowResult:
        await the_house(self.hass).sweep()
        client = SetupClient(async_get_clientsession(self.hass), self._host)
        device_id = await client.pair(code)
        await self._leave()
        if self._closed:
            # Closed while the tablet was checking the code: nobody would switch its page off any more.
            try:
                await client.off()
            except SetupError as err:
                _LOGGER.debug("The setup page goes off by itself, it could not be told: %s", err.key)
            raise UnknownFlow
        self._client = client
        self._let_go = async_track_time_interval(self.hass, self._stay, _STAY)
        self._info = await client.tablet()
        self._status = await client.status()
        topic = str(self._info.get("topic"))
        if self.source == SOURCE_RECONFIGURE:
            if self._entry is None or self._entry.data[CONF_DEVICE_ID] not in (device_id, topic):
                return self.async_abort(reason="another_tablet")
        else:
            await self.async_set_unique_id(device_id, raise_on_progress=False)
            self._entry = self._entry_for(device_id, topic)
        if self._entry is None and self._absent():
            return await self.async_step_new()
        return await self._begin()

    def _entry_for(self, device_id: str, topic: str) -> ConfigEntry | None:
        entries = the_house(self.hass).tablet_entries()
        return next((entry for entry in entries if entry.unique_id == device_id or entry.data.get(CONF_TOPIC) == topic), None)

    async def async_step_new(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whether it is one more tablet."""
        return self.async_show_menu(step_id="new", menu_options=["another", "replace"])

    def _absent(self) -> dict[str, str]:
        """Return the tablets a new one could take the place of: two with the same name would push each other out."""
        house = the_house(self.hass)
        entries = {entry.entry_id: entry.title for entry in house.tablet_entries()}
        return {ident: name for ident, name in entries.items() if not ((tablet := house.by_entry(ident)) and tablet.online)}

    async def async_step_another(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Take it as one more tablet."""
        return await self._begin()

    async def async_step_replace(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whose place it takes."""
        house = the_house(self.hass)
        absent = self._absent()
        if user_input is not None and user_input["tablet"] in absent:
            self._entry = self.hass.config_entries.async_get_known_entry(user_input["tablet"])
            self._replaces = True
            return await self._begin()
        await house.archive.load()
        options = []
        for ident, name in absent.items():
            states = house.archive.of(self.hass.config_entries.async_get_known_entry(ident))
            options.append(sel.SelectOptionDict(value=ident, label=f"{name} ({day_of(states[0]) if states else '–'})"))
        tablets = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="replace", data_schema=vol.Schema({vol.Required("tablet"): tablets}))

    async def _begin(self) -> ConfigFlowResult:
        assert self._client is not None
        state = self._status.get("mqtt", {}).get("state")
        self._runs = not self._replaces and state not in (None, "off")
        self._there = await self._client.settings()
        self._present_role = self._entry.options.get(CONF_ROLE) if self._entry else None
        if self._present_role is None and self._runs and (mode := self._value("mode")) in (ROLE_WALL, ROLE_DESK):
            self._present_role = mode
        self._role = self._present_role or ROLE_WALL
        self._name = str(self._info.get("name") or "")
        if self._replaces and self._entry:
            self._name = self._entry.title
        elif device := mqtt_device(self.hass, discovery_node(str(self._info["topic"]), self._info["device_id"])):
            # Given in Home Assistant, the tablet does not know it.
            self._name = device.name_by_user or self._name
            self._area = device.area_id
        self._present_name = self._name
        if state in _CONNECTED and not self._replaces and await self._may_keep():
            return await self.async_step_connected()
        return await self.async_step_place()

    async def _may_keep(self) -> bool:
        """Return whether what it is connected with will last."""
        if self._entry is None and await the_house(self.hass).unfinished.any():
            # Perhaps the user of another assistant, who goes with that one.
            return False
        assert self._client is not None
        try:
            # It stays connected with a user that is gone, up to the next time. Asked once: Home Assistant may ban who repeats it.
            return await self._client.home_assistant() != "bad_token"
        except SetupError:
            return True

    async def async_step_connected(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer to leave the connections of the tablet alone, for they work."""
        return self.async_show_menu(
            step_id="connected", menu_options=["keep", "place"], description_placeholders={"name": self._name}
        )

    async def async_step_keep(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Leave the connections of the tablet as they are."""
        assert self._client is not None
        self._keep = True
        # They were not chosen here, but an exception stays one and is to be seen.
        there = await self._client.settings()
        if (there.get("mqtt_tls") or {}).get("value") is False:
            self._plain.add("mqtt")
        if str((there.get("ha_url") or {}).get("value") or "").casefold().startswith("http:"):
            self._plain.add("home_assistant")
        return await self.async_step_place()

    async def async_step_by_hand(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Take topic and key of a tablet that is set up already."""
        if user_input is None and self._is_reopened("by_hand"):
            return await self.async_step_found()
        errors: dict[str, str] = {}
        if user_input is not None:
            topic, key = user_input[CONF_TOPIC].strip().strip("/"), user_input[CONF_KEY].strip().lower()
            self._topic = topic
            own = topic.removeprefix("kiolauncher/")
            if not keyfile.is_base(topic) or own == HOUSE_ID:
                errors[CONF_TOPIC] = "topic_form"
            elif not is_hex64(key):
                errors[CONF_KEY] = "key_form"
            else:
                unique_id = own if is_device_id(own) else topic
                # It may be offered at the same time, and that is no reason to refuse it here.
                await self.async_set_unique_id(unique_id, raise_on_progress=False)
                self._abort_if_taken(unique_id, topic)
                # A wrong key would take the place of the right one in the file the entities sign with.
                signed, is_plain = await known.listen(self.hass, topic)
                does_fit = known.fits(key, signed)
                if not does_fit and await known.answers(self.hass, topic, key):
                    does_fit = True
                # After the waiting: meanwhile somebody may have gone on in another window.
                self._abort_if_taken(unique_id, topic)
                match does_fit:
                    case None:
                        errors[CONF_TOPIC] = "nothing_heard"
                    case False:
                        errors[CONF_KEY] = "key_wrong"
                    case True:
                        # Nobody has looked at these connections here, but an exception is to be seen.
                        plain = ["home_assistant"] * is_plain + ["mqtt"] * (not user_input["encrypted"])
                        data: dict[str, Any] = {CONF_DEVICE_ID: unique_id, CONF_TOPIC: topic, CONF_KEY: key}
                        data[CONF_PLAIN] = plain
                        await self._take_up(data, goes_on=True)
                        title = self._known_name(topic, unique_id) or own
                        return self.async_create_entry(title=title, data=data, options={}, description="by_hand")
        schema = vol.Schema(
            {
                vol.Required(CONF_TOPIC, default=self._topic): TEXT,
                vol.Required(CONF_KEY): SECRET,
                vol.Required("encrypted", default=bool(user_input and user_input["encrypted"])): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="by_hand", data_schema=schema, errors=errors)

    # What it is and where

    async def async_step_place(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for name, room and role."""
        if user_input is not None:
            self._name = user_input["name"].strip()
            self._area = user_input.get("area")
            self._role = user_input["role"]
            if self._runs and self._value("remote_config") is False:
                return await self.async_step_remote()
            return await self._after_place()
        area = self._area
        if area is None and self._entry and (tablet := the_house(self.hass).by_entry(self._entry.entry_id)):
            area = tablet.area_id
        roles = sel.SelectSelector(sel.SelectSelectorConfig(options=ROLES, translation_key="role"))
        schema = vol.Schema(
            {
                vol.Required("name", default=self._name): TEXT,
                vol.Optional("area", description={"suggested_value": area}): sel.AreaSelector(),
                vol.Required("role", default=self._role): roles,
            }
        )
        return self.async_show_form(step_id="place", data_schema=schema)

    async def _after_place(self) -> ConfigFlowResult:
        return await (self.async_step_intercom() if self._keep else self.async_step_broker())

    async def async_step_remote(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask before switching on what somebody has left off at the tablet."""
        return self.async_show_menu(
            step_id="remote", menu_options=["allow_remote", "no_remote"], description_placeholders={"name": self._name}
        )

    async def async_step_allow_remote(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let Home Assistant change settings."""
        self._remote = True
        return await self._after_place()

    async def async_step_no_remote(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Leave it off."""
        self._remote = False
        return await self._after_place()

    # The broker

    async def async_step_broker(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the broker and look whether it encrypts."""
        if user_input is not None:
            self._broker = {"host": host_of(user_input["host"]), "port": int(user_input["port"]), "tls": True}
            self._plain.discard("mqtt")
            return await self.async_step_look()
        known = self._broker or {"host": places.suggest_broker(self.hass, DOMAIN), "port": broker.TLS_PORT}
        host, port = known["host"], known["port"]
        schema = vol.Schema({vol.Required("host", default=host): TEXT, vol.Required("port", default=port): PORT})
        return self.async_show_form(step_id="broker", data_schema=schema)

    async def async_step_look(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Look at the broker, again if somebody has changed something there."""
        self._at_app = await places.is_mosquitto_app(self.hass, self._broker["host"])
        seen = await broker.look(self._broker["host"], self._broker["port"], tls=True)
        self._seen = seen.fingerprint
        if seen.answer is broker.Answer.UNREACHABLE:
            return await self.async_step_unreachable()
        if seen.fingerprint is None:
            return await self.async_step_no_tls()
        if not await self._is_trusted(seen.fingerprint):
            return await self.async_step_broker_certificate()
        return await self.async_step_login()

    async def _is_trusted(self, fingerprint: str) -> bool:
        """Return whether nobody has to compare it: made here, accepted for another tablet, or confirmed by an authority."""
        host, port = self._broker["host"], self._broker["port"]
        if fingerprint in self._trusted or (self._certificate and mosquitto.fingerprint(self._certificate) == fingerprint):
            return True
        known = [entry.data.get(CONF_BROKER) or {} for entry in the_house(self.hass).tablet_entries()]
        if any((at.get("host"), at.get("port"), at.get("certificate")) == (host, port, fingerprint) for at in known):
            return True
        return await broker.is_verified(host, port, fingerprint)

    async def async_step_broker_certificate(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show whom the login would go to. Whoever answers in place of the broker would get it otherwise."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                assert self._seen is not None
                self._trusted.add(self._seen)
                return await self.async_step_login()
            errors["confirm"] = "not_confirmed"
        return self.async_show_form(
            step_id="broker_certificate", data_schema=vol.Schema(CONFIRM), errors=errors,
            description_placeholders={"fingerprint": self._seen or "", "host": self._broker["host"]},
        )

    async def async_step_unreachable(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say that nobody answers; the tablet may still get there."""
        return self._broker_menu("unreachable", ["broker", "look", "secure", "login"])

    async def async_step_no_tls(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say that the broker does not encrypt."""
        return self._broker_menu("no_tls", ["secure", "broker", "look", "plain_broker"])

    def _broker_menu(self, step: str, options: list[str]) -> ConfigFlowResult:
        where = {"host": self._broker["host"], "port": str(self._broker["port"])}
        return self.async_show_menu(step_id=step, menu_options=options, description_placeholders=where)

    async def async_step_secure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show what the broker needs in order to encrypt."""
        if user_input is not None:
            self._broker["port"] = broker.TLS_PORT
            return await self.async_step_look()
        if self._certificate is None:
            now = datetime.now(UTC)
            self._certificate = await self.hass.async_add_executor_job(
                mosquitto.make_certificate, self._broker["host"], now
            )
            the_house(self.hass).downloads[self.flow_id] = self._certificate
        links = {
            name: async_sign_path(self.hass, DOWNLOAD_URL.format(flow_id=self.flow_id, name=f"server.{name}"), timedelta(hours=1))
            for name in ("crt", "key")
        }
        return self.async_show_form(
            step_id="secure_app" if self._at_app else "secure",
            data_schema=vol.Schema({}),
            description_placeholders={
                "certificate": links["crt"],
                "key": links["key"],
                "configuration": mosquitto.CONFIGURATION,
                "compose": mosquitto.COMPOSE,
                "options": mosquitto.APP_OPTIONS,
            },
        )

    async def async_step_secure_app(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Do the same for the Mosquitto app of Home Assistant OS."""
        return await self.async_step_secure(user_input)

    async def async_step_plain_broker(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Make somebody confirm that the broker is to be used without encryption."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                port = self._broker["port"]
                self._broker |= {"tls": False, "port": broker.PLAIN_PORT if port == broker.TLS_PORT else port}
                self._plain.add("mqtt")
                self._seen = None
                return await self.async_step_login()
            errors["confirm"] = "not_confirmed"
        return self.async_show_form(step_id="plain_broker", data_schema=vol.Schema(CONFIRM), errors=errors)

    async def async_step_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a login at the broker, or offer one for this tablet alone."""
        step = "login_app" if self._at_app else "login"
        return self.async_show_menu(step_id=step, menu_options=["new_login", "known_login"])

    async def async_step_login_app(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Do the same for the Mosquitto app, which does not limit a login to its topics."""
        return await self.async_step_login()

    async def _user_as_login(self, device_id: str) -> bool:
        """Make a user as the login, for the Mosquitto app lets in every user of Home Assistant. False if it does not."""
        if not self._at_app or self._seen is None:
            # This password opens Home Assistant, too: not for another broker, one nobody has seen, or an open line.
            return False
        if self._app_login:
            return await self._try_login(*self._login) is None
        user, password = f"kiolauncher-{device_id}-{secrets.token_hex(2)}", mosquitto.new_password()
        made = await access.create_login(self.hass, f"KioLauncher {self._name}", user, password)
        if made is None:
            return False
        # One made at an attempt before has no login at the broker.
        await self._drop_user()
        await self._keep_user(made)
        if self._closed or await self._try_login(user, password) is not None or self._closed:
            await self._drop_user()
            return False
        self._app_login = True
        return True

    async def _keep_user(self, user_id: str) -> None:
        """Note the user as ours, so that it goes when nobody finishes."""
        self._user_id = user_id
        self._made.add(user_id)
        await the_house(self.hass).unfinished.add(user_id)

    async def _drop_user(self) -> None:
        """Forget the user of an attempt before. One the tablet was sent stays until it was sent another."""
        if (user_id := self._user_id) is None:
            return
        self._user_id, self._app_login = None, False
        if not self._pasted:
            self._token = ""
        if user_id != self._used:
            await self._remove_user(user_id)

    async def _remove_user(self, user_id: str) -> None:
        self._made.discard(user_id)
        await access.remove(self.hass, user_id)
        await the_house(self.hass).unfinished.done(user_id)

    async def async_step_new_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the lines that give this tablet a login of its own."""
        # One that replaces another will have the id and the topics of that one.
        given = self._entry.data if self._replaces and self._entry else self._info
        topic, device_id = str(given[CONF_TOPIC]), str(given[CONF_DEVICE_ID])
        if user_input is None and await self._user_as_login(device_id):
            return await self.async_step_home_assistant()
        if self._new_login is None:
            user, password = f"kiolauncher-{device_id}", mosquitto.new_password()
            self._new_login = (user, password, mosquitto.password_line(user, password))
        user, password, line = self._new_login
        errors: dict[str, str] = {}
        if user_input is not None:
            if (error := await self._try_login(user, password)) is None:
                if self._app_login:
                    await self._drop_user()
                return await self.async_step_home_assistant()
            errors["base"] = error
        return self.async_show_form(
            step_id="new_login_app" if self._at_app else "new_login",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "line": line,
                "access": mosquitto.access_lines(user, topic, discovery_node(topic, device_id)),
                "login": f"- username: {user}\n  password: {password}",
            },
        )

    async def async_step_new_login_app(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Do the same for the Mosquitto app of Home Assistant OS."""
        return await self.async_step_new_login(user_input)

    async def async_step_known_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a login that exists."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user, password = user_input["username"].strip(), user_input["password"]
            if (error := await self._try_login(user, password)) is None:
                if self._app_login:
                    await self._drop_user()
                return await self.async_step_home_assistant()
            errors["base"] = error
        schema = vol.Schema({vol.Required("username", default=self._login[0]): TEXT, vol.Required("password"): SECRET})
        return self.async_show_form(step_id="known_login", data_schema=schema, errors=errors)

    async def _try_login(self, user: str, password: str) -> str | None:
        """Keep the login, unless the broker surely refuses it."""
        self._login = (user, password)
        tls = self._broker["tls"]
        if tls and self._seen is None:
            # Not seen from here, so nobody could say whom the password would go to. The tablet will find out.
            return None
        seen = await broker.look(
            self._broker["host"], self._broker["port"], tls=tls, user=user, password=password, expected=self._seen
        )
        return {
            broker.Answer.REFUSED: "login_refused",
            broker.Answer.CHANGED: "certificate_changed",
            broker.Answer.NO_BROKER: "no_broker",
        }.get(seen.answer)

    # Home Assistant

    async def async_step_home_assistant(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address of Home Assistant and the account for it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input["url"].strip().rstrip("/")
            self._token = user_input.get("token", "").strip()
            self._dashboard = user_input["dashboard"]
            try:
                parsed = URL(url)
            except ValueError:
                parsed = URL()
            if parsed.scheme not in ("http", "https") or not parsed.host or parsed.path not in ("", "/") or parsed.user:
                errors["url"] = "url_form"
            elif not user_input["create"] and not self._token:
                errors["token"] = "token_missing"
            else:
                self._ha_url = url
                self._pasted = not user_input["create"]
                if user_input["create"]:
                    self._token = ""
                self._plain.discard("home_assistant")
                return await (self.async_step_plain_home() if parsed.scheme == "http" else self.async_step_intercom())
        dashboards = [sel.SelectOptionDict(value=path, label=title) for path, title in await pages.dashboards(self.hass)]
        url = self._ha_url or places.suggest_home_assistant(self.hass, DOMAIN)
        schema = vol.Schema(
            {
                vol.Required("url", default=url): TEXT,
                vol.Required("dashboard", default=self._dashboard): sel.SelectSelector(
                    sel.SelectSelectorConfig(options=dashboards, custom_value=True, mode=sel.SelectSelectorMode.DROPDOWN)
                ),
                vol.Required("create", default=not self._token): sel.BooleanSelector(),
                vol.Optional("token"): SECRET,
            }
        )
        return self.async_show_form(
            step_id="home_assistant",
            data_schema=schema,
            errors=errors,
            description_placeholders={"example": "https://home.example.org"},
        )

    async def async_step_plain_home(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Make somebody confirm that the token is to be sent without encryption."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                self._plain.add("home_assistant")
                return await self.async_step_intercom()
            errors["confirm"] = "not_confirmed"
        return self.async_show_form(
            step_id="plain_home", data_schema=vol.Schema(CONFIRM), errors=errors, description_placeholders={"url": self._ha_url}
        )

    # Doing it

    @override
    async def async_step_apply(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Send everything to the tablet and wait until it works."""
        if self._task is None:
            self._trouble = None
            self._task = self.hass.async_create_task(self._apply(), eager_start=False)
        if not self._task.done():
            return self.async_show_progress(step_id="apply", progress_action="apply", progress_task=self._task)
        try:
            await self._task
        except Trouble as err:
            self._trouble = err
        except SetupError as err:
            self._trouble = Trouble(err.key, ", ".join(err.fields) if isinstance(err, Refused) else "")
        except Exception:
            # Without this the frontend would begin again and again.
            _LOGGER.exception("The tablet could not be set up")
            self._trouble = Trouble("unknown")
        finally:
            self._task = None
        if self._trouble is None:
            return self.async_show_progress_done(next_step_id="finish")
        if self._trouble.key in ("certificate", "phone_certificate"):
            return self.async_show_progress_done(next_step_id=self._trouble.key)
        return self.async_show_progress_done(next_step_id="trouble")

    async def _apply(self) -> None:
        client = self._client
        assert client is not None
        if self._replaces:
            await self._take_over(client)
        if not self._keep:
            # The entities of the tablet appear as soon as it is at the broker, and look into this file.
            await the_house(self.hass).update_key_file(empty=True)
            await self._send_connections(client)
            await self._wait_for_broker(client)
            state = await client.home_assistant()
            if state != "ok":
                raise Trouble(f"home_{state}")
        wanted = dict(ROLE_SETTINGS[self._role]) if self._role != self._present_role else {}
        if self._remote is not False:
            # Without it neither pages nor profiles work. Somebody was asked if it was off at a tablet in use.
            wanted["remote_config"] = True
        there = await client.settings()
        wanted = {name: value for name, value in wanted.items() if name in there}
        await client.change(wanted | self._talk | self._named())
        self._key = await client.signature()
        await self._check_signature(client)
        if problem := await self.send_phone(client):
            raise Trouble(*problem)
        await self._send_photos(client)
        await client.off()

    def _named(self) -> dict[str, str]:
        """Return the name for the tablet, unless it is only what was there or what Home Assistant calls it."""
        return {} if self._runs and self._name == self._present_name else {"device_name": self._name}

    async def _take_over(self, client: SetupClient) -> None:
        """Make the tablet the one it replaces. Key, token and login are new, so those of the old one stop working."""
        assert self._entry is not None
        wanted = self._entry.data[CONF_DEVICE_ID]
        if self._info["device_id"] != wanted:
            await client.restore(the_house(self.hass).archive.for_successor(self._entry, self._ha_url), replaces=True)
            self._info = await client.tablet()
            if self._info["device_id"] != wanted:
                raise Trouble("trouble", "device_id")

    async def _send_photos(self, client: SetupClient) -> None:
        """Tell the tablet where its album is, or that it has none here any more."""
        if self._photos is None or (not self._photos and not self._had_photos):
            return
        # The tablet opens the album at once. Before the first tablet is stored nobody would answer.
        await async_setup_component(self.hass, DOMAIN, {})
        for attempt in range(3):
            try:
                await client.photos(f"{TABLET}{self._info['device_id']}" if self._photos else "")
            except Refused as err:
                if attempt == 2:
                    raise Trouble("photos_failed", err.error) from err
                await asyncio.sleep(1)
            else:
                return

    async def _send_connections(self, client: SetupClient) -> None:
        """Send them, and to the end though somebody closes the assistant: what the tablet has must be known for sure."""
        self._sending = self.hass.async_create_task(self._send(client))
        await asyncio.shield(self._sending)

    async def _send(self, client: SetupClient) -> None:
        if self._pasted and not self._app_login:
            await self._drop_user()
        if not self._token:
            # The one of an attempt before was perhaps sent to a wrong address.
            token = await access.add_token(self.hass, self._user_id) if self._app_login and self._user_id else None
            if token is None:
                await self._drop_user()
                made, token = await access.create(self.hass, f"KioLauncher {self._name}")
                await self._keep_user(made)
            self._token = token
        if self._closed:
            return
        user, password = self._login
        await client.change(
            {
                "mqtt_host": self._broker["host"],
                "mqtt_port": self._broker["port"],
                "mqtt_tls": self._broker["tls"],
                "mqtt_user": user,
                "mqtt_password": password,
                **self._named(),
                "ha_url": self._ha_url,
                "ha_token": self._token,
                # The telephone has a choice of its own, and this would open the way for everything else.
                "allow_plain": bool(self._plain - {"phone"}),
                "dashboard_url": f"{self._ha_url}/{self._dashboard}",
            }
        )
        await self._was_sent()

    async def _was_sent(self) -> None:
        """Note at once what the tablet goes on with, finished or not, and only then remove what it had before."""
        before, self._used = {self._used}, self._user_id
        if self._entry:
            # One that replaces another has taken its id by now.
            data = dict(self._entry.data)
            before.add(data.pop(CONF_USER, None))
            if self._used:
                data[CONF_USER] = self._used
            data[CONF_PLAIN] = sorted(self._plain | ({"phone"} & set(data.get(CONF_PLAIN, ()))))
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            if self._used:
                await the_house(self.hass).unfinished.done(self._used)
        if self._used:
            await access.keep_token(self.hass, self._used, self._token)
        for user_id in before - {None, self._used}:
            await self._remove_user(user_id)

    async def _wait_for_broker(self, client: SetupClient) -> None:
        state: dict[str, Any] = {}
        for _ in range(_WAIT):
            state = (await client.status()).get("mqtt", {})
            if state.get("state") in ("connected", "connected_old"):
                return
            if shown := state.get("certificate"):
                if shown not in (self._seen, self._accepted):
                    self._offered = shown
                    # Seen another one from here: that is no question to be clicked away.
                    raise Trouble("other_certificate" if self._seen else "certificate")
                # With another certificate the tablet forgets the password, for it was meant for another server.
                await client.change({"mqtt_cert": shown, "mqtt_password": self._login[1]})
            elif state.get("state") == "failed" and _ > 8:
                break
            await asyncio.sleep(1)
        raise Trouble("broker_unreachable", str(state.get("reason") or ""))

    async def _check_signature(self, client: SetupClient) -> None:
        """Have the tablet try the key, over the broker and as every command later."""
        assert self._key is not None
        topic, key = self._key
        command = f"{topic}/set/check_signature"
        seen = Seen(key)
        answered = asyncio.Event()

        @callback
        def hear(message: mqtt.ReceiveMessage) -> None:
            fields = None if message.retain else seen.genuine(message.topic, str(message.payload))
            if fields and fields.get("state") == "OK":
                answered.set()

        # The broker may just have been started again, as this assistant asks for, and we take a while to come back.
        for _ in range(_WAIT):
            if mqtt.is_connected(self.hass):
                break
            await asyncio.sleep(1)
        else:
            raise Trouble("own_mqtt")
        stop = None
        try:
            stop = await mqtt.async_subscribe(self.hass, f"{topic}/state/signature", hear, 1)
            for attempt in range(15):
                if attempt % 5 == 0:
                    await mqtt.async_publish(self.hass, command, Signer(key).envelope(command, "PRESS", now_ms()), 1, False)
                await asyncio.sleep(1)
                if answered.is_set():
                    return
                if (await client.status()).get("signature", {}).get("last") == "clock_off" and attempt > 1:
                    raise Trouble("clock_off")
        except HomeAssistantError as err:
            raise Trouble("own_mqtt") from err
        finally:
            if stop:
                stop()
        # The tablet is at its broker, but nothing we say arrives there.
        raise Trouble("other_broker")

    async def async_step_certificate(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show a certificate only the tablet has seen, for somebody to compare."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                self._accepted = self._offered
                return await self.async_step_apply()
            errors["confirm"] = "not_confirmed"
        return self.async_show_form(
            step_id="certificate",
            data_schema=vol.Schema(CONFIRM),
            errors=errors,
            description_placeholders={"fingerprint": self._offered or ""},
        )

    async def async_step_trouble(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say what does not work, with the ways to go on."""
        assert self._trouble is not None
        key = self._trouble.key
        if key in (SessionOver.key, CertificateChanged.key):
            return self.async_abort(reason=key)
        options = ["apply"] if self._keep else ["apply", "broker", "home_assistant"]
        if key == "phone_failed":
            options = ["apply", "phone_account", "no_phone"]
        elif key == "photos_failed":
            options = ["apply", "no_photos"]
        return self.async_show_menu(
            step_id=f"trouble_{key}" if key in TROUBLES else "trouble",
            menu_options=options,
            description_placeholders={
                "host": str(self._broker.get("host", "")),
                "port": str(self._broker.get("port", "")),
                "url": self._ha_url,
                "detail": self._trouble.detail or key,
            },
        )

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store the tablet."""
        assert self._key is not None and self._client is not None
        topic, key = self._key
        if self._entry is None:
            # Added by hand in the meantime: two entries would both speak for it.
            self._entry = self._entry_for(self._info["device_id"], topic)
        old = self._entry
        data = dict(old.data) if old else {}
        data |= {CONF_DEVICE_ID: self._info["device_id"], CONF_TOPIC: topic, CONF_KEY: key, "host": self._client.host}
        if self._area:
            data[CONF_AREA] = self._area
        if self._photos is not None:
            data[CONF_PHOTOS] = self._photos
        if not self._keep:
            data |= {
                CONF_BROKER: self._broker_for_others(),
                CONF_HA_URL: self._ha_url if "home_assistant" not in self._plain else None,
            }
            data.pop(CONF_USER, None)
            if self._used:
                data[CONF_USER] = self._used
        data[CONF_PLAIN] = sorted(self._plain)
        options = self.old_options() | {CONF_ROLE: self._role} | self.sound_options()
        await self._take_up(data, goes_on=self._keep)
        if self._closed:
            # Then Home Assistant drops what comes from here, and the users have been seen to.
            raise UnknownFlow
        device = mqtt_device(self.hass, discovery_node(topic, self._info["device_id"]))
        if device and device.name_by_user and self._name != self._present_name:
            # That name would hide the new one.
            dr.async_get(self.hass).async_update_device(device.id, name_by_user=self._name)
        if old:
            result = self.async_update_reload_and_abort(
                old, unique_id=self._info["device_id"], title=self._name, data=data, options=options, reason="set_up_again"
            )
            self._stored = True
            return result
        # The user stays noted until the entry is loaded with it.
        self._stored = True
        return self.async_create_entry(title=self._name, data=data, options=options)

    async def _take_up(self, data: dict[str, Any], *, goes_on: bool) -> None:
        """Take up again what this tablet has left when it was removed: its user is still in use, or nobody's."""
        for user_id in await the_house(self.hass).leftovers.settle(device_id=data[CONF_DEVICE_ID], topic=data[CONF_TOPIC]):
            if goes_on and CONF_USER not in data:
                data[CONF_USER] = user_id
            elif user_id != data.get(CONF_USER):
                await access.remove(self.hass, user_id)

    def _broker_for_others(self) -> dict[str, Any] | None:
        """Return what the next tablet can take over. An exception is not among it."""
        if not self._broker["tls"]:
            return None
        return {"host": self._broker["host"], "port": self._broker["port"], "certificate": self._seen or self._accepted}

    # Leaving

    @override
    def async_remove(self) -> None:
        """Switch the setup page off, however the assistant ends, and take back what nobody needs."""
        if self._task and not self._task.done():
            self._task.cancel()
        the_house(self.hass).downloads.pop(self.flow_id, None)
        self._closed = True
        self.hass.async_create_task(self._end())

    async def _end(self) -> None:
        if self._sending:
            await asyncio.wait([self._sending])
            if not self._sending.cancelled() and (err := self._sending.exception()):
                _LOGGER.debug("The connections were not sent: %s", type(err).__name__)
        await self._leave()
        house = the_house(self.hass)
        needed = await house.users()
        if self._stored:
            needed.add(self._used)
        for user_id in self._made - needed:
            await self._remove_user(user_id)

    async def _stay(self, _: datetime) -> None:
        """Keep the setup page on while somebody works at the broker. The tablet ends it all the same.

        Half an hour after pairing it lets nobody in any more, and ten minutes later the page is off.
        """
        if self._client and self._client.paired:
            try:
                await self._client.status()
            except SetupError as err:
                _LOGGER.debug("The setup page did not answer: %s", err.key)

    async def _leave(self) -> None:
        if self._let_go:
            self._let_go()
            self._let_go = None
        if self._client and self._client.paired:
            try:
                await self._client.off()
            except SetupError as err:
                _LOGGER.debug("The setup page goes off by itself, it could not be told: %s", err.key)


TROUBLES = frozenset(
    {
        "broker_unreachable",
        "clock_off",
        "home_bad_certificate",
        "home_bad_token",
        "home_plain",
        "home_unreachable",
        "other_broker",
        "other_certificate",
        "own_mqtt",
        "phone_failed",
        "photos_failed",
        "cannot_connect",
    }
)


def _trouble_steps() -> None:
    # Each has a text of its own, so each is a step of its own; what they do is the same.
    for key in TROUBLES:
        setattr(KioLauncherFlow, f"async_step_trouble_{key}", KioLauncherFlow.async_step_trouble)


_trouble_steps()
