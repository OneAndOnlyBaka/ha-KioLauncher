# SPDX-License-Identifier: GPL-3.0-or-later
"""What the launcher does with alarms and timers, as far as tablets that share them depend on it."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from custom_components.kiolauncher.tablet import now_ms

ALARM = {
    "name": "", "enabled": True, "days": [], "date": None, "skip": None, "pause": None, "tone": "", "snooze_minutes": 9,
    "music": None, "music_volume": 40, "shuffle": False, "insist": False,
}  # fmt: skip
OWN = ("tone", "music_volume")


class Launcher:
    """Carries out what its tablet is told, once it is asked to. Away it hears nothing and is not heard."""

    def __init__(self, fake) -> None:
        self.fake = fake
        self.alarms: dict[str, dict] = {}
        self.changed: dict[str, int] = {}
        self.deleted: dict[str, int] = {}
        self.ringing: str | None = None
        self.snoozed: set[str] = set()
        self.minutes = 9
        self.timers: dict[str, dict] = {}
        self.away = False
        self.read = len(fake.broker.sent)
        self.log: list[str] = []

    def work(self) -> bool:
        """Do what has come. Returns whether there was anything."""
        sent, self.read = self.fake.broker.sent[self.read :], len(self.fake.broker.sent)
        busy = False
        for topic, payload, _ in sent:
            what = topic.removeprefix(f"{self.fake.topic}/")
            if self.away or what == topic:
                continue
            order = json.loads(payload)["p"]
            if what in ("alarm/set", "alarm/command", "timer/set", "timer/command"):
                busy = True
                self.log.append(f"{what} {order}")
                getattr(self, what.replace("/", "_"))(json.loads(order))
        return busy

    def go(self) -> None:
        self.away = True
        self.fake.say("availability", "offline")

    def come(self) -> None:
        self.away = False
        self.read = len(self.fake.broker.sent)
        self.fake.say("availability", "online")
        self.tell_alarms()
        self.tell_timers()

    # Alarms

    def tell_alarms(self) -> None:
        if not self.away:
            fields = {"alarms": list(self.alarms.values()), "changed": self.changed, "deleted": self.deleted}
            self.fake.report("signed/alarms", fields)

    def change(self, ident: str, at: int | None = None, **fields) -> None:
        """Somebody at the tablet, or a message, changes an alarm."""
        old = self.alarms.get(ident)
        new = {"id": ident, "time": "06:30"} | ALARM | (old or {}) | fields
        self.alarms[ident] = new
        if old is None or any(old[name] != new[name] for name in new if name not in OWN):
            self.changed[ident] = now_ms()
        if at is not None:
            self.changed[ident] = at
        self.deleted.pop(ident, None)
        self.snoozed.discard(ident)
        self.tell_alarms()

    def delete(self, ident: str) -> None:
        if self.alarms.pop(ident, None):
            self.deleted[ident] = now_ms()
            self.changed.pop(ident, None)
        self.tell_alarms()

    def alarm_set(self, order: dict) -> None:
        if order.pop("delete", False):
            self.delete(order["id"])
        elif order["changed"] >= self.changed.get(order["id"], 0):
            self.change(order.pop("id"), order.pop("changed"), **order)

    def event(self, kind: str, ident: str, answered: bool = True) -> None:
        more = {"answered": answered} if kind in ("snoozed", "dismissed") else {}
        if kind == "snoozed":
            more["minutes"] = self.minutes
        if not self.away:
            self.fake.report("alarm/event", {"event_type": kind, "id": ident, "name": "", **more})

    def ring(self, ident: str) -> None:
        self.ringing = ident
        self.snoozed.discard(ident)
        self.event("ringing", ident)

    def alarm_command(self, order: dict) -> None:
        self.minutes = order.get("minutes", 9)
        self.end(order["command"], order.get("id"))

    def end(self, command: str, ident: str | None = None, answered: bool = True) -> None:
        if self.ringing and ident in (None, self.ringing):
            ident, self.ringing = self.ringing, None
            if command == "snooze":
                self.snoozed.add(ident)
            self.event("snoozed" if command == "snooze" else "dismissed", ident, answered)
        elif command == "dismiss" and ident in self.snoozed:
            self.snoozed.discard(ident)
            self.event("dismissed", ident, answered)

    # Timers

    def tell_timers(self) -> None:
        if self.away:
            return
        made = []
        for ident, timer in self.timers.items():
            left = self.left(timer)
            entry = {"id": ident, "name": timer["name"], "remaining": f"{left // 60}:{left % 60:02d}"}
            entry |= {"paused": timer["held"] is not None, "ringing": timer["ringing"]}
            if timer["held"] is None:
                entry["ends_at"] = datetime.fromtimestamp(timer["ends"] / 1000, UTC).isoformat()
            made.append(entry)
        self.fake.report("signed/timers", {"timers": made})

    @staticmethod
    def left(timer: dict) -> int:
        return timer["held"] if timer["held"] is not None else max(0, -((now_ms() - timer["ends"]) // 1000))

    def timer_event(self, kind: str, ident: str, timer: dict) -> None:
        if not self.away:
            fields = {"event_type": kind, "id": ident, "name": timer["name"], "left": self.left(timer) * 1000}
            self.fake.report("timer/event", fields)
        self.tell_timers()

    def timer_set(self, order: dict) -> None:
        timer = {"name": order.get("name", ""), "ends": now_ms() + order["duration"] * 1000, "held": None, "ringing": False}
        self.timers[order["id"]] = timer
        self.timer_event("started", order["id"], timer)

    def timer_command(self, order: dict) -> None:
        command, ident = order["command"], order["id"]
        if (timer := self.timers.get(ident)) is None:
            return
        if command == "cancel":
            del self.timers[ident]
            self.timer_event("stopped" if timer["ringing"] else "cancelled", ident, timer)
        elif command == "pause" and timer["held"] is None and not timer["ringing"]:
            timer["held"] = self.left(timer)
            self.timer_event("paused", ident, timer)
        elif command == "resume" and timer["held"] is not None:
            timer["ends"], timer["held"] = now_ms() + timer["held"] * 1000, None
            self.timer_event("resumed", ident, timer)
        elif command == "add":
            timer["ends"] += order["duration"] * 1000
            if timer["held"] is not None:
                timer["held"] += order["duration"]
            self.timer_event("extended", ident, timer)
