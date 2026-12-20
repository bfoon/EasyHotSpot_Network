"""EasySign: envelopes, signing, the signed PDF, the append-only ledger, the sentinel network."""
import base64
import datetime
import importlib.util
import io
import json
import shutil
import tempfile
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError, connection, transaction
from django.test import TestCase, override_settings

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.easysign import ledger, pdf, sentinel, service
from apps.easysign.models import (Alarm, Block, Entry, Envelope, Field, LedgerLocked, LedgerSync, PeerBlock,
                                  SignSettings, Signer, Witness)
from apps.files import storage
from apps.files.models import Drive, File, FileVersion, Member
from apps.social.crypto import new_keys, sign as ed_sign
from apps.taptap.models import FleetCheckin, TapTapLink

U = get_user_model()
AID = "EHS-AAAA-BBBB-CCCC-DDDD"
PEER = "EHS-PPPP-QQQQ-RRRR-SSSS"

HANKO = importlib.util.find_spec("pyhanko") is not None        # only in the test environment, to check signatures


def sample_pdf(pages=2, rotate_second=False, text="Tenancy agreement"):
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(595, 842))
    for i in range(pages):
        c.drawString(72, 760, f"{text} — page {i + 1}")
        c.showPage()
    c.save()
    if not rotate_second:
        return b.getvalue()
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(b.getvalue())))
    w.pages[1].rotate(90)
    o = io.BytesIO()
    w.write(o)
    return o.getvalue()


def ink(color=(30, 58, 138, 255)):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (420, 140), (0, 0, 0, 0))
    ImageDraw.Draw(im).line([(10, 110), (90, 20), (190, 120), (400, 30)], fill=color, width=7)
    b = io.BytesIO()
    im.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.data = tempfile.mkdtemp(prefix="ehs-sign-test-")
        self.addCleanup(shutil.rmtree, self.data, True)
        o = override_settings(DATA_DIR=self.data, EMAIL_HOST="")
        o.enable()
        self.addCleanup(o.disable)
        Module.objects.update_or_create(key="files", defaults={"enabled": True})
        invalidate()
        TapTapLink.objects.update_or_create(pk=TapTapLink.get().pk, defaults={"appliance_id": AID})
        self.drive = Drive.objects.create(name="Box disk", path=tempfile.mkdtemp(dir=self.data), is_default=True,
                                          encrypted=False, slug="box")
        storage.ensure_drive_dirs(self.drive)
        self.boss = U.objects.create_superuser("boss", "boss@x.gm", "pw", first_name="Bakary", last_name="Foon")
        self.awa = self.person("awa")

    def person(self, name):
        u = U.objects.create_user(name, f"{name}@x.gm", "pw-pw-pw-pw", first_name=name.title())
        UserProfile.objects.update_or_create(user=u, defaults={"role": "files"})
        Member.objects.create(user=u)
        return u

    def pdf_file(self, user, name="tenancy.pdf", data=None):
        from apps.files.access import personal_root
        data = data or sample_pdf()
        blob, _ = storage.store_bytes(self.drive, data, "application/pdf")
        f = File.objects.create(folder=personal_root(user), name=name, kind="doc", mime="application/pdf",
                                size=len(data), blob=blob, owner=user)
        FileVersion.objects.create(file=f, no=1, blob=blob, size=blob.size, by=user)
        return f

    def envelope(self, user=None, order="any", people=(("Awa Jallow", "awa@x.gm"), ("Lamin Ceesay", "")),
                 extra=None, codes=None, send=True):
        user = user or self.boss
        env = service.from_file(user, self.pdf_file(user))
        signers = [{"key": f"k{i}", "name": n, "email": e, "phone": "+220 7000001" if not e else "",
                    "code": (codes or {}).get(i, "")} for i, (n, e) in enumerate(people)]
        fields = []
        for i, _ in enumerate(people):
            fields += [{"signer": f"k{i}", "kind": "signature", "page": 1, "x": 0.1 + 0.4 * i, "y": 0.7, "w": 0.3,
                        "h": 0.06},
                       {"signer": f"k{i}", "kind": "date", "page": 1, "x": 0.1 + 0.4 * i, "y": 0.78, "w": 0.2,
                        "h": 0.025}]
        fields += extra or []
        service.prepare(env, {"title": "Kololi flat 3", "message": "Please sign", "order": order,
                              "signers": signers, "fields": fields})
        if send:
            service.send(env, "http://192.168.88.1")
        env.refresh_from_db()
        return env

    def sign_as(self, s, status=200, **over):
        body = {"consent": True, "signature": ink(), "how": "drawn", "name": s.name, "values": {}}
        body.update(over)
        r = self.client.post(f"/f/sign/{s.token}/sign/", json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, status, r.content[:300])
        return r.json()


