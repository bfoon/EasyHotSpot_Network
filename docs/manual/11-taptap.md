---
title: TapTap Network
icon: bi-cloud-check
summary: Connect the box to your TapTap account — batches, Portal Studio pages and Voucher Studio designs in one place.
pages: /taptap/
---

TapTap manages the box as if it were one of its MikroTik routers. Your vouchers, sales and live sessions show in
TapTap; TapTap's pages and designs come to the box; and TapTap's commands run on the box for real.

## Connect the box to TapTap {#taptap-connect}
<!-- pages: /taptap/ · keys: connect taptap account email password code sign in link tunnel wireguard -->

1. Open [[TapTap Network › Connect to TapTap]].
2. Enter your TapTap **email** and **password** and press **Connect**.
3. TapTap emails you a **6-digit code**. Type it and press **Continue**.

The box is created as a router in your account, with **TapTap Link** (commands and check-ins) and the **TapTap Tunnel**
(a WireGuard connection) set up by themselves. Terminal: `ehs taptap login`.

> **Tip:** Pasting a TapTap Link setup script still works — **Connect with script** (advanced).

## One box, one TapTap account {#taptap-owner}
<!-- pages: /taptap/ · keys: appliance id owner move account disconnect release approve hardware id -->

Every box has an appliance ID (`EHS-XXXX-XXXX-XXXX-XXXX`, see `ehs taptap id`) and belongs to one TapTap account at a
time. **Disconnect** frees it. If someone else connects it, the current owner gets an email to approve or deny the move
(*Ask … to release it*). Reconnecting to the same account re-uses the same router in TapTap.

## What TapTap can do on the box {#taptap-what}
<!-- keys: taptap manage profiles users sessions bindings walled garden commands scripts routeros api -->

TapTap uses its ordinary MikroTik tools on the box: hotspot plans (profiles), users and vouchers, people online, IP
bindings, the walled garden and speed queues. The scripts TapTap sends — batches, extend, enable/disable, kicks, MAC
lock — run against the box's own data. Network, firewall and NAT stay under the box's safe apply: TapTap is told
politely that those writes are refused.

## Batches made on the box appear in TapTap {#taptap-batches}
<!-- pages: /taptap/ · keys: sync batches sales vouchers taptap reports minute -->

Vouchers the box makes itself — its own batches, the counter, resellers, mobile-money sales, the phone app — show in
TapTap within about a minute, filed as one TapTap batch per box batch with the same name, plan and price.

## TapTap's Portal Studio pages and Voucher Studio designs {#taptap-designs}
<!-- pages: /hotspot/designs/ · keys: portal studio voucher studio designs pages taptap page on box restore default -->

When TapTap puts its pages "on its routers", the box keeps them in its library and customers see the newest at once.
TapTap's *Restore MikroTik default* brings EasyHotSpot's own page back. Voucher Studio designs arrive by themselves and
print the box's own codes. Details: [Portal & voucher designs](help:portal-designs). MikroTiks the box runs can show
the same page — see [The login page on the router](help:mikrotik-portal).

## Check the link, repair the tunnel {#taptap-status}
<!-- pages: /taptap/ · keys: heartbeat status tunnel repair last commands poll not connected offline -->

[[TapTap Network › Connect to TapTap]] shows the link's state, the tunnel, and TapTap's last commands with their
results. **Send heartbeat now** checks in at once; **Repair tunnel** rebuilds the WireGuard tunnel from TapTap's
settings. Terminal: `ehs taptap status`, `ehs taptap poll`, `ehs taptap tunnel`.

## The RouterOS terminal {#ros-terminal}
<!-- pages: /taptap/ · keys: routeros terminal ros commands mikrotik commands ip hotspot user print script -->

Type MikroTik commands that run on the box's data — `/ip hotspot user print`, `/ip hotspot active print`, scripts with
`:foreach` and `:local` — on the TapTap Network page (**Run**), with `ehs ros` (interactive, with history), or console
menu option **15**.
