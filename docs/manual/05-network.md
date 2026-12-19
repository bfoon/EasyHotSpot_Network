---
title: Network & internet
icon: bi-diagram-3
summary: Internet links with load balancing and failover, your networks, VLANs, DHCP, routes, DNS filtering and tests.
pages: /network/
---

The box connects your networks to the internet. Settings here are saved first and go live when you **Apply** — safely:
if a change cuts you off, the box rolls it back by itself.

## See the network ports {#interfaces}
<!-- pages: /network/interfaces/ · keys: interfaces ports nic eth link cable speed mac address -->

[[Network › Interfaces]] lists every port: its name, MAC address, whether a cable is in, its speed and addresses.
Use it to find which physical port is `eth0`, `eth1`… — unplug a cable and watch which one goes down.

## Add an internet link (WAN) {#wans}
<!-- pages: /network/wans/ · keys: wan internet link isp fibre 4g lte pppoe dhcp static add second internet -->

In [[Network › WAN & load balancing]] press **Add** and choose:

- the **port** it is plugged into;
- how it gets its address: **DHCP** (most ISP boxes and 4G routers), **static**, **PPPoE** (user name and password
  from the ISP) or **LTE**;
- its **download and upload speeds** in kbps — the box uses them to share the line fairly and keep it fast under load;
- **mode**: *load-balance* or *failover / backup only*, a **weight** and a **priority** (see the next tip).

Apply. The link's pill appears in the top bar: green when it works. Terminal: `ehs wan add Fibre eth0 --proto dhcp`.

## Give the box a fixed address (recommended) {#box-address}
<!-- pages: /network/address/ · keys: fixed ip static ip address box address dhcp changed new ip router reservation keep address recommended setup console -->

MikroTik routers send their logins to the box, and phones and printers open its pages. If the box gets its address
from your router's DHCP, it can get a different one at any lease, and everything pointing at it loses it. So give
it a fixed address on the network it shares with your main router. [[Network › Box address & DHCP/DNS]] shows each
internet port's address, and the dashboard reminds you while the address still comes from DHCP.

1. **Pick an address.** The page offers the one the box has now, plus free addresses it found high in the network
   (nothing answered when it asked for them). **Is it free?** checks any address you type.
2. **Check the gateway and DNS.** They are filled in from what DHCP gave the box.
3. **Press Use this fixed address.** It is applied in safe mode, and your browser follows the box to the new address.
   Press **Keep this address** there. If you don't within 3 minutes, the box goes back to its old address by itself,
   so a wrong address can't lock you out. MikroTik routers that send logins to the box are then pointed at the new
   address automatically.

