"""Find anything on the box by its name or number: pages, routers, devices, people online, vouchers, files, apps, cameras…
Only what this person may see: each place has its roles and its module, and files go through the file server's own rules.

    find(a, words) → [{"kind", "name", "say", "url", "icon", "look": "router:<id>" | "", "fit"}], the best first"""
import re

from django.db.models import Q

from apps.buddy.brain import SEE, SELL, ago, find_page, log, pages

BOSS = ("superadmin", "admin")
PLACES = []
FILLER = re.compile(r"\b(the|a|an|my|our|me|please|for|of|called|named|with|name|page|details?|info(rmation)?|about|on|in|box|system|to|and|is|are|it|one|that|this|router|routers|device|devices|mikrotik|voucher|vouchers|code|file|files|user|customer|client|app|web|camera|printer|project|line|access|point)\b")


def place(kind, icon, roles=SEE, module=None, words=""):
    """words: when one of these stands in the question, this kind counts more"""
    def deco(fn):
        PLACES.append({"kind": kind, "icon": icon, "roles": roles, "module": module, "words": re.compile(rf"\b({words})\b") if words else None, "fn": fn})
        return fn
    return deco


def core(words):
    """The words that name the thing."""
    w = re.sub(r"\s+", " ", re.sub(r"[“”\"'?!,]", " ", words.lower())).strip()
    c = re.sub(r"\s+", " ", FILLER.sub(" ", w)).strip()
    return c or w


def fit(words, *texts):
    """0…1: how well the words fit a name (the whole name counts most, then every word, then most of them)."""
    q, best = words.lower().strip(), 0.0
    ws = q.split()
    for t in texts:
        t = (t or "").lower()
        if not t or not ws:
            continue
        if t == q:
            return 1.0
        have = re.findall(r"[\w.:-]+", t)
        hit = sum(1.0 if w in have else .8 if any(h.startswith(w) for h in have) else .55 if len(w) > 2 and w in t else 0 for w in ws) / len(ws)
        best = max(best, hit * (.7 + .25 * min(1, len(q) / max(1, len(t)))))
    return best


def _q(words, *fields):
    out = Q()
    for w in words.split()[:5]:
        one = Q()
        for f in fields:
            one |= Q(**{f + "__icontains": w})
        out &= one
    return out


@place("MikroTik", "bi-diagram-3", module="mikrotik", words="mikrotik|router|routers")
def routers(a, w):
    from apps.mikrotik.models import MikroTik
    for m in MikroTik.objects.all():
        yield (m.name, fit(w, m.name, m.identity, str(m.host)), f"{m.status}, {m.host}, {m.board or 'MikroTik'} with RouterOS {m.version or '?'}. Processor {m.cpu}%, memory {m.mem}%, {m.hotspot_users} on its hotspot" + (f", up {m.uptime}" if m.uptime else ""),
               f"/mikrotik/{m.pk}/", f"router:{m.pk}")


@place("Device", "bi-router", module="devices", words="device|devices|ap|switch|access point|antenna")
def devices(a, w):
    from apps.devices.models import Device
    for d in Device.objects.exclude(kind="client").filter(_q(w, "name", "ip", "mac", "vendor", "model", "site__name")).select_related("site")[:60]:
        yield (d.name, fit(w, d.name, d.ip, d.mac, f"{d.vendor} {d.model}"), f"{d.get_kind_display()}, {d.get_status_display().lower()}" + (f", {d.ip}" if d.ip else "") + (f", answers in {d.latency_ms:.0f} ms" if d.latency_ms else "") + (f", at {d.site.name}" if d.site_id else "")
               + (f", down since {ago(d.down_since)}" if d.down_since else ""), f"/devices/{d.pk}/view/", f"device:{d.pk}")


