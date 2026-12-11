"""
The EHS Social ledger: transactions, blocks, validators, the heaviest chain, and repairing a tampered copy.

Transactions   {type, from, nonce, ts, body} + hash + sig. Signed with the wallet's key. `nonce` counts the
               wallet's transactions (0, 1, 2…): the same transaction can never be played twice.
Blocks         {height, prev, ts, proposer, difficulty, txroot} + hash + sig + txs. Made and signed by a
               validator box. Proof of authority, like Ethereum's Clique: validators take turns (the one whose
               turn it is makes a "difficulty 2" block, others may step in with "difficulty 1"), a box may not
               make two blocks in a row while others are there, and every box follows the chain with the most
               total difficulty.
Fees           every transaction pays the network's fee to the box that put it in a block.
Supply         block 0 gives the whole fixed supply to the issuer wallet. Nothing can create LBE afterwards.
Tampering      any change to a stored block breaks its hash or signature; any change to a balance breaks the
               state fingerprint. `check()` finds both, throws the bad part away, rebuilds from the good chain and
               fetches the rest again from the other boxes.
"""
import time

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import crypto
from .models import (Account, Block, JoinRequest, LedgerEntry, Mempool, Network, NodeKey, Validator)

TX_TYPES = {"genesis", "profile", "transfer", "node_request", "node_approve", "node_remove"}
FREE = {"profile", "node_request", "node_approve", "node_remove"}     # no fee: a first nickname and running the network
MAX_TXS = 500
MAX_MEMO = 140
FUTURE = 30            # seconds a block may be ahead of this box's clock


class TxError(ValueError):
    pass


class BlockError(ValueError):
    pass


# ------------------------------------------------------------------ transactions
def tx_core(tx):
    return {k: tx[k] for k in ("type", "from", "nonce", "ts", "body")}


def tx_hash(tx):
    return crypto.sha(tx_core(tx))


def make_tx(priv, typ, body, nonce, ts=None):
    pub = crypto.pub_of(priv)
    tx = {"type": typ, "from": pub, "nonce": int(nonce), "ts": int(ts or time.time()), "body": body}
    tx["hash"] = tx_hash(tx)
    tx["sig"] = crypto.sign(priv, bytes.fromhex(tx["hash"]))
    return tx


def check_tx_form(tx):
    """Shape, hash and signature — everything that does not depend on the state."""
    if not isinstance(tx, dict):
        raise TxError("not a transaction")
    for k, t in (("type", str), ("from", str), ("nonce", int), ("ts", int), ("body", dict), ("hash", str), ("sig", str)):
        if not isinstance(tx.get(k), t) or isinstance(tx.get(k), bool):
            raise TxError(f"bad field {k}")
    if tx["type"] not in TX_TYPES:
        raise TxError("unknown transaction type")
    if len(tx["from"]) != 64 or tx["nonce"] < 0:
        raise TxError("bad sender or nonce")
    if len(crypto.canonical(tx["body"])) > 4000:
        raise TxError("transaction too large")
    if tx_hash(tx) != tx["hash"]:
        raise TxError("hash does not match the transaction")
    if not crypto.verify(tx["from"], bytes.fromhex(tx["hash"]), tx["sig"]):
        raise TxError("signature is not valid")


def params():
    return Network.get().params or {}


def fee():
    return int(params().get("fee", 0))


def _acct(pub, at=0):
    a, _ = Account.objects.get_or_create(pub=pub, defaults={"since": at})
    return a


def _move(src, dst, amount, kind, tx, height, at, memo="", entry_src=True):
    if amount <= 0:
        return
    if src is not None:
        src.balance -= amount
        src.save(update_fields=["balance"])
        if entry_src:
            LedgerEntry.objects.create(account=src.pub, amount=-amount, kind=kind, other=dst.pub if dst else "",
                                       memo=memo, tx=tx, height=height, at=at)
    if dst is not None:
        dst.balance += amount
        dst.save(update_fields=["balance"])
        LedgerEntry.objects.create(account=dst.pub, amount=amount, kind=kind, other=src.pub if src else "",
                                   memo=memo, tx=tx, height=height, at=at)


