# SPDX-License-Identifier: GPL-3.0-or-later
"""What is read from messages the broker has kept."""

import json

import pytest

from custom_components.kiolauncher import known
from tests.conftest import KEY, FakeTablet

OTHER = "5e" * 32


def sealed(what: str, time: int, key: str = KEY) -> dict[str, str]:
    tablet = FakeTablet(None, "k3m8p2q7", key)
    return {f"{tablet.topic}/{what}": tablet.sealed(what, {"state": "ON"}, time)}


def test_the_latest_message_decides():
    messages = sealed("signed/motion", 10, OTHER) | sealed("signed/alarms", 20)
    assert known.fits(KEY, messages) is True
    assert known.fits(OTHER, messages) is False
    assert known.fits(KEY, messages | sealed("signed/lock", 30, OTHER)) is False


def test_a_signature_for_another_topic_does_not_count():
    (text,) = sealed("signed/motion", 10).values()
    assert known.fits(KEY, {"kiolauncher/k3m8p2q7/signed/alarms": text}) is False


@pytest.mark.parametrize("text", ["", "{}", "[" * 100_000, '{"t":5}', '{"state":"ON","t":1,"s":"x"}'])
def test_what_nobody_signed_says_nothing(text):
    assert known.fits(KEY, {"kiolauncher/k3m8p2q7/signed/alarms": text}) is None


def test_a_message_nobody_can_read_is_not_genuine():
    text = '{"a":' + "[" * 100_000 + "]" * 100_000 + ',"t":1,"s":"' + "0" * 64 + '"}'
    assert known.fits(KEY, {"kiolauncher/k3m8p2q7/signed/alarms": text}) is False


def test_a_name_makes_no_link():
    assert known.as_text("Flur-Panel") == "Flur-Panel"
    assert known.as_text("[a](https://x.y)\n# b") == r"\[a\]\(https\://x\.y\) \# b"
    assert len(known.as_text("a" * 500)) == 60


@pytest.mark.parametrize(
    ("config", "plain"),
    [
        ('{"ha_url":"http://192.0.2.20:8123"}', True), ('{"ha_url":"HTTP://home"}', True),
        ('{"ha_url":"https://home.example.org"}', False), ('{"ha_url":""}', False), ('{"ha_url":null}', False),
        ("", True), ("{}", True), ("[]", True), ("[" * 100_000, True),
    ],
)
def test_an_open_way_to_home_assistant_is_seen(config, plain):
    assert known.is_plain(config) is plain


ANNOUNCED = {"availability_topic": "wall1/availability", "device": {"identifiers": ["kiolauncher_k3m8p2q7"]}}


@pytest.mark.parametrize(
    ("said", "device_id"),
    [
        (ANNOUNCED, "k3m8p2q7"),
        # Something else that uses the same name.
        (ANNOUNCED | {"availability_topic": "other/availability"}, None),
        (ANNOUNCED | {"device": {"identifiers": ["other_k3m8p2q7"]}}, None),
        (ANNOUNCED | {"device": {"identifiers": ["kiolauncher_../x"]}}, None),
        (ANNOUNCED | {"device": {"identifiers": ["kiolauncher_house"]}}, None),
        (ANNOUNCED | {"device": []}, None), ([], None), ("", None), (None, None),
    ],
)
async def test_which_tablet_has_a_topic_of_its_own(hass, broker, said, device_id):
    broker.kept["homeassistant/select/wall1/mode/config"] = json.dumps(said)
    assert await known.device_id_of(hass, "wall1", 0) == device_id


async def test_the_usual_topic_says_which_tablet_it_is(hass, broker):
    assert await known.device_id_of(hass, "kiolauncher/k3m8p2q7") == "k3m8p2q7"
    assert not broker.ears


async def test_a_message_without_end_says_nothing(hass, broker):
    broker.kept["homeassistant/select/wall1/mode/config"] = "[" * 100_000
    assert await known.device_id_of(hass, "wall1", 0) is None
