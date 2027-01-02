# SPDX-License-Identifier: GPL-3.0-or-later
"""Albums: which one a tablet shows, what is in it, and which folders may be used."""

import json
import re
from pathlib import Path

import pytest
from homeassistant.components import media_source
from homeassistant.components.media_player import BrowseError
from homeassistant.setup import async_setup_component

from custom_components.kiolauncher import album_steps, albums
from custom_components.kiolauncher.albums import NoFolder, take_folder
from tests.conftest import add_part, walk

TEXTS = json.loads((Path(albums.__file__).parent / "translations/en.json").read_text())["config_subentries"]["album"]


@pytest.fixture
async def media(hass, tmp_path, house, monkeypatch):
    """The media of Home Assistant in a folder of this test."""
    place = tmp_path / "media"
    (place / "holiday" / "sea").mkdir(parents=True)
    (place / "holiday" / "beach.jpg").write_bytes(b"1")
    (place / "holiday" / "notes.txt").write_bytes(b"1")
    (place / "holiday" / "sea" / "boat.png").write_bytes(b"1")
    hass.config.media_dirs = {"local": str(place)}
    hass.http.register_view = lambda view: None
    monkeypatch.setattr("homeassistant.components.websocket_api.async_register_command", lambda *_: None)
    hass.config.components.add("websocket_api")
    assert await async_setup_component(hass, "media_source", {})
    await hass.async_block_till_done()

    async def addresses(self, photos):
        return [f"/{photo.rpartition('/')[2]}?a=1&b=2" for photo in photos]

    monkeypatch.setattr(albums.Albums, "addresses", addresses)
    monkeypatch.setattr(album_steps, "is_lost_with_the_container", lambda path: False)
    return place


def check(result):
    step = TEXTS["step"][result["step_id"]]
    asked = set(re.findall(r"{(\w+)}", step["title"] + step.get("description", "")))
    assert asked <= set(result["description_placeholders"] or {}), result["step_id"]
    if result["type"] == "menu":
        assert set(result["menu_options"]) <= set(step["menu_options"])
    else:
        assert {str(key) for key in result["data_schema"].schema} == set(step.get("data", {}))
        assert set((result["errors"] or {}).values()) <= set(TEXTS["error"])
    return result


async def titles(hass, ident):
    return [child.title for child in (await media_source.async_browse_media(hass, ident)).children]


def own(device_id):
    return f"{albums.TABLET}{device_id}"


async def test_an_album_for_all(hass, house, media):
    made, one, other, first, second = house
    flows, handler = hass.config_entries.subentries, (made.entry.entry_id, "album")
    assert await titles(hass, own(one.id)) == []
    everybody = [first.entry.entry_id, second.entry.entry_id]
    result = check(await flows.async_init(handler, context={"source": "user"}))
    assert result["data_schema"]({}) == {"name": "Photos", "tablets": everybody, "later": True}

    async def go(**given):
        return check(await flows.async_configure(result["flow_id"], given))

    assert (await go(name="Holidays", tablets=everybody, later=True))["menu_options"] == ["folder", "media"]
    step = await go(next_step_id="folder")
    path = step["data_schema"]({})["path"]
    assert path == f"{media}/kiolauncher/Holidays"
    assert (await go(path="/etc"))["errors"] == {"path": "path_outside"}
    assert "photos: /etc" in (await go(path="/etc"))["description_placeholders"]["lines"]
    assert "- Holidays" in (await go(path=path))["description_placeholders"]["sources"]
    assert (media / "kiolauncher" / "Holidays").is_dir()
    # Down into what is there already, and up again.
    await go(next_step_id="media")
    folder = "media-source://media_source/local/holiday"
    await go(folder="media-source://media_source")
    await go(folder=folder)
    step = await go(folder="up")
    assert step["description_placeholders"]["where"].count("/") == 0
    await go(folder=folder)
    assert "- holiday" in (await go(folder="here"))["description_placeholders"]["sources"]
    step = await go(next_step_id="preview")
    assert "2 photos." in step["description_placeholders"]["notes"]
    assert "Kitchen, Hall" in step["description_placeholders"]["notes"]
    assert "kiolauncher → Holidays" in step["description_placeholders"]["notes"]
    assert '<img src="/beach.jpg?a=1&amp;b=2"' in step["description_placeholders"]["pictures"]
    assert (await flows.async_configure(result["flow_id"], {}))["type"] == "create_entry"
    await hass.async_block_till_done()

    for device_id in (one.id, other.id):
        assert await titles(hass, own(device_id)) == ["Holidays", "holiday"]
    page = await media_source.async_browse_media(hass, own(one.id))
    # The tablet goes on with the addresses of the folders themselves, and nothing is a picture of ours.
    assert [child.media_content_id for child in page.children][1] == folder
    assert all(child.can_expand for child in page.children)
    assert await titles(hass, page.children[1].media_content_id) == ["sea", "beach.jpg"]
    assert await titles(hass, "media-source://kiolauncher") == ["Holidays"]
    for wrong in ("album/nothing", "elsewhere"):
        with pytest.raises(BrowseError):
            await media_source.async_browse_media(hass, f"media-source://kiolauncher/{wrong}")
    with pytest.raises(media_source.Unresolvable):
        await media_source.async_resolve_media(hass, own(one.id), None)
    assert await titles(hass, own("unknown1")) == []


