"""Proxy & cache pages: Overview, Rules, Sites, Cache, Live log, Settings."""
import datetime

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.db.models import Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone

from apps.core.models import ApplianceSettings, audit, role_of

from . import service
from .catalog import CATEGORIES, DOWNLOADS, WHO
from .models import PersonSiteDay, ProxySettings, Recent, Rule, SiteDay

PAGES = {"overview": "proxy/index.html", "rules": "proxy/rules.html", "sites": "proxy/sites.html",
         "cache": "proxy/cache.html", "log": "proxy/log.html", "settings": "proxy/settings.html"}
DAYS = (("1", "Today"), ("7", "7 days"), ("30", "30 days"))
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# ready-made rules: (name, action, categories, sites, who, days, start, end, kbps, order, why)
STARTERS = [
    ("WhatsApp & calls always at full speed", "allow", ["messaging"], "", "everyone", [], None, None, 0, 10,
     "Messages and calls never wait behind a video"),
    ("No ads & trackers", "block", ["ads"], "", "everyone", [], None, None, 0, 20,
     "Data your customers pay for and never asked for"),
    ("Free trial: video at 256 kbit/s", "limit", ["video"], "", "trial", [], None, None, 256, 30,
     "A taste of the internet, not a free movie night"),
    ("Evening peak: video at 1 Mbit/s", "limit", ["video"], "", "customers", [], "18:00", "23:00", 1024, 40,
     "Everybody gets a fair share when the line is busiest"),
    ("No phone backups on the hotspot", "block", ["storage"], "", "customers", [], None, None, 0, 50,
     "iCloud and Google Photos uploads can empty a plan in minutes"),
    ("Office hours: no social media", "block", ["social", "video"], "", "office", [0, 1, 2, 3, 4], "08:00", "17:00",
     0, 60, "For the office network, Monday to Friday"),
    ("Automatic updates slow by day", "limit", ["updates", "appstores"], "", "customers", [], "07:00", "23:00", 512, 45,
     "App and system downloads wait for the night; what the update cache already has still comes at full speed"),
]


def _admin(request):
    u = request.user
    return u.is_authenticated and role_of(u) in ("admin", "superadmin")


def _days(request):
    d = request.GET.get("days", "1")
    return d if d in dict(DAYS) else "1"


def _since(days):
    return timezone.localdate() - datetime.timedelta(days=int(days) - 1)


def _gb(b):
    return b / (1 << 30)


def summary(days="1"):
    st = ProxySettings.get()
    qs = SiteDay.objects.filter(day__gte=_since(days))
    t = qs.aggregate(b=Sum("bytes"), c=Sum("cached"), r=Sum("requests"), x=Sum("blocked"), l=Sum("limited"))
    total, cached = t["b"] or 0, t["c"] or 0
    cats = []
    for row in qs.values("category").annotate(b=Sum("bytes")).order_by("-b"):
        if not row["b"]:
            continue
        k = row["category"] or ""
        label, icon = (CATEGORIES[k][0], CATEGORIES[k][1]) if k in CATEGORIES else ("Everything else", "bi-globe2")
        cats.append({"key": k, "label": label, "icon": icon, "bytes": row["b"],
                     "pct": round(100 * row["b"] / total, 1) if total else 0})
    saved = _gb(cached) * float(st.cost_per_gb or 0)
    return {"total": total, "cached": cached, "requests": t["r"] or 0, "blocked": t["x"] or 0,
            "limited": t["l"] or 0, "hit_pct": round(100 * cached / total, 1) if total else 0,
            "saved": round(saved, 2), "currency": st.currency, "cats": cats}


def top_sites(days="1", category=None, limit=25, q=""):
    qs = SiteDay.objects.filter(day__gte=_since(days))
    if category is not None:
        qs = qs.filter(category=category)
    if q:
        qs = qs.filter(site__icontains=q)
    rows = list(qs.values("site", "category").annotate(b=Sum("bytes"), c=Sum("cached"), r=Sum("requests"),
                                                      x=Sum("blocked"), l=Sum("limited")).order_by("-b", "-r")[:limit])
    top = max([r["b"] or 0 for r in rows] or [1]) or 1
    for r in rows:
        r["pct"] = round(100 * (r["b"] or 0) / top)
        r["cpct"] = round(100 * (r["c"] or 0) / (r["b"] or 1)) if r["b"] else 0
        r["cat"] = CATEGORIES.get(r["category"], ("", "bi-globe2"))
    return rows


