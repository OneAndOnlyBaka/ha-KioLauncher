# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentences for the voice assistant about what only a tablet can do: its alarms, its display, its pages, telling everybody.

They are found before Home Assistant's own, so they are only as wide as they have to be. What turns out to be meant for
Home Assistant, as "stop" while nothing rings, is handed back to it.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from . import messages, spoken
from .acting import acting_for
from .calendar_talk import CalendarTalk
from .const import PAGE_CLOCK, PAGE_TILES
from .home_talk import HomeTalk
from .tablet import Tablet
from .words import reply

if TYPE_CHECKING:
    from homeassistant.components.conversation import ConversationInput

    from .house import House

_OFF = {
    "de": ["(Wecker|Alarm) (aus|stopp|ausschalten|ausmachen)", "(stopp|stoppe|beende) [(den|meinen)] Wecker",
           "(mach|mache|schalt|schalte|stell|stelle) [(den|meinen)] Wecker (aus|ab)", "ich bin wach"],
    "en": ["alarm off", "(stop|turn off|switch off|silence) [(the|my)] alarm", "(turn|switch) [(the|my)] alarm off",
           "I am awake", "I'm awake"],
}  # fmt: skip
# These belong to Home Assistant, too. They are ours only while a tablet rings.
_STOP = {
    "de": ["(stopp|stop|aus|ruhe)", "(stopp|stop|stoppe|beende) [den] Timer",
           "(mach|mache|schalt|schalte) [den] Timer aus", "Timer (aus|stopp|stop)"],
    "en": ["(stop|quiet)", "(stop|turn off|silence) [the] timer", "timer (off|stop)"],
}  # fmt: skip
_TIMERS_OFF = {
    "de": ["(lösch|lösche|brich|beende|stopp|stoppe) alle [meine] Timer [ab]", "[(alle|den|die|meine|alle meine)]"
           " Timer (abbrechen|löschen|stoppen|beenden)",
           "(lösch|lösche|brich) [(den|die|meinen|meine)] Timer [ab]"],
    "en": ["(cancel|delete|clear|stop) [(all|all my|all the|all of my|the|my)] timers", "(cancel|delete|clear) [(the|my)] timer"],
}  # fmt: skip
_SNOOZE = {
    "de": ["(Schlummern|Snooze)", "(weiter|noch) schlummern", "lass mich [noch] schlafen"],
    "en": ["snooze", "let me sleep"],
}
_SNOOZE_FOR = {
    "de": ["(Schlummern|Snooze) [(für|noch)] {minutes} Minute[n]", "noch {minutes} Minute[n] [(schlafen|schlummern)]",
           "{minutes} Minute[n] (noch|schlummern)"],
    "en": ["snooze [for] {minutes} minute[s]", "{minutes} more minute[s]"],
}  # fmt: skip
# "weg", "weckt" and "ein" are what speech recognition often makes of it.
_WAKE = {
    "de": ["(weck|wecke|weckt|weg) (mich|uns) {when}",
           "(stell|stelle|setz|setze|erstell|erstelle|mach|mache) [(mir|uns)] [(den|einen|ein|meinen)] (Wecker|Alarm) {when}",
           "(Wecker|Alarm) (auf|um|für|in|heute|morgen|übermorgen|jeden) {when}"],
    "en": ["wake (me|us) [up] {when}", "(set|create|make) [(me|us)] [(an|the|my|a)] alarm {when}",
           "(set|create|make) (an|a|my|the) {when} alarm", "alarm (for|at|in) {when}"],
}  # fmt: skip
_UNSET = {
    "de": ["(lösch|lösche|entfern|entferne|streich|streiche) [(den|meinen|alle|die|meine|alle meine)]"
           " [nächsten] Wecker [{which}]",
           "[(den|meinen|alle|die|meine|alle meine)] [nächsten] Wecker [{which}] (löschen|abbrechen|entfernen|abstellen)",
           "alle [meine] Wecker (aus|ausschalten)",
           "(mach|mache|schalt|schalte|stell|stelle) alle [meine] Wecker (aus|ab)",
           "[(mach|mache|schalt|schalte|stell|stelle)] [(den|meinen)] Wecker {which} (aus|ab|ausschalten|ausmachen|deaktivieren)",
           "(deaktivier|deaktiviere) [(den|meinen)] Wecker {which}"],
    "en": ["(cancel|delete|remove|clear) [(the|my|all|all my|all the|all of my)] [next] alarm[s] [{which}]",
           "(cancel|delete|remove|clear|turn off|switch off|disable) [(the|my)] {which} alarm",
           "(turn|switch) [(the|my)] {which} alarm off",
           "(turn off|switch off) (all|all my|all the|all of my) alarms",
           "(turn off|switch off) (the|my) alarm (for|at|on|called|named) {which}",
           "[(turn|switch)] [(the|my)] alarm (for|at|on|called|named) {which} off"],
}  # fmt: skip
# An alarm that is there, by its name or its time.
_SET_ON = {
    "de": ["[(stell|stelle|setz|setze)] [(mir|uns)] [(den|einen|ein|meinen)] (Wecker|Alarm) {which}"
           " (an|ein|einschalten|anschalten|anmachen|aktivieren)",
           "(mach|mache|schalt|schalte) [(mir|uns)] [(den|einen|ein|meinen)] (Wecker|Alarm) {which} (an|ein)",
           "(aktivier|aktiviere) [(den|meinen)] Wecker {which}"],
    "en": ["(turn on|switch on|enable|activate) [(the|my)] {which} alarm", "(turn|switch) [(the|my)] {which} alarm on",
           "(turn on|switch on|enable|activate) [(the|my)] alarm (for|at|called|named) {which}",
           "(turn|switch) [(the|my)] alarm (for|at|called|named) {which} on"],
}  # fmt: skip
_ASK = {
    "de": ["(welche|was für) Wecker (sind|habe ich|gibt es) [(gestellt|eingestellt|aktiv|an)]",
           "wann (klingelt|geht|ist|kommt) [(mein|der)] [nächste[r]] Wecker [los]",
           "(habe|hab) ich [(einen|noch einen)] Wecker [gestellt]", "ist [(ein|mein|der)] Wecker (gestellt|an)",
           "sind [(meine|noch)] Wecker (gestellt|an)", "wann (werde ich|werden wir) geweckt",
           "(auf|für) (wann|wie viel Uhr) ist [(mein|der)] [nächste] Wecker gestellt",
           "(zeig|zeige|nenn|nenne) [mir] [(alle|die|meine|alle meine)] Wecker"],
    "en": ["(what|which) alarms (are|do I have) [(set|on)]", "when (is|does) [(my|the)] [next] alarm [(go off|ring|set)]",
           "(do I have|are there|is there) [(an|any)] alarm[s] [set]", "is [(my|the|an)] alarm (set|on)",
           "(show|list|tell) [me] [(my|the|all|all my)] alarms", "what time is [(my|the)] [next] alarm [set] [for]",
           "(what is|what's) [(my|the)] [next] alarm"],
}  # fmt: skip
_SLEEP = {
    "de": ["(stell|stelle) [(den|einen)] (Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) [auf|für|von|in] {minutes} Minute[n]",
           "(Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) [auf|für|von|in] {minutes} Minute[n]",
           "[mach[e]] [die] Musik in {minutes} Minute[n] (aus|ausschalten|ausmachen)"],
    "en": ["[set] [(a|the)] sleep timer [(for|to|of)] {minutes} minute[s]", "(stop|turn off) the music in {minutes} minute[s]"],
}  # fmt: skip
_SLEEP_OFF = {
    "de": ["(Sleeptimer|Sleep-Timer|Sleep Timer|Schlaftimer) (aus|abbrechen|ausschalten)"],
    "en": ["(cancel|stop|turn off) [the] sleep timer"],
}
# Brighter and darker are in home_talk.py, with the lamps.
_SCREEN = {
    "de": ["(Display|Bildschirm) [(in|im|auf) {where}] (aus|an|ein|ausschalten|einschalten)",
           "(mach|mache|schalt|schalte|stell|stelle) [(das|den)] (Display|Bildschirm)"
           " [(in|im|auf|von) {where}] (aus|an|ein|ab)",
           "[(mach|mache|stell|stelle|setz|setze)] [(das|den|die)] (Display|Bildschirm|Displayhelligkeit|Bildschirmhelligkeit"
           "|Helligkeit (des Displays|des Bildschirms|vom Display|vom Bildschirm)) auf {percent} (Prozent|%)"],
    "en": ["(turn|switch) (on|off) [the] (display|screen) [(in|on) {where}]", "(turn|switch) [the] (display|screen) (on|off)",
           "(display|screen) (on|off)",
           "[(set|turn)] [the] (display|screen) [brightness] to {percent} (percent|%)"],
}  # fmt: skip
_NIGHT = {
    "de": ["Nachtmodus (an|ein|aus|einschalten|ausschalten)", "(mach|mache|schalt|schalte) [den] Nachtmodus (an|ein|aus)"],
    "en": ["night mode (on|off)", "(turn|switch) (on|off) [the] night mode", "(turn|switch) [the] night mode (on|off)"],
}
_HOME = {
    "de": ["[(geh|gehe|zurück|geh zurück|gehe zurück)] [(zum|zur|auf den|auf die)] (Startbildschirm|Startseite)"],
    "en": ["[(go|go back|back)] [to] [the] home screen", "go [back] home"],
}
_MUSIC = {
    "de": ["(spiel|spiele) [(mir|uns)] [(etwas|ein bisschen|ein wenig|irgendwelche)] Musik [ab]", "Spielmusik",
           "[(mach|mache|schalt|schalte)] [die] Musik (an|ein)"],
    "en": ["play [(me|us)] [(some|the)] music", "(turn|put|switch) on [(some|the)] music", "music on"],
}  # fmt: skip
_RADIO = {
    "de": ["(spiel|spiele) [(das|etwas)] Radio [ab]", "[(mach|mache|schalt|schalte)] [das] Radio (an|ein)"],
    "en": ["play [(the|some)] radio", "(turn|put|switch) on [the] radio", "radio on"],
}
_PLAYING = {
    "de": ["was (läuft|spielt|höre ich) [(da|gerade|hier|da gerade)] [für (Musik|ein Lied)]",
           "wie heißt (das|dieses|der) (Lied|Titel|Song)",
           "(welches|was für ein) (Lied|Song) (ist das|läuft [(da|gerade)])", "von wem ist (das|dieses) (Lied|Song)"],
    "en": ["(what is|what's) playing [(now|right now)]", "(what|which) (song|music|track) is (this|playing|that)",
           "(what is|what's) (this|that) song", "(what is|what's) the name of this song", "who (sings|is singing) (this|that)"],
}  # fmt: skip
_TELL = {
    "de": ["(sag|sage) (allen|überall) [Bescheid] [dass] {message}", "Durchsage [an alle] {message}"],
    "en": ["tell (everyone|everybody) [that] {message}", "(announce|broadcast) [everywhere] [that] {message}"],
}
_SHOW = {
    "de": ["(zeig|zeige|öffne) [(mir|uns)] [(die|den|das)] ({pages}) [(auf|in|im) {where}]"],
    "en": ["(show|open) [(me|us)] [the] ({pages}) [(on|in) {where}]"],
}
_CLOCK = {"de": "Uhr", "en": "clock"}
_TILES = {"de": "Kacheln", "en": "tiles"}
_ALL = {"alle", "alles", "all"}
_NEXT = {"nächsten", "next"}
_OFF_WORDS = {"aus", "ab", "off", "ausschalten"}
_ON_WORDS = {"an", "ein", "einschalten", "anschalten", "anmachen", "aktivieren"}
# With these somebody wants another alarm, even if there is one at that time.
_ANOTHER = {"stell", "stelle", "stellt", "setz", "setze", "einen"}
# What can stand before the name of an alarm.
_CALLED = re.compile(r"^((für|for|namens|called|named)\s+)?((den|die|das|der|the|my)\s+)?")
# How long the tablet has to say that it cannot switch its display off.
_REFUSAL = 1.0
# How long it has to report an alarm that was set.
_REPORT = 4.0

