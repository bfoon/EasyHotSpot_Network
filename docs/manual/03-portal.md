---
title: The customer login page
icon: bi-palette
summary: What customers see when they join your Wi-Fi — your colours, TapTap's designs, notices and the status page.
pages: /hotspot/themes/ /hotspot/designs/ /security/notices/
---

When a phone joins the hotspot it is sent to the login page: your name and prices, a box for the voucher code, mobile
money and member login if you allow them. After login it shows the **status page** with time and data left.

## Change the colours, logo and text (Portal designer) {#portal-designer}
<!-- pages: /hotspot/themes/ · keys: portal designer theme colours colors logo hero picture title announcement banner whatsapp phone support terms prices look -->

Open [[Hotspot business › Portal designer]] and **Edit** the theme (or **New theme**). You can set:

- a **title** and **subtitle**, the **main, accent and background colours**, a **logo** and a **hero picture**;
- an **announcement** banner — the promotion of the week;
- **support phone** and **WhatsApp** numbers, shown as help buttons;
- **terms of use** (behind a link) and whether to **show the price list**;
- where to send people **after login** (blank = the status page).

Press **Preview** to see it as a phone would. A theme can be tied to one **network** (for example a different look for
a guest network); the theme without a network is the default. The page needs nothing from the internet, so it loads
instantly even on a weak signal.

## Use TapTap's pages, EasyHotSpot's page or a design {#portal-designs}
<!-- pages: /hotspot/designs/ · keys: portal studio design taptap page library upload zip hotspot folder easyhotspot page default restore follow taptap voucher design card -->

[[Hotspot business › Portal & voucher designs]] decides which login page customers see:

- **Follow TapTap** (the default) — the newest page TapTap's Portal Studio sends shows at once. Until one arrives,
  customers see EasyHotSpot's page.
- **Use EasyHotSpot's page** — one click back to the box's own page, whatever TapTap sends later.
- **A design you pick** — any version in the library: an older TapTap page, a hotspot folder you uploaded
  (**Upload a hotspot folder (.zip)**, for example a MikroTik or Mikhmon template), or a router's page.

Every version TapTap sends is kept in the library; star one to keep it forever. **Show TapTap's page** previews a
design; *Login*, *Status*, *Connected* and *Wrong code* show each of its pages.

**Voucher designs** made in TapTap's Voucher Studio appear on the same page and print the box's own codes — choose
which one prints by default, print a **Test sheet**, or print the **Last batch** with it.

## Show a message to customers {#notices}
<!-- pages: /security/notices/ · keys: notice message announcement customers users banner warning maintenance one device voucher -->

[[Shield › Notices to users]] puts a message on the login and status pages: for **everyone** (maintenance tonight,
a new price), for **one device**, or for **one voucher**. Shield also uses notices by itself, to tell a quarantined
device why it is offline.

## How phones find the login page {#captive-detection}
<!-- keys: captive portal detection popup android iphone does not show login page redirect rfc 8908 8910 dns login.hotspot -->

Phones test the internet when they join a Wi-Fi network. The box answers so that the phone opens the login page
itself, and it announces the portal the modern way (RFC 8908/8910), so recent Android and iPhone phones show it
directly — some even show the time left. The login page's address is `login.hotspot` (change it in
[[Hotspot business › Hotspot settings]]).

If a phone doesn't show the page, open any plain `http://` website in its browser — it will be sent to the login page.
See also [The login page doesn't appear](help:trouble-no-portal).

## The status page and logging out {#status-page}
<!-- keys: status page time left data left logout log out remaining -->

After login customers see their **time and data left**, their speed and a **Log out** button. Logging out stops an
online-time plan from counting. On a calendar plan the time runs anyway, so logging out only frees the device slot.
