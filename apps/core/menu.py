"""Sidebar menu — modules can be switched off per appliance."""
MENU = [
    ("Overview", None, [
        ("Dashboard", "bi-speedometer2", "/", None),
        ("Live traffic", "bi-activity", "/monitoring/live/", "monitoring"),
        ("Easy's workbench", "bi-easel2", "/explore/", "monitoring"),
        ("Morning insight", "bi-sunrise", "/insight/", "insight"),
        ("Fleet", "bi-truck", "/fleet/", "fleet"),
    ]),
    ("Hotspot business", "hotspot", [
        ("Sessions", "bi-people", "/hotspot/sessions/", "hotspot"),
        ("Vouchers", "bi-ticket-perforated", "/hotspot/vouchers/", "hotspot"),
        ("Voucher guard", "bi-shield-lock", "/hotspot/guard/", "hotspot"),
        ("Plans", "bi-box-seam", "/hotspot/plans/", "hotspot"),
        ("Members", "bi-person-badge", "/hotspot/members/", "hotspot"),
        ("Family & sharing", "bi-people", "/hotspot/family/", "hotspot"),
        ("Portal designer", "bi-palette", "/hotspot/themes/", "hotspot"),
        ("Portal & voucher designs", "bi-window-stack", "/hotspot/designs/", "hotspot"),
        ("IP bindings", "bi-unlock", "/hotspot/bindings/", "hotspot"),
        ("Walled garden", "bi-signpost-split", "/hotspot/walled/", "hotspot"),
        ("Hotspot settings", "bi-sliders", "/hotspot/settings/", "hotspot"),
    ]),
    ("Money", "billing", [
        ("Sales", "bi-cash-stack", "/billing/sales/", "billing"),
        ("Resellers", "bi-shop", "/billing/resellers/", "billing"),
        ("Payments", "bi-phone", "/billing/payments/", "billing"),
        ("Payment gateways", "bi-credit-card-2-front", "/billing/gateways/", "billing"),
    ]),
    ("Network", "network", [
        ("Interfaces", "bi-ethernet", "/network/interfaces/", "network"),
        ("WAN & load balancing", "bi-diagram-3", "/network/wans/", "network"),
        ("Box address & DHCP/DNS", "bi-pin-map", "/network/address/", "network"),
        ("LAN / hotspot networks", "bi-hdd-network", "/network/networks/", "network"),
        ("Bridges & VLANs", "bi-bezier2", "/network/bridges/", "network"),
        ("DHCP leases", "bi-list-ol", "/network/leases/", "network"),
        ("Routes & WAN pins", "bi-signpost", "/network/routes/", "network"),
        ("DNS & filtering", "bi-shield-check", "/network/dns/", "network"),
        ("Doctor & tools", "bi-heart-pulse", "/network/diag/", "network"),
    ]),
    ("Traffic analytics", "analytics", [
        ("Overview", "bi-graph-up-arrow", "/analytics/", "analytics"),
        ("World map", "bi-globe-americas", "/analytics/map/", "analytics"),
        ("Threat map", "bi-radar", "/analytics/threats/", "analytics"),
        ("Explorer", "bi-funnel", "/analytics/explore/", "analytics"),
        ("Analytics settings", "bi-sliders", "/analytics/settings/", "analytics"),
    ]),
    ("Shield", "security", [
        ("Security overview", "bi-shield-shaded", "/security/", "security"),
        ("Advisor", "bi-lightbulb", "/security/advisor/", "security"),
        ("Threat reports", "bi-file-earmark-text", "/security/reports/", "security"),
        ("Honeypot", "bi-bug", "/security/honeypot/", "security"),
        ("Malware protection", "bi-virus", "/security/malware/", "security"),
        ("Security log", "bi-journal-text", "/security/events/", "security"),
        ("Incidents", "bi-fire", "/security/incidents/", "security"),
        ("Blocked & quarantined", "bi-slash-circle", "/security/blocked/", "security"),
        ("Country blocking", "bi-globe-europe-africa", "/security/countries/", "security"),
        ("Posture & fixes", "bi-clipboard-check", "/security/posture/", "security"),
        ("IDS / IPS engine", "bi-cpu", "/security/ids/", "security"),
        ("Notices to users", "bi-megaphone", "/security/notices/", "security"),
        ("Shield settings", "bi-sliders", "/security/settings/", "security"),
    ]),
    ("AI assistant", "ai", [
        ("Ask your box", "bi-search-heart", "/ai/ask/", "ai"),
        ("Document assistant", "bi-file-earmark-richtext", "/ai/docs/", "ai"),
        ("Ask the AI", "bi-stars", "/ai/", "ai"),
        ("Agents", "bi-robot", "/agents/", "agents"),
        ("Missions", "bi-rocket-takeoff", "/ai/missions/", "ai"),
        ("Skills & tools", "bi-mortarboard", "/ai/skills/", "ai"),
        ("AI dashboards", "bi-grid-1x2", "/ai/dashboards/", "ai"),
        ("Approvals", "bi-check2-square", "/ai/approvals/", "ai"),
        ("AI team", "bi-people", "/ai/team/", "ai"),
        ("The door: which AI", "bi-door-open", "/ai/way/", "ai"),
        ("Local AI engine", "bi-cpu", "/ai/local/", "ai"),
        ("AI settings", "bi-key", "/ai/settings/", "ai"),
    ]),
    ("Firewall", "firewall", [
        ("Firewall rules", "bi-bricks", "/firewall/rules/", "firewall"),
        ("Rule packs", "bi-boxes", "/firewall/packs/", "firewall"),
        ("Port forwards", "bi-box-arrow-in-right", "/firewall/forwards/", "firewall"),
        ("Address lists", "bi-card-list", "/firewall/lists/", "firewall"),
        ("MAC bypass / block", "bi-upc-scan", "/hotspot/macs/", "firewall"),
        ("Protection", "bi-shield-lock", "/firewall/settings/", "firewall"),
        ("Ruleset viewer", "bi-code-square", "/firewall/ruleset/", "firewall"),
    ]),
    ("Infrastructure", "devices", [
        ("Topology map", "bi-share", "/devices/topology/", "devices"),
        ("Site map", "bi-geo-alt", "/devices/map/", "devices"),
        ("Devices", "bi-router", "/devices/", "devices"),
        ("Discovery", "bi-radar", "/devices/discover/", "devices"),
        ("TP-Link fleet", "bi-wifi", "/devices/tplink/", "devices"),
        ("Config backups", "bi-file-earmark-code", "/devices/backups/", "devices"),
        ("Sites", "bi-buildings", "/devices/sites/", "devices"),
    ]),
    ("MikroTik controller", "mikrotik", [
        ("MikroTik routers", "bi-diagram-3", "/mikrotik/", "mikrotik"),
        ("RADIUS log", "bi-journal-text", "/mikrotik/log/", "mikrotik"),
        ("Starter configuration", "bi-file-earmark-code", "/mikrotik/starter/", "mikrotik"),
    ]),
    ("Boxes together", "team", [
        ("Team", "bi-hdd-network", "/team/", "team"),
        ("Web apps on the team", "bi-arrows-move", "/team/apps/", "team"),
        ("Partners & branches", "bi-buildings", "/team/partners/", "team"),
        ("Pair & invite", "bi-link-45deg", "/team/pair/", "team"),
        ("Tunnels & relay", "bi-shield-lock", "/team/tunnels/", "team"),
        ("Team settings", "bi-sliders", "/team/settings/", "team"),
    ]),
    ("Proxy & cache", "proxy", [
        ("Proxy overview", "bi-lightning-charge", "/proxy/", "proxy"),
        ("Proxy rules", "bi-funnel", "/proxy/rules/", "proxy"),
        ("Sites & usage", "bi-globe2", "/proxy/sites/", "proxy"),
        ("Cache & savings", "bi-hdd-stack", "/proxy/cache/", "proxy"),
        ("Proxy live log", "bi-activity", "/proxy/log/", "proxy"),
        ("Proxy settings", "bi-sliders", "/proxy/settings/", "proxy"),
    ]),
    ("Calls & messaging", "talk", [
        ("Calls overview", "bi-telephone", "/talk/", "talk"),
        ("Numbers & people", "bi-person-lines-fill", "/talk/people/", "talk"),
        ("Desk phones", "bi-telephone-inbound", "/talk/phones/", "talk"),
        ("Support inbox", "bi-headset", "/talk/support/", "talk"),
        ("Call log", "bi-journal-text", "/talk/calls/", "talk"),
        ("Partner sites", "bi-buildings", "/talk/sites/", "talk"),
        ("Outside line", "bi-telephone-outbound", "/talk/trunk/", "talk"),
        ("Talk settings", "bi-sliders", "/talk/settings/", "talk"),
    ]),
    ("Community emergency", "panic", [
        ("Emergency board", "bi-broadcast", "/panic/", "panic"),
        ("Phones & responders", "bi-phone-vibrate", "/panic/phones/", "panic"),
        ("Emergency settings", "bi-sliders", "/panic/settings/", "panic"),
    ]),
    ("TapTap Network", "taptap", [
        ("Connect to TapTap", "bi-cloud-check", "/taptap/", "taptap"),
        ("TapTap CDN", "bi-diagram-3", "/cdn/", "cdn"),
    ]),
    ("Printing", "printing", [
        ("Print overview", "bi-printer", "/printing/", "printing"),
        ("Print queue", "bi-hourglass-split", "/printing/jobs/", "printing"),
        ("Printers", "bi-printer-fill", "/printing/printers/", "printing"),
        ("Offices & departments", "bi-building", "/printing/departments/", "printing"),
        ("Computers", "bi-pc-display", "/printing/computers/", "printing"),
        ("Print users", "bi-person-vcard", "/printing/users/", "printing"),
        ("Print vouchers", "bi-ticket", "/printing/vouchers/", "printing"),
        ("Print near you", "bi-geo-alt", "/printing/market/", "printing"),
        ("Analytics & costing", "bi-graph-up-arrow", "/printing/analytics/", "printing"),
        ("Statements", "bi-receipt", "/printing/statements/", "printing"),
        ("Install printers", "bi-download", "/printing/install/", "printing"),
        ("Print settings", "bi-sliders", "/printing/settings/", "printing"),
    ]),
    ("File server", "files", [
        ("Files", "bi-folder2-open", "/files/", "files"),
        ("Chat", "bi-chat-dots", "/files/chat/", "files"),
        ("Workflows", "bi-signpost-split", "/files/flows/", "files"),
        ("EasySign", "bi-pen", "/files/sign/", "files"),
        ("Flows & signatures", "bi-speedometer2", "/files/flows/board/", "files"),
        ("Office", "bi-file-earmark-richtext", "/files/office/", "files"),
        ("Studio", "bi-palette2", "/files/office/studio/", "files"),
        ("QR codes", "bi-qr-code", "/files/qr/", "files"),
        ("File vouchers", "bi-ticket-detailed", "/files/vouchers/", "files"),
        ("File tools", "bi-tools", "/files/tools/", "files"),
        ("PDF tools", "bi-file-earmark-pdf", "/files/pdf/", "files"),
        ("Kura and Hanns", "bi-broadcast-pin", "/files/knock/", "files"),
        ("Planner", "bi-kanban", "/files/planner/", "files"),
        ("Meeting Notes", "bi-journal-text", "/files/meetings/", "files"),
        ("Forms", "bi-ui-checks", "/files/forms/", "files"),
        ("Shop till", "bi-upc-scan", "/files/shop/till/", "files"),
        ("Shop & stock", "bi-shop", "/files/shop/", "files"),
        ("Business", "bi-briefcase", "/files/business/", "files"),
        ("My payslips", "bi-person-badge", "/files/business/me/", "files"),
        ("Storage insights", "bi-pie-chart", "/files/insights/", "files"),
        ("Drives", "bi-device-hdd", "/files/drives/", "files"),
        ("People & teams", "bi-people", "/files/people/", "files"),
        ("Apps for your phone", "bi-phone", "/pocket/", "files"),
        ("File server rooms", "bi-toggles", "/files/rooms/", "files"),
        ("File server settings", "bi-sliders", "/files/settings/", "files"),
    ]),
    ("CCTV", "cctv", [
        ("Live view", "bi-camera-video", "/cctv/", "cctv"),
        ("Playback", "bi-collection-play", "/cctv/playback/", "cctv"),
        ("Events & search", "bi-search", "/cctv/events/", "cctv"),
        ("Floor plans", "bi-map", "/cctv/plans/", "cctv"),
        ("Evidence studio", "bi-film", "/cctv/studio/", "cctv"),
        ("Arming & alerts", "bi-shield-exclamation", "/cctv/alarms/", "cctv"),
        ("Cameras", "bi-webcam", "/cctv/cameras/", "cctv"),
        ("Recording storage", "bi-device-hdd", "/cctv/storage/", "cctv"),
        ("CCTV settings", "bi-sliders", "/cctv/settings/", "cctv"),
    ]),
    ("Sense: IoT & access", "iot", [
        ("Security desk", "bi-display", "/iot/desk/", "iot"),
        ("Incidents", "bi-exclamation-triangle", "/iot/incidents/", "iot"),
        ("Devices & sensors", "bi-broadcast-pin", "/iot/devices/", "iot"),
        ("Automations", "bi-diagram-2", "/iot/automations/", "iot"),
        ("Attendance", "bi-fingerprint", "/iot/attendance/", "iot"),
        ("People & shifts", "bi-person-badge", "/iot/people/", "iot"),
        ("Gateways", "bi-hdd-network", "/iot/gateways/", "iot"),
        ("Sense settings", "bi-sliders", "/iot/settings/", "iot"),
        ("Device Lab (simulators)", "bi-joystick", "/iot/lab/", "iot"),
    ]),
    ("Backup & recovery", "vault", [
        ("Overview", "bi-safe2", "/vault/", "vault"),
        ("Backup jobs", "bi-calendar2-check", "/vault/jobs/", "vault"),
        ("Snapshots & restore", "bi-clock-history", "/vault/restore/", "vault"),
        ("Computers & servers", "bi-pc-display", "/vault/computers/", "vault"),
        ("Destinations & copies", "bi-device-hdd", "/vault/destinations/", "vault"),
        ("Partner boxes", "bi-building-lock", "/vault/partner/", "vault"),
        ("Backup settings", "bi-sliders", "/vault/settings/", "vault"),
    ]),
    ("Code & pipelines", "forge", [
        ("Repositories", "bi-git", "/forge/", "forge"),
        ("EasyCode editor", "bi-braces-asterisk", "/ide/", "ide"),
        ("Code security", "bi-radar", "/codesec/", "codeintel"),
        ("Pipelines", "bi-play-circle", "/forge/pipelines/", "forge"),
        ("Connect & editors", "bi-plug", "/forge/connect/", "forge"),
        ("Box configuration history", "bi-clock-history", "/forge/config/", "forge"),
        ("Runner & secrets", "bi-key", "/forge/settings/", "forge"),
    ]),
    ("Docker apps & tools", "docker", [
        ("Server monitor", "bi-speedometer", "/docker/", "docker"),
        ("Web apps", "bi-window-stack", "/docker/apps/", "docker"),
        ("API & access", "bi-key", "/docker/access/", "docker"),
        ("Build tools", "bi-tools", "/docker/tools/", "docker"),
        ("Windows build PCs", "bi-windows", "/docker/helpers/", "docker"),
        ("Containers & images", "bi-boxes", "/docker/containers/", "docker"),
        ("Docker engine", "bi-gear-wide-connected", "/docker/engine/", "docker"),
    ]),
    ("Virtual machines", "vm", [
        ("Machines", "bi-pc-display", "/vm/", "vm"),
        ("Systems & discs", "bi-disc", "/vm/media/", "vm"),
        ("Their networks", "bi-diagram-2", "/vm/networks/", "vm"),
        ("Backups & bin", "bi-safe2", "/vm/backups/", "vm"),
        ("Machine settings", "bi-sliders", "/vm/settings/", "vm"),
    ]),
    ("EHS Social", "social", [
        ("Wallet", "bi-wallet2", "/social/", "social"),
        ("Network & ledger", "bi-diagram-3", "/social/network/", "social"),
    ]),
    ("Lab", "lab", [
        ("Crowd & attack lab", "bi-people-fill", "/lab/", "lab"),
    ]),
    ("System", None, [
        ("Monitoring & alerts", "bi-bell", "/monitoring/", "monitoring"),
        ("Notifications", "bi-bell-fill", "/notifications/", "notices"),
        ("Box health", "bi-heart-pulse", "/system/health/", None),
        ("Clean-up", "bi-stars", "/system/cleanup/", None),
        ("Resources", "bi-sliders", "/system/resources/", None),
        ("Self-healing", "bi-bandaid", "/system/healing/", None),
        ("Quick settings backup", "bi-cloud-arrow-up", "/backup/", "backup"),
        ("Updates", "bi-cloud-arrow-down", "/system/updates/", "updates"),
        ("Phone app & tunnel", "bi-phone", "/link/", "link"),
        ("Open from anywhere", "bi-door-open", "/system/outside/", None),
        ("Apply history", "bi-clock-history", "/system/applies/", None),
        ("Users & roles", "bi-person-gear", "/system/users/", None),
        ("Terminal", "bi-terminal", "/system/terminal/", None),
        ("Box console & lock", "bi-shield-lock", "/system/console/", None),
        ("Modules", "bi-toggles", "/system/modules/", None),
        ("Settings", "bi-gear", "/system/settings/", None),
        ("Easy, your furry friend", "bi-emoji-smile", "/buddy/", "buddy"),
        ("Email", "bi-envelope-at", "/system/email/", None),
        ("WhatsApp", "bi-whatsapp", "/system/whatsapp/", None),
        ("Text messages", "bi-chat-dots", "/system/sms/", None),
        ("Audit log", "bi-journal-text", "/system/audit/", None),
        ("Error log", "bi-bug", "/system/errors/", None),
        ("Help & manual", "bi-book", "/help/", None),
        ("Ask TapTap support", "bi-headset", "/help/support/", None),
    ]),
]

