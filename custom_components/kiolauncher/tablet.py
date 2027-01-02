# SPDX-License-Identifier: GPL-3.0-or-later
"""One tablet: what it reports, and how it is told something."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from .const import CONF_DEVICE_ID, CONF_KEY, CONF_TOPIC
from .signing import Seen, Signer

if TYPE_CHECKING:
    from .voice import Voice

_LOGGER = logging.getLogger(__name__)

type TabletEntry = ConfigEntry[Tablet]
type Heard = Callable[[Tablet, dict[str, Any]], None]

# Events the tablet signs: the topic below its own, and what they are called here.
_EVENTS = {
    "notify/response": "answer",
    "announce/result": "announced",
    "alarm/event": "alarm",
    "timer/event": "timer",
    "intercom/event": "intercom",
    "intercom/signal": "signal",
    "numbers/result": "numbers",
}
# What the launcher puts before the id of a tablet to name its device in Home Assistant.
IDENTITY = "kiolauncher_"
# A button that opens a door counts for this long only.
ANSWER_MS = 15_000
# A tablet in use signs its lists anew every five minutes; twice that, and a little for the way.
LATELY_MS = 11 * 60_000

# How long the launcher has to say what became of changed settings, and what it says if only it may change them.
_ANSWER = 3.0
_ONLY_THERE = "remote configuration is switched off"


def now_ms() -> int:
    """Return the time of day in milliseconds, as signatures carry it."""
    return time.time_ns() // 1_000_000


def discovery_node(topic: str, device_id: str) -> str:
    """Return the level that stands for this tablet in the discovery topics. It follows a topic prefix of its own."""
    return f"{IDENTITY}{device_id}" if topic == f"kiolauncher/{device_id}" else topic


def _times(found: Any) -> dict[str, int]:
    return {str(name): at for name, at in found.items() if isinstance(at, int)} if isinstance(found, dict) else {}


@callback
def mqtt_device(hass: HomeAssistant, device_id: str) -> dr.DeviceEntry | None:
    """Return the device the MQTT integration has made for a tablet.

    The launcher names it by the id of the tablet, whatever its topics are: so it stays the same one when they are renamed.
    """
    registry = dr.async_get(hass)
    for entry in hass.config_entries.async_entries(mqtt.DOMAIN):
        if device := registry.async_get_device_by_identifier((mqtt.DOMAIN, f"{IDENTITY}{device_id}"), entry.entry_id):
            return device
    return None


@dataclass(eq=False)
class Tablet:
    """What is known of a tablet while its entry is loaded."""

    hass: HomeAssistant
    entry: TabletEntry
    online: bool = False
    # Not signed: good for showing, not for deciding anything that matters.
    states: dict[str, str] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    # Signed by the tablet. None until it has reported.
    signed: dict[str, str] = field(default_factory=dict)
    alarms: list[dict[str, Any]] | None = None
    timers: list[dict[str, Any]] | None = None
    # When alarms were last changed by somebody, and which were deleted when.
    changed_alarms: dict[str, int] = field(default_factory=dict)
    deleted_alarms: dict[str, int] = field(default_factory=dict)
    # Whether the tablet and we have the same key: None until it answered.
    key_fits: bool | None = None
    refusal: str | None = None
    # How far its clock is ahead of ours, in milliseconds.
    clock_gap: int | None = None
    # Events that have counted, kept over a start: somebody at the broker could repeat one until we are back.
    used: dict[str, int] = field(default_factory=dict)
    on_used: CALLBACK_TYPE | None = None

    def __post_init__(self) -> None:
        """Take what the entry holds."""
        self.id: str = self.entry.data[CONF_DEVICE_ID]
        self.topic: str = self.entry.data[CONF_TOPIC]
        self._signer = Signer(self.entry.data[CONF_KEY])
        self._seen = Seen(self.entry.data[CONF_KEY], self.used)
        self._ears: dict[str, list[Heard]] = {}
        self._changed: list[CALLBACK_TYPE] = []
        self._signed_at: dict[str, int] = {}
        # The broker had a signed list that is too old to go by, but not older than a tablet in use lets it become.
        self._signed_lately = False
        self.voice: Voice | None = None

    @property
    def options(self) -> dict[str, Any]:
        """What was chosen for this tablet."""
        return dict(self.entry.options)

    @property
    def device(self) -> dr.DeviceEntry | None:
        """The device of the MQTT integration, which ours share."""
        return mqtt_device(self.hass, self.id)

    @property
    def name(self) -> str:
        """What people call it."""
        if device := self.device:
            return device.name_by_user or device.name or self.entry.title
        return self.entry.title

    @property
    def area_id(self) -> str | None:
        """The room it is in."""
        return device.area_id if (device := self.device) else None

    @property
    def area_name(self) -> str | None:
        """The name of the room it is in."""
        area = ar.async_get(self.hass).async_get_area(self.area_id) if self.area_id else None
        return area.name if area else None

    @property
    def signs(self) -> bool:
        """Whether it reports signed lists, which it does while it asks for signatures itself."""
        return self.alarms is not None or self._signed_lately

    async def start(self) -> None:
        """Listen to the tablet and ask it to report."""
        for what, take in {
            "availability": self._on_availability,
            "config": self._on_config,
            "command/error": self._on_refusal,
            "config/error": self._on_answer,
            "state/+": self._on_state,
            "signed/+": self._on_signed,
        }.items():
            self.entry.async_on_unload(await mqtt.async_subscribe(self.hass, f"{self.topic}/{what}", take, 1))
        for what in _EVENTS:
            self.entry.async_on_unload(await mqtt.async_subscribe(self.hass, f"{self.topic}/{what}", self._on_event, 1))
        # A tablet with the right key answers and signs its lists anew.
        await self.check()

    async def change(self, settings: dict[str, Any]) -> bool:
        """Change settings. Returns False if the tablet says that only somebody in front of it may do that.

        It always answers. If nothing comes the connection is slow, and nothing better is known than that it was sent.
        """
        if all(name in self.config and self.config[name] == value for name, value in settings.items()):
            return True
        answers: asyncio.Queue[str] = asyncio.Queue()
        stop = self.listen("config_answer", lambda tablet, fields: answers.put_nowait(fields["text"]))
        try:
            await self.send("config/set", settings)
            async with asyncio.timeout(_ANSWER):
                return _ONLY_THERE not in await answers.get()
        except TimeoutError:
            return True
        finally:
            stop()

    async def check(self) -> None:
        """Have the tablet try our key, as the button "Check signature" does."""
        await self.send("set/check_signature", "PRESS")

    async def send(self, what: str, payload: str | dict[str, Any] | list[Any]) -> None:
        """Send a command, signed. It is for this moment only and not kept by the broker."""
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        topic = f"{self.topic}/{what}"
        await mqtt.async_publish(self.hass, topic, self._signer.envelope(topic, text, now_ms()), qos=1, retain=False)

    @callback
    def tell(self, what: str, payload: str | dict[str, Any] | list[Any]) -> None:
        """Send something nobody waits for. Without a connection to the broker it is lost."""

        async def send() -> None:
            try:
                await self.send(what, payload)
            except HomeAssistantError as err:
                _LOGGER.debug("%s was not told %s: %s", self.id, what, err)

        self.hass.async_create_task(send())

    @callback
    def listen(self, event: str, ear: Heard) -> CALLBACK_TYPE:
        """Hear of something the tablet signed: one of the names in `_EVENTS`, `alarms` or `timers`."""
        ears = self._ears.setdefault(event, [])
        ears.append(ear)
        return lambda: ears.remove(ear)

    @callback
    def on_change(self, act: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Hear that something it reports has changed."""
        self._changed.append(act)
        return lambda: self._changed.remove(act)

    @callback
    def _tell(self, event: str, fields: dict[str, Any]) -> None:
        for ear in list(self._ears.get(event, ())):
            ear(self, fields)

    @callback
    def changed(self) -> None:
        """Tell those who show something of the tablet."""
        for act in list(self._changed):
            act()

    def _below(self, message: mqtt.ReceiveMessage) -> str:
        return message.topic.removeprefix(f"{self.topic}/")

    @callback
    def _on_availability(self, message: mqtt.ReceiveMessage) -> None:
        online = message.payload == "online"
        if online != self.online:
            self.online = online
            self._tell("online" if online else "offline", {})
            self.changed()

    @callback
    def _on_config(self, message: mqtt.ReceiveMessage) -> None:
        try:
            config = json.loads(message.payload)
        except ValueError:
            return
        if isinstance(config, dict) and config != self.config:
            self.config = config
            self._tell("config", config)
            self.changed()

    @callback
    def _on_refusal(self, message: mqtt.ReceiveMessage) -> None:
        self.refusal = str(message.payload)[:300] or None
        if self.refusal:
            _LOGGER.debug("%s refused a command: %s", self.id, self.refusal)
            self._tell("refused", {"reason": self.refusal})

    @callback
    def _on_answer(self, message: mqtt.ReceiveMessage) -> None:
        self._tell("config_answer", {"text": str(message.payload)})

    @callback
    def _on_state(self, message: mqtt.ReceiveMessage) -> None:
        key = self._below(message).removeprefix("state/")
        if key == "signature":
            self._on_check(message)
        elif self.states.get(key) != message.payload:
            self.states[key] = str(message.payload)
            self.changed()

    @callback
    def _on_check(self, message: mqtt.ReceiveMessage) -> None:
        payload = str(message.payload)
        if not payload:
            return
        # Kept by the broker, so its age says nothing; but somebody else could not have signed it.
        fields = self._seen.genuine(message.topic, payload)
        fits = fields is not None and fields.get("state") == "OK"
        if fits != self.key_fits:
            self.key_fits = fits
            self.changed()

    @callback
    def _on_signed(self, message: mqtt.ReceiveMessage) -> None:
        key = self._below(message).removeprefix("signed/")
        # What the broker has kept says nothing about the clock.
        if not message.retain and (sealed := self._seen.genuine(message.topic, str(message.payload))):
            self.clock_gap = sealed["t"] - now_ms()
        fields = self._seen.fresh(message.topic, str(message.payload), now_ms())
        # Not an older one again: somebody at the broker could have kept it.
        if fields is None or fields["t"] < self._signed_at.get(key, 0):
            if key == "alarms" and not self.signs and self._seen.fresh(message.topic, str(message.payload), now_ms(), LATELY_MS):
                self._signed_lately = True
                self.changed()
            return
        self._signed_at[key] = fields["t"]
        if key in ("alarms", "timers"):
            entries = fields.get(key)
            if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
                return
            setattr(self, key, entries)
            if key == "alarms":
                self.changed_alarms, self.deleted_alarms = (_times(fields.get(name)) for name in ("changed", "deleted"))
            self._tell(key, fields)
        else:
            before = self.signed.get(key)
            self.signed[key] = str(fields.get("state", ""))
            if before == self.signed[key]:
                return
            self._tell(f"signed_{key}", {"state": self.signed[key], "before": before})
        self.changed()

    @callback
    def _on_event(self, message: mqtt.ReceiveMessage) -> None:
        # Never kept by the broker: somebody has put an old one there, to have it count again after a start.
        if message.retain:
            return
        what = self._below(message)
        window = ANSWER_MS if what == "intercom/event" else 60_000
        fields = self._seen.event(message.topic, str(message.payload), now_ms(), window)
        if fields is None:
            _LOGGER.debug("%s: something on %s was not signed by the tablet just now", self.id, what)
            return
        if self.on_used:
            self.on_used()
        # When it was by the clock of the tablet: of two that contradict each other the later one counts at the other end.
        at = {"at": fields["t"]} if what == "intercom/event" else {}
        self._tell(_EVENTS[what], {name: value for name, value in fields.items() if name not in ("t", "s")} | at)
