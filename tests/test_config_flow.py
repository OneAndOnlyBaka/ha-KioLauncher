# SPDX-License-Identifier: GPL-3.0-or-later
"""The assistant from the first question to the last, with a tablet and a broker that only pretend."""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import probatio as vol
import pytest
from homeassistant.auth import auth_manager_from_config
from homeassistant.auth.providers.homeassistant import async_get_provider
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.kiolauncher import access, async_setup, config_flow, mosquitto
from custom_components.kiolauncher.api import CannotConnect, Refused, SessionOver, WrongCode
from custom_components.kiolauncher.broker import Answer, Seen
from custom_components.kiolauncher.const import DOMAIN, HOUSE, HOUSE_ID
from custom_components.kiolauncher.house import the_house
from custom_components.kiolauncher.leftovers import Unfinished
from custom_components.kiolauncher.tablet import mqtt_device
from tests.conftest import KEY, FakeTablet

REAL = {"create": access.create, "remove": access.remove}
CODE = "0K10-T4VN-CH3R"
PRINT = ":".join(["AB"] * 32)
TEXTS = json.loads((Path(__file__).parent.parent / "custom_components/kiolauncher/translations/en.json").read_text())


class FakeClient:
    """The setup page of a tablet."""

    def __init__(self) -> None:
        self.host = "192.0.2.10"
        self.paired = False
        self.is_on = True
        self.changes: list[dict] = []
        self.mqtt: list[dict] = [{"state": "off"}]
        self.home = "ok"
        self.signature_state = {}
        self.answers = True
        self.problem = None
        self.has_password = False
        self.device_id = "k3m8p2q7"
        # Settings only some tablets have, and the rest of the status.
        self.more: dict = {}
        self.phone: list[dict] = [{"state": "ready"}]
        self.microphone = True
        # Where its photos come from; a launcher that says nothing about it cannot be told.
        self.photo_state: str | None = None
        self.photo_sources: list[str] = []
        self.photos_open = True
        self.restored: list[dict] = []

    async def pair(self, code):
        if self.problem:
            raise self.problem
        assert code == "0K10T4VNCH3R"
        self.paired = True
        return self.device_id

    async def tablet(self):
        return {"device_id": self.device_id, "topic": f"kiolauncher/{self.device_id}", "name": "Tablet", "version": "0.4.0"} | (
            {"photos": self.photo_state} if self.photo_state else {}
        )

    async def status(self):
        return {
            "mqtt": self.mqtt.pop(0) if len(self.mqtt) > 1 else self.mqtt[0],
            "signature": self.signature_state,
            "phone": self.phone.pop(0) if len(self.phone) > 1 else self.phone[0],
            "permissions": {"microphone": self.microphone},
        }

    async def settings(self):
        return {"mode": {}, "remote_config": {}, "device_name": {}, "night_schedule": {}, **self.more}

    async def change(self, settings):
        self.changes.append(settings)
        if "sip_cert" in settings:
            self.phone = [{"state": "ready"}]
        # As the tablet does: a password was meant for the server with the certificate of before.
        self.has_password = "mqtt_password" in settings or (self.has_password and "mqtt_cert" not in settings)
        return []

    async def home_assistant(self):
        return self.home

    async def restore(self, backup, *, replaces):
        assert replaces
        self.restored.append(backup)
        self.device_id = backup["tablet"]["device_id"]
        return []

    async def photos(self, source):
        if not self.photos_open:
            raise Refused("cannot open")
        self.photo_sources.append(source)

    async def signature(self, renew=False):
        return f"kiolauncher/{self.device_id}", KEY

    async def off(self):
        self.is_on = self.paired = False

    @property
    def sent(self) -> dict:
        return {name: value for change in self.changes for name, value in change.items()}


@pytest.fixture
async def world(hass, broker, monkeypatch):
    seen = [Seen(Answer.REFUSED, PRINT), Seen(Answer.OK, PRINT)]
    made = SimpleNamespace(patch=monkeypatch, client=FakeClient(), seen=seen, looked=[], users=[])

    # Answers a signed command as the tablet does; what the broker has kept and what others say does not count.
    tablet = made.tablet = FakeTablet(broker, "k3m8p2q7")
    publish = config_flow.mqtt.async_publish

    async def answer(hass, topic, payload, qos=0, retain=False):
        await publish(hass, topic, payload, qos, retain)
        if not topic.startswith(f"{tablet.topic}/"):
            return
        broker.say(f"{tablet.topic}/state/signature", tablet.sealed("state/signature", {"state": "OK"}), True)
        tablet.say("state/signature", '{"state":"OK"}')
        if made.client.answers:
            assert tablet.heard("set/check_signature")[-1] == "PRESS"
            tablet.report("state/signature", {"state": "OK"})

    monkeypatch.setattr(config_flow.mqtt, "async_publish", answer)

    async def look(host, port, **more):
        made.looked.append((host, port, more))
        return made.seen.pop(0) if len(made.seen) > 1 else made.seen[0]

    async def create(hass, name):
        made.users.append(name)
        return "user-1", "made-token"

    async def remove(hass, user_id):
        made.users.append(f"-{user_id}")

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(config_flow, "SetupClient", lambda session, host: made.client)
    async def is_verified(host, port, fingerprint):
        return made.verified

    made.verified = True
    monkeypatch.setattr(config_flow.broker, "look", look)
    monkeypatch.setattr(config_flow.broker, "is_verified", is_verified)
    monkeypatch.setattr(config_flow.asyncio, "sleep", no_wait)
    monkeypatch.setattr(config_flow, "async_sign_path", lambda hass, path, expiration: path)
    monkeypatch.setattr(access, "create", create)
    monkeypatch.setattr(access, "remove", remove)
    return made


class Assistant:
    """Goes through the steps and checks that each has its texts."""

    def __init__(self, hass) -> None:
        self.hass = hass
        self.at: dict = {}

    async def begin(self, source="user", **more):
        context = {"source": source, **more.pop("context", {})}
        self.at = await self.hass.config_entries.flow.async_init(DOMAIN, context=context, **more)
        return self.check()

    async def go(self, step: str | None = None, **given):
        given = {"next_step_id": step} if step else given
        self.at = await self.hass.config_entries.flow.async_configure(self.at["flow_id"], given)
        for _ in range(5):
            if self.at["type"] is not FlowResultType.SHOW_PROGRESS:
                break
            await self.hass.async_block_till_done()
            self.at = self.hass.config_entries.flow.async_get(self.at["flow_id"])
            self.at = await self.hass.config_entries.flow.async_configure(self.at["flow_id"])
        return self.check()

    def check(self):
        texts, at = TEXTS["config"], self.at
        if at["type"] is FlowResultType.ABORT:
            assert at["reason"] in texts["abort"]
        elif at["type"] in (FlowResultType.FORM, FlowResultType.MENU):
            step = texts["step"][at["step_id"]]
            asked = set(re.findall(r"{(\w+)}", step["title"] + step.get("description", "")))
            assert asked <= set(at["description_placeholders"] or {}), at["step_id"]
            if at["type"] is FlowResultType.MENU:
                assert set(at["menu_options"]) <= set(step["menu_options"]), at["step_id"]
            else:
                assert {str(key) for key in at["data_schema"].schema} == set(step.get("data", {})), at["step_id"]
                assert set((at["errors"] or {}).values()) <= set(texts["error"])
        return at["step_id"] if "step_id" in at else at.get("reason", at["type"])


