"""Threat reports: a complete draft written from the box's own data (no AI needed), or by the AI with the same
data through its tools. Reports are Markdown (## sections, lists, tables), editable, and download as a PDF.

draft(hours, by)   → ThreatReport (source "built-in")
html(report)       → the report as HTML for the page
pdf(report)        → PDF bytes
"""
import datetime
import io

from django.db.models import Count, Sum
from django.utils import timezone

from ..models import Advice, BlockedHost, HoneypotSession, SecurityEvent, ThreatReport

PERIODS = {24: "last 24 hours", 168: "last 7 days", 720: "last 30 days"}


def _n(v):
    return f"{int(v or 0):,}"


def _gb(b):
    return f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


def _cell(s):
    return str(s).replace("|", "/").replace("\n", " ")[:80]


def draft(hours=168, by="admin", now=None):
    from apps.analytics import threats
    from apps.core.models import ApplianceSettings
    from ..honeypot.analyse import INTENTS
    now = now or timezone.now()
    since = now - datetime.timedelta(hours=hours)
    biz = ApplianceSettings.get()
    ev = SecurityEvent.objects.filter(ts__gte=since, drill=False)
    s = threats.summary(min(hours, 720))
    sev = s["severity"]
    blocks = BlockedHost.objects.filter(created__gte=since)
    hp = HoneypotSession.objects.filter(started__gte=since)
    hp_n = hp.count()
    period = PERIODS.get(hours, f"last {hours} hours")
    L = []
    a = L.append

    # summary ------------------------------------------------------------
    crit = sev.get("critical", 0) + sev.get("high", 0)
    level = ("serious" if crit > 50 or s["inside"] else "elevated" if crit else "normal")
    a("## Summary")
    a(f"Threat level over the {period}: **{level}**. The box saw **{_n(s['total'])} attack events** from "
      f"**{_n(s['attacker_count'])} addresses** in **{len([c for c in s['countries'] if c['cc'] != '??'])} countries**; "
      f"**{_n(crit)}** were critical or high. **{_n(blocks.count())}** addresses were blocked in the period, "
      f"{_n(s['blocked'])} are blocked now." + (f" The honeypot recorded **{_n(hp_n)} visits**." if hp_n else ""))
    if s["inside"]:
        a(f"> **Careful:** {len(s['inside'])} of your own customers' devices set off alarms — likely infected.")
    a("")

    # attacks --------------------------------------------------------------
    a("## Who attacked, and how")
    if s["attackers"]:
        a("| Address | Country | Events | Worst | Blocked |")
        a("|---|---|---|---|---|")
        for x in s["attackers"][:10]:
            a(f"| {x['ip']} | {_cell(x['country'])} | {_n(x['events'])} | {x['severity']} | {'yes' if x['blocked'] else 'no'} |")
        a("")
        cats = ", ".join(f"{c['key']} ({_n(c['n'])})" for c in s["categories"][:6])
        ports = ", ".join(f"{p['key']} ({_n(p['n'])})" for p in s["ports"][:6])
        a(f"Kinds of attack: {cats}." + (f" Ports they went for: {ports}." if ports else ""))
        top = [c for c in s["countries"] if c["cc"] != "??"][:5]
        if top:
            a("Top countries: " + ", ".join(f"{c['name']} ({_n(c['events'])})" for c in top) + ".")
    else:
        a("No attacks were recorded in this period.")
    a("")
    if s["inside"]:
        a("### Devices inside that misbehaved")
        for d in s["inside"][:10]:
            a(f"- {d['ip']}: {_n(d['events'])} events, worst {d['severity']}{' — quarantined' if d['blocked'] else ''}")
        a("")

    # honeypot -----------------------------------------------------------------
    a("## What the honeypot learned")
    if hp_n:
        intents = {}
        creds, iocs_ip, iocs_dom = {}, [], []
        for x in hp.only("intents", "logins", "iocs")[:5000]:
            for i in x.intents:
                intents[i] = intents.get(i, 0) + 1
            for u, p, *_ in x.logins or []:
                creds[f"{u} / {p}"] = creds.get(f"{u} / {p}", 0) + 1
            for ip in (x.iocs or {}).get("ips", []):
                if ip not in iocs_ip:
                    iocs_ip.append(ip)
            for d in (x.iocs or {}).get("domains", []):
                if d not in iocs_dom:
                    iocs_dom.append(d)
        a(f"{_n(hp_n)} visits to the decoys, from {_n(hp.values('src_ip').distinct().count())} addresses. What they wanted:")
        for i, n in sorted(intents.items(), key=lambda kv: -kv[1]):
            a(f"- **{INTENTS[i]['title']}** — {_n(n)} visit{'s' if n != 1 else ''}. {INTENTS[i]['impact']}")
        if creds:
            a("")
            a("Passwords tried most: " + ", ".join(f"`{c}` ({n})" for c, n in sorted(creds.items(), key=lambda kv: -kv[1])[:8])
              + ". No device on your network should use any of them.")
        if iocs_ip or iocs_dom:
            a("")
            a("Malware download servers seen (indicators): " + ", ".join(f"`{x}`" for x in (iocs_ip + iocs_dom)[:12]) + ".")
    else:
        a("The honeypot was off or saw no visits. Turning it on shows what attackers come for.")
    a("")

    # exposure -------------------------------------------------------------------
    a("## Your exposure")
    from ..models import Finding, SecuritySettings
    ss = SecuritySettings.get()
    a(f"The box's own security score: **{ss.posture_score}/100**.")
    for f in Finding.objects.filter(status="open", severity__lte=3)[:8]:
        a(f"- The box: {f.title}")
    try:
        from apps.mikrotik.models import MikroTik
        for mt in MikroTik.objects.filter(enabled=True):
            sec = mt.security or {}
            if not sec:
                a(f"- {mt.name}: never checked.")
                continue
            bad = [f for f in sec.get("findings", []) if f.get("severity", 5) <= 2]
            a(f"- **{mt.name}** (RouterOS {sec.get('version', '?')}): {sec.get('score')}/100, grade {sec.get('grade')}"
              + (": " + "; ".join(f["title"] for f in bad[:4]) if bad else " — nothing serious."))
    except Exception:
        pass
    a("")

    # traffic --------------------------------------------------------------------------
    try:
        from apps.core.modules import is_enabled
        if is_enabled("analytics"):
            from apps.analytics import queries
            rk = "24h" if hours <= 24 else "7d" if hours <= 168 else "30d"
            t = queries.totals(rk, "all", now)
            a("## Traffic")
            a(f"{_gb(t['bytes'])} in the period (↓ {_gb(t['down'])} · ↑ {_gb(t['up'])}), {_n(t['devices'])} devices, traffic to "
              f"{_n(t['countries'])} countries; {_n(t['knocks'])} connection attempts from the internet were dropped.")
            for i in queries.insights(rk, "all", now)[:5]:
                a(f"- {i['text']}")
            a("")
    except Exception:
        pass

    # actions --------------------------------------------------------------------------
    a("## What was done")
    done = []
    for b in blocks.order_by("-created")[:10]:
        done.append(f"- Blocked {b.ip} ({b.get_by_display().lower()}): {b.reason[:100]}")
    try:
        from apps.mikrotik.models import RouterChange
        for c in RouterChange.objects.filter(created__gte=since)[:10]:
            done.append(f"- {c.router.name}: {c.title} (by {c.by}){' — undone' if c.undone_at else ''}")
    except Exception:
        pass
    for adv in Advice.objects.filter(closed_at__gte=since, status="done").exclude(closed_by__startswith="advisor")[:10]:
        done.append(f"- {adv.title} — handled by {adv.closed_by}")
    L += done or ["Nothing recorded."]
    a("")

    # recommendations --------------------------------------------------------------------
    a("## Recommendations")
    recs = list(Advice.objects.filter(status="open").order_by("severity", "-created")[:10])
    if recs:
        for r in recs:
            step = (r.steps[0] if r.steps else "").replace(" (buttons below)", " (Shield › Advisor has the buttons)")
            a(f"1. **{r.title}**" + (f" — {step}" if step else ""))
    else:
        a("Nothing open: keep RouterOS and the box up to date and run the router checks weekly.")
    title = f"Threat report — {biz.business_name or 'EasyHotSpot'} — {timezone.localtime(now):%d %b %Y} ({period})"
    stats = {"events": s["total"], "attackers": s["attacker_count"], "critical_high": crit, "honeypot": hp_n,
             "blocked": blocks.count(), "level": level}
    return ThreatReport.objects.create(title=title[:200], period_start=since, period_end=now, body="\n".join(L),
                                       source="built-in", created_by=by, stats=stats)


