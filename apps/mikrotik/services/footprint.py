"""What the box put on a router — every rule, list, entry and script, explained.

The box writes on a MikroTik from many places (connect, Shield, Router Doctor, DHCP watch, line sharing, the login
page, safe changes, voucher copies …). Each carries a comment the box recognises ("EasyHotSpot …", "EHS …") or an
"ehs-" name. This module reads them all back in one go and says, for each:

  what      what it does on the router, in plain words
  why       why the box needs it
  risk      what it can break, with the real cases it broke (TapTap K, 18 Dec 2026)
  symptoms  which complaints it can cause (no login page, disconnects, slow, blocked, vouchers, addresses …)
  tip       what to check or try first
  returns   whether the box will put it back by itself, and how to stop that

and what the router counted on it (firewall packets: "dropped 2,301 since you last looked"). From the page an admin
can disable, enable or remove any of it, or *try without it* for some minutes: the router switches it back on by
itself (a background job on the router) and the box makes sure of it too, so a test never becomes an outage.
TapTap's own items are shown too — not the box's to change, but the other manager on the same router.
"""
import logging
import re
import time

from . import routeros

log = logging.getLogger("ehs.mikrotik")

OURS = ("EasyHotSpot", "EHS")
TRIAL_JOB = "ehs-try"

# API menu → (RouterOS terminal menu, can be disabled)
MENUS = {
    "/ip/firewall/raw": ("/ip firewall raw", True),
    "/ip/firewall/filter": ("/ip firewall filter", True),
    "/ip/firewall/mangle": ("/ip firewall mangle", True),
    "/ip/firewall/nat": ("/ip firewall nat", True),
    "/ip/firewall/address-list": ("/ip firewall address-list", True),
    "/ip/route": ("/ip route", True),
    "/routing/table": ("/routing table", True),
    "/ip/hotspot/walled-garden": ("/ip hotspot walled-garden", True),
    "/ip/hotspot/walled-garden/ip": ("/ip hotspot walled-garden ip", True),
    "/ip/dns/static": ("/ip dns static", True),
    "/radius": ("/radius", True),
    "/system/script": ("/system script", False),
    "/system/scheduler": ("/system scheduler", True),
    "/tool/netwatch": ("/tool netwatch", True),
    "/ip/dhcp-server/alert": ("/ip dhcp-server alert", True),
    "/interface/bridge/filter": ("/interface bridge filter", True),
    "/ip/dhcp-relay": ("/ip dhcp-relay", True),
    "/ip/traffic-flow/target": ("/ip traffic-flow target", True),
    "/interface/list/member": ("/interface list member", True),
    "/ip/address": ("/ip address", True),
    "/ip/dhcp-client": ("/ip dhcp-client", True),
    "/ip/dhcp-server/network": ("/ip dhcp-server network", False),
    "/ip/dhcp-server/option": ("/ip dhcp-server option", False),
    "/queue/simple": ("/queue simple", True),
    "/interface/bridge": ("/interface bridge", True),
    "/user": ("/user", True),
    "/ip/hotspot/user": ("/ip hotspot user", True),
    "/ip/hotspot/profile": ("/ip hotspot profile", False),
}
# big tables read with only the fields needed — .id included: without it the API leaves the id out, and nothing
# could be removed (TapTap K: "sequence item 0: expected str instance, NoneType found")
BIG = {"/ip/hotspot/user": ".id,name,comment,disabled",
       "/ip/firewall/address-list": ".id,list,address,comment,disabled,timeout,dynamic"}

FAMILIES = [
    ("login", "Logins (RADIUS) and the box's access", "bi-key",
     "How the router asks the box whether a voucher may log in, and how the box gets in to manage the router."),
    ("portal", "The login page", "bi-window", "What makes the login page appear, load and stay — the walled garden, "
     "the login name, phones' connection tests."),
    ("shield", "Protection (Shield)", "bi-shield-lock", "The firewall pack at the top of the router's firewall: "
     "attacks dropped before they cost CPU, the router closed to the internet, worms kept in."),
    ("lists", "Block lists", "bi-slash-circle", "The addresses those rules drop. Anything wrong here is cut off "
     "completely — customers or websites."),
    ("doctor", "Router Doctor's fixes", "bi-heart-pulse", "Rules Router Doctor added to cure a fault it found."),
    ("dhcp", "Addresses (DHCP)", "bi-diagram-2", "DHCP watch, and the relay when the box hands out the addresses."),
    ("balance", "Line sharing", "bi-signpost-split", "Customers spread over several internet lines, with failover."),
    ("secure", "Security check fixes", "bi-shield-check", "Fixes made from the router's Security check."),
    ("config", "Set up from the box", "bi-sliders", "Ports, networks, internet and forwards made on Configure."),
    ("flow", "Traffic Flow and routes", "bi-activity", "Traffic reports to the box; routes added from the box."),
    ("vouchers", "Voucher copies", "bi-ticket-perforated", "The box's codes copied onto the router."),
    ("changes", "Safe changes", "bi-clock-history", "Scripts that make a change and put the old configuration back "
     "unless the box confirms it worked."),
    ("other", "Other things the box put here", "bi-box", "Marked as the box's, without a fuller description."),
    ("taptap", "TapTap's own (not the box's)", "bi-cloud", "The other manager on this router. Shown so you see both; "
     "the box doesn't change them."),
]
FAM = {k: (t, i, d) for k, t, i, d in FAMILIES}
SYMPTOMS = {
    "captive": "No login page, or it flashes and goes",
    "disconnect": "Customers disconnected / logged out",
    "slow": "Slow, pages half-load",
    "blocked": "Some customers or websites get nothing",
    "login": "Vouchers refused",
    "address": "No or wrong address",
    "manage": "The box or you can't get into the router",
    "taptap": "TapTap can't reach the box or router",
}