async def to_the_broker(hass) -> Assistant:
    flow = Assistant(hass)
    assert await flow.begin() == "user"
    assert await flow.go("pair") == "pair"
    if await flow.go(host="https://192.0.2.10:8765/", code=CODE.lower()) == "connected":
        await flow.go("place")
    assert flow.at["step_id"] == "place"
    assert await flow.go(name="Kitchen panel", role="alarm_clock") == "broker"
    return flow


async def to_home(hass) -> Assistant:
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "login"
    assert await flow.go("known_login") == "known_login"
    assert await flow.go(username="kio", password="pw") == "home_assistant"
    return flow


async def test_all_the_way(hass, world):
    area = ar.async_get(hass).async_create("Kitchen")
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code="short") == "pair"
    assert flow.at["errors"] == {"code": "code_form"}
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go(name="Kitchen panel", role="alarm_clock", area=area.id)
    await flow.go(host="broker.example", port=8883)
    # Its certificate is home-made: the tablet asks, and it is the one we have seen.
    world.client.mqtt = [{"state": "failed", "certificate": PRINT}, {"state": "connecting"}, {"state": "connected"}]
    assert await flow.go("new_login") == "new_login"
    assert "kiolauncher-k3m8p2q7:$7$101$" in flow.at["description_placeholders"]["line"]
    assert await flow.go() == "home_assistant"
    assert world.looked[-1][2]["expected"] == PRINT
    assert await flow.go(url="https://home.example.org/", dashboard="", create=True) == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = flow.at["result"]
    assert entry.title == "Kitchen panel"
    assert entry.unique_id == "k3m8p2q7"
    assert entry.options == {"role": "alarm_clock"}
    assert entry.data["user_id"] == "user-1"
    assert "made-token" not in str(entry.data)
    sent = world.client.sent
    assert sent["mqtt_cert"] == PRINT
    assert world.client.has_password
    assert sent["mqtt_password"] not in str(entry.data)
    assert sent["mqtt_tls"] is True
    assert sent["allow_plain"] is False
    assert sent["ha_url"] == "https://home.example.org"
    assert sent["night_schedule"] is True
    assert not world.client.is_on
    assert world.users == ["KioLauncher Kitchen panel"]


def signing_file(hass):
    return Path(hass.config.path("custom_templates/kiolauncher.jinja")).read_text()


async def test_the_file_for_signing_is_there_before_the_entities(hass, world):
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "failed"}]
    await flow.go(url="https://home.example", dashboard="", create=True)
    file = signing_file(hass)
    assert "macro kio_valid" in file
    assert "@LINE@" not in file


async def test_another_certificate_is_never_accepted(hass, world):
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "failed", "certificate": "CD" * 32}]
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "trouble_other_certificate"
    assert "mqtt_cert" not in world.client.sent
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert not world.client.is_on
    assert world.users[-1] == "-user-1"


async def test_nobody_gets_the_login_unseen(hass, world, add_tablet):
    world.verified = False
    world.seen = [Seen(Answer.OK, PRINT)]
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "broker_certificate"
    assert flow.at["description_placeholders"]["fingerprint"] == PRINT
    assert await flow.go(confirm=False) == "broker_certificate"
    assert all("password" not in more for _, _, more in world.looked)
    assert await flow.go(confirm=True) == "login"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    # Accepted for one tablet it is good for the next, at the same place only.
    await add_tablet("m4n5b6v7", "Hall", broker={"host": "broker.example", "port": 8883, "certificate": PRINT})
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8884) == "broker_certificate"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "login"


async def test_the_certificate_made_here_needs_no_comparing(hass, world):
    world.verified = False
    world.seen = [Seen(Answer.NO_TLS)]
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    await flow.go("secure")
    (made,) = hass.data[HOUSE].downloads.values()
    world.seen = [Seen(Answer.OK, mosquitto.fingerprint(made))]
    assert await flow.go() == "login"


async def test_an_account_of_an_attempt_before_does_not_stay(hass, world):
    made = []

    async def create(hass, name):
        made.append(f"user-{len(made) + 1}")
        world.users.append(made[-1])
        return made[-1], f"token-{len(made)}"

    world.patch.setattr(access, "create", create)
    flow = await to_home(hass)
    world.client.home = "unreachable"
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://wrong.example", dashboard="", create=True) == "trouble_home_unreachable"
    await flow.go("home_assistant")
    assert await flow.go(url="https://wrong.example", dashboard="", create=True) == "trouble_home_unreachable"
    assert world.client.sent["ha_token"] == "token-2"
    assert world.users == ["user-1", "user-2", "-user-1"]
    world.client.home = "ok"
    await flow.go("home_assistant")
    assert await flow.go(url="https://home.example", dashboard="", create=False, token="typed") == FlowResultType.CREATE_ENTRY
    assert world.users[3:] == ["-user-2"]
    assert "user_id" not in flow.at["result"].data


async def test_an_exception_that_is_kept_is_still_seen(hass, world):
    world.client.mqtt = [{"state": "connected"}]
    world.client.more = {"mqtt_tls": {"value": False}, "ha_url": {"value": "http://home.example:8123"}}
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code=CODE) == "connected"
    assert await flow.go("keep") == "place"
    assert await flow.go(name="Kitchen panel", role="wall") == FlowResultType.CREATE_ENTRY
    assert flow.at["result"].data["plain"] == ["home_assistant", "mqtt"]
    assert "allow_plain" not in world.client.sent


async def test_a_broker_only_the_tablet_reaches(hass, world):
    world.seen = [Seen(Answer.UNREACHABLE)]
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "unreachable"
    assert await flow.go("login") == "login"
    await flow.go("known_login")
    assert await flow.go(username="kio", password="pw") == "home_assistant"
    world.client.mqtt = [{"state": "failed", "certificate": PRINT}, {"state": "connected"}]
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "certificate"
    assert "mqtt_cert" not in world.client.sent
    assert await flow.go(confirm=False) == "certificate"
    world.client.mqtt = [{"state": "failed", "certificate": PRINT}, {"state": "connected"}]
    assert await flow.go(confirm=True) == FlowResultType.CREATE_ENTRY
    assert world.client.sent["mqtt_cert"] == PRINT
    # The account made at the first attempt serves the second as well.
    assert world.users == ["KioLauncher Kitchen panel"]


async def test_without_encryption_only_after_a_yes(hass, world):
    world.seen = [Seen(Answer.NO_TLS)]
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "no_tls"
    assert await flow.go("secure") == "secure"
    assert await flow.go() == "no_tls"
    assert await flow.go("plain_broker") == "plain_broker"
    assert await flow.go(confirm=False) == "plain_broker"
    assert await flow.go(confirm=True) == "login"
    world.seen = [Seen(Answer.OK)]
    await flow.go("known_login")
    await flow.go(username="kio", password="pw")
    assert world.looked[-1][:2] == ("broker.example", 1883)
    assert await flow.go(url="http://home.example.org", dashboard="", create=True) == "plain_home"
    assert world.client.changes == []
    world.client.mqtt = [{"state": "unprotected"}, {"state": "connected"}]
    assert await flow.go(confirm=True) == FlowResultType.CREATE_ENTRY
    assert world.client.sent["allow_plain"] is True
    # The next tablet is asked again.
    data = flow.at["result"].data
    assert data["plain"] == ["home_assistant", "mqtt"]
    assert data["broker"] is None
    assert data["ha_url"] is None


