# SPDX-License-Identifier: GPL-3.0-or-later
"""Asks GitHub once a day whether there is a new launcher. It is installed at the tablet, not from here."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .const import REPOSITORY

if TYPE_CHECKING:
    from .house import House

_LOGGER = logging.getLogger(__name__)
_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
_VERSION = re.compile(r"v?(\d+\.\d+\.\d+)")


async def newest(hass: HomeAssistant) -> str | None:
    """Return the version of the newest release, or None if nobody can be asked."""
    try:
        async with async_get_clientsession(hass).get(_URL, timeout=aiohttp.ClientTimeout(total=20)) as response:
            if response.status != 200:
                return None
            found = _VERSION.fullmatch(str((await response.json()).get("tag_name")))
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    return found[1] if found else None


def watch(hass: HomeAssistant, entry: ConfigEntry, house: House) -> None:
    """Look now and then once a day."""

    async def look(now: datetime | None = None) -> None:
        if found := await newest(hass):
            house.newest = found
            house.changed()

    entry.async_create_background_task(hass, look(), "kiolauncher release")
    entry.async_on_unload(async_track_time_interval(hass, look, timedelta(days=1)))
