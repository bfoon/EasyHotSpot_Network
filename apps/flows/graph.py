"""The drawing: blocks, their ways out, and what makes a drawing good. Nothing in here touches the database.

    {"nodes": [{"id", "kind", "title", "x", "y", "cfg"}], "edges": [{"a": block, "p": way out, "b": block}]}

Several lines from one way out go on at the same time; a "join" waits until all of them are there."""
import datetime
import re

KINDS = {
    "start": ("Start", "bi-play-circle"), "approve": ("Approval", "bi-person-check"), "task": ("Task", "bi-clipboard-check"), "sign": ("Signature", "bi-pen"),
    "check": ("Rule", "bi-signpost-split"), "ai": ("Easy looks", "bi-stars"), "warn": ("Warning", "bi-exclamation-triangle"), "tell": ("Message", "bi-megaphone"),
    "wait": ("Wait", "bi-hourglass-split"), "keep": ("Keep the record", "bi-archive"), "join": ("Wait for all", "bi-sign-merge-right"), "end": ("End", "bi-flag"),
}
WAYS = {"start": [("out", "")], "approve": [("yes", "Approved"), ("no", "Rejected")], "task": [("out", "Done")], "sign": [("yes", "Signed"), ("no", "Declined")],
        "ai": [("ok", "Fits"), ("doubt", "Not sure"), ("no", "Against it")], "warn": [("out", "")], "tell": [("out", "")], "wait": [("out", "")], "keep": [("out", "")], "join": [("out", "")], "end": []}
PEOPLE = ("approve", "task", "sign", "tell")
OPS = {"eq": "is", "neq": "is not", "gt": "is more than", "gte": "is at least", "lt": "is less than", "lte": "is at most", "has": "contains", "answered": "is filled in", "empty": "is empty",
       "within": "is less than … days from today", "beyond": "is more than … days from today"}
RESULTS = ("approved", "rejected", "done")
EXTRA = {"_times30": "Requests of this person in 30 days", "_warnings": "Number of warnings", "_weekday": "Day of the week it came in"}
MOST = 80
W, H, GX, GY = 236, 92, 56, 72


def ways(n):
    if n["kind"] == "check":
        return [(b["id"], b.get("label") or "If") for b in n["cfg"].get("branches", [])] + [("else", "Otherwise")]
    return WAYS[n["kind"]]


def wide(n):
    """How wide a block is on the page (static/flows/core.js says the same)."""
    return max(W, 104 * len(ways(n)))


def _s(v, n):
    return str(v if v is not None else "").strip()[:n]


def _num(v, lo, hi, d=0):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return d


def whos(v):
    """Who it goes to: u:12 (a person), seat:<id>, starter, boss (of the starter), owner"""
    out = []
    for w in v if isinstance(v, list) else []:
        w = _s(w, 60)
        if re.fullmatch(r"u:\d{1,9}|seat:[0-9a-f-]{36}|starter|boss|owner", w) and w not in out:
            out.append(w)
    return out[:20]


