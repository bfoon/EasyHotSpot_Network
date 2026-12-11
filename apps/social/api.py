"""EHS Social API — /api/v1/social/…

p2p/…      box to box (open: everything in it is signed and checked)
wallet/…   people with a wallet on this box (their own sign-in: nickname + password, no account on the box)
chain/…    the public explorer
admin/…    the box's administrators: create or join a network, admit boxes, peers, the tamper check
"""
import functools
import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of

from . import crypto, ledger, p2p, relay, wallets
from .models import (Account, Block, JoinRequest, LedgerEntry, Mempool, Network, NodeKey, Peer, SocialSettings,
                     Validator, Wallet)

SESSION = "ehs_social_wallet"


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}


def endpoint(*methods, who="anyone"):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            if request.method not in methods:
                return JsonResponse({"error": "method not allowed"}, status=405)
            if who == "wallet":
                w = Wallet.objects.filter(pk=request.session.get(SESSION)).first()
                if w is None:
                    return JsonResponse({"error": "Open your wallet first."}, status=401)
                request.wallet = w
            if who == "admin":
                u = request.user
                if not (u.is_authenticated and role_of(u) in ("admin", "superadmin")):
                    return JsonResponse({"error": "Only an administrator of this box can do that."}, status=403)
                if request.method != "GET":
                    from django.middleware.csrf import CsrfViewMiddleware
                    if CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {}) is not None:
                        return JsonResponse({"error": "The page is out of date — reload it."}, status=403)
            if who == "wallet" and request.method != "GET":
                from django.middleware.csrf import CsrfViewMiddleware
                if CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {}) is not None:
                    return JsonResponse({"error": "The page is out of date — reload it."}, status=403)
            try:
                out = fn(request, *a, **kw)
            except (wallets.WalletError, ledger.TxError, ledger.BlockError) as e:
                return JsonResponse({"error": str(e)}, status=400)
            return out if isinstance(out, JsonResponse) else JsonResponse(out, safe=False)
        return view
    return deco


def _poke(tx=None, block=None):
    """Something new: make a block soon, and tell the other boxes."""
    from . import tasks
    if tx is not None:
        tasks.spread_tx.delay(tx)
    tasks.tick.delay()


# ------------------------------------------------------------------ box to box
@endpoint("GET")
def p2p_info(request):
    return p2p.info()


@endpoint("GET")
def p2p_blocks(request):
    return p2p.blocks_from(request.GET.get("from") or 0, request.GET.get("limit") or p2p.PAGE)


@endpoint("POST")
def p2p_block(request):
    if not Network.get().joined:
        return JsonResponse({"error": "not on a network"}, status=409)
    b = _body(request)
    try:
        r = ledger.receive(b)
    except ledger.BlockError as e:
        if str(e) == "unknown parent":
            from . import tasks
            tasks.sync.delay()
            return JsonResponse({"result": "behind — syncing"}, status=202)
        raise
    if r in ("added", "reorg"):
        from . import tasks
        tasks.spread_block.delay(b)
    return {"result": r}


@endpoint("POST")
def p2p_tx(request):
    if not Network.get().joined:
        return JsonResponse({"error": "not on a network"}, status=409)
    tx = _body(request)
    fresh = not Mempool.objects.filter(hash=str(tx.get("hash", ""))[:64]).exists()
    r = ledger.submit(tx)
    if fresh:
        _poke(tx)
    return {"result": r}


# ------------------------------------------------------------------ explorer
def _acct_json(a):
    return {"pub": a.pub, "id": crypto.account_id(a.pub), "nickname": a.nickname, "balance": a.balance,
            "balance_text": ledger.fmt(a.balance), "nonce": a.nonce}


def _tx_json(t, height=None):
    b = t.get("body", {})
    a = Account.objects.filter(pub=t["from"]).first()
    to = Account.objects.filter(pub=b.get("to")).first() if b.get("to") else None
    return {"hash": t["hash"], "type": t["type"], "from": t["from"], "from_name": a.nickname if a else crypto.account_id(t["from"]),
            "to": b.get("to"), "to_name": (to.nickname if to else crypto.account_id(b["to"])) if b.get("to") else "",
            "amount": b.get("amount"), "amount_text": ledger.fmt(b["amount"]) if isinstance(b.get("amount"), int) else "",
            "memo": b.get("memo", ""), "ts": t["ts"], "height": height}


@endpoint("GET")
def chain(request):
    n = Network.get()
    h = ledger.head()
    issuer = Account.objects.filter(pub=n.issuer).first()
    circulating = sum(Account.objects.exclude(pub=n.issuer).values_list("balance", flat=True))
    return {"joined": n.joined, "network": n.name, "params": n.params, "height": h.height if h else -1,
            "head": h.hash if h else "", "genesis": n.genesis, "checked": n.checked_at.isoformat() if n.checked_at else None,
            "last_repair": n.last_repair, "fee_text": ledger.fmt(ledger.fee()) if n.joined else "",
            "supply_text": ledger.fmt(int(n.params.get("supply", 0))) if n.joined else "",
            "issuer": _acct_json(issuer) if issuer else None, "circulating_text": ledger.fmt(circulating) if n.joined else "",
            "accounts": Account.objects.count(), "waiting": Mempool.objects.count(),
            "validators": [{"pub": v.pub, "name": v.name, "url": v.url, "since": v.since,
                            "blocks": Block.objects.filter(main=True, proposer=v.pub).count()} for v in Validator.objects.all()],
            "blocks": [{"height": b.height, "hash": b.hash, "ts": b.ts, "txs": len(b.txs), "difficulty": b.difficulty,
                        "proposer": (Validator.objects.filter(pub=b.proposer).values_list("name", flat=True).first() or b.proposer[:10])}
                       for b in Block.objects.filter(main=True).order_by("-height")[:25]]}