BACK_SHIELD = "Only when protection is applied again (Protection › Update). Protection › Remove takes the whole pack away."
BACK_DOCTOR = ("Yes: Router Doctor's 10-minute check puts it back while the router's self-healing may act by itself. "
               "To keep it away: System › Self-healing › Routers › this router: Ask me, or the router on Watch only.")
BACK_CONNECT = "Yes, at the next Connect / Repair of this router from the box."
BACK_NO = "No — the box doesn't put it back by itself."

# (family, comment pattern, title, what, why, risk, symptoms, tip, returns, keep)
#   keep: removing it is likely to break something (the page asks twice)
C = []


def rule(fam, pat, title, what, why, risk, symptoms=(), tip="", returns=BACK_NO, keep=False, menus=None):
    C.append({"family": fam, "re": re.compile(pat, re.I), "title": title, "what": what, "why": why, "risk": risk,
              "symptoms": list(symptoms), "tip": tip, "returns": returns, "keep": keep, "menus": menus})


# ---------------------------------------------------------------- Shield
rule("shield", r"^EHS Shield: this box is never dropped", "The box is never dropped",
     "The first rule of the router's raw table: packets from the box pass before any drop list is looked at.",
     "A box that retried a login a few times ended up on a drop list and was cut off from its router for a day.",
     "None. Removing it can lock the box out of the router the next time a list catches it.", ["manage"],
     "Keep it.", BACK_SHIELD, keep=True)
rule("shield", r"^EHS Shield: drop blocked attackers", "Drop everything from the shared blocklist",
     "Every packet from an address on ehs-blocked is dropped before connection tracking — the cheapest drop there is.",
     "An attacker caught by the box or by any router is stopped at every router within a minute.",
     "If a customer or a big service lands on ehs-blocked, it gets nothing at all while everything else works. "
     "On TapTap K (18 Dec 2026) 172.16.x customers, Google, Apple, Quad9 and TapTap's own server were on it.",
     ["blocked", "taptap"], "Look at Block lists › ehs-blocked below; the counter going up while people complain "
     "points here. Unblock one address on the Protection tab (it comes off the box's list too).", BACK_SHIELD)
rule("shield", r"^EHS Shield: drop port scanners", "Drop port scanners (ehs-scanners)",
     "Drops addresses the router caught scanning its ports from the internet, for a day.",
     "Scanners look for open Winbox/API/SSH to break in.",
     "Only the internet side is watched; if the internet side is set wrong (a hotspot bridge), customers get caught.",
     ["blocked"], "Check Protection › Internet side.", BACK_SHIELD)
rule("shield", r"^EHS Shield: drop password guessers", "Drop password guessers (ehs-bruteforce)",
     "Drops addresses that tried to log in to the router 4 times within minutes, for a day.",
     "Stops password guessing on SSH, Winbox, Telnet, FTP.",
     "You yourself, mistyping from outside 4 times, are locked out for a day from that address.", ["manage"],
     "Unblock your address on the Protection tab.", BACK_SHIELD)
rule("shield", r"^EHS Shield: drop known attacker networks", "Drop known attacker networks (Spamhaus DROP)",
     "Drops traffic from networks on the Spamhaus DROP list, refreshed daily.",
     "Those networks are hijacked or run by criminals.", "Very rare false positives on a whole network.", ["blocked"],
     returns=BACK_SHIELD)
rule("shield", r"^EHS Shield: this box manages the router", "The box may always manage the router",
     "Accepts the box's packets to the router before anything else in the input chain.",
     "Nothing below can cut the box off from the router.", "None. Removing it can cut the box off.", ["manage"],
     "Keep it.", BACK_SHIELD, keep=True)
rule("shield", r"^EHS Shield: accept established", "Replies are let through",
     "Packets belonging to connections already allowed pass at once.", "Fast path for normal traffic.",
     "None.", returns=BACK_SHIELD)
rule("shield", r"^EHS Shield: drop invalid", "Broken packets dropped",
     "Packets that belong to no known connection are dropped.", "Spoofed and broken traffic.",
     "With two internet lines and no proper connection marks, real replies can look 'invalid': some connections "
     "hang or are slow.", ["slow"], "If slow only with line sharing, test without it.", BACK_SHIELD)
rule("shield", r"^EHS Shield: detect port scans", "Port-scan detector",
     "Puts an internet address that tries many ports quickly on ehs-scanners.", "Early warning of an attack.",
     "Watches only the internet side; a wrong internet side lists customers.", ["blocked"],
     "Check Protection › Internet side.", BACK_SHIELD)
rule("shield", r"^EHS Shield: password guessing", "Password-guessing counter",
     "Counts quick login tries on SSH/Winbox/Telnet/FTP from the internet (ehs-bf1 → bf2 → bf3 → ehs-bruteforce).",
     "Four quick tries = a guesser.", "You can lock yourself out from outside by mistyping.", ["manage"],
     returns=BACK_SHIELD)
rule("shield", r"^EHS Shield: SYN flood", "SYN-flood limit",
     "New connections to the router itself above the limit per second are dropped.", "Stops floods to the router.",
     "On a very busy router a low limit drops real new connections to the router (DNS over TCP, Winbox).",
     ["slow", "manage"], "Raise the rate on the Protection tab.", BACK_SHIELD)
rule("shield", r"^EHS Shield: ping", "Ping-flood limit", "More than 50 pings a second to the router are dropped.",
     "Stops ping floods.", "Fast monitoring pings can be dropped.", returns=BACK_SHIELD)