def _cfg(kind, c):
    c = c if isinstance(c, dict) else {}
    o = {}
    if kind in PEOPLE:
        o["who"] = whos(c.get("who"))
    if kind in ("approve", "task", "sign"):
        o["say"] = _s(c.get("say"), 1500)
        o["hours"] = int(_num(c.get("hours"), 0, 8760))
        o["late"] = c.get("late") if c.get("late") in ("remind", "up", "yes", "no") else "remind"
        if o["late"] in ("yes", "no") and kind != "approve":
            o["late"] = "remind"
        o["up"] = whos(c.get("up"))
    if kind == "approve":
        o["mode"] = c.get("mode") if c.get("mode") in ("any", "all", "most") else "any"
        o["own"] = bool(c.get("own"))
        o["back"] = bool(c.get("back", True))
    if kind == "task":
        o["upload"] = bool(c.get("upload"))
    if kind == "sign":
        o["doc"] = c.get("doc") if c.get("doc") in ("request", "field", "file") else "request"
        o["field"], o["file"], o["name"] = _s(c.get("field"), 20), _s(c.get("file"), 36), _s(c.get("name"), 200)
        o["order"] = "sequence" if c.get("order") == "sequence" else "any"
        boxes = []
        for b in (c.get("boxes") if isinstance(c.get("boxes"), list) else [])[:60]:
            if isinstance(b, dict) and b.get("kind") in ("signature", "initials", "date", "name", "data"):
                x, y = _num(b.get("x"), 0, .98), _num(b.get("y"), 0, .99)
                boxes.append({"kind": b["kind"], "who": _s(b.get("who"), 60), "f": _s(b.get("f"), 20), "page": int(_num(b.get("page"), 1, 500, 1)), "x": round(x, 4), "y": round(y, 4),
                              "w": round(_num(b.get("w"), .02, 1 - x, .2), 4), "h": round(_num(b.get("h"), .008, 1 - y, .05), 4)})
        o["boxes"] = boxes
    if kind == "check":
        bs = []
        for i, b in enumerate((c.get("branches") if isinstance(c.get("branches"), list) else [])[:8]):
            if not isinstance(b, dict):
                continue
            conds = [{"f": _s(x.get("f"), 60), "op": x["op"], "v": x["v"] if isinstance(x.get("v"), (int, float)) and not isinstance(x.get("v"), bool) else _s(x.get("v"), 200)}
                     for x in (b.get("if") if isinstance(b.get("if"), list) else [])[:8] if isinstance(x, dict) and x.get("op") in OPS and x.get("f")]
            bid = _s(b.get("id"), 6) if re.fullmatch(r"b\w{1,5}", _s(b.get("id"), 6)) else f"b{i + 1}"
            while bid in {z["id"] for z in bs}:
                bid = f"b{int(re.sub(r'[^0-9]', '', bid) or 0) + 10}"
            bs.append({"id": bid, "label": _s(b.get("label"), 60), "match": "any" if b.get("match") == "any" else "all", "if": conds})
        o["branches"] = bs
    if kind == "ai":
        o["ask"] = _s(c.get("ask"), 2000)
        o["docs"] = bool(c.get("docs", True))
    if kind in ("warn", "tell"):
        o["text"] = _s(c.get("text"), 1500)
    if kind == "warn":
        o["level"] = "red" if c.get("level") == "red" else "amber"
    if kind == "wait":
        o["hours"], o["until"] = int(_num(c.get("hours"), 0, 8760)), _s(c.get("until"), 20)
    if kind == "keep":
        o["folder"], o["name"] = _s(c.get("folder"), 36), _s(c.get("name"), 200)
    if kind == "end":
        o["result"], o["text"] = c.get("result") if c.get("result") in RESULTS else "done", _s(c.get("text"), 400)
    if kind == "start":
        o["name"], o["inside"] = _s(c.get("name"), 160), bool(c.get("inside", True))
    if c.get("rule"):
        o["rule"] = [_s(r, 12) for r in c["rule"][:10]] if isinstance(c["rule"], list) else [_s(c["rule"], 12)]
    return o


def clean(g):
    """What a page or a model sent → a drawing that holds. Whatever is unknown is left out."""
    g = g if isinstance(g, dict) else {}
    nodes, ids = [], set()
    for n in (g.get("nodes") if isinstance(g.get("nodes"), list) else [])[:MOST]:
        if not isinstance(n, dict) or n.get("kind") not in KINDS:
            continue
        i = _s(n.get("id"), 20)
        if not re.fullmatch(r"[A-Za-z0-9_]{1,20}", i) or i in ids or (n["kind"] == "start" and any(x["kind"] == "start" for x in nodes)):
            continue
        ids.add(i)
        nodes.append({"id": i, "kind": n["kind"], "title": _s(n.get("title"), 120) or KINDS[n["kind"]][0], "x": round(_num(n.get("x"), -20000, 20000)), "y": round(_num(n.get("y"), -20000, 20000)), "cfg": _cfg(n["kind"], n.get("cfg"))})
    if not any(n["kind"] == "start" for n in nodes):
        i = next(f"s{k}" for k in range(99) if f"s{k}" not in ids)
        nodes.insert(0, {"id": i, "kind": "start", "title": "Start", "x": 0, "y": 0, "cfg": _cfg("start", {})})
        ids.add(i)
    by, edges, seen = {n["id"]: n for n in nodes}, [], set()
    for e in (g.get("edges") if isinstance(g.get("edges"), list) else [])[:400]:
        if not isinstance(e, dict):
            continue
        a, p, b = _s(e.get("a"), 20), _s(e.get("p"), 12), _s(e.get("b"), 20)
        if a in by and b in by and a != b and by[b]["kind"] != "start" and p in {w[0] for w in ways(by[a])} and (a, p, b) not in seen:
            seen.add((a, p, b))
            edges.append({"a": a, "p": p, "b": b})
    return {"nodes": nodes, "edges": edges}


def index(g):
    return {n["id"]: n for n in g["nodes"]}


def nexts(g, a, p=None):
    return [e["b"] for e in g["edges"] if e["a"] == a and (p is None or e["p"] == p)]


