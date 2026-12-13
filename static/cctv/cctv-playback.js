/* CCTV › Playback — up to 9 cameras played in step, a zoomable timeline (recordings, movement, events, alarms),
   speed from ¼× to 16×, frame by frame, jump between events, gaps skipped, marks in / out sent to the studio. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16];
  const COL = { rec: "#1f6f4c", motion: "#c98900", event: "#e8552f" };
  const KCOL = { person: "#ff5a36", vehicle: "#3d8bfd", animal: "#9b6bd6", line: "#ff2d55", loiter: "#ff9f0a", zone: "#ffcc00", tamper: "#ffffff",
    sound: "#30d5c8", offline: "#8e8e93", online: "#19c37d", bookmark: "#ffd60a", manual: "#ff3b30", motion: "#c98900" };
  const HEVC = (() => { const v = document.createElement("video"); return !!(v.canPlayType('video/mp4; codecs="hvc1.1.6.L153.B0"') || v.canPlayType('video/mp4; codecs="hev1.1.6.L153.B0"')); })();

  C.playback = async function (root) {
    const qs = new URLSearchParams(location.search);
    let cams = [], sel = (qs.get("cameras") || "").split(",").filter(Boolean), T = +qs.get("t") || Date.now() - 30000;
    let playing = false, speed = 1, span = 3 * 3600e3, center = T, data = {}, loaded = [0, 0], players = [], markIn = null, markOut = null;
    root.innerHTML = `<div class="cc-play"><div class="cc-side"><div class="fw-bold small text-muted text-uppercase mb-1">Cameras</div><div id="camList"></div>
        <hr><label class="form-label">Go to</label><input type="datetime-local" class="form-control form-control-sm mb-2" id="goto">
        <label class="form-check small"><input type="checkbox" class="form-check-input" id="skip" checked> Skip time with no recording</label>
        <hr><div class="fw-bold small text-muted text-uppercase mb-1">Events in view</div><div id="evList" class="small" style="max-height:340px;overflow:auto"></div></div>
      <div><div class="cc-pgrid" id="pgrid"></div>
        <div class="cc-controls">
          <button class="btn" id="bEvPrev" title="Previous event (Shift+←)"><i class="bi bi-skip-start-fill"></i></button>
          <button class="btn" id="bBack" title="10 s back (←)"><i class="bi bi-arrow-counterclockwise"></i></button>
          <button class="btn" id="bFrameB" title="One frame back (,)"><i class="bi bi-chevron-bar-left"></i></button>
          <button class="btn fs-5" id="bPlay" title="Play / pause (space)"><i class="bi bi-play-fill"></i></button>
          <button class="btn" id="bFrameF" title="One frame forward (.)"><i class="bi bi-chevron-bar-right"></i></button>
          <button class="btn" id="bFwd" title="10 s forward (→)"><i class="bi bi-arrow-clockwise"></i></button>
          <button class="btn" id="bEvNext" title="Next event (Shift+→)"><i class="bi bi-skip-end-fill"></i></button>
          <span class="spd" id="spd" title="Speed (− / +)">1×</span><span class="clock" id="clock"></span>
          <span class="ms-auto d-flex gap-1 flex-wrap">
            <button class="btn" id="bIn" title="Mark the start of a clip ([)"><i class="bi bi-box-arrow-in-right"></i> In</button>
            <button class="btn" id="bOut" title="Mark the end of a clip (])"><i class="bi bi-box-arrow-left"></i> Out</button>
            <button class="btn" id="bClip" title="Make evidence from the marked part"><i class="bi bi-film"></i> To evidence</button>
            <button class="btn" id="bSnap" title="Save a picture of this moment"><i class="bi bi-camera"></i></button>
            <button class="btn" id="bDl" title="Download the original recording file"><i class="bi bi-download"></i></button>
            <a class="btn" id="bLive" href="/cctv/" title="Back to live"><i class="bi bi-broadcast"></i> Live</a></span></div>
        <div class="cc-tl" id="tl"><canvas></canvas><div class="hover"><img><span></span></div></div>
        <div class="cc-legend"><span><i style="background:${COL.rec}"></i>Recording</span><span><i style="background:${COL.motion}"></i>Movement</span>
          <span><i style="background:${COL.event}"></i>Event</span><span><i style="background:#ff2d55;width:8px"></i>Alarm</span>
          <span class="ms-auto">Scroll to zoom · drag to move · click to jump</span></div></div></div>`;
    const tl = $("#tl", root), cv = $("canvas", tl), ctx = cv.getContext("2d"), hover = $(".hover", tl);
    try { cams = (await C.get("cameras")).cameras; } catch (e) { return C.fail(e); }
    if (!sel.length) sel = cams.filter((c) => c.enabled).slice(0, 4).map((c) => c.id);
    sel = sel.filter((id) => cams.some((c) => c.id === id || c.slug === id)).map((id) => (cams.find((c) => c.id === id || c.slug === id) || {}).id);

    function camList() {
      $("#camList", root).innerHTML = cams.map((c) => `<div class="cam ${sel.includes(c.id) ? "on" : ""}" data-id="${c.id}"><span class="cc-dot ${esc(c.status)}"></span>
        <span class="text-truncate">${esc(c.name)}</span>${sel.includes(c.id) ? '<i class="bi bi-check2 ms-auto"></i>' : ""}</div>`).join("") || `<div class="text-muted small">No cameras.</div>`;
      $$(".cam", root).forEach((el) => (el.onclick = () => {
        const id = el.dataset.id;
        sel = sel.includes(id) ? sel.filter((x) => x !== id) : sel.concat(id).slice(-9);
        camList(); build(); loaded = [0, 0]; fetchData(true);
      }));
    }
    // ------------------------------------------------------------ players
    function build() {
      players.forEach((p) => { p.v.pause(); p.v.removeAttribute("src"); p.v.load(); });
      const g = $("#pgrid", root);
      g.style.setProperty("--cols", sel.length <= 1 ? 1 : sel.length <= 4 ? 2 : 3);
      g.innerHTML = "";
      players = sel.map((id) => {
        const cam = cams.find((c) => c.id === id);
        const t = document.createElement("div"); t.className = "cc-tile";
        t.innerHTML = `<div class="cc-media"><video playsinline muted preload="auto"></video></div><div class="cc-over">${C.privacySvg(cam.privacy)}</div>
          <div class="cc-cap"><span class="cc-dot ${esc(cam.status)}"></span><b>${esc(cam.name)}</b><span class="ic"></span></div>
          <div class="cc-msg" style="display:none"><div><i class="bi bi-slash-circle"></i>No recording at this time</div></div>`;
        g.appendChild(t);
        const p = { cam, t, v: $("video", t), rec: null, base: 0, loading: false };
        p.v.addEventListener("ended", () => next(p));
        p.v.addEventListener("error", () => { if (p.rec && !p.h264 && p.rec.codec === "hevc") { p.h264 = true; load(p, T); } });
        if (players.length === 0) p.v.muted = false;
        return p;
      });
      if (!players.length) g.innerHTML = `<div class="cc-empty" style="grid-column:1/-1">Choose cameras on the left.</div>`;
      players.forEach((p) => load(p, T));
    }
    function recT(p) { return p.rec ? new Date(p.rec.start).getTime() + (p.base + p.v.currentTime) * 1000 : null; }
    async function load(p, t) {
      p.loading = true;
      let r;
      try { r = await C.get(`play?camera=${p.cam.id}&t=${new Date(t).toISOString()}`); } catch (e) { p.loading = false; return; }
      p.loading = false;
      const rec = r.recording;
      const msg = $(".cc-msg", p.t);
      if (!rec || new Date(rec.start).getTime() > t + 1500) {
        p.rec = rec && new Date(rec.start).getTime() - t < 2 * 3600e3 ? rec : null; p.waiting = !!p.rec;
        msg.style.display = ""; p.v.removeAttribute("src"); return;
      }
      msg.style.display = "none";
      const useH264 = (rec.codec === "hevc" && !HEVC) || p.h264;
      p.rec = rec; p.base = useH264 ? r.offset : 0; p.waiting = false;
      const src = useH264 ? `${rec.h264}?t=${r.offset}` : rec.url;
      $(".ic", p.t).innerHTML = `<span class="cc-badge">${esc(rec.codec || "")} ${rec.width ? rec.width + "×" + rec.height : ""}</span>${rec.audio ? '<i class="bi bi-volume-up"></i>' : ""}`;
      if (p.v.getAttribute("src") !== src) {
        p.v.src = src;
        await new Promise((res) => { p.v.addEventListener("loadedmetadata", res, { once: true }); setTimeout(res, 8000); });
      }
      if (!useH264) { try { p.v.currentTime = r.offset; } catch (e) { /* not seekable yet */ } }
      p.v.playbackRate = speed;
      if (playing) p.v.play().catch(() => {});
    }
    async function next(p) {
      if (!p.rec) return;
      const end = new Date(p.rec.end).getTime();
      let r;
      try { r = await C.get(`play?camera=${p.cam.id}&t=${new Date(end + 50).toISOString()}&dir=next`); } catch (e) { return; }
      if (r.recording && new Date(r.recording.start).getTime() - end < 3000) {
        await load(p, new Date(r.recording.start).getTime() + 20);
      } else { p.rec = r.recording; p.waiting = !!r.recording; $(".cc-msg", p.t).style.display = ""; }
    }
    function seek(t) {
      T = t; center = Math.abs(t - center) > span * 0.45 ? t : center;
      players.forEach((p) => {
        const s = p.rec ? new Date(p.rec.start).getTime() : 0, e = p.rec ? new Date(p.rec.end).getTime() : 0;
        if (p.rec && !p.base && t >= s && t < e && p.v.getAttribute("src")) { p.v.currentTime = (t - s) / 1000; $(".cc-msg", p.t).style.display = "none"; }
        else load(p, t);
      });
      drawTl(); fetchData();
      history.replaceState(null, "", `?cameras=${sel.join(",")}&t=${Math.round(T)}`);
    }
    function setPlaying(on) {
      playing = on; $("#bPlay", root).innerHTML = `<i class="bi bi-${on ? "pause" : "play"}-fill"></i>`;
      players.forEach((p) => { if (on && p.rec && !p.waiting) p.v.play().catch(() => {}); else p.v.pause(); });
    }
    let last = performance.now();
    function tick(now) {
      const dt = now - last; last = now;
      if (playing) {
        const lead = players.find((p) => p.rec && !p.waiting && !p.v.paused && p.v.readyState > 2);
        if (lead) T = recT(lead);
        else {
          T += dt * speed;
          if ($("#skip", root).checked && players.length && players.every((p) => !p.rec || p.waiting)) {
            const nxt = players.map((p) => p.rec && new Date(p.rec.start).getTime()).filter((x) => x && x > T).sort()[0];
            if (nxt) seek(nxt);
          }
        }
        players.forEach((p) => {
          if (p === lead) return;
          if (p.waiting && p.rec && T >= new Date(p.rec.start).getTime()) { p.waiting = false; load(p, T); return; }
          const rt = recT(p);
          if (rt !== null && !p.base && Math.abs(rt - T) > 800 && p.v.readyState > 0 && !p.loading) p.v.currentTime = (T - new Date(p.rec.start).getTime()) / 1000;
          if (p.rec && rt !== null && T > new Date(p.rec.end).getTime() + 1000 && !p.loading) load(p, T);
        });
        if (T > Date.now()) { setPlaying(false); T = Date.now(); }
        if (T > center + span * 0.4 || T < center - span * 0.5) { center = T + span * 0.3; fetchData(); }
      }
      $("#clock", root).textContent = new Date(T).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
      drawTl();
      requestAnimationFrame(tick);
    }
    // ------------------------------------------------------------ timeline data
    let fetching = false;
    async function fetchData(force) {
      const a = center - span, b = center + span;
      if (!force && (fetching || (a >= loaded[0] && b <= loaded[1]) || !sel.length)) return;
      fetching = true;
      try {
        const r = await C.get(`timeline?cameras=${sel.join(",")}&start=${new Date(a).toISOString()}&end=${new Date(Math.min(b, Date.now() + 60000)).toISOString()}`);
        data = r.cameras; loaded = [a, b];
        evList();
      } catch (e) { /* later */ } finally { fetching = false; }
    }
    function allEvents() {
      return Object.entries(data).flatMap(([cid, d]) => d.events.map((e) => Object.assign({ cam: cid }, e))).sort((x, y) => new Date(x.s) - new Date(y.s));
    }
    function evList() {
      const a = center - span / 2, b = center + span / 2;
      const evs = allEvents().filter((e) => { const t = new Date(e.s).getTime(); return t >= a && t <= b && e.k !== "online"; }).slice(-150).reverse();
      $("#evList", root).innerHTML = evs.map((e) => `<div class="d-flex gap-2 align-items-center py-1 border-bottom" role="button" data-t="${new Date(e.s).getTime()}">
        <i class="bi ${C.KIND_ICON[e.k] || "bi-dot"}" style="color:${KCOL[e.k] || "#999"}"></i><span class="text-truncate">${esc(e.l || e.k)}</span>
        ${e.a ? '<span class="badge text-bg-danger">alarm</span>' : ""}<span class="ms-auto text-muted">${C.time(e.s, false)}</span></div>`).join("") || `<div class="text-muted">Nothing in this part of the timeline.</div>`;
      $$("[data-t]", $("#evList", root)).forEach((el) => (el.onclick = () => seek(+el.dataset.t - 3000)));
    }
    // ------------------------------------------------------------ timeline drawing
    const STEPS = [60e3, 300e3, 900e3, 1800e3, 3600e3, 3 * 3600e3, 6 * 3600e3, 12 * 3600e3, 86400e3];
    function x2t(x) { return center - span / 2 + (x / cv.clientWidth) * span; }
    function t2x(t) { return ((t - (center - span / 2)) / span) * cv.clientWidth; }
    function drawTl() {
      const lanes = Math.max(1, sel.length), H = 30 + lanes * 20 + 6, W = tl.clientWidth, dpr = window.devicePixelRatio || 1;
      if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = W * dpr; cv.height = H * dpr; cv.style.height = H + "px"; }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = "#0f1a15"; ctx.fillRect(0, 0, W, H);
      // labels are measured before the step is chosen, and one that would touch the last is skipped
      ctx.font = "11px system-ui"; ctx.textBaseline = "top";
      const clock = (d) => (window.EHS && EHS.axis ? EHS.axis.clock(d, true) : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
      const need = ctx.measureText(clock(new Date(2026, 0, 1, 12, 59))).width + 22;
      const step = STEPS.find((s) => (s / span) * W >= need) || 86400e3;
      const tz = new Date(center).getTimezoneOffset() * 60e3;
      let lastR = -1e9;
      for (let t = Math.floor((center - span / 2 - tz) / step) * step + tz; t < center + span / 2; t += step) {
        const x = t2x(t), d = new Date(t), mid = d.getHours() === 0 && d.getMinutes() === 0;
        ctx.fillStyle = mid ? "#3c5e4d" : "#22342b"; ctx.fillRect(x, 0, mid ? 2 : 1, H);
        const lbl = mid ? d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }) : clock(d);
        ctx.font = mid ? "600 11px system-ui" : "11px system-ui";
        const w = ctx.measureText(lbl).width;
        if (x + 4 < lastR + 10 || x + 4 + w > W) continue;
        ctx.fillStyle = mid ? "#e3f3ea" : "#9ab8a8";
        ctx.fillText(lbl, x + 4, 6); lastR = x + 4 + w;
      }
      ctx.font = "11px system-ui";
      sel.forEach((id, i) => {
        const y = 28 + i * 20, d = data[id];
        ctx.fillStyle = "#16241d"; ctx.fillRect(0, y, W, 16);
        if (d) {
          d.rec.forEach((r) => { const a = t2x(new Date(r.s)), b = t2x(new Date(r.e)); if (b < 0 || a > W) return; ctx.fillStyle = COL[r.k]; ctx.fillRect(a, y + 2, Math.max(1, b - a), 12); });
          d.events.forEach((e) => {
            if (e.k === "online") return;
            const a = t2x(new Date(e.s)), b = Math.max(a + 2, t2x(new Date(e.e)));
            if (b < 0 || a > W) return;
            ctx.fillStyle = KCOL[e.k] || "#fff"; ctx.globalAlpha = e.k === "motion" ? 0.35 : 0.95;
            ctx.fillRect(a, y + (e.k === "motion" ? 10 : 0), b - a, e.k === "motion" ? 6 : 4); ctx.globalAlpha = 1;
            if (e.a) { ctx.fillStyle = "#ff2d55"; ctx.beginPath(); ctx.moveTo(a, y + 16); ctx.lineTo(a - 4, y + 22); ctx.lineTo(a + 4, y + 22); ctx.fill(); }
          });
        }
        ctx.fillStyle = "rgba(10,18,14,.7)"; const cam = cams.find((c) => c.id === id);
        const name = cam ? cam.name : ""; const w = ctx.measureText(name).width + 8;
        ctx.fillRect(0, y, w, 16); ctx.fillStyle = "#d9ebe1"; ctx.fillText(name, 4, y + 2);
      });
      if (markIn) { const a = t2x(markIn), b = markOut ? t2x(markOut) : t2x(T); ctx.fillStyle = "rgba(255,196,0,.25)"; ctx.fillRect(a, 22, b - a, H - 22); ctx.fillStyle = "#ffc400"; ctx.fillRect(a, 22, 2, H - 22); if (markOut) ctx.fillRect(b - 2, 22, 2, H - 22); }
      const nx = t2x(Date.now()); ctx.fillStyle = "#3d8bfd"; ctx.fillRect(nx, 0, 2, H);
      const px = t2x(T); ctx.fillStyle = "#fff"; ctx.fillRect(px - 1, 0, 2, H);
      ctx.beginPath(); ctx.moveTo(px - 6, 0); ctx.lineTo(px + 6, 0); ctx.lineTo(px, 8); ctx.fill();
    }
    // ------------------------------------------------------------ timeline input
    let drag = null, moved = false, hoverT = null;
    tl.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, c: center }; moved = false; tl.setPointerCapture(e.pointerId); });
    tl.addEventListener("pointermove", (e) => {
      const r = tl.getBoundingClientRect(), x = e.clientX - r.left;
      if (drag) { const dx = e.clientX - drag.x; if (Math.abs(dx) > 3) moved = true; center = drag.c - (dx / cv.clientWidth) * span; drawTl(); hover.style.display = "none"; return; }
      const t = x2t(x), lane = Math.floor((e.clientY - r.top - 28) / 20), cid = sel[lane];
      if (!cid) { hover.style.display = "none"; return; }
      hover.style.left = x + "px"; hover.style.display = "block";
      $("span", hover).textContent = C.when(t);
      clearTimeout(hoverT);
      hoverT = setTimeout(() => { $("img", hover).src = `${C.API}thumb?camera=${cid}&t=${new Date(Math.round(t / 5000) * 5000).toISOString()}&w=220`; }, 120);
    });
    tl.addEventListener("pointerleave", () => (hover.style.display = "none"));
    tl.addEventListener("pointerup", (e) => {
      const r = tl.getBoundingClientRect();
      if (drag && !moved) seek(Math.min(Date.now(), x2t(e.clientX - r.left)));
      drag = null; fetchData();
    });
    $("img", hover).onerror = function () { this.removeAttribute("src"); };
    tl.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = tl.getBoundingClientRect(), t = x2t(e.clientX - r.left);
      const ns = Math.max(120e3, Math.min(14 * 86400e3, span * (e.deltaY > 0 ? 1.25 : 0.8)));
      center = t - ((e.clientX - r.left) / cv.clientWidth - 0.5) * ns; span = ns;
      drawTl(); clearTimeout(tl._f); tl._f = setTimeout(fetchData, 250); evList();
    }, { passive: false });
    // ------------------------------------------------------------ controls
    const frame = (dir) => { setPlaying(false); seek(T + dir * 1000 / 12); };
    const jumpEvent = (dir) => {
      const evs = allEvents().filter((e) => e.k !== "online" && e.k !== "motion"), t0 = T + dir * 1500;
      const e = dir > 0 ? evs.find((x) => new Date(x.s).getTime() > t0) : evs.reverse().find((x) => new Date(x.s).getTime() < t0 - 3000);
      if (e) seek(new Date(e.s).getTime() - 3000); else C.toast(dir > 0 ? "No later event in view" : "No earlier event in view");
    };
    $("#bPlay", root).onclick = () => setPlaying(!playing);
    $("#bBack", root).onclick = () => seek(T - 10000);
    $("#bFwd", root).onclick = () => seek(Math.min(Date.now(), T + 10000));
    $("#bFrameB", root).onclick = () => frame(-1);
    $("#bFrameF", root).onclick = () => frame(1);
    $("#bEvPrev", root).onclick = () => jumpEvent(-1);
    $("#bEvNext", root).onclick = () => jumpEvent(1);
    const setSpeed = (s) => { speed = s; $("#spd", root).textContent = (s < 1 ? (s === 0.25 ? "¼" : "½") : s) + "×"; players.forEach((p) => (p.v.playbackRate = s)); };
    $("#spd", root).onclick = () => setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]);
    $("#bIn", root).onclick = () => { markIn = T; markOut = null; C.toast("Start marked — play on and press Out"); };
    $("#bOut", root).onclick = () => { if (!markIn || T <= markIn) return C.toast("Mark the start first (In)", "error"); markOut = T; C.toast(`Marked ${C.dur((markOut - markIn) / 1000)}`); };
    $("#bClip", root).onclick = () => {
      const a = markIn || T - 30000, b = markOut || (markIn ? T : T + 30000);
      location.href = `/cctv/studio/?camera=${sel[0] || ""}&start=${Math.round(a)}&end=${Math.round(b)}`;
    };
    $("#bSnap", root).onclick = () => {
      const p = players.find((x) => x.rec && x.v.videoWidth); if (!p) return C.toast("Nothing is playing", "error");
      const c = document.createElement("canvas"); c.width = p.v.videoWidth; c.height = p.v.videoHeight;
      const g = c.getContext("2d"); g.drawImage(p.v, 0, 0);
      g.font = `${Math.round(c.height / 28)}px system-ui`; g.fillStyle = "rgba(0,0,0,.6)"; const txt = `${p.cam.name} · ${new Date(T).toLocaleString()}`;
      g.fillRect(10, c.height - c.height / 18 - 14, g.measureText(txt).width + 20, c.height / 18 + 8); g.fillStyle = "#fff"; g.fillText(txt, 20, c.height - 18);
      const a = document.createElement("a"); a.href = c.toDataURL("image/png"); a.download = `${p.cam.name}-${new Date(T).toISOString().slice(0, 19).replace(/[:T]/g, "-")}.png`; a.click();
    };
    $("#bDl", root).onclick = () => { const p = players.find((x) => x.rec); if (p) location.href = `${p.rec.url}?download=1`; };
    $("#goto", root).value = C.localInput(T);
    $("#goto", root).onchange = (e) => { const t = new Date(e.target.value).getTime(); if (t) { center = t; seek(t); } };
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("input,select,textarea")) return;
      if (e.key === " ") { e.preventDefault(); setPlaying(!playing); }
      else if (e.key === "ArrowLeft") e.shiftKey ? jumpEvent(-1) : seek(T - 10000);
      else if (e.key === "ArrowRight") e.shiftKey ? jumpEvent(1) : seek(Math.min(Date.now(), T + 10000));
      else if (e.key === ",") frame(-1);
      else if (e.key === ".") frame(1);
      else if (e.key === "[") $("#bIn", root).click();
      else if (e.key === "]") $("#bOut", root).click();
      else if (e.key === "+" || e.key === "=") setSpeed(SPEEDS[Math.min(SPEEDS.length - 1, SPEEDS.indexOf(speed) + 1)]);
      else if (e.key === "-") setSpeed(SPEEDS[Math.max(0, SPEEDS.indexOf(speed) - 1)]);
    });
    window.addEventListener("resize", drawTl);
    if (!qs.get("t") && sel.length) {                // no time asked: the latest recording of the chosen cameras
      const last = await Promise.all(sel.map((id) => C.get(`play?camera=${id}&t=${new Date().toISOString()}&dir=prev`).catch(() => ({}))));
      const ends = last.map((r) => r.recording && new Date(r.recording.end).getTime()).filter(Boolean);
      if (ends.length && !last.some((r) => r.recording && new Date(r.recording.end).getTime() > T)) T = Math.max(...ends) - 20000;
      center = T;
    }
    camList(); build(); await fetchData(true); seek(T);
    requestAnimationFrame(tick);
  };
})();
