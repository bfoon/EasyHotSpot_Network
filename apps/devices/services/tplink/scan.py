"""Who is a TP-Link, and what kind: the scan behind Devices › TP-Link fleet › Scan (and `ehs tplink scan`).

1. Every MikroTik the box manages: its ARP list, its DHCP leases (the names routers give themselves: Archer_C6,
   TL-WR841N, TP-LINK_A1B2…) and its hotspot hosts. Plus the box's own discovered devices.
2. A TP-Link by its MAC maker (TP-Link / Mercusys) or its DHCP name.
3. Each one's own web page, read from the box (straight, or through the forward on its MikroTik when there is one):
   does it answer, is it an Archer web API router (luci), an MR/VR/EX one, an older TL-WR page — and which model
   when the page says.
Nothing is changed on the routers or the MikroTiks here; the inventory needs the routers' password (fleet.py).
"""
from __future__ import annotations

import concurrent.futures
import logging
import re

import requests
from django.utils import timezone

from ..oui import vendor

log = logging.getLogger("ehs.tplink")
NAME_RE = re.compile(r"(?i)^(archer|tl[-_]|tp[-_]?link|mercusys|deco|re\d{3}|mr\d{2,3}|ax\d{2,4}|c\d{1,2}[-_])")
MODEL_RE = re.compile(r"(?i)\b(Archer\s?[A-Z]{1,3}\d{1,5}[A-Z]*(?:\s?(?:Pro|Plus|V\d+(?:\.\d+)?))?|"
                      r"TL-[A-Z]{2,5}\d{3,5}[A-Z]*(?:-[A-Z0-9]+)?|Deco\s?[A-Z]{1,2}\d{1,3}[A-Z]*|RE\d{3}[A-Z]*|"
                      r"MR\d{2,3}[A-Z]?|EX\d{3}[A-Z]?|VR\d{3,4}[A-Z]?)")
TIMEOUT = 4


def is_tplink_mac(mac):
    v = (vendor(mac) or "").lower()
    return "tp-link" in v or "tplink" in v or "mercusys" in v


def why(mac, hostname):
    out = []
    if is_tplink_mac(mac):
        out.append("TP-Link MAC")
    if hostname and NAME_RE.search(hostname):
        out.append(f"named {hostname}")
    return out


def from_mikrotiks(routers=None):
    """{mac: {ip, hostname, router, found_in}} from every MikroTik's ARP / DHCP / hotspot lists."""
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services.routeros import api, read_menus
    out, errors = {}, []
    paths = ("/ip/arp", "/ip/dhcp-server/lease", "/ip/hotspot/host")
    for mt in (routers if routers is not None else MikroTik.objects.filter(enabled=True)):
        try:
            with api(mt, timeout=12) as c:
                menus = read_menus(c, paths)
        except Exception as e:                             # noqa: BLE001 — one router away must not stop the scan
            errors.append(f"{mt.name}: {str(e)[:100]}")
            continue
        for path, rows in menus.items():
            where = {"/ip/arp": "arp", "/ip/dhcp-server/lease": "dhcp", "/ip/hotspot/host": "hotspot"}[path]
            for r in rows or []:
                mac = (r.get("mac-address") or "").lower()
                if not mac:
                    continue
                e = out.setdefault(mac, {"ip": "", "hostname": "", "router": mt, "found_in": set(), "hotspot": None})
                e["found_in"].add(where)
                if r.get("address") and (where != "arp" or not e["ip"]):
                    e["ip"] = r["address"]
                if r.get("host-name"):
                    e["hostname"] = r["host-name"]
                if where == "hotspot":
                    e["hotspot"] = "bypassed" if r.get("bypassed") == "true" else (
                        "online" if r.get("authorized") == "true" else "waiting")
    return out, errors


def from_box():
    from ...models import Device
    out = {}
    for d in Device.objects.exclude(mac="").exclude(ip=None).only("mac", "ip", "name", "vendor"):
        out[d.mac.lower()] = {"ip": d.ip, "hostname": d.name if NAME_RE.search(d.name or "") else "", "router": None,
                              "found_in": {"box"}, "hotspot": None, "device": d}
    return out


