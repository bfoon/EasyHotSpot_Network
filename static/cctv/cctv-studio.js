/* CCTV › Evidence studio — cases, exhibits and the editor: choose the moment on the recordings, zoom in, enhance,
   blur / pixelate / black out faces and plates (they can follow someone with keyframes), highlight and annotate,
   burn in date, time and case number; then the box makes the exhibit from the untouched originals, checks their
   hash chain, hashes the result, and keeps a chain of custody.  Report (PDF) and package (ZIP) in one click. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const ST = { open: "bg-success", hold: "bg-warning text-dark", closed: "bg-secondary" };
  const XST = { queued: ["bi-hourglass", "Waiting"], rendering: ["bi-gear-wide-connected", "Making it"], ready: ["bi-check-circle-fill text-success", "Ready"], failed: ["bi-x-circle-fill text-danger", "Failed"] };

  C.studio = async function (root, arg) {
    const qs = new URLSearchParams(location.search);
    const me = await C.me();
    if (arg) return caseView(root, arg, me);
    let cases = [];
    try { cases = (await C.get("cases")).cases; } catch (e) { return C.fail(e); }
    root.innerHTML = `<div class="d-flex gap-2 mb-3 flex-wrap">${me.can_act ? `<button class="btn btn-primary" id="new"><i class="bi bi-folder-plus"></i> New case</button>` : ""}
        <select class="form-select w-auto" id="fs"><option value="">All cases</option><option value="open">Open</option><option value="hold">On legal hold</option><option value="closed">Closed</option></select></div>
      <div class="ehs-card"><table class="table ehs-table mb-0"><thead><tr><th>Case</th><th>Title</th><th>Incident</th><th>Exhibits</th><th>Status</th><th>Opened</th></tr></thead><tbody id="rows"></tbody></table></div>
      <p class="small text-muted mt-3"><i class="bi bi-shield-check"></i> Exhibits are made from copies; the original recordings are never changed. Every recording is hash-chained when it is written,
        every exhibit gets its own SHA-256, and every look at a case is written in its chain of custody. Recordings used by an open case are kept until the case is closed.</p>`;
    const draw = (f) => {
      const list = cases.filter((c) => !f || c.status === f);
      $("#rows", root).innerHTML = list.map((c) => `<tr role="button" data-id="${c.id}"><td class="mono fw-bold">${esc(c.number)}</td><td>${esc(c.title)}</td>
        <td>${c.incident_at ? C.when(c.incident_at) : "—"}</td><td>${c.exhibits}</td><td><span class="badge ${ST[c.status]}">${esc(c.status_label)}</span></td><td>${C.when(c.created)}</td></tr>`).join("")
        || `<tr><td colspan="6"><div class="ehs-empty"><i class="bi bi-film"></i>No case yet. Find the moment in Playback or Events, then “To evidence”.</div></td></tr>`;
      $$("[data-id]", root).forEach((tr) => (tr.onclick = () => (location.href = `/cctv/studio/${tr.dataset.id}/`)));
    };
    draw();
    $("#fs", root).onchange = (e) => draw(e.target.value);
    const nb = $("#new", root);
    if (nb) nb.onclick = () => newCase().then((c) => c && (location.href = `/cctv/studio/${c.id}/`));
    if (qs.get("camera") && me.can_act) {             // arrived from Playback / Events: choose the case, then the editor
      const open = cases.filter((c) => c.status === "open");
      const d = C.modal({ title: "Make evidence of this moment", ok: "Continue", body: `<p class="small text-muted">${esc(C.when(+qs.get("start")))} → ${esc(C.time(+qs.get("end")))}</p>
          <label class="form-label">Case</label><select class="form-select mb-2" name="case"><option value="">A new case…</option>${open.map((c) => `<option value="${c.id}">${esc(c.number)} — ${esc(c.title)}</option>`).join("")}</select>
          <div id="nc"><label class="form-label">Title of the new case</label><input class="form-control" name="title" placeholder="e.g. Break-in at the back door"></div>`,
        onOk: async (el) => {
          let id = C.val(el, "case");
          if (!id) id = (await C.post("cases", { title: C.val(el, "title") || "New case", incident_at: new Date(+qs.get("start")).toISOString() })).case.id;
          location.href = `/cctv/studio/${id}/?camera=${qs.get("camera")}&start=${qs.get("start")}&end=${qs.get("end")}`;
        } });
      $("[name=case]", d.el).onchange = (e) => $("#nc", d.el).classList.toggle("d-none", !!e.target.value);
    }
  };

  function newCase() {
    return new Promise((res) => {
      let done = false;
      const d = C.modal({ title: "New case", ok: "Open the case", body: `<label class="form-label">Title</label><input class="form-control mb-2" name="title" placeholder="e.g. Car damaged in the car park">
        <div class="row g-2"><div class="col-6"><label class="form-label">When it happened</label><input type="datetime-local" class="form-control" name="incident_at"></div>
        <div class="col-6"><label class="form-label">Where</label><input class="form-control" name="location"></div>
        <div class="col-6"><label class="form-label">Police / insurance reference</label><input class="form-control" name="reference"></div>
        <div class="col-6"><label class="form-label">Asked for by</label><input class="form-control" name="requested_by"></div></div>
        <label class="form-label mt-2">What happened</label><textarea class="form-control" name="description" rows="3"></textarea>`,
        onOk: async (el) => { const b = {}; ["title", "location", "reference", "requested_by", "description"].forEach((k) => (b[k] = C.val(el, k)));
          const t = C.val(el, "incident_at"); if (t) b.incident_at = new Date(t).toISOString();
          done = true; res((await C.post("cases", b)).case); } });
      d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(null); });
    });
  }

  async function caseView(root, id, me) {
    const qs = new URLSearchParams(location.search);
    let c, cams = [], poll = null;
    try { [c, cams] = await Promise.all([C.get(`cases/${id}`).then((r) => r.case), C.get("cameras").then((r) => r.cameras)]); } catch (e) { return C.fail(e); }
    const draw = () => {
      root.innerHTML = `<div class="d-flex align-items-start gap-3 mb-3 flex-wrap"><div><div class="mono text-muted small">${esc(c.number)}</div><h4 class="fw-bold mb-1">${esc(c.title)}</h4>
          <div class="small text-muted">${c.incident_at ? "Happened " + C.when(c.incident_at) + " · " : ""}${esc(c.location || "")} ${c.reference ? "· ref. " + esc(c.reference) : ""}</div></div>
          <div class="ms-auto d-flex gap-2 flex-wrap">${me.can_act ? `<select class="form-select form-select-sm w-auto" id="status">${[["open", "Open"], ["hold", "On legal hold"], ["closed", "Closed"]].map(([k, l]) => `<option value="${k}" ${c.status === k ? "selected" : ""}>${l}</option>`).join("")}</select>
            <button class="btn btn-sm btn-light" id="edit"><i class="bi bi-pencil"></i> Details</button>
            <button class="btn btn-sm btn-primary" id="addEx" ${c.status === "closed" ? "disabled" : ""}><i class="bi bi-plus-lg"></i> New exhibit</button>` : ""}
            <a class="btn btn-sm btn-light" href="${C.API}cases/${c.id}/report.pdf?inline=1" target="_blank"><i class="bi bi-file-earmark-pdf"></i> Report</a>
            <div class="btn-group"><a class="btn btn-sm btn-dark" href="${C.API}cases/${c.id}/package.zip"><i class="bi bi-file-zip"></i> Package</a>
              <a class="btn btn-sm btn-dark" href="${C.API}cases/${c.id}/package.zip?originals=1" title="With the original recordings too (larger)"><i class="bi bi-plus"></i> originals</a></div></div></div>
        ${c.description ? `<div class="ehs-card mb-3"><div class="bd small">${esc(c.description).replace(/\n/g, "<br>")}</div></div>` : ""}
        <div class="row g-3"><div class="col-xl-8"><div class="ehs-card"><div class="hd"><i class="bi bi-collection-play"></i> Exhibits</div>
          ${c.exhibit_list.map((x) => `<div class="cc-camrow" data-x="${x.id}"><div class="th" style="background-image:url('${C.API}thumb?camera=${x.camera}&t=${encodeURIComponent(x.start)}&w=320')"></div>
            <div><b>${x.no}. ${esc(x.title)}</b> <span class="badge text-bg-light">${esc(x.kind)}</span><br><span class="small text-muted">${esc(x.camera_name)} · ${C.when(x.start)}${x.kind !== "snapshot" ? " → " + C.time(x.end) + ` (${C.dur((new Date(x.end) - new Date(x.start)) / 1000)})` : ""}</span>
              <div class="small"><i class="bi ${XST[x.status][0]}"></i> ${XST[x.status][1]}${x.status === "rendering" ? ` ${x.progress}%` : ""}${x.error ? ` — <span class="text-danger">${esc(x.error)}</span>` : ""}
              ${x.status === "ready" ? ` · ${C.size(x.size)} · originals ${x.integrity.ok ? '<span class="cc-ok"><i class="bi bi-shield-check"></i> verified</span>' : `<span class="cc-bad"><i class="bi bi-shield-exclamation"></i> ${(x.integrity.problems || []).length} problem(s)</span>`} (${x.sources} file${x.sources === 1 ? "" : "s"})` : ""}</div>
              ${x.sha256 ? `<div class="cc-hash">SHA-256 ${x.sha256}</div>` : ""}</div>
            <div class="d-flex flex-column gap-1">${x.file ? `<a class="btn btn-sm btn-light" href="${x.file}?inline=1" target="_blank"><i class="bi bi-eye"></i> View</a><a class="btn btn-sm btn-light" href="${x.file}"><i class="bi bi-download"></i></a>` : ""}
              ${me.can_act && c.status !== "closed" ? `<button class="btn btn-sm btn-light" data-a="redo" data-id="${x.id}" title="Change the edits and make it again"><i class="bi bi-sliders"></i></button>
              ${c.status === "open" ? `<button class="btn btn-sm btn-outline-danger" data-a="del" data-id="${x.id}"><i class="bi bi-trash"></i></button>` : ""}` : ""}</div></div>`).join("")
          || `<div class="ehs-empty"><i class="bi bi-film"></i>No exhibit yet. Add one: choose a camera and a moment, then edit and make it.</div>`}</div></div>
        <div class="col-xl-4"><div class="ehs-card"><div class="hd"><i class="bi bi-link-45deg"></i> Chain of custody
          <span class="ms-auto small ${c.custody_ok.ok ? "cc-ok" : "cc-bad"}">${c.custody_ok.ok ? '<i class="bi bi-shield-check"></i> unbroken' : '<i class="bi bi-shield-exclamation"></i> altered'}</span></div>
          <div class="bd small" style="max-height:520px;overflow:auto">${c.custody.map((l) => `<div class="border-bottom py-1"><b>${esc(l.action)}</b> · ${esc(l.who)}<br>
            <span class="text-muted">${C.when(l.at)}</span>${l.detail ? `<div class="text-muted" style="word-break:break-all">${esc(l.detail)}</div>` : ""}<div class="cc-hash">${l.hash.slice(0, 24)}…</div></div>`).join("")}</div></div></div></div>`;
      const s = $("#status", root);
      if (s) s.onchange = async () => { if (s.value === "closed" && !(await C.confirm("Close the case?", "Recordings kept only for this case go back to normal retention (they may be overwritten).", "Close it"))) { s.value = c.status; return; }
        try { c = (await C.post(`cases/${c.id}`, { status: s.value })).case; draw(); } catch (e) { C.fail(e); } };
      const ed = $("#edit", root);
      if (ed) ed.onclick = () => C.modal({ title: "Case details", ok: "Save", body: `<label class="form-label">Title</label><input class="form-control mb-2" name="title" value="${esc(c.title)}">
          <div class="row g-2"><div class="col-6"><label class="form-label">When it happened</label><input type="datetime-local" class="form-control" name="incident_at" value="${c.incident_at ? C.localInput(c.incident_at) : ""}"></div>
          <div class="col-6"><label class="form-label">Where</label><input class="form-control" name="location" value="${esc(c.location)}"></div>
          <div class="col-6"><label class="form-label">Reference</label><input class="form-control" name="reference" value="${esc(c.reference)}"></div>
          <div class="col-6"><label class="form-label">Asked for by</label><input class="form-control" name="requested_by" value="${esc(c.requested_by)}"></div></div>
          <label class="form-label mt-2">What happened</label><textarea class="form-control" name="description" rows="4">${esc(c.description)}</textarea>`,
        onOk: async (el) => { const b = {}; ["title", "location", "reference", "requested_by", "description"].forEach((k) => (b[k] = C.val(el, k)));
          const t = C.val(el, "incident_at"); b.incident_at = t ? new Date(t).toISOString() : null; c = (await C.post(`cases/${c.id}`, b)).case; draw(); } });
      const add = $("#addEx", root);
      if (add) add.onclick = () => editor(c, cams, {}, refresh);
      $$("[data-a]", root).forEach((b) => (b.onclick = async () => {
        const x = c.exhibit_list.find((e) => e.id === b.dataset.id);
        if (b.dataset.a === "del") { if (await C.confirm("Remove this exhibit?", "The removal is written in the chain of custody.", "Remove", true)) { await C.del(`exhibits/${x.id}`).catch(C.fail); refresh(); } }
        else editor(c, cams, { exhibit: x }, refresh);
      }));
      clearTimeout(poll);
      if (c.exhibit_list.some((x) => ["queued", "rendering"].includes(x.status))) poll = setTimeout(refresh, 3000);
    };
    async function refresh() { try { c = (await C.get(`cases/${id}?log=0`)).case; draw(); } catch (e) { C.fail(e); } }
    draw();
    if (qs.get("camera") && me.can_act && c.status !== "closed") {
      history.replaceState(null, "", location.pathname);
      editor(c, cams, { camera: qs.get("camera"), start: +qs.get("start"), end: +qs.get("end") }, refresh);
    }
  }

  // ------------------------------------------------------------------ the editor
  function editor(c, cams, init, done) {
    const ex = init.exhibit;
    const st = {
      kind: ex ? ex.kind : "clip", camera: ex ? ex.camera : init.camera || (cams[0] || {}).id,
      start: ex ? new Date(ex.start).getTime() : init.start || Date.now() - 120000, end: ex ? new Date(ex.end).getTime() : init.end || Date.now() - 60000,
      title: ex ? ex.title : "", notes: ex ? ex.notes : "",
      edits: Object.assign({ zoom: null, enhance: {}, redact: [], notes: [], stamp: true, watermark: true, audio: true }, ex ? JSON.parse(JSON.stringify(ex.edits || {})) : {}),
    };
    let T = st.start, tool = "select", sel = null, rec = null, loading = false, segs = [];
    const d = C.modal({ title: ex ? `Exhibit ${ex.no} — change and make again` : `New exhibit for ${esc(c.number)}`, size: "xl", ok: ex ? "Make it again" : "Make the exhibit", cancel: "Cancel",
      body: `<div class="cc-studio"><div>
          <div class="cc-stage" id="stage"><video playsinline muted></video><canvas></canvas></div>
          <div class="cc-controls" style="border-radius:0 0 12px 12px"><button class="btn" data-t="-10"><i class="bi bi-arrow-counterclockwise"></i></button>
            <button class="btn" data-t="-0.083"><i class="bi bi-chevron-bar-left"></i></button><button class="btn fs-5" id="pp"><i class="bi bi-play-fill"></i></button>
            <button class="btn" data-t="0.083"><i class="bi bi-chevron-bar-right"></i></button><button class="btn" data-t="10"><i class="bi bi-arrow-clockwise"></i></button>
            <span class="clock" id="clk"></span><span class="ms-auto d-flex gap-1"><button class="btn" id="setIn"><i class="bi bi-box-arrow-in-right"></i> Start here</button>
            <button class="btn" id="setOut"><i class="bi bi-box-arrow-left"></i> End here</button></span></div>
          <div class="cc-range" id="range"></div>
          <div class="d-flex justify-content-between small text-muted mt-1"><span id="rs"></span><span id="rlen" class="fw-bold"></span><span id="re"></span></div>
          <div class="cc-tools" id="tools">
            <button class="btn btn-sm btn-light on" data-tool="select"><i class="bi bi-cursor"></i> Select</button>
            <button class="btn btn-sm btn-light" data-tool="blur"><i class="bi bi-droplet-half"></i> Blur</button>
            <button class="btn btn-sm btn-light" data-tool="pixelate"><i class="bi bi-grid-3x3"></i> Pixelate</button>
            <button class="btn btn-sm btn-light" data-tool="black"><i class="bi bi-square-fill"></i> Black out</button>
            <button class="btn btn-sm btn-light" data-tool="note"><i class="bi bi-chat-square-text"></i> Highlight + note</button>
            <button class="btn btn-sm btn-light" data-tool="zoom"><i class="bi bi-zoom-in"></i> Zoom area</button>
            <button class="btn btn-sm btn-light" id="follow" title="Move the selected box at another moment: it follows the person between the two moments"><i class="bi bi-bezier2"></i> Keyframe here</button>
            <button class="btn btn-sm btn-light ms-auto" id="pz"><i class="bi bi-aspect-ratio"></i> Preview zoom</button></div>
          <p class="small text-muted mb-0">Draw on the picture with a tool. Areas and notes show from the moment they are drawn to the end; change their times in the list.</p></div>
        <div><label class="form-label">Kind</label><div class="btn-group w-100 mb-2" id="kind">${[["clip", "Video clip"], ["snapshot", "Still picture"], ["original", "Original files"]].map(([k, l]) => `<button class="btn btn-sm btn-light" data-k="${k}">${l}</button>`).join("")}</div>
          <label class="form-label">Camera</label><select class="form-select form-select-sm mb-2" id="cam">${cams.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("")}</select>
          <label class="form-label">Title</label><input class="form-control form-control-sm mb-2" id="ttl" value="${esc(st.title)}" placeholder="e.g. Man in red top at the back door">
          <div class="fw-bold small mt-2 mb-1">Enhance</div>
          ${[["brightness", "Brightness", -0.5, 0.5, 0.02, 0], ["contrast", "Contrast", 0.5, 2.5, 0.05, 1], ["saturation", "Colour", 0, 2.5, 0.05, 1], ["gamma", "Shadows", 0.4, 2.5, 0.05, 1], ["sharpen", "Sharpen", 0, 2, 0.1, 0]].map(([k, l, a, b, s, v]) =>
            `<div class="d-flex align-items-center gap-2 small"><span style="width:80px">${l}</span><input type="range" class="form-range" min="${a}" max="${b}" step="${s}" data-en="${k}" value="${st.edits.enhance[k] ?? v}"></div>`).join("")}
          <label class="form-check small"><input class="form-check-input" type="checkbox" data-en="denoise" ${st.edits.enhance.denoise ? "checked" : ""}> Reduce noise (night pictures)</label>
          <label class="form-check small"><input class="form-check-input" type="checkbox" data-en="gray" ${st.edits.enhance.gray ? "checked" : ""}> Black and white</label>
          <div class="fw-bold small mt-2 mb-1">Burned in</div>
          <label class="form-check small"><input class="form-check-input" type="checkbox" data-o="stamp" ${st.edits.stamp ? "checked" : ""}> Date and time</label>
          <label class="form-check small"><input class="form-check-input" type="checkbox" data-o="watermark" ${st.edits.watermark ? "checked" : ""}> Case number and camera</label>
          <label class="form-check small"><input class="form-check-input" type="checkbox" data-o="audio" ${st.edits.audio ? "checked" : ""}> Keep the sound</label>
          <div class="fw-bold small mt-2 mb-1">Areas and notes</div><div id="layers"></div>
          <label class="form-label mt-2">Notes for the report</label><textarea class="form-control form-control-sm" id="nts" rows="3">${esc(st.notes)}</textarea></div></div>`,
      onOk: async () => {
        st.title = $("#ttl", d.el).value; st.notes = $("#nts", d.el).value;
        if (st.kind === "snapshot") st.start = st.end = T;
        if (st.kind !== "snapshot" && st.end - st.start < 1000) throw new Error("Choose a longer part (Start here / End here)");
        if (ex) await C.post(`exhibits/${ex.id}`, { action: "render", edits: st.edits });
        else await C.post(`cases/${c.id}/exhibits`, { kind: st.kind, camera: st.camera, start: new Date(st.start).toISOString(), end: new Date(st.end).toISOString(), title: st.title, notes: st.notes, edits: st.edits });
        C.toast("The box is making the exhibit"); done();
      }, onHide: () => { v.pause(); v.removeAttribute("src"); } });
    const v = $("video", d.el), cv = $("canvas", d.el), g = cv.getContext("2d"), stage = $("#stage", d.el);
    $("#cam", d.el).value = st.camera;
    if (ex) { $("#cam", d.el).disabled = true; $$("#kind button", d.el).forEach((b) => (b.disabled = true)); }
    const rel = () => (T - st.start) / 1000;
    function vrect() {
      const sw = stage.clientWidth, sh = stage.clientHeight, vw = v.videoWidth || 16, vh = v.videoHeight || 9, s = Math.min(sw / vw, sh / vh);
      return { x: (sw - vw * s) / 2, y: (sh - vh * s) / 2, w: vw * s, h: vh * s };
    }
    function preview() {
      const e = st.edits.enhance;
      v.style.filter = `brightness(${1 + (+e.brightness || 0) * 1.6}) contrast(${e.contrast ?? 1}) saturate(${e.gray ? 0 : e.saturation ?? 1})`;
      const z = st.edits.zoom;
      if (z && pz) { const s = 1 / z.w; v.style.transformOrigin = "0 0"; const r = vrect(); v.style.transform = `translate(${-(r.x + z.x * r.w) * s + r.x}px, ${-(r.y + z.y * r.h) * s + r.y}px) scale(${s})`; }
      else v.style.transform = "";
      paint();
    }
    function boxAt(b, t) {
      const keys = (b.keys || []).slice().sort((a, x) => a.t - x.t);
      if (keys.length < 2) return b;
      if (t <= keys[0].t) return keys[0]; if (t >= keys[keys.length - 1].t) return keys[keys.length - 1];
      for (let i = 0; i < keys.length - 1; i++) if (t >= keys[i].t && t <= keys[i + 1].t) {
        const f = (t - keys[i].t) / (keys[i + 1].t - keys[i].t); const o = {};
        ["x", "y", "w", "h"].forEach((k) => (o[k] = keys[i][k] + (keys[i + 1][k] - keys[i][k]) * f)); return o;
      }
      return b;
    }
    function paint() {
      cv.width = stage.clientWidth; cv.height = stage.clientHeight; g.clearRect(0, 0, cv.width, cv.height);
      const r = vrect(), t = rel();
      const R = (b) => [r.x + b.x * r.w, r.y + b.y * r.h, b.w * r.w, b.h * r.h];
      st.edits.redact.forEach((b, i) => {
        if (t < (b.from || 0) || t > (b.to ?? 1e9)) return;
        const [x, y, w, h] = R(boxAt(b, t));
        g.fillStyle = b.style === "black" ? "#000" : b.style === "pixelate" ? "rgba(90,90,90,.85)" : "rgba(160,170,180,.75)";
        g.fillRect(x, y, w, h);
        if (b.style === "pixelate") { g.strokeStyle = "rgba(255,255,255,.25)"; for (let a = x; a < x + w; a += 10) { g.beginPath(); g.moveTo(a, y); g.lineTo(a, y + h); g.stroke(); } for (let a = y; a < y + h; a += 10) { g.beginPath(); g.moveTo(x, a); g.lineTo(x + w, a); g.stroke(); } }
        g.fillStyle = "#fff"; g.font = "11px system-ui"; g.fillText(b.style + ((b.keys || []).length > 1 ? " · follows" : ""), x + 4, y + 13);
        if (sel === "r" + i) { g.strokeStyle = "#ffc400"; g.lineWidth = 2; g.setLineDash([5, 4]); g.strokeRect(x, y, w, h); g.setLineDash([]); }
      });
      st.edits.notes.forEach((n, i) => {
        if (t < (n.from || 0) || t > (n.to ?? 1e9)) return;
        if (n.box) { const [x, y, w, h] = R(n.box); g.strokeStyle = "#ffc400"; g.lineWidth = sel === "n" + i ? 4 : 3; g.strokeRect(x, y, w, h); }
        if (n.text) { g.font = `bold ${Math.max(12, r.h / 24)}px system-ui`; const tx = r.x + n.x * r.w, ty = r.y + n.y * r.h, tw = g.measureText(n.text).width;
          g.fillStyle = "rgba(0,0,0,.6)"; g.fillRect(tx - 6, ty - r.h / 24 - 4, tw + 12, r.h / 24 + 12); g.fillStyle = "#ffc400"; g.fillText(n.text, tx, ty); }
      });
      const z = st.edits.zoom;
      if (z && !pz) { const [x, y, w, h] = R(z); g.strokeStyle = "#3d8bfd"; g.lineWidth = 2; g.setLineDash([8, 5]); g.strokeRect(x, y, w, h); g.setLineDash([]); g.fillStyle = "#3d8bfd"; g.fillText("zoom", x + 4, y + 13); }
      if (st.edits.stamp) { g.font = `${Math.max(11, r.h / 26)}px system-ui`; const s = new Date(T).toLocaleString(); const w = g.measureText(s).width;
        g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(r.x + r.w - w - 22, r.y + r.h - r.h / 26 - 18, w + 16, r.h / 26 + 12); g.fillStyle = "#fff"; g.fillText(s, r.x + r.w - w - 14, r.y + r.h - 12); }
      $("#clk", d.el).textContent = new Date(T).toLocaleTimeString();
    }
    function layers() {
      const rows = st.edits.redact.map((b, i) => ["r" + i, `<i class="bi bi-droplet-half"></i> ${b.style}${(b.keys || []).length > 1 ? ` · ${b.keys.length} keyframes` : ""}`, b])
        .concat(st.edits.notes.map((n, i) => ["n" + i, `<i class="bi bi-chat-square-text"></i> ${esc(n.text || "highlight")}`, n]))
        .concat(st.edits.zoom ? [["z", `<i class="bi bi-zoom-in"></i> zoom ${Math.round(1 / st.edits.zoom.w * 10) / 10}×`, st.edits.zoom]] : []);
      $("#layers", d.el).innerHTML = rows.map(([k, l, o]) => `<div class="cc-layer ${sel === k ? "border-warning" : ""}" data-k="${k}">${l}
        ${k !== "z" ? `<input class="form-control form-control-sm ms-auto" style="width:58px" type="number" step="0.5" min="0" data-f="from" value="${o.from || 0}" title="from (s)">
        <input class="form-control form-control-sm" style="width:58px" type="number" step="0.5" min="0" data-f="to" value="${o.to ?? ""}" placeholder="end" title="until (s)">` : '<span class="ms-auto"></span>'}
        <button class="btn btn-sm btn-link text-danger p-0" data-del><i class="bi bi-x-lg"></i></button></div>`).join("") || `<div class="small text-muted">None yet.</div>`;
      $$(".cc-layer", d.el).forEach((row) => {
        const k = row.dataset.k, o = k === "z" ? null : (k[0] === "r" ? st.edits.redact : st.edits.notes)[+k.slice(1)];
        row.onclick = (e) => { if (e.target.closest("input,button")) return; sel = k; layers(); paint(); };
        $$("[data-f]", row).forEach((inp) => (inp.onchange = () => { o[inp.dataset.f] = inp.value === "" ? undefined : +inp.value; paint(); }));
        $("[data-del]", row).onclick = () => { if (k === "z") st.edits.zoom = null; else (k[0] === "r" ? st.edits.redact : st.edits.notes).splice(+k.slice(1), 1); sel = null; layers(); preview(); };
      });
    }
    // drawing on the picture
    let drawStart = null, moving = null;
    const norm = (e) => { const r = vrect(), b = cv.getBoundingClientRect(); return { x: Math.max(0, Math.min(1, (e.clientX - b.left - r.x) / r.w)), y: Math.max(0, Math.min(1, (e.clientY - b.top - r.y) / r.h)) }; };
    cv.addEventListener("pointerdown", (e) => {
      const p = norm(e); cv.setPointerCapture(e.pointerId);
      if (tool === "select") {
        const t = rel();
        const hit = st.edits.redact.findIndex((b) => { const q = boxAt(b, t); return p.x >= q.x && p.x <= q.x + q.w && p.y >= q.y && p.y <= q.y + q.h; });
        if (hit >= 0) { sel = "r" + hit; const q = boxAt(st.edits.redact[hit], t); moving = { b: st.edits.redact[hit], dx: p.x - q.x, dy: p.y - q.y }; layers(); paint(); return; }
        const hn = st.edits.notes.findIndex((n) => n.box && p.x >= n.box.x && p.x <= n.box.x + n.box.w && p.y >= n.box.y && p.y <= n.box.y + n.box.h);
        if (hn >= 0) { sel = "n" + hn; layers(); paint(); }
        return;
      }
      drawStart = p;
    });
    cv.addEventListener("pointermove", (e) => {
      const p = norm(e);
      if (moving) {
        const b = moving.b, t = rel(), q = boxAt(b, t);
        const nb = { x: Math.max(0, p.x - moving.dx), y: Math.max(0, p.y - moving.dy), w: q.w, h: q.h };
        if ((b.keys || []).length > 1) { const k = b.keys.find((x) => Math.abs(x.t - t) < 0.3); if (k) Object.assign(k, nb); else b.keys.push(Object.assign({ t }, nb)); }
        else Object.assign(b, nb);
        paint(); return;
      }
      if (!drawStart) return;
      paint(); const r = vrect();
      g.strokeStyle = "#ffc400"; g.lineWidth = 2; g.strokeRect(r.x + drawStart.x * r.w, r.y + drawStart.y * r.h, (p.x - drawStart.x) * r.w, (p.y - drawStart.y) * r.h);
    });
    cv.addEventListener("pointerup", (e) => {
      if (moving) { moving = null; layers(); return; }
      if (!drawStart) return;
      const p = norm(e), b = { x: Math.min(p.x, drawStart.x), y: Math.min(p.y, drawStart.y), w: Math.abs(p.x - drawStart.x), h: Math.abs(p.y - drawStart.y) };
      drawStart = null;
      if (b.w < 0.01 || b.h < 0.01) return paint();
      if (tool === "zoom") { b.w = b.h = Math.min(1, Math.max(b.w, b.h)); b.x = Math.min(b.x, 1 - b.w); b.y = Math.min(b.y, 1 - b.h); st.edits.zoom = b; sel = "z"; }
      else if (tool === "note") { const text = prompt("Note shown on the video (empty for a highlight only)", "") ?? ""; st.edits.notes.push({ text, x: b.x, y: Math.max(0.05, b.y - 0.02), box: b, from: Math.max(0, rel()), to: undefined }); sel = "n" + (st.edits.notes.length - 1); }
      else { st.edits.redact.push(Object.assign({ style: tool, from: st.kind === "snapshot" ? 0 : Math.max(0, rel()) }, b)); sel = "r" + (st.edits.redact.length - 1); }
      layers(); preview();
    });
    $("#follow", d.el).onclick = () => {
      if (!sel || sel[0] !== "r") return C.toast("Select a blurred area first", "error");
      const b = st.edits.redact[+sel.slice(1)], t = rel();
      b.keys = b.keys && b.keys.length ? b.keys : [{ t: b.from || 0, x: b.x, y: b.y, w: b.w, h: b.h }];
      if (!b.keys.some((k) => Math.abs(k.t - t) < 0.3)) b.keys.push(Object.assign({ t }, boxAt(b, t)));
      C.toast("Keyframe added — now drag the box to where the person is at this moment"); layers(); paint();
    };
    let pz = false;
    $("#pz", d.el).onclick = (e) => { pz = !pz; e.currentTarget.classList.toggle("on", pz); preview(); };
    $$("#tools [data-tool]", d.el).forEach((b) => (b.onclick = () => { tool = b.dataset.tool; $$("#tools [data-tool]", d.el).forEach((x) => x.classList.toggle("on", x === b)); }));
    $$("[data-en]", d.el).forEach((i) => (i.oninput = () => { st.edits.enhance[i.dataset.en] = i.type === "checkbox" ? i.checked : +i.value; preview(); }));
    $$("[data-o]", d.el).forEach((i) => (i.onchange = () => { st.edits[i.dataset.o] = i.checked; paint(); }));
    $$("#kind button", d.el).forEach((b) => (b.onclick = () => { st.kind = b.dataset.k; $$("#kind button", d.el).forEach((x) => x.classList.toggle("btn-dark", x === b)); range(); }));
    $(`#kind [data-k="${st.kind}"]`, d.el).classList.add("btn-dark");
    $("#cam", d.el).onchange = (e) => { st.camera = e.target.value; rec = null; loadSegs(); seek(T); };
    // the original recordings around the moment
    async function loadSegs() {
      const a = Math.min(st.start, T) - 30 * 60e3, b = Math.max(st.end, T) + 30 * 60e3;
      try { const r = await C.get(`timeline?cameras=${st.camera}&start=${new Date(a).toISOString()}&end=${new Date(Math.min(b, Date.now())).toISOString()}`); segs = (r.cameras[st.camera] || {}).rec || []; } catch (e) { segs = []; }
      st.view = [a, b]; range();
    }
    function range() {
      const el = $("#range", d.el), [a, b] = st.view || [st.start - 60e3, st.end + 60e3], W = el.clientWidth || 600, x = (t) => ((t - a) / (b - a)) * 100;
      el.innerHTML = segs.map((s) => `<div class="seg" style="left:${x(new Date(s.s))}%;width:${Math.max(0.2, x(new Date(s.e)) - x(new Date(s.s)))}%;background:${s.k === "event" ? "#e8552f" : s.k === "motion" ? "#c98900" : "#1f6f4c"}"></div>`).join("")
        + (st.kind !== "snapshot" ? `<div class="sel" style="left:${x(st.start)}%;width:${x(st.end) - x(st.start)}%"></div>` : "") + `<div class="ph" style="left:${x(T)}%"></div>`;
      el.onclick = (e) => { const r = el.getBoundingClientRect(); seek(a + ((e.clientX - r.left) / r.width) * (b - a)); };
      $("#rs", d.el).textContent = C.when(st.kind === "snapshot" ? T : st.start);
      $("#re", d.el).textContent = st.kind === "snapshot" ? "" : C.time(st.end);
      $("#rlen", d.el).textContent = st.kind === "snapshot" ? "one picture at the moment shown" : `${C.dur((st.end - st.start) / 1000)} long`;
      void W;
    }
    async function seek(t) {
      T = t; range();
      if (rec && t >= new Date(rec.start) && t < new Date(rec.end)) { v.currentTime = (t - new Date(rec.start)) / 1000; return paint(); }
      if (loading) return; loading = true;
      try {
        const r = await C.get(`play?camera=${st.camera}&t=${new Date(t).toISOString()}`);
        rec = r.recording;
        if (rec) { v.src = rec.codec === "hevc" && !v.canPlayType('video/mp4; codecs="hvc1.1.6.L153.B0"') ? `${rec.h264}?t=${r.offset}` : rec.url;
          await new Promise((res) => { v.addEventListener("loadedmetadata", res, { once: true }); setTimeout(res, 6000); });
          if (!v.src.includes("/h264")) v.currentTime = r.offset; }
      } catch (e) { C.fail(e); } finally { loading = false; }
      preview();
    }
    v.addEventListener("timeupdate", () => { if (rec && !v.paused) { T = new Date(rec.start).getTime() + v.currentTime * 1000; range(); paint(); if (st.kind !== "snapshot" && T >= st.end) v.pause(); } });
    v.addEventListener("ended", () => { if (rec) seek(new Date(rec.end).getTime() + 100).then(() => v.play().catch(() => {})); });
    $("#pp", d.el).onclick = () => { if (v.paused) v.play().catch(() => {}); else v.pause(); };
    v.addEventListener("play", () => ($("#pp", d.el).innerHTML = '<i class="bi bi-pause-fill"></i>'));
    v.addEventListener("pause", () => ($("#pp", d.el).innerHTML = '<i class="bi bi-play-fill"></i>'));
    $$("[data-t]", d.el).forEach((b) => (b.onclick = () => { v.pause(); seek(T + +b.dataset.t * 1000); }));
    $("#setIn", d.el).onclick = () => { st.start = T; if (st.end <= st.start) st.end = st.start + 30000; range(); };
    $("#setOut", d.el).onclick = () => { if (T <= st.start) return C.toast("The end must be after the start", "error"); st.end = T; range(); };
    window.addEventListener("resize", preview);
    d.el.addEventListener("shown.bs.modal", () => { loadSegs(); seek(st.start); layers(); });
  }
})();
