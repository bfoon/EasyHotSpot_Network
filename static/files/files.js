/* EasyHotSpot Files — explorer, resumable uploads, viewer, sharing. No dependencies beyond Bootstrap and ehs.js. */
(function () {
  "use strict";
  const EHF = (window.EHF = window.EHF || {});
  const API = "/api/v1/files/";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  EHF.$ = $; EHF.$$ = $$; EHF.esc = esc;

  // ------------------------------------------------------------------ basics
  EHF.csrf = () => (window.EHS && EHS.csrf && EHS.csrf()) || (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
  EHF.req = async function (method, path, body, raw) {
    const opt = { method, headers: { "X-CSRFToken": EHF.csrf(), Accept: "application/json" }, credentials: "same-origin" };
    if (body !== undefined && !raw) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    if (raw) { opt.body = body; opt.headers["Content-Type"] = "application/octet-stream"; }
    let r;
    try { r = await fetch(path.startsWith("/") ? path : API + path, opt); }
    catch (e) { throw new Error("The box cannot be reached. Check the connection."); }
    let j = {};
    try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) { const err = new Error(j.error || `The box answered ${r.status}.`); err.status = r.status; throw err; }
    if (method !== "GET") (EHF._edits || []).forEach((el) => (el.__edited = false));   // saved: live updates may resume
    return j;
  };
  EHF.get = (p) => EHF.req("GET", p);
  /* live pages: `paint` morphs in place on every redraw and fn() runs within seconds of a change on the file
     server, never while someone is typing, has a dialog open, or (opt.edits) has changed a form in the page */
  EHF.live = (root, fn, opt) => {
    opt = Object.assign({ id: "files-page", every: 30, gap: 3, topics: "files" }, opt);
    if (!(window.EHS && EHS.live && EHS.live.watch)) return null;
    EHS.paintable(opt.paint || root);
    if (opt.edits && !root.__editWatch) {
      root.__editWatch = true; (EHF._edits = EHF._edits || []).push(root);
      root.addEventListener("input", () => (root.__edited = true));
    }
    const busy = () => {
      const a = document.activeElement;
      return !!document.querySelector(".modal.show") || !!root.__edited || !!(opt.skip && opt.skip()) ||
        !!(a && root.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.type !== "checkbox");
    };
    return EHS.live.watch(opt.topics, fn, Object.assign({}, opt, { skip: busy }));
  };
  EHF.post = (p, b) => EHF.req("POST", p, b || {});

  EHF.size = function (b) {
    b = +b || 0; if (b < 1024) return b + " B";
    const u = ["KB", "MB", "GB", "TB", "PB"]; let i = -1;
    do { b /= 1024; i++; } while (b >= 1024 && i < u.length - 1);
    return (b >= 100 ? b.toFixed(0) : b >= 10 ? b.toFixed(1) : b.toFixed(2)) + " " + u[i];
  };
  EHF.ago = function (iso) {
    if (!iso) return ""; const d = new Date(iso), s = (Date.now() - d) / 1000;
    if (s < 50) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400 && new Date().getDate() === d.getDate()) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (s < 6 * 86400) return d.toLocaleDateString([], { weekday: "short" }) + " " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return d.toLocaleDateString([], { day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
  };
  EHF.dur = (s) => { s = Math.round(+s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
  const ICON = { image: "bi-file-earmark-image", video: "bi-file-earmark-play", audio: "bi-file-earmark-music", pdf: "bi-file-earmark-pdf",
    doc: "bi-file-earmark-word", sheet: "bi-file-earmark-spreadsheet", slides: "bi-file-earmark-slides", archive: "bi-file-earmark-zip",
    code: "bi-file-earmark-code", other: "bi-file-earmark" };
  EHF.icon = (k) => ICON[k] || ICON.other;
  const AV = ["#0b7a4b", "#0c4da2", "#c98900", "#7b4bb7", "#1a9aa0", "#b4532a"];
  EHF.avatar = function (name, size) {
    const n = String(name || "?"); let h = 0; for (const c of n) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    const ini = n.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
    return `<span class="fx-av" style="background:${AV[h % AV.length]}${size ? `;width:${size}px;height:${size}px;flex-basis:${size}px` : ""}">${esc(ini)}</span>`;
  };
  EHF.toast = function (msg, kind) {
    let box = $("#fxToasts");
    if (!box) { box = document.createElement("div"); box.id = "fxToasts"; box.className = "toast-container position-fixed bottom-0 start-50 translate-middle-x p-3"; box.style.zIndex = 3000; document.body.appendChild(box); }
    const t = document.createElement("div");
    t.className = `toast align-items-center text-bg-${kind === "error" ? "danger" : "dark"} border-0 show`;
    t.innerHTML = `<div class="d-flex"><div class="toast-body">${esc(msg)}</div><button class="btn-close btn-close-white me-2 m-auto"></button></div>`;
    t.querySelector("button").onclick = () => t.remove();
    box.appendChild(t); setTimeout(() => t.remove(), kind === "error" ? 7000 : 3500);
  };
  EHF.fail = (e) => EHF.toast(e.message || String(e), "error");

  // ------------------------------------------------------------------ dialogs
  EHF.modal = function ({ title, body, ok = "OK", cancel = "Cancel", danger, wide, onOk, onShow }) {
    const el = document.createElement("div");
    el.className = "modal fade"; el.tabIndex = -1;
    el.innerHTML = `<div class="modal-dialog modal-dialog-centered ${wide ? "modal-lg" : ""}"><div class="modal-content" style="border-radius:18px">
      <div class="modal-header"><h5 class="modal-title">${title}</h5><button class="btn-close" data-bs-dismiss="modal"></button></div>
      <div class="modal-body">${body}</div>
      <div class="modal-footer">${cancel ? `<button class="btn btn-light" data-bs-dismiss="modal">${cancel}</button>` : ""}
      ${ok ? `<button class="btn ${danger ? "btn-danger" : "btn-primary"}" data-ok>${ok}</button>` : ""}</div></div></div>`;
    document.body.appendChild(el);
    const m = new bootstrap.Modal(el);
    el.addEventListener("hidden.bs.modal", () => el.remove());
    const okb = el.querySelector("[data-ok]");
    const go = async () => {
      if (!onOk) return m.hide();
      okb.disabled = true;
      try { if ((await onOk(el)) !== false) m.hide(); } catch (e) { EHF.fail(e); } finally { okb.disabled = false; }
    };
    if (okb) okb.onclick = go;
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName === "INPUT" && okb) { e.preventDefault(); go(); } });
    el.addEventListener("shown.bs.modal", () => { const i = el.querySelector("input:not([type=checkbox]):not([type=radio]),textarea"); if (i) { i.focus(); i.select && i.select(); } onShow && onShow(el); });
    m.show();
    return { el, close: () => m.hide() };
  };
  EHF.ask = (title, label, value, ok) => new Promise((res) => {
    let done = false;
    const d = EHF.modal({ title, ok: ok || "Save", body: `<label class="form-label small text-muted">${label}</label><input class="form-control" value="${esc(value || "")}">`,
      onOk: (el) => { done = true; res(el.querySelector("input").value.trim()); } });
    d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(null); });
  });
  EHF.confirm = (title, text, ok, danger) => new Promise((res) => {
    let done = false;
    const d = EHF.modal({ title, body: `<p class="mb-0">${text}</p>`, ok: ok || "Yes", danger, onOk: () => { done = true; res(true); } });
    d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(false); });
  });

  EHF.pickFolder = (title, ok) => new Promise((res) => {
    let chosen = null, done = false;
    const d = EHF.modal({ title, ok: ok || "Move here", body: `<div class="fx-pick" id="pk"></div><div class="small text-muted mt-2">Click a folder to choose it, the arrow to look inside.</div>`,
      onOk: () => { if (!chosen) { EHF.toast("Choose a folder", "error"); return false; } done = true; res(chosen); } });
    d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(null); });
    const box = d.el.querySelector("#pk");
    const load = async (parent, into, depth) => {
      const r = await EHF.get("tree" + (parent ? "?parent=" + parent : ""));
      r.folders.filter((f) => f.level !== "view").forEach((f) => {
        const it = document.createElement("div");
        it.innerHTML = `<div class="it" style="padding-left:${0.7 + depth * 1.1}rem"><i class="bi ${f.has ? "bi-chevron-right" : ""}" style="width:1rem" data-x></i>
          <i class="bi ${f.icon || "bi-folder-fill"} k-folder" ${f.color ? `style="color:${esc(f.color)}"` : ""}></i> ${esc(f.name)}</div><div></div>`;
        const row = it.firstChild, kids = it.lastChild;
        row.onclick = (e) => {
          if (e.target.dataset.x !== undefined && f.has) {
            if (kids.childElementCount) { kids.innerHTML = ""; e.target.className = "bi bi-chevron-right"; }
            else { e.target.className = "bi bi-chevron-down"; load(f.id, kids, depth + 1); }
            return;
          }
          $$(".it.on", box).forEach((x) => x.classList.remove("on")); row.classList.add("on"); chosen = f.id;
        };
        into.appendChild(it);
      });
    };
    load(null, box, 0).catch(EHF.fail);
  });

  EHF.pickPeople = ({ title, multi, ok, exclude } = {}) => new Promise((res) => {
    const picked = new Map(); let done = false;
    const d = EHF.modal({ title: title || "Choose people", ok: ok || "Choose",
      body: `<input class="form-control mb-2" placeholder="Search people…"><div class="fx-pick" id="pp"></div>`,
      onOk: () => { if (!picked.size) { EHF.toast("Choose someone", "error"); return false; } done = true; res([...picked.values()]); } });
    d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(null); });
    const box = d.el.querySelector("#pp"), inp = d.el.querySelector("input");
    const draw = async () => {
      const r = await EHF.get("people?q=" + encodeURIComponent(inp.value));
      const ppl = r.people.filter((p) => !(exclude || []).includes(p.id));
      box.innerHTML = ppl.length ? "" : `<div class="p-3 text-muted small">Nobody found. An administrator adds people in People &amp; teams.</div>`;
      ppl.forEach((p) => {
        const it = document.createElement("div"); it.className = "it" + (picked.has(p.id) ? " on" : "");
        it.innerHTML = `${EHF.avatar(p.name, 28)}<div><div>${esc(p.name)}</div><small class="text-muted">${esc(p.title || p.username)}</small></div>`;
        it.onclick = () => {
          if (!multi) { picked.clear(); $$(".it.on", box).forEach((x) => x.classList.remove("on")); }
          if (picked.has(p.id)) { picked.delete(p.id); it.classList.remove("on"); } else { picked.set(p.id, p); it.classList.add("on"); }
        };
        box.appendChild(it);
      });
    };
    let t; inp.oninput = () => { clearTimeout(t); t = setTimeout(draw, 200); };
    draw().catch(EHF.fail);
  });

  // ------------------------------------------------------------------ resumable uploads
  const SPEED = { bytes: 0, t0: 0 };
  class Uploader {
    constructor() { this.q = []; this.active = 0; this.max = 3; this.tray = null; this.done = 0; }
    add(file, opts) {
      const it = { file, opts: opts || {}, sent: 0, state: "waiting", id: null, row: null };
      return new Promise((resolve, reject) => { it.resolve = resolve; it.reject = reject; this.q.push(it); this._ui(it); this._pump(); });
    }
    _pump() {
      while (this.active < this.max) {
        const it = this.q.find((x) => x.state === "waiting"); if (!it) break;
        this.active++; it.state = "running";
        this._run(it).then((f) => { it.state = "done"; this.done++; it.resolve(f); }, (e) => { it.state = "error"; it.err = e.message; it.reject(e); })
          .finally(() => { this.active--; this._draw(it); this._head(); this._pump(); });
      }
      this._head();
    }
    async _run(it) {
      const o = it.opts, f = it.file;
      const body = { name: o.name || f.name, size: f.size, mime: f.type, folder: o.folder, replace: o.replace,
        mtime: f.lastModified ? Math.round(f.lastModified / 1000) : undefined };
      const start = await EHF.post("uploads", body);
      if (start.file) return start.file;
      it.id = start.upload.id; const chunk = start.upload.chunk || 8 * 1048576;
      let off = 0, tries = 0;
      if (!SPEED.t0) SPEED.t0 = Date.now();
      while (off < f.size) {
        if (it.cancel) { await EHF.req("DELETE", "uploads/" + it.id).catch(() => {}); throw new Error("Cancelled"); }
        const blob = f.slice(off, Math.min(off + chunk, f.size));
        try {
          const r = await EHF.req("PUT", `uploads/${it.id}?offset=${off}`, blob, true);
          SPEED.bytes += r.received - off; off = r.received; it.sent = off; tries = 0; this._draw(it);
        } catch (e) {
          if (++tries > 6 || (e.status && e.status < 500 && e.status !== 400 && e.status !== 408)) throw e;
          it.note = `connection lost — retrying (${tries})`; this._draw(it);
          await new Promise((r) => setTimeout(r, Math.min(30000, 1000 * 2 ** tries)));
          try { off = (await EHF.get("uploads/" + it.id)).upload.received; } catch (e2) { /* still offline */ }
          it.note = "";
        }
      }
      it.note = "checking…"; this._draw(it);
      let fin = await EHF.post(`uploads/${it.id}/finish`);
      while (fin.upload && fin.upload.state === "processing") {
        await new Promise((r) => setTimeout(r, 2000));
        fin = await EHF.get("uploads/" + it.id);
        if (fin.upload.state === "failed") throw new Error(fin.upload.error || "failed");
        fin = { upload: fin.upload, file: fin.upload.file };
      }
      return fin.file || fin.upload.file;
    }
    _ui(it) {
      if (!this.tray) {
        this.tray = document.createElement("div"); this.tray.className = "fx-tray";
        this.tray.innerHTML = `<div class="hd"><i class="bi bi-cloud-arrow-up"></i><span data-h>Uploading</span><span class="ms-auto small" data-sp></span>
          <button title="Hide" data-x><i class="bi bi-x-lg"></i></button></div><div class="bd"></div>`;
        this.tray.querySelector("[data-x]").onclick = () => { this.tray.classList.remove("on"); this.q = this.q.filter((x) => x.state === "running" || x.state === "waiting"); this.tray.querySelector(".bd").innerHTML = ""; this.q.forEach((x) => { x.row = null; this._ui(x); }); };
        document.body.appendChild(this.tray);
      }
      this.tray.classList.add("on");
      it.row = document.createElement("div"); it.row.className = "fx-up";
      it.row.innerHTML = `<div class="r1"><i class="bi ${EHF.icon(EHF.kindOf(it.file.name))}"></i><span class="nm">${esc(it.opts.name || it.file.name)}</span>
        <button class="btn btn-sm btn-link p-0 text-muted" title="Cancel"><i class="bi bi-x-circle"></i></button></div><div class="bar"><span></span></div><div class="st"></div>`;
      it.row.querySelector("button").onclick = () => { it.cancel = true; if (it.state === "waiting") { it.state = "error"; it.err = "Cancelled"; it.reject(new Error("Cancelled")); this._draw(it); } };
      this.tray.querySelector(".bd").prepend(it.row);
      this._draw(it);
    }
    _draw(it) {
      if (!it.row) return;
      const pct = it.file.size ? Math.round(it.sent * 100 / it.file.size) : 100;
      it.row.querySelector(".bar span").style.width = (it.state === "done" ? 100 : pct) + "%";
      it.row.classList.toggle("err", it.state === "error");
      it.row.querySelector(".st").textContent = it.state === "done" ? `Done · ${EHF.size(it.file.size)}` :
        it.state === "error" ? it.err : it.state === "waiting" ? "Waiting…" : it.note || `${EHF.size(it.sent)} of ${EHF.size(it.file.size)} · ${pct}%`;
      if (it.state !== "running") it.row.querySelector("button").style.display = "none";
    }
    _head() {
      if (!this.tray) return;
      const left = this.q.filter((x) => x.state === "running" || x.state === "waiting").length;
      this.tray.querySelector("[data-h]").textContent = left ? `Uploading ${left} file${left > 1 ? "s" : ""}` : "Uploads finished";
      const secs = (Date.now() - SPEED.t0) / 1000;
      this.tray.querySelector("[data-sp]").textContent = left && secs > 2 ? `${EHF.size(SPEED.bytes / secs)}/s` : "";
      if (!left) { SPEED.bytes = 0; SPEED.t0 = 0; }
    }
  }
  EHF.uploader = new Uploader();
  const KINDS = { image: "jpg jpeg png gif webp bmp tif tiff heic heif avif svg", video: "mp4 m4v mov avi mkv webm 3gp", audio: "mp3 m4a aac wav ogg opus flac",
    pdf: "pdf", doc: "doc docx odt rtf md", sheet: "xls xlsx ods csv", slides: "ppt pptx odp", archive: "zip rar 7z tar gz apk iso", code: "txt log json xml yml yaml py js html css sh" };
  EHF.kindOf = (n) => { const e = String(n).split(".").pop().toLowerCase(); for (const k in KINDS) if (KINDS[k].split(" ").includes(e)) return k; return "other"; };

  EHF.uploadInto = async function (folderId, list, after) {
    const made = {};
    const folderFor = async (path) => {
      if (!path) return folderId;
      if (made[path]) return made[path];
      const parts = path.replace(/\/$/, "").split("/"); let parent = folderId, acc = "";
      for (const p of parts) {
        acc += p + "/";
        if (!made[acc]) made[acc] = (await EHF.post("folders", { parent, name: p })).folder.id;
        parent = made[acc];
      }
      return parent;
    };
    const jobs = [];
    for (const x of list) {
      const f = x.file || x, path = x.path || "";
      const fid = await folderFor(path);
      jobs.push(EHF.uploader.add(f, { folder: fid }).catch(() => null));
    }
    const res = await Promise.all(jobs);
    after && after(res.filter(Boolean));
    return res;
  };

  // ------------------------------------------------------------------ viewer
  // EasyOffice (part of the file server): which files open in an editor, which can be edited or made into PDFs
  EHF.office = {
    kind: (name) => ({ ehdoc: "doc", ehsheet: "sheet", ehslides: "slides" })[String(name || "").split(".").pop().toLowerCase()] || "",
    of: (f) => (f.knock && f.knock.sheet ? "sheet" : EHF.office.kind(f.name)),      // a linked Excel file opens in Sheets as itself
    editable: (name) => /\.(docx|odt|rtf|md|txt|html?|xlsx|ods|csv|tsv|pptx|odp)$/i.test(name || ""),
    pdfable: (name, kind) => kind === "image" || /\.(docx|odt|rtf|md|txt|html?|xlsx|ods|csv|tsv|pptx|odp|ehdoc|ehsheet|ehslides)$/i.test(name || ""),
    url: (f) => `/files/office/${EHF.office.of(f)}/${f.id}/`,
    app: (name) => ({ doc: "Docs", sheet: "Sheets", slides: "Slides" })[EHF.office.kind(name) || ({ docx: "doc", odt: "doc", rtf: "doc", md: "doc", txt: "doc", htm: "doc", html: "doc", xlsx: "sheet", ods: "sheet", csv: "sheet", tsv: "sheet", pptx: "slides", odp: "slides" })[String(name || "").split(".").pop().toLowerCase()]] || "Office",
    // a Word, Excel or PowerPoint file → an EasyOffice copy next to it, opened in its editor (the original stays)
    edit: async (f) => {
      EHF.toast(`Opening “${esc(f.name)}” in ${EHF.office.app(f.name)}…`);
      try {
        const r = await fetch("/files/office/api/import/", { method: "POST", credentials: "same-origin", body: JSON.stringify({ file: f.id }),
          headers: { "X-CSRFToken": EHF.csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || !d.ok) throw new Error(d.error || "This file could not be opened in EasyOffice.");
        location.href = d.url;
      } catch (e) { EHF.fail(e); }
    },
    // the buttons a file gets (in the viewer and in its details)
    buttons: (f, cls, noEdit) => {
      const k = EHF.office.of(f), out = [];
      if (k && !noEdit) out.push(`<a class="${cls}" href="${EHF.office.url(f)}"><i class="bi bi-${f.knock && f.knock.locked ? "table" : "pencil-square"}"></i> ${f.knock && f.knock.locked ? "Open" : "Edit"} in ${EHF.office.app(f.name)}</a>`);
      else if (EHF.office.editable(f.name) && !(k && noEdit)) out.push(`<button class="${cls}" data-ox-edit><i class="bi bi-pencil-square"></i> Edit in ${EHF.office.app(f.name)}</button>`);
      if (f.kind === "pdf") out.push(`<a class="${cls}" href="/files/pdf/?file=${f.id}"><i class="bi bi-file-earmark-pdf"></i> PDF tools</a>`);
      else if (EHF.office.pdfable(f.name, f.kind)) out.push(`<a class="${cls}" href="/files/pdf/?tool=topdf&file=${f.id}"><i class="bi bi-file-earmark-pdf"></i> Make a PDF</a>`);
      if (noEdit && !f.knock && /\.(xlsx|csv|pptx|ehslides)$/i.test(f.name)) out.push(`<a class="${cls}" href="/files/knock/?send=${f.id}"><i class="bi bi-link-45deg"></i> ${/\.(xlsx|csv)$/i.test(f.name) ? "To Kura" : "To Hanns"}</a>`);
      return out.join("");
    },
    wire: (root, f, before) => { const b = root.querySelector("[data-ox-edit]"); if (b) b.onclick = () => { if (before) before(); EHF.office.edit(f); }; },
  };

  EHF.viewer = function (list, index, opts) {
    opts = opts || {};
    const base = opts.base || ((f) => API + "files/" + f.id);
    let i = index, original = false, reader = null;
    let v = $("#fxViewer");
    if (!v) { v = document.createElement("div"); v.id = "fxViewer"; v.className = "fx-viewer"; document.body.appendChild(v); }
    const easy = !opts.base && window.EASY;                  // Easy beside the file (not for visitors of a link)
    const stop = () => { if (reader) { reader.destroy(); reader = null; } };
    const close = () => { stop(); if (easy && EASY.shown()) EASY.close(true); v.classList.remove("on"); v.innerHTML = ""; document.removeEventListener("keydown", key); };
    const key = (e) => {
      if (e.key === "Escape") return close();
      if (/INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName || "")) return;   // the PDF's page box
      if (e.key === "ArrowLeft") go(-1); else if (e.key === "ArrowRight") go(1);
    };
    const go = (d) => { const n = i + d; if (n >= 0 && n < list.length) { i = n; original = false; draw(); } };
    async function draw() {
      stop();
      const f = list[i], url = base(f), ver = f.version > 1 ? "&v=" + f.version : "";
      v.innerHTML = `<div class="top"><button class="btn btn-sm" data-c><i class="bi bi-arrow-left"></i></button>
        <span class="nm">${esc(f.name)} <small class="text-white-50 ms-2">${EHF.size(f.size)}${f.w ? ` · ${f.w}×${f.h}` : ""}</small></span>
        ${f.kind === "image" ? `<button class="btn btn-sm" data-o>${original ? "Showing original" : "View original"}</button>` : ""}
        ${opts.base ? "" : EHF.office.buttons(f, "btn btn-sm")}
        ${opts.noInfo ? "" : `<button class="btn btn-sm" data-i title="Details"><i class="bi bi-info-circle"></i></button>`}
        <a class="btn btn-sm" href="${url}/content" download><i class="bi bi-download"></i> Download</a></div>
        <div class="stage"></div>${list.length > 1 ? `<button class="nav l" data-l>‹</button><button class="nav r" data-r>›</button>` : ""}
        <div class="cap">${i + 1} of ${list.length}${f.taken ? " · taken " + new Date(f.taken).toLocaleString() : ""}${f.owner ? " · " + esc(f.owner) : ""}</div>`;
      const st = v.querySelector(".stage");
      const dl = url + "/content", inl = url + "/content?inline=1" + ver, EHP = window.EHP;
      const guard = (m) => { if (EHP) EHP.guard(m, st, { name: f.name, download: dl, icon: EHF.icon(f.kind) }); };
      if (f.kind === "image" && (f.thumb || original)) {
        const img = new Image();
        img.src = original || !f.thumb ? inl : url + "/thumb?size=m" + ver;
        img.onerror = () => { if (!original) { original = true; img.src = inl; } else if (EHP) EHP.nothing(st, { name: f.name, download: dl, icon: "bi-file-earmark-image", why: "This photo's format can't be shown in the browser. Download it to open it." }); };
        st.appendChild(img);
        if (!original && f.thumb) { const q = document.createElement("div"); q.className = "q"; q.textContent = "Quick preview — the original is kept at full quality"; st.appendChild(q); }
      } else if (f.kind === "image") {
        const img = new Image(); img.src = inl; guard(img); st.appendChild(img);
      } else if (f.kind === "video" || f.kind === "audio") {
        const m = document.createElement(f.kind);
        m.controls = true; m.autoplay = true; m.playsInline = true; m.src = inl;
        if (f.thumb) m.poster = url + "/thumb?size=m";
        guard(m); st.appendChild(m);
      } else if (f.kind === "pdf" && EHP) {
        const host = document.createElement("div"); host.className = "ehp-fill"; st.appendChild(host);
        const seal = opts.noSeal ? null : fetch(`/files/sign/seal/${f.id}/`, { credentials: "same-origin" }).then((r) => (r.ok ? r.json() : {})).then((d) => d.seal);
        reader = EHP.pdf(host, inl, { dark: true, open: inl, seal,
          onFile: (fid) => EHF.get(`files/${fid}`).then((sf) => { close(); EHF.viewer([sf], 0); }).catch((e) => EHF.toast(e.message || "You can't open the signed copy", "error")) });
      } else if (EHP && EHP.canPeek(f.name, f.kind)) {
        const host = document.createElement("div"); host.className = "ehp-fill"; st.appendChild(host);
        EHP.peek(host, url + "/peek", { dark: true, name: f.name, download: dl, icon: EHF.icon(f.kind) });
      } else {
        st.innerHTML = `<div class="text-center"><i class="bi ${EHF.icon(f.kind)}" style="font-size:5rem"></i><div class="mt-2">${esc(f.name)}</div>
          <div class="text-white-50 small mb-3">No preview for this kind of file</div><a class="btn btn-light" href="${dl}"><i class="bi bi-download"></i> Download</a></div>`;
      }
      v.querySelector("[data-c]").onclick = close;
      if (f.knock && !opts.base && window.KNOCK) KNOCK.bar(v.querySelector(".top"), f, { dark: true, changed: async () => { try { list[i] = Object.assign({}, list[i], await EHF.get("files/" + f.id)); } catch (e) { return; } if (v.classList.contains("on")) draw(); } });
      const o = v.querySelector("[data-o]"); if (o) o.onclick = () => { original = true; draw(); };
      const inf = v.querySelector("[data-i]"); if (inf) inf.onclick = () => { close(); EHF.details && EHF.details(f.id); };
      if (!opts.base) EHF.office.wire(v, f, close);
      const l = v.querySelector("[data-l]"), r = v.querySelector("[data-r]");
      if (l) l.onclick = () => go(-1); if (r) r.onclick = () => go(1);
      if (!opts.noInfo) EHF.post(`files/${f.id}/action`, { action: "opened" }).catch(() => {});
      if (easy) {
        const host = beside(st), b = EASY.button(f, host, "btn btn-sm");
        v.querySelector(".top").insertBefore(b, v.querySelector(".top .nm").nextSibling);
        if (opts.easy || EASY.wanted() || EASY.shown()) { EASY.open(f, host, { ask: opts.ask }); opts.easy = opts.ask = null; }
      }
    }
    // what Easy may do with this preview: see what is marked, show a place, load the changed file
    function beside(st) {
      const colOf = (s) => s.split("").reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0);
      return {
        area: st, pad: (on) => v.classList.toggle("eb-pad", on),
        mark: () => {
          const m = EASY.marked(st), s = getSelection(), td = m && s.anchorNode.parentElement && s.anchorNode.parentElement.closest(".ehp-table.sheet td");
          if (td) { const tab = st.querySelector(".ehp-tabs .on"), n = td.cellIndex - 1; m.at = `${tab ? "'" + tab.textContent + "'!" : ""}${String.fromCharCode(65 + n % 26)}${td.parentElement.rowIndex}`; }
          return m;
        },
        jump: (ref, text) => {
          let m = /^page (\d+)/i.exec(ref);
          if (m && reader) { reader.goTo(+m[1]); return true; }
          m = /^(?:(?:'((?:[^']|'')+)'|([^!]+))!)?\$?([A-Z]{1,3})\$?(\d+)/.exec(ref);
          const table = st.querySelector(".ehp-table.sheet");
          if (m && table) {
            const name = (m[1] || m[2] || "").replace(/''/g, "'"), tab = [...st.querySelectorAll(".ehp-tabs button")].find((b) => b.textContent === name);
            if (tab) tab.click();
            const row = st.querySelector(".ehp-table.sheet").rows[+m[4]], cell = row && row.cells[colOf(m[3])];
            if (cell) { EASY.light(cell); return true; }
          }
          m = /^S(\d+)/.exec(ref);
          const s = m && st.querySelectorAll(".ehp-slide")[+m[1] - 1];
          if (s) { EASY.light(s); return true; }
          m = /^L(\d+)/.exec(ref);
          const pre = st.querySelector(".ehp-codebox");
          if (m && pre) { const g = pre.querySelector(".ehp-gutter"), h = g.scrollHeight / g.textContent.split("\n").length; let box = pre; while (box && box !== st && box.scrollHeight <= box.clientHeight + 2) box = box.parentElement; if (box) { box.scrollTo({ top: Math.max(0, (+m[1] - 1) * h - box.clientHeight / 3), behavior: "smooth" }); return true; } }
          return !!text && EASY.show(st, text);
        },
        changed: async () => { try { list[i] = Object.assign({}, list[i], await EHF.get("files/" + list[i].id)); } catch (e) { return; } original = list[i].kind === "image"; draw(); if (opts.onChange) opts.onChange(); },
        added: () => { if (opts.onChange) opts.onChange(); },
      };
    }
    document.addEventListener("keydown", key);
    v.classList.add("on"); draw();
  };

  // ------------------------------------------------------------------ share dialog
  EHF.share = async function (target) {
    const isFolder = target.type === "folder";
    const me = EHF.me || (EHF.me = await EHF.get("me"));
    const d = EHF.modal({ title: `<i class="bi bi-share"></i> Share “${esc(target.name)}”`, ok: null, cancel: "Done", wide: true, body: `
      <div class="row g-4"><div class="col-md-6">
        <h6 class="fw-bold">People</h6><p class="small text-muted">They see it in <b>Shared with me</b> and get it on their phone.</p>
        <div id="shPeople"></div><button class="btn btn-sm btn-outline-primary mt-2" id="shAdd"><i class="bi bi-person-plus"></i> Add people</button>
      </div><div class="col-md-6">
        <h6 class="fw-bold">Link</h6>${me.links ? `<p class="small text-muted">Anyone with the link can open it — no account needed.</p>
        <div id="shLinks"></div>
        <details class="mt-2"><summary class="small fw-semibold">New link…</summary><div class="border rounded-3 p-2 mt-2">
          <div class="row g-2"><div class="col-6"><label class="form-label small">Lasts</label><select class="form-select form-select-sm" id="shDays">
            <option value="1">1 day</option><option value="7" selected>7 days</option><option value="30">30 days</option><option value="0">Until I stop it</option></select></div>
          <div class="col-6"><label class="form-label small">Downloads at most</label><input class="form-control form-control-sm" id="shMax" type="number" min="1" placeholder="no limit"></div>
          <div class="col-12"><label class="form-label small">Password (optional)</label><input class="form-control form-control-sm" id="shPw" type="text" autocomplete="off"></div>
          ${isFolder ? `<div class="col-12"><label class="form-check small"><input class="form-check-input" type="checkbox" id="shUp"> Visitors may add files (file request)</label></div>` : ""}
          <div class="col-12"><button class="btn btn-sm btn-primary" id="shMake"><i class="bi bi-link-45deg"></i> Make the link</button></div></div></div></details>`
        : `<p class="small text-muted">Share links are turned off for you.</p>`}
      </div></div>` });
    const el = d.el;
    const ppl = async () => {
      const list = isFolder ? (await EHF.get(`folders/${target.id}/access`)).access : ((await EHF.get(`files/${target.id}`)).shared_with || []);
      el.querySelector("#shPeople").innerHTML = list.length ? list.map((a) => `<div class="fx-person">${EHF.avatar(a.user.name)}<div class="flex-grow-1">${esc(a.user.name)}</div>
        <select class="form-select form-select-sm w-auto" data-u="${a.user.id}"><option value="view" ${a.level === "view" ? "selected" : ""}>Can view</option>
        <option value="edit" ${a.level === "edit" ? "selected" : ""}>Can edit</option>${isFolder ? `<option value="manage" ${a.level === "manage" ? "selected" : ""}>Can manage</option>` : ""}
        <option value="none">Remove</option></select></div>`).join("") : `<div class="small text-muted">Only you.</div>`;
      $$("select[data-u]", el).forEach((s) => (s.onchange = () => setLevel(s.dataset.u, s.value)));
    };
    const setLevel = async (uid, level) => {
      try {
        if (isFolder) await EHF.post(`folders/${target.id}/access`, { user: +uid, level });
        else await EHF.post(`files/${target.id}/action`, { action: "share", user: +uid, level });
        await ppl();
      } catch (e) { EHF.fail(e); }
    };
    el.querySelector("#shAdd").onclick = async () => {
      const who = await EHF.pickPeople({ title: "Share with", multi: true, ok: "Share" });
      if (!who) return; for (const p of who) await setLevel(p.id, "view");
    };
    const links = async () => {
      const box = el.querySelector("#shLinks"); if (!box) return;
      const all = (await EHF.get("links")).links.filter((x) => (isFolder ? x.folder : x.file) === target.id && x.alive);
      box.innerHTML = all.map((x) => `<div class="border rounded-3 p-2 mb-2"><div class="fx-link-box"><input class="form-control form-control-sm" readonly value="${location.origin}${x.url}">
        <button class="btn btn-sm btn-primary" data-copy="${location.origin}${x.url}"><i class="bi bi-clipboard"></i></button></div>
        <div class="small text-muted mt-1">${x.password ? '<i class="bi bi-lock"></i> password · ' : ""}${x.expires ? "until " + new Date(x.expires).toLocaleDateString() : "no end date"}
        · ${x.downloads} download${x.downloads === 1 ? "" : "s"}${x.upload ? " · accepts files" : ""}
        <a href="#" class="text-danger ms-2" data-rv="${x.id}">Stop this link</a></div></div>`).join("") || `<div class="small text-muted">No link yet.</div>`;
      $$("[data-copy]", box).forEach((b) => (b.onclick = () => { navigator.clipboard.writeText(b.dataset.copy).then(() => EHF.toast("Link copied")); }));
      $$("[data-rv]", box).forEach((a) => (a.onclick = async (e) => { e.preventDefault(); await EHF.post("links/" + a.dataset.rv, { action: "revoke" }); links(); }));
    };
    const mk = el.querySelector("#shMake");
    if (mk) mk.onclick = async () => {
      try {
        await EHF.post("links", { [isFolder ? "folder" : "file"]: target.id, days: +el.querySelector("#shDays").value,
          max_downloads: el.querySelector("#shMax").value || null, password: el.querySelector("#shPw").value,
          upload: !!(el.querySelector("#shUp") || {}).checked });
        el.querySelector("details").open = false; await links(); EHF.toast("Link ready — copy it and send it");
      } catch (e) { EHF.fail(e); }
    };
    ppl().catch(EHF.fail); links().catch(EHF.fail);
  };

  // ------------------------------------------------------------------ details panel
  EHF.details = async function (id, onChange) {
    let p = $("#fxPanel");
    if (!p) { p = document.createElement("div"); p.id = "fxPanel"; p.className = "fx-panel"; document.body.appendChild(p); }
    p.innerHTML = `<div class="hd"><b>Details</b><button class="btn-close ms-auto"></button></div><div class="bd"><div class="text-center p-4"><div class="spinner-border text-success"></div></div></div>`;
    p.classList.add("on"); p.querySelector(".btn-close").onclick = () => p.classList.remove("on");
    let f;
    try { f = await EHF.get("files/" + id); } catch (e) { p.querySelector(".bd").innerHTML = `<div class="alert alert-warning">${esc(e.message)}</div>`; return; }
    const url = API + "files/" + f.id;
    const ex = (f.meta && f.meta.exif) || {};
    const cam = [ex.make, ex.model].filter(Boolean).join(" ");
    const shot = [ex.f ? "ƒ/" + ex.f : "", ex.exposure ? (ex.exposure < 1 ? "1/" + Math.round(1 / ex.exposure) : ex.exposure) + "s" : "", ex.iso ? "ISO " + ex.iso : "", ex.focal ? ex.focal + "mm" : ""].filter(Boolean).join(" · ");
    p.querySelector(".bd").innerHTML = `
      <div class="prev">${f.thumb ? `<img src="${url}/thumb?size=m">` : `<i class="bi ${EHF.icon(f.kind)} k-${f.kind}" style="font-size:4rem"></i>`}</div>
      <h5 class="fw-bold mb-1" style="word-break:break-word">${esc(f.name)}</h5>
      <div class="small text-muted mb-2">${EHF.size(f.size)} · version ${f.version}${f.encrypted ? ' · <i class="bi bi-shield-lock text-success"></i> encrypted' : ""}</div>
      ${f.held ? `<div class="alert alert-danger py-1 px-2 small mb-2"><i class="bi bi-virus"></i> Held by Shield: a virus was found in it. It can't be opened or downloaded until an administrator releases it.</div>`
        : f.risk ? `<div class="alert alert-warning py-1 px-2 small mb-2"><i class="bi bi-exclamation-triangle"></i> Careful: ${esc(f.risk)}. Open it only if you know where it comes from.</div>` : ""}
      <div class="fx-acts">
        <button class="btn btn-sm btn-primary" data-a="open"><i class="bi bi-${EHF.office.of(f) ? "pencil-square" : "eye"}"></i> Open</button>
        ${EHF.office.buttons(f, "btn btn-sm btn-light", true)}
        ${window.EASY ? `<button class="btn btn-sm btn-light" data-a="easy"><i class="bi bi-stars text-success"></i> Easy</button>` : ""}
        <a class="btn btn-sm btn-light" href="${url}/content"><i class="bi bi-download"></i> Download</a>
        ${f.shared_with !== undefined ? `<button class="btn btn-sm btn-light" data-a="share"><i class="bi bi-share"></i> Share</button>` : ""}
        <button class="btn btn-sm btn-light" data-a="star"><i class="bi ${f.starred ? "bi-star-fill text-warning" : "bi-star"}"></i></button>
        <button class="btn btn-sm btn-light" data-a="copy"><i class="bi bi-files"></i> Copy to…</button>
        ${f.can_change ? `<button class="btn btn-sm btn-light" data-a="rename"><i class="bi bi-pencil"></i> Rename</button>
        <button class="btn btn-sm btn-light" data-a="move"><i class="bi bi-folder-symlink"></i> Move</button>
        <button class="btn btn-sm btn-light" data-a="replace"><i class="bi bi-arrow-repeat"></i> New version</button>
        <button class="btn btn-sm btn-outline-danger" data-a="trash"><i class="bi bi-trash"></i></button>` : ""}
      </div>
      <dl class="fx-kv">
        <dt>Where</dt><dd>${f.path.map((c) => esc(c.name)).join(" › ")}</dd>
        <dt>Uploaded by</dt><dd>${esc(f.owner || "—")}</dd>
        <dt>Added</dt><dd>${new Date(f.created).toLocaleString()}</dd>
        <dt>Changed</dt><dd>${new Date(f.updated).toLocaleString()}</dd>
        ${f.taken ? `<dt>Taken</dt><dd>${new Date(f.taken).toLocaleString()}</dd>` : ""}
        ${f.w ? `<dt>Size</dt><dd>${f.w} × ${f.h} px${f.w * f.h > 1e6 ? ` (${(f.w * f.h / 1e6).toFixed(1)} MP)` : ""}</dd>` : ""}
        ${f.duration ? `<dt>Length</dt><dd>${EHF.dur(f.duration)}</dd>` : ""}
        ${cam ? `<dt>Camera</dt><dd>${esc(cam)}${shot ? `<br><small class="text-muted">${shot}</small>` : ""}</dd>` : ""}
        ${ex.lat ? `<dt>Place</dt><dd><a href="https://www.openstreetmap.org/?mlat=${ex.lat}&mlon=${ex.lng}#map=16/${ex.lat}/${ex.lng}" target="_blank" rel="noopener">${ex.lat.toFixed(4)}, ${ex.lng.toFixed(4)}</a></dd>` : ""}
        <dt>Type</dt><dd>${esc(f.mime)}</dd><dt>Drive</dt><dd>${esc(f.drive)}</dd><dt>Downloads</dt><dd>${f.downloads}</dd>
      </dl>
      <label class="form-label small text-muted mt-3">Note</label>
      <textarea class="form-control form-control-sm" rows="2" data-desc ${f.can_change ? "" : "disabled"} placeholder="Add a note…">${esc(f.description)}</textarea>
      ${f.versions.length > 1 ? `<h6 class="fw-bold mt-4">Versions</h6>${f.versions.map((v) => `<div class="d-flex align-items-center gap-2 small py-1 border-bottom">
        <b>v${v.no}</b><span class="flex-grow-1">${EHF.ago(v.at)} · ${esc(v.by)} · ${EHF.size(v.size)}</span>
        <a href="${url}/versions/${v.id}/content" title="Download"><i class="bi bi-download"></i></a>
        ${f.can_change && v.no !== f.version ? `<a href="#" data-v="${v.id}">Restore</a>` : ""}</div>`).join("")}` : ""}
      ${(f.shared_with || []).length ? `<h6 class="fw-bold mt-4">Shared with</h6>${f.shared_with.map((a) => `<div class="fx-person">${EHF.avatar(a.user.name, 28)}<span>${esc(a.user.name)}</span><small class="ms-auto text-muted">${a.level}</small></div>`).join("")}` : ""}`;
    const changed = () => { onChange && onChange(); EHF.onChange && EHF.onChange(); };
    p.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
      const a = b.dataset.a;
      try {
        if (a === "easy") { if (EHF.office.of(f)) location.href = EHF.office.url(f) + "?easy=1"; else EHF.viewer([f], 0, { easy: true }); }
        if (a === "open") { if (EHF.office.of(f)) location.href = EHF.office.url(f); else EHF.viewer([f], 0); }
        else if (a === "share") EHF.share({ type: "file", id: f.id, name: f.name });
        else if (a === "star") { await EHF.post(`files/${f.id}/action`, { action: f.starred ? "unstar" : "star" }); changed(); EHF.details(id, onChange); }
        else if (a === "rename") { const n = await EHF.ask("Rename", "New name", f.name); if (n) { await EHF.post(`files/${f.id}/action`, { action: "rename", name: n }); changed(); EHF.details(id, onChange); } }
        else if (a === "move" || a === "copy") { const to = await EHF.pickFolder(a === "move" ? "Move to" : "Copy to", a === "move" ? "Move here" : "Copy here"); if (to) { await EHF.post(`files/${f.id}/action`, { action: a, to }); EHF.toast(a === "move" ? "Moved" : "Copied"); changed(); } }
        else if (a === "trash") { await EHF.post(`files/${f.id}/action`, { action: "trash" }); p.classList.remove("on"); EHF.toast("Moved to the bin — restore it from Bin"); changed(); }
        else if (a === "replace") {
          const inp = document.createElement("input"); inp.type = "file";
          inp.onchange = async () => { await EHF.uploader.add(inp.files[0], { replace: f.id, name: f.name }); EHF.toast("New version saved"); changed(); EHF.details(id, onChange); };
          inp.click();
        }
      } catch (e) { EHF.fail(e); }
    }));
    p.querySelectorAll("[data-v]").forEach((a) => (a.onclick = async (e) => { e.preventDefault(); await EHF.post(`files/${f.id}/action`, { action: "restore_version", version: a.dataset.v }); EHF.toast("Restored — the current file became a version too"); changed(); EHF.details(id, onChange); }));
    EHF.office.wire(p, f);
    const ta = p.querySelector("[data-desc]");
    ta.onchange = () => EHF.post(`files/${f.id}/action`, { action: "describe", description: ta.value }).then(() => EHF.toast("Saved"), EHF.fail);
  };
})();
