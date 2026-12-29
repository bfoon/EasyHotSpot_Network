/* File vouchers: how a card looks, print sheets and pictures. Drawn with the Studio's own code. */
(function () {
  "use strict";
  const STU = window.STU, FV = (window.FV = {}), uid = () => STU.uid("e");
  const txt = (text, o) => Object.assign({ id: uid(), t: "text", text, x: 0, y: 0, w: 100, h: 10, size: 30, weight: 400, font: "Inter", lh: 1.15, align: "left", color: "#111" }, o);
  const shp = (s, x, y, w, h, fill, o) => Object.assign({ id: uid(), t: "shape", s, x, y, w, h, fill }, o), ico = (i, x, y, s, color, o) => Object.assign({ id: uid(), t: "icon", i, x, y, w: s, h: s, color }, o);
  FV.palette = (n) => STU.PALETTES.find((p) => p.name === n) || STU.PALETTES[0];
  const LOOK = {
    wave: (P) => ({ bg: { k: "color", c: P.paper }, els: [shp("wave", 0, 330, 900, 170, P.light), shp("wave", 0, 400, 900, 100, P.main)], foot: STU.on(P.main, P.ink, "#ffffff"), head: P.main, ink: P.ink }),
    bold: (P) => ({ bg: { k: "color", c: { g: [P.main, STU.mix(P.main, "#000000", .28)], a: 120 } }, els: [shp("circle", -120, 250, 420, 420, "#ffffff", { op: .08 }), shp("circle", 380, -190, 380, 380, "#ffffff", { op: .08 })], ink: STU.on(STU.mix(P.main, "#000000", .2), "#111111", "#ffffff"), head: STU.on(STU.mix(P.main, "#000000", .2), "#111111", "#ffffff") }),
    ticket: (P) => ({ bg: { k: "color", c: P.paper }, els: [shp("rect", 0, 0, 30, 500, P.main), shp("rect", 566, 0, 334, 500, P.main), shp("circle", 543, -24, 48, 48, "#ffffff"), shp("circle", 543, 476, 48, 48, "#ffffff"), shp("line", 317, 246, 500, 8, P.paper, { rot: 90, stroke: P.second, sw: 5, dash: 16 })], ink: P.ink, head: STU.contrast(P.main, P.paper) > 2.6 ? P.main : P.ink, side: STU.on(P.main, "#111111", "#ffffff") }),
    burst: (P) => ({ bg: { k: "color", c: P.paper }, els: [shp("sun", 420, -160, 620, 620, P.light), shp("rect", 0, 440, 900, 60, P.main), shp("star4", 470, 330, 60, 60, P.second), shp("star4", 535, 48, 38, 38, P.second)], ink: P.ink, head: STU.contrast(P.main, P.paper) > 2.6 ? P.main : P.ink, foot: STU.on(P.main, "#111111", "#ffffff") }),
    dots: (P) => ({ bg: { k: "pattern", p: "dots", s: 46, c: P.paper, c2: P.light, c3: P.light, op: .9 }, els: [shp("rect", 26, 26, 848, 448, "none", { stroke: P.main, sw: 6, rad: 26 })], ink: P.ink, head: STU.contrast(P.main, P.paper) > 2.6 ? P.main : P.ink }),
  };
  /* a card of 90 × 50 mm; {{…}} are filled in per voucher */
  FV.card = async function (c, business) {
    const P = FV.palette(c.palette), L = (LOOK[c.look] || LOOK.wave)(P), f = ["Poppins", "Inter"];
    await Promise.all(["800 60px Poppins", "600 20px Poppins", "400 20px Inter", "600 20px Inter", "700 26px 'Space Grotesk'"].map((x) => document.fonts.load(x).catch(() => 0)));
    const els = L.els.slice(); els.push(ico(c.icon.replace(/^bi-/, ""), 48, 42, 48, L.head), txt(business || "", { font: f[1], weight: 600, size: 24, x: 110, y: 52, w: 440, color: L.ink }));
    const big = STU.fit(txt("{{value}}", { font: f[0], weight: 800, x: 48, y: 108, w: 490, color: L.head, lh: 1.02 }), 86, 176); els.push(big);
    els.push(txt("{{name}}", { font: f[1], weight: 600, size: 26, x: 48, y: 296, w: 490, color: L.ink }), txt("{{holder}}", { font: f[1], weight: 600, size: 23, x: 48, y: 334, w: 490, color: L.ink }));
    els.push(txt("{{small}}", { font: f[1], size: 19, x: 48, y: 452, w: 500, color: L.foot || L.ink }), shp("rect", 604, 66, 258, 258, "#ffffff", { rad: 20 }), { id: uid(), t: "qr", text: "{{qr}}", x: 614, y: 76, w: 238, h: 238, color: "#111111", back: "#ffffff" });
    const side = L.side || L.ink; els.push(txt("{{code}}", { font: "Space Grotesk", weight: 700, size: 27, x: 580, y: 340, w: 306, align: "center", color: side }), txt("No {{number}}", { font: f[1], size: 17, x: 580, y: 378, w: 306, align: "center", color: side }));
    els.forEach((e) => { if (e.t === "text") e.h = STU.textHeight(e); });
    const d = { v: 1, w: 900, h: 500, unit: "mm", media: {}, pages: [{ id: "p1", bg: L.bg, els }] }; await STU.ready(d); return d;
  };
  FV.row = (c, v) => ({ value: v.value || c.gives, name: [c.name === (v.value || c.gives) ? "" : c.name, c.rule === "stamps" ? `${+c.amount || ""} stamps to fill it` : ""].filter(Boolean).join(" · "), holder: [v.holder, v.label].filter(Boolean).join(" · "), code: v.code, number: v.number || "0001", qr: v.qr || "EHSV:" + v.code.replace(/-/g, ""),
    small: [c.event_at ? new Date(c.event_at).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "", c.venue, v.ends ? "Until " + v.ends : "", c.terms].filter(Boolean).join(" · ").slice(0, 52) });
  /* a long value on this card only: smaller letters, so it never runs into the lines below */
  FV.pageFor = function (d, row) { const p = d.pages[0], i = p.els.findIndex((e) => e.text === "{{value}}"), e = Object.assign({}, p.els[i], { text: row.value }); STU.fit(e, 86, 176); e.y = 108 + (176 - e.h) / 2; return Object.assign({}, p, { id: "p" + e.size, els: p.els.map((x, j) => (j === i ? e : x)) }); };
  FV.svg = (d, row) => STU.svg(d, FV.pageFor(d, row), { row });
  FV.save = (blob, name) => { const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 30000); };
  FV.sheets = async (c, business, rows, tell) => { const d = await FV.card(c, business), list = rows.map((v) => { const row = FV.row(c, v); return { page: FV.pageFor(d, row), row }; }); return STU.toSheets(d, list, { paper: [2100, 2970], margin: 90, gap: 24, marks: true, dpi: 220, title: c.name }, tell); };
  FV.pictures = async (c, business, rows, tell) => { const d = await FV.card(c, business), out = []; const css = await STU.fontCSS({ pages: d.pages, media: {} }); for (let i = 0; i < rows.length; i++) { const row = FV.row(c, rows[i]), cv = await STU.canvas(d, FV.pageFor(d, row), 1.4, { css, row }); out.push({ name: `${rows[i].number}-${rows[i].code}.png`, data: await STU.bytes(cv, "image/png"), cv: rows.length === 1 ? cv : null }); if (tell) tell((i + 1) / rows.length); } return out; };
  FV.drop = function (label, got) { const input = label.querySelector("input[type=file]"); input.addEventListener("change", () => { if (input.files[0]) got(input.files[0]); input.value = ""; }); ["dragover", "dragleave", "drop"].forEach((n) => label.addEventListener(n, (e) => { e.preventDefault(); label.classList.toggle("over", n === "dragover"); if (n === "drop" && e.dataTransfer.files[0]) got(e.dataTransfer.files[0]); })); };
})();
