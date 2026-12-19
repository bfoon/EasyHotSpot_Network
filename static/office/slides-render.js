/* EasyOffice slides: drawing a slide (window.OXS). Used by the editor, the presenter and the live viewer on phones.
   A slide is 960 × 540 units; elements: text, shape, image, chart, table, qr. */
(function () {
  "use strict";
  const OXS = (window.OXS = {});
  OXS.W = 960; OXS.H = 540;
  OXS.THEMES = {
    emerald: { bg: "#ffffff", fg: "#0f172a", accent: "#0b7a4b", accent2: "#f59e0b", title: "#0b3d2a", name: "Emerald" },
    night: { bg: "#0f172a", fg: "#e2e8f0", accent: "#2dd4bf", accent2: "#f472b6", title: "#ffffff", name: "Night" },
    sunset: { bg: "#fff7ed", fg: "#431407", accent: "#ea580c", accent2: "#db2777", title: "#7c2d12", name: "Sunset" },
    ocean: { bg: "#eff6ff", fg: "#0c1a3a", accent: "#2563eb", accent2: "#0891b2", title: "#1e3a8a", name: "Ocean" },
    gambia: { bg: "#ffffff", fg: "#111827", accent: "#ce1126", accent2: "#0c1c8c", title: "#3a7728", name: "Gambia" },
    mono: { bg: "#fafafa", fg: "#171717", accent: "#171717", accent2: "#737373", title: "#000000", name: "Mono" },
  };
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  OXS.esc = esc;
  OXS.theme = (deck) => Object.assign({}, OXS.THEMES[deck.themeName] || OXS.THEMES.emerald, deck.theme || {});
  const hex = (v, d) => (/^#[0-9a-f]{6}$/i.test(v || "") ? v : d);
  OXS.hex = hex;

  function poly(kind) {
    if (kind === "triangle") return "50,0 100,100 0,100";
    if (kind === "arrow") return "0,30 65,30 65,0 100,50 65,100 65,70 0,70";
    if (kind === "star") { const p = []; for (let i = 0; i < 10; i++) { const a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 20 : 50; p.push((50 + Math.cos(a) * r).toFixed(1) + "," + (50 + Math.sin(a) * r).toFixed(1)); } return p.join(" "); }
    return null;
  }
  // one element as HTML (sizes in slide units; the slide is scaled as a whole)
  OXS.elHTML = function (e, t, opt) {
    opt = opt || {};
    const st = e.style || {}, N = (v) => (Number.isFinite(+v) ? +v : 0);
    const box = `left:${N(e.x)}px;top:${N(e.y)}px;width:${N(e.w)}px;height:${N(e.h)}px;${N(e.rot) ? `transform:rotate(${N(e.rot)}deg);` : ""}`;
    const align = ["left", "center", "right"].includes(st.align) ? st.align : "left";
    const id = opt.ids ? ` data-id="${esc(e.id)}"` : "";
    if (e.type === "text") {
      const color = hex(st.color, st.role === "title" ? t.title : t.fg);
      return `<div class="oxs-el oxs-text${st.role ? " r-" + st.role : ""}"${id} style="${box}color:${color};font-size:${+st.size || 24}px;${st.bold ? "font-weight:700;" : ""}${st.italic ? "font-style:italic;" : ""}text-align:${align};${st.valign === "middle" || st.valign === "bottom" ? `justify-content:${st.valign === "middle" ? "center" : "flex-end"};` : ""}"><div class="oxs-tx">${e.html || ""}</div></div>`;
    }
    if (e.type === "shape") {
      const kind = e.shape || "rect", fill = e.fill === "none" ? "none" : hex(e.fill, t.accent), sw = +e.sw || 0, stroke = e.stroke && e.stroke !== "none" ? hex(e.stroke, "#000000") : "none";
      let svg;
      if (kind === "line") svg = `<line x1="0" y1="0" x2="100" y2="100" stroke="${hex(e.stroke || e.fill, t.fg)}" stroke-width="${Math.max(1, sw || 3)}" vector-effect="non-scaling-stroke"/>`;
      else if (kind === "ellipse") svg = `<ellipse cx="50" cy="50" rx="50" ry="50" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else if (kind === "round") svg = `<rect x="0" y="0" width="100" height="100" rx="${Math.min(18, 18 * Math.min(e.w, e.h) / Math.max(e.w, 1))}" ry="${Math.min(18, 18 * Math.min(e.w, e.h) / Math.max(e.h, 1))}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else if (poly(kind)) svg = `<polygon points="${poly(kind)}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      else svg = `<rect x="0" y="0" width="100" height="100" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" vector-effect="non-scaling-stroke"/>`;
      const txt = e.text ? `<div class="oxs-stext" style="color:${hex(st.color, "#ffffff")};font-size:${+st.size || 20}px;${st.bold ? "font-weight:700" : ""}">${esc(e.text)}</div>` : "";
      return `<div class="oxs-el oxs-shape"${id} style="${box}"><svg viewBox="0 0 100 100" preserveAspectRatio="none" width="100%" height="100%">${svg}</svg>${txt}</div>`;
    }
    if (e.type === "image") {
      return `<div class="oxs-el oxs-img"${id} style="${box}"><img src="${esc(e.src || "")}" alt="" style="object-fit:${e.fit === "cover" ? "cover" : "contain"}" draggable="false"></div>`;
    }
    if (e.type === "qr") {
      const src = opt.qr ? opt.qr(e.text) : `/files/office/api/qr.png?t=${encodeURIComponent(e.text || "")}`;
      return `<div class="oxs-el oxs-img oxs-qr"${id} style="${box}"><img src="${esc(src)}" alt="QR code" draggable="false"></div>`;
    }
    if (e.type === "table") {
      const rows = (e.rows || []).slice(0, 30), size = +st.size || 16;
      return `<div class="oxs-el oxs-table"${id} style="${box}font-size:${size}px;color:${t.fg}"><table style="--acc:${t.accent}">${rows.map((r, i) => `<tr>${r.map((v) => (i ? `<td>${esc(v)}</td>` : `<th>${esc(v)}</th>`)).join("")}</tr>`).join("")}</table></div>`;
    }
    if (e.type === "chart") return `<div class="oxs-el oxs-chart"${id} style="${box}color:${t.fg}" data-chart="1"></div>`;
    return "";
  };
  // a slide into a host element, scaled to its width
  OXS.render = function (host, slide, deck, opt) {
    opt = opt || {};
    const t = OXS.theme(deck), w = opt.width || host.clientWidth || OXS.W, k = w / OXS.W;
    host.classList.add("oxs-host");
    host.style.height = OXS.H * k + "px";
    if (opt.width) host.style.width = opt.width + "px";
    const bg = slide.bg && /^#/.test(slide.bg) ? slide.bg : t.bg;
    host.innerHTML = `<div class="oxs-slide ${opt.cls || ""}" style="background:${bg};transform:scale(${k});--accent:${t.accent};--fg:${t.fg};--oxc-surface:${bg}">${(slide.els || []).map((e) => OXS.elHTML(e, t, opt)).join("")}</div>`;
    const els = slide.els || [];
    host.querySelectorAll("[data-chart]").forEach((n, i) => {
      const e = els.filter((x) => x.type === "chart")[i];
      if (!e || !window.OXC) return;
      const c = e.chart || {};
      OXC.draw(n, { type: c.type, title: c.title, cats: c.cats || [], series: (c.series || []).map((s) => (Array.isArray(s) ? { name: s[0], values: s[1] } : s)), stacked: c.stacked }, { w: e.w, h: e.h });
    });
    return host.firstElementChild;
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