def top_people(days="1", limit=15):
    rows = list(PersonSiteDay.objects.filter(day__gte=_since(days)).values("person")
                .annotate(b=Sum("bytes"), r=Sum("requests")).order_by("-b")[:limit])
    top = max([r["b"] or 0 for r in rows] or [1]) or 1
    for r in rows:
        r["pct"] = round(100 * (r["b"] or 0) / top)
    return rows


def daily(n=14):
    start = timezone.localdate() - datetime.timedelta(days=n - 1)
    by = {r["day"]: r for r in SiteDay.objects.filter(day__gte=start).values("day")
          .annotate(b=Sum("bytes"), c=Sum("cached"))}
    rows = []
    for i in range(n):
        d = start + datetime.timedelta(days=i)
        r = by.get(d, {})
        rows.append({"day": d, "b": r.get("b") or 0, "c": r.get("c") or 0})
    top = max([r["b"] for r in rows] or [1]) or 1
    for r in rows:
        r["h"] = round(100 * r["b"] / top)
        r["hc"] = round(100 * r["c"] / top)
    return rows


def checklist(st):
    """What is still missing before the proxy does anything."""
    from apps.core.modules import is_enabled
    out = []
    if not (st.web_networks or st.tls_networks or st.office_networks):
        out.append(("Choose the networks the proxy works on", "/proxy/settings/"))
    if ApplianceSettings.get().config_dirty:
        out.append(("Apply the changes (the firewall sends traffic to the proxy only after Apply)", "/system/apply/"))
    if not is_enabled("proxy"):
        out.append(("Turn the module on in System › Modules", "/system/modules/"))
    return out


def _networks():
    from apps.network.models import Network
    return list(Network.objects.order_by("zone", "name"))


def _ctx(request, tab):
    st = ProxySettings.get()
    h = service.health()
    days = _days(request)
    return {"tab": tab, "st": st, "h": h, "days": days, "DAYS": DAYS, "title": "Proxy & cache",
            "n_rules": Rule.objects.filter(enabled=True).count(), "todo": checklist(st), "s": summary(days),
            "money": float(st.cost_per_gb or 0) > 0}


def page(request, tab="overview"):
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    if request.method == "POST":
        return _action(request, tab)
    ctx = _ctx(request, tab)
    days = ctx["days"]
    if tab == "overview":
        ctx.update(sites=top_sites(days, limit=12), people=top_people(days, 8), chart=daily(14))
    elif tab == "rules":
        edit = request.GET.get("edit")
        ctx.update(rules=list(Rule.objects.all()), starters=_starters(), CATEGORIES=CATEGORIES, WHO=WHO,
                   DAY_NAMES=list(enumerate(DAY_NAMES)), networks=_networks(), plans=_plans(),
                   edit=get_object_or_404(Rule, pk=edit) if edit and edit != "new" else None,
                   new=edit == "new", trial=_try(request), TRY_AS=TRY_AS)
    elif tab == "sites":
        cat = request.GET.get("cat")
        person = request.GET.get("person", "")
        q = request.GET.get("q", "").strip()
        ctx.update(cat=cat, q=q, person=person, CATEGORIES=CATEGORIES,
                   sites=top_sites(days, cat if cat is not None and cat != "all" else None, 100, q)
                   if not person else _person_sites(days, person),
                   people=top_people(days, 30))
    elif tab == "cache":
        ctx.update(groups=[(k, v[0], v[1], k in ctx["st"].groups()) for k, v in DOWNLOADS.items()], chart=daily(30),
                   store=(ctx["h"] or {}).get("cache"), routers=_routers(), updates=update_figures(30),
                   hotspots=_hotspot_networks())
    elif tab == "log":
        act = request.GET.get("action", "")
        qs = Recent.objects.all()
        if act:
            qs = qs.filter(action=act)
        ctx.update(recent=list(qs[:200]), act=act)
    elif tab == "settings":
        ctx.update(networks=_networks(),
                   groups=[(k, v[0], v[1], k in ctx["st"].groups()) for k, v in DOWNLOADS.items()])
    return render(request, PAGES[tab], ctx)


