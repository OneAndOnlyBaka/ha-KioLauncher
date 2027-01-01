# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.kiolauncher import pages
from custom_components.kiolauncher.const import DOMAIN, HOUSE
from custom_components.kiolauncher.pages import Page


class Dashboard:
    def __init__(self, title, views=None):
        self.config = {"title": title} if title else None
        self.views = views

    async def async_load(self, force):
        if self.views is None:
            raise pages.HomeAssistantError
        return {"views": self.views}


@pytest.fixture
def house_with_pages(hass):
    class Data:
        dashboards = {  # noqa: RUF012
            None: Dashboard(None),
            "lovelace": Dashboard(
                "Home", [{"title": "Living", "path": "living"}, {"path": "cameras"}, {"title": "Hidden", "subview": True}]
            ),
            "map": Dashboard("Map"),
        }

    hass.data[LOVELACE_DATA] = Data()


def test_views_by_name():
    assert pages.views("Map", "map", {"strategy": {}}) == [Page("Map", "/map", ("/map/0",))]
    assert pages.views("A", "a", {"views": [{"title": "One", "path": "one"}]}) == [Page("A", "/a", ("/a/0", "/a/one"))]
    assert pages.views("A", "a", {"views": [{"title": "One"}, {}]}) == [
        Page("A: One", "/a/0", ("/a/0", "/a")), Page("A: 2", "/a/1", ("/a/1",)),
    ]


async def test_a_page_by_its_name(hass, house_with_pages, add_tablet):
    fake, tablet = await add_tablet()
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id("select", DOMAIN, f"{tablet.id}_display_page")
    assert hass.states.get(entity_id).attributes["options"] == ["clock", "apps", "Home: Living", "Home: cameras", "Map"]
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": "Home: cameras"}, blocking=True)
    assert fake.heard("set/show") == [{"page": "dashboard", "path": "/lovelace/cameras"}]
    fake.say("state/page", "dashboard")
    fake.say("state/dashboard_view", "/lovelace/cameras")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "Home: cameras"
    fake.say("state/dashboard_view", "/lovelace")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "Home: Living"
    everywhere = er.async_get(hass).async_get_entity_id("select", DOMAIN, "house_display_page")
    assert hass.states.get(everywhere).state == "Home: Living"
    for page in ("home: LIVING", "/other/path", "clock"):
        await hass.services.async_call(DOMAIN, "show_page", {"entity_id": entity_id, "page": page}, blocking=True)
    assert fake.heard("set/show")[1:] == [
        {"page": "dashboard", "path": "/lovelace/living"}, {"page": "dashboard", "path": "/other/path"}, "clock",
    ]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "show_page", {"entity_id": entity_id, "page": "Nowhere"}, blocking=True)


@pytest.mark.parametrize("somebody_moved_on", [False, True])
async def test_back_after_a_while(hass, house_with_pages, add_tablet, monkeypatch, somebody_moved_on):
    later = []

    def call_later(hass, delay, act):
        later.append((delay, act))
        return lambda: None

    monkeypatch.setattr(pages, "async_call_later", call_later)
    fake, tablet = await add_tablet()
    await hass.async_block_till_done()
    from datetime import timedelta

    await hass.data[HOUSE].showing.show(tablet, "Map", timedelta(minutes=2))
    fake.say("state/page", "dashboard")
    fake.say("state/dashboard_view", "/map")
    acts = dict(later)
    acts[5](None)
    if somebody_moved_on:
        fake.say("state/dashboard_view", "/lovelace/living")
    await acts[120](None)
    assert ("back" in fake.heard("set/show")) is not somebody_moved_on


@pytest.mark.parametrize(
    ("asked", "path"), [("clock", "clock"), ("Clock", "clock"), ("Tiles", "apps"), ("apps", "apps"), (" tiles ", "apps")]
)
def test_the_own_pages_under_the_names_the_select_shows(hass, asked, path):
    assert pages.Showing(hass).path_of(asked) == path
