"""The other languages and files of a project: JavaScript/TypeScript, PHP, templates, Dockerfiles, compose files, Dart, Java,
Go, C#… Read line by line, with a small memory: which variables hold something a visitor sent."""
import re

from .pycode import TESTY
from .rules import found, lower

JS_WEB = r"(?:\breq(?:uest)?\.(?:query|body|params|headers|cookies)\b|\bctx\.(?:query|params|request\.body)\b|\blocation\.(?:hash|search|href)\b|\bdocument\.(?:URL|referrer|location)\b|" \
         r"\bnew URLSearchParams\((?:window\.|document\.)?location|\b(?:searchParams|useSearchParams\(\))\.get\b|\bwindow\.name\b)"
PHP_WEB = r"\$_(?:GET|POST|REQUEST|COOKIE|FILES|SERVER\[['\"](?:HTTP_|QUERY|REQUEST_URI|PHP_SELF))"
JS_TESTS = re.compile(r"\.(test|spec|stories)\.\w+$|(^|/)(__tests__|test|tests|e2e|cypress|fixtures|examples?|scripts)/", re.I)
JS_CLEAN = r"DOMPurify|sanitize|escapeHtml|\besc\(|encodeURIComponent|parseInt|Number\(|textContent|\bescape\("


def _lines(text):
    for i, ln in enumerate(text.split("\n"), 1):
        if i > 30000:
            return
        yield i, ln[:2000]


def _memory(text, web, decl, clean):
    """{variable: (line, code)} for variables that were filled from outside, two steps deep."""
    got = {}
    for _ in range(2):
        for i, ln in _lines(text):
            m = decl.search(ln)
            if not m or re.search(clean, ln) or re.search(r"\bfetch\(|\$\.(get|post|ajax)|axios", ln):
                continue
            right = ln[m.end():]
            if re.search(web, right):
                names, src = m.group(1), (i, ln.strip()[:160])
            else:
                src = next((got[v] for v in got if re.search(rf"(?<![\w$.]){re.escape(v)}(?![\w$])", right)), None)
                names = m.group(1) if src and re.search(r"[+`.]|=>|\(", right) else ""
            for v in re.findall(r"[\w$]+", re.sub(r":\s*[\w$]+", "", names or "")):
                got.setdefault(v, src)
    return got


def _origin(ln, web, mem, at=0):
    if re.search(web, ln):
        return True
    for v, src in mem.items():
        if at and not 0 <= at - src[0] <= (60 if len(v) > 1 else 8):                    # another function, most likely
            continue
        if re.search(rf"(?<![\w$.'\"]){re.escape(v)}(?![\w$'\"])", ln):
            return src
    return None


def _shown(right, mem):
    """Is one of these variables itself put into the HTML, and not only asked about?"""
    return any(re.search(rf"\$\{{\s*{re.escape(v)}(?![\w$(])[\w.\[\]]*\s*(\|\|[^}}]*)?\}}|\+\s*{re.escape(v)}(?![\w$])\s*(?![?(.]|\s)|^\s*{re.escape(v)}\s*(;|\+|$)", right) for v in mem)


def _hit(rule, path, i, ln, src, testy=False, sure="likely", **kw):
    here = {"path": path, "line": i, "text": ln.strip()[:160]}
    flow = [{"path": path, "line": src[0], "text": src[1]}, here] if isinstance(src, tuple) and src[0] != i else [here] if src else []
    r = found(rule, path, i, ln, "maybe" if testy else sure, flow=flow, **kw)
    if testy:
        r["level"] = lower(r["level"])
    return r


