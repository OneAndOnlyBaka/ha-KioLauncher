# SPDX-License-Identifier: GPL-3.0-or-later
"""What the voice assistant learns about the house: lamps brighter and darker, the weather to come, lists."""

from datetime import datetime, timedelta

import pytest
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import SupportsResponse
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.kiolauncher.home_talk import Outlook, Wish, choose_list, light_wish, outlook
from tests.test_voice import talk  # noqa: F401


@pytest.mark.parametrize(
    ("text", "language", "wish"),
    [
        ("Mach das Licht heller", "de", Wish(20)),
        ("Mach es dunkler.", "de", Wish(-20)),
        ("Mach das Lichtkeller.", "de", Wish(20)),
        ("Mach das Licht dunkle.", "de", Wish(-20)),
        ("Dimm das Licht ein bisschen", "de", Wish(-10)),
        ("Mach das Licht viel heller", "de", Wish(40)),
        ("Mach das Licht 30 Prozent heller", "de", Wish(30)),
        ("Mach die Stehlampe um zwanzig Prozent dunkler", "de", Wish(-20, lamp="Stehlampe")),
        ("Mach die Deckenlampe etwas heller", "de", Wish(10, lamp="Deckenlampe")),
        ("Mach das Licht in der Küche heller", "de", Wish(20, place="Küche")),
        ("Licht im Bad dunkler", "de", Wish(-20, place="Bad")),
        ("Mach alle Lichter dunkler", "de", Wish(-20, every=True)),
        ("Erhöhe die Helligkeit der Stehlampe", "de", Wish(20, lamp="Stehlampe")),
        ("Verringere die Helligkeit", "de", Wish(-20)),
        ("Make the light brighter", "en", Wish(20)),
        ("Make it a bit darker", "en", Wish(-10)),
        ("Dim the lights", "en", Wish(-20)),
        ("Dim the kitchen lights", "en", Wish(-20, lamp="kitchen lights")),
        ("Turn up the lights in the kitchen", "en", Wish(20, place="kitchen")),
        ("Turn the lights down", "en", Wish(-20)),
        ("Brighten all the lights by 15 percent", "en", Wish(15, every=True)),
        ("Lower the brightness of the floor lamp", "en", Wish(-20, lamp="floor lamp")),
        ("Dimm das Licht auf 30 Prozent", "de", Wish(-20, to=30)),
        ("Dim the floor lamp to thirty percent", "en", Wish(-20, lamp="floor lamp", to=30)),
        ("Dimm die Stehlampe auf 130 Prozent", "de", None),
        ("Mach das Display etwas heller", "de", Wish(10, display=True)),
        ("Dimm das Display", "de", Wish(-20, display=True)),
        ("Mach das Display in der Küche dunkler", "de", Wish(-20, place="Küche", display=True)),
        ("Lower the brightness of the screen", "en", Wish(-20, display=True)),
        ("Turn up the display brightness", "en", Wish(20, display=True)),
        ("Make the screen light brighter", "en", Wish(20, lamp="screen light")),
        ("Make the down lights brighter", "en", Wish(20, lamp="down lights")),
        ("Mach alle Lichter hier dunkler", "de", Wish(-20)),
        ("Dim all the lights here", "en", Wish(-20)),
        # Nonsense.
        (f"make {'a-' * 400} brighter", "en", None),
        ("Mach das Licht 300 Prozent heller", "de", None),
        ("Mach das Licht an", "de", None),
    ],
)
def test_what_is_wished_of_lamps(text, language, wish):
    assert light_wish(text, language) == wish


def test_outlook():
    zone = dt_util.DEFAULT_TIME_ZONE
    start = datetime(2027, 1, 2, tzinfo=zone)
    end = start + timedelta(days=1)

    def entry(hour, **fields):
        return {"datetime": (start + timedelta(hours=hour)).isoformat(), **fields}

    day = entry(12, condition="sunny", temperature=8, templow=-3, precipitation_probability=10)
    assert outlook([entry(-2, condition="snowy"), day, entry(24, condition="fog")], start, end) == Outlook("sunny", -3, 8, 10)
    hours = [entry(n, condition="rainy" if n == 15 else "cloudy", temperature=n) for n in range(24)]
    assert outlook(hours, start, end) == Outlook("rainy", 0, 23, None)
    assert outlook(hours, start, start + timedelta(hours=12)) == Outlook("cloudy", 0, 11, None)
    halves = [
        entry(6, condition="sunny", temperature=9, is_daytime=True),
        entry(18, condition="rainy", temperature=2, is_daytime=False),
    ]
    assert outlook(halves, start, end) == Outlook("rainy", 2, 9, None)
    assert outlook(halves, start, end, night=True) == Outlook("rainy", 2, 2, None)
    # Without a zone, and with what should not be there.
    odd = [{"datetime": "2027-01-02T09:00:00", "temperature": "warm"}, None, {}]
    assert outlook(odd, start, end) == Outlook(None, None, None, None)
    assert outlook([], start, end) is None
    assert Outlook("cloudy", 1, 2, 60).wet(False) and not Outlook("cloudy", 1, 2, 60).wet(True)
    assert Outlook("snowy", 1, 2, None).wet(True) and not Outlook("rainy", 1, 2, 90).wet(True)


