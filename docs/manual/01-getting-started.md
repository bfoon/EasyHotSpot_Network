---
title: Getting started
icon: bi-rocket-takeoff
summary: What the box is, the jobs it can do, installing it and your first ten minutes.
pages: / /welcome/ /setup/ /account/ /system/applies/
---

EasyHotSpot turns any x86 computer — a mini-PC, an old desktop, a server or a virtual machine — into the router,
firewall, captive portal, voucher shop, load balancer and network monitor for a Wi-Fi business. You manage it from a
browser, from your phone, or from the terminal.

## The ways you can use the box {#ways}
<!-- pages: / · keys: modes roles gateway brain watch taptap infographic overview what can it do -->

{{ways}}

The box can do one job or several at once:

- **The box is the gateway.** Internet links go into the box, your switch and access points (any brand, in bridge
  mode) come out of it. The box is the router, firewall, captive portal and voucher shop. Best for a new site.
- **The box is the brain of your MikroTiks.** The routers keep running the hotspot; the box decides every login over
  RADIUS and records time, data and sales. Best for sites that already run MikroTik. See [MikroTik controller](help:mikrotik-overview).
- **The box watches your MikroTiks.** It reads health and online users and changes nothing.
- **TapTap on top.** Connect the box to your TapTap account and TapTap manages it like one of its routers. See
  [TapTap Network](help:taptap-connect).

One box can be the gateway for its own ports and the brain for the MikroTiks on its network at the same time.

## What you need {#hardware}
<!-- keys: hardware requirements ram cpu disk ports nic usb ethernet how many users -->

- A 64-bit x86 computer with **Debian 12/13 or Ubuntu 22.04/24.04**, or a hypervisor for the virtual appliance.
- **2 GB RAM, 2 cores and 16 GB disk** handle about 300 people online at once; **4 GB and 4 cores** for 1 000+.
- **At least two network ports**: one for the internet (WAN) and one for the hotspot or office. USB-Ethernet
  adapters work, and so do VLANs on a managed switch.
- Your access points set to *bridge* / *access point* mode, so the box hands out the addresses.

## Install on a computer {#install}
<!-- keys: install setup debian ubuntu install.sh upgrade new box -->

1. Copy the EasyHotSpot folder to the computer.
2. Run `sudo ./install.sh`.
3. At the end it prints the **web address** and a **key** of six signs.
4. Open the address in a browser, or let the [EHS Connect app](help:connect-app) find the box, and [set it up](help:gate).

Upgrading an older install by hand: `sudo ./install.sh --upgrade` (a backup is taken first). Normally the box keeps
itself up to date — see [Updates](help:updates).

## Install as a virtual machine (OVA) {#install-ova}
<!-- keys: ova vm virtualbox proxmox qemu kvm virtual appliance esxi -->

Build the image with `packaging/ova/build-ova.sh` (VirtualBox) or `build-ova.sh qemu` (KVM, `.qcow2` and `.ova`,
good for Proxmox). Import it, then:

- **Network card 1 is the WAN**, **network card 2 is the hotspot / LAN**.
- On first boot the box makes new SSH keys, a new TLS certificate and a new app secret.
- The screen shows the address and the key for [the first page](help:gate).

## A new box: the gate {#gate}
<!-- pages: /welcome/ · keys: first start new box setup gate key code what for hotspot office shop developer school hotel farm home preset default modules trial super user owner -->

The first time you open a new box, no login page comes. There is a gate, and Easy behind it.

1. **Type the key.** Six signs, big and green on the box's own screen. It proves that you stand beside the box, so nobody else on the
   network can take it. No screen? `sudo ehs gate` over SSH shows the key.
2. **What will the box do?** Wi-Fi hotspot, MikroTik network, Office, Shop, Developer, School, Hotel, Cameras and safety, Farm and
   vehicles, or Home. Choose one or mix a few. You see the modules slide into the box.
3. **What is inside.** All of these modules are on from the start. Take one out, or put more in.
4. **Your business:** the name customers see, a phone number, your money.
5. **You:** your name and your password. You become the super user of the box.

Then the gate closes, the login page comes, and you sign in with what you just chose. If the box runs a hotspot and its ports are not
chosen yet, the [setup wizard](help:setup-wizard) opens next.

| A module says | What happens |
|---|---|
| Nothing | It is free, and on |
| **Free for 30 days** | It costs money. The free trial starts by itself, once for each box. Nothing is charged without your yes |
| **Needs a subscription** | It has no trial. It waits, and starts when you subscribe on [[System › Modules]] |
| It is grey | This computer cannot run it, or TapTap does not offer it for this box. The reason stands there |

