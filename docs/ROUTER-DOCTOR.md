# Router Doctor

The box's engine that tests a MikroTik for what stops customers and fixes what it safely can.

It was written from a real day of troubleshooting: TapTap K, a hAP ax³ with two Starlinks, on 18 December 2026.
Every check is a fault that happened that day, with the test that finds it and the fix that cured it.

* **Page:** MikroTik routers › **Router Doctor** (`/mikrotik/doctor/`, or `/mikrotik/<router>/doctor/`)
* **Terminal:** `sudo ehs router-doctor ["ROUTER"] [--symptom captive|address|internet|login|wifi] [--look|--all]`
* **The guide in the terminal:** `ehs router-doctor --guide`
* **By itself:** every 10 minutes, on every router (System › Self-healing shows what it found and fixed)
* **Code:** `apps/mikrotik/services/router_doctor.py`, tests in `tests/test_router_doctor.py`

## How it thinks

1. **Start from what people say.** Each symptom chooses its checks:

   | Symptom | What customers say |
   |---|---|
   | `captive` | no login page, it flashes and goes, "connected, no internet" |
   | `address` | no address, or a 192.168.x.x address on the hotspot |
   | `internet` | no internet, slow sometimes, one line down |
   | `login` | vouchers refused |
   | `wifi` | the router's Wi-Fi isn't on the hotspot |

2. **Read the router once, test it live.** One login reads every menu it needs. Then the router itself is asked:
   ping 1.1.1.1, resolve a name, ping each line's gateway, ping 1.1.1.1 *through* each line's own routing table, and
   check each line's port speed.
3. **Know the box too.** Is the box's DHCP/DNS (dnsmasq) running? Does its RADIUS answer? A router that depends on a
   box that is down is a problem the router can't see.
4. **Fix by policy:**

   | Policy | When | What it changes |
   |---|---|---|
   | `none` | "Only test", `--look`; self-healing set to ask or watch | nothing |
   | `safe` | "Test and fix", the default; the 10-minute sweep when the router's self-healing may act | fixes that can't hurt |
   | `all` | "Test and fix everything", `--all` | also the fixes that change how the router works |

   A router in **watch only** mode is tested and never changed.
5. **Remember and tell.** Every change goes to the router's record (shown on the page) and to the self-healing
   timeline. Each problem is announced at most once every 6 hours.

## The checks

### Captive page

| Check | Found when | Fix | Safe |
|---|---|---|---|
| Hotspot server | none, or switched off | switch it on | no |
| Web service | `www` off, or `available-from` leaves out the customers' network (ERR_CONNECTION_ABORTED) | add the hotspot network to `available-from` | yes |
| Line sharing before login | a prerouting rule marks routes or connections (PCC) for the hotspot's customers without `hotspot=auth` | **shield**: one rule at the top of mangle, `in-interface=<hotspot> hotspot=!auth action=accept`. Customers who haven't logged in are left to the hotspot; nothing of the owner's is edited | yes |
| Login name | a static DNS entry sends the hotspot's own `dns-name` (login.wifi) elsewhere | remove that entry | yes |
| DNS for customers | `allow-remote-requests=no`; no DNS server at all | switch it on; 1.1.1.1, 8.8.8.8, 9.9.9.9 | yes |
| Phones' connectivity tests | free websites let a phone's "is there internet?" test through before login; private DNS | walled-garden deny rules at the top; port 853 refused before login (`portal_doctor.popup`) | yes |

### Addresses

| Check | Found when | Fix | Safe |
|---|---|---|---|
| **DHCP lifeboat** | the router relays DHCP to the box and the box's dnsmasq is down | the router hands out the addresses itself again (`box_dhcp.disable`). Switching back stays the owner's choice | yes |
| No DHCP at all | no server on and no relay | switch the router's own server on | yes |
| Another DHCP server | DHCP watch saw one (an ISP cable in a hotspot port) | its answers blocked (DHCP watch); the person moves the cable | yes |

### Internet

