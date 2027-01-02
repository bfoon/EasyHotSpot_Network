/* EasyHotSpot Files — the explorer page (/files/…). */
(function () {
  "use strict";
  const EHF = window.EHF, $ = EHF.$, $$ = EHF.$$, esc = EHF.esc;
  const VIEWS = {
    recent: ["bi-clock-history", "Recent"], starred: ["bi-star", "Starred"], shared: ["bi-people", "Shared with me"],
    photos: ["bi-images", "Photos & videos"], backups: ["bi-phone", "Phone backups"], links: ["bi-link-45deg", "Share links"],
    trash: ["bi-trash", "Bin"], search: ["bi-search", "Search"],
  };

  EHF.explorer = function (root, boot) {
    const S = { me: null, view: boot.view || "", folder: boot.start || "", data: null, sel: new Set(), layout: localStorage.getItem("fx-layout") || "grid",
      sort: localStorage.getItem("fx-sort") || "name", list: [], q: "" };
    root.innerHTML = `<div class="fx"><aside class="fx-side"><div class="ehs-card">
        <div class="dropdown"><button class="btn btn-primary fx-new" data-bs-toggle="dropdown"><i class="bi bi-plus-lg"></i> New</button>
          <ul class="dropdown-menu"><li><a class="dropdown-item" href="#" data-new="folder"><i class="bi bi-folder-plus"></i> Folder</a></li>
          <li><a class="dropdown-item" href="#" data-new="files"><i class="bi bi-file-earmark-arrow-up"></i> Upload files</a></li>
          <li${EHF.foldersWork ? "" : " hidden"}><a class="dropdown-item" href="#" data-new="dir"><i class="bi bi-folder-symlink"></i> Upload a folder</a></li>
          <li><hr class="dropdown-divider"></li>
          <li><a class="dropdown-item" href="#" data-new="doc"><i class="bi bi-file-earmark-richtext text-primary"></i> Document</a></li>
          <li><a class="dropdown-item" href="#" data-new="sheet"><i class="bi bi-table text-success"></i> Spreadsheet</a></li>
          <li><a class="dropdown-item" href="#" data-new="slides"><i class="bi bi-easel2 text-warning"></i> Presentation</a></li>
          <li><a class="dropdown-item" href="#" data-new="design"><i class="bi bi-palette2" style="color:#be185d"></i> Design</a></li>
          <li><a class="dropdown-item" href="#" data-new="text"><i class="bi bi-journal-text"></i> Text file</a></li>
          <li><a class="dropdown-item" href="/files/forms/"><i class="bi bi-ui-checks" style="color:#0891b2"></i> Form</a></li>
          <li><a class="dropdown-item" href="/files/planner/"><i class="bi bi-kanban" style="color:#7c3aed"></i> Plan</a></li>
          <li><a class="dropdown-item" href="/files/meetings/"><i class="bi bi-journal-text" style="color:#5f7d0c"></i> Meeting</a></li>
          <li><a class="dropdown-item" href="/files/office/"><i class="bi bi-grid"></i> All of Office…</a></li></ul></div>
        <nav class="fx-nav" id="fxNav"></nav><div class="fx-quota" id="fxQuota"></div></div></aside>
      <section class="fx-main"><div class="fx-bar"><div class="fx-crumbs" id="fxCrumbs"></div>
        <div class="fx-search"><i class="bi bi-search"></i><input class="form-control" id="fxQ" placeholder="Search your files" autocomplete="off"></div>
        <div class="fx-tools btn-group"><button class="btn btn-light" data-lay="grid" title="Tiles"><i class="bi bi-grid-3x3-gap"></i></button>
          <button class="btn btn-light" data-lay="list" title="List"><i class="bi bi-list-ul"></i></button></div>
        <div class="dropdown"><button class="btn btn-light" data-bs-toggle="dropdown" title="Sort"><i class="bi bi-sort-down"></i></button>
          <ul class="dropdown-menu dropdown-menu-end">${[["name", "Name"], ["-updated", "Newest first"], ["updated", "Oldest first"], ["-size", "Largest first"], ["kind", "Type"]]
            .map(([k, l]) => `<li><a class="dropdown-item" href="#" data-sort="${k}">${l}</a></li>`).join("")}</ul></div></div>
        <div class="fx-selbar" id="fxSel"><b id="fxSelN"></b><span class="ms-2 d-flex gap-1 flex-wrap">
          <button class="btn btn-sm" data-b="download"><i class="bi bi-download"></i> Download</button>
          <button class="btn btn-sm" data-b="share"><i class="bi bi-share"></i> Share</button>
          <button class="btn btn-sm" data-b="move"><i class="bi bi-folder-symlink"></i> Move</button>
          <button class="btn btn-sm" data-b="copy"><i class="bi bi-files"></i> Copy</button>
          <button class="btn btn-sm" data-b="chat"><i class="bi bi-send"></i> Send in chat</button>
          <button class="btn btn-sm" data-b="sign" title="Send this PDF for signing (EasySign)"><i class="bi bi-pen"></i> Sign</button>
          <button class="btn btn-sm" data-b="pdf" title="PDF tools: merge PDFs, or make PDFs of documents and pictures"><i class="bi bi-file-earmark-pdf"></i> PDF tools</button>
          <div class="dropdown"><button class="btn btn-sm" data-bs-toggle="dropdown" id="fxTools"><i class="bi bi-tools"></i> Tools</button><ul class="dropdown-menu" id="fxToolsMenu"></ul></div>
          <button class="btn btn-sm" data-b="star"><i class="bi bi-star"></i></button>
          <button class="btn btn-sm" data-b="trash"><i class="bi bi-trash"></i> Delete</button></span>
          <button class="btn btn-sm ms-auto" data-b="none"><i class="bi bi-x-lg"></i></button></div>
        <div id="fxBody"></div></section></div>
      <div class="fx-dropzone" id="fxDrop"><div><i class="bi bi-cloud-arrow-up"></i> Drop to upload into <span id="fxDropTo"></span></div></div>
      <input type="file" id="fxPick" multiple hidden><input type="file" id="fxPickDir" webkitdirectory hidden>`;
    const body = $("#fxBody", root);

    // ---------------------------------------------------------------- navigation
    function nav() {
      const me = S.me, here = (v, id) => (S.view === v && (!id || S.folder === id) ? "on" : "");
      const teams = me.teams.map((t) => `<a href="/files/f/${t.id}/" data-go="${t.id}" class="${here("", t.id)}"><i class="bi ${t.icon || "bi-people"}" ${t.color ? `style="color:${esc(t.color)}"` : ""}></i>${esc(t.name)}</a>`).join("");
      $("#fxNav", root).innerHTML = `
        <a href="/files/" data-go="${me.root.id}" class="${S.view === "" && S.folder === me.root.id ? "on" : ""}"><i class="bi bi-house-door"></i>My files</a>
        ${["recent", "starred", "shared", "photos"].map((v) => `<a href="/files/${v}/" data-v="${v}" class="${here(v)}"><i class="bi ${VIEWS[v][0]}"></i>${VIEWS[v][1]}</a>`).join("")}
        ${teams ? `<div class="fx-nav-title">Team folders</div>${teams}` : ""}
        <div class="fx-nav-title">More</div>
        ${me.chat ? `<a href="/files/chat/"><i class="bi bi-chat-dots"></i>Chat${me.unread ? `<span class="cnt">${me.unread}</span>` : ""}</a>` : ""}
        <a href="/files/meetings/"><i class="bi bi-journal-text"></i>Meeting Notes</a>
        ${me.backup ? `<a href="/files/backups/" data-v="backups" class="${here("backups")}"><i class="bi bi-phone"></i>Phone backups</a>` : ""}
        ${me.links ? `<a href="/files/links/" data-v="links" class="${here("links")}"><i class="bi bi-link-45deg"></i>Share links</a>` : ""}
        <a href="/files/tools/"><i class="bi bi-tools"></i>File tools</a>
        <a href="/files/office/studio/"><i class="bi bi-palette2"></i>Studio</a>
        <a href="/files/sign/"><i class="bi bi-pen"></i>EasySign</a>
        <a href="/files/trash/" data-v="trash" class="${here("trash")}"><i class="bi bi-trash"></i>Bin</a>
        <a href="/files/insights/"><i class="bi bi-pie-chart"></i>Storage</a>`;
      const q = me.quota, pct = q ? Math.min(100, me.used * 100 / q) : 0;
      $("#fxQuota", root).innerHTML = q ? `<b class="text-dark">${EHF.size(me.used)}</b> of ${EHF.size(q)} used
        <div class="fx-meter"><span style="width:${pct}%;background:${pct > 90 ? "var(--ehs-red)" : pct > 75 ? "var(--ehs-amber)" : "var(--ehs-green)"}"></span></div>`
        : `<b class="text-dark">${EHF.size(me.used)}</b> in your files`;
      $$("#fxNav a[data-go], #fxNav a[data-v]", root).forEach((a) => (a.onclick = (e) => {
        e.preventDefault(); if (a.dataset.go) openFolder(a.dataset.go); else openView(a.dataset.v);
      }));
    }

    function url() { return S.view ? `/files/${S.view}/` : S.folder === S.me.root.id ? "/files/" : `/files/f/${S.folder}/`; }
    function push() { if (location.pathname !== url()) history.pushState({ v: S.view, f: S.folder }, "", url()); }
    window.onpopstate = (e) => { const st = e.state || {}; S.view = st.v || ""; S.folder = st.f || S.me.root.id; load(false); };

    function openFolder(id) { S.view = ""; S.folder = id; S.sel.clear(); load(); }
    function openView(v) { S.view = v; S.sel.clear(); load(); }
    EHF.onChange = () => load(false);

    async function load(record = true, quiet = false) {
      if (record) push();
      nav();
      if (!quiet) { body.innerHTML = `<div class="text-center p-5"><div class="spinner-border text-success"></div></div>`; if (window.EHS && EHS.paint) EHS.paint.fresh(body); }
      try {
        if (!S.view) return drawFolder(await EHF.get(`folders/${S.folder}?sort=${encodeURIComponent(S.sort)}`));
        if (S.view === "search") return drawSearch(await EHF.get("search?q=" + encodeURIComponent(S.q)));
        if (S.view === "photos") return drawPhotos();
        if (S.view === "trash") return drawTrash(await EHF.get("trash"));
        if (S.view === "links") return drawLinks(await EHF.get("links"));
        if (S.view === "backups") return drawBackups(await EHF.get("backups"));
        if (S.view === "shared") return drawShared(await EHF.get("shared"));
        drawFlat(await EHF.get(S.view), VIEWS[S.view][1]);
      } catch (e) {
        if (quiet) return;                                      // a background refresh that failed keeps the list
        body.innerHTML = `<div class="fx-empty"><i class="bi bi-exclamation-octagon"></i><b>${esc(e.message)}</b><a href="/files/">Back to my files</a></div>`;
      }
    }

    // ---------------------------------------------------------------- drawing
    function crumbs(list, title) {
      const c = $("#fxCrumbs", root);
      if (title) { c.innerHTML = `<span>${title}</span>`; return; }
      c.innerHTML = list.map((x, i) => i === list.length - 1 ? `<span>${esc(x.name)}</span>` : `<a href="/files/f/${x.id}/" data-c="${x.id}">${esc(x.name)}</a><span class="sep"><i class="bi bi-chevron-right"></i></span>`).join("");
      $$("a[data-c]", c).forEach((a) => { a.onclick = (e) => { e.preventDefault(); openFolder(a.dataset.c); }; dropTarget(a, a.dataset.c); });
    }
    const thumb = (f) => f.thumb ? `<img loading="lazy" src="/api/v1/files/files/${f.id}/thumb" alt="">` : `<i class="bi ${EHF.icon(f.kind)} big k-${f.kind}"></i>`;
    function tileFolder(d) {
      return `<div class="fx-item fx-folder" data-folder="${d.id}" data-key="d${d.id}" draggable="${d.level !== "view"}" tabindex="0"><span class="chk"><i class="bi bi-check"></i></span>
        <div class="pic"><i class="bi ${d.icon || "bi-folder-fill"} k-folder" ${d.color ? `style="color:${esc(d.color)}"` : ""}></i></div>
        <div class="meta"><div class="nm">${esc(d.name)}</div><div class="sub">${d.files != null ? `${d.files} file${d.files === 1 ? "" : "s"}${d.folders ? ` · ${d.folders} folder${d.folders === 1 ? "" : "s"}` : ""}` : esc(d.owner || "")}</div></div></div>`;
    }
    function tileFile(f, i) {
      return `<div class="fx-item" data-file="${f.id}" data-key="f${f.id}" data-i="${i}" draggable="true" tabindex="0"><span class="chk"><i class="bi bi-check"></i></span>
        ${f.starred ? '<i class="bi bi-star-fill star"></i>' : ""}<div class="pic">${thumb(f)}${f.duration ? `<span class="dur">${EHF.dur(f.duration)}</span>` : ""}</div>
        <div class="meta"><div class="nm" title="${esc(f.name)}">${f.knock ? `<i class="bi ${f.knock.state === "ok" ? "bi-broadcast-pin text-success" : "bi-broadcast-pin text-warning"} me-1" title="${esc(f.knock.label)}${f.knock.locked ? " · read-only, follows Kura" : ""}"></i>` : ""}${esc(f.name)}</div><div class="sub">${EHF.size(f.size)} · ${f.folder_name ? esc(f.folder_name) : EHF.ago(f.updated)}</div></div></div>`;
    }
    function rowFolder(d) {
      return `<div class="fx-row" data-folder="${d.id}" data-key="d${d.id}" draggable="${d.level !== "view"}"><div class="ic"><i class="bi ${d.icon || "bi-folder-fill"} k-folder fs-5" ${d.color ? `style="color:${esc(d.color)}"` : ""}></i></div>
        <div class="nm">${esc(d.name)}</div><div class="mute hide-sm">${d.files != null ? d.files + " files" : ""}</div><div class="mute">—</div><div class="mute hide-sm">${EHF.ago(d.updated)}</div><div></div></div>`;
    }
    function rowFile(f, i) {
      return `<div class="fx-row" data-file="${f.id}" data-key="f${f.id}" data-i="${i}" draggable="true"><div class="ic">${f.thumb ? `<img loading="lazy" src="/api/v1/files/files/${f.id}/thumb">` : `<i class="bi ${EHF.icon(f.kind)} k-${f.kind} fs-5"></i>`}</div>
        <div class="nm" title="${esc(f.name)}">${f.starred ? '<i class="bi bi-star-fill text-warning me-1"></i>' : ""}${f.knock ? `<i class="bi ${f.knock.state === "ok" ? "bi-broadcast-pin text-success" : "bi-broadcast-pin text-warning"} me-1" title="${esc(f.knock.label)}${f.knock.locked ? " · read-only, follows Kura" : ""}"></i>` : ""}${esc(f.name)}</div>
        <div class="mute hide-sm">${esc(f.owner || "")}</div><div class="mute">${EHF.size(f.size)}</div><div class="mute hide-sm">${EHF.ago(f.updated)}</div>
        <div><button class="btn btn-sm btn-link text-muted p-0" data-info="${f.id}" title="Details"><i class="bi bi-three-dots-vertical"></i></button></div></div>`;
    }
    function items(folders, files, empty) {
      S.list = files;
      if (!folders.length && !files.length) return empty;
      if (S.layout === "list") {
        return `<div class="fx-list"><div class="fx-row head"><div></div><div>Name</div><div class="hide-sm">By</div><div>Size</div><div class="hide-sm">Changed</div><div></div></div>
          ${folders.map(rowFolder).join("")}${files.map(rowFile).join("")}</div>`;
      }
      return `${folders.length ? `<div class="fx-section">Folders</div><div class="fx-grid">${folders.map(tileFolder).join("")}</div>` : ""}
        ${files.length ? `<div class="fx-section">Files</div><div class="fx-grid">${files.map(tileFile).join("")}</div>` : ""}`;
    }

    function drawFolder(d) {
      S.data = d; crumbs(d.crumbs);
      const canEdit = d.folder.level !== "view";
      const shared = d.shared.length ? `<div class="small text-muted mb-2"><i class="bi bi-people"></i> Shared with ${d.shared.map((s) => esc(s.user.name)).join(", ")}</div>` : "";
      const tools = `<div class="d-flex gap-2 mb-2 flex-wrap">${canEdit ? `<button class="btn btn-sm btn-light" data-t="upload"><i class="bi bi-cloud-arrow-up"></i> Upload files</button>
        ${EHF.foldersWork ? '<button class="btn btn-sm btn-light" data-t="updir" title="With all its files and the folders in it"><i class="bi bi-folder-symlink"></i> Upload a folder</button>' : ""}
        <button class="btn btn-sm btn-light" data-t="folder"><i class="bi bi-folder-plus"></i> New folder</button>` : `<span class="badge text-bg-light"><i class="bi bi-eye"></i> You can view this folder</span>`}
        ${d.folder.level === "manage" && d.folder.parent ? `<button class="btn btn-sm btn-light" data-t="share"><i class="bi bi-share"></i> Share folder</button>` : ""}
        ${d.files.length + d.folders.length ? `<button class="btn btn-sm btn-light" data-t="zip"><i class="bi bi-file-zip"></i> Download all</button>
        <div class="dropdown"><button class="btn btn-sm btn-light" data-bs-toggle="dropdown"><i class="bi bi-tools"></i> Tools</button><ul class="dropdown-menu"><li><a class="dropdown-item" href="#" data-t="mkzip"><i class="bi bi-file-zip"></i> Zip this folder…</a></li>${canEdit && d.files.length ? `<li><a class="dropdown-item" href="#" data-t="sort"><i class="bi bi-folder-check"></i> Sort into folders…</a></li><li><a class="dropdown-item" href="#" data-t="renall"><i class="bi bi-input-cursor-text"></i> Rename all…</a></li>` : ""}<li><a class="dropdown-item" href="/files/tools/"><i class="bi bi-grid"></i> All tools</a></li></ul></div>` : ""}
        ${S.me.admin && d.folder.parent === null ? `<button class="btn btn-sm btn-light" data-t="drive"><i class="bi bi-device-hdd"></i> Drive${d.folder.drive ? ": " + esc(d.folder.drive) : ""}</button>` : ""}
        ${d.folder.parent && canEdit ? `<div class="dropdown"><button class="btn btn-sm btn-light" data-bs-toggle="dropdown"><i class="bi bi-three-dots"></i></button><ul class="dropdown-menu">
          <li><a class="dropdown-item" href="#" data-t="rename">Rename folder</a></li><li><a class="dropdown-item" href="#" data-t="color">Colour</a></li>
          <li><a class="dropdown-item text-danger" href="#" data-t="trash">Delete folder</a></li></ul></div>` : ""}</div>`;
      const empty = `<div class="fx-empty"><i class="bi bi-cloud-arrow-up"></i><b>${canEdit ? "Drop files or whole folders here" : "Nothing here yet"}</b>
        ${canEdit ? `or <a href="#" data-t="upload">choose files</a>${EHF.foldersWork ? ' or <a href="#" data-t="updir">a folder</a>' : ""} — any size; a dropped connection carries on where it stopped.` : ""}</div>`;
      const half = canEdit && EHF.folderLeft();
      body.innerHTML = (half ? `<div class="fo-half"><i class="bi bi-folder-symlink"></i><span><b>“${esc(half.name)}” did not arrive completely</b><small>${half.done.toLocaleString("en")} of ${half.n.toLocaleString("en")} files are here. Choose the same folder again, and only the rest is sent.</small></span><button class="btn btn-sm btn-primary" data-half="go">Choose it again</button><button class="btn btn-sm btn-light" data-half="no">Leave it</button></div>` : "") + shared + tools + items(d.folders, d.files, empty) +
        (d.more ? `<div class="text-center my-3"><button class="btn btn-light" data-t="more">Show more (${d.total - d.files.length} left)</button></div>` : "");
      wire();
      $$("[data-half]", body).forEach((b) => (b.onclick = () => { if (b.dataset.half === "no") { EHF.folderForget(); b.closest(".fo-half").remove(); } else { goOn = half.to; $("#fxPickDir", root).click(); } }));
      $$("[data-t]", body).forEach((b) => (b.onclick = (e) => { e.preventDefault(); folderTool(b.dataset.t, d); }));
    }

    const canPut = (d) => d.folder.level !== "view";
    async function folderTool(t, d) {
      const f = d.folder;
      try {
        if (t === "upload") $("#fxPick", root).click(); else if (t === "updir") $("#fxPickDir", root).click();
        else if (t === "folder") newFolder();
        else if (t === "share") EHF.share({ type: "folder", id: f.id, name: f.name });
        else if (t === "mkzip") EHF.tools.zip([{ id: f.id, name: f.name, folder_: true }], canPut(d) ? { here: f.id } : {});
        else if (t === "sort") EHF.tools.sort(f.id); else if (t === "renall") EHF.tools.rename(d.files);
        else if (t === "zip") location.href = `/api/v1/files/zip?folder=${f.id}`;
        else if (t === "rename") { const n = await EHF.ask("Rename folder", "Name", f.name); if (n) { await EHF.post(`folders/${f.id}/action`, { action: "rename", name: n }); load(false); } }
        else if (t === "color") {
          const c = await EHF.ask("Folder colour", "A colour such as #0b7a4b, or empty for the usual yellow", f.color);
          if (c !== null) { await EHF.post(`folders/${f.id}/action`, { action: "style", color: c }); load(false); }
        } else if (t === "trash") {
          if (await EHF.confirm("Delete folder?", `“${esc(f.name)}” and everything in it go to the Bin for ${S.me.trash_days || 30} days.`, "Delete", true)) {
            await EHF.post(`folders/${f.id}/action`, { action: "trash" }); openFolder(f.parent);
          }
        } else if (t === "more") {
          const more = await EHF.get(`folders/${f.id}?sort=${S.sort}&offset=${d.files.length}`);
          d.files = d.files.concat(more.files); d.more = more.more; drawFolder(d);
        } else if (t === "drive") {
          const drives = (await EHF.get("admin/drives")).drives.filter((x) => x.status === "ok" && !x.read_only);
          EHF.modal({ title: "Which drive keeps this folder?", ok: "Move", body: `<p class="small text-muted">New files go there, and the files already in it move in the background.</p>
            ${drives.map((x) => `<label class="d-flex gap-2 align-items-center border rounded-3 p-2 mb-2"><input type="radio" name="dv" value="${x.id}" ${x.name === f.drive ? "checked" : ""}>
            <span class="flex-grow-1"><b>${esc(x.name)}</b><br><small class="text-muted">${EHF.size(x.free)} free of ${EHF.size(x.total)}</small></span></label>`).join("")}`,
            onOk: async (el) => { const v = el.querySelector("input:checked"); if (!v) return false; const r = await EHF.post(`folders/${f.id}/action`, { action: "drive", drive: v.value }); EHF.toast(r.message || "Done"); } });
        }
      } catch (e) { EHF.fail(e); }
    }

    async function newFolder() {
      const n = await EHF.ask("New folder", "Name", "New folder", "Create");
      if (!n) return;
      try { const r = await EHF.post("folders", { parent: S.folder, name: n }); EHF.toast(`“${r.folder.name}” created`); load(false); } catch (e) { EHF.fail(e); }
    }

    function drawFlat(r, title) {
      crumbs(null, title);
      body.innerHTML = items([], r.files, `<div class="fx-empty"><i class="bi ${VIEWS[S.view][0]}"></i><b>Nothing here yet</b>${S.view === "starred" ? "Star files to find them quickly here." : ""}</div>`);
      wire();
    }
    function drawSearch(r) {
      crumbs(null, `Results for “${esc(S.q)}”`);
      body.innerHTML = items(r.folders, r.files, `<div class="fx-empty"><i class="bi bi-search"></i><b>Nothing matches “${esc(S.q)}”</b>Try part of the name.</div>`);
      wire();
    }
    function drawShared(r) {
      crumbs(null, "Shared with me");
      body.innerHTML = items(r.folders, r.files, `<div class="fx-empty"><i class="bi bi-people"></i><b>Nothing shared with you yet</b>When someone shares a folder or file with you, it shows up here.</div>`) +
        (r.by_me.folders.length + r.by_me.files.length ? `<h6 class="fw-bold mt-4">You share</h6>` + items(r.by_me.folders, r.by_me.files, "") : "");
      S.list = r.files.concat(r.by_me.files);
      wire();
    }
    async function drawPhotos() {
      crumbs(null, "Photos & videos");
      body.innerHTML = `<div id="fxPh"></div><div class="text-center my-3"><button class="btn btn-light d-none" id="fxPhMore">Older…</button></div>`;
      S.list = [];
      const box = $("#fxPh", body), more = $("#fxPhMore", body);
      let last = "";
      const page = async (before) => {
        const r = await EHF.get("photos" + (before ? "?before=" + encodeURIComponent(before) : ""));
        if (!r.files.length && !S.list.length) { box.innerHTML = `<div class="fx-empty"><i class="bi bi-images"></i><b>No photos yet</b>Back up your phone's camera in the EasyHotSpot app, or drop photos into any folder.</div>`; return; }
        let html = "";
        r.files.forEach((f) => {
          const d = new Date(f.when), m = d.toLocaleDateString([], { month: "long", year: "numeric" });
          if (m !== last) { html += `${last ? "</div>" : ""}<div class="fx-month">${m}</div><div class="fx-photos">`; last = m; }
          const i = S.list.push(f) - 1;
          html += `<div class="ph" data-i="${i}">${f.thumb ? `<img loading="lazy" src="/api/v1/files/files/${f.id}/thumb">` : `<div class="h-100 d-grid" style="place-items:center"><i class="bi ${EHF.icon(f.kind)} fs-2"></i></div>`}
            ${f.kind === "video" ? `<span class="dur"><i class="bi bi-play-fill"></i>${f.duration ? EHF.dur(f.duration) : ""}</span>` : ""}</div>`;
        });
        box.insertAdjacentHTML("beforeend", html + "</div>");
        // a month split over two pages keeps one heading: merge the open grid
        $$(".fx-photos", box).forEach((g) => { const n = g.nextElementSibling; if (n && n.classList.contains("fx-photos")) { n.childNodes.forEach((c) => g.appendChild(c.cloneNode(true))); n.remove(); } });
        $$(".ph", box).forEach((p) => (p.onclick = () => EHF.viewer(S.list, +p.dataset.i)));
        more.classList.toggle("d-none", !r.next); more.onclick = () => page(r.next).catch(EHF.fail);
      };
      await page("");
    }
    function drawTrash(r) {
      crumbs(null, "Bin");
      const all = r.folders.length + r.files.length;
      body.innerHTML = `<div class="alert alert-light border small">Things you delete stay here for <b>${r.days} days</b>, then they are gone for good.
        ${all ? `<button class="btn btn-sm btn-outline-danger float-end" id="fxEmpty">Empty the bin</button>` : ""}</div>` +
        (all ? `<div class="fx-list">${r.folders.map((d) => `<div class="fx-row"><div class="ic"><i class="bi bi-folder-fill k-folder fs-5"></i></div><div class="nm">${esc(d.name)}</div>
          <div class="mute hide-sm"></div><div class="mute">folder</div><div class="mute hide-sm">${EHF.ago(d.trashed)}</div><div><button class="btn btn-sm btn-light" data-rf="${d.id}">Restore</button></div></div>`).join("")}
          ${r.files.map((f) => `<div class="fx-row"><div class="ic"><i class="bi ${EHF.icon(f.kind)} k-${f.kind} fs-5"></i></div><div class="nm">${esc(f.name)}</div>
          <div class="mute hide-sm">from ${esc(f.folder_name)}</div><div class="mute">${EHF.size(f.size)}</div><div class="mute hide-sm">${EHF.ago(f.trashed)}</div>
          <div class="d-flex gap-1"><button class="btn btn-sm btn-light" data-r="${f.id}">Restore</button></div></div>`).join("")}</div>`
          : `<div class="fx-empty"><i class="bi bi-trash"></i><b>The bin is empty</b></div>`);
      $$("[data-r]", body).forEach((b) => (b.onclick = () => EHF.post(`files/${b.dataset.r}/action`, { action: "restore" }).then(() => { EHF.toast("Restored"); load(false); }, EHF.fail)));
      $$("[data-rf]", body).forEach((b) => (b.onclick = () => EHF.post(`folders/${b.dataset.rf}/action`, { action: "restore" }).then(() => { EHF.toast("Restored"); load(false); }, EHF.fail)));
      const em = $("#fxEmpty", body);
      if (em) em.onclick = async () => { if (await EHF.confirm("Empty the bin?", "Everything in it is deleted for good.", "Delete for good", true)) { await EHF.post("trash", { action: "empty" }); load(false); } };
    }
    function drawLinks(r) {
      crumbs(null, "Share links"); const live = r.links.filter((x) => x.alive), gone = r.links.filter((x) => !x.alive), name = (x) => `<div class="d-flex align-items-center gap-2 mb-2"><i class="bi ${x.folder ? "bi-folder-fill k-folder" : EHF.icon(x.kind) + " k-" + x.kind} fs-5"></i><b class="text-truncate">${esc(x.name)}</b></div>`;
      body.innerHTML = r.links.length ? `<div class="row g-3">${live.map((x) => `<div class="col-xl-6"><div class="ehs-card p-3 h-100">${name(x)}${EHF.linkCard(x)}</div></div>`).join("")}</div>${gone.length ? `<h6 class="fw-bold mt-4">Do not work any more</h6><div class="fx-list">${gone.map((x) => `<div class="fx-row" style="grid-template-columns:34px 1fr 190px 110px"><div class="ic"><i class="bi ${x.folder ? "bi-folder" : "bi-file-earmark"} fs-5"></i></div><div class="nm">${esc(x.name)}<div class="mute">${x.recipient ? esc(x.recipient) + " · " : ""}${x.views} views · ${x.downloads} downloads</div></div><div><button class="btn btn-sm btn-light" data-who="${x.id}">Who opened it</button></div><div><button class="btn btn-sm btn-light" data-del="${x.id}">Remove</button></div></div>`).join("")}</div>` : ""}`
        : `<div class="fx-empty"><i class="bi bi-link-45deg"></i><b>No share links</b>Open a file or folder and choose Share to make one.</div>`;
      EHF.linkCards(body, live, () => load(false)); $$("[data-who]", body).forEach((b) => (b.onclick = () => EHF.linkWho(b.dataset.who)));
      $$("[data-del]", body).forEach((b) => (b.onclick = () => EHF.post("links/" + b.dataset.del, { action: "delete" }).then(() => load(false), EHF.fail)));
    }
    function drawBackups(r) {
      crumbs(null, "Phone backups");
      body.innerHTML = `<div class="alert alert-light border small"><i class="bi bi-phone"></i> In the <b>EasyHotSpot app</b>, open <b>Files › Backup</b>, choose a folder or album on the phone
        and a folder here. The app sends new and changed files by itself (on Wi-Fi, if you want) — deleting a photo on the phone never deletes it here.</div>` +
        (r.backups.length ? r.backups.map((b) => `<div class="ehs-card p-3 mb-2 d-flex align-items-center gap-3 flex-wrap">
          <i class="bi ${b.source === "photos" ? "bi-images" : "bi-folder"} fs-3 text-success"></i>
          <div class="flex-grow-1"><b>${esc(b.name)}</b> <span class="text-muted small">from ${esc(b.device)} → <a href="/files/f/${b.folder}/">${esc(b.folder_name)}</a></span>
          <div class="small text-muted">${b.files} files · ${EHF.size(b.bytes)} · ${b.last_ok ? "last complete " + EHF.ago(b.last_ok) : "not complete yet"} · ${esc(b.status)}</div></div>
          <span class="badge ${b.paused ? "text-bg-secondary" : b.auto ? "text-bg-success" : "text-bg-light"}">${b.paused ? "paused" : b.auto ? "automatic" + (b.wifi_only ? " · Wi-Fi" : "") : "manual"}</span>
          <button class="btn btn-sm btn-light" data-p="${b.id}" data-on="${b.paused ? 0 : 1}">${b.paused ? "Resume" : "Pause"}</button>
          <button class="btn btn-sm btn-outline-danger" data-d="${b.id}" title="Stop backing up (keeps the files)"><i class="bi bi-x-lg"></i></button></div>`).join("")
          : `<div class="fx-empty"><i class="bi bi-phone"></i><b>No phone backups yet</b>Set one up in the EasyHotSpot app on your phone.</div>`);
      $$("[data-p]", body).forEach((b) => (b.onclick = () => EHF.post("backups/" + b.dataset.p, { action: "update", paused: b.dataset.on === "1" }).then(() => load(false), EHF.fail)));
      $$("[data-d]", body).forEach((b) => (b.onclick = async () => { if (await EHF.confirm("Stop this backup?", "The files already backed up stay in their folder.", "Stop", true)) EHF.post("backups/" + b.dataset.d, { action: "delete" }).then(() => load(false), EHF.fail); }));
    }

    // ---------------------------------------------------------------- selection & interaction
    function selUI() {
      const n = S.sel.size, bar = $("#fxSel", root);
      bar.classList.toggle("on", n > 0);
      $("#fxSelN", root).textContent = `${n} selected`;
      $$("[data-file],[data-folder]", body).forEach((x) => x.classList.toggle("sel", S.sel.has(x.dataset.file || "d:" + x.dataset.folder)));
      body.classList.toggle("fx-selecting", n > 0);
    }
    let lastClick = -1;
    function wire() {
      const els = $$("[data-file],[data-folder]", body);
      els.forEach((x, idx) => {
        const key = x.dataset.file || "d:" + x.dataset.folder;
        x.onclick = (e) => {
          if (e.target.closest("[data-info]")) { e.stopPropagation(); return EHF.details(e.target.closest("[data-info]").dataset.info); }
          if (e.target.closest(".chk") || e.ctrlKey || e.metaKey || S.sel.size) {
            if (e.shiftKey && lastClick >= 0) { const [a, b] = [Math.min(lastClick, idx), Math.max(lastClick, idx)]; els.slice(a, b + 1).forEach((y) => S.sel.add(y.dataset.file || "d:" + y.dataset.folder)); }
            else S.sel.has(key) ? S.sel.delete(key) : S.sel.add(key);
            lastClick = idx; selUI(); return;
          }
          if (x.dataset.folder) openFolder(x.dataset.folder);
          else if (EHF.office.kind((S.list[+x.dataset.i] || {}).name)) location.href = EHF.office.url(S.list[+x.dataset.i]);
          else EHF.viewer(S.list, +x.dataset.i);
        };
        x.oncontextmenu = (e) => { if (x.dataset.file) { e.preventDefault(); EHF.details(x.dataset.file); } };
        x.onkeydown = (e) => { if (e.key === "Enter") x.click(); };
        x.ondragstart = (e) => {
          if (!S.sel.has(key)) { S.sel.clear(); S.sel.add(key); selUI(); }
          e.dataTransfer.setData("text/ehs-items", JSON.stringify([...S.sel])); e.dataTransfer.effectAllowed = "move";
        };
        if (x.dataset.folder) dropTarget(x, x.dataset.folder);
      });
      selUI();
    }
    function dropTarget(el, folderId) {
      el.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/ehs-items") || e.dataTransfer.types.includes("Files")) { e.preventDefault(); e.stopPropagation(); el.classList.add("drop-hot"); hideDrop(); } });
      el.addEventListener("dragleave", () => el.classList.remove("drop-hot"));
      el.addEventListener("drop", async (e) => {
        e.preventDefault(); e.stopPropagation(); el.classList.remove("drop-hot"); hideDrop();
        const moving = e.dataTransfer.getData("text/ehs-items");
        if (moving) {
          const keys = JSON.parse(moving).filter((k) => k !== "d:" + folderId);
          await bulk("move", keys, folderId);
        } else if (e.dataTransfer.files.length) {
          const got = await entriesToList(e.dataTransfer);
          EHF.uploadInto(folderId, got, (soon) => load(false, soon === true));
        }
      });
    }
    async function bulk(action, keys, to) {
      keys = keys || [...S.sel];
      const files = keys.filter((k) => !k.startsWith("d:")), folders = keys.filter((k) => k.startsWith("d:")).map((k) => k.slice(2));
      try {
        const r = await EHF.post("bulk", { action, files, folders, to });
        EHF.toast(`${r.done} ${action === "move" ? "moved" : action === "copy" ? "copied" : action === "trash" ? "moved to the bin" : "done"}${r.errors.length ? ` · ${r.errors.length} not allowed` : ""}`, r.errors.length && !r.done ? "error" : "");
        S.sel.clear(); load(false); refreshMe();
      } catch (e) { EHF.fail(e); }
    }
    // what is chosen, with names, for the tools
    const picked = () => [...S.sel].map((k) => { const d = k.startsWith("d:"), id = d ? k.slice(2) : k, f = !d && S.list.find((x) => x.id === id); return f || { id, folder_: d, name: ($(`[data-${d ? "folder" : "file"}="${id}"] .nm`, body) || {}).textContent || "File" }; });
    $("#fxTools", root).addEventListener("show.bs.dropdown", () => { const m = EHF.tools.menu(picked()), box = $("#fxToolsMenu", root); box.innerHTML = m.map(([i, t], n) => `<li><a class="dropdown-item" href="#" data-n="${n}"><i class="bi ${i}"></i> ${t}</a></li>`).join(""); $$("[data-n]", box).forEach((a) => (a.onclick = (e) => { e.preventDefault(); m[+a.dataset.n][2](); })); });
    $$("[data-b]", root).forEach((b) => (b.onclick = async () => {
      const a = b.dataset.b, keys = [...S.sel];
      if (a === "none") { S.sel.clear(); return selUI(); }
      if (a === "pdf") {
        const files = keys.filter((k) => !k.startsWith("d:"));
        if (!files.length) return EHF.toast("Choose files (not folders) for the PDF tools", "error");
        location.href = files.length === 1 ? `/files/pdf/?file=${files[0]}` : `/files/pdf/?files=${files.join(",")}`;
        return;
      }
      if (a === "download") {
        const files = keys.filter((k) => !k.startsWith("d:")), folders = keys.filter((k) => k.startsWith("d:")).map((k) => k.slice(2));
        if (files.length === 1 && !folders.length) location.href = `/api/v1/files/files/${files[0]}/content`;
        else location.href = "/api/v1/files/zip?" + files.map((f) => "file=" + f).concat(folders.map((f) => "folder=" + f)).join("&");
        return;
      }
      if (a === "share") {
        if (keys.length !== 1) return EHF.tools.shareMany(picked());
        const k = keys[0]; const isF = k.startsWith("d:");
        const name = $(`[data-${isF ? "folder" : "file"}="${isF ? k.slice(2) : k}"] .nm`, body)?.textContent || "";
        return EHF.share({ type: isF ? "folder" : "file", id: isF ? k.slice(2) : k, name });
      }
      if (a === "move" || a === "copy") { const to = await EHF.pickFolder(a === "move" ? "Move to" : "Copy to", a === "move" ? "Move here" : "Copy here"); if (to) bulk(a, keys, to); return; }
      if (a === "trash") { if (await EHF.confirm("Delete?", `${keys.length} item${keys.length > 1 ? "s go" : " goes"} to the Bin.`, "Delete", true)) bulk("trash", keys); return; }
      if (a === "star") return bulk("star", keys);
      if (a === "sign") {
        const files = keys.filter((k) => !k.startsWith("d:"));
        const nm = files.length === 1 ? ($(`[data-file="${files[0]}"] .nm`, body)?.textContent || "") : "";
        if (files.length !== 1 || !/\.pdf$/i.test(nm)) return EHF.toast("Choose one PDF to send for signing", "error");
        location.href = `/files/sign/new/?file=${files[0]}`;
        return;
      }
      if (a === "chat") {
        const files = keys.filter((k) => !k.startsWith("d:"));
        if (!files.length) return EHF.toast("Choose files (not folders) to send", "error");
        const who = await EHF.pickPeople({ title: "Send to", ok: "Send" });
        if (!who) return;
        const c = (await EHF.post("chats", { users: [who[0].id] })).chat;
        await EHF.post(`chats/${c.id}`, { files, text: "" });
        EHF.toast(`Sent to ${who[0].name} — no new upload, full quality`); S.sel.clear(); selUI();
      }
    }));

    // ---------------------------------------------------------------- search, layout, keys
    let qt;
    $("#fxQ", root).oninput = (e) => {
      clearTimeout(qt); const v = e.target.value.trim();
      qt = setTimeout(() => { if (v) { S.q = v; S.view = "search"; load(false); } else if (S.view === "search") { S.view = ""; load(false); } }, 280);
    };
    $$("[data-lay]", root).forEach((b) => (b.onclick = () => { S.layout = b.dataset.lay; localStorage.setItem("fx-layout", S.layout); load(false); }));
    $$("[data-sort]", root).forEach((b) => (b.onclick = (e) => { e.preventDefault(); S.sort = b.dataset.sort; localStorage.setItem("fx-sort", S.sort); load(false); }));
    $$("[data-new]", root).forEach((b) => (b.onclick = (e) => {
      e.preventDefault();
      if (S.view || (S.data && S.data.folder.level === "view")) { if (b.dataset.new !== "folder") { S.view = ""; S.folder = S.me.root.id; load(); } }
      if (["doc", "sheet", "slides"].includes(b.dataset.new)) return newOffice(b.dataset.new);
      const into = !S.view && S.data && S.data.folder.level !== "view" ? S.folder : S.me.root.id;
      if (b.dataset.new === "design") return (location.href = "/files/office/studio/?folder=" + into);
      if (b.dataset.new === "text") return EHF.tools.newText(into);
      if (b.dataset.new === "folder") newFolder(); else if (b.dataset.new === "files") $("#fxPick", root).click(); else $("#fxPickDir", root).click();
    }));
    const target = () => (S.view || !S.data ? S.me.root.id : S.folder);
    // a new EasyOffice document in this folder, opened in its editor
    async function newOffice(kind) {
      const can = !S.view && S.data && S.data.folder.level !== "view";
      try {
        const r = await fetch("/files/office/api/new/", { method: "POST", credentials: "same-origin", body: JSON.stringify({ kind, folder: can ? S.folder : S.me.root.id }),
          headers: { "X-CSRFToken": EHF.csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || !d.ok) throw new Error(d.error || "The document could not be made.");
        location.href = d.url;
      } catch (e) { EHF.fail(e); }
    }
    $("#fxPick", root).onchange = (e) => { EHF.uploadInto(target(), [...e.target.files], () => { load(false); refreshMe(); }); e.target.value = ""; };
    let goOn = "";                                             // the folder in which an upload stopped
    EHF.folderName = (id) => (S.data && S.data.folder.id === id ? S.data.folder.name : ((S.data || {}).folders || []).concat(S.me.teams || [], [S.me.root]).filter((x) => x && x.id === id).map((x) => x.name)[0]);
    $("#fxPickDir", root).onchange = (e) => {
      const list = EHF.pickedFolder(e.target.files), to = goOn || target(); goOn = ""; e.target.value = "";
      EHF.uploadInto(to, list, (soon) => { load(false, soon === true); if (soon !== true) refreshMe(); });
    };
    document.addEventListener("keydown", (e) => {
      if (e.target.matches("input,textarea,select") || $(".modal.show") || $("#fxViewer.on")) return;
      if (e.key === "Escape" && S.sel.size) { S.sel.clear(); selUI(); }
      if ((e.ctrlKey || e.metaKey) && e.key === "a" && !S.view) { e.preventDefault(); $$("[data-file],[data-folder]", body).forEach((x) => S.sel.add(x.dataset.file || "d:" + x.dataset.folder)); selUI(); }
      if (e.key === "Delete" && S.sel.size) $('[data-b="trash"]', root).click();
      if (e.key === "/") { e.preventDefault(); $("#fxQ", root).focus(); }
    });

    // whole-page drop zone
    const dz = $("#fxDrop", root); let dzt;
    const hideDrop = () => dz.classList.remove("on");
    window.addEventListener("dragover", (e) => {
      if (!e.dataTransfer.types.includes("Files")) return; e.preventDefault();
      const can = !S.view && S.data && S.data.folder.level !== "view";
      if (can) { $("#fxDropTo", root).textContent = S.data.folder.name; dz.classList.add("on"); }
      clearTimeout(dzt); dzt = setTimeout(hideDrop, 150);
    });
    window.addEventListener("drop", async (e) => {
      if (!e.dataTransfer.files.length) return; e.preventDefault(); hideDrop();
      if (S.view || !S.data || S.data.folder.level === "view") return EHF.toast("Open a folder you can add to first", "error");
      EHF.uploadInto(S.folder, await entriesToList(e.dataTransfer), (soon) => { load(false, soon === true); if (soon !== true) refreshMe(); });
    });
    const entriesToList = (dt) => EHF.dropped(dt, (n) => { if (n === 1000) EHF.toast("A large folder. Looking inside…"); });

    async function refreshMe() { try { S.me = EHF.me = await EHF.get("me"); nav(); } catch (e) { /* keep the old one */ } }
    (async () => {
      try { S.me = EHF.me = await EHF.get("me"); } catch (e) { body.innerHTML = `<div class="fx-empty"><i class="bi bi-lock"></i><b>${esc(e.message)}</b></div>`; return; }
      const ask = new URLSearchParams(location.search), shareId = ask.get("share"), detailsId = ask.get("details"), fileId = ask.get("file");
      if (!S.folder && !S.view) S.folder = S.me.root.id;
      if (S.view && !VIEWS[S.view]) { S.view = ""; S.folder = S.me.root.id; }
      history.replaceState({ v: S.view, f: S.folder }, "", url());
      await load(false);
      if (detailsId) EHF.details(detailsId);
      if (fileId) EHF.get("files/" + fileId).then((f) => EHF.viewer([f], 0), EHF.fail);       // /files/f/…/?file=… opens it
      if (shareId) EHF.get("files/" + shareId).then((f) => EHF.share({ type: "file", id: f.id, name: f.name }), EHF.fail);
      // a file someone else uploads or moves here shows up by itself; not while things are selected, dragged,
      // or in the photo timeline (it pages as you scroll)
      EHF.live(root, () => load(false, true), { paint: body, every: 45, skip: () => S.sel.size > 0 || S.view === "photos" || S.view === "search" || !!S.dragging });
    })();
  };
})();
