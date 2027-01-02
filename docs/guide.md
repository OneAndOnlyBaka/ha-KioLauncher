# Guide

- [Setting a tablet up](#setting-a-tablet-up)
- [Encryption](#encryption)
- [Rooms and groups](#rooms-and-groups)
- [Messages](#messages)
- [Announcements](#announcements)
- [Pages](#pages)
- [Quiet times](#quiet-times)
- [Alarms and timers](#alarms-and-timers)
- [Voice](#voice)
- [Intercom and doors](#intercom-and-doors)
- [Telephone](#telephone)
- [Music](#music)
- [Photos for the clock](#photos-for-the-clock)
- [Profiles](#profiles)
- [Backups, a new tablet, removing one](#backups-a-new-tablet-removing-one)
- [When something does not work](#when-something-does-not-work)

What concerns one tablet is set with the gear beside it under **Settings → Devices & services → KioLauncher**. What concerns several is in
the entry **All tablets**, which the first tablet brings along. "The options" below always means that gear. Setting up needs an administrator. Every signed-in user may send messages, show
pages and play music.

In the examples, replace the entity of a tablet with yours. Areas, floors and labels work as targets as well.

## Setting a tablet up

1. At the tablet, touch **Connect with Home Assistant**: on the first screen, later under **Settings → Connection**. It shows an address and a code of
   twelve characters, for ten minutes at most. Once the code is entered you have half an hour for the rest. If it shows two addresses, take the one in the
   same network as Home Assistant. If the tablet asks whether the launcher may reach devices in the local network, allow it.
2. In Home Assistant choose the tablet if it was found, or **Add integration → KioLauncher** and type in the address. Across networks, and with Home
   Assistant in a container without the network of the host, only the second way works, see [Network and firewall](https://github.com/OneAndOnlyBaka/KioLauncher/blob/main/docs/network.md).
3. Enter the code. It proves to both sides who the other one is, and is never sent itself.
4. Name, room and **role**: panel on the wall, on a desk, or alarm clock. The role sets good values to begin with; an alarm clock takes no intercom calls.
   Everything can be changed later.
5. Broker, login and address of Home Assistant. From the second tablet on, broker and addresses are filled in. Login and key are always its own: with a broker in a
   container you add the lines for the new login and start the broker again, for every tablet.
6. Intercom, telephone, music and photos. All of them can be skipped and set up later.

At the end the assistant tries everything from the tablet: broker, Home Assistant and signature. What fails is said in plain words. Then it
switches the setup page on the tablet off, also if you give up halfway.

**Is the tablet connected already?** If it is at the same broker as Home Assistant, it is offered there by itself as soon as it is online, unless discovery
is switched off in the MQTT integration or the tablet has a topic prefix of its own. Then use **Add integration**. There are two ways, and with both entities, names, room and automations stay as they are:

- **With the setup page of the tablet:** enter the code as above and choose **Keep the connections**. Name, room, role, intercom and photos are filled in with what
  the tablet has, and only what you change is changed. If Home Assistant may not change settings there, the assistant asks whether to switch that on.
- **Enter its key:** topic and key are in the settings of the tablet under **Connection → Signed commands**. Say as well whether its connection to the broker is encrypted;
  if not, a note under **Repairs** stays. The key is compared with what the tablet signed last, or the tablet is asked, so a wrong one is noticed before
  anything is stored. Leave the tablet on for this. Its settings stay as they are.
  With a topic prefix of its own, the topic is only that prefix, for example `wall1`.

If you close the window at one of the two, the offer stays and asks for the way again.

You do not want to add a tablet? Choose **Ignore** at the offer.

**The file `custom_templates/kiolauncher.jinja`** is kept up to date by the integration, because the entities over MQTT and your own automations with
`kio_sign` need it. Lines that are not its own stay, and a copy is made before the first change.

## Encryption

The assistant looks whether your broker encrypts. If it does not, choose **Set up encryption**:

- **Mosquitto in a container or elsewhere:** download certificate and key, and copy the lines shown into `mosquitto.conf`, your compose file,
  the password file and the file with the access rights (`acl`), which says who may read and write what. **If you had no such file yet, every other device
  at this broker needs lines there as well**, or it falls silent. Then go on, and the assistant checks again.
- **The app Mosquitto broker** of Home Assistant OS: put the two files into the folder `ssl`, for example with the app Samba share, and enter what is
  shown in the configuration of the app. The login for each tablet is made by the assistant, as a user of Home Assistant without rights to administer; only if the
  broker refuses that, it shows what to add under **Logins**.

The integration shows what to do and never touches your broker. If a certificate comes from somewhere else and nobody vouches for it, you compare
its fingerprint once.

You can go on **without encryption**, after reading what can happen. Then a note under **Repairs** stays, and the next tablet asks anew. The same goes
for a Home Assistant address that begins with `http`: the token, with which the tablet signs in, can then be read in your network. Home Assistant describes how to
[encrypt it](https://www.home-assistant.io/integrations/http/).

## Rooms and groups

The room of a tablet is its area in Home Assistant. Change it at the device and everything follows: messages to the room, "turn on the light"
spoken there, and its name in the intercom.

**Add group** makes a group such as "Upstairs" with its own switches for display, night mode, page and announcements. **All tablets** has the same for
everybody.

In the examples below, `select.kitchen_tablet_page` stands for the choice **Page** of a tablet. Home Assistant may have named yours differently; the
editor for automations offers tablets, rooms and groups to choose.

## Messages

```yaml
action: kiolauncher.send_message
target:
  area_id: kitchen
data:
  title: Front door
  message: Somebody rang the bell.
  cameras:
    - camera.front_door
  buttons:
    - Open
    - Ignore
  wait_for_answer: true
  timeout: "00:02:00"
response_variable: answer
```

`answer.button` is then the button that was touched, in small letters such as `open`, and `answer.tablet` the tablet. Without `wait_for_answer`, another automation can
use the trigger **Message answered**. The first answer counts, and the message goes from all tablets.

- **Only where somebody is** goes by the motion and presence sensors in the room of each tablet. If they see nobody, it goes to all.
- **Phones after** sends it to the phones chosen in the options of **All tablets** if nobody has answered by then, or at once if no tablet can be reached.

**Messages you use again** are written once with **Add message**. There are seven to begin with, such as the washing machine, an open window or a
parcel. Choose an entity and the message comes and goes by itself, as a card or as a line on the clock. Or send it yourself:

```yaml
action: kiolauncher.send_template
data:
  template: Parcel
```

## Announcements

Write into the text field **Announcement** on the device page of **All tablets**, say "tell everybody dinner is ready" at a tablet, or:

```yaml
action: kiolauncher.announce
target:
  entity_id: select.all_tablets_page
data:
  message: Dinner is ready.
  speakers:
    - media_player.bathroom
response_variable: result
```

`result.heard` lists the tablets that played it, `result.not_heard` the others with the reason, such as `quiet` or `offline`. During a call an announcement waits up to a
minute. Home Assistant needs a speech engine for this, such as Piper.
With **Repeat until confirmed** it is repeated until somebody touches OK.

## Pages

Every tablet has the choice **Page** with the clock, the tiles and the views of your dashboards by name. It also shows what is open.

```yaml
action: kiolauncher.show_page
target:
  entity_id: select.kitchen_tablet_page
data:
  page: "Home: Cameras"
  duration: "00:02:00"
```

Write the page as the choice **Page** shows it: the name of the dashboard, a colon, and the name of the view. After the two minutes the tablet goes back, unless somebody has gone on to something else. Only views on the server of the dashboard set at the
tablet can be shown.

## Quiet times

Under **Messages and announcements** in the options of a tablet: between two times, while something such as a schedule is on, or always. Messages
then wait or come without switching the display on, and announcements are left out. **Urgent** ones come through. Alarms and timers always ring.

## Calendar

Appointments come from the calendars you have in Home Assistant. Which ones a tablet has is chosen under **Calendar** in its options; the choice appears as
soon as Home Assistant has a calendar. **Everybody in front of the tablet can read them, also while it is locked.**

- **On the clock:** up to three appointments, such as "Today 15:00 Dentist", for as many days ahead as you like. They go when they are over. They share the
  clock with everything else Home Assistant writes there, which has three lines in all; alarms and warnings come first.
- **Reminders:** a card, an announcement or both, some time before. For all-day ones, such as the waste collection, at a time on the day before. Each comes
  once, and again if the appointment is moved or gets another title; the card goes if the appointment is deleted. Of each calendar at most three come at once and
  twelve in an hour, important ones first, so that a calendar of somebody else cannot fill the tablet. [Quiet times](#quiet-times) count: a card then waits until ten minutes after the beginning at most, an
  announcement is left out.
- **By voice:** "what's on my calendar tomorrow", "add dentist to my calendar tomorrow at 3 pm". See [Voice](#voice).

**Which appointments count** you decide by what they have in common:

| Setting | What it does |
|---|---|
| **Kind** | All, only those with a time of day, or only all-day ones |
| **Only with one of these words** | The others are left out on the clock and in reminders |
| **Important with one of these words** | They always count, are coloured on the clock, and others make room for them. You can be reminded of these only |
| **Never with one of these words** | For what is private: not shown, not spoken, and not told when somebody asks |

If an appointment is in two of the calendars, a word in one of them counts for both. A word is looked for in the title, the place and the description, in small or capital letters, also within longer words: `dent` finds "Dentist" and "Accident". So a mark of
your own works in every calendar: write `#tablet` into the description of an appointment, and choose it here.

With **Show what they are** off, the tablet shows and says only the day and the time.

Calendars are read every ten minutes, and within a minute after Home Assistant has looked at one. An appointment made elsewhere, such as on your phone, takes as long
as its calendar needs to get it, often a quarter of an hour. If one of two calendars cannot be read after a start of Home Assistant, the words in it do not count yet.

## Alarms and timers

Every tablet has its own alarms. With **Share an alarm** you choose one and the tablets it is for: changed on one, it changes on all. You decide whether
ending it on one tablet ends it everywhere. Each tablet rings by itself, also without a network. If a tablet was away, it catches up
later; the last change counts.

Timers can be shown on other tablets too, under **Timers** in the options of a tablet.

Alarms can be made and changed from here only if **Allow Home Assistant to change settings** is on at the tablet. The assistant switches it on.

```yaml
action: kiolauncher.set_alarm
target:
  entity_id: select.bedroom_tablet_page
data:
  name: Work
  time: "06:45"
  days: [mon, tue, wed, thu, fri]
```

`kiolauncher.set_vacation` keeps repeating alarms of several tablets silent from a first to a last day.

## Voice

Everything you say goes to the voice assistant of Home Assistant: it recognises the words, acts and answers. The tablet tells it which
one it is. So "turn on the light" means its own room, and a spoken timer runs on the tablet that heard it. These sentences come with
the integration, in English and German:

| Say | What happens |
|---|---|
| "wake me tomorrow at half past seven", "set an alarm for weekdays at 6:15", "wake me in 20 minutes" | Sets an alarm: once, for a day of the week, or for several days again and again |
| "what alarms are set", "cancel my 7 am alarm", "cancel all alarms" | An alarm made by voice is deleted, one made at the tablet only switched off. "Cancel my alarm for tomorrow" leaves the other days of a repeating one as they are |
| "turn on the work alarm", "switch my alarm called work off", "turn on my alarm for 7" | Switches an alarm by the name it has at the tablet, or by its time. It is never deleted that way. While that very alarm rings, "off" only silences it. If there is none at that time, "on" sets one |
| "stop", "alarm off", "snooze", "ten more minutes" | For the alarm or timer that rings. While nothing rings, "stop" is for the music |
| "turn off the display", "make the screen brighter", "screen to 50 percent", "turn on night mode" | The tablet itself. "Turn off the display in the kitchen" is for another one |
| "cancel the timer", "cancel all timers" | The timers of this tablet, also those started by hand |
| "play music", "play the radio", "what's playing" | Goes on, or begins with the first favourite in Music Assistant |
| "what's on my calendar today", "do I have any appointments on Friday", "what's planned next week", "when is my next appointment" | The [calendars](#calendar) of this tablet, except for what is never to be told. Only and kind are for the clock and reminders |
| "add dentist to my calendar tomorrow at 3 pm", "create an appointment with Anna on Monday from 9 to 10 am" | Goes into the calendar chosen for new appointments. It lasts an hour unless you say how long, and the whole day without a time. Three o'clock without more is in the afternoon. The answer says what was entered |
| "make the light brighter", "dim the kitchen lights a bit", "make the floor lamp 30 percent darker" | The lamps of this room that are on, or the lamp or room you name. If none is on, "brighter" switches them on, but never those of the whole house. 20 percent at a time, 10 for "a bit". Darker never means off |
| "what's the weather tomorrow", "will it rain at the weekend", "how cold will it be tonight" | The forecast of a weather service in Home Assistant, for a day, a part of it or several days. It has to be exposed, see below. Other places are not known |
| "what's on my shopping list", "read the garden list", "what do we need to buy" | What is not ticked off, ten things at most. For other lists say their name |
| "sleep timer 30 minutes" | Music and films stop then |
| "go home", "show the cameras in the kitchen" | The tiles, or a view of your dashboards by its name, here or in another room |
| "tell everybody dinner is ready" | An announcement everywhere but here |

Switching lights, blinds, heating, volume, timers, the weather of now and adding to the shopping list are understood by Home Assistant itself. What nobody
answers without an AI agent: sums and general questions. Add such an agent to the same voice assistant for those, and switch on
**Prefer handling commands locally** there. The sentences above work with it, too, and are answered by the integration and not by the agent, even if it has to say that
it does not know that lamp or list.

- **Weather has to be exposed first:** Home Assistant does not do that by itself. Open **Settings → Voice assistants → Expose** and add your weather
  service. Lamps and lists are exposed unless you have changed that; only what is exposed can be dimmed or read out.
- **A part of a day** needs a service that forecasts by the hour. Otherwise you hear the whole day, and the answer says so.
- **Expose one weather service only.** Of several, one answers without saying which.
- **Displays and alarms are not lights and switches for the voice assistant**, or "turn off the lights" would leave the tablets dark. You can expose
  them again under **Settings → Voice assistants → Expose**. If a tablet was in use before you added it here and they were exposed, a note under
  **Settings → Repairs** says once which ones were taken away.
- **If it often mishears you**, take a larger speech model. In a test with a computer voice and 25 German sentences, Whisper `base` led to the right
  result for 15 and `small` for 20. Of 14 sentences about
  appointments `base` led to the right one for 8, of 12 about light, weather and lists for 9 once its most frequent mistakes in these very sentences were accepted. Appointments: questions mostly worked, entering less often, so listen to the answer. Nobody has tried the sentences with a real voice across a room yet.
- Repeating appointments cannot be entered by voice, and none can be changed or deleted. Do that in the calendar.
- While an alarm rings the tablet does not listen for its wake word: start the assistant by its button, or touch the alarm.

Under **Voice assistant** in the options you choose who answers, when the tablet waits for its wake word and whether it listens while locked. The
microphone has to be allowed at the tablet.

## Intercom and doors

Tablets with the intercom switched on find each other under **Call**. In the options of each you choose whom it can call, when others can call it
and when doors ring there: always, never, between two times, or while something is on. A tablet that cannot be reached is not offered.

**Add door:** name, camera, more cameras, up to four buttons, and the tablets. The assistant says whether the camera has sound and can be spoken with.
If not, **Two-way audio** under **Settings → System → Labs** is often what is missing. Then import the blueprint **Doorbell** from the
[README](../README.md#blueprints) and choose your bell and the door. The buttons have their names from the door, "Open" for instance; what each of them does is chosen
in the blueprint. The button **Ring for a try** at the door tries it. Doors ring only at tablets with the intercom switched on; the role "alarm clock" leaves it off.

With a lock or contact chosen, the tablet says after the first button whether the door has really opened.

The microphone of a tablet opens only when somebody touches it. Nothing in Home Assistant can answer a call.

## Telephone

With the app KioLauncher Phone the assistant also sets up the account at your telephone system: server, name, password, encryption, and up to six doors with
their buttons and key codes. Everything goes straight to the tablet; Home Assistant does not keep the password or the codes.

- Every tablet needs an account of its own at the telephone system.
- The key codes that open your door are in the settings of the door station.
- If nobody answers, a ring group or call forwarding of the telephone system helps.
- **Add telephone** and the option **Telephone directory** give every tablet the same list of numbers. The tablet shows new ones first, and
  somebody there accepts them.
- If one of the numbers of a **door** calls, its cameras appear beside the call.

Calls by telephone do not keep to the times of the intercom: they come straight from the telephone system.

**Asterisk and FreePBX:** use an account (PJSIP) with a password per tablet, transport TLS, and `media_encryption=sdes` for encrypted sound.
**FRITZ!Box:** make an IP telephone per tablet under Telephony → Telephony Devices. Only Asterisk was tried.

## Music

Install Squeezelite on the tablet, enter the address of Music Assistant and the name of the tablet there, and start it. The assistant finds the new
player. Every tablet then has the choice **Music** with your stations and playlists, favourites first.

If Home Assistant no longer knows the player, a note under **Settings → Repairs** says so, and alarms with music ring with their tone. Choose
another one in the options of the tablet under **Music**, or at the tablet under Settings → Voice and sound → "Music player of this tablet in Home
Assistant". Empty that field if the tablet is to have none. The options for music, photos and backups need "Allow Home Assistant to change
settings" at the tablet (Settings → Connection), and say so if it is off.

```yaml
action: kiolauncher.play_music
target:
  entity_id:
    - select.kitchen_tablet_page
    - select.bedroom_tablet_page
data:
  music: Morning
  volume: 30
```

The action **Fetch music** takes what plays on one tablet along to another. An alarm can wake with music on several tablets; if none comes, the tone rings.

## Photos for the clock

**Add album**, choose the tablets, or all of them, and where the photos are: a folder you upload to in the browser (Home Assistant allows
20 MB a picture), other folders and network drives, or albums of services among your media. New and deleted photos follow within ten minutes.

- Home Assistant may only show folders it was allowed to, `media_dirs` in `configuration.yaml`. The assistant says what to add.
- Photos in a folder are never moved or deleted.
- They are seen **while the tablet is locked** as well.

Photo services have not been tried.

## Profiles

Set one tablet up as you like it, then **Add profile**: choose what belongs to it, such as tiles, colours, clock, night or display, and who gets it. A
tablet can keep parts for itself. What somebody changes at a tablet later stays and is shown as a difference; **Apply profiles** brings the look back.

## Backups, a new tablet, removing one

- **Backups** of look, tiles and alarms are made once a day if something changed, the last ten times. **Put a backup back** is in the options of the
  tablet. There are no passwords, keys, numbers, codes or photos in them.
- **A new tablet for a broken one:** connect it as usual and choose **It replaces another one**. Name, room, entities and alarms stay, so your
  automations go on working. The old key and the token made by the assistant stop working. Switch the old tablet off first.
- **Removing:** choose **Delete** in the menu with the three dots beside the tablet. A note under **Repairs** asks whether to delete the key, the user and its entities as well; switch the tablet off first, or it announces itself again. If you keep them, the tablet goes on working over MQTT alone.
  A login you entered at the broker by hand has to be deleted there by hand.

## When something does not work

Look under **Settings → System → Repairs** first. The sensor **Condition** of each tablet says in a word what is the matter.

| What you see | What to check |
|---|---|
| The assistant does not reach the tablet | Is the page still on? It goes off after ten minutes. A firewall needs to let Home Assistant reach the tablet at TCP 8765 |
| The code is refused | It is new every time the page is switched on. After five wrong ones the page goes off |
| The tablet does not reach the broker | The address must work from the tablet. Names such as `core-mosquitto` or that of a container do not |
| "The clock is wrong" | Signatures need the right time. Let the tablet reach a time server |
| A display cannot be switched off | The launcher's accessibility service is off; Android sometimes does that by itself. Switch it on in the settings of Android. A note under **Repairs** names the tablet |
| The intercom rings twice | The old blueprint still runs beside the integration. Switch its automation off |
| A camera has no sound | It has no WebRTC in Home Assistant, or **Two-way audio** is off |
