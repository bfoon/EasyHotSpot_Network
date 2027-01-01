"""What EasyProtect asks the box for: what the box's own Shield saw, and the dangerous names the people of this box warned each other of.
The phone is guarded without the box too; the box only adds to it."""
import datetime
import re

from django.http import HttpResponse
from django.utils import timezone

from apps.files import access
from apps.files.api import _data, _uuid, api
from apps.files.services.ops import OpError

from .models import Warned

NAME = re.compile(r"(?=.{4,253}$)([a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")
# a mistake with one of these would take half the internet from everybody
NEVER = ("google.com", "gstatic.com", "googleapis.com", "apple.com", "icloud.com", "microsoft.com", "windows.com", "whatsapp.com", "whatsapp.net", "facebook.com", "fbcdn.net", "instagram.com", "youtube.com", "cloudflare.com", "quad9.net", "amazonaws.com",
         "akamai.net", "github.com", "android.com", "mozilla.org", "wikipedia.org", "com.gm", "gov.gm", "edu.gm", "co.uk", "com.sn", "com.ng")


def _row(w):
    return {"id": str(w.pk), "name": w.name, "why": w.why, "by": access.display_name(w.by) if w.by else "", "ok": w.ok}


def shield():
    """The last day at the box, for its admins."""
    from apps.core.modules import is_enabled
    if not is_enabled("security"):
        return None
    from apps.security.models import BlockedHost, Incident, SecurityEvent
    day = timezone.now() - datetime.timedelta(days=1)
    live = Incident.objects.filter(drill=False).exclude(status__in=("resolved", "false_positive"))
    return {"events": SecurityEvent.objects.filter(ts__gte=day, drill=False).count(), "blocked": BlockedHost.objects.filter(active=True).count(), "open": live.count(),
            "rows": [{"title": i.title, "sev": i.severity, "at": i.last_seen.isoformat(), "n": i.event_count} for i in live[:6]]}


@api("GET", "POST")
def protect(request):
    """GET: everything. POST {name, why} warns; {id, do: "yes" | "no"} is an admin's answer."""
    u, boss = request.fuser, access.is_admin(request.fuser)
    if request.method == "POST":
        p = _data(request)
        if p.get("id"):
            if not boss:
                raise OpError("Only an admin decides that.")
            w = Warned.objects.filter(pk=_uuid(p["id"])).first()
            if w and p.get("do") == "yes":
                w.ok = True
                w.save()
            elif w:
                w.delete()
        else:
            n = str(p.get("name") or "").strip().lower().rstrip(".")
            if not NAME.fullmatch(n):
                raise OpError("That is not a name like example.com.")
            if n in NEVER:
                raise OpError("Too much hangs on that name. It stays open.")
            if Warned.objects.filter(by=u, created__gt=timezone.now() - datetime.timedelta(days=1)).count() >= 50:
                raise OpError("That were many today. Go on tomorrow.")
            w, new = Warned.objects.get_or_create(name=n, defaults={"by": u, "why": str(p.get("why") or "")[:200], "ok": boss})
            if boss and not w.ok:
                w.ok = True
                w.save()
    q = Warned.objects.select_related("by")
    return {"admin": boss, "names": list(q.filter(ok=True).values_list("name", flat=True)[:2000]), "wait": [_row(w) for w in q.filter(ok=False)[:50]] if boss else [], "mine": q.filter(by=u).count(), "shield": shield() if boss else None}


def profile(request):
    """For an iPhone: names are asked over a sealed line, at a service that does not know dangerous ones. iOS shows what is in it, and its owner says yes."""
    x = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>PayloadContent</key><array><dict>
<key>DNSSettings</key><dict><key>DNSProtocol</key><string>HTTPS</string><key>ServerAddresses</key><array><string>9.9.9.9</string><string>149.112.112.112</string><string>2620:fe::fe</string><string>2620:fe::9</string></array><key>ServerURL</key><string>https://dns.quad9.net/dns-query</string></dict>
<key>PayloadDescription</key><string>Internet names are asked over a sealed line at Quad9, which does not answer for known dangerous names.</string><key>PayloadDisplayName</key><string>EasyProtect names</string>
<key>PayloadIdentifier</key><string>gm.easysolutions.easyprotect.names</string><key>PayloadType</key><string>com.apple.dnsSettings.managed</string><key>PayloadUUID</key><string>6B1E4C52-0D7B-4C0B-9C39-5E1F6A7D2B10</string><key>PayloadVersion</key><integer>1</integer><key>ProhibitDisablement</key><false/>
</dict></array>
<key>PayloadDescription</key><string>Guards this iPhone on every network. You can take it off at any time in Settings, General, VPN and Device Management.</string><key>PayloadDisplayName</key><string>EasyProtect</string><key>PayloadOrganization</key><string>EasyHotSpot</string>
<key>PayloadIdentifier</key><string>gm.easysolutions.easyprotect</string><key>PayloadRemovalDisallowed</key><false/><key>PayloadType</key><string>Configuration</string><key>PayloadUUID</key><string>0E3D5B7C-91A4-4F0E-8E0B-2C7A4D61F3A8</string><key>PayloadVersion</key><integer>1</integer>
</dict></plist>
"""
    r = HttpResponse(x, content_type="application/x-apple-aspen-config")
    r["Content-Disposition"] = 'attachment; filename="EasyProtect.mobileconfig"'
    return r
