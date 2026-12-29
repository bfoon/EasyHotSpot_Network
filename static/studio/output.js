/* EasyOffice Studio — what leaves the editor: pictures, PDF (with cutting marks, or many cards on a sheet), a zip of
   pictures, and films. All of it is made here in the browser from the same drawing. */
(function () {
  "use strict";
  const STU = window.STU, enc = new TextEncoder();
  const bytes = (canvas, type, q) => new Promise((ok, no) => canvas.toBlob((b) => (b ? b.arrayBuffer().then((x) => ok(new Uint8Array(x))) : no(new Error("This picture is too large for the browser. Choose a smaller size."))), type, q));
  STU.bytes = bytes;
  STU.dpiScale = (d, dpi) => (d.unit === "mm" ? dpi / 254 : 1);              // a unit is a tenth of a millimetre

  // ───────────────────────── zip (pictures are packed already: stored as they are) ─────────────────────────
  let table = null;
  const crc = (a) => { if (!table) { table = new Uint32Array(256); for (let i = 0; i < 256; i++) { let c = i; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; table[i] = c; } } let c = -1; for (let i = 0; i < a.length; i++) c = table[(c ^ a[i]) & 255] ^ (c >>> 8); return (c ^ -1) >>> 0; };
  STU.zip = function (files) {
    const out = [], dir = []; let at = 0;
    for (const { name, data } of files) {
      const n = enc.encode(name), h = new DataView(new ArrayBuffer(30)), c = crc(data);
      [[0, 0x04034b50, 4], [4, 20, 2], [6, 0x800, 2], [12, 0x5a21, 2], [14, c, 4], [18, data.length, 4], [22, data.length, 4], [26, n.length, 2]].forEach(([o, v, s]) => (s === 4 ? h.setUint32(o, v, true) : h.setUint16(o, v, true)));
      const e = new DataView(new ArrayBuffer(46)); [[0, 0x02014b50, 4], [4, 20, 2], [6, 20, 2], [8, 0x800, 2], [14, 0x5a21, 2], [16, c, 4], [20, data.length, 4], [24, data.length, 4], [28, n.length, 2], [42, at, 4]].forEach(([o, v, s]) => (s === 4 ? e.setUint32(o, v, true) : e.setUint16(o, v, true)));
      out.push(new Uint8Array(h.buffer), n, data); dir.push(new Uint8Array(e.buffer), n); at += 30 + n.length + data.length;
    }
    const size = dir.reduce((a, x) => a + x.length, 0), z = new DataView(new ArrayBuffer(22)); [[0, 0x06054b50, 4], [8, files.length, 2], [10, files.length, 2], [12, size, 4], [16, at, 4]].forEach(([o, v, s]) => (s === 4 ? z.setUint32(o, v, true) : z.setUint16(o, v, true)));
    return new Blob([...out, ...dir, new Uint8Array(z.buffer)], { type: "application/zip" });
  };

  // ───────────────────────── PDF ─────────────────────────
  /* images: [{data (JPEG), w, h}], pages: [{w, h (points), put: [{i, x, y, w, h}], marks: [[x1, y1, x2, y2]]}] — y from the top */
  STU.pdf = function (images, pages, title) {
    const parts = [], at = []; let len = 0; const put = (x) => { const b = typeof x === "string" ? enc.encode(x) : x; parts.push(b); len += b.length; }, obj = (n, head, stream) => { at[n] = len; put(`${n} 0 obj\n${head}\n`); if (stream) { put("stream\n"); put(stream); put("\nendstream\n"); } put("endobj\n"); };
    const f = (v) => (+v).toFixed(3), I0 = 4, P0 = I0 + images.length, hexs = (t) => "<FEFF" + [...String(t || "")].map((c) => [...Array(c.length)].map((_x, i) => c.charCodeAt(i).toString(16).padStart(4, "0")).join("")).join("") + ">";
    put("%PDF-1.5\n%\u00e2\u00e3\n"); obj(1, "<</Type/Catalog/Pages 2 0 R>>"); obj(2, `<</Type/Pages/Count ${pages.length}/Kids[${pages.map((_p, i) => `${P0 + i * 2} 0 R`).join(" ")}]>>`); obj(3, `<</Title ${hexs(title)}/Producer ${hexs("EasyHotSpot Studio")}>>`);
    images.forEach((m, i) => obj(I0 + i, `<</Type/XObject/Subtype/Image/Width ${m.w}/Height ${m.h}/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length ${m.data.length}>>`, m.data));
    pages.forEach((p, i) => { const used = [...new Set(p.put.map((x) => x.i))], c = enc.encode(p.put.map((x) => `q ${f(x.w)} 0 0 ${f(x.h)} ${f(x.x)} ${f(p.h - x.y - x.h)} cm /I${x.i} Do Q`).join("\n") + "\n0.25 w\n" + (p.marks || []).map(([a, b, d, e]) => `${f(a)} ${f(p.h - b)} m ${f(d)} ${f(p.h - e)} l S`).join("\n")); obj(P0 + i * 2, `<</Type/Page/Parent 2 0 R/MediaBox[0 0 ${f(p.w)} ${f(p.h)}]${p.trim ? `/TrimBox[${p.trim.map(f).join(" ")}]` : ""}/Resources<</XObject<<${used.map((u) => `/I${u} ${I0 + u} 0 R`).join("")}>>>>/Contents ${P0 + i * 2 + 1} 0 R>>`); obj(P0 + i * 2 + 1, `<</Length ${c.length}>>`, c); });
    const n = P0 + pages.length * 2, x0 = len; put(`xref\n0 ${n}\n0000000000 65535 f \n` + Array.from({ length: n - 1 }, (_x, i) => String(at[i + 1]).padStart(10, "0") + " 00000 n \n").join("") + `trailer\n<</Size ${n}/Root 1 0 R/Info 3 0 R>>\nstartxref\n${x0}\n%%EOF`);
    return new Blob(parts, { type: "application/pdf" });
  };
  const PT = 72 / 254, pt = (d, v) => (d.unit === "mm" ? v * PT : v * 0.75);
  const marksAt = (x, y, w, h, off, len) => [[x - off - len, y, x - off, y], [x, y - off - len, x, y - off], [x + w + off, y, x + w + off + len, y], [x + w, y - off - len, x + w, y - off], [x - off - len, y + h, x - off, y + h], [x, y + h + off, x, y + h + off + len], [x + w + off, y + h, x + w + off + len, y + h], [x + w, y + h + off, x + w, y + h + off + len]];
  async function shots(d, list, scale, tell) {        // list: [{page, row}] → JPEGs
    const css = await STU.fontCSS(d), out = [];
    for (let i = 0; i < list.length; i++) { const c = await STU.canvas(d, list[i].page, scale, { css, row: list[i].row, paper: "#ffffff" }); out.push({ data: await bytes(c, "image/jpeg", 0.93), w: c.width, h: c.height }); c.width = 0; if (tell) tell((i + 1) / list.length); }
    return out;
  }
  const scaleFor = (d, dpi) => { const s = d.unit === "mm" ? dpi / 254 : dpi / 96; return Math.min(s, 8000 / Math.max(d.w, d.h), Math.sqrt(60e6 / (d.w * d.h))); };
  STU.toPDF = async function (d, list, o, tell) {
    const im = await shots(d, list, scaleFor(d, o.dpi || 200), tell), w = pt(d, d.w), h = pt(d, d.h), e = o.marks ? 24 : 0;
    return STU.pdf(im, im.map((_m, i) => ({ w: w + 2 * e, h: h + 2 * e, put: [{ i, x: e, y: e, w, h }], marks: e ? marksAt(e, e, w, h, 5, 14) : [], trim: e ? [e, e, e + w, e + h] : null })), o.title);
  };
  /* many cards on a sheet: how many fit, turned if more fit that way. o: paper [w, h] in tenths of a mm, gap, margin, marks, backs */
  STU.sheet = function (d, o) {
    const [W, H] = o.paper, k = d.unit === "mm" ? 1 : 2.6458, cw = d.w * k, ch = d.h * k, m = o.margin, g = o.gap, count = (pw, ph) => [Math.floor((pw - 2 * m + g) / (cw + g)), Math.floor((ph - 2 * m + g) / (ch + g))];
    const a = count(W, H), b = count(H, W), turn = b[0] * b[1] > a[0] * a[1], [nx, ny] = turn ? b : a; return { nx, ny, n: Math.max(0, nx) * Math.max(0, ny), w: turn ? H : W, h: turn ? W : H, cw, ch };
  };
  STU.toSheets = async function (d, list, o, tell) {
    const s = STU.sheet(d, o); if (!s.n) throw new Error("This design is larger than the paper."); const uniq = [], index = new Map(), key = (x) => x.page.id + "|" + JSON.stringify(x.row || 0);
    const idx = list.map((x) => { const k = key(x); if (!index.has(k)) { index.set(k, uniq.length); uniq.push(x); } return index.get(k); }), im = await shots(d, uniq, scaleFor(d, o.dpi || 250), tell);
    const ox = (s.w - s.nx * s.cw - (s.nx - 1) * o.gap) / 2, oy = (s.h - s.ny * s.ch - (s.ny - 1) * o.gap) / 2, pages = [];
    for (let i = 0; i < idx.length; i += s.n) { const put = [], marks = []; idx.slice(i, i + s.n).forEach((ii, j) => { const col = j % s.nx, cc = o.mirror && o.mirror(pages.length) ? s.nx - 1 - col : col, x = (ox + cc * (s.cw + o.gap)) * PT, y = (oy + Math.floor(j / s.nx) * (s.ch + o.gap)) * PT; put.push({ i: ii, x, y, w: s.cw * PT, h: s.ch * PT }); if (o.marks) marks.push(...marksAt(x, y, s.cw * PT, s.ch * PT, 1, Math.max(3, Math.min(8, o.gap * PT / 2 || 5)))); }); pages.push({ w: s.w * PT, h: s.h * PT, put, marks }); }
    return STU.pdf(im, pages, o.title);
  };

  // ───────────────────────── moving pictures ─────────────────────────
  STU.MOVES = { fade: "Fade", rise: "Rise", drop: "Drop", left: "From the left", right: "From the right", pop: "Pop", zoom: "Zoom", spin: "Spin", wipe: "Wipe", float: "Float", pulse: "Pulse", swing: "Swing" };
  const ease = (t) => 1 - (1 - t) ** 3, back = (t) => 1 + 2.7 * (t - 1) ** 3 + 1.7 * (t - 1) ** 2;
  /* a page in layers: what does not move together, what moves alone */
  STU.layers = async function (d, page, scale) {
    const css = await STU.fontCSS({ pages: [page] }), out = []; let still = null;
    const bg = await STU.canvas(d, page, scale, { css, only: [] }); out.push({ c: bg });
    for (const e of page.els) { if (e.hide) continue; if (e.an) { out.push({ e, ids: [e.id] }); still = null; } else if (still) still.ids.push(e.id); else out.push((still = { ids: [e.id] })); }
    for (const l of out) if (!l.c) l.c = await STU.canvas(d, page, scale, { css, bg: false, only: l.ids });
    return out;
  };
  STU.frame = function (g, d, layers, t, k) {         // draw time t (seconds) at k pixels per unit
    for (const l of layers) {
      const a = l.e && l.e.an; if (!a) { g.globalAlpha = 1; g.drawImage(l.c, 0, 0); continue; }
      const p = Math.max(0, Math.min(1, (t - (a.d || 0)) / 0.8)), q = ease(p), e = l.e, cx = (e.x + e.w / 2) * k, cy = (e.y + e.h / 2) * k, D = Math.min(d.w, d.h) * k * 0.14, T = Math.max(0, t - (a.d || 0));
      if (p <= 0) continue; g.save(); let al = q, dx = 0, dy = 0, s = 1, r = 0;
      if (a.k === "rise") dy = (1 - q) * D; else if (a.k === "drop") dy = -(1 - q) * D; else if (a.k === "left") dx = -(1 - q) * (cx + e.w * k); else if (a.k === "right") dx = (1 - q) * (d.w * k - cx + e.w * k); else if (a.k === "pop") { s = Math.max(0.01, back(p)); al = Math.min(1, p * 3); } else if (a.k === "zoom") s = 1.5 - 0.5 * q; else if (a.k === "spin") { r = -(1 - q) * Math.PI; s = 0.3 + 0.7 * q; } else if (a.k === "wipe") { al = 1; g.beginPath(); g.rect((e.x - e.w * 0.1) * k, (e.y - e.h) * k, e.w * k * 1.2 * q, e.h * 3 * k); g.clip(); } else if (a.k === "float") dy = Math.sin(T * 1.8) * D * 0.13; else if (a.k === "pulse") s = 1 + Math.sin(T * 3.2) * 0.045; else if (a.k === "swing") r = Math.sin(T * 2.2) * 0.06;
      g.globalAlpha = Math.max(0, Math.min(1, al)); g.translate(cx + dx, cy + dy); g.rotate(r); g.scale(s, s); g.translate(-cx, -cy); g.drawImage(l.c, 0, 0); g.restore();
    }
  };
  STU.filmType = () => (window.MediaRecorder ? ["video/mp4;codecs=avc1.42E01E", "video/mp4", "video/webm;codecs=vp9", "video/webm"].find((t) => MediaRecorder.isTypeSupported(t)) : "") || "";
  STU.film = async function (d, o, tell) {
    const type = STU.filmType(); if (!type) throw new Error("This browser cannot record films. Use Chrome, Edge or Firefox.");
    const k = Math.min(1, 1920 / Math.max(d.w, d.h)) * (d.unit === "mm" ? 0.7 : 1), c = document.createElement("canvas"); c.width = Math.round(d.w * k / 2) * 2; c.height = Math.round(d.h * k / 2) * 2; const g = c.getContext("2d"), all = [];
    for (const p of d.pages) all.push(await STU.layers(d, p, k));
    const rec = new MediaRecorder(c.captureStream(30), { mimeType: type, videoBitsPerSecond: 9e6 }), chunks = []; rec.ondataavailable = (e) => e.data.size && chunks.push(e.data); const done = new Promise((ok) => (rec.onstop = ok)), secs = d.pages.map((p) => p.sec || 5), total = secs.reduce((a, b) => a + b, 0);
    g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); STU.frame(g, d, all[0], 0, k); rec.start(500); const t0 = performance.now();
    await new Promise((ok) => { const step = () => { let t = (performance.now() - t0) / 1000; if (t >= total || (o && o.stop && o.stop())) return ok(); tell && tell(t / total); let i = 0; while (i < secs.length - 1 && t >= secs[i]) t -= secs[i++]; g.globalAlpha = 1; g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); STU.frame(g, d, all[i], t, k); requestAnimationFrame(step); }; step(); });
    rec.stop(); await done; return { blob: new Blob(chunks, { type: type.split(";")[0] }), ext: type.includes("mp4") ? "mp4" : "webm" };
  };
})();
