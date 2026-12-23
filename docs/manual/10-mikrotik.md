---
title: MikroTik controller
icon: bi-diagram-3
summary: Make the box the brain of your MikroTik routers — logins, vouchers, the login page, protection and traffic.
pages: /mikrotik/
---

Put the box on the same network as one or more MikroTik routers. The routers keep doing what they are good at — Wi-Fi,
switching, the hotspot — and the box becomes their brain: it checks every code, records time, data and sales, and can
log people off or change their speed.

## How the box and a MikroTik work together {#mikrotik-overview}
<!-- pages: /mikrotik/ · keys: mikrotik routeros radius brain controller how it works hotspot router -->

- **Logins** — the router asks the box (RADIUS) at every login. The box checks the code exactly like its own hotspot
  and answers with the time left and the speed. A refusal carries the reason, which the router's login page shows.
- **Recording** — the router reports usage every minute. Each MikroTik customer is an ordinary box session: time and
  data are charged, sales and reports count them, and the phone app and TapTap see them.
- **Control** — log out, add time or change speed from the box, the phone app or TapTap; the box tells the router.
- **Light on the router** — no scripts or schedulers on the MikroTik; one short API login a minute for its health.

RouterOS 6.43 and newer, including 7.x.

## A new MikroTik from zero: the starter configuration {#mikrotik-starter}
<!-- pages: /mikrotik/ · keys: starter configuration new router setup script rsc ports change wan lan hotspot reset from zero txt pdf -->

One script sets up a new router (RouterOS 7) the way TapTap K works: customers on a hotspot with the router's own
addresses and login page, a laptop port, a port for the box, two internet lines shared per customer with failover,
the router's Wi-Fi on the hotspot, and the session keeper. Every port and network is a setting at the top.

1. [[MikroTik controller › Starter configuration]]: change the ports and networks, **Make the script**, download
   `ehs-starter.rsc` (or `sudo ehs router-starter wan1Port=ether2 hsPorts=ether3,ether4 --out ehs-starter.rsc`;
   `--keys` lists every setting). The page checks your values: a port used twice, networks that overlap, a range that
   holds the router's own address are refused.
2. Winbox › **Files**: upload `ehs-starter.rsc`. New Terminal:
   `/system reset-configuration no-defaults=yes skip-backup=yes run-after-reset=ehs-starter.rsc` — the router restarts
   empty and runs it by itself (a Winbox session that drops can't stop it half way). On a router already reset with no
   defaults: `/import ehs-starter.rsc`. Running it again is safe: it replaces what it made (marked *EHS setup*).
3. Plug the laptop into the management port, Winbox to the router's management address, and make the users — your
   own and **easyhotspot** for the box — with passwords you type; then `/user disable admin`.
4. Add the router on the box ([Add a MikroTik router](help:mikrotik-add)) at its box-port address, user
   **easyhotspot**. **Connect** to let the box check vouchers, or **Watch only** to keep the router on its own.

Leave a line's gateway blank (or line 2's port) for one internet line only: no sharing rules are made. *wifi* `no`
leaves the radios alone. With TapTap K's values:

