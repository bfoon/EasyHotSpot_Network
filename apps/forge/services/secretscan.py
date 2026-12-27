"""Finding passwords, tokens and keys in a project's files. Text in, findings out: nothing here touches Git or the
database, and nothing here says a value aloud (hint() is what pages may show).

Two ways to know one: by its shape (a GitHub token looks like nothing else), or by its name (EMAIL_HOST_PASSWORD = "…").
`sure` says how much: only sure ones are ticked, alert, or hold back a push."""
import ast
import json
import math
import re
from urllib.parse import unquote, urlsplit

LIMIT = 1024 * 1024
SKIP_DIR = re.compile(r"(^|/)(node_modules|vendor|bower_components|\.git|\.venv|venv|env|site-packages|dist|build|\.next|locale|"
                      r"locales|__pycache__|\.dart_tool|Pods)/")
SKIP_FILE = re.compile(r"(\.min\.(js|css)|\.map|\.svg|\.css|\.scss|\.lock|\.po|\.ipynb|\.csv|\.sum|(^|/)(package-lock\.json|yarn\.lock|"
                       r"pnpm-lock\.yaml|composer\.lock|poetry\.lock|go\.sum))$", re.I)
TESTS = re.compile(r"(^|/)(tests?|testing|fixtures|__tests__|spec|migrations|examples?|samples?)/|(^|/)(tests?|conftest|factories|test_[^/]*|[^/]*_tests?|[^/]*\.(test|spec))\.\w+$", re.I)
SETTINGS = re.compile(r"(settings|config|conf|secrets?|credentials?|local|production|docker-compose|compose|application|appsettings)[^/]*\.\w+$|"
                      r"/(settings|config)/|(^|/)\.env", re.I)
ENV_FILE = re.compile(r"(^|/)\.env(\.[\w-]+)*$")
ENV_SAMPLE = re.compile(r"\.(example|sample|template|dist|defaults?)$", re.I)
COMPOSE = re.compile(r"(^|/)(docker-)?compose[\w.-]*\.ya?ml$", re.I)
CONFIG = re.compile(r"\.(json|ya?ml|ini|toml|cfg|conf|properties|xml|config)$|(^|/)\.(npmrc|pypirc|netrc|htpasswd)$", re.I)
KEY_FILE = re.compile(r"\.(p12|pfx|jks|keystore|ppk)$|(^|/)id_(rsa|dsa|ecdsa|ed25519)$", re.I)

