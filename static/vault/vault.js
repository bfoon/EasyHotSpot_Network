/* Backup & disaster recovery pages. */
(function () {
  "use strict";
  const K = window.EK, V = (window.EV = {}), A = K.api("/api/v1/vault/"), esc = K.esc, $ = K.$;
  let admin = false, page = "", timer = null;
  const root = () => $("#vkPage");
  const TABS = [["overview", "Overview", "/vault/", "bi-safe2"], ["jobs", "Jobs", "/vault/jobs/", "bi-calendar2-check"],
    ["restore", "Snapshots & restore", "/vault/restore/", "bi-clock-history"], ["computers", "Computers", "/vault/computers/", "bi-pc-display"],
    ["destinations", "Destinations", "/vault/destinations/", "bi-device-hdd"], ["partner", "Partner boxes", "/vault/partner/", "bi-building-lock"],
    ["settings", "Settings", "/vault/settings/", "bi-sliders"]];
  const KIND_ICON = { local: "bi-hdd", disk: "bi-usb-drive", smb: "bi-windows", nfs: "bi-hdd-network", files: "bi-folder2", sftp: "bi-cloud-arrow-up", peer: "bi-building-lock" };
  const SRC_ICON = { state: "bi-router", boxdata: "bi-box", files: "bi-folder2-open", cctv: "bi-camera-video", forge: "bi-git", folder: "bi-folder", machine: "bi-pc-display" };
  const RUN_ICON = { backup: "bi-cloud-arrow-up", restore: "bi-arrow-counterclockwise", check: "bi-clipboard2-check", prune: "bi-recycle", copy: "bi-copy", drill: "bi-bullseye", archive: "bi-archive" };
  const empty = (icon, text, btn) => `<div class="vk-empty"><i class="bi ${icon}"></i>${text}${btn ? `<div class="mt-3">${btn}</div>` : ""}</div>`;
  const need = () => { if (!admin) { K.toast("Only an administrator can do that.", "error"); return false; } return true; };

  V.start = function (p, isAdmin) {
    page = p; admin = isAdmin;
    K.tabs($("#vkTabs"), TABS, p);
    const fn = ({ overview, jobs, restore, computers, destinations, partner, settings })[p];
    fn().catch(K.fail);
    // the pages that show state follow every run, snapshot and destination as it changes (restore and settings are forms)
    if (["overview", "jobs", "computers", "destinations", "partner"].includes(p)) K.live(root(), "vault", fn);
  };
  const again = (fn, ms) => { clearTimeout(timer); timer = setTimeout(() => fn().catch(() => {}), ms); };

  // ------------------------------------------------------------------ runs
  const runRow = (r) => `<div class="vk-row" data-run="${r.id}" style="cursor:pointer"><span class="vk-ico"><i class="bi ${RUN_ICON[r.kind] || "bi-gear"}"></i></span>
    <div class="grow"><div class="t">${esc(r.title || r.kind_label)}</div><small>${K.when(r.started)} · ${esc(r.trigger)}${r.stats && r.stats.files != null ? ` · ${r.stats.files} files, ${K.size(r.stats.bytes)}${r.stats.stored != null ? `, ${K.size(r.stats.stored)} new` : ""}` : ""}${r.status === "running" && r.progress.files ? ` · ${r.progress.files} files so far` : ""}</small></div>${K.pill(r.status)}</div>`;
  function bindRuns(el) { K.$$("[data-run]", el).forEach((x) => (x.onclick = () => showRun(x.dataset.run))); }
  async function showRun(id) {
    let stop = false;
    const m = K.modal({ title: "What happened", size: "lg", ok: "", cancel: "Close", body: `<div id="runBody">Loading…</div>` });
    m.el.addEventListener("hidden.bs.modal", () => (stop = true));
    const load = async () => {
      const { run: r } = await A.get(`runs/${id}/`);
      const s = r.stats || {};
      $("#runBody", m.el).innerHTML = `<div class="d-flex gap-2 align-items-center mb-2">${K.pill(r.status)}<b>${esc(r.title)}</b><span class="text-muted small ms-auto">${K.when(r.started)}${r.ended ? " · " + K.dur((new Date(r.ended) - new Date(r.started)) / 1000) : ""}</span></div>
        ${s.files != null ? `<div class="vk-stats"><div class="vk-stat"><b>${s.files}</b><span>files</span></div><div class="vk-stat"><b>${K.size(s.bytes)}</b><span>protected</span></div>${s.stored != null ? `<div class="vk-stat"><b>${K.size(s.stored)}</b><span>new on the disk</span></div><div class="vk-stat"><b>${s.unchanged ?? 0}</b><span>unchanged, not re-read</span></div>` : ""}${s.mbps ? `<div class="vk-stat"><b>${s.mbps} MB/s</b><span>restore speed</span></div>` : ""}</div>` : ""}
        <div class="vk-log">${esc(r.log || "…")}</div>`;
      if (!stop && (r.status === "running" || r.status === "queued")) setTimeout(load, 1500);
    };
    load().catch(K.fail);
  }
  V.showRun = showRun;

  // ------------------------------------------------------------------ overview
  async function overview() {
    const o = await A.get("overview/"), r = o.ready, t = o.totals;
    const ratio = t.stored ? (t.logical / t.stored) : 0;
    const col = r.score >= 85 ? "#19c37d" : r.score >= 55 ? "#ffb020" : "#ff5a5f";
    root().innerHTML = `
      <div class="vk-hero"><div class="vk-ring" style="--p:${r.score};--c:${col}"><div><b>${r.score}</b><span>ready for a disaster</span></div></div>
        <div><h2 style="font-size:1.25rem;font-weight:800;margin:0 0 .5rem">${r.score >= 85 ? "You could lose this box today and be back tomorrow." : r.score >= 55 ? "Protected — a few things would make recovery certain." : "Not protected yet. Start with the first item."}</h2>
        ${r.items.map((i) => `<div class="vk-check ${i.ok ? "ok" : "no"}"><i class="bi ${i.ok ? "bi-check-circle-fill" : "bi-exclamation-circle"}"></i><div>${esc(i.title)}${i.ok ? "" : `<small>${esc(i.hint)}</small>`}</div></div>`).join("")}
        ${admin && !o.jobs.length ? `<button class="btn btn-light btn-sm mt-2" id="quick"><i class="bi bi-magic me-1"></i>Protect this box now (one click)</button>` : ""}</div></div>
      <div class="vk-stats"><div class="vk-stat"><b>${K.size(t.protected)}</b><span>protected (latest of each job)</span></div>
        <div class="vk-stat"><b>${K.size(t.stored)}</b><span>used on the destinations</span></div>
        <div class="vk-stat"><b>${ratio ? ratio.toFixed(1) + "×" : "—"}</b><span>saved by deduplication</span></div>
        <div class="vk-stat"><b>${t.snapshots}</b><span>snapshots to go back to</span></div>
        <div class="vk-stat"><b>${t.machines}</b><span>computers backed up</span></div></div>
      <div class="vk-grid"><div class="vk-card"><h3><i class="bi bi-calendar2-check"></i>Jobs<a class="ms-auto small" href="/vault/jobs/">all</a></h3>
        ${o.jobs.map(jobRow).join("") || empty("bi-calendar2-plus", "No job yet.")}</div>
        <div class="vk-card"><h3><i class="bi bi-activity"></i>Lately</h3><div class="vk-timeline mb-2">${o.runs.slice().reverse().map((x) => `<i class="${x.status}" style="height:${20 + Math.min(80, Math.log10((x.stats && x.stats.bytes || 1) + 10) * 9)}%" title="${esc(x.title)}"></i>`).join("")}</div>
        ${o.runs.slice(0, 7).map(runRow).join("") || empty("bi-hourglass", "Nothing has run yet.")}</div>
        <div class="vk-card"><h3><i class="bi bi-device-hdd"></i>Where the backups are<a class="ms-auto small" href="/vault/destinations/">all</a></h3>
        ${o.destinations.map(destRow).join("") || empty("bi-device-hdd", "No destination yet.")}</div></div>`;
    bindRuns(root()); bindJobs(root(), overview);
    const q = $("#quick"); if (q) q.onclick = quickStart;
    if (o.runs.some((x) => x.status === "running" || x.status === "queued") || o.jobs.some((j) => j.running)) again(overview, 3000);
  }
  async function quickStart() {
    K.modal({ title: "Protect this box now", ok: "Create and run", body: `<p>This makes a sealed repository on the box's own disk and a daily job for the box's settings, database and keys. Add a USB disk, a NAS or a partner box afterwards for a copy somewhere else.</p>
      ${K.field("Password that seals the backups", "password", "", 'type="password" autocomplete="new-password"', "At least 8 characters. Needed to open the backups on another box — together with the recovery key you get next.")}`,
      onOk: async (el) => {
        const d = await A.post("destinations/", { name: "On this box", kind: "local", password: K.val(el, "password") });
        const j = await A.post("jobs/", { name: "This box (daily)", destination: d.destination.id, sources: [{ kind: "state" }, { kind: "boxdata" }], schedule: { every: "daily", at: "01:30" } });
        await A.post(`jobs/${j.job.id}/`, { action: "run" });
        showKey(d.recovery_key, d.destination.id, overview);
      } });
  }
  function showKey(key, destId, after) {
    K.modal({ title: "Write down the recovery key", ok: "I have written it down", cancel: "", body: `<p>If this box is lost <b>and</b> the password forgotten, this key is the only way to open the backups. It is shown once.</p>
      <div class="vk-key">${esc(key)}</div><p class="small text-muted mt-2 mb-0">Print it or keep it in a password manager — not on this box.</p>`,
      onOk: async () => { await A.post(`destinations/${destId}/`, { action: "recovery_saved" }); if (after) after().catch(K.fail); } });
  }

  // ------------------------------------------------------------------ jobs
  const srcText = (j) => j.machine ? "a computer" : j.sources.map((s) => s.kind === "folder" ? s.path : ({ state: "this box", boxdata: "box data", files: "file server", cctv: s.what === "all" ? "all CCTV" : "CCTV evidence", forge: "code" })[s.kind]).join(", ");
  const jobRow = (j) => `<div class="vk-row"><span class="vk-ico"><i class="bi ${j.machine ? "bi-pc-display" : SRC_ICON[(j.sources[0] || {}).kind] || "bi-archive"}"></i></span>
    <div class="grow"><div class="t">${esc(j.name)} ${j.enabled ? "" : K.pill("", "paused")}</div><small>${esc(srcText(j))} → ${esc(j.destination_name)} · ${esc(j.schedule_text)}</small>
    <small>${j.last_ok ? "last good " + K.ago(j.last_ok) + " — " + esc(j.last_note) : esc(j.last_note || "never ran")}${j.next_run ? " · next " + K.ago(j.next_run) : ""}</small></div>
    ${j.running ? K.pill("running") : K.pill(j.last_status || "", j.last_status || "new")}
    ${admin ? `<div class="btn-group btn-group-sm"><button class="btn btn-dark" data-jrun="${j.id}" title="Back up now"><i class="bi bi-play-fill"></i></button>
      <button class="btn btn-outline-secondary dropdown-toggle" data-bs-toggle="dropdown"></button><ul class="dropdown-menu dropdown-menu-end">
      <li><a class="dropdown-item" data-jfull="${j.id}">Full backup now (re-read every file)</a></li><li><a class="dropdown-item" data-jedit="${j.id}">Edit…</a></li>
      <li><a class="dropdown-item" href="/vault/restore/?job=${j.id}">Snapshots (${j.snapshots})</a></li>
      ${j.machine ? "" : `<li><a class="dropdown-item text-danger" data-jdel="${j.id}">Delete job</a></li>`}</ul></div>` : ""}</div>`;
  function bindJobs(el, reload) {
    const go = async (id, mode) => { if (!need()) return; try { const r = await A.post(`jobs/${id}/`, { action: "run", mode }); K.toast(r.note || "Started."); if (r.run) showRun(r.run); reload().catch(() => {}); } catch (e) { K.fail(e); } };
    K.$$("[data-jrun]", el).forEach((b) => (b.onclick = () => go(b.dataset.jrun, "auto")));
    K.$$("[data-jfull]", el).forEach((b) => (b.onclick = () => go(b.dataset.jfull, "full")));
    K.$$("[data-jedit]", el).forEach((b) => (b.onclick = () => editJob(b.dataset.jedit, reload)));
    K.$$("[data-jdel]", el).forEach((b) => (b.onclick = async () => { if (await K.confirm("Delete this job?", "Its snapshots stay in the repository until you remove them.", "Delete", true)) { await A.del(`jobs/${b.dataset.jdel}/`).catch(K.fail); reload(); } }));
  }
  async function jobs() {
    const [{ jobs: js }, { destinations: ds }] = await Promise.all([A.get("jobs/"), A.get("destinations/")]);
    $("#vkActions").innerHTML = admin ? `<button class="btn btn-dark btn-sm" id="newJob"><i class="bi bi-plus-lg me-1"></i>New job</button>` : "";
    root().innerHTML = `<div class="vk-card">${js.map(jobRow).join("") || empty("bi-calendar2-plus", ds.length ? "No job yet — a job says what to back up, where and when." : "Add a destination first (where backups are kept).", ds.length ? "" : `<a class="btn btn-dark btn-sm" href="/vault/destinations/">Add a destination</a>`)}</div>
      <p class="small text-muted mt-3"><b>Full, incremental, partial:</b> every backup is a complete picture you can restore alone, yet only pieces never seen before are stored. A normal run reads only files that changed (incremental); a <i>full</i> run re-reads every file to be sure — it still stores only what is new. A job with a few sources or folders is a partial backup.</p>`;
    bindJobs(root(), jobs);
    const nb = $("#newJob"); if (nb) nb.onclick = () => (ds.filter((d) => !d.mirror_of).length ? editJob("", jobs) : K.toast("Add a destination first.", "error"));
    if (js.some((j) => j.running)) again(jobs, 3000);
  }
  async function editJob(id, reload) {
    const [{ kinds, keep, schedule }, { destinations: ds }, cur] = await Promise.all([A.get("sources/"), A.get("destinations/"), id ? A.get(`jobs/${id}/`) : null]);
    const j = cur ? cur.job : { name: "", sources: [{ kind: "state" }], excludes: "", schedule, keep, full_every: 30, enabled: true, destination: (ds.find((d) => !d.mirror_of) || {}).id };
    const s = j.schedule, has = (k) => j.sources.some((x) => x.kind === k), folders = j.sources.filter((x) => x.kind === "folder").map((x) => x.path).join("\n");
    const cctvAll = (j.sources.find((x) => x.kind === "cctv") || {}).what === "all";
    K.modal({ title: id ? "Edit job" : "New backup job", size: "lg", ok: "Save", body: `
      <div class="row g-3"><div class="col-md-7">${K.field("Name", "name", j.name, 'placeholder="Office files, nightly"')}</div>
      <div class="col-md-5"><label class="form-label small fw-semibold mb-1">Destination</label><select class="form-select" name="destination">${ds.filter((d) => !d.mirror_of).map((d) => `<option value="${d.id}" ${d.id === j.destination ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select></div></div>
      ${j.machine ? `<p class="small text-muted">What is backed up is chosen on the computer's own card (Computers).</p>` : `<label class="form-label small fw-semibold mb-1">What to back up</label>
      ${kinds.filter((k) => k.kind !== "folder").map((k) => `<div class="vk-src"><input class="form-check-input" type="checkbox" name="src-${k.kind}" id="s-${k.kind}" ${has(k.kind) ? "checked" : ""}><label for="s-${k.kind}"><i class="bi ${SRC_ICON[k.kind]} me-1"></i>${esc(k.label)}</label>
        ${k.kind === "cctv" ? `<select class="form-select form-select-sm w-auto ms-2" name="cctv-what"><option value="protected">only evidence and protected recordings</option><option value="all" ${cctvAll ? "selected" : ""}>every recording (large)</option></select>` : ""}</div>`).join("")}
      <div class="mt-2"><label class="form-label small fw-semibold mb-1"><i class="bi bi-folder me-1"></i>Folders (one full path per line)</label><textarea class="form-control font-monospace" name="folders" rows="2" placeholder="/srv/projects">${esc(folders)}</textarea></div>`}
      <div class="mt-2"><label class="form-label small fw-semibold mb-1">Skip (one pattern per line)</label><textarea class="form-control font-monospace" name="excludes" rows="2" placeholder="*.tmp&#10;node_modules">${esc(j.excludes)}</textarea></div>
      <hr><div class="row g-3"><div class="col-md-4"><label class="form-label small fw-semibold mb-1">When</label><select class="form-select" name="every">
        ${[["manual", "Only by hand"], ["interval", "Every N minutes"], ["hourly", "Every hour"], ["daily", "On chosen days"], ["monthly", "Once a month"]].map(([v, l]) => `<option value="${v}" ${(s.every === "weekly" ? "daily" : s.every) === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
        <div class="col-md-3" data-for="hourly daily monthly">${K.field("At", "at", s.at || "01:30", 'type="time"')}</div>
        <div class="col-md-3" data-for="interval">${K.field("Minutes", "minutes", s.minutes || 60, 'type="number" min="5"')}</div>
        <div class="col-md-3" data-for="monthly">${K.field("Day of month", "day", s.day || 1, 'type="number" min="1" max="28"')}</div>
        <div class="col-md-5" data-for="daily"><label class="form-label small fw-semibold mb-1">Days</label><div class="vk-days">${["M", "T", "W", "T", "F", "S", "S"].map((d, i) => `<label><input type="checkbox" name="day-${i}" ${(s.days || [0, 1, 2, 3, 4, 5, 6]).includes(i) ? "checked" : ""}><span>${d}</span></label>`).join("")}</div></div></div>
      <div class="form-check mt-1"><input class="form-check-input" type="checkbox" name="on_connect" id="onc" ${s.on_connect ? "checked" : ""}><label class="form-check-label small" for="onc">Also run when its USB disk is plugged in</label></div>
      <hr><label class="form-label small fw-semibold mb-1">Keep</label><div class="row g-2">${[["last", "the last"], ["hourly", "hourly"], ["daily", "daily"], ["weekly", "weekly"], ["monthly", "monthly"], ["yearly", "yearly"]].map(([k, l]) => `<div class="col-4 col-md-2"><div class="input-group input-group-sm"><input class="form-control" type="number" min="0" name="keep-${k}" value="${j.keep[k] ?? 0}"></div><div class="form-text">${l}</div></div>`).join("")}</div>
      <div class="row g-3 mt-1"><div class="col-md-6">${K.field("Re-read every file each … days (0 = never)", "full_every", j.full_every, 'type="number" min="0"')}</div>
      <div class="col-md-6 d-flex align-items-end pb-2"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" name="enabled" id="jen" ${j.enabled ? "checked" : ""}><label class="form-check-label" for="jen">Scheduled runs are on</label></div></div></div>`,
      onShow: (el) => { const sel = el.querySelector("[name=every]"); const f = () => K.$$("[data-for]", el).forEach((x) => (x.style.display = x.dataset.for.split(" ").includes(sel.value) ? "" : "none")); sel.onchange = f; f(); },
      onOk: async (el) => {
        const b = { name: K.val(el, "name") || "Backup", destination: K.val(el, "destination"), excludes: el.querySelector("[name=excludes]").value,
          schedule: { every: K.val(el, "every"), at: K.val(el, "at"), minutes: +K.val(el, "minutes"), day: +K.val(el, "day"), on_connect: K.val(el, "on_connect"), days: [0, 1, 2, 3, 4, 5, 6].filter((i) => K.val(el, "day-" + i)) },
          keep: Object.fromEntries(["last", "hourly", "daily", "weekly", "monthly", "yearly"].map((k) => [k, +K.val(el, "keep-" + k) || 0])), full_every: +K.val(el, "full_every") || 0, enabled: K.val(el, "enabled") };
        if (!j.machine) {
          b.sources = kinds.filter((k) => k.kind !== "folder" && K.val(el, "src-" + k.kind)).map((k) => k.kind === "cctv" ? { kind: "cctv", what: K.val(el, "cctv-what") } : { kind: k.kind });
          el.querySelector("[name=folders]").value.split("\n").map((x) => x.trim()).filter(Boolean).forEach((p) => b.sources.push({ kind: "folder", path: p }));
        }
        await A.post(id ? `jobs/${id}/` : "jobs/", b); K.toast("Saved."); reload().catch(K.fail);
      } });
  }

  // ------------------------------------------------------------------ destinations
  const destRow = (d) => `<div class="vk-row"><span class="vk-ico"><i class="bi ${KIND_ICON[d.kind]}"></i></span>
    <div class="grow"><div class="t">${esc(d.name)} ${d.offsite ? K.pill("ok", "off-site") : ""} ${d.mirror_of ? K.pill("", "second copy of " + d.mirror_name) : ""} ${d.recovery_saved ? "" : K.pill("warn", "recovery key not confirmed")}</div>
      <small>${esc(d.kind_label)} · ${esc(d.source || "")}</small>
      <small>${K.size(d.used)} used${d.free != null ? " · " + K.size(d.free) + " free" : ""} · ${d.snapshots} snapshots${d.checked_ok ? " · checked " + K.ago(d.checked_ok) : ""}${d.mirrored ? " · copied " + K.ago(d.mirrored) : ""}${d.note ? " · " + esc(d.note) : ""}</small>
      ${d.total ? `<div class="vk-bar mt-1"><i style="width:${Math.min(100, 100 * (1 - d.free / d.total)).toFixed(0)}%"></i></div>` : ""}</div>
    ${K.pill(d.status === "ok" ? "ok" : "missing", d.status === "ok" ? "connected" : "not connected")}
    ${admin && page === "destinations" ? `<div class="dropdown"><button class="btn btn-sm btn-outline-secondary dropdown-toggle" data-bs-toggle="dropdown">Actions</button><ul class="dropdown-menu dropdown-menu-end">
      <li><a class="dropdown-item" data-dact="check" data-id="${d.id}">Check everything now (reads it all back)</a></li>
      <li><a class="dropdown-item" data-dact="drill" data-id="${d.id}">Run a restore drill</a></li>
      ${d.mirror_of ? `<li><a class="dropdown-item" data-dact="copy_now" data-id="${d.id}">Copy now</a></li>` : `<li><a class="dropdown-item" data-dact="prune" data-id="${d.id}">Clean up (give room back)</a></li>
      <li><a class="dropdown-item" data-dact="mirror" data-id="${d.id}">Add a second copy of it…</a></li><li><a class="dropdown-item" data-dact="new_recovery" data-id="${d.id}">New recovery key…</a></li>`}
      <li><a class="dropdown-item" data-dact="sync" data-id="${d.id}">Re-read its list of snapshots</a></li>
      <li><a class="dropdown-item text-danger" data-dact="forget" data-id="${d.id}">Disconnect (backups stay on it)</a></li></ul></div>` : ""}</div>`;
  async function destinations() {
    const { destinations: ds } = await A.get("destinations/");
    $("#vkActions").innerHTML = admin ? `<button class="btn btn-dark btn-sm" id="newDest"><i class="bi bi-plus-lg me-1"></i>Add a destination</button>` : "";
    root().innerHTML = `<div class="vk-card">${ds.map(destRow).join("") || empty("bi-device-hdd", "Where should backups be kept? A USB or internal disk, a NAS or Windows share, an SFTP server, the box's own disk, or a partner EasyHotSpot box.")}</div>
      <p class="small text-muted mt-3"><i class="bi bi-shield-lock me-1"></i>Everything is cut into pieces, deduplicated, compressed and sealed with AES-256 <b>on this box</b> before it is written or sent: a stolen disk, a NAS administrator or a partner box sees only sealed packs. The 3-2-1 rule: 3 copies, on 2 kinds of storage, 1 somewhere else.</p>`;
    const nb = $("#newDest"); if (nb) nb.onclick = () => addDest(null);
    K.$$("[data-dact]").forEach((a) => (a.onclick = async () => {
      const id = a.dataset.id, act = a.dataset.dact, d = ds.find((x) => String(x.id) === id);
      try {
        if (act === "mirror") return addDest(d);
        if (act === "forget") { if (await K.confirm(`Disconnect “${esc(d.name)}”?`, "Its backups stay where they are; connect it again later with its password.", "Disconnect", true)) { await A.del(`destinations/${id}/`); destinations(); } return; }
        if (act === "new_recovery" && !(await K.confirm("Make a new recovery key?", "The old key stops working."))) return;
        const r = await A.post(`destinations/${id}/`, { action: act });
        if (r.recovery_key) showKey(r.recovery_key, id, destinations); else if (r.run) showRun(r.run); else { K.toast("Done."); destinations(); }
      } catch (e) { K.fail(e); }
    }));
  }
  async function addDest(mirrorOf) {
    let disks = { disks: [], drives: [] };
    try { disks = await A.get("disks/"); } catch (e) { /* no agent */ }
    const parts = [];
    disks.disks.forEach((d) => { (d.parts && d.parts.length ? d.parts : [d]).forEach((p) => parts.push({ path: p.path, label: `${d.model || d.path} — ${p.path} (${K.size(p.size)}${p.fstype ? ", " + p.fstype : ", empty"})` })); });
    K.modal({ title: mirrorOf ? `Second copy of “${esc(mirrorOf.name)}”` : "Add a destination", size: "lg", ok: mirrorOf ? "Connect and copy" : "Connect", body: `
      <div class="row g-3"><div class="col-md-6">${K.field("Name", "name", mirrorOf ? mirrorOf.name + " (copy)" : "", 'placeholder="USB disk in the safe"')}</div>
      <div class="col-md-6"><label class="form-label small fw-semibold mb-1">Kind</label><select class="form-select" name="kind">
        <option value="disk">USB / internal disk</option><option value="smb">Windows share / NAS (SMB)</option><option value="nfs">NAS (NFS)</option><option value="sftp">SFTP / SSH server</option>
        <option value="peer">Partner EasyHotSpot box</option><option value="local">Folder on the box</option>${disks.drives.length ? `<option value="files">File-server drive</option>` : ""}</select></div></div>
      <div data-k="disk"><label class="form-label small fw-semibold mb-1">Disk</label><select class="form-select" name="device">${parts.map((p) => `<option value="${esc(p.path)}">${esc(p.label)}</option>`).join("") || "<option value=''>no disk found — plug it in and open this again</option>"}</select>
        <div class="form-check mt-1"><input class="form-check-input" type="checkbox" name="erase" id="er"><label class="form-check-label small" for="er">Erase and format it (ext4) — everything on it is lost</label></div></div>
      <div data-k="smb nfs">${K.field("Share", "source", "", 'placeholder="//nas/backups   or   nas:/volume1/backups"')}<div class="row g-2" data-k="smb"><div class="col">${K.field("User", "username")}</div><div class="col">${K.field("Password", "share_password", "", 'type="password" autocomplete="new-password"')}</div><div class="col">${K.field("Domain (optional)", "domain")}</div></div></div>
      <div data-k="sftp"><div class="row g-2"><div class="col-6">${K.field("Server", "host")}</div><div class="col-2">${K.field("Port", "port", "22")}</div><div class="col-4">${K.field("User", "user")}</div></div><div class="row g-2"><div class="col">${K.field("Password", "sftp_password", "", 'type="password" autocomplete="new-password"')}</div><div class="col">${K.field("Folder", "path", "easyhotspot-vault")}</div></div></div>
      <div data-k="peer"><label class="form-label small fw-semibold mb-1">Pairing code from the partner box (its Backup › Partner boxes page)</label><textarea class="form-control font-monospace" name="code" rows="3" placeholder="EHSV1.…"></textarea></div>
      <div data-k="local">${K.field("Folder (empty: the box's own data disk)", "lpath", "", 'placeholder="/mnt/bigdisk/backups"')}</div>
      <div data-k="files"><label class="form-label small fw-semibold mb-1">Drive</label><select class="form-select" name="drive">${disks.drives.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select></div>
      ${mirrorOf ? `<p class="small text-muted mt-2 mb-0">The sealed repository is copied there after every backup — only new packs travel. It opens with the same password and recovery key, also from another box.</p>` : `<hr>
      ${K.field("Password that seals the backups", "password", "", 'type="password" autocomplete="new-password"', "At least 8 characters. You need it (or the recovery key) to open the backups from another box.")}
      <div class="form-check"><input class="form-check-input" type="checkbox" name="existing" id="ex"><label class="form-check-label small" for="ex">There are EasyHotSpot backups there already — open them (disaster recovery)</label></div>
      <div data-ex style="display:none">${K.field("…or the recovery key instead of the password", "recovery", "", 'placeholder="XXXX-XXXX-…"')}</div>`}
      <div class="form-check mt-2"><input class="form-check-input" type="checkbox" name="offsite" id="off"><label class="form-check-label small" for="off">It is kept somewhere else than this box (counts as the off-site copy)</label></div>`,
      onShow: (el) => { const sel = el.querySelector("[name=kind]"); const f = () => { K.$$("[data-k]", el).forEach((x) => (x.style.display = x.dataset.k.split(" ").includes(sel.value) ? "" : "none")); el.querySelector("[name=offsite]").checked = ["sftp", "peer"].includes(sel.value); };
        sel.onchange = f; f(); const ex = el.querySelector("[name=existing]"); if (ex) ex.onchange = () => (el.querySelector("[data-ex]").style.display = ex.checked ? "" : "none"); },
      onOk: async (el) => {
        const kind = K.val(el, "kind"), b = { name: K.val(el, "name"), kind, offsite: K.val(el, "offsite"), password: K.val(el, "password"), existing: K.val(el, "existing"), recovery: K.val(el, "recovery") };
        if (mirrorOf) b.mirror_of = mirrorOf.id;
        if (kind === "disk") Object.assign(b, { device: K.val(el, "device"), erase: K.val(el, "erase") });
        if (kind === "smb" || kind === "nfs") Object.assign(b, { source: K.val(el, "source"), username: K.val(el, "username"), share_password: K.val(el, "share_password"), domain: K.val(el, "domain") });
        if (kind === "sftp") Object.assign(b, { host: K.val(el, "host"), port: K.val(el, "port"), user: K.val(el, "user"), share_password: K.val(el, "sftp_password"), path: K.val(el, "path") });
        if (kind === "peer") b.code = el.querySelector("[name=code]").value;
        if (kind === "local") b.path = K.val(el, "lpath");
        if (kind === "files") b.drive = K.val(el, "drive");
        const r = await A.post("destinations/", b);
        if (mirrorOf) { A.post(`destinations/${r.destination.id}/`, { action: "copy_now" }).then(() => destinations()).catch(K.fail); K.toast("Connected — the first copy is running."); }
        if (r.recovery_key) showKey(r.recovery_key, r.destination.id, page === "destinations" ? destinations : null); else if (page === "destinations") destinations();
      } });
  }

  // ------------------------------------------------------------------ snapshots & restore
  async function restore() {
    const q = new URLSearchParams(location.search);
    const { snapshots: ss } = await A.get("snapshots/" + (q.get("job") ? `?job=${q.get("job")}` : ""));
    if (!ss.length) { root().innerHTML = `<div class="vk-card">${empty("bi-clock-history", "No snapshot yet — run a job first.")}</div>`; return; }
    const groups = {};
    ss.forEach((s) => (groups[s.job_name || "?"] = groups[s.job_name || "?"] || []).push(s));
    root().innerHTML = Object.entries(groups).map(([name, list]) => `<div class="vk-card mb-3"><h3><i class="bi bi-archive"></i>${esc(name)}<span class="text-muted fw-normal small">${list.length} snapshots</span></h3>
      ${list.map((s) => `<div class="vk-row"><span class="vk-ico"><i class="bi ${s.hold ? "bi-lock-fill" : "bi-clock-history"}"></i></span>
        <div class="grow"><div class="t">${K.when(s.time)} <span class="fw-normal text-muted small">${K.ago(s.time)}</span> ${s.mode === "full" ? K.pill("", "full") : ""} ${s.hold ? K.pill("warn", "on hold") : ""} ${s.drilled ? K.pill("ok", "restore proven") : ""}</div>
        <small>${s.stats.files ?? "?"} files · ${K.size(s.stats.bytes)} · ${K.size(s.stats.stored)} new · ${esc(s.destination_name)}${s.note ? " · " + esc(s.note) : ""}</small></div>
        <button class="btn btn-sm btn-dark" data-open="${s.id}|${s.destination}"><i class="bi bi-folder2-open me-1"></i>Open</button>
        ${admin ? `<div class="dropdown"><button class="btn btn-sm btn-outline-secondary dropdown-toggle" data-bs-toggle="dropdown"></button><ul class="dropdown-menu dropdown-menu-end">
          ${s.has_state ? `<li><a class="dropdown-item" data-state="${s.id}|${s.destination}"><i class="bi bi-life-preserver me-1"></i>Recover this box from it…</a></li>` : ""}
          <li><a class="dropdown-item" data-hold="${s.id}|${s.destination}|${s.hold ? 0 : 1}">${s.hold ? "Release the hold" : "Hold (never delete automatically)"}</a></li>
          <li><a class="dropdown-item text-danger" data-sdel="${s.id}|${s.destination}">Delete this snapshot</a></li></ul></div>` : ""}</div>`).join("")}</div>`).join("");
    const ref = (v) => { const [snapshot, destination] = v.split("|"); return { snapshot, destination }; };
    K.$$("[data-open]").forEach((b) => (b.onclick = () => browser(ref(b.dataset.open), ss.find((s) => s.id === ref(b.dataset.open).snapshot))));
    K.$$("[data-hold]").forEach((b) => (b.onclick = async () => { await A.post("snapshot/", { ...ref(b.dataset.hold), hold: b.dataset.hold.endsWith("1") }).catch(K.fail); restore(); }));
    K.$$("[data-sdel]").forEach((b) => (b.onclick = async () => { if (await K.confirm("Delete this snapshot?", "It cannot be restored afterwards. Other snapshots are not affected.", "Delete", true)) { await A.post("snapshot/", { ...ref(b.dataset.sdel), action: "delete" }).catch(K.fail); restore(); } }));
    K.$$("[data-state]").forEach((b) => (b.onclick = () => recover(ref(b.dataset.state))));
  }
  function recover(r) {
    K.modal({ title: "Recover this box", danger: true, ok: "Recover", body: `<p>Replace this box's present state with the one in the snapshot. A quick settings backup of the present state is made first.</p>
      <select class="form-select mb-2" name="what"><option value="settings">Settings and history (works across versions)</option><option value="database">Everything: the exact database and the secret key (same version, a fresh box)</option><option value="key">Only the secret key (saved passwords work again)</option></select>
      ${K.field("Type RECOVER to confirm", "confirm")}`,
      onOk: async (el) => { const x = await A.post("restore-state/", { ...r, what: K.val(el, "what"), confirm: K.val(el, "confirm") }); K.modal({ title: "Recovery", ok: "", cancel: "Close", body: `${K.pill(x.run.status)}<div class="vk-log mt-2">${esc(x.run.log)}</div>` }); } });
  }
  function browser(r, snap) {
    let path = "", picked = new Set();
    const m = K.modal({ title: `Snapshot of ${K.when(snap.time)}`, size: "xl", ok: admin ? "Restore the ticked…" : "", cancel: "Close",
      body: `<div class="d-flex gap-2 mb-2"><div class="vk-crumbs grow small align-self-center" id="crumbs"></div><input class="form-control form-control-sm" style="max-width:220px" id="bq" placeholder="Find a file by name"></div><div class="vk-files" id="bfiles">Loading…</div><div class="small text-muted mt-2" id="bsel"></div>`,
      onOk: () => { doRestore(r, picked.size ? [...picked] : [path], snap); return false; } });
    const el = m.el, qs = (o) => new URLSearchParams({ snapshot: r.snapshot, destination: r.destination, ...o }).toString();
    const show = async (q) => {
      const { items } = await A.get("browse/?" + qs(q ? { path, q } : { path }));
      const parts = path ? path.split("/") : [];
      $("#crumbs", el).innerHTML = `<a data-p="">snapshot</a>` + parts.map((p, i) => ` / <a data-p="${esc(parts.slice(0, i + 1).join("/"))}">${esc(p)}</a>`).join("");
      K.$$("#crumbs a", el).forEach((a) => (a.onclick = () => { path = a.dataset.p; $("#bq", el).value = ""; show(); }));
      $("#bfiles", el).innerHTML = items.map((f) => `<div class="f ${f.type}" data-path="${esc(f.path)}" data-type="${f.type}"><input type="checkbox" class="form-check-input" ${picked.has(f.path) ? "checked" : ""}>
        <i class="bi ${f.type === "d" ? "bi-folder-fill text-warning" : f.type === "l" ? "bi-link-45deg" : "bi-file-earmark"}"></i><span class="n">${esc(f.name)}</span><small>${K.size(f.size)}</small><small style="width:130px">${f.mtime ? K.when(f.mtime) : ""}</small></div>`).join("") || `<div class="vk-empty">Nothing here.</div>`;
      K.$$("#bfiles .f", el).forEach((row) => {
        row.querySelector("input").onclick = (e) => { e.stopPropagation(); e.target.checked ? picked.add(row.dataset.path) : picked.delete(row.dataset.path); sel(); };
        if (row.dataset.type === "d") row.onclick = () => { path = row.dataset.path; $("#bq", el).value = ""; show(); };
      });
      sel();
    };
    const sel = () => ($("#bsel", el).innerHTML = picked.size ? `${picked.size} ticked · <a href="/api/v1/vault/download/?${qs({})}&${[...picked].map((p) => "path=" + encodeURIComponent(p)).join("&")}">download them as .tar</a>` : "Tick files or folders — or restore the folder you are in.");
    let t; $("#bq", el).oninput = (e) => { clearTimeout(t); t = setTimeout(() => show(e.target.value.trim()), 300); };
    show().catch(K.fail);
  }
  function doRestore(r, paths, snap) {
    const top = (paths[0] || "").split("/")[0], orig = (snap.roots || {})[top] || "";
    K.modal({ title: "Restore", ok: "Restore", body: `<p class="small text-muted">${paths.filter(Boolean).length ? esc(paths.join(", ")) : "the whole snapshot"}</p>
      <div class="form-check"><input class="form-check-input" type="radio" name="mode" id="m1" value="folder" checked><label class="form-check-label" for="m1">To a folder on the box (nothing is replaced)</label></div>
      ${K.field("", "folder", "", 'placeholder="empty: a new folder under the box\'s restored/ folder"')}
      <div class="form-check"><input class="form-check-input" type="radio" name="mode" id="m2" value="original" ${orig.startsWith("/") ? "" : "disabled"}><label class="form-check-label" for="m2">Back where it came from${orig.startsWith("/") ? ` (<code>${esc(orig)}</code>) — replaces present files` : " — not possible for this source"}</label></div>
      ${K.field("", "confirm", "", 'placeholder="type RESTORE for this choice"')}`,
      onOk: async (el) => { const mode = el.querySelector("[name=mode]:checked").value; const x = await A.post("restore/", { ...r, paths, mode, folder: K.val(el, "folder"), confirm: K.val(el, "confirm") }); showRun(x.run); } });
  }

  // ------------------------------------------------------------------ computers
  async function computers() {
    const [{ machines: ms, client }, { destinations: ds }] = await Promise.all([A.get("machines/"), A.get("destinations/")]);
    $("#vkActions").innerHTML = admin ? `<button class="btn btn-dark btn-sm" id="newPc"><i class="bi bi-plus-lg me-1"></i>Add a computer or server</button>` : "";
    root().innerHTML = `<div class="vk-card">${ms.map((m) => { const j = m.job || {}; const live = m.last_seen && Date.now() - new Date(m.last_seen) < 15 * 60e3;
      return `<div class="vk-row"><span class="vk-ico"><i class="bi ${m.method === "client" ? "bi-laptop" : m.method === "smb" ? "bi-windows" : "bi-terminal"}"></i></span>
        <div class="grow"><div class="t">${esc(m.name)} ${m.method === "client" ? K.pill(live ? "ok" : "", live ? "online" : m.last_seen ? "seen " + K.ago(m.last_seen) : "never connected") : ""}</div>
        <small>${esc(m.method_label)}${m.os ? " · " + esc(m.os) : ""} · ${esc((m.config.paths || []).join(", ") || m.config.share || "no folders chosen")}</small>
        <small>${j.last_ok ? "last good " + K.ago(j.last_ok) + " — " + esc(j.last_note) : esc(j.last_note || "no backup yet")} · ${esc(j.schedule_text || "")}</small></div>
        ${K.pill(j.running ? "running" : j.last_status || "", j.running ? "running" : j.last_status || "new")}
        ${admin ? `<div class="btn-group btn-group-sm"><button class="btn btn-dark" data-jrun="${j.id}" title="Back up now"><i class="bi bi-play-fill"></i></button><button class="btn btn-outline-secondary dropdown-toggle" data-bs-toggle="dropdown"></button><ul class="dropdown-menu dropdown-menu-end">
          <li><a class="dropdown-item" data-pcedit="${m.id}">Folders and sign-in…</a></li><li><a class="dropdown-item" data-jedit="${j.id}">Schedule and keep rule…</a></li>
          ${m.method === "client" ? `<li><a class="dropdown-item" data-pctoken="${m.id}">How to install (makes a new token)…</a></li>` : ""}<li><a class="dropdown-item" href="/vault/restore/?job=${j.id}">Snapshots</a></li>
          <li><a class="dropdown-item text-danger" data-pcdel="${m.id}">Remove</a></li></ul></div>` : ""}</div>`; }).join("") ||
      empty("bi-pc-display", "Back up the office's computers, servers and NAS here.<br><small>Three ways: the small backup client on the computer (Windows, Mac, Linux) · the box reads a shared folder · the box reads a server over SSH (and can run a database dump first).</small>")}</div>`;
    bindJobs(root(), computers);
    const nb = $("#newPc"); if (nb) nb.onclick = () => (ds.filter((d) => !d.mirror_of).length ? editPc(null, ds) : K.toast("Add a destination first.", "error"));
    K.$$("[data-pcedit]").forEach((b) => (b.onclick = () => editPc(ms.find((m) => String(m.id) === b.dataset.pcedit), ds)));
    K.$$("[data-pctoken]").forEach((b) => (b.onclick = async () => { if (await K.confirm("Make a new token?", "The computer must be set up again with the new token.")) { const r = await A.post(`machines/${b.dataset.pctoken}/`, { action: "token" }); howTo(r.token); } }));
    K.$$("[data-pcdel]").forEach((b) => (b.onclick = async () => { if (await K.confirm("Remove this computer?", "Its snapshots stay until you delete them.", "Remove", true)) { await A.del(`machines/${b.dataset.pcdel}/`).catch(K.fail); computers(); } }));
    if (ms.some((m) => m.job && m.job.running)) again(computers, 3000);
  }
  function howTo(token) {
    const box = location.origin, api = box + "/api/v1/vault/client/";
    const cmd = `curl.exe -fsSLo "%TEMP%\\ehs-setup.bat" ${api}setup.bat && "%TEMP%\\ehs-setup.bat" ${box} ${token}`;
    const ps = `curl.exe -fsSLo "$env:TEMP\\ehs-setup.bat" ${api}setup.bat; & "$env:TEMP\\ehs-setup.bat" ${box} ${token}`;
    const sh = `curl -fsSL ${api}setup.sh | sh -s -- ${box} ${token}`;
    const line = (id, text) => `<div class="d-flex gap-2 align-items-start mb-2"><div class="vk-code grow" id="${id}">${esc(text)}</div><button class="btn btn-sm btn-outline-secondary" data-copy="${id}" title="Copy"><i class="bi bi-clipboard"></i></button></div>`;
    K.modal({ title: "Install the backup client on the computer", size: "lg", ok: "", cancel: "Done", body: `
      <p class="small">The setup installs Python on the computer when it is missing, puts the client in place, connects it to this box, schedules it and starts the first backup. The token below is shown <b>once</b>.</p>
      <ul class="nav nav-tabs mb-3"><li class="nav-item"><a class="nav-link active" data-os="win" href="#">Windows</a></li><li class="nav-item"><a class="nav-link" data-os="unix" href="#">Mac &amp; Linux</a></li><li class="nav-item"><a class="nav-link" data-os="hand" href="#">By hand</a></li></ul>
      <div data-pane="win"><p class="mb-2"><b>Easiest:</b> download the installer onto that computer and double-click it.</p>
        <button class="btn btn-dark btn-sm mb-3" id="winDl"><i class="bi bi-download me-1"></i>Download the installer (ehs-backup-setup.bat)</button>
        <p class="small text-muted">If Windows says “Windows protected your PC”, press <i>More info › Run anyway</i>. The installer holds this computer's token and deletes itself when it has finished.</p>
        <p class="mb-1"><b>Or</b> paste one line into <b>Command Prompt</b>:</p>${line("lnCmd", cmd)}
        <p class="mb-1">…or into <b>PowerShell / Windows Terminal</b>:</p>${line("lnPs", ps)}</div>
      <div data-pane="unix" style="display:none"><p class="mb-1">In a terminal on that computer:</p>${line("lnSh", sh)}
        <p class="small text-muted mb-0">It may ask for the computer's password to install Python. On a Mac, give <i>cron</i> Full Disk Access afterwards (System Settings › Privacy &amp; Security) so it may read Documents and Desktop.</p></div>
      <div data-pane="hand" style="display:none"><ol class="small"><li>Install Python 3.8 or newer (Windows: python.org — tick <i>Add python.exe to PATH</i>).</li><li>Download <a href="${api}ehs-backup.py" download>ehs-backup.py</a> into a folder it can stay in.</li><li>Then, in that folder (on Windows use <code>py</code> if <code>python</code> is not found):</li></ol>
        ${line("lnHand", `python ehs-backup.py setup ${box} ${token}\npython ehs-backup.py install\npython ehs-backup.py run --force`)}</div>
      <p class="small text-muted mt-2 mb-0">The computer then checks every 15 minutes whether a backup is due. Files that are open and locked (Outlook, a running database) are skipped and listed.</p>`,
      onShow: (el) => {
        K.$$("[data-os]", el).forEach((t) => (t.onclick = (e) => { e.preventDefault(); K.$$("[data-os]", el).forEach((x) => x.classList.toggle("active", x === t)); K.$$("[data-pane]", el).forEach((p) => (p.style.display = p.dataset.pane === t.dataset.os ? "" : "none")); }));
        K.$$("[data-copy]", el).forEach((b) => (b.onclick = () => K.copy($("#" + b.dataset.copy, el).textContent)));
        $("#winDl", el).onclick = async () => {
          try {
            const r = await fetch(api + "setup.bat", { credentials: "same-origin" });
            if (!r.ok) throw new Error("The box could not give the installer.");
            const text = (await r.text()).replace("__TOKEN__", token);
            const a = document.createElement("a");
            a.href = URL.createObjectURL(new Blob([text], { type: "application/octet-stream" }));
            a.download = "ehs-backup-setup.bat"; document.body.appendChild(a); a.click(); a.remove();
            setTimeout(() => URL.revokeObjectURL(a.href), 10000);
          } catch (e) { K.fail(e); }
        };
      } });
  }
  function editPc(m, ds) {
    const c = m ? m.config : {}, method = m ? m.method : "client";
    K.modal({ title: m ? esc(m.name) : "Add a computer or server", size: "lg", ok: m ? "Save" : "Add", body: `
      ${m ? "" : `<div class="row g-3"><div class="col-md-5">${K.field("Name", "name", "", 'placeholder="Reception PC"')}</div>
      <div class="col-md-4"><label class="form-label small fw-semibold mb-1">How</label><select class="form-select" name="method"><option value="client">Backup client on it</option><option value="smb">The box reads its shared folder</option><option value="ssh">The box reads it over SSH</option></select></div>
      <div class="col-md-3"><label class="form-label small fw-semibold mb-1">Keep it on</label><select class="form-select" name="destination">${ds.filter((d) => !d.mirror_of).map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select></div></div>`}
      <div data-k="smb">${K.field("Shared folder", "share", c.share || "", 'placeholder="//reception-pc/Users"')}<div class="row g-2"><div class="col">${K.field("User", "user_smb", c.user || "")}</div><div class="col">${K.field("Password", "pw_smb", "", 'type="password" autocomplete="new-password"')}</div><div class="col">${K.field("Domain", "domain", c.domain || "")}</div></div></div>
      <div data-k="ssh"><div class="row g-2"><div class="col-6">${K.field("Address", "host", c.host || "")}</div><div class="col-2">${K.field("Port", "port", c.port || 22)}</div><div class="col-4">${K.field("User", "user_ssh", c.user || "")}</div></div>${K.field("Password", "pw_ssh", "", 'type="password" autocomplete="new-password"')}
        <label class="form-label small fw-semibold mb-1">Commands whose output is kept as a file (name = command), one per line</label><textarea class="form-control font-monospace" name="commands" rows="2" placeholder="shop.sql = mysqldump --single-transaction shop">${esc((c.commands || []).map((x) => `${x.name} = ${x.cmd}`).join("\n"))}</textarea></div>
      <div class="mt-2"><label class="form-label small fw-semibold mb-1">Folders to back up, one per line</label><textarea class="form-control font-monospace" name="paths" rows="3" placeholder="C:\\Users\\Awa\\Documents&#10;/home/awa&#10;(shared folder: sub-folders, or empty for all of it)">${esc((c.paths || []).join("\n"))}</textarea></div>
      <div class="mt-2"><label class="form-label small fw-semibold mb-1">Skip</label><textarea class="form-control font-monospace" name="excludes" rows="2" placeholder="*.iso&#10;Downloads">${esc((c.excludes || []).join("\n"))}</textarea></div>`,
      onShow: (el) => { const sel = el.querySelector("[name=method]"); const f = () => K.$$("[data-k]", el).forEach((x) => (x.style.display = x.dataset.k === (sel ? sel.value : method) ? "" : "none")); if (sel) sel.onchange = f; f(); },
      onOk: async (el) => {
        const how = m ? method : K.val(el, "method"), lines = (n) => el.querySelector(`[name=${n}]`).value.split("\n").map((x) => x.trim()).filter(Boolean);
        const cfg = { paths: lines("paths"), excludes: lines("excludes") }; let password = "";
        if (how === "smb") { Object.assign(cfg, { share: K.val(el, "share"), user: K.val(el, "user_smb"), domain: K.val(el, "domain") }); password = K.val(el, "pw_smb"); }
        if (how === "ssh") { Object.assign(cfg, { host: K.val(el, "host"), port: +K.val(el, "port") || 22, user: K.val(el, "user_ssh"), commands: lines("commands").map((l) => { const i = l.indexOf("="); return { name: l.slice(0, i).trim(), cmd: l.slice(i + 1).trim() }; }).filter((x) => x.name && x.cmd) }); password = K.val(el, "pw_ssh"); }
        if (m) await A.post(`machines/${m.id}/`, { config: cfg, password });
        else { const r = await A.post("machines/", { name: K.val(el, "name"), method: how, destination: K.val(el, "destination"), config: cfg, password }); if (r.token) howTo(r.token); }
        computers();
      } });
  }

  // ------------------------------------------------------------------ partner boxes
  async function partner() {
    const { partners: ps, url } = await A.get("partners/");
    $("#vkActions").innerHTML = admin ? `<button class="btn btn-dark btn-sm" id="newP"><i class="bi bi-plus-lg me-1"></i>Keep backups for another box</button>` : "";
    root().innerHTML = `<div class="vk-card mb-3"><h3><i class="bi bi-building-lock"></i>Boxes that keep their backups here</h3>${ps.map((p) => `<div class="vk-row"><span class="vk-ico"><i class="bi bi-hdd-rack"></i></span>
      <div class="grow"><div class="t">${esc(p.name)} ${p.enabled ? "" : K.pill("", "paused")}</div><small>${K.size(p.used)} of ${p.quota_gb} GB · nothing can be deleted for ${p.immutable_days} days · ${p.last_seen ? "last contact " + K.ago(p.last_seen) + " from " + esc(p.last_ip) : "never connected"}</small>
      <div class="vk-bar mt-1"><i style="width:${Math.min(100, p.used / (p.quota_gb * 1e7)).toFixed(0)}%"></i></div></div>
      <div class="dropdown"><button class="btn btn-sm btn-outline-secondary dropdown-toggle" data-bs-toggle="dropdown">Actions</button><ul class="dropdown-menu dropdown-menu-end">
        <li><a class="dropdown-item" data-pcode="${p.id}">Show the pairing code</a></li><li><a class="dropdown-item" data-ptog="${p.id}|${p.enabled ? 0 : 1}">${p.enabled ? "Pause" : "Resume"}</a></li>
        <li><a class="dropdown-item text-danger" data-pdel="${p.id}">Remove and erase its backups</a></li></ul></div></div>`).join("") || empty("bi-building-lock", "No partner yet.")}</div>
      <div class="vk-card"><h3><i class="bi bi-arrow-left-right"></i>How two boxes protect each other</h3><ol class="mb-0 small">
        <li><b>On the box that will keep the backups</b> (another branch, your home, a friend's office): press <i>Keep backups for another box</i> and copy the pairing code.</li>
        <li><b>On the box to protect</b>: Destinations › Add › <i>Partner EasyHotSpot box</i>, paste the code — or add it as a <i>second copy</i> of a local destination, so restores stay fast and the partner is the off-site copy.</li>
        <li>Do the same the other way round, and each box is the other's disaster-recovery site.</li></ol>
        <p class="small text-muted mt-2 mb-0">The partner only ever receives sealed packs: it cannot read them, and for the lock period it refuses to delete or replace them — even if the other side's administrator password is stolen. The boxes must reach each other (same network, a VPN / the WireGuard tunnel, or a forwarded port); this box's address in new codes: <code>${esc(url)}</code>.</p></div>`;
    const nb = $("#newP"); if (nb) nb.onclick = () => K.modal({ title: "Keep backups for another box", ok: "Make the pairing code", body: `${K.field("Name of the other box / site", "name", "", 'placeholder="Branch Serrekunda"')}
      <div class="row g-2"><div class="col">${K.field("Room for it (GB)", "quota_gb", "200", 'type="number" min="1"')}</div><div class="col">${K.field("Lock deletes for (days)", "immutable_days", "14", 'type="number" min="0"')}</div></div>
      ${K.field("This box's address as the other box reaches it", "url", url)}`,
      onOk: async (el) => { const r = await A.post("partners/", { name: K.val(el, "name"), quota_gb: +K.val(el, "quota_gb"), immutable_days: +K.val(el, "immutable_days"), url: K.val(el, "url") }); code(r.code); partner(); } });
    const code = (c) => K.modal({ title: "Pairing code", ok: "Copy", cancel: "Close", body: `<p class="small">Paste it on the other box: Backup › Destinations › Add › Partner EasyHotSpot box. Treat it like a password.</p><div class="vk-code">${esc(c)}</div>`, onOk: () => { K.copy(c); return false; } });
    K.$$("[data-pcode]").forEach((b) => (b.onclick = async () => code((await A.post(`partners/${b.dataset.pcode}/`, { action: "code" })).code)));
    K.$$("[data-ptog]").forEach((b) => (b.onclick = async () => { const [id, on] = b.dataset.ptog.split("|"); await A.post(`partners/${id}/`, { enabled: on === "1" }); partner(); }));
    K.$$("[data-pdel]").forEach((b) => (b.onclick = async () => { if (await K.confirm("Remove this partner?", "Everything it stored here is erased. This cannot be undone.", "Erase", true)) { await A.del(`partners/${b.dataset.pdel}/`, { erase: true }); partner(); } }));
  }

  // ------------------------------------------------------------------ settings
  async function settings() {
    const { settings: s } = await A.get("settings/");
    const sw = (k, label, hint) => `<div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" name="${k}" id="s-${k}" ${s[k] ? "checked" : ""}><label class="form-check-label" for="s-${k}">${label}<div class="form-text mt-0">${hint}</div></label></div>`;
    root().innerHTML = `<div class="vk-card" style="max-width:760px">
      ${sw("host_enabled", "Accept backups from the office's computers and from partner boxes", "Off: this box only backs itself up.")}
      ${sw("drill_weekly", "Try a real restore every Sunday", "A handful of files from the newest snapshot of every job is restored to a scratch folder and compared.")}
      ${sw("before_update", "Back up the box's state before an update", "")}
      <div class="row g-3"><div class="col-md-4">${K.field("Read back each night (% of every repository)", "check_pct", s.check_pct, 'type="number" min="0" max="100"')}</div>
      <div class="col-md-4">${K.field("Alert when a job has no good backup for (hours)", "alert_hours", s.alert_hours, 'type="number" min="1"')}</div>
      <div class="col-md-4">${K.field("Upload limit to remote destinations (kbit/s, 0 = none)", "upload_kbps", s.upload_kbps, 'type="number" min="0"')}</div></div>
      ${K.field("Folder where partner boxes' backups are kept (empty: the box's data disk)", "host_path", s.host_path, 'placeholder="/mnt/vault-big/partners"')}
      ${admin ? `<button class="btn btn-dark mt-2" id="save">Save</button>` : ""}</div>`;
    const b = $("#save"); if (b) b.onclick = async () => { const el = root(); try { await A.post("settings/", { host_enabled: K.val(el, "host_enabled"), drill_weekly: K.val(el, "drill_weekly"), before_update: K.val(el, "before_update"), check_pct: K.val(el, "check_pct"), alert_hours: K.val(el, "alert_hours"), upload_kbps: K.val(el, "upload_kbps"), host_path: K.val(el, "host_path") }); K.toast("Saved."); } catch (e) { K.fail(e); } };
  }
})();
