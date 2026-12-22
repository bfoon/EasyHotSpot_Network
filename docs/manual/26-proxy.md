---
title: Proxy & cache
icon: bi-lightning-charge
summary: Rules by site (block, slow down, always allow), secure sites seen by name, an update cache that downloads each update once, phones told the Wi-Fi is metered, the office proxy, and what it all saved you.
pages: /proxy/
---

The proxy sits between your customers and the internet. It **keeps copies** of what many people download, so it
comes from the box's disk instead of your line. It **follows your rules**: block a kind of site, slow it down at busy
hours or for free-trial users, or keep WhatsApp at full speed whatever else happens. It **shows where the data goes**:
per site, per kind of site and per customer. And it puts a number on what the cache saved you.

Turn it on in **System › Modules › Proxy & cache**. Choose the networks it works on in [[Proxy & cache › Proxy settings]],
then press **Apply**. Its pages are under **Proxy & cache**.

## Overview and savings {#proxy-overview}
<!-- pages: /proxy/ · keys: proxy cache savings saved money bandwidth data usage where does the data go squid web proxy -->

[[Proxy & cache › Proxy overview]] shows the day (or the last 7 or 30 days) at a glance:

- **Through the proxy**: every byte the proxy handled.
- **From the box's disk**: what devices got from the cache instead of your internet line.
- **Saved**: that amount in money. Enter what 1 GB of internet costs you in the settings (**Savings**).
- **Where the data goes**: a strip of the kinds of sites (video, social media, updates, games…). Click one to see its sites.
- **The last 14 days**: grey is what came from the internet, green what came from the box.
- **Top sites** and **who uses the most** (voucher codes and members).

The pill at the top says whether the proxy service is running and how many connections it holds right now.

## Rules: block, slow down, always allow {#proxy-rules}
<!-- pages: /proxy/rules/ · keys: block site block youtube block tiktok slow down video limit speed per site throttle peak hours whatsapp priority allow office hours social media free trial rule tester -->

[[Proxy & cache › Proxy rules]] decides what happens to each site. **The first rule that matches decides**, so put
the "always allow" rules first (the arrows move a rule up or down). A rule says:

- **Do what**: *Block*; *Limit the speed* (in kbit/s **per device**: ten YouTube connections from one phone share one
  limit); *Always allow at full speed* (stops looking at the rules below it); *Never keep copies*.
- **For these kinds of sites**: video, social media, messaging, updates, games, music, cloud backup, app stores, ads,
  and/or the sites you type (example.com also covers www.example.com and every other name under it). Nothing chosen = every site.
- **For whom**: everyone, hotspot customers, free-trial users, voucher users, members, people on chosen plans, devices
  on chosen networks, the office, or staff signed in to the office proxy.
- **When**: days and hours (22:00 to 06:00 goes past midnight). Nothing chosen = all the time.

**Ready-made rules** add a good start in one click: WhatsApp and calls at full speed, no ads, slower video for free
trials, fair video in the evening peak, no phone backups on the hotspot, no social media in office hours.

**Try it** answers "what happens if a voucher customer opens youtube.com at 20:00?" and names the rule that decides.

A blocked web page shows a "not available here" page with your message. A blocked secure site cannot show a page
(the proxy never opens secure connections), so the browser shows its own "access denied" error.

Adult and other unwanted sites are better blocked for everyone with DNS content filtering ([[Network › DNS & filtering]]),
which needs no proxy.

## Secure sites: seen by name, never opened {#proxy-secure}
<!-- pages: /proxy/settings/ · keys: https ssl tls sni decrypt certificate privacy secure sites banking apps quic udp 443 -->

Almost every site is secure (https) today. The proxy reads only the **site name** that the phone sends in the
clear when it connects, decides with your rules, then passes every byte through **untouched**. It installs no
certificate, decrypts nothing, sees no page or password, and banking apps keep working. Apps that speak their own
protocol on the same port (WhatsApp does) are passed through as they are.

