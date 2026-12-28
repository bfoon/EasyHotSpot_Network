"""From a sentence to a team. Easy asks the model once which helpers the job needs; the person sees them and presses Start.
The ready-made teams need no AI at all."""
import json
import re

from django.utils import timezone

from apps.ai import llm

from . import eyes
from .crew import KITS, MOST, charge
from .models import Helper, Note, Order

NAMES = ["Pip", "Momo", "Bibi", "Tala", "Zuri", "Kito", "Lulu", "Nuru"]
FURS, SHAPES, WEARS = ("lilac", "sun", "berry", "snow", "night", "mint"), ("puff", "jelly", "fluffy"), ("glasses", "scarf", "bow", "kufi", "none", "flower")

# key: (icon, title, what it does, needs module, helpers)
READY = {
    "night": ("bi-moon-stars", "Night guard", "Watches attacks, sign-ins and infected phones. Looks closer when something moves and tells you only if it is real.", "security", [
        {"name": "Kito", "job": "watch", "kits": ["security", "network"], "task": "Guard the box. When you wake up, find out who it is, what they tried, and whether anything got through. Many small scans from the internet are normal.",
         "eyes": {"any": [{"m": "incidents", "op": "rises"}, {"m": "attacks", "op": ">", "v": 15, "for": 3}, {"m": "logins_failed", "op": ">", "v": 10, "for": 2}, {"m": "infected", "op": ">", "v": 5, "for": 2}, {"m": "honeypot", "op": "unusual"}], "every": 60}}]),
    "line": ("bi-globe2", "Internet lookout", "Tells you when a line goes down, gets slow, or comes back, and what else stopped.", "network", [
        {"name": "Pip", "job": "watch", "kits": ["network"], "task": "Watch the internet. When you wake up, say which line it is, since when, how many people are online, and what the owner can check first.",
         "eyes": {"any": [{"m": "lines_down", "op": ">", "v": 0, "for": 2}, {"m": "delay", "op": "unusual"}, {"m": "devices_down", "op": "rises"}], "every": 60}}]),
    "money": ("bi-cash-coin", "Money watcher", "Learns what a normal hour sells. Speaks up when it is far off, and before vouchers run out. Every evening a short report.", "billing", [
        {"name": "Zuri", "job": "watch", "kits": ["sales", "network"], "task": "Watch the sales. When they are unusual, look for the reason (the line, vouchers, a holiday, a plan nobody buys). In the evening write a report of five lines: today, compared with the days before, best plan, one idea.",
         "eyes": {"any": [{"m": "sales_hour", "op": "unusual"}, {"m": "vouchers_left", "op": "<", "v": 20, "for": 0}, {"clock": "21:00", "days": []}], "every": 300}}]),
    "health": ("bi-heart-pulse", "Box doctor", "Watches heat, memory, disk and backups. Plain messages, no AI needed.", None, [
        {"name": "Bibi", "job": "watch", "think": False, "kits": ["network"], "task": "Tell when the box is not well.",
         "eyes": {"any": [{"m": "cpu", "op": ">", "v": 92, "for": 15}, {"m": "mem", "op": ">", "v": 93, "for": 10}, {"m": "disk", "op": ">", "v": 88, "for": 0}, {"m": "temp", "op": ">", "v": 80, "for": 5}, {"m": "backup_days", "op": ">", "v": 14, "for": 0}], "every": 120}}]),
    "check": ("bi-clipboard2-check", "Full check-up", "Three helpers look at security, the network and the business at the same time; you get one page.", None, [
        {"name": "Kito", "job": "work", "kits": ["security"], "task": "Check the security of the box: open incidents, attackers of the last 7 days, weak settings. The three things to repair first, and where in the menu."},
        {"name": "Pip", "job": "work", "kits": ["network"], "task": "Check the network: lines, delay, devices that do not answer, who uses the most. What will become a problem?"},
        {"name": "Zuri", "job": "work", "kits": ["sales"], "task": "Check the business of the last 30 days: sales, best and worst plan, vouchers left. Two ideas that would bring more."}]),
    "site": ("bi-window-stack", "Website crew", "One helper collects your plans and prices, one builds the page with them, one checks it.", "ide", [
        {"name": "Zuri", "job": "work", "kits": ["sales", "papers"], "task": "Collect what a web page for this hotspot needs: the name of the business, every plan with price, length and speed, and how people connect. Only facts from the box."},
        {"name": "Tala", "job": "build", "project": "hotspot-website", "after": [1], "task": "Build a beautiful, quick one-page website for the hotspot with the plans and prices of your colleague: header, plans as cards, how to connect in three steps, questions and answers. Works on phones, plain HTML and CSS."},
        {"name": "Momo", "job": "build", "project": "hotspot-website", "after": [2], "task": "Check the page: wrong prices, broken links, small text, contrast, phones, missing alt texts. Repair what you find."}]),
}


