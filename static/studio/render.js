/* EasyOffice Studio — draws a design (window.STU). Used by the editor, the start page, the viewer in Files and share links.
   A page becomes one SVG; pictures, PDFs and films are made from that same SVG, so what you see is what you get.
   Everything that goes into the SVG is checked on the server (apps/office/design.py) and escaped here. */
(function () {
  "use strict";
  if (window.STU) return;
  const STU = (window.STU = {}), HERE = (document.currentScript || {}).src || "/static/studio/render.js", ROOT = HERE.replace(/render\.js.*$/, "");
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v, d) => { v = +v; return isFinite(v) ? v : d || 0; }, r2 = (v) => Math.round(num(v) * 100) / 100;
  const HEX = /^#[0-9a-f]{3,8}$/i, ink = (c, d) => (typeof c === "string" && (HEX.test(c) || c === "none") ? c : d || "#000000");
  STU.esc = esc; STU.uid = (p) => (p || "e") + Math.random().toString(36).slice(2, 9);
  let seq = 0;

  // ───────────────────────── colours ─────────────────────────
  const rgb = (h) => { h = String(h).replace("#", ""); if (h.length === 3) h = h.replace(/./g, "$&$&"); return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) || 0); };
  const hex = (a) => "#" + a.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
  STU.rgb = rgb; STU.hex = hex;
  STU.lum = (h) => { const [r, g, b] = rgb(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  STU.contrast = (a, b) => { const x = STU.lum(a), y = STU.lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  STU.mix = (a, b, k) => { const x = rgb(a), y = rgb(b); return hex(x.map((v, i) => v + (y[i] - v) * k)); };
  STU.on = (bg, dark, light) => (STU.contrast(bg, dark || "#111111") >= STU.contrast(bg, light || "#ffffff") ? dark || "#111111" : light || "#ffffff");

  // ───────────────────────── pictures ─────────────────────────
  const pics = new WeakMap();
  const shelf = (d) => { if (!pics.has(d)) pics.set(d, {}); return pics.get(d); };
  const blobOf = (data) => { const [h, b] = data.split(","), bin = atob(b), a = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i); return new Blob([a], { type: h.slice(5).split(";")[0] }); };
  STU.addMedia = (d, id, data) => new Promise((ok) => {
    d.media = d.media || {}; d.media[id] = data;
    const s = shelf(d); let url; try { url = URL.createObjectURL(blobOf(data)); } catch (e) { return ok(false); }
    const im = new Image(); im.onload = () => { s[id] = { url, w: im.naturalWidth || 1, h: im.naturalHeight || 1, im }; ok(true); }; im.onerror = () => ok(false); im.src = url;
  });
  STU.prepare = async (d) => { await Promise.all(Object.entries(d.media || {}).filter(([k]) => !shelf(d)[k]).map(([k, v]) => STU.addMedia(d, k, v))); await STU.fontsReady(d); return d; };
  STU.pic = (d, id) => shelf(d)[id];

  // ───────────────────────── fonts ─────────────────────────
  let fontList = null, icons = null;
  STU.fonts = () => (fontList = fontList || fetch(ROOT + "fonts.json").then((r) => r.json()));
  STU.fontsUsed = (d) => { const m = {}; for (const p of d.pages || []) for (const e of p.els || []) if (e.t === "text" || e.t === "chart") { const k = e.font || "Inter", w = e.weight || 400; (m[k] = m[k] || { w: new Set(), t: "" }).w.add(w); m[k].t += (e.text || "") + (e.chart ? (e.chart.l || []).join("") + "0123456789.,%k" : "") + (e.upper ? String(e.text).toUpperCase() : ""); } return m; };
  STU.fontsReady = async (d) => {
    const u = STU.fontsUsed(d);
    const rare = Object.values(u).map((x) => x.t).join("").replace(/[\u0000-\u00ff]/g, "").slice(0, 400);
    if (rare) await Promise.all(["Inter", "Amiri"].flatMap((f) => [400, 700].map((w) => document.fonts.load(`${w} 40px "${f}"`, rare).catch(() => 0))));
    await Promise.all(Object.entries(u).flatMap(([f, x]) => [...x.w].map((w) => document.fonts.load(`${w} 40px "${f}"`, x.t.slice(0, 400) || "a").catch(() => 0))));
  };
  const b64 = (buf) => { const a = new Uint8Array(buf); let s = ""; for (let i = 0; i < a.length; i += 32768) s += String.fromCharCode.apply(null, a.subarray(i, i + 32768)); return btoa(s); };
  const faceData = {};
  const covers = (range, text) => { const rs = range.split(",").map((x) => { const [a, b] = x.trim().slice(2).split("-"); return [parseInt(a, 16), parseInt(b || a, 16)]; }); for (const ch of new Set(text)) { const c = ch.codePointAt(0); if (c > 32 && rs.some(([a, b]) => c >= a && c <= b)) return true; } return false; };
  STU.fontCSS = async (d) => {              // the fonts of this design as data, for pictures and files that travel alone
    const list = await STU.fonts(), used = STU.fontsUsed(d), rare = Object.values(used).map((x) => x.t).join("").replace(/[\u0000-\u00ff]/g, ""); let css = "";
    if (rare) for (const f of ["Inter", "Amiri"]) { used[f] = used[f] || { w: new Set([400, 700]), t: "" }; used[f].t += rare; }       // letters a font does not have come from these
    for (const [f, x] of Object.entries(used)) for (const fc of list.faces) {
      if (fc.f !== f || !covers(fc.u, x.t)) continue;
      const ws = fc.w.split(" ").map(Number); if (ws.length === 1 && ![...x.w].some((w) => nearest(list, f, w) === ws[0])) continue;
      faceData[fc.s] = faceData[fc.s] || (await fetch(ROOT + "fonts/" + fc.s).then((r) => r.arrayBuffer()).then(b64));
      css += `@font-face{font-family:'${f}';font-weight:${fc.w};src:url(data:font/woff2;base64,${faceData[fc.s]}) format('woff2');unicode-range:${fc.u}}`;
    }
    if ((d.pages || []).some((p) => (p.els || []).some((e) => e.t === "icon"))) {
      faceData.icons = faceData.icons || (await fetch(ROOT + "../vendor/bootstrap-icons/fonts/bootstrap-icons.woff2").then((r) => r.arrayBuffer()).then(b64));
      css += `@font-face{font-family:'bootstrap-icons';src:url(data:font/woff2;base64,${faceData.icons}) format('woff2')}`;
    }
    return css;
  };
  const nearest = (list, f, w) => { const ws = (list.families.find((x) => x.n === f) || { w: [400] }).w; return ws.reduce((a, b) => (Math.abs(b - w) < Math.abs(a - w) ? b : a)); };
  /* the 2,000 icons: name → character (read from the icon font's own list) */
  STU.icons = () => (icons = icons || fetch(ROOT + "../vendor/bootstrap-icons/bootstrap-icons.min.css").then((r) => r.text()).then((t) => { const m = {}; for (const x of t.matchAll(/\.bi-([a-z0-9-]+)::before\{content:"\\([0-9a-f]+)"\}/g)) m[x[1]] = String.fromCodePoint(parseInt(x[2], 16)); STU.iconMap = m; return m; }));
  STU.ready = (d) => Promise.all([STU.icons(), STU.prepare(d), document.fonts.load('40px "bootstrap-icons"').catch(() => 0)]).then(() => d);

  // ───────────────────────── words ─────────────────────────
  const cv = document.createElement("canvas").getContext("2d");
  const RTL = /[\u0590-\u08ff\ufb1d-\ufefc]/;
  const font = (e) => `${e.ital ? "italic " : ""}${num(e.weight, 400)} ${num(e.size, 40)}px "${e.font || "Inter"}", "Inter", "Amiri", sans-serif`;
  const wide = (e, t) => { cv.font = font(e); return cv.measureText(t).width + num(e.ls) * [...t].length; };
  STU.measure = wide;
  STU.fill = (t, row) => (row ? String(t).replace(/\{\{\s*([^{}]{1,60}?)\s*\}\}/g, (m, k) => { const v = row[k.toLowerCase()]; return v === undefined ? m : v; }) : String(t ?? ""));
  STU.lines = function (e, row) {
    let t = STU.fill(e.text, row); if (e.upper) t = t.toUpperCase();
    const max = Math.max(1, e.w - 2 * num(e.pad)), out = [];
    for (let para of t.split("\n")) {
      if (e.list) para = "•  " + para;
      const words = para.split(/(\s+)/); let line = "";
      for (const w of words) {
        if (line && w.trim() && wide(e, line + w) > max) { out.push(line.trimEnd()); line = ""; if (!w.trim()) continue; }
        if (!w.trim() && !line) continue;
        if (wide(e, w) > max && w.length > 1) { for (const ch of w) { if (line && wide(e, line + ch) > max) { out.push(line); line = ""; } line += ch; } } else line += w;
      }
      out.push(line.trimEnd());
    }
    return out;
  };
  STU.textHeight = (e, row) => (e.curve ? curveBox(e, row).h : Math.max(1, STU.lines(e, row).length) * num(e.size, 40) * num(e.lh, 1.2) + 2 * num(e.pad));
  function curveBox(e, row) {
    const t = STU.fill(e.upper ? String(e.text).toUpperCase() : e.text, row).replace(/\n/g, " "), size = num(e.size, 40), tw = Math.max(1, wide(e, t)), k = e.curve / 100, ang = Math.min(Math.abs(k) * 6.1, 6.1) || 0.01, R = tw / ang;
    const sag = R * (1 - Math.cos(Math.min(ang, Math.PI * 2) / 2)); return { t, tw, ang, R, h: sag + size * 1.3, up: k > 0, size };
  }
  function text(e, u, defs, row) {
    const size = num(e.size, 40), lh = num(e.lh, 1.2) * size, fx = e.effect || {}, fill = paint(e.color || "#111111", u + "c", defs, e.w, e.h);
    const v = num(fx.v, 50) / 100, c = ink(fx.c, "#000000");
    const base = `font-family="${esc(`'${e.font || "Inter"}'`)}, 'Inter', 'Amiri', sans-serif" font-size="${r2(size)}" font-weight="${num(e.weight, 400)}"${e.ital ? ' font-style="italic"' : ""}${e.under ? ' text-decoration="underline"' : ""}${num(e.ls) ? ` letter-spacing="${r2(e.ls)}"` : ""} xml:space="preserve"`;
    let body, extra = "";
    if (e.curve) {
      const b = curveBox(e, row), cx = e.w / 2, y = b.up ? size : b.h - size * 0.3 - 0, R = b.R, a = Math.min(b.ang, 6.2) / 2;
      const p = (s) => (b.up ? [cx + R * Math.sin(s * a), y + R - R * Math.cos(s * a)] : [cx + R * Math.sin(s * a), y - R + R * Math.cos(s * a)]);
      const [x1, y1] = p(-1), [x2, y2] = p(1);
      defs.push(`<path id="${u}p" d="M${r2(x1)} ${r2(y1)}A${r2(R)} ${r2(R)} 0 ${a > Math.PI / 2 ? 1 : 0} ${b.up ? 1 : 0} ${r2(x2)} ${r2(y2)}" fill="none"/>`);
      body = (at) => `<text ${base} ${at} text-anchor="middle"><textPath href="#${u}p" startOffset="50%">${esc(b.t)}</textPath></text>`;
    } else {
      const lines = STU.lines(e, row), pad = num(e.pad), al = e.align || "left", x = al === "center" ? e.w / 2 : al === "right" ? e.w - pad : pad;
      const spans = lines.map((l, i) => { const rtl = RTL.test(l), an = al === "center" ? "middle" : (al === "right") !== rtl ? "end" : "start"; return `<tspan x="${r2(x)}" y="${r2(pad + i * lh + lh / 2 + size * 0.35)}" text-anchor="${an}"${rtl ? ' direction="rtl"' : ""}>${esc(l) || " "}</tspan>`; }).join("");
      body = (at) => `<text ${base} ${at}>${spans}</text>`;
      if (e.back && e.back !== "none") extra = lines.map((l, i) => { if (!l) return ""; const w = wide(e, l) + size * 0.5, bx = al === "center" ? x - w / 2 : al === "right" ? x - w + size * 0.25 : x - size * 0.25; return `<rect x="${r2(bx)}" y="${r2(pad + i * lh)}" width="${r2(w)}" height="${r2(lh + 0.5)}" rx="${r2(num(e.rad))}" fill="${ink(e.back)}"/>`; }).join("");
    }
    const st = (w) => `stroke="${c}" stroke-width="${r2(w)}" stroke-linejoin="round" paint-order="stroke"`, f = `fill="${fill}"`;
    switch (fx.k) {
      case "shadow": return extra + `<g transform="translate(${r2(size * 0.09 * v * 1.4)} ${r2(size * 0.09 * v * 1.4)})">${body(`fill="${c}"`)}</g>` + body(f);
      case "lift": defs.push(`<filter id="${u}f" x="-20%" y="-30%" width="140%" height="180%"><feDropShadow dx="0" dy="${r2(size * 0.08)}" stdDeviation="${r2(size * 0.02 + size * 0.16 * v)}" flood-color="${c}" flood-opacity=".55"/></filter>`); return extra + `<g filter="url(#${u}f)">${body(f)}</g>`;
      case "outline": return extra + body(`${f} ${st(size * 0.02 + size * 0.2 * v)}`);
      case "hollow": return extra + body(`fill="none" stroke="${fill}" stroke-width="${r2(size * 0.01 + size * 0.05 * v)}" stroke-linejoin="round"`);
      case "echo": return extra + [3, 2, 1].map((i) => `<g transform="translate(${r2(i * size * 0.13 * v)} ${r2(i * size * 0.07 * v)})" opacity="${0.55 - i * 0.14}">${body(`fill="${c}"`)}</g>`).join("") + body(f);
      case "neon": defs.push(`<filter id="${u}f" x="-40%" y="-60%" width="180%" height="220%"><feGaussianBlur stdDeviation="${r2(size * 0.03 + size * 0.14 * v)}"/></filter>`); return extra + `<g filter="url(#${u}f)">${body(`fill="${c}" stroke="${c}" stroke-width="${r2(size * 0.06)}"`)}</g><g filter="url(#${u}f)" opacity=".8">${body(`fill="${c}"`)}</g>` + body(`${f} stroke="${c}" stroke-width="${r2(size * 0.012)}"`);
      case "block": { let s = ""; const n = Math.max(2, Math.round(3 + 9 * v)); for (let i = n; i > 0; i--) s += `<g transform="translate(${r2(i * size * 0.012)} ${r2(i * size * 0.012)})">${body(`fill="${c}"`)}</g>`; return extra + s + body(f); }
      case "glitch": return extra + `<g transform="translate(${r2(-size * 0.06 * v)} 0)">${body('fill="#00e5ff" opacity=".85"')}</g><g transform="translate(${r2(size * 0.06 * v)} 0)">${body('fill="#ff0055" opacity=".85"')}</g>` + body(f);
      default: return extra + body(f);
    }
  }

  // ───────────────────────── fills and patterns ─────────────────────────
  function paint(c, id, defs) {
    if (c && typeof c === "object" && Array.isArray(c.g)) {
      const stops = c.g.map((x, i) => `<stop offset="${r2(i * 100 / (c.g.length - 1))}%" stop-color="${ink(x)}"/>`).join("");
      if (c.r) defs.push(`<radialGradient id="${id}" cx="50%" cy="45%" r="75%">${stops}</radialGradient>`);
      else { const a = num(c.a) * Math.PI / 180, x = Math.sin(a) / 2, y = -Math.cos(a) / 2; defs.push(`<linearGradient id="${id}" x1="${r2(0.5 - x)}" y1="${r2(0.5 - y)}" x2="${r2(0.5 + x)}" y2="${r2(0.5 + y)}">${stops}</linearGradient>`); }
      return `url(#${id})`;
    }
    return ink(c, "none");
  }
  STU.PATTERNS = { dots: "Dots", grid: "Grid", lines: "Stripes", waves: "Waves", zigzag: "Zigzag", confetti: "Confetti", triangles: "Triangles", scales: "Scales", kente: "Kente", mudcloth: "Mud cloth", batik: "Batik", plus: "Plus signs" };
  function tile(p, s, b, c, id) {           // one tile of s × s; b and c are the two colours on the ground
    const u = s / 100, P = (d, x) => `<path d="${d}" ${x}/>`, S = (w, col) => `fill="none" stroke="${col || b}" stroke-width="${r2(w * u)}" stroke-linecap="round" stroke-linejoin="round"`, k = (...n) => n.map((v) => (typeof v === "number" ? r2(v * u) : v)).join(" ");
    const R = (x, y, w, h, f) => `<rect x="${r2(x * u)}" y="${r2(y * u)}" width="${r2(w * u)}" height="${r2(h * u)}" fill="${f}"/>`, C = (x, y, r, f) => `<circle cx="${r2(x * u)}" cy="${r2(y * u)}" r="${r2(r * u)}" fill="${f}"/>`;
    const T = {
      dots: () => C(25, 25, 9, b) + C(75, 75, 9, b), grid: () => P(k("M", 0, 0, "H", 100, "M", 0, 0, "V", 100), S(3)), plus: () => P(k("M", 25, 13, "V", 37, "M", 13, 25, "H", 37, "M", 75, 63, "V", 87, "M", 63, 75, "H", 87), S(5)),
      lines: () => P(k("M", -10, 60, "L", 60, -10, "M", -10, 160, "L", 160, -10, "M", 40, 110, "L", 110, 40), S(14)), zigzag: () => P(k("M", 0, 30, "L", 25, 10, "L", 50, 30, "L", 75, 10, "L", 100, 30), S(6)) + P(k("M", 0, 80, "L", 25, 60, "L", 50, 80, "L", 75, 60, "L", 100, 80), S(6, c)),
      waves: () => P(k("M", 0, 25, "Q", 25, 5, 50, 25, "T", 100, 25), S(6)) + P(k("M", 0, 75, "Q", 25, 55, 50, 75, "T", 100, 75), S(6, c)),
      confetti: () => R(10, 14, 14, 6, b) + C(60, 20, 5, c) + P(k("M", 80, 50, "L", 92, 58, "L", 80, 66, "Z"), `fill="${b}"`) + R(34, 58, 6, 14, c) + C(14, 84, 5, b) + P(k("M", 58, 88, "Q", 66, 76, 74, 88), S(4, c)),
      triangles: () => P(k("M", 0, 50, "L", 25, 0, "L", 50, 50, "Z"), `fill="${b}"`) + P(k("M", 50, 100, "L", 75, 50, "L", 100, 100, "Z"), `fill="${c}"`), scales: () => [[0, 50], [100, 50], [50, 100], [0, 100], [100, 100], [50, 50]].map(([x, y]) => `<circle cx="${r2(x * u)}" cy="${r2(y * u)}" r="${r2(46 * u)}" fill="none" stroke="${y === 100 ? b : c}" stroke-width="${r2(4 * u)}"/>`).join(""),
      kente: () => { let o = ""; for (let i = 0; i < 5; i++) o += R(0, i * 10, 50, 5, i % 2 ? c : b); for (let i = 0; i < 5; i++) o += R(50 + i * 10, 0, 5, 50, i % 2 ? b : c); o += P(k("M", 0, 75, "L", 25, 50, "L", 50, 75, "L", 25, 100, "Z"), `fill="${b}"`) + P(k("M", 13, 75, "L", 25, 63, "L", 37, 75, "L", 25, 87, "Z"), `fill="${c}"`); for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) if ((i + j) % 2 === 0) o += R(50 + i * 16.66, 50 + j * 16.66, 16.66, 16.66, i === 1 ? c : b); return o; },
      mudcloth: () => P(k("M", 8, 12, "H", 42, "M", 8, 22, "H", 42, "M", 25, 30, "V", 46), S(4)) + [60, 75, 90].map((x) => C(x, 14, 3.4, b) + C(x, 30, 3.4, b)).join("") + P(k("M", 8, 60, "L", 25, 76, "L", 42, 60, "M", 8, 76, "L", 25, 92, "L", 42, 76), S(4)) + P(k("M", 60, 62, "L", 90, 92, "M", 90, 62, "L", 60, 92), S(4, c)),
      batik: () => [0, 90, 180, 270].map((a) => `<ellipse cx="${r2(50 * u)}" cy="${r2(28 * u)}" rx="${r2(9 * u)}" ry="${r2(18 * u)}" fill="${b}" transform="rotate(${a} ${r2(50 * u)} ${r2(50 * u)})"/>`).join("") + C(50, 50, 7, c) + [[0, 0], [100, 0], [0, 100], [100, 100]].map(([x, y]) => C(x, y, 16, c) + C(x, y, 8, b)).join(""),
    };
    return `<pattern id="${id}" width="${r2(s)}" height="${r2(s)}" patternUnits="userSpaceOnUse">${(T[p] || T.dots)()}</pattern>`;
  }
  function cover(pic, w, h, cx, cy, z) { const k = Math.max(w / pic.w, h / pic.h) * Math.max(1, num(z, 1)), iw = pic.w * k, ih = pic.h * k; return { x: (w - iw) / 2 + num(cx) * (iw - w) / 2, y: (h - ih) / 2 + num(cy) * (ih - h) / 2, w: iw, h: ih }; }
  STU.cover = cover;
  function background(d, bg, u, defs, opt) {
    const W = d.w, H = d.h, full = `x="0" y="0" width="${W}" height="${H}"`; bg = bg || {};
    if (bg.k === "image" && shelf(d)[bg.m]) {
      const b = cover(shelf(d)[bg.m], W, H, bg.x, bg.y, bg.z); let f = "";
      if (bg.bl) { defs.push(`<filter id="${u}bf" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="${r2(bg.bl * Math.max(W, H) / 1500)}" edgeMode="duplicate"/></filter>`); f = ` filter="url(#${u}bf)"`; }
      return `<rect ${full} fill="${paint(bg.c || "#ffffff", u + "bc", defs)}"/><image href="${src(d, bg.m, opt)}" x="${r2(b.x)}" y="${r2(b.y)}" width="${r2(b.w)}" height="${r2(b.h)}" preserveAspectRatio="none" opacity="${num(bg.op, 1)}"${f}/>` + (bg.tint && bg.tint !== "none" ? `<rect ${full} fill="${paint(bg.tint, u + "bt", defs)}"/>` : "");
    }
    if (bg.k === "pattern") { defs.push(tile(bg.p, Math.max(4, num(bg.s, 60)), ink(typeof bg.c2 === "string" ? bg.c2 : "#0b7a4b"), ink(typeof bg.c3 === "string" ? bg.c3 : "#e2b23c"), u + "bp")); return `<rect ${full} fill="${paint(bg.c || "#ffffff", u + "bc", defs)}"/><rect ${full} fill="url(#${u}bp)" opacity="${num(bg.op, 1)}"/>`; }
    if (bg.c === "none") return "";
    return `<rect ${full} fill="${paint(bg.c || "#ffffff", u + "bc", defs)}"/>`;
  }
  const src = (d, m, opt) => esc(opt && opt.inline ? d.media[m] : shelf(d)[m].url);

  // ───────────────────────── shapes ─────────────────────────
  const poly = (n, w, h, turn) => { let o = ""; for (let i = 0; i < n; i++) { const a = (i / n) * 2 * Math.PI - Math.PI / 2 + (turn || 0); o += (i ? "L" : "M") + r2(w / 2 + w / 2 * Math.cos(a)) + " " + r2(h / 2 + h / 2 * Math.sin(a)); } return o + "Z"; };
  const unit = (d) => (w, h) => { let i = 0; return d.replace(/-?\d+(\.\d+)?/g, (v) => r2(+v / 100 * (i++ % 2 ? h : w))); };        // only x y pairs (M L C Q)
  const star = (n, k) => (w, h) => { let o = ""; for (let i = 0; i < n * 2; i++) { const a = i / n * Math.PI - Math.PI / 2, r = i % 2 ? k : 1; o += (i ? "L" : "M") + r2(w / 2 + w / 2 * r * Math.cos(a)) + " " + r2(h / 2 + h / 2 * r * Math.sin(a)); } return o + "Z"; };
  const rect = (w, h, r) => { r = Math.min(num(r), w / 2, h / 2); return r ? `M${r2(r)} 0H${r2(w - r)}A${r2(r)} ${r2(r)} 0 0 1 ${r2(w)} ${r2(r)}V${r2(h - r)}A${r2(r)} ${r2(r)} 0 0 1 ${r2(w - r)} ${r2(h)}H${r2(r)}A${r2(r)} ${r2(r)} 0 0 1 0 ${r2(h - r)}V${r2(r)}A${r2(r)} ${r2(r)} 0 0 1 ${r2(r)} 0Z` : `M0 0H${r2(w)}V${r2(h)}H0Z`; };
  const SH = (STU.SHAPES = {
    rect: ["Rectangle", rect], circle: ["Circle", (w, h) => `M0 ${r2(h / 2)}A${r2(w / 2)} ${r2(h / 2)} 0 1 1 ${r2(w)} ${r2(h / 2)}A${r2(w / 2)} ${r2(h / 2)} 0 1 1 0 ${r2(h / 2)}Z`],
    triangle: ["Triangle", unit("M50 0L100 100L0 100Z")], right: ["Corner", unit("M0 0L100 100L0 100Z")], diamond: ["Diamond", unit("M50 0L100 50L50 100L0 50Z")], polygon: ["Polygon", (w, h, r, n) => poly(n || 6, w, h)],
    pentagon: ["Pentagon", (w, h) => poly(5, w, h)], octagon: ["Octagon", (w, h) => poly(8, w, h, Math.PI / 8)], star: ["Star", star(5, 0.42)], star4: ["Sparkle", unit("M50 0C54 34 66 46 100 50C66 54 54 66 50 100C46 66 34 54 0 50C34 46 46 34 50 0Z")], burst: ["Burst", star(16, 0.8)], sun: ["Sun", star(12, 0.62)], seal: ["Seal", star(28, 0.91)],
    heart: ["Heart", unit("M50 95C10 65 0 45 0 28C0 10 14 0 28 0C38 0 46 6 50 16C54 6 62 0 72 0C86 0 100 10 100 28C100 45 90 65 50 95Z")], arch: ["Arch", (w, h) => { const r = Math.min(w / 2, h); return `M0 ${r2(h)}V${r2(r)}A${r2(w / 2)} ${r2(r)} 0 0 1 ${r2(w)} ${r2(r)}V${r2(h)}Z`; }],
    half: ["Half circle", (w, h) => `M0 ${r2(h)}A${r2(w / 2)} ${r2(h)} 0 0 1 ${r2(w)} ${r2(h)}Z`], quarter: ["Quarter", (w, h) => `M0 0A${r2(w)} ${r2(h)} 0 0 1 ${r2(w)} ${r2(h)}H0Z`], ring: ["Ring", (w, h) => SH.circle[1](w, h) + `M${r2(w * 0.2)} ${r2(h / 2)}A${r2(w * 0.3)} ${r2(h * 0.3)} 0 1 0 ${r2(w * 0.8)} ${r2(h / 2)}A${r2(w * 0.3)} ${r2(h * 0.3)} 0 1 0 ${r2(w * 0.2)} ${r2(h / 2)}Z`],
    arrow: ["Arrow", unit("M0 30L60 30L60 0L100 50L60 100L60 70L0 70Z")], chevron: ["Chevron", unit("M0 0L75 0L100 50L75 100L0 100L25 50Z")], tag: ["Label", unit("M0 0L80 0L100 50L80 100L0 100Z")], ribbon: ["Ribbon", unit("M0 0L100 0L90 50L100 100L0 100L10 50Z")], bubble: ["Speech bubble", unit("M10 0L90 0C96 0 100 5 100 12L100 66C100 73 96 78 90 78L40 78L20 100L22 78L10 78C4 78 0 73 0 66L0 12C0 5 4 0 10 0Z")],
    cross: ["Plus", unit("M33 0L67 0L67 33L100 33L100 67L67 67L67 100L33 100L33 67L0 67L0 33L33 33Z")], crescent: ["Crescent", unit("M70 4C36 -8 0 16 0 50C0 84 36 108 70 96C48 90 32 72 32 50C32 28 48 10 70 4Z")], cloud: ["Cloud", unit("M25 90C8 90 0 78 0 66C0 54 9 45 20 44C22 24 36 10 54 10C70 10 82 20 86 36C95 39 100 47 100 58C100 76 88 90 72 90Z")], drop: ["Drop", unit("M50 0C70 30 90 48 90 68C90 88 72 100 50 100C28 100 10 88 10 68C10 48 30 30 50 0Z")],
    blob1: ["Blob", unit("M58 4C78 2 98 18 98 42C98 62 88 70 80 84C70 100 44 100 28 90C10 80 0 62 4 42C8 24 18 24 30 14C38 8 46 5 58 4Z")], blob2: ["Blob 2", unit("M44 3C64 -4 82 12 92 30C102 50 100 72 82 82C68 90 60 98 42 97C22 96 4 84 2 62C0 44 12 40 18 26C24 12 30 8 44 3Z")], blob3: ["Blob 3", unit("M30 8C50 0 62 14 76 18C94 24 100 40 97 56C94 76 78 78 68 90C56 102 36 100 22 88C6 76 0 60 3 42C6 24 14 14 30 8Z")],
    wave: ["Wave", unit("M0 40C17 0 33 0 50 30C67 60 83 60 100 20L100 100L0 100Z")], slant: ["Slant", unit("M0 40L100 0L100 100L0 100Z")], torn: ["Torn paper", unit("M0 12L6 6L13 14L21 5L29 13L38 4L46 12L55 6L63 14L72 5L80 13L89 5L100 11L100 90L92 96L84 88L76 97L67 89L58 96L49 88L41 97L32 89L24 96L15 88L7 96L0 89Z")], ticket: ["Ticket", (w, h) => { const r = h * 0.13; return `M0 0H${r2(w)}V${r2(h / 2 - r)}A${r2(r)} ${r2(r)} 0 0 0 ${r2(w)} ${r2(h / 2 + r)}V${r2(h)}H0V${r2(h / 2 + r)}A${r2(r)} ${r2(r)} 0 0 0 0 ${r2(h / 2 - r)}Z`; }],
    line: ["Line", (w, h) => `M0 ${r2(h / 2)}H${r2(w)}`], larrow: ["Line arrow", (w, h) => `M0 ${r2(h / 2)}H${r2(w)}M${r2(w - h / 2)} 0L${r2(w)} ${r2(h / 2)}L${r2(w - h / 2)} ${r2(h)}`], squiggle: ["Squiggle", (w, h) => { let o = `M0 ${r2(h / 2)}`; for (let i = 0; i < 6; i++) o += `Q${r2((i + 0.5) * w / 6)} ${i % 2 ? r2(h) : 0} ${r2((i + 1) * w / 6)} ${r2(h / 2)}`; return o; }],
  });
  STU.OPEN = ["line", "larrow", "squiggle"];
  const outline = (s, w, h, rad, n) => (SH[s] || SH.rect)[1](w, h, rad, n);
  STU.shapePath = outline;

  // ───────────────────────── picture looks ─────────────────────────
  function looks(f, id, defs) {
    const steps = [], a = (v) => r2(v);
    if (f.b || f.c) { const c = 1 + num(f.c) / 100, i = num(f.b) / 200 + 0.5 - 0.5 * c; steps.push(`<feComponentTransfer>${["R", "G", "B"].map((x) => `<feFunc${x} type="linear" slope="${a(c)}" intercept="${Math.round(i * 1000) / 1000}"/>`).join("")}</feComponentTransfer>`); }
    if (f.s) steps.push(`<feColorMatrix type="saturate" values="${a(1 + num(f.s) / 100)}"/>`);
    if (f.h) steps.push(`<feColorMatrix type="hueRotate" values="${a(f.h)}"/>`);
    if (f.w) { const w = num(f.w) / 100 * 0.22; steps.push(`<feColorMatrix type="matrix" values="${1 + w} 0 0 0 0 0 ${1 + w * 0.2} 0 0 0 0 0 ${1 - w} 0 0 0 0 0 1 0"/>`); }
    if (Array.isArray(f.duo)) { const x = rgb(f.duo[0]), y = rgb(f.duo[1]), q = (v) => Math.round(v / 2.55) / 100; steps.push('<feColorMatrix type="matrix" values=".3 .59 .11 0 0 .3 .59 .11 0 0 .3 .59 .11 0 0 0 0 0 1 0"/>' + `<feComponentTransfer>${["R", "G", "B"].map((n, i) => `<feFunc${n} type="table" tableValues="${q(x[i])} ${q(y[i])}"/>`).join("")}</feComponentTransfer>`); }
    if (f.bl) steps.push(`<feGaussianBlur stdDeviation="${a(num(f.bl) / 6)}" edgeMode="duplicate"/>`);
    if (!steps.length) return "";
    defs.push(`<filter id="${id}" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">${steps.join("")}</filter>`);
    return ` filter="url(#${id})"`;
  }

  // ───────────────────────── charts ─────────────────────────
  function chart(e, grow) {                  // grow: 0…1, how far it has come up (films)
    const G = grow === undefined ? 1 : grow, c = e.chart || {}, v = (c.v || []).map((x) => num(x)), l = c.l || [], w = e.w, h = e.h, col = (i) => ink((c.c || [])[i % Math.max(1, (c.c || []).length)], "#0b7a4b"), tx = ink(typeof e.color === "string" ? e.color : "#333333"), fs = Math.max(6, Math.min(w, h) * 0.055);
    const T = (x, y, t, an, s) => `<text x="${r2(x)}" y="${r2(y)}" font-family="'${esc(e.font || "Inter")}', sans-serif" font-size="${r2(s || fs)}" fill="${tx}" text-anchor="${an || "middle"}">${esc(t)}</text>`;
    const nice = (n) => (G < 1 && v.every(Number.isInteger) && Math.abs(n) < 1e4 ? String(Math.round(n)) : Math.abs(n) >= 1e6 ? r2(n / 1e6) + "M" : Math.abs(n) >= 1e4 ? r2(n / 1e3) + "k" : String(r2(n)));
    if (!v.length) return T(w / 2, h / 2, "No numbers yet");
    if (c.k === "progress") { const p = Math.max(0, Math.min(1, v[0] / (v[1] || 100))) * G, H = Math.min(h, w * 0.24), y0 = (h - H) / 2, t = H * 0.36; return `<rect y="${r2(y0 + H - t)}" width="${w}" height="${r2(t)}" rx="${r2(t / 2)}" fill="${tx}" opacity=".14"/><rect y="${r2(y0 + H - t)}" width="${r2(Math.max(t, w * p))}" height="${r2(t)}" rx="${r2(t / 2)}" fill="${col(0)}"/>` + T(0, y0 + H * 0.42, l[0] || "", "start", H * 0.32) + T(w, y0 + H * 0.42, Math.round(p * 100) + "%", "end", H * 0.32); }
    if (c.k === "pie" || c.k === "donut") {
      const pos = v.map((x) => Math.max(0, x)), sum = pos.reduce((a, b) => a + b, 0) || 1, R = Math.min(w * 0.5, h) / 2 * 0.96, cx = R * 1.04, cy = h / 2; let a = -Math.PI / 2, o = "";
      pos.forEach((x, i) => { const t = x / sum * Math.PI * 2 * G; if (t >= Math.PI * 2 - 1e-6) o += `<circle cx="${r2(cx)}" cy="${r2(cy)}" r="${r2(R)}" fill="${col(i)}"/>`; else if (t > 0) { o += `<path d="M${r2(cx)} ${r2(cy)}L${r2(cx + R * Math.cos(a))} ${r2(cy + R * Math.sin(a))}A${r2(R)} ${r2(R)} 0 ${t > Math.PI ? 1 : 0} 1 ${r2(cx + R * Math.cos(a + t))} ${r2(cy + R * Math.sin(a + t))}Z" fill="${col(i)}"/>`; } a += t; });
      if (c.k === "donut") o = `<mask id="m${++seq}k"><rect width="${w}" height="${h}" fill="#fff"/><circle cx="${r2(cx)}" cy="${r2(cy)}" r="${r2(R * 0.58)}" fill="#000"/></mask><g mask="url(#m${seq}k)">${o}</g>`;
      const step = Math.min(fs * 1.9, h / v.length); return o + v.map((x, i) => { const y = h / 2 - (v.length - 1) * step / 2 + i * step, x0 = cx + R + fs * 1.2; return `<rect x="${r2(x0)}" y="${r2(y - fs * 0.45)}" width="${r2(fs * 0.9)}" height="${r2(fs * 0.9)}" rx="${r2(fs * 0.2)}" fill="${col(i)}"/>` + T(x0 + fs * 1.4, y + fs * 0.35, `${l[i] || ""}  ${Math.round(pos[i] / sum * 100)}%`, "start"); }).join("");
    }
    const top = fs * 1.6, bot = h - fs * 1.9, max = Math.max(...v, 0) || 1, min = Math.min(...v, 0), Y = (x) => bot - (x * G - min) / (max - min || 1) * (bot - top), bw = w / v.length;
    let o = `<path d="M0 ${r2(Y(0))}H${w}" stroke="${tx}" stroke-width="${r2(fs * 0.08)}" opacity=".4"/>`;
    if (c.k === "line") { const p = v.map((x, i) => [bw * (i + 0.5), Y(x)]); o += `<path d="M${p.map((q) => q.map(r2).join(" ")).join("L")}" fill="none" stroke="${col(0)}" stroke-width="${r2(fs * 0.32)}" stroke-linejoin="round" stroke-linecap="round"/>` + p.map((q, i) => `<circle cx="${r2(q[0])}" cy="${r2(q[1])}" r="${r2(fs * 0.36)}" fill="${col(0)}"/>` + T(q[0], q[1] - fs * 0.7, nice(v[i] * G))).join(""); }
    else o += v.map((x, i) => `<rect x="${r2(bw * i + bw * 0.16)}" y="${r2(Math.min(Y(x), Y(0)))}" width="${r2(bw * 0.68)}" height="${r2(Math.max(1, Math.abs(Y(x) - Y(0))))}" rx="${r2(Math.min(bw * 0.08, 14))}" fill="${col((c.c || []).length > 1 ? i : 0)}"/>` + T(bw * (i + 0.5), Math.min(Y(x), Y(0)) - fs * 0.4, nice(x * G))).join("");
    return o + l.slice(0, v.length).map((t, i) => T(bw * (i + 0.5), h - fs * 0.4, t)).join("");
  }

  // ───────────────────────── one element ─────────────────────────
  function inside(d, e, u, defs, opt) {
    const w = e.w, h = e.h;
    if (e.t === "text") return text(e, u, defs, opt.row);
    if (e.t === "shape") {
      const open = STU.OPEN.includes(e.s), f = open ? "none" : paint(e.fill === undefined ? "#0b7a4b" : e.fill, u + "s", defs), sw = num(e.sw, open ? 6 : 0);
      return `<path d="${outline(e.s, w, h, e.rad, e.n)}" fill="${f}" fill-rule="evenodd"${sw ? ` stroke="${paint(e.stroke || (open ? e.fill : "#111111") || "#111111", u + "k", defs)}" stroke-width="${r2(sw)}" stroke-linejoin="round" stroke-linecap="${e.dash ? "butt" : "round"}"${e.dash ? ` stroke-dasharray="${r2(e.dash)} ${r2(e.dash * 0.7)}"` : ""}` : ""}/>`;
    }
    if (e.t === "art") return STU.artSVG(e, u, defs, opt.t);
    if (e.t === "image" || e.t === "video") {
      const p = shelf(d)[e.m]; if (!p) return `<rect width="${w}" height="${h}" fill="${e.t === "video" ? "#1f2430" : "#e5e7eb"}"/>`;
      const b = cover(p, w, h, e.cx, e.cy, e.z), path = outline(e.mask || "rect", w, h, e.rad), sw = num(e.sw); defs.push(`<clipPath id="${u}i"><path d="${path}"/></clipPath>`);
      const f = e.f ? looks(e.f, u + "l", defs) : "";
      return `<g clip-path="url(#${u}i)"><image href="${src(d, e.m, opt)}" x="${r2(b.x)}" y="${r2(b.y)}" width="${r2(b.w)}" height="${r2(b.h)}" preserveAspectRatio="none"${f}/>${e.f && e.f.v ? (defs.push(`<radialGradient id="${u}v" r="75%"><stop offset="45%" stop-color="#000" stop-opacity="0"/><stop offset="100%" stop-color="#000" stop-opacity="${r2(e.f.v / 110)}"/></radialGradient>`), `<rect width="${w}" height="${h}" fill="url(#${u}v)"/>`) : ""}</g>${sw ? `<path d="${path}" fill="none" stroke="${ink(typeof e.stroke === "string" ? e.stroke : "#ffffff")}" stroke-width="${r2(sw)}"/>` : ""}`;
    }
    if (e.t === "icon") { const s = Math.min(w, h), ch = (STU.iconMap || {})[e.i] || "\uf588"; return `<text x="${r2(w / 2)}" y="${r2(h / 2)}" font-family="bootstrap-icons" font-size="${r2(s)}" text-anchor="middle" dominant-baseline="central" fill="${paint(e.color || "#111111", u + "c", defs)}">${esc(ch)}</text>`; }
    if (e.t === "qr") { const q = STU.qr(STU.fill(e.text || " ", opt.row)); const n = q.length, m = 2; let p = ""; for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q[y][x]) { let k = 1; while (x + k < n && q[y][x + k]) k++; p += `M${x + m} ${y + m}h${k}v1h-${k}z`; x += k; } return `<svg width="${w}" height="${h}" viewBox="0 0 ${n + 2 * m} ${n + 2 * m}" shape-rendering="crispEdges">${e.back === "none" ? "" : `<rect width="100%" height="100%" fill="${ink(typeof e.back === "string" ? e.back : "#ffffff")}"/>`}<path d="${p}" fill="${ink(typeof e.color === "string" ? e.color : "#111111")}"/></svg>`; }
    if (e.t === "draw") return `<svg width="${w}" height="${h}" viewBox="0 0 ${num(e.vw, 100)} ${num(e.vh, 100)}" preserveAspectRatio="none" overflow="visible"><path d="${/^[-MLHVCSQTAZa-z\d\s.,+]*$/i.test(e.d || "") ? e.d : ""}" fill="${e.fill ? paint(e.fill, u + "s", defs) : "none"}" stroke="${ink(typeof e.stroke === "string" ? e.stroke : "#111111")}" stroke-width="${r2(num(e.sw, 6))}" stroke-linecap="round" stroke-linejoin="round" opacity="1"/></svg>`;
    if (e.t === "chart") return chart(e, opt.grow);
    return "";
  }
  STU.place = (e) => { const f = e.fx || e.fy ? ` translate(${e.fx ? r2(e.w) : 0} ${e.fy ? r2(e.h) : 0}) scale(${e.fx ? -1 : 1} ${e.fy ? -1 : 1})` : ""; return `translate(${r2(e.x)} ${r2(e.y)})${e.rot ? ` rotate(${r2(e.rot)} ${r2(e.w / 2)} ${r2(e.h / 2)})` : ""}${f}`; };
  STU.element = function (d, e, opt) {
    opt = opt || {}; const u = "s" + (++seq) + "_", defs = []; let body = inside(d, e, u, defs, opt), f = "";
    if (e.sh) { defs.push(`<filter id="${u}sh" x="-50%" y="-50%" width="200%" height="200%"><feDropShadow dx="${r2(e.sh.x)}" dy="${r2(e.sh.y)}" stdDeviation="${r2(num(e.sh.b) / 2)}" flood-color="${ink(e.sh.c, "#00000066").slice(0, 7)}" flood-opacity="${ink(e.sh.c, "#00000066").length === 9 ? r2(parseInt(e.sh.c.slice(7), 16) / 255) : 1}"/></filter>`); f = ` filter="url(#${u}sh)"`; }
    return `<g data-el="${esc(e.id)}" transform="${STU.place(e)}"${e.op !== undefined && e.op < 1 ? ` opacity="${num(e.op, 1)}"` : ""}>${defs.length ? `<defs>${defs.join("")}</defs>` : ""}<g${f}>${body}</g></g>`;
  };
  /* a page as SVG text. opt: inline (pictures as data), css (fonts), row (values for {{fields}}), only (ids), bg (false: without), w, h */
  STU.svg = function (d, page, opt) {
    opt = opt || {}; const u = "b" + (++seq) + "_", defs = [], bg = opt.bg === false ? "" : background(d, page.bg, u, defs, opt);
    const els = page.els.filter((e) => !e.hide && (!opt.only || opt.only.includes(e.id))).map((e) => STU.element(d, e, opt)).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${num(d.w, 100)} ${num(d.h, 100)}"${opt.w ? ` width="${r2(opt.w)}" height="${r2(opt.h)}"` : ""}>${opt.css ? `<style>${opt.css}</style>` : ""}${defs.length ? `<defs>${defs.join("")}</defs>` : ""}${bg}${els}</svg>`;
  };
  /* a page as a canvas. scale: pixels for one unit of the design */
  STU.canvas = async function (d, page, scale, opt) {
    opt = opt || {}; const w = Math.max(1, Math.round(d.w * scale)), h = Math.max(1, Math.round(d.h * scale));
    const css = opt.css !== undefined ? opt.css : await STU.fontCSS({ pages: [page] , media: {} });
    let s = STU.svg(d, page, Object.assign({}, opt, { inline: true, css, w, h }));
    const url = URL.createObjectURL(new Blob([s], { type: "image/svg+xml" })), im = new Image(); im.decoding = "sync";
    try { await new Promise((ok, no) => { im.onload = ok; im.onerror = () => no(new Error("The picture could not be drawn.")); im.src = url; }); if (im.decode) await im.decode().catch(() => 0);
      const c = document.createElement("canvas"); c.width = w; c.height = h; const g = c.getContext("2d");
      if (opt.paper) { g.fillStyle = opt.paper; g.fillRect(0, 0, w, h); } g.drawImage(im, 0, 0, w, h); return c;
    } finally { URL.revokeObjectURL(url); }
  };

  // ───────────────────────── QR codes (error correction M, bytes) ─────────────────────────
  const EC = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28];
  const BL = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49];
  const cache = new Map();
  STU.qr = function (t) {
    t = String(t); if (cache.has(t)) return cache.get(t);
    const data = new TextEncoder().encode(t).slice(0, 2300), raw = (v) => { let r = (16 * v + 128) * v + 64; if (v > 1) { const n = Math.floor(v / 7) + 2; r -= (25 * n - 10) * n - 55; if (v > 6) r -= 36; } return r; };
    let v = 1; while (v < 40 && (Math.floor(raw(v) / 8) - EC[v] * BL[v]) * 8 < 4 + (v < 10 ? 8 : 16) + data.length * 8) v++;
    const cap = Math.floor(raw(v) / 8) - EC[v] * BL[v], bits = [], push = (x, n) => { for (let i = n - 1; i >= 0; i--) bits.push((x >>> i) & 1); };
    push(4, 4); push(data.length, v < 10 ? 8 : 16); data.forEach((b) => push(b, 8)); push(0, Math.min(4, cap * 8 - bits.length)); push(0, (8 - bits.length % 8) % 8);
    for (let p = 0xec; bits.length < cap * 8; p ^= 0xec ^ 0x11) push(p, 8);
    const cw = []; for (let i = 0; i < bits.length; i += 8) cw.push(parseInt(bits.slice(i, i + 8).join(""), 2));
    const mul = (x, y) => { let z = 0; for (let i = 7; i >= 0; i--) { z = (z << 1) ^ ((z >>> 7) * 0x11d); z ^= ((y >>> i) & 1) * x; } return z; };
    const div = new Array(EC[v]).fill(0); div[EC[v] - 1] = 1; for (let i = 0, root = 1; i < EC[v]; i++) { for (let j = 0; j < div.length; j++) { div[j] = mul(div[j], root); if (j + 1 < div.length) div[j] ^= div[j + 1]; } root = mul(root, 2); }
    const total = Math.floor(raw(v) / 8), nb = BL[v], short = nb - total % nb, len = Math.floor(total / nb), blocks = [];
    for (let i = 0, k = 0; i < nb; i++) { const dat = cw.slice(k, k + len - EC[v] + (i < short ? 0 : 1)); k += dat.length; const rem = new Array(EC[v]).fill(0); for (const b of dat) { const f = b ^ rem.shift(); rem.push(0); div.forEach((c, j) => (rem[j] ^= mul(c, f))); } if (i < short) dat.push(0); blocks.push(dat.concat(rem)); }
    const all = []; for (let i = 0; i < blocks[0].length; i++) blocks.forEach((b, j) => { if (i !== len - EC[v] || j >= short) all.push(b[i]); });
    const n = 17 + 4 * v, M = Array.from({ length: n }, () => new Array(n).fill(0)), F = Array.from({ length: n }, () => new Array(n).fill(0)), set = (x, y, b) => { M[y][x] = b ? 1 : 0; F[y][x] = 1; };
    for (let i = 0; i < n; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
    [[3, 3], [n - 4, 3], [3, n - 4]].forEach(([cx, cy]) => { for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) { const k = Math.max(Math.abs(dx), Math.abs(dy)), x = cx + dx, y = cy + dy; if (x >= 0 && x < n && y >= 0 && y < n) set(x, y, k !== 2 && k !== 4); } });
    const al = []; if (v > 1) { const c = Math.floor(v / 7) + 2, step = v === 32 ? 26 : Math.ceil((v * 4 + 4) / (c * 2 - 2)) * 2; al.push(6); for (let p = n - 7; al.length < c; p -= step) al.splice(1, 0, p); }
    al.forEach((x, i) => al.forEach((y, j) => { if ((i === 0 && j === 0) || (i === 0 && j === al.length - 1) || (i === al.length - 1 && j === 0)) return; for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(x + dx, y + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1); }));
    const fmt = (m) => { let r = m; for (let i = 0; i < 10; i++) r = (r << 1) ^ ((r >>> 9) * 0x537); const b = ((m << 10) | r) ^ 0x5412, g = (i) => (b >>> i) & 1; for (let i = 0; i <= 5; i++) set(8, i, g(i)); set(8, 7, g(6)); set(8, 8, g(7)); set(7, 8, g(8)); for (let i = 9; i < 15; i++) set(14 - i, 8, g(i)); for (let i = 0; i < 8; i++) set(n - 1 - i, 8, g(i)); for (let i = 8; i < 15; i++) set(8, n - 15 + i, g(i)); set(8, n - 8, 1); };
    fmt(0); if (v >= 7) { let r = v; for (let i = 0; i < 12; i++) r = (r << 1) ^ ((r >>> 11) * 0x1f25); const b = (v << 12) | r; for (let i = 0; i < 18; i++) { const x = n - 11 + i % 3, y = Math.floor(i / 3); set(x, y, (b >>> i) & 1); set(y, x, (b >>> i) & 1); } }
    let i = 0; for (let right = n - 1; right >= 1; right -= 2) { if (right === 6) right = 5; for (let vert = 0; vert < n; vert++) for (let j = 0; j < 2; j++) { const x = right - j, y = ((right + 1) & 2) === 0 ? n - 1 - vert : vert; if (!F[y][x] && i < all.length * 8) { M[y][x] = (all[i >>> 3] >>> (7 - (i & 7))) & 1; i++; } } }
    const MASK = [(x, y) => (x + y) % 2, (x, y) => y % 2, (x) => x % 3, (x, y) => (x + y) % 3, (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2, (x, y) => (x * y) % 2 + (x * y) % 3, (x, y) => ((x * y) % 2 + (x * y) % 3) % 2, (x, y) => ((x + y) % 2 + (x * y) % 3) % 2];
    const flip = (m) => { for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (!F[y][x] && !MASK[m](x, y)) M[y][x] ^= 1; };
    const score = () => { let s = 0, dark = 0; const run = (get) => { for (let a = 0; a < n; a++) { let c = -1, k = 0, h = ""; for (let b = 0; b < n; b++) { const q = get(a, b); h += q; if (q === c) { k++; if (k === 5) s += 3; else if (k > 5) s++; } else { c = q; k = 1; } } for (const p of ["10111010000", "00001011101"]) { let at = -1; while ((at = h.indexOf(p, at + 1)) >= 0) s += 40; } } }; run((a, b) => M[a][b]); run((a, b) => M[b][a]); for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) { dark += M[y][x]; if (x < n - 1 && y < n - 1 && M[y][x] === M[y][x + 1] && M[y][x] === M[y + 1][x] && M[y][x] === M[y + 1][x + 1]) s += 3; } return s + Math.floor(Math.abs(dark * 20 - n * n * 10) / (n * n)) * 10; };
    let best = 0, low = Infinity; for (let m = 0; m < 8; m++) { flip(m); fmt(m); const s = score(); if (s < low) { low = s; best = m; } flip(m); } flip(best); fmt(best);
    if (cache.size > 300) cache.clear(); cache.set(t, M); return M;
  };

  // ───────────────────────── a design in the viewer ─────────────────────────
  STU.show = async function (host, d, o) {
    await STU.ready(d);
    if (STU.moving && STU.player && STU.moving(d)) return STU.cinema(host, d, o || {});
    host.innerHTML = d.pages.map((p, i) => `<figure class="stu-page"><div style="width:min(100%, ${r2(76 * d.w / d.h)}vh)">${STU.svg(d, p)}</div>${d.pages.length > 1 ? `<figcaption>${i + 1} / ${d.pages.length}</figcaption>` : ""}</figure>`).join("");
  };
})();
