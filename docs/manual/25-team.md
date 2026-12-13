---
title: RADIUS team & partners
icon: bi-diagram-2
summary: A main and a backup box (or two that share the logins) for your MikroTik routers, and partner sites whose vouchers work everywhere.
pages: /team/
---

One box can answer every login for your MikroTik routers. Two boxes together mean nobody notices when one of them
is switched off, updated or unplugged. And boxes at different sites (branches, or a partner business) can keep
copies of each other's vouchers, so a code bought at one site works at the other.

Turn it on in **System › Modules › RADIUS team & partners**. The page is **Boxes together › RADIUS team & partners**.

## How a team works {#team-overview}
<!-- pages: /team/ · keys: team failover backup redundant radius second box high availability main standby load balancing two boxes cluster -->

A **team** is two or more boxes on the same network (or joined by a VPN). Every member keeps the same plans, vouchers,
members, MikroTik routers, sales and RADIUS sessions, copied every couple of seconds, so **any of them can check a code**.

- **Main + backup.** Every router is given all the boxes, in order: it asks the main first and, if the main does not
  answer within 3 seconds, the backup — by itself, for every login. If the main is quiet for 12 seconds, the backup
  **becomes the main**: the routers are re-pointed at it straight away (so no login waits 3 seconds for a box that is
  gone), and it takes over the routers' chores (health checks, voucher copies, the login page, the guard).
- **Load balancing.** Every box answers. Each router asks a different box first, so the logins are shared. A box that
  goes quiet is skipped, and its routers are moved to the others until it is back.
- **Coming back.** A box that was away first takes everything that happened meanwhile (codes sold, minutes used,
  sessions). Only then may it lead again. With **The main takes over again when it is back** off, whichever box is main
  stays main.
- **Nothing is counted twice.** Each box counts the minutes and data it saw itself, and the copies add those counts up.
  A code used on two boxes at once — even while they could not see each other — ends up with exactly the time
  it used, on every box.

The page draws the team. Each box shows its role (**MAIN**, **BACKUP** or **SHARING**), when it was last heard, and its
ping. A heartbeat travels along the line between two boxes while they can hear each other. **How they work together**
spells out, in plain words, what happens with the settings you chose.

## Make a team {#team-pair}
<!-- pages: /team/ · keys: pair join invite code add second box team member backup ehs-team -->

1. On both boxes, turn on **RADIUS team & partners** (System › Modules) and check that the team service runs:
   ```
   sudo systemctl enable --now ehs-team
   ```
2. On the box that should be the main, open **RADIUS team & partners** and press **Invite a box to… join this team**.
   You get an invite such as `ehs-team://192.168.88.2#ABCD-EFGH-JKLM`, good for 15 minutes and for one box only.
3. On the second box, paste it under **…or join with an invite** and press **Join**.

The new box takes the team's vouchers, plans, members and routers, catches up, and stands by as the backup. To make it
answer for real, its routers must know it: the main sends every router the new order within seconds (or press **Send the
routers their order now**). Routers added earlier only need to have been connected to the box once.

Under **How this box works** you choose **Main + backup** or **Load balancing**, the box's **priority** (the lowest number
is the main), and the address the routers send RADIUS to, if the box cannot find it by itself.

The boxes talk to each other on their web port: they sign and encrypt everything with a key made when they paired, so
the network in between can read or change nothing. Their clocks must agree within 5 minutes (they do when they use
time servers).

## TapTap with a team {#team-taptap}
<!-- pages: /team/ · keys: taptap team main backup one router two routers face tunnel failover taptap sees -->

You choose how TapTap sees the team (**How this box works › TapTap**):

- **One face** (the usual choice): TapTap sees *one* router. The box that is main runs the TapTap link and the TapTap
  tunnel; the others keep the same TapTap token and tunnel key, ready. When the main changes, the new main starts
  the link and the tunnel with that same identity — TapTap only sees a short pause, and nothing needs doing in TapTap.
  The card of the box holding the link says **TapTap sees this box**.
- **Each box on its own**: connect each box to TapTap separately; each is a router there. Every heartbeat
  tells TapTap the team's shape (which box is main, which are backups or sharing, and whether each is online), so TapTap
  can show how they work together.

## Partners and branches {#team-partners}
<!-- pages: /team/ · keys: partner branch another site roaming code works everywhere cache copy vouchers share partnership other business -->

A **partner** is a box at another site — your branch across town, or a business you work with. Each keeps doing all its
own work with full functions; on top of that, they keep copies of each other's vouchers and plans:

- **Their codes work here.** A customer with a code bought at the partner can log in here. Their minutes are counted here
  and go back to the partner, so the code ends when its time is used up — at whichever site.
- **A code sold a moment ago works too.** When someone types a code this box doesn't know yet, it asks its partners at
  once (2 seconds at most) and takes the code from the one that knows it.
