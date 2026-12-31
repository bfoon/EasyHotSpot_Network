/* EasyOffice Sheets: the spreadsheet editor. Formulas (formula.js), formats, charts, pivot tables, filters, quick analysis.
   The grid draws only what is on screen (four panes for frozen rows and columns); the file is saved as JSON in Files. */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  const F = window.OXF, ref = F.ref, colName = F.colName;
  const FID = B.file.id, RO = !B.can_edit;
  let REV = B.file.rev; window.EHSREV = (r) => { REV = r; };       // the desktop app sent what was written without the box
  const DW = 100, DH = 24, HW = 46, HH = 24;
  const book = normalize(B.content || {});
  const eng = new F.Book(book);
  let si = Math.min(+book.active || 0, book.sheets.length - 1);
  const sh = () => book.sheets[si];

  function blankSheet(name) { return { id: OX.uid("s"), name, cells: {}, colw: {}, rowh: {}, freeze: { r: 0, c: 0 }, merges: [], charts: [], cf: [], validation: {} }; }
  function normalize(c) {
    if (!Array.isArray(c.sheets) || !c.sheets.length) c.sheets = [blankSheet("Sheet1")];
    c.sheets.forEach((s, i) => {
      s.id = s.id || "s" + (i + 1); s.name = s.name || "Sheet" + (i + 1);
      ["cells", "colw", "rowh", "validation"].forEach((k) => (s[k] = s[k] && typeof s[k] === "object" ? s[k] : {}));
      ["merges", "charts", "cf"].forEach((k) => (s[k] = Array.isArray(s[k]) ? s[k] : []));
      s.freeze = s.freeze || { r: 0, c: 0 };
      s.charts.forEach((ch, k) => { ch.id = ch.id || OX.uid("c"); if (ch.x == null) { const g = F.range(ch.range) || { c2: 3, r1: 0 }; ch.x = 30 + (g.c2 + 1) * DW; ch.y = 10 + g.r1 * DH + k * 30; ch.w = 460; ch.h = 280; } });
    });
    c.v = 1; return c;
  }

  // ───────────────────────── state & geometry ─────────────────────────
  const S = { c: 0, r: 0, ac: 0, ar: 0, sel: { c1: 0, r1: 0, c2: 0, r2: 0 }, edit: null, nC: 26, nR: 120, hidden: new Set(),
    chart: null, clip: null, side: "", point: null, find: "" };
  let CX = [0], RY = [0], VW = 0, VH = 0, ext = null, cfCache = null, raf = 0;
  const scroll = $("#xsScroll"), view = $("#xsView"), space = $("#xsSpace"), editEl = $("#xsEdit"), keyEl = $("#xsKey"),
    fbar = $("#xsFormula"), nameBox = $("#xsName"), side = $("#xsSide");
  const panes = {}; $$(".xs-pane", view).forEach((p) => (panes[p.dataset.p] = { el: p, layer: $(".xs-layer", p) }));
  const heads = {}; $$(".xs-head", view).forEach((h) => (heads[h.dataset.h] = h));
  const corner = $(".xs-corner", view);

  const cw = (c) => { const w = sh().colw[colName(c)]; return w != null ? +w : DW; };
  const rh = (r) => (S.hidden.has(r) ? 0 : sh().rowh[r + 1] != null ? +sh().rowh[r + 1] : DH);
  function extent() {
    if (ext) return ext;
    let c = -1, r = -1;
    for (const k in sh().cells) { const p = F.split(k); if (p) { if (p[0] > c) c = p[0]; if (p[1] > r) r = p[1]; } }
    sh().charts.forEach((ch) => { c = Math.max(c, colAtRaw(ch.x + ch.w)); r = Math.max(r, rowAtRaw(ch.y + ch.h)); });
    return (ext = { c, r });
  }
  const colAtRaw = (x) => Math.floor(x / DW), rowAtRaw = (y) => Math.floor(y / DH);
  function layout() {
    const e = extent();
    S.nC = Math.min(702, Math.max(S.nC, e.c + 12, S.c + 6, 26)); S.nR = Math.min(100000, Math.max(S.nR, e.r + 60, S.r + 30, 120));
    CX = [0]; for (let c = 0; c < S.nC; c++) CX.push(CX[c] + cw(c));
    RY = [0]; for (let r = 0; r < S.nR; r++) RY.push(RY[r] + rh(r));
    space.style.width = HW + CX[S.nC] + "px"; space.style.height = HH + RY[S.nR] + "px";
  }
  const colAt = (x) => { let lo = 0, hi = S.nC - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (CX[m] <= x) lo = m; else hi = m - 1; } return lo; };
  const rowAt = (y) => { let lo = 0, hi = S.nR - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (RY[m] <= y) lo = m; else hi = m - 1; } return lo; };
  const fz = () => ({ c: Math.min(+sh().freeze.c || 0, S.nC - 1), r: Math.min(+sh().freeze.r || 0, S.nR - 1) });
  function sizeView() {
    VW = scroll.clientWidth; VH = scroll.clientHeight;
    view.style.width = VW + "px"; view.style.height = VH + "px";
    draw();
  }
  new ResizeObserver(sizeView).observe(scroll);

  // ───────────────────────── values & looks ─────────────────────────
  const cell = (c, r, s) => (s || sh()).cells[ref(c, r)];
  const val = (c, r) => eng.get(si, c, r);
  function shown(c, r) {
    const x = cell(c, r); if (!x) return "";
    const v = val(c, r);
    return F.format(v, (x.s || {}).fmt);
  }
  function mergeMaps() {
    const top = {}, covered = new Set();
    sh().merges.forEach((m) => { const g = F.range(m); if (!g) return; top[ref(g.c1, g.r1)] = g; for (let r = g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) if (c !== g.c1 || r !== g.r1) covered.add(ref(c, r)); });
    return { top, covered };
  }
  let MM = mergeMaps();
  const mergeOf = (c, r) => { for (const k in MM.top) { const g = MM.top[k]; if (c >= g.c1 && c <= g.c2 && r >= g.r1 && r <= g.r2) return g; } return null; };

  // conditional formatting: rules with their ranges, worked out once per recalculation
  function cfPrep() {
    if (cfCache) return cfCache;
    cfCache = sh().cf.map((rule) => {
      const g = F.range(rule.range); if (!g) return null;
      const nums = [], counts = new Map();
      for (let r = g.r1; r <= Math.min(g.r2, g.r1 + 5000); r++) for (let c = g.c1; c <= g.c2; c++) {
        const v = val(c, r); if (typeof v === "number") nums.push(v);
        if (v !== null && v !== "") { const k = String(v).toLowerCase(); counts.set(k, (counts.get(k) || 0) + 1); }
      }
      const sorted = nums.slice().sort((a, b) => b - a);
      return { rule, g, min: Math.min(...nums), max: Math.max(...nums), avg: nums.length ? nums.reduce((a, b) => a + b, 0) / nums.length : 0,
        top: sorted[Math.min(sorted.length, +rule.value || 10) - 1], bottom: sorted.slice().reverse()[Math.min(sorted.length, +rule.value || 10) - 1], counts };
    }).filter(Boolean);
    return cfCache;
  }
  function cfFor(c, r, v) {
    let out = null;
    for (const x of cfPrep()) {
      const g = x.g, rule = x.rule;
      if (c < g.c1 || c > g.c2 || r < g.r1 || r > g.r2) continue;
      const n = typeof v === "number" ? v : null, a = +rule.value, b = +rule.value2;
      let hit = false;
      switch (rule.type) {
        case "gt": hit = n !== null && n > a; break; case "lt": hit = n !== null && n < a; break;
        case "eq": hit = v !== null && String(v).toLowerCase() === String(rule.value).toLowerCase(); break;
        case "between": hit = n !== null && n >= Math.min(a, b) && n <= Math.max(a, b); break;
        case "text": hit = v !== null && String(v).toLowerCase().includes(String(rule.value).toLowerCase()); break;
        case "dup": hit = v !== null && v !== "" && x.counts.get(String(v).toLowerCase()) > 1; break;
        case "top": hit = n !== null && n >= x.top; break; case "bottom": hit = n !== null && n <= x.bottom; break;
        case "above": hit = n !== null && n > x.avg; break; case "below": hit = n !== null && n < x.avg; break;
        case "blank": hit = v === null || v === ""; break;
        case "scale": if (n !== null && x.max > x.min) { const t = (n - x.min) / (x.max - x.min); out = Object.assign(out || {}, { bg: scaleColor(t, rule.style && rule.style.reverse) }); } continue;
        case "bar": if (n !== null && x.max > 0) out = Object.assign(out || {}, { bar: Math.max(0, n) / x.max, barc: (rule.style && rule.style.bg) || "#257de0" }); continue;
      }
      if (hit) out = Object.assign(out || {}, rule.style || {});
    }
    return out;
  }
  const okColor = (v) => /^#[0-9a-f]{3,8}$/i.test(v) || /^rgb\(\d{1,3},\d{1,3},\d{1,3}\)$/.test(v);
  function scaleColor(t, rev) {          // red → amber → green (reversed: green is low)
    if (rev) t = 1 - t;
    const A = [248, 113, 113], M = [253, 224, 71], Z = [74, 222, 128];
    const mix = (p, q, k) => p.map((v, i) => Math.round(v + (q[i] - v) * k));
    const c = t < 0.5 ? mix(A, M, t * 2) : mix(M, Z, (t - 0.5) * 2);
    return `rgb(${c[0]},${c[1]},${c[2]})`;
  }

  // ───────────────────────── drawing ─────────────────────────
  function draw() { if (!raf) raf = requestAnimationFrame(render); }
  function render() {
    raf = 0;
    if (!VW) return;
    const f = fz(), FW = CX[f.c], FH = RY[f.r], sx = scroll.scrollLeft, sy = scroll.scrollTop;
    if (sy + VH > HH + RY[S.nR] - 300 && S.nR < 100000) { S.nR += 200; layout(); }
    if (sx + VW > HW + CX[S.nC] - 200 && S.nC < 702) { S.nC += 10; layout(); }
    const bodyW = VW - HW - FW, bodyH = VH - HH - FH;
    const box = (el, x, y, w, h) => { el.style.cssText = `left:${x}px;top:${y}px;width:${Math.max(0, w)}px;height:${Math.max(0, h)}px`; };
    box(panes.tl.el, HW, HH, FW, FH); box(panes.tr.el, HW + FW, HH, bodyW, FH);
    box(panes.bl.el, HW, HH + FH, FW, bodyH); box(panes.br.el, HW + FW, HH + FH, bodyW, bodyH);
    panes.tl.el.classList.toggle("fz-c", f.c > 0); panes.bl.el.classList.toggle("fz-c", f.c > 0);
    box(heads.cf, HW, 0, FW, HH); box(heads.cs, HW + FW, 0, bodyW, HH); box(heads.rf, 0, HH, HW, FH); box(heads.rs, 0, HH + FH, HW, bodyH);
    box(corner, 0, 0, HW, HH);
    const cE = colAt(FW + sx + bodyW), rE = rowAt(FH + sy + bodyH);
    const firstC = Math.max(f.c, colAt(FW + sx)), firstR = Math.max(f.r, rowAt(FH + sy));
    paint(panes.br, firstC, cE, firstR, rE, CX[f.c] + sx, RY[f.r] + sy, true);
    paint(panes.tr, firstC, cE, 0, f.r - 1, CX[f.c] + sx, 0);
    paint(panes.bl, 0, f.c - 1, firstR, rE, 0, RY[f.r] + sy);
    paint(panes.tl, 0, f.c - 1, 0, f.r - 1, 0, 0);
    // the panes start at the frozen line, so their origin is CX[f.c] (+ scroll)
    headers(heads.cs, firstC, cE, CX[f.c] + sx, true); headers(heads.cf, 0, f.c - 1, 0, true);
    headers(heads.rs, firstR, rE, RY[f.r] + sy, false); headers(heads.rf, 0, f.r - 1, 0, false);
    const ch = $("#xsCharts"); ch.style.transform = `translate(${-(CX[f.c] + sx)}px,${-(RY[f.r] + sy)}px)`;
    if (S.edit) placeEditor();
  }
  function paint(p, c0, c1, r0, r1, ox, oy) {
    if (c1 < c0 || r1 < r0) { p.layer.innerHTML = ""; return; }
    const out = [], s = sh();
    // grid lines
    for (let c = c0; c <= c1 + 1; c++) out.push(`<div class="xs-g" style="left:${CX[c] - ox - 1}px;top:0;width:1px;height:100%"></div>`);
    for (let r = r0; r <= r1 + 1; r++) if (r >= S.nR || rh(r) || r === r1 + 1) out.push(`<div class="xs-g" style="top:${RY[Math.min(r, S.nR)] - oy - 1}px;left:0;height:1px;width:100%"></div>`);
    const filt = s.filter ? F.range(s.filter.range) : null;
    const drawn = new Set();
    const one = (c, r, g) => {
      const k = ref(c, r);
      if (drawn.has(k)) return; drawn.add(k);
      const x = s.cells[k], cfS = x || cfPrep().length ? cfFor(c, r, x ? val(c, r) : null) : null;
      const isHeadF = filt && r === filt.r1 && c >= filt.c1 && c <= filt.c2;
      const vd = validationOf(c, r);
      if (!x && !cfS && !isHeadF && !(vd && c === S.c && r === S.r)) return;
      const st = Object.assign({}, (x && x.s) || {}, cfS || {});
      ["bg", "c", "barc"].forEach((k) => { if (st[k] && !okColor(st[k])) delete st[k]; });
      const v = x ? val(c, r) : null;
      let left = CX[c] - ox, top = RY[r] - oy, w = cw(c), h = rh(r);
      if (g) { w = CX[g.c2 + 1] - CX[g.c1]; h = RY[g.r2 + 1] - RY[g.r1]; }
      if (!h || !w) return;
      let text = x ? F.format(v, st.fmt) : "";
      const isNum = typeof v === "number", isErr = F.isErr(v) || (typeof v === "string" && x && x.f && /^#[A-Z/0!?]+[!?A]?$/.test(v));
      let cls = "xc", spill = false;
      const al = st.al || (isNum ? "right" : typeof v === "boolean" || isErr ? "center" : "left");
      cls += al === "right" ? " rt" : al === "center" ? " ctr" : " lf";
      if (st.wrap) cls += " wrap";
      if (isErr) cls += " err";
      if (st.bd) cls += " bd";
      if (S.glow && S.glow.name === s.name && S.glow.cells.has(ref(c, r))) cls += " glow";
      // long text runs over empty neighbours, like in Excel
      if (!g && !st.wrap && typeof v === "string" && al === "left" && text.length * 7 > w) {
        let c2 = c + 1, extra = 0;
        while (c2 < S.nC && extra < 1600 && !s.cells[ref(c2, r)] && !MM.covered.has(ref(c2, r)) && text.length * 7 > w + extra) { extra += cw(c2); c2++; }
        if (extra) { w += extra; spill = true; }
      }
      if (isNum && !st.wrap && text.length * 7.2 > w - 6 && !g) text = "#".repeat(Math.max(1, Math.floor((w - 6) / 7.2)));
      let css = `left:${left}px;top:${top}px;width:${w}px;height:${h}px;`;
      if (st.bg) css += `background:${st.bg};`; else if (spill) cls += " spill";
      if (st.c) css += `color:${st.c};`;
      if (st.b) css += "font-weight:700;"; if (st.i) css += "font-style:italic;";
      if (st.u || st.st) css += `text-decoration:${st.u ? "underline " : ""}${st.st ? "line-through" : ""};`;
      if (st.fs) css += `font-size:${+st.fs}px;`;
      if (g) css += "z-index:1;background:" + (st.bg || "#fff") + ";";
      let inner = /^https?:\/\/\S+$/.test(text) ? `<a>${esc(text)}</a>` : esc(text);
      if (st.bar !== undefined) inner = `<span class="bar" style="width:calc(${Math.round(st.bar * 100)}% - 4px);background:${st.barc}"></span>` + inner;
      if (x && x.n) inner += `<span class="note" title="${esc(x.n)}"></span>`;
      if (isHeadF) { const on = s.filter.cols && s.filter.cols[c - filt.c1]; inner += `<span class="fbtn ${on ? "on" : ""}" data-filter="${c}"><i class="bi bi-funnel${on ? "-fill" : ""}"></i></span>`; }
      else if (vd && c === S.c && r === S.r && !RO) inner += `<span class="dd"><i class="bi bi-caret-down-fill"></i></span>`;
      out.push(`<div class="${cls}" style="${css}">${inner}</div>`);
    };
    for (const k in MM.top) {            // merged cells that reach into this pane
      const g = MM.top[k];
      if (g.c2 >= c0 && g.c1 <= c1 && g.r2 >= r0 && g.r1 <= r1) one(g.c1, g.r1, g);
    }
    for (let r = r0; r <= r1; r++) {
      if (!rh(r)) continue;
      for (let c = c0; c <= c1; c++) { const k = ref(c, r); if (MM.covered.has(k) || MM.top[k]) continue; one(c, r, null); }
    }
    // spilled text that starts left of the pane
    const lo = c0 >= fz().c ? fz().c : 0;
    for (let r = r0; r <= r1; r++) { if (!rh(r)) continue; for (let c = c0 - 1; c >= Math.max(lo, c0 - 8); c--) { const x = sh().cells[ref(c, r)]; if (x) { if (typeof val(c, r) === "string") one(c, r, null); break; } } }
    // selection, references being typed, the clipboard
    const rect = (g, cls, extra) => {
      const L = CX[g.c1] - ox, T = RY[g.r1] - oy, W = CX[g.c2 + 1] - CX[g.c1], H = RY[g.r2 + 1] - RY[g.r1];
      out.push(`<div class="${cls}" style="left:${L - 1}px;top:${T - 1}px;width:${W + 1}px;height:${H + 1}px;${extra || ""}"></div>`);
    };
    const sel = S.sel, multi = sel.c1 !== sel.c2 || sel.r1 !== sel.r2;
    if (!S.chart) {
      if (multi) rect(sel, "xs-sel");
      const g = mergeOf(S.c, S.r) || { c1: S.c, r1: S.r, c2: S.c, r2: S.r };
      rect(g, "xs-act");
      if (!RO && !S.edit) out.push(`<div class="xs-fill" data-fill style="left:${CX[sel.c2 + 1] - ox - 5}px;top:${RY[sel.r2 + 1] - oy - 5}px"></div>`);
    }
    if (S.filling) rect(S.filling, "xs-filling");
    if (S.clip && S.clip.si === si && S.clip.cut !== undefined) rect(S.clip.g, "xs-clip");
    if (S.edit && S.edit.refs) S.edit.refs.forEach((x, i) => rect(x, "xs-ref", `border-color:${OXC.PAL[i % 8]}`));
    p.layer.innerHTML = out.join("");
  }
  function headers(h, i0, i1, o, cols) {
    if (i1 < i0) { h.innerHTML = ""; return; }
    const out = [], sel = S.sel, all = sel.c1 === 0 && sel.c2 >= S.nC - 1 || sel.r1 === 0 && sel.r2 >= S.nR - 1;
    for (let i = i0; i <= i1; i++) {
      const on = cols ? i >= sel.c1 && i <= sel.c2 : i >= sel.r1 && i <= sel.r2;
      const full = cols ? sel.r1 === 0 && sel.r2 >= S.nR - 1 : sel.c1 === 0 && sel.c2 >= S.nC - 1;
      if (cols) { const L = CX[i] - o, W = cw(i); out.push(`<div class="xs-h ${on ? "on" : ""} ${on && full && !all ? "all" : ""}" style="left:${L}px;top:0;width:${W}px;height:${HH}px" data-col="${i}">${colName(i)}</div><div class="xs-rz" data-rzc="${i}" style="left:${L + W - 4}px"></div>`); }
      else { if (!rh(i)) continue; const T = RY[i] - o, H = rh(i); out.push(`<div class="xs-h ${on ? "on" : ""} ${on && full && !all ? "all" : ""}" style="top:${T}px;left:0;width:${HW}px;height:${H}px" data-row="${i}">${i + 1}</div><div class="xs-rz" data-rzr="${i}" style="top:${T + H - 4}px"></div>`); }
    }
    h.innerHTML = out.join("");
  }

  // ───────────────────────── charts on the sheet ─────────────────────────
  function chartData(ch, s) {
    const g = F.range(ch.range); if (!g) return { cats: [], series: [] };
    const sIdx = s == null ? si : s;
    const rows = [];
    for (let r = g.r1; r <= Math.min(g.r2, g.r1 + 400); r++) { if (sIdx === si && S.hidden.has(r)) continue; const row = []; for (let c = g.c1; c <= Math.min(g.c2, g.c1 + 12); c++) { const v = eng.get(sIdx, c, r); row.push(F.isErr(v) ? null : v); } rows.push(row); }
    const d = OXC.fromGrid(rows, { type: ch.type, byRow: ch.byRow });
    // categories that are dates or formatted numbers show as they do in the cells
    const fmt0 = ((book.sheets[sIdx].cells[ref(g.c1, g.r1 + 1)] || {}).s || {}).fmt;
    if (fmt0 && /date|time/.test(fmt0) && !ch.byRow) d.cats = d.cats.map((c) => (isNaN(+c) ? c : F.format(+c, fmt0)));
    return d;
  }
  function drawCharts() {
    const host = $("#xsCharts");
    const ids = new Set(sh().charts.map((c) => c.id));
    $$(".xs-chart", host).forEach((el) => { if (!ids.has(el.dataset.id)) el.remove(); });
    sh().charts.forEach((ch) => {
      let el = host.querySelector(`[data-id="${ch.id}"]`);
      if (!el) {
        el = document.createElement("div"); el.className = "xs-chart"; el.dataset.id = ch.id;
        el.innerHTML = `<div class="grip"></div><button class="menu" title="Chart options"><i class="bi bi-three-dots"></i></button><div class="body"></div><div class="rs"></div>`;
        host.appendChild(el); wireChart(el, ch);
      }
      el.classList.toggle("on", S.chart === ch.id);
      el.style.cssText = `left:${ch.x}px;top:${ch.y}px;width:${ch.w}px;height:${ch.h}px`;
      const d = chartData(ch);
      OXC.draw($(".body", el), { type: ch.type, title: ch.title, stacked: ch.stacked, cats: d.cats, series: d.series }, { w: ch.w - 16, h: ch.h - 16 });
    });
  }
  function wireChart(el, ch0) {
    const id = ch0.id, get = () => sh().charts.find((c) => c.id === id);
    const pick = () => { S.chart = id; $$(".xs-chart").forEach((x) => x.classList.toggle("on", x.dataset.id === id)); openSide("chart"); draw(); };
    el.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".menu")) return;
      e.stopPropagation(); pick();
      if (RO) return;
      const ch = get(), rs = e.target.classList.contains("rs"), x0 = e.clientX, y0 = e.clientY, a = { x: ch.x, y: ch.y, w: ch.w, h: ch.h };
      let moved = false;
      const mv = (ev) => {
        const dx = ev.clientX - x0, dy = ev.clientY - y0; if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (rs) { ch.w = Math.max(200, a.w + dx); ch.h = Math.max(140, a.h + dy); } else { ch.x = Math.max(0, a.x + dx); ch.y = Math.max(0, a.y + dy); }
        el.style.cssText = `left:${ch.x}px;top:${ch.y}px;width:${ch.w}px;height:${ch.h}px`;
        if (rs) { const d = chartData(ch); OXC.draw($(".body", el), { type: ch.type, title: ch.title, stacked: ch.stacked, cats: d.cats, series: d.series }, { w: ch.w - 16, h: ch.h - 16 }); }
      };
      const up = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); if (moved) { ch.anchor = ref(colAt(ch.x), rowAt(ch.y)); ext = null; changed(true); } };
      document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
    });
    $(".menu", el).onclick = (e) => {
      e.stopPropagation(); pick();
      OX.menu(e.currentTarget, [{ label: "Edit chart", icon: "bi-sliders", on: () => openSide("chart") },
        { label: "Show the numbers", icon: "bi-table", on: () => { const ch = get(), d = chartData(ch); OX.dialog({ title: ch.title || "Chart data", body: OXC.table(d), wide: true }); } },
        { label: "Copy as picture", icon: "bi-image", on: () => chartPng(get()) },
        { sep: 1 }, { label: "Delete chart", icon: "bi-trash", disabled: RO, on: () => { snap(); sh().charts = sh().charts.filter((c) => c.id !== id); S.chart = null; closeSide(); changed(true); } }], { right: true });
    };
  }
  async function chartPng(ch) {
    const el = $(`.xs-chart[data-id="${ch.id}"] svg`); if (!el) return;
    const xml = new XMLSerializer().serializeToString(el), img = new Image();
    const css = `<style>text{font-family:system-ui,sans-serif}.oxc-ax,.oxc-legend text{font-size:11px;fill:#6b7280}.oxc-title{font-size:13px;font-weight:700;fill:#1f2937}.oxc-grid line{stroke:#eceff1}.oxc-val{font-size:11px;fill:#374151;font-weight:600}.oxc-pct{font-size:11px;font-weight:700;fill:#fff}</style>`;
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml.replace(/<svg([^>]*)>/, `<svg$1 width="${ch.w * 2}" height="${ch.h * 2}">${css}`));
    await img.decode().catch(() => {});
    const cv = document.createElement("canvas"); cv.width = ch.w * 2; cv.height = ch.h * 2;
    const g = cv.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, cv.width, cv.height); g.drawImage(img, 0, 0, cv.width, cv.height);
    cv.toBlob(async (b) => {
      try { await navigator.clipboard.write([new ClipboardItem({ "image/png": b })]); OX.toast("Chart copied — paste it into a document or a chat", "ok"); }
      catch (e) { const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = (ch.title || "chart") + ".png"; a.click(); }
    });
  }

  // ───────────────────────── selection ─────────────────────────
  function select(c, r, extend) {
    c = Math.max(0, Math.min(c, 701)); r = Math.max(0, Math.min(r, 99999));
    if (!extend) { S.ac = c; S.ar = r; }
    S.c = c; S.r = r; S.chart = null;
    let g = { c1: Math.min(S.ac, c), r1: Math.min(S.ar, r), c2: Math.max(S.ac, c), r2: Math.max(S.ar, r) };
    // a selection that touches a merged cell takes all of it
    for (let k = 0; k < 4; k++) for (const key in MM.top) { const m = MM.top[key]; if (m.c2 >= g.c1 && m.c1 <= g.c2 && m.r2 >= g.r1 && m.r1 <= g.r2) g = { c1: Math.min(g.c1, m.c1), r1: Math.min(g.r1, m.r1), c2: Math.max(g.c2, m.c2), r2: Math.max(g.r2, m.r2) }; }
    S.sel = g;
    if (c >= S.nC - 3 || r >= S.nR - 3) layout();
    reveal(c, r); syncBar(); stats(); draw();
    $$(".xs-chart.on").forEach((x) => x.classList.remove("on"));
    if (S.side === "chart") closeSide();
  }
  function selectRange(g) { S.ac = g.c1; S.ar = g.r1; S.c = g.c1; S.r = g.r1; S.sel = Object.assign({}, g); S.chart = null; syncBar(); stats(); draw(); }
  function reveal(c, r) {
    const f = fz(); let sx = scroll.scrollLeft, sy = scroll.scrollTop;
    const bodyW = VW - HW - CX[f.c], bodyH = VH - HH - RY[f.r];
    if (c >= f.c) { const L = CX[c] - CX[f.c], R = CX[c + 1] - CX[f.c]; if (L < sx) sx = L; else if (R > sx + bodyW) sx = R - bodyW; }
    if (r >= f.r) { const T = RY[r] - RY[f.r], Bt = RY[r + 1] - RY[f.r]; if (T < sy) sy = T; else if (Bt > sy + bodyH) sy = Bt - bodyH; }
    if (sx !== scroll.scrollLeft) scroll.scrollLeft = Math.max(0, sx);
    if (sy !== scroll.scrollTop) scroll.scrollTop = Math.max(0, sy);
  }
  const selName = () => F.rangeName(S.sel);
  function syncBar() {
    nameBox.value = S.sel.c1 === S.sel.c2 && S.sel.r1 === S.sel.r2 || mergeOf(S.c, S.r) && F.rangeName(mergeOf(S.c, S.r)) === selName() ? ref(S.c, S.r) : selName();
    if (!S.edit) { const x = cell(S.c, S.r); fbar.value = x ? (x.f || rawText(x)) : ""; }
    const st = (cell(S.c, S.r) || {}).s || {};
    $$("#xsTools [data-a]").forEach((b) => {
      const a = b.dataset.a;
      b.classList.toggle("on", (["b", "i", "u", "st", "wrap"].includes(a) && !!st[a]) || (a.startsWith("al-") && st.al === a.slice(3)) ||
        (a === "filter" && !!sh().filter) || (a === "freeze" && (sh().freeze.r || sh().freeze.c)) || (a === "merge" && !!mergeOf(S.c, S.r)));
      if (RO && !["find", "analyze", "chart", "fx"].includes(a)) b.disabled = true;
    });
    $("#xsFmtName").textContent = FMT_NAMES[st.fmt || ""] || (st.fmt && st.fmt.startsWith("cur:") ? st.fmt.slice(4) : "General");
  }
  function rawText(x) {
    if (x.v === undefined || x.v === null) return "";
    const fm = (x.s || {}).fmt || "";
    if (typeof x.v === "number" && /date|time/.test(fm)) return F.format(x.v, fm);
    if (typeof x.v === "number" && fm.startsWith("pct")) return +(x.v * 100).toFixed(10) + "%";
    if (typeof x.v === "boolean") return x.v ? "TRUE" : "FALSE";
    return String(x.v);
  }
  const FMT_NAMES = { "": "General", "0": "Whole", "0.00": "Number", "#,##0": "1,000", "#,##0.00": "1,000.00", pct: "Percent", pct2: "Percent 0.00", date: "Date", time: "Time", datetime: "Date & time", text: "Text" };

  // status bar: what the selected numbers add up to (click one to copy it)
  const TIPS = ["Type = to start a formula; click cells to put them in it.", "Double-click the little square at the corner of the selection to fill down.",
    "F4 while typing a formula fixes a reference ($A$1).", "Alt+= adds up the numbers above.", "Ctrl+; puts today's date.", "Select a table and press ✨ Analyze.",
    "Ctrl+Arrow jumps to the end of your data.", "Right-click a row or column number to insert or delete.", "Drag a chart by its top edge; resize it from the corner."];
  function stats() {
    const g = S.sel, el = $("#xsStats");
    if ((g.c2 - g.c1 + 1) * (g.r2 - g.r1 + 1) < 2) { el.innerHTML = `<span class="tip"><i class="bi bi-lightbulb"></i> ${TIPS[Math.floor(Date.now() / 60000) % TIPS.length]}</span>`; return; }
    const nums = []; let count = 0;
    const r2 = Math.min(g.r2, extent().r), c2 = Math.min(g.c2, extent().c);
    for (let r = g.r1; r <= r2; r++) { if (S.hidden.has(r)) continue; for (let c = g.c1; c <= c2; c++) { const v = val(c, r); if (v !== null && v !== "") count++; if (typeof v === "number") nums.push(v); } }
    const fm = ((cell(S.c, S.r) || {}).s || {}).fmt;
    const show = (v) => F.format(v, fm && !/date|time/.test(fm) ? fm : (Math.abs(v) >= 1000 ? "#,##0.00" : ""));
    const items = nums.length ? [["Sum", nums.reduce((a, b) => a + b, 0)], ["Average", nums.reduce((a, b) => a + b, 0) / nums.length], ["Min", Math.min(...nums)], ["Max", Math.max(...nums)]] : [];
    el.innerHTML = items.map(([k, v]) => `<button data-copy="${v}" title="Click to copy">${k}: <b>${esc(show(v))}</b></button>`).join("") + `<button>Count: <b>${count}</b></button>`;
    $$("[data-copy]", el).forEach((b) => (b.onclick = () => { navigator.clipboard && navigator.clipboard.writeText(b.dataset.copy); OX.toast("Copied " + esc(b.textContent)); }));
  }

  // ───────────────────────── changes, undo, saving ─────────────────────────
  const undo = [], redo = [];
  function snap() { undo.push(JSON.stringify(book)); if (undo.length > 80) undo.shift(); redo.length = 0; }
  function restore(json) {
    const d = JSON.parse(json);
    book.sheets = normalize(d).sheets; si = Math.min(si, book.sheets.length - 1);
    changed(true); tabs();
  }
  function doUndo() { if (!undo.length) return OX.toast("Nothing to undo"); redo.push(JSON.stringify(book)); restore(undo.pop()); }
  function doRedo() { if (!redo.length) return; undo.push(JSON.stringify(book)); restore(redo.pop()); }
  let quiet = false;                                       // what comes from the box is not saved back
  function changed(structure) {
    ext = null; cfCache = null; eng.cache.clear();
    if (structure) { MM = mergeMaps(); applyFilter(); }
    eng.recalc(); layout(); drawCharts(); syncBar(); stats(); draw();
    if (!RO && !quiet) saver.dirty();
  }
  const saver = OX.saver({ status: $("#oxSave"), delay: 1000,
    save: async () => {
      book.active = si;
      const body = { content: book, rev: REV };
      const nm = $("#oxName").value.trim(); if (nm && nm !== B.file.name.replace(/\.ehsheet$/i, "")) body.name = nm;
      const d = await OX.api(`/files/office/api/${FID}/`, body);
      REV = d.rev; B.file.name = d.file.name; document.title = d.file.name.replace(/\.ehsheet$/i, "") + " · Sheets";
    },
    conflict: (e) => OX.conflict(e, () => { window.onbeforeunload = null; location.reload(); }, saveCopy) });
  async function saveCopy() {
    try {
      const d = await OX.api("/files/office/api/new/", { kind: "sheet", folder: B.file.folder, name: B.file.name.replace(/\.ehsheet$/i, "") + " (my copy)" });
      await OX.api(`/files/office/api/${d.file.id}/`, { content: book });
      location.href = d.url;
    } catch (e) { OX.fail(e); }
  }
  $("#oxName").addEventListener("change", () => { if (!RO) saver.now(); });

  // ───────────────────────── editing cells ─────────────────────────
  function setCell(c, r, text, s) {
    const sheet = s || sh(), k = ref(c, r), old = sheet.cells[k], t = F.typed(text);
    if (!t) { if (old && (old.s || old.n)) { delete old.v; delete old.f; delete old.r; if (!old.s && !old.n) delete sheet.cells[k]; } else delete sheet.cells[k]; return; }
    const nc = { s: old && old.s ? Object.assign({}, old.s) : undefined, n: old && old.n };
    if (t.f) { nc.f = normalizeFormula(t.f); carry(nc.f); } else nc.v = t.v;
    if (t.fmt && !(nc.s && nc.s.fmt)) nc.s = Object.assign(nc.s || {}, { fmt: t.fmt });
    if (t.s) nc.s = Object.assign(nc.s || {}, t.s);
    if (!nc.s) delete nc.s; if (!nc.n) delete nc.n;
    sheet.cells[k] = nc;
  }
  // functions people built (Functions › Mine): the shelf of this person, and those this spreadsheet carries with it
  let shelf = [];
  const mine = () => { const out = Object.values(book.fns || {}).map((d) => Object.assign({}, shelf.find((x) => x.name === d.name) || { here: 1 }, d)); shelf.forEach((x) => { if (!(book.fns || {})[x.name]) out.push(x); }); return out; };
  const learn = () => { F.learn(mine()); eng.cache.clear(); };
  function carry(f, deep) {
    if ((deep || 0) > 12 || !f) return;
    let ts; try { ts = F.tokenize(f.replace(/^=/, "")); } catch (e) { return; }
    ts.filter((t) => t.type === "func").forEach((t) => { const n = t.m[1].toUpperCase(), d = shelf.find((x) => x.name === n); if (d && !(book.fns || {})[n]) { (book.fns = book.fns || {})[n] = { name: d.name, args: d.args, f: d.f, h: d.h || "", x: d.x || "" }; learn(); carry(d.f, (deep || 0) + 1); } });
  }
  const keepFn = (d, list) => { if (list) shelf = list; if (d) { (book.fns = book.fns || {})[d.name] = { name: d.name, args: d.args, f: d.f, h: d.h || "", x: d.x || "" }; carry(d.f); } learn(); if (d) changed(); if (S.side === "fx") sideFunctions(); };
  if (!OX.guest()) OX.api("/files/office/api/functions/").then((r) => { shelf = r.functions; learn(); }).catch(() => {});
  function normalizeFormula(f) {      // =sum(a1:b2) → =SUM(A1:B2)
    try {
      const toks = F.tokenize(f.slice(1)); let out = "=", last = 0; const src = f.slice(1);
      for (const t of toks) { out += src.slice(last, t.at); out += ["func", "ref", "cols", "bool"].includes(t.type) ? t.text.toUpperCase() : t.type === "sref" ? t.text.slice(0, t.text.length - t.m[3].length) + t.m[3].toUpperCase() : t.text; last = t.end; }
      out += src.slice(last);
      const open = (out.match(/\(/g) || []).length - (out.match(/\)/g) || []).length;
      return open > 0 ? out + ")".repeat(open) : out;
    } catch (e) { return f; }
  }
  function startEdit(initial, keepCaret) {
    if (RO) return window.KNOCK && KNOCK.copyFirst ? KNOCK.copyFirst() : OX.toast("You can only view this spreadsheet.");
    const x = cell(S.c, S.r);
    const vd = validationOf(S.c, S.r);
    if (vd && vd.list && initial === undefined) return listPick();
    S.edit = { si, c: S.c, r: S.r, orig: x ? (x.f || rawText(x)) : "" };
    editEl.hidden = false;
    editEl.value = initial !== undefined ? initial : S.edit.orig;
    fbar.value = editEl.value;
    placeEditor(); editEl.focus();
    if (!keepCaret) editEl.setSelectionRange(editEl.value.length, editEl.value.length);
    onEditInput();
  }
  function placeEditor() {
    const e = S.edit; if (!e) return;
    editEl.style.visibility = e.si === si ? "" : "hidden";
    const f = fz(), g = mergeOf(e.c, e.r) || { c1: e.c, r1: e.r, c2: e.c, r2: e.r };
    const x = HW + (e.c < f.c ? CX[g.c1] : CX[g.c1] - scroll.scrollLeft), y = HH + (e.r < f.r ? RY[g.r1] : RY[g.r1] - scroll.scrollTop);
    const w = CX[g.c2 + 1] - CX[g.c1], h = RY[g.r2 + 1] - RY[g.r1];
    editEl.style.left = x - 1 + "px"; editEl.style.top = y - 1 + "px"; editEl.style.minWidth = w + 2 + "px"; editEl.style.minHeight = h + 2 + "px";
    editEl.style.width = Math.min(VW - x - 4, Math.max(w + 2, editEl.value.split("\n").reduce((m, l) => Math.max(m, l.length), 0) * 7.6 + 16)) + "px";
    editEl.style.height = "auto"; editEl.style.height = Math.max(h + 2, editEl.scrollHeight) + "px";
    editEl.classList.toggle("formula", editEl.value[0] === "=");
  }
  function commit(dc, dr) {
    const e = S.edit; if (!e) return;
    const text = editEl.value;
    const vd = validationOf(e.c, e.r);
    if (vd && vd.list && text !== "" && text[0] !== "=" && !vd.list.map(String).includes(text)) { OX.toast("Choose one of: " + esc(vd.list.join(", ")), "warn"); return false; }
    endEdit();
    if (e.si !== si) { si = e.si; S.chart = null; ext = null; cfCache = null; MM = mergeMaps(); applyFilter(); layout(); tabs(); drawCharts(); }
    if (text !== e.orig) { snap(); setCell(e.c, e.r, text, book.sheets[e.si]); changed(); }
    if (dc || dr) move(dc, dr); else select(e.c, e.r);
    return true;
  }
  function endEdit() { S.edit = null; S.point = null; editEl.hidden = true; acHide(); tipHide(); keyEl.focus({ preventScroll: true }); syncBar(); draw(); }
  function cancelEdit() { const e = S.edit; endEdit(); if (e && e.si !== si) switchTo(e.si); }
  function move(dc, dr) {
    const g = mergeOf(S.c, S.r);
    let c = S.c + dc, r = S.r + dr;
    if (g) { if (dc > 0) c = g.c2 + 1; if (dr > 0) r = g.r2 + 1; }
    while (dr && r > 0 && r < S.nR - 1 && S.hidden.has(r)) r += dr;
    select(c, r);
  }
  function clearSel() {
    if (RO) return;
    snap(); const g = S.sel;
    for (const k of Object.keys(sh().cells)) { const p = F.split(k); if (p && p[0] >= g.c1 && p[0] <= g.c2 && p[1] >= g.r1 && p[1] <= g.r2) { const x = sh().cells[k]; delete x.v; delete x.f; delete x.r; if (!x.s && !x.n) delete sh().cells[k]; } }
    changed();
  }
  // while typing: the references light up, function names are suggested, and the arguments are explained
  function onEditInput() {
    const t = editEl.value; fbar.value = t;
    placeEditor();
    S.edit.refs = [];
    if (t[0] === "=") {
      const re = /(?:'[^']+'!|[A-Za-z_][\w.]*!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?/g; let m;
      while ((m = re.exec(t))) { if (m[0].includes("!")) continue; const g = F.range(m[0]); if (g && !/[A-Za-z(]/.test(t[m.index + m[0].length] || "")) S.edit.refs.push(g); }
    }
    assist(editEl); draw();
  }
  editEl.addEventListener("input", () => { S.point = null; onEditInput(); });
  editEl.addEventListener("keydown", (e) => {
    if (acKey(e, editEl)) return;
    if (e.key === "Enter" && !e.altKey) { e.preventDefault(); commit(0, e.shiftKey ? -1 : 1); }
    else if (e.key === "Enter" && e.altKey) { e.preventDefault(); insertAt(editEl, "\n"); }
    else if (e.key === "Tab") { e.preventDefault(); commit(e.shiftKey ? -1 : 1, 0); }
    else if (e.key === "Escape") { e.preventDefault(); cancelEdit(); }
    else if (e.key === "F4") { e.preventDefault(); cycleDollar(editEl); }
    else if (/^Arrow/.test(e.key) && editEl.value[0] !== "=" && S.edit && S.edit.typed) {
      e.preventDefault(); commit({ ArrowLeft: -1, ArrowRight: 1 }[e.key] || 0, { ArrowUp: -1, ArrowDown: 1 }[e.key] || 0);
    }
  });
  function insertAt(el, text) { const a = el.selectionStart, b = el.selectionEnd; el.value = el.value.slice(0, a) + text + el.value.slice(b); el.setSelectionRange(a + text.length, a + text.length); el.dispatchEvent(new Event("input")); }
  function cycleDollar(el) {
    const pos = el.selectionStart, t = el.value, re = /\$?[A-Za-z]{1,3}\$?\d+/g; let m;
    while ((m = re.exec(t))) {
      if (pos >= m.index && pos <= m.index + m[0].length) {
        const p = /(\$?)([A-Za-z]{1,3})(\$?)(\d+)/.exec(m[0]);
        const state = (p[1] ? 2 : 0) + (p[3] ? 1 : 0), next = { 0: [1, 1], 3: [0, 1], 1: [1, 0], 2: [0, 0] }[state];
        const rep = (next[0] ? "$" : "") + p[2] + (next[1] ? "$" : "") + p[4];
        el.value = t.slice(0, m.index) + rep + t.slice(m.index + m[0].length);
        el.setSelectionRange(m.index + rep.length, m.index + rep.length); el.dispatchEvent(new Event("input")); return;
      }
    }
  }
  // the formula bar edits the same cell
  fbar.addEventListener("focus", () => { if (RO) { fbar.readOnly = true; return; } if (!S.edit) { startEdit(undefined, true); fbar.focus(); } });
  fbar.addEventListener("input", () => { if (!S.edit) return; editEl.value = fbar.value; S.point = null; onEditInput(); assist(fbar); });
  fbar.addEventListener("keydown", (e) => {
    if (acKey(e, fbar)) return;
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); editEl.value = fbar.value; commit(0, 1); }
    else if (e.key === "Escape") { e.preventDefault(); cancelEdit(); }
    else if (e.key === "F4") { e.preventDefault(); cycleDollar(fbar); editEl.value = fbar.value; }
  });
  nameBox.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const g = F.range(nameBox.value.toUpperCase().replace(/\s/g, ""));
    if (!g) return OX.toast("Type a cell like B12, or a range like A1:D20", "warn");
    layout(); selectRange(g); reveal(g.c1, g.r1); keyEl.focus();
  });

  // function name suggestions and argument tips
  const ac = $("#xsAc"), tip = $("#xsTip");
  let acList = [], acI = 0, acEl = null;
  function assist(el) {
    const t = el.value, pos = el.selectionStart;
    if (t[0] !== "=") { acHide(); tipHide(); return; }
    const before = t.slice(0, pos);
    const m = /(?:^=|[=(,;+\-*/^&<>:\s])([A-Za-z][A-Za-z0-9.]*)$/.exec(before);
    if (m && !/^[A-Za-z]{1,3}\d+$/.test(m[1])) {
      const q = m[1].toUpperCase();
      acList = Object.keys(F.FN).filter((n) => n.startsWith(q)).sort((a, b) => a.length - b.length || a.localeCompare(b)).slice(0, 12);
      if (acList.length) {
        acI = 0; acEl = el; ac.hidden = false;
        ac.innerHTML = acList.map((n, i) => `<div data-i="${i}" class="${i ? "" : "on"}"><b>${n}</b><span>${esc(F.FN[n].h[1])}</span></div>`).join("");
        const r = el.getBoundingClientRect(); ac.style.left = r.left + "px"; ac.style.top = r.bottom + 2 + "px";
        $$("div", ac).forEach((d) => (d.onmousedown = (e) => { e.preventDefault(); acI = +d.dataset.i; acPick(); }));
      } else acHide();
    } else acHide();
    // the innermost function whose brackets are open, and which argument the caret is in
    let depth = 0, argi = 0, name = null, inStr = false;
    for (let i = before.length - 1; i >= 0; i--) {
      const ch = before[i];
      if (ch === '"') inStr = !inStr; if (inStr) continue;
      if (ch === ")") depth++;
      else if (ch === "(") { if (depth === 0) { const n = /([A-Za-z][A-Za-z0-9.]*)\s*$/.exec(before.slice(0, i)); name = n ? n[1].toUpperCase() : null; break; } depth--; }
      else if ((ch === "," || ch === ";") && depth === 0) argi++;
    }
    if (name && F.FN[name] && ac.hidden) {
      const h = F.FN[name].h, sig = /^[^(]+\((.*)\)$/.exec(h[0]);
      const parts = sig ? sig[1].split(/,\s*/) : [];
      const k = parts.length ? Math.min(argi, parts.length - 1) : 0;
      const shownSig = name + "(" + parts.map((p, i) => (i === k || (i === parts.length - 1 && /…/.test(p) && argi >= i) ? `<b>${esc(p)}</b>` : esc(p))).join(", ") + ")";
      tip.innerHTML = `<code>${shownSig}</code><small>${esc(h[1])}</small>`;
      const r = el.getBoundingClientRect(); tip.hidden = false; tip.style.left = r.left + "px"; tip.style.top = r.bottom + 4 + "px";
    } else tipHide();
  }
  function acKey(e, el) {
    if (ac.hidden || acEl !== el) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); acI = (acI + (e.key === "ArrowDown" ? 1 : -1) + acList.length) % acList.length; $$("div", ac).forEach((d, i) => d.classList.toggle("on", i === acI)); return true; }
    if (e.key === "Tab" || e.key === "Enter") { e.preventDefault(); acPick(); return true; }
    if (e.key === "Escape") { acHide(); e.preventDefault(); return true; }
    return false;
  }
  function acPick() {
    const el = acEl, n = acList[acI], pos = el.selectionStart, t = el.value;
    const m = /([A-Za-z][A-Za-z0-9.]*)$/.exec(t.slice(0, pos));
    el.value = t.slice(0, pos - m[1].length) + n + "(" + t.slice(pos);
    const p = pos - m[1].length + n.length + 1; el.setSelectionRange(p, p);
    acHide();
    if (el === fbar) { editEl.value = fbar.value; onEditInput(); assist(fbar); } else el.dispatchEvent(new Event("input"));
  }
  const acHide = () => { ac.hidden = true; acEl = null; };
  const tipHide = () => (tip.hidden = true);
  // pointing: while a formula waits for a reference, clicking a cell types its address
  function pointable() {
    const el = document.activeElement === fbar ? fbar : editEl;
    if (!S.edit || el.value[0] !== "=") return false;
    if (S.point) return true;
    const before = el.value.slice(0, el.selectionStart).trimEnd();
    return /[=(,;+\-*/^&<>:]$/.test(before);
  }
  function pointTo(g, sheetName) {
    const el = document.activeElement === fbar ? fbar : editEl;
    if (!sheetName && S.edit && S.edit.si !== si) sheetName = sh().name;
    const text = (sheetName ? (/^[A-Za-z_][\w.]*$/.test(sheetName) ? sheetName : `'${sheetName}'`) + "!" : "") + F.rangeName(g);
    if (!S.point) S.point = { start: el.selectionStart, end: el.selectionStart };
    el.value = el.value.slice(0, S.point.start) + text + el.value.slice(S.point.end);
    S.point.end = S.point.start + text.length;
    el.setSelectionRange(S.point.end, S.point.end);
    if (el === fbar) editEl.value = fbar.value; else fbar.value = editEl.value;
    const keep = S.point; onEditInput(); S.point = keep; el.focus();
  }

  // ───────────────────────── mouse ─────────────────────────
  function hit(e) {
    const rct = view.getBoundingClientRect(), vx = e.clientX - rct.left, vy = e.clientY - rct.top, f = fz();
    const x = vx - HW, y = vy - HH;
    const sx = x < CX[f.c] ? x : x + scroll.scrollLeft, sy = y < RY[f.r] ? y : y + scroll.scrollTop;
    return { vx, vy, area: vx < HW && vy < HH ? "corner" : vy < HH ? "col" : vx < HW ? "row" : "cell", c: colAt(Math.max(0, sx)), r: rowAt(Math.max(0, sy)), x: sx, y: sy };
  }
  let drag = null, autoT = 0;
  view.addEventListener("pointerdown", (e) => {
    if (e.target === editEl || e.target.closest(".xs-chart")) return;
    if (e.button === 2) return;
    const h = hit(e);
    const fb = e.target.closest("[data-filter]");
    if (fb) { e.preventDefault(); filterMenu(+fb.dataset.filter, fb); return; }
    if (e.target.closest(".dd")) { e.preventDefault(); listPick(); return; }
    const rz = e.target.closest("[data-rzc],[data-rzr]");
    if (rz && !RO) { e.preventDefault(); return resizeDrag(e, rz); }
    if (e.target.closest("[data-fill]")) { e.preventDefault(); return fillDrag(e); }
    if (h.area === "cell" && pointable()) {
      e.preventDefault();
      const a = { c: h.c, r: h.r };
      pointTo({ c1: a.c, r1: a.r, c2: a.c, r2: a.r });
      drag = { point: a }; view.setPointerCapture(e.pointerId); return;
    }
    if (S.edit) { if (commit() === false) return; }
    e.preventDefault();
    keyEl.focus({ preventScroll: true });
    if (h.area === "corner") { selectRange({ c1: 0, r1: 0, c2: S.nC - 1, r2: S.nR - 1 }); return; }
    if (h.area === "col") { if (e.shiftKey) { S.ar = 0; select(h.c, S.nR - 1, true); } else { S.ac = h.c; S.ar = 0; S.c = h.c; S.r = 0; S.sel = { c1: h.c, r1: 0, c2: h.c, r2: S.nR - 1 }; syncBar(); stats(); draw(); } drag = { col: h.c }; }
    else if (h.area === "row") { if (e.shiftKey) { S.ac = 0; select(S.nC - 1, h.r, true); } else { S.ac = 0; S.ar = h.r; S.c = 0; S.r = h.r; S.sel = { c1: 0, r1: h.r, c2: S.nC - 1, r2: h.r }; syncBar(); stats(); draw(); } drag = { row: h.r }; }
    else { select(h.c, h.r, e.shiftKey); drag = { cell: 1 }; }
    view.setPointerCapture(e.pointerId);
  });
  view.addEventListener("pointermove", (e) => {
    if (!drag) {
      const nt = e.target.closest(".note");
      if (nt) OX.hint(nt, esc(nt.title), 2500);
      return;
    }
    const h = hit(e);
    clearInterval(autoT);
    const r = view.getBoundingClientRect();
    if (e.clientY > r.bottom - 20 || e.clientY < r.top + HH + 10 || e.clientX > r.right - 20 || e.clientX < r.left + HW + 10) {
      autoT = setInterval(() => { scroll.scrollTop += e.clientY > r.bottom - 20 ? 24 : e.clientY < r.top + HH + 10 ? -24 : 0; scroll.scrollLeft += e.clientX > r.right - 20 ? 24 : e.clientX < r.left + HW + 10 ? -24 : 0; }, 50);
    }
    if (drag.point) { const a = drag.point; pointTo({ c1: Math.min(a.c, h.c), r1: Math.min(a.r, h.r), c2: Math.max(a.c, h.c), r2: Math.max(a.r, h.r) }); }
    else if (drag.col !== undefined) { S.c = h.c; S.sel = { c1: Math.min(drag.col, h.c), c2: Math.max(drag.col, h.c), r1: 0, r2: S.nR - 1 }; stats(); draw(); syncBar(); }
    else if (drag.row !== undefined) { S.r = h.r; S.sel = { r1: Math.min(drag.row, h.r), r2: Math.max(drag.row, h.r), c1: 0, c2: S.nC - 1 }; stats(); draw(); syncBar(); }
    else if (drag.cell && (h.c !== S.c || h.r !== S.r)) select(h.c, h.r, true);
  });
  const endDrag = () => { drag = null; clearInterval(autoT); };
  view.addEventListener("pointerup", endDrag); view.addEventListener("pointercancel", endDrag);
  view.addEventListener("dblclick", (e) => {
    const h = hit(e);
    if (h.area === "cell" && !e.target.closest("[data-fill]")) { select(h.c, h.r); startEdit(); }
    else if (e.target.closest("[data-rzc]")) autofit(+e.target.closest("[data-rzc]").dataset.rzc);
    else if (e.target.closest("[data-fill]")) fillDown();
  });
  view.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const h = hit(e);
    if (h.area === "cell" && !(h.c >= S.sel.c1 && h.c <= S.sel.c2 && h.r >= S.sel.r1 && h.r <= S.sel.r2)) select(h.c, h.r);
    ctxMenu({ x: e.clientX, y: e.clientY }, h.area);
  });
  scroll.addEventListener("scroll", draw, { passive: true });

  function resizeDrag(e, rz) {
    const isC = rz.dataset.rzc !== undefined, i = +(isC ? rz.dataset.rzc : rz.dataset.rzr), start = isC ? e.clientX : e.clientY, size0 = isC ? cw(i) : rh(i);
    let sz = size0; snap();
    const mv = (ev) => {
      sz = Math.max(isC ? 24 : 16, size0 + ((isC ? ev.clientX : ev.clientY) - start));
      if (isC) sh().colw[colName(i)] = Math.round(sz); else sh().rowh[i + 1] = Math.round(sz);
      layout(); draw();
    };
    const up = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); if (sz !== size0) changed(); else undo.pop(); };
    document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
  }
  function autofit(c) {
    if (RO) return;
    const cv = autofit.cv || (autofit.cv = document.createElement("canvas").getContext("2d"));
    cv.font = "13px system-ui, sans-serif";
    let w = 40;
    for (let r = 0; r <= extent().r; r++) { const x = cell(c, r); if (!x) continue; cv.font = ((x.s || {}).b ? "bold " : "") + "13px system-ui, sans-serif"; w = Math.max(w, cv.measureText(shown(c, r)).width + 14); }
    snap(); sh().colw[colName(c)] = Math.min(600, Math.ceil(w)); changed();
  }

  // ───────────────────────── fill handle ─────────────────────────
  function fillDrag(e) {
    if (RO) return;
    const g0 = Object.assign({}, S.sel);
    const mv = (ev) => {
      const h = hit(ev);
      const dDown = h.r - g0.r2, dRight = h.c - g0.c2, dUp = g0.r1 - h.r, dLeft = g0.c1 - h.c;
      const best = Math.max(dDown, dRight, dUp, dLeft);
      if (best <= 0) S.filling = null;
      else if (best === dDown) S.filling = { c1: g0.c1, r1: g0.r1, c2: g0.c2, r2: h.r };
      else if (best === dRight) S.filling = { c1: g0.c1, r1: g0.r1, c2: h.c, r2: g0.r2 };
      else if (best === dUp) S.filling = { c1: g0.c1, r1: h.r, c2: g0.c2, r2: g0.r2 };
      else S.filling = { c1: h.c, r1: g0.r1, c2: g0.c2, r2: g0.r2 };
      draw();
    };
    const up = () => {
      document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up);
      const t = S.filling; S.filling = null;
      if (t) { fill(g0, t); selectRange(t); } else draw();
    };
    document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
  }
  const SERIES = [["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], ["Q1", "Q2", "Q3", "Q4"]];
  function fill(src, to) {
    snap();
    const vertical = to.r1 !== src.r1 || to.r2 !== src.r2;
    const [l0, l1] = vertical ? [src.c1, src.c2] : [src.r1, src.r2];
    for (let line = l0; line <= l1; line++) {
      const seq = [];
      if (vertical) for (let r = src.r1; r <= src.r2; r++) seq.push({ c: line, r, x: cell(line, r) });
      else for (let c = src.c1; c <= src.c2; c++) seq.push({ c, r: line, x: cell(c, line) });
      const n = seq.length, vals = seq.map((q) => (q.x && !q.x.f ? q.x.v : undefined));
      const allNum = vals.every((v) => typeof v === "number");
      const isDate = /date/.test(((seq[0].x || {}).s || {}).fmt || "");
      // a run of numbers continues its steps; one date goes day by day; one number is copied (like Excel)
      const step = allNum ? (n > 1 ? (vals[n - 1] - vals[0]) / (n - 1) : isDate ? 1 : 0) : 0;
      const lists = SERIES.map((L) => L.map((w) => w.toLowerCase()));
      const li = typeof vals[0] === "string" ? lists.findIndex((L) => vals.every((v) => typeof v === "string" && L.includes(v.toLowerCase()))) : -1;
      const items = [];
      if (vertical) { for (let r = to.r1; r <= to.r2; r++) if (r < src.r1 || r > src.r2) items.push([line, r, r - src.r1]); }
      else for (let c = to.c1; c <= to.c2; c++) if (c < src.c1 || c > src.c2) items.push([c, line, c - src.c1]);
      for (const [c, r, t] of items) {                 // t: place in the extended sequence (negative: before it)
        const q = seq[((t % n) + n) % n], x = q.x, key = ref(c, r);
        if (!x) { delete sh().cells[key]; continue; }
        const nc = JSON.parse(JSON.stringify(x)); delete nc.r;
        if (x.f) nc.f = F.shift(x.f, c - q.c, r - q.r);
        else if (allNum && step) nc.v = +(vals[0] + step * t).toFixed(10);
        else if (li >= 0) { const L = SERIES[li], i0 = lists[li].indexOf(vals[0].toLowerCase()); nc.v = L[(((i0 + t) % L.length) + L.length) % L.length]; }
        else if (n === 1 && typeof x.v === "string") { const m = /^(.*?)(\d+)$/.exec(x.v); if (m) nc.v = m[1] + Math.max(0, +m[2] + t); }
        sh().cells[key] = nc;
      }
    }
    changed();
  }
  function fillDown() {
    if (RO) return;
    const g = S.sel, c = g.c1 > 0 ? g.c1 - 1 : g.c2 + 1;
    let r = g.r2;
    while (r + 1 < S.nR && cell(c, r + 1)) r++;
    if (r === g.r2) { for (let cc = g.c1; cc <= g.c2; cc++) { let rr = g.r2; while (rr + 1 < S.nR && cell(c === g.c1 - 1 ? g.c2 + 1 : g.c1 - 1, rr + 1)) rr++; r = Math.max(r, rr); } }
    if (r > g.r2) { const t = { c1: g.c1, r1: g.r1, c2: g.c2, r2: r }; fill(g, t); selectRange(t); }
  }

  // ───────────────────────── keyboard ─────────────────────────
  keyEl.addEventListener("keydown", (e) => {
    const ctrl = e.ctrlKey || e.metaKey, k = e.key;
    if (ac && !ac.hidden) acHide();
    const arrows = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] };
    if (arrows[k]) {
      e.preventDefault();
      let [dc, dr] = arrows[k];
      if (ctrl) { const t = jump(dc, dr); return select(t[0], t[1], e.shiftKey); }
      if (e.shiftKey) return select(S.c + dc, S.r + dr, true);
      return move(dc, dr);
    }
    if (k === "Enter") { e.preventDefault(); return move(0, e.shiftKey ? -1 : 1); }
    if (k === "Tab") { e.preventDefault(); return move(e.shiftKey ? -1 : 1, 0); }
    if (k === "F2") { e.preventDefault(); return startEdit(); }
    if (k === "Delete" || k === "Backspace") { e.preventDefault(); return clearSel(); }
    if (k === "PageDown" || k === "PageUp") { e.preventDefault(); return move(0, (k === "PageDown" ? 1 : -1) * Math.max(1, Math.floor(VH / DH) - 2)); }
    if (k === "Home") { e.preventDefault(); return select(0, ctrl ? 0 : S.r, e.shiftKey); }
    if (k === "End" && ctrl) { e.preventDefault(); return select(extent().c, extent().r, e.shiftKey); }
    if (k === "Escape") { S.clip = null; draw(); return; }
    if (ctrl) {
      const lk = k.toLowerCase();
      if (lk === "z") { e.preventDefault(); return e.shiftKey ? doRedo() : doUndo(); }
      if (lk === "y") { e.preventDefault(); return doRedo(); }
      if (lk === "b" || lk === "i" || lk === "u") { e.preventDefault(); return toggle(lk); }
      if (lk === "a") { e.preventDefault(); return selectRange({ c1: 0, r1: 0, c2: S.nC - 1, r2: S.nR - 1 }); }
      if (lk === "f" || lk === "h") { e.preventDefault(); return findDialog(lk === "h"); }
      if (k === ";") { e.preventDefault(); const d = new Date(); return startEdit(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`); }
      if (lk === "d") { e.preventDefault(); if (S.sel.r2 > S.sel.r1) { fill({ c1: S.sel.c1, r1: S.sel.r1, c2: S.sel.c2, r2: S.sel.r1 }, S.sel); } return; }
      if (lk === "s") { e.preventDefault(); return saver.now(); }
      return;   // copy, cut, paste: the events below
    }
    if (e.altKey && (k === "=" || k === "+")) { e.preventDefault(); return autoSum(); }
    if (k.length === 1 && !e.altKey) { e.preventDefault(); startEdit(k); if (S.edit) S.edit.typed = true; }
  });
  function jump(dc, dr) {
    let c = S.c, r = S.r;
    const filled = (c, r) => { const x = cell(c, r); return !!(x && (x.v !== undefined || x.f)); };
    const lim = (c, r) => c >= 0 && r >= 0 && c < S.nC && r <= Math.max(extent().r + 1, S.r);
    if (filled(c, r) && lim(c + dc, r + dr) && filled(c + dc, r + dr)) { while (lim(c + dc, r + dr) && filled(c + dc, r + dr)) { c += dc; r += dr; } }
    else { c += dc; r += dr; while (lim(c, r) && !filled(c, r)) { c += dc; r += dr; } if (!lim(c, r)) { c = dc ? (dc < 0 ? 0 : Math.max(extent().c, 0)) : S.c; r = dr ? (dr < 0 ? 0 : Math.max(extent().r, 0)) : S.r; } }
    return [Math.max(0, c), Math.max(0, r)];
  }

  // ───────────────────────── clipboard ─────────────────────────
  function tsv(g) {
    const out = [];
    for (let r = g.r1; r <= Math.min(g.r2, extent().r); r++) { if (S.hidden.has(r)) continue; const row = []; for (let c = g.c1; c <= Math.min(g.c2, extent().c); c++) row.push(shown(c, r).replace(/\t|\n/g, " ")); out.push(row.join("\t")); }
    return out.join("\n");
  }
  function copy(e, cut) {
    if (S.edit || document.activeElement !== keyEl) return;
    const g = Object.assign({}, S.sel), cells = {};
    for (let r = g.r1; r <= Math.min(g.r2, extent().r); r++) for (let c = g.c1; c <= Math.min(g.c2, extent().c); c++) { const x = cell(c, r); if (x) cells[(c - g.c1) + ":" + (r - g.r1)] = JSON.parse(JSON.stringify(x)); }
    const text = tsv(g);
    S.clip = { si, g, cells, text, cut: !!cut };
    e.clipboardData.setData("text/plain", text);
    e.preventDefault(); draw();
    OX.toast(cut ? "Cut — paste where it should go" : "Copied", "", 1400);
  }
  document.addEventListener("copy", (e) => copy(e, false));
  document.addEventListener("cut", (e) => { if (!RO) copy(e, true); });
  document.addEventListener("paste", (e) => {
    if (S.edit || document.activeElement !== keyEl || RO) return;
    e.preventDefault();
    const text = e.clipboardData.getData("text/plain");
    paste(text, false);
  });
  function paste(text, valuesOnly) {
    snap();
    const at = { c: S.sel.c1, r: S.sel.r1 };
    let g;
    if (S.clip && S.clip.text === text.replace(/\r/g, "").replace(/\n$/, "")) {          // from this spreadsheet: formulas and looks too
      const cl = S.clip;
      if (cl.cut && cl.si === si) for (const k in cl.cells) { const [dc, dr] = k.split(":").map(Number); delete sh().cells[ref(cl.g.c1 + dc, cl.g.r1 + dr)]; }
      else if (cl.cut) for (const k in cl.cells) { const [dc, dr] = k.split(":").map(Number); delete book.sheets[cl.si].cells[ref(cl.g.c1 + dc, cl.g.r1 + dr)]; }
      const H = cl.g.r2 - cl.g.r1, W = cl.g.c2 - cl.g.c1;
      const rows = S.sel.r2 - S.sel.r1 > H ? Math.floor((S.sel.r2 - S.sel.r1 + 1) / (H + 1)) : 1, cols = S.sel.c2 - S.sel.c1 > W ? Math.floor((S.sel.c2 - S.sel.c1 + 1) / (W + 1)) : 1;
      for (let i = 0; i < rows; i++) for (let j = 0; j < cols; j++) {
        for (let dr = 0; dr <= H; dr++) for (let dc = 0; dc <= W; dc++) {
          const src = cl.cells[dc + ":" + dr], c = at.c + j * (W + 1) + dc, r = at.r + i * (H + 1) + dr;
          if (!src) { delete sh().cells[ref(c, r)]; continue; }
          const nc = JSON.parse(JSON.stringify(src));
          if (valuesOnly && nc.f) { nc.v = eng.get(cl.si, cl.g.c1 + dc, cl.g.r1 + dr); delete nc.f; if (F.isErr(nc.v)) nc.v = nc.v.code; }
          else if (nc.f && !cl.cut) nc.f = F.shift(nc.f, c - (cl.g.c1 + dc), r - (cl.g.r1 + dr));
          delete nc.r; sh().cells[ref(c, r)] = nc;
        }
      }
      g = { c1: at.c, r1: at.r, c2: at.c + cols * (W + 1) - 1, r2: at.r + rows * (H + 1) - 1 };
      if (cl.cut) S.clip = null;
    } else {                                    // from elsewhere (Excel, a web page, WhatsApp): tab-separated text
      const rows = text.replace(/\r/g, "").replace(/\n$/, "").split("\n").map((l) => l.split("\t"));
      rows.forEach((row, i) => row.forEach((v, j) => setCell(at.c + j, at.r + i, v.trim() === "" ? "" : v)));
      g = { c1: at.c, r1: at.r, c2: at.c + Math.max(...rows.map((r) => r.length)) - 1, r2: at.r + rows.length - 1 };
      if (rows.length > 1 && rows[0].length > 1) OX.toast(`Pasted ${rows.length} rows × ${rows[0].length} columns`, "ok");
    }
    changed(true); selectRange(g);
  }

  // ───────────────────────── formatting ─────────────────────────
  function eachSel(fn) {
    const g = S.sel, r2 = Math.min(g.r2, Math.max(extent().r + 1, g.r1)), c2 = Math.min(g.c2, Math.max(extent().c + 1, g.c1));
    for (let r = g.r1; r <= r2; r++) for (let c = g.c1; c <= c2; c++) fn(c, r, ref(c, r));
  }
  function style(patch) {
    if (RO) return;
    snap();
    eachSel((c, r, k) => {
      const x = sh().cells[k] || (sh().cells[k] = {});
      x.s = Object.assign({}, x.s || {}, patch);
      for (const p in x.s) if (x.s[p] === null || x.s[p] === false || x.s[p] === "") delete x.s[p];
      if (!Object.keys(x.s).length) delete x.s;
      if (x.v === undefined && !x.f && !x.s && !x.n) delete sh().cells[k];
    });
    changed();
  }
  function toggle(p) { const st = (cell(S.c, S.r) || {}).s || {}; style({ [p]: st[p] ? null : 1 }); }
  const SWATCH = ["#000000", "#374151", "#6b7280", "#9ca3af", "#d1d5db", "#f3f4f6", "#ffffff", "#0b7a4b", "#dc2626", "#ea580c", "#d97706", "#ca8a04",
    "#16a34a", "#0891b2", "#2563eb", "#7c3aed", "#fee2e2", "#ffedd5", "#fef3c7", "#fef9c3", "#dcfce7", "#cffafe", "#dbeafe", "#ede9fe"];
  function colorMenu(anchor, key) {
    const m = OX.menu(anchor, [{ label: key === "bg" ? "No fill" : "Automatic", icon: "bi-x-circle", on: () => style({ [key]: null }) }]);
    const sw = document.createElement("div"); sw.className = "xs-swatches";
    sw.innerHTML = SWATCH.map((c) => `<button style="background:${c}" data-c="${c}" title="${c}"></button>`).join("");
    m.appendChild(sw);
    $$("button", sw).forEach((b) => (b.onclick = () => { OX.closeMenus(); style({ [key]: b.dataset.c }); $(key === "bg" ? "#xsBg" : "#xsC").style.background = b.dataset.c; }));
  }
  function fmtMenu(anchor) {
    const set = (f) => () => style({ fmt: f || null });
    OX.menu(anchor, [
      { label: "General", on: set("") }, { label: "Whole number   1235", on: set("0") }, { label: "Number   1234.57", on: set("0.00") },
      { label: "Thousands   1,235", on: set("#,##0") }, { label: "Thousands   1,234.57", on: set("#,##0.00") }, { sep: 1 },
      { head: "Money" }, ...["GMD", "USD", "EUR", "GBP", "CFA", "NGN"].map((c) => ({ label: `${c} 1,234.57`, on: set("cur:" + c) })), { sep: 1 },
      { label: "Percent   12%", on: set("pct") }, { label: "Percent   12.34%", on: set("pct2") }, { sep: 1 },
      { label: "Date   15 Dec 2026", on: set("date") }, { label: "Time   14:30", on: set("time") }, { label: "Date and time", on: set("datetime") },
      { label: "Text (keep as typed)", on: set("text") }]);
  }
  function decimals(d) {
    const st = (cell(S.c, S.r) || {}).s || {}, f = st.fmt || "";
    const map = d > 0 ? { "": "0.00", "0": "0.00", "#,##0": "#,##0.00", pct: "pct2" } : { "0.00": "0", "#,##0.00": "#,##0", pct2: "pct", "": "0" };
    if (map[f] !== undefined) style({ fmt: map[f] });
  }
  function merge() {
    if (RO) return;
    const g = S.sel, m = mergeOf(S.c, S.r);
    snap();
    if (m && F.rangeName(m) === F.rangeName(g)) sh().merges = sh().merges.filter((x) => F.rangeName(F.range(x)) !== F.rangeName(m));
    else {
      if (g.c1 === g.c2 && g.r1 === g.r2) { undo.pop(); return OX.toast("Select the cells to merge first"); }
      sh().merges = sh().merges.filter((x) => { const q = F.range(x); return q && (q.c2 < g.c1 || q.c1 > g.c2 || q.r2 < g.r1 || q.r1 > g.r2); });
      sh().merges.push(F.rangeName(g));
      const k = ref(g.c1, g.r1), top = sh().cells[k] || (sh().cells[k] = {});
      top.s = Object.assign({}, top.s, { al: (top.s || {}).al || "center" });
    }
    changed(true);
  }
  function autoSum() {
    if (RO) return;
    let r = S.r - 1, c = S.c;
    if (r >= 0 && typeof val(c, r) === "number") { const r2 = r; while (r - 1 >= 0 && typeof val(c, r - 1) === "number") r--; return startEdit(`=SUM(${ref(c, r)}:${ref(c, r2)})`); }
    c = S.c - 1; r = S.r;
    if (c >= 0 && typeof val(c, r) === "number") { const c2 = c; while (c - 1 >= 0 && typeof val(c - 1, r) === "number") c--; return startEdit(`=SUM(${ref(c, r)}:${ref(c2, r)})`); }
    startEdit("=SUM(");
  }
  function borderMenu(anchor) {
    OX.menu(anchor, [{ label: "All borders", icon: "bi-border-all", on: () => style({ bd: 1 }) }, { label: "No borders", icon: "bi-border", on: () => style({ bd: null }) }]);
  }

  // ───────────────────────── rows and columns ─────────────────────────
  function shiftRange(spec, isRow, at, n) {
    const g = F.range(spec); if (!g) return spec;
    if (isRow) { if (n < 0 && g.r1 >= at && g.r2 < at - n) return null; g.r1 = g.r1 >= at ? Math.max(at, g.r1 + n) : g.r1; g.r2 = Math.max(g.r1, g.r2 >= at ? g.r2 + n : g.r2); }
    else { if (n < 0 && g.c1 >= at && g.c2 < at - n) return null; g.c1 = g.c1 >= at ? Math.max(at, g.c1 + n) : g.c1; g.c2 = Math.max(g.c1, g.c2 >= at ? g.c2 + n : g.c2); }
    return F.rangeName(g);
  }
  function insertDelete(isRow, at, n) {
    if (RO) return;
    snap();
    const s = sh(), cells = {};
    for (const k in s.cells) {
      const p = F.split(k); if (!p) continue;
      let [c, r] = p; const v = isRow ? r : c;
      if (n < 0 && v >= at && v < at - n) continue;
      if (v >= at) { if (isRow) r += n; else c += n; }
      cells[ref(c, r)] = s.cells[k];
    }
    s.cells = cells;
    book.sheets.forEach((other) => { for (const k in other.cells) { const x = other.cells[k]; if (x.f) x.f = F.adjust(x.f, isRow, at, n, s.name, other.name); } });
    const sizes = isRow ? s.rowh : s.colw, ns = {};
    for (const k in sizes) { let i = isRow ? +k - 1 : F.colIndex(k); if (n < 0 && i >= at && i < at - n) continue; if (i >= at) i += n; ns[isRow ? i + 1 : colName(i)] = sizes[k]; }
    if (isRow) s.rowh = ns; else s.colw = ns;
    s.merges = s.merges.map((m) => shiftRange(m, isRow, at, n)).filter(Boolean);
    s.cf.forEach((x) => (x.range = shiftRange(x.range, isRow, at, n) || x.range));
    s.charts.forEach((x) => (x.range = shiftRange(x.range, isRow, at, n) || x.range));
    const nv = {}; for (const k in s.validation) { const nk = shiftRange(k, isRow, at, n); if (nk) nv[nk] = s.validation[k]; } s.validation = nv;
    if (s.filter) { const nf = shiftRange(s.filter.range, isRow, at, n); if (nf) s.filter.range = nf; else delete s.filter; }
    changed(true);
  }
  function ctxMenu(at, area) {
    const g = S.sel, rows = g.r2 - g.r1 + 1, cols = g.c2 - g.c1 + 1, x = cell(S.c, S.r);
    const items = [
      { label: "Cut", icon: "bi-scissors", kbd: "Ctrl+X", disabled: RO, on: () => { keyEl.focus(); document.execCommand("cut"); } },
      { label: "Copy", icon: "bi-files", kbd: "Ctrl+C", on: () => { keyEl.focus(); document.execCommand("copy"); } },
      { label: "Paste", icon: "bi-clipboard", kbd: "Ctrl+V", disabled: RO, on: async () => { try { paste(await navigator.clipboard.readText(), false); } catch (e) { OX.toast("Press Ctrl+V to paste"); } } },
      ...(window.EASYQUICK ? [{ label: "Ask Easy about this…", icon: "bi-stars", kbd: "Alt+E", on: () => EASYQUICK.open() }] : []), { label: "Build a formula", icon: "bi-puzzle", disabled: RO, on: () => window.OXBUILD && OXBUILD.open() },
      { label: "Paste values only", icon: "bi-123", disabled: RO || !S.clip, on: () => paste(S.clip.text, true) },
      { sep: 1 },
    ];
    if (area !== "col") items.push({ label: `Insert ${rows > 1 ? rows + " rows" : "a row"} above`, icon: "bi-arrow-bar-up", disabled: RO, on: () => insertDelete(true, g.r1, rows) },
      { label: `Insert ${rows > 1 ? rows + " rows" : "a row"} below`, icon: "bi-arrow-bar-down", disabled: RO, on: () => insertDelete(true, g.r2 + 1, rows) },
      { label: `Delete ${rows > 1 ? rows + " rows" : "this row"}`, icon: "bi-dash-square", disabled: RO, on: () => insertDelete(true, g.r1, -rows) });
    if (area !== "row") items.push({ label: `Insert ${cols > 1 ? cols + " columns" : "a column"} left`, icon: "bi-arrow-bar-left", disabled: RO, on: () => insertDelete(false, g.c1, cols) },
      { label: `Insert ${cols > 1 ? cols + " columns" : "a column"} right`, icon: "bi-arrow-bar-right", disabled: RO, on: () => insertDelete(false, g.c2 + 1, cols) },
      { label: `Delete ${cols > 1 ? cols + " columns" : "this column"}`, icon: "bi-dash-square-dotted", disabled: RO, on: () => insertDelete(false, g.c1, -cols) });
    if (area === "col") items.push({ label: "Fit the width to the text", icon: "bi-arrows-expand-vertical", disabled: RO, on: () => autofit(S.c) });
    items.push({ sep: 1 }, { label: "Clear", icon: "bi-eraser", kbd: "Del", disabled: RO, on: clearSel },
      { label: "Clear formatting", icon: "bi-type", disabled: RO, on: () => { snap(); eachSel((c, r, k) => { const y = sh().cells[k]; if (y) { delete y.s; if (y.v === undefined && !y.f && !y.n) delete sh().cells[k]; } }); changed(); } },
      { label: x && x.n ? "Edit note" : "Add a note", icon: "bi-sticky", disabled: RO, on: noteDialog },
      { label: "Drop-down list…", icon: "bi-menu-down", disabled: RO, on: validationDialog },
      { sep: 1 }, { label: "Sort A → Z", icon: "bi-sort-alpha-down", disabled: RO, on: () => sortSel(true) }, { label: "Sort Z → A", icon: "bi-sort-alpha-up-alt", disabled: RO, on: () => sortSel(false) },
      { label: "Chart from this", icon: "bi-bar-chart-line", disabled: RO, on: () => addChart() }, { label: "Analyze", icon: "bi-stars", on: () => openSide("analyze") });
    OX.menu(at, items);
  }
  async function noteDialog() {
    const x = cell(S.c, S.r);
    const r = await OX.dialog({ title: "Note on " + ref(S.c, S.r), icon: "bi-sticky", body: `<textarea class="form-control" name="n" rows="4" placeholder="A reminder for whoever reads this cell">${esc((x && x.n) || "")}</textarea>`,
      buttons: [{ label: "Remove", value: "del" }, { label: "Save", value: "ok", cls: "btn-primary" }] });
    if (!r) return;
    snap();
    const k = ref(S.c, S.r), y = sh().cells[k] || (sh().cells[k] = {});
    if (r.value === "del" || !r.form.n.trim()) { delete y.n; if (y.v === undefined && !y.f && !y.s) delete sh().cells[k]; } else y.n = r.form.n.trim().slice(0, 2000);
    changed();
  }

  // ───────────────────────── drop-down lists (data validation) ─────────────────────────
  function validationOf(c, r) {
    const v = sh().validation;
    for (const k in v) { const g = F.range(k); if (g && c >= g.c1 && c <= g.c2 && r >= g.r1 && r <= g.r2) return v[k]; }
    return null;
  }
  async function validationDialog() {
    const cur = validationOf(S.c, S.r);
    const r = await OX.dialog({ title: "Drop-down list for " + selName(), icon: "bi-menu-down",
      body: `<p class="small text-muted">People choose from the list instead of typing. One choice per line (or separated by commas).</p>
        <textarea class="form-control" name="items" rows="6">${esc(cur && cur.list ? cur.list.join("\n") : "Yes\nNo")}</textarea>`,
      buttons: [{ label: "Remove the list", value: "del" }, { label: "Save", value: "ok", cls: "btn-primary" }] });
    if (!r) return;
    snap();
    const key = selName(), v = sh().validation;
    for (const k in v) { const g = F.range(k); if (g && F.rangeName(g) === key) delete v[k]; }
    if (r.value === "ok") { const list = r.form.items.split(/\n|,/).map((s) => s.trim()).filter(Boolean).slice(0, 200); if (list.length) v[key] = { list }; }
    changed();
  }
  function listPick() {
    const vd = validationOf(S.c, S.r); if (!vd || !vd.list || RO) return;
    const f = fz(), x = HW + (S.c < f.c ? CX[S.c] : CX[S.c] - scroll.scrollLeft), y = HH + (S.r < f.r ? RY[S.r + 1] : RY[S.r + 1] - scroll.scrollTop);
    const r = view.getBoundingClientRect();
    OX.menu({ getBoundingClientRect: () => ({ left: r.left + x, right: r.left + x + cw(S.c), bottom: r.top + y, top: r.top + y - rh(S.r) }) },
      [...vd.list.map((v) => ({ label: v, on: () => { snap(); setCell(S.c, S.r, v); changed(); } })), { sep: 1 }, { label: "Clear", icon: "bi-x", on: clearSel }]);
  }

  // ───────────────────────── sort and filter ─────────────────────────
  function region(c, r) {            // the block of filled cells around a cell (like Ctrl+A in Excel)
    const filled = (c, r) => { const x = cell(c, r); return x && (x.v !== undefined && x.v !== "" || x.f); };
    let g = { c1: c, r1: r, c2: c, r2: r }, grown = true;
    while (grown) {
      grown = false;
      const rowHas = (rr) => { for (let cc = Math.max(0, g.c1 - 1); cc <= g.c2 + 1; cc++) if (filled(cc, rr)) return true; return false; };
      const colHas = (cc) => { for (let rr = Math.max(0, g.r1 - 1); rr <= g.r2 + 1; rr++) if (filled(cc, rr)) return true; return false; };
      if (g.r1 > 0 && rowHas(g.r1 - 1)) { g.r1--; grown = true; }
      if (g.r2 < S.nR - 1 && rowHas(g.r2 + 1)) { g.r2++; grown = true; }
      if (g.c1 > 0 && colHas(g.c1 - 1)) { g.c1--; grown = true; }
      if (g.c2 < S.nC - 1 && colHas(g.c2 + 1)) { g.c2++; grown = true; }
      if (g.r2 - g.r1 > 20000) break;
    }
    return g;
  }
  const isSingle = () => S.sel.c1 === S.sel.c2 && S.sel.r1 === S.sel.r2;
  function tableRange() { return isSingle() ? region(S.c, S.r) : { c1: S.sel.c1, r1: S.sel.r1, c2: Math.min(S.sel.c2, extent().c), r2: Math.min(S.sel.r2, extent().r) }; }
  function hasHeader(g) {
    const top = [], next = [];
    for (let c = g.c1; c <= g.c2; c++) { top.push(val(c, g.r1)); next.push(val(c, g.r1 + 1)); }
    return top.every((v) => typeof v === "string" && v !== "") && (next.some((v) => typeof v !== "string") || ((cell(g.c1, g.r1) || {}).s || {}).b);
  }
  function sortSel(asc, byCol) {
    if (RO) return;
    const g = tableRange(); if (g.r2 <= g.r1) return OX.toast("Select a table to sort");
    const head = hasHeader(g), r0 = head ? g.r1 + 1 : g.r1, key = byCol === undefined ? Math.min(Math.max(S.c, g.c1), g.c2) : byCol;
    snap();
    const rows = [];
    for (let r = r0; r <= g.r2; r++) { const row = { r, k: val(key, r), cells: {} }; for (let c = g.c1; c <= g.c2; c++) row.cells[c] = sh().cells[ref(c, r)]; rows.push(row); }
    rows.sort((a, b) => { const ea = a.k === null || a.k === "", eb = b.k === null || b.k === ""; if (ea !== eb) return ea ? 1 : -1; const x = F.cmp(a.k, b.k); return asc ? x : -x; });
    rows.forEach((row, i) => { const r = r0 + i; for (let c = g.c1; c <= g.c2; c++) { const x = row.cells[c]; if (!x) delete sh().cells[ref(c, r)]; else { const y = JSON.parse(JSON.stringify(x)); if (y.f) y.f = F.shift(y.f, 0, r - row.r); sh().cells[ref(c, r)] = y; } } });
    changed(true);
    OX.toast(`Sorted ${rows.length} rows by ${head ? "“" + esc(String(val(key, g.r1))) + "”" : "column " + colName(key)} ${asc ? "A → Z" : "Z → A"}`, "ok");
  }
  function applyFilter() {
    S.hidden = new Set();
    const s = sh(); if (!s.filter) return;
    const g = F.range(s.filter.range); if (!g) return;
    const cols = s.filter.cols || {};
    for (let r = g.r1 + 1; r <= g.r2; r++) {
      for (const k in cols) {
        const rule = cols[k], v = val(g.c1 + +k, r), t = F.format(v, ((cell(g.c1 + +k, r) || {}).s || {}).fmt);
        if (rule.values && !rule.values.includes(t)) { S.hidden.add(r); break; }
      }
    }
  }
  function toggleFilter() {
    if (RO) return;
    snap();
    if (sh().filter) { delete sh().filter; OX.toast("Filter removed"); }
    else { const g = tableRange(); if (g.r2 <= g.r1) { undo.pop(); return OX.toast("Select a table with a header row first"); } sh().filter = { range: F.rangeName(g), cols: {} }; OX.toast("Use the ▼ buttons in the header row to filter", "ok"); }
    changed(true);
  }
  function filterMenu(c, anchor) {
    const s = sh(), g = F.range(s.filter.range), k = c - g.c1, rule = (s.filter.cols || {})[k];
    const counts = new Map();
    for (let r = g.r1 + 1; r <= g.r2; r++) { const t = F.format(val(c, r), ((cell(c, r) || {}).s || {}).fmt); counts.set(t, (counts.get(t) || 0) + 1); }
    const vals = [...counts.keys()].sort((a, b) => F.cmp(isNaN(+a) || a === "" ? a : +a, isNaN(+b) || b === "" ? b : +b));
    OX.dialog({ title: `Filter “${esc(String(val(c, g.r1) || colName(c)))}”`, icon: "bi-funnel",
      body: `<div class="d-flex gap-2 mb-2"><button type="button" class="btn btn-sm btn-light" data-s="1"><i class="bi bi-sort-alpha-down"></i> A → Z</button><button type="button" class="btn btn-sm btn-light" data-s="0"><i class="bi bi-sort-alpha-up-alt"></i> Z → A</button></div>
        <input class="form-control form-control-sm mb-2" placeholder="Search…" data-q>
        <div class="small mb-1"><a href="#" data-all>Select all</a> · <a href="#" data-none>Clear</a></div>
        <div style="max-height:240px;overflow:auto" class="border rounded p-2">${vals.map((v, i) => `<label class="d-flex gap-2 small" data-v="${esc(v.toLowerCase())}"><input type="checkbox" value="${i}" ${!rule || rule.values.includes(v) ? "checked" : ""}> <span class="flex-grow-1">${v === "" ? "<i>(empty)</i>" : esc(v)}</span><span class="text-muted">${counts.get(v)}</span></label>`).join("")}</div>`,
      buttons: [{ label: "Show all", value: "clear" }, { label: "Filter", value: "ok", cls: "btn-primary" }],
      onOpen(box) {
        $$("[data-s]", box).forEach((b) => (b.onclick = () => { OX.$(".ox-dlg-back [data-x]").click(); sortSel(b.dataset.s === "1", c); }));
        $("[data-q]", box).oninput = (e) => $$("[data-v]", box).forEach((l) => (l.style.display = l.dataset.v.includes(e.target.value.toLowerCase()) ? "" : "none"));
        $("[data-all]", box).onclick = (e) => { e.preventDefault(); $$("input[type=checkbox]", box).forEach((x) => (x.checked = true)); };
        $("[data-none]", box).onclick = (e) => { e.preventDefault(); $$("input[type=checkbox]", box).forEach((x) => (x.checked = false)); };
        filterMenu.box = box;
      } }).then((r) => {
      if (!r) return;
      snap();
      s.filter.cols = s.filter.cols || {};
      const chosen = $$("input[type=checkbox]", filterMenu.box).filter((x) => x.checked).map((x) => vals[+x.value]);
      if (r.value === "clear" || chosen.length === vals.length) delete s.filter.cols[k]; else s.filter.cols[k] = { values: chosen };
      changed(true);
      const shownN = g.r2 - g.r1 - [...S.hidden].length;
      OX.toast(`${shownN} of ${g.r2 - g.r1} rows shown`);
    });
    void anchor;
  }

  // ───────────────────────── find and replace ─────────────────────────
  async function findDialog(replace) {
    const r = await OX.dialog({ title: "Find" + (replace ? " and replace" : ""), icon: "bi-search",
      body: `<input class="form-control mb-2" name="q" placeholder="Find…" value="${esc(S.find)}">${replace ? `<input class="form-control mb-2" name="rep" placeholder="Replace with…">` : ""}
        <label class="small"><input type="checkbox" name="case"> Match case</label> <label class="small ms-3"><input type="checkbox" name="whole"> Whole cell</label>`,
      buttons: replace ? [{ label: "Replace all", value: "all", cls: "btn-danger" }, { label: "Find next", value: "next", cls: "btn-primary" }] : [{ label: "Find next", value: "next", cls: "btn-primary" }] });
    if (!r || !r.form.q) return;
    S.find = r.form.q;
    const match = (t) => { t = String(t); const q = r.form.case ? r.form.q : r.form.q.toLowerCase(); t = r.form.case ? t : t.toLowerCase(); return r.form.whole ? t === q : t.includes(q); };
    if (r.value === "all") {
      snap(); let n = 0;
      const re = new RegExp(r.form.q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), r.form.case ? "g" : "gi");
      for (const k in sh().cells) { const x = sh().cells[k]; if (x.f || typeof x.v !== "string" || !match(x.v)) continue; x.v = r.form.whole ? r.form.rep : x.v.replace(re, r.form.rep); n++; }
      changed(); return OX.toast(`Replaced in ${n} cell${n === 1 ? "" : "s"}`, n ? "ok" : "");
    }
    const keys = Object.keys(sh().cells).map((k) => F.split(k)).filter(Boolean).sort((a, b) => a[1] - b[1] || a[0] - b[0]);
    const start = keys.findIndex((p) => p[1] > S.r || (p[1] === S.r && p[0] > S.c));
    const order = keys.slice(start < 0 ? 0 : start).concat(keys.slice(0, start < 0 ? 0 : start));
    const found = order.find((p) => match(shown(p[0], p[1])));
    if (found) select(found[0], found[1]); else OX.toast(`“${esc(r.form.q)}” is not in this sheet`);
  }

  // ───────────────────────── charts ─────────────────────────
  function addChart(type, g) {
    if (RO) return;
    g = g || tableRange();
    if (g.c1 === g.c2 && g.r1 === g.r2) return OX.toast("Select the numbers to chart (with their labels)");
    snap();
    const ch = { id: OX.uid("c"), type: type || guessChart(g), range: F.rangeName(g), title: "", x: CX[Math.min(g.c2 + 1, S.nC - 1)] + 20, y: RY[g.r1], w: 480, h: 290 };
    if (hasHeader(g) && g.c2 - g.c1 === 1) ch.title = String(val(g.c2, g.r1));
    ch.anchor = ref(colAt(ch.x), rowAt(ch.y));
    sh().charts.push(ch); S.chart = ch.id;
    changed(); openSide("chart");
    const sx = Math.max(0, ch.x - 100); if (sx > scroll.scrollLeft + VW - 300) scroll.scrollLeft = sx;
    return ch;
  }
  function guessChart(g) {
    const first = val(g.c1, g.r1 + 1), rows = g.r2 - g.r1;
    const fm = ((cell(g.c1, g.r1 + 1) || {}).s || {}).fmt || "";
    if (/date|time/.test(fm) || (typeof first === "string" && /^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q\d|mon|tue|wed|thu|fri|sat|sun|20\d\d)/i.test(first))) return "line";
    if (g.c2 - g.c1 === 1 && rows <= 6) return "doughnut";
    return rows > 14 ? "line" : "column";
  }

  // ───────────────────────── pivot tables ─────────────────────────
  function tableData(g) {
    const head = hasHeader(g), names = [], rows = [];
    for (let c = g.c1; c <= g.c2; c++) names.push(head ? String(val(c, g.r1)) : "Column " + colName(c));
    for (let r = head ? g.r1 + 1 : g.r1; r <= g.r2; r++) {
      if (S.hidden.has(r)) continue;
      const row = []; let any = false, total = false;
      for (let c = g.c1; c <= g.c2; c++) {
        const v = val(c, r); row.push(F.isErr(v) ? null : v); if (v !== null && v !== "") any = true;
        if (typeof v === "string" && /^(grand\s+)?(total|totals|sum|subtotal)\b/i.test(v.trim())) total = true;
        const f = (cell(c, r) || {}).f; if (f && /^=\s*(SUM|SUBTOTAL)\(/i.test(f) && r === g.r2) total = true;
      }
      if (any && !total) rows.push(row);                 // a totals row is not data (it would count everything twice)
    }
    const fmts = []; for (let c = g.c1; c <= g.c2; c++) fmts.push(((cell(c, head ? g.r1 + 1 : g.r1) || {}).s || {}).fmt || "");
    return { names, rows, fmts };
  }
  const AGG = { sum: "Sum", count: "Count", avg: "Average", min: "Smallest", max: "Largest", distinct: "Count different" };
  function pivotCompute(d, p) {
    const key = (v, f, by) => {
      if (v === null || v === "") return "(empty)";
      if (typeof v === "number" && /date/.test(f)) { const x = F.dparts(v); if (by === "month") return `${x.y}-${String(x.m).padStart(2, "0")}`; if (by === "year") return String(x.y); if (by === "weekday") return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][x.w]; return F.format(v, "date"); }
      return typeof v === "number" ? v : String(v);
    };
    const R = new Map(), C = new Map(), cellsM = new Map();
    for (const row of d.rows) {
      const rk = key(row[p.rows], d.fmts[p.rows], p.group), ck = p.cols >= 0 ? key(row[p.cols], d.fmts[p.cols], p.group) : "·";
      R.set(rk, 1); C.set(ck, 1);
      const k = rk + "\u0001" + ck; const a = cellsM.get(k) || []; a.push(row[p.val]); cellsM.set(k, a);
    }
    const agg = (a) => {
      if (!a || !a.length) return null;
      if (p.agg === "count") return a.filter((v) => v !== null && v !== "").length;
      if (p.agg === "distinct") return new Set(a.filter((v) => v !== null && v !== "").map(String)).size;
      const n = a.filter((v) => typeof v === "number"); if (!n.length) return p.agg === "sum" ? 0 : null;
      return p.agg === "sum" ? n.reduce((x, y) => x + y, 0) : p.agg === "avg" ? n.reduce((x, y) => x + y, 0) / n.length : p.agg === "min" ? Math.min(...n) : Math.max(...n);
    };
    const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const sortK = (a, b) => (p.group === "weekday" && WD.includes(a) && WD.includes(b) ? WD.indexOf(a) - WD.indexOf(b) : a === "(empty)" ? 1 : b === "(empty)" ? -1 : F.cmp(a, b));
    const rks = [...R.keys()].sort(sortK), cks = [...C.keys()].sort(sortK);
    const grid = rks.map((rk) => cks.map((ck) => agg(cellsM.get(rk + "\u0001" + ck))));
    const allFor = (pred) => agg([].concat(...[...cellsM.entries()].filter(([k]) => pred(k.split("\u0001"))).map(([, v]) => v)));
    const rowTot = rks.map((rk) => allFor(([a]) => a === String(rk) || a === rk));
    const colTot = cks.map((ck) => allFor(([, b]) => b === String(ck) || b === ck));
    let order = rks.map((_, i) => i);
    if (p.sort === "big") order.sort((a, b) => (rowTot[b] || 0) - (rowTot[a] || 0));
    return { rks: order.map((i) => rks[i]), cks, grid: order.map((i) => grid[i]), rowTot: order.map((i) => rowTot[i]), colTot, total: allFor(() => true) };
  }
  function pivotTableHtml(d, p, res) {
    const fm = (v) => v === null ? "" : F.format(v, p.agg === "count" || p.agg === "distinct" ? "#,##0" : Math.abs(v) >= 1000 ? "#,##0.00" : "");
    const head = `<tr><th>${esc(d.names[p.rows])}</th>${p.cols >= 0 ? res.cks.map((c) => `<th>${esc(String(c))}</th>`).join("") : ""}<th>${esc(AGG[p.agg])} of ${esc(d.names[p.val])}</th></tr>`;
    const body = res.rks.slice(0, 200).map((rk, i) => `<tr><td>${esc(String(rk))}</td>${p.cols >= 0 ? res.grid[i].map((v) => `<td class="n">${fm(v)}</td>`).join("") : ""}<td class="n"><b>${fm(res.rowTot[i])}</b></td></tr>`).join("");
    const tot = `<tr class="tot"><td>Total</td>${p.cols >= 0 ? res.colTot.map((v) => `<td class="n">${fm(v)}</td>`).join("") : ""}<td class="n">${fm(res.total)}</td></tr>`;
    return `<table>${head}${body}${tot}</table>`;
  }
  async function pivotDialog(existing) {
    const g = existing ? F.range(existing.source.split("!").pop()) : tableRange();
    const srcSheet = existing ? book.sheets.findIndex((s) => s.name === existing.source.split("!")[0].replace(/^'|'$/g, "")) : si;
    if (!g || g.r2 - g.r1 < 1) return OX.toast("Click inside a table with a header row, then press Pivot");
    const keepSi = si; if (srcSheet >= 0 && srcSheet !== si) si = srcSheet;
    const d = tableData(g); si = keepSi;
    const textCol = d.names.findIndex((_, i) => d.rows.some((r) => typeof r[i] === "string"));
    const numCol = (() => { for (let i = d.names.length - 1; i >= 0; i--) if (d.rows.some((r) => typeof r[i] === "number") && !/date/.test(d.fmts[i])) return i; return d.names.length - 1; })();
    const p = existing ? Object.assign({}, existing) : { rows: Math.max(0, textCol), cols: -1, val: numCol, agg: d.rows.some((r) => typeof r[numCol] === "number") ? "sum" : "count", group: "", sort: "", chart: true };
    const opts = (sel, none) => (none ? `<option value="-1">(nothing)</option>` : "") + d.names.map((n, i) => `<option value="${i}" ${i === sel ? "selected" : ""}>${esc(n)}</option>`).join("");
    const r = await OX.dialog({ title: "Pivot table", icon: "bi-grid-1x2", wide: true,
      body: `<p class="small text-muted mb-2">Summarise <b>${d.rows.length}</b> rows of <b>${esc(F.rangeName(g))}</b>: one line per group, with a total. Change the choices and watch the preview.</p>
        <div class="xs-pv mb-2">
          <label class="small">Group rows by<select class="form-select form-select-sm" name="rows">${opts(p.rows)}</select></label>
          <label class="small">Columns by (optional)<select class="form-select form-select-sm" name="cols">${opts(p.cols, true)}</select></label>
          <label class="small">Values from<select class="form-select form-select-sm" name="val">${opts(p.val)}</select></label>
          <label class="small">Show<select class="form-select form-select-sm" name="agg">${Object.entries(AGG).map(([k, v]) => `<option value="${k}" ${k === p.agg ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <label class="small">Dates grouped by<select class="form-select form-select-sm" name="group"><option value="">day</option><option value="month" ${p.group === "month" ? "selected" : ""}>month</option><option value="year" ${p.group === "year" ? "selected" : ""}>year</option><option value="weekday" ${p.group === "weekday" ? "selected" : ""}>day of the week</option></select></label>
          <label class="small">Order<select class="form-select form-select-sm" name="sort"><option value="">A → Z</option><option value="big" ${p.sort === "big" ? "selected" : ""}>Biggest first</option></select></label>
        </div>
        <div class="xs-preview" data-pv></div>
        <label class="small mt-2 d-block"><input type="checkbox" name="chart" ${p.chart ? "checked" : ""}> Add a chart of it</label>`,
      buttons: [{ label: "Cancel", value: false }, { label: existing ? "Update" : "Make the pivot table", value: true, cls: "btn-primary" }],
      onOpen(box) {
        const upd = () => {
          const q = { rows: +$("[name=rows]", box).value, cols: +$("[name=cols]", box).value, val: +$("[name=val]", box).value, agg: $("[name=agg]", box).value, group: $("[name=group]", box).value, sort: $("[name=sort]", box).value };
          $("[data-pv]", box).innerHTML = pivotTableHtml(d, q, pivotCompute(d, q));
        };
        $$("select", box).forEach((s) => (s.onchange = upd)); upd();
      } });
    if (!r || !r.value) return;
    const q = { rows: +r.form.rows, cols: +r.form.cols, val: +r.form.val, agg: r.form.agg, group: r.form.group, sort: r.form.sort, chart: r.form.chart,
      source: (existing ? existing.source : `${sheetRef(book.sheets[si].name)}!${F.rangeName(g)}`) };
    snap();
    let target = si;
    if (!existing) {
      const name = uniqueName("Pivot " + d.names[q.rows].slice(0, 20));
      book.sheets.splice(si + 1, 0, blankSheet(name)); target = si + 1;
    } else target = book.sheets.indexOf(sh());
    q.id = existing ? existing.id : OX.uid("p");
    writePivot(target, d, q);
    si = target; tabs(); changed(true); select(0, 0);
    OX.toast(`Pivot table ready — ${esc(AGG[q.agg].toLowerCase())} of ${esc(d.names[q.val])} by ${esc(d.names[q.rows])}`, "ok");
  }
  const sheetRef = (n) => (/^[A-Za-z_][\w.]*$/.test(n) ? n : `'${n.replace(/'/g, "''")}'`);
  function writePivot(target, d, q) {
    const s = book.sheets[target], res = pivotCompute(d, q);
    s.cells = {}; s.charts = []; s.pivot = q;
    const head = { b: 1, bg: "#0b7a4b", c: "#ffffff" };
    const fmt = q.agg === "count" || q.agg === "distinct" ? "#,##0" : "#,##0.00";
    const put = (c, r, v, st) => { s.cells[ref(c, r)] = { v, s: st }; };
    put(0, 0, d.names[q.rows] + (q.group && /date/.test(d.fmts[q.rows]) ? ` (${{ month: "month", year: "year", weekday: "day of the week" }[q.group]})` : ""), head);
    res.cks.forEach((ck, j) => q.cols >= 0 && put(1 + j, 0, String(ck), head));
    const totC = q.cols >= 0 ? res.cks.length + 1 : 1;
    put(totC, 0, `${AGG[q.agg]} of ${d.names[q.val]}`, head);
    res.rks.forEach((rk, i) => {
      put(0, i + 1, typeof rk === "number" ? rk : String(rk), typeof rk === "number" && /date/.test(d.fmts[q.rows]) && !q.group ? { fmt: "date" } : undefined);
      if (q.cols >= 0) res.grid[i].forEach((v, j) => v !== null && put(1 + j, i + 1, v, { fmt }));
      put(totC, i + 1, res.rowTot[i], { fmt, b: 1 });
    });
    const tr = res.rks.length + 1;
    put(0, tr, "Total", { b: 1, bg: "#f0fdf4" });
    if (q.cols >= 0) res.colTot.forEach((v, j) => put(1 + j, tr, v, { fmt, b: 1, bg: "#f0fdf4" }));
    put(totC, tr, res.total, { fmt, b: 1, bg: "#f0fdf4" });
    s.colw = { A: 170 }; for (let c = 1; c <= totC; c++) s.colw[colName(c)] = 130;
    s.freeze = { r: 1, c: 1 };
    Object.keys(s.cells).forEach((k) => { if (s.cells[k].s === undefined) delete s.cells[k].s; });
    if (q.chart) {
      const cols = q.cols >= 0 ? `${colName(0)}1:${colName(totC - 1)}${res.rks.length + 1}` : `A1:B${res.rks.length + 1}`;
      s.charts.push({ id: OX.uid("c"), type: res.rks.length <= 6 && q.cols < 0 ? "doughnut" : q.group && /month|year/.test(q.group) ? "line" : "column", range: cols, title: `${AGG[q.agg]} of ${d.names[q.val]} by ${d.names[q.rows]}`,
        x: 170 + 130 * totC + 30, y: 34, w: 520, h: 320 });
    }
  }
  function refreshPivot() {
    const q = sh().pivot; if (!q) return;
    const [sn, rg] = q.source.split("!"), src = book.sheets.findIndex((s) => s.name === sn.replace(/^'|'$/g, "").replace(/''/g, "'"));
    if (src < 0) return OX.toast("The table this pivot came from is gone", "bad");
    const keep = si; si = src; const d = tableData(F.range(rg)); si = keep;
    snap(); writePivot(si, d, q); changed(true); OX.toast("Pivot table refreshed", "ok");
  }
  function uniqueName(base) { let n = base, k = 2; while (book.sheets.some((s) => s.name.toLowerCase() === n.toLowerCase())) n = `${base} ${k++}`; return n; }

  // ───────────────────────── conditional formatting ─────────────────────────
  const CF_STYLES = { red: { bg: "#fee2e2", c: "#991b1b" }, green: { bg: "#dcfce7", c: "#166534" }, yellow: { bg: "#fef9c3", c: "#854d0e" }, blue: { bg: "#dbeafe", c: "#1e40af" }, bold: { b: 1, c: "#b91c1c" } };
  async function cfDialog() {
    const g = tableRange(), rules = sh().cf;
    const r = await OX.dialog({ title: "Highlight cells", icon: "bi-palette2", wide: true,
      body: `<p class="small text-muted">For <b>${esc(F.rangeName(g))}</b>. Colours change by themselves when the numbers change.</p>
        <div class="row g-2 mb-2"><div class="col-6"><select class="form-select form-select-sm" name="type">
          <option value="gt">Greater than</option><option value="lt">Less than</option><option value="between">Between</option><option value="eq">Equal to</option>
          <option value="text">Text that contains</option><option value="dup">Duplicates</option><option value="top">Top 10 (or N)</option><option value="bottom">Bottom 10 (or N)</option>
          <option value="above">Above average</option><option value="below">Below average</option><option value="blank">Empty</option>
          <option value="scale">Colour scale (red → green)</option><option value="scale-r">Colour scale (green → red)</option><option value="bar">Data bars</option></select></div>
          <div class="col-3"><input class="form-control form-control-sm" name="value" placeholder="value"></div><div class="col-3"><input class="form-control form-control-sm" name="value2" placeholder="and (between)"></div></div>
        <div class="d-flex gap-2 flex-wrap mb-3">${Object.entries(CF_STYLES).map(([k, s], i) => `<label class="border rounded-2 px-2 py-1 small" style="background:${s.bg || "#fff"};color:${s.c};${s.b ? "font-weight:700" : ""}"><input type="radio" name="style" value="${k}" ${i ? "" : "checked"}> ${k === "bold" ? "Bold red text" : k[0].toUpperCase() + k.slice(1) + " fill"}</label>`).join("")}</div>
        ${rules.length ? `<h6 class="small fw-bold">Rules on this sheet</h6>${rules.map((x, i) => `<div class="d-flex align-items-center gap-2 small border-bottom py-1"><span class="flex-grow-1"><code>${esc(x.range)}</code> ${esc(x.type)} ${esc(x.value ?? "")}${x.value2 ? " – " + esc(x.value2) : ""}</span><label><input type="checkbox" name="del${i}"> remove</label></div>`).join("")}` : ""}`,
      buttons: [{ label: "Cancel", value: false }, { label: "Apply", value: true, cls: "btn-primary" }] });
    if (!r || !r.value) return;
    snap();
    sh().cf = rules.filter((_, i) => !r.form["del" + i]);
    const t = r.form.type;
    if (!["gt", "lt", "between", "eq", "text"].includes(t) || r.form.value !== "") {
      sh().cf.push({ range: F.rangeName(g), type: t === "scale-r" ? "scale" : t, value: r.form.value, value2: r.form.value2, style: t === "scale-r" ? { reverse: 1 } : t === "bar" ? { bg: "#257de0" } : CF_STYLES[r.form.style] });
    }
    changed();
  }

  // ───────────────────────── side panel: functions, chart, analysis ─────────────────────────
  function openSide(kind) {
    S.side = kind; side.hidden = false;
    if (kind === "fx") sideFunctions(); else if (kind === "chart") sideChart(); else if (kind === "analyze") sideAnalyze(); else if (kind === "help") sideHelp();
    requestAnimationFrame(sizeView);
  }
  function closeSide() { S.side = ""; side.hidden = true; requestAnimationFrame(sizeView); }
  const sideHead = (icon, title) => `<h6><i class="bi ${icon}"></i> ${title}<button class="btn-close btn-sm close" data-close></button></h6>`;
  function wireClose() { const b = $("[data-close]", side); if (b) b.onclick = closeSide; }
  function sideFunctions(cat, q) {
    cat = cat || "All"; q = q || "";
    const own = mine().filter((d) => (cat === "All" || cat === "Mine") && (!q || d.name.includes(q.toUpperCase()) || (d.h || "").toLowerCase().includes(q.toLowerCase())));
    const list = Object.keys(F.FN).filter((n) => F.FN[n].h && !F.FN[n].own && (cat === "All" || F.FN[n].c === cat) && (!q || n.includes(q.toUpperCase()) || F.FN[n].h[1].toLowerCase().includes(q.toLowerCase()))).sort();
    side.innerHTML = sideHead("bi-calculator", "Functions") +
      `<input class="form-control form-control-sm" placeholder="What do you want to work out? (e.g. average, lookup, days)" data-q value="${esc(q)}">
      ${RO ? "" : `<button class="btn btn-sm btn-primary w-100 mt-2" data-build><i class="bi bi-puzzle"></i> Build a formula with blocks</button>`}
      <div class="xs-cat">${["All", "Mine"].concat(F.CATS).map((c) => `<button class="${c === cat ? "on" : ""}" data-cat="${c}">${c}</button>`).join("")}</div>
      <div class="xs-tipline"><i class="bi bi-lightbulb"></i> Click a function to put it in the selected cell. While typing, a yellow tip shows what each part means.</div>
      ${own.map((d) => `<div class="xs-fn own" data-fn="${esc(d.name)}"><b>${esc(d.name)}(${esc(d.args.map((a) => a.n).join(", "))})</b><p>${esc(d.h || "Your own function.")}</p><code>${esc(d.f)}</code>
        <div class="acts"><small>${d.mine === false ? `from ${esc(d.by)}` : d.here ? "only in this file" : d.shared ? "yours, shared" : "yours"}</small>${RO ? "" : `<button type="button" data-fe="${esc(d.name)}" title="Open it in the Formula builder"><i class="bi bi-puzzle"></i> Change</button>`}${d.mine ? `<button type="button" data-fd="${esc(d.id)}" title="Take it off your shelf"><i class="bi bi-trash3"></i></button>` : ""}</div></div>`).join("")}
      ${cat === "Mine" && !own.length ? `<p class="small text-muted">You have no functions of your own yet. Build a formula once, give it a name, and use it everywhere.</p>` : ""}
      ${cat === "Mine" ? "" : list.map((n) => `<div class="xs-fn" data-fn="${n}"><b>${esc(F.FN[n].h[0])}</b><p>${esc(F.FN[n].h[1])}</p><code>${esc(F.FN[n].h[2])}</code></div>`).join("") || (own.length ? "" : `<p class="small text-muted">No function matches.</p>`)}`;
    wireClose();
    const bb = $("[data-build]", side); if (bb) bb.onclick = () => window.OXBUILD && OXBUILD.open();
    $$("[data-fe]", side).forEach((b) => (b.onclick = (e) => { e.stopPropagation(); if (window.OXBUILD) OXBUILD.open({ fn: mine().find((d) => d.name === b.dataset.fe) }); }));
    $$("[data-fd]", side).forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); if (!(await OX.confirm("Take this function off your shelf?", "Spreadsheets that use it keep their own copy.", "Take it off", true))) return; try { const r = await OX.api(`/files/office/api/functions/${b.dataset.fd}/delete/`, {}); keepFn(null, r.functions); } catch (x) { OX.fail(x); } }));
    const qi = $("[data-q]", side); qi.oninput = () => { const v = qi.value, p = qi.selectionStart; sideFunctions(cat, v); const n = $("[data-q]", side); n.focus(); n.setSelectionRange(p, p); };
    $$("[data-cat]", side).forEach((b) => (b.onclick = () => sideFunctions(b.dataset.cat, qi.value)));
    $$("[data-fn]", side).forEach((b) => (b.onclick = () => { if (RO) return; if (S.edit && S.edit.c !== undefined) { insertAt(document.activeElement === fbar ? fbar : editEl, b.dataset.fn + "("); } else startEdit("=" + b.dataset.fn + "("); }));
  }
  function sideChart() {
    const ch = sh().charts.find((c) => c.id === S.chart); if (!ch) return closeSide();
    const kinds = [["column", "bi-bar-chart"], ["bar", "bi-bar-chart-steps"], ["line", "bi-graph-up"], ["area", "bi-graph-up-arrow"], ["pie", "bi-pie-chart"], ["doughnut", "bi-circle"], ["scatter", "bi-dot"]];
    side.innerHTML = sideHead("bi-bar-chart-line", "Chart") +
      `<div class="xs-chartkinds mb-3">${kinds.map(([k, i]) => `<button class="${ch.type === k ? "on" : ""}" data-k="${k}"><i class="bi ${i}"></i>${OXC.TYPES[k]}</button>`).join("")}</div>
      <label class="form-label small mb-1">Title</label><input class="form-control form-control-sm mb-2" data-f="title" value="${esc(ch.title || "")}" placeholder="What does it show?">
      <label class="form-label small mb-1">Data</label><div class="input-group input-group-sm mb-1"><input class="form-control" data-f="range" value="${esc(ch.range)}"><button class="btn btn-light" data-use title="Use the selected cells">Use selection</button></div>
      <div class="small text-muted mb-2">First column: labels. First row: names of the series.</div>
      <label class="small d-block"><input type="checkbox" data-f="stacked" ${ch.stacked ? "checked" : ""}> Stacked</label>
      <label class="small d-block mb-3"><input type="checkbox" data-f="byRow" ${ch.byRow ? "checked" : ""}> Series in rows (swap)</label>
      <div class="d-flex gap-2"><button class="btn btn-sm btn-light" data-png><i class="bi bi-image"></i> Copy as picture</button><button class="btn btn-sm btn-outline-danger ms-auto" data-del><i class="bi bi-trash"></i></button></div>
      <hr><div class="small text-muted"><i class="bi bi-info-circle"></i> In Excel and in the PDF this chart is drawn from the same cells. Hover a bar or a point to see its value.</div>`;
    wireClose();
    const upd = (fn) => { if (RO) return; snap(); fn(); changed(); sideChart(); };
    $$("[data-k]", side).forEach((b) => (b.onclick = () => upd(() => (ch.type = b.dataset.k))));
    $("[data-f=title]", side).onchange = (e) => upd(() => (ch.title = e.target.value.slice(0, 120)));
    $("[data-f=range]", side).onchange = (e) => { const g = F.range(e.target.value.toUpperCase()); if (g) upd(() => (ch.range = F.rangeName(g))); else OX.toast("Write a range like A1:C10", "warn"); };
    $("[data-use]", side).onclick = () => upd(() => (ch.range = selName()));
    $("[data-f=stacked]", side).onchange = (e) => upd(() => (ch.stacked = e.target.checked || undefined));
    $("[data-f=byRow]", side).onchange = (e) => upd(() => (ch.byRow = e.target.checked || undefined));
    $("[data-png]", side).onclick = () => chartPng(ch);
    $("[data-del]", side).onclick = () => { if (RO) return; snap(); sh().charts = sh().charts.filter((c) => c.id !== ch.id); S.chart = null; closeSide(); changed(); };
  }
  function sideAnalyze() {
    const g = tableRange(), d = tableData(g);
    const numCols = d.names.map((n, i) => ({ n, i, v: d.rows.map((r) => r[i]).filter((v) => typeof v === "number") })).filter((x) => x.v.length >= Math.max(1, d.rows.length * 0.6) && !/date/.test(d.fmts[x.i]));
    const labelCol = d.names.findIndex((_, i) => d.rows.some((r) => typeof r[i] === "string"));
    const fmt = (v) => (Math.abs(v) >= 1000 ? F.format(v, "#,##0.00") : (Math.round(v * 100) / 100).toLocaleString());
    const ordered = labelCol < 0 || /date|time/.test(d.fmts[0] || "") || d.rows.every((r) => typeof r[0] === "number") ||
      d.rows.slice(0, 3).every((r) => /^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun|q[1-4]|week|day|20\d\d)/i.test(String(r[labelCol] || "")));
    const ins = [];
    numCols.slice(0, 3).forEach((x) => {
      const sum = x.v.reduce((a, b) => a + b, 0), avg = sum / x.v.length;
      const hiI = d.rows.findIndex((r) => r[x.i] === Math.max(...x.v)), loI = d.rows.findIndex((r) => r[x.i] === Math.min(...x.v));
      const lab = (i) => (labelCol >= 0 ? `“${esc(String(d.rows[i][labelCol]))}”` : `row ${i + 1}`);
      ins.push(`<b>${esc(x.n)}</b>: total ${fmt(sum)}, average ${fmt(avg)}.`);
      ins.push(`Highest ${esc(x.n)}: ${fmt(Math.max(...x.v))} (${lab(hiI)}); lowest ${fmt(Math.min(...x.v))} (${lab(loI)}).`);
      const n = x.v.length;
      if (n >= 4 && ordered) {
        const mx = (n - 1) / 2, my = avg; let b = 0, dd = 0; x.v.forEach((v, i) => { b += (i - mx) * (v - my); dd += (i - mx) ** 2; });
        const slope = b / dd, pct = my ? slope / Math.abs(my) * 100 : 0;
        if (Math.abs(pct) >= 2) ins.push(`${esc(x.n)} is ${slope > 0 ? "<b style='color:#15803d'>rising</b>" : "<b style='color:#b91c1c'>falling</b>"} by about ${fmt(Math.abs(slope))} (${Math.abs(pct).toFixed(0)}%) per row.`);
      }
      if (n >= 5) {
        const sd = Math.sqrt(x.v.reduce((s, v) => s + (v - avg) ** 2, 0) / n), out = d.rows.map((r, i) => [r[x.i], i]).filter(([v]) => typeof v === "number" && sd && Math.abs(v - avg) > 2 * sd);
        if (out.length) ins.push(`Unusual ${esc(x.n)}: ${out.slice(0, 3).map(([v, i]) => `${fmt(v)} (${lab(i)})`).join(", ")} — far from the others.`);
      }
    });
    if (labelCol >= 0) { const u = new Set(d.rows.map((r) => r[labelCol])).size; if (u < d.rows.length && u <= 30) ins.push(`<b>${esc(d.names[labelCol])}</b> has ${u} different values in ${d.rows.length} rows — good for a pivot table.`); }
    side.innerHTML = sideHead("bi-stars", "Analyze") +
      `<div class="small text-muted mb-2">${esc(F.rangeName(g))} · ${d.rows.length} rows · ${d.names.length} columns</div>
      ${ins.map((t) => `<div class="xs-insight"><i class="bi bi-lightbulb"></i><span>${t}</span></div>`).join("") || `<div class="xs-insight"><i class="bi bi-info-circle"></i><span>No numbers here. Select a table with numbers.</span></div>`}
      <h6 class="mt-3 small fw-bold">Do it for me</h6>
      <div class="xs-sugg">
        <button data-do="totals"><i class="bi bi-plus-slash-minus"></i>Totals row</button>
        <button data-do="column"><i class="bi bi-bar-chart"></i>Column chart</button>
        <button data-do="line"><i class="bi bi-graph-up"></i>Line chart</button>
        <button data-do="doughnut"><i class="bi bi-pie-chart"></i>Share of total</button>
        <button data-do="pivot"><i class="bi bi-grid-1x2"></i>Pivot table</button>
        <button data-do="table"><i class="bi bi-table"></i>Format as table</button>
        <button data-do="scale"><i class="bi bi-palette"></i>Colour scale</button>
        <button data-do="bars"><i class="bi bi-distribute-horizontal"></i>Data bars</button>
      </div>`;
    wireClose();
    $$("[data-do]", side).forEach((b) => (b.onclick = () => {
      if (RO) return OX.toast("You can only view this spreadsheet.");
      const a = b.dataset.do, head = hasHeader(g);
      if (a === "column" || a === "line" || a === "doughnut") {
        let rg = g;
        if (a === "doughnut" && labelCol >= 0 && numCols[0]) rg = null;
        if (!rg) { const ch = addChart("doughnut", g); ch.range = F.rangeName(g); return; }
        return addChart(a, g);
      }
      if (a === "pivot") return pivotDialog();
      snap();
      if (a === "totals") {
        const r = g.r2 + 1;
        sh().cells[ref(g.c1, r)] = { v: "Total", s: { b: 1 } };
        numCols.forEach((x) => { const c = g.c1 + x.i; sh().cells[ref(c, r)] = { f: `=SUM(${ref(c, head ? g.r1 + 1 : g.r1)}:${ref(c, g.r2)})`, s: Object.assign({}, (cell(c, g.r2) || {}).s, { b: 1 }) }; });
        OX.toast("Totals added under the table", "ok");
      } else if (a === "table") {
        for (let c = g.c1; c <= g.c2; c++) {
          if (head) { const k = ref(c, g.r1); sh().cells[k] = Object.assign(sh().cells[k] || {}, { s: Object.assign({}, (sh().cells[k] || {}).s, { b: 1, bg: "#0b7a4b", c: "#ffffff" }) }); }
          for (let r = head ? g.r1 + 1 : g.r1; r <= g.r2; r++) if ((r - g.r1) % 2 === 0) { const k = ref(c, r); sh().cells[k] = Object.assign(sh().cells[k] || {}, { s: Object.assign({}, (sh().cells[k] || {}).s, { bg: "#f0fdf4" }) }); }
        }
        if (head && !sh().freeze.r) sh().freeze = { r: g.r1 + 1, c: sh().freeze.c || 0 };
      } else if (a === "scale" || a === "bars") {
        numCols.forEach((x) => sh().cf.push({ range: F.rangeName({ c1: g.c1 + x.i, c2: g.c1 + x.i, r1: head ? g.r1 + 1 : g.r1, r2: g.r2 }), type: a === "scale" ? "scale" : "bar", style: a === "bars" ? { bg: "#257de0" } : {} }));
      }
      changed(true);
    }));
  }
  function sideHelp() {
    side.innerHTML = sideHead("bi-life-preserver", "Help & tips") + `
      <div class="xs-tipline"><b>Formulas</b> start with <span class="ox-kbd">=</span>. Try <code>=SUM(B2:B10)</code>, <code>=AVERAGE(…)</code>, <code>=IF(B2&gt;100,"big","small")</code>. Click cells while typing to add them.</div>
      <div class="xs-tipline"><b>Fix a reference</b> with <span class="ox-kbd">$</span> (press <span class="ox-kbd">F4</span>): <code>$B$1</code> stays the same when you copy the formula down.</div>
      <div class="xs-tipline"><b>Fill</b>: drag the small green square at the corner of the selection. Numbers, dates, Mon/Tue, Jan/Feb and "Item 1" continue by themselves. Double-click it to fill to the end of the table.</div>
      <div class="xs-tipline"><b>Pivot table</b>: click inside a table and press <i class="bi bi-grid-1x2"></i> Pivot — e.g. total sales by plan, or by month.</div>
      <div class="xs-tipline"><b>Charts</b>: select labels and numbers (with the header row) and press <i class="bi bi-bar-chart-line"></i> Chart.</div>
      <div class="xs-tipline"><b>✨ Analyze</b> reads the selected table: totals, highest and lowest, trends, unusual values — and builds charts for you.</div>
      <h6 class="small fw-bold mt-3">Keyboard</h6>
      <table class="table table-sm small"><tbody>
        ${[["Enter / Tab", "Next cell down / right"], ["F2", "Edit the cell"], ["Ctrl+Z / Ctrl+Y", "Undo / redo"], ["Ctrl+Arrow", "Jump to the edge of the data"], ["Shift+Arrow", "Select more"], ["Alt+=", "AutoSum"], ["Ctrl+;", "Today's date"], ["Ctrl+D", "Fill down"], ["Ctrl+F / Ctrl+H", "Find / replace"], ["Alt+Enter", "New line in a cell"], ["F4", "$ in a reference"]].map(([k, v]) => `<tr><td><span class="ox-kbd">${k}</span></td><td>${v}</td></tr>`).join("")}
      </tbody></table>
      <button class="btn btn-sm btn-light w-100" data-fx><i>fx</i> All functions with examples</button>`;
    wireClose(); $("[data-fx]", side).onclick = () => openSide("fx");
  }

  // ───────────────────────── freeze ─────────────────────────
  function freezeMenu(anchor) {
    const set = (r, c) => () => { if (RO) return; snap(); sh().freeze = { r, c }; scroll.scrollTop = 0; scroll.scrollLeft = 0; changed(); };
    OX.menu(anchor, [{ label: "Top row", icon: "bi-layout-split", on: set(1, 0) }, { label: "First column", icon: "bi-layout-sidebar", on: set(0, 1) },
      { label: `Up to ${ref(S.c, S.r)} (rows above, columns left)`, icon: "bi-grid", on: set(S.r, S.c) }, { label: "Unfreeze", icon: "bi-x", on: set(0, 0) }]);
  }

  // ───────────────────────── sheet tabs ─────────────────────────
  function tabs() {
    const host = $("#xsTabs");
    host.innerHTML = book.sheets.map((s, i) => `<button class="xs-tab ${i === si ? "on" : ""}" data-i="${i}" style="${okColor(s.color || "") ? `--tab:${s.color}` : ""}">${okColor(s.color || "") ? `<span class="dot" style="background:${s.color}"></span>` : ""}${s.pivot ? '<i class="bi bi-grid-1x2 me-1"></i>' : ""}${esc(s.name)}</button>`).join("");
    $$(".xs-tab", host).forEach((b) => {
      const i = +b.dataset.i;
      b.onmousedown = (e) => { if (S.edit) e.preventDefault(); };      // keep the formula being written
      b.onclick = () => switchTo(i);
      b.ondblclick = () => renameSheet(i);
      b.oncontextmenu = (e) => {
        e.preventDefault(); switchTo(i);
        OX.menu({ x: e.clientX, y: e.clientY - 200 }, [
          { label: "Rename", icon: "bi-pencil", disabled: RO, on: () => renameSheet(i) },
          { label: "Duplicate", icon: "bi-files", disabled: RO, on: () => { snap(); const c = JSON.parse(JSON.stringify(book.sheets[i])); c.id = OX.uid("s"); c.name = uniqueName(c.name + " copy"); book.sheets.splice(i + 1, 0, c); switchTo(i + 1); changed(true); } },
          { label: "Colour", icon: "bi-palette", disabled: RO, on: async () => { const v = await OX.ask("Tab colour", "A colour like #dc2626 (empty for none)", book.sheets[i].color || ""); if (v !== null) { snap(); book.sheets[i].color = /^#[0-9a-f]{6}$/i.test(v) ? v : undefined; tabs(); changed(); } } },
          { label: "Move left", icon: "bi-arrow-left", disabled: RO || i === 0, on: () => { snap(); const [x] = book.sheets.splice(i, 1); book.sheets.splice(i - 1, 0, x); switchTo(i - 1); changed(true); } },
          { label: "Move right", icon: "bi-arrow-right", disabled: RO || i === book.sheets.length - 1, on: () => { snap(); const [x] = book.sheets.splice(i, 1); book.sheets.splice(i + 1, 0, x); switchTo(i + 1); changed(true); } },
          ...(book.sheets[i].pivot ? [{ label: "Refresh pivot table", icon: "bi-arrow-repeat", disabled: RO, on: refreshPivot }, { label: "Change pivot table", icon: "bi-sliders", disabled: RO, on: () => pivotDialog(book.sheets[i].pivot) }] : []),
          { label: "Download this sheet as CSV", icon: "bi-filetype-csv", on: () => OX.exportNow(FID, "csv", Object.assign(() => book, { sheet: () => si }), false) },
          { sep: 1 }, { label: "Delete", icon: "bi-trash", disabled: RO || book.sheets.length === 1, on: async () => { if (await OX.confirm("Delete this sheet?", `“${esc(book.sheets[i].name)}” and everything on it. You can undo.`, "Delete", true)) { snap(); book.sheets.splice(i, 1); switchTo(Math.max(0, i - 1)); changed(true); } } }]);
      };
    });
  }
  function switchTo(i) {
    if (S.edit && pointable()) {                     // pointing at another sheet while writing a formula
      si = i; tabs(); S.ac = 0; ext = null; MM = mergeMaps(); applyFilter(); layout(); draw(); return;
    }
    if (S.edit) commit();
    si = i; S.chart = null; ext = null; cfCache = null; MM = mergeMaps(); applyFilter();
    S.nC = 26; S.nR = 120; layout(); scroll.scrollTop = 0; scroll.scrollLeft = 0;
    tabs(); drawCharts(); select(0, 0);
    if (sh().pivot) OX.toast(`This is a pivot table. <a href="#" id="xsRefP">Refresh it</a> when the data changes.`, "", 4000), setTimeout(() => { const a = $("#xsRefP"); if (a) a.onclick = (e) => { e.preventDefault(); refreshPivot(); }; }, 50);
  }
  async function renameSheet(i) {
    if (RO) return;
    const old = book.sheets[i].name, n = await OX.ask("Rename sheet", "Name", old);
    if (!n || n === old) return;
    if (book.sheets.some((s, k) => k !== i && s.name.toLowerCase() === n.toLowerCase())) return OX.toast("Another sheet has that name", "warn");
    snap();
    book.sheets[i].name = n.slice(0, 60);
    // formulas that point at the old name follow
    const re = new RegExp("(^|[^\\w.'])(" + old.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "|'" + old.replace(/'/g, "''").replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "')!", "gi");
    book.sheets.forEach((s) => { for (const k in s.cells) if (s.cells[k].f) s.cells[k].f = s.cells[k].f.replace(re, (m, p) => p + sheetRef(n) + "!"); if (s.pivot && s.pivot.source) s.pivot.source = s.pivot.source.replace(re, (m, p) => p + sheetRef(n) + "!"); });
    tabs(); changed();
  }
  $("#xsAdd").onclick = () => { if (RO) return; snap(); book.sheets.push(blankSheet(uniqueName("Sheet" + (book.sheets.length + 1)))); switchTo(book.sheets.length - 1); changed(true); };

  // ───────────────────────── toolbar and menus ─────────────────────────
  $$("#xsTools [data-a]").forEach((b) => (b.onclick = (e) => {
    const a = b.dataset.a;
    if (S.edit && !["fx"].includes(a)) commit();
    const acts = {
      undo: doUndo, redo: doRedo, fmt: () => fmtMenu(b), cur: () => style({ fmt: "cur:GMD" }), pct: () => style({ fmt: "pct" }), "dec-": () => decimals(-1), "dec+": () => decimals(1),
      b: () => toggle("b"), i: () => toggle("i"), u: () => toggle("u"), st: () => toggle("st"), color: () => colorMenu(b, "c"), fill: () => colorMenu(b, "bg"), border: () => borderMenu(b),
      "al-left": () => style({ al: "left" }), "al-center": () => style({ al: "center" }), "al-right": () => style({ al: "right" }), wrap: () => toggle("wrap"), merge,
      sum: autoSum, fx: () => openSide("fx"), build: () => window.OXBUILD && OXBUILD.open(), sortAZ: () => sortSel(true), sortZA: () => sortSel(false), filter: toggleFilter, chart: () => addChart(), pivot: () => pivotDialog(),
      cf: cfDialog, analyze: () => openSide("analyze"), freeze: () => freezeMenu(b), find: () => findDialog(!RO),
    };
    acts[a] && acts[a](e);
    if (!["fmt", "color", "fill", "border", "freeze"].includes(a) && !S.edit) keyEl.focus({ preventScroll: true });
  }));
  $("#xsFx").onclick = () => openSide("fx");
  $("#oxHelp").onclick = () => openSide("help");
  $("#oxExport").onclick = (e) => OX.exportMenu(e.currentTarget, FID, ["xlsx", "pdf", "csv"], Object.assign(() => book, { sheet: () => si }));
  const MENUS = {
    File: () => [{ label: "New spreadsheet", icon: "bi-file-earmark-plus", on: () => newDoc("sheet") }, { label: "Make a copy", icon: "bi-files", on: saveCopy },
      { label: "Download as Excel", icon: "bi-file-earmark-excel", on: () => OX.exportNow(FID, "xlsx", () => book, false) },
      { label: "Download as PDF", icon: "bi-file-earmark-pdf", on: () => OX.exportNow(FID, "pdf", () => book, false) },
      { label: "Save a PDF next to it", icon: "bi-folder-plus", on: () => OX.exportNow(FID, "pdf", () => book, true) },
      { label: "Print", icon: "bi-printer", kbd: "Ctrl+P", on: () => OX.exportNow(FID, "pdf", () => book, false) },
      { sep: 1 }, { label: "Version history (in Files)", icon: "bi-clock-history", on: () => window.open(`/files/f/${B.file.folder}/?details=${FID}`, "_blank") },
      { label: "Office home", icon: "bi-grid", on: () => (location.href = "/files/office/") }],
    Edit: () => [{ label: "Undo", icon: "bi-arrow-counterclockwise", kbd: "Ctrl+Z", on: doUndo }, { label: "Redo", icon: "bi-arrow-clockwise", kbd: "Ctrl+Y", on: doRedo }, { sep: 1 },
      { label: "Find", icon: "bi-search", kbd: "Ctrl+F", on: () => findDialog(false) }, { label: "Find and replace", icon: "bi-arrow-left-right", kbd: "Ctrl+H", disabled: RO, on: () => findDialog(true) },
      { sep: 1 }, { label: "Fill down", icon: "bi-arrow-down-square", kbd: "Ctrl+D", disabled: RO, on: () => S.sel.r2 > S.sel.r1 && fill({ c1: S.sel.c1, r1: S.sel.r1, c2: S.sel.c2, r2: S.sel.r1 }, S.sel) },
      { label: "Clear", icon: "bi-eraser", kbd: "Del", disabled: RO, on: clearSel }],
    Insert: () => [{ label: "Row above", icon: "bi-arrow-bar-up", disabled: RO, on: () => insertDelete(true, S.sel.r1, 1) }, { label: "Column left", icon: "bi-arrow-bar-left", disabled: RO, on: () => insertDelete(false, S.sel.c1, 1) },
      { label: "Sheet", icon: "bi-plus-square", disabled: RO, on: () => $("#xsAdd").click() }, { sep: 1 },
      { label: "Chart", icon: "bi-bar-chart-line", disabled: RO, on: () => addChart() }, { label: "Pivot table", icon: "bi-grid-1x2", disabled: RO, on: () => pivotDialog() },
      { label: "Function", icon: "bi-calculator", on: () => openSide("fx") }, { label: "Formula builder", icon: "bi-puzzle", disabled: RO, on: () => window.OXBUILD && OXBUILD.open() }, { label: "Note", icon: "bi-sticky", disabled: RO, on: noteDialog },
      { label: "Drop-down list", icon: "bi-menu-down", disabled: RO, on: validationDialog }, { label: "Today's date", icon: "bi-calendar-event", kbd: "Ctrl+;", disabled: RO, on: () => { const d = new Date(); startEdit(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`); } }],
    Format: () => [{ label: "Number format", icon: "bi-123", on: () => fmtMenu($("[data-a=fmt]")) }, { label: "Highlight cells", icon: "bi-palette2", disabled: RO, on: cfDialog },
      { label: "Merge cells", icon: "bi-arrows-collapse-vertical", disabled: RO, on: merge }, { label: "Freeze", icon: "bi-snow", on: () => freezeMenu($("[data-a=freeze]")) },
      { label: "Fit column width", icon: "bi-arrows-expand-vertical", disabled: RO, on: () => autofit(S.c) },
      { label: "Clear formatting", icon: "bi-type", disabled: RO, on: () => { snap(); eachSel((c, r, k) => { const y = sh().cells[k]; if (y) { delete y.s; if (y.v === undefined && !y.f && !y.n) delete sh().cells[k]; } }); changed(); } }],
    Data: () => [{ label: "Sort A → Z", icon: "bi-sort-alpha-down", disabled: RO, on: () => sortSel(true) }, { label: "Sort Z → A", icon: "bi-sort-alpha-up-alt", disabled: RO, on: () => sortSel(false) },
      { label: sh().filter ? "Remove filter" : "Filter", icon: "bi-funnel", disabled: RO, on: toggleFilter }, { label: "Drop-down list", icon: "bi-menu-down", disabled: RO, on: validationDialog },
      { sep: 1 }, { label: "Pivot table", icon: "bi-grid-1x2", disabled: RO, on: () => pivotDialog() },
      ...(sh().pivot ? [{ label: "Refresh this pivot table", icon: "bi-arrow-repeat", disabled: RO, on: refreshPivot }] : []),
      { label: "Analyze", icon: "bi-stars", on: () => openSide("analyze") }, { label: "Remove duplicate rows", icon: "bi-layers", disabled: RO, on: dedupe }],
    Help: () => [{ label: "Help & tips", icon: "bi-life-preserver", kbd: "F1", on: () => openSide("help") }, { label: "Functions with examples", icon: "bi-calculator", on: () => openSide("fx") },
      { label: "The manual", icon: "bi-book", on: () => window.open("/help/", "_blank") }],
  };
  $("#oxMenus").innerHTML = Object.keys(MENUS).map((k) => `<button data-m="${k}">${k}</button>`).join("");
  $$("#oxMenus [data-m]").forEach((b) => (b.onclick = () => OX.menu(b, MENUS[b.dataset.m]())));
  async function newDoc(kind) { try { const d = await OX.api("/files/office/api/new/", { kind, folder: B.file.folder }); window.open(d.url, "_blank"); } catch (e) { OX.fail(e); } }
  function dedupe() {
    const g = tableRange(), head = hasHeader(g), seen = new Set(), keep = [];
    for (let r = head ? g.r1 + 1 : g.r1; r <= g.r2; r++) { const k = []; for (let c = g.c1; c <= g.c2; c++) k.push(shown(c, r).toLowerCase()); const key = k.join("\u0001"); if (!seen.has(key)) { seen.add(key); keep.push(r); } }
    const total = g.r2 - (head ? g.r1 + 1 : g.r1) + 1, gone = total - keep.length;
    if (!gone) return OX.toast("No duplicate rows");
    snap();
    const rows = keep.map((r) => { const o = {}; for (let c = g.c1; c <= g.c2; c++) o[c] = sh().cells[ref(c, r)]; return [r, o]; });
    for (let r = head ? g.r1 + 1 : g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) delete sh().cells[ref(c, r)];
    rows.forEach(([r0, o], i) => { const r = (head ? g.r1 + 1 : g.r1) + i; for (const c in o) if (o[c]) { const y = JSON.parse(JSON.stringify(o[c])); if (y.f) y.f = F.shift(y.f, 0, r - r0); sh().cells[ref(+c, r)] = y; } });
    changed(true); OX.toast(`Removed ${gone} duplicate row${gone === 1 ? "" : "s"}`, "ok");
  }
  OX.keys({ "f1": () => openSide("help"), "!ctrl+p": () => { OX.exportNow(FID, "pdf", () => book, false); } });

  // ───────────────────────── start ─────────────────────────
  const fresh = eng.recalc();
  applyFilter(); layout(); tabs(); drawCharts(); sizeView(); select(0, 0);
  keyEl.focus({ preventScroll: true });
  if (fresh.length && !RO) saver.dirty();                     // a template or an import: keep the computed results
  document.title = B.file.name.replace(/\.ehsheet$/i, "") + " · Sheets";
  if (localStorage.getItem("ox-sheet-hello") !== "1") {
    localStorage.setItem("ox-sheet-hello", "1");
    setTimeout(() => OX.toast("Tip: select a table and press <b>✨ Analyze</b> — or <b>Pivot</b> to sum it up by groups.", "", 7000), 900);
  }
  // live volatile functions (TODAY, NOW, RAND) every minute
  setInterval(() => { if (eng.vol.size && !S.edit) { eng.recalc(); draw(); } }, 60000);
  const flush = async () => { if (RO) return; if (S.edit) commit(0, 0); if (saver.pending) await saver.now(); for (let i = 0; saver.pending && i < 60; i++) await new Promise((r) => setTimeout(r, 100)); if (saver.pending) throw new Error("This spreadsheet could not be saved just now. Try again in a moment."); };
  // what Easy changed: shown at once, and Ctrl+Z knows the step
  const load = (content, rev) => { snap(); REV = rev; book.fns = content.fns || book.fns; learn(); book.sheets = normalize(content).sheets; si = Math.min(si, book.sheets.length - 1); quiet = true; try { changed(true); } finally { quiet = false; } tabs(); };
  // light cells up: glow("Data", ["B3", …]) – what the last refresh of a live file brought
  const glow = (name, cells) => { S.glow = cells && cells.length ? { name, cells: new Set(cells) } : null; draw(); };
  // where a range stands on the screen (what of it can be seen)
  const rectOf = (g) => {
    const b = view.getBoundingClientRect(), f = fz(), X = (c) => HW + (c < f.c ? CX[c] : CX[c] - scroll.scrollLeft), Y = (r) => HH + (r < f.r ? RY[r] : RY[r] - scroll.scrollTop);
    const l = Math.max(HW, X(g.c1)), t = Math.max(HH, Y(g.r1)), r = Math.min(VW, X(Math.min(g.c2, S.nC - 1) + 1)), d = Math.min(VH, Y(Math.min(g.r2, S.nR - 1) + 1));
    return r > l && d > t ? { left: b.left + l, top: b.top + t, right: b.left + r, bottom: b.top + d } : null;
  };
  learn();
  const hands = { RO, S, F, eng, sh, val, cell, ref, colName, style, toggle, snap, changed, setCell, sortSel, dedupe, addChart, merge, fill, autofit, clearSel, tableRange, hasHeader, selectRange, eachSel, extent, rectOf, startEdit, commit, openSide, cfDialog, mine, keepFn, sheetRef, decimals, cancelEdit,
    get si() { return si; }, get undone() { return undo.length; }, undoTo: (n) => { while (undo.length > n) doUndo(); }, back: () => keyEl.focus({ preventScroll: true }) };
  window.OXSHEET = { hands, glow, book, select, recalc: () => changed(), flush, load, where: () => ({ sheet: sh().name, range: F.rangeName(S.sel), many: S.sel.c1 !== S.sel.c2 || S.sel.r1 !== S.sel.r2 }), go: (name, c, r) => { const i = book.sheets.findIndex((x) => x.name.toLowerCase() === String(name || sh().name).toLowerCase()); if (i < 0) return false; if (i !== si) switchTo(i); select(c, r); return true; } };
})();
