# SPDX-License-Identifier: GPL-3.0-or-later
"""The report somebody can attach when they ask for help.

Only what is listed here gets in, so that nothing new slips through: no keys, accounts, addresses, names, numbers or texts.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_BROKER,
    CONF_DEVICE_ID,
    CONF_PHOTOS,
    CONF_PLAIN,
    CONF_ROLE,
    DOMAIN,
    HOUSE_ID,
    OPT_CALENDAR,
    OPT_INTERCOM,
    OPT_QUIET,
    OPT_VOICE,
)
from .house import the_house
from .tablet import Tablet

_STATES = (
    "accessibility", "alarms_paused_until", "assist_state", "audio_playing", "battery", "battery_health", "battery_temperature",
    "call", "charging", "clock_style", "display", "intercom", "last_boot", "lock", "memory_free", "mode", "night_mode", "phone",
    "power_source", "storage_free", "timers_active", "version", "volume_alarm", "volume_media", "wifi_signal",
)
# Of these only whether there is anything.
_FILLED = (
    "accent_color", "assist_pipeline", "background", "clock_lines", "dashboard_url", "ha_url", "icon_pack", "player_entity",
    "rest_dashboard_url", "sip_door_buttons", "sip_door_number", "sip_more_doors", "sip_targets", "tiles", "weather_entity",
)


def _modes(rules: dict[str, Any] | None) -> dict[str, Any]:
    """Return how something is chosen, without the name of what decides it."""
    return {
        name: rule.get("mode") if isinstance(rule, dict) else rule
        for name, rule in (rules or {}).items() if isinstance(rule, (bool, dict))
    }


def _calendar(rule: dict[str, Any] | None) -> dict[str, Any]:
    """Return how the appointments are shown, without calendars and words: of these only how many."""
    rule = rule or {}
    plain = {key: rule[key] for key in ("lines", "days", "titles", "kind", "remind", "about", "before", "evening") if key in rule}
    return plain | {key: len(rule[key]) for key in ("calendars", "only", "never", "important") if key in rule}


def _settings(config: dict[str, Any]) -> dict[str, Any]:
    plain = {name: value for name, value in config.items() if isinstance(value, (bool, int)) and name not in _FILLED}
    return plain | {name: bool(config[name]) for name in _FILLED if name in config}


def _tablet(hass: HomeAssistant, entry: ConfigEntry, tablet: Tablet | None) -> dict[str, Any]:
    data, options = entry.data, entry.options
    issues = ir.async_get(hass).issues
    found: dict[str, Any] = {
        "state": entry.state.value,
        "own_topic": data["topic"] != f"kiolauncher/{data[CONF_DEVICE_ID]}",
        "encrypted_broker": bool(data.get(CONF_BROKER)),
        "exceptions": data.get(CONF_PLAIN),
        "photos": data.get(CONF_PHOTOS),
        "role": options.get(CONF_ROLE),
        "quiet": (options.get(OPT_QUIET) or {}).get("mode"),
        "calendar": _calendar(options.get(OPT_CALENDAR)),
        "intercom": _modes(options.get(OPT_INTERCOM)),
        "voice": _modes(options.get(OPT_VOICE)),
        "issues": sorted(
            ident.removesuffix(f"_{data[CONF_DEVICE_ID]}") for domain, ident in issues
            if domain == DOMAIN and ident.endswith(data[CONF_DEVICE_ID])
        ),
    }
    if tablet is None:
        return found
    return found | {
        "online": tablet.online,
        "in_a_room": tablet.area_id is not None,
        "key_fits": tablet.key_fits,
        "signs": tablet.signs,
        "clock_gap_ms": tablet.clock_gap,
        "states": {name: tablet.states[name] for name in _STATES if name in tablet.states},
        "settings": _settings(tablet.config),
        "alarms": len(tablet.alarms or ()),
        "timers": len(tablet.timers or ()),
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return the report about a tablet, or about all of them."""
    house = the_house(hass)
    if entry.unique_id != HOUSE_ID:
        return _tablet(hass, entry, house.by_entry(entry.entry_id))
    return {
        "parts": dict(Counter(part.subentry_type for part in entry.subentries.values())),
        "phones": len(entry.options.get("phones", ())),
        "ring_time": entry.options.get("ring_time"),
        "newest_launcher": house.newest,
        "tablets": [_tablet(hass, other, house.by_entry(other.entry_id)) for other in house.tablet_entries()],
    }
