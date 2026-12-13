/* EasyHotSpot Live: pages that keep themselves up to date, without reloading.

   Mark a part of a page with data-live="some-key" and it stays fresh. Every few seconds the page asks
   the server for its own URL again with an `X-EHS-Live: key,…` header; the server answers with only the
   marked parts (apps/core/live.py), and the differences are morphed into the page in place. Rows keep
   their place, focus, scroll position, open menus, selected text and half-typed inputs. What changed
   glows for a moment, numbers count to their new value, new rows slide in and old ones fade out.
   Polling pauses while the tab is hidden, backs off when the box is unreachable, and the top-bar
   "Live" button shows the heartbeat (click it to pause).

   Attributes
     data-live="key"          a region to keep fresh (unique on the page)
     data-live-every="15"     seconds between refreshes (the smallest on the page wins; default 10)
     data-live-off            "this is final" (a finished run, a closed log): stop refreshing this region
     data-live-src="/url/"    take the region from another URL (default: the page's own URL)
     data-key="id"            stable identity of a row or card: it is moved and updated, not rebuilt
     data-live-ignore         never touched by updates (charts drawn by JS, widgets with their own state)
     data-live-quiet          updated without the highlight (clocks, "5 minutes ago")
     data-tween               numbers inside count up/down to the new value (stat tiles do this already);
                              data-tween="chip" also floats a "+3" next to it, like the stat tiles
     data-live-stick="bottom" a log that stays scrolled to its end when new lines arrive

     data-live-topic="iot,cctv" also refresh at once when the box says that data changed (see "Pulse").
                              Without it a region follows its page's app (/hotspot/… → hotspot); "none" = timer only

   Pulse
     Every save on the box marks its app and model as changed (apps/core/pulse.py). The page asks
     /account/live/pulse/ every few seconds which of its topics moved: a few bytes. A region or a watcher whose
     topic moved is refreshed straight away, so a punch, an alarm or a sale shows up within seconds; the
     timers above keep running for data that changes without a save (traffic counters, CPU).

   JS
     EHS.live.watch("iot,cctv", fn, {every: 30})   pages drawn by JS: fn() runs when a topic changes, and at
                              least every `every` seconds; it pauses with the page and never overlaps itself
     EHS.paint(el, html)      draw html into el; from the second time on, morph it in place (focus, scroll,
                              half-typed inputs and open menus survive; what changed glows)
     EHS.paintable(els)       from now on `el.innerHTML = html` does EHS.paint: a JS page lists its data
                              containers once and every redraw it already does becomes a live, in-place update
     EHS.live.refresh()       refresh now
     EHS.live.on(key, fn)     fn(regionEl) after region `key` changed ("*" = any region)
     EHS.morph(el, html)      morph el's children to match an HTML string (pages that render with JS) */
