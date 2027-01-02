/* EasyOffice Docs: the document editor. A page you write on (contenteditable), styles, lists, to-do lists, tables,
   pictures, callouts, page breaks, header and footer, outline, find and replace, read aloud, mail merge. */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  const FID = B.file.id, RO = !B.can_edit;
  let REV = B.file.rev; window.EHSREV = (r) => { REV = r; };       // the desktop app sent what was written without the box
  const doc = Object.assign({ v: 1, html: "<p></p>", page: { size: "A4", orient: "portrait", margin: 20 }, header: "", footer: "", numbers: true }, B.content || {});
  doc.page = Object.assign({ size: "A4", orient: "portrait", margin: 20 }, doc.page || {});
  const body = $("#xdBody"), paper = $("#xdPaper"), scrollEl = $("#xdScroll"), side = $("#xdSide");
  const MM = 96 / 25.4;

  // ───────────────────────── safe HTML (the same list as the server) ─────────────────────────
  const TAGS = new Set("p h1 h2 h3 h4 blockquote pre code strong b em i u s sub sup span a br hr ul ol li table thead tbody tr th td img div mark".split(" "));
  const DROP = new Set("script style iframe object embed noscript template svg math head title form input button select textarea link meta".split(" "));
  const STY = { "text-align": /^(left|center|right|justify)$/, color: /^(#[0-9a-f]{3,8}|rgba?\([\d\s.,%]+\))$/i, "background-color": /^(#[0-9a-f]{3,8}|rgba?\([\d\s.,%]+\)|transparent)$/i,
    "font-size": /^\d{1,3}(\.\d{1,2})?(pt|px)$/, "margin-left": /^\d{1,3}(px|em)$/, "font-family": /^["']?[\w -]{1,60}["']?(\s*,\s*["']?[\w -]{1,60}["']?){0,6}$/i, "line-height": /^[1-3](\.\d{1,2})?$/, "font-weight": /^(bold|normal|[1-9]00)$/, "font-style": /^(italic|normal)$/, "letter-spacing": /^-?\d{1,2}(\.\d{1,2})?px$/, width: /^\d{1,3}%$/ };
  const CLS = { div: ["pb", "callout", "callout warn", "callout ok", "cover", "cover light"], p: ["lead", "small"], table: ["t-grid", "t-lines", "t-stripes", "t-band", "t-plain", "t-cols", "t-stats", "t-sign"] };
  function clean(html, fromOutside) {
    const d = new DOMParser().parseFromString(`<div>${html}</div>`, "text/html");
    const walk = (n) => {
      for (const k of Array.from(n.childNodes)) {
        if (k.nodeType === 8) { k.remove(); continue; }
        if (k.nodeType !== 1) continue;
        const t = k.tagName.toLowerCase();
        if (DROP.has(t)) { k.remove(); continue; }
        walk(k);
        if (!TAGS.has(t)) {
          if (t === "font") { const sp = d.createElement("span"); if (k.getAttribute("color")) sp.style.color = k.getAttribute("color"); sp.append(...k.childNodes); k.replaceWith(sp); continue; }
          const blockish = /^(section|article|header|footer|main|aside|nav|figure|figcaption|center|address|dl|dt|dd|h5|h6)$/.test(t);
          if (blockish && t !== "h5" && t !== "h6") { const p = d.createElement("div"); p.append(...k.childNodes); k.replaceWith(p); }
          else if (t === "h5" || t === "h6") { const p = d.createElement("h4"); p.append(...k.childNodes); k.replaceWith(p); }
          else k.replaceWith(...k.childNodes);
          continue;
        }
        for (const a of Array.from(k.attributes)) {
          const nm = a.name.toLowerCase(), v = a.value.trim();
          if (nm === "style") {
            const keep = [];
            for (const part of v.split(";")) { const i = part.indexOf(":"); if (i < 0) continue; const p = part.slice(0, i).trim().toLowerCase(), val = p === "font-family" ? part.slice(i + 1).trim() : part.slice(i + 1).trim().toLowerCase();
              if (STY[p] && STY[p].test(val) && !(fromOutside && (p === "font-size" || p === "font-family" || (p === "color" && /^(#000|#000000|rgb\(0, 0, 0\))$/.test(val))))) keep.push(p + ":" + val); }
            if (keep.length) k.setAttribute("style", keep.join(";")); else k.removeAttribute("style");
            continue;
          }
          const ok = { a: ["href"], img: ["src", "alt", "width"], td: ["colspan", "rowspan"], th: ["colspan", "rowspan"], li: ["data-checked"], ul: ["data-type"], ol: ["start"], div: ["class"], p: ["class"], table: ["class"], sup: ["data-note"] }[t] || [];
          if (!ok.includes(nm)) { k.removeAttribute(a.name); continue; }
          if (nm === "href" && !/^(https?:|mailto:|tel:|#|\/)/i.test(v)) k.removeAttribute("href");
          if (nm === "src" && !/^(\/api\/v1\/files\/files\/[0-9a-f-]{32,36}\/content\?inline=1|data:image\/(png|jpeg|gif|webp);base64,)/.test(v)) k.removeAttribute("src");
          if (nm === "class" && !(CLS[t] || []).includes(v)) k.removeAttribute("class");
        }
        if (t === "img" && !k.getAttribute("src")) k.remove();
        if (t === "span" && !k.attributes.length) k.replaceWith(...k.childNodes);
      }
    };
    walk(d.body.firstChild);
    return d.body.firstChild.innerHTML;
  }

  // ───────────────────────── page ─────────────────────────
  function applyPage() {
    const pg = doc.page, letter = pg.size === "letter", land = pg.orient === "landscape";
    const w = (letter ? 215.9 : 210) * MM, h = (letter ? 279.4 : 297) * MM;
    const W = land ? h : w, H = land ? w : h, m = (+pg.margin || 20) * MM;
    paper.style.width = W + "px"; paper.style.minHeight = H + "px"; paper.style.padding = `${m}px`;
    body.style.minHeight = H - 2 * m + "px";
    paper.dataset.pageh = H; paper.dataset.margin = m;
    body.style.setProperty("--coverh", H - 2 * m - 12 + "px"); OXW.wear(body, doc.look); marks();
    $("#xdHeader").value = doc.header || ""; $("#xdFooter").value = doc.footer || "";
    zoom();
    breaks();
  }
  // the watermark, on every page
  function marks() {
    const host = $("#xdMarks"), t = doc.mark || "", H = +paper.dataset.pageh || 1123, m = +paper.dataset.margin || 76; if (!t) { host.innerHTML = ""; return; }
    const n = Math.max(1, +paper.dataset.pages || Math.ceil(body.scrollHeight / (H - 2 * m))), W = paper.offsetWidth, fs = Math.min(190, (0.78 * Math.hypot(W, H)) / (t.length * 0.66));
    if (host.dataset.k === `${n}|${t}|${fs}`) return; host.dataset.k = `${n}|${t}|${fs}`; host.style.setProperty("--acc", doc.look ? doc.look.accent : "#64748b");
    host.innerHTML = Array.from({ length: n }, (_, i) => `<div class="xd-mark" style="top:${i * (H + GAP)}px;height:${H}px;font-size:${fs}px;${doc.look ? `font-family:${esc(OXW.stack(doc.look.head))}` : ""}"><span>${esc(t)}</span></div>`).join("");
  }
  // footnotes: numbered in the order they stand in the text, shown under it
  function notesList() {
    const all = $$("sup[data-note]", body), host = $("#xdNotes"); host.hidden = !all.length;
    all.forEach((x, i) => { if (x.textContent !== String(i + 1)) x.textContent = String(i + 1); });
    host.innerHTML = all.map((x, i) => `<div><sup>${i + 1}</sup><button data-i="${i}" title="Change this note">${esc(x.getAttribute("data-note"))}</button></div>`).join("");
    $$("button", host).forEach((b) => (b.onclick = () => X.note(all[+b.dataset.i])));
  }
  const X = {};                                            // doc-more.js puts its commands here
  function zoom() { const z = +$("#xdZoom").value / 100; paper.style.transform = z === 1 ? "" : `scale(${z})`; paper.style.marginBottom = z > 1 ? (z - 1) * paper.offsetHeight + "px" : ""; }
  $("#xdZoom").oninput = zoom;
  /* Real pages: nothing stands in the gap between two sheets. A paragraph goes on with its next line on the next page, a row, a heading or a picture
     moves there as a whole, and a heading never stays behind alone. Only a style sheet beside the document does this (#xdFlow), so nothing of it is in the
     file. (About: the PDF lays the text out again.) */
  const flow = document.createElement("style"), GAP = 14; flow.id = "xdFlow"; flow.media = "screen"; document.head.append(flow);
  function paginate(H, m) {
    const U = H - 2 * m, STEP = H + GAP, keepTop = scrollEl.scrollTop, rules = [], css = new Map(); flow.textContent = ""; body.style.minHeight = U + "px"; $("#xdNotes").style.marginTop = "";
    if (innerWidth <= 900 || !(U > 80)) return 0;
    const z = +$("#xdZoom").value / 100, y0 = body.getBoundingClientRect().top, top = (n) => (n.getBoundingClientRect().top - y0) / z, bottom = (n) => (n.getBoundingClientRect().bottom - y0) / z;
    const path = (n) => { const l = []; for (; n !== body; n = n.parentElement) l.unshift(`:nth-child(${Array.prototype.indexOf.call(n.parentElement.children, n) + 1})`); return "#xdBody > " + l.join(" > "); };
    const px = (n, k) => parseFloat(getComputedStyle(n)[k]) || 0, show = () => { flow.textContent = [...css.values()].join("\n"); };
    // what may move: {n: node, a, b: from, to, k: row | text | block, hold: stays with what follows, next: begins a new page after it}
    const collect = (host) => {
      const out = [];
      for (const n of host.children) {
        const t = n.tagName;
        if (t === "TABLE") { for (const r of n.rows) out.push({ n: r, k: "row", hold: !r.querySelector("td") }); continue; }
        if (t === "UL" || t === "OL") { for (const li of n.children) { const sub = li.querySelector(":scope > ul, :scope > ol"); out.push({ n: li, k: sub || n.dataset.type ? "block" : "text", to: sub && top(sub) }); if (sub) for (const q of li.children) if (/^[UO]L$/.test(q.tagName)) out.push(...collect({ children: [q] })); } continue; }
        if (t === "DIV" && n.className === "pb") { out.push({ n, k: "block", next: 1 }); continue; }
        if (t === "DIV" && n.className.startsWith("cover")) { out.push({ n, k: "block", next: 1 }); continue; }
        if ((t === "DIV" || t === "BLOCKQUOTE") && n.firstElementChild && /^(P|H[1-4]|UL|OL|TABLE|DIV|BLOCKQUOTE|PRE)$/.test(n.firstElementChild.tagName)) { out.push(...collect(n)); continue; }
        out.push({ n, k: /^(P|PRE|BLOCKQUOTE|DIV)$/.test(t) && !n.querySelector("img") ? "text" : "block", hold: /^H[1-4]$/.test(t) });
      }
      for (const x of out) if (x.a === undefined) { x.a = top(x.n); x.b = x.to || bottom(x.n); } return out;
    };
    const lines = (n) => { const r = document.createRange(); r.selectNodeContents(n); const l = []; [...r.getClientRects()].filter((q) => q.height > 1).map((q) => [(q.top - y0) / z, (q.bottom - y0) / z]).sort((p, q) => p[0] - q[0]).forEach(([a, b]) => { const c = l[l.length - 1]; if (c && (a + b) / 2 < c[1]) c[1] = Math.max(c[1], b); else l.push([a, b]); }); return l; };
    // the box a thing stands first in moves with it (so that a coloured box does not begin empty)
    const outer = (n, host) => { while (n.parentElement !== host && n.parentElement !== body && !/^(TD|TH|TABLE|TBODY|THEAD)$/.test(n.parentElement.tagName) && n.parentElement.firstElementChild === n) n = n.parentElement; return n; };
    const push = (x, host, d, goal) => {
      const row = x.k === "row", tb = row && x.n.closest("table"), whole = row && tb.rows[0] === x.n, n = row ? (whole ? outer(tb, host) : x.n) : outer(x.n, host), sel = path(n), old = css.get(sel) ? 1 : 0; if (old) return 0;
      if (row && !whole) { const was = px(n.cells[0], "paddingTop"); rules.push({ goal, n, d, put: (v) => css.set(sel, `${sel} > * { padding-top: ${(was + v).toFixed(1)}px !important; }`), at: () => bottom(n), want: bottom(n), row: 1 }); }
      else { const pr = n.previousElementSibling, was = Math.max(px(n, "marginTop"), pr ? px(pr, "marginBottom") : 0); rules.push({ goal, n, d, put: (v) => css.set(sel, `${sel} { margin-top: ${(was + v).toFixed(1)}px !important; }`), at: () => top(n) }); }
      return 1;
    };
    const settle = () => {
      for (const r of rules) if (!r.still) r.put(r.d); show();
      for (const r of rules) { if (r.still || r.row) continue; const off = r.goal - r.at(); if (Math.abs(off) > 0.6 && Math.abs(off) < 80) { r.d += off; r.put(r.d); show(); } }       // margins that fell together
    };
    const place = (list, host, sh) => {
      let force = 0;
      for (let i = 0; i < list.length; i++) {
        const x = list[i], pg = Math.floor((x.a + sh + 1) / STEP), end = pg * STEP + U, start = (pg + 1) * STEP;
        if (force) { force = 0; const from = x.k === "row" && x.n.closest("table").rows[0] !== x.n ? x.n : outer(x.k === "row" ? x.n.closest("table") : x.n, host), goal = (Math.floor((list[i - 1].b + sh - 2) / STEP) + 1) * STEP, d = goal - (top(from) + sh); if (d > 0.5) { push(x, host, d, goal); sh += d; i--; continue; } }
        if (x.next) force = 1;
        if (x.b + sh <= end + 1) continue;
        if (x.k === "text") {                                  // goes on, line by line, on the next page
          const l = lines(x.n), base = x.a + px(x.n, "paddingTop") + px(x.n, "borderTopWidth"), cuts = []; let s2 = sh, e2 = end, p2 = pg, first = 0;
          for (let k = 0; k < l.length; k++) { if (l[k][1] + s2 <= e2 + 1) continue; let c = k; if (l.length - c < 2) c--; if (c - first < 2 && !(first && c > first)) { if (!first) break; } const cut = c ? (l[c - 1][1] + l[c][0]) / 2 : l[c][0], d = (p2 + 1) * STEP - (cut + s2); if (c <= first || d <= 0) break; cuts.push([cut - base + (s2 - sh), cut - base + (s2 - sh) + d]); s2 += d; p2++; e2 = p2 * STEP + U; first = c; k = c - 1; }
          if (cuts.length) { const sel = path(x.n), last = cuts[cuts.length - 1][1], pts = cuts.flatMap(([a, b]) => [`0 ${(a + 1.5).toFixed(1)}px`, `100% ${(a + 1.5).toFixed(1)}px`, `100% ${b.toFixed(1)}px`, `0 ${b.toFixed(1)}px`]); css.set(sel + "|", `${sel}::before { content: ""; float: left; width: 100%; height: ${last.toFixed(1)}px; shape-outside: polygon(${pts.join(",")}); }`); rules.push({ still: 1 }); sh = s2; continue; }
        }
        if (x.k === "row" && x.b - x.a > U * 0.6) {            // a tall row (columns): each cell for itself
          for (const c of x.n.cells) place(collect(c), c, sh); settle(); sh = bottom(x.n) - x.b; flow.textContent = ""; continue;
        }
        let j = i; while (j > 0 && list[j - 1].hold && !list[j - 1].moved && list[j - 1].a + sh > pg * STEP + 2) j--;       // its heading comes along
        const f = list[j], from = f.k === "row" && f.n.closest("table").rows[0] !== f.n ? f.n : outer(f.k === "row" ? f.n.closest("table") : f.n, host), a = top(from) + sh;
        if (a <= pg * STEP + 2 || f.moved || x.b - x.a > U) continue;                                // taller than a page: it stays where it is
        const d = start - a; if (!push(f, host, d, start)) continue; f.moved = 1; sh += d; i = j - 1;
      }
      return sh;
    };
    const all = collect(body); place(all, body, 0);
    settle();
    const lastN = body.lastElementChild, nb = $("#xdNotes"); let end = lastN ? bottom(lastN) : 0;
    if (!nb.hidden) { const a = top(nb), h = bottom(nb) - a, pg = Math.floor(a / STEP); if (a + h > pg * STEP + U && h < U) nb.style.marginTop = (pg + 1) * STEP - end + "px"; end = bottom(nb); }
    scrollEl.scrollTop = keepTop; return Math.max(1, Math.floor((end - 2) / STEP) + 1);
  }
  let brT = 0;
  function breaks() { clearTimeout(brT); brT = setTimeout(pagesNow, 150); }
  function pagesNow() {
    clearTimeout(brT); const H = +paper.dataset.pageh, m = +paper.dataset.margin, host = $("#xdBreaks"), STEP = H + GAP;
    const h1 = body.firstElementChild; body.classList.toggle("untitled", !!h1 && h1.tagName === "H1" && !h1.textContent.trim()); notesList();
    const pages = paginate(H, m), cov = !!h1 && h1.matches("div.cover"), no = (k) => (doc.numbers === false || (cov && k === 1) ? "" : doc.numbers === "of" ? `Page ${k} of ${pages}` : k), hd = esc($("#xdHeader").value), ft = esc($("#xdFooter").value), out = [];
    paper.style.minHeight = pages ? pages * STEP - GAP + "px" : ""; paper.dataset.pages = pages;
    for (let k = 1; k < pages; k++) out.push(`<div class="gap" style="top:${k * STEP - GAP - m}px;height:${2 * m + GAP}px;--m:${m}px"><em class="ft">${cov && k === 1 ? "" : ft}</em><em class="no">${no(k)}</em><i></i><em class="hd">${hd}</em></div>`);
    if (pages) out.push(`<em class="no end" style="top:${pages * STEP - GAP - m / 2 - 6}px">${no(pages)}</em>`);
    host.innerHTML = out.join(""); marks();
    const shown = pages || Math.max(1, Math.ceil(body.scrollHeight / (H - 2 * m)));
    $("#xdPages").textContent = `About ${shown} page${shown === 1 ? "" : "s"} · ${doc.page.size === "letter" ? "Letter" : "A4"}${doc.page.orient === "landscape" ? " landscape" : ""}`;
    count();
  }
  // a new paragraph moves what follows at once, before it is painted
  new MutationObserver((l) => { if (body.children.length < 400 && l.some((x) => x.target === body || /^(UL|OL|TABLE|TBODY|DIV|BLOCKQUOTE)$/.test(x.target.tagName))) pagesNow(); else breaks(); }).observe(body, { childList: true, subtree: true });
  function count() {
    const t = body.innerText || "", words = (t.match(/[\p{L}\p{N}'’-]+/gu) || []).length;
    const sel = window.getSelection(), st = sel && !sel.isCollapsed && body.contains(sel.anchorNode) ? (String(sel).match(/[\p{L}\p{N}'’-]+/gu) || []).length : 0;
    $("#xdCount").innerHTML = `${st ? `<b>${st}</b> of ` : ""}${words.toLocaleString()} word${words === 1 ? "" : "s"} · ${t.length.toLocaleString()} characters · ${Math.max(1, Math.round(words / 200))} min read`;
  }

  // ───────────────────────── saving ─────────────────────────
  const saver = OX.saver({ status: $("#oxSave"), delay: 1200,
    save: async () => {
      const content = current();
      const b2 = { content, rev: REV };
      const nm = $("#oxName").value.trim(); if (nm && nm !== B.file.name.replace(/\.ehdoc$/i, "")) b2.name = nm;
      const d = await OX.api(`/files/office/api/${FID}/`, b2);
      REV = d.rev; B.file.name = d.file.name; document.title = d.file.name.replace(/\.ehdoc$/i, "") + " · Docs";
    },
    conflict: (e) => OX.conflict(e, () => location.reload(), saveCopy) });
  function current() { if (X.trying) return Object.assign({}, X.trying); return Object.assign({}, doc, { html: body.innerHTML.replace(/ ?\bpen-new\b/g, ""), header: $("#xdHeader").value.slice(0, 300), footer: $("#xdFooter").value.slice(0, 300) }); }
  async function saveCopy() {
    try { const d = await OX.api("/files/office/api/new/", { kind: "doc", folder: B.file.folder, name: B.file.name.replace(/\.ehdoc$/i, "") + " (my copy)" }); await OX.api(`/files/office/api/${d.file.id}/`, { content: current() }); location.href = d.url; } catch (e) { OX.fail(e); }
  }
  const dirty = () => { if (X.trying) return; if (!RO) saver.dirty(); breaks(); outline(); };
  $("#oxName").addEventListener("change", () => !RO && saver.now());
  ["#xdHeader", "#xdFooter"].forEach((s) => $(s).addEventListener("input", dirty));

  // ───────────────────────── selection helpers ─────────────────────────
  let saved = null;
  const sel = () => window.getSelection();
  function keep() { const s = sel(); if (s.rangeCount && body.contains(s.anchorNode)) saved = s.getRangeAt(0).cloneRange(); }
  function back() { if (saved) { const s = sel(); s.removeAllRanges(); s.addRange(saved); } body.focus({ preventScroll: true }); if (saved) { const s = sel(); s.removeAllRanges(); s.addRange(saved); } }
  document.addEventListener("selectionchange", () => { const s = sel(); if (s.rangeCount && body.contains(s.anchorNode)) { saved = s.getRangeAt(0).cloneRange(); state(); count(); } });
  function blockOf(n) { while (n && n !== body) { if (n.nodeType === 1 && /^(P|H1|H2|H3|H4|LI|BLOCKQUOTE|PRE|DIV|TD|TH)$/.test(n.tagName)) return n; n = n.parentNode; } return null; }
  const closest = (tag) => { const s = sel(); let n = s.anchorNode; while (n && n !== body) { if (n.nodeType === 1 && n.matches(tag)) return n; n = n.parentNode; } return null; };
  function exec(cmd, val) { back(); document.execCommand("styleWithCSS", false, true); document.execCommand(cmd, false, val); dirty(); state(); }
  function insertHTML(html) { back(); document.execCommand("insertHTML", false, html); dirty(); }

  // toolbar state follows the caret
  function state() {
    ["bold", "italic", "underline", "strikeThrough", "insertUnorderedList", "insertOrderedList", "justifyLeft", "justifyCenter", "justifyRight", "justifyFull"].forEach((c) => {
      const b = $(`[data-c="${c}"]`); if (b) { let on = false; try { on = document.queryCommandState(c); } catch (e) { /* */ } b.classList.toggle("on", on); }
    });
    const bl = blockOf(sel().anchorNode);
    const tag = bl ? (bl.closest("blockquote") ? "blockquote" : bl.closest("pre") ? "pre" : bl.tagName.toLowerCase()) : "p";
    $("#xdBlock").value = ["h1", "h2", "h3", "h4", "blockquote", "pre"].includes(tag) ? tag : bl && bl.matches("p.lead,p.small") ? bl.className : "p";
    const an = sel().anchorNode, el = an && (an.nodeType === 1 ? an : an.parentElement);
    if (el && body.contains(el)) {
      const pt = String(Math.round(parseFloat(getComputedStyle(el).fontSize) * 0.75)), box = $("#xdSize");
      if (!SIZES.includes(+pt) && !box.querySelector(`[value="${pt}"]`)) box.insertAdjacentHTML("beforeend", `<option value="${pt}" data-tmp>${pt}</option>`);
      box.value = pt;
      let f = el; while (f && f !== body && !f.style.fontFamily) f = f.parentElement;
      const fn = f && f !== body ? OXW.canon(f.style.fontFamily) : "", fb = $("#xdFont"); if (fn && !Array.from(fb.options).some((o) => o.value === fn)) fb.insertAdjacentHTML("beforeend", `<option>${esc(fn)}</option>`); fb.value = fn;
    }
    $('[data-c="check"]').classList.toggle("on", !!closest('ul[data-type="check"]'));
    tableBar(); imageBar(null);
  }

  // ───────────────────────── commands ─────────────────────────
  const SIZES = [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48, 60];
  $("#xdSize").innerHTML = SIZES.map((s) => `<option value="${s}" ${s === 11 ? "selected" : ""}>${s}</option>`).join("");
  function wrapStyle(prop, value) {
    back();
    const s = sel(); if (!s.rangeCount || s.isCollapsed) return OX.toast("Select some text first");
    // the browser's fontName/fontSize make <font>; make a span with a real style instead
    document.execCommand("styleWithCSS", false, true);
    document.execCommand("fontName", false, "__oxf__");
    $$('[style*="__oxf__"], font[face="__oxf__"]', body).forEach((n) => {
      const sp = document.createElement("span"); sp.style.setProperty(prop, value); sp.append(...n.childNodes); n.replaceWith(sp);
    });
    dirty();
  }
  $("#xdSize").onchange = (e) => wrapStyle("font-size", e.target.value + "pt");
  $("#xdFont").innerHTML = OXW.fontMenu("", "Font of the look");
  $("#xdFont").onchange = (e) => { const v = e.target.value; if (v) return wrapStyle("font-family", `"${v}"`); wrapStyle("font-family", "inherit"); $$("span", body).forEach((n) => { if (n.style.fontFamily === "inherit") { n.style.fontFamily = ""; $$("span", n).forEach((k) => (k.style.fontFamily = "")); } }); body.querySelectorAll('span[style=""]').forEach((n) => n.replaceWith(...n.childNodes)); dirty(); };
  $("#xdBlock").onchange = (e) => {
    const v = e.target.value; back();
    const q = closest("blockquote"), pre = closest("pre");
    if ((q && v !== "blockquote") || (pre && v !== "pre")) document.execCommand("formatBlock", false, "p");
    const cls = ["lead", "small"].includes(v) ? v : ""; document.execCommand("formatBlock", false, cls ? "p" : v);
    const s2 = sel(), r2 = s2.rangeCount && s2.getRangeAt(0); if (r2) $$("p", body).forEach((p) => { if (r2.intersectsNode(p)) { if (cls) p.className = cls; else if (v === "p") p.removeAttribute("class"); } });
    dirty(); body.focus(); state();
  };
  function checklist() {
    back();
    const ul = closest("ul");
    if (ul && ul.dataset.type === "check") { ul.removeAttribute("data-type"); $$("li", ul).forEach((li) => li.removeAttribute("data-checked")); }
    else {
      if (!ul) document.execCommand("insertUnorderedList");
      const u = closest("ul"); if (u) { u.setAttribute("data-type", "check"); $$("li", u).forEach((li) => li.getAttribute("data-checked") || li.setAttribute("data-checked", "false")); }
    }
    dirty(); state();
  }
  function indent(d) {
    back();
    if (closest("li")) return exec(d > 0 ? "indent" : "outdent");
    const s = sel(), blocks = new Set();
    const r = s.getRangeAt(0);
    $$("p,h1,h2,h3,h4,blockquote,div.callout", body).forEach((b) => { if (r.intersectsNode(b)) blocks.add(b); });
    const b0 = blockOf(s.anchorNode); if (b0 && !blocks.size) blocks.add(b0);
    blocks.forEach((b) => { const ml = Math.max(0, Math.min(240, (parseInt(b.style.marginLeft) || 0) + d * 40)); b.style.marginLeft = ml ? ml + "px" : ""; if (!b.getAttribute("style")) b.removeAttribute("style"); });
    dirty();
  }
  async function link() {
    keep();
    const a = closest("a");
    const r = await OX.dialog({ title: a ? "Edit link" : "Insert a link", icon: "bi-link-45deg",
      body: `<input class="form-control mb-2" name="url" placeholder="https://… or an email address" value="${esc(a ? a.getAttribute("href") : "")}">
        ${sel().isCollapsed && !a ? `<input class="form-control" name="text" placeholder="Text to show">` : ""}`,
      buttons: a ? [{ label: "Remove link", value: "del" }, { label: "Save", value: "ok", cls: "btn-primary" }] : [{ label: "Cancel", value: false }, { label: "Insert", value: "ok", cls: "btn-primary" }] });
    if (!r || !r.value) return;
    back();
    if (r.value === "del") { if (a) a.replaceWith(...a.childNodes); dirty(); return; }
    let url = r.form.url.trim(); if (!url) return;
    if (/^[^@\s]+@[^@\s]+\.\w+$/.test(url)) url = "mailto:" + url; else if (!/^(https?:|mailto:|tel:|\/|#)/i.test(url)) url = "https://" + url;
    if (a) { a.setAttribute("href", url); dirty(); return; }
    if (r.form.text) insertHTML(`<a href="${esc(url)}">${esc(r.form.text)}</a>&nbsp;`); else exec("createLink", url);
  }
  const SWATCH = ["#111827", "#475569", "#94a3b8", "#dc2626", "#ea580c", "#ca8a04", "#16a34a", "#0891b2", "#2563eb", "#7c3aed", "#db2777", "#0b7a4b"];
  const HILITE = ["#fef08a", "#bbf7d0", "#bfdbfe", "#fbcfe8", "#fed7aa", "#e9d5ff", "transparent"];
  function colorMenu(anchor, hl) {
    keep();
    const m = OX.menu(anchor, [{ label: hl ? "No highlight" : "Automatic", icon: "bi-x-circle", on: () => exec(hl ? "hiliteColor" : "foreColor", hl ? "transparent" : "#1f2937") }]);
    const sw = document.createElement("div"); sw.className = "xd-grid"; sw.style.gridTemplateColumns = "repeat(6, 22px)";
    sw.innerHTML = (hl ? HILITE : SWATCH).map((c) => `<span style="background:${c};cursor:pointer;width:22px;height:22px" data-c="${c}"></span>`).join("");
    m.appendChild(sw);
    $$("span", sw).forEach((s) => (s.onclick = () => { OX.closeMenus(); exec(hl ? "hiliteColor" : "foreColor", s.dataset.c); anchor.querySelector(".sw").style.background = s.dataset.c; }));
  }
  function tableMenu(anchor) {
    keep();
    const m = OX.menu(anchor, [{ head: "Insert a table" }]);
    const g = document.createElement("div"); g.className = "xd-grid";
    g.innerHTML = Array.from({ length: 64 }, (_, i) => `<span data-r="${Math.floor(i / 8)}" data-c="${i % 8}"></span>`).join("");
    const lab = document.createElement("div"); lab.className = "small text-muted px-2 pb-1"; lab.textContent = "1 × 1";
    m.append(g, lab);
    $$("span", g).forEach((s) => {
      s.onmouseenter = () => { const R = +s.dataset.r, C = +s.dataset.c; $$("span", g).forEach((x) => x.classList.toggle("on", +x.dataset.r <= R && +x.dataset.c <= C)); lab.textContent = `${C + 1} columns × ${R + 1} rows`; };
      s.onclick = () => {
        OX.closeMenus();
        const R = +s.dataset.r + 1, C = +s.dataset.c + 1;
        const head = `<tr>${Array.from({ length: C }, (_, i) => `<th>Heading ${i + 1}</th>`).join("")}</tr>`;
        const rows = Array.from({ length: Math.max(1, R - 1) }, () => `<tr>${"<td><br></td>".repeat(C)}</tr>`).join("");
        insertHTML(`<table><thead>${head}</thead><tbody>${rows}</tbody></table><p><br></p>`);
      };
    });
  }
  async function picture() {
    keep();
    const url = await OX.picture();
    if (url) insertHTML(`<p><img src="${esc(url)}" alt="" width="100%"></p>`);
  }
  function callout(kind) { const cls = kind ? "callout " + kind : "callout"; insertHTML(`<div class="${cls}"><p>${kind === "warn" ? "⚠️ " : kind === "ok" ? "✅ " : "💡 "}Write something worth noticing.</p></div><p><br></p>`); }
  // from here on, out of the box: what stands before the cursor stays in it
  function unbox() {
    back(); const box = closest("div.callout"); if (!box) return; let n = sel().anchorNode; while (n && n.parentNode !== box) n = n.parentNode; const kids = Array.from(box.childNodes), i = Math.max(0, kids.indexOf(n)), out = kids.slice(i);
    box.after(...out); if (!box.textContent.trim() && !box.querySelector("img,table")) box.remove(); dirty(); OX.toast("From here on the text stands outside of the box.", "ok");
  }
  // copy the look of some text onto other text
  let painter = null;
  function paint() {
    const n = sel().anchorNode, el = n && (n.nodeType === 1 ? n : n.parentElement);
    if (!el || !body.contains(el)) return OX.toast("Put the cursor in the text whose look you want");
    const cs = getComputedStyle(el);
    painter = { b: +cs.fontWeight >= 600, i: cs.fontStyle === "italic", u: cs.textDecorationLine.includes("underline"), color: cs.color, bg: cs.backgroundColor, size: cs.fontSize };
    $('[data-c="paint"]').classList.add("on");
    OX.toast("Now select the text to change");
  }
  body.addEventListener("mouseup", () => {
    if (!painter) return;
    const s = sel(); if (s.isCollapsed) return;
    const p = painter; painter = null; $('[data-c="paint"]').classList.remove("on");
    document.execCommand("removeFormat");
    document.execCommand("styleWithCSS", false, true);
    if (p.b) document.execCommand("bold"); if (p.i) document.execCommand("italic"); if (p.u) document.execCommand("underline");
    document.execCommand("foreColor", false, p.color);
    if (p.bg && p.bg !== "rgba(0, 0, 0, 0)") document.execCommand("hiliteColor", false, p.bg);
    keep(); wrapStyle("font-size", Math.round(parseFloat(p.size) * 0.75) + "pt");
  });

  const CMDS = {
    pen: () => window.OXPEN && OXPEN.open(), look: () => X.look(), blocks: () => X.blocks(), lines: () => X.lines($('[data-c="lines"]')),
    undo: () => exec("undo"), redo: () => exec("redo"), paint,
    bold: () => exec("bold"), italic: () => exec("italic"), underline: () => exec("underline"), strikeThrough: () => exec("strikeThrough"),
    justifyLeft: () => exec("justifyLeft"), justifyCenter: () => exec("justifyCenter"), justifyRight: () => exec("justifyRight"), justifyFull: () => exec("justifyFull"),
    insertUnorderedList: () => exec("insertUnorderedList"), insertOrderedList: () => exec("insertOrderedList"), check: checklist,
    indent: () => indent(1), outdent: () => indent(-1), link, removeFormat: () => { exec("removeFormat"); exec("unlink"); },
    hr: () => insertHTML("<hr><p><br></p>"), pb: () => insertHTML('<div class="pb"></div><p><br></p>'), image: picture,
    outline: () => { const o = $("#xdOutline"); o.hidden = !o.hidden; outline(); }, find: () => openSide("find"), speak, merge: () => openSide("merge"),
  };
  $$("#xdTools [data-c]").forEach((b) => {
    b.addEventListener("mousedown", (e) => { if (b.tagName === "BUTTON") e.preventDefault(); });
    b.onclick = () => {
      const c = b.dataset.c;
      if (RO && !["outline", "find", "speak"].includes(c)) return OX.toast("You can only read this document.");
      if (c === "color") return colorMenu(b, false); if (c === "hilite") return colorMenu(b, true);
      if (c === "table") return tableMenu(b);
      if (c === "callout") { keep(); return OX.menu(b, [{ label: "Note (blue)", icon: "bi-info-circle", on: () => callout("") }, { label: "Warning (amber)", icon: "bi-exclamation-triangle", on: () => callout("warn") }, { label: "Good (green)", icon: "bi-check-circle", on: () => callout("ok") }, ...(closest("div.callout") ? [{ sep: 1 }, { label: "Take the text out of the box", icon: "bi-box-arrow-up", on: unbox }] : [])]); }
      CMDS[c] && CMDS[c]();
    };
  });

  // ───────────────────────── typing helpers: markdown shortcuts, slash menu, to-do clicks ─────────────────────────
  body.addEventListener("input", (e) => {
    dirty();
    if (e.inputType !== "insertText") return;
    const s = sel(), n = s.anchorNode; if (!n || n.nodeType !== 3) return;
    const bl = blockOf(n); if (!bl || bl.tagName === "LI" || bl.tagName === "TD" || bl.tagName === "TH") { if (e.data === "/") slashOpen(); return; }
    const text = bl.textContent;
    const rules = [[/^#\s$/, "h1"], [/^##\s$/, "h2"], [/^###\s$/, "h3"], [/^>\s$/, "blockquote"], [/^[-*]\s$/, "ul"], [/^1[.)]\s$/, "ol"], [/^\[\s?\]\s$/, "check"], [/^---$/, "hr"]];
    for (const [re, what] of rules) {
      if (!re.test(text)) continue;
      convertBlock(bl, what); dirty(); return;
    }
    if (e.data === "/" && text.trim() === "/") slashOpen();
  });
  // turn the block the caret is in into a heading, a list, a quote or a line (the markdown shortcuts)
  function convertBlock(bl, what) {
    const s = sel(), caretIn = (n) => { const r = document.createRange(); r.setStart(n, 0); r.collapse(true); s.removeAllRanges(); s.addRange(r); keep(); };
    const empty = (tag) => { const n = document.createElement(tag); n.appendChild(document.createElement("br")); return n; };
    if (what === "hr") { const p = empty("p"), hr = document.createElement("hr"); bl.replaceWith(hr, p); caretIn(p); return; }
    if (what === "ul" || what === "ol" || what === "check") {
      const list = document.createElement(what === "ol" ? "ol" : "ul"), li = empty("li");
      if (what === "check") { list.setAttribute("data-type", "check"); li.setAttribute("data-checked", "false"); }
      list.appendChild(li); bl.replaceWith(list); caretIn(li); return;
    }
    const n = empty(what); bl.replaceWith(n); caretIn(n);
  }
  body.addEventListener("click", (e) => {
    const li = e.target.closest('ul[data-type="check"] > li');
    if (li && !RO) { const r = li.getBoundingClientRect(); if (e.clientX < r.left + 22) { li.setAttribute("data-checked", li.getAttribute("data-checked") === "true" ? "false" : "true"); dirty(); } }
    const img = e.target.closest("img"); if (img) imageBar(img);
    const fn = e.target.closest("sup[data-note]"); if (fn && !RO) return X.note(fn);
    const s0 = sel(); if (!RO && s0.isCollapsed && s0.anchorNode && s0.anchorNode.nodeType === 3 && e.detail === 1) {      // [something to fill in]: one click takes all of it
      const t = s0.anchorNode.data, at = s0.anchorOffset, a1 = t.lastIndexOf("[", at - 1), b1 = t.indexOf("]", at); if (a1 >= 0 && b1 > 0 && at > a1 && !t.slice(a1 + 1, b1).match(/[\[\]]/) && b1 - a1 < 300) { const r = document.createRange(); r.setStart(s0.anchorNode, a1); r.setEnd(s0.anchorNode, b1 + 1); s0.removeAllRanges(); s0.addRange(r); keep(); }
    }
    const a = e.target.closest("a"); if (a && (e.ctrlKey || e.metaKey)) window.open(a.href, "_blank", "noopener");
  });
  const SLASH = [["Write with AI", "bi-magic", () => window.OXPEN && OXPEN.open()], ["Cover page", "bi-book", () => X.piece("cover")], ["Key numbers", "bi-123", () => X.piece("stats")], ["Two columns", "bi-layout-split", () => X.piece("cols")], ["Signatures", "bi-pen", () => X.piece("sign")], ["Footnote", "bi-superscript", () => X.note()], ["Title", "bi-type-h1", () => document.execCommand("formatBlock", false, "h1")], ["Heading", "bi-type-h2", () => document.execCommand("formatBlock", false, "h2")],
    ["Subheading", "bi-type-h3", () => document.execCommand("formatBlock", false, "h3")], ["Bullets", "bi-list-ul", () => document.execCommand("insertUnorderedList")],
    ["Numbers", "bi-list-ol", () => document.execCommand("insertOrderedList")], ["To-do list", "bi-check2-square", checklist], ["Table", "bi-table", () => tableMenu($('[data-c="table"]'))],
    ["Picture", "bi-image", picture], ["Callout", "bi-chat-square-text", () => callout("")], ["Quote", "bi-quote", () => document.execCommand("formatBlock", false, "blockquote")],
    ["Code", "bi-code-slash", () => document.execCommand("formatBlock", false, "pre")], ["Line", "bi-hr", () => insertHTML("<hr><p><br></p>")], ["Page break", "bi-file-break", () => insertHTML('<div class="pb"></div><p><br></p>')],
    ["Today's date", "bi-calendar-event", () => insertHTML(esc(new Date().toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })))],
    ["Mail-merge field", "bi-braces", () => insertHTML("{{Name}}")]];
  let slashEl = null, slashI = 0, slashQ = "";
  function slashOpen() {
    keep(); slashClose();
    const r = sel().getRangeAt(0).getBoundingClientRect();
    slashEl = document.createElement("div"); slashEl.className = "xd-slash";
    slashEl.style.left = r.left + "px"; slashEl.style.top = r.bottom + 6 + "px";
    document.body.appendChild(slashEl); slashI = 0; slashQ = ""; slashDraw();
  }
  const slashItems = () => SLASH.filter(([n]) => n.toLowerCase().includes(slashQ.toLowerCase()));
  function slashDraw() {
    const items = slashItems();
    if (!items.length) return slashClose();
    slashEl.innerHTML = items.map(([n, i], k) => `<button class="${k === slashI ? "on" : ""}" data-k="${k}"><i class="bi ${i}"></i>${n}</button>`).join("");
    $$("button", slashEl).forEach((b) => (b.onmousedown = (e) => { e.preventDefault(); slashI = +b.dataset.k; slashRun(); }));
  }
  function slashRun() {
    const item = slashItems()[slashI]; slashClose();
    const s = sel(), n = s.anchorNode;
    if (n && n.nodeType === 3) { const t = n.textContent, i = t.lastIndexOf("/" + slashQ); if (i >= 0) { n.textContent = t.slice(0, i) + t.slice(i + 1 + slashQ.length); const r = document.createRange(); r.setStart(n, i); r.collapse(true); s.removeAllRanges(); s.addRange(r); keep(); } }
    if (item) { item[2](); dirty(); }
  }
  function slashClose() { if (slashEl) slashEl.remove(); slashEl = null; }
  body.addEventListener("keydown", (e) => {
    if (slashEl) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); slashI = (slashI + (e.key === "ArrowDown" ? 1 : -1) + slashItems().length) % slashItems().length; return slashDraw(); }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); return slashRun(); }
      if (e.key === "Escape") { e.preventDefault(); return slashClose(); }
      if (e.key === "Backspace") { if (!slashQ) slashClose(); else { slashQ = slashQ.slice(0, -1); setTimeout(slashDraw); } }
      else if (e.key.length === 1 && !e.ctrlKey) { slashQ += e.key; setTimeout(slashDraw); }
    }
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.key === "Enter") { e.preventDefault(); CMDS.pb(); }
    else if (ctrl && e.key.toLowerCase() === "k") { e.preventDefault(); link(); }
    else if (ctrl && e.altKey && /^[1-4]$/.test(e.key)) { e.preventDefault(); document.execCommand("formatBlock", false, "h" + e.key); dirty(); }
    else if (ctrl && e.altKey && e.key === "0") { e.preventDefault(); document.execCommand("formatBlock", false, "p"); dirty(); }
    else if (e.key === "Tab" && closest("td,th")) { e.preventDefault(); cellMove(e.shiftKey ? -1 : 1); }
    else if (e.key === "Tab" && closest("li")) { e.preventDefault(); document.execCommand(e.shiftKey ? "outdent" : "indent"); dirty(); }
    else if (e.key === "Enter" && !e.shiftKey) {
      const li = closest('ul[data-type="check"] > li');
      if (li) setTimeout(() => { const n = closest('ul[data-type="check"] > li'); if (n && n !== li) n.setAttribute("data-checked", "false"); }, 0);
    }
  });
  document.addEventListener("mousedown", (e) => { if (slashEl && !e.target.closest(".xd-slash")) slashClose(); });

  // ───────────────────────── pasting and dropping ─────────────────────────
  body.addEventListener("paste", async (e) => {
    if (RO) return;
    const items = Array.from(e.clipboardData.items || []), pic = items.find((i) => i.kind === "file" && /^image\//.test(i.type));
    if (pic) { e.preventDefault(); keep(); try { const url = await OX.uploadPicture(pic.getAsFile()); insertHTML(`<p><img src="${esc(url)}" width="100%"></p>`); } catch (er) { OX.fail(er); } return; }
    const html = e.clipboardData.getData("text/html");
    if (html) { e.preventDefault(); keep(); insertHTML(clean(html.replace(/<!--StartFragment-->|<!--EndFragment-->/g, ""), true)); return; }
  });
  body.addEventListener("drop", async (e) => {
    const f = Array.from(e.dataTransfer.files || []).find((x) => /^image\//.test(x.type));
    if (!f || RO) return;
    e.preventDefault();
    const r = document.caretRangeFromPoint ? document.caretRangeFromPoint(e.clientX, e.clientY) : null;
    if (r) { const s = sel(); s.removeAllRanges(); s.addRange(r); keep(); }
    try { const url = await OX.uploadPicture(f); insertHTML(`<p><img src="${esc(url)}" width="100%"></p>`); } catch (er) { OX.fail(er); }
  });

  // ───────────────────────── pictures and tables ─────────────────────────
  let curImg = null;
  function imageBar(img) {
    const bar = $("#xdImgBar");
    $$("img.on", body).forEach((x) => x !== img && x.classList.remove("on"));
    curImg = img; if (!img || RO) { bar.hidden = true; return; }
    img.classList.add("on");
    const r = img.getBoundingClientRect(); bar.hidden = false;
    bar.style.left = Math.max(8, r.left + r.width / 2 - bar.offsetWidth / 2) + "px"; bar.style.top = Math.max(60, r.top - 44) + "px";
  }
  $$("#xdImgBar button").forEach((b) => (b.onclick = () => {
    if (!curImg) return;
    if (b.dataset.w) curImg.setAttribute("width", b.dataset.w);
    if (b.dataset.al) { const p = curImg.closest("p") || curImg.parentElement; if (p && p !== body) p.style.textAlign = b.dataset.al; }
    if (b.dataset.del !== undefined) { curImg.remove(); curImg = null; }
    dirty(); imageBar(curImg);
  }));
  scrollEl.addEventListener("scroll", () => { if (curImg) imageBar(curImg); tableBar(); }, { passive: true });
  function tableBar() {
    const td = closest("td,th"), bar = $("#xdTableBar");
    $$("td.on,th.on", body).forEach((x) => x !== td && x.classList.remove("on"));
    if (!td || RO) { bar.hidden = true; return; }
    const t = td.closest("table"), r = t.getBoundingClientRect();
    bar.hidden = false; bar.style.left = Math.max(8, r.left) + "px"; bar.style.top = Math.max(60, r.top - 42) + "px";
  }
  function cellMove(d) {
    const td = closest("td,th"); if (!td) return;
    const all = $$("td,th", td.closest("table")); let i = all.indexOf(td) + d;
    if (i >= all.length) { tableAct("rowBelow"); i = all.length; }
    const next = $$("td,th", td.closest("table"))[Math.max(0, i)];
    const r = document.createRange(); r.selectNodeContents(next); const s = sel(); s.removeAllRanges(); s.addRange(r);
  }
  function tableAct(a) {
    back();
    const td = closest("td,th"); if (!td) return;
    const tr = td.parentElement, table = td.closest("table"), ci = Array.from(tr.children).indexOf(td);
    const rows = $$("tr", table);
    if (a === "rowAbove" || a === "rowBelow") { const n = document.createElement("tr"); n.innerHTML = "<td><br></td>".repeat(tr.children.length); if (tr.parentElement.tagName === "THEAD" && a === "rowBelow") { let tb = $("tbody", table); if (!tb) { tb = document.createElement("tbody"); table.appendChild(tb); } tb.prepend(n); } else tr.parentElement.insertBefore(n, a === "rowAbove" ? tr : tr.nextSibling); }
    if (a === "colLeft" || a === "colRight") rows.forEach((r) => { const c = document.createElement(r.parentElement.tagName === "THEAD" ? "th" : "td"); c.innerHTML = "<br>"; const ref = r.children[ci]; r.insertBefore(c, a === "colLeft" ? ref : ref ? ref.nextSibling : null); });
    if (a === "delRow") { tr.remove(); if (!$$("tr", table).length) table.remove(); }
    if (a === "delCol") { rows.forEach((r) => r.children[ci] && r.children[ci].remove()); if (!$("td,th", table)) table.remove(); }
    if (a === "del") table.remove();
    if (a === "head") {
      let th = $("thead", table);
      if (th) { const tb = $("tbody", table) || table.appendChild(document.createElement("tbody")); $$("tr", th).reverse().forEach((r) => { $$("th", r).forEach((c) => { const d = document.createElement("td"); d.innerHTML = c.innerHTML; c.replaceWith(d); }); tb.prepend(r); }); th.remove(); }
      else { th = document.createElement("thead"); const first = rows[0]; $$("td", first).forEach((c) => { const h = document.createElement("th"); h.innerHTML = c.innerHTML; c.replaceWith(h); }); th.appendChild(first); table.prepend(th); }
    }
    if (a === "shade") { const cs = ["#f1f5f9", "#dcfce7", "#fef3c7", "#fee2e2", "#dbeafe", ""]; const cur = td.style.backgroundColor; const i = cs.findIndex((c) => c && cur && getComputedStyle(Object.assign(document.createElement("i"), { style: `color:${c}` })).color === cur); td.style.backgroundColor = cs[(i + 1) % cs.length]; if (!td.getAttribute("style")) td.removeAttribute("style"); }
    if (a === "style") return X.tableLook(table); if (a === "sort") return X.sortTable(table, ci);
    if (a === "sum") {
      let total = 0, n = 0;
      $$("tbody tr", table).forEach((r) => { const c = r.children[ci]; if (!c || c === td) return; const v = parseFloat((c.textContent || "").replace(/[^\d.-]/g, "")); if (!isNaN(v)) { total += v; n++; } });
      if (!n) return OX.toast("No numbers above in this column");
      td.textContent = total.toLocaleString(undefined, { maximumFractionDigits: 2 });
    }
    dirty(); tableBar();
  }
  $$("#xdTableBar button").forEach((b) => { b.onmousedown = (e) => e.preventDefault(); b.onclick = () => tableAct(b.dataset.t); });

  // ───────────────────────── outline ─────────────────────────
  let olT = 0;
  function outline() {
    clearTimeout(olT);
    olT = setTimeout(() => {
      if ($("#xdOutline").hidden) return;
      const hs = $$("h1,h2,h3", body);
      $("#xdOutlineList").innerHTML = hs.length ? hs.map((h, i) => `<a href="#" class="l${h.tagName[1]}" data-i="${i}">${esc(h.textContent.trim() || "(empty)")}</a>`).join("") : `<div class="small text-muted">Headings show here. Use the Style box (or type “# ”) to make one.</div>`;
      $$("#xdOutlineList a").forEach((a) => (a.onclick = (e) => { e.preventDefault(); hs[+a.dataset.i].scrollIntoView({ behavior: "smooth", block: "start" }); }));
    }, 200);
  }

  // ───────────────────────── side panel: find, merge ─────────────────────────
  function openSide(kind) {
    side.hidden = false;
    const head = (i, t) => `<h6><i class="bi ${i}"></i> ${t}<button class="btn-close btn-sm ms-auto" data-close></button></h6>`;
    if (kind === "find") {
      side.innerHTML = head("bi-search", "Find and replace") + `
        <input class="form-control form-control-sm mb-2" id="xdQ" placeholder="Find…"><input class="form-control form-control-sm mb-2" id="xdR" placeholder="Replace with…" ${RO ? "disabled" : ""}>
        <label class="small"><input type="checkbox" id="xdCase"> Match case</label>
        <div class="d-flex gap-2 mt-2"><button class="btn btn-sm btn-primary" id="xdNext">Find next</button><button class="btn btn-sm btn-light" id="xdRep" ${RO ? "disabled" : ""}>Replace</button><button class="btn btn-sm btn-light" id="xdAll" ${RO ? "disabled" : ""}>Replace all</button></div>
        <div class="small text-muted mt-2" id="xdFound"></div>`;
      const q = $("#xdQ"); setTimeout(() => q.focus(), 30);
      const s = sel(); if (!s.isCollapsed && body.contains(s.anchorNode)) q.value = String(s).slice(0, 80);
      $("#xdNext").onclick = () => findNext(); q.onkeydown = (e) => { if (e.key === "Enter") findNext(); };
      $("#xdRep").onclick = () => { const s2 = sel(); if (!s2.isCollapsed && matches(String(s2))) { document.execCommand("insertText", false, $("#xdR").value); dirty(); } findNext(); };
      $("#xdAll").onclick = replaceAll;
    } else if (kind === "merge") mergePanel(head);
    const c = $("[data-close]", side); if (c) c.onclick = () => (side.hidden = true);
  }
  const matches = (t) => ($("#xdCase").checked ? t === $("#xdQ").value : t.toLowerCase() === $("#xdQ").value.toLowerCase());
  function textNodes() { const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT); const out = []; let n; while ((n = w.nextNode())) out.push(n); return out; }
  function findNext() {
    const q = $("#xdQ").value; if (!q) return;
    const cs = $("#xdCase").checked, nodes = textNodes(), s = sel();
    let startNode = s.rangeCount ? s.getRangeAt(0).endContainer : null, startOff = s.rangeCount ? s.getRangeAt(0).endOffset : 0;
    let passed = !startNode || !body.contains(startNode) || startNode.nodeType !== 3;
    for (let round = 0; round < 2; round++) for (const n of nodes) {
      const t = cs ? n.textContent : n.textContent.toLowerCase(), qq = cs ? q : q.toLowerCase();
      let from = 0;
      if (!passed) { if (n === startNode) { passed = true; from = startOff; } else continue; }
      const i = t.indexOf(qq, from);
      if (i >= 0) { const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + q.length); s.removeAllRanges(); s.addRange(r); n.parentElement.scrollIntoView({ block: "center" }); keep(); $("#xdFound").textContent = ""; return; }
      if (round === 1 && n === startNode) break;
    }
    $("#xdFound").textContent = `“${q}” is not in the document.`;
  }
  function replaceAll() {
    const q = $("#xdQ").value, rep = $("#xdR").value; if (!q) return;
    const re = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), $("#xdCase").checked ? "g" : "gi");
    let n = 0;
    textNodes().forEach((t) => { const m = t.textContent.match(re); if (m) { n += m.length; t.textContent = t.textContent.replace(re, rep); } });
    dirty(); $("#xdFound").textContent = `Replaced ${n} time${n === 1 ? "" : "s"}.`;
  }
  let mergeSrc = null;
  function mergePanel(head) {
    const fields = Array.from(new Set((body.innerText.match(/\{\{\s*([^{}]{1,60}?)\s*\}\}/g) || []).map((x) => x.replace(/[{}]/g, "").trim())));
    side.innerHTML = head("bi-envelope-paper", "Mail merge") + `
      <p class="small text-muted">Write the letter once with fields like <code>{{Name}}</code>, choose a spreadsheet whose first row has the same names, and get one PDF with a page for every row — certificates, letters, receipts, vouchers.</p>
      <div class="mb-2"><b class="small">1. Fields in this document</b><div class="small mt-1">${fields.length ? fields.map((f) => `<span class="badge text-bg-light border me-1">{{${esc(f)}}}</span>`).join("") : `<span class="text-muted">None yet — insert them below after choosing a spreadsheet.</span>`}</div></div>
      <div class="mb-2"><b class="small">2. The spreadsheet</b><div class="d-flex gap-2 align-items-center mt-1"><button class="btn btn-sm btn-light" id="xdPickSrc"><i class="bi bi-table"></i> Choose…</button><span class="small text-truncate" id="xdSrcName">${mergeSrc ? esc(mergeSrc.name) : ""}</span></div>
        <div id="xdSrcFields" class="mt-2"></div></div>
      <div><b class="small">3. Make it</b><div class="mt-1"><button class="btn btn-sm btn-primary w-100" id="xdMergeGo" ${mergeSrc ? "" : "disabled"}><i class="bi bi-file-earmark-pdf"></i> Make the merged PDF</button></div></div>`;
    $("#xdPickSrc").onclick = async () => {
      const got = await OX.pick({ kinds: "sheet", title: "Choose the spreadsheet with the names", upload: true, accept: ".xlsx,.csv,.ods" });
      if (!got[0]) return; mergeSrc = got[0]; mergePanel(head); loadFields();
    };
    if (mergeSrc) loadFields();
    $("#xdMergeGo").onclick = async () => {
      const b = $("#xdMergeGo"); b.disabled = true; b.innerHTML = `<span class="spinner-border spinner-border-sm"></span> Making the pages…`;
      try {
        const d = await OX.api(`/files/office/api/${FID}/merge/`, { source: mergeSrc.id, content: current() });
        OX.toast(`Made <b>${esc(d.file.name)}</b> — ${d.count} cop${d.count === 1 ? "y" : "ies"}. <a href="/files/pdf/?file=${d.file.id}">Open it</a>`, "ok", 9000);
      } catch (e) { OX.fail(e); }
      b.disabled = false; b.innerHTML = `<i class="bi bi-file-earmark-pdf"></i> Make the merged PDF`;
    };
    const c = $("[data-close]", side); if (c) c.onclick = () => (side.hidden = true);
  }
  async function loadFields() {
    const host = $("#xdSrcFields"); if (!host || !mergeSrc) return;
    try {
      const d = await OX.api(`/files/office/api/fields/?file=${mergeSrc.id}`);
      host.innerHTML = `<div class="small text-muted mb-1">${d.rows} row${d.rows === 1 ? "" : "s"}. Click a name to put it where the cursor is:</div>` +
        d.fields.map((f, i) => `<button class="btn btn-sm btn-outline-secondary me-1 mb-1" data-f="${esc(f)}" title="First row: ${esc(d.sample[i] || "")}">{{${esc(f)}}}</button>`).join("");
      $$("[data-f]", host).forEach((b) => { b.onmousedown = (e) => e.preventDefault(); b.onclick = () => { if (RO) return; insertHTML(esc(`{{${b.dataset.f}}}`)); }; });
    } catch (e) { host.innerHTML = `<div class="small text-danger">${esc(e.message)}</div>`; }
  }

  // ───────────────────────── read aloud ─────────────────────────
  function speak() {
    const btn = $('[data-c="speak"]');
    if (!("speechSynthesis" in window)) return OX.toast("This browser cannot read aloud.");
    if (speechSynthesis.speaking) { speechSynthesis.cancel(); btn.classList.remove("on"); return; }
    const s = sel(), text = !s.isCollapsed && body.contains(s.anchorNode) ? String(s) : body.innerText;
    if (!text.trim()) return;
    const parts = text.match(/[^.!?\n]+[.!?\n]*/g) || [text];
    btn.classList.add("on");
    parts.forEach((p, i) => { const u = new SpeechSynthesisUtterance(p); u.rate = 1; if (i === parts.length - 1) u.onend = () => btn.classList.remove("on"); speechSynthesis.speak(u); });
  }

  // ───────────────────────── page setup and menus ─────────────────────────
  async function pageSetup() {
    const pg = doc.page;
    const r = await OX.dialog({ title: "Page setup", icon: "bi-file-earmark-ruled",
      body: `<div class="row g-2"><div class="col-6"><label class="small">Paper<select class="form-select form-select-sm" name="size"><option value="A4">A4</option><option value="letter" ${pg.size === "letter" ? "selected" : ""}>Letter</option></select></label></div>
        <div class="col-6"><label class="small">Orientation<select class="form-select form-select-sm" name="orient"><option value="portrait">Portrait</option><option value="landscape" ${pg.orient === "landscape" ? "selected" : ""}>Landscape</option></select></label></div>
        <div class="col-6"><label class="small">Margins<select class="form-select form-select-sm" name="margin">${[[12, "Narrow"], [20, "Normal"], [25, "Moderate"], [30, "Wide"]].map(([v, l]) => `<option value="${v}" ${+pg.margin === v ? "selected" : ""}>${l} (${v} mm)</option>`).join("")}</select></label></div>
        <div class="col-6 d-flex align-items-end"><label class="small w-100">Page numbers<select class="form-select form-select-sm" name="numbers"><option value="yes">1, 2, 3</option><option value="of" ${doc.numbers === "of" ? "selected" : ""}>Page 1 of 9</option><option value="no" ${doc.numbers === false ? "selected" : ""}>None</option></select></label></div>
        <div class="col-12"><label class="small w-100">Watermark on every page<input class="form-control form-control-sm" name="mark" maxlength="40" value="${esc(doc.mark || "")}" placeholder="DRAFT, CONFIDENTIAL, COPY …"></label></div></div>`,
      buttons: [{ label: "Cancel", value: false }, { label: "Apply", value: true, cls: "btn-primary" }] });
    if (!r || !r.value || RO) return;
    doc.page = { size: r.form.size, orient: r.form.orient, margin: +r.form.margin }; doc.numbers = { yes: true, no: false, of: "of" }[r.form.numbers]; doc.mark = r.form.mark.trim();
    applyPage(); dirty();
  }
  async function sendToSign() {
    const t = OX.toast(`<span class="spinner-border spinner-border-sm"></span> Making the PDF…`, "", 60000);
    try {
      const r = await fetch(`/files/office/api/${FID}/export/pdf/?save=1`, { method: "POST", headers: { "X-CSRFToken": OX.csrf(), "Content-Type": "application/json" }, body: JSON.stringify({ content: current() }) });
      const d = await r.json(); if (!r.ok) throw new Error(d.error || "The PDF could not be made.");
      location.href = `/files/sign/new/?file=${d.file.id}`;
    } catch (e) { OX.fail(e); }
    t.remove();
  }
  function toc() {
    const hs = $$("h1,h2,h3", body).filter((h) => h.textContent.trim());
    if (!hs.length) return OX.toast("Add some headings first (Style box, or type “## ”)");
    insertHTML(`<h2>Contents</h2><ul>${hs.map((h) => `<li${h.tagName === "H3" ? ' style="margin-left:24px"' : ""}>${esc(h.textContent.trim())}</li>`).join("")}</ul><p><br></p>`);
  }
  const getContent = () => current();
  $("#oxExport").onclick = (e) => OX.exportMenu(e.currentTarget, FID, ["pdf", "docx", "md", "html", "txt"], getContent);
  $("#oxHelp").onclick = () => OX.dialog({ title: "Docs — help and tips", icon: "bi-life-preserver", wide: true, buttons: [{ label: "Close", value: true, cls: "btn-primary" }],
    body: `<div class="row g-3 small"><div class="col-md-6"><b>Write faster</b><ul class="mb-2">
      <li>Type <span class="ox-kbd">/</span> on an empty line for headings, lists, tables, pictures, callouts…</li>
      <li><span class="ox-kbd"># </span> title, <span class="ox-kbd">## </span> heading, <span class="ox-kbd">- </span> bullets, <span class="ox-kbd">1. </span> numbers, <span class="ox-kbd">[] </span> to-do, <span class="ox-kbd">&gt; </span> quote, <span class="ox-kbd">---</span> line</li>
      <li>Paste or drop pictures straight in.</li><li>In a table, <span class="ox-kbd">Tab</span> goes to the next cell (and adds a row at the end).</li></ul>
      <b>Mail merge</b><p>Write <code>{{Name}}</code>, <code>{{Amount}}</code>… then press <i class="bi bi-envelope-paper"></i> Merge and choose a spreadsheet with those names in its first row. You get one PDF with a page for each row.</p></div>
      <div class="col-md-6"><b>Keyboard</b><table class="table table-sm"><tbody>${[["Ctrl+B / I / U", "Bold / italic / underline"], ["Ctrl+K", "Link"], ["Ctrl+Alt+1…4", "Headings"], ["Ctrl+Alt+0", "Normal text"], ["Ctrl+Enter", "Page break"], ["Ctrl+F", "Find and replace"], ["Ctrl+P", "PDF to print"], ["Ctrl+Z / Ctrl+Y", "Undo / redo"]].map(([k, v]) => `<tr><td><span class="ox-kbd">${k}</span></td><td>${v}</td></tr>`).join("")}</tbody></table>
      <b>Sign it</b><p>File › Send for signing makes a PDF and opens EasySign with it.</p></div></div>` });
  const MENUS = {
    File: () => [{ label: "New document", icon: "bi-file-earmark-plus", on: () => newDoc() }, { label: "Make a copy", icon: "bi-files", on: saveCopy }, { label: "Keep as my template", icon: "bi-bookmark-heart", on: () => X.template() },
      { label: "Download as Word", icon: "bi-file-earmark-word", on: () => OX.exportNow(FID, "docx", getContent, false) },
      { label: "Download as PDF", icon: "bi-file-earmark-pdf", on: () => OX.exportNow(FID, "pdf", getContent, false) },
      { label: "Save a PDF next to it", icon: "bi-folder-plus", on: () => OX.exportNow(FID, "pdf", getContent, true) },
      { label: "Send for signing (EasySign)", icon: "bi-pen", on: sendToSign }, { label: "Mail merge", icon: "bi-envelope-paper", on: () => openSide("merge") },
      { label: "Page setup", icon: "bi-file-earmark-ruled", on: pageSetup }, { label: "Print", icon: "bi-printer", kbd: "Ctrl+P", on: () => window.print() }, { sep: 1 },
      { label: "Version history (in Files)", icon: "bi-clock-history", on: () => window.open(`/files/f/${B.file.folder}/?details=${FID}`, "_blank") },
      { label: "Office home", icon: "bi-grid", on: () => (location.href = "/files/office/") }],
    Edit: () => [{ label: "Undo", icon: "bi-arrow-counterclockwise", kbd: "Ctrl+Z", on: () => exec("undo") }, { label: "Redo", icon: "bi-arrow-clockwise", kbd: "Ctrl+Y", on: () => exec("redo") },
      { sep: 1 }, { label: "Find and replace", icon: "bi-search", kbd: "Ctrl+F", on: () => openSide("find") }, { label: "Select all", icon: "bi-check-all", kbd: "Ctrl+A", on: () => { body.focus(); document.execCommand("selectAll"); } }],
    Insert: () => [{ label: "Write with AI", icon: "bi-magic", kbd: "Ctrl+J", on: () => OXPEN.open() }, { label: "Ready pieces", icon: "bi-columns-gap", on: () => X.blocks() }, { label: "Footnote", icon: "bi-superscript", on: () => X.note() }, { sep: 1 }, { label: "Table", icon: "bi-table", on: () => tableMenu($('[data-c="table"]')) }, { label: "Picture", icon: "bi-image", on: picture }, { label: "Link", icon: "bi-link-45deg", kbd: "Ctrl+K", on: link },
      { label: "Callout box", icon: "bi-chat-square-text", on: () => { keep(); callout(""); } }, { label: "To-do list", icon: "bi-check2-square", on: checklist },
      { label: "Line", icon: "bi-hr", on: CMDS.hr }, { label: "Page break", icon: "bi-file-break", kbd: "Ctrl+Enter", on: CMDS.pb },
      { label: "Table of contents", icon: "bi-list-nested", on: toc }, { label: "Today's date", icon: "bi-calendar-event", on: () => insertHTML(esc(new Date().toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }))) },
      { label: "Mail-merge field", icon: "bi-braces", on: () => openSide("merge") },
      { label: "Symbol", icon: "bi-asterisk", on: () => { keep(); OX.menu($('[data-m="Insert"]'), ["©", "®", "™", "€", "£", "$", "✓", "✗", "→", "←", "•", "°", "±", "×", "÷", "½", "¼", "…", "–", "—"].map((c) => ({ label: c, on: () => insertHTML(c) }))); } }],
    Format: () => [{ label: "Look of the document", icon: "bi-palette", on: () => X.look() }, { label: "Format it for me (AI)", icon: "bi-magic", on: () => OXPEN.open("format") }, { label: "Space between lines", icon: "bi-arrows-expand", on: () => X.lines($('[data-m="Format"]')) },
      { label: "UPPER, lower, Title case", icon: "bi-type", on: () => X.letters($('[data-m="Format"]')) }, { sep: 1 }, { label: "Bold", icon: "bi-type-bold", kbd: "Ctrl+B", on: CMDS.bold }, { label: "Italic", icon: "bi-type-italic", kbd: "Ctrl+I", on: CMDS.italic },
      { label: "Superscript", icon: "bi-superscript", on: () => exec("superscript") }, { label: "Subscript", icon: "bi-subscript", on: () => exec("subscript") },
      { sep: 1 }, ...[["Title", "h1"], ["Heading", "h2"], ["Subheading", "h3"], ["Normal text", "p"]].map(([l, t]) => ({ label: l, on: () => { back(); document.execCommand("formatBlock", false, t); dirty(); } })),
      { sep: 1 }, { label: "Clear formatting", icon: "bi-eraser", on: CMDS.removeFormat }, { label: "Page setup", icon: "bi-file-earmark-ruled", on: pageSetup }],
    Tools: () => [{ label: "Calm: only the page", icon: "bi-moon-stars", kbd: "F9", on: () => X.calm() }, { label: "Word goal", icon: "bi-bullseye", on: () => X.goal() }, { label: "Word count", icon: "bi-123", on: () => { count(); OX.toast($("#xdCount").textContent); } }, { label: "Outline", icon: "bi-list-nested", on: CMDS.outline },
      { label: "Read aloud", icon: "bi-volume-up", on: speak }, { label: "Mail merge", icon: "bi-envelope-paper", on: () => openSide("merge") },
      { label: "Send for signing", icon: "bi-pen", on: sendToSign }],
  };
  $("#oxMenus").innerHTML = Object.keys(MENUS).map((k) => `<button data-m="${k}">${k}</button>`).join("");
  $$("#oxMenus [data-m]").forEach((b) => { b.onmousedown = (e) => { keep(); e.preventDefault(); }; b.onclick = () => OX.menu(b, MENUS[b.dataset.m]()); });
  async function newDoc() { try { const d = await OX.api("/files/office/api/new/", { kind: "doc", folder: B.file.folder }); window.open(d.url, "_blank"); } catch (e) { OX.fail(e); } }
  OX.keys({ "!ctrl+s": () => saver.now(), "!ctrl+f": () => openSide("find"), "!ctrl+h": () => openSide("find"), "!ctrl+p": () => { OX.exportNow(FID, "pdf", getContent, false); }, "!ctrl+j": () => window.OXPEN && OXPEN.open(), "!f9": () => X.calm(), "f1": () => $("#oxHelp").click() });

  // ───────────────────────── start ─────────────────────────
  body.innerHTML = clean(doc.html || "<p><br></p>") || "<p><br></p>";
  // an empty paragraph or heading needs a <br>, or the caret cannot go into it
  $$("p,h1,h2,h3,h4,li,td,th,blockquote", body).forEach((n) => { if (!n.childNodes.length) n.appendChild(document.createElement("br")); });
  body.contentEditable = RO ? "false" : "true";
  if (RO) { $$("#xdHeader,#xdFooter").forEach((x) => (x.readOnly = true)); $$("#xdTools .ox-tb").forEach((b) => { if (!["outline", "find", "speak"].includes(b.dataset.c)) b.disabled = true; }); $$("#xdTools select").forEach((s) => (s.disabled = true)); }
  try { document.execCommand("defaultParagraphSeparator", false, "p"); } catch (e) { /* */ }
  applyPage(); outline();
  new ResizeObserver(breaks).observe(body);
  if (!RO) { body.focus(); const first = body.querySelector("h1,p"); if (first && !first.textContent.trim()) { const r = document.createRange(); r.selectNodeContents(first); r.collapse(true); sel().removeAllRanges(); sel().addRange(r); } }
  document.title = B.file.name.replace(/\.ehdoc$/i, "") + " · Docs";
  // Easy beside the document: save first, then show what he changed (going back is his own “take it back”)
  const flush = async () => { if (RO) return; if (saver.pending) await saver.now(); for (let i = 0; saver.pending && i < 60; i++) await new Promise((r) => setTimeout(r, 100)); if (saver.pending) throw new Error("This document could not be saved just now. Try again in a moment."); };
  const load = (content, rev) => { const at = (body.closest(".xd-scroll") || document.scrollingElement).scrollTop; ["look", "mark"].forEach((k) => { if (!(k in content)) delete doc[k]; }); Object.assign(doc, content); REV = rev; applyPage(); body.innerHTML = clean(content.html || "<p><br></p>") || "<p><br></p>"; $$("p,h1,h2,h3,h4,li,td,th,blockquote", body).forEach((n) => { if (!n.childNodes.length) n.appendChild(document.createElement("br")); }); breaks(); outline(); (body.closest(".xd-scroll") || document.scrollingElement).scrollTop = at; };
  Object.assign(X, { page: pageSetup, doc, body, RO, B, FID, $, $$, esc, sel, keep, back, dirty, insertHTML, wrapStyle, clean, current, applyPage, blockOf, closest, openSide, side, state, breaks, outline, getWords: () => (body.innerText.match(/[\p{L}\p{N}'’-]+/gu) || []).length });
  window.OXDOC = { more: X, hands: { RO, exec, back, keep, dirty, get range() { return saved; }, clear: () => exec("removeFormat"), block: (t) => { back(); document.execCommand("formatBlock", false, t); dirty(); state(); } }, body, current, clean, flush, load };
})();
