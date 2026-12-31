"""Easy's hand on a plan of the Planner: tasks T1, T2 … and buckets B1, B2 …

A plan is no file; ``PlanFile`` lets it sit where files sit (mind.py, work.py, views.py). The changes are tried on a copy
in memory, as everywhere; ``write`` puts them into the plan in one go, and hands back what is needed to take them back."""
import datetime
import hashlib
import json
import re

from django.utils import timezone

from . import Cant, clip, row, words

HOW = """Changes you can make in this plan (T3 is a task, B2 a bucket, as you see them in front of each line). Today is {today}.
{{"op":"task","title":"Order the cables","bucket":"B1","due":"2027-01-15","people":["Lamin"],"labels":["Urgent"],"priority":"high","notes":"…","checklist":["Ask three shops"]}}  a new task; only the title is needed
{{"op":"change","at":["T3","T5"],"due":"2027-01-20"}}  also title, bucket, start, people, add_people, labels, add_labels, priority (low, normal, high, urgent), notes, repeat (daily, weekly, monthly, none), done (true or false), add_steps (["…"]) for the checklist; "days": 7 moves the dates by that many days; null empties a field
{{"op":"delete","at":["T4"]}}
{{"op":"bucket","name":"Waiting for the customer","after":"B2"}}   {{"op":"rename_bucket","at":"B1","to":"Ideas"}}
Use only people and labels that stand in the plan. Break big work into tasks of one day or less, with a date when one is known."""
PRI = ["low", "normal", "high", "urgent"]
KEEP = ("title", "notes", "bucket", "position", "priority", "labels", "assignees", "start", "due", "checklist", "files", "done", "done_at", "repeat")


class PlanFile:
    """What the rest of Easy wants to know about the thing that is open."""
    kind, size, folder, version_no = "plan", 0, None, 1

    def __init__(self, plan, user):
        self.plan, self.user = plan, user
        self.pk, self.name = f"plan-{plan.pk}", plan.name

    @property
    def blob(self):
        class Blob:
            sha256 = PlanHand(self.plan, self.user).sha()
            meta = {}
        return Blob

    def hand(self):
        return PlanHand(self.plan, self.user)


def open_plan(user, pid):
    """The plan, when this person sees it in the Planner; else None."""
    from django.http import Http404

    from apps.files import access
    from apps.office.planner import _plan
    if not access.can_use(user):
        return None
    try:
        return PlanFile(_plan(user, pid), user)
    except Http404:
        return None