Secure sites cannot be cached (nobody can, without opening them). The cache helps with the web that is not secure,
and above all with the **updates** that still travel over plain web: Windows, iPhone, iPad and Mac system updates,
Chrome, phone makers' firmware and games. Google Play and App Store apps don't: see
[What no cache can keep](help:proxy-metered).

**Send QUIC back to TCP**: Chrome, YouTube and Instagram first try QUIC (UDP 443), which hides even the site name
from the box. With this on, the box refuses QUIC on the networks where secure sites go through the proxy. Within a
second the apps use normal secure connections, which the rules and speed limits see.

## Where the proxy works {#proxy-settings}
<!-- pages: /proxy/settings/ · keys: proxy settings transparent proxy networks port 3128 3129 3130 wpad pac automatic proxy office proxy sign in login -->

In [[Proxy & cache › Proxy settings]], each network has three switches:

- **Web**: plain web (port 80) goes through the proxy without any setting on the devices (a *transparent* proxy).
- **Secure sites**: secure connections (port 443) are seen by name, as above.
- **Office proxy**: devices may use the box as their proxy on **port 3128**. With **Devices find the office proxy by
  themselves** on, they learn it from DHCP and from the name `wpad` (WPAD), without anyone typing it. The
  configuration file is also at `http://<the box>/wpad.dat`. If the proxy is ever down, browsers go straight out:
  nobody is left without internet.

**Office proxy sign-in** asks for a box account (staff), or also a hotspot member's username and password. Usage
then shows the person's name rather than an address.

On hotspot networks only **logged-in customers** go through the proxy; the others still meet the login page. What
the proxy sends a customer is **still counted against their data and time**, and their speed limit still applies.
A device whose address is copied by another device, a device in Shield quarantine and a device set to "no internet"
are kept out of the proxy too.

**Safety:** the proxy only ever goes to the public internet. It never connects to the box itself or to a private
network, so the hotspot stays separated from your office. The office proxy only opens web ports (80, 8080 and the
like) and secure sites (443).

## The cache and the update cache {#proxy-cache}
<!-- pages: /proxy/cache/ · keys: cache update cache windows update apple updates android updates steam games lancache disk space empty cache free cached data -->

[[Proxy & cache › Cache & savings]] shows what is on the disk, and what the last 30 days saved.

- **Web pages and files** are kept for as long as each site allows (and checked again with the site after that).
  Private pages, pages that set a cookie, and anything a site marks "do not keep" are never kept.
- **The update cache** keeps **Windows and Office updates, Xbox, Apple system updates (iPhone, iPad, Mac), Android
  and Chrome downloads, Samsung, Xiaomi and Huawei phone updates, Steam, Epic, Blizzard, Riot, and Ubuntu/Debian** —
  where they come over plain web. Each update is downloaded **once**. Every other device gets it from the box at
  local speed, in 1 MB pieces, so a download stopped halfway keeps what it got. Google, Apple and Microsoft send each
  device to one of many numbered servers with its own address (`r3---sn-4g5e6nsz.gvt1.com`); the box keeps **one copy
  per network**, whichever server a device was sent to. One phone updating is your line; fifty phones updating is
  still one download. The card shows what each network gave from the box in the last 30 days.
- A speed rule on updates slows only what must still come from the internet: what the box already has comes at full
  local speed. The ready-made rule **Automatic updates slow by day** (Rules) does that for your hotspot customers.
- A copy is only kept, and only served, when the site name really belongs to the address the device was going to. A
  device cannot fill the cache with a fake file under someone else's name.

**Cached downloads are free for customers** (in the settings): what the box serves from its disk is not taken from
the customer's data. It costs you nothing, and it is a reason to buy from you.

**Empty** removes web pages, update files or everything. Nothing breaks; things are fetched again when asked.

## What no cache can keep: tell phones the Wi-Fi is metered {#proxy-metered}
<!-- pages: /proxy/cache/ · keys: google play store app store apps updates not cached https encrypted quic gvt1 metered wifi android_metered dhcp option 43 auto update data saver iphone low data mode -->

**Google Play and the App Store send apps encrypted** (secure web, much of it over QUIC). The box sees the site's
name and the size, never the file, so neither it nor any other cache can keep a copy. Opening the encryption would
need a certificate on every phone, and phones refuse that: the Play Store and the App Store stop working. So most of
what TapTap shows as *Google Play & Android* on a router is downloaded again by every phone.

