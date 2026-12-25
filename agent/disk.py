"""Space on the box's own disk that only root can clear — the agent's `disk_clean` command (System › Clean-up).

A fixed list, each previewed first (dry_run, the default) with exactly what would go:

  journal           archived journal files beyond 200 MB, or older than 30 days (never the one being written)  safe
  apt-cache         downloaded .deb packages (apt-get clean)                                                  safe
  old-logs          rotated files in /var/log (syslog.2.gz, nginx access.log.3 …) older than 7 days         safe
  core-dumps        crash dumps older than a day                                                             safe
  update-leftovers  half-downloaded updates (staging) over a day old; updater logs over 90 days             safe
  update-snapshots  rollback snapshots (code + database copy) except the newest                             careful

Every path is under `root` (empty on the box; a test folder in tests), and nothing outside these folders is touched.
"""
import os
import re
import shutil
import time

DAY = 86400
JOURNAL_KEEP = 200 * 1024 * 1024
UPDATES = "/var/lib/easyhotspot-updates"
ROTATED = re.compile(r"(\.\d+(\.(gz|xz|bz2|zst))?|\.(gz|xz|bz2|zst)|\.old|-\d{8}(\.(gz|xz|zst))?)$")
SAFE = ("journal", "apt-cache", "old-logs", "core-dumps", "update-leftovers")
ALL = SAFE + ("update-snapshots",)


def _size(st):
    return getattr(st, "st_blocks", 0) * 512 or st.st_size


def _files(top, skip=()):
    if not os.path.isdir(top):
        return
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames if d not in skip and not os.path.islink(os.path.join(dirpath, d))]
        for n in filenames:
            p = os.path.join(dirpath, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if os.path.isfile(p) and not os.path.islink(p):
                yield p, st


def _tree_size(p):
    if os.path.isfile(p):
        return _size(os.lstat(p))
    return sum(_size(st) for _q, st in _files(p))


def _when(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def plan(what, root="", now=None):
    """[(path, size, note)] — what `what` would remove now."""
    now = now or time.time()
    r = lambda p: root + p                                            # noqa: E731
    out = []
    if what == "journal":
        files = sorted(((p, _size(st), st.st_mtime) for p, st in _files(r("/var/log/journal"))
                        if p.endswith((".journal", ".journal~"))), key=lambda x: x[2])
        total = sum(f[1] for f in files)
        for p, size, mtime in files:
            n = os.path.basename(p)
            if "@" not in n and not n.endswith("~"):
                continue                                              # the file being written
            if total > JOURNAL_KEEP or now - mtime > 30 * DAY:
                out.append((p, size, _when(mtime)))
                total -= size
    elif what == "apt-cache":
        out = [(p, _size(st), "") for p, st in _files(r("/var/cache/apt/archives"))
               if p.endswith(".deb") or "/partial/" in p]
    elif what == "old-logs":
        out = [(p, _size(st), _when(st.st_mtime)) for p, st in _files(r("/var/log"), skip=("journal",))
               if ROTATED.search(p) and now - st.st_mtime > 7 * DAY]
    elif what == "core-dumps":
        for top in (r("/var/lib/systemd/coredump"), r("/var/crash")):
            out += [(p, _size(st), _when(st.st_mtime)) for p, st in _files(top) if now - st.st_mtime > DAY]
    elif what == "update-leftovers":
        staging = r(UPDATES + "/staging")
        if os.path.isdir(staging):
            for n in os.listdir(staging):
                p = os.path.join(staging, n)
                if now - os.lstat(p).st_mtime > DAY:
                    out.append((p, _tree_size(p), "a download that never finished"))
        out += [(p, _size(st), _when(st.st_mtime)) for p, st in _files(r(UPDATES + "/logs")) if now - st.st_mtime > 90 * DAY]
    elif what == "update-snapshots":
        snap = r(UPDATES + "/rollback")
        if os.path.isdir(snap):
            codes = sorted((f for f in os.listdir(snap) if f.endswith(".code.tar.gz")),
                           key=lambda f: os.path.getmtime(os.path.join(snap, f)))
            for f in codes[:-1]:                                      # the newest stays: the last way back
                base = f[:-len(".code.tar.gz")]
                for ext in (".code.tar.gz", ".db"):
                    p = os.path.join(snap, base + ext)
                    if os.path.exists(p):
                        out.append((p, _tree_size(p), f"snapshot {base}"))
    else:
        raise ValueError(f"{what!r} is not a clean-up the agent does")
    return out


def clean(what, dry_run=True, root="", now=None):
    """{"items": [{name, size, note}], "size", "freed", "errors"}; names are shown without `root`."""
    items = plan(what, root, now)
    shown = [{"name": p[len(root):] if root else p, "size": s, "note": n} for p, s, n in items]
    res = {"what": what, "dry_run": bool(dry_run), "items": shown[:300], "count": len(items),
           "size": sum(s for _p, s, _n in items), "freed": 0, "errors": []}
    if dry_run:
        return res
    for p, s, _n in items:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            res["freed"] += s
        except FileNotFoundError:
            pass
        except OSError as exc:
            res["errors"].append(f"{os.path.basename(p)}: {exc.strerror or exc}")
    return res


def sizes(root=""):
    """How big the root-only places are (System › Clean-up's "where the space goes")."""
    out = {}
    for key, p in (("journal", "/var/log/journal"), ("logs", "/var/log"), ("apt", "/var/cache/apt"),
                   ("updates", UPDATES)):
        try:
            out[key] = _tree_size(root + p)
        except OSError:
            out[key] = 0
    out["logs"] = max(0, out["logs"] - out["journal"])
    return out
