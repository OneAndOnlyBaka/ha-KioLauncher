# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the voice for an announcement, and speaks on speakers that are no tablets."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import suppress
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.language import matches

from .acting import context
from .messages import Unfit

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


def settle(hass: HomeAssistant, payload: dict[str, Any]) -> dict[str, Any]:
    """Name a wanted language the way the voice does: one says "de", another "de_DE", and neither takes the other."""
    language = payload.get("language")
    if not language or "tts" not in hass.config.components or (engine := payload.get("engine") or _voice(hass)) is None:
        return payload
    from homeassistant.components.tts.helper import get_engine_instance

    if (voice := get_engine_instance(hass, engine)) is None:
        return payload
    if not (found := matches(language, voice.supported_languages, country=hass.config.country)):
        raise Unfit("no_language", language=language, voice=engine)
    # The engine belongs to it, or a tablet would look for the language at the voice of its own assistant.
    return payload | {"language": found[0], "engine": engine}


async def on_speakers(
    hass: HomeAssistant, speakers: Iterable[str], text: str, language: str | None = None, engine: str | None = None
) -> bool:
    """Speak on media players; return whether there was a voice for it."""
    if not (speakers := list(speakers)):
        return False
    if "tts" not in hass.config.components or (engine := engine or _voice(hass)) is None:
        _LOGGER.warning("There is no voice in Home Assistant, so nothing was spoken on other speakers")
        return False
    from homeassistant.components import tts

    with suppress(Unfit):
        language = settle(hass, {"language": language, "engine": engine}).get("language")
    data = {
        "entity_id": speakers,
        "media_content_id": tts.generate_media_source_id(hass, text, engine=engine, language=language),
        "media_content_type": "music",
        "announce": True,
    }
    await hass.services.async_call("media_player", "play_media", data, context=context())
    return True
