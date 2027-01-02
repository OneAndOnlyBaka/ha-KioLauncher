# SPDX-License-Identifier: GPL-3.0-or-later
"""Signatures between Home Assistant and a tablet, the counterpart of `mqtt/Signature.kt` in the launcher.

Nested SHA-256 over texts instead of an HMAC, because Home Assistant's templates have to make the same.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any

WINDOW_MS = 60_000
_KEY = re.compile(r"[0-9a-f]{64}")
# ,"s":"<64 digits>"}
_TAIL = 72


def is_key(value: object) -> bool:
    """Return whether this can be the key of a tablet."""
    return isinstance(value, str) and _KEY.fullmatch(value) is not None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def mac(key: str, topic: str, time: int, text: str) -> str:
    """Sign a text for one topic and moment."""
    return _sha256(f"{key}\n2\n" + _sha256(f"{key}\n1\n{time}\n{topic}\n{text}"))


class Signer:
    """Signs commands. No two carry the same time, or the tablet would take the second for a repetition."""

    def __init__(self, key: str) -> None:
        """Take the key of a tablet."""
        self._key = key
        self._last = 0

    def envelope(self, topic: str, text: str, now: int) -> str:
        """Return the message that carries this text."""
        self._last = now if self._last > now + WINDOW_MS else max(now, self._last + 1)
        return json.dumps({"p": text, "t": self._last, "s": mac(self._key, topic, self._last, text)}, ensure_ascii=False)


class Seen:
    """Reads what a tablet signed, and lets every event through once."""

    def __init__(self, key: str, used: dict[str, int] | None = None) -> None:
        """Take the key of a tablet, and the signatures of its latest events, which are kept there."""
        self._key = key
        self.used = {} if used is None else used

    def genuine(self, topic: str, payload: str) -> dict[str, Any] | None:
        """Return the fields if the tablet signed them for this topic, whenever that was."""
        text, tail = payload[:-_TAIL], payload[-_TAIL:]
        try:
            fields = json.loads(payload)
        except (ValueError, RecursionError):
            return None
        if not isinstance(fields, dict) or not isinstance(time := fields.get("t"), int) or isinstance(time, bool):
            return None
        wanted = f',"s":"{mac(self._key, topic, time, text)}"}}'
        return fields if hmac.compare_digest(wanted.encode(), tail.encode()) else None

    def fresh(self, topic: str, payload: str, now: int, window: int = WINDOW_MS) -> dict[str, Any] | None:
        """Return the fields if they are genuine and were signed just now."""
        fields = self.genuine(topic, payload)
        return fields if fields is not None and abs(now - fields["t"]) <= window else None

    def event(self, topic: str, payload: str, now: int, window: int = WINDOW_MS) -> dict[str, Any] | None:
        """Return the fields of something that happened just now, and only the first time."""
        fields = self.fresh(topic, payload, now, window)
        if fields is None or fields["s"] in self.used:
            return None
        for known in [known for known, time in self.used.items() if abs(now - time) > 2 * WINDOW_MS]:
            del self.used[known]
        self.used[fields["s"]] = fields["t"]
        return fields
