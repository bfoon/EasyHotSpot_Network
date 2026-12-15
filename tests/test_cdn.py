"""TapTap CDN on the box: files kept encrypted (keys in memory only), filled from the fastest sources when the line is
quiet with every piece checked against TapTap's fingerprint, served to its customers and to other boxes only with
TapTap's tickets, receipts signed for what other boxes gave, the update cache shared, the updater fed (apps/cdn)."""
import hashlib
import http.server
import importlib.util
import json
import os
import shutil
import socketserver
import tempfile
import threading
import time
import urllib.error
import urllib.request
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from apps.cdn import core as K
from apps.cdn import crypto as C
from apps.cdn import fill as Fill
from apps.cdn import public, server
from apps.cdn.models import CdnObject, CdnReceipt, CdnServed, CdnSettings, CdnTransfer

KEYS = tempfile.mkdtemp(prefix="cdn-keys-")


def data_of(n, seed=1):
    out, x = bytearray(), seed
    while len(out) < n:
        x = (x * 1103515245 + 12345) & 0x7fffffff
        out += x.to_bytes(4, "big")
    return bytes(out[:n])


class TapTap:
    """TapTap's side, as far as a box sees it: its CDN key, manifests, tickets."""

    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

    def publish(self, data, name="talk.apk", kind="taptap", meta=None, ctype="application/vnd.android.package-archive",
                priority=50):
        k, salt = C.new_key()
        pieces = [data[i:i + C.CHUNK] for i in range(0, len(data), C.CHUNK)]
        m = C.sign_manifest(self.key, {
            "v": 1, "oid": hashlib.sha256(data).hexdigest(), "name": name, "kind": kind, "family": name, "version": "1",
            "size": len(data), "chunk": C.CHUNK, "salt": salt, "plain": "".join(C.sha(p) for p in pieces),
            "cipher": "".join(C.sha(C.seal(k, salt, i, p)) for i, p in enumerate(pieces)), "type": ctype,
            "meta": meta or {}, "priority": priority})
        return m, C.b64(k)

    def ticket(self, kind, oid, src, dst="", ttl=3600, tid=None):
        tid = tid or os.urandom(6).hex()
        return C.sign(self.key, {"k": kind, "o": oid, "f": src, "t": dst, "x": int(time.time()) + ttl, "i": tid}), tid


