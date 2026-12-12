#!/usr/bin/env python3
"""EasyHotSpot backup client - one file, only Python 3.8+ (Windows, macOS, Linux).

Easiest: the setup script installs Python when it is missing and does all of this (on the box: Backup >
Computers & servers > the computer > "How to install").  By hand:

    python ehs-backup.py setup  http://BOX  TOKEN      remember the box and this computer's token
    python ehs-backup.py run [--force] [--full]        back up now if it is time (--force: now anyway)
    python ehs-backup.py service                       stay running: asks the box every 5 minutes
    python ehs-backup.py install                       start "service" automatically (Task Scheduler / cron)
    python ehs-backup.py list                          this computer's snapshots on the box
    python ehs-backup.py restore [--snapshot ID] [--path FOLDER-OR-FILE] --to FOLDER

What to back up, what to skip and when are chosen on the box (Backup > Computers).  Only files that changed since
the last backup travel; the box deduplicates and seals them.  Use https:// (or the office network) for the box."""
import fnmatch, io, json, os, platform, stat, subprocess, sys, tarfile, time, urllib.error, urllib.request

VERSION = "1.0"
CONF = os.path.join(os.path.expanduser("~"), ".ehs-backup.json")
BATCH_FILES, BATCH_BYTES = 2000, 64 * 1024 * 1024
ALWAYS_SKIP = ["$recycle.bin", "system volume information", "pagefile.sys", "hiberfil.sys", "swapfile.sys", "*.tmp",
               "~$*", ".cache", "node_modules", "__pycache__", "thumbs.db", ".trash*", "*.lock"]


def conf():
    try:
        with open(CONF) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        sys.exit("Run first:  python ehs-backup.py setup http://BOX TOKEN")


def call(c, path, data=None, raw=None, method=None, stream=False, timeout=600):
    url = c["url"].rstrip("/") + "/api/v1/vault/client/" + path
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body is not None else "GET"))
    req.add_header("Authorization", "Machine " + c["token"])
    req.add_header("Content-Type", "application/octet-stream" if raw is not None else "application/json")
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", "")
        except ValueError:
            msg = ""
        raise SystemExit(f"The box said no ({e.code}): {msg}")
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionError(f"The box does not answer: {e}")
    return r if stream else json.loads(r.read() or b"{}")


def rel_of(root, full):
    """C:\\Users\\a\\Docs\\x.txt -> C/Users/a/Docs/x.txt ; /home/a/x -> home/a/x"""
    p = os.path.abspath(full).replace("\\", "/")
    return p.replace(":", "", 1).strip("/") if len(p) > 1 and p[1] == ":" else p.strip("/")


def skip(name, excludes):
    n = name.lower()
    return any(fnmatch.fnmatch(n, x.lower()) for x in excludes)


def walk(paths, excludes, errors):
    for root in paths:
        root = os.path.expandvars(os.path.expanduser(root))
        if os.path.isfile(root):
            st = os.stat(root)
            yield {"p": rel_of(root, root), "t": "f", "s": st.st_size, "m": int(st.st_mtime), "o": st.st_mode & 0o7777}, root
            continue
        if not os.path.isdir(root):
            errors.append(f"{root}: not found")
            continue
        yield {"p": rel_of(root, root), "t": "d", "m": int(os.stat(root).st_mtime)}, root
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if not skip(x, excludes))
            for name in dirs + sorted(files):
                full = os.path.join(d, name)
                if skip(name, excludes):
                    continue
                try:
                    st = os.lstat(full)
                except OSError as e:
                    errors.append(f"{full}: {e.strerror}")
                    continue
                e = {"p": rel_of(root, full), "m": int(st.st_mtime)}
                if stat.S_ISLNK(st.st_mode):
                    e.update(t="l", l=os.readlink(full))
                elif stat.S_ISDIR(st.st_mode):
                    e.update(t="d")
                elif stat.S_ISREG(st.st_mode):
                    e.update(t="f", s=st.st_size, o=st.st_mode & 0o7777)
                else:
                    continue
                yield e, full


