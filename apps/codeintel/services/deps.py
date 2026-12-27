"""The libraries a project stands on, and whether one has a known hole. The versions come from its own lock files; the holes
from OSV.dev, the open database behind GitHub's and PyPI's own warnings. It is told names and versions, never code."""
import json
import re

import requests
from django.core.cache import cache

from .rules import found

API = "https://api.osv.dev/v1"
LEVEL = {"CRITICAL": "critical", "HIGH": "high", "MODERATE": "medium", "MEDIUM": "medium", "LOW": "low"}


class Offline(Exception):
    pass


def _json(text):
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def read(path, text):
    """→ [(ecosystem, name, version, line)] of one file; version "" when the file leaves it open"""
    name, out = path.rsplit("/", 1)[-1], []

    def line(word):
        i = text.find(word)
        return text.count("\n", 0, i) + 1 if i >= 0 else 1
    if re.fullmatch(r"requirements[\w.-]*\.txt|constraints[\w.-]*\.txt", name) or "/requirements/" in "/" + path and name.endswith(".txt"):
        for i, ln in enumerate(text.split("\n"), 1):
            m = re.match(r"\s*([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*(?:(==|===)\s*([\w.!+-]+))?", ln.split("#")[0])
            if m and not ln.strip().startswith(("-", "git+", "http")) and ln.strip() and not re.search(r"@\s*(git|http)", ln):
                out.append(("PyPI", m.group(1), m.group(3) or "", i))
    elif name in ("poetry.lock", "uv.lock", "Cargo.lock"):
        for m in re.finditer(r"\[\[package\]\]\s*\nname = \"([^\"]+)\"\s*\nversion = \"([^\"]+)\"", text):
            out.append(("crates.io" if name == "Cargo.lock" else "PyPI", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 2))
    elif name == "Pipfile.lock":
        d = _json(text)
        for sec in ("default", "develop"):
            for k, v in (d.get(sec) or {}).items():
                if isinstance(v, dict) and str(v.get("version", "")).startswith("=="):
                    out.append(("PyPI", k, v["version"][2:], line(f'"{k}"')))
    elif name in ("package-lock.json", "npm-shrinkwrap.json"):
        d = _json(text)
        for k, v in (d.get("packages") or {}).items():
            if k and isinstance(v, dict) and v.get("version") and not v.get("link"):
                out.append(("npm", v.get("name") or k.rsplit("node_modules/", 1)[-1], v["version"], line(f'"{k}"')))
        if not d.get("packages"):
            def deep(x, n=0):
                for k, v in (x.get("dependencies") or {}).items():
                    if isinstance(v, dict) and v.get("version"):
                        out.append(("npm", k, v["version"], line(f'"{k}"')))
                        if n < 20:
                            deep(v, n + 1)
            deep(d)
    elif name == "yarn.lock":
        for m in re.finditer(r"(?m)^\"?((?:@[\w.-]+/)?[\w.-]+)@[^\n]*:\n\s+version:?\s+\"?([\w.+-]+)", text):
            out.append(("npm", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1))
    elif name == "pnpm-lock.yaml":
        for m in re.finditer(r"(?m)^\s+['\"]?/?((?:@[\w.-]+/)?[\w.-]+)[@/](\d[\w.+-]*)(?:\([^)]*\))*['\"]?:\s*$", text):
            out.append(("npm", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1))
    elif name == "composer.lock":
        d = _json(text)
        for v in (d.get("packages") or []) + (d.get("packages-dev") or []):
            if isinstance(v, dict) and v.get("name"):
                out.append(("Packagist", v["name"], str(v.get("version", "")).lstrip("v"), line(f'"{v["name"]}"')))
    elif name == "go.mod":
        for m in re.finditer(r"(?m)^\s*(?:require\s+)?([\w.-]+\.[\w./-]+)\s+v([\w.+-]+)", text):
            out.append(("Go", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1))
    elif name == "Gemfile.lock":
        for m in re.finditer(r"(?m)^    ([\w.-]+) \(([\w.]+)\)$", text):
            out.append(("RubyGems", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1))
    elif name == "pubspec.lock":
        for m in re.finditer(r"(?m)^  ([\w]+):\n(?:    .*\n)*?    version: \"([^\"]+)\"", text):
            out.append(("Pub", m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1))
    return out


NAMES = re.compile(r"(^|/)(requirements[\w.-]*\.txt|constraints[\w.-]*\.txt|requirements/[\w.-]+\.txt|poetry\.lock|uv\.lock|Cargo\.lock|Pipfile\.lock|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|composer\.lock|go\.mod|Gemfile\.lock|pubspec\.lock)$")


