import functools
import hashlib

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()


@register.simple_tag
def asset(path):
    """A static URL that changes whenever the file does. nginx lets browsers keep /static/ for 7 days, so without
    this a box that just updated would keep running last week's JS and CSS in already-open browsers."""
    return f"{static(path)}?v={_asset_version(path)}"


@functools.lru_cache(maxsize=64)
def _asset_version(path):
    from django.contrib.staticfiles import finders
    try:
        with open(finders.find(path), "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()[:10]
    except (OSError, TypeError):
        return settings.VERSION


@register.filter
def bytes_h(n):
    from apps.hotspot.views import human_bytes
    return human_bytes(n)


@register.filter
def secs_h(n):
    from apps.hotspot.views import human_secs
    return human_secs(n)


@register.filter
def money(v):
    try:
        return format_html('<span class="text-money">{} <small>{}</small></span>', f"{float(v):,.2f}", settings.CURRENCY)
    except (TypeError, ValueError):
        return "—"


@register.filter
def status(v, label=None):
    return format_html('<span class="badge-st st-{}">{}</span>', str(v).lower().replace(" ", "_"), label or v)


@register.filter
def kbps(v):
    v = int(v or 0)
    if v < 1000:
        return f"{v} kbps"
    return f"{v // 1024} Mbps" if v % 1024 == 0 else f"{round(v / 1000, 1):g} Mbps"


@register.filter
def bps(v):
    """Bits a second, as people say it: 31.2 Mbps."""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        v = 0
    for u in ("bps", "kbps", "Mbps", "Gbps"):
        if v < 1000 or u == "Gbps":
            return f"{v:.0f} {u}" if u == "bps" or v >= 100 else f"{v:.1f} {u}"
        v /= 1000


@register.filter
def jsonify(v):
    """JSON text (autoescaped like any string when put in an attribute)."""
    import json
    return json.dumps(v, default=str)


@register.filter
def json_script_raw(v):
    """JSON safe to put inside <script type="application/json">: no '<', '>' or '&' can end the script."""
    import json
    from django.utils.safestring import mark_safe
    return mark_safe(json.dumps(v, default=str).translate({ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}))


@register.filter
def md(text):
    """Markdown as the manual writes it (lists, tables, **bold**, `code`, [[menu › paths]]) → safe HTML."""
    from django.utils.safestring import mark_safe

    from apps.help import manual
    return mark_safe(manual.blocks_html(manual.parse_blocks(str(text or "").splitlines()), manual.get()))


@register.filter
def lines(v):
    """A list as text, one item per line (for <pre>; a template tag can't hold a line break)."""
    return "\n".join(str(x) for x in (v or []))


@register.filter
def get(d, k):
    try:
        return d.get(k)
    except AttributeError:
        return None


@register.filter
def boolicon(v):
    return format_html('<i class="bi {}"></i>', "bi-check-circle-fill text-success" if v else "bi-dash-circle text-muted")


@register.simple_tag
def pct(a, b):
    try:
        return round(100 * float(a) / float(b))
    except (ZeroDivisionError, TypeError, ValueError):
        return 0


@register.filter
def bps(v):
    v = float(v or 0)
    for u in ("bps", "kbps", "Mbps", "Gbps"):
        if v < 1000:
            return f"{v:.0f} {u}" if u == "bps" else f"{v:.1f} {u}"
        v /= 1000
    return f"{v:.1f} Tbps"


@register.filter
def mtsafe(v):
    """Text going into a page a MikroTik serves: escaped, and a '$(' that is not ours never becomes a router variable."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe
    return mark_safe(escape(v if v is not None else "").replace("$(", "$&#40;"))


@register.filter
def color(v, default="#0b7a4b"):
    """A #rrggbb colour or the default (colours go into <style>)."""
    import re
    v = str(v or "").strip()
    return v if re.fullmatch(r"#[0-9A-Fa-f]{3}(?:[0-9A-Fa-f]{3})?", v) else default


@register.filter
def unix(v):
    """A unix timestamp (git) → an aware datetime, for |date and |naturaltime."""
    import datetime as _dt
    try:
        return _dt.datetime.fromtimestamp(int(v), tz=_dt.timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


@register.filter
def isotime(v):
    """An ISO 8601 string (stored in JSON) → an aware datetime."""
    import datetime as _dt
    try:
        d = _dt.datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)
