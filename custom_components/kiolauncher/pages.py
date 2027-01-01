# SPDX-License-Identifier: GPL-3.0-or-later
"""The dashboards of Home Assistant and their views, by name, and showing them on a tablet."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

from .const import PAGE_CLOCK, PAGE_TILES
from .tablet import Tablet

_DEFAULT = "lovelace"
# A tablet opens a page within this time; what it reports before is still the page of before.
_SETTLE = 5


@dataclass(frozen=True)
class Page:
    """A view of a dashboard."""

    name: str
    path: str
    # Other ways the browser may write the address of the same view.
    also: tuple[str, ...] = ()


def views(title: str, dashboard: str, config: dict[str, Any] | None) -> list[Page]:
    """Return the pages of one dashboard. One that Home Assistant puts together itself has only one."""
    found = (config or {}).get("views")
    base = f"/{dashboard}"
    if not isinstance(found, list) or len(found) < 2:
        first = found[0] if isinstance(found, list) and found and isinstance(found[0], dict) else {}
        return [Page(title, base, (f"{base}/0", *((f"{base}/{first['path']}",) if first.get("path") else ())))]
    pages = []
    for number, view in enumerate(found):
        if not isinstance(view, dict) or view.get("subview"):
            continue
        path = f"{base}/{view.get('path') or number}"
        name = str(view.get("title") or view.get("path") or number + 1)
        also = (f"{base}/{number}", *((base,) if number == 0 else ()))
        pages.append(Page(f"{title}: {name}", path, also))
    return pages


async def dashboards(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Return path and title of every dashboard; the path is empty for the one Home Assistant opens itself."""
    found = [("", "Home Assistant")]
    if (data := hass.data.get(LOVELACE_DATA)) is None:
        return found
    for path, dashboard in data.dashboards.items():
        if path is not None:
            title = (dashboard.config or {}).get("title") or path
            found.append((path, str(title)))
    return found


async def all_pages(hass: HomeAssistant) -> list[Page]:
    """Return every view of every dashboard, each with a name of its own."""
    if (data := hass.data.get(LOVELACE_DATA)) is None:
        return []
    pages: list[Page] = []
    for path, dashboard in data.dashboards.items():
        if path is None and _DEFAULT in data.dashboards:
            continue
        try:
            config = await dashboard.async_load(False)
        except HomeAssistantError:
            config = None
        if path is None and config is None:
            continue
        title = (dashboard.config or {}).get("title") if path else "Home Assistant"
        pages += views(str(title or path), path or _DEFAULT, config)
    names: set[str] = {PAGE_CLOCK, PAGE_TILES}
    unique = []
    for page in pages:
        name = page.name if page.name not in names else f"{page.name} ({page.path})"
        names.add(name)
        unique.append(Page(name, page.path, page.also))
    return unique


class Showing:
    """Puts pages on tablets and takes them away again after a while."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin with nothing shown."""
        self._hass = hass
        self.pages: list[Page] = []
        self._changed: list[Callable[[], None]] = []
        self._back: dict[Tablet, CALLBACK_TYPE] = {}

    async def refresh(self) -> None:
        """Read the dashboards anew."""
        pages = await all_pages(self._hass)
        if pages != self.pages:
            self.pages = pages
            for act in list(self._changed):
                act()

    @callback
    def on_change(self, act: Callable[[], None]) -> CALLBACK_TYPE:
        """Hear that there are other pages."""
        self._changed.append(act)
        return lambda: self._changed.remove(act)

    def current(self, tablet: Tablet) -> str | None:
        """Return the name of what a tablet shows, or None if it is no page."""
        shown = tablet.states.get("page")
        if shown in (PAGE_CLOCK, PAGE_TILES):
            return shown
        if shown != "dashboard" or not (path := tablet.states.get("dashboard_view", "").rstrip("/")):
            return None
        return next((page.name for page in self.pages if path == page.path), None) or next(
            (page.name for page in self.pages if path in page.also), None
        )

    def path_of(self, wanted: str) -> str:
        """Return `clock`, `apps` or the path of what was asked for by its name or its path."""
        wanted = wanted.strip()
        # The select calls them "Clock" and "Tiles", the launcher `clock` and `apps`.
        if own := {"clock": PAGE_CLOCK, "tiles": PAGE_TILES, "apps": PAGE_TILES}.get(wanted.casefold()):
            return own
        for page in self.pages:
            if wanted.casefold() == page.name.casefold():
                return page.path
        if wanted.startswith("/"):
            return wanted
        raise KeyError(wanted)

    async def show(self, tablet: Tablet, wanted: str, during: timedelta | None = None) -> None:
        """Show a page, and if a time is given, what was there before after it."""
        path = self.path_of(wanted)
        if stop := self._back.pop(tablet, None):
            stop()
        await tablet.send("set/show", path if path in (PAGE_CLOCK, PAGE_TILES) else {"page": "dashboard", "path": path})
        if not during:
            return
        seen: list[tuple[str | None, str | None]] = []

        def now_shown() -> tuple[str | None, str | None]:
            return tablet.states.get("page"), tablet.states.get("dashboard_view")

        @callback
        def remember(_: datetime) -> None:
            seen.append(now_shown())

        async def back(_: datetime) -> None:
            self._back.pop(tablet, None)
            # Somebody has gone on to something else meanwhile: that is theirs.
            if not seen or seen[0] == now_shown():
                await tablet.send("set/show", "back")

        span = during.total_seconds()
        stops = [async_call_later(self._hass, span, back)]
        if span > _SETTLE:
            stops.append(async_call_later(self._hass, _SETTLE, remember))
        self._back[tablet] = lambda: [stop() for stop in stops]
