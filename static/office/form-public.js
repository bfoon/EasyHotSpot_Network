/* EasyOffice Forms: answering a form (anyone with the link or the QR). Pages, "show only if" rules, every kind of
   question, files and a signature, the place you stand; answers are kept on the phone until they are sent. */
(function () {
  "use strict";
  const B = JSON.parse(document.getElementById("fpBoot").textContent);
  const S = B.settings || {}, root = document.getElementById("fp");
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const csrf = () => ($("[name=csrfmiddlewaretoken]") || {}).value || (document.cookie.match(/(?:ehs_csrf|csrftoken)=([^;]+)/) || [])[1] || "";
  const KEY = "ehf-draft-" + B.token, t0 = Date.now();
  const A = {}, FILES = {};                                   // answers, and the files chosen for each file question
  const shuffle = (a) => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };

  // ───────────────────────── the pages ─────────────────────────
  const QS = B.questions || [], byId = {};
  QS.forEach((q) => (byId[q.id] = q));
  const pages = [[]];
  QS.forEach((q) => { if (q.type === "section" && pages[pages.length - 1].length) pages.push([]); pages[pages.length - 1].push(q); });
  if (S.shuffle) pages.forEach((p, i) => { const head = p[0] && p[0].type === "section" ? [p[0]] : []; pages[i] = head.concat(shuffle(p.slice(head.length))); });
  let page = 0;

  // saved draft, then answers given in the link (?q_q1=…)
  try { const d = JSON.parse(localStorage.getItem(KEY) || "{}"); Object.assign(A, d.a || {}); } catch (e) { /* private mode */ }
  Object.entries(B.prefill || {}).forEach(([k, v]) => { if (byId[k]) A[k] = byId[k].type === "checks" ? String(v).split(",") : v; });
  const keep = () => { try { const a = {}; Object.entries(A).forEach(([k, v]) => { if (!["signature"].includes((byId[k] || {}).type)) a[k] = v; }); localStorage.setItem(KEY, JSON.stringify({ a, at: Date.now() })); } catch (e) { /* full or private */ } };

  // ───────────────────────── "show this only if" (the same rules as the server) ─────────────────────────
  function visible(q, seen) {
    const lg = q.logic; if (!lg) return true;
    seen = seen || new Set(); if (seen.has(q.id)) return true; seen.add(q.id);
    const src = byId[lg.q]; if (src && !visible(src, seen)) return false;
    const a = A[lg.q], v = lg.v, empty = a === undefined || a === null || a === "" || (Array.isArray(a) && !a.length) || (typeof a === "object" && !Array.isArray(a) && a && !Object.keys(a).length);
    switch (lg.op) {
      case "answered": return !empty;
      case "empty": return empty;
      case "has": return Array.isArray(a) ? a.map(String).includes(String(v)) : typeof a === "string" && a.toLowerCase().includes(String(v).toLowerCase());
      case "gt": return !empty && +a > +v;
      case "lt": return !empty && +a < +v;
      default: {
        const same = Array.isArray(a) ? a.map(String).includes(String(v)) : String(a ?? "").trim().toLowerCase() === String(v ?? "").trim().toLowerCase();
        return lg.op === "neq" ? !same : same;
      }
    }
  }
  const answered = (q) => {
    const a = A[q.id];
    if (q.type === "file") return (FILES[q.id] || []).length > 0;
    if (q.type === "matrix") return a && (q.rows || []).every((r) => a[r]);
    return !(a === undefined || a === null || a === "" || a === false || (Array.isArray(a) && !a.length));
  };

  // ───────────────────────── drawing a question ─────────────────────────
  function field(q) {
    const id = "f_" + q.id, a = A[q.id], t = q.type;
    const opts = q.shuffle ? (q._order = q._order || shuffle(q.options || [])) : q.options || [];
    if (["short", "email", "phone", "number", "date", "time"].includes(t)) {
      const type = { short: "text", email: "email", phone: "tel", number: "number", date: "date", time: "time" }[t];
      const extra = t === "number" ? `inputmode="decimal" ${q.min !== undefined ? `min="${q.min}"` : ""} ${q.max !== undefined ? `max="${q.max}"` : ""} step="any"` : t === "phone" ? 'inputmode="tel" autocomplete="tel"' : t === "email" ? 'autocomplete="email" inputmode="email"' : "";
      return `<input type="${type}" id="${id}" data-in value="${esc(a ?? "")}" placeholder="${esc(q.placeholder || "")}" ${extra}>`;
    }
    if (t === "long") return `<textarea id="${id}" data-in placeholder="${esc(q.placeholder || "")}">${esc(a ?? "")}</textarea>`;
    if (t === "choice" || t === "checks") {
      const multi = t === "checks", list = multi ? (Array.isArray(a) ? a : []) : [a];
      const otherVal = list.find((v) => v && !opts.includes(v)) || "";
      return opts.map((o, k) => `<label class="fp-opt"><input type="${multi ? "checkbox" : "radio"}" name="${id}" value="${esc(o)}" ${list.includes(o) ? "checked" : ""} data-opt="${k}"><span>${esc(o)}</span></label>`).join("") +
        (q.other ? `<label class="fp-opt"><input type="${multi ? "checkbox" : "radio"}" name="${id}" value="__other" ${otherVal ? "checked" : ""}><span>Other:</span><input type="text" class="other" data-other value="${esc(otherVal)}"></label>` : "");
    }
    if (t === "dropdown") {
      const isOther = a && !opts.includes(a);
      return `<select id="${id}" data-in><option value="">Choose…</option>${opts.map((o) => `<option ${a === o ? "selected" : ""}>${esc(o)}</option>`).join("")}${q.other ? `<option value="__other" ${isOther ? "selected" : ""}>Other…</option>` : ""}</select>
        ${q.other ? `<input type="text" class="mt-2" data-other placeholder="Write it here" value="${esc(isOther ? a : "")}" style="margin-top:.5rem;${isOther ? "" : "display:none"}">` : ""}`;
    }
    if (t === "yesno") return `<div class="fp-yn">${["Yes", "No"].map((v) => `<button type="button" data-pick="${v}" class="${a === v ? "on" : ""}">${v === "Yes" ? "👍 Yes" : "👎 No"}</button>`).join("")}</div>`;
    if (t === "rating") { const max = q.max || 5; return `<div class="fp-stars" role="radiogroup">${Array.from({ length: max }, (_, k) => `<button type="button" data-star="${k + 1}" class="${a >= k + 1 ? "on" : ""}" aria-label="${k + 1} of ${max}">★</button>`).join("")}</div>`; }
    if (t === "scale" || t === "nps") {
      const lo = t === "nps" ? 0 : q.min ?? 1, hi = t === "nps" ? 10 : q.max ?? 5, n = hi - lo + 1;
      return `<div class="fp-scale ${t === "nps" ? "fp-nps" : ""}" style="grid-template-columns:repeat(${n},1fr)">${Array.from({ length: n }, (_, k) => `<button type="button" data-pick="${lo + k}" class="${+a === lo + k && a !== undefined && a !== "" ? "on" : ""}">${lo + k}</button>`).join("")}</div>
        <div class="fp-scale-l"><span>${esc(t === "nps" ? "Not at all likely" : q.low || "")}</span><span>${esc(t === "nps" ? "Extremely likely" : q.high || "")}</span></div>`;
    }
    if (t === "slider") { const lo = q.min ?? 0, hi = q.max ?? 100; return `<div class="fp-slider"><input type="range" data-in min="${lo}" max="${hi}" step="${q.step || 1}" value="${a ?? Math.round((lo + hi) / 2)}"><output>${a ?? "—"}</output></div>`; }
    if (t === "ranking") {
      if (!Array.isArray(a) || a.length !== opts.length) A[q.id] = opts.slice();
      return `<div class="fp-rank"><div class="help" style="margin-bottom:.4rem">Use the arrows to put them in order, the most important first.</div><ol>${A[q.id].map((o, k) => `<li><span class="n">${k + 1}</span><span class="t">${esc(o)}</span><button type="button" data-up="${k}" aria-label="Up">▲</button><button type="button" data-down="${k}" aria-label="Down">▼</button></li>`).join("")}</ol></div>`;
    }
    if (t === "matrix") {
      const v = a || {}, cols = q.cols || [];
      return `<div class="fp-matrix"><table><thead><tr><th></th>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${(q.rows || []).map((r, ri) => `<tr><td>${esc(r)}</td>${cols.map((c) => `<td><input type="radio" name="${id}_${ri}" data-row="${esc(r)}" value="${esc(c)}" ${v[r] === c ? "checked" : ""} aria-label="${esc(r)}: ${esc(c)}"></td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    }
    if (t === "file") {
      const list = FILES[q.id] || [], max = q.max || 5;
      return `<label class="fp-files"><input type="file" hidden ${max > 1 ? "multiple" : ""} ${q.accept ? `accept="${esc(q.accept)}"` : ""} data-file><i class="bi bi-cloud-arrow-up"></i>${q.accept === "image/*" ? "Take or choose a photo" : "Choose a file"}<div style="font-size:.8rem;color:#94a3b8">Up to ${max} · 25 MB each</div></label>
        <div class="fp-flist">${list.map((f, k) => `<span>${f._url ? `<img src="${f._url}" alt="">` : `<i class="bi bi-file-earmark"></i>`}${esc(f.name.slice(0, 28))}<button type="button" data-fx="${k}" aria-label="Remove">✕</button></span>`).join("")}</div>`;
    }
    if (t === "signature") return `<canvas class="fp-sign" data-sign></canvas><div class="fp-sign-bar"><span>Sign with your finger or the mouse</span><button type="button" data-clear>Clear</button></div>`;
    if (t === "location") return `<div class="fp-loc"><button type="button" data-loc><i class="bi bi-geo-alt"></i> ${a ? "Update my location" : "Share my location"}</button>${a ? `<div class="got"><i class="bi bi-check-circle"></i> Got it (± ${Math.round(a.acc || 0)} m)</div>` : ""}</div>`;
    if (t === "consent") return `<label class="fp-consent"><input type="checkbox" data-in ${a ? "checked" : ""}><span>${esc(q.title)}</span></label>`;
    return "";
  }
  function card(q) {
    if (q.type === "section") return `<section class="fp-card fp-q fp-sec" data-q="${q.id}"><h2>${esc(q.title)}</h2>${q.help ? `<div class="help">${esc(q.help)}</div>` : ""}</section>`;
    if (q.type === "text") return `<section class="fp-card fp-q fp-text" data-q="${q.id}">${q.title ? `<h2>${esc(q.title)}</h2>` : ""}<div class="body">${esc(q.help || "")}</div>${q.image ? `<img src="${esc(q.image)}" alt="">` : ""}</section>`;
    return `<section class="fp-card fp-q" data-q="${q.id}"><h2>${q.type === "consent" ? "" : `${esc(q.title)}${q.required ? ' <span class="r">*</span>' : ""}`}</h2>
      ${q.help && q.type !== "consent" ? `<div class="help">${esc(q.help)}</div>` : ""}${q.image ? `<img src="${esc(q.image)}" alt="" style="max-width:100%;border-radius:10px;margin-bottom:.5rem">` : ""}
      ${field(q)}<div class="err" role="alert"></div></section>`;
  }

  // ───────────────────────── one page ─────────────────────────
  function draw(focusFirst) {
    const n = pages.length, list = pages[page].filter((q) => visible(q));
    const prog = S.progress !== false && n > 1 ? `<div class="fp-prog" aria-hidden="true"><span style="width:${Math.round((page + 1) / n * 100)}%"></span></div>` : "";
    const head = page === 0 ? `<header class="fp-card fp-head">${S.cover ? `<img src="${esc(S.cover)}" alt="">` : ""}<div class="in"><h1>${esc(B.title)}</h1>${B.description ? `<p>${esc(B.description)}</p>` : ""}
      ${QS.some((q) => q.required) ? `<div class="fp-req">* Required</div>` : ""}</div></header>` : "";
    root.innerHTML = (B.preview ? `<div class="fp-preview"><i class="bi bi-eye"></i> Preview — answers are not saved</div>` : "") + head + prog +
      `<div class="fp-page">${list.map(card).join("")}</div>
      <div class="fp-hp" aria-hidden="true"><input name="website" tabindex="-1" autocomplete="off"></div>
      <div class="fp-nav">${page > 0 ? `<button type="button" class="fp-btn ghost" data-back>Back</button>` : ""}
        <button type="button" class="fp-btn" data-next>${page < n - 1 ? "Next" : esc(S.button || "Send")}</button>${n > 1 ? `<span class="pg">Page ${page + 1} of ${n}</span>` : ""}</div>
      <div class="fp-foot">Never send passwords here. · EasyOffice Forms</div>`;
    list.forEach(wire);
    $("[data-next]").onclick = next;
    const b = $("[data-back]"); if (b) b.onclick = () => { page--; draw(); scrollTo({ top: 0, behavior: "smooth" }); };
    if (focusFirst) { const f = $(".fp-page [data-in], .fp-page input"); if (f && innerWidth > 700) f.focus({ preventScroll: true }); }
  }
  function changed(q) {
    keep();
    // questions that depend on this one may appear or go: redraw the page, keeping the place on screen
    if (pages[page].some((x) => x.logic && x.logic.q === q.id)) { const y = scrollY; draw(); scrollTo(0, y); }
    const el = $(`[data-q="${q.id}"]`); if (el && el.classList.contains("bad") && answered(q)) el.classList.remove("bad");
  }
  function wire(q) {
    const el = $(`[data-q="${q.id}"]`); if (!el) return;
    const t = q.type;
    const inp = $("[data-in]", el);
    if (inp) {
      const ev = inp.tagName === "SELECT" || inp.type === "checkbox" || inp.type === "date" || inp.type === "time" ? "change" : "input";
      inp.addEventListener(ev, () => {
        if (t === "consent") A[q.id] = inp.checked;
        else if (t === "slider") { A[q.id] = +inp.value; $("output", el).textContent = inp.value; }
        else if (t === "dropdown") { const o = $("[data-other]", el); if (o) o.style.display = inp.value === "__other" ? "" : "none"; A[q.id] = inp.value === "__other" ? (o ? o.value : "") : inp.value; }
        else A[q.id] = inp.value;
        changed(q);
      });
      if (inp.tagName === "SELECT" || t === "date") inp.addEventListener("change", () => changed(q));
    }
    if (t === "choice" || t === "checks") {
      const read = () => {
        const chosen = $$(`input[name="f_${q.id}"]:checked`, el).map((i) => (i.value === "__other" ? ($("[data-other]", el) || {}).value || "" : i.value)).filter((v) => v !== "");
        A[q.id] = t === "checks" ? chosen : chosen[0] || "";
        changed(q);
      };
      $$(`input[name="f_${q.id}"]`, el).forEach((i) => i.addEventListener("change", read));
      const o = $("[data-other]", el);
      if (o) { o.addEventListener("input", () => { const r = o.closest("label").querySelector("input[value=__other]"); r.checked = !!o.value; read(); }); o.addEventListener("focus", () => { o.closest("label").querySelector("input[value=__other]").checked = true; }); }
    }
    if (t === "dropdown") { const o = $("[data-other]", el); if (o) o.addEventListener("input", () => { A[q.id] = o.value; changed(q); }); }
    $$("[data-pick]", el).forEach((b) => (b.onclick = () => { const v = b.dataset.pick; A[q.id] = t === "yesno" ? v : +v; $$("[data-pick]", el).forEach((x) => x.classList.toggle("on", x === b)); changed(q); }));
    $$("[data-star]", el).forEach((b) => {
      b.onclick = () => { A[q.id] = +b.dataset.star; $$("[data-star]", el).forEach((x) => x.classList.toggle("on", +x.dataset.star <= A[q.id])); changed(q); };
      b.onmouseenter = () => $$("[data-star]", el).forEach((x) => x.classList.toggle("on", +x.dataset.star <= +b.dataset.star));
      b.onmouseleave = () => $$("[data-star]", el).forEach((x) => x.classList.toggle("on", +x.dataset.star <= (A[q.id] || 0)));
    });
    $$("[data-up],[data-down]", el).forEach((b) => (b.onclick = () => {
      const a = A[q.id], k = +(b.dataset.up ?? b.dataset.down), j = b.dataset.up !== undefined ? k - 1 : k + 1;
      if (j < 0 || j >= a.length) return; [a[k], a[j]] = [a[j], a[k]]; q._touched = true;
      const y = scrollY; draw(); scrollTo(0, y); keep();
    }));
    $$("[data-row]", el).forEach((r) => r.addEventListener("change", () => { A[q.id] = Object.assign({}, A[q.id] || {}, { [r.dataset.row]: r.value }); changed(q); }));
    const f = $("[data-file]", el);
    if (f) f.onchange = () => {
      const max = q.max || 5, list = FILES[q.id] = FILES[q.id] || [];
      for (const file of f.files) {
        if (list.length >= max) { err(el, `At most ${max} file${max === 1 ? "" : "s"}.`); break; }
        if (file.size > 25 * 1024 * 1024) { err(el, `${file.name} is larger than 25 MB.`); continue; }
        if (/^image\//.test(file.type)) file._url = URL.createObjectURL(file);
        list.push(file);
      }
      const y = scrollY; draw(); scrollTo(0, y);
    };
    $$("[data-fx]", el).forEach((b) => (b.onclick = () => { FILES[q.id].splice(+b.dataset.fx, 1); const y = scrollY; draw(); scrollTo(0, y); }));
    const cv = $("[data-sign]", el); if (cv) signature(cv, q);
    const loc = $("[data-loc]", el);
    if (loc) loc.onclick = () => {
      if (!navigator.geolocation) return err(el, "This phone cannot share its location.");
      loc.disabled = true; loc.innerHTML = `<i class="bi bi-hourglass-split"></i> Finding you…`;
      navigator.geolocation.getCurrentPosition((p) => { A[q.id] = { lat: +p.coords.latitude.toFixed(6), lng: +p.coords.longitude.toFixed(6), acc: Math.round(p.coords.accuracy) }; changed(q); const y = scrollY; draw(); scrollTo(0, y); },
        (e) => { loc.disabled = false; loc.innerHTML = `<i class="bi bi-geo-alt"></i> Share my location`; err(el, e.code === 1 ? "Location was not allowed. Allow it in the browser and try again." : "The location could not be found. Try outside, or again in a moment."); },
        { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 });
    };
  }
  function signature(cv, q) {
    const r = cv.getBoundingClientRect(), k = devicePixelRatio || 1;
    cv.width = r.width * k; cv.height = r.height * k;
    const g = cv.getContext("2d"); g.scale(k, k); g.lineWidth = 2.4; g.lineCap = g.lineJoin = "round"; g.strokeStyle = "#0f172a";
    if (A[q.id]) { const im = new Image(); im.onload = () => g.drawImage(im, 0, 0, r.width, r.height); im.src = A[q.id]; }
    let drawing = false, last = null, inked = !!A[q.id];
    const pt = (e) => { const b = cv.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
    cv.onpointerdown = (e) => { drawing = true; last = pt(e); cv.setPointerCapture(e.pointerId); g.beginPath(); g.arc(last[0], last[1], 1.1, 0, 7); g.fillStyle = "#0f172a"; g.fill(); };
    cv.onpointermove = (e) => { if (!drawing) return; const p = pt(e); g.beginPath(); g.moveTo(last[0], last[1]); g.lineTo(p[0], p[1]); g.stroke(); last = p; inked = true; };
    cv.onpointerup = cv.onpointercancel = () => { if (!drawing) return; drawing = false; if (inked) { A[q.id] = cv.toDataURL("image/png"); const el = cv.closest(".fp-q"); if (el) el.classList.remove("bad"); } };
    $("[data-clear]", cv.parentElement).onclick = () => { g.clearRect(0, 0, cv.width, cv.height); delete A[q.id]; inked = false; };
  }
  function err(el, msg) { el.classList.add("bad"); $(".err", el).textContent = msg; }

  // ───────────────────────── checking and sending ─────────────────────────
  function check(list) {
    let first = null;
    for (const q of list) {
      if (["section", "text"].includes(q.type) || !visible(q)) continue;
      const el = $(`[data-q="${q.id}"]`); if (!el) continue;
      let msg = "";
      const a = A[q.id];
      if (q.required && !answered(q)) msg = q.type === "consent" ? "Please tick this to go on." : q.type === "matrix" ? "Answer each line." : q.type === "file" ? "Please add a file." : "Please answer this question.";
      else if (answered(q)) {
        if (q.type === "email" && !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(a)) msg = "That does not look like an email address.";
        if (q.type === "phone" && !/^\+?[\d\s\-().]{6,20}$/.test(a)) msg = "That does not look like a phone number.";
        if (q.type === "number" && (isNaN(+a) || (q.min !== undefined && +a < q.min) || (q.max !== undefined && +a > q.max))) msg = q.min !== undefined || q.max !== undefined ? `Choose a number from ${q.min ?? "…"} to ${q.max ?? "…"}.` : "Write a number.";
        if (q.type === "short" && q.pattern) { try { if (!new RegExp("^(?:" + q.pattern.replace(/^\^|\$$/g, "") + ")$").test(a)) msg = q.pattern_msg || "This answer is not in the right form."; } catch (e) { /* a pattern the browser does not know */ } }
        if (q.type === "checks" && q.min && a.length < q.min) msg = `Choose at least ${q.min}.`;
        if (q.type === "checks" && q.max && a.length > q.max) msg = `Choose at most ${q.max}.`;
      }
      if (msg) { err(el, msg); first = first || el; } else el.classList.remove("bad");
    }
    if (first) first.scrollIntoView({ behavior: "smooth", block: "center" });
    return !first;
  }
  function next() {
    if (!check(pages[page])) return;
    // skip pages where nothing is shown
    let p = page + 1;
    while (p < pages.length && !pages[p].some((q) => visible(q) && !(q.type === "section" && pages[p].filter((x) => visible(x)).length === 1))) p++;
    if (p < pages.length) { page = p; draw(true); scrollTo({ top: 0, behavior: "smooth" }); return; }
    send();
  }
  async function send() {
    const btn = $("[data-next]"); btn.disabled = true; btn.textContent = "Sending…";
    if (B.preview) { setTimeout(() => done({ ok: true, thanks: S.thanks || "Thank you! Your answers were sent.", preview: true }), 400); return; }
    const out = {};
    QS.forEach((q) => { if (!["section", "text", "file"].includes(q.type) && visible(q) && A[q.id] !== undefined) out[q.id] = A[q.id]; });
    const fd = new FormData();
    fd.append("answers", JSON.stringify(out));
    fd.append("seconds", Math.round((Date.now() - t0) / 1000));
    fd.append("website", ($("[name=website]") || {}).value || "");
    QS.forEach((q) => { if (q.type === "file" && visible(q)) (FILES[q.id] || []).forEach((f) => fd.append("file_" + q.id, f, f.name)); });
    try {
      const r = await fetch(location.pathname, { method: "POST", body: fd, headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch", Accept: "application/json" }, credentials: "same-origin" });
      const d = await r.json().catch(() => ({ ok: false, error: r.status === 413 ? "The files are too large to send together." : "Something went wrong. Try again." }));
      if (d.ok) return done(d);
      if (d.errors) {
        const firstQ = Object.keys(d.errors)[0], p = pages.findIndex((pg) => pg.some((q) => q.id === firstQ));
        if (p >= 0 && p !== page) { page = p; draw(); }
        Object.entries(d.errors).forEach(([k, m]) => { const el = $(`[data-q="${k}"]`); if (el) err(el, m); });
        const el = $(`[data-q="${firstQ}"]`); if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
      } else alert(d.error || "The answers could not be sent.");
    } catch (e) { alert("No connection. Your answers are kept on this phone — try again when you are online."); }
    btn.disabled = false; btn.textContent = S.button || "Send";
  }
  function done(d) {
    try { localStorage.removeItem(KEY); } catch (e) { /* */ }
    const marks = d.marks ? QS.filter((q) => d.marks[q.id]).map((q) => {
      const m = d.marks[q.id];
      return `<div class="fp-mark"><b class="${m.ok ? "ok" : "no"}">${m.ok ? "✓" : "✗"}</b> ${esc(q.title)}${m.ok ? "" : `<div style="color:#475569">Right answer: <b>${esc([].concat(m.answer).join(", "))}</b></div>`}${m.feedback ? `<div style="color:#64748b;font-size:.85rem">${esc(m.feedback)}</div>` : ""}</div>`;
    }).join("") : "";
    const pct = d.max ? Math.round(d.score / d.max * 100) : null;
    root.innerHTML = `<div class="fp-card fp-end"><i class="bi bi-${pct === null ? "check-circle-fill" : pct >= 80 ? "trophy-fill" : pct >= 50 ? "hand-thumbs-up-fill" : "book-fill"}"></i>
      <h1>${pct === null ? "Sent!" : pct >= 80 ? "Excellent!" : pct >= 50 ? "Well done!" : "Keep learning!"}</h1>
      ${pct !== null ? `<div class="fp-score">${d.score}<span style="font-size:1.4rem;color:#94a3b8"> / ${d.max}</span></div>` : ""}
      <p>${esc(d.thanks)}</p>${d.follow ? `<p><a class="fp-follow" href="${esc(d.follow)}" target="_top"><i class="bi bi-signpost-split"></i> Follow your request</a></p>` : ""}${marks ? `<div style="margin-top:1rem">${marks}</div>` : ""}
      ${d.redirect ? `<p style="font-size:.85rem;color:#94a3b8">Taking you on…</p>` : ""}
      ${!S.once && !d.redirect ? `<p><a href="${location.pathname}${B.preview ? "?preview=1" : ""}" style="color:var(--c)">Send another answer</a></p>` : ""}
      ${d.number && !B.preview ? `<p style="font-size:.8rem;color:#94a3b8">Answer number ${d.number}</p>` : ""}</div>`;
    scrollTo({ top: 0, behavior: "smooth" });
    if (d.redirect) setTimeout(() => (location.href = d.redirect), 2500);
  }

  draw();
  if (Object.keys(A).length && !B.preview) { const tip = document.createElement("div"); tip.className = "fp-preview"; tip.style.background = "#ecfeff"; tip.style.color = "#155e75"; tip.textContent = "Your earlier answers on this phone are filled in."; root.prepend(tip); setTimeout(() => tip.remove(), 5000); }
})();
