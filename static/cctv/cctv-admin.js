/* CCTV administration — cameras (find, add, test, edit, zones), recording storage, arming & alerts, settings. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const RECM = { continuous: "Always", motion: "On motion", events: "Events only", schedule: "By schedule", off: "Live only" };
  const ZK = { motion: ["#0b7a4b", "Watch this area"], ignore: ["#6b6f68", "Ignore movement here"], privacy: ["#000000", "Privacy — hidden, never analysed"], line: ["#ff2d55", "Line (tripwire)"], loiter: ["#ff9f0a", "No loitering"] };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  // ================================================================== cameras
  C.cameras = async function (root, arg) {
    if (arg) return editCamera(root, arg);
    let cams = [], storage = [];
    async function draw() {
      try { [cams, storage] = await Promise.all([C.get("cameras?full=1").then((r) => r.cameras), C.get("storage").then((r) => r.storage)]); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const on = cams.filter((c) => c.status === "online").length;
      root.innerHTML = `<div class="cc-kpis"><div class="cc-kpi"><small>Cameras</small><b>${cams.length}</b><span class="small text-muted">${on} online</span></div>
          <div class="cc-kpi"><small>Recording</small><b>${cams.filter((c) => c.recording).length}</b><span class="small text-muted">now</span></div>
          <div class="cc-kpi"><small>Armed</small><b>${cams.filter((c) => c.armed).length}</b><span class="small text-muted">raise alarms</span></div>
          <div class="cc-kpi"><small>Storage</small><b>${C.size(storage.reduce((a, s) => a + (s.rec_bytes || 0), 0))}</b><span class="small text-muted">of recordings</span></div></div>
        <div class="d-flex gap-2 mb-3 flex-wrap"><button class="btn btn-primary" id="add"><i class="bi bi-plus-lg"></i> Add a camera</button>
          <button class="btn btn-light" id="find"><i class="bi bi-radar"></i> Find cameras on the network</button>
          <button class="btn btn-light" id="nvr"><i class="bi bi-hdd-stack"></i> Add an NVR / DVR (all its channels)</button></div>
        <div class="ehs-card">${cams.map((c) => `<div class="cc-camrow"><div class="th" style="background-image:url('${C.API}cameras/${c.id}/snapshot.jpg?size=small')"></div>
            <div><div class="d-flex gap-2 align-items-center"><span class="cc-dot ${esc(c.status)}"></span><b>${esc(c.name)}</b>${c.location ? `<span class="badge text-bg-light">${esc(c.location)}</span>` : ""}
              ${c.recording ? '<span class="cc-rec">REC</span>' : ""}${c.armed ? '<i class="bi bi-shield-fill-check text-danger" title="Armed"></i>' : ""}${!c.enabled ? '<span class="badge text-bg-secondary">off</span>' : ""}</div>
              <div class="small text-muted">${esc(c.brand_label)} · ${esc(c.host || c.main_url)} · ${RECM[c.record_mode]}${c.width ? ` · ${c.width}×${c.height} ${esc((c.info || {}).codec || "")}` : ""}${c.audio ? " · sound" : ""}
              ${(c.info || {}).model ? ` · ${esc(c.info.maker || "")} ${esc(c.info.model)}` : ""}</div>
              ${c.status === "offline" && c.note ? `<div class="small text-danger">${esc(c.note)}</div>` : ""}
              <div class="small">${[c.caps.ptz && "PTZ", c.caps.ir && "night vision", c.caps.audio_in && "microphone", c.caps.audio_out && "speaker", c.caps.light && "light", c.caps.siren && "siren"].filter(Boolean).map((x) => `<span class="badge text-bg-light me-1">${x}</span>`).join("")}</div></div>
            <div class="d-flex gap-1"><a class="btn btn-sm btn-light" href="/cctv/cameras/${c.id}/"><i class="bi bi-gear"></i> Settings</a>
              <button class="btn btn-sm btn-light" data-live="${c.id}"><i class="bi bi-play-circle"></i></button></div></div>`).join("")
          || `<div class="ehs-empty"><i class="bi bi-webcam"></i>No camera yet. <b>Find cameras</b> looks for every ONVIF camera on your networks.</div>`}</div>`;
      $("#add", root).onclick = () => wizard({});
      $("#find", root).onclick = find;
      $("#nvr", root).onclick = () => wizard({ nvr: true });
      $$("[data-live]", root).forEach((b) => (b.onclick = () => C.bigView(cams.find((c) => c.id === b.dataset.live))));
      if (new URLSearchParams(location.search).get("add") && !cams.length && !draw.done) wizard({});
      draw.done = true;
    }
    async function find() {
      const d = C.modal({ title: "Cameras on your networks", size: "lg", ok: null, cancel: "Close", body: `<div class="text-center p-4" id="fr"><div class="spinner-border text-success"></div><div class="small text-muted mt-2">Asking every ONVIF camera to answer, and looking at the usual camera ports…</div></div>` });
      let r;
      try { r = await C.post("discover", { wait: 3 }); } catch (e) { $("#fr", d.el).innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      $("#fr", d.el).innerHTML = r.found.length ? `<table class="table table-sm align-middle"><thead><tr><th>Address</th><th>Camera</th><th>Found by</th><th></th></tr></thead><tbody>${r.found.map((f, i) => `<tr>
          <td class="mono">${esc(f.ip)}</td><td>${esc(f.name || f.hardware || f.vendor || "")}<br><small class="text-muted">${esc(f.brand)} ${f.mac ? "· " + esc(f.mac) : ""}</small></td>
          <td>${f.onvif ? '<span class="badge text-bg-success">ONVIF</span>' : esc(f.via)}</td>
          <td>${f.added ? '<span class="text-muted small">added</span>' : `<button class="btn btn-sm btn-primary" data-i="${i}">Add</button>`}</td></tr>`).join("")}</tbody></table>`
        : `<div class="ehs-empty"><i class="bi bi-radar"></i>No camera answered. Cameras on another network than the box's, or with ONVIF switched off, can still be added by hand.</div>`;
      $$("[data-i]", d.el).forEach((b) => (b.onclick = () => { const f = r.found[+b.dataset.i]; d.close(); wizard({ host: f.ip, brand: f.brand, onvif_port: f.onvif_port, name: f.name }); }));
    }
    function wizard(pre) {
      let brands = [], probe = null;
      const d = C.modal({ title: pre.nvr ? "Add an NVR / DVR" : "Add a camera", size: "lg", ok: "Add", body: `
        <div class="mb-2"><input class="form-control form-control-sm mb-2" id="bq" placeholder="Search a brand (Hikvision, Dahua, Reolink, Axis, Tapo…)"><div class="cc-brands" id="brands"></div><div class="small text-muted mt-1" id="bnote"></div></div>
        <div class="row g-2"><div class="col-md-6"><label class="form-label">Address (IP or name)</label><input class="form-control" name="host" value="${esc(pre.host || "")}" placeholder="192.168.1.64"></div>
          <div class="col-md-3"><label class="form-label">User</label><input class="form-control" name="username" value="admin" autocomplete="off"></div>
          <div class="col-md-3"><label class="form-label">Password</label><input class="form-control" type="password" name="password" autocomplete="new-password"></div>
          <div class="col-md-3"><label class="form-label">RTSP port</label><input class="form-control" name="rtsp_port" value="554"></div>
          <div class="col-md-3"><label class="form-label">Web port</label><input class="form-control" name="http_port" value="80"></div>
          <div class="col-md-3"><label class="form-label">ONVIF port</label><input class="form-control" name="onvif_port" value="${esc(pre.onvif_port || "")}" placeholder="auto"></div>
          <div class="col-md-3"><label class="form-label">${pre.nvr ? "Channels" : "Channel"}</label><input class="form-control" name="channel" type="number" min="1" value="${pre.nvr ? 4 : 1}"></div>
          <div class="col-12"><a href="#" class="small" id="adv">I have the stream address (RTSP / HTTP / USB / go2rtc)</a><div class="d-none mt-2" id="advb">
            <label class="form-label">Main stream</label><input class="form-control mb-2 mono" name="main_url" placeholder="rtsp://user:pass@192.168.1.64:554/stream1">
            <label class="form-label">Small stream (optional — used for analysis and the grid)</label><input class="form-control mono" name="sub_url" placeholder="rtsp://…/stream2"></div></div></div>
        <div class="d-flex gap-2 align-items-center mt-3"><button class="btn btn-dark" id="test"><i class="bi bi-plug"></i> Test the camera</button><span class="small text-muted" id="tmsg"></span></div>
        <div id="pres" class="mt-3"></div>
        <div class="row g-2 mt-1"><div class="col-md-6"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(pre.name || "")}" placeholder="${pre.nvr ? "Shop" : "Front gate"}"></div>
          <div class="col-md-6"><label class="form-label">Group on the live wall</label><input class="form-control" name="location" placeholder="Outside"></div>
          <div class="col-md-6"><label class="form-label">Record</label><select class="form-select" name="record_mode">${Object.entries(RECM).map(([k, l]) => `<option value="${k}" ${k === "motion" ? "selected" : ""}>${l}</option>`).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">Recordings go to</label><select class="form-select" name="storage"><option value="">The default storage</option></select></div></div>`,
        onOk: async (el) => {
          const b = form(el);
          if (!b.name) b.name = pre.nvr ? "Channel" : "Camera";
          if (pre.nvr) {
            const n = Math.max(1, Math.min(64, +b.channel || 1));
            for (let ch = 1; ch <= n; ch++) { try { await C.post("cameras", Object.assign({}, b, { channel: ch, name: `${b.name} ${ch}`, probe: ch === 1 && probe ? probe : undefined })); } catch (e) { C.toast(`Channel ${ch}: ${e.message}`, "error"); } }
          } else {
            if (probe) b.probe = probe;
            await C.post("cameras", b);
          }
          C.toast("Added — recording starts within a few seconds"); draw();
        } });
      const el = d.el;
      let brand = pre.brand || "onvif";
      C.get("brands").then((r) => { brands = r.brands; drawBrands(""); });
      C.get("storage").then((r) => { $("[name=storage]", el).innerHTML += r.storage.filter((s) => s.status !== "retired").map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join(""); });
      function drawBrands(q) {
        $("#brands", el).innerHTML = brands.filter((b) => !q || (b.label + " " + b.oem).toLowerCase().includes(q.toLowerCase())).map((b) =>
          `<button type="button" class="${b.key === brand ? "on" : ""}" data-b="${b.key}"><b>${esc(b.label)}</b><small>${esc(b.oem || "")}</small></button>`).join("");
        $$("[data-b]", el).forEach((x) => (x.onclick = () => { brand = x.dataset.b; drawBrands($("#bq", el).value); note(); }));
        note();
      }
      function note() {
        const b = brands.find((x) => x.key === brand) || {};
        $("#bnote", el).innerHTML = b.notes ? `<i class="bi bi-info-circle"></i> ${esc(b.notes)}` : "";
        if (["generic_rtsp", "mjpeg", "usb", "go2rtc"].includes(brand)) { $("#advb", el).classList.remove("d-none"); if (brand === "usb") $("[name=main_url]", el).value = "/dev/video0"; }
      }
      $("#bq", el).oninput = (e) => drawBrands(e.target.value);
      $("#adv", el).onclick = (e) => { e.preventDefault(); $("#advb", el).classList.toggle("d-none"); };
      const form = (x) => { const b = { brand }; ["host", "username", "password", "rtsp_port", "http_port", "onvif_port", "channel", "main_url", "sub_url", "name", "location", "record_mode", "storage"].forEach((k) => (b[k] = C.val(x, k))); return b; };
      $("#test", el).onclick = async () => {
        const b = form(el); if (pre.nvr) b.channel = 1;
        $("#tmsg", el).innerHTML = `<span class="spinner-border spinner-border-sm"></span> Asking the camera… (up to 30 s)`; $("#pres", el).innerHTML = "";
        try {
          const r = (await C.post("probe", b)).probe; probe = r.ok ? r : null;
          if (r.brand && r.brand !== brand) { brand = r.brand; drawBrands(""); }
          const i = r.info || {}, o = r.onvif || {};
          $("#tmsg", el).innerHTML = r.ok ? `<span class="cc-ok"><i class="bi bi-check-circle-fill"></i> It works</span>` : `<span class="cc-bad"><i class="bi bi-x-circle-fill"></i> ${esc(r.error || "No video")}</span>`;
          $("#pres", el).innerHTML = `<div class="row g-3">${r.picture ? `<div class="col-md-6"><img src="${r.picture}" class="w-100 rounded"></div>` : ""}<div class="col-md-6 small">
            ${i.maker || i.model ? `<div><b>${esc(i.maker || "")} ${esc(i.model || "")}</b> ${i.firmware ? "· firmware " + esc(i.firmware) : ""}</div>` : ""}
            ${i.codec ? `<div>${esc(i.codec.toUpperCase())} ${i.width}×${i.height} · ${i.fps} fps ${i.audio ? "· sound (" + esc(i.audio) + ")" : "· no sound"}</div>` : ""}
            ${i.sub ? `<div>Small stream ${i.sub.width}×${i.sub.height}</div>` : ""}
            ${o.error ? `<div class="text-muted">ONVIF: ${esc(o.error)}</div>` : o.info ? `<div class="text-success"><i class="bi bi-check2"></i> ONVIF on port ${o.port}${o.clock ? ` · camera clock ${o.clock.offset_s > 0 ? "+" : ""}${o.clock.offset_s} s` : ""}</div>` : ""}
            <div>${[r.caps && r.caps.ptz && "PTZ", r.caps && r.caps.ir && "night vision", r.caps && r.caps.audio_out && "speaker (talk)", r.caps && (r.caps.relays || []).length && "relay output"].filter(Boolean).map((x) => `<span class="badge text-bg-light me-1">${x}</span>`).join("")}</div>
            <details class="mt-1"><summary>Addresses tried</summary>${(r.tried || []).map((t) => `<div class="mono" style="font-size:.7rem">${esc(t.role)}: ${esc(t.url)} — ${t.error ? `<span class="text-danger">${esc(t.error)}</span>` : "ok"}</div>`).join("")}</details></div></div>`;
          if (!C.val(el, "name") && (i.model || o.info)) $("[name=name]", el).value = (pre.name || i.model || "Camera").slice(0, 60);
        } catch (e) { $("#tmsg", el).innerHTML = `<span class="cc-bad">${esc(e.message)}</span>`; }
      };
    }
    draw();
    C.live(root, draw, { every: 30 });   // online / recording / armed, new cameras
  };

  // ------------------------------------------------------------------ one camera
  async function editCamera(root, id) {
    let cam, storage = [];
    try { [cam, storage] = await Promise.all([C.get(`cameras/${id}`).then((r) => r.camera), C.get("storage").then((r) => r.storage)]); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
    const TABS = [["general", "bi-plug", "Connection"], ["record", "bi-record-circle", "Recording"], ["detect", "bi-bounding-box", "Detection & zones"], ["night", "bi-moon-stars", "Night vision"], ["alarm", "bi-shield-exclamation", "Alarms"], ["tools", "bi-tools", "Tools"]];
    let tab = location.hash.slice(1) || "general";
    root.innerHTML = `<div class="d-flex gap-2 align-items-center mb-3"><a href="/cctv/cameras/" class="btn btn-sm btn-light"><i class="bi bi-arrow-left"></i></a><span class="cc-dot ${esc(cam.status)}"></span><h5 class="mb-0 fw-bold">${esc(cam.name)}</h5>
        <span class="small text-muted">${esc(cam.brand_label)}${cam.info.model ? " · " + esc(cam.info.maker || "") + " " + esc(cam.info.model) : ""}</span>
        <span class="ms-auto d-flex gap-2"><button class="btn btn-sm btn-light" id="live"><i class="bi bi-play-circle"></i> Live</button><button class="btn btn-sm btn-success" id="save"><i class="bi bi-check2"></i> Save</button></span></div>
      ${cam.status === "offline" ? `<div class="alert alert-danger py-2 small"><i class="bi bi-exclamation-triangle"></i> ${esc(cam.note || "The camera does not send video.")}</div>` : ""}
      <ul class="nav nav-pills mb-3">${TABS.map(([k, i, l]) => `<li class="nav-item"><a class="nav-link ${k === tab ? "active" : ""}" href="#${k}" data-tab="${k}"><i class="bi ${i}"></i> ${l}</a></li>`).join("")}</ul><div id="tab"></div>`;
    const v = (k) => C.val(root, k);
    const body = {
      general: () => `<div class="row g-3"><div class="col-lg-6"><div class="ehs-card"><div class="bd"><div class="row g-2">
          <div class="col-8"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(cam.name)}"></div>
          <div class="col-4"><label class="form-label">Group</label><input class="form-control" name="location" value="${esc(cam.location)}"></div>
          <div class="col-8"><label class="form-label">Address</label><input class="form-control" name="host" value="${esc(cam.host)}"></div>
          <div class="col-4"><label class="form-label">Channel</label><input class="form-control" name="channel" type="number" value="${cam.channel}"></div>
          <div class="col-4"><label class="form-label">RTSP port</label><input class="form-control" name="rtsp_port" value="${cam.rtsp_port}"></div>
          <div class="col-4"><label class="form-label">Web port</label><input class="form-control" name="http_port" value="${cam.http_port}"></div>
          <div class="col-4"><label class="form-label">ONVIF port</label><input class="form-control" name="onvif_port" value="${cam.onvif_port}"></div>
          <div class="col-6"><label class="form-label">User</label><input class="form-control" name="username" value="${esc(cam.username)}" autocomplete="off"></div>
          <div class="col-6"><label class="form-label">Password</label><input class="form-control" type="password" name="password" placeholder="${cam.has_password ? "unchanged" : ""}" autocomplete="new-password"></div>
          <div class="col-12"><label class="form-label">Main stream</label><input class="form-control mono small" name="main_url" value="${esc(cam.main_url)}"></div>
          <div class="col-12"><label class="form-label">Small stream</label><input class="form-control mono small" name="sub_url" value="${esc(cam.sub_url)}"></div>
          <div class="col-6"><label class="form-label">Turn the picture</label><select class="form-select" name="rotate">${[0, 90, 180, 270].map((r) => `<option ${cam.rotate === r ? "selected" : ""}>${r}</option>`).join("")}</select></div>
          <div class="col-6 d-flex align-items-end"><label class="form-check"><input class="form-check-input" type="checkbox" name="enabled" ${cam.enabled ? "checked" : ""}> Camera on</label></div></div>
          <div class="d-flex gap-2 mt-3"><button class="btn btn-sm btn-dark" data-act="refresh"><i class="bi bi-arrow-repeat"></i> Ask the camera again (ONVIF)</button><button class="btn btn-sm btn-light" data-act="restart"><i class="bi bi-plug"></i> Reconnect</button></div></div></div></div>
        <div class="col-lg-6"><div class="ehs-card"><div class="hd"><i class="bi bi-info-circle"></i> What the box knows</div><div class="bd small">
          <table class="table table-sm"><tbody>${[["Maker", cam.info.maker], ["Model", cam.info.model], ["Firmware", cam.info.firmware], ["Serial", cam.info.serial], ["MAC", cam.info.mac],
            ["Video", cam.info.codec ? `${cam.info.codec.toUpperCase()} ${cam.info.width}×${cam.info.height} ${cam.info.fps || ""} fps` : ""], ["Sound", cam.info.audio || "none"],
            ["Now", `${cam.stats.fps || 0} analysed frames/s · ${cam.stats.recording ? "recording" : "not recording"}${cam.stats.engine ? " · through go2rtc" : " · direct"}`],
            ["Last error", cam.stats.rec_error || cam.stats.det_error || ""]].filter((r) => r[1]).map(([a, b]) => `<tr><th>${a}</th><td>${esc(b)}</td></tr>`).join("")}</tbody></table>
          <div id="liveBox"></div></div></div></div></div>`,
      record: () => `<div class="ehs-card"><div class="bd"><div class="row g-3"><div class="col-md-4"><label class="form-label">Record</label><select class="form-select" name="record_mode">${Object.entries(RECM).map(([k, l]) => `<option value="${k}" ${cam.record_mode === k ? "selected" : ""}>${l}</option>`).join("")}</select>
          <div class="form-text">“On motion” keeps a few seconds before and after; “Events only” ignores plain movement (leaves, rain) and keeps people, vehicles, lines and areas.</div></div>
          <div class="col-md-4"><label class="form-label">Recordings go to</label><select class="form-select" name="storage"><option value="">The default storage</option>${storage.filter((s) => s.status !== "retired").map((s) => `<option value="${s.id}" ${cam.storage === s.id ? "selected" : ""}>${esc(s.name)} (${C.size(s.free)} free)</option>`).join("")}</select></div>
          <div class="col-md-4"><label class="form-check mt-4"><input class="form-check-input" type="checkbox" name="record_audio" ${cam.record_audio ? "checked" : ""}> Record the sound ${cam.info.audio ? `(${esc(cam.info.audio)})` : "(the camera sends none now)"}</label></div>
          <div class="col-md-4"><label class="form-label">Keep recordings (days, 0 = until full)</label><input class="form-control" type="number" name="keep_days" value="${cam.keep_days}"></div>
          <div class="col-md-4"><label class="form-label">Keep recordings with events (days)</label><input class="form-control" type="number" name="keep_event_days" value="${cam.keep_event_days}"></div></div>
          <div class="mt-3"><label class="form-label">Always record in these hours (mode “By schedule”) — click or drag</label><div class="cc-hours" id="hours"></div></div></div></div>`,
      detect: () => `<div class="row g-3"><div class="col-xl-7"><div class="ehs-card"><div class="hd"><i class="bi bi-bounding-box"></i> Zones
          <span class="ms-auto d-flex gap-1">${Object.entries(ZK).map(([k, [c, l]]) => `<button class="btn btn-sm btn-light" data-zk="${k}" title="${l}"><i class="bi bi-square-fill" style="color:${c}"></i> ${l.split(" —")[0].split(" (")[0]}</button>`).join("")}</span></div>
          <div class="bd"><div class="cc-zone-stage"><img src="${C.API}cameras/${cam.id}/snapshot.jpg?size=big&_=${Date.now()}"><svg viewBox="0 0 1 1" preserveAspectRatio="none" id="zsvg"></svg></div>
          <div class="small text-muted mt-2" id="zhelp">Choose a kind of zone, then click points on the picture (a line: two points). Click the first point (or press Enter) to close an area.</div><div id="zlist" class="mt-2"></div></div></div></div>
        <div class="col-xl-5"><div class="ehs-card"><div class="bd">
          <label class="form-check mb-2"><input class="form-check-input" type="checkbox" name="detect" ${cam.detect ? "checked" : ""}> Analyse the picture (movement, people, vehicles)</label>
          <label class="form-label">Sensitivity <b id="sv">${cam.sensitivity}</b></label><input type="range" class="form-range" min="1" max="10" name="sensitivity" value="${cam.sensitivity}" oninput="document.getElementById('sv').textContent=this.value">
          <label class="form-label">Smallest moving thing (% of the picture)</label><input class="form-control mb-2" type="number" step="0.1" name="min_area" value="${(cam.min_area * 100).toFixed(1)}">
          <label class="form-label">Look for</label><div class="d-flex gap-3 mb-2">${["person", "vehicle", "animal"].map((o) => `<label class="form-check"><input class="form-check-input" type="checkbox" data-obj="${o}" ${cam.objects.includes(o) || !cam.objects.length ? "checked" : ""}> ${o}s</label>`).join("")}</div>
          <hr><label class="form-check"><input class="form-check-input" type="checkbox" name="detect_sound" ${cam.detect_sound ? "checked" : ""}> Loud sounds (shouting, breaking glass, bangs)</label>
          <label class="form-label mt-2">Loud above (dBFS)</label><input class="form-control" type="number" name="sound_db" value="${cam.sound_db}"></div></div></div></div>`,
      night: () => `<div class="ehs-card"><div class="bd"><div class="row g-3"><div class="col-md-6">${[["auto", "Automatic — the camera decides"], ["day", "Off — always colour"], ["night", "On — infrared, black and white"], ["schedule", "Sunset to sunrise (the box decides)"], ["hours", "Between set hours"]].map(([k, l]) =>
          `<label class="form-check mb-1"><input class="form-check-input" type="radio" name="night_mode" value="${k}" ${cam.night_mode === k ? "checked" : ""}> ${l}</label>`).join("")}
          <div class="row g-2 mt-1"><div class="col-6"><label class="form-label">From</label><input class="form-control" type="time" name="night_from" value="${cam.night_from}"></div><div class="col-6"><label class="form-label">Until</label><input class="form-control" type="time" name="night_to" value="${cam.night_to}"></div></div>
          <div class="d-flex gap-2 mt-3"><button class="btn btn-sm btn-dark" data-night="night"><i class="bi bi-moon-stars"></i> Infrared now</button><button class="btn btn-sm btn-light" data-night="day"><i class="bi bi-sun"></i> Colour now</button><button class="btn btn-sm btn-light" data-night="auto">Automatic</button></div></div>
          <div class="col-md-6 small text-muted">${cam.caps.ir ? `<i class="bi bi-check-circle text-success"></i> This camera's night vision can be switched by the box${cam.caps.ir_modes ? ` (${esc(cam.caps.ir_modes.join(", "))})` : ""}.` : `<i class="bi bi-info-circle"></i> The camera did not say it has a switchable night vision. The box tries ONVIF and the maker's own commands anyway.`}
            ${cam.night_state ? `<div class="mt-2">Now: <b>${esc(cam.night_state)}</b></div>` : ""}<div class="mt-2">Sunset and sunrise come from the box's location (CCTV settings).</div>
            ${cam.caps.light ? `<div class="mt-2"><i class="bi bi-lightbulb"></i> Has a white light: it can switch on with an alarm (Alarms tab).</div>` : ""}</div></div></div></div>`,
      alarm: () => `<div class="ehs-card"><div class="bd"><div class="row g-3"><div class="col-md-6"><label class="form-label">Armed in these modes</label>
          <div class="d-flex gap-3 mb-3">${["home", "away", "night"].map((m) => `<label class="form-check"><input class="form-check-input" type="checkbox" data-arm="${m}" ${cam.arm_modes.includes(m) ? "checked" : ""}> ${C.MODE[m][1]}</label>`).join("")}</div>
          <label class="form-label">Alarm on</label><div class="row">${[["person", "A person"], ["vehicle", "A vehicle"], ["animal", "An animal"], ["line", "A line crossed"], ["loiter", "Loitering"], ["zone", "Entering a watched area"], ["tamper", "Camera covered / moved"], ["sound", "A loud sound"], ["motion", "Any movement"], ["offline", "Camera offline"]].map(([k, l]) =>
            `<div class="col-6"><label class="form-check"><input class="form-check-input" type="checkbox" data-al="${k}" ${cam.alarm_on.includes(k) ? "checked" : ""}> ${l}</label></div>`).join("")}</div></div>
          <div class="col-md-6"><label class="form-label">On an alarm, the camera itself</label>
          <label class="form-check"><input class="form-check-input" type="checkbox" name="siren_on_alarm" ${cam.siren_on_alarm ? "checked" : ""} ${cam.caps.siren ? "" : "disabled"}> sounds its siren (30 s)</label>
          <label class="form-check"><input class="form-check-input" type="checkbox" name="light_on_alarm" ${cam.light_on_alarm ? "checked" : ""} ${cam.caps.light ? "" : "disabled"}> switches on its light (30 s)</label>
          <label class="form-label mt-3">This camera now</label><select class="form-select" id="ovr"><option value="auto" ${cam.armed_override === null ? "selected" : ""}>Follows the arm mode</option><option value="1" ${cam.armed_override === true ? "selected" : ""}>Always armed</option><option value="0" ${cam.armed_override === false ? "selected" : ""}>Never armed</option></select>
          <div class="form-text">Where alarms are sent, the cool-down and the arming schedules: <a href="/cctv/alarms/">Arming &amp; alerts</a>.</div></div></div></div></div>`,
      tools: () => `<div class="row g-3"><div class="col-md-6"><div class="ehs-card"><div class="hd"><i class="bi bi-shield-check"></i> Check the recordings</div><div class="bd small">
          <p>Re-hashes every recording of the period and checks the chain that links them: a file changed, removed or added shows up.</p>
          <div class="input-group input-group-sm mb-2"><span class="input-group-text">Last</span><select class="form-select" id="vh"><option value="1">hour</option><option value="24" selected>day</option><option value="168">week</option></select><button class="btn btn-dark" id="verify">Check</button></div><div id="vres"></div></div></div></div>
        <div class="col-md-6"><div class="ehs-card"><div class="hd"><i class="bi bi-tools"></i> Camera</div><div class="bd d-flex flex-column gap-2 align-items-start">
          <button class="btn btn-sm btn-light" data-act="clock"><i class="bi bi-clock"></i> Set the camera's clock to the box's time (and keep it there)</button>
          ${cam.caps.ptz ? `<button class="btn btn-sm btn-light" id="presets"><i class="bi bi-joystick"></i> PTZ positions</button>` : ""}
          <button class="btn btn-sm btn-light" data-act="reboot"><i class="bi bi-arrow-repeat"></i> Restart the camera</button>
          <button class="btn btn-sm btn-outline-danger mt-3" id="del"><i class="bi bi-trash"></i> Remove this camera</button></div></div></div></div>`,
    };
    let zones = cam.zones.map((z) => Object.assign({}, z)), zkind = null, pts = [], hours = (cam.record_hours && cam.record_hours.length === 7) ? cam.record_hours : DAYS.map(() => Array(24).fill(false));
    function show(k) {
      tab = k; $$("[data-tab]", root).forEach((a) => a.classList.toggle("active", a.dataset.tab === k));
      $("#tab", root).innerHTML = body[k]();
      if (k === "record") drawHours();
      if (k === "detect") drawZones();
      $$("[data-act]", root).forEach((b) => (b.onclick = () => act(b.dataset.act)));
      $$("[data-night]", root).forEach((b) => (b.onclick = async () => { try { const r = await C.post(`cameras/${cam.id}/action`, { action: "night", mode: b.dataset.night }); C.toast(`Night vision: ${r.state} (${r.via})`); } catch (e) { C.fail(e); } }));
      const vb = $("#verify", root); if (vb) vb.onclick = verify;
      const pb = $("#presets", root); if (pb) pb.onclick = () => C.presets(cam);
      const db = $("#del", root); if (db) db.onclick = async () => { if (await C.confirm("Remove this camera?", "Its recordings are deleted too, except those kept for a case.", "Remove", true)) { await C.del(`cameras/${cam.id}`).catch(C.fail); location.href = "/cctv/cameras/"; } };
      const o = $("#ovr", root); if (o) o.onchange = () => C.post(`cameras/${cam.id}/action`, { action: "arm", armed: o.value === "auto" ? null : o.value === "1" }).then(() => C.toast("Saved")).catch(C.fail);
    }
    function drawHours() {
      const h = $("#hours", root);
      h.innerHTML = `<div></div>${Array.from({ length: 24 }, (_, i) => `<div>${i}</div>`).join("")}` + DAYS.map((d, di) => `<div>${d}</div>${hours[di].map((on, hi) => `<div class="h ${on ? "on" : ""}" data-d="${di}" data-h="${hi}"></div>`).join("")}`).join("");
      let paint = null;
      h.onpointerdown = (e) => { const c = e.target.closest(".h"); if (!c) return; paint = !hours[c.dataset.d][c.dataset.h]; set(c); };
      h.onpointerover = (e) => { const c = e.target.closest(".h"); if (c && paint !== null && e.buttons) set(c); };
      document.addEventListener("pointerup", () => (paint = null));
      function set(c) { hours[c.dataset.d][c.dataset.h] = paint; c.classList.toggle("on", paint); }
    }
    function drawZones() {
      const svg = $("#zsvg", root);
      const poly = (z) => z.kind === "line" ? `<line x1="${z.points[0][0]}" y1="${z.points[0][1]}" x2="${z.points[1][0]}" y2="${z.points[1][1]}" stroke="${ZK.line[0]}" stroke-width="3" vector-effect="non-scaling-stroke"/>`
        + (() => { const [a, b] = z.points, mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, nx = -(b[1] - a[1]), ny = b[0] - a[0], l = Math.hypot(nx, ny) || 1;
          const f = z.direction === "ba" ? -1 : 1; return z.direction === "any" ? "" : `<line x1="${mx}" y1="${my}" x2="${mx + f * nx / l * 0.06}" y2="${my + f * ny / l * 0.06}" stroke="${ZK.line[0]}" stroke-width="3" vector-effect="non-scaling-stroke" marker-end="url(#ah)"/>`; })()
        : `<polygon points="${z.points.map((p) => p.join(",")).join(" ")}" fill="${ZK[z.kind][0]}" fill-opacity="${z.kind === "privacy" ? 0.85 : 0.28}" stroke="${ZK[z.kind][0]}" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
      svg.innerHTML = `<defs><marker id="ah" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${ZK.line[0]}"/></marker></defs>`
        + zones.filter((z) => z.points.length >= 2).map(poly).join("")
        + (pts.length ? `<polyline points="${pts.map((p) => p.join(",")).join(" ")}" fill="none" stroke="#ffc400" stroke-width="2" vector-effect="non-scaling-stroke"/>${pts.map((p) => `<circle cx="${p[0]}" cy="${p[1]}" r="0.008" fill="#ffc400"/>`).join("")}` : "");
      $("#zlist", root).innerHTML = zones.map((z, i) => `<div class="cc-layer"><i class="bi bi-square-fill" style="color:${ZK[z.kind][0]}"></i><input class="form-control form-control-sm" style="width:150px" data-zn="${i}" value="${esc(z.name)}">
        <span class="small text-muted">${ZK[z.kind][1]}</span>
        ${z.kind === "line" ? `<select class="form-select form-select-sm w-auto" data-zd="${i}"><option value="any">both ways</option><option value="ab" ${z.direction === "ab" ? "selected" : ""}>towards the arrow</option><option value="ba" ${z.direction === "ba" ? "selected" : ""}>against the arrow</option></select>` : ""}
        ${z.kind === "loiter" ? `<input class="form-control form-control-sm" style="width:70px" type="number" data-zl="${i}" value="${z.loiter_seconds}" title="seconds">s` : ""}
        ${["line", "loiter", "motion"].includes(z.kind) ? `<select class="form-select form-select-sm w-auto" data-zo="${i}"><option value="">anything</option>${["person", "vehicle", "animal"].map((o) => `<option ${z.objects[0] === o ? "selected" : ""} value="${o}">${o}s only</option>`).join("")}</select>
          <label class="form-check small mb-0"><input class="form-check-input" type="checkbox" data-za="${i}" ${z.alarm ? "checked" : ""}> alarm</label>` : ""}
        <button class="btn btn-sm btn-link text-danger ms-auto" data-zx="${i}"><i class="bi bi-trash"></i></button></div>`).join("") || `<div class="small text-muted">No zone: the whole picture is watched.</div>`;
      $$("[data-zn]", root).forEach((x) => (x.oninput = () => (zones[+x.dataset.zn].name = x.value)));
      $$("[data-zd]", root).forEach((x) => (x.onchange = () => { zones[+x.dataset.zd].direction = x.value; drawZones(); }));
      $$("[data-zl]", root).forEach((x) => (x.oninput = () => (zones[+x.dataset.zl].loiter_seconds = +x.value)));
      $$("[data-zo]", root).forEach((x) => (x.onchange = () => (zones[+x.dataset.zo].objects = x.value ? [x.value] : [])));
      $$("[data-za]", root).forEach((x) => (x.onchange = () => (zones[+x.dataset.za].alarm = x.checked)));
      $$("[data-zx]", root).forEach((x) => (x.onclick = () => { zones.splice(+x.dataset.zx, 1); drawZones(); }));
      $$("[data-zk]", root).forEach((b) => (b.onclick = () => { zkind = b.dataset.zk; pts = []; $$("[data-zk]", root).forEach((y) => y.classList.toggle("btn-dark", y === b)); $("#zhelp", root).innerHTML = `Drawing: <b>${ZK[zkind][1]}</b> — ${zkind === "line" ? "click two points" : "click the corners, then the first point (or Enter) to close"}.`; }));
      svg.onclick = (e) => {
        if (!zkind) return;
        const r = svg.getBoundingClientRect(), p = [+((e.clientX - r.left) / r.width).toFixed(4), +((e.clientY - r.top) / r.height).toFixed(4)];
        if (pts.length >= 3 && Math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) < 0.03) return close();
        pts.push(p);
        if (zkind === "line" && pts.length === 2) return close();
        drawZones();
      };
      function close() {
        zones.push({ name: ZK[zkind][1].split(" —")[0], kind: zkind, points: pts, objects: [], direction: "any", loiter_seconds: 20, alarm: zkind !== "ignore" && zkind !== "privacy", enabled: true });
        pts = []; zkind = null; $$("[data-zk]", root).forEach((y) => y.classList.remove("btn-dark")); drawZones();
      }
      document.onkeydown = (e) => { if (e.key === "Enter" && zkind && pts.length >= 3) close(); if (e.key === "Escape") { pts = []; drawZones(); } };
    }
    async function act(a) {
      try {
        if (a === "reboot" && !(await C.confirm("Restart the camera?", "It is offline for a minute or two.", "Restart"))) return;
        const r = await C.post(`cameras/${cam.id}/action`, { action: a });
        if (a === "refresh") { cam = r.camera; C.toast(r.ok ? "Updated from the camera" : "The camera did not answer ONVIF"); show(tab); return; }
        C.toast(r.message || "Done");
      } catch (e) { C.fail(e); }
    }
    async function verify() {
      const h = +$("#vh", root).value, out = $("#vres", root);
      out.innerHTML = `<div class="spinner-border spinner-border-sm"></div> Checking…`;
      try {
        const r = await C.post("verify", { camera: cam.id, start: new Date(Date.now() - h * 3600e3).toISOString(), end: new Date().toISOString() });
        out.innerHTML = `<div class="${r.ok ? "cc-ok" : "cc-bad"}"><i class="bi bi-shield-${r.ok ? "check" : "exclamation"}"></i> ${r.ok ? "Untouched" : r.problems.length + " problem(s)"}</div>
          <div>${r.checked} recording(s), ${r.files_checked} file(s) re-hashed · ${r.gaps.length} gap(s) without recording</div>
          ${r.problems.slice(0, 10).map((p) => `<div class="text-danger">${C.when(p.at)} — ${esc(p.what)}</div>`).join("")}${r.head ? `<div class="cc-hash mt-1">chain head ${r.head}</div>` : ""}`;
      } catch (e) { out.innerHTML = `<span class="cc-bad">${esc(e.message)}</span>`; }
    }
    $$("[data-tab]", root).forEach((a) => (a.onclick = () => show(a.dataset.tab)));
    $("#live", root).onclick = () => C.bigView(cam);
    $("#save", root).onclick = async () => {
      const b = {};
      ["name", "location", "host", "channel", "rtsp_port", "http_port", "onvif_port", "username", "password", "main_url", "sub_url", "rotate", "enabled", "record_mode", "storage", "record_audio",
        "keep_days", "keep_event_days", "detect", "sensitivity", "detect_sound", "sound_db", "night_from", "night_to", "siren_on_alarm", "light_on_alarm"].forEach((k) => { const x = v(k); if (x !== undefined) b[k] = x; });
      if (b.password === "") delete b.password;
      const nm = $("[name=night_mode]:checked", root); if (nm) b.night_mode = nm.value;
      if (v("min_area") !== undefined) b.min_area = (+v("min_area") || 0.4) / 100;
      if ($("[data-obj]", root)) b.objects = $$("[data-obj]", root).filter((x) => x.checked).map((x) => x.dataset.obj);
      if ($("[data-arm]", root)) b.arm_modes = $$("[data-arm]", root).filter((x) => x.checked).map((x) => x.dataset.arm);
      if ($("[data-al]", root)) b.alarm_on = $$("[data-al]", root).filter((x) => x.checked).map((x) => x.dataset.al);
      if (tab === "record") b.record_hours = hours;
      try {
        cam = (await C.post(`cameras/${cam.id}`, b)).camera;
        if (tab === "detect") { const r = await C.post(`cameras/${cam.id}/zones`, { zones }); zones = r.zones; cam.zones = r.zones; }
        C.toast("Saved — the recorder follows within a few seconds"); show(tab);
      } catch (e) { C.fail(e); }
    };
    show(TABS.some((t) => t[0] === tab) ? tab : "general");
  }

  // ================================================================== storage
  C.storage = async function (root) {
    const KIND = { local: "bi-folder2", disk: "bi-device-hdd", smb: "bi-hdd-network", nfs: "bi-hdd-rack", files: "bi-folder2-open" };
    async function draw() {
      let r; try { r = await C.get("storage"); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const live = r.storage.filter((s) => s.status !== "retired");
      const tot = live.reduce((a, s) => a + s.total, 0), rec = live.reduce((a, s) => a + s.rec_bytes, 0), day = live.reduce((a, s) => a + s.per_day, 0);
      root.innerHTML = `<div class="cc-kpis"><div class="cc-kpi"><small>Space</small><b>${C.size(tot)}</b><span class="small text-muted">${live.length} place${live.length === 1 ? "" : "s"}</span></div>
          <div class="cc-kpi"><small>Recordings</small><b>${C.size(rec)}</b><span class="small text-muted">${live.reduce((a, s) => a + s.segments, 0).toLocaleString()} files</span></div>
          <div class="cc-kpi"><small>Per day</small><b>${day ? C.size(day) : "—"}</b><span class="small text-muted">at the current pace</span></div>
          <div class="cc-kpi"><small>Oldest</small><b>${(live.map((s) => s.oldest).filter(Boolean).sort()[0] && C.date(live.map((s) => s.oldest).filter(Boolean).sort()[0])) || "—"}</b><span class="small text-muted">still kept</span></div></div>
        ${r.storage.map((s) => { const pr = s.total ? s.rec_bytes * 100 / s.total : 0, po = s.total ? s.other_bytes * 100 / s.total : 0, h = s.health || {};
          return `<div class="ehs-card mb-3"><div class="bd"><div class="d-flex gap-2 align-items-center flex-wrap"><i class="bi ${KIND[s.kind]} fs-4" style="color:${esc(s.color)}"></i><b class="fs-6">${esc(s.name)}</b>
            <span class="badge ${s.status === "ok" ? "text-bg-success" : s.status === "full" ? "text-bg-warning" : s.status === "retired" ? "text-bg-secondary" : "text-bg-danger"}">${esc(s.status === "ok" ? "Working" : s.note || s.status)}</span>
            ${s.default ? '<span class="badge text-bg-light">Default</span>' : ""}<span class="small text-muted">${esc(s.kind_label)} · ${esc(s.source || s.path)} · ${s.cameras} camera(s)</span></div>
            <div class="cc-cap-bar"><span style="width:${pr.toFixed(2)}%;background:#0c4da2"></span><span style="width:${po.toFixed(2)}%;background:#b9b5aa"></span></div>
            <div class="small text-muted d-flex gap-3 flex-wrap"><span><i class="bi bi-square-fill" style="color:#0c4da2"></i> Recordings ${C.size(s.rec_bytes)}</span><span><i class="bi bi-square-fill" style="color:#b9b5aa"></i> Other ${C.size(s.other_bytes)}</span>
              <span>Free ${C.size(s.free)}</span>${s.holds_days ? `<span><i class="bi bi-hourglass-split"></i> holds about <b>${s.holds_days} days</b> of recordings at this pace</span>` : ""}
              <span>Oldest overwritten above ${s.max_pct}% full, ${C.size(s.reserve)} always free</span>
              ${h.available ? `<span>Disk health ${h.passed === false ? '<b class="text-danger">FAILING</b>' : "good"}${h.temp ? ` · ${h.temp}°C` : ""}${h.hours ? ` · ${Math.round(h.hours / 24)} days on` : ""}</span>` : ""}</div>
            ${s.status !== "retired" ? `<div class="d-flex gap-2 mt-2 flex-wrap">${!s.default ? `<button class="btn btn-sm btn-light" data-a="default" data-id="${s.id}">Make default</button>` : ""}
              <button class="btn btn-sm btn-light" data-a="check" data-id="${s.id}"><i class="bi bi-arrow-clockwise"></i> Check</button>
              <button class="btn btn-sm btn-light" data-a="edit" data-id="${s.id}"><i class="bi bi-pencil"></i> Limits</button>
              ${!s.default ? `<button class="btn btn-sm btn-outline-danger" data-a="retire" data-id="${s.id}">Remove</button>` : ""}</div>` : ""}</div></div>`; }).join("")}
        <h5 class="fw-bold mt-4 mb-2">Add space for recordings</h5>
        <div class="row g-2">${[["disk", "bi-device-hdd", "A USB or internal disk", "Plugged into the box. It is found by itself."], ["smb", "bi-hdd-network", "A NAS or Windows share", "SMB / CIFS: \\\\server\\share on the network."],
          ["nfs", "bi-hdd-rack", "An NFS share", "A Linux server or NAS export."], ["files", "bi-folder2-open", "A File-server drive", "Share a disk the file server already uses."], ["local", "bi-folder2", "A folder on the box", "Another place on the box's disks."]].map(([k, i, t, s]) =>
          `<div class="col-md-4 col-xl"><button class="btn btn-light w-100 text-start p-3 h-100" data-add="${k}"><i class="bi ${i} fs-4 d-block mb-1"></i><b>${t}</b><div class="small text-muted">${s}</div></button></div>`).join("")}</div>
        <p class="small text-muted mt-3"><i class="bi bi-info-circle"></i> Disks are mounted with <code>nofail</code>: a missing disk never stops the box from starting. When a camera's disk is missing, it records to the default one.</p>`;
      $$("[data-a]", root).forEach((b) => (b.onclick = () => action(b.dataset.a, r.storage.find((s) => s.id === b.dataset.id))));
      $$("[data-add]", root).forEach((b) => (b.onclick = () => add(b.dataset.add)));
    }
    async function action(a, s) {
      try {
        if (a === "edit") return C.modal({ title: esc(s.name), ok: "Save", body: `<label class="form-label">Name</label><input class="form-control mb-2" name="name" value="${esc(s.name)}">
            <label class="form-label">Overwrite the oldest recordings above (% full)</label><input class="form-control mb-2" type="number" name="max_pct" value="${s.max_pct}" min="50" max="99">
            <label class="form-label">Always leave free (GB)</label><input class="form-control" type="number" name="reserve_gb" value="${s.reserve_gb}">`,
          onOk: async (el) => { await C.post(`storage/${s.id}`, { action: "update", name: C.val(el, "name"), max_pct: +C.val(el, "max_pct"), reserve_gb: +C.val(el, "reserve_gb") }); draw(); } });
        if (a === "retire" && !(await C.confirm("Remove this storage?", "It is unmounted and forgotten.", "Remove", true))) return;
        await C.post(`storage/${s.id}`, { action: a }); C.toast("Done"); draw();
      } catch (e) { C.fail(e); }
    }
    async function add(kind) {
      if (kind === "disk") {
        let disks; try { disks = (await C.get("disks")).disks; } catch (e) { return C.fail(e); }
        let pick = null;
        const d = C.modal({ title: "Add a disk for recordings", size: "lg", ok: "Add the disk", body: `${disks.map((x) => `<div class="cc-layer ${x.usable ? "" : "opacity-50"}" data-p="${esc(x.path)}" role="button"><i class="bi bi-device-hdd"></i><b>${esc(x.model || x.path)}</b> ${C.size(x.size)} <span class="small text-muted">${esc(x.path)} ${esc((x.bus || "").toUpperCase())}${x.system ? " · the box runs from it" : x.mounts.length ? " · in use" : ""}</span></div>
            ${x.parts.map((p) => `<div class="cc-layer ms-4 ${p.usable ? "" : "opacity-50"}" data-p="${esc(p.path)}" role="button"><i class="bi bi-pie-chart"></i> ${esc(p.label || p.path)} · ${C.size(p.size)} · ${esc(p.fstype || "no file system")}</div>`).join("")}`).join("") || `<div class="ehs-empty">No disk found. Plug it in and try again.</div>`}
          <div class="row g-2 mt-2"><div class="col-md-6"><label class="form-label">Name</label><input class="form-control" name="name" value="Recordings disk"></div>
          <div class="col-md-6"><label class="form-label">How</label><select class="form-select" name="how"><option value="keep">Use it as it is</option><option value="erase">Erase and prepare it (ext4)</option></select></div>
          <div class="col-12 d-none" id="er"><div class="alert alert-danger small mb-1">Everything on it is deleted. Type its size in GB (<b id="gb">?</b>) to confirm.</div><input class="form-control" name="confirm"></div></div>`,
          onOk: async (el) => { if (!pick) { C.toast("Choose a disk", "error"); return false; }
            const erase = C.val(el, "how") === "erase"; C.toast(erase ? "Preparing the disk…" : "Mounting…");
            await C.post("storage", { kind: "disk", name: C.val(el, "name"), device: pick.path, erase, confirm_size: C.val(el, "confirm") }); draw(); } });
        const all = disks.flatMap((x) => [x, ...x.parts]);
        $$("[data-p]", d.el).forEach((x) => (x.onclick = () => { const p = all.find((y) => y.path === x.dataset.p); if (!p.usable) return; pick = p; $$("[data-p]", d.el).forEach((y) => y.classList.toggle("border-success", y === x)); $("#gb", d.el).textContent = Math.round(p.size / 1e9); }));
        $("[name=how]", d.el).onchange = (e) => $("#er", d.el).classList.toggle("d-none", e.target.value !== "erase");
        return;
      }
      let drives = [];
      if (kind === "files") { try { drives = (await C.get("files-drives")).drives; } catch (e) { return C.fail(e); } }
      C.modal({ title: { smb: "Add a NAS or Windows share", nfs: "Add an NFS share", files: "Use a File-server drive", local: "Add a folder on the box" }[kind], ok: "Add", body: `
        <label class="form-label">Name</label><input class="form-control mb-2" name="name" value="${kind === "smb" || kind === "nfs" ? "NAS" : "Recordings"}">
        ${kind === "smb" ? `<label class="form-label">Share</label><input class="form-control mb-2" name="source" placeholder="//192.168.1.20/cctv"><div class="row g-2"><div class="col-6"><label class="form-label">User</label><input class="form-control" name="username" autocomplete="off"></div>
          <div class="col-6"><label class="form-label">Password</label><input class="form-control" type="password" name="password" autocomplete="new-password"></div><div class="col-6"><label class="form-label">Domain</label><input class="form-control" name="domain"></div>
          <div class="col-6"><label class="form-label">SMB version</label><select class="form-select" name="version"><option>3.0</option><option>2.1</option><option>2.0</option><option>1.0</option></select></div></div>`
        : kind === "nfs" ? `<label class="form-label">Export</label><input class="form-control" name="source" placeholder="192.168.1.20:/volume1/cctv">`
        : kind === "files" ? `<label class="form-label">Drive</label><select class="form-select" name="drive">${drives.map((x) => `<option value="${x.id}">${esc(x.name)} — ${esc(x.kind)}</option>`).join("")}</select>${drives.length ? "" : '<div class="small text-muted mt-1">The file server has no drive yet.</div>'}`
        : `<label class="form-label">Folder (empty = next to the box's data)</label><input class="form-control" name="path" placeholder="/mnt/data/cctv">`}`,
        onOk: async (el) => { const b = { kind }; ["name", "source", "username", "password", "domain", "version", "path", "drive"].forEach((k) => (b[k] = C.val(el, k))); await C.post("storage", b); C.toast("Added"); draw(); } });
    }
    draw();
    C.live(root, draw, { every: 30 });   // space used and free, places going offline
  };

  // ================================================================== arming & alerts
  C.alarms = async function (root, _arg, admin) {
    const me = await C.me();
    async function draw() {
      let a, cams; try { [a, cams] = await Promise.all([C.get("arm"), C.get("cameras").then((r) => r.cameras)]); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      root.innerHTML = `<div class="cc-modes mb-2">${Object.entries(C.MODE).map(([k, [i, l, s]]) => `<div class="cc-mode ${a.mode === k ? "on" : ""} ${k !== "disarmed" ? "armed" : ""}" data-m="${k}"><i class="bi ${i}"></i><b>${l}</b><small>${s}</small></div>`).join("")}</div>
        <div class="small text-muted mb-4">${a.until ? `Set by ${esc(a.changed_by)} until ${C.when(a.until)}, then the schedule takes over.` : a.changed_by ? `Last changed by ${esc(a.changed_by)} ${C.ago(a.changed_at)}.` : ""}
          ${a.scheduled ? ` The schedule asks for <b>${C.MODE[a.scheduled][1]}</b> now.` : ""} · ${a.armed_cameras.length} of ${cams.length} cameras armed now</div>
        <div class="row g-3"><div class="col-xl-7"><div class="ehs-card"><div class="hd"><i class="bi bi-calendar-week"></i> Arm by itself${admin ? `<button class="btn btn-sm btn-light ms-auto" id="addS"><i class="bi bi-plus-lg"></i> Add</button>` : ""}</div><div class="bd" id="sched"></div>
          ${admin ? `<div class="px-3 pb-3"><button class="btn btn-sm btn-success" id="saveS">Save the schedule</button></div>` : ""}</div></div>
          <div class="col-xl-5"><div class="ehs-card"><div class="hd"><i class="bi bi-webcam"></i> Which cameras alarm in which mode</div><div class="bd p-0"><table class="table table-sm mb-0 small align-middle"><thead><tr><th>Camera</th>${["home", "away", "night"].map((m) => `<th class="text-center">${C.MODE[m][1]}</th>`).join("")}<th></th></tr></thead>
            <tbody>${cams.map((c) => `<tr><td><span class="cc-dot ${esc(c.status)} d-inline-block me-1"></span>${esc(c.name)}</td>${["home", "away", "night"].map((m) => `<td class="text-center">${(c.arm_modes || ["away", "night"]).includes(m) ? '<i class="bi bi-check-lg text-success"></i>' : ""}</td>`).join("")}
              <td>${c.armed ? '<span class="badge text-bg-danger">armed</span>' : '<span class="badge text-bg-light">off</span>'}</td></tr>`).join("")}</tbody></table>
            <div class="small text-muted p-2">Change it on each camera (Cameras › Settings › Alarms).</div></div></div></div></div>`;
      $$("[data-m]", root).forEach((el) => (el.onclick = () => setMode(el.dataset.m, a)));
      let rows = a.schedules.slice();
      const drawS = () => {
        $("#sched", root).innerHTML = rows.map((s, i) => `<div class="cc-layer flex-wrap"><input class="form-control form-control-sm" style="width:140px" data-f="name" data-i="${i}" value="${esc(s.name)}" ${admin ? "" : "disabled"}>
          <select class="form-select form-select-sm w-auto" data-f="mode" data-i="${i}" ${admin ? "" : "disabled"}>${["away", "night", "home", "disarmed"].map((m) => `<option value="${m}" ${s.mode === m ? "selected" : ""}>${C.MODE[m][1]}</option>`).join("")}</select>
          <span class="d-flex gap-1">${DAYS.map((d, di) => `<button class="btn btn-sm ${s.days.includes(di) ? "btn-dark" : "btn-light"} px-1" data-day="${di}" data-i="${i}" ${admin ? "" : "disabled"}>${d[0]}</button>`).join("")}</span>
          <input type="time" class="form-control form-control-sm w-auto" data-f="start" data-i="${i}" value="${s.start}" ${admin ? "" : "disabled"}>→<input type="time" class="form-control form-control-sm w-auto" data-f="end" data-i="${i}" value="${s.end}" ${admin ? "" : "disabled"}>
          <label class="form-check mb-0"><input class="form-check-input" type="checkbox" data-f="enabled" data-i="${i}" ${s.enabled ? "checked" : ""} ${admin ? "" : "disabled"}></label>
          ${admin ? `<button class="btn btn-sm btn-link text-danger" data-x="${i}"><i class="bi bi-trash"></i></button>` : ""}</div>`).join("") || `<div class="small text-muted">No schedule: the mode stays as you set it. Add one, e.g. <b>Away</b> on weekdays 19:00 → 07:00.</div>`;
        $$("[data-f]", root).forEach((x) => (x.onchange = () => { const s = rows[+x.dataset.i]; s[x.dataset.f] = x.type === "checkbox" ? x.checked : x.value; }));
        $$("[data-day]", root).forEach((x) => (x.onclick = () => { const s = rows[+x.dataset.i], d = +x.dataset.day; s.days = s.days.includes(d) ? s.days.filter((y) => y !== d) : s.days.concat(d); drawS(); }));
        $$("[data-x]", root).forEach((x) => (x.onclick = () => { rows.splice(+x.dataset.x, 1); drawS(); }));
      };
      drawS();
      if (admin) {
        $("#addS", root).onclick = () => { rows.push({ name: "Nights", mode: "away", days: [0, 1, 2, 3, 4], start: "19:00", end: "07:00", enabled: true }); drawS(); };
        $("#saveS", root).onclick = async () => { try { await C.post("schedules", { schedules: rows }); C.toast("Schedule saved"); draw(); } catch (e) { C.fail(e); } };
      }
    }
    function setMode(m, a) {
      if (!me.can_act) return C.toast("Your account can only watch", "error");
      C.modal({ title: `<i class="bi ${C.MODE[m][0]}"></i> ${C.MODE[m][1]}`, ok: m === "disarmed" ? "Disarm" : "Arm", body: `<label class="form-label">For how long</label>
        <select class="form-select mb-2" name="for"><option value="">Until the schedule changes it</option><option value="60">1 hour</option><option value="240">4 hours</option><option value="720">12 hours</option><option value="1440">24 hours</option></select>
        ${m === "disarmed" && a.pin && !me.admin ? `<label class="form-label">PIN</label><input class="form-control" type="password" inputmode="numeric" name="pin">` : ""}`,
        onOk: async (el) => { const r = await C.post("arm", { mode: m, minutes: C.val(el, "for") || undefined, pin: C.val(el, "pin") }); C.paintMode(r.mode); draw(); } });
    }
    draw();
    C.live(root, draw, { every: 30, edits: true });   // the mode, set from another screen or the schedule
  };

  // ================================================================== settings
  C.settings = async function (root) {
    async function draw() {
      let s; try { s = (await C.get("settings")).settings; } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const eng = s.engine_state || {}, det = s.detection || {};
      const inp = (k, l, type = "number", extra = "") => `<label class="form-label">${l}</label><input class="form-control mb-2" type="${type}" name="${k}" value="${esc(s[k] ?? "")}" ${extra}>`;
      const chk = (k, l) => `<label class="form-check mb-1"><input class="form-check-input" type="checkbox" name="${k}" ${s[k] ? "checked" : ""}> ${l}</label>`;
      root.innerHTML = `<div class="row g-3"><div class="col-xl-6">
        <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-broadcast"></i> Streaming engine (live video)</div><div class="bd small">
          <p>${eng.running ? `<span class="cc-ok"><i class="bi bi-check-circle-fill"></i> go2rtc is running</span> — one connection per camera, live video in browsers (MSE / WebRTC) and the app (HLS).` : eng.available ? `<span class="cc-bad">go2rtc is installed but not running</span> (is the recorder running? Press Apply).` : `<span class="text-warning"><i class="bi bi-exclamation-triangle"></i> Not installed</span> — live view shows a picture every second; recording works anyway.`}
          ${eng.nvr === false ? '<br><span class="cc-bad">The recorder service (ehs-nvr) does not answer — press Apply.</span>' : ""}</p>
          <div class="d-flex gap-2 mb-2"><button class="btn btn-sm btn-dark" id="eng"><i class="bi bi-download"></i> Install / update go2rtc</button><span id="engmsg"></span></div>
          <label class="form-label">Use</label><select class="form-select mb-2" name="engine"><option value="auto">Automatic — go2rtc when installed</option><option value="go2rtc">go2rtc</option><option value="direct">Direct to the cameras (no live video)</option></select>
          ${chk("webrtc", "Lowest-delay live view (WebRTC — UDP/TCP 8555 is opened for the office networks and the phone tunnel at Apply)")}</div></div>
        <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-cpu"></i> Detection</div><div class="bd small">
          <p>Now: ${det.model ? `<b>AI model ${esc(det.model)}</b> (people, vehicles, animals)` : det.hog ? "<b>built-in people finder</b> (OpenCV " + esc(det.opencv_version) + ")" : "<b>shapes</b> (install OpenCV for better people detection)"}.</p>
          ${det.opencv && !det.model ? `<button class="btn btn-sm btn-dark mb-3 d-block" id="model"><i class="bi bi-download"></i> Download the AI model (MobileNet-SSD, 23 MB)</button>` : ""}
          <label class="form-label">Name what moves with</label><select class="form-select mb-2" name="detector"><option value="auto">The best available</option><option value="dnn">The AI model</option><option value="hog">The built-in people finder</option><option value="motion">Motion only</option></select>
          <div class="row g-2"><div class="col-4">${inp("min_confidence", "Least sure (0–1)", "number", 'step="0.05" min="0.2" max="0.95"')}</div><div class="col-4">${inp("detect_fps", "Frames / second", "number", 'min="1" max="15"')}</div><div class="col-4">${inp("detect_width", "Width (px)", "number", 'step="16"')}</div></div></div></div>
        <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-record-circle"></i> Recording</div><div class="bd"><div class="row g-2"><div class="col-4">${inp("pre_seconds", "Keep before (s)")}</div><div class="col-4">${inp("post_seconds", "Keep after (s)")}</div><div class="col-4">${inp("segment_seconds", "File length (s)")}</div></div>
          ${inp("keep_events_days", "Keep events and their pictures (days)")}${chk("privacy_burn", "Burn privacy areas into the recordings (re-encodes those cameras: uses CPU)")}</div></div></div>
        <div class="col-xl-6"><div class="ehs-card mb-3"><div class="hd"><i class="bi bi-bell"></i> Alarms</div><div class="bd">
          <label class="form-label">Send alarms to</label><div class="mb-2">${s.all_channels.map((c) => `<label class="form-check"><input class="form-check-input" type="checkbox" data-ch="${c.id}" ${s.channels.includes(c.id) ? "checked" : ""}> ${esc(c.label)}${c.enabled ? "" : " (off)"}</label>`).join("") || '<span class="small text-muted">No alert channel yet — add Telegram, email or a webhook in <a href="/monitoring/">Monitoring &amp; alerts</a>.</span>'}
          <div class="form-text">None ticked = every working channel. Telegram gets the picture; email gets it attached.</div></div>
          ${chk("alert_snapshot", "Send the picture with each alarm")}${chk("browser_sound", "Sound and pop-up in open CCTV pages")}
          ${inp("alarm_cooldown", "One alarm per camera and kind every (s)")}
          <label class="form-label">PIN to disarm (operators; empty = none)</label><input class="form-control mb-2" type="password" name="pin" placeholder="${s.pin ? "set — type to change" : ""}" autocomplete="new-password"></div></div>
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-stars"></i> AI descriptions</div><div class="bd small">
          <p>${s.ai_ready ? "The AI assistant is ready." : 'Set up the AI assistant first (<a href="/ai/settings/">AI settings</a>) with a model that sees pictures.'} Descriptions make events searchable by anything (“backpack”, “white pickup”).</p>
          <select class="form-select mb-2" name="ai_captions"><option value="off">Off</option><option value="alarms">Alarms only</option><option value="objects">Every person / vehicle event</option></select>${inp("ai_daily_limit", "At most per day")}</div></div>
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-geo-alt"></i> Location and evidence</div><div class="bd"><div class="row g-2"><div class="col-6">${inp("latitude", "Latitude", "number", 'step="0.0001"')}</div><div class="col-6">${inp("longitude", "Longitude", "number", 'step="0.0001"')}</div></div>
          <button class="btn btn-sm btn-link px-0 mb-2" id="geo">Use this browser's location</button>
          ${inp("org_name", "Organisation on evidence reports", "text")}<label class="form-label">Text at the end of every report</label><textarea class="form-control" name="evidence_note" rows="3">${esc(s.evidence_note)}</textarea></div></div></div></div>
        <button class="btn btn-success" id="save"><i class="bi bi-check2"></i> Save</button>`;
      $("[name=engine]", root).value = s.engine; $("[name=detector]", root).value = s.detector; $("[name=ai_captions]", root).value = s.ai_captions;
      $("#save", root).onclick = async () => {
        const b = {};
        ["engine", "webrtc", "detector", "min_confidence", "detect_fps", "detect_width", "pre_seconds", "post_seconds", "segment_seconds", "keep_events_days", "privacy_burn", "alert_snapshot",
          "browser_sound", "alarm_cooldown", "ai_captions", "ai_daily_limit", "latitude", "longitude", "org_name", "evidence_note"].forEach((k) => { const x = C.val(root, k); if (x !== undefined) b[k] = x; });
        const pin = C.val(root, "pin"); if (pin) b.pin = pin;
        b.channels = $$("[data-ch]", root).filter((x) => x.checked).map((x) => x.dataset.ch);
        try { await C.post("settings", b); C.toast("Saved"); draw(); } catch (e) { C.fail(e); }
      };
      $("#eng", root).onclick = async () => { $("#engmsg", root).innerHTML = '<span class="spinner-border spinner-border-sm"></span> Downloading…';
        try { const r = await C.post("engine"); $("#engmsg", root).innerHTML = `<span class="cc-ok">go2rtc ${esc(r.engine.version || "")} installed</span> — live video in a few seconds.`; } catch (e) { $("#engmsg", root).innerHTML = `<span class="cc-bad">${esc(e.message)}</span>`; } };
      const m = $("#model", root); if (m) m.onclick = async () => { m.disabled = true; m.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Downloading…'; try { await C.post("models"); C.toast("AI model installed"); draw(); } catch (e) { C.fail(e); m.disabled = false; } };
      $("#geo", root).onclick = () => navigator.geolocation && navigator.geolocation.getCurrentPosition((p) => { $("[name=latitude]", root).value = p.coords.latitude.toFixed(4); $("[name=longitude]", root).value = p.coords.longitude.toFixed(4); });
    }
    draw();
  };
})();
