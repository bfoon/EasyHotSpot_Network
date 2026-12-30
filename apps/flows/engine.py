"""A request on its way: from block to block until somebody has to do something, or it ends.

Everything that changes a case happens under its lock (_locked). What reaches people (messages, documents to sign, the AI)
waits until that is saved."""
import datetime
import logging
import re
from contextlib import contextmanager

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.files import access, parts

from . import graph, people
from .models import Case, CaseEvent, Flow, FlowVersion, Step

log = logging.getLogger("ehs.flows")
HUMAN = ("approve", "task", "sign", "fix")
MOST_MOVES = 400


class FlowError(Exception):
    """Said to the person as it is."""


# ─────────────────────────────── small things ───────────────────────────────
def event(case, kind, text, node="", who=""):
    CaseEvent.objects.create(case=case, kind=kind, node=node, who=who[:120], text=str(text)[:600])


def tell(u, label, text, link, button="Open it"):
    """The bell on the box, and an email when the box can send one."""
    from apps.core import background
    from apps.core.services import mail
    try:
        background.notify(u.pk, label, text=text, link=link, link_label=button)
        if u.email and mail.ready():
            _mail(u.email, label, text, link)
    except Exception:                                    # noqa: BLE001 — the case goes on
        log.warning("flows: could not tell user %s", u.pk, exc_info=True)


def _mail(to, label, text, link):
    from django.core.mail import send_mail
    try:
        send_mail(re.sub(r"[\r\n]+", " ", label)[:150], f"{text}\n\n{link}\n", None, [to], fail_silently=False)
    except Exception as e:                               # noqa: BLE001
        log.warning("flows: email failed: %s", e)


def url(case):
    return f"/files/flows/case/{case.pk}/"


def later(f, *a):
    transaction.on_commit(lambda: f(*a))


def tell_later(case, u, label, text, link=None, button="Open it"):
    later(tell, u, label, text, (case.base + link) if link and case.base and not link.startswith("http") else link or case.base + url(case), button)


def tell_starter(case, label, text):
    if case.starter_id:
        tell_later(case, case.starter, label, text, None if access.can_use(case.starter) else f"/f/flow/{case.token}/")
    elif case.starter_email:
        from apps.core.services import mail
        if mail.ready():
            later(_mail, case.starter_email, label, text, f"{case.base}/f/flow/{case.token}/")


def names(case):
    return {q["id"]: q.get("title") or q["id"] for q in case.version.fields}


def show(q, a):
    from apps.office.forms import answer_text
    if q.get("type") == "signature" and a:
        return "signed"
    if q.get("type") == "date" and graph._date(a):
        d = graph._date(a)
        return f"{d.day} {d:%b %Y}"
    if q.get("type") == "number" and isinstance(a, (int, float)) and not isinstance(a, bool):
        return f"{a:,}"
    return answer_text(q, a)


def fill(text, case):
    """“{Amount}” in a text → what was answered. A question's title or its id; {number}, {name}, {title}, {reason}."""
    known = {"number": case.number, "name": case.starter_name, "title": case.title, "reason": case.result, "workflow": case.flow.title}
    for q in case.version.fields:
        v = show(q, case.data.get(q["id"]))
        known[q["id"].lower()] = v
        known[str(q.get("title") or "").strip().lower()] = v
    return re.sub(r"\{\{?\s*([^{}\n]{1,120}?)\s*\}?\}", lambda m: str(known[m[1].lower()]) if m[1].lower() in known else m[0], text or "")


def extras(case):
    since = timezone.now() - datetime.timedelta(days=30)
    q = Case.objects.filter(flow=case.flow, created__gte=since).exclude(status="canceled")
    who = {"starter_id": case.starter_id} if case.starter_id else {"starter_email__iexact": case.starter_email} if case.starter_email else None
    return {"_times30": q.filter(**who).count() if who else 1, "_warnings": len(case.flags), "_weekday": timezone.localtime(case.created or timezone.now()).strftime("%A")}