TRY_AS = [("voucher", "A voucher customer"), ("trial", "A free-trial user"), ("member", "A member"),
          ("office", "A device on the office network"), ("staff", "Staff signed in to the office proxy")]


def _try(request):
    """The rule tester: which rule decides for this person, this site, at this time?"""
    site = (request.GET.get("try") or "").strip().lower().removeprefix("https://").removeprefix("http://")
    site = site.split("/")[0]
    if not site:
        return None
    from .engine.policy import Policy
    from .service import load_rules
    as_ = request.GET.get("as", "voucher")
    who = {"kind": as_ if as_ in ("voucher", "trial", "member") else "", "plan": request.GET.get("plan") or None,
           "network": request.GET.get("network") or None, "zone": "lan" if as_ in ("office", "staff") else "hotspot",
           "staff": as_ == "staff", "user": "staff" if as_ == "staff" else None}
    when = request.GET.get("when") or timezone.localtime().strftime("%H:%M")
    day = request.GET.get("day")
    now = timezone.localtime()
    try:
        h, m = (int(x) for x in when.split(":"))
        now = now.replace(hour=h, minute=m)
    except ValueError:
        pass
    if day and day.isdigit() and int(day) < 7:
        now = now + datetime.timedelta(days=int(day) - now.weekday())
    d = Policy(load_rules()).decide(who, site, now.replace(tzinfo=None))
    from .catalog import category_of
    cat = category_of(site)
    return {"site": site, "as": as_, "when": when, "day": str(now.weekday()), "action": d["action"],
            "rule": d["rule"], "kbps": d["kbps"], "cache": d["cache"],
            "cat": CATEGORIES[cat][0] if cat else "", "plan": who["plan"] or "", "network": who["network"] or ""}


def _person_sites(days, person):
    rows = list(PersonSiteDay.objects.filter(day__gte=_since(days), person=person).values("site")
                .annotate(b=Sum("bytes"), r=Sum("requests")).order_by("-b")[:100])
    top = max([r["b"] or 0 for r in rows] or [1]) or 1
    from .catalog import category_of
    for r in rows:
        r["pct"] = round(100 * (r["b"] or 0) / top)
        r["c"], r["cpct"], r["x"], r["l"] = 0, 0, 0, 0
        r["category"] = category_of(r["site"])
        r["cat"] = CATEGORIES.get(r["category"], ("", "bi-globe2"))
    return rows


def _plans():
    from apps.hotspot.models import Plan
    return list(Plan.objects.order_by("name"))


def _starters():
    have = set(Rule.objects.values_list("name", flat=True))
    return [{"i": i, "name": s[0], "action": s[1], "why": s[10], "have": s[0] in have} for i, s in enumerate(STARTERS)]


def _dirty():
    ApplianceSettings.objects.update(config_dirty=True)


def _ids(request, name):
    return [v for v in request.POST.getlist(name) if v]


def _time(v):
    try:
        return datetime.datetime.strptime(v, "%H:%M").time() if v else None
    except ValueError:
        return None


def _routers():
    """MikroTiks whose customers can get their updates from the box's cache (mikrotik/services/router_cache.py)."""
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return []
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import router_cache, router_metered
    return [{"mt": mt, "why": router_cache.can(mt), "st": router_cache.status(mt),
             "mwhy": router_metered.can(mt), "mst": router_metered.status(mt)}
            for mt in MikroTik.objects.filter(enabled=True).order_by("name")]


def _hotspot_networks():
    """The box's own hotspot networks (the metered hint goes into their DHCP answers)."""
    from apps.network.models import Network
    return list(Network.objects.filter(zone="hotspot").order_by("name"))


def update_figures(days=30):
    """Per update network: what the box gave from its own disk, and what passed it, in the last days.
    Counted by site (catalog.site_of), so "apple.com" also holds the little plain web of apple.com that isn't updates."""
    from .catalog import site_of
    since = timezone.localdate() - datetime.timedelta(days=days - 1)
    by = {r["site"]: r for r in SiteDay.objects.filter(day__gte=since).values("site")
          .annotate(b=Sum("bytes"), c=Sum("cached"))}
    st = ProxySettings.get()
    out = []
    for k, (label, icon, hosts, _q) in DOWNLOADS.items():
        sites = sorted({site_of(h) for h in hosts})
        b = sum(by.get(x, {}).get("b") or 0 for x in sites)
        c = sum(by.get(x, {}).get("c") or 0 for x in sites)
        out.append({"key": k, "label": label, "icon": icon, "on": st.downloads_on and k in st.groups(),
                    "b": b, "c": c, "pct": round(100 * c / b) if b else 0})
    return out


