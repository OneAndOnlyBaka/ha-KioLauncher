# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentences about the house that Home Assistant does not know: lamps brighter and darker, the weather to come, lists.

Only what is exposed to the voice assistant is used. What Home Assistant understands by itself is left to it.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from . import agenda, spoken
from .appointment import days, is_only_day
from .calendar_talk import with_days
from .words import reply

if TYPE_CHECKING:
    from homeassistant.components.conversation import ConversationInput

    from .sentences import Sentences
    from .tablet import Tablet

_ASSISTANT = "conversation"
_WITHIN = 10.0
_LAMPS_WITHIN = 2.0

# Lamps

# "Lichtkeller", "dunkle", "Einkaufliste" and the like are what speech recognition often makes of it.
_LIGHT = {
    "de": ["(mach|mache|stell|stelle|dreh|drehe) {lamp} (heller|dunkler|dunkel|dunkle)",
           "(mach|mache) [das] Lichtkeller",
           "[(das|die)] (Licht|Lichter|Lampe|Lampen|Beleuchtung) [(in|im|auf) {where}] (heller|dunkler|dunkle)"
           " [(machen|stellen|drehen)]", "[(das|den)] (Display|Bildschirm) [(in|im|auf) {where}] (heller|dunkler)",
           "(dimm|dimme|dimmt) {lamp}",
           "(erhöh|erhöhe|verringer|verringere|reduzier|reduziere|senk|senke) [die] Helligkeit"
           " [(von|vom|der|des|in|im|auf) {lamp}]"],
    "en": ["make {lamp} (brighter|darker|dimmer)",
           "[the] (light|lights|lamp|lamps) [(in|on) {where}] (brighter|darker|dimmer|up|down)",
           "[the] (display|screen) [(in|on) {where}] (brighter|darker|dimmer)",
           "turn (up|down) [the] (display|screen) brightness",
           "(dim|brighten) {lamp}", "turn (up|down) [the] (light|lights|lamp|lamps) [(in|on) {where}]",
           "turn [the] (light|lights|lamp|lamps) [(in|on) {where}] (up|down)",
           "(increase|decrease|raise|lower|reduce|turn up|turn down) [the] brightness [(of|in|on) {lamp}]"],
}  # fmt: skip
_UP = r"heller|erhöhe?|brighter|brighten|up|increase|raise"
_DOWN = r"dunkler?|dunkel|dimm[et]?|verringere?|reduziere?|senke?|darker|dimmer|dim|down|decrease|lower|reduce"
_DISPLAY = re.compile(
    r"(?:display|bildschirm|screen|displayhelligkeit|bildschirmhelligkeit)s?(?:\s+(?:in|im|auf|von|on)\s+(?P<where>.+))?",
    re.IGNORECASE,
)
# These say the direction at the beginning, all others at the end: "make the down lights brighter".
_VERB_FIRST = re.compile(
    r"\W*(?:turn\s+(?:up|down)|dim|brighten|increase|decrease|raise|lower|reduce|erhöh|verringer|reduzier|senk)", re.IGNORECASE
)
_PERCENT = re.compile(r"\b(?:(?:um|by)\s+)?([\w-]+(?:\s+(?:and\s+)?[\w-]+)?)\s*(?:%|prozent\b|percent\b)", re.IGNORECASE)
# "Dim the light to 30 percent"
_TO = re.compile(r"\b(?:auf|to|zu)\s+([\w-]+(?:\s+[\w-]+)?)\s*(?:%|prozent\b|percent\b)", re.IGNORECASE)
_LITTLE = re.compile(
    r"\b(?:ein\s+)?(?:bisschen|klein wenig|wenig)\b|\betwas\b|\b(?:just\s+)?a\s+(?:little\s+)?(?:bit|little)\b|\bslightly\b",
    re.IGNORECASE,
)
_MUCH = re.compile(r"\bviel\b|\bdeutlich\b|\b(?:a\s+lot|much)\b", re.IGNORECASE)
_ONLY_LIGHT = r"(?:lichter|lichts?|lampen?|beleuchtung|lights?|lamps?)"
_ARTICLE = r"(?:der|die|das|den|dem|des|the|my|meine?n?|unsere?n?|our)"
# Nobody says more than this, and searching it takes longer the more there is.
_LONGEST = 300
_STEP, _STEP_LITTLE, _STEP_MUCH = 20, 10, 40


