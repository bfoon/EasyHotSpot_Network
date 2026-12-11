"""EHS Social ledger: fixed supply, fees, password-locked wallets, blocks, tamper repair, joining, branches."""
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.social import crypto, ledger, wallets
from apps.social.models import (Account, Block, JoinRequest, LedgerEntry, Mempool, Network, NodeKey, SocialSettings,
                                Validator, Wallet)

API = "/api/v1/social/"
SUPPLY = 1_000_000_000          # LBE
DEC = 2


def fast():
    s = SocialSettings.get()
    s.block_seconds = 0
    s.save()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="social", defaults={"enabled": True})
        invalidate()
        fast()
        self.boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")

    def create(self):
        self.client.force_login(self.boss)
        r = self.client.post(API + "admin/create", json.dumps({
            "name": "EHS Social", "supply": str(SUPPLY), "decimals": DEC, "fee": "0.05", "symbol": "LBE",
            "issuer_password": "issuer-pass-1", "node_name": "Easy Solutions box"}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.issuer = Wallet.objects.get(role="issuer")
        self.client.logout()

    def block(self):
        b = ledger.produce(force=True)
        self.assertIsNotNone(b)
        return b

    def wallet(self, pw="my-password-1"):
        w = wallets.create(pw)
        self.block()
        return w

    def pay(self, src, pw, dst, amount, memo=""):
        tx = wallets.send(src, pw, dst.nickname, amount, memo)
        self.block()
        return tx

    def bal(self, w):
        return Account.objects.get(pub=w.pub).balance


class GenesisAndWallets(Base):
    def test_one_fixed_supply_all_to_the_issuer(self):
        self.create()
        n = Network.get()
        self.assertEqual(n.params["supply"], SUPPLY * 100)
        self.assertEqual(self.bal(self.issuer), SUPPLY * 100)
        self.assertEqual(sum(Account.objects.values_list("balance", flat=True)), SUPPLY * 100)
        self.assertEqual(Validator.objects.count(), 1)
        self.assertTrue(n.joined)

    def test_wallets_get_a_made_up_nickname_and_a_password_locked_key(self):
        self.create()
        w = self.wallet()
        self.assertRegex(w.nickname, r"^[A-Z][a-z]+[A-Z][a-z]+-\d{4}$")
        self.assertNotIn(w.pub, json.dumps(w.key_box))
        self.assertIsNone(crypto.unlock_key(w.key_box, "wrong-password"))
        self.assertEqual(crypto.pub_of(crypto.unlock_key(w.key_box, "my-password-1")), w.pub)
        self.assertEqual(Account.objects.get(pub=w.pub).nickname, w.nickname)      # on the ledger, by nickname only
        with self.assertRaises(wallets.WalletError):
            wallets.create("short")

    def test_sending_pays_the_fee_to_the_box_that_made_the_block(self):
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "1000")
        self.assertEqual(self.bal(a), 1000 * 100)
        box = NodeKey.get().pub
        self.assertEqual(Account.objects.get(pub=box).balance, 5)                    # 0.05 LBE fee
        b = self.wallet()
        self.pay(a, "my-password-1", b, "10.25", "lunch")
        self.assertEqual(self.bal(b), 1025)
        self.assertEqual(self.bal(a), 100000 - 1025 - 5)
        self.assertEqual(sum(Account.objects.values_list("balance", flat=True)), SUPPLY * 100)   # nothing created
        self.assertEqual(LedgerEntry.objects.filter(account=b.pub, kind="transfer").first().memo, "lunch")

    def test_wrong_password_and_not_enough_money(self):
        self.create()
        a = self.wallet()
        with self.assertRaises(wallets.WalletError):
            wallets.send(self.issuer, "nope", a.nickname, "1")
        with self.assertRaises(wallets.WalletError):
            wallets.send(a, "my-password-1", self.issuer.nickname, "1")
        with self.assertRaises(wallets.WalletError):
            wallets.send(self.issuer, "issuer-pass-1", a.nickname, "0.001")          # more decimals than allowed

    def test_a_transaction_cannot_be_played_twice_or_forged(self):
        self.create()
        a = self.wallet()
        tx = wallets.send(self.issuer, "issuer-pass-1", a.nickname, "5")
        self.block()
        with self.assertRaises(ledger.TxError):
            ledger.submit(tx)                                                        # same nonce again
        forged = dict(tx, body={**tx["body"], "amount": 10 ** 9})
        with self.assertRaises(ledger.TxError):
            ledger.check_tx_form(forged)
        k = crypto.unlock_key(a.key_box, "my-password-1")
        steal = ledger.make_tx(k, "transfer", {"to": a.pub, "amount": 1}, 0)
        steal["from"] = self.issuer.pub                                              # signed by the wrong key
        with self.assertRaises(ledger.TxError):
            ledger.check_tx_form(steal)

    def test_login_locks_after_wrong_passwords(self):
        self.create()
        a = self.wallet()
        for _ in range(5):
            with self.assertRaises(wallets.WalletError):
                wallets.login(a.nickname, "bad")
        with self.assertRaisesMessage(wallets.WalletError, "Too many"):
            wallets.login(a.nickname, "my-password-1")


class TamperRepair(Base):
    def test_a_changed_balance_is_rejected_and_rebuilt(self):
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "50")
        Account.objects.filter(pub=a.pub).update(balance=10 ** 12)                  # someone edits the database
        r = ledger.check()
        self.assertFalse(r["state_ok"])
        self.assertTrue(r["repaired"])
        self.assertEqual(self.bal(a), 5000)
        self.assertIn("balances were changed", Network.get().last_repair)

    def test_a_changed_block_is_dropped_and_the_good_chain_kept(self):
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "50")
        b = Block.objects.get(main=True, height=2)
        txs = b.txs
        txs[0]["body"]["amount"] = 999999999                                         # rewrite history on this box
        Block.objects.filter(pk=b.pk).update(txs=txs)
        r = ledger.check()
        self.assertEqual(r["bad_height"], 2)
        self.assertTrue(r["repaired"])
        self.assertFalse(Block.objects.filter(height=2).exists())                   # fetched again from other boxes
        self.assertEqual(Account.objects.filter(pub=a.pub).first().balance, 0)
        self.assertIn("altered", Network.get().last_repair)


