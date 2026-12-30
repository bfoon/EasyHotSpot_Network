/* Sets the newspaper: sheets of real size with a masthead, the story of the day, columns, and the side column.
   window.Press: build(data, setup) → sheets · print() · pdf() · desk(). press.css holds the six designs; apps/buddy/press.py
   draws the file from what ops() reads off the finished pages. */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])), up = (s) => s.charAt(0).toUpperCase() + s.slice(1), MM = 96 / 25.4, SIZE = { a4: [210, 297], a3: [297, 420], letter: [215.9, 279.4] };
  const el = (h) => { const t = document.createElement("template"); t.innerHTML = h.trim(); return t.content.firstChild; }, link = (u, h) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer nofollow">${h}</a>`;
  let D, S, box, sheets = [], face = "", built = "";
  const qr = (rows, u) => { if (!S.codes || !rows || !rows.length) return ""; const n = rows.length; let d = ""; rows.forEach((r, y) => { for (const m of r.matchAll(/1+/g)) d += `M${m.index} ${y}h${m[0].length}v1h-${m[0].length}z`; }); return `<svg class="qr" viewBox="0 0 ${n} ${n}" shape-rendering="crispEdges" data-u="${esc(u)}" role="img" aria-label="Code to scan"><path fill="currentColor" d="${d}"/></svg>`; };
  const pic = (r) => r.pic ? `<img class="pic" src="/buddy/paper/${D.id}/${esc(r.pic)}" alt="" data-n="${parseInt(r.pic, 10)}">` : "", by = (r) => `<p class="by">${esc(r.source)}${r.at ? ", " + esc(r.at) : ""}</p>`;
  const story = (r, big) => el(`<div class="st${big ? " big" : ""}">${pic(r)}<h3>${link(r.link, esc(r.title))}</h3>${r.say ? `<p>${esc(r.say)}</p>` : ""}${by(r)}</div>`);
  const notice = (i, g, n) => el(g.kind === "box" ? `<div class="nt box"><h4>${esc(i.title)}</h4><p>${esc(i.say)}</p></div>` : `<div class="nt"><div class="nrow"><div><h4><span class="no">${n}.</span> ${link(i.link, esc(i.title))}</h4>${i.say ? `<p>${esc(i.say)}</p>` : ""}<p>${esc(i.source)}${i.place ? ", " + esc(i.place) : ""}</p>${i.last ? `<p class="due">Last day ${esc(i.last)}</p>` : ""}</div>${qr(i.qr, i.link)}</div></div>`);

  // ------------------------------------------------------------ one sheet
  function sheet(first) {
    const n = sheets.length + 1, s = el(`<section class="sheet${S.white ? " white" : ""}" data-style="${S.style}" lang="${esc(D.lang || "en")}"></section>`); box.append(s); sheets.push(s);
    if (S.style === "wire") for (const k of ["l", "r"]) s.append(el(`<div class="holes ${k}">${"<i></i>".repeat(Math.round(s.offsetHeight / MM / 12.7))}</div>`));
    if (first) s.append(el(`<div class="mast"><div class="ear l">No. ${D.no}<br>${esc(D.time)}</div><h1>${esc(D.title)}</h1><div class="ear r">Printed for<br>${esc(D.for)}</div></div>`), el(`<div class="dline"><span>${esc(D.business)}</span><span>${esc(D.date)}</span><span>${D.country ? esc(D.country) + " and the world" : "Page 1"}</span></div>`));
    else s.append(el(`<div class="run"><b>${esc(D.title)}</b><span>${esc(D.day)}</span><span>Page ${n}</span></div>`));
    const b = el('<div class="pbody"><div class="main"></div></div>'); s.append(b, el(`<div class="foot"><span></span><span>${n}</span></div>`)); if (first) shrink(s.querySelector(".mast h1")); return { s, body: b, main: b.firstChild };
  }
  function shrink(h) { const max = h.parentNode.clientWidth * (["street", "market"].includes(S.style) ? .72 : S.style === "broadsheet" ? .7 : .96); let f = parseFloat(getComputedStyle(h).fontSize); for (let i = 0; i < 40 && h.scrollWidth > max && f > 18; i++) h.style.fontSize = (f *= .95) + "px"; }
  const over = (c) => c.scrollWidth > c.clientWidth + 2 || [...c.children].some((x) => x.getClientRects().length > 1);

  /* fills a set of columns as high as `room` allows → [what is left over, how high it became] */
  function pour(cols, items, room) {
    cols.style.height = room + "px"; let i = 0; for (; i < items.length; i++) { cols.append(items[i]); if (over(cols)) { cols.removeChild(items[i]); break; } }
    const left = items.slice(i); if (!left.length) { cols.style.columnFill = "balance"; cols.style.height = "auto"; if (cols.offsetHeight > room + 1 || over(cols)) { cols.style.columnFill = "auto"; cols.style.height = room + "px"; } } return left;
  }
  // ------------------------------------------------------------ the whole paper
  function build(d, s) {
    D = d; S = s; const key = JSON.stringify([D.id, D.side, D.title, S]); if (key === built && box && box.isConnected) return sheets; built = key;
    if (!box) { box = document.createElement("div"); box.id = "npPress"; box.setAttribute("aria-hidden", "true"); document.body.append(box); } box.innerHTML = ""; sheets = []; const [w, h] = SIZE[S.size]; box.style.setProperty("--pw", w + "mm"); box.style.setProperty("--ph", h + "mm");
    let st = document.getElementById("npPage"); if (!st) { st = document.createElement("style"); st.id = "npPage"; document.head.append(st); } st.textContent = `@page{size:${w}mm ${h}mm;margin:0}`;
    const pages = D.pages.map((g) => ({ ...g, stories: [...g.stories] })), top = pages[0] && pages[0].stories.length ? pages[0].stories.shift() : null, per = S.style === "glossy" || S.style === "gazette" ? 2 : S.style === "market" || S.style === "wire" ? 2 : 3, wide = S.size === "a3" ? 1.5 : 1;
    // beside the news
    let beside = []; for (const g of D.side) { if (!g.items.length && !g.note) continue; const items = g.items.filter((i) => !i.over); let n = 0; const its = items.map((i) => notice(i, g, ++n)); if (!its.length) its.push(el(`<div class="nt box"><p>${esc(g.note || "Nothing open at this moment.")}</p></div>`)); beside.push({ head: el(`<div class="blk">${esc(g.title)}</div>`), items: its }); }
    if (face && beside.length) beside.push({ head: null, items: [el(`<figure class="face"><img src="${face}" alt="" data-png="0"><figcaption>Our reporter, ${esc(D.by)}</figcaption></figure>`)], last: true });
    const refs = []; if (S.style === "glossy") cover(top, pages, refs);
    let p = null, room = 0;
    const page = () => {
      const first = !p && S.style !== "glossy"; p = sheet(first);
      if (first) { if (D.lead) p.body.before(el(`<p class="leadp">${esc(D.lead)}</p>`)); if (top) p.body.before(lead(top)); }
      if (beside.length) side(p); room = p.main.clientHeight; p.main.style.setProperty("--n", Math.max(1, Math.round((p.side ? (S.style === "gazette" ? 1 : S.style === "wire" || S.style === "market" || S.style === "glossy" ? (S.style === "glossy" ? 1 : 2) : 2) : per) * wide)));
    };
    function side(p) {
      const a = el('<div class="side"></div>'); p.body.append(a); const full = () => a.scrollHeight > a.clientHeight + 1;
      while (beside.length) { const g = beside[0]; let put = 0; if (g.head) { a.append(g.head); if (full()) { g.head.remove(); break; } } while (g.items.length) { a.append(g.items[0]); if (full()) { g.items[0].remove(); break; } g.items.shift(); put++; } if (g.items.length) { if (!put && g.head) g.head.remove(); else if (put) g.head = g.head && el(`<div class="blk">${g.head.innerHTML.replace(/, continued$/, "")}, continued</div>`); if (g.last) beside.shift(); break; } beside.shift(); }
      if (!a.children.length) a.remove(); else p.side = a;
    }
    const used = () => [...p.main.children].reduce((y, c) => Math.max(y, c.offsetTop + c.offsetHeight), p.main.offsetTop) - p.main.offsetTop + (p.main.children.length ? 3.5 * MM : 0);
    page(); let part = ""; pages.forEach((g, gi) => {
      if (!g.stories.length) return; let items = g.stories.map((r, i) => story(r, i === 0)), go = false;
      for (let guard = 0; items.length && guard < 30; guard++) {
        let free = room - used(); if (free < 44 * MM) { page(); free = room; }
        const at = p.main.children.length; if (g.part && g.part !== part && !go) p.main.append(el(`<div class="part"><span>${g.part === "home" ? "At home" : "Around the world"}</span><small>${g.part === "home" ? esc(D.country) : "International news"}</small></div>`));
        p.main.append(el(`<h2 class="sec">${esc(up(g.topic))}${go ? ", continued" : ""}</h2>`)); const cols = el('<div class="cols"></div>'); p.main.append(cols); const y = cols.offsetTop - p.main.offsetTop, was = items.length; items = pour(cols, items, room - y - 1);
        if (items.length === was) { while (p.main.children.length > at) p.main.lastChild.remove(); if (at === 0) { cols.style.height = "auto"; items.shift(); } page(); continue; } if (g.part) part = g.part; if (refs[gi] === undefined) refs[gi] = sheets.length; go = true; if (items.length) page();
      }
    });
    while (beside.length && sheets.length < 20) {                                                    // more notices than news
      const g = beside.shift(); if (g.last || !g.items.length) continue; let items = g.items, free = room - used(); if (free < 44 * MM) { page(); }
      if (p.side && p.side.contains(items[0])) continue; for (let guard = 0; items.length && guard < 10; guard++) { p.main.append(g.head && !g.head.isConnected ? g.head : el(`<div class="blk">${g.head ? g.head.innerHTML : ""}</div>`)); const cols = el('<div class="cols"></div>'); p.main.append(cols); const was = items.length; items = pour(cols, items, room - (cols.offsetTop - p.main.offsetTop) - 1); if (items.length) page(); if (items.length === was && !cols.children.length) { cols.remove(); break; } }
    }
    const end = room - used(); if (S.puzzle && end > 92 * MM) { const z = puzzle(p.main.clientWidth); if (z) p.main.append(z); }
    sheets[sheets.length - 1].querySelector(".foot span").textContent = `Headlines and extracts belong to the papers named under them.${D.note ? " " + D.note : ""}`; document.querySelectorAll("#npPress [data-ref]").forEach((x) => { const n = refs[+x.dataset.ref]; if (n) x.textContent = `Page ${n}`; }); return sheets;
  }
  function lead(r) { const t = r.say || "", c = t && /^[A-Za-zÀ-ž]/.test(t) ? `<span class="cap">${esc(t[0])}</span>${esc(t.slice(1))}` : esc(t); return el(`<div class="top${r.pic ? "" : " bare"}${r.title.length > 90 ? " long" : ""}"><h2>${link(r.link, esc(r.title))}</h2>${pic(r)}<div>${t ? `<p class="say">${c}</p>` : ""}${by(r)}${r.qr && r.qr.length && S.codes ? `<div class="scan">${qr(r.qr, r.link)}<span>Scan it to read the whole story</span></div>` : ""}</div></div>`); }
  function cover(top, pages, refs) {
    const s = el(`<section class="sheet cover${top && top.pic ? "" : " bare"}" data-style="glossy" lang="${esc(D.lang || "en")}">${top && top.pic ? `<img class="cpic colour" src="/buddy/paper/${D.id}/${esc(top.pic)}" alt="" data-n="${parseInt(top.pic, 10)}">` : ""}<div class="cmast"><span class="cdate">${esc(D.date)}</span><span class="cdate">No. ${D.no}</span></div><div class="cname"><i>${esc(D.title)}</i></div><div class="cin">${top ? `<h2>${link(top.link, esc(top.title))}</h2><p class="ck">${esc(top.source)}</p>` : ""}<div class="clines">${pages.map((g, i) => [g, i]).filter(([g]) => g.stories.length).slice(0, 3).map(([g, i]) => `<p><b>${esc(up(g.topic))}</b>${esc(g.stories[0].title.length > 95 ? g.stories[0].title.slice(0, 92).replace(/\s\S*$/, "") + "…" : g.stories[0].title)} <span data-ref="${i}"></span></p>`).join("")}</div></div></section>`);
    box.append(s); sheets.push(s); const n = s.querySelector(".cname"); let f = parseFloat(getComputedStyle(n).fontSize); while (n.firstChild.offsetWidth > n.clientWidth - 12 * MM && f > 20) n.style.fontSize = (f *= .95) + "px"; const c = s.querySelector(".cin"), h = c.querySelector("h2"); if (h) for (let i = 0; i < 24 && c.offsetTop + c.offsetHeight > s.clientHeight - 9 * MM; i++) h.style.fontSize = parseFloat(getComputedStyle(h).fontSize) * .95 + "px";
  }
  // a word search from what the paper is about; the same paper has the same puzzle
  function puzzle() {
    let seed = 7; for (const c of D.id) seed = seed * 31 + c.charCodeAt(0) >>> 0; const rnd = (n) => { seed = seed * 1664525 + 1013904223 >>> 0; return Math.floor(seed / 4294967296 * n); }, STOP = /^(THE|AND|FOR|WITH|FROM|THIS|THAT|WILL|HAVE|OVER|AFTER|INTO|THEIR|THEY|SAYS|SAID|WHAT|WHEN|MORE|THAN|ABOUT|WERE|BEEN|YOUR|WOULD|COULD|SHOULD|WHERE|WHICH|THERE|BEFORE|WHILE|AGAINST)$/, W = 15, H = 12;
    const all = [...new Set([...D.pages.map((g) => g.topic), ...D.pages.flatMap((g) => g.stories.map((r) => r.title))].join(" ").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().match(/[A-Z]{4,11}/g) || [])].filter((w) => !STOP.test(w)); if (all.length < 8) return null;
    const g = Array(W * H).fill(""), got = []; for (let t = 0; t < 400 && got.length < 12 && all.length; t++) { const w = all[rnd(Math.min(all.length, 60))], [dx, dy] = [[1, 0], [0, 1], [1, 1], [1, -1]][rnd(4)], x = rnd(W), y = rnd(H), ex = x + dx * (w.length - 1), ey = y + dy * (w.length - 1); if (got.includes(w) || got.some((q) => q.includes(w) || w.includes(q)) || ex >= W || ey >= H || ey < 0) continue; if ([...w].every((c, i) => { const v = g[(y + dy * i) * W + x + dx * i]; return !v || v === c; })) { [...w].forEach((c, i) => { g[(y + dy * i) * W + x + dx * i] = c; }); got.push(w); } }
    if (got.length < 6) return null; return el(`<div class="puz"><h3>Find the words of the day</h3><div class="grid">${g.map((c) => `<i>${c || String.fromCharCode(65 + rnd(26))}</i>`).join("")}</div><ul>${got.map((w) => `<li>${w}</li>`).join("")}</ul></div>`);
  }

  // ------------------------------------------------------------ from the finished pages to a file
  const hex = (c) => { const m = c.match(/[\d.]+/g); return !m || m.length > 3 && +m[3] < .5 ? "" : "#" + m.slice(0, 3).map((v) => Math.round(+v).toString(16).padStart(2, "0")).join(""); };
  const FONT = (cs) => { const f = cs.fontFamily.split(",")[0].replace(/["']/g, ""), b = +cs.fontWeight >= 600, i = cs.fontStyle === "italic"; return { npblackletter: "blackletter", npheadline: "headline", npposter: "poster", npdisplay: "display", npblack: "sans-black", nptext: i ? "text-italic" : b ? "text-bold" : "text", npsans: b ? "sans-bold" : "sans", nptype: b ? "typewriter-bold" : "typewriter" }[f] || "text"; };
  const mc = document.createElement("canvas").getContext("2d"), asc = {}; const rise = (cs) => { const k = cs.fontFamily + cs.fontWeight + cs.fontStyle; if (!asc[k]) { mc.font = `${cs.fontStyle} ${cs.fontWeight} 100px ${cs.fontFamily}`; const m = mc.measureText("x"); asc[k] = [m.fontBoundingBoxAscent / (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent), mc.measureText("-").width / 100]; } return asc[k]; };
  function ops(s) {
    const o = s.getBoundingClientRect(), out = [], R = (v) => Math.round(v * 100) / 100, rng = document.createRange(); const area = (x, y, w, h, c, r) => { if (c && w > 0 && h > 0) out.push(["r", R(x), R(y), R(w), R(h), R(r || 0), c]); };
    const line = (x, y, w, h, c, st) => { if (st === "double") { const t = Math.max(w, h) === w ? h / 3 : w / 3; if (w > h) { area(x, y, w, t, c); area(x, y + 2 * t, w, t, c); } else { area(x, y, t, h, c); area(x + 2 * t, y, t, h, c); } } else if (st === "dashed") { const L = Math.max(w, h); for (let q = 0; q < L; q += 6) w > h ? area(x + q, y, Math.min(3.4, L - q), h, c) : area(x, y + q, w, Math.min(3.4, L - q), c); } else if (st !== "none") area(x, y, w, h, c); };
    (function walk(n) {
      if (n.nodeType === 3) return words(n); if (n.nodeType !== 1) return; const cs = getComputedStyle(n); if (cs.display === "none") return;
      if (cs.display !== "contents") {
        const b = n.getBoundingClientRect(), x = b.left - o.left, y = b.top - o.top; if (n !== s) area(x, y, b.width, b.height, hex(cs.backgroundColor), cs.borderRadius.includes("%") ? b.width / 2 : parseFloat(cs.borderRadius));
        if (n.tagName === "IMG") { if (n.dataset.png) out.push(["p", R(x), R(y), R(b.width), R(b.height), 0]); else out.push(["i", R(x), R(y), R(b.width), R(b.height), +n.dataset.n, n.classList.contains("gray") ? 1 : 0]); }
        else if (n.tagName === "svg") { out.push(["q", R(x), R(y), R(b.width), R(b.height), n.dataset.u, hex(cs.color)], ["a", R(x), R(y), R(b.width), R(b.height), n.dataset.u]); return; }
        const bw = [cs.borderTopWidth, cs.borderRightWidth, cs.borderBottomWidth, cs.borderLeftWidth].map(parseFloat); if (bw[0]) line(x, y, b.width, bw[0], hex(cs.borderTopColor), cs.borderTopStyle); if (bw[2]) line(x, y + b.height - bw[2], b.width, bw[2], hex(cs.borderBottomColor), cs.borderBottomStyle); if (bw[1]) line(x + b.width - bw[1], y, bw[1], b.height, hex(cs.borderRightColor), cs.borderRightStyle); if (bw[3]) line(x, y, bw[3], b.height, hex(cs.borderLeftColor), cs.borderLeftStyle);
        if (n.classList.contains("cols") && parseFloat(cs.columnRuleWidth) && cs.columnRuleStyle !== "none") { const k = +cs.columnCount || 1, g = parseFloat(cs.columnGap), w = (b.width - g * (k - 1)) / k, rw = parseFloat(cs.columnRuleWidth), last = Math.max(...[...n.children].map((c) => c.getBoundingClientRect().left)) - b.left; for (let i = 1; i < k; i++) if (last > (w + g) * i - 4) line(x + (w + g) * i - g / 2 - rw / 2, y, rw, b.height, hex(cs.columnRuleColor), cs.columnRuleStyle); }
        if (n.tagName === "A") for (const q of n.getClientRects()) out.push(["a", R(q.left - o.left), R(q.top - o.top), R(q.width), R(q.height), n.getAttribute("href")]);
      }
      n.childNodes.forEach(walk);
    })(s);
    function words(t) {
      const cs = getComputedStyle(t.parentElement), fs = parseFloat(cs.fontSize), f = FONT(cs), c = hex(cs.color), [a, hy] = rise(cs), big = cs.textTransform === "uppercase", put = (r, w) => { const v = big ? w.toUpperCase() : w; out.push(["t", R(r.left - o.left), R(r.top - o.top + (r.bottom - r.top) * a), R(r.right - r.left), R(fs), f, c, v + " "]); };
      for (const m of t.data.matchAll(/\S+/g)) {
        rng.setStart(t, m.index); rng.setEnd(t, m.index + m[0].length); const rs = [...rng.getClientRects()].filter((r) => r.width > 0); if (!rs.length) continue; if (rs.length === 1 || Math.abs(rs[0].top - rs[rs.length - 1].top) < 2 && Math.abs(rs[0].left - rs[rs.length - 1].left) < fs * m[0].length) { put({ left: rs[0].left, top: rs[0].top, bottom: rs[0].bottom, right: rs[rs.length - 1].right }, m[0]); continue; }
        let g = null; const cut = (more) => { if (!g) return; put(g, g.w); if (more && !/[-‐–—\/]$/.test(g.w)) put({ left: g.right, top: g.top, bottom: g.bottom, right: g.right + hy * fs }, "-"); }; for (let i = 0; i < m[0].length; i++) { rng.setStart(t, m.index + i); rng.setEnd(t, m.index + i + 1); const r = [...rng.getClientRects()].filter((q) => q.width > 0).pop(); if (!r) { if (g) g.w += m[0][i]; continue; } if (g && Math.abs(r.top - g.top) < 2 && r.left >= g.left) { g.w += m[0][i]; g.right = r.right; } else { cut(true); g = { left: r.left, top: r.top, bottom: r.bottom, right: r.right, w: m[0][i] }; } } cut(false);
      }
    }
    return { bg: hex(getComputedStyle(s).backgroundColor), ops: out };
  }
  const ready = async () => { await Promise.all(["npblackletter", "npheadline", "npposter", "npdisplay", "nptext", "700 1em nptext", "italic 1em nptext", "npsans", "700 1em npsans", "npblack", "nptype", "700 1em nptype"].map((f) => document.fonts.load(f.includes("1em") ? f : `1em ${f}`).catch(() => 0))); };
  const pics = () => Promise.all([...box.querySelectorAll("img")].map((i) => (i.decode ? i.decode().catch(() => 0) : 0)));
  async function set(d, s) { await ready(); const out = build(d, s); await pics(); return out; }
  async function print(d, s) { await set(d, s); document.body.classList.add("np-on"); await new Promise((r) => setTimeout(r, 60)); window.print(); }
  addEventListener("beforeprint", () => { if (box && box.children.length) document.body.classList.add("np-on"); }); addEventListener("afterprint", () => document.body.classList.remove("np-on"));
  async function pdf(d, s, csrf) {
    await set(d, s); const r = await fetch(`/buddy/paper/${d.id}/paper.pdf`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf }, body: JSON.stringify({ size: s.size, pages: sheets.map(ops), pics: face ? [face] : [] }) });
    if (!r.ok) { const e = new Error((await r.json().catch(() => ({}))).error || String(r.status)); e.letters = e.message === "letters"; throw e; } const u = URL.createObjectURL(await r.blob()), a = document.createElement("a"), m = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/); a.href = u; a.download = m ? m[1] : "newspaper.pdf"; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 30000); return u;
  }

  // ------------------------------------------------------------ the desk
  async function desk(d, s, on) {
    let k = 0, near = false, zoom = 1; const t = el(`<div class="desk" role="dialog" aria-label="The newspaper"><div class="dbar"><div class="dpick">${on.designs.map(([v, n]) => `<button type="button" data-st="${v}">${esc(n)}</button>`).join("")}</div><button type="button" class="go" data-d="pdf"><i class="bi bi-file-earmark-pdf"></i> PDF</button><button type="button" class="go" data-d="print"><i class="bi bi-printer"></i> Print</button><button type="button" data-d="near" title="Closer" aria-label="Closer"><i class="bi bi-zoom-in"></i></button><button type="button" class="x" data-d="x"><i class="bi bi-x-lg"></i> <span class="lbl">Close</span></button></div><div class="dtable"><div class="book"></div><button type="button" class="dnav l" aria-label="Page back"><i class="bi bi-chevron-left"></i></button><button type="button" class="dnav r" aria-label="Next page"><i class="bi bi-chevron-right"></i></button></div><div class="dhint" aria-live="polite"></div></div>`), T = t.querySelector(".dtable"), bk = t.querySelector(".book"), hint = t.querySelector(".dhint"); document.body.append(t); const was = document.documentElement.style.overflow; document.documentElement.style.overflow = "hidden"; let N = 0, W = 0, H = 0, one = false;
    async function lay() { t.querySelectorAll("[data-st]").forEach((b) => b.classList.toggle("on", b.dataset.st === s.style)); hint.textContent = "Setting the pages…"; await set(d, s); const L = sheets; N = L.length; W = L[0].offsetWidth; H = L[0].offsetHeight; bk.innerHTML = ""; bk.style.cssText = `width:${2 * W}px;height:${H}px;--pw:${W}px;--ph:${H}px`; for (let i = 0; i < N; i += 2) { const f = el(`<div class="leaf" style="left:${W}px;width:${W}px;height:${H}px"><div class="face-f"></div><div class="face-b"></div></div>`); f.firstChild.append(L[i].cloneNode(true)); if (L[i + 1]) f.lastChild.append(L[i + 1].cloneNode(true)); else f.lastChild.style.background = getComputedStyle(L[i]).backgroundColor; bk.append(f); } k = Math.min(k, N - 1); place(); }
    function place() {
      const w = T.clientWidth, h = T.clientHeight; one = w < h * 1.15 || N === 1; const z = near ? Math.max(1, (w - 24) / (one ? W : 2 * W)) : Math.min((w - 24) / (one ? W : 2 * W), (h - 20) / H); T.classList.toggle("near", near); if (!one && k % 2 === 0 && k) k--;       // a spread is named after its left page
      const turned = Math.ceil(k / 2), open = one ? (k % 2 ? .5 : -.5) : k === 0 ? -.5 : k >= N - 1 && N % 2 === 0 ? .5 : 0; bk.style.left = near ? "0" : "50%"; bk.style.top = near ? "0" : "50%"; bk.style.transformOrigin = near ? "0 0" : "50% 50%"; bk.style.transform = near ? `translate(${(w - 2 * W * z) / 2 + open * W * z + (one ? 0 : 0)}px, 10px) scale(${z})` : `translate(-50%, -50%) scale(${z}) translateX(${open * W}px)`;
      [...bk.children].forEach((f, i) => { const back = i < turned; f.style.transform = `rotateY(${back ? -180 : 0}deg)`; const zi = back ? i + 1 : 100 - i; clearTimeout(f._t); if (f._z === undefined) f.style.zIndex = zi; else f._t = setTimeout(() => { f.style.zIndex = zi; }, 420); f._z = zi; }); const a = one || k === 0 ? k + 1 : k + 1, b = !one && k && k + 1 < N ? k + 2 : 0; hint.textContent = `${b ? `Pages ${a} and ${b}` : `Page ${a}`} of ${N}`;
    }
    const go = (n) => { const q = one ? k + n : k === 0 && n > 0 ? 1 : k + 2 * n; k = Math.max(0, Math.min(N - 1, q)); if (near) T.scrollTo({ top: 0 }); place(); }, shut = () => { t.remove(); document.documentElement.style.overflow = was; removeEventListener("keydown", key, true); removeEventListener("resize", place); if (on.close) on.close(s); };
    const key = (e) => { if (document.querySelector(".modal.show")) return; if (e.key === "Escape") shut(); else if (e.key === "ArrowRight" || e.key === "PageDown") go(1); else if (e.key === "ArrowLeft" || e.key === "PageUp") go(-1); else return; e.preventDefault(); }; addEventListener("keydown", key, true); addEventListener("resize", place); t.querySelector(".dnav.l").onclick = () => go(-1); t.querySelector(".dnav.r").onclick = () => go(1);
    let sx = null; T.addEventListener("pointerdown", (e) => { sx = e.clientX; }); T.addEventListener("pointerup", (e) => { if (sx == null || near) return; const dx = e.clientX - sx; sx = null; if (Math.abs(dx) > 50) go(dx < 0 ? 1 : -1); });
    t.querySelector(".dbar").onclick = async (e) => { const b = e.target.closest("button"); if (!b) return; if (b.dataset.st) { s = { ...s, style: b.dataset.st }; on.style(s.style); await lay(); } else if (b.dataset.d === "x") shut(); else if (b.dataset.d === "near") { near = !near; b.classList.toggle("on", near); place(); } else on[b.dataset.d](b); }; await lay(); t.querySelector(".dnav.r").focus({ preventScroll: true }); return { lay, shut };
  }
  window.Press = { set, print, pdf, desk, face: (u) => { face = u; built = ""; }, get sheets() { return sheets; } };
})();
