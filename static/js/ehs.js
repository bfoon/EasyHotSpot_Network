/* EasyHotSpot front-end: zero-dependency charts, live polling, safe-apply, topology. */
(function () {
  "use strict";
  const EHS = (window.EHS = {});
  const NS = "http://www.w3.org/2000/svg";
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  EHS.csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value;

  EHS.post = async (url, data, json) => {
    const opt = { method: "POST", headers: { "X-CSRFToken": EHS.csrf(), "x-requested-with": "fetch" } };
    if (json) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(data || {}); }
    else { const fd = new FormData(); Object.entries(data || {}).forEach(([k, v]) => fd.append(k, v)); opt.body = fd; }
    const r = await fetch(url, opt);
    return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
  };
  EHS.poll = (url, fn, ms) => { let stop = false; const go = async () => { if (stop) return;
      try { fn(await (await fetch(url, { headers: { "x-requested-with": "fetch" } })).json()); } catch (e) {}
      setTimeout(go, ms || 5000); }; go(); return () => (stop = true); };
  EHS.bps = (v) => { v = +v || 0; const u = ["bps", "kbps", "Mbps", "Gbps"]; let i = 0;
    while (v >= 1000 && i < 3) { v /= 1000; i++; } return (i ? v.toFixed(1) : Math.round(v)) + " " + u[i]; };
  EHS.num = (v, d) => (+v || 0).toLocaleString(undefined, { maximumFractionDigits: d ?? 0 });
  const el = (t, a, p) => { const e = document.createElementNS(NS, t); for (const k in a || {}) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };

  /* ------------------------------------------------------------ charts
     EHS.chart(target, [{name, color, points:[[x,y],…]}], {type:"line"|"bar", time:true, fmt, height}) */
  const PALETTE = ["#0b7a4b", "#0c4da2", "#c98900", "#ce1126", "#7b4bb7", "#1a9aa0"];
  EHS.chart = function (target, series, opt) {
    opt = Object.assign({ type: "line", time: false, fmt: (v) => EHS.num(v, 1) }, opt || {});
    const box = typeof target === "string" ? document.querySelector(target) : target;
    if (!box) return;
    box.innerHTML = ""; box.style.position = "relative";
    const W = box.clientWidth || 600, H = opt.height || box.clientHeight || 220, P = { l: 46, r: 10, t: 10, b: 24 };
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}` }, box);
    const all = series.flatMap((s) => s.points.filter((p) => p[1] != null));
    if (!all.length) { box.innerHTML = '<div class="ehs-empty"><i class="bi bi-graph-up"></i>No data yet</div>'; return; }
    const xs = series[0].points.map((p) => p[0]);
    const cat = opt.type === "bar" || !opt.time;
    const xmin = cat ? 0 : Math.min(...all.map((p) => p[0])), xmax = cat ? xs.length - 1 : Math.max(...all.map((p) => p[0]));
    let ymax = Math.max(...all.map((p) => p[1]), 0) * 1.12 || 1;
    const ymin = 0;
    const X = (v, i) => P.l + ((cat ? i : v) - xmin) / Math.max(xmax - xmin, 1e-9) * (W - P.l - P.r);
    const Y = (v) => H - P.b - (v - ymin) / (ymax - ymin) * (H - P.t - P.b);
    const g = el("g", { class: "grid" }, svg), ax = el("g", { class: "axis" }, svg);
    for (let i = 0; i <= 4; i++) { const v = ymin + (ymax - ymin) * i / 4, y = Y(v);
      el("line", { x1: P.l, x2: W - P.r, y1: y, y2: y }, g);
      el("text", { x: P.l - 6, y: y + 3, "text-anchor": "end" }, ax).textContent = opt.fmt(v); }
    const nl = Math.min(xs.length, Math.floor((W - P.l) / 70));
    for (let i = 0; i < nl; i++) { const idx = Math.round(i * (xs.length - 1) / Math.max(nl - 1, 1)); const x = xs[idx];
      const lbl = opt.time ? new Date(x * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : x;
      el("text", { x: X(x, idx), y: H - 6, "text-anchor": "middle" }, ax).textContent = lbl; }
    series.forEach((s, si) => {
      const c = s.color || PALETTE[si % PALETTE.length];
      if (opt.type === "bar") {
        const bw = Math.max(3, (W - P.l - P.r) / xs.length * 0.62 / series.length);
        s.points.forEach((p, i) => { const x = X(p[0], i) - bw * series.length / 2 + si * bw;
          const r = el("rect", { x, y: Y(p[1] || 0), width: bw, height: Math.max(0, H - P.b - Y(p[1] || 0)), rx: 3, fill: c }, svg);
          r.dataset.tip = `${p[0]}: ${opt.fmt(p[1])}`; });
      } else {
        const pts = s.points.map((p, i) => [X(p[0], i), p[1] == null ? null : Y(p[1])]);
        let d = "", started = false;
        pts.forEach(([x, y]) => { if (y == null) { started = false; return; } d += (started ? "L" : "M") + x.toFixed(1) + "," + y.toFixed(1); started = true; });
        if (s.area !== false) { const f = pts.filter((p) => p[1] != null);
          if (f.length) el("path", { d: d + `L${f[f.length - 1][0]},${H - P.b}L${f[0][0]},${H - P.b}Z`, fill: c, opacity: 0.09 }, svg); }
        el("path", { d, fill: "none", stroke: c, "stroke-width": 2, "stroke-linejoin": "round" }, svg);
      }
    });
    const tip = document.createElement("div"); tip.className = "ehs-tip"; tip.style.display = "none"; box.appendChild(tip);
    svg.addEventListener("mousemove", (e) => {
      const t = e.target.dataset?.tip; const r = box.getBoundingClientRect();
      if (t) { tip.textContent = t; } else if (opt.type !== "bar") {
        const mx = (e.clientX - r.left) * W / r.width; let best = 0, bd = 1e9;
        xs.forEach((x, i) => { const dd = Math.abs(X(x, i) - mx); if (dd < bd) { bd = dd; best = i; } });
        const xl = opt.time ? new Date(xs[best] * 1000).toLocaleTimeString() : xs[best];
        tip.innerHTML = `<b>${xl}</b><br>` + series.map((s) => `${s.name || ""} ${opt.fmt((s.points[best] || [])[1])}`).join("<br>");
      } else { tip.style.display = "none"; return; }
      tip.style.display = "block"; tip.style.left = e.clientX - r.left + "px"; tip.style.top = e.clientY - r.top + "px";
    });
    svg.addEventListener("mouseleave", () => (tip.style.display = "none"));
    if (series.length > 1 || series[0].name) {
      const lg = document.createElement("div"); lg.className = "small text-muted mt-1";
      lg.innerHTML = series.map((s, i) => `<span class="me-3"><span class="ehs-dot" style="background:${s.color || PALETTE[i % 6]}"></span> ${s.name || ""}</span>`).join("");
      box.appendChild(lg);
    }
  };


  /* ------------------------------------------------- tiny safe markdown (AI replies) */
  EHS.esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  EHS.md = function (text) {
    const lines = EHS.esc(text).split("\n"); let html = "", list = null, code = false;
    const inline = (s) => s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>")
      .replace(/(^|\s)(\/(?:security|ai|hotspot|network|firewall|monitoring|devices|billing|system|backup|taptap)\/[\w\-/?=&.#]*)/g, '$1<a href="$2">$2</a>');
    const close = () => { if (list) { html += `</${list}>`; list = null; } };
    for (const raw of lines) {
      if (raw.trim().startsWith("```")) { close(); html += code ? "</pre>" : '<pre class="ehs-mono small bg-light p-2 rounded">'; code = !code; continue; }
      if (code) { html += raw + "\n"; continue; }
      let m;
      if ((m = raw.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); html += "<ul class='mb-1 ps-3'>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; continue; }
      if ((m = raw.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); html += "<ol class='mb-1 ps-3'>"; list = "ol"; } html += `<li>${inline(m[1])}</li>`; continue; }
      close();
      if ((m = raw.match(/^#{1,4}\s+(.*)/))) { html += `<div class="fw-semibold mt-2">${inline(m[1])}</div>`; continue; }
      html += raw.trim() ? `<div>${inline(raw)}</div>` : '<div class="mb-1"></div>';
    }
    close(); if (code) html += "</pre>";
    return html;
  };

  /* ------------------------------------------------- AI dashboards renderer */
  EHS.dashboard = function (root, widgets) {
    root.innerHTML = "";
    widgets.forEach((w, i) => {
      const col = document.createElement("div"); col.className = `col-12 col-xl-${w.width || 6}`;
      const card = document.createElement("div"); card.className = "ehs-card h-100";
      card.innerHTML = `<div class="hd">${EHS.esc(w.title)}</div><div class="bd" id="w${i}"></div>`;
      col.appendChild(card); root.appendChild(col);
      const box = card.querySelector(".bd"), d = w.data || {};
      if (d.error) { box.innerHTML = `<div class="text-danger small">${EHS.esc(d.error)}</div>`; return; }
      if (w.type === "stat") {
        let v = w.field ? d[w.field] : Object.values(d).find((x) => typeof x === "number");
        if (typeof v === "number") v = EHS.num(v, 2);
        box.innerHTML = `<div class="display-6 fw-semibold">${EHS.esc(v ?? "—")}</div>`;
      } else if (w.type === "line" && d.series) {
        box.innerHTML = '<div class="ehs-chart"></div>'; EHS.chart(box.firstChild, d.series, { time: !!d.time });
      } else if ((w.type === "bar" || (w.type === "line" && d.bars)) && d.bars) {
        box.innerHTML = '<div class="ehs-chart"></div>'; EHS.chart(box.firstChild, [{ name: w.title, points: d.bars }], { type: "bar" });
      } else if (d.rows) {
        const cols = d.columns || Object.keys(d.rows[0] || {}).filter((k) => !k.startsWith("_"));
        if (w.type === "list") {
          box.innerHTML = d.rows.length ? d.rows.map((r) => `<div class="py-1 border-bottom small">${r._link ? `<a href="${EHS.esc(r._link)}">` : ""}<b>${EHS.esc(r[cols[0]])}</b>${r._link ? "</a>" : ""} <span class="text-muted">${cols.slice(1).map((c) => EHS.esc(r[c])).join(" · ")}</span></div>`).join("") : '<div class="text-muted small">Nothing.</div>';
        } else {
          box.innerHTML = `<div class="table-responsive"><table class="table ehs-table small mb-0"><thead><tr>${cols.map((c) => `<th>${EHS.esc(c.replace(/_/g, " "))}</th>`).join("")}</tr></thead><tbody>` +
            (d.rows.length ? d.rows.map((r) => `<tr>${cols.map((c, j) => `<td>${j === 0 && r._link ? `<a href="${EHS.esc(r._link)}">${EHS.esc(r[c])}</a>` : EHS.esc(r[c] === true ? "yes" : r[c] === false ? "no" : r[c])}</td>`).join("")}</tr>`).join("") : `<tr><td colspan="${cols.length}" class="text-muted">Nothing.</td></tr>`) + "</tbody></table></div>";
        }
      } else {
        box.innerHTML = `<pre class="small mb-0">${EHS.esc(JSON.stringify(d, null, 1))}</pre>`;
      }
    });
  };

  /* -------------------------------------------------------- safe apply */
  EHS.apply = async function (safe) {
    const m = new bootstrap.Modal("#applyModal"); const body = document.getElementById("applyBody");
    body.innerHTML = '<div class="text-center py-4"><div class="spinner-border text-success"></div><div class="mt-3">Validating and applying configuration…</div></div>';
    m.show();
    const res = await EHS.post("/system/apply/", { safe: safe ? "1" : "0" }).catch((e) => ({ status: "failed", error: String(e) }));
    if (res.status === "failed") {
      body.innerHTML = `<div class="alert alert-danger mb-0"><b>Nothing was changed.</b><br>${res.error}</div>`; return;
    }
    if (!res.safe_seconds) { body.innerHTML = '<div class="alert alert-success mb-0"><i class="bi bi-check2-circle"></i> Applied.</div>'; setTimeout(() => location.reload(), 900); return; }
    let left = res.safe_seconds;
    body.innerHTML = `<div class="text-center"><div class="text-muted">New configuration is live. If you can see this, you still have access.</div>
      <div class="ehs-countdown my-2" id="cd">${left}</div><div class="small text-muted mb-3">seconds until automatic rollback</div>
      <button class="btn btn-primary btn-lg px-4" id="confirmBtn"><i class="bi bi-check2"></i> Keep this configuration</button>
      <button class="btn btn-outline-danger btn-lg ms-2" id="rbBtn"><i class="bi bi-arrow-counterclockwise"></i> Roll back now</button></div>`;
    const t = setInterval(() => { left--; const c = document.getElementById("cd"); if (c) c.textContent = left;
      if (left <= 0) { clearInterval(t); body.innerHTML = '<div class="alert alert-warning mb-0">Not confirmed — the previous configuration was restored.</div>'; } }, 1000);
    document.getElementById("confirmBtn").onclick = async () => { clearInterval(t); await EHS.post("/system/confirm/");
      body.innerHTML = '<div class="alert alert-success mb-0"><i class="bi bi-shield-check"></i> Confirmed and saved.</div>'; setTimeout(() => location.reload(), 900); };
    document.getElementById("rbBtn").onclick = async () => { clearInterval(t); await EHS.post("/system/rollback/");
      body.innerHTML = '<div class="alert alert-info mb-0">Rolled back to the previous configuration.</div>'; setTimeout(() => location.reload(), 1200); };
  };

  /* ---------------------------------------------------------- topology
     Force-directed graph with drag, pan/zoom, saved positions and
     "connect mode" (click child then parent) to build the uplink tree. */
  const ICON = { gateway: "\uF2D6", router: "\uF6EC", ap: "\uF61C", switch: "\uF40D", ptp: "\uF1D5", cpe: "\uF6E5", server: "\uF52C",
    camera: "\uF21F", olt: "\uF40F", ups: "\uF185", printer: "\uF501", wan: "\uF3EF", other: "\uF1C8", client: "\uF4E7" };
  EHS.topology = function (svgSel, data, opts) {
    opts = opts || {};
    const svg = document.querySelector(svgSel); svg.innerHTML = "";
    const W = svg.clientWidth, H = svg.clientHeight;
    const view = el("g", {}, svg), gE = el("g", {}, view), gN = el("g", {}, view);
    const nodes = data.nodes.map((n, i) => Object.assign({}, n, {
      x: n.x ?? W / 2 + Math.cos(i) * 180, y: n.y ?? H / 2 + Math.sin(i) * 180, vx: 0, vy: 0, pinned: n.x != null }));
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const edges = data.edges.filter((e) => byId[e.from] && byId[e.to]);
    // initial placement: tidy tree (gateway on top, WANs above it, each subtree gets its own column span)
    const gw = nodes.find((n) => n.kind === "gateway");
    const kids = {}; edges.filter((e) => !e.extra && e.kind !== "wan").forEach((e) => (kids[e.from] = kids[e.from] || []).push(e.to));
    const seen = new Set(); const COL = 150, ROW = 135;
    const leaves = (id) => { seen.add(id); const c = (kids[id] || []).filter((x) => !seen.has(x)); kids[id] = c;
      return c.length ? c.reduce((a, x) => a + leaves(x), 0) : 1; };
    const span = {}; if (gw) { const total = leaves(gw.id); const calc = (id) => (span[id] = (kids[id] || []).length ? kids[id].reduce((a, x) => a + calc(x), 0) : 1); calc(gw.id);
      const place = (id, depth, x0) => { const n = byId[id]; if (!n.pinned) { n.x = x0 + span[id] * COL / 2; n.y = 150 + depth * ROW; }
        let cx = x0; (kids[id] || []).forEach((c) => { place(c, depth + 1, cx); cx += span[c] * COL; }); };
      place(gw.id, 0, 0);
      const wans = nodes.filter((n) => n.kind === "wan"); wans.forEach((n, i) => { if (!n.pinned) { n.x = gw.x + (i - (wans.length - 1) / 2) * COL; n.y = 30; } });
      let ox = total * COL + COL; nodes.forEach((n) => { if (!seen.has(n.id) && n.kind !== "wan" && !n.pinned) { n.x = ox; n.y = 150; ox += COL; } }); }
    let k = 1, tx = 0, ty = 0;
    const apply = () => view.setAttribute("transform", `translate(${tx},${ty}) scale(${k})`);
    const eEls = edges.map((e) => el("line", { class: `edge ${e.kind || ""} ${e.status === "down" ? "down" : ""} ${e.extra ? "extra" : ""}` }, gE));
    const nEls = nodes.map((n) => {
      const g = el("g", { class: `node ${n.kind} ${n.status}` }, gN);
      const r = n.kind === "gateway" ? 26 : 20;
      el("circle", { class: "bg", r }, g);
      el("text", { class: "ic" }, g).textContent = ICON[n.kind] || ICON.other;
      const t = el("text", { class: "lbl", y: r + 15 }, g); t.textContent = n.label;
      const s = el("text", { class: "sub", y: r + 27 }, g);
      s.textContent = [n.ip, n.latency != null ? n.latency + " ms" : (n.detail || ""), n.clients ? n.clients + " online" : ""].filter(Boolean).join(" · ");
      g.__n = n; return g;
    });
    const draw = () => {
      edges.forEach((e, i) => { const a = byId[e.from], b = byId[e.to]; eEls[i].setAttribute("x1", a.x); eEls[i].setAttribute("y1", a.y); eEls[i].setAttribute("x2", b.x); eEls[i].setAttribute("y2", b.y); });
      nEls.forEach((g) => g.setAttribute("transform", `translate(${g.__n.x},${g.__n.y})`));
    };
    let alpha = nodes.every((n) => n.pinned) ? 0 : 0.12;
    const fit = () => { const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
      const x0 = Math.min(...xs) - 90, x1 = Math.max(...xs) + 90, y0 = Math.min(...ys) - 40, y1 = Math.max(...ys) + 60;
      k = Math.min(1.2, W / (x1 - x0), H / (y1 - y0)); tx = (W - (x1 - x0) * k) / 2 - x0 * k; ty = (H - (y1 - y0) * k) / 2 - y0 * k; apply(); };
    const tick = () => {
      if (alpha < 0.01) { draw(); return; }
      for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i], b = nodes[j]; let dx = b.x - a.x, dy = b.y - a.y; let d2 = dx * dx + dy * dy || 1;
        if (d2 > 160000) continue; const f = 2600 / d2 * alpha, d = Math.sqrt(d2);
        dx /= d; dy /= d; if (!a.pinned) { a.vx -= dx * f; a.vy -= dy * f; } if (!b.pinned) { b.vx += dx * f; b.vy += dy * f; } }
      edges.forEach((e) => { const a = byId[e.from], b = byId[e.to]; const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
        const f = (d - 120) * 0.02 * alpha; if (!a.pinned) { a.vx += dx / d * f; a.vy += dy / d * f; } if (!b.pinned) { b.vx -= dx / d * f; b.vy -= dy / d * f; }
        if (!b.pinned && !e.extra) b.vy += (a.y + 110 - b.y) * 0.01 * alpha; });
      nodes.forEach((n) => { if (n.pinned) return; n.vx *= 0.6; n.vy *= 0.6; n.x += n.vx; n.y += n.vy; });
      alpha *= 0.985; draw(); requestAnimationFrame(tick);
    };
    tick(); fit();
    // interaction
    let drag = null, pan = null, connectFrom = null;
    const pt = (e) => { const r = svg.getBoundingClientRect(); return { x: (e.clientX - r.left - tx) / k, y: (e.clientY - r.top - ty) / k }; };
    svg.addEventListener("pointerdown", (e) => {
      const g = e.target.closest(".node");
      if (g) {
        const n = g.__n;
        if (opts.connectMode && opts.connectMode()) {
          if (!connectFrom) { connectFrom = n; g.classList.add("sel"); opts.onHint && opts.onHint(`Now click the device that ${n.label} connects to (its uplink).`); }
          else { const child = connectFrom; connectFrom = null; nEls.forEach((x) => x.classList.remove("sel"));
            if (child.id !== n.id && opts.onConnect) opts.onConnect(child, n); }
          return;
        }
        drag = { n, moved: false }; svg.setPointerCapture(e.pointerId);
      } else { pan = { x: e.clientX - tx, y: e.clientY - ty }; svg.style.cursor = "grabbing"; }
    });
    svg.addEventListener("pointermove", (e) => {
      if (drag) { const p = pt(e); drag.n.x = p.x; drag.n.y = p.y; drag.n.pinned = true; drag.moved = true; draw(); }
      else if (pan) { tx = e.clientX - pan.x; ty = e.clientY - pan.y; apply(); }
    });
    svg.addEventListener("pointerup", () => {
      if (drag && !drag.moved && drag.n.url) location.href = drag.n.url;
      if (drag && drag.moved && opts.onMove) opts.onMove(nodes.filter((n) => !String(n.id).startsWith("wan-")).map((n) => ({ id: n.id, x: n.x, y: n.y })));
      drag = null; pan = null; svg.style.cursor = "";
    });
    svg.addEventListener("wheel", (e) => { e.preventDefault(); const r = svg.getBoundingClientRect(); const mx = e.clientX - r.left, my = e.clientY - r.top;
      const nk = Math.min(3, Math.max(0.25, k * (e.deltaY < 0 ? 1.12 : 0.89))); tx = mx - (mx - tx) * nk / k; ty = my - (my - ty) * nk / k; k = nk; apply(); }, { passive: false });
    return { relayout: () => { nodes.forEach((n) => (n.pinned = n.kind === "gateway")); alpha = 0.6; tick(); setTimeout(fit, 1500); }, fit, nodes };
  };

  /* --------------------------------------------------------- page glue */
  document.addEventListener("DOMContentLoaded", () => {
    // delegated, so buttons that arrive later (live updates, rows drawn by JS) behave the same
    document.addEventListener("click", (e) => {
      const b = e.target.closest && e.target.closest("[data-confirm]");
      if (b && !confirm(b.dataset.confirm)) { e.preventDefault(); e.stopImmediatePropagation(); }
    }, true);
    document.addEventListener("click", (e) => {
      const b = e.target.closest && e.target.closest("[data-copy]"); if (!b) return;
      navigator.clipboard?.writeText(b.dataset.copy); b.innerHTML = '<i class="bi bi-check2"></i>';
    });
    // big choice tiles (radio cards): the chosen one lights up; on a router's portal card, the page options
    // only matter when the page comes from the box
    document.addEventListener("change", (e) => {
      const r = e.target; if (!r.matches || !r.matches(".ehs-choice input[type=radio]")) return;
      const scope = r.form || document;
      scope.querySelectorAll(`.ehs-choice input[name="${r.name}"]`).forEach((x) => x.closest(".ehs-choice").classList.toggle("on", x.checked));
      const box = scope.querySelector && scope.querySelector(".ehs-portal-box");
      if (box && r.name === "portal_source") box.style.opacity = r.value === "router" ? ".55" : "";
    });
    const tog = document.getElementById("sideToggle"); if (tog) tog.onclick = () => document.querySelector(".ehs-side").classList.toggle("open");
    const path = location.pathname; let best = null;
    document.querySelectorAll(".ehs-nav a").forEach((a) => { const h = a.getAttribute("href"); if (path === h || (h !== "/" && path.startsWith(h))) { if (!best || h.length > best.getAttribute("href").length) best = a; } });
    if (best) best.classList.add("active");
    const wp = document.getElementById("wanPills");
    if (wp) EHS.poll("/monitoring/live/?format=json", (d) => {
      wp.innerHTML = d.wans.map((w) => `<span class="ehs-pill" title="${w.iface}"><span class="ehs-dot ${w.up ? "up" : "down"}"></span>${w.name}
        <span class="text-muted">${w.rtt != null ? Math.round(w.rtt) + "ms" : ""}</span><span class="text-muted d-none d-xl-inline">↓${EHS.bps(w.rx)}</span></span>`).join(" ");
    }, 10000, { chrome: true });
  });
})();