@pytest.mark.parametrize(
    ("home", "signature", "step"),
    [
        ("bad_token", None, "trouble_home_bad_token"),
        ("unreachable", None, "trouble_home_unreachable"),
        ("bad_certificate", None, "trouble_home_bad_certificate"),
        ("plain", None, "trouble_home_plain"),
        ("no_token", None, "trouble"),
        ("ok", {}, "trouble_other_broker"),
        ("ok", {"last": "clock_off", "seconds": 90}, "trouble_clock_off"),
    ],
)
async def test_what_does_not_work_is_said(hass, world, home, signature, step):
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = home
    world.client.signature_state = signature or {}
    world.client.answers = signature is None
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == step
    assert world.client.is_on
    world.client.home, world.client.signature_state, world.client.answers = "ok", {}, True
    assert await flow.go("apply") == FlowResultType.CREATE_ENTRY


async def test_the_page_goes_off_when_somebody_gives_up(hass, world):
    flow = await to_the_broker(hass)
    assert world.client.is_on
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert not world.client.is_on


@pytest.mark.parametrize(
    ("problem", "field"), [(CannotConnect(), "host"), (WrongCode(), "base"), (SessionOver(), "base"), (Refused("busy"), "base")]
)
async def test_no_way_in(hass, world, problem, field):
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    world.client.problem = problem
    assert await flow.go(host="192.0.2.10", code=CODE) == "pair"
    assert flow.at["errors"] == {field: problem.key}


async def test_a_tablet_that_works_keeps_its_connections(hass, world):
    world.client.mqtt = [{"state": "connected"}]
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code=CODE) == "connected"
    assert await flow.go("keep") == "place"
    assert await flow.go(name="Tablet", role="wall") == FlowResultType.CREATE_ENTRY
    assert not {"mqtt_host", "ha_url", "ha_token", "allow_plain"} & set(world.client.sent)
    assert world.users == []
    assert not world.client.is_on


def announced(device_id: str) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address="192.0.2.10", ip_addresses=[], port=8765, hostname="t.local.", type="_kiolauncher._tcp.local.",
        name="t", properties={"id": device_id, "api": "1"},
    )


async def test_found_by_itself(hass, world):
    flow = Assistant(hass)
    assert await flow.begin("zeroconf", data=announced("k3m8p2q7")) == "pair"
    second = Assistant(hass)
    assert await second.begin("zeroconf", data=announced("k3m8p2q7")) == "already_in_progress"
    assert await second.begin("zeroconf", data=announced("../x")) == "not_a_tablet"


async def test_set_up_again(hass, world, add_tablet):
    _, tablet = await add_tablet(user_id="gone")
    world.client.mqtt = [{"state": "connected"}]
    flow = Assistant(hass)
    context = {"entry_id": tablet.entry.entry_id}
    assert await flow.begin("reconfigure", context=context) == "pair"
    world.client.device_id = "m4n5b6v7"
    assert await flow.go(host="192.0.2.10", code=CODE) == "another_tablet"
    world.client.device_id = "k3m8p2q7"
    await flow.begin("reconfigure", context=context)
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    assert await flow.go(name="New name", role="desk") == "set_up_again"
    assert tablet.entry.title == "New name"
    assert tablet.entry.options["role"] == "desk"


TOPIC = "kiolauncher/k3m8p2q7"


def kept(world, broker, key=KEY, at=None, what="signed/alarms", ha_url="https://home.example.org"):
    """What the broker has kept of a tablet that was set up without the integration."""
    signer = FakeTablet(broker, "k3m8p2q7", key)
    broker.kept[f"{TOPIC}/{what}"] = signer.sealed(what, {"alarms": []}, at)
    broker.kept[f"{TOPIC}/config"] = json.dumps({"ha_url": ha_url})


async def by_hand(hass, **given):
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("by_hand")
    return flow, await flow.go(**{"topic": TOPIC, "key": KEY, "encrypted": True} | given)


async def test_by_hand(hass, world, broker):
    kept(world, broker)
    flow, _ = await by_hand(hass, topic="a b")
    assert flow.at["errors"] == {"topic": "topic_form"}
    await flow.go(topic=TOPIC, key="x", encrypted=True)
    assert flow.at["errors"] == {"key": "key_form"}
    assert await flow.go(topic=TOPIC, key=KEY.upper(), encrypted=True) == FlowResultType.CREATE_ENTRY
    entry = flow.at["result"]
    assert (entry.unique_id, entry.title, entry.data["plain"]) == ("k3m8p2q7", "k3m8p2q7", [])
    assert (await by_hand(hass))[1] == "already_configured"


async def test_a_wrong_key_changes_nothing(hass, world, broker):
    file = Path(hass.config.config_dir) / "custom_templates/kiolauncher.jinja"
    before = file.read_text() if file.exists() else None
    world.client.answers = False
    flow, _ = await by_hand(hass)
    assert flow.at["errors"] == {"topic": "nothing_heard"}
    kept(world, broker)
    await flow.go(topic=TOPIC, key="5e" * 32, encrypted=True)
    assert flow.at["errors"] == {"key": "key_wrong"}
    await hass.async_block_till_done()
    assert (file.read_text() if file.exists() else None) == before
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_a_key_of_before_does_not_fit_any_more(hass, world, broker):
    # Some topics are signed anew only when something happens there.
    kept(world, broker, "5e" * 32, 1_000, "signed/motion")
    kept(world, broker, KEY, 2_000)
    world.client.answers = False
    flow, _ = await by_hand(hass, key="5e" * 32)
    assert flow.at["errors"] == {"key": "key_wrong"}
    assert (await by_hand(hass))[1] == FlowResultType.CREATE_ENTRY


async def test_a_tablet_that_signs_nothing_yet_is_asked(hass, world, broker):
    flow, at = await by_hand(hass)
    assert at == FlowResultType.CREATE_ENTRY
    # It said nothing about its way to Home Assistant either.
    assert flow.at["result"].data["plain"] == ["home_assistant"]


async def test_a_forged_message_does_not_keep_the_right_key_out(hass, world, broker):
    kept(world, broker)
    kept(world, broker, "5e" * 32, 999_999_999_999_999, "signed/motion")
    assert (await by_hand(hass))[1] == FlowResultType.CREATE_ENTRY


async def test_a_pairing_under_way_is_not_ended(hass, world, broker):
    kept(world, broker)
    await to_the_broker(hass)
    assert (await by_hand(hass))[1] == "already_in_progress"
    assert len(hass.config_entries.flow.async_progress()) == 1
    assert world.client.is_on


