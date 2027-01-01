# SPDX-License-Identifier: GPL-3.0-or-later
"""Remembers what removed tablets have left behind until somebody says what is to become of it.

Kept here and not in the note under Repairs: Home Assistant puts those whole into every file of diagnostics, and people
post these.
"""

from __future__ import annotations

import secrets
from typing import TypedDict

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from .const import DOMAIN

REMOVED = "removed_"


class Leftover(TypedDict):
    """A tablet that was removed."""

    device_id: str
    topic: str
    name: str
    user_id: str | None


class Leftovers:
    """Asks about each, again after every start."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin without any."""
        self.hass = hass
        self._store: Store[dict[str, Leftover]] = Store(hass, 1, f"{DOMAIN}.removed", private=True)
        self._left: dict[str, Leftover] | None = None

    async def load(self) -> None:
        """Read what is still open and ask."""
        if self._left is None:
            read = await self._store.async_load() or {}
            self._left = read | (self._left or {})
            for ident in self._left:
                self._ask(ident)

    async def add(self, device_id: str, topic: str, name: str, user_id: str | None) -> None:
        """Ask whether to delete what this tablet has left. It works on over MQTT until then."""
        await self.load()
        assert self._left is not None
        ident = f"{REMOVED}{secrets.token_hex(6)}"
        self._left[ident] = Leftover(device_id=device_id, topic=topic, name=name, user_id=user_id)
        self._ask(ident)
        await self._store.async_save(self._left)

    @callback
    def get(self, ident: str) -> Leftover | None:
        """Return what this note is about."""
        return (self._left or {}).get(ident)

    async def settle(self, *, ident: str | None = None, device_id: str | None = None, topic: str | None = None) -> set[str]:
        """Ask no more: it is dealt with, or the tablet is here again. Returns the users that were left behind."""
        await self.load()
        assert self._left is not None
        users = set()
        # A tablet that was added by hand is known by its topic only.
        for one in [
            one for one, left in self._left.items() if one == ident or left["device_id"] == device_id or left["topic"] == topic
        ]:
            if user_id := self._left.pop(one)["user_id"]:
                users.add(user_id)
            ir.async_delete_issue(self.hass, DOMAIN, one)
        await self._store.async_save(self._left)
        return users

    @callback
    def _ask(self, ident: str) -> None:
        assert self._left is not None
        ir.async_create_issue(
            self.hass, DOMAIN, ident, is_fixable=True, severity=ir.IssueSeverity.WARNING,
            translation_key="removed", translation_placeholders={"name": self._left[ident]["name"]},
        )
