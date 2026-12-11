"""Boxes talking to boxes. Everything exchanged is signed (blocks by validators, transactions by wallets), so a
box trusts the signatures, not the connection: a peer that lies is simply ignored. Boxes behind NAT still take
part: they pull blocks from the boxes they can reach and push their own blocks and transactions out."""
import logging

import requests
import urllib3
from django.utils import timezone

from . import ledger
from .models import Block, Network, NodeKey, Peer, Validator

log = logging.getLogger(__name__)
TIMEOUT = (4, 15)
PAGE = 100
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)   # boxes use self-made certificates


def _url(base, path):
    base = base.rstrip("/")
    if "://" not in base:
        base = "http://" + base
    return f"{base}/api/v1/social/p2p/{path}"


def _get(base, path, **params):
    r = requests.get(_url(base, path), params=params, timeout=TIMEOUT, verify=False)
    r.raise_for_status()
    return r.json()


def _post(base, path, body):
    r = requests.post(_url(base, path), json=body, timeout=TIMEOUT, verify=False)
    return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})


def info():
    n, h, k = Network.get(), ledger.head(), NodeKey.get()
    return {"network": n.name, "chain_id": n.chain_id, "genesis": n.genesis, "height": h.height if h else -1,
            "head": h.hash if h else "", "td": h.td if h else 0, "node": {"pub": k.pub, "name": k.name, "url": k.url},
            "peers": list(Peer.objects.filter(ok=True).values_list("url", flat=True)[:50]), "params": n.params}


def blocks_from(start, limit=PAGE):
    qs = Block.objects.filter(main=True, height__gte=max(0, int(start))).order_by("height")[:min(int(limit), PAGE)]
    return [b.as_dict() for b in qs]


def peers():
    urls = set(Peer.objects.values_list("url", flat=True))
    me = NodeKey.get().url
    for v in Validator.objects.exclude(url=""):
        if v.url != me and v.url not in urls:
            Peer.objects.get_or_create(url=v.url, defaults={"node": v.pub, "name": v.name})
    return list(Peer.objects.all())


def sync_from(peer):
    """Take whatever the peer has that is heavier than ours. Returns how many blocks were added."""
    try:
        i = _get(peer.url, "info")
    except Exception as e:
        peer.ok, peer.note = False, str(e)[:200]
        peer.save(update_fields=["ok", "note", "updated"])
        return 0
    n = Network.get()
    if i.get("genesis") != n.genesis:
        peer.ok, peer.note = False, "a different network"
        peer.save(update_fields=["ok", "note", "updated"])
        return 0
    peer.ok, peer.node, peer.name, peer.height, peer.last_seen, peer.note = \
        True, i["node"]["pub"], i["node"].get("name", "")[:80], i["height"], timezone.now(), ""
    peer.save()
    for u in i.get("peers", [])[:20]:                     # learn about more boxes
        if u and u != NodeKey.get().url:
            Peer.objects.get_or_create(url=u[:200])
    h = ledger.head()
    if i["td"] <= (h.td if h else 0):
        return 0
    added, err = pull(lambda start: _get(peer.url, "blocks", **{"from": start}), i["height"])
    if err:
        peer.note = err[:200]
        peer.save(update_fields=["note", "updated"])
    return added


def pull(fetch, their_height):
    """Take a heavier chain from another box (directly or through TapTap). `fetch(start)` returns the blocks from
    `start` on, oldest first. Returns (blocks added, error or "")."""
    h = ledger.head()
    added, start, back = 0, h.height + 1, 0
    while start <= their_height:
        page = fetch(start)
        if not page:
            break
        for b in page:
            try:
                r = ledger.receive(b)
                added += r in ("added", "reorg", "side")
            except ledger.BlockError as e:
                if str(e) == "unknown parent" and back < 20:    # we are on another branch: step back to the fork
                    back += 1
                    start = max(1, b["height"] - 50 * back)
                    break
                return added, f"refused block {b['height']}: {e}"
        else:
            start = page[-1]["height"] + 1
    return added, ""


def sync_all():
    total = 0
    for p in peers():
        total += sync_from(p)
    return total


def _push(path, body):
    """Tell every known box (a box that answers is marked reachable)."""
    for p in peers():
        try:
            code, _ = _post(p.url, path, body)
            if code < 500 and not p.ok:
                Peer.objects.filter(pk=p.pk).update(ok=True, last_seen=timezone.now(), note="")
        except Exception as e:
            Peer.objects.filter(pk=p.pk).update(ok=False, note=str(e)[:200])


def broadcast_block(b):
    _push("block", b)


def broadcast_tx(tx):
    _push("tx", tx)


def join(url, node_name="", my_url=""):
    """Join the network a box at `url` belongs to: copy its chain from block 0, then ask to become a validator."""
    url = url.strip().rstrip("/")
    i = _get(url, "info")
    if not i.get("genesis"):
        raise ledger.BlockError("That box is not on a network yet.")
    g = _get(url, "blocks", **{"from": 0, "limit": 1})
    if not g or g[0]["hash"] != i["genesis"]:
        raise ledger.BlockError("That box sent a block 0 that does not match its network.")
    k = ledger.ensure_node(node_name, my_url)
    ledger.adopt_genesis(g[0])
    p, _ = Peer.objects.get_or_create(url=url)
    sync_from(p)
    tx = ledger.make_tx(ledger.node_priv(), "node_request", {"name": k.name, "url": k.url}, ledger.next_nonce(k.pub))
    ledger.submit(tx)
    _post(url, "tx", tx)
    return Network.get()
