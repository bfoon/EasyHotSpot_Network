"""Shield › Country blocking (templates/security/countries.html, static/js/ehs-geoblock.js)."""
import datetime

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views import View

from apps.core.models import audit

from .models import CountryBlock, GeoSettings
from .services import geoblock as gb

DURATIONS = [("forever", "Until I lift it"), ("1h", "1 hour"), ("24h", "24 hours"), ("7d", "7 days"),
             ("30d", "30 days")]
_SPAN = {"1h": datetime.timedelta(hours=1), "24h": datetime.timedelta(hours=24), "7d": datetime.timedelta(days=7),
         "30d": datetime.timedelta(days=30)}
DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _countries():
    from apps.analytics import geo
    return sorted(({"cc": c, "name": geo.name(c), "flag": geo.flag(c)} for c in geo.codes()), key=lambda x: x["name"])


def _homexy():
    try:
        from apps.analytics.threats import home
        h = home()
        return {"x": h["x"], "y": h["y"], "label": h["label"]}
    except Exception:                                       # noqa: BLE001
        return None


def _you(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _left(seconds):
    if seconds is None:
        return ""
    if seconds < 3600:
        return f"{max(1, seconds // 60)} min"
    if seconds < 172800:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} days"


def _says(b):
    """In words: what a block stops, when, for how long."""
    what = (["its knocks"] if b.knocks else []) + (["customers going there" if b.who == "all" else
                                                    "hotspot customers going there"] if b.going else [])
    when = ""
    if b.start and b.end:
        when = f" from {b.start} to {b.end}"
    if b.days and len(b.days) < 7:
        when += " on " + ", ".join(DAY_SHORT[int(d)] for d in sorted(b.days))
    return " and ".join(what) + when


