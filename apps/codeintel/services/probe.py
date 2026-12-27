"""The careful break-in: knock on the doors of a project's own running app, from inside the box, the way a stranger would.

Only apps of this project that run on this box (127.0.0.1 and the app's own port), only when a person presses the button,
only GET, slowly, a few hundred requests at most. Never a link that signs out, deletes, sends or pays. What a private file
or an answer holds is looked at and forgotten: no finding has it."""
import re
import time
from html import unescape
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests
from django.utils import timezone

from . import rules, scan
from ..models import CodeScan, CodeSettings
from .rules import found

FAKE = "ehs-check.invalid"
MARK = "ehsz9q"
LIMIT, PAGES, SECONDS = 420, 45, 240
STAGES = ("Finding the doors", "Private files", "Error pages", "Names and other websites", "Cookies and browser protections", "Fields: scripts, SQL, files, false links", "Doors that should be locked", "Comparing with last time")
LEAVE = re.compile(r"log_?-?out|sign_?-?out|delete|remove|destroy|unsubscribe|cancel|send|pay|checkout|buy|order/|confirm|reset|clear|purge|restart|reboot|stop|start|apply|run\b|toggle|approve|reject|trigger|sync|import|download|export|logout", re.I)
SQLERR = re.compile(r"SQL syntax.{0,40}MySQL|unrecognized token|near \"[^\"]*\": syntax error|sqlite3\.OperationalError|psycopg2?\.errors|unterminated quoted string|PG::SyntaxError|SQLSTATE\[|ORA-\d{5}|ODBC.{0,20}Driver|"
                    r"You have an error in your SQL|ProgrammingError at|OperationalError at|SequelizeDatabaseError|System\.Data\.SqlClient", re.I)
DEBUG = re.compile(r"You(?:'|&#x27;|&#39;|’)re seeing this error because you have <code>DEBUG = True|Werkzeug Debugger|<title>.*Whoops|Whoops\\|class=\"traceback\"|Traceback \(most recent call last\)|at Layer\.handle|"
                   r"Action Controller: Exception|laravel.*ignition|<b>Fatal error</b>:", re.I)
FILES = (("/.env", r"(?m)^\s*[A-Z][A-Z0-9_]{2,}\s*=\s*\S"), ("/.git/HEAD", r"^ref: refs/|^[0-9a-f]{40}\s*$"), ("/.git/config", r"\[core\]"), ("/docker-compose.yml", r"(?m)^services:"), ("/db.sqlite3", r"^SQLite format 3"),
         ("/database.sqlite", r"^SQLite format 3"), ("/backup.sql", r"(?i)create table|insert into"), ("/dump.sql", r"(?i)create table|insert into"), ("/settings.py", r"SECRET_KEY|INSTALLED_APPS"), ("/config.php.bak", r"<\?php"),
         ("/wp-config.php.bak", r"DB_PASSWORD"), ("/phpinfo.php", r"phpinfo\(\)"), ("/actuator/env", r"\"propertySources\""), ("/.aws/credentials", r"aws_access_key_id"), ("/id_rsa", r"PRIVATE KEY"),
         ("/.vscode/sftp.json", r"\"password\""), ("/storage/logs/laravel.log", r"\] \w+\.(ERROR|INFO)"), ("/server-status", r"Apache Server Status"))
REDIR = re.compile(r"^(next|url|return|return_?url|return_?to|redirect\w*|goto|continue|back|dest\w*|callback|target|to|r|u)$", re.I)
PATHY = re.compile(r"file|path|page|doc|template|download|folder|dir|include|lang|view|name", re.I)
STAFF = re.compile(r"admin|staff|manage|dashboard|/users?/?$|settings|customers|reports?/|backoffice|internal|console|payments|invoices|members", re.I)


class Stop(Exception):
    pass