@endpoint("GET")
def block(request, height):
    b = Block.objects.filter(main=True, height=height).first()
    if b is None:
        return JsonResponse({"error": "no such block"}, status=404)
    return {**b.as_dict(), "td": b.td, "transactions": [_tx_json(t, b.height) for t in b.txs]}


@endpoint("GET")
def account(request, ref):
    try:
        pub = wallets.resolve(ref)
    except wallets.WalletError as e:
        return JsonResponse({"error": str(e)}, status=404)
    a = Account.objects.filter(pub=pub).first()
    if a is None:
        return JsonResponse({"error": "no such account yet"}, status=404)
    return {**_acct_json(a), "history": [_entry_json(e) for e in LedgerEntry.objects.filter(account=pub)[:50]]}


def _entry_json(e):
    other = Account.objects.filter(pub=e.other).values_list("nickname", flat=True).first() if e.other else ""
    return {"amount": e.amount, "amount_text": ledger.fmt(abs(e.amount)), "kind": e.kind, "other": e.other,
            "other_name": other or (crypto.account_id(e.other) if e.other else ""), "memo": e.memo, "tx": e.tx,
            "height": e.height, "at": e.at}


# ------------------------------------------------------------------ wallets
def _wallet_json(w):
    a = Account.objects.filter(pub=w.pub).first()
    pending = [_tx_json(m.tx) for m in Mempool.objects.filter(sender=w.pub).order_by("nonce")]
    incoming = [_tx_json(m.tx) for m in Mempool.objects.all() if m.tx.get("body", {}).get("to") == w.pub]
    return {"nickname": w.nickname, "pub": w.pub, "id": crypto.account_id(w.pub), "role": w.role,
            "balance": a.balance if a else 0, "balance_text": ledger.fmt(a.balance if a else 0),
            "available_text": ledger.fmt(wallets.available(w.pub)), "fee_text": ledger.fmt(ledger.fee()),
            "on_chain": bool(a and a.nickname), "pending": pending, "incoming": incoming,
            "history": [_entry_json(e) for e in LedgerEntry.objects.filter(account=w.pub)[:100]],
            "decimals": int(ledger.params().get("decimals", 2)), "symbol": ledger.params().get("symbol", "LBE")}


@endpoint("POST")
def wallet_new(request):
    if not Network.get().joined:
        return JsonResponse({"error": "This box is not on the EHS Social network yet."}, status=409)
    if not SocialSettings.get().open_signup:
        return JsonResponse({"error": "New wallets are not made on this box."}, status=403)
    p = _body(request)
    from django.middleware.csrf import CsrfViewMiddleware
    if CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {}) is not None:
        return JsonResponse({"error": "The page is out of date — reload it."}, status=403)
    w = wallets.create(p.get("password", ""))
    request.session.cycle_key()
    request.session[SESSION] = str(w.pk)
    _poke()
    return {"wallet": _wallet_json(w)}


@endpoint("POST")
def wallet_login(request):
    p = _body(request)
    w = wallets.login(p.get("nickname", ""), p.get("password", ""))
    request.session.cycle_key()
    request.session[SESSION] = str(w.pk)
    return {"wallet": _wallet_json(w)}


@endpoint("POST")
def wallet_logout(request):
    request.session.pop(SESSION, None)
    return {"ok": True}


@endpoint("GET", who="wallet")
def wallet_me(request):
    return {"wallet": _wallet_json(request.wallet)}


@endpoint("POST", who="wallet")
def wallet_send(request):
    p = _body(request)
    tx = wallets.send(request.wallet, p.get("password", ""), p.get("to", ""), p.get("amount", ""), p.get("memo", ""))
    _poke(tx)
    return {"tx": _tx_json(tx), "wallet": _wallet_json(request.wallet)}


@endpoint("POST", who="wallet")
def wallet_export(request):
    k = wallets.key(request.wallet, _body(request).get("password", ""))
    return {"private_key": k, "pub": request.wallet.pub}


def qr(request, ref):
    """A QR code of a wallet's nickname, to be scanned by a sender."""
    import io
    import qrcode
    from django.http import HttpResponse
    a = Account.objects.filter(nickname=ref[:40]).first() or Wallet.objects.filter(nickname=ref[:40]).first()
    if a is None:
        return JsonResponse({"error": "unknown"}, status=404)
    buf = io.BytesIO()
    qrcode.make(f"ehs-lbe:{a.nickname}", box_size=8, border=2).save(buf, format="PNG")
    r = HttpResponse(buf.getvalue(), content_type="image/png")
    r["Cache-Control"] = "public, max-age=86400"
    return r


