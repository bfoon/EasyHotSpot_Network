"""
Module registry — every feature of the box can be switched on or off.

A module TapTap sells (apps/taptap/license.py) runs only while the box's subscription allows it: unpaid, it is
locked like a module that is off (its page offers to subscribe) — or, when TapTap says so, it keeps working on the box
and only its TapTap relay waits for the payment.

A module that is off:
  * disappears from the menu,
  * its pages and public URLs answer "module is off" (admins get a one-click "Turn on"),
  * its background jobs are skipped (housekeeping jobs listed in `always` keep running so
    nothing is left half-done, e.g. Shield blocks still expire),
  * where it owns a service (Shield's IDS, the print server) the next Apply stops that service.
Data is never deleted: turning a module back on brings everything back.
"""

MODULES = [
    # key, label, icon, description, url prefixes, task prefixes, default, kind
    {"key": "hotspot", "label": "Hotspot & vouchers", "icon": "bi-wifi",
     "desc": "Captive portal, vouchers, plans, members and sessions.",
     "urls": ("/hotspot/", "/portal/"), "tasks": ("apps.hotspot.",), "default": True},
    {"key": "billing", "label": "Sales, resellers & payments", "icon": "bi-cash-stack",
     "desc": "Sales reports, reseller wallets and mobile-money gateways.",
     "urls": ("/billing/",), "tasks": ("apps.billing.",), "default": True,
     "keep_urls": ("/billing/webhook/",)},
    {"key": "printing", "label": "Print server", "icon": "bi-printer",
     "desc": "CUPS print server with PIN / voucher release, follow-me printing, costing, "
             "billing, department chargeback and deep analytics. Turning it on starts the print "
             "service at the next Apply.",
     "urls": ("/printing/", "/print/", "/api/v1/print/"), "tasks": ("apps.printing.",), "default": False,
     "service": True},
    {"key": "link", "label": "Phone app & secure tunnel", "icon": "bi-phone",
     "desc": "Manage and monitor the box from the EasyHotSpot app over a private WireGuard tunnel — at the "
             "office, over the internet, or through a relay when the box is behind carrier NAT. Also the "
             "installable web app at /m/.",
     "urls": ("/link/", "/m/", "/api/v1/m/"), "tasks": ("apps.link.",), "default": False, "service": True},
    {"key": "files", "label": "File server & chat", "icon": "bi-folder2-open",
     "desc": "A private file server on the box: folders, extra disks and network drives, encrypted storage, "
             "versions, share links, storage charts — and chat with full-quality file sharing and automatic phone "
             "backup in the EasyHotSpot app (through its private tunnel) or the web portal on the office network.",
     "urls": ("/files/", "/api/v1/files/", "/f/", "/fv/", "/pocket/", "/api/v1/pocket/"), "tasks": ("apps.files.", "apps.pocket.", "apps.chat.", "apps.meetings.", "apps.easysign.", "apps.office.", "apps.fvouchers.", "apps.shop.", "apps.flows."), "default": False},
    {"key": "cctv", "label": "CCTV & video recorder", "icon": "bi-camera-video",
     "desc": "A video recorder (NVR) for IP cameras of any brand (ONVIF, RTSP, Hikvision, Dahua, Reolink, Axis, "
             "Uniview, Tapo…): live view in the browser and the phone app, recording to the box's disk, USB / internal "
             "disks or a NAS / Windows share, motion and people / vehicle detection with colours, line crossing and "
             "loitering, night vision, privacy areas, arming with alarms (picture to Telegram / email / the app), "
             "timeline playback, search in plain words, floor plans, and an evidence studio with tamper-evident "
             "recordings. Turning it on starts the recorder at the next Apply.",
     "urls": ("/cctv/", "/api/v1/cctv/"), "tasks": ("apps.cctv.",), "default": False, "service": True},
    {"key": "iot", "label": "Sense: IoT, access & attendance", "icon": "bi-broadcast-pin",
     "desc": "The box hears your sensors and devices and acts on them: Zigbee (Zigbee2MQTT), Tasmota, Shelly, "
             "ESPHome, Tuya / Smart Life, Hikvision and Dahua door controllers and face terminals, ZKTeco "
             "fingerprint attendance machines, Modbus meters and any webhook. Doors, motion, smoke, water, panic "
             "buttons arm with the CCTV — and when one trips, the cameras that watch it come up live on every screen "
             "with pictures to Telegram. Drag-and-drop automations, time attendance with a photo for every punch and "
             "Wi-Fi clock-in. Turning it on starts the IoT service and the box's MQTT broker at the next Apply.",
     "urls": ("/iot/", "/api/v1/iot/", "/iclock/"), "tasks": ("apps.iot.",), "default": False, "service": True},
    {"key": "social", "label": "EHS Social & LBE wallets", "icon": "bi-diagram-3",
     "desc": "Join this box to the EHS Social network: a ledger shared by EasyHotSpot boxes, like a blockchain. "
             "Anonymous wallets with made-up nicknames, keys locked by each owner's password, LBE with one fixed "
             "supply and a fee per transaction paid to the box that records it. A copy altered on any box is "
             "rejected and fetched again.",
     "urls": ("/social/", "/api/v1/social/"), "tasks": ("apps.social.",), "default": False},
    {"key": "mikrotik", "label": "MikroTik controller", "icon": "bi-diagram-3",
     "desc": "Put the box next to MikroTik routers on the LAN: their hotspots log customers in with your "
             "vouchers (RADIUS), every session and sale is recorded here, and the routers' health is watched "
             "with one light API call a minute. Linked to TapTap, one connection carries both.",
     "urls": ("/mikrotik/",), "tasks": ("apps.mikrotik.",), "default": False, "service": True},
    {"key": "team", "label": "Boxes together — team, partners & tunnels", "icon": "bi-diagram-2",
     "desc": "Boxes that work together. A team: a main and a backup (or boxes that share the logins) with the same "
             "vouchers, so MikroTik logins go on when one box is down — and TapTap still sees one router. Partners: "
             "branches and partner businesses keep copies of each other's vouchers, so a code works at every site and a "
             "box that lost data takes back what is missing. Sites far apart meet through their own encrypted tunnels on "
             "the TapTap relay (or your own) — nothing to do with the phone app.",
     "urls": ("/team/", "/api/v1/team/"), "tasks": ("apps.team.",), "default": False, "service": True},
    {"key": "proxy", "label": "Proxy & cache", "icon": "bi-lightning-charge",
     "desc": "A web proxy and cache on the box: rules by site and category (block, slow down, always allow) for "
             "customers, plans or networks; secure sites seen by name and never decrypted; an update cache for "
             "Windows, Apple, Android and games so each update is downloaded once; an office proxy with sign-in; "
             "traffic per site and per customer, and what the cache saved you. Starts its service at the next Apply.",
     "urls": ("/proxy/",), "tasks": ("apps.proxy.",), "default": False, "service": True},
    {"key": "cdn", "label": "TapTap CDN", "icon": "bi-diagram-3",
     "desc": "Lend disk space and quiet hours to TapTap's content network and be paid each month for what the box "
             "delivers: apps, EasyHotSpot updates, partner videos and the big Windows, Android and Apple updates, kept "
             "encrypted, filled from the boxes nearby when the line is quiet, given to your customers at Wi-Fi speed "
             "and to other boxes. Starts its service at the next Apply.",
     "urls": ("/cdn/",), "tasks": ("apps.cdn.",), "default": False, "service": True},
    {"key": "panic", "label": "Community emergency (SOS)", "icon": "bi-broadcast",
     "desc": "A panic button for everyone on your Wi-Fi — also without a voucher: the emergency app (/sos/, from the "
             "login page) alerts every phone with the app, the EHS Talk app, the login page and the staff within "
             "seconds, with a siren, the place and who is coming to help. Voice notes go to every phone and are "
             "deleted from the box after 24 hours. Official alerts, safety checks, drills; no internet needed.",
     "urls": ("/sos/", "/panic/"), "tasks": ("apps.panic.",), "default": False,
     "always": ("apps.panic.tasks.purge",)},
    {"key": "talk", "label": "Calls & messaging (EHS Talk)", "icon": "bi-telephone",
     "desc": "A call server on the box: customers call and message each other, staff and desk phones for free on "
             "your Wi-Fi with the EHS Talk app or in the browser (voice notes, pictures, a support line); partner "
             "sites in Boxes together reach each other's numbers; an outside line (SIP trunk) for real phone numbers. "
             "Each plan says what its customers may do. Starts the call server (Asterisk) at the next Apply.",
     "urls": ("/talk/",), "tasks": ("apps.talk.",), "default": False, "service": True,
     "keep_urls": ()},
    {"key": "devices", "label": "Devices & topology", "icon": "bi-router",
     "desc": "Topology map, device inventory, discovery and config backups.",
     "urls": ("/devices/",), "tasks": ("apps.devices.",), "default": True},
    {"key": "monitoring", "label": "Monitoring & alerts", "icon": "bi-bell",
     "desc": "Graphs, live traffic and alert delivery.",
     "urls": ("/monitoring/", "/explore/"), "tasks": ("apps.monitoring.", "apps.explore."), "default": True},
    {"key": "notices", "label": "Notifications", "icon": "bi-bell-fill",
     "desc": "Who hears about what, and how: for each service of the box, the people, the level and the way — email, "
             "WhatsApp, text message. Tried again when the internet is down, quiet hours, and what was sent.",
     "urls": ("/notifications/",), "tasks": ("apps.notices.",), "default": True},
    {"key": "security", "label": "Shield (IDS / IPS)", "icon": "bi-shield-shaded",
     "desc": "Intrusion detection, quarantine, posture checks. Turning it off also stops the IDS engine "
             "at the next Apply; existing blocks still expire on time.",
     "urls": ("/security/",), "tasks": ("apps.security.",), "default": True, "service": True,
     "always": ("apps.security.tasks.expire_blocks", "apps.security.tasks.sync_blocks",
                "apps.security.tasks.geo_tick")},      # Shield off: the country blocks are taken away, on time
    {"key": "analytics", "label": "Traffic analytics", "icon": "bi-graph-up-arrow",
     "desc": "Charts, graphs and maps of the traffic: who uses what, which services, where it goes in the world, "
             "the busiest hours, and an animated threat map of where attacks come from. Counts this box's own "
             "traffic and the MikroTiks' Traffic Flow; works offline.",
     "urls": ("/analytics/",), "tasks": ("apps.analytics.",), "default": False},
    {"key": "ai", "label": "AI assistant", "icon": "bi-stars",
     "desc": "Ask the AI, missions, AI dashboards and approvals.",
     "urls": ("/ai/",), "tasks": ("apps.ai.",), "default": True},
    {"key": "ide", "label": "EasyCode, the editor", "icon": "bi-braces-asterisk",
     "desc": "A whole programming studio in the browser: editor, terminal, Git, live preview, and Easy, who writes code with you or builds it for you.",
     "urls": ("/ide/",), "tasks": ("apps.ide.",), "default": True},
    {"key": "agents", "label": "Easy's agents", "icon": "bi-robot",
     "desc": "Easy makes helpers out of himself: they find things out, build software together, or keep watch in the background, and tell you "
             "when it is done or something happens. While they watch, the AI sleeps.",
     "urls": ("/agents/",), "tasks": ("apps.agents.",), "default": True},
    {"key": "buddy", "label": "Easy, the furry friend", "icon": "bi-emoji-smile",
     "desc": "A soft little creature in the corner of every page: answers questions about the box at once, tells you what is new, talks with "
             "a moving mouth, and brings a newspaper about what you like. Wake him on his own page.",
     "urls": ("/buddy/", "/news/"), "tasks": ("apps.buddy.",), "default": True},
    {"key": "insight", "label": "Morning insight", "icon": "bi-sunrise",
     "desc": "Every morning, for whoever switches it on: weather, what people search and talk about, prices and news, turned into a few things "
             "to do for your own business. With a plan for each field of a farm.",
     "urls": ("/insight/",), "tasks": ("apps.insight.",), "default": True},
    {"key": "fleet", "label": "Vehicle fleet", "icon": "bi-truck",
     "desc": "Your vehicles on a live map, from the GPS trackers they carry or a phone in the car: trips, any day once more, places, alarms, "
             "drivers, fuel, service and costs. Trackers of most makers call in at one port of the box. It starts at the next Apply.",
     "urls": ("/fleet/", "/onroad/"), "tasks": ("apps.fleet.",), "default": False, "service": True},
    {"key": "taptap", "label": "TapTap Network", "icon": "bi-cloud-check",
     "desc": "Cloud management through TapTap and the RouterOS-compatible API.",
     "urls": ("/taptap/",), "tasks": ("apps.taptap.",), "default": True},
    {"key": "lab", "label": "Crowd & attack lab", "icon": "bi-people-fill",
     "desc": "Simulate hundreds of phones, attackers and infected devices against this box.",
     "urls": ("/lab/", "/api/v1/lab/"), "tasks": ("apps.lab.",), "default": True},
    {"key": "backup", "label": "Quick settings backup", "icon": "bi-cloud-arrow-up",
     "desc": "The simple one-file backup of the box's settings (download / upload a .ehsb file).",
     "urls": ("/backup/",), "tasks": ("apps.backup.",), "default": True},
    {"key": "vault", "label": "Backup & disaster recovery", "icon": "bi-safe2",
     "desc": "The office's backup server: this box and every computer, server and NAS of the office, backed up to "
             "USB / internal disks, a NAS or Windows share, an SFTP server or a partner EasyHotSpot box. Only new "
             "data is stored (deduplication), everything is sealed (AES-256) before it leaves, with schedules, "
             "keep rules, second copies, nightly checks, weekly restore drills and one-click recovery.",
     "urls": ("/vault/", "/api/v1/vault/"), "tasks": ("apps.vault.",), "default": True},
    {"key": "forge", "label": "Code & pipelines (Git + CI/CD)", "icon": "bi-git",
     "desc": "A private Git server with code review and pipelines that build, test and deploy on the box — plus the "
             "history of this box's own configuration: every Apply is a commit you can compare and roll back.",
     "urls": ("/forge/", "/api/v1/forge/", "/git/"), "tasks": ("apps.forge.",), "default": False},
    {"key": "codeintel", "label": "Code security", "icon": "bi-radar",
     "desc": "Reads the projects on the box after every push: follows what visitors send through the code, checks libraries, "
             "passwords and settings, tries the doors of your running apps, and explains what each program does. Grades, "
             "repairs as merge requests, alerts, and a PDF report. Needs Code & pipelines.",
     "urls": ("/codesec/",), "tasks": ("apps.codeintel.",), "default": True},
    {"key": "docker", "label": "Docker apps & build tools", "icon": "bi-boxes",
     "desc": "Run web servers and apps in Docker with one click (websites, WordPress, Ghost, Nextcloud, n8n, any image "
             "or your own repository), each with a name on the office network and, if you want, its own port on the "
             "internet. Pipelines build Android apps (Flutter, Gradle) and Windows programs (.NET, Electron, Go, Rust, "
             "C/C++ and installers) in tool images that update on their own, and a Windows PC can take Flutter and "
             "Visual Studio builds. A live monitor shows the server and every container.",
     "urls": ("/docker/", "/api/v1/docker/", "/gw/"), "tasks": ("apps.docker.",), "default": False},
    {"key": "vm", "label": "Virtual machines", "icon": "bi-pc-display",
     "desc": "Run whole computers inside the box: Linux in a minute, Windows, or any system from a disc. Their screens open "
             "in the browser; they get networks of their own (open to the office, internet only, or closed off) with ports to "
             "the internet; and there is always a way back: moments, backups that are started to prove them, a rescue system, "
             "and a bin. It can be switched on only where the processor, memory and disk allow it, and the hotspot always "
             "goes first.",
     "urls": ("/vm/",), "tasks": ("apps.vm.",), "default": False, "check": "apps.vm.services.host.blocker"},
    {"key": "updates", "label": "Automatic updates", "icon": "bi-cloud-arrow-down",
     "desc": "Checks the repository, downloads and installs updates in the maintenance window.",
     "urls": ("/system/updates/",), "tasks": ("apps.updates.",), "default": True},
    {"key": "firewall", "label": "Firewall pages", "icon": "bi-bricks",
     "desc": "Hides the firewall pages. The firewall itself always keeps protecting the box.",
     "urls": ("/firewall/", "/hotspot/macs/"), "tasks": (), "default": True, "core": True},
    {"key": "network", "label": "Network pages", "icon": "bi-diagram-3",
     "desc": "Hides the network pages. Routing, DHCP and WAN failover keep running.",
     "urls": ("/network/",), "tasks": (), "default": True, "core": True},
    {"key": "dnsfilter", "label": "DNS content filtering", "icon": "bi-shield-check",
     "desc": "Blocklists and safe search in the DNS resolver.",
     "urls": (), "tasks": (), "default": True},
]