class Web:
    """A web server: an origin (with ranges), or a box that lies."""

    def __init__(self, files=None, lie=False):
        self.files, self.hits = dict(files or {}), []
        web = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                web.hits.append(self.path)
                if lie:
                    body = b"x" * C.CHUNK
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                data = web.files.get(self.path.split("?")[0])
                if data is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if rng:
                    a, b = rng.split("=")[1].split("-")
                    a, b = int(a), min(int(b), len(data) - 1)
                    self.send_response(206)
                    data = data[a:b + 1]
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@override_settings(CDN_KEYS_DIR=KEYS)
class Base(TransactionTestCase):
    def setUp(self):
        self.tt = TapTap()
        self.dir = tempfile.mkdtemp(prefix="cdn-store-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.addCleanup(K.forget_keys)
        self.s = CdnSettings.get()
        self.s.enabled, self.s.taptap_key, self.s.folder, self.s.quiet_mode = True, self.tt.pub, self.dir, "always"
        self.s.fill_mbps = 2000
        self.s.save()
        self.aid = K.my_aid()
        self.store = K.Store(self.dir)

    def web(self, **kw):
        w = Web(**kw)
        self.addCleanup(w.close)
        return w

    def obj(self, data, sources=(), **kw):
        m, k = self.tt.publish(data, **kw)
        return K.take_manifest(self.s, m, k, list(sources))


class KeptEncryptedTests(Base):
    def test_a_file_from_its_origin_is_checked_and_kept_encrypted_with_its_key_in_memory_only(self):
        data = data_of(3 * C.CHUNK + 4321)
        org = self.web(files={"/talk.apk": data})
        o = self.obj(data, [{"kind": "taptap", "url": org.base + "/talk.apk", "ticket": "tok"}])
        o = Fill.fill(o, self.s, self.store)
        self.assertEqual((o.state, o.have), ("ready", 4))
        self.assertTrue(all("t=tok" in h for h in org.hits), "TapTap's origin gets its ticket")
        on_disk = b"".join(self.store.get(o.oid, i) for i in range(4))
        self.assertNotIn(data[:64], on_disk, "nothing readable on the disk")
        self.assertNotIn(data[-64:], on_disk)
        self.assertTrue(os.path.exists(os.path.join(KEYS, "keys.json")))
        self.assertFalse(any("keys" in f for f in os.listdir(self.dir)), "the keys are never next to the files")
        self.assertNotIn(K.C.b64(K.key(o.oid)), json.dumps(CdnSettings.objects.values().first(), default=str))
        tr = CdnTransfer.objects.get()
        self.assertEqual((tr.kind, tr.bytes, tr.ok), ("taptap", len(data), True))

    def test_only_manifests_taptap_signed(self):
        m, k = TapTap().publish(data_of(100))
        self.assertIsNone(K.take_manifest(self.s, m, k, []), "signed by someone else")
        m, k = self.tt.publish(data_of(100))
        m["size"] += 1
        self.assertIsNone(K.take_manifest(self.s, m, k, []), "changed after TapTap signed it")
        self.assertEqual(CdnObject.objects.count(), 0)

    def test_a_piece_that_is_not_the_companys_is_never_kept(self):
        data = data_of(2 * C.CHUNK)
        liar = self.web(lie=True)
        org = self.web(files={"/f": data})
        tok, _tid = self.tt.ticket("fill", "x", "EHS-LIAR-LIAR-LIAR-LIAR")
        o = self.obj(data, [{"kind": "box", "aid": "EHS-LIAR-LIAR-LIAR-LIAR", "url": liar.base, "ticket": tok},
                            {"kind": "vendor", "url": org.base + "/f"}])
        o = Fill.fill(o, self.s, self.store, workers=1)
        self.assertEqual(o.state, "ready", "the next source gave the company's pieces")
        bad = CdnTransfer.objects.get(kind="box")
        self.assertFalse(bad.ok)
        self.assertIn("wrong piece", bad.error)
        self.assertEqual(CdnReceipt.objects.count(), 0, "no receipt: the liar gave nothing that was kept")

    def test_a_box_nearby_gives_every_piece_and_the_origin_only_stands_in(self):
        data = data_of(5 * C.CHUNK + 9, 4)
        m, kb64 = self.tt.publish(data)
        k, salt = C.unb64(kb64), m["salt"]
        sealed = {f"/cdn/p/{m['oid']}/{i}": C.seal(k, salt, i, data[a:a + C.CHUNK])
                  for i, a in enumerate(range(0, len(data), C.CHUNK))}
        near, org = self.web(files=sealed), self.web(files={"/f": data})
        tok, _tid = self.tt.ticket("fill", m["oid"], "EHS-NEAR-NEAR-NEAR-NEAR")
        o = K.take_manifest(self.s, m, kb64, [{"kind": "box", "aid": "EHS-NEAR-NEAR-NEAR-NEAR", "url": near.base,
                                               "ticket": tok, "mbps": 25.0},
                                              {"kind": "taptap", "url": org.base + "/f", "mbps": 5.0}])
        o = Fill.fill(o, self.s, self.store)
        self.assertEqual(o.state, "ready")
        self.assertEqual(len(near.hits), 6)
        self.assertEqual(org.hits, [], "TapTap's bandwidth is not used while a box nearby has the file")
        gone = Web(files=sealed)
        gone.close()                                                  # that box went away
        self.store.drop(o.oid)
        CdnObject.objects.filter(pk=o.pk).update(state="queued", sources=[
            {"kind": "box", "aid": "EHS-NEAR-NEAR-NEAR-NEAR", "url": gone.base, "ticket": tok, "mbps": 25.0},
            {"kind": "taptap", "url": org.base + "/f", "mbps": 5.0}])
        o.refresh_from_db()
        o = Fill.fill(o, self.s, self.store)
        self.assertEqual(o.state, "ready", "the origin stood in")
        self.assertEqual(len(org.hits), 6)

    def test_which_sources_the_workers_use(self):
        def plan(*ss):
            main, spare = Fill.plan([Fill.Source({"kind": k, "url": f"http://{n}", "mbps": v}) for n, (k, v) in
                                     enumerate(ss)])
            return [x.url for x in main], [x.url for x in spare]
        self.assertEqual(plan(("box", 25), ("box", 20), ("taptap", 5)), (["http://0", "http://1"], ["http://2"]))
        self.assertEqual(plan(("box", 25), ("box", 3), ("taptap", 5)), (["http://0"], ["http://1", "http://2"]),
                         "a much slower box only stands in")
        self.assertEqual(plan(("mirror", 8), ("vendor", 10), ("box", 1.5)), (["http://0", "http://1"], ["http://2"]),
                         "when TapTap ranks an origin first (the boxes are far), origins share the work")
        self.assertEqual(plan(), ([], []))

    def test_no_key_no_fill_and_a_box_that_leaves_forgets_everything(self):
        data = data_of(C.CHUNK)
        o = self.obj(data, [{"kind": "vendor", "url": "http://127.0.0.1:9/x"}])
        K.forget_keys()
        self.assertIn("key", Fill.fill(o, self.s, self.store).error)
        self.assertEqual(self.store.count(o.oid), 0)


class BoxToBoxTests(Base):
    def setUp(self):
        super().setUp()
        self.data = data_of(4 * C.CHUNK + 99, 7)
        org = self.web(files={"/f": self.data})
        self.o = self.obj(self.data, [{"kind": "vendor", "url": org.base + "/f"}])
        Fill.fill(self.o, self.s, self.store)                      # box A has it
        self.peer = server.start("127.0.0.1", 0, peer=True)
        self.addCleanup(self.peer.shutdown)
        self.url = f"http://127.0.0.1:{self.peer.server_address[1]}"

    def get(self, path, ticket=None):
        req = urllib.request.Request(self.url + path, headers={"X-CDN-Ticket": ticket} if ticket else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_another_box_fills_from_this_one_encrypted_pieces_as_they_are_and_signs_a_receipt(self):
        tok, tid = self.tt.ticket("fill", self.o.oid, self.aid, "EHS-BBBB-BBBB-BBBB-BBBB")
        b_dir = tempfile.mkdtemp(prefix="cdn-b-")
        self.addCleanup(shutil.rmtree, b_dir, ignore_errors=True)
        b_store = K.Store(b_dir)
        CdnObject.objects.filter(pk=self.o.pk).update(sources=[{"kind": "box", "aid": self.aid, "url": self.url,
                                                                "ticket": tok}])
        self.o.refresh_from_db()
        status, piece = self.get(f"/cdn/p/{self.o.oid}/2", tok)
        self.assertEqual(piece, self.store.get(self.o.oid, 2), "the encrypted piece as it is on the disk")
        Fill.fill(self.o, self.s, b_store)                          # box B: its own disk, from box A
        self.assertEqual(b_store.count(self.o.oid), 5)
        self.assertEqual([b_store.get(self.o.oid, i) for i in range(5)], [self.store.get(self.o.oid, i) for i in range(5)])
        got = CdnReceipt.objects.filter(given=False).get()
        claims = C.verify(_pub(), got.token)
        self.assertEqual((claims["k"], claims["f"], claims["i"], claims["b"]), ("rcpt", self.aid, tid, len(self.data)))
        self.assertTrue(CdnReceipt.objects.filter(given=True, tid=tid).exists(), "the giving box got it too")

    def test_only_with_taptaps_ticket_for_this_box_and_never_while_it_is_busy(self):
        good, _ = self.tt.ticket("fill", self.o.oid, self.aid)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0")[0], 403)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", self.tt.ticket("fill", self.o.oid, "EHS-OTHR-OTHR-OTHR-OTHR")[0])[0], 403)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", self.tt.ticket("fill", "a" * 64, self.aid)[0])[0], 403)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", self.tt.ticket("fill", self.o.oid, self.aid, ttl=-1)[0])[0], 403)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", TapTap().ticket("fill", self.o.oid, self.aid)[0])[0], 403)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", good)[0], 200)
        server._busy.update(at=time.monotonic(), v=92)
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", good)[0], 503, "its own customers first")
        server._busy.update(at=0, v=0)
        CdnSettings.objects.update(serve_peers=False, quiet_mode="always")
        self.assertEqual(self.get(f"/cdn/p/{self.o.oid}/0", good)[0], 403)
        st, body = self.get("/cdn/ping")
        self.assertEqual(json.loads(body)["aid"], self.aid, "TapTap checks the port with it")


