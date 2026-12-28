/* Files › Kura and Hanns: connect an account; bring surveys and presentations over; send files there. */
(function () {
  "use strict";
  const B = JSON.parse(document.getElementById("knBoot").textContent), root = document.getElementById("kn"), esc = OX.esc, api = (p, d) => OX.api("/files/knock/api/" + p, d);
  let D = null, A = B.account, q = "", wait = 0;
  const STATE = { ok: ["bi-check-circle-fill text-success", "up to date"], busy: ["bi-arrow-repeat", "working"], changed: ["bi-cloud-arrow-up text-warning", "not sent yet"], problem: ["bi-exclamation-triangle-fill text-danger", "has mistakes"], conflict: ["bi-exclamation-triangle-fill text-warning", "changed on both sides"], error: ["bi-wifi-off text-danger", "not reached"], gone: ["bi-x-circle text-danger", "no longer there"] };

  const admin = () => (B.admin ? `<details class="mt-3 kn-sub"><summary>For administrators</summary><div class="d-flex gap-2 align-items-end flex-wrap mt-2"><div><label class="form-label small mb-1" for="knUrl">Address of Knock-Knock</label><input class="form-control form-control-sm" id="knUrl" value="${esc(B.url)}" style="min-width:260px"></div>
    <div class="form-check form-switch mb-1"><input class="form-check-input" type="checkbox" id="knOn" ${B.on ? "checked" : ""}><label class="form-check-label" for="knOn">People may connect</label></div><button class="btn btn-sm btn-light" data-do="settings">Save</button></div></details>` : "");

  function intro() {
    root.innerHTML = `<div class="kn-card"><h3>${A && A.broken ? "Connect again" : "Connect your Knock-Knock account"}</h3>
      <p class="kn-sub mb-0">${A && A.broken ? "The connection was taken back on Knock-Knock. Your files are still here." : "You need an account on Knock-Knock. Your password is never typed on this box."}</p>
      <div class="kn-steps"><div><i class="bi bi-table"></i><br><b>Answers as Excel</b><br><small>They follow Kura by themselves, also after a cleaning pipeline ran. Read-only; work on a copy.</small></div>
      <div><i class="bi bi-ui-checks"></i><br><b>Questionnaire as Excel</b><br><small>Change it here and save: it is the next version in Kura.</small></div>
      <div><i class="bi bi-easel2"></i><br><b>Hanns as PowerPoint</b><br><small>Change the file or the presentation; the other one follows.</small></div></div>
      ${B.on ? '<button class="btn btn-primary" data-do="connect"><i class="bi bi-link-45deg"></i> Connect</button>' : '<div class="alert alert-warning mb-0">An administrator has switched this off.</div>'}${admin()}</div>`;
  }
  async function connect() {
    const btn = root.querySelector('[data-do="connect"]'); if (btn) btn.disabled = true;
    let r; try { r = await api("connect/", {}); } catch (e) { OX.fail(e); if (btn) btn.disabled = false; return; }
    const mine = ++wait;
    root.innerHTML = `<div class="kn-card"><h3>Say yes on Knock-Knock</h3><p class="mt-2 mb-2">1. Open Knock-Knock and sign in.<br>2. Check that it shows this code:</p><div class="kn-code">${esc(r.code)}</div>
      <p class="mt-3"><a class="btn btn-primary" href="${esc(r.url)}" target="_blank" rel="noopener"><i class="bi bi-box-arrow-up-right"></i> Open Knock-Knock</a> <button class="btn btn-light" data-do="stop">Cancel</button></p>
      <div class="kn-sub" aria-live="polite"><span class="spinner-border spinner-border-sm"></span> Waiting for your yes. The code is good for 10 minutes.</div></div>`;
    const ask = async () => {
      if (mine !== wait) return;
      try { const x = await api("connect/", { secret: r.secret }); if (mine !== wait) return; if (x.account) { A = x.account; OX.toast("Connected"); return load(); } } catch (e) { if (mine === wait && !e.offline) { OX.fail(e); return intro(); } }
      setTimeout(ask, 2500);
    };
    setTimeout(ask, 2500);
  }

  async function load() {
    wait++; if (!A || A.broken) return intro();
    root.innerHTML = '<div class="kn-card kn-sub"><span class="spinner-border spinner-border-sm"></span> Asking Knock-Knock…</div>';
    try { D = await api("things/"); } catch (e) { root.innerHTML = `<div class="kn-card"><h3>Knock-Knock did not answer</h3><p class="kn-sub">${esc(e.message)}</p><button class="btn btn-primary" data-do="again">Try again</button>${/connect/i.test(e.message) ? ' <button class="btn btn-light" data-do="connect">Connect again</button>' : ""}${admin()}</div>`; return; }
    draw(); if (B.send) { const id = B.send; B.send = ""; sendFile(id); }
  }
  const linkOf = (kind, code, what) => D.links.find((l) => l.kind === kind && l.code === code && (kind === "deck" ? /\.ehslides$/i.test(l.name) === (what === "slides") : what === undefined || l.what === what));
  const row = (icon, name, sub, kind, code, what, more) => {
    const l = linkOf(kind, code, what);
    return `<div class="kn-row"><i class="bi ${icon}"></i><span><b>${name}</b>${sub ? `<br><small>${sub}</small>` : ""}</span>${l ? `<small><i class="bi ${STATE[l.state][0]}"></i> ${STATE[l.state][1]}</small><a class="btn btn-sm btn-primary" href="${esc(l.url)}">Open</a>` : `<button class="btn btn-sm btn-light" data-bring="${kind}" data-code="${esc(code)}" data-what="${esc(what || "")}"><i class="bi bi-plus-lg"></i> ${kind === "deck" ? "As PowerPoint" : "As Excel"}</button>${more || ""}`}</div>`;
  };
  const deckRow = (d) => {
    const one = (as, label, main) => { const l = linkOf("deck", d.code, as); return l ? `<a class="btn btn-sm ${main ? "btn-primary" : "btn-light"}" href="${esc(l.url)}" title="${STATE[l.state][1]}"><i class="bi ${STATE[l.state][0].replace("text-success", "")}"></i> ${label}</a>` : `<button class="btn btn-sm ${main ? "btn-primary" : "btn-light"}" data-bring="deck" data-code="${esc(d.code)}" data-as="${as}">${label}</button>`; };
    return `<div class="kn-row"><i class="bi bi-easel2"></i><span><b>${esc(d.title)}</b><br><small>${d.slides} slide${d.slides === 1 ? "" : "s"}${d.own ? "" : " · shared with you"}</small></span>${one("slides", "Open as in Hanns", true)}${one("", "PowerPoint file")}</div>`;
  };
  function draw() {
    const hit = (t) => !q || t.toLowerCase().includes(q.toLowerCase()), S = D.surveys.filter((s) => hit(s.title + " " + s.code)), K = D.decks.filter((d) => hit(d.title + " " + d.code)), src = D.links.filter((l) => l.kind === "source");
    root.innerHTML = `<div class="kn-card d-flex flex-wrap gap-2 align-items-center"><div class="flex-grow-1"><b>${esc(A.name)}</b> <span class="kn-sub">${esc(A.email)}</span></div>
        <button class="btn btn-sm btn-primary" data-do="send"><i class="bi bi-cloud-arrow-up"></i> Send a file</button><button class="btn btn-sm btn-light" data-do="again" title="Ask again" aria-label="Ask again"><i class="bi bi-arrow-repeat"></i></button><button class="btn btn-sm btn-light" data-do="disconnect">Disconnect</button></div>
      <input class="form-control mb-3" placeholder="Find a survey or a presentation" aria-label="Find" value="${esc(q)}" data-q>
      <h2 class="h5">Surveys in Kura</h2>
      ${S.map((s) => `<div class="kn-card"><div class="d-flex gap-2 align-items-start"><div class="flex-grow-1"><h3>${esc(s.title)}</h3><div class="kn-sub">${esc(s.code)} · ${s.answers.toLocaleString()} answer${s.answers === 1 ? "" : "s"} · ${{ draft: "draft", collecting: "collecting", paused: "paused", closed: "closed" }[s.state] || esc(s.state)}</div></div></div><div class="kn-rows">
        ${row("bi-ui-checks", "Questionnaire", `${s.version ? `version ${s.version}` : "not published yet"} · you can change it`, "form", s.code, "")}
        ${row("bi-table", "All answers", "live, read-only", "data", s.code, "raw")}${row("bi-funnel", "Clean answers", "live, without excluded and flagged rows", "data", s.code, "clean")}
        ${s.pipelines.map((p) => row("bi-magic", `Pipeline “${esc(p.name)}”`, `live, read-only · ${p.steps} step${p.steps === 1 ? "" : "s"}${p.rows != null ? ` · ${p.rows.toLocaleString()} rows` : " · not run yet"}`, "data", s.code, "pipeline:" + p.id)).join("")}</div></div>`).join("") || `<p class="kn-sub">${q ? "Nothing fits." : "You have no surveys yet. Send a questionnaire in Excel to make one."}</p>`}
      <h2 class="h5 mt-4">Presentations in Hanns</h2>
      ${K.length ? `<div class="kn-card"><div class="kn-rows mt-0">${K.map((d) => deckRow(d)).join("")}</div></div>` : `<p class="kn-sub">${q ? "Nothing fits." : "No presentations yet."}</p>`}
      ${src.length ? `<h2 class="h5 mt-4">Files that feed a pipeline</h2><div class="kn-card"><div class="kn-rows mt-0">${src.map((l) => `<div class="kn-row"><i class="bi bi-box-arrow-in-right"></i><span><b>${esc(l.name)}</b><br><small>${esc(l.note)}</small></span><a class="btn btn-sm btn-primary" href="${esc(l.url)}">Open</a></div>`).join("")}</div></div>` : ""}${admin()}`;
  }

  async function bring(b) {
    const h = b.innerHTML; b.disabled = true; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
    try { const d = b.dataset, r = await api("bring/", { kind: d.bring, code: d.code, what: d.what || "", as: d.as || "" }); location.href = r.link.url; } catch (e) { OX.fail(e); b.disabled = false; b.innerHTML = h; }
  }
  function problems(r) {
    return OX.dialog({ title: "Kura found mistakes in it", icon: "bi-exclamation-triangle", wide: true, body: `<p>${esc(r.refused)}</p><div style="max-height:46vh;overflow:auto">${r.issues.map((i) => `<div class="border-bottom py-1"><b class="${i.level === "error" ? "text-danger" : "text-warning"}">${esc(i.cell || i.sheet || "")}</b> ${esc(i.msg)} <small class="text-muted">${esc(i.fix || "")}</small></div>`).join("")}</div>`, buttons: [{ label: "OK", value: true, cls: "btn-primary" }] });
  }
  async function sendFile(id) {
    let f = id ? { id } : null;
    if (id) { try { const x = await fetch(`/api/v1/files/files/${id}`, { credentials: "same-origin" }); f = await x.json(); if (!x.ok) throw new Error(f.error); } catch (e) { return OX.fail(e); } }
    else { const got = await OX.pick({ kinds: "sheet,slides", title: "Which file goes to Kura or Hanns?" }); f = got[0]; if (!f) return; }
    let to = "deck", code = "";
    if (/\.(pptx|ehslides)$/i.test(f.name)) { if (!(await OX.confirm("Send to Hanns", `A new presentation is made from “${esc(f.name)}”. After that the two stay the same.`, "Send"))) return; }
    else if (/\.(xlsx|csv)$/i.test(f.name)) {
      const xl = /\.xlsx$/i.test(f.name), r = await OX.dialog({ title: "Send to Kura", icon: "bi-cloud-arrow-up", body: `<p>What is “${esc(f.name)}”?</p>${xl ? '<label class="d-flex gap-2 mb-2"><input type="radio" name="to" value="survey" checked><span><b>A questionnaire</b><br><small class="text-muted">A Kura Form, or a Kobo form. A new survey is made from it.</small></span></label>' : ""}
        <label class="d-flex gap-2 mb-2"><input type="radio" name="to" value="dataset" ${xl ? "" : "checked"}><span><b>A table to clean</b><br><small class="text-muted">It becomes the source of a cleaning pipeline. When the file changes here, the pipeline runs again.</small></span></label>
        <label class="form-label small mt-2" for="knSurvey">Survey the table belongs to</label><select class="form-select" name="code" id="knSurvey">${D.surveys.map((s) => `<option value="${esc(s.code)}">${esc(s.title)}</option>`).join("")}</select>`, buttons: [{ label: "Cancel", value: false }, { label: "Send", value: true, cls: "btn-primary" }] });
      if (!r || !r.value) return; to = r.form.to || (xl ? "survey" : "dataset"); code = r.form.code || ""; if (to === "dataset" && !code) return OX.toast("Make a survey in Kura first.", "bad");
    } else return OX.toast("Excel, CSV and PowerPoint files can go there.", "bad");
    OX.toast("Sending…");
    try { const r = await api("send/", { file: f.id, to, code }); if (r.refused) return problems(r); OX.toast(esc(r.link.note || "Done")); location.href = to === "dataset" ? "/files/knock/" : r.link.url; } catch (e) { OX.fail(e); }
  }

  root.addEventListener("click", async (e) => {
    const b = e.target.closest("button"); if (!b) return; if (b.dataset.bring) return bring(b);
    switch (b.dataset.do) {
      case "connect": return connect();
      case "stop": wait++; return A ? load() : intro();
      case "again": return load();
      case "send": return sendFile();
      case "disconnect": if (await OX.confirm("Disconnect Knock-Knock?", "Your files stay here as ordinary files. They no longer follow Kura and Hanns, and nothing changes there.", "Disconnect", true)) { try { await api("disconnect/", {}); A = null; intro(); } catch (x) { OX.fail(x); } } return;
      case "settings": try { const r = await api("settings/", { url: document.getElementById("knUrl").value, enabled: document.getElementById("knOn").checked }); B.url = r.url; B.on = r.on; OX.toast("Saved"); if (!A) intro(); } catch (x) { OX.fail(x); }
    }
  });
  root.addEventListener("input", (e) => { if (e.target.matches("[data-q]")) { q = e.target.value; const at = e.target.selectionStart; draw(); const n = root.querySelector("[data-q]"); n.focus(); n.setSelectionRange(at, at); } });
  load();
})();
