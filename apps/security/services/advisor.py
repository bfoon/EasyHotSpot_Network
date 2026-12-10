"""The security advisor: reads the threat map, the honeypot, the routers' security checks, the box's posture and
the traffic analytics, and keeps a short list of notes and warnings — each with the steps to take and the
"Take action" buttons that take them.

scan() runs every 30 minutes (and when someone presses Refresh). It adds what is new, refreshes what it still
sees, and closes what went away. Dismissed items stay quiet for a week unless they get worse.
"""
import datetime
import logging

from django.utils import timezone

from ..models import Advice, BlockedHost, Finding, HoneypotSession, HoneypotSettings
from . import actions as A

log = logging.getLogger("ehs.security")
QUIET = datetime.timedelta(days=7)


def _act(action, label, **args):
    return {"action": action, "args": args, "label": label, "risk": A.risk(action, args)}


def _gb(b):
    return f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


# ---------------------------------------------------------------------- the rules
def r_attackers(now):
    from apps.analytics import threats
    out = []
    s = threats.summary(24)
    for a in [a for a in s["attackers"] if not a["blocked"] and a["events"] >= 20][:3]:
        sev = {"critical": 1, "high": 2}.get(a["severity"], 3)
        out.append(dict(
            key=f"attacker:{a['ip']}", kind="warning", severity=sev,
            title=f"{a['ip']} ({a['country']}) attacked {a['events']} times in 24 h and is not blocked",
            body=f"The worst of it was **{a['severity']}**. Blocking it on the box also blocks it on every protected "
                 "MikroTik (one shared blocklist).",
            steps=["Block it for a day.", "If it comes back after the block, block its whole network on the firewall "
                   "(Firewall › Address lists)."],
            actions=[_act("block_ip", f"Block {a['ip']} for 24 h", ip=a["ip"], minutes=1440,
                          reason=f"advisor: {a['events']} attacks in 24 h")],
            evidence={"events": a["events"], "country": a["country"], "severity": a["severity"]},
            link=f"/security/events/?ip={a['ip']}"))
    for d in s["inside"][:3]:
        if d["events"] < 3 or d["blocked"]:
            continue
        out.append(dict(
            key=f"inside:{d['ip']}", kind="warning", severity=2,
            title=f"A customer's device ({d['ip']}) set off {d['events']} alarms",
            body="It behaves like an infected phone or laptop (adware, a bot, scanning others). Quarantine cuts it "
                 "off and shows the customer why on the login page.",
            steps=["Quarantine it.", "Tell the customer to clean the device (remove unknown apps, update it)."],
            actions=[_act("block_ip", f"Quarantine {d['ip']} for 24 h", ip=d["ip"], minutes=1440,
                          reason="advisor: infected device"), _act("kick", f"Log {d['ip']} off", ip=d["ip"])],
            evidence={"events": d["events"], "severity": d["severity"]}, link=f"/security/events/?ip={d['ip']}"))
    return out


def r_routers(now):
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return []
    from apps.mikrotik.models import MikroTik
    out = []
    for mt in MikroTik.objects.filter(enabled=True):
        sec = mt.security or {}
        at = sec.get("at")
        if not at or datetime.datetime.fromisoformat(at) < now - QUIET:
            out.append(dict(key=f"router-unchecked:{mt.pk}", kind="note", severity=4,
                            title=f"{mt.name}: no security check this week",
                            body="The check reads the router and lists what an attacker would find, with fixes.",
                            actions=[_act("router_check", f"Check {mt.name} now", router=str(mt.pk))],
                            link=f"/mikrotik/{mt.pk}/security/"))
        bad = [f for f in sec.get("findings", []) if f.get("severity", 5) <= 2]
        if bad:
            safe = [f for f in sec.get("findings", []) if f.get("safe")]
            acts = [_act("router_fix", f"{f['fix_label']}", router=str(mt.pk), key=f["key"])
                    for f in bad if f.get("fix_label") and f["key"] != "routeros_version"][:5]
            if safe:
                acts.append(_act("router_fix_safe", f"Fix all {len(safe)} safe ones on {mt.name}", router=str(mt.pk)))
            comp = [f for f in bad if f.get("category") == "compromise"]
            out.append(dict(
                key=f"router-risk:{mt.pk}", kind="warning", severity=min(f["severity"] for f in bad),
                title=(f"{mt.name} shows signs of a break-in" if comp else
                       f"{mt.name} scores {sec.get('score')}/100 — {len(bad)} serious finding{'s' if len(bad) != 1 else ''}"),
                body="\n".join(f"- **{f['title']}**" for f in bad[:8]),
                steps=(["Fix what it found (buttons below).", "Change the router's passwords — an intruder may know them.",
                        "Upgrade RouterOS, then run the check again."] if comp else
                       ["Fix the safe ones in one go.", "Look at the rest on the router's Security check."]),
                actions=acts, evidence={"score": sec.get("score"), "grade": sec.get("grade"),
                                        "findings": [f["key"] for f in bad]},
                link=f"/mikrotik/{mt.pk}/security/"))
        lb = mt.balance_state or {}
        down = [x["iface"] for x in lb.get("test", []) if not x.get("ok")]
        if (mt.balance or {}).get("wans") and down:
            out.append(dict(key=f"lb-down:{mt.pk}", kind="warning", severity=3,
                            title=f"{mt.name}: internet line {', '.join(down)} failed its test",
                            body="Load balancing keeps customers online over the other lines, with less speed.",
                            steps=["Check the line's cable, modem and ISP.", "Then press Test on the Load balancing tab."],
                            link=f"/mikrotik/{mt.pk}/balance/"))
    return out


