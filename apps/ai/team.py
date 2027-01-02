"""The AI team: several models from several services, in one row like runners in a relay. One answers; when it stops —
no credit, too many questions, no internet, a slow or broken service — it hands the baton to the next, and the person
only sees who went on. A model that failed rests for a while, so nobody waits for it again and again.

Each job can have its own first runner (``good``). And they can work together: everybody answers the same question, and
one writes the best answer out of all (council)."""
import re
import time
import uuid

from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from . import llm
from .models import BASE_URLS, AiSettings, Member

FURS = ("mint", "lilac", "sun", "berry", "snow", "night")
SHAPES = ("fluffy", "puff", "jelly")
# (provider, group, name, model to start with, where the key comes from, whose country, other addresses, price in, out)
SHELF = [
    ("moonshot", "China", "Kimi", "kimi-k3", "https://platform.kimi.ai/", [("China", "https://api.moonshot.cn/v1")], 3, 15, "Very strong at code and long texts. Always thinks first."),
    ("deepseek", "China", "DeepSeek", "deepseek-flash", "https://platform.deepseek.com/", [], .3, 1.2, "Strong and very cheap. A good second runner."),
    ("qwen", "China", "Qwen", "qwen3-coder-plus", "https://modelstudio.console.alibabacloud.com/", [("China", "https://dashscope.aliyuncs.com/compatible-mode/v1"), ("United States", "https://dashscope-us.aliyuncs.com/compatible-mode/v1")], 0, 0, "Alibaba's family, many sizes, good at code."),
    ("zai", "China", "GLM", "glm-5.2", "https://z.ai/", [("Coding plan", "https://api.z.ai/api/coding/paas/v4"), ("China", "https://open.bigmodel.cn/api/paas/v4")], 0, 0, "Z.ai's models, made for writing programs."),
    ("minimax", "China", "MiniMax", "MiniMax-M3", "https://platform.minimax.io/", [("China", "https://api.minimaxi.com/v1")], 0, 0, "Code and long work with tools."),
    ("siliconflow", "China", "SiliconFlow", "", "https://cloud.siliconflow.com/", [("China", "https://api.siliconflow.cn/v1")], 0, 0, "One key for many open models."),
    ("openrouter", "World", "OpenRouter", "", "https://openrouter.ai/keys", [], 0, 0, "One key for nearly every model there is, Kimi and the others too."),
    ("anthropic", "World", "Claude", "", "https://console.anthropic.com/", [], 0, 0, ""),
    ("openai", "World", "OpenAI", "", "https://platform.openai.com/api-keys", [], 0, 0, ""),
    ("gemini", "World", "Gemini", "", "https://aistudio.google.com/apikey", [], 0, 0, ""),
    ("mistral", "World", "Mistral", "", "https://console.mistral.ai/", [], 0, 0, ""),
    ("groq", "World", "Groq", "", "https://console.groq.com/keys", [], 0, 0, "Open models, very quick answers."),
    ("ollama", "Yours", "The box", "", "", [], 0, 0, "The model on this box. Free, private, and works without internet: the best last runner."),
    ("custom", "Yours", "Another server", "", "", [], 0, 0, "Any address that speaks like OpenAI: a computer in your office, another service."),
]


# ------------------------------------------------------------------ who runs, and in what order
def adopt():
    """The one model of before becomes the first of the team (also when somebody changed AI settings by hand)."""
    s = AiSettings.get()
    if s.model and not Member.objects.exists():
        Member.objects.create(name=dict((p[0], p[2]) for p in SHELF).get(s.provider, s.model)[:40], provider=s.provider, base_url=s.base_url, model=s.model, api_key_enc=s.api_key_enc)


def mirror():
    """The first runner is what the rest of the box calls "the AI service"."""
    m = Member.objects.filter(on=True).first()
    s = AiSettings.get()
    s.provider, s.base_url, s.model, s.api_key_enc = (m.provider, m.base_url, m.model, m.api_key_enc) if m else ("custom", "", "", "")
    s.save()


def from_settings(s):
    """The service was changed on the settings page: the first runner follows."""
    if not s.model:
        return None
    m = Member.objects.filter(on=True).first() or Member.objects.first()
    if m is None:
        return adopt()
    if (m.provider, m.base_url, m.model, m.api_key_enc) != (s.provider, s.base_url, s.model, s.api_key_enc):
        m.provider, m.base_url, m.model, m.api_key_enc, m.rest_until, m.fails = s.provider, s.base_url, s.model, s.api_key_enc, None, 0
        m.save()


