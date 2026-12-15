"""EasySign servers watch each other (through TapTap).

Every box that runs EasySign sends TapTap the headers of its new ledger blocks (signed by its key), the fingerprints
of the documents it completed (never the documents, never the names) and what it saw go wrong. In return it gets
  * receipts: other EasySign servers — and TapTap itself — signed that they saw its blocks, with these hashes;
  * tasks: blocks of other EasySign servers to witness. The box checks each one (the signature, the key it knows for
    that server, that it follows the block before) and signs that it saw it — or raises an alarm: a server that shows
    two different blocks for the same height rewrote its history.

So a box cannot quietly rewrite its own ledger: the hashes it gave out are held by others, signed. A document can be
checked on TapTap even when its box is off.
"""
import datetime
import json
import logging
import re
import time
import urllib.error
import urllib.request

from django.db import transaction
from django.utils import timezone

from . import ledger
from .models import Alarm, Block, Entry, Envelope, LedgerSync, PeerBlock, SignSettings, Witness

log = logging.getLogger(__name__)

PATH = "/api/easysign/v1/sync"
EVERY = 300                      # seconds between syncs when nothing is new
BATCH = 200
HEX64, HEX128 = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^[0-9a-f]{128}$")
AID_RE = re.compile(r"^(EHS-[A-Z0-9-]{4,40}|TAPTAP)$")


class SentinelError(RuntimeError):
    pass


