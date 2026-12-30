"""Models that call tools in their own words, and models that only talk about the work."""
from django.test import SimpleTestCase

from apps.ai import dialect
from apps.ide import build, speak

from .test_ide import ONE, TWO, Ai as _Ai, FAKE
from unittest import mock

KIMI = ('Let me check the context processor before applying the fix.<|open|>tools<|sep|><|open|>call tool="ehs-read" index="1"<|sep|><|open|>argument key="path" type="string"<|sep|>app.py'
        '<|close|>argument<|sep|><|close|>call<|sep|><|open|>call tool="ehs-search" index="2"<|sep|><|open|>argument key="text" type="string"<|sep|>price<|close|>argument<|sep|>'
        '<|close|>call<|sep|><|close|>tools<|sep|><|close|>message<|sep|>')
EDIT = '<ehs-edit path="app.py">\n<<<<<<< FIND\n    return n * 2\n=======\n    return n * 3\n>>>>>>> CHANGE\n</ehs-edit>'


class Forms(SimpleTestCase):
    def one(self, text, *want):
        text, odd = speak.ours(text)
        self.assertFalse(odd, text)
        self.assertEqual([(k, a.get("path") or b.strip()) for k, a, b in build.parts(text) if k != "say"], list(want))
        self.assertNotRegex(text, r"<\||<｜|tool_call|\[TOOL")
        return text

    def test_each_maker(self):
        read = ("read", "a/b.py")
        self.one(KIMI, ("read", "app.py"), ("search", "price"))
        self.one('Ok.<|tool_calls_section_begin|><|tool_call_begin|>functions.ehs-read:0<|tool_call_argument_begin|>{"path": "a/b.py"}<|tool_call_end|><|tool_calls_section_end|>', read)
        self.one('<tool_call>\n{"name": "read_file", "arguments": {"file_path": "a/b.py"}}\n</tool_call>', read)
        self.one('<tool_call>\n<function=read>\n<parameter=path>\na/b.py\n</parameter>\n</function>\n</tool_call>', read)
        self.one('<tool_call>read_file\n<arg_key>path</arg_key>\n<arg_value>a/b.py</arg_value>\n</tool_call>', read)
        self.one('<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read\n```json\n{"path": "a/b.py"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>', read)
        self.one('<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>read<｜tool▁sep｜>{"path": "a/b.py"}<｜tool▁call▁end｜><｜tool▁calls▁end｜>', read)
        self.one('<minimax:tool_call><invoke name="read"><parameter name="path">a/b.py</parameter></invoke></minimax:tool_call>', read)
        self.one('<｜DSML｜function_calls><｜DSML｜invoke name="read"><｜DSML｜parameter name="path" string="true">a/b.py</｜DSML｜parameter></｜DSML｜invoke></｜DSML｜function_calls>', read)
        self.one('<|channel|>commentary to=functions.read <|constrain|>json<|message|>{"path": "a/b.py"}<|call|>', read)
        self.one('[TOOL_CALLS][{"name": "read", "arguments": {"path": "a/b.py"}}]', read)
        self.one('[TOOL_CALLS]read[ARGS]{"path": "a/b.py"}', read)

    def test_edits_keep_their_white_space(self):
        t = self.one('<tool_call>\n{"name": "str_replace", "arguments": {"path": "app.py", "old_str": "    return n * 2", "new_str": "    return n * 3"}}\n</tool_call>', ("edit", "app.py"))
        self.assertEqual(build.edit("def f(n):\n    return n * 2\n", build.parts(t)[0][2]), "def f(n):\n    return n * 3\n")
        self.assertEqual(build.edit("a\nb\n", "<<<<<<< SEARCH\nb\n=======\nc\n>>>>>>> REPLACE"), "a\nc\n")

    def test_what_a_file_holds_stays(self):
        t = '<ehs-write path="chat.py">\nEND = "<|im_end|>"\nX = "<tool_call>{}</tool_call>"\n</ehs-write>'
        self.assertEqual(speak.ours(t), (t, False))
        self.assertEqual(speak.ours("Plain words with a < b and |x|."), ("Plain words with a < b and |x|.", False))

    def test_unfinished_and_unknown(self):
        self.assertEqual(speak.ours('Now.<|open|>tools<|sep|><|open|>call tool="ehs-re'), ("Now.", True))
        self.assertTrue(speak.ours('<tool_call>{"name": "fly", "arguments": {}}</tool_call>')[1])

    def test_real_tools_in_text(self):
        text, calls = dialect.take('I look.<tool_call>{"name": "devices", "arguments": {"q": "tv"}}</tool_call>', {"devices"})
        self.assertEqual((text, calls[0]["name"], calls[0]["args"]), ("I look.", "devices", {"q": "tv"}))
        self.assertEqual(dialect.take("Use <tool_call> for this.", {"devices"}), ("Use <tool_call> for this.", []))

    def test_who_only_talks(self):
        yes = [("I'll switch that link to Bootstrap's text-light so the name stays clearly visible.", "make the color light", False),
               ("Let me check the view first.", "build it.", False), ("Done with the card. Now I'll update the view.", "build it", True)]
        no = [("Which colour do you want?", "make it nice", False), ("It adds two numbers.", "What does this do?", False), ("I made the card. I'm using text-body so it follows the theme.", "x", True),
              ("The name is light now. Let me know if you want more.", "x", True), ("Nothing to change: the link is light already.", "make it light", False)]
        for a in yes:
            self.assertTrue(speak.only_talk(*a), a)
        for a in no:
            self.assertFalse(speak.only_talk(*a), a)


