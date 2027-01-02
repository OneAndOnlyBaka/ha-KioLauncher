# SPDX-License-Identifier: GPL-3.0-or-later
"""All tablets together."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from . import access, keyfile, speech
from .agenda import Agenda
from .alarms import Alarms
from .albums import Albums
from .archive import Archive
from .const import CONF_DEVICE_ID, CONF_KEY, CONF_TOPIC, CONF_USER, DOMAIN, HOUSE, HOUSE_ID, OPT_SOUND, SUB_GROUP, SUB_TEMPLATE
from .courier import Courier, Sending
from .downloads import DownloadView
from .health import Health
from .intercom import Intercom
from .leftovers import Leftovers, Unfinished
from .messages import MAX_TEXT, shorten
from .mosquitto import Certificate
from .music import Music
from .numbers import Directory
from .pages import Showing
from .profiles import Profiles
from .sentences import Sentences
from .tablet import Heard, Tablet
from .timers import Timers

_LOGGER = logging.getLogger(__name__)

# How long the text of an announcement stays, and how often one is spoken that nobody confirms.
_CARD_SECONDS = 600
_REPEAT_AFTER = 45
_REPEATS = 10


@callback
def the_house(hass: HomeAssistant) -> House:
    """Return what knows all tablets. The assistant needs it before the first entry has loaded the integration."""
    if HOUSE not in hass.data:
        hass.data[HOUSE] = House(hass)
        hass.http.register_view(DownloadView())
    return hass.data[HOUSE]


class House:
    """Knows the tablets whose entries are loaded, and what belongs to more than one of them."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin without any."""
        self.hass = hass
        self.tablets: dict[str, Tablet] = {}
        # What an assistant has made for a broker, by its flow.
        self.downloads: dict[str, Certificate] = {}
        self._ears: dict[str, list[Heard]] = {}
        self._changed: list[CALLBACK_TYPE] = []
        self.courier = Courier(self)
        self.showing = Showing(hass)
        self.intercom = Intercom(self)
        self.directory = Directory(self)
        self.alarms = Alarms(self)
        self.agenda = Agenda(self)
        self.timers = Timers(self)
        self.music = Music(self)
        self.albums = Albums(self)
        self.archive = Archive(self)
        self.profiles = Profiles(self)
        self.health = Health(self)
        self.leftovers = Leftovers(hass)
        self.unfinished = Unfinished(hass)
        # Which events of a tablet have counted already, by its id.
        self._used: Store[dict[str, dict[str, int]]] = Store(hass, 1, f"{DOMAIN}.events", private=True)
        self._events: dict[str, dict[str, int]] | None = None
        self.sentences = Sentences(self)
        # Launcher that is offered on GitHub, once somebody has looked.
        self.newest: str | None = None
        self.last_announcement: dict[str, str] | None = None

    @property
    def entry(self) -> ConfigEntry | None:
        """The entry with what is common to all tablets."""
        return self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, HOUSE_ID)

    async def users(self) -> set[str | None]:
        """Return the users tablets need, removed ones included as long as nobody has said what is to become of them."""
        return {entry.data.get(CONF_USER) for entry in self.tablet_entries()} | await self.leftovers.users()

    async def sweep(self) -> None:
        """Remove the users of assistants that a restart has ended. The first tablet has no entry to do so at the start."""
        if not (old := await self.unfinished.old()):
            return
        needed = await self.users()
        for user_id in old:
            if user_id not in needed:
                await access.remove(self.hass, user_id)
            await self.unfinished.done(user_id)

    @callback
    def tablet_entries(self) -> list[ConfigEntry]:
        """Return the entries of all tablets, loaded or not. One somebody does not want to be offered is none."""
        entries = self.hass.config_entries.async_entries(DOMAIN, include_ignore=False)
        return [entry for entry in entries if entry.unique_id != HOUSE_ID]

    def by_entry(self, entry_id: str) -> Tablet | None:
        """Return the tablet of an entry, if it is loaded."""
        return self.tablets.get(entry_id)

    def pick(self, entry_ids: Iterable[str]) -> list[Tablet]:
        """Return the loaded ones of these."""
        return [tablet for entry_id in entry_ids if (tablet := self.tablets.get(entry_id))]

    @callback
    def groups(self) -> dict[str, ConfigSubentry]:
        """Return the groups somebody has made."""
        entry = self.entry
        found = entry.subentries.items() if entry else ()
        return {subentry_id: subentry for subentry_id, subentry in found if subentry.subentry_type == SUB_GROUP}

    @callback
    def members(self, group: str) -> list[Tablet]:
        """Return the tablets of a group, or all of them for the house itself."""
        if group == HOUSE_ID:
            return list(self.tablets.values())
        subentry = self.groups().get(group)
        return self.pick(subentry.data["tablets"]) if subentry else []

    @callback
    def template(self, name: str) -> ConfigSubentry | None:
        """Return the message that was written once under this name."""
        found = self.entry.subentries.values() if self.entry else ()
        wanted = name.strip().casefold()
        return next((part for part in found if part.subentry_type == SUB_TEMPLATE and part.title.casefold() == wanted), None)

    async def announce(
        self,
        tablets: list[Tablet],
        payload: dict[str, Any],
        *,
        urgent: bool = False,
        show: bool = False,
        title: str = "",
        speakers: Iterable[str] = (),
        until_confirmed: bool = False,
        ident: str | None = None,
    ) -> dict[str, str]:
        """Speak on tablets, and on other speakers if wanted; say where it was to be heard."""
        text = str(payload.get("message") or "")
        if "url" not in payload and self.entry and (sound := self.entry.options.get(OPT_SOUND)):
            payload = payload | {"url": sound}
        sending = None
        if text and (show or until_confirmed):
            card = {"title": shorten(title, MAX_TEXT), "message": shorten(text, MAX_TEXT), "wake": payload.get("wake", True)}
            if until_confirmed:
                card["actions"] = [{"id": "ok", "label": "OK"}]
            else:
                card["timeout"] = _CARD_SECONDS
            sending = await self.courier.send(tablets, card, ident=ident, urgent=urgent, wait=until_confirmed)
        if text:
            await speech.on_speakers(self.hass, speakers, text, payload.get("language"), payload.get("engine"))
        outcome = await self.courier.announce(tablets, payload, urgent=urgent)
        self.last_announcement = outcome
        self.changed()
        if sending and sending.answer:
            self.hass.async_create_background_task(self._repeat(tablets, payload, urgent, sending), "kiolauncher announcement")
        return outcome

    async def _repeat(self, tablets: list[Tablet], payload: dict[str, Any], urgent: bool, sending: Sending) -> None:
        """Speak again until somebody touches OK."""
        assert sending.answer is not None
        for _ in range(_REPEATS):
            done, _pending = await asyncio.wait({sending.answer}, timeout=_REPEAT_AFTER)
            if done:
                return
            await self.courier.announce(tablets, payload, urgent=urgent)

    async def tablet_of(self, entry: ConfigEntry) -> Tablet:
        """Return the tablet of an entry, which remembers what it has reported before."""
        if self._events is None:
            read = await self._used.async_load()
            self._events = self._events or read or {}
        events = self._events

        @callback
        def keep() -> None:
            self._used.async_delay_save(lambda: events, 1)

        return Tablet(self.hass, entry, used=events.setdefault(entry.data[CONF_DEVICE_ID], {}), on_used=keep)

    async def add(self, tablet: Tablet) -> None:
        """Take up a tablet whose entry is being loaded."""
        self.tablets[tablet.entry.entry_id] = tablet
        for event in self._ears:
            self._pass_on(tablet, event)
        tablet.entry.async_on_unload(tablet.on_change(self.changed))
        # Also if the rest of the loading fails.
        tablet.entry.async_on_unload(partial(self.remove, tablet))
        await self.update_key_file()
        self.changed()

    @callback
    def remove(self, tablet: Tablet) -> None:
        """Forget a tablet whose entry is unloaded."""
        self.agenda.forget(tablet)
        self.tablets.pop(tablet.entry.entry_id, None)
        self.changed()

    @callback
    def listen(self, event: str, ear: Heard) -> CALLBACK_TYPE:
        """Hear of an event of any tablet, now or later."""
        if event not in self._ears:
            self._ears[event] = []
            for tablet in self.tablets.values():
                self._pass_on(tablet, event)
        self._ears[event].append(ear)
        return lambda: self._ears[event].remove(ear)

    @callback
    def _pass_on(self, tablet: Tablet, event: str) -> None:
        def ear(of: Tablet, fields: dict) -> None:
            for other in list(self._ears[event]):
                other(of, fields)

        tablet.entry.async_on_unload(tablet.listen(event, ear))

    @callback
    def on_change(self, act: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Hear that something about the tablets has changed."""
        self._changed.append(act)
        return lambda: self._changed.remove(act)

    @callback
    def changed(self) -> None:
        """Tell those who show something about all of them."""
        for act in list(self._changed):
            act()

    async def update_key_file(self, gone: str | None = None, *, empty: bool = False) -> None:
        """Keep the keys of all tablets in the file the templates sign with."""
        wanted = {entry.data[CONF_TOPIC]: entry.data[CONF_KEY] for entry in self.tablet_entries()}
        wanted.pop(gone, None)
        # One that cannot stand in the file must not keep the others out of it.
        for topic in [topic for topic in wanted if not keyfile.is_base(topic)]:
            _LOGGER.warning("The topic of a tablet has signs the file for signing cannot have; its entities cannot sign")
            del wanted[topic]
        try:
            changed = await self.hass.async_add_executor_job(
                partial(keyfile.update, Path(self.hass.config.config_dir), wanted, {gone} if gone else set(), empty=empty)
            )
        except keyfile.UnknownFile, OSError:
            _LOGGER.exception("The file for signing could not be brought up to date")
            ir.async_create_issue(
                self.hass, DOMAIN, "key_file", is_fixable=False, severity=ir.IssueSeverity.ERROR,
                translation_key="key_file", translation_placeholders={"path": f"custom_templates/{keyfile.NAME}"},
            )
            return
        ir.async_delete_issue(self.hass, DOMAIN, "key_file")
        if changed:
            await self.hass.services.async_call("homeassistant", "reload_custom_templates", blocking=True)