class TwoBoxes(Base):
    """A second box joins from the first box's blocks (as they would come over the network)."""

    def export(self):
        return [b.as_dict() for b in Block.objects.filter(main=True).order_by("height")]

    def test_join_copy_check_and_admit(self):
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "75")
        chain_a = self.export()
        authority_priv = ledger.node_priv()
        # --- box B: empty, takes block 0, then every block — each one checked
        for m in (Block, Account, Validator, Mempool, LedgerEntry):
            m.objects.all().delete()
        NodeKey.objects.all().delete()
        n = Network.get()
        n.genesis, n.joined, n.params = "", False, {}
        n.save()
        ledger.adopt_genesis(chain_a[0])
        for b in chain_a[1:]:
            self.assertEqual(ledger.receive(b), "added")
        self.assertEqual(self.bal(a), 7500)
        bad = dict(chain_a[-1], hash="f" * 64)
        with self.assertRaises(ledger.BlockError):
            ledger.receive(dict(bad, height=99, prev=chain_a[-1]["hash"]))
        # --- B asks to validate; the authority admits it
        k = ledger.ensure_node("Box B", "http://b.example")
        ledger.submit(ledger.make_tx(ledger.node_priv(), "node_request", {"name": "Box B", "url": "http://b.example"}, 0))
        b_key = NodeKey.get()
        # B is not a validator yet: it cannot make blocks
        self.assertIsNone(ledger.produce(force=True))
        # the authority's block (made with A's key) carries the request and the approval
        req = Mempool.objects.get().tx
        approve = ledger.make_tx(authority_priv, "node_approve", {"pub": k.pub}, ledger.next_nonce(crypto.pub_of(authority_priv)) + 1)
        h = ledger.head()
        vs = sorted(Validator.objects.values_list("pub", flat=True))
        txs = [req]
        hdr = {"height": h.height + 1, "prev": h.hash, "ts": int(time.time()), "proposer": vs[0],
               "difficulty": 2 if vs[(h.height + 1) % 1] == vs[0] else 1, "txroot": ledger.txroot(txs)}
        blk = {**hdr, "hash": ledger.block_hash(hdr), "txs": txs}
        blk["sig"] = crypto.sign(authority_priv, bytes.fromhex(blk["hash"]))
        self.assertEqual(ledger.receive(blk), "added")
        self.assertTrue(JoinRequest.objects.filter(pub=b_key.pub).exists())
        approve = ledger.make_tx(authority_priv, "node_approve", {"pub": b_key.pub}, Account.objects.get(pub=crypto.pub_of(authority_priv)).nonce)
        h = ledger.head()
        txs = [approve]
        hdr = {"height": h.height + 1, "prev": h.hash, "ts": int(time.time()), "proposer": vs[0], "difficulty": 2,
               "txroot": ledger.txroot(txs)}
        blk = {**hdr, "hash": ledger.block_hash(hdr), "txs": txs}
        blk["sig"] = crypto.sign(authority_priv, bytes.fromhex(blk["hash"]))
        self.assertEqual(ledger.receive(blk), "added")
        self.assertEqual(Validator.objects.count(), 2)
        self.assertTrue(ledger.is_validator())

    def test_the_heavier_branch_wins(self):
        self.create()
        a = self.wallet()
        h = ledger.head()
        # two competing next blocks: an out-of-turn one (difficulty 1) and the in-turn one (2) on another branch
        me = NodeKey.get().pub
        priv = ledger.node_priv()

        def mk(parent, txs, ts):
            hdr = {"height": parent["height"] + 1, "prev": parent["hash"], "ts": ts, "proposer": me, "difficulty": 2,
                   "txroot": ledger.txroot(txs)}
            b = {**hdr, "hash": ledger.block_hash(hdr), "txs": txs}
            b["sig"] = crypto.sign(priv, bytes.fromhex(b["hash"]))
            return b
        pay1 = ledger.make_tx(crypto.unlock_key(self.issuer.key_box, "issuer-pass-1"), "transfer", {"to": a.pub, "amount": 100}, ledger.next_nonce(self.issuer.pub))
        pay2 = ledger.make_tx(crypto.unlock_key(self.issuer.key_box, "issuer-pass-1"), "transfer", {"to": a.pub, "amount": 999}, ledger.next_nonce(self.issuer.pub))
        x1 = mk(h.as_dict(), [pay1], h.ts + 1)
        self.assertEqual(ledger.receive(x1), "added")
        self.assertEqual(self.bal(a), 100)
        y1 = mk(h.as_dict(), [pay2], h.ts + 2)                    # a rival branch, same weight: ignored for now
        self.assertEqual(ledger.receive(y1), "side")
        y2 = mk(y1, [], h.ts + 3)                                 # …now heavier: everyone switches to it
        self.assertEqual(ledger.receive(y2), "reorg")
        self.assertEqual(self.bal(a), 999)
        self.assertEqual(sum(Account.objects.values_list("balance", flat=True)), SUPPLY * 100)


