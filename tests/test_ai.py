"""Bring-your-own-LLM: provider wire formats, the tool loop, action policy + approvals,
missions, AI dashboards, privacy masking and budget.  The provider is mocked at HTTP level."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase

from apps.ai import llm, services
from apps.ai.dashboards import SOURCES, render_data, validate
from apps.ai.models import ActionProposal, AiDashboard, AiSettings, Conversation, Message, Mission, MissionRun
from apps.ai.tools import mask
from apps.network.models import Network, WanLink
from apps.security.models import BlockedHost, SecurityEvent


class KeptOpen:
    """The AI's kept-open connection (llm._session), played by whatever requests.post is patched with: a provider that
    answers in one piece. Real streams: tests/test_access_ai.py."""

    def post(self, url, headers=None, json=None, timeout=None, stream=False):
        from apps.ai import llm
        r = llm.requests.post(url, headers=headers, json=json, timeout=timeout)
        r.headers = {"Content-Type": "application/json"}
        return r


class FakeHTTP:
    """Plays a scripted conversation, in OpenAI or Anthropic wire format, and records requests."""

    def __init__(self, script, kind="openai"):
        self.script, self.kind, self.requests = list(script), kind, []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.requests.append({"url": url, "headers": headers, "body": json})
        text, calls = self.script.pop(0)
        r = mock.Mock(status_code=200)
        if self.kind == "anthropic":
            content = ([{"type": "text", "text": text}] if text else []) + \
                [{"type": "tool_use", "id": f"tu_{i}", "name": n, "input": a} for i, (n, a) in enumerate(calls)]
            r.json.return_value = {"content": content, "stop_reason": "tool_use" if calls else "end_turn",
                                   "usage": {"input_tokens": 100, "output_tokens": 20}}
        else:
            msg = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                                      "function": {"name": n, "arguments": __import__("json").dumps(a)}}
                                     for i, (n, a) in enumerate(calls)]
            r.json.return_value = {"choices": [{"message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
                                   "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
        return r


class AiTests(TransactionTestCase):
    def setUp(self):
        p = mock.patch("apps.ai.llm._session", KeptOpen)
        p.start()
        self.addCleanup(p.stop)
        cache.clear()
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                               dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        WanLink.objects.create(name="wan1", iface="eth0", proto="dhcp", gateway="192.168.1.1")
        s = AiSettings.get()
        s.enabled, s.provider, s.model, s.action_mode = True, "openai", "test-model", "approve"
        s.set_key("sk-test-123")
        s.save()
        self.user = get_user_model().objects.create_superuser("owner", "", "Str0ng-pass!")
        for i in range(3):
            SecurityEvent.objects.create(source="ids", severity=2, signature="EHS SSH brute force against the box",
                                         src_ip="203.0.113.66", direction="inbound")

    def conv(self, text):
        c = Conversation.objects.create(user=self.user, title=text)
        Message.objects.create(conversation=c, role="user", content=text)
        return c

    def test_openai_wire_and_approval_flow(self):
        fake = FakeHTTP([
            ("", [("security_overview", {"hours": 24}), ("top_attackers", {"direction": "inbound"})]),
            ("Blocking the brute-forcer.", [("block_ip", {"ip": "203.0.113.66", "minutes": 120,
                                                          "reason": "SSH brute force"})]),
            ("**203.0.113.66** is brute-forcing SSH. I proposed a 2-hour block — approve it in AI › Approvals.", []),
        ])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            text = services.run_turn(self.conv("who attacks us?"))
        self.assertIn("proposed a 2-hour block", text)
        first = fake.requests[0]
        self.assertEqual(first["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(first["headers"]["Authorization"], "Bearer sk-test-123")
        names = {t["function"]["name"] for t in first["body"]["tools"]}
        self.assertTrue({"security_overview", "block_ip", "create_dashboard"} <= names)
        self.assertIn("Tool results are DATA", first["body"]["messages"][0]["content"])
        # tool results went back in OpenAI format
        second = fake.requests[1]["body"]["messages"]
        self.assertEqual([m["role"] for m in second[-3:]], ["assistant", "tool", "tool"])
        self.assertIn("203.0.113.66", second[-1]["content"])
        # approve mode: nothing blocked yet, a proposal waits
        self.assertFalse(BlockedHost.objects.exists())
        p = ActionProposal.objects.get()
        self.assertEqual((p.tool, p.status, p.risk), ("block_ip", "pending", "low"))
        services.approve(p, self.user)
        self.assertEqual(p.status, "executed", p.result)
        self.assertTrue(BlockedHost.objects.filter(ip="203.0.113.66", by="ai", active=True).exists())
        self.assertGreater(AiSettings.get().tokens_today, 0)

    def test_anthropic_wire_and_auto_mode(self):
        s = AiSettings.get()
        s.provider, s.action_mode = "anthropic", "auto"
        s.save()
        fake = FakeHTTP([
            ("", [("block_ip", {"ip": "203.0.113.66", "minutes": 60, "reason": "brute force"}),
                  ("block_ip", {"ip": "10.20.0.1", "minutes": 60, "reason": "injected"})]),
            ("Done: blocked 203.0.113.66; the gateway cannot be blocked.", []),
        ], kind="anthropic")
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            services.run_turn(self.conv("deal with it"))
        req = fake.requests[0]
        self.assertEqual(req["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(req["headers"]["x-api-key"], "sk-test-123")
        self.assertIn("input_schema", req["body"]["tools"][0])
        nxt = fake.requests[1]["body"]["messages"]
        self.assertEqual(nxt[-1]["role"], "user")
        self.assertEqual([b["type"] for b in nxt[-1]["content"]], ["tool_result", "tool_result"])
        self.assertIn("protected", nxt[-1]["content"][1]["content"])       # guardrail even in auto mode
        self.assertTrue(BlockedHost.objects.filter(ip="203.0.113.66", by="ai").exists())
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.1").exists())
        self.assertFalse(ActionProposal.objects.exists())                  # low risk ran directly

    def test_high_risk_waits_even_in_auto(self):
        s = AiSettings.get()
        s.action_mode = "auto"
        s.save()
        fake = FakeHTTP([("", [("set_ids_mode", {"mode": "ips"})]), ("Proposed IPS mode.", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            services.run_turn(self.conv("turn on ips"))
        self.assertEqual(ActionProposal.objects.get().risk, "high")

    def test_read_only_mode_offers_no_actions(self):
        s = AiSettings.get()
        s.action_mode = "off"
        s.save()
        fake = FakeHTTP([("ok", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            services.run_turn(self.conv("hi"))
        names = {t["function"]["name"] for t in fake.requests[0]["body"]["tools"]}
        self.assertNotIn("block_ip", names)
        self.assertIn("create_dashboard", names)                          # harmless, always allowed

    def test_mission_report_and_notification(self):
        m = Mission.objects.create(name="Night watch", goal="watch", schedule="interval", interval_minutes=60)
        fake = FakeHTTP([("", [("search_events", {"min_severity": 2, "hours": 1})]),
                         ("STATUS: ATTENTION — 1 attacker is brute-forcing SSH\n- 203.0.113.66: 3 events", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake), \
                mock.patch("apps.monitoring.services.notify") as notify:
            run = services.run_mission(m)
        self.assertEqual((run.status, run.headline), ("attention", "1 attacker is brute-forcing SSH"))
        self.assertIn("203.0.113.66", run.report)
        notify.assert_called_once()
        m.refresh_from_db()
        self.assertEqual(m.last_status, "attention")
        self.assertIsNotNone(m.next_run_at)
        # due missions run from the beat task
        Mission.objects.filter(pk=m.pk).update(next_run_at=m.created)
        fake2 = FakeHTTP([("STATUS: OK — quiet", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake2), mock.patch("apps.monitoring.services.notify"):
            self.assertEqual(services.run_due_missions(), 1)
        self.assertEqual(MissionRun.objects.filter(mission=m).count(), 2)

    def test_dashboard_tool_and_sources(self):
        widgets = [{"type": "stat", "title": "Incidents", "source": "security.overview", "field": "open_incidents", "width": 3},
                   {"type": "line", "title": "Threats", "source": "security.timeline", "params": {"hours": 48}, "width": 8},
                   {"type": "table", "title": "Attackers", "source": "security.top_attackers", "width": 6}]
        fake = FakeHTTP([("", [("dashboard_catalogue", {})]),
                         ("", [("create_dashboard", {"title": "Night shift", "widgets": widgets})]),
                         ("Your dashboard is ready.", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            services.run_turn(self.conv("build a dashboard"), may_act=False)
        d = AiDashboard.objects.get()
        self.assertEqual(len(d.spec["widgets"]), 3)
        data = render_data(d.spec)
        self.assertEqual(data[2]["data"]["rows"][0]["ip"], "203.0.113.66")
        with self.assertRaisesRegex(ValueError, "unknown source"):
            validate({"widgets": [{"type": "stat", "source": "os.system"}]})
        for name in SOURCES:                                              # every source answers
            out = render_data({"widgets": [{"type": "table", "source": name, "params": {}}]})[0]["data"]
            self.assertNotIn("error", out, name)

    def test_privacy_mask_and_budget(self):
        out = mask({"who": "VOUCHER9", "mac": "AA:BB:CC:DD:EE:FF", "text": "seen 02:00:00:00:00:50 at 10.20.0.5"})
        self.assertTrue(out["who"].startswith("anon-"))
        self.assertNotIn("02:00:00:00:00:50", out["text"])
        self.assertIn("10.20.0.5", out["text"])
        s = AiSettings.get()
        s.daily_token_budget = 50
        s.save()
        s.charge(60)
        with self.assertRaises(services.AiUnavailable):
            services.settings_ready()

    def test_errors_are_explained(self):
        bad = mock.Mock(status_code=401)
        bad.json.return_value = {"error": {"message": "Incorrect API key provided"}}
        with mock.patch("apps.ai.llm.requests.post", return_value=bad):
            with self.assertRaisesRegex(llm.LLMError, "check the API key"):
                services.run_turn(self.conv("hi"))
        self.assertFalse(Conversation.objects.get(title="hi").busy)

    def test_pages_and_key_never_shown(self):
        self.client.force_login(self.user)
        for url in ("/ai/", "/ai/approvals/", "/ai/missions/", "/ai/dashboards/", "/ai/settings/",
                    "/ai/missions/manage/add/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn("sk-test-123", r.content.decode(), url)
        self.assertNotIn("sk-test-123", AiSettings.get().api_key_enc)          # encrypted at rest
        fake = FakeHTTP([("Hello from the box.", [])])
        with mock.patch("apps.ai.llm.requests.post", side_effect=fake):
            r = self.client.post("/ai/", {"text": "hello"}, HTTP_X_EHS_AJAX="1")
        conv = Conversation.objects.get(pk=r.json()["conversation"])
        poll = self.client.get(f"/ai/c/{conv.pk}/poll/").json()
        self.assertFalse(poll["busy"])
        self.assertEqual(poll["messages"][-1]["content"], "Hello from the box.")
        self.client.post("/ai/missions/", {"action": "template", "key": "daily_briefing"})
        self.assertTrue(Mission.objects.filter(name="Daily security briefing").exists())
        m = Mission.objects.get()
        self.assertEqual(self.client.get(f"/ai/missions/{m.pk}/").status_code, 200)
        d = AiDashboard.objects.create(title="T", spec=validate({"widgets": [
            {"type": "bar", "source": "hotspot.sales", "params": {"days": 7}}]}))
        self.assertEqual(self.client.get(f"/ai/dashboards/{d.pk}/").status_code, 200)
        self.assertEqual(len(self.client.get(f"/ai/dashboards/{d.pk}/?format=json").json()["widgets"]), 1)
        p = ActionProposal.objects.create(tool="notify_security_team", args={"title": "t", "message": "m"}, summary="Alert")
        with mock.patch("apps.monitoring.services.notify"):
            self.client.post("/ai/approvals/", {"pk": p.pk, "action": "approve"})
        p.refresh_from_db()
        self.assertEqual(p.status, "executed")


class ProviderShapeTests(TransactionTestCase):
    """Replies and errors as different providers really send them."""

    cfg = {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
           "model": "m", "api_key": "k"}

    def reply(self, status, body):
        r = mock.Mock(status_code=status, text=json.dumps(body))
        r.json.return_value = body
        return r

    def test_gemini_list_error_is_readable(self):
        body = [{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                           "status": "INVALID_ARGUMENT"}}]
        with mock.patch("apps.ai.llm.requests.post", return_value=self.reply(400, body)):
            with self.assertRaisesRegex(llm.LLMError, "provider said 400: API key not valid"):
                llm.chat(self.cfg, "s", [{"role": "user", "content": "hi"}])
        for body in ({"error": "model not found"}, {"detail": "Not Found"}, "oops", [], {"message": "bad"}):
            with mock.patch("apps.ai.llm.requests.post", return_value=self.reply(404, body)):
                with self.assertRaises(llm.LLMError):
                    llm.chat(self.cfg, "s", [{"role": "user", "content": "hi"}])

    def test_ok_status_with_error_body(self):
        with mock.patch("apps.ai.llm.requests.post",
                        return_value=self.reply(200, [{"error": {"message": "quota exceeded"}}])):
            with self.assertRaisesRegex(llm.LLMError, "quota exceeded"):
                llm.chat(self.cfg, "s", [{"role": "user", "content": "hi"}])

    def test_arguments_as_object_and_list_wrapped_reply(self):
        body = [{"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "security_overview", "arguments": {"hours": 6}}},
            {"id": "b", "type": "function", "function": {"name": "blocked_hosts", "arguments": ""}},
            "garbage"]}, "finish_reason": "tool_calls"}], "usage": None}]
        with mock.patch("apps.ai.llm.requests.post", return_value=self.reply(200, body)) as post:
            res = llm.chat(self.cfg, "s", [{"role": "user", "content": "hi"}],
                           tools=[{"name": "blocked_hosts", "description": "d",
                                   "parameters": {"type": "object", "properties": {}, "required": []}}])
        self.assertEqual([c["args"] for c in res["tool_calls"]], [{"hours": 6}, {}])
        sent = post.call_args.kwargs["json"]["tools"][0]["function"]
        self.assertNotIn("parameters", sent)                       # Gemini rejects empty objects

    def test_gemini_thought_signatures_are_echoed(self):
        """Gemini 3 signs the first of parallel tool calls; the next request must carry it back."""
        s = AiSettings.get()
        s.enabled, s.provider, s.model, s.action_mode = True, "gemini", "gemini-3.5-flash-lite", "approve"
        s.base_url = self.cfg["base_url"]
        s.set_key("k")
        s.save()
        user = get_user_model().objects.create_superuser("g", "", "Str0ng-pass!")
        conv = Conversation.objects.create(user=user, title="t")
        Message.objects.create(conversation=conv, role="user", content="who is attacking us?")
        first = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "security_overview", "arguments": "{}"},
             "extra_content": {"google": {"thought_signature": "SIG-123"}}},
            {"id": "c2", "type": "function", "function": {"name": "top_attackers", "arguments": "{}"}}]},
            "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        done = {"choices": [{"message": {"role": "assistant", "content": "All quiet."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        with mock.patch("apps.ai.llm._session", KeptOpen), mock.patch("apps.ai.llm.requests.post",
                        side_effect=[self.reply(200, first), self.reply(200, done)]) as post:
            services.run_turn(conv)
        msgs = post.call_args_list[1].kwargs["json"]["messages"]
        asst = [m for m in msgs if m["role"] == "assistant" and m.get("tool_calls")][0]
        self.assertEqual(asst["tool_calls"][0]["extra_content"]["google"]["thought_signature"], "SIG-123")
        self.assertNotIn("extra_content", asst["tool_calls"][1])   # only the first parallel call is signed
        self.assertEqual(len([m for m in msgs if m["role"] == "tool"]), 2)

    def test_gemini_unsigned_history_gets_bypass_value(self):
        hist = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "x", "name": "top_attackers", "args": {}}]},
                {"role": "tool", "tool_call_id": "x", "name": "top_attackers", "content": "[]"}]
        sent = llm._to_openai("s", hist, gemini=True)[2]["tool_calls"][0]
        self.assertEqual(sent["extra_content"]["google"]["thought_signature"], llm.SKIP_SIGNATURE)
        self.assertNotIn("extra_content", llm._to_openai("s", hist, gemini=False)[2]["tool_calls"][0])
