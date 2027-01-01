# SPDX-License-Identifier: GPL-3.0-or-later
"""Photos for the clock: which album a tablet shows, and what is in it.

A tablet is told once, on its setup page, to look at an address here that is its own. What it finds there is decided in
Home Assistant, by administrators only. Nothing of this goes over MQTT. The pictures stay where they are; an album only
says where that is.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import raise_if_invalid_path
from homeassistant.util.package import is_docker_env

from .const import CONF_PHOTOS, DOMAIN, SUB_ALBUM

if TYPE_CHECKING:
    from homeassistant.components.media_player import BrowseMedia

    from .house import House

LOCAL = "media-source://media_source/"
# The address of a tablet's own album. It names the tablet and not the album, so it never has to be changed there.
TABLET = f"media-source://{DOMAIN}/tablet/"
# As far as somebody waits for a preview. The tablet itself looks further.
_MOST_FOLDERS = 50
_MOST_PHOTOS = 5_000
_LOOK = 20
_SHOWN = 4


class NoFolder(Exception):
    """A folder that cannot be used; the key is the reason in the translations."""

    def __init__(self, key: str) -> None:
        """Keep the reason."""
        super().__init__(key)
        self.key = key


@dataclass
class Found:
    """What a look into an album has found."""

    photos: int = 0
    first: list[str] = field(default_factory=list)
    # Not everything was looked at.
    more: bool = False
    # Folders that could not be opened.
    shut: int = 0


def is_photo(item: BrowseMedia) -> bool:
    """Return whether the launcher would show it; it goes by the same signs."""
    kind = item.media_content_type or ""
    if item.can_expand or kind.startswith("image/svg"):
        return False
    return item.media_class == "image" or kind.startswith("image/")


def suggested_path(hass: HomeAssistant, name: str) -> str:
    """Return where a folder of our own would be."""
    places = hass.config.media_dirs
    base = places.get("local") or next(iter(places.values()), "/media")
    clean = "".join(one if one.isalnum() or one in " -_" else "_" for one in name).strip(" .") or "photos"
    return str(PurePosixPath(base) / DOMAIN / clean)


def take_folder(places: dict[str, str], path: str) -> str:
    """Make a folder if it is not there and return its address among the media. Runs in a thread of its own."""
    try:
        raise_if_invalid_path(path)
    except ValueError as err:
        raise NoFolder("path_form") from err
    wanted = Path(path)
    if not wanted.is_absolute():
        raise NoFolder("path_form")
    for name, base in places.items():
        if not wanted.is_relative_to(base):
            continue
        # Home Assistant's own folder may not be there yet. Any other is a drive that is not connected.
        if name != "local" and not Path(base).is_dir():
            raise NoFolder("path_missing")
        try:
            # A link could lead out of what Home Assistant was allowed to show.
            if not wanted.resolve().is_relative_to(Path(base).resolve()):
                raise NoFolder("path_outside")
            wanted.mkdir(parents=True, exist_ok=True)
            os.listdir(wanted)
        except OSError as err:
            raise NoFolder("path_closed") from err
        below = wanted.relative_to(base).as_posix()
        return f"{LOCAL}{name}" + ("" if below == "." else f"/{below}")
    raise NoFolder("path_outside")


def is_lost_with_the_container(path: str) -> bool:
    """Return whether a folder is inside a container only, and gone with its next version."""
    return is_docker_env() and not any(os.path.ismount(place) for place in (path, *map(str, Path(path).parents)) if place != "/")


class Albums:
    """Knows which album belongs to which tablet."""

    def __init__(self, house: House) -> None:
        """Begin."""
        self.hass = house.hass
        self._house = house

    @callback
    def parts(self) -> dict[str, ConfigSubentry]:
        """Return the albums."""
        entry = self._house.entry
        return {ident: part for ident, part in (entry.subentries if entry else {}).items() if part.subentry_type == SUB_ALBUM}

    @callback
    def of(self, entry_id: str) -> ConfigSubentry | None:
        """Return the album of a tablet: the one it was given, or the one for tablets that were added later."""
        albums = list(self.parts().values())
        given = next((album for album in albums if entry_id in album.data["tablets"]), None)
        return given or next((album for album in albums if album.data["later"] and entry_id not in album.data["known"]), None)

    @callback
    def of_device(self, device_id: str) -> ConfigSubentry | None:
        """Return the album of the tablet with this id."""
        entries = self._house.tablet_entries()
        entry = next((entry for entry in entries if entry.data["device_id"] == device_id), None)
        return self.of(entry.entry_id) if entry else None

    @callback
    def tablets_of(self, album: str) -> list[str]:
        """Return the entries of the tablets that show an album."""
        shown = ((entry.entry_id, self.of(entry.entry_id)) for entry in self._house.tablet_entries())
        return [entry_id for entry_id, part in shown if part and part.subentry_id == album]

    @callback
    def give(self, album: str | None, tablets: list[str], later: bool) -> None:
        """Take tablets out of the other albums, for each shows one. Only one is for those that are added later."""
        entry = self._house.entry
        assert entry is not None
        # All is looked up before anything is changed: taking a tablet out of one could bring it under another.
        shown = {ident: self.tablets_of(ident) for ident in self.parts()}
        known = [other.entry_id for other in self._house.tablet_entries()]
        for ident, other in self.parts().items():
            if ident == album:
                continue
            new = {"tablets": [one for one in shown[ident] if one not in tablets], "known": known}
            if later:
                new["later"] = False
            if (data := {**other.data, **new}) != other.data:
                self.hass.config_entries.async_update_subentry(entry, other, data=data)

    @callback
    def not_told(self, tablets: list[str]) -> list[str]:
        """Return the names of tablets that were never told to take their photos from here."""
        return [
            entry.title for entry in self._house.tablet_entries() if entry.entry_id in tablets and not entry.data.get(CONF_PHOTOS)
        ]

    async def look(self, sources: list[str]) -> Found:
        """Count the photos and name the first ones."""
        from homeassistant.components import media_source

        # Somebody may choose a folder and another one inside it.
        found, waiting, seen = Found(), list(sources), set[str]()
        try:
            async with asyncio.timeout(_LOOK):
                while waiting:
                    if (folder := waiting.pop(0)) in seen:
                        continue
                    if len(seen) >= _MOST_FOLDERS or found.photos >= _MOST_PHOTOS:
                        found.more = True
                        break
                    seen.add(folder)
                    try:
                        page = await media_source.async_browse_media(self.hass, folder)
                    except HomeAssistantError:
                        found.shut += 1
                        continue
                    for item in page.children or ():
                        if item.can_expand:
                            waiting.append(item.media_content_id)
                        elif is_photo(item):
                            found.photos += 1
                            if len(found.first) < _SHOWN:
                                found.first.append(item.media_content_id)
        except TimeoutError:
            found.more = True
        return found

    async def addresses(self, photos: list[str]) -> list[str]:
        """Return where a browser that is signed in can see these, for a few hours."""
        from homeassistant.components import media_source
        from homeassistant.components.media_player import async_process_play_media_url

        made = []
        for photo in photos:
            try:
                played = await media_source.async_resolve_media(self.hass, photo, None)
            except HomeAssistantError:
                continue
            made.append(async_process_play_media_url(self.hass, played.url, allow_relative_url=True))
        return made
