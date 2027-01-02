# SPDX-License-Identifier: GPL-3.0-or-later
"""Backups of what somebody has set at the tablets: the last ten states of each, and never anything secret."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypedDict

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_DEVICE_ID, CONF_HA_URL, CONF_TOPIC, DOMAIN
from .settings import kept, only_from
from .tablet import Tablet, now_ms

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .house import House

_MOST = 10
_DAY = 24 * 60 * 60 * 1000
# The version of the launcher's own backup files that is written here.
_FORM = 1


class State(TypedDict):
    """What a tablet was like at a time."""

    at: int
    settings: dict[str, Any]
    alarms: list[dict[str, Any]]


def day_of(state: State) -> str:
    """Return when that was, the same in every language."""
    return dt_util.as_local(dt_util.utc_from_timestamp(state["at"] / 1000)).strftime("%Y-%m-%d %H:%M")


class Archive:
    """Keeps the states."""

    def __init__(self, house: House) -> None:
        """Begin without any."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._store: Store[dict[str, list[State]]] = Store(self.hass, 1, f"{DOMAIN}.backups", private=True)
        self._states: dict[str, list[State]] | None = None

    async def load(self) -> None:
        """Read what was kept."""
        if self._states is None:
            read = await self._store.async_load()
            # Somebody else may have been here meanwhile.
            self._states = self._states or read or {}

    @callback
    def of(self, entry: ConfigEntry) -> list[State]:
        """Return the states of a tablet, the newest first."""
        return list(reversed((self._states or {}).get(entry.data[CONF_DEVICE_ID], [])))

    @callback
    def look(self) -> None:
        """Keep the state of every tablet that has changed, once a day."""
        if self._states is None:
            return
        for tablet in self._house.tablets.values():
            # Signed lists of alarms come only from the tablet itself, and only while its key fits.
            if not tablet.online or not tablet.config or tablet.alarms is None:
                continue
            states = self._states.setdefault(tablet.id, [])
            new = State(at=now_ms(), settings=kept(tablet.config), alarms=tablet.alarms)
            last = states[-1] if states else None
            if last and (new["at"] - last["at"] < _DAY or (last["settings"], last["alarms"]) == (new["settings"], new["alarms"])):
                continue
            states.append(new)
            del states[:-_MOST]
            self._store.async_delay_save(lambda: self._states or {}, 10)

    @callback
    def forget(self, device_id: str) -> None:
        """Drop the states of a tablet nobody uses any more."""
        if self._states and self._states.pop(device_id, None):
            self._store.async_delay_save(lambda: self._states or {}, 1)

    async def put_back(self, tablet: Tablet, state: State) -> bool:
        """Give a tablet back what it had. Alarms made since then stay. Returns False if it lets only itself change that."""
        wanted = only_from(tablet.entry.data.get(CONF_HA_URL), state["settings"])
        changes = {name: value for name, value in wanted.items() if name in tablet.config and tablet.config[name] != value}
        if changes and not await tablet.change(changes):
            return False
        there = {alarm.get("id"): alarm for alarm in tablet.alarms or ()}
        for alarm in state["alarms"]:
            if there.get(alarm.get("id")) != alarm:
                await tablet.send("alarm/set", alarm)
        return True

    @callback
    def for_successor(self, entry: ConfigEntry, ha_url: str) -> dict[str, Any]:
        """Return what makes a new tablet take the place of this one, as a backup of the launcher."""
        states = self.of(entry)
        device_id, topic = entry.data[CONF_DEVICE_ID], entry.data[CONF_TOPIC]
        return {
            "kiolauncher_backup": _FORM,
            "settings": only_from(ha_url, states[0]["settings"]) if states else {},
            "tablet": {
                "device_id": device_id,
                "device_name": entry.title,
                "mqtt_topic": "" if topic == f"kiolauncher/{device_id}" else topic,
            },
            "alarms": states[0]["alarms"] if states else [],
        }
