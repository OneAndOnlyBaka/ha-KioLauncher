# SPDX-License-Identifier: GPL-3.0-or-later
"""Alarms that are the same on several tablets."""

import asyncio
import random
from datetime import date, timedelta

import pytest

from custom_components.kiolauncher import alarms
from custom_components.kiolauncher.alarms import Report, decide, shared
from tests.conftest import add_part
from tests.launcher import ALARM, Launcher

TODAY = date(2027, 6, 1)
WORK = {"id": "work", "time": "06:30"} | ALARM | {"name": "Work", "days": ["mon", "tue"]}


def value(**changes):
    return shared(WORK | changes, TODAY, "12:00")


def settle(record, **reports):
    return decide(record, reports, TODAY, "12:00", 1000)


def test_the_last_change_counts():
    record, orders = settle(None, a=Report(WORK, 5), b=Report(None))
    assert (record["value"], orders) == (value(), {"b": True})
    # Both have changed it while they did not hear of each other.
    record, orders = settle(record, a=Report(WORK | {"time": "07:00"}, 20), b=Report(WORK | {"time": "08:00"}, 30))
    assert (record["value"]["time"], orders) == ("08:00", {"a": True})
    # An older one that comes late changes nothing.
    record, orders = settle(record, a=Report(WORK | {"time": "09:00"}, 25), b=Report(WORK | {"time": "08:00"}, 30))
    assert (record["value"]["time"], orders) == ("08:00", {"a": True})
    # A clock that is ahead does not win for ever.
    record, _ = settle(record, a=Report(WORK | {"time": "10:00"}, 10**15))
    assert record["at"] == 1000


def test_lost_is_not_deleted():
    record, _ = settle(None, a=Report(WORK, 5))
    assert settle(record, a=Report(None), b=Report(WORK, 5))[1] == {"a": True}
    record, orders = settle(record, a=Report(None, deleted=True), b=Report(WORK | {"time": "07:00"}, 900))
    assert (record["deleted"], orders) == (True, {"b": False})
    # It does not come back with a tablet that was away.
    assert settle(record, c=Report(WORK | {"time": "08:00"}, 999))[1] == {"c": False}


def test_what_has_passed_is_no_difference():
    assert value(skip="2027-05-31") == value(skip="2027-06-01") == value()
    assert value(skip="2027-06-02") != value()
    assert value(pause={"until": "2027-05-31"}) == value()
    assert value(pause={"until": "2027-06-01"}) != value()
    once = {"days": [], "date": "2027-06-01"}
    assert value(**once)["enabled"] is False
    assert value(**once, time="12:01")["enabled"] is True
    assert value(tone="x", music_volume=90) == value()


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(alarms, "_SETTLE", timedelta(0))
    monkeypatch.setattr(alarms, "_AGAIN", 0.0)


async def work(hass, *launchers):
    """Until nobody has anything to do any more."""
    for _ in range(30):
        for _ in range(3):
            await asyncio.sleep(0.002)
            await hass.async_block_till_done()
        if not any([launcher.work() for launcher in launchers]):
            return
    raise AssertionError("They never come to an end")


@pytest.fixture
async def pair(hass, quick, house):
    """Two tablets that share the alarm "work" of the first."""
    made, one, other, first, second = house
    a, b = Launcher(one), Launcher(other)
    b.tell_alarms()
    a.change("work", name="Work", days=["mon"], tone="content://media/7", music_volume=70)
    await hass.async_block_till_done()
    both = {"tablets": [first.entry.entry_id, second.entry.entry_id]}
    key = f"{first.entry.entry_id}/work"
    result = await add_part(hass, made, "alarm", {"alarm": key, "together": True, **both})
    assert result["type"] == "create_entry", result
    await work(hass, a, b)
    part = next(iter(made.alarms.parts().values()))
    return made, a, b, made.alarms.id_on(part, second.entry.entry_id)


