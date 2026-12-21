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

## Block whole countries {#country-blocking}
<!-- pages: /security/countries/ · keys: country block countries geo geoblock geo-blocking china russia knocks attacks map only these countries allow list watch schedule night temporary -->

[[Shield › Country blocking]] keeps a country out — click it on the world map (shaded by how much it **knocks**, or
by your **customers' traffic** there), or pick it from the list. Before you decide, the panel says what blocking it
would have done in the last 7 days: its knocks and the Shield's attacks from there, how much of your customers'
traffic goes there (mostly which services, how many vouchers and devices), and a verdict in words — *Safe to block*,
*Careful*, or *the box's own country*.

- **Stop its knocks**: nobody from there reaches the box or its port forwards. **Stop customers going there**: their
  connections to it are refused at once (every customer, or hotspot customers only) — also what they open through
  the box's web cache, which shows them a page saying so.
- **When**: always, or only between two hours (22:00–06:00 goes over midnight) and on some days. **For**: until you
  lift it, 1 hour, 24 hours, 7 days or 30 days — it ends by itself.
- **Watch first** blocks nothing: it counts what it would stop, so you can try a block before making it.
- **Countries that only knock**: the ones that knocked or attacked while your customers hardly ever went there —
  tick them and block their knocks at once.
- **Only these countries may knock**: the strongest door — knocks from every other country are dropped (try it with
  *Watch first*; keep your own country in, your phone on mobile data knocks from there).
- **Never blocked**: you (signed in now), admins who signed in lately, the Shield's whitelist, TapTap, the box's
  lines and DNS servers, its MikroTik routers, and addresses you add; the phone app's tunnel stays open to every
  country. **Pause all** lifts every country block at once and keeps the list.

Blocks take effect the moment you save — no Apply — and come back after a restart; each one counts what it stopped.
Answers to what the box and customers opened always come back (the box keeps its updates and DNS wherever they are);
connections already open finish, new ones are stopped. IPv4 only. Customers behind a MikroTik count when the box is
their way to the internet. In [[Traffic analytics › Explorer]]'s drill-down, **Block …** opens a country here.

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

## The security advisor: notes, warnings and Take action {#advisor}
<!-- pages: /security/advisor/ · keys: advisor advice notes warnings recommendations take action button what should i do ai study steps fix dismiss -->

[[Shield › Advisor]] is a short list of what needs your attention. Every 30 minutes it reads the threat map, the
honeypot, each MikroTik's security check, the box's posture and the traffic analytics. From these it writes **warnings**
(act on these) and **notes** (good to know). Each one says what it saw, with the numbers, gives the steps to take, and
offers **Take action** buttons, for example:

- **Block this attacker.** The block applies on the box and on every protected router.
- **Quarantine a customer's infected device.**
- **Turn Telnet off on router X.**
- **Block a malware server in the box's DNS.**
- **Close the box's management to the internet.**

Nothing changes until someone presses a button. Buttons that can change how people reach the network ask before they
run.

- **Done** and **Dismiss** close an item. A dismissed item stays quiet for a week unless it gets worse.
- When the advisor stops seeing a problem, it closes the item by itself.
- **Your own note** keeps something for the team, such as a gate code that was changed.
- **Check again** re-reads everything at once.

With an AI connected ([AI settings](help:ai-setup)), **Ask the AI to study the network** has it look at the same data
with its tools and write its own notes and warnings, with buttons. The AI only *writes*: a person presses the buttons.
Under the AI policy, actions the AI asks for itself wait in [[AI assistant › Approvals]], or run at once if they are
low risk and the policy is autonomous.

## Threat reports {#threat-reports}
<!-- pages: /security/reports/ · keys: threat report weekly report pdf summary draft write report ai report security team download markdown -->

[[Shield › Threat reports]] writes a complete report for the last 24 hours, 7 days or 30 days, with these sections:

- **Summary:** the threat level and the key numbers.
- **Who attacked, and how:** a table of attackers, the kinds of attack, the ports they went for and the top countries.
- **What the honeypot learned:** what attackers wanted, the passwords they tried and their malware servers.
- **Your exposure:** the box and every router, with their scores.
- **Traffic.**
- **What was done:** blocks, router fixes and handled advice.
- **Recommendations.**

**Draft it** writes the report at once from the box's own data. **Write it** with the AI lets the AI gather the same
facts and tell the story in its own words. Either way the report is a draft: **Edit** it (plain Markdown), **Mark
final**, and **Download PDF** or Markdown to send to your team or your ISP.

> **Careful:** A report holds security details of your network (addresses, weaknesses). Share it only with people
> who need it.

## The honeypot: learn what attackers want {#honeypot}
<!-- pages: /security/honeypot/ · keys: honeypot decoy trap attackers telnet ssh winbox rdp smb redis mirai botnet miner study what they want impact exposed iocs passwords tried -->

[[Shield › Honeypot]] puts **decoys** on the internet side of the box: fake Telnet, SSH, a router web page, MikroTik
Winbox and API, Windows Remote Desktop and file sharing, Redis and MySQL. They look like easy targets. Bots that knock
get a pretend system: the decoy plays along, for example it lets them log in and "downloads" their bot, and records
everything they type and send. **Nothing they send is ever run, and nothing is downloaded.** The decoys run as an
unprivileged service with tight limits.

For every visit the box works out:

- **What it wanted:** a Mirai-style botnet, a crypto-miner, a MikroTik takeover, a web exploit (named, for example
  "GPON routers (CVE-2018-10561)"), a Windows worm, database theft, a backdoor, an open proxy, password guessing, or only
  looking around.
- **What it would do here:** what happens to your line and customers if it worked.
- **Whether you are exposed:** it checks your real setup, such as port forwards, the box's management and each router's
  last security check, and says where that attack would land.
- **The fix:** Take action buttons. Block the attacker and its malware servers everywhere, block their domains in the
  box's DNS, turn off the exposed service on the router, or turn off a risky port forward.

Open a visit to **replay** the attacker's session like a terminal. The page also lists the passwords bots try most (none
of your devices should use them) and the malware servers, each with a **Block** button.

