"""MikroTik hotspot pages, served by the box.

TapTap's Portal Studio pages, Mikhmon templates and most hotspot designs are written for a MikroTik's hotspot
folder: login.html, alogin.html, status.html, logout.html … full of $(variables) and $(if …) blocks that the
router fills in when it serves them. The box fills them in the same way from its own sessions, so every such
page works on the box unchanged — and the very same files can be copied to a MikroTik.

Syntax (RouterOS manual, "HotSpot customisation"):

    $(name)                                   a variable; $(name-esc) is the same value URL-escaped
    $(if name) … $(elif name) … $(else) … $(endif)
    $(if name == value)  $(if name != value)  value bare or in quotes

Unknown variables are empty, as on a MikroTik — except that a bare word such as jQuery's $(document) or
$(this) is left alone (a MikroTik would blank it and break the page). Values are made safe for every place a
page puts them (HTML text, attributes, JavaScript strings): none contains < > " ' \\ or a backtick.
"""
import hashlib
import html
import re
from urllib.parse import quote

TOKEN = re.compile(r"\$\((?:(if|elif)\s+([^)]*?)\s*|(else|endif)|([A-Za-z][A-Za-z0-9-]*))\)")
COND = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)\s*(?:(==|!=)\s*(.*))?$")
URL_VARS = {"link-login", "link-login-only", "link-logout", "link-status", "link-orig", "link-redirect",
            "link-advert", "link-orig-esc", "link-redirect-esc", "link-login-only-esc"}
# Variables a MikroTik knows even though they have no dash: always replaced (empty when the box has no value).
PLAIN = {"ip", "mac", "username", "error", "trial", "popup", "hostname", "identity", "uptime", "blocked", "var",
         "domain"}
SAFE_URL = re.compile(r"[^A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]")
MAX_DEPTH = 40


def esc_text(v):
    s = html.escape(str(v if v is not None else ""), quote=True)
    return s.replace("\\", "&#92;").replace("`", "&#96;").replace("\r", " ").replace("\n", " ")


def safe_url(v):
    """An http(s) address safe to drop anywhere in a page: anything unusual is %-escaped; other schemes are dropped."""
    s = str(v or "").strip()
    if not s:
        return ""
    if not re.match(r"^https?://", s, re.I) and not s.startswith("/"):
        return ""
    if s.startswith("//"):
        return ""
    return SAFE_URL.sub(lambda m: "".join(f"%{b:02X}" for b in m.group(0).encode("utf-8")), s).replace("'", "%27")


def _value(vars_, name):
    """(found, raw value) — "-esc" names are the URL-escaped value of the name without it."""
    if name in vars_:
        return True, vars_[name]
    if name.endswith("-esc") and name[:-4] in vars_:
        return True, quote(str(vars_[name[:-4]] or ""), safe="")
    return False, ""


def _out(vars_, name):
    found, raw = _value(vars_, name)
    if not found:
        return ""
    if name.endswith("-esc"):
        return str(raw)                          # already %-escaped: only safe characters left
    if name in URL_VARS:
        return safe_url(raw)
    return esc_text(raw)


def _truthy(vars_, cond):
    m = COND.match(cond.strip())
    if not m:
        return False
    name, op, want = m.group(1), m.group(2), m.group(3)
    _, raw = _value(vars_, name)
    have = str(raw if raw is not None else "")
    if not op:
        return have != ""
    want = (want or "").strip()
    if len(want) >= 2 and want[0] == want[-1] and want[0] in "'\"":
        want = want[1:-1]
    return (have == want) if op == "==" else (have != want)


def _parse(text):
    """Tokens → a tree: ("t", text) · ("v", name) · ("if", [(cond, children)…], else_children or None)."""
    root = []
    stack = [(root, None)]           # (children list being filled, open if-node)
    pos = 0
    for m in TOKEN.finditer(text):
        kw, cond, kw2, name = m.group(1), m.group(2), m.group(3), m.group(4)
        if name and name not in PLAIN and "-" not in name:
            continue                                        # $(document), $(this) …: page JavaScript, keep as is
        children = stack[-1][0]
        if m.start() > pos:
            children.append(("t", text[pos:m.start()]))
        pos = m.end()
        if kw == "if":
            if len(stack) > MAX_DEPTH:
                raise ValueError("$(if …) nested too deep")
            branch = []
            node = ("if", [(cond, branch)], None)
            children.append(node)
            stack.append((branch, node))
        elif kw == "elif" or kw2 == "else":
            if stack[-1][1] is None:
                continue                                    # stray $(else) / $(elif): MikroTik ignores it too
            node = stack[-1][1]
            branch = []
            if kw == "elif":
                node[1].append((cond, branch))
            else:
                node[1].append((None, branch))              # (None, …) marks the else branch
            stack[-1] = (branch, node)
        elif kw2 == "endif":
            if stack[-1][1] is not None:
                stack.pop()
        else:
            children.append(("v", name))
    if pos < len(text):
        stack[-1][0].append(("t", text[pos:]))
    return root