class Visitor:
    """A stranger's browser that can only ever reach this one app."""
    def __init__(self, port, name, get=None):
        self.base, self.host, self.n, self.t0 = f"http://127.0.0.1:{int(port)}", name, 0, time.monotonic()
        self.s = requests.Session()
        self.s.trust_env = False                                 # no proxy: it is on this box
        self.fetch = get or self._net

    def _net(self, url, headers):
        r = self.s.get(url, headers=headers, timeout=(4, 12), allow_redirects=False, stream=True)
        body = r.raw.read(600_000, decode_content=True)
        r.close()
        return r.status_code, r.headers, body, [(c.name, c._rest, c.secure) for c in r.cookies]

    def get(self, path, **headers):
        if self.n >= LIMIT or time.monotonic() - self.t0 > SECONDS:
            raise Stop
        self.n += 1
        url = urljoin(self.base + "/", path)
        if not url.startswith(self.base + "/"):                  # never anywhere else
            return None
        try:
            st, h, body, cookies = self.fetch(url, {"User-Agent": "EasyHotSpot-security-check", "Host": self.host, "Accept": "text/html,*/*", **headers})
        except (requests.RequestException, OSError, ValueError):
            return None
        time.sleep(0.02)
        return Answer(path, st, h, body, cookies)


class Answer:
    def __init__(self, path, status, headers, body, cookies):
        self.path, self.status, self.h, self.cookies = path, status, headers, cookies
        self.body = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
        self.html = "html" in (headers.get("Content-Type") or "").lower()

    def to(self):
        return self.headers_get("Location") if 300 <= self.status < 400 else ""

    def headers_get(self, k):
        return self.h.get(k) or ""


def _links(a, own):
    """Addresses and fields of a page: ({path?query}, {(path, field)})"""
    out, fields = set(), set()
    for m in re.finditer(r"(?:href|src|action)\s*=\s*[\"']([^\"'#]{1,400})", a.body):
        u = urlsplit(urljoin(own + a.path, unescape(m.group(1))))
        if f"{u.scheme}://{u.netloc}" != own or not u.path.startswith("/"):
            continue
        for k, _v in parse_qsl(u.query, keep_blank_values=True):
            fields.add((u.path, k))
        if not re.search(r"\.(css|js|png|jpe?g|gif|svg|ico|woff2?|webp|pdf|zip|mp[34])$", u.path, re.I):
            out.add(u.path + (f"?{u.query}" if u.query else ""))
    for m in re.finditer(r"<form\b([^>]*)>(.*?)</form>", a.body, re.I | re.S):
        if re.search(r"method\s*=\s*[\"']?post", m.group(1), re.I):
            continue
        act = re.search(r"action\s*=\s*[\"']([^\"']*)", m.group(1))
        u = urlsplit(urljoin(own + a.path, unescape(act.group(1)) if act else ""))
        if f"{u.scheme}://{u.netloc}" == own:
            fields |= {(u.path, unescape(n)) for n in re.findall(r"<(?:input|select|textarea)\b[^>]*\bname\s*=\s*[\"']([^\"']+)", m.group(2))}
    return out, fields


