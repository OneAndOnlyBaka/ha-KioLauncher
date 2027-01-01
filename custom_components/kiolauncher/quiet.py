# SPDX-License-Identifier: GPL-3.0-or-later
"""When something is allowed on a tablet: always, never, between two times, or while an entity is on."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, time
from typing import Any

ALWAYS = "always"
NEVER = "never"
TIMES = "times"
ENTITY = "entity"
MODES = [ALWAYS, NEVER, TIMES, ENTITY]


def _clock(text: Any) -> time | None:
    try:
        return time.fromisoformat(str(text))
    except ValueError:
        return None


def between(now: time, start: time, end: time) -> bool:
    """Return whether a time lies in a span, which may go over midnight. An empty span is the whole day."""
    if start < end:
        return start <= now < end
    return start == end or now >= start or now < end


def holds(rule: Mapping[str, Any] | None, now: datetime, state: Callable[[str], str | None], default: str) -> bool:
    """Return whether a rule holds now.

    With an entity that is not there the rule holds if `default` is "always": what is not known must
    neither wake anybody nor make a doorbell unheard, and which of the two it is only the caller knows.
    """
    mode = (rule or {}).get("mode", default)
    if mode == TIMES and rule:
        start, end = _clock(rule.get("from")), _clock(rule.get("until"))
        return default == ALWAYS if start is None or end is None else between(now.time(), start, end)
    if mode == ENTITY and rule:
        value = state(str(rule.get("entity")))
        return default == ALWAYS if value in (None, "unknown", "unavailable") else value == "on"
    return mode == ALWAYS