class Pages(Base):
    def test_wallet_page_api_and_network_page(self):
        self.create()
        c = self.client
        self.assertEqual(c.get("/social/").status_code, 200)                         # open to anyone on the network
        self.assertEqual(c.get("/social/network/").status_code, 302)                 # administrators only
        from django.test import Client
        web = Client(enforce_csrf_checks=True)
        web.get("/social/")
        tok = web.cookies.get("ehs_csrf") or web.cookies.get("csrftoken")
        h = {"HTTP_X_CSRFTOKEN": tok.value if tok else ""}
        r = web.post(API + "wallet/new", json.dumps({"password": "pass-word-9"}), content_type="application/json", **h)
        self.assertEqual(r.status_code, 200, r.content)
        nick = r.json()["wallet"]["nickname"]
        self.block()
        self.assertEqual(web.get(API + "wallet/me").json()["wallet"]["nickname"], nick)
        r = web.post(API + "wallet/send", json.dumps({"to": self.issuer.nickname, "amount": "1", "password": "pass-word-9"}),
                     content_type="application/json", **h)
        self.assertIn("Not enough", r.json()["error"])
        chain = c.get(API + "chain").json()
        self.assertEqual(chain["supply_text"], "1,000,000,000.00 LBE")
        self.assertEqual(chain["fee_text"], "0.05 LBE")
        self.assertEqual(c.get(API + "p2p/info").json()["genesis"], Network.get().genesis)
        self.assertEqual(len(c.get(API + "p2p/blocks?from=0").json()), Block.objects.filter(main=True).count())
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get("/social/network/").status_code, 200)

    def test_module_off(self):
        Module.objects.filter(key="social").update(enabled=False)
        invalidate()
        self.assertEqual(self.client.get("/social/").status_code, 404)


class FakeTapTap:
    """Stands in for TapTap's /api/appliance/v1/social-relay/ (core/social_relay.py), in memory."""

    def __init__(self):
        self.store, self.txs, self.nodes, self.calls = {}, [], {}, []

    def __call__(self, path, body):
        self.calls.append(path)
        return getattr(self, path)(body)

    def hello(self, b):
        assert crypto.verify(b["node"], bytes.fromhex(crypto.sha({"node": b["node"], "chain": b["chain"], "ts": b["ts"]})), b["sig"])
        for blk in b["blocks"]:
            self.store[blk["hash"]] = blk
        seen = {t["hash"] for _, t in self.txs}
        self.txs += [(b["node"], t) for t in b["txs"] if t["hash"] not in seen]
        self.nodes[b["node"]] = {k: b[k] for k in ("name", "height", "td", "head")} | {"pub": b["node"], "seen": "2026-12-11T00:00:00+00:00"}
        have = [h for h, x in b["locator"] if x in self.store]
        after = b["after"]
        txs = [t for i, (n, t) in enumerate(self.txs) if i >= max(after, 0) and n != b["node"]] if after >= 0 else []
        return {"send_from": (max(have) + 1) if have else 0, "txs": txs, "last": len(self.txs), "stored": len(b["blocks"]),
                "nodes": [v for k, v in self.nodes.items() if k != b["node"]], "refused": []}

    def blocks(self, b):
        head = b.get("head") or max(self.nodes.values(), key=lambda x: x["td"])["head"]
        path, cur = [], self.store.get(head)
        while cur:
            path.append(cur)
            cur = self.store.get(cur["prev"])
        path.reverse()
        return {"blocks": [x for x in path if x["height"] >= b["from"]][:b.get("limit", 100)], "height": len(path) - 1}

    def networks(self, b):
        return {"networks": []}


