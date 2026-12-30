"""Workflows to begin with, written the way the AI writes them (mind.SHAPE), so there is one way to draw."""


def q(i, t, title, req=True, *options):
    return {"id": i, "type": t, "title": title, "required": req, **({"options": list(options)} if options else {})}


def check(i, title, to, other, label, *conds, match="all"):
    return {"id": i, "kind": "check", "title": title, "branches": [{"label": label, "match": match, "if": [{"f": f, "op": o, "v": v} for f, o, v in conds], "to": to}], "else": other}


def yes(i, title, who, to, no="no", **k):
    return {"id": i, "kind": "approve", "title": title, "who": who, "yes": to, "no": no, "hours": k.pop("hours", 48), **k}


def end(i, title, result, text=""):
    return {"id": i, "kind": "end", "title": title, "result": result, "text": text}


NO = end("no", "Rejected", "rejected", "{reason}")
READY = {
    "leave": ("bi-airplane", "#0891b2", {"title": "Leave request", "name": "Leave of {name}: {What kind of leave?}", "about": "Holiday, sick days and other time away", "first": "w1", "form": [
        q("kind", "dropdown", "What kind of leave?", True, "Holiday", "Sick", "Family", "Study"), q("from", "date", "First day away"), q("to", "date", "Last day away"), q("why", "long", "Anything your manager should know?", False), q("note", "file", "Doctor's note, if you are sick", False)],
        "steps": [check("w1", "Is it short notice?", "warn", "days", "Less than 7 days", ("from", "within", 7), ("kind", "neq", "Sick")), {"id": "warn", "kind": "warn", "title": "Short notice", "text": "This leave begins in less than 7 days.", "next": "days"},
                  check("days", "Sick for long without a note?", "nonote", "boss", "More than 3 days, no note", ("days:from:to", "gt", 3), ("kind", "eq", "Sick"), ("note", "empty", "")),
                  end("nonote", "Doctor's note is missing", "rejected", "Sick leave of more than 3 days needs a doctor's note. Please ask again and add it."),
                  yes("boss", "Manager decides", ["boss"], "hr", late="remind"), {"id": "hr", "kind": "tell", "title": "Tell HR", "who": ["HR officer"], "text": "{name} is away from {First day away} to {Last day away} ({What kind of leave?}).", "next": "ok"},
                  end("ok", "Approved", "approved", "Your leave is approved. Rest well."), NO]}),
    "buy": ("bi-cart-check", "#0f766e", {"title": "Purchase request", "name": "{What do you need?}, for {name}", "about": "From “we need this” to a signed order", "first": "small", "form": [
        q("what", "short", "What do you need?"), q("amount", "number", "How much does it cost?"), q("why", "long", "What is it for?"), q("supplier", "short", "Supplier", False), q("quotes", "file", "Quotations", False)],
        "steps": [{"id": "small", "kind": "check", "title": "How much is it?", "branches": [{"label": "Up to 2,000", "if": [{"f": "amount", "op": "lte", "v": 2000}], "to": "auto"}, {"label": "Over 50,000", "if": [{"f": "amount", "op": "gt", "v": 50000}], "to": "three"}], "else": "boss"},
                  end("auto", "Approved by itself", "approved", "Small purchases up to 2,000 need no approval. Go ahead and keep the receipt."),
                  check("three", "Are there quotations?", "noq", "boss2", "None attached", ("quotes", "empty", "")), {"id": "noq", "kind": "warn", "title": "No quotations", "text": "Over 50,000 and no quotation is attached.", "level": "red", "next": "boss2"},
                  yes("boss", "Manager approves", ["boss"], "fin"), yes("boss2", "Manager approves", ["boss"], "dir"), yes("fin", "Finance checks the budget", ["Finance manager"], "pay"),
                  yes("dir", "Finance checks the budget first", ["Finance manager"], "sign"), {"id": "sign", "kind": "sign", "title": "Director signs", "who": ["Director"], "doc": "request", "yes": "pay", "no": "no", "hours": 72},
                  {"id": "pay", "kind": "task", "title": "Order and pay", "who": ["Cashier"], "say": "Order it, and add the receipt.", "upload": True, "hours": 72, "next": "ok"}, end("ok", "Bought", "approved", "It is ordered and paid."), NO]}),
    "money": ("bi-cash-coin", "#ca8a04", {"title": "Expense claim", "name": "{What did you pay for?}, paid by {name}", "about": "Money back for what somebody paid", "first": "rec", "form": [
        q("what", "short", "What did you pay for?"), q("day", "date", "When?"), q("amount", "number", "How much?"), q("receipt", "file", "Receipt", False)],
        "steps": [check("rec", "Is there a receipt?", "norec", "many", "No receipt", ("receipt", "empty", "")), end("norec", "No receipt, no refund", "rejected", "A claim needs a receipt. Please send it again with a photo of it."),
                  check("many", "Many claims this month?", "often", "boss", "More than 5 in 30 days", ("_times30", "gt", 5)), {"id": "often", "kind": "warn", "title": "Many claims", "text": "{name} has sent more than 5 claims in 30 days.", "next": "boss"},
                  yes("boss", "Manager approves", ["boss"], "pay"), {"id": "pay", "kind": "task", "title": "Pay it back", "who": ["Cashier"], "say": "Pay {How much?} to {name}.", "hours": 72, "next": "ok"}, end("ok", "Paid", "approved", "Your money is on its way."), NO]}),
    "contract": ("bi-pen", "#b7472a", {"title": "Contract to sign", "name": "{Which contract is it?} with {With whom?}", "about": "Checked first, then signed by both sides", "first": "legal", "form": [
        q("name", "short", "Which contract is it?"), q("with", "short", "With whom?"), q("amount", "number", "What is it worth?", False), q("file", "file", "The contract")],
        "steps": [yes("legal", "Legal reads it", ["Legal officer"], "sign", hours=72, say="Read the contract before it is signed."), {"id": "sign", "kind": "sign", "title": "Director signs", "who": ["Director"], "doc": "file", "yes": "ok", "no": "no", "hours": 72}, end("ok", "Signed", "approved", "The contract is signed. You find it in this request."), NO]}),
    "paper": ("bi-file-earmark-check", "#7c3aed", {"title": "Document approval", "name": "{What is the document about?}", "about": "A document that two people must agree to", "first": "both", "form": [q("title", "short", "What is the document about?"), q("doc", "file", "The document"), q("until", "date", "Needed by", False)],
        "steps": [{"id": "both", "kind": "check", "title": "Is it urgent?", "branches": [{"label": "Needed in 2 days", "if": [{"f": "until", "op": "within", "v": 2}], "to": "hurry"}], "else": "read"}, {"id": "hurry", "kind": "warn", "title": "Urgent", "text": "It is needed by {Needed by}.", "level": "red", "next": "read"},
                  {**yes("read", "Both read it", ["Head of department", "Quality officer"], "ok"), "mode": "all"}, end("ok", "Approved", "approved", "Both agreed. The document may be used."), NO]}),
    "join": ("bi-person-plus", "#2563eb", {"title": "New colleague", "name": "{Name of the new colleague}, {Job}", "about": "Everything ready on the first day", "first": "hr", "form": [q("who", "short", "Name of the new colleague"), q("job", "short", "Job"), q("day", "date", "First day"), q("needs", "checks", "What do they need?", False, "Computer", "Phone", "Keys", "Car")],
        "steps": [{**yes("hr", "HR agrees", ["HR officer"], ""), "yes": ["it", "desk"]}, {"id": "it", "kind": "task", "title": "Accounts and computer", "who": ["IT officer"], "say": "Needs: {What do they need?}", "hours": 72, "next": "all"}, {"id": "desk", "kind": "task", "title": "Desk and keys", "who": ["Office manager"], "hours": 72, "next": "all"},
                  {"id": "all", "kind": "join", "title": "Everything is ready", "next": "con"}, {"id": "con", "kind": "sign", "title": "Director signs the papers", "who": ["Director"], "doc": "request", "yes": "ok", "no": "no"}, end("ok", "Welcome", "done", "Everything is ready for {Name of the new colleague}."), NO]}),
    "complaint": ("bi-chat-heart", "#db2777", {"title": "Customer complaint", "name": "Complaint of {name}", "about": "Nobody waits for an answer longer than two days", "first": "bad", "form": [q("name", "short", "Your name"), q("mail", "email", "Your email"), q("what", "long", "What went wrong?"), q("bad", "rating", "How do you feel about us now?"), q("photo", "file", "A photo", False)],
        "steps": [check("bad", "Very unhappy?", "red", "fix", "One or two stars", ("bad", "lte", 2)), {"id": "red", "kind": "warn", "title": "Very unhappy", "text": "This customer gave {How do you feel about us now?} of 5 stars.", "level": "red", "next": "fix"},
                  {"id": "fix", "kind": "task", "title": "Solve it and call them", "who": ["Customer care"], "hours": 48, "late": "up", "up": ["Office manager"], "say": "Call {name} and write down what you agreed.", "next": "thx"}, {"id": "thx", "kind": "tell", "title": "We looked into it", "who": ["starter"], "text": "Thank you for telling us. We looked into it and will be in touch.", "next": "ok"}, end("ok", "Solved", "done", "Your complaint is solved. Thank you for your patience.")]}),
}
OPEN = ("complaint",)                                    # people without an account may start these


def make(key, user):
    """→ a new Flow, ready to look at"""
    from apps.office.models import Form

    from . import mind
    from .models import Flow
    icon, color, d = READY[key]
    d = {**d, "form": [dict(x) for x in d["form"]]}
    stars = {x["id"] for x in d["form"] if x["type"] == "rating"}
    g, fields, _r = mind.drawing({**d, "form": [{**x, "type": "number"} if x["id"] in stars else x for x in d["form"]]}, user)
    fields = [{**f, "type": "rating", "max": 5} if f["id"] in stars else f for f in fields]
    if key in OPEN:
        g["nodes"][0]["cfg"]["inside"] = False
    form = Form.objects.create(title=d["title"], description=d["about"], owner=user, questions=fields, settings={"progress": True, "color": color, "login": key not in OPEN})
    return Flow.objects.create(title=d["title"], about=d["about"], icon=icon, color=color, owner=user, form=form, graph=g)
