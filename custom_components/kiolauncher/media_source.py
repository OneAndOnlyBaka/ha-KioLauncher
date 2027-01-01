# SPDX-License-Identifier: GPL-3.0-or-later
"""The albums among Home Assistant's media, where the tablets look for their photos."""

from __future__ import annotations

from typing import override

from homeassistant.components.media_player import BrowseError, MediaClass, MediaType
from homeassistant.components.media_source import BrowseMediaSource, MediaSource, MediaSourceItem, PlayMedia, Unresolvable
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .house import the_house


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Return the source."""
    return AlbumSource(hass)


def _folder(identifier: str | None, title: str, children: list[BrowseMediaSource] | None = None) -> BrowseMediaSource:
    made = BrowseMediaSource(
        domain=DOMAIN, identifier=identifier, media_class=MediaClass.DIRECTORY, media_content_type=MediaType.ALBUM,
        title=title, can_play=False, can_expand=True, children_media_class=MediaClass.DIRECTORY,
    )
    made.children = children
    return made


class AlbumSource(MediaSource):
    """Shows albums as folders that hold the folders they are made of. Nothing is served from here itself."""

    name = "KioLauncher"

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin."""
        super().__init__(DOMAIN)
        self._albums = the_house(hass).albums

    @override
    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Refuse: every picture has the address of the source it is from."""
        raise Unresolvable("An album is not a picture")

    @override
    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Open the list of albums, an album, or the album of a tablet."""
        kind, _, name = (item.identifier or "").partition("/")
        albums = self._albums.parts()
        if not kind:
            return _folder(None, self.name, [_folder(f"album/{ident}", album.title) for ident, album in albums.items()])
        if kind == "tablet":
            # Without an album there is nothing to see, which is no error: it may be given one tomorrow.
            album = self._albums.of_device(name)
        elif kind != "album" or (album := albums.get(name)) is None:
            raise BrowseError("There is no such album")
        return _folder(item.identifier, album.title if album else self.name, [
            BrowseMediaSource(
                domain=domain, identifier=identifier or None, media_class=MediaClass.DIRECTORY,
                media_content_type=MediaType.ALBUM, title=source["title"], can_play=False, can_expand=True,
            )
            for source in (album.data["sources"] if album else ())
            for domain, _, identifier in [source["id"].removeprefix("media-source://").partition("/")]
        ])
