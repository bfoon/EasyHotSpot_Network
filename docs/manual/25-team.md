---
title: Boxes together — team, partners & tunnels
icon: bi-diagram-2
summary: A main and a backup box (or two that share the logins) for your MikroTik routers, and partner sites whose vouchers work everywhere.
pages: /team/
---

One box can answer every login for your MikroTik routers. Two boxes together mean nobody notices when one of them
is switched off, updated or unplugged. And boxes at different sites (branches, or a partner business) can keep
copies of each other's vouchers, so a code bought at one site works at the other.

Turn it on in **System › Modules › Boxes together**. It has its own pages under **Boxes together**: **Team** (the boxes, who
is main, which router asks whom), **Web apps** (which box has a copy of which app), **Partners & branches**, **Pair & invite**, **Tunnels & relay** and **Team settings**.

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
<!-- pages: /team/pair/ · keys: pair join invite code add second box team member backup ehs-team -->

1. On both boxes, turn on **Boxes together** (System › Modules) and check that the team service runs:
   ```
   sudo systemctl enable --now ehs-team
   ```
2. On the box that should be the main, open **Boxes together › Pair & invite** and press **Invite a team member**.
   You get an invite such as `ehs-team://192.168.88.2#ABCD-EFGH-JKLM`, good for 15 minutes and for one box only.
3. On the second box, open **Pair & invite**, paste it under **Join with an invite** and press **Join**.

The new box takes the team's vouchers, plans, members and routers, catches up, and stands by as the backup. To make it
answer for real, its routers must know it: the main sends every router the new order within seconds (or press **Send the
routers their order now**). Routers added earlier only need to have been connected to the box once.

In **Team settings** you choose **Main + backup** or **Load balancing**, the box's **priority** (the lowest number
is the main), and the address the routers send RADIUS to, if the box cannot find it by itself.

The boxes talk to each other on their web port: they sign and encrypt everything with a key made when they paired, so
the network in between can read or change nothing. Their clocks must agree within 5 minutes (they do when they use
time servers).

## Run the other boxes from the main {#team-control}
<!-- pages: /team/ · keys: master slave control manage open other box remote restart service reboot one login node cluster -->

Every box shows how the others are doing: processor, memory, disk, customers, services and web apps.

- **Open** brings you to the other box's pages, signed in, without a password. The way in works once, for one minute.
- **Manage** restarts one of its services, starts or stops its web apps, or restarts the box.

A box only obeys when its own administrator allows it: the tick **The team may manage this box** when it joins, or later
**Team settings › The boxes of the team may manage this one**. Everything done this way is in both boxes' logs, with who did
it. You arrive as the person with your user name there; if there is none, the box makes an account such as `awa@Box-A`,
which only works through the team.

> **Careful:** Whoever administers one box of the team can then administer the others too. Partners never can.

## One address for the whole team {#team-vip}
<!-- pages: /team/settings/ · keys: virtual ip vip floating address shared address team keepalived one address dns bookmark -->

Under **Team settings › The whole team** give the team an address of its own: a free one in the network the boxes share.
Whichever box is the main answers there. When the main changes, the address moves along within seconds, so bookmarks, DNS
and phones stay as they are. Set it on one box; the others follow.

## Who answers RADIUS {#team-radius}
<!-- pages: /team/settings/ · keys: radius server separate dedicated master first routers login order -->

By default the main answers the logins first. **Who answers the logins (RADIUS) first** can also be one fixed box: a small box
that does only this keeps logins quick while the main is busy with web apps. The others still answer when it does not.

## EasyMove: web apps on more than one box {#team-apps}
<!-- pages: /team/apps/ · keys: easymove copy replica slave docker web app backup load balancing failover high availability takeover postgres replication move app another box fast -->

[[Boxes together › Web apps on the team]] shows every web app and each box. For each other box you choose:

| Choice | What it does |
|---|---|
| **Ready to take over** | The box keeps a complete copy that follows the app, and starts it when the app's own box is gone |
| **Works along** | The same, and it answers visitors too, so a busy app has the strength of two boxes |

What follows, all the time: the app's program and settings, its **PostgreSQL** database (live, change by change), its files
and SQLite databases (looked at about every 5 seconds), and the project's code from **Code & pipelines**.

Press **Save**, then **Apply** once on both boxes, so their firewalls let them talk (port 8092, from those boxes only). The
first copy takes a few minutes. It is there when it says **complete**.