- **Kept apart.** A partner's plans are never sold here. Its vouchers carry its name, and a partner only ever gets this
  site's vouchers and its own — never a third site's. Each side chooses, per partner: **They keep a copy of my vouchers
  and plans** and **I keep a copy of theirs**.

Pair a partner with **Invite a box to… be a partner** when the boxes can reach each other (same network, a VPN, or a
public address); one side reaching the other is enough. For sites that cannot — the usual case — use **be a partner
through TapTap** (next tip).

The **Partners & branches** card shows, for each partner, how many of its codes are kept here and how many of yours it
holds.

## Partners at other sites, through the TapTap relay {#team-relay}
<!-- pages: /team/ · keys: relay taptap relay partner branch other site no public ip nat 4g port forward tunnel wireguard across internet -->

Two sites usually cannot reach each other: a 4G router, carrier NAT, no public address. The box then uses the **same
relay as the phone app** (System › Phone app › relay: the TapTap Network relay, or your own):

1. On the box that has the relay, press **Invite a box to… be a partner through TapTap**. You get a long invite and a
   short **code**.
2. Send the invite to the other site (WhatsApp, email…) and **read them the code on the phone**. Without the code the
   invite cannot be opened, so a forwarded message alone is useless.
3. On the other box, paste the invite under **…or join**, type the code, press **Join**.

What happens: the inviting box makes the other box one more "phone" of its tunnel: a key, an address in its tunnel
network, and a port pair on the relay. You see it in **System › Phone app** as *Partner box: …*. The other box brings up
a small tunnel of its own that reaches **only** the inviting box. Pairing, heartbeats, copies and the codes asked live
then all travel inside WireGuard: the relay, TapTap included, only forwards encrypted packets it cannot read or change.

Each box only lets the other reach its box-to-box page. A partner box gets no way into the office network, the
internet or SSH, even when phones may reach the office network (press **Apply** once after pairing, so the inviting
box's firewall takes the partner's address).

The partner's card says **via TapTap relay**, whether the tunnel is up (and when it last spoke), and how long a round
trip takes. **Unpair** on either side closes both ends of the tunnel and frees the relay ports. An invite nobody used
frees them after 20 minutes.

## Get back what a box lost {#team-recover}
<!-- pages: /team/ · keys: recover missing restore lost vouchers offline came back old backup check with caches partners missing data -->

A box that was off for a while, or was restored from an older backup, may be missing vouchers sold since — or minutes
used since. Its partners (and team members) hold copies:

- When the team service starts after the box was away, it **checks with every partner** by itself.
- **Check for missing** on a partner does it now.

Vouchers missing here come back, and usage this box had counted and lost is taken back as its own. **What happened**
says what came back, for example *3 missing record(s) brought back*.

## Try a failover safely {#team-drill}
<!-- pages: /team/ · keys: test failover drill try step aside switch over make main hand over -->

On the main, **Failover drill: step aside for 2 minutes** makes it stand by. The backup takes over, the routers are
re-pointed and (with one face) TapTap moves to the backup; after 2 minutes the main takes over again. Watch it happen
in **What happened**. **Make this box the main** gives a box the lowest priority, so it leads from now on.

## What travels, and what does not {#team-limits}
<!-- pages: /team/ · keys: what is copied synced replicated limits not copied resellers payments settings -->

- **Between team members:** plans, voucher batches, vouchers (with their usage), members, MAC rules, MikroTik routers,
  sales, RADIUS sessions on the MikroTik routers, deletions, and (with one face) the TapTap link.
- **Between partners:** plans and vouchers, their usage, and deletions — nothing else.
- **Not copied:** the box's own hotspot sessions (customers of the box itself as a gateway), resellers and their
  wallets, mobile-money payments, and the box's settings. Partners talk to the box they were paired with; in a team,
  pair partners with the main.
- A code that exists at two sites as two *different* vouchers is never merged: **What happened** reports it as a
  conflict, and the other site's one is not used here.

## The other box shows as quiet {#team-trouble}
<!-- pages: /team/ · keys: offline quiet not answering refused heartbeat team service not running clock forbidden -->

- **Team service not running**: run `sudo systemctl enable --now ehs-team`, then `sudo systemctl status ehs-team --no-pager`.
- **It does not answer**: the other box is off, unplugged, or a firewall blocks its web port (443 or 80).
- **It refused this box**: it was unpaired on the other side, or the clocks differ by more than 5 minutes.
- **Nothing answers for boxes there**: the module is off on the other box, or the address is not an EasyHotSpot box.
- **The tunnel through the relay did not answer**: the inviting box is offline, the invite is older than 15 minutes,
  or its relay is not working (System › Phone app shows the relay's state). **The same tunnel network**: change the
  phone tunnel network on one of the boxes (System › Phone app), then make a new invite.
- **via TapTap relay · tunnel quiet**: the other site is offline, or its internet is down; it catches up when it is back.