async def album(hass, made, name, folder, tablets, later):
    path = {"path": f"{hass.config.media_dirs['local']}/{folder}"}
    fields = {"name": name, "tablets": [tablet.entry.entry_id for tablet in tablets], "later": later}
    result = await add_part(hass, made, "album", fields, "folder", path, "preview", {})
    assert result["type"] == "create_entry"


async def test_one_tablet_apart(hass, house, media, add_tablet):
    made, one, other, first, second = house
    await album(hass, made, "All", "holiday", [first, second], True)
    third, _ = await add_tablet("p2q3r4s5", "Attic")
    assert await titles(hass, own(third.id)) == ["holiday"]
    # Another one for later ones: who had the first by that keeps it.
    await album(hass, made, "Calm", "calm", [second], True)
    fourth, _ = await add_tablet("w6x7y8z9", "Cellar")
    shown = [await titles(hass, own(tablet.id)) for tablet in (one, other, third, fourth)]
    assert shown == [["holiday"], ["calm"], ["holiday"], ["calm"]]
    flows = hass.config_entries.subentries
    calm = next(ident for ident, part in made.albums.parts().items() if part.title == "Calm")
    context = {"source": "reconfigure", "subentry_id": calm}
    result = check(await flows.async_init((made.entry.entry_id, "album"), context=context))
    given = result["data_schema"]({})
    assert len(given["tablets"]) == 2
    # Taken out, it has none, although the album is for later ones as well.
    await walk_on(flows, result, given | {"tablets": given["tablets"][:1]}, "media", {"folder": "media-source://media_source"},
                  {"folder": "here"}, "leave_out", {"folders": ["media-source://media_source/local/calm"]}, "preview", {})
    await hass.async_block_till_done()
    assert await titles(hass, own(other.id)) != ["calm"]
    assert await titles(hass, own(fourth.id)) == []
    # Without the album there is nothing to see, and nothing breaks.
    hass.config_entries.async_remove_subentry(made.entry, calm)
    await hass.async_block_till_done()
    assert await titles(hass, own(other.id)) == []


async def walk_on(flows, result, *answers):
    for answer in answers:
        result = await flows.async_configure(
            result["flow_id"], {"next_step_id": answer} if isinstance(answer, str) else answer
        )
    assert result["type"] == "abort" and result["reason"] in TEXTS["abort"], result


async def test_what_cannot_be_opened_is_told(hass, house, media):
    made, *_ = house
    gone = "media-source://media_source/local/gone"
    folder = "media-source://media_source/local/holiday"
    # A folder inside another one counts once.
    found = await made.albums.look([gone, folder, f"{folder}/sea"])
    assert (found.photos, found.shut, found.more) == (2, 1, False)


def test_folders(tmp_path):
    (tmp_path / "media").mkdir()
    (tmp_path / "private").mkdir()
    (tmp_path / "media" / "way_out").symlink_to(tmp_path / "private")
    (tmp_path / "media" / "file").write_text("")
    places = {"local": str(tmp_path / "media"), "drive": str(tmp_path / "drive")}
    assert take_folder(places, f"{tmp_path}/media") == "media-source://media_source/local"
    assert take_folder(places, f"{tmp_path}/media/a b/c") == "media-source://media_source/local/a b/c"
    for path, why in {
        f"{tmp_path}/media/../private": "path_form", "media/x": "path_form", "~/x": "path_form",
        f"{tmp_path}/private": "path_outside", f"{tmp_path}/media/way_out/new": "path_outside",
        f"{tmp_path}/mediax": "path_outside",
        f"{tmp_path}/drive/x": "path_missing", f"{tmp_path}/media/file": "path_closed",
    }.items():
        with pytest.raises(NoFolder) as caught:
            take_folder(places, path)
        assert caught.value.key == why, path
    assert list((tmp_path / "private").iterdir()) == []


async def test_how_photos_are_shown(hass, house):
    _, one, _, first, _ = house
    flows = hass.config_entries.options
    one.say("config", json.dumps({"photo_seconds": 30, "photo_captions": True, "clock_style": "forest"}))
    fields = {"show": True, "seconds": 60, "captions": False}
    result = await walk(flows, first.entry.entry_id, {}, "photos", fields)
    assert result["type"] == "create_entry"
    assert one.heard("config/set")[-1] == {"photo_seconds": 60, "photo_captions": False, "clock_style": "photos"}
    one.broker.refusals[one.topic] = "remote configuration is switched off on the tablet"
    refused = await walk(flows, first.entry.entry_id, {}, "photos", fields)
    assert refused["errors"] == {"base": "only_there"}
    del one.broker.refusals[one.topic]
