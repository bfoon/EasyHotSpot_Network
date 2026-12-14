"""Which rule decides a request: plain data in, a decision out (no Django, no I/O)."""
import datetime

from ..catalog import CATEGORIES, category_of, matches

PASS = {"action": "pass", "rule": None, "kbps": 0, "cache": True}


class Policy:
    def __init__(self, rules):
        self.rules = [r for r in rules or []]
        for r in self.rules:
            doms = list(r.get("sites") or [])
            for c in r.get("categories") or []:
                doms += CATEGORIES.get(c, ("", "", "", []))[3]
            r["_domains"] = doms
            r["_any_site"] = not doms

    def decide(self, who, host, now=None):
        """The first rule (in order) that covers this person, this site and this moment decides."""
        now = now or datetime.datetime.now()
        host = (host or "").lower()
        for r in self.rules:
            if not _who(r, who) or not _when(r, now):
                continue
            if not r["_any_site"] and not any(matches(host, d) for d in r["_domains"]):
                continue
            a = r["action"]
            if a == "block":
                return {"action": "block", "rule": r, "kbps": 0, "cache": True}
            if a == "limit":
                return {"action": "limit", "rule": r, "kbps": max(8, int(r.get("kbps") or 0)), "cache": True}
            if a == "nocache":
                return {"action": "pass", "rule": r, "kbps": 0, "cache": False}
            return {"action": "pass", "rule": r, "kbps": 0, "cache": True}     # allow: stop looking
        return PASS


def _who(r, who):
    w = r.get("who") or "everyone"
    kind = who.get("kind") or ""
    if w == "everyone":
        return True
    if w == "customers":
        return kind in ("voucher", "member", "trial")
    if w == "trial":
        return kind == "trial"
    if w == "vouchers":
        return kind == "voucher"
    if w == "members":
        return kind == "member"
    if w == "plans":
        return bool(who.get("plan")) and str(who["plan"]) in r.get("plans", [])
    if w == "networks":
        return bool(who.get("network")) and str(who["network"]) in r.get("networks", [])
    if w == "office":
        return who.get("zone") not in ("hotspot", None) or bool(who.get("user"))
    if w == "staff":
        return bool(who.get("staff"))
    return False


def _when(r, now):
    days = r.get("days") or []
    if days and now.weekday() not in days:
        return False
    s, e = r.get("start"), r.get("end")
    if s and e:
        t = now.strftime("%H:%M")
        return s <= t < e if s <= e else (t >= s or t < e)       # 22:00–06:00 crosses midnight
    return True


def category(host):
    return category_of(host)
