# EasyHotSpot

**A Linux hotspot gateway and network-management appliance for community Wi-Fi businesses.**
Install it on any x86 box (mini-PC, old desktop, server) or import it as a VM (OVA). It becomes
the router, firewall, captive portal, voucher shop, load balancer and network monitor for your whole
network, and you manage it from a browser, a phone, or the terminal.

```
     Internet links (any number)          EasyHotSpot box                     Your network
  ┌───────────┐                    ┌──────────────────────────┐
  │ Fibre     ├──WAN1─┐            │ nftables firewall + NAT   │      ┌────────┐   ┌──────┐
  ├───────────┤       ├──────────► │ multi-WAN balance/failover├─────►│ switch ├──►│ APs  │──► customers
  │ 4G router ├──WAN2─┤            │ captive portal + vouchers │      └───┬────┘   └──────┘
  ├───────────┤       │            │ per-user speed (tc/CAKE)  │          └──► PtP radio ─► tower ─► APs
  │ LTE stick ├──WAN3─┘ (backup)   │ DHCP/DNS/filtering        │
  └───────────┘                    │ monitoring + topology     │◄── web UI · phone · `ehs` CLI · REST API
                                   └──────────────────────────┘
```

---

## Feature overview

### Hotspot business
- **Vouchers**: batches up to 20 000 codes, unambiguous charset (no 0/O/1/I), optional prefix, A4 PDF slips with a
  **QR auto-login** code, CSV export, 58 mm thermal **receipt for counter sales** (“Sell a voucher” button).
- **Plans**: online-time (counts only while connected), calendar-time (from first login), or data bundles;
  speed + **burst**, data caps, **fair-use throttling** (slows down after X GB instead of cutting off),
  **devices per code**, **night/happy-hour plans** (e.g. 22:00–06:00), per-network availability.
- **Customers never lose paid time**: sessions are restored after reboots, power cuts, config changes and agent restarts.
  Returning devices are **logged back in automatically** while their time lasts.
- **Mobile-money self-service**: customers buy on the portal (Wave, ModemPay, sandbox, generic signed webhook), get
  a code and are online in seconds. Payments are polled, so the box does not need a public IP.
- **Resellers / agents**: prepaid wallets with discount % and credit limits, their own login portal to buy and print.
- **Members**: username/password subscribers with expiry and caps.
- **Free trial** (minutes per device per day), **MAC bypass/block**, **walled garden** by domain (resolved live into the
  firewall by dnsmasq) or by network, wrong-code rate limiting.
- **Portal designer**: colours, logo, hero, announcement banner, WhatsApp/phone help, terms, per-network themes.
  Mobile-first, no external assets, so it loads instantly on 2G.
- **RFC 8908/8910 captive-portal API**: modern Android/iOS phones detect the portal natively and can show remaining time.
- **Sales reports**: by day, plan, channel and reseller, CSV export, daily report by email/Telegram.

### Network
- **Unlimited WANs** (DHCP, static, PPPoE, LTE) with **weighted load balancing** (per connection, or per client
  “sticky” so banking and video calls stay on one link) and **failover** with priorities.
- **Health checks out of each WAN every 5 s** in the root agent. A dead link is removed in about 15 s, even if the web app is down.
- **WAN pins** (policy routing): send a client or destination out of a chosen link.
- **Smart queueing (CAKE)** on each WAN, which reduces bufferbloat; **HTB per-client shaping** with fq_codel on hotspot networks.
- Bridges (with port isolation), VLANs, multiple LAN / hotspot / guest / management zones, static routes, DHCP
  reservations from the live lease table.
