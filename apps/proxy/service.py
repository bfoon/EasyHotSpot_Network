"""The proxy service (systemd ehs-proxy, `manage.py ehs_proxy`): the engine plus its link to the database.

Every few seconds it learns who is logged in (so traffic is shown per voucher / member and rules can follow plans),
picks up changed settings and rules, and writes down what it counted.  The engine never waits for the database:
all of that runs in a thread beside it."""
import asyncio
import datetime
import logging
import os

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, transaction
from django.db.models import F
from django.utils import timezone

from .engine.cache import Store
from .engine.server import Engine
from .engine.state import Counts, Who

log = logging.getLogger("ehs.proxy")
HEALTH_KEY = "ehs:proxy:health"
CLEAR_KEY = "ehs:proxy:clear"


def cache_dir():
    return os.environ.get("EHS_PROXY_CACHE") or str(settings.DATA_DIR / "proxy-cache")


def engine_conf(st):
    from apps.network.models import NetworkSettings
    return {"local_domain": NetworkSettings.get().local_domain or "lan", "port_explicit": st.PORT_EXPLICIT,
            "cache_on": st.cache_on, "downloads_on": st.downloads_on, "groups": st.groups(),
            "max_object": int(st.max_object_mb) << 20, "download_days": int(st.download_days),
            "block_message": st.block_message, "login": st.login}


def load_rules():
    from .models import Rule
    return [r.as_engine() for r in Rule.objects.filter(enabled=True).order_by("order", "name")]


def who_now():
    """Logged-in hotspot devices by address, and the networks (for "devices on these networks" rules)."""
    from apps.hotspot.models import Session
    from apps.network.models import Network
    sessions = {}
    for s in Session.objects.filter(status="active", nas__isnull=True).values(
            "ip", "trial", "network_id", "voucher__code", "voucher__plan_id", "member__username", "member__plan_id"):
        if s["member__username"]:
            kind, person, plan = "member", f"Member {s['member__username']}", s["member__plan_id"]
        elif s["voucher__code"]:
            kind, person, plan = "voucher", f"Voucher {s['voucher__code']}", s["voucher__plan_id"]
        elif s["trial"]:
            kind, person, plan = "trial", f"Free trial {s['ip']}", None
        else:
            continue
        sessions[s["ip"]] = {"kind": kind, "person": person, "plan": str(plan) if plan else None,
                             "network": str(s["network_id"]) if s["network_id"] else None}
    nets = [(n["cidr"], n["id"], n["zone"]) for n in Network.objects.values("cidr", "id", "zone") if n["cidr"]]
    return sessions, nets


def check_login(user, password, mode):
    """The office proxy's sign-in: a box account (staff), or — when allowed — a hotspot member."""
    from django.contrib.auth import authenticate
    u = authenticate(username=user, password=password)
    if u is not None and u.is_active:
        return {"person": f"Staff {u.get_username()}", "staff": True, "user": u.get_username(), "kind": "staff"}
    if mode == "people":
        from apps.hotspot.models import Member
        m = Member.objects.filter(username=user).first()
        if m and m.check_password(password):
            return {"person": f"Member {m.username}", "staff": False, "user": m.username, "kind": "member",
                    "plan": str(m.plan_id)}
    return None


def flush(data, now=None):
    """Write what the engine counted since the last round."""
    from .models import Credit, PersonSiteDay, Recent, Rule, SiteDay
    now = now or timezone.now()
    day = timezone.localdate(now)
    with transaction.atomic():
        for site, (req, b, cached, blocked, limited, cat) in data["sites"].items():
            site = site[:120]
            n = SiteDay.objects.filter(day=day, site=site).update(
                requests=F("requests") + req, bytes=F("bytes") + b, cached=F("cached") + cached,
                blocked=F("blocked") + blocked, limited=F("limited") + limited)
            if not n:
                SiteDay.objects.create(day=day, site=site, category=cat, requests=req, bytes=b, cached=cached,
                                       blocked=blocked, limited=limited)
        for (person, site), (b, req) in data["people"].items():
            person, site = person[:80], site[:120]
            n = PersonSiteDay.objects.filter(day=day, person=person, site=site).update(
                bytes=F("bytes") + b, requests=F("requests") + req)
            if not n:
                PersonSiteDay.objects.create(day=day, person=person, site=site, bytes=b, requests=req)
        for rid, hits in data["rules"].items():
            Rule.objects.filter(pk=rid).update(hits=F("hits") + hits, last_hit=now)
        for ip, b in data["credits"].items():
            if not Credit.objects.filter(ip=ip).update(bytes=F("bytes") + b):
                Credit.objects.create(ip=ip, bytes=b)
    if data["recent"]:
        tz = datetime.timezone.utc
        Recent.objects.bulk_create([Recent(at=datetime.datetime.fromtimestamp(r.pop("at"), tz), **r)
                                    for r in data["recent"]])
        keep = Recent.objects.order_by("-at").values_list("at", flat=True)[3000:3001]
        if keep:
            Recent.objects.filter(at__lte=keep[0]).delete()