def apply_tx(tx, height, at, proposer):
    """Apply one checked transaction to the state, or raise TxError (the caller rolls back)."""
    typ, body, sender = tx["type"], tx["body"], tx["from"]
    if typ == "genesis":
        if height != 0:
            raise TxError("genesis only in block 0")
        n = Network.get()
        p = body.get("params", {})
        supply = int(p.get("supply", 0))
        if supply <= 0 or supply > 10 ** 18:
            raise TxError("bad supply")
        n.name, n.authority, n.issuer, n.params = body["name"], sender, body["issuer"], p
        n.chain_id = tx["hash"]
        n.save()
        for v in body.get("validators", []):
            Validator.objects.create(pub=v["pub"], name=v.get("name", ""), url=v.get("url", ""), since=0)
        issuer = _acct(body["issuer"], at)
        issuer.nickname = body.get("issuer_name", "LBE issuer")
        issuer.save()
        _move(None, issuer, supply, "supply", tx["hash"], height, at, memo="the whole fixed supply")
        _acct(sender, at)
        return
    a = _acct(sender, at)
    if tx["nonce"] != a.nonce:
        raise TxError(f"wrong nonce (expected {a.nonce})")
    f = fee()
    if a.balance < f and typ not in FREE:
        raise TxError("not enough LBE for the fee")
    a.nonce += 1
    a.save(update_fields=["nonce"])
    # the fee goes to the box that made the block
    if typ not in FREE and f:
        _move(a, _acct(proposer, at), f, "fee", tx["hash"], height, at, memo="network fee")
        a.refresh_from_db()
    if typ == "profile":
        nick = str(body.get("nickname", ""))[:40]
        if not nick or Account.objects.filter(nickname=nick).exclude(pub=sender).exists():
            raise TxError("nickname taken")
        a.nickname = nick
        a.save(update_fields=["nickname"])
    elif typ == "transfer":
        to, amount, memo = str(body.get("to", "")), body.get("amount"), str(body.get("memo", ""))[:MAX_MEMO]
        if len(to) != 64 or to == sender:
            raise TxError("bad receiver")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise TxError("bad amount")
        if a.balance < amount:
            raise TxError("not enough LBE")
        _move(a, _acct(to, at), amount, "transfer", tx["hash"], height, at, memo=memo)
    elif typ == "node_request":
        JoinRequest.objects.update_or_create(pub=sender, defaults={
            "name": str(body.get("name", ""))[:80], "url": str(body.get("url", ""))[:200], "at": at})
    elif typ == "node_approve":
        if sender != Network.get().authority:
            raise TxError("only the network's authority admits boxes")
        r = JoinRequest.objects.filter(pub=body.get("pub")).first()
        if r is None:
            raise TxError("no such request")
        Validator.objects.update_or_create(pub=r.pub, defaults={"name": r.name, "url": r.url, "since": height})
        r.delete()
    elif typ == "node_remove":
        if sender != Network.get().authority:
            raise TxError("only the network's authority removes boxes")
        if Validator.objects.count() <= 1:
            raise TxError("the last validator cannot be removed")
        Validator.objects.filter(pub=body.get("pub")).delete()


# ------------------------------------------------------------------ blocks
def txroot(txs):
    return crypto.sha("".join(t["hash"] for t in txs).encode())


def block_hash(header):
    return crypto.sha(header)


def in_turn(height, proposer):
    vs = sorted(Validator.objects.values_list("pub", flat=True))
    return bool(vs) and vs[height % len(vs)] == proposer


def head():
    return Block.objects.filter(main=True).order_by("-height").first()


def _recent_signer(proposer, height):
    """Clique rule: with N validators a box may sign at most one of any N//2 + 1 blocks in a row."""
    n = Validator.objects.count()
    limit = n // 2
    if limit == 0:
        return False
    return Block.objects.filter(main=True, height__gte=height - limit, height__lt=height, proposer=proposer).exists()


def check_header(b, parent, live=True):
    hdr = {k: b[k] for k in ("height", "prev", "ts", "proposer", "difficulty", "txroot")}
    if block_hash(hdr) != b["hash"]:
        raise BlockError("hash does not match the block")
    if not crypto.verify(b["proposer"], bytes.fromhex(b["hash"]), b["sig"]):
        raise BlockError("signature is not valid")
    if txroot(b["txs"]) != b["txroot"]:
        raise BlockError("transactions do not match the block")
    if len(b["txs"]) > MAX_TXS:
        raise BlockError("too many transactions")
    if b["height"] == 0:
        return
    if parent is None or b["prev"] != parent.hash or b["height"] != parent.height + 1:
        raise BlockError("does not follow its parent")
    if b["ts"] < parent.ts or (live and b["ts"] > time.time() + FUTURE):
        raise BlockError("bad time")
    if not Validator.objects.filter(pub=b["proposer"]).exists():
        raise BlockError("made by a box that is not a validator")
    want = 2 if in_turn(b["height"], b["proposer"]) else 1
    if b["difficulty"] != want:
        raise BlockError("wrong difficulty")
    if _recent_signer(b["proposer"], b["height"]):
        raise BlockError("this box made a block too recently")


