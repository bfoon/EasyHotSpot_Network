"""The box's own AI: Ollama sealed on the box (agent/localai.py, apps/ai/local.py), what it reads
(apps/ai/knowledge.py), Ask your box and the document assistant (apps/ai/docs.py, views_local.py)."""
import hashlib
import io
import json
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from agent import localai
from apps.ai import docs as D
from apps.ai import knowledge as K
from apps.ai import local as L
from apps.ai.models import AiJob, AiSettings, KnowledgeChunk, KnowledgeDoc
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.files.models import File
from apps.office import html, store
from tests.test_files import Base


def fake_embed(model, texts, timeout=300):
    """Bag of words hashed into 64 numbers: documents sharing words point the same way."""
    out = []
    for t in texts:
        v = [0.0] * 64
        for w in K.words(t):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
        out.append(v)
    return out


class FakeRunner:
    def __init__(self):
        self.ran, self.files = [], {}

    def run(self, cmd, timeout=None):
        self.ran.append(cmd)
        return 0, "", ""

    def write(self, path, text, mode=0o644):
        self.files[path] = text

    def remove(self, path):
        self.files.pop(path, None)

    def read(self, path):
        return self.files.get(path)


class EngineUnitTests(SimpleTestCase):
    def setUp(self):
        for k in (L.PULL_KEY, L.QUEUE_KEY, L.LOCK_KEY):                          # the download queue lives in the cache
            cache.delete(k)
        self.addCleanup(lambda: [cache.delete(k) for k in (L.PULL_KEY, L.QUEUE_KEY, L.LOCK_KEY)])

    def test_the_engine_is_sealed_except_while_it_downloads(self):
        sealed, open_ = localai.unit_text(2, 2048), localai.unit_text(2, 2048, net=True)
        for t in (sealed, open_):
            self.assertIn("OLLAMA_HOST=127.0.0.1:11434", t)
            self.assertIn("ProtectSystem=strict", t)
            self.assertIn("MemoryMax=2048M", t)
            self.assertIn("CPUQuota=200%", t)
            self.assertIn("User=ehs-ollama", t)
        self.assertIn("IPAddressDeny=any", sealed)
        self.assertNotIn("IPAddressDeny", open_)

        agent = type("A", (), {"runner": FakeRunner()})()
        localai.cmd_localai_net(agent, open_=True)
        self.assertNotIn("IPAddressDeny", agent.runner.files[localai.UNIT])
        localai.cmd_localai_net(agent, open_=False)
        self.assertIn("IPAddressDeny=any", agent.runner.files[localai.UNIT])
        self.assertIn(["systemctl", "restart", "ehs-ollama"], agent.runner.ran)

    def test_the_engine_holds_the_whole_question(self):
        """Ollama's default context (4096 tokens) is less than the assistant's question with its tools: it dropped the
        start. The engine now holds 8192, with the model kept loaded between questions."""
        t = localai.unit_text(2, 2048)
        self.assertIn("OLLAMA_CONTEXT_LENGTH=8192", t)
        self.assertIn("OLLAMA_KEEP_ALIVE=30m", t)
        self.assertIn("OLLAMA_FLASH_ATTENTION=1", t)

    def test_an_engine_installed_before_gets_the_new_settings_once(self):
        agent = type("A", (), {"runner": FakeRunner()})()
        old = localai.unit_text(2, 2048).replace("Environment=OLLAMA_CONTEXT_LENGTH=8192\n", "")
        agent.runner.files[localai.UNIT] = old
        agent.runner.files[f"{localai.MODELS}/.ehs-limits"] = "2 2048\n"
        with mock.patch.object(localai, "_settings", return_value=(2, 2048)):
            self.assertEqual(localai.cmd_localai_tune(agent), {"changed": True})
            self.assertEqual(agent.runner.files[localai.UNIT], localai.unit_text(2, 2048))
            self.assertIn(["systemctl", "try-restart", "ehs-ollama"], agent.runner.ran)
            agent.runner.ran.clear()
            self.assertEqual(localai.cmd_localai_tune(agent), {"changed": False})    # nothing to do: no restart
            agent.runner.files[localai.UNIT] = localai.unit_text(2, 2048, net=True)    # a download runs: leave it
            self.assertEqual(localai.cmd_localai_tune(agent), {"changed": False})
        self.assertEqual(agent.runner.ran, [])

    def test_a_second_install_does_not_download_ollama_again(self):
        agent = type("A", (), {"runner": FakeRunner()})()
        with mock.patch.object(localai.os.path, "exists", return_value=True), \
                mock.patch.object(localai, "cmd_localai_status", return_value={}):
            localai.cmd_localai_install(agent, 2, 2048)
        self.assertFalse([c for c in agent.runner.ran if "curl" in str(c)])
        self.assertIn([localai.BIN, "--version"], agent.runner.ran)
        agent = type("A", (), {"runner": FakeRunner()})()
        with mock.patch.object(localai.os.path, "exists", return_value=True), \
                mock.patch.object(localai, "cmd_localai_status", return_value={}):
            localai.cmd_localai_install(agent, 2, 2048, force=True)
        self.assertTrue([c for c in agent.runner.ran if "curl" in str(c)])

    def test_no_restart_when_nothing_changes(self):
        """A restart cuts a download that is running: only when open/sealed really changes."""
        agent = type("A", (), {"runner": FakeRunner()})()
        restarts = lambda: agent.runner.ran.count(["systemctl", "restart", "ehs-ollama"])   # noqa: E731
        self.assertTrue(localai.cmd_localai_net(agent, open_=True)["changed"])
        self.assertFalse(localai.cmd_localai_net(agent, open_=True)["changed"])
        self.assertEqual(restarts(), 1)
        localai.cmd_localai_net(agent, open_=False)
        localai.cmd_localai_net(agent, open_=False)
        self.assertEqual(restarts(), 2)

    def test_recommendations_fit_the_box(self):
        hw = {"ram_gb": 2, "cores": 2, "avx2": True, "arm": False}
        self.assertEqual(L.recommend(hw)[:2], ("qwen3:0.6b", "all-minilm"))
        self.assertEqual(L.recommend({**hw, "ram_gb": 4})[:2], ("qwen3:1.7b", "nomic-embed-text"))
        self.assertEqual(L.recommend({**hw, "ram_gb": 8})[:2], ("qwen3:4b", "embeddinggemma"))
        self.assertEqual(L.recommend({**hw, "ram_gb": 8, "avx2": False})[0], "qwen3:1.7b")   # no AVX2: smaller, quicker
        self.assertEqual(L.limits({"ram_gb": 8, "cores": 4}), (2, 4096))                       # the hotspot comes first

    def test_a_download_opens_the_network_and_always_seals_it_again(self):
        calls = []

        class R:
            status_code = 200

            def iter_lines(self):
                yield json.dumps({"status": "pulling", "total": 100, "completed": 40}).encode()
                yield json.dumps({"error": "disk full"}).encode()

        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append((cmd, kw)) or {}), \
                mock.patch.object(L, "running", return_value="0.20"), mock.patch.object(L, "_post", return_value=R()), \
                mock.patch.object(L.time, "sleep"):
            with self.assertRaisesMessage(L.LocalError, "disk full"):
                L.pull("qwen3:1.7b")
        self.assertEqual([c[1]["open_"] for c in calls], [True, False])
        self.assertEqual(cache.get(L.PULL_KEY)["state"], "failed")
        with self.assertRaisesMessage(L.LocalError, "not a model name"):
            L.pull("qwen3; rm -rf /")

    def fake_engine(self, script):
        """_post → a stream per model name; ``script[name]`` is a list of attempts, each a list of lines or an
        exception to raise midway."""
        import requests
        tries = {}

        class R:
            status_code = 200

            def __init__(self, lines):
                self.lines = lines

            def iter_lines(self):
                for ln in self.lines:
                    if isinstance(ln, Exception):
                        raise ln
                    yield json.dumps(ln).encode()

        def post(path, body, **kw):
            n = body["model"]
            i = tries.get(n, 0)
            tries[n] = i + 1
            return R(script[n][min(i, len(script[n]) - 1)])
        self.requests = requests
        return post, tries

    def test_two_models_one_after_the_other_in_one_opening(self):
        """Install & switch on: the chat and the search model. Never side by side (that cut each other off)."""
        ok = [{"status": "pulling", "total": 100, "completed": 50}, {"status": "success"}]
        post, tries = self.fake_engine({"qwen3:1.7b": [ok], "nomic-embed-text": [ok]})
        calls = []
        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append(kw["open_"]) or {}), \
                mock.patch.object(L, "running", return_value="0.20"), mock.patch.object(L, "_post", side_effect=post):
            self.assertEqual(L.pull_all(["qwen3:1.7b", "nomic-embed-text"]), "done")
        self.assertEqual(calls, [True, False])                                    # opened once, sealed once
        self.assertEqual(tries, {"qwen3:1.7b": 1, "nomic-embed-text": 1})
        self.assertEqual((cache.get(L.PULL_KEY)["state"], cache.get(L.QUEUE_KEY)), ("success", []))

    def test_a_cut_download_continues(self):
        """"ChunkedEncodingError: Response ended prematurely" — the download goes on where it stopped."""
        import requests
        cut = [{"status": "pulling", "total": 100, "completed": 30},
               requests.exceptions.ChunkedEncodingError("Response ended prematurely")]
        ok = [{"status": "pulling", "total": 100, "completed": 100}, {"status": "success"}]
        post, tries = self.fake_engine({"qwen3:1.7b": [cut, cut, ok]})
        with mock.patch("agent.client.call", return_value={}), mock.patch.object(L, "running", return_value="0.20"), \
                mock.patch.object(L, "_post", side_effect=post), mock.patch.object(L.time, "sleep"):
            self.assertEqual(L.pull("qwen3:1.7b"), "done")
        self.assertEqual(tries["qwen3:1.7b"], 3)
        # always cut: a clear message, and the network sealed again
        post, tries = self.fake_engine({"qwen3:1.7b": [cut]})
        calls = []
        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append(kw["open_"]) or {}), \
                mock.patch.object(L, "running", return_value="0.20"), mock.patch.object(L, "_post", side_effect=post), \
                mock.patch.object(L.time, "sleep"):
            with self.assertRaisesMessage(L.LocalError, "continues where it stopped"):
                L.pull("qwen3:1.7b")
        self.assertEqual((tries["qwen3:1.7b"], calls), (L.TRIES, [True, False]))
        # the engine says no: not retried, said plainly
        post, tries = self.fake_engine({"qwen9:99b": [[{"error": "pull model manifest: file does not exist"}]]})
        with mock.patch("agent.client.call", return_value={}), mock.patch.object(L, "running", return_value="0.20"), \
                mock.patch.object(L, "_post", side_effect=post), mock.patch.object(L.time, "sleep"):
            with self.assertRaisesMessage(L.LocalError, "no model by that name"):
                L.pull("qwen9:99b")
        self.assertEqual(tries["qwen9:99b"], 1)

    def test_a_second_download_joins_the_running_one(self):
        cache.add(L.LOCK_KEY, 1, 60)                                              # a download is running
        with mock.patch("agent.client.call") as call:
            self.assertEqual(L.pull("gemma3:1b"), "queued")
            call.assert_not_called()                                              # no restart under its feet
        self.assertEqual(cache.get(L.QUEUE_KEY), ["gemma3:1b"])
        cache.delete(L.LOCK_KEY)                                                  # the running one takes the queue
        ok = [{"status": "success"}]
        post, tries = self.fake_engine({"gemma3:1b": [ok], "all-minilm": [ok]})
        with mock.patch("agent.client.call", return_value={}), mock.patch.object(L, "running", return_value="0.20"), \
                mock.patch.object(L, "_post", side_effect=post):
            L.pull("all-minilm")
        self.assertEqual(set(tries), {"gemma3:1b", "all-minilm"})

    def test_hidden_thinking_is_removed(self):
        self.assertEqual(L.clean("<think>hmm</think>\nThe answer."), "The answer.")


