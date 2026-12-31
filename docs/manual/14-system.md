---
title: Looking after the box
icon: bi-gear
summary: Users and roles, modules, backups, updates, the box's own screen and lock, logs and restarting.
pages: /system/ /backup/ /system/cleanup/
---

The System area keeps the box healthy: who may do what, which features are on, backups, updates, and the box's own
screen.

## Users and roles {#users-roles}
<!-- pages: /system/users/ · keys: users roles accounts staff operator reseller viewer read only admin superadmin create disable password -->

In [[System › Users & roles]] **Create** an account for each person and give them a role:

| Role | Can |
|---|---|
| Super admin | everything, including users |
| Administrator | everything except making super admins |
| Operator | vouchers, sessions, selling, sales and resellers — for shop staff |
| Reseller / agent | only their own reseller page: wallet, buy and print |
| Read-only | look at everything, change nothing |

**Set** gives a new password; **Disable** stops an account without deleting its history. Each person changes their own
password and makes an API token in [[user menu › Password & API token|/account/]].

## Turn features on or off (modules) {#modules}
<!-- pages: /system/modules/ · keys: modules features turn on off hide menu printing mikrotik ai lab taptap phone app traffic analytics -->

[[System › Modules]] switches whole areas on or off — hotspot, money, print server, phone app, MikroTik controller,
devices, monitoring, Shield, AI, TapTap, the lab, backups. Off, a module's menus, pages and background jobs go away;
your data stays. Modules that run a service start or stop at the next Apply. Terminal: `ehs module list`,
`ehs module on printing`.

## Paid modules and subscriptions {#modules-subscriptions}
<!-- pages: /system/modules/ · keys: subscription subscribe paid module price monthly yearly free trial wave qmoney afrimoney transaction id renew grace locked needs a subscription relay taptap license -->

TapTap decides which modules every box has for free and which need a **subscription** — by the month or by the year,
some with a **free trial** once per box. [[System › Modules]] shows each paid module's state: *Free trial · 5 days
left*, *Paid · 30 days left*, *Ended — renew before …*, *Needs a subscription*, or *On this box only* (it works here,
but what goes through TapTap — the relay for the phone app and for Boxes together — waits for the subscription).

**Subscribe** (or **Renew**): choose a month or a year and how you pay.
- **Wave**: a QR code and a *Pay with Wave* link appear under **Orders** a few seconds later. Pay from the phone; the
  module turns on by itself within a minute.
- **QMoney, Afrimoney, cash, bank**: pay TapTap first, then give the **transaction id** from your receipt or SMS.
  TapTap finds the payment and turns the module on — the page and an alert tell you.

Paying before the end adds to the time left. When a subscription ends the module keeps working a few **grace** days,
then locks: its pages say so and offer to subscribe — **nothing is ever deleted**, and everything is back the moment it
is paid. The box remembers the dates, so a box that cannot reach TapTap keeps every paid month until it ends.
**Ask TapTap now** fetches the latest word at once. A box that never heard from TapTap about subscriptions keeps
every module, as before.

## Box settings {#settings}
<!-- pages: /system/settings/ · keys: settings business name hostname currency logo phone email safe apply seconds report email telegram -->

[[System › Settings]]: the box's name on the network, your **business name**, phone, email and **logo** (on the login
page and vouchers), the **currency**, how many seconds **safe apply** waits for your confirmation, and where the daily
report goes (email, Telegram).

## Email: how the box sends mail {#email}
<!-- pages: /system/email/ · keys: email smtp gmail outlook office 365 zoho yahoo app password send mail payslips invoices signing links test email sender reply -->

[[System › Email]] gives the box an email account to send from: payslips and invoices from Business, EasySign's
signing links and signed copies, and the daily report. Pick your provider — **Gmail**, **Outlook / Microsoft 365**,
**Zoho**, **Yahoo** or your own server — and the server, port and security are filled in. Then:

