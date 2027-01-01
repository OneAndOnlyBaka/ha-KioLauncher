# SPDX-License-Identifier: GPL-3.0-or-later
"""The look at a broker, against small servers that behave as one, as something else, or not at all."""

import asyncio
import ssl
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.kiolauncher import broker, mosquitto
from custom_components.kiolauncher.broker import Answer


@pytest.fixture
async def serve(tmp_path: Path):
    servers = []

    async def start(answer: bytes, *, tls: bool = False):
        got = []

        async def talk(reader, writer):
            got.append(await reader.read(200))
            writer.write(answer)
            writer.close()

        context = None
        if tls:
            made = mosquitto.make_certificate("broker.example", datetime.now(UTC))
            (tmp_path / "c").write_text(made.certificate + made.key)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(tmp_path / "c")
        server = await asyncio.start_server(talk, "127.0.0.1", 0, ssl=context)
        servers.append(server)
        return server.sockets[0].getsockname()[1], got

    yield start
    for server in servers:
        server.close()


async def test_a_broker_with_tls(serve):
    port, got = await serve(b"\x20\x02\x00\x00", tls=True)
    seen = await broker.look("127.0.0.1", port, tls=True)
    assert seen.answer is Answer.OK
    assert len(seen.fingerprint) == 95
    again = await broker.look("127.0.0.1", port, tls=True, user="kio", password="x", expected=seen.fingerprint)
    assert again.answer is Answer.OK
    assert b"kio" in got[-1]
    count = len(got)
    assert not await broker.is_verified("127.0.0.1", port, seen.fingerprint)
    changed = await broker.look("127.0.0.1", port, tls=True, user="kio", password="hidden", expected="AB")
    assert changed.answer is Answer.CHANGED
    await asyncio.sleep(0.05)
    assert all(b"hidden" not in packet for packet in got[count:])


async def test_other_answers(serve):
    refused, _ = await serve(b"\x20\x02\x00\x05")
    assert (await broker.look("127.0.0.1", refused, tls=False)).answer is Answer.REFUSED
    assert (await broker.look("127.0.0.1", refused, tls=True)).answer is Answer.NO_TLS
    web, _ = await serve(b"HTTP/1.1 400 Bad Request\r\n\r\n")
    assert (await broker.look("127.0.0.1", web, tls=False)).answer is Answer.NO_BROKER
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    free = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    assert (await broker.look("127.0.0.1", free, tls=False)).answer is Answer.UNREACHABLE
    assert (await broker.look("127.0.0.1", free, tls=True)).answer is Answer.UNREACHABLE


def test_the_first_packet():
    assert broker.connect_packet("a", "", "") == bytes.fromhex("100d00044d51545404 02 001e 000161".replace(" ", ""))
    long = broker.connect_packet("a", "u" * 100, "p" * 100)
    assert long[1:3] == bytes((0x80 | (217 % 128), 1))
    assert len(long) == 3 + 217


def test_the_password_is_hashed_as_mosquitto_does():
    # Made with mosquitto_passwd 2.0.20 for the password "testtest".
    line = (
        "a:$7$101$fBUnNSVwbS8JEWHS$KI4xpI60LLxCyZd4SkyA8CqdmYRGxZFUO6z1XLIN9cdMbNoZZdEhPfaFcfuWK0smRi/SId0Ml6jhFqmcxcb9ow=="
    )
    import base64

    assert mosquitto.password_line("a", "testtest", base64.b64decode("fBUnNSVwbS8JEWHS")) == line


def test_a_tablet_gets_at_its_own_topics_only():
    lines = mosquitto.access_lines("kiolauncher-abcd", "kiolauncher/abcd", "kiolauncher_abcd").splitlines()
    assert lines == [
        "user kiolauncher-abcd",
        "topic readwrite kiolauncher/abcd/#",
        "topic write homeassistant/+/kiolauncher_abcd/#",
        "topic read homeassistant/status",
    ]
