# SPDX-License-Identifier: GPL-3.0-or-later
"""Client for the setup page of a tablet, while somebody has switched it on there."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import ssl
from typing import Any

import aiohttp

from .pairing import Transcript, derive_key, fingerprint_text, is_device_id, is_hex64

PORT = 8765
API_VERSION = 1
_TIMEOUT = aiohttp.ClientTimeout(total=20, connect=8)
# The tablet asks Home Assistant or opens an album, which may take its time.
_LONG_TIMEOUT = aiohttp.ClientTimeout(total=45, connect=8)
_MAX_ANSWER = 512 * 1024


class SetupError(Exception):
    """The tablet cannot be set up; the text is a key of the translations."""

    key = "unknown"


class CannotConnect(SetupError):
    """Nobody answers: the page is off, the address is wrong or a firewall is in between."""

    key = "cannot_connect"


class NotATablet(SetupError):
    """Something else answers there, or a version we do not know."""

    key = "not_a_tablet"


class TooNew(SetupError):
    """The launcher speaks another version of the interface."""

    key = "wrong_version"


class WrongCode(SetupError):
    """The proofs do not fit: a wrong code, or another device in between. Nobody can tell which."""

    key = "wrong_code"


class UploadedCertificate(SetupError):
    """The tablet uses a certificate whose key others may have."""

    key = "uploaded_certificate"


class CertificateChanged(SetupError):
    """Another certificate than at the first connection."""

    key = "certificate_changed"


class SessionOver(SetupError):
    """The page was switched off, or on again."""

    key = "session_over"


class Refused(SetupError):
    """The tablet did not take what was sent."""

    key = "refused"

    def __init__(self, error: str, fields: list[str] | None = None) -> None:
        """Keep what the tablet says was wrong."""
        super().__init__(error, fields or [])
        self.error = error
        self.fields = fields or []


def _context() -> ssl.SSLContext:
    # The tablet made its certificate itself. It is checked by its fingerprint, which the pairing proves.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


async def _seen_certificate(host: str, port: int, context: ssl.SSLContext) -> bytes:
    """Return the fingerprint of the certificate shown at this address; nothing is sent."""
    try:
        async with asyncio.timeout(10):
            _, writer = await asyncio.open_connection(host, port, ssl=context, server_hostname="")
    except (OSError, TimeoutError, ssl.SSLError) as err:
        raise CannotConnect from err
    try:
        certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
    if not certificate:
        raise NotATablet
    return hashlib.sha256(certificate).digest()


class SetupClient:
    """One visit to the setup page. Every request goes to the certificate seen at the first."""

    def __init__(self, session: aiohttp.ClientSession, host: str, port: int = PORT) -> None:
        """Remember where the tablet is."""
        self._session = session
        self._base = f"https://{f'[{host}]' if ':' in host else host}:{port}/api/v1"
        self.host = host
        self.port = port
        self._context: ssl.SSLContext | None = None
        self._digest: bytes | None = None
        self._token: str | None = None
        self.device_id: str | None = None

    @property
    def paired(self) -> bool:
        """Whether the tablet let us in."""
        return self._token is not None

    async def connect(self) -> str:
        """Look whether a tablet is there and return its id, which nothing has proved yet."""
        if self._context is None:
            self._context = await asyncio.get_running_loop().run_in_executor(None, _context)
        self._digest = await _seen_certificate(self.host, self.port, self._context)
        info = await self._request("GET", "/info")
        if not is_device_id(info.get("device_id")):
            raise NotATablet
        if info.get("api") != API_VERSION:
            raise TooNew
        return info["device_id"]

    async def pair(self, code: str) -> str:
        """Pair by the normalized code and return the id of the tablet, now proved."""
        if self._digest is None:
            await self.connect()
        assert self._digest is not None
        nonce = secrets.token_hex(32)
        try:
            hello = await self._request("POST", "/pair/start", {"client_nonce": nonce})
        except Refused as err:
            if err.error == "certificate":
                raise UploadedCertificate from err
            raise
        device_id = hello.get("device_id")
        if not is_device_id(device_id) or not all(is_hex64(hello.get(key)) for key in ("salt", "tablet_nonce", "proof")):
            raise NotATablet
        key = await asyncio.get_running_loop().run_in_executor(None, derive_key, code, hello["salt"])
        transcript = Transcript(key, nonce, hello["tablet_nonce"], fingerprint_text(self._digest), device_id)
        # Until here nothing has been sent that would help anybody who only pretends to be the tablet.
        if not transcript.is_tablet(hello["proof"]):
            raise WrongCode
        try:
            await self._request("POST", "/pair/finish", {"tablet_nonce": hello["tablet_nonce"], "proof": transcript.own_proof})
        except Refused as err:
            raise SessionOver from err
        self._token = transcript.token
        self.device_id = device_id
        return device_id

    async def tablet(self) -> dict[str, Any]:
        """What the tablet is and has."""
        return await self._request("GET", "/tablet")

    async def status(self) -> dict[str, Any]:
        """How its connections stand."""
        return await self._request("GET", "/status")

    async def home_assistant(self) -> str:
        """Let the tablet try its address and token for Home Assistant."""
        return str((await self._request("GET", "/home-assistant", limits=_LONG_TIMEOUT)).get("state"))

    async def settings(self) -> dict[str, dict[str, Any]]:
        """Every setting there is on this tablet."""
        return await self._request("GET", "/settings")

    async def change(self, settings: dict[str, Any]) -> list[str]:
        """Change settings, all or none; returns the secrets that were dropped with their server."""
        return list((await self._request("POST", "/settings", settings)).get("dropped", []))

    async def signature(self, *, renew: bool = False) -> tuple[str, str]:
        """Return the topic of the tablet and the key for signing."""
        answer = await self._request("POST", "/signature", {"renew": renew})
        return answer["topic"], answer["key"]

    async def photos(self, source: str) -> None:
        """Choose where the photos come from."""
        await self._request("POST", "/photos", {"source": source}, limits=_LONG_TIMEOUT)

    async def restore(self, backup: dict[str, Any], *, replaces: bool) -> list[str]:
        """Put settings and alarms back; returns what could not be used."""
        return list((await self._request("POST", "/restore", {"backup": backup, "replaces": replaces})).get("skipped", []))

    async def off(self) -> None:
        """Switch the setup page off."""
        await self._request("POST", "/off", {})
        self._token = None

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None, limits: aiohttp.ClientTimeout = _TIMEOUT
    ) -> dict[str, Any]:
        assert self._digest is not None
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        headers["Accept-Encoding"] = "identity"
        try:
            # The fingerprint is compared after the handshake, before anything is sent.
            async with self._session.request(
                method, self._base + path, json=body, headers=headers, timeout=limits,
                ssl=aiohttp.Fingerprint(self._digest), allow_redirects=False,
            ) as response:
                if response.content_type != "application/json" or "Content-Encoding" in response.headers:
                    raise NotATablet
                # Nothing is proved yet at the first ones: whoever answers may go on without end.
                body = bytearray()
                async for part in response.content.iter_any():
                    body += part
                    if len(body) > _MAX_ANSWER:
                        raise NotATablet
                try:
                    answer = json.loads(body)
                except ValueError as err:
                    raise NotATablet from err
                status = response.status
        except aiohttp.ServerFingerprintMismatch as err:
            raise CertificateChanged from err
        except (aiohttp.ClientError, OSError, TimeoutError) as err:
            raise CannotConnect from err
        if not isinstance(answer, dict):
            raise NotATablet
        if status == 200:
            return answer
        if status == 401:
            self._token = None
            raise SessionOver
        fields = answer.get("fields")
        raise Refused(str(answer.get("error", status)), [str(field) for field in fields] if isinstance(fields, list) else None)

