# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, time, timedelta

import pytest

from custom_components.kiolauncher import messages, quiet
from custom_components.kiolauncher.messages import Unfit


def test_a_message_with_everything():
    made = messages.message(
        {
            "title": " Door ", "message": "Someone rang", "buttons": ["Open", {"id": "no", "label": "Not now"}, "Öffnen!"],
            "cameras": ["camera.door", {"camera": "camera.garden", "label": "Garden", "priority": 5}], "images": ["/local/a.png"],
            "timeout": timedelta(minutes=2), "during_call": "only", "progress": 120,
        }
    )
    assert made == {
        "title": "Door", "message": "Someone rang",
        "actions": [{"id": "open", "label": "Open"}, {"id": "no", "label": "Not now"}, {"id": "offnen", "label": "Öffnen!"}],
        "media": [
            {"camera": "camera.door"}, {"camera": "camera.garden", "label": "Garden", "priority": 5}, {"image": "/local/a.png"},
        ],
        "timeout": 120, "call": "only", "progress": 100.0, "wake": True,
    }
    assert messages.buttons(["門"]) == [{"id": "button_1", "label": "門"}]


@pytest.mark.parametrize(
    ("fields", "key"),
    [
        ({}, "empty_message"),
        ({"message": "x", "buttons": list("abcde")}, "too_many_buttons"),
        ({"message": "x", "buttons": ["Yes", "yes!"]}, "button_twice"),
        ({"message": "x", "buttons": [{"id": "a", "label": " "}]}, "button_without_label"),
        ({"message": "x", "cameras": ["light.kitchen"]}, "no_camera"),
        ({"message": "x", "cameras": ["camera.a"] * 13}, "too_many_pictures"),
        ({"message": "x", "progress": 5, "countdown": 5}, "progress_or_countdown"),
        ({"message": "x", "progress": "half"}, "progress_form"),
        ({"message": "x", "timeout": timedelta(days=2)}, "too_long"),
    ],
)
def test_what_the_launcher_would_refuse_is_said_at_once(fields, key):
    with pytest.raises(Unfit) as err:
        messages.message(fields)
    assert err.value.key == key


def test_long_texts_end_after_a_word():
    assert messages.shorten("one two three", 9) == "one two…"
    assert messages.shorten("Donaudampfschiff", 9) == "Donaudam…"
    assert len(messages.message({"message": "word " * 200})["message"]) <= messages.MAX_TEXT
    assert messages.item({"message": "Bathroom window " * 9}, "w")["text"]== "Bathroom window " * 3 + "Bathroom…"


def test_items_announcements_and_alarms():
    assert messages.item({"message": "Oven", "countdown": 90, "icon": "mdi:stove"}, "oven") == {
        "id": "oven", "text": "Oven", "tone": "neutral", "icon": "mdi:stove", "countdown": 90,
    }
    for ident in ("", "a b", "ä", "x" * 65):
        with pytest.raises(Unfit):
            messages.item({"message": "x"}, ident)
    assert messages.announcement({"message": "Hi", "sound": "/local/g.mp3", "volume": 30}) == {
        "wake": True, "message": "Hi", "url": "/local/g.mp3", "volume": 30,
    }
    with pytest.raises(Unfit):
        messages.announcement({"message": " "})
    assert messages.alarm({"name": "Früh auf", "time": time(6, 30), "days": ["mon"]}) == {
        "id": "fruh_auf", "time": "06:30", "name": "Früh auf", "days": ["mon"],
    }
    with pytest.raises(Unfit):
        messages.alarm({"time": time(6, 30)})


@pytest.mark.parametrize(
    ("rule", "at", "holds"),
    [
        (None, 12, False),
        ({"mode": "always"}, 12, True),
        ({"mode": "times", "from": "22:00:00", "until": "07:00:00"}, 23, True),
        ({"mode": "times", "from": "22:00:00", "until": "07:00:00"}, 7, False),
        ({"mode": "times", "from": "08:00", "until": "18:00"}, 8, True),
        ({"mode": "times", "from": "08:00", "until": "18:00"}, 18, False),
        ({"mode": "times", "from": "rubbish", "until": "18:00"}, 12, False),
        ({"mode": "entity", "entity": "schedule.on"}, 12, True),
        ({"mode": "entity", "entity": "schedule.off"}, 12, False),
        ({"mode": "entity", "entity": "schedule.gone"}, 12, False),
    ],
)
def test_when_a_rule_holds(rule, at, holds):
    states = {"schedule.on": "on", "schedule.off": "off"}
    assert quiet.holds(rule, datetime(2027, 1, 1, at), states.get, quiet.NEVER) is holds


def test_what_is_not_known_counts_as_the_caller_says():
    gone = {"mode": "entity", "entity": "schedule.gone"}
    assert quiet.holds(gone, datetime(2027, 1, 1), lambda entity: None, quiet.ALWAYS)
    assert quiet.holds(None, datetime(2027, 1, 1), lambda entity: None, quiet.ALWAYS)
