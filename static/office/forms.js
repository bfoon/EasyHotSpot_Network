/* EasyOffice Forms builder: questions (22 kinds), pages, "show only if" rules, quizzes, a live phone preview,
   sharing (link, QR, poster, WhatsApp) and the answers with charts, one by one, or as a table. */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  const F = B.form, TYPES = B.types, API = `/files/forms/api/${F.id}/`;
  let tab = B.tab || "build", cur = null, responses = null, oneI = 0;
  const ICON = { short: "bi-input-cursor-text", long: "bi-text-paragraph", email: "bi-envelope", phone: "bi-telephone", number: "bi-123", date: "bi-calendar-date", time: "bi-clock",
    choice: "bi-ui-radios", checks: "bi-ui-checks", dropdown: "bi-menu-button-wide", yesno: "bi-toggle-on", rating: "bi-star", scale: "bi-sliders2", nps: "bi-speedometer2",
    slider: "bi-sliders", ranking: "bi-sort-numeric-down", matrix: "bi-grid-3x3", file: "bi-paperclip", signature: "bi-pen", location: "bi-geo-alt", consent: "bi-check2-square",
    section: "bi-layout-split", text: "bi-card-text" };
  const CHOICE = ["choice", "checks", "dropdown", "ranking"];
  const COLORS = ["#0891b2", "#0b7a4b", "#2563eb", "#7c3aed", "#db2777", "#dc2626", "#d97706", "#475569", "#0f172a"];
  const color = () => (F.settings.color || "#0891b2");

  // ───────────────────────── saving ─────────────────────────
  const saver = OX.saver({ status: $("#oxSave"), delay: 900, save: async () => {
    const d = await OX.api(API, { title: F.title, description: F.description, questions: F.questions, settings: F.settings, accepting: F.accepting });
    Object.assign(F, { url: d.form.url, token: d.form.token, link: d.form.link }); reloadPhone();
  } });
  const dirty = () => saver.dirty();
  let phoneT = 0;
  function reloadPhone() { clearTimeout(phoneT); phoneT = setTimeout(() => { const fr = $("#fbFrame"); if (fr) fr.src = F.link + "?preview=1&t=" + Date.now(); }, 250); }
  $("#fbOpen").onchange = (e) => { F.accepting = e.target.checked; dirty(); OX.toast(F.accepting ? "The form takes answers again" : "The form is closed — people see a message instead", F.accepting ? "ok" : ""); };
  $("#fbPreview").href = F.link + "?preview=1";

  // ───────────────────────── tabs ─────────────────────────
  function render() {
    $$("#fbTabs [data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    $("#fbTitle").textContent = F.title;
    document.documentElement.style.setProperty("--c", color());
    history.replaceState(null, "", "?tab=" + tab);
    ({ build, settings, share, results })[tab]();
  }
  $$("#fbTabs [data-tab]").forEach((b) => (b.onclick = () => { tab = b.dataset.tab; render(); }));

  // ───────────────────────── questions ─────────────────────────
  const qid = () => { let i = F.questions.length + 1; while (F.questions.some((q) => q.id === "q" + i)) i++; return "q" + i; };
  function build() {
    $("#fbBody").innerHTML = `<div class="fb-grid"><div>
      <div class="fb-head" style="--c:${color()}"><input id="fbT" value="${esc(F.title)}" placeholder="Name of the form"><textarea id="fbD" rows="2" placeholder="A few words for the people who answer">${esc(F.description)}</textarea></div>
      <div id="fbQs"></div>
      <div class="fb-add"><div class="small fw-semibold mb-2"><i class="bi bi-plus-circle"></i> Add a question</div><div class="fb-types">${Object.entries(TYPES).map(([k, v]) => `<button data-add="${k}"><i class="bi ${ICON[k]}"></i>${esc(v)}</button>`).join("")}</div></div>
    </div><aside class="fb-phone"><div class="frame"><iframe id="fbFrame" title="Preview"></iframe></div><div class="cap"><i class="bi bi-phone"></i> What people see on their phones (updates as you type)</div></aside></div>`;
    $("#fbT").oninput = (e) => { F.title = e.target.value; $("#fbTitle").textContent = F.title; dirty(); };
    $("#fbD").oninput = (e) => { F.description = e.target.value; dirty(); };
    $$("[data-add]").forEach((b) => (b.onclick = () => addQ(b.dataset.add)));
    questions(); reloadPhone();
  }
  function addQ(type, at) {
    const q = { id: qid(), type, title: { section: "New page", text: "Something to read", consent: "I agree to the terms." }[type] || "", help: "", required: false };
    if (CHOICE.includes(type)) q.options = ["Option 1", "Option 2"];
    if (type === "matrix") { q.rows = ["Row 1", "Row 2"]; q.cols = ["Bad", "OK", "Good"]; }
    if (type === "scale") { q.min = 1; q.max = 5; q.low = "Not at all"; q.high = "Very much"; }
    if (type === "slider") { q.min = 0; q.max = 100; q.step = 1; }
    if (type === "rating") q.max = 5;
    if (type === "file") q.max = 3;
    const i = at === undefined ? F.questions.length : at;
    F.questions.splice(i, 0, q); cur = q.id; dirty(); questions();
    setTimeout(() => { const el = $(`.fb-q[data-q="${q.id}"] [data-f=title]`); if (el) { el.focus(); el.scrollIntoView({ block: "center", behavior: "smooth" }); } }, 30);
  }
  function summaryOf(q) {
    if (CHOICE.includes(q.type)) return (q.options || []).slice(0, 8).map((o) => `<span>${esc(o)}</span>`).join("") + (q.other ? "<span><i>Other…</i></span>" : "");
    if (q.type === "matrix") return `${(q.rows || []).length} rows × ${(q.cols || []).length} columns`;
    if (q.type === "scale") return `${q.min ?? 1} ${esc(q.low || "")} … ${q.max ?? 5} ${esc(q.high || "")}`;
    if (q.type === "rating") return "★".repeat(q.max || 5);
    if (q.type === "nps") return "0 … 10";
    return "";
  }
  function questions() {
    const host = $("#fbQs"); if (!host) return;
    const quiz = !!F.settings.quiz;
    host.innerHTML = F.questions.map((q, i) => {
      const on = q.id === cur, lg = q.logic && F.questions.find((x) => x.id === q.logic.q);
      if (!on) return `<div class="fb-q ${q.type === "section" ? "section" : ""}" data-q="${q.id}" draggable="true"><i class="bi bi-grip-horizontal grip"></i>
        <div class="ty"><i class="bi ${ICON[q.type]}"></i> ${esc(TYPES[q.type])}${quiz && q.answer !== undefined ? ` · <i class="bi bi-mortarboard"></i> ${q.points || 1} pt` : ""}</div>
        <div class="qt">${i + 1}. ${esc(q.title || "(no question yet)")}${q.required ? ' <span class="req">*</span>' : ""}</div>${q.help ? `<div class="qh">${esc(q.help)}</div>` : ""}
        ${lg ? `<div class="lg"><i class="bi bi-signpost-split"></i> Only if “${esc(lg.title.slice(0, 40))}” ${esc({ eq: "is", neq: "is not", has: "contains", gt: ">", lt: "<", answered: "is answered", empty: "is empty" }[q.logic.op])} ${esc(q.logic.v ?? "")}</div>` : ""}
        <div class="mini">${summaryOf(q)}</div></div>`;
      return `<div class="fb-q on ${q.type === "section" ? "section" : ""}" data-q="${q.id}"><div class="fb-edit">${editor(q, i)}</div></div>`;
    }).join("") || `<div class="ox-tipcard mb-2"><i class="bi bi-lightbulb"></i><div>Pick a kind of question below. Tip: a “New page” splits a long form into steps.</div></div>`;
    $$(".fb-q", host).forEach((el) => {
      const q = F.questions.find((x) => x.id === el.dataset.q);
      if (q.id !== cur) el.onclick = () => { cur = q.id; questions(); };
      else wireEditor(el, q);
      el.ondragstart = (e) => e.dataTransfer.setData("text/fq", q.id);
      el.ondragover = (e) => e.preventDefault();
      el.ondrop = (e) => { e.preventDefault(); const from = F.questions.findIndex((x) => x.id === e.dataTransfer.getData("text/fq")), to = F.questions.indexOf(q); if (from < 0 || from === to) return; const [m] = F.questions.splice(from, 1); F.questions.splice(to, 0, m); dirty(); questions(); };
    });
  }
  function editor(q, i) {
    const t = q.type, quiz = !!F.settings.quiz, earlier = F.questions.slice(0, i).filter((x) => !["section", "text"].includes(x.type));
    let h = `<div class="d-flex gap-2 align-items-start"><span class="fw-bold pt-1">${i + 1}.</span><div class="flex-grow-1">
      <input class="form-control fw-semibold" data-f="title" value="${esc(q.title)}" placeholder="${t === "section" ? "Title of the page" : t === "text" ? "A heading" : "The question"}">
      <input class="form-control form-control-sm mt-1" data-f="help" value="${esc(q.help || "")}" placeholder="${t === "text" ? "The text people read" : "Help text (optional)"}"></div>
      <select class="form-select form-select-sm" style="width:170px" data-type>${Object.entries(TYPES).map(([k, v]) => `<option value="${k}" ${k === t ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>`;
    if (CHOICE.includes(t)) {
      const multi = t === "checks", right = q.answer;
      h += `<label class="t">${t === "ranking" ? "Items to put in order" : "Answers"}</label><div data-opts>${(q.options || []).map((o, k) => `<div class="fb-opt"><span class="mk ${multi ? "sq" : ""}"></span><input type="text" value="${esc(o)}" data-o="${k}">
        ${quiz && t !== "ranking" ? `<button data-right="${k}" title="The right answer" class="${(Array.isArray(right) ? right : [right]).includes(o) ? "right" : ""}"><i class="bi bi-check-circle${(Array.isArray(right) ? right : [right]).includes(o) ? "-fill" : ""}"></i></button>` : ""}
        <button data-ox="${k}" title="Remove"><i class="bi bi-x-lg"></i></button></div>`).join("")}</div>
        <div class="d-flex gap-3 align-items-center"><button class="btn btn-sm btn-link px-0" data-oadd>+ Add an answer</button><button class="btn btn-sm btn-link px-0" data-obulk>Paste a list</button>
        ${t !== "ranking" ? `<label class="small"><input type="checkbox" data-b="other" ${q.other ? "checked" : ""}> “Other” with a box</label>` : ""}<label class="small"><input type="checkbox" data-b="shuffle" ${q.shuffle ? "checked" : ""}> Shuffle</label></div>`;
      if (t === "checks") h += `<div class="row g-2"><div class="col-6"><label class="t">At least</label><input type="number" class="form-control form-control-sm" data-n="min" value="${q.min ?? ""}"></div><div class="col-6"><label class="t">At most</label><input type="number" class="form-control form-control-sm" data-n="max" value="${q.max ?? ""}"></div></div>`;
    }
    if (t === "matrix") h += `<div class="row g-2"><div class="col-6"><label class="t">Rows (one per line)</label><textarea class="form-control form-control-sm" rows="4" data-lines="rows">${esc((q.rows || []).join("\n"))}</textarea></div>
      <div class="col-6"><label class="t">Columns (one per line)</label><textarea class="form-control form-control-sm" rows="4" data-lines="cols">${esc((q.cols || []).join("\n"))}</textarea></div></div>`;
    if (["number", "slider", "scale"].includes(t)) h += `<div class="row g-2"><div class="col-4"><label class="t">From</label><input type="number" class="form-control form-control-sm" data-n="min" value="${q.min ?? ""}"></div><div class="col-4"><label class="t">To</label><input type="number" class="form-control form-control-sm" data-n="max" value="${q.max ?? ""}"></div>
      ${t === "slider" ? `<div class="col-4"><label class="t">Step</label><input type="number" class="form-control form-control-sm" data-n="step" value="${q.step ?? 1}"></div>` : ""}</div>`;
    if (t === "scale") h += `<div class="row g-2"><div class="col-6"><label class="t">Word at the low end</label><input class="form-control form-control-sm" data-f="low" value="${esc(q.low || "")}"></div><div class="col-6"><label class="t">At the high end</label><input class="form-control form-control-sm" data-f="high" value="${esc(q.high || "")}"></div></div>`;
    if (t === "rating") h += `<label class="t">Stars</label><select class="form-select form-select-sm" style="width:120px" data-n="max">${[3, 4, 5, 7, 10].map((n) => `<option ${n === (q.max || 5) ? "selected" : ""}>${n}</option>`).join("")}</select>`;
    if (t === "short") h += `<div class="row g-2"><div class="col-6"><label class="t">Must look like (optional)</label><select class="form-select form-select-sm" data-pattern><option value="">Anything</option><option value="^[A-Za-z][A-Za-z '-]+$" ${q.pattern === "^[A-Za-z][A-Za-z '-]+$" ? "selected" : ""}>A name (letters only)</option><option value="^\\d+$" ${q.pattern === "^\\d+$" ? "selected" : ""}>Digits only</option><option value="^[A-Z0-9]{4,}$" ${q.pattern === "^[A-Z0-9]{4,}$" ? "selected" : ""}>A code (CAPITALS and digits)</option></select></div>
      <div class="col-6"><label class="t">Placeholder</label><input class="form-control form-control-sm" data-f="placeholder" value="${esc(q.placeholder || "")}"></div></div>`;
    if (t === "file") h += `<div class="row g-2"><div class="col-6"><label class="t">Kind of files</label><select class="form-select form-select-sm" data-f="accept">${[["", "Any file"], ["image/*", "Pictures"], [".pdf", "PDF"], [".pdf,.doc,.docx", "Documents"], ["video/*", "Videos"]].map(([v, l]) => `<option value="${v}" ${(q.accept || "") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
      <div class="col-6"><label class="t">How many</label><input type="number" min="1" max="10" class="form-control form-control-sm" data-n="max" value="${q.max ?? 3}"></div></div><div class="small text-muted mt-1">Files go into your Files, in “Form uploads”. Up to 25 MB each.</div>`;
    if (quiz && ["short", "number", "yesno", "slider", "scale", "rating"].includes(t)) h += `<label class="t"><i class="bi bi-mortarboard"></i> Right answer${t === "short" ? " (several allowed, one per line)" : ""}</label>${t === "yesno" ? `<select class="form-select form-select-sm" style="width:140px" data-answer><option value=""></option><option ${q.answer === "Yes" ? "selected" : ""}>Yes</option><option ${q.answer === "No" ? "selected" : ""}>No</option></select>` : t === "short" ? `<textarea class="form-control form-control-sm" rows="2" data-answer>${esc(Array.isArray(q.answer) ? q.answer.join("\n") : q.answer || "")}</textarea>` : `<input type="number" class="form-control form-control-sm" style="width:140px" data-answer value="${q.answer ?? ""}">`}`;
    if (quiz && !["section", "text", "file", "signature", "location", "consent", "matrix", "ranking"].includes(t)) h += `<div class="row g-2"><div class="col-4"><label class="t">Points</label><input type="number" class="form-control form-control-sm" data-n="points" value="${q.points ?? 1}"></div><div class="col-8"><label class="t">Shown after answering</label><input class="form-control form-control-sm" data-f="feedback" value="${esc(q.feedback || "")}" placeholder="Why this is the answer"></div></div>`;
    if (earlier.length) {
      const lg = q.logic || {};
      h += `<label class="t"><i class="bi bi-signpost-split"></i> Show this only if…</label><div class="d-flex gap-1 flex-wrap"><select class="form-select form-select-sm" style="max-width:220px" data-lq><option value="">Always show</option>${earlier.map((x) => `<option value="${x.id}" ${lg.q === x.id ? "selected" : ""}>${esc((x.title || x.id).slice(0, 50))}</option>`).join("")}</select>
        <select class="form-select form-select-sm" style="width:130px" data-lop ${lg.q ? "" : "hidden"}>${[["eq", "is"], ["neq", "is not"], ["has", "contains"], ["gt", "more than"], ["lt", "less than"], ["answered", "is answered"], ["empty", "is empty"]].map(([v, l]) => `<option value="${v}" ${lg.op === v ? "selected" : ""}>${l}</option>`).join("")}</select>
        ${lg.q ? logicValue(lg) : ""}</div>`;
    }
    h += `<div class="fb-bar">${!["section", "text"].includes(t) ? `<div class="form-check form-switch m-0"><input class="form-check-input" type="checkbox" data-b="required" ${q.required ? "checked" : ""} id="rq${q.id}"><label class="form-check-label small" for="rq${q.id}">Required</label></div>` : ""}
      <span class="ms-auto"></span><button data-act="up" title="Up"><i class="bi bi-arrow-up"></i></button><button data-act="down" title="Down"><i class="bi bi-arrow-down"></i></button>
      <button data-act="copy" title="Copy"><i class="bi bi-copy"></i></button><button data-act="del" title="Delete"><i class="bi bi-trash"></i></button><button data-act="close" title="Done"><i class="bi bi-chevron-up"></i></button></div>`;
    return h;
  }
  function logicValue(lg) {
    if (["answered", "empty"].includes(lg.op)) return "";
    const src = F.questions.find((x) => x.id === lg.q) || {};
    const opts = CHOICE.includes(src.type) ? src.options : src.type === "yesno" ? ["Yes", "No"] : null;
    return opts ? `<select class="form-select form-select-sm" style="max-width:180px" data-lv>${opts.map((o) => `<option ${String(lg.v) === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`
      : `<input class="form-control form-control-sm" style="width:140px" data-lv value="${esc(lg.v ?? "")}">`;
  }
  function wireEditor(el, q) {
    const up = () => { dirty(); };
    $$("[data-f]", el).forEach((i) => (i.oninput = () => { q[i.dataset.f] = i.value; up(); }));
    $$("[data-n]", el).forEach((i) => (i.oninput = () => { if (i.value === "") delete q[i.dataset.n]; else q[i.dataset.n] = +i.value; up(); }));
    $$("[data-b]", el).forEach((i) => (i.onchange = () => { q[i.dataset.b] = i.checked || undefined; up(); }));
    $$("[data-lines]", el).forEach((i) => (i.oninput = () => { q[i.dataset.lines] = i.value.split("\n").map((s) => s.trim()).filter(Boolean); up(); }));
    const pat = $("[data-pattern]", el); if (pat) pat.onchange = () => { q.pattern = pat.value || undefined; q.pattern_msg = pat.value ? pat.options[pat.selectedIndex].text.replace(/^A /, "Write a ") : undefined; up(); };
    $("[data-type]", el).onchange = (e) => {
      const nt = e.target.value; q.type = nt;
      if (CHOICE.includes(nt) && !q.options) q.options = ["Option 1", "Option 2"];
      if (nt === "matrix" && !q.rows) { q.rows = ["Row 1"]; q.cols = ["Bad", "OK", "Good"]; }
      delete q.answer; up(); questions();
    };
    $$("[data-o]", el).forEach((i) => (i.oninput = () => { const k = +i.dataset.o, old = q.options[k]; q.options[k] = i.value; if (q.answer === old) q.answer = i.value; if (Array.isArray(q.answer)) q.answer = q.answer.map((a) => (a === old ? i.value : a)); up(); }));
    $$("[data-o]", el).forEach((i) => (i.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); q.options.splice(+i.dataset.o + 1, 0, ""); up(); questions(); const n = $(`.fb-q.on [data-o="${+i.dataset.o + 1}"]`); if (n) n.focus(); } }));
    $$("[data-ox]", el).forEach((b) => (b.onclick = () => { q.options.splice(+b.dataset.ox, 1); up(); questions(); }));
    $$("[data-right]", el).forEach((b) => (b.onclick = () => {
      const o = q.options[+b.dataset.right];
      if (q.type === "checks") { const a = Array.isArray(q.answer) ? q.answer.slice() : []; q.answer = a.includes(o) ? a.filter((x) => x !== o) : a.concat(o); if (!q.answer.length) delete q.answer; }
      else q.answer = q.answer === o ? undefined : o;
      if (q.answer !== undefined && q.points === undefined) q.points = 1;
      up(); questions();
    }));
    const oa = $("[data-oadd]", el); if (oa) oa.onclick = () => { q.options.push(`Option ${q.options.length + 1}`); up(); questions(); const n = $$(".fb-q.on [data-o]").pop(); if (n) { n.focus(); n.select(); } };
    const ob = $("[data-obulk]", el); if (ob) ob.onclick = async () => { const r = await OX.dialog({ title: "Paste a list", body: `<textarea class="form-control" rows="8" name="v" placeholder="One answer per line">${esc(q.options.join("\n"))}</textarea>`, buttons: [{ label: "Cancel", value: false }, { label: "Use", value: true, cls: "btn-primary" }] }); if (r && r.value) { q.options = r.form.v.split("\n").map((s) => s.trim()).filter(Boolean).slice(0, 60); up(); questions(); } };
    const ans = $("[data-answer]", el);
    if (ans) ans.oninput = () => { const v = ans.value.trim(); if (!v) delete q.answer; else q.answer = q.type === "short" ? v.split("\n").map((s) => s.trim()).filter(Boolean) : ["number", "slider", "scale", "rating"].includes(q.type) ? +v : v; if (q.answer !== undefined && q.points === undefined) q.points = 1; up(); };
    const lq = $("[data-lq]", el), lop = $("[data-lop]", el);
    if (lq) {
      lq.onchange = () => { if (!lq.value) delete q.logic; else q.logic = { q: lq.value, op: (q.logic && q.logic.op) || "eq", v: "" }; const src = F.questions.find((x) => x.id === lq.value); if (src && CHOICE.includes(src.type)) q.logic.v = src.options[0]; if (src && src.type === "yesno") q.logic.v = "Yes"; up(); questions(); };
      lop.onchange = () => { q.logic.op = lop.value; up(); questions(); };
      const lv = $("[data-lv]", el); if (lv) lv.oninput = lv.onchange = () => { q.logic.v = isNaN(+lv.value) || lv.value === "" ? lv.value : lv.tagName === "INPUT" && ["gt", "lt"].includes(q.logic.op) ? +lv.value : lv.value; up(); };
    }
    $$("[data-act]", el).forEach((b) => (b.onclick = (e) => {
      e.stopPropagation();
      const i = F.questions.indexOf(q), a = b.dataset.act;
      if (a === "up" && i > 0) [F.questions[i - 1], F.questions[i]] = [F.questions[i], F.questions[i - 1]];
      if (a === "down" && i < F.questions.length - 1) [F.questions[i + 1], F.questions[i]] = [F.questions[i], F.questions[i + 1]];
      if (a === "copy") { const c = JSON.parse(JSON.stringify(q)); c.id = qid(); c.title += " (copy)"; F.questions.splice(i + 1, 0, c); cur = c.id; }
      if (a === "del") { F.questions.splice(i, 1); F.questions.forEach((x) => { if (x.logic && x.logic.q === q.id) delete x.logic; }); cur = null; }
      if (a === "close") cur = null;
      dirty(); questions();
    }));
  }

  // ───────────────────────── settings ─────────────────────────
  function settings() {
    const s = F.settings, chk = (k, label, help) => `<label class="d-flex gap-2 align-items-start mb-2"><input type="checkbox" class="form-check-input mt-1" data-s="${k}" ${s[k] ? "checked" : ""}><span><b class="small">${label}</b>${help ? `<br><span class="small text-muted">${help}</span>` : ""}</span></label>`;
    $("#fbBody").innerHTML = `<div class="row g-3"><div class="col-lg-6"><div class="fb-panel">
      <h6>Look</h6><div class="fb-colors mb-2">${COLORS.map((c) => `<button style="background:${c}" data-color="${c}" class="${c === color() ? "on" : ""}"></button>`).join("")}</div>
      <label class="small text-muted">Picture at the top (optional)</label><div class="d-flex gap-2 align-items-center mb-2">${s.cover ? `<img src="${esc(s.cover)}" style="height:44px;border-radius:8px">` : ""}<button class="btn btn-sm btn-light" data-cover><i class="bi bi-image"></i> ${s.cover ? "Change" : "Choose"}</button>${s.cover ? `<button class="btn btn-sm btn-link text-danger" data-nocover>remove</button>` : ""}</div>
      <label class="small text-muted">Text on the send button</label><input class="form-control form-control-sm mb-2" data-t="button" value="${esc(s.button || "")}" placeholder="Send">
      ${chk("progress", "Show a progress bar", "On forms with several pages.")}${chk("shuffle", "Shuffle the questions", "Each person sees them in a different order (pages stay in place).")}
      <h6 class="mt-3">Quiz</h6>${chk("quiz", "Make this a quiz", "Give right answers and points to questions; answers are marked at once.")}
      ${s.quiz ? chk("show_score", "Show the score after sending", "") + chk("show_answers", "Show which answers were right", "With your explanations.") : ""}
    </div></div><div class="col-lg-6"><div class="fb-panel">
      <h6>Who can answer</h6>${chk("login", "Only people with an account on this box", "They sign in first; their name is kept with the answer.")}
      ${chk("once", "One answer per person or phone", "")}
      <div class="row g-2"><div class="col-6"><label class="small text-muted">Close on</label><input type="date" class="form-control form-control-sm" data-t="close_at" value="${esc((s.close_at || "").slice(0, 10))}"></div>
        <div class="col-6"><label class="small text-muted">Stop after this many answers</label><input type="number" min="0" class="form-control form-control-sm" data-i="limit" value="${s.limit || ""}" placeholder="No limit"></div></div>
      <h6 class="mt-3">After sending</h6><label class="small text-muted">Thank-you message</label><textarea class="form-control form-control-sm mb-2" rows="2" data-t="thanks" placeholder="Thank you! Your answers were sent.">${esc(s.thanks || "")}</textarea>
      <label class="small text-muted">Then go to this web page (optional)</label><input class="form-control form-control-sm mb-2" data-t="redirect" value="${esc(s.redirect || "")}" placeholder="https://…">
      <h6 class="mt-3">Answers</h6>${chk("live_sheet", "Keep a live spreadsheet in Files", "Every answer is added to a Sheets file as it arrives — sort it, chart it, pivot it.")}
      ${chk("notify", "Tell me about each answer", "A notice on the dashboard of the box.")}
    </div></div></div>`;
    $$("[data-color]").forEach((b) => (b.onclick = () => { s.color = b.dataset.color; dirty(); settings(); }));
    $$("[data-s]").forEach((i) => (i.onchange = () => { s[i.dataset.s] = i.checked; dirty(); if (i.dataset.s === "quiz") settings(); }));
    $$("[data-t]").forEach((i) => (i.oninput = () => { s[i.dataset.t] = i.value; dirty(); }));
    $$("[data-i]").forEach((i) => (i.oninput = () => { s[i.dataset.i] = +i.value || 0; dirty(); }));
    const cv = $("[data-cover]"); if (cv) cv.onclick = async () => { const got = await OX.pick({ kinds: "image", title: "A picture for the top of the form" }); if (got[0]) { s.cover = `/api/v1/files/files/${got[0].id}/content?inline=1`; dirty(); settings(); } };
    const nc = $("[data-nocover]"); if (nc) nc.onclick = () => { delete s.cover; dirty(); settings(); };
  }

  // ───────────────────────── share ─────────────────────────
  function share() {
    const url = F.url || location.origin + F.link, wa = `https://wa.me/?text=${encodeURIComponent(F.title + " — " + url)}`;
    $("#fbBody").innerHTML = `<div class="fb-panel"><div class="fb-share"><div>
      <h6>The link</h6><div class="input-group mb-2"><input class="form-control" value="${esc(url)}" readonly id="fbUrl"><button class="btn btn-primary" id="fbCopy"><i class="bi bi-clipboard"></i> Copy</button></div>
      <div class="d-flex flex-wrap gap-2 mb-3"><a class="btn btn-sm btn-success" href="${esc(wa)}" target="_blank" rel="noopener"><i class="bi bi-whatsapp"></i> Send on WhatsApp</a>
        <a class="btn btn-sm btn-light" href="mailto:?subject=${encodeURIComponent(F.title)}&body=${encodeURIComponent(url)}"><i class="bi bi-envelope"></i> Email</a>
        <a class="btn btn-sm btn-light" href="${API}poster.pdf" target="_blank"><i class="bi bi-printer"></i> Poster with QR to print</a>
        <a class="btn btn-sm btn-light" href="${API}qr.png" download="form-qr.png"><i class="bi bi-qr-code"></i> Download the QR</a></div>
      <h6>Fill in answers for people</h6><p class="small text-muted mb-1">A link that already has some answers in it — e.g. the shop's name on a poster in that shop.</p>
      <div class="d-flex gap-2 mb-2"><select class="form-select form-select-sm" style="max-width:240px" id="fbPreQ">${F.questions.filter((q) => ["short", "dropdown", "choice", "email", "phone", "number"].includes(q.type)).map((q) => `<option value="${q.id}">${esc(q.title.slice(0, 40))}</option>`).join("")}</select><input class="form-control form-control-sm" id="fbPreV" placeholder="Answer"><button class="btn btn-sm btn-light" id="fbPreGo">Make link</button></div>
      <input class="form-control form-control-sm mb-3" id="fbPreOut" readonly placeholder="The link appears here">
      <h6>On this box's Wi-Fi</h6><p class="small text-muted">People connected to your hotspot can open it even before they buy a voucher if you add this box's address to the Walled garden.</p>
      <h6 class="mt-3">A new link</h6><p class="small text-muted mb-1">The old link and QR stop working (for example after a poster was put in the wrong place).</p><button class="btn btn-sm btn-outline-danger" id="fbNewLink"><i class="bi bi-arrow-repeat"></i> Make a new link</button>
    </div><div class="qr"><img src="${API}qr.png?${F.token}" alt="QR code"><div class="small text-muted mt-1">People scan this with their phone camera</div></div></div></div>`;
    $("#fbCopy").onclick = () => { navigator.clipboard.writeText(url).then(() => OX.toast("Link copied", "ok")); };
    const pg = $("#fbPreGo"); if (pg) pg.onclick = () => { $("#fbPreOut").value = `${url}?q_${$("#fbPreQ").value}=${encodeURIComponent($("#fbPreV").value)}`; $("#fbPreOut").select(); };
    $("#fbNewLink").onclick = async () => { if (!(await OX.confirm("Make a new link?", "The old link and QR code stop working at once.", "New link", true))) return; const d = await OX.api(API, { new_link: true }); Object.assign(F, { url: d.form.url, token: d.form.token, link: d.form.link }); $("#fbPreview").href = F.link + "?preview=1"; share(); OX.toast("New link ready", "ok"); };
  }

  // ───────────────────────── answers ─────────────────────────
  async function results(sub) {
    sub = sub || results.sub || "summary"; results.sub = sub;
    const host = $("#fbBody");
    if (!responses) { host.innerHTML = `<div class="text-muted p-4"><span class="spinner-border spinner-border-sm"></span> Loading the answers…</div>`; try { const d = await OX.api(API + "responses/"); responses = d.responses; $("#fbCount").textContent = responses.length; } catch (e) { return OX.fail(e); } }
    const R = responses, qs = F.questions.filter((q) => !["section", "text"].includes(q.type));
    const secs = R.map((r) => r.seconds).filter(Boolean).sort((a, b) => a - b), med = secs.length ? secs[secs.length >> 1] : 0;
    const last = R.length ? R.map((r) => r.at).sort().pop() : null, scored = R.filter((r) => r.max);
    host.innerHTML = `<div class="fr-tiles"><div><b>${R.length}</b><small>answers</small></div><div><b>${last ? esc(OX.ago(last)) : "—"}</b><small>latest</small></div>
      <div><b>${med ? (med >= 60 ? Math.round(med / 60) + " min" : med + " s") : "—"}</b><small>typical time to answer</small></div>
      <div><b>${scored.length ? Math.round(scored.reduce((s, r) => s + r.score / r.max, 0) / scored.length * 100) + "%" : R.filter((r) => r.at > new Date(Date.now() - 864e5).toISOString()).length}</b><small>${scored.length ? "average score" : "in the last 24 hours"}</small></div></div>
      <div class="d-flex flex-wrap gap-2 mb-3 align-items-center"><div class="fb-tabs">${[["summary", "Summary"], ["one", "One by one"], ["table", "Table"]].map(([k, l]) => `<button data-sub="${k}" class="${sub === k ? "on" : ""}">${l}</button>`).join("")}</div>
        <span class="ms-auto"></span><button class="btn btn-sm btn-success" data-x="sheet"><i class="bi bi-table"></i> Open in Sheets</button><a class="btn btn-sm btn-light" href="${API}export/xlsx/"><i class="bi bi-file-earmark-excel"></i> Excel</a>
        <a class="btn btn-sm btn-light" href="${API}export/csv/"><i class="bi bi-filetype-csv"></i> CSV</a><button class="btn btn-sm btn-light" data-x="reload" title="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
        <button class="btn btn-sm btn-outline-danger" data-x="clear" ${R.length ? "" : "disabled"}><i class="bi bi-trash"></i></button></div><div id="frBody"></div>`;
    $$("[data-sub]").forEach((b) => (b.onclick = () => results(b.dataset.sub)));
    $("[data-x=sheet]").onclick = async () => { try { const d = await OX.api(API + "export/sheet/"); window.open(d.url, "_blank"); } catch (e) { OX.fail(e); } };
    $("[data-x=reload]").onclick = () => { responses = null; results(); };
    $("[data-x=clear]").onclick = async () => { if (!(await OX.confirm("Delete all answers?", `All ${R.length} answers go. Files people sent stay in Files. This cannot be undone.`, "Delete all", true))) return; await OX.api(API + "responses/", { all: true }); responses = null; results(); };
    const body = $("#frBody");
    if (!R.length) { body.innerHTML = `<div class="ox-tipcard"><i class="bi bi-hourglass"></i><div>No answers yet. Share the link or print the poster (Share tab).</div></div>`; return; }
    if (sub === "summary") summary(body, qs, R);
    else if (sub === "one") one(body, qs, R);
    else table(body, qs, R);
  }
  const ans = (r, q) => (r.answers || {})[q.id];
  function summary(body, qs, R) {
    body.innerHTML = `<div class="fr-sum">${qs.map((q, i) => `<div class="fr-q" data-sq="${i}"><h6>${esc(q.title || q.id)}</h6><div class="n"></div><div class="cont"></div></div>`).join("")}</div>`;
    qs.forEach((q, i) => {
      const box = $(`[data-sq="${i}"]`), vals = R.map((r) => ans(r, q)).filter((v) => v !== undefined && v !== null && v !== "" && !(Array.isArray(v) && !v.length));
      $(".n", box).textContent = `${vals.length} of ${R.length} answered`;
      const c = $(".cont", box);
      const chart = (cats, values, type) => { c.innerHTML = `<div class="ch"></div>`; OXC.draw($(".ch", c), { type: type || (cats.length <= 5 ? "doughnut" : "bar"), cats, series: [{ name: "Answers", values }] }); };
      const count = (list) => { const m = new Map(); list.forEach((v) => m.set(String(v), (m.get(String(v)) || 0) + 1)); return m; };
      if (["choice", "dropdown", "yesno", "checks"].includes(q.type)) {
        const m = count([].concat(...vals.map((v) => (Array.isArray(v) ? v : [v]))));
        const order = (q.options || (q.type === "yesno" ? ["Yes", "No"] : [])).filter((o) => m.has(o)).concat([...m.keys()].filter((k) => !(q.options || ["Yes", "No"]).includes(k)));
        chart(order, order.map((k) => m.get(k)), q.type === "checks" ? "bar" : undefined);
        if (q.answer !== undefined) c.insertAdjacentHTML("beforeend", `<div class="small text-success"><i class="bi bi-check-circle"></i> Right answer: ${esc([].concat(q.answer).join(", "))} — ${vals.filter((v) => JSON.stringify([].concat(v).map(String).sort()) === JSON.stringify([].concat(q.answer).map(String).sort())).length} got it right</div>`);
      } else if (q.type === "rating") {
        const n = vals.map(Number), avg = n.reduce((a, b) => a + b, 0) / (n.length || 1), max = q.max || 5;
        c.innerHTML = `<div class="d-flex gap-3 align-items-center"><div><div class="fr-big">${avg.toFixed(1)}</div><div class="fr-stars">${"★".repeat(Math.round(avg))}${"☆".repeat(max - Math.round(avg))}</div></div><div class="ch flex-grow-1"></div></div>`;
        OXC.draw($(".ch", c), { type: "column", cats: Array.from({ length: max }, (_, k) => k + 1 + "★"), series: [{ name: "People", values: Array.from({ length: max }, (_, k) => n.filter((x) => x === k + 1).length) }] });
      } else if (q.type === "nps") {
        const n = vals.map(Number), pro = n.filter((x) => x >= 9).length, det = n.filter((x) => x <= 6).length, score = n.length ? Math.round((pro - det) / n.length * 100) : 0;
        c.innerHTML = `<div class="d-flex gap-3 align-items-center"><div><div class="fr-big">${score > 0 ? "+" : ""}${score}</div><div class="small text-muted">Net promoter score<br><span class="text-success">${pro} promoters</span> · <span class="text-danger">${det} detractors</span></div></div><div class="ch flex-grow-1"></div></div>`;
        OXC.draw($(".ch", c), { type: "column", cats: Array.from({ length: 11 }, (_, k) => String(k)), series: [{ name: "People", values: Array.from({ length: 11 }, (_, k) => n.filter((x) => x === k).length) }] });
      } else if (["number", "slider", "scale"].includes(q.type)) {
        const n = vals.map(Number).sort((a, b) => a - b), avg = n.reduce((a, b) => a + b, 0) / (n.length || 1);
        const m = count(n);
        c.innerHTML = `<div class="d-flex gap-3 align-items-center"><div><div class="fr-big">${(Math.round(avg * 10) / 10).toLocaleString()}</div><div class="small text-muted">average<br>${n[0]} – ${n[n.length - 1]}, middle ${n[n.length >> 1]}<br>total ${n.reduce((a, b) => a + b, 0).toLocaleString()}</div></div><div class="ch flex-grow-1"></div></div>`;
        const keys = [...m.keys()].map(Number).sort((a, b) => a - b).slice(0, 30);
        OXC.draw($(".ch", c), { type: "column", cats: keys.map(String), series: [{ name: "People", values: keys.map((k) => m.get(String(k))) }] });
      } else if (q.type === "matrix") {
        const cols = q.cols || [], rows = q.rows || [];
        c.innerHTML = `<div class="ch"></div>`;
        OXC.draw($(".ch", c), { type: "bar", stacked: true, cats: rows, series: cols.map((col) => ({ name: col, values: rows.map((row) => vals.filter((v) => v[row] === col).length) })) });
      } else if (q.type === "ranking") {
        const opts = q.options || [], pos = opts.map((o) => { const p = vals.map((v) => v.indexOf(o) + 1).filter((x) => x > 0); return p.reduce((a, b) => a + b, 0) / (p.length || 1); });
        const order = opts.map((o, k) => [o, pos[k]]).sort((a, b) => a[1] - b[1]);
        c.innerHTML = `<ol class="mb-0">${order.map(([o, p]) => `<li><b>${esc(o)}</b> <span class="small text-muted">average place ${p.toFixed(1)}</span></li>`).join("")}</ol>`;
      } else if (q.type === "date") {
        const m = count(vals.map((v) => String(v).slice(0, 10))), keys = [...m.keys()].sort();
        chart(keys, keys.map((k) => m.get(k)), "column");
      } else if (q.type === "location") {
        c.innerHTML = `<div class="fr-texts">${vals.slice(-50).reverse().map((v) => `<div><i class="bi bi-geo-alt text-danger"></i> <a href="https://www.openstreetmap.org/?mlat=${v.lat}&mlon=${v.lng}#map=17/${v.lat}/${v.lng}" target="_blank" rel="noopener">${v.lat}, ${v.lng}</a> <span class="small text-muted">± ${Math.round(v.acc || 0)} m</span></div>`).join("")}</div>`;
      } else if (q.type === "file") {
        c.innerHTML = `<div class="fr-texts">${[].concat(...vals).slice(-60).reverse().map((f) => `<div><i class="bi bi-paperclip"></i> ${f.id ? `<a href="/api/v1/files/files/${f.id}/content?inline=1" target="_blank">${esc(f.name)}</a>` : esc(f.name)} <span class="small text-muted">${OX.size(f.size)}</span></div>`).join("")}</div>`;
      } else if (q.type === "signature") {
        c.innerHTML = `<div class="d-flex flex-wrap gap-2">${vals.slice(-24).reverse().map((v) => (v && v.id ? `<img src="/api/v1/files/files/${v.id}/content?inline=1" style="height:60px;border:1px solid #e5e7eb;border-radius:8px;background:#fff">` : "")).join("")}</div>`;
      } else if (q.type === "consent") {
        c.innerHTML = `<div class="fr-big">${vals.length}</div><div class="small text-muted">agreed</div>`;
      } else {
        const words = new Map();
        vals.forEach((v) => String(v).toLowerCase().split(/[^\p{L}\p{N}']+/u).filter((w) => w.length > 3).forEach((w) => words.set(w, (words.get(w) || 0) + 1)));
        const top = [...words.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12);
        c.innerHTML = (top.length > 3 && vals.length > 4 ? `<div class="mb-2">${top.map(([w, n]) => `<span class="badge text-bg-light border me-1" style="font-size:${0.72 + Math.min(0.5, n / vals.length)}rem">${esc(w)} ${n}</span>`).join("")}</div>` : "") +
          `<div class="fr-texts">${vals.slice(-80).reverse().map((v) => `<div>${esc(v)}</div>`).join("")}</div>`;
      }
    });
  }
  function show(q, v) {
    if (v === undefined || v === null || v === "") return `<span class="text-muted">—</span>`;
    if (q.type === "file") return v.map((f) => (f.id ? `<a href="/api/v1/files/files/${f.id}/content?inline=1" target="_blank">${esc(f.name)}</a>` : esc(f.name))).join(", ");
    if (q.type === "signature") return v.id ? `<img src="/api/v1/files/files/${v.id}/content?inline=1" style="height:70px">` : "signed";
    if (q.type === "location") return `<a href="https://www.openstreetmap.org/?mlat=${v.lat}&mlon=${v.lng}#map=17/${v.lat}/${v.lng}" target="_blank" rel="noopener">${v.lat}, ${v.lng}</a>`;
    if (q.type === "matrix") return Object.entries(v).map(([k, x]) => `${esc(k)}: <b>${esc(x)}</b>`).join("<br>");
    if (q.type === "rating") return "★".repeat(+v);
    if (q.type === "consent") return "✓ agreed";
    if (Array.isArray(v)) return v.map(esc).join(", ");
    return esc(v).replace(/\n/g, "<br>");
  }
  function one(body, qs, R) {
    oneI = Math.max(0, Math.min(oneI, R.length - 1));
    const r = R[R.length - 1 - oneI];
    body.innerHTML = `<div class="fr-one"><div class="d-flex align-items-center gap-2 mb-2"><button class="btn btn-sm btn-light" data-p="-1"><i class="bi bi-chevron-left"></i></button><b>Answer ${r.n}</b><span class="text-muted small">${new Date(r.at).toLocaleString()}${r.user ? " · " + esc(r.user) : ""}${r.seconds ? ` · took ${r.seconds >= 60 ? Math.round(r.seconds / 60) + " min" : r.seconds + " s"}` : ""}</span>
      <button class="btn btn-sm btn-light" data-p="1"><i class="bi bi-chevron-right"></i></button>${r.max ? `<span class="badge text-bg-success ms-2">${r.score}/${r.max}</span>` : ""}<button class="btn btn-sm btn-outline-danger ms-auto" data-del><i class="bi bi-trash"></i></button></div>
      <dl class="mb-0">${qs.map((q) => `<dt>${esc(q.title || q.id)}</dt><dd>${show(q, ans(r, q))}</dd>`).join("")}</dl></div>`;
    $$("[data-p]", body).forEach((b) => (b.onclick = () => { oneI = (oneI - +b.dataset.p + R.length) % R.length; one(body, qs, R); }));
    $("[data-del]", body).onclick = async () => { if (!(await OX.confirm("Delete this answer?", "", "Delete", true))) return; await OX.api(API + "responses/", { ids: [r.id] }); responses = responses.filter((x) => x.id !== r.id); results("one"); };
  }
  function table(body, qs, R) {
    body.innerHTML = `<div class="fr-table"><table class="table table-sm table-hover mb-0"><thead><tr><th>No.</th><th>Sent</th>${R.some((r) => r.max) ? "<th>Score</th>" : ""}${qs.map((q) => `<th title="${esc(q.title)}">${esc((q.title || q.id).slice(0, 30))}</th>`).join("")}</tr></thead>
      <tbody>${R.slice().reverse().map((r) => `<tr><td>${r.n}</td><td>${new Date(r.at).toLocaleString()}</td>${R.some((x) => x.max) ? `<td>${r.max ? r.score + "/" + r.max : ""}</td>` : ""}${qs.map((q) => `<td>${show(q, ans(r, q))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }

  // ───────────────────────── more ─────────────────────────
  $("#fbMore").onclick = (e) => OX.menu(e.currentTarget, [
    { label: "Make a copy", icon: "bi-copy", on: async () => { try { const d = await OX.api(API + "copy/", {}); location.href = d.url; } catch (er) { OX.fail(er); } } },
    { label: "Poster to print", icon: "bi-printer", on: () => window.open(API + "poster.pdf", "_blank") },
    { label: "Open the answers in Sheets", icon: "bi-table", on: async () => { try { const d = await OX.api(API + "export/sheet/"); window.open(d.url, "_blank"); } catch (er) { OX.fail(er); } } },
    { sep: 1 }, { label: "Delete the form", icon: "bi-trash", on: async () => { if (await OX.confirm("Delete this form?", `“${esc(F.title)}” and its ${F.responses} answers. Files people sent stay in Files.`, "Delete", true)) { await OX.api(API + "delete/", {}); location.href = "/files/forms/"; } } }], { right: true });
  render();
})();