def apply_block(b, parent, live=True):
    """Check and apply a block on top of the current state (the caller's transaction rolls back on error)."""
    check_header(b, parent, live)
    for t in b["txs"]:
        check_tx_form(t)
        try:
            apply_tx(t, b["height"], b["ts"], b["proposer"])
        except TxError as e:
            raise BlockError(f"transaction {t['hash'][:10]}: {e}") from None
    Mempool.objects.filter(hash__in=[t["hash"] for t in b["txs"]]).delete()


def store(b, td, main):
    Block.objects.update_or_create(hash=b["hash"], defaults={
        "height": b["height"], "prev": b["prev"], "ts": b["ts"], "proposer": b["proposer"], "difficulty": b["difficulty"],
        "td": td, "txroot": b["txroot"], "sig": b["sig"], "txs": b["txs"], "main": main})


def state_hash():
    rows = list(Account.objects.order_by("pub").values_list("pub", "balance", "nonce"))
    vs = list(Validator.objects.order_by("pub").values_list("pub", flat=True))
    return crypto.sha({"a": rows, "v": vs})


def _seal_state():
    n = Network.get()
    n.state_hash = state_hash()
    n.save(update_fields=["state_hash", "updated"])


def wipe_state():
    for m in (Account, Validator, JoinRequest, LedgerEntry):
        m.objects.all().delete()


@transaction.atomic
def rebuild(upto=None):
    """Forget the state and replay the main chain (up to height `upto`). Raises BlockError on a bad block."""
    wipe_state()
    parent = None
    qs = Block.objects.filter(main=True).order_by("height")
    if upto is not None:
        qs = qs.filter(height__lte=upto)
    for blk in qs:
        apply_block(blk.as_dict(), parent, live=False)
        parent = blk
    _seal_state()


# ------------------------------------------------------------------ making blocks
def node():
    return NodeKey.get()


def node_priv():
    return crypto.unprotect(node().priv_enc)


def is_validator():
    k = node()
    return bool(k.pub) and Validator.objects.filter(pub=k.pub).exists()


def produce(force=False):
    """Make the next block if it is a good moment for this box. Returns the block, or None."""
    from .models import SocialSettings
    if not Network.get().joined or not is_validator():
        return None
    h = head()
    if h is None:
        return None
    pending = list(Mempool.objects.order_by("received")[:MAX_TXS * 2])
    if not pending and not force:
        return None
    me = node().pub
    height = h.height + 1
    mine = in_turn(height, me)
    wait = SocialSettings.get().block_seconds
    since = time.time() - h.ts
    if not force and (since < wait or (not mine and since < wait * 3)):
        return None             # not yet; if it is not our turn, give the in-turn box a head start
    if _recent_signer(me, height):
        return None
    # choose the transactions that still apply, in nonce order per sender
    pending.sort(key=lambda m: (m.sender, m.nonce, m.received))
    chosen = []
    with transaction.atomic():
        sid = transaction.savepoint()
        for m in pending:
            if len(chosen) >= MAX_TXS:
                break
            inner = transaction.savepoint()
            try:
                check_tx_form(m.tx)
                apply_tx(m.tx, height, int(time.time()), me)
                chosen.append(m.tx)
                transaction.savepoint_commit(inner)
            except TxError as e:
                transaction.savepoint_rollback(inner)
                a = Account.objects.filter(pub=m.sender).first()
                if a and m.nonce < a.nonce:
                    m.delete()                       # already done: drop it
                else:
                    Mempool.objects.filter(pk=m.pk).update(error=str(e)[:200])
        transaction.savepoint_rollback(sid)          # the real application happens below, as a block
    if not chosen and not force:
        return None
    hdr = {"height": height, "prev": h.hash, "ts": max(int(time.time()), h.ts), "proposer": me,
           "difficulty": 2 if mine else 1, "txroot": txroot(chosen)}
    b = {**hdr, "hash": block_hash(hdr), "txs": chosen}
    b["sig"] = crypto.sign(node_priv(), bytes.fromhex(b["hash"]))
    with transaction.atomic():
        apply_block(b, h)
        store(b, h.td + b["difficulty"], True)
        _seal_state()
    return b


