/* EasyOffice Slides: the presentation editor and the presenter (with a laser, notes, black screen, and the audience
   following on their phones through a QR code). Slides are drawn by slides-render.js (OXS). */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  const FID = B.file.id, RO = !B.can_edit;
  let REV = B.file.rev; window.EHSREV = (r) => { REV = r; };       // the desktop app sent what was written without the box
  const deck = Object.assign({ v: 1, themeName: "emerald", theme: {}, slides: [] }, B.content || {});
  if (!Array.isArray(deck.slides) || !deck.slides.length) deck.slides = [OXS.layout("title", deck)];
  deck.slides.forEach((s) => { s.id = s.id || OX.uid("s"); s.els = (s.els || []).map((e) => Object.assign({ id: OX.uid("e") }, e)); });
  let cur = 0, selId = null, editing = null, K = 1;
  const stage = $("#xpStage"), wrap = $("#xpWrap"), props = $("#xpProps"), notes = $("#xpNotes");
  const slide = () => deck.slides[cur];
  const elOf = (id) => slide().els.find((e) => e.id === id);
  const exact = () => OXH.on(deck);                      // drawn by Hanns' own code (slides-native.js)
  OXH.fallback = () => { $$(".oxs-native,.xp-sheet").forEach((f) => f.remove()); $("#xpList").classList.remove("exact"); draw(); thumbs(); };
  const n = (v, d) => (Number.isFinite(+v) ? +v : d || 0);

  // ───────────────────────── saving and undo ─────────────────────────
  const undo = [], redo = [];
  function snap() { undo.push(JSON.stringify(deck)); if (undo.length > 80) undo.shift(); redo.length = 0; }
  function restore(j) { const d = JSON.parse(j); deck.slides = d.slides; deck.themeName = d.themeName; deck.theme = d.theme; deck.transition = d.transition; deck.plain = d.plain; if (d.hanns) deck.hanns = d.hanns; cur = Math.min(cur, deck.slides.length - 1); selId = null; changed(); }
  const saver = OX.saver({ status: $("#oxSave"), delay: 1200,
    save: async () => {
      const body = { content: deck, rev: REV };
      const nm = $("#oxName").value.trim(); if (nm && nm !== B.file.name.replace(/\.ehslides$/i, "")) body.name = nm;
      const d = await OX.api(`/files/office/api/${FID}/`, body);
      REV = d.rev; B.file.name = d.file.name; document.title = d.file.name.replace(/\.ehslides$/i, "") + " · Slides";
    },
    conflict: (e) => OX.conflict(e, () => location.reload(), saveCopy) });
  async function saveCopy() { try { const d = await OX.api("/files/office/api/new/", { kind: "slides", folder: B.file.folder, name: B.file.name.replace(/\.ehslides$/i, "") + " (my copy)" }); await OX.api(`/files/office/api/${d.file.id}/`, { content: deck }); location.href = d.url; } catch (e) { OX.fail(e); } }
  let quiet = false;                                       // what comes from the box is not saved back
  function changed(keepThumbs) { draw(); if (!keepThumbs) thumbs(); else thumb(cur); panel(); if (!RO && !quiet) saver.dirty(); }
  $("#oxName").addEventListener("change", () => !RO && saver.now());

  // ───────────────────────── the stage ─────────────────────────
  function fit() {
    const r = wrap.getBoundingClientRect();
    K = Math.max(0.2, Math.min((r.width - 40) / OXS.W, (r.height - 40) / OXS.H));
    stage.style.width = OXS.W * K + "px"; stage.style.height = OXS.H * K + "px";
    draw();
  }
  new ResizeObserver(fit).observe(wrap);
  function draw() {
    if (editing) return;
    OXS.render(stage, slide(), deck, { width: OXS.W * K, ids: true });
    $$(".oxs-el", stage).forEach((el) => el.classList.toggle("on", el.dataset.id === selId));
    handles();
    notes.value = slide().notes || "";
  }
  function handles() {
    $$(".xp-handles,.xp-guide", stage).forEach((x) => x.remove());
    const e = selId && elOf(selId); if (!e || RO) return;
    const h = document.createElement("div"); h.className = "xp-handles";
    h.style.cssText = `left:${e.x * K}px;top:${e.y * K}px;width:${e.w * K}px;height:${e.h * K}px;${e.rot ? `transform:rotate(${e.rot}deg)` : ""}`;
    h.innerHTML = ["nw", "n", "ne", "e", "se", "s", "sw", "w", "rot"].map((k) => `<i data-h="${k}"></i>`).join("");
    stage.appendChild(h);
  }

  // ───────────────────────── moving, resizing, rotating (with guides) ─────────────────────────
  stage.addEventListener("pointerdown", (ev) => {
    if (RO) { return; }
    const hd = ev.target.closest(".xp-handles i"), elx = ev.target.closest(".oxs-el");
    if (editing) { if (elx && elx.dataset.id === editing) return; stopEdit(); }
    if (hd) return drag(ev, elOf(selId), hd.dataset.h);
    if (!elx) { selId = null; draw(); panel(); return; }
    selId = elx.dataset.id; $$(".oxs-el", stage).forEach((x) => x.classList.toggle("on", x.dataset.id === selId)); handles(); panel();
    drag(ev, elOf(selId), "move");
  });
  stage.addEventListener("dblclick", (ev) => {
    const elx = ev.target.closest(".oxs-el"); if (!elx || RO) return;
    const e = elOf(elx.dataset.id);
    if (e.type === "text") startEdit(e);
    else if (e.type === "shape") { OX.ask("Text in the shape", "Text", e.text || "").then((t) => { if (t !== null) { snap(); e.text = t.slice(0, 200); changed(true); } }); }
    else if (e.type === "chart" || e.type === "table" || e.type === "qr") panel(true);
    else if (e.type === "image") replacePicture(e);
  });
  function drag(ev, e, mode) {
    if (!e) return;
    ev.preventDefault();
    const x0 = ev.clientX, y0 = ev.clientY, a = { x: e.x, y: e.y, w: e.w, h: e.h, rot: e.rot || 0 };
    let moved = false; const keepRatio = e.type === "image" || e.type === "qr";
    const others = slide().els.filter((o) => o.id !== e.id);
    const xs = [0, OXS.W / 2, OXS.W].concat(...others.map((o) => [o.x, o.x + o.w / 2, o.x + o.w])), ys = [0, OXS.H / 2, OXS.H].concat(...others.map((o) => [o.y, o.y + o.h / 2, o.y + o.h]));
    const mv = (m) => {
      const dx = (m.clientX - x0) / K, dy = (m.clientY - y0) / K;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 2) return;
      if (!moved) { snap(); moved = true; }
      $$(".xp-guide", stage).forEach((g) => g.remove());
      if (mode === "move") {
        let nx = a.x + dx, ny = a.y + dy;
        if (!m.altKey) {
          const sx = snapTo([nx, nx + e.w / 2, nx + e.w], xs), sy = snapTo([ny, ny + e.h / 2, ny + e.h], ys);
          if (sx) { nx += sx.d; guide("v", sx.at); } if (sy) { ny += sy.d; guide("h", sy.at); }
        }
        e.x = Math.round(nx); e.y = Math.round(ny);
      } else if (mode === "rot") {
        const r = stage.getBoundingClientRect(), cx = r.left + (e.x + e.w / 2) * K, cy = r.top + (e.y + e.h / 2) * K;
        let ang = Math.atan2(m.clientY - cy, m.clientX - cx) * 180 / Math.PI + 90;
        if (!m.shiftKey) { const s = Math.round(ang / 15) * 15; if (Math.abs(s - ang) < 4) ang = s; }
        e.rot = Math.round(((ang % 360) + 360) % 360); if (e.rot === 0) delete e.rot;
      } else {
        let { x, y, w, h } = a;
        if (mode.includes("e")) w = Math.max(20, a.w + dx); if (mode.includes("s")) h = Math.max(14, a.h + dy);
        if (mode.includes("w")) { w = Math.max(20, a.w - dx); x = a.x + a.w - w; } if (mode.includes("n")) { h = Math.max(14, a.h - dy); y = a.y + a.h - h; }
        if ((keepRatio || m.shiftKey) && mode.length === 2) { const r = a.w / a.h; if (w / h > r) w = h * r; else h = w / r; if (mode.includes("w")) x = a.x + a.w - w; if (mode.includes("n")) y = a.y + a.h - h; }
        Object.assign(e, { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) });
      }
      const node = stage.querySelector(`.oxs-el[data-id="${e.id}"]`);
      if (node) { node.style.left = e.x + "px"; node.style.top = e.y + "px"; node.style.width = e.w + "px"; node.style.height = e.h + "px"; node.style.transform = e.rot ? `rotate(${e.rot}deg)` : ""; }
      handles(); if (exact()) OXH.move(stage, e);
    };
    const up = () => {
      document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up);
      $$(".xp-guide", stage).forEach((g) => g.remove());
      if (moved) { if (e.type === "chart" && mode !== "move") draw(); changed(true); }
    };
    document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
  }
  function snapTo(mine, lines) {
    let best = null;
    for (const m of mine) for (const l of lines) { const d = l - m; if (Math.abs(d) <= 6 / K && (!best || Math.abs(d) < Math.abs(best.d))) best = { d, at: l }; }
    return best;
  }
  function guide(dir, at) {
    const g = document.createElement("div"); g.className = "xp-guide";
    g.style.cssText = dir === "v" ? `left:${at * K}px;top:0;width:1px;height:100%` : `top:${at * K}px;left:0;height:1px;width:100%`;
    stage.appendChild(g);
  }

  // ───────────────────────── editing text ─────────────────────────
  let tools = null;
  function startEdit(e) {
    editing = e.id; selId = e.id;
    const node = stage.querySelector(`.oxs-el[data-id="${e.id}"]`), tx = node.querySelector(".oxs-tx");
    if (exact()) OXH.hide(stage, e.id);
    node.classList.add("editing"); $$(".xp-handles", stage).forEach((x) => x.remove());
    tx.contentEditable = "true"; tx.focus(); tx._was = tx.innerHTML;
    const r = document.createRange(); r.selectNodeContents(tx); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    tools = document.createElement("div"); tools.className = "xp-texttools";
    tools.innerHTML = [["bold", "bi-type-bold"], ["italic", "bi-type-italic"], ["underline", "bi-type-underline"], ["insertUnorderedList", "bi-list-ul"], ["insertOrderedList", "bi-list-ol"],
      ["justifyLeft", "bi-text-left"], ["justifyCenter", "bi-text-center"], ["justifyRight", "bi-text-right"], ["smaller", "bi-dash-lg"], ["bigger", "bi-plus-lg"], ["accent", "bi-droplet-half"]]
      .map(([c, i]) => `<button data-t="${c}" title="${c}"><i class="bi ${i}"></i></button>`).join("");
    stage.appendChild(tools);
    tools.style.left = Math.max(0, e.x * K) + "px"; tools.style.top = Math.max(-38, e.y * K - 40) + "px";
    $$("button", tools).forEach((b) => {
      b.onmousedown = (ev) => ev.preventDefault();
      b.onclick = () => {
        const c = b.dataset.t;
        if (c === "smaller" || c === "bigger") { e.style = e.style || {}; e.style.size = Math.max(8, Math.min(200, n(e.style.size, 24) + (c === "bigger" ? 4 : -4))); node.style.fontSize = e.style.size + "px"; return; }
        if (c === "accent") { document.execCommand("styleWithCSS", false, true); document.execCommand("foreColor", false, OXS.theme(deck).accent); return; }
        if (c.startsWith("justify")) { e.style = e.style || {}; e.style.align = { justifyLeft: "left", justifyCenter: "center", justifyRight: "right" }[c]; node.style.textAlign = e.style.align; return; }
        document.execCommand(c);
      };
    });
  }
  function stopEdit() {
    if (!editing) return;
    const e = elOf(editing), node = stage.querySelector(`.oxs-el[data-id="${editing}"]`);
    editing = null; if (tools) { tools.remove(); tools = null; }
    if (e && node) { const tx = node.querySelector(".oxs-tx"), html = tx.innerHTML; if (html !== tx._was) { snap(); e.html = html; } }
    changed(true);
  }
  document.addEventListener("pointerdown", (ev) => { if (editing && !ev.target.closest(".xp-stage") && !ev.target.closest(".xp-texttools")) stopEdit(); });

  // ───────────────────────── adding things ─────────────────────────
  function add(e) {
    if (RO) return;
    snap(); e.id = OX.uid("e"); slide().els.push(e); selId = e.id; changed(true);
    if (e.type === "text") setTimeout(() => startEdit(e), 30);
  }
  function addText() { add({ type: "text", x: 200, y: 220, w: 560, h: 80, html: "<p>Your text</p>", style: { size: 28 } }); }
  function addShape(kind) {
    const sq = ["ellipse", "star", "triangle", "diamond", "hexagon", "heart", "plus"].includes(kind);
    add({ type: "shape", shape: kind, x: 380, y: 170, w: sq ? 200 : kind === "line" ? 300 : 260, h: sq ? 200 : kind === "line" ? 4 : 140, fill: kind === "line" ? "" : "", sw: kind === "line" ? 4 : 0 });
  }
  async function addPicture() {
    const url = await OX.picture(); if (!url) return;
    const img = new Image(); img.src = url;
    await img.decode().catch(() => {});
    const r = img.naturalWidth && img.naturalHeight ? img.naturalWidth / img.naturalHeight : 4 / 3;
    let w = 520, h = w / r; if (h > 400) { h = 400; w = h * r; }
    add({ type: "image", src: url, x: Math.round((OXS.W - w) / 2), y: Math.round((OXS.H - h) / 2 + 20), w: Math.round(w), h: Math.round(h), fit: "contain" });
  }
  async function replacePicture(e) { const url = await OX.picture(); if (url) { snap(); e.src = url; changed(true); } }
  function addChart() { add({ type: "chart", x: 140, y: 110, w: 680, h: 380, chart: { type: "column", title: "", cats: ["Jan", "Feb", "Mar", "Apr"], series: [["Sales", [120, 190, 260, 340]]] } }); panel(true); }
  function addTable() { add({ type: "table", x: 120, y: 130, w: 720, h: 220, rows: [["Name", "Value"], ["One", "1"], ["Two", "2"]], style: { size: 18 } }); panel(true); }
  async function addQR() { const t = await OX.ask("QR code", "A link or any text people should get by scanning", "https://"); if (t) add({ type: "qr", text: t.slice(0, 600), x: 360, y: 150, w: 240, h: 240 }); }
  const SAMPLES = B.samples || [];
  const fresh = (x) => Object.assign(JSON.parse(JSON.stringify(x)), { id: OX.uid("s"), els: x.els.map((e) => Object.assign({}, e, { id: OX.uid("e") })) });
  function newFrom(x) { if (RO) return; snap(); deck.slides.splice(cur + 1, 0, fresh(x)); cur++; selId = null; changed(); scrollThumb(); }
  function newSlide(kind) { if (RO) return; snap(); deck.slides.splice(cur + 1, 0, OXS.layout(kind, deck)); cur++; selId = null; changed(); scrollThumb(); }
  function shapeMenu(anchor) { OX.menu(anchor, [["rect", "Rectangle", "bi-square"], ["round", "Rounded", "bi-app"], ["ellipse", "Circle", "bi-circle"], ["triangle", "Triangle", "bi-triangle"], ["arrow", "Arrow", "bi-arrow-right-square"], ["star", "Star", "bi-star"], ["line", "Line", "bi-slash-lg"], ["diamond", "Diamond", "bi-diamond"], ["hexagon", "Hexagon", "bi-hexagon"], ["pentagon", "Signpost", "bi-signpost"], ["chevron", "Chevron", "bi-chevron-right"], ["speech", "Speech bubble", "bi-chat-square"], ["heart", "Heart", "bi-heart"], ["plus", "Plus", "bi-plus-lg"]].map(([k, l, i]) => ({ label: l, icon: i, on: () => addShape(k) }))); }
  function layoutMenu(anchor) {
    const m = OX.menu(anchor, [{ head: "New slide" }]);
    const g = document.createElement("div"); g.className = "xp-layouts";
    g.innerHTML = SAMPLES.map((x, i) => `<button class="pic" data-x="${i}"><div class="t"></div>${esc(x.name)}</button>`).join("") + OXS.LAYOUTS.map(([k, l]) => `<button class="pic" data-k="${k}"><div class="t"></div>${l}</button>`).join("");
    m.appendChild(g); $$("button", g).forEach((b) => { const x = b.dataset.x !== undefined ? SAMPLES[+b.dataset.x].slide : OXS.layout(b.dataset.k, deck); OXS.render($(".t", b), x, deck, { width: 132, plain: true }); b.onclick = () => { OX.closeMenus(); newFrom(x); }; });
  }

  // ───────────────────────── element commands ─────────────────────────
  function order(front) { const e = elOf(selId); if (!e) return; snap(); const els = slide().els; els.splice(els.indexOf(e), 1); front ? els.push(e) : els.unshift(e); changed(true); }
  function dup() { const e = elOf(selId); if (!e) return dupSlide(cur); snap(); const c = JSON.parse(JSON.stringify(e)); c.id = OX.uid("e"); c.x += 20; c.y += 20; slide().els.push(c); selId = c.id; changed(true); }
  function del() { if (!selId) return; snap(); slide().els = slide().els.filter((e) => e.id !== selId); selId = null; changed(true); }
  function dupSlide(i) { snap(); const c = JSON.parse(JSON.stringify(deck.slides[i])); c.id = OX.uid("s"); c.els.forEach((e) => (e.id = OX.uid("e"))); deck.slides.splice(i + 1, 0, c); cur = i + 1; changed(); }
  function delSlide(i) { if (deck.slides.length < 2) return OX.toast("A presentation needs at least one slide"); snap(); deck.slides.splice(i, 1); cur = Math.min(cur, deck.slides.length - 1); selId = null; changed(); }
  let clip = null;
  document.addEventListener("keydown", (ev) => {
    if (ev.target.closest("input,textarea,select,[contenteditable=true]") || $(".xp-show") || $(".ox-dlg-back")) return;
    const ctrl = ev.ctrlKey || ev.metaKey, k = ev.key;
    const e = elOf(selId);
    if (k === "F5" || (ctrl && k === "Enter")) { ev.preventDefault(); return present(ev.shiftKey ? cur : 0); }
    if (ctrl && k.toLowerCase() === "z") { ev.preventDefault(); return ev.shiftKey ? doRedo() : doUndo(); }
    if (ctrl && k.toLowerCase() === "y") { ev.preventDefault(); return doRedo(); }
    if (ctrl && k.toLowerCase() === "s") { ev.preventDefault(); return saver.now(); }
    if (RO) { if (k === "PageDown" || k === "ArrowDown") go(cur + 1); if (k === "PageUp" || k === "ArrowUp") go(cur - 1); return; }
    if (ctrl && k.toLowerCase() === "d") { ev.preventDefault(); return dup(); }
    if (ctrl && k.toLowerCase() === "c" && e) { clip = JSON.parse(JSON.stringify(e)); return; }
    if (ctrl && k.toLowerCase() === "v" && clip) { ev.preventDefault(); const c = JSON.parse(JSON.stringify(clip)); c.x += 15; c.y += 15; clip = c; add(c); return; }
    if ((k === "Delete" || k === "Backspace") && e) { ev.preventDefault(); return del(); }
    if (k === "Enter" && e && e.type === "text") { ev.preventDefault(); return startEdit(e); }
    if (k === "Escape") { selId = null; draw(); panel(); return; }
    const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (arrows[k] && e) { ev.preventDefault(); snap(); const s = ev.shiftKey ? 10 : 1; e.x += arrows[k][0] * s; e.y += arrows[k][1] * s; changed(true); return; }
    if (k === "PageDown" || (arrows[k] && !e && (k === "ArrowDown" || k === "ArrowRight"))) { ev.preventDefault(); go(cur + 1); }
    if (k === "PageUp" || (arrows[k] && !e && (k === "ArrowUp" || k === "ArrowLeft"))) { ev.preventDefault(); go(cur - 1); }
  });
  function doUndo() { if (!undo.length) return; redo.push(JSON.stringify(deck)); restore(undo.pop()); }
  function doRedo() { if (!redo.length) return; undo.push(JSON.stringify(deck)); restore(redo.pop()); }
  function go(i) { if (editing) stopEdit(); cur = Math.max(0, Math.min(deck.slides.length - 1, i)); selId = null; draw(); panel(); $$(".xp-thumb").forEach((t, k) => t.classList.toggle("on", k === cur)); scrollThumb(); }
  notes.addEventListener("input", () => { slide().notes = notes.value.slice(0, 5000); if (!RO) saver.dirty(); });
  if (RO) notes.readOnly = true;

  // ───────────────────────── the list of slides ─────────────────────────
  function thumbs() {
    const L = $("#xpList");
    let R = $(".xp-rows", L); if (!R) { R = document.createElement("div"); R.className = "xp-rows"; L.appendChild(R); }
    L.classList.toggle("exact", exact());
    R.innerHTML = deck.slides.map((s, i) => `<div class="xp-thumb ${i === cur ? "on" : ""}" data-i="${i}" draggable="${!RO}"><span class="n">${i + 1}</span><div class="t"></div></div>`).join("") +
      (RO ? "" : `<button class="xp-add" id="xpAddEnd"><i class="bi bi-plus-lg"></i> New slide</button>`);
    $$(".xp-thumb", L).forEach((t) => { const i = +t.dataset.i; if (exact()) $(".t", t).style.height = $(".t", t).clientWidth * 9 / 16 + "px"; else OXS.render($(".t", t), deck.slides[i], deck, { width: 158 }); wireThumb(t, i); });
    if (exact()) OXH.sheet(L, $$(".xp-thumb .t", L), deck);
    const a = $("#xpAddEnd"); if (a) a.onclick = () => { cur = deck.slides.length - 1; layoutMenu(a); };
  }
  let later = 0;
  function thumb(i) { if (exact()) { clearTimeout(later); later = setTimeout(() => OXH.sheet($("#xpList"), $$(".xp-thumb .t"), deck), 250); return; } const t = $(`.xp-thumb[data-i="${i}"] .t`); if (t) OXS.render(t, deck.slides[i], deck, { width: 158 }); }
  function scrollThumb() { const t = $(`.xp-thumb[data-i="${cur}"]`); if (t) t.scrollIntoView({ block: "nearest" }); }
  let dragFrom = -1;
  function wireThumb(t, i) {
    t.onclick = () => go(i);
    t.ondblclick = () => present(i);
    t.oncontextmenu = (ev) => {
      ev.preventDefault(); go(i);
      OX.menu({ x: ev.clientX, y: ev.clientY }, [{ label: "New slide after", icon: "bi-plus-square", disabled: RO, on: () => layoutMenu(t) }, { label: "Duplicate", icon: "bi-copy", disabled: RO, on: () => dupSlide(i) },
        { label: "Present from here", icon: "bi-play", on: () => present(i) }, { sep: 1 }, { label: "Delete slide", icon: "bi-trash", disabled: RO, on: () => delSlide(i) }]);
    };
    t.ondragstart = () => { dragFrom = i; };
    t.ondragover = (ev) => { ev.preventDefault(); t.classList.add("drop"); };
    t.ondragleave = () => t.classList.remove("drop");
    t.ondrop = (ev) => {
      ev.preventDefault(); t.classList.remove("drop");
      if (dragFrom < 0 || dragFrom === i) return;
      snap(); const [s] = deck.slides.splice(dragFrom, 1); deck.slides.splice(i > dragFrom ? i - 1 : i, 0, s); cur = deck.slides.indexOf(s); dragFrom = -1; changed();
    };
  }

  // other ways to lay out this slide: the box does it, no AI in it
  async function ideas() {
    if (RO) return; if (editing) stopEdit(); selId = null; draw(); const at = cur, was = JSON.stringify(slide());
    props.innerHTML = `<h6><i class="bi bi-lightbulb"></i> Ideas for slide ${at + 1}</h6><div class="small text-muted"><span class="spinner-border spinner-border-sm"></span> Trying other layouts…</div>`;
    let d; try { d = await OX.api("/files/office/api/ideas/", { slide: slide() }); } catch (e) { OX.fail(e); return panel(); }
    if (at !== cur) return;
    props.innerHTML = `<h6><i class="bi bi-lightbulb"></i> Ideas for slide ${at + 1}<button class="btn-close btn-sm ms-auto" data-close aria-label="Close"></button></h6>${d.ideas.length ? `<p class="small text-muted mb-2">The same words, laid out in another way. Look at one with the mouse, press to keep it.${d.rest ? " <b>What you drew or added yourself would go.</b>" : ""}</p><div class="xp-ideas">${d.ideas.map((x, i) => `<button data-i="${i}"><div class="t"></div>${esc(x.name)}</button>`).join("")}</div>` : `<p class="small text-muted">There is little to lay out on this slide. Give it a title and a few points, then ask again.</p>`}<button class="btn btn-sm btn-light w-100 mt-2" data-ai><i class="bi bi-magic"></i> Let the AI team rework it</button>`;
    $("[data-close]", props).onclick = () => panel(); $("[data-ai]", props).onclick = () => OXPEN.open("redo");
    $$("[data-i]", props).forEach((b) => {
      const x = d.ideas[+b.dataset.i].slide; x.notes = slide().notes; OXS.render($(".t", b), x, deck, { width: 226, plain: true });
      b.onmouseenter = () => { if (cur === at) OXS.render(stage, x, deck, { width: OXS.W * K }); }; b.onmouseleave = () => draw();
      b.onclick = () => { if (cur !== at || JSON.stringify(slide()) !== was) return ideas(); snap(); deck.slides[at] = Object.assign(fresh(x), { id: deck.slides[at].id }); const r = props.innerHTML; changed(true); props.innerHTML = r; ideas(); };
    });
  }

  // ───────────────────────── the properties panel ─────────────────────────
  const COLORS = ["#0f172a", "#ffffff", "#0b7a4b", "#2563eb", "#dc2626", "#f59e0b", "#7c3aed", "#db2777", "#0891b2", "#64748b", "#fde68a", "#dcfce7"];
  const INKS = [["@accent", "Main colour"], ["@accent2", "Second colour"], ["@title", "Colour of titles"], ["@fg", "Colour of the text"], ["@bg", "Background"], ["@soft", "Soft"], ["@soft2", "Soft, second"], ["@muted", "Quiet"]];
  function colorRow(name, value) { const t = OXS.theme(deck); return `<div class="xp-colors" data-color="${name}">${INKS.map(([k, l]) => `<button style="background:${OXS.ink(k, t)}" data-c="${k}" title="${l}, follows the theme" class="ink ${value === k ? "on" : ""}"></button>`).join("")}<span class="brk"></span>${COLORS.map((c) => `<button style="background:${c}" data-c="${c}" title="${c}" class="${value === c ? "on" : ""}"></button>`).join("")}<button data-c="" title="As the theme has it" style="background:linear-gradient(135deg,#fff 45%,#ef4444 50%,#fff 55%)"></button><input type="color" title="Any colour" value="${/^#[0-9a-f]{6}$/i.test(value || "") ? value : "#888888"}"></div>`; }
  function panel(focusData) {
    if (editing) return;
    const e = elOf(selId), t = OXS.theme(deck);
    if (!e) {
      props.innerHTML = `<h6><i class="bi bi-easel2"></i> Slide ${cur + 1} of ${deck.slides.length}</h6>
        <label>Background</label>${colorRow("bg", slide().bg)}
        ${exact() ? `<div class="small text-muted mt-3"><i class="bi bi-stars"></i> This presentation comes from Hanns and is drawn by Hanns itself: fonts, effects, moving objects and how slides change are the same here. Change texts, colours, pictures, tables and places here; the rest you change in Hanns.</div><div hidden>` : "<div>"}<div class="d-flex gap-2 my-2">${B.guest || RO ? "" : `<button class="btn btn-sm btn-light flex-fill" data-ideas><i class="bi bi-lightbulb"></i> Ideas</button><button class="btn btn-sm btn-light flex-fill" data-ai><i class="bi bi-magic"></i> Design it</button>`}</div><label>Theme (all slides)</label><div class="xp-themes">${Object.entries(OXS.THEMES).map(([k, th]) => `<button data-theme="${k}" class="${deck.themeName === k ? "on" : ""}"><div class="sw" style="background:${th.bg};color:${th.title};font-family:${esc(th.head ? OXW.stack(th.head) : "inherit")}"><em>Aa</em><b style="background:${th.accent}"></b><b style="background:${th.accent2}"></b></div><span>${th.name}</span></button>`).join("")}</div>
        <details class="mt-2" ${Object.keys(deck.theme || {}).length ? "open" : ""}><summary class="small">Change the theme</summary><div class="row2"><div><label>Titles</label><select class="form-select form-select-sm" data-own="head">${OXW.fontMenu((deck.theme || {}).head || "", "As the theme")}</select></div><div><label>Text</label><select class="form-select form-select-sm" data-own="body">${OXW.fontMenu((deck.theme || {}).body || "", "As the theme")}</select></div></div>
        <div class="xp-own">${[["bg", "Back"], ["title", "Titles"], ["fg", "Text"], ["accent", "Main"], ["accent2", "Second"]].map(([k, l]) => `<label>${l}<input type="color" data-own="${k}" value="${t[k]}"></label>`).join("")}</div>
        ${OXS.THEMES[deck.themeName] && OXS.THEMES[deck.themeName].deco ? `<label class="mt-1"><input type="checkbox" data-plain ${deck.plain ? "" : "checked"}> Decorations of the theme</label>` : ""}<button class="btn btn-sm btn-light w-100 mt-1" data-reset>Back to the theme as it is</button></details>
        <label>When presenting, slides change with</label><select class="form-select form-select-sm" data-f="transition">${[["fade", "A fade"], ["slide", "A slide"], ["push", "A push"], ["rise", "A rise"], ["zoom", "A zoom"], ["flip", "A flip"], ["blur", "A blur"], ["none", "Nothing"]].map(([v, l]) => `<option value="${v}" ${(deck.transition || "fade") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
        <hr><div class="small text-muted"><i class="bi bi-lightbulb"></i> Double-click text to write. Drag things — pink lines show when they line up. Press <span class="ox-kbd">F5</span> to present; the audience can follow on their phones.</div>`;
      $$("[data-theme]", props).forEach((b) => (b.onclick = () => { if (RO) return; snap(); deck.themeName = b.dataset.theme; deck.theme = {}; OXS.fonts(deck); changed(); }));
      $$("[data-own]", props).forEach((i) => (i.onchange = () => { if (RO) return; snap(); const th = Object.assign({}, deck.theme), k = i.dataset.own; if (i.value) th[k] = i.value; else delete th[k]; deck.theme = th; changed(); }));
      const pl = $("[data-plain]", props); if (pl) pl.onchange = () => { snap(); deck.plain = !pl.checked; changed(); }; const rs = $("[data-reset]", props); if (rs) rs.onclick = () => { if (RO) return; snap(); deck.theme = {}; deck.plain = false; changed(); };
      const idb = $("[data-ideas]", props); if (idb) idb.onclick = ideas; const aib = $("[data-ai]", props); if (aib) aib.onclick = () => OXPEN.open("design");
      wireColors("bg", (c) => (slide().bg = c), true);
      $("[data-f=transition]", props).onchange = (ev) => { if (RO) return; deck.transition = ev.target.value; saver.dirty(); };
      return;
    }
    const st = e.style || {};
    let html = `<h6><i class="bi bi-bounding-box"></i> ${{ text: "Text", shape: "Shape", image: "Picture", chart: "Chart", table: "Table", qr: "QR code", live: "From Hanns" }[e.type] || "Item"}</h6>
      <div class="row4"><div><label>X</label><input class="form-control form-control-sm" data-n="x" value="${n(e.x)}"></div><div><label>Y</label><input class="form-control form-control-sm" data-n="y" value="${n(e.y)}"></div>
      <div><label>W</label><input class="form-control form-control-sm" data-n="w" value="${n(e.w)}"></div><div><label>H</label><input class="form-control form-control-sm" data-n="h" value="${n(e.h)}"></div></div>
      <div class="row2"><div><label>Turn (°)</label><input class="form-control form-control-sm" data-n="rot" value="${n(e.rot)}"></div><div><label>Align on slide</label><div class="btn-group btn-group-sm w-100"><button class="btn btn-light" data-align="l" title="Left"><i class="bi bi-align-start"></i></button><button class="btn btn-light" data-align="c" title="Centre"><i class="bi bi-align-center"></i></button><button class="btn btn-light" data-align="m" title="Middle"><i class="bi bi-align-middle"></i></button></div></div></div>`;
    if (e.type === "live") html += `<div class="small text-muted mt-3"><b>${esc(e.label || "")}</b><br>You can move, turn and resize it here. To change what is in it, open the presentation in Hanns.</div>`;
    if (e.type === "text") html += `<div class="row2"><div><label>Size</label><input class="form-control form-control-sm" data-s="size" value="${n(st.size, 24)}"></div><div><label>Kind</label><select class="form-select form-select-sm" data-s="role"><option value="">Body</option><option value="title" ${st.role === "title" ? "selected" : ""}>Title</option><option value="sub" ${st.role === "sub" ? "selected" : ""}>Subtitle</option></select></div></div>
      <label>Font</label><select class="form-select form-select-sm" data-s="font">${OXW.fontMenu(OXW.canon(st.font || ""), "As the theme")}</select>
      <div class="row2"><div><label>Room between lines</label><select class="form-select form-select-sm" data-s="lh"><option value="">Normal</option>${[1, 1.15, 1.35, 1.6, 2].map((v) => `<option ${+st.lh === v ? "selected" : ""}>${v}</option>`).join("")}</select></div><div><label>Side</label><select class="form-select form-select-sm" data-s="align"><option value="">Left</option><option value="center" ${st.align === "center" ? "selected" : ""}>Middle</option><option value="right" ${st.align === "right" ? "selected" : ""}>Right</option></select></div></div>
      <label>Text colour</label>${colorRow("color", st.color)}
      <div class="d-flex gap-2 mt-2"><label class="m-0"><input type="checkbox" data-b="bold" ${st.bold ? "checked" : ""}> Bold</label><label class="m-0"><input type="checkbox" data-b="italic" ${st.italic ? "checked" : ""}> Italic</label></div>
      <label>Vertical</label><select class="form-select form-select-sm" data-s="valign"><option value="">Top</option><option value="middle" ${st.valign === "middle" ? "selected" : ""}>Middle</option><option value="bottom" ${st.valign === "bottom" ? "selected" : ""}>Bottom</option></select>`;
    if (e.type === "shape") html += `<label>Fill</label>${colorRow("fill", e.fill)}<label class="m-0 mt-1"><input type="checkbox" data-nofill ${e.fill === "none" ? "checked" : ""}> No fill</label>
      <label>Outline</label>${colorRow("stroke", e.stroke)}<div class="row2"><div><label>Outline width</label><input class="form-control form-control-sm" data-n="sw" value="${n(e.sw)}"></div><div><label>Text size</label><input class="form-control form-control-sm" data-s="size" value="${n(st.size, 20)}"></div></div>
      <label>Text</label><input class="form-control form-control-sm" data-f="text" value="${esc(e.text || "")}">`;
    if (e.type === "image") html += `<label>Fit</label><select class="form-select form-select-sm" data-f="fit"><option value="contain">Whole picture</option><option value="cover" ${e.fit === "cover" ? "selected" : ""}>Fill the box (crop)</option><option value="fill" ${e.fit === "fill" ? "selected" : ""}>Stretch to the box</option></select><button class="btn btn-sm btn-light w-100 mt-2" data-replace><i class="bi bi-arrow-repeat"></i> Replace picture</button>`;
    if (e.type === "qr") html += `<label>Link or text</label><textarea class="form-control form-control-sm" rows="3" data-f="text">${esc(e.text || "")}</textarea>`;
    if (e.type === "chart") {
      const c = e.chart || {}, rows = [["", ...(c.series || []).map((s) => (Array.isArray(s) ? s[0] : s.name))]].concat((c.cats || []).map((cat, i) => [cat, ...(c.series || []).map((s) => (Array.isArray(s) ? s[1] : s.values)[i] ?? "")]));
      html += `<label>Kind</label><select class="form-select form-select-sm" data-c="type">${Object.entries(OXC.TYPES).map(([k, v]) => `<option value="${k}" ${c.type === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <label>Title</label><input class="form-control form-control-sm" data-c="title" value="${esc(c.title || "")}">
        <label>Numbers — first row names, first column labels (paste from Excel or Sheets)</label><textarea class="form-control form-control-sm font-monospace" rows="7" data-chartdata>${esc(rows.map((r) => r.join("\t")).join("\n"))}</textarea>
        <button class="btn btn-sm btn-light w-100 mt-1" data-applychart><i class="bi bi-check2"></i> Use these numbers</button>`;
    }
    if (e.type === "table") html += `<label>Rows — one per line, cells separated by tabs or commas</label><textarea class="form-control form-control-sm font-monospace" rows="7" data-tabledata>${esc((e.rows || []).map((r) => r.join("\t")).join("\n"))}</textarea>
      <div class="row2"><div><label>Text size</label><input class="form-control form-control-sm" data-s="size" value="${n(st.size, 16)}"></div><div class="d-flex align-items-end"><button class="btn btn-sm btn-light w-100" data-applytable>Apply</button></div></div>`;
    if (!exact() && e.type !== "live") html += `<label>Comes in when presenting</label><select class="form-select form-select-sm" data-f="anim">${[["", "With the slide"], ["fade", "On a click: fades in"], ["up", "On a click: rises"], ["left", "On a click: from the left"], ["zoom", "On a click: grows"], ["wipe", "On a click: is wiped in"]].map(([v, l]) => `<option value="${v}" ${(e.anim || "") === v ? "selected" : ""}>${l}</option>`).join("")}</select>${e.type === "text" && /<li/i.test(e.html || "") ? `<label class="m-0 mt-1"><input type="checkbox" data-steps ${e.steps ? "checked" : ""}> Point by point</label>` : ""}
      <label>See-through</label><input type="range" class="form-range" min="10" max="100" step="5" data-op value="${Math.round((e.op == null ? 1 : +e.op) * 100)}"><label class="m-0"><input type="checkbox" data-shadow ${e.fx && e.fx.sh ? "checked" : ""}> Shadow</label>${e.type === "image" || e.shape === "rect" ? `<label>Round corners</label><input type="range" class="form-range" min="0" max="120" step="2" data-rad value="${n(e.rad)}">` : ""}`;
    html += `<hr><div class="d-flex gap-2"><button class="btn btn-sm btn-light" data-act="dup"><i class="bi bi-copy"></i></button><button class="btn btn-sm btn-light" data-act="front"><i class="bi bi-front"></i></button><button class="btn btn-sm btn-light" data-act="back"><i class="bi bi-back"></i></button><button class="btn btn-sm btn-outline-danger ms-auto" data-act="del"><i class="bi bi-trash"></i></button></div>`;
    props.innerHTML = html;
    if (RO) { $$("input,select,textarea,button", props).forEach((x) => (x.disabled = true)); return; }
    $$("[data-n]", props).forEach((i) => (i.onchange = () => { snap(); const k = i.dataset.n; e[k] = n(i.value, e[k]); if (k === "rot" && !e.rot) delete e.rot; changed(true); }));
    $$("[data-s]", props).forEach((i) => (i.onchange = () => { snap(); e.style = e.style || {}; e.style[i.dataset.s] = i.dataset.s === "size" ? n(i.value, 24) : i.dataset.s === "lh" ? +i.value || undefined : i.dataset.s === "font" ? (i.value ? `'${i.value}'` : undefined) : i.value || undefined; changed(true); }));
    const set1 = (q, f) => { const i = $(q, props); if (i) i.onchange = () => { snap(); f(i); changed(true); }; };
    set1("[data-steps]", (i) => { if (i.checked) { e.steps = 1; e.anim = e.anim || "fade"; } else delete e.steps; }); set1("[data-op]", (i) => { if (+i.value >= 100) delete e.op; else e.op = +i.value / 100; }); set1("[data-rad]", (i) => { e.rad = +i.value; });
    set1("[data-shadow]", (i) => { e.fx = Object.assign({}, e.fx); if (i.checked) e.fx.sh = [0, 6, 16, "#00000055"]; else delete e.fx.sh; });
    $$("[data-b]", props).forEach((i) => (i.onchange = () => { snap(); e.style = e.style || {}; e.style[i.dataset.b] = i.checked ? 1 : undefined; changed(true); }));
    $$("[data-f]", props).forEach((i) => (i.onchange = () => { snap(); e[i.dataset.f] = i.value.slice(0, 600); changed(true); }));
    $$("[data-c]", props).forEach((i) => { if (i.tagName !== "BUTTON") i.onchange = () => { snap(); e.chart = e.chart || {}; e.chart[i.dataset.c] = i.value; changed(true); }; });
    $$("[data-align]", props).forEach((b) => (b.onclick = () => { snap(); const a = b.dataset.align; if (a === "l") e.x = 60; if (a === "c") e.x = Math.round((OXS.W - e.w) / 2); if (a === "m") e.y = Math.round((OXS.H - e.h) / 2); changed(true); }));
    $$("[data-act]", props).forEach((b) => (b.onclick = () => ({ dup, front: () => order(true), back: () => order(false), del })[b.dataset.act]()));
    const nf = $("[data-nofill]", props); if (nf) nf.onchange = () => { snap(); e.fill = nf.checked ? "none" : ""; changed(true); };
    wireColors("color", (c) => { e.style = e.style || {}; e.style.color = c || undefined; });
    wireColors("fill", (c) => (e.fill = c)); wireColors("stroke", (c) => { e.stroke = c; if (c && !e.sw) e.sw = 3; });
    const rp = $("[data-replace]", props); if (rp) rp.onclick = () => replacePicture(e);
    const ac = $("[data-applychart]", props);
    if (ac) ac.onclick = () => {
      const rows = $("[data-chartdata]", props).value.replace(/^\s*\n|\s+$/g, "").split("\n").map((l) => l.split(/\t|,(?=\s*[-\d.]|\s*$)|;/).map((x) => x.trim()));     // (the first line begins with an empty cell: its tab stays)
      if (rows.length > 1 && rows[0].length === rows[1].length - 1 && rows[0].some((x) => x && isNaN(x))) rows[0].unshift("");
      const d = OXC.fromGrid(rows, { type: (e.chart || {}).type });
      if (!d.series.length) return OX.toast("Write labels and numbers first", "warn");
      snap(); e.chart = Object.assign({}, e.chart, { cats: d.cats, series: d.series.map((s) => [s.name, s.values]) }); changed(true); OX.toast("Chart updated", "ok");
    };
    $$("[data-chartdata],[data-tabledata]", props).forEach((x) => x.addEventListener("keydown", (ev) => { if (ev.key === "Tab" && !ev.shiftKey && !ev.ctrlKey) { ev.preventDefault(); x.setRangeText("\t", x.selectionStart, x.selectionEnd, "end"); } }));     // Tab goes to the next cell, not away
    const at = $("[data-applytable]", props);
    if (at) at.onclick = () => { snap(); e.rows = $("[data-tabledata]", props).value.split("\n").filter((l) => l.trim()).slice(0, 30).map((l) => l.split(/\t|,/).map((x) => x.trim()).slice(0, 12)); changed(true); };
    if (focusData) { const ta = $("[data-chartdata],[data-tabledata],textarea[data-f]", props); if (ta) ta.focus(); }
  }
  function wireColors(name, set, slideLevel) {
    const row = $(`[data-color="${name}"]`, props); if (!row) return;
    $$("button", row).forEach((b) => (b.onclick = () => { if (RO) return; snap(); set(b.dataset.c); changed(!slideLevel); }));
    const any = $("input", row); if (any) any.onchange = () => { if (RO) return; snap(); set(any.value); changed(!slideLevel); };
  }

  // ───────────────────────── presenting ─────────────────────────
  let show = null;
  function present(from) {
    if (editing) stopEdit();
    let i = from || 0, typed = "", hideT = 0, t0 = Date.now(), live = false;
    show = document.createElement("div"); show.className = "xp-show";
    show.innerHTML = `<div class="stage"></div><div class="notes"></div><div class="laser"></div><div class="black"></div>
      <div class="live"><b>Follow on your phone</b><img alt="QR code"><div class="small text-break mt-1" data-url></div></div>
      <div class="bar"><button data-b="prev" title="Back (←)"><i class="bi bi-chevron-left"></i></button><span data-count></span><button data-b="next" title="Next (→ or Space)"><i class="bi bi-chevron-right"></i></button>
        <span data-time class="mx-2"></span><button data-b="notes" title="Notes (N)"><i class="bi bi-card-text"></i></button><button data-b="laser" title="Laser pointer (L)"><i class="bi bi-cursor"></i></button>
        <button data-b="draw" title="Draw on the slide (D)"><i class="bi bi-pencil"></i></button><button data-b="black" title="Black screen (B)"><i class="bi bi-moon"></i></button><button data-b="live" title="Let the audience follow on their phones"><i class="bi bi-phone"></i> Phones</button>
        <button data-b="exit" title="Stop (Esc)"><i class="bi bi-x-lg"></i></button></div>`;
    document.body.appendChild(show);
    const st = $(".stage", show);
    const paint = (dir) => {
      const vw = innerWidth, vh = innerHeight, w = Math.min(vw, vh * 16 / 9);
      const el = OXS.render(st, deck.slides[i], deck, { width: w, live: true, dir });
      const fx = exact() ? "none" : deck.transition || "fade"; if (dir && fx !== "none") el.classList.add("fx-" + fx, dir < 0 ? "fx-back" : "fx-on");
      todo = []; if (!exact()) (deck.slides[i].els || []).forEach((e) => { if (!e.anim) return; const nd = $$(".oxs-el:not(.oxs-deco)", el)[deck.slides[i].els.indexOf(e)]; if (!nd) return; const parts = e.steps ? $$("li", nd) : []; (parts.length ? parts : [nd]).forEach((p) => { if (dir < 0) return; p.classList.add("oxs-wait"); todo.push([p, e.anim]); }); }); wipe();
      $("[data-count]", show).textContent = `${i + 1} / ${deck.slides.length}`;
      $(".notes", show).textContent = deck.slides[i].notes || "No notes on this slide.";
      if (live) liveSend();
    };
    let todo = [], pen = false; const cv = document.createElement("canvas"); cv.className = "ink"; show.appendChild(cv); const cx = cv.getContext("2d");
    const wipe = () => { cv.width = innerWidth; cv.height = innerHeight; cx.lineWidth = 5; cx.lineCap = cx.lineJoin = "round"; cx.strokeStyle = "#ef4444"; };
    cv.onpointerdown = (ev) => { if (!pen) return; cv.setPointerCapture(ev.pointerId); cx.beginPath(); cx.moveTo(ev.clientX, ev.clientY); cv.onpointermove = (m) => { cx.lineTo(m.clientX, m.clientY); cx.stroke(); }; }; cv.onpointerup = () => (cv.onpointermove = null); cv.onclick = (ev) => pen && ev.stopPropagation();
    const draws = () => { pen = !pen; show.classList.toggle("pen-on", pen); if (!pen) wipe(); };
    const go2 = (k) => { if (k === i + 1 && exact() && OXH.reveal(st)) return; if (k === i + 1 && todo.length) { const [p, how] = todo.shift(); p.classList.remove("oxs-wait"); p.classList.add("in-" + how); return; } const j = Math.max(0, Math.min(deck.slides.length - 1, k)); if (j !== i) { const d = j > i ? 1 : -1; i = j; paint(d); } };
    const tick = setInterval(() => { const s = Math.floor((Date.now() - t0) / 1000); $("[data-time]", show).textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }, 1000);
    const liveSend = async () => { try { await OX.api(`/files/office/api/${FID}/live/`, { slide: i, black: show.classList.contains("blackout") }); } catch (e) { /* the show goes on */ } };
    const toggleLive = async () => {
      if (live) { live = false; show.classList.remove("live-on"); OX.api(`/files/office/api/${FID}/live/`, { on: false }).catch(() => {}); return; }
      try {
        if (!RO) await saver.now();
        const d = await OX.api(`/files/office/api/${FID}/live/`, { slide: i });
        live = true; show.classList.add("live-on");
        $(".live img", show).src = `/files/office/api/qr.png?t=${encodeURIComponent(d.url)}`; $("[data-url]", show).textContent = d.url.replace(/^https?:\/\//, "");
        setTimeout(() => show && show.classList.remove("live-on"), 20000);              // the QR goes; following goes on
      } catch (e) { OX.fail(e); }
    };
    const exit = () => {
      clearInterval(tick); document.removeEventListener("keydown", key, true); window.removeEventListener("resize", onResize);
      if (live) OX.api(`/files/office/api/${FID}/live/`, { on: false }).catch(() => {});
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      show.remove(); show = null; go(i);
    };
    const key = (ev) => {
      const k = ev.key; ev.stopPropagation();
      if (/^\d$/.test(k)) { typed += k; return; }
      if (k === "Enter" && typed) { go2(+typed - 1); typed = ""; return; }
      typed = "";
      if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(k)) { ev.preventDefault(); go2(i + 1); }
      else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(k)) { ev.preventDefault(); go2(i - 1); }
      else if (k === "Home") go2(0); else if (k === "End") go2(deck.slides.length - 1);
      else if (k === "Escape") exit();
      else if (k.toLowerCase() === "b" || k === ".") { show.classList.toggle("blackout"); if (live) liveSend(); }
      else if (k.toLowerCase() === "n") show.classList.toggle("with-notes");
      else if (k.toLowerCase() === "l") show.classList.toggle("laser-on"); else if (k.toLowerCase() === "d") draws();
    };
    document.addEventListener("keydown", key, true);
    show.addEventListener("mousemove", (ev) => { show.classList.add("mouse"); clearTimeout(hideT); hideT = setTimeout(() => show && show.classList.remove("mouse"), 2200); const l = $(".laser", show); l.style.left = ev.clientX + "px"; l.style.top = ev.clientY + "px"; });
    show.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-b]");
      if (b) { const a = b.dataset.b; if (a === "prev") go2(i - 1); if (a === "next") go2(i + 1); if (a === "exit") exit(); if (a === "notes") show.classList.toggle("with-notes"); if (a === "draw") draws(); if (a === "laser") show.classList.toggle("laser-on"); if (a === "black") { show.classList.toggle("blackout"); if (live) liveSend(); } if (a === "live") toggleLive(); return; }
      if (ev.target.closest(".live")) return;
      if (show.classList.contains("blackout")) { show.classList.remove("blackout"); return; }
      go2(ev.clientX < innerWidth / 4 ? i - 1 : i + 1);
    });
    let tx = 0; show.addEventListener("touchstart", (ev) => (tx = ev.touches[0].clientX), { passive: true });
    show.addEventListener("touchend", (ev) => { const d = ev.changedTouches[0].clientX - tx; if (Math.abs(d) > 40) go2(d < 0 ? i + 1 : i - 1); });
    let rs = 0; const onResize = () => { clearTimeout(rs); rs = setTimeout(() => show && paint(0), 150); }; window.addEventListener("resize", onResize);
    if (show.requestFullscreen) show.requestFullscreen().catch(() => {});
    paint(0);
  }
  $("#xpPlay").onclick = () => present(cur);

  // all slides at once: see the whole story, drag to reorder
  function sorter() {
    if (editing) stopEdit(); const h = document.createElement("div"); h.className = "xp-sorter"; document.body.append(h); let from = -1;
    const end = () => { h.remove(); document.removeEventListener("keydown", key, true); thumbs(); draw(); panel(); }, key = (e) => { if (e.key === "Escape") { e.stopPropagation(); end(); } }; document.addEventListener("keydown", key, true);
    const paint = () => { h.innerHTML = `<header><b>All slides</b><span>Drag to put them in order. Double-click opens one.</span><button class="btn btn-sm btn-light" data-x>Done</button></header><div class="g">${deck.slides.map((s, i) => `<figure data-i="${i}" draggable="${!RO}" class="${i === cur ? "on" : ""}"><div class="t"></div><figcaption>${i + 1}${(s.notes || "").trim() ? ' <i class="bi bi-mic" title="Has notes"></i>' : ""}</figcaption></figure>`).join("")}</div>`;
      $("[data-x]", h).onclick = end; $$("figure", h).forEach((f) => { const i = +f.dataset.i; OXS.render($(".t", f), deck.slides[i], deck, { width: 232 }); f.onclick = () => { cur = i; $$("figure", h).forEach((x) => x.classList.toggle("on", x === f)); }; f.ondblclick = () => { cur = i; end(); }; f.ondragstart = () => (from = i); f.ondragover = (e) => { e.preventDefault(); f.classList.add("drop"); }; f.ondragleave = () => f.classList.remove("drop"); f.ondrop = (e) => { e.preventDefault(); if (from < 0 || from === i) return paint(); snap(); const [x] = deck.slides.splice(from, 1); deck.slides.splice(i, 0, x); cur = i; from = -1; saver.dirty(); paint(); }; }); };
    paint();
  }

  // ───────────────────────── on paper, or as a PDF, exactly as on the screen ─────────────────────────
  async function print() {
    if (editing) stopEdit();
    const t = OX.toast('<span class="spinner-border spinner-border-sm"></span> Getting the slides ready…', "", 60000), ready = () => { if (t && t.remove) t.remove(); };
    if (exact()) { try { await OXH.print(deck); } finally { ready(); } return; }
    const box = document.createElement("div"); box.className = "xp-print"; document.body.appendChild(box);
    deck.slides.forEach((s) => { const h = document.createElement("div"); box.appendChild(h); OXS.render(h, s, deck, { width: OXS.W }); });
    await document.fonts.ready; await new Promise((r) => setTimeout(r, 200)); ready();
    const done = () => { window.removeEventListener("afterprint", done); box.remove(); }; window.addEventListener("afterprint", done); window.print();
  }

  // ───────────────────────── toolbar, menus, start ─────────────────────────
  $$("#xpTools [data-a]").forEach((b) => (b.onclick = () => {
    const a = b.dataset.a;
    if (RO && !["theme"].includes(a)) return OX.toast("You can only view this presentation.");
    ({ pen: () => OXPEN.open(), ideas, undo: doUndo, redo: doRedo, new: () => layoutMenu(b), text: addText, shape: () => shapeMenu(b), image: addPicture, chart: addChart, table: addTable, qr: addQR,
      front: () => order(true), back: () => order(false), dup, del, theme: () => { selId = null; draw(); panel(); },
      anim: () => OX.menu(b, [["fade", "Fade"], ["slide", "Slide in"], ["push", "Push"], ["rise", "Rise"], ["zoom", "Zoom"], ["flip", "Flip"], ["blur", "Blur"], ["none", "No effect"]].map(([v, l]) => ({ label: l, checked: (deck.transition || "fade") === v, on: () => { deck.transition = v; saver.dirty(); OX.toast(v === "none" ? "Slides change at once when you present." : `Slides change with “${l}” when you present.`); } }))) })[a]();
  }));
  const getContent = () => deck;
  $("#oxExport").onclick = (e) => OX.exportMenu(e.currentTarget, FID, ["pdf", "pptx"], getContent);
  $("#oxHelp").onclick = () => OX.dialog({ title: "Slides — help and tips", icon: "bi-life-preserver", wide: true, buttons: [{ label: "Close", value: true, cls: "btn-primary" }],
    body: `<div class="row g-3 small"><div class="col-md-6"><b>Make</b><ul><li><b>Slide</b> adds a slide with a ready layout: title, points, two columns, chart, table, big number, quote, QR code.</li>
      <li>Double-click text to write; select some words for bold, lists and colour.</li><li>Drag to move; corners to resize (Shift keeps the shape); the round handle turns it. Pink lines show when things line up (hold Alt to place freely).</li>
      <li>Charts and tables: select them and change the numbers on the right — paste straight from a spreadsheet.</li><li>Drag slides in the list on the left to reorder them.</li></ul></div>
      <div class="col-md-6"><b>Present</b><table class="table table-sm"><tbody>${[["F5", "Present from the start"], ["Shift+F5", "From this slide"], ["→ Space", "Next"], ["←", "Back"], ["B", "Black screen"], ["N", "Your notes"], ["L", "Laser pointer"], ["D", "Draw on the slide"], ["5 Enter", "Go to slide 5"], ["Esc", "Stop"]].map(([k, v]) => `<tr><td><span class="ox-kbd">${k}</span></td><td>${v}</td></tr>`).join("")}</tbody></table>
      <p><b><i class="bi bi-phone"></i> Phones</b>: while presenting, press Phones — a QR code appears. People who scan it see your slides on their phones, and they change when you change them.</p></div></div>` });
  const MENUS = {
    File: () => [{ label: "New presentation", icon: "bi-file-earmark-plus", on: async () => { try { const d = await OX.api("/files/office/api/new/", { kind: "slides", folder: B.file.folder }); window.open(d.url, "_blank"); } catch (e) { OX.fail(e); } } },
      { label: "Make a copy", icon: "bi-files", on: saveCopy }, { label: "Keep as my template", icon: "bi-bookmark-heart", disabled: !!B.guest, on: async () => { const nm = await OX.ask("Keep as my template", "Its name", B.file.name.replace(/\.ehslides$/i, "")); if (!nm) return; try { await OX.api(`/files/office/api/${FID}/template/`, { name: nm, content: deck }); OX.toast("Kept in your folder “Templates”. You find it in the gallery of the Office home.", "ok", 6000); } catch (e) { OX.fail(e); } } }, { label: "Download as PowerPoint", icon: "bi-file-earmark-ppt", on: () => OX.exportNow(FID, "pptx", getContent, false) },
      { label: "Download as PDF (handouts)", icon: "bi-file-earmark-pdf", on: () => OX.exportNow(FID, "pdf", getContent, false) }, { label: "Save a PDF next to it", icon: "bi-folder-plus", on: () => OX.exportNow(FID, "pdf", getContent, true) },
      { label: "Print, or PDF exactly as shown", icon: "bi-printer", on: print }, { sep: 1 }, { label: "Version history (in Files)", icon: "bi-clock-history", on: () => window.open(`/files/f/${B.file.folder}/?details=${FID}`, "_blank") }, { label: "Office home", icon: "bi-grid", on: () => (location.href = "/files/office/") }],
    Edit: () => [{ label: "Undo", icon: "bi-arrow-counterclockwise", kbd: "Ctrl+Z", on: doUndo }, { label: "Redo", icon: "bi-arrow-clockwise", kbd: "Ctrl+Y", on: doRedo }, { sep: 1 },
      { label: "Duplicate", icon: "bi-copy", kbd: "Ctrl+D", disabled: RO, on: dup }, { label: "Delete", icon: "bi-trash", kbd: "Del", disabled: RO, on: del }],
    Insert: () => [{ label: "New slide", icon: "bi-plus-square", disabled: RO, on: () => layoutMenu($('[data-a="new"]')) }, { label: "Text box", icon: "bi-fonts", disabled: RO, on: addText }, { label: "Picture", icon: "bi-image", disabled: RO, on: addPicture },
      { label: "Chart", icon: "bi-bar-chart", disabled: RO, on: addChart }, { label: "Table", icon: "bi-table", disabled: RO, on: addTable }, { label: "QR code", icon: "bi-qr-code", disabled: RO, on: addQR }, { label: "Shape", icon: "bi-pentagon", disabled: RO, on: () => shapeMenu($('[data-a="shape"]')) }],
    Slide: () => [{ label: "Ideas for this slide", icon: "bi-lightbulb", disabled: RO || !!B.guest, on: ideas }, { label: "Write or design with AI", icon: "bi-magic", kbd: "Ctrl+J", disabled: RO, on: () => OXPEN.open() }, { label: "All slides at once", icon: "bi-grid-3x3-gap", on: sorter }, { sep: 1 }, { label: "Duplicate slide", icon: "bi-copy", disabled: RO, on: () => dupSlide(cur) }, { label: "Delete slide", icon: "bi-trash", disabled: RO, on: () => delSlide(cur) },
      { label: "Theme", icon: "bi-palette", on: () => { selId = null; draw(); panel(); } }, { sep: 1 }, { label: "Present from the start", icon: "bi-play-fill", kbd: "F5", on: () => present(0) }, { label: "Present from this slide", icon: "bi-play", kbd: "Shift+F5", on: () => present(cur) }],
  };
  $("#oxMenus").innerHTML = Object.keys(MENUS).map((k) => `<button data-m="${k}">${k}</button>`).join("");
  $$("#oxMenus [data-m]").forEach((b) => (b.onclick = () => OX.menu(b, MENUS[b.dataset.m]())));
  OXS.fonts(deck); thumbs(); fit(); panel();
  document.title = B.file.name.replace(/\.ehslides$/i, "") + " · Slides";
  const flush = async () => { if (RO) return; if (editing) stopEdit(); if (document.activeElement && document.activeElement.isContentEditable) document.activeElement.blur(); if (saver.pending) await saver.now(); for (let i = 0; saver.pending && i < 60; i++) await new Promise((r) => setTimeout(r, 100)); if (saver.pending) throw new Error("This presentation could not be saved just now. Try again in a moment."); };
  const load = (content, rev) => { snap(); REV = rev; content.slides.forEach((s) => { s.els = (s.els || []).map((e) => Object.assign({ id: OX.uid("e") }, e)); }); quiet = true; try { restore(JSON.stringify(Object.assign({}, deck, content))); } finally { quiet = false; } OXS.fonts(deck); };
  window.OXSLIDES = { hands: { RO, snap, changed, del, dup, draw, get id() { return selId; }, get editing() { return editing; }, el: () => (selId ? elOf(selId) : null), slide, get undone() { return undo.length; }, undoTo: (k) => { while (undo.length > k) doUndo(); }, stage }, deck, ideas, present, go, flush, load, get cur() { return cur; } };
})();