def start_of(g):
    return next(n for n in g["nodes"] if n["kind"] == "start")


def reach(g, a):
    out, todo = set(), [a]
    while todo:
        x = todo.pop()
        if x not in out:
            out.add(x)
            todo += nexts(g, x)
    return out


# ─────────────────────────────── the rules ───────────────────────────────
def value(f, data, extra=None, today=None):
    if f in EXTRA:
        return (extra or {}).get(f)
    m = re.fullmatch(r"days:(\w+):(\w+)", f)
    if m:                                                # whole days from one date to another, both counted
        a, b = _date(data.get(m[1])), _date(data.get(m[2]))
        return (b - a).days + 1 if a and b else None
    return data.get(f)


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _float(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(re.sub(r"[,\s]", "", str(v)))
    except ValueError:
        return None


def holds(c, data, extra=None, today=None):
    """One condition. What cannot be compared does not hold."""
    a, op, v = value(c["f"], data, extra), c["op"], c.get("v")
    none = a in (None, "", [], {}, False)
    if op == "answered":
        return not none
    if op == "empty":
        return none
    if none and op != "neq":
        return False
    if op in ("within", "beyond"):
        d, n = _date(a), _float(v)
        if d is None or n is None:
            return False
        away = (d - (today or datetime.date.today())).days
        return away < n if op == "within" else away > n
    if op in ("gt", "gte", "lt", "lte"):
        x, y = _float(a), _float(v)
        if x is None or y is None:
            x, y = _date(a), _date(v)
        if x is None or y is None:
            return False
        return {"gt": x > y, "gte": x >= y, "lt": x < y, "lte": x <= y}[op]
    t = str(v).strip().lower()
    if isinstance(a, list):
        have = [str(z.get("name") if isinstance(z, dict) else z).strip().lower() for z in a]
        return t in have if op in ("eq", "has") else t not in have
    if op == "has":
        return t in str(a).lower()
    x, y = _float(a), _float(v)
    same = x == y if x is not None and y is not None else str(a).strip().lower() == t
    return same if op == "eq" else not same


def branch(n, data, extra=None, today=None):
    """The way out of a rule: the first one that holds."""
    for b in n["cfg"].get("branches", []):
        hits = [holds(c, data, extra, today) for c in b["if"]]
        if hits and (all(hits) if b["match"] == "all" else any(hits)):
            return b["id"]
    return "else"


def words(c, names):
    """A condition as a sentence."""
    f = c["f"]
    m = re.fullmatch(r"days:(\w+):(\w+)", f)
    left = f"days from “{names.get(m[1], m[1])}” to “{names.get(m[2], m[2])}”" if m else EXTRA.get(f) or f"“{names.get(f, f)}”"
    op = OPS[c["op"]]
    return f"{left} {op.replace('…', str(c.get('v')))}" if "…" in op else f"{left} {op}" + ("" if c["op"] in ("answered", "empty") else f" {c.get('v')}")


# ─────────────────────────────── is it good? ───────────────────────────────
def problems(g, fields, seats=None, form=True):
    """[{"node", "bad": it cannot be switched on, "text"}]. seats: {id: how many people sit there}"""
    out, by = [], index(g)
    ids = {q["id"] for q in fields}
    say = lambda n, bad, t: out.append({"node": n, "bad": bad, "text": t})   # noqa: E731
    s = start_of(g)
    if not form:
        say(s["id"], True, "There is no form yet. The form is how a request begins.")
    if not nexts(g, s["id"]):
        say(s["id"], True, "Nothing comes after the start.")
    live = reach(g, s["id"])
    if not any(by[i]["kind"] == "end" for i in live):
        say(s["id"], False, "No line leads to an end. A request then just finishes.")
    for n in g["nodes"]:
        i, k, c = n["id"], n["kind"], n["cfg"]
        if i not in live:
            say(i, False, f"“{n['title']}”: no line leads here, so it is never used.")
            continue
        for p, name in ways(n):
            if k != "start" and not nexts(g, i, p):
                say(i, k in ("approve", "check", "ai", "sign"), f"“{n['title']}”: where does it go after “{name or 'this'}”?")
        if k in PEOPLE:
            if not c["who"]:
                say(i, True, f"“{n['title']}”: who is it for?")
            for w in c["who"] + c.get("up", []):
                if w.startswith("seat:") and seats is not None:
                    if w[5:] not in seats:
                        say(i, True, f"“{n['title']}”: that seat does not exist any more.")
                    elif not seats[w[5:]]:
                        say(i, True, f"“{n['title']}”: nobody sits in that seat yet.")
            if c.get("late") == "up" and not c.get("up"):
                say(i, True, f"“{n['title']}”: who gets it when it is late?")
            if c.get("late") in ("up", "yes", "no") and not c.get("hours"):
                say(i, True, f"“{n['title']}”: it has no time limit, so it is never late.")
        if k == "check":
            if not c["branches"]:
                say(i, True, f"“{n['title']}”: this rule has no condition.")
            for b in c["branches"]:
                if not b["if"]:
                    say(i, True, f"“{n['title']}”: “{b['label'] or 'If'}” has no condition.")
                for x in b["if"]:
                    m = re.fullmatch(r"days:(\w+):(\w+)", x["f"])
                    if not (x["f"] in ids or x["f"] in EXTRA or (m and m[1] in ids and m[2] in ids)):
                        say(i, True, f"“{n['title']}”: it asks about “{x['f']}”, which is not in the form.")
        if k == "sign":
            if c["doc"] == "file" and not c["file"]:
                say(i, True, f"“{n['title']}”: which document is to be signed?")
            if c["doc"] == "field" and c["field"] not in ids:
                say(i, True, f"“{n['title']}”: which file of the form is to be signed?")
        if k in ("warn", "tell") and not c["text"]:
            say(i, True, f"“{n['title']}”: write what it says.")
        if k == "wait" and not c["hours"] and not c["until"]:
            say(i, True, f"“{n['title']}”: how long?")
        if k == "ai" and any(by[b]["kind"] == "end" and by[b]["cfg"]["result"] == "approved" for b in nexts(g, i, "ok")):
            say(i, False, f"“{n['title']}”: the AI alone approves here. Put a person after it for anything that matters.")
    out += [{"node": x, "bad": True, "text": f"“{by[x]['title']}” leads back to itself without a person in between: it would turn for ever."} for x in circles(g)]
    return out


def circles(g):
    """Blocks in a circle that nobody and nothing ever stops."""
    by, busy = index(g), {n["id"] for n in g["nodes"] if n["kind"] not in ("approve", "task", "sign", "wait", "end")}
    for i in busy:
        seen, todo = set(), [b for b in nexts(g, i) if b in busy]
        while todo:
            x = todo.pop()
            if x == i:
                return [by[i]["id"]]
            if x not in seen:
                seen.add(x)
                todo += [b for b in nexts(g, x) if b in busy]
    return []


# ─────────────────────────────── where everything stands ───────────────────────────────
def arrange(g):
    """Rows from top to bottom by the longest way from the start; in a row, each block as near as possible to where it comes from."""
    by, s = index(g), start_of(g)["id"]
    order, state = [], {}

    def visit(a):                                        # lines that lead back do not count
        stack = [(a, iter(nexts(g, a)))]
        state[a] = 1
        while stack:
            x, it = stack[-1]
            b = next((b for b in it if b not in state), None)
            if b is None:
                stack.pop()
                state[x] = 2
                order.append(x)
            else:
                state[b] = 1
                stack.append((b, iter(nexts(g, b))))
    for i in [s, *by]:
        if i not in state:
            visit(i)
    order.reverse()
    pos = {x: k for k, x in enumerate(order)}
    ahead = [(e["a"], e["b"]) for e in g["edges"] if pos[e["a"]] < pos[e["b"]]]
    row = {x: 0 for x in order}
    for x in order:
        for a, b in ahead:
            if a == x:
                row[b] = max(row[b], row[x] + 1)
    rows = {}
    for x in order:
        rows.setdefault(row[x], []).append(x)
    mid, step = {}, W + GX
    port = {}
    for n in g["nodes"]:
        ps = [p for p, _n in ways(n)]
        for e in g["edges"]:
            if e["a"] == n["id"]:
                port.setdefault((e["a"], e["b"]), (ps.index(e["p"]) + .5) / len(ps) - .5)
    for r in sorted(rows):
        want = {x: (lambda v: sum(v) / len(v) if v else 0)([mid[a] + port[(a, x)] * max(step, wide(by[a])) * .9 for a, b in ahead if b == x and a in mid]) for x in rows[r]}
        line = sorted(rows[r], key=lambda x: want[x])
        at = []
        for x in line:
            at.append(max(want[x], at[-1] + (wide(by[line[len(at) - 1]]) + wide(by[x])) / 2 + GX) if at else want[x])
        shift = sum(want[x] for x in line) / len(line) - sum(at) / len(at)
        for x, a in zip(line, at):
            mid[x] = a + shift
    for n in g["nodes"]:
        n["x"], n["y"] = round(mid[n["id"]] - wide(n) / 2), row[n["id"]] * (H + GY)
    return g