# ---------------------------------------------------------------------- rendering
def sections(body):
    """## headings → [(title, blocks)], with the manual's own Markdown parser."""
    from apps.help.manual import parse_blocks
    out, title, buf = [], "", []
    for line in (body or "").splitlines():
        if line.startswith("## "):
            if title or buf:
                out.append((title, parse_blocks(buf)))
            title, buf = line[3:].strip(), []
        else:
            buf.append(line)
    if title or buf:
        out.append((title, parse_blocks(buf)))
    return out


def html(rep):
    from apps.help import manual
    m = manual.get()
    parts = []
    for title, blocks in sections(rep.body):
        if title:
            parts.append(f"<h3>{manual.esc(title)}</h3>")
        parts.append(manual.blocks_html(blocks, m))
    return "\n".join(parts)


def pdf(rep):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Frame, PageTemplate, Paragraph, Spacer
    from reportlab.platypus.doctemplate import BaseDocTemplate

    from apps.help import manual
    from apps.help import pdf as P
    P._fonts()
    st = P.styles()
    m = manual.get()
    buf = io.BytesIO()
    meta = P._meta()

    class Doc(BaseDocTemplate):
        def __init__(self, b):
            super().__init__(b, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=22 * mm,
                             bottomMargin=18 * mm, title=rep.title, author="EasyHotSpot Shield")
            self.addPageTemplates([PageTemplate("p", [Frame(self.leftMargin, self.bottomMargin, self.width, self.height)],
                                                onPage=self._page)])

        def _page(self, c, doc):
            w, h = A4
            c.saveState()
            c.setFillColor(P.INK)
            c.rect(0, h - 14 * mm, w, 14 * mm, stroke=0, fill=1)
            c.setFillColor(P.colors.white)
            c.setFont(P.F["b"], 9)
            c.drawString(18 * mm, h - 9 * mm, P.T("EasyHotSpot Shield · threat report"))
            c.setFont(P.F["r"], 8)
            c.drawRightString(w - 18 * mm, h - 9 * mm, P.T(f"{meta['hostname']} · {timezone.localtime(rep.created):%d %b %Y %H:%M}"))
            c.setFillColor(P.MUTED)
            c.drawString(18 * mm, 10 * mm, P.T("Confidential — security details of this network"))
            c.drawRightString(w - 18 * mm, 10 * mm, str(doc.page))
            c.restoreState()

    doc = Doc(buf)
    story = [Paragraph(P.x(rep.title), st["chapter"]),
             Paragraph(P.x(f"{timezone.localtime(rep.period_start):%d %b %Y %H:%M} – {timezone.localtime(rep.period_end):%d %b %Y %H:%M}"
                           f" · {'written by the AI' if rep.source == 'ai' else 'written from the box’s data'}"
                           f"{' · draft' if rep.status == 'draft' else ''}"), st["summary"]), Spacer(1, 6)]
    for title, blocks in sections(rep.body):
        if title:
            story.append(Paragraph(P.x(title), st["tip"]))
        story += P.flow(blocks, m, st, doc.width)
    doc.build(story)
    return buf.getvalue()