def _today(m):
    return m.tokens_today if m.day == timezone.localdate() else 0


def full(m):
    return bool(m.day_limit) and _today(m) >= m.day_limit


def resting(m):
    return bool(m.rest_until and m.rest_until > timezone.now())


def chain(job="chat", who="", s=None):
    """Those who can go now, best first: the one you asked for, then the ones made for this job, then the row. Who rests
    comes last: better a try than nothing."""
    from . import way
    rows = [m for m in Member.objects.filter(on=True) if not full(m)]
    side = way.front(s or AiSettings.get(), job)                                  # what the owner chose: the box first, or those outside
    return sorted(rows, key=lambda m: (str(m.pk) != who, resting(m), side in ("box", "outside") and llm.is_local({"provider": m.provider, "base_url": m.endpoint}) != (side == "box"), job not in (m.good or []), m.order))


def card(m, s):
    return {"id": str(m.pk), "name": m.name, "provider": m.provider, "base_url": m.endpoint, "model": m.model, "api_key": m.get_key(), "temperature": s.temperature, "max_tokens": s.max_tokens}


def config(s, job="chat", who=""):
    """What llm.chat needs: the first runner, and the others behind it. None: there is no team (one model, as before)."""
    if not Member.objects.filter(on=True).exists():
        return None
    rows = chain(job, who, s)
    if not rows:
        return {"provider": "custom", "base_url": "", "model": "", "api_key": "", "temperature": s.temperature, "max_tokens": s.max_tokens,
                "refuse": "Every model of the AI team has used its share of today (AI assistant › AI team)."}
    first, *rest = [card(m, s) for m in rows]
    return {**first, "relay": rest, "mine": bool(who) and first["id"] == who}


# ------------------------------------------------------------------ the relay
def why(e):
    """→ (seconds of rest, what to say, does a person have to do something?)"""
    st, t = getattr(e, "status", 0), str(e).lower().replace("(rate limit or no credit)", "")      # (llm._post's own hint)
    if st == 402 or re.search(r"insufficient|no credit|balance|quota|billing|arrear|exceeded your current", t):
        return 3600, "has no credit left", True
    if st in (401, 403):
        return 3600, "does not accept its key", True
    if st == 404:
        return 3600, "does not know this model name", True
    if st == 429:
        return max(getattr(e, "after", 0), 60), "gets too many questions", False
    if isinstance(e, llm.LLMTimeout):
        return 120, "takes too long", False
    if st >= 500 or st in (408, 425) or "overload" in t:
        return 90, "has a problem on its side", False
    if st in (400, 413, 422):
        return 0, "did not like this question", False
    if "cannot reach" in t or "was cut" in t:
        return 60, "cannot be reached", False
    return 30, "gave no useful answer", False


def note_bad(pk, e):
    secs, say, person = why(e)
    m = Member.objects.filter(pk=pk).first()
    if m is None:
        return say
    n = min(m.fails + 1, 100)
    if secs:
        secs = min(secs * (2 ** min(n - 1, 4)), 6 * 3600)        # again and again: longer each time
        Member.objects.filter(pk=pk).update(fails=n, rest_until=timezone.now() + timezone.timedelta(seconds=secs), rest_why=f"{say}: {e}"[:300])
    if person:
        from apps.monitoring.services import notify
        notify("warning", "ai", f"{m.name} {say}", f"{m.name} ({m.model}) of the AI team rests now; the others go on. {str(e)[:300]}\nAI assistant › AI team", dedupe_minutes=720)
    return say


def note_ok(pk, use, ms):
    m = Member.objects.filter(pk=pk).first()
    if m is None:
        return
    n, day = int(use.get("in") or 0) + int(use.get("out") or 0), timezone.localdate()
    cost = ((use.get("in") or 0) * m.price_in + (use.get("out") or 0) * m.price_out) / 1e6
    if m.day != day:
        Member.objects.filter(pk=pk).update(day=day, tokens_today=0, answers_today=0, cost_today=0)
    Member.objects.filter(pk=pk).update(tokens_today=F("tokens_today") + n, answers_today=F("answers_today") + 1, cost_today=F("cost_today") + cost, cost_all=F("cost_all") + cost,
                                        fails=0, rest_until=None, rest_why="", last_ok=timezone.now(), speed=int(m.speed * .7 + ms * .3) if m.speed else ms)


