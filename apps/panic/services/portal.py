"""The Wi-Fi login page and the emergency: an SOS button for everyone who connects, and the alert while it is on.

Shown on the box's own login pages and on uploaded designs (TapTap Portal Studio, Mikhmon…), where a small block is
added before </body>. Phones joining the Wi-Fi also learn the app from the Captive Portal API (venue-info-url).

A design made in TapTap Portal Studio can carry the **Emergency SOS block** (TapTap's static/studio/portal-render.js):
the box gives it everything it shows in ``window.EHS_SOS`` (in <head>, before the page draws) and in
``/sos/api/portal`` (for live alerts, and for a MikroTik page behind the box). The block marks the page
(``<html data-ehs-sos="button alert">``) and the box's own button and banner then stay out of its way — one SOS
button on the page, never two.
"""
import html
import json
import re

from django.core.cache import cache
from django.db.models import Q

from ..models import Alert, SosDevice, SosSettings
from .core import network_of, pulse


def _alert(ip):
    net = network_of(ip) if ip else None
    qs = Alert.objects.filter(status="active").exclude(kind="checkin")
    qs = qs.filter(Q(only_network=False) | Q(network_id=net["id"])) if net else qs.filter(only_network=False)
    a = qs.order_by("-created").first()
    return {"id": str(a.pk), "title": a.title, "icon": a.icon, "level": a.level, "where": a.where(),
            "text": a.text[:300], "at": a.created.isoformat()} if a else None, (net or {}).get("id")


def for_portal(ip=None):
    """What a login page shows, or None when the module or the setting is off:
    {"on", "url", "title", "area", "contacts", "app", "apk", "mb", "listening", "v", "alert": {...} or None}."""
    from apps.core.modules import is_enabled
    if not is_enabled("panic"):
        return None
    s = SosSettings.get()
    if not s.portal:
        return None
    from . import app
    v = pulse()["v"]
    alert, net = _alert(ip)
    key = f"panic:portal:{v}:{net}"
    listening = cache.get(key)
    if listening is None:                 # phones with the app nearby (a hint for the page; refreshed every 30 s)
        import datetime

        from django.utils import timezone
        listening = SosDevice.objects.filter(last_seen__gte=timezone.now() - datetime.timedelta(minutes=10)).count()
        cache.set(key, listening, 30)
    a = app.info()
    return {"on": True, "url": "/sos/", "title": s.title, "area": s.area_name(),
            "contacts": [{"name": c.get("name", ""), "number": c.get("number", "")} for c in (s.contacts or [])][:8],
            "app": bool(a.get("present")), "apk": "/sos/app.apk" if a.get("present") else "",
            "mb": a.get("mb") or 0, "listening": listening, "v": v, "alert": alert}


COLORS = {"emergency": "#c81e1e", "warning": "#b45309", "info": "#1d4ed8", "drill": "#4b5563"}
HIDE = ('<style>html[data-ehs-sos~="button"] .ehs-sos-fab,html[data-ehs-sos~="alert"] .ehs-sos-bar'
        '{display:none!important}</style>')
FAB_CSS = ("position:fixed;right:14px;bottom:14px;z-index:2147483646;width:62px;height:62px;border-radius:50%;"
           "background:#c81e1e;color:#fff;display:flex;align-items:center;justify-content:center;"
           "font:900 17px system-ui,sans-serif;letter-spacing:1px;text-decoration:none;"
           "box-shadow:0 0 0 6px rgba(200,30,30,.18),0 8px 22px rgba(0,0,0,.3)")
BAR_CSS = ("position:fixed;left:0;right:0;top:0;z-index:2147483646;display:block;color:#fff;padding:12px 16px;"
           "font:700 16px/1.3 system-ui,sans-serif;text-decoration:none;text-align:center;box-shadow:0 6px 20px rgba(0,0,0,.3)")


def is_on():
    """The SOS shows on login pages: the module is on and so is the setting."""
    from apps.core.modules import is_enabled
    try:
        return is_enabled("panic") and SosSettings.get().portal
    except Exception:
        return False