async def test_by_hand_sees_a_pairing_of_a_tablet_with_a_topic_of_its_own(hass, world, broker):
    world.client.mqtt = [{"state": "connected"}]
    world.tablet.topic = "wall1"
    world.tablet.announce()

    async def tablet():
        return {"device_id": "k3m8p2q7", "topic": "wall1", "name": "Tablet", "version": "0.4.0"}

    async def signature(renew=False):
        return "wall1", KEY

    world.client.tablet, world.client.signature = tablet, signature
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    assert (await by_hand(hass, topic="wall1"))[1] == "already_in_progress"
    assert await flow.go(name="Tablet", role="wall") == FlowResultType.CREATE_ENTRY
    (entry,) = the_house(hass).tablet_entries()
    assert (entry.unique_id, entry.data["topic"]) == ("k3m8p2q7", "wall1")


@pytest.mark.parametrize("topic", ["firehd8", "Wall_1"])
async def test_by_hand_with_a_topic_of_its_own(hass, world, broker, topic):
    in_home_assistant(hass, broker)
    world.tablet.topic = topic
    # Nothing is stored before it is known which tablet that is.
    flow, _ = await by_hand(hass, topic=topic)
    assert flow.at["errors"] == {"topic": "nothing_heard"}
    world.tablet.announce()
    assert await flow.go(topic=topic, key=KEY, encrypted=True) == FlowResultType.CREATE_ENTRY
    entry = flow.at["result"]
    assert (entry.unique_id, entry.data["device_id"], entry.data["topic"]) == ("k3m8p2q7", "k3m8p2q7", topic)
    assert entry.title == "Hall panel"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED, entry.reason
    assert (await by_hand(hass, topic=topic))[1] == "already_configured"


async def test_a_topic_of_its_own_by_code(hass, world, broker):
    area = ar.async_get(hass).async_create("Hall")
    in_home_assistant(hass, broker, area=area.id)
    world.tablet.topic = "firehd8"
    world.client.mqtt = [{"state": "connected"}]

    async def tablet():
        return {"device_id": "k3m8p2q7", "topic": "firehd8", "name": "Tablet", "version": "0.4.0"}

    async def signature(renew=False):
        return "firehd8", KEY

    world.client.tablet, world.client.signature = tablet, signature
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    assert suggested(flow)["name"] == "Hall panel"
    assert suggested(flow)["area"] == area.id
    assert await flow.go(name="Hall panel", role="wall") == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert flow.at["result"].state is ConfigEntryState.LOADED, flow.at["result"].reason


async def test_no_tablet_takes_the_place_of_the_house(hass, world, broker):
    flow = Assistant(hass)
    assert await flow.begin("mqtt", data=at_the_broker(HOUSE_ID)) == "not_a_tablet"
    assert await flow.begin("zeroconf", data=announced(HOUSE_ID)) == "not_a_tablet"
    for topic in (HOUSE_ID, f"kiolauncher/{HOUSE_ID}"):
        assert (await by_hand(hass, topic=topic))[0].at["errors"] == {"topic": "topic_form"}


async def test_our_own_broker_is_away_while_the_key_is_checked(hass, world, broker, monkeypatch):
    async def gone(*args):
        raise HomeAssistantError

    monkeypatch.setattr(config_flow.mqtt, "async_subscribe", gone)
    flow, _ = await by_hand(hass)
    assert flow.at["errors"] == {"topic": "nothing_heard"}


async def test_by_hand_without_encryption_is_seen(hass, world, broker):
    kept(world, broker, ha_url="http://192.0.2.20:8123")
    flow, _ = await by_hand(hass, encrypted=False)
    assert flow.at["result"].data["plain"] == ["home_assistant", "mqtt"]


def in_home_assistant(hass, broker, area=None, **more):
    """The device of a tablet that is at the broker already, as somebody has named it."""
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=broker.entry.entry_id, identifiers={("mqtt", "kiolauncher_k3m8p2q7")}, name="Tablet"
    )
    registry.async_update_device(device.id, name_by_user="Hall panel", area_id=area)


async def test_by_hand_takes_the_name_from_home_assistant(hass, world, broker):
    kept(world, broker)
    in_home_assistant(hass, broker)
    flow, _ = await by_hand(hass)
    assert flow.at["title"] == "Hall panel"


def suggested(flow) -> dict:
    """What a form holds to begin with."""
    return {
        str(key): (key.description or {}).get("suggested_value") if key.default is vol.UNDEFINED else key.default()
        for key in flow.at["data_schema"].schema
    }


def in_use(world):
    world.client.mqtt = [{"state": "connected"}]
    world.client.more = {
        "mode": {"value": "desk"}, "remote_config": {"value": False}, "intercom_enabled": {"value": False},
        "mqtt_tls": {"value": True}, "ha_url": {"value": "https://home.example.org"},
    }


async def test_a_tablet_in_use_stays_as_it_is(hass, world, broker):
    in_use(world)
    area = ar.async_get(hass).async_create("Hall")
    in_home_assistant(hass, broker, area.id)
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    answers = suggested(flow)
    assert answers == {"name": "Hall panel", "area": area.id, "role": "desk"}
    assert await flow.go(**answers) == "remote"
    assert await flow.go("no_remote") == "intercom"
    assert suggested(flow) == {"on": False}
    assert await flow.go(on=False) == FlowResultType.CREATE_ENTRY
    assert world.client.sent == {"intercom_enabled": False}


async def test_a_tablet_in_use_changes_as_chosen(hass, world, broker):
    in_use(world)
    in_home_assistant(hass, broker)
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    await flow.go(name="Kitchen", role="wall")
    await flow.go("allow_remote")
    assert await flow.go(on=True) == FlowResultType.CREATE_ENTRY
    assert mqtt_device(hass, "k3m8p2q7").name_by_user == "Kitchen"
    assert world.client.sent == {"mode": "wall", "remote_config": True, "intercom_enabled": True, "device_name": "Kitchen"}


async def test_a_new_tablet_gets_good_values(hass, world):
    world.client.more = {"mode": {"value": "desk"}, "remote_config": {"value": False}, "intercom_enabled": {"value": False}}
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code=CODE) == "place"
    assert suggested(flow)["role"] == "wall"
    assert await flow.go(name="Tablet", role="wall") == "broker"


def at_the_broker(device_id="k3m8p2q7", payload="online") -> MqttServiceInfo:
    topic = f"kiolauncher/{device_id}/availability"
    return MqttServiceInfo(
        topic=topic, payload=payload, qos=0, retain=True, subscribed_topic="kiolauncher/+/availability", timestamp=0
    )


async def test_offered_because_it_is_at_the_broker(hass, world, broker):
    kept(world, broker)
    in_home_assistant(hass, broker)
    flow, other = Assistant(hass), Assistant(hass)
    assert await flow.begin("mqtt", data=at_the_broker()) == "found"
    assert flow.at["description_placeholders"] == {"name": "Hall panel"}
    assert await other.begin("mqtt", data=at_the_broker()) == "already_in_progress"
    assert await other.begin("mqtt", data=at_the_broker("m4n5b6v7", "offline")) == "not_a_tablet"
    assert await other.begin("mqtt", data=at_the_broker("x y")) == "not_a_tablet"
    await flow.go("by_hand")
    assert suggested(flow)["topic"] == TOPIC
    assert await flow.go(topic=TOPIC, key=KEY, encrypted=True) == FlowResultType.CREATE_ENTRY
    assert await other.begin("mqtt", data=at_the_broker()) == "already_configured"


