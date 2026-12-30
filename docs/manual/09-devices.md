---
title: Devices, maps & alerts
icon: bi-router
summary: Find your routers, access points and radios, map them, watch them, back up their settings and get alerts.
pages: /devices/ /monitoring/
---

Beyond the hotspot, the box keeps an eye on your whole network: every access point, switch, radio link and camera,
where they are and whether they answer.

## Find your devices (discovery) {#discovery}
<!-- pages: /devices/discover/ · keys: discovery scan find devices arp mndp lldp sweep ping access points radios switches cameras add -->

The box finds devices by itself from the address table, **MikroTik neighbour announcements**, **LLDP**, ping sweeps
and the maker's name in each MAC address. Routers, access points, switches, radios and cameras are added; phones are
skipped. [[Infrastructure › Discovery]] shows what it found; **Run now** or **Sweep** a range to look again.
Terminal: `ehs device scan 10.10.0.0/24`.

## Your TP-Link routers: find, inventory, manage {#tplink-fleet}
<!-- pages: /devices/tplink/ · keys: tp-link tplink archer tl-wr tether omada wifi router fleet scan inventory firmware reboot wifi on off guest clients remote manage behind mikrotik remote management access point mode library tplinkrouterc6u locked lockout exceeded max attempts wrong password unlock same address 192.168.0.1 duplicate ip conflict access point dhcp -->

[[Infrastructure › TP-Link fleet]] lists the TP-Link routers behind your MikroTiks, and on the box's own network, and
manages them from the box, the way Tether does on the local Wi-Fi.

**Scan.** The box reads every MikroTik's ARP, DHCP and hotspot lists, and its own devices. It picks out the
TP-Links by their MAC maker (TP-Link and Mercusys) and by the names they give themselves in DHCP (*Archer_C6*,
*TL-WR841N*, *TP-LINK_A1B2*). Then it opens each router's own page to see what kind it is and, when the page says,
which model. Nothing is changed on the routers here. It also runs by itself every hour.

**The inventory.** Set the fleet's login once: *admin* and the routers' **local** password (not a TP-Link ID). The
box then logs in to each router, reads it and logs out again. It reads the model, the hardware version and the
firmware, the WAN and LAN addresses, which Wi-Fi bands are on, CPU and memory, and who is connected. A router with a
different password gets its own on its page. *Firmware across the fleet* shows which routers run older firmware than
the newest one in your fleet.

**The box never locks a router.** A TP-Link counts wrong passwords (ten on most Archers), from its page, Tether and
the box alike, and then locks its login for a while. So the box:
- sends a password a router refused **never again**: not from the schedule, a scan, a button or a rule. It tries a
  new one by itself once you change it, on the router's page or in Settings;
- leaves a **locked** router alone until the time it gave (two hours when it gave none);
- logs in **once** for each job (an order and its read-back included), and never tries a second login after a
  refusal;
- leaves a router's **last tries** to you, and stops after three failed logins in an hour.

The router's page says what happened: *It refused this login* (with the tries it has left) or *Its login is
locked*. To unlock a locked one now, pull its power for ten seconds, wait a minute and press **It was restarted**:
the box tries once. Check the password first by logging in on the router's own page. *Try this password once more*
sends a refused one again, once, when you know it is right.

**Manage.**
- On one router's page: *Read it again*, *Restart*, switch each Wi-Fi band on or off (2.4 GHz, 5 GHz, guest),
  and see who is connected.
- With the routers ticked in the list: restart them, read them, or switch a band on or off on all of them.
- Name them and give them tags (*shop*, *outdoor*) to find them. A router that is gone for 10 minutes sends an
  alert.
- **Open its page** opens the router's own page for everything else (the Wi-Fi name and password, channels,
  parental controls).

**Behind a MikroTik.** When the box can't open a router's page, press **Reach it through TapTap K** (the MikroTik
in front of it):
- The box adds a forward on the MikroTik. It works only for the box, and for your computer for an hour after you
  open the page.
- The rules carry *EHS TP-Link* in their comment and show in the router footprint.
- *Stop reaching it* removes them.

