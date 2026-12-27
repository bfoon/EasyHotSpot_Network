/* Code security: the radar, the score, the charts, the path of an attack. Everything drawn here as SVG, nothing from
   elsewhere. All text comes from people's code: esc() before it goes into the page, always. */
window.CI = (function () {
  "use strict";
  const LV = ["critical", "high", "medium", "low", "info"], ICON = { critical: "bi-exclamation-octagon-fill", high: "bi-exclamation-triangle-fill", medium: "bi-exclamation-circle", low: "bi-info-circle", info: "bi-dot" };
  const GLOW = { critical: "#ff5d73", high: "#ff9a5c", medium: "#ffd166", low: "#8fc1ff", info: "#a9cbb9" };
  const SRC = { code: ["bi-code-slash", "Code"], library: ["bi-box-seam", "Library"], secret: ["bi-key", "Secret"], live: ["bi-door-open", "Running app"] };
  const SURE = { sure: "Sure", likely: "Likely", maybe: "Please check" };
  const HEAD = { A: "In good shape", B: "Good, a few things to tidy", C: "Something serious is open", D: "Several serious weak spots", F: "Open to attack" };
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => [...(el || document).querySelectorAll(s)];
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"'`]/g, (c) => "&#" + c.charCodeAt(0) + ";");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const n1 = (n, a, b) => `${n} ${n === 1 ? a : b || a + "s"}`;
  const day = (iso) => iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "";
  const ago = (iso) => { const m = Math.max(0, (Date.now() - new Date(iso)) / 60000); return m < 1.5 ? "just now" : m < 60 ? `${Math.round(m)} min ago` : m < 1440 ? n1(Math.round(m / 60), "hour") + " ago" : n1(Math.round(m / 1440), "day") + " ago"; };
  const lv = (l) => `<span class="ci-lv ${l}"><i class="bi ${ICON[l]}" aria-hidden="true"></i>${l[0].toUpperCase() + l.slice(1)}</span>`;
  const place = (f) => f.path + (f.line ? ":" + f.line : "");
  const hash = (s) => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
  let D = {}, tip;

  // ------------------------------------------------------------ small things
  function tooltip() {
    tip = document.createElement("div"); tip.className = "ci-tip"; tip.hidden = true; document.body.append(tip);
    const show = (e) => { const t = e.target.closest && e.target.closest("[data-tip]"); if (!t) { tip.hidden = true; return; }
      tip.textContent = t.dataset.tip; tip.hidden = false;
      const b = t.getBoundingClientRect(), x = e.clientX || b.left + b.width / 2, y = e.clientX ? e.clientY : b.top;
      tip.style.left = Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, x + 12)) + "px"; tip.style.top = Math.max(8, y - tip.offsetHeight - 10) + "px"; };
    document.addEventListener("pointermove", show, { passive: true }); document.addEventListener("focusin", show); document.addEventListener("focusout", () => { tip.hidden = true; });
  }
  function countUp(root) {
    $$("[data-n]", root).forEach((el) => { const to = +el.dataset.n; if (calm || !to) { el.textContent = to; return; }
      const t0 = performance.now(); const f = (t) => { const k = Math.min(1, (t - t0) / 900); el.textContent = Math.round(to * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(f); }; el.textContent = 0; requestAnimationFrame(f); });
  }
  function ring(score, grade, size, dark) {
    const r = 42, c = 2 * Math.PI * r * .75, v = score == null ? 0 : c * score / 100;
    return `<svg class="ci-ring g${grade || "0"}" viewBox="0 0 100 100" width="${size}" height="${size}" role="img" aria-label="${score == null ? "not looked at yet" : `Grade ${grade}, ${score} of 100`}">
      <circle class="bg" cx="50" cy="50" r="${r}" stroke-dasharray="${c} 999" transform="rotate(135 50 50)"/><circle class="v" cx="50" cy="50" r="${r}" stroke-dasharray="${v} 999" style="--c:${v}" transform="rotate(135 50 50)"/>
      <text x="50" y="${score == null ? 57 : 58}" class="g">${grade || "–"}</text>${score == null ? "" : `<text x="50" y="76" class="s"><tspan data-n="${score}">${score}</tspan></text>`}</svg>`;
  }
  const counts = (c) => LV.slice(0, 4).map((l) => `<button type="button" class="ci-n ${l}" data-level="${l}"${c[l] ? "" : " disabled"}><i class="bi ${ICON[l]}" aria-hidden="true"></i><b data-n="${c[l] || 0}">${c[l] || 0}</b><small>${l}</small></button>`).join("");

  // ------------------------------------------------------------ the radar: ten directions (OWASP), the nearer the middle the worse
  function radar(el, items, areas, busy) {
    const R = { critical: 26, high: 52, medium: 78, low: 104, info: 112 }, keys = Object.keys(areas);
    const blip = items.slice(0, 160).map((f) => { const i = Math.max(0, keys.indexOf(f.area)), h = hash(f.id || f.path + f.title), a = (i + .15 + .7 * (h % 97) / 97) / keys.length * 360, r = R[f.level] - 9 + (h >> 8) % 18;
      const x = 140 + r * Math.sin(a * Math.PI / 180), y = 140 - r * Math.cos(a * Math.PI / 180), s = f.level === "critical" ? 5 : f.level === "high" ? 4.2 : 3.2;
      return `<g class="bl ${f.level}" style="--d:${(a / 360 * 5 - 5).toFixed(2)}s"${f.id ? ` data-f="${esc(f.id)}"` : ""} data-tip="${esc(f.title)}\n${esc(place(f))}"><circle class="hit" cx="${x}" cy="${y}" r="10"/><circle class="halo" cx="${x}" cy="${y}" r="${s}" style="transform-origin:${x}px ${y}px" fill="${GLOW[f.level]}"/>
        ${f.level === "critical" ? `<rect x="${x - s}" y="${y - s}" width="${2 * s}" height="${2 * s}" transform="rotate(45 ${x} ${y})" fill="${GLOW[f.level]}"/>` : `<circle cx="${x}" cy="${y}" r="${s}" fill="${GLOW[f.level]}"/>`}</g>`; }).join("");
    el.innerHTML = `<div class="sweep${busy ? " fast" : ""}"></div><svg viewBox="0 0 280 280" role="img" aria-label="Radar: ${items.length} open weak spots by kind and danger">
      ${[26, 52, 78, 104, 120].map((r) => `<circle class="rg" cx="140" cy="140" r="${r}"/>`).join("")}
      ${keys.map((k, i) => { const a = i / keys.length * 2 * Math.PI, m = (i + .5) / keys.length * 2 * Math.PI; return `<line class="rg" x1="${140 + 12 * Math.sin(a)}" y1="${140 - 12 * Math.cos(a)}" x2="${140 + 120 * Math.sin(a)}" y2="${140 - 120 * Math.cos(a)}"/><text class="ar" x="${140 + 131 * Math.sin(m)}" y="${143 - 131 * Math.cos(m)}" data-tip="${esc(k + " " + areas[k])}">${k}</text>`; }).join("")}
      ${blip}${items.length ? "" : `<text class="ok" x="140" y="${busy ? 145 : 145}">${busy ? "looking…" : "all quiet"}</text>`}</svg>`;
  }

  // ------------------------------------------------------------ charts
  function trend(rows) {
    if (rows.length < 2) return `<p class="ci-muted">The line starts with the second look. The box looks after every push.</p>`;
    const W = 560, H = 190, L = 30, B = 22, T = 10, x = (i) => L + (W - L - 12) * i / (rows.length - 1), y = (v) => T + (H - T - B) * (1 - v / 100);
    const line = rows.map((s, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(s.score).toFixed(1)}`).join("");
    return `<svg class="ci-trend" viewBox="0 0 ${W} ${H}" role="img" aria-label="Score from ${rows[0].score} to ${rows[rows.length - 1].score}">
      ${[[90, 100, "A"], [75, 90, "B"], [60, 75, "C"], [40, 60, "D"], [0, 40, "F"]].map(([a, b, g], i) => `<rect x="${L}" y="${y(b)}" width="${W - L - 12}" height="${y(a) - y(b)}" class="${i % 2 ? "z2" : "z1"}"/><text x="${L - 8}" y="${(y(a) + y(b)) / 2 + 4}" class="ax e">${g}</text>`).join("")}
      <path class="area" d="${line}L${x(rows.length - 1)} ${y(0)}L${x(0)} ${y(0)}Z"/><path class="ln" pathLength="1" d="${line}"/>
      ${rows.map((s, i) => `<g data-tip="${esc(`${day(s.at)}: ${s.score}, grade ${s.grade}\n${s.kind === "live" ? "break-in test" : "version " + s.sha}\n${s.new} new, ${s.fixed} repaired`)}" tabindex="0"><circle cx="${x(i)}" cy="${y(s.score)}" r="12" fill="transparent"/><circle class="pt" cx="${x(i)}" cy="${y(s.score)}" r="${rows.length > 30 ? 2.5 : 4}"/></g>`).join("")}
      <text class="ax" x="${L}" y="${H - 5}">${esc(day(rows[0].at))}</text><text class="ax e" x="${W - 12}" y="${H - 5}">${esc(day(rows[rows.length - 1].at))}</text></svg>`;
  }
  function areas(fs) {
    const rows = Object.entries(D.areas).map(([k, l]) => { const c = {}; fs.filter((f) => f.area === k).forEach((f) => { c[f.level] = (c[f.level] || 0) + 1; }); return { k, l, c, n: Object.values(c).reduce((a, b) => a + b, 0) }; });
    const top = Math.max(1, ...rows.map((r) => r.n));
    return `<div class="ci-areas">${rows.map((r, i) => `<button type="button" data-area="${r.k}"${r.n ? "" : " disabled"} style="--i:${i}"><span>${esc(r.l)}<small>${r.k}</small></span><span class="bar" data-tip="${esc(LV.filter((l) => r.c[l]).map((l) => `${r.c[l]} ${l}`).join(", ") || "nothing open")}">${LV.map((l) => r.c[l] ? `<i class="${l}" style="width:${100 * r.c[l] / top}%"></i>` : "").join("")}</span><b>${r.n}</b></button>`).join("")}</div>`;
  }
  function squarify(items, x, y, w, h) {                       // the classic treemap: tiles as square as they get
    const out = [], total = items.reduce((a, b) => a + b.v, 0); if (!total) return out;
    let its = items.map((i) => ({ ...i, a: i.v / total * w * h }));
    const worst = (row, s) => { const sum = row.reduce((a, b) => a + b.a, 0), mx = Math.max(...row.map((r) => r.a)), mn = Math.min(...row.map((r) => r.a)); return Math.max(s * s * mx / (sum * sum), sum * sum / (s * s * mn)); };
    while (its.length) {
      const s = Math.min(w, h), row = [its.shift()];
      while (its.length && worst([...row, its[0]], s) <= worst(row, s)) row.push(its.shift());
      const sum = row.reduce((a, b) => a + b.a, 0), d = sum / s; let p = w >= h ? y : x;
      row.forEach((r) => { const len = r.a / d; out.push(w >= h ? { ...r, x, y: p, w: d, h: len } : { ...r, x: p, y, w: len, h: d }); p += len; });
      if (w >= h) { x += d; w -= d; } else { y += d; h -= d; }
    }
    return out;
  }
  function treemap(fs) {
    const files = (D.map.files || []).slice(0, 110); if (!files.length) return "";
    const by = {}; fs.forEach((f) => { if (f.path) { const b = by[f.path] = by[f.path] || { n: 0, w: 9 }; b.n++; b.w = Math.min(b.w, LV.indexOf(f.level)); } });
    const W = 1000, H = 330, tiles = squarify(files.map((f) => ({ ...f, v: Math.max(12, f.lines) })).sort((a, b) => b.v - a.v), 0, 0, W, H);
    return `<div class="ci-scroll"><svg class="ci-tree" viewBox="0 0 ${W} ${H}" role="group" aria-label="Files by size, coloured by the worst weak spot in them">${tiles.map((t, i) => { const b = by[t.path], room = Math.floor((t.w - 10) / 6.4), two = t.path.split("/").slice(-2).join("/"), name = two.length <= room ? two : t.path.split("/").pop();
      return `<g class="${b ? LV[b.w] : "fine"}" style="--i:${i}" ${b ? `data-path="${esc(t.path)}" tabindex="0" role="button"` : ""} data-tip="${esc(t.path)}\n${t.lines} lines${b ? `, ${n1(b.n, "weak spot")}` : ""}${t.says ? "\n" + esc(t.says) : ""}"><rect x="${t.x + 1}" y="${t.y + 1}" width="${Math.max(0, t.w - 2)}" height="${Math.max(0, t.h - 2)}" rx="4"/>
        ${t.w > 46 && t.h > 20 && room > 4 ? `<text x="${t.x + 7}" y="${t.y + 16}">${esc(name.length > room ? name.slice(0, room - 1) + "…" : name)}</text>` : ""}${b && t.w > 24 && t.h > 36 ? `<text class="k" x="${t.x + 7}" y="${t.y + 32}">${b.n}</text>` : ""}</g>`; }).join("")}</svg></div>
      <div class="ci-legend"><span class="fine">nothing found</span>${LV.slice(0, 4).reverse().map((l) => `<span class="${l}">${l}</span>`).join("")}<em>Bigger tile, longer file</em></div>`;
  }

  // ------------------------------------------------------------ what the program does, as a picture: people → parts → records and services
  function map() {
    const parts = (D.map.parts || []).slice(0, 9); if (!parts.length) return `<p class="ci-muted">The box found no parts to draw in this project.</p>`;
    const bad = {}; open().forEach((f) => { const p = (D.map.parts || []).find((q) => f.path.split("/").includes(q.key)); if (p) bad[p.key] = Math.min(bad[p.key] == null ? 9 : bad[p.key], LV.indexOf(f.level)); });
    const out = Object.keys(D.map.outside || {}).slice(0, 7), H = Math.max(300, parts.length * 56 + 20, (out.length + 1) * 46 + 40), py = (i) => H * (i + .5) / parts.length, oy = (i) => H * (i + 1.5) / (out.length + 1);
    const cut = (s, n) => s.length > n ? s.slice(0, n - 1) + "…" : s, curve = (x1, y1, x2, y2) => `M${x1} ${y1}C${(x1 + x2) / 2} ${y1} ${(x1 + x2) / 2} ${y2} ${x2} ${y2}`;
    const models = (D.map.models || []).length;
    return `<div class="ci-scroll"><svg class="ci-map" viewBox="0 0 940 ${H}" role="img" aria-label="How the program hangs together">
      ${parts.map((p, i) => p.doors ? `<path class="fl" style="--w:${Math.min(5, 1 + p.doors / 12)};--s:${(3.6 - Math.min(2, p.doors / 20)).toFixed(1)}s" d="${curve(120, H / 2, 330, py(i))}"/>` : "").join("")}
      ${parts.map((p, i) => (p.models.length ? `<path class="fl db" d="${curve(590, py(i), 740, H / (out.length + 1) * .5)}"/>` : "") + p.outside.map((o) => { const k = out.indexOf(o); return k < 0 ? "" : `<path class="fl out" d="${curve(590, py(i), 740, oy(k))}"/>`; }).join("")).join("")}
      <g class="nd"><circle cx="78" cy="${H / 2}" r="40"/><text class="ic" x="78" y="${H / 2 + 2}">&#xF4CF;</text><text x="78" y="${H / 2 + 22}">people</text></g>
      ${parts.map((p, i) => `<g class="pt ${bad[p.key] == null ? "" : LV[bad[p.key]]}" data-part="${esc(p.key)}" tabindex="0" role="button" data-tip="${esc(p.doc || p.does.join(", ") || p.key)}"><rect x="330" y="${py(i) - 22}" width="260" height="44" rx="12"/><text class="t" x="346" y="${py(i) - 3}">${esc(cut(p.key, 26))}</text><text class="u" x="346" y="${py(i) + 13}">${esc(cut([p.doors ? n1(p.doors, "address", "addresses") : "", p.models.length ? n1(p.models.length, "kind") + " of records" : ""].filter(Boolean).join(", ") || n1(p.lines, "line"), 38))}</text>${bad[p.key] == null ? "" : `<circle class="dot" cx="574" cy="${py(i)}" r="6"/>`}</g>`).join("")}
      ${models ? `<g class="nd db"><rect x="740" y="${H / (out.length + 1) * .5 - 17}" width="190" height="34" rx="10"/><text x="835" y="${H / (out.length + 1) * .5 + 5}">Database: ${n1(models, "kind")}</text></g>` : ""}
      ${out.map((o, k) => `<g class="nd out"><rect x="740" y="${oy(k) - 15}" width="190" height="30" rx="10"/><text x="835" y="${oy(k) + 5}">${esc(cut(o, 27))}</text></g>`).join("")}</svg></div>`;
  }
  const open = () => D.findings.filter((f) => f.status === "open");

  // ------------------------------------------------------------ the tabs of one project
  const S = { tab: "over", level: "", area: "", source: "", path: "", text: "", state: "open", f: "", more: 60 };
  let hasApps = false, ai = "";
  function overview() {
    const fs = open(), first = fs.slice(0, 4), fixable = fs.filter((f) => f.fix);
    return `<div class="ci-grid"><section class="ci-card s7"><h3><i class="bi bi-1-circle"></i> Repair these first</h3>${first.length ? `<ul class="ci-list">${first.map(row).join("")}</ul>` : `<div class="ci-none"><i class="bi bi-shield-check"></i><b>Nothing open</b><p>The box looks again after your next push.</p></div>`}
      ${fixable.length && D.progress.may !== false && D.may ? `<div class="ci-auto"><i class="bi bi-magic"></i><div><b>The box can write ${n1(fixable.length, "repair")} for you.</b><small>They come as a merge request. Nothing changes until you merge it.</small></div><button class="btn btn-sm btn-primary" type="button" data-fix="${fixable.map((f) => esc(f.id)).join(",")}">Write them</button></div>` : ""}</section>
      <section class="ci-card s5"><h3><i class="bi bi-bar-chart"></i> What kind they are</h3>${areas(fs)}</section>
      <section class="ci-card s5"><h3><i class="bi bi-graph-up"></i> Your grade over time</h3>${trend(D.scans)}</section>
      <section class="ci-card s7"><h3><i class="bi bi-info-circle"></i> In short</h3>${(D.map.story || []).slice(0, 4).map((s) => `<p>${esc(s)}</p>`).join("")}<button class="btn btn-sm btn-light" type="button" data-tab="does">See what your code does</button></section>
      <section class="ci-card"><h3><i class="bi bi-grid-1x2"></i> Your files</h3>${treemap(fs)}</section></div>`;
  }
  function row(f) {
    return `<li class="${f.level}${f.status !== "open" ? " off" : ""}"><button type="button" data-f="${esc(f.id)}"><span class="ci-bar"></span><span class="grow"><b>${esc(f.title)}</b><small><i class="bi ${SRC[f.source][0]}" aria-hidden="true"></i> ${esc(place(f))}${f.fn ? ` · ${esc(f.fn)}` : ""}</small></span>${f.fix ? `<span class="ci-magic" data-tip="The box can write this repair"><i class="bi bi-magic"></i></span>` : ""}${lv(f.level)}</button></li>`;
  }
  function picked() {
    const q = S.text.toLowerCase();
    return D.findings.filter((f) => f.status === S.state && (!S.level || f.level === S.level) && (!S.area || f.area === S.area) && (!S.source || f.source === S.source) && (!S.path || f.path === S.path) && (!q || (f.title + f.path + f.rule + f.fn).toLowerCase().includes(q)));
  }
  function spots() {
    const rows = picked(), chip = (k, v, l) => `<button type="button" class="${S[k] === v ? "on" : ""}" aria-pressed="${S[k] === v}" data-set="${k}" data-v="${esc(v)}">${l}</button>`;
    const srcs = Object.keys(SRC).filter((s) => D.findings.some((f) => f.source === s)), num = (s) => D.findings.filter((f) => f.status === s).length;
    return `<div class="ci-split${S.f ? " has" : ""}"><section class="ci-card"><div class="ci-filter">
      <div class="ci-chips">${chip("state", "open", `Open ${num("open")}`)}${chip("state", "ignored", `Accepted ${num("ignored")}`)}${chip("state", "fixed", `Repaired ${num("fixed")}`)}</div>
      <div class="ci-chips">${chip("level", "", "All levels")}${LV.slice(0, 4).map((l) => chip("level", l, l[0].toUpperCase() + l.slice(1))).join("")}</div>
      ${srcs.length > 1 ? `<div class="ci-chips">${chip("source", "", "Everywhere")}${srcs.map((s) => chip("source", s, SRC[s][1])).join("")}</div>` : ""}
      ${S.area ? `<div class="ci-chips"><button type="button" class="on" data-set="area" data-v="">${esc(D.areas[S.area])} <i class="bi bi-x"></i></button></div>` : ""}${S.path ? `<div class="ci-chips"><button type="button" class="on" data-set="path" data-v="">${esc(S.path)} <i class="bi bi-x"></i></button></div>` : ""}
      <input class="form-control form-control-sm" type="search" id="ciFind" placeholder="Find by name or file" aria-label="Find by name or file" value="${esc(S.text)}"></div>
      <div id="ciRows">${list(rows)}</div></section><section class="ci-card ci-detail" id="ciDetail">${detail()}</section></div>`;
  }
  const list = (rows) => rows.length ? `<ul class="ci-list">${rows.slice(0, S.more).map(row).join("")}</ul>${rows.length > S.more ? `<button class="btn btn-sm btn-light w-100" type="button" data-more>Show ${Math.min(60, rows.length - S.more)} more of ${rows.length}</button>` : ""}` : `<p class="ci-muted p-3 text-center">Nothing here.</p>`;

  // one weak spot: how an attack goes, the code, why, how to repair
  function detail() {
    const f = D.findings.find((x) => x.id === S.f);
    if (!f) return `<div class="ci-none"><i class="bi bi-hand-index"></i><p>Choose one on the left. You see how an attack would go, and how to repair it.</p></div>`;
    const flow = f.flow.length ? f.flow : [];
    const s = f.since || {};
    return `<div class="ci-dh"><button class="btn btn-sm btn-light ci-back" type="button" data-f=""><i class="bi bi-arrow-left"></i> Back</button><h3>${esc(f.title)}</h3><div>${lv(f.level)}<span class="ci-tag">${SURE[f.sure]}</span><span class="ci-tag">${f.area} ${esc(D.areas[f.area] || "")}</span>${f.cwe ? `<a class="ci-tag" href="https://cwe.mitre.org/data/definitions/${+f.cwe}.html" target="_blank" rel="noopener noreferrer">CWE-${+f.cwe}</a>` : ""}</div></div>
      <p>${esc(f.why)}</p>
      ${flow.length > 1 ? `<h4>The way in</h4><ol class="ci-path" style="--n:${flow.length}">${flow.map((p, i) => `<li style="--i:${i}" class="${i === 0 ? "in" : i === flow.length - 1 ? "end" : ""}"><i class="bi ${i === 0 ? "bi-person-fill" : i === flow.length - 1 ? "bi-bullseye" : "bi-arrow-down-short"}" aria-hidden="true"></i><button type="button" data-see="${esc(p.path)}" data-line="${+p.line}"${p.path && f.source === "code" ? "" : " disabled"}><code>${esc(p.text)}</code>${p.path && p.line ? `<small>${esc(p.path)}:${+p.line}</small>` : ""}</button></li>`).join("")}</ol>` : ""}
      ${f.source === "code" ? `<h4 id="ciWhere">${esc(place(f))}</h4><pre class="ci-code" id="ciCode"><span class="ci-muted">…</span></pre>` : f.code ? `<h4>${esc(place(f))}</h4><pre class="ci-code">${esc(f.code)}</pre>` : ""}
      <h4>Repair it</h4><p class="ci-how">${esc(f.how)}</p>${(f.links || []).length ? `<p>${f.links.map((l) => /^(https:\/\/osv\.dev\/|\/forge\/)/.test(l.url) ? `<a class="ci-tag" href="${esc(l.url)}"${l.url[0] === "/" ? "" : ` target="_blank" rel="noopener noreferrer"`}>${esc(l.id)}</a>` : "").join(" ")}</p>` : ""}
      ${s.text ? `<p class="ci-since"><i class="bi bi-git"></i> Came with “${esc(s.text)}”, ${esc(s.who)}, ${esc(day(s.when))}</p>` : ""}
      ${f.status === "ignored" ? `<p class="ci-since"><i class="bi bi-check2-circle"></i> ${esc(f.by)} accepted it: “${esc(f.reason)}”</p>` : ""}${f.status === "fixed" ? `<p class="ci-since"><i class="bi bi-check2-circle"></i> Repaired, ${esc(ago(f.closed))}</p>` : ""}
      <div id="ciAi">${f.ai ? `<div class="ci-ai">${esc(f.ai)}</div>` : ""}</div>
      ${D.may ? `<div class="ci-do">${f.fix ? `<button class="btn btn-sm btn-primary" type="button" data-fix="${esc(f.id)}"><i class="bi bi-magic"></i> Write the repair</button>` : ""}${ai && f.source !== "secret" ? `<button class="btn btn-sm btn-light" type="button" data-ai="${esc(f.id)}" data-tip="${ai === "local" ? "The box's own AI. Nothing leaves the box." : "Sends the lines around it to the AI service in AI settings. Passwords are covered."}"><i class="bi bi-robot"></i> Ask the AI</button>` : ""}
        ${f.status === "open" ? `<button class="btn btn-sm btn-light" type="button" data-accept="${esc(f.id)}">It is all right here</button>` : f.status === "ignored" ? `<button class="btn btn-sm btn-light" type="button" data-reopen="${esc(f.id)}">Open it again</button>` : ""}</div>` : ""}`;
  }
  async function code(f, path, line) {
    const el = $("#ciCode"); if (!el) return;
    try {
      const d = await (await fetch(`f/${encodeURIComponent(f.id)}/lines.json?path=${encodeURIComponent(path)}&line=${+line}`)).json();
      if (S.f !== f.id) return;
      $("#ciWhere").textContent = `${path}:${line}`;
      el.innerHTML = d.lines.length ? d.lines.map((l) => `<span class="${l.n === d.hit ? "hit" : ""}"><i>${+l.n}</i>${esc(l.t) || " "}</span>`).join("") : esc(f.code);
      $$(".ci-path button").forEach((b) => b.classList.toggle("on", b.dataset.see === path && +b.dataset.line === +line));
    } catch (e) { el.textContent = f.code; }
  }

  function does() {
    const m = D.map, parts = m.parts || [], days = m.busy_days || [], top = Math.max(1, ...days.map((d) => d[1]));
    return `<div class="ci-grid"><section class="ci-card s7"><h3><i class="bi bi-chat-square-text"></i> What it does</h3>${(m.story || []).map((s) => `<p>${esc(s)}</p>`).join("")}
        ${(m.langs || []).length ? `<div class="ci-langs">${m.langs.map((l, i) => `<i style="width:${100 * l[1] / m.total_lines}%;--k:${i}" data-tip="${esc(l[0])}: ${l[1]} lines"></i>`).join("")}</div><p class="ci-muted">${m.langs.map((l) => `${esc(l[0])} ${Math.round(100 * l[1] / m.total_lines)}%`).join(", ")}. ${m.total_lines.toLocaleString()} lines in ${m.total_files.toLocaleString()} files.</p>` : ""}</section>
      <section class="ci-card s5"><h3><i class="bi bi-people"></i> What it knows about people</h3>${Object.keys(m.personal || {}).length ? `<ul class="ci-pers">${Object.entries(m.personal).map(([k, v]) => `<li><b>${esc(k)}</b><small>in ${esc(v.join(", "))}</small></li>`).join("")}</ul>` : `<p class="ci-muted">The box saw no records about people.</p>`}</section>
      <section class="ci-card"><h3><i class="bi bi-diagram-3"></i> How it hangs together</h3>${map()}<div id="ciPart">${part(parts[0])}</div></section>
      ${days.length > 1 ? `<section class="ci-card s5"><h3><i class="bi bi-calendar3"></i> When it was built</h3><div class="ci-days">${days.map((d, i) => `<i style="height:${Math.max(4, 100 * d[1] / top)}%;--i:${i}" data-tip="${esc(d[0])}: ${n1(d[1], "commit")}"></i>`).join("")}</div><p class="ci-muted d-flex justify-content-between"><span>${esc(days[0][0])}</span><span>commits a month</span><span>${esc(days[days.length - 1][0])}</span></p></section>` : ""}
      <section class="ci-card ${days.length > 1 ? "s7" : ""}"><h3><i class="bi bi-signpost-split"></i> Its addresses</h3><input class="form-control form-control-sm mb-2" type="search" data-look="routes" placeholder="Find an address" aria-label="Find an address"><div class="ci-tall" id="ciRoutes">${routes("")}</div></section>
      <section class="ci-card"><h3><i class="bi bi-file-earmark-code"></i> What each file is for</h3><input class="form-control form-control-sm mb-2" type="search" data-look="files" placeholder="Find a file" aria-label="Find a file"><div class="ci-tall" id="ciFiles">${files("")}</div></section></div>`;
  }
  function part(p) {
    if (!p) return "";
    return `<div class="ci-part"><div><h4>${esc(p.key)}</h4>${p.doc ? `<p>${esc(p.doc)}</p>` : ""}${p.does.length ? `<p><b>People can</b> ${esc(p.does.join(", "))}.</p>` : ""}${p.models.length ? `<p><b>Keeps</b> ${esc(p.models.join(", "))}.</p>` : ""}${p.uses.length ? `<p><b>Uses</b> ${esc(p.uses.join(", "))}.</p>` : ""}</div>
      <div><h4>Why it is there</h4>${p.why.length ? `<ol class="ci-why">${p.why.map((w) => `<li><b>${esc(w.text)}</b><small>${esc(day(w.when))}</small></li>`).join("")}</ol><p class="ci-muted">From what was written in Git: ${n1(p.commits, "commit")} since ${esc(day(p.since))}.</p>` : `<p class="ci-muted">Git says nothing about it. A sentence in the commit message (“Let members report a fault”) is what stands here.</p>`}</div></div>`;
  }
  const routes = (q) => { const r = (D.map.routes || []).filter((x) => !q || (x.url + x.fn).toLowerCase().includes(q)); return r.length ? `<table class="ci-t"><tbody>${r.slice(0, 200).map((x) => `<tr><td><code>${esc(x.url)}</code></td><td>${esc(x.fn)}</td><td>${x.guarded ? `<i class="bi bi-lock-fill ok"></i> signed in` : `<i class="bi bi-unlock"></i> open`}${x.writes ? ", changes data" : ""}</td></tr>`).join("")}</tbody></table>${r.length > 200 ? `<p class="ci-muted">${r.length - 200} more: search for them.</p>` : ""}` : `<p class="ci-muted">No addresses found.</p>`; };
  const files = (q) => { const r = (D.map.files || []).filter((x) => !q || (x.path + x.says).toLowerCase().includes(q)); return `<table class="ci-t"><tbody>${r.slice(0, 200).map((x) => `<tr><td><code>${esc(x.path)}</code></td><td>${esc(x.says)}</td><td class="text-end">${x.lines}</td></tr>`).join("")}</tbody></table>`; };

  function live() {
    const l = D.live, t = l ? l.tests || [] : [];
    return `<div class="ci-grid"><section class="ci-card s5"><h3><i class="bi bi-door-open"></i> Try to break in</h3><p>The box visits your running app the way a stranger would: it looks for private files, error pages, open staff pages, and fields that let scripts or SQL through.</p>
        <p class="ci-muted">Only this app, only from inside the box, only by opening pages, at most 420 times. It leaves out links that sign out, delete, send or pay, and addresses that change data as far as your code shows. What it finds in a private file is not kept.</p><div id="ciKn"></div></section>
      <section class="ci-card s7"><h3><i class="bi bi-list-check"></i> ${l ? `${esc(l.app)}, ${esc(ago(l.at))}` : "What it tries"}</h3>${t.length ? `<ul class="ci-tests">${t.map((x, i) => `<li class="${x.ok ? "ok" : "bad"}" style="--i:${i}"><i class="bi ${x.ok ? "bi-shield-check" : "bi-shield-x"}" aria-hidden="true"></i><b>${esc(x.name)}</b><small>${esc(x.note)}</small><span>${x.ok ? "held" : "open"}</span></li>`).join("")}</ul>${open().some((f) => f.source === "live") ? `<button class="btn btn-sm btn-light" type="button" data-set="source" data-v="live">Show what it found</button>` : ""}` : `<p class="ci-muted">Not tried yet.${hasApps ? "" : " First run this project as a web app on the box."}</p>`}</section></div>`;
  }
  function libs() {
    const l = D.map.libs || {}, bad = open().filter((f) => f.source === "library");
    return `<div class="ci-grid"><section class="ci-card s7"><h3><i class="bi bi-box-seam"></i> Libraries with known holes</h3>${bad.length ? `<ul class="ci-list">${bad.map(row).join("")}</ul>` : `<p class="ci-muted">${l.say ? esc(l.say === "switched off" ? "The question to OSV.dev is switched off." : l.say) : l.libs ? "None. The box asks again every week." : "The project has no list of libraries the box can read (requirements.txt, package-lock.json, …)."}</p>`}
      ${l.open ? `<div class="alert alert-warning mt-2 mb-0">${n1(l.open, "library has", "libraries have")} no fixed version, so the box cannot say whether they have holes. Write them as <code>name==1.2.3</code>.</div>` : ""}</section>
      <section class="ci-card s5"><h3><i class="bi bi-list-ul"></i> All ${l.libs || 0}</h3><div class="ci-tall"><table class="ci-t"><tbody>${(l.list || []).map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.version || "any version")}</td><td class="ci-muted">${esc(x.eco)}</td></tr>`).join("")}</tbody></table></div></section></div>`;
  }
  const TABS = [["over", "bi-speedometer2", "Overview", overview], ["spots", "bi-bug", "Weak spots", spots], ["does", "bi-diagram-3", "What your code does", does], ["live", "bi-door-open", "Break-in test", live], ["libs", "bi-box-seam", "Libraries", libs]];
  function draw() {
    $("#ciTabs").innerHTML = TABS.map(([k, i, l]) => `<button type="button" data-tab="${k}" class="${S.tab === k ? "on" : ""}"${S.tab === k ? ` aria-current="page"` : ""}><i class="bi ${i}" aria-hidden="true"></i> ${l}${k === "spots" ? ` <span class="n">${open().length}</span>` : ""}</button>`).join("");
    const p = $("#ciPage"); p.innerHTML = D.at || S.tab === "live" ? TABS.find((t) => t[0] === S.tab)[3]() : `<div class="ci-card ci-none"><i class="bi bi-hourglass-split"></i><p>The first look is on its way.</p></div>`;
    if (!calm) { p.classList.remove("ci-in"); void p.offsetWidth; p.classList.add("ci-in"); }
    if (S.tab === "live" && $("#ciKn") && D.may) $("#ciKn").append($("#ciKnock").content.cloneNode(true));
    if (S.tab === "spots") show(); idle();
  }
  function show() { const f = D.findings.find((x) => x.id === S.f); if (f && f.source === "code") code(f, f.path, f.line); }
  function pick(id) {
    S.f = id; if (id) { const f = D.findings.find((x) => x.id === id); if (f) S.state = f.status; }
    if (S.tab !== "spots") { S.tab = "spots"; draw(); } else { $("#ciDetail").innerHTML = detail(); $(".ci-split").classList.toggle("has", !!id); $$(".ci-list li").forEach((li) => li.classList.toggle("on", $("button", li).dataset.f === id)); show(); }
    history.replaceState(null, "", id ? "#f=" + id : "#tab=spots");
    if (id && innerWidth < 1000) $("#ciDetail").scrollIntoView({ block: "start" });
  }
  function post(fields) {
    const f = $("#ciForm").content.cloneNode(true).querySelector("form");
    fields.forEach(([k, v]) => { const i = document.createElement("input"); i.type = "hidden"; i.name = k; i.value = v; f.append(i); });
    document.body.append(f); f.submit();
  }
  function accept(id) {
    const box = $(".ci-do"); if (!box) return;
    box.innerHTML = `<label class="form-label w-100">Why is it all right here?<input class="form-control form-control-sm" id="ciWhy" maxlength="300" placeholder="This page is for the home network only"></label><button class="btn btn-sm btn-primary" type="button" data-accept2="${esc(id)}">Accept it</button><button class="btn btn-sm btn-light" type="button" data-f="${esc(id)}">Cancel</button>`;
    $("#ciWhy").focus();
  }
  async function askAi(id, b) {
    b.disabled = true; $("#ciAi").innerHTML = `<div class="ci-ai"><span class="spinner-border spinner-border-sm"></span> The AI reads it. The box's own AI can take a minute or two.</div>`;
    const fd = new FormData($("#ciForm").content.querySelector("form"));
    let d; try { d = await (await fetch(`f/${encodeURIComponent(id)}/explain/`, { method: "POST", body: fd })).json(); } catch (e) { d = { error: "No answer. Try again." }; }
    const f = D.findings.find((x) => x.id === id); if (f && d.text) f.ai = d.text;
    if (S.f === id && $("#ciAi")) { const el = document.createElement("div"); el.className = "ci-ai" + (d.text ? "" : " bad"); el.textContent = d.text || d.error; $("#ciAi").replaceChildren(el); b.disabled = false; }
  }
  const busy = () => ["running", "waiting"].includes(D.progress.state);
  const idle = () => $$("[data-idle]").forEach((b) => { b.disabled = busy(); });
  function hero() {
    const on = busy(), items = on && D.progress.state === "running" ? D.progress.blips || [] : open();
    radar($("#ciRadar"), items, D.areas, on);
    $("#ciScore").innerHTML = ring(D.score, D.grade, 132);
    $("#ciHead").textContent = D.score == null ? "First look" : HEAD[D.grade];
    $("#ciSub").textContent = D.at ? `Version ${D.sha}, looked at ${ago(D.at)}.` : "The box reads your code. It does not run it.";
    $("#ciCounts").innerHTML = counts(D.counts || {});
    const l = $("#ciLive"); l.hidden = !on;
    if (on) l.innerHTML = `<b>${esc(D.progress.title)}</b><ol>${(D.progress.stages || []).map((s, i) => `<li class="${i < D.progress.at ? "ok" : i === D.progress.at ? "run" : ""}"><i class="bi ${i < D.progress.at ? "bi-check-circle-fill" : i === D.progress.at ? "bi-radar" : "bi-circle"}" aria-hidden="true"></i>${esc(s)}${i === D.progress.at && D.progress.note ? `<small>${esc(D.progress.note)}</small>` : ""}</li>`).join("")}</ol>`;
  }
  async function poll() {
    if (!busy()) return;
    try { const r = await fetch("state.json"); if (r.ok) { const p = await r.json(), was = (D.progress.blips || []).length + ":" + D.progress.at + D.progress.state; D.progress = p; if (!p.state || p.state === "done" || p.state === "failed") return location.reload(); if (was !== (p.blips || []).length + ":" + p.at + p.state) hero(); } } catch (e) { /* the box is busy: ask again */ }
    setTimeout(poll, 1300);
  }
  function project(apps, aiKind) {
    D = JSON.parse($("#ciData").textContent); D.map = D.map || {}; D.progress = D.progress || {}; hasApps = apps; ai = aiKind; tooltip();
    const read = () => { const h = new URLSearchParams(location.hash.slice(1)); if (h.get("f") && D.findings.some((x) => x.id === h.get("f"))) { S.f = h.get("f"); S.tab = "spots"; S.state = D.findings.find((x) => x.id === S.f).status; } else if (TABS.some((t) => t[0] === h.get("tab"))) S.tab = h.get("tab"); };
    read(); hero(); draw(); countUp($(".ci-hero")); poll();
    window.addEventListener("hashchange", () => { read(); draw(); });
    const act = (e) => {
      const t = e.target.closest("[data-tab],[data-f],[data-set],[data-level],[data-area],[data-path],[data-part],[data-fix],[data-accept],[data-accept2],[data-reopen],[data-ai],[data-see],[data-more]"); if (!t || t.disabled) return; const d = t.dataset;
      const go = (o) => { Object.assign(S, { level: "", area: "", source: "", path: "", text: "", state: "open", f: "", tab: "spots", more: 60 }, o); history.replaceState(null, "", "#tab=spots"); draw(); $("#ciTabs").scrollIntoView({ block: "nearest" }); };
      if ("see" in d) { const f = D.findings.find((x) => x.id === S.f); if (f) code(f, d.see, d.line); }
      else if ("tab" in d) { S.tab = d.tab; history.replaceState(null, "", "#tab=" + d.tab); draw(); $("#ciTabs").scrollIntoView({ block: "nearest" }); }
      else if ("fix" in d) { t.disabled = true; post([["a", "fix"], ...d.fix.split(",").map((i) => ["id", i])]); }
      else if ("accept" in d) accept(d.accept);
      else if ("accept2" in d) { const w = $("#ciWhy"); if (!w.value.trim()) return w.focus(); post([["a", "ignore"], ["id", d.accept2], ["reason", w.value]]); }
      else if ("reopen" in d) post([["a", "reopen"], ["id", d.reopen]]);
      else if ("ai" in d) askAi(d.ai, t);
      else if ("f" in d) pick(d.f);
      else if ("set" in d) { if (S.tab !== "spots") go({ [d.set]: d.v }); else { S[d.set] = d.v; S.more = 60; draw(); } }
      else if ("level" in d) go({ level: d.level }); else if ("area" in d) go({ area: d.area }); else if ("path" in d) go({ path: d.path });
      else if ("part" in d) { $("#ciPart").innerHTML = part((D.map.parts || []).find((p) => p.key === d.part)); $$(".ci-map .pt").forEach((g) => g.classList.toggle("on", g === t)); }
      else if ("more" in d) { S.more += 60; $("#ciRows").innerHTML = list(picked()); }
    };
    $("#ci").addEventListener("click", act);
    $("#ci").addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.closest("svg [role=button]")) { e.preventDefault(); act(e); } });
    $("#ci").addEventListener("input", (e) => { const q = e.target.value.toLowerCase(); if (e.target.id === "ciFind") { S.text = e.target.value; S.more = 60; $("#ciRows").innerHTML = list(picked()); } else if (e.target.dataset.look === "routes") $("#ciRoutes").innerHTML = routes(q); else if (e.target.dataset.look === "files") $("#ciFiles").innerHTML = files(q); });
  }

  // ------------------------------------------------------------ all projects
  function spark(v) {
    if (v.length < 2) return "";
    const p = v.map((s, i) => `${i ? "L" : "M"}${(2 + 96 * i / (v.length - 1)).toFixed(1)} ${(26 - 22 * s / 100).toFixed(1)}`).join("");
    return `<svg class="ci-spark" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"><path pathLength="1" d="${p}"/></svg>`;
  }
  function index() {
    const el = $("#ciData"); if (!el || !$("#ciRadar")) return;
    D = JSON.parse(el.textContent); tooltip();
    const t = D.total, bad = t.critical + t.high, looked = D.cards.filter((c) => c.score != null).length;
    radar($("#ciRadar"), D.worst.map((w) => ({ ...w, path: w.repo + ": " + w.path })), D.areas, D.cards.some((c) => c.busy));
    $("#ciHead").textContent = !looked ? "No project looked at yet" : bad ? `${n1(bad, "serious weak spot")} in ${n1(looked, "project")}` : `${n1(looked, "project")}, nothing serious open`;
    $("#ciSub").textContent = "The nearer to the middle, the more dangerous. The box looks after every push.";
    $("#ciCounts").innerHTML = counts(t); $$("#ciCounts button").forEach((b) => { b.disabled = true; });
    $("#ciCards").innerHTML = D.cards.map((c, i) => `<a class="ci-card ci-proj" style="--i:${i}" href="/codesec/${encodeURIComponent(c.name)}/">${ring(c.score, c.grade, 84)}<span class="grow"><b>${esc(c.name)}</b><small>${c.busy ? "looking now…" : c.at ? `looked at ${ago(c.at)}` : "not looked at yet"}</small><span class="ci-mini">${LV.slice(0, 4).filter((l) => (c.counts || {})[l]).map((l) => `<span class="${l}" data-tip="${c.counts[l]} ${l}"><i class="bi ${ICON[l]}"></i>${c.counts[l]}</span>`).join("")}</span></span>${spark(c.trend)}</a>`).join("");
    const w = D.worst.slice(0, 8);
    $("#ciWorst").innerHTML = `<h3><i class="bi bi-1-circle"></i> The most dangerous, over all projects</h3>${w.length ? `<ul class="ci-list">${w.map((f) => `<li class="${f.level}"><a href="/codesec/${encodeURIComponent(f.repo)}/#f=${esc(f.id)}"><span class="ci-bar"></span><span class="grow"><b>${esc(f.title)}</b><small>${esc(f.repo)}: ${esc(place(f))}</small></span>${lv(f.level)}</a></li>`).join("")}</ul>` : `<div class="ci-none"><i class="bi bi-shield-check"></i><b>Nothing serious is open</b></div>`}`;
    countUp(document); $("#ciRadar").addEventListener("click", (e) => { const b = e.target.closest("[data-f]"), f = b && D.worst.find((x) => x.id === b.dataset.f); if (f) location.href = `/codesec/${encodeURIComponent(f.repo)}/#f=${encodeURIComponent(f.id)}`; });
    if (D.cards.some((c) => c.busy)) setTimeout(() => location.reload(), 9000);
  }
  return { project, index };
})();