Keeping the address the box has now? Also reserve it on your router (or move the router's DHCP range away from it),
so the router never gives it to another device.

You can do the same in the setup wizard (step 3), on the box's screen (menu **20**), or with `ehs ip fixed` — see
[the address commands](help:cli-address).

## The box as your network's DHCP server or DNS forwarder {#main-dhcp-dns}
<!-- pages: /network/address/ · keys: dhcp server main dhcp take over router dhcp off dns forwarder dns server cache block list rogue dhcp another dhcp server two dhcp servers reservation -->

When the box has a fixed address on your network, it can do more for that network. Your router stays the gateway
to the internet.

- **Main DHCP server.** The box hands out the addresses instead of your router. Choose the range (.100–.199 is
  suggested), the lease time, the gateway handed out (your router), and the DNS handed out: the box, your router,
  or other servers. Tick **Keep these on their address** so your MikroTik routers and known devices keep their
  addresses as reservations. Press **Apply**, then **turn your router's DHCP off**: two DHCP servers on one network
  hand out clashing addresses.
- **DNS forwarder.** Devices on that network may ask the box for names. Answers are cached, your block lists and
  SafeSearch apply, and local names resolve. **Point my MikroTiks' DNS at the box** makes your MikroTik routers use
  it too.
- **Who hands out addresses here?** asks the network which DHCP servers answer, and shows the box's own and any
  other. Every 15 minutes the box also checks each network where it hands out addresses. If another DHCP server
  appears (a home router plugged into the hotspot, or your router's DHCP left on), you get an alert.

The same from the terminal: `ehs serve dhcp on`, `ehs serve dns on`, `ehs serve scan`. On the box's screen, use
menu **21**.

## Load balancing and failover {#load-balancing}
<!-- pages: /network/wans/ · keys: load balance failover backup weight priority sticky per client per connection two internet links combine -->

- **Load-balance** links share the traffic by their **weight** (a weight of 3 gets three times the new connections of
  a weight of 1).
- **Failover** links are only used when the others are down, lowest **priority** first.
- **Load-balance method**: *per client* (sticky — banking and video calls stay on one link; the safe choice) or *per
  connection* (fastest, but some sites may log people out).

The box checks every link from the inside every 5 seconds and drops a dead one in about 15 seconds — even if the web
interface is busy — and takes it back when it recovers. [[System › Monitoring & alerts]] tells you when a link goes
down or comes back.

## Make your networks: hotspot, office, guest, management {#networks}
<!-- pages: /network/networks/ · keys: lan network subnet zone hotspot office guest management dhcp range gateway address isolate -->

Each network in [[Network › LAN / hotspot networks]] has a port (or bridge or VLAN), the **box's address** on it (for
example `10.20.0.1/22`), DHCP on or off with its range and lease time, and a **zone**:

- **Hotspot** — customers, behind the login page.
- **Private LAN** — your office: no login page, kept apart from the hotspot.
- **Guest** — open, isolated.
- **Management** — where your access points, switches and admin computers live.

A hotspot network can have a **total shaped bandwidth**; 0 means the sum of your internet links.

## Bridges and VLANs {#bridges-vlans}
<!-- pages: /network/bridges/ · keys: bridge vlan tagged switch trunk port isolation several ports -->

[[Network › Bridges & VLANs]] joins several ports into one network (a bridge), or carries several networks on one
cable with VLAN tags to a managed switch. **Isolate ports** stops clients on different ports of a bridge from seeing
each other.

## DHCP leases and fixed addresses {#dhcp}
<!-- pages: /network/leases/ · keys: dhcp lease reservation fixed ip static address printer camera hostname -->

[[Network › DHCP leases]] shows every device that got an address. Make one permanent — a printer, a camera, an access
point — straight from its lease row.

When a MikroTik hands out the addresses (its customers get them from the router's DHCP, not the box's), the page
shows **Given by the router** with that router's leases too: connected or waiting, host name, time left. It follows
the router by itself every 15 seconds. **Keep** makes that address permanent on the router (routers the box manages;
on a Watch-only router do it in Winbox). The search box finds an address, a MAC or a name in every list.

## Routes and WAN pins {#routes}
<!-- pages: /network/routes/ · keys: route static route wan pin policy routing send client out of link -->

[[Network › Routes & WAN pins]]:

- **Static routes** — reach a network behind another router.
- **WAN pins** — send one client, or traffic to one destination, out of a chosen internet link (the office through the
  fibre, the hotspot through 4G, a bank through the line it trusts).

## DNS, block lists and SafeSearch {#dns}
<!-- pages: /network/dns/ · keys: dns block sites block list ads malware adult gambling safesearch youtube doh local records upstream -->

[[Network › DNS & filtering]]:

- **Upstream DNS** servers and a big cache, so pages open fast.
- **Block lists** you can download and turn on: ads, malware, adult, gambling and more; plus your own **blocked
  domains**, one per line.
- **Force SafeSearch** on Google, Bing and YouTube.
- **Force all DNS through this box** and **Block DNS-over-HTTPS** — so filtering can't be bypassed (both on by
  default).
- **Local records** — names for devices on your network.

## Test the connection {#diagnostics}
<!-- pages: /network/diag/ · keys: ping traceroute mtr dns lookup test internet slow is the internet down check -->

[[Network › Diagnostics]] runs **ping**, **traceroute**, **mtr**, **DNS** lookups and **arping** from the box, out of
any link you choose. In the terminal: `ehs diag ping 8.8.8.8 --iface eth1`, and `ehs net check` for a full "is this box
online?" check (routes, DNS, test downloads). Console menu option **14** does the same check.
