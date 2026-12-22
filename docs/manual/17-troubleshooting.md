---
title: When something goes wrong
icon: bi-life-preserver
summary: The usual problems, what causes them and how to fix them — fastest first.
pages: /system/errors/
---

Start with the quick checks: is the internet link pill green in the top bar, does the dashboard show alerts, and what
does [[Shield › Posture & fixes]] say?

## I can't sign in to the box {#trouble-login}
<!-- pages: /login/ · keys: forgot password locked out cannot login sign in wrong password admin reset -->

On the box's own screen (unlock it with the PIN or recovery key) choose console option **5 Reset admin password**, or
over SSH run `ehs passwd admin`. Then sign in and change it in [[user menu › Password & API token|/account/]].

Can't reach the page at all from outside? The web interface is closed to the internet on purpose. Use the phone app's
tunnel, or — on the box's screen — option **10** turns on remote rescue for a while.

## An apply cut me off {#trouble-apply}
<!-- keys: locked out after apply lost access cannot reach box after change rollback safe mode -->

Wait: if you didn't confirm the apply, the box **rolls back by itself** within the safe-apply time (see
[Apply, confirm and roll back](help:apply)). Then fix the setting and apply again. From the box's screen, option **4**
rolls back at once.

## I type the box's address and nothing shows {#trouble-no-admin-page}
<!-- keys: admin page not showing type the ip nothing shows blank page cannot open web page web ui unreachable 502 bad gateway repairing its pages -->

- **"The box is repairing its pages"**: the box found why its pages do not answer and is repairing it; the page
  reloads by itself. [[System › Self-healing]] (Admin pages) shows each step afterwards.
- **Nothing at all**: on the box's screen, option **24** looks, repairs what is wrong and says where the admin page
  opens from. Open it from one of those places (option **1** shows the box's addresses). From the internet, option **10**
  allows it (remote rescue).
- **Right after the box froze** (Box health shows "The processor locked up" or "The box stood still"): see the next
  section — the box limits the processor's deep sleep by itself and restarts at a quiet moment.

## Customers don't see the login page {#trouble-no-portal}
<!-- keys: login page not showing captive portal not appearing popup redirect https phone connected no internet -->

1. Is the phone on a **hotspot** network? Check its zone in [[Network › LAN / hotspot networks]].
2. Did it get an address from the box? Look for it in [[Network › DHCP leases]].
3. Ask the customer to open a plain `http://` site (not `https://`) — the box can only redirect unencrypted pages.
4. Is the access point in **bridge** / access-point mode? A router in between hides the phones from the box.
5. Is the device in [[Firewall › MAC bypass / block]]? Bypassed devices never see the page.

## "Already used", or the code works on one phone only {#trouble-code-used}
<!-- keys: code already used device limit max devices another phone random mac private address mask cannot login voucher -->

- The plan allows a set number of **devices per code**. Free a slot on the voucher's page (**Free device slots**).
- Many phones use a **random MAC per Wi-Fi** ("private address"). If it changes, the box sees a new device and the code
  may be full. Ask the customer to turn off the private address for your Wi-Fi.
- Check the voucher's page: is it disabled, expired, out of data, or a night plan used in the day?

## The box sleeps, freezes or drops the connection {#trouble-freeze}
<!-- pages: /system/health/ · keys: box sleeps freezes frozen hangs stuck disconnects drops connection lost black screen not responding restart pull the plug -->

Open [[System › Box health]], or run `ehs health` on the box's screen or over SSH. It lists every sleep, freeze, sudden
stop and network-card hang it saw, with the likely cause, and the protections that are still off. Press **Switch on
everything recommended**. What the usual causes mean:

- **It was asleep**: a laptop lid, a sleep key or idle time. Sleep is now off for good. A black screen alone isn't
  sleep: the screen now stays on.
- **It stood still and memory was full**: choose the IDS profile **low** in [[Shield › Shield settings]],
  switch off modules you don't use, or add memory.
- **It stopped suddenly** with no message: a power cut, or a hard freeze. Use a UPS or a better power supply. The
  watchdog restarts a frozen box by itself.
- **The processor locked up** ("soft lockup … stuck for 54s! [swapper/1:0]" — stuck while idle): the processor froze
  in a deep sleep state. The box switches **Processor deep sleep limited** and **PCIe power saving off** on by itself
  and restarts at a quiet moment; **Switch on everything recommended** does it now. If it still freezes afterwards,
  look at heat (dust, fan) and the power supply.
- **A network card hung** or **the link kept dropping**: the box has already applied the card fix. If it keeps
  happening, try another cable, another switch port or another network card.
- **Disk or SD card errors**: take a backup now and replace the disk or card.
- **A service kept crashing**: the event shows its last error. After an update, `ehs update status` and `ehs errors`
  tell you more.

## A service is not running, or the box got slow {#trouble-service-down}
<!-- pages: /system/healing/ · keys: service not running stopped call server asterisk slow sluggish box slow restart reboot fix itself -->

The box puts stopped services back by itself and restarts itself when it is really in trouble — see
[Self-healing](help:self-healing). [[System › Self-healing]] shows what it measures, each service's state (with a
**restart** button) and everything it did. If a service keeps failing, its last error is there; if restarts don't help,
the box stops trying and tells you — then [ask TapTap support](help:taptap-support).

