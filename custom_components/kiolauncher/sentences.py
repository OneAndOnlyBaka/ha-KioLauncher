# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentences for the voice assistant about what only a tablet can do: its alarm, its pages, telling everybody.

They are found before Home Assistant's own, so they are only as wide as they have to be: whatever they match never reaches it.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from . import messages, spoken
from .acting import acting_for
from .const import PAGE_CLOCK, PAGE_TILES
from .tablet import Tablet
from .words import reply

if TYPE_CHECKING:
    from homeassistant.components.conversation import ConversationInput

    from .house import House

_OFF = {
    "de": ["(Wecker|Alarm) (aus|stopp|ausschalten|ausmachen)", "(stopp|stoppe|beende) [den] Wecker", "mach[e] [den] Wecker aus",
           "schalt[e] [den] Wecker aus", "ich bin wach"],
    "en": ["alarm off", "(stop|turn off|switch off) [the] alarm", "turn [the] alarm off", "I am awake", "I'm awake"],
}  # fmt: skip
_SNOOZE = {
    "de": ["(Schlummern|Snooze)", "[noch] (fünf|5) Minuten [noch]", "(weiter|noch) schlummern", "lass mich [noch] schlafen"],
    "en": ["snooze", "(five|5) more minutes", "let me sleep"],
}
_WAKE = {
    "de": ["(weck|wecke) (mich|uns) [(heute|morgen)] um {time}",
           "(stell|stelle) [(den|einen)] Wecker [für (heute|morgen)] (auf|um|für) {time}",
           "Wecker [(heute|morgen)] (auf|um) {time}"],
    "en": ["wake (me|us) [up] [(today|tomorrow)] at {time}", "set (an|the|my) alarm [for (today|tomorrow)] (for|at|to) {time}"],
}  # fmt: skip
_SLEEP = {
    "de": ["(stell|stelle) [(den|einen)] (Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) [auf|für|von|in] {minutes} Minute[n]",
           "(Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) [auf|für|von|in] {minutes} Minute[n]",
           "[mach[e]] [die] Musik in {minutes} Minute[n] (aus|ausschalten|ausmachen)"],
    "en": ["[set] [(a|the)] sleep timer [(for|to|of)] {minutes} minute[s]", "(stop|turn off) the music in {minutes} minute[s]"],
}  # fmt: skip
_SLEEP_OFF = {
    "de": ["(Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) (aus|abbrechen|ausschalten)"],
    "en": ["(cancel|stop|turn off) [the] sleep timer"],
}
_TELL = {
    "de": ["(sag|sage) (allen|überall) [Bescheid] [dass] {message}", "Durchsage [an alle] {message}"],
    "en": ["tell (everyone|everybody) [that] {message}", "(announce|broadcast) [everywhere] [that] {message}"],
}
_SHOW = {
    "de": ["(zeig|zeige|öffne) [(mir|uns)] [(die|den|das)] ({pages}) [(auf|in|im) {where}]"],
    "en": ["(show|open) [(me|us)] [the] ({pages}) [(on|in) {where}]"],
}
_CLOCK = {"de": "Uhr", "en": "clock"}
_TILES = {"de": "Kacheln", "en": "tiles"}
_TOMORROW = ("morgen", "tomorrow")

type _Act = Callable[[ConversationInput, dict[str, str], Tablet | None], Awaitable[str]]


def _every(texts: dict[str, list[str]]) -> list[str]:
    return [text for part in texts.values() for text in part]


def _plain(name: str) -> str:
    """Return a name as it can stand in a sentence, without what has a meaning there."""
    return " ".join(re.sub(r"[^\w\s'-]", " ", name).split())


