/* Docs: the look of a document, ready pieces, footnotes, table looks, line spacing, calm mode, a word goal and own templates. doc.js hands over what
   it has as OXDOC.more. */
(function () {
  "use strict";
  const X = OXDOC.more, { doc, body, RO, B, FID, $, $$, esc, side } = X, LIKE = B.like || {};
  const head = (i, t) => `<h6><i class="bi ${i}"></i> ${t}<button class="btn-close btn-sm ms-auto" data-close aria-label="Close"></button></h6>`;
  function panel(html) { side.hidden = false; side.innerHTML = html; const c = $("[data-close]", side); if (c) c.onclick = () => (side.hidden = true); }

  // ───────────────────────── the look ─────────────────────────
  const card = (k, l, name, say) => `<button data-look="${esc(k)}" class="${doc.look && doc.look.of === k && !String(k).startsWith("my") ? "on" : ""}" style="border-left:5px solid ${l.accent}"><b style="font-family:${esc(OXW.stack(l.head))};color:${l.ink};font-weight:${l.w || 700}">${esc(name)}</b><small style="font-family:${esc(OXW.stack(l.body))};color:${l.text}">${esc(say || l.body)}</small></button>`;
  const saveLike = async (d) => { try { const r = await OX.api("/files/office/api/like/", d); Object.assign(LIKE, r.like); return true; } catch (e) { OX.fail(e); return false; } };
  X.look = function () {
    if (RO) return OX.toast("You can only read this document.");
    const mine = LIKE.looks || [], all = (k) => (k === "" ? null : k.startsWith("my") ? mine[+k.slice(2)].look : OXW.named(k)), l = doc.look || null, W = l || OXW.named("office");
    const opt = (v, cur) => v.map(([k, t]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${t}</option>`).join("");
    panel(head("bi-palette", "Look") + `<p class="small text-muted mb-2">Hold the mouse over a look to try it on. Only the clothes change, never a word.</p>
      <div class="xd-looks">${Object.entries(OXW.LOOKS).map(([k, v]) => card(k, v, v.name, v.say)).join("")}${mine.map((m, i) => card("my" + i, m.look, m.name, "My look")).join("")}<button data-look="" class="${l ? "" : "on"}"><b>Plain</b><small>As it was before</small></button></div>
      <button class="btn btn-sm btn-light w-100 mb-2" data-ai ${B.guest ? "hidden" : ""}><i class="bi bi-magic"></i> Tell the AI how you like it…</button>
      <b class="small">Change it</b><div class="pair">
      <label class="f">Headings<select class="form-select form-select-sm" data-l="head">${OXW.fontMenu(W.head, "–")}</select></label><label class="f">Text<select class="form-select form-select-sm" data-l="body">${OXW.fontMenu(W.body, "–")}</select></label>
      <label class="f">Colour<input type="color" class="form-control form-control-sm form-control-color w-100" data-l="accent" value="${W.accent}"></label><label class="f">Colour of headings<input type="color" class="form-control form-control-sm form-control-color w-100" data-l="ink" value="${W.ink}"></label>
      <label class="f">Size (points)<input type="number" min="7" max="20" step="0.5" class="form-control form-control-sm" data-l="size" value="${W.size}"></label><label class="f">Lines<input type="number" min="1" max="3" step="0.05" class="form-control form-control-sm" data-l="line" value="${W.line}"></label>
      <label class="f">Room between paragraphs<input type="number" min="0" max="30" class="form-control form-control-sm" data-l="gap" value="${W.gap}"></label><label class="f">Title<select class="form-select form-select-sm" data-l="title">${opt([["plain", "Simple"], ["center", "In the middle"], ["rule", "Line under it"], ["bar", "Bar beside it"], ["band", "On a band"], ["caps", "CAPITALS"], ["big", "Very large"]], W.title)}</select></label>
      <label class="f">Headings<select class="form-select form-select-sm" data-l="h2">${opt([["plain", "Simple"], ["under", "Line under them"], ["bar", "Bar beside them"], ["caps", "CAPITALS"], ["tag", "In colour"]], W.h2)}</select></label><label class="f">Tables<select class="form-select form-select-sm" data-l="table">${opt([["grid", "Grid"], ["lines", "Only lines"], ["stripes", "Stripes"], ["band", "Dark head"], ["plain", "Nothing"]], W.table)}</select></label></div>
      <div class="d-flex gap-2 mt-3">${B.guest ? "" : `<button class="btn btn-sm btn-light flex-fill" data-keep><i class="bi bi-bookmark-heart"></i> Keep as my look</button>`}<button class="btn btn-sm btn-light flex-fill" data-page><i class="bi bi-file-earmark-ruled"></i> Page</button></div>`);
    const put = (v) => { X.was = doc.look || null; if (v) doc.look = Object.assign({}, v); else delete doc.look; X.applyPage(); X.dirty(); };
    $$("[data-look]", side).forEach((b) => {
      const v = () => all(b.dataset.look);
      b.onmouseenter = () => OXW.wear(body, v()); b.onmouseleave = () => OXW.wear(body, doc.look); b.onfocus = b.onmouseenter; b.onblur = b.onmouseleave;
      b.onclick = () => { const was = doc.look ? Object.assign({}, doc.look) : null; put(v()); X.look(); undoToast("The document wears its new look.", () => { put(was); X.look(); }); };
    });
    $$("[data-l]", side).forEach((i) => (i.onchange = () => { const k = i.dataset.l, v = ["size", "line", "gap"].includes(k) ? +i.value : i.value; if (v === "" || Number.isNaN(v)) return; const n = Object.assign({}, doc.look || OXW.named("office"), { [k]: v }); if (k === "head") n.w = 700; put(n); }));
    $("[data-ai]", side).onclick = () => OXPEN.open("format"); $("[data-page]", side).onclick = () => X.page();
    const kp = $("[data-keep]", side); if (kp) kp.onclick = async () => { const n = await OX.ask("Keep this look", "Its name", "My look"); if (!n) return; if (await saveLike({ looks: [...mine, { name: n, look: doc.look || OXW.named("office") }].slice(-12) })) { OX.toast("Kept. It stands with the looks in every document of yours.", "ok"); X.look(); } };
  };
  let lastT = null; function undoToast(text, back) { if (lastT) lastT.remove(); const t = lastT = OX.toast(`${text} <button class="btn btn-sm btn-light ms-2 py-0" data-u>Take back</button>`, "ok", 9000); $("[data-u]", t).onclick = () => { t.remove(); back(); }; }
  X.undoToast = undoToast;

  // ───────────────────────── ready pieces ─────────────────────────
  const today = () => new Date().toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }), me = () => esc((B.me || {}).name || "");
  const PIECES = {
    cover: ["Cover page", "bi-book", () => `<div class="cover"><p class="small">${me()}</p><h1>[Title]</h1><p class="lead">[One line under it]</p><p>${today()}</p></div><p><br></p>`],
    coverlight: ["Light cover", "bi-journal", () => `<div class="cover light"><h1>[Title]</h1><p class="lead">[One line under it]</p><p>${me()}, ${today()}</p></div><p><br></p>`],
    lead: ["Opening paragraph", "bi-text-paragraph", () => `<p class="lead">[What this is about, in one or two sentences.]</p>`],
    stats: ["Key numbers", "bi-123", () => `<table class="t-stats"><tbody><tr><td><h2>87%</h2><p>[what it is]</p></td><td><h2>1,240</h2><p>[what it is]</p></td><td><h2>14</h2><p>[what it is]</p></td></tr></tbody></table><p><br></p>`],
    cols: ["Two columns", "bi-layout-split", () => `<table class="t-cols"><tbody><tr><td><h3>[Left]</h3><p>[Text]</p></td><td><h3>[Right]</h3><p>[Text]</p></td></tr></tbody></table><p><br></p>`],
    cols3: ["Three columns", "bi-layout-three-columns", () => `<table class="t-cols"><tbody><tr>${"<td><h3>[Heading]</h3><p>[Text]</p></td>".repeat(3)}</tr></tbody></table><p><br></p>`],
    sign: ["Signatures", "bi-pen", () => `<table class="t-sign"><tbody><tr><td><p>[Name], [for whom]</p><p>Place and date</p></td><td></td><td><p>[Name], [for whom]</p><p>Place and date</p></td></tr></tbody></table><p><br></p>`],
    pull: ["Quotation", "bi-quote", () => `<blockquote><p>“[Something worth repeating.]” [Who said it]</p></blockquote><p><br></p>`],
    facts: ["Facts table", "bi-card-list", () => `<table class="t-lines"><tbody>${["Date", "Place", "People", "Purpose"].map((t) => `<tr><td style="width:28%"><strong>${t}</strong></td><td>[…]</td></tr>`).join("")}</tbody></table><p><br></p>`],
    plan: ["Who does what", "bi-list-check", () => `<table><thead><tr><th>What</th><th>Who</th><th>By when</th></tr></thead><tbody>${"<tr><td>[task]</td><td>[name]</td><td>[date]</td></tr>".repeat(3)}</tbody></table><p><br></p>`],
    compare: ["For and against", "bi-plus-slash-minus", () => `<table class="t-cols"><tbody><tr><td><div class="callout ok"><p><strong>For</strong></p><ul><li>[reason]</li><li>[reason]</li></ul></div></td><td><div class="callout warn"><p><strong>Against</strong></p><ul><li>[reason]</li><li>[reason]</li></ul></div></td></tr></tbody></table><p><br></p>`],
    faq: ["Questions and answers", "bi-question-circle", () => `<h3>[Question?]</h3><p>[Answer.]</p><h3>[Question?]</h3><p>[Answer.]</p>`],
  };
  X.piece = (k) => {
    const html = PIECES[k][2](); if (k.startsWith("cover")) { const d = document.createElement("div"); d.innerHTML = html; const old = body.querySelector(":scope > div.cover"); if (old) old.remove(); body.prepend(...d.childNodes); X.dirty(); $(".ox-body .xd-scroll").scrollTop = 0; return; }
    X.back(); const c = X.closest("table,blockquote,div.callout,ul,ol,h1,h2,h3,h4,p"), top = c && (() => { let n = c; while (n.parentNode !== body && n.parentNode) n = n.parentNode; return n; })(), d = document.createElement("div"); d.innerHTML = html;
    const kids = Array.from(d.childNodes); if (top) { top.after(...kids); if (top.matches("p") && !top.textContent.trim() && !top.querySelector("img")) top.remove(); } else body.append(...kids);
    kids[0].scrollIntoView({ block: "center", behavior: "smooth" }); X.dirty();
  };
  X.blocks = () => { if (RO) return; X.keep(); panel(head("bi-columns-gap", "Ready pieces") + `<p class="small text-muted">A piece goes under the paragraph you are in. Then click a [hint] and write over it.</p><div class="xd-blocks">${Object.entries(PIECES).map(([k, [t, i]]) => `<button data-p="${k}"><i class="bi ${i}"></i>${t}</button>`).join("")}</div>`); $$("[data-p]", side).forEach((b) => { b.onmousedown = (e) => e.preventDefault(); b.onclick = () => X.piece(b.dataset.p); }); };

  // ───────────────────────── footnotes ─────────────────────────
  X.note = async function (at) {
    if (RO) return; if (!at) X.keep();
    const r = await OX.dialog({ title: at ? "Footnote" : "New footnote", icon: "bi-superscript", body: `<textarea class="form-control" name="t" rows="3" maxlength="1500" placeholder="What stands at the foot of the page: a source, an explanation">${esc(at ? at.getAttribute("data-note") : "")}</textarea>`,
      buttons: [at ? { label: "Remove", value: "del" } : { label: "Cancel", value: false }, { label: at ? "Save" : "Put it in", value: "ok", cls: "btn-primary" }] });
    if (!r || !r.value) return; const t = r.form.t.trim();
    if (r.value === "del" || (at && !t)) { at.remove(); return X.dirty(); } if (!t) return;
    if (at) { at.setAttribute("data-note", t); return X.dirty(); }
    X.back(); const s = X.sel(); if (!s.rangeCount) return; const g = s.getRangeAt(0); g.collapse(false); const n = document.createElement("sup"); n.setAttribute("data-note", t); n.textContent = "0"; g.insertNode(n); const sp = document.createTextNode("\u200b"); n.after(sp); const q = document.createRange(); q.setStart(sp, 1); s.removeAllRanges(); s.addRange(q); X.keep(); X.dirty();
  };

  // ───────────────────────── tables, lines, letters ─────────────────────────
  X.tableLook = (t) => OX.menu($('[data-t="style"]'), [["", "As the look has it"], ["t-grid", "Grid"], ["t-lines", "Only lines"], ["t-stripes", "Stripes"], ["t-band", "Dark head"], ["t-plain", "No lines"], ["t-stats", "Key numbers"]].map(([k, l]) => ({ label: l, checked: (t.className || "") === k, on: () => { if (k) t.className = k; else t.removeAttribute("class"); X.dirty(); } })));
  X.sortTable = (t, ci) => {
    const rows = $$("tr", t).filter((r) => r.querySelector("td")), key = (r) => (r.children[ci] ? r.children[ci].textContent.trim() : ""), num = (v) => { const n = parseFloat(v.replace(/[^\d.-]/g, "")); return /\d/.test(v) && !Number.isNaN(n) ? n : null; };
    if (rows.length < 2) return; const last = rows[rows.length - 1], keepLast = /^(total|sum|gesamt)/i.test(last.textContent.trim()), list = keepLast ? rows.slice(0, -1) : rows, nums = list.every((r) => !key(r) || num(key(r)) !== null), up = t._up = !t._up;
    const s = [...list].sort((a, b) => (nums ? (num(key(a)) ?? Infinity) - (num(key(b)) ?? Infinity) : key(a).localeCompare(key(b), undefined, { numeric: true })) * (up ? 1 : -1)), home = list[0].parentNode; s.forEach((r) => home.insertBefore(r, keepLast ? last : null)); X.dirty(); OX.toast(up ? "Sorted upwards. Press again to turn it around." : "Sorted downwards.");
  };
  const picked = () => { X.back(); const s = X.sel(); if (!s.rangeCount) return []; const r = s.getRangeAt(0), l = $$("p,h1,h2,h3,h4,li", body).filter((n) => r.intersectsNode(n)); return l.length ? l : [X.blockOf(s.anchorNode)].filter(Boolean); };
  X.lines = (a) => { X.keep(); OX.menu(a, [["", "As the look has it"], ["1", "Tight (1)"], ["1.15", "1.15"], ["1.5", "One and a half"], ["2", "Double"], ["2.5", "Very wide"]].map(([v, l]) => ({ label: l, on: () => { picked().forEach((n) => { n.style.lineHeight = v; if (!n.getAttribute("style")) n.removeAttribute("style"); }); X.dirty(); } }))); };
  X.letters = (a) => {
    X.keep(); const go = (f) => { X.back(); const s = X.sel(); if (s.isCollapsed) return OX.toast("Mark some words first"); document.execCommand("insertText", false, f(String(s))); X.dirty(); };
    OX.menu(a, [["UPPER CASE", (t) => t.toUpperCase()], ["lower case", (t) => t.toLowerCase()], ["Title Case", (t) => t.toLowerCase().replace(/(^|[\s(“"-])(\p{L})/gu, (_m, p, c) => p + c.toUpperCase())], ["Sentence case", (t) => t.toLowerCase().replace(/(^\s*|[.!?]\s+)(\p{L})/gu, (_m, p, c) => p + c.toUpperCase())]].map(([l, f]) => ({ label: l, on: () => go(f) })));
  };

  // ───────────────────────── calm, goal, templates ─────────────────────────
  X.calm = () => { const on = document.body.classList.toggle("xd-calm"); if (on) OX.toast("Only the page. F9 brings everything back."); };
  X.goal = async () => { const k = "xd-goal-" + FID, v = await OX.ask("Word goal", "How many words shall it be? (0: no goal)", localStorage.getItem(k) || "500"); if (v === null) return; try { +v > 0 ? localStorage.setItem(k, +v) : localStorage.removeItem(k); } catch (e) { /* */ } goal(); };
  function goal() { let n = 0; try { n = +localStorage.getItem("xd-goal-" + FID); } catch (e) { /* */ } let b = $("#xdGoal"); if (!n) { if (b) b.remove(); return; } if (!b) { b = document.createElement("span"); b.id = "xdGoal"; b.className = "xd-goal"; $("#xdCount").after(b); } const w = X.getWords(), p = Math.min(100, Math.round((w / n) * 100)); b.innerHTML = `<i style="--p:${p}%"></i>${p >= 100 ? "Goal reached 🎉" : `${p}% of ${n}`}`; }
  body.addEventListener("input", () => { clearTimeout(goal.t); goal.t = setTimeout(goal, 400); }); goal();
  X.template = async () => { const n = await OX.ask("Keep as my template", "Its name", B.file.name.replace(/\.ehdoc$/i, "")); if (!n) return; try { await OX.api(`/files/office/api/${FID}/template/`, { name: n, content: X.current() }); OX.toast("Kept in your folder “Templates”. You find it in the gallery of the Office home.", "ok", 6000); } catch (e) { OX.fail(e); } };
  if (!doc.look && !RO && !body.textContent.trim() && !B.guest) { doc.look = OXW.named("office"); X.applyPage(); }
})();
