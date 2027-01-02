# SPDX-License-Identifier: GPL-3.0-or-later
"""A real Home Assistant without a user interface, and a broker that only exists here."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
from homeassistant import auth, bootstrap, config_entries, loader
from homeassistant.components import mqtt
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.kiolauncher import releases
from custom_components.kiolauncher.const import DOMAIN, HOUSE
from custom_components.kiolauncher.signing import Signer, mac
from custom_components.kiolauncher.tablet import now_ms

KEY = "4f" * 32


class Broker:
    """Passes messages on at once and keeps what was sent."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.is_on = True
        self.sent: list[tuple[str, str, bool]] = []
        self.ears: list[tuple[str, object]] = []
        # What it keeps for whoever asks later.
        self.kept: dict[str, str] = {}
        # What a tablet has against changes of its settings, by its topic.
        self.refusals: dict[str, str] = {}

    async def subscribe(self, hass, topic, ear, qos=0, encoding="utf-8"):
        self.ears.append((topic, ear))
        for known, payload in list(self.kept.items()):
            if matches(topic, known):
                ear(SimpleNamespace(topic=known, payload=payload, retain=True))
        return lambda: self.ears.remove((topic, ear))

    async def publish(self, hass, topic, payload, qos=0, retain=False, encoding="utf-8", **more):
        self.sent.append((topic, payload, retain))
        if retain and not payload:
            self.kept.pop(topic, None)
        if topic.endswith("/config/set"):
            base = topic.removesuffix("/config/set")
            self.say(f"{base}/config/error", self.refusals.get(base, ""))

    @callback
    def say(self, topic: str, payload: str, retain: bool = False) -> None:
        for wanted, ear in list(self.ears):
            if matches(wanted, topic):
                ear(SimpleNamespace(topic=topic, payload=payload, retain=retain))


def matches(wanted: str, topic: str) -> bool:
    ours, theirs = wanted.split("/"), topic.split("/")
    for i, part in enumerate(ours):
        if part == "#":
            return True
        if i >= len(theirs) or part not in ("+", theirs[i]):
            return False
    return len(ours) == len(theirs)


class FakeTablet:
    """The launcher's side of the broker."""

    def __init__(self, broker: Broker, device_id: str, key: str = KEY, topic: str | None = None) -> None:
        self.broker, self.id, self.key = broker, device_id, key
        self.topic = topic or f"kiolauncher/{device_id}"

    def sealed(self, what: str, fields: dict, time: int | None = None) -> str:
        time = now_ms() if time is None else time
        text = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))[:-1]
        text += ("" if text == "{" else ",") + f'"t":{time}'
        return text + f',"s":"{mac(self.key, f"{self.topic}/{what}", time, text)}"}}'

    def announce(self) -> None:
        """Leave what the launcher announces at the broker: the topic follows its prefix, the device does not."""
        node = f"kiolauncher_{self.id}" if self.topic == f"kiolauncher/{self.id}" else self.topic
        said = {"availability_topic": f"{self.topic}/availability", "device": {"identifiers": [f"kiolauncher_{self.id}"]}}
        self.broker.kept[f"homeassistant/select/{node}/mode/config"] = json.dumps(said)

    def say(self, what: str, payload: str) -> None:
        self.broker.say(f"{self.topic}/{what}", payload)

    def report(self, what: str, fields: dict, time: int | None = None) -> None:
        self.say(what, self.sealed(what, fields, time))

    def heard(self, what: str) -> list:
        """What was sent to this topic, after a look at the signature."""
        texts = []
        for topic, payload, retain in self.broker.sent:
            if topic == f"{self.topic}/{what}":
                assert not retain
                envelope = json.loads(payload)
                assert envelope["s"] == mac(self.key, topic, envelope["t"], envelope["p"])
                texts.append(json.loads(envelope["p"]) if envelope["p"][:1] in "[{" else envelope["p"])
        return texts


