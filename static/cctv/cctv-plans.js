/* CCTV › Floor plans — your buildings and floors with every camera where it hangs and what it sees.  Click a camera
   and it comes alive on the plan; cones light up with movement and flash on an alarm.  Administrators place and aim
   cameras by dragging. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const NS = "http://www.w3.org/2000/svg";

  function wedge(cx, cy, r, ang, fov) {
    if (fov >= 359) return `M${cx - r},${cy} a${r},${r} 0 1,0 ${2 * r},0 a${r},${r} 0 1,0 ${-2 * r},0`;
    const a0 = (ang - fov / 2) * Math.PI / 180, a1 = (ang + fov / 2) * Math.PI / 180;
    return `M${cx},${cy} L${cx + r * Math.cos(a0)},${cy + r * Math.sin(a0)} A${r},${r} 0 ${fov > 180 ? 1 : 0},1 ${cx + r * Math.cos(a1)},${cy + r * Math.sin(a1)} Z`;
  }

  C.plans = async function (root, admin) {
    let plans = [], cams = [], cur = null, edit = false, sel = null, pop = null, liveT = null, dirty = false;
    root.innerHTML = `<div class="row g-3"><div class="col-lg-3"><div class="ehs-card"><div class="hd"><i class="bi bi-buildings"></i> Plans
          ${admin ? `<button class="btn btn-sm btn-primary ms-auto" id="add"><i class="bi bi-plus-lg"></i></button>` : ""}</div><div class="bd p-2" id="list"></div></div>
        <div class="ehs-card mt-3 d-none" id="palCard"><div class="hd"><i class="bi bi-webcam"></i> Drag onto the plan</div><div class="bd p-2 cc-palette" id="pal"></div></div></div>
      <div class="col-lg-9"><div class="d-flex gap-2 mb-2 align-items-center flex-wrap"><h5 class="mb-0 fw-bold" id="ttl"></h5>
          <span class="ms-auto d-flex gap-2"><button class="btn btn-sm btn-light" id="all"><i class="bi bi-grid-3x3-gap"></i> All cameras of this floor live</button>
          ${admin ? `<button class="btn btn-sm btn-light" id="edit"><i class="bi bi-pencil"></i> Arrange</button><button class="btn btn-sm btn-success d-none" id="save"><i class="bi bi-check2"></i> Save</button>
          <div class="dropdown"><button class="btn btn-sm btn-light" data-bs-toggle="dropdown"><i class="bi bi-three-dots"></i></button><ul class="dropdown-menu dropdown-menu-end">
            <li><a class="dropdown-item" href="#" id="ren">Rename</a></li><li><a class="dropdown-item" href="#" id="img">Change the picture</a></li>
            <li><a class="dropdown-item text-danger" href="#" id="delp">Remove this plan</a></li></ul></div>` : ""}</span></div>
        <div class="cc-plan" id="plan"></div><div class="small text-muted mt-2" id="help"></div>
        <div class="cc-grid mt-3" id="wall" style="--cols:3"></div></div></div>`;
    const box = $("#plan", root);
    async function load(keep) {
      try { [plans, cams] = await Promise.all([C.get("plans").then((r) => r.plans), C.get("cameras").then((r) => r.cameras)]); } catch (e) { return C.fail(e); }
      $("#list", root).innerHTML = plans.map((p) => `<div class="cam ${cur && cur.id === p.id ? "on" : ""}" data-id="${p.id}" style="display:flex;gap:.5rem;padding:.45rem .5rem;border-radius:8px;cursor:pointer">
          <i class="bi bi-layers"></i><div><b>${esc(p.name)}</b><br><small class="text-muted">${esc(p.building || "")} ${p.cameras.length} camera${p.cameras.length === 1 ? "" : "s"}</small></div></div>`).join("")
        || `<div class="text-muted small p-2">No plan yet. ${admin ? "Add a floor plan (a picture or PDF of the building) and place the cameras on it." : ""}</div>`;
      $$("#list [data-id]", root).forEach((el) => (el.onclick = () => open(plans.find((p) => p.id === el.dataset.id))));
      if (plans.length) open(keep && cur ? plans.find((p) => p.id === cur.id) || plans[0] : plans[0]);
      else box.innerHTML = `<div class="ehs-empty"><i class="bi bi-map"></i>No floor plan yet.</div>`;
    }
    function open(p) {
      cur = JSON.parse(JSON.stringify(p)); sel = null; closePop(); dirty = false;
      $$("#list [data-id]", root).forEach((el) => { el.classList.toggle("on", el.dataset.id === p.id); el.style.background = el.dataset.id === p.id ? "var(--ehs-green-soft)" : ""; });
      $("#ttl", root).textContent = `${p.name}${p.building ? " · " + p.building : ""}`;
      draw(); palette(); $("#wall", root).innerHTML = "";
    }
    function draw() {
      const W = cur.width || 1600, H = cur.height || 1000, R = Math.max(14, W / 70);
      const svg = document.createElementNS(NS, "svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.innerHTML = `${cur.image ? `<image href="${cur.image}?v=${encodeURIComponent(cur.updated || "")}" x="0" y="0" width="${W}" height="${H}"/>` :
        `<rect width="${W}" height="${H}" fill="#fbfaf6"/><g stroke="#e6e2d8">${Array.from({ length: Math.ceil(W / 50) }, (_, i) => `<line x1="${i * 50}" y1="0" x2="${i * 50}" y2="${H}"/>`).join("")}</g>`}
        ${(cur.shapes || []).filter((s) => s.type === "label").map((s, i) => `<text class="lbl" data-i="${i}" x="${s.x * W}" y="${s.y * H}" font-size="${R * 1.1}" font-weight="700" fill="#3b463f" text-anchor="middle" paint-order="stroke" stroke="#fff" stroke-width="${R / 3}">${esc(s.text)}</text>`).join("")}`;
      const cones = document.createElementNS(NS, "g");
      cones.setAttribute("class", "cones"); svg.appendChild(cones);
      cur.cameras.forEach((pc) => {
        const cam = cams.find((c) => c.id === pc.camera); if (!cam) return;
        const x = pc.x * W, y = pc.y * H, r = pc.range * W, col = cam.status === "offline" ? "#ce1126" : cam.armed ? "#c98900" : "#0b7a4b";
        const cone = document.createElementNS(NS, "path");          // every cone under every camera: cones never hide a camera
        cone.setAttribute("class", "fov"); cone.dataset.cam = pc.camera; cone.setAttribute("d", wedge(x, y, r, pc.angle, pc.fov));
        Object.entries({ fill: col, "fill-opacity": ".16", stroke: col, "stroke-opacity": ".55", "stroke-width": R / 8, "pointer-events": "none" }).forEach(([k, v]) => cone.setAttribute(k, v));
        cones.appendChild(cone);
        const g = document.createElementNS(NS, "g");
        g.setAttribute("class", "camg" + (sel === pc.camera ? " sel" : "")); g.dataset.cam = pc.camera;
        g.innerHTML = `<circle class="dot" cx="${x}" cy="${y}" r="${R}" fill="${col}" stroke="#fff" stroke-width="${R / 5}"/>
          <text class="ico" x="${x}" y="${y}" style="font-size:${R}px">${cam.caps && cam.caps.ptz ? "\uF448" : "\uF21C"}</text>
          <text x="${x}" y="${y + R * 2.1}" font-size="${R * 0.8}" font-weight="600" text-anchor="middle" fill="#1b1f1c" paint-order="stroke" stroke="#fff" stroke-width="${R / 4}">${esc(cam.name)}</text>
          ${edit && sel === pc.camera ? `<line x1="${x}" y1="${y}" x2="${x + r * Math.cos(pc.angle * Math.PI / 180)}" y2="${y + r * Math.sin(pc.angle * Math.PI / 180)}" stroke="#0d1f17" stroke-dasharray="${R / 2}"/>
            <circle class="handle" data-h="aim" cx="${x + r * Math.cos(pc.angle * Math.PI / 180)}" cy="${y + r * Math.sin(pc.angle * Math.PI / 180)}" r="${R * 0.6}" fill="#0d1f17" stroke="#fff" stroke-width="3"><title>Drag: direction and reach</title></circle>
            <circle class="handle" data-h="fov" cx="${x + r * Math.cos((pc.angle + pc.fov / 2) * Math.PI / 180)}" cy="${y + r * Math.sin((pc.angle + pc.fov / 2) * Math.PI / 180)}" r="${R * 0.5}" fill="#ffc400" stroke="#fff" stroke-width="3"><title>Drag: how wide it sees</title></circle>
            <g class="handle" data-h="del" transform="translate(${x + R * 1.4},${y - R * 1.4})"><circle r="${R * 0.55}" fill="#ce1126"/><text class="ico" style="font-size:${R * 0.7}px">\uF659</text></g>` : ""}`;
        g.insertAdjacentHTML("afterbegin", `<title>${esc(cam.name)} — ${esc(cam.status)}${cam.armed ? " · armed" : ""}</title>`);
        svg.appendChild(g);
      });
      box.replaceChildren(svg); box.classList.toggle("edit", edit);
      $("#help", root).innerHTML = edit ? "Drag a camera from the list onto the plan · drag it to move · the black handle aims it, the yellow one sets how wide it sees · double-click an empty place to write a room name"
        : "Click a camera to watch it here. Cones light up when the camera sees movement and flash red on an alarm.";
      bind(svg, W, H);
    }
    function pt(svg, e) { const p = svg.createSVGPoint(); p.x = e.clientX; p.y = e.clientY; return p.matrixTransform(svg.getScreenCTM().inverse()); }
    function bind(svg, W, H) {
      let drag = null;
      svg.addEventListener("pointerdown", (e) => {
        const h = e.target.closest(".handle"), g = e.target.closest(".camg");
        if (edit && h && h.dataset.h === "del") { cur.cameras = cur.cameras.filter((c) => c.camera !== sel); sel = null; dirty = true; draw(); palette(); return; }
        if (!g) { if (edit) { sel = null; draw(); } return; }
        const pc = cur.cameras.find((c) => c.camera === g.dataset.cam);
        if (!edit) return showPop(pc, g);
        if (sel !== pc.camera) { sel = pc.camera; draw(); return; }
        drag = { pc, kind: h ? h.dataset.h : "move" }; svg.setPointerCapture(e.pointerId); e.preventDefault();
      });
      svg.addEventListener("pointermove", (e) => {
        if (!drag) return;
        const p = pt(svg, e), pc = drag.pc, cx = pc.x * W, cy = pc.y * H;
        if (drag.kind === "move") { pc.x = Math.max(0, Math.min(1, p.x / W)); pc.y = Math.max(0, Math.min(1, p.y / H)); }
        else if (drag.kind === "aim") { pc.angle = (Math.atan2(p.y - cy, p.x - cx) * 180 / Math.PI + 360) % 360; pc.range = Math.max(0.02, Math.min(1.5, Math.hypot(p.x - cx, p.y - cy) / W)); }
        else if (drag.kind === "fov") { const a = (Math.atan2(p.y - cy, p.x - cx) * 180 / Math.PI + 360) % 360; let d = ((a - pc.angle + 540) % 360) - 180; pc.fov = Math.max(10, Math.min(360, Math.abs(d) * 2)); }
        dirty = true; draw();
      });
      svg.addEventListener("pointerup", () => (drag = null));
      svg.addEventListener("dblclick", (e) => {
        if (!edit) return;
        const lbl = e.target.closest(".lbl");
        if (lbl) { const s = cur.shapes.filter((x) => x.type === "label")[+lbl.dataset.i]; const t = prompt("Room name (empty to remove)", s.text); if (t === null) return;
          if (t) s.text = t; else cur.shapes.splice(cur.shapes.indexOf(s), 1); dirty = true; return draw(); }
        if (e.target.closest(".camg")) return;
        const p = pt(svg, e), t = prompt("Room or area name"); if (!t) return;
        cur.shapes = (cur.shapes || []).concat({ type: "label", x: p.x / W, y: p.y / H, text: t }); dirty = true; draw();
      });
      svg.addEventListener("dragover", (e) => e.preventDefault());
      svg.addEventListener("drop", (e) => {
        e.preventDefault(); const id = e.dataTransfer.getData("text/plain"); if (!id) return;
        const p = pt(svg, e);
        cur.cameras.push({ camera: id, x: p.x / W, y: p.y / H, angle: 270, fov: 90, range: 0.15 }); sel = id; dirty = true; draw(); palette();
      });
    }
    function palette() {
      $("#palCard", root).classList.toggle("d-none", !edit);
      const placed = new Set(cur ? cur.cameras.map((c) => c.camera) : []);
      $("#pal", root).innerHTML = cams.filter((c) => !placed.has(c.id)).map((c) => `<div class="it" draggable="true" data-id="${c.id}"><span class="cc-dot ${esc(c.status)}"></span>${esc(c.name)}</div>`).join("")
        || `<div class="text-muted small">Every camera is on this plan.</div>`;
      $$("#pal .it", root).forEach((el) => el.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/plain", el.dataset.id)));
    }
    function closePop() { if (pop) { pop.tile.player.stop(); pop.remove(); pop = null; } }
    function showPop(pc, g) {
      closePop();
      const cam = cams.find((c) => c.id === pc.camera); if (!cam) return;
      pop = document.createElement("div"); pop.className = "cc-pop";
      const t = C.tile(cam, { actions: ["full", "snap", "replay", "ptz", "talk", "light", "siren", "sound"] }); pop.tile = t;
      pop.appendChild(t);
      pop.insertAdjacentHTML("beforeend", `<div class="ft"><b class="me-auto">${esc(cam.name)}</b><a class="btn btn-sm btn-outline-light" href="/cctv/playback/?cameras=${cam.id}">Playback</a>
        <a class="btn btn-sm btn-outline-light" href="/cctv/events/?cameras=${cam.id}">Events</a><button class="btn btn-sm btn-light" data-close><i class="bi bi-x"></i></button></div>`);
      box.appendChild(pop);
      const r = box.getBoundingClientRect(), gr = g.getBoundingClientRect();
      let left = gr.left - r.left + gr.width / 2 + 16, top = gr.top - r.top - 40;
      if (left + 380 > r.width) left = Math.max(0, gr.left - r.left - 396);
      pop.style.left = left + "px"; pop.style.top = Math.max(0, Math.min(top, r.height - 300)) + "px";
      $("[data-close]", pop).onclick = closePop;
    }
    async function live() {
      clearTimeout(liveT);
      if (!document.hidden && cur && !edit) {
        try {
          const r = await C.get("live");
          $$(".camg", box).forEach((g) => {
            const s = r.cameras[g.dataset.cam]; if (!s) return;
            g.classList.toggle("hot", !!s.hot || s.motion > 0.003); g.classList.toggle("alarm", !!s.alarm);
            const cone = $(`.fov[data-cam="${g.dataset.cam}"]`, box);
            if (cone) { cone.setAttribute("fill-opacity", Math.min(0.5, 0.14 + s.motion * 3 + (s.hot ? 0.15 : 0)).toFixed(2));
              cone.setAttribute("stroke-width", s.alarm ? (cur.width || 1600) / 160 : (cur.width || 1600) / 560); }
          });
        } catch (e) { /* busy */ }
      }
      liveT = setTimeout(live, 1500);
    }
    const save = async () => {
      try { const r = await C.post(`plans/${cur.id}`, { cameras: cur.cameras, shapes: cur.shapes || [] }); cur = r.plan; dirty = false; C.toast("Plan saved");
        plans = plans.map((p) => (p.id === cur.id ? r.plan : p)); } catch (e) { C.fail(e); }
    };
    if (admin) {
      $("#edit", root).onclick = () => { edit = !edit; closePop(); $("#edit", root).classList.toggle("btn-dark", edit); $("#save", root).classList.toggle("d-none", !edit); draw(); palette(); if (!edit && dirty) save(); };
      $("#save", root).onclick = save;
      $("#add", root).onclick = () => C.modal({ title: "Add a floor plan", ok: "Add", body: `<label class="form-label">Name</label><input class="form-control mb-2" name="name" value="Ground floor">
          <label class="form-label">Building (optional)</label><input class="form-control mb-2" name="building">
          <label class="form-label">Floor number</label><input class="form-control mb-2" name="level" type="number" value="0">
          <label class="form-label">Plan (picture or PDF — leave empty for a blank grid)</label><input class="form-control" type="file" name="image" accept="image/*,.pdf">`,
        onOk: async (el) => { const f = new FormData(); ["name", "building", "level"].forEach((k) => f.append(k, C.val(el, k)));
          const file = el.querySelector("[name=image]").files[0]; if (file) f.append("image", file);
          const r = await C.req("POST", "plans", undefined, f); cur = r.plan; await load(true); edit = true; $("#edit", root).click(); $("#edit", root).click(); } });
      $("#ren", root).onclick = (e) => { e.preventDefault(); if (!cur) return; const n = prompt("Name", cur.name); if (n) C.post(`plans/${cur.id}`, { name: n }).then(() => load(true)).catch(C.fail); };
      $("#img", root).onclick = (e) => { e.preventDefault(); if (!cur) return; const i = document.createElement("input"); i.type = "file"; i.accept = "image/*,.pdf";
        i.onchange = async () => { const f = new FormData(); f.append("image", i.files[0]); try { await C.req("POST", `plans/${cur.id}`, undefined, f); load(true); } catch (er) { C.fail(er); } }; i.click(); };
      $("#delp", root).onclick = async (e) => { e.preventDefault(); if (cur && await C.confirm("Remove this plan?", "The cameras stay; only the plan goes.", "Remove", true)) { await C.del(`plans/${cur.id}`).catch(C.fail); cur = null; load(); } };
    }
    $("#all", root).onclick = () => {
      const w = $("#wall", root);
      if (w.childElementCount) { $$(".cc-tile", w).forEach((t) => t.player.stop()); w.innerHTML = ""; return; }
      (cur ? cur.cameras : []).forEach((pc) => { const cam = cams.find((c) => c.id === pc.camera); if (cam) { const t = C.tile(cam); t.addEventListener("dblclick", () => C.bigView(cam)); w.appendChild(t); } });
    };
    window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
    await load(); live();
  };
})();
