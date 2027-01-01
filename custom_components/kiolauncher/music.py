# SPDX-License-Identifier: GPL-3.0-or-later
"""Music on the tablets, through the integration of Music Assistant that is there anyway. Without it nothing here acts."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback, valid_entity_id
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from yarl import URL

from .acting import context
from .const import DOMAIN, OPT_PLAYER_ROOM
from .places import inside_container, usable
from .words import word

if TYPE_CHECKING:
    from .house import House
    from .tablet import Tablet

_LOGGER = logging.getLogger(__name__)

MUSIC_ASSISTANT = "music_assistant"
OFF = "off"
_KINDS = ("radio", "playlist")
# Of each kind, as the launcher offers for its alarms.
_MOST = 100
_LOOK_EVERY = timedelta(minutes=30)
# Seconds without a sound until what was chosen is over, and until an entity that was removed has left.
_FORGET_AFTER = 15
_GONE_AFTER = 5
_SOUNDS = ("playing", "paused", "buffering")


@dataclass(frozen=True)
class Item:
    """A station or a playlist."""

    name: str
    uri: str
    kind: str | None = None


def merged(found: Iterable[list[dict[str, Any]]]) -> list[Item]:
    """Put lists together, each thing once and each name once. What comes first wins."""
    items: list[Item] = []
    uris: set[str] = set()
    names = {OFF}
    for entry in (entry for entries in found for entry in entries):
        name, uri = str(entry.get("name") or "").strip(), str(entry.get("uri") or "")
        if not name or not uri or uri in uris:
            continue
        own, number = name, 2
        while own.casefold() in names:
            own, number = f"{name} ({number})", number + 1
        uris.add(uri)
        names.add(own.casefold())
        items.append(Item(own, uri, str(entry.get("media_type") or "") or None))
    return items


class Music:
    """Knows what there is to hear, and where it plays."""

    def __init__(self, house: House) -> None:
        """Begin without a library."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self.items: list[Item] = []
        self._changed: list[CALLBACK_TYPE] = []
        # What was chosen here, by player. A song does not say which playlist it is from.
        self._chosen: dict[str, Item] = {}
        self._followed: tuple[frozenset[str], CALLBACK_TYPE] | None = None

    # What is there

    def source(self) -> ConfigEntry | None:
        """Return the entry of Music Assistant, if it works."""
        entries = self.hass.config_entries.async_entries(MUSIC_ASSISTANT)
        return next((entry for entry in entries if entry.state is ConfigEntryState.LOADED), None)

    @callback
    def players(self) -> dict[str, str]:
        """Return the players of Music Assistant with their names."""
        found = {}
        for entry in er.async_get(self.hass).entities.values():
            if entry.platform == MUSIC_ASSISTANT and entry.domain == "media_player" and not entry.disabled:
                state = self.hass.states.get(entry.entity_id)
                found[entry.entity_id] = state.name if state else entry.name or entry.original_name or entry.entity_id
        return found

    @callback
    def guess(self, name: str, area: str | None, before: Iterable[str] | None = None) -> str | None:
        """Return the player that is most likely this tablet: the one that has just appeared, or that is called like it."""
        players = self.players()
        taken = {self.player_of(tablet) for tablet in self._house.tablets.values()}
        free = [player for player in players if player not in taken]
        if before is not None and len(new := [player for player in free if player not in before]) == 1:
            return new[0]
        names = {one.casefold() for one in (name, area) if one}
        alike = [player for player in free if players[player].casefold() in names]
        return alike[0] if len(alike) == 1 else None

    @callback
    def server(self) -> str:
        """Return the address of Music Assistant, if a tablet can do something with it."""
        entry = self.source()
        host = URL(str(entry.data.get("url") or "")).host if entry else None
        return host if host and usable(host) and not inside_container(host) else word(self.hass, "music_server")

    @callback
    def player_of(self, tablet: Tablet) -> str | None:
        """Return the player of a tablet if it is one of Music Assistant. The tablet itself keeps which one it is."""
        entity_id = str(tablet.config.get("player_entity") or "")
        entry = er.async_get(self.hass).async_get(entity_id) if entity_id else None
        return entity_id if entry and entry.platform == MUSIC_ASSISTANT else None

    @callback
    def ready(self, tablet: Tablet) -> bool:
        """Return whether something can be played there now."""
        state = self.hass.states.get(self.player_of(tablet) or "")
        return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    @callback
    def start(self, entry: ConfigEntry) -> None:
        """Follow the library and the players while the house is loaded."""

        @callback
        def changed(change: ConfigEntryChange, other: ConfigEntry) -> None:
            if other.domain == MUSIC_ASSISTANT:
                entry.async_create_background_task(self.hass, self.refresh(), "kiolauncher music")

        async def again(now: datetime) -> None:
            await self.refresh()

        @callback
        def moved(event: Event[Any]) -> None:
            self.look()
            if event.data.get("action") == "remove":
                # Its state goes a moment later.
                async_call_later(self.hass, _GONE_AFTER, callback(lambda now: self.look()))

        entry.async_on_unload(async_dispatcher_connect(self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, changed))
        entry.async_on_unload(async_track_time_interval(self.hass, again, _LOOK_EVERY))
        entry.async_on_unload(self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, moved))
        entry.async_on_unload(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, moved))
        entry.async_on_unload(self._house.on_change(self.look))
        entry.async_on_unload(self._stop)
        entry.async_create_background_task(self.hass, self.refresh(), "kiolauncher music")
        self.look()

    @callback
    def _stop(self) -> None:
        if self._followed:
            self._followed[1]()
        self._followed = None

    async def refresh(self) -> None:
        """Ask Music Assistant what it has: favourites first, then the rest."""
        if (source := self.source()) is None:
            # It may only be starting again. What is known stays until it says otherwise.
            self.look()
            return
        found = []
        try:
            for favourite in (True, False):
                for kind in _KINDS:
                    asked = {"config_entry_id": source.entry_id, "media_type": kind, "limit": _MOST, "order_by": "name"}
                    answer = await self.hass.services.async_call(
                        MUSIC_ASSISTANT, "get_library", asked | ({"favorite": True} if favourite else {}),
                        blocking=True, return_response=True,
                    )
                    found.append((answer or {}).get("items") or [])
        except HomeAssistantError as err:
            _LOGGER.debug("Music Assistant did not say what it has: %s", err)
            return
        if (items := merged(found)) != self.items:
            self.items = items
            self._tell()
        self.look()

    @callback
    def on_change(self, act: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Hear that the library or what plays has changed."""
        self._changed.append(act)
        return lambda: self._changed.remove(act)

    @callback
    def _tell(self) -> None:
        for act in list(self._changed):
            act()

    @callback
    def look(self) -> None:
        """Follow the players the tablets have now, keep them in the same room, and say if one is gone."""
        players: set[str] = set()
        for tablet in self._house.tablets.values():
            self._look_for_trouble(tablet)
            if player := self.player_of(tablet):
                players.add(player)
                # Only the one somebody has chosen here: which one the tablet names is not signed.
                if tablet.entry.options.get(OPT_PLAYER_ROOM) == player:
                    self._move(player, tablet.area_id)
        wanted = frozenset(players)
        if self._followed and self._followed[0] == wanted:
            return
        self._stop()
        if wanted:
            self._followed = wanted, async_track_state_change_event(self.hass, wanted, self._on_player)
        self._tell()

    @callback
    def _move(self, player: str, area: str | None) -> None:
        """Put the player into the room of its tablet, so that "play the radio" spoken there means it."""
        devices = dr.async_get(self.hass)
        entry = er.async_get(self.hass).async_get(player)
        device = devices.async_get(entry.device_id) if entry and entry.device_id else None
        if area and device and device.area_id != area:
            devices.async_update_device(device.id, area_id=area)

    @callback
    def _look_for_trouble(self, tablet: Tablet) -> None:
        """Say that a tablet has a player Home Assistant does not know: alarms with music would only have their tone."""
        issue, player = f"no_player_{tablet.id}", str(tablet.config.get("player_entity") or "")
        known = er.async_get(self.hass).async_get(player) or self.hass.states.get(player) if player else True
        if known:
            ir.async_delete_issue(self.hass, DOMAIN, issue)
        elif self.hass.is_running:
            ir.async_create_issue(
                self.hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                translation_key="no_player",
                translation_placeholders={"name": tablet.name, "player": player if valid_entity_id(player) else "?"},
            )

    # What plays

    @callback
    def _on_player(self, event: Event[EventStateChangedData]) -> None:
        player, state = event.data["entity_id"], event.data["new_state"]
        if player in self._chosen and (state is None or state.state not in _SOUNDS):
            # It may only be about to begin, or changing over from one player to another.
            async_call_later(self.hass, _FORGET_AFTER, callback(partial(self._forget, player)))
        self._tell()

    @callback
    def _forget(self, player: str, now: datetime) -> None:
        if (state := self.hass.states.get(player)) is None or state.state not in _SOUNDS:
            self._chosen.pop(player, None)

    @callback
    def current(self, tablet: Tablet) -> str | None:
        """Return the name of what plays there, `off`, or nothing if it is something else."""
        player = self.player_of(tablet)
        if player is None or (state := self.hass.states.get(player)) is None:
            return None
        if state.state not in _SOUNDS:
            return None if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) else OFF
        # Some players say what they play, most only where the sound comes from.
        uri = state.attributes.get("media_content_id")
        if playing := next((item.name for item in self.items if item.uri == uri), None):
            return playing
        chosen = self._chosen.get(player)
        return chosen.name if chosen in self.items else None

    async def find(self, wanted: str) -> Item:
        """Return what was asked for by its name or its address."""
        wanted = wanted.strip()
        for again in (True, False):
            for item in self.items:
                if wanted == item.uri or wanted.casefold() == item.name.casefold():
                    return item
            if again:
                await self.refresh()
        if "://" in wanted:
            return Item(wanted, wanted)
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_music", translation_placeholders={"name": wanted}
        )

    async def for_alarm(self, wanted: str) -> dict[str, str] | None:
        """Return what an alarm is to wake with, or nothing for its tone."""
        if wanted.strip().casefold() in ("", OFF):
            return None
        item = await self.find(wanted)
        if (kind := item.kind or next((kind for kind in _KINDS if f"/{kind}/" in item.uri), None)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_music", translation_placeholders={"name": wanted}
            )
        return {"uri": item.uri, "type": kind, "name": item.name}

    def _need_players(self, tablets: Iterable[Tablet]) -> list[str]:
        """Return the players that can play now; the others are left out like tablets without a connection."""
        players = [player for tablet in tablets if self.ready(tablet) and (player := self.player_of(tablet))]
        if not players:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_player")
        return list(dict.fromkeys(players))

    async def _ask(self, domain: str, action: str, players: str | list[str], **fields: Any) -> None:
        await self.hass.services.async_call(domain, action, {"entity_id": players, **fields}, blocking=True, context=context())

    async def play(
        self, tablets: list[Tablet], wanted: str, *, volume: int | None = None, shuffle: bool | None = None, together: bool = True
    ) -> list[str]:
        """Play something on tablets, in time with each other where Music Assistant can do that."""
        players, item = self._need_players(tablets), await self.find(wanted)
        await self._part(players)
        if volume is not None:
            await self._ask("media_player", "volume_set", players, volume_level=volume / 100)
        for player in (leads := await self._arrange(players, together)):
            if shuffle is not None:
                await self._ask("media_player", "shuffle_set", player, shuffle=shuffle)
            kind = {"media_type": item.kind} if item.kind else {}
            await self._ask(MUSIC_ASSISTANT, "play_media", player, media_id=[item.uri], enqueue="replace", **kind)
        self._chosen |= dict.fromkeys(players, item)
        self._tell()
        _LOGGER.debug("Music plays on %d players in %d groups", len(players), len(leads))
        return players

    @callback
    def _plays(self, player: str) -> bool:
        return (state := self.hass.states.get(player)) is not None and state.state == "playing"

    @callback
    def _group(self, player: str) -> list[str]:
        """Return the players that play in time with each other, the one that leads them first."""
        state = self.hass.states.get(player)
        return list(state.attributes.get("group_members") or ()) if state else []

    async def _part(self, players: list[str]) -> None:
        """Take players out of a group with others, who go on. What is chosen for one room is meant for that room."""
        for player, group in {player: self._group(player) for player in players}.items():
            if not (others := [other for other in group if other not in players]):
                continue
            goes_on = group[0] == player and self._plays(player)
            await self._ask("media_player", "unjoin", player)
            if goes_on:
                # It led them, so the music was its own. Newer versions of Music Assistant hand it over by themselves.
                try:
                    await self._ask(MUSIC_ASSISTANT, "transfer_queue", others[0], source_player=player, auto_play=True)
                except HomeAssistantError:
                    continue
                await self._arrange(others, True)

    async def _arrange(self, players: list[str], together: bool) -> list[str]:
        """Join the players, and return those that have to be told what to play."""
        if not together:
            for player in players:
                if len(self._group(player)) > 1:
                    await self._ask("media_player", "unjoin", player)
            return players
        if len(players) < 2:
            return players
        first, *others = players
        try:
            await self._ask("media_player", "join", first, group_members=others)
        except HomeAssistantError as err:
            _LOGGER.info("The players cannot play in time with each other, so each plays for itself: %s", err)
            return players
        return [first]

    async def stop(self, tablets: list[Tablet]) -> None:
        """Be quiet."""
        players = self._need_players(tablets)
        await self._part(players)
        await self._ask("media_player", "media_stop", players)
        for player in players:
            self._chosen.pop(player, None)

    async def fetch(self, tablets: list[Tablet], source: str | None) -> None:
        """Go on here with what plays elsewhere."""
        first, *others = self._need_players(tablets)
        if source is None:
            playing = [player for player in self.players() if player != first and self._plays(player)]
            if len(playing) != 1:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="which_player")
            source = playing[0]
        if source in (first, *others):
            return
        chosen = self._chosen.get(source)
        await self._part([first, *others])
        await self._ask(MUSIC_ASSISTANT, "transfer_queue", first, source_player=source, auto_play=True)
        if chosen:
            self._chosen |= dict.fromkeys((first, *others), chosen)
        if others:
            await self._arrange([first, *others], True)
        self._tell()