@place("TP-Link", "bi-wifi", module="devices", words="tp-?link|router")
def tplinks(a, w):
    from apps.devices.models import TPLinkRouter
    for d in TPLinkRouter.objects.filter(_q(w, "name", "ip", "mac", "model", "hostname", "tags"))[:40]:
        yield (d.name or d.hostname or d.mac, fit(w, d.name, d.hostname, d.ip, d.mac, d.model), f"{d.model or 'TP-Link'}, {d.get_state_display().lower()}" + (f", {d.ip}" if d.ip else ""), f"/devices/tplink/{d.pk}/", f"tplink:{d.pk}")


@place("Internet line", "bi-globe", module="network", words="wan|line|internet|isp|link")
def lines(a, w):
    from apps.network.models import WanLink
    for x in WanLink.objects.all():
        yield (x.name, fit(w, x.name, x.iface, x.public_ip), ("up" if x.is_up else "down") + (f", {x.last_rtt:.0f} ms" if x.last_rtt else "") + f", on {x.iface}", "/network/wans/", f"line:{x.pk}")


@place("Network", "bi-hdd-network", module="network", words="network|lan|vlan")
def networks(a, w):
    from apps.network.models import Network
    for x in Network.objects.all():
        yield (x.name, fit(w, x.name, x.iface, x.cidr), f"{x.get_zone_display()}, {x.cidr} on {x.iface}", "/network/networks/", "")


@place("Site", "bi-buildings", module="devices", words="site|sites|place")
def sites(a, w):
    from apps.devices.models import Site
    for s in Site.objects.filter(_q(w, "name", "address")):
        yield s.name, fit(w, s.name, s.address), s.address or "a site", f"/devices/sites/{s.pk}/", ""


@place("Online", "bi-person-check", roles=SELL, module="hotspot", words="session|customer|online|phone|client")
def sessions(a, w):
    from apps.hotspot.models import Session
    for s in Session.objects.filter(status="active").filter(_q(w, "hostname", "ip", "mac", "voucher__code")).select_related("voucher")[:20]:
        yield (s.hostname or str(s.ip), fit(w, s.hostname, s.ip, s.mac, s.voucher.code if s.voucher_id else ""), f"online now, {s.ip}, {s.mac}" + (f", voucher {s.voucher.code}" if s.voucher_id else "") + f", {(s.bytes_up + s.bytes_down) / 1e6:,.0f} MB", "/hotspot/sessions/", "")


@place("Voucher", "bi-ticket-perforated", roles=SELL, module="hotspot", words="voucher|code|ticket")
def vouchers(a, w):
    from apps.hotspot.models import Voucher
    if len(w) < 4 or " " in w:
        return
    for v in Voucher.objects.filter(code__istartswith=w).select_related("plan")[:8]:
        yield (v.code, fit(w, v.code), f"{v.plan.name}, {v.get_status_display().lower()}" + (f", ends {v.expires_at:%d %b %H:%M}" if v.expires_at else ""), f"/hotspot/vouchers/?q={v.code}", "")


@place("Member", "bi-person-badge", roles=SELL, module="hotspot", words="member|members")
def members(a, w):
    from apps.hotspot.models import Member
    for m in Member.objects.filter(_q(w, "username", "full_name", "phone"))[:10]:
        yield m.full_name or m.username, fit(w, m.username, m.full_name, m.phone), "hotspot member", f"/hotspot/members/?q={m.username}", ""


@place("Plan", "bi-box-seam", roles=SELL, module="hotspot", words="plan|plans|price")
def plans(a, w):
    from apps.hotspot.models import Plan
    for p in Plan.objects.filter(name__icontains=w)[:10]:
        yield p.name, fit(w, p.name), f"{p.price} each, {p.down_kbps / 1000:g} Mbit/s", f"/hotspot/plans/{p.pk}/", ""


@place("Web app", "bi-window-stack", roles=SEE + ("dev",), module="docker", words="app|apps|container|website")
def apps(a, w):
    from apps.docker.models import WebApp
    for x in WebApp.objects.filter(_q(w, "name", "title")):
        yield x.title or x.name, fit(w, x.name, x.title), f"web app, {x.get_status_display().lower()}", f"/docker/apps/{x.name}/", ""


