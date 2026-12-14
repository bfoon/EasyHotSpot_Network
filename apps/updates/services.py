"""
Automatic updates, appliance side (runs as the web/worker user — never touches code itself).

check()     asks GitHub for the newest commit on the branch, reads what it changes and how urgent it is
stage()     asks the agent to let the root updater download it (into a folder only root can write)
install()   asks the agent to start the root updater: snapshot, install, migrate, restart, self-test
tick()      every 5 minutes (Celery beat): follow the updater, check when due, install in the window

Where updates come from is fixed in the code (engine/update_source.py), not on a page: the Updates page shows no
repository, and the root agent refuses any other. Only the developer moves the boxes elsewhere.

How urgent an update is comes from the newest commit message or an optional update.json in the repo:
    [urgent] / [immediate] / [hotfix]   restart needed now: download at once and ask the admin to restart
    [security]                          the same, labelled as a security fix
    [reboot]                            reboot the box instead of restarting services
    [skip update] / [no update]         this commit is not offered to boxes
update.json: {"urgency": "normal|immediate|security", "restart": "services|reboot", "title": "…", "notes": "…"}

Approved by TapTap: once TapTap approves updates (its check-in answer carries {"updates": {"approval": true, …}},
apps/taptap/license.py), the box installs only the version TapTap approved for it — test boxes first, then early ones,
then every box — never the newest commit on its own. The code still comes straight from the box's update source,
checked file by file. TapTap's kind (hotfix, security fix, update, patch, other) sets how urgent it is, and its words
are the release notes. No approval yet: the box waits. A developer box opts out with EHS_UPDATE_APPROVAL=off in
/etc/easyhotspot/ehs.env, and a box whose update source is not the official one never asks TapTap.
"""
import base64
import datetime
import http.client
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.utils import timezone

from agent import client as agent
from engine import update_source

from .models import Release, UpdateRun, UpdateSettings

log = logging.getLogger("ehs.updates")
UPD = os.environ.get("EHS_UPDATES", "/var/lib/easyhotspot-updates")
API = os.environ.get("EHS_UPDATE_API", "https://api.github.com")
TAGS_URGENT = ("[urgent]", "[immediate]", "[hotfix]", "[restart now]")


class UpdateError(ValueError):
    pass


