/* EasyCode, the frame: what all parts share. The parts: editor.js (tabs, saving, help while typing), panels.js (files, search,
   Git, time machine), run.js (terminal and the page), easy.js (the AI). */
(() => {
  "use strict";
  const K = window.EK, B = JSON.parse(document.getElementById("ideBoot").textContent), $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => [...(r || document).querySelectorAll(s)], root = document.documentElement;
  const I = window.IDE = { B, K, $, $$, esc: K.esc, files: {}, dirs: [], at: {}, on: {}, cmds: [], ui: B.ui || {} }, U = `/ide/${B.name}/api/`;
  I.store = { get: (k, d) => { try { const v = localStorage.getItem("ide." + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } }, set: (k, v) => { try { localStorage.setItem("ide." + k, JSON.stringify(v)); } catch (e) { /* a private window */ } } };
  async function req(op, opt, q) {
    let r; try { r = await fetch(U + op + "/" + (q || ""), { credentials: "same-origin", cache: "no-store", ...opt }); } catch (e) { const x = new Error("The box cannot be reached."); x.away = true; throw x; }
    if (r.redirected || r.status === 403) throw new Error("You are not signed in any more. Open the box's sign-in page in another tab, sign in, then go on here.");
    let j = {}; try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) { const x = new Error(j.error || `The box answered ${r.status}.`); x.data = j; x.status = r.status; throw x; } return j;
  }
  I.get = (op, p, ms) => req(op, ms && AbortSignal.timeout ? { signal: AbortSignal.timeout(ms) } : {}, p ? "?" + new URLSearchParams(p) : ""); I.post = (op, b) => req(op, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": K.csrf() }, body: JSON.stringify(b || {}) });
  I.csrf = K.csrf; I.toast = K.toast; I.fail = K.fail;
  I.hear = (k, f) => (I.on[k] = I.on[k] || []).push(f); I.tell = (k, ...a) => (I.on[k] || []).forEach((f) => { try { f(...a); } catch (e) { console.error(e); } });
  I.later = (ms, f) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; };
  I.base = (p) => p.split("/").pop(); I.dir = (p) => p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "";
  I.cmd = (name, keys, run, icon) => I.cmds.push({ name, keys, run, icon: icon || "bi-chevron-right" });
  I.ask1 = (title, value, ok, hint) => new Promise((res) => { let v = null; const m = K.modal({ title, body: K.field(hint || "", "v", value || "", 'autocomplete="off" spellcheck="false"'), ok: ok || "OK", onOk: (el) => { v = K.val(el, "v"); return !!v; }, onShow: (el) => { const i = $("input", el); i.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); if (el._up) $("[data-ok]", el).click(); else el._go = true; } }; el.addEventListener("shown.bs.modal", () => { el._up = true; if (el._go) return $("[data-ok]", el).click(); i.focus(); if (!i.value.endsWith("/")) i.select(); }); } }); m.el.addEventListener("hidden.bs.modal", () => res(v)); });

  // ------------------------------------------------------------------ how files look in a list
  const ICON = { py: ["bi-filetype-py", "#5aa9e6"], js: ["bi-filetype-js", "#e8c547"], mjs: ["bi-filetype-js", "#e8c547"], ts: ["bi-filetype-tsx", "#4f9bff"], tsx: ["bi-filetype-tsx", "#4fc3f7"], jsx: ["bi-filetype-jsx", "#4fc3f7"], html: ["bi-filetype-html", "#f0845a"], css: ["bi-filetype-css", "#7aa2ff"], scss: ["bi-filetype-scss", "#e08ac0"], json: ["bi-filetype-json", "#d8b65a"], md: ["bi-filetype-md", "#9fb3aa"], php: ["bi-filetype-php", "#a29bfe"], java: ["bi-filetype-java", "#f0845a"], rb: ["bi-filetype-rb", "#ff7a7a"], sql: ["bi-filetype-sql", "#7fd1b9"], yml: ["bi-filetype-yml", "#e58fb1"], yaml: ["bi-filetype-yml", "#e58fb1"], xml: ["bi-filetype-xml", "#f0a35a"], sh: ["bi-terminal", "#7ff0bf"], svg: ["bi-filetype-svg", "#f2c14e"], png: ["bi-image", "#c39bff"], jpg: ["bi-image", "#c39bff"], jpeg: ["bi-image", "#c39bff"], gif: ["bi-image", "#c39bff"], webp: ["bi-image", "#c39bff"], ico: ["bi-image", "#c39bff"], txt: ["bi-file-text", "#9fb3aa"], pdf: ["bi-filetype-pdf", "#ff7a7a"], csv: ["bi-filetype-csv", "#7fd1b9"], env: ["bi-key", "#f2c14e"], dart: ["bi-braces", "#4fc3f7"], go: ["bi-braces", "#5fd7d7"], rs: ["bi-gear-wide", "#f0a35a"], kt: ["bi-braces", "#b388ff"] };
  I.icon = (p) => { const n = I.base(p).toLowerCase(), k = n.startsWith(".env") ? "env" : n === "dockerfile" ? "sh" : n.includes(".") ? n.split(".").pop() : "", x = ICON[k] || ["bi-file-earmark", "#8fa59b"]; return `<i class="bi ${x[0]} fi" style="--fi:${x[1]}"></i>`; };

  // ------------------------------------------------------------------ the frame: mode, theme, sizes
  const SHOW = { code: { easy: true, view: false }, vibe: { easy: true, view: true } };
  I.shown = (k) => !$("#" + k).hidden;
  I.show = (k, v) => { const el = $("#" + k); v = v === undefined ? el.hidden : v; if (el.hidden === !v) return; el.hidden = !v; $("#" + (k === "view" ? "tView" : "tEasy"))?.classList.toggle("on", v); const m = root.dataset.mode; I.ui.show = { ...I.ui.show, [m]: { ...SHOW[m], ...(I.ui.show || {})[m], [k]: v } }; keep(); I.tell("layout"); I.tell("show:" + k, v); };
  I.mode = (m) => { if (!["code", "vibe"].includes(m)) m = "code"; root.dataset.mode = m; I.ui.mode = m; $$("[data-set-mode]").forEach((b) => { b.classList.toggle("on", b.dataset.setMode === m); b.setAttribute("aria-pressed", b.dataset.setMode === m); }); const s = { ...SHOW[m], ...(I.ui.show || {})[m] }; for (const k of ["easy", "view"]) { const el = $("#" + k), v = !!s[k]; if (el.hidden === v) { el.hidden = !v; I.tell("show:" + k, v); } $("#" + (k === "view" ? "tView" : "tEasy")).classList.toggle("on", v); } keep(); I.tell("layout"); };
  I.pane = (p) => { root.dataset.pane = p; $$("[data-pane]", $("#thumb")).forEach((b) => b.classList.toggle("on", b.dataset.pane === p)); if (p === "easy" || p === "view") I.show(p, true); if (p === "side") I.side(I.sideNow || "files"); I.tell("layout"); };
  const keep = I.keep = I.later(900, () => I.post("ui", { ui: { mode: I.ui.mode, show: I.ui.show, size: I.ui.size, open: I.ui.open, now: I.ui.now, side: I.ui.side, page: I.ui.page || "" } }).catch(() => {}));
  const size = (k, v) => { root.style.setProperty("--w-" + k, Math.round(v) + "px"); I.ui.size = { ...I.ui.size, [k]: Math.round(v) }; };
  for (const [k, v] of Object.entries(I.ui.size || {})) if (["side", "view", "easy", "low"].includes(k) && +v) size(k, +v);
  $$("[data-grip]").forEach((g) => g.addEventListener("pointerdown", (e) => {
    const k = g.dataset.grip, el = $("#" + k), r = el.getBoundingClientRect(), low = k === "low", left = k === "side" || root.dataset.mode === "vibe" && k === "easy"; e.preventDefault(); g.setPointerCapture(e.pointerId); document.body.classList.add("drag");
    const mv = (ev) => { const v = low ? r.bottom - ev.clientY : left ? ev.clientX - r.left : r.right - ev.clientX; size(k, Math.max(low ? 90 : 200, Math.min(v, low ? innerHeight - 200 : innerWidth - 320))); I.tell("layout"); };
    const up = () => { g.removeEventListener("pointermove", mv); document.body.classList.remove("drag"); keep(); }; g.addEventListener("pointermove", mv); g.addEventListener("pointerup", up, { once: true }); g.addEventListener("pointercancel", up, { once: true });
  }));
  I.theme = (t) => { root.dataset.theme = t; root.dataset.bsTheme = t === "day" ? "light" : "dark"; try { localStorage.setItem("ideTheme", t); } catch (e) { /* private */ } $("#tTheme i").className = "bi bi-" + (t === "day" ? "sun" : "moon-stars"); I.tell("theme", t); };
  $("#tTheme").onclick = () => I.theme(root.dataset.theme === "day" ? "night" : "day"); $("#tTheme i").className = "bi bi-" + (root.dataset.theme === "day" ? "sun" : "moon-stars");
  $$("[data-set-mode]").forEach((b) => (b.onclick = () => I.mode(b.dataset.setMode)));
  $("#tView").onclick = $("#vX").onclick = () => I.show("view"); $("#tEasy").onclick = $("#eX").onclick = () => I.show("easy");
  $$("#thumb [data-pane]").forEach((b) => (b.onclick = () => I.pane(b.dataset.pane))); root.dataset.pane = "easy";
  I.side = (k) => { const same = I.sideNow === k && !$("#side").hidden && root.dataset.pane !== "side"; $("#side").hidden = same; I.sideNow = k; I.ui.side = same ? "" : k; $$("[data-side]").forEach((b) => b.classList.toggle("on", !same && b.dataset.side === k)); for (const s of ["files", "search", "git", "time", "skills"]) $("#s" + s[0].toUpperCase() + s.slice(1)).hidden = s !== k; keep(); I.tell("layout"); if (!same) I.tell("side:" + k); };
  $$("[data-side]").forEach((b) => (b.onclick = () => I.side(b.dataset.side)));
  I.low = (k, v) => { const el = $("#low"), was = !el.hidden && I.lowNow === k; if (v === undefined) v = !was; el.hidden = !v; if (v) { I.lowNow = k; for (const [a, id] of [["term", "lTerm"], ["prob", "lProb"], ["cons", "lCons"]]) { $("#" + id).hidden = a !== k; $(`[data-low=${a}]`).classList.toggle("on", a === k); } } I.tell("layout"); if (v) I.tell("low:" + k); };
  $$("[data-low]").forEach((b) => (b.onclick = () => I.low(b.dataset.low, true))); $("#lowX").onclick = () => I.low(I.lowNow, false); $("#rTerm").onclick = () => I.low("term"); $("#rProb").onclick = () => I.low("prob");

  // ------------------------------------------------------------------ the project's files: asked again and again, cheaply
  let busy = null, last = "", begun = false;
  I.sync = () => busy || (busy = (async () => {
    try {
      const r = await I.get("tree"), key = JSON.stringify([r.files, r.dirs, r.at]); I.there = true; if (key === last) return true; last = key;
      const was = I.at; I.files = r.files; I.dirs = r.dirs; I.full = r.full; I.at = r.at; I.tell("files", Object.keys(r.at).filter((p) => begun && was[p] !== r.at[p]).concat(Object.keys(was).filter((p) => r.at[p] === undefined))); begun = true;
      return true;
    } finally { busy = null; }
  })());
  setInterval(() => { if (!document.hidden && I.there && !I.quiet) I.sync().then(() => I.tell("tick")).catch(() => {}); }, B.light ? 9000 : 6000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && I.there) I.sync().catch(() => {}); });

  // ------------------------------------------------------------------ the one box for everything (Ctrl+P)
  const pal = $("#pal"), pq = $("#palQ"), pl = $("#palL"); let rows = [], cur = 0, turn = 0;
  const fuzzy = (q, s) => { if (!q) return 1; const a = s.toLowerCase(), name = a.lastIndexOf("/") + 1; let sc = 0, i = 0, run = 0; const w = a.indexOf(q); if (w >= 0) return 1000 - a.length * .5 + (w >= name ? 400 : 0) + (w === name ? 300 : 0); for (let j = 0; j < a.length && i < q.length; j++) if (a[j] === q[i]) { run++; sc += run * 3 + (j >= name ? 4 : 0) + (j === 0 || "/._- ".includes(a[j - 1]) ? 8 : 0); i++; } else run = 0; return i === q.length ? sc - a.length * .1 : 0; };
  const best = (list, q, of) => list.map((x) => [fuzzy(q, of(x)), x]).filter((x) => x[0] > 0).sort((a, b) => b[0] - a[0]).slice(0, 60).map((x) => x[1]);
  async function fill() {
    const v = pq.value, k = v[0], q = v.slice(1).trim().toLowerCase(), my = ++turn, set = (r) => { if (my !== turn) return; rows = r; cur = 0; draw(); };
    if (k === ">") return set(best(I.cmds.filter((c) => !c.off || !c.off()), q, (c) => c.name).map((c) => ({ html: `<i class="bi ${c.icon}"></i><span>${I.esc(c.name)}</span>${c.keys ? `<kbd>${I.esc(c.keys)}</kbd>` : ""}`, go: c.run })));
    if (k === "?") return set([{ html: `<i class="bi bi-stars"></i><span>Ask Easy: <b>${I.esc(v.slice(1).trim() || "…")}</b></span>`, go: () => I.easy.ask(v.slice(1).trim(), { mode: "ask" }) }, { html: `<i class="bi bi-hammer"></i><span>Let Easy do it: <b>${I.esc(v.slice(1).trim() || "…")}</b></span>`, go: () => I.easy.ask(v.slice(1).trim(), { mode: "build" }) }]);
    if (k === ":") return set([{ html: `<i class="bi bi-arrow-right-short"></i><span>Go to line ${I.esc(q)}</span>`, go: () => I.ed.line(+q || 1) }]);
    if (k === "@") { const r = await I.ed.outline(); return set(best(r, q, (x) => x.n).map((x) => ({ html: `<i class="bi bi-braces" style="margin-left:${x.deep * 14}px"></i><span>${I.esc(x.n)}</span><small>${I.esc(x.k)} · ${x.line}</small>`, go: () => I.ed.line(x.line) }))); }
    if (k === "#") { await new Promise((r) => setTimeout(r, 160)); if (my !== turn) return; const r = await I.get("symbols", { q }).catch(() => ({ rows: [] })); return set(r.rows.map((x) => ({ html: `<i class="bi bi-braces"></i><span>${I.esc(x.n)}</span><small>${I.esc(x.path)}:${x.line}</small>`, go: () => I.ed.open(x.path, { line: x.line }) }))); }
    const all = Object.keys(I.files), re = I.ed.recent().filter((p) => p in I.files); { const s = v.trim().toLowerCase(); const list = s ? best(all, s.replace(/\\/g, "/"), (x) => x) : [...re, ...all.filter((p) => !re.includes(p))].slice(0, 50); const out = list.map((p) => ({ html: `${I.icon(p)}<span>${I.esc(I.base(p))}</span><small>${I.esc(I.dir(p))}</small>`, go: (e) => I.ed.open(p, { beside: e && (e.ctrlKey || e.metaKey) }) })); if (s && out.length < 6) out.push(...best(I.cmds, s, (c) => c.name).slice(0, 5).map((c) => ({ html: `<i class="bi ${c.icon}"></i><span>${I.esc(c.name)}</span>`, go: c.run })), { html: `<i class="bi bi-stars"></i><span>Ask Easy: <b>${I.esc(v.trim())}</b></span>`, go: () => I.easy.ask(v.trim(), { mode: "ask" }) }); set(out); }
  }
  function draw() { pl.innerHTML = rows.map((r, i) => `<button role="option" class="${i === cur ? "on" : ""}" data-i="${i}">${r.html}</button>`).join("") || `<p>Nothing with this name.</p>`; $(".on", pl)?.scrollIntoView({ block: "nearest" }); }
  I.palette = (t) => { pal.hidden = false; pq.value = t || ""; pq.focus(); fill(); }; const shut = () => { pal.hidden = true; turn++; };
  const go = (i, e) => { const r = rows[i]; shut(); if (r) Promise.resolve(r.go(e)).catch(I.fail); };
  pq.oninput = fill; pq.onkeydown = (e) => { if (e.key === "Escape") { shut(); I.ed.focus(); } else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (rows.length) { cur = (cur + (e.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length; draw(); } } else if (e.key === "Enter") { e.preventDefault(); go(cur, e); } };
  pl.onclick = (e) => { const b = e.target.closest("[data-i]"); if (b) go(+b.dataset.i, e); }; pal.onpointerdown = (e) => { if (e.target === pal) shut(); }; $("#cmd").onclick = () => I.palette();

  // ------------------------------------------------------------------ keys that work everywhere
  addEventListener("keydown", (e) => {
    const c = e.ctrlKey || e.metaKey, k = e.key.toLowerCase(); let f = null; if (!c) return;
    if (e.target.closest && e.target.closest(".xterm") && !(e.shiftKey || k === "`")) return;                   // the terminal keeps its own Ctrl keys
    if (k === "p") f = () => I.palette(e.shiftKey ? ">" : ""); else if (k === "s" && !e.shiftKey) f = () => I.ed.save(true); else if (k === "`") f = () => I.low("term"); else if (k === "l" && !e.shiftKey) f = () => I.easy.focus(true); else if (k === "b" && !e.shiftKey) f = () => I.side(I.sideNow || "files");
    else if (e.shiftKey && k === "e") f = () => I.side("files"); else if (e.shiftKey && k === "f") f = () => I.side("search"); else if (e.shiftKey && k === "g") f = () => I.side("git"); else if (e.shiftKey && k === "v") f = () => I.show("view"); else if (e.shiftKey && k === "o") f = () => I.palette("@"); else if (k === "t" && !e.shiftKey) f = () => I.palette("#");
    if (f) { e.preventDefault(); e.stopPropagation(); f(); }
  }, true);
  addEventListener("beforeunload", (e) => { if (I.ed && I.ed.dirty()) { e.preventDefault(); e.returnValue = ""; } });
  addEventListener("resize", () => I.tell("layout"));
  I.cmd("Find a file", "Ctrl+P", () => I.palette(), "bi-file-earmark-code"); I.cmd("Go to a name in the project", "Ctrl+T", () => I.palette("#"), "bi-braces"); I.cmd("Go to a name in this file", "Ctrl+Shift+O", () => I.palette("@"), "bi-braces"); I.cmd("Code mode", "", () => I.mode("code"), "bi-code-slash"); I.cmd("Vibe mode: Easy and the page", "", () => I.mode("vibe"), "bi-stars"); I.cmd("Day or night", "", () => $("#tTheme").click(), "bi-moon-stars"); I.cmd("Terminal", "Ctrl+`", () => I.low("term", true), "bi-terminal"); I.cmd("Problems", "", () => I.low("prob", true), "bi-exclamation-triangle"); I.cmd("Page beside the code", "Ctrl+Shift+V", () => I.show("view"), "bi-window");
  I.pretty = (n) => n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : n > 1e3 ? Math.round(n / 1e3) + " KB" : n + " B";
})();
