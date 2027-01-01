# SPDX-License-Identifier: GPL-3.0-or-later
"""Texts that appear on the tablets or as names. Home Assistant's own translations do not reach these places."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant


@cache
def load() -> dict[str, Any]:
    """Read the file, once. Called outside the event loop when the integration is set up."""
    made: dict[str, Any] = json.loads(Path(__file__).with_name("words.json").read_text(encoding="utf-8"))
    return made


def _in(texts: dict[str, Any], language: str) -> Any:
    return texts.get(language) or texts.get(language.partition("-")[0]) or texts["en"]


def word(hass: HomeAssistant, key: str) -> str:
    """Return a text in the language of Home Assistant, or else in English."""
    return str(_in(load()["words"], hass.config.language)[key])


def reply(language: str, key: str, **values: object) -> str:
    """Return what the voice assistant answers, in the language it was spoken to."""
    return str(_in(load()["words"], language)[key]).format(**values)


def templates(language: str) -> dict[str, dict[str, Any]]:
    """Return the messages that come along."""
    made = load()
    texts = _in(made["texts"], language)
    return {key: fields | texts[key] for key, fields in made["templates"].items()}