def _ask(method, url, **kw):
    try:
        r = requests.request(method, url, timeout=(6, 30), **kw)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as e:
        raise Offline(type(e).__name__) from None


def _num(v):
    return [int(x) for x in re.findall(r"\d+", v.split("-")[0].split("+")[0])[:4]]


def holes(libs):
    """{(ecosystem, name, version): [advisory]} — each: id, cve, level, say, fixed, link. Kept for a day (one advisory: a week)."""
    out, ask = {}, []
    for lib in dict.fromkeys(x[:3] for x in libs if x[2]):
        key = "osv:" + re.sub(r"[^\w.@/-]", "_", "|".join(lib))[:200]
        got = cache.get(key)
        if got is None:
            ask.append((lib, key))
        else:
            out[lib] = got
    for i in range(0, len(ask), 500):
        part = ask[i:i + 500]
        res = _ask("POST", f"{API}/querybatch", json={"queries": [{"package": {"ecosystem": e, "name": n}, "version": v} for (e, n, v), _k in part]})
        for (lib, key), r in zip(part, res.get("results") or []):
            ids = [v["id"] for v in (r or {}).get("vulns") or [] if isinstance(v, dict) and v.get("id")]
            cache.set(key, ids, 86400)
            out[lib] = ids
    full = {}
    for lib, ids in out.items():
        seen, rows = set(), []
        for vid in ids[:40]:
            a = cache.get(f"osv:v:{vid}")
            if a is None:
                a = _ask("GET", f"{API}/vulns/{vid}")
                a = {k: a.get(k) for k in ("id", "aliases", "summary", "details", "affected", "database_specific", "severity", "withdrawn")}
                a["details"] = (a.get("details") or "")[:600]
                cache.set(f"osv:v:{vid}", a, 7 * 86400)
            names = {vid, *(a.get("aliases") or [])}
            if a.get("withdrawn") or names & seen:
                continue
            seen |= names
            fixed = []
            for f in a.get("affected") or []:
                if (f.get("package") or {}).get("name", "").lower() == lib[1].lower():
                    fixed += [e["fixed"] for g in f.get("ranges") or [] if g.get("type") != "GIT" for e in g.get("events") or [] if e.get("fixed")]
            up = sorted((v for v in set(fixed) if _num(v) > _num(lib[2])), key=_num)
            lv = LEVEL.get(str((a.get("database_specific") or {}).get("severity", "")).upper(), "")
            rows.append({"id": vid, "cve": next((x for x in sorted(names) if x.startswith("CVE-")), ""), "level": lv or "medium", "say": (a.get("summary") or a["details"].split("\n")[0] or vid)[:200],
                         "fixed": up[0] if up else "", "link": f"https://osv.dev/vulnerability/{vid}"})
        if rows:
            full[lib] = rows
    return full


def look(files, online=True):
    """→ (findings, {"libs", "open", "bad", "say"})"""
    libs = []
    for path, text in files.items():
        libs += [(*x, path) for x in read(path, text)]
    info = {"libs": len({x[:2] for x in libs}), "open": len({x[1] for x in libs if not x[2]}), "bad": 0, "say": "", "list": [{"name": n, "version": v, "eco": e} for e, n, v, _l, _p in libs[:400]]}
    if not libs or not online:
        info["say"] = "" if online else "switched off"
        return [], info
    try:
        bad = holes(libs)
    except Offline as e:
        info["say"] = f"The list of known holes could not be reached ({e}). The libraries are looked at again with the next check."
        return None, info
    rows, seen, order = [], set(), ("critical", "high", "medium", "low")
    for e, n, v, line, path in libs:
        hs = bad.get((e, n, v))
        if not hs or (e, n, v) in seen:
            continue
        seen.add((e, n, v))
        hs = sorted(hs, key=lambda h: order.index(h["level"]))
        to = sorted({h["fixed"] for h in hs if h["fixed"]}, key=_num)
        rows.append(found("dep", path, line, f"{n} {v}", "sure", source="library", level=hs[0]["level"], title=f"{n} {v} has {len(hs)} known hole{'s' if len(hs) > 1 else ''}",
                          why="; ".join(f"{h['cve'] or h['id']}: {h['say']}" for h in hs[:4]) + (f"; and {len(hs) - 4} more" if len(hs) > 4 else ""),
                          how=f"Go to {n} {to[-1]} or newer, then run your tests." if to else "There is no repaired version yet: see whether you can do without it.", links=[{"id": h["cve"] or h["id"], "url": h["link"]} for h in hs[:8]]))
    info["bad"] = len(rows)
    return rows, info