1. the address and its password (for Gmail and Yahoo an **app password**, made in the account's security settings;
   the normal password is refused);
2. the name people see it from (your business name), and where replies go if not to that address;
3. **Save**, then **Send a test email** to yourself. The page says whether it worked, and in plain words why not.

The password is kept encrypted on the box; leave it empty to keep the saved one. **Turn email off** stops all of it.
Nothing is sent to anyone unless you press send (or a person is waiting for their signing link).

> **Tip:** Gmail sends about 500 emails a day from one account. For more, use your own domain's mail service.

## Notifications: who hears about what {#notifications}
<!-- pages: /notifications/ · keys: notifications alerts whatsapp sms email people service rule quiet hours who gets level critical warning technician -->

[[System › Notifications]] decides, for each service of the box, who hears about it, how, and from which level on.

1. **People**: add yourself and your team, with an email address, a phone number, or both. **Send a test** tries every way
   to reach that person.
2. **Who hears what**: the first line, **Everything**, counts for all services. Tick **its own choice** on a line to give one
   service other rules: only urgent ones, WhatsApp instead of email, only the technician, or nothing at all. With **only
   with these words** you follow, say, one web app: `easyguard, shop`.
3. **What was sent** lists every message, whether it arrived, and why not. **Try again** sends one once more.

- Nobody ticked means everybody.
- **Quiet hours** hold a person's messages until the morning. Urgent ones (a line down, a box gone) come through.
- Without internet the box tries again after 1, 3, 8, 20 and 30 minutes. A late message says when it happened.

> **Tip:** The channels under [Monitoring & alerts](help:alerts) (Telegram, webhook) keep working beside this. If you had
> an **Email** channel there, delete it once you added yourself here, or you get each email twice.

## WhatsApp: how the box writes on WhatsApp {#whatsapp}
<!-- pages: /system/whatsapp/ · keys: whatsapp callmebot meta business cloud api twilio template token phone number id notification -->

[[System › WhatsApp]] works like the email page: pick a service, fill in what it gives you, **Save and test**. A test that
arrives switches it on.

| Service | Good for | You need |
|---|---|---|
| **Free, for my own team** (CallMeBot) | you and a few colleagues | each person sends the bot one message and gets a key |
| **My business number** (Meta) | your own name, any number of people | a Meta business account, two IDs and a token |
| **Twilio** | trying it out, or if you have an account | Account SID and Auth Token |

WhatsApp only lets a business write first with a **template** Meta approved. Press **Make the message template** and the box
asks Meta for one; press it again a few minutes later, and once it is approved the box uses it. Until then messages only
reach people who wrote to your number in the last 24 hours.

> **Careful:** CallMeBot is somebody else's free service and sees the text of your alerts. For anything private, use your
> business number.

## Text messages (SMS) {#sms}
<!-- pages: /system/sms/ · keys: sms text message android phone sim gateway africa's talking twilio http api operator qcell africell gamcel -->

[[System › Text messages]] sends alerts as normal texts, which arrive without internet on the other phone.

- **A phone with a SIM card**: an old Android phone in the shop with the free app *SMS Gateway for Android* sends them at your
  operator's price. The box reaches it over the shop's own network, so it **also works when the internet line is down**.
- **Africa's Talking** or **Twilio**: pay per text, nothing to keep charged.
- **Another service**: any provider with a web address; put `{to}`, `{text}` and `{key}` where they belong.

Numbers without a country code get the one you set (220 for The Gambia). One person gets at most 20 texts an hour, so a bad
night does not empty the credit; urgent ones always go.

## Backups and restoring {#backups}
<!-- pages: /backup/ · keys: backup restore passphrase sftp download upload move to new box disaster recovery daily keep -->

One encrypted file holds everything — settings, vouchers with their remaining time, sales and history.