# what it is · how it looks · the usual name in .env · where a new one is made
SHAPES = (
    ("AWS access key", r"(?:AKIA|ASIA)[0-9A-Z]{16}", "AWS_ACCESS_KEY_ID", "https://console.aws.amazon.com/iam/home#/security_credentials"),
    ("GitHub token", r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,}", "GITHUB_TOKEN", "https://github.com/settings/tokens"),
    ("GitLab token", r"glpat-[A-Za-z0-9_-]{20,}", "GITLAB_TOKEN", "https://gitlab.com/-/user_settings/personal_access_tokens"),
    ("Slack token", r"xox[abeoprs]-[A-Za-z0-9-]{20,}", "SLACK_TOKEN", "https://api.slack.com/apps"),
    ("Slack webhook", r"https://hooks\.slack\.com/services/T\w+/B\w+/\w{20,}", "SLACK_WEBHOOK_URL", "https://api.slack.com/apps"),
    ("Discord webhook", r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d{15,}/[\w-]{50,}", "DISCORD_WEBHOOK_URL", ""),
    ("Stripe secret key", r"[sr]k_(?:live|test)_[A-Za-z0-9]{20,}", "STRIPE_SECRET_KEY", "https://dashboard.stripe.com/apikeys"),
    ("Google API key", r"AIza[0-9A-Za-z_-]{35}", "GOOGLE_API_KEY", "https://console.cloud.google.com/apis/credentials"),
    ("Google OAuth secret", r"GOCSPX-[A-Za-z0-9_-]{28}", "GOOGLE_CLIENT_SECRET", "https://console.cloud.google.com/apis/credentials"),
    ("Twilio account id", r"AC[0-9a-f]{32}", "TWILIO_ACCOUNT_SID", "https://console.twilio.com/"),
    ("Twilio key", r"SK[0-9a-f]{32}", "TWILIO_API_KEY", "https://console.twilio.com/"),
    ("SendGrid key", r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}", "SENDGRID_API_KEY", "https://app.sendgrid.com/settings/api_keys"),
    ("Mailgun key", r"key-[0-9a-f]{32}", "MAILGUN_API_KEY", "https://app.mailgun.com/settings/api_security"),
    ("Telegram bot token", r"\d{8,10}:AA[A-Za-z0-9_-]{33}", "TELEGRAM_BOT_TOKEN", "https://t.me/BotFather"),
    ("Anthropic key", r"sk-ant-[A-Za-z0-9_-]{40,}", "ANTHROPIC_API_KEY", "https://console.anthropic.com/settings/keys"),
    ("OpenAI key", r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{40,}", "OPENAI_API_KEY", "https://platform.openai.com/api-keys"),
    ("Hugging Face token", r"hf_[A-Za-z0-9]{34,}", "HF_TOKEN", "https://huggingface.co/settings/tokens"),
    ("npm token", r"npm_[A-Za-z0-9]{36}", "NPM_TOKEN", "https://www.npmjs.com/settings/~/tokens"),
    ("PyPI token", r"pypi-[A-Za-z0-9_-]{50,}", "PYPI_TOKEN", "https://pypi.org/manage/account/token/"),
    ("DigitalOcean token", r"do[opr]_v1_[0-9a-f]{64}", "DIGITALOCEAN_TOKEN", "https://cloud.digitalocean.com/account/api/tokens"),
    ("Shopify token", r"shp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}", "SHOPIFY_TOKEN", ""),
    ("EasyHotSpot key", r"ehsg_[A-Za-z0-9_-]{30,}", "EHS_GIT_TOKEN", ""),
)
SHAPE = [(label, re.compile(rf"(?<![A-Za-z0-9_-])(?:{rx})(?![A-Za-z0-9])"), env, link) for label, rx, env, link in SHAPES]
RENEW = ((r"gmail|EMAIL_HOST_PASSWORD", "https://myaccount.google.com/apppasswords"), (r"twilio", "https://console.twilio.com/"),
         (r"aws", "https://console.aws.amazon.com/iam/home#/security_credentials"), (r"stripe", "https://dashboard.stripe.com/apikeys"),
         (r"github", "https://github.com/settings/tokens"), (r"paypal", "https://developer.paypal.com/dashboard/applications"))
NAME = re.compile(r"pass(word|wd|phrase|code)?$|pwd$|secret|token|api_?key|auth_?key|private_?key|access_?key|signing_?key|"
                  r"encryption_?key|credential|webhook_url$|(^|_)(dsn|pw|pin)$", re.I)
NAME_NOT = re.compile(r"(_|^)(url|uri|path|file|field|name|header|prefix|label|age|timeout|type|min|max|len|length|help|text|error|message|"
                      r"hint|title|expiry|expires|lifetime|algorithm|class|backend|validators?|hashers?|template|view|model|id)$|public|placeholder|"
                      r"csrf|reset|forgot|(^|_)(no|has|is|show|check|verify|confirm|change)_", re.I)
SIGNING = re.compile(r"^(DJANGO_|FLASK_|APP_|JWT_|SESSION_|COOKIE_)?SECRET(_KEY)?$|SIGNING_KEY$", re.I)
FAKE = re.compile(r"^(<.*>|\[.*\]|\{.*\}|\$.*|%.*%|x{3,}.*|\*+|\.{3,}|-+|n/?a|none|null|undefined|true|false)$|"
                  r"^(your|my|change|replace|insert|enter|put|paste|add|example|sample|dummy|fake|todo|placeholder|redacted|removed)[\W_\d]|"
                  r"change[-_ ]?(me|this)|example\.(com|org)|not[-_ ]?secret|_here$|your[-_]", re.I)
COMMON = {"password", "passwd", "secret", "token", "postgres", "root", "admin", "test", "guest", "user", "mysql", "redis", "changeme",
          "password1", "password123", "admin123", "123456", "12345678", "123456789", "qwerty", "letmein"}
GMAIL = re.compile(r"^[a-z]{4}( [a-z]{4}){3}$")
DSN = re.compile(r"^[a-z][a-z0-9+.-]*://[^\s/@]*:[^\s/@]+@[^\s/]+", re.I)


def entropy(s):
    return -sum(n / len(s) * math.log2(n / len(s)) for n in (s.count(c) for c in set(s))) if s else 0.0


def hint(value):
    """What a page may show of it: enough to recognise a long token, nothing of a short password."""
    return (value[:4] if len(value) >= 24 else "") + "••••••"


def upper(name):
    """apiKey, api-key, Api Key → API_KEY"""
    n = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name or "")
    n = re.sub(r"[^A-Za-z0-9]+", "_", n).strip("_").upper()[:50]
    return n if re.match(r"[A-Z_]", n) else ("KEY_" + n if n else "")


def shape(value):
    """(what it is, usual env name) when the whole value has a known shape."""
    for label, rx, env, _link in SHAPE:
        if rx.fullmatch(value):
            return label, env
    return None


def judge(name, value, path=""):
    """Is this value, written under this name in this file, something to hide? → (what it is, env name, sure) or None"""
    value = value.strip()
    if not 6 <= len(value) <= 4000 or "\n" in value or FAKE.search(value):
        return None
    got = shape(value)
    if got:
        return got[0], got[1], True
    if DSN.match(value) and not re.search(r"[{<$%]\w*[}>]?:|:\$|:\{|:<|:%\(", value):
        pw = unquote(urlsplit(value).password or "") if value.count("@") == 1 else "x"
        if pw and not FAKE.search(pw):
            near = re.search(r"@(localhost|127\.|\[::1|0\.0\.0\.0)", value)
            return "address with a password in it", upper(name) if name else "", \
                pw.lower() not in COMMON and len(pw) >= 6 and not near and not TESTS.search(path)
        return None
    if value.startswith("django-insecure-"):
        return "Django secret key", "SECRET_KEY", True
    if not name or not NAME.search(name) or NAME_NOT.search(name):
        return None
    if TESTS.search(path) or value.lower() in COMMON and not SETTINGS.search(path):
        return None
    if re.search(r"\\[\w(){}\[\].$^+*?/-]|\(\?|\[\^?\w-|\]\{|\)\$$", value):
        return None                                                  # a pattern, not a value
    if " " in value and not GMAIL.match(value) or re.match(r"^(/|\./|https?://[^@]*$)", value) and "webhook" not in name.lower():
        return None
    if re.match(r"^[A-Za-z_]+([./:_-][A-Za-z_]+)+$", value) and not re.search(r"[a-z][A-Z]\w*[a-z][A-Z]", value) or re.search(r"\{\w*\}|%[sd(]", value):
        return None                                                  # accounts:password_reset, a.b.Class, templates
    what = "password" if re.search(r"pass|pwd|(^|_)pw$|pin$", name, re.I) else "token" if re.search(r"token", name, re.I) else "secret key"
    mixed = bool(re.search(r"\d", value)) + bool(re.search(r"[A-Za-z]", value)) + bool(re.search(r"[^A-Za-z0-9]", value)) >= 2
    sure = value.lower() not in COMMON and (bool(SETTINGS.search(path)) and (mixed or len(value) >= 10) or entropy(value) >= 3.2 and mixed and len(value) >= 12)
    return what, upper(name), sure


def renew(name, what=""):
    for label, _rx, env, link in SHAPE:
        if link and (label == what or env == name):
            return link
    return next((u for pat, u in RENEW if re.search(pat, name, re.I)), "")


# ─────────────────────────────── each kind of file ───────────────────────────────

def finding(path, line, value, what, env, sure, how, why=""):
    return {"path": path, "line": line, "value": value, "what": what, "env": env, "sure": sure, "how": how, "why": why}


GETTERS = re.compile(r"(^|\.)(getenv|environ\.get|config|env|env\.str|env\.db|environ\.setdefault)$")


def _dotted(n):
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    return ".".join([n.id] + parts[::-1]) if isinstance(n, ast.Name) else ""


def py_strings(tree):
    """Every string constant that is a value (no docstrings, no keys, not inside f-strings):
    (node, the name it is given, the names around it, the env name when it is the default of os.environ.get(…))"""
    out = []

    def go(n, names, default=""):
        if isinstance(n, ast.Constant):
            if isinstance(n.value, (str, bytes)):
                out.append((n, names[-1] if names else "", names, default))
        elif isinstance(n, ast.JoinedStr):
            for v in n.values:
                if isinstance(v, ast.FormattedValue):
                    go(v.value, [])
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            t = n.targets[-1] if isinstance(n, ast.Assign) else n.target
            name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else \
                str(t.slice.value) if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) else ""
            if n.value is not None:
                go(n.value, [name] if name else [])
        elif isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                go(v, names + [str(k.value)] if isinstance(k, ast.Constant) else [])
        elif isinstance(n, ast.Call):
            env = ""
            if GETTERS.search(_dotted(n.func)) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                env = n.args[0].value
            go(n.func, [])
            for i, a in enumerate(n.args):
                if env and i == 0:
                    continue
                go(a, [env] if env else [], env if i == 1 else "")
            for k in n.keywords:
                go(k.value, [env] if env and k.arg == "default" else names[:1] + [k.arg or ""], env if k.arg == "default" else "")
        elif isinstance(n, (ast.BoolOp, ast.IfExp, ast.Return)):
            for c in ast.iter_child_nodes(n):
                if not (isinstance(n, ast.IfExp) and c is n.test):
                    go(c, names)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = n.body[1:] if n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) else n.body
            if hasattr(n, "args"):
                pos = n.args.posonlyargs + n.args.args
                for a, d in list(zip(pos[len(pos) - len(n.args.defaults):], n.args.defaults)) + list(zip(n.args.kwonlyargs, n.args.kw_defaults)):
                    if d is not None:
                        go(d, [a.arg])
            for c in body + list(getattr(n, "decorator_list", [])):
                go(c, [])
        elif isinstance(n, getattr(ast, "match_case", ())):
            for c in n.body:                                          # a pattern can't be a call
                go(c, [])
        else:
            for c in ast.iter_child_nodes(n):
                go(c, [])
    go(tree, [])
    return out


