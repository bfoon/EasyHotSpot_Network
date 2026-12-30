"""Models that call a tool in the words of their own training.

Every maker taught its models another way to call a tool, and many write that as plain text when nobody turned it into a
proper call on the way (or when no tools were offered at all): Kimi, Qwen, GLM, DeepSeek, Mistral, gpt-oss, MiniMax and
others. Nothing would happen, and the person would read the odd signs. Here they are understood."""
import json
import re

_JSON = json.JSONDecoder(strict=False)
_BAR = "[|｜]"


def _args(raw):
    raw = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw or "").strip()
    if not raw:
        return {}
    try:
        v = _JSON.raw_decode(raw)[0]
    except ValueError:
        return None
    if isinstance(v, str):                               # JSON inside JSON
        return _args(v)
    return v if isinstance(v, dict) else None


def _value(v):
    """One argument written between marks: the text as it is, without the line breaks that belong to the marks."""
    return v[1:].rstrip("\n") if v.startswith("\n") else v


def _pairs(rx, text):
    return {m.group(1): _value(m.group(2)) for m in re.finditer(rx, text, re.S)}


def _kimi_marks(m):
    return [(m.group(1), _pairs(r"<\|open\|>argument\s+key=\"([^\"]+)\"[^<]*<\|sep\|>(.*?)<\|close\|>argument<\|sep\|>", m.group(2)))]


def _named(m):
    return [(m.group(1), _args(m.group(2)))]


def _json_call(m):
    return _list(_args(m.group(1)))


def _list(v):
    out = []
    for c in v if isinstance(v, list) else [v]:
        if isinstance(c, dict):
            f = c.get("function") if isinstance(c.get("function"), dict) else c
            a = f.get("arguments", f.get("parameters", f.get("args", {})))
            out.append((f.get("name") or "", _args(a) if isinstance(a, str) else a))
        else:
            out.append(("", None))
    return out


def _json_list(m):
    try:
        return _list(_JSON.raw_decode(m.group(1))[0])
    except ValueError:
        return [("", None)]


def _function(m):
    return [(m.group(1), _pairs(r"<parameter=([^>\s]+)\s*>(.*?)</parameter>", m.group(2)))]


def _glm(m):
    return [(m.group(1), _pairs(r"<arg_key>\s*(.*?)\s*</arg_key>\s*<arg_value>(.*?)</arg_value>", m.group(2)))]


def _invoke(m):
    return [(m.group(1), _pairs(r"<parameter\s+name=\"([^\"]+)\"[^>]*>(.*?)</parameter>", m.group(2)))]


FORMS = [
    # Kimi: <|open|>call tool="read" index="1"<|sep|><|open|>argument key="path" type="string"<|sep|>a.py<|close|>argument<|sep|><|close|>call<|sep|>
    (re.compile(r"<\|open\|>call\s+tool=\"([^\"]+)\"[^<]*<\|sep\|>(.*?)<\|close\|>call<\|sep\|>", re.S), _kimi_marks),
    # Kimi K2: <|tool_call_begin|>functions.read:0<|tool_call_argument_begin|>{…}<|tool_call_end|>
    (re.compile(r"<\|tool_call_begin\|>\s*([\w.:\-]+)\s*<\|tool_call_argument_begin\|>(.*?)<\|tool_call_end\|>", re.S), _named),
    # DeepSeek
    (re.compile(rf"<{_BAR}tool[▁_]call[▁_]begin{_BAR}>(?:function<{_BAR}tool[▁_]sep{_BAR}>)?\s*([\w.:\-]+)\s*(?:<{_BAR}tool[▁_]sep{_BAR}>)?\s*(.*?)<{_BAR}tool[▁_]call[▁_]end{_BAR}>", re.S), _named),
    # Qwen coder, with or without <tool_call> around it
    (re.compile(r"(?:<tool_call>\s*)?<function=([^>\s]+)\s*>(.*?)</function>(?:\s*</tool_call>)?", re.S), _function),
    # GLM
    (re.compile(r"<tool_call>\s*([\w.:\-]+)\s*((?:<arg_key>.*?</arg_value>\s*)*)</tool_call>", re.S), _glm),
    # Qwen, Hermes and many small ones
    (re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S), _json_call),
    # MiniMax, DeepSeek's newer one, and others
    (re.compile(r"<invoke\s+name=\"([^\"]+)\"[^>]*>(.*?)</invoke>", re.S), _invoke),
    # gpt-oss
    (re.compile(r"(?:<\|start\|>assistant)?<\|channel\|>\w+ to=([\w.\-]+)[^<]*(?:<\|constrain\|>\w+)?<\|message\|>(.*?)(?:<\|call\|>|$)", re.S), _named),
    # Mistral
    (re.compile(r"\[TOOL_CALLS\]\s*([\w.\-]+)\s*\[ARGS\]\s*(\{.*?\})(?=\s*(?:\[TOOL_CALLS\]|$))", re.S), _named),
    (re.compile(r"\[TOOL_CALLS\]\s*(\[.*\])", re.S), _json_list),
]
# what stands around the calls, and what stays when one was never finished
AROUND = re.compile(rf"<\|(?:open|close)\|>(?:tools|message|response)[^<]*<\|sep\|>|<\|tool_calls_section_(?:begin|end)\|>|<{_BAR}(?:tool[▁_]calls|tool[▁_]outputs)[▁_](?:begin|end){_BAR}>|"
                    rf"</?(?:\w+:)?(?:tool_calls?|function_calls)>|<\|(?:im_end|end|return|eot_id|start)\|>|<{_BAR}end▁of▁sentence{_BAR}>")
BEGUN = re.compile(rf"<\|open\|>|<\|tool_call|<{_BAR}tool[▁_]call|<tool_call>|<function=|<invoke\s+name=|<\|channel\|>\w+ to=|\[TOOL_CALLS\]")
# at the very end of a text that is still being written: the first signs of one
TAIL = re.compile(rf"<(?:{_BAR}[^\n>]{{0,30}}|tool_?c?a?l?l?|function=?|invoke[^>]{{0,40}})?$")


def swap(text, put):
    """Every call that stands in the text, replaced by put(name, arguments or None). → (text, was one of them unfinished)"""
    if not any(s in text for s in ("<|", "<｜", "<tool_call", "<function=", "<invoke", "[TOOL_CALLS]", "DSML")):
        return text, False
    text = re.sub(rf"(</?){_BAR}DSML{_BAR}", r"\1", text)
    for rx, read in FORMS:
        text = rx.sub(lambda m, read=read: "\n" + "".join(put(name_of(n), a) for n, a in read(m)) + "\n", text)
    text = AROUND.sub("", text)
    m = BEGUN.search(text)
    return (text[:m.start()].rstrip(), True) if m else (text, False)


def name_of(n):
    """functions.read:0 → read"""
    return re.sub(r":\d+$", "", re.sub(r"^(functions?|tools?)\.", "", str(n or "").strip()))


def take(text, known):
    """For an answer to a question that offered real tools. → (the words, [call])"""
    calls = []

    def put(name, args):
        if name in known:
            calls.append({"id": f"call_t{len(calls)}", "name": name, "args": args if isinstance(args, dict) else {}})
        return ""
    new, _cut = swap(text or "", put)
    return (new.strip(), calls) if calls else (text, [])
