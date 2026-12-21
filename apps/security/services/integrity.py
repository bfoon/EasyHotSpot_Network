"""Trojans, rootkits and tampering on the box itself (Shield › Malware protection › The box itself).

Every 6 hours the root helper reads what an intruder changes (agent/antimalware.cmd_malware_hunt) and this compares
it with what the box should look like:

* system files that let people in or start programs — sudoers, SSH settings and login keys, users, cron, systemd,
  /usr/local/bin, ld.so.preload (the classic rootkit hook): the first hunt learns them; afterwards a change or a new
  one is reported until an admin accepts it;
* EasyHotSpot's own code: compared with what the updater installed — after an update the code is learnt again, a
  change between updates is tampering;
* always suspicious, no learning: programs running from /tmp or /dev/shm, crypto-miners, a second uid-0 user,
  set-uid programs in temporary or home folders;
* new listening ports, and decoy files (ransomware on the box encrypts them first).
"""
import logging
import os

from django.utils import timezone

log = logging.getLogger("ehs.security.integrity")
FILE_KINDS = ("file", "unit", "cron", "key")
ALWAYS = ("proc", "uid0", "suid")


def settings():
    from .antimalware import settings as s
    return s()


def _agent():
    from agent import client
    return client


def canary_dirs():
    dirs = ["/root", "/srv", "/var/backups"]
    try:
        from apps.files.models import Drive
        dirs += [str(d.root) for d in Drive.objects.all()]
    except Exception:                                      # noqa: BLE001
        pass
    try:
        dirs += [os.path.join("/home", n) for n in os.listdir("/home")]
    except OSError:
        pass
    return dirs


def plant(dirs=None):
    s = settings()
    got = _agent().call("canary_plant", dirs=dirs or canary_dirs(), timeout=60) or {}
    s.canaries = {p: h for p, h in got.items() if h}
    s.save(update_fields=["canaries", "updated"])
    return s.canaries