# ─────────────────────────── the ledger ───────────────────────────
class LedgerTests(Base):
    def test_entries_chain_and_blocks_seal_and_sign(self):
        a = ledger.append("sent", "ES-AAAA-BBBB", {"x": 1})
        b = ledger.append("signed", "ES-AAAA-BBBB", {"name": "Awa", "ü": "ñ"})
        self.assertEqual((a.seq, b.seq, b.prev), (1, 2, a.hash))
        self.assertEqual(a.prev, ledger.GENESIS)
        blk = ledger.seal()
        self.assertEqual((blk.height, blk.first_seq, blk.last_seq, blk.aid), (1, 1, 2, AID))
        self.assertEqual(blk.root, ledger.merkle_root([a.hash, b.hash]))
        self.assertTrue(ledger.ed_ok(blk.pub, bytes.fromhex(blk.hash), blk.sig))
        self.assertIsNone(ledger.seal())                        # nothing new
        c = ledger.append("viewed", "ES-AAAA-BBBB", {})
        blk2 = ledger.seal()
        self.assertEqual((blk2.height, blk2.prev, blk2.first_seq), (2, blk.hash, c.seq))
        v = ledger.verify()
        self.assertTrue(v["ok"], v)
        self.assertEqual((v["entries"], v["blocks"]), (3, 2))

    def test_the_database_refuses_changes_and_removals(self):
        e = ledger.append("sent", "ES-AAAA-BBBB", {"x": 1})
        ledger.seal()
        with self.assertRaises(LedgerLocked):
            e.save()
        with self.assertRaises(LedgerLocked):
            e.delete()
        sqls = ["UPDATE easysign_entry SET kind='x'", "DELETE FROM easysign_entry", "UPDATE easysign_block SET root='0'",
                "DELETE FROM easysign_block"]
        if connection.vendor == "postgresql":
            sqls += ["TRUNCATE easysign_entry", "TRUNCATE easysign_block"]
        for sql in sqls:
            with self.subTest(sql=sql), self.assertRaises(DatabaseError):
                with transaction.atomic(), connection.cursor() as c:
                    c.execute(sql)
        with self.assertRaises(DatabaseError), transaction.atomic():
            Entry.objects.filter(pk=e.pk).update(kind="forged")
        with self.assertRaises(DatabaseError), transaction.atomic():
            Entry.objects.all().delete()
        self.assertEqual(Entry.objects.get().kind, "sent")

    def _drop_locks(self):
        """What someone with the database in hand would do: switch the triggers off."""
        with connection.cursor() as c:
            for t in ("easysign_entry", "easysign_block", "easysign_witness"):
                if connection.vendor == "postgresql":
                    c.execute(f"ALTER TABLE {t} DISABLE TRIGGER USER")
                else:
                    c.execute(f"DROP TRIGGER IF EXISTS {t}_no_update")
                    c.execute(f"DROP TRIGGER IF EXISTS {t}_no_delete")

    def test_a_change_made_around_the_database_is_caught(self):
        ledger.append("sent", "ES-AAAA-BBBB", {"title": "Lease"})
        e2 = ledger.append("signed", "ES-AAAA-BBBB", {"name": "Awa"})
        ledger.seal()
        self._drop_locks()
        Entry.objects.filter(pk=e2.pk).update(data={"name": "Mallory"})
        v = ledger.verify()
        self.assertFalse(v["ok"])
        self.assertIn("Entry 2 (signed, ES-AAAA-BBBB) was changed", v["problem"])
        self.assertEqual(Alarm.objects.filter(kind="chain").count(), 1)
        ledger.verify()
        self.assertEqual(Alarm.objects.filter(kind="chain").count(), 1)   # said once

    def test_a_rewritten_chain_breaks_its_blocks_and_witnesses(self):
        e1 = ledger.append("sent", "ES-AAAA-BBBB", {"a": 1})
        ledger.seal()
        b = Block.objects.get()
        wpriv, wpub, _, _ = new_keys()
        Witness.objects.create(height=1, block_hash=b.hash, aid=PEER, name="Serrekunda box", pub=wpub,
                               sig=ed_sign(wpriv, ledger.witness_statement(AID, 1, b.hash)), at=b.at)
        self.assertTrue(ledger.verify()["ok"])
        # rewrite entry 1 and recompute everything, even re-sign the block: the witness still holds the old hash
        self._drop_locks()
        data = {"a": 2}
        Entry.objects.filter(pk=e1.pk).update(data=data, hash=ledger.entry_hash(1, e1.at, "sent", e1.ref, data,
                                                                                 ledger.GENESIS))
        e1 = Entry.objects.get()
        b.root = ledger.merkle_root([e1.hash])
        b.hash = ledger.header_hash(ledger.header(b))
        _aid, priv, _pub = ledger.identity()
        Block.objects.filter(pk=b.pk).update(root=b.root, hash=b.hash, sig=ledger.ed_sign(priv, bytes.fromhex(b.hash)))
        v = ledger.verify()
        self.assertFalse(v["ok"])
        self.assertIn("this box's history was rewritten", v["problem"])

    def test_merkle_proofs(self):
        for n in range(1, 10):
            hs = [ledger.sha(str(i).encode()) for i in range(n)]
            root = ledger.merkle_root(hs)
            for i in range(n):
                self.assertTrue(ledger.proof_ok(hs[i], ledger.merkle_proof(hs, i), root), (n, i))
            if n > 1:
                self.assertFalse(ledger.proof_ok(hs[0], ledger.merkle_proof(hs, 1), root))


# ─────────────────────────── PDFs ───────────────────────────
class PdfTests(Base):
    def test_inspect(self):
        info = pdf.inspect(sample_pdf(rotate_second=True))
        self.assertEqual(info["pages"], [[595.0, 842.0], [842.0, 595.0]])
        with self.assertRaisesRegex(pdf.PdfProblem, "not a PDF"):
            pdf.inspect(b"hello")
        from pypdf import PdfReader, PdfWriter
        w = PdfWriter(clone_from=PdfReader(io.BytesIO(sample_pdf())))
        w.encrypt("secret")
        o = io.BytesIO()
        w.write(o)
        with self.assertRaisesRegex(pdf.PdfProblem, "password"):
            pdf.inspect(o.getvalue())

    def test_signature_images_are_checked_and_trimmed(self):
        self.assertIsNone(pdf.png_of("data:image/png;base64,AAAA"))
        self.assertIsNone(pdf.png_of("data:image/svg+xml;base64,PHN2Zz4="))
        self.assertIsNone(pdf.png_of("javascript:alert(1)"))
        from PIL import Image
        blank = io.BytesIO()
        Image.new("RGBA", (200, 80), (0, 0, 0, 0)).save(blank, "PNG")
        self.assertIsNone(pdf.png_of("data:image/png;base64," + base64.b64encode(blank.getvalue()).decode()))
        im = Image.open(io.BytesIO(pdf.png_of(ink())))
        self.assertLess(im.width, 420)                         # trimmed to the ink

    def test_device_words(self):
        self.assertEqual(pdf.device("Mozilla/5.0 (Linux; Android 14) AppleWebKit Chrome/120 Mobile Safari/537"),
                         "Chrome on Android")
        self.assertEqual(pdf.device(""), "—")


