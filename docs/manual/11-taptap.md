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

IP bindings made from TapTap show on [IP bindings](help:ip-bindings) marked **TapTap**, and there you can give them an
end. Bindings made on the box show in TapTap with their end in the comment.

## TapTap members log in on every router {#taptap-members}
<!-- pages: /hotspot/members/ · keys: members not connecting wrong username or password chap pap radius taptap member login hashed password voucher ended expired member any router -->

TapTap members log in with their username and password on the box's pages and on every MikroTik that asks the box
(RADIUS). MikroTik login pages, TapTap's included, send the password scrambled with a one-time key (CHAP). Only the
password itself can check that, so the box keeps each member's password encrypted with its own key, next to the
usual one-way copy.

- **Older members.** Members saved before this update have only the one-way copy. The box learns the password from
  the code the member first came in as, or from a plain login on the box's own page. It also asks TapTap at its
  next check-in, and TapTap sends the passwords its own routers use. On [Members](help:members), the **Any router**
  column shows ✓ when the member's password works on every router.
- **Members who came in as codes.** A TapTap member that once was a code keeps that old code hidden, so it can never
  start again as new. Logins with that name are now the member's, so the member no longer sees *This voucher ended*.
- **Router test.** Type the member's username in the router test: it shows the member, their time, whether every
  router can check their password, and what the box would answer.

## TapTap keeps the time {#taptap-clock}
<!-- pages: /hotspot/members/ /hotspot/vouchers/ · keys: member time ended early expired wrong end time taptap clock correct time ehs-ends box in charge offline -->

TapTap is in charge of the time of its vouchers and members, and the box follows TapTap's clock exactly:

- **Exact ends.** With every change TapTap sends the end of a voucher in use or of a member. For a code not used
  yet, it sends the code's time, which starts at the first login. A member is no longer told *expired* while TapTap
  still gives them time. That happened when the box worked the end out from an old copy of its usage counter.
- **TapTap corrects.** At every check-in the box tells TapTap the ends it keeps for the TapTap customers online now,
  and for anyone it refused for time a moment ago. TapTap puts right any end that differs, within a minute. A sync
  checks every member and code.
- **When TapTap is out of reach,** the box is in charge. Codes first used on the box start their time there, every
  end is kept, and *Add time* on a TapTap code works on the box. While TapTap answers, add time in TapTap instead:
  the change reaches the box at once.

## TapTap shows the lines of the MikroTik your customers use {#taptap-upstream}
<!-- pages: /mikrotik/ · keys: taptap load balancing lines gateway control room customers on lines not placed out of use single wan enp0s31f6 mikrotik ether1 ether3 port which line which port upstream -->

When customers connect through a MikroTik the box manages, their traffic leaves through the MikroTik's internet
lines, never through the box's own uplink. TapTap used to show only the box's side: one line *out of use*, with every
customer *not placed yet*.

Now the box reads that router once a minute, during the check it already makes, and sends TapTap what it found:

- **The router's lines:** ports, DHCP and PPPoE clients, addresses, routes, the load balancing rules and NAT. Each
  line's speed now is included. Passwords and secrets are never sent.
- **Who is on which line and port:** the line each customer's connections leave through, and the port of the router
  they are plugged into or connected to. Customers of the box's own hotspot are placed on the line the box itself
  uses.
- **The load balancing set up on the box:** the method and the weights, so TapTap shows the share each line should
  carry next to the share it carries now.

TapTap's **Gateway control room**, **Customers on lines**, Internet lines page, network map and traffic history
for the box then show that router's lines, drawn as *customers → the box → the MikroTik → its lines*. Only the
router that carries most of the box's customers is sent. Changes to those lines are made on the box, under MikroTik
› the router › [Load balancing](help:mikrotik-balance); TapTap points there instead of changing them itself.

## Batches made on the box appear in TapTap {#taptap-batches}
<!-- pages: /taptap/ · keys: sync batches sales vouchers taptap reports minute -->

