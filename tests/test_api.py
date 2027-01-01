# SPDX-License-Identifier: GPL-3.0-or-later
"""Whoever answers at the address of a tablet has not proved yet that it is one."""

import asyncio
import ssl
from datetime import UTC, datetime

import aiohttp
import pytest

from custom_components.kiolauncher import mosquitto
from custom_components.kiolauncher.api import NotATablet, SetupClient

HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
INFO = b'{"device_id":"k3m8p2q7","api":1}'


@pytest.mark.parametrize("kind", ["good", "endless", "packed"])
async def test_an_answer_has_an_end(tmp_path, kind):
    sent = 0

    async def talk(reader, writer):
        nonlocal sent
        try:
            await reader.readuntil(b"\r\n\r\n")
            if kind == "good":
                writer.write(HEAD + b"Content-Length: %d\r\n\r\n" % len(INFO) + INFO)
            elif kind == "packed":
                writer.write(HEAD + b"Content-Encoding: gzip\r\nContent-Length: 2\r\n\r\n{}")
            else:
                writer.write(HEAD + b"Transfer-Encoding: chunked\r\n\r\n")
                while True:
                    writer.write(b"10000\r\n" + b" " * 0x10000 + b"\r\n")
                    sent += 0x10000
                    await writer.drain()
            await writer.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    made = mosquitto.make_certificate("tablet.example", datetime.now(UTC))
    (tmp_path / "c").write_text(made.certificate + made.key)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "c")
    server = await asyncio.start_server(talk, "127.0.0.1", 0, ssl=context)
    async with aiohttp.ClientSession() as session, asyncio.timeout(10):
        client = SetupClient(session, "127.0.0.1", server.sockets[0].getsockname()[1])
        if kind == "good":
            assert await client.connect() == "k3m8p2q7"
        else:
            with pytest.raises(NotATablet):
                await client.connect()
    assert sent < 20 * 1024 * 1024
    server.close()