```
# ===== EasyHotSpot starter configuration for a new MikroTik (RouterOS 7) =====
# Change the values in SETTINGS only.
# How to run it (the router must have no configuration, or be reset with this script):
#   1. Winbox > Files: upload this file as ehs-starter.rsc
#   2. New Terminal: /system reset-configuration no-defaults=yes skip-backup=yes run-after-reset=ehs-starter.rsc
#   (or, on a router already reset with no defaults: /import ehs-starter.rsc)
# Then connect to the management port and set the users (see the guide).
# Line sharing: yes.
{
# ---------- SETTINGS: change these ----------
# Router name - Its identity: the name the box and TapTap show.
:local routerName "TapTap K"
# Internet line 1 port - The cable from the first ISP router (Starlink).
:local wan1Port "ether1"
# Line 1 gateway - That ISP router's address. Blank: no line sharing.
:local wan1Gw "192.168.1.1"
# Internet line 2 port - The second ISP router. Blank: one line only.
:local wan2Port "ether3"
# Line 2 gateway - That ISP router's address (must differ from line 1's).
:local wan2Gw "192.168.0.1"
# Customer ports - Ports to access points or switches, comma-separated (the Wi-Fi joins by itself).
:local hsPorts "ether2"
# Customer network (router address) - The router on the customers' side.
:local hsAddr "172.16.0.1/16"
# Customer address range - What phones get from the router's DHCP.
:local hsPool "172.16.1.1-172.16.255.254"
# Management port - Your laptop's port (Winbox). Blank: none.
:local adminPort "ether4"
# Management network (router address)
:local adminAddr "192.168.88.1/24"
# Management address range
:local adminPool "192.168.88.10-192.168.88.100"
# EasyHotSpot box port - The cable to the box.
:local boxPort "ether5"
# Box network (router address) - The box takes another address here (10.10.10.2).
:local boxAddr "10.10.10.1/29"
# Login page name - What phones show for the login page.
:local loginName "login.wifi"
# Router Wi-Fi on the hotspot - yes or no.
:local wifi "yes"
# Wi-Fi name - Open network: the login page is the lock.
:local ssid "TapTap WiFi"
# Wi-Fi country - Sets the legal channels and power.
:local country "Gambia"
# DNS servers - Not the ISPs': they fail with their line.
:local dns "1.1.1.1,8.8.8.8,9.9.9.9"
# Session keeper - Dropped customers logged back in by themselves (yes or no).
:local keeper "yes"
# worked out from the networks above (change them together with them)
:local hsGw "172.16.0.1"
:local hsNet "172.16.0.0/16"
:local adminGw "192.168.88.1"
:local adminNet "192.168.88.0/24"
:local boxNet "10.10.10.0/29"
# ---------- nothing to change below this line ----------
:delay 10s
:log info "EHS starter: begin"
:put "EHS starter: begin"
/system identity set name=$routerName

# ===== 1. interface lists: WAN (internet lines), LAN (everything inside), MGMT (who may manage the router)
:foreach l in={"WAN";"LAN";"MGMT"} do={
  :if ([:len [/interface list find name=$l]] = 0) do={ /interface list add name=$l comment="EHS setup" }
}
/interface list member remove [find comment="EHS setup"]
/interface list member add list=WAN interface=$wan1Port comment="EHS setup"
:if ($wan2Port != "") do={ /interface list member add list=WAN interface=$wan2Port comment="EHS setup" }

# ===== 2. bridges: customers (hotspot) and management; the box keeps its own port
:if ([:len [/interface bridge find name=bridge-hotspot]] = 0) do={
  /interface bridge add name=bridge-hotspot comment="EHS setup: customers"
}
:if ([:len [/interface bridge find name=bridge-admin]] = 0) do={
  /interface bridge add name=bridge-admin comment="EHS setup: management"
}
:foreach p in=[:toarray $hsPorts] do={
  /interface bridge port remove [find interface=$p]
  /interface bridge port add bridge=bridge-hotspot interface=$p comment="EHS setup"
}
:if ($adminPort != "") do={
  /interface bridge port remove [find interface=$adminPort]
  /interface bridge port add bridge=bridge-admin interface=$adminPort comment="EHS setup"
}
:foreach p in={$boxPort;$wan1Port;$wan2Port} do={
  :if ($p != "") do={ /interface bridge port remove [find interface=$p] }
}
/interface list member add list=LAN interface=bridge-hotspot comment="EHS setup"
/interface list member add list=LAN interface=bridge-admin comment="EHS setup"
/interface list member add list=LAN interface=$boxPort comment="EHS setup"
/interface list member add list=MGMT interface=bridge-admin comment="EHS setup"
/interface list member add list=MGMT interface=$boxPort comment="EHS setup"

# ===== 3. addresses
/ip address remove [find comment~"^EHS setup"]
/ip address add address=$hsAddr interface=bridge-hotspot comment="EHS setup: customers"
/ip address add address=$adminAddr interface=bridge-admin comment="EHS setup: management"
/ip address add address=$boxAddr interface=$boxPort comment="EHS setup: the EasyHotSpot box"

# ===== 4. internet lines (DHCP from the ISP routers; line 2 is the backup in the main table)
/ip dhcp-client remove [find comment="EHS setup"]
/ip dhcp-client remove [find interface=$wan1Port]
/ip dhcp-client add interface=$wan1Port add-default-route=yes default-route-distance=1 use-peer-dns=no use-peer-ntp=no comment="EHS setup" disabled=no
:if ($wan2Port != "") do={
  /ip dhcp-client remove [find interface=$wan2Port]
  /ip dhcp-client add interface=$wan2Port add-default-route=yes default-route-distance=2 use-peer-dns=no use-peer-ntp=no comment="EHS setup" disabled=no
}

# ===== 5. DNS that doesn't depend on an ISP; the router answers its customers
/ip dns set servers=[:toarray $dns] allow-remote-requests=yes cache-size=10240KiB
/ip dns static remove [find comment="EHS setup"]

# ===== 6. addresses for customers and for the management laptop
:do { /ip hotspot remove [find name=hotspot1] } on-error={}
:do { /ip dhcp-server remove [find name=hs-dhcp] } on-error={}
:do { /ip dhcp-server remove [find name=admin-dhcp] } on-error={}
/ip dhcp-server network remove [find comment="EHS setup"]
:do { /ip pool remove [find name=hs-pool] } on-error={}
:do { /ip pool remove [find name=admin-pool] } on-error={}
/ip pool add name=hs-pool ranges=$hsPool comment="EHS setup"
/ip dhcp-server add name=hs-dhcp interface=bridge-hotspot address-pool=hs-pool lease-time=1h disabled=no comment="EHS setup"
/ip dhcp-server network add address=$hsNet gateway=$hsGw dns-server=$hsGw comment="EHS setup"
/ip pool add name=admin-pool ranges=$adminPool comment="EHS setup"
/ip dhcp-server add name=admin-dhcp interface=bridge-admin address-pool=admin-pool lease-time=1d disabled=no comment="EHS setup"
/ip dhcp-server network add address=$adminNet gateway=$adminGw dns-server=$adminGw comment="EHS setup"

# ===== 7. the hotspot: login page, remembered devices
:do { /ip hotspot profile remove [find name=hs-profile] } on-error={}
/ip hotspot profile add name=hs-profile hotspot-address=$hsGw dns-name=$loginName html-directory=hotspot login-by=cookie,http-chap,http-pap,mac-cookie use-radius=no http-cookie-lifetime=3d
/ip hotspot add name=hotspot1 interface=bridge-hotspot address-pool=hs-pool profile=hs-profile disabled=no
/ip hotspot user profile set [find default=yes] shared-users=1 add-mac-cookie=yes mac-cookie-timeout=3d keepalive-timeout=2m
:if ([:len [/file find name="hotspot/login.html"]] = 0) do={
  :do { /ip hotspot reset-html hotspot1 } on-error={ :log warning "EHS starter: no login pages yet - push them from TapTap or the box" }
}

# ===== 8. internet for the customers, the router closed to the internet
/ip firewall nat remove [find comment~"^EHS setup"]
/ip firewall nat add chain=srcnat out-interface-list=WAN action=masquerade comment="EHS setup: internet for the customers"
/ip firewall filter remove [find comment~"^EHS setup"]
/ip firewall filter add chain=input connection-state=established,related,untracked action=accept comment="EHS setup: replies"
/ip firewall filter add chain=input connection-state=invalid action=drop comment="EHS setup: broken packets"
/ip firewall filter add chain=input protocol=icmp action=accept comment="EHS setup: ping"
/ip firewall filter add chain=input in-interface-list=WAN action=drop comment="EHS setup: nothing else from the internet"
/ip firewall filter add chain=forward connection-state=invalid action=drop comment="EHS setup: broken packets"

# ===== 9. who may manage the router: the laptop port and the box; customers only see the login page
/ip service set telnet disabled=yes
/ip service set ftp disabled=yes
/ip service set api-ssl disabled=yes
/ip service set www disabled=no available-from=[:toarray "$adminNet,$hsNet,$boxNet"]
/ip service set winbox available-from=[:toarray "$adminNet,$boxNet"]
/ip service set ssh available-from=[:toarray "$adminNet,$boxNet"]
/ip service set api disabled=no available-from=[:toarray "$boxNet"]
/ip neighbor discovery-settings set discover-interface-list=MGMT
/tool mac-server set allowed-interface-list=MGMT
/tool mac-server mac-winbox set allowed-interface-list=MGMT

# ===== 10. two lines: shared per logged-in customer, each one the other's backup
/ip firewall mangle remove [find comment~"EHS-LB"]
/ip route remove [find comment~"EHS-LB"]
/routing table remove [find comment~"EHS-LB"]
/interface list member remove [find list=EHS-WAN]
/interface list remove [find name=EHS-WAN]
/ip firewall address-list remove [find list=ehs-local]
:if ($wan2Port != "" && $wan1Gw != "" && $wan2Gw != "") do={
  /interface list add name=EHS-WAN comment="EHS-LB"
  /interface list member add list=EHS-WAN interface=$wan1Port
  /interface list member add list=EHS-WAN interface=$wan2Port
  :foreach n in={"10.0.0.0/8";"172.16.0.0/12";"192.168.0.0/16";"100.64.0.0/10"} do={
    /ip firewall address-list add list=ehs-local address=$n
  }
  /routing table add name=to-isp1 fib comment="EHS-LB"
  /routing table add name=to-isp2 fib comment="EHS-LB"
  /ip firewall mangle
  add chain=prerouting in-interface=$wan1Port connection-mark=no-mark action=mark-connection new-connection-mark=isp1-conn passthrough=yes comment="EHS-LB came in on ISP1"
  add chain=prerouting in-interface=$wan2Port connection-mark=no-mark action=mark-connection new-connection-mark=isp2-conn passthrough=yes comment="EHS-LB came in on ISP2"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=no-mark per-connection-classifier=both-addresses:2/0 action=mark-connection new-connection-mark=isp1-conn passthrough=yes comment="EHS-LB customers half 1"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=no-mark per-connection-classifier=both-addresses:2/1 action=mark-connection new-connection-mark=isp2-conn passthrough=yes comment="EHS-LB customers half 2"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=isp1-conn action=mark-routing new-routing-mark=to-isp1 passthrough=no comment="EHS-LB out ISP1 customers"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=isp2-conn action=mark-routing new-routing-mark=to-isp2 passthrough=no comment="EHS-LB out ISP2 customers"
  add chain=output dst-address-list=!ehs-local connection-mark=isp1-conn action=mark-routing new-routing-mark=to-isp1 passthrough=no comment="EHS-LB router replies ISP1"
  add chain=output dst-address-list=!ehs-local connection-mark=isp2-conn action=mark-routing new-routing-mark=to-isp2 passthrough=no comment="EHS-LB router replies ISP2"
  add chain=forward protocol=tcp tcp-flags=syn action=change-mss new-mss=clamp-to-pmtu passthrough=yes comment="EHS-LB MSS clamp"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan1Gw routing-table=to-isp1 distance=1 check-gateway=ping comment="EHS-LB isp1 main"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan2Gw routing-table=to-isp1 distance=2 check-gateway=ping comment="EHS-LB isp2 backup"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan2Gw routing-table=to-isp2 distance=1 check-gateway=ping comment="EHS-LB isp2 main"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan1Gw routing-table=to-isp2 distance=2 check-gateway=ping comment="EHS-LB isp1 backup"
}

# ===== 11. the router's own Wi-Fi on the hotspot (RouterOS 7 wifi package; skipped on routers without it)
:if ($wifi = "yes") do={
  :do {
    :do { /interface wifi security remove [find name="hs-open"] } on-error={}
    :do { /interface wifi datapath remove [find name="hs-path"] } on-error={}
    :do { /interface wifi configuration remove [find name="hs-wifi"] } on-error={}
    /interface wifi security add name=hs-open authentication-types=""
    /interface wifi datapath add name=hs-path bridge=bridge-hotspot client-isolation=yes
    /interface wifi configuration add name=hs-wifi mode=ap ssid=$ssid security=hs-open datapath=hs-path
    :do { /interface wifi configuration set [find name="hs-wifi"] country=$country } on-error={ :log warning "EHS starter: Wi-Fi country not set" }
    :foreach w in=[/interface wifi find where !master-interface] do={
      /interface bridge port remove [find interface=[/interface wifi get $w name]]
      /interface wifi set $w configuration=hs-wifi disabled=no
    }
  } on-error={ :log warning "EHS starter: Wi-Fi skipped (no wifi package, or the radios refused)"; :put "Wi-Fi skipped" }
}

# ===== 12. session keeper: a dropped customer is logged back in by itself (the box takes it over later)
/system scheduler remove [find name=ehs-session-keeper]
/system script remove [find name=ehs-session-keeper]
:if ($keeper = "yes") do={
  /system script add name=ehs-session-keeper comment="EasyHotSpot: session keeper" source={
:local radius false
:global ehsKeep
:if ([:typeof $ehsKeep] != "array") do={ :set ehsKeep [:toarray ""] }
:local fresh [:toarray ""]
:foreach k,v in=$ehsKeep do={
  :local act [:len [/ip hotspot active find where mac-address=$k]]
  :local ck [:len [/ip hotspot cookie find where mac-address=$k]]
  :if ($act = 0 && $ck > 0) do={ :set ($fresh->$k) $v }
}
:set ehsKeep $fresh
:foreach h in=[/ip hotspot host find where authorized=no bypassed=no] do={
  :local mac [/ip hotspot host get $h mac-address]
  :local ip [/ip hotspot host get $h address]
  :local c [/ip hotspot cookie find where mac-address=$mac]
  :if ([:len $c] > 0 && [:len $ip] > 0) do={
    :local n ($ehsKeep->$mac)
    :if ([:typeof $n] != "num") do={ :set n 0 }
    :set n ($n + 1)
    :set ($ehsKeep->$mac) $n
    :if ($n <= 3 || ($n % 8) = 0) do={
      :local u [/ip hotspot cookie get [:pick $c 0] user]
      :local pw $u
      :local uid [/ip hotspot user find where name=$u]
      :if ([:len $uid] > 0) do={ :set pw [/ip hotspot user get [:pick $uid 0] password] }
      :if ($radius && ($n % 2) = 0) do={ :set u $mac; :set pw "" }
      :do { /ip hotspot active login user=$u password=$pw mac-address=$mac ip=$ip } on-error={}
    }
  }
}
}
  /system script set [find name=ehs-session-keeper] policy=read,write,test,sensitive
  /system scheduler add name=ehs-session-keeper interval=15s on-event="/system script run ehs-session-keeper" policy=read,write,test,sensitive comment="EasyHotSpot: session keeper"
}

# ===== done
:log info "EHS starter: done"
:put "EHS starter: done. Now set the users (see the guide), then add the router on the EasyHotSpot box."
/ip address print where comment~"EHS setup"
/ip dhcp-client print
/ip hotspot print
}
```

