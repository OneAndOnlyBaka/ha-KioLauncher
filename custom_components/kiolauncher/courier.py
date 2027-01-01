# SPDX-License-Identifier: GPL-3.0-or-later
"""Brings messages and announcements to the tablets: when, where, and what follows from an answer."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hmac import compare_digest
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from . import quiet
from .const import OPT_ANNOUNCE_VOLUME, OPT_PHONES, OPT_QUIET
from .tablet import Tablet

if TYPE_CHECKING:
    from .house import House

_LOGGER = logging.getLogger(__name__)

_MOTION = (BinarySensorDeviceClass.MOTION, BinarySensorDeviceClass.OCCUPANCY, BinarySensorDeviceClass.PRESENCE)
# Somebody who sits still is still there.
_LINGER = timedelta(minutes=5)
_KEEP_WAITING = timedelta(hours=12)
# A phone sends back which button was touched, and nothing else.
_PHONE_EVENT = "mobile_app_notification_action"
_PHONE_PREFIX = "KIO"
# An announcement waits up to a minute for a conversation to end, and then has to be spoken.
_HEARD_WITHIN = 100
_REMEMBER = 100


@dataclass(eq=False)
class Sending:
    """A message on its way, until it is answered or gone everywhere."""

    id: str
    payload: dict[str, Any]
    where: set[Tablet]
    phones: list[str] = field(default_factory=list)
    on_phones: bool = False
    # Only the phones know it. Any user can claim that a button was touched on a phone.
    secret: str = field(default_factory=lambda: secrets.token_hex(8))
    answer: asyncio.Future[dict[str, Any]] | None = None
    stops: list[CALLBACK_TYPE] = field(default_factory=list)

    @property
    def asks(self) -> bool:
        """Whether there is something to answer."""
        return bool(self.payload.get("actions"))


@dataclass(eq=False)
class _Waiting:
    tablet: Tablet
    sending: Sending
    until: datetime


type Answered = Callable[[Tablet | None, dict[str, Any]], None]


class Courier:
    """Knows what is on its way."""

    def __init__(self, house: House) -> None:
        """Listen to what the tablets and the phones answer."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._open: dict[str, Sending] = {}
        self._waiting: list[_Waiting] = []
        # Answered a moment ago: a second answer that was under way counts no more.
        self._done: dict[str, None] = {}
        self._ears: list[Answered] = []
        self._results: dict[tuple[Tablet, str], asyncio.Future[str]] = {}
        house.listen("answer", self._on_answer)
        house.listen("announced", self._on_announced)
        self.hass.bus.async_listen(_PHONE_EVENT, self._on_phone)
        async_track_time_interval(self.hass, self._on_minute, timedelta(minutes=1))

    # Rules

    def is_quiet(self, tablet: Tablet) -> bool:
        """Return whether a tablet is to be left alone now."""
        rule = tablet.entry.options.get(OPT_QUIET)
        return quiet.holds(rule, dt_util.now(), self._state, quiet.NEVER)

    def _state(self, entity_id: str) -> str | None:
        return state.state if (state := self.hass.states.get(entity_id)) else None

    def where_somebody_is(self, tablets: Iterable[Tablet]) -> list[Tablet]:
        """Return the tablets in whose room somebody moves; all of them if no room says so."""
        tablets = list(tablets)
        return [tablet for tablet in tablets if self._somebody_at(tablet)] or tablets

    def _somebody_at(self, tablet: Tablet) -> bool:
        if (area_id := tablet.area_id) is None:
            return False
        devices, entities = dr.async_get(self.hass), er.async_get(self.hass)
        found = {entry.entity_id for entry in er.async_entries_for_area(entities, area_id)}
        for device in dr.async_entries_for_area(devices, area_id):
            found |= {entry.entity_id for entry in er.async_entries_for_device(entities, device.id) if entry.area_id is None}
        for entity_id in found:
            if not entity_id.startswith("binary_sensor.") or (state := self.hass.states.get(entity_id)) is None:
                continue
            if state.attributes.get("device_class") not in _MOTION:
                continue
            if state.state == "on" or (state.state == "off" and dt_util.utcnow() - state.last_changed < _LINGER):
                return True
        return False

    # Messages

    @callback
    def on_answer(self, ear: Answered) -> CALLBACK_TYPE:
        """Hear of the answers that count: the first one to each message, from a tablet or a phone."""
        self._ears.append(ear)
        return lambda: self._ears.remove(ear)

    async def send(
        self,
        tablets: Iterable[Tablet],
        payload: dict[str, Any],
        *,
        ident: str | None = None,
        urgent: bool = False,
        somebody: bool = False,
        fallback: timedelta | None = None,
        wait: bool = False,
    ) -> Sending:
        """Bring a message to tablets."""
        where = self.where_somebody_is(tablets) if somebody else list(tablets)
        ident = ident or secrets.token_hex(6)
        self._forget(ident)
        self._done.pop(ident, None)
        sending = Sending(ident, payload | {"id": ident}, set(where))
        if wait:
            sending.answer = self.hass.loop.create_future()
        self._open[ident] = sending
        until = dt_util.utcnow() + (timedelta(seconds=payload.get("timeout") or 0) or _KEEP_WAITING)
        for tablet in where:
            if urgent or not self.is_quiet(tablet):
                await tablet.send("notify", sending.payload)
            elif (tablet.entry.options.get(OPT_QUIET) or {}).get("then") == "silent":
                await tablet.send("notify", sending.payload | {"wake": False})
            else:
                self._waiting.append(_Waiting(tablet, sending, until))
        if sending.asks or fallback is not None:
            entry = self._house.entry
            sending.phones = list(entry.options.get(OPT_PHONES, [])) if entry and fallback is not None else []
            if sending.phones:
                nobody = not any(tablet.online for tablet in where)
                delay = 0 if nobody else (fallback or timedelta()).total_seconds()

                async def later(now: datetime) -> None:
                    await self._to_phones(sending)

                sending.stops.append(async_call_later(self.hass, delay, later))
        if timeout := payload.get("timeout"):
            # The tablets count for themselves; this is for one that never got it.
            sending.stops.append(async_call_later(self.hass, timeout + 15, callback(lambda now: self._forget(ident))))
        return sending

    async def update(self, tablets: Iterable[Tablet], ident: str, changes: dict[str, Any]) -> None:
        """Move the bar of a message, or change its pictures, without calling anybody again."""
        for tablet in tablets:
            await tablet.send("notify", {"id": ident, "update": True, **changes})
        for waiting in self._waiting:
            if waiting.sending.id == ident:
                waiting.sending.payload |= changes

    async def take_back(self, tablets: Iterable[Tablet], ident: str) -> None:
        """Remove a message, answered or not."""
        where = set(tablets) | (self._open[ident].where if ident in self._open else set())
        self._forget(ident)
        for tablet in where:
            await tablet.send("notify", {"id": ident, "message": ""})

    @callback
    def _forget(self, ident: str, answer: dict[str, Any] | None = None) -> Sending | None:
        if (sending := self._open.pop(ident, None)) is None:
            return None
        for stop in sending.stops:
            stop()
        self._waiting = [waiting for waiting in self._waiting if waiting.sending is not sending]
        if sending.answer and not sending.answer.done():
            sending.answer.set_result(answer or {})
        if sending.on_phones:
            self.hass.async_create_task(self._clear_phones(sending))
        return sending

    @callback
    def _on_answer(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        ident, kind = str(fields.get("id", "")), fields.get("event_type")
        if ident in self._done:
            return
        sending = self._open.get(ident)
        if sending is None or tablet not in sending.where:
            # Sent by MQTT, or before Home Assistant was started again.
            self._tell(tablet, fields)
            return
        # Closed without an answer: the question remains for the others. A mere notice has been read.
        if kind == "action" or (kind == "dismissed" and not sending.asks):
            self._settle(sending, tablet, fields)
            return
        sending.where.discard(tablet)
        self._tell(tablet, fields)
        if not sending.where and not sending.on_phones:
            self._forget(ident)

    @callback
    def _settle(self, sending: Sending, tablet: Tablet | None, fields: dict[str, Any]) -> None:
        self._done[sending.id] = None
        while len(self._done) > _REMEMBER:
            self._done.pop(next(iter(self._done)))
        self._forget(sending.id, fields | {"tablet": tablet.name if tablet else None})
        for other in sending.where - {tablet}:
            self.hass.async_create_task(self._remove_quietly(other, sending.id))
        self._tell(tablet, fields)

    async def _remove_quietly(self, tablet: Tablet, ident: str) -> None:
        try:
            await tablet.send("notify", {"id": ident, "message": ""})
        except HomeAssistantError:
            _LOGGER.debug("A message that was answered could not be removed from %s", tablet.id)

    @callback
    def _tell(self, tablet: Tablet | None, fields: dict[str, Any]) -> None:
        for ear in list(self._ears):
            ear(tablet, fields)

    async def _on_minute(self, now: datetime) -> None:
        for waiting in list(self._waiting):
            if waiting.until <= dt_util.utcnow():
                self._waiting.remove(waiting)
            elif not self.is_quiet(waiting.tablet):
                self._waiting.remove(waiting)
                await waiting.tablet.send("notify", waiting.sending.payload)

    # Phones

    def _services(self, sending: Sending) -> list[str]:
        if "mobile_app" not in self.hass.config.components:
            return []
        from homeassistant.components.mobile_app.util import get_notify_service, webhook_id_from_device_id

        hooks = [webhook_id_from_device_id(self.hass, device_id) for device_id in sending.phones]
        return [service for hook in hooks if hook and (service := get_notify_service(self.hass, hook))]

    async def _to_phones(self, sending: Sending) -> None:
        if self._open.get(sending.id) is not sending:
            return
        actions = [
            {"action": f"{_PHONE_PREFIX}|{sending.secret}|{number}", "title": button["label"]}
            for number, button in enumerate(sending.payload.get("actions", []))
        ]
        data = {
            "title": sending.payload["title"],
            "message": sending.payload["message"] or sending.payload["title"],
            "data": {"tag": f"kio-{sending.id}", "actions": actions},
        }
        for service in self._services(sending):
            sending.on_phones = True
            try:
                await self.hass.services.async_call("notify", service, data)
            except HomeAssistantError:
                _LOGGER.warning("A message nobody answered at a tablet could not be sent to a phone")

    async def _clear_phones(self, sending: Sending) -> None:
        for service in self._services(sending):
            data = {"message": "clear_notification", "data": {"tag": f"kio-{sending.id}"}}
            await self.hass.services.async_call("notify", service, data)

    @callback
    def _on_phone(self, event: Event) -> None:
        prefix, _, rest = str(event.data.get("action", "")).partition("|")
        said, _, number = rest.rpartition("|")
        if prefix != _PHONE_PREFIX:
            return
        there = (sending for sending in self._open.values() if sending.on_phones)
        sending = next((one for one in there if compare_digest(one.secret.encode(), said.encode())), None)
        if sending is None:
            return
        choices = [button["id"] for button in sending.payload.get("actions", [])]
        if number.isdecimal() and int(number) < len(choices):
            self._settle(sending, None, {"event_type": "action", "id": sending.id, "action": choices[int(number)]})

    # Announcements

    async def announce(self, tablets: Iterable[Tablet], payload: dict[str, Any], *, urgent: bool = False) -> dict[str, str]:
        """Speak on tablets and return for each what came of it: "heard", or why not."""
        outcome = await asyncio.gather(*(self._announce(tablet, payload, urgent) for tablet in tablets))
        return dict(outcome)

    async def _announce(self, tablet: Tablet, payload: dict[str, Any], urgent: bool) -> tuple[str, str]:
        # Whether it is there is not signed, and nobody is to silence a warning by saying that it is not.
        if not tablet.online and not urgent:
            return tablet.name, "offline"
        if not urgent and self.is_quiet(tablet):
            return tablet.name, "quiet"
        ident = secrets.token_hex(8)
        volume = tablet.entry.options.get(OPT_ANNOUNCE_VOLUME)
        own = {"volume": int(volume)} if volume is not None and "volume" not in payload else {}
        result = self._results[tablet, ident] = self.hass.loop.create_future()
        try:
            await tablet.send("announce", payload | own | {"id": ident})
            if not tablet.online:
                return tablet.name, "offline"
            async with asyncio.timeout(_HEARD_WITHIN):
                return tablet.name, await result
        except TimeoutError:
            return tablet.name, "no_answer"
        finally:
            self._results.pop((tablet, ident), None)

    @callback
    def _on_announced(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        result = self._results.get((tablet, str(fields.get("id"))))
        if result and not result.done():
            result.set_result("heard" if fields.get("heard") is True else str(fields.get("problem") or "failed"))
