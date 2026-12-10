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