def looks(n):
    return {"fur": FURS[(n - 1) % len(FURS)], "shape": SHAPES[(n - 1) % len(SHAPES)], "wear": WEARS[(n - 1) % len(WEARS)]}


def hosts(text):
    """The web addresses a person wrote down."""
    out = [m.group(1).lower().rstrip(".") for m in re.finditer(r"https?://([a-z0-9.-]+)", text or "", re.I)]
    out += [m.group(0).lower() for m in re.finditer(r"(?<![@\w.-])(?:[a-z0-9-]+\.)+(?:com|org|net|gm|sn|ng|gh|ke|africa|io|dev|app|info|co|edu|gov|shop|online|site|uk|fr|de|eu)\b", text or "", re.I)]
    return list(dict.fromkeys(out))[:10]


def _projects():
    from apps.forge.models import Repo
    return list(Repo.objects.filter(is_config=False).order_by("-updated").values_list("name", "description")[:25])


def team(o, rows):
    """Good helpers out of what a model (or a ready-made team) wrote."""
    from apps.core.modules import is_enabled
    from urllib.parse import urlparse
    out, names = [], {r[0] for r in _projects()}
    for i, x in enumerate([r for r in rows if isinstance(r, dict) and str(r.get("task") or "").strip()][:MOST - 1], 1):
        job = x.get("job") if x.get("job") in ("work", "watch", "build") else "work"
        e = eyes.clean(x.get("eyes"))
        e["any"] = [c for c in e["any"] if "web" not in c or (urlparse(c["web"]).hostname or "").lower() in o.hosts]
        if job == "watch" and not e["any"]:
            job = "work"
        if job == "build" and not is_enabled("ide"):
            job = "work"
        after = sorted({n for n in x.get("after") or [] if isinstance(n, int) and 0 < n < i}) if isinstance(x.get("after"), list) else []
        project = str(x.get("project") or "")[:60] if job == "build" else ""
        if job == "build" and not project:
            project = next((h.project for h in out if h.project), "") or (o.title if o.title not in names else "")
        kits = [k for k in x.get("kits") or [] if k in KITS or k == "projects"] if isinstance(x.get("kits"), list) else []
        out.append(Helper(order=o, n=i, name=str(x.get("name") or NAMES[(i - 1) % len(NAMES)])[:40], job=job, task=str(x["task"]).strip()[:4000], after=[] if job == "watch" else after,
                          kits=kits or ["security", "network", "sales"], project=project, eyes=e if job == "watch" else {}, think=x.get("think") is not False, look=looks(i)))
    seen = set()
    for h in out:                                                # two with one name: nobody knows who is who
        while h.name in seen:
            h.name = next((n for n in NAMES if n not in seen), f"{h.name[:36]} {h.n}")
        seen.add(h.name)
    return out


def ready(user, key):
    icon, title, say, module, rows = READY[key]
    o = Order.objects.create(user=user, wish=title + ": " + say, title=title, say=say, status="ready")
    Helper.objects.bulk_create(team(o, rows))
    return o


def ask(user, wish, who="", act=False):
    from .tasks import plan
    wish = wish.strip()[:8000]
    o = Order.objects.create(user=user, wish=wish, title=wish.split("\n")[0][:60], who=who, act=act, hosts=hosts(wish))
    plan.delay(str(o.pk))
    return o