FILES_USER = ("/insight/", "/fleet/", "/pocket/", "/files/", "/files/chat/", "/files/flows/", "/files/sign/", "/files/office/", "/files/office/studio/", "/files/qr/", "/files/tools/", "/files/pdf/", "/files/planner/",
              "/files/meetings/", "/files/forms/", "/files/knock/", "/files/shop/till/", "/files/shop/", "/files/business/", "/files/business/me/", "/files/insights/")
CCTV_WATCH = ("/cctv/", "/cctv/playback/", "/cctv/events/", "/cctv/plans/", "/cctv/studio/", "/cctv/alarms/",
              "/iot/desk/", "/iot/incidents/")
CCTV_ADMIN = ("/cctv/cameras/", "/cctv/storage/", "/cctv/settings/")
IOT_ADMIN = ("/iot/gateways/", "/iot/settings/", "/iot/automations/", "/iot/lab/")


def _rooms(user):
    """Pages of the file server this person cannot open: rooms switched off, and the shop for who does not work in it."""
    try:
        from apps.files import parts
        from apps.shop.who import can_manage, can_sell
        shut = parts.closed_urls(user)
        if user is not None and not can_manage(user):
            shut += ("/files/shop/", "/files/shop/till/") if not can_sell(user) else ("=/files/shop/",)
        from apps.files.access import is_admin
        if user is not None and not is_admin(user):
            shut += ("=/files/flows/board/",)
        return shut
    except Exception:                                    # noqa: BLE001 - during migrate: the pages check it themselves
        return ()


