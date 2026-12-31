"""My functions: formulas people build once (the Formula builder in Sheets) and then use by name, like =PROFIT(B2,C2).

A function is {"name", "args": [{"n", "h", "d"}], "f": "=price-cost", "h": what it does, "x": an example}. In ``f`` the
arguments stand by name. The person's functions are kept here (and shown to everybody on the box when they share them);
a spreadsheet carries a copy of those it uses (book["fns"]), so it shows the same results for whoever opens it.

``expand`` writes a call out in ordinary Excel words. That is how results are worked out (formula.js does the same in the
browser: change both together), and what an Excel download contains, because Excel does not know our names."""
import re

from django.http import Http404, JsonResponse

NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,30}$")
ARG = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,30}$")
CELL = re.compile(r"^[A-Za-z]{1,3}\d+$")
DEEP = 12
MOST = 80
LONG = 8000
REACH = re.compile(r"\b(WEBSERVICE|IMPORT\w+|HYPERLINK|DDE|CALL|EXEC|REGISTER)\s*\(", re.I)
TAKEN = {"TRUE", "FALSE", "N", "T", "IFERROR", "HLOOKUP", "FV", "PV", "NPER", "RATE", "NPV", "IRR", "LET", "LAMBDA", "SORT", "UNIQUE", "FILTER"}


class Bad(ValueError):
    pass


def built_in(name):
    from apps.beside.hands.formula import Calc
    n = name.replace(".", "_")
    return hasattr(Calc, "f_" + n) or hasattr(Calc, "z_" + n) or name in TAKEN


def _t(v, n):
    return re.sub(r"[\x00-\x1f]+", " ", str(v or "")).strip()[:n]


def clean(d):
    """One function as it may be kept, or Bad with the reason in plain words."""
    from apps.beside.hands.formula import Unknown, parse, tokens
    if not isinstance(d, dict):
        raise Bad("That is not a function.")
    name = re.sub(r"[\s-]+", "_", _t(d.get("name"), 40)).upper()
    if not NAME.match(name) or CELL.match(name):
        raise Bad("A name has letters, numbers and _ only, begins with a letter, and must not look like a cell (AB12).")
    if built_in(name):
        raise Bad(f"{name} is already a function of the spreadsheet. Choose another name.")
    args, seen = [], set()
    for a in d.get("args") if isinstance(d.get("args"), list) else []:
        n = re.sub(r"\s+", "_", _t(a.get("n") if isinstance(a, dict) else a, 31))
        if not ARG.match(n) or CELL.match(n) or n.upper() in ("TRUE", "FALSE") or n.lower() in seen:
            raise Bad(f"“{n or '?'}” cannot be the name of an input. Use a word like price, once.")
        seen.add(n.lower())
        one = {"n": n, "h": _t(a.get("h"), 120) if isinstance(a, dict) else ""}
        if isinstance(a, dict) and str(a.get("d") or "").strip() and re.fullmatch(r'-?\d+(\.\d+)?%?|"[^"]{0,80}"|TRUE|FALSE', str(a["d"]).strip(), re.I):
            one["d"] = str(a["d"]).strip()
        args.append(one)
    if len(args) > 12:
        raise Bad("A function has at most 12 inputs.")
    f = str(d.get("f") or "").strip()[:2000]
    f = f if f.startswith("=") else "=" + f
    if REACH.search(f):
        raise Bad("That formula reaches outside the file.")
    try:
        ts = tokens(f)
        parse(f)
    except Unknown as e:
        raise Bad(f"The formula is not complete: {e}.") from None
    if any(k in ("cell", "area", "cols", "rows") for k, _v in ts):
        raise Bad("The formula still points at cells. Give each of them a name, so the function works anywhere.")
    for k, v in ts:
        if k == "name" and v.upper() not in ("TRUE", "FALSE") and v.lower() not in seen:
            raise Bad(f"“{v}” is not one of the inputs.")
        if k == "func" and v.upper() == name:
            raise Bad("A function cannot use itself.")
    return {"name": name, "args": args, "f": f, "h": _t(d.get("h"), 240), "x": _t(d.get("x"), 160)}