class Box(Base):
    """Awa and Lamin use the file server; the boss is an admin. The engine answers from a fake."""

    def setUp(self):
        super().setUp()
        Module.objects.update_or_create(key="ai", defaults={"enabled": True})
        invalidate()
        s = AiSettings.get()
        s.local_chat_model, s.local_embed_model, s.index_encrypted = "qwen3:1.7b", "", True
        s.save()
        self.p = [mock.patch.object(L, "running", return_value="0.20.0"),
                  mock.patch.object(L, "stream", side_effect=self.answer),
                  mock.patch("apps.ai.tasks.ai_job.delay", side_effect=lambda jid: D.run(jid)),
                  mock.patch("apps.ai.tasks.knowledge_index.delay")]
        for p in self.p:
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.asked = []
        self.lease = store.new_office(self.awa, self.awa_root(), "doc", "Lease with Mr Ceesay",
                                      html.blank_doc("<h1>Lease</h1><p>The rent is 5000 dalasi a month, paid on the 5th.</p>"
                                                     "<p>The landlord repairs the roof before the rainy season.</p>"))
        self.notes = self.upload(self.lamin, self.root(self.lamin), "lamin-notes.txt", b"Lamin's private salary note: 9999.")

    def awa_root(self):
        from apps.files import access
        return access.personal_root(self.awa)

    def answer(self, model, messages, system="", options=None, on_text=None, timeout=1800):
        text = messages[-1]["content"]
        self.asked.append((model, system, text))
        out = "The rent is 5000 dalasi [1]." if "rent" in text.lower() else "Done."
        if on_text:
            on_text(out[:5])
            on_text(out)
        return out, 42


