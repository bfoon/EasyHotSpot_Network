---
title: Phone app & remote access
icon: bi-phone
summary: Manage the box from your phone, from anywhere, through its own encrypted tunnel.
pages: /link/ /m/
---

The phone app shows sales, people online, alerts and Shield, lets you sell vouchers and log people off — over a private
WireGuard tunnel that works even behind 4G routers and carrier NAT.

## Turn it on and pair a phone {#phone-pair}
<!-- pages: /link/ · keys: phone app pair qr code wireguard tunnel android iphone remote access full control view only -->

1. Turn on [[System › Modules]] › *Phone app & secure tunnel* and press **Apply**.
2. Open [[System › Phone app & tunnel]], type a name, choose *Full control* or *View only*, and press **Pair**.
3. Scan a QR code with the phone (valid 15 minutes):
   - **EasyHotSpot app** (Android) — the app builds its own tunnel and finds the best way to the box.
   - **WireGuard** (any phone or computer) — switch it on, then open `http://<tunnel address>/m/`.
4. Press **Done** once the phone has scanned. **Revoke** cuts a phone off for good.

Each phone has its own key; a copied token is useless on any other device.

## How the phone reaches the box {#phone-paths}
<!-- pages: /link/ · keys: relay direct office path carrier nat cgnat upnp dynamic dns check now -->

The app tries three ways, in order: the **office network**, **internet direct** (a public address, a port the box opened
on the ISP router, or a dynamic-DNS name) and a **relay** that always works — even behind carrier NAT. **Check now**
shows which work and explains why one doesn't. Relays only pass encrypted packets; they can't see inside. Boxes
connected to TapTap use TapTap's relay; you can also run your own on any small server.

## The phone can't reach the box: switch on TapTap's relay {#phone-relay}
<!-- pages: /link/ · keys: relay taptap carrier nat cgnat phone can't reach scan not reaching token refused unclaimed pair again -->

A box behind carrier NAT (Starlink, 4G, most ISPs) can't be called from outside, and a phone that scanned at the
office only knows the office way. The relay fixes that:

1. [[System › Phone app & tunnel]] › **Relay: TapTap Network relay** › Save. The RELAY line turns green with a number
   of pairs; each phone shows `relay <host>:<port>`.
2. **Pair the phone again** if it scanned before the relay was on (the page says so on its line): its code didn't
   carry the relay. Revoke the old one.
3. On the phone, away from the office Wi-Fi (mobile data), open the app: the path shows **relay**.

The box asks TapTap with its Link token — or, when it has none or TapTap refused it (the MikroTik's own TapTap script
claimed that router), with its **fleet identity**: the key its TapTap check-in is signed with. That needs the check-in
on and the box **claimed by your TapTap business**. What the RELAY line says:

| It says | Do |
| --- | --- |
| *TapTap does not know this box yet* | switch the TapTap check-in on, wait a minute, **Check now** |
| *not claimed by a TapTap business* | claim the box in TapTap (its appliance id is on [[TapTap Network › Connect to TapTap]]) |
| *The TapTap relay is not switched on on this server* | the TapTap server's relay is off: TapTap support |
| *needs a subscription* | System › Modules › Phone app › Subscribe — or run your own relay |

## Relay green, phone still not connecting {#phone-relay-stuck}
<!-- pages: /link/ · keys: relay green phone not connecting no path pairs box side phone side relay program -->

Each phone's line under **Paired phones** says where it is stuck, from what the relay saw at the last **Check now**:

| It says | What it means |
| --- | --- |
| *TapTap's relay program is not running* | the relay on the TapTap server is off: start `link-relay` there, open its UDP ports |
| *The box's side hasn't reached the relay yet* | wait a minute (the box knocks every minute), **Check now**; stays: this box's internet blocks outgoing UDP |
| *Scanned before the relay was on* / *never reached it* | pair the phone again; try on mobile data, not the office Wi-Fi |
| *don't agree on keys* | an old code on the phone: pair it again |
| *Connected through the relay* | working |

The box keeps its side of every phone's relay path open by itself, even when no phone is on — without that, its
internet router closed the door a minute after the last try and a phone coming through the relay found nobody.

## Get the Android app {#phone-get-app}
<!-- pages: /link/ /m/get/ · keys: download apk android app install get the app qr -->

The box keeps the newest Android app itself — phones download it from the box, no store needed:

- **Login page** › *Get the EasyHotSpot app*,
- user menu › *Get the phone app*, or
- `http://<box>/m/get/` (with a QR code to open it from a computer screen).

An offline box can be given the app with **Upload .apk** on [[System › Phone app & tunnel]].

## The web app for any phone {#phone-web-app}
<!-- pages: /m/ · keys: web app pwa add to home screen iphone sell vouchers phone browser -->

`http://<box>/m/` is an app for any phone's browser (**Add to Home screen**): overview, people online, selling vouchers
(with the share sheet), alerts, Shield, print jobs, modules, Apply and Reboot. It works on the office network, or from
anywhere through the WireGuard app. Shop staff (*Operator*) can use it to sell.

## Reach your office devices from the phone {#phone-office}
<!-- pages: /link/ · keys: office network cameras printers remote lan access through tunnel -->

Tick *Phones may reach the office network* on [[System › Phone app & tunnel]] and cameras, printers and computers on
the office network become reachable from paired phones through the tunnel.
