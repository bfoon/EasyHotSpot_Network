/* A whole folder on its way in: look inside, choose, and see it fill up (apps/files/trees.py).
   Bringing the same folder again sends only what is new or changed; so does carrying on after the page was closed. */
(function () {
  "use strict";
  const EHF = window.EHF, $ = EHF.$, $$ = EHF.$$, esc = EHF.esc, wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const many = (n, w) => `${n.toLocaleString("en")} ${w}${n === 1 ? "" : "s"}`, pc = (a, b) => (b ? Math.min(100, a * 100 / b) : 100);
  const SYS = /^(\.DS_Store|Thumbs\.db|ehthumbs\.db|desktop\.ini|\.localized|\._.*|~\$.*|\.~lock\..*#|Icon\r)$/i, SYSDIR = /(^|\/)(__MACOSX|\$RECYCLE\.BIN|System Volume Information|\.Trashes|\.Spotlight-V100|\.fseventsd)(\/|$)/i, MADE = /(^|\/)(node_modules|__pycache__|\.dart_tool|\.gradle|\.venv)(\/|$)/;
  const KIND = { image: ["Pictures", "#2a9d6f"], video: ["Videos", "#7c3aed"], audio: ["Music", "#db2777"], pdf: ["PDF", "#dc2626"], doc: ["Documents", "#2563eb"], sheet: ["Tables", "#16a34a"], slides: ["Presentations", "#d97706"], archive: ["Archives", "#8a6d3b"], code: ["Text and code", "#0891b2"], other: ["Other", "#94a3b8"] };
  const clean = (p) => String(p || "").split("/").filter(Boolean).join("/"), up = (p) => p.split("/").slice(0, -1).join("/"), leaf = (p) => p.split("/").pop();
  const SMALL = 512 * 1024, LEFT = "ehs-folder-left";

  // ---------------------------------------------------------------- reading what was dropped
  /** What was dropped → a list of {file, path}, with .dirs (every folder, also the empty ones). Must be called in the drop event itself. */
  EHF.dropped = async function (dt, tell) {
    const first = [...(dt.items || [])].filter((i) => i.kind === "file").map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)), plain = [...dt.files];
    if (!first.some(Boolean)) return plain;
    const out = [], dirs = []; let lost = 0; const some = (rd) => new Promise((ok) => rd.readEntries(ok, () => { lost++; ok([]); }));
    const walk = async (en, path) => {
      if (en.isFile) return new Promise((ok) => en.file((f) => { out.push({ file: f, path }); if (tell && out.length % 200 === 0) tell(out.length); ok(); }, () => { lost++; ok(); }));
      if (!en.isDirectory) return; const here = path + en.name + "/", rd = en.createReader(); dirs.push(here);
      for (;;) { const l = await some(rd); if (!l.length) break; for (let i = 0; i < l.length; i += 40) await Promise.all(l.slice(i, i + 40).map((x) => walk(x, here))); }
    };
    for (const en of first.filter(Boolean)) await walk(en, "");
    out.dirs = dirs; out.lost = lost; return out;
  };
  /** The files of <input type=file webkitdirectory> */
  EHF.pickedFolder = (files) => { const l = [...files].map((f) => ({ file: f, path: up(f.webkitRelativePath || "") + "/" })); l.dirs = [...new Set(l.map((x) => x.path))].filter((p) => p !== "/"); return l; };
  EHF.foldersWork = "webkitdirectory" in document.createElement("input");

  // ---------------------------------------------------------------- SHA-256, a piece at a time (crypto.subtle is missing on http:// and wants the whole file at once)
  const K32 = []; { const ok = (n) => { for (let i = 2; i * i <= n; i++) if (n % i === 0) return false; return true; }; for (let n = 2; K32.length < 64; n++) if (ok(n)) K32.push(((Math.cbrt(n) % 1) * 4294967296) | 0); }
  async function sha(file, stop) {
    if (window.crypto && crypto.subtle && file.size < 64 * 1048576) return [...new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()))].map((b) => b.toString(16).padStart(2, "0")).join("");
    const h = new Int32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]), w = new Int32Array(64), k = Int32Array.from(K32);
    const eat = (b) => { const v = new DataView(b.buffer, b.byteOffset, b.byteLength); for (let o = 0; o + 64 <= b.length; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = v.getInt32(o + i * 4);
      for (let i = 16; i < 64; i++) { const x = w[i - 15], y = w[i - 2]; w[i] = (w[i - 16] + ((x >>> 7 | x << 25) ^ (x >>> 18 | x << 14) ^ x >>> 3) + w[i - 7] + ((y >>> 17 | y << 15) ^ (y >>> 19 | y << 13) ^ y >>> 10)) | 0; }
      let [a, c, d, e, f, g, i2, j] = h;
      for (let i = 0; i < 64; i++) { const t = (j + ((f >>> 6 | f << 26) ^ (f >>> 11 | f << 21) ^ (f >>> 25 | f << 7)) + (f & g ^ ~f & i2) + k[i] + w[i]) | 0, u = (((a >>> 2 | a << 30) ^ (a >>> 13 | a << 19) ^ (a >>> 22 | a << 10)) + (a & c ^ a & d ^ c & d)) | 0; j = i2; i2 = g; g = f; f = (e + t) | 0; e = d; d = c; c = a; a = (t + u) | 0; }
      h[0] += a; h[1] += c; h[2] += d; h[3] += e; h[4] += f; h[5] += g; h[6] += i2; h[7] += j; } };
    const STEP = 4 * 1048576; let at = 0;
    for (; at + STEP <= file.size; at += STEP) { if (stop && stop()) return ""; eat(new Uint8Array(await file.slice(at, at + STEP).arrayBuffer())); await wait(0); }
    const rest = new Uint8Array(await file.slice(at).arrayBuffer()), end = new Uint8Array(Math.ceil((rest.length + 9) / 64) * 64); end.set(rest); end[rest.length] = 128; const v = new DataView(end.buffer); v.setUint32(end.length - 8, Math.floor(file.size / 536870912)); v.setUint32(end.length - 4, (file.size * 8) >>> 0); eat(end);
    return [...h].map((x) => (x >>> 0).toString(16).padStart(8, "0")).join("");
  }
  EHF.sha256 = sha;

  // ---------------------------------------------------------------- before: what is in it, and what shall come
  /** The sheet "what comes along". → {files: [...], dirs: [...], beside: bool} or null */
  function suitcase(to, list, where) {
    const files = list.map((x, i) => ({ i, f: x.file || x, p: clean(x.path), k: "" })); files.forEach((x) => { x.k = EHF.kindOf(x.f.name); x.sys = SYS.test(x.f.name) || SYSDIR.test(x.p); x.made = !x.sys && MADE.test(x.p); x.t = x.f.lastModified ? Math.floor(x.f.lastModified / 1000) : 0; });
    const dirs = new Set((list.dirs || []).map(clean).filter(Boolean)); files.forEach((x) => { for (let p = x.p; p; p = up(p)) dirs.add(p); }); [...dirs].forEach((d) => { for (let p = up(d); p; p = up(p)) dirs.add(p); });
    const kids = {}; [...dirs].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).forEach((d) => (kids[up(d)] = kids[up(d)] || []).push(d));
    const roots = kids[""] || [], off = new Set(), want = { sys: false, made: false }; let plan = null, beside = false, sum = {}, comes = [];
    const out = (p) => { for (let q = p; q; q = up(q)) if (off.has(q)) return true; return false; };
    const count = () => {
      comes = files.filter((x) => (want.sys || !x.sys) && (want.made || !x.made) && !out(x.p)); sum = {};
      for (const x of files) if ((want.sys || !x.sys) && (want.made || !x.made)) for (let p = x.p; ; p = up(p)) { const s = sum[p] = sum[p] || { n: 0, b: 0 }; s.n++; s.b += x.f.size; if (!p) break; }
    };
    return new Promise((done) => {
      let ok = false; const title = roots.length === 1 ? `Bring in “${esc(roots[0])}”` : `Bring in ${many(roots.length, "folder")}`;
      const d = EHF.modal({ title, wide: true, ok: "Bring it in", body: `<div class="fo"><div class="fo-sum"></div><div class="fo-bar" aria-hidden="true"></div><div class="fo-key"></div><div class="fo-have"></div><div class="fo-tree" role="tree" aria-label="Folders"></div><div class="fo-out"></div><div class="fo-room"></div></div>`,
        onOk: () => { if (!comes.length && !dirs.size) { EHF.toast("Nothing is chosen", "error"); return false; } ok = true; done({ files: comes, dirs: [...dirs].filter((p) => !out(p) && (want.made || !MADE.test(p)) && (want.sys || !SYSDIR.test(p))), beside, plan, roots }); } });
      d.el.addEventListener("hidden.bs.modal", () => { if (!ok) done(null); });
      const q = (s) => $(s, d.el), open = new Set(roots.length < 4 ? roots : []), big = () => Math.max(1, ...(kids[""] || []).map((r) => (sum[r] || { b: 0 }).b));
      const row = (p, depth) => { const s = sum[p] || { n: 0, b: 0 }, k = (kids[p] || []).filter((c) => (want.made || !MADE.test(c)) && (want.sys || !SYSDIR.test(c))), on = !out(p), there = !depth && plan && plan.roots[p];
        return `<div class="fo-row${on ? "" : " off"}" style="--d:${depth}" role="treeitem" aria-expanded="${open.has(p)}"><button type="button" class="fo-tw" data-tw="${esc(p)}" aria-label="Look inside"${k.length ? "" : " style=visibility:hidden"}><i class="bi bi-chevron-${open.has(p) ? "down" : "right"}"></i></button><label><input type="checkbox" class="form-check-input" data-on="${esc(p)}"${on ? " checked" : ""}${out(up(p)) ? " disabled" : ""}><i class="bi bi-folder-fill k-folder"></i><span>${esc(leaf(p))}</span>${there && !beside ? '<em>is here already</em>' : ""}</label><span class="fo-w"><i style="width:${Math.max(s.b ? 2 : 0, pc(s.b, big()))}%"></i></span><small>${s.n ? `${many(s.n, "file")} · ${EHF.size(s.b)}` : "empty"}</small></div>` + (open.has(p) ? k.slice(0, 300).map((c) => row(c, depth + 1)).join("") + (k.length > 300 ? `<div class="fo-row" style="--d:${depth + 1}"><small>and ${many(k.length - 300, "folder")} more</small></div>` : "") : ""); };
      function draw() {
        count(); const b = comes.reduce((a, x) => a + x.f.size, 0), by = {}; comes.forEach((x) => { const o = by[x.k] = by[x.k] || { n: 0, b: 0 }; o.n++; o.b += x.f.size; }); const ks = Object.entries(by).sort((x, y) => y[1].b - x[1].b || y[1].n - x[1].n), nd = [...dirs].filter((p) => !out(p) && (want.made || !MADE.test(p)) && (want.sys || !SYSDIR.test(p))).length;
        q(".fo-sum").innerHTML = `<b>${many(comes.length, "file")}</b> in ${many(nd, "folder")}, <b>${EHF.size(b)}</b>, into <b>${esc(where || "this folder")}</b>`;
        q(".fo-bar").innerHTML = ks.map(([k, o]) => `<i style="flex:${Math.max(o.b, b / 80 || 1)};background:${(KIND[k] || KIND.other)[1]}"></i>`).join(""); q(".fo-key").innerHTML = ks.slice(0, 7).map(([k, o]) => `<span><i style="background:${(KIND[k] || KIND.other)[1]}"></i>${(KIND[k] || KIND.other)[0]} ${o.n.toLocaleString("en")}</span>`).join("");
        q(".fo-tree").innerHTML = roots.map((r) => row(r, 0)).join("") + ((sum[""] || { n: 0 }).n > roots.reduce((a, r) => a + (sum[r] || { n: 0 }).n, 0) ? `<div class="fo-row" style="--d:0"><small>and single files beside them</small></div>` : "");
        const sys = files.filter((x) => x.sys), made = files.filter((x) => x.made), names = [...new Set(made.map((x) => x.p.match(MADE)[2]))];
        q(".fo-out").innerHTML = (sys.length ? `<label><input type="checkbox" class="form-check-input" data-w="sys"${want.sys ? " checked" : ""}> Also ${many(sys.length, "hidden system file")} of the computer (${esc([...new Set(sys.map((x) => x.f.name))].slice(0, 3).join(", "))})</label>` : "") + (made.length ? `<label><input type="checkbox" class="form-check-input" data-w="made"${want.made ? " checked" : ""}> Also ${many(made.length, "file")}, ${EHF.size(made.reduce((a, x) => a + x.f.size, 0))}, that programs make again by themselves (${esc(names.join(", "))})</label>` : "") + (list.lost ? `<p class="text-danger">${many(list.lost, "file")} could not be read on this computer and will not come.</p>` : "");
        const H = q(".fo-have"), have = plan ? roots.filter((r) => plan.roots[r]) : [];
        if (!plan) H.innerHTML = '<p class="small text-muted"><span class="spinner-border spinner-border-sm"></span> Comparing with what is here…</p>';
        else if (have.length) {
          const c = { same: 0, other: 0, look: 0, none: 0 }; comes.forEach((x) => { if (x.p) c[x.h ? x.h[1] : "none"]++; }); const say = [c.none && `${c.none.toLocaleString("en")} new`, c.other && `${c.other.toLocaleString("en")} changed`, c.same && `${c.same.toLocaleString("en")} here already`, c.look && `${c.look.toLocaleString("en")} to compare`].filter(Boolean).join(", ");
          H.innerHTML = `<div class="fo-two" role="radiogroup" aria-label="${have.length === 1 ? "This folder is" : "These folders are"} here already"><label class="${beside ? "" : "on"}"><input type="radio" name="fob" value=""${beside ? "" : " checked"}><span><b>Fill up the one that is here</b><small>${say || "Nothing is missing"}. Only what is new or changed is sent; a changed file becomes a new version.</small></span></label><label class="${beside ? "on" : ""}"><input type="radio" name="fob" value="1"${beside ? " checked" : ""}><span><b>Put it beside</b><small>A second folder, “${esc(have[0])} (2)”, with everything in it.</small></span></label></div>`;
        } else H.innerHTML = "";
        const need = comes.reduce((a, x) => a + (!beside && x.h && x.h[1] === "same" ? 0 : x.f.size), 0), R = q(".fo-room"), okb = $("[data-ok]", d.el); let bad = "";
        if (plan) { const huge = comes.filter((x) => x.f.size > plan.max), room = [plan.left, plan.free].filter((x) => x !== null && x !== undefined), least = room.length ? Math.min(...room) : Infinity; if (need > least) bad = `There is room for ${EHF.size(least)} ${least === plan.left ? "in your allowance" : "on the drive"}, and this needs ${EHF.size(need)}. Leave some folders out.`; else if (huge.length) bad = `${many(huge.length, "file")} ${huge.length === 1 ? "is" : "are"} larger than ${EHF.size(plan.max)} and will not come.`; }
        R.innerHTML = bad ? `<p><i class="bi bi-exclamation-triangle"></i> ${esc(bad)}</p>` : ""; okb.disabled = !plan || (!comes.length && !nd) || /^There is room/.test(bad); const go = plan && !beside ? comes.filter((x) => !(x.h && x.h[1] === "same")).length : comes.length; okb.textContent = go ? `Bring in ${many(go, "file")}` : comes.length ? "All of it is here" : "Make the folders";
      }
      d.el.addEventListener("change", (e) => { const t = e.target; if (t.dataset.on !== undefined) { t.checked ? off.delete(t.dataset.on) : off.add(t.dataset.on); } else if (t.dataset.w) want[t.dataset.w] = t.checked; else if (t.name === "fob") beside = !!t.value; draw(); const a = t.dataset.on && $$("[data-on]", d.el).find((x) => x.dataset.on === t.dataset.on); if (a) a.focus(); });
      d.el.addEventListener("click", (e) => { const b = e.target.closest("[data-tw]"); if (!b) return; const p = b.dataset.tw; open.has(p) ? open.delete(p) : open.add(p); draw(); const a = $$("[data-tw]", d.el).find((x) => x.dataset.tw === p); if (a) a.focus(); });
      draw(); compare(to, files, roots).then((p) => { plan = p; draw(); }, (e) => { q(".fo-have").innerHTML = `<p class="text-danger">${esc(e.message)}</p>`; });
    });
  }
  /** Asks the box what of these files it has; notes it on each (h) */
  async function compare(to, files, roots) {
    let all = null; for (let i = 0; i === 0 || i < files.length; i += 2500) { const l = files.slice(i, i + 2500), r = await EHF.post(`folders/${to}/plan`, { files: l.map((x) => [x.p, x.f.name, x.f.size, x.t]), roots: i ? [] : roots.slice(0, 200) }); l.forEach((x, k) => (x.h = r.here[k] || null)); all = all || r; } return all;
  }

  // ---------------------------------------------------------------- on the way
  const ON = new Set(); addEventListener("beforeunload", (e) => { if ([...ON].some((j) => j.state === "run" || j.state === "hold")) e.preventDefault(); });
  const note = (v) => { try { if (v && v.beside) return; v ? localStorage.setItem(LEFT, JSON.stringify(v)) : localStorage.removeItem(LEFT); } catch (e) { /* no storage: no reminder */ } };
  EHF.folderLeft = () => { try { const v = JSON.parse(localStorage.getItem(LEFT)); return v && Date.now() - v.at < 14 * 864e5 && ![...ON].some((j) => j.name === v.name) ? v : null; } catch (e) { return null; } };
  EHF.folderForget = () => note(null);

  class Job {
    constructor(to, c, after) {
      Object.assign(this, { to, files: c.files, dirs: c.dirs, beside: c.beside, roots: c.roots, max: c.plan.max, pack: c.plan.pack, after, state: "run", sent: 0, done: 0, same: 0, bad: [], ids: { "": to }, made: [], later: [], open: false, t0: Date.now(), paused: 0, name: c.roots.length === 1 ? c.roots[0] : many(c.roots.length, "folder") });
      this.total = this.files.reduce((a, x) => a + x.f.size, 0); this.fly = new Map(); this.boxes = {}; for (const x of this.files) { x.st = 0; const r = x.p.split("/").slice(0, 2).join("/"); const b = this.boxes[r] = this.boxes[r] || { n: 0, d: 0, bad: 0 }; b.n++; x.box = b; }
      this.card(); ON.add(this); this.run();
    }
    get gone() { return this.state === "stop"; }
    async hold() { while (this.state === "hold") await wait(300); }
    async tries(fn) { for (let n = 0; ; n++) { await this.hold(); if (this.gone) throw new Error("Stopped"); try { const r = await fn(n); this.lost = 0; return r; } catch (e) { if (this.gone || e.status && e.status < 500 && e.status !== 408 || n >= 9) throw e; this.lost = n + 1; this.draw(); await wait(Math.min(30000, 1000 * 2 ** n)); } } }
    async folders() {
      const clean_ = this.dirs.sort((a, b) => a.split("/").length - b.split("/").length); let to = this.to, cut = {};
      if (this.beside) { const r = await this.tries(() => EHF.post(`folders/${this.to}/tree`, { dirs: this.roots, fresh: true })); Object.assign(this.ids, r.ids); this.made = r.made; for (const t of this.roots) cut[t] = r.ids[t]; }
      for (const t of this.beside ? this.roots : [""]) { to = t ? cut[t] : this.to; const l = clean_.filter((p) => (t ? p.startsWith(t + "/") : p)), sub = (p) => (t ? p.slice(t.length + 1) : p); for (let i = 0; i < l.length; i += 1500) { const r = await this.tries(() => EHF.post(`folders/${to}/tree`, { dirs: l.slice(i, i + 1500).map(sub) })); for (const p of l.slice(i, i + 1500)) this.ids[p] = r.ids[sub(p)]; if (!t) this.made.push(...r.made); } }
    }
    /** Not its fault (the box was busy, or started again): it gets two more chances at the end */
    late(x, why) { if ((x.try = (x.try || 0) + 1) > 2) return this.fin(x, "bad", why); this.fly.delete(x); this.later.push(x); }
    fin(x, how, why) { if (x.st) return; x.st = how === "bad" ? 2 : 1; this.fly.delete(x); if (how === "bad") { x.why = why; x.st = 2; this.bad.push(x); x.box.bad++; this.total -= x.f.size; } else { this.done++; if (how === "same") { this.same++; this.total -= x.f.size; } else this.sent += x.f.size; x.box.d++; } this.draw(); }
    async one(x, again) {
      try {
        if (x.f.size > this.max) return this.fin(x, "bad", `Larger than ${EHF.size(this.max)}`);
        if (!this.beside && x.h && x.h[1] === "look" && await this.looksSame(x)) return this.fin(x, "same");
        if (x.try) { const r = await EHF.post(`folders/${this.ids[x.p] || this.to}/plan`, { files: [["", x.f.name, x.f.size, x.t]] }); if (r.here[0] && r.here[0][1] === "same") return this.fin(x, "new"); }     // it had arrived; only the answer was lost
        const was = { n: 0 }; this.fly.set(x, 0); const it = { hold: () => this.state === "hold" }; it.tell = () => { this.fly.set(x, it.sent || 0); this.lost = it.note && it.note.startsWith("connection") ? 1 : 0; it.cancel = this.gone; was.n++; this.draw(); };
        await EHF.uploader.quiet(x.f, { folder: this.ids[x.p] || this.to, name: x.f.name, replace: !this.beside && x.h ? x.h[0] : undefined }, it); this.fin(x, "new");
      } catch (e) { this.fly.delete(x); if (this.gone) return; if (e.status === 423) return this.end(e.message); if (!again && !e.status && navigator.onLine === false) { await wait(3000); return this.one(x, true); } e.status && e.status < 500 ? this.fin(x, "bad", e.message) : this.late(x, e.message); }
    }
    async looksSame(x) { try { return !!x.h[2] && (await sha(x.f, () => this.gone)) === x.h[2]; } catch (e) { return false; } }
    async small(l) {
      const go = [], data = []; for (const x of l) { if (this.gone) return; if (!this.beside && x.h && x.h[1] === "look" && await this.looksSame(x)) { this.fin(x, "same"); continue; } try { data.push(await x.f.arrayBuffer()); go.push(x); } catch (e) { this.fin(x, "bad", "It could not be read on this computer"); } } if (!go.length) return;
      go.forEach((x) => this.fly.set(x, 0));
      const send = (n) => { const head = new TextEncoder().encode(JSON.stringify(go.map((x, i) => ({ folder: this.ids[x.p] || this.to, name: x.f.name, size: data[i].byteLength, mtime: x.t || undefined, mime: x.f.type, replace: !this.beside && x.h ? x.h[0] : undefined, again: n || x.try ? 1 : undefined })))), len = new Uint8Array(4); new DataView(len.buffer).setUint32(0, head.length); return EHF.req("POST", "uploads/pack", new Blob([len, head, ...data]), true); };
      try { const r = await this.tries(send); go.forEach((x, i) => (r.files[i].later ? this.late(x, r.files[i].error) : r.files[i].error ? this.fin(x, "bad", r.files[i].error) : this.fin(x, "new"))); }
      catch (e) { go.forEach((x) => this.fly.delete(x)); if (this.gone) return; if (e.status === 423) return this.end(e.message); go.forEach((x) => this.fin(x, "bad", e.message)); }
    }
    async run() {
      try {
        this.draw(true); if (!this.beside) this.files.filter((x) => x.h && x.h[1] === "same").forEach((x) => this.fin(x, "same")); await this.folders(); if (this.gone) return;
        note({ name: this.name, root: this.roots[0], to: this.to, n: this.files.length, done: this.done, at: Date.now(), beside: this.beside });
        for (let round = 0; round < 3; round++) { const l = round ? this.later.splice(0) : this.files.filter((x) => !x.st); if (round && !l.length) break; if (round) await wait(2500 * round); await this.way(l); if (this.gone) return; } this.later.splice(0).forEach((x) => this.fin(x, "bad", "It could not be stored.")); this.end();
      } catch (e) { if (!this.gone) this.end(e.message); }
    }
    async way(todo) {
        const lim = Math.min(SMALL, this.pack.bytes / 4), packs = [], large = todo.filter((x) => x.f.size > lim); let p = [], b = 0;
        for (const x of todo) { if (x.f.size > lim) continue; if (p.length >= Math.min(40, this.pack.files) || b + x.f.size > this.pack.bytes / 2) { packs.push(p); p = []; b = 0; } p.push(x); b += x.f.size; } if (p.length) packs.push(p);
        const lane = async (first) => { for (;;) { await this.hold(); if (this.gone) return; const l = first === "small" ? packs.shift() : null, x = l ? null : large.shift() || null, m = l || x ? null : packs.shift(); if (l || m) await this.small(l || m); else if (x) await this.one(x); else return; } };
        await Promise.all([lane("small"), lane("small"), lane("large")]);
    }
    end(why) { this.why = why || ""; this.state = why ? "stop" : "end"; if (!why && !this.bad.length) note(null); this.draw(true); if (this.after) this.after(); setTimeout(() => ON.delete(this), 50); }
    again() { ON.delete(this); this.el.remove(); const l = this.files.filter((x) => x.st !== 1); l.forEach((x) => { x.st = 0; }); compareAgain(this, l); }
    // -------------------------------------------------------------- its card
    card() {
      const T = EHF.uploader; if (!T.tray) { const f = { file: new File([], "x"), opts: {}, state: "done", sent: 0 }; T._ui(f); f.row.remove(); } T.tray.classList.add("on"); this.el = document.createElement("section"); this.el.className = "fj"; this.el.setAttribute("aria-label", `Folder ${this.name}`);
      this.el.innerHTML = `<div class="fj-t"><div class="fj-f" aria-hidden="true"><svg viewBox="0 0 64 52"><defs><clipPath id="fjc${this.t0}"><path d="M4 8a5 5 0 0 1 5-5h14l6 7h26a5 5 0 0 1 5 5v29a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/></clipPath></defs><path class="b" d="M4 8a5 5 0 0 1 5-5h14l6 7h26a5 5 0 0 1 5 5v29a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/><g clip-path="url(#fjc${this.t0})"><rect class="w" x="0" y="0" width="64" height="52"/></g><path class="l" d="M4 8a5 5 0 0 1 5-5h14l6 7h26a5 5 0 0 1 5 5v29a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/></svg><i></i><i></i></div><div class="fj-n"><b></b><span class="s1" role="status"></span><span class="s2"></span></div></div><div class="fj-b"></div><div class="fj-m" hidden></div>`;
      $("b", this.el).textContent = this.name; T.tray.querySelector(".bd").prepend(this.el); this.el.onclick = (e) => { const b = e.target.closest("[data-j]"); if (b) this.press(b.dataset.j); };
    }
    async press(k) {
      if (k === "hold") { this.state = "hold"; this.h0 = Date.now(); } else if (k === "go") { this.state = "run"; this.paused += Date.now() - this.h0; } else if (k === "more") this.open = !this.open;
      else if (k === "stop") { const was = this.state; this.state = "hold"; this.h0 = Date.now(); if (await EHF.confirm("Stop here?", "What has arrived stays. Bring the same folder again later, and only the rest is sent.", "Stop")) { this.state = "stop"; this.why = "You stopped it."; if (this.after) this.after(); setTimeout(() => ON.delete(this), 50); } else { this.state = was; this.paused += Date.now() - this.h0; } }
      else if (k === "again") return this.again(); else if (k === "gone") { this.el.remove(); const T = EHF.uploader; if (!T.tray.querySelector(".bd").children.length) T.tray.classList.remove("on"); return; }
      else if (k === "show") return void (location.href = `/files/f/${this.ids[this.roots[0]] || this.to}/`); else if (k === "share") return EHF.share({ type: "folder", id: this.ids[this.roots[0]], name: this.roots[0] });
      else if (k === "back") { if (await EHF.confirm("Take it back?", `${this.made.length === 1 ? `The folder “${esc(this.name)}” goes` : "These folders go"} to the Bin, with everything in it. You can restore it there.`, "To the Bin", true)) { for (const id of this.made) await EHF.post(`folders/${id}/action`, { action: "trash" }).catch(EHF.fail); note(null); this.el.remove(); if (this.after) this.after(); } return; }
      this.draw(true);
    }
    draw(now) {
      if (!now && this.dt) return; if (!now) { this.dt = setTimeout(() => { this.dt = 0; this.draw(true); }, 160); return; } if (!this.el) return;
      const fly = [...this.fly.values()].reduce((a, b) => a + b, 0), b = this.sent + fly, n = this.files.length, share = this.state === "end" ? 1 : n ? .5 * pc(this.done + this.bad.length, n) / 100 + .5 * (this.total ? pc(b, this.total) / 100 : pc(this.done, n) / 100) : 1, secs = (Date.now() - this.t0 - this.paused) / 1000, speed = secs > 3 ? b / secs : 0, left = speed > 0 && this.total > b ? (this.total - b) / speed : 0;
      this.el.dataset.s = this.state === "end" && this.bad.length ? "part" : this.state; $(".w", this.el).style.transform = `translateY(${52 - 49 * share}px)`; const s1 = $(".s1", this.el), s2 = $(".s2", this.el), sent = this.done - this.same;
      if (this.state === "end") { s1.textContent = this.bad.length ? `${many(this.bad.length, "file")} did not come` : n === 0 ? "The folders are there" : sent ? `${many(sent, "file")} arrived` : "Everything was here already"; s2.textContent = [this.same && sent ? `${this.same.toLocaleString("en")} were here already` : "", this.bad.length && sent ? `${many(sent, "file")} arrived` : "", b ? EHF.size(b) : ""].filter(Boolean).join(" · "); }
      else if (this.state === "stop") { s1.textContent = this.why || "Stopped"; s2.textContent = `${this.done.toLocaleString("en")} of ${many(n, "file")} are there`; }
      else { s1.textContent = `${this.done.toLocaleString("en")} of ${many(n, "file")}`; s2.textContent = this.state === "hold" ? "Paused" : this.lost ? "The connection is gone. It tries again by itself" : [`${EHF.size(b)} of ${EHF.size(this.total)}`, speed > 1000 ? `${EHF.size(speed)}/s` : "", left > 5 ? (left < 90 ? `${Math.round(left / 5) * 5} s left` : left < 5400 ? `${Math.round(left / 60)} min left` : `${(left / 3600).toFixed(1)} h left`) : ""].filter(Boolean).join(" · "); }
      const B = (k, i, t, c) => `<button type="button" class="btn btn-sm ${c || "btn-light"}" data-j="${k}"><i class="bi ${i}"></i> ${t}</button>`, more = B("more", this.open ? "bi-chevron-up" : "bi-chevron-down", this.open ? "Less" : "Inside"), one = this.roots.length === 1;
      const html = this.state === "run" ? B("hold", "bi-pause-fill", "Pause") + B("stop", "bi-x-lg", "Stop") + more : this.state === "hold" ? B("go", "bi-play-fill", "Go on", "btn-primary") + B("stop", "bi-x-lg", "Stop") + more : (this.bad.length || this.why ? B("again", "bi-arrow-repeat", this.why ? "Go on" : "Try again", "btn-primary") : "") + (one && this.ids[this.roots[0]] ? B("show", "bi-folder2-open", "Open", this.bad.length || this.why ? "" : "btn-primary") + (this.state === "end" && !this.bad.length ? B("share", "bi-share", "Share") : "") : "") + (this.made.length ? B("back", "bi-arrow-counterclockwise", "Take back") : "") + (this.bad.length ? more : "") + B("gone", "bi-check2", "Close");
      const bb = $(".fj-b", this.el); if (bb.dataset.h !== html) { const f = document.activeElement && document.activeElement.dataset.j; bb.innerHTML = html; bb.dataset.h = html; if (f && bb.contains(bb.querySelector(`[data-j="${f}"]`)) && document.activeElement === document.body) bb.querySelector(`[data-j="${f}"]`).focus(); }
      const m = $(".fj-m", this.el); m.hidden = !this.open; if (this.open) m.innerHTML = (this.bad.length ? `<ul class="fj-bad">${this.bad.slice(0, 60).map((x) => `<li><b>${esc((x.p ? x.p + "/" : "") + x.f.name)}</b><span>${esc(x.why)}</span></li>`).join("")}${this.bad.length > 60 ? `<li>and ${many(this.bad.length - 60, "file")} more</li>` : ""}</ul>` : "") + Object.entries(this.boxes).slice(0, 80).map(([p, v]) => `<div class="fj-s${v.d === v.n ? " ok" : ""}"><i class="bi ${v.d === v.n ? "bi-folder-check" : "bi-folder"}"></i><span>${esc(p || "Single files")}</span><em><i style="width:${pc(v.d, v.n)}%"></i></em><small>${v.d.toLocaleString("en")}/${v.n.toLocaleString("en")}</small></div>`).join("");
      const h = EHF.uploader.tray.querySelector("[data-h]"); if (!EHF.uploader.q.some((x) => x.state === "running" || x.state === "waiting")) h.textContent = [...ON].some((j) => j.state === "run") ? "On its way into the box" : [...ON].some((j) => j.state === "hold") ? "Paused" : "Finished";
      if ((this.state === "run" || this.state === "hold") && Date.now() - (this.nt || 0) > 3000) { this.nt = Date.now(); note({ name: this.name, root: this.roots[0], to: this.to, n, done: this.done, at: Date.now(), beside: this.beside }); if (this.after && this.done) this.after(true); }
    }
  }
  /** Once more, for what did not come: what arrived meanwhile is not sent twice */
  async function compareAgain(j, files) { try { const to = j.beside && j.ids[j.roots[0]] && j.roots.length === 1 ? j.ids[j.roots[0]] : j.to, cut = to === j.to ? (p) => p : (p) => p.split("/").slice(1).join("/"); files.forEach((x) => { x.p = cut(x.p); }); const dirs = j.dirs.map(cut).filter(Boolean), roots = to === j.to ? j.roots : [...new Set(dirs.map((p) => p.split("/")[0]))], plan = await compare(to, files, roots); const n = new Job(to, { files, dirs, beside: false, plan, roots }, j.after); n.name = j.name; $("b", n.el).textContent = j.name; } catch (e) { EHF.fail(e); } }

  /** A folder (or several), from a drop or from "Upload a folder" */
  EHF.folderIn = async function (to, list, after, where) {
    if (!list.length && !(list.dirs || []).length) return EHF.toast("This folder is empty, or the browser may not read it", "error");
    const c = await suitcase(to, list, where || (EHF.folderName && EHF.folderName(to))); if (!c) return null; return new Job(to, c, after);
  };
})();
