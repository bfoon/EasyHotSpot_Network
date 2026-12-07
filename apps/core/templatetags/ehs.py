from django import template
from django.conf import settings
from django.utils.html import format_html

register = template.Library()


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