def hunt(report=None):
    """Run the hunt (or compare a report given), update the baseline, alert on what is new. → summary"""
    from ..models import IntegrityItem
    s = settings()
    if report is None:
        if not s.canaries:
            try:
                plant()
                s.refresh_from_db()
            except Exception:                              # noqa: BLE001 - decoys are a bonus, the hunt goes on
                log.info("could not plant the decoy files", exc_info=True)
        report = _agent().call("malware_hunt", canaries=s.canaries, timeout=600)
    first = not IntegrityItem.objects.exists()
    now = timezone.now()
    seen, fresh = set(), []

    def see(kind, path, sha="", info=None, sev=3, learn=True):
        seen.add((kind, path))
        it = IntegrityItem.objects.filter(kind=kind, path=path[:500]).first()
        if it is None:
            state = "ok" if (first and learn) else "new"
            it = IntegrityItem.objects.create(kind=kind, path=path[:500], sha=sha if state == "ok" else "", seen_sha=sha,
                                              info=info or {}, state=state, severity=sev,
                                              noticed_at=None if state == "ok" else now)
            if state != "ok":
                fresh.append(it)
            return it
        changed = sha != it.sha if learn else False
        it.seen_sha, it.info, it.severity = sha, info or {}, sev
        if it.accepted_at and it.state == "ok" and not learn:
            pass                                           # an admin said this one is fine
        elif changed and it.state == "ok":
            it.state, it.noticed_at = ("changed" if it.sha else "new"), now
            fresh.append(it)
        elif not changed and learn and it.state in ("changed", "gone", "new") and it.sha:
            it.state = "ok"                                # back to what it was
        elif it.state == "gone":
            it.state, it.noticed_at = "new", now
            fresh.append(it)
        it.save()
        return it

    for path, m in (report.get("files") or {}).items():
        see(m.get("kind", "file"), path, m.get("sha", ""), {k: m.get(k) for k in ("size", "mode", "uid", "mtime")},
            int(m.get("sev") or 3))
    _code(report)
    for p in report.get("procs") or []:
        sev = 1 if any("miner" in w for w in p["why"]) else 2
        see("proc", p["exe"], "", {"pid": p["pid"], "cmd": p["cmd"], "why": p["why"]}, sev, learn=False)
    for name in report.get("uid0") or []:
        see("uid0", name, "", {"why": "a second user with root's powers"}, 1, learn=False)
    for u in report.get("users") or []:
        see("user", u["name"], f"{u['uid']}:{u['shell']}", u, 2)
    for p in report.get("suid") or []:
        see("suid", p, "", {"why": "runs with its owner's powers, in a folder anyone can write"}, 1, learn=False)
    for pt in report.get("ports") or []:
        if pt["addr"] in ("127.0.0.1", "::1", "127.0.0.53", "127.0.0.54"):
            continue
        see("port", f"{pt['proto']}/{pt['port']} {pt['process']}".strip(), "", pt, 3)
    for path, sha in (report.get("canaries") or {}).items():
        want = (s.canaries or {}).get(path)
        if want and sha != want:
            seen.add(("canary", path))
            it, _ = IntegrityItem.objects.get_or_create(kind="canary", path=path[:500], defaults={"sha": want})
            if it.state == "ok":
                it.state, it.seen_sha, it.severity, it.noticed_at = "changed", sha or "", 1, now
                it.info = {"why": "a decoy file was encrypted, changed or deleted — ransomware on the box itself?"}
                it.save()
                fresh.append(it)
    # what disappeared (the rest of the always-suspicious ones are simply gone: fine)
    for it in IntegrityItem.objects.exclude(state="gone").exclude(kind="canary"):
        if (it.kind, it.path) in seen:
            continue
        if it.kind in ALWAYS or it.kind == "port":
            if not it.accepted_at:
                it.delete()                                # it stopped / closed: nothing left to look at
        elif it.kind in FILE_KINDS + ("user",) and it.sha:
            it.state, it.noticed_at, it.severity = "gone", now, max(it.severity, 3)
            it.save(update_fields=["state", "noticed_at", "severity", "updated"])
    summary = {"at": now.isoformat(), "first": first, "new": len(fresh),
               "open": IntegrityItem.objects.exclude(state="ok").count(), "procs": len(report.get("procs") or []),
               "version": report.get("version", "")}
    s.last_hunt, s.last_hunt_at = summary, now
    s.save(update_fields=["last_hunt", "last_hunt_at", "updated"])
    alerts = [i for i in fresh if not first or i.kind in ALWAYS]
    if alerts:
        _report(alerts)
    return summary


def _code(report):
    """EasyHotSpot's code: learnt again after each update, a change between updates is tampering."""
    from ..models import IntegrityItem
    app = report.get("app") or {}
    if not app:
        return
    version = report.get("version") or ""
    it = IntegrityItem.objects.filter(kind="code", path="/opt/easyhotspot").first()
    if it is None or (it.info or {}).get("version") != version:
        IntegrityItem.objects.update_or_create(kind="code", path="/opt/easyhotspot", defaults={
            "sha": version or "learnt", "seen_sha": version, "state": "ok", "severity": 2,
            "info": {"version": version, "hashes": app, "files": len(app)}, "noticed_at": None})
        return
    known = (it.info or {}).get("hashes") or {}
    changed = sorted(p for p, h in app.items() if known.get(p) not in (None, h))
    added = sorted(p for p in app if p not in known and p.endswith((".py", ".sh")))
    if changed or added:
        if it.state == "ok":
            it.state, it.noticed_at = "changed", timezone.now()
            it.info = {**it.info, "changed": changed[:50], "added": added[:50]}
            it.save()
            _report([it])
    elif it.state == "changed":
        it.state = "ok"
        it.save(update_fields=["state", "updated"])


TITLES = {"file": "System file", "unit": "Startup service", "cron": "Scheduled job", "key": "Login key", "user": "User",
          "proc": "Suspicious program", "uid0": "Second root user", "suid": "Set-uid program", "port": "Listening port",
          "canary": "Decoy file", "code": "EasyHotSpot code"}


