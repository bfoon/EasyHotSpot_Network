"""Which device opens a share link: recognised by a random cookie, described by what its browser says, and — when it is
on the box's own network — by its computer name and network card from the address list (DHCP leases)."""
import hashlib
import ipaddress
import re
import secrets

COOKIE = "ehs_visitor"
COOKIE_AGE = 2 * 365 * 86400
BOTS = re.compile(r"whatsapp/|facebookexternalhit|facebot|twitterbot|telegrambot|slackbot|discordbot|linkedinbot|skypeuripreview"
                  r"|googlebot|bingbot|bingpreview|applebot|yandex|duckduckbot|embedly|pinterest|vkshare|viber|safelinks|mattermost"
                  r"|(?<![a-z])(bot|crawler|spider)(?![a-z])", re.I)
PRIVATE = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10", "127.0.0.0/8", "::1/128"]


def ip_of(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def valid_ip(ip):
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None


def is_bot(ua):
    """A messenger or search engine fetching a preview: it must not use up a place meant for a person's device."""
    return bool(BOTS.search(ua or ""))


def describe(ua):
    """→ (browser, system, kind) from the browser's own words."""
    ua = ua or ""

    def ver(pat):
        m = re.search(pat, ua)
        return m.group(1).split(".")[0] if m else ""
    browser = ""
    for name, pat in (("Edge", r"Edg(?:A|iOS)?/([\d.]+)"), ("Opera", r"(?:OPR|OPiOS)/([\d.]+)"), ("Samsung Internet", r"SamsungBrowser/([\d.]+)"),
                      ("Firefox", r"(?:Firefox|FxiOS)/([\d.]+)"), ("Chrome", r"(?:Chrome|CriOS)/([\d.]+)"),
                      ("Safari", r"Version/([\d.]+).*Safari")):
        if re.search(pat, ua):
            browser = f"{name} {ver(pat)}"
            break
    m = re.search(r"Android ?([\d.]*)", ua)
    if m:
        os, kind = f"Android {m.group(1)}".strip(), "phone" if "Mobile" in ua else "tablet"
    elif "iPhone" in ua or "iPod" in ua:
        os, kind = "iOS " + ver(r"OS (\d+)"), "phone"
    elif "iPad" in ua:
        os, kind = "iPadOS " + ver(r"OS (\d+)"), "tablet"
    elif "Windows NT" in ua:
        os, kind = {"6.1": "Windows 7", "6.3": "Windows 8.1"}.get((re.search(r"NT ([\d.]+)", ua) or [0, ""])[1], "Windows 10/11"), "computer"
    elif "CrOS" in ua:
        os, kind = "ChromeOS", "computer"
    elif "Mac OS X" in ua:
        os, kind = "macOS", "computer"
    elif "Linux" in ua:
        os, kind = "Linux", "computer"
    else:
        os, kind = "", "computer"
    return browser[:40], os.strip()[:40], "bot" if is_bot(ua) else kind


def family(os):
    return (os or "").split(" ")[0].lower()


def on_the_network(ip):
    """(computer name, network card) of an address the box itself gave out; ("", "") for everyone else."""
    try:
        from apps.network.services import read_leases
        for r in read_leases():
            if r["ip"] == ip:
                return r["hostname"][:80], r["mac"][:17].lower()
    except Exception:                                    # noqa: BLE001 — no lease list: just not known
        pass
    return "", ""


def parse_networks(text):
    """"192.168.1.5, 10.0.0.0/8, local" → the cleaned text; ValueError names what is wrong."""
    out = []
    for part in re.split(r"[\s,;]+", str(text or "").strip()):
        if not part:
            continue
        if part.lower() in ("local", "lan", "wifi"):
            out.append("local")
            continue
        try:
            n = ipaddress.ip_network(part, strict=False)
        except ValueError:
            raise ValueError(f"“{part[:40]}” is not an address or a network (like 192.168.1.20 or 10.0.0.0/24).") from None
        out.append(str(n.network_address) if n.num_addresses == 1 else str(n))
    text = ", ".join(dict.fromkeys(out))
    if len(text) > 300:
        raise ValueError("Too many addresses.")
    return text


def allowed(ip, networks):
    if not networks:
        return True
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    nets = []
    for n in networks.split(", "):
        nets += PRIVATE if n == "local" else [n]
    return any(a in ipaddress.ip_network(n) for n in nets if ipaddress.ip_network(n).version == a.version)


def key_of(request):
    """The device's key (its cookie, hashed), or "" when it has none yet."""
    v = request.COOKIES.get(COOKIE, "")
    return hashlib.sha256(v.encode()).hexdigest() if re.fullmatch(r"[A-Za-z0-9_-]{30,60}", v) else ""


def new_cookie():
    v = secrets.token_urlsafe(30)
    return v, hashlib.sha256(v.encode()).hexdigest()


def set_cookie(request, response, value):
    response.set_cookie(COOKIE, value, max_age=COOKIE_AGE, httponly=True, samesite="Lax", secure=request.is_secure(), path="/f/")