class CountriesView(View):
    def get(self, request):
        from apps.analytics import geo
        ss = GeoSettings.get()
        now = timezone.now()
        blocks = list(gb.live(now))
        for b in blocks:
            b.name, b.flag, b.says = geo.name(b.cc), geo.flag(b.cc), _says(b)
            b.left = int((b.until - now).total_seconds()) if b.until else None
            b.left_text = _left(b.left)
        world = gb.world()
        pick = gb.valid_cc(request.GET.get("cc"))
        state = {b.cc: {"in": b.knocks, "out": b.going, "watch": b.watch, "timed": b.timed} for b in blocks}
        data = {"blocks": state, "world": world["countries"], "total": world["total"], "home": gb.home_cc(),
                "only": sorted(ss.only) if ss.only_on else [], "only_watch": ss.only_mode == "watch",
                "names": {c["cc"]: [c["name"], c["flag"]] for c in _countries()}, "pick": pick,
                "paused": ss.paused, "homexy": _homexy()}
        only = [{"cc": c, "name": geo.name(c), "flag": geo.flag(c)} for c in sorted(ss.only)]
        return render(request, "security/countries.html", {
            **panel_ctx(pick), "ss": ss, "blocks": blocks, "data": data,
            "suggest": gb.suggestions(), "exceptions": gb.exceptions(_you(request)), "open_ports": gb.open_ports(),
            "only": only, "home_name": geo.name(gb.home_cc()) if gb.home_cc() else "",
            "stopped": {"in": sum(b.stopped_in for b in blocks), "out": sum(b.stopped_out for b in blocks),
                        "only": ss.stopped_only}})

    def post(self, request):
        from apps.analytics import geo
        from .services.response import note_admin_ip
        you = _you(request)
        note_admin_ip(you)                         # whatever happens next, the person changing it stays in
        a = request.POST.get("action")
        ss = GeoSettings.get()
        back = "/security/countries/"
        if a == "save":
            cc = gb.valid_cc(request.POST.get("cc"))
            if not cc:
                messages.error(request, "Pick a country first.")
                return redirect(back)
            knocks, going = request.POST.get("knocks") == "on", request.POST.get("going") == "on"
            if not (knocks or going):
                messages.error(request, f"{geo.name(cc)}: tick its knocks, customers going there, or both.")
                return redirect(f"{back}?cc={cc}")
            if cc == gb.home_cc() and request.POST.get("home_ok") != "on":
                messages.error(request, f"{geo.name(cc)} is the country this box is in: tick “I know” to block it.")
                return redirect(f"{back}?cc={cc}")
            when = request.POST.get("when")
            start, end = (request.POST.get("start", "")[:5], request.POST.get("end", "")[:5]) if when == "hours" else ("", "")
            days = sorted({int(d) for d in request.POST.getlist("days") if d.isdigit() and 0 <= int(d) <= 6}) \
                if when == "hours" else []
            if when == "hours" and not ((start and end) or (days and len(days) < 7)):
                messages.error(request, "Pick the hours (from and to) or the days it applies.")
                return redirect(f"{back}?cc={cc}")
            dur = request.POST.get("duration") or "forever"
            b = CountryBlock.objects.filter(cc=cc).first() or CountryBlock(cc=cc, by=request.user.get_username()[:80])
            b.knocks, b.going = knocks, going
            b.who = "hotspot" if request.POST.get("who") == "hotspot" else "all"
            b.mode = "watch" if request.POST.get("mode") == "watch" else "block"
            b.start, b.end, b.days = start, end, days
            if dur != "keep":
                b.until = timezone.now() + _SPAN[dur] if dur in _SPAN else None
            b.note = request.POST.get("note", "")[:200]
            b.save()
            audit(request, "geo-block", None, cc=cc, knocks=knocks, going=going, mode=b.mode, until=str(b.until or ""))
            self._apply(request, f"{geo.name(cc)}: " + ("watching — nothing is blocked; the counts show what would be"
                                                        if b.watch else f"{_says(b)} — stopped from now on") + ".")
            return redirect(f"{back}?cc={cc}")
        if a == "lift":
            cc = gb.valid_cc(request.POST.get("cc"))
            n = CountryBlock.objects.filter(cc=cc).delete()[0] if cc else 0
            if n:
                audit(request, "geo-lift", None, cc=cc)
                self._apply(request, f"{geo.name(cc)} is open again.")
            return redirect(back)
        if a in ("pause", "resume"):
            ss.paused = a == "pause"
            ss.save(update_fields=["paused", "updated"])
            audit(request, f"geo-{a}", None)
            self._apply(request, "Country blocking is paused: nothing is blocked." if ss.paused
                        else "Country blocking is on again.")
            return redirect(back)
        if a == "suggested":
            ccs = [c for c in (gb.valid_cc(x) for x in request.POST.getlist("cc")) if c and c != gb.home_cc()]
            for cc in ccs:
                CountryBlock.objects.update_or_create(cc=cc, defaults={"knocks": True, "mode": "block",
                                                                       "by": request.user.get_username()[:80],
                                                                       "note": "only knocked"})
            if ccs:
                audit(request, "geo-block", None, ccs=",".join(ccs))
                self._apply(request, f"Knocks stopped from {len(ccs)} countr{'y' if len(ccs) == 1 else 'ies'}: "
                            + ", ".join(geo.name(c) for c in ccs) + ".")
            return redirect(back)
        if a == "only":
            ccs = sorted({c for c in (gb.valid_cc(x) for x in request.POST.getlist("only")) if c})
            ss.only_on = request.POST.get("only_on") == "on" and bool(ccs)
            ss.only = ccs
            ss.only_mode = "block" if request.POST.get("only_mode") == "block" else "watch"
            ss.save(update_fields=["only_on", "only", "only_mode", "updated"])
            audit(request, "geo-only", None, on=ss.only_on, ccs=",".join(ccs), mode=ss.only_mode)
            if not ss.only_on:
                msg = "Every country may knock again (blocked countries aside)."
            elif ss.only_mode == "watch":
                msg = "Watching: the counts show the knocks from every other country, nothing is blocked."
            else:
                msg = "Only " + ", ".join(geo.name(c) for c in ccs) + " may knock now."
            self._apply(request, msg)
            return redirect(back + "#only")
        if a == "allow":
            ss.allow = request.POST.get("allow", "")[:4000]
            ss.save(update_fields=["allow", "updated"])
            audit(request, "geo-allow", None)
            self._apply(request, "Saved: those addresses are never blocked.")
            return redirect(back + "#allow")
        return redirect(back)

    def _apply(self, request, ok):
        res = gb.sync(you=_you(request))
        if res.get("error"):
            messages.error(request, f"Saved, but the firewall did not take it yet: {res['error']} — it tries again "
                                    "within a minute.")
        else:
            messages.success(request, ok)


def panel_ctx(cc):
    """What the side panel shows for one country: what blocking it would have done, and its block if it has one."""
    from apps.analytics import geo
    b = CountryBlock.objects.filter(cc=cc).first() if cc else None
    if b:
        b.says = _says(b)
        b.left = int((b.until - timezone.now()).total_seconds()) if b.until else None
        b.left_text = _left(b.left)
    return {"pick": cc, "impact": gb.impact(cc) if cc else None, "cb": b, "durations": DURATIONS,
            "days": list(enumerate(DAY_SHORT)), "countries": _countries(), "home": gb.home_cc(),
            "pick_name": geo.name(cc) if cc else "", "pick_flag": geo.flag(cc) if cc else ""}


def panel(request):
    return render(request, "security/_country_panel.html", panel_ctx(gb.valid_cc(request.GET.get("cc"))))


def impact_json(request):
    cc = gb.valid_cc(request.GET.get("cc"))
    if not cc:
        return JsonResponse({"error": "unknown country"}, status=400)
    out = gb.impact(cc)
    b = CountryBlock.objects.filter(cc=cc).first()
    if b:
        out["block"] = {"knocks": b.knocks, "going": b.going, "who": b.who, "mode": b.mode, "start": b.start,
                        "end": b.end, "days": b.days, "note": b.note, "says": _says(b),
                        "until": b.until.isoformat() if b.until else None, "stopped_in": b.stopped_in,
                        "stopped_out": b.stopped_out}
    return JsonResponse(out)
