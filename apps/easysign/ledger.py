"""EasySign's ledger: a hash chain of what happened, sealed into signed blocks.

* An **entry** is one thing that happened (sent, opened, signed, completed…). Its hash covers its content and the hash
  of the entry before it: change one, and every hash after it is wrong.
* A **block** seals the entries since the last one: their Merkle root, the block before, the time — signed by the box's
  key (the one TapTap knows it by). Blocks go to TapTap, other EasySign servers witness them (sentinel.py).
* The database refuses UPDATE and DELETE on all of it (triggers, migrations/0002). `verify()` recomputes everything,
  so even someone who goes round the database (or edits it on the disk) is caught — and the witnesses still hold the
  block hashes as they were.
"""
import datetime
import hashlib
import json

from django.db import transaction
from django.utils import timezone

from .models import Alarm, Block, Entry, LedgerSync, PeerBlock, Witness

GENESIS = "0" * 64
TAPTAP = "TAPTAP"


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).isoformat(timespec="microseconds")


def entry_hash(seq, at, kind, ref, data, prev):
    return sha(canonical({"seq": seq, "at": iso(at), "kind": kind, "ref": ref, "data": data, "prev": prev}))


def header(b):
    """What a block's hash covers (and what TapTap and the witnesses get)."""
    return {"v": 1, "aid": b.aid, "height": b.height, "at": iso(b.at), "first": b.first_seq, "last": b.last_seq,
            "root": b.root, "prev": b.prev}


def header_hash(h):
    return sha(canonical(h))


def witness_statement(aid, height, block_hash):
    """What a witness signs: "I saw block <height> of <aid> with this hash"."""
    return bytes.fromhex(sha(canonical({"w": "easysign-witness", "aid": aid, "height": height, "hash": block_hash})))


def my_aid():
    """This box's appliance id (EHS-…), or "" while it cannot be read."""
    from apps.taptap import fleet
    try:
        return fleet.appliance_id() or ""
    except Exception:                                    # noqa: BLE001 — the agent does not answer (or tests)
        return ""


def identity():
    """(appliance id, private key, public key) — the box's TapTap key signs its blocks."""
    from apps.taptap import fleet
    priv, pub = fleet.keys()
    return my_aid(), priv, pub


def ed_sign(priv, data):
    from apps.social.crypto import sign
    return sign(priv, data)


def ed_ok(pub, data, sig):
    from apps.social.crypto import verify
    return bool(pub and sig) and verify(pub, data, sig)


# ─────────────────────────── Merkle ───────────────────────────
def _leaf(h):
    return hashlib.sha256(b"\x00" + bytes.fromhex(h)).digest()


def _node(a, b):
    return hashlib.sha256(b"\x01" + a + b).digest()