class Work(_Ai):
    """(the tests of Ai run in their own file)"""

    def test_kimi_reads_then_changes(self):
        self.desk()
        m = self.ai(KIMI, "The price is three times as much now.\n" + EDIT)
        t = self.ask("build it.")
        self.assertEqual((t["status"], [s["k"] for s in t["steps"]]), ("done", ["say", "read", "search", "say", "edit"]))
        self.assertNotIn("<|", t["steps"][0]["text"])
        self.assertIn("def price", m.seen[1][1][-1]["content"])
        self.assertIn("n * 3", self.get("file", path="app.py").json()["text"])

    def test_a_promise_is_not_the_work(self):
        self.desk()
        m = self.ai("I'll switch it to three.", EDIT)
        t = self.ask("make it three")
        self.assertEqual(t["status"], "done")
        self.assertIn("no file was changed", m.seen[1][1][-1]["content"])
        self.assertIn("n * 3", self.get("file", path="app.py").json()["text"])

    def test_it_stops_and_says_so(self):
        self.desk()
        self.ai(*["I'll switch it to three."] * 3)
        t = self.ask("make it three")
        self.assertEqual(t["status"], "stopped")
        self.assertIn("changed nothing", t["error"])

    def test_calls_nobody_offered(self):
        self.desk()
        self.ai({"text": "I change it.", "tool_calls": [{"id": "1", "name": "ehs-edit", "args": {"path": "app.py", "find": "n * 2", "change": "n * 3"}}]})
        self.assertEqual(self.ask("make it three")["status"], "done")
        self.assertIn("n * 3", self.get("file", path="app.py").json()["text"])

    def test_another_one_of_the_team_goes_on(self):
        self.desk()
        asked = []
        a, b = {**FAKE, "id": ONE, "name": "Kimi"}, {**FAKE, "id": TWO, "name": "Gemini"}

        def engine(which="build", who=""):
            return ({**(b if who == TWO else a), "relay": [a if who == TWO else b], "mine": bool(who)}, "outside", "")

        def chat(cfg, system, msgs, tools=None, timeout=None):
            asked.append(cfg["name"])
            return {"text": EDIT if cfg["name"] == "Gemini" else "I'll switch it.", "tool_calls": [], "usage": {"in": 1, "out": 1}, "stop": "stop", "by": {"id": cfg["id"], "name": cfg["name"], "local": False}, "switched": []}
        with mock.patch("apps.ide.mind.engine", engine), mock.patch("apps.ai.llm.chat", chat):
            t = self.ask("make it three")
        self.assertEqual((asked, t["status"]), (["Kimi", "Kimi", "Kimi", "Gemini"], "done"))
        self.assertIn("Gemini goes on", next(s["text"] for s in t["steps"] if s["k"] == "switch"))


for _n in [n for n in dir(_Ai) if n.startswith("test_")]:         # only the ones written here
    setattr(Work, _n, None) if _n not in Work.__dict__ else None
del _Ai