(function () {
  "use strict";
  const EHS = (window.EHS = window.EHS || {});
  const DEFAULT_EVERY = 10, MIN_EVERY = 2, MAX_BACKOFF = 60000, TIMEOUT = 20000;
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const TWEEN_SEL = "[data-tween], .ehs-stat .val, .pr-kpi .v";
  const FLASH_SEL = "td, th, li, dd, dt, b, strong, .val, .v, .sub, .badge, .badge-st, .sev, .ehs-pill, [data-live-flash]";
  const POP_SEL = ".badge, .badge-st, .sev, .ehs-dot, .ehs-pill";
  const KEEP_CLASSES = /^(show|showing|hiding|collapsing|collapsed|ehs-live-.*|ehs-sc-.*)$/;   // ehs-sc-*: scroll frames (ehs-scroll.js)
  const CSRF = "csrfmiddlewaretoken";

  /* ================================================================ morph */
  const isEl = (n) => n && n.nodeType === 1;
  const isGone = (n) => isEl(n) && n.hasAttribute("data-live-gone");
  // a scroll frame (ehs-scroll.js) wraps a table or a list the server sent: updates see through it to what it wraps,
  // and leave its own controls (data-ehs-ui) alone
  const inner = (n) => (isEl(n) && n.__ehsWrap && n.contains(n.__ehsWrap) ? n.__ehsWrap : n);
  const isUI = (n) => isEl(n) && n.hasAttribute("data-ehs-ui");
  const keyOf = (n) => (isEl(n) ? n.getAttribute("data-key") || (n.id ? "#" + n.id : null) : null);
  const sameKind = (a, b) => a.nodeType === b.nodeType && a.nodeName === b.nodeName;
  const isCode = (n) => isEl(n) && n.tagName === "SCRIPT" && !/json/i.test(n.type || "");

  function isDirty(el) {
    if (el.tagName === "INPUT") {
      if (el.type === "checkbox" || el.type === "radio") return el.checked !== el.defaultChecked;
      if (el.type === "file") return !!(el.files && el.files.length);
      return el.value !== el.defaultValue;
    }
    if (el.tagName === "TEXTAREA") return el.value !== el.defaultValue;
    if (el.tagName === "SELECT") {
      if (el.multiple) return [...el.options].some((o) => o.selected !== o.defaultSelected);
      let def = 0; [...el.options].forEach((o, i) => { if (o.defaultSelected) def = i; });
      return el.options.length ? el.selectedIndex !== def : false;
    }
    return false;
  }
  const isControl = (el) => /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);

  function flash(el, ctx) {
    if (!ctx.animate || !el || el.closest("[data-live-quiet]")) return;
    el.classList.remove("ehs-live-flash"); void el.offsetWidth; el.classList.add("ehs-live-flash");
    clearTimeout(el.__flashT); el.__flashT = setTimeout(() => el.classList.remove("ehs-live-flash"), 1700);
  }
  function pop(el, ctx) {
    if (!ctx.animate) return;
    el.classList.remove("ehs-live-pop"); void el.offsetWidth; el.classList.add("ehs-live-pop");
    clearTimeout(el.__popT); el.__popT = setTimeout(() => el.classList.remove("ehs-live-pop"), 700);
  }
  const flashHost = (node, ctx) => {
    const p = node.parentElement; if (!p) return null;
    const h = p.closest(FLASH_SEL);
    return h && ctx.root.contains(h) ? h : p;
  };

  /* numbers that count to their new value: "1,234.00", "403.9 MB", "12 / 40 up" */
  const NUM = /^([^\d-]*?)(-?\d[\d,]*(?:\.\d+)?)([\s\S]*)$/;
  function parseNum(s) {
    const m = NUM.exec(s); if (!m) return null;
    const n = parseFloat(m[2].replace(/,/g, "")); if (!isFinite(n)) return null;
    return { pre: m[1], n, dec: (m[2].split(".")[1] || "").length, comma: m[2].includes(","), post: m[3] };
  }
  const fmt = (n, dec, comma) => n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec, useGrouping: comma });
  function tween(node, from, to, ctx) {
    const a = parseNum(from), b = parseNum(to);
    if (!ctx.animate || reduced || !a || !b || a.pre !== b.pre || a.post.trim() !== b.post.trim() || a.n === b.n) { node.nodeValue = to; return false; }
    const host = node.parentElement, d = b.n - a.n, dec = b.dec, comma = a.comma || b.comma, t0 = performance.now(), dur = 750;
    cancelAnimationFrame(node.__tw);
    const step = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      node.nodeValue = k < 1 ? b.pre + fmt(a.n + d * e, dec, comma) + b.post : to;
      if (k < 1) node.__tw = requestAnimationFrame(step);
    };
    node.__tw = requestAnimationFrame(step);
    // a little "+3" that floats up from the number
    if (host && host.closest('.ehs-stat, .pr-kpi, [data-tween="chip"]') && !host.closest("[data-live-quiet]")) {
      const chip = document.createElement("span");
      chip.className = "ehs-live-delta " + (d > 0 ? "up" : "down");
      chip.setAttribute("data-live-gone", "");
      chip.textContent = (d > 0 ? "+" : "−") + fmt(Math.abs(d), dec, comma);
      const anchor = host.closest('.val, .v, [data-tween="chip"]') || host;   // host: the number's own element
      anchor.classList.add("ehs-live-anchor"); anchor.appendChild(chip);
      const rg = document.createRange(); rg.selectNodeContents(node);
      const tr = rg.getBoundingClientRect(), ar = anchor.getBoundingClientRect();
      if (ar.width - tr.width < 12) {   // a tight box (a count in a pill): float above it, not over the neighbour
        chip.classList.add("above"); chip.style.left = (tr.left - ar.left + tr.width / 2) + "px"; chip.style.top = (tr.top - ar.top - 3) + "px";
      } else { chip.style.left = Math.max(0, tr.right - ar.left + 6) + "px"; chip.style.top = (tr.top - ar.top + tr.height / 2) + "px"; }
      setTimeout(() => chip.remove(), 1800);
    }
    return true;
  }

  function setText(node, value, ctx) {
    const old = node.nodeValue; ctx.changed++;
    if (node.parentElement && node.parentElement.tagName === "SCRIPT") { node.nodeValue = value; return; }   // JSON data for charts
    const host = flashHost(node, ctx);
    if (node.parentElement && node.parentElement.closest(TWEEN_SEL) && tween(node, old, value, ctx)) {
      if (!host || !host.closest(".ehs-stat, .pr-kpi")) flash(host, ctx);   // on a stat tile the count-up is the highlight
      return;
    }
    node.nodeValue = value;
    if (/\S/.test(old + value)) flash(host, ctx);
  }

  function syncAttrs(el, to, ctx) {
    let changed = false, cls = false;
    for (const a of to.attributes) {
      let v = a.value;
      if (a.name === "class") {   // keep the classes JS/Bootstrap own (open menus, animations)
        const keep = [...el.classList].filter((c) => KEEP_CLASSES.test(c));
        v = [...new Set(v.split(/\s+/).filter(Boolean).concat(keep))].join(" ");
        const now = [...el.classList].sort().join(" "), next = v.split(" ").sort().join(" ");
        if (now === next) continue;
        cls = true;
      } else if (a.name === "aria-expanded" && el.hasAttribute(a.name)) continue;
      if (el.getAttribute(a.name) !== v) { el.setAttribute(a.name, v); changed = true; }
    }
    for (const a of [...el.attributes]) {
      if (to.hasAttribute(a.name)) continue;
      if (a.name === "aria-expanded" || a.name === "data-live-gone") continue;
      if (el.__keepAttrs && el.__keepAttrs.has(a.name)) continue;          // set by the page's own JS (a scroll frame's tabindex)
      if (a.name === "style" && el.matches(".collapse, .collapsing")) continue;
      if (a.name === "class") { const keep = [...el.classList].filter((c) => KEEP_CLASSES.test(c));
        if (keep.length === el.classList.length) continue; el.className = keep.join(" "); cls = true; changed = true; continue; }
      el.removeAttribute(a.name); changed = true;
    }
    if (changed) ctx.changed++;
    if (cls && el.matches(POP_SEL)) pop(el, ctx);
    else if (changed && el.matches(".progress-bar, .pr-toner > div, .pr-share > div")) flash(el.parentElement, ctx);
  }

  function morphNode(el, to, ctx) {
    if (!sameKind(el, to)) { replaceNode(el, to, ctx); return; }
    if (el.nodeType === 3 || el.nodeType === 8) { if (el.nodeValue !== to.nodeValue) setText(el, to.nodeValue, ctx); return; }
    if (!isEl(el) || el.hasAttribute("data-live-ignore") || isCode(el)) return;
    if (isControl(el)) {
      if (el.name === CSRF) return;                                   // any token on the page stays valid
      if (el === document.activeElement || isDirty(el)) return;       // never fight the person typing
    }
    syncAttrs(el, to, ctx);
    if (el.tagName === "INPUT") {
      if (el.type === "checkbox" || el.type === "radio") el.checked = el.defaultChecked;
      else if (el.type !== "file" && el.value !== el.defaultValue) el.value = el.defaultValue;
      return;
    }
    if (el.tagName === "TEXTAREA") { if (el.defaultValue !== to.value) { el.defaultValue = to.value; el.value = to.value; ctx.changed++; } return; }
    morphChildren(el, to, ctx);
  }

  function importNode(n) { return document.importNode(n, true); }
  function replaceNode(el, to, ctx) {
    const fresh = importNode(to); el.replaceWith(fresh); ctx.changed++;
    if (isEl(fresh)) flash(fresh.matches(FLASH_SEL) ? fresh : fresh.closest(FLASH_SEL) || fresh, ctx);
    return fresh;
  }
  const rowish = (n) => isEl(n) && (n.tagName === "TR" || n.tagName === "LI" || n.hasAttribute("data-key") ||
    /(^|\s)(col(-\w+)*|ehs-slip|ehs-card|py-1|py-2)(\s|$)/.test(n.getAttribute("class") || ""));
  function enter(n, ctx) {
    ctx.changed++;
    if (ctx.animate && rowish(n)) { n.classList.add("ehs-live-new"); setTimeout(() => n.classList.remove("ehs-live-new"), 2600); ctx.added++; }
  }
  function leave(n, ctx) {
    ctx.changed++;
    if (ctx.animate && !reduced && rowish(n)) {
      n.setAttribute("data-live-gone", ""); n.classList.add("ehs-live-out"); ctx.removed++;
      setTimeout(() => n.remove(), 450);
    } else n.remove();
  }

  function morphChildren(from, to, ctx) {
    const olds = [...from.childNodes].filter((n) => !isGone(n) && !isCode(n) && !isUI(n));   // scripts already ran: leave them be
    const news = [...to.childNodes].filter((n) => !isCode(n));
    const byKey = new Map();
    olds.forEach((n) => { const k = keyOf(inner(n)); if (k != null && !byKey.has(k)) byKey.set(k, n); });
    const used = new Set(), placed = [];
    let cur = 0;
    for (const nn of news) {
      const k = keyOf(nn); let m = null;
      if (k != null) { m = byKey.get(k) || null; if (m && (used.has(m) || !sameKind(inner(m), nn))) m = null; }
      else {
        while (cur < olds.length) {
          const c = olds[cur++];
          if (!used.has(c) && keyOf(inner(c)) == null && sameKind(inner(c), nn)) { m = c; break; }
        }
      }
      if (m) { used.add(m); morphNode(inner(m), nn, ctx); placed.push(m); }
      else { const f = importNode(nn); f.__isNew = true; placed.push(f); }
    }
    olds.forEach((n) => { if (!used.has(n)) leave(n, ctx); });
    let ref = from.firstChild;
    for (const n of placed) {
      while (ref && (isGone(ref) || isCode(ref) || isUI(ref))) ref = ref.nextSibling;
      if (n === ref) { ref = ref.nextSibling; continue; }
      from.insertBefore(n, ref);
      if (n.__isNew) { delete n.__isNew; enter(n, ctx); }
    }
  }

  /* morph `el`'s children to match `html` (a string or an element). Returns how much changed. */
  EHS.morph = function (el, html, opts) {
    if (!el) return 0;
    let to = html;
    if (typeof html === "string") {
      const tpl = document.createElement("template");
      tpl.innerHTML = el.tagName === "TBODY" ? "<table><tbody>" + html + "</tbody></table>" : html;
      to = el.tagName === "TBODY" ? tpl.content.querySelector("tbody") : tpl.content;
    }
    const ctx = { root: el, animate: !(opts && opts.animate === false) && el.__morphed === true, changed: 0, added: 0, removed: 0 };
    const sel = window.getSelection && getSelection();
    if (sel && !sel.isCollapsed && el.contains(sel.anchorNode) && !(opts && opts.force)) return 0;   // they are copying something
    morphChildren(el, to, ctx);
    el.__morphed = true;
    return ctx.changed;
  };

  /* draw a JS-rendered list: the first time plainly, then as a morph so nothing jumps */
  const IH = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML");
  EHS.paint = function (el, html, opts) {
    if (!el) return el;
    html = html == null ? "" : String(html);
    if (!el.__morphed || (opts && opts.fresh)) { IH.set.call(el, html); el.__morphed = true; el.__painted = html; return el; }
    if (el.__painted === html) return el;                    // the same data again: touch nothing
    const sel = window.getSelection && getSelection();
    if (sel && !sel.isCollapsed && el.contains(sel.anchorNode)) return el;   // they are copying something
    EHS.morph(el, html); el.__painted = html;
    return el;
  };
  /* the next draw of el is a plain one (the person navigated: a new folder, a new search — nothing to animate) */
  EHS.paint.fresh = (el) => { if (el) el.__morphed = false; return el; };

  /* make el.innerHTML = "…" morph from now on: pages drawn by JS keep their code and gain live updates
     (EHS.paintable("#rows, #cards") or an element / a list of elements) */
  EHS.paintable = function (els) {
    const list = typeof els === "string" ? document.querySelectorAll(els) : els && els.length != null && !els.nodeType ? els : [els];
    [...list].forEach((el) => {
      if (!el || el.__paintable) return;
      el.__paintable = true;
      Object.defineProperty(el, "innerHTML", { configurable: true,
        get() { return IH.get.call(el); }, set(v) { EHS.paint(el, v); } });
    });
    return list;
  };

  /* ================================================================ polling */
  const live = (EHS.live = { listeners: {}, jobs: [], state: "idle", last: 0, fails: 0, paused: false, timer: null,
    busy: false, stopped: false, started: false });
  try { live.paused = localStorage.getItem("ehs.live.paused") === "1"; } catch (e) {}

  // a pause only holds where its button is shown: pages without live content keep the top bar fresh
  const paused = () => live.paused && !!btn;

  live.on = (key, fn) => { (live.listeners[key] = live.listeners[key] || []).push(fn); return live; };
  const emit = (key, el) => {
    (live.listeners[key] || []).concat(live.listeners["*"] || []).forEach((fn) => { try { fn(el, key); } catch (e) { console.error(e); } });
    document.dispatchEvent(new CustomEvent("ehs:live", { detail: { key, el } }));
  };

  /* a region polls unless the server marked it final (data-live-off) or its switch is off (data-live-when="#live") */
  const enabled = (r) => {
    if (r.hasAttribute("data-live-off")) return false;
    const w = r.getAttribute("data-live-when"); if (!w) return true;
    const sw = document.querySelector(w); return !sw || !!sw.checked;
  };
  const regions = () => [...document.querySelectorAll("[data-live]")].filter(enabled);
  const secsOf = (x) => Math.max(MIN_EVERY, (x.secs != null ? x.secs : parseFloat(x.getAttribute("data-live-every"))) || DEFAULT_EVERY);
  const pending = () => regions().concat(live.jobs);
  const content = () => regions().filter((r) => !r.hasAttribute("data-live-chrome")).concat(live.jobs.filter((j) => !j.chrome));
  const every = (list) => { const l = list || pending(); return (l.length ? Math.min(...l.map(secsOf)) : DEFAULT_EVERY) * 1000; };
  const isDue = (x, now) => !x.__liveAt || now - x.__liveAt >= secsOf(x) * 1000 - 400;   // each keeps its own pace
  const sig = (s) => s.replace(/name="csrfmiddlewaretoken" value="[^"]*"/g, "");   // a fresh token every render, same meaning

  /* run fn on the page's heartbeat (pauses with it, and while the tab is hidden): charts fed by JSON endpoints */
  live.every = (secs, fn, opts) => {
    const job = { secs, fn, chrome: !!(opts && opts.chrome), __liveAt: Date.now() };
    live.jobs.push(job);
    if (live.started) { if (!job.chrome) mountBadge(); schedule(); }
    const stop = () => { live.jobs = live.jobs.filter((j) => j !== job); };
    stop.job = job;
    return stop;
  };
  /* EHS.poll keeps its old signature, but now rides the heartbeat: first call at once, then on schedule */
  EHS.poll = (url, fn, ms, opts) => {
    const run = async () => {
      try { fn(await (await fetch(url, { headers: { "x-requested-with": "fetch" }, cache: "no-store", credentials: "same-origin" })).json()); }
      catch (e) {}
    };
    run();
    return live.every((ms || 5000) / 1000, run, opts);
  };

  function stick(el) {   // logs that follow their end: remember if we were at the bottom
    return [...el.querySelectorAll('[data-live-stick="bottom"]')].concat(el.matches('[data-live-stick="bottom"]') ? [el] : [])
      .map((s) => ({ s, at: s.scrollHeight - s.scrollTop - s.clientHeight < 24 }));
  }

  async function fetchGroup(src, list) {
    const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), TIMEOUT);
    let r;
    try {
      r = await fetch(src, { headers: { "X-EHS-Live": list.map((x) => x.getAttribute("data-live")).join(","), "x-requested-with": "live" },
        credentials: "same-origin", cache: "no-store", signal: ctl.signal });
    } finally { clearTimeout(t); }
    if (r.redirected && /^\/login\/?$/.test(new URL(r.url).pathname)) { const e = new Error("signed out"); e.auth = true; throw e; }
    if (!r.ok) { const e = new Error("HTTP " + r.status); e.status = r.status; throw e; }
    return new DOMParser().parseFromString(await r.text(), "text/html");
  }

  function apply(el, fresh) {
    const key = el.getAttribute("data-live");
    const s = sig(fresh.outerHTML);
    if (el.__liveSig === s) return false;                                            // nothing new: touch nothing
    const sel = window.getSelection && getSelection();
    if (sel && !sel.isCollapsed && el.contains(sel.anchorNode)) return false;        // someone is selecting a code to copy
    if (el.querySelector(".dropdown-menu.show")) return false;                       // an open menu would jump
    const sticks = stick(el);
    const ctx = { root: el, animate: true, changed: 0, added: 0, removed: 0 };
    syncAttrs(el, fresh, ctx);
    morphChildren(el, fresh, ctx);
    el.__liveSig = s;
    sticks.forEach(({ s: box, at }) => { if (at) box.scrollTop = box.scrollHeight; });
    if (ctx.changed) emit(key, el);
    return ctx.changed > 0;
  }

  live.refresh = async function (force) {
    clearTimeout(live.timer);
    if (live.stopped) return;
    if (live.busy) { schedule(); return; }
    if (!force && (paused() || document.hidden)) { badge(); return; }
    const now = Date.now();
    const jobs = live.jobs.filter((j) => force || isDue(j, now));
    jobs.forEach((j) => { j.__liveAt = now; try { j.fn(); } catch (e) { console.error(e); } });
    if (jobs.some((j) => !j.chrome)) { live.last = now; if (live.state === "idle") live.state = "live"; }
    const list = regions().filter((r) => force || isDue(r, now));
    if (!list.length) { badge(); schedule(); return; }
    live.busy = true; badge("sync");
    const groups = new Map();
    list.forEach((r) => { const src = r.getAttribute("data-live-src") || location.pathname + location.search;
      if (!groups.has(src)) groups.set(src, []); groups.get(src).push(r); });
    try {
      for (const [src, rs] of groups) {
        const doc = await fetchGroup(src, rs);
        rs.forEach((el) => {
          el.__liveAt = Date.now();
          const fresh = doc.querySelector(`[data-live="${CSS.escape(el.getAttribute("data-live"))}"]`);
          if (fresh) apply(el, fresh);
        });
      }
      live.fails = 0; live.last = Date.now(); live.state = "live";
    } catch (e) {
      if (e.auth) { live.state = "auth"; live.stopped = true; }
      else { live.fails++; live.state = "offline"; }
    } finally { live.busy = false; }
    badge(); schedule();
  };

  function schedule() {
    clearTimeout(live.timer);
    if (live.stopped || paused() || !pending().length) { badge(); return; }
    const base = every(), wait = live.fails ? Math.min(base * Math.pow(2, live.fails), MAX_BACKOFF) : base;
    live.next = Date.now() + wait;
    live.timer = setTimeout(() => live.refresh(), wait);
    ring(wait);
  }

  live.pause = (p) => {
    live.paused = p == null ? !live.paused : !!p;
    try { localStorage.setItem("ehs.live.paused", live.paused ? "1" : "0"); } catch (e) {}
    if (live.paused) { clearTimeout(live.timer); badge(); } else { live.refresh(true); beat(); }
  };

  /* ================================================================ pulse: "what changed" */
  const PULSE_EVERY = 3000;
  const pulse = (live.pulse = { seen: null, timer: null, off: false, busy: false, watchers: [] });
  const APP_OF = { system: "core", "": "core", m: "link", print: "printing" };
  const split = (t) => (t || "").split(",").map((x) => x.trim()).filter(Boolean);
  function regionTopics(r) {
    const t = r.getAttribute("data-live-topic");
    if (t === "none") return [];
    if (t) return split(t);
    if (r.hasAttribute("data-live-chrome")) return [];
    let src = r.getAttribute("data-live-src") || location.pathname;
    try { src = new URL(src, location.href).pathname; } catch (e) {}
    const seg = src.split("/")[1] || "";
    if (seg === "system" && src.startsWith("/system/updates")) return ["updates"];
    if (!seg) return [];                                    // the dashboard shows everything: its timer does it
    return [APP_OF[seg] || seg];
  }
  function wanted() {
    const set = new Set();
    regions().forEach((r) => regionTopics(r).forEach((t) => set.add(t)));
    pulse.watchers.forEach((w) => w.topics.forEach((t) => set.add(t)));
    return [...set].sort();
  }
  async function beat() {
    clearTimeout(pulse.timer);
    if (pulse.off || live.stopped) return;
    const topics = wanted();
    if (!topics.length || paused() || document.hidden || pulse.busy) { pulse.timer = setTimeout(beat, PULSE_EVERY); return; }
    pulse.busy = true;
    try {
      const r = await fetch("/account/live/pulse/?t=" + encodeURIComponent(topics.join(",")),
        { headers: { "x-requested-with": "live" }, credentials: "same-origin", cache: "no-store" });
      if (r.redirected || r.status === 403 || r.status === 404) { pulse.off = true; return; }   // signed out / public page: timers only
      if (r.ok) {
        const v = (await r.json()).v || {};
        const before = pulse.seen || {};
        const moved = new Set(Object.keys(v).filter((t) => t in before && before[t] !== v[t]));
        pulse.seen = Object.assign({}, before, v);
        if (moved.size) react(moved);
      }
    } catch (e) { /* the box is busy or away: the timers cover it */ }
    finally { pulse.busy = false; if (!pulse.off) pulse.timer = setTimeout(beat, PULSE_EVERY); }
  }
  function react(moved) {
    const now = Date.now(), hit = (ts) => ts.some((t) => moved.has(t));
    let due = false;
    regions().forEach((r) => {
      if (!hit(regionTopics(r))) return;
      const gap = Math.max(2000, secsOf(r) * 100);          // a busy table still refreshes at a calm pace
      if (!r.__liveAt || now - r.__liveAt >= gap) { r.__liveAt = 0; due = true; return; }
      if (r.__livePulse) return;                            // already waiting for its turn
      r.__livePulse = setTimeout(() => { r.__livePulse = null; r.__liveAt = 0; live.refresh(); }, gap - (now - r.__liveAt));
    });
    pulse.watchers.forEach((w) => { if (hit(w.topics)) w.kick(); });
    if (due) live.refresh();
  }

  /* pages drawn by JS: fn runs when one of its topics changes, and at least every opts.every seconds */
  live.watch = function (topics, fn, opts) {
    opts = opts || {};
    const w = { topics: Array.isArray(topics) ? topics : split(topics), id: opts.id, running: false, again: false, last: 0 };
    if (w.id) live.unwatch(w.id);
    w.run = async () => {
      if (w.running) { w.again = true; return; }
      w.running = true; w.last = Date.now();
      try { await fn(); } catch (e) { console.error(e); }
      finally {
        w.running = false;
        if (w.again) { w.again = false; setTimeout(w.run, 400); }
      }
    };
    w.kick = () => {
      const gap = Math.max(1500, (opts.gap || 0) * 1000);
      if (opts.skip && opts.skip()) return;                 // the person is busy (dragging, a dialog open)
      if (Date.now() - w.last < gap) { clearTimeout(w.t); w.t = setTimeout(w.kick, gap); return; }
      if (stop) stop.job.__liveAt = Date.now();           // the safety timer starts over
      w.run();
    };
    const stop = live.every(opts.every || 30, () => { if (!(opts.skip && opts.skip())) w.run(); });
    w.stop = () => { stop(); clearTimeout(w.t); pulse.watchers = pulse.watchers.filter((x) => x !== w); };
    pulse.watchers.push(w);
    // read the new topics' versions right away: a change between the page's first load and a later first
    // reading would otherwise be taken as the starting point and missed
    if (live.started && !pulse.busy && w.topics.some((t) => !(pulse.seen && t in pulse.seen))) beat();
    return w.stop;
  };
  live.unwatch = (id) => pulse.watchers.filter((w) => w.id === id).forEach((w) => w.stop());

  /* ================================================================ the heartbeat button */
  let btn;
  function badge(st) {
    if (!btn) return;
    const state = live.paused ? "paused" : st || (live.state === "idle" ? "live" : live.state);
    btn.className = "ehs-live is-" + state;
    btn.querySelector(".lbl").textContent = { live: "Live", sync: "Live", paused: "Paused", offline: "Reconnecting…", auth: "Signed out" }[state];
    const secs = Math.round(every(content()) / 1000);
    btn.title = state === "paused" ? "Live updates are paused. Click to turn them back on."
      : state === "auth" ? "Your session ended. Click to sign in again."
      : state === "offline" ? "The box did not answer. Trying again…"
      : `This page updates itself every ${secs} s${live.last ? " · last " + new Date(live.last).toLocaleTimeString() : ""}. Click to pause.`;
    btn.setAttribute("aria-pressed", live.paused ? "false" : "true");
  }
  function ring(ms) {
    if (!btn) return;
    const c = btn.querySelector(".prog"); if (!c) return;
    c.style.animation = "none"; void c.getBoundingClientRect();
    c.style.animation = `ehs-live-ring ${ms}ms linear forwards`;
  }
  function mountBadge() {
    const slot = document.getElementById("ehsLiveSlot"); if (!slot || btn || !content().length) return;
    btn = document.createElement("button"); btn.type = "button";
    btn.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><circle class="trk" cx="10" cy="10" r="8"/><circle class="prog" cx="10" cy="10" r="8"/></svg><span class="dot"></span><span class="lbl">Live</span>';
    btn.onclick = () => { if (live.state === "auth") location.href = "/login/?next=" + encodeURIComponent(location.pathname + location.search); else live.pause(); };
    slot.appendChild(btn); badge();
    if (live.timer) ring(Math.max(0, (live.next || Date.now()) - Date.now()));
  }

  /* ================================================================ start */
  function start() {
    live.started = true;
    // the page as served is the baseline: only what changes after this animates
    document.querySelectorAll("[data-live]").forEach((r) => { r.__liveSig = sig(r.outerHTML); r.__liveAt = Date.now(); });
    mountBadge();
    schedule();
    beat();
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) { clearTimeout(live.timer); return; }
      if (!pulse.busy) beat();
      if (!paused() && !live.stopped) { if (Date.now() - live.last > every() || live.fails) live.refresh(true); else schedule(); }
    });
    document.addEventListener("change", (e) => {   // a data-live-when switch was flipped
      if (e.target.matches && e.target.matches("input") && document.querySelector(`[data-live-when="#${CSS.escape(e.target.id || "")}"]`)) {
        if (e.target.checked) live.refresh(true); else schedule();
      }
    });
    window.addEventListener("online", () => { if (!paused() && !live.stopped) live.refresh(true); });
    window.addEventListener("pageshow", (e) => { if (e.persisted && !paused() && !live.stopped) live.refresh(true); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
