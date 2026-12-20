---
title: Hotspot & vouchers
icon: bi-ticket-perforated
summary: Plans and prices, making and selling vouchers, who is online, members, free trials and the walled garden.
pages: /hotspot/
---

The hotspot is the business: customers join your Wi-Fi, see the login page, type a voucher code (or buy one with
mobile money) and are online until their time or data runs out.

## Create or change a plan (price, time, speed) {#plans}
<!-- pages: /hotspot/plans/ · keys: plan price pricing package bundle speed kbps burst data cap minutes hours day week month change price -->

Open [[Hotspot business › Plans]] and press **Add**, or click a plan to change it. A plan sets:

- **Type** — *online time* (counts only while the device is connected), *calendar time* (runs from the first login,
  for example "1 day"), or a *data bundle*.
- **Minutes** and **validity days** — the time on the code, and a hard expiry after the first login for any type.
- **Price** — what the customer pays.
- **Download / upload speed**, and **burst**: let a device borrow idle bandwidth up to a higher speed.
- **Data cap** (0 = unlimited) and **fair-use slow-down**: after this much data the speed drops instead of cutting
  the customer off.
- **Devices** — how many devices may share one code at the same time.
- **Hours** — a night or happy-hour plan, for example usable only 22:00–06:00.
- **Networks** — limit a plan to some hotspot networks (blank = all).

Changing a price only affects codes sold from now on. Terminal: `ehs plan list`, `ehs plan add "Day" 25 1440 --type validity`.

## Make a batch of vouchers {#generate-vouchers}
<!-- pages: /hotspot/vouchers/ · keys: generate batch vouchers codes create make print reseller cash sale how many -->

1. Open [[Hotspot business › Vouchers]] and press **Generate batch**.
2. Choose the **Plan** and **How many** (up to 20 000 in one batch), and give the batch a **name** you will recognise.
3. Optional: a **code length**, a **note**, or **For reseller** — tick *Charge the reseller's wallet* to bill them at
   their discount.
4. Tick *Record as a cash sale now* if you were paid for the whole batch today. Otherwise each code counts as a sale
   when it is first used.
5. Press **Generate**. The batch page opens, ready to print.

Codes avoid look-alike characters (no 0/O, no 1/I). The code format — length, digits or letters, prefix — is set in
[[Hotspot business › Hotspot settings]]. Terminal: `ehs voucher gen "Day Pass" 100 --pdf /tmp/day.pdf`.

## Print vouchers {#print-vouchers}
<!-- pages: /hotspot/vouchers/ /hotspot/batches/ /hotspot/designs/ · keys: print pdf a4 slips qr csv design card printer thermal -->

On a batch's page:

- **Print A4 (PDF)** — EasyHotSpot's slips, with a **QR code** customers scan to log in without typing.
- **Other designs** — print the same codes on a card design (for example one made in TapTap's Voucher Studio). See
  [Portal & voucher designs](help:portal-designs).
- **Print · (printer name)** — sends it straight to a printer on the box's print server, when it is on.
- **CSV** — the codes as a spreadsheet, for your own printing.
- **Disable unused** — takes back every code of the batch nobody has used yet (lost or stolen slips).

QR login can be turned off in [[Hotspot business › Hotspot settings]] (*QR code login on printed vouchers*).

## Sell one voucher at the counter {#sell-one}
<!-- pages: /hotspot/vouchers/ · keys: sell one counter shop receipt thermal 58mm cash customer phone print receipt -->

Press **Sell one** (on the Vouchers page, or the phone app's *Sell*). Pick the **plan**, add the customer's phone
number if you like, and press **Sell & print**: the box makes one code, records the cash sale and prints a 58 mm
receipt. Shop staff with the *Operator* role can do this without seeing anything else on the box.

## Look up, extend or block one code {#voucher-detail}
<!-- pages: /hotspot/vouchers/ · keys: find code search voucher add time extend disable enable lock device free slots refund cash sale -->

Search for the code on [[Hotspot business › Vouchers]] and open it. You see its plan, time and data left, the
devices that used it, its sessions and its guard log. From there:

- **Add time** / **Add data** — give a customer more (a complaint, a power cut). It goes on top: the time already used
  stays counted. An ended code works again at once.
- **Extend the calendar** — for plans that run on the calendar (a day, a week), move the end date.
- **End now** — the code stops at once, leaves every router and its devices are logged off.
- **Reopen** — an ended code that still has time left (you ended it, or its calendar was moved) works again.
- **Give it again as new** — only for a code you sell a second time: its old use stops counting everywhere. Type the
  code to confirm.
- **Disable** / **Enable** — block a code at once; anyone using it is logged off. Enabling an ended code doesn't bring
  it back: add time for that.
- **Free device slots** — let a customer move the code to a new phone.
- **Record cash sale** — mark an unsold code as paid now.
- **Change plan** — move this one code to another plan. See [Change the plan](help:plan-swap).

Terminal: `ehs voucher show CODE`, `ehs voucher disable CODE`.

## Change the plan of a batch or of one voucher {#plan-swap}
<!-- pages: /hotspot/batches/ /hotspot/vouchers/ · keys: change plan swap plan move batch another plan upgrade downgrade price reprice undo taptap profile in use time left -->

On a batch's page press **Change plan**: the whole batch moves. On a voucher's page, **Change plan** moves only that
code. Pick the new plan; before you press the button, the window shows exactly what will happen:

- how many codes move;
- how many take the new price;
- the value of the unsold stock before and after;
- for codes in use, the time each has left now and after;
- who is online and gets the new speed at once.

**Codes not used yet** become the new plan fully: its time, data, speed and devices. They also take its price while
they are not sold. Untick **Codes not sold yet take the new plan's price** to keep their prices. A sold code always
keeps the price it was sold at.

**Codes already in use.** You choose:

- **Leave them**: the default for a batch. They finish on their plan, as sold.
- **Move, keep their time**: the time left stays the same; speed, devices and data become the new plan's.
- **Move, new plan's time**: the new plan counts from their first login; what they used stays counted.

A code that the new plan would leave with no time or data stays on its plan. A plan change never cuts anyone off.
Customers online now get the new speed at once, on the box and on MikroTiks (over RADIUS). Ended codes, and codes
TapTap removed, are never moved.

**Undo.** The batch page lists its **Plan changes**. A voucher's page shows a change that affected it. Press **Undo**
within 30 days to put the codes back on their old plan. A code that changed since (moved again, ended) stays as it
is, and one sold since keeps its price. Only the latest change of a batch can be undone.

**TapTap.** TapTap sees the change within about a minute: each code's plan and price, and the batch's plan. When
TapTap changes the plan of codes the box made, the box applies the same rules. Codes made on TapTap show **change it
on TapTap**: TapTap decides their plan, and the box follows. Routers that keep copies of the codes get the new
profile at once.

In the terminal:

```
ehs batch list
ehs batch plan "Shop A" week --dry-run          # only says what would change
ehs batch plan "Shop A" week --in-use keep      # also the codes in use, with the time they have left
ehs voucher plan K7Q2M9 "1 hour" --keep-price
ehs batch plans "Shop A"                        # the changes, and which can be undone
ehs batch undo 3f9a1c2e
```

## Ended vouchers stay ended — the voucher guard {#voucher-guard}
<!-- pages: /hotspot/guard/ /hotspot/vouchers/ · keys: voucher guard ended expired used up came back new again reset new router replaced restored backup taptap remove add reset counters end voucher never again add time renew reopen -->

Once a code has ended — its time or data used up, or its calendar over — it stays ended until **you** decide
otherwise. [[Hotspot business › Voucher guard]] shows what the guard did and lets you look up any code's story, even
one that was deleted.

- **Usage only grows.** Nothing can put a code's used time back to zero — not a router sync, not TapTap, not an older
  screen or app. Added time goes on top of the plan.
- **An ended code leaves every router within seconds**, and its devices are logged off. A customer who tries it again
  sees *"This voucher ended on 3 Dec at 18:20 (time used up). Ask the shop to add time."*
- **New or replaced routers are checked first.** The first time the box reaches a router — a new one, one reset, or
  one restored from an old backup — it reads every hotspot user on it. Ended codes are taken off. Use the router
  counted by itself is put on the code. In *the box decides* mode, valid copies are removed too, because a user on
  the router skips the box. The **First look** card shows what it found. After that, every router is checked every 5
  minutes.
- **Use the box missed is caught.** Every router's own counters are kept in a ledger. If a router counted more than
  the box recorded, the difference goes on the code. This covers a login shorter than a minute, use while the box
  couldn't reach the router, or backup codes used while the box was off.
- **TapTap can't recycle codes.** Removing a used code in TapTap hides it, but the box keeps it. Adding it again
  brings back the same code with its old use. Deleting a used code leaves a mark, so it can't be made again as new.
  Raising a code's time limit in TapTap counts as adding time. Resetting its counters asks you first; change that
  under **When TapTap resets a code**.
- **Only you bring a code back:** open it and use **Add time**, **Add data**, **Reopen** or **Give it again as
  new**. Every decision is logged with your name.

Press **Check the routers now** to run the check at once, for example right after you plug in a new router.

## See who is online and log someone off {#sessions}
<!-- pages: /hotspot/sessions/ · keys: sessions online now users connected kick log off disconnect active clients resync -->

[[Hotspot business › Sessions]] lists everyone online now: the code or member, device, address, network, time and
data used, and their speed. It updates itself. Log one off with **Disconnect** on their row; **Resync** checks the list
against what the box's firewall really lets through.

[[Overview › Live traffic]] shows who uses the most bandwidth right now. Terminal: `ehs session list`,
`ehs session kick 10.10.0.23`, or `ehs top` for a live view.

## Members: username and password accounts {#members}
<!-- pages: /hotspot/members/ · keys: members subscribers monthly username password account expiry renew cap -->

For regular customers who pay monthly, create a **member** in [[Hotspot business › Members]]: a username, a password,
a plan, an expiry date (blank = no expiry) and caps. Their usage counters start again at each renewal. Members log in
on the same login page with *I have a username and password*. Turn member logins on or off in
[[Hotspot business › Hotspot settings]].

## Stop shared member logins — Wi-Fi router lock {#member-wifi-lock}
<!-- pages: /hotspot/members/ · keys: member shared sharing password lock router wifi mac ip nat learn refuse disconnect stolen sales -->

Members who give their username and password to friends cost you voucher sales. Lock a member to **their own Wi-Fi
router**: the login then works only through it.

- **Why it works:** a home or shop router plugged into your hotspot network reaches the box with *its own* MAC and
  IP address, because the router does NAT. Every phone behind it shows up with that MAC and IP. Anywhere else, the
  member's login is refused with a clear message.
- **Set it up:** open the member in [[Hotspot business › Members]]. Under **Wi-Fi router lock**:
  1. Choose how the router is recognised:
     - **MAC address** (recommended — it never changes);
     - **MAC and IP address** — give the router a fixed IP first;
     - **IP** — a single IP, a network such as `10.5.60.0/24`, or a range such as `10.5.50.10-10.5.50.20`.
  2. List their router(s), one per line, with an optional `# name`, for example `1C:3B:F3:12:AB:7E  # Home`.
     You find the router's MAC in [[Hotspot business › Sessions]] while the member is online.
- **Learn it:** leave the list empty and tick **Learn the router of the next login**. The place of their next
  login becomes theirs, using what the box itself sees, never what a phone claims.
- **When you save,** the member's sessions open anywhere else end at once. A member who later leaves their router
  has to log in again, and that is refused. The same check runs for members logging in on a MikroTik this box
  controls.
- **Refused logins:** the member's page counts them and shows the last one (when, MAC and IP), which is your
  evidence when you talk to the member.

> **Note:** Members who connect straight to your own Wi-Fi (no router of their own) are recognised by their phone
> instead. List each of their devices, or don't lock them. TapTap members on this box are locked from TapTap
> (*Members › Wi-Fi lock*).

## Family plans — the membership stays with the family {#family-plans}
<!-- pages: /hotspot/family/ /hotspot/plans/ · keys: family plan shared password sharing devices seats registered home away data mb roaming lost sales half devices offline buy voucher member share -->

A member who gives the password to friends lets them use it everywhere your Wi-Fi reaches: each of them is a voucher
not sold. A **family plan** keeps the membership with the family:

- **Registered devices.** The plan's **max devices** become seats. A device takes a free seat at its first login. When
  all seats are taken, a new device is refused ("buy a voucher"), except that **one** device may replace the least
  used one every **7 days** (a lost phone, a new laptop). A seat not seen for 21 days frees itself.
- **Home works as usual.** Home is where the member is registered: a MikroTik router or a network of this box. It is
  learned at the member's first login, or set on the member's family page.
- **Away data.** Anywhere else on your Wi-Fi the family uses its **away data**, for example 500 MB every 30 days.
- **When the away data is used up**, until it refills:
  - away from home, the login is refused: *buy a voucher to browse here*;
  - at home, only **half the devices** (the % you set) keep working. These are the devices that use the most data
    **at home**: the family. A friend who got the password uses it away. The other devices are offered vouchers
    like any customer.
  - Open sessions are cut the moment the away data runs out.

**Turn it on:** [[Hotspot business › Plans]] › a plan › **Family plan**. Set the devices (max devices), the
away data, how often it refills, the % of devices that keep working, and how often a device may be replaced.
Members on that plan follow the rules from their next login. Their devices register themselves; nothing to type in.

**Watch it:** [[Hotspot business › Family & sharing]] lists every family membership with a **sharing score** and its
reasons: unregistered devices that tried this week, device changes, the share of data used away, places seen. The
most likely shared come first. A member's **Devices** page shows each device's data at home and away, which ones
keep working at home (★), and what happened. From there you can:

- name a device;
- **pin** a device (it always keeps working at home);
- **free** a seat (the device is signed out);
- set their home;
- give more away data, or refill it.

> **Tip:** Phones that change their private Wi-Fi address every few weeks (iPhone *Rotate Wi-Fi address*) take a new seat
> each time. Ask families to set *Private Wi-Fi address* to **Fixed** for your Wi-Fi, or pin their phones. Combine with
> the [Wi-Fi router lock](help:member-wifi-lock) when a family has its own router.

## Free trial minutes {#free-trial}
<!-- pages: /hotspot/settings/ · keys: free trial minutes test try per day per device -->

In [[Hotspot business › Hotspot settings]] turn on **Free trial**, then set the minutes, how many trials each device
gets per day, and the trial's speed. The login page then offers *Start free trial*; each device can only use its
trials once a day.

## Hotspot settings that matter {#hotspot-settings}
<!-- pages: /hotspot/settings/ · keys: idle logout auto login returning devices mac bind wrong code attempts code length charset prefix portal host qr online purchase -->

[[Hotspot business › Hotspot settings]]:

- **Idle logout** — time plans stop counting when the device has been quiet this long (0 = never).
- **Auto-login returning devices** — a device with time left is let back in without typing the code again.
- **Bind sessions to the device** — a logged-in address only works from the device that logged in, which stops
  people copying someone's address to ride on their time.
- **Wrong codes before a pause** — after this many wrong codes a device waits 10 minutes (stops guessing).
- **Code length, characters and prefix** — for new vouchers.
- **Member login**, **Buy with mobile money on the portal** and **QR code login** — switch each one on or off.
- **What customers see** — which login page the box shows: see [Portal & voucher designs](help:portal-designs).

## Let people reach a site before they log in (walled garden) {#walled-garden}
<!-- pages: /hotspot/walled/ · keys: walled garden free sites before login allow domain whitelist payment wave modempay -->

Add a domain (`wave.com`, `*.modempay.com`) or an address/network to [[Hotspot business › Walled garden]]. Customers
can open it before they log in — needed for mobile-money payment pages and your own website. Domains are followed live,
so a site that changes its addresses keeps working.

> **Careful:** don't add big sites such as video or social networks, or customers get them free.

## Let a device in for free, or keep one out {#mac-rules}
<!-- pages: /hotspot/macs/ · keys: mac bypass block whitelist blacklist device free staff printer camera ban -->

[[Firewall › MAC bypass / block]] holds device addresses (MAC):

- **Bypass portal** — the device is online without a code: staff phones, a camera, a point-of-sale terminal.
- **Block completely** — the device can't use the hotspot at all.

> **Note:** Many phones show a different, random MAC on each Wi-Fi network ("private address"). Ask the person to turn
> it off for your network, or the rule won't match.

To let a device in or keep it out **for a while**, or only during working hours, use
[IP bindings](help:ip-bindings) instead: they end by themselves.

## IP bindings: free access, blocks and fixed addresses, with an end {#ip-bindings}
<!-- pages: /hotspot/bindings/ · keys: ip binding ip-binding bindings bypass bypassed blocked regular free access no voucher time limit expire expiry end date until hours working hours staff guest event schedule mikrotik winbox taptap remove disable extend pause timer -->

[[Hotspot business › IP bindings]] shows every binding in one list: on this box's own hotspot and on each MikroTik
(its **IP › Hotspot › IP Bindings**). Next to each one you can see **who made it**:

- **This box**: made on this page or with `ehs binding`.
- **TapTap**: made from TapTap.
- **On the router**: typed in Winbox or in the router's terminal.

You can also see the type (**free access**: online without a voucher; **blocked**: kept off the hotspot; **regular**:
a fixed address, still logs in) and the time it has left, counting down.

**Make one.** Press **New binding**, pick the place, then pick a device the router sees now, or type its MAC or IP
address. Next, choose how long it lasts:

- **For a while**: 30 minutes, 3 hours, 1 day, a week, or your own length.
- **Until a date**: it ends at that date and time.
- **From … to …**: it goes on by itself at the start, for an event or a guest arriving tomorrow.
- **No end**.

Add **only during these hours** for staff: for example 08:00–17:00 on Monday to Friday. The device is free during those
hours and is switched off outside them. An end time earlier than the start runs overnight (22:00–06:00).

The quick buttons at the top fill in the usual cases: a guest for 1 day, staff on weekdays, an event, block for
1 hour, or a fixed address.

**When the time ends**, the box **removes** the binding, or **switches it off** so you can switch it on again later.
Before that, a reminder comes (1 hour before by default) to the person who made it. Each line has **+1 h** and
**+1 day**. Its **⋯** menu can change the end, pause it, end it now or delete it. **Ended in the last 30 days**, below the list, can give one back
for an hour.

**Bindings made elsewhere.** For a binding made on TapTap or on the router, press **Give it an end**. The box keeps
the time and ends it when it comes. Its comment on the router is left as it is.

**If the box is off.** On a MikroTik, a binding made here also gets the router's own timer (**System › Scheduler**,
`ehs-bind-…`), so it still ends on time. Its comment on the router says what it is and when it ends, for example
`EHS #K7Q2M9TX · Guest — room 4 · until 22 Dec 2026 18:25`, so Winbox and TapTap show it too. A binding made outside
its hours sits on the router switched off until the hours begin.

> **Note:** If someone removes a binding on the router, it shows as **Removed on the router** with **Put it back**. A
> device can have one binding per place: if the router or TapTap already has one for it, give that one an end instead.
> A router set to **watch only** is shown but not changed.

In the terminal:

```
ehs binding list [PLACE]
ehs binding add kololi AA:BB:CC:DD:EE:FF --for 1d --name "Guest room 4"
ehs binding add box AA:BB:CC:DD:EE:FF --hours 08:00-17:00 --days mon-fri --until "2027-03-31 18:00"
ehs binding add kololi 10.10.0.250 --type regular
ehs binding adopt kololi AA:BB:CC:DD:EE:FF --for 1w --then off
ehs binding extend CODE 2h  ·  pause CODE  ·  resume CODE  ·  end CODE
```

On this box a binding needs the device's MAC address: free access or blocked. On a MikroTik it can also be an IP
address, a regular binding, or a binding that gives the device another address (`--to`).

## Customers never lose paid time {#paid-time}
<!-- keys: power cut reboot restart lost time session restore guarantee -->

Every login is written to the database and to the box's firewall with the exact time left. After a reboot, a power cut,
an apply or an update, the box puts every paid session back by itself, and returning devices are logged in again
while their time lasts. Online-time plans only count while the device is actually connected.