- The box backs up **every night** and keeps the newest copies (14 by default). **Back up** makes one now.
- In **Settings**: a **passphrase** that encrypts the files (keep it safe — without it a backup can't be read), whether
  to include history, and an optional copy to an **SFTP server**.
- **Restore** puts a backup back; **Upload** brings in a file from elsewhere — for example to move to a new box or a VM.

Terminal: `ehs backup create`, `ehs backup list`, `ehs backup restore FILE`. Console menu option **9** makes a backup.

## Clean-up: stale codes, leftovers and space {#cleanup}
<!-- pages: /system/cleanup/ · keys: clean up cleanup stale codes expired vouchers used up unsold old batches leftovers router hotspot users ip bindings duplicate rules invalid disk space full journal apt logs snapshots tidy remove -->

**System › Clean-up** finds what is over and nothing uses any more, and clears it. Every clean-up first shows **the
list** of exactly what it would remove. It looks again when you press, and clears only what is still stale then.

- **Codes**
  - *Codes that are over* (used up or expired over 30 days ago) leave the voucher lists and the routers. Each stays on
    the box marked removed, so it can never come back as a new code. *Removed* on Hotspot › Vouchers shows them, and
    searching a code always finds it.
  - *Codes never sold* (made over 180 days ago) are switched off, batch by batch. A printed card from those batches
    stops working, so read the list.
  - TapTap's own codes are left to TapTap.
- **On the MikroTiks** (routers on *Watch only* are never changed; someone online now is never touched):
  - the box's copies of codes that are over, and its IP bindings and their timers once the binding is over;
  - users named like the box's codes without its mark;
  - users made on the router that are used up or switched off;
  - forwards for TP-Links the box no longer reaches that way;
  - the box's rules that RouterOS marks invalid (an interface that is gone);
  - the same rule of the box's twice.

  TapTap's own items are never touched. **Look at the routers now** counts them (one login per router).
- **On the box**: IP bindings that ended over 30 days ago, walled-garden entries listed twice, old login attempts and
  trial counts, sessions over 180 days old (each code keeps its totals), and TP-Links not seen for 60 days.
- **Files and space**: the system journal beyond 200 MB, downloaded packages, rotated logs, crash dumps, update
  leftovers, older update snapshots (the newest one stays), old MikroTik imports and Docker uploads, and an error log
  past 10 MB.

**Safe** ones also run by themselves (*By itself*, on by default):
- codes, routers and the box once a day after 03:00;
- files whenever the disk is over 85 % (at most once an hour).

**Careful** ones run only when you press. The day counts can be changed there. Everything cleared is listed under
*What was cleared* and in the audit log.

Terminal: `ehs cleanup` lists every clean-up and its count. `ehs cleanup show ended-codes` shows the list,
`ehs cleanup run ended-codes --yes` clears it, `ehs cleanup safe --yes` runs all the safe ones, and
`ehs cleanup auto off` stops the automatic runs.

## Resources: who goes first {#resources}
<!-- pages: /system/resources/ · keys: cpu memory processor ram slow busy priority share hardware performance smart sleep -->

[[System › Resources]] shows five groups (the hotspot, the AI, web apps, builds, and what can wait), with what each uses
now and its *share*. A share is not a limit: on a quiet box the AI or a build may use the whole processor. When several
want it, the shares decide, and the hotspot always has the largest.

**Smart** looks every minute. Customers online and work waiting: customers first, and the box's own AI goes last
and takes no more cores than its own number. The AI answering while nobody waits: the AI next after the hotspot. You can also fix one order, or choose
*Leave everything as it is*. In every way but that one, the processor limit from the Local AI engine page gives way to
the shares.

- *One web app can never take more than about half of the memory*: for apps without a memory limit of their own.
- *Put an unused AI model away* when less than 8% of the memory is free.
- **Web apps that sleep**: see [Apps that sleep](help:docker-sleep).

Shares are set while the box runs. After *Leave everything as it is*, the last ones stay until the box restarts.

## Updates: how the box keeps itself current {#updates}
<!-- pages: /system/updates/ · keys: update upgrade new version install now rollback maintenance window automatic urgent security github download slow line incompleteread -->

The box checks for a new version every few hours, downloads it, and installs it at the **maintenance time** (04:00 by
default). It downloads **only the files that changed** — usually a few hundred KB — each checked against GitHub's
hash; on a slow line that keeps dropping, only the file it was on is fetched again, and what arrived is kept. Each install takes a snapshot first, runs the database changes, restarts the services (customers stay
online), and tests itself — and **rolls back by itself** if anything fails. Urgent and security fixes download at once
and ask you to restart.

[[System › Updates]]: **Check now**, **Download**, **Install & restart now**, **Roll back last update**, **Pause**,
**Skip this version**, the update mode (automatic, download only, notify only or off), the maintenance time and the
log of every run. After an update, read [What's new](help:whats-new) — the manual itself updates with the box.

**Approved by TapTap.** TapTap checks every new version before boxes get it, first on a few test boxes, then on more,
then on every box — so a bad version cannot reach every box at once. The box installs only the version TapTap approved
for it, labelled **Hotfix**, **Security fix**, **Update**, **Patch** or **Other** with TapTap's words on what changed.
Hotfixes and security fixes download at once and ask you to restart. While TapTap reviews a newer one, the page says
so; nothing approved, the box waits. If TapTap **recalls** the version this box runs, the top bar says *Version
recalled*: a fixed one comes like any approved update, and **Roll back last update** is there if the box misbehaves.

Updates come only from the official EasyHotSpot source, which is built into the box: no page can point it anywhere else,
and the box's root agent refuses any other. TapTap's map of boxes shows whether this box is up to date
([On TapTap's map of boxes](help:taptap-fleet)).

Terminal: `ehs update status`, `ehs update now`, `ehs update rollback`, `ehs update log`. Console menu option **18**.

## Updating by hand (git) {#update-by-hand}
<!-- keys: git pull git am patch manual update refresh migrate finish update -->

Pull or apply patches in the box's folder, and the box's git hooks finish the job. If you copied files by hand, finish
with:

```
ehs update refresh
```

It installs new packages, runs the database changes, restarts the services and self-tests — the same steps as an
automatic update, without the snapshot.

## Open the box from anywhere {#outside}
<!-- pages: /system/outside/ · keys: open from anywhere outside remote access web relay taptap internet https door key knock spare key qr phone laptop away travel abroad without vpn -->

[[System › Open from anywhere]] gives this box an https address through TapTap. It is **closed** until you open it, and no
port is opened on the box or on your router.

1. Choose for how long, type your password, and press **Open the door**.
2. Press **A key for a phone or laptop** and scan the code with the phone. It works once, for ten minutes.
3. The phone may now come to the sign-in page. You still sign in with your name and password.

The programs for Windows and Linux ([EHS Connect](help:connect-app), [Business Apps](help:business-apps), [EasyCode](help:easycode-app)) get their key at the
box by themselves, and go through TapTap when you leave.

A browser without a key sees only a closed door. Three ways to get a key:

- **The code**, made at the box or on its own network.
- **Knock:** the new browser shows a number. Pick the same number on your page, or on the console. A wrong number keeps it out.
- **Spare keys:** six codes on paper, each good once. Make them before you travel.

**Take away** a key and that browser is out within two seconds. The visitors' book says who came, from where, and who was
refused. **Look only** lets nobody change anything from outside. **Keep the machine room closed** keeps terminals, screens of virtual
machines, the console and the power switch at home. An open door that nobody used for 14 days closes itself.

At the box: console option **26** does the same, and shows the code on the screen.

**TapTap must have its own apps domain with https** (`TAPTAP_APPS_DOMAIN`, set once by TapTap's administrator). Without it the
door stays closed, because your password would travel unprotected. It needs the same relay subscription as the phone app.
TapTap passes the traffic on, so its server can technically see it. For a line only you can read, use the
[phone app's tunnel](help:phone-pair). Web apps on their own ports have [their own public address](help:docker-public).

## The box's own screen and lock (Console Guard) {#console-guard}
<!-- pages: /system/console/ · keys: console screen keyboard pin recovery key lock unlock lockdown usb shell idle boot menu -->

The monitor on the box shows how it is: Easy with one headline, the internet, updates, people online, the processor's
cores, memory, disk and traffic, and the address of the admin page with a code for your phone. Press **Enter** for the
menu, then type the console PIN. **Tab** signs in as an admin instead. **Esc** goes back. In the menu, move with the
arrow keys or type a number, then **Enter**. **L** locks. Over SSH (`ehs menu`) and on a screen that cannot show
pictures you get the same in letters.

A Box Pro shows its state on its front screen by itself. Its monitor belongs on the rear VGA plug.

The address and its code on the locked screen are the box's real ones at that moment, with the network they are for. While the
box is [open from anywhere](help:outside), that address stands beside it.

The screen and keyboard plugged into the box start **locked**. Open them with the **console PIN**, the **recovery key**
or an admin's login. Wrong tries wait longer each time; the console locks itself after a few idle minutes.

In [[System › Box console & lock]]: **Save PIN**, make a **New recovery key** (and **Print** it — store it somewhere
safe), **Lock the console now**, and **Lock down** the hardware: the boot menu is protected by the recovery key,
Ctrl+Alt+Del and SysRq are off, and there are no other login prompts. Every unlock, wrong PIN, shell and USB device goes
to the Shield log and your alerts. Terminal: `ehs console status|pin|recovery-key|lock|lockdown`.

## The console menu {#console-menu}
<!-- keys: console menu box screen options pfsense recovery 1 2 3 18 19 -->

On the box's screen (after unlocking) or with `ehs menu`:

| # | Option |
|---|---|
| 1 | Status overview |
| 2 | Quick setup (assign ports, networks) |
| 3 | Apply configuration now |
| 4 | Roll back last configuration |
| 5 | Reset admin password |
| 6 | Live sessions (top) |
| 7 | Ping / traceroute |
| 8 | Show network topology |
| 9 | Create backup |
| 10 | Allow web UI from WAN (remote rescue) on/off |
| 11 | Shell |
| 12 | Reboot |
| 13 | Power off |
| 14 | Check internet connection |
| 15 | RouterOS terminal (MikroTik commands) |
| 16 | Security status (Shield) |
| 17 | Ask the AI |
| 18 | Update EasyHotSpot |
| 19 | Help: search the manual |
| 20 | The box's address (fixed IP — recommended — or DHCP) |
| 21 | Be the main DHCP server / DNS forwarder |
| 22 | Box health: sleeps, freezes, sudden stops — and the fixes |
| 23 | Restart the hotspot service (when pages say it doesn't answer) |
| 24 | The admin page: check it, repair it, where it opens from |
| 26 | Open the admin page from anywhere, through TapTap: on, off, and a key for your phone |

## Restart or switch off {#reboot}
<!-- keys: reboot restart power off shut down -->

User menu › **Reboot** restarts the box; customers are logged back in when it comes up. On the box's screen: console
menu options **12** (reboot) and **13** (power off). They work even when the hotspot service doesn't answer.

## Self-healing: services come back, the box restarts only when it must {#self-healing}
<!-- pages: /system/healing/ · keys: self healing heal auto restart automatic reboot schedule planned restart every night slow sluggish memory full swapping service stopped not running call server watchdog five hours quiet time postpone cancel ask me -->

Every minute the box checks its services and its health — even when its own web pages or background jobs are stuck.

**A service that stops comes back by itself.** The box's own (login page, DHCP & DNS, usage counting…) and the ones
your modules need — the **call server of EHS Talk**, MikroTik logins, CCTV, Sense… If it was down twice in a row (a
minute apart) the box starts it again, then again after 1 and 5 minutes. If it still won't start, the box stops trying
for 30 minutes and shows its last error. Restarting a service is nearly always enough — the box is not restarted for it.
To keep a service stopped on purpose, switch it off for good (`sudo systemctl disable --now NAME`) — the box leaves
switched-off services alone — or choose **Off** below.

**The box restarts itself only when it is really in trouble** — not after one bad minute:

| Restarts after a short warning | Restarts at a quiet moment |
|---|---|
| Memory nearly gone (under 3 % free for 5 min) | Little memory (under 7 % free for 15 min) |
| Linux swapping all the time (the box crawls) | The disk stuck for 10 min, the processor flat out for 20 min |
| A service customers need won't start again | The processor locked up, a network card hung 3 times in 30 min |
| | Another service won't start, background jobs silent for 15 min |

A **quiet moment** is when few customers are online (you choose how few), or the hour the box has learned is its
quietest — it waits at most the hours you choose.

**The rules it never breaks**

- At most **one automatic restart every 5 hours** (you can choose longer), counted from the box's last start.
- Never during an update or a change waiting to be confirmed; not during a call unless it must.
- Never twice in a day for the same trouble: then it stops, tells you, and — if you allow it — asks TapTap support
  for help with the box's health report.
- A warning comes first (5 minutes by default): **In 1 hour instead**, **In 3 hours** or **Cancel** on
  [[System › Self-healing]] or from the top bar.

**You decide.** On [[System › Self-healing]] choose **Fix it by itself** (the default), **Ask me before restarting the
box** (you get an alert: *restart now* or *at the next quiet moment*), **Only restart services** or **Off**. Add
**Planned restarts** (for example every day at 04:30, or Sundays) — skipped when the box restarted in the last hours
anyway. **Restart it yourself** works at any time; your choice is never held back by the 5-hour rule.

Paid customers are let back in by themselves after any restart. Terminal: `ehs heal`, `ehs heal services`,
`ehs heal postpone 60`, `ehs heal cancel`, `ehs heal mode ask`.

## Self-healing: the admin pages always answer {#self-healing-web}
<!-- pages: /system/healing/ · keys: admin page not showing web page blank does not open cannot open the box address type the ip nothing shows 502 bad gateway nginx gunicorn repairing its pages lifeline locked out -->

Every 30 seconds the box opens its own pages, the way a browser does. Two bad answers in a row (one is enough just
after the box froze) and it finds out why, then repairs it — each repair at most 3 times an hour, never while an update
installs:

- **The web server's settings are broken**: its last good settings come back (the broken ones are kept aside).
- **Another program took port 80** (Apache, lighttpd…): it is stopped and switched off.
- **Files the web pages may not write** (made from the box's console): they are given back to the web pages.
- **The disk is full**: old system logs, package downloads and old temporary files go.
- **The database or Redis does not answer**: started again.
- **The web app is stuck or stopped**: restarted.

Meanwhile a browser sees **"The box is repairing its pages"** — why, and each step — instead of an error; it reloads by
itself. The **Admin pages** card on [[System › Self-healing]] shows every incident and has **Check & repair now**;
console option **24** does the same and says where the page opens from. Each incident goes to TapTap with the next
check-in. When the repairs do not bring the pages back you get an alert, and TapTap support is told (if you allow it).

**Never locked out.** An Apply can't shut the admin page off any more. The firewall keeps an **admin lifeline**: the
private addresses admins signed in from in the last 30 days (never a hotspot customer's), and — when the box has no
office network of its own (every network is a hotspot) and remote management is off — the private network above the
box, where its owner usually sits. After an Apply the console and [[System › Apply history]] say where the page opens
from.

## Self-healing for the MikroTik routers {#self-healing-routers}
<!-- pages: /system/healing/ · keys: self healing mikrotik router restart reboot router hung router memory leak router slow customers cannot log in radius silent api not answering ssh both box and router sequence order router first box first -->

The box looks after the MikroTik routers next to it the same way. Each minute it asks: **who is unwell — the box, a
router, both, or the cable between them?** The top of [[System › Self-healing]] shows the box and its routers side by
side, and says it in one sentence.

**A router is restarted when a restart helps:**

| Restarts after a short warning | Restarts at a quiet moment on that router |
|---|---|
| Its memory nearly gone (95 % used for 5 min) | Little memory (90 % for 20 min), or memory **leaking** — rising for a day and full within 6 hours at that pace |
| **Customers can't log in**: customers on it, but no login or usage report to the box for 20 min while the box's login service is fine | The processor flat out (95 % for 20 min) |
| | Its API hung for 10 min while it still routes — then the box restarts it **over SSH** |

**What a restart won't fix, it tells you instead**: a router that doesn't answer at all (power, cable), packets lost
between the box and it (a cable or a port), a router that is too hot.

**Both need it: one break instead of two.** The more urgent goes first — a router whose customers can't log in goes
before a box that can wait. Same urgency: your choice under *When the box needs a restart* — **the box first** (the
router comes back to a box that answers logins at once) or **the router first** (for a box that reaches the internet
through it). The second follows as soon as the first is back and well, with a one-minute warning. This carries on
after the box's own restart.

**The same rules as the box, per router**: at most one automatic restart every 5 hours after the router's last start
(a power cut counts), a warning first (**In 1 hour instead**, **Cancel**, **Restart now**), never during an update, a
call, a configuration change on that router, the box's own restart or another router's, and never twice a day for the
same trouble. Afterwards the box checks it came back and that customers log in again; not back after 10 minutes, it
tells you (and TapTap support, if you allow it). Under **Its self-healing** on each router: *Restart it by itself*,
*Ask me*, or *Watch it only*, its gap, and planned restarts (for example Sundays at 04:30).

**Restart it yourself**: only the box, only a router, or both — the box first or the router first.

The box needs the right to restart a router: the group of the router user it logs in with must have the **reboot**
right (on the router: *System › Users › Groups*; the *full*, *write* and *read* groups have it). The router's card says
whether it does.

Terminal: `ehs heal routers`, `ehs heal router "Kunda tower" now` (or `in 10`, `postpone 60`, `cancel`, `approve`),
`ehs heal sequence box-first "Kunda tower"` (or `router-first`, or `all` for every router).

## Box health: sleeps, freezes and sudden stops {#health-sleep-freeze}
<!-- pages: /system/health/ · keys: box health sleep sleeps asleep suspend freeze frozen freezes hang hangs stuck stall stops restart crash watchdog lid screen blank power saving disconnect drops connection lost -->

A hotspot box must never sleep and should never sit frozen. [[System › Box health]] (also `ehs health` and console
option **22**) shows whether that happened, why it happened, and what keeps the box steady.

**What happened.** The box checks itself every 10 seconds and records these events:

- **The box was asleep** for some time. Something suspended it, such as a laptop lid, a sleep key or idle time.
- **The box stood still** for some time. Nothing could run, usually because memory was full or the disk stopped
  answering. The figures from that moment are saved with the event.
- **The box stopped suddenly**, or it restarted normally. At each start it reads how the previous run ended: a power
  cut, a hard freeze, a crash, memory running out, a failing disk or SD card, overheating, a weak power supply, or a
  sleep that someone "fixed" by pulling the plug.
- **A network card hung and was reset**, or **a link kept dropping**. The box turns off the card's offloads straight
  away; this is the standard fix for Intel cards that report a "Hardware Unit Hang".
- **A service kept crashing**, for example the background worker or the DHCP/DNS server. The last error is shown
  with it.
- **The hotspot service was stuck**: logins waited behind one job. It is then restarted by itself.
- **The hotspot service stopped answering**: logins and the admin pages got no answer for a minute. The box checks
  this by asking the service itself, every 10 seconds, and systemd restarts it within 5 minutes. The event shows
  where the service was stuck (also in `/var/lib/easyhotspot/agent-stuck.txt`): send it to TapTap support.

Each event says what to do. Serious ones also go to your alert channels ([[System › Monitoring & alerts]]), and the
dashboard shows a red line for a day after one happens.

**Protections.** The box switches these on by itself and keeps them on:

- **Never sleeps.** Suspend and hibernate are off; a closing lid, a sleep key and idle time are ignored. The power
  button still shuts the box down cleanly.
- **Screen stays on.** The console screen no longer goes black, so a working box doesn't look switched off.
- **USB stays powered** and **network cards run at full power.** Energy-saving Ethernet, card power-down, PCIe link
  power saving and Wi-Fi power saving are all off, because each of them can drop a link.
- **Services restart and are protected.** The DNS/DHCP server and the web server restart if they fail. If memory
  runs out, Linux stops the IDS first and the hotspot last, and the IDS is capped so it can't fill the memory.
- **Restarts after a crash**, **keeps its log across restarts**, and **restarts itself if it freezes**: the watchdog
  restarts a frozen box within about a minute, and paid customers are let back in afterwards.

Two more fixes are offered only where they help, and they take effect after a restart:

- **Processor deep sleep limited**: for Celeron/Atom families such as the J1900 and N3160, which are known to freeze
  under Linux — and for **any box that froze**: a processor that locked up (above all "stuck … [swapper/…]", stuck
  while idle: the deep-sleep freeze itself) or a box that stood still more than once.
- **PCIe power saving off for good**: for Realtek and Intel I225/I226 cards that drop their link, and for a box that
  froze more than once or froze and then stopped suddenly.

When the box really keeps freezing (its processor stuck while idle once, two lockups in a week, or a lockup with a long
stand-still or a sudden stop) it switches these two on by itself and self-healing restarts it at a quiet moment so
they take effect — unless you switched them off, or self-healing is off. In a virtual machine they are never used:
there the host pauses the machine, and that looks like a freeze.

Press **Switch on everything recommended**, or use `ehs health fix`. The watchdog and the two restart fixes can be
switched off again (`ehs health off watchdog`).

The page also tracks what only the app knows: whether usage counting, time limits and payments ran in the last two
minutes, whether jobs are piling up, and whether the IDS profile fits the box's memory.

## When pages say "the hotspot service doesn't answer" {#agent-unreachable}
<!-- pages: /system/health/ · keys: agent unreachable timed out not reachable ehs-agent hotspot service doesn't answer restart service -->

The hotspot service (`ehs-agent`) does every change on the box, so while it doesn't answer, pages show *agent
unreachable: timed out*. Right after a restart or an update this lasts a few seconds. If it lasts:

1. [[System › Box health]] › **Restart the hotspot service**. Paid customers stay logged in; it answers again
   within a minute or two. On the box's screen: console option **23**.
2. Self-healing does the same by itself after **5 minutes** without an answer (at most once per half hour, never
   during an update, not when self-healing is off), and writes it in its history.
3. Still nothing: restart the box — console option **12** works even now — or unplug it for 10 seconds.

## Logs: audit, errors and apply history {#logs}
<!-- pages: /system/audit/ /system/errors/ /system/applies/ · keys: audit log who changed error log reference traceback bug report apply history -->

- [[System › Audit log]] — every change by every admin (and the AI), with what changed.
- [[System › Error log]] — when a page shows an error **reference**, it is here with the full details; send it to
  whoever supports you. Repeats are folded, errors from older code are marked and can be cleared. Terminal:
  `ehs errors`, `ehs errors REF`, `ehs errors clear older`.
- [[System › Apply history]] — every apply and rollback.