class PlanHand:
    unit = "task"

    def __init__(self, plan, user):
        from apps.office.planner import plan_json
        self.plan, self.user = plan, user
        d = plan_json(plan, user)
        self.labels, self.people = d["labels"], d["members"]
        order = {b["id"]: i for i, b in enumerate(d["buckets"])}
        self.buckets = [{**b, "new": False} for b in d["buckets"]]
        self.tasks = [{**{k: t[k] for k in KEEP}, "id": t["id"], "files": [f["id"] for f in t["files"]]} for t in sorted(d["tasks"], key=lambda t: (order.get(t["bucket"], 99), t["position"]))]
        self.was = json.loads(json.dumps({"tasks": self.tasks, "buckets": self.buckets}))
        self.gone, self.n = [], 0

    @property
    def HOW(self):
        return HOW.format(today=timezone.localdate().strftime("%Y-%m-%d, a %A"))

    def sha(self):
        return hashlib.sha256(json.dumps([self.was["tasks"], [(b["id"], b["name"], b["done"], b["position"]) for b in self.was["buckets"]]], sort_keys=True).encode()).hexdigest()

    # -- names
    def _t(self, ref):
        m = re.fullmatch(r"\s*[Tt]?(\d+)\s*", str(ref or ""))
        i = int(m[1]) - 1 if m else -1
        if not 0 <= i < len(self.tasks) or self.tasks[i] is None:
            raise Cant(f"There is no task “{clip(ref, 30)}”.")
        return self.tasks[i]

    def _ts(self, ref):
        out = []
        for x in ref if isinstance(ref, list) else re.split(r"\s*,\s*", str(ref or "")):
            m = re.fullmatch(r"\s*[Tt](\d+)\s*[-–]\s*[Tt]?(\d+)\s*", str(x))
            for t in ([self._t(n) for n in range(int(m[1]), min(int(m[2]), len(self.tasks)) + 1) if self.tasks[n - 1]] if m else [self._t(x)]):
                if t not in out:
                    out.append(t)
        if not out:
            raise Cant("Which task is not clear.")
        return out

    def name(self, t):
        return next((f"T{i + 1}" for i, x in enumerate(self.tasks) if x is t), "new")

    def _b(self, ref):
        s = str(ref or "").strip()
        m = re.fullmatch(r"[Bb](\d+)", s)
        if m and 0 < int(m[1]) <= len(self.buckets):
            return self.buckets[int(m[1]) - 1]
        b = next((b for b in self.buckets if b["name"].strip().lower() == s.lower()), None)
        if b is None:
            raise Cant(f"There is no bucket “{clip(s, 40)}”.")
        return b

    def _who(self, names):
        out = []
        for n in names if isinstance(names, list) else [names]:
            s = str(n or "").strip().lower().lstrip("@")
            hit = [p for p in self.people if s and (p["name"].lower() == s or p["username"].lower() == s)] or [p for p in self.people if s and s in p["name"].lower().split()] or [p for p in self.people if s and p["name"].lower().startswith(s)]
            if len(hit) != 1:
                raise Cant(f"“{clip(n, 40)}” is {'not in this plan' if not hit else 'the name of several people here'}.")
            out.append(hit[0]["id"])
        return list(dict.fromkeys(out))

    def _labels(self, names):
        out = []
        for n in names if isinstance(names, list) else [names]:
            x = next((lb["id"] for lb in self.labels if str(n).strip().lower() in (lb["name"].lower(), str(lb["id"]).lower())), None)
            if x is None:
                raise Cant(f"There is no label “{clip(n, 40)}”. There are: {', '.join(lb['name'] for lb in self.labels)}.")
            out.append(x)
        return list(dict.fromkeys(out))

    @staticmethod
    def _day(v):
        if v in (None, "", "none"):
            return ""
        try:
            return datetime.date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError:
            raise Cant(f"“{clip(v, 30)}” is not a day like 2027-01-31.") from None

    # -- the work
    def run(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a plan.")
        return fn(op)

    def _fill(self, t, op):
        """Put the fields of ``op`` into a task. → [(what, before, after)]"""
        new = {}
        if op.get("title") not in (None, ""):
            new["title"] = words(op["title"], 200).strip().replace("\n", " ")
        if "notes" in op:
            new["notes"] = words(op["notes"], 20000)
        if "bucket" in op:
            b = self._b(op["bucket"])
            new["bucket"] = b["id"]
            if "done" not in op and b["done"] != t["done"]:
                new["done"] = b["done"]
        for k in ("start", "due"):
            if k in op:
                new[k] = self._day(op[k])
        if op.get("days"):
            try:
                n = datetime.timedelta(days=max(-3650, min(3650, int(op["days"]))))
            except (TypeError, ValueError):
                raise Cant("By how many days is a number.") from None
            if not t["due"] and not t["start"]:
                raise Cant(f"“{clip(t['title'], 60)}” has no date to move.")
            for k in ("start", "due"):
                if t[k]:
                    new[k] = (datetime.date.fromisoformat(t[k]) + n).isoformat()
        for k, add, fn in (("people", "add_people", self._who), ("labels", "add_labels", self._labels)):
            f = "assignees" if k == "people" else "labels"
            if k in op:
                new[f] = fn(op[k]) if op[k] else []
            if op.get(add):
                new[f] = list(dict.fromkeys(new.get(f, t[f]) + fn(op[add])))
        if "priority" in op:
            p = str(op["priority"]).strip().lower()
            if p not in PRI and p not in ("0", "1", "2", "3"):
                raise Cant("The priority is low, normal, high or urgent.")
            new["priority"] = PRI.index(p) if p in PRI else int(p)
        if "repeat" in op:
            r = str(op["repeat"] or "").lower()
            new["repeat"] = r if r in ("daily", "weekly", "monthly") else ""
        steps = op.get("checklist")
        if isinstance(steps, list):
            new["checklist"] = [{"t": words(x.get("t") if isinstance(x, dict) else x, 300).strip(), "done": bool(x.get("done")) if isinstance(x, dict) else False} for x in steps[:60]]
        if isinstance(op.get("add_steps"), list):
            new["checklist"] = (new.get("checklist", t["checklist"]) + [{"t": words(x, 300).strip(), "done": False} for x in op["add_steps"]])[:60]
        if "done" in op and op["done"] is not None:
            new["done"] = bool(op["done"])
        a, b = new.get("start", t["start"]), new.get("due", t["due"])
        if a and b and a > b:
            raise Cant(f"“{clip(new.get('title', t['title']), 60)}” would end before it begins.")
        out = []
        for k, v in new.items():
            if v != t[k]:
                out.append((k, self._say(k, t[k]), self._say(k, v)))
                t[k] = v
        return out

    def _say(self, k, v):
        if k == "bucket":
            return next((b["name"] for b in self.buckets if b["id"] == v), "")
        if k == "assignees":
            return ", ".join(p["name"] for p in self.people if p["id"] in v) or ("nobody" if v == [] else "")
        if k == "labels":
            return ", ".join(lb["name"] for lb in self.labels if lb["id"] in v) or "no label"
        if k == "priority":
            return PRI[v]
        if k == "done":
            return "done" if v else "not done"
        if k == "checklist":
            return "; ".join(("☑ " if c.get("done") else "☐ ") + c["t"] for c in v)
        if k in ("start", "due"):
            return v or "no date"
        return str(v)

    def do_task(self, op):
        if not str(op.get("title") or "").strip():
            raise Cant("The new task has no title.")
        if sum(1 for t in self.tasks if t) >= 2000:
            raise Cant("This plan is full.")
        b = self._b(op["bucket"]) if op.get("bucket") else next((b for b in self.buckets if not b["done"]), self.buckets[0] if self.buckets else None)
        self.n += 1
        t = {"id": f"new-{self.n}", "title": "", "notes": "", "bucket": b["id"] if b else "", "position": 1e6 + self.n, "priority": 1, "labels": [], "assignees": [], "start": "", "due": "", "checklist": [], "files": [], "done": bool(b and b["done"]), "done_at": "", "repeat": ""}
        said = self._fill(t, {k: v for k, v in op.items() if k != "bucket" and v not in (None, "")})
        self.tasks.append(t)
        more = ", ".join(f"{a}" for k, _b, a in said if k in ("due", "assignees", "labels", "priority", "start"))
        return {"say": f"New task in “{b['name'] if b else ''}”", "rows": [row(self.name(t), "", t["title"] + (f" ({more})" if more else "") + (f"\n{self._say('checklist', t['checklist'])}" if t["checklist"] else ""))], "more": 0}

    def do_change(self, op):
        ts, rows = self._ts(op.get("at")), []
        names = {"assignees": "people"}
        for t in ts:
            for k, a, b in self._fill(t, op):
                rows.append(row(self.name(t), a if k in ("title", "notes") else f"{t['title']}: {names.get(k, k)} {a}", b if k in ("title", "notes") else f"{t['title']}: {names.get(k, k)} {b}"))
        if not rows:
            raise Cant("It is already like that.")
        return {"say": f"Change {'“' + clip(ts[0]['title'], 50) + '”' if len(ts) == 1 else str(len(ts)) + ' tasks'}", "rows": rows[:200], "more": max(0, len(rows) - 200)}

    def do_delete(self, op):
        ts = self._ts(op.get("at"))
        rows = [row(self.name(t), t["title"], "(taken out)") for t in ts]
        for t in ts:
            i = next(i for i, x in enumerate(self.tasks) if x is t)
            self.tasks[i] = None
            self.gone.append(t["id"])
        return {"say": f"Take out {len(ts)} task{'s' * (len(ts) != 1)}", "rows": rows, "more": 0}

    def do_bucket(self, op):
        name = words(op.get("name"), 80).strip().replace("\n", " ")
        if not name:
            raise Cant("The new bucket has no name.")
        if any(b["name"].lower() == name.lower() for b in self.buckets):
            raise Cant(f"There is a bucket “{clip(name, 60)}” already.")
        self.n += 1
        after = self._b(op["after"]) if op.get("after") else next((b for b in reversed(self.buckets) if not b["done"]), None)
        i = next((i for i, b in enumerate(self.buckets) if b is after), len(self.buckets) - 1)
        nxt = next((b["position"] for b in sorted(self.buckets, key=lambda b: b["position"]) if after and b["position"] > after["position"]), None)
        pos = 0 if after is None else (after["position"] + nxt) / 2 if nxt is not None else after["position"] + 1
        self.buckets.append({"id": f"new-b{self.n}", "name": name, "position": pos, "done": False, "new": True})      # at the end of the list: B1, B2 … keep their numbers
        return {"say": f"New bucket “{clip(name, 60)}”", "rows": [row(f"B{len(self.buckets)}", "", name + (f" (after {self.buckets[i]['name']})" if after else ""))], "more": 0}

    def do_rename_bucket(self, op):
        b, name = self._b(op.get("at")), words(op.get("to"), 80).strip().replace("\n", " ")
        if not name or name == b["name"]:
            raise Cant("The new name is missing.")
        old, b["name"] = b["name"], name
        return {"say": f"Rename the bucket “{clip(old, 60)}”", "rows": [row("bucket", old, name)], "more": 0}

    # -- into the plan
    def write(self):
        """→ what ``back`` needs"""
        from apps.office.models import Bucket, Task
        from apps.office.planner import _apply
        ids, made, before = {}, {"tasks": [], "buckets": []}, {t["id"]: t for t in self.was["tasks"]}
        olds = {b["id"]: b for b in self.was["buckets"]}
        for b in self.buckets:
            if b["new"]:
                x = Bucket.objects.create(plan=self.plan, name=b["name"], position=b["position"], done=b["done"])
                ids[b["id"]] = str(x.pk)
                made["buckets"].append(str(x.pk))
            elif b["name"] != olds[b["id"]]["name"]:
                Bucket.objects.filter(pk=b["id"], plan=self.plan).update(name=b["name"], updated=timezone.now())
        last = Task.objects.filter(plan=self.plan).order_by("-position").values_list("position", flat=True).first() or 0
        for t in self.tasks:
            if t is None or before.get(t["id"]) == t:
                continue
            d = {k: t[k] for k in ("title", "notes", "priority", "labels", "start", "due", "checklist", "repeat", "assignees")}
            d["bucket"] = ids.get(t["bucket"], t["bucket"])
            old = before.get(t["id"])
            if old is None:
                last += 1
                x = Task(plan=self.plan, created_by=self.user, position=last, title=t["title"])
                d["done"] = t["done"]
            else:
                x = Task.objects.select_for_update(of=("self",)).filter(pk=t["id"], plan=self.plan).first()
                if x is None:
                    raise Cant("One of these tasks was taken out meanwhile. Ask me again.")
                d = {k: v for k, v in d.items() if k == "bucket" and t["bucket"] != old["bucket"] or k != "bucket" and v != old[k]}
                if t["done"] != old["done"]:
                    d["done"] = t["done"]
            people = _apply(x, d, self.user)
            x.save()
            if people is not None:
                x.assignees.set(people)
            if old is None:
                made["tasks"].append(str(x.pk))
        gone = [g for g in self.gone if g in before]
        comments = self._comments(gone)
        Task.objects.filter(pk__in=gone, plan=self.plan).delete()
        changed = [before[t["id"]] for t in self.tasks if t and t["id"] in before and before[t["id"]] != t]
        return {"made": made, "tasks": changed, "gone": [{**before[g], "comments": comments.get(g, [])} for g in gone], "buckets": [olds[b["id"]] for b in self.buckets if not b["new"] and b["name"] != olds[b["id"]]["name"]]}

    @staticmethod
    def _comments(gone):
        from apps.office.models import TaskComment
        out = {}
        for c in TaskComment.objects.filter(task_id__in=gone).order_by("created"):
            out.setdefault(str(c.task_id), []).append([c.user_id, c.text])
        return out

    def back(self, d):
        from apps.office.models import Bucket, Task, TaskComment
        for b in d["buckets"]:
            Bucket.objects.filter(pk=b["id"], plan=self.plan).update(name=b["name"], updated=timezone.now())
        Task.objects.filter(pk__in=d["made"]["tasks"], plan=self.plan).delete()
        there = {str(pk) for pk in self.plan.buckets.values_list("pk", flat=True)}
        for t in d["tasks"] + d["gone"]:
            x = Task.objects.filter(pk=t["id"], plan=self.plan).first() or Task(pk=t["id"], plan=self.plan, created_by=self.user)
            for k in ("title", "notes", "position", "priority", "labels", "checklist", "files", "repeat"):
                setattr(x, k, t[k])
            x.start, x.due = (datetime.date.fromisoformat(t[k]) if t[k] else None for k in ("start", "due"))
            x.done_at = datetime.datetime.fromisoformat(t["done_at"]) if t["done_at"] else None
            x.bucket_id = t["bucket"] if t["bucket"] in there else None
            x.save()
            x.assignees.set(t["assignees"])
            for u, text in t.get("comments", []):
                TaskComment.objects.create(task=x, user_id=u, text=text)
        for b in Bucket.objects.filter(pk__in=d["made"]["buckets"], plan=self.plan):
            if not b.tasks.exists():                                 # somebody may have put a task into it
                b.delete()

    # -- reading
    def _line(self, i, t):
        x = [f"T{i + 1} | {t['title']}", self._say("priority", t["priority"]) if t["priority"] != 1 else "", f"due {t['due']}" if t["due"] else "", f"from {t['start']}" if t["start"] else "", self._say("assignees", t["assignees"]) if t["assignees"] else "nobody",
             self._say("labels", t["labels"]) if t["labels"] else "", "done" if t["done"] else "", f"steps: {self._say('checklist', t['checklist'])}" if t["checklist"] else "", f"notes: {clip(t['notes'], 300)}" if t["notes"] else "", f"repeats {t['repeat']}" if t["repeat"] else ""]
        return " · ".join(y for y in x if y)

    def parts(self, step=25):
        out = []
        for n, b in enumerate(self.buckets):
            mine = [(i, t) for i, t in enumerate(self.tasks) if t and t["bucket"] == b["id"]]
            for k in range(0, max(1, len(mine)), step):
                bit = mine[k:k + step]
                out.append((f"B{n + 1}", f"B{n + 1} {b['name']}{' (done)' if b['done'] else ''}:\n" + ("\n".join(self._line(i, t) for i, t in bit) or "(empty)")))
        lost = [(i, t) for i, t in enumerate(self.tasks) if t and not any(b["id"] == t["bucket"] for b in self.buckets)]
        if lost:
            out.append(("no bucket", "Without a bucket:\n" + "\n".join(self._line(i, t) for i, t in lost)))
        return out

    def outline(self):
        ts, today = [t for t in self.tasks if t], timezone.localdate().isoformat()
        late = [t for t in ts if not t["done"] and t["due"] and t["due"] < today]
        return (f"A plan with {len(ts)} tasks, {sum(1 for t in ts if t['done'])} done, {len(late)} late. Today is {today}.\nBuckets: " + ", ".join(f"B{i + 1} {b['name']}" for i, b in enumerate(self.buckets)) +
                "\nPeople: " + (", ".join(p["name"] for p in self.people) or "nobody") + "\nLabels: " + ", ".join(lb["name"] for lb in self.labels))

    def pieces(self):
        return [(f"T{i + 1}", t["title"]) for i, t in enumerate(self.tasks) if t]

    def rewrite(self, ref, new):
        return {"op": "change", "at": [ref], "title": new}

    def look_at(self, ref):
        s = str(ref).strip()
        if re.match(r"[Bb]\d", s):
            b = self._b(s)
            return "\n".join(t for r, t in self.parts(500) if r == f"B{self.buckets.index(b) + 1}")
        return "\n".join(self._line(int(self.name(t)[1:]) - 1, t) for t in self._ts(s))
