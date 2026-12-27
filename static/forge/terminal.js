/* A project's terminal: tabs in any language, side by side, commands of the project, databases, pages in development. */
(() => {
  "use strict";
  const B = JSON.parse(document.getElementById("ptBoot").textContent), K = window.EK, $ = (s) => document.querySelector(s), esc = K.esc;
  const U = `/forge/r/${B.name}/terminal/`, tabsEl = $("#ptTabs"), screens = $("#ptScreens");
  const tool = (k) => B.tools.find((t) => t.key === k) || { key: k, name: k, icon: "bi-terminal" };
  const store = { get: (k, d) => { try { return localStorage.getItem(k) ?? d; } catch (e) { return d; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } } };
  const S = new Map(); let on = null, beside = null, split = false, n = 0, font = +store.get("ehsTermFont", 14);
  const THEME = { background: "#0d1512", foreground: "#d9e7df", cursor: "#46d39a", selectionBackground: "#2b5a46", black: "#0d1512", green: "#46d39a", brightGreen: "#7ff0bf",
    blue: "#6cb7ff", brightBlue: "#9ccfff", yellow: "#f2c14e", red: "#ff7a7a", cyan: "#5fd7d7", magenta: "#d79bff", white: "#d9e7df", brightBlack: "#7d9388" };
  const bytes = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
  const say = (e) => K.fail(e instanceof Error ? e : new Error(String(e)));
  async function post(path, data, json) { const r = await EHS.post(U + path, data, json); if (r && r.error) throw new Error(r.error); return r; }

  // ------------------------------------------------------------------ tabs
  function show(s, second) {
    if (second && s !== on) beside = s; else { if (split && on && on !== s) beside = on; on = s; }     // the tab you leave stays visible beside
    if (!split) beside = null;
    else if (!beside || beside === on || !S.has(beside.id)) beside = [...S.values()].filter((x) => x !== on).pop() || null;
    S.forEach((x) => { for (const e of [x.el, x.tab]) { e.classList.toggle("on", x === on); e.classList.toggle("beside", x === beside); } x.tab.setAttribute("aria-selected", x === on); });
    $("#ptNone").hidden = S.size > 0;
    $("#ptSplit").classList.toggle("on", split);
    setTimeout(() => { [on, beside].forEach((x) => x && x.fit.fit()); if (on) on.term.focus(); }, 10);
  }
  function make(key, label) {
    const el = document.createElement("div"); el.className = "pt-screen"; screens.appendChild(el);
    const term = new Terminal({ fontFamily: "ui-monospace, 'DejaVu Sans Mono', Menlo, Consolas, monospace", fontSize: font, cursorBlink: true, theme: THEME, scrollback: 8000 });
    const fit = new FitAddon.FitAddon(); term.loadAddon(fit);
    // a link to localhost means the project's own server: the box opens it here
    term.loadAddon(new WebLinksAddon.WebLinksAddon((ev, uri) => { const m = uri.match(/^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):(\d+)(\/.*)?$/); if (m) openPort(+m[1], m[2] || "/"); else window.open(uri, "_blank", "noopener"); }));
    const tab = document.createElement("button"); tab.className = "pt-tab" + (key === "live" ? " live" : ""); tab.setAttribute("role", "tab");
    tab.innerHTML = `<i class="bi ${esc(key === "live" ? "bi-broadcast" : tool(key).icon)}"></i><span>${esc(label)}</span><span class="x" title="Close" aria-label="Close">×</span>`;
    tabsEl.appendChild(tab);
    const s = { id: ++n, key, el, tab, term, fit, sid: null, off: 0, done: false, buf: "", timer: null, queue: [], ready: false };
    S.set(s.id, s); term.open(el); show(s);
    tab.onclick = (e) => (e.target.classList.contains("x") ? close(s) : show(s, split && e.altKey));
    tab.onauxclick = (e) => { if (e.button === 1) close(s); };
    el.addEventListener("focusin", () => { if (s === beside) { beside = on; on = s; S.forEach((x) => { x.tab.classList.toggle("on", x === on); x.tab.classList.toggle("beside", x === beside); }); } });
    term.onData((d) => { if (s.done) { if (d === "\r") again(s); return; } type(s, d); });
    term.onResize(({ cols, rows }) => { if (s.sid && !s.done) EHS.post(`${U}${s.sid}/size/`, { cols, rows }).catch(() => {}); });
    // Ctrl+C copies when something is selected; Ctrl+V and Ctrl+Shift+C / V work as in an IDE
    term.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown" || !(e.ctrlKey || e.metaKey)) return true;
      const k = e.key.toLowerCase();
      if (k === "c" && term.hasSelection()) { navigator.clipboard?.writeText(term.getSelection()); term.clearSelection(); e.preventDefault(); return false; }
      return !(k === "v" || (k === "c" && e.shiftKey));
    });
    return s;
  }
  async function open(key, first, extra) {
    const s = make(extra ? "live" : key, extra ? extra.label : tool(key).name);
    s.fit.fit(); s.again = () => open(key, null, extra);
    s.term.writeln("\x1b[2mStarting…\x1b[0m");
    if (first) s.queue.push(first);
    try {
      const r = await post("start/", { cols: s.term.cols, rows: s.term.rows, ...(extra ? { app: extra.app, part: extra.part } : { tool: key }) });
      s.sid = r.sid; poll(s);
    } catch (e) { s.term.writeln(`\x1b[31m${e.message}\x1b[0m`); s.done = true; s.tab.classList.add("dead"); }
    return s;
  }
  function again(s) { const f = s.again || (() => open(s.key)); drop(s); f(); }
  function type(s, text) { s.buf += text; clearTimeout(s.timer); s.timer = setTimeout(() => flush(s), 12); }
  async function flush(s) {
    if (s.busy || !s.buf || !s.sid) return;                      // one after the other: fast typing keeps its order
    const data = s.buf; s.buf = ""; s.busy = true;
    await EHS.post(`${U}${s.sid}/in/`, { data }, true).catch(() => {});
    s.busy = false; if (s.buf) flush(s);
  }
  async function poll(s) {
    while (S.has(s.id) && !s.done) {
      try {
        const res = await fetch(`${U}${s.sid}/out/?o=${s.off}&w=1`, { cache: "no-store" });
        const r = await res.json();
        if (r.data) { const d = bytes(r.data); s.term.write(d); s.off = r.o; s.seen = (s.seen || "").slice(-400) + new TextDecoder().decode(d); if (/runserver|localhost:|127\.0\.0\.1:|0\.0\.0\.0:|listening|Local:/i.test(s.seen)) soon(); }
        // the shell shows its prompt: now a chosen command can be typed
        if (!s.ready && /[$#] (\x1b\[[0-9;?]*[a-zA-Z])*$/.test(s.seen || "")) { s.ready = true; if (s.queue.length) { s.seen = ""; s.queue.splice(0).forEach((q) => type(s, q + "\r")); } }
        if (r.done) { s.done = true; s.tab.classList.add("dead"); s.term.writeln("\r\n\x1b[2m[ended: Enter opens it again]\x1b[0m"); refresh(); }
        if (document.hidden) await new Promise((ok) => setTimeout(ok, 1500));
      } catch (e) { await new Promise((ok) => setTimeout(ok, 1500)); }
    }
  }
  function drop(s) { s.term.dispose(); s.el.remove(); s.tab.remove(); S.delete(s.id); if (on === s) on = null; if (beside === s) beside = null; }
  function close(s) {
    if (s.sid && !s.done) EHS.post(`${U}${s.sid}/stop/`, {}).catch(() => {});
    drop(s);
    const left = on || beside || [...S.values()].pop();
    if (left) { on = null; show(left); } else show(null);
  }
  /* A command of the project: in the tab in front when it speaks the language, else in another, else in a new one. */
  function run(line, key) {
    const fits = (s) => s && !s.done && s.key !== "live" && (!key || s.key === key);
    const s = fits(on) ? on : [...S.values()].reverse().find(fits);
    if (!s) return open(key || B.tool, line);
    show(s);
    if (!s.ready) { s.queue.push(line); return; }                // it is still opening: the command waits for the prompt
    if (s.sid && s.seen && /[$#] (\x1b\[[0-9;?]*[a-zA-Z])*$/.test(s.seen)) { s.seen = ""; type(s, line + "\r"); return; }
    open(s.key, line);                                           // something runs in there (a server): a second tab
  }

  // ------------------------------------------------------------------ pages in development
  let portTimer = null, known = "";
  const soon = () => { clearTimeout(portTimer); portTimer = setTimeout(refresh, 1500); };
  async function refresh() {
    let r; try { r = await fetch(U + "state/", { cache: "no-store" }).then((x) => x.json()); } catch (e) { return; }
    const box = $("#ptPorts"); box.hidden = !r.ports.length;
    const now = JSON.stringify(r.ports);
    if (now !== known) {
      known = now;
      box.innerHTML = `<i class="bi bi-broadcast-pin"></i>` + r.ports.map((p) => `<button data-p="${p.port}">Open port ${p.port} <i class="bi bi-box-arrow-up-right"></i></button>`).join("");
      box.querySelectorAll("button").forEach((b) => (b.onclick = () => openPort(+b.dataset.p, "/")));
    }
    services(r.services || []);
  }
  async function openPort(port, path) {
    const w = window.open("about:blank", "_blank");              // now, while the click still counts
    try {
      const r = await post("state/", { action: "door", port });
      if (r.apply) { if (w) w.close(); throw new Error("The box's firewall learns about these pages at the next Apply. An administrator presses Apply once, at the top of the page; then open it again."); }
      const host = B.host.includes(":") ? `[${B.host}]` : B.host, url = `https://${host}:${r.door}${path}`;
      if (w) { w.opener = null; w.location.href = url; } else K.toast(url);
      refresh();
    } catch (e) { if (w) w.close(); say(e); }
  }

  // ------------------------------------------------------------------ the side
  function services(up) {
    $("#ptServices").innerHTML = B.services.map((s) => `<div class="form-check form-switch mb-1"><input class="form-check-input" type="checkbox" id="sv-${s.key}" data-s="${s.key}" ${B.wanted.includes(s.key) ? "checked" : ""}>
      <label class="form-check-label small" for="sv-${s.key}"><b>${esc(s.name)}</b>${up.includes(s.key) ? ' <span class="text-success">runs</span>' : B.wanted.includes(s.key) ? ' <span class="text-muted">starts with the next tab</span>' : B.scan.wants.includes(s.key) ? ' <span class="text-muted">the project uses it</span>' : ""}${B.wanted.includes(s.key) ? `<br><span class="text-muted">${esc(s.hint)}</span>` : ""}</label></div>`).join("");
    document.querySelectorAll("[data-s]").forEach((c) => (c.onchange = async () => {
      const k = c.dataset.s;
      try { await post("state/", { action: "service", name: k, on: c.checked ? 1 : 0 }); B.wanted = c.checked ? [...B.wanted, k] : B.wanted.filter((x) => x !== k); services(up.filter((x) => x !== k)); if (c.checked) open(on && on.key !== "live" ? on.key : B.tool); }
      catch (e) { c.checked = !c.checked; say(e); }
    }));
  }
  function side() {
    const g = B.scan.groups;
    $("#ptRun").innerHTML = g.length ? g.map((x, i) => `<div class="pt-grp">${esc(x.title)}</div>${x.items.map((it, j) => `<button class="pt-chip${i === 0 && j === 0 ? " first" : ""}" data-g="${i}" data-i="${j}" title="${esc(it.line)}">${esc(it.label)}</button>`).join("")}`).join("")
      : `<p class="small text-muted mb-0">The box found no known framework here. Open a tab in any language with <b>+</b>.</p>`;
    document.querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => { const x = g[b.dataset.g]; run(x.items[b.dataset.i].line, x.tool); }));
    const list = $("#ptScripts"), draw = (q) => {
      const hit = B.scan.scripts.filter((s) => !q || s.path.toLowerCase().includes(q));
      list.innerHTML = hit.slice(0, 80).map((s) => `<button class="pt-script" data-path="${esc(s.path)}" title="${esc(s.line)}"><i class="bi bi-play-fill"></i> ${esc(s.path)}</button>`).join("") || `<span class="small text-muted">None with this name.</span>`;
      list.querySelectorAll("button").forEach((b) => (b.onclick = () => file(b.dataset.path)));
    };
    $("#ptScriptCard").hidden = !B.scan.scripts.length; draw("");
    $("#ptFind").oninput = (e) => draw(e.target.value.toLowerCase().trim());
    $("#ptLangs").innerHTML = B.tools.map((t) => `<button class="dropdown-item" data-t="${t.key}"><i class="bi ${esc(t.icon)}"></i>${esc(t.name)}${t.key === B.tool ? "<small>this project</small>" : ""}</button>`).join("");
    document.querySelectorAll("[data-t]").forEach((b) => (b.onclick = () => open(b.dataset.t)));
    $("#ptLiveCard").hidden = !B.live.length;
    $("#ptLive").innerHTML = B.live.map((l, i) => `<button class="pt-chip" data-l="${i}">${esc(l.app)} · ${esc(l.part)}</button>`).join("");
    document.querySelectorAll("[data-l]").forEach((b) => (b.onclick = () => { const l = B.live[b.dataset.l]; open("live", null, { app: l.app, part: l.part, label: `${l.app} · ${l.part}` }); }));
    $("#ptFirst").textContent = `Open ${tool(B.tool).name}`; $("#ptFirst").onclick = () => open(B.tool);
    services([]);
  }
  const file = (path) => { const s = B.scan.scripts.find((x) => x.path === path); if (s) run(s.line, s.tool); };

  // ------------------------------------------------------------------ the bar
  $("#ptSplit").onclick = () => { split = !split; if (split && S.size < 2) open(on ? (on.key === "live" ? B.tool : on.key) : B.tool); else show(on); };
  const zoom = (d) => { font = Math.max(10, Math.min(22, font + d)); store.set("ehsTermFont", font); S.forEach((s) => { s.term.options.fontSize = font; }); show(on); };
  $("#ptSmaller").onclick = () => zoom(-1); $("#ptBigger").onclick = () => zoom(1);
  $("#ptCopy").onclick = async () => { if (!on) return; let t = on.term.getSelection(); if (!t) { on.term.selectAll(); t = on.term.getSelection(); on.term.clearSelection(); } try { await navigator.clipboard.writeText(t); K.toast("Copied"); } catch (e) { say(e); } };
  $("#ptSave").onclick = () => { if (on && on.sid) location.href = `${U}${on.sid}/text/`; };
  $("#ptFull").onclick = () => { $("#pt").classList.toggle("full"); show(on); };
  $("#ptStop").onclick = async () => { if (!(await K.confirm("Stop this workspace?", "What runs in it ends. Your files and installed packages stay.", "Stop"))) return; try { await post("state/", { action: "stop" }); location.reload(); } catch (e) { say(e); } };
  $("#ptRemove").onclick = async () => { if (!(await K.confirm("Delete this workspace?", "Changes you have not pushed, installed packages and its databases are gone. The project's code on the box stays.", "Delete", true))) return; try { await post("state/", { action: "remove" }); location.reload(); } catch (e) { say(e); } };
  new ResizeObserver(() => [on, beside].forEach((s) => s && s.fit.fit())).observe(screens);
  side();
  B.tabs.forEach((t) => { const s = make(t.tool, t.label); s.sid = t.sid; s.again = t.tool === "live" ? () => {} : null; s.fit.fit(); EHS.post(`${U}${t.sid}/size/`, { cols: s.term.cols, rows: s.term.rows }).catch(() => {}); poll(s); });
  const want = new URLSearchParams(location.hash.slice(1)).get("run");
  if (want) { history.replaceState(null, "", location.pathname); file(want); } else if (!S.size) open(B.tool);
  if (S.size) show([...S.values()].pop()); 
  refresh(); setInterval(() => { if (!document.hidden) refresh(); }, 15000);
})();
