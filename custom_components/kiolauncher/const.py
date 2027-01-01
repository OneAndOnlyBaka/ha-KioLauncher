# SPDX-License-Identifier: GPL-3.0-or-later
"""Names used in more than one place."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from .house import House

DOMAIN = "kiolauncher"
HOUSE: HassKey[House] = HassKey(DOMAIN)

# The oldest launcher that has the interface and signs what this integration relies on.
OLDEST_LAUNCHER = (0, 4, 0)
REPOSITORY = "OneAndOnlyBaka/KioLauncher"
DOCUMENTATION = "https://github.com/OneAndOnlyBaka/ha-KioLauncher"

# The entry for the whole house, beside one for each tablet.
HOUSE_ID = "house"

CONF_AREA = "area"
CONF_BROKER = "broker"
CONF_DEVICE_ID = "device_id"
CONF_HAD_ACCESSIBILITY = "had_accessibility"
CONF_HA_URL = "ha_url"
CONF_KEY = "key"
CONF_PHOTOS = "photos"
CONF_PLAIN = "plain"
CONF_ROLE = "role"
CONF_TOPIC = "topic"
CONF_USER = "user_id"

ROLE_WALL = "wall"
ROLE_DESK = "desk"
ROLE_ALARM_CLOCK = "alarm_clock"
ROLES = [ROLE_WALL, ROLE_DESK, ROLE_ALARM_CLOCK]

# What a role sets at the beginning. Everything stays changeable.
ROLE_SETTINGS: dict[str, dict[str, object]] = {
    ROLE_WALL: {"mode": "wall"},
    ROLE_DESK: {"mode": "desk"},
    ROLE_ALARM_CLOCK: {"mode": "desk", "night_schedule": True},
}

# Chosen for one tablet.
OPT_QUIET = "quiet"
OPT_ANNOUNCE_VOLUME = "announce_volume"
OPT_INTERCOM = "intercom"
# Under which number the telephone system knows it.
OPT_SIP_NUMBER = "sip_number"
# Whom of the directory it is to have.
OPT_DIRECTORY = "directory"

# The tablets that show its timers, too.
OPT_TIMERS_ON = "timers_on"
# Which calendars it has, which of their appointments count there, and what becomes of them.
OPT_CALENDAR = "calendar"
# What answers when somebody speaks to it, and when it waits for its wake word.
OPT_VOICE = "voice"
# Whether the player of a tablet is kept in the room of the tablet.
OPT_PLAYER_ROOM = "player_room"

# What of the look a tablet keeps for itself, whatever its profile says.
OPT_OWN_GROUPS = "own_groups"

# Chosen for the house.
OPT_EVERYBODY = "everybody"
OPT_PHONES = "phones"
OPT_RING_TIME = "ring_time"
OPT_SOUND = "sound"
OPT_UPDATES = "check_updates"

# What a tablet shows, apart from a dashboard.
PAGE_CLOCK = "clock"
PAGE_TILES = "apps"

# What the entry for the house holds.
SUB_ALARM = "alarm"
SUB_ALBUM = "album"
SUB_DOOR = "door"
# What the actions and the blueprints choose a door by.
DOOR_MODEL = "Door"
SUB_GROUP = "group"
SUB_PHONE = "phone"
SUB_PROFILE = "profile"
SUB_TEMPLATE = "message"
