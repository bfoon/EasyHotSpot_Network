"""The Wi-Fi login page and the emergency: an SOS button for everyone who connects, and the alert while it is on.

Shown on the box's own login pages and on uploaded designs (TapTap Portal Studio, Mikhmon…), where a small block is
added before </body>. Phones joining the Wi-Fi also learn the app from the Captive Portal API (venue-info-url).
"""
import html

from django.db.models import Q

from ..models import Alert, SosSettings
from .core import network_of


def for_portal(ip=None):
    """{"url", "alert": {...} or None} — or None when the module or the setting is off."""
    from apps.core.modules import is_enabled
    if not is_enabled("panic") or not SosSettings.get().portal:
        return None
    net = network_of(ip) if ip else None
    qs = Alert.objects.filter(status="active").exclude(kind="checkin")
    qs = qs.filter(Q(only_network=False) | Q(network_id=net["id"])) if net else qs.filter(only_network=False)
    a = qs.order_by("-created").first()
    return {"url": "/sos/", "alert": {"title": a.title, "icon": a.icon, "level": a.level, "where": a.where(),
                                      "text": a.text[:300]} if a else None}


COLORS = {"emergency": "#c81e1e", "warning": "#b45309", "info": "#1d4ed8", "drill": "#4b5563"}


def snippet(info):
    """HTML for a designed page: the alert banner (if any) and a floating SOS button."""
    if not info:
        return ""
    out = ['<!-- EasyHotSpot: community emergency -->']
    a = info.get("alert")
    if a:
        color = COLORS.get(a["level"], "#c81e1e")
        lead = "DRILL — " if a["level"] == "drill" else ""
        out.append(
            f'<a href="{info["url"]}" style="position:fixed;left:0;right:0;top:0;z-index:2147483646;display:block;'
            f'background:{color};color:#fff;padding:12px 16px;font:700 16px/1.3 system-ui,sans-serif;text-decoration:none;'
            f'text-align:center;box-shadow:0 6px 20px rgba(0,0,0,.3)">{html.escape(a["icon"])} {lead}{html.escape(a["title"])}'
            + (f'<span style="display:block;font-weight:500;font-size:14px;opacity:.95">{html.escape(a["where"])}</span>'
               if a["where"] else "") + '<span style="display:block;font-weight:500;font-size:13px;opacity:.9">Tap for '
            'details and to answer</span></a>')
    out.append(f'<a href="{info["url"]}" aria-label="Emergency: get help" style="position:fixed;right:14px;bottom:14px;'
               'z-index:2147483646;width:62px;height:62px;border-radius:50%;background:#c81e1e;color:#fff;display:flex;'
               'align-items:center;justify-content:center;font:900 17px system-ui,sans-serif;letter-spacing:1px;'
               'text-decoration:none;box-shadow:0 0 0 6px rgba(200,30,30,.18),0 8px 22px rgba(0,0,0,.3)">SOS</a>')
    return "".join(out)


def with_sos(page, info):
    s = snippet(info)
    if not s:
        return page
    i = page.lower().rfind("</body>")
    return page[:i] + s + page[i:] if i >= 0 else page + s
