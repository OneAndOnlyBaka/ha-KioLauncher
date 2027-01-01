# SPDX-License-Identifier: GPL-3.0-or-later
"""The actions for automations, scripts and the developer tools."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import probatio as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError, TemplateError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.target import TargetSelection, async_extract_referenced_entity_ids

from . import messages, speech, templates
from .acting import acting_for
from .const import DOMAIN
from .house import House, the_house
from .messages import Unfit
from .tablet import Tablet

_TARGET = dict(cv.TARGET_FIELDS)
_PERCENT = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))
_GAUGE = {
    vol.Optional("progress"): vol.Any("spinner", vol.Coerce(float)),
    vol.Optional("countdown"): cv.positive_time_period,
}
# How long an automation waits for an answer if nothing else is said.
_PATIENCE = timedelta(minutes=5)


def tablets_of(hass: HomeAssistant, target: dict[str, Any]) -> list[Tablet]:
    """Return the tablets that are meant: by themselves, their entities, room, floor, label, or a group."""
    house = the_house(hass)
    chosen = async_extract_referenced_entity_ids(hass, TargetSelection(target))
    entities, devices = er.async_get(hass), dr.async_get(hass)
    found = set(chosen.referenced_devices) | {
        entry.device_id for entity_id in chosen.referenced | chosen.indirectly_referenced
        if (entry := entities.async_get(entity_id)) and entry.device_id
    }
    ours: dict[str, Tablet] = {}
    for tablet in house.tablets.values():
        if (device := tablet.device) and device.id in found:
            ours[tablet.entry.entry_id] = tablet
    for device_id in found:
        if (device := devices.async_get(device_id)) is None:
            continue
        for domain, name in device.identifiers:
            if domain == DOMAIN:
                ours |= {tablet.entry.entry_id: tablet for tablet in house.members(name)}
    return list(ours.values())


def _need_tablets(call: ServiceCall) -> list[Tablet]:
    if not (tablets := tablets_of(call.hass, call.data)):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_tablet")
    return tablets


def _fits[T](build: Callable[[], T]) -> T:
    try:
        return build()
    except Unfit as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=err.key, translation_placeholders=err.details
        ) from err


_MESSAGE = _TARGET | _GAUGE | {
    vol.Optional("title"): cv.string,
    vol.Optional("message"): cv.string,
    vol.Optional("message_id"): cv.string,
    vol.Optional("buttons"): cv.ensure_list,
    vol.Optional("cameras"): cv.ensure_list,
    vol.Optional("images"): vol.All(cv.ensure_list, [cv.string]),
    vol.Optional("timeout"): cv.positive_time_period,
    vol.Optional("wake", default=True): cv.boolean,
    vol.Optional("during_call", default="wait"): vol.In(["wait", "show", "only"]),
    vol.Optional("urgent", default=False): cv.boolean,
    vol.Optional("only_where_somebody_is", default=False): cv.boolean,
    vol.Optional("phones_after"): cv.positive_time_period,
    vol.Optional("wait_for_answer", default=False): cv.boolean,
}


async def deliver(house: House, tablets: list[Tablet], fields: dict[str, Any]) -> dict[str, Any]:
    """Send a message card and, if asked for, wait for the answer."""
    payload = _fits(lambda: messages.message(fields))
    wait = fields.get("wait_for_answer", False)
    if wait and "timeout" not in payload:
        payload["timeout"] = int(_PATIENCE.total_seconds())
    sending = await house.courier.send(
        tablets,
        payload,
        ident=fields.get("message_id"),
        urgent=fields.get("urgent", False),
        somebody=fields.get("only_where_somebody_is", False),
        fallback=fields.get("phones_after"),
        wait=wait,
    )
    if sending.answer is None:
        return {"message_id": sending.id}
    answer = await sending.answer
    return {"message_id": sending.id, "button": answer.get("action"), "tablet": answer.get("tablet")}


async def _send_message(call: ServiceCall) -> ServiceResponse:
    return await deliver(the_house(call.hass), _need_tablets(call), dict(call.data))


async def _send_template(call: ServiceCall) -> ServiceResponse:
    house = the_house(call.hass)
    if (part := house.template(call.data["template"])) is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_template", translation_placeholders={"name": call.data["template"]}
        )
    data = part.data
    aimed = any(call.data.get(str(key)) for key in _TARGET)
    tablets = _need_tablets(call) if aimed else templates.chosen(house, data.get("tablets", ()))
    instead = {name: call.data[name] for name in ("title", "message", "timeout") if name in call.data} | messages.gauge(call.data)
    try:
        made = templates.fields(call.hass, data, call.data.get("variables"), instead)
    except TemplateError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="template_wrong",
            translation_placeholders={"name": part.title, "error": str(err)},
        ) from err
    ident = call.data.get("message_id") or templates.ident_of(part.subentry_id)
    if data["kind"] == templates.CLOCK:
        await templates.show(house, data, _fits(lambda: templates.payload(data, made, ident)), ident, tablets)
        return {"message_id": ident}
    rest = {name: data.get(name, False) for name in ("urgent", "only_where_somebody_is")}
    rest |= {"message_id": ident, "phones_after": templates.span(data.get("phones_after"))}
    return await deliver(house, tablets, made | rest | {"wait_for_answer": call.data["wait_for_answer"]})


async def _update_message(call: ServiceCall) -> None:
    def build() -> dict[str, Any]:
        media = messages.pictures(call.data.get("cameras"))
        return messages.gauge(call.data) | ({"media": media} if media else {})

    if not (changes := _fits(build)):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="nothing_to_change")
    await the_house(call.hass).courier.update(_need_tablets(call), call.data["message_id"], changes)


async def _remove_message(call: ServiceCall) -> None:
    await the_house(call.hass).courier.take_back(_need_tablets(call), call.data["message_id"])


async def _show_on_clock(call: ServiceCall) -> None:
    payload = _fits(lambda: messages.item(call.data, call.data["message_id"]))
    for tablet in _need_tablets(call):
        await tablet.send("clock/item", payload)


async def _remove_from_clock(call: ServiceCall) -> None:
    for tablet in _need_tablets(call):
        await tablet.send("clock/item", {"id": call.data["message_id"]})


async def _announce(call: ServiceCall) -> ServiceResponse:
    house = the_house(call.hass)
    outcome = await house.announce(
        _need_tablets(call),
        _fits(lambda: speech.settle(call.hass, messages.announcement(call.data))),
        urgent=call.data["urgent"],
        show=call.data["show_text"],
        title=call.data["title"],
        speakers=call.data.get("speakers", ()),
        until_confirmed=call.data["until_confirmed"],
        ident=call.data.get("message_id"),
    )
    return {"heard": [name for name, came in outcome.items() if came == "heard"],
            "not_heard": {name: came for name, came in outcome.items() if came != "heard"}}


async def _show_page(call: ServiceCall) -> None:
    tablets, showing = _need_tablets(call), the_house(call.hass).showing
    await showing.refresh()
    try:
        showing.path_of(call.data["page"])
    except KeyError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_page", translation_placeholders={"page": call.data["page"]}
        ) from err
    for tablet in tablets:
        await showing.show(tablet, call.data["page"], call.data.get("duration"))


async def _start_timer(call: ServiceCall) -> None:
    span = _fits(lambda: messages.seconds(call.data["duration"]))
    name = call.data.get("name", "")
    ident = call.data.get("timer_id") or messages.slug(name, 24)
    for tablet in _need_tablets(call):
        await tablet.send("timer/set", {"duration": span} | ({"name": name} if name else {}) | ({"id": ident} if ident else {}))


async def _control_timer(call: ServiceCall) -> None:
    payload: dict[str, Any] = {"command": call.data["command"]}
    if call.data["command"] != "cancel_all":
        payload["id"] = call.data.get("timer_id") or messages.slug(call.data.get("name", ""), 24)
        if not payload["id"]:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="which_timer")
    if "duration" in call.data:
        payload["duration"] = _fits(lambda: messages.seconds(call.data["duration"]))
    for tablet in _need_tablets(call):
        await tablet.send("timer/command", payload)


async def _set_alarm(call: ServiceCall) -> None:
    fields = {("id" if name == "alarm_id" else name): value for name, value in call.data.items()}
    payload = _fits(lambda: messages.alarm(fields))
    if "music" in call.data:
        payload["music"] = await the_house(call.hass).music.for_alarm(call.data["music"])
    for tablet in _need_tablets(call):
        await tablet.send("alarm/set", payload)


async def _delete_alarm(call: ServiceCall) -> None:
    for tablet in _need_tablets(call):
        await tablet.send("alarm/set", {"id": call.data["alarm_id"], "delete": True})


async def _control_alarm(call: ServiceCall) -> None:
    for tablet in _need_tablets(call):
        await tablet.send("alarm/command", {"command": call.data["command"]})


async def _set_vacation(call: ServiceCall) -> None:
    first, last = call.data.get("first_day"), call.data.get("last_day")
    if last is None and first is not None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_last_day")
    if last is None:
        payload: dict[str, Any] = {"end": True}
    else:
        payload = {"until": last.isoformat()} | ({"from": first.isoformat()} if first else {})
        if first and last < first:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_last_day")
    for tablet in _need_tablets(call):
        await tablet.send("alarm/vacation", payload)


async def _play_music(call: ServiceCall) -> None:
    await the_house(call.hass).music.play(
        _need_tablets(call), call.data["music"],
        volume=call.data.get("volume"), shuffle=call.data.get("shuffle"), together=call.data["together"],
    )


async def _stop_music(call: ServiceCall) -> None:
    await the_house(call.hass).music.stop(_need_tablets(call))


async def _fetch_music(call: ServiceCall) -> None:
    house, source = the_house(call.hass), call.data.get("source")
    if source and not source.startswith("media_player."):
        # An entity of a tablet, and not its player.
        players = [house.music.player_of(tablet) for tablet in tablets_of(call.hass, {"entity_id": [source]})]
        if not players or players[0] is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_player")
        source = players[0]
    await house.music.fetch(_need_tablets(call), source)


type Handler = Callable[[ServiceCall], Awaitable[Any]]


async def _ring(call: ServiceCall) -> ServiceResponse:
    house = the_house(call.hass)
    wanted = call.data["door"]
    device = dr.async_get(call.hass).async_get(wanted)
    names = {name for domain, name in device.identifiers if domain == DOMAIN} if device else set()
    doors = house.intercom.doors()
    door = next((door for ident, door in doors.items() if ident in names or door.title.casefold() == wanted.casefold()), None)
    if door is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_door", translation_placeholders={"name": wanted}
        )
    aimed = any(call.data.get(str(key)) for key in _TARGET)
    where = await house.intercom.ring(door, _need_tablets(call) if aimed else None)
    return {"tablets": [tablet.name for tablet in where]}


_ACTIONS: dict[str, tuple[Handler, dict[Any, Any], SupportsResponse]] = {
    "send_message": (_send_message, _MESSAGE, SupportsResponse.OPTIONAL),
    "send_template": (
        _send_template,
        _TARGET | _GAUGE | {
            vol.Required("template"): cv.string,
            vol.Optional("title"): cv.string,
            vol.Optional("message"): cv.string,
            vol.Optional("message_id"): cv.string,
            vol.Optional("timeout"): cv.positive_time_period,
            vol.Optional("variables"): dict,
            vol.Optional("wait_for_answer", default=False): cv.boolean,
        },
        SupportsResponse.OPTIONAL,
    ),
    "update_message": (
        _update_message,
        _TARGET | _GAUGE | {vol.Required("message_id"): cv.string, vol.Optional("cameras"): cv.ensure_list},
        SupportsResponse.NONE,
    ),
    "remove_message": (_remove_message, _TARGET | {vol.Required("message_id"): cv.string}, SupportsResponse.NONE),
    "show_on_clock": (
        _show_on_clock,
        _TARGET | _GAUGE | {
            vol.Required("message_id"): cv.string,
            vol.Required("message"): cv.string,
            vol.Optional("tone", default="neutral"): vol.In(messages.TONES),
            vol.Optional("icon"): cv.icon,
            vol.Optional("category"): cv.string,
            vol.Optional("timeout"): cv.positive_time_period,
        },
        SupportsResponse.NONE,
    ),
    "remove_from_clock": (_remove_from_clock, _TARGET | {vol.Required("message_id"): cv.string}, SupportsResponse.NONE),
    "announce": (
        _announce,
        _TARGET | {
            vol.Optional("message"): cv.string,
            vol.Optional("sound"): cv.string,
            vol.Optional("volume"): _PERCENT,
            vol.Optional("language"): cv.string,
            vol.Optional("engine"): cv.string,
            vol.Optional("wake", default=True): cv.boolean,
            vol.Optional("urgent", default=False): cv.boolean,
            vol.Optional("show_text", default=False): cv.boolean,
            vol.Optional("title", default=""): cv.string,
            vol.Optional("until_confirmed", default=False): cv.boolean,
            vol.Optional("message_id"): cv.string,
            vol.Optional("speakers"): cv.entity_ids,
        },
        SupportsResponse.OPTIONAL,
    ),
    "show_page": (
        _show_page,
        _TARGET | {vol.Required("page"): cv.string, vol.Optional("duration"): cv.positive_time_period},
        SupportsResponse.NONE,
    ),
    "ring": (_ring, _TARGET | {vol.Required("door"): cv.string}, SupportsResponse.OPTIONAL),
    "play_music": (
        _play_music,
        _TARGET | {
            vol.Required("music"): cv.string,
            vol.Optional("volume"): _PERCENT,
            vol.Optional("shuffle"): cv.boolean,
            vol.Optional("together", default=True): cv.boolean,
        },
        SupportsResponse.NONE,
    ),
    "stop_music": (_stop_music, _TARGET, SupportsResponse.NONE),
    "fetch_music": (_fetch_music, _TARGET | {vol.Optional("source"): cv.entity_id}, SupportsResponse.NONE),
    "start_timer": (
        _start_timer,
        _TARGET | {
            vol.Required("duration"): cv.positive_time_period,
            vol.Optional("name"): cv.string,
            vol.Optional("timer_id"): cv.string,
        },
        SupportsResponse.NONE,
    ),
    "control_timer": (
        _control_timer,
        _TARGET | {
            vol.Required("command"): vol.In(["pause", "resume", "cancel", "stop", "add", "cancel_all"]),
            vol.Optional("name"): cv.string,
            vol.Optional("timer_id"): cv.string,
            vol.Optional("duration"): cv.positive_time_period,
        },
        SupportsResponse.NONE,
    ),
    "set_alarm": (
        _set_alarm,
        _TARGET | {
            vol.Optional("alarm_id"): cv.string,
            vol.Optional("name"): cv.string,
            vol.Optional("time"): cv.time,
            vol.Optional("enabled"): cv.boolean,
            vol.Optional("days"): vol.All(cv.ensure_list, [vol.In(messages.WEEKDAYS)]),
            vol.Optional("date"): cv.date,
            vol.Optional("snooze_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
            vol.Optional("insist"): cv.boolean,
            vol.Optional("music"): cv.string,
            vol.Optional("skip_next"): cv.boolean,
        },
        SupportsResponse.NONE,
    ),
    "set_vacation": (
        _set_vacation,
        _TARGET | {vol.Optional("first_day"): cv.date, vol.Optional("last_day"): cv.date},
        SupportsResponse.NONE,
    ),
    "delete_alarm": (_delete_alarm, _TARGET | {vol.Required("alarm_id"): cv.string}, SupportsResponse.NONE),
    "control_alarm": (
        _control_alarm, _TARGET | {vol.Required("command"): vol.In(["snooze", "dismiss"])}, SupportsResponse.NONE
    ),
}


def _for_caller(act: Handler) -> Handler:
    async def handle(call: ServiceCall) -> Any:
        with acting_for(call.context):
            return await act(call)

    return handle


@callback
def register(hass: HomeAssistant) -> None:
    """Offer the actions, whether a tablet is there yet or not."""
    for name, (act, fields, answers) in _ACTIONS.items():
        hass.services.async_register(DOMAIN, name, _for_caller(act), vol.Schema(fields), supports_response=answers)