PROMPT = """You are Easy, the AI of a Linux hotspot box. A person gives you a job; you decide which helpers (agents) do it. Answer with ONE JSON object and nothing else:
{"title": "3 to 6 words", "say": "one or two sentences to the person: what the team will do and when they hear from it", "helpers": [ … 1 to 5 … ]}
A helper: {"name": "a short friendly name", "job": "work" | "watch" | "build", "task": "everything it must know and what its result must be", "after": [numbers of the helpers (1, 2, …) whose results it needs], "kits": [ … ], "project": "…", "eyes": { … }, "think": true}

- As FEW helpers as the job really needs; often one. Several only for different parts that can be done beside each other, or one after the other.
- work: finds out and writes a result, then it is over. watch: for "watch, keep an eye on, tell me when, every day at": it sleeps, a cheap check looks for it, and it wakes up when something happens. build: writes software in a project (an existing one from the list, or a new short name); helpers that build the same program share the project and come after each other.
- kits (what it may look at): KITS
- eyes (only for watch): {"any": [conditions], "every": seconds between looks (60 usual), "once": true when it is over after the first time}
  a condition: {"m": METRIC, "op": ">" | "<" | "rises" | "falls" | "changes" | "unusual", "v": number (for > and <), "for": minutes it must last}
  or {"web": "https://…", "want": "up" (tell when it stops answering) | "text" (tell when a text appears, with "text") | "change"} only for addresses in the job
  or {"clock": "HH:MM", "days": [0 Monday … 6 Sunday, empty = every day]}
  "unusual" learns what is normal for each hour of the day.
- think: false when the plain message is enough and no AI has to look into it (for example "tell me when the disk is over 90 %").
- METRIC, with its value now: METRICS
- PROJECTS on the box: PROJECTS
- Write title, say and task in the language of the person."""


def _json(text):
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    i = text.find("{")
    if i < 0:
        return None
    try:
        x = json.JSONDecoder().raw_decode(text[i:])[0]
    except ValueError:
        return None
    return x if isinstance(x, dict) and isinstance(x.get("helpers"), list) and x["helpers"] else None


def make(pk, change=""):
    from apps.ai.services import AiUnavailable, settings_ready
    o = Order.objects.select_related("user").get(pk=pk)
    if o.status not in ("plan", "ready"):
        return
    try:
        s = settings_ready()
        cfg = llm.config_from_settings(s, who=o.who)
        sys_ = PROMPT.replace("METRICS", "; ".join(f"{k} = {v[0]} ({eyes.show(k, eyes.value(k))})" for k, v in eyes.usable().items())).replace("KITS", "; ".join(f"{k}: {v[0]}" for k, v in KITS.items()) + "; projects: the projects the AI was let into").replace(
            "PROJECTS", "; ".join(n + (f" ({d[:60]})" if d else "") for n, d in _projects()) or "none yet")
        msgs = [{"role": "user", "content": f"It is {timezone.localtime():%A %H:%M}. The job: {o.wish}"}]
        if change:
            old = {"title": o.title, "say": o.say, "helpers": [{"name": h.name, "job": h.job, "task": h.task, "after": h.after, "kits": h.kits, "project": h.project, "eyes": h.eyes, "think": h.think} for h in o.helpers.all()]}
            msgs += [{"role": "assistant", "content": json.dumps(old, ensure_ascii=False)}, {"role": "user", "content": f"Change the team: {change[:2000]}\nAnswer with the whole JSON object again."}]
        got = None
        for _ in range(2):
            r = llm.chat({**cfg, "max_tokens": max(cfg.get("max_tokens") or 0, 1800 if llm.is_local(cfg) else 4000)}, sys_, msgs, timeout=None if llm.is_local(cfg) else 150)
            charge(s, cfg, r, o)
            got = _json(r["text"])
            if got:
                break
            msgs += [{"role": "assistant", "content": r["text"] or "…"}, {"role": "user", "content": "That was no JSON object with helpers. Only the JSON object, please."}]
    except (llm.LLMError, AiUnavailable) as e:
        if change:                                               # the team from before is still good
            Order.objects.filter(pk=o.pk).update(status="ready", error=str(e)[:300])
        else:
            Order.objects.filter(pk=o.pk, status="plan").update(status="failed", error=str(e)[:300], ended=timezone.now())
        return
    o.hosts = list(dict.fromkeys([*o.hosts, *hosts(change)]))[:10]
    if got:
        o.title, o.say = str(got.get("title") or o.title).strip()[:100], str(got.get("say") or "").strip()[:500]
    rows = team(o, got["helpers"] if got else [])
    if not rows:
        if change:
            Order.objects.filter(pk=o.pk).update(status="ready", error="I did not understand that. The team is as before.")
            return
        rows = team(o, [{"task": o.wish}])
    if not Order.objects.filter(pk=o.pk, status__in=("plan", "ready")).update(status="ready", title=o.title, say=o.say, hosts=o.hosts, error=""):
        return
    o.helpers.all().delete()
    Helper.objects.bulk_create(rows)
    if change:
        Note.objects.create(order=o, name="Easy", kind="you", text=change[:2000])