## DHCP & DNS (dnsmasq) says "activating", or keeps stopping {#trouble-dnsmasq}
<!-- pages: /system/healing/ · keys: dnsmasq activating stuck starting dhcp dns not running failed to start dnsmasq service safe mode blocklist ehs dns -->

The box runs dnsmasq so that it **can't stay down**:

1. **It can't hang "activating"** any more: dnsmasq runs in the foreground, with no PID file to wait for and no
   resolvconf hooks. If any service says "activating" for more than 2 minutes, self-healing calls it *stuck*, frees
   it and starts it again.
2. **Before every start** the guard fixes what would stop it: a line dnsmasq refuses, the DHCP script, port 53 held
   by systemd-resolved, a dnsmasq left over from before that holds the ports.
3. **Each failed start climbs a step**, and two good minutes bring it back to zero:
   - start 3 — the DNS **blocklist is left out** (on a small box, loading a big list is what made it hang);
   - start 5 — **the last configuration that ran well** comes back;
   - start 7 — **safe mode**: DNS only, no DHCP (a MikroTik's DHCP lifeboat hands out addresses meanwhile).
   The page shows the step under *DHCP & DNS*. The full configuration gets another chance every 6 hours, and the
   next Apply writes it again.

In the terminal: `sudo ehs dns` (why, which step, what dnsmasq said), `sudo ehs dns repair`, `sudo ehs dns full`
(the full configuration back now), `sudo ehs dns restart`.

## The internet is slow or down {#trouble-slow}
<!-- keys: slow internet down no internet wan down failover bufferbloat speed test -->

- [[Network › Doctor & tools]] › **Run the doctor**: every link measured, the narrowest point named, fixes offered
  ([the network doctor](help:network-doctor), [the usual causes](help:faster)). `ehs doctor` in the terminal.
- Top bar: a red pill means that link is down; traffic has moved to the others.
- `ehs net check` (or console option **14**) tests routes, DNS and downloads from the box.
- [[Overview › Live traffic]] shows who is using the bandwidth right now; [[Hotspot business › Sessions]] lets you log
  someone off.
- Set each internet link's real **download and upload speeds** so the box can keep the line fast under load
  ([Add an internet link](help:wans)).

## Mobile-money payments don't give a code {#trouble-payments}
<!-- keys: payment paid but no code mobile money pending failed wave modempay -->

Look the payment up in [[Money › Payments]]. *Pending* means the provider hasn't confirmed yet — the box keeps asking.
Check the gateway's keys in [[Money › Payment gateways]], and that the provider's pages are in the
[walled garden](help:walled-garden). If the customer did pay, **Mark paid** gives them their code.

## Box vouchers don't work on a MikroTik {#trouble-mikrotik}
<!-- keys: mikrotik radius not working vouchers refused router login fails own page fetch disabled simulator radius entry switched off counters 0 -->

Use **Test this code** on the router's *Vouchers* tab — it finds the broken step and offers the fix
([details](help:mikrotik-doctor)). If the router shows its own login page instead of the box's, choose **The box's
portal, live** under *Customer portal on this router* ([details](help:mikrotik-portal)).

**"The router's RADIUS entry for the box is switched off"**: someone switched it off on the router (WinBox, a script,
or an old backup put back). The router then never asks the box, and its counters stay at 0. Only codes kept on the
router itself get in, such as TapTap's copies and codes made there. The test quotes the router's log on who did it,
when the log still has it. Press **Connect the hotspot to this box** to switch it on again, or **Fix it** on Router
Doctor. On the router: `/radius enable [find comment~"^EasyHotSpot"]`. If the router stands by for this box in
TapTap, TapTap switches its copies off within 10 minutes after that.

## A MikroTik: no login page, no internet, phones keep disconnecting {#trouble-router}
<!-- pages: /mikrotik/doctor/ · keys: mikrotik captive page not showing login page flashes disappears disconnecting no internet slow starlink line down wrong ip 192.168 router doctor -->

Open [[MikroTik routers › Router Doctor|/mikrotik/doctor/]], tick what customers see and press **Test and fix**: it
tests the router for the faults that stop customers and puts right what it safely can
([details](help:router-doctor)). Each finding says what is wrong and why; the guide below it has the commands for
someone standing at the router.

## Customers or websites blocked; the box can't reach TapTap {#trouble-blocked}
<!-- pages: /mikrotik/doctor/ /security/blocked/ · keys: blocked customers 172.16 watch only cannot reach taptap timeout connecttimeout google apple blocked port scan token refused dhcp watch intel unblock -->

Run [[Router Doctor|/mikrotik/doctor/]] with **Some customers or websites are blocked** ticked
(`sudo ehs router-doctor "ROUTER" --symptom blocked`). By hand:

1. **What the box blocks on the router:** its **Protection** tab › *Blocked on ROUTER now* (or
   `sudo ehs router-unblock "ROUTER" --list`). Rows marked *customer* are the router's own customers: **Unblock the
   router's customers**. This works on Watch-only routers too.
2. **What the box blocks itself:** [[Shield › Blocked & quarantined|/security/blocked/]] (or
   `sudo ehs security blocked`). Many "Port scan" blocks on Google, Apple, Quad9, Meta… are servers answering your
   customers: `sudo ehs security unblock scans`.
3. **TapTap times out but Google works:** `sudo ehs taptap check`. If TapTap's address is in the box's firewall
   (`sudo nft list ruleset | grep <address>`), `sudo ehs security unblock <address>`. The router itself reaching
   TapTap (`/tool fetch url="https://taptapnetwork.com/" output=none` → code 200) shows the internet is fine.
4. **"TapTap refused this box's token":** the MikroTik's own TapTap script and the box's Link claim the same TapTap
   router. Keep one: turn the box's Link off, or `sudo ehs taptap login` and give the box another name.
5. **An ordinary computer on DHCP watch:** press **Not a DHCP server — mute** on [[DHCP watch|/mikrotik/dhcp-watch/]].
6. **Not sure what the box changed?** The router's tab **What the box put here** lists all of it, explained; pick
   the symptom and **Try without it** for 10 minutes ([details](help:mikrotik-footprint)).

## The box's screen asks for a PIN {#trouble-console}
<!-- keys: console locked pin forgot recovery key screen keyboard locked -->

That is Console Guard. Type the console PIN, the **recovery key**, or an admin's username and password. Lost both? Sign
in to the web page as an admin and set a new PIN or recovery key in [[System › Box console & lock]].

## An update keeps stopping while it downloads {#trouble-update-download}
<!-- pages: /system/updates/ · keys: download stopped connection broke off incompleteread slow internet update download failed try again -->

The box downloads only the files that changed, one at a time, and keeps what arrived — so pressing **Download**
again continues where it stopped. The log shows each file and every retry. If it says GitHub refused a file
(HTTP 403), GitHub's hourly limit for the box's internet address was reached: the box tries again by itself — or
[ask TapTap support](help:taptap-support).

## An update failed {#trouble-update}
<!-- keys: update failed rollback error after update broken -->

A failed update rolls itself back; [[System › Updates]] shows which step failed and its log, and the alerts tell you.
To go back after a successful update you don't like: **Roll back last update** (or `ehs update rollback`).

## Install says "internal error … string indices must be integers" {#trouble-update-stuck}
<!-- pages: /system/updates/ · keys: install internal error string indices must be integers not str update stuck cannot install unstick root password wrong sudo ehsadmin -->

The two versions of 14 December 2026 (03:58 and 04:20) download updates but cannot install them — not even the one
that fixes it. Boxes that never installed them are not affected. Two ways out; pick one.

**From the web page only (no password for the box itself):**

1. [[System › Updates]] → **Roll back last update**. The box goes back to the version it had before, **with its
   database as it was then**: anything saved since (vouchers, sales, settings) is lost. Look at the time of that
   update under *Installed* first.
2. When it is back: **Check now**, then **Download** and **Install** the newest version. The older version installs
   fine, and the newest has the fix.

**Or with a Linux login that has `sudo`** (nothing is lost). `root` has no password on a box — it is locked on purpose,
so a root password is always "wrong". Log in as the user you installed the box with — on the ready-made image that is
`ehsadmin` (first password `easyhotspot`, then the one you chose) — over SSH, or at the box's own keyboard on a second
screen: press **Alt+F2** (the console's own **Shell** can't do this). Then:

```
curl -fsSL https://raw.githubusercontent.com/bfoon/EasyHotSpot_Network/master/packaging/ehs-unstick-update.sh | sudo sh
```

If the box already downloaded the fix (Updates says *Downloaded — ready*), it has the script too, so no `curl` needed:
`sudo sh -c 'sh "$(ls -t /var/lib/easyhotspot-updates/staging/*/packaging/ehs-unstick-update.sh | head -1)"'`.
It installs the newest version exactly as **Install** would — snapshot, self-test, a roll back by itself if anything
fails — and shows the log as it goes. Customers stay online.

## After a roll back, Install says "relation … already exists" {#trouble-update-exists}
<!-- pages: /system/updates/ · keys: relation already exists rolled back install fails after rollback taptap_fleetcheckin healing_healsettings duplicate table -->

A roll back made before 14 December 2026 put the database back but left the tables of the update it undid; the next
install then tried to make them again. The newest version takes them over (keeping what is in them), so just
**Install** it. A roll back now removes them itself, so this does not come back.

## A page shows an error reference {#trouble-error}
<!-- pages: /system/errors/ · keys: error reference 500 crash bug report traceback clear older code fixed -->

Note the reference (for example `E-3FA9C1`). [[System › Error log]] (or `ehs errors REF`) has the full details to send to
whoever supports you. The box keeps working; the error only affected that page.

The log folds repeats into one card (×2, ×3…) and marks errors recorded on **older code** — before the version the
box runs now was installed. If an older error doesn't come back, the update fixed it: **Clear the older ones**, or
clear one with its ✕. Terminal: `ehs errors clear older`, `ehs errors clear E-3FA9C1`, `ehs errors clear all`.