type Act = Callable[[ConversationInput, dict[str, str], Tablet | None], Awaitable[str | None]]


# What speech recognition often hears instead of the word at the beginning.
_HEARD = {"(mach|mache": "|macht", "(zeig|zeige": "|zeigt", "(stell|stelle": "|stellt", "(lösch|lösche": "|löscht|löschet"}


def _every(texts: dict[str, list[str]]) -> list[str]:
    made = []
    for text in (text for part in texts.values() for text in part):
        for said, heard in _HEARD.items():
            text = text.replace(said, said + heard)
        made.append(text)
    return made


def _key(name: str) -> str:
    """Return a name as it is compared: whether it is written with a hyphen, in one word or in two cannot be heard."""
    return re.sub(r"[\W_]", "", name.casefold())


def _plain(name: str) -> str:
    """Return a name as it can stand in a sentence, without what has a meaning there."""
    return " ".join(re.sub(r"[^\w\s'-]", " ", name).split())


class Sentences:
    """Listens for the sentences as long as the entry for all tablets is loaded."""

    def __init__(self, house: House) -> None:
        """Begin without listening."""
        self.hass: HomeAssistant = house.hass
        self._house = house
        self._stops: list[CALLBACK_TYPE] = []
        self._pages: CALLBACK_TYPE | None = None
        self._calendar = CalendarTalk(house, self)
        # The alarms that ring or are snoozed, by tablet.
        self._rings: dict[str, tuple[str, Any]] = {}

    @callback
    def start(self) -> CALLBACK_TYPE:
        """Listen from now on. Returns what ends it."""
        if "conversation" not in self.hass.config.components:
            return lambda: None
        for texts, act in (
            (_OFF, self._off),
            (_STOP, self._stop_ringing),
            (_TIMERS_OFF, self._timers_off),
            (_SNOOZE, self._snooze),
            (_SNOOZE_FOR, self._snooze_for),
            (_WAKE, self._wake),
            (_UNSET, self._unset),
            (_SET_ON, self._set_on),
            (_ASK, self._ask),
            (_SLEEP, self._sleep),
            (_SLEEP_OFF, self._sleep_off),
            (_SCREEN, self._screen),
            (_NIGHT, self._night),
            (_HOME, self._home),
            (_MUSIC, self._music),
            (_RADIO, self._radio),
            (_PLAYING, self._playing),
            (_TELL, self._tell),
        ):
            self._stops.append(self.register(texts, act))
        self._stops += HomeTalk(self.hass, self).start()
        self._stops.append(self._house.listen("alarm", self._on_alarm))
        self._stops.append(self._house.listen("alarms", self._on_alarms))
        self._stops.append(self._house.listen("offline", self._on_offline))
        self._stops.append(self._house.showing.on_change(self._on_pages))
        self._on_pages()
        self._stops.append(self._house.on_change(self._calendar.look))
        self._stops.append(self._calendar.stop)
        self._calendar.look()
        return self.stop

    @callback
    def stop(self) -> None:
        """Listen no longer."""
        for stop in [*self._stops, *([self._pages] if self._pages else [])]:
            stop()
        self._stops, self._pages = [], None

    @callback
    def register(self, texts: dict[str, list[str]], act: Act) -> CALLBACK_TYPE:
        """Listen for sentences, by language, and for what is often heard instead of them."""
        return self._register_plain(_every(texts), act)

    @callback
    def _register_plain(self, sentences: list[str], act: Act) -> CALLBACK_TYPE:
        from homeassistant.components.conversation import get_agent_manager

        async def heard(given: ConversationInput, result: Any) -> str | None:
            slots = {name: str(entity.text or entity.value).strip() for name, entity in result.entities.items()}
            try:
                return await act(given, slots, self._tablet(given))
            except (HomeAssistantError, ValueError, OverflowError):
                # Numbers and dates can be said that do not exist, and texts that are too long.
                return reply(given.language, "failed")

        return get_agent_manager(self.hass).register_trigger(sentences, heard)

    @callback
    def _tablet(self, given: ConversationInput) -> Tablet | None:
        """Return the tablet that was spoken to, or else the only one that can be meant."""
        tablets = list(self._house.tablets.values())
        device = dr.async_get(self.hass).async_get(given.device_id) if given.device_id else None
        if device is not None:
            for tablet in tablets:
                if (own := tablet.device) is not None and own.id == device.id:
                    return tablet
            if device.area_id:
                tablets = [tablet for tablet in tablets if tablet.area_id == device.area_id] or tablets
        return tablets[0] if len(tablets) == 1 else None

    async def _send(self, tablet: Tablet, what: str, payload: Any) -> None:
        """Tell a tablet something, or fail: what it does not get is lost, and nobody should be told otherwise."""
        if not tablet.online:
            raise HomeAssistantError("The tablet is not connected")
        await tablet.send(what, payload)

    async def _reported(self, tablet: Tablet, done: Callable[[dict[str, dict[str, Any]]], bool]) -> None:
        """Wait until the tablet's own list of alarms is as it was told, or fail. It may have refused; somebody relies on it."""
        told = asyncio.Event()

        def is_done() -> bool:
            return done({str(alarm.get("id")): alarm for alarm in tablet.alarms or ()})

        @callback
        def heard(of: Tablet, fields: dict[str, Any]) -> None:
            if is_done():
                told.set()

        stop = tablet.listen("alarms", heard)
        try:
            if not is_done():
                async with asyncio.timeout(_REPORT):
                    await told.wait()
        except TimeoutError as err:
            raise HomeAssistantError("The tablet has not taken it") from err
        finally:
            stop()

    @callback
    def own(self, given: ConversationInput, tablet: Tablet | None) -> Tablet | None:
        """Return the tablet if it was spoken to itself, and not a loudspeaker beside it or somewhere else."""
        return tablet if tablet and (not given.device_id or (tablet.device and tablet.device.id == given.device_id)) else None

    async def _pass(self, given: ConversationInput, *, errors: bool = True) -> str | None:
        """Have Home Assistant do what it would have done without us. Nothing if it does not know what to do either.

        Without `errors` also if it has tried in vain.
        """
        from homeassistant.components.conversation import async_handle_intents
        from homeassistant.components.conversation.chat_log import current_chat_log

        if (log := current_chat_log.get()) is None or (done := await async_handle_intents(self.hass, given, log)) is None:
            return None
        if done.error_code is not None and not errors:
            return None
        return str(done.speech.get("plain", {}).get("speech", ""))

    async def pass_or(self, given: ConversationInput, key: str, *, errors: bool = True) -> str:
        """Have Home Assistant answer, or else say this."""
        return said if (said := await self._pass(given, errors=errors)) is not None else reply(given.language, key)

    # Alarms and what rings

    @callback
    def _on_alarm(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        kind = fields.get("event_type")
        if kind in ("ringing", "unanswered", "snoozed"):
            self._rings[tablet.id] = ("snoozed" if kind == "snoozed" else "ringing", fields.get("id"))
        elif kind == "dismissed":
            self._rings.pop(tablet.id, None)

    @callback
    def _on_alarms(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        """One that was deleted while it rang does not say that it has ended."""
        if (ring := self._rings.get(tablet.id)) and all(alarm.get("id") != ring[1] for alarm in tablet.alarms or ()):
            self._rings.pop(tablet.id)

    @callback
    def _is_ringing(self, tablet: Tablet) -> bool:
        return self._rings.get(tablet.id, ("", None))[0] == "ringing"

    @callback
    def _on_offline(self, tablet: Tablet, fields: dict[str, Any]) -> None:
        self._rings.pop(tablet.id, None)

    async def _off(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        # Also if we have not heard it ring: Home Assistant may have been started since.
        await self._send(tablet, "alarm/command", {"command": "dismiss"})
        return reply(given.language, "ok" if tablet.id in self._rings else "no_ringing")

    async def _stop_ringing(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str | None:
        """Stop what rings, as everybody expects of this word. Otherwise it is for the music, or for a timer that runs."""
        done = False
        if tablet := self.own(given, tablet):
            if self._is_ringing(tablet) and "timer" not in given.text.casefold():
                await self._send(tablet, "alarm/command", {"command": "dismiss"})
                done = True
            for timer in tablet.timers or ():
                if timer.get("ringing"):
                    await self._send(tablet, "timer/command", {"command": "stop", "id": timer.get("id")})
                    done = True
            if not done and "timer" in given.text.casefold():
                return await self._timers_off(given, slots, tablet)
        return reply(given.language, "ok") if done else await self.pass_or(given, "no_ringing")

    async def _timers_off(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        """End the timers of this tablet. Home Assistant knows only those spoken to it since it was started.

        It hears of it from the tablet. Which one of several is meant is left to it.
        """
        if own := self.own(given, tablet):
            timers = own.timers or []
            every = bool(set(given.text.casefold().strip(" .,!?").split()) & (_ALL | {"timers"}))
            if timers and (every or len(timers) == 1):
                for timer in timers:
                    await self._send(own, "timer/command", {"command": "cancel", "id": timer.get("id")})
                return reply(given.language, "ok")
        return await self.pass_or(given, "no_timers")

    async def _snooze(
        self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None, minutes: int | None = None
    ) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        await self._send(tablet, "alarm/command", {"command": "snooze"} | ({"minutes": minutes} if minutes else {}))
        return reply(given.language, "ok" if self._is_ringing(tablet) else "no_ringing")

    async def _snooze_for(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        minutes = spoken.number(slots.get("minutes", ""), given.language)
        if minutes is None or not 0 < minutes <= 60:
            return await self.pass_or(given, "no_minutes")
        return await self._snooze(given, slots, tablet, minutes)

    async def _wake(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str | None:
        said = " ".join(re.split(r"\b(?:wecker|alarm|mich|uns|me|us)\b", given.text, maxsplit=1, flags=re.IGNORECASE)[1:])
        said = re.sub(r"^\s*up\b", "", said, flags=re.IGNORECASE).strip(" .,!?") or slots.get("when", "")
        ends = _OFF_WORDS | (_ON_WORDS if re.search(r"\b(wecker|alarm)\b", given.text, re.IGNORECASE) else set())
        if set(said.casefold().split()[-1:]) & ends:
            # Another of our sentences, which has matched as well. "7 ein" would also be taken for one minute past seven.
            return None
        if (at := spoken.when(said, given.language, dt_util.now())) is None:
            # "Set the alarm to away" is none of our business.
            return await self.pass_or(given, "no_time")
        if tablet is None:
            return reply(given.language, "which_tablet")
        return await self._make(given, tablet, at)

    async def _make(self, given: ConversationInput, tablet: Tablet, at: spoken.When) -> str:
        """Set an alarm."""
        time = f"{at.hour:02d}:{at.minute:02d}"
        # One for each time, and for each choice of days: to say it twice does not make two.
        days = "".join(str(spoken.DAYS.index(day)) for day in at.days)
        ident = f"voice_{at.hour:02d}{at.minute:02d}" + (f"_{days}" if days else f"_{at.date:%Y%m%d}" if at.date else "")
        alarm: dict[str, Any] = {"id": ident, "time": time, "enabled": True, "days": list(at.days)}
        alarm["date"] = at.date.isoformat() if at.date else None
        for old in tablet.alarms or ():
            # Those that have rung. "In 20 minutes" would leave another one behind every time.
            if str(old.get("id")).startswith("voice_") and not old.get("enabled") and not old.get("days") and old["id"] != ident:
                await self._send(tablet, "alarm/set", {"id": old["id"], "delete": True})
        await self._send(tablet, "alarm/set", alarm)
        await self._reported(tablet, lambda known: bool(known.get(ident, {}).get("enabled")))
        if not at.days and (at.date is None or at.date == dt_util.now().date()):
            return reply(given.language, "wake_at", time=time)
        return reply(given.language, "wake_on", time=time, day=self._day(given.language, alarm))

    @callback
    def _day(self, language: str, alarm: dict[str, Any]) -> str:
        """Return the days of an alarm, or when a single one rings."""
        names = reply(language, "weekdays").split(",")
        if days := alarm.get("days"):
            return reply(language, "daily") if len(days) == 7 else ", ".join(names[spoken.DAYS.index(day)] for day in days)
        now = dt_util.now()
        if (at := spoken.next_ring(alarm, now)) is None:
            return ""
        ahead = (at.date() - now.date()).days
        return reply(language, ("today", "tomorrow")[ahead]) if ahead < 2 else names[at.weekday()]

    @callback
    def _alarms(self, tablet: Tablet) -> list[tuple[Any, dict[str, Any]]]:
        """Return the alarms that will ring, the next one first."""
        now = dt_util.now()
        found = [(at, alarm) for alarm in tablet.alarms or () if (at := spoken.next_ring(alarm, now))]
        return sorted(found, key=lambda one: one[0])

    @callback
    def _listed(self, language: str, alarms: list[dict[str, Any]]) -> str:
        return "; ".join(f"{alarm['time']}, {self._day(language, alarm)}" for alarm in alarms)

    async def _ask(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        if not (alarms := [alarm for _, alarm in self._alarms(tablet)]):
            return reply(given.language, "no_alarms")
        return reply(given.language, "alarms_are", alarms=self._listed(given.language, alarms[:5]))

    @callback
    def _named(self, tablet: Tablet, which: str) -> list[dict[str, Any]]:
        """Return the alarms somebody has given this name, whether they are on or not."""
        keys = {_key(which), _key(_CALLED.sub("", which.casefold()))} - {""}
        return [alarm for alarm in tablet.alarms or () if _key(str(alarm.get("name") or "")) in keys]

    async def _switch(self, given: ConversationInput, tablet: Tablet, alarms: list[dict[str, Any]], on: bool) -> str:
        """Switch the alarm that was named on or off. It is never deleted: somebody has made it with care."""
        as_on = [alarm | {"enabled": True} for alarm in alarms]
        if len(alarms) > 1:
            return reply(given.language, "which_alarm", alarms=self._listed(given.language, as_on[:5]))
        alarm, ident = as_on[0], str(alarms[0]["id"])
        if not on and self._is_ringing(tablet) and self._rings[tablet.id][1] == ident:
            # It is to be quiet now, and not to stay off on all other days.
            await self._send(tablet, "alarm/command", {"command": "dismiss"})
            return reply(given.language, "ok")
        if on and alarm.get("date") and spoken.next_ring(alarm, dt_util.now()) is None:
            # Its day is over, and the tablet would switch it off again at once. So it rings the next time it is that late.
            alarm["date"] = None
            await self._send(tablet, "alarm/set", {"id": ident, "enabled": True, "date": None})
        else:
            # Like its switch in Home Assistant, which works also where the tablet lets nobody change its settings.
            await self._send(tablet, f"set/alarm_{ident}", "ON" if on else "OFF")
        await self._reported(tablet, lambda known: bool(known.get(ident, {}).get("enabled")) == on)
        return reply(given.language, "alarms_on" if on else "alarms_off", alarms=self._listed(given.language, [alarm]))

    async def _set_on(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        """Switch on an alarm that is there, by its name or its time. At a time without one it is set."""
        which = slots.get("which", "").strip(" .,!?")
        if tablet is None:
            return await self.pass_or(given, "which_tablet", errors=False)
        if named := self._named(tablet, which):
            return await self._switch(given, tablet, named, True)
        now = dt_util.now()
        if (at := spoken.when(which, given.language, now)) is None:
            # It may be the alarm of the house.
            return await self.pass_or(given, "no_named_alarm", errors=False)
        there = []
        if not set(given.text.casefold().split()) & _ANOTHER:
            for alarm in tablet.alarms or ():
                ring = spoken.next_ring(alarm | {"enabled": True}, now)
                if (
                    alarm["time"] == f"{at.hour:02d}:{at.minute:02d}"
                    and (not at.days or set(at.days) == set(alarm.get("days") or ()))
                    and (at.date is None or (ring and ring.date() == at.date))
                ):
                    there.append(alarm)
        if len(there) == 1:
            return await self._switch(given, tablet, there, True)
        return await self._make(given, tablet, at)

    async def _unset(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str | None:
        """Take alarms away. One somebody has made at the tablet is only switched off, it can be had again there."""
        said = given.text.casefold().strip(" .,!?").split()
        which = re.sub(r"^(the|my)\b", "", slots.get("which", "").casefold()).strip(" .,!?")
        every, following = bool(_ALL & set(said)), bool(_NEXT & set(said))
        if not which and not every and said[:2] in (["turn", "off"], ["switch", "off"]):
            return None
        if (tablet := self.own(given, tablet)) is None:
            return await self.pass_or(given, "which_tablet", errors=False) if which else reply(given.language, "which_tablet")
        at = spoken.when(which, given.language, dt_util.now()) if which else None
        if which and not every and not following:
            if named := self._named(tablet, which):
                return await self._switch(given, tablet, named, False)
            if at is None:
                return await self.pass_or(given, "no_named_alarm", errors=False)
        alarms = self._alarms(tablet)
        if not alarms:
            return reply(given.language, "no_alarms")
        listed = self._listed(given.language, [alarm for _, alarm in alarms[:5]])
        only: date | None = None
        if which and (every or following):
            # "All but the one at 7": better none than the wrong ones.
            return reply(given.language, "which_alarm", alarms=listed)
        if at:
            only = at.date
            alarms = [
                (ring, alarm)
                for ring, alarm in alarms
                if alarm["time"] == f"{at.hour:02d}:{at.minute:02d}"
                and (not at.days or set(at.days) == set(alarm.get("days") or ()))
                and (only is None or ring.date() == only)
            ]
            if not alarms:
                return reply(given.language, "no_such_alarm")
        if following:
            alarms = alarms[:1]
        elif len(alarms) > 1 and not every and not which:
            return reply(given.language, "which_alarm", alarms=listed)
        ended, skipped = [], set()
        for ring, alarm in alarms:
            ident = str(alarm["id"])
            if alarm.get("days") and only:
                # "The one tomorrow": the other days stay as they are.
                order: dict[str, Any] = {"skip_next": True}
                skipped.add(ident)
                alarm = alarm | {"days": [], "date": ring.date().isoformat()}
            else:
                order = {"delete": True} if ident.startswith("voice_") else {"enabled": False}
            await self._send(tablet, "alarm/set", {"id": ident} | order)
            ended.append(alarm)

        def is_done(known: dict[str, dict[str, Any]]) -> bool:
            told = {str(alarm["id"]): known.get(str(alarm["id"]), {}) for alarm in ended}
            return all(alarm.get("skip") if ident in skipped else not alarm.get("enabled") for ident, alarm in told.items())

        await self._reported(tablet, is_done)
        return reply(given.language, "alarms_off", alarms=self._listed(given.language, ended[:5]))

    # The display

    async def _screen(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if not (tablets := self._displays(given, tablet, slots.get("where", ""))):
            return await self.pass_or(given, "which_tablet")
        said = set(re.findall(r"\w+", given.text.casefold()))
        if "percent" in slots:
            if (percent := spoken.number(slots["percent"], given.language)) is None or not 0 <= percent <= 100:
                return reply(given.language, "failed")
            for one in tablets:
                await self._send(one, "set/display", {"state": "ON", "brightness": percent})
        elif said & {"aus", "ab", "off", "ausschalten"}:
            return reply(given.language, "ok" if all([await self._dark(one) for one in tablets]) else "display_stays")
        else:
            for one in tablets:
                await self._send(one, "set/display", "ON")
        return reply(given.language, "ok")

    @callback
    def _displays(self, given: ConversationInput, tablet: Tablet | None, where: str) -> list[Tablet]:
        """Return the tablets whose display is meant: at a place, or the one spoken to."""
        if where:
            return self._there(where)
        return [tablet] if tablet and (not given.device_id or self.own(given, tablet)) else []

    async def brighten(self, given: ConversationInput, tablet: Tablet | None, where: str, step: int, to: int | None) -> str:
        """Make displays brighter or darker, or as bright as said."""
        if not (tablets := self._displays(given, tablet, where)):
            return reply(given.language, "which_tablet")
        for one in tablets:
            try:
                now = int(json.loads(one.states["display"])["brightness"])
            except KeyError, TypeError, ValueError:
                now = 50
            await self._send(one, "set/display", {"state": "ON", "brightness": to or max(1, min(100, now + step))})
        return reply(given.language, "ok")

    async def _dark(self, tablet: Tablet) -> bool:
        """Switch a display off. Returns whether the tablet does it."""
        refused = asyncio.Event()

        @callback
        def heard(of: Tablet, fields: dict[str, Any]) -> None:
            if str(fields.get("reason")).startswith("set/display:"):
                refused.set()

        stop = tablet.listen("refused", heard)
        try:
            await self._send(tablet, "set/display", "OFF")
            # Without the service it needs it is most likely to refuse, and only then it is worth waiting.
            if tablet.states.get("accessibility") == "OFF":
                async with asyncio.timeout(_REFUSAL):
                    await refused.wait()
        except TimeoutError:
            pass
        finally:
            stop()
        return not refused.is_set()

    async def _night(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if (own := self.own(given, tablet)) is None:
            return await self.pass_or(given, "which_tablet")
        off = set(given.text.casefold().strip(" .,!?").split()) & _OFF_WORDS
        await self._send(own, "set/night_mode", "OFF" if off else "ON")
        return reply(given.language, "ok")

    async def _home(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if (own := self.own(given, tablet)) is None:
            return await self.pass_or(given, "which_tablet")
        await self._house.showing.show(own, PAGE_TILES)
        return reply(given.language, "ok")

    # Music

    async def _music(
        self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None, kind: str | None = None
    ) -> str:
        """Go on with what has played, or begin with the first favourite. Home Assistant would look for a song called "music"."""
        own, music = self.own(given, tablet), self._house.music
        if own is None or not music.ready(own):
            return await self.pass_or(given, "no_music", errors=False)
        player = self.hass.states.get(music.player_of(own) or "")
        if kind is None and player and player.state == "paused":
            return await self._resume(given, player.entity_id)
        if not (items := [item for item in music.items if kind in (None, item.kind)]):
            return await self.pass_or(given, "no_music", errors=False)
        with acting_for(given.context):
            await music.play([own], items[0].uri)
        return reply(given.language, "plays_now", name=items[0].name)

    async def _resume(self, given: ConversationInput, player: str) -> str:
        fields = {"entity_id": player}
        await self.hass.services.async_call("media_player", "media_play", fields, blocking=True, context=given.context)
        return reply(given.language, "ok")

    async def _radio(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        return await self._music(given, slots, tablet, "radio")

    async def _playing(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if (own := self.own(given, tablet)) is None:
            return await self.pass_or(given, "which_tablet")
        player = self.hass.states.get(str(own.config.get("player_entity") or ""))
        if player is None or player.state != "playing" or not (title := player.attributes.get("media_title")):
            return reply(given.language, "plays_nothing")
        artist = str(player.attributes.get("media_artist") or "")
        # Music Assistant writes "[unknown]".
        if artist and not artist.startswith("["):
            return reply(given.language, "plays_by", name=title, artist=artist)
        return reply(given.language, "plays_now", name=title)

    async def _sleep(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        minutes = spoken.number(slots.get("minutes", ""), given.language)
        if minutes is None or not 0 < minutes <= 240:
            return reply(given.language, "no_minutes")
        if tablet is None:
            return reply(given.language, "which_tablet")
        await self._send(tablet, "set/sleep_timer", str(minutes))
        return reply(given.language, "sleep_in", minutes=minutes)

    async def _sleep_off(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        if tablet is None:
            return reply(given.language, "which_tablet")
        await self._send(tablet, "set/sleep_timer", "0")
        return reply(given.language, "sleep_off")

    async def _tell(self, given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
        """Speak everywhere but where it was said: they have heard it there."""
        here = tablet if tablet and tablet.device and tablet.device.id == given.device_id else None
        text = slots.get("message", "")
        others = [other for other in self._house.tablets.values() if other is not here]
        with acting_for(given.context):
            outcome = await self._house.announce(others, messages.announcement({"message": text}), show=True) if others else {}
        satellites = [
            state.entity_id for state in self.hass.states.async_all("assist_satellite") if state.entity_id != given.satellite_id
        ]
        # Home Assistant would have told them, had the sentence reached it.
        if satellites:
            fields = {"entity_id": satellites, "message": text}
            await self.hass.services.async_call("assist_satellite", "announce", fields, context=given.context)
        return reply(given.language, "told_all" if satellites or "heard" in outcome.values() else "told_nobody")

    @callback
    def _on_pages(self) -> None:
        """Take the names of the pages into the sentences, so that no other "show …" is caught."""
        if self._pages:
            self._pages()
        names: dict[str, str] = {}
        for page in self._house.showing.pages:
            for name in (page.name, page.name.partition(":")[2]):
                if plain := _plain(name):
                    names.setdefault(plain.casefold(), page.path)
        names |= {word.casefold(): PAGE_CLOCK for word in _CLOCK.values()}
        names |= {word.casefold(): PAGE_TILES for word in _TILES.values()}
        longest = sorted(names, key=len, reverse=True)
        sentences = [text.replace("{pages}", "|".join(sorted(names))) for text in _every(_SHOW)]

        async def show(given: ConversationInput, slots: dict[str, str], tablet: Tablet | None) -> str:
            said = _plain(given.text).casefold()
            where = slots.get("where", "")
            if where:
                said = said.removesuffix(_plain(where).casefold())
            path = next((names[name] for name in longest if re.search(rf"\b{re.escape(name)}\b", said)), None)
            tablets = self._there(where) if where else [tablet] if tablet else []
            if path is None:
                return reply(given.language, "no_page")
            if not tablets:
                return reply(given.language, "which_tablet")
            for one in tablets:
                await self._house.showing.show(one, path)
            return reply(given.language, "ok")

        self._pages = self._register_plain(sentences, show)

    @callback
    def _there(self, where: str) -> list[Tablet]:
        """Return the tablets at a place that was said: a room, a tablet or a group by its name."""
        said = re.sub(r"^(der|dem|den|das|the)\s+", "", _plain(where).casefold())
        areas = {area.id for area in ar.async_get(self.hass).async_list_areas() if _plain(area.name).casefold() == said}
        groups = [ident for ident, group in self._house.groups().items() if _plain(group.title).casefold() == said]
        found = [tablet for group in groups for tablet in self._house.members(group)]
        return found or [
            tablet for tablet in self._house.tablets.values() if tablet.area_id in areas or _plain(tablet.name).casefold() == said
        ]
