# Changelog

What is new for the people who use it. The text of a release is made from the section of its version.

## 1.0.0-feature.4

The fourth build to try out. You need it if a tablet has a **topic prefix** of its own in its settings: with the builds before, such a tablet
did not load. Please make a backup of Home Assistant before.

### Fixed since 1.0.0-feature.3

- Tablets with a topic prefix of their own stayed at "The tablet has not announced itself over MQTT yet", whether they were added by key or
  by code. They load now, with the device, the name and the room they have in Home Assistant.

### What to try

- **Did you add such a tablet already?** Leave its entry as it is. With the tablet on, it puts itself right when Home Assistant starts. Its title
  may still be the prefix; you can rename it.
- **Add a tablet that works over MQTT already**, and see whether your automations, names and settings are as before.
- Everything listed for the [first build](CHANGELOG.md#100-feature1), if you have not yet.

### Install it

1. Update the launcher to **0.4.0-feature.2** if you have not, and KioLauncher Phone with it if you use it.
2. Download `kiolauncher.zip` below and unpack it into the folder `config/custom_components/kiolauncher` of Home Assistant, in place of the
   files that are there.
3. Start Home Assistant again. For a first installation, add **KioLauncher** under Settings → Devices & services.

Tablets you added with an earlier build stay. **Do you come from the first build?** Then read what the
[second build](CHANGELOG.md#100-feature2) says about tablets that were added with it.

### Works with

KioLauncher 0.4.0-feature.2, Home Assistant 2026.11 or later.

### Known limits

- Tried with one tablet (Fire HD 10) and emulators only, and with the local calendar of Home Assistant. Several tablets at a broker with
  TLS were tried as two launchers on that tablet and one on an emulator, not as separate tablets.
- The new forms were tried in one browser (Chromium), in English and German, not on a phone or in the app of Home Assistant.
- Not tried: real door stations, FRITZ!Box and FreePBX, photo services, and tablets in a network that is really separated.
- The texts in languages other than English and German are machine translations.

## 1.0.0-feature.3

The third build to try out, with small corrections to what the second brought. Please make a backup of Home Assistant before.

### Fixed since 1.0.0-feature.2

- After a tablet was added, and after a restart of Home Assistant, its condition could be **Signatures switched off** for up to
  five minutes, although they were on.
- If you closed the window of an offered tablet at the key or the code, the other way was gone until Home Assistant started again. Now the
  offer [asks for the way again](docs/guide.md#setting-a-tablet-up).
- After a tablet was added by its key, the last window spoke of a setup page that had not been used.

### What to try

- **Add a tablet that works over MQTT already**, and see whether your automations, names and settings are as before.
- Everything listed for the [first build](CHANGELOG.md#100-feature1), if you have not yet.

### Install it

1. Update the launcher to **0.4.0-feature.2** if you have not, and KioLauncher Phone with it if you use it.
2. Download `kiolauncher.zip` below and unpack it into the folder `config/custom_components/kiolauncher` of Home Assistant, in place of the
   files that are there.
3. Start Home Assistant again. For a first installation, add **KioLauncher** under Settings → Devices & services.

Tablets you added with an earlier build stay. **Do you come from the first build?** Then read what the
[second build](CHANGELOG.md#100-feature2) says about tablets that were added with it.

### Works with

KioLauncher 0.4.0-feature.2, Home Assistant 2026.11 or later.

### Known limits

- Tried with one tablet (Fire HD 10) and emulators only, and with the local calendar of Home Assistant. Several tablets at a broker with
  TLS were tried as two launchers on that tablet and one on an emulator, not as separate tablets.
- The new forms were tried in one browser (Chromium), in English and German, not on a phone or in the app of Home Assistant.
- Not tried: real door stations, FRITZ!Box and FreePBX, photo services, and tablets in a network that is really separated.
- The texts in languages other than English and German are machine translations.

## 1.0.0-feature.2

The second build to try out. It is for everybody whose tablets work over MQTT already: the first build could change
their settings or store a wrong key. Please make a backup of Home Assistant before.

### New since 1.0.0-feature.1

- Tablets that are at the broker already are [offered by themselves](docs/guide.md#setting-a-tablet-up), with the name they have in Home
  Assistant. Tablets with a topic prefix of their own you still add with **Add integration**.
- When you enter a key by hand, you say whether the tablet's connection to the broker is encrypted. If not, a note stays under Repairs.

### Fixed since 1.0.0-feature.1

- A wrong key entered by hand replaced the right one, and your automations and switches for that tablet stopped working. It is refused
  now before anything is stored.
- **Keep the connections** could change a tablet that was in use: role, intercom and photos. They are filled in with what the tablet
  has, and only what you change is changed.
- **Allow Home Assistant to change settings** was switched on without a word. The assistant asks if it is off.
- Name and room from Home Assistant are filled in.

### What to try

- **Add a tablet that works over MQTT already**, and see whether your automations, names and settings are as before.
- Everything listed for the [first build](CHANGELOG.md#100-feature1), if you have not yet.

### Install it

1. Update the launcher to **0.4.0-feature.2** if you have not, and KioLauncher Phone with it if you use it.
2. Download `kiolauncher.zip` below and unpack it into the folder `config/custom_components/kiolauncher` of Home Assistant, in place of the
   files that are there.
3. Start Home Assistant again. For a first installation, add **KioLauncher** under Settings → Devices & services.

**Did you add a tablet with the first build?** It stays. Look at the tablet whether mode, intercom and **Allow Home Assistant to change
settings** are as you want them. If its automations stopped working after you entered a key, delete the tablet's entry and add it again with the right one.

### Works with

KioLauncher 0.4.0-feature.2, Home Assistant 2026.11 or later.

### Known limits

- Tried with one tablet (Fire HD 10) and emulators only, and with the local calendar of Home Assistant.
- Not tried with this build: several tablets that were connected before, a broker with TLS, and the new forms in a browser.
- Not tried: real door stations, FRITZ!Box and FreePBX, photo services, and tablets in a network that is really separated.
- The texts in languages other than English and German are machine translations.

## 1.0.0-feature.1

The first build to try out. It is complete, but so far it has run in a test installation only. Please try it beside your
everyday setup first, and make a backup of Home Assistant before.

### What to try

- **Connect a tablet:** touch **Connect with Home Assistant** in the launcher and enter address and code in Home Assistant.
- **A second tablet:** it takes over most answers from the first. Then a message, an announcement and a page on both.
- **Alarms, timers and the intercom** between two tablets, and quiet times.
- **Your own doorbell, cameras, telephone system and photo services.** None of these has been tried with real devices.
- **By voice**, in English or German: "make the light brighter", "will it rain tomorrow", "what's on my shopping list", "what's on my
  calendar today". Expose your weather service to the voice assistant first. Nobody has tried it with a real voice yet.

All functions are in the [guide](docs/guide.md), and everything new is listed [under 1.0.0](CHANGELOG.md#100).

### Install it

1. Update the launcher to **0.4.0-feature.2** first, and KioLauncher Phone with it if you use it.
2. Download `kiolauncher.zip` below and unpack it into the folder `config/custom_components/kiolauncher` of Home Assistant.
3. Start Home Assistant again and add **KioLauncher** under Settings → Devices & services.

If your tablets work over MQTT already, entities, names and automations stay as they are. To go back, delete the
tablet's entry and do not let the note under Repairs delete its key and user: then everything goes on over MQTT as before.

### Works with

KioLauncher 0.4.0-feature.2, Home Assistant 2026.11 or later.

### Known limits

- Tried with one tablet (Fire HD 10) and emulators only, and with the local calendar of Home Assistant.
- Not tried: real door stations, FRITZ!Box and FreePBX, photo services, and tablets in a network that is really separated.
- The texts in languages other than English and German are machine translations.

## 1.0.0

Sets up tablets with [KioLauncher](https://github.com/OneAndOnlyBaka/KioLauncher) from Home Assistant and manages
them together.

### New

- An assistant connects a tablet by a code: broker, address and a user of its own, all encrypted and signed. It
  switches the setup page on the tablet off again when it is done, or when you give up.
- Tablets that are at the broker already are offered by themselves. They keep their settings, name and room unless you choose
  something else, and a key entered by hand is checked before it is stored.
- With the app Mosquitto broker of Home Assistant OS the assistant makes the login for each tablet by itself.
- If the broker does not encrypt yet, the assistant makes the certificate and shows every line Mosquitto needs. A certificate
  nobody vouches for is shown for you to compare before the login is sent.
- Messages with buttons and live cameras on one tablet, a room, a floor or all. Answered once, a message is gone
  everywhere. If you want, it appears only where somebody is, and goes to your phones if nobody answers.
- Messages written once, in the entry for all tablets: seven ready ones, such as a window left open or the washing
  machine, and your own. They come and go with a sensor by themselves, or are sent by name.
- Announcements to all tablets and other speakers. Home Assistant says where they were heard and where not.
- Every tablet has a choice of pages: the clock, the tiles and your dashboards by name.
- In English, German, French, Spanish, Italian, Dutch, Polish and Portuguese. The translations are made by a machine.
- Quiet times for each tablet. What is urgent still comes through; alarms and timers always ring.
- Groups of tablets with their own switches.
- Actions for timers and alarms, and triggers for answers, alarms and timers that count only what a tablet signed.
- The same alarm on several tablets. Changed on one, it changes on all; ended or snoozed on one, it is quiet on all, if you
  want that. Every tablet rings by itself, also without a network.
- Timers of one tablet can be shown on others, and held or ended there. Timers spoken to Home Assistant run on the tablet
  that heard them.
- The voice assistant understands "wake me at half past seven", "alarm off", "snooze", "sleep timer 30 minutes", "show the
  cameras in the kitchen" and "tell everybody dinner is ready", in English and German, without files of your own. For each
  tablet you choose who answers and when it waits for its wake word.
- A vacation for the alarms of several tablets at once.
- The intercom without a blueprint: every tablet offers those it can reach just now. For each you choose whom it may call,
  and when it may be called, call others, or be rung at by a door. Groups can be called, too.
- Doors with camera, more cameras, up to four buttons, tablets that ring later if nobody answers, and a word on the
  tablet whether the door has really opened. The cameras also appear when the door calls by telephone.
- The telephone is set up by the assistant as well, if KioLauncher Phone is installed: account, encryption and up to six doors.
- One list of telephone numbers and doors for the whole house. Each tablet shows what changed and asks before it takes it.
- Music with Music Assistant: each tablet has a choice of stations and playlists by name, favourites first. Play the same
  in several rooms in time, take the music along to another tablet, and wake up with it on every tablet. The assistant
  starts the player app and finds the player by itself.
- Photos for the clock: albums for one tablet, several or all, made of a folder you upload to, other folders and network
  drives, or albums of services that Home Assistant shows among its media. Added and deleted photos follow by themselves,
  within ten minutes. Nobody can change them over the broker.
- Profiles: take tiles, colours, clock, night or display settings from one tablet and give them to others. A tablet can keep
  parts for itself. What somebody changes there later is shown as a difference and never overwritten by itself.
- A note under Repairs when a tablet needs somebody: not heard of for an hour, battery almost empty, a wrong clock, a key
  that does not fit, no encryption or signatures, a certificate of the broker that expires.
- Say it to the tablet, in English or German: set, list and cancel alarms, also repeating ones, "stop" for whatever rings, the
  display and night mode, music, views and announcements. "Turn off the lights" leaves the displays of the tablets on:
  they and the switches of alarms are no longer exposed to the voice assistant, until you expose them again.
- Say what Home Assistant does not know by itself: "make the light brighter", "will it rain tomorrow" and "what's on my shopping list",
  in English and German.
- Appointments from the calendars in Home Assistant, chosen for each tablet: the next ones on the clock, reminders as a card or an announcement,
  and asked for or entered by voice. Words in title, place or description decide which ones count, which are important and which are never told.
- A note as soon as a display cannot be switched off, because the accessibility service of the launcher is off.
- A removed tablet can be deleted with everything it has left at the broker.
- Backups: look, tiles and alarms of each tablet, the last ten times something changed. Put one back whenever you like.
- A new tablet can take the place of a broken one: same name, room, entities and alarms, so automations go on working. The
  new one has a key and a token of its own, and the old token stops working if the assistant made it.
- A report to attach when you ask for help, without keys, addresses, names or numbers.
- Blueprints to import: a doorbell, a view when something happens, the display when somebody is there, gentle charging, a light
  before the alarm, and warnings everywhere.
- An overview of the state of each tablet, and a note when there is a new launcher.

### Before you update

Nothing is to be done for a first installation. If your tablets work over MQTT already:

- Update the launcher to 0.4.0 first, then add each tablet. Entities, names and automations stay as they are.
- The file `kiolauncher.jinja` is kept up by the integration from then on. Lines of other tablets stay, and a copy is made before
  the first change.
- If the older blueprint for the intercom still runs, a note under Repairs says so. Switch it off, or tablets ring twice.

### Works with

KioLauncher 0.4.0 or later, Home Assistant 2026.11 or later.

### Known limits

- Tried in a test installation only, with one tablet (Fire HD 10) and one in an emulator.
- Not tried: real doorbells and door stations, FRITZ!Box and FreePBX, photo services, and tablets in a network that is
  really separated.
- Appointments were tried with the local calendar of Home Assistant only.
- Spoken sentences exist in English and German. The texts in six other languages are machine translations nobody has checked.
