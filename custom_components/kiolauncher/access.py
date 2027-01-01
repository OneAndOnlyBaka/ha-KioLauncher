# SPDX-License-Identifier: GPL-3.0-or-later
"""The account a tablet uses for Home Assistant: a user of its own, without rights to administer."""

from __future__ import annotations

import secrets
from datetime import timedelta

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN, User
from homeassistant.auth.providers.homeassistant import InvalidUser, async_get_provider
from homeassistant.core import HomeAssistant

_VALID = timedelta(days=3650)
_CLIENT = "KioLauncher"
_LOGIN = "kiolauncher-"


async def create(hass: HomeAssistant, name: str) -> tuple[str, str]:
    """Create a user for a tablet and return its id and a token."""
    user = await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])
    return user.id, await _token(hass, user)


async def create_login(hass: HomeAssistant, name: str, username: str, password: str) -> str | None:
    """Create a user for a tablet that the Mosquitto app lets in as well, and return its id. None if the name is taken."""
    provider = async_get_provider(hass)
    try:
        await provider.async_add_auth(username, password)
    except InvalidUser:
        return None
    try:
        user = await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])
        await hass.auth.async_link_user(user, await provider.async_get_or_create_credentials({"username": username}))
    except BaseException:
        await provider.async_remove_auth(username)
        raise
    return user.id


async def _token(hass: HomeAssistant, user: User, client_name: str = _CLIENT) -> str:
    refresh = await hass.auth.async_create_refresh_token(
        user, client_name=client_name, token_type=TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN, access_token_expiration=_VALID
    )
    return hass.auth.async_create_access_token(refresh)


async def add_token(hass: HomeAssistant, user_id: str) -> str | None:
    """Make one more token for the user of a tablet. None if the user is gone."""
    user = await hass.auth.async_get_user(user_id)
    if user is None or not _ours(user):
        return None
    # Home Assistant wants a name of its own for each.
    return await _token(hass, user, f"{_CLIENT} {secrets.token_hex(3)}")


async def keep_token(hass: HomeAssistant, user_id: str, token: str) -> None:
    """Make every other token of this user stop working."""
    user = await hass.auth.async_get_user(user_id)
    if not user or not _ours(user):
        return
    kept = hass.auth.async_validate_access_token(token)
    for refresh in list(user.refresh_tokens.values()):
        if (refresh.client_name or "").split(" ")[0] == _CLIENT and refresh is not kept:
            hass.auth.async_remove_refresh_token(refresh)


async def remove(hass: HomeAssistant, user_id: str | None) -> None:
    """Remove the user of a tablet, and its token with it."""
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if _ours(user):
        await hass.auth.async_remove_user(user)


def _ours(user: User | None) -> bool:
    # Somebody may have made more of it since.
    if user is None or user.is_owner or user.is_admin:
        return False
    return all(str(login.data.get("username", "")).startswith(_LOGIN) for login in user.credentials)