def relay(cfg, system, messages, tools, timeout):
    crew = [cfg] + [{**cfg, **x, "relay": []} for x in cfg.get("relay") or []]
    if llm.is_local(cfg) and not cfg.get("open"):             # what was meant for the box stays in the box. open: who asks says that the
        crew = [c for c in crew if llm.is_local(c)]           # others of this list may read it too (way.py: the box first, an outside AI helps)
    if len(crew) > 1:                                         # who failed a moment ago goes to the end
        rest = {str(m.pk) for m in Member.objects.filter(pk__in=[c["id"] for c in crew], rest_until__gt=timezone.now())}
        crew = sorted(crew, key=lambda c: c["id"] in rest) if not cfg.get("mine") else crew
        from . import way
        crew = way.late(cfg, crew, system, messages) if str(crew[0].get("id")) == str(cfg.get("id")) else crew
    end = time.monotonic() + timeout * 1.6 if timeout else None  # a page that waits does not wait for everybody
    switched, last = [], None
    for i, c in enumerate(crew):
        left = None if end is None else end - time.monotonic()
        if left is not None and i and left < 8:
            break
        t0 = time.monotonic()
        mine, wait = llm.is_local(c), min(timeout, left) if left else timeout
        if mine and i and sum(len(str(m.get("content") or "")) for m in messages) + len(system) > 26_000:
            switched.append({"name": c["name"], "why": "cannot read that much at once", "error": ""})       # written for a big one: the box would lose its beginning
            continue
        if mine and cfg.get("open") and cfg.get("patience") and i < len(crew) - 1:                          # first, but not for ever
            wait = min(wait or 9999, max(60, 2 * cfg["patience"]))
        try:
            r = llm.one(c, system, messages, tools, wait)
            if not (r["text"] or "").strip() and not r["tool_calls"] and not cfg.get("may_be_empty") and i < len(crew) - 1:
                raise llm.LLMError("an empty answer")
        except llm.LLMError as e:
            last = e
            switched.append({"name": c["name"], "why": note_bad(c["id"], e), "error": str(e)[:200]})
            continue
        note_ok(c["id"], r.get("usage") or {}, int((time.monotonic() - t0) * 1000))
        if switched and not cfg.get("silent"):
            from . import huddle
            huddle.passed_on(switched, c)
        return {**r, "by": {"id": c["id"], "name": c["name"], "local": llm.is_local(c)}, "switched": switched}
    if last is not None and len(switched) == 1:
        raise last
    err = llm.LLMError("No model of the AI team could answer. " + " · ".join(f"{x['name']} {x['why']}" for x in switched) + ". See AI assistant › AI team.")
    err.status = 0
    raise err


def passed(r):
    """Who handed over to whom, for people. "" when nobody did."""
    if not r.get("switched"):
        return ""
    return "; ".join(f"{x['name']} {x['why']}" for x in r["switched"]) + f". {r['by']['name']} goes on."