rule("shield", r"^EHS Shield: router services closed", "The router closed to the internet",
     "Winbox, SSH, API, web, DNS, SNMP from the internet side are dropped.",
     "Stops takeovers and the router being used for DNS amplification attacks.",
     "From outside you reach the router only through TapTap or the box. A wrong internet side can close them "
     "from your own network.", ["manage"], "Check Protection › Internet side.", BACK_SHIELD)
rule("shield", r"^EHS Shield: max \d+ connections per device", "A connection limit per device",
     "A device with more open connections than the limit gets no new ones.",
     "One infected phone can't fill the router's connection table.",
     "Heavy users (game consoles, torrents, a PC with many tabs) hit it: pages half-load, apps time out.",
     ["slow"], "Raise it on the Protection tab for busy sites (0 = no limit).", BACK_SHIELD)
rule("shield", r"^EHS Shield: no (Windows file sharing|NetBIOS)", "Worms kept in",
     "Windows file sharing and NetBIOS from customers to the internet are dropped.",
     "That is how worms spread; nobody needs it over the internet.", "None in practice.", returns=BACK_SHIELD)
rule("shield", r"^EHS Shield: SYN flood: allowed|^EHS Shield", "Part of the protection pack",
     "One rule of the EHS Shield pack.", "See the Protection tab.", "See the Protection tab.", returns=BACK_SHIELD)

# ---------------------------------------------------------------- Router Doctor
rule("doctor", r"^EHS doctor: customers before login stay with the hotspot", "Customers before login stay with the hotspot",
     "One mangle rule on top: phones that haven't logged in are left to the hotspot, so line sharing can't catch them.",
     "Without it, line sharing sent not-logged-in phones out to Starlink: the login page flashed and vanished and "
     "phones dropped the Wi-Fi (TapTap K, fix 13).",
     "None. Removing it brings the flashing login page back if line sharing rules exist.", ["captive", "disconnect"],
     "Keep it while any line-sharing rules are on the router.", BACK_DOCTOR, keep=True)
rule("doctor", r"^EHS doctor: internet for the customers", "Internet for the customers (NAT)",
     "Masquerade out of an internet port that had none.", "Without NAT, customers' traffic leaves with private "
     "addresses and never comes back.", "Double NAT is harmless here; a wrong port would do nothing.", ["slow"],
     returns=BACK_DOCTOR)
rule("doctor", r"^EHS doctor: MSS clamp", "MSS clamp", "TCP packet size adjusted to the line's path.",
     "On PPPoE lines big packets get lost: some sites never finish loading.", "None.", ["slow"], returns=BACK_DOCTOR)
rule("doctor", r"^EHS doctor", "Router Doctor fix", "Added by Router Doctor to cure a fault it found.",
     "See the router's Router Doctor page: what it changed and why.", "See Router Doctor.", returns=BACK_DOCTOR)

# ---------------------------------------------------------------- login page
rule("portal", r"^EasyHotSpot: phone connection test", "Phones' 'is there internet?' tests held back",
     "Walled-garden deny rules on top for the addresses phones test (Apple, Google, Microsoft …).",
     "A phone opens the login page by itself only if its test meets the login page; if the test got through, "
     "the phone thinks it's online and never shows it.",
     "None. Removing them: phones join, say 'connected' and never show the login page.", ["captive"],
     returns="Yes, while the router's portal is checked by the box (Router Doctor / portal check).", keep=True)
rule("portal", r"^EasyHotSpot: login page opens by itself", "Private DNS refused before login",
     "DNS over TLS/QUIC (port 853) refused at once for phones that haven't logged in.",
     "Android with private DNS otherwise waits and says 'no internet' instead of showing the login page.",
     "None for logged-in customers (the rule only matches before login).", ["captive"],
     returns="Yes, with the portal check.")
rule("portal", r"^EasyHotSpot portal: the box", "The box's portal reachable before login",
     "The box's address in the walled garden.", "Phones load the box's login page and its pictures before they pay.",
     "If the box is off or moved, the login page from the box is blank — the router's own page needs no entry.",
     ["captive"], "If the router runs on its own, this entry is harmless.", BACK_CONNECT)
rule("portal", r"^EasyHotSpot portal: TapTap page needs", "A site the TapTap login page needs before login",
     "One host allowed before login (fonts, payment, TapTap's page).", "Without it the TapTap login page breaks.",
     "Each host here is free internet before login; a wide one (*.google.com) lets people browse for free.",
     ["captive"], returns="Yes, when the portal is pushed again.")
rule("portal", r"^EasyHotSpot: login addresses|^EasyHotSpot: a login address", "Login addresses before login",
     "The box and the pages behind login names are reachable before login.", "So login names (login.wifi …) work.",
     "Free access to those addresses only.", ["captive"], returns="Yes, with the portal check.")
rule("portal", r"^EasyHotSpot: the hotspot's customers reach the login page", "The hotspot counts as LAN",
     "The hotspot bridge in the LAN interface list.",
     "The default firewall drops everything to the router from non-LAN ports — including the login page.",
     "None.", ["captive"], returns="Yes, with the portal check.", keep=True)
rule("portal", r"^EasyHotSpot box$", "The login name points to the box",
     "A static DNS name (or walled-garden entry) for the box.",
     "Customers type or are sent to a name (login.wifi) that should answer with the box's page.",
     "When the box is down or the router runs on its own, the name points to a dead box: "
     "'login.wifi's IP address could not be found' (TapTap K, problem 1).",
     ["captive"], "Remove it while the router runs on its own.", BACK_CONNECT, menus=("/ip/dns/static",))
