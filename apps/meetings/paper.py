"""The minutes on paper: a document for Docs (and from there Word and PDF), plain text to send, and a date for the calendar."""
import datetime
import html as H

from django.utils import timezone

from . import room

WORDS = {
    "en": dict(date="Date", place="Place", chair="Chair", notes="Minutes by", here="Present", late="Came late", away="Excused", no="Absent", sum="Summary", dec="Decisions", act="What was promised", what="What", who="Who", due="Until", q="Open questions", ans="Answer", old="Promised before, still open", next="Next meeting", ok="Confirmed by", until="to", everybody="Everybody", nothing="Nothing was written down.", minutes="Minutes", done="done"),
    "fr": dict(date="Date", place="Lieu", chair="Présidence", notes="Rédaction", here="Présents", late="Arrivés en retard", away="Excusés", no="Absents", sum="Résumé", dec="Décisions", act="Engagements", what="Quoi", who="Qui", due="Échéance", q="Questions ouvertes", ans="Réponse", old="Engagements précédents encore ouverts", next="Prochaine réunion", ok="Approuvé par", until="à", everybody="Tous", nothing="Rien n'a été noté.", minutes="Procès-verbal", done="fait"),
}
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def tongue(m):
    w = (m.write or m.lang or "").lower()
    return "fr" if w.startswith(("fr", "français")) else "en"


def day(d, lg):
    return f"{d.day} {MOIS[d.month - 1]} {d.year}" if lg == "fr" else f"{d:%d %B %Y}".lstrip("0")


def data(m):
    """Everything that goes on paper, in order"""
    d, lg = m.data, tongue(m)
    L, people = WORDS[lg], list(m.people.all())
    t = timezone.localtime(m.began or m.starts or m.created)
    hours = f", {t:%H:%M}" + (f" {L['until']} {timezone.localtime(m.ended):%H:%M}" if m.ended and m.ended - (m.began or m.ended) > datetime.timedelta(minutes=1) else "")
    head = [(L["date"], day(t, lg) + hours), (L["place"], d.get("place", ""))]
    for k, r in (("chair", "chair"), ("notes", "notes")):
        head.append((L[k], ", ".join(p.name for p in people if p.role == r)))
    said = any(p.there for p in people)
    for k, v in (("here", "yes"), ("late", "late"), ("away", "away"), ("no", "no")):
        head.append((L[k], ", ".join(p.name for p in people if (p.there or ("" if said else "yes")) == v and p.role != "guest")))
    return {"L": L, "lg": lg, "head": [x for x in head if x[1]], "summary": d.get("summary", ""), "topics": [t for t in d.get("topics") or [] if t["points"]] if m.style != "todo" else [], "decisions": d.get("decisions") or [],
            "promises": [room.promise_json(x) for x in m.promises.select_related("task")], "questions": d.get("questions") or [], "old": [x for x in (room.promise_json(x) for x in room.old_promises(m)) if not x["done"]], "next": d.get("next", ""),
            "ok": [(p.name, p.confirmed) for p in people if p.confirmed]}


def _due(x, lg):
    return day(datetime.date.fromisoformat(x["due"]), lg) if x["due"] else ""


