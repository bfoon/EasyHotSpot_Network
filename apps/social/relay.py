"""Boxes reaching each other through TapTap (the box's TapTap token is the only credential needed).

Most boxes sit behind carrier NAT and cannot call each other, but every box connected to TapTap can call TapTap.
So, every few seconds, the box "checks in" there (core/social_relay.py in TapTap):

* it says where its chain stands and proves it holds its ledger key (a signature);
* it hands in the blocks TapTap does not have yet — TapTap says which with a "locator" of block hashes;
* it gets the other boxes of its network and the transactions they handed in since its last visit;
* when another box has a heavier chain, it downloads the missing blocks from TapTap.

TapTap checks hashes and signatures and cannot alter anything; every block is checked again here exactly as if it
came straight from another box. Direct peers (box addresses) keep working alongside.
"""
import logging
import time

import requests
from django.utils import timezone

from . import crypto, ledger, p2p
from .models import Block, Network, NodeKey, SocialSettings

log = logging.getLogger(__name__)
TIMEOUT = (5, 20)
PUSH = 50          # blocks handed in per call
ROUNDS = 10        # calls per check-in when TapTap is far behind


class RelayError(RuntimeError):
    pass


def _link():
    from apps.taptap.models import TapTapLink
    return TapTapLink.get()


def connected():
    """This box is connected to TapTap (whatever the relay switch says)."""
    try:
        t = _link()
    except Exception:
        return False
    return bool(t.enabled and t.token_enc)


def configured():
    return SocialSettings.get().relay and connected()


def _call(path, body):
    t = _link()
    token = t.token if t.enabled else ""
    if not token:
        raise RelayError("This box is not connected to TapTap.")
    try:
        r = requests.post(f"{t.base_url.rstrip('/')}/api/appliance/v1/social-relay/{path}", json=body, timeout=TIMEOUT,
                          verify=t.verify_tls, headers={"Authorization": f"Bearer {token}",
                                                        "User-Agent": "EasyHotSpot EHS Social"})
    except requests.RequestException as e:
        raise RelayError(f"TapTap could not be reached ({e.__class__.__name__}).") from None
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code == 404 and not data:
        raise RelayError("This TapTap server has no EHS Social relay yet (update TapTap).")
    if r.status_code >= 400:
        raise RelayError(data.get("error") or f"TapTap answered HTTP {r.status_code}.")
    return data


def locator():
    """Hashes of our chain at the head, the 9 blocks before it, then ever bigger steps back to block 0."""
    h = ledger.head()
    if not h:
        return []
    heights, step, x = [], 1, h.height
    while x > 0:
        heights.append(x)
        if len(heights) >= 10:
            step *= 2
        x -= step
    heights.append(0)
    rows = dict(Block.objects.filter(main=True, height__in=heights).values_list("height", "hash"))
    return [[ht, rows[ht]] for ht in heights if ht in rows]


def _mark(ok, note="", **extra):
    s = SocialSettings.get()
    fields = {"relay_ok": ok, "relay_note": note[:200], "relay_at": timezone.now(), **extra}
    SocialSettings.objects.filter(pk=s.pk).update(**fields)


def _hello(blocks=(), txs=()):
    n, k, s, h = Network.get(), NodeKey.get(), SocialSettings.get(), ledger.head()
    ts = int(time.time())
    proof = crypto.sign(ledger.node_priv(), bytes.fromhex(crypto.sha({"node": k.pub, "chain": n.genesis, "ts": ts})))
    r = _call("hello", {"node": k.pub, "chain": n.genesis, "name": k.name, "network": n.name, "height": h.height,
                        "td": h.td, "head": h.hash, "ts": ts, "sig": proof, "locator": locator(),
                        "blocks": list(blocks), "txs": list(txs), "after": s.relay_after})
    for tx in r.get("txs") or []:                      # what wallets on the other boxes signed
        try:
            ledger.submit(tx)
        except (ledger.TxError, KeyError, TypeError, ValueError):
            pass
    refused = r.get("refused") or []
    note = f"TapTap refused {len(refused)}: {refused[0].get('error', '')}" if refused else ""
    _mark(True, note, relay_after=int(r["last"]) if isinstance(r.get("last"), int) else s.relay_after, relay_nodes=r.get("nodes") or [])
    return r


def _pull_best(nodes):
    """Download a heavier chain another box reported, from TapTap."""
    h = ledger.head()
    best = max(nodes, key=lambda x: x.get("td") or 0, default=None)
    if not best or (best.get("td") or 0) <= h.td or not best.get("head"):
        return 0
    chain = Network.get().genesis

    def fetch(start):
        return _call("blocks", {"chain": chain, "head": best["head"], "from": start})["blocks"]

    try:
        added, err = p2p.pull(fetch, int(best.get("height") or 0))
    except RelayError as e:
        _mark(False, str(e))
        return 0
    if err:
        _mark(True, f"{best.get('name') or 'a box'}: {err}")
    return added


def exchange():
    """One check-in: hand in, take in, catch up. Returns {"boxes", "added", "sent"} or None when not used."""
    if not configured() or not Network.get().joined or not NodeKey.get().pub:
        return None
    sent = 0
    try:
        r = _hello()
        for _ in range(ROUNDS):
            h = ledger.head()
            start = int(r.get("send_from") or 0)
            if start > h.height:
                break
            page = p2p.blocks_from(start, PUSH)
            if not page:
                break
            r = _hello(blocks=page)
            sent += len(page)
            if int(r.get("stored") or 0) == 0 and int(r.get("send_from") or 0) <= start:
                break                                  # TapTap refused them: do not loop
    except RelayError as e:
        _mark(False, str(e))
        return None
    added = _pull_best(r.get("nodes") or [])
    return {"boxes": len(r.get("nodes") or []), "added": added, "sent": sent}


def push_tx(tx):
    """Hand a new transaction to TapTap at once, so every box has it for the next block."""
    if not configured() or not Network.get().joined:
        return False
    try:
        _hello(txs=[tx])
        return True
    except RelayError as e:
        _mark(False, str(e))
        return False


def networks():
    """EHS Social networks TapTap has seen in the last day (to join one without knowing any box's address)."""
    return _call("networks", {}).get("networks") or []


def join(chain, node_name=""):
    """Join a network through TapTap: take block 0, catch up, then ask to become a validator."""
    chain = (chain or "").strip().lower()
    if len(chain) != 64:
        raise ledger.BlockError("Choose a network.")
    got = _call("blocks", {"chain": chain, "from": 0, "limit": 1}).get("blocks") or []
    if not got or got[0].get("hash") != chain:
        raise ledger.BlockError("TapTap does not have block 0 of that network yet.")
    k = ledger.ensure_node(node_name, "")
    ledger.adopt_genesis(got[0])
    SocialSettings.objects.filter(pk=SocialSettings.get().pk).update(relay=True, relay_after=-1)
    exchange()
    tx = ledger.make_tx(ledger.node_priv(), "node_request", {"name": k.name, "url": k.url}, ledger.next_nonce(k.pub))
    ledger.submit(tx)
    push_tx(tx)
    return Network.get()


def status():
    s = SocialSettings.get()
    t = None
    try:
        t = _link()
    except Exception:
        pass
    return {"on": s.relay, "connected": connected(), "taptap": t.base_url if t else "",
            "ok": s.relay_ok, "at": s.relay_at.isoformat() if s.relay_at else None, "note": s.relay_note,
            "boxes": [{"name": x.get("name") or x.get("pub", "")[:10], "height": x.get("height"), "seen": x.get("seen"),
                       "pub": x.get("pub")} for x in (s.relay_nodes or [])]}
