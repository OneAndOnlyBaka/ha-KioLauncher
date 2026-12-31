# SPDX-License-Identifier: GPL-3.0-or-later
"""The dashboards of Home Assistant and their views, by name."""

from __future__ import annotations

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant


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
