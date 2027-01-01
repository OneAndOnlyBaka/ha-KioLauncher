# SPDX-License-Identifier: GPL-3.0-or-later
"""Messages written once: sent by name, or shown by themselves while an entity is in a certain state."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.template import Template

from . import messages
from .messages import Unfit
from .tablet import Tablet

if TYPE_CHECKING:
    from .house import House

_LOGGER = logging.getLogger(__name__)

CARD = "card"
CLOCK = "clock"
KINDS = [CARD, CLOCK]
# What may hold placeholders.
WRITTEN = ("title", "message", "progress")
# What the form for the text asks, and what the form for where and when asks.
TEXT_FIELDS = ("kind", "title", "message", "buttons", "cameras", "icon", "tone", "progress")
_UNKNOWN = (None, "unknown", "unavailable")


@cache
def _ready() -> dict[str, Any]:
    made: dict[str, Any] = json.loads(Path(__file__).with_name("ready.json").read_text(encoding="utf-8"))
    return made


def ready(language: str) -> dict[str, dict[str, Any]]:
    """Return the templates that come along, in a language or else in English. Reads a file the first time."""
    made = _ready()
    texts = made["texts"].get(language) or made["texts"].get(language.partition("-")[0]) or made["texts"]["en"]
    return {key: fields | texts[key] for key, fields in made["templates"].items()}


def span(value: Any) -> timedelta | None:
    """Read a duration as a form has stored it; none at all if it is empty."""
    return (cv.positive_time_period(value) or None) if value else None


def variables(hass: HomeAssistant, data: Mapping[str, Any], given: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return what the placeholders of a template can be."""
    entity_id = data.get("entity")
    state = hass.states.get(entity_id) if entity_id else None
    return {
        "entity_id": entity_id,
        "name": state.name if state else (entity_id or ""),
        "state": state.state if state else "",
    } | dict(given or {})