| Check | Found when | Fix | Safe |
|---|---|---|---|
| Router online | no reply from 1.1.1.1 | (says which line) | — |
| Names | the internet answers but names don't resolve | 1.1.1.1, 8.8.8.8, 9.9.9.9 and a cache flush | yes |
| A line's gateway | doesn't answer a ping | (cable, power) | — |
| A line's internet | the gateway answers, but 1.1.1.1 doesn't answer *through that line's table* (Starlink dish offline) | (unplug or switch that line off; the doctor says it) | — |
| Gateway check | several lines and a static default route without `check-gateway` | `check-gateway=ping` | yes |
| Blind sharing | two lines at the same distance and no per-customer sharing | (share per customer, or make one a backup) | — |
| NAT | a line with no masquerade out of it | masquerade out of that port | yes |
| MSS | a PPPoE line without MSS clamp (pages hang half-loaded) | `change-mss clamp-to-pmtu` | yes |
| Fasttrack | fasttrack on with the hotspot (plan speeds and line sharing skipped) | switch fasttrack off | no |
| Connection table | more than 90 % full | (a device opening thousands of connections) | — |
| Port speed | a line linked at 10 or 100 Mbps | (change the cable) | — |

### Vouchers

**RADIUS lifeboat.** If the box's RADIUS doesn't answer at one sweep and still doesn't answer at the next (8 minutes
or more), every login on the router would be refused. So the router checks its own vouchers instead:
`use-radius=no` on the profiles that asked the box. When RADIUS answers again, those same profiles go back to
`use-radius=yes` by themselves. Meanwhile codes made on the box don't work on that router, but TapTap's and the
router's own do. The page shows a banner while the lifeboat is out.

**Two managers.** On a router where TapTap Link keeps the hotspot users (its `taptap-link` scheduler), the box
leaves TapTap's users alone and looks after only its own marked copies (`EHS:` comment). Before this, a member the
box had once taken over was matched by name, judged ended and taken off every 5 minutes as TapTap put it back:
everyone was logged out, and the router's log said `admin reset` (TapTap K, 18 Dec 2026). The doctor reports a box
still doing that as **TapTap and the box both manage this router's users**.

### Wi-Fi

The router's radios that are on but not in the hotspot bridge (not directly, not through a datapath) are listed. The
doctor doesn't move them by itself (a radio may be the owner's office Wi-Fi). The guide has the script.

### Blocked customers, blocked websites, TapTap unreachable

The box's own protections can turn on its customers. The doctor looks for each way that happened on TapTap K:

| Check | What it means | Fix |
|---|---|---|
| **The router's own customers are blocked by the Shield** | addresses its DHCP gave are on `ehs-blocked` / `ehs-scanners` / `ehs-bruteforce`; the router drops all their traffic | unblocks them (safe) |
| **The Shield blocks N internet addresses as port scanners** | five or more automatic "Port scan" blocks: usually Google, Apple, Quad9 answering many phones, not attackers | releases them (with *Test and fix everything*, or `sudo ehs security unblock scans`) |
| **The box blocks TapTap's own server** | TapTap's address on the box's block set: Link, platform check-in and updates time out while Google works | unblocks it (safe) |
| **The box can't reach TapTap** | the Link's last error is a timeout | the order to look in: a block on the box, a block on the router, then the router's line sharing |
| **TapTap refuses the box's Link token** | the same TapTap router is also linked by the MikroTik's own TapTap script | keep one: turn the box's Link off, or reconnect it under another name |
| **DHCP watch heard a device answer DHCP, not blocked** | an ordinary computer (a Windows hotspot answered once) | press *Not a DHCP server* on DHCP watch |