**Several TP-Links at one address.** Many TP-Links keep their factory address, *192.168.0.1*, so several of them
can show the same address in the list. The box can't tell which one answers there, so it **logs in to none of
them**. A login would reach whichever one answered, and every row's try would count against that router's lock. The
exception is when the box's own ARP shows exactly which one is next door. That one is reached and the others are
not. After every login the box also checks the router's own MAC: if a different router answered, nothing is saved.
To manage them all, give each one its own address:
- **Access Point mode** (*Operation Mode › Access Point*), with its address from the MikroTik (*Dynamic IP*). This
  suits a TP-Link behind a MikroTik.
- Or **router mode with the MikroTik cable in the blue WAN port**, and Remote Management on.
- A TP-Link in router mode with the MikroTik cable in a yellow **LAN** port bridges its own network, and its own
  DHCP, into the hotspot. Customers can then get a 192.168.0.x address from it instead of from the MikroTik.

If it still doesn't answer, the TP-Link is in **router mode with Remote Management off**. Either switch Remote
Management on (*Advanced › System › Administration*), or put it in **Access Point mode**, which suits a router that
hangs off a MikroTik anyway. A TP-Link waiting on a hotspot's login page needs an IP binding (bypassed).

**Which routers.**
- The box's own login works with Archer routers whose firmware has the newer web page (Archer C6, C80, AX, BE and
  similar).
- **Install the library** (Settings) to cover 200+ TP-Link and Mercusys models: older TL-WR, MR/VR/EX, Deco, RE.
  This adds the open-source *tplinkrouterc6u* (GPLv3), and you then switch it on.
- With the library the box first reads which login a router uses from what it hands out to anyone, with no password,
  then logs in that one way. Classic Archers (AC1200 / C6 / A6) hand out a key the library can't place alone; the
  box then reads their password key itself (no password sent) and uses the classic login. When neither can tell,
  it asks you (*Login kind* on the router's page: *TplinkRouter* for most Archers, *TplinkRouterV1_11* for newer
  firmware) rather than guessing.
- A TP-Link allows one admin at a time, so the box's login signs out anyone in its page or in Tether for a moment.

**In the terminal.**
- `tplink scan` finds them, `tplink list` lists them, `tplink show NAME` shows one.
- `tplink wifi NAME guest2g off`, `tplink reboot NAME` and `tplink clients NAME` act on one.
- `tplink firmware` shows the firmware spread, and `tplink password` sets the fleet's password (asked, never typed
  on the line).
- `tplink show NAME` has a *login guard* line. `tplink unlock NAME` is *It was restarted*, `tplink refresh NAME
  --force` is *Try this password once more*, and `tplink kind NAME TplinkRouter` picks the library's login.
- With questions:
  - `tplink list where clients > 20 sort clients desc`
  - `tplink list where firmware !~ 1.3 | reboot`
  - `every day at 04:00 tplink list where tags ~ shop | reboot`

## Devices and their health {#devices}
<!-- pages: /devices/ · keys: devices list ping uptime latency down up add device edit open web interface -->

[[Infrastructure › Devices]] lists every device with whether it answers, its uptime % and latency. Open one to see its
graphs and events, **Ping** it, **Open** its own web page, or **Edit** its name, type, site and login. **Add** puts in
a device by hand. Every device is pinged every minute, and you get an alert when one goes down or comes back.

## The topology map {#topology}
<!-- pages: /devices/topology/ · keys: topology map diagram links chain radios drag layout connect suggest chain -->

[[Infrastructure › Topology map]] draws your network: drag devices where you want them (the layout is saved), zoom,
and see links live — green up, red down — with styles for wireless, fibre and VPN links. Use *connect mode* to join two
devices with two clicks. **Suggest chain** works out the order of radios that are daisy-chained from their delay per
hop; **Apply selected** keeps the links you agree with. Terminal: `ehs topology` draws it as text.

## The site map and sites {#site-map}
<!-- pages: /devices/map/ /devices/sites/ · keys: site map openstreetmap location towers sites places -->

[[Infrastructure › Sites]] names your places (head office, tower 2…). [[Infrastructure › Site map]] shows them on
a street map (OpenStreetMap), satellite or topographic map; click to place a device. The box fetches the map tiles
itself — no API key — and keeps them, so the page works even when your browser has no internet of its own, and places
you have looked at before still show when the box's internet is down.