def describe(it):
    word = {"changed": "changed", "new": "new", "gone": "gone", "ok": "as expected"}[it.state]
    return f"{TITLES.get(it.kind, it.kind)} {word}: {it.path}"


def _report(items):
    from .ingest import record
    worst = min(i.severity for i in items)
    for it in items[:20]:
        try:
            record({"source": "malware", "severity": it.severity, "category": "Integrity", "signature": describe(it)[:255],
                    "raw": {"item": str(it.pk), "kind": it.kind, "info": it.info if it.kind != "code" else
                            {k: v for k, v in it.info.items() if k != "hashes"}}}, score=False, correlate=False)
        except Exception:                                  # noqa: BLE001
            log.exception("integrity event")
    if worst <= 2:
        try:
            from apps.monitoring.services import notify
            lines = "; ".join(describe(i) for i in sorted(items, key=lambda i: i.severity)[:5])
            notify("critical" if worst == 1 else "warning", "security", f"The box changed: {len(items)} finding(s)",
                   f"{lines}. If you did not do this, check Shield › Malware protection.", dedupe_minutes=0)
        except Exception:                                  # noqa: BLE001
            log.exception("integrity alert")


def accept(it, by):
    """An admin made this change (or the finding is fine): it becomes the expected state."""
    it.sha = it.seen_sha or it.sha
    if it.kind == "code":
        it.info = {k: v for k, v in it.info.items() if k not in ("changed", "added")}
        it.info["accepted_change"] = True
    it.state, it.accepted_by, it.accepted_at = "ok", by[:150], timezone.now()
    if it.kind == "canary":
        it.delete()
        plant()
        return None
    it.save()
    return it


def learn_all(by):
    """Take the box as it is now as the expected state (after a planned change)."""
    from ..models import IntegrityItem
    n = 0
    for it in IntegrityItem.objects.exclude(state="ok"):
        if it.state == "gone":
            it.delete()
        else:
            accept(it, by)
        n += 1
    IntegrityItem.objects.filter(kind="code").delete()
    return n


def stop(it, by):
    """A suspicious program: stop it and hold its file (agent)."""
    if it.kind != "proc":
        raise ValueError("Only a running program can be stopped.")
    out = _agent().call("malware_stop", pid=(it.info or {}).get("pid"), exe=it.path, timeout=60) or {}
    if out.get("held"):
        from ..models import Quarantine
        from .antimalware import _report as report_q
        q = Quarantine.objects.create(name=os.path.basename(it.path)[:255], path=it.path[:500], verdict="infected",
                                      signature="stopped by the hunt: " + ", ".join(it.info.get("why") or [])[:150],
                                      engine="hunt", where="system", stored=out["held"])
        report_q(q)
    it.info = {**it.info, "stopped_by": by, "stopped_at": timezone.now().isoformat(), "held": out.get("held", "")}
    it.state = "ok"
    it.accepted_by, it.accepted_at = by[:150], timezone.now()
    it.save()
    return out


def system_scan():
    """The virus engine over the box's own folders; what it finds is held (agent) and listed in the quarantine."""
    from ..models import Quarantine
    from .antimalware import _report as report_q
    s = settings()
    out = _agent().call("av_scan_system", timeout=3700) or {}
    for x in out.get("found") or []:
        q = Quarantine.objects.create(name=os.path.basename(x["path"])[:255], path=x["path"][:500], sha256=x.get("sha256", ""),
                                      size=x.get("size") or 0, verdict="infected", signature=x["signature"][:200],
                                      engine="clamav", where="system", stored=x.get("stored", ""),
                                      status="held" if x.get("moved") else "released")
        report_q(q)
    s.last_system_scan_at = timezone.now()
    s.save(update_fields=["last_system_scan_at", "updated"])
    return {"found": len(out.get("found") or []), "scanned": out.get("scanned") or [], "error": out.get("error", "")}