def _env_name(names, env):
    """DATABASES["default"]["PASSWORD"] → DB_PASSWORD; STRIPE = {"secret": …} → STRIPE_SECRET; EMAIL_PASSWORD stays."""
    if len(names) < 2:
        return env
    first, last = upper(names[0]), upper(names[-1])
    if first == "DATABASES":
        mid = upper(names[1]) if len(names) > 2 else "DEFAULT"
        return "DB_" + ("" if mid == "DEFAULT" else mid + "_") + last
    return f"{first}_{last}"[:50] if first and first not in last else env


def scan_python(path, text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return scan_text(path, text, "this file is not valid Python 3")
    out, seen = [], set()
    for node, name, names, default in py_strings(tree):
        v = node.value
        if isinstance(v, bytes):
            try:
                v = v.decode()
            except UnicodeDecodeError:
                continue
        got = judge(name, v, path)
        if got:
            what, env, sure = got
            env = default or (env if shape(v) and not (NAME.search(name or "") or re.match(r"^[A-Z][A-Z0-9_]+$", name or "")) else _env_name(names, upper(name)) or env)
            out.append(finding(path, node.lineno, v, what, env or "SECRET", sure, "code"))
            seen.add(v)
    longer = [n.value for n, *_ in py_strings(tree) if isinstance(n.value, str)]
    for f in scan_text(path, text, "inside a docstring or an f-string: take it out by hand"):
        if f["value"] not in seen and not any(f["value"] in s for s in seen):
            ln = text.splitlines()[f["line"] - 1]
            if any(f["value"] in s for s in longer) or f["value"] in ln.partition("#")[2]:
                f.update(how="code", why="")
            out.append(f)
    return out


JS_COMMENT = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*.*?\*/""", re.S)
JS_STRING = re.compile(r"""(["'`])((?:\\.|(?!\1)[^\\\n])*)\1""")
JS_BEFORE = re.compile(r"""(?:process\.env\.(\w+)\s*(?:\|\||\?\?)\s*|([\w$]+)["']?\s*(?::\s*[\w<>\[\]| ]+)?(\s*)([:=])\s*)$""")


def js_strings(text):
    """(start, end, value, name, env name of `process.env.X || "…"`, can it be replaced)"""
    code = JS_COMMENT.sub(lambda m: m.group(0) if m.group(1) else re.sub(r"[^\n]", " ", m.group(0)), text)
    out = []
    for m in JS_STRING.finditer(code):
        v = m.group(2)
        before, after = code[max(0, m.start() - 160):m.start()], code[m.end():m.end() + 20].lstrip()
        b = JS_BEFORE.search(before)
        env, name = (b.group(1) or "", b.group(1) or b.group(2) or "") if b else ("", "")
        ok = "\\" not in v and not (m.group(1) == "`" and "${" in v) and not after.startswith(":") \
            and not re.search(r"(\bimport|\bfrom|\brequire\s*\(|\bcase)\s*$", before) and not re.search(r"\benum\s+\w+\s*\{[^}]*$", before) \
            and bool(re.search(r"[=:(,\[]\s*$|\|\|\s*$|\?\?\s*$|\breturn\s*$", before)) \
            and not (b and b.group(4) == "=" and not b.group(3) and re.search(r"<\w[^>]*$", before))     # <Tag token="…">
        out.append((m.start(), m.end(), v, name, env, ok))
    return out


def scan_js(path, text, server=True):
    out, seen = [], set()
    for a, _b, v, name, env, ok in js_strings(text):
        got = judge(name, v, path)
        if got:
            why = "" if ok and server else "code for the browser: whatever is in it is public anyway. Use this key from your server, or limit it at its maker" \
                if not server else "the box can't rewrite this line safely"
            named = env or (upper(name) if name and NAME.search(name) else "") or got[1] or "SECRET"
            out.append(finding(path, text.count("\n", 0, a) + 1, v, got[0], named, got[2], "code" if ok and server else "hand", why))
            seen.add(v)
    return out + [f for f in scan_text(path, text, "inside a longer text, or a comment") if not any(f["value"] in s for s in seen)]


def parse_env(text):
    """The names and values of a .env file, the way dotenv reads it."""
    out = {}
    for ln in text.splitlines():
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]{0,60})\s*=\s*(.*?)\s*$", ln)
        if not m:
            continue
        v = m.group(2)
        q = re.match(r"""^(["'])(.*?)\1\s*(#.*)?$""", v)
        if q:
            v = q.group(2).replace("\\n", "\n").replace('\\"', '"') if q.group(1) == '"' else q.group(2)
        else:
            v = re.split(r"\s+#", v, maxsplit=1)[0]
        out[m.group(1)] = v
    return out