async def test_an_offer_that_is_opened_again_has_both_ways(hass, world, broker):
    kept(world, broker)
    flow = Assistant(hass)
    await flow.begin("mqtt", data=at_the_broker())

    async def open_again():
        # What the browser does: it asks for the step the offer was left at.
        flow.at = await hass.config_entries.flow.async_configure(flow.at["flow_id"])
        return flow.at["step_id"]

    assert await open_again() == "found"
    for way in ("by_hand", "pair"):
        assert await flow.go(way) == way
        assert await open_again() == "found"
    # Also after a mistake, and what is typed wrong stays in the form while it is open.
    await flow.go("by_hand")
    await flow.go(topic=TOPIC, key="x", encrypted=True)
    assert (flow.at["step_id"], flow.at["errors"]) == ("by_hand", {"key": "key_form"})
    assert await open_again() == "found"
    await flow.go("by_hand")
    assert await flow.go(topic=TOPIC, key=KEY, encrypted=True) == FlowResultType.CREATE_ENTRY
    # No setup page was used, so nothing is said about one.
    assert "setup page" not in TEXTS["config"]["create_entry"][flow.at["description"]]


async def test_an_announced_tablet_stays_at_the_code(hass, world):
    flow = Assistant(hass)
    assert await flow.begin("zeroconf", data=announced("k3m8p2q7")) == "pair"
    assert (await hass.config_entries.flow.async_configure(flow.at["flow_id"]))["step_id"] == "pair"


async def test_an_offer_does_not_stand_in_the_way(hass, world, broker):
    kept(world, broker)
    await Assistant(hass).begin("mqtt", data=at_the_broker())
    # The address is known now, so this one is better.
    announcing = Assistant(hass)
    assert await announcing.begin("zeroconf", data=announced("k3m8p2q7")) == "pair"
    assert len(hass.config_entries.flow.async_progress()) == 1
    assert (await by_hand(hass))[1] == FlowResultType.CREATE_ENTRY
    assert not hass.config_entries.flow.async_progress()


async def test_an_offer_somebody_works_on_stays(hass, world):
    flow, announcing = Assistant(hass), Assistant(hass)
    await flow.begin("mqtt", data=at_the_broker())
    await flow.go("pair")
    assert await announcing.begin("zeroconf", data=announced("k3m8p2q7")) == "already_in_progress"
    assert hass.config_entries.flow.async_get(flow.at["flow_id"])


async def test_not_any_number_is_offered(hass, world):
    flow = Assistant(hass)
    assert [await flow.begin("mqtt", data=at_the_broker(f"k3m8p2q{i}")) for i in range(2, 10)] == ["found"] * 8
    assert [await flow.begin("mqtt", data=at_the_broker(f"m3m8p2q{i}")) for i in range(2, 6)] == ["found"] * 2 + ["too_many"] * 2


async def test_an_ignored_tablet_is_no_tablet(hass, world, broker):
    kept(world, broker)
    flow = Assistant(hass)
    assert await flow.begin("ignore", data={"unique_id": "k3m8p2q7", "title": "Tablet"}) == FlowResultType.CREATE_ENTRY
    assert await flow.begin("mqtt", data=at_the_broker()) == "already_configured"
    assert await the_house(hass).users() == set()
    # Whoever adds it all the same gets it.
    assert (await by_hand(hass))[1] == FlowResultType.CREATE_ENTRY
    assert [entry.source for entry in the_house(hass).tablet_entries()] == ["user"]


async def test_an_ignored_tablet_can_be_paired(hass, world):
    await Assistant(hass).begin("ignore", data={"unique_id": "k3m8p2q7", "title": "Tablet"})
    world.client.mqtt = [{"state": "connected"}]
    flow = Assistant(hass)
    await flow.begin("zeroconf", data=announced("k3m8p2q7"))
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("keep")
    assert await flow.go(name="Tablet", role="wall") == FlowResultType.CREATE_ENTRY
    assert [entry.source for entry in the_house(hass).tablet_entries()] == ["zeroconf"]


async def test_the_first_tablet_makes_the_entry_for_the_house(hass, add_tablet):
    area = ar.async_get(hass).async_create("Hall")
    _, tablet = await add_tablet(area=None)
    assert hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, HOUSE_ID)
    hass.config_entries.async_update_entry(tablet.entry, data={**tablet.entry.data, "area": area.id})
    await hass.config_entries.async_reload(tablet.entry.entry_id)
    await hass.async_block_till_done()
    assert tablet.area_name == "Hall"
    assert "area" not in tablet.entry.data
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_a_surprise_ends_the_waiting(hass, world):
    flow = await to_home(hass)

    async def broken(settings):
        raise RuntimeError

    world.client.change = broken
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "trouble"


async def test_our_own_broker_is_away(hass, world, broker):
    flow = await to_home(hass)
    broker.is_on = False
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "trouble_own_mqtt"
    broker.is_on = True
    assert await flow.go("apply") == FlowResultType.CREATE_ENTRY


PHONE = {"sip_server": {"value": ""}, "sip_password": {"stored": False}, "sip_door_number": {"value": ""}}


async def test_intercom_and_telephone(hass, world):
    world.client.more = {"intercom_enabled": {"value": False}, **PHONE}
    world.client.microphone = False
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example", dashboard="lovelace", create=True) == "intercom"
    # An alarm clock takes part only if somebody wants it.
    assert flow.at["data_schema"]({})["on"] is False
    assert await flow.go(on=True) == "microphone"
    assert await flow.go("microphone") == "microphone"
    assert await flow.go("without_microphone") == "phone"
    assert await flow.go("phone_account") == "phone_account"
    account = {"server": "pbx.example", "username": "tablet", "transport": "tls", "number": "31"}
    assert await flow.go(**account) == "phone_account"
    assert flow.at["errors"] == {"password": "no_password"}
    assert await flow.go(**account, password="sip-pw") == "phone_doors"
    assert await flow.go("phone_door") == "phone_door"
    assert await flow.go(slot="2") == "phone_door_fields"
    assert await flow.go(name="Street", number="20", buttons=["Open"]) == "phone_door_fields"
    assert flow.at["errors"] == {"buttons": "button_form"}
    assert await flow.go(name="Street", number="20", buttons=["Open=#1"]) == "phone_doors"
    assert flow.at["description_placeholders"]["doors"] == "Street"
    world.client.phone = [{"state": "failed", "certificate": PRINT}]
    assert await flow.go("doors_done") == "phone_certificate"
    assert await flow.go(confirm=True) == FlowResultType.CREATE_ENTRY
    sent = world.client.sent
    assert sent["intercom_enabled"] is True
    assert (sent["door2_number"], sent["door2_buttons"], sent["sip_cert"]) == ("20", ["Open=#1"], PRINT)
    assert sent["allow_plain"] is False
    options, kept = flow.at["options"], str(flow.at["data"]) + str(flow.at["options"])
    assert options["intercom"] == {
        "on": True, "reachable": {"mode": "never"}, "calls": {"mode": "always"}, "doors": {"mode": "never"},
    }
    assert options["sip_number"] == "31"
    assert "sip-pw" not in kept
    assert "#1" not in kept
    assert not world.client.is_on