rule("portal", r"^EasyHotSpot box", "The box reachable before login",
     "The box's address in the walled garden.", "Phones reach the box's login page before they pay.",
     "Harmless when the box is gone; removing it blanks the box's login page.", ["captive"], returns=BACK_CONNECT)

# ---------------------------------------------------------------- logins, access
rule("login", r"^EasyHotSpot — do not edit, managed by the box", "The box answers logins (RADIUS)",
     "Where the router asks whether a voucher may log in: the box's address and shared secret.",
     "Vouchers made on the box log in on every router.",
     "If the box's RADIUS doesn't answer, every voucher is refused (Router Doctor's RADIUS lifeboat lets the router "
     "check its own); a changed secret refuses everyone.", ["login"], "On the box: sudo ehs radius check.",
     BACK_CONNECT, menus=("/radius",))
rule("login", r"^EasyHotSpot — finds the box|^EasyHotSpot — do not edit", "Finds the box when its address changes",
     "A small script, run every few minutes, that looks the box up and updates RADIUS and the walled garden.",
     "The box may get a new address from DHCP; logins would stop.", "A tiny bit of CPU. Harmless if the box is gone.",
     ["login"], returns=BACK_CONNECT)
rule("login", r"^EasyHotSpot: API from the box", "The box may use the API",
     "The router's API is open to the box.", "Everything the box does on the router goes through the API.",
     "None. Without it the box can't manage, watch or fix the router.", ["manage"], keep=True)
rule("changes", r"^EasyHotSpot \(removed after it runs\)|^EasyHotSpot: runs the change once|^EasyHotSpot: the change being made",
     "A change in progress", "A script the box runs once to make a change; it removes itself.",
     "Big changes run on the router itself, so a lost connection can't leave them half done.",
     "Left over, it means a change was interrupted. Safe to remove.", returns=BACK_NO)
rule("changes", r"^EasyHotSpot: puts the configuration back", "The safety net of a change",
     "Puts the previous configuration back unless the box confirms within minutes that the router still answers.",
     "A change that cuts the box off undoes itself.",
     "If the box can't confirm (offline), the router rolls the change back by itself — a surprise revert. "
     "Removing it mid-change removes the safety net.", ["manage"])

# ---------------------------------------------------------------- DHCP
rule("dhcp", r"^EasyHotSpot: DHCP watch - another DHCP server", "DHCP answers from one device dropped",
     "A bridge filter that drops the DHCP answers of one MAC (a router plugged into a hotspot port).",
     "Phones that get another router's addresses go round the hotspot: no login page, nobody pays.",
     "If the device isn't really a DHCP server (an Intel PC at 172.16.1.148 on TapTap K) it is blocked for nothing.",
     ["address"], "DHCP watch › Not a DHCP server, if it's an ordinary device.",
     "Yes, while DHCP watch finds proof (phones got its addresses). Not a DHCP server stops it.")
rule("dhcp", r"^EasyHotSpot: DHCP watch", "Listens for other DHCP servers",
     "A DHCP alert on the hotspot: the router notes every other DHCP server it hears.", "DHCP watch's ears.",
     "None; it only logs.", ["address"], returns="Yes, while the router is in hotspot mode.")
rule("dhcp", r"^EasyHotSpot: the box's DHCP answers", "The box's DHCP answers let through",
     "A rule letting the box's DHCP answers reach phones through the router's relay.",
     "The box hands out the addresses (relay mode).",
     "If the box's DHCP stops, phones get no address — Router Doctor's DHCP lifeboat switches the router's own back on.",
     ["address"], "On the box: sudo ehs dns.")

# ---------------------------------------------------------------- line sharing, security, configure, flow
rule("balance", r"^EHS Balance", "Line sharing (from the box)",
     "Customers' connections spread over the internet lines, each line checked.",
     "Both lines used; a dead line is avoided.",
     "Without the 'customers before login' rule, not-logged-in phones get caught: the login page flashes. A line "
     "with no internet behind it (dish offline) but a working router still gets traffic unless pinged through.",
     ["captive", "slow", "disconnect"], "Quick test: try without it for 10 minutes.",
     "Yes: routes follow a line's new gateway every 5 minutes. Load balancing › Remove takes it all away.")
rule("balance", r"^EHS-LB|^EHS LB", "Line sharing (from the guide's script)",
     "Line sharing pasted from the TapTap K guide: connection marks, routing marks and routes per line.",
     "Both Starlinks used per logged-in customer, with failover.",
     "Rules without hotspot=auth catch customers before login (the flashing login page, fix 13).",
     ["captive", "slow", "disconnect"], "Quick test: try without it for 10 minutes.", BACK_NO)
rule("secure", r"^EHS Secure", "Security check fix",
     "A fix made from the router's Security check (no DNS from the internet …).",
     "The router mustn't answer DNS for the whole internet (amplification attacks).",
     "With a wrong internet side, customers' DNS is blocked: 'connected, no internet'.", ["captive", "slow"])
rule("config", r"^EHS: internet for the LANs", "Internet for the LANs (NAT)", "Masquerade out of the WAN list.",
     "Customers' traffic leaves with the line's address.", "None.", ["slow"])
rule("config", r"^EHS: the box|^EHS: replies|^EHS: nothing else from the internet|^EHS: no open DNS",
     "The router's own firewall (from Configure)", "Input rules: the box allowed, replies allowed, the rest of the "
     "internet dropped.", "A fresh router is closed to the internet.", "A wrong WAN list closes your own network out.",
     ["manage"])
