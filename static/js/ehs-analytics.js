/* EasyHotSpot traffic analytics: charts, ribbons, heatmap, world and threat maps. No libraries, works offline.
   EHSA.overview(el) · EHSA.map(el) · EHSA.threats(el) · EHSA.explore(el) — the data comes from /analytics/api/… */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const A = (window.EHSA = {});
  const RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Categorical slots, fixed order (checked for colour-blind separation); "Other" is a neutral, never a slot.
  const SLOTS = ["#0b7a4b", "#257de0", "#f47230", "#6a4ce2", "#f2a600", "#ee7fac"];
  const OTHER = "#b9beb9";
  const UNKNOWN_DIR = "#c9cdc9";
  // Status colours: only for how serious an attack is, always with a label next to them.
  const SEV = { critical: "#dc3c3d", high: "#f18a59", medium: "#fbb315", low: "#7fb0ff", info: "#9aa59f" };
  const SEV_ORDER = ["critical", "high", "medium", "low"];
  const SEV_LABEL = { critical: "Critical", high: "High", medium: "Medium", low: "Low", info: "Info" };
  // Well-known services keep their colour whatever the period, so a colour means the same thing everywhere.
  const PREFER = { "Web (secure)": 0, "Web": 1, "WhatsApp / chat": 2, "Calls (STUN)": 2, "DNS": 3, "DNS (secure)": 3,
    "Google Play / push": 4, "Apple push": 4, "Live video (RTMP)": 5, "Google Meet": 5, "Zoom": 5 };
  const PORTS = { 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 80: "Web", 443: "Web (secure)", 445: "Windows shares",
    1433: "MS SQL", 1900: "UPnP", 3306: "MySQL", 3389: "Remote desktop", 5060: "SIP phones", 5900: "VNC", 8080: "Web (alt)",
    8291: "Winbox", 8728: "RouterOS API", 1812: "RADIUS", 161: "SNMP", 123: "Time", 21: "FTP", 7547: "TR-069" };

  /* ------------------------------------------------------------------ small helpers */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = (t, a, p) => { const e = document.createElementNS(NS, t); for (const k in a || {}) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };
  const B = (v) => { v = +v || 0; const u = ["B", "KB", "MB", "GB", "TB", "PB"]; let i = 0;
    while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; } return (i ? v.toFixed(v < 10 ? 2 : 1) : Math.round(v)) + " " + u[i]; };
  const R = (bps) => { let v = +bps || 0; const u = ["bit/s", "kbit/s", "Mbit/s", "Gbit/s"]; let i = 0;
    while (v >= 1000 && i < 3) { v /= 1000; i++; } return (i ? v.toFixed(v < 10 ? 1 : 0) : Math.round(v)) + " " + u[i]; };
  const N = (v) => (+v || 0).toLocaleString();
  const pct = (v) => (v >= 10 ? Math.round(v) : (+v || 0).toFixed(1)) + "%";
  const get = async (url) => { const r = await fetch(url, { headers: { "x-requested-with": "fetch" }, credentials: "same-origin" });
    if (!r.ok) throw new Error(r.status); return r.json(); };
  const V = (root, v) => root.querySelector(`[data-v="${v}"]`);
  const K = (root, k, text) => root.querySelectorAll(`[data-k="${k}"]`).forEach((e) => (e.textContent = text));
  const longTime = (t) => new Date(t * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const empty = (box, text) => { box.innerHTML = `<div class="ea-empty"><i class="bi bi-hourglass-split"></i> ${esc(text || "Nothing counted for this period yet.")}</div>`; };
  const niceMax = (v) => { if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p; };
  const mix = (a, b, t) => { const h = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
    const x = h(a), y = h(b); return "#" + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, "0")).join(""); };
  let resizers = [];
  window.addEventListener("resize", (() => { let t; return () => { clearTimeout(t); t = setTimeout(() => resizers.forEach((f) => f()), 200); }; })());

  function colours(keys) {
    const map = {}, used = new Set();
    keys.forEach((k) => { if (k in PREFER && !used.has(PREFER[k])) { map[k] = SLOTS[PREFER[k]]; used.add(PREFER[k]); } });
    keys.forEach((k) => { if (map[k]) return; const i = SLOTS.findIndex((_, n) => !used.has(n));
      if (i >= 0) { map[k] = SLOTS[i]; used.add(i); } else map[k] = OTHER; });
    return map;
  }

  /* ------------------------------------------------------------------ tooltip */
  function tip(box) {
    let t = box.querySelector(":scope > .ea-tip");
    if (!t) { t = document.createElement("div"); t.className = "ea-tip"; t.hidden = true; box.appendChild(t); }
    return {
      show(html, ev) {
        const r = box.getBoundingClientRect();
        t.innerHTML = html; t.hidden = false;
        const w = t.offsetWidth, h = t.offsetHeight;
        let x = ev.clientX - r.left, y = ev.clientY - r.top;
        x = Math.max(w / 2 + 4, Math.min(r.width - w / 2 - 4, x));
        t.style.transform = y < h + 16 ? "translate(-50%, 16px)" : "";
        t.style.left = x + "px"; t.style.top = y + "px";
      },
      hide() { t.hidden = true; },
    };
  }

  /* ------------------------------------------------------------------ stacked area: traffic over time */
  A.area = function (box, tl, opt) {
    opt = opt || {};
    const pts = tl.points || [], step = tl.step || 60;
    if (!pts.some((p) => p[3] || p[1] || p[2])) return empty(box, opt.empty);
    box.innerHTML = "";
    const W = Math.max(box.clientWidth, 320), H = opt.height || 250, P = { l: 64, r: 10, t: 12, b: 26 };
    // [down, up, direction unknown] as bits per second
    const rows = pts.map((p) => { const d = p[1] || 0, u = p[2] || 0, o = Math.max(0, (p[3] || 0) - d - u);
      return [p[0], d * 8 / step, u * 8 / step, o * 8 / step]; });
    const has = [1, 2, 3].map((i) => rows.some((r) => r[i] > 0));
    const series = [
      { i: 1, name: opt.single ? (opt.name || "Traffic") : "Download", color: SLOTS[0] },
      { i: 2, name: "Upload", color: SLOTS[1] },
      { i: 3, name: opt.single ? (opt.name || "Traffic") : "Routers (no direction)", color: opt.single ? SLOTS[0] : UNKNOWN_DIR },
    ].filter((s) => has[s.i - 1]);
    const ymax = niceMax(Math.max(...rows.map((r) => r[1] + r[2] + r[3])) * 1.05);
    const t0 = rows[0][0], t1 = rows[rows.length - 1][0];
    const X = (t) => P.l + (t - t0) / Math.max(t1 - t0, 1) * (W - P.l - P.r);
    const Y = (v) => H - P.b - v / ymax * (H - P.t - P.b);
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opt.label || "Traffic over time" }, box);
    const g = S("g", { class: "grid" }, svg);
    for (let i = 0; i <= 4; i++) { const v = ymax * i / 4, y = Y(v);
      S("line", { x1: P.l, x2: W - P.r, y1: y, y2: y, "stroke-width": 1 }, g);
      S("text", { x: P.l - 8, y: y + 4, "text-anchor": "end" }, svg).textContent = R(v); }
    EHS.axis.time(svg, { t0, t1, x: X, y: H - 6, left: P.l, right: W - P.r, top: P.t, bottom: H - P.b, minStep: step });
    // stack bottom → top in series order
    const base = rows.map(() => 0);
    series.forEach((s) => {
      const top = rows.map((r, n) => base[n] + r[s.i]);
      let d = rows.map((r, n) => `${n ? "L" : "M"}${X(r[0]).toFixed(1)},${Y(top[n]).toFixed(1)}`).join("");
      const line = d;
      for (let n = rows.length - 1; n >= 0; n--) d += `L${X(rows[n][0]).toFixed(1)},${Y(base[n]).toFixed(1)}`;
      S("path", { d: d + "Z", fill: s.color, "fill-opacity": 0.22 }, svg);
      S("path", { d: line, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round" }, svg);
      top.forEach((v, n) => (base[n] = v));
    });
    // crosshair + tooltip
    const cross = S("line", { y1: P.t, y2: H - P.b, stroke: "#0d1f17", "stroke-opacity": 0.35, "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
    const dots = series.map((s) => S("circle", { r: 4.5, fill: s.color, stroke: "#fff", "stroke-width": 2, visibility: "hidden" }, svg));
    const hit = S("rect", { x: P.l, y: P.t, width: W - P.l - P.r, height: H - P.t - P.b, fill: "transparent" }, svg);
    const tp = tip(box);
    hit.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect(), x = (ev.clientX - r.left) * W / r.width;
      const n = Math.max(0, Math.min(rows.length - 1, Math.round((x - P.l) / (W - P.l - P.r) * (rows.length - 1))));
      const row = rows[n], cx = X(row[0]);
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible");
      let acc = 0;
      series.forEach((s, i) => { acc += row[s.i]; dots[i].setAttribute("cx", cx); dots[i].setAttribute("cy", Y(acc)); dots[i].setAttribute("visibility", "visible"); });
      const total = (row[1] + row[2] + row[3]) * step / 8;
      tp.show(`${esc(longTime(row[0]))}<br>` + series.map((s) => `<i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${s.color};margin-right:4px"></i>${esc(s.name)} <b>${R(row[s.i])}</b>`).join("<br>")
        + `<br><span style="opacity:.75">${B(total)} in ${step >= 3600 ? step / 3600 + " h" : step / 60 + " min"}</span>`, ev);
    });
    hit.addEventListener("mouseleave", () => { tp.hide(); cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); });
    if (series.length > 1) {
      const lg = document.createElement("div"); lg.className = "ea-legend";
      lg.innerHTML = series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join(""); box.appendChild(lg);
    }
  };

  /* ------------------------------------------------------------------ donut with its own legend */
  A.donut = function (box, items, opt) {
    opt = opt || {};
    const total = items.reduce((a, i) => a + i.value, 0);
    if (!total) return empty(box, opt.empty);
    box.innerHTML = "";
    const wrap = document.createElement("div"); wrap.style.cssText = "display:flex;gap:1rem;align-items:center;flex-wrap:wrap";
    box.appendChild(wrap);
    const size = 170, r0 = 80, r1 = 54, c = size / 2;
    const svg = S("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, role: "img", "aria-label": opt.label || "Share" }, wrap);
    svg.style.cssText = "width:170px;flex:none";
    let a = -Math.PI / 2;
    const tp = tip(box);
    items.forEach((it) => {
      const f = it.value / total, a2 = a + f * Math.PI * 2, large = a2 - a > Math.PI ? 1 : 0;
      const p = (rr, ang) => `${(c + rr * Math.cos(ang)).toFixed(2)},${(c + rr * Math.sin(ang)).toFixed(2)}`;
      const d = f >= 0.9999 ? `M${c - r0},${c}a${r0},${r0} 0 1,0 ${2 * r0},0a${r0},${r0} 0 1,0 ${-2 * r0},0M${c - r1},${c}a${r1},${r1} 0 1,1 ${2 * r1},0a${r1},${r1} 0 1,1 ${-2 * r1},0`
        : `M${p(r0, a)}A${r0},${r0} 0 ${large} 1 ${p(r0, a2)}L${p(r1, a2)}A${r1},${r1} 0 ${large} 0 ${p(r1, a)}Z`;
      const seg = S("path", { d, fill: it.color, stroke: "#fff", "stroke-width": 2, "fill-rule": "evenodd" }, svg);
      seg.style.cursor = it.href ? "pointer" : "default";
      seg.addEventListener("mousemove", (ev) => tp.show(`${esc(it.label)}<br><b>${opt.fmt ? opt.fmt(it.value) : B(it.value)}</b> · ${pct(f * 100)}`, ev));
      seg.addEventListener("mouseleave", () => tp.hide());
      if (it.href) seg.addEventListener("click", () => (location.href = it.href));
      a = a2;
    });
    S("text", { x: c, y: c - 2, "text-anchor": "middle", style: "font-size:17px;font-weight:800;fill:#0d1f17" }, svg).textContent = opt.fmt ? opt.fmt(total) : B(total);
    S("text", { x: c, y: c + 15, "text-anchor": "middle", style: "font-size:10px;fill:#6b6f68" }, svg).textContent = opt.center || "in total";
    const lg = document.createElement("div"); lg.className = "ea-rows"; lg.style.cssText = "flex:1;min-width:160px";
    lg.innerHTML = items.map((it) => `<div class="ea-row" style="grid-template-columns:auto minmax(0,1fr) auto">
      <i style="width:10px;height:10px;border-radius:3px;background:${it.color}"></i><span class="nm">${esc(it.label)}</span>
      <span class="v">${pct(it.value / total * 100)}</span></div>`).join("");
    wrap.appendChild(lg);
  };

  /* ------------------------------------------------------------------ ranked bar list */
  A.bars = function (box, items, opt) {
    opt = opt || {};
    if (!items.length) return empty(box, opt.empty);
    const max = Math.max(...items.map((i) => i.value), 1);
    box.innerHTML = `<div class="ea-rows">${items.map((i) => `
      <${i.href ? `a href="${esc(i.href)}"` : "div"} class="ea-row" title="${esc(i.title || "")}">
        <span class="nm">${i.flag ? `<span class="ea-flag">${i.flag}</span>` : ""}${i.html || esc(i.label)}${i.sub ? `<small>${esc(i.sub)}</small>` : ""}</span>
        <span class="v">${esc(opt.fmt ? opt.fmt(i.value) : B(i.value))}${i.extra ? ` <small class="text-muted fw-normal">${esc(i.extra)}</small>` : ""}</span>
        <span class="bar"><span style="width:${Math.max(1.5, i.value / max * 100).toFixed(1)}%;${i.color ? `background:${i.color}` : ""}"></span></span>
      </${i.href ? "a" : "div"}>`).join("")}</div>`;
  };

  /* ------------------------------------------------------------------ busy hours: 7 × 24 heatmap */
  A.heatmap = function (box, grid) {
    const max = Math.max(0, ...grid.flat());
    if (!max) return empty(box, "Needs an hour or two of history.");
    const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    let h = '<div class="ea-heat" role="img" aria-label="Average traffic by weekday and hour">';
    grid.forEach((row, d) => {
      h += `<span class="lbl">${days[d]}</span>`;
      row.forEach((v, hr) => { const t = v ? Math.sqrt(v / max) : 0;
        h += `<div data-d="${d}" data-h="${hr}" data-v="${v}" style="background:${v ? mix("#e3f3ea", "#0b5a37", t) : "#f4f2ec"}"></div>`; });
    });
    h += '<span class="lbl"></span>' + Array.from({ length: 24 }, (_, i) => `<span class="lbl" style="justify-content:center">${i % 6 === 0 ? i : ""}</span>`).join("") + "</div>";
    box.innerHTML = h;
    box.style.position = "relative";
    const tp = tip(box);
    box.querySelectorAll("[data-h]").forEach((c) => {
      c.addEventListener("mousemove", (ev) => tp.show(`${days[c.dataset.d]} ${String(c.dataset.h).padStart(2, "0")}:00–${String(+c.dataset.h + 1).padStart(2, "0")}:00<br><b>${B(+c.dataset.v)}</b> on average`, ev));
      c.addEventListener("mouseleave", () => tp.hide());
    });
  };

  /* ------------------------------------------------------------------ ribbons: device → service → country */
  A.ribbons = function (box, flow, svcColour) {
    const links = (flow.links || []).filter((l) => l.bytes > 0);
    if (!links.length) return empty(box, "Shows once the box has measured a few minutes of its own traffic.");
    box.innerHTML = "";
    // three columns of labels need room: on a phone the picture keeps 640px and scrolls sideways
    const W = Math.max(box.clientWidth, 640), H = 340, TOP = 20, NW = 10, GAP = 8;
    box.classList.toggle("wide", W > box.clientWidth);
    const nodes = new Map();
    const node = (id, label) => { if (!nodes.has(id)) nodes.set(id, { id, label, col: { d: 0, s: 1, c: 2 }[id[0]], in: 0, out: 0 });
      const n = nodes.get(id); if (label) n.label = label; return n; };
    links.forEach((l) => { node(l.from, l.from_label).out += l.bytes; node(l.to, l.to_label).in += l.bytes; });
    const cols = [[], [], []];
    nodes.forEach((n) => { n.v = Math.max(n.in, n.out); if (!n.label) n.label = n.id.slice(2) === "*" ? "Others" : n.id.slice(2);
      if (n.id.slice(2) === "*") n.label = "Others"; cols[n.col].push(n); });
    cols.forEach((c) => c.sort((a, b) => (a.id.endsWith("*") - b.id.endsWith("*")) || b.v - a.v));
    const scale = Math.min(...cols.filter((c) => c.length).map((c) => (H - TOP - 6 - GAP * (c.length - 1)) / c.reduce((a, n) => a + n.v, 0)));
    const xs = [150, W / 2 - NW / 2, W - 150 - NW];
    cols.forEach((c, i) => { const tot = c.reduce((a, n) => a + Math.max(2, n.v * scale), 0) + GAP * (c.length - 1);
      let y = TOP + (H - TOP - tot) / 2; c.forEach((n) => { n.x = xs[i]; n.y = y; n.h = Math.max(2, n.v * scale); n.so = 0; n.ti = 0; y += n.h + GAP; }); });
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Which devices use which services, and where that traffic goes" }, box);
    if (W > box.clientWidth) svg.style.width = W + "px";
    const tp = tip(box);
    const colourOf = (l) => { const s = l.from[0] === "s" ? l.from : l.to; return s.endsWith("*") ? OTHER : (svcColour[s.slice(2)] || OTHER); };
    const gl = S("g", {}, svg);
    // stack each node's ribbons in the order of the node at their other end, so they don't cross needlessly
    links.slice().sort((p, q) => nodes.get(p.to).y - nodes.get(q.to).y).forEach((l) => { const a = nodes.get(l.from); l.y0 = a.y + a.so; a.so += Math.max(1, l.bytes * scale); });
    links.slice().sort((p, q) => nodes.get(p.from).y - nodes.get(q.from).y).forEach((l) => { const b = nodes.get(l.to); l.y1 = b.y + b.ti; b.ti += Math.max(1, l.bytes * scale); });
    links.slice().sort((a, b) => b.bytes - a.bytes).forEach((l) => {
      const a = nodes.get(l.from), b = nodes.get(l.to), h = Math.max(1, l.bytes * scale);
      const x0 = a.x + NW, x1 = b.x, y0 = l.y0, y1 = l.y1, mx = (x0 + x1) / 2;
      const p = S("path", { d: `M${x0},${y0}C${mx},${y0} ${mx},${y1} ${x1},${y1}L${x1},${y1 + h}C${mx},${y1 + h} ${mx},${y0 + h} ${x0},${y0 + h}Z`,
        fill: colourOf(l), "fill-opacity": 0.32 }, gl);
      p.addEventListener("mousemove", (ev) => { p.setAttribute("fill-opacity", 0.6); tp.show(`${esc(a.label)} → ${esc(b.label)}<br><b>${B(l.bytes)}</b>`, ev); });
      p.addEventListener("mouseleave", () => { p.setAttribute("fill-opacity", 0.32); tp.hide(); });
    });
    const lastY = [0, 0, 0];
    cols.flat().forEach((n) => {
      const isS = n.col === 1;
      S("rect", { x: n.x, y: n.y, width: NW, height: n.h, rx: 3, fill: isS ? (n.id.endsWith("*") ? OTHER : svcColour[n.id.slice(2)] || OTHER) : "#0d1f17" }, svg);
      // labels never sit on top of each other: push down, and leave out what no longer fits (the tooltip still has it)
      const ly = Math.max(n.y + n.h / 2 + 4, lastY[n.col] + 14);
      if (ly > H - 2) return;
      lastY[n.col] = ly;
      const x = n.col === 0 ? n.x - 6 : n.x + NW + 6;
      const t = S("text", { x, y: ly, "text-anchor": n.col === 0 ? "end" : "start",
        style: "font-size:11.5px;fill:#1f2621;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round" }, svg);
      const lbl = n.label.length > 22 ? n.label.slice(0, 21) + "…" : n.label;
      t.textContent = lbl;
      const v = S("tspan", { style: "fill:#6b6f68;font-size:10.5px" }, t); v.textContent = "  " + B(n.v);
    });
    ["Devices", "Services", "Countries"].forEach((h, i) => S("text", { x: i === 0 ? xs[0] + NW : i === 1 ? xs[1] + NW / 2 : xs[2],
      y: 9, "text-anchor": i === 0 ? "end" : i === 1 ? "middle" : "start", style: "font-size:10px;font-weight:700;letter-spacing:.06em;fill:#9aa09b" }, svg).textContent = h.toUpperCase());
  };

  /* ------------------------------------------------------------------ the world: Equal Earth, drawn from world.json */
  let WORLD = null;
  async function world(url) { if (!WORLD) WORLD = await (await fetch(url)).json(); return WORLD; }
  function equalEarth(W) {
    const A1 = 1.340264, A2 = -0.081106, A3 = 0.000893, A4 = 0.003796, M = Math.sqrt(3) / 2, rad = Math.PI / 180;
    return (lon, lat) => { const l = lon * rad, th = Math.asin(M * Math.sin(lat * rad)), t2 = th * th, t6 = t2 * t2 * t2;
      const x = l * Math.cos(th) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2))), y = th * (A1 + A2 * t2 + t6 * (A3 + A4 * t2));
      return [W.t[0] + W.k * x, W.t[1] - W.k * y]; };
  }
  function baseMap(box, Wd, label) {
    const old = box.querySelector(":scope > svg"); if (old) old.remove();
    const svg = S("svg", { viewBox: `0 0 ${Wd.w} ${Wd.h}`, role: "img", "aria-label": label });
    box.insertBefore(svg, box.firstChild);
    const pr = equalEarth(Wd);
    const defs = S("defs", {}, svg);
    const gr = S("radialGradient", { id: "eaGlow" }, defs);
    S("stop", { offset: "0", "stop-color": "#3ddc84", "stop-opacity": 0.55 }, gr); S("stop", { offset: "1", "stop-color": "#3ddc84", "stop-opacity": 0 }, gr);
    const gr2 = S("radialGradient", { id: "eaGlowR" }, defs);
    S("stop", { offset: "0", "stop-color": "#ff5a5f", "stop-opacity": 0.5 }, gr2); S("stop", { offset: "1", "stop-color": "#ff5a5f", "stop-opacity": 0 }, gr2);
    // the globe's outline and a 30° graticule
    let o = ""; for (let lat = -90; lat <= 90; lat += 3) o += (o ? "L" : "M") + pr(180, lat).map((v) => v.toFixed(1)).join(",");
    for (let lat = 90; lat >= -90; lat -= 3) o += "L" + pr(-180, lat).map((v) => v.toFixed(1)).join(",");
    S("path", { d: o + "Z", fill: "rgba(255,255,255,.015)", stroke: "rgba(255,255,255,.08)" }, svg);
    let g = "";
    for (let lon = -150; lon <= 150; lon += 30) { for (let lat = -90; lat <= 90; lat += 3) g += (lat === -90 ? "M" : "L") + pr(lon, lat).map((v) => v.toFixed(1)).join(","); }
    for (let lat = -60; lat <= 60; lat += 30) { for (let lon = -180; lon <= 180; lon += 3) g += (lon === -180 ? "M" : "L") + pr(lon, lat).map((v) => v.toFixed(1)).join(","); }
    S("path", { d: g, class: "grat" }, svg);
    const land = new Map(), gl = S("g", {}, svg);
    Wd.countries.forEach((c) => land.set(c.cc, S("path", { d: c.d, class: "land", "data-cc": c.cc }, gl)));
    return { svg, land, arcs: S("g", {}, svg), dots: S("g", {}, svg), shots: S("g", {}, svg), pr };
  }
  const arc = (x0, y0, x1, y1) => { const mx = (x0 + x1) / 2, my = (y0 + y1) / 2, dx = x1 - x0, dy = y1 - y0, d = Math.hypot(dx, dy);
    let nx = -dy / (d || 1), ny = dx / (d || 1); if (ny > 0) { nx = -nx; ny = -ny; }
    const lift = Math.min(140, d * 0.28); return `M${x0.toFixed(1)},${y0.toFixed(1)}Q${(mx + nx * lift).toFixed(1)},${(my + ny * lift).toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`; };
  function homeMark(m, h) {
    S("circle", { cx: h.x, cy: h.y, r: 26, fill: "url(#eaGlow)" }, m.dots);
    if (!RM) S("circle", { cx: h.x, cy: h.y, r: 7, class: "home-ring" }, m.dots);
    S("circle", { cx: h.x, cy: h.y, r: 4, class: "home", stroke: "#0d1f17", "stroke-width": 1.5 }, m.dots);
  }
  // something travelling along an arc: a glowing dot with a fading tail
  function shoot(m, d, colour, ms) {
    if (RM || document.hidden) return;
    const path = S("path", { d, fill: "none" }); m.shots.appendChild(path); path.style.display = "none";
    const len = path.getTotalLength(), head = S("circle", { r: 2.6, fill: colour, class: "shot", style: `color:${colour}` }, m.shots);
    const tail = S("path", { d, fill: "none", stroke: colour, "stroke-width": 1.8, "stroke-linecap": "round", "stroke-dasharray": `0 ${len}`, opacity: 0.9 }, m.shots);
    const t0 = performance.now(); ms = ms || 1400;
    const step = (now) => { const f = Math.min(1, (now - t0) / ms), e = f < 0.5 ? 2 * f * f : 1 - Math.pow(-2 * f + 2, 2) / 2;
      const p = path.getPointAtLength(e * len); head.setAttribute("cx", p.x); head.setAttribute("cy", p.y);
      const tl = Math.min(len * 0.25, e * len); tail.setAttribute("stroke-dasharray", `0 ${e * len - tl} ${tl} ${len}`);
      if (f < 1) requestAnimationFrame(step);
      else { const boom = S("circle", { cx: p.x, cy: p.y, r: 3, fill: "none", stroke: colour, "stroke-width": 1.5 }, m.shots);
        const t1 = performance.now(); const grow = (n) => { const g = Math.min(1, (n - t1) / 600); boom.setAttribute("r", 3 + g * 12); boom.setAttribute("opacity", 1 - g);
          if (g < 1) requestAnimationFrame(grow); else boom.remove(); }; requestAnimationFrame(grow);
        head.remove(); tail.remove(); path.remove(); } };
    requestAnimationFrame(step);
  }

  /* ================================================================== pages */
  /* ride the page's live heartbeat (pauses with the Live button and hidden tabs) and react to new data at once */
  const liveLoad = (topic, fn, every, gap) => {
    if (window.EHS && EHS.live && EHS.live.watch) return EHS.live.watch(topic, fn, { every, gap });
    return setInterval(() => !document.hidden && fn(), every * 1000);
  };

  // shared with the drill-down Explorer (ehs-drill.js)
  A.util = { esc, B, N, pct, get, V, empty, colours, tip, mix, liveLoad, longTime, SLOTS, OTHER,
    onResize: (f) => resizers.push(f),
    // the world map, for other pages (Shield › Country blocking): drawn after their definitions below
    baseMap: (...a) => baseMap(...a), world: (u) => world(u), homeMark: (...a) => homeMark(...a) };

  A.overview = function (root) {
    let last = null, first = true;
    const draw = (d) => {
      last = d;
      const t = d.totals;
      K(root, "bytes", B(t.bytes));
      K(root, "split", t.down || t.up ? `↓ ${B(t.down)} · ↑ ${B(t.up)}` : t.bytes ? "from routers" : "nothing yet");
      K(root, "peak", t.peak_bps ? R(t.peak_bps) : "—"); K(root, "peak_at", t.peak_at ? "at " + (new Date(t.peak_at * 1000).toDateString() === new Date().toDateString()
        ? new Date(t.peak_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : longTime(t.peak_at)) : "");
      K(root, "devices", N(t.devices)); K(root, "countries", N(t.countries)); K(root, "flows", N(t.flows)); K(root, "knocks", N(t.knocks));
      A.area(V(root, "timeline"), d.timeline, { empty: d.meter ? "Counting — the first minute shows up shortly." : "Waiting for the first minute of numbers." });
      V(root, "insights").innerHTML = d.insights.map((i) => `<div class="ea-insight ${esc(i.tone)}"><i class="bi ${esc(i.icon)}"></i><span>${esc(i.text)}</span></div>`).join("");
      const q = `&range=${encodeURIComponent(d.range)}&source=${encodeURIComponent(d.source)}`;
      const svc = d.services.slice(0, 6), rest = d.services.slice(6).reduce((a, i) => a + i.bytes, 0)
        + Math.max(0, d.totals.bytes - d.services.reduce((a, i) => a + i.bytes, 0));
      const col = colours(svc.map((s) => s.key));
      const items = svc.map((s) => ({ label: s.key, value: s.bytes, color: col[s.key], href: `/analytics/explore/?dim=service&key=${encodeURIComponent(s.key)}${q}` }));
      if (rest > 0 && items.length) items.push({ label: "Everything else", value: rest, color: OTHER });
      A.donut(V(root, "services"), items, { label: "Traffic by service" });
      A.bars(V(root, "devices"), d.devices.map((i) => ({ label: i.label || i.addr, sub: i.label ? i.addr : "", value: i.bytes,
        extra: pct(i.share), href: `/analytics/explore/?dim=device&key=${encodeURIComponent(i.key)}${q}`, title: `↓ ${B(i.down)} ↑ ${B(i.up)}` })),
        { empty: "No device traffic yet." });
      A.bars(V(root, "countries"), d.countries.map((i) => ({ label: i.name, flag: i.flag, value: i.bytes, extra: pct(i.share),
        href: `/analytics/explore/?dim=country&key=${encodeURIComponent(i.key)}${q}` })), { empty: "No internet traffic yet." });
      const allSvc = new Set(); (d.flow.links || []).forEach((l) => [l.from, l.to].forEach((k) => k[0] === "s" && !k.endsWith("*") && allSvc.add(k.slice(2))));
      const fcol = Object.assign(colours([...svc.map((s) => s.key), ...[...allSvc].filter((k) => !col[k])]), col);
      A.ribbons(V(root, "flow"), d.flow, fcol);
      A.heatmap(V(root, "heatmap"), d.heatmap);
      A.bars(V(root, "protos"), d.protos.map((i) => ({ label: i.key, value: i.bytes, extra: pct(i.share) })), { empty: "—" });
      if (first) { first = false; setTimeout(() => root.classList.add("ea-quiet"), 1200); }
    };
    const load = async () => { try { draw(await get(root.dataset.api)); } catch (e) { /* keep the last picture */ } };
    load(); liveLoad("analytics", load, 60, 20);
    resizers.push(() => last && draw(last));
  };

  A.map = function (root) {
    const box = V(root, "map");
    let data = null, layer = "out", m = null;
    const ramp = { out: ["#1d3329", "#3ddc84"], in: ["#1d3329", "#f4c14e"] };
    const draw = async () => {
      const Wd = await world(root.dataset.world);
      m = baseMap(box, Wd, "World map of where the traffic goes");
      const h = data.home;
      const list = layer === "out" ? data.countries.filter((c) => c.key !== "LAN") : data.knocks;
      const vals = {}; list.forEach((c) => (vals[c.key] = c));
      const max = Math.max(1, ...list.map((c) => (layer === "out" ? c.bytes : c.flows)));
      const val = (c) => (layer === "out" ? c.bytes : c.flows);
      const tp = tip(box);
      m.land.forEach((p, cc) => {
        const c = vals[cc];
        if (c && val(c)) p.style.fill = mix(ramp[layer][0], ramp[layer][1], 0.15 + 0.85 * Math.sqrt(val(c) / max));
        p.addEventListener("mousemove", (ev) => { const c = vals[cc];
          tp.show(c ? `<span class="ea-flag">${c.flag}</span>${esc(c.name)}<br><b>${layer === "out" ? B(c.bytes) : N(c.flows) + " knocks"}</b>${layer === "out" ? " · " + pct(c.share) : ""}`
            : `${esc(cc)} — nothing`, ev); });
        p.addEventListener("mouseleave", () => tp.hide());
      });
      V(root, "ramp").style.background = `linear-gradient(90deg, ${mix(ramp[layer][0], ramp[layer][1], 0.15)}, ${ramp[layer][1]})`;
      const top = list.filter((c) => c.x != null && c.key !== data.home.cc).slice(0, 18);
      const arcs = top.map((c) => {
        const w = 0.8 + 3.2 * Math.sqrt(val(c) / max);
        const d = layer === "out" ? arc(h.x, h.y, c.x, c.y) : arc(c.x, c.y, h.x, h.y);
        S("path", { d, class: "arc " + (layer === "out" ? "flow" : "knock"), "stroke-width": w.toFixed(2) }, m.arcs);
        S("circle", { cx: c.x, cy: c.y, r: (2 + 3 * Math.sqrt(val(c) / max)).toFixed(1), fill: layer === "out" ? "#3ddc84" : "#f4c14e", class: "dot" }, m.dots);
        return { d, v: val(c) };
      });
      homeMark(m, h);
      K(root, "hud", layer === "out" ? `${data.countries.filter((c) => c.key !== "LAN" && c.key !== "??").length} countries · ${B(data.totals.bytes)}`
        : `${data.knocks.length} countries knocked · ${N(data.totals.knocks)} tries`);
      clearInterval(draw.timer);
      if (arcs.length && !RM) draw.timer = setInterval(() => { if (document.hidden) return;
        let r = Math.random() * arcs.reduce((a, x) => a + Math.sqrt(x.v), 0);
        const pick = arcs.find((x) => (r -= Math.sqrt(x.v)) <= 0) || arcs[0];
        shoot(m, pick.d, layer === "out" ? "#bff0d4" : "#ffe08a", 1600); }, 700);
    };
    const lists = () => {
      const q = `&range=${encodeURIComponent(data.range)}`;
      A.bars(V(root, "countries"), data.countries.slice(0, 15).map((i) => ({ label: i.name, flag: i.flag, value: i.bytes, extra: pct(i.share),
        href: `/analytics/explore/?dim=country&key=${encodeURIComponent(i.key)}${q}` })), { empty: "No internet traffic yet." });
      A.bars(V(root, "remotes"), data.remotes.map((i) => ({ label: i.key, flag: i.flag, sub: i.name, value: i.bytes, extra: pct(i.share),
        href: `/analytics/explore/?dim=remote&key=${encodeURIComponent(i.key)}${q}` })), { empty: "No internet traffic yet." });
    };
    root.querySelectorAll("[data-layer]").forEach((b) => b.addEventListener("click", () => {
      layer = b.dataset.layer; root.querySelectorAll("[data-layer]").forEach((x) => x.classList.toggle("on", x === b)); data && draw(); }));
    const load = async () => { try { data = await get(root.dataset.api); await draw(); lists(); } catch (e) { console.warn(e); } };
    load(); liveLoad("analytics", load, 120, 30);
  };

  A.threats = function (root) {
    const box = V(root, "map"), feedBox = V(root, "feed");
    let hours = 24, data = null, m = null, since = null, sources = [];
    const draw = async () => {
      const Wd = await world(root.dataset.world);
      m = baseMap(box, Wd, "World map of where attacks come from");
      const h = data.home, tp = tip(box);
      const byCc = {}; data.countries.forEach((c) => (byCc[c.cc] = c));
      const max = Math.max(1, ...data.countries.map((c) => c.events));
      m.land.forEach((p, cc) => {
        const c = byCc[cc];
        if (c) p.style.fill = mix("#1d3329", SEV[c.severity] || SEV.info, 0.2 + 0.7 * Math.sqrt(c.events / max));
        p.addEventListener("mousemove", (ev) => { const c = byCc[cc];
          tp.show(c ? `<span class="ea-flag">${c.flag}</span>${esc(c.name)}<br><b>${N(c.events)}</b> events from ${N(c.attackers)} address${c.attackers === 1 ? "" : "es"}<br>worst: ${SEV_LABEL[c.severity] || "—"}` : `${esc(cc)} — quiet`, ev); });
        p.addEventListener("mouseleave", () => tp.hide());
      });
      sources = data.countries.filter((c) => c.x != null).slice(0, 30).map((c) => {
        const d = arc(c.x, c.y, h.x, h.y), w = Math.sqrt(c.events / max), col = SEV[c.severity] || SEV.info;
        S("path", { d, class: "arc threat", "stroke-width": (0.6 + 2.2 * w).toFixed(2), stroke: col }, m.arcs);
        S("circle", { cx: c.x, cy: c.y, r: 14 + 18 * w, fill: "url(#eaGlowR)" }, m.dots);
        if (!RM) S("circle", { cx: c.x, cy: c.y, r: (3 + 5 * w).toFixed(1), class: "src-ring", stroke: col, style: `animation-delay:${(Math.random() * 2.5).toFixed(2)}s` }, m.dots);
        S("circle", { cx: c.x, cy: c.y, r: (1.8 + 3 * w).toFixed(1), fill: col, class: "dot" }, m.dots);
        return { cc: c.cc, d, v: c.events, col };
      });
      homeMark(m, h);
      K(root, "hud", data.total ? `${N(data.total)} events · ${N(data.attacker_count)} attackers` : "All quiet");
      clearInterval(draw.timer);
      if (sources.length && !RM) draw.timer = setInterval(() => { if (document.hidden) return;
        let r = Math.random() * sources.reduce((a, x) => a + Math.sqrt(x.v), 0);
        const s = sources.find((x) => (r -= Math.sqrt(x.v)) <= 0) || sources[0]; shoot(m, s.d, s.col, 1300); }, 450);
    };
    const panels = () => {
      const s = data.severity || {};
      K(root, "total", N(data.total)); K(root, "attackers", N(data.attacker_count)); K(root, "countries", N(data.countries.filter((c) => c.cc !== "??").length));
      K(root, "blocked", N(data.blocked)); K(root, "serious", N((s.critical || 0) + (s.high || 0)));
      K(root, "period", { 1: "last hour", 6: "last 6 hours", 24: "last 24 hours", 168: "last 7 days", 720: "last 30 days" }[data.hours]);
      sevBars(V(root, "timeline"), data);
      const cats = data.categories.slice(0, 6), rest = data.categories.slice(6).reduce((a, c) => a + c.n, 0);
      const items = cats.map((c, i) => ({ label: c.key, value: c.n, color: SLOTS[i] }));
      if (rest) items.push({ label: "Other", value: rest, color: OTHER });
      A.donut(V(root, "categories"), items, { fmt: N, center: "events", empty: "No attacks in this period.", label: "Attacks by kind" });
      const att = V(root, "attackers");
      att.innerHTML = data.attackers.length ? `<div class="table-responsive"><table class="table table-sm ea-table mb-0"><thead><tr><th>Address</th><th>Country</th><th class="text-end">Events</th><th>Worst</th><th></th></tr></thead><tbody>${
        data.attackers.slice(0, 12).map((a) => `<tr><td><a href="/security/events/?ip=${encodeURIComponent(a.ip)}&hours=${data.hours}"><code>${esc(a.ip)}</code></a></td>
          <td class="text-nowrap"><span class="ea-flag">${a.flag}</span>${esc(a.country)}</td><td class="text-end">${N(a.events)}</td>
          <td class="text-nowrap"><span class="ea-sev ${esc(a.severity)}"></span>${SEV_LABEL[a.severity] || ""}</td>
          <td>${a.blocked ? '<span class="badge text-bg-dark">blocked</span>' : ""}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="ea-empty"><i class="bi bi-shield-check"></i> No attackers in this period.</div>';
      A.bars(V(root, "ports"), data.ports.map((p) => ({ label: `Port ${p.key}`, sub: PORTS[p.key] || "", value: p.n, color: "linear-gradient(90deg,#c98900,#f4c14e)" })),
        { fmt: (v) => N(v), empty: "No targeted ports." });
      A.bars(V(root, "inside"), data.inside.map((d) => ({ label: d.ip, value: d.events, sub: SEV_LABEL[d.severity], color: "linear-gradient(90deg,#ce1126,#f18a59)" })),
        { fmt: (v) => N(v) + " events", empty: "None — good." });
    };
    const card = (e) => {
      const div = document.createElement("div"); div.className = "ev " + esc(e.severity);
      div.innerHTML = `<b>${e.flag ? `<span class="ea-flag">${e.flag}</span>` : ""}${esc(e.ip)}</b> · ${esc(e.category)}<small>${esc(e.signature || "")}${e.port ? " · port " + e.port : ""}</small>
        <small>${new Date(e.ts).toLocaleTimeString()} · ${esc(e.country)} · ${esc(e.action || "")}</small>`;
      return div;
    };
    const feed = async () => {
      try {
        const r = await get(root.dataset.feed + (since ? "?since=" + encodeURIComponent(since) : ""));
        const evs = r.events || [];
        if (since === null) feedBox.innerHTML = evs.length ? "" : '<div class="ev info"><b>All quiet</b><small>New attacks appear here as they happen.</small></div>';
        evs.slice(0, 12).reverse().forEach((e) => {
          feedBox.prepend(card(e));
          if (since !== null && e.x != null && m && data) shoot(m, arc(e.x, e.y, data.home.x, data.home.y), SEV[e.severity] || SEV.info, 1100);
        });
        while (feedBox.children.length > 14) feedBox.lastChild.remove();
        if (evs.length) since = evs[0].ts; else if (since === null) since = r.now;
      } catch (e) { /* try again next time */ }
    };
    const load = async () => { try { data = await get(root.dataset.api + "?hours=" + hours); await draw(); panels(); } catch (e) { console.warn(e); } };
    document.querySelectorAll(".ea-bar [data-h]").forEach((b) => b.addEventListener("click", () => {
      hours = +b.dataset.h; document.querySelectorAll(".ea-bar [data-h]").forEach((x) => x.classList.toggle("on", x === b)); load(); }));
    load(); feed();
    liveLoad("security", feed, 5, 2);          // new attacks: within seconds of being recorded
    liveLoad("security", load, 60, 15);
    resizers.push(() => data && sevBars(V(root, "timeline"), data));
  };

  // attacks over time: bars stacked by severity (status colours, labelled in the legend)
  function sevBars(box, data) {
    const rows = data.timeline || [];
    if (!rows.some((r) => SEV_ORDER.some((s) => r[1][s]))) return empty(box, "No attacks in this period.");
    box.innerHTML = "";
    const W = Math.max(box.clientWidth, 320), H = 230, P = { l: 44, r: 8, t: 10, b: 26 };
    const tot = rows.map((r) => SEV_ORDER.reduce((a, s) => a + (r[1][s] || 0), 0));
    const ymax = niceMax(Math.max(...tot) * 1.05);
    const bw = (W - P.l - P.r) / rows.length, Y = (v) => H - P.b - v / ymax * (H - P.t - P.b);
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Attacks over time by severity" }, box);
    const g = S("g", { class: "grid" }, svg);
    for (let i = 0; i <= 4; i++) { const v = ymax * i / 4; S("line", { x1: P.l, x2: W - P.r, y1: Y(v), y2: Y(v) }, g);
      S("text", { x: P.l - 6, y: Y(v) + 4, "text-anchor": "end" }, svg).textContent = N(Math.round(v)); }
    const st = data.step || (rows.length > 1 ? rows[1][0] - rows[0][0] : 3600);
    EHS.axis.time(svg, { t0: rows[0][0], t1: rows[rows.length - 1][0], x: (t) => P.l + (t - rows[0][0]) / st * bw + bw / 2,
      y: H - 6, left: P.l, right: W - P.r, top: P.t, bottom: H - P.b, minStep: st });
    const tp = tip(box);
    rows.forEach((r, n) => {
      let acc = 0; const x = P.l + n * bw + Math.min(2, bw * 0.15), w = Math.max(1, bw - Math.min(4, bw * 0.3));
      const used = SEV_ORDER.slice().reverse().filter((s) => r[1][s]);
      used.forEach((s, i) => { const v = r[1][s], y = Y(acc + v), hgt = Y(acc) - y;
        S("rect", { x, y, width: w, height: Math.max(0, hgt), fill: SEV[s], stroke: "#fff", "stroke-width": i ? 1 : 0 }, svg);
        acc += v; });
      const hit = S("rect", { x: P.l + n * bw, y: P.t, width: bw, height: H - P.t - P.b, fill: "transparent" }, svg);
      hit.addEventListener("mousemove", (ev) => tp.show(`${esc(longTime(r[0]))}<br>` + (tot[n] ? SEV_ORDER.filter((s) => r[1][s]).map((s) =>
        `<span class="ea-sev ${s}"></span>${SEV_LABEL[s]} <b>${N(r[1][s])}</b>`).join("<br>") : "nothing"), ev));
      hit.addEventListener("mouseleave", () => tp.hide());
    });
    const lg = document.createElement("div"); lg.className = "ea-legend";
    lg.innerHTML = SEV_ORDER.filter((s) => rows.some((r) => r[1][s])).map((s) => `<span><i style="background:${SEV[s]}"></i>${SEV_LABEL[s]}</span>`).join("");
    box.appendChild(lg);
  }

  A.explore = function (root) {
    const kind = root.dataset.kind, range = root.dataset.range, source = root.dataset.source;
    const rows = () => root.querySelectorAll("tr[data-key]");
    let last = null, picked = null;
    const show = async (tr) => {
      rows().forEach((r) => r.classList.toggle("pick", r === tr));
      picked = tr.dataset.key;
      const key = tr.dataset.key, name = tr.cells[0].innerText.trim();
      V(root, "title").textContent = name.length > 46 ? name.slice(0, 45) + "…" : name;
      const url = `/analytics/api/series?kind=${encodeURIComponent(kind)}&key=${encodeURIComponent(key)}&range=${encodeURIComponent(range)}&source=${encodeURIComponent(source)}`;
      try {
        const d = await get(url); last = d;
        drawSeries(d);
        const dk = d.drill_kind, q = `&range=${encodeURIComponent(range)}&source=${encodeURIComponent(source)}`;
        const deeper = V(root, "deeper"), dd = { device: "device", service: "service", country: "country", voucher: "voucher", remote: "address" }[kind];
        if (deeper) { deeper.hidden = !dd || key === "*";
          deeper.href = `/analytics/explore/?view=drill&path=${encodeURIComponent(dd + ":" + key)}${q}`; }
        const box = V(root, "drill");
        if (!d.drill.length) { box.innerHTML = ""; return; }
        box.innerHTML = `<h3 style="font-size:.86rem;font-weight:700;margin:0 0 .6rem">${dk === "service" ? "Services it used" : "Where it went"}</h3><div></div>`;
        A.bars(box.lastChild, d.drill.map((i) => ({ label: i.name || i.key, flag: i.flag, value: i.bytes,
          href: `/analytics/explore/?dim=${dk}&key=${encodeURIComponent(i.key)}${q}` })));
      } catch (e) { empty(V(root, "series"), "Could not load this one."); }
    };
    const drawSeries = (d) => A.area(V(root, "series"), { step: d.step, points: d.points.map((p) => [p[0], 0, 0, p[1]]) },
      { single: true, name: "Traffic", height: 220, empty: "Nothing in this period." });
    root.addEventListener("click", (e) => { const tr = e.target.closest("tr[data-key]"); if (tr && root.contains(tr)) show(tr); });
    const pick = [...rows()].find((r) => r.classList.contains("pick")) || rows()[0];
    if (pick) show(pick);
    // the table is a live region: when it refreshes, keep the chosen row and redraw its chart
    if (window.EHS && EHS.live) EHS.live.on("rows", () => {
      const tr = [...rows()].find((r) => r.dataset.key === picked) || rows()[0];
      if (tr) show(tr);
    });
    resizers.push(() => last && drawSeries(last));
  };
})();