async def test_a_telephone_without_encryption_or_without_luck(hass, world):
    world.client.more = PHONE
    world.client.phone = [{"state": "failed", "reason": "403 Forbidden"}]
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example", dashboard="lovelace", create=True) == "phone"
    assert await flow.go("phone_account") == "phone_account"
    assert await flow.go(server="pbx.example", username="tablet", password="pw", transport="udp") == "plain_phone"
    assert await flow.go(confirm=False) == "plain_phone"
    assert await flow.go(confirm=True) == "phone_doors"
    assert await flow.go("doors_done") == "trouble_phone_failed"
    assert flow.at["description_placeholders"]["detail"] == "403 Forbidden"
    # The telephone is no reason to let everything else go without encryption.
    assert world.client.sent["allow_plain"] is False
    assert await flow.go("no_phone") == FlowResultType.CREATE_ENTRY
    assert world.client.sent["allow_plain"] is False


async def test_a_telephone_that_works_is_left_alone(hass, world):
    world.client.more = PHONE | {"sip_enabled": {"value": True}, "sip_transport": {"value": "udp"}}
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example", dashboard="lovelace", create=True) == "phone"
    assert await flow.go("no_phone") == FlowResultType.CREATE_ENTRY
    assert world.client.sent["allow_plain"] is False
    assert "sip_server" not in world.client.sent
    assert flow.at["data"]["plain"] == ["phone"]


async def to_photos(hass, world, state="none") -> Assistant:
    world.client.photo_state = state
    hass.config.components.add("media_source")
    flow = await to_home(hass)
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "photos"
    return flow


async def test_photos_from_here(hass, world):
    flow = await to_photos(hass, world)
    assert flow.at["data_schema"]({}) == {"photos": True}
    assert await flow.go(photos=True) == FlowResultType.CREATE_ENTRY
    assert world.client.photo_sources == ["media-source://kiolauncher/tablet/k3m8p2q7"]
    assert flow.at["result"].data["photos"] is True
    assert not world.client.is_on


async def test_photos_chosen_at_the_tablet_stay(hass, world):
    flow = await to_photos(hass, world, "folder")
    assert flow.at["data_schema"]({}) == {"photos": False}
    assert await flow.go(photos=False) == FlowResultType.CREATE_ENTRY
    assert world.client.photo_sources == []


async def test_the_rest_works_without_photos(hass, world):
    flow = await to_photos(hass, world)
    world.client.photos_open = False
    assert await flow.go(photos=True) == "trouble_photos_failed"
    assert await flow.go("no_photos") == FlowResultType.CREATE_ENTRY
    assert "photos" not in flow.at["result"].data


async def test_a_new_tablet_takes_the_place_of_another(hass, world, add_tablet, broker):
    fake, old = await add_tablet("m4n5b6v7", "Hall", options={"role": "desk"}, user_id="user-old")
    fake.say("config", json.dumps({"color_theme": "ocean", "sip_door_buttons": ["Open=#1"], "background": "http://evil.example/x"}))
    fake.report("signed/alarms", {"alarms": [{"id": "a", "time": "07:00"}], "changed": {}, "deleted": {}})
    hass.data[HOUSE].archive.look()
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    # As long as it is there nothing can take its place.
    assert await flow.go(host="192.0.2.10", code=CODE) == "place"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    fake.say("availability", "offline")
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code=CODE) == "new"
    assert await flow.go("replace") == "replace"
    assert await flow.go(tablet=old.entry.entry_id) == "place"
    assert flow.at["data_schema"]({})["name"] == "Hall"
    await flow.go(name="Hall", role="desk")
    await flow.go(host="broker.example", port=8883)
    world.seen = [Seen(Answer.OK, PRINT)]
    await flow.go("new_login")
    assert flow.at["description_placeholders"]["line"].startswith("kiolauncher-m4n5b6v7:")
    assert "kiolauncher/m4n5b6v7/#" in flow.at["description_placeholders"]["access"]
    await flow.go()
    world.client.mqtt = [{"state": "connected"}]
    # It now speaks as the old one did, with a key of its own.
    world.tablet.id, world.tablet.topic = "m4n5b6v7", "kiolauncher/m4n5b6v7"
    assert await flow.go(url="https://home.example.org", dashboard="", create=True) == "set_up_again"
    (backup,) = world.client.restored
    assert backup["tablet"] == {"device_id": "m4n5b6v7", "device_name": "Hall", "mqtt_topic": ""}
    assert backup["settings"] == {"color_theme": "ocean"}
    assert backup["alarms"] == [{"id": "a", "time": "07:00"}]
    assert world.users == ["KioLauncher Hall", "-user-old"]
    assert old.entry.data["user_id"] == "user-1"
    assert world.client.sent["ha_token"] == "made-token"
    assert old.entry.unique_id == "m4n5b6v7"
    assert len(hass.data[HOUSE].tablet_entries()) == 1
    assert not world.client.is_on


@pytest.fixture
def home_assistant_os(monkeypatch):
    """Home Assistant OS, where the broker is an app."""
    async def is_mosquitto_app(hass, host):
        return True

    monkeypatch.setattr(config_flow.places, "is_mosquitto_app", is_mosquitto_app)


@pytest.fixture
async def real_access(hass, world):
    """Real users of Home Assistant, with user name and password."""
    for name, function in REAL.items():
        world.patch.setattr(access, name, function)
    hass.auth = await auth_manager_from_config(hass, [{"type": "homeassistant"}], [])
    # The first one is the owner, whom nobody removes.
    await hass.auth.async_create_user("Owner", group_ids=["system-admin"])


def logins(hass):
    return [user["username"] for user in async_get_provider(hass).data.users]


async def test_a_user_is_the_login_for_the_mosquitto_app(hass, world, home_assistant_os, real_access):
    flow = await to_the_broker(hass)
    assert await flow.go(host="broker.example", port=8883) == "login_app"
    assert await flow.go("new_login") == "home_assistant"
    (name,) = logins(hass)
    world.client.mqtt = [{"state": "connected"}]
    assert await flow.go(url="https://home.example", dashboard="", create=True) == FlowResultType.CREATE_ENTRY
    entry = flow.at["result"]
    user = await hass.auth.async_get_user(entry.data["user_id"])
    assert world.client.sent["mqtt_user"] == name
    assert not user.is_admin
    assert world.client.sent["mqtt_password"] not in str(entry.as_dict())
    assert hass.auth.async_validate_access_token(world.client.sent["ha_token"]).user is user
    await access.remove(hass, user.id)
    assert logins(hass) == []


