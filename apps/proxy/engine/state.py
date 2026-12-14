"""What the engine keeps in memory between database rounds: who is behind an address, and the counts so far.

The service (apps/proxy/service.py) fills `Who` from the database every few seconds and empties `Counts`
into it; the engine itself never waits for the database."""
import ipaddress
import time

from ..catalog import category_of, site_of


class Who:
    def __init__(self):
        self.sessions = {}        # ip → {"kind", "person", "plan", "network"}
        self.networks = []        # [(ip_network, id, zone)]

    def update(self, sessions, networks):
        self.sessions = sessions
        self.networks = [(ipaddress.ip_network(n, strict=False), str(i), z) for n, i, z in networks]

    def lookup(self, ip):
        s = self.sessions.get(ip)
        out = {"ip": ip, "kind": "", "person": "", "plan": None, "network": None, "zone": None, "staff": False,
               "user": None}
        if s:
            out.update(s)
        try:
            a = ipaddress.ip_address(ip)
            for net, nid, zone in self.networks:
                if a in net:
                    out["network"] = out["network"] or nid
                    out["zone"] = zone
                    break
        except ValueError:
            pass
        return out


class Counts:
    def __init__(self, log_sites=True, log_people=True):
        self.log_sites, self.log_people = log_sites, log_people
        self.reset()
        self.total = {"requests": 0, "bytes": 0, "cached": 0, "blocked": 0}
        self.started = time.time()

    def reset(self):
        self.sites = {}           # site → [requests, bytes, cached, blocked, limited, category]
        self.people = {}          # (person, site) → [bytes, requests]
        self.rules = {}           # rule id → hits
        self.credits = {}         # ip → bytes from the cache
        self.recent = []

    def add(self, who, host, *, bytes_=0, cached=0, action="pass", rule=None, requests=1):
        site = site_of(host) or (who or {}).get("dst") or "?"
        if self.log_sites:
            s = self.sites.get(site)
            if s is None:
                s = self.sites[site] = [0, 0, 0, 0, 0, category_of(host or "")]
            s[0] += requests
            s[1] += bytes_
            s[2] += cached
            s[3] += 1 if action == "block" else 0
            s[4] += 1 if action == "limit" else 0
        if self.log_people and who and who.get("person"):
            p = self.people.setdefault((who["person"], site), [0, 0])
            p[0] += bytes_
            p[1] += requests
        if rule:
            self.rules[rule["id"]] = self.rules.get(rule["id"], 0) + 1
        if cached and who and who.get("kind") in ("voucher", "member", "trial"):
            self.credits[who["ip"]] = self.credits.get(who["ip"], 0) + cached
        self.total["requests"] += requests
        self.total["bytes"] += bytes_
        self.total["cached"] += cached
        self.total["blocked"] += 1 if action == "block" else 0

    def log(self, who, host, path, kind, action, rule=None, status=0, bytes_=0, ms=0):
        if len(self.recent) < 5000:
            self.recent.append({"at": time.time(), "client": who.get("ip", ""),
                                "person": who.get("person", "") if self.log_people else "",
                                "site": (host or who.get("dst") or "?")[:160], "path": (path or "")[:200],
                                "kind": kind, "action": action, "rule": (rule or {}).get("name", "")[:80],
                                "status": status, "bytes": bytes_, "ms": int(ms)})

    def drain(self):
        out = {"sites": self.sites, "people": self.people, "rules": self.rules, "credits": self.credits,
               "recent": self.recent}
        self.reset()
        return out
