# SPDX-License-Identifier: GPL-3.0-or-later
"""The settings of a tablet that may be kept here and given to another one.

A tablet reports its settings without a signature, so somebody at the broker could make some up. What would do harm then is
not in this list: what opens microphone or camera or works while locked, whom it calls, and where it or its token goes.
"""

from __future__ import annotations

from typing import Any

from yarl import URL

GROUPS: dict[str, tuple[str, ...]] = {
    "tiles": ("tiles", "icon_pack"),
    "look": ("color_theme", "accent_color", "background", "background_dim", "background_blur", "hide_status_bar", "show_battery"),
    "clock": (
        "rest_display", "rest_dashboard_url", "idle_seconds", "clock_style", "clock_color", "forest_color", "clock_show_title",
        "weather_entity", "photo_seconds", "photo_captions",
    ),
    "night": ("night_schedule", "night_start", "night_end", "night_brightness", "night_clock_style", "night_clock_color"),
    "display": (
        "screen_timeout_seconds", "idle_dim_seconds", "idle_dim_brightness", "auto_brightness", "auto_brightness_min",
        "auto_brightness_max", "proximity_wake",
    ),
}
# Belongs to one tablet alone.
_OWN = (
    "mode", "clock_lines", "hidden_entities", "home_after_lock", "timers_on_lock", "pause_video_on_leave", "player_entity",
    "player_autostart", "assist_pipeline", "assist_echo_cancel", "motion_sensitivity", "motion_wake",
)
KEPT = frozenset(_OWN).union(*GROUPS.values())
# Addresses the tablet opens or fetches a picture from.
_ADDRESSES = ("background", "rest_dashboard_url")


def origin(address: str | None) -> str | None:
    """Return scheme, host and port of an address."""
    try:
        return str(URL(address or "").origin())
    except ValueError:
        return None


def kept(config: dict[str, Any]) -> dict[str, Any]:
    """Return what may be kept. An address may have a password in it, and then it is left out."""
    found = {name: value for name, value in config.items() if name in KEPT}
    return {name: value for name, value in found.items() if name not in _ADDRESSES or "@" not in str(value)}


def only_from(ours: str | None, settings: dict[str, Any]) -> dict[str, Any]:
    """Leave out what leads to another server than Home Assistant."""
    here = origin(ours)
    return {
        name: value for name, value in settings.items()
        if name not in _ADDRESSES or "://" not in str(value) or (here is not None and origin(str(value)) == here)
    }