# ------------------------------------------------------------------ receiving blocks and choosing the chain
def receive(b):
    """A block from another box. Returns "added", "known", "side", "reorg" or raises BlockError.
    BlockError("unknown parent") means: fetch the blocks before it first."""
    if not isinstance(b, dict) or not all(k in b for k in ("height", "prev", "ts", "proposer", "difficulty", "txroot", "hash", "sig", "txs")):
        raise BlockError("not a block")
    if Block.objects.filter(hash=b["hash"]).exists():
        return "known"
    n = Network.get()
    if b["height"] == 0:
        raise BlockError("a different network" if n.genesis and b["hash"] != n.genesis else "genesis is set when joining")
    parent = Block.objects.filter(hash=b["prev"]).first()
    if parent is None:
        raise BlockError("unknown parent")
    h = head()
    if parent.hash == h.hash:
        with transaction.atomic():
            apply_block(b, parent)
            store(b, parent.td + b["difficulty"], True)
            _seal_state()
        return "added"
    # a block on another branch: keep it; switch if that branch is now heavier
    check_header_basic(b)
    store(b, parent.td + b["difficulty"], False)
    if parent.td + b["difficulty"] > h.td:
        return reorg(b["hash"])
    return "side"


def check_header_basic(b):
    hdr = {k: b[k] for k in ("height", "prev", "ts", "proposer", "difficulty", "txroot")}
    if block_hash(hdr) != b["hash"] or not crypto.verify(b["proposer"], bytes.fromhex(b["hash"]), b["sig"]) \
            or txroot(b["txs"]) != b["txroot"]:
        raise BlockError("damaged block")


def reorg(tip_hash):
    """Make the branch ending at `tip_hash` the main chain, if every block on it is valid."""
    branch, cur = [], Block.objects.get(hash=tip_hash)
    while not cur.main:
        branch.append(cur)
        cur = Block.objects.filter(hash=cur.prev).first()
        if cur is None:
            raise BlockError("unknown parent")
    fork = cur
    old = list(Block.objects.filter(main=True, height__gt=fork.height))
    try:
        with transaction.atomic():
            Block.objects.filter(main=True, height__gt=fork.height).update(main=False)
            Block.objects.filter(hash__in=[x.hash for x in branch]).update(main=True)
            rebuild()
    except BlockError:
        with transaction.atomic():
            Block.objects.filter(hash__in=[x.hash for x in branch]).delete()
            Block.objects.filter(hash__in=[x.hash for x in old]).update(main=True)
            rebuild()
        raise
    # transactions of the old branch that are not in the new one go back to the mempool
    kept = {t["hash"] for x in Block.objects.filter(main=True, height__gt=fork.height) for t in x.txs}
    for x in old:
        for t in x.txs:
            if t["hash"] not in kept:
                Mempool.objects.get_or_create(hash=t["hash"], defaults={"tx": t, "sender": t["from"], "nonce": t["nonce"]})
    return "reorg"


# ------------------------------------------------------------------ the network itself
def create_network(name, issuer_pub, issuer_name, supply, decimals=2, fee=1, symbol="LBE", node_name="", url=""):
    """Block 0 on this box: this box is the authority and the first validator; the issuer wallet gets the supply."""
    if Block.objects.exists():
        raise BlockError("This box already has a ledger.")
    k = ensure_node(node_name, url)
    priv = node_priv()
    p = {"symbol": symbol, "decimals": int(decimals), "supply": int(supply), "fee": int(fee), "version": 1}
    gtx = make_tx(priv, "genesis", {"name": name, "issuer": issuer_pub, "issuer_name": issuer_name, "params": p,
                                    "validators": [{"pub": k.pub, "name": k.name, "url": k.url}]}, 0)
    hdr = {"height": 0, "prev": "0" * 64, "ts": int(time.time()), "proposer": k.pub, "difficulty": 2,
           "txroot": txroot([gtx])}
    b = {**hdr, "hash": block_hash(hdr), "txs": [gtx]}
    b["sig"] = crypto.sign(priv, bytes.fromhex(b["hash"]))
    with transaction.atomic():
        wipe_state()
        apply_block(b, None, live=False)
        store(b, 2, True)
        n = Network.get()
        n.genesis, n.joined = b["hash"], True
        n.save()
        _seal_state()
    return b