Vouchers the box makes itself — its own batches, the counter, resellers, mobile-money sales, the phone app — show in
TapTap within about a minute, filed as one TapTap batch per box batch with the same name, plan and price.
When a batch or a code changes plan on the box ([Change the plan](help:plan-swap)), TapTap's batch and codes follow.
When TapTap changes the plan of a batch the box made, the box follows with its own rules: codes not sold yet take
the new price, and codes in use keep their time left.

## TapTap's Portal Studio pages and Voucher Studio designs {#taptap-designs}
<!-- pages: /hotspot/designs/ · keys: portal studio voucher studio designs pages taptap page on box restore default -->

When TapTap puts its pages "on its routers", the box keeps them in its library and customers see the newest at once.
TapTap's *Restore MikroTik default* brings EasyHotSpot's own page back. Voucher Studio designs arrive by themselves and
print the box's own codes. Details: [Portal & voucher designs](help:portal-designs). MikroTiks the box runs can show
the same page — see [The login page on the router](help:mikrotik-portal).

## Ask TapTap support — a person answers {#taptap-support}
<!-- pages: /help/support/ · keys: help support ask question stuck problem contact taptap support request ticket answer phone whatsapp urgent -->

Stuck? Press **Help** (or `?`) on any page and choose **Still stuck? Ask TapTap support**, or open
[[System › Ask TapTap support]]. Say what is wrong in your own words, pick what it is about and tick **My customers
can't get online right now** when it is urgent. Leave a phone or WhatsApp number so support can call you.

The request goes to the TapTap support team at once — the box does not need to be connected to a TapTap account. With it
goes the box's **health report** (version, updates, internet links, load and recent alerts; *See exactly what the report
says* shows it before you send). It never carries customer data: no names, voucher codes, phone numbers or sites visited.

TapTap's answer comes back to the same page, the **Help** button shows a badge, and a notification appears. Answer back in
the same conversation, and press **It's solved** when it is. No internet right now? The request waits on the box and
goes by itself as soon as the line is back.

> **Tip:** Administrators see every request of the box; other people see their own.

## On TapTap's map of boxes {#taptap-fleet}
<!-- pages: /taptap/ · keys: fleet map check in online up to date version location where box taptap sees privacy switch off -->

Every 10 minutes the box checks in with TapTap, connected to an account or not: that it works, its version, whether it is
up to date (or downloading, ready, failed…), its uptime and load, which internet links are up and **how many** customers
are online — never who. TapTap places it on its map of EasyHotSpot boxes from the internet address it calls from
(about city level), so TapTap support sees every working box and which ones need an update before you have to ask.

[[TapTap Network › Connect to TapTap]] shows how TapTap sees the box (**Up to date**, **Behind**…), where it places it,
and *What exactly is sent*. **Check in now** sends at once. An administrator can **Switch off** the check-in: the box
then leaves TapTap's map and sends nothing except the help requests you write yourself. TapTap support can also ask the
box to look for updates — it then checks its own update source, as it always does.

## Your business in TapTap, and TapTap's prices on the box {#taptap-data}
<!-- pages: /taptap/ /hotspot/plans/ · keys: taptap data sales numbers prices plans no price taptap says use it routers brain -->

With every check-in the box also sends **its hotspot in numbers** — customers online now, vouchers by state, sales today
and over 7 and 30 days, plans (and how many have no price), members, its MikroTiks — and which MikroTiks it is the brain
of. Totals only, never a customer, a code or a phone number. TapTap shows them on the box's page. Switching the check-in
off stops them too.

TapTap answers with **your TapTap account's plans and prices**. A plan on the box without a price takes TapTap's at
once. A plan whose price differs keeps yours and shows **TapTap says …— use it** on the Plans page; one click takes
TapTap's. **Prices from TapTap** on the Plans page asks at once — and also reads the price a router profile carries
itself (a Mikhmon script, "price 25" in its comment).

