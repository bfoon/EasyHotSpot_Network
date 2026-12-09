---
title: Firewall
icon: bi-bricks
summary: Rules with schedules, ready-made rule packs, port forwards, address lists and the box's own protection.
pages: /firewall/
---

The firewall decides what may pass between the internet, the hotspot and your office. It is replaced in one piece at
each Apply — never half-applied — and every change waits for your confirmation, rolling back if you are cut off.

## Turn on the ready-made protections (rule packs) {#rule-packs}
<!-- pages: /firewall/packs/ · keys: rule packs recommended protection spoofing flood worms spam mining torrent vpn quic quiet hours -->

[[Firewall › Rule packs]] has 14 protections you switch on with one click: anti-spoofing, flood guard, protecting
the ISP's modem, SMB/Telnet worms, spam bots, mining pools, RDP scans, BitTorrent, DNS-over-TLS, QUIC, VPNs, guest
quiet hours and management from the LAN only. **Switch on recommended** turns on the 7 that suit almost every site.
Press **Save packs**, then Apply.

Pack rules are ordinary rules: you can still see and edit them under **All rules**.

## Write your own rule (for example: block social media in office hours) {#rules}
<!-- pages: /firewall/rules/ · keys: firewall rule block allow drop reject schedule time office hours port address list connection limit rate limit log -->

In [[Firewall › Firewall rules]] press **Add**:

- **from** and **to** — zones, addresses or an [address list](help:address-lists);
- **ports** and protocol;
- **action** — *Allow*, *Drop silently* or *Reject*;
- optional **schedule** — days (0 = Monday … 6 = Sunday, for example `0,1,2,3,4`) and a time window;
- optional **connection limit**, **rate limit** and **logging**.

Example: drop traffic from the hotspot to a list of social-media addresses on days `0,1,2,3,4`, 08:00–17:00.

## Open a port to a device inside (port forward) {#port-forwards}
<!-- pages: /firewall/forwards/ · keys: port forward nat dstnat camera server open port remote access -->

[[Firewall › Port forwards]]: choose the internet link, the outside port, and the inside address and port — for
example a camera recorder. Terminal: `ehs fw forward 8080 10.10.0.5 80`.

> **Careful:** every forward is a door from the internet. Shield's *Posture & fixes* flags risky ones.

## Address lists {#address-lists}
<!-- pages: /firewall/lists/ · keys: address list group ips networks set -->

[[Firewall › Address lists]] groups addresses under a name (*social*, *banks*, *cameras*) so one rule can cover all of
them. Shield keeps its own lists of blocked attackers.

## Block one address quickly {#block-address}
<!-- keys: block ip ban address attacker unblock -->

From the terminal: `ehs fw block 1.2.3.4` and `ehs fw unblock 1.2.3.4`. In the browser, use **Block** in
[[Shield › Blocked & quarantined]] — it also takes a duration and a reason. See [Shield](help:shield-blocked).

## Protect the box itself {#protection}
<!-- pages: /firewall/settings/ · keys: protection ssh brute force wan access management remote web ui isolate hotspot connections per client ssh port -->

[[Firewall › Protection]]:

- **SSH brute-force protection** — on by default.
- **Connections per client** — stops one torrent client choking everyone (0 = unlimited).
- **Isolate the hotspot from the private LAN** — customers can never reach your office.
- **Allow web UI / SSH from WAN** — off by default; prefer the [phone app's tunnel](help:phone-pair) for remote access.
- **Extra addresses allowed to manage the box**, and the SSH port.

## See the real ruleset {#ruleset}
<!-- pages: /firewall/ruleset/ · keys: nftables ruleset viewer nft rules debug -->

[[Firewall › Ruleset viewer]] shows the exact nftables rules the box runs, for checking or for an expert's eye.
Terminal: `ehs fw list`.
