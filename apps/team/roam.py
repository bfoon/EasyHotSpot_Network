"""A code this box doesn't know: maybe a partner sold it a minute ago. Ask the partners that share their vouchers
(all at once, 2 seconds at most) and take the one that knows it — the login then goes on as usual.

Wrong codes are remembered for a minute, so guessing codes never turns into a storm of questions to partners."""
import logging
from concurrent.futures import ThreadPoolExecutor, wait

from django.core.cache import cache
from django.db import close_old_connections

log = logging.getLogger("ehs.team")
WAIT = 2.0


def _partners():
    from .models import Peer
    return [p for p in Peer.objects.filter(kind="partner", enabled=True, keep_theirs=True) if p.url and p.status != "offline"]


def ask(*codes):
    """True when a partner knew one of these codes (it is now here)."""
    codes = [c for c in dict.fromkeys(c for c in codes if c and len(c) <= 32)]
    if not codes:
        return False
    key = "team:roam:no:" + "|".join(codes)
    if cache.get(key):
        return False
    try:
        partners = _partners()
    except Exception:
        return False
    if not partners:
        return False

    def one(p):
        from . import wire
        try:
            return p, wire.call(p, "code", {"codes": codes}, timeout=(1.5, WAIT))
        except Exception as e:
            log.info("team: asking %s about a code: %s", p.name, e)
            return p, None
        finally:
            close_old_connections()

    pool = ThreadPoolExecutor(max_workers=min(4, len(partners)))
    futs = [pool.submit(one, p) for p in partners]
    done, _ = wait(futs, timeout=WAIT + 0.5)
    pool.shutdown(wait=False)
    for f in done:
        p, ans = f.result()
        if ans and ans.get("voucher"):
            from . import sync
            from .engine import event
            sync.take("plans", [ans["plan"]], p)
            r = sync.take("vouchers", [ans["voucher"]], p)
            if r.get("new") or r.get("changed") or r.get("same"):
                event("roam", f"Code {ans['voucher']['code']} is {p.name}'s: taken from it just now for a login here.", p)
                return True
    cache.set(key, 1, 60)
    return False


def answer(peer, codes):
    """What a partner asks: one of *our* codes (only when it keeps our vouchers)."""
    from apps.hotspot.models import Voucher

    from . import sync
    if peer.kind != "partner" or not peer.share_mine:
        return {}
    ts = sync.settings()
    for c in codes or []:
        v = Voucher.objects.select_related("plan").filter(code=c).first()
        if v and not sync.home_of(v):
            return {"plan": sync._export_one("plans", v.plan, ts), "voucher": sync._export_one("vouchers", v, ts)}
    return {}
