/* CCTV › Events & search — search in plain words ("person in a red shirt at the gate last night"), colour swatches
   for tops, bottoms and vehicles, kinds, cameras, dates; results ranked by how well they match; an alarm inbox;
   each event with its picture, what the box saw, the AI description, play back, similar ones, add to a case. */
(function () {
  "use strict";
  const C = window.EHC, $ = C.$, $$ = C.$$, esc = C.esc;
  const KINDS = [["person", "People"], ["vehicle", "Vehicles"], ["animal", "Animals"], ["line", "Line crossed"], ["loiter", "Loitering"],
    ["zone", "Entered area"], ["tamper", "Tampering"], ["sound", "Loud sound"], ["motion", "Motion"], ["offline", "Offline"], ["bookmark", "Bookmarks"]];
  const EXAMPLES = ["person in a red shirt last night", "white car yesterday after 6pm", "someone loitering this week", "people at the gate between 2pm and 4pm",
    "person with blue trousers today", "loud noise", "camera covered", "alarms today"];

  C.events = async function (root) {
    const qs = new URLSearchParams(location.search);
    const st = { q: qs.get("q") || "", kinds: new Set(), upper: new Set(), lower: new Set(), color: new Set(), cams: new Set((qs.get("cameras") || "").split(",").filter(Boolean)),
      start: "", end: "", alarm: false, starred: false, open: qs.get("open") === "1", page: 0 };
    let cams = [], me = await C.me();
    try { cams = (await C.get("cameras")).cameras; } catch (e) { /* none */ }
    const sw = (part) => Object.entries(C.COLORS).map(([n, c]) => `<span class="cc-swatch" title="${n}" data-p="${part}" data-c="${n}" style="background:${c}"></span>`).join("");
    root.innerHTML = `<div class="cc-search"><i class="bi bi-search text-muted"></i><input id="q" placeholder="Describe what you look for — e.g. ${esc(EXAMPLES[0])}" value="${esc(st.q)}" autocomplete="off">
        <button class="btn btn-primary" id="go">Search</button></div>
      <div class="cc-chips" id="chips"></div>
      <div class="ehs-card mb-3"><div class="bd py-2"><div class="cc-filters">
        <div class="grp"><span class="text-muted">What</span>${KINDS.map(([k, l]) => `<button class="btn btn-sm btn-light" data-k="${k}"><i class="bi ${C.KIND_ICON[k]}"></i> ${l}</button>`).join("")}</div></div>
        <div class="cc-filters mt-2"><div class="grp"><span class="text-muted">Top</span>${sw("upper")}</div><div class="grp"><span class="text-muted">Bottom</span>${sw("lower")}</div>
          <div class="grp"><span class="text-muted">Vehicle</span>${sw("color")}</div></div>
        <div class="cc-filters mt-2"><select class="form-select form-select-sm w-auto" id="cam"><option value="">All cameras</option>${cams.map((c) => `<option value="${c.id}" ${st.cams.has(c.id) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
          <span class="grp">From <input type="datetime-local" class="form-control form-control-sm" id="from"> to <input type="datetime-local" class="form-control form-control-sm" id="to"></span>
          <label class="form-check mb-0"><input type="checkbox" class="form-check-input" id="alarm"> Alarms only</label>
          <label class="form-check mb-0"><input type="checkbox" class="form-check-input" id="open" ${st.open ? "checked" : ""}> Not seen yet</label>
          <label class="form-check mb-0"><input type="checkbox" class="form-check-input" id="starred"> Starred</label>
          <button class="btn btn-sm btn-link" id="clear">Clear</button>
          <span class="ms-auto d-flex gap-2">${me.can_act ? `<button class="btn btn-sm btn-light" id="ackAll"><i class="bi bi-check2-all"></i> Mark every alarm seen</button>
            <button class="btn btn-sm btn-light" id="ai" title="Describe the pictures of the events shown with the AI assistant"><i class="bi bi-stars"></i> Describe with AI</button>` : ""}</span></div></div></div>
      <div class="d-flex align-items-center mb-2"><b id="count"></b><span class="text-muted small ms-2" id="hint"></span></div>
      <div class="cc-results" id="res"></div><div class="text-center my-3"><button class="btn btn-light d-none" id="more">More</button></div>`;
    const res = $("#res", root);
    let shown = [], ncol = 0;
    async function search(append, quiet) {
      if (!append) { st.page = 0; if (!quiet) { res.innerHTML = `<div class="text-center p-5" style="grid-column:1/-1"><div class="spinner-border text-success"></div></div>`; if (window.EHS && EHS.paint) EHS.paint.fresh(res); } }
      const p = new URLSearchParams({ q: st.q, page: st.page, size: 60 });
      if (st.kinds.size) p.set("kinds", [...st.kinds].filter((k) => !["person", "vehicle", "animal"].includes(k)).join(","));
      const objs = [...st.kinds].filter((k) => ["person", "vehicle", "animal"].includes(k)); if (objs.length) p.set("objects", objs.join(","));
      for (const part of ["upper", "lower", "color"]) if (st[part].size) p.set(part, [...st[part]].join(","));
      if (st.cams.size) p.set("cameras", [...st.cams].join(","));
      if (st.start) p.set("start", new Date(st.start).toISOString());
      if (st.end) p.set("end", new Date(st.end).toISOString());
      if (st.alarm) p.set("alarm", "1"); if (st.starred) p.set("starred", "1"); if (st.open) p.set("open", "1");
      let r;
      try { r = await C.get("events?" + p); } catch (e) { if (quiet) return; res.innerHTML = `<div class="alert alert-warning" style="grid-column:1/-1">${esc(e.message)}</div>`; return; }
      $("#chips", root).innerHTML = r.chips.map((c) => `<span class="cc-chip"><small>${esc(c.k)}</small>${esc(c.v)}</span>`).join("") || (st.q ? "" : EXAMPLES.slice(1, 6).map((x) => `<a href="#" class="cc-chip" data-ex="${esc(x)}"><small>try</small>${esc(x)}</a>`).join(""));
      $$("[data-ex]", root).forEach((a) => (a.onclick = (e) => { e.preventDefault(); $("#q", root).value = st.q = a.dataset.ex; search(); }));
      $("#count", root).textContent = `${r.total.toLocaleString()} event${r.total === 1 ? "" : "s"}`;
      $("#hint", root).textContent = r.chips.some((c) => ["top", "bottom", "colour"].includes(c.k)) ? "best matches first" : "newest first";
      shown = append ? shown.concat(r.events) : r.events;
      ncol = r.chips.filter((c) => ["top", "bottom", "colour"].includes(c.k)).length;
      res.innerHTML = shown.length ? shown.map(card).join("") : `<div class="ehs-empty" style="grid-column:1/-1"><i class="bi bi-search"></i>Nothing found. Try fewer words, another day, or all cameras.</div>`;
      $$(".cc-ev", res).forEach((el) => (el.onclick = () => detail(shown.find((e) => e.id === el.dataset.id))));
      $("#more", root).classList.toggle("d-none", (st.page + 1) * 60 >= r.total);
    }
    function card(e) {
      const a = e.attrs || {}, cols = [a.upper, a.lower, a.color].filter(Boolean);
      return `<div class="cc-ev" data-id="${e.id}" data-key="${e.id}"><div class="pic ${e.crop ? "crop" : ""}" style="background-image:url('${e.crop || e.snapshot || ""}')">
        <span class="k"><i class="bi ${C.KIND_ICON[e.kind] || "bi-dot"}"></i> ${esc(e.kind_label)}</span>${e.alarm ? `<span class="al">${e.ack ? "alarm ✓" : "ALARM"}</span>` : ""}
        ${ncol && e.match ? `<span class="mt">${Math.max(1, Math.min(99, Math.round(100 * e.match / (3 * ncol + 2.5))))}% match</span>` : ""}</div>
        <div class="bd"><b>${esc(e.label || e.kind_label)}</b><span class="text-muted">${esc(e.camera_name)} · ${C.when(e.start)}</span>
        ${cols.length ? `<div class="cols">${cols.map((c) => `<span title="${c}" style="background:${C.COLORS[c] || "#ccc"}"></span>`).join("")}${a.guess ? '<small class="text-muted ms-1">by shape</small>' : ""}</div>` : ""}
        ${e.caption ? `<div class="small text-muted mt-1"><i class="bi bi-stars"></i> ${esc(e.caption.slice(0, 90))}</div>` : ""}</div></div>`;
    }
    async function detail(e) {
      let full;
      try { full = (await C.get(`events/${e.id}`)).event; } catch (x) { return C.fail(x); }
      const a = full.attrs || {}, box = a.box;
      const d = C.modal({ title: `<i class="bi ${C.KIND_ICON[full.kind]}"></i> ${esc(full.label || full.kind_label)}`, size: "lg", ok: null, cancel: "Close",
        body: `<div class="row g-3 cc-detail"><div class="col-md-7"><div class="cc-boxwrap">${full.snapshot ? `<img src="${full.snapshot}">` : `<div class="ehs-empty">No picture</div>`}
            ${box && full.snapshot ? `<div class="bx" style="left:${box[0] * 100}%;top:${box[1] * 100}%;width:${(box[2] - box[0]) * 100}%;height:${(box[3] - box[1]) * 100}%"></div>` : ""}</div>
            ${full.crop ? `<div class="d-flex gap-2 mt-2 align-items-center"><img src="${full.crop}" style="height:110px;width:auto;border-radius:8px"><div class="small text-muted">Close-up of what moved</div></div>` : ""}</div>
          <div class="col-md-5 small"><table class="table table-sm"><tbody>
            <tr><th>Camera</th><td>${esc(full.camera_name)}${full.zone ? " · " + esc(full.zone) : ""}</td></tr>
            <tr><th>When</th><td>${new Date(full.start).toLocaleString()}${full.end && full.end !== full.start ? ` → ${C.time(full.end)}` : ""}</td></tr>
            <tr><th>What</th><td>${esc(full.kind_label)}${a.guess ? " (by its shape)" : full.score ? ` · ${Math.round(full.score * 100)}% sure` : ""}</td></tr>
            ${a.upper || a.lower ? `<tr><th>Clothes</th><td>${a.upper ? `<span class="cc-swatch" style="width:14px;height:14px;background:${C.COLORS[a.upper]}"></span> ${a.upper} top ` : ""}${a.lower ? `<span class="cc-swatch" style="width:14px;height:14px;background:${C.COLORS[a.lower]}"></span> ${a.lower} bottom` : ""}</td></tr>` : ""}
            ${a.color ? `<tr><th>Colour</th><td><span class="cc-swatch" style="width:14px;height:14px;background:${C.COLORS[a.color]}"></span> ${a.color}</td></tr>` : ""}
            ${a.direction && a.direction !== "standing" ? `<tr><th>Going</th><td>${esc(a.direction)}</td></tr>` : ""}
            ${a.seconds ? `<tr><th>Seen for</th><td>${a.seconds} s</td></tr>` : ""}
            <tr><th>Alarm</th><td>${full.alarm ? `yes${full.ack ? ` · seen by ${esc(full.ack_by)}` : " · <b class='text-danger'>not seen yet</b>"}` : full.armed ? "armed, no alarm (cool-down)" : "no (camera not armed)"}</td></tr></tbody></table>
            <div class="mb-2"><b><i class="bi bi-stars"></i> AI description</b><div id="cap" class="text-muted">${esc(full.caption) || "—"}</div></div>
            <textarea class="form-control form-control-sm mb-2" id="note" rows="2" placeholder="Note (e.g. the gardener)">${esc(full.note)}</textarea>
            <div class="d-flex flex-wrap gap-1">
              <a class="btn btn-sm btn-primary" href="/cctv/playback/?cameras=${full.camera}&t=${new Date(full.start).getTime() - 5000}"><i class="bi bi-play-fill"></i> Play</a>
              ${me.can_act ? `${full.alarm && !full.ack ? `<button class="btn btn-sm btn-danger" data-x="ack"><i class="bi bi-check2"></i> Seen</button>` : ""}
              <button class="btn btn-sm btn-light" data-x="star"><i class="bi bi-star${full.starred ? "-fill text-warning" : ""}"></i></button>
              ${full.alarm ? `<button class="btn btn-sm btn-light" data-x="false">False alarm</button>` : ""}
              <button class="btn btn-sm btn-light" data-x="note">Save note</button>
              <button class="btn btn-sm btn-light" data-x="describe"><i class="bi bi-stars"></i> Describe</button>
              <button class="btn btn-sm btn-light" data-x="case"><i class="bi bi-film"></i> To evidence</button>` : ""}
              <button class="btn btn-sm btn-light" data-x="similar"><i class="bi bi-intersect"></i> Similar</button></div></div></div>` });
      $$("[data-x]", d.el).forEach((b) => (b.onclick = async () => {
        const x = b.dataset.x;
        try {
          if (x === "similar") { d.close(); const r = await C.get(`events/${full.id}/similar`); shown = r.events; res.innerHTML = shown.map(card).join("") || `<div class="ehs-empty">Nothing similar.</div>`;
            $("#count", root).textContent = `${shown.length} similar to “${full.label}”`; $$(".cc-ev", res).forEach((el) => (el.onclick = () => detail(shown.find((y) => y.id === el.dataset.id)))); return; }
          if (x === "case") { location.href = `/cctv/studio/?camera=${full.camera}&start=${new Date(full.start).getTime() - 10000}&end=${new Date(full.end || full.start).getTime() + 15000}&event=${full.id}`; return; }
          if (x === "describe") { b.disabled = true; $("#cap", d.el).textContent = "Asking the AI…"; const r = await C.post(`events/${full.id}`, { action: "describe" }); $("#cap", d.el).textContent = r.event.caption || "No answer — check AI assistant › AI settings."; return; }
          const body = { action: x === "star" ? "star" : x, on: !full.starred, note: $("#note", d.el).value };
          await C.post(`events/${full.id}`, body); C.toast("Saved"); if (x !== "note") { d.close(); search(); }
        } catch (er) { C.fail(er); }
      }));
    }
    $("#go", root).onclick = () => { st.q = $("#q", root).value.trim(); search(); };
    $("#q", root).addEventListener("keydown", (e) => { if (e.key === "Enter") $("#go", root).click(); });
    $$("[data-k]", root).forEach((b) => (b.onclick = () => { const k = b.dataset.k; st.kinds.has(k) ? st.kinds.delete(k) : st.kinds.add(k); b.classList.toggle("btn-dark", st.kinds.has(k)); b.classList.toggle("btn-light", !st.kinds.has(k)); search(); }));
    $$(".cc-swatch[data-p]", root).forEach((s) => (s.onclick = () => { const set = st[s.dataset.p], c = s.dataset.c; set.has(c) ? set.delete(c) : set.add(c); s.classList.toggle("on", set.has(c)); search(); }));
    $("#cam", root).onchange = (e) => { st.cams = new Set(e.target.value ? [e.target.value] : []); search(); };
    $("#from", root).onchange = (e) => { st.start = e.target.value; search(); };
    $("#to", root).onchange = (e) => { st.end = e.target.value; search(); };
    for (const k of ["alarm", "open", "starred"]) $("#" + k, root).onchange = (e) => { st[k] = e.target.checked; search(); };
    $("#clear", root).onclick = () => location.href = "/cctv/events/";
    $("#more", root).onclick = () => { st.page++; search(true); };
    const ack = $("#ackAll", root); if (ack) ack.onclick = async () => { try { const r = await C.post("alarms", { action: "ack_all" }); C.toast(`${r.acknowledged} alarm(s) marked seen`); search(); } catch (e) { C.fail(e); } };
    const ai = $("#ai", root); if (ai) ai.onclick = async () => {
      const ids = shown.filter((e) => !e.caption && e.snapshot).slice(0, 50).map((e) => e.id);
      if (!ids.length) return C.toast("Every event shown already has a description");
      try { await C.post("events/describe", { ids }); C.toast(`Describing ${ids.length} pictures — search again in a minute`); } catch (e) { C.fail(e); }
    };
    let rot = 0; setInterval(() => { if (!$("#q", root).value) $("#q", root).placeholder = "Describe what you look for — e.g. " + EXAMPLES[++rot % EXAMPLES.length]; }, 4000);
    search();
    // new events slide in at the top as the cameras see them (not while paging through "More" or searching)
    C.live(root, () => search(false, true), { paint: [res, $("#chips", root)], every: 30, skip: () => st.page > 0 });
  };
})();