@endpoint("GET")
def lookup(request):
    q = (request.GET.get("q") or "").strip()
    if len(q) < 2:
        return {"people": []}
    rows = Account.objects.filter(nickname__icontains=q).exclude(nickname="")[:10]
    return {"people": [{"nickname": a.nickname, "id": crypto.account_id(a.pub), "pub": a.pub} for a in rows]}


# ------------------------------------------------------------------ administration
@endpoint("GET", who="admin")
def admin_status(request):
    k = NodeKey.get()
    return {"node": {"pub": k.pub, "name": k.name, "url": k.url}, "validator": ledger.is_validator(),
            "authority": bool(k.pub) and Network.get().authority == k.pub,
            "requests": [{"pub": r.pub, "name": r.name, "url": r.url, "at": r.at} for r in JoinRequest.objects.all()],
            "peers": [{"id": str(p.pk), "url": p.url, "name": p.name, "height": p.height, "ok": p.ok, "note": p.note,
                       "seen": p.last_seen.isoformat() if p.last_seen else None} for p in Peer.objects.all()],
            "issuer_wallets": [{"nickname": w.nickname} for w in Wallet.objects.filter(role="issuer")],
            "settings": {"open_signup": SocialSettings.get().open_signup, "block_seconds": SocialSettings.get().block_seconds},
            "relay": relay.status()}


@endpoint("POST", who="admin")
def admin_create(request):
    p = _body(request)
    name = (p.get("name") or "").strip()[:80] or "EHS Social"
    decimals = max(0, min(int(p.get("decimals") or 2), 8))
    try:
        supply = int(str(p.get("supply") or "0").replace(",", "")) * 10 ** decimals
        fee_units = round(float(p.get("fee") or 0) * 10 ** decimals)
    except ValueError:
        raise wallets.WalletError("Supply and fee must be numbers.") from None
    if supply <= 0:
        raise wallets.WalletError("Set the total supply (the one big number).")
    issuer = wallets.create(p.get("issuer_password", ""), role="issuer", user=request.user, announce=False)
    try:
        ledger.create_network(name, issuer.pub, issuer.nickname, supply, decimals, fee_units,
                              (p.get("symbol") or "LBE").strip()[:8].upper(), p.get("node_name") or "", p.get("url") or "")
    except Exception:
        issuer.delete()
        raise
    audit(request, "social.network_create", Network.get(), supply=supply)
    return {"ok": True, "issuer": issuer.nickname}


@endpoint("POST", who="admin")
def admin_join(request):
    p = _body(request)
    try:
        if p.get("chain"):
            relay.join(p["chain"], p.get("node_name") or "")
        else:
            p2p.join(p.get("url") or "", p.get("node_name") or "", p.get("my_url") or "")
    except relay.RelayError as e:
        raise ledger.BlockError(str(e)) from None
    except Exception as e:
        if not isinstance(e, (ledger.BlockError, ledger.TxError)):
            raise ledger.BlockError(f"Could not reach that box: {e}") from None
        raise
    audit(request, "social.network_join", Network.get(), url=p.get("url") or "", chain=p.get("chain") or "")
    return {"ok": True}


@endpoint("POST", who="admin")
def admin_action(request):
    p = _body(request)
    act = p.get("action")
    if act in ("approve", "remove"):
        k = NodeKey.get()
        if Network.get().authority != k.pub:
            raise ledger.TxError("Only the box that created the network admits or removes boxes.")
        tx = ledger.make_tx(ledger.node_priv(), "node_approve" if act == "approve" else "node_remove",
                            {"pub": p.get("pub", "")}, ledger.next_nonce(k.pub))
        ledger.submit(tx)
        _poke(tx)
    elif act == "peer_add":
        url = (p.get("url") or "").strip().rstrip("/")
        if not url:
            raise ledger.BlockError("Give the other box's address.")
        Peer.objects.get_or_create(url=url[:200])
        from . import tasks
        tasks.sync.delay()
    elif act == "peer_remove":
        Peer.objects.filter(pk=p.get("id")).delete()
    elif act == "node":
        ledger.ensure_node((p.get("name") or "")[:80], (p.get("url") or "")[:200])
    elif act == "settings":
        s = SocialSettings.get()
        s.open_signup = bool(p.get("open_signup", s.open_signup))
        s.block_seconds = max(2, min(int(p.get("block_seconds") or s.block_seconds), 600))
        if "relay" in p:
            s.relay = bool(p["relay"])
        s.save()
    elif act == "check":
        r = ledger.check()
        return {"report": r}
    elif act == "sync":
        r = relay.exchange() or {}
        return {"added": p2p.sync_all() + r.get("added", 0), "relay": r}
    elif act == "relay_networks":
        try:
            return {"networks": relay.networks()}
        except relay.RelayError as e:
            raise ledger.BlockError(str(e)) from None
    else:
        raise ledger.BlockError("Unknown action.")
    audit(request, f"social.{act}", Network.get())
    return {"ok": True}