## Add a MikroTik router {#mikrotik-add}
<!-- pages: /mikrotik/ · keys: add mikrotik router api user winbox terminal connect test radius secret module -->

1. Turn on [[System › Modules]] › *MikroTik controller*.
2. In [[MikroTik controller › MikroTik routers]] fill in the router's address and press **Add and test**. The page shows
   three lines to paste into the router's terminal (Winbox › New Terminal): a user that works only from the box's
   address and only over the API. **Copy** puts them on your clipboard.
3. The box reads the router's name, model, RouterOS version and load.
4. **Connect** (hotspot brain): the box becomes the hotspot's RADIUS server with a random secret, turns on incoming
   log-off / speed changes, sets the hotspot profiles to report usage every minute, and lets customers reach the box
   before login. Everything it changes is remembered: **Undo all changes** puts the router back exactly.
5. Press **Apply** once, so the box's firewall accepts the router's RADIUS.
6. Join the MikroTik's Wi-Fi and log in with a box voucher. [[MikroTik controller › RADIUS log]] shows every check.

**Watch only** reads health and online users and changes nothing on the router.

## When a router's address changes (DHCP) {#mikrotik-address}
<!-- pages: /mikrotik/ · keys: router address changed dhcp new ip lost connection offline cant reconnect moved find router reserve static lease fixed address serial mac -->

