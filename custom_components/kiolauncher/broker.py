# SPDX-License-Identifier: GPL-3.0-or-later
"""A look at an MQTT broker: does it answer, does it encrypt, does it take this login?

This is the view from Home Assistant. The tablet has its own, which counts in the end.
"""

from __future__ import annotations

import asyncio
import hashlib
import ssl
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from cryptography import x509
from homeassistant.util.ssl import get_default_context

from .pairing import fingerprint_text

TLS_PORT = 8883
PLAIN_PORT = 1883
_SECONDS = 8


class Answer(StrEnum):
    """What came of the attempt."""

    OK = "ok"
    # Nobody there: wrong address or port, or a firewall.
    UNREACHABLE = "unreachable"
    # Somebody answers, but not with TLS.
    NO_TLS = "no_tls"
    # It speaks something else than MQTT.
    NO_BROKER = "no_broker"
    REFUSED = "refused"
    # Not the certificate seen before.
    CHANGED = "changed"


@dataclass(frozen=True)
class Seen:
    """The answer, and the fingerprint of the certificate if one was shown."""

    answer: Answer
    fingerprint: str | None = None


def _text(value: str) -> bytes:
    raw = value.encode()
    return len(raw).to_bytes(2) + raw


def _length(size: int) -> bytes:
    out = bytearray()
    while True:
        size, digit = divmod(size, 128)
        out.append(digit | (0x80 if size else 0))
        if not size:
            return bytes(out)


def connect_packet(client: str, user: str, password: str) -> bytes:
    """Return the first packet of MQTT 3.1.1."""
    flags = 0x02 | (0x80 if user else 0) | (0x40 if user and password else 0)
    body = _text("MQTT") + bytes((4, flags)) + (30).to_bytes(2) + _text(client)
    if user:
        body += _text(user) + (_text(password) if password else b"")
    return b"\x10" + _length(len(body)) + body


def _context() -> ssl.SSLContext:
    # Whether to trust it is decided by its fingerprint, which the tablet has to see as well.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


async def look(
    host: str, port: int, *, tls: bool, user: str = "", password: str = "", expected: str | None = None
) -> Seen:
    """Try the broker. With `expected` the login is sent only to the one with this certificate."""
    context = await asyncio.get_running_loop().run_in_executor(None, _context) if tls else None
    fingerprint = None
    try:
        async with asyncio.timeout(_SECONDS):
            reader, writer = await asyncio.open_connection(host, port, ssl=context, server_hostname=host if tls else None)
    except ssl.SSLError, ConnectionResetError, ConnectionAbortedError:
        return Seen(Answer.NO_TLS if tls else Answer.NO_BROKER)
    except OSError, TimeoutError, UnicodeError:
        return Seen(await _without_tls(host, port) if tls else Answer.UNREACHABLE)
    try:
        if tls:
            certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            fingerprint = fingerprint_text(hashlib.sha256(certificate or b"").digest())
            if expected and expected != fingerprint:
                return Seen(Answer.CHANGED, fingerprint)
        async with asyncio.timeout(_SECONDS):
            writer.write(connect_packet("kiolauncher-setup", user, password))
            await writer.drain()
            answer = await reader.readexactly(4)
            if answer[:2] != b"\x20\x02":
                return Seen(Answer.NO_BROKER, fingerprint)
            writer.write(b"\xe0\x00")
            return Seen(Answer.OK if answer[3] == 0 else Answer.REFUSED, fingerprint)
    except TimeoutError, OSError, asyncio.IncompleteReadError:
        return Seen(Answer.NO_BROKER, fingerprint)
    finally:
        writer.close()


async def is_verified(host: str, port: int, fingerprint: str) -> bool:
    """Return whether the certificate with this fingerprint is one a browser would accept for the address."""
    try:
        async with asyncio.timeout(_SECONDS):
            _, writer = await asyncio.open_connection(host, port, ssl=get_default_context(), server_hostname=host)
    except OSError, TimeoutError, UnicodeError:
        return False
    shown = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    writer.close()
    return fingerprint_text(hashlib.sha256(shown or b"").digest()) == fingerprint


async def expires(host: str, port: int) -> datetime | None:
    """Return until when the certificate of the broker is good; None if there is nobody to ask."""
    context = await asyncio.get_running_loop().run_in_executor(None, _context)
    try:
        async with asyncio.timeout(_SECONDS):
            _, writer = await asyncio.open_connection(host, port, ssl=context, server_hostname=host)
    except OSError, TimeoutError, UnicodeError:
        return None
    try:
        shown = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        return x509.load_der_x509_certificate(shown).not_valid_after_utc if shown else None
    except ValueError:
        return None
    finally:
        writer.close()


async def _without_tls(host: str, port: int) -> Answer:
    """Tell a port nobody listens on from one where a plain broker waits for its first packet."""
    try:
        async with asyncio.timeout(3):
            _, writer = await asyncio.open_connection(host, port)
    except OSError, TimeoutError, UnicodeError:
        return Answer.UNREACHABLE
    writer.close()
    return Answer.NO_TLS
