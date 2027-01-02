"""What Easy knows without thinking: one question, a few small database lookups, an answer in milliseconds. No AI, no
internet. Only when no skill here fits does mind.py ask a model — and then it gets what these skills found.

A skill is a function (Ask) → answer, with the words that call it and who may hear the answer. An answer:
{"text", "mood", "links": [[label, url]], "chips": [questions], "bars": [[label, number, shown]], "act"}"""
import datetime
import logging
import random
import re

from django.core.cache import cache
from django.db.models import Count, Sum
from django.utils import timezone

from apps.core.models import ApplianceSettings, role_of

log = logging.getLogger("ehs.buddy")
SEE = ("superadmin", "admin", "viewer")
SELL = SEE + ("operator",)
ALL = SEE + ("operator", "files", "cctv", "dev", "reseller")
SKILLS = []


class Ask:
    def __init__(self, user, text="", page=""):
        from apps.core.modules import enabled_keys
        self.user, self.role, self.text, self.page = user, role_of(user), (text or "").strip()[:600], page
        self.low = re.sub(r"\s+", " ", self.text.lower().replace("’", "'"))
        self.on = enabled_keys()


def skill(name, words, roles=ALL, module=None, deep=True):
    """deep: with "why…", "compare…" a model may say more than the lookup (when there is one)"""
    def deco(fn):
        SKILLS.append({"name": name, "rx": re.compile(words, re.I), "roles": roles, "module": module, "deep": deep, "fn": fn})
        return fn
    return deco


def n1(n, a, b=None):
    return f"{n:,} {a if n == 1 else b or a + 's'}"


def money(v):
    v = float(v or 0)
    return f"{ApplianceSettings.get().currency} {v:,.0f}" if v == int(v) else f"{ApplianceSettings.get().currency} {v:,.2f}"


