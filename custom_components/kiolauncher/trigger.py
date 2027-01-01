# SPDX-License-Identifier: GPL-3.0-or-later
"""Triggers for automations: only what a tablet signed, just now and once."""

from __future__ import annotations

from typing import Any, cast, override

import probatio as vol
from homeassistant.const import CONF_OPTIONS, CONF_TARGET
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.trigger import Trigger, TriggerActionRunner, TriggerConfig, TriggerNotTriggeredReporter
from homeassistant.helpers.typing import ConfigType

from .actions import tablets_of
from .const import DOMAIN
from .house import the_house
from .tablet import Tablet


class _TabletTrigger(Trigger):
    """What the triggers have in common: the tablets they are about. None named means all."""

    _options: dict[Any, Any] = {}  # noqa: RUF012

    @override
    @classmethod
    async def async_validate_config(cls, hass: HomeAssistant, config: ConfigType) -> ConfigType:
        """Check what somebody has written."""
        schema = vol.Schema({vol.Optional(CONF_TARGET): cv.TARGET_FIELDS, vol.Optional(CONF_OPTIONS, default=dict): cls._options})
        return cast(ConfigType, schema(config))

    def __init__(self, hass: HomeAssistant, config: TriggerConfig) -> None:
        """Keep it."""
        super().__init__(hass, config)
        self._target = config.target or {}
        self._wanted = config.options or {}

    def _is_meant(self, tablet: Tablet | None) -> bool:
        if not any(self._target.values()):
            return True
        # Looked up when it happens: a tablet that has moved belongs to its new room.
        return tablet is not None and tablet in tablets_of(self._hass, self._target)


def _about(tablet: Tablet | None) -> dict[str, Any]:
    device = tablet.device if tablet else None
    return {"tablet": tablet.name if tablet else None, "device_id": device.id if device else None, "from_phone": tablet is None}


class Answered(_TabletTrigger):
    """Somebody has touched a button of a message."""

    _options = {vol.Optional("message_id"): cv.string, vol.Optional("button"): cv.string}  # noqa: RUF012

    @override
    async def async_attach_runner(
        self, run_action: TriggerActionRunner, did_not_trigger: TriggerNotTriggeredReporter | None = None
    ) -> CALLBACK_TYPE:
        """Wait for it."""

        @callback
        def hear(tablet: Tablet | None, fields: dict[str, Any]) -> None:
            if fields.get("event_type") != "action" or not self._is_meant(tablet):
                return
            if self._wanted.get("message_id") not in (None, "", fields.get("id")):
                return
            if self._wanted.get("button") not in (None, "", fields.get("action")):
                return
            run_action({"message_id": fields.get("id"), "button": fields.get("action")} | _about(tablet), "answer to a message")

        return the_house(self._hass).courier.on_answer(hear)


class Rang(_TabletTrigger):
    """Something has happened with an alarm or a timer."""

    event = "alarm"

    @override
    async def async_attach_runner(
        self, run_action: TriggerActionRunner, did_not_trigger: TriggerNotTriggeredReporter | None = None
    ) -> CALLBACK_TYPE:
        """Wait for it."""

        @callback
        def hear(tablet: Tablet, fields: dict[str, Any]) -> None:
            if fields.get("event_type") == self._wanted["what"] and self._is_meant(tablet):
                run_action({"event": fields} | _about(tablet), f"{self.event} {self._wanted['what']}")

        return the_house(self._hass).listen(self.event, hear)


class AlarmEvent(Rang):
    """An alarm."""

    _options = {vol.Required("what"): vol.In(["ringing", "unanswered", "snoozed", "dismissed"])}  # noqa: RUF012


class TimerEvent(Rang):
    """A timer."""

    event = "timer"
    _options = {vol.Required("what"): vol.In(["started", "paused", "resumed", "extended", "finished", "stopped", "cancelled"])}  # noqa: RUF012


class DoorButton(_TabletTrigger):
    """Somebody has touched a button of a door."""

    _options = {  # noqa: RUF012
        vol.Optional("door"): cv.string,
        vol.Optional("button"): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
    }

    @override
    async def async_attach_runner(
        self, run_action: TriggerActionRunner, did_not_trigger: TriggerNotTriggeredReporter | None = None
    ) -> CALLBACK_TYPE:
        """Wait for it."""
        house = the_house(self._hass)

        @callback
        def hear(door_id: str, what: str, fields: dict[str, Any]) -> None:
            tablet = fields["tablet"]
            if what != "button" or not self._is_meant(tablet):
                return
            if self._wanted.get("button") not in (None, fields["button"]) or not self._is_door(door_id):
                return
            door = house.intercom.doors()[door_id].title
            run_action(
                {"door": door, "button": fields["button"], "label": fields["label"]} | _about(tablet), f"button at {door}"
            )

        return house.intercom.on_door(hear)

    def _is_door(self, door_id: str) -> bool:
        if not (wanted := self._wanted.get("door")):
            return True
        device = dr.async_get(self._hass).async_get(wanted)
        return device is not None and (DOMAIN, door_id) in device.identifiers


TRIGGERS: dict[str, type[Trigger]] = {
    "door_button": DoorButton,
    "message_answered": Answered,
    "alarm": AlarmEvent,
    "timer": TimerEvent,
}


async def async_get_triggers(hass: HomeAssistant) -> dict[str, type[Trigger]]:
    """Return the triggers."""
    return TRIGGERS