rule("config", r"^EHS WAN|^EHS LAN|^EHS network|^EHS$", "A port or network set up from the box",
     "An address, bridge, DHCP client or network made on Configure.", "What you asked for on Configure.",
     "Removing it takes that port or network away.", ["address"], keep=True)
rule("config", r"^EHS: ", "A port forward or rule from Configure", "Made on Configure.", "What you asked for.",
     "Removing it stops that forward.")
rule("flow", r"^EasyHotSpot: traffic flow", "Traffic reports to the box",
     "The router sends a summary of every connection (Traffic Flow / NetFlow) to the box.",
     "Traffic pages, top users, and the Shield's attack detection from traffic.",
     "A little CPU. Its port-scan detector once took Google, Apple and TapTap's replies for scans (fixed).",
     ["blocked"], "Traffic tab › switch Traffic Flow off.", "Yes, while Traffic Flow is on for this router.")
rule("flow", r"^EasyHotSpot: route", "A route added from the box", "Added on Network & routes.",
     "What you asked for.", "A wrong route sends traffic nowhere.", ["slow"])
rule("vouchers", r"^EHS:", "Voucher copies",
     "The box's codes copied onto the router (with their time and data left).",
     "The router can log them in by itself when the box doesn't answer (RADIUS lifeboat).",
     "Thousands of users make the router's hotspot menus slow. A code the box ends is removed from the router too.",
     ["login"], "Vouchers tab › switch copies off to remove them all.",
     "Yes, while voucher copies are on for this router.")
rule("flow", r"^EasyHotSpot: web through the box's cache", "Customers' updates through the box's cache",
     "Logged-in customers' plain web (port 80) goes to the box's cache port: an update downloaded once is served to "
     "every other device from the box.", "Two Starlinks don't download the same Windows/iPhone/Android update for "
     "every phone and laptop — saves data and installs faster.",
     "If the box's cache misbehaves, plain-web pages could fail for customers (secure sites never pass). The cache "
     "watch switches this off by itself within 10 seconds when the box stops answering.", ["slow"],
     "Cache & saving › Customers of your MikroTiks shows what it sent; switch it off there.",
     "Yes, while it is switched on there.")
rule("dhcp", r"^ehs-metered$", "Phones told the Wi-Fi is metered",
     "DHCP option 43 'ANDROID_METERED', in the addresses the router hands its hotspot customers.",
     "Android phones and Windows laptops then wait with automatic app updates, system updates and backups — the GBs "
     "no cache can keep (Google Play and the App Store send apps encrypted).",
     "None for browsing. Apps update when people ask for it, or on another Wi-Fi. Taking the option off the router "
     "is done with Cache & savings › Switch off, which also takes it out of the networks' option lists.", [],
     "Cache & savings › Customers of your MikroTiks shows it; switch it off there.", BACK_NO,
     menus=["/ip/dhcp-server/option"])
rule("flow", r"^EasyHotSpot: cache watch", "The cache watch",
     "Checks the box's cache port every 10 s; switches the cache rule off when it doesn't answer, on when it does.",
     "A box that is off or restarting never leaves customers without plain web.", "None.", ["slow"],
     returns="Yes, with the cache rule.", keep=True)
rule("login", r"^EasyHotSpot: session keeper", "The session keeper",
     "Every 15 s: devices on the Wi-Fi, not logged in, that the router still remembers (a MAC cookie) are logged "
     "back in with that login — and on routers that ask the box, by their MAC the moment they appear.",
     "A dropped session (phone asleep, hotspot restarted, RADIUS touched, a line flapping) no longer leaves phones on "
     "'connected, no internet' until someone opens the login page.",
     "None for customers: an ended voucher is refused as always. A kick from the box removes the device's cookies "
     "and keeps it out 10 minutes; a kick made on the router itself doesn't — remove its cookie there too.",
     ["disconnect", "login"], "Router › Session keeper › Switch off puts every setting back.",
     "Yes: the box puts it back within 10 minutes unless it was switched off on the box.")
rule("other", r"^(EasyHotSpot|EHS)", "Put here by the box", "Marked as the box's.", "", "")


def _ours(r):
    com = (r.get("comment") or "").strip()
    name = (r.get("name") or "")
    return com.startswith(OURS) or name.lower().startswith(("ehs-", "ehs_"))


def _taptaps(r):
    com, name = (r.get("comment") or "").lower(), (r.get("name") or "").lower()
    return com.startswith("taptap") or name.startswith("taptap") or "taptap-link" in name


def _info(menu, r):
    com = (r.get("comment") or "").strip()
    name = r.get("name") or ""
    for c in C:
        if c["menus"] and menu not in c["menus"]:
            continue
        if c["re"].search(com) or (not com and c["re"].search(name)):
            return c
    if name.lower().startswith(("ehs-", "ehs_")):
        if "safety" in name or "apply" in name:
            return next(c for c in C if c["title"] == "The safety net of a change")
        if "follow" in name:
            return next(c for c in C if c["title"] == "Finds the box when its address changes")
        if menu == "/ip/dhcp-relay":
            return next(c for c in C if c["title"] == "The box's DHCP answers let through")
    return C[-1]


def _summary(menu, r):
    """The rule in a few words, like RouterOS prints it."""
    skip = {"id", "comment", "disabled", "dynamic", "invalid", "packets", "bytes", ".nextid", "log", "log-prefix",
            "source", "creation-time", "last-started", "next-run", "run-count", "owner", "policy", "dont-require-permissions",
            "password", "secret", "last-logged-in", "inactive", "is-ws"}
    parts = [f"{k}={v}" for k, v in r.items() if k not in skip and v not in ("", None) and not str(k).startswith(".")]
    return " ".join(parts)[:220]