class Sentences:
    """Listens for the sentences as long as the entry for all tablets is loaded."""

    def __init__(self, house: House) -> None:
        """Begin without listening."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._stops: list[CALLBACK_TYPE] = []
        self._pages: CALLBACK_TYPE | None = None

    @callback
    def start(self) -> CALLBACK_TYPE:
        """Listen from now on. Returns what ends it."""
        if "conversation" not in self.hass.config.components:
            return lambda: None
        for texts, act in (
            (_OFF, self._off),
            (_SNOOZE, self._snooze),
            (_WAKE, self._wake),
            (_SLEEP, self._sleep),
            (_SLEEP_OFF, self._sleep_off),
            (_TELL, self._tell),
        ):
            self._stops.append(self._register(_every(texts), act))
        self._stops.append(self._house.showing.on_change(self._on_pages))
        self._on_pages()
        return self.stop

    @callback
    def stop(self) -> None:
        """Listen no longer."""
        for stop in [*self._stops, *([self._pages] if self._pages else [])]:
            stop()
        self._stops, self._pages = [], None

    @callback
    def _register(self, sentences: list[str], act: _Act) -> CALLBACK_TYPE:
        from homeassistant.components.conversation import get_agent_manager

        async def heard(given: ConversationInput, result: Any) -> str | None:
            slots = {name: str(entity.text or entity.value).strip() for name, entity in result.entities.items()}
            try:
                return await act(given, slots, self._tablet(given))
            except HomeAssistantError:
                return reply(given.language, "failed")

        return get_agent_manager(self.hass).register_trigger(sentences, heard)

    @callback
    def _tablet(self, given: ConversationInput) -> Tablet | None:
        """Return the tablet that was spoken to, or else the only one that can be meant."""
        tablets = list(self._house.tablets.values())
        device = dr.async_get(self.hass).async_get(given.device_id) if given.device_id else None
        if device is not None:
            for tablet in tablets:
                if (own := tablet.device) is not None and own.id == device.id:
                    return tablet
            if device.area_id:
                tablets = [tablet for tablet in tablets if tablet.area_id == device.area_id] or tablets
        return tablets[0] if len(tablets) == 1 else None

    async def _off(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        return await self._command(given, tablet, "dismiss")

    async def _snooze(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        return await self._command(given, tablet, "snooze")

    async def _command(self, given: ConversationInput, tablet: Tablet | None, command: str) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        await tablet.send("alarm/command", {"command": command})
        return reply(given.language, "ok")

    async def _wake(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if (at := spoken.clock(slots.get("time", ""), given.language)) is None:
            return reply(given.language, "no_time")
        if tablet is None:
            return reply(given.language, "which_tablet")
        said = given.text.casefold().split(slots["time"].casefold())[0]
        alarm: dict[str, Any] = {"id": f"voice_{at[0]:02d}{at[1]:02d}", "time": f"{at[0]:02d}:{at[1]:02d}", "enabled": True}
        # Without a day it is the next time the clock shows this.
        tomorrow = any(word in said for word in _TOMORROW)
        alarm["date"] = (dt_util.now() + timedelta(days=1)).date().isoformat() if tomorrow else None
        await tablet.send("alarm/set", alarm)
        return reply(given.language, "wake_at", time=alarm["time"])

    async def _sleep(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        minutes = spoken.number(slots.get("minutes", ""), given.language)
        if minutes is None or not 0 < minutes <= 240:
            return reply(given.language, "no_minutes")
        if tablet is None:
            return reply(given.language, "which_tablet")
        await tablet.send("set/sleep_timer", str(minutes))
        return reply(given.language, "sleep_in", minutes=minutes)

    async def _sleep_off(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        await tablet.send("set/sleep_timer", "0")
        return reply(given.language, "sleep_off")

    async def _tell(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        """Speak everywhere but where it was said: they have heard it there."""
        here = tablet if tablet and tablet.device and tablet.device.id == given.device_id else None
        text = slots.get("message", "")
        others = [other for other in self._house.tablets.values() if other is not here]
        with acting_for(given.context):
            outcome = await self._house.announce(others, messages.announcement({"message": text}), show=True) if others else {}
        satellites = [
            state.entity_id for state in self.hass.states.async_all("assist_satellite") if state.entity_id != given.satellite_id
        ]
        # Home Assistant would have told them, had the sentence reached it.
        if satellites:
            fields = {"entity_id": satellites, "message": text}
            await self.hass.services.async_call("assist_satellite", "announce", fields, context=given.context)
        return reply(given.language, "told_all" if satellites or "heard" in outcome.values() else "told_nobody")

    @callback
    def _on_pages(self) -> None:
        """Take the names of the pages into the sentences, so that no other "show …" is caught."""
        if self._pages:
            self._pages()
        names: dict[str, str] = {}
        for page in self._house.showing.pages:
            for name in (page.name, page.name.partition(":")[2]):
                if plain := _plain(name):
                    names.setdefault(plain.casefold(), page.path)
        names |= {word.casefold(): PAGE_CLOCK for word in _CLOCK.values()}
        names |= {word.casefold(): PAGE_TILES for word in _TILES.values()}
        longest = sorted(names, key=len, reverse=True)
        sentences = [text.replace("{pages}", "|".join(sorted(names))) for text in _every(_SHOW)]

        async def show(given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
            said = _plain(given.text).casefold()
            where = slots.get("where", "")
            if where:
                said = said.removesuffix(_plain(where).casefold())
            path = next((names[name] for name in longest if re.search(rf"\b{re.escape(name)}\b", said)), None)
            tablets = self._there(where) if where else [tablet] if tablet else []
            if path is None:
                return reply(given.language, "no_page")
            if not tablets:
                return reply(given.language, "which_tablet")
            for one in tablets:
                await self._house.showing.show(one, path)
            return reply(given.language, "ok")

        self._pages = self._register(sentences, show)

    @callback
    def _there(self, where: str) -> list[Tablet]:
        """Return the tablets at a place that was said: a room, a tablet or a group by its name."""
        said = re.sub(r"^(der|dem|den|das|the)\s+", "", _plain(where).casefold())
        areas = {area.id for area in ar.async_get(self.hass).async_list_areas() if _plain(area.name).casefold() == said}
        groups = [ident for ident, group in self._house.groups().items() if _plain(group.title).casefold() == said]
        found = [tablet for group in groups for tablet in self._house.members(group)]
        return found or [
            tablet for tablet in self._house.tablets.values() if tablet.area_id in areas or _plain(tablet.name).casefold() == said
        ]