**When a box dies**, the next one takes over by itself after 20 seconds, usually within half a minute to a minute, and tells
you through [Notifications](help:notifications). You can open the app at any box of the team, or at the team's address: each
one leads you to where it runs. When the old box comes back, it sees that the app has moved, puts its old data aside and
becomes the copy.

**Move it here** moves an app on purpose, for example before you open a box. It pauses for some seconds and loses nothing.

**An app that hangs** is restarted first. If that does not help, it moves to a box with a complete copy, at most once in 6 hours.

- **What a sudden death can cost**: a change saved in the very last moment before it (well under a second for the database, up to
  some seconds for files). A move on purpose costs nothing.
- **MySQL, MariaDB, MongoDB** and the like are not copied live; the page says so. Use [Backup](help:backups) for them.
- **An app on a SQLite file**, or one that keeps its data in files of its own, can be *ready to take over*, not *work along*:
  only one box can write such a file.
- **Both boxes were off** and only the one with the copy came back: it waits, because its copy may be older. If the other one
  stays away, press **Take over now** there.
- **Two boxes that lose sight of each other** but both still reach your router may both run the app. When they meet again, the
  one that took over counts, and what the other wrote meanwhile lies aside on it (the folder `ehs-aside` next to the app's
  volume). Three boxes, or a short cable between two, make this very unlikely.
- An app's **port on the internet** moves along, but the new box needs an **Apply**. A public address through TapTap has to be
  switched on again there.

> **Tip:** Try it once on a quiet evening: unplug the box and watch the app come back.

## TapTap with a team {#team-taptap}
<!-- pages: /team/ · keys: taptap team main backup one router two routers face tunnel failover taptap sees -->

You choose how TapTap sees the team (**Team settings › TapTap**):

- **One face** (the usual choice): TapTap sees *one* router. The box that is main runs the TapTap link and the TapTap
  tunnel; the others keep the same TapTap token and tunnel key, ready. When the main changes, the new main starts
  the link and the tunnel with that same identity — TapTap only sees a short pause, and nothing needs doing in TapTap.
  The card of the box holding the link says **TapTap sees this box**.
- **Each box on its own**: connect each box to TapTap separately; each is a router there. Every heartbeat
  tells TapTap the team's shape (which box is main, which are backups or sharing, and whether each is online), so TapTap
  can show how they work together.

## Partners and branches {#team-partners}
<!-- pages: /team/partners/ · keys: partner branch another site roaming code works everywhere cache copy vouchers share partnership other business -->

A **partner** is a box at another site — your branch across town, or a business you work with. Each keeps doing all its
own work with full functions; on top of that, they keep copies of each other's vouchers and plans:

- **Their codes work here.** A customer with a code bought at the partner can log in here. Their minutes are counted here
  and go back to the partner, so the code ends when its time is used up — at whichever site.
- **A code sold a moment ago works too.** When someone types a code this box doesn't know yet, it asks its partners at
  once (2 seconds at most) and takes the code from the one that knows it.
- **Kept apart.** A partner's plans are never sold here. Its vouchers carry its name, and a partner only ever gets this
  site's vouchers and its own — never a third site's. Each side chooses, per partner: **They keep a copy of my vouchers
  and plans** and **I keep a copy of theirs**.

Pair a partner with **Pair & invite › Invite a partner** when the boxes can reach each other (same network, a VPN, or a
public address); one side reaching the other is enough. For sites that cannot — the usual case — use **Invite through
the relay** (next tip).

**Partners & branches** shows, for each partner, how many of its codes are kept here and how many of yours it
holds.

## Partners at other sites, through the TapTap relay {#team-relay}
<!-- pages: /team/tunnels/ /team/pair/ · keys: relay taptap relay partner branch other site no public ip nat 4g port forward tunnel wireguard across internet -->

Two sites usually cannot reach each other: a 4G router, carrier NAT, no public address. Partners then meet on a
**relay**, through **tunnels of their own**:

1. In **Boxes together › Tunnels & relay**, choose the relay: the **TapTap Network relay** (it uses this box's TapTap
   connection), **your own** ehs-relay (its address and secret), or none. This is the team module's own setting.
   The phone app keeps its own relay settings; **Use the phone app's relay settings** copies them over if you want the
   same relay. **Test the relay** checks that it answers.
2. In **Pair & invite**, press **Invite through the relay**. You get a long invite and a short **code**. This box's end
   of the tunnel comes up at once and waits.