def _cli_find(r):
    if r.get("comment"):
        return '[find comment="' + r["comment"].replace('"', '\\"') + '"]'
    if r.get("name"):
        return '[find name="' + r["name"].replace('"', '\\"') + '"]'
    return r.get("id", "")


def scan(mt, conn=None):
    """→ {"items": [...], "families": [...], "at"} — everything the box (and TapTap) put on this router."""
    cm = routeros.api(mt, timeout=25) if conn is None else _Same(conn)
    with cm as c:
        rows = {}
        for menu in MENUS:
            try:
                got = routeros.read_menus(c, (menu,), fields=BIG if menu in BIG else None)
                if menu in BIG and not got.get(menu):
                    got = routeros.read_menus(c, (menu,))       # a router that ignores .proplist: read it whole
                rows.update(got)
            except Exception:                               # noqa: BLE001 — a menu this RouterOS doesn't have
                rows[menu] = []
    seen = dict(((mt.setup or {}).get("footprint") or {}).get("seen") or {})
    seen_at = ((mt.setup or {}).get("footprint") or {}).get("seen_at") or 0
    now = time.time()
    items, groups = [], {}
    box = mt.box_address or ""
    for menu, rs in rows.items():
        cli, can_disable = MENUS[menu]
        for r in rs:
            if str(r.get("dynamic", "false")).lower() in ("true", "yes") and menu != "/ip/firewall/address-list":
                continue
            who = None
            if _ours(r):
                who = "box"
            elif _taptaps(r):
                who = "taptap"
            elif menu == "/user" and r.get("name") == (mt.username or "easyhotspot"):
                who = "box-user"
            elif menu == "/ip/firewall/address-list" and str(r.get("list", "")).startswith("ehs-"):
                who = "box"
            elif menu == "/ip/hotspot/profile" and str(r.get("use-radius")).lower() in ("true", "yes"):
                who = "box-radius"
            elif menu == "/ip/dhcp-relay" and box and box in str(r.get("dhcp-server") or ""):
                who = "box"
            if not who:
                continue
            # big tables: one line per list / per kind of copy
            if menu == "/ip/firewall/address-list" and who == "box":
                g = groups.setdefault(("list", r.get("list")), {"rows": []})
                g["rows"].append(r)
                continue
            if menu == "/ip/hotspot/user" and who == "box":
                g = groups.setdefault(("vouchers", ""), {"rows": []})
                g["rows"].append(r)
                continue
            try:                                            # one odd row never hides the rest
                items.append(_item(mt, menu, cli, can_disable, r, who, seen, now))
            except Exception as e:                          # noqa: BLE001
                log.warning("footprint %s %s on %s: %s", menu, r.get("id"), mt.name, e)
    for (kind, name), g in groups.items():
        try:
            items.append(_group(kind, name, g["rows"]))
        except Exception as e:                              # noqa: BLE001
            log.warning("footprint %s %s on %s: %s", kind, name, mt.name, e)
    # counters for next time
    fp = dict((mt.setup or {}).get("footprint") or {})
    fp["seen"] = {i["key"]: i["packets"] for i in items if i.get("packets") is not None}
    fp["seen_at"] = now
    mt.setup = {**(mt.setup or {}), "footprint": fp}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    for i in items:
        i["since_min"] = round((now - seen_at) / 60) if seen_at else None
    order = {k: n for n, (k, *_rest) in enumerate(FAMILIES)}
    items.sort(key=lambda i: (order.get(i["family"], 99), i["menu"], i["title"]))
    fams = []
    for k, t, icon, d in FAMILIES:
        mine = [i for i in items if i["family"] == k]
        if mine:
            fams.append({"key": k, "title": t, "icon": icon, "about": d, "items": mine, "count": len(mine),
                         "off": sum(1 for i in mine if i["disabled"]), "hot": sum(1 for i in mine if i.get("hot")),
                         "trial_keys": [i["key"] for i in mine if i["can_disable"] and not i["disabled"] and not i["keep"]]})
    trials = [t for t in ((mt.setup or {}).get("footprint") or {}).get("trials") or [] if t.get("until", 0) > now]
    return {"at": now, "items": items, "families": fams, "trials": trials,
            "count": sum(1 for i in items if i["who"] != "taptap")}


class _Same:
    def __init__(self, c):
        self.c = c

    def __enter__(self):
        return self.c

    def __exit__(self, *a):
        return False