def clean_all(fns):
    """The functions a spreadsheet carries: {NAME: function}. What is broken is left out."""
    out = {}
    for d in list(fns.values() if isinstance(fns, dict) else [])[:MOST]:
        try:
            x = clean(d)
        except (Bad, AttributeError, TypeError):
            continue
        out[x["name"]] = x
    return out


def expand(f, fns, deep=0):
    """=PROFIT(B2,C2)*2 → =(B2-C2)*2. What is no call of ours stays letter for letter."""
    if not fns or not f or not any(re.search(rf"\b{n}\s*\(", f, re.I) for n in fns):
        return f
    from apps.beside.hands.formula import Unknown, tokens
    if deep > DEEP:
        return "=#REF!"
    try:
        ts = tokens(f)
    except Unknown:
        return f
    txt = lambda t: t[1] + ("(" if t[0] == "func" else "")          # noqa: E731
    out, i = [], 0
    while i < len(ts):
        k, v = ts[i]
        fn = fns.get(v.upper()) if k == "func" else None
        i += 1
        if fn is None:
            out.append(txt((k, v)))
            continue
        args, cur, depth = [], [], 0
        while i < len(ts):
            a = ts[i]
            i += 1
            if a[0] == "func" or a[1] in ("(", "{"):
                depth += 1
            elif a[1] == ")" and depth == 0:
                break
            elif a[1] in (")", "}"):
                depth -= 1
            elif a[1] in (",", ";") and depth == 0:
                args.append(cur)
                cur = []
                continue
            cur.append(a)
        args.append(cur)
        give = {}
        for n, a in enumerate(fn["args"]):
            got = args[n] if n < len(args) and args[n] else None
            s = expand("=" + "".join(map(txt, got)), fns, deep + 1)[1:] if got else a.get("d") or "#VALUE!"
            give[a["n"].lower()] = s if got and len(got) == 1 or not got else f"({s})"
        body = "".join(give.get(x[1].lower(), x[1]) if x[0] == "name" else txt(x) for x in tokens(fn["f"]))
        out.append("(" + expand("=" + body, fns, deep + 1)[1:] + ")")
        if sum(map(len, out)) > LONG:
            return "=#VALUE!"
    return "=" + "".join(out)


# ------------------------------------------------------------------ the shelf of functions
def _json(x, user):
    from apps.files import access
    return {**x.spec, "id": str(x.pk), "mine": x.owner_id == user.pk, "shared": x.shared, "by": access.display_name(x.owner)}


def shelf(user):
    from django.db.models import Q

    from .models import SheetFunction
    out, names = [], set()
    for x in sorted(SheetFunction.objects.filter(Q(owner=user) | Q(shared=True)).select_related("owner")[:400], key=lambda x: (x.owner_id != user.pk, x.name)):
        if x.name not in names:                                      # one's own comes before a shared one of the same name
            names.add(x.name)
            out.append(_json(x, user))
    return out


def urls(who, body):
    from django.urls import path

    from .models import SheetFunction

    @who
    def functions(request):
        if request.method == "POST":
            d = body(request)
            try:
                spec = clean(d)
            except Bad as e:
                return JsonResponse({"ok": False, "error": str(e)}, status=400)
            if not SheetFunction.objects.filter(owner=request.user, name=spec["name"]).exists() and SheetFunction.objects.filter(owner=request.user).count() >= 200:
                return JsonResponse({"ok": False, "error": "You have 200 functions already. Delete some first."}, status=400)
            x, _new = SheetFunction.objects.update_or_create(owner=request.user, name=spec["name"], defaults={"spec": spec, "shared": bool(d.get("shared"))})
            return JsonResponse({"ok": True, "fn": _json(x, request.user), "functions": shelf(request.user)})
        return JsonResponse({"ok": True, "functions": shelf(request.user)})

    @who
    def gone(request, pk):
        if request.method != "POST":
            raise Http404
        if not SheetFunction.objects.filter(owner=request.user, pk=pk).delete()[0]:
            raise Http404
        return JsonResponse({"ok": True, "functions": shelf(request.user)})
    return [path("api/functions/", functions), path("api/functions/<uuid:pk>/delete/", gone)]


