# SPDX-License-Identifier: GPL-3.0-or-later
"""Speaks on speakers that are no tablets, with the voice Home Assistant has anyway."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import suppress

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)


def _voice(hass: HomeAssistant) -> str | None:
    """Return the speech engine of the voice assistant, or any."""
    # Loaded only where it is in use: it brings a lot along that a small installation does not have.
    from homeassistant.components import tts

    if "assist_pipeline" in hass.config.components:
        from homeassistant.components import assist_pipeline

        with suppress(HomeAssistantError, KeyError):
            if engine := assist_pipeline.async_get_pipeline(hass).tts_engine:
                return engine
    return tts.async_default_engine(hass)


async def on_speakers(
    hass: HomeAssistant, speakers: Iterable[str], text: str, language: str | None = None, engine: str | None = None
) -> None:
    """Speak on media players."""
    if not (speakers := list(speakers)):
        return
    if "tts" not in hass.config.components or (engine := engine or _voice(hass)) is None:
        _LOGGER.warning("There is no voice in Home Assistant, so nothing was spoken on other speakers")
        return
    from homeassistant.components import tts

    data = {
        "entity_id": speakers,
        "media_content_id": tts.generate_media_source_id(hass, text, engine=engine, language=language),
        "media_content_type": "music",
        "announce": True,
    }
    await hass.services.async_call("media_player", "play_media", data)
