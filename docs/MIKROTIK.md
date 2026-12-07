# MikroTik controller

Put the EasyHotSpot box on the same LAN as one or more MikroTik routers. The routers keep doing what they
are good at — Wi-Fi, switching, the hotspot itself — and the box becomes their brain:

```
Customers ──► MikroTik ──RADIUS: logins, usage──► EasyHotSpot box ══ one link ══► TapTap
                       ◄──API: health · log out, speed──
```

* **Logins** — the MikroTik asks the box (RADIUS) for every login. The box checks the code exactly like
  its own hotspot does (disabled, locked to a device, plan schedule, time or data left, devices per code)
  and answers with the time left (Session-Timeout) and the speed (Mikrotik-Rate-Limit). A refusal carries
  the reason, which the MikroTik login page shows.
* **Recording** — the router reports usage every minute (accounting). Each customer is an ordinary box
  session, so time and data are charged, sales and reports count them, the phone app shows them under
  Clients, and fair-use slow-downs apply.
* **Control** — log out, add time or change speed from the box, the phone app or TapTap: the box tells the
  router (RADIUS Disconnect / CoA on port 3799, or the API as a fallback).
* **Light on the router** — it only sends small UDP reports it was going to make anyway. The box reads its
  health with one short API login a minute. No scripts, no schedulers, no syncing on the MikroTik.
* **One link to TapTap** — TapTap already manages the box like a router. MikroTik customers are box
  sessions, so TapTap sees them and its commands (vouchers, kicks) flow box → router. The MikroTik needs no
  TapTap script and no port of its own.

## Set up (5 minutes)

1. **System → Modules → MikroTik controller → On.**
2. **MikroTik routers → Add a MikroTik.** The page shows three lines to paste in the MikroTik terminal
   (Winbox → New Terminal): a user that can be used only from the box's address and only over the API.
3. **Add and test** — the box reads the router's identity, model, RouterOS version and load.
4. **Connect** (hotspot mode) — the box adds itself as the hotspot's RADIUS server with a random secret,
   turns on incoming Disconnect/CoA (3799), sets the hotspot profiles to use RADIUS with 1-minute usage
   reports and CHAP + PAP logins, and lets customers reach the box before login. Everything it changes is
   remembered; **Undo all changes** puts the router back exactly.
5. **Apply** once — the box firewall then accepts RADIUS (UDP 1812/1813) from that router only.
6. Optional: **Install your login page** — the router copies a page from the box with your business name,
   prices and a big code box (it works with MikroTik's CHAP login).
7. Join the MikroTik Wi-Fi and log in with a voucher from the box. The **RADIUS log** shows every check.

**Watch only** mode reads health and online users and changes nothing on the router.

## Notes

* RouterOS 6.43+ and 7.x. RouterOS 7.15+ may require Message-Authenticator — every reply from the box
  carries one.
* Customers logged in with users that live on the router itself still work; the box shows them as
  "router" users on the router page.
* Members (username + password accounts) need PAP — their passwords are stored hashed on the box, so CHAP
  can't check them. The hotspot profiles get `http-pap` added when you connect.
* The RADIUS service is `ehs-radius` (UDP 1812/1813). It starts at Apply when the module is on.

## Protection (firewall, DDoS, IDS/IPS) — the router's Protection tab

**Turn protection on** and the box writes a rule pack at the **top** of the router's firewall, every rule
commented `EHS Shield: …`. The first rule always lets the box itself in, so the pack can never lock the box
out. **Remove** takes away exactly these rules and lists; your own rules are never touched.

| Protection | What it does on the router |
|---|---|
| Drop attackers early | `/ip firewall raw` drops the shared blocklist before connection tracking — the cheapest drop a MikroTik has |
| Close the router to the internet | Winbox, SSH, Telnet, FTP, API, web, DNS, NTP, SNMP, MNDP from the internet side dropped (also stops DNS amplification) |
| SYN-flood limit | new TCP connections to the router above the limit (default 400/s) dropped |
| Ping-flood limit | 50 pings/s |
| Invalid packets | dropped (input and forward) |
| Port-scan detection (IDS) | `psd` puts scanners in `ehs-scanners` for a day |
| Password guessing (IPS) | 4 quick tries on SSH/Winbox/Telnet/FTP → `ehs-bruteforce` for a day |
| Connections per device | default 300 per customer device — one infected phone can't fill the router |
| Stop worms leaving | Windows file sharing / NetBIOS from customers to the internet dropped |
| Known attacker networks | Spamhaus DROP list as `ehs-threats`, refreshed daily (optional) |

**One blocklist for all.** Whatever the box blocks — its own IDS, the traffic analysis below, or any router's
own detectors — is pushed to every protected router (`ehs-blocked`) within seconds. Attackers a router
catches by itself are read back every minute and become Shield events, so they count towards blocks at
every site and at the box. Only differences travel; the box and the router are never put on the list.

## Traffic (Traffic Flow / IPFIX) — the Traffic tab

**Turn on** sets the router's Traffic Flow to send to the box (UDP 2055, IPFIX on RouterOS 7, NetFlow v9 on
6) and remembers the old setting for **Turn off**. Press **Apply** once so the box firewall accepts it from
that router only. The box shows internet use over time, top devices (with their voucher or member), top
services and top internet addresses, kept 48 hours.

The same numbers are checked every minute for attacks: port scans, password guessing, SYN floods (and
distributed ones), DNS/NTP/SSDP amplification DDoS, and customers' devices acting infected (spam bots, worm
scanning). Each becomes a Shield event and counts towards an automatic block on every router.

## Network & routes — the Network tab

Interfaces with live speeds (every 3 s), totals, drops and errors; the routing table; devices on the LAN
(ARP joined with DHCP leases and host names); MikroTik/CDP neighbours; open connections; ping and
traceroute run **from the router**. Static routes can be added from the box (comment `EasyHotSpot: route`);
the box only removes routes it added.

The phone app's MikroTik screen shows the Shield state, attacks in 24 h and internet use, with a switch to
turn protection on or off and a button to sync the blocklist.
