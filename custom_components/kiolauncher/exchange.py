# SPDX-License-Identifier: GPL-3.0-or-later
"""Connects tablets with each other.

It remembers nothing: every call carries its way in its id, which is "<call>.<who calls>.<whom they called>" at the
tablets that ring and "<call>" at the one that calls. A call therefore survives a restart of Home Assistant. A
tablet is known by a short name made from its topic, so a list that is out of date never leads to somebody else.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any

ALL = "all"

type Commands = list[tuple[str, dict[str, Any]]]


def party_id(topic: str) -> str:
    """Return what a tablet is called in the ids of calls. The blueprint of the launcher uses the same."""
    return "p" + sha256(topic.encode()).hexdigest()[:10]


def group_id(subentry_id: str) -> str:
    """Return what a group is called there."""
    return "g" + sha256(subentry_id.encode()).hexdigest()[:10]


@dataclass
class Exchange:
    """Who there is."""

    # The tablets that take part, with the names others see.
    parties: Mapping[str, str]
    # Who rings when a group is called, by the id of the group.
    groups: Mapping[str, set[str]] = field(default_factory=dict)
    # The cameras of doors that may be brought into a conversation, with the names of the doors.
    doors: Mapping[str, str] = field(default_factory=dict)
    ring_time: int = 45
    # Whether one tablet may call another just now.
    may_call: Callable[[str, str], bool] = lambda caller, called: True

    def _meant(self, target: str, peer: str) -> bool:
        return target == peer or peer in self.groups.get(target, ())

    def _others(self, me: str, target: str) -> list[str]:
        """Return who rings when this tablet calls somebody."""
        if target in self.groups:
            return [party for party in self.parties if party in self.groups[target] and party != me]
        return [target] if target in self.parties and target != me else []

    def _came_from(self, me: str, way: list[str]) -> bool:
        """Return whether a call came to this tablet from one we know."""
        return len(way) == 3 and way[1] in self.parties and way[1] != me and self._meant(way[2], me)

    def signal(self, me: str, said: Mapping[str, Any]) -> Commands:
        """Pass on what two tablets need to hear each other."""
        way = str(said.get("id", "")).split(".")
        told = {"command": "signal", "type": said.get("type"), "sdp": said.get("sdp")}
        if self._came_from(me, way):
            # The target is what this tablet says; the one that called compares it with whom it has called.
            return [(way[1], told | {"id": way[0], "from": me, "target": way[2]})]
        target, to = str(said.get("target", "")), said.get("to")
        others = self._others(me, target)
        if len(way) != 1 or to not in others:
            return []
        ring = f"{way[0]}.{me}.{target}"
        taken = {"command": "end", "id": ring, "reason": "taken"}
        return [(str(to), told | {"id": ring}), *((other, taken) for other in others if other != to)]

    def event(self, me: str, said: Mapping[str, Any]) -> Commands:
        """Return whom to tell what after something has happened at a tablet."""
        kind, way = said.get("event_type"), str(said.get("id", "")).split(".")
        if kind in ("held", "resumed"):
            hold = {"command": "hold", "on": kind == "held", "from": me, "at": said.get("at")}
            sides = self._sides(me, [(said.get("id"), said.get("peer"), said.get("target"))])
            return [(peer, hold | {"id": ident}) for peer, ident in sides]
        if kind == "join":
            return self._join(me, way, said)
        if self._came_from(me, way):
            return self._at_called(me, way, str(kind), said.get("reason"))
        if len(way) == 1 and way[0]:
            return self._at_caller(me, way[0], str(kind), str(said.get("target", "")))
        return []

    def _at_caller(self, me: str, call: str, kind: str, target: str) -> Commands:
        others, ring = self._others(me, target), f"{call}.{me}.{target}"
        if kind == "ended":
            return [(other, {"command": "end", "id": ring}) for other in others]
        if kind != "call":
            return []
        free = [other for other in others if self.may_call(me, other)]
        if not free:
            return [(me, {"command": "end", "id": call, "reason": "failed"})]
        rings = {"command": "ring", "id": ring, "name": self.parties[me], "panel": True, "from": me, "timeout": self.ring_time}
        return [*((other, rings) for other in free), (me, {"command": "reached", "id": call, "timeout": self.ring_time})]

    def _at_called(self, me: str, way: list[str], kind: str, reason: Any) -> Commands:
        end: dict[str, Any] = {"command": "end", "id": way[0], "from": me}
        if kind == "ended":
            # Only the one the caller speaks with can end it; the tablet that called knows which that is.
            return [(way[1], end | ({"reason": "failed"} if reason == "failed" else {}))]
        # In a group somebody else may still answer.
        if way[2] == me and kind in ("declined", "busy", "timeout"):
            return [(way[1], end | {"reason": "unanswered" if kind == "timeout" else kind})]
        return []

    def _sides(self, me: str, talks: list[tuple[Any, Any, Any]]) -> list[tuple[str, str]]:
        """Return with whom this tablet speaks in the calls it names, and what those calls are called over there."""
        found = []
        for ident, peer, target in talks:
            way = str(ident or "").split(".")
            if self._came_from(me, way):
                found.append((way[1], way[0]))
            elif len(way) == 1 and way[0] and peer in self.parties and peer != me and self._meant(str(target), str(peer)):
                found.append((str(peer), f"{ident}.{me}.{target}"))
        return found

    def _join(self, me: str, way: list[str], said: Mapping[str, Any]) -> Commands:
        """Give two that this tablet speaks with a connection of their own."""
        sides = self._sides(me, [tuple(said.get(f"{leg}{part}") for part in ("", "_peer", "_target")) for leg in "ab"])  # type: ignore[misc]
        join = {"command": "join", "from": me}
        if len(way) != 1 or not way[0] or not sides:
            return []
        if len(sides) == 2:
            (one, one_id), (other, other_id) = sides
            if one == other:
                return []
            leg = f"{way[0]}.{one}.{other}"
            return [
                (one, join | {"id": one_id, "leg": way[0], "name": self.parties[other], "peer": other, "outgoing": True}),
                (other, join | {"id": other_id, "leg": leg, "name": self.parties[one], "peer": one, "outgoing": False}),
            ]
        if (camera := said.get("camera")) not in self.doors:
            return []
        peer, ident = sides[0]
        leg = f"{way[0]}.{me}.door"
        return [(peer, join | {"id": ident, "leg": leg, "name": self.doors[str(camera)], "camera": camera, "outgoing": False})]