# ------------------------------------------------------------------ all together
def council(cfg, system, messages, show=lambda voices: None, timeout=300, most=5):
    """Everybody answers the same question at the same time; one of them then writes the best answer out of all.
    → {"text", "voices": [{"name", "text", "ok", "ms"}], "by", "n" tokens}"""
    from concurrent.futures import ThreadPoolExecutor
    crew = [cfg] + [{**cfg, **x} for x in cfg.get("relay") or []]
    if llm.is_local(cfg) and not cfg.get("open"):             # what was meant for the box stays in the box
        crew = [c for c in crew if llm.is_local(c)]
    crew = crew[:most]
    crew = [{**c, "relay": []} for c in crew]
    voices = [{"id": c.get("id", ""), "name": c.get("name") or c["model"], "text": "", "ok": None, "ms": 0} for c in crew]
    results = [None] * len(crew)

    def ask(i):                                               # (no database in here: it belongs to the thread that called)
        c, t0 = crew[i], time.monotonic()

        def grow(t):
            voices[i]["text"] = t
        try:
            results[i] = llm.one({**c, "on_text": grow}, system, messages, None, timeout)
            voices[i].update(text=results[i]["text"], ok=bool(results[i]["text"].strip()))
        except llm.LLMError as e:
            results[i] = e
            voices[i].update(text=f"It {why(e)[1]}.", ok=False)
        voices[i]["ms"] = int((time.monotonic() - t0) * 1000)
    with ThreadPoolExecutor(max(1, len(crew))) as pool:
        jobs = [pool.submit(ask, i) for i in range(len(crew))]
        while not all(j.done() for j in jobs):
            show(voices)
            time.sleep(.4)
        for j in jobs:
            j.result()
    n = 0
    for v, r in zip(voices, results):
        if isinstance(r, llm.LLMError):
            if v["id"]:
                note_bad(v["id"], r)
        elif v["ok"]:
            n += r["usage"]["in"] + r["usage"]["out"]
            if v["id"]:
                note_ok(v["id"], r["usage"], v["ms"])
    show(voices)
    good = [v for v in voices if v["ok"]]
    if not good:
        raise llm.LLMError("No model of the AI team could answer. " + " · ".join(f"{v['name']}: {v['text'][:120]}" for v in voices))
    if len(good) == 1:
        return {"text": good[0]["text"], "voices": voices, "by": good[0]["name"], "n": n}
    said = "\n\n".join(f"=== Answer {i} ===\n{v['text'][:12_000]}" for i, v in enumerate(good, 1))
    r = llm.chat({**cfg, "on_text": None}, "Several advisers answered the same question without seeing each other. Write the one best answer: take what is right and useful from each, leave out what is wrong or said twice, and settle "
                 "contradictions by thinking, not by counting. If they disagree about something that matters, add one last line that says so. Do not mention advisers or numbers otherwise. Answer in the language of the question.",
                 [{"role": "user", "content": f"{messages[-1]['content']}\n\n{said}"}], timeout=timeout)
    return {"text": r["text"], "voices": voices, "by": r["by"]["name"], "n": n + r["usage"]["in"] + r["usage"]["out"]}


def start(user, text):
    """A question to everybody, from the team's page. → its number"""
    from . import services, tasks
    services.settings_ready()
    j = uuid.uuid4().hex
    cache.set(f"ai:council:{j}", {"user": user.pk, "state": "run", "voices": [], "text": ""}, 3600)
    tasks.council.delay(j, text)
    return j


def run_council(j, text):
    from . import services, way
    key = f"ai:council:{j}"

    def put(**kw):
        cache.set(key, {**(cache.get(key) or {}), **kw}, 3600)
    try:
        s = services.settings_ready()
        r = council(way.opens(llm.config_from_settings(s), s), "You are one of several advisers. Answer the question well and to the point. Say so if you are not sure.", [{"role": "user", "content": text}], show=lambda v: put(voices=[dict(x) for x in v]))
        s.charge(r["n"])
        put(state="done", text=r["text"], voices=r["voices"], by=r["by"])
    except (llm.LLMError, services.AiUnavailable) as e:
        put(state="failed", text=str(e))


# ------------------------------------------------------------------ what the service has
def models_of(m):
    """The names of the models this key may use."""
    import requests
    if not m.endpoint.startswith(("http://", "https://")):
        raise llm.LLMError("The address must begin with https://")
    head = {"x-api-key": m.get_key(), "anthropic-version": "2023-06-01"} if m.provider == "anthropic" else {"Authorization": f"Bearer {m.get_key()}"} if m.api_key_enc else {}
    try:
        r = requests.get(m.endpoint + "/models", headers=head, timeout=(8, 25))
        d = r.json()
    except (requests.RequestException, ValueError):
        raise llm.LLMError(f"{m.endpoint} did not give a list of models. Type the name yourself.") from None
    if r.status_code >= 400:
        raise llm.LLMError(f"The service said {r.status_code}: {llm._error_text(d, 'no reason')[:200]}")
    rows = d.get("data") if isinstance(d, dict) else d
    return sorted({str(x.get("id", "")).removeprefix("models/") for x in rows or [] if isinstance(x, dict)} - {""})[:600]


def test(m):
    """One small question, only to this one. → (answer, ms)"""
    t0 = time.monotonic()
    try:
        r = llm.one({**card(m, AiSettings.get()), "max_tokens": 60}, "Answer in one short, friendly sentence.", [{"role": "user", "content": "Say hello to the team, and your model name if you know it."}], timeout=200 if m.provider == "ollama" else 90)
    except llm.LLMError as e:
        note_bad(m.pk, e)
        raise
    ms = int((time.monotonic() - t0) * 1000)
    note_ok(m.pk, r["usage"], ms)
    return r["text"].strip()[:300] or "(it answered, but said nothing)", ms


BASES = BASE_URLS
