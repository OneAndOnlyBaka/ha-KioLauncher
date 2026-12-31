# SPDX-License-Identifier: GPL-3.0-or-later
"""Certificate and key for a broker, to be saved while the assistant that made them is open."""

from __future__ import annotations

from typing import override

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.components.http.const import KEY_HASS_USER

from .const import HOUSE

DOWNLOAD_URL = "/api/kiolauncher/setup/{flow_id}/{name}"


class DownloadView(HomeAssistantView):
    """Gives out what one assistant has made, to administrators only."""

    url = DOWNLOAD_URL
    name = "api:kiolauncher:setup"

    @override
    async def get(self, request: web.Request, flow_id: str, name: str) -> web.Response:
        """Return the file."""
        if not request[KEY_HASS_USER].is_admin:
            raise web.HTTPForbidden
        made = request.app[KEY_HASS].data[HOUSE].downloads.get(flow_id)
        text = {"server.crt": made.certificate, "server.key": made.key}.get(name) if made else None
        if text is None:
            raise web.HTTPNotFound
        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
        return web.Response(text=text, content_type="application/x-pem-file", headers=headers)