What saves those GBs is phones **not downloading them by themselves on your hotspot**. Under **What no cache can
keep**, **Tell phones it is metered** — for the box's own hotspot, and for each MikroTik — adds `ANDROID_METERED`
(DHCP option 43) to the addresses customers get. Android then treats the Wi-Fi like mobile data: Play Store
auto-updates, system updates and photo backups wait for another Wi-Fi. Windows laptops do the same. People can still
update an app by hand, and a person who sets the network to *not metered* on their phone keeps that.

- Phones notice when they renew their address (half the lease time) or join the Wi-Fi again.
- For the box's hotspot press **Apply** after switching. On a MikroTik the box adds the option `ehs-metered` and puts
  it in the option list of the hotspot's DHCP networks (all of them when the router has no hotspot); your own options
  stay. RouterOS 6 can't force it on phones that don't ask for it — RouterOS 7 can. *What the box put here* on the
  router explains it; **Switch off** takes it away again.
- iPhones have no such signal (their *Low Data Mode* is set by the person). Their system updates come over plain web
  and are kept by the update cache.

## Customers of your MikroTiks: their updates through the cache {#proxy-routers}
<!-- pages: /proxy/cache/ · keys: mikrotik customers cache updates through the box router dst-nat netwatch nothing cached taptap k starlink -->

A MikroTik with its own internet lines sends its customers straight out: the box never sees their downloads, so it
can't keep them (the cache stays empty). Under **Customers of your MikroTiks** on this page, **Send its updates
through the cache** puts three things on the router:

- a rule that sends its **logged-in** customers' plain web (port 80 — where Windows, iPhone and Mac system updates,
  Chrome, phone makers' updates and games travel) to the box's cache; secure sites are never touched, and customers
  who haven't logged in still meet the login page. What the box doesn't have yet it fetches over **its own** internet
  line;
- a list of addresses never sent there (private networks, the box itself);
- a **cache watch**: if the box's cache stops answering, the router switches the rule off by itself within 10
  seconds — customers simply go straight out as before — and on again when it answers.

The page shows how many packets the router has sent and whether the watch paused it. **Switch off** takes all three
away. The router's tab *What the box put here* explains them too. It needs the router in hotspot mode (not Watch
only) and the update cache switched on.

## Sites, customers and the live log {#proxy-sites}
<!-- pages: /proxy/sites/, /proxy/log/ · keys: sites usage per customer per voucher top sites what did they visit live log requests blocked log privacy -->

[[Proxy & cache › Sites & usage]] lists the sites by data used, with how much came from the cache, how often each
was blocked or slowed, and a filter per kind of site. Click a customer to see their sites.

[[Proxy & cache › Proxy live log]] shows the last requests as they happen: who, which site, what the proxy did (from
the cache, kept for next time, passed, slowed, blocked, refused for safety), how much and how long. It refreshes by itself.

**Privacy**, in the settings: switch off counting per site, or per customer, and choose how many days the figures are
kept. Secure sites are only ever seen by name. The address of a plain web page is kept in the live log for two days at most.

## When something does not work {#proxy-trouble}
<!-- pages: /proxy/ · keys: proxy not working service not running ehs-proxy slow site broken app not working bypass -->

- **"Proxy service not running"**: press **Apply** (it starts the service), or on the box: `sudo systemctl status ehs-proxy`.
- **Nothing goes through it**: check that networks are ticked in the settings, then press **Apply**. Customers of a
  MikroTik with its own internet lines never pass the box: switch on *Customers of your MikroTiks* under Cache &
  savings ([details](help:proxy-routers)).
- **One app misbehaves**: add a rule *Never keep copies* for its site. If it is still wrong, untick **Secure sites**
  for that network: the proxy then leaves its secure connections alone.
- **The box is busy**: the proxy is light, but it handles every web connection of the networks you chose. On a small
  box with a very busy hotspot, keep **Secure sites** for the networks where you need rules.
