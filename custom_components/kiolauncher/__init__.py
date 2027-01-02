# SPDX-License-Identifier: GPL-3.0-or-later
"""KioLauncher: sets up tablets and manages them together."""

from __future__ import annotations

from homeassistant.components import mqtt
from homeassistant.components.frontend import EVENT_PANELS_UPDATED
from homeassistant.components.lovelace.const import EVENT_LOVELACE_UPDATED
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from . import actions, known, releases, templates, words
from .const import CONF_AREA, CONF_DEVICE_ID, CONF_TOPIC, CONF_USER, DOMAIN, HOUSE, HOUSE_ID, OPT_UPDATES, SUB_TEMPLATE
from .house import the_house
from .tablet import Tablet
from .voice import TAKEN, Voice

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
# Half seconds to wait for what the broker has kept, at the start of Home Assistant.
_STEPS = 4
TABLET_PLATFORMS = [Platform.SELECT, Platform.SENSOR, Platform.UPDATE]
HOUSE_PLATFORMS = [
    Platform.BUTTON, Platform.EVENT, Platform.SELECT, Platform.SENSOR, Platform.SWITCH, Platform.TEXT
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Get ready for the tablets."""
    await hass.async_add_executor_job(words.load)
    house = the_house(hass)
    actions.register(hass)
    await house.sweep()
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load a tablet, or what belongs to the whole house."""
    if entry.unique_id == HOUSE_ID:
        await _load_house(hass, entry)
        return True
    if user_id := entry.data.get(CONF_USER):
        await the_house(hass).unfinished.done(user_id)
    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="no_mqtt")
    await _correct_id(hass, entry)
    tablet = await the_house(hass).tablet_of(entry)
    # Its entities go to the device the MQTT integration makes of what the tablet announces.
    if tablet.device is None:
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="not_announced")
    entry.runtime_data = tablet
    await hass.data[HOUSE].add(tablet)
    try:
        await tablet.start()
    except HomeAssistantError as err:
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="no_mqtt") from err
    tablet.voice = Voice(hass.data[HOUSE], tablet)
    tablet.voice.start()
    await hass.config_entries.async_forward_entry_setups(entry, TABLET_PLATFORMS)
    _settle(hass, entry, tablet)
    entry.async_on_unload(entry.add_update_listener(_on_options))
    return True


async def _correct_id(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Find out which tablet it is, if an earlier build took the topic prefix for the id.

    Such an entry was never loaded, so nothing else goes by the wrong one.
    """
    topic = entry.data[CONF_TOPIC]
    if entry.data[CONF_DEVICE_ID] != topic:
        return
    device_id = await known.device_id_of(hass, topic, _STEPS)
    if device_id is None or device_id == topic or hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, device_id):
        return
    hass.config_entries.async_update_entry(entry, unique_id=device_id, data={**entry.data, CONF_DEVICE_ID: device_id})


async def _on_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Take what somebody has chosen for a tablet into account at once."""
    house = hass.data[HOUSE]
    house.changed()
    house.directory.look()
    house.timers.look()
    house.music.look()
    house.agenda.look()
    if (tablet := house.by_entry(entry.entry_id)) and tablet.voice:
        tablet.voice.look()


async def _load_house(hass: HomeAssistant, entry: ConfigEntry) -> None:
    house = the_house(hass)

    async def refresh(event: Event | None = None) -> None:
        await house.showing.refresh()

    entry.async_on_unload(hass.bus.async_listen(EVENT_LOVELACE_UPDATED, refresh))
    entry.async_on_unload(hass.bus.async_listen(EVENT_PANELS_UPDATED, refresh))
    await refresh()
    house.directory.look()
    house.alarms.look()
    entry.async_on_unload(house.sentences.start())
    house.music.start(entry)
    await house.archive.load()
    await house.leftovers.load()
    house.health.start(entry)
    await house.agenda.start(entry)
    await house.profiles.start(entry)
    if entry.options.get(OPT_UPDATES, True):
        releases.watch(hass, entry, house)
    for part in entry.subentries.values():
        if part.subentry_type == SUB_TEMPLATE and part.data.get("entity"):
            templates.Watch(house, part).start(entry)
    # Groups come and go with their entities.
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, HOUSE_PLATFORMS)


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _settle(hass: HomeAssistant, entry: ConfigEntry, tablet: Tablet) -> None:
    """Do what the assistant could not: put the device into its room, and make the entry for the house."""
    if area := entry.data.get(CONF_AREA):
        assert tablet.device is not None
        dr.async_get(hass).async_update_device(tablet.device.id, area_id=area)
        hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != CONF_AREA})
    if hass.data[HOUSE].entry is None:
        title = words.word(hass, "all_tablets")
        entry.async_create_task(
            hass, hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data={"title": title})
        )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Let go of a tablet."""
    if entry.unique_id == HOUSE_ID:
        return await hass.config_entries.async_unload_platforms(entry, HOUSE_PLATFORMS)
    return await hass.config_entries.async_unload_platforms(entry, TABLET_PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask what is to become of the key and the user of a tablet that is gone."""
    if entry.unique_id != HOUSE_ID:
        for kind in ("no_player_", TAKEN):
            ir.async_delete_issue(hass, DOMAIN, f"{kind}{entry.data[CONF_DEVICE_ID]}")
        the_house(hass).health.forget(entry.data[CONF_DEVICE_ID])
        await the_house(hass).leftovers.add(
            entry.data[CONF_DEVICE_ID], entry.data[CONF_TOPIC], entry.title, entry.data.get(CONF_USER)
        )
