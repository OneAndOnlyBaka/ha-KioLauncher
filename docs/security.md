# Security and privacy

## How it is protected

- **Pairing:** the code from the tablet proves to both sides who the other one is, and that nobody sits between them. It is never sent, and
  after five wrong tries the page on the tablet goes off.
- **Signatures:** every command is signed with a key only this tablet and Home Assistant have. The integration acts only on what the
  tablet signed, just now and once.
- **Encryption** is the default for the broker and Home Assistant. Every exception is confirmed in words and stays under Repairs.
- **Touch only:** no command answers a call, opens a microphone or hands a call on.
- **Accounts:** each tablet gets a user without administrator rights and a login at the broker for its own topics only.
  With the app Mosquitto broker of Home Assistant OS that user is the login at the broker as well, and the app lets every login read and write all topics.
  Commands to the tablets are protected by their signatures there; what other devices say at this broker is not.
  After a tablet was lost, delete it with its user and **start the app again**: a connection that is open already may go on otherwise.

## What is stored in Home Assistant

| What | Where |
|---|---|
| The signing key of each tablet | In the entry of the tablet and in `custom_templates/kiolauncher.jinja` |
| Names, rooms, doors, telephone numbers, messages, albums | In the entries |
| Look, tiles and alarms of each tablet, the last ten times | In `.storage` |
| Calendars of each tablet, and the words by which appointments count | In its entry |
| Which tablets have appointments on the clock, and of which was reminded until a day after them: hashes with the key of the tablet, no titles | In `.storage` |
| When a tablet was last heard of, and which signed reports were used | In `.storage` |

**Not stored:** the password at the broker, the access token, the telephone account and the codes of doors. They go straight to the tablet. Of a user that is the login at the
Mosquitto app as well, Home Assistant keeps the password as a hash, as it does for everybody.

Everything of this is in the backups of Home Assistant as well. Keep those safe: **whoever has the keys can command the tablets.**

## Who learns what

- Nothing is sent to the developer.
- Once a day the integration asks GitHub for the latest version of the launcher. This can be switched off in the options of **All tablets**.
- Messages to your phones go through the Home Assistant app, and with it through the push services of Google or Apple.
- The report for help contains no keys, tokens, addresses, names, numbers or texts, and of the calendars only how many were chosen.

## What to know

- **Every signed-in user of Home Assistant** can send messages, speak, show pages and play music on the tablets, and ring at doors. By talking or writing to
  the voice assistant they can also set, hear, switch and cancel alarms, switch displays and night mode, and dim or switch on
  the lamps and hear the lists exposed to it, also at a locked tablet if it listens while locked. Home Assistant exposes lamps and to-do
  lists by itself: take a private list back under **Settings → Voice assistants → Expose**. Only administrators can set up.
- **Administrators and other integrations** can read the keys. That is the same as with every password in Home Assistant.
- **Without encryption**, anybody in your network can read the broker's password, or with an `http` address the token, and with it use Home Assistant.
- **Who may write to the discovery topics** of Home Assistant at the broker can have a command signed through an entity of their own. Give
  every device at the broker only its own topics. The lines the assistant shows do that for the tablets.
- **Who may write to `kiolauncher/` at the broker** can have tablets offered that do not exist, ten at most. Nothing is stored before you go on with one of
  them, and that takes its code or its key. Ignore what you do not know. While ten are open no other tablet is offered; add it with **Add integration** then.
  They can also leave a message that makes a right key look wrong while the tablet is off. Switch it on and try again: then the tablet itself is asked.
  And for a tablet added by its key, they can keep the note about an `http` address of Home Assistant away, because the tablet reports that address unsigned.
  If that tablet has a topic prefix of its own, they can also have it taken for another one, because which tablet it is comes from what it announces unsigned.
  Its key is checked all the same, and no command goes to another tablet.
- **Battery and alarm time** in the blueprints "Charge gently" and "Light before the alarm" are not signed. Somebody with a login for the topics of that
  tablet could switch the socket or the lamp at the wrong time.
- **Appointments** of the calendars chosen for a tablet can be read and heard by everybody in front of it, also while it is locked. Whoever may speak to it, and
  every signed-in user of Home Assistant, can ask for all of them, and enter new ones if a calendar is chosen for that. Keep private ones away with a word under
  **Never**, or show only the time.
- **On their way to the tablet** titles and places pass the broker, where whoever may read the topics of that tablet can read them: with the app Mosquitto
  broker of Home Assistant OS that is every login, those of the other tablets too. What is spoken goes to the speech engine you chose, which may be a service
  on the internet. Home Assistant itself keeps what was entered by voice in its history for some days, as it does for every action, and
  writes everything it sends to the broker into its log while debug logging is on for `homeassistant.components.mqtt`.
- **Photos** are seen on locked tablets.

Found a problem? Please [report it privately](https://github.com/OneAndOnlyBaka/ha-KioLauncher/security/advisories/new).