def fingerprint(base, timeout=TIMEOUT):
    """What its page says: {answers, family, model, brand, title, https}."""
    out = {"answers": False, "family": "unknown", "model": "", "brand": False, "title": "", "https": False}
    s = requests.Session()
    s.verify = False
    text = ""
    for url in (base + "/", base.replace("http://", "https://", 1) + "/" if base.startswith("http://") else None):
        if not url:
            continue
        try:
            r = s.get(url, timeout=timeout, allow_redirects=True)
        except requests.RequestException:
            continue
        out["answers"] = True
        out["https"] = r.url.startswith("https://")
        text = r.text[:200000]
        break
    if not out["answers"]:
        return out
    low = text.lower()
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    out["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else ""
    out["brand"] = any(x in low for x in ("tp-link", "tplink", "tp_link", "mercusys", "archer"))
    if "cgi_gdpr" in low or "/cgi/getgdpr" in low or "gdpr" in low and "encrypt" in low:
        out["family"] = "gdpr"
    elif "userrpm" in low or ("authorization" in low and "hex_md5" in low):
        out["family"] = "legacy"
    elif "deco" in low and "luci" not in low:
        out["family"] = "deco"
    if out["family"] == "unknown":
        try:                                               # the Archer web API hands out its login key to anyone
            r = s.post(base + "/cgi-bin/luci/;stok=/login?form=keys", params={"operation": "read"}, timeout=timeout,
                       headers={"Referer": base + "/webpages/index.html"})
            j = r.json()
            if isinstance(j, dict) and isinstance(j.get("data"), dict) and j["data"].get("password"):
                out["family"], out["brand"] = "luci", True
        except (requests.RequestException, ValueError):
            pass
        if out["family"] == "luci":
            try:
                r = s.post(base + "/cgi-bin/luci/;stok=/locale?form=lang", data="operation=read", timeout=timeout,
                           headers={"Referer": base + "/", "Content-Type": "application/x-www-form-urlencoded"})
                d = (r.json() or {}).get("data") or {}
                if isinstance(d, dict) and d.get("model"):
                    out["model"] = str(d["model"])[:80]
            except (requests.RequestException, ValueError, AttributeError):
                pass
    if not out["model"]:
        m = MODEL_RE.search(out["title"]) or MODEL_RE.search(text[:20000])
        if m:
            out["model"] = m.group(1)
    return out


def box_sees(ip):
    """The MAC the box's own ARP has for ip (Linux), else "" — who really answered there when it is next door."""
    try:
        with open("/proc/net/arp") as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) >= 4 and p[0] == ip and p[2] != "0x0" and p[3] != "00:00:00:00:00:00":
                    return p[3].lower()
    except OSError:
        pass
    return ""


def base_url(tp):
    if tp.reach == "relay" and tp.router_id and tp.relay_port:
        return f"http://{tp.router.host}:{tp.relay_port}"
    return f"http://{tp.ip}"


def scan(routers=None, probe=True, inventory=True, out=None):
    """Find, identify, probe — the TP-Link fleet list brought up to date. Returns what it found, in numbers."""
    from ...models import TPLinkFleet, TPLinkRouter
    say = out or (lambda *_a: None)
    now = timezone.now()
    seen, errors = from_mikrotiks(routers)
    for mac, e in from_box().items():
        if mac not in seen:
            seen[mac] = e
    found = []
    for mac, e in seen.items():
        reasons = why(mac, e.get("hostname"))
        known = TPLinkRouter.objects.filter(mac=mac).first()
        if not reasons and not known:
            continue
        tp = known or TPLinkRouter(mac=mac, first_seen=now)
        if e.get("ip"):
            tp.ip = e["ip"]
        if e.get("hostname"):
            tp.hostname = e["hostname"][:80]
        if e.get("router") is not None:
            tp.router = e["router"]
        if e.get("device") is not None and not tp.device_id:
            tp.device = e["device"]
        tp.found_in = ",".join(sorted(e.get("found_in") or []))[:40]
        tp.signals = sorted(set((tp.signals or []) + reasons))[:8]
        if e.get("hotspot"):
            tp.info = {**(tp.info or {}), "hotspot": e["hotspot"]}
        tp.last_seen = now
        if not known:
            tp.note(f"Found behind {tp.router.name if tp.router_id else 'the box'} at {tp.ip}")
        tp.save()
        found.append(tp)
    say(f"{len(found)} TP-Link(s) in the MikroTiks' and the box's lists")
    if probe and found:
        from .guard import sharing
        shared = {tp.pk: bool(sharing(tp, now)) for tp in found}
        same_k = {tp.pk: any(o.router_id == tp.router_id for o in sharing(tp, now)) for tp in found}
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
            looks = list(ex.map(lambda t: look(t, shared[t.pk], same_k[t.pk]), found))
        fps = []
        for tp, (how, fp) in zip(list(found), looks):
            record(tp, how, fp)
            fps.append((tp, fp))
        for tp, fp in fps:                              # its page answered and it is no TP-Link: not ours after all
            if fp and fp["answers"] and not fp.get("why") and not fp["brand"] and fp["family"] == "unknown" \
                    and not tp.last_login \
                    and not any(s.startswith("named") for s in tp.signals or []) and not tp.password:
                found.remove(tp)
                tp.delete()
    if inventory and found:
        from . import fleet
        if TPLinkFleet.get().get_password() or any(t.password for t in found):
            for tp in found:
                if tp.reach and tp.managed and not (tp.state in ("login", "locked") and tp.error):
                    try:
                        fleet.refresh(tp, auto=True)       # never a login guard.py holds back
                    except Exception as e:                 # noqa: BLE001
                        log.info("inventory %s: %s", tp.mac, e)
    result = {"at": now.isoformat(timespec="seconds"), "found": len(found),
              "new": sum(1 for t in found if t.first_seen and t.first_seen >= now),
              "reachable": sum(1 for t in found if t.reach), "errors": errors}
    f = TPLinkFleet.get()
    f.last_scan, f.last_result = now, result
    f.save(update_fields=["last_scan", "last_result", "updated"])
    return result