# ─────────────────────────── a whole document ───────────────────────────
class FlowTests(Base):
    def test_two_people_sign_and_the_pdf_shows_it(self):
        env = self.envelope()
        self.assertEqual(env.status, "sent")
        awa, lamin = env.signers.all()
        self.assertEqual((awa.status, lamin.status), ("sent", "sent"))
        page = self.client.get(f"/f/sign/{awa.token}/")
        self.assertContains(page, "asks you to sign")
        awa.refresh_from_db()
        self.assertEqual(awa.status, "viewed")
        self.assertFalse(self.sign_as(awa)["completed"])
        self.assertEqual(self.client.get(f"/f/sign/{awa.token}/").status_code, 200)
        r = self.sign_as(lamin)
        self.assertTrue(r["completed"])
        env.refresh_from_db()
        self.assertEqual(env.status, "completed")
        data = service.signed_path(env).read_bytes()
        self.assertEqual(pdf.sha(data), env.final_sha)
        kinds = list(Entry.objects.filter(ref=env.ref).values_list("kind", flat=True))
        self.assertEqual([k for k in kinds if k != "viewed"], ["sent", "signed", "signed", "completed"])
        self.assertTrue(Entry.objects.filter(kind="key").exists())     # the signing certificate, on first use
        # the signed PDF: original pages + certificate, the footer, the metadata
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(data))
        self.assertGreaterEqual(len(rd.pages), 3)
        cert_text = rd.pages[2].extract_text()
        self.assertIn("Certificate of completion", cert_text)
        self.assertIn("Awa Jallow", cert_text)
        self.assertIn(env.ref, cert_text)
        self.assertIn(env.ref, rd.pages[0].extract_text())
        self.assertEqual(rd.metadata.get("/EasySignRef"), env.ref)
        # next to the original on the file server
        f = env.final_file
        self.assertIsNotNone(f)
        self.assertEqual(f.name, "tenancy — signed.pdf")
        self.assertEqual(f.folder_id, env.source.folder_id)
        self.assertEqual(storage.read_bytes(f.blob), data)
        # the ledger adds up and seals the completion
        self.assertTrue(ledger.verify()["ok"])
        done = Entry.objects.get(ref=env.ref, kind="completed")
        self.assertEqual(done.data["final"], env.final_sha)
        self.assertIsNotNone(ledger.block_of(done))
        # the signer gets the signed PDF from their link
        r = self.client.get(f"/f/sign/{awa.token}/signed/")
        self.assertEqual(b"".join(r.streaming_content), data)

    @skipUnless(HANKO, "pyHanko is only in the test environment")
    def test_the_digital_signature_holds_and_breaks(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        data = service.signed_path(env).read_bytes()
        from asn1crypto import pem, x509 as ax
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.sign.validation import validate_pdf_signature
        from pyhanko_certvalidator import ValidationContext
        bc = pdf.BoxCertificate()
        bc.load()
        vc = ValidationContext(trust_roots=[ax.Certificate.load(pem.unarmor(bc.pem())[2])])
        st = validate_pdf_signature(PdfFileReader(io.BytesIO(data)).embedded_signatures[0], vc)
        self.assertTrue(st.intact and st.valid and st.trusted)
        self.assertEqual(st.coverage.name, "ENTIRE_FILE")
        bad = bytearray(data)
        at = data.find(b"/Producer")
        bad[at + 12] ^= 1
        st2 = validate_pdf_signature(PdfFileReader(io.BytesIO(bytes(bad))).embedded_signatures[0], vc)
        self.assertFalse(st2.intact)
        entry = Entry.objects.get(kind="key")
        self.assertEqual(entry.data["certificate"], bc.fingerprint)

    def test_checking_copies(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        signed = service.signed_path(env).read_bytes()
        original = service.original_path(env).read_bytes()
        self.assertEqual(service.check_copy(signed)["verdict"], "authentic")
        self.assertEqual(service.check_copy(original)["verdict"], "original")
        self.assertEqual(service.check_copy(signed + b"\n1 0 obj\n<< >>\nendobj\n%%EOF\n")["verdict"], "added")
        bad = bytearray(signed)
        at = signed.find(b"/Producer")
        bad[at + 12] ^= 1
        r = service.check_copy(bytes(bad))
        self.assertEqual((r["verdict"], r["envelope"]), ("altered", env))
        self.assertEqual(service.check_copy(sample_pdf(text="Something else"))["verdict"], "unknown")
        page = self.client.post("/f/verify/", {"pdf": io.BytesIO(signed)}, format="multipart")
        self.assertContains(page, "Authentic")
        page = self.client.post("/f/verify/", {"pdf": io.BytesIO(bytes(bad))})
        self.assertContains(page, "Changed after signing")
        self.assertContains(self.client.get(f"/f/verify/{env.ref}/"), "Signed and sealed")
        self.assertEqual(self.client.get("/f/verify/ES-NONE-NONE/").status_code, 404)
        self.assertTrue(self.client.get("/f/verify/chain/").json()["ok"])
        cer = self.client.get("/f/verify/certificate/")
        self.assertEqual(cer["Content-Type"], "application/pkix-cert")
        from cryptography import x509
        self.assertIn("EasySign", x509.load_der_x509_certificate(cer.content).subject.rfc4514_string())
        page = self.client.get(f"/f/verify/{env.ref}/")
        self.assertNotContains(page, "127.0.0.1")                          # no addresses on the public page

    def test_rotated_pages_and_all_field_kinds(self):
        from apps.files.access import personal_root
        data = sample_pdf(pages=2, rotate_second=True)
        env = service.from_file(self.boss, self.pdf_file(self.boss, "form.pdf", data))
        self.assertEqual(env.pages[1], [842.0, 595.0])
        service.prepare(env, {"signers": [{"key": "a", "name": "Awa Jallow", "email": "awa@x.gm"}], "fields": [
            {"signer": "a", "kind": "signature", "page": 2, "x": 0.6, "y": 0.8, "w": 0.3, "h": 0.1},
            {"signer": "a", "kind": "initials", "page": 1, "x": 0.85, "y": 0.9, "w": 0.08, "h": 0.04},
            {"signer": "a", "kind": "name", "page": 1, "x": 0.1, "y": 0.5, "w": 0.3, "h": 0.03},
            {"signer": "a", "kind": "text", "page": 1, "x": 0.1, "y": 0.55, "w": 0.3, "h": 0.03, "label": "ID number"},
            {"signer": "a", "kind": "check", "page": 1, "x": 0.1, "y": 0.6, "w": 0.02, "h": 0.015,
             "required": False}]})
        service.send(env, "http://box")
        s = env.signers.get()
        text = s.fields.get(kind="text")
        r = self.sign_as(s, 400)
        self.assertIn("initials", r["error"])
        r = self.sign_as(s, 400, initials=ink())
        self.assertIn("ID number", r["error"])
        r = self.sign_as(s, initials=ink(), how="typed", name="Awa J.",
                         values={str(text.pk): "GM-123456", str(s.fields.get(kind="check").pk): True})
        self.assertTrue(r["completed"])
        env.refresh_from_db()
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(service.signed_path(env).read_bytes()))
        p1 = rd.pages[0].extract_text()
        self.assertIn("GM-123456", p1)
        self.assertIn("Awa J.", p1)
        self.assertEqual(float(rd.pages[1].mediabox.width), 842.0)      # the turned page is shown as it was
        self.assertEqual(env.signers.get().how, "typed")
        self.assertEqual(env.final_file.folder, personal_root(self.boss))


class SealTests(Base):
    """What the Files viewer and share links show over a PDF."""

    def seal(self, f, u=None, status=200):
        self.client.force_login(u or self.boss)
        r = self.client.get(f"/files/sign/seal/{f.pk}/")
        self.assertEqual(r.status_code, status)
        return r.json()["seal"] if status == 200 else None

    def test_verdicts(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        s = self.seal(env.final_file)
        self.assertEqual((s["verdict"], s["ref"], s["signers"][0]["name"]), ("authentic", env.ref, "Awa Jallow"))
        self.assertEqual(s["manage"], f"/files/sign/{env.pk}/")
        done = Entry.objects.get(ref=env.ref, kind="completed")
        self.assertEqual(s["block"], ledger.block_of(done).height)          # the block holding its fingerprint
        s = self.seal(env.source)
        self.assertEqual((s["verdict"], s["signed_file"]), ("original", str(env.final_file_id)))
        signed = service.signed_path(env).read_bytes()
        bad = bytearray(signed)
        bad[signed.find(b"/Producer") + 12] ^= 1
        self.assertEqual(self.seal(self.pdf_file(self.boss, "edited.pdf", bytes(bad)))["verdict"], "altered")
        added = signed + b"\n9 0 obj\n<< >>\nendobj\n%%EOF\n"
        self.assertEqual(self.seal(self.pdf_file(self.boss, "added.pdf", added))["verdict"], "added")
        self.assertIsNone(self.seal(self.pdf_file(self.boss, "plain.pdf", sample_pdf(text="Nothing to do with it"))))
        foreign = sample_pdf(text="Signed elsewhere") + b"\n% /ByteRange [0 10 20 30]\n"
        s = self.seal(self.pdf_file(self.boss, "elsewhere.pdf", foreign))
        self.assertEqual(s["verdict"], "foreign")
        self.assertTrue(s["taptap"].endswith("/easysign/verify/"))
        self.seal(env.final_file, u=self.awa, status=404)                   # not shared with her

    def test_a_shared_signed_pdf_shows_its_seal_on_the_link_page(self):
        from apps.files.services import ops
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        x = ops.make_link(self.boss, f=env.final_file, allow_download=False)
        self.client.logout()
        page = self.client.get(f"/f/{x.token}")
        self.assertContains(page, '"verdict": "authentic"')
        self.assertNotContains(page, "manage")
        self.assertNotContains(page, "<iframe")

    def test_the_envelope_page_reads_the_signed_pdf_itself(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        self.client.force_login(self.boss)
        page = self.client.get(f"/files/sign/{env.pk}/")
        self.assertNotContains(page, "<iframe")
        self.assertContains(page, f'data-signed="/files/sign/{env.pk}/signed/"')
        self.client.logout()
        done = self.client.get(f"/f/sign/{env.signers.get().token}/")
        self.assertContains(done, f'data-signed="/f/sign/{env.signers.get().token}/signed/"')

    @skipUnless(HANKO, "pyHanko is only in the test environment")
    def test_signing_a_signed_pdf_again(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        first = service.signed_path(env).read_bytes()
        env2 = service.from_file(self.boss, self.pdf_file(self.boss, "signed-once.pdf", first))
        service.prepare(env2, {"signers": [{"key": "a", "name": "Lamin Ceesay"}], "fields": [
            {"signer": "a", "kind": "signature", "page": 1, "x": .55, "y": .85, "w": .3, "h": .06}]})
        service.send(env2, "http://box")
        self.sign_as(env2.signers.get())
        env2.refresh_from_db()
        second = service.signed_path(env2).read_bytes()
        from pypdf import PdfReader
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.sign.validation import validate_pdf_signature
        from asn1crypto import pem, x509 as ax
        from pyhanko_certvalidator import ValidationContext
        bc = pdf.BoxCertificate()
        bc.load()
        vc = ValidationContext(trust_roots=[ax.Certificate.load(pem.unarmor(bc.pem())[2])])
        sigs = PdfFileReader(io.BytesIO(second)).embedded_signatures
        self.assertEqual(len(sigs), 1)                                       # the old one is not carried over broken
        st = validate_pdf_signature(sigs[0], vc)
        self.assertTrue(st.intact and st.valid)
        self.assertEqual(st.coverage.name, "ENTIRE_FILE")
        rd = PdfReader(io.BytesIO(second))
        self.assertEqual((rd.metadata.get("/EasySignRounds"), rd.metadata.get("/EasySignRef")), ("2", env2.ref))
        cert = rd.pages[-1].extract_text()
        self.assertIn("digital signature of its own", cert)
        self.assertEqual(pdf.signed_before(PdfReader(io.BytesIO(first))), 1)
        self.assertEqual(service.check_copy(second)["verdict"], "authentic")
        self.assertEqual(service.check_copy(first)["verdict"], "authentic")  # the first copy is still itself


class RulesTests(Base):
    def test_one_after_the_other(self):
        env = self.envelope(order="sequence")
        awa, lamin = env.signers.all()
        self.assertEqual((awa.status, lamin.status), ("sent", "waiting"))
        self.assertContains(self.client.get(f"/f/sign/{lamin.token}/"), "Awa Jallow signs first")
        self.assertIn("not your turn", self.sign_as(lamin, 400)["error"])
        self.sign_as(awa)
        lamin.refresh_from_db()
        self.assertEqual(lamin.status, "sent")
        self.assertTrue(self.sign_as(lamin)["completed"])

    def test_access_code(self):
        env = self.envelope(codes={0: "4821"})
        awa = env.signers.get(position=1)
        self.assertContains(self.client.get(f"/f/sign/{awa.token}/"), "access code")
        self.assertEqual(self.client.get(f"/f/sign/{awa.token}/pdf/").status_code, 401)
        self.assertEqual(self.sign_as(awa, 401)["ok"], False)
        self.assertContains(self.client.post(f"/f/sign/{awa.token}/", {"code": "0000"}), "not right", status_code=401)
        awa.refresh_from_db()
        self.assertEqual(awa.tries, 1)
        self.assertEqual(self.client.post(f"/f/sign/{awa.token}/", {"code": "4821"}).status_code, 302)
        self.assertEqual(self.client.get(f"/f/sign/{awa.token}/pdf/").status_code, 200)
        self.sign_as(awa)
        Signer.objects.filter(pk=awa.pk).update(tries=5)
        awa.refresh_from_db()
        with self.assertRaisesRegex(service.SignError, "Too many"):
            service.code_ok(awa, "4821")

    def test_consent_signature_and_answers_once(self):
        env = self.envelope()
        awa = env.signers.get(position=1)
        self.assertIn("agree", self.sign_as(awa, 400, consent=False)["error"])
        self.assertIn("signature", self.sign_as(awa, 400, signature="data:image/png;base64,xyz")["error"])
        self.sign_as(awa)
        self.assertIn("You signed", self.sign_as(awa, 400)["error"])

    def test_decline_and_withdraw(self):
        env = self.envelope()
        awa, lamin = env.signers.all()
        r = self.client.post(f"/f/sign/{awa.token}/decline/", json.dumps({"reason": "Wrong rent"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        env.refresh_from_db()
        self.assertEqual(env.status, "declined")
        self.assertIn("declined", self.sign_as(lamin, 400)["error"])
        self.assertTrue(Entry.objects.filter(ref=env.ref, kind="declined", data__reason="Wrong rent").exists())
        env2 = self.envelope()
        self.client.force_login(self.boss)
        self.client.post(f"/files/sign/{env2.pk}/do/", {"do": "void", "reason": "Old version"})
        env2.refresh_from_db()
        self.assertEqual(env2.status, "voided")
        self.client.logout()
        self.assertContains(self.client.get(f"/f/sign/{env2.signers.first().token}/"), "withdrawn")
        self.assertEqual(self.client.get(f"/f/sign/{env2.signers.first().token}/pdf/").status_code, 404)

    def test_preparing(self):
        env = service.from_file(self.boss, self.pdf_file(self.boss))
        with self.assertRaisesRegex(service.SignError, "at least one"):
            service.prepare(env, {"signers": []})
        with self.assertRaisesRegex(service.SignError, "Place a signature for Awa"):
            service.prepare(env, {"signers": [{"key": "a", "name": "Awa"}], "fields": [
                {"signer": "a", "kind": "date", "page": 1, "x": .1, "y": .1, "w": .1, "h": .02}]})
        with self.assertRaisesRegex(service.SignError, "does not look right"):
            service.prepare(env, {"signers": [{"key": "a", "name": "Awa", "email": "awa at x"}]})
        service.prepare(env, {"signers": [{"key": "a", "name": "Awa"}], "fields": [
            {"signer": "a", "kind": "signature", "page": 99, "x": 5, "y": -1, "w": 3, "h": 3}]})
        f = Field.objects.get(envelope=env)
        self.assertEqual((f.page, f.x, f.y), (2, 0.99, 0.0))    # kept on the page
        self.assertLessEqual(f.x + f.w, 1.0001)
        self.assertEqual(Entry.objects.count(), 0)               # a draft leaves no trace in the ledger
        self.client.force_login(self.boss)
        self.client.post(f"/files/sign/{env.pk}/do/", {"do": "delete"})
        self.assertFalse(Envelope.objects.filter(pk=env.pk).exists())

    def test_pages_for_the_sender(self):
        env = self.envelope()
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/files/sign/"), "Kololi flat 3")
        page = self.client.get(f"/files/sign/{env.pk}/")
        self.assertContains(page, "WhatsApp")
        self.assertContains(page, "wa.me/2207000001")
        self.assertContains(self.client.get("/files/sign/ledger/"), "The ledger adds up")
        self.assertEqual(self.client.get(f"/files/sign/{env.pk}/pdf/").status_code, 200)
        self.client.force_login(self.awa)                          # not hers
        self.assertEqual(self.client.get(f"/files/sign/{env.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/files/sign/{env.pk}/pdf/").status_code, 404)
        self.assertNotContains(self.client.get("/files/sign/"), "Kololi flat 3")
        r = self.client.get(f"/files/sign/new/?file={self.pdf_file(self.boss).pk}")   # someone else's file
        self.assertEqual(r.status_code, 400)

    def test_the_editor_saves_and_sends(self):
        self.client.force_login(self.awa)
        f = self.pdf_file(self.awa)
        r = self.client.get(f"/files/sign/new/?file={f.pk}")
        env = Envelope.objects.get(sender=self.awa)
        self.assertRedirects(r, f"/files/sign/{env.pk}/", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"/files/sign/{env.pk}/"), "Send for signing")
        body = {"title": "Lease", "order": "any", "send": True,
                "signers": [{"key": "n1", "name": "Musa Bah", "phone": "+2203000000"}],
                "fields": [{"signer": "n1", "kind": "signature", "page": 1, "x": .1, "y": .8, "w": .3, "h": .05}]}
        r = self.client.post(f"/files/sign/{env.pk}/save/", json.dumps(body), content_type="application/json")
        self.assertEqual(r.json()["status"], "sent", r.content)
        env.refresh_from_db()
        self.assertEqual(env.base_url, "http://testserver")
        r = self.client.post(f"/files/sign/{env.pk}/save/", json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_upload_a_pdf(self):
        self.client.force_login(self.boss)
        up = io.BytesIO(sample_pdf())
        up.name = "contract.pdf"
        r = self.client.post("/files/sign/new/", {"pdf": up})
        env = Envelope.objects.get(source_name="contract.pdf")
        self.assertRedirects(r, f"/files/sign/{env.pk}/", fetch_redirect_response=False)
        bad = io.BytesIO(b"not a pdf")
        bad.name = "x.pdf"
        self.assertContains(self.client.post("/files/sign/new/", {"pdf": bad}), "not a PDF", status_code=400)

    def test_finishing_is_tried_again(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        with mock.patch.object(service, "render", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                service.sign(env.signers.get(), {"consent": True, "signature": ink()}, "1.2.3.4", "ua")
        env.refresh_from_db()
        self.assertEqual(env.status, "sent")
        from apps.easysign.tasks import tick
        with mock.patch.object(sentinel, "due", return_value=False):
            tick()
        env.refresh_from_db()
        self.assertEqual(env.status, "completed")


# ─────────────────────────── the sentinel network ───────────────────────────
class FakeTapTap:
    """Plays TapTap: keeps what boxes give, hands out a peer's blocks to witness, returns receipts."""

    def __init__(self):
        self.bodies = []
        self.peer_priv, self.peer_pub, _, _ = new_keys()
        self.peer_blocks = []
        self.receipts = []
        self.tasks = []
        self.have = 0

    def peer_block(self, height, prev=None, root=None):
        hdr = {"v": 1, "aid": PEER, "height": height, "at": "2026-12-15T10:00:00.000000+00:00", "first": height,
               "last": height, "root": root or ledger.sha(str(height).encode()),
               "prev": prev or (self.peer_blocks[-1]["hash"] if self.peer_blocks else ledger.GENESIS)}
        h = ledger.header_hash(hdr)
        b = dict(hdr, hash=h, pub=self.peer_pub, sig=ed_sign(self.peer_priv, bytes.fromhex(h)), name="Brikama box")
        self.peer_blocks.append(b)
        return b

    def __call__(self, body, timeout=30):
        self.bodies.append(body)
        for b in body["blocks"]:
            self.have = max(self.have, b["height"])
            self.receipts.append({"height": b["height"], "hash": b["hash"], "aid": PEER, "name": "Brikama box",
                                  "pub": self.peer_pub, "at": "2026-12-15T10:01:00+00:00",
                                  "sig": ed_sign(self.peer_priv, ledger.witness_statement(AID, b["height"],
                                                                                         b["hash"]))})
        out = {"ok": True, "have": self.have, "receipts": self.receipts, "cursor": len(self.receipts),
               "tasks": self.tasks, "peers": 2, "docs": [d["ref"] for d in body["docs"]]}
        self.tasks = []
        return out


class SentinelTests(Base):
    def setUp(self):
        super().setUp()
        self.tt = FakeTapTap()
        p = mock.patch.object(sentinel, "_post", self.tt)
        p.start()
        self.addCleanup(p.stop)

    def test_blocks_go_out_and_witnesses_come_back(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        ledger.seal()
        self.assertTrue(sentinel.due())
        out = sentinel.sync()
        self.assertGreaterEqual(out["published"], 2)
        sent = self.tt.bodies[0]
        self.assertEqual(sent["aid"], AID)
        self.assertEqual(len(sent["docs"]), 1)
        doc = sent["docs"][0]
        self.assertEqual(doc["final"], Envelope.objects.get().final_sha)
        self.assertNotIn("Awa", json.dumps(sent["docs"]))                 # fingerprints, never names
        self.assertNotIn("title", doc)
        b = Block.objects.get(height=doc["height"])
        self.assertTrue(ledger.proof_ok(doc["entry"], doc["path"], b.root))
        at = datetime.datetime.fromisoformat(doc["ent_at"])          # TapTap recomputes it from what it got
        self.assertEqual(ledger.entry_hash(doc["seq"], at, doc["kind"], doc["ref"], doc["data"], doc["prev"]),
                         doc["entry"])
        self.assertEqual(Witness.objects.count(), Block.objects.count())
        self.assertTrue(Envelope.objects.get().on_taptap)
        s = LedgerSync.get()
        self.assertEqual(s.published, Block.objects.count())
        self.assertTrue(ledger.verify()["ok"])
        self.assertFalse(sentinel.something_new())
        self.assertIn("Brikama box", service.proof(env)["witnesses"].values())

    def test_witnessing_other_servers(self):
        b1, b2 = self.tt.peer_block(1), self.tt.peer_block(2)
        self.tt.tasks = [b1, b2]
        sentinel.sync()
        self.assertEqual(PeerBlock.objects.filter(aid=PEER).count(), 2)
        # the witness signatures went out in the second round
        sent = self.tt.bodies[-1]["witness"]
        self.assertEqual([w["height"] for w in sent], [1, 2])
        _aid, _priv, pub = ledger.identity()
        self.assertTrue(ledger.ed_ok(pub, ledger.witness_statement(PEER, 2, b2["hash"]), sent[1]["sig"]))
        self.assertEqual(LedgerSync.get().pending, [])
        # a forged block (bad signature) is ignored
        forged = dict(self.tt.peer_block(3), sig="00" * 64)
        self.tt.tasks = [forged]
        sentinel.sync()
        self.assertFalse(PeerBlock.objects.filter(height=3).exists())
        self.assertFalse(Alarm.objects.exists())

    def test_a_server_that_rewrites_its_history_is_caught(self):
        self.tt.tasks = [self.tt.peer_block(1)]
        sentinel.sync()
        # the same server now shows another block 1
        self.tt.peer_blocks = []
        other = self.tt.peer_block(1, root="ab" * 32)
        self.tt.tasks = [other]
        sentinel.sync()
        a = Alarm.objects.get(kind="fork")
        self.assertEqual(a.aid, PEER)
        self.assertIn("two different blocks 1", a.detail)
        # its block 2 that does not follow the block 1 we saw
        self.tt.tasks = [self.tt.peer_block(2)]
        sentinel.sync()
        self.assertTrue(Alarm.objects.filter(kind="fork", detail__contains="does not follow").exists())
        # the alarms go to TapTap
        sentinel.sync()
        self.assertTrue(any(a["kind"] == "fork" for b in self.tt.bodies for a in b["alarms"]))
        self.assertEqual(LedgerSync.get().alarms_sent, Alarm.objects.count())

    def test_a_new_key_for_a_known_server_is_an_alarm(self):
        self.tt.tasks = [self.tt.peer_block(1)]
        sentinel.sync()
        self.tt.peer_priv, self.tt.peer_pub, _, _ = new_keys()
        self.tt.tasks = [self.tt.peer_block(2)]
        sentinel.sync()
        self.assertTrue(Alarm.objects.filter(kind="key", aid=PEER).exists())
        self.assertFalse(PeerBlock.objects.filter(height=2).exists())

    def test_a_receipt_for_another_hash_means_this_box_was_rewritten(self):
        ledger.append("sent", "ES-AAAA-BBBB", {"a": 1})
        b = ledger.seal()
        priv, pub, _, _ = new_keys()
        fake = "cd" * 32
        r = {"height": 1, "hash": fake, "aid": PEER, "pub": pub, "name": "Brikama box",
             "sig": ed_sign(priv, ledger.witness_statement(AID, 1, fake))}
        self.tt.receipts = [r]
        self.tt.have = 1
        LedgerSync.objects.filter(pk=LedgerSync.get().pk).update(published=1)
        sentinel.sync()
        self.assertTrue(Alarm.objects.filter(kind="rewrite").exists())
        self.assertFalse(Witness.objects.filter(block_hash=fake).exists())
        self.assertEqual(b.height, 1)

    def test_off_when_the_owner_says_so_or_the_box_does_not_check_in(self):
        st = SignSettings.get()
        st.sentinel = False
        st.save()
        self.assertEqual(sentinel.sync(), {"skipped": "off"})
        st.sentinel = True
        st.save()
        fc = FleetCheckin.get()
        fc.enabled = False
        fc.save()
        self.assertEqual(sentinel.sync(), {"skipped": "off"})
        self.assertEqual(self.tt.bodies, [])

    def test_taptap_unreachable(self):
        ledger.append("sent", "ES-AAAA-BBBB", {"a": 1})
        ledger.seal()
        with mock.patch.object(sentinel, "_post", side_effect=sentinel.SentinelError("TapTap can't be reached: x")):
            out = sentinel.sync()
        self.assertIn("can't be reached", out["error"])
        self.assertEqual(LedgerSync.get().published, 0)
        self.assertFalse(sentinel.due())                                 # it waits before trying again
        later = LedgerSync.get().last_sync + datetime.timedelta(seconds=sentinel.EVERY + 1)
        self.assertTrue(sentinel.due(now=later))
        sentinel.sync()
        self.assertEqual(LedgerSync.get().last_error, "")


# ─────────────────────────── sharing with the team (TapTap K, 20 Dec 2026) ───────────────────────────
class TeamTests(Base):
    """Shared with a team member like a file in Files: they see it under Shared with me, view or manage it, and get
    the signed PDF in Files. A team member asked to sign finds it under Waiting for my signature."""

    def setUp(self):
        super().setUp()
        self.lamin = self.person("lamin")
        self.musa = self.person("musa")

    def test_share_to_view_or_manage(self):
        env = self.envelope(send=False)
        self.client.force_login(self.awa)
        self.assertEqual(self.client.get(f"/files/sign/{env.pk}/").status_code, 404)        # not shared yet
        self.client.force_login(self.boss)
        with mock.patch("apps.core.background.notify") as told:
            r = self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.awa.pk, "level": "view"}),
                                 content_type="application/json")
        self.assertEqual(r.json()["shares"][0]["user"]["name"], "Awa")
        self.assertIn("Shared with you", told.call_args[0][1])
        self.assertEqual(told.call_args.kwargs["link"], f"/files/sign/{env.pk}/")
        self.client.force_login(self.awa)
        page = self.client.get(f"/files/sign/{env.pk}/")
        self.assertContains(page, "Shared with you to follow")
        self.assertNotContains(page, "data-send")                                      # no editor for a viewer
        self.assertEqual(self.client.post(f"/files/sign/{env.pk}/save/", "{}", content_type="application/json").status_code, 404)
        r = self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.musa.pk, "level": "view"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 403)                                           # only managers share on
        self.assertContains(self.client.get("/files/sign/?show=shared"), "Kololi flat 3")
        self.client.force_login(self.boss)
        self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.awa.pk, "level": "manage"}),
                         content_type="application/json")
        self.client.force_login(self.awa)
        self.assertContains(self.client.get(f"/files/sign/{env.pk}/"), "data-send")      # she may edit and send it
        r = self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.musa.pk, "level": "view"}),
                             content_type="application/json")
        self.assertEqual(len(r.json()["shares"]), 2)
        self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.musa.pk, "level": "none"}),
                         content_type="application/json")
        self.assertEqual(env.shares.count(), 1)

    def test_people_are_file_server_users_and_never_the_sender(self):
        env = self.envelope(send=False)
        self.client.force_login(self.boss)
        names = [p["name"] for p in self.client.get("/files/sign/people/?q=").json()["people"]]
        self.assertIn("Awa", names)
        self.assertNotIn("Bakary Foon", names)
        outsider = U.objects.create_user("guest", "g@x.gm", "pw")
        r = self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": outsider.pk, "level": "view"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"/files/sign/{env.pk}/share/", json.dumps({"user": self.boss.pk, "level": "view"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_a_team_member_signs_from_waiting_for_my_signature_and_gets_the_signed_pdf(self):
        env = service.from_file(self.boss, self.pdf_file(self.boss))
        service.prepare(env, {"title": "Staff handbook", "order": "any", "signers": [
            {"key": "a", "name": "Awa Jallow", "email": "awa@x.gm", "user": self.awa.pk},
            {"key": "o", "name": "Outsider", "email": "", "user": U.objects.create_user("o", "", "pw").pk}],
            "fields": [{"signer": k, "kind": "signature", "page": 1, "x": 0.1 + 0.4 * i, "y": 0.7, "w": 0.3, "h": 0.06}
                       for i, k in enumerate("ao")]})
        a, o = env.signers.order_by("position")
        self.assertEqual((a.user_id, o.user_id), (self.awa.pk, None))                  # only file server users count
        self.client.force_login(self.lamin)
        service.share(env, self.lamin, "view", self.boss)
        with mock.patch("apps.core.background.notify") as told:
            service.send(env, "http://192.168.88.1")
        self.assertIn("Please sign", told.call_args_list[0][0][1])
        self.client.force_login(self.awa)
        page = self.client.get("/files/sign/")
        self.assertContains(page, "Waiting for my signature")
        a.refresh_from_db()
        self.assertContains(page, service.link(a))
        self.assertContains(self.client.get(f"/files/sign/{env.pk}/"), "Sign it now")
        self.sign_as(a)
        self.sign_as(o)
        env.refresh_from_db()
        self.assertEqual(env.status, "completed")
        f = env.final_file
        from apps.files.models import FileAccess
        self.assertEqual(set(FileAccess.objects.filter(file=f).values_list("user_id", flat=True)), {self.awa.pk, self.lamin.pk})
        self.client.force_login(self.lamin)
        self.assertEqual(self.client.get(f"/files/sign/{env.pk}/signed/").status_code, 200)
        page = self.client.get(f"/files/sign/{env.pk}/")
        self.assertNotContains(page, service.link(a))                                    # a viewer never gets signing links

    def test_sharing_after_completion_shares_the_signed_pdf(self):
        env = self.envelope(people=(("Awa Jallow", "awa@x.gm"),))
        self.sign_as(env.signers.get())
        env.refresh_from_db()
        service.share(env, self.musa, "view", self.boss)
        from apps.files.models import FileAccess
        self.assertTrue(FileAccess.objects.filter(file=env.final_file, user=self.musa).exists())