class KnowledgeTests(Box):
    def test_each_person_finds_only_what_they_may_open(self):
        r = K.index()
        self.assertGreaterEqual(r["read"], 2)
        found = K.search(self.awa, "how much is the rent")
        self.assertEqual(found[0]["title"], "Lease with Mr Ceesay.ehdoc")
        self.assertIn("5000 dalasi", found[0]["text"])
        self.assertFalse([f for f in K.search(self.lamin, "rent landlord roof") if f["source"] == "files" and "Lease" in f["title"]])
        self.assertFalse([f for f in K.search(self.awa, "salary note") if "lamin" in f["title"]])
        facts = [d.ref for d in K.allowed(self.boss).filter(source="facts")]
        self.assertIn("facts:money", facts)
        self.assertFalse(K.allowed(self.awa).filter(source="facts").exists())     # money and security: admins

    def test_encrypted_drives_are_sealed_in_the_index_or_left_out(self):
        K.index()
        c = KnowledgeChunk.objects.filter(doc__ref=str(self.lease.pk)).first()
        self.assertTrue(c.text.startswith("sealed:"))
        self.assertNotIn("dalasi", c.text)
        d, text = K.read(self.awa, c.doc_id)
        self.assertIn("5000 dalasi", text)
        self.assertEqual(K.read(self.lamin, c.doc_id)[0], None)
        AiSettings.objects.update(index_encrypted=False)
        K.index()
        self.assertFalse(KnowledgeDoc.objects.filter(source="files").exists())

    def test_only_what_changed_is_read_again_and_trashed_files_leave(self):
        K.index()
        again = K.index()
        self.assertEqual(again["read"], 0)
        store.save(self.lease, self.awa, html.blank_doc("<p>The rent is now 6000 dalasi.</p>"))
        self.assertEqual(K.index(only=["files"])["read"], 1)
        File.objects.filter(pk=self.lease.pk).update(trashed_at="2026-12-20T10:00:00Z")
        K.index(only=["files"])
        self.assertFalse(KnowledgeDoc.objects.filter(ref=str(self.lease.pk)).exists())

    def test_search_by_meaning_when_an_embedding_model_is_set(self):
        AiSettings.objects.update(local_embed_model="nomic-embed-text")
        with mock.patch.object(L, "embed", side_effect=fake_embed):
            K.index()
            self.assertTrue(KnowledgeChunk.objects.exclude(vec=None).exists())
            found = K.search(self.awa, "roof repairs before the rains")
        self.assertIn("Lease", found[0]["title"])

    def test_the_planner_pdfs_word_and_sheets_are_read(self):
        from apps.office.models import Plan, Task
        from tests.test_files_preview import docx, xlsx
        from tests.test_office import pdf
        p = Plan.objects.create(name="Shop move", owner=self.awa)
        Task.objects.create(plan=p, title="Order the new counter", due="2026-12-24")
        root = self.root(self.awa)
        self.upload(self.awa, root, "contract.pdf", pdf(2, "Contract"))
        self.upload(self.awa, root, "memo.docx", docx())
        self.upload(self.awa, root, "stock.xlsx", xlsx())
        K.index()
        self.assertTrue(K.search(self.awa, "order the new counter"))
        self.assertTrue([f for f in K.search(self.awa, "SECRET-NUMBER-4711") if f["title"] == "contract.pdf"])
        titles = set(KnowledgeDoc.objects.values_list("title", flat=True))
        self.assertTrue({"memo.docx", "stock.xlsx"} <= titles)
        self.assertFalse(K.allowed(self.lamin).filter(source="planner").exists())