A router that gets its address by DHCP can get a new one: after a restart, when its lease runs out, or after a
power cut. The box now follows it by itself. The **Its address** card on the router's page shows the address,
how the router got it, and every move.

- **The box knows the router by what doesn't change:** its serial number, software ID and MAC addresses, not its
  address. It checks them every minute. If another router answers at the old address (two routers swapped
  addresses), the box notices and won't manage the wrong one.
- **Logins keep working.** The router's RADIUS isn't tied to its DHCP address any more. Its RADIUS packets are
  recognised by its secret, even from a new address. The firewall lets in the whole network it gets its address
  from.
- **The box finds it within a minute or two.** It uses the router's own RADIUS packets, its "I have a new address"
  call, the box's neighbour table and DHCP leases, MikroTik discovery, and a signed probe across the network it
  was on.
- **Nothing secret goes to a stranger.** Before the box logs in at a new address, the router must sign an answer
  with its own RADIUS secret. Only then does the box log in and compare the serial number and MAC addresses. A
  watch-only router must also have its MAC address seen at that address by the box.
- **Everything follows:** the API, RADIUS, logging customers out and changing speeds, Traffic Flow, the box's
  firewall (at once, no **Apply** needed) and the router's own RADIUS settings.

Press **Find it now** to look straight away. If you know where it went, open **It is somewhere else?**, type the
address and press **Use it**; the box still checks it is the same router.

**Keep the address fixed.** If the box gives the router its address, press **Keep … for it** to reserve it on the
box's DHCP, then press **Apply**. Otherwise, reserve the address on the DHCP server shown on the card.

After the update, press **Apply** once so the firewall gets the new address lists. From then on the box keeps
them up to date by itself.

## Who checks the voucher: the box or the router {#mikrotik-vouchers}
<!-- pages: /mikrotik/ · keys: vouchers tab who checks codes radius backup netwatch router decides copies sync offline box down -->

On the router's **Vouchers** tab choose who says yes at login. The box always keeps the master copy of every code.

| Choice | Checked by | If the box is down |
|---|---|---|
| **The box decides** | the box (RADIUS) | no new logins |
| … with **backup copies** | the box; switched-off copies on the router turn on by Netwatch when the box stops answering | logins keep working |
| **The router decides, the box records** | the router — instant; usage still reaches the box every minute | logins keep working |
| **The router on its own** | the router, no RADIUS; the box reads who is online every minute | logins keep working |

You also choose which **plans** go to the router, whether **every code** or only **codes made for this router** are
copied, and the most copies. Only changes travel; used-up or disabled codes are taken off the router and their users
logged out. Codes you made on the router yourself are never touched. **Sync now** sends the differences at once.

**Make codes for this router**: plan and quantity give a printed batch, copied straight to the router. Ticked "only for
this router", those codes work nowhere else.

## The login page customers see on the router {#mikrotik-portal}
<!-- pages: /mikrotik/ · keys: router login page portal live copy hotspot folder upload automatically guard own page taptap fetch tiklab -->

On the router's **Overview** tab, *Customer portal on this router*, choose one of three:

- **The router's own page** — the box leaves the router's hotspot folder alone.
- **The box's portal, live** — the router never shows its own page. It keeps four small hand-off pages that send each
  phone to the box with the router's details; customers see the box's latest page (TapTap's updates included), and
  the login still goes through the router. Nothing to upload when the page changes. If the box doesn't answer within
  3.5 seconds, the router shows a plain login page so nobody is stuck.
- **A copy on the router** — the box uploads its portal into the router's folder, so it keeps working while the box is
  away. **Upload the latest automatically** sends every change (a TapTap update, another design, new prices) within
  a minute; off, the copy only changes when you press **Send now**.

**Which portal**: whatever customers see on the box, EasyHotSpot's page, or one design. **Portal guard** checks the
router's folder every 5 minutes and puts the box's portal back if something replaced it. **Take the router's page onto
the box** copies the router's own pages into the box's library.

> **Note:** Files go by download, written over the API, or by FTP — whatever the router accepts. Simulators such as
> TikLab, where downloads are switched off, work too.

## Protect the router (firewall, DDoS, one blocklist) {#mikrotik-protection}
<!-- pages: /mikrotik/ · keys: protection shield firewall ddos syn flood ping flood port scan brute force blocklist spamhaus -->

On the router's **Protection** tab, **Turn protection on**: the box writes a rule pack at the top of the router's
firewall (every rule commented *EHS Shield*), and the first rule always lets the box in. It drops known attackers before
connection tracking, closes the router's own services to the internet, limits SYN and ping floods, drops invalid
packets, catches port scans and password guessing, caps connections per customer device, stops worms leaving, and can
load a list of known attacker networks (**Update attacker list**).

**One blocklist for all**: whatever the box blocks is sent to every protected router within seconds, and attackers a
router catches come back to the box — caught at one site, dropped at all. **Sync blocklist now** pushes it at once;
**Remove** takes away exactly these rules and nothing else.

## See the router's traffic {#mikrotik-traffic}
<!-- pages: /mikrotik/ · keys: traffic flow netflow ipfix top devices services internet use attacks -->

On the router's **Traffic** tab, **Turn on** makes it send Traffic Flow to the box (and remembers the old setting for
**Turn off**). Press Apply once. The box then shows internet use over time, the top devices (with their voucher or
member), top services and top internet addresses for 48 hours — and checks the same numbers every minute for scans,
password guessing, floods, amplification attacks and infected customers.

## The router's network, routes and tests {#mikrotik-network}
<!-- pages: /mikrotik/ · keys: network routes interfaces arp dhcp neighbours ping traceroute from router static route -->

The **Network & routes** tab shows the router's interfaces with live speeds, its routing table, devices on its LAN,
its neighbours and open connections, and runs **ping** and **traceroute from the router**. Static routes added here are
marked, and the box only ever removes routes it added.

## Check and fix the router's security from the box {#mikrotik-security}
<!-- pages: /mikrotik/ · keys: router security check audit hardening routeros version cve vulnerable telnet winbox ssh mac server socks proxy upnp snmp hacked compromised scheduler fix undo -->

The router's **Security check** tab reads the router and lists what an attacker would find, with a score from A to F:

- **Signs of a break-in:** SOCKS or the web proxy switched on, scheduler entries or scripts that download and run code,
  DNS answers for popular sites (Facebook, Google, banks, mobile money) pointed elsewhere, traffic redirected to
  addresses on the internet, unknown full users.