def r_honeypot(now):
    from ..honeypot.analyse import INTENTS, exposure, fixes
    st = HoneypotSettings.get()
    if not st.enabled:
        return [dict(key="honeypot-off", kind="note", severity=5, title="Learn what attackers want: turn on the honeypot",
                     body="Decoy Telnet, SSH, web and MikroTik services record what attackers try — the box then tells "
                          "you what they were after and whether your network is exposed. Nothing they send is ever run.",
                     actions=[_act("honeypot_on", "Turn the honeypot on")], link="/security/honeypot/")]
    out = []
    since = now - datetime.timedelta(hours=24)
    qs = HoneypotSession.objects.filter(started__gte=since, severity__lte=2)
    by_intent = {}
    for s in qs.only("intents", "iocs", "src_ip", "logins")[:2000]:
        for i in s.intents:
            if i in ("recon", "bruteforce"):
                continue
            b = by_intent.setdefault(i, {"n": 0, "ips": set(), "iocs": {"ips": [], "domains": []}, "creds": {}})
            b["n"] += 1
            b["ips"].add(s.src_ip)
            for k in ("ips", "domains"):
                for x in (s.iocs or {}).get(k, []):
                    if x not in b["iocs"][k]:
                        b["iocs"][k].append(x)
            for u, p, *_ in s.logins or []:
                b["creds"][f"{u} / {p}"] = b["creds"].get(f"{u} / {p}", 0) + 1
    for intent, b in sorted(by_intent.items(), key=lambda kv: -kv[1]["n"]):
        it = INTENTS[intent]
        exp = exposure([intent], b["iocs"])
        acts = fixes([intent], b["iocs"])
        for e in exp:
            acts += [{**x, "risk": A.risk(x["action"], x["args"])} for x in e.get("actions", [])]
        exposed = [e for e in exp if e.get("exposed")]
        creds = sorted(b["creds"].items(), key=lambda kv: -kv[1])[:5]
        out.append(dict(
            key=f"honeypot:{intent}", kind="warning" if exposed else "note",
            severity=it["sev"] if exposed else min(4, it["sev"] + 1),
            title=f"Honeypot: {it['title']} — {b['n']} attempt{'s' if b['n'] != 1 else ''} from "
                  f"{len(b['ips'])} address{'es' if len(b['ips']) != 1 else ''} today",
            body=f"{it['what']}\n\n**If it worked here:** {it['impact']}\n\n" +
                 ("**Where you are exposed:**\n" + "\n".join(f"- {e['title']}" for e in exposed) if exposed
                  else "**You are not exposed:** nothing on your network answers this attack; the decoy is all it reached.") +
                 (f"\n\nPasswords it tried most: {', '.join(f'`{c}`' for c, _ in creds)}" if creds else ""),
            steps=(["Close what is exposed (buttons below)."] if exposed else []) +
                  (["Block the download servers it used, so a device that does get infected can't fetch the rest."]
                   if b["iocs"]["ips"] or b["iocs"]["domains"] else []),
            actions=acts[:8], evidence={"attempts": b["n"], "addresses": len(b["ips"]), "iocs": b["iocs"]},
            link=f"/security/honeypot/?intent={intent}"))
    return out


def r_posture(now):
    out = []
    for f in Finding.objects.filter(status="open", severity__lte=2):
        out.append(dict(key=f"posture:{f.key}", kind="warning", severity=f.severity, title=f"The box: {f.title}",
                        body=f.detail, actions=[_act("posture_fix", f.fix_label or "Fix it", key=f.key)] if f.auto_fix else [],
                        link=f.fix_url or "/security/posture/"))
    return out


