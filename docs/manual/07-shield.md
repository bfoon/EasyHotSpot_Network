---
title: Shield — security
icon: bi-shield-shaded
summary: Intrusion detection and prevention, automatic blocks and quarantine, incidents, posture score and fixes.
pages: /security/
---

Shield watches the traffic and the logins, scores what it sees, and blocks attackers or quarantines infected
customers by itself — without ever blocking you.

## Your security at a glance {#shield-overview}
<!-- pages: /security/ · keys: security overview shield dashboard attacks threats today score -->

[[Shield › Security overview]] shows attacks in the last hours, the top attackers, what was blocked, infected devices,
the engine's state and your posture grade. Terminal: `ehs security status`.

## What Shield detects {#shield-detects}
<!-- keys: detection ids suricata emerging threats rogue dhcp botnet worm mining scan brute force dns tunnel arp spoofing voucher guessing -->

- The **Suricata engine** with the Emerging Threats rules, updated every night.
- EasyHotSpot's own detections: a rogue DHCP server on the hotspot, IoT botnet scanning, SMB worms, crypto-mining,
  port scans against the box, SSH brute force, DNS tunnelling, spam bots, web scanners, malware downloads, RDP/VNC
  scans and (if you want) BitTorrent.
- Beyond packets: SSH and web-admin logins, RouterOS-API logins, **voucher guessing** on the login page and **ARP
  spoofing / address theft** on the hotspot.

## IDS or IPS: watch or stop {#ids-ips}
<!-- pages: /security/ids/ · keys: ids ips engine suricata inline prevention detection policy monitor balanced strict update threat rules -->

In [[Shield › IDS / IPS engine]]:

- **IDS** watches a copy of the traffic and never slows it.
- **IPS** sits in the path and **drops** attacks. If the engine ever stops, traffic keeps flowing (fail-open).
- The **policy** — *monitor*, *balanced* or *strict* — decides which kinds of rules drop.
- **Update threat rules** fetches the newest rules now (it also happens every night).

Terminal: `ehs security ids`, `ehs security ips`, `ehs security ids off`.

## Automatic blocks and quarantine {#shield-auto}
<!-- pages: /security/settings/ · keys: automatic block threshold score points quarantine infected client response repeat offender -->

Every event scores points (critical 100, high 50, medium 15, low 3) over 10 minutes. At the threshold you set in
[[Shield › Shield settings]] the attacker is **blocked** for a while — repeat offenders twice as long. An infected
**customer device** is **quarantined** instead: logged off, told why on the login page, and kept out until the time is
up. Their voucher time is not used while they wait.

**Never blocked:** your management networks, gateways, internet gateways, DNS servers, the TapTap server, networks you
whitelist, and any admin who signed in during the last 24 hours — not by Shield, not by an admin, not by the AI.

## Block, release and see who is blocked {#shield-blocked}
<!-- pages: /security/blocked/ · keys: blocked quarantined release unblock block ip manual ban list -->

[[Shield › Blocked & quarantined]] lists every block and quarantine with why and until when. **Block** adds one by
hand (address, how long, reason); **Release** lets it go. Terminal: `ehs security blocked`, `ehs security block 1.2.3.4`,
`ehs security unblock 1.2.3.4`.

## Incidents {#incidents}
<!-- pages: /security/incidents/ · keys: incident attacker correlated notes false positive suppress status security team -->

[[Shield › Incidents]] groups an attacker's events from the last 6 hours into one incident with a score, a timeline and
a status. Add notes, block or release, or mark it a **false positive** — which suppresses that kind of alert for that
source in future. Incidents go to alert channels scoped to the *Security team* — see [Alerts](help:alerts).

## The security log {#security-log}
<!-- pages: /security/events/ · keys: security log events filter live csv export json suppress -->

[[Shield › Security log]] has every event: filter by severity, source or type, watch it live, open the full details,
export CSV, and block or suppress in one click. Terminal: `ehs security events`, `ehs security tail`.

## Posture score and one-click fixes {#posture}
<!-- pages: /security/posture/ · keys: posture score grade fix default password backups updates wan management accept risk check again -->

[[Shield › Posture & fixes]] grades the box from 0 to 100 (A to F) with about 20 checks — default password, engine off,
management open to the internet, risky port forwards, no backups, no security alert channel, automatic updates off,
wrong clock, a full disk, AI autonomy and more. Each finding has its **fix** button, or **Accept risk** if it is on
purpose. **Check again** re-runs the checks. Terminal: `ehs security posture`, `ehs security fix`.