The box itself no longer makes these blocks: a router's customers are never blocked automatically, servers' replies
are not counted as port scans, TapTap's server can't be blocked, and DHCP watch blocks only on proof (phones got its
addresses, or it sits outside the router's networks).

Every block the box keeps on a router is listed on the router's **Protection** tab, **Blocked on ROUTER now**, with
Unblock, Unblock all and Unblock the router's customers. That works on a watch-only router too: the box adds nothing
new to it, but what it put there before can always be taken away. In the terminal:
`sudo ehs router-unblock "ROUTER" --list | IP | customers | all`.

## On the page

1. Pick the router (one button per router).
2. Tick what customers see (nothing ticked: everything is tested).
3. **Test and fix**, **Only test**, or **Test and fix everything**.

The report lists each check: ✔ fine, ✨ fixed (with what was done), ⚠ to look at, ✘ stops customers, and, where a fix
is ready, which button makes it. Below it: what the doctor changed on this router lately, and the troubleshooting
guide, with the RouterOS commands for a person standing at the router.

## In the terminal

```
sudo ehs router-doctor                          # every router, safe fixes
sudo ehs router-doctor "TapTap K" --look        # only test
sudo ehs router-doctor "TapTap K" --symptom captive --symptom internet
sudo ehs router-doctor "TapTap K" --symptom blocked   # customers / websites / TapTap blocked
sudo ehs router-unblock "TapTap K" --list       # what the box blocks there; then IP | customers | all
sudo ehs security unblock scans                 # the box's automatic port-scan blocks
sudo ehs dhcp-watch "TapTap K" --trust MAC      # an ordinary device, not a DHCP server
sudo ehs router-doctor "TapTap K" --all         # every fix
ehs router-doctor --guide                       # the guide with router commands
```

## With self-healing

System › Self-healing › Routers already restarts a router that needs it (memory, a hung API, RADIUS silent). Router
Doctor is the other half: **configuration and connectivity**, which a restart doesn't fix. The router's self-healing
mode decides what the 10-minute sweep may do:

| Router self-healing | Router Doctor's sweep |
|---|---|
| Restart it by itself | tests and makes the safe fixes |
| Ask me / Watch it only | tests and tells |
| Router mode *watch only* | tests and tells |

Timeline entries: **Router Doctor: …** (a problem, red) and **Router Doctor fixed: …** (green).

## What it will not do

* Change a router in watch-only mode. (Taking away the blocks the box put there earlier is the one thing allowed,
  and only when you press Unblock.)
* Remove anything of the owner's. The only removal is a static DNS entry that sends the hotspot's own login name
  away from the router. Everything else is a rule added, an option switched on, or a value set.
* Switch a line off by itself. Taking a line away is the owner's call; the doctor says which and why.
* Move Wi-Fi radios into the hotspot.
* Switch DHCP back to the box after the DHCP lifeboat: `sudo ehs hotspot-dhcp box "ROUTER" …` when the box is
  well again.

## The day it comes from

| # | What happened on TapTap K | Doctor check now |
|---|---|---|
| 1 | login.wifi not found | Login name, DNS for customers |
| 5 | ERR_CONNECTION_ABORTED on the login page | Web service |
| 7 | a phone got 192.168.0.134 | Another DHCP server |
| 9 | the box's dnsmasq down; addresses relayed to it | DHCP lifeboat |
| 9 | the box's RADIUS unreliable during its repair | RADIUS lifeboat |
| 10 | slow sometimes: equal routes, ISP DNS | Gateway check, blind sharing, names |
| 12 | Wi-Fi not on the hotspot | Wi-Fi |
| 13 | the login page flashed and phones disconnected | Line sharing before login (the shield) |
| 14 | customers on 172.16.x blocked while the router was on Watch only | Blocked customers; Protection › Blocked on ROUTER now |
| 15 | an Intel PC at 172.16.1.148 blocked as a DHCP server | DHCP watch blocks only on proof; Not a DHCP server |
| 16 | the box couldn't reach TapTap; Google, Apple, Quad9 and TapTap blocked as port scanners | TapTap blocked, port-scan blocks |
| 17 | TapTap refused the box's Link token | TapTap Link token |

The full account of that day: *TapTap K: troubleshooting and fixes* (PDF).
