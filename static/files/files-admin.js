/* EasyHotSpot Files — storage insights, drives, people & teams, settings. Charts: ehs.js EHS.chart + an SVG donut. */
(function () {
  "use strict";
  const EHF = window.EHF, $ = EHF.$, $$ = EHF.$$, esc = EHF.esc;
  // fixed colours per family (validated categorical order: green, blue, amber, purple, teal; grey = other)
  const FAMILY = [
    { key: "photos", label: "Photos", kinds: ["image"], color: "#0b7a4b", icon: "bi-image" },
    { key: "videos", label: "Videos", kinds: ["video"], color: "#0c4da2", icon: "bi-camera-video" },
    { key: "docs", label: "Documents", kinds: ["doc", "sheet", "slides", "design", "pdf", "code"], color: "#c98900", icon: "bi-file-earmark-text" },
    { key: "audio", label: "Music & audio", kinds: ["audio"], color: "#7b4bb7", icon: "bi-music-note-beamed" },
    { key: "archives", label: "Archives & apps", kinds: ["archive"], color: "#1a9aa0", icon: "bi-file-zip" },
    { key: "other", label: "Other", kinds: ["other"], color: "#9a9d96", icon: "bi-file-earmark" },
  ];
  const families = (kinds) => FAMILY.map((f) => {
    const rows = kinds.filter((k) => f.kinds.includes(k.kind));
    return { ...f, bytes: rows.reduce((a, r) => a + r.bytes, 0), files: rows.reduce((a, r) => a + r.files, 0) };
  });

  function donut(target, parts, centre, sub) {
    const total = parts.reduce((a, p) => a + p.value, 0), R = 70, r = 48, C = 90;
    let a0 = -Math.PI / 2, svg = `<svg width="180" height="180" viewBox="0 0 180 180" role="img" aria-label="${esc(centre)}">`;
    if (!total) svg += `<circle cx="${C}" cy="${C}" r="${(R + r) / 2}" fill="none" stroke="#efece4" stroke-width="${R - r}"/>`;
    const live = parts.filter((p) => p.value > 0), gap = live.length > 1 ? 0.025 : 0;
    live.forEach((p) => {
      const sweep = (p.value / total) * Math.PI * 2, s = a0 + gap / 2, e = a0 + Math.max(sweep - gap / 2, gap / 2 + 0.001);
      const big = e - s > Math.PI ? 1 : 0, pt = (rad, ang) => `${(C + rad * Math.cos(ang)).toFixed(2)},${(C + rad * Math.sin(ang)).toFixed(2)}`;
      svg += sweep >= Math.PI * 2 - 0.001 ? `<circle cx="${C}" cy="${C}" r="${(R + r) / 2}" fill="none" stroke="${p.color}" stroke-width="${R - r}"><title>${esc(p.label)}</title></circle>`
        : `<path d="M${pt(R, s)} A${R},${R} 0 ${big} 1 ${pt(R, e)} L${pt(r, e)} A${r},${r} 0 ${big} 0 ${pt(r, s)} Z" fill="${p.color}"><title>${esc(p.label)}: ${esc(p.text || "")}</title></path>`;
      a0 += sweep;
    });
    svg += `<text x="${C}" y="${C - 2}" text-anchor="middle" font-size="19" font-weight="750" fill="#0d1f17">${esc(centre)}</text>
      <text x="${C}" y="${C + 17}" text-anchor="middle" font-size="11" fill="#6b6f68">${esc(sub || "")}</text></svg>`;
    const legend = `<div class="fi-legend">${parts.map((p) => `<div class="r"><span class="sw" style="background:${p.color}"></span><span>${esc(p.label)}</span>
      <span class="v">${esc(p.text)}</span><span class="pc">${total ? Math.round(p.value * 100 / total) + "%" : ""}</span></div>`).join("")}</div>`;
    target.innerHTML = `<div class="fi-donut">${svg}${legend}</div>`;
  }
  function bars(target, rows, fmt, color) {
    const max = Math.max(1, ...rows.map((r) => r.value));
    target.innerHTML = rows.length ? `<div class="fi-bars">${rows.map((r) => `<div class="r"><span class="text-truncate" title="${esc(r.label)}">${esc(r.label)}</span>
      <span class="t"><span style="width:${(r.value * 100 / max).toFixed(1)}%;background:${r.color || color || "var(--ehs-green)"}"></span></span><span class="v">${fmt(r.value)}</span></div>`).join("")}</div>`
      : `<div class="ehs-empty"><i class="bi bi-bar-chart"></i>Nothing yet</div>`;
  }
  const ACT = { upload: ["bi-cloud-arrow-up", "uploaded"], download: ["bi-download", "downloaded"], share: ["bi-share", "shared"], link: ["bi-link-45deg", "made a link to"],
    trash: ["bi-trash", "deleted"], chat: ["bi-send", "sent in chat"], save: ["bi-folder-plus", "saved"], folder: ["bi-folder-plus", "created the folder"] };

  // ------------------------------------------------------------------ insights
  EHF.insights = async function (root, admin) {
    let scope = admin ? "all" : "me", days = 30;
    const draw = async (quiet) => {
      if (quiet !== true) { root.innerHTML = `<div class="text-center p-5"><div class="spinner-border text-success"></div></div>`; if (window.EHS && EHS.paint) EHS.paint.fresh(root); }
      let s;
      try { s = await EHF.get(`stats?scope=${scope}&days=${days}`); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const fam = families(s.kinds), tot = s.totals.bytes || 0;
      const up = s.uploads.reduce((a, d) => a + d.bytes, 0), down = s.downloads.reduce((a, d) => a + d.bytes, 0);
      const drives = s.drives || [];
      const cap = drives.reduce((a, d) => a + d.total, 0), free = drives.reduce((a, d) => a + d.free, 0);
      const soon = drives.filter((d) => d.forecast_days != null).sort((a, b) => a.forecast_days - b.forecast_days)[0];
      root.innerHTML = `
        <div class="d-flex gap-2 align-items-center mb-3 flex-wrap">
          ${admin ? `<div class="btn-group"><button class="btn btn-sm ${scope === "all" ? "btn-primary" : "btn-light"}" data-s="all">Whole server</button>
            <button class="btn btn-sm ${scope === "me" ? "btn-primary" : "btn-light"}" data-s="me">My files</button></div>` : ""}
          <div class="btn-group ms-auto">${[7, 30, 90, 365].map((d) => `<button class="btn btn-sm ${d === days ? "btn-dark" : "btn-light"}" data-d="${d}">${d === 365 ? "1 year" : d + " days"}</button>`).join("")}</div></div>
        <div class="fi-kpis">
          <div class="fi-kpi"><i class="ic bi bi-hdd-stack"></i><small>Stored</small><b>${EHF.size(tot)}</b><span>${(s.totals.files || 0).toLocaleString()} files</span></div>
          ${scope === "all" ? `<div class="fi-kpi"><i class="ic bi bi-device-hdd"></i><small>Free on the drives</small><b>${EHF.size(free)}</b><span>of ${EHF.size(cap)} on ${drives.length} drive${drives.length === 1 ? "" : "s"}</span></div>
          <div class="fi-kpi"><i class="ic bi bi-magic"></i><small>Saved by storing once</small><b>${EHF.size(s.dedup.saved)}</b><span>identical files are kept one time</span></div>
          <div class="fi-kpi"><i class="ic bi bi-hourglass-split"></i><small>Space lasts</small><b>${soon ? (soon.forecast_days > 730 ? "2+ years" : soon.forecast_days + " days") : "—"}</b><span>${soon ? "at this pace, on " + esc(soon.name) : "not growing fast"}</span></div>`
          : `<div class="fi-kpi"><i class="ic bi bi-speedometer"></i><small>Your allowance</small><b>${s.quota ? Math.round(s.used * 100 / s.quota) + "%" : "No limit"}</b><span>${s.quota ? EHF.size(s.used) + " of " + EHF.size(s.quota) : EHF.size(s.used) + " used"}</span></div>`}
          <div class="fi-kpi"><i class="ic bi bi-cloud-arrow-up"></i><small>Uploaded · ${days} days</small><b>${EHF.size(up)}</b><span>${s.uploads.reduce((a, d) => a + d.count, 0)} files</span></div>
          <div class="fi-kpi"><i class="ic bi bi-cloud-arrow-down"></i><small>Downloaded · ${days} days</small><b>${EHF.size(down)}</b><span>${s.downloads.reduce((a, d) => a + d.count, 0)} times</span></div>
        </div>
        <div class="fi-grid">
          <section class="fi-card s5"><h3><i class="bi bi-pie-chart"></i>What takes the space</h3><div data-v="kinds"></div></section>
          <section class="fi-card s7"><h3><i class="bi bi-bar-chart"></i>Uploads and downloads per day<span class="ms-auto">bytes</span></h3><div class="ehs-chart" data-v="flow" style="height:240px"></div></section>
        </div>
        ${scope === "all" ? `<div class="fi-grid">
          <section class="fi-card s7"><h3><i class="bi bi-graph-up"></i>Drive growth<span class="ms-auto">file server data per drive</span></h3><div class="ehs-chart" data-v="growth" style="height:240px"></div></section>
          <section class="fi-card s5"><h3><i class="bi bi-device-hdd"></i>Drives<a class="ms-auto" href="/files/drives/">manage</a></h3><div data-v="drives"></div></section></div>
        <div class="fi-grid">
          <section class="fi-card s4"><h3><i class="bi bi-people"></i>Who uses the space</h3><div data-v="people"></div></section>
          <section class="fi-card s4"><h3><i class="bi bi-diagram-3"></i>How files arrive<span class="ms-auto">${days} days</span></h3><div data-v="via"></div></section>
          <section class="fi-card s4"><h3><i class="bi bi-activity"></i>At a glance</h3><div class="fi-feed">
            <div class="r"><i class="bi bi-link-45deg"></i><div class="w">Share links working</div><b>${s.links.active}</b></div>
            <div class="r"><i class="bi bi-download"></i><div class="w">Downloads through links</div><b>${s.links.downloads}</b></div>
            <div class="r"><i class="bi bi-chat-dots"></i><div class="w">Chat messages · ${days} days</div><b>${s.chat.messages}</b></div>
            <div class="r"><i class="bi bi-phone"></i><div class="w">Phone backups</div><b>${s.backups.sets} · ${EHF.size(s.backups.bytes)}</b></div>
            ${s.backups.stale ? `<div class="r"><i class="bi bi-exclamation-triangle text-warning"></i><div class="w">Backups not complete for 3+ days</div><b class="text-warning">${s.backups.stale}</b></div>` : ""}
          </div></section></div>` : ""}
        <div class="fi-grid">
          <section class="fi-card s6"><h3><i class="bi bi-sort-down"></i>Largest files</h3><div data-v="largest"></div></section>
          <section class="fi-card s6"><h3><i class="bi bi-clock-history"></i>Latest activity</h3><div class="fi-feed" data-v="feed"></div></section></div>
        <details class="small text-muted"><summary>Table view of the space by type</summary><table class="table table-sm mt-2"><thead><tr><th>Type</th><th class="text-end">Files</th><th class="text-end">Size</th></tr></thead>
          <tbody>${s.kinds.map((k) => `<tr><td>${esc(k.label)}</td><td class="text-end">${k.files}</td><td class="text-end">${EHF.size(k.bytes)}</td></tr>`).join("")}</tbody></table></details>`;
      const v = (k) => $(`[data-v="${k}"]`, root);
      donut(v("kinds"), fam.map((f) => ({ label: f.label, value: f.bytes, color: f.color, text: `${EHF.size(f.bytes)} · ${f.files}` })), EHF.size(tot), `${(s.totals.files || 0).toLocaleString()} files`);
      const lbl = (d) => new Date(d.day).toLocaleDateString([], { day: "numeric", month: "short" });
      EHS.chart(v("flow"), [{ name: "Uploaded", color: "#0b7a4b", points: s.uploads.map((d) => [lbl(d), d.bytes]) },
        { name: "Downloaded", color: "#0c4da2", points: s.downloads.map((d) => [lbl(d), d.bytes]) }], { type: "bar", fmt: EHF.size, height: 240 });
      if (scope === "all") {
        const daysList = [...new Set(s.growth.flatMap((g) => g.points.map((p) => p.day)))].sort();
        if (daysList.length > 1) EHS.chart(v("growth"), s.growth.map((g) => ({ name: g.name, color: g.color, points: daysList.map((d) => { const p = g.points.find((x) => x.day === d); return [new Date(d).toLocaleDateString([], { day: "numeric", month: "short" }), p ? p.used : null]; }) })), { fmt: EHF.size, height: 240 });
        else v("growth").innerHTML = `<div class="ehs-empty"><i class="bi bi-graph-up"></i>The box records each drive once a day — the curve appears from tomorrow.</div>`;
        v("drives").innerHTML = drives.map((d) => `<div class="mb-3"><div class="d-flex small"><b>${esc(d.name)}</b><span class="ms-auto text-muted">${EHF.size(d.free)} free</span></div>
          <div class="fd-cap"><span style="width:${(d.files_bytes * 100 / (d.total || 1)).toFixed(2)}%;background:#0b7a4b" title="File server ${EHF.size(d.files_bytes)}"></span>
          <span style="width:${(d.other_bytes * 100 / (d.total || 1)).toFixed(2)}%;background:#b9b5aa" title="Other data ${EHF.size(d.other_bytes)}"></span></div>
          <div class="small text-muted">${d.pct}% full · ${d.status === "ok" ? "working" : '<span class="text-danger">' + esc(d.note || d.status) + "</span>"}${d.forecast_days != null ? ` · full in about ${d.forecast_days} days` : ""}</div></div>`).join("") +
          `<div class="fd-legend"><span><i style="background:#0b7a4b"></i>File server</span><span><i style="background:#b9b5aa"></i>Other data</span><span><i style="background:#f1eee7"></i>Free</span></div>`;
        bars(v("people"), s.people.map((p) => ({ label: p.name, value: p.bytes })), EHF.size);
        const VIA = { web: "Web portal", app: "Phone app", backup: "Phone backup", link: "Share links", api: "API" };
        bars(v("via"), s.via.map((x) => ({ label: VIA[x.via] || x.via || "Other", value: x.b || 0 })), EHF.size, "#0c4da2");
      }
      v("largest").innerHTML = s.largest.length ? `<div class="fi-feed">${s.largest.map((f) => `<div class="r"><i class="bi ${EHF.icon(f.kind)} k-${f.kind}"></i>
        <div class="w text-truncate"><a href="/files/f/${f.folder}/">${esc(f.name)}</a><br><small>${esc(f.folder_name)} · ${esc(f.owner)}</small></div><b>${EHF.size(f.size)}</b></div>`).join("")}</div>` : `<div class="ehs-empty"><i class="bi bi-inbox"></i>No files yet</div>`;
      v("feed").innerHTML = s.activity.map((e) => `<div class="r"><i class="bi ${(ACT[e.action] || ["bi-dot"])[0]}"></i><div class="w text-truncate"><b>${esc(e.who)}</b> ${(ACT[e.action] || ["", e.action])[1]} ${esc(e.name)}
        <br><small>${EHF.ago(e.at)}${e.bytes ? " · " + EHF.size(e.bytes) : ""}${e.via ? " · " + esc(e.via) : ""}</small></div></div>`).join("") || `<div class="ehs-empty"><i class="bi bi-clock"></i>Nothing yet</div>`;
      $$("[data-s]", root).forEach((b) => (b.onclick = () => { scope = b.dataset.s; draw(); }));
      $$("[data-d]", root).forEach((b) => (b.onclick = () => { days = +b.dataset.d; draw(); }));
    };
    draw();
    EHF.live(root, () => draw(true), { every: 60, gap: 10 });   // uploads and activity as they happen
  };

  // ------------------------------------------------------------------ drives
  EHF.drives = async function (root) {
    const KIND = { local: "bi-folder2", disk: "bi-device-hdd", smb: "bi-hdd-network", nfs: "bi-hdd-rack" };
    const draw = async () => {
      let r; try { r = await EHF.get("admin/drives"); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      const live = r.drives.filter((d) => d.status !== "retired");
      const total = live.reduce((a, d) => a + d.total, 0), free = live.reduce((a, d) => a + d.free, 0), used = live.reduce((a, d) => a + d.files_bytes, 0);
      root.innerHTML = `<div class="fi-kpis"><div class="fi-kpi"><small>Total space</small><b>${EHF.size(total)}</b><span>${live.length} drive${live.length === 1 ? "" : "s"}</span></div>
        <div class="fi-kpi"><small>File server data</small><b>${EHF.size(used)}</b><span>${live.reduce((a, d) => a + d.files, 0).toLocaleString()} files</span></div>
        <div class="fi-kpi"><small>Free</small><b>${EHF.size(free)}</b><span>${total ? Math.round(free * 100 / total) : 0}% of all drives</span></div></div>
        <div id="fdList"></div>
        <h5 class="fw-bold mt-4 mb-2">Add space</h5><div class="fd-add">
          <button data-add="disk"><i class="bi bi-device-hdd"></i><b>A disk</b><small>A USB or internal disk plugged into the box. The box finds it.</small></button>
          <button data-add="smb"><i class="bi bi-hdd-network"></i><b>A NAS or Windows share</b><small>SMB / CIFS — \\\\server\\share on the network.</small></button>
          <button data-add="nfs"><i class="bi bi-hdd-rack"></i><b>An NFS share</b><small>A Linux server or NAS export.</small></button>
          <button data-add="local"><i class="bi bi-folder2"></i><b>A folder on the box</b><small>Another place on the box's own disks.</small></button></div>
        <p class="small text-muted mt-3"><i class="bi bi-info-circle"></i> New files go to the folder's drive, or the default one. When a drive is 92% full they spill to the drive with the most room (File server settings). Disks are mounted with <code>nofail</code>: a missing disk never stops the box from starting.</p>`;
      $("#fdList", root).innerHTML = r.drives.map((d) => {
        const pf = d.total ? d.files_bytes * 100 / d.total : 0, po = d.total ? d.other_bytes * 100 / d.total : 0, h = d.health || {};
        const pill = d.status === "ok" ? `<span class="fd-pill fd-ok">Working</span>` : d.status === "retired" ? `<span class="fd-pill fd-info">Retired</span>` : `<span class="fd-pill fd-bad">${esc(d.note || "Not reachable")}</span>`;
        return `<div class="fd-drive"><div class="text-center"><div data-dn="${d.id}"></div></div><div>
          <h4><i class="bi ${KIND[d.kind]}" style="color:${esc(d.color)}"></i>${esc(d.name)} ${pill}${d.default ? ' <span class="fd-pill fd-info">Default</span>' : ""}${d.encrypted ? ' <span class="fd-pill fd-ok"><i class="bi bi-shield-lock"></i> Encrypted</span>' : ""}${d.read_only ? ' <span class="fd-pill fd-warn">Read only</span>' : ""}</h4>
          <div class="muted">${esc(d.kind_label)} · ${esc(d.source || d.path)}${h.available ? ` · health ${h.passed === false ? '<b class="text-danger">FAILING</b>' : "good"}${h.temp ? ` · ${h.temp}°C` : ""}${h.hours ? ` · ${Math.round(h.hours / 24)} days on` : ""}${h.wear != null ? ` · ${h.wear}% worn` : ""}` : ""}</div>
          <div class="fd-cap"><span style="width:${pf.toFixed(2)}%;background:#0b7a4b"></span><span style="width:${po.toFixed(2)}%;background:#b9b5aa"></span></div>
          <div class="fd-legend"><span><i style="background:#0b7a4b"></i>File server ${EHF.size(d.files_bytes)}</span><span><i style="background:#b9b5aa"></i>Other ${EHF.size(d.other_bytes)}</span>
            <span><i style="background:#f1eee7"></i>Free ${EHF.size(d.free)}</span>${d.saved ? `<span><i class="bi bi-magic"></i> ${EHF.size(d.saved)} saved by storing once</span>` : ""}
            ${d.forecast_days != null ? `<span><i class="bi bi-hourglass-split"></i> full in about ${d.forecast_days} days</span>` : ""}</div>
          ${d.status !== "retired" ? `<div class="d-flex gap-2 mt-2 flex-wrap">${!d.default && d.status === "ok" && !d.read_only ? `<button class="btn btn-sm btn-light" data-a="default" data-id="${d.id}">Make default</button>` : ""}
            <button class="btn btn-sm btn-light" data-a="check" data-id="${d.id}"><i class="bi bi-arrow-clockwise"></i> Check</button>
            <button class="btn btn-sm btn-light" data-a="edit" data-id="${d.id}"><i class="bi bi-pencil"></i> Settings</button>
            ${!d.default ? `<button class="btn btn-sm btn-light" data-a="evacuate" data-id="${d.id}"><i class="bi bi-box-arrow-right"></i> Move files away</button>` : ""}
            ${!d.default && !d.blobs ? `<button class="btn btn-sm btn-outline-danger" data-a="retire" data-id="${d.id}">Remove</button>` : ""}</div>` : ""}</div></div>`;
      }).join("");
      r.drives.forEach((d) => {
        const box = $(`[data-dn="${d.id}"]`, root);
        donut(box, [{ label: "File server", value: d.files_bytes, color: "#0b7a4b", text: EHF.size(d.files_bytes) }, { label: "Other", value: d.other_bytes, color: "#b9b5aa", text: EHF.size(d.other_bytes) },
          { label: "Free", value: d.free, color: "#e7e3d9", text: EHF.size(d.free) }], d.pct + "%", "full");
        const lg = box.querySelector(".fi-legend"); if (lg) lg.remove();
      });
      $$("[data-a]", root).forEach((b) => (b.onclick = () => driveAct(b.dataset.a, r.drives.find((d) => d.id === b.dataset.id))));
      $$("[data-add]", root).forEach((b) => (b.onclick = () => add(b.dataset.add)));
    };
    async function driveAct(a, d) {
      try {
        if (a === "edit") {
          EHF.modal({ title: `Drive “${esc(d.name)}”`, ok: "Save", body: `<label class="form-label">Name</label><input class="form-control mb-2" name="name" value="${esc(d.name)}">
            <label class="form-label">Always leave free (GB)</label><input class="form-control mb-2" type="number" name="reserve_gb" value="${d.reserve_gb}">
            <label class="form-check"><input class="form-check-input" type="checkbox" name="encrypted" ${d.encrypted ? "checked" : ""}> Encrypt new files (AES-256)</label>
            <label class="form-check"><input class="form-check-input" type="checkbox" name="read_only" ${d.read_only ? "checked" : ""}> Read only — keep the files, store nothing new</label>`,
            onOk: async (el) => { await EHF.post("admin/drives/" + d.id, { action: "update", name: el.querySelector("[name=name]").value, reserve_gb: +el.querySelector("[name=reserve_gb]").value,
              encrypted: el.querySelector("[name=encrypted]").checked, read_only: el.querySelector("[name=read_only]").checked }); draw(); } });
          return;
        }
        if (a === "evacuate" && !(await EHF.confirm("Move every file away?", `The files on “${esc(d.name)}” move to the other drives in the background; it becomes read only.`, "Move them"))) return;
        if (a === "retire" && !(await EHF.confirm("Remove this drive?", "It is unmounted and forgotten. Its files were moved away already.", "Remove", true))) return;
        await EHF.post("admin/drives/" + d.id, { action: a }); EHF.toast(a === "check" ? "Checked" : "Done"); draw();
      } catch (e) { EHF.fail(e); }
    }
    async function add(kind) {
      if (kind === "disk") {
        let disks = [];
        try { disks = (await EHF.get("admin/disks")).disks; } catch (e) { return EHF.fail(e); }
        let pick = null;
        const opts = disks.flatMap((d) => [{ ...d, whole: true }, ...d.parts.map((p) => ({ ...p, parent: d }))]);
        const m = EHF.modal({ title: "Add a disk", ok: "Add the disk", wide: true, body: `${disks.length ? "" : `<div class="alert alert-light border">No disk found. Plug the disk into the box and press <b>Look again</b>.</div>`}
          <div id="dk">${disks.map((d) => `<div class="fd-disk ${d.usable ? "" : "no"}" data-p="${esc(d.path)}"><b><i class="bi bi-device-hdd"></i> ${esc(d.model || d.path)}</b> · ${EHF.size(d.size)}
            <span class="text-muted small">${esc(d.path)} ${d.bus ? "· " + esc(d.bus.toUpperCase()) : ""}${d.system ? " · the box runs from this disk" : d.mounts.length ? " · in use" : ""}</span>
            ${d.parts.map((p) => `<div class="fd-disk ms-3 mt-2 ${p.usable ? "" : "no"}" data-p="${esc(p.path)}"><i class="bi bi-pie-chart"></i> ${esc(p.label || p.path)} · ${EHF.size(p.size)} · ${esc(p.fstype || "no file system")}${p.mounts.length ? " · mounted" : ""}</div>`).join("")}</div>`).join("")}</div>
          <div class="row g-2 mt-1"><div class="col-md-6"><label class="form-label">Name</label><input class="form-control" id="dkName" value="Disk ${$$(".fd-drive", root).length + 1}"></div>
          <div class="col-md-6"><label class="form-label">How</label><select class="form-select" id="dkHow"><option value="keep">Use it as it is (keep what is on it)</option><option value="erase">Erase and prepare it (ext4)</option></select></div>
          <div class="col-12 d-none" id="dkErase"><div class="alert alert-danger small mb-1">Everything on the chosen disk will be deleted. Type its size in GB (<b id="dkGB">?</b>) to confirm.</div><input class="form-control" id="dkConfirm"></div>
          <div class="col-12"><label class="form-check"><input class="form-check-input" type="checkbox" id="dkEnc" checked> Encrypt new files (AES-256) — safe even if the disk is stolen</label></div></div>
          <button class="btn btn-sm btn-link px-0" id="dkAgain"><i class="bi bi-arrow-clockwise"></i> Look again</button>`,
          onOk: async (el) => {
            if (!pick) { EHF.toast("Choose a disk", "error"); return false; }
            const erase = el.querySelector("#dkHow").value === "erase";
            EHF.toast(erase ? "Preparing the disk — this can take a minute…" : "Mounting…");
            await EHF.post("admin/drives", { kind: "disk", name: el.querySelector("#dkName").value, device: pick.path, erase, confirm_size: el.querySelector("#dkConfirm").value, encrypted: el.querySelector("#dkEnc").checked });
            EHF.toast("Disk added"); draw();
          } });
        const el = m.el;
        $$("[data-p]", el).forEach((x) => (x.onclick = (e) => {
          e.stopPropagation(); if (x.classList.contains("no")) return;
          $$(".fd-disk.on", el).forEach((y) => y.classList.remove("on")); x.classList.add("on");
          pick = opts.find((o) => o.path === x.dataset.p); $("#dkGB", el).textContent = Math.round(pick.size / 1e9);
          if (pick.whole && !pick.fstype && !pick.parts.length) { $("#dkHow", el).value = "erase"; $("#dkHow", el).onchange(); }
        }));
        $("#dkHow", el).onchange = () => $("#dkErase", el).classList.toggle("d-none", $("#dkHow", el).value !== "erase");
        $("#dkAgain", el).onclick = () => { m.close(); setTimeout(() => add("disk"), 300); };
        return;
      }
      const share = kind === "smb" || kind === "nfs";
      EHF.modal({ title: share ? (kind === "smb" ? "Add a NAS or Windows share" : "Add an NFS share") : "Add a folder on the box", ok: "Add", body: `
        <label class="form-label">Name</label><input class="form-control mb-2" id="dName" value="${kind === "local" ? "Archive" : "NAS"}">
        ${kind === "smb" ? `<label class="form-label">Share</label><input class="form-control mb-2" id="dSrc" placeholder="//192.168.1.20/files">
          <div class="row g-2"><div class="col-6"><label class="form-label">User</label><input class="form-control" id="dUser" autocomplete="off"></div>
          <div class="col-6"><label class="form-label">Password</label><input class="form-control" id="dPw" type="password" autocomplete="new-password"></div>
          <div class="col-6"><label class="form-label">Domain (optional)</label><input class="form-control" id="dDom"></div>
          <div class="col-6"><label class="form-label">SMB version</label><select class="form-select" id="dVer"><option>3.0</option><option>2.1</option><option>2.0</option><option>1.0</option></select></div></div>`
        : kind === "nfs" ? `<label class="form-label">Export</label><input class="form-control mb-2" id="dSrc" placeholder="192.168.1.20:/volume1/files">`
        : `<label class="form-label">Folder (empty = next to the box's data)</label><input class="form-control mb-2" id="dPath" placeholder="/mnt/data/files">`}
        <label class="form-check mt-2"><input class="form-check-input" type="checkbox" id="dEnc" checked> Encrypt new files (AES-256)${share ? " — the share never sees readable files" : ""}</label>`,
        onOk: async (el) => {
          const g = (id) => (el.querySelector("#" + id) || {}).value || "";
          await EHF.post("admin/drives", { kind, name: g("dName"), source: g("dSrc"), path: g("dPath"), username: g("dUser"), password: g("dPw"), domain: g("dDom"), version: g("dVer"), encrypted: el.querySelector("#dEnc").checked });
          EHF.toast("Drive added"); draw();
        } });
    }
    draw();
    EHF.live(root, draw, { every: 30, edits: true });   // space, health and new disks
  };

  // ------------------------------------------------------------------ people & teams
  EHF.people = async function (root) {
    const draw = async () => {
      let r, drives;
      try { [r, drives] = await Promise.all([EHF.get("admin/members"), EHF.get("admin/drives")]); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
      drives = drives.drives.filter((d) => d.status === "ok");
      const me = await EHF.get("me");
      root.innerHTML = `<div class="d-flex gap-2 mb-3 flex-wrap"><button class="btn btn-primary" data-x="add"><i class="bi bi-person-plus"></i> Add a person</button>
          <button class="btn btn-light" data-x="team"><i class="bi bi-people"></i> New team folder</button></div>
        <div class="ehs-card mb-4"><div class="hd"><i class="bi bi-people"></i> People who use the file server <span class="badge text-bg-light ms-1">${r.members.length}</span></div>
        ${r.members.map((m) => { const pct = m.quota ? Math.min(100, m.used * 100 / m.quota) : 0; return `<div class="fm-row">
          <div class="d-flex gap-2 align-items-center">${EHF.avatar(m.user.name)}<div><b>${esc(m.user.name)}</b> ${m.enabled ? "" : '<span class="badge text-bg-secondary">off</span>'}
            <div class="small text-muted">${esc(m.user.username)} · ${esc(m.role)}${m.title ? " · " + esc(m.title) : ""} · ${m.last_login ? "last seen " + EHF.ago(m.last_login) : "never signed in"}</div>
            <div class="small">${m.phones.map((p) => `<span class="me-2"><i class="bi bi-phone ${p.online ? "text-success" : "text-muted"}"></i> ${esc(p.name)}</span>`).join("")}</div></div></div>
          <div><div class="small">${EHF.size(m.used)}${m.quota ? " of " + EHF.size(m.quota) : " · no limit"} · ${m.files} files</div><div class="fx-meter"><span style="width:${pct}%;background:${pct > 90 ? "var(--ehs-red)" : "var(--ehs-green)"}"></span></div></div>
          <div class="small">${m.can_chat ? '<i class="bi bi-chat-dots text-success"></i> chat ' : ""}${m.can_share_links ? '<i class="bi bi-link-45deg text-success"></i> links ' : ""}${m.can_backup ? '<i class="bi bi-phone text-success"></i> backup' : ""}</div>
          <div class="dropdown"><button class="btn btn-sm btn-light" data-bs-toggle="dropdown"><i class="bi bi-three-dots"></i></button><ul class="dropdown-menu dropdown-menu-end">
            <li><a class="dropdown-item" href="#" data-m="edit" data-id="${m.id}"><i class="bi bi-sliders"></i> Settings &amp; space</a></li>
            <li><a class="dropdown-item" href="#" data-m="pair" data-id="${m.id}"><i class="bi bi-qr-code"></i> Pair their phone</a></li>
            <li><a class="dropdown-item" href="#" data-m="password" data-id="${m.id}"><i class="bi bi-key"></i> New password</a></li></ul></div></div>`; }).join("")}</div>`;
      $$("[data-m]", root).forEach((a) => (a.onclick = (e) => { e.preventDefault(); member(a.dataset.m, r.members.find((x) => x.id === a.dataset.id), drives); }));
      $("[data-x=add]", root).onclick = () => addPerson(r.candidates);
      $("[data-x=team]", root).onclick = () => newTeam(drives);
      void me;
    };
    async function member(a, m, drives) {
      try {
        if (a === "pair") {
          const r = await EHF.post("admin/members/" + m.id, { action: "pair" });
          EHF.toast("Show them the QR code on the next page"); location.href = r.pair_url; return;
        }
        if (a === "password") {
          if (!(await EHF.confirm("New password?", `${esc(m.user.name)} will need the new password to sign in.`, "Make one"))) return;
          const r = await EHF.post("admin/members/" + m.id, { action: "password" });
          EHF.modal({ title: "New password", ok: null, cancel: "Done", body: `<p>Give this to ${esc(m.user.name)}:</p><input class="form-control form-control-lg font-monospace" readonly value="${esc(r.password)}">` });
          return;
        }
        EHF.modal({ title: esc(m.user.name), ok: "Save", body: `
          <label class="form-label">Shown in chat as</label><input class="form-control mb-2" name="title" value="${esc(m.title)}" placeholder="e.g. Finance">
          <label class="form-label">Space allowance in GB (empty = the default)</label><input class="form-control mb-2" name="quota_gb" type="number" min="0" value="${m.quota_gb ?? ""}">
          <label class="form-label">Their files go to</label><select class="form-select mb-2" name="drive"><option value="">The default drive</option>${drives.map((d) => `<option value="${d.id}" ${m.drive === d.id ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select>
          ${["enabled:May use the file server", "can_chat:May chat", "can_share_links:May make share links", "can_backup:May back up their phone"].map((x) => { const [k, l] = x.split(":"); return `<label class="form-check"><input class="form-check-input" type="checkbox" name="${k}" ${m[k] ? "checked" : ""}> ${l}</label>`; }).join("")}`,
          onOk: async (el) => {
            const g = (n) => el.querySelector(`[name=${n}]`);
            await EHF.post("admin/members/" + m.id, { action: "update", title: g("title").value, quota_gb: g("quota_gb").value, drive: g("drive").value,
              enabled: g("enabled").checked, can_chat: g("can_chat").checked, can_share_links: g("can_share_links").checked, can_backup: g("can_backup").checked });
            draw();
          } });
      } catch (e) { EHF.fail(e); }
    }
    function addPerson(candidates) {
      EHF.modal({ title: "Add a person", ok: "Add", body: `<ul class="nav nav-pills mb-3"><li class="nav-item"><a class="nav-link active" href="#" data-t="new">New account</a></li>
        ${candidates.length ? `<li class="nav-item"><a class="nav-link" href="#" data-t="old">Someone who already has an account</a></li>` : ""}</ul>
        <div data-p="new"><div class="row g-2"><div class="col-6"><label class="form-label">First name</label><input class="form-control" name="first_name"></div>
          <div class="col-6"><label class="form-label">Last name</label><input class="form-control" name="last_name"></div>
          <div class="col-6"><label class="form-label">Username</label><input class="form-control" name="username" autocomplete="off"></div>
          <div class="col-6"><label class="form-label">Shown as (team / role)</label><input class="form-control" name="title"></div>
          <div class="col-12"><label class="form-label">Password (empty = make one)</label><input class="form-control" name="password" autocomplete="new-password"></div></div>
          <div class="small text-muted mt-2">New accounts only see Files, Chat and the manual.</div></div>
        <div data-p="old" class="d-none"><select class="form-select" name="user">${candidates.map((c) => `<option value="${c.id}">${esc(c.name)} (${esc(c.username)})</option>`).join("")}</select></div>`,
        onShow: (el) => $$("[data-t]", el).forEach((a) => (a.onclick = (e) => { e.preventDefault(); $$("[data-t]", el).forEach((x) => x.classList.toggle("active", x === a));
          $$("[data-p]", el).forEach((p) => p.classList.toggle("d-none", p.dataset.p !== a.dataset.t)); })),
        onOk: async (el) => {
          const old = !el.querySelector('[data-p="old"]').classList.contains("d-none");
          const g = (n) => (el.querySelector(`[name=${n}]`) || {}).value || "";
          const r = await EHF.post("admin/members", old ? { user: +g("user") } : { username: g("username"), first_name: g("first_name"), last_name: g("last_name"), title: g("title"), password: g("password") });
          draw();
          if (r.password) EHF.modal({ title: "Account ready", ok: null, cancel: "Done", body: `<p>Sign in at <b>${location.origin}/login/</b> with:</p>
            <div class="mb-2">Username <input class="form-control font-monospace" readonly value="${esc(r.member.user.username)}"></div>
            <div>Password <input class="form-control font-monospace" readonly value="${esc(r.password)}"></div>
            <p class="small text-muted mt-2">On the phone: <b>Pair their phone</b> from the ⋯ menu.</p>` });
        } });
    }
    async function newTeam(drives) {
      let ppl = [];
      const m = EHF.modal({ title: "New team folder", ok: "Create", body: `<label class="form-label">Name</label><input class="form-control mb-2" name="name" placeholder="Finance">
        <label class="form-label">Description</label><input class="form-control mb-2" name="description">
        <label class="form-label">Keep it on</label><select class="form-select mb-2" name="drive"><option value="">The default drive</option>${drives.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select>
        <label class="form-label">People</label><div id="tp" class="small text-muted mb-1">Nobody yet</div><button class="btn btn-sm btn-light" id="tpAdd"><i class="bi bi-person-plus"></i> Choose people</button>
        <select class="form-select form-select-sm w-auto d-inline-block ms-2" name="level"><option value="edit">They can edit</option><option value="view">They can view</option><option value="manage">They can manage</option></select>`,
        onOk: async (el) => {
          const g = (n) => el.querySelector(`[name=${n}]`).value;
          const r = await EHF.post("admin/teams", { name: g("name"), description: g("description"), drive: g("drive"), level: g("level"), users: ppl.map((p) => p.id) });
          location.href = `/files/f/${r.folder.id}/`;
        } });
      m.el.querySelector("#tpAdd").onclick = async () => { const p = await EHF.pickPeople({ title: "Team members", multi: true, ok: "Add" }); if (p) { ppl = p; m.el.querySelector("#tp").textContent = p.map((x) => x.name).join(", "); } };
    }
    draw();
    EHF.live(root, draw, { every: 30, edits: true });   // usage per person, new members
  };

  // ------------------------------------------------------------------ settings
  EHF.settings = async function (root) {
    let s; try { s = await EHF.get("admin/settings"); } catch (e) { root.innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
    const num = (k, label, help) => `<div class="col-md-6"><label class="form-label fw-semibold">${label}</label><input class="form-control" type="number" min="0" name="${k}" value="${s[k]}"><div class="form-text">${help || ""}</div></div>`;
    const chk = (k, label, help) => `<div class="col-12"><label class="form-check"><input class="form-check-input" type="checkbox" name="${k}" ${s[k] ? "checked" : ""}> <b>${label}</b>${help ? `<div class="form-text">${help}</div>` : ""}</label></div>`;
    root.innerHTML = `<div class="ehs-card"><div class="bd"><form class="row g-3" id="fsF">
      ${num("max_file_gb", "Largest file (GB)", "One file, uploaded from the web or the app.")}
      ${num("default_quota_gb", "Space per person (GB)", "0 = no limit. Change it per person in People & teams.")}
      ${num("trash_days", "Keep deleted files (days)", "Then the bin empties itself.")}
      ${num("versions_kept", "Old versions kept per file", "Uploading a file again keeps the earlier one as a version.")}
      ${num("link_max_days", "Longest a share link lives (days)", "0 = links may never expire.")}
      <div class="col-12"><label class="form-label fw-semibold">Address people outside use</label><input class="form-control" type="text" name="public_url" value="${esc(s.public_url || "")}" placeholder="https://files.example.gm"><div class="form-text">Put into share links and emails. Empty: the address you are using yourself, which may only work on this network.</div></div>
      ${chk("links_enabled", "Allow share links", "Anyone with a link can open what it points to, without an account.")}
      ${chk("chat_enabled", "Chat between people")}
      ${chk("spill_over", "Use another drive when one is 92% full")}
      ${chk("admins_see_all", "Administrators may open everyone's files", "Off (recommended): each person's “My files” stays private, even to administrators. Team folders are always open to administrators.")}
      <div class="col-12"><button class="btn btn-primary">Save</button></div></form></div></div>`;
    $("#fsF", root).onsubmit = async (e) => {
      e.preventDefault(); const f = e.target, body = {};
      $$("input", f).forEach((i) => (body[i.name] = i.type === "checkbox" ? i.checked : i.type === "text" ? i.value : +i.value));
      try { await EHF.post("admin/settings", body); EHF.toast("Saved"); } catch (err) { EHF.fail(err); }
    };
  };
})();