def test_which_list():
    lists = {"todo.shop": "Shopping list", "todo.garden": "Garten", "todo.do": "To-do"}
    assert choose_list("Was steht auf der Einkaufsliste", lists, ["todo.shop"]) == "todo.shop"
    assert choose_list("Was müssen wir einkaufen", lists, []) == "todo.shop"
    assert choose_list("what's on my shopping list", lists, []) == "todo.shop"
    assert choose_list("Lies die Garten Liste vor", lists, []) == "todo.garden"
    assert choose_list("Lies die Liste Garten vor", lists, []) == "todo.garden"
    assert choose_list("Was steht auf der Gartenliste", lists, []) == "todo.garden"
    assert choose_list("Was steht auf der To-do-Liste", lists, []) == "todo.do"
    assert choose_list("Was steht auf der Liste Garten", {"todo.work": "Werkstatt"}, []) is None
    assert choose_list("what's on the garden party list", {"todo.g": "Garden"}, []) is None
    assert choose_list("Was steht auf der Gartenliste", {"todo.l": "Liste"}, []) is None
    assert choose_list("Was müssen wir einkaufen", {"todo.sell": "Verkaufen"}, []) is None
    # Not any list instead of the one that was meant.
    assert choose_list("Was steht auf der Liste", lists, ["todo.shop"]) is None
    assert choose_list("Was steht auf der Einkaufsliste", {"todo.garden": "Garten"}, []) is None
    assert choose_list("Was steht auf der Liste", {"todo.garden": "Garten"}, []) == "todo.garden"


@pytest.fixture
def lamps(hass, talk):  # noqa: F811
    """Lamps in the rooms of the two tablets, and one nobody may use by voice."""
    _made, _one, _other, first, second, _say = talk
    areas, entities, calls = ar.async_get(hass), er.async_get(hass), []
    rooms = {first: areas.async_get_or_create("Büro"), second: areas.async_get_or_create("Küche")}
    for tablet, area in rooms.items():
        dr.async_get(hass).async_update_device(tablet.device.id, area_id=area.id)

    def add(name, room, brightness, modes=("brightness",), exposed=True):
        entry = entities.async_get_or_create("light", "demo", name, suggested_object_id=name, original_name=name)
        entities.async_update_entity(entry.entity_id, area_id=rooms[room].id)
        async_expose_entity(hass, "conversation", entry.entity_id, exposed)
        fields = {"friendly_name": name, "supported_color_modes": list(modes), "brightness": brightness}
        hass.states.async_set(entry.entity_id, "on" if brightness else "off", fields)

    add("Deckenlampe", first, 128)
    add("Stehlampe", first, None)
    add("Steckdose", first, 255, ("onoff",))
    add("Geheim", first, 128, exposed=False)
    add("Herdlampe", second, 26)

    async def turn_on(call):
        calls.extend((ident, call.data["brightness_pct"]) for ident in call.data["entity_id"])

    hass.services.async_register("light", "turn_on", turn_on)
    return calls