To turn it on, open **Decoys** on the page, switch **Honeypot on**, choose the decoys, **Save**, then press **Apply**:
the firewall sends attackers' connections for those ports to the decoys. The box never takes a port it already uses,
such as a port forward, remote management or the phone-app tunnel. **Also for customers' devices** adds decoys on the
box's own address inside your network. A customer's phone that knocks on them is almost certainly infected. Visits also
count as Shield events: they show on the threat map and lead to blocks like any other attack. **Let password guessers
carry on** keeps the guessers talking so you learn more, while real attacks are still blocked.

## Malware protection: viruses, trojans, ransomware {#malware}
<!-- pages: /security/malware/ · keys: malware virus antivirus clamav trojan worm ransomware encrypted files infected upload quarantine held release scan signatures eicar test rootkit miner tampering integrity decoy roll back freeze -->

[[Shield › Malware protection]] keeps harmful files and programs off the box and out of your people's hands. Worms
spreading over the network are stopped by the [IDS / IPS engine](help:ids-ips); this page is about **files** and **the box
itself**.

**The virus engine.** Press **Install the virus engine** once: the box installs ClamAV and downloads its signatures
(several million known viruses, trojans and worms, about 300 MB; it needs about 1 GB of memory). The signatures are
updated every hour. Until it is installed, files are still checked **by type**.

**Every upload is checked before it is stored** — from the web, the phone and desktop apps, backups and shared links:

- **Infected:** refused and held in the **Quarantine**. The person sees why; admins get an alert.
- **Risky** (a program dressed as a document such as `invoice.pdf.exe`, a Windows program renamed `.jpg`, an Office
  file with macros, scripts): kept but marked — the file's details say *Careful*. Tick **Refuse programs and macro
  documents in shared folders** to keep them out of team folders.
- **Every stored file again each week** with the newest signatures, a portion each night. A file found infected is
  **held**: it can't be downloaded, opened or shared until an admin decides.
- **The box's own folders** (temporary folders, homes) are scanned every night.

In the Quarantine, **Release** a false alarm (it goes back where it was) or delete it for good.

## The ransomware shield {#ransomware}
<!-- pages: /security/malware/ · keys: ransomware encrypted files locked encrypted decrypt ransom note freeze frozen account roll back rollback versions restore unfreeze infected pc sync backup -->

Ransomware on a PC encrypts every file it can reach, including the ones it syncs or backs up to the box. The shield
sees it: files that come back as noise, renamed `.locked` / `.encrypted`, a note like `HOW_TO_DECRYPT.txt`. After a
few in a few minutes (5 in 10 by default) it:

1. **Freezes that account** on the file server: nothing can be saved, renamed or deleted; reading and downloading
   still work. (Files dropped through a shared link: the link stops taking files instead.)
2. Alerts the admins and records a critical event.
3. Keeps every earlier version: the version limit can't push out anything younger than 14 days.

**Clean the computer first**, then press **Roll back**: each file goes back to the version before the attack, files it
deleted come back from the trash, and the encrypted copies and notes go to the trash. Nothing is lost — the bad
versions stay in each file's history. Then **Unfreeze**. **Freeze an account** does it by hand for a PC you know is
infected.

## Trojans and tampering on the box itself {#malware-box}
<!-- pages: /security/malware/ · keys: trojan rootkit backdoor tampering integrity system files sudoers ssh keys users cron services ld.so.preload miner crypto miner open ports decoy hunt check the box expected stop -->

Every 6 hours the box checks itself for trojans and tampering: system files that let people in (sudoers, SSH settings
and login keys, users), programs that start by themselves (services, scheduled jobs), the rootkit hook
`ld.so.preload`, EasyHotSpot's own code (compared with what the last update installed), programs running from
temporary folders, crypto-miners, a second root user, new open ports, and decoy files that ransomware would encrypt
first. The first check learns the box; afterwards every change is listed until you press **Expected** — or **Stop**
for a suspicious program (it is stopped and its file held). Press **Check the box now** after a change of your own.

**Test the shield** runs a harmless self-test: the EICAR test virus, a disguised program, an encrypted spreadsheet and
a ransom note must all be caught. Nothing is stored.

Terminal: `ehs security malware status`, `… install`, `… held`, `… release ID`, `… frozen`, `… rollback ID`,
`… unfreeze ID`, `… hunt`, `… findings`, `… accept ID`, `… test`.