def merkle_root(hashes):
    level = [_leaf(h) for h in hashes]
    if not level:
        return GENESIS
    while len(level) > 1:
        level = [_node(level[i], level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0].hex()


def merkle_proof(hashes, index):
    """[[side, hex], …] from the leaf up: side "L" = the sibling is on the left."""
    level = [_leaf(h) for h in hashes]
    proof = []
    while len(level) > 1:
        sib = index ^ 1
        if sib < len(level):
            proof.append(["L" if sib < index else "R", level[sib].hex()])
        level = [_node(level[i], level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
        index //= 2
    return proof


def proof_ok(leaf_hash, proof, root):
    cur = _leaf(leaf_hash)
    for side, h in proof:
        cur = _node(bytes.fromhex(h), cur) if side == "L" else _node(cur, bytes.fromhex(h))
    return cur.hex() == root


# ─────────────────────────── writing ───────────────────────────
def _lock():
    s = LedgerSync.get()
    LedgerSync.objects.select_for_update().filter(pk=s.pk).first()


def append(kind, ref, data, now=None):
    """Add what happened → the Entry. One at a time: the chain has no forks."""
    with transaction.atomic():
        _lock()
        last = Entry.objects.order_by("-seq").first()
        seq, prev = (last.seq + 1, last.hash) if last else (1, GENESIS)
        at = now or timezone.now()
        data = json.loads(canonical(data))                # what goes in is exactly what comes back out
        return Entry.objects.create(seq=seq, at=at, kind=kind, ref=ref, data=data, prev=prev,
                                    hash=entry_hash(seq, at, kind, ref, data, prev))


def seal(now=None):
    """The entries since the last block → a new block, signed. None when there is nothing new."""
    with transaction.atomic():
        _lock()
        last = Block.objects.order_by("-height").first()
        start = last.last_seq + 1 if last else 1
        rows = list(Entry.objects.filter(seq__gte=start).order_by("seq").values_list("seq", "hash"))
        if not rows:
            return None
        aid, priv, pub = identity()
        b = Block(height=(last.height + 1) if last else 1, at=now or timezone.now(), first_seq=start,
                  last_seq=rows[-1][0], root=merkle_root([h for _, h in rows]), prev=last.hash if last else GENESIS,
                  aid=aid, pub=pub)
        b.hash = header_hash(header(b))
        b.sig = ed_sign(priv, bytes.fromhex(b.hash))
        b.save()
        return b


def block_of(entry):
    return Block.objects.filter(first_seq__lte=entry.seq, last_seq__gte=entry.seq).first()


def proof_for(entry):
    """Where `entry` is: its block and the Merkle path to the block's root (None while not sealed yet)."""
    b = block_of(entry)
    if b is None:
        return None
    hashes = list(Entry.objects.filter(seq__gte=b.first_seq, seq__lte=b.last_seq).order_by("seq")
                  .values_list("hash", flat=True))
    return {"height": b.height, "block": b.hash, "root": b.root, "aid": b.aid, "at": iso(b.at),
            "entry": entry.hash, "path": merkle_proof(hashes, entry.seq - b.first_seq)}


def witnesses_from(height):
    """The witnesses of this block or any later one — a later block holds this one's hash, so they vouch for it
    too. → {aid: name}"""
    out = {}
    for w in Witness.objects.filter(height__gte=height).order_by("at"):
        out.setdefault(w.aid, w.name or w.aid)
    return out


# ─────────────────────────── checking ───────────────────────────
def verify(alarm=True):
    """Recompute the whole ledger. → {"ok", "entries", "blocks", "witnesses", "problem"}; a problem is also kept as
    an Alarm (once)."""
    out = {"ok": True, "entries": 0, "blocks": 0, "witnesses": 0, "problem": ""}

    def bad(msg):
        out["ok"], out["problem"] = False, msg
        if alarm and not Alarm.objects.filter(kind="chain", detail=msg).exists():
            Alarm.objects.create(at=timezone.now(), kind="chain", detail=msg)
        return out

    prev, want = GENESIS, 1
    hashes = {}
    for e in Entry.objects.order_by("seq").iterator():
        if e.seq != want:
            return bad(f"Entry {want} is missing (the next one is {e.seq}).")
        if e.prev != prev:
            return bad(f"Entry {e.seq} does not follow entry {e.seq - 1}.")
        if entry_hash(e.seq, e.at, e.kind, e.ref, e.data, e.prev) != e.hash:
            return bad(f"Entry {e.seq} ({e.kind}, {e.ref}) was changed after it was written.")
        hashes[e.seq] = e.hash
        prev, want = e.hash, want + 1
        out["entries"] += 1
    bprev, bwant, next_seq = GENESIS, 1, 1
    for b in Block.objects.order_by("height").iterator():
        if b.height != bwant or b.prev != bprev or b.first_seq != next_seq:
            return bad(f"Block {b.height} does not follow the block before it.")
        seg = [hashes.get(s) for s in range(b.first_seq, b.last_seq + 1)]
        if None in seg or merkle_root(seg) != b.root:
            return bad(f"Block {b.height} does not match the entries it seals.")
        if header_hash(header(b)) != b.hash or not ed_ok(b.pub, bytes.fromhex(b.hash), b.sig):
            return bad(f"Block {b.height} was changed after it was sealed (its signature fails).")
        bprev, bwant, next_seq = b.hash, bwant + 1, b.last_seq + 1
        out["blocks"] += 1
    blocks = {b.height: b.hash for b in Block.objects.only("height", "hash")}
    me = my_aid() or Block.objects.order_by("-height").values_list("aid", flat=True).first() or ""
    for w in Witness.objects.all().iterator():
        if blocks.get(w.height) != w.block_hash:
            return bad(f"{w.name or w.aid} witnessed block {w.height} with another hash — this box's history was "
                       "rewritten.")
        if not ed_ok(w.pub, witness_statement(me, w.height, w.block_hash), w.sig):
            return bad(f"The witness signature of {w.name or w.aid} on block {w.height} fails.")
        out["witnesses"] += 1
    return out


def stats():
    last = Block.objects.order_by("-height").first()
    return {"entries": Entry.objects.count(), "blocks": last.height if last else 0, "last_block": last,
            "unsealed": Entry.objects.filter(seq__gt=last.last_seq if last else 0).count(),
            "witnesses": Witness.objects.values("aid").distinct().count(),
            "witnessed_blocks": Witness.objects.values("height").distinct().count(),
            "peers": PeerBlock.objects.values("aid").distinct().count(),
            "peer_blocks": PeerBlock.objects.count(), "alarms": Alarm.objects.count(),
            "sync": LedgerSync.get()}