async def test_lamps_by_voice(hass, talk, lamps):  # noqa: F811
    _made, one, _other, first, second, say = talk
    here, there = first.device.id, second.device.id

    async def done(text, device=here, language="de"):
        lamps.clear()
        return await say(text, device, language), sorted(lamps)

    # Only what is lit, in the room of the tablet.
    assert await done("Mach das Licht heller") == ("Okay.", [("light.deckenlampe", 70)])
    assert await done("Macht das Licht dunkler") == ("Okay.", [("light.deckenlampe", 30)])
    assert await done("Dim the lights", there, "en") == ("Okay.", [("light.herdlampe", 1)])
    assert await done("Mach die Stehlampe heller") == ("Okay.", [("light.stehlampe", 20)])
    assert await done("Mach die Steh Lampe heller") == ("Okay.", [("light.stehlampe", 20)])
    assert await done("Mach die Stehlampe dunkler") == ("Das Licht ist aus.", [])
    assert await done("Mach das Licht in der Küche heller") == ("Okay.", [("light.herdlampe", 30)])
    assert await done("Mach das Küchenlicht heller") == ("Okay.", [("light.herdlampe", 30)])
    assert await done("Mach alle Lichter heller") == ("Okay.", [("light.deckenlampe", 70), ("light.herdlampe", 30)])
    assert await done("Dimm das Licht auf 30 Prozent") == ("Okay.", [("light.deckenlampe", 30)])
    assert await done("Dimm die Stehlampe auf 5 Prozent") == ("Okay.", [("light.stehlampe", 5)])
    # Neither what cannot be dimmed nor what is not exposed.
    for name in ("Steckdose", "Geheim"):
        assert await done(f"Mach die {name} heller") == ("Dort habe ich kein Licht gefunden, das ich dimmen kann.", [])
    assert await done("Mach das Licht heller", None) == ("Sag dazu, welches Licht oder welcher Raum gemeint ist.", [])
    state = hass.states.get("light.deckenlampe")
    hass.states.async_set(state.entity_id, "on", {**state.attributes, "brightness": 255})
    assert await done("Mach das Licht heller") == ("Heller geht es nicht.", [])
    hass.states.async_set(state.entity_id, "on", {**state.attributes, "brightness": 2})
    assert (await done("Mach das Licht dunkler"))[1] == []
    # The display of the tablet has its own sentence, and it is answered once.
    for text in ("Mach das Display heller", "Dimm das Display", "Display dunkler", "Mach das Display etwas heller"):
        before = len(one.heard("set/display"))
        assert await done(text) == ("Okay.", [])
        assert len(one.heard("set/display")) == before + 1
    # "All" is not for switching on the whole house.
    for ident in ("light.deckenlampe", "light.herdlampe"):
        hass.states.async_set(ident, "off", {"supported_color_modes": ["brightness"]})
    hass.states.async_set("light.steckdose", "off", {"supported_color_modes": ["onoff"]})
    assert await done("Mach alle Lichter heller") == ("Das Licht ist aus.", [])


