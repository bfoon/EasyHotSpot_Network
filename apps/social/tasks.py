from celery import shared_task


@shared_task
def tick():
    """Make a block when there is work and it is this box's moment; tell the other boxes (directly and via TapTap)."""
    from . import ledger, p2p, relay
    b = ledger.produce()
    if b:
        p2p.broadcast_block(b)
        relay.exchange()
    return b["height"] if b else None


@shared_task
def sync():
    """Catch up with the other boxes: the ones with an address, and the ones reached through TapTap."""
    from . import p2p, relay
    from .models import Network
    if Network.get().joined:
        r = relay.exchange() or {}
        return p2p.sync_all() + r.get("added", 0)


@shared_task
def spread_tx(tx):
    from . import p2p, relay
    p2p.broadcast_tx(tx)
    relay.push_tx(tx)


@shared_task
def spread_block(b):
    from . import p2p, relay
    p2p.broadcast_block(b)
    relay.exchange()


@shared_task
def heartbeat():
    """Every few seconds: catch up with the other boxes, then make a block if one is due."""
    from .models import Network
    if not Network.get().joined:
        return None
    sync()
    return tick()


@shared_task
def check():
    """Hourly: is this box's copy of the ledger still exactly the chain? If not, repair and fetch again."""
    from . import ledger
    from .models import Network
    if not Network.get().joined:
        return None
    r = ledger.check()
    if r["repaired"]:
        sync()
    return r