async def test_the_user_goes_when_the_broker_does_not_know_it_or_nobody_goes_on(hass, world, home_assistant_os, real_access):
    users = len(await hass.auth.async_get_users())
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    good = world.seen
    world.seen = [Seen(Answer.REFUSED, PRINT)]
    assert await flow.go("new_login") == "new_login_app"
    assert logins(hass) == []
    world.seen = good
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    assert await flow.go("new_login") == "home_assistant"
    assert len(logins(hass)) == 1
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert logins(hass) == []
    assert len(await hass.auth.async_get_users()) == users


async def test_no_user_is_the_login_without_encryption(hass, world, home_assistant_os, real_access):
    world.seen = [Seen(Answer.NO_TLS)]
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    await flow.go("plain_broker")
    assert await flow.go(confirm=True) == "login_app"
    assert await flow.go("new_login") == "new_login_app"
    assert logins(hass) == []


async def test_another_broker_never_gets_a_password_for_home_assistant(hass, world, real_access):
    world.patch.setattr("custom_components.kiolauncher.places.is_hassio", lambda hass: True)
    flow = await to_the_broker(hass)
    assert await flow.go(host="192.0.2.77", port=8883) == "login"
    assert await flow.go("new_login") == "new_login"
    assert logins(hass) == []


def stored(hass):
    (entry,) = [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.unique_id == "k3m8p2q7"]
    return entry


async def close(hass, flow):
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()


async def app_login(hass) -> Assistant:
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    assert await flow.go("new_login") == "home_assistant"
    return flow


async def test_the_user_goes_when_another_login_is_typed_or_added_by_hand(hass, world, home_assistant_os, real_access):
    world.client.home = "unreachable"
    world.client.mqtt = [{"state": "connected"}]
    for by_hand in (True, False):
        flow = await app_login(hass)
        assert await flow.go(url="https://home.example", dashboard="", create=True) == "trouble_home_unreachable"
        await flow.go("broker")
        await flow.go(host="broker.example", port=8883)
        if by_hand:
            good = world.seen
            world.seen = [Seen(Answer.REFUSED, PRINT)]
            assert await flow.go("new_login") == "new_login_app"
            world.seen = good
            assert await flow.go() == "home_assistant"
        else:
            await flow.go("known_login")
            assert await flow.go(username="kio", password="pw") == "home_assistant"
        # The tablet has it until it is sent another.
        assert len(logins(hass)) == 1
        assert await flow.go(url="https://home.example", dashboard="", create=True) == "trouble_home_unreachable"
        assert logins(hass) == []
        hass.config_entries.flow.async_abort(flow.at["flow_id"])
        await hass.async_block_till_done()


async def test_a_login_does_not_outlast_the_setting_up_again(hass, world, home_assistant_os, real_access, add_tablet):
    world.client.mqtt = [{"state": "connected"}]
    before = await access.create_login(hass, "KioLauncher Kitchen", "kiolauncher-k3m8p2q7-0000", "secret")
    await add_tablet("k3m8p2q7", "Kitchen", user_id=before)
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    await flow.go("known_login")
    await flow.go(username="kio", password="pw")
    assert await flow.go(url="https://home.example", dashboard="", create=True) == "set_up_again"
    assert logins(hass) == []
    assert await hass.auth.async_get_user(before) is None
    (entry,) = [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.unique_id == "k3m8p2q7"]
    assert await hass.auth.async_get_user(entry.data["user_id"])


async def test_a_tablet_goes_on_with_the_login_it_was_sent(hass, world, home_assistant_os, real_access, add_tablet):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    before = await access.create_login(hass, "KioLauncher Kitchen", "kiolauncher-k3m8p2q7-0000", "secret")
    await add_tablet("k3m8p2q7", "Kitchen", user_id=before)
    flow = await app_login(hass)
    assert await flow.go(url="https://home.example", dashboard="", create=True) == "trouble_home_unreachable"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert logins(hass) == [world.client.sent["mqtt_user"]]
    (entry,) = [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.unique_id == "k3m8p2q7"]
    assert (await hass.auth.async_get_user(entry.data["user_id"])).credentials


async def test_a_user_does_not_outlive_a_restart_in_the_middle(hass, real_access, add_tablet):
    made = await access.create_login(hass, "KioLauncher Hall", "kiolauncher-m4n5b6v7-0000", "secret")
    mine = await access.create_login(hass, "KioLauncher Attic", "kiolauncher-m4n5b6v8-0000", "secret")
    stored = await access.create_login(hass, "KioLauncher Kitchen", "kiolauncher-k3m8p2q7-0000", "secret")
    before = Unfinished(hass)
    await before.add(made)
    await before.add(stored)
    await add_tablet("k3m8p2q7", "Kitchen", user_id=stored)
    hass.data[HOUSE].unfinished = now = Unfinished(hass)
    await now.add(mine)
    assert await async_setup(hass, {})
    assert await hass.auth.async_get_user(made) is None
    assert await hass.auth.async_get_user(mine)
    assert await hass.auth.async_get_user(stored)
    assert await Unfinished(hass).old() == [mine]


async def test_closing_keeps_the_user_in_use_when_the_new_one_was_never_sent(
    hass, world, home_assistant_os, real_access, add_tablet
):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    before, _ = await access.create(hass, "KioLauncher Kitchen")
    await add_tablet("k3m8p2q7", "Kitchen", user_id=before)
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    await flow.go("known_login")
    await flow.go(username="kio", password="pw")
    assert await flow.go(url="https://home.example", dashboard="", create=True) == "trouble_home_unreachable"
    sent = world.client.sent["ha_token"]
    await flow.go("broker")
    await flow.go(host="broker.example", port=8883)
    assert await flow.go("new_login") == "home_assistant"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert logins(hass) == []
    assert hass.auth.async_validate_access_token(sent).user.id == stored(hass).data["user_id"]
    assert await hass.auth.async_get_user(before) is None


async def test_going_back_does_not_take_what_the_tablet_has(hass, world, home_assistant_os, real_access, add_tablet):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    await add_tablet("k3m8p2q7", "Kitchen", user_id="before")
    flow = await app_login(hass)
    await flow.go(url="https://home.example", dashboard="", create=True)
    await flow.go("broker")
    await flow.go(host="broker.example", port=8883)
    await flow.go("known_login")
    assert await flow.go(username="kio", password="pw") == "home_assistant"
    await close(hass, flow)
    assert logins(hass) == [world.client.sent["mqtt_user"]]
    user = hass.auth.async_validate_access_token(world.client.sent["ha_token"]).user
    assert stored(hass).data["user_id"] == user.id


async def test_a_login_keeps_one_token_only(hass, world, home_assistant_os, real_access):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    flow = await app_login(hass)
    await flow.go(url="https://wrong.example", dashboard="", create=True)
    first = world.client.sent["ha_token"]
    await flow.go("home_assistant")
    await flow.go(url="https://home.example", dashboard="", create=True)
    assert hass.auth.async_validate_access_token(first) is None
    assert hass.auth.async_validate_access_token(world.client.sent["ha_token"])
    assert len(logins(hass)) == 1