def send(c, run, need, where, errors):
    """One tar per ~64 MB (a big file alone may be larger: it is streamed from a temporary file)."""
    batch, size, sent = [], 0, 0

    def flush():
        nonlocal batch, size, sent
        if not batch:
            return
        buf = io.BytesIO() if size < 256 * 1024 * 1024 else __import__("tempfile").TemporaryFile()
        with tarfile.open(fileobj=buf, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            for rel in batch:
                try:
                    with open(where[rel], "rb") as fh:
                        ti = tar.gettarinfo(fileobj=fh, arcname=rel)
                        tar.addfile(ti, fh)
                except (OSError, ValueError) as e:
                    errors.append(f"{where[rel]}: {getattr(e, 'strerror', None) or e} (in use?)")
        n = buf.tell()
        buf.seek(0)
        res = call(c, f"upload?run={run}", raw=buf if not isinstance(buf, io.BytesIO) else buf.getvalue(), method="PUT",
                   timeout=3600)
        sent += n
        print(f"  sent {res.get('files', 0)} files, {n / 1e6:.1f} MB ({res.get('stored', 0) / 1e6:.1f} MB new on the box)")
        batch, size = [], 0
    for rel in need:
        try:
            s = os.path.getsize(where[rel])
        except OSError:
            continue
        if batch and size + s > BATCH_BYTES:
            flush()
        batch.append(rel)
        size += s
    flush()
    return sent


def run(force=False, full=False):
    c = conf()
    info = {"os": f"{platform.system()} {platform.release()}", "host": platform.node(), "version": VERSION}
    pol = call(c, "checkin", info)
    if not pol.get("paths"):
        print("No folders are chosen for this computer yet (on the box: Backup > Computers).")
        return False
    if not (force or pol.get("due")):
        print(f"Not time yet - next: {pol.get('next') or pol.get('schedule')}.")
        return False
    t0 = time.time()
    print(f"Backing up {', '.join(pol['paths'])} to {c['url']} ...")
    for cmd in c.get("before", []):                 # e.g. dump a database into a folder that is backed up
        subprocess.run(cmd, shell=True)
    run_id = call(c, "begin", {"full": full})["run"]
    errors, excludes = [], ALWAYS_SKIP + pol.get("excludes", [])
    batch, where, total = [], {}, 0
    need_all = []

    def plan():
        nonlocal batch
        if batch:
            need_all.extend(call(c, f"plan?run={run_id}", {"entries": batch})["need"])
            batch = []
    for e, full_path in walk(pol["paths"], excludes, errors):
        batch.append(e)
        total += 1
        if e["t"] == "f":
            where[e["p"]] = full_path
        if len(batch) >= BATCH_FILES:
            plan()
    plan()
    print(f"  {total} items, {len(need_all)} new or changed")
    send(c, run_id, need_all, where, errors)
    res = call(c, f"finish?run={run_id}", {"errors": errors[:200]})
    print(f"Done in {time.time() - t0:.0f} s: {res.get('note', '')}")
    for e in errors[:10]:
        print("  skipped:", e)
    return True


def service():
    while True:
        try:
            run()
        except (ConnectionError, SystemExit) as e:
            print(e)
        time.sleep(300)


def install():
    me, py = os.path.abspath(__file__), sys.executable
    if platform.system() == "Windows":
        pyw = py.replace("python.exe", "pythonw.exe") if os.path.exists(py.replace("python.exe", "pythonw.exe")) else py
        subprocess.run(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "15", "/TN", "EasyHotSpot Backup",
                        "/TR", f'"{pyw}" "{me}" run'], check=True)
        print("Installed: Windows Task Scheduler runs it every 15 minutes (task \"EasyHotSpot Backup\").")
    else:
        line = f"*/15 * * * * {py} {me} run >> ~/.ehs-backup.log 2>&1"
        try:
            cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        except FileNotFoundError:
            sys.exit("cron is not installed - install it (Debian / Ubuntu: sudo apt install cron), then run install again.")
        lines = [x for x in cur.splitlines() if "ehs-backup.py" not in x] + [line]
        subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)
        print("Installed: cron runs it every 15 minutes (log: ~/.ehs-backup.log).")


def restore(snapshot, path, to):
    c = conf()
    q = urllib.request.quote
    r = call(c, f"download?snapshot={q(snapshot or 'latest')}&path={q(path or '')}", stream=True, timeout=3600)
    os.makedirs(to, exist_ok=True)
    n = 0
    with tarfile.open(fileobj=r, mode="r|") as tar:
        for ti in tar:
            parts = [p for p in ti.name.replace("\\", "/").split("/") if p not in ("", ".")]
            if ".." in parts or not parts:
                continue
            dest = os.path.join(to, *parts)
            if ti.isdir():
                os.makedirs(dest, exist_ok=True)
            elif ti.isfile():
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as out:
                    src = tar.extractfile(ti)
                    for blk in iter(lambda: src.read(1 << 20), b""):
                        out.write(blk)
                os.utime(dest, (ti.mtime, ti.mtime))
                n += 1
    print(f"{n} files restored to {to}")


def main(a):
    if len(a) >= 3 and a[0] == "setup":
        with open(CONF, "w") as fh:
            json.dump({"url": a[1], "token": a[2]}, fh)
        try:
            os.chmod(CONF, 0o600)
        except OSError:
            pass
        pol = call(conf(), "checkin", {"os": f"{platform.system()} {platform.release()}", "host": platform.node(),
                                       "version": VERSION})
        print(f"Connected as \"{pol['name']}\". Schedule: {pol['schedule']}.")
    elif a[:1] == ["run"]:
        run("--force" in a, "--full" in a)
    elif a[:1] == ["service"]:
        service()
    elif a[:1] == ["install"]:
        install()
    elif a[:1] == ["list"]:
        for s in call(conf(), "snapshots")["snapshots"]:
            print(s["id"], s["time"][:16].replace("T", " "), f"{s['files']} files", f"{s['bytes'] / 1e6:.0f} MB")
    elif a[:1] == ["restore"] and "--to" in a:
        get = lambda k: a[a.index(k) + 1] if k in a else ""
        restore(get("--snapshot"), get("--path"), get("--to"))
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ConnectionError as e:
        sys.exit(str(e))