- **DNS**: caching resolver, local records, downloadable block lists (ads, malware, adult, gambling…), forced SafeSearch,
  DNS hijack (clients can't bypass), DNS-over-HTTPS bypass blocking.

### Firewall & security
- **Rule packs** (*Firewall › Rule packs*): 14 ready-made protections switched on/off with one click — anti-spoofing,
  flood guard, ISP-modem protection, SMB/Telnet worms, spam bots, mining pools, RDP scans, BitTorrent, DNS-over-TLS,
  QUIC, VPNs, guest quiet hours, LAN-only management. The 7 recommended ones are on by default (new and upgraded boxes;
  they take effect at the next Apply). Pack rules are ordinary rules you can still edit.
- Zone-based nftables firewall in a single table, **replaced atomically** so you never get a half-applied ruleset.
- Rules with address lists, port ranges, **time schedules** (e.g. block social media 08:00–17:00 on weekdays),
  connection limits, rate limits and logging. Port forwards per WAN.
- Built-in SSH brute-force protection, per-client connection caps, hotspot isolated from the office LAN.
- **Safe apply (commit-confirmed)**: every change is validated (`nft -c`) then applied. If you don't confirm within N seconds
  (for example because the change locked you out), the box **rolls back automatically**. A full apply history is kept.
- Least privilege: the web app runs unprivileged and only a small whitelisted root agent touches the kernel.
  All renderer inputs are validated against injection. Audit log of every admin action. Roles: super admin, admin,
  operator (shop staff), reseller, read-only.

### Shield — IDS/IPS, security analysis and logs
- **Suricata 7 engine, managed by EasyHotSpot** (`engine/suricata.py` renders a complete config):
  *IDS* (af-packet, passive) or *IPS* (inline NFQUEUE in a separate nft chain that runs *after* EasyHotSpot's
  firewall, with `bypass` = fail-open: if the engine stops, traffic still flows). Hotspot/LAN and WAN are inspected
  (in IPS mode the box's own input from the WAN too). Policies: monitor / balanced / strict decide which classes of
  Emerging Threats rules (and built-ins) drop. Daily ET Open update with `suricata-update`, hot reload.
- **Built-in EasyHotSpot detections**: rogue DHCP server on the hotspot, Telnet/IoT-botnet scanning, SMB worm
  spreading, crypto-mining (stratum), gateway port scans, SSH brute force, DNS tunnelling, spam bots, web scanners,
  malware droppers, RDP/VNC scanning, optional BitTorrent policy. Verified against real Suricata output
  (`tests/fixtures/eve_sample.json`, made from the attack pcap in `tests/fixtures/make_ids_pcap.py`).
- **Beyond packets**: SSH logins (journal), web-admin logins, RouterOS-API logins, voucher guessing on the portal,
  ARP spoofing / IP theft on the hotspot (Sentinel), all in one security log.
- **Threat scoring and active response**: points per event (critical 100, high 50, medium 15, low 3) over 10 minutes;
  at the threshold the attacker is blocked in nftables (`ids_block`, with timeouts) — repeat offenders get double —
  and an infected **hotspot client is quarantined**: logged off, told why on the login page, not allowed back until
  the time is up (voucher time is not used).
- **Guardrails**: management networks, gateways, WAN gateways, DNS upstreams, the TapTap server, whitelisted networks
  and admins who signed in during the last 24 h can never be blocked — by the auto-responder, an admin or the AI.
- **Incidents**: events of one attacker are correlated (6 h), scored, alerted to the security team (alert channels
  can now be scoped to *Security team only*), with notes, status, block/release and "false positive" → suppression.
- **Security log**: filters, live mode, full event JSON, CSV export, one-click block / suppress.
- **Posture & fixes**: a 0–100 score (A–F) from ~20 checks (factory password, IDS off, stale rules, WAN management,
  wide management networks, hotspot not isolated, risky port forwards, SSH root password, no backups, no security
  alert channel, auto-updates, clock, disk, AI autonomy) with one-click fixes.
- **Notices to hotspot users**: messages on the login/status page for everyone, one device or one voucher.
- CLI: `ehs security status|events|tail|incidents|block|unblock|blocked|posture|fix|rules|ids off|ids|ips`.

### AI assistant — bring your own LLM
- **Your provider, your key**: OpenAI, Anthropic (Claude), Google Gemini, OpenRouter, Groq, Mistral, DeepSeek,
  a local **Ollama** model, or any OpenAI-compatible API. The key is encrypted on the box; a daily token budget caps cost.
- **Chat with tools**: the AI looks things up through narrow tools (security overview, events, incidents, attackers,
  posture, blocked hosts, network status, hotspot sales, client lookup) — never a shell or SQL.
- **Action policy**: *read-only*, *propose* (every action waits in **Approvals**) or *autonomous for low-risk*
  (block / quarantine ≤ 24 h, kick, alert, one-device notice) with risky actions (IPS mode, suppressions, fixes,
  notices to everyone, missions) still waiting for a human. Everything is audited.
- **Ask it for dashboards**: "a night-shift view of attacks, blocked hosts and internet health" → the AI composes
  widgets from a fixed catalogue of live data sources; dashboards refresh every minute and can be pinned to Shield.
- **Missions**: scheduled jobs for the AI agent (every N minutes / daily / weekly) with a goal in plain words. It
  investigates, acts within the policy and reports `STATUS: OK|ATTENTION|CRITICAL — headline` plus a report, to the
  mission page, Monitoring › Alerts and your alert channels. Templates: Night watch, Daily security briefing,
  Infected-client hunter, Posture guardian, Brute-force sentry, Business & uptime pulse. The AI can create missions
  too ("create a mission that…") — with approval.
- **Prompt-injection hygiene**: tool results are wrapped as data and the model is told never to follow instructions
  in them; guardrails are enforced in code, so a malicious user name or HTTP header cannot make it block the admin.
- **Privacy mode** masks MACs, voucher codes and user names before anything leaves the box.
- CLI: `ehs ai ask "…" | missions | run NAME | approvals | approve ID | reject ID | test`.

### Monitoring & infrastructure
- **Auto-discovery**: ARP table, **MikroTik MNDP**, **LLDP**, ping sweeps and MAC vendor lookup. Routers, APs, switches,
  radios and cameras are added automatically; phones are skipped.
- **Interactive topology map**: drag to arrange (saved), zoom, live up/down colours, wireless/fibre/VPN link styles,
  “connect mode” to wire devices with two clicks, and **“Suggest chain”**, which infers the order of
  **daisy-chained radios from latency per hop**.
- **Site map** (OpenStreetMap) with device placement by click.
- Ping monitoring of every device (fping), uptime %, latency graphs, events, **down/up alerts** by email, Telegram,
  webhook or SMS gateway.
- **Nightly config backups of your MikroTik / OpenWrt / Ubiquiti / Cisco devices over SSH**, with change diffs.
- Box health (CPU, memory, disk, temperature), per-WAN latency/loss/throughput, live traffic and top users, history up to 400 days.

### File server & chat (module “files”, off until you turn it on)
- **Your own private cloud on the box**: folders, drag-and-drop uploads of any size (resumable), versions, bin,
  search, photo timeline, zip downloads — in the web portal on the LAN and in the phone app through its tunnel.
- **Drives**: add USB/internal disks (detected, optionally formatted), NAS/Windows (SMB) and NFS shares, or folders;
  default drive, spill-over when one fills, “move files away”, SMART health, fill forecast. Mounted with `nofail`.
- **Security**: AES-256-GCM per file (seekable, tamper-evident), names never reach the disk, private personal
  folders, per-folder/file permissions, share links with password/expiry/download limit, file requests.
- **Deduplication**: identical content is stored once per drive (copies, chat forwards and saves cost no space).
- **Chat**: originals at full quality, instant sending of server files, replies, reactions, edits, delete for
  everyone, read receipts, typing, groups, media drawer — messages encrypted at rest.
- **Meeting Notes** (`apps/meetings`, service `ehs-scribe`): a laptop or phones listen, speech becomes text on the box (sherpa-onnx, no internet), and the
  minutes write themselves: decisions, promises with a date, open questions, each linked to what was really said. No sound is kept. "Off the record" is obeyed.
- **Phone backup** (app): camera roll or any folder, automatic while the app is open, Wi-Fi / charging only.
- **Storage insights**: space by type, uploads/downloads per day, drive growth, who uses the space, activity.

### CCTV & video recorder (module “cctv”, off until you turn it on)
- **Cameras of every brand**: ONVIF (Profile S / T: streams, snapshot, night vision, PTZ, relays, clock asked from the
  camera itself, digest auth that survives wrong camera clocks), presets for 25+ makers (Hikvision, Dahua / Amcrest /
  Lorex / IMOU, Reolink, Axis, Uniview, Tapo / VIGI, Hanwha, Bosch, Vivotek, Foscam, EZVIZ, Milesight, i-PRO, Sony,
  Grandstream, Swann, XMEye DVRs, eufy, Wyze, MOBOTIX, Avigilon, UniFi Protect), any RTSP / HTTP / MJPEG / HLS / RTMP
  stream, USB webcams, whole **NVR / DVR channel sets**, and the special sources of the streaming engine (Tapo cloud,
  DVRIP, ISAPI, HomeKit, Ring, Nest…). **Find cameras** asks every ONVIF camera to answer (WS-Discovery) and looks at
  the usual camera ports of the box's neighbours.
- **Live wall**: 1 to 25 cameras or a big one with small ones, groups, tours, drag to arrange, full screen, digital
  zoom, PTZ with saved positions, **two-way talk**, the camera's light and siren, “what moves” boxes drawn live,
  privacy areas blacked out. Live video through **go2rtc** (one connection per camera, MSE / WebRTC in browsers, HLS
  on phones); without it, pictures every second.
- **Recording** in short MP4 segments (no re-encoding; G.711 sound becomes AAC): always, on motion (with seconds
  before and after), only events that matter, or by a painted weekly schedule — **with the sound** when the camera
  sends it. To the box's disk, **USB / internal disks** (found, optionally erased and prepared), **NAS / Windows
  shares** (SMB), NFS, a File-server drive or any folder; per-camera disk, default disk as fallback; the oldest is
  overwritten when a disk reaches its limit, never what a case keeps; days-it-holds forecast and disk health.
- **Analysis** (numpy, colour-aware, a few ms per frame): motion inside **watched areas**, **ignored areas**,
  **privacy areas** (never analysed, blacked out everywhere, optionally burned into the files), **tripwires** with
  direction, **loitering**, **tamper** (covered, sprayed, turned), **loud sounds**, light changes ignored. People,
  vehicles and animals named by an AI model (MobileNet-SSD or any YOLO ONNX) or the built-in people finder, with the
  **colours of the top, the bottom and of vehicles**, direction and time seen. Optional **AI descriptions** of the
  pictures by the box's AI assistant (your own provider).
- **Night vision**: automatic, colour, infrared, **sunset to sunrise** (computed for the box's location) or set
  hours — ONVIF and the makers' own commands (ISAPI, Dahua CGI, Reolink API, VAPIX, Foscam).
- **Arming like an alarm panel**: Disarmed / Home / Away / Night, weekly schedules, per-camera modes and overrides,
  a disarm PIN; **alarms with the picture** to Telegram (photo), email (attachment) and webhooks, in the phone app, and
  in every open CCTV page (sound + the camera comes alive in a card); siren and light on the camera; cool-down.
- **Playback**: up to 9 cameras in step, a zoomable timeline (recordings, movement, events, alarms, hover previews),
  ¼× to 16×, frame by frame, jump between events, gaps skipped, H.265 transcoded for browsers that need it.
- **Search in plain words**: “person in a red shirt at the gate last night”, “white car yesterday after 6pm”,
  “someone loitering this week” — colour swatches, kinds, cameras, dates; results ranked by colour match; “similar”.
- **Floor plans**: upload a picture or PDF per floor, drag cameras on, aim them and set their field of view; click a
  camera and its live video opens on the plan; cones light up with movement and flash on alarms.
- **Evidence studio**: cases with exhibits made from the untouched originals — trim, digital zoom, enhance,
  **blur / pixelate / black out with keyframes that follow a person**, highlights and notes, date-time and case number
  burned in. **Every recording is SHA-256 hashed and HMAC-chained** to the one before it when written; exhibits list
  their originals with hashes and the chain check; each exhibit has its own SHA-256; a hash-linked **chain of
  custody**; a **PDF report** and a **ZIP package** (report, exhibits, optional originals, manifest, SHA256SUMS, how to
  verify, an offline player page).
- **Phone app**: cameras live, alarms as they happen, events with pictures and search, play back, arm / disarm —
  through the private tunnel. A **“CCTV & alarms only”** role for guards. The AI assistant can look at the cameras,
  search what they saw and (with approval) arm or disarm. CLI: `ehs cctv status|cameras|events WORDS|arm MODE|verify`.

### Sense: IoT, access & attendance (module “iot”, off until you turn it on)
- **Every kind of gateway**: the box's own **MQTT broker** (mosquitto) with **Zigbee2MQTT** (device list, availability,
  thousands of Zigbee models), **Tasmota**, **Shelly** (Gen1 / Gen2, MQTT or plain HTTP), **ESPHome / Home Assistant
  discovery** and any JSON topic (unknown topics are listed and become devices in two clicks); **Hikvision** and
  **Dahua** door controllers, face / fingerprint terminals and camera alarm inputs (their event streams); **ZKTeco**
  ADMS-push attendance machines (`/iclock/`, port 8081, accept-first, staff synced to the machines); **Tuya / Smart
  Life** cloud; **Modbus TCP** meters and PLCs; **webhooks** for ESP32 / Arduino / Node-RED. One vocabulary for all
  (contact, occupancy, smoke, water_leak, temperature, state, lock, door, access…), so rules work across brands.
- **An alarm panel with the CCTV**: zones (entry, perimeter, inside, 24 h, info), one arm mode shared with the cameras,
  bypass, chime. When a sensor trips, **the cameras that watch it come up live on every open page** (or full screen),
  PTZ cameras turn to its preset, pictures are taken, the CCTV timeline is marked and one message with all the
  pictures goes to Telegram / email / webhook. The cameras are found by hand-links, by **floor-plan geometry** (the
  cameras whose field of view covers the sensor), by distance, or by area.
- **Drag-and-drop automations**: WHEN (device, camera event, punch, arrival / departure, time / sunrise / sunset, arming,
  incident, box alert, desk button) → IF (arm mode, time window, device state, presence, darkness; yes / no) → THEN
  (show cameras & alert, message, switch / open / lock with auto-revert, camera siren / light / PTZ / bookmark, arm,
  wait, webhook, ask the AI to look, attendance report). "For N seconds" triggers and waits survive restarts; every
  run is traced; 14 ready-made recipes.
- **Time attendance**: punches from terminals, doors and **Wi-Fi presence**, a **camera picture with every punch**,
  shifts, late / absent, day sheet, monthly CSV, morning report; automations on late, refused or unknown users.
- Security desk for guards, phone-app ready API (`/api/v1/iot/`), AI tools, CLI: `ehs iot status|devices|incidents|attendance|open|arm|sync`.
- **Attendance machines made easy**: *Add a machine* finds ZKTeco machines on the office networks (TCP 4370, Comm
  Key) and talks to them directly — staff, every punch, live punches, clock, door; push machines join with a pairing
  window or their serial; machines in other offices come over the internet (port 8081 on the WAN, optional address
  allow-list, never used until accepted).
- **EHS Device Lab** (`tools/devicelab`, Windows `.exe` / Linux builds by GitHub Actions): simulated ZKTeco
  machines (push and TCP 4370), Hikvision / Dahua terminals, Zigbee2MQTT, Tasmota, Shelly, ESPHome, an ESP32 webhook,
  Modbus meters, a Tuya cloud and an MQTT broker — the box downloads a lab file pre-filled with its address and logins.

### Backup & disaster recovery (module “vault”, on)
- **The office's backup server**: the box itself (settings, exact database, keys), the File server, CCTV evidence,
  code repositories, any folder — and **every computer, server and NAS of the office**: a one-file client
  (`ehs-backup.py`, Windows / Mac / Linux), read-only pulls of shared folders, or SSH with database-dump commands.
- **Destinations**: USB / internal disk, NAS or Windows share (SMB / NFS), SFTP, a folder, or a **partner
  EasyHotSpot box** (colocation) that only ever sees sealed packs and refuses deletes for N days.
- **Engine**: content-defined deduplication across files, days and computers; zstd; AES-256-GCM sealing on the box
  before anything is written or sent; password + printed recovery key. Every snapshot restores alone; incremental
  runs read only changed files; full runs re-read everything and store only what is new.
- **Schedules** (minutes, hourly, days, monthly, “when the USB disk is plugged in”), **keep rules** (last / hourly
  / daily / weekly / monthly / yearly, holds), **second copies**, nightly read-back checks, weekly restore drills,
  alerts, and a readiness score. Browse snapshots, restore files in place or elsewhere, download, or recover the
  whole box. CLI: `ehs vault status|run JOB|snapshots|check|drill|recover`.

### Code & pipelines (module “forge”, off until you turn it on)
- **Private Git server** (`git clone http://box/git/name.git`): web browsing and editing, branches and tags,
  merge requests with line comments and approvals, protected branches, access tokens, mirrors to / from GitHub.
- **Pipelines** from `.ehs-ci.yml`: stages, artifacts, secrets (masked), manual steps, schedules, environments with
  one-click roll back, and `backup:` to take a restore point before a deploy. Steps run as an unprivileged user
  in a locked-down systemd unit.
- **The box's configuration as code**: every Apply is a commit in `box-config` — see what changed, who did it,
  and put any earlier state back. A **Developer** role sees only this module.

### EHS Social & LBE wallets (module “social”, off until you turn it on)
- **A ledger shared by the boxes, like a blockchain**: signed, hash-chained blocks made in turn by admitted boxes
  (proof of authority); heaviest chain wins; every box re-checks the whole chain hourly and replaces a copy altered
  on it with the true one from the other boxes.
- **One fixed supply** (set once by the network's creator, minted to the issuer wallet in block 0) and a **fee per
  transaction** paid to the box that records it.
- **Anonymous wallets**: made-up nicknames, Ed25519 keys locked with the owner's password (scrypt + AES-GCM); send,
  receive with QR, history, key backup, a ledger explorer — on a phone-friendly page open to hotspot users.
- **Through TapTap**: boxes behind carrier NAT reach each other via TapTap's EHS Social relay with their TapTap token —
  no public address or open port; TapTap checks hashes and signatures and cannot alter anything.
- **Network page**: create or join a network, admit boxes, peers, blocks, tamper check.

### TapTap Network
- **On TapTap's map of boxes**: every box checks in with TapTap every 10 minutes, connected to an account or not —
  that it works, its version and whether it is up to date (never anything about customers), signed with its own key.
  TapTap places it from its internet address on *Platform › EasyHotSpot boxes*. An administrator can switch it off on the
  TapTap Network page. Needs the TapTap update in `taptap-easyhotspot-fleet.patch` (`APPLY-easyhotspot-fleet.md`).
- **Ask TapTap support** (*Help › Still stuck?*, or *System › Ask TapTap support*): anyone on the box writes what is
  wrong; it reaches TapTap support at once with the box's health report, and the answer comes back to the box.
- **Connect with your TapTap account**: *TapTap Network › Connect to TapTap* → email + password → TapTap emails a
  6-digit code → the box is created as a router in your account (Link + Tunnel set up automatically). CLI:
  `ehs taptap login`. Needs the TapTap update in `taptap-easyhotspot-appliances.patch` (bfoon/taptap).
- **One appliance, one account**: every box has a hardware id (`EHS-XXXX-XXXX-XXXX-XXXX`, `ehs taptap id`). It can be
  on one TapTap account only. *Disconnect* frees it; otherwise the current owner approves a move from an emailed
  approve / deny link. Reconnecting to the same account re-uses the same router.
- Pasting a TapTap Link setup script still works (advanced).
- **Batches made on the box reach TapTap at once, as TapTap batches.** Vouchers the box makes itself (its own batches,
  the shop counter, resellers, mobile-money sales, the phone app) and switch-offs made on the box move the heartbeat's
  `uv`; TapTap then reads the box's voucher tables again within about a minute (not a full sync) and files each box
  batch as one TapTap batch with the same name, plan and price. Changes TapTap made itself are never echoed back.
  Needs the TapTap update in `taptap-easyhotspot-sync.patch` (bfoon/taptap, `APPLY-easyhotspot-sync.md`); a TapTap
  without it still gets every voucher at its next sync, and every plan's price from the profile comment.
- **TapTap's Portal Studio page shows on the box — and EasyHotSpot's own is always one click away.** *Hotspot ›
  Portal & voucher designs.* When TapTap puts its pages on "its routers" (*Put on routers*, or by itself after you
  change the page, a plan or a price), the box keeps them like a MikroTik's hotspot folder: each version in a library
  (the last 12, star one to keep it for good), and customers see the newest at once. Three choices: **Follow TapTap**
  (default), **EasyHotSpot's page** (your Portal designer themes — TapTap's versions wait in the library), or **one
  design** (an older TapTap version, an upload, a MikroTik's pages). TapTap's *Restore MikroTik default* brings back
  EasyHotSpot's page. Works over TapTap Link and through the tunnel (`/system script run`).
  - The box fills in the pages' `$(variables)` and `$(if …)` blocks itself (`apps/hotspot/mtpages.py`), from its own
    sessions: TapTap's pages, Mikhmon templates or any MikroTik hotspot folder work unchanged. Logins go to
    `/portal/login` (`$(link-login-only)`, like MikroTik's `/login`: code as username and password, members with their
    own password, `T-<MAC>` trials); voucher QR codes `http://<hotspot>/login?username=…&password=…` work too.
    Every value is made safe for HTML and JavaScript; jQuery's `$(document)` is left alone.
  - Safety net: a page that cannot draw a login box within 6 s offers EasyHotSpot's page (`/portal/?classic=1`).
  - Previews (as a phone sees it: login, wrong code, connected, status) run sandboxed: TapTap's scripts never run as
    the box's admin. Upload any hotspot folder as a .zip; download any design as a .zip.
  - TapTap's "keep phone connection tests behind the login page" rules (walled-garden `action=deny`) are kept as
    deny rules — before this they became free sites and could hide the login sheet on phones (fixed, and cleaned up by
    the migration).
- **TapTap's voucher designs print the box's codes.** Designs made in TapTap's Voucher Studio arrive by themselves
  (with TapTap's card renderer). Every batch prints with the chosen one (*Follow TapTap's default*, *EasyHotSpot slips
  (PDF)* — always there — or *one design*); the QR codes log in on this box. The print page runs sandboxed too.
  TapTap re-sends designs a box is missing (the heartbeat's `vd`). Needs `taptap-easyhotspot-designs.patch`.
- **MikroTiks the box runs: the page from the box or from the router.** On each router's page (*Customer portal on this
  router*) pick one of three:
  - **The router's own page** — the box leaves the router's hotspot folder alone.
  - **The box's portal, live** — the router never shows its own page. It keeps four small hand-off pages (login,
    alogin, status, logout) that check the box answers and send the phone to `/portal/r/<router>/` with the router's
    own values (MAC, IP, `link-login-only`, time left…). The box shows the page — whatever customers see on the box
    (TapTap's updates included), EasyHotSpot's page in the box's colours, or one design — and its login form posts back
    to the router, which asks the box over RADIUS. Nothing to upload when the page changes. If the box doesn't answer
    within 3.5 s the router shows a plain EasyHotSpot login page so customers are never stuck (`?var=stay` forces it).
  - **A copy on the router** — the box uploads its portal into the router's hotspot folder; it keeps working while the
    box is away. *Upload the latest automatically* sends the new one within a minute of a change (TapTap update,
    another design, prices); off, it only goes when you press *Send now*.
  Files go over the API's `/tool fetch`, else written over the API (`/file … contents`, for routers or simulators
  where fetch is off, such as TikLab), else FTP; the box remembers what worked and checks the sizes on the router
  afterwards. **Portal guard**: every 5 minutes the box checks the router's hotspot folder and puts its portal back if
  something replaced it. TapTap's voucher check is added to the walled garden; files no longer needed are reset to
  MikroTik's own first; going back to the router's own page restores its login methods. *Take the router's page onto
  the box* copies a router's hotspot folder into the library (RouterOS 7.13+ for files over 4 KB).
- Connect the box to your **TapTap** account by pasting the TapTap Link script: it checks in like a MikroTik (identity,
  resources, live sessions), sets up the **TapTap Tunnel** (WireGuard `taptap-wg`) from TapTap's bootstrap, and serves a
  **RouterOS-compatible API on TCP 8728**. TapTap then manages hotspot profiles, users, active sessions, IP bindings and
  walled garden with its unchanged MikroTik code (verified against `bfoon/taptap`'s `core/mikrotik.py`).
- **TapTap Link commands run for real.** EasyHotSpot has its own RouterOS script engine (`apps/taptap/ros/script.py`):
  the scripts TapTap queues — voucher batches, extend, rename, enable/disable, profile changes, MAC lock, kicks,
  IP bindings, speed queues, sticky sessions, full table uploads (`print as-value` + `$ttSend` POST) — run against
  EasyHotSpot's data, and TapTap's own `/tool fetch` acknowledgements go back (codes the box refuses are reported by
  name with `s=part`). `/tool fetch` can only reach the TapTap server the box is linked to. Tested with scripts built
  by TapTap's own `core/agent.py` (`tests/fixtures/taptap_link_scripts.json`).
- Language: `:local :global :set :if :do/on-error :foreach :for :while :error :return :log :put :parse :len :pick
  :typeof :find :totime :tostr :tonum :toarray`, `do={}` functions, arrays, `->`, time arithmetic, `find where …`,
  `get`, `print as-value|count-only`, string interpolation. `/system scheduler` entries run on their interval;
  `/system script run` and `/execute` work over the API too.
- **Static `/queue simple` entries are enforced**: a queue whose target is a client's IP sets that client's speed on
  the shaper (now and at each login); removing it restores the plan speed.
- Network, firewall, NAT and port up/down stay under EasyHotSpot's safe apply: those writes are refused with a clear
  error, which TapTap shows as the command's failure reason.
- **RouterOS terminal**: on the TapTap Network page, in `ehs ros` (interactive, with history) and console menu 15.
- Web: **TapTap Network** page (with the last Link commands and their results). CLI: `ehs taptap connect|status|poll|tunnel|disconnect`.

### Operations
- **Help & manual, built in** (*System › Help & manual*, the **Help** button, **?** or **F1** on any page): a manual of
  17 chapters and 120+ tips (`docs/manual/*.md`) covering installing, setting up and every page of the box. *Help for
  this page* shows the tips for where you are; search answers "how do I…" questions as you type (filler words,
  everyday words, typos); menu paths in the text are buttons that open the page; commands have a copy button.
  **Download the whole manual (PDF)** builds it on the box — cover, contents, outline, the ways to use the box drawn —
  so it always matches the version you run. The manual ships with every update: the box compares each tip with the one
  it had and marks **New** / **Updated** tips for 30 days, and *What's new* lists them with the updates installed.
  `ehs help "question"`, `ehs help --pdf FILE`, console menu 19, and the AI assistant (`search_manual`) read it too.
  Tests fail if a sidebar page has no tip or a menu path in the manual no longer exists.
- **Sign-in page**: the ways to use the box — gateway, MikroTik brain, watch only, TapTap on top — animated (offline,
  pauses on hover, still for reduced motion), beside the sign-in form.
- **Setup wizard**: pick which port is internet, hotspot or office, and you have a working hotspot in about two minutes.
- **Backups**: one encrypted file holds everything, including vouchers with their remaining time. Runs daily, keeps N
  copies, can copy to SFTP. Restore on a new box or VM and you are back in business.
- **Modules** can be switched off per box, so the menus stay simple.
- **REST API** with token auth (stats, vouchers, sessions, devices).
- **Terminal**: the `ehs` CLI over SSH, and a console menu on the box's own screen (like pfSense) for recovery.
- **Console Guard** (*System › Box console & lock*, `ehs console`): the box's own screen starts **locked**. It opens
  with the console PIN, the recovery key or an admin's login; wrong tries wait longer each time (30 s … 1 h, kept
  across restarts); it locks itself after a few idle minutes — menu, shell or live view — and when you press *Lock
  the console now*. Opening a shell asks for the PIN again and the shell closes itself when idle. Every unlock, wrong
  PIN, shell and USB device plugged in goes to the Shield log and your alert channels. **Lock down the hardware**
  protects the boot menu with the recovery key (no more `init=/bin/bash`; the normal start stays automatic after a
  power cut), removes recovery entries, turns off Ctrl+Alt+Del and SysRq, and leaves no login prompt on tty2–tty6.
- **Live pages**: the dashboard, vouchers, sessions, sales, payments, devices, Shield, print queue, MikroTik and log
  pages keep themselves up to date while they are open — no reload. Changed values glow, counters count up with a
  “+3”, new rows slide in, finished runs stop polling, and the **Live** button in the top bar shows the heartbeat
  (click it to pause). Half-typed inputs, open menus and selected text are never disturbed.

---

## Install

### A. On a physical box or an existing VM (Debian 12/13 or Ubuntu 22.04/24.04, x86-64)
```bash
# copy this folder to the box, then:
sudo ./install.sh
```
At the end it prints the web address and a **key**. Open the address, type the key, and choose what the box is for (hotspot, office, shop,
developer…). Then sign in with the name you chose. For a hotspot the **Setup wizard** comes next: ports, then **Apply**. `EHS_SETUP_GATE=0` installs
without this first page. On Windows and Linux the **EHS Connect** app (`desktop/ehs-connect`) finds the box by itself.
The office side has a program of its own, with tabs, and with your files on the computer: **EHS Business Apps** (`desktop/ehs-business`).
The editor has one too, with your projects in folders on the computer and a terminal there: **EasyCode** (`desktop/ehs-code`). All three go through TapTap
when you are away.

For phones there are **EHS Photos**, **EHS Files** and **EasyProtect** (`phone/`), for Android and iPhone, without any library: photos go to the box by
themselves; files, scanning, signing and approvals are in one app; and a guard watches the phone on every network. The box hands out the Android apps at `/pocket/`.

Hardware guide: 2 GB RAM / 2 cores / 16 GB disk handles about 300 concurrent users; 4 GB / 4 cores for 1 000+.
You need at least 2 network ports (one WAN, one LAN/hotspot); USB-Ethernet adapters and VLANs on a managed switch both work.

Upgrade later with `sudo ./install.sh --upgrade` (a backup is taken first).

### B. As a virtual appliance (OVA)
```bash
cd packaging/ova
./build-ova.sh          # VirtualBox builder → EasyHotSpot-2.0.0.ova
./build-ova.sh qemu     # headless KVM builder → .qcow2 + .ova (good for Proxmox)
```
Requires [Packer](https://developer.hashicorp.com/packer) plus VirtualBox or qemu-kvm. The image has **NIC 1 = WAN** and
**NIC 2 = hotspot/LAN**. On first boot it regenerates SSH keys, the TLS certificate and the app secret.
Default login is `admin` / `easyhotspot`; the dashboard nags until you change it.

---

## Terminal (`ehs`)
```
ehs status                         overview: WANs, networks, online users, sales today
ehs setup                          interactive quick setup
ehs apply [--no-safe] | confirm | rollback
ehs menu                           console menu (shown automatically on the box screen)
ehs top                            live users, sorted by bandwidth
ehs wan list | add NAME IFACE [--proto dhcp|static|pppoe|lte] [--weight N] [--mode balance|failover] | del | weight
ehs net list | add NAME IFACE CIDR [--zone hotspot] | del
ehs plan list | add NAME PRICE MINUTES [--type uptime|validity|data] [--down kbps] [--devices N]
ehs voucher gen "Day Pass" 100 [--pdf /tmp/day.pdf] | list | show CODE | disable CODE
ehs session list | kick IP
ehs fw list | block 1.2.3.4 | unblock 1.2.3.4 | forward 8080 10.10.0.5 80
ehs device list | scan [CIDR] | ping NAME
ehs topology                       ASCII tree of your network with live status
ehs backup create | list | restore FILE
ehs diag ping|traceroute|mtr|dns TARGET [--iface eth1]
ehs report [--day 2026-12-01]      JSON sales/usage summary
ehs cctv status | cameras | events "person in red top today" | arm away [--minutes 60] | verify [CAMERA]
ehs passwd [USER]                  reset a password (locked-out recovery)
```

## How it works

| Piece | What it does |
|---|---|
| `engine/` | Pure renderers: DB config → nftables ruleset, tc/CAKE shaping, policy routing, dnsmasq, systemd-networkd. Fully validated, unit-tested, no kernel access. |
| `agent/` | `ehs-agent`, the only root process. A whitelisted JSON command set over a unix socket: apply (with snapshot and auto-rollback), hotspot login/logout (nft set elements with timeouts + per-client tc classes), counters, neighbours, LLDP, diagnostics. Runs the WAN health monitor and does failover by itself. Restores all paid sessions at boot. |
| `apps/` | Django 5: `core` (dashboard, CRUD engine, safe apply, CLI), `network`, `firewall`, `hotspot` (portal, vouchers, accounting), `billing` (sales, resellers, mobile money), `devices` (discovery, topology, config backups), `monitoring`, `backup`, `api`. |
| Captive portal | Unauthenticated clients' HTTP is redirected (nft → nginx :8880 → portal); DNS works; walled-garden IPs are learnt by dnsmasq into an nft set. On login the client's IP goes into `hs_auth` **with a kernel timeout equal to its remaining time**, so access ends exactly on time even if the app is down. |
| Live pages | `static/js/ehs-live.js` + `apps/core/live.py`. A template marks what changes with `data-live="key"` (rows get `data-key`). While the page is open the browser asks for its own URL again with an `X-EHS-Live: key,…` header; the view runs as usual (same permissions and filters) and the middleware sends back only those regions, a few KB, which are morphed into the page in place. Pauses on hidden tabs, backs off when the box is unreachable. Attributes and hooks are documented at the top of `ehs-live.js`. |
| Accounting | Every 20 s: per-client byte counters from nft set elements, charging time (online-time plans only while active) and data, fair-use throttling, idle logout, expiry. |

Stack: Python 3.11+, Django 5, PostgreSQL, Redis, Celery, nginx, nftables, dnsmasq, iproute2/tc, Bootstrap 5 (vendored, so the box works offline).

## Development
```bash
pip install -r requirements.txt
export EHS_DRY_RUN=1 EHS_DEBUG=1            # agent runs in-process, records commands, touches nothing
python manage.py migrate && python manage.py ehs_demo   # demo business: admin / easyhotspot
python manage.py runserver
python manage.py test tests                  # 85 tests: renderers (validated with real `nft -c`), agent rollback,
                                             # login/roaming/device limits, accounting, FUP, payments, wallets,
                                             # portal, backup round-trip, roles, every page renders, CLI,
                                             # RouterOS API driven by routeros_api (TapTap's library), Link/Tunnel,
                                             # TapTap Link scripts built by TapTap's own code run by the script engine
```

## Known limits in v1.0
- IPv4 only. IPv6 is dropped on hotspot networks by the default policy.
- The box is the gateway; Wi-Fi radios are your existing access points (any brand) in bridge mode.
- The ModemPay adapter follows its payment-intent pattern with configurable endpoints. Confirm the paths against your
  ModemPay dashboard docs before going live. Wave uses the Checkout API with signed webhooks.
- Map tiles (site map, print-shop maps) are fetched by the box through `/maps/tiles/…` and cached in `var/tiles/` — no API key, and browsers need no internet of their own.