- **The RouterOS version:** compared with the known security holes (the list ships with the box's updates). For each
  hole it says whether it is reachable from the internet, only from your LAN, or not at all because the service is off.
- **Users and passwords:** the user "admin", "admin" without a password, short passwords allowed.
- **Open to the internet:** no firewall in front of the router, an open DNS server.
- **Services and discovery:** Telnet, FTP, WebFig, API, Winbox or SSH reachable from the internet; MAC-Telnet,
  MAC-Winbox and neighbour discovery on every port; UPnP, SNMP "public", the bandwidth-test server, weak SSH crypto.

Each finding shows **what the box will do on the router**, as RouterOS terminal lines (you can also type them
yourself), and its **Fix** button. **Fix all safe ones** does every fix that can't lock anyone out: restrictions always
let this box and your LANs in. Fixes that could change how you work, such as disabling a script, ask first. Every
change is listed below with **Undo**, which puts the router back exactly as it was. The check also runs every night, and
its findings feed the [security advisor](help:advisor).

## Configure the router from the box {#mikrotik-configure}
<!-- pages: /mikrotik/ · keys: mikrotik configure port wan lan internet line second internet load balancing dhcp static pppoe bridge vlan dns port forward nat services winbox users wifi password speed limit queue reserve address conflict -->

The router's **Configure** tab shows its ports like the front of the router: orange = an internet line (WAN), green =
part of the LAN, blue = its own network, grey = off or unused; the light is on when a cable is in. Click a port and
choose what it is for:

- **Internet line (WAN)**: automatic (DHCP from the modem), a fixed address from the provider, or PPPoE with a user name
  and password. Tick *I will use it for load balancing* to share the traffic over the lines afterwards
  ([Load balancing](help:mikrotik-balance)).
- **Part of the LAN**: into a bridge with the other LAN ports.
- **Its own network**: an address of its own and a DHCP server, for a separate office, the cameras or the guests.
- **Switched off**.

Below are the everyday settings, each with lists to pick from: **Name & time**, **DNS**, **Hand out addresses** (DHCP),
**Open a port to a device** (port forward), **Router services** (WinBox, SSH, web… from anywhere, from the LANs only,
or off), **Users**, **Speed limit**, **Keep a device's address**, **Wi-Fi name & password** and **VLAN**.

As you fill in a form, the box reads the router and shows **what it will do**, in plain words and as the RouterOS
commands, with every clash worked out:

- *red*: it would break something and is not sent — a new address that overlaps another network, a gateway outside
  the address's network, a port forward on WinBox's own port or on a port already forwarded, switching off the API the
  box uses, changing the port the box reaches the router through;
- *amber*: taken care of — the port leaves its bridge first, its old address and DHCP go, the WAN and LAN lists and the
  NAT are added when they are missing, a second internet line gets its own route distance so the two don't fight; or
  worth knowing — the devices on that port lose their DHCP;
- *green*: already in place.

**Apply** records the router as it is (a [version](help:mikrotik-versions) you can put back), sends the commands with
the **5-minute safety switch**, and records the result. If a change cuts the box off, the router goes back by itself.

The change travels over the API, the way the box always talks to the router: it becomes a script on the router, which
the router's scheduler runs a second later on its own, so it finishes even if it cuts the connection. SSH is used to
read the configuration and for the terminal. The box's login needs the rights *read, write, api, test, ftp, reboot,
sensitive, ssh* (System › Users › Groups); if the router refuses, the job's log says which one is missing.

## The router's terminal {#mikrotik-terminal}
<!-- pages: /mikrotik/ · keys: mikrotik terminal winbox new terminal console ssh command line routeros commands safe mode script paste export -->

The **Terminal** tab is the router's own console, as in WinBox › New Terminal: Tab completes, **?** shows what can
follow, **F1** is help, the arrows go through the history, and the colours are RouterOS's. The box opens it over SSH
with its own login (switch on **IP › Services › ssh**).

- **Safe mode** (the button, or **Ctrl+X**): while it is on, the router undoes everything you change if the connection
  drops — try a firewall rule without fear of locking yourself out. The button lights while it is on.
- The chips on the left type common commands for you (interfaces, addresses, routes, leases, the live log, torch, ping…).
- **Paste a script** types a RouterOS script in, line by line.
- Terminals keep running while you browse other pages; come back and they are there. **+** opens another one.
- Everything you change is recorded as a version **under your name** when you leave (and by the version watch while you
  type). Only admins can open it.

From the box's terminal: `ehs mikrotik terminal Shop`.

## Versions of the router's configuration {#mikrotik-versions}
<!-- pages: /mikrotik/ · keys: mikrotik config configuration versions history backup export rsc git rollback restore undo push copy clone replace router winbox changed who diff compare download known good -->

The router's **Versions** tab keeps every version of its configuration on the box's own git service (one repository
per router, named `mikrotik-<name>`). Nothing to set up: the box logs in over SSH (switch on **IP › Services › ssh** on
the router) and a new version is recorded

- **right after the box changes the router**: a security fix, load balancing, connecting it, with who asked for it;
- **when someone changes it elsewhere** (WinBox, the web page, another admin, a script): the box reads the router's own
  change history every two minutes, and its entries (*"filter rule added — admin"*) become the version's description.
  You also get an alert;
- **when RouterOS is updated** (the version is tagged `routeros-7.17`), and at least once a day.

Each version holds the whole configuration (`export.rsc`, and one file per menu under `sections/`) and, when *keep the
router's backup* is on, the router's own `.backup` of that moment. Voucher copies and the shared blocklist are left
out: the box keeps those itself.

Click a version to see what changed, menu by menu (*firewall rules +2 −1, DNS +1 −1*), against the one before or
against the router **now** (to spot a change nobody recorded). Then:

- **Download** its `.rsc`, the `.backup`, or all its files (`.zip`). **all** gives the whole history as one file:
  `git clone shop.bundle` opens it anywhere.
- **Put this version back**, in one of three ways. The router's present configuration is recorded first, so a rollback
  can be undone like anything else.
  - *Change only what differs* (no restart): only the menus that differ are rewritten. Before, the router saves a
    backup and arms a **5-minute safety switch**; once the box can still reach the router it switches it off. If the
    change cuts the router off, the router puts the old configuration back by itself.
  - *Put it back exactly* (restarts): loads the router's own `.backup` of that version — everything, even user
    passwords and certificates. Only on the same router.
  - *Reset and load* (restarts): the router is wiped and loads the export. The box's own login and the API and SSH
    services are put back in, and **admin** gets the box's password.
- **Push to other MikroTiks**: tick the routers and the menus. What routers usually share (firewall, NAT, queues,
  hotspot profiles, DNS, RADIUS, scheduler…) is ticked for you; what makes a router itself (its name, Ethernet ports,
  certificates) never goes. When this version names a port the other router lacks (*ether1*), choose which of its ports
  to use instead. *Everything — a clone* resets the other router and loads the whole configuration: the way to replace
  a dead router with a new one.
- **Mark as known good**: a tag you can find again before trying something risky.

**Show what will be sent** lists the RouterOS lines first. The repository is an ordinary one: open it in
[[Code & pipelines › Repositories]] to browse, or mirror it off the box. Passwords are in it, so only admins see it.

In the terminal: `ehs mikrotik versions`, `ehs mikrotik versions Shop`, `ehs mikrotik snapshot Shop`,
`ehs mikrotik diff Shop` (the router now against its latest version), `ehs mikrotik rollback Shop 3f2a91c0`, and
`ehs mikrotik push Shop 3f2a91c0 Branch --sections "/ip firewall filter,/ip firewall nat"`.

## Load balancing over several internet lines {#mikrotik-balance}
<!-- pages: /mikrotik/ · keys: load balancing pcc failover backup line ecmp two isp multi wan dual wan internet lines weight mikrotik route recursive -->

On the router's **Load balancing** tab the box finds the router's internet lines (DHCP, PPPoE or static) and sets them
up in three steps:

1. **How to use the lines:**
   - **Share across the lines (PCC):** each customer connection goes out one line; weights decide the shares, for
     example 2:1. A line that dies hands its share to the others.
   - **Backup line only:** everything uses the first line, and the next one only when it is down. Drag the lines to set
     the order.
   - **Equal routes:** the router spreads connections evenly by itself.
2. **The lines:** pick two or more lines. Check each line's gateway and the public address to **watch** it by. The
   router pings that address *through* the line, so a dead ISP is noticed, not only a pulled cable.
3. **What goes on the router:** **Show the plan** lists every RouterOS line first.

**Turn on load balancing** tests the internet, puts the plan on (everything commented *EHS Balance*, RouterOS 6 or 7),
then tests each line. If the router lost the internet, the box **takes it all off again by itself**. The DHCP/PPPoE
default routes stay in place behind the new ones, as a last resort.

While it is on, the tab shows each line live: up or down, speed now, share of the traffic. **Test** takes one line out
for a few seconds to prove the others carry the internet. If the ISP gives a DHCP line a new gateway, the box updates
its routes by itself within five minutes. **Turn off** removes exactly what the box added and puts the DHCP/PPPoE routes
back as they were.

**TapTap sees these lines.** When most of the box's customers come through this router, TapTap shows the router's
lines on the box's internet pages, not the box's own uplink
([details](help:taptap-upstream)). The **TapTap sees these lines** card on this tab counts the customers on each line.

## A code won't log in on the MikroTik {#mikrotik-doctor}
<!-- pages: /mikrotik/ /mikrotik/log/ · keys: why cant code log in doctor test this code radius not working refused mikrotik login fails invalid username or password taptap code capital small letters -->

On the router's **Vouchers** tab press **Test this code** (*Why can't a code log in?*) and type the code — a code
made on the box, on TapTap or on the router itself. The box follows it from its own decision (a dry run — nothing
starts) to the router: a copy or a router user with the same name, who made that user (TapTap, Mikhmon, the box,
someone in Winbox) and what it would answer (switched off, time or data used up, locked to one device), capitals
and small letters that differ, the RADIUS counters, the hotspot profiles, the login page, the router's log and what
the box heard. Each problem comes with its fix as a button.

