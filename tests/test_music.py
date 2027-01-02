# SPDX-License-Identifier: GPL-3.0-or-later
"""Music on tablets, with a stand-in for Music Assistant that groups its players as the real one does."""

import asyncio
import json

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.kiolauncher import music as module
from custom_components.kiolauncher import options
from custom_components.kiolauncher.const import DOMAIN
from custom_components.kiolauncher.music import Item, merged
from tests.conftest import make_entry, walk

LIBRARY = {
    "radio": [("Station", "library://radio/1", False), ("News", "library://radio/2", True)],
    "playlist": [("Quiet", "library://playlist/1", False), ("News", "library://playlist/2", False)],
}


class FakeMusic:
    """Players, groups and what was asked."""

    def __init__(self, hass) -> None:
        self.hass, self.asked, self.can_join = hass, [], True
        self.groups: dict[str, list[str]] = {}
        self.playing: dict[str, str] = {}
        self.entry = make_entry("music_assistant", {"url": "http://192.0.2.7:8095"}, title="Music Assistant")
        hass.config_entries._entries[self.entry.entry_id] = self.entry
        object.__setattr__(self.entry, "state", ConfigEntryState.LOADED)
        hass.services.async_register("music_assistant", "get_library", self.library, supports_response=SupportsResponse.ONLY)
        for domain, name in (
            ("media_player", "volume_set"), ("media_player", "shuffle_set"), ("media_player", "join"), ("media_player", "unjoin"),
            ("media_player", "media_stop"), ("music_assistant", "play_media"), ("music_assistant", "transfer_queue"),
        ):
            hass.services.async_register(domain, name, self.act)

    def add(self, name, player) -> str:
        device = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id, identifiers={("music_assistant", player)}, name=name
        )
        made = er.async_get(self.hass).async_get_or_create(
            "media_player", "music_assistant", player, config_entry=self.entry, device_id=device.id, original_name=name,
            suggested_object_id=player,
        )
        self.show(made.entity_id, name)
        return made.entity_id

    def show(self, player, name=None):
        old = self.hass.states.get(player)
        group = self.groups.get(player, [])
        leader = group[0] if group else player
        self.hass.states.async_set(
            player, "playing" if leader in self.playing else "idle",
            {"friendly_name": name or old.name, "group_members": group, "media_content_id": "http://stream.example/1.flac"},
        )

    async def library(self, call):
        found = [
            {"name": name, "uri": uri, "media_type": call.data["media_type"]}
            for name, uri, liked in LIBRARY[call.data["media_type"]] if liked or not call.data.get("favorite")
        ]
        return {"items": found}

    async def act(self, call):
        fields = dict(call.data)
        players = fields.pop("entity_id")
        players = [players] if isinstance(players, str) else players
        self.asked.append((call.service, players, fields))
        for player in players:
            group = self.groups.get(player, [])
            leader = group[0] if group else player
            match call.service:
                case "join":
                    if not self.can_join:
                        raise HomeAssistantError("no")
                    self.groups |= {one: [player, *fields["group_members"]] for one in (player, *fields["group_members"])}
                case "unjoin":
                    rest = [] if leader == player else [one for one in group if one != player]
                    self.groups |= {one: rest if len(rest) > 1 else [] for one in group}
                    self.groups[player] = []
                case "play_media":
                    self.playing[leader] = fields["media_id"][0]
                case "transfer_queue":
                    self.playing[player] = self.playing.pop(fields["source_player"])
                case "media_stop":
                    self.playing.pop(leader, None)
        for state in self.hass.states.async_all("media_player"):
            self.show(state.entity_id)

    def did(self, *names):
        return [(name, players, fields) for name, players, fields in self.asked if name in names]


@pytest.fixture
async def music(hass, house):
    made, one, other, first, second = house
    fake = FakeMusic(hass)
    for tablet, there in ((first, one), (second, other)):
        player = fake.add(tablet.name, f"player_{tablet.id}")
        there.say("config", json.dumps({"player_entity": player, "player_autostart": True}))
    await hass.config_entries.async_reload(made.entry.entry_id)
    await made.music.refresh()
    await hass.async_block_till_done()
    return fake, made, first, second


def test_favourites_come_first_and_every_name_once():
    liked = [{"name": "News", "uri": "a", "media_type": "radio"}]
    rest = [{"name": "Off", "uri": "b"}, *liked, {"name": "news", "uri": "c"}, {"name": "", "uri": "d"}, {"name": "x"}]
    assert merged([liked, rest]) == [Item("News", "a", "radio"), Item("Off (2)", "b"), Item("news (2)", "c")]