def fields(
    hass: HomeAssistant, data: Mapping[str, Any], given: Mapping[str, Any] | None = None, instead: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Fill in the placeholders. What is given instead is taken as it is."""
    instead = instead or {}
    made = {name: data[name] for name in ("buttons", "cameras", "icon", "tone") if data.get(name)} | dict(instead)
    known = variables(hass, data, given)
    for name in WRITTEN:
        if name not in instead and data.get(name):
            text = str(Template(str(data[name]), hass).async_render(known, parse_result=False)).strip()
            if text or name != "progress":
                made[name] = text
    if "timeout" not in made and (timeout := span(data.get("timeout"))):
        made["timeout"] = timeout
    return made


def payload(data: Mapping[str, Any], made: Mapping[str, Any], ident: str) -> dict[str, Any]:
    """Build what goes to the launcher."""
    return messages.item(made, ident) if data["kind"] == CLOCK else messages.message(made)


def chosen(house: House, ids: Iterable[str]) -> list[Tablet]:
    """Return the tablets of a choice of tablets and groups. Nothing chosen means all."""
    if not (ids := list(ids)):
        return list(house.tablets.values())
    found = {tablet.entry.entry_id: tablet for tablet in house.pick(ids)}
    for group in ids:
        found |= {tablet.entry.entry_id: tablet for tablet in house.members(group)}
    return list(found.values())


def ident_of(subentry_id: str) -> str:
    """Return the id the message of a template has on the tablets."""
    return f"template_{subentry_id}"


async def show(house: House, data: Mapping[str, Any], built: dict[str, Any], ident: str, tablets: Iterable[Tablet]) -> None:
    """Bring it to the tablets."""
    if data["kind"] == CLOCK:
        for tablet in tablets:
            await tablet.send("clock/item", built)
        return
    await house.courier.send(
        tablets,
        built,
        ident=ident,
        urgent=data.get("urgent", False),
        somebody=data.get("only_where_somebody_is", False),
        fallback=span(data.get("phones_after")),
    )


async def hide(house: House, data: Mapping[str, Any], ident: str, tablets: Iterable[Tablet]) -> None:
    """Take it away from the tablets."""
    if data["kind"] == CLOCK:
        for tablet in tablets:
            await tablet.send("clock/item", {"id": ident})
    else:
        await house.courier.take_back(tablets, ident)


def applies(data: Mapping[str, Any], state: State | None) -> bool | None:
    """Return whether the occasion of a template is there. None if nobody knows."""
    if state is None or state.state in _UNKNOWN:
        return None
    if data.get("below") is not None:
        try:
            return float(state.state) < float(data["below"])
        except ValueError:
            return None
    return state.state == (data.get("state") or "on")


class Watch:
    """Shows the message of a template while its occasion lasts."""

    def __init__(self, house: House, subentry: ConfigSubentry) -> None:
        """Keep what it is about."""
        self.house, self.hass = house, house.hass
        self.data = subentry.data
        self.name = subentry.title
        self.ident = ident_of(subentry.subentry_id)
        self._is_on = False
        self._shown: dict[str, Any] | None = None
        self._online: set[str] = set()
        self._delay: CALLBACK_TYPE | None = None
        self._complained = False

    @callback
    def start(self, entry: ConfigEntry) -> None:
        """Begin to look."""
        entry.async_on_unload(async_track_state_change_event(self.hass, [self.data["entity"]], self._on_state))
        entry.async_on_unload(self._stop_delay)
        self._online = {tablet.id for tablet in self._tablets() if tablet.online}
        now = applies(self.data, self.hass.states.get(self.data["entity"]))
        if self.data["kind"] == CLOCK:
            entry.async_on_unload(self.house.on_change(self._on_tablets))
            entry.async_on_unload(async_track_time_interval(self.hass, self._on_minute, timedelta(minutes=1)))
            if now:
                self._begin()
        else:
            # A card that was answered before Home Assistant was started again must not come back.
            self._is_on = bool(now)

    def _tablets(self) -> list[Tablet]:
        return chosen(self.house, self.data.get("tablets", ()))

    @callback
    def _stop_delay(self) -> None:
        if self._delay:
            self._delay()
            self._delay = None

    @callback
    def _on_state(self, event: Event[Any]) -> None:
        now = applies(self.data, event.data["new_state"])
        if now is None:
            return
        if now and not self._is_on:
            self._begin()
        elif now:
            if self._delay is None:
                self.hass.async_create_task(self._refresh())
        elif self._is_on:
            waited = self._delay is not None
            self._is_on = False
            self._stop_delay()
            if not waited:
                self.hass.async_create_task(self._end())

    @callback
    def _begin(self) -> None:
        self._is_on = True
        if delay := span(self.data.get("for")):

            async def later(now: datetime) -> None:
                self._delay = None
                await self._show()

            self._delay = async_call_later(self.hass, delay, later)
        else:
            self.hass.async_create_task(self._show())

    def _build(self) -> dict[str, Any] | None:
        try:
            return payload(self.data, fields(self.hass, self.data), self.ident)
        except (TemplateError, Unfit) as err:
            if not self._complained:
                _LOGGER.warning("The message %s cannot be shown: %s", self.name, err)
            self._complained = True
            return None

    async def _bring(self, built: dict[str, Any], tablets: list[Tablet]) -> None:
        try:
            await show(self.house, self.data, built, self.ident, tablets)
        except HomeAssistantError as err:
            _LOGGER.warning("The message %s could not be sent: %s", self.name, err)

    async def _show(self) -> None:
        if built := self._build():
            self._shown = built
            await self._bring(built, self._tablets())

    async def _refresh(self) -> None:
        """Bring a line on the clock, or the bar of a card, up to date. Nobody is called again for it."""
        if self._shown is None or (built := self._build()) is None or built == self._shown:
            return
        before, self._shown = self._shown, built
        if self.data["kind"] == CLOCK:
            await self._bring(built, self._tablets())
        elif "progress" in built and built["progress"] != before.get("progress"):
            await self.house.courier.update(self._tablets(), self.ident, {"progress": built["progress"]})

    async def _on_minute(self, now: datetime) -> None:
        # Placeholders may be about more than the entity that is watched.
        if self._is_on and self._delay is None:
            await self._refresh()

    async def _end(self) -> None:
        self._shown = None
        try:
            await hide(self.house, self.data, self.ident, self._tablets())
        except HomeAssistantError as err:
            _LOGGER.warning("The message %s could not be removed: %s", self.name, err)

    @callback
    def _on_tablets(self) -> None:
        """Give a tablet that was away what it has missed."""
        online = {tablet.id: tablet for tablet in self._tablets() if tablet.online}
        back = [tablet for ident, tablet in online.items() if ident not in self._online]
        self._online = set(online)
        if back:
            self.hass.async_create_task(self._catch_up(back))

    async def _catch_up(self, tablets: list[Tablet]) -> None:
        if self._shown:
            await self._bring(self._shown, tablets)
        elif not self._is_on and applies(self.data, self.hass.states.get(self.data["entity"])) is False:
            await hide(self.house, self.data, self.ident, tablets)