## Save your routers' settings every night {#config-backups}
<!-- pages: /devices/backups/ · keys: config backup mikrotik openwrt ubiquiti cisco ssh nightly diff changes download -->

Give a device its SSH login (on its **Edit** page) and the box saves its configuration every night — MikroTik,
OpenWrt, Ubiquiti and Cisco — and shows **what changed** since the last copy. [[Infrastructure › Config backups]] lists
them; **Download** one, or press **Backup config** on a device to take one now.

## Alerts: email, Telegram, webhook, SMS {#alerts}
<!-- pages: /monitoring/ · keys: alerts notifications telegram email sms webhook channel security team acknowledge test alert -->

[[System › Monitoring & alerts]] shows the last hour, day, week or month as a night sky. The hills are the people
online, the ridge behind them is the traffic coming in, a **lantern** is an alert nobody has looked at, and rain is an
internet line that was down. The lines and charts below share the same time: point anywhere and they all show that
moment. **Replay** walks through the whole time in a quarter of a minute.

Under it are the alerts in words: links down, devices down, updates, Shield incidents, printer supplies. The same alert
again and again is one line with a count. **Open** goes to the page it is about. **Seen** puts it away, with **Undo** for
a few seconds; **Mark all as seen** clears the list. Old ones are under **Seen before**.

Add **alert channels**: **Email**, **Telegram** (bot token and chat id), a
**Webhook** (JSON POST) or an **SMS gateway** URL. For each choose the lowest level to send and a scope: *Everything*,
*System & network only* or *Security team only*. **Test alert** checks a channel.

To choose per service who hears what, by email, WhatsApp or text message, use [Notifications](help:notifications).

## Easy's workbench: charts, maps, deep analysis, replay {#workbench}
<!-- pages: /explore/ · keys: workbench chart graph map network nodes topology history replay play deep analysis spike process program cpu processor memory who uses busy slow files disk space heatmap board -->

Open [[Overview › Easy's workbench]] and write what you want to see, or ask Easy for it on any page.

| You write | You get |
|---|---|
| *What used the processor?* | The programs, racing over time, and the busiest moments |
| *What happened at 14:05?* | Everything at that minute |
| *Processor and memory, last 7 days* | Charts. Also traffic, answer time, people, sales, temperature |
| *Play the network of the last 24 hours* | The network as points, with traffic running and what was down |
| *Map of my devices* | Your sites on a map |
| *Busiest hours* | The usual week, hour by hour |
| *Largest files*, *find file budget* | Files, with details and links |
| *What fills the disk?* | The disk as squares. Click one to look inside |
| *Deep analysis of the box* (or of a router, a device, an internet line, TapTap) | Every check, a score, what to do first and where |

**Play.** The bar at the bottom moves every view together. Press Play, pull the handle, or choose another speed. Small marks on it are alerts.
Drag over a chart to look closer. **Add** puts another view under what is there. **Keep** saves them as a board, for you or for everyone.
The arrow on a view saves its numbers (CSV) or its picture.

**Deep analysis only looks.** It changes nothing on the box or on a router. A router must let the box in ([MikroTik](help:mikrotik-add)), or those checks are left out and it says so.

**What the box keeps.** Programs every half minute for two days, then one line an hour for 400 days; busy moments for 90 days. It keeps names, never command lines.

**Files.** In the file server you see only what you may open. On the box's own disk only administrators can look: names, sizes and dates,
not what is inside. Places only root may read show as one square.

## CPU, memory and live traffic {#box-health}
<!-- pages: /monitoring/ /monitoring/live/ · keys: cpu memory disk temperature health graphs history live traffic top users bandwidth -->

The dashboard and [[System › Monitoring & alerts]] show the box's CPU, memory, disk and temperature, and each internet
link's delay, loss and throughput, with up to 400 days of history. [[Overview › Live traffic]] shows the traffic now
and the top users. Whether the box slept, froze or stopped suddenly, and why, is in [Box health](help:health-sleep-freeze).