def eventually(check, secs=5):
    """The server writes its counters just after the last byte went out."""
    end = time.time() + secs
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return check()


def _pub():
    from apps.taptap import fleet
    return fleet.keys()[1]


class CustomerTests(Base):
    def setUp(self):
        super().setUp()
        self.data = data_of(3 * C.CHUNK + 500, 3)
        self.org = self.web(files={"/f": self.data})
        self.local = server.start("127.0.0.1", 0, peer=False)
        self.addCleanup(self.local.shutdown)
        self.url = f"http://127.0.0.1:{self.local.server_address[1]}"

    def get(self, path, rng=None):
        req = urllib.request.Request(self.url + path, headers={"Range": rng} if rng else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_decrypted_on_the_fly_with_ranges_and_counted_for_taptaps_tickets(self):
        o = Fill.fill(self.obj(self.data, [{"kind": "vendor", "url": self.org.base + "/f"}]), self.s, self.store)
        tok, tid = self.tt.ticket("serve", o.oid, self.aid)
        st, h, body = self.get(f"/cdn/o/{o.oid}/talk.apk?t={tok}")
        self.assertEqual((st, body), (200, self.data))
        self.assertIn('attachment; filename="talk.apk"', h["Content-Disposition"])
        st, h, body = self.get(f"/cdn/o/{o.oid}/talk.apk?t={tok}", rng=f"bytes={C.CHUNK - 10}-{2 * C.CHUNK + 10}")
        self.assertEqual((st, body), (206, self.data[C.CHUNK - 10:2 * C.CHUNK + 11]))
        self.assertEqual(h["Content-Range"], f"bytes {C.CHUNK - 10}-{2 * C.CHUNK + 10}/{len(self.data)}")
        self.assertTrue(eventually(lambda: CdnServed.objects.get(tid=tid).bytes == len(self.data) + C.CHUNK + 21),
                        CdnServed.objects.get(tid=tid).bytes)
        st, _h, body = self.get(f"/cdn/o/{o.oid}/talk.apk")
        self.assertEqual((st, body), (200, self.data), "the box's own customers without a ticket: served, not counted")
        self.assertEqual(CdnServed.objects.count(), 1)

    def test_partner_content_only_from_its_link(self):
        o = Fill.fill(self.obj(self.data, [{"kind": "partner", "url": self.org.base + "/f"}], kind="partner",
                               ctype="video/mp4", name="ep1.mp4"), self.s, self.store)
        self.assertEqual(self.get(f"/cdn/o/{o.oid}/ep1.mp4")[0], 403)
        tok, _tid = self.tt.ticket("serve", o.oid, self.aid)
        st, h, body = self.get(f"/cdn/o/{o.oid}/ep1.mp4?t={tok}")
        self.assertEqual((st, len(body)), (200, len(self.data)))
        self.assertTrue(h["Content-Disposition"].startswith("inline"), "videos play in the browser")

    def test_a_file_the_box_does_not_have_yet_is_fetched_while_the_customer_downloads(self):
        m, k = self.tt.publish(self.data)
        answer = {"manifest": m, "key": k, "sources": [{"kind": "vendor", "url": self.org.base + "/f"}]}
        with mock.patch.object(K, "_post", return_value=answer) as asked:
            st, _h, body = self.get(f"/cdn/o/{m['oid']}/talk.apk")
        self.assertEqual((st, body), (200, self.data))
        self.assertEqual(asked.call_args[0][0], K.PATH_SOURCES)
        self.assertTrue(eventually(lambda: CdnObject.objects.get(oid=m["oid"]).state == "ready"),
                        "and kept: the next customer gets it from the disk")


class SyncTests(Base):
    def test_what_the_box_says_and_does_with_the_answer(self):
        keep_data, gone_data, new_data = data_of(C.CHUNK, 1), data_of(C.CHUNK, 2), data_of(2 * C.CHUNK, 3)
        org = self.web(files={"/k": keep_data, "/g": gone_data})
        keep = Fill.fill(self.obj(keep_data, [{"kind": "vendor", "url": org.base + "/k"}], name="keep"), self.s, self.store)
        gone = Fill.fill(self.obj(gone_data, [{"kind": "vendor", "url": org.base + "/g"}], name="gone"), self.s, self.store)
        CdnServed.objects.create(tid="T1", oid=keep.oid, bytes=500)
        tok = K.receipt(keep, "EHS-AAAA-AAAA-AAAA-AAAA", "F1", 123)
        m, k = self.tt.publish(new_data, name="new")
        answer = {"ok": True, "key": self.tt.pub, "node": {"month": {"gb": 12.5, "tier": {"gb": 10, "fee": 250}}},
                  "plan": {"fetch": [{"manifest": m, "key": k, "sources": [{"kind": "box", "url": "http://x"}]}],
                           "drop": [gone.oid]}, "keys": {keep.oid: C.b64(K.key(keep.oid))}}
        with mock.patch.object(K, "_post", return_value=answer) as post:
            K.sync(self.s, self.store)
        sent = post.call_args[0][1]
        self.assertEqual(post.call_args[0][0], K.PATH_SYNC)
        self.assertEqual(set(sent["have"]), {keep.oid, gone.oid})
        self.assertEqual(sent["served"], {"T1": 500})
        self.assertEqual(sent["receipts"], [tok])
        self.assertTrue(sent["node"]["on"] and sent["node"]["quiet"])
        self.assertEqual(sent["node"]["serve_url"], "http://login.hotspot")
        self.assertEqual(CdnObject.objects.get(oid=gone.oid).state, "dropped")
        self.assertEqual(self.store.count(gone.oid), 0)
        self.assertIsNone(K.key(gone.oid), "a dropped file's key is forgotten")
        new = CdnObject.objects.get(oid=m["oid"])
        self.assertEqual((new.state, new.sources[0]["url"]), ("queued", "http://x"))
        self.assertEqual(CdnSettings.get().status["month"]["gb"], 12.5)
        with mock.patch.object(K, "_post", return_value={**answer, "plan": {}, "keys": {}}) as post:
            K.sync(CdnSettings.get(), self.store)
        sent = post.call_args[0][1]
        self.assertEqual(sent["served"], {}, "sent once")
        self.assertEqual(sent["receipts"], [])
        self.assertEqual(sent["dropped"], [gone.oid], "dropped during the last sync: told now")
        with mock.patch.object(K, "_post", return_value={**answer, "plan": {}, "keys": {}}) as post:
            K.sync(CdnSettings.get(), self.store)
        self.assertEqual(post.call_args[0][1]["dropped"], [], "told once")

    def test_leaving_drops_everything_and_forgets_the_keys(self):
        data = data_of(C.CHUNK)
        org = self.web(files={"/f": data})
        o = Fill.fill(self.obj(data, [{"kind": "vendor", "url": org.base + "/f"}]), self.s, self.store)
        CdnSettings.objects.update(enabled=False)
        with mock.patch.object(K, "_post", return_value={"ok": True, "key": self.tt.pub, "plan": {"drop": [o.oid]},
                                                         "keys": {}}):
            K.sync(CdnSettings.get(), self.store)
        self.assertEqual(self.store.used(), 0)
        self.assertIsNone(K.key(o.oid))

    def test_taptap_unreachable_is_said_and_nothing_is_lost(self):
        CdnServed.objects.create(tid="T1", oid="a" * 64, bytes=900)
        with mock.patch.object(K, "_post", side_effect=K.CdnError("TapTap can't be reached: timed out")):
            with self.assertRaises(K.CdnError):
                K.sync(self.s, self.store)
        self.assertIn("can't be reached", CdnSettings.get().status["error"])
        self.assertEqual(CdnServed.objects.get().reported_bytes, 0, "sent again at the next sync")


class QuietTests(Base):
    def test_quiet_by_the_line_or_by_the_hours(self):
        from django.utils import timezone

        from apps.hotspot.models import Session
        from apps.network.models import WanLink
        WanLink.objects.all().delete()
        WanLink.objects.create(name="fibre", down_kbps=50000)
        s = CdnSettings.get()
        s.quiet_mode, s.busy_percent, s.fill_mbps = "auto", 30, 0
        self.assertTrue(K.quiet(s))
        with mock.patch.object(K, "busy_percent", return_value=45):
            self.assertFalse(K.quiet(s), "customers use 45 % of the line")
        self.assertEqual(K.fill_limit_mbps(s), 25, "half the line")
        WanLink.objects.all().delete()
        self.assertEqual(K.fill_limit_mbps(s), 20, "the line's speed never set: 20 Mbit/s")
        Session.objects.bulk_create([Session(ip=f"10.0.0.{i}", mac=f"aa:bb:cc:00:00:{i:02x}", status="active")
                                     for i in range(1, 6)])
        late, busy = timezone.make_aware(timezone.datetime(2026, 12, 15, 3, 0)), timezone.make_aware(
            timezone.datetime(2026, 12, 15, 19, 0))
        self.assertFalse(K.quiet(s, busy), "five customers on, speed unknown: not now")
        self.assertTrue(K.quiet(s, late), "but at night")
        s.quiet_mode, s.quiet_from, s.quiet_to = "hours", 23, 5
        night = timezone.make_aware(timezone.datetime(2026, 12, 15, 2, 0))
        noon = timezone.make_aware(timezone.datetime(2026, 12, 15, 12, 0))
        self.assertTrue(K.quiet(s, night))
        self.assertFalse(K.quiet(s, noon))


class UpdateCacheTests(Base):
    def cache_file(self, root, key, data, host="dl.delivery.mp.microsoft.com"):
        h = hashlib.sha256(key.encode()).hexdigest()
        d = os.path.join(root, "dl", h[:2], h)
        os.makedirs(d)
        for i in range(C.pieces(len(data))):
            with open(os.path.join(d, f"s{i}"), "wb") as f:
                f.write(data[i * C.CHUNK:(i + 1) * C.CHUNK])
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump({"key": key, "total": len(data), "headers": [["Content-Type", "application/octet-stream"]],
                       "etag": '"abc"', "lm": None, "stored": time.time(), "host": host}, f)
        return d

    def test_whole_update_files_are_reported_to_taptap_once_and_given_from_the_cache(self):
        cache = tempfile.mkdtemp(prefix="proxy-cache-")
        self.addCleanup(shutil.rmtree, cache, ignore_errors=True)
        update = data_of(2 * C.CHUNK + 33, 11)
        self.cache_file(cache, "windows/d/msdownload/kb1.cab", update)
        os.makedirs(os.path.join(cache, "dl", "ff", "ff" * 32))              # half there: not reported
        with mock.patch.dict(os.environ, {"EHS_PROXY_CACHE": cache}):
            c = public.candidates(self.s)
            self.assertEqual(len(c), 1)
            self.assertEqual((c[0]["host"], c[0]["path"], c[0]["size"]),
                             ("dl.delivery.mp.microsoft.com", "/d/msdownload/kb1.cab", len(update)))
            self.assertEqual(c[0]["sha256"], hashlib.sha256(update).hexdigest())
            public.reported(self.s, c)
            self.assertEqual(public.candidates(CdnSettings.get()), [], "told once")
            o = self.obj(update, [{"kind": "local"}], kind="public",
                         meta={"key": "windows/d/msdownload/kb1.cab", "host": "dl.delivery.mp.microsoft.com"})
            o = Fill.fill(o, self.s, self.store)
            self.assertEqual(o.state, "ready", "from its own update cache, encrypted for the other boxes")

    def test_an_update_the_cdn_brought_goes_into_the_update_cache(self):
        cache = tempfile.mkdtemp(prefix="proxy-cache-")
        self.addCleanup(shutil.rmtree, cache, ignore_errors=True)
        update = data_of(C.CHUNK + 5, 12)
        org = self.web(files={"/u": update})
        key = "android/edgedl/android/ota/x.zip"
        with mock.patch.dict(os.environ, {"EHS_PROXY_CACHE": cache}):
            o = self.obj(update, [{"kind": "vendor", "url": org.base + "/u"}], kind="public",
                         meta={"key": key, "host": "dl.google.com", "etag": '"e1"', "type": "application/zip"})
            Fill.fill(o, self.s, self.store)
        h = hashlib.sha256(key.encode()).hexdigest()
        d = os.path.join(cache, "dl", h[:2], h)
        with open(os.path.join(d, "meta.json")) as f:
            m = json.load(f)
        self.assertEqual((m["key"], m["total"], m["etag"], m["from"]), (key, len(update), '"e1"', "taptap-cdn"))
        got = b"".join(open(os.path.join(d, f"s{i}"), "rb").read() for i in range(2))
        self.assertEqual(got, update, "the proxy serves it from here to customers' phones")


class UpdaterTests(Base):
    def updater(self):
        spec = importlib.util.spec_from_file_location("ehs_updater_cdn",
                                                      os.path.join(os.path.dirname(__file__), "..", "packaging",
                                                                   "ehs-updater.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_the_updater_uses_the_release_the_cdn_brought_only_when_taptap_fingerprinted_it(self):
        archive = data_of(C.CHUNK + 77, 21)
        sha = "e" * 40
        org = self.web(files={"/r": archive})
        o = self.obj(archive, [{"kind": "taptap", "url": org.base + "/r"}], kind="release", name="r.tar.gz")
        CdnObject.objects.filter(pk=o.pk).update(version=sha)
        o.refresh_from_db()
        rel = tempfile.mkdtemp(prefix="cdn-rel-")
        self.addCleanup(shutil.rmtree, rel, ignore_errors=True)
        with mock.patch.object(K, "release_dir", return_value=rel):
            Fill.fill(o, self.s, self.store)
        path = os.path.join(rel, f"{sha}.tar.gz")
        self.assertEqual(open(path, "rb").read(), archive, "decrypted for the updater")
        up = self.updater()
        staging = tempfile.mkdtemp(prefix="staging-")
        self.addCleanup(shutil.rmtree, staging, ignore_errors=True)
        run = mock.Mock()

        def answer(fp):
            r = mock.MagicMock()
            r.__enter__.return_value.read.return_value = json.dumps(fp).encode()
            return r
        with mock.patch.object(up, "CDN_RELEASES", rel), mock.patch.object(up, "STAGING", staging):
            with mock.patch.object(up.urllib.request, "urlopen",
                                   return_value=answer({"sha": sha, "sha256": o.oid, "size": len(archive)})):
                got = up.cdn_archive(sha, run)
            self.assertEqual(got, os.path.join(staging, f"{sha}.tar.gz"))
            self.assertEqual(open(got, "rb").read(), archive, "a root-only copy, checked")
            with mock.patch.object(up.urllib.request, "urlopen",
                                   return_value=answer({"sha": sha, "sha256": "0" * 64, "size": len(archive)})):
                self.assertIsNone(up.cdn_archive(sha, run), "not the one TapTap fingerprinted: GitHub")
            with mock.patch.object(up.urllib.request, "urlopen", side_effect=urllib.error.URLError("offline")):
                self.assertIsNone(up.cdn_archive(sha, run))
            os.remove(path)
            os.symlink("/etc/hostname", path)
            with mock.patch.object(up.urllib.request, "urlopen",
                                   return_value=answer({"sha": sha, "sha256": o.oid, "size": len(archive)})):
                self.assertIsNone(up.cdn_archive(sha, run), "a link is never followed")


class PageAndApplyTests(Base):
    def test_the_owner_joins_and_apply_opens_the_port_and_starts_the_service(self):
        from apps.core.models import Module
        Module.objects.update_or_create(key="cdn", defaults={"enabled": True})
        from apps.core.modules import invalidate
        invalidate()
        CdnSettings.objects.update(enabled=False)
        u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(u)
        r = self.client.get("/cdn/")
        self.assertContains(r, "Lend your box")
        r = self.client.post("/cdn/", {"action": "save", "enabled": "on", "space_gb": "120", "quiet_mode": "auto",
                                       "busy_percent": "25", "serve_peers": "on", "payout": "wave",
                                       "wave_number": "+220 700 1234"}, follow=True)
        self.assertContains(r, "Welcome to the TapTap CDN")
        s = CdnSettings.get()
        self.assertEqual((s.enabled, s.space_gb, s.busy_percent, s.payout, s.wave_number), (True, 120, 25, "wave", "+2207001234"))
        from apps.core.services import config_builder
        cfg = config_builder.build_cfg()
        self.assertEqual(cfg["cdn"], {"enabled": True, "port": 7480, "peers": True})
        from engine import nft
        cfg["wans"] = [{"name": "fibre", "iface": "eth0", "gateway": "192.168.1.1", "weight": 1, "mark": 1,
                        "mode": "balance", "up": True}]
        rules = nft.render(cfg)
        self.assertIn('iifname "eth0" tcp dport 7480 ct state new limit rate 1200/minute burst 300 packets accept '
                      'comment "TapTap CDN', rules)
        CdnSettings.objects.update(serve_peers=False)
        self.assertNotIn("TapTap CDN", nft.render({**config_builder.build_cfg(), "wans": cfg["wans"]}),
                         "not filling other boxes: the port stays closed")
        bundle = config_builder.build_bundle()
        self.assertTrue(any("systemctl enable --now ehs-cdn" in c for c in bundle["cmds"]))