class JobTests(Box):
    def test_ask_your_box_answers_with_sources_for_a_file_server_person(self):
        K.index()
        r = self.as_(self.awa).post("/ai/ask/", json.dumps({"question": "What is the rent?"}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content[:300])
        job = AiJob.objects.get()
        self.assertEqual((job.status, job.where, job.model), ("done", "box", "qwen3:1.7b"))
        self.assertIn("5000", job.result)
        self.assertEqual(job.sources[0]["title"], "Lease with Mr Ceesay.ehdoc")
        self.assertIn("[1] Lease with Mr Ceesay.ehdoc", self.asked[-1][2])       # the model got the numbered source
        live = self.as_(self.awa).get(f"/ai/jobs/{job.pk}/").json()["job"]
        self.assertIn("<p>", live["html"])
        self.assertEqual(self.as_(self.lamin).get(f"/ai/jobs/{job.pk}/").status_code, 404)   # someone else's
        self.assertContains(self.as_(self.awa).get("/ai/ask/"), "Answered on this box")

    def test_document_tasks_and_saving_the_result(self):
        r = self.as_(self.awa).post("/ai/docs/", json.dumps({"task": "summary", "file": str(self.lease.pk), "title": "Lease"}),
                                    content_type="application/json").json()
        self.assertTrue(r["ok"], r)
        job = AiJob.objects.get(pk=r["job"]["id"])
        self.assertEqual(job.status, "done")
        self.assertIn("5000 dalasi", self.asked[-1][2])
        r = self.as_(self.awa).post(f"/ai/jobs/{job.pk}/", "{}", content_type="application/json").json()
        self.assertTrue(r["ok"])
        f = File.objects.get(name=r["name"])
        self.assertEqual(f.folder, self.awa_root())
        self.assertTrue(r["url"].startswith("/files/office/doc/"))
        r = self.as_(self.lamin).post("/ai/docs/", json.dumps({"task": "summary", "file": str(self.lease.pk)}),
                                      content_type="application/json").json()
        self.assertEqual(AiJob.objects.get(pk=r["job"]["id"]).error, "You cannot open that file.")

    def test_long_texts_are_read_in_parts(self):
        long = ("The shop opens at eight. " * 60 + "\n\n") * 20
        job = D.start(self.awa, "doc", "long", {"task": "summary", "text": long})
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertGreater(len(self.asked), 2)
        self.assertIn("notes made from every part", self.asked[-1][2])
        self.asked.clear()
        D.start(self.awa, "doc", "tr", {"task": "translate", "lang": "French", "text": long})
        self.assertTrue(all("into French" in a[2] for a in self.asked))

    def test_writing_a_new_document_with_the_office_as_background(self):
        K.index()
        job = D.start(self.awa, "draft", "letter", {"task": "draft", "prompt": "A letter to the landlord about the roof and the rent",
                                                     "use_box": True})
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertIn("Lease with Mr Ceesay", self.asked[-1][2])

    def test_documents_never_go_to_the_cloud_unless_allowed(self):
        AiSettings.objects.update(local_chat_model="", enabled=True, provider="openai", model="gpt-x", api_key_enc="x")
        job = D.start(self.awa, "doc", "x", {"task": "summary", "text": "Private minutes."})
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIn("not sent to a cloud provider", job.error)
        AiSettings.objects.update(allow_cloud_docs=True)
        with mock.patch("apps.ai.llm.chat", return_value={"text": "Cloud summary.", "usage": {"in": 5, "out": 3}}) as c:
            job = D.start(self.awa, "doc", "x", {"task": "summary", "text": "Private minutes."})
        job.refresh_from_db()
        self.assertEqual((job.status, job.where, job.result), ("done", "cloud", "Cloud summary."))
        c.assert_called_once()

    def test_keep_everything_in_the_box_points_the_assistant_at_the_box(self):
        from apps.ai.llm import config_from_settings
        s = AiSettings.get()
        s.local_only, s.provider, s.model = True, "openai", "gpt-x"
        s.save()
        cfg = config_from_settings(AiSettings.get())
        self.assertEqual((cfg["provider"], cfg["base_url"], cfg["model"]), ("ollama", "http://127.0.0.1:11434/v1", "qwen3:1.7b"))

    def test_the_assistant_can_search_and_read_the_box(self):
        from apps.ai.tools import REGISTRY
        K.index()
        found = REGISTRY["search_box"].fn({"user": "awa"}, query="rent")
        self.assertIn("Lease", found[0]["title"])
        doc = REGISTRY["read_box_document"].fn({"user": "awa"}, doc=found[0]["doc"])
        self.assertIn("5000 dalasi", doc["text"])
        self.assertIn("error", REGISTRY["read_box_document"].fn({"user": "lamin"}, doc=found[0]["doc"]))
        self.assertTrue(REGISTRY["hotspot_report"].fn({"user": "boss"}))


class PageTests(Box):
    def test_the_engine_page_for_admins_only(self):
        st = {"installed": True, "version": "0.20.0", "active": True, "sealed": True, "models_bytes": 0, "threads": 2,
              "memory_mb": 4096, "arch": "amd64"}
        with mock.patch("agent.client.call", return_value=st), \
                mock.patch.object(L, "models", return_value=[{"name": "qwen3:1.7b", "size": 1400000000, "embed": False}]), \
                mock.patch.object(L, "loaded", return_value=[]):
            r = self.as_(self.boss).get("/ai/local/")
        self.assertContains(r, "Sealed:")
        self.assertContains(r, "answering")                    # qwen3:1.7b is the chosen model
        self.assertContains(r, "Keep everything in the box")
        self.assertNotEqual(self.as_(self.awa).get("/ai/local/").status_code, 200)
        r = self.as_(self.boss).post("/ai/local/", {"action": "privacy", "local_only": "on", "index_files": "on",
                                                    "index_planner": "on", "index_max_mb": "30"})
        s = AiSettings.get()
        self.assertEqual((s.local_only, s.allow_cloud_docs, s.index_max_mb), (True, False, 30))

    def test_install_runs_in_the_background(self):
        """Downloading Ollama can take longer than a page waits: the page queues it and follows it."""
        from apps.ai import tasks as T
        with mock.patch.object(T.local_install, "delay") as later:
            r = self.as_(self.boss).post("/ai/local/", {"action": "install"})
        self.assertEqual(r.status_code, 302)
        threads, mem, models = later.call_args[0]
        self.assertEqual(len(models), 2)
        self.assertEqual(AiSettings.get().local_chat_model, models[0])
        # the job: the engine, then its models one after the other
        calls = []
        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append(cmd) or {}), \
                mock.patch.object(L, "pull_all", return_value="done") as pulls:
            T.local_install(2, 2048, ["qwen3:1.7b", "nomic-embed-text"])
        self.assertEqual(calls, ["localai_install"])
        pulls.assert_called_once_with(["qwen3:1.7b", "nomic-embed-text"])
        # it fails (offline): the page says so
        with mock.patch("agent.client.call", side_effect=RuntimeError("download failed (offline?)")):
            T.local_install(2, 2048, ["qwen3:1.7b"])
        p = cache.get(L.PULL_KEY)
        self.assertEqual(p["state"], "failed")
        self.assertIn("download failed", p["error"])
        cache.delete(L.PULL_KEY)

    def test_a_finished_download_does_not_reload_the_page(self):
        """It reloaded again and again: the bar of a finished download made the page think one was running."""
        st = {"installed": True, "version": "0.20.0", "active": True, "sealed": True, "models_bytes": 0, "threads": 2,
              "memory_mb": 4096, "arch": "amd64"}
        cache.set(L.PULL_KEY, {"name": "qwen3:1.7b", "state": "success", "pct": 100, "queue": []})
        self.addCleanup(cache.delete, L.PULL_KEY)
        with mock.patch("agent.client.call", return_value=st), mock.patch.object(L, "models", return_value=[]), \
                mock.patch.object(L, "loaded", return_value=[]):
            r = self.as_(self.boss).get("/ai/local/").content.decode()
            self.assertRegex(r, r'data-la-pull hidden>')
            cache.set(L.PULL_KEY, {"name": "qwen3:1.7b", "state": "failed", "error": "no internet", "queue": []})
            r = self.as_(self.boss).get("/ai/local/").content.decode()
        self.assertRegex(r, r'class="la-pull bad" data-la-pull >')
        self.assertIn("qwen3:1.7b: no internet", r)
        from django.conf import settings
        js = (settings.BASE_DIR / "static/ai/box-ai.js").read_text()
        self.assertIn("let was = false;", js)            # only a download seen running reloads the page, once

    def test_the_document_assistant_lists_readable_files(self):
        UserProfile.objects.filter(user=self.awa).update(role="files")
        r = self.as_(self.awa).get("/ai/docs/files/?q=lease").json()
        self.assertEqual([f["name"] for f in r["files"]], ["Lease with Mr Ceesay.ehdoc"])
        self.assertContains(self.as_(self.awa).get(f"/ai/docs/?file={self.lease.pk}"), "Lease with Mr Ceesay.ehdoc")
        self.assertContains(self.as_(self.awa).get("/ai/docs/"), "Write a new one")

    def test_markdown_answers_become_clean_html(self):
        h = D.to_html("# Title\n\n- **one**\n- two\n\n| Kind | Value |\n|---|---|\n| Date | 5 Jan |\n\n<script>x</script>")
        self.assertIn("<h1>Title</h1>", h)
        self.assertIn("<li><b>one</b></li>", h)
        self.assertIn("<td>5 Jan</td>", h)
        self.assertNotIn("<script>", h)
        self.assertIn("&lt;script&gt;", h)
        _ = io  # (kept for the PDF helpers above)