@dataclass(frozen=True)
class Wish:
    """How much brighter, or how bright, which lamps are to be: by name, by place, all, or else those of the room."""

    step: int
    lamp: str = ""
    place: str = ""
    every: bool = False
    to: int | None = None
    display: bool = False


def light_wish(text: str, language: str) -> Wish | None:
    """Understand "make the light in the kitchen a bit brighter". None if it is about something else."""
    text = " ".join(text.strip(" .,!?").split())
    if len(text) > _LONGEST:
        return None
    text = re.sub(r"\blichtkeller$", "Licht heller", text, flags=re.IGNORECASE)
    ways = list(re.finditer(rf"\b(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\b", text, re.IGNORECASE))
    if not ways:
        return None
    way = ways[0 if _VERB_FIRST.match(text) else -1]
    here = bool(re.search(r"\b(?:hier|here)\b", text, re.IGNORECASE))
    text = f"{text[: way.start()]} {text[way.end() :]}"
    step, to = _STEP, None
    if found := _TO.search(text):
        if (to := spoken.number(found[1], language)) is None or not 0 < to <= 100:
            return None
        text = f"{text[: found.start()]} {text[found.end() :]}"
    elif found := _PERCENT.search(text):
        # "the light 20 percent": the word before may belong to the number or not.
        words = found[1].split()
        said = next((at for at in range(len(words)) if spoken.number(" ".join(words[at:]), language)), None)
        step = spoken.number(" ".join(words[said:]), language) or 0 if said is not None else 0
        if not 0 < step <= 100:
            return None
        text = " ".join([text[: found.start()], *words[:said], text[found.end() :]])
    elif _LITTLE.search(text):
        step, text = _STEP_LITTLE, _LITTLE.sub(" ", text)
    elif _MUCH.search(text):
        step, text = _STEP_MUCH, _MUCH.sub(" ", text)
    who = re.sub(
        r"\b(?:mach(?:en?|t)?|make|stell(?:en?|t)?|dreh(?:en?|t)?|turn|helligkeit|brightness|bitte|please|mal|hier"
        r"|here|wieder|noch|again|es|it|um|by)\b", " ", text, flags=re.IGNORECASE)  # fmt: skip
    who = re.sub(rf"^(?:(?:von|vom|of|{_ARTICLE})(?:\s+|$))+", "", " ".join(who.split()), flags=re.IGNORECASE)
    every = bool(re.match(r"(?:alle|all|sämtliche)\b", who, re.IGNORECASE))
    who = re.sub(rf"^(?:alle|all|sämtliche)\b\s*(?:{_ARTICLE}\s+)?", "", who, flags=re.IGNORECASE)
    every = every and not here
    size = step if way["up"] else -step
    if display := _DISPLAY.fullmatch(who):
        where = re.sub(rf"^{_ARTICLE}\s+", "", display["where"] or "", flags=re.IGNORECASE)
        return Wish(size, place=where, to=to, display=True)
    in_place = re.fullmatch(rf"(?:{_ONLY_LIGHT}\s+)?(?:in|im|auf|on)\s+(?:{_ARTICLE}\s+)?(.+)", who, re.IGNORECASE)
    if in_place:
        return Wish(size, place=in_place[1], to=to)
    if not who or re.fullmatch(_ONLY_LIGHT, who, re.IGNORECASE):
        return Wish(size, every=every, to=to)
    return Wish(size, lamp=who, to=to)


# Weather