**“invalid username or password”** is the router's own answer: it found its own user with that name and never asked
the box (the box's refusals say why, e.g. *This code is already in use on 1 device*). TapTap keeps its codes on
the router with the code as the password. EasyHotSpot's login page sends a code with itself as the password and,
when the router refuses it this way, tries once more without — so codes from the box, TapTap and Mikhmon all log in.
Routers still showing the older page are sent the new one by themselves; Router Doctor fixes the others.

Codes are not case-sensitive on the box. On the router they are: a TapTap code with small letters must be typed as
it is written. While such codes are in use, the login page stops telling phones' keyboards to type capitals.

Refused logins are kept for a week, so the box still has the customer's tries when the shop asks the next day.

From the terminal, watch logins arrive while you try a code:

```
ehs update radius 60
```

(or console menu **18 › 7**). Nothing arriving means the router never asked the box.

## A member can't log in on the MikroTik {#mikrotik-members}
<!-- pages: /mikrotik/ /hotspot/members/ · keys: member cannot login member not connecting login page comes back twin standby copy njatteh taptap member ip binding bypassed bring in members -->

Type the member's username in **Test this code**. The box shows the member and their time, then lists every other
copy of that name:

- a code on the box with the member's name;
- the router copy's password, if it differs from the box's;
- whether the member was brought in from the router;
- the member's devices that have an IP binding.

The box keeps members right by itself:

- **The member wins.** When a name belongs to a member, the login is the member's. A code of the same name that is
  only a copy of the member is put away, and the member is logged in. This includes TapTap's standby copies
  (*TapTap member njatteh (twin)*), which are switched off while the box answers. A code that is really a member
  becomes the member.
- **Members and IP bindings come in.** Every ten minutes the box reads the router's members and IP bindings:
  - Members it lacks are brought in, with their password, plan and time. **Bring in** does the same, and takes
    members as members, never as codes.
  - Each binding becomes a record under **Hotspot › IP bindings**, named from its comment and tied to the member
    it names.

  The router page shows what the last look found.
- **Two passwords for a day.** When the router's copy of a member has another password than the box's, either
  password lets the member in for a day.
- **TapTap decides.** In each of these cases, and whenever the box refuses a member, TapTap is asked at the next
  check-in. It sends the member's password, plan, time and whether the member is switched on, and its answer
  replaces both passwords.

## A login with several devices gets in on one only {#mikrotik-devices}
<!-- pages: /mikrotik/ /hotspot/members/ · keys: several devices only one device second phone laptop windows refused no more sessions are allowed for user shared users port limit default profile radius member family -->

When the box answers a login for the router (RADIUS), it also tells the router how many devices that login may use:
the plan's number of devices (*Port-Limit*). The router then lets in as many devices as the plan allows. The box
still counts them itself and refuses the one too many.

Before, the box did not say. A MikroTik then uses its **default** user profile for every login the box answers.
That profile allows one device (*shared-users=1*), so a member or code made for several devices got in on one
device only. The second phone or laptop was refused with "no more sessions are allowed for user", or the login page
just came back.

You can see it on the router: a session marked **R** (RADIUS) shows the default profile's keep-alive (for example
*keepalive-timeout=1h*) instead of the plan's. [[MikroTik controller › RADIUS log]] now shows the devices each
login was given, for example *bfoon1: no time limit, 15 devices*.

