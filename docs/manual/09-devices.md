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
<!-- pages: /devices/tplink/ · keys: tp-link tplink archer tl-wr tether omada wifi router fleet scan inventory firmware reboot wifi on off guest clients remote manage behind mikrotik remote management access point mode library tplinkrouterc6u -->

[[Infrastructure › TP-Link fleet]] lists the TP-Link routers behind your MikroTiks, and on the box's own network, and
manages them from the box, the way Tether does on the local Wi-Fi.

**Scan.** The box reads every MikroTik's ARP, DHCP and hotspot lists, and its own devices. It picks out the
TP-Links by their MAC maker (TP-Link and Mercusys) and by the names they give themselves in DHCP (*Archer_C6*,
*TL-WR841N*, *TP-LINK_A1B2*). Then it opens each router's own page to see what kind it is and, when the page says,
which model. Nothing is changed on the routers here. It also runs by itself every hour.

**The inventory.** Set the fleet's login once: *admin* and the routers' password. The box then logs in to each
router, reads it and logs out again. It reads the model, the hardware version and the firmware, the WAN and LAN
addresses, which Wi-Fi bands are on, CPU and memory, and who is connected. A router with a different password gets
its own on its page. A router that refuses a password isn't asked again until you change it, so none of them locks
itself. *Firmware across the fleet* shows which routers run older firmware than the newest one in your fleet.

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

If it still doesn't answer, the TP-Link is in **router mode with Remote Management off**. Either switch Remote
Management on (*Advanced › System › Administration*), or put it in **Access Point mode**, which suits a router that
hangs off a MikroTik anyway. A TP-Link waiting on a hotspot's login page needs an IP binding (bypassed).

**Which routers.**
- The box's own login works with Archer routers whose firmware has the newer web page (Archer C6, C80, AX, BE and
  similar).
- **Install the library** (Settings) to cover 200+ TP-Link and Mercusys models: older TL-WR, MR/VR/EX, Deco, RE.
  This adds the open-source *tplinkrouterc6u* (GPLv3), and you then switch it on.
- A TP-Link allows one admin at a time, so the box's login signs out anyone in its page or in Tether for a moment.

**In the terminal.**
- `tplink scan` finds them, `tplink list` lists them, `tplink show NAME` shows one.
- `tplink wifi NAME guest2g off`, `tplink reboot NAME` and `tplink clients NAME` act on one.
- `tplink firmware` shows the firmware spread, and `tplink password` sets the fleet's password (asked, never typed
  on the line).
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

[[System › Monitoring & alerts]] lists alerts — links down, devices down, updates, Shield incidents, printer supplies —
and **Acknowledge all** clears them. Add **alert channels**: **Email**, **Telegram** (bot token and chat id), a
**Webhook** (JSON POST) or an **SMS gateway** URL. For each choose the lowest level to send and a scope: *Everything*,
*System & network only* or *Security team only*. **Test alert** checks a channel.

## CPU, memory and live traffic {#box-health}
<!-- pages: /monitoring/ /monitoring/live/ · keys: cpu memory disk temperature health graphs history live traffic top users bandwidth -->

The dashboard and [[System › Monitoring & alerts]] show the box's CPU, memory, disk and temperature, and each internet
link's delay, loss and throughput, with up to 400 days of history. [[Overview › Live traffic]] shows the traffic now
and the top users. Whether the box slept, froze or stopped suddenly, and why, is in [Box health](help:health-sleep-freeze).