def compose_env(doc):
    """(service, name, value) of every setting in a docker-compose file."""
    for svc, s in ((doc or {}).get("services") or {}).items() if isinstance(doc, dict) and isinstance(doc.get("services"), dict) else ():
        raw = s.get("environment") if isinstance(s, dict) else None
        rows = raw.items() if isinstance(raw, dict) else (str(x).partition("=")[::2] for x in raw or [])
        for k, v in rows:
            if v is not None:
                yield str(svc), str(k), str(v)


def scan_compose(path, text):
    import yaml
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        return scan_text(path, text, "this file is not valid YAML")
    out, seen = [], set()
    for _svc, k, v in compose_env(doc):
        got = judge(k, v, path)
        if got:
            line = next((i for i, ln in enumerate(text.splitlines(), 1) if k in ln and v in ln), 1)
            ok = "$" not in v and "\\" not in v
            out.append(finding(path, line, v, got[0], k if re.match(r"^[A-Za-z_]\w*$", k) else upper(k), got[2], "compose" if ok else "hand",
                               "" if ok else "it has a $ in it, which Docker Compose reads in its own way"))
            seen.add(v)
    return out + [f for f in scan_text(path, text, "") if not any(f["value"] in s for s in seen)]


LINE = re.compile(r"""["']?([A-Za-z_][\w.-]{1,60})["']?\s*[:=]\s*(["']?)([^\s"',;]{6,400}|[a-z]{4}(?: [a-z]{4}){3})\2\s*[,;]?\s*$""")