def javascript(path, text):
    rows, testy = [], bool(JS_TESTS.search(path))
    server = bool(re.search(r"require\(['\"](express|koa|fastify|http|child_process|fs|mysql2?|pg|sqlite3)|from ['\"](express|koa|fastify|@nestjs|child_process|node:|fs|mysql2?|pg)", text))
    mem = _memory(text, JS_WEB, re.compile(r"(?:const|let|var)\s+(\{[^}]*\}|[\w$]+)\s*(?::\s*[\w<>\[\]]+\s*)?="), JS_CLEAN)
    if server and testy is False and re.search(r"/scripts?/", path):
        mem = {}
    for i, ln in _lines(text):
        s = ln.strip()
        if s.startswith(("//", "*", "/*")) or len(ln) > 1500:
            continue
        clean = re.search(JS_CLEAN, ln)
        m = re.search(r"\.(?:innerHTML|outerHTML)\s*\+?=(?!=)\s*(.+)|\.insertAdjacentHTML\([^,]+,\s*(.+)|document\.write(?:ln)?\((.+)|\$\([^)]*\)\.(?:html|append|prepend|after|before)\((.+)", ln)
        if m and not clean:
            right = next(x for x in m.groups() if x)
            src = _origin(right, JS_WEB, mem, i)
            if src and (src is True or _shown(right, mem)):
                rows.append(_hit("xss", path, i, ln, src, testy, "likely"))
            elif re.search(r"\$\{(?!\s*[\w.]*(?:length|[iI]d|[cC]ount|[iI]ndex|[nN]um(?:ber)?|i|n|pk)\s*\})(?!\s*(?:JSON|Math|Number|parseInt|new Date|esc|escape\w*|h|E|x)\b)|\+\s*[a-z][\w$.]*\.(?:name|title|text|message|body|comment|description|label|email|content)\b", right):
                rows.append(_hit("safe", path, i, ln, None, testy, "maybe", title="HTML is put together from data", how="Use textContent, or escape each value before it goes into the HTML."))
        if re.search(r"dangerouslySetInnerHTML|v-html\s*=|\[innerHTML\]\s*=|bypassSecurityTrustHtml|\{@html\s", ln) and not clean:
            rows.append(_hit("safe", path, i, ln, None, testy, "maybe", level="medium"))
        if re.search(r"(?<![\w.])eval\s*\(|new\s+Function\s*\(", ln):
            src = _origin(ln, JS_WEB, mem, i)
            rows.append(_hit("code" if src else "eval", path, i, ln, src, testy, "likely" if src else "maybe"))
        if re.search(r"(?<![\w.$])(?:cp\.|child_process\.)?exec(?:Sync)?\s*\(\s*(?:`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+|[\w$.]+\s*[,)])", ln) and "child_process" in text:
            src = _origin(ln, JS_WEB, mem, i)
            rows.append(_hit("cmd" if src else "shell", path, i, ln, src, testy, "likely" if src else "maybe"))
        if re.search(r"\.(?:query|execute|raw|\$queryRawUnsafe|\$executeRawUnsafe)\s*\(\s*(?:`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)", ln) and re.search(r"\b(select|insert|update|delete|where|from)\b", ln, re.I):
            src = _origin(ln, JS_WEB, mem, i)
            rows.append(_hit("sql" if src else "sql-built", path, i, ln, src, testy, "sure" if src else "maybe", how="Give the values apart: db.query(\"… WHERE id = ?\", [id])."))
        if server and re.search(r"\b(?:readFile|readFileSync|createReadStream|sendFile|download|unlink|writeFile)(?:Sync)?\s*\(", ln) and (src := _origin(ln, JS_WEB, mem, i)) and "basename" not in ln:
            rows.append(_hit("path", path, i, ln, src, testy, "likely", how="Take only path.basename(name), join it to a fixed folder, and check that path.resolve() still begins with that folder."))
        if server and re.search(r"\b(?:fetch|axios(?:\.\w+)?|got|request)\s*\(\s*(?!['\"`]https?://[^$'\"]+/)", ln) and (src := _origin(ln, JS_WEB, mem, i)) and not re.search(r"\(\s*['\"`]/", ln):
            rows.append(_hit("ssrf", path, i, ln, src, testy, "maybe"))
        if re.search(r"\bres\.redirect\s*\(|\b(?:window\.)?location(?:\.href)?\s*=(?!=)|location\.(?:assign|replace)\(", ln) and not re.search(r"['\"`]/", ln.split("redirect")[-1].split("=", 1)[-1][:6]):
            right = re.split(r"redirect\s*\(|=(?!=)|assign\(|replace\(", ln, maxsplit=1)[-1]
            src = _origin(re.sub(r"location\.(pathname|href)", "", right), JS_WEB, mem, i)
            if src and not clean:
                rows.append(_hit("redirect", path, i, ln, src, testy, "maybe"))
        if re.search(r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED.{0,8}0", ln):
            rows.append(_hit("tls", path, i, ln, None, testy, "sure", how="Take rejectUnauthorized: false away."))
        if re.search(r"Access-Control-Allow-Origin['\"]?\s*[,:]\s*['\"]\*", ln):
            rows.append(_hit("cors", path, i, ln, None, testy, "maybe", level="low"))
        if re.search(r"(?:token|secret|password|otp|code|session\w*|nonce)\w*\s*[:=][^=\n]{0,60}Math\.random\(", ln, re.I):
            rows.append(_hit("random", path, i, ln, None, testy, "likely", how="Use crypto.randomBytes(32).toString(\"hex\") or crypto.getRandomValues."))
        if re.search(r"localStorage\.setItem\(\s*['\"][^'\"]*(token|jwt|password|secret)", ln, re.I):
            rows.append(_hit("storage", path, i, ln, None, testy, "maybe"))
        if re.search(r"\.postMessage\([^;]*,\s*['\"]\*['\"]", ln):
            rows.append(_hit("postmsg", path, i, ln, None, testy, "maybe"))
        if re.search(r"createHash\(['\"](md5|sha1)['\"]\).{0,60}passw", ln, re.I):
            rows.append(_hit("hash", path, i, ln, None, testy, "likely", how="Use bcrypt or argon2."))
    return rows


def php(path, text):
    rows, testy = [], bool(TESTY.search(path))
    clean = r"\(int\)|intval|htmlspecialchars|htmlentities|prepare\(|escapeshellarg|basename\(|filter_var|real_escape_string|\be\("
    mem = _memory(text, PHP_WEB, re.compile(r"(\$\w+)\s*\.?=(?!=)"), clean)
    mem = {f"${k}" if not k.startswith("$") else k: v for k, v in mem.items()}

    def origin(ln):
        return True if re.search(PHP_WEB, ln) else next((s for v, s in mem.items() if re.search(re.escape(v) + r"(?!\w)", ln)), None)
    for i, ln in _lines(text):
        if ln.strip().startswith(("//", "#", "*", "/*")):
            continue
        src = origin(ln)
        ok = re.search(clean, ln)
        for rule, rx, how in (("sql", r"(?:mysqli?_query|->query|->exec|DB::(?:raw|select|statement)|whereRaw)\s*\(", "Use a prepared statement: $db->prepare(\"… WHERE id = ?\")."),
                              ("cmd", r"(?<![\w>:])(?:system|exec|shell_exec|passthru|popen|proc_open)\s*\(", "Use escapeshellarg() on each value, or no shell at all."),
                              ("code", r"(?<![\w>:])(?:eval|assert|create_function)\s*\(", None), ("deserial", r"(?<!\w)unserialize\s*\(", "Use json_decode."),
                              ("path", r"(?<![\w>:])(?:include|require|include_once|require_once|file_get_contents|fopen|readfile|unlink|move_uploaded_file)\b", "Compare the name with a fixed list."),
                              ("redirect", r"header\s*\(\s*['\"]Location:", None), ("xss", r"(?:\becho\b|<\?=|\bprint\b|\{!!)", "Use htmlspecialchars($value), or {{ $value }} in Blade.")):
            if re.search(rx, ln) and not ok:
                if src:
                    rows.append(_hit(rule, path, i, ln, src, testy, "likely", **({"how": how} if how else {})))
                elif rule == "sql" and re.search(r"\"[^\"]*(where|values|set)\b[^\"]*\$\w|'\s*\.\s*\$", ln, re.I):
                    rows.append(_hit("sql-built", path, i, ln, None, testy, "maybe", how=how))
        if re.search(r"(?:md5|sha1)\s*\([^)]*pass", ln, re.I):
            rows.append(_hit("hash", path, i, ln, None, testy, "likely", how="Use password_hash() and password_verify()."))
        if re.search(r"CURLOPT_SSL_VERIFY(PEER|HOST)\s*,\s*(false|0)", ln, re.I):
            rows.append(_hit("tls", path, i, ln, None, testy, "sure"))
    return rows


def template(path, text, django=True):
    rows = []
    for i, ln in _lines(text):
        for m in re.finditer(r"\{\{[^}]*\|\s*safe\b[^}]*\}\}", ln):
            if not re.search(r"json_script|escape|tojson|linebreaks|markdown", m.group(0)):
                rows.append(_hit("safe", path, i, m.group(0), None, bool(TESTY.search(path)), "maybe"))
        if re.search(r"\{%\s*autoescape\s+(off|false)", ln) and not path.endswith((".txt", ".js", ".xml")):
            rows.append(_hit("safe", path, i, ln, None, False, "maybe", title="A part of the page shows everything unchanged"))
        if re.search(r"<script[^>]+src=[\"']http://", ln):
            rows.append(_hit("http", path, i, ln, None, False, "sure", title="The page loads a script over an unprotected connection", level="medium"))
    if django and "{%" in text:
        for m in re.finditer(r"<form\b[^>]*method\s*=\s*[\"']?post[^>]*>(.*?)</form>", text, re.I | re.S):
            if "csrf_token" not in m.group(1) and not re.search(r"action\s*=\s*[\"']https?://", m.group(0)[:400]) and "{% include" not in m.group(1) and "$(" not in m.group(0)[:400]:
                i = text.count("\n", 0, m.start()) + 1
                rows.append(_hit("csrf-form", path, i, m.group(0).split(">")[0] + ">", None, False, "likely"))
    return rows


def docker(path, text):
    rows, name = [], path.rsplit("/", 1)[-1].lower()
    if "compose" in name:
        import yaml
        try:
            doc = yaml.safe_load(text)
        except (yaml.YAMLError, RecursionError):
            return rows
        lines = text.split("\n")

        def at(service, word):
            on = False
            for i, ln in enumerate(lines, 1):
                if re.match(rf"\s+{re.escape(service)}:\s*$", ln):
                    on = True
                if on and word in ln:
                    return i, ln
            return 1, word
        svcs = doc.get("services") if isinstance(doc, dict) else None
        for s, d in (svcs or {}).items() if isinstance(svcs, dict) else ():
            if not isinstance(d, dict):
                continue
            if d.get("privileged") is True:
                i, ln = at(s, "privileged")
                rows.append(_hit("docker-priv", path, i, f"{s}: {ln.strip()}", None, False, "sure"))
            for v in d.get("volumes") or []:
                if "docker.sock" in str(v):
                    i, ln = at(s, "docker.sock")
                    rows.append(_hit("docker-sock", path, i, f"{s}: {ln.strip()}", None, False, "sure"))
            if re.search(r"(postgres|mysql|mariadb|mongo|redis|elasticsearch|memcached)", str(d.get("image", "")).split(":")[0]):
                for p in d.get("ports") or []:
                    pub = p.get("host_ip") if isinstance(p, dict) else str(p)
                    if not str(pub).startswith(("127.", "localhost", "[::1]")) and (isinstance(p, dict) or ":" in str(p)):
                        i, _ln = at(s, "ports")
                        rows.append(_hit("db-port", path, i, f"{s}: ports {p}", None, False, "sure"))
    else:
        users = re.findall(r"(?mi)^\s*USER\s+(\S+)", text)
        last = [i for i, ln in _lines(text) if re.match(r"\s*(CMD|ENTRYPOINT)\b", ln, re.I)]
        if last and (not users or users[-1] in ("root", "0")):
            rows.append(_hit("docker-root", path, last[-1], text.split("\n")[last[-1] - 1], None, False, "likely"))
        for i, ln in _lines(text):
            if re.search(r"curl[^|]*http://[^|]*\|\s*(ba)?sh", ln):
                rows.append(_hit("http", path, i, ln, None, False, "sure", title="A script from the internet is run without a protected connection", level="medium"))
    return rows


# other languages: only what is wrong wherever it stands
OTHER = {
    "dart": ((r"badCertificateCallback\s*=.*(=>\s*true|return\s+true)", "tls", "sure"), (r"['\"]http://(?!localhost|127\.|10\.|192\.168|schemas|www\.w3)", "http", "maybe"),
             (r"Random\(\)[^;]*(token|otp|password)|(token|otp|password)\w*\s*=[^;]*Random\(\)", "random", "likely"), (r"rawQuery\(\s*['\"][^'\"]*\$", "sql-built", "maybe")),
    "java": ((r"(?:createStatement\(\)|statement|stmt)\.execute\w*\([^)]*\"\s*\+", "sql-built", "likely"), (r"Runtime\.getRuntime\(\)\.exec\([^)]*\+", "shell", "maybe"),
             (r"ObjectInputStream\(", "pickle", "maybe"), (r"(ALLOW_ALL_HOSTNAME_VERIFIER|NoopHostnameVerifier)", "tls", "sure"), (r"rawQuery\([^,]*\"\s*\+", "sql-built", "maybe"), (r"new Random\(\).{0,60}(token|otp)", "random", "maybe")),
    "go": ((r"\.(?:Query|Exec|QueryRow)(?:Context)?\([^)]*fmt\.Sprintf\(", "sql-built", "likely"), (r"InsecureSkipVerify:\s*true", "tls", "sure"), (r"exec\.Command\(\s*\"(?:ba)?sh\",\s*\"-c\",\s*[^\"]", "shell", "maybe"),
           (r"template\.HTML\(", "safe", "maybe")),
    "cs": ((r"new SqlCommand\([^)]*(\"\s*\+|\$\")", "sql-built", "likely"), (r"ServerCertificateCustomValidationCallback\s*=.*true", "tls", "sure"), (r"BinaryFormatter\(", "pickle", "likely"), (r"Html\.Raw\(", "safe", "maybe")),
    "rb": ((r"\.where\(\s*\"[^\"]*#\{", "sql-built", "likely"), (r"\.(html_safe)\b|raw\(", "safe", "maybe"), (r"YAML\.load\(", "yaml", "maybe"), (r"(?<![\w.])(system|exec)\(\s*\"[^\"]*#\{|`[^`]*#\{", "shell", "maybe"),
           (r"VERIFY_NONE", "tls", "sure"), (r"skip_before_action\s+:verify_authenticity_token|protect_from_forgery\s+with:\s*:null", "csrf", "maybe")),
    "sh": ((r"curl\s[^|]*(-k|--insecure)\b", "tls", "maybe"), (r"\beval\s+[\"']?\$", "eval", "maybe")),
}
OTHER.update(kt=OTHER["java"], rs=(), swift=())


def other(path, text, ext):
    rows = []
    for i, ln in _lines(text):
        if ln.strip().startswith(("//", "#", "*", "/*")):
            continue
        for rx, rule, sure in OTHER.get(ext) or ():
            if re.search(rx, ln):
                rows.append(_hit(rule, path, i, ln, None, bool(TESTY.search(path)), sure))
    return rows


def look(path, text, django=False):
    ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    name = path.rsplit("/", 1)[-1].lower()
    if name.startswith("dockerfile") or name.endswith(".dockerfile") or "compose" in name and ext in ("yml", "yaml"):
        return docker(path, text)
    if ext in ("js", "jsx", "ts", "tsx", "mjs", "cjs", "vue", "svelte"):
        return javascript(path, text)
    if ext == "php":
        return php(path, text)
    if ext in ("html", "htm", "jinja", "jinja2", "j2", "djhtml"):
        out = template(path, text, django)
        for m in re.finditer(r"(?is)<script\b(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text):
            shift = text.count("\n", 0, m.start(1))
            for r in javascript(path, m.group(1)):
                r["line"] += shift
                for s in r["flow"]:
                    s["line"] += shift
                out.append(r)
        return out
    return other(path, text, ext) if ext in OTHER else []