def select(hass, tablet_or_group):
    return er.async_get(hass).async_get_entity_id("select", DOMAIN, f"{tablet_or_group}_music")


async def choose(hass, entity_id, option):
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True)
    await hass.async_block_till_done()


async def test_chosen_by_name(hass, music):
    fake, _, first, _ = music
    mine = select(hass, first.id)
    state = hass.states.get(mine)
    assert state.attributes["options"] == ["off", "News", "Station", "Quiet", "News (2)"]
    assert state.state == "off"
    await choose(hass, mine, "Quiet")
    assert fake.did("play_media") == [
        ("play_media", ["media_player.player_k3m8p2q7"],
         {"media_id": ["library://playlist/1"], "enqueue": "replace", "media_type": "playlist"}),
    ]
    assert hass.states.get(mine).state == "Quiet"
    await choose(hass, mine, "off")
    assert hass.states.get(mine).state == "off"
    # Somebody starts something elsewhere: what was chosen here before says nothing about it.
    fake.playing["media_player.player_k3m8p2q7"] = "x"
    fake.show("media_player.player_k3m8p2q7")
    await hass.async_block_till_done()
    assert hass.states.get(mine).state == "unknown"


async def test_everywhere_in_time_and_out_of_it_for_one_room(hass, music):
    fake, _, first, second = music
    a, b = "media_player.player_k3m8p2q7", "media_player.player_m4n5b6v7"
    await choose(hass, select(hass, "house"), "Station")
    assert fake.did("join") == [("join", [a], {"group_members": [b]})]
    assert [players for _, players, _ in fake.did("play_media")] == [[a]]
    assert {hass.states.get(select(hass, one)).state for one in (first.id, second.id, "house")} == {"Station"}
    # The one that leads is switched off: the other goes on.
    await choose(hass, select(hass, first.id), "off")
    assert fake.playing == {b: "library://radio/1"}
    assert hass.states.get(select(hass, first.id)).state == "off"
    assert hass.states.get(select(hass, second.id)).state == "Station"
    assert hass.states.get(select(hass, "house")).state == "unknown"


async def test_players_that_cannot_join_play_for_themselves(hass, music):
    fake, _, _, _ = music
    fake.can_join = False
    await choose(hass, select(hass, "house"), "Station")
    assert len(fake.did("play_media")) == 2


async def call(hass, action, *tablets, **fields):
    target = {"device_id": [tablet.device.id for tablet in tablets]}
    await hass.services.async_call(DOMAIN, action, target | fields, blocking=True)


async def test_actions(hass, music):
    fake, made, first, second = music
    a, b = "media_player.player_k3m8p2q7", "media_player.player_m4n5b6v7"
    await call(hass, "play_music", first, music="quiet", volume=30, shuffle=True)
    assert [name for name, *_ in fake.asked] == ["volume_set", "shuffle_set", "play_media"]
    assert fake.asked[0][2] == {"volume_level": 0.3}
    await call(hass, "fetch_music", second)
    assert (fake.playing, made.music.current(second), made.music.current(first)) == ({b: "library://playlist/1"}, "Quiet", "off")
    await call(hass, "fetch_music", first, source=select(hass, second.id))
    assert fake.playing == {a: "library://playlist/1"}
    await call(hass, "stop_music", first)
    with pytest.raises(ServiceValidationError, match="Say which tablet"):
        await call(hass, "fetch_music", first)
    with pytest.raises(ServiceValidationError, match="no station"):
        await call(hass, "play_music", first, music="Nothing like it")
    await call(hass, "play_music", first, music="spotify://playlist/1")
    assert fake.did("play_media")[-1][2] == {"media_id": ["spotify://playlist/1"], "enqueue": "replace"}
    hass.states.async_set(a, "unavailable")
    with pytest.raises(ServiceValidationError, match="can be reached"):
        await call(hass, "play_music", first, music="Quiet")