def build_menu(enabled, role, user=None):
    out, shut = [], _rooms(user) if "files" in enabled else ()
    for title, mod, items in MENU:
        if mod and mod not in enabled:
            continue
        visible = [i for i in items if not i[3] or i[3] in enabled]
        if mod == "files":
            visible = [i for i in visible if not i[2].startswith(shut or ("?",)) and "=" + i[2] not in shut]
            if role == "viewer":
                visible = [i for i in visible if i[2] != "/files/rooms/"]
        if role == "operator":
            visible = [i for i in visible if i[2].startswith(("/hotspot/", "/billing/sales", "/billing/resellers"))
                       or i[2] in ("/", "/files/vouchers/", "/monitoring/live/", "/help/", "/help/support/") + FILES_USER]
        elif role == "files":                     # file server people: their files, chat and the manual
            visible = [i for i in visible if i[2] in FILES_USER + ("/help/", "/help/support/")]
        elif role == "cctv":                      # guards / CCTV operators: the cameras, alarms and the manual
            visible = [i for i in visible if i[2] in CCTV_WATCH + ("/help/", "/help/support/")]
        elif role == "dev":                       # developers: repositories and pipelines, and the manual
            visible = [i for i in visible if i[2] in ("/forge/", "/ide/", "/codesec/", "/forge/pipelines/", "/help/", "/help/support/")]
        elif role == "viewer":
            visible = [i for i in visible if i[2] not in CCTV_ADMIN + IOT_ADMIN]
        if visible:
            out.append({"title": title, "items": [{"label": i[0], "icon": i[1], "url": i[2]} for i in visible]})
    return out