def _emit(nodes, vars_, out):
    for n in nodes:
        if n[0] == "t":
            out.append(n[1])
        elif n[0] == "v":
            out.append(_out(vars_, n[1]))
        else:
            for cond, branch in n[1]:
                if cond is None or _truthy(vars_, cond):
                    _emit(branch, vars_, out)
                    break


_CACHE = {}


def render(text, vars_):
    """Fill in a MikroTik page. ``vars_`` maps RouterOS variable names to raw (unescaped) values."""
    key = hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()
    tree = _CACHE.get(key)
    if tree is None:
        tree = _parse(text)
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = tree
    out = []
    _emit(tree, vars_, out)
    return "".join(out)


# ----------------------------------------------------------------- the box's values
def nice_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def variables(*, request, hs, base, ip="", mac="", error="", username="", dst="", session=None, identity=""):
    """Everything a MikroTik hotspot page may ask for, from the box. ``base`` is http://<portal host>/portal."""
    from apps.taptap.ros.values import fmt_duration
    host = hs.portal_host or ""
    dst = safe_url(dst) if dst else ""
    v = {
        "hostname": host, "identity": identity, "server-name": "hotspot", "server-address": host,
        "interface-name": "", "ip": ip or "", "mac": (mac or "").upper(), "login-by": "http-pap",
        "link-login-only": f"{base}/login", "link-logout": f"{base}/logout", "link-status": f"{base}/status",
        "link-advert": "", "link-orig": dst, "link-redirect": dst or f"{base}/status",
        "link-login": f"{base}/login" + (f"?dst={quote(dst, safe='')}" if dst else ""),
        "ssl-login": "no", "popup": "true", "trial": "yes" if hs.trial_enabled else "no", "http-status": "200",
        # The box takes the password as typed (HTTP PAP, like MikroTik's http-pap): no CHAP challenge, so every page
        # sends the plain password — members' own passwords included — and pages that always hash still log in.
        "chap-id": "", "chap-challenge": "",
        "error": error or "", "error-orig": error or "", "username": username or "", "blocked": "no",
        "logged-in": "no", "refresh-timeout": "1m", "refresh-timeout-secs": "60",
    }
    if session is not None:
        owner = session.voucher or session.member
        left = owner.seconds_left() if owner else None
        if session.trial:
            left = max(0, hs.trial_minutes * 60 - session.seconds)
        user = (session.voucher.code if session.voucher_id else session.member.username if session.member_id
                else f"T-{(session.mac or '').upper()}")
        from django.utils import timezone
        up = max(0, int((timezone.now() - session.started_at).total_seconds()))
        v.update({
            "logged-in": "yes", "username": user, "ip": session.ip or ip, "mac": (session.mac or mac or "").upper(),
            "uptime": fmt_duration(up), "uptime-secs": str(up),
            "session-time-left": fmt_duration(left) if left is not None else "",
            "session-time-left-secs": str(left) if left is not None else "",
            # RouterOS counts from the router's side: bytes-in = what the customer sent, bytes-out = what they got
            "bytes-in": str(session.bytes_up), "bytes-out": str(session.bytes_down),
            "bytes-in-nice": nice_bytes(session.bytes_up), "bytes-out-nice": nice_bytes(session.bytes_down),
            "packets-in": "0", "packets-out": "0", "session-id": str(session.pk)[:8],
        })
        bl = owner.bytes_left() if owner else None
        if bl is not None:
            v.update({"remain-bytes-total": str(bl), "remain-bytes-total-nice": nice_bytes(bl)})
    return v


# ----------------------------------------------------------------- safety net
RESCUE = """<script>/* EasyHotSpot: if this page cannot draw a way to log in, offer the box's own page */
(function(){function ok(){var b=document.body;if(!b)return true;if(b.querySelector('input:not([type=hidden]),button,a[href],select,textarea'))return true;
return (b.innerText||b.textContent||'').replace(/\\s+/g,'').length>40}
setTimeout(function(){try{if(ok())return;var a=document.createElement('a');a.href=%s;a.textContent='Tap here to log in';
a.style.cssText='position:fixed;left:50%%;top:40%%;transform:translateX(-50%%);z-index:2147483647;background:#0b7a4b;color:#fff;padding:16px 26px;border-radius:14px;font:700 18px system-ui,sans-serif;text-decoration:none;box-shadow:0 10px 30px rgba(0,0,0,.25)';
document.body.appendChild(a)}catch(e){}},6000)})();</script>"""


def with_rescue(page, classic_url):
    """A design that fails to draw (a script error, an old phone) still leaves the customer a way in."""
    import json
    snippet = RESCUE % json.dumps(classic_url).replace("<", "\\u003c")
    i = page.lower().rfind("</body>")
    return page[:i] + snippet + page[i:] if i >= 0 else page + snippet
