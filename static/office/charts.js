/* EasyOffice charts: small SVG charts for Sheets, Slides, Forms results and the Planner. No library, works offline.

   OXC.draw(el, {type, cats, series: [{name, values}], title, stacked, fmt, legend})
     type: column | bar | line | area | pie | doughnut | scatter
   OXC.fromGrid(rows, {type, byRow})  first row = series names, first column = categories
   Colours follow the series in a fixed order (never by rank); one series → no legend; a tooltip on every mark. */
(function () {
  "use strict";
  const OXC = (window.OXC = {});
  const NS = "http://www.w3.org/2000/svg";
  OXC.PAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
  OXC.TYPES = { column: "Columns", bar: "Bars", line: "Line", area: "Area", pie: "Pie", doughnut: "Doughnut", scatter: "Scatter" };
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function el(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs || {}) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function nice(max, min) {
    min = Math.min(0, min || 0);
    if (max === min) max = min + 1;
    const span = max - min, raw = span / 4, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
    const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(10));
    return { lo, hi, ticks };
  }
  OXC.short = function (v) {
    const a = Math.abs(v);
    if (a >= 1e9) return +(v / 1e9).toFixed(1) + "B";
    if (a >= 1e6) return +(v / 1e6).toFixed(1) + "M";
    if (a >= 1e4) return +(v / 1e3).toFixed(1) + "k";
    return (Math.round(v * 100) / 100).toLocaleString();
  };
  OXC.fromGrid = function (rows, opt) {
    opt = opt || {};
    rows = (rows || []).filter((r) => r && r.some((v) => v !== "" && v != null));
    if (!rows.length) return { cats: [], series: [] };
    if (opt.byRow) rows = rows[0].map((_, c) => rows.map((r) => r[c]));
    const num = (v) => typeof v === "number" ? v : (v === "" || v == null || isNaN(+String(v).replace(/,/g, ""))) ? null : +String(v).replace(/,/g, "");
    const headed = rows.length > 1 && rows[0].slice(1).some((v) => v !== "" && num(v) === null);
    const head = headed ? rows[0] : rows[0].map((_, i) => i ? "Series " + i : "");
    const body = headed ? rows.slice(1) : rows;
    const labelled = body.some((r) => num(r[0]) === null) || body[0].length === 1 ? true : opt.type === "pie";
    const first = labelled ? 1 : 0;
    const cats = body.map((r, i) => labelled ? String(r[0] ?? "") : String(i + 1));
    const series = [];
    for (let c = first; c < (head.length || 1); c++) series.push({ name: String(head[c] ?? "Series " + c), values: body.map((r) => num(r[c]) ?? 0) });
    return { cats, series: series.length ? series : [{ name: "", values: body.map((r) => num(r[0]) ?? 0) }] };
  };

  let tipEl = null;
  function tip(html, x, y) {
    if (!tipEl) { tipEl = document.createElement("div"); tipEl.className = "oxc-tip"; document.body.appendChild(tipEl); }
    if (!html) { tipEl.style.display = "none"; return; }
    tipEl.innerHTML = html; tipEl.style.display = "block";
    const r = tipEl.getBoundingClientRect();
    tipEl.style.left = Math.min(window.innerWidth - r.width - 8, x + 14) + "px";
    tipEl.style.top = Math.max(8, y - r.height - 10) + "px";
  }
  OXC.hideTip = () => tip("");

  OXC.draw = function (host, spec, size) {
    spec = spec || {};
    const PAL = spec.colors && spec.colors.length ? spec.colors : OXC.PAL;
    const W = Math.max(160, (size && size.w) || host.clientWidth || 480);
    const H = Math.max(110, (size && size.h) || host.clientHeight || 280);
    host.innerHTML = "";
    host.classList.add("oxc");
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", height: "100%", role: "img", "aria-label": spec.title || "Chart" }, host);
    const fmt = spec.fmt || OXC.short;
    const cats = (spec.cats || []).map(String);
    const series = (spec.series || []).slice(0, 8).map((s) => ({ name: String(s.name ?? ""), values: (s.values || []).map((v) => +v || 0) }));
    const type = spec.type || "column";
    let top = 8;
    if (spec.title) { el("text", { x: W / 2, y: 18, "text-anchor": "middle", class: "oxc-title" }, svg).textContent = spec.title; top = 30; }
    const legend = spec.legend !== false && (series.length > 1 || type === "pie" || type === "doughnut");
    const names = type === "pie" || type === "doughnut" ? cats : series.map((s) => s.name);
    let bottom = H - 6;
    if (legend && names.length) {
      const lg = el("g", { class: "oxc-legend" }, svg);
      let x = 8, y = H - 8, rows = 1;
      names.slice(0, 16).forEach((n, i) => {
        const w = Math.min(160, 18 + String(n).length * 6.4);
        if (x + w > W - 4) { x = 8; y -= 16; rows++; }
        el("rect", { x, y: y - 9, width: 10, height: 10, rx: 2, fill: PAL[i % PAL.length] }, lg);
        const t = el("text", { x: x + 14, y }, lg); t.textContent = String(n).slice(0, 24);
        x += w + 8;
      });
      if (rows > 1) { lg.querySelectorAll("rect,text").forEach((n) => { const yy = +n.getAttribute("y"); n.setAttribute("y", yy + (rows - 1) * 16); }); }
      bottom = H - 10 - rows * 16;
    }
    if (!cats.length || !series.length) {
      el("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "oxc-empty" }, svg).textContent = "No numbers to chart yet";
      return svg;
    }
    if (type === "pie" || type === "doughnut") return pie(svg, cats, series[0], { W, H, top, bottom, fmt, hole: type === "doughnut", PAL });
    if (type === "scatter") return scatter(svg, series, cats, { W, H, top, bottom, fmt, PAL });
    const horiz = type === "bar";
    const stacked = !!spec.stacked && (type === "column" || type === "bar" || type === "area");
    let mx = -Infinity, mn = Infinity;
    if (stacked) cats.forEach((_, i) => { let p = 0, n = 0; series.forEach((s) => { const v = s.values[i] || 0; v >= 0 ? (p += v) : (n += v); }); mx = Math.max(mx, p); mn = Math.min(mn, n); });
    else series.forEach((s) => s.values.forEach((v) => { mx = Math.max(mx, v); mn = Math.min(mn, v); }));
    const sc = nice(mx, mn);
    const labW = horiz ? Math.min(W * 0.3, 10 + Math.max(...cats.map((c) => c.length)) * 6.2) : Math.max(...sc.ticks.map((t) => fmt(t).length)) * 6.4 + 10;
    const L = labW + 4, R = W - 10, T = top + 4, B = bottom - (horiz ? 18 : 20);
    const grid = el("g", { class: "oxc-grid" }, svg);
    const val = (v) => horiz ? L + (v - sc.lo) / (sc.hi - sc.lo) * (R - L) : B - (v - sc.lo) / (sc.hi - sc.lo) * (B - T);
    sc.ticks.forEach((t) => {
      const p = val(t);
      if (horiz) { el("line", { x1: p, x2: p, y1: T, y2: B }, grid); el("text", { x: p, y: B + 14, "text-anchor": "middle", class: "oxc-ax" }, svg).textContent = fmt(t); }
      else { el("line", { x1: L, x2: R, y1: p, y2: p }, grid); el("text", { x: L - 6, y: p + 4, "text-anchor": "end", class: "oxc-ax" }, svg).textContent = fmt(t); }
    });
    const n = cats.length, slot = (horiz ? B - T : R - L) / n;
    const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((horiz ? B - T : R - L) / (horiz ? 16 : 54)))));
    cats.forEach((c, i) => {
      if (i % every) return;
      const p = (horiz ? T : L) + slot * (i + 0.5);
      const t = horiz ? el("text", { x: L - 6, y: p + 4, "text-anchor": "end", class: "oxc-ax" }, svg) : el("text", { x: p, y: B + 15, "text-anchor": "middle", class: "oxc-ax" }, svg);
      const room = horiz ? Math.floor((L - 10) / 6.2) : Math.max(3, Math.floor((slot * every - 6) / 6.4));
      t.textContent = c.length > room ? c.slice(0, Math.max(1, room - 1)) + "…" : c;
      if (c.length > room) { const ttl = el("title", {}, t); ttl.textContent = c; }
    });
    const zero = val(Math.max(sc.lo, 0));
    const marks = el("g", {}, svg);
    const tipFor = (i) => `<b>${esc(cats[i])}</b>` + series.map((s, k) => `<div><i style="background:${PAL[k % PAL.length]}"></i>${series.length > 1 ? esc(s.name) + ": " : ""}<b>${esc(fmt(s.values[i] || 0))}</b></div>`).join("");
    if (type === "line" || type === "area") {
      const xs = (i) => L + slot * (i + 0.5);
      const base = cats.map(() => 0);
      series.forEach((s, k) => {
        const ys = s.values.map((v, i) => stacked ? (base[i] += v) : v);
        const pts = ys.map((v, i) => `${xs(i).toFixed(1)},${val(v).toFixed(1)}`);
        if (type === "area") {
          const prev = stacked ? ys.map((v, i) => v - s.values[i]) : cats.map(() => Math.max(sc.lo, 0));
          const back = prev.map((v, i) => `${xs(i).toFixed(1)},${val(v).toFixed(1)}`).reverse();
          el("polygon", { points: pts.concat(back).join(" "), fill: PAL[k % PAL.length], "fill-opacity": 0.22 }, marks);
        }
        el("polyline", { points: pts.join(" "), fill: "none", stroke: PAL[k % PAL.length], "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, marks);
        if (n <= 24) ys.forEach((v, i) => el("circle", { cx: xs(i), cy: val(v), r: 3, fill: PAL[k % PAL.length], stroke: "var(--oxc-surface,#fff)", "stroke-width": 2 }, marks));
      });
      const cross = el("line", { y1: T, y2: B, class: "oxc-cross", visibility: "hidden" }, svg);
      const hit = el("rect", { x: L, y: T, width: R - L, height: B - T, fill: "transparent" }, svg);
      hit.addEventListener("mousemove", (e) => {
        const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width;
        const i = Math.max(0, Math.min(n - 1, Math.floor((x - L) / slot)));
        cross.setAttribute("x1", xs(i)); cross.setAttribute("x2", xs(i)); cross.setAttribute("visibility", "visible");
        tip(tipFor(i), e.clientX, e.clientY);
      });
      hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); tip(""); });
      return svg;
    }
    const groups = stacked ? 1 : series.length;
    const bw = Math.max(2, Math.min(48, slot * 0.72 / groups - 2));
    const pos = cats.map(() => 0), neg = cats.map(() => 0);
    series.forEach((s, k) => {
      s.values.forEach((v, i) => {
        let a, b;
        if (stacked) { if (v >= 0) { a = pos[i]; b = (pos[i] += v); } else { a = neg[i]; b = (neg[i] += v); } }
        else { a = 0; b = v; }
        const p1 = val(stacked ? a : Math.max(sc.lo, 0)), p2 = val(b);
        const off = (horiz ? T : L) + slot * i + (slot - (bw + 2) * groups + 2) / 2 + (stacked ? 0 : k * (bw + 2));
        const len = Math.abs(p2 - p1), r = Math.min(4, bw / 2, len);
        let d;
        if (!horiz) {
          const x = off, up = p2 < p1, y0 = p1, y1 = p2;
          d = up ? `M${x},${y0}V${y1 + r}Q${x},${y1} ${x + r},${y1}H${x + bw - r}Q${x + bw},${y1} ${x + bw},${y1 + r}V${y0}Z`
                 : `M${x},${y0}V${y1 - r}Q${x},${y1} ${x + r},${y1}H${x + bw - r}Q${x + bw},${y1} ${x + bw},${y1 - r}V${y0}Z`;
          if (stacked && k < series.length - 1) d = `M${x},${Math.min(y0, y1)}h${bw}v${len}h${-bw}Z`;
        } else {
          const y = off, right = p2 > p1, x0 = p1, x1 = p2;
          d = right ? `M${x0},${y}H${x1 - r}Q${x1},${y} ${x1},${y + r}V${y + bw - r}Q${x1},${y + bw} ${x1 - r},${y + bw}H${x0}Z`
                    : `M${x0},${y}H${x1 + r}Q${x1},${y} ${x1},${y + r}V${y + bw - r}Q${x1},${y + bw} ${x1 + r},${y + bw}H${x0}Z`;
          if (stacked && k < series.length - 1) d = `M${Math.min(x0, x1)},${y}h${len}v${bw}h${-len}Z`;
        }
        const m = el("path", { d, fill: PAL[k % PAL.length], class: "oxc-bar" }, marks);
        if (stacked) m.setAttribute("stroke", "var(--oxc-surface,#fff)"), m.setAttribute("stroke-width", 1);
        m.addEventListener("mousemove", (e) => tip(tipFor(i), e.clientX, e.clientY));
        m.addEventListener("mouseleave", () => tip(""));
      });
    });
    if (sc.lo < 0) el("line", horiz ? { x1: zero, x2: zero, y1: T, y2: B, class: "oxc-zero" } : { x1: L, x2: R, y1: zero, y2: zero, class: "oxc-zero" }, svg);
    if (series.length === 1 && n <= 12 && spec.labels !== false) {
      series[0].values.forEach((v, i) => {
        const p = (horiz ? T : L) + slot * (i + 0.5);
        const t = horiz ? el("text", { x: val(v) + (v >= 0 ? 5 : -5), y: p + 4, "text-anchor": v >= 0 ? "start" : "end", class: "oxc-val" }, svg)
                        : el("text", { x: p, y: val(v) + (v >= 0 ? -5 : 13), "text-anchor": "middle", class: "oxc-val" }, svg);
        t.textContent = fmt(v);
      });
    }
    return svg;
  };

  function pie(svg, cats, s, o) {
    const PAL = o.PAL;
    const vals = s.values.map((v) => Math.max(0, v || 0));
    const tot = vals.reduce((a, b) => a + b, 0) || 1;
    const cx = o.W / 2, cy = o.top + (o.bottom - o.top) / 2, R = Math.max(20, Math.min(o.W, o.bottom - o.top) / 2 - 8);
    const r0 = o.hole ? R * 0.58 : 0;
    let a = -Math.PI / 2;
    vals.forEach((v, i) => {
      if (!v) return;
      const sweep = v / tot * Math.PI * 2, a2 = a + sweep, big = sweep > Math.PI ? 1 : 0;
      const p = (rad, ang) => `${(cx + Math.cos(ang) * rad).toFixed(2)},${(cy + Math.sin(ang) * rad).toFixed(2)}`;
      const d = sweep >= Math.PI * 2 - 1e-6
        ? `M${cx - R},${cy}a${R},${R} 0 1,0 ${2 * R},0a${R},${R} 0 1,0 ${-2 * R},0` + (r0 ? `M${cx - r0},${cy}a${r0},${r0} 0 1,1 ${2 * r0},0a${r0},${r0} 0 1,1 ${-2 * r0},0` : "")
        : `M${p(R, a)}A${R},${R} 0 ${big},1 ${p(R, a2)}` + (r0 ? `L${p(r0, a2)}A${r0},${r0} 0 ${big},0 ${p(r0, a)}Z` : `L${cx},${cy}Z`);
      const m = el("path", { d, fill: PAL[i % PAL.length], stroke: "var(--oxc-surface,#fff)", "stroke-width": 2, "fill-rule": "evenodd", class: "oxc-bar" }, svg);
      const pct = Math.round(v / tot * 1000) / 10;
      m.addEventListener("mousemove", (e) => tip(`<b>${esc(cats[i])}</b><div><i style="background:${PAL[i % PAL.length]}"></i><b>${esc(o.fmt(v))}</b> · ${pct}%</div>`, e.clientX, e.clientY));
      m.addEventListener("mouseleave", () => tip(""));
      if (sweep > 0.35 && R > 50) {
        const mid = a + sweep / 2, lr = r0 ? (R + r0) / 2 : R * 0.64;
        const t = el("text", { x: cx + Math.cos(mid) * lr, y: cy + Math.sin(mid) * lr + 4, "text-anchor": "middle", class: "oxc-pct" }, svg);
        t.textContent = pct + "%";
      }
      a = a2;
    });
    if (o.hole) {
      el("text", { x: cx, y: cy + 2, "text-anchor": "middle", class: "oxc-hole" }, svg).textContent = o.fmt(tot);
      el("text", { x: cx, y: cy + 18, "text-anchor": "middle", class: "oxc-ax" }, svg).textContent = "total";
    }
    return svg;
  }

  function scatter(svg, series, cats, o) {
    const PAL = o.PAL;
    // the first series is x, the others y (as in spreadsheets); with one series, x is the row number
    const xs = series.length > 1 ? series[0].values : cats.map((_, i) => i + 1);
    const ys = series.length > 1 ? series.slice(1, 4) : series;
    const sx = nice(Math.max(...xs), Math.min(...xs));
    let mx = -Infinity, mn = Infinity;
    ys.forEach((s) => s.values.forEach((v) => { mx = Math.max(mx, v); mn = Math.min(mn, v); }));
    const sy = nice(mx, mn);
    const L = Math.max(...sy.ticks.map((t) => o.fmt(t).length)) * 6.4 + 14, R = o.W - 10, T = o.top + 4, B = o.bottom - 20;
    const X = (v) => L + (v - sx.lo) / (sx.hi - sx.lo) * (R - L), Y = (v) => B - (v - sy.lo) / (sy.hi - sy.lo) * (B - T);
    const g = el("g", { class: "oxc-grid" }, svg);
    sy.ticks.forEach((t) => { el("line", { x1: L, x2: R, y1: Y(t), y2: Y(t) }, g); el("text", { x: L - 6, y: Y(t) + 4, "text-anchor": "end", class: "oxc-ax" }, svg).textContent = o.fmt(t); });
    sx.ticks.forEach((t) => { el("text", { x: X(t), y: B + 15, "text-anchor": "middle", class: "oxc-ax" }, svg).textContent = o.fmt(t); });
    ys.forEach((s, k) => s.values.forEach((v, i) => {
      const c = el("circle", { cx: X(xs[i]), cy: Y(v), r: 4.5, fill: PAL[k % PAL.length], "fill-opacity": 0.85, stroke: "var(--oxc-surface,#fff)", "stroke-width": 2 }, svg);
      c.addEventListener("mousemove", (e) => tip(`<b>${esc(cats[i] || "")}</b><div>${esc(series.length > 1 ? series[0].name : "x")}: <b>${esc(o.fmt(xs[i]))}</b></div><div><i style="background:${PAL[k % PAL.length]}"></i>${esc(s.name)}: <b>${esc(o.fmt(v))}</b></div>`, e.clientX, e.clientY));
      c.addEventListener("mouseleave", () => tip(""));
    }));
    return svg;
  }

  // a small table of the same numbers (for people who cannot tell the colours apart, or want the figures)
  OXC.table = function (spec) {
    const s = spec.series || [];
    return `<table class="table table-sm oxc-table"><thead><tr><th></th>${s.map((x) => `<th>${esc(x.name)}</th>`).join("")}</tr></thead><tbody>` +
      (spec.cats || []).map((c, i) => `<tr><th>${esc(c)}</th>${s.map((x) => `<td>${esc((spec.fmt || OXC.short)(x.values[i] || 0))}</td>`).join("")}</tr>`).join("") + "</tbody></table>";
  };
})();