class TerminalTests(Box):
    def run_cmd(self, *a):
        from django.core.management import call_command
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "ai", *a)
        return out.getvalue()

    def test_the_terminal(self):
        st = {"installed": True, "version": "0.20.0", "active": True, "sealed": True, "arch": "amd64"}
        with mock.patch("agent.client.call", return_value=st), mock.patch.object(L, "models", return_value=[]), \
                mock.patch.object(L, "loaded", return_value=[]):
            text = self.run_cmd("local", "status")
        self.assertIn("sealed", text)
        self.assertIn("qwen3:1.7b", text)
        self.assertIn("things", self.run_cmd("index"))
        self.assertIn("Done.", self.run_cmd("box", "How many vouchers are left?"))
        self.run_cmd("local", "private", "on")
        self.assertTrue(AiSettings.get().local_only)


class LocalAnswerTests(Box):
    """The assistant on the box's own engine: a question it can hold, time enough to answer, and a plain message
    when it is too slow (it was "HTTPConnectionPool(…): Read timed out. (read timeout=120)")."""
    ADVISOR = ("Study this network as its security advisor. Look with advisor_items (what is already noted), threat_map "
               "(24 h and 7 days), honeypot_sessions, router_security, traffic_summary and security_overview. Then write "
               "what the owner should know with record_note … buttons (take_action actions with exact args) … Do not call "
               "take_action yourself. End with a two-sentence summary.")

    def setUp(self):
        super().setUp()
        AiSettings.objects.update(enabled=True, local_only=True)
        cache.set(L.TUNED_KEY, 1)
        self.addCleanup(cache.delete, L.TUNED_KEY)

    def ask(self, text, post):
        from apps.ai import services
        from apps.ai.models import Conversation, Message
        conv = Conversation.objects.create(user=self.boss, kind="chat")
        Message.objects.create(conversation=conv, role="user", content=text)
        from tests.test_ai import KeptOpen
        with mock.patch("apps.ai.llm.requests.post", side_effect=post), mock.patch("apps.ai.llm._session", KeptOpen):
            return conv, services.run_turn(conv)

    @staticmethod
    def answer(sent, text="All quiet."):
        def post(url, headers=None, json=None, timeout=None):
            sent.append({"url": url, "tools": [t["function"]["name"] for t in json.get("tools", [])], "timeout": timeout})
            r = mock.Mock(status_code=200, text="")
            r.json.return_value = {"message": {"role": "assistant", "content": text}, "done": True} if url.endswith("/api/chat") else \
                {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}], "usage": {}}
            return r
        return post

    def test_only_the_tools_the_question_needs(self):
        sent = []
        _, out = self.ask(self.ADVISOR, self.answer(sent))
        self.assertEqual(out, "All quiet.")
        self.assertTrue(sent[0]["url"].startswith("http://127.0.0.1:11434/api/chat"))
        self.assertEqual(sorted(sent[0]["tools"]), sorted(["advisor_items", "threat_map", "honeypot_sessions",
                                                           "router_security", "traffic_summary", "security_overview",
                                                           "record_note", "take_action"]))
        self.assertEqual(sent[0]["timeout"], (10, 900))          # 15 minutes, not 120 seconds
        sent.clear()
        self.ask("Who is attacking the box and should I block them?", self.answer(sent))
        self.assertLessEqual(len(sent[0]["tools"]), 16)
        self.assertIn("top_attackers", sent[0]["tools"])
        self.assertIn("block_ip", sent[0]["tools"])

    def test_a_cloud_provider_keeps_every_tool_and_two_minutes(self):
        AiSettings.objects.update(local_only=False, provider="openai", model="gpt-x", base_url="")
        s = AiSettings.get()
        s.set_key("sk-test")
        s.save()
        sent = []
        self.ask(self.ADVISOR, self.answer(sent))
        self.assertGreater(len(sent[0]["tools"]), 30)
        self.assertEqual(sent[0]["timeout"], (10, 120))

    def test_too_slow_says_so_plainly(self):
        import requests

        from apps.ai import llm

        def slow(url, headers=None, json=None, timeout=None):
            raise requests.ReadTimeout("HTTPConnectionPool(host='127.0.0.1', port=11434): Read timed out.")
        with self.assertRaises(llm.LLMError) as e:
            self.ask(self.ADVISOR, slow)
        self.assertIn("engine on this box did not answer within 15 minutes", str(e.exception))
        self.assertIn("smaller model", str(e.exception))
        self.assertNotIn("HTTPConnectionPool", str(e.exception))

    def test_an_answer_stays_inside_the_worker_time_limit(self):
        from apps.ai import services
        sent = []
        clock = iter([0, 0, services.LOCAL_BUDGET - 30, services.LOCAL_BUDGET - 30])

        def post(url, headers=None, json=None, timeout=None):     # the engine asks for a tool, then time is up
            sent.append(timeout)
            r = mock.Mock(status_code=200, text="")
            r.json.return_value = {"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "security_overview", "arguments": {}}}]}, "done": True}
            return r
        with mock.patch("apps.ai.services.time.monotonic", side_effect=lambda: next(clock, services.LOCAL_BUDGET)):
            conv, out = self.ask(self.ADVISOR, post)
        self.assertEqual(len(sent), 1)
        self.assertIn("needs more time than one answer may take", out)

    def test_the_engine_gets_its_new_settings_at_the_next_answer(self):
        cache.delete(L.TUNED_KEY)
        calls = []
        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append(cmd) or {"changed": False}):
            self.ask("hello", self.answer([]))
            self.ask("hello again", self.answer([]))
        self.assertEqual(calls, ["localai_tune"])                 # once, not at every answer
        from apps.ai.models import Conversation
        cache.delete(L.TUNED_KEY)
        other = Conversation.objects.create(user=self.boss, kind="chat", busy=True)
        calls.clear()
        with mock.patch("agent.client.call", side_effect=lambda cmd, **kw: calls.append(cmd) or {}):
            self.assertFalse(L.ensure_tuned())                    # someone else's answer is being written: later
        self.assertEqual(calls, [])
        other.delete()

