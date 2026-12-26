"""API & access (keys, the gateway, MCP, the database API, the big switch), the AI's skills, tools and project work,
answers written as they come, System › Resources, and the public address through TapTap."""
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from agent.client import dry_agent
from agent.core import RecordingRunner
from apps.ai import builder, llm, services, skills
from apps.ai import tools as T
from apps.ai.models import ActionProposal, AiSettings, AiSkill, AiTool, Conversation, Message
from apps.core import resources as R
from apps.docker.models import AccessCall, AppAccess, DockerSettings, WebApp
from apps.docker.services import access as A
from apps.docker.services import appdb, share, webapps
from apps.docker.services.engine import DockerError
from apps.forge.models import MergeRequest, Pipeline, Repo
from apps.forge.services import git as G
from tests.test_github_link import AppBoot


class Server:
    """A small web server on 127.0.0.1: ``answers`` maps a path to (status, headers, [chunks]); it keeps what it was asked."""

    def __init__(self, answers):
        me = self
        self.asked = []

        class H(BaseHTTPRequestHandler):
            def _do(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                me.asked.append((self.command, self.path, dict(self.headers), body))
                status, headers, chunks = answers.get(self.path.split("?")[0], (404, {}, [b"{}"]))
                if callable(chunks):
                    chunks = chunks(body)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                for c in chunks:
                    self.wfile.write(c)
                    self.wfile.flush()
            do_GET = do_POST = do_PATCH = do_DELETE = _do

            def log_message(self, *a):
                pass
        self.s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.s.server_address[1]
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def close(self):
        self.s.shutdown()
        self.s.server_close()


def sse(*events):
    return [b"data: " + (e if isinstance(e, bytes) else json.dumps(e).encode()) + b"\n\n" for e in events]


SSE = {"Content-Type": "text/event-stream"}


class StreamTests(SimpleTestCase):
    def ask(self, answers, provider, path="", **cfg):
        s = Server(answers)
        self.addCleanup(s.close)
        seen = []
        out = llm.chat({"provider": provider, "base_url": f"http://127.0.0.1:{s.port}{path}", "model": "m", "api_key": "k", "on_text": seen.append, **cfg},
                       "sys", [{"role": "user", "content": "q"}], [{"name": "look", "description": "d", "parameters": {"type": "object", "properties": {"a": {"type": "string"}}}}])
        return out, seen, s

    def test_openai_style(self):
        d = lambda **k: {"choices": [{"delta": k}]}                                              # noqa: E731
        out, seen, s = self.ask({"/chat/completions": (200, SSE, sse(
            d(content="Hel"), d(content="lo"), d(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "look", "arguments": '{"a": '}}]),
            d(tool_calls=[{"index": 0, "function": {"arguments": '"x"}'}}]), {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}, b"[DONE]"))}, "openai")
        self.assertEqual(seen, ["Hel", "Hello"])
        self.assertEqual((out["text"], out["tool_calls"], out["usage"]), ("Hello", [{"id": "c1", "name": "look", "args": {"a": "x"}}], {"in": 7, "out": 3}))
        self.assertTrue(json.loads(s.asked[0][3])["stream"])

    def test_a_provider_that_does_not_stream_still_answers(self):
        whole = json.dumps({"choices": [{"message": {"content": "plain"}}], "usage": {}}).encode()

        def pick(body):
            return [whole]
        out, _, _ = self.ask({"/chat/completions": (200, {"Content-Type": "application/json"}, pick)}, "custom")
        self.assertEqual(out["text"], "plain")
        calls = []

        class Resp:
            def __init__(self, status, data):
                self.status_code, self.headers, self.text, self._d = status, {"Content-Type": "application/json"}, "", data

            def json(self):
                return self._d

        def send(url, headers, body, timeout, stream=False):
            calls.append(body.get("stream", False))
            return Resp(400, {"error": "stream not supported"}) if stream else Resp(200, json.loads(whole))
        with mock.patch("apps.ai.llm._send", side_effect=send):
            self.assertEqual(llm.chat({"provider": "mistral", "base_url": "https://x", "model": "m", "on_text": print}, "", [])["text"], "plain")
        self.assertEqual(calls, [True, False])

    def test_anthropic_streams_and_caches_the_instructions(self):
        out, seen, s = self.ask({"/messages": (200, SSE, sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 5, "cache_read_input_tokens": 4000}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "look", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a":'}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"y"}'}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}}))}, "anthropic")
        self.assertEqual((out["text"], out["tool_calls"][0]["args"], out["stop"], out["usage"]), ("Hi", {"a": "y"}, "tool_use", {"in": 405, "out": 9}))
        self.assertEqual(seen, ["Hi"])
        self.assertEqual(json.loads(s.asked[0][3])["system"][0]["cache_control"], {"type": "ephemeral"})

    def test_the_box_s_engine_does_not_think_out_loud(self):
        nd = [json.dumps(x).encode() + b"\n" for x in (
            {"message": {"content": "<think>hmm"}}, {"message": {"content": "</think> Yes"}},
            {"message": {"tool_calls": [{"function": {"name": "look", "arguments": {"a": "z"}}}]}}, {"done": True, "prompt_eval_count": 11, "eval_count": 2})]
        out, seen, s = self.ask({"/api/chat": (200, {"Content-Type": "application/x-ndjson"}, nd)}, "ollama", "/v1")
        self.assertEqual((out["text"], out["tool_calls"][0]["args"], out["usage"]), ("Yes", {"a": "z"}, {"in": 11, "out": 2}))
        self.assertEqual(seen[-1], "Yes")
        self.assertNotIn("hmm", "".join(seen))
        self.assertFalse(json.loads(s.asked[0][3])["think"])

    def test_an_error_in_the_middle(self):
        with self.assertRaisesRegex(llm.LLMError, "overloaded"):
            self.ask({"/messages": (200, SSE, sse({"type": "error", "error": {"message": "overloaded"}}))}, "anthropic")


class Base(AppBoot):
    def setUp(self):
        super().setUp()
        s = AiSettings.get()
        s.enabled, s.provider, s.model, s.action_mode = True, "openai", "m", "approve"
        s.set_key("k")
        s.save()
        repo = Repo(name="shop")
        G.init(repo)
        repo.save()
        self.sha = G.commit_files(repo, "main", {"app.py": b"def total(x):\n    return x + 1\n", ".env": b"SECRET=1", "README.md": b"shop"}, "first", "boss")
        self.repo = repo
        self.app = webapps.create("shop", title="Shop", repo=repo, branch="main", port=8000, start=False)
        WebApp.objects.filter(pk=self.app.pk).update(status="running")
        self.app.refresh_from_db()

    def give(self, kind="key", **kw):
        row = AppAccess(kind=kind, app=self.app, name=kw.pop("name", "Phone app"), **{"scopes": ["view", "code", "commit"], **kw})
        key = A.new_key(row) if kind == "key" else ""
        row.save()
        return row, key

    def call(self, method, path, key, body=None, **kw):
        return self.client.generic(method, f"/gw/shop/{path}", json.dumps(body) if body is not None else b"", content_type="application/json",
                                   HTTP_AUTHORIZATION=f"Bearer {key}", **kw)


class GatewayTests(Base):
    def test_a_key_opens_what_it_may_and_nothing_else(self):
        row, key = self.give(scopes=["view"])
        self.client.logout()
        r = self.call("GET", "", key)
        self.assertEqual((r.status_code, sorted(r.json()["operations"])), (200, ["logs", "status"]))
        self.assertEqual(self.call("POST", "do/status", key).json()["status"], "running")
        r = self.call("POST", "do/read_file", key, {"path": "app.py"})
        self.assertEqual(r.status_code, 403)
        self.assertIn("Read its code", r.json()["error"])
        for bad in ("", "ehk_wrong", key[:-1]):
            self.assertEqual(self.call("GET", "", bad).status_code, 401)
        self.assertEqual(self.client.get("/gw/other/", HTTP_X_API_KEY=key).status_code, 401, "a key is for one app")
        row.refresh_from_db()
        self.assertEqual(row.calls, 2)
        self.assertNotIn(key, json.dumps([row.key_hash, row.key_hint]))
        self.assertIn("/gw/shop/do/status", self.call("GET", "openapi.json", key).json()["paths"])

    def test_stop_means_now(self):
        row, key = self.give()
        ok = lambda: self.call("POST", "do/status", key).status_code                             # noqa: E731
        self.assertEqual(ok(), 200)
        self.client.post("/docker/access/", {"a": "off", "pk": str(row.pk)})
        self.assertEqual(ok(), 403)
        self.client.post("/docker/access/", {"a": "on", "pk": str(row.pk)})
        self.client.post("/docker/access/", {"a": "stop"})
        self.assertEqual(ok(), 403)
        self.assertContains(self.client.get("/docker/access/"), "Everything is stopped")
        self.client.post("/docker/access/", {"a": "resume"})
        self.assertEqual(ok(), 200)
        AppAccess.objects.filter(pk=row.pk).update(expires=timezone.now())
        self.assertEqual(ok(), 403)

    def test_limits(self):
        row, key = self.give(rate=2, only_from="10.0.0.0/8", origins="https://shop.example")
        self.assertEqual(self.call("GET", "", key).status_code, 403)
        real = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_REAL_IP": "10.1.1.1"}
        r = self.call("GET", "", key, HTTP_ORIGIN="https://shop.example", **real)
        self.assertEqual((r.status_code, r["Access-Control-Allow-Origin"]), (200, "https://shop.example"))
        self.assertNotIn("Access-Control-Allow-Origin", self.call("GET", "", key, HTTP_ORIGIN="https://evil.example", **real))
        self.assertEqual(self.call("GET", "", key, **real).status_code, 429)
        self.assertEqual(self.client.options("/gw/shop/").status_code, 204)

    def test_the_app_through_the_box(self):
        s = Server({"/api/x": (200, {"Content-Type": "application/json", "Set-Cookie": "ehs_session=stolen"}, [b'{"ok": 1}'])})
        self.addCleanup(s.close)
        WebApp.objects.filter(pk=self.app.pk).update(host_port=s.port)
        _, key = self.give(scopes=["site"])
        r = self.client.post("/gw/shop/app/api/x?q=a%20b", '{"n": 1}', content_type="application/json", HTTP_X_API_KEY=key, HTTP_AUTHORIZATION="Token app")
        self.assertEqual((r.status_code, b"".join(r.streaming_content)), (200, b'{"ok": 1}'))
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertFalse(r.cookies)
        self.assertEqual(r["Content-Security-Policy"], "sandbox")
        m, path, h, body = s.asked[0]
        self.assertEqual((m, path, body, h["Authorization"]), ("POST", "/api/x?q=a%20b", b'{"n": 1}', "Token app"))
        self.assertNotIn(key, json.dumps(h), "the key stays on the box")
        self.assertNotIn("a%20b", AccessCall.objects.first().what)

    def test_mcp(self):
        _, key = self.give()
        rpc = lambda method, id=1, **p: self.call("POST", "mcp", key, {"jsonrpc": "2.0", "id": id, "method": method, "params": p}).json()   # noqa: E731
        self.assertEqual(rpc("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.call("POST", "mcp", key, {"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code, 202)
        names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
        self.assertIn("commit", names)
        self.assertNotIn("deploy", names)
        r = rpc("tools/call", name="read_file", arguments={"path": "app.py"})["result"]
        self.assertFalse(r["isError"])
        self.assertIn("return x + 1", r["content"][0]["text"])
        self.assertTrue(rpc("tools/call", name="deploy", arguments={})["result"]["isError"])
        self.assertEqual(rpc("nope")["error"]["code"], -32601)

    def test_pages(self):
        self.assertContains(self.client.get("/docker/access/"), "Nobody has access yet")
        r = self.client.post("/docker/access/new/", {"kind": "key", "target": "shop", "name": "Till", "scope": ["data_write", "view"], "days": "7", "rate": "9"})
        row = AppAccess.objects.get()
        self.assertEqual((sorted(row.scopes), row.rate, bool(row.expires)), (["data", "data_write", "view"], 9, True))
        key = r.content.decode().split('id="acKey">')[1].split("<")[0]
        self.assertEqual(A.by_key(key, "shop").pk, row.pk)
        page = self.client.get(f"/docker/access/{row.pk}/")
        self.assertNotContains(page, key)
        self.assertContains(page, "/gw/shop")
        self.client.post(f"/docker/access/{row.pk}/", {"a": "new_key"})
        with self.assertRaises(A.AccessError):
            A.by_key(key, "shop")
        page = self.client.get("/docker/apps/shop/")
        self.assertContains(page, "Till")
        self.assertContains(page, "Public through TapTap")


class CommitTests(Base):
    def test_its_own_branch_waits_for_the_owner(self):
        row, _ = self.give(name="Claude")
        out = A.run(row, "commit", {"message": "Fix the total", "edits": [{"path": "app.py", "find": "x + 1", "replace": "x"}],
                                    "files": [{"path": "docs/a.md", "content": "hi"}]})
        self.assertEqual((out["branch"], out["merge_request"]), ("ai/claude", 1))
        self.assertEqual(G.refs(self.repo)["heads"]["main"], self.sha, "the live branch is not touched")
        self.assertFalse(Pipeline.objects.exists(), "nothing runs what nobody has read")
        out = A.run(row, "commit", {"message": "More", "files": [{"path": "docs/a.md", "content": None}]})
        self.assertEqual((MergeRequest.objects.count(), out["merge_request"]), (1, 1))
        self.assertNotIn("docs/a.md", A.run(row, "files", {})["files"])
        self.assertIn("return x\n", A.run(row, "read_file", {"path": "app.py"})["text"] + "\n", "it reads its own work first")
        self.assertIn("return x + 1", A.run(row, "read_file", {"path": "app.py", "branch": "main"})["text"])

    def test_straight_onto_the_live_branch_deploys(self):
        row, _ = self.give(commit_to="live")
        out = A.run(row, "commit", {"message": "Fix", "edits": [{"path": "app.py", "find": "x + 1", "replace": "x"}]})
        self.assertEqual(out["branch"], "main")
        self.assertIn("pipeline #1", out["note"])
        self.assertTrue(Pipeline.objects.filter(repo=self.repo).exists())

    def test_what_it_can_not_do(self):
        row, _ = self.give()
        for args in ({"files": [{"path": "../x", "content": ""}]}, {"files": [{"path": ".git/config", "content": ""}]}, {"files": [{"path": ".env", "content": ""}]},
                     {"edits": [{"path": "app.py", "find": "nope", "replace": ""}]}, {"edits": [{"path": "app.py", "find": "x", "replace": ""}]}, {}):
            with self.assertRaises(A.AccessError, msg=args):
                A.run(row, "commit", {"message": "m", **args})
        with self.assertRaisesRegex(A.AccessError, "keys and passwords"):
            A.run(row, "read_file", {"path": ".env"})
        self.assertEqual(A.run(row, "search_code", {"text": "SECRET"})["hits"], [])
        self.assertEqual(A.run(row, "search_code", {"text": "def total"})["hits"][0]["line"], 1)
        with self.assertRaisesRegex(A.AccessError, "unknown: evil"):
            A.run(row, "files", {"evil": 1})


class AiProjectTests(Base):
    def turn(self, *answers, text="Repair the shop"):
        conv = Conversation.objects.create(user=self.boss)
        Message.objects.create(conversation=conv, role="user", content=text)
        asked = []

        def chat(cfg, system, msgs, tools=None, timeout=None):
            asked.append({"cfg": dict(cfg), "system": system, "msgs": json.loads(json.dumps(msgs)), "tools": [t["name"] for t in tools or []]})
            a = answers[len(asked) - 1]
            return {"text": a if isinstance(a, str) else "", "tool_calls": [] if isinstance(a, str) else [{"id": "1", "name": a[0], "args": a[1]}], "usage": {"in": 1, "out": 1}}
        with mock.patch("apps.ai.llm.chat", side_effect=chat):
            services.run_turn(conv)
        return conv, asked

    def test_it_commits_where_it_was_let_in(self):
        _, asked = self.turn("hello")
        self.assertFalse([n for n in asked[0]["tools"] if n.startswith("project_")], "nothing before the owner allows it")
        row, _ = self.give("ai", name="The box's AI")
        conv, asked = self.turn(("project_commit", {"message": "Fix", "edits": [{"path": "app.py", "find": "x + 1", "replace": "x"}]}), "Done")
        self.assertIn("project_commit", asked[0]["tools"])
        self.assertIn("PROJECTS", asked[0]["system"])
        self.assertGreaterEqual(asked[0]["cfg"]["max_tokens"], 8000)
        self.assertFalse(ActionProposal.objects.exists(), "its own branch needs no approval")
        self.assertEqual(MergeRequest.objects.get().source, "ai/the-box-s-ai")
        self.assertIn("AI for boss", G.log(self.repo, "ai/the-box-s-ai", 1)[0]["author"])
        A.run(row, "status")
        DockerSettings.objects.update(access_stopped=True)
        self.assertFalse([t for t in T.available("approve") if t.name.startswith("project_")])

    def test_it_asks_before_bigger_steps(self):
        row, _ = self.give("ai", scopes=["view", "control"])
        with mock.patch("apps.docker.services.webapps.action") as act:
            self.turn(("project_restart", {"action": "restart"}), "Waiting")
            act.assert_not_called()
            p = ActionProposal.objects.get()
            self.assertEqual((p.status, p.risk), ("pending", "high"))
            services.approve(p, self.boss)
            act.assert_called_once()
            AppAccess.objects.filter(pk=row.pk).update(ask_first=False)
            self.turn(("project_restart", {}), "Done")
            self.assertEqual(act.call_count, 2)
            AppAccess.objects.filter(pk=row.pk).update(enabled=False)
            p.status = "pending"
            services.approve(p, self.boss)
            self.assertEqual((act.call_count, p.status), (2, "failed"), "stopped meanwhile: an approval does not open it again")

    def test_the_instructions_stay_the_same_so_they_are_read_once(self):
        a, b = self.turn("x")[1][0], self.turn("y", text="Another question")[1][0]
        self.assertEqual(a["system"], b["system"])
        self.assertIn("[local time:", a["msgs"][-1]["content"])

    def test_the_page_shows_the_answer_as_it_grows(self):
        conv = Conversation.objects.create(user=self.boss, busy=True)
        services._writer(conv)("Half an ans")
        self.assertEqual(self.client.get(f"/ai/c/{conv.pk}/poll/").json()["live"]["text"], "Half an ans")
        services._show(conv)
        self.assertEqual(self.client.get(f"/ai/c/{conv.pk}/poll/").json()["live"], {})

    def test_questions_never_wait_for_background_jobs(self):
        from apps.ai import tasks
        cache.set(tasks.BACKGROUND, 1, 60)
        self.assertIn("skipped", tasks.run_due_missions())
        cache.delete(tasks.BACKGROUND)
        self.assertEqual(tasks.run_due_missions(), 0)

    def test_skills(self):
        self.client.post("/ai/skills/", {"a": "starter", "slug": "review-code"})
        self.client.post("/ai/skills/new/", {"title": "Weekly offer", "when": "I ask for the offer", "instructions": "Step one: be brief.", "slug": ""})
        _, asked = self.turn("ok", text="/weekly-offer for friday")
        self.assertIn("Step one: be brief.", asked[0]["system"])
        _, asked = self.turn(("use_skill", {"name": "weekly-offer"}), "ok")
        self.assertIn("- weekly-offer: I ask for the offer", asked[0]["system"])
        self.assertNotIn("Step one", asked[0]["system"])
        self.assertIn("Step one", asked[1]["msgs"][-1]["content"])
        self.turn(("save_skill", {"name": "New Way", "title": "T", "when": "w", "instructions": "i" * 40}), "ok")
        self.assertFalse(AiSkill.objects.filter(slug="new-way").exists(), "the owner approves what it remembers")
        services.approve(ActionProposal.objects.get(), self.boss)
        self.assertTrue(AiSkill.objects.filter(slug="new-way").exists())
        self.assertContains(self.client.get("/ai/skills/"), "/weekly-offer")
        self.assertContains(self.client.get("/ai/"), 'data-skill="weekly-offer"')
        self.assertEqual({t["slug"] for t in skills.STARTERS} & {""}, set())


class OwnToolTests(Base):
    def test_from_a_curl_line(self):
        g = builder.from_curl("curl -X POST 'https://api.sms.example/v1/users/42/send?lang=en' \\\n -H 'Authorization: Bearer s3cret' -d '{\"to\": \"+220\", \"n\": 2}'")
        self.assertEqual((g["method"], g["url"], g["acts"]), ("POST", "https://api.sms.example/v1/users/{id}/send?lang={lang}", True))
        self.assertEqual([(p["name"], p["type"]) for p in g["params"]], [("id", "integer"), ("lang", "string"), ("to", "string"), ("n", "integer")])
        self.assertEqual((json.loads(g["body"]), g["headers"]), ({"to": "{to}", "n": "{n}"}, {"Authorization": "Bearer s3cret"}))
        with self.assertRaises(builder.ToolError):
            builder.from_curl("wget x")

    def test_values_never_change_where_it_goes(self):
        s = Server({"/orders/a%2F..%2F..%2Fadmin%3Fx": (200, {"Content-Type": "application/json"}, [b'{"ok": true}'])})
        self.addCleanup(s.close)
        t = AiTool(slug="orders", description="The orders of the shop", url=f"http://127.0.0.1:{s.port}/orders/{{id}}?day={{day}}",
                   params=[{"name": "id", "type": "string", "required": True}, {"name": "day", "type": "string"}])
        builder.set_headers(t, {"Authorization": "Bearer s3cret"})
        builder.check(t).save()
        out = T.find("orders").fn({}, id="a/../../admin?x", day="1&admin=1")
        self.assertEqual(out, {"status": 200, "answer": {"ok": True}})
        self.assertEqual(s.asked[0][1], "/orders/a%2F..%2F..%2Fadmin%3Fx?day=1%26admin%3D1")
        self.assertEqual(s.asked[0][2]["Authorization"], "Bearer s3cret")
        self.assertEqual(T.find("orders").fn({}, id=".."), {"error": "a value may not be . or .."})
        self.assertIn("missing", T.find("orders").fn({})["error"])
        self.assertNotContains(self.client.get(f"/ai/tools/{t.pk}/"), "s3cret")
        for url in ("https://{host}/x", "ftp://x/y", "app:nothere/x", "https://a@b/x"):
            t.url, t.params = url, [{"name": "host", "type": "string"}]
            with self.assertRaises(builder.ToolError, msg=url):
                builder.check(t)

    def test_the_page(self):
        r = self.client.post("/ai/tools/new/", {"a": "curl", "curl": "curl https://api.example.com/rates?day=1"})
        self.assertContains(r, "https://api.example.com/rates?day={day}")
        self.client.post("/ai/tools/new/", {"slug": "rates", "description": "Exchange rates of a day", "method": "GET", "url": "https://api.example.com/rates?day={day}",
                                            "p_name": ["day", ""], "p_type": ["string", "string"], "p_about": ["the day", ""], "p_req": ["0"], "acts": "on"})
        t = AiTool.objects.get(slug="rates")
        self.assertTrue(t.params[0]["required"])
        self.assertEqual(T.find("rates").kind, T.ACT)


class ResourceTests(Base):
    F = {"cores": 4, "mem_total_mb": 8000, "mem_free_pct": 50, "sessions": 0, "ai_busy": False, "psi": 0}

    def test_who_goes_first(self):
        self.assertEqual(R.mood("smart", self.F)[0], "calm")
        self.assertEqual(R.mood("smart", {**self.F, "ai_busy": True})[0], "ai")
        self.assertEqual(R.mood("smart", {**self.F, "ai_busy": True, "sessions": 30, "psi": 60})[0], "customers")
        self.assertEqual(R.mood("smart", {**self.F, "sessions": 300})[0], "calm", "many customers and nothing waiting: no need")
        self.assertEqual(R.mood("apps", self.F)[0], "apps")
        for key in R.SHARES:
            u, c = R.plan(key, self.F, [("ehs-shop-web", "shop"), ("ehs-ci-1", "")])
            self.assertEqual(max(v["weight"] for v in u.values()), u["ehs-web.service"]["weight"], "the hotspot never comes second")
        u, c = R.plan("customers", self.F, [("ehs-shop-web", "shop"), ("ehs-big-web", "big")], True, {"big"})
        self.assertEqual((u["ehs-ollama.service"]["quota"], c["ehs-shop-web"]["cap_mb"], "cap_mb" in c["ehs-big-web"]), (200, 3600, False))
        self.assertEqual(R.plan("calm", self.F, [])[0]["ehs-ollama.service"]["quota"], 0)

    def test_the_agent_sets_only_the_box_s_own(self):
        dry_agent().runner = r = RecordingRunner()
        a = dry_agent()
        a.cmd_res_apply(units={"ehs-ollama.service": {"weight": 250, "quota": 0}}, containers={"ehs-shop-web": {"weight": 200, "cap_mb": 900}})
        self.assertIn(["systemctl", "set-property", "--runtime", "ehs-ollama.service", "CPUWeight=250", "IOWeight=250", "CPUQuota="], r.commands)
        self.assertIn(["docker", "update", "--cpu-shares", "2048", "--memory", "900m", "--memory-swap", "1800m", "ehs-shop-web"], r.commands)
        for bad in ({"units": {"ssh.service": {}}}, {"containers": {"other": {}}}, {"containers": {"ehs-x;y": {}}}):
            with self.assertRaises(ValueError):
                a.cmd_res_apply(**bad)

    def test_an_app_nobody_opens_sleeps_and_wakes(self):
        WebApp.objects.filter(pk=self.app.pk).update(sleep_hours=1, created=timezone.now() - timezone.timedelta(days=9))
        self.assertEqual(R.naps(), 0, "the first look counts as a visit")
        self.assertEqual(R.naps(time.time() + 3700), 1)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "sleeping")
        self.assertEqual(self.client.get("/docker/wake/shop/").status_code, 404, "only the web server sends people there")
        r = self.client.get("/docker/wake/shop/", HTTP_X_EHS_WAKE="1", HTTP_ACCEPT="text/html")
        self.assertContains(r, "is waking up", status_code=503)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "running")
        self.assertEqual(R.naps(), 0)
        WebApp.objects.filter(pk=self.app.pk).update(status="stopped")
        r = self.client.get("/docker/wake/shop/", HTTP_X_EHS_WAKE="1", HTTP_ACCEPT="text/html")
        self.assertContains(r, "is not running", status_code=503)

    def test_every_minute_and_the_page(self):
        st = {"units": {"ehs-web.service": {"weight": 100, "memory": 5, "cpu_ns": 10 ** 9, "quota": "infinity", "high": 0}}, "pressure": {"cpu": {"now": 1, "minute": 40}}}
        calls = []

        def call(cmd, **kw):
            calls.append(cmd)
            return st if cmd == "res_state" else {}
        with mock.patch("agent.client.call", side_effect=call), mock.patch("apps.core.resources.facts", return_value={**self.F, "sessions": 5, "psi": 40}):
            self.assertEqual(R.tick()["mood"], "customers")
            R.tick()
            self.assertEqual(calls.count("res_apply"), 1, "nothing changed: nothing set again")
            self.assertContains(self.client.get("/system/resources/"), "Customers first")
            self.assertEqual(len(self.client.get("/system/resources/live.json").json()["lanes"]), len(R.LANES))
        self.client.post("/system/resources/", {"mode": "off", "nap_shop": "24"})
        self.app.refresh_from_db()
        self.assertEqual((R.settings().mode, R.settings().guard, self.app.sleep_hours), ("off", False, 24))


class ShareTests(Base):
    def test_open_and_close(self):
        sent = []

        def ask(path, device, root="", extra=None):
            sent.append((path, root, extra))
            return {"sites": [{"app": s["app"], "url": "https://shop-ab.apps.example", "api": "https://tt.example/gw/shop-ab", "note": ""} for s in extra["sites"]]}
        with mock.patch("apps.link.services.relayclient._taptap", side_effect=ask), mock.patch("apps.docker.services.share.call") as svc:
            r = self.client.post("/docker/apps/shop/", {"a": "share", "share": "site", "hours": "1"}, follow=True)
            self.assertContains(r, "https://shop-ab.apps.example")
            self.assertEqual(sent[-1][:2], ("/sites", "app-relay"))
            svc.assert_called_with("share_service", on=True, timeout=60)
            from apps.docker.share.client import public_now
            with mock.patch("django.db.close_old_connections"):
                self.assertEqual(public_now()["shop"]["mode"], "site")
                self.client.post("/docker/access/", {"a": "stop"})
                self.assertEqual((public_now(), sent[-1][2]), ({}, {"sites": []}))
                self.client.post("/docker/access/", {"a": "resume"})
                WebApp.objects.update(share_until=timezone.now() - timezone.timedelta(minutes=1))
                self.assertEqual(public_now(), {}, "its time is over")
            share.expire()
            svc.assert_called_with("share_service", on=False, timeout=60)
            self.app.refresh_from_db()
            self.assertEqual((self.app.share, self.app.share_url), ("off", ""))

    def test_taptap_says_no(self):
        from apps.link.services.relayclient import RelayError
        with mock.patch("apps.link.services.relayclient._taptap", side_effect=RelayError("x", code=404)):
            with self.assertRaisesRegex(DockerError, "update TapTap"):
                share.set_share(self.app, "site")
        self.app.refresh_from_db()
        self.assertEqual(self.app.share, "off")


PG = os.environ.get("EHS_TEST_PG")           # postgresql://user@127.0.0.1:port/db — a throwaway database


@unittest.skipUnless(PG, "EHS_TEST_PG is not set")
class DatabaseApiTests(Base):
    def setUp(self):
        super().setUp()
        import psycopg
        with psycopg.connect(PG, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS orders, auth_user, hidden_t")
            c.execute("CREATE TABLE orders (id serial PRIMARY KEY, status text, total numeric(8,2), meta jsonb, day date DEFAULT '2026-12-25')")
            c.execute("INSERT INTO orders (status, total) VALUES ('paid', 10.5), ('open', 99), ('paid', 200)")
            c.execute("CREATE TABLE auth_user (id serial PRIMARY KEY, username text, password text, is_superuser bool DEFAULT false)")
            c.execute("INSERT INTO auth_user (username, password) VALUES ('ann', 'hash')")
            c.execute("CREATE TABLE hidden_t (id int)")
        spec = self.app.spec
        spec["services"]["db"] = {"image": "postgres:15", "env": {}}
        WebApp.objects.filter(pk=self.app.pk).update(spec=spec)
        self.app.refresh_from_db()
        p = mock.patch("apps.docker.services.appdb.connect", side_effect=lambda app: psycopg.connect(PG, autocommit=True))
        p.start()
        self.addCleanup(p.stop)
        self.row, self.key = self.give(scopes=["data", "data_write"], tables=["orders", "auth_user"])

    def test_rest(self):
        get = lambda p: self.call("GET", f"data/{p}", self.key)                                   # noqa: E731
        self.assertEqual(sorted(get("").json()), ["auth_user", "orders"])
        r = get("orders/?status=paid&total=gt.50&order=-id").json()
        self.assertEqual([(x["id"], x["total"], x["day"]) for x in r["rows"]], [(3, "200.00", "2026-12-25")])
        r = get("orders/?limit=2&columns=id").json()
        self.assertEqual((r["rows"], r["next_offset"]), ([{"id": 1}, {"id": 2}], 2))
        self.assertEqual(len(get("orders/?id=in.1,3").json()["rows"]), 2)
        self.assertEqual(get("orders/2/").json()["status"], "open")
        self.assertEqual(get("orders/77/").status_code, 404)
        r = self.call("POST", "data/orders/", self.key, {"status": "new", "total": "5", "meta": {"a": [1]}})
        self.assertEqual((r.status_code, r.json()["added"]["meta"]), (201, {"a": [1]}))
        self.assertEqual(self.call("PATCH", "data/orders/4/", self.key, {"status": "paid"}).json()["changed"]["status"], "paid")
        self.assertEqual(self.call("DELETE", "data/orders/4/", self.key).json(), {"deleted": "4"})

    def test_what_stays_closed(self):
        r = self.call("GET", "data/auth_user/", self.key).json()["rows"]
        self.assertEqual(r, [{"id": 1, "username": "ann", "is_superuser": False}], "never a password")
        for m, p, b in (("GET", "data/auth_user/?password=like.h", None), ("GET", "data/hidden_t/", None), ("GET", "data/pg_shadow/", None),
                        ("GET", "data/orders/?order=id;drop", None), ("PATCH", "data/auth_user/1/", {"is_superuser": True}),
                        ("PATCH", "data/auth_user/1/", {"password": "x"}), ("POST", "data/orders/", {'id") --': 1}), ("GET", "data/orders/?id=abc", None)):
            self.assertEqual(self.call(m, p, self.key, b).status_code, 400, (m, p))
        AppAccess.objects.filter(pk=self.row.pk).update(scopes=["data"])
        self.assertEqual(self.call("DELETE", "data/orders/1/", self.key).status_code, 403)
        self.assertEqual(self.call("GET", "data/orders/?status='; DROP TABLE orders; --", self.key).json()["rows"], [])
        self.assertEqual([t for t, _ in ((k, v) for k, v in appdb.tables(self.app).items())], ["auth_user", "hidden_t", "orders"])


class NoDatabaseTests(Base):
    def test_says_so(self):
        with self.assertRaisesRegex(DockerError, "no PostgreSQL"):
            appdb.tables(self.app)
        self.assertIn("no PostgreSQL", self.client.get("/docker/access/tables.json?app=shop").json()["error"])


class ShareClientGuard(TestCase):
    def test_the_same_line_on_both_sides(self):
        """apps/docker/share/mux.py is copied to TapTap (core/ehs_mux.py): its salt and frame kinds are the contract."""
        from apps.docker.share import mux
        self.assertEqual((mux.OPEN, mux.DATA, mux.END, mux.CLOSE, mux.CREDIT, mux.PING, mux.PONG, mux.WINDOW), (1, 2, 3, 4, 5, 6, 7, 524288))