_NIGHT = re.compile(r"\b(?:nachts?|night|tonight)\b", re.IGNORECASE)
_WEATHER = with_days({
    "de": ["wie (wird|ist|sieht) [das] Wetter {day} [aus]", "wie (wird|sieht) das Wetter [aus]",
           "(was|was für) [ein] Wetter (wird|gibt|haben|bekommen|kriegen) [(es|wir)] {day}",
           "was (wird|gibt es) {day} für [ein] Wetter",
           "[(der|die)] (Wetter|Wettervorhersage|Wetterbericht) [(für|von)] {day}", "(Wettervorhersage|Wetterbericht)",
           "wie (warm|kalt|heiß|heiss) wird es [{day}]",
           "wie (warm|kalt|heiß|heiss) ist es {day}", "wie viel Grad (wird|werden|gibt|haben|bekommen) [(es|wir)] {day}",
           "wie (wird|ist|hoch ist|hoch wird) die Temperatur {day}"],
    "en": ["(what is|what's|how is|how's|what will|how will) the weather [(going to be|gonna be|looking|be)] [like] [for] {day}",
           "(what is|what's) the weather (going to be|gonna be) [like]", "what will the weather be [like]",
           "[the] (weather|weather forecast|forecast|weather report) [for] {day}",
           "(what is|what's) the (weather forecast|forecast) [for] [{day}]",
           "how (warm|cold|hot) (will it be|will it get|is it going to be|is it going to get|does it get) [{day}]",
           "(what is|what's|what will) the temperature [(going to be|be)] [for] {day}"],
})  # fmt: skip
_RAIN = with_days({
    "de": ["(regnet|schneit) es {day}", "(regnet|schneit) es {day} [(noch|wieder)]",
           "(wird|soll) es [{day}] [noch] (regnen|schneien)", "(gibt es|kommt) {day} [(noch|wieder)] (Regen|Schnee|Schneefall)",
           "(brauche|brauch|brauchen) (ich|wir) [{day}] [(einen|den)] (Regenschirm|Regenschein|Schirm)"],
    "en": ["(will it|is it going to|is it gonna|does it) (rain|snow) [{day}]", "will there be [any] (rain|snow) [{day}]",
           "(do I|will I|do we) need an umbrella [{day}]", "should I take an umbrella [{day}]"],
})  # fmt: skip
_SNOW_WORD = re.compile(r"\bschnei|\bschnee|\bsnow", re.IGNORECASE)
_WET = {"rainy", "pouring", "lightning-rainy", "snowy-rainy", "hail", "snowy"}
_SNOW = {"snowy", "snowy-rainy"}
# What decides how a longer time is called, if it comes at all.
_WORST = ("exceptional", "hail", "pouring", "lightning-rainy", "snowy", "snowy-rainy", "rainy", "lightning")
# What forecasts a weather entity has, by the bit that says so.
_KINDS = {"daily": 1, "hourly": 2, "twice_daily": 4}
_LIKELY = 50


@dataclass(frozen=True)
class Outlook:
    """What is expected in some hours."""

    condition: str | None
    low: float | None
    high: float | None
    chance: float | None

    def wet(self, snow: bool) -> bool:
        """Return whether rain or snow has to be reckoned with."""
        if snow:
            return self.condition in _SNOW
        return self.condition in _WET or (self.chance or 0) >= _LIKELY

    def tells(self, snow: bool) -> bool:
        """Return whether anything is known about rain or snow."""
        return self.condition is not None or (self.chance is not None and not snow)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) and abs(value) < 1000 else None


def _degrees(value: float, language: str) -> str:
    """Return a temperature as it is spoken: a sign would be read as a dash."""
    whole = round(value)
    return str(whole) if whole >= 0 else f"{reply(language, 'minus')} {-whole}"


def outlook(entries: Iterable[Any], start: datetime, end: datetime, *, night: bool = False) -> Outlook | None:
    """Put together what a forecast says about a time. None if it says nothing."""
    found: list[Mapping[str, Any]] = []
    for entry in entries:
        at = dt_util.parse_datetime(str(entry.get("datetime"))) if isinstance(entry, Mapping) else None
        # Without a zone it is the time at home.
        if at is not None and start <= (dt_util.as_local(at) if at.tzinfo else at.replace(tzinfo=start.tzinfo)) < end:
            found.append(entry)
    if night:
        found = [entry for entry in found if entry.get("is_daytime") is False] or found
    if not found:
        return None

    def numbers(*keys: str) -> list[float]:
        return [value for entry in found for key in keys if (value := _number(entry.get(key))) is not None]

    # Rain counts whenever it falls. Otherwise the sky is that of the day.
    every = [str(entry["condition"]) for entry in found if entry.get("condition")]
    by_day = [entry for entry in found if entry.get("is_daytime") is not False] or found
    skies = [str(entry["condition"]) for entry in by_day if entry.get("condition")]
    condition = next((bad for bad in _WORST if bad in every), max(skies, key=skies.count) if skies else None)
    return Outlook(
        condition,
        min(numbers("temperature", "templow"), default=None),
        max(numbers("temperature"), default=None),
        max(numbers("precipitation_probability"), default=None),
    )


# Lists