def ensure_node(name="", url=""):
    k = node()
    if not k.pub:
        priv, pub, _, _ = crypto.new_keys()
        k.pub, k.priv_enc = pub, crypto.protect(priv)
    if name:
        k.name = name[:80]
    if url:
        k.url = url[:200]
    k.save()
    return k


def adopt_genesis(b):
    """Joining: take block 0 from another box (after checking it) and replay from there."""
    if Block.objects.exists():
        raise BlockError("This box already has a ledger. Leave the old network first.")
    with transaction.atomic():
        wipe_state()
        apply_block(b, None, live=False)
        store(b, b["difficulty"], True)
        n = Network.get()
        n.genesis, n.joined = b["hash"], True
        n.save()
        _seal_state()


def submit(tx):
    """A signed transaction from a wallet on this box or from another box: checked, then queued for a block."""
    check_tx_form(tx)
    if tx["type"] == "genesis":
        raise TxError("not allowed")
    a = Account.objects.filter(pub=tx["from"]).first()
    if a and tx["nonce"] < a.nonce:
        raise TxError("already used (old nonce)")
    Mempool.objects.get_or_create(hash=tx["hash"], defaults={"tx": tx, "sender": tx["from"], "nonce": tx["nonce"]})
    return "queued"


def next_nonce(pub):
    """The wallet's next nonce, counting transactions still waiting for a block."""
    a = Account.objects.filter(pub=pub).first()
    n = a.nonce if a else 0
    waiting = Mempool.objects.filter(sender=pub, nonce__gte=n).aggregate(m=Max("nonce"))["m"]
    return max(n, (waiting + 1) if waiting is not None else n)


# ------------------------------------------------------------------ tamper check and repair
def check(repair=True):
    """Walk the whole main chain and the state. A changed block or a changed balance on this box is found here:
    the bad part is dropped and the state rebuilt from the good chain (the rest comes back from other boxes)."""
    n = Network.get()
    report = {"blocks": 0, "bad_height": None, "state_ok": True, "repaired": False, "reason": ""}
    parent = None
    for blk in Block.objects.filter(main=True).order_by("height").iterator():
        d = blk.as_dict()
        try:
            check_header_basic(d)
            if blk.height == 0:
                if blk.hash != n.genesis:
                    raise BlockError("block 0 is not this network's")
            elif parent is None or blk.prev != parent.hash or blk.height != parent.height + 1:
                raise BlockError("chain broken")
            for t in d["txs"]:
                check_tx_form(t)
        except (BlockError, TxError) as e:
            report["bad_height"], report["reason"] = blk.height, str(e)
            break
        parent = blk
        report["blocks"] += 1
    if report["bad_height"] is not None and repair:
        bad = report["bad_height"]
        with transaction.atomic():
            Block.objects.filter(height__gte=max(bad, 1)).delete()
            rebuild()
        report["repaired"] = True
        n = Network.get()
        n.last_repair = f"{timezone.now():%Y-%m-%d %H:%M} block {bad} was altered on this box ({report['reason']}): " \
                        f"dropped from there, fetching the rest again from the other boxes"[:300]
        n.save(update_fields=["last_repair", "updated"])
    elif n.state_hash and state_hash() != n.state_hash:
        report["state_ok"] = False
        report["reason"] = "balances were changed outside the ledger"
        if repair:
            rebuild()
            report["repaired"] = True
            n = Network.get()
            n.last_repair = f"{timezone.now():%Y-%m-%d %H:%M} balances were changed on this box outside the " \
                            f"ledger: rebuilt from the chain"
            n.save(update_fields=["last_repair", "updated"])
    n = Network.get()
    n.checked_at = timezone.now()
    n.save(update_fields=["checked_at", "updated"])
    return report


def fmt(units):
    p = params()
    d = int(p.get("decimals", 2))
    v = units / (10 ** d) if d else units
    return f"{v:,.{d}f} {p.get('symbol', 'LBE')}"