def add_weather(hass, features, answers, exposed=True):
    """A weather station with forecasts, and the questions it is asked."""
    asked = []
    entry = er.async_get(hass).async_get_or_create("weather", "demo", "home", suggested_object_id="home")
    async_expose_entity(hass, "conversation", entry.entity_id, exposed)
    hass.states.async_set(entry.entity_id, "sunny", {"supported_features": features, "temperature": 4.4})

    async def forecasts(call):
        asked.append(call.data["type"])
        return {call.data["entity_id"]: {"forecast": answers.get(call.data["type"], [])}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    return asked


def at(ahead, hour=12):
    day = dt_util.now().date() + timedelta(days=ahead)
    return datetime(day.year, day.month, day.day, hour, tzinfo=dt_util.DEFAULT_TIME_ZONE).isoformat()


async def test_weather_by_voice(hass, talk):  # noqa: F811
    _made, _one, _other, first, _second, say = talk
    here = first.device.id
    assert "freigegeben" in await say("Wie wird das Wetter morgen", here)
    daily = [
        {"datetime": at(0), "condition": "partlycloudy", "temperature": 6, "templow": 1, "precipitation_probability": 20},
        {"datetime": at(1), "condition": "rainy", "temperature": 2, "templow": -3, "precipitation_probability": 80},
        {"datetime": at(2), "condition": "sunny", "temperature": 5, "templow": 5},
    ]
    hourly = [{"datetime": at(1, hour), "condition": "cloudy", "temperature": hour - 10} for hour in range(24)]
    asked = add_weather(hass, 3, {"daily": daily, "hourly": hourly})
    wet = "Morgen: regnerisch, minus 3 bis 2 Grad, Regen oder Schnee zu 80 Prozent."
    assert await say("Wie wird das Wetter morgen", here) == wet
    assert await say("Wie warm wird es morgen?", here) == wet
    assert await say("Regnet es morgen", here) == f"Ja. {wet}"
    assert (await say("Schneit es morgen", here)).startswith("Nein. ")
    assert await say("Brauche ich heute einen Regenschirm", here) == (
        "Nein. Heute: teilweise bewölkt, 1 bis 6 Grad, Regen oder Schnee zu 20 Prozent."
    )
    assert await say("Wie warm wird es heute", here) == "Jetzt 4 Grad. Heute: teilweise bewölkt, 1 bis 6 Grad."
    assert await say("Wie wird das Wetter übermorgen", here) == f"{_weekday(2)}: sonnig, 5 Grad."
    assert asked and set(asked) == {"daily"}
    assert await say("Wie wird das Wetter morgen Abend", here) == "Morgen von 17 bis 24 Uhr: bewölkt, 7 bis 13 Grad."
    assert await say("Wie wird das Wetter in 3 Tagen", here) != wet
    assert await say("Wie wird das Wetter am 31. Februar", here) == "Ich habe den Tag oder die Uhrzeit nicht verstanden."
    assert await say("Wie wird das Wetter am Freitag in Berlin", here) == "Ich kenne nur das Wetter zu Hause."
    assert await say("Will it rain on Friday in London", here, "en") == "I only know the weather at home."
    # The thermostat is asked for that.
    asked.clear()
    await say("Wie warm ist es", here)
    assert asked == []
    said = await say("Wird es nächste Woche regnen", here)
    assert not said.startswith("Nein")
    # English: Home Assistant would tell the weather of today.
    said = await say("What's the weather tomorrow?", here, "en")
    assert said == "Tomorrow: rainy, minus 3 to 2 degrees, chance of rain or snow 80 percent."
    assert (await say("Will it rain tomorrow", here, "en")).startswith("Yes. Tomorrow")
    assert (await say("What's the weather like this weekend", here, "en")) != said


def _weekday(ahead):
    names = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    return names[(dt_util.now().date() + timedelta(days=ahead)).weekday()]


async def test_weather_that_does_not_reach_so_far(hass, talk):  # noqa: F811
    _made, _one, _other, first, _second, say = talk
    add_weather(hass, 4, {"twice_daily": [{"datetime": at(1, 6), "condition": "fog", "temperature": 3, "is_daytime": True}]})
    assert await say("Wie wird das Wetter morgen", first.device.id) == "Morgen: Nebel, 3 Grad."
    assert await say("Wie wird das Wetter morgen Abend", first.device.id) == (
        "Morgen: Nebel, 3 Grad. Das gilt für den ganzen Tag, genauer ist die Vorhersage nicht."
    )
    assert await say("Wie wird das Wetter heute", first.device.id) == "Die Vorhersage sagt dazu nichts."


async def test_lists_by_voice(hass, talk, monkeypatch):  # noqa: F811
    made, _one, _other, first, _second, say = talk
    here, asked, items = first.device.id, [], [{"summary": "Milch"}, {"summary": " Brot\n"}, {"summary": ""}]
    entry = er.async_get(hass).async_get_or_create("todo", "shopping_list", "a", suggested_object_id="shop")
    async_expose_entity(hass, "conversation", entry.entity_id, False)
    hass.states.async_set(entry.entity_id, "2", {"friendly_name": "Shopping list"})

    async def get_items(call):
        asked.append(dict(call.data))
        return {entry.entity_id: {"items": items}}

    hass.services.async_register("todo", "get_items", get_items, supports_response=SupportsResponse.ONLY)
    assert await say("Was steht auf der Einkaufsliste", here) == "Ich weiß nicht, welche Liste gemeint ist."
    assert asked == []
    async_expose_entity(hass, "conversation", entry.entity_id, True)
    assert await say("Was steht auf der Einkaufsliste", here) == "Auf der Liste: Milch, Brot."
    assert await say("Lies mir die Einkaufsliste vor", here) == "Auf der Liste: Milch, Brot."
    assert await say("What's on my shopping list?", here, "en") == "On the list: Milch, Brot."
    assert asked[0] == {"entity_id": entry.entity_id, "status": ["needs_action"]}
    # An announcement about a list is none of our questions.
    before = len(asked)

    async def announce(tablets, fields, **more):
        return dict.fromkeys((tablet.id for tablet in tablets), "heard")

    monkeypatch.setattr(made, "announce", announce)
    assert await say("Tell everybody to check the shopping list", here, "en") == "I have told everybody."
    assert len(asked) == before
    items[:] = [{"summary": str(number)} for number in range(13)]
    assert (await say("Was müssen wir noch einkaufen", here)).endswith("8, 9, und 3 weitere.")
    items.clear()
    assert await say("Was steht auf der Einkaufsliste", here) == "Auf der Liste steht nichts."