def scan_text(path, text, why=""):
    """Any other file: known shapes anywhere, and `name: value` lines of configuration files."""
    out, seen = [], set()
    config = bool(CONFIG.search(path))
    how, said = ("file", "") if config else ("hand", why or "the box can't rewrite this kind of file safely")
    for i, ln in enumerate(text.splitlines(), 1):
        if len(ln) > 20000:
            continue
        for label, rx, env, _l in SHAPE:
            for m in rx.finditer(ln):
                if m.group(0) not in seen and not FAKE.search(m.group(0)):
                    seen.add(m.group(0))
                    out.append(finding(path, i, m.group(0), label, env, True, how, said))
        for m in re.finditer(r"[a-z][a-z0-9+.-]*://[^\s/@\"'<>]*:[^\s/@\"'<>]+@[^\s\"'<>`)]+", ln):
            got = judge("", m.group(0), path)
            if got and m.group(0) not in seen:
                seen.add(m.group(0))
                out.append(finding(path, i, m.group(0), got[0], "DATABASE_URL" if "sql" in m.group(0)[:12] or "postgres" in m.group(0)[:12] else "SERVICE_URL",
                                   got[2], how, said))
        m = LINE.search(ln) if config else None
        if m and m.group(3) not in seen and not any(m.group(3) in s for s in seen):
            got = judge(m.group(1).rpartition(".")[2], m.group(3), path)
            if got:
                seen.add(m.group(3))
                out.append(finding(path, i, m.group(3), got[0], got[1], got[2], how, said))
    return out