BY_KEY = {m["key"]: m for m in MODULES}
KEYS = [(m["key"], m["label"]) for m in MODULES]
CACHE_KEY = "ehs:modules:enabled"


def module_for_path(path):
    """The module that owns a URL, or None (core pages are never switched off). Longest prefix wins,
    so /hotspot/macs/ belongs to the firewall pages, not the hotspot."""
    best, best_len = None, 0
    for m in MODULES:
        for p in m["urls"]:
            if path.startswith(p) and len(p) > best_len:
                best, best_len = m["key"], len(p)
    if best and any(path.startswith(k) for k in BY_KEY[best].get("keep_urls", ())):
        return None
    return best


def module_for_task(name):
    for m in MODULES:
        if name in m.get("always", ()):
            return None
        if any(name.startswith(p) for p in m["tasks"]):
            return m["key"]
    return None


def wanted_keys():
    """The modules the owner switched on — or, never switched, on by default (TapTap's word first, then the box's)."""
    from .models import Module
    try:
        rows = dict(Module.objects.values_list("key", "enabled"))
    except Exception:            # during migrate / before the table exists
        return {m["key"] for m in MODULES if m["default"]}
    out = set()
    for m in MODULES:
        if m["key"] in rows:
            on = rows[m["key"]]
        else:
            d = _default_on(m["key"])
            on = m["default"] if d is None else d
        if on:
            out.add(m["key"])
    return out