async def test_the_player_goes_where_its_tablet_goes(hass, music):
    _, _, first, _ = music
    area = ar.async_get(hass).async_create("Kitchen")
    # A player nobody has chosen here stays where it is, whatever the tablet seems to say.
    hass.config_entries.async_update_entry(first.entry, options={"player_room": "media_player.other"})
    dr.async_get(hass).async_update_device(first.device.id, area_id=area.id)
    await hass.async_block_till_done()
    player = er.async_get(hass).async_get("media_player.player_k3m8p2q7")
    assert dr.async_get(hass).async_get(player.device_id).area_id is None
    hass.config_entries.async_update_entry(first.entry, options={"player_room": "media_player.player_k3m8p2q7"})
    await hass.async_block_till_done()
    assert dr.async_get(hass).async_get(player.device_id).area_id == area.id


async def test_a_player_that_is_gone_is_told(hass, music, monkeypatch):
    monkeypatch.setattr(module, "_GONE_AFTER", 0)
    _, _, first, _ = music
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, f"no_player_{first.id}") is None
    er.async_get(hass).async_remove("media_player.player_k3m8p2q7")
    hass.states.async_remove("media_player.player_k3m8p2q7")
    await asyncio.sleep(0.01)
    assert issues.async_get_issue(DOMAIN, f"no_player_{first.id}") is not None
    await hass.config_entries.async_remove(first.entry.entry_id)
    assert issues.async_get_issue(DOMAIN, f"no_player_{first.id}") is None


async def test_the_player_is_found_when_the_app_starts(hass, house, monkeypatch):
    _, one, _, first, _ = house
    flows = hass.config_entries.options
    assert "music" not in (await flows.async_init(first.entry.entry_id))["menu_options"]
    fake = FakeMusic(hass)
    fake.add("Something else", "other")

    async def second_passes(seconds):
        assert one.heard("set/player_start") == ["PRESS"]
        fake.add("squeezeplay", "new")

    monkeypatch.setattr(options.asyncio, "sleep", second_passes)
    form = await walk(flows, first.entry.entry_id, {}, "music")
    assert form["step_id"] == "music"
    assert form["description_placeholders"] == {"name": "Kitchen", "server": "192.0.2.7"}
    shown = {str(key): key.description for key in form["data_schema"].schema}
    assert shown["player"] == {"suggested_value": "media_player.new"}
    # There is no voice here, which must not pass for the wrong tablet.
    fields = {"player": "media_player.new", "autostart": True, "player_room": False, "try": True}
    form = await flows.async_configure(form["flow_id"], fields)
    assert form["errors"] == {"try": "no_voice"}
    assert (await flows.async_configure(form["flow_id"], fields | {"try": False}))["type"] == "create_entry"
    assert one.heard("config/set")[-1] == {"player_entity": "media_player.new", "player_autostart": True}
    assert first.entry.options["player_room"] is False
    # The tablet says that only somebody in front of it may change that.
    one.broker.refusals[one.topic] = "remote configuration is switched off on the tablet"
    one.say("config", json.dumps({"player_entity": "media_player.new", "player_autostart": False}))
    fields |= {"try": False, "player_room": True}
    form = await walk(flows, first.entry.entry_id, {}, "music", fields)
    assert form["errors"] == {"base": "only_there"}
    assert first.entry.options["player_room"] is False
    # What stays as it is at the tablet does not need its consent.
    one.say("config", json.dumps({"player_entity": "media_player.new", "player_autostart": True}))
    assert (await flows.async_configure(form["flow_id"], fields))["type"] == "create_entry"
    assert first.entry.options["player_room"]


async def test_an_alarm_with_music_by_its_name(hass, music, house):
    _, one, *_ = house
    _, _, first, _ = music
    await call(hass, "set_alarm", first, name="Work", time="06:30:00", music="station")
    await call(hass, "set_alarm", first, name="Work", music="off")
    assert [alarm["music"] for alarm in one.heard("alarm/set")] == [
        {"uri": "library://radio/1", "type": "radio", "name": "Station"}, None,
    ]
    with pytest.raises(ServiceValidationError, match="no station"):
        await call(hass, "set_alarm", first, name="Work", music="library://track/1")


@pytest.mark.parametrize("host", ["10.89.3.11", "musicassistant", "127.0.0.1"])
async def test_a_server_only_containers_reach_is_not_named(hass, house, monkeypatch, host):
    made, *_ = house
    fake = FakeMusic(hass)
    hass.config_entries.async_update_entry(fake.entry, data={"url": f"http://{host}:8095"})
    monkeypatch.setattr("custom_components.kiolauncher.places.is_docker_env", lambda: True)
    assert "Music Assistant" in made.music.server()
