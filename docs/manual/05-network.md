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
- **A MikroTik behind the box** hides all its customers behind its own address, so *per client* sends **all** of them
  out one line — the box sees one client. Use *per connection* then (and pin banking sites to one line in
  [Routes and WAN pins](help:routes)). The [network doctor](help:network-doctor) tells you when this happens.
- Give each line a **weight that follows its speed**: a 40 Mbps fibre and a 10 Mbps line want 4 : 1, not 1 : 1.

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
<!-- pages: /network/leases/ · keys: dhcp lease reservation fixed ip static address printer camera hostname pool full address map logged in voucher ending soon private mac -->

[[Network › DHCP leases]] shows every device that got an address. On top: how many have one, how many are
**logged in** (a voucher or a login), reserved, **ending soon** (within 30 minutes), using a **private MAC** (one the
phone made up for this Wi-Fi) and blocked. Each network the box hands addresses out on has a card: how full it is
and an **address map** — a square per address: free, leased, logged in, reserved, ending soon, blocked, this box.
Click a square to find that device in the list; **Show these** lists only that network's devices.

Every device says what it probably is (phone, computer, camera, printer, TV… from its maker and its name), who is
logged in on it (click the voucher to open it), its traffic today (**explore** opens it in
[[Traffic analytics › Explorer]]'s drill-down) and how long its lease still runs (the ring empties as it ends). The
chips above the list show only the logged-in, not logged in, reserved, ending-soon, private-MAC or blocked devices;
*Sort* orders them by address, name, lease end, traffic or kind. **Usage**, **Disconnect** and **Block hotspot** are
on the row; **⋯** reserves the address (make it permanent — a printer, a camera, an access point) or releases it.

When a MikroTik hands out the addresses (its customers get them from the router's DHCP, not the box's), the page
shows **Given by the router** with that router's leases, told the same way: what each device is, the voucher it is
logged in with (the box is the router's RADIUS), its traffic today, connected or waiting (and when it was last seen),
and its lease time left out of the pool's lease time. The router's own pool gets a card with its address map, and
the counts on top add up the box and every router; the chip **Not connected** shows the devices that went away. It follows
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

## Why is it slow? The network doctor {#network-doctor}
<!-- pages: /network/diag/ · keys: slow internet why slow faster speed bottleneck narrowest doctor root cause 2mbps plan mikrotik slower than the line load balancing weights bufferbloat -->

[[Network › Doctor & tools]] › **Run the doctor** measures every link of the chain, the way a technician would:

1. **Each internet line**, through its own port: download, upload, the delay when quiet and when the line is full
   (*bufferbloat*, graded A–F), and drops — at the line's own modem, or behind it.
2. **The box**: its processor (each core), its ports (speed, duplex, damaged packets), the connection table.
3. **How the lines are shared**: which devices go out which line right now, and whether the weights follow the speeds.
4. **Each MikroTik**: its processor while it downloads, the port and cable towards the box, a download from the box
   (the cable, switch or radio link between them) and one from the internet (all it really gets).
5. **Your customers' side**: the speed each plan allows, how many are online, how full the lines are now, and whether a
   shaped hotspot network is held below what the lines give.

It then draws the chain — lines → box → each router → each customer — marks the **narrowest point**, says in plain
words why it is slow, and lists what to look at with a **fix** button where the box can put it right (share the lines
per connection, weights that follow the speeds, the smart queue, the lines' speeds, faster DNS). A fix changes the
box's settings only: press **Apply** afterwards, as for any change. **Quick check** leaves out the uploads and DNS
(about 30 seconds).

It takes one to three minutes and downloads about 25 MB per line and per router (set it in **History**). Run it while
customers complain: it measures the network as it is at that moment. In the terminal: `ehs doctor` (`--quick`,
`--router NAME`, `--fix KEY`, `--last`); on the box's own screen: console option **7**.

## Make the internet faster: the usual causes {#faster}
<!-- pages: /network/diag/ · keys: make internet faster slow hotspot 2 mbps plan speed test phone mikrotik slower than core line load balance one line slow weight smart queue cake burst cpu cable 100 -->

The doctor finds these by itself; here is what each one means.

- **A plan's speed is a ceiling.** A customer on a 2 Mbps plan never gets more than 2 Mbps, however fast your lines
  are — so a speed test on their phone shows 2 Mbps at best. That is the plan, not a fault. A **burst** (for
  example 2 Mbps with bursts to 8 Mbps for the first seconds, in [[Hotspot business › Plans]]) makes pages and
  WhatsApp open fast while videos stay at the plan's speed.
- **All of a MikroTik's customers on one line.** With *per client* sharing, the box sees a router as one client and
  sends everything it carries out one line — perhaps the slow one ([load balancing](help:load-balancing)).
- **Weights that ignore the speeds.** At 1 : 1 a slow line gets half the connections, and those customers crawl.
- **Bufferbloat.** When one person downloads, everyone else waits in the modem's queue: pages hang, calls break up.
  The line's **smart queue**, set just below its real upload speed, cures it ([internet links](help:wans)).
- **The lines' speeds typed too low, or not at all.** A hotspot network on the box shares the speeds entered for the
  lines (100 Mbps if none): typed lower than the lines really give, everyone is held below them.
- **The router's processor.** A small MikroTik running a hotspot handles every packet by hand; at 85–100 % it is the
  limit. Fewer simple queues, or a stronger router.
- **A cable at 100 Mb/s** (a broken pair) or **damaged packets** on a port.
- **The lines are simply full** at busy hours: more customers pulling than the lines carry. More bandwidth, a lower
  plan speed, or a fair-use limit for the heaviest users.

## The tools: speed test, line watch, path, DNS, packets, ports {#diagnostics}
<!-- pages: /network/diag/ · keys: ping traceroute mtr dns lookup test internet speed test line watch packet loss drops isp modem mtu port blocked dns speed -->

Under the doctor, [[Network › Doctor & tools]] has the tools to look for yourself:

- **Speed test**: each line on its own, several downloads at once (so a fast line is filled), the delay quiet → busy
  and its grade. `ehs speedtest`.
- **Line watch**: once a second, each line pings **its own modem** and two places on the internet, for 1 to 30
  minutes, drawn live. Drops at the modem = the cable, the modem or a radio link; the modem answers but the internet
  behind it drops = the ISP (keep the result: it is dated proof). `ehs net watch --seconds 300`.
- **Ping & path**: ping, traceroute, a name lookup, ARP ping, and **Path** — every hop with its loss and delay; it marks
  where loss starts and lasts to the end (loss at one hop only is that router ignoring pings). `ehs net path 8.8.8.8`.
- **DNS**: the box's cache, your upstream servers, Cloudflare, Google, Quad9 and OpenDNS, timed on popular names.
  `ehs net dns`.
- **Packet size & ports**: the biggest whole packet on each line (1500 normal, 1492 on PPPoE; smaller makes some sites
  hang half-loaded), and whether a TCP port can be reached through each line (an ISP blocking mail or SIP).
  `ehs net mtu`, `ehs net port example.com 443`.

`ehs net check` (or console option **14**) still tests routes, DNS and downloads from the box in one go.

## Who uses the internet, the box's ports, routers and captures {#network-tools-more}
<!-- pages: /network/diag/ · keys: who uses bandwidth top talkers torch connection table ports errors duplex cpu router speed packet capture wireshark tcpdump history scheduled speed test -->

- **Who uses it**: the box's own customers, measured over three seconds, and the routers' customers as their routers
  report them; **Which line each device uses** reads the connection table. `ehs net top`, `ehs net share`.
- **The box**: each port's link speed, duplex, damaged and dropped packets, the processor per core, the queues on the
  lines. `ehs net facts`.
- **Routers**: measure one MikroTik (processor while downloading, the cable from the box, what it gets from the
  internet), see who uses it now, or ping from it. `ehs net router NAME [top]`.
  - **Who uses it now** uses the router's Torch, which needs the **sniff** right. The box asks for that right when it
    sets up its login. On a router set up before this, RouterOS answers *not enough permissions (9)*. The box then
    reads the hotspot's own counters instead (or the simple queues), and shows the line that gives the right.
  - To give it, use **Fix the box's login on this router** on the router's page, or paste that line in the router's
    terminal as admin.
- **Capture**: a packet capture (tcpdump) for Wireshark, filtered (`host 10.5.0.23 and port 443`). It holds what people
  send: only administrators download it, it is removed after a day, and each one is in the audit log.
  `ehs net capture eth1 --filter "port 53"`.
- **History**: every test is kept; the chart shows each line's speed over 30 days. **Test the lines by themselves every
  N hours** shows when a line is slow (in the evening?) — mind lines paid by the gigabyte.

## Is it the Wi-Fi or the internet? The speed test for phones {#speed-phones}
<!-- pages: /network/diag/ · keys: phone laptop wifi slow speed test customer device signal is it the wifi speed page qr -->

Open `/speed/` on the box (for example `http://192.168.88.1/speed/`) on the phone or laptop that is slow, or scan the
QR code in **Phones & laptops** — no login needed, only from your own networks. It measures the Wi-Fi and cables
between that device and the box, then the internet through the same way, and says which is the slow part (weak
Wi-Fi, a slow-answering Wi-Fi, the plan's speed, or the internet). Each result appears in **Phones & laptops**, with
the customer and router it came from. A MikroTik's customers reach it at the box's address the router uses.