def _item(mt, menu, cli, can_disable, r, who, seen, now):
    if who == "taptap":
        info = {"family": "taptap", "title": "TapTap's " + (r.get("name") or r.get("comment") or "item"),
                "what": "Put here by TapTap (its Link script, its login page checks …).",
                "why": "TapTap manages this router too: vouchers, members, the login page.",
                "risk": "Two managers on one router fight: on TapTap K the box removed TapTap's members every 5 "
                        "minutes and everyone was logged out. Let one of them manage the users.",
                "symptoms": ["disconnect", "login"], "tip": "Change TapTap's items from TapTap.",
                "returns": "TapTap puts its own items back.", "keep": True}
    elif who == "box-user":
        info = {"family": "login", "title": f"The box's login on the router ({r.get('name')})",
                "what": "The user the box signs in with (API).", "why": "Everything the box does goes through it.",
                "risk": "Whatever the box does wrongly, it does with this login. Disable it and the box stops changing "
                        "the router at once (TapTap K: the box removing TapTap's members every 5 minutes).",
                "symptoms": ["disconnect", "manage"], "tip": "Disabling it is the emergency stop. Watch only on the "
                "box is the gentle one.", "returns": "No.", "keep": True}
    elif who == "box-radius":
        info = {"family": "login", "title": f"Hotspot profile {r.get('name')} asks the box (use-radius)",
                "what": "This hotspot profile asks RADIUS (the box) whether a voucher may log in.",
                "why": "Vouchers made on the box work on this router.",
                "risk": "When the box's RADIUS is down, every login is refused — Router Doctor's lifeboat turns this "
                        "off for a while and back on by itself.", "symptoms": ["login"],
                "tip": "On the box: sudo ehs radius check.", "returns": BACK_CONNECT, "keep": True}
    else:
        info = _info(menu, r)
    key = f"{menu}:{r.get('id')}"
    pk = r.get("packets")
    pk = int(pk) if str(pk or "").isdigit() else None
    delta = (pk - seen[key]) if (pk is not None and key in seen and pk >= seen[key]) else None
    drop = str(r.get("action", "")).lower() in ("drop", "reject", "deny")
    disabled = str(r.get("disabled", "false")).lower() in ("true", "yes")
    no_cli = who in ("box-radius", "taptap")
    cmd = "" if no_cli else _cli_find(r) if who != "box-user" else r.get("name", "")
    return {
        "key": key, "id": r.get("id"), "menu": menu, "cli": cli, "who": who, "family": info["family"],
        "title": info["title"], "what": info["what"], "why": info["why"], "risk": info["risk"],
        "symptoms": info["symptoms"], "tip": info["tip"], "returns": info["returns"], "keep": info["keep"],
        "comment": r.get("comment") or r.get("name") or "", "summary": _summary(menu, r), "disabled": disabled,
        "can_disable": can_disable and who not in ("taptap", "box-radius"),
        "can_remove": who not in ("taptap", "box-radius", "box-user"),
        "invalid": str(r.get("invalid", "false")).lower() in ("true", "yes"),   # RouterOS: it names something gone
        "packets": pk, "bytes": int(r["bytes"]) if str(r.get("bytes") or "").isdigit() else None,
        "delta": delta, "drop": drop, "hot": bool(drop and delta), "count": 1,
        "cmd_disable": f"{cli} disable {cmd}" if cmd else "", "cmd_enable": f"{cli} enable {cmd}" if cmd else "",
        "cmd_remove": f"{cli} remove {cmd}" if cmd and who != "box-user" else "", "cmd_look": f"{cli} print stats where {cmd[6:-1]}"
        if cmd.startswith("[find ") and menu.startswith("/ip/firewall/") else f"{cli} print detail where {cmd[6:-1]}"
        if cmd.startswith("[find ") else "",
    }


LISTS = {
    "ehs-blocked": ("The shared blocklist (ehs-blocked)", "Addresses the box blocks on every router and on itself.",
                    "An attacker caught at one site is dropped at all of them.",
                    "A wrong entry cuts a customer or a website off completely. On TapTap K it held 172.16.x customers "
                    "and Google, Apple, Quad9, TapTap (a detector error, fixed).",
                    "Protection › Blocked on ROUTER now: Unblock (also off the box's list, so it doesn't come back).",
                    "Yes: the box pushes its list every 5 minutes. Unblock on the box, or it comes back."),
    "ehs-scanners": ("Port scanners caught by the router (ehs-scanners)", "Addresses that scanned the router's ports "
                     "from the internet, for a day.", "Scanners come back to break in.",
                     "A wrong internet side lists your own customers.", "Protection › Internet side.",
                     "The router adds them itself; each stays a day."),
    "ehs-bruteforce": ("Password guessers caught by the router (ehs-bruteforce)", "Addresses that guessed the "
                       "router's passwords, for a day.", "Stops password guessing.",
                       "You, mistyping from outside, can end up here.", "Unblock your address.",
                       "The router adds them itself; each stays a day."),
    "ehs-threats": ("Known attacker networks (ehs-threats)", "The Spamhaus DROP list.",
                    "Hijacked networks run by criminals.", "Very rare false positives.", "",
                    "Yes, refreshed daily while 'Known attacker networks' is on."),
    "ehs-no-cache": ("Never sent to the cache (ehs-no-cache)", "Private networks and the box itself.",
                     "Only the internet's web goes to the box's cache.", "None.", "", "Yes, with the cache rule."),
    "ehs-local": ("Local networks for line sharing (ehs-local)", "The router's own networks, never sent out to a line.",
                  "Traffic between local networks must stay local.", "A missing network here is sent to the internet.",
                  "", "No."),
}


