# SPDX-License-Identifier: GPL-3.0-or-later
"""Looks after the tablets and says under Settings → Repairs what somebody should do something about."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import monotonic
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval

from . import broker
from .const import CONF_BROKER, CONF_HAD_ACCESSIBILITY, CONF_PLAIN, DOMAIN, OPT_INTERCOM
from .tablet import Tablet

if TYPE_CHECKING:
    from .house import House

_EVERY = timedelta(minutes=1)
_EVERY_DAY = timedelta(days=1)
_LOW = 15
# More, and neither side takes what the other has signed.
_CLOCKS_MS = 45_000
_BEFORE_IT_EXPIRES = timedelta(days=21)
_INTERCOM_BLUEPRINT = "intercom.yaml"


def _is_empty(tablet: Tablet) -> bool:
    level = tablet.states.get("battery", "")
    return level.isdecimal() and int(level) <= _LOW and tablet.states.get("charging") == "OFF"


# What is wrong, for how many seconds it has to last before it is said, and how to tell.
PROBLEMS: dict[str, tuple[float, Callable[[Tablet], bool]]] = {
    "away": (3600, lambda tablet: not tablet.online),
    "battery": (600, lambda tablet: tablet.online and _is_empty(tablet)),
    # Only where it was on before: somebody may not want it at all.
    "accessibility": (600, lambda tablet: (
        tablet.online and tablet.states.get("accessibility") == "OFF" and bool(tablet.entry.data.get(CONF_HAD_ACCESSIBILITY))
    )),
    "clock": (120, lambda tablet: tablet.online and abs(tablet.clock_gap or 0) > _CLOCKS_MS),
    "key": (300, lambda tablet: tablet.online and tablet.key_fits is False),
    "unsigned": (300, lambda tablet: tablet.online and tablet.key_fits is True and not tablet.signs),
    "plain": (0, lambda tablet: bool(tablet.entry.data.get(CONF_PLAIN))),
}


class Health:
    """Raises and withdraws the notes."""

    def __init__(self, house: House) -> None:
        """Begin with all well."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._since: dict[str, float] = {}
        self._expires: dict[str, datetime] = {}

    @callback
    def start(self, entry: ConfigEntry) -> None:
        """Look every minute while the house is loaded, and at the certificates every day."""
        entry.async_on_unload(async_track_time_interval(self.hass, self._tick, _EVERY))
        entry.async_on_unload(async_track_time_interval(self.hass, self._look_at_certificates, _EVERY_DAY))
        entry.async_create_background_task(self.hass, self._look_at_certificates(), "kiolauncher certificates")
        entry.async_on_unload(self._house.on_change(self._note_accessibility))
        entry.async_on_unload(self._house.listen("refused", self._on_refused))

    @callback
    def _tick(self, now: datetime) -> None:
        self.look()
        self._house.archive.look()

    @callback
    def _note_accessibility(self) -> None:
        for tablet in self._house.tablets.values():
            if tablet.states.get("accessibility") == "ON" and not tablet.entry.data.get(CONF_HAD_ACCESSIBILITY):
                data = {**tablet.entry.data, CONF_HAD_ACCESSIBILITY: True}
                self.hass.config_entries.async_update_entry(tablet.entry, data=data)

    @callback
    def _on_refused(self, tablet: Tablet, fields: dict[str, str]) -> None:
        """Say at once why a display stays on, and not after a while: somebody has just tried to switch it off."""
        needs_it = fields["reason"].startswith("set/display: the accessibility service")
        if not needs_it or tablet.states.get("accessibility") != "OFF":
            return
        data = {**tablet.entry.data, CONF_HAD_ACCESSIBILITY: True}
        self.hass.config_entries.async_update_entry(tablet.entry, data=data)
        self._since[f"accessibility_{tablet.id}"] = monotonic() - PROBLEMS["accessibility"][0]
        self.look()

    def _found(self) -> Iterator[tuple[str, float, str, dict[str, str]]]:
        """Return each problem: its id, how long it has to last, its text, and what stands in that."""
        for tablet in self._house.tablets.values():
            for kind, (lasting, is_so) in PROBLEMS.items():
                if is_so(tablet):
                    yield f"{kind}_{tablet.id}", lasting, kind, {"name": tablet.name, "level": tablet.states.get("battery", "")}
        for host, expires in self._expires.items():
            # Ids are in every file of diagnostics, addresses are not to be.
            if (left := expires - datetime.now(UTC)) < _BEFORE_IT_EXPIRES:
                ident = f"certificate_{sha256(host.encode()).hexdigest()[:12]}"
                yield ident, 0, "certificate", {"host": host, "days": str(max(0, left.days))}
        if self._house.tablets and (names := self._old_intercom()):
            yield "old_intercom", 0, "old_intercom", {"names": ", ".join(names)}

    @callback
    def look(self) -> None:
        """Say what has gone on for long enough, and take back what is over."""
        now, still = monotonic(), {}
        page = {"page": f"/config/integrations/integration/{DOMAIN}"}
        for ident, lasting, kind, values in self._found():
            still[ident] = self._since.get(ident, now)
            if now - still[ident] >= lasting:
                ir.async_create_issue(
                    self.hass, DOMAIN, ident, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                    translation_key=kind, translation_placeholders=values | page,
                )
        for ident in self._since.keys() - still.keys():
            ir.async_delete_issue(self.hass, DOMAIN, ident)
        self._since = still

    @callback
    def forget(self, device_id: str) -> None:
        """Take back what was said of a tablet that is gone."""
        for kind in PROBLEMS:
            self._since.pop(f"{kind}_{device_id}", None)
            ir.async_delete_issue(self.hass, DOMAIN, f"{kind}_{device_id}")

    @callback
    def _old_intercom(self) -> list[str]:
        """Return the automations of the blueprint this integration has replaced. With both, everything would ring twice."""
        takes_part = any((entry.options.get(OPT_INTERCOM) or {}).get("on") for entry in self._house.tablet_entries())
        if not takes_part or "automation" not in self.hass.config.components:
            return []
        from homeassistant.components.automation import blueprint_in_automation

        found = []
        for state in self.hass.states.async_all("automation"):
            folder, _, file = (blueprint_in_automation(self.hass, state.entity_id) or "").rpartition("/")
            # The folder is the one of the launcher's repository, or the name of whom it was imported from.
            if state.state == STATE_ON and file == _INTERCOM_BLUEPRINT and folder.casefold() in ("kiolauncher", "oneandonlybaka"):
                found.append(state.name)
        return found

    async def _look_at_certificates(self, now: datetime | None = None) -> None:
        """See how long the certificates of the brokers are good for."""
        places = {
            (at["host"], at["port"]) for entry in self._house.tablet_entries() if (at := entry.data.get(CONF_BROKER))
        }
        found = {}
        for host, port in places:
            # One that cannot be reached from here may still be there for the tablets.
            if expires := await broker.expires(host, port):
                found[host] = expires
        self._expires = found