Without internet everything works too. The trials then start when the box is online for the first time.

> [!note] Later
> Change everything on [[System › Modules]]. A box that is updated never sees the gate. Selling the box, or giving it to somebody
> else? `sudo ehs gate open --yes` opens the gate again: nobody can sign in until the new owner has typed the key, and he becomes the only
> super user. Your data stays on the box, so take it away first.

## EHS Connect: the app for Windows and Linux {#connect-app}
<!-- keys: desktop app windows linux program exe deb appimage ehs connect away taptap relay knock find box list tab stay signed in open several boxes computer start -->

A program for your computer that finds your boxes, so you need no address.

1. Open the app. It looks around by itself, and each box it finds appears with its name.
2. **Press the box.** It opens in the app. Sign in once.
3. **It stays open.** Close the app, or restart the computer: when you open the app, the box is there and you are still signed in. It closes
   when you **sign out**.
4. **Another box?** Press **+** on the left side. Every open box has its own place there.

| You want | Do this |
|---|---|
| The app to start with the computer | Settings (the wheel at the bottom left) |
| To hear when a box stops answering | Nothing: the app tells you, and again when it is back |
| A box behind another router | **Somewhere else?** and type its address, or a network such as `10.10.10.0/29` |
| A box that is far away | **Somewhere else?**, type its TapTap address, press **Knock**, and tell the number to somebody at the box |
| A box to leave the list | Right-click it |
| The next open box | **Ctrl+Tab**, or **Ctrl+1** to **Ctrl+9** |

**On the road:** when an admin has [opened the box from anywhere](help:outside), an open box goes on through TapTap by itself when you leave its
network. The dot on it turns blue. At home it comes back by itself, but not while you are writing.

The app remembers the box's certificate. If another one answers at that address, it does not open and tells you. A box that was really
installed again: press **I installed it again**.

> [!warning] A computer that others use too
> Whoever opens the app can work in every box that is still signed in. Sign out there when you go.

The app comes from the project page: *Actions › EHS Connect*, or a *Release*. Windows may ask once whether you trust it, because it is not signed.

## Sign in for the first time {#first-login}
<!-- pages: /login/ /account/ · keys: login sign in password default admin change password api token -->

Open the box's address (for example `http://10.10.0.1/`) and sign in with the name you chose at [the gate](help:gate). On an older
box it is `admin`, with the password from the installation. Then:

1. Open [[user menu › Password & API token|/account/]] and set a strong password.
2. If others will help you, give each person their own account with the right role — see [Users & roles](help:users-roles).

> **Tip:** Forgot the password? On the box's own screen or over SSH run `ehs passwd` and your user name.

## The setup wizard: a hotspot in two minutes {#setup-wizard}
<!-- pages: /setup/ · keys: wizard quick setup ports wan hotspot office lan business name plans first time -->

Open [[user menu › Setup wizard|/setup/]].

1. **What does each port do?** For each network port choose *Internet (WAN)*, *Hotspot* or *Office LAN*. Ports with a
   green dot have a cable in. Several WAN ports give you load balancing and failover; several hotspot ports are
   bridged together.
2. **Your business.** The business name shown on the login page and on vouchers, the hotspot network (a /22 has room
   for 1 000 devices), the office network if you use one, and *Create starter plans* (1 hour, day, week, month, night
   — you can change prices later).
3. Press **Save setup**, then **Apply**.

Nothing changes on the wire until you press Apply, and safe mode rolls back by itself if you lose access.

The same from the terminal: `ehs setup`, or option **2** of the box's console menu.

## Apply, confirm and roll back {#apply}
<!-- pages: /system/applies/ · keys: apply save confirm rollback unapplied changes safe mode locked out commit confirmed -->

Most settings are saved first and put on the wire when you **Apply** (the yellow *Unapplied changes* bar, or user
menu › *Re-apply configuration*). Every apply is checked before it runs, and then:

- The box asks you to **confirm** within a set number of seconds (*System › Settings*, safe apply). If the change cut
  you off and you can't confirm, the box **rolls back by itself** to what worked.
- [[System › Apply history]] lists every apply with what changed, and lets you roll back.

From the terminal: `ehs apply`, `ehs confirm`, `ehs rollback`. Console menu options **3** and **4** do the same.

> **Note:** Customers stay logged in through an apply, a rollback, a restart and even a power cut — paid time is
> never lost.

## Find your way around {#tour}
<!-- pages: / · keys: dashboard menu sidebar top bar live wan pills tour navigation -->

- **Sidebar** — every area of the box, grouped: Hotspot business, Money, Network, Shield, AI assistant, Firewall,
  Infrastructure, MikroTik controller, TapTap Network, Printing, Lab and System. Areas you switched off under
  [[System › Modules]] disappear.
