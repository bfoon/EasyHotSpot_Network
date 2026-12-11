"""
EHS Social — a network of EasyHotSpot boxes sharing one tamper-proof ledger (first version: LBE wallets).

What lives where:
  * **Block / Tx** — the chain itself, the only truth. Every box keeps a full copy. Blocks are chained by hash and
    signed by the box that made them; transactions are signed by their account. A copy changed on any box fails
    the check, is thrown away and fetched again from the other boxes.
  * **Everything else** (balances, nicknames, validators…) is *state*: worked out by replaying the
    chain, and rebuilt from it whenever the chain changes or the state is found altered.
  * **Network / NodeKey / Peer / LocalAccount / SocialSettings** are this box's own settings and keys.

Amounts are whole "units"; the network's creator sets how many units make one LBE (decimals), the one fixed
supply (all of it given to the issuer wallet in block 0 — no more can ever be made) and the fee each transaction
pays to the box that puts it in a block.
"""
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

class Network(SingletonModel):
    name = models.CharField(max_length=80, blank=True)
    chain_id = models.CharField(max_length=64, blank=True)
    genesis = models.CharField(max_length=64, blank=True, help_text="Hash of block 0")
    authority = models.CharField(max_length=64, blank=True, help_text="Public key that admits new validator boxes")
    issuer = models.CharField(max_length=64, blank=True, help_text="Public key of the LBE issuer wallet")
    params = models.JSONField(default=dict, blank=True, help_text="From block 0: symbol, decimals, supply, fee")
    joined = models.BooleanField(default=False)
    state_hash = models.CharField(max_length=64, blank=True, help_text="Fingerprint of the state at the head")
    checked_at = models.DateTimeField(null=True, blank=True)
    last_repair = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "EHS Social network"


class NodeKey(SingletonModel):
    """This box's own identity on the network."""
    pub = models.CharField(max_length=64, blank=True)
    priv_enc = models.TextField(blank=True)
    name = models.CharField(max_length=80, blank=True)
    url = models.CharField(max_length=200, blank=True, help_text="Where other boxes reach this one (https://…)")


class SocialSettings(SingletonModel):
    open_signup = models.BooleanField(default=True, verbose_name="Anyone may make a wallet on this box")
    block_seconds = models.PositiveIntegerField(default=5, verbose_name="Seconds between blocks when there is work")
    # TapTap relay: boxes behind carrier NAT reach each other through TapTap (apps/social/relay.py)
    relay = models.BooleanField(default=True, verbose_name="Reach the other boxes through TapTap (when connected)")
    relay_after = models.BigIntegerField(default=-1, help_text="Last relayed transaction seen")
    relay_at = models.DateTimeField(null=True, blank=True)
    relay_ok = models.BooleanField(default=False)
    relay_note = models.CharField(max_length=200, blank=True)
    relay_nodes = models.JSONField(default=list, blank=True, help_text="Boxes of this network TapTap saw lately")


class Peer(BaseModel):
    url = models.CharField(max_length=200, unique=True)
    node = models.CharField(max_length=64, blank=True)
    name = models.CharField(max_length=80, blank=True)
    height = models.BigIntegerField(default=0)
    ok = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["url"]


class Block(models.Model):
    hash = models.CharField(max_length=64, primary_key=True)
    height = models.BigIntegerField(db_index=True)
    prev = models.CharField(max_length=64, db_index=True)
    ts = models.BigIntegerField()
    proposer = models.CharField(max_length=64)
    difficulty = models.PositiveSmallIntegerField(default=1)
    td = models.BigIntegerField(default=0, help_text="Total difficulty up to here (the heaviest chain wins)")
    txroot = models.CharField(max_length=64)
    sig = models.CharField(max_length=128)
    txs = models.JSONField(default=list)
    main = models.BooleanField(default=False, db_index=True)
    received = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["height"]

    def header(self):
        return {"height": self.height, "prev": self.prev, "ts": self.ts, "proposer": self.proposer,
                "difficulty": self.difficulty, "txroot": self.txroot}

    def as_dict(self):
        return {**self.header(), "hash": self.hash, "sig": self.sig, "txs": self.txs}


class Mempool(models.Model):
    """Signed transactions waiting for a block."""
    hash = models.CharField(max_length=64, primary_key=True)
    tx = models.JSONField()
    sender = models.CharField(max_length=64, db_index=True)
    nonce = models.BigIntegerField()
    received = models.DateTimeField(default=timezone.now)
    error = models.CharField(max_length=200, blank=True)


class Wallet(BaseModel):
    """A wallet kept on this box. Its private key is encrypted with the owner's password (scrypt + AES-256-GCM):
    the box stores only ciphertext and cannot move the money. Forget the password and the wallet is lost —
    unless its key was exported. People sign in with the nickname the box made up for them."""
    pub = models.CharField(max_length=64, unique=True)
    key_box = models.JSONField(help_text="The encrypted private key")
    nickname = models.CharField(max_length=40, unique=True)
    role = models.CharField(max_length=10, default="person", choices=[("person", "Person"), ("issuer", "LBE issuer")])
    user = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="wallets")
    last_seen = models.DateTimeField(null=True, blank=True)
    failed = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)


# ───────────────────────────── state (rebuilt from the chain)
class Account(models.Model):
    pub = models.CharField(max_length=64, primary_key=True)
    nickname = models.CharField(max_length=40, blank=True)
    balance = models.BigIntegerField(default=0)
    nonce = models.BigIntegerField(default=0)
    since = models.BigIntegerField(default=0)


class Validator(models.Model):
    pub = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=80, blank=True)
    url = models.CharField(max_length=200, blank=True)
    since = models.BigIntegerField(default=0)


class JoinRequest(models.Model):
    pub = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=80, blank=True)
    url = models.CharField(max_length=200, blank=True)
    at = models.BigIntegerField(default=0)


class LedgerEntry(models.Model):
    """Every movement of LBE, per account — for the wallet history (rebuilt with the state)."""
    id = models.BigAutoField(primary_key=True)
    account = models.CharField(max_length=64, db_index=True)
    amount = models.BigIntegerField()
    kind = models.CharField(max_length=16)
    other = models.CharField(max_length=64, blank=True)
    memo = models.CharField(max_length=200, blank=True)
    tx = models.CharField(max_length=64, blank=True)
    height = models.BigIntegerField(default=0)
    at = models.BigIntegerField(default=0)

    class Meta:
        ordering = ["-height", "-id"]