@place("Project", "bi-git", roles=SEE + ("dev",), module="forge", words="project|repo|repository")
def projects(a, w):
    from apps.forge.models import Repo
    for x in Repo.objects.filter(_q(w, "name", "description")):
        yield x.name, fit(w, x.name), x.description or "project", f"/forge/r/{x.name}/", ""


@place("Camera", "bi-camera-video", roles=SEE + ("cctv",), module="cctv", words="camera|cameras|cctv")
def cameras(a, w):
    from apps.cctv.models import Camera
    for x in Camera.objects.filter(name__icontains=w.split()[0]):
        yield x.name, fit(w, x.name), f"camera, {x.get_status_display().lower()}", f"/cctv/cameras/{x.slug}/", ""


@place("Printer", "bi-printer", module="printing", words="printer|printers")
def printers(a, w):
    from apps.printing.models import Printer
    for x in Printer.objects.filter(_q(w, "name", "display_name", "location")):
        yield x.display_name or x.name, fit(w, x.name, x.display_name, x.location), f"printer{', ' + x.location if x.location else ''}", "/printing/printers/", ""


@place("Person", "bi-person", roles=BOSS, words="user|account|person|who is")
def people(a, w):
    from django.contrib.auth import get_user_model
    for u in get_user_model().objects.filter(_q(w, "username", "first_name", "last_name", "email"))[:10]:
        yield u.get_full_name() or u.username, fit(w, u.username, u.get_full_name(), u.email), f"account {u.username}, " + (f"last signed in {ago(u.last_login)}" if u.last_login else "never signed in"), "/system/users/", ""


@place("File", "bi-file-earmark", roles=SELL + ("files", "dev"), module="files", words="file|files|document|sheet|photo|picture|folder|pdf")
def files(a, w):
    from . import disk
    for f in disk.stored(a.user, w, most=12) or []:
        yield f["name"], fit(w, f["name"], f["name"].rsplit(".", 1)[0]), f"{f['show']}, {f['kind'].lower()}, changed {f['at']}, in {f['where']}", f["url"], ""


@place("Alert", "bi-bell", module="monitoring", words="alert|alerts|warning")
def alerts(a, w):
    from apps.monitoring.models import Alert
    seen = set()
    for x in Alert.objects.filter(_q(w, "title", "message"))[:60]:
        if x.title not in seen:
            seen.add(x.title)
            yield x.title, fit(w, x.title) * .85, f"{x.level} alert, {ago(x.created)}", "/monitoring/", ""


def find(a, words, most=8, with_pages=True):
    w, low, out = core(words)[:80], words.lower(), []
    if not w:
        return []
    for p in PLACES:
        if a.role not in p["roles"] or (p["module"] and p["module"] not in a.on):
            continue
        more = .22 if p["words"] and p["words"].search(low) else 0
        try:
            for name, f, say, url, look in p["fn"](a, w):
                if f >= .45:
                    out.append({"kind": p["kind"], "icon": p["icon"], "name": str(name), "say": say, "url": url, "look": look, "fit": round(f + more, 3)})
        except Exception:                                  # noqa: BLE001 — one place that fails: the others may know
            log.exception("find in %s", p["kind"])
    if with_pages:
        hit = find_page(a, w)
        for label, url, group in pages(a):
            f = fit(w, label)
            if (hit and url == hit[1]) or f >= .62:
                out.append({"kind": "Page", "icon": "bi-window", "name": label, "say": group, "url": url, "look": "", "fit": round(max(f, .8 if hit and url == hit[1] else 0), 3)})
    best, seen = [], set()
    for x in sorted(out, key=lambda x: -x["fit"]):
        if (x["kind"], x["name"], x["url"]) not in seen:
            seen.add((x["kind"], x["name"], x["url"]))
            best.append(x)
    return best[:most]


def clear(hits):
    """The one that is meant, or None when two fit about the same."""
    if not hits or hits[0]["fit"] < .7:
        return None
    return hits[0] if len(hits) == 1 or hits[0]["fit"] - hits[1]["fit"] >= .12 else None