**Plans follow TapTap, like on a MikroTik.** A box plan with the name of one of your TapTap plans is linked to it
(the card shows *follows TapTap*). Then:

- **switched off in TapTap** → off on the box too: not sold, not on the portal (codes already sold keep working);
  **switched on again** → on again;
- **deleted in TapTap** → deleted on the box: at once when nothing uses it, else into the **bin** with its vouchers,
  until you delete it for good there (the books keep every sale);
- **restored in TapTap** → out of the bin again; **deleted for good in TapTap** → deleted on the box too.

Only a change made in TapTap is followed: a plan you switch off on the box (**Disable** on its card) stays off until
its state in TapTap changes.

**Deleted on the box → deleted in TapTap too.** A plan, voucher or member you delete on the box is sent with the next
check-in and done TapTap's way: an unused code goes to TapTap's bin (its sale leaves the books there); a used one is
never deleted in TapTap — it is switched off; a plan goes to TapTap's bin with its unused codes, or is switched off
while codes of it are still in use (and deleted when you delete it for good here). [[TapTap Network › Connect to
TapTap]] › *Deleted here, deleted in TapTap* lists each one with TapTap's answer. What TapTap deleted itself is never
sent back. A voucher or member deleted in TapTap is removed from the box as from any router. Members on a plan stop a deletion — the card says *deleted in TapTap — waiting* until
they are moved. A box moved to another TapTap account deletes nothing.

## The box as the brain for TapTap's changes {#taptap-brain}
<!-- pages: /mikrotik/ · keys: taptap changes through the box brain handed apply ask refuse versions undo outside change voucher -->

