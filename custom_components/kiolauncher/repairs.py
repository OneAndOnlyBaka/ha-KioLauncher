# SPDX-License-Identifier: GPL-3.0-or-later
"""What Home Assistant asks under Settings → Repairs."""

from __future__ import annotations

from typing import Any, override

import probatio as vol
from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant

from . import access, traces
from .house import the_house
from .leftovers import Leftover


class RemovedFlow(RepairsFlow):
    """Deletes key, user and entities of a tablet that was removed."""

    def __init__(self, ident: str, left: Leftover) -> None:
        """Take what the tablet has left."""
        self._ident, self._left = ident, left

    @override
    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        """Begin. Home Assistant passes the id of the note here, which is no answer of anybody."""
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        """Ask first."""
        if user_input is None:
            schema = vol.Schema({vol.Required("delete", default=True): bool})
            named = {"name": self._left["name"]}
            return self.async_show_form(step_id="confirm", data_schema=schema, description_placeholders=named)
        house = the_house(self.hass)
        if user_input["delete"]:
            if house.leftovers.get(self._ident) is None:
                # Settled while this was open: the tablet is in use again, or somebody else has answered.
                return self.async_create_entry(data={})
            if self._left["topic"] in {entry.data["topic"] for entry in house.tablet_entries()}:
                # Somebody uses all this. It stays on record, and is asked about again after the next start.
                return self.async_create_entry(data={})
            await house.update_key_file(gone=self._left["topic"])
            await access.remove(self.hass, self._left["user_id"])
            house.archive.forget(self._left["device_id"])
            await traces.remove(self.hass, self._left["topic"], self._left["device_id"])
        await house.leftovers.settle(ident=self._ident)
        return self.async_create_entry(data={})


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None) -> RepairsFlow:
    """Return what helps with this problem."""
    if left := the_house(hass).leftovers.get(issue_id):
        return RemovedFlow(issue_id, left)
    return ConfirmRepairFlow()
