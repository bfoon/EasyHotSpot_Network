/* The box's own AI pages: Ask your box, the document assistant, the engine (apps/ai/views_local.py). */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const csrf = () => ($("[name=csrfmiddlewaretoken]") || {}).value || (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
  const post = (url, body) => fetch(url, {method: "POST", body: JSON.stringify(body || {}), headers: {"Content-Type": "application/json",
    Accept: "application/json", "X-CSRFToken": csrf()}}).then((r) => r.json().catch(() => ({ok: false, error: `The box answered ${r.status}`})));
  const get = (url) => fetch(url, {headers: {Accept: "application/json"}}).then((r) => r.json().catch(() => ({ok: false})));
  const ICON = {files: "bi-folder2-open", planner: "bi-kanban", forms: "bi-ui-checks", facts: "bi-info-circle", manual: "bi-book"};

  // ------------------------------------------------------------ one job, written as it comes
  const out = $("[data-ba-out]");
  let polling = null;

  function card(j) {
    const done = j.status === "done", failed = j.status === "failed";
    const src = (j.sources || []).length ? `<div class="ba-src"><div class="ba-label">Sources</div>${j.sources.map((s) =>
      `<a href="${esc(s.url || "#")}" ${s.url ? "" : "onclick='return false'"}><span class="n">${s.n}</span><i class="bi ${ICON[s.source] || "bi-file-earmark"}"></i>${esc(s.title)}</a>`).join("")}</div>` : "";
    const body = failed ? `<div class="ba-fail"><i class="bi bi-exclamation-triangle"></i> ${esc(j.error || "It did not work.")}</div>`
      : (j.html ? j.html.replace(/\[(\d{1,2})\]/g, '<sup class="cite">$1</sup>') : `<div class="ba-wait"><span class="dot"></span><span class="dot"></span><span class="dot"></span> ${j.status === "queued" ? "Waiting for the AI…" : "Reading…"}</div>`);
    const tools = done ? `<div class="ba-tools">
        <button class="btn btn-sm btn-light" data-ba-copy><i class="bi bi-clipboard"></i> Copy</button>
        ${j.saved ? `<span class="small text-success"><i class="bi bi-check2-circle"></i> Saved</span>` : `<button class="btn btn-sm btn-primary" data-ba-save="${j.id}"><i class="bi bi-file-earmark-plus"></i> Save as a document</button>`}
        <span class="ms-auto small text-muted">${j.where === "box" ? '<i class="bi bi-shield-lock-fill"></i> on this box' : '<i class="bi bi-cloud"></i> cloud'} · ${esc(j.model)}</span></div>` : "";
    return `<div class="ba-card ${j.status}"><div class="ba-q"><i class="bi ${j.kind === "ask" ? "bi-chat-left-text" : j.kind === "draft" ? "bi-pencil-square" : "bi-file-earmark-text"}"></i> ${esc(j.title)}</div>
      <div class="ba-a" data-ba-text-out>${body}</div>${src}${tools}</div>`;
  }

  function show(j) {
    if (!out) return;
    out.innerHTML = card(j);
    out.dataset.job = j.id;
    const copy = $("[data-ba-copy]", out);
    if (copy) copy.onclick = () => { navigator.clipboard && navigator.clipboard.writeText(j.text || ""); copy.innerHTML = '<i class="bi bi-check2"></i> Copied'; };
    const save = $("[data-ba-save]", out);
    if (save) save.onclick = () => {
      save.disabled = true;
      post(`/ai/jobs/${j.id}/`, {}).then((r) => {
        if (!r.ok) { save.disabled = false; alert(r.error); return; }
        save.outerHTML = `<a class="btn btn-sm btn-success" href="${esc(r.url)}"><i class="bi bi-box-arrow-up-right"></i> Open ${esc(r.name)}</a>`;
      });
    };
  }

  function follow(j) {
    clearTimeout(polling);
    show(j);
    if (j.status === "done" || j.status === "failed") return;
    polling = setTimeout(() => get(`/ai/jobs/${j.id}/`).then((r) => r.ok ? follow(r.job) : null), 800);
  }

  document.addEventListener("click", (e) => {
    const o = e.target.closest("[data-ba-open]");
    if (o) { e.preventDefault(); get(`/ai/jobs/${o.dataset.baOpen}/`).then((r) => r.ok && follow(r.job)); window.scrollTo({top: 0, behavior: "smooth"}); }
    const d = e.target.closest("[data-ba-del]");
    if (d) { e.preventDefault(); post(`/ai/jobs/${d.dataset.baDel}/delete/`).then(() => d.closest("li").remove()); }
  });

  // ------------------------------------------------------------ Ask your box
  const askForm = $("[data-ba-form]");
  if (askForm) {
    const q = $("[name=question]", askForm);
    askForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = q.value.trim();
      if (!text) return;
      const btn = $("[data-ba-go]", askForm);
      btn.disabled = true;
      post(askForm.dataset.baForm, {question: text, sources: $$("[name=sources]:checked").map((x) => x.value)}).then((r) => {
        btn.disabled = false;
        if (!r.ok) { out.innerHTML = `<div class="ba-card failed"><div class="ba-fail">${esc(r.error)}</div></div>`; return; }
        follow(r.job);
      });
    });
    $$("[data-ba-chips] button").forEach((b) => b.addEventListener("click", () => { q.value = b.textContent.trim(); askForm.requestSubmit(); }));
  }

  // ------------------------------------------------------------ the document assistant
  const fq = $("[data-ba-fq]");
  if (fq) {
    let task = "summary", tmr = null;
    const files = $("[data-ba-files]"), fileIn = $("[data-ba-file]"), picked = $("[data-ba-picked]");
    const list = () => get(`/ai/docs/files/?q=${encodeURIComponent(fq.value.trim())}`).then((r) => {
      const fs = (r && r.files) || [];
      files.innerHTML = fs.length ? fs.map((f) => `<button type="button" data-ba-pickf="${f.id}" data-name="${esc(f.name)}"><i class="bi bi-file-earmark-text"></i><span><b>${esc(f.name)}</b><small>${esc(f.folder)} · ${esc(f.updated)}</small></span></button>`).join("")
        : '<div class="small text-muted p-2">No readable document found.</div>';
    });
    fq.addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(list, 250); });
    files.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ba-pickf]");
      if (!b) return;
      fileIn.value = b.dataset.baPickf;
      $("[data-ba-picked-name]").textContent = b.dataset.name;
      picked.hidden = false; fq.hidden = true; files.hidden = true;
    });
    $("[data-ba-unpick]").addEventListener("click", () => { fileIn.value = ""; picked.hidden = true; fq.hidden = false; files.hidden = false; list(); });
    if (!fileIn.value) list();
    $$("[data-ba-task]").forEach((b) => b.addEventListener("click", () => {
      task = b.dataset.baTask;
      $$("[data-ba-task]").forEach((x) => x.classList.toggle("on", x === b));
      $$("[data-ba-only]").forEach((x) => (x.hidden = x.dataset.baOnly !== task));
    }));
    $$("[data-ba-tab]").forEach((b) => b.addEventListener("click", () => {
      $$("[data-ba-tab]").forEach((x) => x.classList.toggle("active", x === b));
      $$("[data-ba-pane]").forEach((x) => (x.hidden = x.dataset.baPane !== b.dataset.baTab));
    }));
    $("[data-ba-run]").addEventListener("click", (e) => {
      const btn = e.currentTarget;
      const body = {task, lang: $("[data-ba-lang]").value, question: $("[data-ba-question]").value,
                    title: picked.hidden ? "" : $("[data-ba-picked-name]").textContent};
      if (fileIn.value) body.file = fileIn.value; else body.text = $("[data-ba-text]").value;
      btn.disabled = true;
      post("/ai/docs/", body).then((r) => { btn.disabled = false; r.ok ? follow(r.job) : (out.innerHTML = `<div class="ba-card failed"><div class="ba-fail">${esc(r.error)}</div></div>`); });
    });
    $("[data-ba-write]").addEventListener("click", (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      post("/ai/docs/", {task: "draft", prompt: $("[data-ba-prompt]").value, use_box: $("[data-ba-usebox]").checked})
        .then((r) => { btn.disabled = false; r.ok ? follow(r.job) : (out.innerHTML = `<div class="ba-card failed"><div class="ba-fail">${esc(r.error)}</div></div>`); });
    });
  }

  // ------------------------------------------------------------ the engine page: a download in progress
  const pull = $("[data-la-pull]");
  if (pull) {
    // true once this page saw a download (or the install) running: when it ends, the page reloads — once. A bar that
    // only shows how the last download ended must never reload the page (it would reload again and again).
    let was = false;
    const tick = () => get("/ai/local/status/").then((r) => {
      const p = r && r.pull;
      const next = p && p.queue ? p.queue.filter((n) => n !== p.name) : [];
      if (p && ((p.state !== "success" && p.state !== "failed") || next.length)) {   // also between two models
        pull.hidden = false; was = true; pull.classList.toggle("bad", p.state === "failed");
        const gb = (n) => (n / 1073741824).toFixed(2);
        $("[data-la-pull-text]").textContent = p.state === "failed" ? `${p.name}: ${p.error || "failed"}` :
          `${p.name} — ${p.state}${p.total ? ` · ${gb(p.done)} of ${gb(p.total)} GB` : ""}${next.length ? ` · then ${next.join(", ")}` : ""}`;
        $("[data-la-pull-bar]").style.width = `${p.pct || 0}%`;
        setTimeout(tick, 1500);
      } else if (was) {
        was = false;
        if (p && p.state === "failed") {
          $("[data-la-pull-text]").textContent = `${p.name}: ${p.error || "failed"}`; pull.classList.add("bad");
          setTimeout(tick, 15000);
        } else location.reload();
      } else setTimeout(tick, 15000);
    }, () => setTimeout(tick, 30000));
    tick();
  }
})();