_NAMES = {
    "de": "(Einkaufsliste|Einkaufliste|Einkaufszettel|Liste|To-do-Liste|To do Liste|Todo-Liste|Todoliste|Aufgabenliste"
          "|{list} Liste|Liste {list})",
    "en": "(shopping list|grocery list|list|to-do list|to do list|todo list|{list} list)",
}
_LIST = {
    "de": [f"was (steht|ist|haben wir|habe ich) [(alles|noch|so)] auf [(der|meiner|unserer|dem|meinem|unserem)] {_NAMES['de']}",
           f"(lies|lese|ließ|liest|liess|liesst|ließt) [(mir|uns)] [(die|meine|unsere|den|meinen|unseren)] {_NAMES['de']} [vor]",
           f"(nenn|nenne|sag|sage) [(mir|uns)] [(die|meine|unsere)] {_NAMES['de']}",
           "was (muss|müssen|soll|sollen) (ich|wir) [noch] [alles] (einkaufen|kaufen|besorgen)"],
    "en": [f"(what is|what's) on [(the|my|our)] {_NAMES['en']}", f"(read|tell) [(me|us)] [(the|my|our)] {_NAMES['en']}",
           "what do (I|we) (need|have) to buy"],
}  # fmt: skip
_SHOPPING = re.compile(r"einkauf|shopping|grocer|\bkaufen\b|\bbesorgen\b", re.IGNORECASE)
_TO_BUY = re.compile(r"\b(?:einkaufen|kaufen|besorgen|buy)\b", re.IGNORECASE)
_LEAD = re.compile(
    rf"^.*?\b(?:(?:auf|on)|(?:lies|lese|ließ|liest|liesst|liess|ließt|nenne?|sage?|read|tell)(?:\s+(?:mir|uns|me|us))?)\b\s*(?:{_ARTICLE}\s+)?",
    re.IGNORECASE,
)
_TELL_ALL = re.compile(r"\W*(?:sage?|tell)\s+(?:allen|überall|everyone|everybody)\b", re.IGNORECASE)
_MOST = 10
_LONGEST_ITEM = 80


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", name.casefold()).split())


def _key(name: str) -> str:
    """Return what is special in the name of a list: "garten" of "Gartenliste" and of "Liste Garten"."""
    return re.sub(r"^liste? | ?liste?$|^liste?$", "", _plain(name)).replace(" ", "")


def choose_list(text: str, lists: Mapping[str, str], shopping: Iterable[str]) -> str | None:
    """Return the list that is meant, of those by entity and name. `shopping` are Home Assistant's own shopping lists."""
    if len(text) > _LONGEST:
        return None
    buy = bool(_TO_BUY.search(text))
    said = "" if buy else _key(re.sub(r"\s+vor$", "", _LEAD.sub("", text.strip(" .,!?"), count=1), flags=re.IGNORECASE))
    keys = {ident: _key(name) for ident, name in lists.items()}
    if not buy:
        if found := next((ident for ident, key in keys.items() if key == said), None):
            return found
        if not said:
            return next(iter(keys)) if len(keys) == 1 else None
    if buy or _SHOPPING.match(said):
        named = [ident for ident, name in lists.items() if _SHOPPING.search(name)]
        return next(iter([ident for ident in shopping if ident in lists] + named), None)
    return None