def html(m):
    x, e = data(m), H.escape
    L, lg, full = x["L"], x["lg"], m.style == "full"

    def t(v):
        return e(v).replace("\n", "<br>")
    out = [f"<h1>{e(m.title)}</h1>", "<table><tbody>" + "".join(f"<tr><td><strong>{e(a)}</strong></td><td>{t(b)}</td></tr>" for a, b in x["head"]) + "</tbody></table>"]
    if x["summary"]:
        out.append(f"<h2>{L['sum']}</h2><p>{t(x['summary'])}</p>")
    for i, tp in enumerate(x["topics"], 1):
        out.append(f"<h2>{i}. {e(tp['title'])}</h2>")
        out.append("".join(f"<p>{i}.{j} {t(p['text'])}</p>" for j, p in enumerate(tp["points"], 1)) if full else "<ul>" + "".join(f"<li>{t(p['text'])}</li>" for p in tp["points"]) + "</ul>")
    if x["decisions"]:
        out.append(f"<h2>{L['dec']}</h2><ol>" + "".join(f"<li>{t(p['text'])}</li>" for p in x["decisions"]) + "</ol>")

    def table(title, rows):
        return (f"<h2>{title}</h2><table><thead><tr><th>{L['what']}</th><th>{L['who']}</th><th>{L['due']}</th></tr></thead><tbody>"
                + "".join(f"<tr><td>{t(p['text'])}</td><td>{e(p['who'])}</td><td>{e(_due(p, lg))}{' (' + L['done'] + ')' if p['done'] else ''}</td></tr>" for p in rows) + "</tbody></table>")
    if x["promises"]:
        out.append(table(L["act"], x["promises"]))
    if x["old"]:
        out.append(table(L["old"], x["old"]))
    if x["questions"]:
        out.append(f"<h2>{L['q']}</h2><ul>" + "".join(f"<li>{t(p['text'])}" + (f"<br><em>{L['ans']}: {t(p['answer'])}</em>" if p.get("answer") else "") + "</li>" for p in x["questions"]) + "</ul>")
    if x["next"]:
        out.append(f"<h2>{L['next']}</h2><p>{t(x['next'])}</p>")
    if x["ok"]:
        out.append(f"<h2>{L['ok']}</h2><p>" + "<br>".join(f"{e(n)}, {day(timezone.localtime(c), lg)}" for n, c in x["ok"]) + "</p>")
    if len(out) == 2:
        out.append(f"<p>{L['nothing']}</p>")
    return "".join(out)


def text(m):
    """For WhatsApp and email: *bold* where WhatsApp shows it"""
    x = data(m)
    L, lg, out = x["L"], x["lg"], [f"*{m.title}*", x["head"][0][1]]
    if x["summary"]:
        out += ["", x["summary"]]
    for title, rows in ((L["dec"], [p["text"] for p in x["decisions"]]), (L["act"], [(f"{p['who']}: " if p["who"] else "") + p["text"] + (f" ({L['due'].lower()} {_due(p, lg)})" if p["due"] else "") for p in x["promises"]]), (L["q"], [p["text"] for p in x["questions"] if not p.get("answer")])):
        if rows:
            out += ["", f"*{title}*"] + [f"• {r}" for r in rows]
    if m.style != "todo" and not x["summary"]:
        for tp in x["topics"]:
            out += ["", f"*{tp['title']}*"] + [f"• {p['text']}" for p in tp["points"]]
    if x["next"]:
        out += ["", f"*{L['next']}*", x["next"]]
    return "\n".join(out)


def name(m):
    t = timezone.localtime(m.began or m.starts or m.created)
    clean = "".join(c for c in m.title if c.isalnum() or c in " ._-").strip()[:80] or "Meeting"
    return f"{clean} {t:%Y-%m-%d}"


def said(m):
    """Everything that was said, as text"""
    who, t0 = room.names(m), m.began or m.created
    return f"{m.title}\n{timezone.localtime(t0):%Y-%m-%d %H:%M}\n\n" + "\n".join(f"{timezone.localtime(t0 + datetime.timedelta(seconds=x.at)):%H:%M:%S}  {who(x) + ': ' if who(x) else ''}{x.text}" for x in m.lines.filter(gone=False) if x.text) + "\n"


def ics(m):
    def q(v):
        return str(v).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    d, a = m.data, m.starts or m.created
    z = "%Y%m%dT%H%M%SZ"
    u = datetime.timezone.utc
    rows = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//EasyHotSpot//Meeting Notes//EN", "BEGIN:VEVENT", f"UID:{m.pk}@easyhotspot", f"DTSTAMP:{timezone.now().astimezone(u):{z}}", f"DTSTART:{a.astimezone(u):{z}}", f"DTEND:{(a + datetime.timedelta(minutes=m.length)).astimezone(u):{z}}", f"SUMMARY:{q(m.title)}",
            f"LOCATION:{q(d.get('place', ''))}", f"DESCRIPTION:{q(chr(10).join(x['t'] for x in d.get('agenda') or []))}", "BEGIN:VALARM", "TRIGGER:-PT10M", "ACTION:DISPLAY", f"DESCRIPTION:{q(m.title)}", "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    out = []
    for r in rows:                                                     # lines of at most 75 bytes
        b = r.encode()
        while len(b) > 74:
            n = 74
            while b[n] & 0xC0 == 0x80:
                n -= 1
            out.append(b[:n].decode())
            b = b" " + b[n:]
        out.append(b.decode())
    return "\r\n".join(out) + "\r\n"
