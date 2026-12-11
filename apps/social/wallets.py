"""Wallets kept on this box: made with a password, known by a nickname the box makes up, keys locked with the
owner's password. Signing happens here only for the moment the password is given; it is never stored."""
import datetime
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from . import crypto, ledger
from .models import Account, Mempool, Wallet

MIN_PASSWORD = 8
TRIES = 5


class WalletError(ValueError):
    pass


def _free_nickname():
    for _ in range(50):
        n = crypto.nickname()
        if not Wallet.objects.filter(nickname=n).exists() and not Account.objects.filter(nickname=n).exists():
            return n
    raise WalletError("Could not find a free nickname — try again.")


def create(password, role="person", user=None, announce=True):
    if len(password or "") < MIN_PASSWORD:
        raise WalletError(f"Choose a password of at least {MIN_PASSWORD} characters. It locks your wallet: "
                          "nobody can recover it for you.")
    priv, pub, _, _ = crypto.new_keys()
    w = Wallet.objects.create(pub=pub, key_box=crypto.lock_key(priv, password), nickname=_free_nickname(),
                              role=role, user=user)
    if announce and ledger.Network.get().joined:
        ledger.submit(ledger.make_tx(priv, "profile", {"nickname": w.nickname}, ledger.next_nonce(pub)))
    return w


def login(nickname, password):
    w = Wallet.objects.filter(nickname__iexact=(nickname or "").strip()).first()
    if w is None:
        raise WalletError("No wallet with that nickname on this box.")
    if w.locked_until and w.locked_until > timezone.now():
        raise WalletError("Too many wrong passwords. Try again in 15 minutes.")
    if crypto.unlock_key(w.key_box, password or "") is None:
        w.failed += 1
        if w.failed >= TRIES:
            w.failed, w.locked_until = 0, timezone.now() + datetime.timedelta(minutes=15)
        w.save(update_fields=["failed", "locked_until", "updated"])
        raise WalletError("Wrong password.")
    w.failed, w.locked_until, w.last_seen = 0, None, timezone.now()
    w.save(update_fields=["failed", "locked_until", "last_seen", "updated"])
    return w


def key(w, password):
    k = crypto.unlock_key(w.key_box, password or "")
    if k is None:
        raise WalletError("Wrong password.")
    return k


def to_units(text):
    d = int(ledger.params().get("decimals", 2))
    try:
        v = Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        raise WalletError("Write the amount as a number, e.g. 12.50") from None
    units = v * (10 ** d)
    if units != units.to_integral_value() or units <= 0:
        raise WalletError(f"Amounts have at most {d} decimals and must be more than 0.")
    return int(units)


def resolve(to):
    """A receiver: a nickname, an anon-… id, or a 64-character public key."""
    to = (to or "").strip()
    if re.fullmatch(r"[0-9a-f]{64}", to):
        return to
    a = Account.objects.filter(nickname__iexact=to).first()
    if a:
        return a.pub
    w = Wallet.objects.filter(nickname__iexact=to).first()
    if w:
        return w.pub
    if to.startswith("anon-"):
        for a in Account.objects.all().only("pub"):
            if crypto.account_id(a.pub) == to:
                return a.pub
    raise WalletError("Nobody with that nickname on the network yet.")


def send(w, password, to, amount, memo=""):
    priv = key(w, password)
    dest = resolve(to)
    if dest == w.pub:
        raise WalletError("That is your own wallet.")
    units = to_units(amount)
    fee = ledger.fee()
    if available(w.pub) < units + fee:
        raise WalletError(f"Not enough: you have {ledger.fmt(available(w.pub))}, sending costs "
                          f"{ledger.fmt(units)} + fee {ledger.fmt(fee)}.")
    tx = ledger.make_tx(priv, "transfer", {"to": dest, "amount": units, "memo": (memo or "")[:ledger.MAX_MEMO]},
                        ledger.next_nonce(w.pub))
    ledger.submit(tx)
    return tx


def available(pub):
    """Balance minus what waiting transactions will spend."""
    a = Account.objects.filter(pub=pub).first()
    bal = a.balance if a else 0
    fee = ledger.fee()
    for m in Mempool.objects.filter(sender=pub):
        body = m.tx.get("body", {})
        bal -= fee if m.tx.get("type") not in ledger.FREE else 0
        if m.tx.get("type") == "transfer":
            bal -= int(body.get("amount", 0))
    return bal
