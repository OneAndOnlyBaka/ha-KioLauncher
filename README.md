# KioLauncher for Home Assistant

**Turn the tablets on your walls, desks and bedside tables into one system.** Connect a tablet in a few minutes, then speak, ring, show, play
and wake on all of them from Home Assistant.

[![Add it from the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=OneAndOnlyBaka&repository=ha-KioLauncher&category=integration)

![Home screen of a tablet](docs/img/home.png)

This is the companion of [KioLauncher](https://github.com/OneAndOnlyBaka/KioLauncher), a free home screen for Android tablets: your dashboard, apps, alarm
clock, door intercom, music and voice assistant in one, without Google services and without a cloud. The launcher works without this
integration as well. With it, nobody has to type addresses, copy key files or write JSON.

## Set up in three steps

First [install the launcher](https://github.com/OneAndOnlyBaka/KioLauncher/blob/main/docs/quickstart.md#1-get-the-app) on the tablet and [this integration](#install-it) in Home Assistant. Then:

| Step | What you see |
|---|---|
| **1. At the tablet**, touch **Connect with Home Assistant**. It shows an address and a code. | ![Address and code on the tablet](docs/img/connect.png) |
| **2. In Home Assistant**, add **KioLauncher** and enter the two. In the same network the tablet is usually found by itself. | ![The assistant asks for address and code](docs/img/wizard-code.png) |
| **3. Choose** name, room and role. The assistant does the rest, tries every connection and switches the setup page on the tablet off again. | ![Name, room and role of the tablet](docs/img/wizard-room.png) |

Encryption and signed commands are set up with it. If your broker does not encrypt yet, the assistant makes the certificate and shows
every line you need. From the second tablet on, most answers are filled in already.

## What you can do with it

| Picture | What it is |
|---|---|
| ![Three cameras in one message](docs/img/cameras.png) | **Messages with buttons and live cameras**, on one tablet, in a room, on a floor or everywhere. Answered once, they are gone from all. If nobody answers, they go to your phones. |
| ![A door rings at a tablet](docs/img/intercom.png) | **Doorbell and intercom.** Doors ring where and when you want, tablets call each other, and a button opens the door. |
| ![The overview in Home Assistant](docs/img/overview.png) | **All tablets in one place:** doors, telephones, groups, albums, profiles and messages. |
| ![Black Forest clock](docs/img/clock-forest.png) | **The same look, alarms and photos on several tablets**, with exceptions where you want them. |

- **Announcements:** "Dinner is ready" on all tablets, from your phone, an automation or by voice. Home Assistant says where it was heard.
- **Pages by name:** every tablet has a choice of the clock, the tiles and your dashboards, also for a few minutes only.
- **Voice:** "wake me at half past seven", "snooze", "make the light brighter", "will it rain tomorrow", "show the cameras in the kitchen", "tell everybody I am on my way". In English and German.
- **Your calendar on the clock:** the next appointments, a reminder in time, and "add dentist to my calendar tomorrow at 3 pm". Which ones count you
  decide by words, such as a mark of your own.
- **Alarms and timers** shared among tablets. Each rings by itself, also when the network is down.
- **Music** with Music Assistant: stations and playlists by name, in several rooms at once, or taken along to the next room.
- **Quiet times** for each tablet. What is urgent still comes through.
- **Help before you need it:** a note when a battery runs low, a clock is wrong or a certificate expires. Backups every day, and a new tablet takes
  the place of a broken one with all its automations.

Everything is described in the [guide](docs/guide.md).

## Blueprints

Ready automations. Choose sensors and tablets, and that is it.

| Blueprint | What it does | Add it |
|---|---|---|
| **Doorbell** | A bell rings the door on your tablets, with its cameras and up to four buttons that do what you choose | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Fdoorbell.yaml) |
| **Show a view when something happens** | The cameras when somebody is at the gate, and back again after two minutes | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Fshow_view.yaml) |
| **Display when somebody is there** | Switches the display on with a motion or presence sensor, and off when the room is empty | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Fdisplay_presence.yaml) |
| **Charge gently** | Keeps the battery between two levels with a switchable socket | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Fgentle_charging.yaml) |
| **Light before the alarm** | Brightens lamps slowly before the next alarm of a tablet | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Flight_before_alarm.yaml) |
| **Warning everywhere** | Water, smoke or gas: shown on all tablets and spoken until somebody confirms | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FOneAndOnlyBaka%2Fha-KioLauncher%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fkiolauncher%2Fwarning.yaml) |

## What you need

| KioLauncher | This integration | Home Assistant |
|---|---|---|
| 0.4.0 or later | 1.0.0 | 2026.11 or later |

- The MQTT integration with a broker, such as Mosquitto
- For music: Music Assistant and the app Squeezelite on the tablet
- For telephone calls: the app KioLauncher Phone and a telephone system

Tablets may stand in a network of their own. [Network and firewall](https://github.com/OneAndOnlyBaka/KioLauncher/blob/main/docs/network.md) lists the ports, with an example for UniFi.

## Install it

1. [Open it in the Marketplace of Home Assistant](https://my.home-assistant.io/redirect/marketplace_repository/?owner=OneAndOnlyBaka&repository=ha-KioLauncher&category=integration) and download it. By hand: **Settings → Marketplace**, add the
   address `https://github.com/OneAndOnlyBaka/ha-KioLauncher` from a link, as an integration.
2. Start Home Assistant again.
3. **Settings → Devices & services → Add integration → KioLauncher**

## What it cannot do yet

- **It is new, and tried in a test installation only:** one tablet (Fire HD 10), one in an emulator, and Home Assistant, Mosquitto, Music Assistant
  and the telephone system Asterisk in containers, and setting up once with Home Assistant OS
  and its Mosquitto app in a virtual machine.
- **Not tried:** real doorbells and door stations, FRITZ!Box and FreePBX, photo services such as Immich, and tablets in a network that is really
  separated.
- **The intercom is sound only** between tablets, and the spoken sentences exist in English and German.
- **Warnings do not replace a smoke detector or an alarm system.** They need power, network and Home Assistant.
- **Appointments** were tried with the local calendar of Home Assistant only, not with Google, CalDAV or others.
- **The launcher is updated at the tablet.** Home Assistant says when there is a new version.
- The texts in languages other than English and German are machine translations nobody has checked.

## Help

Something does not work, or you miss something? [Open an issue](https://github.com/OneAndOnlyBaka/ha-KioLauncher/issues). Under **Settings → Devices & services → KioLauncher** you can download
a report without keys, addresses and names, and attach it. Security problems please
[privately](https://github.com/OneAndOnlyBaka/ha-KioLauncher/security/advisories/new).

[Guide](docs/guide.md) · [Security and privacy](docs/security.md) · [What is new](CHANGELOG.md) · [Working on it](CONTRIBUTING.md)

Free software under the [GPL-3.0-or-later](LICENSE), made by one person. Not affiliated with Home Assistant or Music Assistant.
