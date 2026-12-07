"""Self-contained HTML report of one lab run (no external assets — opens offline, prints well)."""
import datetime
import html

E = html.escape
LEVEL = {"bad": ("#b42318", "#fef3f2", "Problem"), "warn": ("#b54708", "#fffaeb", "Watch"),
         "info": ("#175cd3", "#eff8ff", "Note"), "good": ("#067647", "#ecfdf3", "Good")}
OUTCOME = {"blocked": "#067647", "prevented": "#067647", "contained": "#067647", "withstood": "#067647",
           "detected": "#175cd3", "limited": "#067647", "not limited": "#b54708", "inconclusive": "#667085", "logged": "#667085", "unnoticed": "#b42318", "succeeded": "#b42318"}


def _ms(v):
    if v is None:
        return "–"
    return f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"


def _num(v, unit=""):
    return "–" if v is None else f"{v:g}{unit}"


def chart(series, keys, colors, labels, title, height=170, width=760, unit=""):
    t = series.get("t") or []
    if len(t) < 2:
        return f'<div class="chart"><h4>{E(title)}</h4><p class="muted">Not enough data.</p></div>'
    vals = [[v for v in (series.get(k) or []) if v is not None] for k in keys]
    top = max([max(v) if v else 0 for v in vals] + [1])
    top = top * 1.1
    x0, x1, y0, y1 = 44, width - 10, 10, height - 24
    sx = lambda i: x0 + (x1 - x0) * i / max(1, len(t) - 1)
    sy = lambda v: y1 - (y1 - y0) * (v / top)
    paths = []
    for k, c in zip(keys, colors):
        pts = [(sx(i), sy(v)) for i, v in enumerate(series.get(k) or []) if v is not None]
        if pts:
            paths.append(f'<polyline fill="none" stroke="{c}" stroke-width="2" points="'
                         + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')
    grid = "".join(f'<line x1="{x0}" x2="{x1}" y1="{sy(top * f / 1.1):.1f}" y2="{sy(top * f / 1.1):.1f}" '
                   f'stroke="#eaecf0"/><text x="{x0 - 6}" y="{sy(top * f / 1.1) + 4:.1f}" text-anchor="end">'
                   f'{top * f / 1.1:.0f}</text>' for f in (0, .5, 1))
    ticks = "".join(f'<text x="{sx(i):.1f}" y="{height - 6}" text-anchor="middle">{t[i] // 60}:{t[i] % 60:02d}</text>'
                    for i in range(0, len(t), max(1, len(t) // 6)))
    legend = " ".join(f'<span><i style="background:{c}"></i>{E(lb)}</span>' for c, lb in zip(colors, labels))
    return (f'<div class="chart"><h4>{E(title)}{f" <small>({unit})</small>" if unit else ""}</h4>'
            f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{E(title)}">{grid}{"".join(paths)}{ticks}</svg>'
            f'<div class="legend">{legend}</div></div>')


def render(st):
    sc = st.get("scenario") or {}
    k = st.get("kpis") or {}
    g = st.get("grade") or {"letter": "–", "score": 0}
    now = datetime.datetime.now().strftime("%d %b %Y %H:%M")
    threats = st.get("threats") or []
    caught = sum(1 for r in threats if r["outcome"] in ("blocked", "prevented", "contained", "withstood", "detected", "limited"))
    cards = [
        ("Customers online", f"{_num(k.get('success_pct'), '%')}", "of those who tried"),
        ("Time to internet", _ms((k.get("internet_ms") or {}).get("p50")),
         f"p95 {_ms((k.get('internet_ms') or {}).get('p95'))}"),
        ("DHCP", _ms((k.get("dhcp_ms") or {}).get("p95")), "p95 to get an address"),
        ("Portal login", _ms((k.get("login_ms") or {}).get("p95")), "p95"),
        ("Peak online", str(k.get("peak_online", 0)), f"of {st['totals']['devices']} devices"),
        ("Peak traffic", f"{k.get('peak_mbps', 0):g} Mb/s", f"{k.get('total_gb', 0):g} GB in total"),
        ("Attacks handled", f"{caught}/{len(threats)}" if threats else "–", "detected, blocked or prevented"),
        ("False alarms", str((st.get("counters") or {}).get("false_alarms", 0) + (st.get("counters") or {}).get("false_blocks", 0)),
         "normal customers flagged"),
    ]
    h = []
    a = h.append
    a("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>")
    a(f"<title>EasyHotSpot Lab — {E(sc.get('name') or 'run')}</title><style>{CSS}</style></head><body><main>")
    a(f"<header><div><div class='eyebrow'>EasyHotSpot Lab report · {now}</div><h1>{E(sc.get('icon') or '')} "
      f"{E(sc.get('name') or 'Custom run')}</h1><p class='muted'>{E(sc.get('description') or '')}</p>"
      f"<p class='meta'>{st['totals']['devices']} devices · arrival {E(str(sc.get('arrival')))} over {E(str(sc.get('ramp')))} · "
      f"ran {int(st.get('elapsed') or 0) // 60} min {int(st.get('elapsed') or 0) % 60} s · interface {E(str(st.get('iface')))} · "
      f"internet: {E(str(st.get('internet')))}</p></div>"
      f"<div class='grade g{g['letter']}'><b>{g['letter']}</b><span>{g['score']}/100</span></div></header>")
    a("<section class='cards'>" + "".join(f"<div class='card'><div class='lbl'>{E(t)}</div><div class='val'>{E(v)}</div>"
                                          f"<div class='sub'>{E(s)}</div></div>" for t, v, s in cards) + "</section>")
    fs = st.get("findings") or []
    if fs:
        a("<section><h2>What the lab found</h2>")
        for f in fs:
            c, bg, word = LEVEL.get(f["level"], LEVEL["info"])
            a(f"<div class='finding' style='border-color:{c};background:{bg}'><b style='color:{c}'>{word}</b> "
              f"<strong>{E(f['title'])}</strong><div>{E(f.get('detail') or '')}</div></div>")
        a("</section>")
    s = st.get("series") or {}
    a("<section><h2>Over time</h2><div class='charts'>")
    a(chart(s, ["online", "joining", "failed", "blocked"], ["#12b76a", "#2e90fa", "#f04438", "#7a5af8"],
            ["Online", "Joining", "Failed", "Blocked"], "Devices"))
    a(chart(s, ["mbps"], ["#0b7a4b"], ["Traffic"], "Traffic through the hotspot", unit="Mb/s"))
    a(chart(s, ["online_s", "errors_s"], ["#12b76a", "#f04438"], ["Got online", "Failures"], "Per second"))
    if any(v is not None for v in s.get("cpu") or []):
        a(chart(s, ["cpu"], ["#f79009"], ["CPU %"], "Box CPU", unit="%"))
    a("</div></section>")
    fn = st.get("funnel") or []
    if fn and fn[0][1]:
        a("<section><h2>Getting online — the funnel</h2><div class='funnel'>")
        for lbl, n in fn:
            w = 100 * n / max(1, fn[0][1])
            a(f"<div class='frow'><span>{E(lbl)}</span><div class='bar'><i style='width:{w:.1f}%'></i></div><b>{n}</b></div>")
        a("</div></section>")
    a("<section><h2>Response times</h2><table><tr><th>Step</th><th>Samples</th><th>Median</th><th>p95</th><th>p99</th><th>Worst</th></tr>")
    for key, label, kind in [("dhcp_ms", "DHCP: address assigned", "ms"), ("captive_api_ms", "Captive-portal API (RFC 8908)", "ms"),
                             ("redirect_ms", "Portal detected (redirect)", "ms"), ("portal_ms", "Portal page loads", "ms"),
                             ("login_ms", "Voucher login", "ms"), ("pay_ms", "Mobile-money purchase", "ms"),
                             ("internet_ms", "Joined Wi-Fi → internet", "ms"), ("page_ttfb_ms", "Web page first byte", "ms"),
                             ("game_rtt_ms", "Game request round trip", "ms"), ("status_ms", "Status page", "ms"),
                             ("roam_ms", "Roaming back online", "ms"), ("stream_mbps", "Video segment speed", "Mb/s"),
                             ("download_mbps", "Download speed", "Mb/s"), ("shaping_pct", "Speed vs plan limit", "%")]:
        v = k.get(key)
        if not v:
            continue
        f = _ms if kind == "ms" else (lambda x, u=kind: f"{x:g} {u}")
        a(f"<tr><td>{E(label)}</td><td>{v['n']}</td><td>{f(v['p50'])}</td><td>{f(v['p95'])}</td><td>{f(v['p99'])}</td><td>{f(v['max'])}</td></tr>")
    a("</table></section>")
    a("<section><h2>Who was there</h2><table><tr><th>Persona</th><th>Devices</th><th>Online</th><th>Failed</th>"
      "<th>Blocked</th><th>Refused</th><th>Data</th><th>Time to internet (median)</th></tr>")
    for r in st.get("personas") or []:
        a(f"<tr class='k-{r['kind']}'><td>{r['icon']} {E(r['label'])}</td><td>{r['devices']}</td><td>{r['online']}</td>"
          f"<td>{r['failed']}</td><td>{r['blocked']}</td><td>{r['refused']}</td><td>{r['mb']} MB</td>"
          f"<td>{_num(r['tti_p50'], ' s')}</td></tr>")
    a("</table></section>")
    if threats:
        a("<section><h2>Shield scorecard</h2><table><tr><th>Device</th><th>Attack</th><th>Started</th><th>Detected</th>"
          "<th>Stopped</th><th>Outcome</th><th>Detail</th></tr>")
        for r in threats:
            a(f"<tr><td>{r['icon']} {E(r['device'])}<div class='muted'>{E(str(r['ip'] or ''))}</div></td><td>{E(r['attack'])}</td>"
              f"<td>{r['at']:.0f}s</td><td>{_num(r['detected_s'], ' s')}</td><td>{_num(r['blocked_s'], ' s')}</td>"
              f"<td><b style='color:{OUTCOME.get(r['outcome'], '#344054')}'>{E(r['outcome'])}</b></td>"
              f"<td>{E(r['signature'] or '')}<div class='muted'>{E(r['note'] or '')}</div></td></tr>")
        a("</table></section>")
    if st.get("shaping"):
        a("<section><h2>Speed limits</h2><table><tr><th>Plan</th><th>Limit</th><th>Samples</th><th>Median measured</th><th>p95</th></tr>")
        for r in st["shaping"]:
            a(f"<tr><td>{E(r['plan'])}</td><td>{r['limit_mbps']} Mb/s</td><td>{r['samples']}</td><td>{r['median_mbps']} Mb/s</td><td>{r['p95_mbps']} Mb/s</td></tr>")
        a("</table></section>")
    if st.get("failures"):
        a("<section><h2>Why devices failed</h2><table><tr><th>Reason</th><th>Devices</th></tr>")
        for r, n in st["failures"].items():
            a(f"<tr><td>{E(r)}</td><td>{n}</td></tr>")
        a("</table></section>")
    v = st.get("vitals") or {}
    if v:
        a("<section><h2>The box at the end</h2><table>" + "".join(
            f"<tr><td>{E(str(kk).replace('_', ' '))}</td><td>{E(str(vv))}</td></tr>" for kk, vv in v.items()) + "</table></section>")
    if st.get("accounting"):
        ac = st["accounting"]
        a(f"<section><h2>Data accounting</h2><p>The lab internet sent {ac['served'] / 1e6:.1f} MB to {ac['devices']} devices; "
          f"EasyHotSpot counted {ac['counted'] / 1e6:.1f} MB ({ac['pct']}%).</p></section>")
    evs = st.get("events") or []
    if evs:
        a("<section><h2>Event log</h2><div class='log'>")
        for e in evs:
            a(f"<div class='ev l-{E(e['level'])}'><span>{int(e['t']) // 60}:{int(e['t']) % 60:02d}</span> {e['icon']} "
              f"<b>{E(e['who'])}</b> {E(e['msg'])}</div>")
        a("</div></section>")
    a("<footer>Generated by EasyHotSpot Lab. Lab devices use MAC addresses starting 02:1a:b0; "
      "their vouchers, sessions and alerts can be removed with “Clean up lab data”.</footer></main></body></html>")
    return "".join(h)


CSS = """
:root{--ink:#101828;--muted:#667085;--line:#eaecf0;--brand:#0b7a4b}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);background:#f9fafb}
main{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
header{display:flex;justify-content:space-between;gap:20px;align-items:flex-start;margin-bottom:18px}
h1{margin:2px 0 4px;font-size:26px}h2{font-size:17px;margin:0 0 10px}h4{margin:0 0 6px;font-size:13px}
.eyebrow{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--brand);font-weight:600}
.muted{color:var(--muted)}.meta{color:var(--muted);font-size:12.5px;margin:0}
.grade{min-width:96px;text-align:center;border-radius:16px;padding:10px 14px;color:#fff}
.grade b{display:block;font-size:42px;line-height:1}.grade span{font-size:12px;opacity:.9}
.gA{background:#067647}.gB{background:#3b7c0f}.gC{background:#b54708}.gD{background:#c4320a}.gF{background:#b42318}.g–{background:#667085}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:18px}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.lbl{font-size:12px;color:var(--muted)}.val{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}.sub{font-size:12px;color:var(--muted)}
section{background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:14px}
.finding{border-left:4px solid;border-radius:8px;padding:8px 12px;margin:6px 0}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:14px}.chart svg{width:100%;height:auto}
.chart text{font-size:10px;fill:#98a2b3}.legend{font-size:12px;color:var(--muted)}.legend span{margin-right:12px}
.legend i{display:inline-block;width:10px;height:3px;margin-right:4px;vertical-align:middle}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600}.k-infected td:first-child{color:#b54708}.k-attacker td:first-child{color:#b42318}
.funnel .frow{display:grid;grid-template-columns:180px 1fr 60px;gap:10px;align-items:center;margin:4px 0}
.bar{background:#f2f4f7;border-radius:6px;height:14px;overflow:hidden}.bar i{display:block;height:100%;background:var(--brand)}
.log{max-height:420px;overflow:auto;font-size:12.5px}.ev{padding:2px 0;border-bottom:1px dashed #f2f4f7}.ev span{color:var(--muted);font-variant-numeric:tabular-nums;margin-right:6px}
.l-bad b,.l-attack b{color:#b42318}.l-shield b{color:#067647}.l-warn b{color:#b54708}
footer{color:var(--muted);font-size:12px;margin-top:20px}
@media (max-width:760px){.cards{grid-template-columns:1fr 1fr}.charts{grid-template-columns:1fr}header{flex-direction:column}}
@media print{body{background:#fff}section{break-inside:avoid}}
"""