def make_entry(domain: str, data: dict | None = None, options: dict | None = None, unique_id=None, title="", **more):
    return config_entries.ConfigEntry(
        data=data or {}, discovery_keys=MappingProxyType({}), domain=domain, minor_version=1, options=options or {},
        source=config_entries.SOURCE_USER, subentries_data=more.pop("subentries_data", None), title=title or domain,
        unique_id=unique_id, version=1, **more,
    )


@pytest.fixture
async def hass(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> AsyncIterator[HomeAssistant]:
    (tmp_path / "custom_components").symlink_to(Path(__file__).parent.parent / "custom_components")
    hass = HomeAssistant(str(tmp_path))
    hass.config.config_dir = str(tmp_path)
    hass.config.skip_pip = True
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    loader.async_setup(hass)
    await bootstrap.async_load_base_functionality(hass)
    hass.auth = await auth.auth_manager_from_config(hass, [], [])
    hass.set_state(CoreState.running)
    hass.config.components.update({"frontend", "http", "lovelace", "mqtt", "repairs"})
    hass.http = SimpleNamespace(register_view=lambda view: None)
    assert await async_setup_component(hass, "homeassistant", {})
    yield hass
    await hass.async_stop(force=True)
    # What Home Assistant says will stop working stops the work here at once.
    assert "will stop working" not in caplog.text
    # A plain function given to a timer runs beside the event loop, where nothing of Home Assistant may be touched.
    assert "from a thread other than" not in caplog.text


@pytest.fixture
async def broker(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Broker:
    made = Broker(hass)

    async def ready(hass):
        return True

    monkeypatch.setattr(mqtt, "async_subscribe", made.subscribe)
    monkeypatch.setattr(mqtt, "async_publish", made.publish)
    monkeypatch.setattr(mqtt, "async_wait_for_mqtt_client", ready)
    monkeypatch.setattr(mqtt, "is_connected", lambda hass: made.is_on)
    entry = make_entry("mqtt", {"broker": "broker.example"})
    hass.config_entries._entries[entry.entry_id] = entry
    object.__setattr__(entry, "state", config_entries.ConfigEntryState.LOADED)
    made.entry = entry

    async def newest(hass):
        return "0.5.0"

    monkeypatch.setattr(releases, "newest", newest)
    return made


@pytest.fixture
async def add_tablet(hass: HomeAssistant, broker: Broker):
    """Returns a function that adds a tablet with its entry and gives both sides of it."""

    async def add(device_id="k3m8p2q7", name="Kitchen", area: str | None = None, options: dict | None = None, **data):
        fake = FakeTablet(broker, device_id, topic=data.get("topic"))
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=broker.entry.entry_id, identifiers={("mqtt", f"kiolauncher_{device_id}")}, name=name,
        )
        if area:
            dr.async_get(hass).async_update_device(device.id, area_id=area)
        entry = make_entry(DOMAIN, {"device_id": device_id, "topic": fake.topic, "key": KEY, **data}, options, device_id, name)
        await hass.config_entries.async_add(entry)
        await hass.async_block_till_done()
        assert entry.state is config_entries.ConfigEntryState.LOADED, entry.reason
        fake.say("availability", "online")
        return fake, hass.data[HOUSE].tablets[entry.entry_id]

    return add


@pytest.fixture
async def house(hass, add_tablet):
    """Two tablets and the entry for both, which the first one has made."""
    one, first = await add_tablet()
    other, second = await add_tablet("m4n5b6v7", "Hall")
    await hass.async_block_till_done()
    made = hass.data[HOUSE]
    assert made.entry is not None
    return made, one, other, first, second


async def walk(flows, handler, context, *answers):
    """Go through an assistant; a text chooses from a menu."""
    result = await flows.async_init(handler, context=context)
    for answer in answers:
        given = {"next_step_id": answer} if isinstance(answer, str) else answer
        result = await flows.async_configure(result["flow_id"], given)
    return result


async def add_part(hass, house, kind, *answers):
    result = await walk(hass.config_entries.subentries, (house.entry.entry_id, kind), {"source": "user"}, *answers)
    await hass.async_block_till_done()
    return result


__all__ = ["KEY", "Broker", "FakeTablet", "Signer", "add_part", "make_entry", "walk"]