def look(tp, shared=False, shared_on_k=False):
    """Its page, straight and else through its MikroTik's forward: (how, fingerprint), or (None, None) when nothing
    answers, or (None, {"why": ...}) when what answers is not (or may not be) this one. No database here (the scan
    runs many at once). shared: other TP-Links say they have its address; shared_on_k: behind the same MikroTik."""
    tries = []
    if tp.ip:
        tries.append(("direct", f"http://{tp.ip}"))
    if tp.router_id and tp.relay_port and not shared_on_k:     # its MikroTik can't tell them apart either
        tries.append(("relay", f"http://{tp.router.host}:{tp.relay_port}"))
    held = None
    for how, base in tries:
        fp = fingerprint(base)
        if not fp["answers"]:
            continue
        if how == "direct":
            seen = box_sees(tp.ip)
            fp["box_sees"] = seen
            from .guard import near
            if seen and not near(seen, tp.mac):
                held = {**fp, "why": "other", "other": seen}   # something else answers at that address
                continue
            if shared and not seen:
                held = {**fp, "why": "shared"}
                continue
        return how, fp
    if held is None and shared and tp.ip:
        held = {"answers": False, "why": "shared", "brand": False, "family": "unknown", "model": "", "title": ""}
    return None, held


def probe_one(tp, keep=False):
    """Can the box open its page (straight, else through its MikroTik's forward), and what kind is it?"""
    from .guard import sharing
    others = sharing(tp)
    how, fp = look(tp, bool(others), any(o.router_id == tp.router_id for o in others))
    record(tp, how, fp)
    return fp if keep else tp


def record(tp, how, fp):
    if how:
        tp.reach = how
        tp.info = {**(tp.info or {}), "box_sees": fp.get("box_sees", "") if how == "direct" else ""}
        if fp["family"] != "unknown":
            tp.family = fp["family"]
        if fp["model"] and not tp.model:
            tp.model = fp["model"]
        sig = [s for s in (tp.signals or []) if not s.startswith("page")]
        tp.signals = sig + [f"page: {fp['title'] or 'answers'}"[:60]]
        if tp.state in ("new", "offline", "closed"):
            tp.state = "online" if tp.last_login else "login"
            tp.error = ""
        tp.down_since = None
        tp.save()
        return tp
    tp.reach = ""
    tp.state = "closed"
    hot = (tp.info or {}).get("hotspot")
    why = (fp or {}).get("why")
    if why and not tp.last_login:                            # what it said about itself came from another one
        tp.model, tp.family = "", "unknown"
        tp.signals = [x for x in (tp.signals or []) if not x.startswith("page")]
    if why == "shared":
        from .guard import shared_text, sharing
        tp.error = shared_text(tp, sharing(tp))
    elif why == "other":
        from .guard import near, sharing
        mate = next((o for o in sharing(tp) if near(o.mac, fp.get("other", ""))), None)
        if mate:
            tp.error = (f"Another device answers at {tp.ip} from the box: your TP-Link {mate.label} ({mate.mac}), which "
                        "says it has the same address. The box logs in to that one only. Give each its own address: "
                        "Access Point mode with its address from the MikroTik, or a different one each.")[:300]
        else:
            tp.error = (f"Another device answers at {tp.ip} from the box (MAC {fp.get('other')}, maybe the box's own "
                        "internet router), not this one: the box won't log in there. Give this one its own address, "
                        "or reach it through its MikroTik.")[:300]
    elif hot == "waiting":
        tp.error = ("It is waiting on the hotspot's login page: give it an IP binding (bypassed) so it can be "
                    "reached and get online.")
    elif tp.router_id:
        tp.error = (f"The box can't open its page. Reach it through {tp.router.name} (a forward on the MikroTik). "
                    "If that doesn't answer either, it is in router mode with Remote Management off: switch Remote "
                    "Management on (Advanced › System › Administration) or put it in Access Point mode.")
    else:
        tp.error = "The box can't open its page."
    tp.save()
    return tp