def due_at(hours, weekdays, start=None):
    """Hours from now. With weekdays, Saturday and Sunday do not count."""
    t = timezone.localtime(start or timezone.now())
    if not hours:
        return None
    if not weekdays:
        return t + datetime.timedelta(hours=hours)
    left = float(hours)
    while True:
        if t.weekday() >= 5:
            t = (t + datetime.timedelta(days=7 - t.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        night = (t + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        room = (night - t).total_seconds() / 3600
        if left <= room:
            return t + datetime.timedelta(hours=left)
        left -= room
        t = night


@contextmanager
def _locked(case_id, open_=True):
    with transaction.atomic():
        c = Case.objects.select_for_update(of=("self",)).select_related("flow", "version", "flow__owner", "starter").get(pk=case_id)
        if open_ and c.status not in ("running", "stuck"):
            raise FlowError("This request is finished already.")
        yield c


# ─────────────────────────────── switching a workflow on ───────────────────────────────
def fields_of(form):
    from apps.office.forms import NO_ANSWER
    return [q for q in (form.questions or []) if q.get("type") not in NO_ANSWER] if form else []


def problems(flow):
    from .models import Seat
    seats = {str(s.pk): sum(1 for u in s.users.all() if access.can_use(u)) for s in Seat.objects.prefetch_related("users")}
    out = graph.problems(graph.clean(flow.graph), fields_of(flow.form), seats, flow.form_id is not None)
    if any(n["kind"] == "sign" for n in graph.clean(flow.graph)["nodes"]) and not parts.on("sign"):
        out.append({"node": "", "bad": True, "text": "EasySign is switched off, and this workflow needs signatures. An administrator can switch it on under File server rooms."})
    return out


def publish(flow, user):
    bad = [p for p in problems(flow) if p["bad"]]
    if bad:
        raise FlowError(bad[0]["text"] + (f" ({len(bad) - 1} more)" if len(bad) > 1 else ""))
    g, fs, last = graph.clean(flow.graph), fields_of(flow.form), flow.versions.first()
    if last is None or last.graph != g or last.fields != fs or last.rules != flow.rules:
        last = FlowVersion.objects.create(flow=flow, no=(last.no if last else 0) + 1, graph=g, fields=fs, rules=flow.rules, by=user)
    form = flow.form
    want = bool(graph.start_of(g)["cfg"]["inside"])
    if bool((form.settings or {}).get("login")) != want or not form.accepting:
        form.settings, form.accepting = {**(form.settings or {}), "login": want}, True
        form.save(update_fields=["settings", "accepting", "updated"])
    flow.status = "live"
    flow.save(update_fields=["status", "updated"])
    return last


# ─────────────────────────────── a request begins ───────────────────────────────
def from_response(r, base=""):
    """An answer to a form: every workflow that is on and begins with this form starts. → [Case]"""
    if not parts.on("flows"):
        return []
    return [c for c in (start(f, r.answers, r.user, r, base) for f in Flow.objects.filter(form_id=r.form_id, status="live").select_related("owner")) if c]


def start(flow, data, user=None, response=None, base=""):
    v = flow.versions.first()
    if v is None:
        return None
    g = v.graph
    mail = next((str(data[q["id"]]) for q in v.fields if q["type"] == "email" and data.get(q["id"])), "")
    said = next((str(data[q["id"]]) for q in v.fields if q["type"] == "short" and data.get(q["id"]) and re.search(r"name|nom", q.get("title") or "", re.I)), "")
    docs = [{"id": x["id"], "name": x["name"], "by": "", "at": timezone.now().isoformat(), "what": q.get("title") or "File"} for q in v.fields if q["type"] == "file" for x in data.get(q["id"]) or [] if isinstance(x, dict) and x.get("id")]
    with transaction.atomic():
        Flow.objects.filter(pk=flow.pk).update(count=F("count") + 1)
        n = Flow.objects.values_list("count", flat=True).get(pk=flow.pk)
        c = Case.objects.create(flow=flow, version=v, number=n, title=flow.title, starter=user, starter_name=(access.display_name(user) if user else said or mail or "Somebody")[:120],
                                starter_email=((user.email if user else "") or mail)[:254], data=data, docs=docs, response=response, base=base[:200])
        t = fill(graph.start_of(g)["cfg"].get("name") or "", c).strip()
        c.title = (t or f"{flow.title}: {c.starter_name}")[:200]
        c.save(update_fields=["title"])
        event(c, "start", f"{c.starter_name} asked.", graph.start_of(g)["id"], c.starter_name)
        walk(c, [(graph.start_of(g)["id"], "out")])
    return c


# ─────────────────────────────── from block to block ───────────────────────────────
def walk(case, moves):
    """moves: [(block, way out)]. Goes on until everything waits for somebody, or the end."""
    g, moves, n = case.version.graph, list(moves), 0
    by = graph.index(g)
    while case.status in ("running", "stuck"):
        while moves and case.status in ("running", "stuck"):
            a, p = moves.pop(0)
            case.trail = (case.trail + [[a, p]])[-600:]
            n += 1
            if n > MOST_MOVES:
                stuck(case, "It turned in a circle. Look at the drawing.", a)
                moves = []
                break
            for b in graph.nexts(g, a, p):
                way = enter(case, by[b], a)
                if case.status not in ("running", "stuck"):
                    break
                if way:
                    moves.append((b, way))
        if case.status not in ("running", "stuck") or case.steps.filter(state="open").exists():
            break
        if case.joins:                                   # the others never come: they went another way
            b = next(iter(case.joins))
            case.joins = {k: v for k, v in case.joins.items() if k != b}
            moves = [(b, "out")]
            continue
        if case.status == "running":
            finish(case, "done", "")
        break
    case.save()


def enter(case, n, came):
    """Into a block. → the way out when it goes on at once, None when it waits (or it was the end)."""
    k, c, i = n["kind"], n["cfg"], n["id"]
    if k in ("approve", "task", "sign"):
        ask(case, n)
        return None
    if k == "check":
        way = graph.branch(n, case.data, extras(case), timezone.localdate())
        b = next((b for b in c["branches"] if b["id"] == way), None)
        why = (" and " if not b or b["match"] == "all" else " or ").join(graph.words(x, names(case)) for x in b["if"]) if b else "none of its conditions"
        event(case, "rule", f"{n['title']}: {(b['label'] if b else '') or ('Otherwise' if not b else 'Yes')} ({why})", i)
        return way
    if k == "warn":
        r = next((r for r in case.version.rules if r["id"] in c.get("rule", [])), None)
        case.flags = case.flags + [{"text": fill(c["text"], case), "level": c["level"], "quote": r["quote"] if r else "", "page": r.get("page") if r else None}]
        event(case, "warn", fill(c["text"], case), i)
        return "out"
    if k == "tell":
        found, _lost = people.resolve(c["who"], case)
        text = fill(c["text"], case)
        for u in found:
            tell_later(case, u, f"{case.flow.title}: {n['title']}", text)
        if "starter" in c["who"] and not case.starter_id:
            tell_starter(case, n["title"], text)
        event(case, "tell", f"{n['title']}: told {', '.join(access.display_name(u) for u in found) or case.starter_name}", i)
        return "out"
    if k == "wait":
        until = None
        if c["until"]:
            d = graph._date(case.data.get(c["until"]))
            until = timezone.make_aware(datetime.datetime.combine(d, datetime.time(7, 0))) if d else None
        until = until or timezone.now() + datetime.timedelta(hours=c["hours"])
        if until <= timezone.now():
            return "out"
        Step.objects.create(case=case, node=i, kind="wait", title=n["title"], due=until)
        event(case, "wait", f"{n['title']}: until {timezone.localtime(until):%d %b %Y, %H:%M}", i)
        return None
    if k == "ai":
        s = Step.objects.create(case=case, node=i, kind="ai", title=n["title"])
        from .tasks import look
        later(look.delay, str(s.pk))
        return None
    if k == "keep":
        from .tasks import keep
        later(keep.delay, str(case.pk), i)
        event(case, "keep", f"{n['title']}: the record goes into Files", i)
        return "out"
    if k == "join":
        need = {e["a"] for e in case.version.graph["edges"] if e["b"] == i}
        have = list(dict.fromkeys(case.joins.get(i, []) + [came]))
        if need <= set(have):
            case.joins = {x: v for x, v in case.joins.items() if x != i}
            return "out"
        case.joins = {**case.joins, i: have}
        return None
    if k == "end":
        case.trail = case.trail + [[i, ""]]
        finish(case, c["result"], fill(c["text"], case))
    return None


def ask(case, n):
    c, i = n["cfg"], n["id"]
    own = n["kind"] != "approve" or c.get("own")
    found, lost, other = people.or_somebody(c["who"], case, own)
    outside = n["kind"] == "sign" and "starter" in c["who"] and not case.starter_id
    if outside:
        found = [] if c["who"] == ["starter"] else [u for u in found if not other]
        lost = [x for x in lost if x != people.NAMES["starter"]]
    s = Step.objects.create(case=case, node=i, kind=n["kind"], title=n["title"], due=due_at(c.get("hours"), case.flow.weekdays))
    s.people.set(found)
    if lost and not outside:
        event(case, "lost", f"{n['title']}: nobody there for {', '.join(lost)}" + (f", so it goes to {', '.join(access.display_name(u) for u in found)}" if other and found else ""), i)
    if not found and not outside:
        s.state, s.ended = "skipped", timezone.now()
        s.save(update_fields=["state", "ended", "updated"])
        stuck(case, f"{n['title']}: there is nobody who could do it.", i)
        return
    event(case, "ask", f"{n['title']}: with {', '.join([access.display_name(u) for u in found] + ([case.starter_name] if outside else []))}", i)
    if n["kind"] == "sign":
        from .paper import send_to_sign
        later(send_to_sign, str(s.pk))
    else:
        for u in found:
            tell_later(case, u, f"{'Please decide' if n['kind'] == 'approve' else 'For you to do'}: {case.title}", fill(c.get("say"), case) or f"{case.flow.title}, number {case.number}, from {case.starter_name}.")


def stuck(case, why, node=""):
    case.status, case.result = "stuck", why[:400]
    event(case, "stuck", why, node)
    for u in {u.pk: u for u in [case.flow.owner, *people.admins()[:2]] if u}.values():
        tell_later(case, u, f"A request needs help: {case.title}", why)


def finish(case, status, text, auto=None):
    case.status, case.result, case.ended = status, (text or "")[:400], timezone.now()
    case.auto = not case.steps.filter(kind__in=("approve", "sign", "task"), state="done", by__isnull=False).exists() if auto is None else auto
    case.joins = {}
    close(case)
    event(case, "end", {"approved": "Approved", "rejected": "Rejected", "done": "Finished", "canceled": "Withdrawn"}[status] + (f": {text}" if text else ""))
    if status != "canceled":
        tell_starter(case, {"approved": "Approved: ", "rejected": "Rejected: "}.get(status, "Finished: ") + case.title, text or "Your request is finished.")


def close(case, but=None):
    """Whatever is still open is not needed any more; documents still out for signing come back."""
    for s in case.steps.filter(state="open").exclude(pk=but).select_related("envelope"):
        s.state, s.ended = "skipped", timezone.now()
        s.save(update_fields=["state", "ended", "updated"])
        if s.envelope_id and s.envelope.status == "sent":
            from apps.easysign import service
            later(_quiet, service.void, s.envelope, case.flow.owner, "The request it belongs to is finished")


def _quiet(f, *a):
    try:
        f(*a)
    except Exception as e:                               # noqa: BLE001
        log.warning("flows: %s: %s", getattr(f, "__name__", f), e)


def leave(case, s, port, by=None, note=""):
    """A step is done: out of its block by this way."""
    s.state, s.port, s.by, s.note, s.ended = "done", port, by, (note or s.note)[:4000], timezone.now()
    s.save()
    walk(case, [(s.node, port)])


# ─────────────────────────────── what people do ───────────────────────────────
def _mine(case, sid, user):
    s = case.steps.select_for_update(of=("self",)).filter(pk=sid, state="open").first()
    if s is None:
        raise FlowError("Somebody else did this already.")
    if not s.people.filter(pk=user.pk).exists():
        raise FlowError("This is not for you to decide.")
    return s


def node(case, s):
    return next((n for n in case.version.graph["nodes"] if n["id"] == s.node), None)


def decide(case_id, sid, user, what, note=""):
    """yes | no | back (ask the person for more) | done (a task)"""
    who, note = access.display_name(user), str(note or "").strip()[:4000]
    with _locked(case_id) as case:
        s = _mine(case, sid, user)
        n = node(case, s)
        c = n["cfg"]
        if s.kind == "task" and what == "done":
            if c.get("upload") and not any(d.get("step") == str(s.pk) for d in case.docs):
                raise FlowError("Add the document first.")
            event(case, "done", f"{who} finished “{s.title}”" + (f": {note}" if note else ""), s.node, who)
            leave(case, s, "out", user, note)
            return case
        if s.kind != "approve" or what not in ("yes", "no", "back"):
            raise FlowError("That is not possible here.")
        if what in ("no", "back") and len(note) < 3:
            raise FlowError("Write a short reason, so the person understands it.")
        if what == "back":
            if not c.get("back"):
                raise FlowError("This step cannot be sent back.")
            s.state, s.port, s.by, s.note, s.ended = "done", "back", user, note, timezone.now()
            s.save()
            f = Step.objects.create(case=case, node=s.node, kind="fix", title="More information, please", note=note)
            if case.starter_id:
                f.people.set([case.starter])
            event(case, "back", f"{who} asks for more: {note}", s.node, who)
            tell_starter(case, f"One question about: {case.title}", note)
            case.save()
            return case
        s.votes = {**s.votes, str(user.pk): {"d": what, "note": note, "at": timezone.now().isoformat(), "name": who}}
        s.save(update_fields=["votes", "updated"])
        event(case, what, f"{who} {'approved' if what == 'yes' else 'rejected'} “{s.title}”" + (f": {note}" if note else ""), s.node, who)
        here = {str(p) for p in s.people.values_list("pk", flat=True)} | set(s.votes)
        yes, no = sum(v["d"] == "yes" for v in s.votes.values()), sum(v["d"] == "no" for v in s.votes.values())
        mode, port = c.get("mode", "any"), ""
        if mode == "any":
            port = what
        elif mode == "all":
            port = "no" if no else "yes" if yes == len(here) else ""
        else:
            port = "yes" if yes * 2 > len(here) else "no" if no * 2 >= len(here) else ""
        if port:
            if port == "no":
                case.result = note[:400]                 # {reason} in the texts that follow
            leave(case, s, port, user, note)
        else:
            s.people.remove(user)
            case.save()
        return case


def answer(case_id, sid, data, who, user=None):
    """The person who asked gives what was missing; the block it came from asks again."""
    with _locked(case_id) as case:
        s = case.steps.select_for_update(of=("self",)).filter(pk=sid, state="open", kind="fix").first()
        if s is None or (user is not None and case.starter_id != user.pk):
            raise FlowError("There is nothing to answer here.")
        note = str(data.pop("_note", "") or "").strip()[:2000]
        by = names(case)
        new = {k: v for k, v in data.items() if case.data.get(k) != v}
        case.data = {**case.data, **new}
        s.state, s.port, s.by, s.ended = "done", "out", user, timezone.now()
        s.note = (s.note + "\n→ " + note)[:4000] if note else s.note
        s.save()
        event(case, "answer", f"{who} answered" + (f": {note}" if note else "") + (f" (changed: {', '.join(by.get(k, k) for k in new)})" if new else ""), s.node, who)
        ask(case, node(case, s))
        case.save()
        return case


def pass_on(case_id, sid, user, to, force=False):
    """Give a step to somebody else: the person themselves, or who runs the workflow."""
    with _locked(case_id) as case:
        s = case.steps.filter(pk=sid, state="open", kind__in=("approve", "task")).first() if force else _mine(case, sid, user)
        if s is None or s.kind not in ("approve", "task"):
            raise FlowError("This cannot be given to somebody else.")
        if not access.can_use(to):
            raise FlowError("That person cannot use the file server.")
        if s.kind == "approve" and to.pk == case.starter_id and not node(case, s)["cfg"].get("own"):
            raise FlowError("Nobody decides about their own request.")
        if str(to.pk) in s.votes:
            raise FlowError("That person has decided already.")
        if force:
            s.people.set([to])
        else:
            s.people.remove(user)
            s.people.add(to)
        s.late, s.told, s.due = False, None, due_at(node(case, s)["cfg"].get("hours"), case.flow.weekdays)
        s.save()
        event(case, "pass", f"{access.display_name(user)} gave “{s.title}” to {access.display_name(to)}", s.node, access.display_name(user))
        tell_later(case, to, f"For you now: {case.title}", f"{access.display_name(user)} gave you “{s.title}”.")
        return case


def withdraw(case_id, user, why=""):
    with _locked(case_id) as case:
        finish(case, "canceled", str(why or "").strip()[:400] or f"by {access.display_name(user)}", auto=False)
        case.save()
        return case


def again(case_id, user):
    """A case that is stuck: the block where it stopped once more."""
    with _locked(case_id) as case:
        if case.status != "stuck":
            raise FlowError("It is not stuck.")
        last = case.events.filter(kind="stuck").last()
        n = next((x for x in case.version.graph["nodes"] if x["id"] == (last.node if last else "")), graph.start_of(case.version.graph))
        case.status, case.result = "running", ""
        event(case, "again", f"{access.display_name(user)} set it going again.", n["id"], access.display_name(user))
        if n["kind"] == "start":
            walk(case, [(n["id"], "out")])
        else:
            way = enter(case, n, "")
            walk(case, [(n["id"], way)] if way else [])
        return case


# ─────────────────────────────── EasySign and the AI come back ───────────────────────────────
def signed(env):
    """EasySign: completed, declined or withdrawn. Safe to call twice."""
    for s in Step.objects.filter(envelope=env, state="open").values_list("pk", "case_id"):
        try:
            with _locked(s[1]) as case:
                st = case.steps.select_for_update(of=("self",)).filter(pk=s[0], state="open").first()
                if st is None:
                    continue
                env.refresh_from_db()
                if env.status == "completed":
                    if env.final_file_id and not any(d["id"] == str(env.final_file_id) for d in case.docs):
                        case.docs = case.docs + [{"id": str(env.final_file_id), "name": env.final_file.name, "by": "EasySign", "at": timezone.now().isoformat(), "what": f"Signed: {st.title}"}]
                    last = env.signers.filter(status="signed").order_by("-signed_at").first()
                    event(case, "signed", f"{st.title}: signed by {', '.join(env.signers.values_list('name', flat=True))} ({env.ref})", st.node)
                    leave(case, st, "yes", last.user if last else None)
                elif env.status in ("declined", "voided") or (env.expires_at and env.expires_at < timezone.now()):
                    d = env.signers.filter(status="declined").first()
                    why = f"{d.name} declined to sign" + (f": {d.decline_reason}" if d.decline_reason else "") if d else "It was withdrawn" if env.status == "voided" else "The time to sign it has passed"
                    event(case, "declined", f"{st.title}: {why}", st.node, d.name if d else "")
                    case.result = why[:400]
                    leave(case, st, "no", d.user if d else None, why)
        except FlowError:
            continue


def looked(sid, port, text):
    s = Step.objects.filter(pk=sid).only("case_id").first()
    if s is None:
        return
    try:
        with _locked(s.case_id) as case:
            st = case.steps.select_for_update(of=("self",)).filter(pk=sid, state="open").first()
            if st:
                event(case, "ai", f"{st.title}: {text}", st.node, "Easy")
                leave(case, st, port, None, text)
    except FlowError:
        pass


# ─────────────────────────────── the clock ───────────────────────────────
def tick(now=None):
    """Every minute: what is over its time, who has to be reminded, what waited long enough."""
    now = now or timezone.now()
    if not parts.on("flows"):
        return 0
    n = 0
    due = Step.objects.filter(state="open", case__status__in=("running", "stuck"), due__lte=now).exclude(late=True, told__gt=now - datetime.timedelta(hours=24))
    for sid, cid in list(due.values_list("pk", "case_id")[:300]):
        try:
            with _locked(cid) as case:
                s = case.steps.select_for_update(of=("self",)).filter(pk=sid, state="open").first()
                if s:
                    n += 1
                    late(case, s, now)
        except FlowError:
            continue
        except Exception:                                # noqa: BLE001 — one case never stops the others
            log.exception("flows: step %s", sid)
    soon = Step.objects.filter(state="open", case__status="running", kind__in=("approve", "task"), told=None, late=False, due__gt=now, due__lte=now + datetime.timedelta(hours=4), created__lte=now - datetime.timedelta(hours=4))
    for s in soon.select_related("case", "case__flow")[:200]:
        Step.objects.filter(pk=s.pk).update(told=now)
        for u in s.people.all():
            tell(u, f"Due soon: {s.case.title}", f"“{s.title}” is due at {timezone.localtime(s.due):%H:%M}.", s.case.base + url(s.case))
    from .paper import send_to_sign
    from .tasks import look
    for s in Step.objects.filter(state="open", case__status="running", kind="sign").select_related("envelope")[:300]:
        if s.envelope_id is None:
            if s.tries < 5 and s.created < now - datetime.timedelta(minutes=1):
                send_to_sign(str(s.pk))
        elif s.envelope.status != "sent" or (s.envelope.expires_at and s.envelope.expires_at < now):
            signed(s.envelope)
    for s in Step.objects.filter(state="open", case__status="running", kind="ai", updated__lt=now - datetime.timedelta(minutes=12))[:50]:
        if s.tries < 2:
            Step.objects.filter(pk=s.pk).update(tries=F("tries") + 1, updated=now)
            look.delay(str(s.pk))
        else:
            looked(s.pk, "doubt", "The AI did not answer, so a person should look.")
    return n


def late(case, s, now):
    if s.kind == "wait":
        event(case, "wait", f"{s.title}: the time is over", s.node)
        leave(case, s, "out")
        return
    n = node(case, s)
    c, first = n["cfg"], not s.late
    s.late, s.told = True, now
    s.save(update_fields=["late", "told", "updated"])
    if first and c["late"] in ("yes", "no"):
        w = "approved" if c["late"] == "yes" else "rejected"
        event(case, "late", f"{s.title}: nobody answered in time, so it was {w} automatically.", s.node)
        case.result = "" if c["late"] == "yes" else "Nobody answered in time."
        leave(case, s, c["late"], None, f"Nobody answered in time: {w} automatically.")
        return
    if first and c["late"] == "up" and s.kind in ("approve", "task"):
        found, lost, other = people.or_somebody(c["up"], case, s.kind != "approve" or c.get("own"))
        new = [u for u in found if str(u.pk) not in s.votes]
        if new:
            s.people.add(*new)
            event(case, "late", f"{s.title}: late, so {', '.join(access.display_name(u) for u in new)} can do it too.", s.node)
    elif first:
        event(case, "late", f"{s.title}: the time is over. Reminded.", s.node)
    link = None
    if s.envelope_id:
        from apps.easysign import service
        for x in s.envelope.signers.filter(status__in=("sent", "viewed")):
            later(_quiet, service.invite, x)
        return
    for u in s.people.all():
        tell_later(case, u, f"Late: {case.title}", f"“{s.title}” waits for you.", link)
