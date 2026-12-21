"""Country blocking: the firewall table ``inet ehs_geo`` (engine/geoblock.py renders it).

* ``geo_apply(spec)`` loads it at once — no Apply, and an Apply of the main firewall never takes it away. The same
  countries again: nothing reloaded; only the always-allowed addresses changed: just that set is refilled (a big
  country is tens of thousands of ranges — never reloaded for an admin's new address).
* ``geo_status()`` → what each rule stopped since it was loaded (packets).
* The spec is kept in the agent's state: at start (a reboot, a power cut) the table comes back with the rest.
"""
import hashlib
import json
import logging
import time

log = logging.getLogger("ehs.agent")

LOCK_FREE = {"geo_status"}
OWN = {"geo_apply": "geo"}


def _key(spec):
    core = {k: v for k, v in (spec or {}).items() if k != "allow"}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _wanted(spec):
    return bool(spec.get("on") and ([r for r in spec.get("rules") or [] if r.get("in") or r.get("out")]
                                    or ((spec.get("only") or {}).get("ccs"))))


def _loaded(self):
    from engine.geoblock import TABLE
    rc, _, _ = self.runner.run(f"nft list chain inet {TABLE} knock >/dev/null 2>&1", timeout=20)
    return rc == 0


def cmd_geo_apply(self, spec, force=False):
    """spec: see engine/geoblock.render. → {"changed", "loaded", "rules", "bytes"}"""
    from engine import geoblock
    spec = dict(spec or {})
    key, allow = _key(spec), sorted(set(geoblock._allow(spec.get("allow"))))
    old = self.state.get("geo") or {}
    wanted = _wanted(spec)
    loaded = _loaded(self)
    if not force and old.get("key") == key and loaded == wanted:
        if not wanted or old.get("allow") == allow:
            return {"changed": False, "loaded": loaded}
        script = (f"flush set inet {geoblock.TABLE} allow\n"
                  f"add element inet {geoblock.TABLE} allow {{ {', '.join(allow)} }}\n")
    elif not wanted and not loaded:
        script = ""
    else:
        script = geoblock.render(spec)
    if script:
        t0 = time.monotonic()
        rc, _, err = self.runner.run("nft -f -", input_text=script, timeout=240)
        if rc != 0:
            raise RuntimeError(f"country blocks not loaded: {(err or '').strip()[:300]}")
        log.info("country blocks: %d rules loaded in %.1f s (%d KB)", len(spec.get("rules") or []),
                 time.monotonic() - t0, len(script) // 1024)
    self.state["geo"] = {"spec": spec, "key": key, "allow": allow, "at": time.time()}
    self._save()
    return {"changed": bool(script), "loaded": wanted, "rules": len(spec.get("rules") or []), "bytes": len(script)}


def cmd_geo_status(self):
    """What each rule stopped since the table was loaded: {"loaded", "counters": {"CN:in": packets, …}, "at"}."""
    from engine import geoblock
    if not _loaded(self):
        return {"loaded": False, "counters": {}, "at": None}
    docs = []
    for chain in ("knock", "going"):
        rc, out, _ = self.runner.run(f"nft -j list chain inet {geoblock.TABLE} {chain}", timeout=20)
        if rc == 0:
            docs.append(out)
    return {"loaded": True, "counters": geoblock.counters(docs), "at": (self.state.get("geo") or {}).get("at")}


def restore(self):
    """At start: the country blocks back, as they were."""
    spec = (self.state.get("geo") or {}).get("spec")
    if not spec:
        return
    try:
        cmd_geo_apply(self, spec, force=True)
    except Exception:                                   # noqa: BLE001 - the rest of the box comes back regardless
        log.exception("country blocks not restored")


COMMANDS = {"cmd_geo_apply": cmd_geo_apply, "cmd_geo_status": cmd_geo_status}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
    agent_cls._restore_geo = restore
