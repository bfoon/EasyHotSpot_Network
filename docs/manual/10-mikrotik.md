---
title: MikroTik controller
icon: bi-diagram-3
summary: Make the box the brain of your MikroTik routers — logins, vouchers, the login page, protection and traffic.
pages: /mikrotik/
---

Put the box on the same network as one or more MikroTik routers. The routers keep doing what they are good at — Wi-Fi,
switching, the hotspot — and the box becomes their brain: it checks every code, records time, data and sales, and can
log people off or change their speed.

## How the box and a MikroTik work together {#mikrotik-overview}
<!-- pages: /mikrotik/ · keys: mikrotik routeros radius brain controller how it works hotspot router -->

- **Logins** — the router asks the box (RADIUS) at every login. The box checks the code exactly like its own hotspot
  and answers with the time left and the speed. A refusal carries the reason, which the router's login page shows.
- **Recording** — the router reports usage every minute. Each MikroTik customer is an ordinary box session: time and
  data are charged, sales and reports count them, and the phone app and TapTap see them.
- **Control** — log out, add time or change speed from the box, the phone app or TapTap; the box tells the router.
- **Light on the router** — no scripts or schedulers on the MikroTik; one short API login a minute for its health.

RouterOS 6.43 and newer, including 7.x.

## Add a MikroTik router {#mikrotik-add}
<!-- pages: /mikrotik/ · keys: add mikrotik router api user winbox terminal connect test radius secret module -->

1. Turn on [[System › Modules]] › *MikroTik controller*.
2. In [[MikroTik controller › MikroTik routers]] fill in the router's address and press **Add and test**. The page shows
   three lines to paste into the router's terminal (Winbox › New Terminal): a user that works only from the box's
   address and only over the API. **Copy** puts them on your clipboard.
3. The box reads the router's name, model, RouterOS version and load.
4. **Connect** (hotspot brain): the box becomes the hotspot's RADIUS server with a random secret, turns on incoming
   log-off / speed changes, sets the hotspot profiles to report usage every minute, and lets customers reach the box
   before login. Everything it changes is remembered: **Undo all changes** puts the router back exactly.
5. Press **Apply** once, so the box's firewall accepts the router's RADIUS.
6. Join the MikroTik's Wi-Fi and log in with a box voucher. [[MikroTik controller › RADIUS log]] shows every check.

**Watch only** reads health and online users and changes nothing on the router.

## Who checks the voucher: the box or the router {#mikrotik-vouchers}
<!-- pages: /mikrotik/ · keys: vouchers tab who checks codes radius backup netwatch router decides copies sync offline box down -->

On the router's **Vouchers** tab choose who says yes at login. The box always keeps the master copy of every code.

| Choice | Checked by | If the box is down |
|---|---|---|
| **The box decides** | the box (RADIUS) | no new logins |
| … with **backup copies** | the box; switched-off copies on the router turn on by Netwatch when the box stops answering | logins keep working |
| **The router decides, the box records** | the router — instant; usage still reaches the box every minute | logins keep working |
| **The router on its own** | the router, no RADIUS; the box reads who is online every minute | logins keep working |

You also choose which **plans** go to the router, whether **every code** or only **codes made for this router** are
copied, and the most copies. Only changes travel; used-up or disabled codes are taken off the router and their users
logged out. Codes you made on the router yourself are never touched. **Sync now** sends the differences at once.

**Make codes for this router**: plan and quantity give a printed batch, copied straight to the router. Ticked "only for
this router", those codes work nowhere else.

## The login page customers see on the router {#mikrotik-portal}
<!-- pages: /mikrotik/ · keys: router login page portal live copy hotspot folder upload automatically guard own page taptap fetch tiklab -->

On the router's **Overview** tab, *Customer portal on this router*, choose one of three:

- **The router's own page** — the box leaves the router's hotspot folder alone.
- **The box's portal, live** — the router never shows its own page. It keeps four small hand-off pages that send each
  phone to the box with the router's details; customers see the box's latest page (TapTap's updates included), and
  the login still goes through the router. Nothing to upload when the page changes. If the box doesn't answer within
  3.5 seconds, the router shows a plain login page so nobody is stuck.
- **A copy on the router** — the box uploads its portal into the router's folder, so it keeps working while the box is
  away. **Upload the latest automatically** sends every change (a TapTap update, another design, new prices) within
  a minute; off, the copy only changes when you press **Send now**.

**Which portal**: whatever customers see on the box, EasyHotSpot's page, or one design. **Portal guard** checks the
router's folder every 5 minutes and puts the box's portal back if something replaced it. **Take the router's page onto
the box** copies the router's own pages into the box's library.

> **Note:** Files go by download, written over the API, or by FTP — whatever the router accepts. Simulators such as
> TikLab, where downloads are switched off, work too.

## Protect the router (firewall, DDoS, one blocklist) {#mikrotik-protection}
<!-- pages: /mikrotik/ · keys: protection shield firewall ddos syn flood ping flood port scan brute force blocklist spamhaus -->

On the router's **Protection** tab, **Turn protection on**: the box writes a rule pack at the top of the router's
firewall (every rule commented *EHS Shield*), and the first rule always lets the box in. It drops known attackers before
connection tracking, closes the router's own services to the internet, limits SYN and ping floods, drops invalid
packets, catches port scans and password guessing, caps connections per customer device, stops worms leaving, and can
load a list of known attacker networks (**Update attacker list**).

**One blocklist for all**: whatever the box blocks is sent to every protected router within seconds, and attackers a
router catches come back to the box — caught at one site, dropped at all. **Sync blocklist now** pushes it at once;
**Remove** takes away exactly these rules and nothing else.

## See the router's traffic {#mikrotik-traffic}
<!-- pages: /mikrotik/ · keys: traffic flow netflow ipfix top devices services internet use attacks -->

On the router's **Traffic** tab, **Turn on** makes it send Traffic Flow to the box (and remembers the old setting for
**Turn off**). Press Apply once. The box then shows internet use over time, the top devices (with their voucher or
member), top services and top internet addresses for 48 hours — and checks the same numbers every minute for scans,
password guessing, floods, amplification attacks and infected customers.

## The router's network, routes and tests {#mikrotik-network}
<!-- pages: /mikrotik/ · keys: network routes interfaces arp dhcp neighbours ping traceroute from router static route -->

The **Network & routes** tab shows the router's interfaces with live speeds, its routing table, devices on its LAN,
its neighbours and open connections, and runs **ping** and **traceroute from the router**. Static routes added here are
marked, and the box only ever removes routes it added.

## A box voucher won't log in on the MikroTik {#mikrotik-doctor}
<!-- pages: /mikrotik/ /mikrotik/log/ · keys: why cant code log in doctor test this code radius not working refused mikrotik login fails -->

On the router's **Vouchers** tab press **Test this code** (*Why can't a code log in?*) and type the code. The box
follows it from its own decision (a dry run — nothing starts) to the router: a copy or a router user with the same
name (the router checks its own users first), the RADIUS counters, the hotspot profiles, the login page, the router's
log and what the box heard. Each problem comes with its fix as a button.

From the terminal, watch logins arrive while you try a code:

```
ehs update radius 60
```

(or console menu **18 › 7**). Nothing arriving means the router never asked the box.
