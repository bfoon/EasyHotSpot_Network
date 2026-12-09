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
devices that used it and its sessions. From there:

- **Add time** — give a customer extra minutes (a complaint, a power cut).
- **Disable** / **Enable** — block a code at once; anyone using it is logged off.
- **Free device slots** — let a customer move the code to a new phone.
- **Record cash sale** — mark an unsold code as paid now.

Terminal: `ehs voucher show CODE`, `ehs voucher disable CODE`.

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

## Customers never lose paid time {#paid-time}
<!-- keys: power cut reboot restart lost time session restore guarantee -->

Every login is written to the database and to the box's firewall with the exact time left. After a reboot, a power cut,
an apply or an update, the box puts every paid session back by itself, and returning devices are logged in again
while their time lasts. Online-time plans only count while the device is actually connected.