def sqlite_people(data):
    """How many rows the users / sessions tables of a committed SQLite file have."""
    import os
    import sqlite3
    import tempfile
    n = 0
    fd, tmp = tempfile.mkstemp(suffix=".sqlite3")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        c = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        try:
            for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                if re.search(r"user$|users$|customer|session|account|token", t, re.I):
                    n += c.execute('SELECT count(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
        finally:
            c.close()
    except sqlite3.Error:
        return 0
    finally:
        os.unlink(tmp)
    return n


def wanted(path):
    return not SKIP_DIR.search(path) and not SKIP_FILE.search(path)


def scan_file(path, data, server_js=True):
    """Everything to hide in one file."""
    base = path.rsplit("/", 1)[-1]
    if data[:16] == b"SQLite format 3\x00":
        n = sqlite_people(data)
        return [finding(path, 0, "", f"database file with {n} rows of users or sign-ins", "", False, "db",
                        "Pulling this change also deletes the file on your own computer: copy it first if you use it there.")] if n else []
    if KEY_FILE.search(path) and data:
        return [finding(path, 0, "", "private key file", "", True, "file")]
    if len(data) > LIMIT or b"\x00" in data[:8000]:
        return []
    text = data.decode("utf-8", errors="replace")
    if "-----BEGIN" in text and re.search(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----\s*[A-Za-z0-9+/=\s\\n]{60,}", text):
        code = re.search(r"\.(py|js|ts|php|java|go|rb|dart|kt|md)$", base)
        return [finding(path, text[:text.index("-----BEGIN")].count("\n") + 1, "", "private key", "", not TESTS.search(path), "hand" if code else "file",
                        "a key of several lines inside code: put it in its own file, then look again" if code else "")]
    if ENV_FILE.search(path):
        if ENV_SAMPLE.search(path):
            return [{**f, "how": "hand", "why": "a sample should hold names, not real values"} for k, v in parse_env(text).items()
                    if (got := judge(k, v, path)) and got[2] for f in [finding(path, 0, v, got[0], k, True, "hand")]]
        rows = parse_env(text)
        bad = [k for k, v in rows.items() if judge(k, v, path)]
        return [finding(path, 0, "", f".env file with {len(rows)} settings" + (f", {len(bad)} of them passwords or keys" if bad else ""), "", True,
                        "env" if base == ".env" else "file")] if rows else []
    if path.endswith(".py"):
        return scan_python(path, text)
    if re.search(r"\.(js|cjs|mjs|ts)$", path) or re.search(r"\.(jsx|tsx)$", path):
        return scan_js(path, text, server_js)
    if COMPOSE.search(path):
        return scan_compose(path, text)
    return scan_text(path, text)


SERVER_DEPS = ("express", "fastify", "koa", "@nestjs/core", "@hapi/hapi", "telegraf", "discord.js", "nodemailer", "socket.io", "restify")
BUNDLERS = ("vite", "react-scripts", "@angular/cli", "@vue/cli-service", "parcel", "webpack", "next", "nuxt", "@sveltejs/kit", "expo", "react-native")


def server_js(path, package):
    """Does this JavaScript run on a server (process.env is there), or in people's browsers?"""
    if re.search(r"(^|/)(public|static|assets|client|frontend|www|browser)/", path):
        return False
    try:
        pkg = json.loads(package or "{}")
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    except (ValueError, AttributeError):
        return False
    if not package:
        return False
    if any(d in deps for d in BUNDLERS):
        return bool(re.search(r"(^|/)(server|api|backend)(/|\.)", path)) and not any(d in deps for d in ("next", "nuxt", "expo", "react-native"))
    return True


def used_names(text):
    return set(re.findall(r"\b[A-Z][A-Z0-9_]{2,60}\b", text))