A computer that sends from two addresses (a fixed address left over from another network, or a virtual machine on
the same network card) counts as two devices on the router. Set its network card to get its address automatically.

## Everyone is refused: "failed to add queue: already have such name" {#mikrotik-stuck-queues}
<!-- pages: /mikrotik/ /mikrotik/radius/ · keys: failed to add queue already have such name internal error login failed stuck speed queue dynamic queue reboot restart everyone refused keeper storm -->

When a customer logs in, the router makes a hidden speed queue named after the login (for example
`<hotspot-AHH6M>`) and removes it when the session ends. RouterOS sometimes leaves it there. Every later login
of that name then fails on the router with "internal error: login failed: failed to add queue: already have such
name", even though the box said yes. Such a queue can't be removed by hand; a restart of the router clears it.

On TapTap K (23 Dec 2026) this took nearly the whole hotspot down: 9 customers online, 82 speed queues, 176 devices
waiting. The RADIUS log showed the same customers let in again every 15 seconds (the session keeper retrying).

What the box does now:

- **It notices.** After the box lets a login in, the router reports the session's start within seconds. If the
  same device asks again without a start in between, the router did not open it. The box then reads the router's
  queues once: a speed queue whose address has no session is a stuck one.
- **It gets the customer on anyway.** Such a login is let in **without a speed limit**, so the router has no queue
  to add and the login works. Time and devices stay as the plan says. The RADIUS log says so on that line: *no
  speed limit — the router did not start its last session*.
- **It says what clears it.** **Router Doctor** shows how many customers are affected and offers the fix: restart
  the router at a quiet hour (`/system reboot`). Customers come back by themselves within a few seconds after the
  restart.

To check by hand on the router: `/log print where message~"failed to add queue"`. Also compare
`/queue simple print count-only where dynamic` with `/ip hotspot active print count-only`: far more queues than
sessions means stuck queues.

## "Checked by: router" on a router that asks the box {#mikrotik-checked-by-router}
<!-- pages: /mikrotik/ · keys: checked by router this box radius local user copy twin standby taptap k switched off copies on failover session not counted -->

The **On the router now** table says who let each customer in: **this box** (the router asked the box over RADIUS)
or **router** (the router found the code in its own users and let it in by itself).

A MikroTik that stands by for the box (TapTap K in TapTap's router twins, or a router with the box's backup copies)
keeps the box's codes as **switched-off copies**. While the box answers, every login goes to the box. The copies go
on for a minute or two when the box seems to be gone, and off again when it answers. A phone that logs in during
those minutes gets a session the router made itself. Switching a user off doesn't end its session, so the phone
stays on it for hours, with no speed or device check from the box.

The box now fixes this by itself. Every minute it looks for sessions the router let in on a copy that is switched
off again. It ends them and logs the phone straight back in, the same way the session keeper does. Its copy is off,
so this time the router asks the box, and the line turns into **this box**. The phone is off for a second or two.
The RADIUS log shows one line per phone: *moved to the box: the router had let it in on its switched-off copy*.

It only does this for codes the box knows and would let in, on routers that ask the box (RADIUS) with the session
keeper on, and at most once in 10 minutes per phone. Users made on the router itself (Mikhmon, WinBox) are left
alone. They are always **router**.

To see when the copies went on, look in the router's log: `/log print where message~"TapTap"`.

## Router Doctor: no login page, no internet, disconnects {#router-doctor}
<!-- pages: /mikrotik/doctor/ · keys: router doctor captive page not showing login page flashes disappears no internet slow line down starlink disconnecting wrong address 192.168 dhcp relay radius down lifeboat wifi not on hotspot check-gateway nat fasttrack troubleshoot blocked customers taptap unreachable port scan -->

[[MikroTik routers › Router Doctor|/mikrotik/doctor/]]: tick what customers see, press **Test and fix**. The box
tests the router (and asks the router to test itself: ping, name lookup, each internet line on its own) and puts right
what it safely can:

- **Login page**: the web service that serves it, line-sharing rules that catch customers before they log in (a
  *shield* rule keeps them with the hotspot), a login name pointing away from the router, DNS for customers, phones'
  "is there internet?" tests.
- **Addresses**: no DHCP, another DHCP server on the customers' side, addresses relayed to a box whose DHCP is down
  (**DHCP lifeboat**: the router hands them out again).
- **Internet**: the router offline, names not resolving, a line whose router is off, a line that answers but has no
  internet behind it, lines used without a gateway check, missing NAT, PPPoE without MSS clamp, fasttrack with the
  hotspot, a full connection table, a port at 100 Mbps.
- **Vouchers**: the box's RADIUS not answering for 8 minutes: the **RADIUS lifeboat** lets the router check its own
  vouchers, and goes back to the box by itself when RADIUS answers again.
- **Wi-Fi**: radios not on the hotspot.
- **Blocked**: the router's own customers on the Shield's lists (unblocked), many internet addresses blocked as
  "port scanners" (usually Google, Apple or DNS servers answering phones), TapTap's server blocked on the box, the box
  unable to reach TapTap or its Link token refused, and devices DHCP watch heard but did not block
  ([details](help:mikrotik-unblock)).

**Only test** changes nothing; **Test and fix everything** also makes the fixes that change how the router works
(switching the hotspot server on, fasttrack off). A router in *watch only* mode is tested, never changed.

The page opens with the router's vital signs: healthy, things to look at, or problems that stop customers. Below
them is one tile per place (login page, addresses, internet, vouchers, Wi-Fi, blocking, staying on) in its colour.
**What needs you** comes first. Each finding the doctor can put right has a **Fix it** button; a fix that changes how
the router works asks first. The fixes it made are listed under **Put right**, and the checks that passed fold away
under **What works**. The ↻ on a tile tests only that place, and the other places keep their last results. The
guide's router commands have a **Copy** button.

Every 10 minutes the box does this by itself on every router. Where the router's self-healing may act on its own,
the safe fixes are made; otherwise it only tells you. What it found and fixed is on
[[System › Self-healing|/system/healing/]]. In the terminal: `sudo ehs router-doctor "ROUTER"` (`--look`, `--all`,
`--symptom captive`, `--symptom blocked`), and `ehs router-doctor --guide` for the guide with the router commands.

## DHCP watch: another DHCP server on the customers' network {#mikrotik-dhcp-watch}
<!-- pages: /mikrotik/dhcp-watch/ · keys: dhcp watch rogue dhcp server another router home router plugged in wrong address 192.168 block automatically devices leases where address came from -->

