/* EasyHotSpot Sense — pages: security desk, incidents, devices, gateways, automations list, attendance, people,
   settings.  Uses the helpers of cctv.js (EHC: requests, dialogs, toasts, live camera tiles). */
(function () {
  "use strict";
  const C = window.EHC;
  const I = (window.EHI = window.EHI || {});
  const { $, $$, esc } = C;
  const API = "/api/v1/iot/";
  I.get = (p) => C.req("GET", API + p);
  I.post = (p, b) => C.req("POST", API + p, b || {});
  I.del = (p) => C.req("DELETE", API + p);
  I.pages = {};
  const MODES = { disarmed: ["bi-shield", "Disarmed"], home: ["bi-house-lock", "Home"], away: ["bi-shield-lock-fill", "Away"], night: ["bi-moon-stars-fill", "Night"] };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  let choicesP = null;
  I.choices = (fresh) => (choicesP = (!fresh && choicesP) || I.get("choices"));
  const hm = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—";
  const ago = (iso) => C.ago(iso);
  const opt = (v, label, sel) => `<option value="${esc(v)}" ${String(sel) === String(v) ? "selected" : ""}>${esc(label)}</option>`;
  const chk = (name, label, on) => `<div class="form-check form-switch"><input class="form-check-input" type="checkbox" name="${name}" id="f_${name}" ${on ? "checked" : ""}><label class="form-check-label" for="f_${name}">${label}</label></div>`;
  const form = (el) => { const o = {}; $$("[name]", el).forEach((x) => { o[x.name] = x.type === "checkbox" ? x.checked : x.multiple ? $$("option:checked", x).map((y) => y.value) : x.value; }); return o; };
  I.form = form;
  // live pages: the data containers morph in place (EHS.paintable) and the page reloads its data within seconds
  // of a change in Sense (EHS.live.watch rides the pulse; the timer is only the safety net)
  I.live = (fn, opt) => {
    opt = Object.assign({ id: "iot-page", every: 30, gap: 2 }, opt);
    if (window.EHS && EHS.live && EHS.live.watch) return EHS.live.watch(opt.topics || "iot", fn, opt);
    return setInterval(() => { if (!document.hidden && !(opt.skip && opt.skip())) fn(); }, opt.every * 1000);
  };
  I.paintable = (root, sels) => { if (window.EHS && EHS.paintable) EHS.paintable(sels.map((x) => root.querySelector(x)).filter(Boolean)); };

  // ------------------------------------------------------------------ page bar + arming
  const TABS = [["/iot/desk/", "bi-display", "Desk"], ["/iot/incidents/", "bi-exclamation-triangle", "Incidents"], ["/iot/devices/", "bi-broadcast-pin", "Devices"],
    ["/iot/attendance/", "bi-fingerprint", "Attendance"]];
  const ADMIN = [["/iot/automations/", "bi-diagram-2", "Automations"], ["/iot/people/", "bi-person-badge", "People"], ["/iot/gateways/", "bi-hdd-network", "Gateways"], ["/iot/settings/", "bi-sliders", "Settings"], ["/iot/lab/", "bi-joystick", "Lab"]];
  I.bar = async function (o) {
    const bar = $("#ioBar"); if (!bar) return;
    const tabs = TABS.concat(o.admin ? ADMIN : []);
    const cur = tabs.slice().sort((a, b) => b[0].length - a[0].length).find((t) => location.pathname.startsWith(t[0]));
    bar.innerHTML = `<div class="io-tabs">${tabs.map((t) => `<a href="${t[0]}" class="${cur && cur[0] === t[0] ? "on" : ""}"><i class="bi ${t[1]}"></i><span class="d-none d-xl-inline">${t[2]}</span></a>`).join("")}</div>
      <span id="ioOpen"></span><div class="io-arm" id="ioArm"></div>`;
    const me = await I.get("me").catch(() => null);
    if (!me) return;
    I.me = me;
    I.paintArm(me.mode);
    if (!me.engine.running && o.admin) bar.insertAdjacentHTML("beforeend", `<span class="badge text-bg-warning" title="The ehs-iot service does not answer: press Apply, or check System › Box health"><i class="bi bi-exclamation-triangle"></i> IoT service not running</span>`);
    document.addEventListener("io-watch", (e) => { I.paintArm(e.detail.mode); I.paintOpen(e.detail.open); });
  };
  I.paintOpen = (n) => { const s = $("#ioOpen"); if (s) s.innerHTML = n ? `<a href="/iot/incidents/?open=1" class="io-badge-open text-decoration-none">${n} open</a>` : ""; };
  I.paintArm = function (mode) {
    const a = $("#ioArm"); if (!a) return;
    a.innerHTML = Object.entries(MODES).map(([k, v]) => `<button data-m="${k}" class="${k === mode ? "on" + (k !== "disarmed" ? " armed" : "") : ""}" title="${v[1]}"><i class="bi ${v[0]}"></i><span class="d-none d-md-inline">${v[1]}</span></button>`).join("");
    $$("button", a).forEach((b) => b.onclick = async () => {
      if (I.me && !I.me.can_act) return C.toast("Your account can only look.", "error");
      const m = b.dataset.m; let pin;
      if (m === "disarmed" && I.me && !I.me.admin && I.me.cctv) { pin = prompt("PIN to disarm"); if (pin === null) return; }
      try { const r = await I.post("arm", { mode: m, pin }); I.paintArm(r.mode); C.toast(`Now ${MODES[r.mode][1]}`); } catch (e) { C.fail(e); }
    });
  };
  I.start = async function (page, root, o) {
    I.opt = o; I.bar(o);
    try { await (I.pages[page] || (() => { root.innerHTML = "Unknown page"; }))(root, o); } catch (e) { root.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
  };

  // ------------------------------------------------------------------ device tiles and the device dialog
  const word = (t, p) => (t.words || {})[p] ?? "";
  const ACTIVE = { contact: "open", occupancy: "movement", state: "on", door: "open", input: "ACTIVE", lock: "unlocked" };
  function tileHtml(t) {
    const active = t.show.some((p) => ACTIVE[p] && word(t, p) === ACTIVE[p]);
    const off = t.online === false;
    return `<div class="io-tile ${t.alarm ? "alarm" : ""} ${active ? "active" : ""} ${off ? "offline" : ""} ${t.reviewed ? "" : "new"}" data-id="${t.id}" data-key="${t.id}">
      <div class="d-flex gap-2 align-items-center"><span class="ic"><i class="bi ${esc(t.icon)}"></i></span>
      <div class="flex-grow-1 min-w-0"><div class="nm" title="${esc(t.name)}">${esc(t.name)}</div><div class="small text-secondary">${esc(t.kind_label)}</div></div></div>
      <div class="vl">${t.show.map((p) => `<span>${esc(p === "battery" ? "🔋" : "")}<b>${esc(word(t, p))}</b></span>`).join("") || '<span class="text-secondary">no reading yet</span>'}</div>
      <div class="tr">${t.cameras.length ? '<i class="bi bi-camera-video" title="Watched by cameras"></i>' : ""}${t.zone !== "info" ? `<i class="bi bi-shield${t.modes.includes(I.me && I.me.mode) ? "-fill-check text-danger" : ""}" title="Alarms in ${esc(t.modes.join(", "))}"></i>` : ""}
        <span class="io-dot ${off ? "bad" : t.online ? "ok" : ""}" title="${off ? "offline" : "last heard " + ago(t.last_seen)}"></span></div>
      ${t.commands.length && I.opt.act ? `<div class="cmd">${t.commands.filter((c) => !["sync", "reboot"].includes(c)).slice(0, 3).map((c) => `<button class="btn btn-light btn-sm" data-cmd="${c}">${esc(c)}</button>`).join("")}</div>` : ""}
    </div>`;
  }
  I.tiles = function (box, things, onOpen) {
    const areas = {};
    things.forEach((t) => (areas[t.area || "No area"] = areas[t.area || "No area"] || []).push(t));
    box.innerHTML = Object.keys(areas).sort().map((a) => `<div class="io-area"><h6><i class="bi bi-geo-alt"></i>${esc(a)} <span class="badge text-bg-light">${areas[a].length}</span></h6>
      <div class="io-tiles">${areas[a].map(tileHtml).join("")}</div></div>`).join("") ||
      `<div class="ehs-empty"><i class="bi bi-broadcast-pin"></i>No devices yet. ${I.opt.admin ? '<a href="/iot/gateways/">Add a gateway</a> — sensors appear by themselves.' : ""}</div>`;
    $$(".io-tile", box).forEach((el) => el.onclick = (e) => {
      const b = e.target.closest("[data-cmd]");
      if (b) { e.stopPropagation(); return I.command(el.dataset.id, b.dataset.cmd); }
      (onOpen || I.thing)(el.dataset.id);
    });
  };
  I.command = async (id, cmd) => {
    try { const r = await I.post(`things/${id}/command`, { command: cmd }); C.toast(r.message || "Sent"); } catch (e) { C.fail(e); }
  };
  I.thing = async function (id) {
    const r = await I.get(`things/${id}`).catch(C.fail); if (!r) return;
    const t = r.thing;
    const d = C.modal({ title: `<i class="bi ${esc(t.icon)}"></i> ${esc(t.name)} <small class="text-secondary fw-normal">${esc(t.area)}</small>`, size: "lg", ok: null, cancel: "Close",
      body: `<div class="row g-3"><div class="col-md-6">
        <table class="table table-sm mb-2">${Object.keys(t.state).map((p) => `<tr><td class="text-secondary">${esc(p)}</td><td><b>${esc(word(t, p))}</b></td><td class="small text-secondary">${t.since[p] ? ago(t.since[p]) : ""}</td></tr>`).join("") || "<tr><td>Nothing heard yet</td></tr>"}</table>
        <div class="small text-secondary mb-2">${esc(t.kind_label)} · ${esc(t.zone_label)} · ${esc(t.gateway_name || "no gateway")} · heard ${esc(ago(t.last_seen) || "never")}</div>
        <div class="d-flex flex-wrap gap-1 mb-2">${I.opt.act ? t.commands.map((c) => `<button class="btn btn-sm btn-outline-primary" data-cmd="${c}">${esc(c)}</button>`).join("") : ""}
          ${I.opt.act && t.zone !== "info" ? `<button class="btn btn-sm btn-light" data-bypass="60" title="Ignore its alarms for an hour (e.g. a window left open)"><i class="bi bi-slash-circle"></i> Bypass 1 h</button>` : ""}
          ${I.opt.admin ? `<a class="btn btn-sm btn-light" href="/iot/devices/?id=${t.id}"><i class="bi bi-pencil"></i> Settings</a>` : ""}</div>
        <div id="ioHist" style="height:150px"></div></div>
        <div class="col-md-6"><div class="small fw-semibold mb-1"><i class="bi bi-camera-video"></i> Cameras that watch it</div><div id="ioCams" class="d-grid gap-2"></div></div></div>`,
      onHide: (el) => $$(".cc-tile", el).forEach((x) => x.player && x.player.stop()) });
    $$("[data-cmd]", d.el).forEach((b) => b.onclick = () => I.command(t.id, b.dataset.cmd));
    const bp = $("[data-bypass]", d.el); if (bp) bp.onclick = () => I.post(`things/${t.id}`, { bypass_minutes: 60 }).then(() => C.toast("Bypassed for an hour")).catch(C.fail);
    const cams = $("#ioCams", d.el);
    if (!(t.watched_by || []).length) cams.innerHTML = `<div class="text-secondary small">${I.me && I.me.cctv ? "None found: link cameras in its settings, put it on a floor plan, or give it the same area as a camera group." : "The CCTV module is off."}</div>`;
    for (const c of (t.watched_by || []).slice(0, 2)) {
      try { const cr = await C.get(`cameras/${c.id}`); cams.appendChild(C.tile(cr.camera, { actions: ["full", "light", "siren"] })); } catch (e) { cams.insertAdjacentHTML("beforeend", `<div>${esc(c.name)}</div>`); }
    }
    const num = Object.keys(t.state).find((p) => typeof t.state[p] === "number" && p !== "battery");
    const h = await I.get(`things/${t.id}/readings?hours=24${num ? "&prop=" + num : ""}`).catch(() => null);
    const hist = $("#ioHist", d.el);
    if (!h || !h.readings.length) { hist.innerHTML = '<div class="small text-secondary">No history in the last 24 hours.</div>'; return; }
    if (num && window.EHS && EHS.chart) EHS.chart(hist, [{ name: num, points: h.readings.map((x) => [new Date(x.at).getTime() / 1000, +x.value]) }], { time: true, height: 150 });
    else hist.innerHTML = `<div class="small" style="max-height:150px;overflow:auto">${h.readings.slice(-40).reverse().map((x) => `<div><span class="text-secondary">${C.when(x.at)}</span> ${esc(x.prop)}: <b>${esc(x.word)}</b></div>`).join("")}</div>`;
  };

  // ------------------------------------------------------------------ incidents
  function incHtml(i) {
    const pic = (i.pictures || [])[0];
    return `<div class="io-inc ${i.level} ${i.ack ? "" : "open"}" data-id="${i.id}" data-key="${i.id}"><span class="lv"></span>
      ${pic ? `<img class="pic" src="${pic.url}" loading="lazy" alt="">` : ""}
      <div class="flex-grow-1 min-w-0"><div class="t">${esc(i.title)}</div>
      <div class="s">${C.when(i.at)}${i.area ? " · " + esc(i.area) : ""}${i.cameras.length ? ` · <i class="bi bi-camera-video"></i> ${i.cameras.length}` : ""}${i.rule ? " · " + esc(i.rule) : ""}</div>
      <div class="s">${i.ack ? `<i class="bi bi-check2"></i> ${esc(i.ack_by)} ${ago(i.ack)}` : '<span class="text-danger fw-semibold">not seen yet</span>'}</div></div></div>`;
  }
  I.incident = async function (id) {
    const r = await I.get(`incidents/${id}`).catch(C.fail); if (!r) return;
    const i = r.incident;
    const d = C.modal({ title: esc(i.title), size: "xl", ok: !i.ack && I.opt.act ? "Seen — acknowledge" : null, cancel: "Close",
      body: `<div class="small text-secondary mb-2">${C.when(i.at)} · ${esc(i.level)} · ${esc(i.source)}${i.area ? " · " + esc(i.area) : ""}${i.rule ? " · automation: " + esc(i.rule) : ""}</div>
        ${i.detail ? `<p>${esc(i.detail)}</p>` : ""}
        <div class="row g-2 mb-2">${i.pictures.map((p) => `<div class="col-md-6"><a href="${p.url}" target="_blank"><img src="${p.url}" class="img-fluid rounded" alt=""></a><div class="small text-secondary">${esc(p.camera)} · ${C.time(p.at)}</div></div>`).join("")}</div>
        ${i.cameras.length ? `<div class="small fw-semibold"><i class="bi bi-broadcast"></i> Live now</div><div class="row g-2 mb-2" id="ioLive"></div>
          <a class="btn btn-sm btn-light mb-2" href="/cctv/playback/?cameras=${i.cameras.map((c) => c.id).join(",")}&t=${new Date(i.at).getTime() - 15000}"><i class="bi bi-collection-play"></i> Play back from 15 s before</a>` : ""}
        <label class="form-label small fw-semibold">Note</label><textarea class="form-control" rows="2" name="note" ${I.opt.act ? "" : "disabled"}>${esc(i.note)}</textarea>
        ${i.ack ? `<div class="small mt-2"><i class="bi bi-check2-circle text-success"></i> Seen by ${esc(i.ack_by)} ${C.when(i.ack)}</div>` : ""}
        ${i.delivered.length ? `<div class="small text-secondary mt-1">Sent to: ${esc(i.delivered.join(", "))}</div>` : ""}`,
      onOk: (el) => I.post(`incidents/${i.id}`, { action: "ack", note: $("[name=note]", el).value }).then(() => { C.toast("Acknowledged"); I.reload && I.reload(); }),
      onHide: (el) => { $$(".cc-tile", el).forEach((x) => x.player && x.player.stop()); if (I.opt.act && $("[name=note]", el).value !== i.note) I.post(`incidents/${i.id}`, { action: "note", note: $("[name=note]", el).value }); } });
    const live = $("#ioLive", d.el);
    if (live) for (const c of i.cameras.slice(0, 4)) {
      const col = document.createElement("div"); col.className = "col-md-6"; live.appendChild(col);
      C.get(`cameras/${c.id}`).then((cr) => col.appendChild(C.tile(cr.camera, { actions: ["full", "siren", "light", "talk", "ptz"] }))).catch(() => { col.textContent = c.name; });
    }
  };
  I.pages.incidents = async function (root) {
    const q = new URLSearchParams(location.search);
    let open = q.get("open") === "1", page = 1;
    root.innerHTML = `<div class="d-flex gap-2 mb-3 flex-wrap"><div class="btn-group"><button class="btn btn-sm ${open ? "btn-light" : "btn-dark"}" data-f="0">All</button><button class="btn btn-sm ${open ? "btn-dark" : "btn-light"}" data-f="1">Not seen yet</button></div>
      <input class="form-control form-control-sm" style="max-width:260px" placeholder="Search title, area…" id="ioQ">
      ${I.opt.act ? `<button class="btn btn-sm btn-outline-danger ms-auto" id="ioAckAll"><i class="bi bi-check2-all"></i> All seen</button>
        <button class="btn btn-sm btn-danger" id="ioManual"><i class="bi bi-megaphone"></i> Raise an alarm</button>` : ""}</div>
      <div class="io-feed" id="ioList"></div><div class="text-center mt-3"><button class="btn btn-light btn-sm d-none" id="ioMore">More</button></div>`;
    I.paintable(root, ["#ioList"]);
    const load = async (more) => {
      page = more ? page + 1 : 1;
      const r = await I.get(`incidents?page=${page}&open=${open ? 1 : 0}&q=${encodeURIComponent($("#ioQ").value)}`);
      const list = $("#ioList");
      const html = r.incidents.map(incHtml).join("");
      if (more) list.insertAdjacentHTML("beforeend", html); else list.innerHTML = html || '<div class="ehs-empty"><i class="bi bi-emoji-smile"></i>No incidents.</div>';
      $("#ioMore").classList.toggle("d-none", page * 50 >= r.total);
      $$(".io-inc", list).forEach((el) => el.onclick = () => I.incident(el.dataset.id));
    };
    I.reload = () => load();
    $$("[data-f]", root).forEach((b) => b.onclick = () => { open = b.dataset.f === "1"; $$("[data-f]", root).forEach((x) => x.className = "btn btn-sm " + (x === b ? "btn-dark" : "btn-light")); load(); });
    $("#ioQ").oninput = () => { clearTimeout(I._t); I._t = setTimeout(load, 300); };
    $("#ioMore").onclick = () => load(true);
    const aa = $("#ioAckAll"); if (aa) aa.onclick = async () => { if (await C.confirm("Mark every incident as seen?", "", "Yes")) { await I.post("incidents", { action: "ack_all" }); load(); } };
    const mn = $("#ioManual"); if (mn) mn.onclick = async () => {
      const ch = await I.choices();
      C.modal({ title: "Raise an alarm", ok: "Raise it", danger: true, body: `<label class="form-label">What</label><input class="form-control mb-2" name="title" value="Manual alarm">
        <label class="form-label">Cameras to bring up</label><select class="form-select mb-2" name="cameras" multiple size="6">${ch.cameras.map((c) => opt(c.id, c.name + (c.location ? " · " + c.location : ""))).join("")}</select>
        ${chk("takeover", "Fill every screen", false)}`,
        onOk: (el) => I.post("incidents", { action: "manual", ...form(el) }).then(() => load()) });
    };
    document.addEventListener("io-watch", (e) => { if (e.detail.new.length) load(); });
    await load();
    I.live(() => load(), { every: 30, skip: () => page > 1 });   // a reader paging through "More" is left alone
    if (q.get("id")) I.incident(q.get("id"));
  };

  // ------------------------------------------------------------------ the security desk
  I.pages.desk = async function (root, o) {
    root.innerHTML = `<div class="io-desk"><div>
        <div class="d-flex gap-2 mb-2 align-items-center"><div class="btn-group" id="ioView"><button class="btn btn-sm btn-dark" data-v="tiles"><i class="bi bi-grid-3x3-gap"></i> Devices</button><button class="btn btn-sm btn-light" data-v="plan"><i class="bi bi-map"></i> Floor plan</button></div>
          <select class="form-select form-select-sm d-none" id="ioPlanSel" style="max-width:220px"></select>
          ${o.admin ? `<button class="btn btn-sm btn-light d-none" id="ioPlace"><i class="bi bi-pin-map"></i> Place devices</button>` : ""}
          <span class="ms-auto small text-secondary" id="ioNew"></span></div>
        <div id="ioMain"></div></div>
      <div><div class="ehs-card mb-3"><div class="hd"><i class="bi bi-hand-index"></i> Quick actions</div><div class="bd"><div class="io-buttons" id="ioBtns"></div></div></div>
        <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-exclamation-triangle"></i> Incidents <a href="/iot/incidents/" class="ms-auto small fw-normal">All</a></div><div class="bd"><div class="io-feed" id="ioFeed"></div></div></div>
        <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-people"></i> In the building <span class="ms-auto small fw-normal" id="ioAtt"></span></div><div class="bd"><div class="io-here" id="ioHere"></div></div></div>
        <div class="ehs-card"><div class="hd"><i class="bi bi-hdd-network"></i> Gateways</div><div class="bd small" id="ioGws"></div></div></div></div>`;
    I.paintable(root, ["#ioMain", "#ioNew", "#ioFeed", "#ioBtns", "#ioHere", "#ioGws"]);
    let view = "tiles", data = null, plan = null, placing = null;
    const paint = () => {
      if (!data) return;
      const main = $("#ioMain");
      if (view === "tiles") I.tiles(main, data.things);
      else drawPlan(main);
      $("#ioNew").innerHTML = data.new_things && o.admin ? `<a href="/iot/devices/?new=1"><i class="bi bi-stars"></i> ${data.new_things} new device(s) found</a>` : "";
      $("#ioFeed").innerHTML = data.incidents.slice(0, 8).map(incHtml).join("") || '<div class="text-secondary small">Nothing has happened.</div>';
      $$("#ioFeed .io-inc").forEach((el) => el.onclick = () => I.incident(el.dataset.id));
      $("#ioBtns").innerHTML = data.buttons.map((b) => `<button class="btn btn-outline-dark" data-r="${b.rule}" data-n="${b.node}"><i class="bi ${esc(b.icon)}"></i> ${esc(b.label)}</button>`).join("") +
        (o.act ? `<button class="btn btn-outline-danger" id="ioPanic"><i class="bi bi-exclamation-octagon"></i> Alarm: show all cameras</button>` : "") ||
        '<span class="small text-secondary">Add a “button on the desk” to an automation.</span>';
      $$("#ioBtns [data-r]").forEach((b) => b.onclick = () => I.post("press", { rule: b.dataset.r, node: b.dataset.n }).then(() => C.toast("Done")).catch(C.fail));
      const pn = $("#ioPanic"); if (pn) pn.onclick = async () => { if (await C.confirm("Raise an alarm on every screen?", "All the cameras come up and the alert is sent.", "Raise", true)) { const ch = await I.choices(); I.post("incidents", { action: "manual", title: "Alarm raised from the desk", cameras: ch.cameras.slice(0, 4).map((c) => c.id) }); } };
      const a = data.attendance;
      $("#ioAtt").textContent = `${a.in_now} in · ${a.late} late · ${a.absent} absent`;
      $("#ioHere").innerHTML = data.here.map((h) => `<span>${esc(h.name)}</span>`).join("") || '<span class="bg-light text-secondary">Nobody clocked in</span>';
      $("#ioGws").innerHTML = data.gateways.map((g) => `<div class="d-flex gap-2 align-items-center mb-1"><span class="io-dot ${g.status === "ok" ? "ok" : g.status === "error" ? "bad" : "warn"}"></span>${esc(g.name)}<span class="text-secondary ms-auto text-truncate" style="max-width:150px" title="${esc(g.status_note)}">${esc(g.status_note || g.status)}</span></div>`).join("") || (o.admin ? '<a href="/iot/gateways/">Add a gateway</a>' : "None");
      const sel = $("#ioPlanSel");
      if (data.plans.length && !sel.options.length) { sel.innerHTML = data.plans.map((p) => opt(p.id, p.name)).join(""); }
    };
    function drawPlan(main) {
      const p = data.plans.find((x) => x.id === $("#ioPlanSel").value) || data.plans[0];
      if (!p) { main.innerHTML = `<div class="ehs-empty"><i class="bi bi-map"></i>No floor plans yet. ${o.admin ? 'Upload one in <a href="/cctv/plans/">CCTV › Floor plans</a>, put the cameras on it, then place the devices here.' : ""}</div>`; return; }
      plan = p;
      const things = data.things.filter((t) => t.plan === p.id && t.x != null);
      const asp = p.height && p.width ? p.height / p.width : 0.62;
      const cones = p.cameras.map((c) => {
        const r = c.range * 100, a0 = (c.angle - c.fov / 2) * Math.PI / 180, a1 = (c.angle + c.fov / 2) * Math.PI / 180;
        const x = c.x * 100, y = c.y * 100 * asp;
        return `<path d="M${x},${y} L${x + r * Math.cos(a0)},${y + r * Math.sin(a0)} A${r},${r} 0 0,1 ${x + r * Math.cos(a1)},${y + r * Math.sin(a1)} Z" fill="rgba(12,77,162,.12)" stroke="rgba(12,77,162,.35)" stroke-width=".2"/>`;
      }).join("");
      const camName = (id) => ((I._cams || []).find((c) => c.id === id) || {}).name || "Camera";
      main.innerHTML = `<div class="io-plan ${placing ? "placing" : ""}" id="ioPlan">${p.image ? `<img src="${p.image}" alt="">` : `<div style="aspect-ratio:${1 / asp}"></div>`}
        <svg class="cones" viewBox="0 0 100 ${100 * asp}" preserveAspectRatio="none">${cones}</svg>
        ${p.cameras.map((c) => `<div class="pin cam" style="left:${c.x * 100}%;top:${c.y * 100}%" data-cam="${c.camera}"><i class="bi bi-camera-video"></i><span class="lb">${esc(camName(c.camera))}</span></div>`).join("")}
        ${things.map((t) => `<div class="pin ${t.alarm ? "alarm" : t.show.some((x) => ACTIVE[x] && word(t, x) === ACTIVE[x]) ? "active" : ""}" style="left:${t.x * 100}%;top:${t.y * 100}%" data-id="${t.id}" data-key="${t.id}" title="${esc(t.name)}"><i class="bi ${esc(t.icon)}"></i><span class="lb">${esc(t.name)}${t.show[0] ? " · " + esc(word(t, t.show[0])) : ""}</span></div>`).join("")}</div>
        ${placing ? `<div class="small mt-2 text-primary"><i class="bi bi-cursor"></i> Click where <b>${esc(placing.name)}</b> is. <a href="#" id="ioPlaceStop">Stop</a></div>` : ""}`;
      $$("#ioPlan .pin[data-id]").forEach((el) => el.onclick = (e) => { e.stopPropagation(); I.thing(el.dataset.id); });
      $$("#ioPlan .pin.cam").forEach((el) => el.onclick = async (e) => {
        e.stopPropagation();
        const cr = await C.get(`cameras/${el.dataset.cam}`).catch(C.fail); if (!cr) return;
        const d = C.modal({ title: esc(cr.camera.name), size: "lg", ok: null, cancel: "Close", body: '<div id="ioOne"></div>', onHide: (x) => $$(".cc-tile", x).forEach((t) => t.player.stop()) });
        $("#ioOne", d.el).appendChild(C.tile(cr.camera, { sub: false, big: true, actions: ["full", "snap", "ptz", "talk", "light", "siren", "sound"] }));
      });
      const pl = $("#ioPlan");
      pl.onclick = async (e) => {
        if (!placing) return;
        const r = pl.getBoundingClientRect();
        const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
        try { await I.post(`things/${placing.id}`, { plan: p.id, x, y }); C.toast(`${placing.name} placed`); placing = null; refresh(); } catch (er) { C.fail(er); }
      };
      const st = $("#ioPlaceStop"); if (st) st.onclick = (e) => { e.preventDefault(); placing = null; drawPlan(main); };
    }
    const refresh = async () => { try { data = await I.get("desk"); paint(); } catch (e) { /* keep the last picture */ } };
    $$("#ioView button").forEach((b) => b.onclick = () => {
      view = b.dataset.v; $$("#ioView button").forEach((x) => x.className = "btn btn-sm " + (x === b ? "btn-dark" : "btn-light"));
      $("#ioPlanSel").classList.toggle("d-none", view !== "plan"); const pb = $("#ioPlace"); if (pb) pb.classList.toggle("d-none", view !== "plan");
      paint();
    });
    $("#ioPlanSel").onchange = paint;
    const pb = $("#ioPlace");
    if (pb) pb.onclick = () => C.modal({ title: "Place a device on the plan", ok: "Place it",
      body: `<select class="form-select" name="t">${data.things.map((t) => opt(t.id, `${t.name}${t.area ? " · " + t.area : ""}${t.plan ? " (placed)" : ""}`)).join("")}</select>
        <div class="small text-secondary mt-2">Then click on the plan where it is. The box finds the cameras whose view covers it: those come up when it trips.</div>`,
      onOk: (el) => { const id = $("[name=t]", el).value; placing = data.things.find((t) => t.id === id); paint(); } });
    if (I.me === undefined) await new Promise((r) => setTimeout(r, 300));
    I.choices().then((ch) => { I._cams = ch.cameras; });
    await refresh();
    I.live(refresh, { every: 10, gap: 2, skip: () => !!placing });   // a door opening shows within ~3 s
    document.addEventListener("io-watch", (e) => { if (e.detail.new.length) refresh(); });
  };

  // ------------------------------------------------------------------ devices
  I.pages.devices = async function (root, o) {
    const q = new URLSearchParams(location.search);
    root.innerHTML = `<div id="ioNewBox"></div><div class="d-flex gap-2 mb-2 flex-wrap"><input class="form-control form-control-sm" style="max-width:240px" placeholder="Search…" id="ioQ">
      <select class="form-select form-select-sm" style="max-width:200px" id="ioKind"><option value="">Every kind</option></select>
      ${o.admin ? `<button class="btn btn-sm btn-primary ms-auto" id="ioAdd"><i class="bi bi-plus-lg"></i> Add a device by hand</button>` : ""}</div>
      <div class="ehs-card"><div class="table-responsive"><table class="table table-hover align-middle mb-0 small"><thead><tr><th></th><th>Name</th><th>Area</th><th>Now</th><th>Alarms</th><th>Gateway</th><th>Heard</th></tr></thead><tbody id="ioRows"></tbody></table></div></div>`;
    I.paintable(root, ["#ioNewBox", "#ioRows"]);
    let all = [], meta = null;
    const load = async () => {
      const r = await I.get("things"); all = r.things; meta = r;
      if ($("#ioKind").options.length < 2) $("#ioKind").insertAdjacentHTML("beforeend", r.kinds.map((k) => opt(k.key, k.label)).join(""));
      const nw = all.filter((t) => !t.reviewed);
      $("#ioNewBox").innerHTML = nw.length && o.admin ? `<div class="ehs-card mb-3" style="border-color:var(--ehs-blue)"><div class="hd"><i class="bi bi-stars text-primary"></i> Found by themselves — name them and say where they are</div>
        <div class="bd"><div class="io-tiles">${nw.map(tileHtml).join("")}</div></div></div>` : "";
      $$("#ioNewBox .io-tile").forEach((el) => el.onclick = () => edit(el.dataset.id, true));
      paint();
    };
    const paint = () => {
      const w = $("#ioQ").value.toLowerCase(), k = $("#ioKind").value;
      const rows = all.filter((t) => t.reviewed && (!k || t.kind === k) && (!w || (t.name + " " + t.area + " " + t.gateway_name).toLowerCase().includes(w)));
      $("#ioRows").innerHTML = rows.map((t) => `<tr data-id="${t.id}" data-key="${t.id}" style="cursor:pointer" class="${t.enabled ? "" : "text-secondary"}"><td><i class="bi ${esc(t.icon)} fs-5 ${t.alarm ? "text-danger" : ""}"></i></td>
        <td><b>${esc(t.name)}</b><div class="text-secondary">${esc(t.kind_label)}</div></td><td>${esc(t.area)}</td>
        <td>${t.show.map((p) => esc(word(t, p))).join(" · ")}</td><td>${t.zone === "info" ? '<span class="text-secondary">—</span>' : esc(t.modes.join(", "))}${t.cameras.length ? ` <i class="bi bi-camera-video" title="${t.cameras.length} camera(s) linked"></i>` : ""}</td>
        <td>${esc(t.gateway_name)}</td><td><span class="io-dot ${t.online === false ? "bad" : t.online ? "ok" : ""}"></span> ${esc(ago(t.last_seen) || "never")}</td></tr>`).join("") ||
        '<tr><td colspan="7" class="text-center text-secondary py-4">No devices.</td></tr>';
      $$("#ioRows tr[data-id]").forEach((tr) => tr.onclick = () => o.admin ? edit(tr.dataset.id) : I.thing(tr.dataset.id));
    };
    async function edit(id, accept) {
      const [r, ch] = await Promise.all([id ? I.get(`things/${id}`) : Promise.resolve({ thing: { name: "", kind: "sensor", zone: "info", cameras: [], config: {}, arm_modes: [], area: "", enabled: true, state: {}, info: {} } }), I.choices(true)]);
      const t = r.thing;
      const d = C.modal({ title: id ? (accept ? `New device: ${esc(t.name)}` : esc(t.name)) : "Add a device", size: "lg", ok: accept ? "Accept" : "Save",
        body: `<div class="row g-2">
          <div class="col-md-6"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(t.name)}"></div>
          <div class="col-md-6"><label class="form-label">Area / room</label><input class="form-control" name="area" value="${esc(t.area)}" list="ioAreas" placeholder="Main gate, Server room…"><datalist id="ioAreas">${ch.areas.concat(ch.cameras.map((c) => c.location)).filter((v, i, a) => v && a.indexOf(v) === i).map((a) => `<option value="${esc(a)}">`).join("")}</datalist></div>
          <div class="col-md-6"><label class="form-label">What it is</label><select class="form-select" name="kind">${meta.kinds.map((k) => opt(k.key, k.label, t.kind)).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">How it alarms</label><select class="form-select" name="zone">${meta.zones.map(([k, l]) => opt(k, l, accept && t.zone === "info" ? (meta.kinds.find((x) => x.key === t.kind) || {}).zone : t.zone)).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">Cameras that watch it <span class="text-secondary small">(none = found from the floor plan / area)</span></label>
            <select class="form-select" name="cameras" multiple size="5">${ch.cameras.map((c) => `<option value="${c.id}" ${t.cameras.includes(c.id) ? "selected" : ""}>${esc(c.name)}${c.location ? " · " + esc(c.location) : ""}</option>`).join("")}</select>
            ${t.watched_by ? `<div class="small text-secondary mt-1">Now: ${t.watched_by.map((c) => esc(c.name)).join(", ") || "none found"}</div>` : ""}</div>
          <div class="col-md-6"><label class="form-label">Alarm in these modes <span class="text-secondary small">(empty = by its zone)</span></label>
            <div class="d-flex flex-wrap gap-2 mb-2">${["home", "away", "night"].map((m) => `<label class="form-check"><input type="checkbox" class="form-check-input" data-mode="${m}" ${t.arm_modes.includes(m) ? "checked" : ""}> ${m}</label>`).join("")}</div>
            <label class="form-label">PTZ preset to turn to on an alarm</label><input class="form-control mb-2" name="ptz_preset" value="${esc(t.ptz_preset || "")}" placeholder="e.g. 3 or Gate">
            ${chk("chime", "Chime on open screens when it opens", t.chime)}${chk("enabled", "Turned on", t.enabled !== false)}</div>
          <div class="col-12"><details><summary class="small">Advanced: how it is read and commanded</summary>
            <div class="small text-secondary my-1">Webhook devices: <code>{"command_url": "http://esp32.local/relay?cmd={cmd}"}</code> · MQTT: <code>{"command_topic": "home/gate/set", "commands": {"open": "1"}}</code> · Modbus: <code>{"coil": 3, "unit": 1}</code></div>
            <textarea class="form-control mono small" rows="3" name="config_json">${esc(JSON.stringify(Object.fromEntries(Object.entries(t.config || {}).filter(([k]) => !["ha", "ATTLOGStamp", "OPERLOGStamp"].includes(k))), null, 1))}</textarea>
            ${t.ext_id ? `<div class="small text-secondary mt-1">Id on the gateway: <code>${esc(t.ext_id)}</code>${t.info && Object.keys(t.info).length ? " · " + esc(Object.entries(t.info).filter(([k, v]) => typeof v !== "object" && v).map(([k, v]) => `${k}: ${v}`).join(" · ")) : ""}</div>` : ""}
          </details></div></div>
          ${id ? `<button class="btn btn-sm btn-outline-danger mt-3" data-del><i class="bi bi-trash"></i> Forget this device</button>` : ""}`,
        onOk: async (el) => {
          const f = form(el);
          let cfg = {};
          try { cfg = JSON.parse(f.config_json || "{}"); } catch (e) { throw new Error("The advanced settings are not valid JSON."); }
          const body = { name: f.name, area: f.area, kind: f.kind, zone: f.zone, cameras: f.cameras, chime: f.chime, enabled: f.enabled, ptz_preset: f.ptz_preset,
            arm_modes: $$("[data-mode]", el).filter((x) => x.checked).map((x) => x.dataset.mode), config: cfg, accept: !!accept, reviewed: true };
          await (id ? I.post(`things/${id}`, body) : I.post("things", body));
          C.toast("Saved"); load();
        } });
      const del = $("[data-del]", d.el);
      if (del) del.onclick = async () => { if (await C.confirm("Forget this device?", "Its history goes too. If it still reports, it will be found again.", "Forget", true)) { await I.del(`things/${id}`); d.close(); load(); } };
    }
    $("#ioQ").oninput = paint; $("#ioKind").onchange = paint;
    const add = $("#ioAdd"); if (add) add.onclick = () => edit(null);
    await load();
    I.live(load, { every: 20 });   // readings, online dots and newly found devices
    if (q.get("id")) (o.admin ? edit : I.thing)(q.get("id"));
  };

  // ------------------------------------------------------------------ gateways
  I.pages.gateways = async function (root) {
    root.innerHTML = `<div class="d-flex mb-3"><button class="btn btn-primary ms-auto" id="ioAdd"><i class="bi bi-plus-lg"></i> Add a gateway</button></div><div class="io-gw" id="ioGw"></div>`;
    I.paintable(root, ["#ioGw"]);
    let meta;
    const load = async () => {
      meta = await I.get("gateways");
      $("#ioGw").innerHTML = meta.gateways.map((g) => `<div class="ehs-card" data-id="${g.id}" data-key="${g.id}"><div class="d-flex gap-2 align-items-center mb-1"><i class="bi ${esc(g.icon)} fs-4 text-success"></i><b>${esc(g.name)}</b>
          <span class="ms-auto io-dot ${!g.enabled ? "" : g.status === "ok" ? "ok" : g.status === "error" ? "bad" : "warn"}"></span></div>
          <div class="small text-secondary">${esc(g.kind_label)}</div><div class="small mt-1">${esc(g.enabled ? g.status_note || g.status : "Turned off")}</div>
          <div class="small text-secondary mt-1">${g.things || 0} device(s)${g.host ? " · " + esc(g.host) : ""}${g.last_seen ? " · " + esc(ago(g.last_seen)) : ""}</div></div>`).join("") ||
        `<div class="ehs-empty"><i class="bi bi-hdd-network"></i>No gateways yet. Add the box's MQTT broker for Zigbee / Tasmota / Shelly / ESPHome, your door controllers, attendance machines, Tuya account…</div>`;
      $$("#ioGw [data-id]").forEach((el) => el.onclick = () => open(el.dataset.id));
    };
    const fields = (k, g) => {
      g = g || { config: {} }; const c = g.config || {};
      const F = {
        host: `<div class="col-md-8"><label class="form-label">Address</label><input class="form-control" name="host" value="${esc(g.host || "")}" placeholder="${k === "mqtt" ? "empty = the box's own broker" : "192.168.1.64"}"></div>`,
        port: `<div class="col-md-4"><label class="form-label">Port</label><input class="form-control" name="port" value="${esc(g.port || "")}" placeholder="${{ mqtt: 1883, modbus: 502 }[k] || 80}"></div>`,
        username: `<div class="col-md-6"><label class="form-label">User name</label><input class="form-control" name="username" value="${esc(g.username || "")}" autocomplete="off"></div>`,
        password: `<div class="col-md-6"><label class="form-label">Password</label><input class="form-control" type="password" name="password" placeholder="${g.has_password ? "(kept)" : ""}" autocomplete="new-password"></div>`,
        topics: `<div class="col-12"><label class="form-label">More topics to listen to (one per line)</label><textarea class="form-control mono small" rows="2" name="c_topics">${esc(c.topics || "")}</textarea></div>`,
        flavours: `<div class="col-12"><label class="form-label">Understand</label><div class="d-flex flex-wrap gap-3">${meta.flavours.map(([v, l]) => `<label class="form-check"><input class="form-check-input" type="checkbox" data-flav="${v}" ${!c.flavours || c.flavours.includes(v) ? "checked" : ""}> ${l}</label>`).join("")}</div></div>`,
        doors: `<div class="col-12">${chk("c_attendance", "Count granted people as attendance punches", c.attendance !== false)}</div>`,
        allow_from: `<div class="col-12"><label class="form-label">Only from these networks (empty = any)</label><input class="form-control" name="c_allow_from" value="${esc(c.allow_from || "")}" placeholder="192.168.10.0/24"></div>`,
        auto_accept: `<div class="col-12">${chk("c_auto_accept", "Accept new machines without asking", !!c.auto_accept)}${chk("c_import_users", "Learn the staff typed on the machines", c.import_users !== false)}</div>`,
        interval: `<div class="col-md-4"><label class="form-label">Read every (s)</label><input class="form-control" name="c_interval" value="${esc(c.interval || "")}" placeholder="${k === "tuya" ? 15 : k === "modbus" ? 10 : 5}"></div>`,
        region: `<div class="col-md-4"><label class="form-label">Data centre</label><select class="form-select" name="c_region">${meta.regions.map((r) => opt(r, r === "custom" ? "Test cloud (Device Lab)" : r.toUpperCase(), c.region || "eu")).join("")}</select></div>
          <div class="col-md-8"><label class="form-label">Test cloud address <span class="text-secondary">(custom only)</span></label><input class="form-control" name="c_base_url" value="${esc(c.base_url || "")}" placeholder="http://192.168.10.50:8099"></div>`,
        comm_key: `<div class="col-md-4"><label class="form-label">Comm Key</label><input class="form-control" name="c_comm_key" value="${esc(c.comm_key || "")}" placeholder="0 = none"></div>`,
        area: `<div class="col-md-8"><label class="form-label">Area</label><input class="form-control" name="c_area" value="${esc(c.area || "")}" placeholder="Reception"></div>`,
        access_id: `<div class="col-md-8"><label class="form-label">Access ID</label><input class="form-control" name="c_access_id" value="${esc(c.access_id || "")}"></div>`,
        access_secret: `<div class="col-12"><label class="form-label">Access Secret</label><input class="form-control" type="password" name="c_access_secret" placeholder="${g.has_password ? "(kept)" : ""}"></div>`,
        registers: `<div class="col-12"><label class="form-label">Meter</label><select class="form-select mb-1" data-preset><option value="">Fill in from a known meter…</option>${Object.keys(meta.modbus_presets || {}).map((k) => opt(k, k)).join("")}</select>
          <label class="form-label">Registers (JSON list)</label><textarea class="form-control mono small" rows="4" name="c_registers">${esc(JSON.stringify(c.registers || [{ thing: "Generator", unit: 1, fc: 3, address: 0, type: "u16", scale: 0.1, prop: "voltage" }], null, 1))}</textarea></div>`,
      };
      const list = (meta.kinds.find((x) => x.key === k) || {}).fields || [];
      let out = list.map((f) => F[f] || "").join("");
      if (k === "shelly") out = `<div class="col-12"><label class="form-label">Shelly addresses (one per line)</label><textarea class="form-control" rows="3" name="c_hosts">${esc(c.hosts || g.host || "")}</textarea></div>` + F.username + F.password + F.interval;
      return `<div class="row g-2"><div class="col-12"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(g.name || (meta.kinds.find((x) => x.key === k) || {}).label.split(" (")[0])}"></div>${out}</div>`;
    };
    const wirePreset = (el) => {
      const s = $("[data-preset]", el); if (!s) return;
      s.onchange = () => { const regs = (meta.modbus_presets || {})[s.value]; if (regs) $("[name=c_registers]", el).value = JSON.stringify(regs.map((r) => ({ thing: $("[name=name]", el).value || s.value, ...r })), null, 1); };
    };
    const collect = (el) => {
      const f = form(el), body = { config: {} };
      for (const [k, v] of Object.entries(f)) {
        if (k.startsWith("c_")) body.config[k.slice(2)] = k === "c_registers" ? JSON.parse(v || "[]") : v;
        else body[k] = v;
      }
      const fl = $$("[data-flav]", el); if (fl.length) body.config.flavours = fl.filter((x) => x.checked).map((x) => x.dataset.flav);
      return body;
    };
    $("#ioAdd").onclick = () => {
      let kind = null;
      const d = C.modal({ title: "Add a gateway", size: "lg", ok: "Add",
        body: `<div class="io-gwkind mb-3">${meta.kinds.map((k) => `<button data-k="${k.key}"><i class="bi ${esc(k.icon)}"></i><b>${esc(k.label)}</b></button>`).join("")}</div><div id="ioHelp" class="small text-secondary mb-2"></div><div id="ioF"></div>`,
        onOk: async (el) => { if (!kind) throw new Error("Choose what kind of gateway."); const r = await I.post("gateways", { kind, ...collect($("#ioF", el)) }); C.toast("Added — it connects in a few seconds"); await load(); setTimeout(() => open(r.gateway.id), 400); } });
      $$("[data-k]", d.el).forEach((b) => b.onclick = () => {
        kind = b.dataset.k; $$("[data-k]", d.el).forEach((x) => x.classList.toggle("on", x === b));
        $("#ioHelp", d.el).textContent = (meta.kinds.find((x) => x.key === kind) || {}).help || "";
        $("#ioF", d.el).innerHTML = fields(kind);
        wirePreset($("#ioF", d.el));
      });
    };
    async function open(id) {
      const r = await I.get(`gateways/${id}`);
      const g = r.gateway;
      const host = location.hostname;
      const extra = g.kind === "webhook" ? `<div class="mb-2"><div class="small fw-semibold">Address for your devices</div><div class="io-copy">${location.protocol}//${host}${g.hook_url}?device=front-door&contact=open</div>
          <div class="small text-secondary mt-1">POST JSON works too: <code>{"device": "gate", "contact": "open", "battery": 80}</code>. Shelly sensors: paste it in “Actions” with <code>?device=…&contact=open</code> / <code>close</code>.</div></div>`
        : g.kind === "zkteco" ? `<div class="mb-2 small"><b>On each machine:</b> Menu › Comm. › Cloud Server Setting › Server address <span class="io-copy d-inline-block">${esc(host)}</span> port <b>8081</b> (or 80), domain name off, HTTPS off. It appears under Devices within a minute${g.config.auto_accept ? "" : " — accept it there"}.</div>`
        : g.kind === "mqtt" && !g.host ? `<div class="mb-2 small">The box's own broker: <span class="io-copy d-inline-block">${esc(host)}:1883</span> — user and password in <a href="/iot/settings/">Sense settings</a>. In Zigbee2MQTT: <code>mqtt: {server: "mqtt://${esc(host)}", user: …, password: …}</code>.</div>` : "";
      const heard = g.heard && g.heard.length ? `<details class="mt-2"><summary class="small fw-semibold">Heard on the broker but not understood (${g.heard.length}) — make devices from them</summary>
          <table class="table table-sm small mt-2"><tbody>${g.heard.slice(0, 40).map((h) => `<tr><td class="mono">${esc(h.topic)}</td><td class="mono text-secondary text-truncate" style="max-width:200px">${esc(h.sample)}</td><td><button class="btn btn-sm btn-light" data-adopt="${esc(h.topic)}" data-sample="${esc(h.sample)}">Make a device</button></td></tr>`).join("")}</tbody></table></details>` : "";
      const d = C.modal({ title: `<i class="bi ${esc(g.icon)}"></i> ${esc(g.name)}`, size: "lg", ok: "Save",
        body: `<div class="alert ${g.status === "ok" ? "alert-success" : g.status === "error" ? "alert-danger" : "alert-secondary"} py-2 small"><b>${esc(g.status)}</b> ${esc(g.status_note)}</div>
          ${extra}<details ${g.status === "error" ? "open" : ""}><summary class="small fw-semibold mb-2">Settings</summary>${fields(g.kind, g)}${chk("enabled", "Turned on", g.enabled)}</details>
          <div class="small fw-semibold mt-3 mb-1">Devices (${r.things.length})</div><div class="io-tiles" id="ioGT">${r.things.slice(0, 60).map(tileHtml).join("")}</div>${heard}
          <button class="btn btn-sm btn-outline-danger mt-3" data-del><i class="bi bi-trash"></i> Remove the gateway</button>`,
        onOk: async (el) => { await I.post(`gateways/${id}`, collect(el)); C.toast("Saved — it reconnects"); load(); } });
      $$("#ioGT .io-tile", d.el).forEach((el) => el.onclick = () => I.thing(el.dataset.id));
      wirePreset(d.el);
      $("[data-del]", d.el).onclick = async () => { if (await C.confirm("Remove this gateway?", "Its devices stay (without a gateway) until you forget them.", "Remove", true)) { await I.del(`gateways/${id}`); d.close(); load(); } };
      $$("[data-adopt]", d.el).forEach((b) => b.onclick = () => adopt(id, b.dataset.adopt, b.dataset.sample));
    }
    function adopt(gid, topic, sample) {
      let keys = [];
      try { const j = JSON.parse(sample); if (j && typeof j === "object") keys = Object.keys(j); } catch (e) { /* plain value */ }
      C.modal({ title: "Make a device from a topic", ok: "Make it",
        body: `<div class="io-copy mb-2">${esc(topic)} → ${esc(sample)}</div><div class="row g-2">
          <div class="col-md-6"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(topic.split("/").slice(-2).join(" "))}"></div>
          <div class="col-md-6"><label class="form-label">Area</label><input class="form-control" name="area"></div>
          <div class="col-md-6"><label class="form-label">Value</label><select class="form-select" name="key"><option value="">the whole message</option>${keys.map((k) => opt(k, k)).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">Means</label><select class="form-select" name="prop">${["contact", "occupancy", "smoke", "water_leak", "gas", "panic", "temperature", "humidity", "power", "state", "input", "battery", "action"].map((p) => opt(p, p)).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">What it is</label><select class="form-select" name="kind">${["door", "motion", "smoke", "water", "gas", "panic", "climate", "switch", "light", "siren", "input", "meter", "button", "sensor"].map((k) => opt(k, k)).join("")}</select></div>
          <div class="col-md-6"><label class="form-label">Command topic (optional)</label><input class="form-control" name="command_topic"></div>
          <div class="col-12"><label class="form-label">Translate values (optional, JSON)</label><input class="form-control mono" name="map" placeholder='{"1": "open", "0": "closed"}'></div></div>`,
        onOk: async (el) => { const f = form(el); let map = {}; if (f.map) map = JSON.parse(f.map); await I.post(`gateways/${gid}`, { action: "adopt", topic, ...f, map }); C.toast("Device made"); } });
    }
    await load();
    I.live(load, { every: 15 });   // connected / error, devices heard
  };

  // ------------------------------------------------------------------ automations list
  I.pages.automations = async function (root) {
    root.innerHTML = `<div class="d-flex mb-2 align-items-center"><h6 class="mb-0">Your automations</h6><button class="btn btn-primary btn-sm ms-auto" id="ioNewRule"><i class="bi bi-plus-lg"></i> Start from nothing</button></div>
      <div class="ehs-card mb-4"><div class="table-responsive"><table class="table align-middle mb-0 small"><thead><tr><th>On</th><th>Name</th><th>Starts on</th><th>Runs</th><th>Last</th><th></th></tr></thead><tbody id="ioRules"></tbody></table></div></div>
      <h6>Ready-made — click one, then adjust it in the editor</h6><div class="io-recipes" id="ioRec"></div>`;
    I.paintable(root, ["#ioRules", "#ioRec"]);
    const load = async () => {
      const r = await I.get("rules");
      $("#ioRules").innerHTML = r.rules.map((x) => `<tr data-id="${x.id}" data-key="${x.id}"><td><div class="form-check form-switch m-0"><input class="form-check-input" type="checkbox" data-on ${x.enabled ? "checked" : ""}></div></td>
        <td><a href="/iot/automations/${x.id}/"><b>${esc(x.name)}</b></a><div class="text-secondary">${esc(x.description)}</div>${x.last_error ? `<div class="text-danger small"><i class="bi bi-exclamation-circle"></i> ${esc(x.last_error)}</div>` : ""}</td>
        <td>${x.triggers.map(esc).join(", ")}</td><td>${x.runs}</td><td>${x.last_run ? esc(ago(x.last_run)) : "never"}</td>
        <td class="text-end"><a class="btn btn-sm btn-light" href="/iot/automations/${x.id}/"><i class="bi bi-pencil"></i></a> <button class="btn btn-sm btn-light" data-del><i class="bi bi-trash"></i></button></td></tr>`).join("") ||
        '<tr><td colspan="6" class="text-center text-secondary py-4">None yet — pick a ready-made one below.</td></tr>';
      $$("#ioRules [data-on]").forEach((c) => c.onchange = async () => {
        const id = c.closest("tr").dataset.id;
        try { const res = await I.post(`rules/${id}`, { enabled: c.checked }); if (c.checked && !res.rule.enabled) { c.checked = false; C.toast("Finish the flow first: " + res.rule.problems.join(" "), "error"); } } catch (e) { C.fail(e); }
      });
      $$("#ioRules [data-del]").forEach((b) => b.onclick = async () => { if (await C.confirm("Delete this automation?", "", "Delete", true)) { await I.del(`rules/${b.closest("tr").dataset.id}`); load(); } });
      $("#ioRec").innerHTML = r.recipes.map((x) => `<div class="io-recipe" data-k="${x.key}"><i class="bi ${esc(x.icon)}"></i><div><b>${esc(x.name)}</b><small>${esc(x.about)}</small></div></div>`).join("");
      $$("#ioRec .io-recipe").forEach((el) => el.onclick = async () => { const res = await I.post("rules", { recipe: el.dataset.k }); location.href = `/iot/automations/${res.rule.id}/`; });
    };
    $("#ioNewRule").onclick = async () => { const res = await I.post("rules", {}); location.href = `/iot/automations/${res.rule.id}/`; };
    await load();
    I.live(load, { every: 30 });   // run counts, last run and errors as they happen
  };

  // ------------------------------------------------------------------ attendance
  I.pages.attendance = async function (root, o) {
    const today = new Date(); today.setMinutes(today.getMinutes() - today.getTimezoneOffset());
    root.innerHTML = `<div class="d-flex gap-2 mb-3 flex-wrap align-items-center"><input type="date" class="form-control form-control-sm" style="max-width:170px" id="ioDay" value="${today.toISOString().slice(0, 10)}">
        <select class="form-select form-select-sm" style="max-width:200px" id="ioDept"><option value="">Every department</option></select>
        <div class="btn-group"><button class="btn btn-sm btn-dark" data-t="sheet">Day sheet</button><button class="btn btn-sm btn-light" data-t="log">Punch log</button><button class="btn btn-sm btn-light" data-t="refused">Refused & unknown</button><button class="btn btn-sm btn-light" data-t="machines">Machines</button></div>
        <div class="ms-auto d-flex gap-2">${o.admin ? `<button class="btn btn-sm btn-primary" id="ioAddM"><i class="bi bi-fingerprint"></i> Add a machine</button><button class="btn btn-sm btn-light" id="ioPunch"><i class="bi bi-plus-lg"></i> Punch by hand</button>` : ""}
        <input type="month" class="form-control form-control-sm" id="ioMonth" value="${today.toISOString().slice(0, 7)}" style="max-width:150px"><a class="btn btn-sm btn-outline-primary" id="ioCsv"><i class="bi bi-download"></i> Month (CSV)</a></div></div>
      <div class="row g-3 mb-3" id="ioSum"></div><div class="ehs-card"><div class="table-responsive" id="ioTbl"></div></div>`;
    I.paintable(root, ["#ioSum", "#ioTbl"]);
    let tab = "sheet";
    const stat = (lbl, v, ic, col) => `<div class="col-6 col-md"><div class="ehs-card ehs-stat"><span class="ic" style="background:${col}22;color:${col}"><i class="bi ${ic}"></i></span><div class="lbl">${lbl}</div><div class="val">${v}</div></div></div>`;
    const photo = (p) => p.photo ? `<img class="io-punchpic" src="${p.photo}" data-big="${p.photo}" loading="lazy" title="${esc(p.camera)}">` : "";
    const load = async () => {
      const day = $("#ioDay").value, dept = $("#ioDept").value;
      if (tab === "machines") {
        $("#ioSum").innerHTML = "";
        const z = await I.get("zk").catch(() => null);
        if (!z) { $("#ioTbl").innerHTML = '<div class="p-3 text-secondary">Only an administrator sees the machines.</div>'; return; }
        $("#ioTbl").innerHTML = `<table class="table align-middle mb-0 small"><thead><tr><th>Machine</th><th>How it talks</th><th>Where</th><th>Heard</th><th></th></tr></thead><tbody>
          ${z.machines.map((m) => `<tr><td><b>${esc(m.name)}</b> ${m.enabled ? "" : '<span class="badge text-bg-warning">waiting</span>'}<div class="text-secondary">${esc(m.model || "")} ${esc(m.serial)}</div></td>
            <td>${m.way === "network" ? '<i class="bi bi-hdd-network"></i> box → machine (TCP 4370)' : '<i class="bi bi-broadcast"></i> machine → box (push)'}<div class="text-secondary">${m.net === "internet" ? '<i class="bi bi-globe2"></i> over the internet' : "office network"} · ${esc(m.ip)}</div></td>
            <td>${esc(m.area)}</td><td><span class="io-dot ${m.online === false ? "bad" : m.online ? "ok" : ""}"></span> ${esc(ago(m.last_seen) || "never")}</td>
            <td class="text-end">${m.enabled ? `<button class="btn btn-sm btn-light" data-mc="${m.id}" data-cmd="open" title="Open the door"><i class="bi bi-unlock"></i></button>
              <button class="btn btn-sm btn-light" data-mc="${m.id}" data-cmd="sync" title="Send the staff"><i class="bi bi-people"></i></button>
              ${m.way === "network" ? `<button class="btn btn-sm btn-light" data-mc="${m.id}" data-cmd="clock" title="Set its clock"><i class="bi bi-clock"></i></button>` : ""}` :
              `<button class="btn btn-sm btn-primary" data-acc="${esc(m.serial)}">Accept</button>`}
              <a class="btn btn-sm btn-light" href="/iot/devices/?id=${m.id}"><i class="bi bi-pencil"></i></a></td></tr>`).join("") ||
          `<tr><td colspan="5" class="text-center py-4 text-secondary">No machines yet. ${o.admin ? "Press <b>Add a machine</b>." : ""}</td></tr>`}</tbody></table>`;
        $$("[data-mc]").forEach((b) => b.onclick = () => I.command(b.dataset.mc, b.dataset.cmd));
        $$("[data-acc]").forEach((b) => b.onclick = () => I.post("zk", { action: "accept", serial: b.dataset.acc }).then(load).catch(C.fail));
        return;
      }
      if (tab === "sheet") {
        const r = await I.get(`attendance?date=${day}&department=${encodeURIComponent(dept)}`);
        const s = r.summary;
        $("#ioSum").innerHTML = stat("In now", s.in_now, "bi-door-open", "#0b7a4b") + stat("Came", s.present + s.late, "bi-check2-circle", "#0b7a4b") + stat("Late", s.late, "bi-alarm", "#c98900") + stat("Absent", s.absent, "bi-x-circle", "#ce1126") + stat("Not yet", s.expected, "bi-hourglass", "#6b6f68");
        $("#ioTbl").innerHTML = `<table class="table table-hover align-middle mb-0 small"><thead><tr><th>Person</th><th>Status</th><th>Shift</th><th>First in</th><th>Last out</th><th>Hours</th><th>Late</th></tr></thead><tbody>
          ${r.rows.map((x) => { const f = x.punches[0]; return `<tr data-p="${x.person.id}" style="cursor:pointer"><td><b>${esc(x.person.name)}</b> ${x.in_now ? '<span class="io-dot ok" title="In now"></span>' : ""}<div class="text-secondary">${esc(x.person.department)} ${esc(x.person.code)}</div></td>
            <td><span class="io-status ${x.status}">${x.status}</span></td><td>${esc(x.shift)}</td><td>${hm(x.first_in)} ${f ? `<span class="text-secondary">${esc(f.method_label)}</span> ${photo(f)}` : ""}</td>
            <td>${hm(x.last_out)}</td><td>${x.hours ? x.hours.toFixed(1) : "—"}</td><td>${x.late ? `<b class="text-warning">${x.late} min</b>` : ""}</td></tr>`; }).join("") || '<tr><td colspan="7" class="text-center text-secondary py-4">No people yet — add them under People, or let the terminals teach the box.</td></tr>'}</tbody></table>`;
        const depts = new Set(r.rows.map((x) => x.person.department).filter(Boolean));
        if ($("#ioDept").options.length < 2) $("#ioDept").insertAdjacentHTML("beforeend", [...depts].sort().map((d) => opt(d, d)).join(""));
        $$("#ioTbl tr[data-p]").forEach((tr) => tr.onclick = (e) => { if (!e.target.dataset.big) personPunches(tr.dataset.p); });
      } else {
        $("#ioSum").innerHTML = "";
        const r = await I.get(`punches?date=${day}${tab === "refused" ? "&refused=1" : ""}`);
        let rows = r.punches; if (tab === "refused") { const u = await I.get(`punches?date=${day}&unknown=1`); rows = rows.concat(u.punches.filter((p) => p.granted)); }
        $("#ioTbl").innerHTML = `<table class="table align-middle mb-0 small"><thead><tr><th>Time</th><th>Who</th><th></th><th>How</th><th>Where</th><th>Picture</th>${o.admin ? "<th></th>" : ""}</tr></thead><tbody>
          ${rows.map((p) => `<tr><td>${C.time(p.at)}</td><td><b>${esc(p.name)}</b>${p.by ? `<div class="text-secondary">by ${esc(p.by)}</div>` : ""}</td><td>${p.granted ? esc(p.direction_label) : '<span class="text-danger fw-semibold">refused</span>'}</td>
            <td>${esc(p.method_label)}</td><td>${esc(p.terminal)}</td><td>${photo(p)}</td>${o.admin ? `<td><button class="btn btn-sm btn-light" data-delp="${p.id}"><i class="bi bi-trash"></i></button></td>` : ""}</tr>`).join("") || '<tr><td colspan="7" class="text-center text-secondary py-4">No punches.</td></tr>'}</tbody></table>`;
        $$("[data-delp]").forEach((b) => b.onclick = async () => { if (await C.confirm("Delete this punch?", "", "Delete", true)) { await I.post("punches", { delete: b.dataset.delp }); load(); } });
      }
      $$("[data-big]").forEach((im) => im.onclick = (e) => { e.stopPropagation(); C.modal({ title: "Punch picture", ok: null, cancel: "Close", body: `<img src="${im.dataset.big}" class="img-fluid rounded">` }); });
    };
    async function personPunches(pid) {
      const r = await I.get(`people/${pid}`);
      C.modal({ title: esc(r.person.name) + " — last 31 days", size: "lg", ok: null, cancel: "Close",
        body: `<table class="table table-sm small"><tbody>${r.punches.map((p) => `<tr><td>${C.when(p.at)}</td><td>${esc(p.direction_label)}</td><td>${esc(p.method_label)}</td><td>${esc(p.terminal)}</td><td>${photo(p)}</td></tr>`).join("") || "<tr><td>No punches.</td></tr>"}</tbody></table>` });
    }
    $$("[data-t]", root).forEach((b) => b.onclick = () => { tab = b.dataset.t; $$("[data-t]", root).forEach((x) => x.className = "btn btn-sm " + (x === b ? "btn-dark" : "btn-light")); load(); });
    $("#ioDay").onchange = load; $("#ioDept").onchange = load;
    const csv = () => { $("#ioCsv").href = `${API}attendance/month.csv?month=${$("#ioMonth").value}`; }; csv(); $("#ioMonth").onchange = csv;
    const am = $("#ioAddM"); if (am) am.onclick = () => I.addMachine(() => { tab = "machines"; $$("[data-t]", root).forEach((x) => x.className = "btn btn-sm " + (x.dataset.t === "machines" ? "btn-dark" : "btn-light")); load(); });
    if (new URLSearchParams(location.search).get("add") === "1" && am) am.click();
    const pb = $("#ioPunch");
    if (pb) pb.onclick = async () => {
      const ch = await I.choices(true);
      C.modal({ title: "Punch by hand", ok: "Save", body: `<label class="form-label">Who</label><select class="form-select mb-2" name="person">${ch.people.map((p) => opt(p.id, p.name)).join("")}</select>
        <label class="form-label">When</label><input type="datetime-local" class="form-control mb-2" name="at" value="${C.localInput(new Date())}">
        <label class="form-label">In or out</label><select class="form-select mb-2" name="direction">${opt("in", "In")}${opt("out", "Out")}${opt("break_out", "Break start")}${opt("break_in", "Break end")}</select>
        <label class="form-label">Why (kept with it)</label><input class="form-control" name="note" placeholder="Forgot the card, field visit…">`,
        onOk: (el) => { const f = form(el); return I.post("punches", { ...f, at: new Date(f.at).toISOString() }).then(load); } });
    };
    await load();
    // today's sheet and the machines follow every punch live; an older day is history and stays put
    I.live(load, { every: 30, skip: () => tab !== "machines" && $("#ioDay").value !== today.toISOString().slice(0, 10) });
  };

  // ------------------------------------------------------------------ people & shifts
  I.pages.people = async function (root) {
    root.innerHTML = `<div class="row g-3"><div class="col-lg-8"><div class="d-flex gap-2 mb-2"><input class="form-control form-control-sm" style="max-width:240px" id="ioQ" placeholder="Search…">
        <button class="btn btn-sm btn-light ms-auto" id="ioSync" title="Add / update every person on the ZKTeco machines"><i class="bi bi-arrow-repeat"></i> Send staff to the machines</button>
        <button class="btn btn-sm btn-primary" id="ioAdd"><i class="bi bi-person-plus"></i> Add a person</button></div>
        <div class="ehs-card"><div class="table-responsive"><table class="table table-hover align-middle small mb-0"><thead><tr><th>Name</th><th>Department</th><th>Terminal ID</th><th>Card</th><th>Phone</th><th>Shift</th><th></th></tr></thead><tbody id="ioP"></tbody></table></div></div></div>
      <div class="col-lg-4"><div class="ehs-card"><div class="hd"><i class="bi bi-clock"></i> Shifts <button class="btn btn-sm btn-light ms-auto" id="ioAddS"><i class="bi bi-plus"></i></button></div><div class="bd" id="ioS"></div></div>
        <div class="small text-secondary mt-2"><b>Wi-Fi clock-in:</b> put a person's phone MAC address (the one it uses on the office Wi-Fi — on newer phones the per-network “private” address) and they are clocked in when the phone joins, out when it has been gone for a while.</div></div></div>`;
    let data;
    const load = async () => {
      data = await I.get(`people?q=${encodeURIComponent($("#ioQ").value)}`);
      $("#ioP").innerHTML = data.people.map((p) => `<tr data-id="${p.id}" data-key="${p.id}" style="cursor:pointer" class="${p.active ? "" : "text-secondary"}"><td><b>${esc(p.name)}</b>${p.vip ? ' <i class="bi bi-star-fill text-warning" title="Tell me when they arrive"></i>' : ""} ${p.present ? '<span class="io-dot ok" title="In now"></span>' : ""}<div class="text-secondary">${esc(p.code)}</div></td>
        <td>${esc(p.department)}</td><td>${esc(p.pin)}</td><td>${esc(p.card)}</td><td>${p.phones ? '<i class="bi bi-phone"></i>' : ""}</td><td>${esc(p.shift_name)}</td><td>${p.active ? "" : "left"}</td></tr>`).join("") || '<tr><td colspan="7" class="text-center text-secondary py-4">Nobody yet.</td></tr>';
      $$("#ioP tr[data-id]").forEach((tr) => tr.onclick = () => edit(data.people.find((p) => p.id === tr.dataset.id)));
      $("#ioS").innerHTML = data.shifts.map((s) => `<div class="d-flex align-items-center mb-2" data-s="${s.id}" style="cursor:pointer"><div><b>${esc(s.name)}</b>${s.is_default ? ' <span class="badge text-bg-light">default</span>' : ""}<div class="small text-secondary">${s.start}–${s.end} · late after ${s.grace_minutes} min · ${s.days.map((d) => DAYS[d]).join(" ")}</div></div><span class="ms-auto small text-secondary">${s.people}</span></div>`).join("") || '<div class="small text-secondary">No shifts: add one (e.g. 08:00–17:00, Mon–Fri).</div>';
      $$("#ioS [data-s]").forEach((el) => el.onclick = () => shift(data.shifts.find((s) => s.id === el.dataset.s)));
    };
    function edit(p) {
      p = p || { name: "", code: "", department: "", pin: "", card: "", phones: "", shift: null, email: "", active: true, vip: false };
      const d = C.modal({ title: p.id ? esc(p.name) : "Add a person", ok: "Save", body: `<div class="row g-2">
        <div class="col-md-8"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(p.name)}"></div>
        <div class="col-md-4"><label class="form-label">Staff number</label><input class="form-control" name="code" value="${esc(p.code)}"></div>
        <div class="col-md-6"><label class="form-label">Department</label><input class="form-control" name="department" value="${esc(p.department)}" list="ioDepts"><datalist id="ioDepts">${data.departments.map((d) => `<option value="${esc(d)}">`).join("")}</datalist></div>
        <div class="col-md-6"><label class="form-label">Shift</label><select class="form-select" name="shift"><option value="">Default</option>${data.shifts.map((s) => opt(s.id, s.name, p.shift)).join("")}</select></div>
        <div class="col-md-6"><label class="form-label">User ID on the terminals</label><input class="form-control" name="pin" value="${esc(p.pin)}" placeholder="e.g. 17"></div>
        <div class="col-md-6"><label class="form-label">Card number</label><input class="form-control" name="card" value="${esc(p.card)}"></div>
        <div class="col-12"><label class="form-label">Phone MAC address(es) for Wi-Fi clock-in</label><textarea class="form-control mono small" rows="2" name="phones" placeholder="a6:3f:…">${esc(p.phones)}</textarea></div>
        <div class="col-12"><label class="form-label">Email</label><input class="form-control" name="email" value="${esc(p.email)}"></div>
        <div class="col-12">${chk("vip", "Tell me when they arrive and leave", p.vip)}${chk("active", "Works here (off = left; their history stays)", p.active)}</div></div>
        ${p.id ? `<div class="d-flex gap-2 mt-3"><button class="btn btn-sm btn-light" data-sync><i class="bi bi-arrow-repeat"></i> Send to the machines</button><button class="btn btn-sm btn-outline-danger ms-auto" data-del><i class="bi bi-trash"></i> Delete</button></div>` : ""}`,
        onOk: (el) => (p.id ? I.post(`people/${p.id}`, form(el)) : I.post("people", form(el))).then(load) });
      const s = $("[data-sync]", d.el); if (s) s.onclick = () => I.post(`people/${p.id}`, { action: "sync" }).then((r) => C.toast(`Queued for ${r.queued} machine(s)`)).catch(C.fail);
      const x = $("[data-del]", d.el); if (x) x.onclick = async () => { if (await C.confirm(`Delete ${esc(p.name)}?`, "Their punches stay, without a name. To keep the name, switch “Works here” off instead.", "Delete", true)) { await I.del(`people/${p.id}`); d.close(); load(); } };
    }
    function shift(s) {
      s = s || { name: "Day shift", start: "08:00", end: "17:00", grace_minutes: 10, days: [0, 1, 2, 3, 4], break_minutes: 60, is_default: !data.shifts.length };
      const d = C.modal({ title: s.id ? esc(s.name) : "Add a shift", ok: "Save", body: `<div class="row g-2"><div class="col-12"><label class="form-label">Name</label><input class="form-control" name="name" value="${esc(s.name)}"></div>
        <div class="col-6"><label class="form-label">Starts</label><input type="time" class="form-control" name="start" value="${s.start}"></div><div class="col-6"><label class="form-label">Ends</label><input type="time" class="form-control" name="end" value="${s.end}"></div>
        <div class="col-6"><label class="form-label">Late after (min)</label><input type="number" class="form-control" name="grace_minutes" value="${s.grace_minutes}"></div><div class="col-6"><label class="form-label">Break (min)</label><input type="number" class="form-control" name="break_minutes" value="${s.break_minutes}"></div>
        <div class="col-12 d-flex flex-wrap gap-2">${DAYS.map((d, i) => `<label class="form-check"><input type="checkbox" class="form-check-input" data-day="${i}" ${s.days.includes(i) ? "checked" : ""}> ${d}</label>`).join("")}</div>
        <div class="col-12">${chk("is_default", "Default shift (for people without one)", s.is_default)}</div></div>${s.id ? '<button class="btn btn-sm btn-outline-danger mt-2" data-del>Delete</button>' : ""}`,
        onOk: (el) => I.post("shifts", { id: s.id, ...form(el), days: $$("[data-day]", el).filter((x) => x.checked).map((x) => +x.dataset.day) }).then(load) });
      const x = $("[data-del]", d.el); if (x) x.onclick = () => I.post("shifts", { id: s.id, delete: true }).then(() => { d.close(); load(); });
    }
    $("#ioQ").oninput = () => { clearTimeout(I._t); I._t = setTimeout(load, 300); };
    $("#ioAdd").onclick = () => edit(null); $("#ioAddS").onclick = () => shift(null);
    $("#ioSync").onclick = () => I.post("people", { action: "sync" }).then((r) => C.toast(`${r.queued} updates queued for the machines`)).catch(C.fail);
    I.paintable(root, ["#ioP", "#ioS"]);
    await load();
    I.live(load, { every: 30 });   // who is in now, new people learned from the machines
  };

  // ------------------------------------------------------------------ settings
  I.pages.settings = async function (root) {
    const r = await I.get("settings"); const s = r.settings;
    const num = (n, l, h) => `<div class="col-md-6"><label class="form-label">${l}</label><input type="number" class="form-control" name="${n}" value="${esc(s[n])}">${h ? `<div class="form-text">${h}</div>` : ""}</div>`;
    root.innerHTML = `<form id="ioSet"><div class="row g-3">
      <div class="col-lg-6"><div class="ehs-card"><div class="hd"><i class="bi bi-display"></i> When something trips</div><div class="bd">
        ${chk("popup", "Bring the cameras up on every open screen", s.popup)}${chk("popup_sound", "With a sound", s.popup_sound)}${chk("takeover", "Critical incidents fill the whole screen", s.takeover)}
        ${chk("send_pictures", "Send the camera pictures with each incident", s.send_pictures)}${chk("cctv_events", "Mark incidents on the CCTV timeline", s.cctv_events)}
        <label class="form-label mt-2">Send incidents to</label><select class="form-select" name="alert_channels" multiple size="4">${s.channels.map((c) => `<option value="${c.id}" ${s.alert_channels.includes(c.id) ? "selected" : ""}>${esc(c.label)}</option>`).join("")}</select>
        <div class="form-text">None chosen = every working channel (Monitoring › Alert channels).</div>
        <div class="row g-2 mt-1">${num("incident_cooldown", "Same device: one incident per (s)")}${num("offline_minutes", "A security sensor is silent after (min)")}</div></div></div></div>
      <div class="col-lg-6"><div class="ehs-card mb-3"><div class="hd"><i class="bi bi-broadcast"></i> MQTT broker on the box</div><div class="bd">
        ${chk("broker", "Run the broker (port 1883, office networks only)", s.broker)}${chk("broker_anonymous", "Allow devices without a password (old devices only)", s.broker_anonymous)}
        <div class="small mt-2">Address <span class="io-copy d-inline-block">${esc(location.hostname)}:1883</span> · user <span class="io-copy d-inline-block">${esc(s.broker_user)}</span> · password <span class="io-copy d-inline-block" id="ioPw">••••••••</span> <a href="#" id="ioShow">show</a></div>
        <div class="form-text">Zigbee2MQTT, Tasmota, Shelly and ESPHome devices log in with these. Changes take effect at the next Apply.</div>
        ${chk("zk_port", "Attendance machines on port 8081", s.zk_port)}</div></div>
        <div class="ehs-card"><div class="hd"><i class="bi bi-fingerprint"></i> Attendance</div><div class="bd">
        ${chk("presence", "Clock people in when their phone joins the Wi-Fi", s.presence)}${chk("punch_photo", "A picture from the camera at the terminal with every punch", s.punch_photo)}
        ${chk("daily_report", "Send the attendance of the day (weekdays)", s.daily_report)}
        <div class="row g-2 mt-1">${num("presence_away_minutes", "Gone after (minutes unseen)")}${num("min_punch_gap", "Ignore repeated punches within (s)")}
        <div class="col-md-6"><label class="form-label">Report at</label><input type="time" class="form-control" name="daily_report_at" value="${esc(s.daily_report_at)}"></div></div></div></div></div>
      <div class="col-lg-6"><div class="ehs-card"><div class="hd"><i class="bi bi-sun"></i> Place & history</div><div class="bd"><div class="row g-2">
        <div class="col-md-6"><label class="form-label">Latitude</label><input class="form-control" name="latitude" value="${esc(s.latitude ?? "")}" placeholder="13.45"></div>
        <div class="col-md-6"><label class="form-label">Longitude</label><input class="form-control" name="longitude" value="${esc(s.longitude ?? "")}" placeholder="-16.58"></div>
        ${num("keep_readings_days", "Keep sensor history (days)")}${num("keep_punches_days", "Keep punches (days)")}</div>
        <div class="form-text">Sunrise and sunset for automations; empty = the CCTV's place, else Banjul.</div></div></div></div>
      <div class="col-12"><button class="btn btn-primary"><i class="bi bi-check2"></i> Save</button> <span class="small text-secondary">Broker and port changes take effect at the next Apply.</span></div></div></form>`;
    $("#ioShow").onclick = (e) => { e.preventDefault(); $("#ioPw").textContent = s.broker_password; };
    $("#ioSet").onsubmit = async (e) => { e.preventDefault(); try { await I.post("settings", form(e.target)); C.toast("Saved"); } catch (er) { C.fail(er); } };
  };

  // ------------------------------------------------------------------ "Add a machine": three ways, made easy
  I.addMachine = async function (done) {
    let z = await I.get("zk");
    let timer = null;
    const d = C.modal({ title: '<i class="bi bi-fingerprint"></i> Add an attendance machine', size: "xl", ok: null, cancel: "Close",
      body: '<div id="zkW"></div>', onHide: () => { clearInterval(timer); done && done(); } });
    const W = $("#zkW", d.el);
    const card = (k, icon, t, s, tag) => `<div class="col-md-4"><div class="io-recipe h-100" data-w="${k}"><i class="bi ${icon}"></i><div><b>${t}</b><small>${s}</small>${tag ? `<div class="mt-1"><span class="badge text-bg-light">${tag}</span></div>` : ""}</div></div></div>`;
    const home = () => {
      clearInterval(timer);
      W.innerHTML = `<p class="text-secondary">Where is the machine, and how should it talk to the box?</p><div class="row g-3">
        ${card("lan", "bi-search", "On this network — find it", "The box searches the office network and talks to the machine itself (TCP 4370): staff, every punch, live punches, its clock, the door. Nothing to set on the machine.", "easiest")}
        ${card("push", "bi-broadcast", "It calls the box — this network", "Set the box's address once on the machine (Comm. › Cloud server). For machines whose network port is closed, or many machines.", "ADMS push")}
        ${card("net", "bi-globe2", "In another office — over the internet", "The machine calls the box through the internet: other branches, sites without a link. Needs the box reachable from outside.", "online")}</div>
        ${waiting()}`;
      $$("[data-w]", W).forEach((el) => el.onclick = () => ({ lan, push, net })[el.dataset.w]());
      wireWaiting();
    };
    const waiting = () => z.heard.length ? `<div class="mt-4"><div class="fw-semibold small mb-1"><i class="bi bi-hourglass-split"></i> Machines that called the box but are not in use</div>
      <table class="table table-sm small"><tbody>${z.heard.map((h) => `<tr><td class="mono">${esc(h.serial)}</td><td>${esc(h.ip)} · ${h.net === "internet" ? "internet" : "office network"}</td><td class="${String(h.state).startsWith("refused") ? "text-danger" : ""}">${esc(h.state)}</td><td>${C.when(h.at)}</td>
        <td class="text-end"><button class="btn btn-sm btn-primary" data-acc="${esc(h.serial)}">Accept</button> <button class="btn btn-sm btn-light" data-fg="${esc(h.serial)}">Forget</button></td></tr>`).join("")}</tbody></table>
      <div class="small text-secondary">“refused: internet machines are off” — turn on <b>In another office</b> first.</div></div>` : "";
    const wireWaiting = () => {
      $$("[data-acc]", W).forEach((b) => b.onclick = async () => {
        const name = prompt("Name for this machine", "Attendance " + b.dataset.acc.slice(-6)); if (name === null) return;
        z = await I.post("zk", { action: "accept", serial: b.dataset.acc, name }); C.toast("Accepted — its punches arrive within seconds"); home();
      });
      $$("[data-fg]", W).forEach((b) => b.onclick = async () => { z = await I.post("zk", { action: "forget", serial: b.dataset.fg }); home(); });
    };
    const back = '<button class="btn btn-sm btn-light mb-3" data-back><i class="bi bi-arrow-left"></i> Other ways</button>';
    const wireBack = () => { $("[data-back]", W).onclick = async () => { z = await I.get("zk"); home(); }; };
    const nameArea = (p) => `<div class="row g-2"><div class="col-md-6"><label class="form-label small">Name</label><input class="form-control form-control-sm" id="${p}N" placeholder="Front desk terminal"></div>
      <div class="col-md-6"><label class="form-label small">Area <span class="text-secondary">(its camera is found by the area)</span></label><input class="form-control form-control-sm" id="${p}A" placeholder="Reception"></div></div>`;

    // ---- 1. on this network, the box calls the machine
    async function lan() {
      W.innerHTML = `${back}<div class="row g-3"><div class="col-lg-7">
          <div class="d-flex gap-2 align-items-end mb-2"><div class="flex-grow-1"><label class="form-label small">Search</label><input class="form-control form-control-sm" id="zR" placeholder="empty = every office network · or 192.168.1.0/24 · 10.0.0.20-60"></div>
            <div><label class="form-label small">Comm Key</label><input class="form-control form-control-sm" id="zK" style="width:90px" placeholder="0"></div>
            <button class="btn btn-primary btn-sm" id="zS"><i class="bi bi-search"></i> Search</button></div>
          <div id="zF" class="small text-secondary">Machines answer on TCP port 4370 (on the machine: Comm. › Ethernet). The box looks at every address of its office networks.</div></div>
        <div class="col-lg-5"><div class="ehs-card"><div class="hd">Or type its address</div><div class="bd">
          <div class="row g-2"><div class="col-7"><label class="form-label small">Address</label><input class="form-control form-control-sm" id="zH" placeholder="192.168.10.201"></div>
          <div class="col-5"><label class="form-label small">Port</label><input class="form-control form-control-sm" id="zP" value="4370"></div></div>
          <button class="btn btn-sm btn-outline-primary mt-2" id="zT">Test</button> <span id="zTR" class="small"></span></div></div></div></div>`;
      wireBack();
      const addOne = (host, port, info) => {
        const box = document.createElement("div"); box.className = "ehs-card mt-3"; box.innerHTML = `<div class="hd"><i class="bi bi-fingerprint"></i> ${esc(info.model || "ZKTeco")} ${esc(info.serial || "")} at ${esc(host)}:${port}</div>
          <div class="bd">${info.locked ? '<div class="alert alert-warning py-1 small">It has a Comm Key: type it above.</div>' : `<div class="small text-secondary mb-2">${info.users ?? "?"} staff · ${info.records ?? "?"} punches stored · ${esc(info.firmware || "")}</div>`}
          ${nameArea("zA")}<div class="d-flex gap-3 mt-2">${chk("zU", "Learn the staff on the machine", true)}${chk("zC", "Keep its clock right", true)}</div>
          <button class="btn btn-primary mt-2" id="zAdd"><i class="bi bi-plus-lg"></i> Add this machine</button></div>`;
        $(".bd", box).querySelectorAll("input[name]").forEach((x) => x.id = "c_" + x.name);
        W.appendChild(box); box.scrollIntoView({ behavior: "smooth" });
        $("#zAdd", box).onclick = async () => {
          try {
            z = await I.post("zk", { action: "add_lan", host, port, key: $("#zK").value, name: $("#zAN", box).value || `Attendance ${info.serial || host}`,
              area: $("#zAA", box).value, import_users: $("[name=zU]", box).checked, set_clock: $("[name=zC]", box).checked });
            box.innerHTML = `<div class="bd text-success"><i class="bi bi-check2-circle"></i> Added. The box connects within seconds: staff and punches come in, then every punch live.</div>`;
          } catch (e) { C.fail(e); }
        };
      };
      $("#zS").onclick = async () => {
        $("#zF").innerHTML = '<span class="spinner-border spinner-border-sm"></span> Searching… (a few seconds)';
        try {
          const r = await I.post("zk", { action: "scan", range: $("#zR").value, key: $("#zK").value });
          $("#zF").innerHTML = `<div class="mb-1">${r.scanned} addresses · ${r.open} with port 4370 open · <b>${r.machines.length} machine(s)</b></div>` +
            (r.machines.map((m, i) => `<div class="d-flex align-items-center gap-2 border rounded p-2 mb-1 bg-white"><i class="bi bi-fingerprint fs-4 text-success"></i><div class="flex-grow-1"><b>${esc(m.model || "ZKTeco")}</b> ${esc(m.serial || "")}<div class="text-secondary">${esc(m.host)} · ${m.locked ? "Comm Key needed" : `${m.users} staff · ${m.records} punches`}</div></div>
              ${m.added ? '<span class="badge text-bg-success">added</span>' : `<button class="btn btn-sm btn-primary" data-pick="${i}">Add</button>`}</div>`).join("") || "No machine answered. Check that it is on and connected, or type its address.");
          $$("[data-pick]", W).forEach((b) => b.onclick = () => { const m = r.machines[+b.dataset.pick]; addOne(m.host, m.port, m); });
        } catch (e) { $("#zF").textContent = e.message; }
      };
      $("#zT").onclick = async () => {
        $("#zTR").textContent = "…";
        try { const r = await I.post("zk", { action: "probe", host: $("#zH").value, port: $("#zP").value, key: $("#zK").value }); $("#zTR").innerHTML = '<span class="text-success">found</span>'; addOne(r.machine.host, r.machine.port, r.machine); }
        catch (e) { $("#zTR").innerHTML = `<span class="text-danger">${esc(e.message)}</span>`; }
      };
    }

    // ---- pairing (push on this network or over the internet)
    const pairing = (where) => `<div class="ehs-card mt-3"><div class="hd"><i class="bi bi-link-45deg"></i> Then: let it join</div><div class="bd">
        <div class="small text-secondary mb-2">Press <b>Wait for it</b>, then on the machine press OK on the server setting (or restart it). The first machine that calls in the next 10 minutes is accepted with this name and area.</div>
        ${nameArea("zp")}<div class="d-flex gap-2 mt-2 align-items-center"><button class="btn btn-primary" id="zWait"><i class="bi bi-hourglass-split"></i> Wait for it (10 min)</button><span id="zWS" class="small"></span></div>
        <hr><div class="small fw-semibold">Or type its serial number <span class="text-secondary fw-normal">(Menu › System Info › Device Info)</span> — it is accepted whenever it calls</div>
        <div class="d-flex gap-2 mt-1"><input class="form-control form-control-sm" id="zSN" placeholder="CQZ7232560123" style="max-width:240px"><button class="btn btn-sm btn-outline-primary" id="zSNB">Accept this serial</button></div></div></div>`;
    const wirePairing = () => {
      W._since = null;
      const paint = () => {
        const p = z.pairing, done = z.paired;
        if (done && W._since && new Date(done.at) >= new Date(W._since) - 5000) { $("#zWS").innerHTML = `<span class="text-success fw-semibold"><i class="bi bi-check2-circle"></i> ${esc(done.name)} joined from ${esc(done.ip)} — its punches are coming in.</span>`; clearInterval(timer); return; }
        $("#zWS").innerHTML = p.open ? `<span class="spinner-grow spinner-grow-sm text-primary"></span> Waiting until ${C.time(p.until)}… <a href="#" id="zStop">stop</a>` : "";
        const st = $("#zStop"); if (st) st.onclick = async (e) => { e.preventDefault(); z = await I.post("zk", { action: "stop_pair" }); clearInterval(timer); paint(); };
      };
      $("#zWait").onclick = async () => {
        W._since = new Date().toISOString();
        z = await I.post("zk", { action: "pair", minutes: 10, name: $("#zpN").value, area: $("#zpA").value });
        paint(); clearInterval(timer);
        timer = setInterval(async () => { z = await I.get("zk"); paint(); }, 3000);
      };
      $("#zSNB").onclick = async () => {
        try { z = await I.post("zk", { action: "serial", serial: $("#zSN").value, name: $("#zpN").value, area: $("#zpA").value }); C.toast("Accepted — it joins as soon as it calls"); } catch (e) { C.fail(e); }
      };
      paint();
    };
    const steps = (server, port, domain) => `<ol class="small mb-0"><li>On the machine: <b>Menu › Comm. › Cloud Server Setting</b> (or <i>ADMS</i>).</li>
      <li>${domain ? "Enable domain name: <b>ON</b>, server address" : "Server address"}: <span class="io-copy d-inline-block">${esc(server)}</span></li>
      <li>Server port: <span class="io-copy d-inline-block">${port}</span> · Proxy: OFF · HTTPS: OFF</li><li>Save. The machine shows a small cloud / server icon when it reaches the box.</li></ol>`;

    // ---- 2. push on this network
    function push() {
      const ips = z.lan.length ? z.lan : [{ name: "this box", ip: location.hostname }];
      W.innerHTML = `${back}<div class="ehs-card"><div class="hd"><i class="bi bi-broadcast"></i> Set the box's address on the machine</div><div class="bd">
        ${steps(ips[0].ip, z.port, false)}${ips.length > 1 ? `<div class="small text-secondary mt-2">The box's address on each network: ${ips.map((x) => `${esc(x.name)} <b>${esc(x.ip)}</b>`).join(" · ")} — use the one of the machine's network.</div>` : ""}
        ${z.zk_port ? "" : '<div class="alert alert-warning small py-1 mt-2">Port 8081 is off in Sense settings: use port 80.</div>'}</div></div>${pairing("lan")}`;
      wireBack(); wirePairing();
    }

    // ---- 3. over the internet
    function net() {
      const host = z.public_host;
      W.innerHTML = `${back}<div class="row g-3"><div class="col-lg-6"><div class="ehs-card h-100"><div class="hd"><i class="bi bi-globe2"></i> 1. Let machines reach the box from the internet</div><div class="bd">
          ${chk("zOn", "Accept attendance machines over the internet", z.online)}
          <label class="form-label small mt-2">The box's public address</label><input class="form-control form-control-sm" id="zPub" value="${esc(host)}" placeholder="41.223.x.x or easysolutions.ddns.net">
          <div class="form-text">A fixed public IP, or a dynamic-DNS name. Behind your internet provider's router, forward <b>TCP 8081</b> to the box.</div>
          <label class="form-label small mt-2">Only from these public addresses <span class="text-secondary">(optional, one per line)</span></label><textarea class="form-control form-control-sm mono" rows="2" id="zFrom" placeholder="197.231.0.0/16">${esc(z.online_from)}</textarea>
          <button class="btn btn-sm btn-primary mt-2" id="zSave">Save</button> <span class="small text-secondary">then press <b>Apply</b> (opens the port)</span>
          <div class="small text-secondary mt-2"><i class="bi bi-shield-check"></i> Unknown machines are never used without you: they wait below until accepted, or join during “Wait for it”.</div></div></div></div>
        <div class="col-lg-6"><div class="ehs-card h-100"><div class="hd"><i class="bi bi-fingerprint"></i> 2. On the machine in the other office</div><div class="bd">
          ${host ? steps(host, 8081, /[a-z]/i.test(host)) : '<div class="text-secondary small">Type the box\'s public address first.</div>'}</div></div></div></div>${pairing("net")}${waiting()}`;
      wireBack(); wirePairing(); wireWaiting();
      $("#zSave").onclick = async () => {
        try { z = await I.post("zk", { action: "settings", online: $("[name=zOn]", W).checked, public_host: $("#zPub").value, online_from: $("#zFrom").value }); C.toast("Saved — press Apply to open the port"); net(); } catch (e) { C.fail(e); }
      };
    }
    home();
  };

  I.pages.lab = async function (root) {
    const rel = "https://github.com/bfoon/EasyHotSpot_Network/releases?q=devicelab";
    root.innerHTML = `<div class="row g-3"><div class="col-lg-8">
      <p>The <b>EHS Device Lab</b> runs on any Windows, Linux or Mac computer and pretends to be the hardware: <b>ZKTeco attendance machines</b> (K40, MB460, SpeedFace, uFace, iClock — push or network, with staff, a keypad and a Comm Key),
      <b>Hikvision and Dahua</b> face terminals and door controllers, a <b>Zigbee2MQTT</b> bridge with door, motion, smoke, water, SOS and siren devices, <b>Tasmota</b> and <b>Shelly</b> relays, an <b>ESPHome</b> gate controller,
      an <b>ESP32</b> on a webhook, a <b>Modbus</b> energy meter, a <b>Tuya</b> cloud — and an MQTT broker. Try automations, train guards, show customers, all without buying a device.</p>
      <div class="io-recipes mb-3">
        <a class="io-recipe text-decoration-none text-reset" href="${rel}" target="_blank"><i class="bi bi-windows"></i><div><b>Windows</b><small>ehs-devicelab.exe — download from the Device Lab release on GitHub, double-click.</small></div></a>
        <a class="io-recipe text-decoration-none text-reset" href="${rel}" target="_blank"><i class="bi bi-ubuntu"></i><div><b>Linux</b><small>ehs-devicelab (one file) from the same release: <code>chmod +x</code>, run.</small></div></a>
        <a class="io-recipe text-decoration-none text-reset" href="/iot/lab/ehs-devicelab.zip"><i class="bi bi-filetype-py"></i><div><b>From this box (any computer with Python 3.8+)</b><small>Unzip, then <code>python ehs_devicelab.py</code>. Nothing to install.</small></div></a></div>
      <div class="ehs-card"><div class="hd"><i class="bi bi-file-earmark-arrow-down"></i> A lab file made for this box</div><div class="bd">
        <p class="small">It carries this box's address, its MQTT broker login and a webhook token, so every simulated device finds the box by itself. In the lab: <b>Open a box file…</b>, then <b>Start all</b>.</p>
        <a class="btn btn-primary" href="/iot/lab/ehs-devicelab-box.json?demo=1"><i class="bi bi-stars"></i> Lab file with one of everything</a>
        <a class="btn btn-light" href="/iot/lab/ehs-devicelab-box.json"><i class="bi bi-file-earmark"></i> Lab file, no devices</a>
        <div class="small text-secondary mt-2"><i class="bi bi-shield-lock"></i> It holds the broker password: keep it on your own computer.</div></div></div></div>
      <div class="col-lg-4"><div class="ehs-card"><div class="hd"><i class="bi bi-terminal"></i> Without a window</div><div class="bd small">
        <div class="mb-1">Everything, with traffic every 20 s:</div><div class="io-copy mb-2">ehs-devicelab run --config ehs-devicelab-box.json --traffic 20</div>
        <div class="mb-1">Three attendance machines:</div><div class="io-copy mb-2">ehs-devicelab zk --box ${esc(location.hostname)} --count 3 --model MB460</div>
        <div class="mb-1">Check a <b>real</b> ZKTeco on your network:</div><div class="io-copy mb-2">ehs-devicelab probe 192.168.1.201 --live</div>
        <div class="mb-1">Just an MQTT broker:</div><div class="io-copy">ehs-devicelab broker --port 1883</div></div></div>
        <div class="ehs-card mt-3"><div class="hd"><i class="bi bi-signpost-split"></i> Then on the box</div><div class="bd small"><ol class="mb-0 ps-3">
        <li>Zigbee, Tasmota, Shelly, ESPHome: add the <a href="/iot/gateways/">MQTT gateway</a> (empty address) — they appear under Devices.</li>
        <li>Attendance machines: <a href="/iot/attendance/?add=1">Add a machine</a> — search the network, or wait for it.</li>
        <li>Hikvision, Dahua, Shelly HTTP, Modbus, Tuya: the lab shows the address and login to type in a new gateway.</li></ol></div></div></div></div>`;
  };

  I.pages.editor = async function (root, o) {
    if (!window.EHIFlow) { root.textContent = "Editor not loaded"; return; }
    return window.EHIFlow(root, o.arg);
  };
})();