When TapTap also manages a MikroTik the box is the brain of (TapTap's own Link script on it), two managers change one
router. Now TapTap knows which of its routers the box manages (from the check-in), and:

- **voucher work goes straight to the router** — codes, logins, kicks, extensions: a customer is waiting;
- **everything else is handed to the box** — plans, speeds, ports, firewall, the login page, restarts. The box applies it
  through its own connection, keeps a **version before and after**, and TapTap shows the box's answer as the result.

On the router's **TapTap** tab you choose: **apply** them (default), **ask me first**, or **refuse** them. A change that
would cut the box off or wipe the router (a reset, the box's own login, RADIUS, the API) always waits for you. A change
made on the router some other way — not through the box, and not voucher work — is listed there too, with **Undo** (only
the menus it touched are put back, with the router's 5-minute safety switch).

If the box goes silent for 30 minutes, TapTap reaches the router directly again: nothing ever waits on a box that is off.

## Lend disk space to the TapTap CDN — and be paid for it {#taptap-cdn}
<!-- pages: /cdn/ · keys: cdn content delivery network cache disk space lend paid earn payout tier wave credit encrypted fill quiet peers boxes nearby update cache windows updates partner videos port 7480 disks second disk usb ssd hdd choose disk unplugged failing smart remove disk not paid payments off bonus -->

TapTap runs a content network on the EasyHotSpot boxes. A box that takes part keeps files close to the people who use
them — EHS apps, EasyHotSpot updates, partner videos and courses, the big Windows, Android, Apple and game updates —
and TapTap pays its owner each month for what it delivered.

1. Switch the **TapTap CDN** module on ([[System › Modules]]), open [[TapTap Network › TapTap CDN]], tick **Take part**,
   choose the space to lend on the box's own disk (at least 20 GB in all to be paid) and how to be paid, then press
   **Apply** — it starts the CDN service and opens its port. Other disks can be added next (below).
2. **When it fills:** only when the internet line is quiet — your customers use less than the share you set (30 % by
   default), or in the hours you choose. Filling never takes more than half the line (or your limit), and stops by
   itself when customers come back. If the line's speed was never set ([[Network › WAN & load balancing]]), the box
   fills at night or when at most three customers are online.
3. **Where from:** TapTap gives the fastest sources first — boxes nearby that have the file (it measures how fast each
   box filled another), other CDNs TapTap works with, the origin — and the box takes pieces from several boxes at
   once. The origin only stands in when no box nearby can give it. A new file crosses the internet once per town: one
   box brings it from the origin, the others of the town wait for it, then fetch it from that box.
4. **Checked against the company's file:** TapTap takes the fingerprint of every file at the company's own server
   (TapTap, GitHub for EasyHotSpot updates, Microsoft, Google, the partner…). Every 1 MiB piece the box receives is
   checked against it before it is kept; a box that sent a wrong piece is not asked again. A finished file is checked
   as a whole too.
5. **Encrypted on the disk:** each file is kept encrypted with its own key. The keys come from TapTap and stay in the
   box's memory — gone at power-off; the disk alone shows nothing. Boxes pass pieces to each other still encrypted.

**Which disks:** under **Disks lent to the CDN**, press **Add a disk** and choose: the box's own disk, a
[[Files › Drives|File-server drive]] (its files stay — the CDN gets a folder of its own), a disk that is already
mounted, or a new USB or SATA disk — used as it is, or erased and prepared for the CDN (type its size to confirm).
Network shares are not offered: the CDN needs a disk in the box. For each disk you set how much to lend and how much
must always stay free (the box's own disk always keeps a tenth free for the hotspot), and the box measures how fast it
reads and writes.

- **Fast and big:** with an SSD and a big hard disk, popular files (updates, apps, what your customers download) live
  on the fast one and big quiet files on the big one. The box decides from the speed it measured; under **Change** you
  can choose for a disk yourself. When the line is quiet, a file that became popular moves to the fast disk.
- **Unplugged:** noticed within a minute. Its files are not offered while it is away and come back with it; after an
  hour away TapTap is told they are gone (and plans them again). An empty folder where the disk should be is never
  filled — the box would be filling its own disk.
- **Failing:** when the disk's health check (SMART) warns, it takes nothing new and its files move to the other disks;
  you get an alert. Replace it when you can.
- **Removing one:** **Stop lending it** moves its files to the other disks when the line is quiet (or drops them when no
  other disk has room), then releases it — a disk the box prepared for the CDN is unmounted, safe to unplug. **Drop
  its files now** releases it at once.

**Who it serves:** your own customers (TapTap sends them to your box when they open a CDN link — the download runs at
Wi-Fi speed and uses none of your internet line), and other boxes nearby (only with TapTap's ticket, never while your
own customers need the line, and within the limit you set). Other boxes can reach yours when it has a public address,
or when it opens **TCP port 7480** on your internet router by itself (UPnP / NAT-PMP) — otherwise open it by hand; the
**Check** button says which. A box others can't reach still serves its own customers and is paid for that.

**Updates:** every approved EasyHotSpot update is on the CDN. The box's updater uses the copy that came from a box
nearby — but only after checking it itself with TapTap, as the update system (root) — and else GitHub, as always.
With the **Proxy & cache** module's update cache on, the Windows, Android and Apple updates your box keeps go to other
boxes once TapTap has checked them against the vendor, and the ones other boxes kept come into your update cache.

**Paid by tier:** what the box delivered in a month that TapTap can prove — downloads TapTap sent to it, and fills
another box signed for — reaches a tier (for example 10 GB, 50 GB, 200 GB…), and the highest tier reached is paid,
if the box was there at least 90 % of the month. You choose **TapTap credit** (it pays this box's module subscriptions
first, as soon as you order) or **Wave** (to your number). The page shows the month so far, the next tier and your
payouts.

**When TapTap is not paying:** TapTap may run the CDN without payments for a while (for example a free first month),
or not pay a particular box. The month tile then says **not paid** and why. Your box keeps delivering and every month
is still counted — TapTap can pay a counted month later. A box TapTap needs in a particular place may get a bonus on its
tier, shown on the same tile.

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
