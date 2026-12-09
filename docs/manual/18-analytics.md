---
title: Traffic analytics
icon: bi-graph-up-arrow
summary: Charts, maps and a live threat map of the traffic through the box — and how to turn them on or off.
pages: /analytics/
---

Traffic analytics shows where your customers' traffic goes and who attacks the box: charts over time, the busiest
devices and services, a world map with the traffic flowing out to each country, and a threat map with attacks
arriving live. Everything is measured and drawn **on the box**. No address is looked up on the internet, and no
number leaves the box.

## Turn traffic analytics on or off {#analytics-on}
<!-- pages: /system/modules/ /analytics/settings/ · keys: analytics enable disable activate deactivate turn on off traffic analysis charts maps module -->

The feature is **off** until you turn it on:

1. Open [[System › Modules]] and switch on **Traffic analytics**. A new group, *Traffic analytics*, appears in the
   sidebar.
2. Wait a minute. The box reads its connection tracking once a minute, so the first numbers show up a minute or two
   later.

To turn it off again, switch it off in the same place, or use **Turn Traffic analytics off** at the top of
[[Traffic analytics › Analytics settings]]. While it is off, nothing is measured and the pages are hidden. The numbers
collected so far are kept, so turning it back on carries on where it stopped. To delete them, use
**Delete all numbers** on the settings page.

Terminal: `ehs module on analytics` / `ehs module off analytics`.

> **Note:** Measuring the box's own traffic needs the updated agent, which an update restarts for you. On a box
> updated by hand, run `systemctl restart ehs-agent` once.

## The overview: traffic at a glance {#analytics-overview}
<!-- pages: /analytics/ · keys: traffic analytics overview dashboard charts graphs bandwidth usage top devices services countries busiest hours peak -->

[[Traffic analytics › Overview]] answers "who used the internet, for what, and where did it go?" for the period you
pick at the top right (**1h**, **6h**, **24h**, **7d**, **30d** or **90d**):

- **The tiles:** total traffic (download ↓ and upload ↑), the peak speed and when it happened, how many devices and
  countries, the connections opened, and **knocks**, which are connection attempts from the internet to the box.
- **Traffic over time:** download, upload and, for MikroTik routers, traffic whose direction a router doesn't report.
  Point at the chart to read any moment.
- **What stands out:** short findings in plain words. Examples: a single device using a third of everything, uploads
  that are unusually high, or more or less traffic than the period before.
- **Services:** web, video, calls, chat, DNS and the rest, from the port each connection used.
- **Top devices** and **Where it goes:** click any row to explore it.
- **Who → what → where:** the ribbons connect each device to the services it used, and each service to the countries
  that traffic went to.
- **Busy hours:** the average traffic for each weekday and hour over the last four weeks. Use it to plan maintenance,
  or to see when you need more bandwidth.

With more than one source, for example the box and a MikroTik router, the **Everything** menu at the top shows each
one on its own.

## The world map {#analytics-map}
<!-- pages: /analytics/map/ · keys: world map countries geo location where traffic goes flow lines arcs internet addresses knocks map -->

[[Traffic analytics › World map]] colours each country by how much traffic went there, and draws a line from your site
to each one. The lines animate the traffic flowing out. Point at a country for its numbers.

**Who knocks on the door** switches the map to the other direction: the countries that tried to connect *to* the
box (scanners, login attempts and the like). Most of these are harmless background noise of the internet. The
firewall drops them.

Below the map: every country with its share, and the busiest internet addresses.

> **Tip:** The lines start at your site's position, taken from the box's time zone. If that's far off, enter your
> latitude and longitude in [[Traffic analytics › Analytics settings]].

Countries come from an offline table on the box (NRO data via ip-location-db, CC BY 4.0). The map is from Natural
Earth. Both are updated with the box.

## The threat map {#analytics-threats}
<!-- pages: /analytics/threats/ · keys: threat map attacks live attackers security world map ids intrusion blocked severity ports scans brute force -->

[[Traffic analytics › Threat map]] puts the box's security events on the world: each country that attacked is coloured
by its worst event, and lines run from the attackers to your site. New attacks fly in **live**, and the feed at the
right lists them as they happen.

Below the map:

- **Tiles:** attack events, attackers, countries, how many addresses are **blocked now**, and the critical and high
  events.
- **Attacks over time:** stacked by severity (critical, high, medium, low).
- **What kind:** port scans, brute force, exploits, malware and so on.
- **Top attackers:** click an address to see its events in the [[Shield › Security log]]. **blocked** means the box is
  dropping it right now.
- **Targeted ports:** what they were after, for example SSH (22), Winbox (8291) or remote desktop (3389).
- **Devices inside that misbehaved:** customers' devices that set off an alarm, such as a phone with adware, or a
  laptop scanning the network.

Choose the period at the top: 1 hour up to 30 days. The map counts real attacks only. Lab drills and notes such as
"admin signed in" are left out.

## Explore and download the numbers {#analytics-explore}
<!-- pages: /analytics/explore/ · keys: explore drill down table csv export download devices services countries addresses ports protocols -->

[[Traffic analytics › Explorer]] lists everything for one dimension: **Devices**, **Services**, **Countries**,
**Internet addresses**, **Protocols**, and the knocks by country, address and port. Up to 200 rows are shown, with
download and upload, share and connections.

Click a row to see it over time and to drill down. For a device you see the services it used. For a service, where it
went. For a country, which services went there.

**CSV** downloads the list as shown, for a spreadsheet or a report.

## Analytics settings and privacy {#analytics-settings}
<!-- pages: /analytics/settings/ · keys: analytics settings privacy hide devices anonymous keep history days delete numbers routers mikrotik location -->

In [[Traffic analytics › Analytics settings]]:

- **Measure this box's own traffic:** the devices going through the box, from its connection tracking. It costs one
  short read a minute.
- **Include MikroTik routers:** routers with *Traffic Flow* on (see [See the router's traffic](help:mikrotik-traffic)) are
  counted too, each as its own source. Routers report bytes per device, address and service, but not the direction.
- **Hide who is who:** devices show as *Device 1, 2…* and addresses are cut short. Use it when the screen is on a wall
  or shared with others.
- **Latitude and longitude:** where the map lines start.
- **Keep hourly history:** 7 to 400 days (90 by default). Minutes are kept for 6 hours, then summed into hours.

Only an admin can change these settings. Other staff with access to the pages can view them.