def _default_on(key):
    try:
        from apps.taptap.license import default_on
        return default_on(key)
    except Exception:
        return None


def licensed(key):
    """TapTap lets this box use it (no license from TapTap: everything, as before)."""
    try:
        from apps.taptap.license import allowed
        return allowed(key)
    except Exception:
        return True


def locked(key):
    """Why the module cannot run on this box ({label, why, price, trial, …}) — or None when it may."""
    try:
        from apps.taptap.license import entry
        e = entry(key)
    except Exception:
        return None
    return e if e is not None and not e["use"] else None


def enabled_keys(use_cache=True):
    """Switched on by the owner (or by default) and allowed by the box's license."""
    from django.core.cache import cache
    if use_cache:
        try:
            hit = cache.get(CACHE_KEY)
        except Exception:
            hit = None
        if hit is not None:
            return set(hit)
    keys = {k for k in wanted_keys() if k in BY_KEY and (BY_KEY[k].get("core") or licensed(k))}
    try:
        cache.set(CACHE_KEY, sorted(keys), 10)
    except Exception:
        pass
    return keys


def cannot(key):
    """Why this box can't run the module ("" when it can): asked before it is switched on, where the module has a check."""
    path = (BY_KEY.get(key) or {}).get("check")
    if not path:
        return ""
    from django.utils.module_loading import import_string
    return import_string(path)()


def is_enabled(key):
    return key in enabled_keys()


def invalidate():
    from django.core.cache import cache
    try:
        cache.delete(CACHE_KEY)
    except Exception:
        pass