def look(port, name, routes=(), step=None, get=None):
    """→ (findings, the tests with what came out)"""
    v = Visitor(port, name, get)
    rows, tests = [], []

    def go(i, note=""):
        if step:
            step.go(i, note)

    def add(rule, path, code, sure="likely", **kw):
        r = found(rule, path[:300], 0, code, sure, source="live", flow=[{"path": "", "line": 0, "text": "a visitor, not signed in"}, {"path": path[:200], "line": 0, "text": f"GET {path[:120]}"}, {"path": "", "line": 0, "text": code[:160]}], **kw)
        if not any(x["rule"] == rule and x["path"] == r["path"] for x in rows):
            rows.append(r)
            if step:
                step.saw([r])

    def test(label, bad, note=""):
        tests.append({"name": label, "ok": not bad, "note": note[:200]})

    def count(*keys):
        return sum(1 for r in rows if r["rule"] in keys)
    # addresses the code itself says change something: never opened, whatever they are called
    change = [re.compile("^" + "[^/]+".join(re.escape(x) for x in re.split(r"<[^>]*>|\{[^}]*\}|:\w+", r["url"])) + "/?$") for r in routes if r.get("writes") and r.get("url", "").count("(") == 0]

    def leave(p):
        return bool(LEAVE.search(p)) or any(x.match(p.split("?")[0]) for x in change if x.pattern != "^/?$" and x.pattern != "^//?$")
    try:
        # ---- the doors
        go(0)
        first = v.get("/")
        if first is not None and first.status == 400:            # Django: a name it does not know
            v.host = "localhost"
            first = v.get("/")
        if first is None:
            raise ConnectionError("The app does not answer. Start it, then try again.")
        seen, todo, fields, pages = {"/"}, ["/"], set(), []
        todo += [r["url"] for r in routes if r.get("url") and not re.search(r"[<{:(*]", r["url"]) and r.get("how") in ("", "GET", None) and not leave(r["url"])][:25]
        while todo and len(pages) < PAGES:
            p = todo.pop(0)
            a = first if p == "/" else v.get(p)
            if a is None:
                continue
            pages.append(a)
            to = urlsplit(urljoin(v.base + p, a.to())) if a.to() else None
            if to and to.path and to.netloc in ("", f"127.0.0.1:{port}", v.host) and to.path not in seen and not leave(to.path):
                seen.add(to.path)
                todo.insert(0, to.path)
            if a.html:
                links, fs = _links(a, v.base)
                fields |= {f for f in fs if not leave(f[0])}
                for u in sorted(links):
                    k = re.sub(r"\d+", "0", u.split("?")[0])          # /order/1, /order/2: one is enough
                    if k not in seen and not leave(u):
                        seen.add(k)
                        todo.append(u)
        test("A walk through the pages", False, f"{len(pages)} pages, {len(fields)} fields found without signing in")

        # ---- private files
        go(1)
        odd = v.get(f"/{MARK}-nothing-here")
        for p, sig in FILES:
            a = v.get(p)
            if a is not None and a.status == 200 and re.search(sig, a.body[:200_000]) and not (a.html and p != "/server-status" and "phpinfo" not in p):
                add("live-file", p, f"{p} can be downloaded ({len(a.body)} characters)", "sure")
        test("Private files (.env, .git, databases, backups)", count("live-file"), f"{len(FILES)} tried")
        dirs = {re.sub(r"[^/]+$", "", m) for a in pages for m in re.findall(r"(?:src|href)=[\"'](/(?:static|media|uploads|assets|files)/[^\"'?]+)", a.body)}
        for d in sorted(dirs)[:8]:
            a = v.get(d)
            if a is not None and a.status == 200 and re.search(r"<title>(Index of|Directory listing)", a.body, re.I):
                add("live-list", d, "shows the list of files in this folder", "sure")
        test("Folders that list their files", count("live-list"), f"{len(dirs)} tried")

        # ---- error pages
        go(2)
        if odd is not None and DEBUG.search(odd.body):
            add("live-debug", odd.path, "an address that does not exist shows the debug page", "sure")
        for a in pages:
            if a.status >= 500 and DEBUG.search(a.body):
                add("live-debug", a.path, "an error shows code and settings", "sure")
        test("Debug pages after an error", count("live-debug"))

        # ---- names, other websites
        go(3)
        for p in ["/", *[a.path for a in pages if re.search(r"password|reset|login|register", a.path)][:2]]:
            a = v.get(p, Host=FAKE)
            if a is not None and a.status < 400 and (FAKE in a.to() or re.search(rf"(href|action|content)=[\"']https?://{re.escape(FAKE)}", a.body)):
                add("live-host", p, "the false name we sent stands in its links", "likely")
        test("Called by a false name", count("live-host"))
        for p in ["/", *[a.path for a in pages if "/api" in a.path][:4], *[r["url"] for r in routes if "/api" in r.get("url", "") and "<" not in r["url"] and not leave(r["url"])][:4]]:
            a = v.get(p, Origin=f"https://{FAKE}")
            if a is not None and FAKE in a.headers_get("Access-Control-Allow-Origin") and a.headers_get("Access-Control-Allow-Credentials").lower() == "true":
                add("live-cors", p, "a foreign website may read this with the visitor's cookies", "sure")
        test("Other websites reading along", count("live-cors"))

        # ---- cookies, headers
        go(4)
        for a in pages:
            for c, rest, _sec in a.cookies:
                if re.search(r"sess|auth|token|sid|jwt|remember", c, re.I) and "csrf" not in c.lower() and not any(k.lower() == "httponly" for k in (rest or {})):
                    add("live-cookie", "/", f"cookie “{c}” has no HttpOnly", "sure")
        test("The sign-in cookie", count("live-cookie"))
        page = next((a for a in pages if a.html and a.status == 200), None)
        if page is not None:
            csp = page.headers_get("Content-Security-Policy")
            miss = [n for n, ok in (("Content-Security-Policy", csp), ("X-Content-Type-Options", page.headers_get("X-Content-Type-Options")), ("X-Frame-Options", page.headers_get("X-Frame-Options") or "frame-ancestors" in csp)) if not ok]
            if miss:
                add("live-headers", "/", "missing: " + ", ".join(miss), "sure")
            test("Browser protections", miss, ", ".join(miss))

        # ---- the fields
        go(5, f"{len(fields)} fields")
        fields |= {(a.path.split("?")[0], "next") for a in pages if re.search(r"login|signin", a.path, re.I)}
        tried = 0
        for p, k in sorted(fields)[:40]:
            tried += 1

            def ask(value, p=p, k=k):
                return v.get(p + "?" + urlencode({k: value}))
            a = ask(f"{MARK}'\"><{MARK}>")
            if a is None:
                continue
            if a.html and f"<{MARK}>" in a.body:
                add("live-xss", f"{p}?{k}=", f"field “{k}” comes back as real HTML", "sure")
            if SQLERR.search(a.body):
                b = ask("1")
                if b is not None and not SQLERR.search(b.body):
                    add("live-sql", f"{p}?{k}=", f"a quote mark in “{k}” breaks a database command", "sure")
            if REDIR.match(k):
                a = ask(f"https://{FAKE}/")
                if a is not None and re.match(rf"(https?:)?//{re.escape(FAKE)}", a.to()):
                    add("live-redirect", f"{p}?{k}=", f"“{k}” sends people to any website", "sure")
            if PATHY.search(k):
                for up in ("../../../../../../../../etc/passwd", "/etc/passwd"):
                    a = ask(up)
                    if a is not None and re.search(r"root:[^:]*:0:0:", a.body):
                        add("live-path", f"{p}?{k}=", f"“{k}” opens any file of the container", "sure")
                        break
        for label, key in (("Scripts in a field", "live-xss"), ("SQL in a field", "live-sql"), ("False links", "live-redirect"), ("Files by ../", "live-path")):
            test(label, count(key), f"{tried} fields tried")

        # ---- locked doors
        go(6)
        guarded = {r["url"].rstrip("/") for r in routes if r.get("guarded")}
        for a in pages:
            p = a.path.split("?")[0]
            if a.status == 200 and (STAFF.search(p) or p.rstrip("/") in guarded and p != "/") and "type=\"password\"" not in a.body and "type='password'" not in a.body and not re.search(r"static|api/schema|login", p):
                add("live-open", p, "answers a stranger with the page itself", "maybe")
        test("Staff pages without signing in", count("live-open"))
    except Stop:
        tests.append({"name": "Stopped at the limit", "ok": True, "note": f"{v.n} requests: enough for one visit"})
    return rows, tests, v.n