Phones that get an address from another router (a home or internet router plugged into a hotspot port, an extra
access point in router mode) can't reach the login page or the internet. [[DHCP watch|/mikrotik/dhcp-watch/]]
checks every hotspot router: the router's own DHCP alert listens on the hotspot interface (it only listens), and
phones holding addresses from none of the router's networks point at another server too.

- **Each other server** is named — MAC, maker, port and address — with **the devices it gave addresses to** (their
  address, MAC and name). Admins are told once per new server.
- **Where every device got its address**: this MikroTik's DHCP, the box (its relay or its own DHCP), another router of
  the box, another server, or none (169.254: nobody answered).
- **Ours are never strangers**: the box itself, the box's other MikroTiks and your team's boxes are recognised. When
  one of them hands out addresses on a hotspot, it is listed under *Ours, also answering DHCP here* — never blocked.
- **Tell only, or block.** By default the watch only tells you. Press **Block automatically** on a router (or **on
  every router** at the top) and another server that router's DHCP alert hears has its DHCP answers dropped at once on
  the hotspot bridge — you are told it was blocked. **Only tell me** goes back. A block is lifted with **Unblock
  DHCP replies**; the watch never changes bridge snooping or trusted ports.

A computer that answered DHCP once (a Windows mobile hotspot, a virtual machine): press **Not a DHCP server — mute**
and it is never reported or blocked; **Watch again** undoes that.

In the terminal: `sudo ehs dhcp-watch` (all routers), `sudo ehs dhcp-watch "ROUTER" --devices`,
`sudo ehs dhcp-watch "ROUTER" --auto on` (or `off`), `--trust MAC` / `--untrust MAC`.

## Addresses blocked on a router — see and unblock them {#mikrotik-unblock}
<!-- keys: unblock blocked ip address list ehs-blocked scanners watch only customers 172.16 dhcp watch -->

The router's **Protection** tab has a list **Blocked on ROUTER now**: every address the box's protections keep
blocked on that router — the box's shared blocklist, the port scanners and password guessers the router caught
itself, and the devices DHCP watch stopped from answering DHCP. Each row has **Unblock**; **Unblock all** clears
the list, and **Unblock the router's customers** clears only the addresses the router's own DHCP gave out (marked
*customer*). Unblocking also takes the address off the box's own blocklist, so it is not pushed back.

This works on a router set to **Watch only** too: the box adds nothing new to such a router, but what it put there
earlier can always be taken away.

The box never blocks a router's own customers by itself any more. It learns their networks from the router (its
DHCP servers and every address on the hotspot), and an automatic block (IDS, Traffic Flow, the AI) on one of them is
refused and lifted. You can still block one by hand. DHCP watch counts every network the router serves as its own,
so phones with the router's own addresses (for example 172.16.x.x next to a 10.x hotspot address) are no longer
taken for another DHCP server.

DHCP watch only tells you about another DHCP server unless you chose automatic blocking for that router
([DHCP watch](help:mikrotik-dhcp-watch)).

In the terminal: `sudo ehs router-unblock "ROUTER" --list`, `sudo ehs router-unblock "ROUTER" 172.16.2.29`,
`… customers` or `… all`.

## Customers kicked, and back only after opening the login page: the session keeper {#mikrotik-keeper}
<!-- pages: /mikrotik/ · keys: session keeper kicked disconnected thrown off reconnect automatic mac cookie login page connected no internet sleep radius dropped -->

When a session drops — a phone slept past the timeout, the hotspot restarted, RADIUS was touched, a line flapped — the
router still remembers the device (a **MAC cookie**). But it only uses that when the phone opens a web page, and phones
don't: they sit on *connected, no internet* until someone opens the login page, which logs them straight back in.

The **Session keeper** (button at the top of every router's page) puts three things on the router:

1. **Every device remembered 3 days** — the user profiles hand out MAC cookies, the hotspot profiles accept them.
2. **Back the moment they appear** — on routers that ask the box (RADIUS), the router asks by the device's MAC and the
   box lets it in if its voucher still has time or data (Hotspot settings › *Auto-login returning devices*).
3. **A check every 15 seconds** — a script logs in devices that are on the Wi-Fi, not logged in, with a login the router
   remembers. If the box's RADIUS is away, it keeps trying (3 times, then every 2 minutes) until it answers.

An ended voucher is refused as always. The box switches the keeper on by itself on routers it manages and puts it back
if it is removed; **Switch off** puts every setting back and it stays off.

A **kick from the box** removes the device's cookies and keeps its automatic login away for 10 minutes (a typed code
still works). A kick made on the router itself doesn't: remove the cookie there too —
`/ip hotspot cookie remove [find mac-address=AA:BB:CC:DD:EE:FF]`. Router Doctor checks it under *Customers are thrown
off*; in the terminal: `sudo ehs router-keeper "TapTap K" [on|off]`.

## What the box put on a router {#mikrotik-footprint}
<!-- keys: what the box put here footprint firewall rules mangle raw address list walled garden radius scheduler remove disable try without terminal explain ehs shield ehs doctor ehs-lb -->

Each router has a tab **What the box put here**: every rule, list, entry and script that carries the box's mark
("EasyHotSpot …", "EHS …", "ehs-…"), grouped — logins (RADIUS), the login page, protection (Shield), block lists,
Router Doctor's fixes, DHCP watch, line sharing, Configure, Traffic Flow, voucher copies, safe changes — and, for
comparison, what TapTap put there. For each one:

- **What it does**, **why it's there**, **what it can break** (with what really happened on TapTap K), when to
  **look here** (no login page, disconnects, slow, blocked, vouchers, addresses, can't get in, TapTap), a **tip**,
  and whether the box **puts it back** by itself and how to stop that.
- The router's own counters: a drop rule that dropped packets since you last looked is shown in red at the top.
- **Pick what customers see** at the top: the likely causes light up, the busiest first.
- **Try without it** (5, 10, 30 or 60 minutes): it is switched off, and switched on again by itself — by a job on
  the router, and by the box as well. If the problem goes away while it's off, you've found the cause. **Put back
  now** ends the test early. A whole group can be tried without at once.
- **Switch off / on** and **Remove**, with the exact RouterOS command in the button's tooltip. Items marked *keep*
  are load-bearing (the box's access, the login page's rules) and ask twice.
- **Look / Switch off / Remove in the terminal** opens the router's [[terminal|/mikrotik/]] with that command ready
  in the script box; nothing runs until you press Run.

The emergency stop is the box's own login on the router (switched off, the box can change nothing there); the
gentle stop is **Watch only**. TapTap's items are listed but changed only from TapTap.

In the terminal: `sudo ehs router-footprint "ROUTER"` (`--brief`, `--symptom blocked`, `--try KEY --minutes 10`,
`--off KEY`, `--on KEY`, `--remove KEY`).