class HomeTalk:
    """Answers and acts on them."""

    def __init__(self, hass: HomeAssistant, sentences: Sentences) -> None:
        """Begin without listening."""
        self.hass = hass
        self._sentences = sentences

    def start(self) -> list[CALLBACK_TYPE]:
        """Listen from now on."""
        register = self._sentences.register
        pairs = ((_LIGHT, self._light), (_WEATHER, self._weather), (_RAIN, self._weather), (_LIST, self._list))
        return [register(texts, act) for texts, act in pairs]

    def _exposed(self, domain: str) -> list[State]:
        return [
            state
            for state in self.hass.states.async_all(domain)
            if state.state != "unavailable" and async_should_expose(self.hass, _ASSISTANT, state.entity_id)
        ]

    # Lamps

    def _area(self, given: ConversationInput) -> str | None:
        device = dr.async_get(self.hass).async_get(given.device_id) if given.device_id else None
        return device.area_id if device else None

    def _lamps(self, wish: Wish, area: str | None) -> list[State]:
        """Return the lamps that are meant."""

        def matching(**fields: Any) -> list[State]:
            wanted = intent.MatchTargetsConstraints(domains={"light"}, assistant=_ASSISTANT, **fields)
            found = intent.async_match_targets(self.hass, wanted, intent.MatchTargetsPreferences(area_id=area))
            return list(found.states) if found.is_match else []

        def placed(name: str) -> list[State]:
            return matching(area_name=name) or matching(floor_name=name)

        if wish.place:
            return placed(wish.place)
        if wish.every:
            return matching()
        if not wish.lamp:
            return matching(area_name=area) if area else []
        if found := matching(name=wish.lamp):
            return found
        # "The kitchen lights", "das Küchenlicht", "die Lampe Anna".
        room = re.sub(rf"\s*-?{_ONLY_LIGHT}$", "", wish.lamp, flags=re.IGNORECASE).strip()
        bare = re.sub(rf"^{_ONLY_LIGHT}\s+", "", wish.lamp, flags=re.IGNORECASE)
        if bare != wish.lamp:
            return matching(name=bare)
        if not room or room == wish.lamp:
            return []
        if compound := matching(name=wish.lamp.replace(" ", "")):
            # "Decken Lampe"
            return compound
        # German puts a letter between the two words.
        for name in dict.fromkeys((room, room.removesuffix("n"), room.removesuffix("s"))):
            if found := placed(name):
                return found
        return []

    async def _light(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        language = given.language
        if (wish := light_wish(given.text, language)) is None:
            return await self._sentences.pass_or(given, "no_lamp", errors=False)
        if wish.display:
            return await self._sentences.brighten(given, tablet, wish.place, wish.step, wish.to)
        area = self._area(given)
        if not wish.lamp and not wish.place and not wish.every and not area:
            return reply(language, "which_lamp")
        lamps = [
            lamp for lamp in self._lamps(wish, area)
            if lamp.state in ("on", "off") and set(lamp.attributes.get("supported_color_modes") or ()) - {"onoff", "unknown"}
        ]  # fmt: skip
        if not lamps:
            return await self._sentences.pass_or(given, "no_lamp", errors=False)
        lit = [lamp for lamp in lamps if lamp.state == "on"]
        # Nobody wants the lamps of the whole house on by that.
        if not lit and (wish.every or (wish.step < 0 and wish.to is None)):
            return reply(language, "lamps_off")
        wanted: dict[int, list[str]] = {}
        for lamp in lit or lamps:
            now = round((_number(lamp.attributes.get("brightness")) or 0) * 100 / 255) if lit else 0
            # Darker is not off.
            if (then := wish.to or max(1, min(100, now + wish.step))) != now or wish.to:
                wanted.setdefault(then, []).append(lamp.entity_id)
        if not wanted:
            return reply(language, "lamps_brightest" if wish.step > 0 else "lamps_darkest")
        calls = [
            self.hass.async_create_task(
                self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": idents, "brightness_pct": percent}, blocking=True, context=given.context
                )
            )
            for percent, idents in wanted.items()
        ]
        # A lamp that does not answer should not keep everybody waiting for the reply.
        done, _ = await asyncio.wait(calls, timeout=_LAMPS_WITHIN)
        if any(call.exception() for call in done):
            return reply(language, "failed")
        return reply(language, "ok")

    # Weather

    async def _ask(self, domain: str, service: str, fields: dict[str, Any], given: ConversationInput) -> dict[str, Any]:
        """Ask an entity for something, or fail."""
        try:
            async with asyncio.timeout(_WITHIN):
                answer = await self.hass.services.async_call(
                    domain, service, fields, blocking=True, return_response=True, context=given.context
                )
        except TimeoutError as err:
            raise HomeAssistantError("It does not answer") from err
        part: Any = (answer or {}).get(fields["entity_id"])
        return part if isinstance(part, dict) else {}

    async def _weather(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        language, now = given.language, dt_util.now()
        wanted = days(given.text, language, now.date())
        if wanted is None and "date" in slots:
            return reply(language, "no_day")
        first = wanted.first if wanted else now.date()
        number, hours = (wanted.number, wanted.hours) if wanted else (1, (0, 24))
        snow = bool(_SNOW_WORD.search(given.text))
        rain = snow or bool(re.search(r"regn|regen|schirm|\brain|umbrella", given.text, re.IGNORECASE))
        if "date" in slots and not is_only_day(slots["date"], language, now.date()):
            # "On Friday in London"
            return reply(language, "only_here")
        night = number == 1 and bool(_NIGHT.search(given.text))
        if night:
            hours = (21, 30)
        stations = [one for one in self._exposed("weather") if int(one.attributes.get("supported_features") or 0) & 7]
        if not stations:
            # Home Assistant would tell the weather of now, whatever day was asked for.
            if first != now.date() or rain:
                return reply(language, "no_weather")
            return await self._sentences.pass_or(given, "no_weather", errors=False)
        station = stations[0]
        kinds = [kind for kind, bit in _KINDS.items() if int(station.attributes["supported_features"]) & bit]
        # A day is best known as a whole, a part of it by the hour.
        order = ("daily", "twice_daily", "hourly") if hours == (0, 24) else ("hourly", "twice_daily", "daily")
        kinds.sort(key=order.index)
        forecasts: dict[str, list[Any]] = {}

        async def expected(day: date) -> tuple[Outlook, bool] | None:
            """Return what comes on a day, and whether it is about the hours asked for and not the whole day."""
            for kind in kinds:
                if kind not in forecasts:
                    fields = {"entity_id": station.entity_id, "type": kind}
                    entries = (await self._ask("weather", "get_forecasts", fields, given)).get("forecast")
                    forecasts[kind] = entries[:400] if isinstance(entries, list) else []
                part = hours if kind == "hourly" else (0, 24)
                start = datetime.combine(day, time(part[0]), now.tzinfo)
                end = datetime.combine(day + timedelta(days=part[1] // 24), time(part[1] % 24), now.tzinfo)
                if found := outlook(forecasts[kind], start, end, night=night):
                    return found, part != (0, 24)
            return None

        names = await async_get_translations(self.hass, language, "entity_component", {"weather"})
        told, wet, sure, whole = [], False, True, False
        for ahead in range(number):
            day = first + timedelta(days=ahead)
            if (found := await expected(day)) is None:
                sure = False
                continue
            what, in_part = found
            sure, whole = sure and what.tells(snow), whole or (not in_part and hours != (0, 24))
            name = agenda.day_name(language, day, now.date())
            if in_part:
                name = reply(language, "from_to", day=name, start=hours[0], end=hours[1] % 24 or 24)
            wet = wet or what.wet(snow)
            told.append(f"{agenda.upper(name)}: {self._described(what, language, names, rain)}")
        if not told:
            return reply(language, "no_forecast")
        text = ". ".join(told) + "."
        if len(told) < number:
            text += f" {reply(language, 'forecast_ends')}"
        if whole:
            text += f" {reply(language, 'no_hours')}"
        here = _number(station.attributes.get("temperature"))
        if not rain and here is not None and number == 1 and first == now.date() and hours == (0, 24):
            text = f"{reply(language, 'degrees_now', now=_degrees(here, language))} {text}"
        # "No" only if the whole time is known.
        return f"{reply(language, 'yes' if wet else 'no')} {text}" if rain and (wet or sure) else text

    def _described(self, what: Outlook, language: str, names: Mapping[str, str], rain: bool) -> str:
        """Return it as a part of a sentence."""
        parts = []
        if what.condition:
            sky = names.get(f"component.weather.entity_component._.state.{what.condition}", what.condition)
            parts.append(sky[:1].lower() + sky[1:] if language.partition("-")[0] != "de" or what.condition not in _NOUNS else sky)

        if what.high is not None and what.low is not None and round(what.low) != round(what.high):
            parts.append(reply(language, "degrees_from_to", low=_degrees(what.low, language), high=_degrees(what.high, language)))
        elif what.high is not None:
            parts.append(reply(language, "degrees", high=_degrees(what.high, language)))
        if what.chance is not None and (rain or what.chance >= _LIKELY):
            parts.append(reply(language, "rain_chance", chance=round(what.chance)))
        return ", ".join(parts) or reply(language, "no_forecast").rstrip(".")

    # Lists

    async def _list(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str | None:
        language = given.language
        if _TELL_ALL.match(given.text):
            # Another of our sentences, which has matched as well: it is an announcement.
            return None
        lists = {state.entity_id: state.name for state in self._exposed("todo")}
        registry = er.async_get(self.hass)
        shopping = [ident for ident in lists if (entry := registry.async_get(ident)) and entry.platform == "shopping_list"]
        if (chosen := choose_list(given.text, lists, shopping)) is None:
            return await self._sentences.pass_or(given, "no_list", errors=False)
        found = (await self._ask("todo", "get_items", {"entity_id": chosen, "status": ["needs_action"]}, given)).get("items")
        items = [
            " ".join(str(item.get("summary") or "").split())[:_LONGEST_ITEM]
            for item in (found if isinstance(found, list) else ())
            if isinstance(item, Mapping)
        ]
        if not (items := [item for item in items if item]):
            return reply(language, "list_empty")
        told = items[:_MOST]
        if (more := len(items) - _MOST) > 0:
            told.append(reply(language, "and_more", number=more))
        return reply(language, "list_has", items=", ".join(told))


# Conditions that German writes with a capital letter.
_NOUNS = {"fog", "hail", "lightning", "lightning-rainy", "pouring", "snowy", "snowy-rainy"}