async def test_an_assistant_left_open_does_not_undo_a_later_one(hass, world, home_assistant_os, real_access, add_tablet):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    await add_tablet("k3m8p2q7", "Kitchen")
    left_open = await app_login(hass)
    await left_open.go(url="https://home.example", dashboard="", create=True)
    world.client.home = "ok"
    flow = await app_login(hass)
    assert await flow.go(url="https://home.example", dashboard="", create=True) == "set_up_again"
    name, token = world.client.sent["mqtt_user"], world.client.sent["ha_token"]
    await close(hass, left_open)
    assert logins(hass) == [name]
    assert hass.auth.async_validate_access_token(token).user.id == stored(hass).data["user_id"]


@pytest.mark.parametrize("arrives", [True, False])
async def test_closing_while_it_is_sent_waits_for_the_answer(
    hass, world, home_assistant_os, real_access, add_tablet, arrives
):
    await add_tablet("k3m8p2q7", "Kitchen", user_id="before")
    flow = await app_login(hass)
    change, on_its_way, answer = world.client.change, asyncio.Event(), asyncio.Event()

    async def slow(settings):
        on_its_way.set()
        await answer.wait()
        if not arrives:
            raise CannotConnect
        return await change(settings)

    world.client.change = slow
    await hass.config_entries.flow.async_configure(
        flow.at["flow_id"], {"url": "https://home.example", "dashboard": "", "create": True}
    )
    await on_its_way.wait()
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    answer.set()
    await hass.async_block_till_done()
    assert len(logins(hass)) == arrives
    assert (stored(hass).data["user_id"] == "before") is not arrives
    assert not world.client.paired


async def test_closing_while_it_is_stored_leaves_nobody(hass, world, home_assistant_os, real_access):
    world.client.mqtt = [{"state": "connected"}]
    flow = await app_login(hass)
    take_up = config_flow.KioLauncherFlow._take_up

    async def closed_meanwhile(self, data, *, goes_on):
        await take_up(self, data, goes_on=goes_on)
        hass.config_entries.flow.async_abort(self.flow_id)

    world.patch.setattr(config_flow.KioLauncherFlow, "_take_up", closed_meanwhile)
    with pytest.raises(UnknownFlow):
        await flow.go(url="https://home.example", dashboard="", create=True)
    await hass.async_block_till_done()
    assert logins(hass) == []
    assert not [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.unique_id == "k3m8p2q7"]


async def test_connections_of_a_user_that_is_gone_are_not_offered(hass, world, real_access):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "bad_token"
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    assert await flow.go(host="192.0.2.10", code=CODE) == "place"


async def test_connections_of_another_assistant_are_not_offered(hass, world, home_assistant_os, real_access):
    flow = await app_login(hass)
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    assert await flow.go(url="https://home.example", dashboard="", create=True) == "trouble_home_unreachable"
    second = Assistant(hass)
    await second.begin()
    await second.go("pair")
    assert await second.go(host="192.0.2.10", code=CODE) == "place"


async def test_closing_a_replacement_leaves_what_the_new_tablet_has(
    hass, world, home_assistant_os, real_access, add_tablet
):
    before = await access.create_login(hass, "KioLauncher Hall", "kiolauncher-m4n5b6v7-0000", "secret")
    fake, old = await add_tablet("m4n5b6v7", "Hall", user_id=before)
    fake.say("availability", "offline")
    world.client.home = "unreachable"
    flow = Assistant(hass)
    await flow.begin()
    await flow.go("pair")
    await flow.go(host="192.0.2.10", code=CODE)
    await flow.go("replace")
    await flow.go(tablet=old.entry.entry_id)
    await flow.go(name="Hall", role="desk")
    await flow.go(host="broker.example", port=8883)
    assert await flow.go("new_login") == "home_assistant"
    world.client.mqtt = [{"state": "connected"}]
    await flow.go(url="http://home.example", dashboard="", create=True)
    assert await flow.go(confirm=True) == "trouble_home_unreachable"
    await close(hass, flow)
    assert logins(hass) == [world.client.sent["mqtt_user"]]
    user = hass.auth.async_validate_access_token(world.client.sent["ha_token"]).user
    assert old.entry.data["user_id"] == user.id
    assert old.entry.data["plain"] == ["home_assistant"]


async def test_the_user_of_a_removed_tablet_waits_for_an_answer(hass, real_access, add_tablet):
    await add_tablet("k3m8p2q7", "Kitchen")
    user = await access.create_login(hass, "KioLauncher Hall", "kiolauncher-m4n5b6v7-0000", "secret")
    await Unfinished(hass).add(user)
    hass.data[HOUSE].unfinished = Unfinished(hass)
    await hass.data[HOUSE].leftovers.add("m4n5b6v7", "kiolauncher/m4n5b6v7", "Hall", user)
    await hass.data[HOUSE].sweep()
    assert await hass.auth.async_get_user(user)


async def test_the_first_tablet_clears_up_after_a_restart_too(hass, world, real_access):
    made = await access.create_login(hass, "KioLauncher Hall", "kiolauncher-m4n5b6v7-0000", "secret")
    await Unfinished(hass).add(made)
    await to_the_broker(hass)
    assert await hass.auth.async_get_user(made) is None


async def test_a_stored_user_is_not_noted_any_more(hass, world, home_assistant_os, real_access):
    world.client.mqtt = [{"state": "connected"}]
    flow = await app_login(hass)
    assert len(await Unfinished(hass).old()) == 1
    assert await flow.go(url="https://home.example", dashboard="", create=True) == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert await Unfinished(hass).old() == []
    assert len(logins(hass)) == 1


async def test_an_exception_shows_though_nobody_finishes(hass, world, add_tablet):
    world.client.mqtt = [{"state": "connected"}]
    world.client.home = "unreachable"
    await add_tablet("k3m8p2q7", "Kitchen")
    flow = await to_the_broker(hass)
    await flow.go(host="broker.example", port=8883)
    await flow.go("known_login")
    await flow.go(username="kio", password="pw")
    await flow.go(url="http://home.example", dashboard="", create=True)
    assert await flow.go(confirm=True) == "trouble_home_unreachable"
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    (entry,) = [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.unique_id == "k3m8p2q7"]
    assert entry.data["plain"] == ["home_assistant"]


async def test_the_page_goes_off_when_closed_while_the_code_is_checked(hass, world):
    flow = Assistant(hass)
    pair = world.client.pair

    async def closed_meanwhile(code):
        found = await pair(code)
        hass.config_entries.flow.async_abort(flow.at["flow_id"])
        return found

    world.patch.setattr(world.client, "pair", closed_meanwhile)
    await flow.begin()
    await flow.go("pair")
    with pytest.raises(UnknownFlow):
        await flow.go(host="192.0.2.10", code=CODE)
    await hass.async_block_till_done()
    assert not world.client.paired


async def test_the_page_stays_on_while_somebody_works_at_the_broker(hass, world):
    clocks, asked = [], []

    def track(hass, action, interval):
        clocks.append(action)
        return lambda: clocks.remove(action)

    status = world.client.status

    async def count():
        asked.append(1)
        return await status()

    world.patch.setattr(config_flow, "async_track_time_interval", track)
    flow = await to_the_broker(hass)
    world.client.status = count
    (stay,) = clocks
    await stay(None)
    assert asked == [1]
    hass.config_entries.flow.async_abort(flow.at["flow_id"])
    await hass.async_block_till_done()
    assert clocks == []