class ThroughTapTap(Base):
    """Boxes behind NAT reach each other through TapTap (apps/social/relay.py)."""

    def setUp(self):
        super().setUp()
        from apps.taptap.models import TapTapLink
        t = TapTapLink.get()
        t.enabled, t.token, t.base_url = True, "ttl_test", "https://taptap.test"
        t.save()
        self.tt = FakeTapTap()
        p = mock.patch("apps.social.relay._call", self.tt)
        p.start()
        self.addCleanup(p.stop)

    def to_box_b(self):
        """Throw this box's ledger away and keep block 0 only: it is now another box that has just joined."""
        chain = [b.as_dict() for b in Block.objects.filter(main=True).order_by("height")]
        for m in (Block, Account, Validator, Mempool, LedgerEntry, JoinRequest):
            m.objects.all().delete()
        NodeKey.objects.all().delete()
        n = Network.get()
        n.genesis, n.joined, n.params = "", False, {}
        n.save()
        SocialSettings.objects.update(relay_after=-1)
        return chain

    def test_hands_in_its_chain_and_takes_transactions(self):
        from apps.social import relay
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "75")
        r = relay.exchange()
        self.assertEqual(r["sent"], ledger.head().height + 1)                       # TapTap had nothing
        self.assertEqual(set(self.tt.store), set(Block.objects.filter(main=True).values_list("hash", flat=True)))
        self.assertEqual(relay.exchange()["sent"], 0)                                # nothing twice
        self.assertTrue(SocialSettings.get().relay_ok)
        # a transaction signed on another box arrives through TapTap
        w = wallets.create("other-box-pass", announce=False)
        tx = ledger.make_tx(wallets.key(w, "other-box-pass"), "profile", {"nickname": w.nickname}, 0)
        self.tt.txs.append(("someone-else", tx))
        relay.exchange()
        self.assertTrue(Mempool.objects.filter(hash=tx["hash"]).exists())

    def test_a_box_catches_up_from_taptap(self):
        from apps.social import relay
        self.create()
        a = self.wallet()
        self.pay(self.issuer, "issuer-pass-1", a, "75")
        relay.exchange()
        head_a = ledger.head()
        self.tt.nodes["box-a"] = {"pub": "a" * 64, "name": "Box A", "height": head_a.height, "td": head_a.td,
                                  "head": head_a.hash, "seen": "2026-12-11T00:00:00+00:00"}
        chain = self.to_box_b()
        ledger.adopt_genesis(chain[0])
        ledger.ensure_node("Box B")
        r = relay.exchange()
        self.assertEqual(r["added"], len(chain) - 1)
        self.assertEqual(ledger.head().hash, head_a.hash)
        self.assertEqual(self.bal(a), 7500)
        self.assertEqual([x["name"] for x in SocialSettings.get().relay_nodes if x["pub"] == "a" * 64], ["Box A"])

    def test_join_through_taptap(self):
        from apps.social import relay
        self.create()
        relay.exchange()
        head_a = ledger.head()
        self.tt.nodes["box-a"] = {"pub": "a" * 64, "name": "Box A", "height": head_a.height, "td": head_a.td,
                                  "head": head_a.hash, "seen": "2026-12-11T00:00:00+00:00"}
        chain = self.to_box_b()
        self.client.force_login(self.boss)
        r = self.client.post(API + "admin/join", json.dumps({"chain": chain[0]["hash"], "node_name": "Box B (Serrekunda)"}),
                             content_type="application/json", HTTP_X_CSRFTOKEN="x")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Network.get().genesis, chain[0]["hash"])
        self.assertEqual(ledger.head().hash, head_a.hash)
        req = [t for _, t in self.tt.txs if t["type"] == "node_request"]
        self.assertEqual(req[0]["body"]["name"], "Box B (Serrekunda)")
        st = self.client.get(API + "admin/status").json()["relay"]
        self.assertTrue(st["connected"] and st["on"] and st["ok"])

    def test_off_or_not_connected(self):
        from apps.social import relay
        from apps.taptap.models import TapTapLink
        self.create()
        SocialSettings.objects.update(relay=False)
        self.assertIsNone(relay.exchange())
        SocialSettings.objects.update(relay=True)
        TapTapLink.objects.update(enabled=False)
        self.assertIsNone(relay.exchange())
        self.assertEqual(self.tt.calls, [])
