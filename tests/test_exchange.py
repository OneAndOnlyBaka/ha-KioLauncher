# SPDX-License-Identifier: GPL-3.0-or-later
"""Who is told what when tablets call each other."""

from custom_components.kiolauncher.exchange import Exchange, party_id

A, B, C = (party_id(f"kiolauncher/{name}") for name in ("a", "b", "c"))
SDP = {"type": "offer", "sdp": "v=0"}


def exchange(**more):
    return Exchange({A: "Kitchen", B: "Hall", C: "Office"}, {"all": {A, B, C}, "gup": {B, C}}, {"camera.door": "Door"}, **more)


def test_one_calls_another():
    ring = {"command": "ring", "id": f"c1.{A}.{B}", "name": "Kitchen", "panel": True, "from": A, "timeout": 45}
    assert exchange().event(A, {"event_type": "call", "id": "c1", "target": B}) == [
        (B, ring), (A, {"command": "reached", "id": "c1", "timeout": 45}),
    ]
    assert exchange().signal(B, {"id": f"c1.{A}.{B}", **SDP}) == [
        (A, {"command": "signal", **SDP, "id": "c1", "from": B, "target": B}),
    ]
    assert exchange().event(B, {"event_type": "declined", "id": f"c1.{A}.{B}"}) == [
        (A, {"command": "end", "id": "c1", "from": B, "reason": "declined"}),
    ]


def test_a_group_rings_until_somebody_answers():
    sent = exchange().event(A, {"event_type": "call", "id": "c1", "target": "gup"})
    assert [(who, command["command"]) for who, command in sent] == [(B, "ring"), (C, "ring"), (A, "reached")]
    assert exchange().event(B, {"event_type": "declined", "id": f"c1.{A}.gup"}) == []
    sent = exchange().signal(A, {"id": "c1", "target": "gup", "to": C, "type": "answer", "sdp": "v=0"})
    assert [(who, command["command"]) for who, command in sent] == [(C, "signal"), (B, "end")]
    assert sent[1][1]["reason"] == "taken"


def test_who_may_not_be_called_does_not_ring():
    def may_call(caller, called):
        return called == C

    sent = exchange(may_call=may_call).event(A, {"event_type": "call", "id": "c1", "target": "all"})
    assert [who for who, command in sent if command["command"] == "ring"] == [C]
    assert exchange(may_call=may_call).event(A, {"event_type": "call", "id": "c1", "target": B}) == [
        (A, {"command": "end", "id": "c1", "reason": "failed"}),
    ]


def test_nobody_speaks_for_another():
    # Calls that were never for this tablet, or come from somewhere unknown.
    for ident in (f"c1.{A}.{C}", f"c1.{B}.{B}", "c1.pffffffffff." + B, f"c1.{A}.nobody", "a.b", "", f"c1.{A}.door"):
        for kind in ("ended", "declined", "held"):
            assert exchange().event(B, {"event_type": kind, "id": ident}) == [], ident
        assert exchange().signal(B, {"id": ident, **SDP}) == []


def test_two_talks_become_one():
    said = {"event_type": "join", "id": "j1", "a": "c1", "a_peer": B, "a_target": B, "b": f"c2.{C}.{A}", "b_peer": C}
    one, other = exchange().event(A, said)
    join = {"command": "join", "from": A, "id": f"c1.{A}.{B}", "leg": "j1", "name": "Office", "peer": C, "outgoing": True}
    assert one == (B, join)
    assert other[0] == C
    assert (other[1]["id"], other[1]["leg"], other[1]["outgoing"]) == ("c2", f"j1.{B}.{C}", False)
    door = {"event_type": "join", "id": "j1", "a": "c1", "a_peer": B, "a_target": B, "camera": "camera.door"}
    assert exchange().event(A, door)[0][1]["name"] == "Door"
    assert exchange().event(A, door | {"camera": "camera.bedroom"}) == []
