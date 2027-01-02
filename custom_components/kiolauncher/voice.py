# SPDX-License-Identifier: GPL-3.0-or-later
"""The voice assistant of each tablet: which device it is, its spoken timers, and when it waits for its wake word."""

from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
from math import ceil
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from . import quiet
from .const import DOMAIN, OPT_VOICE
from .tablet import Tablet

if TYPE_CHECKING:
    from homeassistant.components.intent import TimerEventType, TimerInfo

    from .house import House

SPOKEN = "voice_"
_HIDDEN = "hidden_from_voice"
# The note that the voice assistant no longer has what it had of a tablet.
TAKEN = "voice_taken_"
# From this age on somebody may have got used to speaking to an entity.
_IN_USE = timedelta(days=1)
# Leave it as it is at the tablet.
KEEP = "keep"


def _name(timer_id: str) -> str:
    return SPOKEN + sha256(timer_id.encode()).hexdigest()[:12]


async def change_timer(manager: Any, what: str, timer_id: str, seconds: int | None = None) -> None:
    """Change a spoken timer. Until Home Assistant 2026.11 this was not a coroutine, and had another name."""
    if (change := getattr(manager, f"async_{what}", None)) is not None:
        await change(timer_id, *([] if seconds is None else [timedelta(seconds=seconds)]))
    else:
        getattr(manager, what)(timer_id, *([] if seconds is None else [seconds]))


@callback
def hide(hass: HomeAssistant, entity_id: str) -> bool:
    """Keep an entity from the voice assistants of Home Assistant, once. Whoever wants it there can expose it again.

    The display is a light in its room, and alarms are switches: "turn off the lights" would leave the tablet dark, and
    an assistant that tidies up would leave nobody woken. There are sentences for both. Returns whether it was exposed.
    """
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity, async_should_expose

    registry = er.async_get(hass)
    if (entry := registry.async_get(entity_id)) is None or entry.options.get(DOMAIN, {}).get(_HIDDEN):
        return False
    exposed = async_should_expose(hass, "conversation", entity_id)
    registry.async_update_entity_options(entity_id, DOMAIN, {_HIDDEN: True})
    async_expose_entity(hass, "conversation", entity_id, False)
    return exposed