async def test_one_alarm_on_two_tablets(hass, pair):
    made, a, b, name = pair
    copy = b.alarms[name]
    assert copy["name"] == "Work" and copy["days"] == ["mon"] and copy["music_volume"] == 70 and copy["tone"] == ""
    assert b.changed[name] == a.changed["work"]
    b.change(name, time="07:15", music_volume=20)
    await work(hass, a, b)
    assert a.alarms["work"]["time"] == "07:15"
    assert a.alarms["work"]["music_volume"] == 70
    # Other alarms are nobody else's business.
    b.change("own", time="05:00")
    await work(hass, a, b)
    assert list(a.alarms) == ["work"]
    a.go()
    b.delete(name)
    await work(hass, a, b)
    a.change("work", time="09:00")
    a.come()
    await work(hass, a, b)
    assert not a.alarms and list(b.alarms) == ["own"]
    # Gone everywhere, and so there is nothing left to share.
    assert made.alarms.parts() == {}


async def test_a_tablet_set_up_anew_gets_it_back(hass, pair):
    _, a, b, name = pair
    a.alarms, a.changed = {}, {}
    a.tell_alarms()
    await work(hass, a, b)
    assert a.alarms["work"]["name"] == "Work" and name in b.alarms


async def test_getting_up_counts_for_all(hass, pair):
    _, a, b, name = pair
    a.ring("work")
    b.ring(name)
    b.end("snooze")
    await work(hass, a, b)
    assert a.ringing is None and a.snoozed == {"work"} and b.snoozed == {name}
    # A minute later they ring again, and that is not ended by what was before.
    a.ring("work")
    b.ring(name)
    await work(hass, a, b)
    assert (a.ringing, b.ringing) == ("work", name)
    a.minutes = 20
    a.end("snooze")
    await work(hass, a, b)
    assert b.ringing is None and b.minutes == 20
    a.end("dismiss", "work")
    await work(hass, a, b)
    assert not a.snoozed and not b.snoozed


async def test_nobody_answered_is_nothing_to_hand_on(hass, pair):
    _, a, b, name = pair
    a.ring("work")
    b.ring(name)
    a.end("snooze", answered=False)
    await work(hass, a, b)
    assert b.ringing == name


async def test_one_whose_clock_is_late_is_told_when_it_rings(hass, pair):
    _, a, b, name = pair
    a.ring("work")
    a.end("dismiss")
    await work(hass, a, b)
    b.ring(name)
    await work(hass, a, b)
    assert b.ringing is None
    # And one that was away when it comes back.
    a.ring("work")
    b.ring(name)
    b.go()
    a.end("dismiss")
    await work(hass, a, b)
    assert b.ringing == name
    b.come()
    await work(hass, a, b)
    assert b.ringing is None


async def test_nothing_is_changed_while_it_begins_to_ring(hass, pair):
    """An alarm for once switches itself off as it rings. The other, a second behind, must not miss it for that."""
    _, a, b, name = pair
    a.ring("work")
    a.change("work", enabled=False)
    await work(hass, a, b)
    assert b.alarms[name]["enabled"] is True


@pytest.mark.parametrize("seed", range(25))
async def test_whatever_happens_they_agree_in_the_end(hass, pair, seed):
    _, a, b, name = pair
    dice = random.Random(seed)
    names = {a: "work", b: name}

    def now(one):
        return shared(one.alarms[names[one]], TODAY, "00:00")

    last = now(a)
    for _ in range(25):
        one = dice.choice((a, b))
        ident = names[one]
        act = dice.choice(["change", "change", "change", "skip", "go", "come", "work", "lose", "work"])
        # No two changes within the same millisecond, of which none would be the last.
        await asyncio.sleep(0.002)
        before = one.changed.get(ident)
        if act == "change":
            one.change(ident, time=f"{dice.randrange(24):02d}:00", enabled=dice.random() < 0.8)
        elif act == "skip" and ident in one.alarms:
            one.change(ident, skip=dice.choice(["2099-01-01", "2099-01-02"]), pause=dice.choice([None, {"until": "2099-01-01"}]))
        # To save it as it was is no change.
        if act in ("change", "skip") and one.changed.get(ident) != before:
            last = now(one)
        if act == "go":
            one.go()
        elif act == "come":
            one.come()
        elif act == "lose" and not one.away and dice.random() < 0.3:
            # Nobody can know what it had not reported.
            await work(hass, a, b)
            one.alarms, one.changed = {}, {}
        elif act == "work":
            await work(hass, a, b)
    a.come()
    b.come()
    await work(hass, a, b)
    # What somebody changed last, on whichever tablet, is what counts.
    assert now(a) == now(b) == last