def _action(request, tab):
    a = request.POST.get("action", "")
    back = f"/proxy/{tab + '/' if tab != 'overview' else ''}"
    st = ProxySettings.get()
    if a in ("router_cache_on", "router_cache_off"):
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import router_cache, routeros
        mt = get_object_or_404(MikroTik, pk=request.POST.get("router"))
        try:
            done = router_cache.enable(mt) if a == "router_cache_on" else router_cache.disable(mt)
            audit(request, "proxy.router-cache", mt, on=a == "router_cache_on")
            messages.success(request, f"{mt.name}: " + ("; ".join(done) if a == "router_cache_on" else
                                                         "its customers' web goes straight out again") + ".")
        except Exception as e:                           # noqa: BLE001
            messages.error(request, f"{mt.name}: {routeros.router_message(e) if not isinstance(e, routeros.RouterError) else e}")
        return redirect(back + "#routers")
    if a in ("router_metered_on", "router_metered_off"):
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import router_metered, routeros
        mt = get_object_or_404(MikroTik, pk=request.POST.get("router"))
        try:
            if a == "router_metered_on":
                done = router_metered.enable(mt)
                messages.success(request, f"{mt.name}: " + "; ".join(done) + ".")
            else:
                router_metered.disable(mt)
                messages.success(request, f"{mt.name}: phones are no longer told its Wi-Fi is metered "
                                          "(they notice when they renew their address).")
            audit(request, "proxy.router-metered", mt, on=a == "router_metered_on")
        except Exception as e:                           # noqa: BLE001
            messages.error(request, f"{mt.name}: {routeros.router_message(e) if not isinstance(e, routeros.RouterError) else e}")
        return redirect(back + "#metered")
    if a in ("metered_on", "metered_off"):
        st.metered = a == "metered_on"
        st.updated_at = timezone.now()
        st.save(update_fields=["metered", "updated_at"])
        audit(request, "proxy.metered", None, on=st.metered)
        _dirty()
        messages.success(request, ("Phones on the box's hotspot will be told its Wi-Fi is metered" if st.metered else
                                   "Phones on the box's hotspot will no longer be told its Wi-Fi is metered")
                         + " — press Apply; each phone notices when it renews its address.")
        return redirect(back + "#metered")
    if a == "settings":
        before = (st.web_networks, st.tls_networks, st.office_networks, st.steer_quic, st.wpad)
        st.web_networks, st.tls_networks = _ids(request, "web"), _ids(request, "tls")
        st.office_networks = _ids(request, "office")
        for f in ("steer_quic", "wpad", "cache_on", "downloads_on", "free_cache", "log_sites", "log_people"):
            setattr(st, f, request.POST.get(f) == "on")
        st.login = request.POST.get("login") if request.POST.get("login") in dict(st.LOGIN) else "none"
        for f, lo, hi in (("cache_gb", 1, 4000), ("max_object_mb", 1, 4096), ("download_days", 1, 3650),
                          ("keep_days", 1, 400)):
            try:
                setattr(st, f, max(lo, min(hi, int(request.POST.get(f, getattr(st, f))))))
            except ValueError:
                pass
        try:
            st.cost_per_gb = max(0, round(float(request.POST.get("cost_per_gb") or 0), 2))
        except ValueError:
            pass
        st.currency = (request.POST.get("currency") or st.currency)[:8]
        st.block_message = (request.POST.get("block_message") or "")[:200]
        st.download_groups = [g for g in request.POST.getlist("groups") if g in DOWNLOADS]
        if len(st.download_groups) == len(DOWNLOADS):
            st.download_groups = []
        st.updated_at = timezone.now()
        st.save()
        if before != (st.web_networks, st.tls_networks, st.office_networks, st.steer_quic, st.wpad):
            _dirty()
            messages.success(request, "Saved. Press Apply to send the chosen networks through the proxy.")
        else:
            messages.success(request, "Saved — the proxy uses it within a few seconds.")
    elif a == "starter":
        try:
            s = STARTERS[int(request.POST.get("i", -1))]
        except (ValueError, IndexError):
            raise Http404 from None
        if not Rule.objects.filter(name=s[0]).exists():
            Rule.objects.create(name=s[0], action=s[1], categories=s[2], sites=s[3], who=s[4], days=s[5],
                                start=_time(s[6]), end=_time(s[7]), limit_kbps=s[8], order=s[9], note=s[10])
            messages.success(request, f"Rule added: {s[0]}")
        return redirect("/proxy/rules/")
    elif a == "rule":
        r = get_object_or_404(Rule, pk=request.POST["id"]) if request.POST.get("id") else Rule()
        r.name = (request.POST.get("name") or "").strip()[:80] or "New rule"
        r.action = request.POST.get("rule_action") if request.POST.get("rule_action") in dict(Rule.ACTIONS) else "block"
        r.categories = [c for c in request.POST.getlist("categories") if c in CATEGORIES]
        r.sites = request.POST.get("sites", "")[:5000]
        r.who = request.POST.get("who") if request.POST.get("who") in dict(WHO) else "everyone"
        r.plans, r.networks = _ids(request, "plans"), _ids(request, "networks")
        r.days = sorted({int(d) for d in request.POST.getlist("days") if d.isdigit() and int(d) < 7})
        r.start, r.end = _time(request.POST.get("start")), _time(request.POST.get("end"))
        if not (r.start and r.end):
            r.start = r.end = None
        try:
            r.limit_kbps = max(0, min(10_000_000, int(request.POST.get("limit_kbps") or 0)))
            r.order = max(0, min(9999, int(request.POST.get("order") or 100)))
        except ValueError:
            pass
        if r.action == "limit" and not r.limit_kbps:
            r.limit_kbps = 512
        r.note = (request.POST.get("note") or "")[:200]
        r.enabled = request.POST.get("enabled", "on") == "on"
        if not r.categories and not r.site_list() and r.action == "block" and r.who == "everyone":
            messages.error(request, "That would block every site for everyone — pick categories, sites or people.")
            return redirect(f"/proxy/rules/?edit={'new' if r._state.adding else r.pk}")
        r.save()
        messages.success(request, f"Rule saved: {r.name}")
        return redirect("/proxy/rules/")
    elif a in ("rule_toggle", "rule_delete", "rule_up", "rule_down"):
        r = get_object_or_404(Rule, pk=request.POST.get("id"))
        if a == "rule_toggle":
            r.enabled = not r.enabled
            r.save(update_fields=["enabled", "updated"])
        elif a == "rule_delete":
            r.delete()
            messages.success(request, f"Rule removed: {r.name}")
        else:
            rules = list(Rule.objects.order_by("order", "name"))
            i = next(n for n, x in enumerate(rules) if x.pk == r.pk)
            j = i - 1 if a == "rule_up" else i + 1
            if 0 <= j < len(rules):
                rules[i], rules[j] = rules[j], rules[i]
            for n, x in enumerate(rules):
                if x.order != (n + 1) * 10:
                    Rule.objects.filter(pk=x.pk).update(order=(n + 1) * 10, updated=timezone.now())
        return redirect("/proxy/rules/")
    elif a == "clear":
        what = request.POST.get("what")
        if what in ("all", "web", "dl"):
            cache.set(service.CLEAR_KEY, what, 3600)
            messages.success(request, "The cache is being emptied (the service does it within a few seconds).")
    elif a == "forget":
        SiteDay.objects.all().delete()
        PersonSiteDay.objects.all().delete()
        Recent.objects.all().delete()
        messages.success(request, "All figures and the live log were forgotten.")
    return redirect(request.POST.get("next") or back)


def pac(request):
    """/wpad.dat and /proxy.pac on the box's web address (DNS-based WPAD looks here)."""
    from apps.core.modules import is_enabled
    if not is_enabled("proxy"):
        raise Http404
    from apps.network.models import NetworkSettings

    from .pac import pac as make
    host = request.get_host().rsplit(":", 1)[0].strip("[]")
    body = make(host, ProxySettings.PORT_EXPLICIT, NetworkSettings.get().local_domain or "lan")
    return HttpResponse(body, content_type="application/x-ns-proxy-autoconfig")


urlpatterns = [path("", page, {"tab": "overview"})] + [
    path(f"{t}/", page, {"tab": t}) for t in ("rules", "sites", "cache", "log", "settings")]