class Voice:
    """Looks after the voice assistant of one tablet while its entry is loaded."""

    def __init__(self, house: House, tablet: Tablet) -> None:
        """Begin without having said anything to it."""
        self.hass: HomeAssistant = house.hass
        self._tablet = tablet
        self._timers: dict[str, tuple[str, bool]] = {}
        self._waits: bool | None = None
        self._said: dict[str, Any] = {}
        self._options = tablet.entry.options.get(OPT_VOICE) or {}
        self._handler: CALLBACK_TYPE | None = None
        self._entity: tuple[str, CALLBACK_TYPE] | None = None

    @callback
    def start(self) -> None:
        """Listen to it, and take its spoken timers."""
        tablet, entry = self._tablet, self._tablet.entry
        entry.async_on_unload(tablet.listen("config", self._on_config))
        entry.async_on_unload(tablet.listen("online", self._on_config))
        entry.async_on_unload(tablet.listen("timer", self._on_timer))
        entry.async_on_unload(async_track_time_interval(self.hass, self._on_minute, timedelta(minutes=1)))
        entry.async_on_unload(self._stop)
        if "intent" in self.hass.config.components and (device := tablet.device):
            from homeassistant.components.intent import async_register_timer_handler

            self._handler = async_register_timer_handler(self.hass, device.id, self._on_spoken)
        entry.async_on_unload(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_entity))
        self.look()

    @callback
    def _on_entity(self, event: Event[Any]) -> None:
        if event.data["action"] == "create":
            self._hide()

    @callback
    def _hide(self) -> None:
        """Keep its display and its switches from being a light and switches of the room.

        At a tablet that has been in use somebody may be used to them, and is told once.
        """
        if (device := self._tablet.device) is None:
            return
        ours = [
            entity for entity in er.async_entries_for_device(er.async_get(self.hass), device.id)
            if entity.platform == "mqtt" and entity.domain in ("light", "switch")
        ]
        taken = [
            f"`{entity.entity_id}`" for entity in ours
            if hide(self.hass, entity.entity_id) and dt_util.utcnow() - entity.created_at > _IN_USE
        ]
        if taken:
            # It is found out only now, so it has to outlast a restart.
            ir.async_create_issue(
                self.hass, DOMAIN, f"{TAKEN}{self._tablet.id}", is_fixable=True, is_persistent=True,
                severity=ir.IssueSeverity.WARNING, translation_key="voice_taken",
                translation_placeholders={"name": self._tablet.name, "entities": ", ".join(sorted(taken))},
            )

    @callback
    def _stop(self) -> None:
        if self._handler:
            self._handler()
        if self._entity:
            self._entity[1]()
        self._handler = self._entity = None

    # What is set at the tablet

    @callback
    def _on_config(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self.look()

    @callback
    def _on_minute(self, now: datetime) -> None:
        self.look()

    @callback
    def look(self) -> None:
        """Set what is wanted and not so yet."""
        self._hide()
        tablet = self._tablet
        options = tablet.entry.options.get(OPT_VOICE) or {}
        self._follow(options.get("wake") or {})
        if not tablet.online or "assist_device" not in tablet.config:
            return
        # Somebody has just chosen it.
        chosen, self._options = options != self._options, options
        if chosen:
            self._said.clear()
        wanted: dict[str, Any] = {}
        if device := tablet.device:
            wanted["assist_device"] = device.id
        if (pipeline := options.get("pipeline")) is not None:
            wanted["assist_pipeline"] = pipeline
        if options.get("locked", KEEP) != KEEP:
            wanted["assist_when_locked"] = options["locked"] == "yes"
        wanted |= self._wake_word(options.get("wake") or {}, chosen)
        # Each value once. The tablet may refuse it, or somebody there wants it otherwise.
        changes = {
            name: value
            for name, value in wanted.items()
            if tablet.config.get(name) != value and self._said.get(name) != value
        }
        if changes:
            self._said |= changes
            tablet.tell("config/set", changes)

    @callback
    def _wake_word(self, rule: dict[str, Any], chosen: bool) -> dict[str, Any]:
        """Return whether it is to wait for its wake word, if that has changed.

        It opens the microphone. So it is switched on only when somebody has chosen that just now or its time begins,
        and not again if somebody at the tablet has switched it off since, nor after a restart.
        """
        if rule.get("mode", KEEP) == KEEP:
            self._waits = None
            return {}

        def state(entity_id: str) -> str | None:
            return found.state if (found := self.hass.states.get(entity_id)) else None

        waits, before = quiet.holds(rule, dt_util.now(), state, quiet.NEVER), self._waits
        self._waits = waits
        if waits and not chosen and before is not False:
            return {}
        if waits == before and not chosen:
            return {}
        self._said.pop("assist_wake_word", None)
        return {"assist_wake_word": waits} | ({"assist_enabled": True} if waits else {})

    @callback
    def _follow(self, rule: dict[str, Any]) -> None:
        entity = str(rule.get("entity")) if rule.get("mode") == quiet.ENTITY else None
        if (self._entity[0] if self._entity else None) == entity:
            return
        if self._entity:
            self._entity[1]()
        self._entity = None
        if entity:

            @callback
            def changed(event: Event[Any]) -> None:
                self.look()

            self._entity = (entity, async_track_state_change_event(self.hass, [entity], changed))

    # Timers somebody has spoken to it

    @callback
    def _on_spoken(self, kind: TimerEventType, timer: TimerInfo) -> None:
        """Put a timer of Home Assistant on the tablet that heard it. It rings there without Home Assistant."""
        name, active = _name(timer.id), timer.is_active
        if kind == "started" or kind == "updated":
            before = self._timers.get(name)
            self._timers[name] = (timer.id, active)
            if before is not None and before[1] != active:
                self._tablet.tell("timer/command", {"command": "resume" if active else "pause", "id": name})
                return
            self._tablet.tell("timer/set", {"id": name, "name": (timer.name or "")[:40], "duration": max(1, timer.seconds_left)})
            if not active:
                self._tablet.tell("timer/command", {"command": "pause", "id": name})
        elif kind == "cancelled" and self._timers.pop(name, None):
            self._tablet.tell("timer/command", {"command": "cancel", "id": name})
        else:
            self._timers.pop(name, None)

    @callback
    def _on_timer(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        """Do in Home Assistant what somebody has done at the tablet."""
        name = str(fields.get("id"))
        if (known := self._timers.get(name)) is None:
            return
        kind, left = fields.get("event_type"), fields.get("left")
        from homeassistant.components.intent.const import TIMER_DATA

        manager = self.hass.data[TIMER_DATA]
        timer_id = known[0]

        async def act() -> None:
            try:
                if kind == "paused":
                    self._timers[name] = (timer_id, False)
                    await change_timer(manager, "pause_timer", timer_id)
                elif kind == "resumed":
                    self._timers[name] = (timer_id, True)
                    await change_timer(manager, "unpause_timer", timer_id)
                elif kind in ("cancelled", "stopped"):
                    self._timers.pop(name, None)
                    await change_timer(manager, "cancel_timer", timer_id)
                elif kind == "extended" and isinstance(left, int) and (timer := manager.timers.get(timer_id)):
                    more = ceil(left / 1000) - timer.seconds_left
                    if more > 1:
                        await change_timer(manager, "add_time", timer_id, more)
            except HomeAssistantError:
                # It has run out here already.
                return

        self.hass.async_create_task(act())