def ago(t):
    m = max(0, int((timezone.now() - t).total_seconds() // 60))
    return "just now" if m < 2 else f"{m} minutes ago" if m < 90 else f"{m // 60} hours ago" if m < 2880 else f"{m // 1440} days ago"


def join(xs):
    xs = [str(x) for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


# ------------------------------------------------------------------ numbers everybody asks for, kept a few seconds
def metrics():
    def look():
        from apps.monitoring.models import MetricSample
        out, since = {}, timezone.now() - datetime.timedelta(minutes=20)
        for k in ("cpu", "mem", "disk", "temp", "load"):
            m = MetricSample.objects.filter(key=k, ts__gte=since).order_by("-ts").values_list("value", flat=True).first()
            if m is not None:
                out[k] = round(m, 1)
        return out
    return cache.get_or_set("buddy:metrics", look, 15)


def wans():
    def look():
        from apps.network.models import WanLink
        return [{"name": w.name, "up": w.is_up, "rtt": w.last_rtt, "loss": w.last_loss} for w in WanLink.objects.filter(enabled=True)]
    return cache.get_or_set("buddy:wans", look, 10)


def online():
    from apps.hotspot.models import Session
    return cache.get_or_set("buddy:online", lambda: Session.objects.filter(status="active").count(), 10)


def day0(days=0):
    return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=days)


def sold(since, until=None):
    from apps.billing.models import Sale
    q = Sale.objects.filter(created__gte=since)
    if until:
        q = q.filter(created__lt=until)
    r = q.aggregate(v=Sum("amount"), n=Sum("quantity"))
    return float(r["v"] or 0), int(r["n"] or 0)


def alerts(hours=24):
    def look():
        from apps.monitoring.models import Alert
        return [{"id": str(a.pk), "at": a.created, "level": a.level, "source": a.source, "title": a.title} for a in
                Alert.objects.filter(created__gte=timezone.now() - datetime.timedelta(hours=24), level__in=("warning", "critical")).order_by("-created")[:30]]
    return [a for a in cache.get_or_set("buddy:alerts", look, 15) if a["at"] >= timezone.now() - datetime.timedelta(hours=hours)]


# ------------------------------------------------------------------ small talk
@skill("hello", r"^(hi+|hey+|hello|yo|salaam\w*|salam\w*|good (morning|afternoon|evening|day)|na+nga def|how are you\b.*)[ !.,?]*(easy|there)?[ !.?]*$", deep=False)
def s_hello(a):
    h = timezone.localtime().hour
    who = a.user.first_name or a.user.get_username()
    hi = "Good morning" if 4 <= h < 12 else "Good afternoon" if h < 18 else "Good evening"
    more = random.choice(["I kept an eye on the box.", "My light is on. What do you need?", "I was just counting packets.", "What shall we look at?"])
    return {"text": f"{hi}, {who}! {more}", "mood": "happy", "act": "wave", "chips": starters(a)}


@skill("thanks", r"^(thanks?|thank you|thx|jere?jef|abaraka)\b.{0,20}$|^(good|well done|great|nice|perfect|cool)( job| boy| work)?[ !.]*$", deep=False)
def s_thanks(a):
    return {"text": random.choice(["Any time!", "You're welcome. That made me glow.", "Happy to help!"]), "mood": "proud", "act": "hop"}


@skill("who", r"\b(who|what) are you\b|\bwhat('s| is) your name\b|\bwhat can you (do|tell)|\bwhat do you know\b|^help( me)?[ !.?]*$", deep=False)
def s_who(a):
    from .models import BuddySettings
    n = BuddySettings.get().name
    return {"text": f"I'm {n}, and I live in this box: the light in my belly is your Wi-Fi. Ask me how it is doing, what uses the processor, or for news. Say “open sessions”, “find my budget file”, “play the last 24 hours” or “deep analysis of the box”, and I take you there. "
                    "You can carry me to another place, and I like it when you stroke my head.", "mood": "proud", "chips": starters(a)}


@skill("play", r"^(please )?(can you )?(dance|jump|hop|wave|yawn|sneeze|cheer|spin)\b.{0,16}$", deep=False)
def s_play(a):
    what = re.search(r"dance|jump|hop|wave|yawn|sneeze|cheer", a.low)
    act = {"jump": "hop"}.get(what.group(0), what.group(0)) if what else "dance"
    return {"text": {"dance": "This one is my favourite!", "hop": "Hup!", "wave": "Hello, hello!", "yawn": "Aaah… sorry.", "sneeze": "A… a… achoo!", "cheer": "Hooray!"}[act], "mood": "happy", "act": act}


@skill("sleep", r"^(go to |good ?)?(sleep|night|bye|goodbye|see you)\b.{0,16}$|^(be )?(quiet|silent|shh+)[ !.]*$", deep=False)
def s_sleep(a):
    return {"text": "Good night. Tap me when you need me.", "mood": "sleepy", "act": "sleep"}


@skill("joke", r"\b(joke|funny|make me laugh)\b", deep=False)
def s_joke(a):
    return {"text": random.choice(["Why did the voucher break up with the customer? Their time was up.", "I asked the router for directions. It gave me three routes and lost me on the way.",
                                   "I tried to lose weight, but it is all fluff.", "There are two kinds of people: those who make backups, and those who will.",
                                   "The printer and I are alike. We both freeze when somebody is in a hurry."]), "mood": "happy", "act": "cheer"}


@skill("time", r"\b(what time|what('s| is) the (time|date)|what day|which day|today's date)\b", deep=False)
def s_time(a):
    t = timezone.localtime()
    return {"text": f"It is {t:%H:%M} on {t:%A}, {t.day} {t:%B %Y}.", "mood": "calm"}


# ------------------------------------------------------------------ the box
@skill("health", r"\b(how('s| is)|is|check) (the |my |our )?(box|system|server|everything|it all|things?)\b|\b(status|health|all (ok|good|well|right)|any(thing)? (wrong|problems?|new)|what('s| is) (up|wrong|new|going on|happening)|brief(ing)?|summary|overview)\b", SELL)
def s_health(a):
    m, bad, good = metrics(), [], []
    w = wans() if "network" in a.on else []
    down = [x["name"] for x in w if not x["up"]]
    if down:
        bad.append(f"the internet line {join(down)} is down")
    elif w:
        good.append("the internet is up" if len(w) == 1 else f"all {len(w)} internet lines are up")
    for k, lim, say in (("disk", 88, "the disk is {:.0f}% full"), ("mem", 92, "the memory is {:.0f}% full"), ("temp", 78, "the box is hot, {:.0f} °C"), ("cpu", 92, "the processor is very busy, {:.0f}%")):
        if m.get(k, 0) >= lim:
            bad.append(say.format(m[k]))
    if a.role in SEE:
        al = [x for x in alerts(24) if x["level"] == "critical"]
        if al:
            bad.append(f"{n1(len(al), 'serious alert')} today, the last one “{al[0]['title']}”")
        if "devices" in a.on:
            d = devices_down()
            if d:
                bad.append(f"{n1(len(d), 'device is', 'devices are')} not answering")
    if "hotspot" in a.on:
        good.append(f"{n1(online(), 'person is', 'people are')} online")
    if "billing" in a.on and a.role in SELL:
        good.append(f"you sold {money(sold(day0())[0])} today")
    text = ("Look at this: " + join(bad) + ". " + (f"Besides that, {join(good)}." if good else "")) if bad else f"All is well. {join(good).capitalize() if good else 'Nothing needs you'}."
    links = [["Alerts", "/monitoring/"]] if bad and a.role in SEE and "monitoring" in a.on else []
    bars = [[{"cpu": "Processor", "mem": "Memory", "disk": "Disk"}[k], m[k], f"{m[k]:.0f}%"] for k in ("cpu", "mem", "disk") if k in m]
    return {"text": text, "mood": "worried" if bad else "happy", "bars": bars, "links": links, "chips": [c for c in starters(a) if "box" not in c.lower()]}


@skill("internet", r"\b(internet|wan|isp|fib(re|er)|ping|latency|lines?|connection)\b(?!.*\b(add|set ?up|change|configure)\b)", SELL, "network")
def s_internet(a):
    w = wans()
    if not w:
        return {"text": "No internet line is set up on this box yet.", "mood": "think", "links": [["Internet lines", "/network/wans/"]] if a.role in SEE else []}
    say = [f"{x['name']} is " + (("up" + (f", {x['rtt']:.0f} ms" if x["rtt"] else "") + (f", losing {x['loss']:.0f}% of the packets" if (x["loss"] or 0) >= 3 else "")) if x["up"] else "down") for x in w]
    bad = [x for x in w if not x["up"] or (x["loss"] or 0) >= 20]
    return {"text": f"{join(say)[0].upper()}{join(say)[1:]}.", "mood": "worried" if bad else "happy", "links": [["Internet lines", "/network/wans/"]] if a.role in SEE else []}


@skill("online", r"\b(who('s| is)|how many|people|users?|clients?|customers?|anyone|anybody)\b.{0,30}\b(online|connected|logged in|on the (wi-?fi|hotspot|network))\b|\bonline (now|users?|people)\b|\bactive sessions?\b", SELL, "hotspot")
def s_online(a):
    from apps.hotspot.models import Session
    n = online()
    rows = list(Session.objects.filter(status="active").exclude(voucher=None).values("voucher__plan__name").annotate(n=Count("id")).order_by("-n")[:5])
    top = Session.objects.filter(status="active").order_by("-down_kbps").first()
    text = f"{n1(n, 'person is', 'people are')} online now." if n else "Nobody is online right now."
    if top and top.down_kbps > 500:
        text += f" The busiest one, {top.hostname or top.ip}, is downloading at {top.down_kbps / 1000:.1f} Mbit/s."
    return {"text": text, "mood": "happy" if n else "calm", "bars": [[r["voucher__plan__name"] or "other", r["n"], str(r["n"])] for r in rows], "links": [["Sessions", "/hotspot/sessions/"]]}


PERIODS = ((r"\byesterday\b", "Yesterday", 1, 0), (r"\blast week\b", "Last week", 14, 7), (r"\b(this |the |past |last 7 )?(week|days)\b", "In the last 7 days", 6, None), (r"\blast month\b", "In the month before", 60, 30),
           (r"\bmonth|30 days\b", "In the last 30 days", 29, None))


@skill("sales", r"\b(sales?|sold|sell|earn\w*|revenue|income|money|turnover|takings|made today|make today|best.?sell\w*)\b(?!.*\bhow (do|can|to)\b)", SELL, "billing")
def s_sales(a):
    from apps.billing.models import Sale, plan_label
    label, back, until = next(((la, b, u) for rx, la, b, u in PERIODS if re.search(rx, a.low)), ("Today", 0, None))
    since, end = day0(back), day0(until) if until is not None else None
    v, n = sold(since, end)
    length = (end or timezone.now()) - since
    was, _n = sold(since - length if back else day0(1), since if back else timezone.now() - datetime.timedelta(days=1))
    text = f"{label} you sold {n1(n, 'voucher')} for {money(v)}." if n else f"{label}: no sales{' yet' if not back else ''}."
    if was and v:
        d = (v - was) / was * 100
        text += f" That is {abs(d):.0f}% {'more' if d >= 0 else 'less'} than {'the same time yesterday' if not back else 'the time before'}." if abs(d) >= 3 else " About the same as before."
    q = Sale.objects.filter(created__gte=since)
    rows = (q.filter(created__lt=end) if end else q).values(p=plan_label()).annotate(s=Sum("amount")).order_by("-s")[:5]
    return {"text": text, "mood": "proud" if v and v >= was else "happy" if v else "calm", "bars": [[r["p"] or "other", float(r["s"] or 0), money(r["s"])] for r in rows if r["s"]], "links": [["Sales", "/billing/sales/"]],
            "chips": ["What did I sell this week?", "And this month?"] if not back else ["What did I sell today?"]}


@skill("voucher", r"\b(vouchers?|codes?|tickets?)\b.{0,24}\b(left|unused|stock|remain\w*|available|have|many)\b|\bhow many (vouchers?|codes?)\b", SELL, "hotspot")
def s_vouchers(a):
    from apps.hotspot.models import Voucher
    rows = list(Voucher.objects.filter(status="unused", removed_at=None).values("plan__name").annotate(n=Count("id")).order_by("-n"))
    n = sum(r["n"] for r in rows)
    low = [r["plan__name"] for r in rows if r["n"] < 10]
    return {"text": (f"{n1(n, 'voucher is', 'vouchers are')} unused." + (f" Nearly out: {join(low[:4])}." if low else "")) if n else "No unused vouchers are left. Time to make some.", "mood": "worried" if not n else "calm",
            "bars": [[r["plan__name"], r["n"], str(r["n"])] for r in rows[:6]], "links": [["Vouchers", "/hotspot/vouchers/"]]}


def look_up(a):
    """A voucher code, IP or MAC address somewhere in the question."""
    if a.role not in SELL or "hotspot" not in a.on:
        return None
    from django.db.models import Q
    from apps.hotspot.models import Session, Voucher
    ip = re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", a.text)
    mac = re.search(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b", a.text)
    if ip or mac:
        s = Session.objects.filter(Q(ip=ip.group(0)) if ip else Q(mac__iexact=mac.group(0).replace("-", ":"))).select_related("voucher__plan").order_by("-started_at").first()
        if s is None:
            return None
        return {"text": f"{s.hostname or s.mac or s.ip} is {'online now' if s.status == 'active' else 'offline, last seen ' + ago(s.last_activity)}" + (f" with voucher {s.voucher.code} ({s.voucher.plan.name})" if s.voucher_id else "")
                + f". It used {(s.bytes_up + s.bytes_down) / 1e6:,.0f} MB in this session.", "mood": "happy" if s.status == "active" else "calm", "links": [["Sessions", "/hotspot/sessions/"]]}
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]{3,31}", a.text) if any(c.isdigit() for c in w) or w.isupper()][:6]
    v = Voucher.objects.filter(code__in={x for w in words for x in (w, w.upper(), w.lower())}).select_related("plan").first() if words else None
    if v is None:
        return None
    s = v.sessions.order_by("-started_at").first()
    text = f"Voucher {v.code} is a {v.plan.name} voucher: {v.get_status_display().lower()}."
    if v.expires_at and v.status == "active":
        text += f" It ends {timezone.localtime(v.expires_at):%d %b, %H:%M}."
    if v.ended_reason:
        text += f" It ended because: {v.ended_reason}."
    if s:
        text += f" {'Online now' if s.status == 'active' else 'Last used ' + ago(s.last_activity)} on {s.hostname or s.mac or s.ip}."
    return {"text": text, "mood": "calm", "links": [["Vouchers", f"/hotspot/vouchers/?q={v.code}"]]}


@skill("vitals", r"\b(cpu|processor|memory|ram|disk|storage|space|temperature|temp|hot|load|uptime|how long .{0,12}(on|running))\b", SEE)
def s_vitals(a):
    m = metrics()
    try:
        with open("/proc/uptime") as fh:
            up = int(float(fh.read().split()[0]))
        up = n1(up // 86400, "day") if up >= 86400 else n1(up // 3600, "hour")
    except (OSError, ValueError, IndexError):
        up = ""
    say = [t.format(m[k]) for k, t in (("cpu", "the processor is at {:.0f}%"), ("mem", "memory at {:.0f}%"), ("disk", "the disk at {:.0f}%"), ("temp", "and it is {:.0f} °C warm")) if k in m]
    text = (", ".join(say) + ".").capitalize() if say else "I have no fresh numbers yet."
    return {"text": text + (f" It has been running for {up}." if up else ""), "mood": "worried" if m.get("disk", 0) > 88 or m.get("temp", 0) > 78 or m.get("mem", 0) > 92 else "calm",
            "bars": [[la, m[k], f"{m[k]:.0f}%"] for k, la in (("cpu", "Processor"), ("mem", "Memory"), ("disk", "Disk")) if k in m], "links": [["Dashboard", "/"]]}


def devices_down():
    from apps.devices.models import Device
    return cache.get_or_set("buddy:down", lambda: list(Device.objects.filter(monitor=True, status="down").values_list("name", flat=True)[:20]), 20)


@skill("devices", r"\b(devices?|access points?|aps?|switch(es)?|routers?|antennas?|mikrotiks?)\b.{0,30}\b(down|off(line)?|up|working|status|answer\w*|ok|dead|many)\b|\b(which|what|any) (devices?|routers?|aps?)\b|\bwhat('s| is) (down|offline)\b", SEE, "devices")
def s_devices(a):
    from apps.devices.models import Device
    d = devices_down()
    n = Device.objects.filter(monitor=True).count()
    return {"text": f"{join(d[:6])} {'does' if len(d) == 1 else 'do'} not answer{f', and {len(d) - 6} more' if len(d) > 6 else ''}." if d else f"All {n1(n, 'device')} I watch are up." if n else "I watch no devices yet.",
            "mood": "worried" if d else "happy", "links": [["Devices", "/devices/"]]}


@skill("alerts", r"\b(alerts?|warnings?|notifications?|did (anything|something) happen|what happened|what did i miss)\b(?!.*\bhow (do|can|to)\b)", SEE, "monitoring")
def s_alerts(a):
    al = alerts(24)
    if not al:
        return {"text": "No warnings in the last 24 hours.", "mood": "happy", "links": [["Alerts", "/monitoring/"]]}
    crit = sum(1 for x in al if x["level"] == "critical")
    return {"text": f"{n1(len(al), 'warning')} in the last 24 hours{f', {crit} of them serious' if crit else ''}. The latest: " + "; ".join(f"{x['title']} ({ago(x['at'])})" for x in al[:3]) + ".", "mood": "worried" if crit else "calm",
            "links": [["Alerts", "/monitoring/"]]}


@skill("code", r"\b(code security|weak spots?|my (code|projects?) (safe|secure)|grade)\b", SEE + ("dev",), "codeintel")
def s_code(a):
    from apps.codeintel.models import CodeScan
    out = {}
    for s in CodeScan.objects.filter(status="done").select_related("repo").order_by("repo_id", "-created").only("grade", "repo__name", "created"):
        out.setdefault(s.repo.name, s.grade)
    return {"text": join([f"{k} has grade {v}" for k, v in sorted(out.items(), key=lambda x: x[1], reverse=True)][:6]) + "." if out else "I have not looked at any project yet.", "mood": "worried" if "F" in out.values() else "calm", "links": [["Code security", "/codesec/"]]}


@skill("shield", r"\b(attack\w*|hack\w*|shield|security|safe|threats?|incidents?|virus\w*|malware|block(ed)? (hosts?|address\w*|ips?|people))\b(?!.*\bhow (do|can|to)\b)", SEE, "security")
def s_shield(a):
    from apps.security.models import BlockedHost, Incident, SecuritySettings
    o = Incident.objects.filter(status__in=("open", "investigating"))
    n, b, sc = o.count(), BlockedHost.objects.filter(active=True).count(), SecuritySettings.get().posture_score
    last = o.order_by("-last_seen").first()
    return {"text": (f"{n1(n, 'security incident is', 'security incidents are')} open. The last one: {last.title}, {ago(last.last_seen)}." if n else "No open security incidents.") + f" {n1(b, 'address is', 'addresses are')} blocked, and the security score is {sc} of 100.",
            "mood": "worried" if n else "proud" if sc >= 70 else "calm", "links": [["Shield", "/security/"], ["Incidents", "/security/incidents/"]] if n else [["Shield", "/security/"]]}


@skill("agents", r"\b(agents?|helpers?)\b.{0,40}\b(doing|busy|status|working|now|done|ready|running)\b|\bwhat (are|do) (my|the) (agents?|helpers?)\b", ("superadmin", "admin"), "agents", deep=False)
def s_agents(a):
    from apps.agents.models import Helper
    q = Helper.objects.filter(order__user=a.user, order__status="run")
    ask, busy, eyes = (list(q.filter(status__in=s).values_list("name", flat=True)[:6]) for s in (("ask",), ("run", "queue", "build", "nap"), ("watch",)))
    t = " ".join(x for x in (f"{join(ask)} {'has' if len(ask) == 1 else 'have'} a question for you." if ask else "", f"{join(busy)} {'is' if len(busy) == 1 else 'are'} at work." if busy else "", f"{join(eyes)} {'keeps' if len(eyes) == 1 else 'keep'} watch." if eyes else "") if x)
    return {"text": t or "Nobody is at work. Give me a job, and I make helpers for it.", "mood": "listen" if ask else "happy", "links": [["Agents", "/agents/"]]}


@skill("give_agents", r"\b(keep an eye on|keep watch|watch (over |my |the |for )|let me know (when|if)|(tell|warn|call|wake) me (when|as soon as)|make (an |some )?agents?|start (an |some )?agents?|spin up|notify me (when|if))\b", ("superadmin", "admin"), "agents", deep=False)
def s_give(a):
    from urllib.parse import quote
    return {"text": "I can make a helper for that. It looks for you all day and night, and the AI sleeps until something happens. Shall we?", "mood": "proud", "act": "hop", "links": [["Make the helper", "/agents/?wish=" + quote(a.text)]]}


SKILLS.insert(0, SKILLS.pop())                        # before the skills that would only answer "how is it now"


@skill("backup", r"\b(last|latest|when|is there|do i have|have).{0,24}\bback ?ups?\b|\bback ?ups? (ok|status|done|working)\b", SEE, "backup")
def s_backup(a):
    from apps.backup.models import BackupFile
    b = BackupFile.objects.order_by("-created").first()
    old = b and (timezone.now() - b.created).days > 14
    return {"text": f"The last settings backup was made {ago(b.created)}." + (" That is a while ago: make a new one." if old else "") if b else "There is no settings backup yet. Let's make one!", "mood": "worried" if not b or old else "happy", "links": [["Backup", "/backup/"]]}


@skill("cameras", r"\b(cameras?|cctv)\b(?!.*\b(add|set ?up|how (do|can|to))\b)", SEE + ("cctv",), "cctv")
def s_cameras(a):
    from apps.cctv.models import Camera
    rows = dict(Camera.objects.values_list("status").annotate(n=Count("id")))
    n = sum(rows.values())
    off = list(Camera.objects.exclude(status__in=("online", "ok", "up", "unknown")).values_list("name", flat=True)[:5])
    return {"text": "No cameras are set up." if not n else f"{n1(n, 'camera')}. " + (f"Not answering: {join(off)}." if off else "All fine."), "mood": "worried" if off else "calm", "links": [["Cameras", "/cctv/"]]}


@skill("updates", r"\b(updates?|new version|which version|what version)\b(?!.*\bhow (do|can|to)\b)", SEE, "updates")
def s_updates(a):
    from django.conf import settings

    from apps.updates.models import Release
    r = Release.objects.filter(status="staged").order_by("-created").first()
    return {"text": f"The box runs version {settings.VERSION}. " + ("A new one is ready to install." if r else "I know of no newer one."), "mood": "happy" if r else "calm", "links": [["Updates", "/system/updates/"]]}


# ------------------------------------------------------------------ the newspaper
TOPIC = r"(?:about|on|for|of|regarding)\s+(.{2,80}?)(?:\s+(?:please|today|for me|now))*[ .!?]*$"


def topic_in(low):
    m = re.search(r"\b(?:news|headlines|stories|articles|latest)\s+" + TOPIC, low) or re.search(r"\b(?:find|get|bring|show|give|tell)\b.{0,12}?\b([\w '&-]{3,60}?)\s+(?:news|headlines)\b", low)
    t = re.sub(r"^(me|the|some|any|latest|today's|all|my|us|a|new)\b\s*|^(the|some|any|latest)\b\s*", "", re.sub(r"^(me|us)\s+", "", m.group(1).strip())) if m else ""
    return [x.strip(" .,") for x in re.split(r",|\band\b|;", t) if len(x.strip(" .,")) > 1][:5]


@skill("interest", r"\b(i('m| am) interested in|i (like|love|follow)|add|remove|drop|forget|stop)\b.{2,80}\b(news|paper|newspaper|topics?|interests?)\b|\bi('m| am) interested in\b", deep=False)
def s_interest(a):
    from .models import BuddyPerson
    p, _ = BuddyPerson.objects.get_or_create(user=a.user)
    m = re.search(r"\b(?:interested in|like|love|follow|add|remove|drop|forget|stop)\s+(.+?)(?:\s+(?:to|from|in|news|as)\b.*)?[ .!?]*$", a.low)
    ts = [x.strip(" .,") for x in re.split(r",|\band\b", m.group(1)) if len(x.strip(" .,")) > 1][:6] if m else []
    if not ts:
        return None
    gone = re.search(r"\b(remove|drop|forget|stop)\b", a.low)
    have = [t for t in p.topics if t.lower() not in ts]
    p.topics = have if gone else (have + [t[:60] for t in ts])[:12]
    p.save(update_fields=["topics", "updated"])
    return {"text": f"Gone: {join(ts)}." if gone else f"Noted! {join(ts)} will be in your newspaper.", "mood": "happy", "act": "nod", "links": [["Your newspaper", "/buddy/paper/"]], "chips": ["Print my newspaper"]}


@skill("news", r"\b(news|newspaper|headlines|the paper|my paper)\b", deep=False)
def s_news(a):
    from .models import BuddyPerson, BuddySettings
    if not BuddySettings.get().news:
        return {"text": "The newspaper is switched off in my settings.", "mood": "sad"}
    ts = topic_in(a.low)
    p, _ = BuddyPerson.objects.get_or_create(user=a.user)
    if not ts and not p.topics:
        return {"text": "Gladly! What do you want to read about? Say for example: “news about football and solar power”.", "mood": "listen", "chips": ["News about The Gambia", "News about football", "News about technology"]}
    return {"text": f"I'll run and get the news{' about ' + join(ts) if ts else ''}!", "mood": "happy", "act": "hop", "paper": ts or p.topics}


# ------------------------------------------------------------------ where is what
def pages(a):
    from apps.core.menu import build_menu
    return [(i["label"], i["url"], g["title"]) for g in build_menu(a.on, a.role, a.user) for i in g["items"]]


def find_page(a, words):
    want = {re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]{2,}", words) if w not in ("the", "page", "my", "to", "me", "please", "menu", "screen", "tab", "settings" if len(words.split()) > 2 else "-")}
    best = (0, None)
    for label, url, group in pages(a):
        have = {re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]{2,}", label.lower())}
        hit = len(want & have)
        if want and hit:
            sc = hit / len(want) + hit / max(1, len(have)) * .6 + (.15 if want & {re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]{2,}", group.lower())} else 0)
            best = max(best, (sc, (label, url)), key=lambda x: x[0])
    return best[1] if best[0] >= .75 else None


@skill("open", r"^(please )?(can you )?(open|go to|show me|take me to|where (is|are|do i find)|bring me to)\b", deep=False)
def s_open(a):
    m = re.match(r"^(?:please )?(?:can you )?(open|go to|show me|take me to|where (?:is|are|do i find)|bring me to)\s+(.+)$", a.low)
    hit = find_page(a, m.group(2)) if m else None
    if not hit:
        return None
    go = m.group(1) in ("open", "go to", "take me to", "bring me to")
    return {"text": f"{hit[0]}: here we go!" if go else f"You find it under {hit[0]}.", "mood": "happy", "links": [[f"Open {hit[0]}", hit[1]]], **({"go": hit[1]} if go else {})}


@skill("page", r"\b(this page|what (is|can i do) (this|here)|explain this|help (me )?(here|with this))\b")
def s_page(a):
    from apps.help import search
    here = next((label for label, url, _g in pages(a) if url == a.page), "")
    secs = ([h for h in search.search(here, 3) if h.score >= 8 and "/whats-new/" not in h.section.url] if here else []) or search.for_page(a.page or "/", 4)
    if not secs:
        return {"text": "The manual says nothing about this page. Ask me in your own words.", "mood": "think"}
    s0 = _sec(secs[0])
    return {"text": f"{s0.title}: {short(s0.text, 260)}", "mood": "listen", "links": [[_sec(s).title[:44], _sec(s).url] for s in secs[:3]]}


def _sec(s):
    return getattr(s, "section", s)


def short(text, n):
    t = re.sub(r"\s+", " ", re.sub(r"[*`#>|]", "", text)).strip()
    if len(t) <= n:
        return t
    cut = t[:n]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind(": "))
    return cut[:end + 1] if end > n * .45 else cut[:cut.rfind(" ")] + "…"


def manual(a, sure=8.0):
    """The best page of the manual for a question, or None."""
    from apps.help import search
    hits = [h for h in search.search(a.text, 6) if "/whats-new/" not in h.section.url][:3]
    if not hits or hits[0].score < sure:
        return None
    s = hits[0].section
    return {"text": f"{s.title}. {short(s.text, 300)}", "mood": "listen", "links": [["Read all of it", s.url]] + [[h.section.title[:44], h.section.url] for h in hits[1:3] if h.score > hits[0].score * .6]}


HOW = re.compile(r"\b(how (do|can|to|would|should)|where (do|can)|can i|steps?|set ?up|configure|install)\b", re.I)
DEEP = re.compile(r"\b(why|explain|compare|suggest|advice|advise|recommend|should i|what (would|should)|write|draft|translate|summari[sz]e|ideas?|plan for|improve|because|difference|mean(s|ing)?|help me (decide|think))\b", re.I)


def match(a):
    return [s for s in SKILLS if a.role in s["roles"] and (not s["module"] or s["module"] in a.on) and s["rx"].search(a.low)]


def denied(a):
    """A question a skill knows, but not for this person: say so, and never let a model guess."""
    hit = [s for s in SKILLS if s["roles"] != ALL and (not s["module"] or s["module"] in a.on) and s["rx"].search(a.low)]
    return bool([s for s in hit if not s.get("first")]) and not [s for s in match(a) if not s.get("first")]


def quick(a, thinker=False):
    """→ an answer, or None: this one needs a model (or nobody knows). thinker: there is a model to pass hard questions to."""
    hits = match(a)
    for s in [s for s in hits if s.get("first")]:         # guide.py: where to go, what to look at
        got = _run(s["fn"], a)
        if got:
            return got
    hits = [s for s in hits if not s.get("first")]
    got = _run(look_up, a)
    if got:
        return got
    if not hits and len(a.low.split()) <= 5 and any(re.search(p[0], a.low) for p in PERIODS) and cache.get(f"buddy:last:{a.user.pk}") == "sales":
        hits = [s for s in SKILLS if s["name"] == "sales" and a.role in s["roles"]]      # "And this month?"
    how, deep = HOW.search(a.low), DEEP.search(a.low) or len(a.low.split()) > 16
    if how and not any(not s["deep"] for s in hits[:1]):
        got = _run(manual, a)
        if got and not (deep and thinker):
            return got
    if hits and not (deep and thinker and hits[0]["deep"]):
        for s in hits:
            got = _run(s["fn"], a)
            if got:
                cache.set(f"buddy:last:{a.user.pk}", s["name"], 600)
                return got
    if denied(a):
        return {"text": "That is not for your account. An administrator can tell you.", "mood": "calm"}
    if thinker:
        return None
    got = _run(manual, a)
    if got:
        return got
    p = find_page(a, a.low) if len(a.low.split()) <= 4 else None
    return {"text": f"Do you mean {p[0]}?", "mood": "think", "links": [[f"Open {p[0]}", p[1]]]} if p else None


def _run(fn, a):
    try:
        return fn(a)
    except Exception:                                      # noqa: BLE001 — one skill failing: the next may know
        log.exception("buddy: %s", getattr(fn, "__name__", fn))
        return None


def facts_for(a):
    """For a model: what the skills that fit this question say, and always the state of the box in one line."""
    out = []
    for s in [s for s in match(a) if s["deep"]][:3] + [s for s in SKILLS if s["name"] == "health" and a.role in s["roles"]]:
        got = _run(s["fn"], a)
        if got:
            t = got["text"] + ("" if not got.get("bars") else " (" + ", ".join(f"{b[0]}: {b[2]}" for b in got["bars"]) + ")")
            if t not in out:
                out.append(t)
    return out


@skill("meetings", r"\b(my|last|latest|our) (promises?|meetings?|minutes|action (points?|items?))\b|\bwhat (did|have|do) (i|we) (promised?|agreed?|decided?)\b|\b(what|anything).{0,30}\b(from|in) (my|the|our) (last )?meetings?\b|\bwhat do i (have|need) to do\b(?!.{0,8}\bto\b)|\bwhat waits for me\b", ALL, "files")
def s_meetings(a):
    from apps.meetings.brief import say
    return say(a.user)



def starters(a):
    out = []
    if a.role in SELL:
        out.append("How is the box?")
        if "hotspot" in a.on:
            out.append("Who is online?")
        if "billing" in a.on:
            out.append("What did I sell today?")
    if a.role in SEE and "monitoring" in a.on:
        out += ["What is using the processor?", "What did I miss?"]
    return (out + ["Find news for me", "What can I do on this page?", "What can you do?"])[:6]


def brief(a):
    """The first words of the day."""
    who, bits = a.user.first_name or a.user.get_username(), []
    if "billing" in a.on and a.role in SELL:
        v, n = sold(day0(1), day0())
        bits.append(f"yesterday you sold {n1(n, 'voucher')} for {money(v)}" if n else "yesterday nothing was sold")
    if a.role in SEE:
        al, early = alerts(12), timezone.localtime().hour < 12
        when = "in the night" if early else "in the last twelve hours"
        bits.append(f"there {'was' if len(al) == 1 else 'were'} {n1(len(al), 'warning')} {when}" if al else "the night was quiet" if early else "there were no warnings today")
    if a.role in SELL and "network" in a.on and wans():
        d = [w["name"] for w in wans() if not w["up"]]
        bits.append(f"{join(d)} is down" if d else "the internet is up")
    if "files" in a.on:
        from apps.meetings.brief import first_words
        if x := first_words(a.user):
            bits.append(x)
    h = timezone.localtime().hour
    return f"{'Good morning' if h < 12 else 'Good afternoon' if h < 18 else 'Good evening'}, {who}! " + (join(bits)[0].upper() + join(bits)[1:] + "." if bits else "Nice to see you.")
