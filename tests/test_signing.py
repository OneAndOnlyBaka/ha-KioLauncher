# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path

import pytest

from custom_components.kiolauncher.signing import Seen, Signer, mac

CASES = json.loads((Path(__file__).parent / "data" / "signatures.json").read_text())
KEY, TOPIC = CASES["key"], CASES["topic"]


@pytest.mark.parametrize("case", CASES["commands"])
def test_commands_are_signed_as_the_tablet_reads_them(case):
    assert mac(KEY, TOPIC, case["time"], case["text"]) == case["signature"]
    assert json.loads(Signer(KEY).envelope(TOPIC, case["text"], case["time"])) == {
        "p": case["text"], "t": case["time"], "s": case["signature"],
    }


@pytest.mark.parametrize("case", CASES["reports"])
def test_reports_of_the_tablet_are_believed(case):
    assert Seen(KEY).genuine(TOPIC, case["sealed"])["t"] == case["time"]
    assert Seen(KEY).fresh(TOPIC, case["sealed"], case["time"] + 59_000) is not None


def test_nothing_else_is_believed():
    sealed, time = CASES["reports"][0]["sealed"], CASES["reports"][0]["time"]
    seen = Seen(KEY)
    assert seen.genuine(TOPIC + "x", sealed) is None
    assert Seen("0" * 64).genuine(TOPIC, sealed) is None
    assert seen.genuine(TOPIC, sealed.replace("{", "{ ", 1)) is None
    unfit = ('{"t":1}', '{"t":true,"s":"x"}', '{"t":1.5,"s":"' + "0" * 64 + '"}')
    for rubbish in ("", "[]", "1", "{}", *unfit, "ä" * 100, sealed[:-1]):
        assert seen.genuine(TOPIC, rubbish) is None, rubbish
    assert seen.fresh(TOPIC, sealed, time + 60_001) is None
    assert seen.fresh(TOPIC, sealed, time - 60_001) is None


def test_an_event_counts_once():
    sealed, time = CASES["reports"][0]["sealed"], CASES["reports"][0]["time"]
    seen = Seen(KEY)
    assert seen.event(TOPIC, sealed, time) is not None
    assert seen.event(TOPIC, sealed, time + 1) is None
    # Nor after a start, if what has counted is kept.
    assert Seen(KEY, dict(seen.used)).event(TOPIC, sealed, time + 2) is None
    assert Seen(KEY).event(TOPIC, sealed, time + 2) is not None
    # Not either after a clock that was set back and forth.
    assert seen.event(TOPIC, sealed, time - 59_000) is None


def test_two_commands_never_carry_the_same_time():
    signer = Signer(KEY)
    times = [json.loads(signer.envelope(TOPIC, "x", now))["t"] for now in (1000, 1000, 999, 5000)]
    assert times == [1000, 1001, 1002, 5000]
    # After the clock was set back far, signatures ahead of it would be refused.
    assert json.loads(signer.envelope("a", "x", 5000 - 70_000))["t"] == -65_000