3. Send the invite to the other site (WhatsApp, email…) and **read them the code on the phone**. Without the code the
   invite cannot be opened, so a forwarded message alone is useless.
4. On the other box, open **Pair & invite**, paste the invite, type the code and press **Join**. It brings up its end
   and pairs through the tunnel.

Each partner pair gets its **own WireGuard link on both boxes**: its own interface (`ehs-p…`), its own keys, and one
address each way. It is not a "phone" of the phone app, and nothing of it appears on the phone app's page. Heartbeats,
copies and the codes asked live travel inside it. The relay, TapTap included, only forwards encrypted packets it
cannot read or change.

Through its link a partner reaches **only the box-to-box page** of the other box (ports 80/443). It never reaches the
office network, the internet through the box, or SSH. The firewall closes everything else on `ehs-p…` links.

**Tunnels & relay** draws each link — this box, the relay, the partner — with when it last spoke and the traffic
both ways. **Restart** writes a link again. An invite nobody used closes its end and frees the relay ports after 20
minutes, or at once with **Cancel the invite**. **Unpair** on either side closes both ends. Turning the module off
stops every link.

## Get back what a box lost {#team-recover}
<!-- pages: /team/partners/ · keys: recover missing restore lost vouchers offline came back old backup check with caches partners missing data -->

A box that was off for a while, or was restored from an older backup, may be missing vouchers sold since — or minutes
used since. Its partners (and team members) hold copies:

- When the team service starts after the box was away, it **checks with every partner** by itself.
- **Check for missing** on a partner does it now.

Vouchers missing here come back, and usage this box had counted and lost is taken back as its own. **What happened**
says what came back, for example *3 missing record(s) brought back*.

## Try a failover safely {#team-drill}
<!-- pages: /team/settings/ · keys: test failover drill try step aside switch over make main hand over -->

On the main, **Failover drill: step aside for 2 minutes** makes it stand by. The backup takes over, the routers are
re-pointed and (with one face) TapTap moves to the backup; after 2 minutes the main takes over again. Watch it happen
in **What happened**. **Make this box the main** gives a box the lowest priority, so it leads from now on.

## What travels, and what does not {#team-limits}
<!-- pages: /team/ · keys: what is copied synced replicated limits not copied resellers payments settings -->

- **Between team members:** plans, voucher batches, vouchers (with their usage), members, MAC rules, MikroTik routers,
  sales, RADIUS sessions on the MikroTik routers, deletions, and (with one face) the TapTap link.
- **Between partners:** plans and vouchers, their usage, and deletions — nothing else.
- **Web apps** you chose under **Web apps on the team**, with their data and code.
- **Not copied:** the box's own hotspot sessions (customers of the box itself as a gateway), resellers and their
  wallets, mobile-money payments, and the box's settings. Partners talk to the box they were paired with; in a team,
  pair partners with the main.
- A code that exists at two sites as two *different* vouchers is never merged: **What happened** reports it as a
  conflict, and the other site's one is not used here.

## A copy of a web app does not get ready {#team-apps-trouble}
<!-- pages: /team/apps/ · keys: copy not complete port 8092 apply firewall another web app called starts over -->

- **It did not hand over a file on port 8092**: press **Apply** once on both boxes.
- **This box has another web app called…**: two different apps with one name; rename or remove one.
- **Its database is being copied** for long: a big database takes its time; it follows live once that is done.
- **Starts over: it was away too long**: the copy was off so long that the changes it missed were gone; it copies again by itself.

## The other box shows as quiet {#team-trouble}
<!-- pages: /team/ /team/tunnels/ · keys: offline quiet not answering refused heartbeat team service not running clock forbidden -->

- **Team service not running**: run `sudo systemctl enable --now ehs-team`, then `sudo systemctl status ehs-team --no-pager`.
- **It does not answer**: the other box is off, unplugged, or a firewall blocks its web port (443 or 80).
- **It refused this box**: it was unpaired on the other side, or the clocks differ by more than 5 minutes.
- **Nothing answers for boxes there**: the module is off on the other box, or the address is not an EasyHotSpot box.
- **The tunnel through the relay did not answer**: the inviting box is offline, the invite is older than 15 minutes,
  or the relay is not working (**Tunnels & relay › Test the relay**). **Tunnel addresses already used**: make a new
  invite (each invite picks new addresses).
- **via TapTap relay · tunnel quiet**: the other site is offline, or its internet is down; it catches up when it is back.
