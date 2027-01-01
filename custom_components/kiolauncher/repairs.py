# SPDX-License-Identifier: GPL-3.0-or-later
"""What Home Assistant asks under Settings → Repairs."""

from __future__ import annotations

from typing import Any, override

import probatio as vol
from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from . import access
from .const import DOMAIN
from .house import the_house

REMOVED = "removed_"


@callback
def ask_after_removal(hass: HomeAssistant, device_id: str, topic: str, name: str, user_id: str | None) -> None:
    """Ask whether to delete what a removed tablet leaves behind. It works on over MQTT until then."""
    ir.async_create_issue(
        hass, DOMAIN, f"{REMOVED}{device_id}", is_fixable=True, is_persistent=True, severity=ir.IssueSeverity.WARNING,
        translation_key="removed", translation_placeholders={"name": name},
        data={"device_id": device_id, "topic": topic, "user_id": user_id, "name": name},
    )


class RemovedFlow(RepairsFlow):
    """Deletes key and user of a tablet that was removed."""

    def __init__(self, data: dict[str, Any]) -> None:
        """Take what the tablet has left."""
        self._data = data

    @override
    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        """Ask first."""
        if user_input is None:
            schema = vol.Schema({vol.Required("delete", default=True): bool})
            return self.async_show_form(step_id="init", data_schema=schema, description_placeholders={"name": self._data["name"]})
        house = the_house(self.hass)
        if user_input["delete"] and self._data["topic"] not in {entry.data["topic"] for entry in house.tablet_entries()}:
            await house.update_key_file(gone=self._data["topic"])
            await access.remove(self.hass, self._data["user_id"])
            house.archive.forget(self._data["device_id"])
        return self.async_create_entry(data={})


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None) -> RepairsFlow:
    """Return what helps with this problem."""
    if issue_id.startswith(REMOVED) and data:
        return RemovedFlow(data)
    return ConfirmRepairFlow()
