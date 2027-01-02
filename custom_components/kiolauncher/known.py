# SPDX-License-Identifier: GPL-3.0-or-later
"""What the broker knows of a tablet that was set up before the integration came."""

from __future__ import annotations

import asyncio
import json
import re

from homeassistant.components import mqtt
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .signing import Seen, Signer
from .tablet import now_ms

# How a message ends that carries a signature, whoever made it.
_END = re.compile(r',"t":(\d{1,15}),"s":"[0-9a-f]{64}"\}\Z')
_MARKS = re.compile(r"([\\`*_{}\[\]()<>#!|~:.&])")
_NAME = 60
_STEP = 0.5
_STEPS = 10
_AGAIN = 4


def newest(messages: dict[str, str]) -> str | None:
    """Return the topic of what was signed last. Older ones may be from before the tablet had its present key."""
    times = {topic: int(found[1]) for topic, text in messages.items() if (found := _END.search(text))}
    return max(times, key=times.__getitem__) if times else None


def fits(key: str, messages: dict[str, str]) -> bool | None:
    """Return whether the tablet signs with this key, or None if it has signed nothing."""
    topic = newest(messages)
    return None if topic is None else Seen(key).genuine(topic, messages[topic]) is not None


def is_plain(config: str) -> bool:
    """Return whether the tablet says it reaches Home Assistant without encryption.

    If it says nothing, a warning is better than none.
    """
    try:
        fields = json.loads(config)
    except (ValueError, RecursionError):
        return True
    return not isinstance(fields, dict) or "ha_url" not in fields or str(fields["ha_url"] or "").casefold().startswith("http:")


def as_text(name: str) -> str:
    """Return a name that came over the broker so that Markdown shows it as it is, and not as a link."""
    return _MARKS.sub(r"\\\1", " ".join(name.split())[:_NAME])


async def answers(hass: HomeAssistant, topic: str, key: str) -> bool:
    """Return whether the tablet takes a command signed with this key, and says so with the same one.

    One that signs nothing yet can only be asked. And somebody at the broker may have left a message there that looks newer.
    """
    command, state = f"{topic}/set/check_signature", f"{topic}/state/signature"
    seen = Seen(key)
    fine = asyncio.Event()

    @callback
    def hear(message: mqtt.ReceiveMessage) -> None:
        if not message.retain and (said := seen.fresh(state, str(message.payload), now_ms())) and said.get("state") == "OK":
            fine.set()

    stop = None
    try:
        stop = await mqtt.async_subscribe(hass, state, hear, 1)
        signer = Signer(key)
        for attempt in range(_STEPS):
            if fine.is_set():
                break
            if attempt % _AGAIN == 0:
                # Again, because the first answer may come before we are heard to listen.
                await mqtt.async_publish(hass, command, signer.envelope(command, "PRESS", now_ms()), 1, False)
            await asyncio.sleep(_STEP)
    except HomeAssistantError:
        return False
    finally:
        if stop:
            stop()
    return fine.is_set()


async def listen(hass: HomeAssistant, topic: str) -> tuple[dict[str, str], bool]:
    """Return what the tablet has signed last on each of its topics, and whether its way to Home Assistant is open to read.

    The broker keeps all this, so the tablet need not be there at the moment.
    """
    signed: dict[str, str] = {}
    config = [""]

    @callback
    def hear(message: mqtt.ReceiveMessage) -> None:
        if message.topic == f"{topic}/config":
            config[0] = str(message.payload)
        elif message.payload:
            signed[message.topic] = str(message.payload)

    stops = []
    try:
        for what in ("config", "signed/+"):
            stops.append(await mqtt.async_subscribe(hass, f"{topic}/{what}", hear, 1))
        for _ in range(_STEPS):
            await asyncio.sleep(_STEP)
            if signed and config[0]:
                # The rest of them arrives together with these.
                await asyncio.sleep(_STEP)
                break
    except HomeAssistantError:
        # Without a connection of our own nothing arrives either, and that is what is said then.
        return {}, True
    finally:
        for stop in stops:
            stop()
    return signed, is_plain(config[0])