def _group(kind, name, rows):
    n = len(rows)
    ids = [r["id"] for r in rows if r.get("id")]
    if kind == "vouchers":
        c = next(x for x in C if x["family"] == "vouchers")
        return {"key": "group:vouchers", "id": ",".join(ids), "ids": ids, "menu": "/ip/hotspot/user",
                "cli": "/ip hotspot user", "who": "box", "family": "vouchers", "title": f"{n} voucher copies",
                "what": c["what"], "why": c["why"], "risk": c["risk"], "symptoms": c["symptoms"], "tip": c["tip"],
                "returns": c["returns"], "keep": False, "comment": "EHS:…", "summary": ", ".join(str(r.get("name") or "") for r in rows[:8])
                + (" …" if n > 8 else ""), "disabled": False, "can_disable": False, "can_remove": True, "packets": None,
                "bytes": None, "delta": None, "drop": False, "hot": False, "count": n,
                "cmd_disable": "", "cmd_enable": "", "cmd_remove": '/ip hotspot user remove [find comment~"^EHS:"]',
                "cmd_look": '/ip hotspot user print count-only where comment~"^EHS:"'}
    t = LISTS.get(name) or (f"Block list {name}", "Addresses on a list the box's rules use.", "", "", "", "")
    temp = name in ("ehs-bf1", "ehs-bf2", "ehs-bf3")
    if temp:
        t = (f"Password tries in progress ({name})", "Addresses on their way to ehs-bruteforce (one minute each).",
             "Counts quick login tries.", "None.", "", "The router adds them itself.")
    sample = [str(r.get("address") or "") for r in rows[:10]]
    return {"key": f"group:list:{name}", "id": ",".join(ids), "ids": ids, "menu": "/ip/firewall/address-list",
            "cli": "/ip firewall address-list", "who": "box", "family": "lists", "title": t[0],
            "what": t[1], "why": t[2], "risk": t[3], "symptoms": ["blocked"] if name != "ehs-local" else ["slow"],
            "tip": t[4], "returns": t[5], "keep": name == "ehs-local", "comment": name,
            "summary": f"{n} address(es): " + ", ".join(sample) + (" …" if n > 10 else ""), "addresses": sample,
            "disabled": False, "can_disable": False, "can_remove": True, "packets": None, "bytes": None, "delta": None,
            "drop": False, "hot": False, "count": n, "cmd_disable": "", "cmd_enable": "",
            "cmd_remove": f'/ip firewall address-list remove [find list="{name}"]',
            "cmd_look": f'/ip firewall address-list print where list="{name}"'}


# ---------------------------------------------------------------- actions
def _find(rep, keys):
    want = set(keys)
    return [i for i in rep["items"] if i["key"] in want]


def act(mt, action, keys, minutes=10, by="admin", conn=None):
    """disable · enable · remove · try (disable for `minutes`, then on again by itself). → [what was done]"""
    if action not in ("disable", "enable", "remove", "try"):
        raise ValueError("unknown action")
    rep = scan(mt, conn)
    items = [i for i in _find(rep, keys) if i["who"] != "taptap"]
    if not items:
        raise ValueError("Nothing of the box's matches (it may be gone already).")
    done = []
    cm = routeros.api(mt, timeout=25) if conn is None else _Same(conn)
    with cm as c:
        for i in items:
            res = c.get_resource(i["menu"])
            ids = i.get("ids") or [i["id"]]
            if action == "remove":
                if not i["can_remove"]:
                    raise ValueError(f"{i['title']}: not removed from here — see the tip.")
                for x in ids:
                    res.remove(id=x)
                done.append(f"removed: {i['title']}")
            else:
                if not i["can_disable"]:
                    raise ValueError(f"{i['title']}: can't be switched off, only removed.")
                for x in ids:
                    res.set(id=x, disabled="no" if action == "enable" else "yes")
                done.append(f"{'switched on' if action == 'enable' else 'switched off'}: {i['title']}")
        if action == "try":
            minutes = max(1, min(int(minutes or 10), 240))
            back = "; ".join(i["cmd_enable"] for i in items if i["cmd_enable"])
            try:        # the router puts it back by itself, even if the box is gone by then
                c.get_resource("/").call("execute", {"script": f":delay {minutes}m; {back}"})
            except Exception as e:                          # noqa: BLE001 — the box will do it (restore_due)
                log.info("router-side restore job on %s: %s", mt.name, e)
            fp = dict((mt.setup or {}).get("footprint") or {})
            fp["trials"] = [t for t in fp.get("trials") or [] if t.get("until", 0) > time.time()] + [
                {"keys": [i["key"] for i in items], "ids": [[i["menu"], i["id"]] for i in items],
                 "titles": [i["title"] for i in items], "until": time.time() + minutes * 60, "by": by,
                 "minutes": minutes}]
            mt.setup = {**(mt.setup or {}), "footprint": fp}
            type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
            done = [f"off for {minutes} minutes, then on again by itself: " + ", ".join(i["title"] for i in items)]
    _remember(mt, action, items, by)
    return done


def restore_due(mt, conn=None, now=None, force=False):
    """Trials whose time is up: switched on again (the router's own job normally did it already)."""
    now = now or time.time()
    fp = dict((mt.setup or {}).get("footprint") or {})
    trials = fp.get("trials") or []
    due = [t for t in trials if force or t.get("until", 0) <= now]
    if not due:
        return 0
    n = 0
    cm = routeros.api(mt, timeout=20) if conn is None else _Same(conn)
    with cm as c:
        for t in due:
            for menu, rid in t.get("ids") or []:
                try:
                    c.get_resource(menu).set(id=rid, disabled="no")
                    n += 1
                except Exception as e:                      # noqa: BLE001 — removed meanwhile
                    log.info("restore %s %s on %s: %s", menu, rid, mt.name, e)
    fp["trials"] = [t for t in trials if t not in due]
    mt.setup = {**(mt.setup or {}), "footprint": fp}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return n


def _remember(mt, action, items, by):
    fp = dict((mt.setup or {}).get("footprint") or {})
    fp["log"] = (list(fp.get("log") or []) + [{"at": time.time(), "action": action, "by": by,
                                                "titles": [i["title"] for i in items][:10]}])[-50:]
    mt.setup = {**(mt.setup or {}), "footprint": fp}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)


def suspects(rep, symptom):
    """Items that can cause `symptom`, the busiest drop rules first."""
    out = [i for i in rep["items"] if symptom in i["symptoms"] and i["who"] != "taptap" and not i["disabled"]]
    return sorted(out, key=lambda i: (not i["hot"], -(i["delta"] or 0), -(i["packets"] or 0) if i["drop"] else 0))