def r_traffic(now):
    from apps.core.modules import is_enabled
    if not is_enabled("analytics"):
        return [dict(key="analytics-off", kind="note", severity=5, title="See where your traffic goes: turn on traffic analytics",
                     body="Charts, a world map and a live threat map — and the advisor can then spot devices that upload "
                          "too much (a common sign of infection) or hog the line.",
                     actions=[_act("analytics_on", "Turn traffic analytics on")], link="/system/modules/")]
    from apps.analytics import queries
    out = []
    devs = queries.top("device", "24h", "all", 10, now)
    names = queries.device_names([d["key"] for d in devs])
    for d in devs:
        who = (names.get(d["key"]) or {}).get("label") or d["key"]
        if d["up"] > 500e6 and d["up"] > 1.5 * max(d["down"], 1):
            out.append(dict(
                key=f"uploader:{d['key']}", kind="warning", severity=3,
                title=f"{who} uploaded {_gb(d['up'])} in 24 h — more than it downloaded",
                body="Phones and laptops mostly download. Heavy uploads mean backups or video calls — or a bot sending "
                     "spam or flooding others with your line.",
                steps=["Ask who uses the device.", "If nobody knows, quarantine it and look at its Explorer page."],
                actions=[_act("block_ip", f"Quarantine {d['key']} for 24 h", ip=d["key"], minutes=1440,
                              reason="advisor: unusual uploads")],
                evidence={"up": d["up"], "down": d["down"]}, link=f"/analytics/explore/?dim=device&key={d['key']}"))
        elif d["share"] >= 40 and d["bytes"] > 1e9 and len(devs) > 3:
            out.append(dict(
                key=f"hog:{d['key']}", kind="note", severity=4,
                title=f"{who} used {d['share']:.0f}% of all traffic in 24 h ({_gb(d['bytes'])})",
                body="Everyone else shares what is left. A speed limit on its plan, or a member profile with a cap, keeps "
                     "the line fair.", link=f"/analytics/explore/?dim=device&key={d['key']}",
                evidence={"share": d["share"], "bytes": d["bytes"]}))
    t, prev = queries.totals("24h", "all", now), queries.totals("24h", "all", now - datetime.timedelta(hours=24))
    if t["knocks"] > 1000 and t["knocks"] > 3 * max(prev["knocks"], 1):
        out.append(dict(key="knocks-surge", kind="note", severity=4,
                        title=f"{t['knocks']} knocks from the internet today — {t['knocks'] // max(prev['knocks'], 1)}× yesterday",
                        body="A scan wave is going on. The firewall drops these; the World map shows where they come from.",
                        link="/analytics/map/"))
    return out


RULES = (r_attackers, r_routers, r_honeypot, r_posture, r_traffic)


# ---------------------------------------------------------------------- keeping the list
def scan(now=None):
    now = now or timezone.now()
    cands = []
    for rule in RULES:
        try:
            cands += rule(now)
        except Exception:
            log.exception("advisor rule %s", rule.__name__)
    seen, new, updated = set(), 0, 0
    for c in cands:
        seen.add(c["key"])
        last = Advice.objects.filter(key=c["key"], source="advisor").order_by("-created").first()
        fields = {k: c.get(k, d) for k, d in (("kind", "note"), ("severity", 4), ("title", ""), ("body", ""),
                                               ("steps", []), ("actions", []), ("evidence", {}), ("link", ""))}
        if last and last.status == "open":
            done = {(a["action"], str(sorted(a["args"].items()))) for a in last.actions if a.get("done")}
            for a in fields["actions"]:
                if (a["action"], str(sorted(a["args"].items()))) in done:
                    a["done"] = True
            for k, v in fields.items():
                setattr(last, k, v)
            last.seen_at = now
            last.save()
            updated += 1
            continue
        if last and last.status == "dismissed" and last.closed_at and now - last.closed_at < QUIET \
                and fields["severity"] >= last.severity:
            continue
        Advice.objects.create(key=c["key"], source="advisor", created_by="advisor", seen_at=now, **fields)
        new += 1
    closed = 0
    for a in Advice.objects.filter(source="advisor", status="open").exclude(key__in=seen):
        a.status, a.closed_by, a.closed_at = "done", "advisor (no longer seen)", now
        a.save(update_fields=["status", "closed_by", "closed_at", "updated"])
        closed += 1
    return {"new": new, "updated": updated, "closed": closed}


def take(advice, index, by):
    """Press one of the advice's buttons."""
    try:
        act = advice.actions[int(index)]
    except (IndexError, ValueError, TypeError):
        raise A.ActionError("No such action.")
    msg = A.run(act["action"], act.get("args") or {}, by=by)
    act["done"], act["result"], act["by"] = True, msg[:300], by
    advice.actions = list(advice.actions)
    if all(a.get("done") for a in advice.actions if a.get("action") != "open"):
        advice.status, advice.closed_by, advice.closed_at = "done", by, timezone.now()
    advice.save()
    return msg


def counts():
    q = Advice.objects.filter(status="open")
    return {"warnings": q.filter(kind="warning").count(), "notes": q.filter(kind="note").count(),
            "critical": q.filter(severity__lte=2).count()}
