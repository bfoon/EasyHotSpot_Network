---
title: Community emergency (SOS)
icon: bi-broadcast
summary: A panic button for everyone on your Wi-Fi: one hold alerts every phone with the emergency app, the EHS Talk app, the login page and your staff; voice notes to everyone, deleted after 24 hours.
pages: /panic/
---

The box becomes the alarm of the place it serves — a market, a school, a compound, a camp. Anyone on your Wi-Fi,
also without a voucher, opens the **emergency app** and holds one red button: within seconds every phone with the
app rings with a siren, the EHS Talk app shows it, the Wi-Fi login page shows it, the staff's board shows it and the
admins get an alert. People answer "I'm coming to help", the staff send official alerts and ask "Are you safe?", and
anyone can send a **voice note** that every phone plays — deleted from the box after 24 hours. Nothing needs the
internet: it all goes through the box.

## Turn it on and tell people {#sos-start}
<!-- pages: /panic/ · keys: emergency sos panic button community alarm turn on module poster qr code how people join app link -->

1. [[System › Modules]] › **Community emergency (SOS)** › on.
2. [[Community emergency › Emergency settings]]: check the **emergency numbers** (on a box that counts in dalasi
   they start as The Gambia's 117 police, 116 ambulance, 118 fire — check them with your local stations), add
   **landmarks** people can tap (Main gate, Mosque, School) and the **meeting point**.
3. [[Community emergency › Emergency board]] › **Poster**: print it and put it up. It has a QR code and the address,
   `http://login.hotspot/sos/` (your login page's name). The Wi-Fi login page also gets an **SOS** button.
4. Put the **Android app** on the box ([details](help:sos-android)): [[Community emergency › Emergency settings]] ›
   **Get the newest from GitHub**. The login page, the web app and the poster then offer it too.
5. Ask people to open the app once and tap **Turn on alert sounds**, and to add it to their home screen — or to
   install the Android app, which rings even with the screen off.

## The emergency app on a phone {#sos-app}
<!-- pages: /panic/ · keys: sos app phone hold button siren what is happening where am i location gps landmark cancel mistake emergency numbers meeting point home screen -->

The app shows a big **SOS** button. **Hold it 2 seconds** (the ring fills): the alert goes out at once as "Help
needed". Then, while help is coming, the phone asks **what is happening** (medical, fire, danger, flood, lost person)
and **where** — a landmark, a few words, or the phone's location when it allows it. "**It was a mistake**" cancels it
in the first 15 minutes. Pressing again within 10 minutes adds to the same alert instead of raising another.

When an alert arrives the screen turns red (amber for a warning, blue for information, striped grey for a drill),
the siren sounds, the phone vibrates and reads it aloud. Buttons: **I'm coming to help** for a neighbour's panic,
**I'm safe** / **I need help** for an official alert or a safety check, the numbers to call, and the map for
responders.

> **Note:** The page must be open — on the screen or in the background — to ring. A locked iPhone pauses web
> pages; **Keep the screen on** helps for whoever is on watch. On Android the **EHS SOS app** rings even with the
> screen off ([details](help:sos-android)). People with the EHS Talk app also get every alert in its Support chat.

**The secure address.** Recording voice, the location and notifications need the box's secure address
(`https://…/sos/`, accept the warning once). Without it the app still alerts and listens, and voice notes are recorded
with the phone's own recorder.

## The Android app: alerts with the screen off {#sos-android}
<!-- pages: /panic/settings/ · keys: android app apk download install ehs sos app screen off locked pocket background alerts siren lock screen github release update upload battery notifications -->

The **EHS SOS** app does what the web app does, and keeps listening when the phone is locked in a pocket: the siren
sounds on the alarm volume, the alert shows on the lock screen — full screen where Android allows it — and people
answer **I'm coming**, **I'm safe** or **I need help** straight from the notification. It starts again by itself after
the phone restarts.

**Put it on the box.** [[Community emergency › Emergency settings]] › *The phone app*: **Get the newest from GitHub**
downloads the newest build of the project's “EHS SOS app” workflow and checks its fingerprint (SHA-256) before phones
get it; **Keep the phone app up to date** looks for a newer one once a day and downloads it only when it changed. Or
upload an `.apk` yourself.

**Phones get it from the box**, at `http://login.hotspot/sos/app.apk` — a few seconds on the Wi-Fi, no internet and no
voucher: from the **Get the SOS app** button on the Wi-Fi login page, on the web app (Android phones), on the poster's
second QR code, in TapTap's *Emergency SOS* block ([details](help:sos-taptap)) and on the Emergency board. Android asks
once to allow installing apps from the browser.

The first time, the app asks to show **notifications** and to **run in the background** (Android's battery saver
would otherwise pause it); *Alerts with the screen off* shows anything missing with a **Fix** button, and **Test the
siren** plays it for 3 seconds. [[Community emergency › Phones & responders]] marks phones with the app with an **app** badge.

Terminal: `ehs sos app` (what is on the box), `ehs sos app fetch` (`force` to download again), `ehs sos app remove`.

**When the app says "Not connected to the box"**: update it (app 1.0.1 and later, *Get the newest from GitHub*
above) — a phone without a voucher has no internet on the Wi-Fi, and Android then sent the app over **mobile data**,
where the box is never found; the app now always talks over the Wi-Fi. With an older app, switching mobile data off
once lets it in. On a **MikroTik's Wi-Fi** the app finds the box through the router's login page, so the router must
show the box's portal (live or a copy, below); its customers all arrive as the router, and each phone is still
known on its own. Anywhere else, type the box's address (e.g. `10.5.50.1`) under *Box address* once — the box's
`/sos/` page shows it next to *Get the SOS app*.

**When Connect only spins and comes back** (app 1.0.2 and later): under the button, **What the app tried** lists the
phone's own address and every address the app asked — *no answer*, *name not found on this Wi-Fi*, *refused*, *answers,
but is not the box* (a router's page), or the box's own answer. App 1.0.2 also asks the Wi-Fi itself where things are
(its DHCP server, DNS servers and portal address) and asks every address at once, so it no longer waits on each.

**A MikroTik that routes its customers to the box with their own address** (172.16.x.x — no NAT on its local side,
e.g. a router with its own internet lines and the box on one of its ports): before 22 Dec 2026 the box refused those
phones until they had a voucher (*Connect to the Wi-Fi of this place first*), and its firewall let only the router's
own address in. The box now knows each router's hotspot networks (read from the router every 10 minutes, Watch-only
routers too), lets them reach its portal and the emergency app, and sends its answers back through that router when
the router is on one of the box's networks. A phone the box still doesn't place is told the address the box saw —
tell that address to whoever runs the box.

## On a login page designed in TapTap {#sos-taptap}
<!-- pages: /panic/settings/ · keys: taptap portal studio emergency sos block login page design card floating button slim bar walled garden mikrotik -->

In TapTap's **Portal Studio**, add the **Emergency SOS** block to the login page (or start from the *Safe Community*
design). Choose how it looks — a **card** with the SOS button, the emergency numbers and **Get the SOS app**, a
**slim bar**, or a **floating** SOS button in a corner — and whether an alert that is on shows **across the top of
the page**. The box fills it in itself: the numbers from [[Community emergency › Emergency settings]], the place, the
app, and the live alert within seconds. With the block on the page, the box leaves out its own SOS button, so there
is only one.

**MikroTik routers the box runs** show the SOS when they show the box's portal ([[MikroTik controller › MikroTik routers]] › the router ›
*Customer portal*): **the box's portal, live** — the box adds it like on its own page — or **a copy on the router**,
which asks the box live (the box adds itself to the router's walled garden for that). A router that shows **its own
page** cannot know about the box: [[Community emergency › Emergency settings]] › *MikroTik routers* lists each router
and says whether its customers see the SOS. For a TapTap page put on such a router directly, enter the box's address
in the block (e.g. `http://10.5.50.1`) and add it to the router's walled garden.

**Where no box answers** (a router without one), the block shows the numbers typed in *Numbers to call where no box
answers* — the SOS button then calls the first — or nothing.

## When someone presses SOS {#sos-board}
<!-- pages: /panic/ · keys: emergency board staff coming help is there close false alarm answer voice note responders map gps phone number siren tv screen reception -->

[[Community emergency › Emergency board]] shows each open alert with its siren: what, where, who (and their number
and the exact spot when they shared them), how many phones saw it and who is coming. **Staff coming** tells the phones
help is on its way; **Hold to answer by voice** speaks to everyone; a **note** is for responders. **Help is there**,
then **Close** — or **False alarm**. An alert nobody closes ends by itself after two hours.

**TV screen** shows alerts full screen with the siren, for a reception or guard post; settings give it a private link
that needs no login on the TV.

## Official alerts, “Are you safe?”, drills, all clear {#sos-official}
<!-- pages: /panic/ · keys: official alert warning evacuation flood warning broadcast every phone network are you safe check in roll call drill practice all clear over -->

From the board, **Send to every phone**:

- **Official alert** — emergency, warning or information, about a fire, a flood…, to every phone or one Wi-Fi network:
  "Flood warning: leave the river side. Go to the school on the hill."
- **Are you safe?** — every phone asks with two big buttons; the board counts the answers and lists who needs help.
- **Voice note** — speak to everyone.
- **Drill** — a practice, clearly marked, with a quiet sound; partner sites are not told.
- **All clear** — the emergency is over: every open alert closes.

## Voice notes: to everyone, gone after 24 hours {#sos-voice}
<!-- pages: /panic/ · keys: voice note record hold to talk everyone play aloud deleted 24 hours privacy iphone android mp3 -->

Hold **Hold to talk to everyone** and speak (up to a minute); let go to send. Every phone with the app gets it within
seconds and plays it aloud (each person can switch that off), and the Talk app gets a copy. Every recording is turned
into one small MP3 that all phones play — Android and iPhone record differently.

Exactly **24 hours** after it was sent, the box deletes the note, its file and its copies in the Talk app; it is never
played after that time, even if the cleaning job is late. The exact location people shared is also forgotten after
24 hours; the history of alerts (what, where in words, when) is kept for 30 days.

## Phones and responders {#sos-phones}
<!-- pages: /panic/phones/ · keys: phones responders warden nurse guard exact spot block misuse forget name listening -->

[[Community emergency › Phones & responders]] lists the phones that opened the app. **Make responder** for a warden,
a nurse or a guard: they see the exact spot and the phone number of a panic, and are counted when they come. A phone
that misuses the button can be **blocked**: it still hears alerts but can't raise them. Each phone may raise 3
alerts in 10 minutes.

## Emergency settings {#sos-settings}
<!-- pages: /panic/settings/ · keys: emergency settings who may press anyone voucher scope same network exact spot hold seconds contacts landmarks instructions talk app login page admins partner sites keep history -->

[[Community emergency › Emergency settings]]:

- **Who may press the panic button**: anyone on the Wi-Fi (also without a voucher), or only people with a voucher or
  a login.
- **Who a panic alerts**: every phone on this box, or only phones on the same Wi-Fi network (one box serving a
  market and a school).
- **Who sees the exact spot**: responders and staff, or everyone.
- **Also send to the EHS Talk app**, **Show the SOS button and alerts on the Wi-Fi login page**, **Alert the admins**
  (Monitoring's e-mail, Telegram…).
- **Send panics to partner sites** / **Show the alerts of partner sites here**: boxes paired in [[Boxes together › Partners & branches]]
  share their emergencies, marked with the site they come from.
- **Keep the phone app up to date**: once a day, a newer EHS SOS app from GitHub replaces the one phones download
  ([details](help:sos-android)).

## Reaching people without the app {#sos-reach}
<!-- pages: /panic/ · keys: login page portal banner captive portal designs talk app admins telegram partner boxes reach everyone hotspot -->

- **The Wi-Fi login page** shows the alert at the top for everyone who connects, on the box's own pages and on
  uploaded designs (a TapTap design with the Emergency SOS block shows it its own way: [details](help:sos-taptap));
  phones that read the Captive Portal API also see the app as the network's information.
- **The EHS Talk app**: the Support chat of everyone seen in the last day.
- **The admins** through Monitoring, even far away.
- **Partner sites** when switched on.

Terminal: `ehs sos status`, `ehs sos alert "Fire at the market" "Leave by the north gate"`, `ehs sos warn "…"`,
`ehs sos safe?`, `ehs sos drill`, `ehs sos clear`, `ehs sos close ID`, `ehs sos phones`, `ehs sos voice`,
`ehs sos purge`, `ehs sos app`.