class MailSetupTests(Base):
    def test_the_page_saves_an_account_and_the_box_sends_with_it(self):
        from django.core import mail as djmail
        from apps.core.models import MailSettings
        from apps.core.services import mail
        self.assertFalse(mail.ready())
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/system/email/"), "Gmail / Google Workspace")
        r = self.client.post("/system/email/", {"action": "save", "host": "smtp.gmail.com", "port": "587", "security": "starttls",
                                                "username": "shop@gmail.com", "password": "app-pass-1234", "from_name": "Kerr Wi-Fi",
                                                "enabled": "1"}, follow=True)
        self.assertContains(r, "Saved")
        m = MailSettings.get()
        self.assertTrue(m.enabled and mail.ready())
        self.assertNotIn("app-pass", m.password_enc)
        self.assertEqual(mail.unlock(m.password_enc), "app-pass-1234")
        self.assertEqual(mail.sender(), "Kerr Wi-Fi <shop@gmail.com>")
        ok, err = mail.send("awa@x.gm", "Payslip", "Hello", attachments=[("p.pdf", b"%PDF-1", "application/pdf")])
        self.assertTrue(ok, err)
        self.assertEqual(djmail.outbox[-1].to, ["awa@x.gm"])
        self.assertEqual(djmail.outbox[-1].attachments[0][0], "p.pdf")
        page = self.client.get("/system/email/")
        self.assertContains(page, "saved (encrypted)")
        self.assertNotContains(page, "app-pass-1234")                                     # never shown again
        self.client.post("/system/email/", {"action": "save", "host": "smtp.gmail.com", "port": "587", "security": "starttls",
                                            "username": "shop@gmail.com", "enabled": "1"})
        self.assertEqual(mail.unlock(MailSettings.get().password_enc), "app-pass-1234")   # kept when left blank

    def test_the_test_button_reports_the_servers_answer_in_plain_words(self):
        import smtplib
        from apps.core.models import MailSettings
        self.client.force_login(self.boss)
        with mock.patch("django.core.mail.backends.smtp.EmailBackend.send_messages",
                        side_effect=smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")):
            r = self.client.post("/system/email/", {"action": "test", "host": "smtp.gmail.com", "port": "587",
                                                    "security": "starttls", "username": "shop@gmail.com", "password": "x",
                                                    "enabled": "1", "test_to": "me@x.gm"}, follow=True)
        self.assertContains(r, "app password")
        self.assertFalse(MailSettings.get().last_test_ok)
        self.client.force_login(self.awa)
        self.assertEqual(self.client.get("/system/email/").status_code, 403)

    def test_the_backend_sends_through_the_account_with_its_address(self):
        from django.core import mail as djmail
        from django.core.mail import get_connection, send_mail
        from apps.core.models import MailSettings
        from apps.core.services import mail
        MailSettings.objects.update_or_create(pk=MailSettings.get().pk, defaults={
            "enabled": True, "host": "smtp.x.gm", "username": "acc@x.gm", "from_name": "Kerr", "reply_to": "boss@x.gm"})
        inner = get_connection("django.core.mail.backends.locmem.EmailBackend")
        with override_settings(EMAIL_BACKEND="apps.core.services.mail.Backend"), \
                mock.patch.object(mail, "connection_for", return_value=inner):
            send_mail("Daily report", "Sales 1,200", None, ["boss@x.gm"])
        m = djmail.outbox[-1]
        self.assertEqual((m.from_email, m.reply_to), ("Kerr <acc@x.gm>", ["boss@x.gm"]))
        self.assertEqual(MailSettings.get().sent, 1)
        MailSettings.objects.update(enabled=False)
        with override_settings(EMAIL_BACKEND="apps.core.services.mail.Backend", EMAIL_HOST="", EHS_EMAIL_FALLBACK=""), \
                mock.patch("django.core.mail.backends.console.EmailBackend.send_messages", return_value=1) as console:
            send_mail("x", "y", None, ["a@x.gm"])
        console.assert_called_once()                                    # no account: the log, as before