def run(repo, app, by=""):
    st = scan.Steps(repo, STAGES, f"Trying the doors of {app.name}")
    sc = CodeScan.objects.create(repo=repo, kind="live", branch=app.branch, by=by, status="running")
    try:
        last = CodeScan.objects.filter(repo=repo, kind="code", status="done").first()
        from apps.docker.services import webapps
        rows, tests, n = look(app.host_port, app.host(webapps.domain()), (last.data if last else {}).get("routes") or [], st)
        st.go(7)
        new, fixed = scan.keep(repo, rows, {"live"}, sc)
        sc.score, sc.grade, sc.counts = scan.tally(repo)
        sc.new, sc.fixed, sc.data, sc.status, sc.finished = len(new), fixed, {"tests": tests, "requests": n, "app": app.name}, "done", timezone.now()
        sc.save()
        st.end("done", f"{len(rows)} open doors, {n} requests")
        scan.tell(repo, sc, new, False, CodeSettings.get(), live=True)
    except ConnectionError as e:
        sc.status, sc.error, sc.finished = "failed", str(e)[:300], timezone.now()
        sc.save()
        st.end("failed", sc.error)
    except Exception:
        sc.status, sc.error, sc.finished = "failed", "The test stopped half way.", timezone.now()
        sc.save()
        st.end("failed", sc.error)
        raise
    return sc


__all__ = ["look", "run", "rules"]
