/* EasyOffice slides: drawing a slide (window.OXS). Used by the editor, the presenter and the live viewer on phones.
   A slide is 960 × 540 units; elements: text, shape, image, chart, table, qr, live (something only Hanns can draw).
   A presentation that belongs to Hanns is drawn by Hanns' own code: see slides-native.js (OXH). */
(function () {
  "use strict";
  const OXS = (window.OXS = {});
  OXS.W = 960; OXS.H = 540;
  OXS.THEMES = (window.OXLOOKS || {}).slides || { emerald: { bg: "#ffffff", fg: "#0f172a", accent: "#0b7a4b", accent2: "#f59e0b", title: "#0b3d2a", name: "Emerald" } };
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  OXS.esc = esc;
  OXS.theme = (deck) => { const own = deck.theme || {}, t = Object.assign({}, OXS.THEMES[deck.themeName] || OXS.THEMES.emerald, own); if (own.head) t.w = 700; if (deck.plain) delete t.deco; return t; };
  // colours that follow the theme: @accent, @soft … (apps/office/looks.py does the same for PDF and PowerPoint)
  const ch = (c, i) => parseInt(c.slice(i, i + 2), 16);
  OXS.mix = (a, b, k) => "#" + [1, 3, 5].map((i) => Math.floor(ch(a, i) * k + ch(b, i) * (1 - k) + 0.5).toString(16).padStart(2, "0")).join("");
  OXS.dark = (c) => (ch(c, 1) * 299 + ch(c, 3) * 587 + ch(c, 5) * 114) / 1000 < 140;
  OXS.ink = function (v, t) {
    if (typeof v !== "string" || v[0] !== "@") return v;
    const k = v.slice(1), M = OXS.mix; if (["bg", "fg", "accent", "accent2", "title"].includes(k)) return t[k];
    return { soft: () => M(t.accent, t.bg, 0.11), soft2: () => M(t.accent2, t.bg, 0.16), line: () => M(t.fg, t.bg, 0.2), muted: () => M(t.fg, t.bg, 0.68), on: () => (OXS.dark(t.accent) ? "#ffffff" : "#111111"), on2: () => (OXS.dark(t.accent2) ? "#ffffff" : "#111111"), strong: () => M(t.accent, t.title, 0.7) }[k]?.() || t.accent;
  };
  OXS.palette = (t) => { const M = OXS.mix, a = t.accent, b = t.accent2; return [a, b, M(a, t.bg, 0.55), M(b, t.fg, 0.6), M(a, t.fg, 0.55), M(b, t.bg, 0.55), M(t.fg, t.bg, 0.6), M(a, b, 0.5)]; };
  const worn = (e, t) => {
    const st = Object.assign({}, e.style), o = Object.assign({}, e, { style: st });
    ["fill", "stroke"].forEach((k) => { if (o[k]) o[k] = OXS.ink(o[k], t); }); ["color", "bg"].forEach((k) => { if (st[k]) st[k] = OXS.ink(st[k], t); });
    if (t.head && !st.font) { st.font = st.role === "title" ? t.head : t.body; if (st.role === "title" && (t.w || 700) < 600) delete st.bold; }
    return o;
  };
  const hex = (v, d) => (/^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(v || "") ? v : d);
  OXS.hex = hex;
  // a colour or a gradient, and nothing else that CSS could do
  const paint = (v, d) => (/^[#\w\s.,%()+-]+$/.test(v || "") && /gradient\(/.test(v) && !/url|var|image/i.test(v) ? v : hex(v, d));
  OXS.paint = paint;
  const fontOf = (v) => (/^["']?[\w -]{1,60}["']?(\s*,\s*["']?[\w -]{1,60}["']?){0,6}$/.test(v || "") ? v.replace(/"/g, "'") : "");
  let gid = 0;
  // fill for an SVG: a colour, or the gradient as a <defs>
  function svgFill(v, d) {
    const p = paint(v, d); if (!/gradient\(/.test(p)) return ["", p];
    const all = [...p.matchAll(/(linear|radial|conic)-gradient\(/g)], last = all[all.length - 1], g = p.slice(last.index), radial = last[1] === "radial", id = "oxg" + ++gid;
    const inner = g.slice(g.indexOf("(") + 1, g.lastIndexOf(")")), a = /(-?[\d.]+)deg/.exec(inner), stops = [...inner.matchAll(/(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|transparent)\s*([\d.]+%)?/g)];
    if (stops.length < 2) return ["", stops.length ? stops[0][1] : d];
    const st = stops.map((m, i) => `<stop offset="${m[2] || (i / (stops.length - 1)) * 100 + "%"}" stop-color="${m[1]}"/>`).join(""), t = ((a ? +a[1] : 180) - 90) * Math.PI / 180, x = Math.cos(t) / 2, y = Math.sin(t) / 2;
    return [radial ? `<defs><radialGradient id="${id}">${st}</radialGradient></defs>` : `<defs><linearGradient id="${id}" x1="${0.5 - x}" y1="${0.5 - y}" x2="${0.5 + x}" y2="${0.5 + y}">${st}</linearGradient></defs>`, `url(#${id})`];
  }
  const fxCss = (f) => { if (!f) return ""; const N = (v) => (Number.isFinite(+v) ? +v : 0), o = []; if (f.gl) o.push(`drop-shadow(0 0 ${N(f.gl[0])}px ${hex(f.gl[1], "#7dd3fc")})`); if (f.sh) o.push(`drop-shadow(${N(f.sh[0])}px ${N(f.sh[1])}px ${N(f.sh[2])}px ${hex(f.sh[3], "#00000061")})`); return o.length ? `filter:${o.join(" ")};` : ""; };
  /* The fonts a presentation asks for. Those that Google Fonts has are fetched when the browser is online; without them the
     nearest font of the device is used. */
  const GF = "Fraunces|Archivo|Archivo Expanded|Spline Sans Mono|Inter|Manrope|Poppins|Montserrat|Roboto|Open Sans|Lato|Nunito Sans|Nunito|Raleway|Playfair Display|DM Serif Display|DM Sans|Bebas Neue|Oswald|Merriweather|Libre Baskerville|Lora|Cormorant Garamond|Space Grotesk|Orbitron|Rajdhani|Barlow Condensed|Barlow|Rubik|Quicksand|Sora|Exo 2|Ubuntu|Work Sans|Noto Sans|Noto Serif|Source Serif 4|Source Sans 3|IBM Plex Sans|IBM Plex Serif|IBM Plex Mono|Fira Sans|Fira Code|JetBrains Mono|Cinzel|Abril Fatface|Anton|Pacifico|Caveat|Permanent Marker|Righteous|Kanit|Lexend|Urbanist|Outfit|Plus Jakarta Sans".split("|");
  const asked = new Set(((window.OXLOOKS || {}).fonts || []).flatMap(([, l]) => l.map((x) => x[0])));      // those the box has itself
  OXS.fonts = function (deck) {
    const want = new Set(), add = (v) => String(v || "").split(",").slice(0, 1).forEach((n) => want.add(n.replace(/&quot;|["']/g, "").trim().toLowerCase()));
    (deck.slides || []).forEach((x) => (x.els || []).forEach((e) => { add((e.style || {}).font); [...String(e.html || "").matchAll(/font-family:\s*((?:&quot;|["'])?[\w -]+)/g)].forEach((m) => add(m[1])); }));
    GF.forEach((f) => {
      if (f === "Inter" || asked.has(f) || !want.has(f.toLowerCase())) return;
      asked.add(f); const l = document.createElement("link"); l.rel = "stylesheet"; l.href = `https://fonts.googleapis.com/css2?family=${f.replace(/ /g, "+")}:wght@400;700&display=swap`; document.head.appendChild(l);
    });
  };

  function poly(kind) {
    if (kind === "triangle") return "50,0 100,100 0,100";
    if (kind === "arrow") return "0,30 65,30 65,0 100,50 65,100 65,70 0,70";
    if (kind === "star") { const p = []; for (let i = 0; i < 10; i++) { const a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 20 : 50; p.push((50 + Math.cos(a) * r).toFixed(1) + "," + (50 + Math.sin(a) * r).toFixed(1)); } return p.join(" "); }
    if (MORE[kind]) return MORE[kind];
    return null;
  }
  const MORE = { diamond: "50,0 100,50 50,100 0,50", hexagon: "25,0 75,0 100,50 75,100 25,100 0,50", chevron: "0,0 75,0 100,50 75,100 0,100 25,50", pentagon: "0,0 78,0 100,50 78,100 0,100",
    plus: "35,0 65,0 65,35 100,35 100,65 65,65 65,100 35,100 35,65 0,65 0,35 35,35", speech: "0,0 100,0 100,75 45,75 22,100 25,75 0,75",
    heart: Array.from({ length: 48 }, (_, i) => { const a = i * Math.PI / 24, S = Math.sin(a), C = Math.cos; return `${(50 + 50 * S * S * S).toFixed(1)},${(45 - 50 * (13 * C(a) - 5 * C(2 * a) - 2 * C(3 * a) - C(4 * a)) / 15.5).toFixed(1)}`; }).join(" ") };
  const stext = (e, st) => (e.text ? `<div class="oxs-stext" style="${fontOf(st.font) ? `font-family:${fontOf(st.font)};` : ""}color:${hex(st.color, "#ffffff")};font-size:${+st.size || 20}px;${st.bold ? "font-weight:700" : ""}">${esc(e.text)}</div>` : "");
  // one element as HTML (sizes in slide units; the slide is scaled as a whole)
  OXS.elHTML = function (e, t, opt) {
    opt = opt || {}; e = worn(e, t);
    const st = e.style || {}, N = (v) => (Number.isFinite(+v) ? +v : 0);
    const box = `left:${N(e.x)}px;top:${N(e.y)}px;width:${N(e.w)}px;height:${N(e.h)}px;${N(e.rot) ? `transform:rotate(${N(e.rot)}deg);` : ""}${e.op != null && +e.op < 1 ? `opacity:${N(e.op)};` : ""}${opt.ghost ? "" : fxCss(e.fx)}`;
    const flip = e.fx && (e.fx.fh || e.fx.fv) ? `transform:scale(${e.fx.fh ? -1 : 1},${e.fx.fv ? -1 : 1});` : "";
    const align = ["left", "center", "right"].includes(st.align) ? st.align : "left";
    const id = opt.ids ? ` data-id="${esc(e.id)}"` : "";
    if (e.type === "text") {
      const color = hex(st.color, st.role === "title" ? t.title : t.fg);
      const own = (fontOf(st.font) ? `font-family:${fontOf(st.font)};` : "") + (+st.lh ? `line-height:${+st.lh};` : "") + (+st.ls ? `letter-spacing:${+st.ls}px;` : st.lh ? "letter-spacing:0;" : "") + (st.u ? "text-decoration:underline;" : "") + (st.bg ? `background:${paint(st.bg, "none")};` : "") + (st.pad === "em" ? "padding:.1em .15em;" : "");
      return `<div class="oxs-el oxs-text${st.role ? " r-" + st.role : ""}${+st.lh ? " own" : ""}"${id} style="${box}color:${color};font-size:${+st.size || 24}px;${st.bold ? `font-weight:${+st.weight >= 600 ? +st.weight : 700};` : +st.weight ? `font-weight:${Math.min(500, +st.weight)};` : ""}${st.italic ? "font-style:italic;" : ""}${own}text-align:${align};${st.valign === "middle" || st.valign === "bottom" ? `justify-content:${st.valign === "middle" ? "center" : "flex-end"};` : ""}"><div class="oxs-tx">${e.html || ""}</div></div>`;
    }
    if (e.type === "shape") {
      const kind = e.shape || "rect", [defs, fill] = e.fill === "none" ? ["", "none"] : svgFill(e.fill, t.accent), dash = e.dash ? ` stroke-dasharray="${(+e.sw || 1) * 2.5},${(+e.sw || 1) * 2}"` : "", sw = +e.sw || 0, stroke = e.stroke && e.stroke !== "none" ? hex(e.stroke, "#000000") : "none";
      let svg;
      if (kind === "line") svg = `<line x1="0" y1="0" x2="100" y2="100" stroke="${hex(e.stroke || e.fill, t.fg)}" stroke-width="${Math.max(1, sw || 3)}" vector-effect="non-scaling-stroke"/>`;
      else if (kind === "bar") return `<div class="oxs-el oxs-shape"${id} style="${box}"><div style="width:100%;height:100%;border-radius:${e.dash ? 0 : 999}px;background:${e.dash ? `repeating-linear-gradient(${+e.h > +e.w ? "0deg" : "90deg"},${hex(e.fill, "#94a3b8")} 0 8px,transparent 8px 16px)` : paint(e.fill, t.accent)}"></div></div>`;
      else if (kind === "path" && /^[MLHVCQAZ\d\s.,e+-]+$/i.test(e.d || "")) svg = `<path d="${e.d}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" stroke-linejoin="round" vector-effect="non-scaling-stroke"${dash}/>`;
      else if (kind === "rect" && (+e.rad || dash || defs)) {      // round corners stay round whatever the shape of the box
        const rad = Math.min(+e.rad || 0, e.w / 2, e.h / 2);
        return `<div class="oxs-el oxs-shape"${id} style="${box}"><div style="box-sizing:border-box;width:100%;height:100%;border-radius:${rad}px;background:${e.fill === "none" ? "none" : paint(e.fill, t.accent)};${sw && stroke !== "none" ? `border:${sw}px ${dash ? "dashed" : "solid"} ${stroke};` : ""}"></div>${stext(e, st)}</div>`;
      }
      else if (kind === "ellipse") svg = `<ellipse cx="50" cy="50" rx="50" ry="50" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else if (kind === "round") svg = `<rect x="0" y="0" width="100" height="100" rx="${Math.min(18, 18 * Math.min(e.w, e.h) / Math.max(e.w, 1))}" ry="${Math.min(18, 18 * Math.min(e.w, e.h) / Math.max(e.h, 1))}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else if (poly(kind)) svg = `<polygon points="${poly(kind)}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else svg = `<rect x="0" y="0" width="100" height="100" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      const txt = stext(e, st);
      return `<div class="oxs-el oxs-shape"${id} style="${box}"><svg viewBox="0 0 100 100" preserveAspectRatio="none" width="100%" height="100%" style="overflow:visible;display:block;${flip}">${defs}${svg}</svg>${txt}</div>`;
    }
    if (e.type === "image") {
      return `<div class="oxs-el oxs-img"${id} style="${box}"><img src="${esc(e.src || "")}" alt="" style="object-fit:${{ cover: "cover", fill: "fill" }[e.fit] || "contain"};${+e.rad ? `border-radius:${+e.rad}px;` : ""}${flip}" draggable="false"></div>`;
    }
    if (e.type === "qr") {
      const src = opt.qr ? opt.qr(e.text) : `/files/office/api/qr.png?t=${encodeURIComponent(e.text || "")}`;
      return `<div class="oxs-el oxs-img oxs-qr"${id} style="${box}"><img src="${esc(src)}" alt="QR code" draggable="false"></div>`;
    }
    if (e.type === "table") {
      const rows = (e.rows || []).slice(0, 60), size = +st.size || 16, k = e.look;
      if (k) {
        const own = k.cells && k.cells.length === rows.length ? k.cells : null, line = k.line === "none" ? "transparent" : hex(k.line, "#16140f1f");
        const cell = (v, i, j) => { const c = (own && own[i] && own[i].length === rows[i].length && own[i][j]) || {}, h = k.head && !i, bg = c.bg || (h ? k.hbg : k.alt && i % 2 === 0 ? k.alt : ""); return `<td style="background:${bg && bg !== "none" ? hex(bg, "transparent") : "none"};color:${hex(c.c || (h ? k.hc : k.c), t.fg)};font-weight:${(c.b != null ? c.b : h) ? 700 : 400};text-align:${c.a || "left"};border:1px solid ${line}">${esc(v)}</td>`; };
        return `<div class="oxs-el oxs-table own"${id} style="${box}font-size:${size}px;${fontOf(st.font) ? `font-family:${fontOf(st.font)};` : ""}"><table>${rows.map((r, i) => `<tr>${r.map((v, j) => cell(v, i, j)).join("")}</tr>`).join("")}</table></div>`;
      }
      return `<div class="oxs-el oxs-table"${id} style="${box}font-size:${size}px;color:${t.fg}"><table style="--acc:${t.accent};--on:${OXS.ink("@on", t)}">${rows.map((r, i) => `<tr>${r.map((v) => (i ? `<td>${esc(v)}</td>` : `<th>${esc(v)}</th>`)).join("")}</tr>`).join("")}</table></div>`;
    }
    if (e.type === "live") return `<div class="oxs-el oxs-live"${id} style="${box}"><span><i class="bi bi-stars"></i> ${esc(e.label || "From Hanns")}</span></div>`;
    if (e.type === "chart") return `<div class="oxs-el oxs-chart"${id} style="${box}color:${t.fg}" data-chart="1"></div>`;
    return "";
  };
  // what a theme puts behind a slide
  const deco = (t, s) => (((t.deco || {})[["title", "section", "end"].includes(s.layout) ? "title" : "all"]) || []).map((d) => OXS.elHTML(Object.assign({ type: "shape" }, d), t, { deco: 1 }).replace('class="oxs-el ', 'class="oxs-deco oxs-el ')).join("");
  // a slide into a host element, scaled to its width
  OXS.render = function (host, slide, deck, opt) {
    opt = opt || {};
    const t = OXS.theme(deck), w = opt.width || host.clientWidth || OXS.W, k = w / OXS.W;
    host.classList.add("oxs-host");
    host.style.height = OXS.H * k + "px";
    if (opt.width) host.style.width = opt.width + "px";
    const bg = paint(OXS.ink(slide.bg, t), t.bg), flat = /^#/.test(bg) ? bg : hex((/#[0-9a-f]{6}/i.exec(bg) || [])[0], "#ffffff");
    const pic = /^(data:image\/(png|jpeg|gif|webp);base64,[\w+/=]+|\/[\w\-./?=&]+)$/.test(slide.bgi || "") ? `background:url("${slide.bgi}") center/cover no-repeat;` : "";
    // Hanns' own presentation: its picture comes from Hanns' code (a closed frame behind), and what is here only takes the mouse
    const exact = !opt.plain && window.OXH && OXH.on(deck);
    if (exact) { opt = Object.assign({}, opt, { ghost: true }); OXH.paint(host, slide, deck, k, opt); }
    const old = host.querySelector(":scope > .oxs-slide"), box = document.createElement("div");
    box.innerHTML = `<div class="oxs-slide ${opt.cls || ""}${exact ? " ghost" : ""}" style="background:${bg};transform:scale(${k});--accent:${t.accent};--fg:${t.fg};--oxc-surface:${flat}">${exact || slide.bg || slide.bgi || slide.plain ? "" : deco(t, slide)}${(slide.els || []).map((e) => OXS.elHTML(e, t, opt)).join("")}</div>`;
    const S = box.firstElementChild; if (pic) S.style.cssText += pic;
    if (old) old.replaceWith(S); else { if (!exact) host.innerHTML = ""; host.appendChild(S); }
    [...host.childNodes].forEach((n) => { if (n !== S && !(n.classList && n.classList.contains("oxs-native"))) n.remove(); });
    if (exact) return S;
    const els = slide.els || [];
    host.querySelectorAll("[data-chart]").forEach((n, i) => {
      const e = els.filter((x) => x.type === "chart")[i];
      if (!e || !window.OXC) return;
      const c = e.chart || {};
      OXC.draw(n, { type: c.type, title: c.title, cats: c.cats || [], series: (c.series || []).map((s) => (Array.isArray(s) ? { name: s[0], values: s[1] } : s)), stacked: c.stacked, colors: c.colors || (t.head ? OXS.palette(t) : undefined) }, { w: e.w, h: e.h });
    });
    return S;
  };
  // layouts for a new slide
  OXS.layout = function (kind, deck) {
    const id = () => Math.random().toString(36).slice(2, 8);
    const title = (y, txt, size) => ({ id: id(), type: "text", x: 60, y: y || 40, w: 840, h: 80, html: `<p>${txt}</p>`, style: { size: size || 38, bold: 1, role: "title" } });
    const bar = { id: id(), type: "shape", shape: "rect", x: 60, y: 118, w: 90, h: 6, fill: "" };
    const L = {
      title: [{ id: id(), type: "text", x: 80, y: 170, w: 800, h: 110, html: "<p>Title</p>", style: { size: 54, bold: 1, align: "center", role: "title" } },
        { id: id(), type: "text", x: 80, y: 300, w: 800, h: 60, html: "<p>Subtitle</p>", style: { size: 24, align: "center", role: "sub" } }],
      content: [title(40, "Title"), bar, { id: id(), type: "text", x: 80, y: 140, w: 800, h: 340, html: "<ul><li>First point</li><li>Second point</li><li>Third point</li></ul>", style: { size: 26 } }],
      two: [title(40, "Compare"), bar, { id: id(), type: "text", x: 60, y: 140, w: 400, h: 340, html: "<p><b>Before</b></p><ul><li>One</li><li>Two</li></ul>", style: { size: 24 } },
        { id: id(), type: "text", x: 500, y: 140, w: 400, h: 340, html: "<p><b>After</b></p><ul><li>One</li><li>Two</li></ul>", style: { size: 24 } }],
      picture: [title(40, "A picture says it all"), { id: id(), type: "shape", shape: "round", x: 60, y: 140, w: 460, h: 340, fill: "#e5e7eb" },
        { id: id(), type: "text", x: 560, y: 160, w: 340, h: 300, html: "<p>Click the grey box, then Picture to put your photo there.</p>", style: { size: 22 } }],
      chart: [title(30, "Numbers"), { id: id(), type: "chart", x: 120, y: 120, w: 720, h: 380, chart: { type: "column", title: "", cats: ["Jan", "Feb", "Mar", "Apr"], series: [["Sales", [120, 190, 260, 340]]] } }],
      table: [title(30, "Table"), { id: id(), type: "table", x: 120, y: 130, w: 720, h: 240, rows: [["Plan", "Price", "Speed"], ["1 hour", "GMD 10", "5 Mbps"], ["1 day", "GMD 25", "5 Mbps"], ["1 week", "GMD 120", "10 Mbps"]], style: { size: 18 } }],
      big: [{ id: id(), type: "text", x: 80, y: 120, w: 800, h: 200, html: "<p>87%</p>", style: { size: 150, bold: 1, align: "center", role: "title" } },
        { id: id(), type: "text", x: 80, y: 330, w: 800, h: 70, html: "<p>of customers come back within a week</p>", style: { size: 28, align: "center" } }],
      quote: [{ id: id(), type: "shape", shape: "rect", x: 80, y: 130, w: 8, h: 240, fill: "" },
        { id: id(), type: "text", x: 110, y: 130, w: 760, h: 200, html: "<p>“The best way to predict the future is to create it.”</p>", style: { size: 40, italic: 1, role: "title" } },
        { id: id(), type: "text", x: 110, y: 340, w: 760, h: 50, html: "<p>— Someone wise</p>", style: { size: 22 } }],
      qr: [title(40, "Scan me"), { id: id(), type: "qr", x: 330, y: 140, w: 300, h: 300, text: "https://example.com" },
        { id: id(), type: "text", x: 80, y: 455, w: 800, h: 50, html: "<p>Point your phone camera at the code</p>", style: { size: 22, align: "center" } }],
      blank: [],
    };
    return { id: "s" + id(), layout: kind, bg: "", notes: "", els: L[kind] || L.content };
  };
  OXS.LAYOUTS = [["title", "Title", "bi-card-heading"], ["content", "Title and points", "bi-card-list"], ["two", "Two columns", "bi-layout-split"], ["picture", "Picture and text", "bi-card-image"],
    ["chart", "Chart", "bi-bar-chart"], ["table", "Table", "bi-table"], ["big", "Big number", "bi-123"], ["quote", "Quote", "bi-quote"], ["qr", "QR code", "bi-qr-code"], ["blank", "Blank", "bi-square"]];
})();