# ---------------------------------------------------------------- facts
def installed():
    try:
        with open(os.path.join(settings.BASE_DIR, "RELEASE.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def updater_status():
    try:
        with open(os.path.join(UPD, "status.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def log_tail(path, lines=200):
    if not path or not str(path).startswith(UPD):
        return ""
    try:
        with open(path, errors="replace") as f:
            return update_source.redact("".join(f.readlines()[-lines:]))
    except OSError:
        return ""


def source():
    """The one place updates come from (engine/update_source.py; a developer's box: EHS_UPDATE_* in ehs.env)."""
    return update_source.source()


def gh(path, s=None, timeout=20):
    """GitHub API call.  `s` is kept for older callers: the source and its token never come from the database."""
    src = source()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"EasyHotSpot/{settings.VERSION}",
               "X-GitHub-Api-Version": "2022-11-28"}
    if src["token"]:
        headers["Authorization"] = f"Bearer {src['token']}"
    req = urllib.request.Request(API.rstrip("/") + path, headers=headers)
    where = f"{src['repo']} (branch {src['branch']})" if src["developer"] else "The update source"
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except http.client.HTTPException as e:          # connection dropped mid-answer (slow / flaky uplink)
        raise UpdateError(f"GitHub connection broke off ({e.__class__.__name__}) — try again")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError(f"{where} was not found — the box tries again at its next check")
        if e.code == 403 and "rate limit" in (e.read() or b"").decode(errors="replace").lower():
            raise UpdateError("GitHub's limit for this internet address was reached — the box tries again later by itself")
        raise UpdateError(f"GitHub answered {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise UpdateError(f"cannot reach GitHub: {getattr(e, 'reason', e)}")


def classify(message, manifest=None):
    m = (message or "").lower()
    manifest = manifest or {}
    urgency = manifest.get("urgency")
    if urgency not in ("normal", "immediate", "security"):
        urgency = "security" if "[security]" in m else "immediate" if any(t in m for t in TAGS_URGENT) else "normal"
    restart = manifest.get("restart") if manifest.get("restart") in ("services", "reboot") else (
        "reboot" if "[reboot]" in m else "")
    skip = "[skip update]" in m or "[no update]" in m
    return urgency, restart, skip


def _title(message):
    first = (message or "").strip().splitlines()[0] if message else "Update"
    return re.sub(r"\s*\[(urgent|immediate|hotfix|security|reboot|restart now)\]\s*", " ", first, flags=re.I).strip()[:200]


def next_window(s=None, now=None):
    s = s or UpdateSettings.get()
    now = timezone.localtime(now or timezone.now())
    w = now.replace(hour=s.window.hour, minute=s.window.minute, second=0, microsecond=0)
    if w + datetime.timedelta(minutes=30) <= now:       # inside today's 30-minute slot still counts as today
        w += datetime.timedelta(days=1)
    return w


# ---------------------------------------------------------------- approval
KIND_URGENCY = {"hotfix": "immediate", "security": "security"}


def approval():
    """TapTap's word on updates for this box ({target, recalled, reviewing}) — or None when TapTap does not approve
    updates for it (TapTap never said so, a developer opted out, or the box follows another update source)."""
    if os.environ.get("EHS_UPDATE_APPROVAL", "").lower() in ("off", "0", "no"):
        return None
    if not update_source.same_repo(source()["repo"], update_source.REPO):
        return None
    try:
        from apps.taptap.models import FleetCheckin
        fc = FleetCheckin.objects.filter().only("updates").first()
    except Exception:
        return None
    upd = fc.updates if fc and isinstance(fc.updates, dict) else {}
    return upd if upd.get("approval") else None


def approved_sha():
    appr = approval()
    return ((appr or {}).get("target") or {}).get("sha") if appr is not None else None


def recalled():
    """The version this box runs was recalled by TapTap."""
    appr = approval()
    sha = installed().get("sha") or ""
    return bool(appr and sha and sha in (appr.get("recalled") or []))


# ---------------------------------------------------------------- check
def check(force=False):
    """Ask GitHub what is newest — or, approved by TapTap, about the version TapTap approved for this box.
    Returns the Release to offer, or None when up to date (or nothing approved yet)."""
    s = UpdateSettings.get()
    s.last_check = timezone.now()
    src = source()
    repo, branch = src["repo"], src["branch"]
    appr = approval()
    target = (appr or {}).get("target") or {}
    try:
        if appr is not None and not target.get("sha"):
            s.last_error = ""                    # nothing approved for this box yet: it waits
            s.save()
            Release.objects.filter(status__in=["available", "staged", "staging"]).update(status="superseded")
            return None
        # the commit *list* (1 entry) is ~2 KB; /commits/<branch> also carries every changed file's diff
        # (half a megabyte after a big push) — too much for a hotspot uplink every few hours
        ref = target["sha"] if appr is not None else branch
        heads = gh(f"/repos/{repo}/commits?sha={urllib.parse.quote(ref)}&per_page=1", s)
        if not isinstance(heads, list) or not heads:
            raise UpdateError("the update source has no versions yet")
        head = heads[0]
        sha = head["sha"]
        msg = head["commit"]["message"]
        cur = installed().get("sha")
        if sha == cur:
            s.last_error = ""
            s.save()
            Release.objects.filter(status__in=["available", "staged", "staging"]).exclude(sha=sha) \
                .update(status="superseded")
            return None
        manifest = {}
        try:
            c = gh(f"/repos/{repo}/contents/update.json?ref={sha}", s)
            manifest = json.loads(base64.b64decode(c.get("content", "")).decode())
        except (UpdateError, ValueError, AttributeError):
            pass
        urgency, restart, skip = classify(msg, manifest)
        if appr is not None:                     # TapTap approved it: its kind decides, its words are the notes
            urgency, skip = KIND_URGENCY.get(target.get("kind"), "normal"), False
            manifest["notes"] = target.get("notes") or manifest.get("notes") or ""
        if skip and not force:
            s.last_error = ""
            s.save()
            return None
        commits, files = [], []
        kind_urgency = urgency
        if cur:
            try:
                cmp_ = gh(f"/repos/{repo}/compare/{cur}...{sha}", s, timeout=60)
                commits = [{"sha": c["sha"][:8], "msg": c["commit"]["message"].splitlines()[0][:160],
                            "author": (c["commit"].get("author") or {}).get("name", ""),
                            "date": (c["commit"].get("author") or {}).get("date", "")}
                           for c in (cmp_.get("commits") or [])][-60:]
                files = [f["filename"] for f in (cmp_.get("files") or [])][:600]
                # an older urgent commit inside the range makes the whole update urgent (TapTap's kind wins)
                for c in cmp_.get("commits") or []:
                    u, r, _ = classify(c["commit"]["message"])
                    if u != "normal" and urgency == "normal" and appr is None:
                        urgency = u
                    if r == "reboot":
                        restart = "reboot"
            except UpdateError:
                pass
        rel, made = Release.objects.update_or_create(sha=sha, defaults={
            "repo": repo, "branch": branch, "title": manifest.get("title") or _title(msg), "message": msg[:4000],
            "author": (head["commit"].get("author") or {}).get("name", ""),
            "committed_at": (head["commit"].get("author") or {}).get("date"), "urgency": urgency,
            "restart": restart, "notes": (manifest.get("notes") or "")[:4000], "commits": commits, "files": files,
            "kind": (target.get("kind") or "")[:10] if appr is not None else ""})
        if not made and rel.status == "superseded":   # set aside while it waited (approval, a recall): offered again
            rel.status = "available"
            rel.save(update_fields=["status"])
            made = True
        Release.objects.filter(status__in=["available", "staged", "staging"]).exclude(sha=sha) \
            .update(status="superseded")
        s.last_error = ""
        s.save()
        if made:
            _on_new(rel, s)
        return rel
    except UpdateError as e:
        s.last_error = str(e)[:300]
        s.save()
        raise


def _on_new(rel, s):
    from apps.monitoring.services import notify
    if s.mode == "off":
        return
    when = next_window(s)
    if rel.urgent:
        notify("critical" if rel.urgency == "security" else "warning", "updates",
               f"{'Security update' if rel.urgency == 'security' else 'Urgent update'} ready: {rel.title}",
               f"Version {rel.short} needs a restart. It is being downloaded now; restart from System → Updates, "
               + (f"or it installs automatically at {when:%H:%M}." if s.mode == "auto" else "when convenient."),
               dedupe_minutes=0)
    elif s.mode in ("notify", "download"):
        notify("info", "updates", f"Update available: {rel.title}",
               f"Version {rel.short} — see System → Updates.", dedupe_minutes=0)
    if s.mode in ("auto", "download") or rel.urgent:
        try:
            stage(rel)
        except UpdateError as e:
            log.warning("staging %s: %s", rel.short, e)
    if s.mode == "auto":
        rel.scheduled_for = when
        rel.save(update_fields=["scheduled_for"])


# ---------------------------------------------------------- stage/install
def stage(rel):
    # always the box's own source: a release found before a developer moved the source is fetched from the new one
    # (the agent refuses any other repository anyway, and takes the token from root's ehs.env, never from here)
    try:
        agent.call("update", action="stage", sha=rel.sha, repo=source()["repo"], timeout=30)
    except agent.AgentError as e:
        raise UpdateError(str(e))
    rel.status = "staging"
    rel.save(update_fields=["status"])


def install(rel, trigger="manual", user=None, reboot=None):
    s = UpdateSettings.get()
    st = updater_status()
    if st.get("state") == "running":
        raise UpdateError("the updater is busy — wait for it to finish")
    appr = approval()
    if appr is not None and rel.sha != approved_sha():
        raise UpdateError("TapTap has not approved this version for this box — it installs once TapTap does")
    reboot = (rel.restart or s.restart) == "reboot" if reboot is None else reboot
    _backup_first()
    try:
        agent.call("update", action="install", sha=rel.sha, repo=source()["repo"], reboot=reboot, trigger=trigger,
                   timeout=30)
    except agent.AgentError as e:
        raise UpdateError(str(e))
    rel.status = "installing"
    rel.error = ""
    rel.save(update_fields=["status", "error"])
    from apps.core.models import audit
    audit(user, "update.install", rel, trigger=trigger, reboot=reboot)


def _backup_first():
    """A restore point before the update (Backup & recovery › Settings): the jobs that hold the box's state."""
    try:
        from apps.core.modules import is_enabled
        from apps.vault.models import Job, VaultSettings
        from apps.vault.services import jobs
        if not is_enabled("vault") or not VaultSettings.get().before_update:
            return
        for j in Job.objects.filter(enabled=True, machine=None).select_related("destination"):
            if any(x.get("kind") == "state" for x in j.sources) and j.destination.status == "ok":
                jobs.run_job(j, trigger="before update")
    except Exception:                                          # noqa: BLE001 - never blocks an update
        import logging
        logging.getLogger("vault").exception("backup before update")


def refresh(user=None):
    """Finish an update made by hand (git pull / git am): units, packages, migrations, restart, self-test."""
    if updater_status().get("state") == "running":
        raise UpdateError("the updater is busy — wait for it to finish")
    try:
        agent.call("update", action="refresh", timeout=30)
    except agent.AgentError as e:
        raise UpdateError(str(e))


def follow(started_before, out=print, poll=1.0, limit=3600):
    """Print the updater's log as it is written, until the run that started after `started_before` ends.
    Returns its final status.  The web app and services restart under it — reading files keeps going."""
    import time
    t_end = time.monotonic() + limit
    st, seen, path = {}, 0, None
    while time.monotonic() < t_end:
        st = updater_status()
        if st.get("started") and st.get("started") != started_before:
            path = st.get("log")
            break
        time.sleep(poll)
    if not path:
        out("The updater did not start — see: ehs update log")
        return st
    while time.monotonic() < t_end:
        try:
            with open(path, errors="replace") as f:
                lines = f.readlines()
        except OSError:
            lines = []
        for ln in lines[seen:]:
            out(ln.rstrip("\n"))
        seen = len(lines)
        st = updater_status()
        if st.get("log") == path and st.get("state") not in ("running", None):
            if st.get("state") == "rebooting":
                out("The box is rebooting to finish; the self-test runs when it is back.")
            return st
        time.sleep(poll)
    return st


def rollback(user=None):
    try:
        agent.call("update", action="rollback", timeout=30)
    except agent.AgentError as e:
        raise UpdateError(str(e))


# ---------------------------------------------------------------- follow
def phases(st):
    """The updater's steps as the pages show them (older updaters named the source in "Downloading …")."""
    src = source()
    return [dict(p, label=update_source.redact(p.get("label", ""), src)) for p in (st.get("phases") or [])
            if isinstance(p, dict)]


def sync_status():
    """Mirror the root updater's status file into the database (and tell people what happened)."""
    st = updater_status()
    if not st or not st.get("log"):
        return st
    # runs the status file no longer describes (an install that downloaded first, a reboot …): read their log
    for old in UpdateRun.objects.filter(status__in=["running", "rebooting"]).exclude(log_path=st["log"]):
        last = log_tail(old.log_path, 1).strip()
        m = re.search(r"== (staged|done|failed|rolled_back)", last)
        old.status = m.group(1) if m else "ended"
        old.save(update_fields=["status"])
    run, made = UpdateRun.objects.get_or_create(log_path=st["log"], defaults={
        "action": st.get("action", ""), "trigger": st.get("trigger") or "", "from_sha": st.get("from_sha") or "",
        "to_sha": st.get("sha") or ""})
    prev = run.status
    run.status = st.get("state", "running")
    run.trigger = st.get("trigger") or run.trigger
    run.from_sha = st.get("from_sha") or run.from_sha
    run.phases = phases(st)
    run.error = update_source.redact(st.get("error") or "")
    run.started = st.get("started") or run.started
    run.finished = st.get("finished")
    run.log = log_tail(st["log"], 400)
    rel = Release.objects.filter(sha=st.get("sha")).first() if st.get("sha") else None
    run.release = rel or run.release
    run.save()
    if rel and run.status != prev:
        _transition(rel, run, st)
    return st


def _transition(rel, run, st):
    from apps.monitoring.services import notify
    state = run.status
    if run.action == "stage":
        if state == "staged":
            rel.status, rel.staged_at = "staged", timezone.now()
            rel.changes = st.get("changes") or rel.changes
        elif state == "failed":
            rel.status, rel.error = "failed", run.error
            notify("warning", "updates", f"Update {rel.short} could not be downloaded", run.error[:500])
    elif run.action in ("install", "verify"):
        if state in ("running", "rebooting"):
            rel.status = "installing"
        elif state == "done":
            rel.status, rel.installed_at, rel.error = "installed", timezone.now(), ""
            notify("info", "updates", f"Updated to {rel.short}: {rel.title}",
                   "Installed, migrated, restarted and self-tested.", dedupe_minutes=0)
        elif state == "rolled_back":
            rel.status, rel.error = "rolled_back", run.error
            notify("critical", "updates", f"Update {rel.short} failed and was rolled back", run.error[:800],
                   dedupe_minutes=0)
        elif state == "failed":
            rel.status, rel.error = "failed", run.error
            notify("critical", "updates", f"Update {rel.short} failed", run.error[:800], dedupe_minutes=0)
    rel.save()


def tick(now=None):
    """Every 5 minutes: follow the updater, check GitHub when due, install inside the maintenance window."""
    sync_status()
    s = UpdateSettings.get()
    if s.mode == "off":
        return "off"
    now = now or timezone.now()
    if not s.last_check or now - s.last_check >= datetime.timedelta(hours=max(1, s.check_hours)):
        try:
            check()
        except UpdateError as e:
            log.info("update check: %s", e)
    rel = Release.objects.filter(status="staged").order_by("-created").first()
    if not rel or s.mode != "auto":
        return "waiting"
    if s.hold_until and now < s.hold_until:
        return "on hold"
    local = timezone.localtime(now)
    start = local.replace(hour=s.window.hour, minute=s.window.minute, second=0, microsecond=0)
    if start <= local < start + datetime.timedelta(minutes=30):
        try:
            install(rel, trigger="schedule")
            return "installing"
        except UpdateError as e:
            log.warning("scheduled install: %s", e)
    return "scheduled"


def banner():
    """What the top bar should say, if anything."""
    if recalled():
        return {"kind": "recalled"}
    st = updater_status()
    if st.get("state") in ("running", "rebooting") and st.get("action") in ("install", "rollback", "verify"):
        return {"kind": "installing", "phase": (st.get("phases") or [{}])[-1].get("label", "")}
    rel = Release.objects.filter(status="staged").order_by("-created").first()
    if rel:
        s = UpdateSettings.get()
        return {"kind": "ready", "release": rel, "urgent": rel.urgent,
                "when": next_window(s) if s.mode == "auto" else None}
    return None
