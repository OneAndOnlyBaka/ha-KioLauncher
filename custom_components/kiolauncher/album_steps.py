# SPDX-License-Identifier: GPL-3.0-or-later
"""The assistant for an album: whose it is, where the photos lie, and a look at them."""

from __future__ import annotations

from functools import partial
from html import escape
from typing import Any

import probatio as vol
from homeassistant.config_entries import SOURCE_RECONFIGURE, SubentryFlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector as sel

from .albums import LOCAL, NoFolder, is_lost_with_the_container, suggested_path, take_folder
from .const import DOMAIN
from .house import the_house
from .parts import TEXT, Part
from .words import reply

_HERE = "here"
_UP = "up"
# What never has pictures, and the albums themselves.
_NOTHING_TO_SEE = tuple(f"media-source://{name}" for name in ("tts", "radio_browser", DOMAIN))


class AlbumFlow(Part):
    """An album for the clock with the photos."""

    def __init__(self) -> None:
        """Begin with an empty one."""
        self._name = ""
        self._tablets_of: list[str] = []
        self._later = True
        self._sources: list[dict[str, str]] = []
        # The folders somebody has opened while choosing one.
        self._way: list[tuple[str, str]] = []
        self._titles: dict[str, str] = {}
        self._lost = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for a name and the tablets."""
        if "media_source" not in self.hass.config.components:
            return self.async_abort(reason="no_media")
        if user_input is None:
            self._name = reply(self.hass.config.language, "photos")
            self._tablets_of = [entry.entry_id for entry in the_house(self.hass).tablet_entries()]
        return await self._ask("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change them."""
        if user_input is None:
            old = self._get_reconfigure_subentry()
            self._name, self._later = old.title, old.data["later"]
            self._tablets_of = the_house(self.hass).albums.tablets_of(old.subentry_id)
            self._sources = [dict(source) for source in old.data["sources"]]
        return await self._ask("reconfigure", user_input)

    async def _ask(self, step: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._name, self._tablets_of, self._later = user_input["name"].strip(), user_input["tablets"], user_input["later"]
            if not self._name:
                errors["name"] = "no_name"
            elif self._is_taken(self._name):
                errors["name"] = "name_taken"
            else:
                return await self.async_step_sources()
        schema = vol.Schema(
            {
                vol.Required("name", default=self._name): TEXT,
                vol.Required("tablets", default=self._tablets_of): self._tablets(groups=False),
                vol.Required("later", default=self._later): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    async def async_step_sources(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show where the photos come from so far, to add more."""
        options = [*(["preview"] if self._sources else []), "folder", "media", *(["leave_out"] if self._sources else [])]
        names = "\n".join(f"- {source['title']}" for source in self._sources) or "–"
        return self.async_show_menu(step_id="sources", menu_options=options, description_placeholders={"sources": names})

    def _add(self, ident: str, title: str) -> None:
        if all(source["id"] != ident for source in self._sources):
            self._sources.append({"id": ident, "title": title})

    # A folder on the computer of Home Assistant

    async def async_step_folder(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for a folder, and make it if it is not there."""
        errors: dict[str, str] = {}
        places = self.hass.config.media_dirs
        path = suggested_path(self.hass, self._name)
        if user_input is not None:
            path = user_input["path"].strip().rstrip("/") or "/"
            try:
                ident = await self.hass.async_add_executor_job(take_folder, places, path)
            except NoFolder as err:
                errors["path"] = err.key
            else:
                self._lost |= await self.hass.async_add_executor_job(is_lost_with_the_container, path)
                self._add(ident, path.rpartition("/")[2] or path)
                return await self.async_step_sources()
        # All of it, for a new list takes the place of the old one.
        allowed = places | {"photos": path if errors else "/path/to/photos"}
        lines = ["homeassistant:", "  media_dirs:", *(f"    {name}: {place}" for name, place in allowed.items())]
        return self.async_show_form(
            step_id="folder", data_schema=vol.Schema({vol.Required("path", default=path): TEXT}), errors=errors,
            description_placeholders={
                "allowed": ", ".join(f"`{place}`" for place in places.values()) or "–",
                "lines": "\n".join(lines),
            },
        )

    # A folder or album of anything that shows its pictures among the media

    async def async_step_media(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Walk through the media until somebody takes a folder."""
        from homeassistant.components import media_source

        if user_input is not None:
            chosen = user_input["folder"]
            if chosen == _HERE:
                self._add(*self._way[-1])
                self._way = []
                return await self.async_step_sources()
            if chosen == _UP:
                self._way.pop()
            else:
                self._way.append((chosen, self._titles.get(chosen, chosen)))
        errors: dict[str, str] = {}
        try:
            page = await media_source.async_browse_media(self.hass, self._way[-1][0] if self._way else None)
        except HomeAssistantError:
            # Gone, or its service does not answer.
            errors["folder"] = "not_opened"
            page = None
        self._titles = {
            item.media_content_id: item.title for item in (page.children if page else None) or ()
            if item.can_expand and not item.media_content_id.startswith(_NOTHING_TO_SEE)
        }
        language = self.hass.config.language
        first = [(_HERE, reply(language, "this_folder"))] if self._way and page else []
        first += [(_UP, reply(language, "folder_up"))] if self._way else []
        options = [sel.SelectOptionDict(value=value, label=label) for value, label in (*first, *self._titles.items())]
        if not options:
            return self.async_abort(reason="no_media")
        folders = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(
            step_id="media", data_schema=vol.Schema({vol.Required("folder"): folders}), errors=errors,
            description_placeholders={"where": " / ".join(title for _, title in self._way) or "–"},
        )

    async def async_step_leave_out(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Take a folder out of the album. The photos in it stay where they are."""
        if user_input is not None:
            self._sources = [source for source in self._sources if source["id"] not in user_input["folders"]]
            return await self.async_step_sources()
        options = [sel.SelectOptionDict(value=source["id"], label=source["title"]) for source in self._sources]
        folders = sel.SelectSelector(sel.SelectSelectorConfig(options=options, multiple=True, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="leave_out", data_schema=vol.Schema({vol.Required("folders", default=[]): folders}))

    async def async_step_preview(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show what the tablets would show, and store it."""
        house = the_house(self.hass)
        albums = house.albums
        if user_input is not None:
            known = [other.entry_id for other in house.tablet_entries()]
            data = {"tablets": self._tablets_of, "later": self._later, "known": known, "sources": self._sources}
            own = self._get_reconfigure_subentry().subentry_id if self.source == SOURCE_RECONFIGURE else None
            albums.give(own, self._tablets_of, self._later)
            return self._store(self._name, data)
        found = await albums.look([source["id"] for source in self._sources])
        say = partial(reply, self.hass.config.language)
        notes = [say("photos_many" if found.more else "photos_found", number=found.photos)]
        if found.shut:
            notes.append(say("photos_shut", number=found.shut))
        if self._lost:
            notes.append(say("photos_lost"))
        if missing := albums.not_told(self._tablets_of):
            notes.append(say("photos_not_told", names=", ".join(missing)))
        if upload := next((source["id"] for source in self._sources if source["id"].startswith(LOCAL)), None):
            drive, _, path = upload.removeprefix(LOCAL).partition("/")
            # With one folder for media Home Assistant shows at once what is in it.
            steps = [*([drive] if len(self.hass.config.media_dirs) > 1 else []), *filter(None, path.split("/"))]
            notes.append(say("photos_upload", path=" → ".join(steps) or "–"))
        pictures = " ".join(f'<img src="{escape(address)}" height="90">' for address in await albums.addresses(found.first))
        return self.async_show_form(
            step_id="preview", data_schema=vol.Schema({}), last_step=True,
            description_placeholders={"notes": "\n\n".join(notes), "pictures": pictures},
        )
