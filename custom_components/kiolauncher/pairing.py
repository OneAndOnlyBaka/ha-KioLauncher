# SPDX-License-Identifier: GPL-3.0-or-later
"""Pairing with a tablet by the code it shows.

The other half is `setup/Pairing.kt` of the launcher; `docs/openapi/setup-v1.yaml` there describes it.
Both sides are tested with the same `tests/data/pairing.json`.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from .const import HOUSE_ID

CODE_LENGTH = 12
_LETTERS = frozenset("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
_TAKEN_FOR_OTHERS = str.maketrans({"O": "0", "I": "1", "L": "1", "-": None, " ": None})
_ROUNDS = 200_000
_PURPOSE = "kiolauncher-pairing-1"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_DEVICE_ID = re.compile(r"[a-z0-9]{4,32}")


def normalize_code(typed: str) -> str | None:
    """Return the code as the tablet knows it, or None if it cannot be one."""
    code = "".join(typed.split()).upper().translate(_TAKEN_FOR_OTHERS)
    return code if len(code) == CODE_LENGTH and _LETTERS.issuperset(code) else None


def is_hex64(value: object) -> bool:
    """Return whether this is a number or proof as both sides send them."""
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


def is_device_id(value: object) -> bool:
    """Return whether this can be the id of a tablet. The entry for all of them has one that looks the same."""
    return isinstance(value, str) and value != HOUSE_ID and _DEVICE_ID.fullmatch(value) is not None


def fingerprint_text(digest: bytes) -> str:
    """Write a SHA-256 fingerprint as the tablet and browsers show it."""
    return digest.hex(":").upper()


def derive_key(code: str, salt: str) -> bytes:
    """Derive the shared key. Slow on purpose: not for the event loop."""
    return hashlib.pbkdf2_hmac("sha256", code.encode(), salt.encode(), _ROUNDS, 32)


def _proof(key: bytes, side: str, *parts: str) -> str:
    text = "\n".join((_PURPOSE, side, *parts))
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


class Transcript:
    """What both sides have seen of one pairing, and the proofs that follow from it."""

    def __init__(self, key: bytes, client_nonce: str, tablet_nonce: str, fingerprint: str, device_id: str) -> None:
        """Take the key and everything that goes into the proofs."""
        self._key = key
        self._parts = (client_nonce, tablet_nonce, fingerprint, device_id)

    def is_tablet(self, proof: str) -> bool:
        """Return whether the other side knows the code and shows the certificate we have seen."""
        return hmac.compare_digest(_proof(self._key, "tablet", *self._parts), proof)

    @property
    def own_proof(self) -> str:
        """The proof that we know the code."""
        return _proof(self._key, "home-assistant", *self._parts)

    @property
    def token(self) -> str:
        """What we show with every request afterwards. It is never sent by the tablet."""
        return _proof(self._key, "session", *self._parts)
