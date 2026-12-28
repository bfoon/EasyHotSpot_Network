/* Presentations that belong to Hanns, drawn by Hanns' own code (window.OXH).
   That code lives in a closed frame (/files/knock/player/<version>/): it can reach neither this page nor the box. The page
   sends it slides, it paints them. So a slide looks here exactly as it does on the stage, with its fonts, charts, objects and
   effects, and what somebody changes here goes into the element Hanns made. The rules are those of apps/office/native.py:
   change both together. */
(function () {
  "use strict";
  const OXH = (window.OXH = {}), num = (v, d) => (Number.isFinite(+v) ? +v : d || 0), same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  OXH.on = (deck) => !!(deck && deck.hanns && deck.hanns.player && !OXH.off);

  // ───────────── a text of the box → lines with their looks ─────────────
  const hexOf = (v) => { const m = /^rgba?\((\d+)[\s,]+(\d+)[\s,]+(\d+)/.exec(v || ""); return m ? "#" + m.slice(1, 4).map((x) => (+x).toString(16).padStart(2, "0")).join("") : v; };
  OXH.runs = function (html) {
    const root = new DOMParser().parseFromString(`<body>${html || ""}</body>`, "text/html").body, lines = [], BLOCK = /^(P|DIV|UL|OL|LI|H[1-4]|BLOCKQUOTE)$/;
    const look = (n, st) => {
      st = Object.assign({}, st); const t = n.tagName, c = n.style || {};
      if (t === "B" || t === "STRONG") st.weight = 700; if (t === "I" || t === "EM") st.italic = true; if (t === "U") st.u = true;
      if (t === "FONT" && n.getAttribute("color")) st.color = n.getAttribute("color");
      if (c.color) st.color = hexOf(c.color); if (c.fontSize) st.size = parseFloat(c.fontSize) * (/pt$/.test(c.fontSize) ? 4 / 3 : 1); if (c.fontWeight) st.weight = c.fontWeight === "bold" ? 700 : c.fontWeight === "normal" ? 400 : +c.fontWeight;
      if (c.fontStyle) st.italic = c.fontStyle === "italic"; if (c.fontFamily) st.font = c.fontFamily; if (c.letterSpacing && c.letterSpacing !== "normal") st.ls = parseFloat(c.letterSpacing); if (/underline/.test(c.textDecoration || "")) st.u = true;
      return st;
    };
    const text = (k) => k.data.replace(/\n/g, " ").replace(/\u00a0/g, " ");
    const walk = (n, st, line) => n.childNodes.forEach((k) => { if (k.nodeType === 3) line.push(Object.assign({}, st, { t: text(k) })); else if (k.nodeType === 1) { if (k.tagName === "BR") line.push({ t: "\n" }); else walk(k, look(k, st), line); } });
    const block = (n, st, mark) => {
      let line = mark ? [Object.assign({}, st, { t: mark })] : [];
      n.childNodes.forEach((k) => {
        if (k.nodeType === 1 && BLOCK.test(k.tagName)) {
          const m = mark && line.length === 1 ? mark : ""; if (m) line = []; if (line.length) { lines.push(line); line = []; }
          if (k.tagName === "UL" || k.tagName === "OL") [...k.children].filter((x) => x.tagName === "LI").forEach((li, i) => block(li, look(li, st), k.tagName === "OL" ? `${i + 1}. ` : "• ")); else block(k, look(k, st), m);
        } else if (k.nodeType === 3) { if (k.data.trim() || line.length) line.push(Object.assign({}, st, { t: text(k) })); } else if (k.nodeType === 1) { if (k.tagName === "BR") line.push({ t: "\n" }); else walk(k, look(k, st), line); }
      });
      if (line.length || (/^(P|DIV)$/.test(n.tagName) && !n.childNodes.length)) lines.push(line);
    };
    block(root, {}, "");
    const out = []; lines.forEach((l, i) => { if (l.length && l[l.length - 1].t === "\n") l = l.slice(0, -1); if (i) out.push({ t: "\n" }); out.push(...l); });
    return out.filter((r) => r.t !== "");
  };
  function putText(n, html) {
    const base = { color: n.color, size: n.size, weight: n.weight, italic: !!n.italic, font: n.font, ls: n.ls || 0 }, runs = OXH.runs(html);
    n.text = runs.map((r) => r.t).join(""); delete n.runs; delete n.runsBase;
    const own = runs.map((r) => { const o = { t: r.t }; Object.keys(r).forEach((k) => { if (k !== "t" && r[k] != null && r[k] !== "" && r[k] !== (k in base ? base[k] : false)) o[k] = r[k]; }); return o; });
    if (own.some((r) => Object.keys(r).length > 1)) { n.runs = own; n.runsBase = { color: n.color, size: n.size, weight: n.weight, italic: n.italic, font: n.font, ls: n.ls }; }
  }
  const BACK = { column: "bar", bar: "horizontalBar", line: "line", area: "area", pie: "pie", doughnut: "donut", scatter: "scatter" };
  function putChart(n, c) {
    const s = (c.series || []).map((x) => (Array.isArray(x) ? x : [x.name, x.values])), v = (x, i) => num((x[1] || [])[i]); if (!s.length) s.push(["", []]);
    let kind = BACK[c.type] || "bar"; if (kind === "bar" && s.length > 1) kind = c.stacked ? "stackedBar" : "groupedBar";
    Object.assign(n, { chartKind: kind, chartType: kind, title: c.title || "", showTitle: !!c.title, seriesNames: s.map((x) => String(x[0] || "")), showLegend: s.length > 1 });
    n.chartData = (c.cats || []).map((l, i) => Object.assign({ label: String(l), value: v(s[0], i) }, s.length > 1 ? { series: s.map((x) => v(x, i)) } : {})); if (c.colors && c.colors.length) n.palette = c.colors;
  }
  OXH.short = (src) => `${src.length}:${src.slice(-24)}`;
  const FACE = '"Inter",sans-serif';

  // ───────────── one element of the box → the element Hanns draws ─────────────
  OXH.element = function (e, t, qr) {
    const st = e.style || {}, fill = e.fill || t.accent; let n;
    if (e.hn) {
      n = JSON.parse(JSON.stringify(e.hn)); const was = e.was || {}, ws = was.style || {};
      if (Array.isArray(n.children) && was.w && was.h && (e.w !== was.w || e.h !== was.h)) { const kx = e.w / was.w, ky = e.h / was.h; n.children.forEach((c) => { c.x *= kx; c.w *= kx; c.y *= ky; c.h *= ky; if (c.size) c.size *= Math.min(kx, ky); }); }
      ["x", "y", "w", "h"].forEach((k) => { if (e[k] !== was[k]) n[k] = e[k]; }); if (num(e.rot) !== num(was.rot)) n.rot = num(e.rot);
      if (e.type === "text") {
        [["size", "size", (v) => num(v, 24)], ["color", "color", (v) => v || "#0f172a"], ["italic", "italic", (v) => !!v], ["u", "underline", (v) => !!v], ["align", "align", (v) => v || "left"], ["valign", "valign", (v) => v || "top"], ["lh", "lh", (v) => num(v, 1.2)], ["ls", "ls", num], ["font", "font", (v) => v || FACE], ["bg", "fill", (v) => v || "none"]]
          .forEach(([k, to, f]) => { if (!same(st[k], ws[k])) n[to] = f(st[k]); });
        if (!!st.bold !== !!ws.bold) n.weight = st.bold ? 700 : 400; if (e.html !== was.html) putText(n, e.html);
      } else if (e.type === "shape") {
        if (!same(e.fill, was.fill)) { n.fill = fill; if (n.type === "freeform") n.fillMode = fill === "none" ? "none" : "solid"; }
        if (!same(e.stroke, was.stroke) || !same(e.sw, was.sw)) { n.stroke = e.stroke || "none"; n.strokeW = num(e.sw); }
        if (!same(e.text, was.text)) n.text = e.text || ""; if (!same(st.size, ws.size)) n.textSize = num(st.size, 20);
      } else if (e.type === "image") { n.src = e.src; if (!same(e.fit, was.fit)) n.fit = e.fit || "contain"; }
      else if (e.type === "table") { if (!same(e.rows, was.rows)) { n.tableData = e.rows; n.rows = e.rows.length; n.cols = Math.max(1, ...e.rows.map((r) => r.length)); } if (!same(st.size, ws.size)) n.size = num(st.size, 18); }
      else if (e.type === "chart" && !same(e.chart, was.chart)) putChart(n, e.chart || {});
      n.id = e.id; return n;
    }
    n = { id: e.id, x: num(e.x), y: num(e.y), w: num(e.w, 100), h: num(e.h, 40), rot: num(e.rot), anim: "fade", animDelay: 0 };
    if (e.type === "text") { Object.assign(n, { type: "text", font: st.font || FACE, size: num(st.size, 24), weight: st.bold ? 700 : 400, italic: !!st.italic, color: st.color || (st.role === "title" ? t.title : t.fg), align: st.align || "left", valign: st.valign || "top", lh: num(st.lh, 0) || (st.role === "title" ? 1.08 : 1.2), ls: num(st.ls), fill: st.bg || "none" }); putText(n, e.html); }
    else if (e.type === "shape" && e.shape === "line") { const l = Math.hypot(n.w, n.h), h = Math.max(1, num(e.sw, 3) || 3); Object.assign(n, { type: "line", x: n.x + n.w / 2 - l / 2, y: n.y + n.h / 2 - h / 2, rot: n.rot + Math.atan2(n.h, n.w) * 180 / Math.PI, w: l, h, fill: e.stroke || e.fill || t.fg }); }
    else if (e.type === "shape") Object.assign(n, { type: "shape", shape: { rect: "rectangle", round: "round_rect", ellipse: "ellipse", triangle: "triangle", arrow: "arrow_right", star: "star5" }[e.shape] || "rectangle", fill, stroke: e.stroke || "none", strokeW: num(e.sw), dashed: !!e.dash, radius: 18, opacity: 1, text: e.text || "", textColor: st.color || "#ffffff", textSize: num(st.size, 20) });
    else if (e.type === "image") Object.assign(n, { type: "image", src: e.src, fit: e.fit || "contain", radius: num(e.rad) });
    else if (e.type === "qr") Object.assign(n, { type: "image", src: qr ? qr(e.text) : `/files/office/api/qr.png?t=${encodeURIComponent(e.text || "")}`, fit: "contain", radius: 0 });
    else if (e.type === "table") Object.assign(n, { type: "table", tableData: e.rows || [[""]], rows: (e.rows || []).length || 1, cols: Math.max(1, ...(e.rows || []).map((r) => r.length)), header: true, striped: true, headerPlain: true, theme: "clean", accent: t.accent, headerColor: t.accent, textColor: t.fg, font: FACE, size: num(st.size, 16) });
    else if (e.type === "chart") { Object.assign(n, { type: "chart", renderEngine: "svg", accent: t.accent, palette: [t.accent, t.accent2, "#2563eb", "#7c3aed", "#0891b2", "#db2777"], showValues: true, showLabels: true }); putChart(n, e.chart || {}); }
    else return null;
    return n;
  };
  OXH.slide = function (s, deck, qr) {
    const t = OXS.theme(deck), n = s.hn ? JSON.parse(JSON.stringify(s.hn)) : { bgSize: null, bgFx: "none", transition: "fade" }, media = {};
    if (!s.hn || s.bg !== (s.was || {}).bg) { n.bg = s.bg || t.bg; n.bgSize = null; }
    else if (s.bgi) n.bg = String(n.bg).replace(/url\([^)]*\)/, `url("${s.bgi}")`);
    n.els = (s.els || []).map((e) => { if (e.media) Object.assign(media, e.media); return OXH.element(e, t, qr); }).filter(Boolean);
    return { slide: n, media };
  };

  // ───────────── the frame ─────────────
  // Pictures that lie on the box: the closed frame may not ask the box for them, so the page does and hands them over.
  const pics = new Map();
  function own(src) { if (!pics.has(src)) pics.set(src, fetch(src, { credentials: "same-origin" }).then((r) => (r.ok ? r.blob() : null)).then((b) => b && new Promise((ok) => { const f = new FileReader(); f.onload = () => ok(f.result); f.readAsDataURL(b); })).catch(() => null)); return pics.get(src); }
  async function pack(x) {
    const find = new Set(); (function look(v) { if (typeof v === "string") { if (/^\/(api|files|f)\//.test(v)) find.add(v); } else if (v && typeof v === "object") Object.values(v).forEach(look); })(x.slide);
    for (const u of find) { const d = await own(u); if (d) x.media[u] = d; }
    return x;
  }
  let count = 0;
  OXH.frame = function (cls, src, more) {
    const f = document.createElement("iframe"); f.className = cls; f.setAttribute("sandbox", "allow-scripts" + (more || "")); f.setAttribute("tabindex", "-1"); f.setAttribute("aria-hidden", "true"); f.allow = "autoplay"; f.src = src; f._id = ++count; f._wait = [];
    f.say = (m) => { if (f._ready) f.contentWindow.postMessage(m, "*"); else { f._wait = f._wait.filter((x) => x.t !== m.t); f._wait.push(m); } };
    f._hear = (ev) => {
      if (!f.isConnected && f._ready) return window.removeEventListener("message", f._hear);
      if (ev.source !== f.contentWindow || !ev.data) return; const d = ev.data;
      if (d.t === "ready") { f._ready = true; f._wait.splice(0).forEach((m) => f.contentWindow.postMessage(m, "*")); }
      if (d.t === "painted") { f._pending = d.pending || 0; f.classList.add("up"); }
      if (d.t === "broken") { OXH.off = true; if (OXH.fallback) OXH.fallback(); }
    };
    window.addEventListener("message", f._hear); return f;
  };
  OXH.url = (deck) => `/files/knock/player/${deck.hanns.player}/`;
  OXH.paint = function (host, slide, deck, k, opt) {
    let f = host.querySelector(":scope > .oxs-native");
    if (!f) { host.innerHTML = ""; f = OXH.frame("oxs-native", OXH.url(deck)); host.prepend(f); }
    f.style.width = OXS.W * k + "px"; f.style.height = OXS.H * k + "px";
    const x = OXH.slide(slide, deck, opt.qr), key = JSON.stringify([x, k, !!opt.live]), n = (f._n = (f._n || 0) + 1);
    if (f._key === key && !opt.live) return f; f._key = key;
    pack(x).then((y) => { if (n === f._n) f.say({ t: "paint", slide: y.slide, media: y.media, scale: k, live: !!opt.live, dir: opt.dir || 0, hide: opt.hide || "" }); });
    return f;
  };
  // while something is dragged: only its place
  OXH.move = (host, e) => { const f = host.querySelector(":scope > .oxs-native"); if (f) { f._key = ""; f.say({ t: "move", id: e.id, x: e.x, y: e.y, w: e.w, h: e.h, rot: num(e.rot) }); } };
  OXH.hide = (host, id) => { const f = host.querySelector(":scope > .oxs-native"); if (f) { f._key = ""; f.say({ t: "hide", id }); } };
  // presenting: the next thing that waits on this slide. → was there one?
  OXH.reveal = (host) => { const f = host.querySelector(":scope > .oxs-native"); if (!f || !(f._pending > 0)) return false; f._pending--; f.say({ t: "reveal" }); return true; };

  // on paper, or as a PDF: a frame of its own prints itself
  OXH.print = async function (deck) {
    const f = OXH.frame("xp-print", OXH.url(deck), " allow-modals"); document.body.appendChild(f);
    const all = await Promise.all(deck.slides.map((s) => pack(OXH.slide(s, deck))));
    await new Promise((ok) => { const h = (ev) => { if (ev.source === f.contentWindow && ev.data && ev.data.t === "printed") { window.removeEventListener("message", h); ok(); } }; window.addEventListener("message", h); f.say({ t: "print", items: all }); setTimeout(ok, 60000); });
    setTimeout(() => f.remove(), 60000);
  };

  // the list of slides: one frame behind all of them
  OXH.sheet = function (list, rows, deck) {
    let f = list.querySelector(":scope > .xp-sheet"); if (!f) { f = OXH.frame("xp-sheet", OXH.url(deck)); list.prepend(f); f._sent = {}; }
    const L = list.getBoundingClientRect(), at = rows.map((r) => { const b = r.getBoundingClientRect(); return { x: b.left - L.left + list.scrollLeft, y: b.top - L.top + list.scrollTop, w: b.width }; });
    f.style.width = list.clientWidth + "px"; f.style.height = Math.max(0, ...at.map((a) => a.y + a.w)) + "px";
    const n = (f._n = (f._n || 0) + 1);
    Promise.all(deck.slides.map((s) => pack(OXH.slide(s, deck)))).then((all) => {
      if (n !== f._n) return; const sent = {};
      f.say({ t: "sheet", items: all.map((x, i) => { const id = deck.slides[i].id, key = JSON.stringify(x), o = Object.assign({ id }, at[i]); sent[id] = key; if (f._ready ? f._sent[id] !== key : true) Object.assign(o, x); return o; }) }); if (f._ready) f._sent = sent;
    });
  };
})();