def _js(data):
    return (json.dumps(data, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def data_script(info):
    """For a designed page's Emergency SOS block: the box's SOS details before the page draws."""
    return f"<script>window.EHS_SOS={_js(info)};</script>" if info else ""


def snippet(info):
    """HTML for a designed page: the alert banner (if any) and a floating SOS button."""
    if not info:
        return ""
    out = ['<!-- EasyHotSpot: community emergency -->',
           HIDE]                          # a TapTap design with its own Emergency SOS block shows these itself
    a = info.get("alert")
    if a:
        color = COLORS.get(a["level"], "#c81e1e")
        lead = "DRILL — " if a["level"] == "drill" else ""
        out.append(
            f'<a class="ehs-sos-bar" href="{info["url"]}" style="position:fixed;left:0;right:0;top:0;z-index:2147483646;display:block;'
            f'background:{color};color:#fff;padding:12px 16px;font:700 16px/1.3 system-ui,sans-serif;text-decoration:none;'
            f'text-align:center;box-shadow:0 6px 20px rgba(0,0,0,.3)">{html.escape(a["icon"])} {lead}{html.escape(a["title"])}'
            + (f'<span style="display:block;font-weight:500;font-size:14px;opacity:.95">{html.escape(a["where"])}</span>'
               if a["where"] else "") + '<span style="display:block;font-weight:500;font-size:13px;opacity:.9">Tap for '
            'details and to answer</span></a>')
    out.append(f'<a class="ehs-sos-fab" href="{info["url"]}" aria-label="Emergency: get help" style="position:fixed;right:14px;bottom:14px;'
               'z-index:2147483646;width:62px;height:62px;border-radius:50%;background:#c81e1e;color:#fff;display:flex;'
               'align-items:center;justify-content:center;font:900 17px system-ui,sans-serif;letter-spacing:1px;'
               'text-decoration:none;box-shadow:0 0 0 6px rgba(200,30,30,.18),0 8px 22px rgba(0,0,0,.3)">SOS</a>')
    return "".join(out)


def with_sos(page, info):
    s = snippet(info)
    if not s:
        return page
    data = data_script(info)
    low = page.lower()
    h = low.find("</head>")
    if h >= 0:                                            # before the page's own scripts run
        page = page[:h] + data + page[h:]
    else:
        s = data + s                                      # no <head>: the block asks /sos/api/portal instead
    i = page.lower().rfind("</body>")
    return page[:i] + s + page[i:] if i >= 0 else page + s


# ------------------------------------------------------------------ a page that runs on a MikroTik
REMOTE_JS = """(function(){var B=%s,H=document.documentElement,fab=null,bar=null,v=null,
C={emergency:'#c81e1e',warning:'#b45309',info:'#1d4ed8',drill:'#4b5563'};
function get(u,cb){try{var x=new XMLHttpRequest();x.open('GET',u,true);x.timeout=6000;x.onload=function(){var j=null;
if(x.status===200){try{j=JSON.parse(x.responseText);}catch(e){}}cb(j);};x.onerror=x.ontimeout=function(){cb(null);};x.send();}
catch(e){cb(null);}}
function esc(t){return String(t==null?'':t).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function drop(e){if(e&&e.parentNode)e.parentNode.removeChild(e);return null;}
function draw(j){if(!j||!j.on){fab=drop(fab);bar=drop(bar);return;}v=j.v;var url=B+(j.url||'/sos/');
if(!fab){fab=document.createElement('a');fab.className='ehs-sos-fab';fab.setAttribute('aria-label','Emergency: get help');
fab.style.cssText=%s;fab.textContent='SOS';document.body.appendChild(fab);}fab.href=url;var a=j.alert;
if(!a){bar=drop(bar);return;}if(!bar){bar=document.createElement('a');bar.className='ehs-sos-bar';bar.style.cssText=%s;
document.body.appendChild(bar);}bar.href=url;bar.style.background=C[a.level]||'#c81e1e';
bar.innerHTML=esc(a.icon)+' '+(a.level==='drill'?'DRILL \u2014 ':'')+esc(a.title)+(a.where?'<span style="display:block;font-weight:500;font-size:14px;opacity:.95">'+esc(a.where)+'</span>':'')
+'<span style="display:block;font-weight:500;font-size:13px;opacity:.9">Tap for details and to answer</span>';}
function tick(){get(B+'/sos/pulse',function(p){if(p&&p.v!=null&&p.v!==v)get(B+'/sos/api/portal',draw);
setTimeout(tick,p?15000:30000);});}
get(B+'/sos/api/portal',function(j){draw(j);if(j&&j.on)setTimeout(tick,15000);});})();"""


def remote_parts(base):
    """For a page the router serves itself (a copy of the box's portal): (head, tail). The head tells a TapTap design's
    Emergency SOS block where the box is (window.EHS_SOS_BASE); the tail asks the box, live, and shows the SOS
    button and the alert that is on — on a router nothing can be baked into the page, it would be old at once."""
    b = _js(base.rstrip("/"))
    js = REMOTE_JS % (b, _js(FAB_CSS), _js(BAR_CSS))
    return (f"<script>window.EHS_SOS_BASE={b};</script>{HIDE}",
            f"<!-- EasyHotSpot: community emergency, live from the box --><script>{js}</script>")


def with_remote_sos(page, base):
    """``page`` (text) with the live SOS from the box at ``base`` (http://<box>), for a router to serve."""
    head, tail = remote_parts(base)
    m = re.search(r"<head[^>]*>", page, re.I)
    page = page[:m.end()] + head + page[m.end():] if m else head + page
    i = page.lower().rfind("</body>")
    return page[:i] + tail + page[i:] if i >= 0 else page + tail