- **Top bar** — one pill per internet link (green = up), the **Live** button (pages refresh themselves; click to
  pause), **Help**, and your user menu (password, phone app, setup wizard, re-apply, reboot, sign out, and the
  box's version).
- **Dashboard** — people online, sales today, internet links, box health and the latest alerts, all updating live.

## Find any page: the menu search and Ctrl K {#find-page}
<!-- pages: / · keys: find search menu sidebar page where is ctrl k command palette jump pin favourite star recent shortcut -->

- **Find a page…** at the top of the menu: type part of a page's name, or what you want to do (*port forward*,
  *who is online*, *print vouchers*, *backup*). The menu narrows as you type, best match first; the letters that
  matched light up, and a page found by what it does says why in small letters under it. **↑ ↓** choose, **Enter**
  opens it, **Esc** gives the whole menu back. Under the pages, the manual's best tips for those words.
- Spelling does not have to be right: *vouchres* finds Vouchers, and *dhl* finds DHCP leases.
- **Ctrl K** (**⌘ K** on a Mac), on any page, opens the same search in the middle of the screen. With nothing typed
  it shows your pinned pages, the pages you opened lately and the tips for the page you are on. **Ctrl+Enter** opens
  the choice in a new tab.
- **Pin** the pages you use most: the star next to a page in the menu (or **Ctrl P** in the Ctrl K box). Pinned pages
  sit at the top of the menu, on this browser.

## Pages that keep themselves up to date {#live}
<!-- pages: / · keys: live refresh auto update reload real time pause f5 stale -->

Every page that shows data updates itself: you never need to reload. A sale, a voucher that starts, a door that
opens, a camera that goes offline, a file someone uploads, a backup that finishes: it shows up within a few
seconds, on every screen where it's open.

- **What changed glows** for a moment, numbers count up to their new value, new rows slide in and old ones fade.
- **Nothing jumps under your hands.** What you are typing, a list you scrolled, an open menu, text you are
  selecting to copy, and an open dialog are left alone; the page catches up as soon as you are done. A form you
  have started to change waits until you save it.
- **The Live button** in the top bar shows the heartbeat. Click it to pause every update on this page (handy
  while you read a long table); click again to catch up at once.
- A tab you are not looking at checks nothing; it catches up when you come back. If the box is restarting the
  button says *Reconnecting…* and the page picks up again by itself.
- How it stays light: the box tells open pages *which* kind of data changed (a few bytes every few seconds), and
  a page asks for its new data only when something it shows has changed.

## Long lists and charts {#long-lists}
<!-- pages: / · keys: long list table scroll filter rows find show all resize chart axis labels time am pm -->

A table or list with more than a dozen rows scrolls inside its own frame, so the rest of the page stays one flick
away. The column headings stay at the top while the rows scroll under them.

- **The bar under the frame** says where you are (*41–60 of 230 rows*). Type in **Filter** to show only the
  rows that contain those words; the matches are highlighted. With the pointer over a list, press **/** to start
  typing; **Esc** clears it and **Enter** jumps to the first match.
- **The thin rail on the right** marks the rows worth seeing: red for alarms and failures, amber for
  warnings, green for rows that have just arrived, blue for filter matches. Click a mark to go to that row.
- **↑ 3 new** appears when rows arrive out of sight; click it to see them.
- **Show all** takes the frame away (**Fit** brings it back). Drag the dotted grip to make the frame taller or
  shorter; double-click the grip for the usual height. The box remembers this, and where you were, for each list.
- Printing a page prints every row.

**Charts** label their time axis on round times (every 15 minutes, every hour, every 6 hours…) and show only as many
labels as fit, so labels never run into each other. On a 12-hour clock, **AM** or **PM** is shown once, in the corner
under the numbers, and noon reads *12 PM*. Midnight is the day's name in bold, with a faint line up the chart.
Point at a chart to see exact values, with the time in a dark pill on the axis.

## Get help on the box {#help}
<!-- pages: / /help/ · keys: help manual search pdf download question mark f1 how do i tips -->

- Press **?** (or **F1**) on any page, or **Help** in the top bar: *Help for this page* shows the tips for where you
  are, and the search box answers "how do I…" questions as you type.
- [[System › Help & manual]] has every chapter, and **Download the whole manual (PDF)** builds a printable copy from
  this box, so it always matches the version you run.
- After an update, *What's new* lists what changed — and tips that changed are marked **Updated** for a while.
- In the terminal: `ehs help vouchers`, `ehs help "change wifi price"`, or `ehs help --pdf /tmp/manual.pdf`.
