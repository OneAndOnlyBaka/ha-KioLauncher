# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers are proposed, and never more often than somebody wants to hear of them."""

import json

from custom_components.kiolauncher.numbers import missing
from tests.conftest import add_part, walk


def test_what_is_missing():
    config = {
        "sip_targets": ["Office=30"], "sip_door_name": "Street", "sip_door_number": "20", "sip_door_call": "",
        "sip_more_doors": [{"slot": 3, "name": "Yard", "number": "21", "call": "210", "buttons": ["Open=#1"]}],
    }
    assert missing(config, ["Office=30"], {"20": "Street"}) == {}
    assert missing(config, [], {}) == {}
    assert missing(config, ["Office=31"], {"210": "Garden", "22": "Cellar"}) == {
        "targets": ["Office=31"],
        "doors": [
            {"slot": 3, "name": "Garden", "number": "21", "call": "210"},
            {"slot": 2, "name": "Cellar", "number": "22", "call": ""},
        ],
    }


async def test_proposed_once_and_taken_or_not(hass, house):
    made, one, other, first, second = house
    for fake in (one, other):
        fake.say("config", json.dumps({"sip_targets": ["Old=1"]}))
    result = await add_part(hass, made, "phone", {"name": "Grandma", "number": "sip:a@b"})
    assert result["errors"] == {"number": "number_form"}
    await add_part(hass, made, "phone", {"name": "Grandma", "number": "0 30 12"})
    options = hass.config_entries.options
    await walk(options, second.entry.entry_id, {}, "directory", {"on": False, "sip_number": "31"})
    await made.directory.propose()
    assert one.heard("numbers/propose") == []
    await walk(options, first.entry.entry_id, {}, "directory", {"on": True})
    await made.directory.propose()
    asked = one.heard("numbers/propose")
    assert [card["targets"] for card in asked] == [["Grandma=03012", "Hall=31"]]
    assert other.heard("numbers/propose") == []
    await made.directory.propose()
    assert len(one.heard("numbers/propose")) == 1
    # It was started again before somebody answered.
    one.say("availability", "offline")
    one.say("availability", "online")
    await made.directory.propose()
    assert len(one.heard("numbers/propose")) == 2
    one.report("numbers/result", {"id": asked[0]["id"], "result": "refused"})
    one.say("availability", "offline")
    one.say("availability", "online")
    await made.directory.propose()
    assert len(one.heard("numbers/propose")) == 2
    await add_part(hass, made, "phone", {"name": "Neighbour", "number": "44"})
    await made.directory.propose()
    assert len(one.heard("numbers/propose")) == 3
    one.say("config", json.dumps({"sip_targets": one.heard("numbers/propose")[-1]["targets"]}))
    assert made.directory.wanted(first) == {}