def _post(body, timeout=30):
    from apps.taptap import fleet
    raw = json.dumps(body, separators=(",", ":")).encode()
    req = urllib.request.Request(fleet.base_url() + PATH, data=raw, method="POST",
                                 headers={"Content-Type": "application/json", "X-EHS-Signature": fleet.sign(raw),
                                          "User-Agent": "EasyHotSpot-EasySign/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error")
        except ValueError:
            msg = None
        raise SentinelError(msg or f"TapTap answered {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise SentinelError(f"TapTap can't be reached: {getattr(e, 'reason', e)}")


def wanted():
    """Take part only when the box talks to TapTap and the owner did not switch the sentinel off."""
    from apps.taptap.models import FleetCheckin
    return SignSettings.get().sentinel and FleetCheckin.get().enabled


def something_new(s=None):
    s = s or LedgerSync.get()
    head = Block.objects.order_by("-height").values_list("height", flat=True).first() or 0
    return bool(head > s.published or s.pending or Alarm.objects.count() > s.alarms_sent
                or _docs_waiting().exists())


def due(now=None):
    """Something new to give (at once), else every 5 minutes — and after a failure, wait those 5 minutes too."""
    s = LedgerSync.get()
    now = now or timezone.now()
    waited = not s.last_sync or (now - s.last_sync).total_seconds() >= EVERY
    if s.last_error:
        return waited
    return something_new(s) or waited


def _docs_waiting():
    return Envelope.objects.filter(status="completed", on_taptap=False).exclude(final_sha="")


def _doc(env):
    done = Entry.objects.filter(ref=env.ref, kind="completed").order_by("-seq").first()
    p = ledger.proof_for(done) if done else None
    if not p:
        return None
    return {"ref": env.ref, "final": env.final_sha, "original": env.original_sha, "height": p["height"],
            "entry": p["entry"], "path": p["path"], "signers": env.signers.count(), "pages": len(env.pages),
            "at": ledger.iso(env.completed_at or done.at),
            "seq": done.seq, "data": done.data, "prev": done.prev, "kind": done.kind, "ent_at": ledger.iso(done.at)}


def body(aid, s):
    from django.conf import settings

    from apps.core.models import ApplianceSettings
    from apps.taptap import fleet
    _priv, pub = fleet.keys()
    blocks = [dict(ledger.header(b), hash=b.hash, sig=b.sig, pub=b.pub)
              for b in Block.objects.filter(height__gt=s.published).order_by("height")[:BATCH]]
    head = Block.objects.order_by("-height").first()
    alarms = [{"at": ledger.iso(a.at), "kind": a.kind, "aid": a.aid, "detail": a.detail[:500]}
              for a in Alarm.objects.order_by("id")[s.alarms_sent:s.alarms_sent + 50]]
    docs = [d for d in (_doc(e) for e in _docs_waiting()[:50]) if d]
    return {"v": 1, "aid": aid, "pub": pub, "ts": int(time.time()), "name": ApplianceSettings.get().hostname,
            "version": getattr(settings, "VERSION", ""), "sentinel": True,
            "head": {"height": head.height, "hash": head.hash} if head else {"height": 0, "hash": ledger.GENESIS},
            "blocks": blocks, "witness": list(s.pending)[:500], "alarms": alarms, "docs": docs,
            "cursor": s.cursor}


def sync(now=None, rounds=2):
    """Talk to TapTap: give what is new, take receipts and blocks to witness. → a short summary."""
    now = now or timezone.now()
    s = LedgerSync.get()
    if not wanted():
        return {"skipped": "off"}
    aid, _priv, _pub = ledger.identity()
    if not aid:
        return {"skipped": "no appliance id"}
    out = {"published": 0, "receipts": 0, "witnessed": 0, "alarms": 0, "docs": 0}
    for _ in range(rounds):
        b = body(aid, s)
        try:
            r = _post(b)
        except SentinelError as e:
            LedgerSync.objects.filter(pk=s.pk).update(last_error=str(e)[:300], last_sync=now)
            out["error"] = str(e)
            return out
        took = absorb(aid, b, r, now)
        for k, v in took.items():
            out[k] = out.get(k, 0) + v
        s = LedgerSync.get()
        if not (s.pending or took.get("more")):
            break
    return out


def absorb(aid, sent, r, now):
    """TapTap's answer: what it took, receipts for our blocks, blocks of others to witness."""
    s = LedgerSync.get()
    took = {"published": 0, "receipts": 0, "witnessed": 0, "alarms": 0, "docs": 0}
    have = r.get("have")
    sent_witness = len(sent["witness"])
    with transaction.atomic():
        s = LedgerSync.objects.select_for_update().get(pk=s.pk)
        if isinstance(have, int):
            took["published"] = max(0, min(have, sent["head"]["height"]) - s.published)
            s.published = max(0, min(have, sent["head"]["height"]))
        s.pending = list(s.pending)[sent_witness:]
        s.alarms_sent += len(sent["alarms"])
        took["alarms"] = len(sent["alarms"])
        accepted = set(x for x in (r.get("docs") or []) if isinstance(x, str))
        if accepted:
            took["docs"] = Envelope.objects.filter(ref__in=accepted, status="completed").update(on_taptap=True)
        for rc in (r.get("receipts") or [])[:2000]:
            took["receipts"] += _receipt(aid, rc, now)
        try:
            s.cursor = max(s.cursor, int(r.get("cursor") or 0))
        except (TypeError, ValueError):
            pass
        for t in (r.get("tasks") or [])[:500]:
            w = witness(t, now)
            if w:
                s.pending = list(s.pending) + [w]
                took["witnessed"] += 1
        try:
            s.peers = max(0, int(r.get("peers") or 0))
        except (TypeError, ValueError):
            pass
        s.last_sync, s.last_error = now, ""
        s.save()
    took["more"] = bool(r.get("more"))
    return took


def _receipt(my_aid, rc, now):
    """Someone signed that they saw our block <height> with <hash>. → 1 when kept."""
    try:
        height, h, who, pub, sig = int(rc["height"]), str(rc["hash"]), str(rc["aid"]), str(rc["pub"]), str(rc["sig"])
    except (KeyError, TypeError, ValueError):
        return 0
    if not (HEX64.match(h) and HEX64.match(pub) and HEX128.match(sig) and AID_RE.match(who)) or who == my_aid:
        return 0
    if not ledger.ed_ok(pub, ledger.witness_statement(my_aid, height, h), sig):
        return 0
    b = Block.objects.filter(height=height).first()
    if b is None:
        return 0
    if b.hash != h:
        _alarm("rewrite", who, f"{rc.get('name') or who} holds block {height} of this box with hash {h[:16]}…, "
                               f"but this box now has {b.hash[:16]}…: its ledger was rewritten after it was witnessed.")
        return 0
    if Witness.objects.filter(height=height, aid=who).exists():
        return 0
    Witness.objects.create(height=height, block_hash=h, aid=who, name=str(rc.get("name") or "")[:120], pub=pub,
                           sig=sig, at=_when(rc.get("at")) or now)
    return 1


def _when(v):
    try:
        d = datetime.datetime.fromisoformat(str(v))
        return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


def _alarm(kind, aid, detail):
    if not Alarm.objects.filter(kind=kind, aid=aid, detail=detail).exists():
        Alarm.objects.create(at=timezone.now(), kind=kind, aid=aid[:40], detail=detail)
        log.error("EasySign alarm (%s, %s): %s", kind, aid, detail)


def witness(t, now):
    """Check another server's block and sign that we saw it. → the witness signature to send, or None."""
    try:
        aid = str(t["aid"])
        hdr = {"v": 1, "aid": aid, "height": int(t["height"]), "at": str(t["at"]), "first": int(t["first"]),
               "last": int(t["last"]), "root": str(t["root"]), "prev": str(t["prev"])}
        h, pub, sig = str(t["hash"]), str(t["pub"]), str(t["sig"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (AID_RE.match(aid) and HEX64.match(h) and HEX64.match(pub) and HEX128.match(sig)
            and HEX64.match(hdr["root"]) and HEX64.match(hdr["prev"])):
        return None
    if ledger.header_hash(hdr) != h or not ledger.ed_ok(pub, bytes.fromhex(h), sig):
        return None                                      # TapTap checks this too: a bad one never reaches here
    name = str(t.get("name") or "")[:120]
    known = PeerBlock.objects.filter(aid=aid).order_by("height").first()
    if known and known.pub != pub:
        _alarm("key", aid, f"{name or aid} signed block {hdr['height']} with another key than the one this box knows "
                           "for it.")
        return None
    same = PeerBlock.objects.filter(aid=aid, height=hdr["height"]).first()
    if same:
        if same.hash != h:
            _alarm("fork", aid, f"{name or aid} showed two different blocks {hdr['height']}: {same.hash[:16]}… "
                                f"(seen {same.seen:%d %b %Y %H:%M}) and now {h[:16]}…. It rewrote its history.")
        return None
    before = PeerBlock.objects.filter(aid=aid, height=hdr["height"] - 1).first()
    if before and before.hash != hdr["prev"]:
        _alarm("fork", aid, f"Block {hdr['height']} of {name or aid} does not follow its block {hdr['height'] - 1} "
                            f"this box witnessed ({before.hash[:16]}…). It rewrote its history.")
        return None
    at = _when(hdr["at"]) or now
    PeerBlock.objects.create(aid=aid, name=name, height=hdr["height"], hash=h, prev=hdr["prev"], root=hdr["root"],
                             at=at, pub=pub, sig=sig, seen=now)
    _my_aid, priv, _pub = ledger.identity()
    return {"aid": aid, "height": hdr["height"], "hash": h, "sig": ledger.ed_sign(priv, ledger.witness_statement(
        aid, hdr["height"], h))}
