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


class Unfinished:
    """Knows the users an assistant has made before its tablet is stored, so that none outlives a restart in between."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Begin without any."""
        self._store: Store[list[str]] = Store(hass, 1, f"{DOMAIN}.unfinished", private=True)
        self._users: list[str] | None = None
        # Made since the start, so an assistant is still at it.
        self._fresh: set[str] = set()

    async def _read(self) -> list[str]:
        if self._users is None:
            left = await self._store.async_load() or []
            if self._users is None:
                self._users = left
        return self._users

    async def any(self) -> bool:
        """Return whether there is a user in no entry."""
        return bool(await self._read())

    async def old(self) -> list[str]:
        """Return those whose assistant ended with the run of Home Assistant before."""
        return [user_id for user_id in await self._read() if user_id not in self._fresh]

    async def add(self, user_id: str) -> None:
        """Note a user that is not in any entry yet."""
        self._fresh.add(user_id)
        (await self._read()).append(user_id)
        await self._store.async_save(await self._read())

    async def done(self, user_id: str) -> None:
        """Forget a user that is stored now, or gone."""
        if user_id in (users := await self._read()):
            users.remove(user_id)
            await self._store.async_save(users)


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

    async def users(self) -> set[str | None]:
        """Return the users nobody has decided about yet."""
        await self.load()
        return {left["user_id"] for left in (self._left or {}).values()}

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
