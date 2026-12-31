/* EasyOffice shared helpers (window.OX): API calls, toasts, dialogs, a file picker, autosave, menus, tips. */
(function () {
  "use strict";
  const OX = (window.OX = {});
  OX.esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  OX.csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  OX.$ = (s, r) => (r || document).querySelector(s);
  OX.$$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  OX.boot = (id) => { const n = document.getElementById(id || "oxBoot"); return n ? JSON.parse(n.textContent) : {}; };
  let who; OX.guest = () => { if (who === undefined) { const b = OX.boot(); who = b.guest ? { url: b.guest, id: b.file.id } : null; } return who; };
  OX.uid = (p) => (p || "x") + Math.random().toString(36).slice(2, 8);

  OX.api = async function (url, body, opt) {
    opt = opt || {};
    const g = OX.guest();                                   // a visitor of a share link: this one file, nothing else
    if (g && url.startsWith("/files/")) { if (url !== `/files/office/api/${g.id}/`) throw new Error("This needs an account on this box. You can change and save this document."); url = g.url; }
    const init = { method: body === undefined ? "GET" : "POST", headers: { "X-CSRFToken": OX.csrf(), "Accept": "application/json", "x-requested-with": "fetch" } };
    const mine = /^\/files\/office\/api\/([0-9a-f-]{36}|local-[0-9a-f-]{36})\/$/.exec(url); if (OX.sha === undefined) OX.sha = (OX.boot().file || {}).sha || "";
    if (mine && body !== undefined && OX.sha) init.headers["X-EHS-Sha"] = OX.sha;       // the content this page stands on: the desktop app needs it when the box goes away
    if (body instanceof FormData) init.body = body;
    else if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); for (const k in OX.alias || {}) init.body = init.body.split(k).join(OX.alias[k]); }      // a picture added without the box has its real number now
    let r;
    try { r = await fetch(url, init); } catch (e) { const err = new Error("The box cannot be reached. Check the connection."); err.offline = true; throw err; }
    let d = {};
    try { d = await r.json(); } catch (e) { if (!r.ok) throw new Error(r.status === 413 ? "That is too large." : "Something went wrong (" + r.status + ")."); }
    if (!r.ok || d.ok === false) { const err = new Error(d.error || "Something went wrong (" + r.status + ")."); err.status = r.status; err.data = d; throw err; }
    if (mine && d.file && d.file.sha && d.file.id === (OX.boot().file || {}).id) OX.sha = d.file.sha;
    if (mine && d.file && d.file.name && document.title.includes(" · ")) { const n = d.file.name.replace(/\.eh\w+$/, ""), t = document.title.split(" · "); if (t[0] !== n && t.length === 2) document.title = `${n} · ${t[1]}`; }
    return d;
  };

  OX.toast = function (msg, kind, ms) {
    let host = OX.$(".ox-toasts");
    if (!host) { host = document.createElement("div"); host.className = "ox-toasts"; document.body.appendChild(host); }
    const t = document.createElement("div");
    t.className = "ox-toast " + (kind || "");
    const icon = { bad: "bi-exclamation-octagon", ok: "bi-check-circle", warn: "bi-exclamation-triangle" }[kind] || "bi-info-circle";
    t.innerHTML = `<i class="bi ${icon}"></i><span>${msg}</span>`;
    host.appendChild(t);
    setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 300); }, ms || (kind === "bad" ? 6000 : 3200));
    return t;
  };
  OX.fail = (e) => OX.toast(OX.esc(e && e.message ? e.message : e), "bad");

  /* dialog: OX.dialog({title, body (html), buttons: [{label, value, cls}], wide}) → Promise(value | null); the body's
     form fields are returned in .form when a button is pressed */
  OX.dialog = function (o) {
    return new Promise((done) => {
      const back = document.createElement("div");
      back.className = "ox-dlg-back";
      back.innerHTML = `<div class="ox-dlg ${o.wide ? "wide" : ""} ${o.cls || ""}" role="dialog" aria-modal="true">
        <div class="ox-dlg-h"><b>${o.icon ? `<i class="bi ${o.icon}"></i> ` : ""}${OX.esc(o.title || "")}</b><button class="btn-close" data-x></button></div>
        <div class="ox-dlg-b">${o.body || ""}</div>
        <div class="ox-dlg-f">${(o.buttons || [{ label: "OK", value: true, cls: "btn-primary" }]).map((b, i) =>
          `<button class="btn btn-sm ${b.cls || "btn-light"}" data-i="${i}">${b.label}</button>`).join("")}</div></div>`;
      document.body.appendChild(back);
      const box = back.firstElementChild;
      const close = (v) => {
        const form = {};
        OX.$$("[name]", box).forEach((n) => { if (n.type === "radio") { if (n.checked) form[n.name] = n.value; return; } form[n.name] = n.type === "checkbox" ? n.checked : n.value; });
        back.remove(); document.removeEventListener("keydown", key, true);
        done(v === null ? null : { value: v, form });
      };
      const key = (e) => {
        if (e.key === "Escape") { e.stopPropagation(); close(null); }
        if (e.key === "Enter" && e.target.tagName !== "TEXTAREA" && !e.shiftKey) {
          const b = (o.buttons || [{ value: true }]).findIndex((x) => (x.cls || "").includes("primary") || (x.cls || "").includes("danger"));
          if (b >= 0) { e.preventDefault(); close(o.buttons ? o.buttons[b].value : true); }
        }
      };
      document.addEventListener("keydown", key, true);
      back.addEventListener("mousedown", (e) => { if (e.target === back) close(null); });
      OX.$("[data-x]", box).onclick = () => close(null);
      OX.$$("[data-i]", box).forEach((b) => (b.onclick = () => close((o.buttons || [{ value: true }])[+b.dataset.i].value)));
      if (o.onOpen) o.onOpen(box);
      const first = OX.$("input:not([type=hidden]),select,textarea", box);
      if (first) setTimeout(() => { first.focus(); if (first.select) first.select(); }, 30);
    });
  };
  OX.ask = async (title, label, value, opt) => {
    const r = await OX.dialog({ title, icon: (opt || {}).icon, body: `<label class="form-label small text-muted">${OX.esc(label || "")}</label>
      <input class="form-control" name="v" value="${OX.esc(value || "")}" ${(opt || {}).type ? `type="${opt.type}"` : ""}>`,
      buttons: [{ label: "Cancel", value: false }, { label: (opt || {}).ok || "OK", value: true, cls: "btn-primary" }] });
    return r && r.value ? r.form.v : null;
  };
  OX.confirm = async (title, text, ok, danger) => {
    const r = await OX.dialog({ title, body: `<p class="mb-0">${text || ""}</p>`,
      buttons: [{ label: "Cancel", value: false }, { label: ok || "OK", value: true, cls: danger ? "btn-danger" : "btn-primary" }] });
    return !!(r && r.value);
  };

  /* a file from the file server: OX.pick({kinds: "pdf,image", multiple, title}) → Promise([{id, name, kind}]) */
  OX.pick = function (o) {
    o = o || {};
    return new Promise((done) => {
      let chosen = [];
      OX.dialog({ title: o.title || "Choose a file", icon: "bi-folder2-open", wide: true,
        body: `<div class="input-group input-group-sm mb-2"><span class="input-group-text"><i class="bi bi-search"></i></span>
          <input class="form-control" placeholder="Find by name…" data-q></div>
          <div class="ox-pick" data-list><div class="text-muted small p-3">Loading…</div></div>
          ${o.upload !== false ? `<label class="ox-pick-up mt-2"><input type="file" ${o.multiple ? "multiple" : ""} ${o.accept ? `accept="${o.accept}"` : ""} hidden><i class="bi bi-upload"></i> Or upload from this device</label>` : ""}`,
        buttons: [{ label: "Cancel", value: false }, { label: o.ok || "Choose", value: true, cls: "btn-primary" }],
        onOpen(box) {
          const list = OX.$("[data-list]", box), q = OX.$("[data-q]", box);
          const load = async () => {
            try {
              const d = await OX.api(`/files/office/api/files/?kinds=${encodeURIComponent(o.kinds || "")}&q=${encodeURIComponent(q.value)}`);
              list.innerHTML = d.files.length ? d.files.map((f) => `<button type="button" class="ox-pick-i" data-id="${f.id}" data-name="${OX.esc(f.name)}" data-kind="${f.kind}">
                <i class="bi ${OX.icon(f.kind, f.name)}"></i><span>${OX.esc(f.name)}</span><small>${OX.size(f.size)}</small></button>`).join("")
                : `<div class="text-muted small p-3">Nothing here. Upload a file below, or put one in Files first.</div>`;
              OX.$$(".ox-pick-i", list).forEach((b) => (b.onclick = () => {
                const item = { id: b.dataset.id, name: b.dataset.name, kind: b.dataset.kind };
                if (!o.multiple) { OX.$$(".ox-pick-i.on", list).forEach((x) => x.classList.remove("on")); chosen = []; }
                if (b.classList.toggle("on")) chosen.push(item); else chosen = chosen.filter((x) => x.id !== item.id);
              }));
              OX.$$(".ox-pick-i", list).forEach((b) => (b.ondblclick = () => { chosen = [{ id: b.dataset.id, name: b.dataset.name, kind: b.dataset.kind }]; OX.$(".ox-dlg-f .btn-primary", box).click(); }));
            } catch (e) { list.innerHTML = `<div class="text-danger small p-3">${OX.esc(e.message)}</div>`; }
          };
          let tm; q.oninput = () => { clearTimeout(tm); tm = setTimeout(load, 220); };
          load();
          const up = OX.$("input[type=file]", box);
          if (up) up.onchange = async () => {
            const made = [];
            for (const file of up.files) {
              try { made.push(await OX.upload(file, o.folder)); } catch (e) { OX.fail(e); }
            }
            chosen = made; OX.$(".ox-dlg-f .btn-primary", box).click();
          };
        },
      }).then((r) => done(r && r.value ? chosen : []));
    });
  };
  // upload a file into Files (the person's own files, or a folder) → {id, name, kind}
  OX.upload = async function (file, folder) {
    const fd = new FormData();
    fd.append("file", file, file.name);
    if (folder) fd.append("folder", folder);
    const d = await OX.api("/files/office/api/upload/", fd);
    return { id: d.file.id, name: d.file.name, kind: d.file.kind, size: d.file.size };
  };
  OX.icon = (kind, name) => {
    const e = String(name || "").split(".").pop().toLowerCase();
    if (e === "ehdoc") return "bi-file-earmark-richtext text-primary";
    if (e === "ehsheet") return "bi-file-earmark-spreadsheet text-success";
    if (e === "ehdesign") return "bi-palette2 text-danger";
    if (e === "ehslides") return "bi-file-earmark-slides text-warning";
    return { pdf: "bi-file-earmark-pdf text-danger", image: "bi-file-earmark-image", doc: "bi-file-earmark-word text-primary",
      sheet: "bi-file-earmark-excel text-success", slides: "bi-file-earmark-ppt text-warning", video: "bi-file-earmark-play",
      audio: "bi-file-earmark-music", archive: "bi-file-earmark-zip", code: "bi-file-earmark-code" }[kind] || "bi-file-earmark";
  };
  OX.size = (b) => { b = +b || 0; const u = ["B", "KB", "MB", "GB"]; let i = 0; while (b >= 1024 && i < 3) { b /= 1024; i++; } return (i ? b.toFixed(1) : b) + " " + u[i]; };
  OX.ago = (iso) => {
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now"; if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago"; return new Date(iso).toLocaleDateString();
  };

  /* autosave: OX.saver({save: async () => {...}, status: el, delay}) → {dirty(), now(), busy} */
  const savers = []; OX.pending = () => savers.some((s) => s.pending);      // something is not saved yet (the desktop app asks)
  OX.flush = () => savers.forEach((s) => s.flush());
  OX.saver = function (o) {
    let tm = null, dirty = false, busy = false, again = false, retry = 2000;
    const st = (txt, cls) => { if (o.status) { o.status.textContent = txt; o.status.className = "ox-save " + (cls || ""); } };
    const run = async () => {
      if (busy) { again = true; return; }
      if (!dirty) return;
      busy = true; dirty = false; st("Saving…", "busy");
      try { await o.save(); st("Saved", "ok"); retry = 2000; }
      catch (e) {
        dirty = true;
        if (e.status === 409) { st("Someone else saved", "bad"); if (o.conflict) o.conflict(e); busy = false; return; }
        if (e.status === 403) { st("View only", "bad"); OX.fail(e); busy = false; dirty = false; return; }
        st(e.offline ? "Offline — will retry" : "Not saved — retrying", "bad");
        setTimeout(run, retry); retry = Math.min(30000, retry * 2);
      }
      busy = false;
      if (again) { again = false; run(); }
    };
    window.addEventListener("beforeunload", (e) => { if (dirty || busy) { e.preventDefault(); e.returnValue = ""; } });
    const me = {
      dirty() { dirty = true; st("Edited", ""); clearTimeout(tm); tm = setTimeout(run, o.delay || 1200); },
      now() { clearTimeout(tm); dirty = true; return run(); },
      flush() { if (dirty && !busy) { clearTimeout(tm); run(); } },
      get pending() { return dirty || busy; },
    };
    savers.push(me); return me;
  };

  /* menu: OX.menu(anchorEl, [{label, icon, kbd, on(), sep, checked, disabled}]) */
  OX.menu = function (anchor, items, opt) {
    OX.closeMenus();
    // pressing the button of an open menu closes it (the press itself has closed it a moment ago)
    if (anchor.nodeType && OX._shut && OX._shut.anchor === anchor && performance.now() - OX._shut.at < 400) { OX._shut = null; return document.createElement("div"); }
    OX._anchor = anchor;
    const m = document.createElement("div");
    m.className = "ox-menu";
    items.forEach((it) => {
      if (it.sep) { m.insertAdjacentHTML("beforeend", "<hr>"); return; }
      if (it.head) { m.insertAdjacentHTML("beforeend", `<div class="ox-menu-h">${OX.esc(it.head)}</div>`); return; }
      const b = document.createElement("button");
      b.type = "button"; b.disabled = !!it.disabled;
      b.innerHTML = `<i class="bi ${it.checked ? "bi-check2" : it.icon || ""}"></i><span>${it.html || OX.esc(it.label)}</span>${it.kbd ? `<kbd>${it.kbd}</kbd>` : ""}`;
      b.onclick = (e) => { e.stopPropagation(); OX.closeMenus(); it.on && it.on(); };
      m.appendChild(b);
    });
    document.body.appendChild(m);
    const r = (anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : { left: anchor.x, bottom: anchor.y, top: anchor.y });
    const mr = m.getBoundingClientRect();
    let x = (opt && opt.right) ? r.right - mr.width : r.left, y = r.bottom + 4;
    if (x + mr.width > innerWidth - 6) x = innerWidth - mr.width - 6;
    if (y + mr.height > innerHeight - 6) y = Math.max(6, (r.top || y) - mr.height - 4);
    m.style.left = Math.max(6, x) + "px"; m.style.top = y + "px";
    setTimeout(() => { if (m.isConnected) OX._WAYS.forEach(([t, w]) => w.addEventListener(t, OX._outside, true)); }, 0);
    return m;
  };
  /* A menu goes away as soon as something happens outside of it: a press anywhere (pointerdown, not mousedown: the grid of
     Sheets and the slides hold mousedown back), another right-click, Escape, scrolling, or leaving the window. */
  OX._WAYS = [["pointerdown", document], ["mousedown", document], ["contextmenu", document], ["wheel", document], ["keydown", document], ["resize", window], ["blur", window]];
  OX._outside = (e) => {
    if (e.type === "keydown") { if (e.key !== "Escape") return; e.stopPropagation(); e.preventDefault(); return OX.closeMenus(); }
    if (e.type === "blur" && e.target !== window) return;
    if (e.target && e.target.closest && e.target.closest(".ox-menu")) return;
    const a = OX._anchor;
    if (/down$/.test(e.type) && a && a.nodeType && e.target && a.contains(e.target)) OX._shut = { anchor: a, at: performance.now() };
    OX.closeMenus();
  };
  OX.closeMenus = () => { OX.$$(".ox-menu").forEach((m) => m.remove()); OX._WAYS.forEach(([t, w]) => w.removeEventListener(t, OX._outside, true)); };

  // download a URL (a GET export) without leaving the page
  OX.download = (url) => { const a = document.createElement("a"); a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove(); };
  OX.post = (url, body) => OX.api(url, body || {});

  // ask for a picture: from this device (uploaded to "Pictures in documents") or from Files → url
  OX.picture = async function () {
    const r = await OX.dialog({ title: "Insert a picture", icon: "bi-image",
      body: `<label class="ox-drop"><input type="file" accept="image/*" hidden><i class="bi bi-cloud-arrow-up fs-3"></i><div>Choose a picture on this device</div><small class="text-muted">PNG, JPEG, GIF or WebP · up to 15 MB</small></label>
        <div class="text-center my-2 small text-muted">or</div><button type="button" class="btn btn-light btn-sm w-100" data-files><i class="bi bi-folder2-open"></i> Pick one from Files</button>
        <div class="text-center my-2 small text-muted">or</div><input class="form-control form-control-sm" name="url" placeholder="Paste a picture address (https://…)">`,
      buttons: [{ label: "Cancel", value: false }, { label: "Insert", value: "url", cls: "btn-primary" }],
      onOpen(box) {
        OX.$("input[type=file]", box).onchange = async (e) => {
          const f = e.target.files[0]; if (!f) return;
          try { box._url = await OX.uploadPicture(f); OX.$(".ox-dlg-f .btn-primary", box).click(); } catch (er) { OX.fail(er); }
        };
        OX.$("[data-files]", box).onclick = async () => {
          const got = await OX.pick({ kinds: "image", title: "Choose a picture", upload: false });
          if (got[0]) { box._url = `/api/v1/files/files/${got[0].id}/content?inline=1`; OX.$("[name=url]", box).value = box._url; }
        };
        OX._lastBox = box;
      } });
    if (!r || !r.value) return null;
    const box = OX._lastBox;
    return (box && box._url) || (/^https?:\/\//.test(r.form.url) ? r.form.url : null);
  };
  OX.uploadPicture = async function (file) {
    if (OX.guest()) return new Promise((ok, no) => {          // a visitor's picture travels inside the document
      const im = new Image(), u = URL.createObjectURL(file);
      im.onload = () => { const k = Math.min(1, 1400 / Math.max(im.width, im.height)), c = document.createElement("canvas"); c.width = Math.round(im.width * k); c.height = Math.round(im.height * k); c.getContext("2d").drawImage(im, 0, 0, c.width, c.height); URL.revokeObjectURL(u); ok(c.toDataURL(/png|gif|webp/.test(file.type) ? "image/png" : "image/jpeg", 0.88)); };
      im.onerror = () => no(new Error("This picture cannot be opened.")); im.src = u;
    });
    const fd = new FormData(); fd.append("image", file, file.name || "picture.png");
    const d = await OX.api("/files/office/api/image/", fd);
    return d.url;
  };

  // little floating tip next to an element
  OX.hint = function (target, html, ms) {
    const t = document.createElement("div");
    t.className = "ox-hint"; t.innerHTML = html;
    document.body.appendChild(t);
    const r = target.getBoundingClientRect();
    t.style.left = Math.min(innerWidth - t.offsetWidth - 8, r.left) + "px";
    t.style.top = (r.bottom + 6) + "px";
    setTimeout(() => t.remove(), ms || 4000);
  };

  // keyboard shortcuts: OX.keys({"ctrl+s": fn, …}) — ignored while typing in an input unless "!" prefix
  OX.keys = function (map) {
    document.addEventListener("keydown", (e) => {
      const k = (e.ctrlKey || e.metaKey ? "ctrl+" : "") + (e.shiftKey ? "shift+" : "") + (e.altKey ? "alt+" : "") + e.key.toLowerCase();
      const fn = map[k] || map["!" + k];
      if (!fn) return;
      const typing = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.target.isContentEditable;
      if (typing && !map["!" + k] && !(e.ctrlKey || e.metaKey)) return;
      if (fn(e) !== false) e.preventDefault();
    });
  };

  // the export menu of an editor: download, or keep the copy next to the original
  OX.exportMenu = function (anchor, fid, formats, getContent) {
    const names = { pdf: ["PDF", "bi-file-earmark-pdf"], docx: ["Word (.docx)", "bi-file-earmark-word"], md: ["Markdown", "bi-markdown"],
      html: ["Web page", "bi-filetype-html"], txt: ["Plain text", "bi-file-text"], xlsx: ["Excel (.xlsx)", "bi-file-earmark-excel"],
      csv: ["CSV (this sheet)", "bi-filetype-csv"], pptx: ["PowerPoint (.pptx)", "bi-file-earmark-ppt"] };
    const items = [{ head: "Download" }];
    formats.forEach((f) => items.push({ label: names[f][0], icon: names[f][1], on: () => OX.exportNow(fid, f, getContent, false) }));
    items.push({ sep: 1 }, { head: "Keep a copy in Files" });
    formats.filter((f) => ["pdf", "docx", "xlsx", "pptx"].includes(f)).forEach((f) => items.push({ label: names[f][0] + " next to this file", icon: "bi-folder-plus", on: () => OX.exportNow(fid, f, getContent, true) }));
    OX.menu(anchor, items);
  };
  OX.exportNow = async function (fid, fmt, getContent, keep) {
    if (OX.guest()) return OX.toast("Your changes are saved. To download the file, go back to the page of the link.");
    const t = OX.toast(`<span class="spinner-border spinner-border-sm"></span> Making the ${fmt.toUpperCase()}…`, "", 60000);
    try {
      const content = getContent ? getContent() : undefined;
      const extra = getContent && getContent.sheet != null ? `?sheet=${getContent.sheet()}` : "";
      const r = await fetch(`/files/office/api/${fid}/export/${fmt}/${extra}${keep ? (extra ? "&" : "?") + "save=1" : ""}`, {
        method: "POST", headers: { "X-CSRFToken": OX.csrf(), "Content-Type": "application/json" }, body: JSON.stringify({ content }) });
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.error || "The export did not work."); }
      if (keep) {
        const d = await r.json();
        OX.toast(`Saved <b>${OX.esc(d.file.name)}</b> next to this file. <a href="/files/f/${d.folder}/">Open the folder</a>`, "ok", 6000);
      } else {
        const blob = await r.blob();
        const cd = r.headers.get("Content-Disposition") || "";
        const m = cd.match(/filename\*=UTF-8''([^;]+)/) || cd.match(/filename="([^"]+)"/);
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob); a.download = m ? decodeURIComponent(m[1]) : "export." + fmt;
        document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      }
    } catch (e) { OX.fail(e); }
    t.remove();
  };

  // the version-conflict dialog every editor shows
  OX.conflict = async function (e, reload, copy) {
    const r = await OX.dialog({ title: "Someone else changed this file", icon: "bi-people",
      body: `<p>${OX.esc(e.message)}</p><p class="small text-muted mb-0">Reload to see their changes (yours are lost), or keep your version as a copy.</p>`,
      buttons: [{ label: "Keep mine as a copy", value: "copy" }, { label: "Reload", value: "reload", cls: "btn-primary" }] });
    if (r && r.value === "reload") reload(); else if (r && r.value === "copy") copy();
  };
})();
