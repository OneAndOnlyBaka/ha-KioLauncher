# SPDX-License-Identifier: GPL-3.0-or-later
"""What the launcher takes: messages, items on the clock, announcements, timers and alarms.

The launcher refuses a message as a whole if one thing in it does not fit, and says so only afterwards. Here
it is said at once, to whoever wrote the automation.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

MAX_TEXT = 500
MAX_BUTTONS = 4
MAX_LABEL = 40
MAX_PICTURES = 12
MAX_PICTURE_LABEL = 60
MAX_ID = 64
MAX_ITEM = 60
MAX_ANNOUNCEMENT = 1000
DAY = 86_400
WEEK = 604_800

_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_ALARM_ID = re.compile(r"[a-z0-9_]{1,24}")
TONES = ["neutral", "info", "done", "warning", "alarm"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Unfit(ValueError):
    """Something the launcher would refuse. The key is one of the translations, for the person who wrote it."""

    def __init__(self, key: str, **details: str) -> None:
        """Keep what is wrong."""
        super().__init__(key, details)
        self.key = key
        self.details = details


def shorten(text: str, longest: int) -> str:
    """Cut after a whole word."""
    text = text.strip()
    if len(text) <= longest:
        return text
    head = text[: longest - 1]
    if " " in head[longest // 2 :]:
        head = head[: head.rindex(" ")]
    return head.rstrip(" ,;:-") + "…"


def slug(text: str, longest: int = MAX_ID) -> str:
    """Make an id of what a button is called, for those who do not care what it is."""
    plain = unicodedata.normalize("NFKD", text.replace("ß", "ss").replace("ł", "l")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")[:longest]


def buttons(given: Iterable[Any] | None) -> list[dict[str, str]]:
    """Read buttons: a list of labels, or of objects with `label` and, if wanted, `id`."""
    made: list[dict[str, str]] = []
    for number, item in enumerate(given or [], 1):
        label = str(item.get("label") or item.get("id") or "") if isinstance(item, Mapping) else str(item)
        ident = str(item.get("id") or "") if isinstance(item, Mapping) else ""
        label = label.strip()
        if not label:
            raise Unfit("button_without_label", number=str(number))
        ident = ident or slug(label) or f"button_{number}"
        if len(ident) > MAX_ID or ident in (other["id"] for other in made):
            raise Unfit("button_twice", label=label)
        made.append({"id": ident, "label": shorten(label, MAX_LABEL)})
    if len(made) > MAX_BUTTONS:
        raise Unfit("too_many_buttons", most=str(MAX_BUTTONS))
    return made


def pictures(cameras: Iterable[Any] | None, images: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """Read cameras, as entities or as objects with `camera`, `label` and `priority`, and still pictures."""
    made: list[dict[str, Any]] = []
    for item in cameras or []:
        entry = {name: item[name] for name in ("camera", "image", "label", "priority") if item.get(name) not in (None, "")} \
            if isinstance(item, Mapping) else {"camera": str(item)}
        if ("camera" in entry) == ("image" in entry) or not str(entry.get("camera", "camera.x")).startswith("camera."):
            raise Unfit("no_camera", entity=str(item))
        if "label" in entry:
            entry["label"] = shorten(str(entry["label"]), MAX_PICTURE_LABEL)
        made.append(entry)
    made += [{"image": str(image)} for image in images or []]
    if len(made) > MAX_PICTURES:
        raise Unfit("too_many_pictures", most=str(MAX_PICTURES))
    return made


def seconds(value: Any, longest: int = DAY) -> int:
    """Read a duration as Home Assistant hands it over."""
    if isinstance(value, timedelta):
        value = value.total_seconds()
    whole = int(value)
    if not 0 <= whole <= longest:
        raise Unfit("too_long", most=str(timedelta(seconds=longest)))
    return whole


def gauge(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Read how far something is: a bar, a wheel that turns, or a time that runs."""
    progress, countdown = fields.get("progress"), fields.get("countdown")
    if progress is not None and countdown is not None:
        raise Unfit("progress_or_countdown")
    if countdown is not None:
        return {"countdown": seconds(countdown)}
    if progress is None:
        return {}
    if progress == "spinner":
        return {"progress": progress}
    try:
        return {"progress": min(100.0, max(0.0, float(progress)))}
    except ValueError as err:
        raise Unfit("progress_form") from err


def message(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Build a message card."""
    made: dict[str, Any] = {
        "title": shorten(str(fields.get("title") or ""), MAX_TEXT),
        "message": shorten(str(fields.get("message") or ""), MAX_TEXT),
    }
    if media := pictures(fields.get("cameras"), fields.get("images")):
        made["media"] = media
    if not (made["title"] or made["message"] or media):
        raise Unfit("empty_message")
    if actions := buttons(fields.get("buttons")):
        made["actions"] = actions
    if fields.get("timeout") is not None:
        made["timeout"] = seconds(fields["timeout"])
    if (call := fields.get("during_call", "wait")) != "wait":
        made["call"] = "only" if call == "only" else True
    return made | gauge(fields) | {"wake": bool(fields.get("wake", True))}


def item(fields: Mapping[str, Any], ident: str) -> dict[str, Any]:
    """Build an item for the clock."""
    if not _ID.fullmatch(ident):
        raise Unfit("id_form", id=ident)
    text = shorten(str(fields.get("message") or fields.get("title") or ""), MAX_ITEM)
    if not text:
        raise Unfit("empty_message")
    made: dict[str, Any] = {"id": ident, "text": text, "tone": fields.get("tone") or "neutral"}
    if icon := fields.get("icon"):
        made["icon"] = str(icon)
    if category := fields.get("category"):
        made["category"] = slug(str(category))
    if fields.get("timeout") is not None:
        made["timeout"] = max(1, seconds(fields["timeout"], WEEK))
    return made | gauge(fields)


def announcement(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Build an announcement."""
    text = str(fields.get("message") or "").strip()
    if not text and not fields.get("sound"):
        raise Unfit("empty_message")
    if len(text) > MAX_ANNOUNCEMENT:
        raise Unfit("too_much_text", most=str(MAX_ANNOUNCEMENT))
    made: dict[str, Any] = {"wake": bool(fields.get("wake", True))}
    if text:
        made["message"] = text
    if sound := fields.get("sound"):
        made["url"] = str(sound)
    for name in ("language", "engine"):
        if fields.get(name):
            made[name] = str(fields[name])
    if fields.get("volume") is not None:
        made["volume"] = int(fields["volume"])
    return made


def alarm(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Build a change of an alarm; only what is given is changed."""
    ident = str(fields.get("id") or slug(str(fields.get("name") or ""), 24))
    if not _ALARM_ID.fullmatch(ident):
        raise Unfit("alarm_id_form", id=ident)
    made: dict[str, Any] = {"id": ident}
    if fields.get("time") is not None:
        made["time"] = str(fields["time"])[:5]
    if fields.get("date") is not None:
        made["date"] = str(fields["date"])
    for name in ("name", "enabled", "days", "snooze_minutes", "music_volume", "shuffle", "insist", "skip_next", "music"):
        if name in fields:
            made[name] = fields[name]
    return made