def take_credits(ips):
    """For the accounting tick: bytes each address got from the cache since last time (and forget them)."""
    from .models import Credit
    out = {}
    with transaction.atomic():
        for c in Credit.objects.select_for_update().filter(ip__in=list(ips), bytes__gt=0):
            out[c.ip] = c.bytes
            c.bytes = 0
            c.save(update_fields=["bytes"])
    return out


class Service:
    def __init__(self, host="0.0.0.0", ports=None, allow_private=False):
        from .models import ProxySettings
        st = ProxySettings.get()
        self.host = host
        self.ports = ports or (st.PORT_EXPLICIT, st.PORT_WEB, st.PORT_TLS)
        self.stamp = None
        self.store = Store(cache_dir(), int(st.cache_gb) << 30) if st.cache_on or st.downloads_on else None
        self.engine = Engine(store=self.store, who=Who(), counts=Counts(st.log_sites, st.log_people),
                             allow_private=allow_private, auth=self.auth)
        self.reload(st)

    def reload(self, st=None):
        from .models import ProxySettings, Rule
        st = st or ProxySettings.get()
        stamp = (st.updated_at, Rule.objects.count(),
                 max((r for r in Rule.objects.values_list("updated", flat=True)), default=None))
        if stamp == self.stamp:
            return False
        self.stamp = stamp
        self.engine.configure(engine_conf(st), load_rules())
        self.engine.counts.log_sites, self.engine.counts.log_people = st.log_sites, st.log_people
        if self.store:
            self.store.max_bytes = int(st.cache_gb) << 30
        elif st.cache_on or st.downloads_on:
            self.store = self.engine.store = Store(cache_dir(), int(st.cache_gb) << 30)
        return True

    async def auth(self, user, password, mode):
        return await asyncio.to_thread(_db, check_login, user, password, mode)

    async def run(self, once=False):
        await self.engine.start(self.host, *self.ports)
        log.info("proxy listening on %s ports %s", self.host, self.ports)
        tick = 0
        try:
            while True:
                await self.round(tick)
                if once:
                    return
                tick += 1
                await asyncio.sleep(5)
        finally:
            await self.engine.close()

    async def round(self, tick):
        try:
            sessions, nets = await asyncio.to_thread(_db, who_now)
            self.engine.who.update(sessions, nets)
            if tick % 3 == 0:
                await asyncio.to_thread(_db, self.reload)
                self.engine.geo, self.engine.geo_hs = await asyncio.to_thread(_db, geo_now)
                data = self.engine.counts.drain()
                if any(data.values()):
                    await asyncio.to_thread(_db, flush, data)
            if tick % 12 == 0:
                self.engine.limiter.tidy()
                self.engine.local = __import__("apps.proxy.engine.server", fromlist=["x"]).local_addresses()
                if self.store:
                    await asyncio.to_thread(self.store.trim)
            what = cache.get(CLEAR_KEY)
            if what and self.store:
                cache.delete(CLEAR_KEY)
                await asyncio.to_thread(self.store.clear, None if what == "all" else what)
            cache.set(HEALTH_KEY, {**self.engine.health(), "at": timezone.now().timestamp(),
                                   "cache": self.store.summary() if self.store else None}, 60)
        except Exception:                                 # noqa: BLE001 — the proxy keeps serving whatever happens
            log.exception("proxy: database round failed")


def geo_now():
    """Shield › Country blocking for the cache: where customers may not go now, and the hotspot networks."""
    import ipaddress
    try:
        from apps.security.services.geoblock import proxy_rules
        rules = proxy_rules()
    except Exception:                                 # noqa: BLE001 — no Shield: nothing blocked
        return {}, []
    from apps.network.models import Network
    nets = []
    for cidr in Network.objects.filter(zone="hotspot").values_list("cidr", flat=True):
        try:
            nets.append(ipaddress.ip_interface(cidr).network)
        except ValueError:
            pass
    return rules, nets


def _db(fn, *a):
    close_old_connections()
    try:
        return fn(*a)
    finally:
        close_old_connections()


def health():
    """What the running service last said about itself (None when it is not running)."""
    h = cache.get(HEALTH_KEY)
    if h and timezone.now().timestamp() - h.get("at", 0) < 45:
        return h
    return None
