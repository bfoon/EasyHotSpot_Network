/* CCTV › Live view — the video wall: layouts, groups, tours, drag to arrange, what moves drawn live, full screen. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem("cc." + k)) ?? d; } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem("cc." + k, JSON.stringify(v)); } catch (e) { /* private mode */ } } };
  const LAYOUTS = [["1", 1], ["4", 2], ["9", 3], ["16", 4], ["25", 5], ["1+5", "focus6"], ["1+12", "focus"]];

  C.live = async function (root, admin) {
    let cams = [], layout = store.get("layout", "9"), group = store.get("group", ""), page = 0, quality = store.get("quality", "sub"),
      mode = store.get("mode", "auto"), boxes = store.get("boxes", true), tour = null, liveT = null;
    root.innerHTML = `<div class="cc-wall-wrap" id="wall"><div class="cc-toolbar">
        <div class="btn-group">${LAYOUTS.map(([k]) => `<button class="btn btn-sm" data-l="${k}" title="${k} cameras">${k}</button>`).join("")}</div>
        <select class="form-select form-select-sm" id="grp"></select>
        <button class="btn btn-sm" id="prev"><i class="bi bi-chevron-left"></i></button><span id="pg" class="small"></span><button class="btn btn-sm" id="next"><i class="bi bi-chevron-right"></i></button>
        <button class="btn btn-sm" id="tour" title="Go through the pages by itself"><i class="bi bi-play-circle"></i> Tour</button>
        <button class="btn btn-sm ${boxes ? "on" : ""}" id="boxes" title="Draw what moves"><i class="bi bi-bounding-box"></i> What moves</button>
        <select class="form-select form-select-sm" id="q"><option value="sub">Small streams (light)</option><option value="main">Full quality</option></select>
        <select class="form-select form-select-sm" id="mode"><option value="auto">Video (auto)</option><option value="webrtc">Lowest delay (WebRTC)</option><option value="mse">Video (MSE)</option><option value="snapshot">Pictures (slow links)</option></select>
        <button class="btn btn-sm ms-auto" id="fs" title="Full screen"><i class="bi bi-fullscreen"></i></button></div>
      <div class="cc-grid" id="grid"></div></div>
      <div class="d-flex gap-3 small text-muted mt-2 flex-wrap"><span><i class="bi bi-mouse"></i> Double-click a camera for large view · scroll in large view to zoom</span>
        <span><i class="bi bi-arrows-move"></i> Drag cameras to arrange them</span><span id="engineNote"></span></div>`;
    $("#q", root).value = quality; $("#mode", root).value = mode;
    const grid = $("#grid", root);

    async function load() {
      try { cams = (await C.get("cameras")).cameras.filter((c) => c.enabled); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const order = store.get("order", null);
      if (order && !admin) cams.sort((a, b) => (order.indexOf(a.id) + 1 || 999) - (order.indexOf(b.id) + 1 || 999));
      const groups = [...new Set(cams.map((c) => c.location).filter(Boolean))].sort();
      $("#grp", root).innerHTML = `<option value="">All cameras (${cams.length})</option>` + groups.map((g) => `<option ${g === group ? "selected" : ""}>${esc(g)}</option>`).join("");
      const me = await C.me();
      $("#engineNote", root).innerHTML = me.engine && me.engine.running ? `<i class="bi bi-broadcast"></i> Live video through the box's streaming engine`
        : `<i class="bi bi-image"></i> Pictures every second — install the streaming engine for live video (CCTV › Settings)`;
      draw();
    }
    function perPage() { const l = LAYOUTS.find((x) => x[0] === layout); return typeof l[1] === "number" ? l[1] * l[1] : layout === "focus" || layout === "1+12" ? 13 : 6; }
    function shown() { return cams.filter((c) => !group || c.location === group); }
    function draw() {
      $$(".cc-tile", grid).forEach((t) => t.player && t.player.stop());
      const list = shown(), n = perPage(), pages = Math.max(1, Math.ceil(list.length / n));
      page = Math.min(page, pages - 1);
      $("#pg", root).textContent = `${page + 1} / ${pages}`;
      const l = LAYOUTS.find((x) => x[0] === layout);
      grid.className = "cc-grid" + (typeof l[1] === "string" ? " " + l[1] : "");
      grid.style.setProperty("--cols", typeof l[1] === "number" ? l[1] : 3);
      $$("[data-l]", root).forEach((b) => b.classList.toggle("on", b.dataset.l === layout));
      grid.innerHTML = "";
      if (!cams.length) {
        grid.innerHTML = `<div class="cc-empty" style="grid-column:1/-1"><i class="bi bi-camera-video fs-1 d-block mb-2"></i>No cameras yet.
          ${admin ? `<div class="mt-2"><a class="btn btn-success" href="/cctv/cameras/?add=1"><i class="bi bi-plus-lg"></i> Add a camera</a></div>` : ""}</div>`;
        return;
      }
      list.slice(page * n, page * n + n).forEach((cam) => {
        const t = C.tile(cam, { sub: quality === "sub" && n > 1, mode, actions: ["full", "snap", "replay", "bookmark", "ptz", "talk", "light", "siren", "sound"] });
        t.draggable = true;
        t.addEventListener("dblclick", () => C.bigView(cam));
        t.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", cam.id); t.classList.add("drag"); });
        t.addEventListener("dragend", () => t.classList.remove("drag"));
        t.addEventListener("dragover", (e) => { e.preventDefault(); t.classList.add("over"); });
        t.addEventListener("dragleave", () => t.classList.remove("over"));
        t.addEventListener("drop", (e) => {
          e.preventDefault(); t.classList.remove("over");
          const from = cams.findIndex((c) => c.id === e.dataTransfer.getData("text/plain")), to = cams.findIndex((c) => c.id === cam.id);
          if (from < 0 || to < 0 || from === to) return;
          cams.splice(to, 0, cams.splice(from, 1)[0]);
          store.set("order", cams.map((c) => c.id));
          if (admin) C.post("cameras/order", { ids: cams.map((c) => c.id) }).catch(() => {});
          draw();
        });
        grid.appendChild(t);
      });
    }
    async function overlays() {
      clearTimeout(liveT);
      if (!document.hidden) {
        try {
          const r = await C.get("live");
          $$(".cc-tile", grid).forEach((t) => {
            const s = r.cameras[t.dataset.cam]; if (!s) return;
            $(".cc-motionbar", t).style.width = Math.min(100, s.motion * 400) + "%";
            t.classList.toggle("motion", s.motion > 0.002);
            t.classList.toggle("alarm", !!s.alarm);
            $(".cc-dot", t).className = "cc-dot " + s.status;
            const msg = $(".cc-msg", t); if (s.status === "offline") msg.style.display = "";
            const svg = $(".cc-boxes", t);
            svg.innerHTML = boxes ? (s.boxes || []).map((b) => `<rect x="${b[0]}" y="${b[1]}" width="${b[2] - b[0]}" height="${b[3] - b[1]}" fill="none" stroke="#ffc400" stroke-width="0.004" vector-effect="non-scaling-stroke" style="stroke-width:2px"/>`).join("") : "";
          });
        } catch (e) { /* box busy */ }
      }
      liveT = setTimeout(overlays, 1000);
    }
    $$("[data-l]", root).forEach((b) => (b.onclick = () => { layout = b.dataset.l; store.set("layout", layout); page = 0; draw(); }));
    $("#grp", root).onchange = (e) => { group = e.target.value; store.set("group", group); page = 0; draw(); };
    $("#prev", root).onclick = () => { page = Math.max(0, page - 1); draw(); };
    $("#next", root).onclick = () => { const pages = Math.ceil(shown().length / perPage()); page = (page + 1) % Math.max(1, pages); draw(); };
    $("#q", root).onchange = (e) => { quality = e.target.value; store.set("quality", quality); draw(); };
    $("#mode", root).onchange = (e) => { mode = e.target.value; store.set("mode", mode); draw(); };
    $("#boxes", root).onclick = (e) => { boxes = !boxes; store.set("boxes", boxes); e.currentTarget.classList.toggle("on", boxes); };
    $("#fs", root).onclick = () => { const w = $("#wall", root); document.fullscreenElement ? document.exitFullscreen() : w.requestFullscreen && w.requestFullscreen(); };
    $("#tour", root).onclick = (e) => {
      const b = e.currentTarget;
      if (tour) { clearInterval(tour); tour = null; b.classList.remove("on"); return; }
      b.classList.add("on");
      tour = setInterval(() => $("#next", root).click(), (store.get("tourSeconds", 15)) * 1000);
    };
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("input,select,textarea") || document.querySelector(".modal.show")) return;
      if (e.key === "ArrowRight") $("#next", root).click();
      if (e.key === "ArrowLeft") $("#prev", root).click();
      if (/^[1-7]$/.test(e.key)) { layout = LAYOUTS[+e.key - 1][0]; store.set("layout", layout); page = 0; draw(); }
      if (e.key === "f") $("#fs", root).click();
    });
    document.addEventListener("cc-alarm", (ev) => {      // an alarm: its camera to the front of the wall
      const id = ev.detail[ev.detail.length - 1].camera;
      const i = cams.findIndex((c) => c.id === id);
      if (i < 0) return;
      const t = $(`.cc-tile[data-cam="${id}"]`, grid);
      if (t) { t.classList.add("alarm"); return; }
      cams.unshift(cams.splice(i, 1)[0]); page = 0; draw();
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) draw(); else $$(".cc-tile", grid).forEach((t) => t.player && t.player.stop(true)); });
    await load();
    overlays();
  };
})();
