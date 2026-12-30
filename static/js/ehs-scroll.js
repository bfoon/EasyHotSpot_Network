/* EasyHotSpot scroll frames: every long list scrolls inside its own frame, on every page, by itself.

   A table, a list-group or a list with more than a dozen rows gets a frame, and so does any other stack of alike rows in
   a card (the failover log, a timeline) once it is taller than the frame. It gets a frame of about two thirds of the screen.
   The page stays short, so the cards below a long list are one flick away instead of two hundred rows down.

     · the table's header stays put while the rows scroll under it
     · a thin rail on the right marks rows worth seeing: red for alarms and failures, amber for warnings,
       green for rows that just arrived, blue for what the filter found. Click a mark to go to that row
     · "↑ 3 new" appears when live updates add rows you can't see; click it to see them
     · the bar under the frame says where you are ("41–60 of 230"), filters the rows as you type
       (press / with the pointer over a list; the matches light up), jumps to the top or the end,
       and "Show all" takes the frame away. Drag the grip to make the frame taller or shorter
     · the frame's height, "Show all" and the scroll position are remembered for each list on each page
     · live updates morph rows inside the frame (ehs-live.js sees through it); printing shows everything

   Attributes
     data-scroll              always frame this element (any element whose children are the rows)
     data-scroll="420"        …with this height in pixels
     data-scroll-rows="30"    frame it only from this many rows (default 12)
     data-noscroll            never frame this element, or anything inside it */
(function () {
  "use strict";
  const EHS = (window.EHS = window.EHS || {});
  const ROWS = 12;
  const CANDIDATES = "table, .list-group, ul, ol, [data-scroll], .ehs-card div, .ehs-card section";
  const SKIP = "[data-noscroll], .dropdown-menu, .nav, .navbar, .pagination, .breadcrumb, .ehs-side, .ehs-top, .offcanvas, " +
    ".modal, pre, .ehs-sc-foot, .ehs-sc-rail, .ehs-tip, .ea-tip, svg, .popover, .tooltip";
  const BAD = ".text-bg-danger, .bg-danger, .sev-critical, .sev-high, .st-down, .badge-st.st-down, .ehs-bad, [data-scroll-mark='bad']";
  const WARN = ".text-bg-warning, .sev-medium, .st-warn, .badge-st.st-warn, [data-scroll-mark='warn']";
  const frames = new Set();
  const page = location.pathname;
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem("ehs.sc:" + page + ":" + k) || "{}"); } catch (e) { return {}; } },
    set(k, v) { try { localStorage.setItem("ehs.sc:" + page + ":" + k, JSON.stringify(v)); } catch (e) {} },
    pos(k, v) { try { if (v == null) return +sessionStorage.getItem("ehs.scpos:" + page + ":" + k) || 0;
      sessionStorage.setItem("ehs.scpos:" + page + ":" + k, String(Math.round(v))); } catch (e) { return 0; } },
  };
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const N = (n) => n.toLocaleString();

  /* ---------------------------------------------------------------- which elements are long lists */
  function rowsOf(unit) {
    const el = unit.__list;
    if (el.tagName === "TABLE") {
      const out = [];
      for (const b of el.tBodies) for (const r of b.rows) out.push(r);
      return out;
    }
    return [...el.children].filter((c) => c.nodeType === 1 && !/^(SCRIPT|TEMPLATE)$/.test(c.tagName));
  }
  const listOf = (u) => (u.classList.contains("table-responsive") ? u.querySelector(":scope > table") : u);
  function count(el) {
    if (el.tagName === "TABLE") { let n = 0; for (const b of el.tBodies) n += b.rows.length; return n; }
    return el.children.length;
  }
  // inside something that already scrolls on its own (a chat thread, a side panel, a log): leave it alone
  function scrollsAlready(el) {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (p.classList.contains("ehs-sc-box")) return true;
      const cs = getComputedStyle(p);
      if (/(auto|scroll)/.test(cs.overflowY) && !p.classList.contains("table-responsive") && (cs.maxHeight !== "none" || p.style.height || cs.position === "fixed")) return true;
    }
    return false;
  }
  // rows built from plain boxes: at least a dozen of one kind, one under the other, taller than a frame
  function stack(el) {
    const n = el.childElementCount;
    if (n <= ROWS || n > 4000 || el.matches("form, .row, .btn-group, [contenteditable]") || el.closest("form, [contenteditable], [data-noscroll], canvas")) return false;
    const kids = [...el.children], shape = (k) => k.tagName;
    const most = kids.filter((k) => shape(k) === shape(kids[1])).length;
    if (most < n * .85 || el.offsetHeight < Math.max(420, innerHeight * .7)) return false;
    let down = 0;
    for (let i = 1; i < Math.min(n, 14); i++) if (kids[i].offsetTop >= kids[i - 1].offsetTop + kids[i - 1].offsetHeight - 3) down++;
    return down >= Math.min(n, 14) - 2 && /^(block|flow-root|grid|flex)$/.test(getComputedStyle(el).display);
  }
  function wanted(el) {
    if (el.__ehsFramed || el.closest(".ehs-sc")) return false;
    const forced = el.hasAttribute("data-scroll");
    if (!forced && (el.tagName === "DIV" || el.tagName === "SECTION") && !el.classList.contains("list-group")) {
      return !!el.closest(".ehs-content, [data-scroll-zone]") && !el.closest(SKIP) && stack(el) && !scrollsAlready(el);
    }
    if (!forced) {
      if (el.closest(SKIP)) return false;
      if (!el.closest(".ehs-content, [data-scroll-zone]")) return false;
      if ((el.tagName === "UL" || el.tagName === "OL") && !el.classList.contains("list-group") && !el.closest(".ehs-card, [data-scroll-zone]")) return false;
      if (el.tagName === "TABLE" && el.parentElement.closest("table")) return false;
    } else if (el.getAttribute("data-scroll") === "off") return false;
    const min = parseInt(el.getAttribute("data-scroll-rows"), 10) || ROWS;
    if (count(el) <= min) return false;
    return !scrollsAlready(el);
  }

  /* ---------------------------------------------------------------- building a frame */
  let seq = 0;
  function idFor(el) {
    const host = el.closest("[data-live]");
    const card = el.closest(".ehs-card");
    const hd = card && card.querySelector(":scope > .hd");
    const base = el.id || (host && host.getAttribute("data-live")) || (hd && hd.textContent.trim().slice(0, 40)) || el.tagName.toLowerCase();
    let id = base, n = 2;
    while ([...frames].some((f) => f.__id === id)) id = base + "#" + n++;
    return id;
  }

  function frame(list) {
    const resp = list.tagName === "TABLE" && list.parentElement.classList.contains("table-responsive") &&
      list.parentElement.children.length === 1 ? list.parentElement : null;
    const unit = resp || list;
    const w = document.createElement("div");
    w.className = "ehs-sc";
    w.setAttribute("data-ehs-wrap", "");
    w.__ehsWrap = unit; w.__id = idFor(list); w.__key = "sc" + ++seq;
    unit.__list = list; list.__ehsFramed = true;
    unit.parentNode.insertBefore(w, unit);
    let box;
    if (resp) { box = resp; box.classList.add("ehs-sc-box"); w.appendChild(box); }
    else { box = document.createElement("div"); box.className = "ehs-sc-box"; w.appendChild(box); box.appendChild(unit); }
    box.tabIndex = 0;
    box.__keepAttrs = new Set(["tabindex", "aria-label"]);
    box.setAttribute("aria-label", (list.getAttribute("aria-label") || "List") + " (scrolls)");
    const h = parseInt(list.getAttribute("data-scroll"), 10);
    if (h > 0) w.style.setProperty("--sc-h", h + "px");
    w.__box = box; w.__unit = unit;
    const ui = (html, cls, tag) => { const e = document.createElement(tag || "div"); e.className = cls; e.setAttribute("data-ehs-ui", ""); e.innerHTML = html; w.appendChild(e); return e; };
    w.__rail = ui("", "ehs-sc-rail");
    w.__new = ui("", "ehs-sc-new", "button"); w.__new.type = "button"; w.__new.hidden = true;
    w.__foot = ui(`
      <label class="ehs-sc-q"><i class="bi bi-funnel"></i><input type="search" placeholder="Filter" aria-label="Filter these rows" spellcheck="false"><kbd>/</kbd></label>
      <span class="ehs-sc-pos" aria-live="polite"></span>
      <span class="ehs-sc-btns">
        <button type="button" data-go="top" title="To the top"><i class="bi bi-chevron-bar-up"></i></button>
        <button type="button" data-go="end" title="To the end"><i class="bi bi-chevron-bar-down"></i></button>
        <button type="button" data-go="all" class="ehs-sc-all-btn"><i class="bi bi-arrows-expand"></i> <span>Show all</span></button>
      </span>
      <span class="ehs-sc-grip" title="Drag to resize · double-click for the usual height" aria-hidden="true"></span>`, "ehs-sc-foot");
    w.__q = w.__foot.querySelector("input");

    // remembered: height, "show all", where it was scrolled, the filter
    const st = store.get(w.__id);
    if (st.h) w.style.setProperty("--sc-h", st.h + "px");
    if (st.all) w.classList.add("ehs-sc-all");
    try { const q = sessionStorage.getItem("ehs.scq:" + page + ":" + w.__id); if (q) w.__q.value = q; } catch (e) {}

    wire(w);
    frames.add(w);
    refresh(w, true);
    const pos = store.pos(w.__id);
    if (pos && !w.classList.contains("ehs-sc-all")) box.scrollTop = pos;
    onScroll(w);
    return w;
  }

  /* ---------------------------------------------------------------- what the frame shows */
  const visibleRows = (w) => rowsOf(w.__unit).filter((r) => !r.classList.contains("ehs-sc-hide") && r.offsetParent !== null);

  function refresh(w, first) {
    const box = w.__box, rows = rowsOf(w.__unit);
    // a filter typed earlier also applies to rows that arrived since
    applyFilter(w, rows);
    const over = box.scrollHeight > box.clientHeight + 4;
    const big = rows.length > (parseInt(w.__unit.__list.getAttribute("data-scroll-rows"), 10) || ROWS);
    w.classList.toggle("ehs-sc-over", over);
    w.classList.toggle("ehs-sc-on", over || (big && w.classList.contains("ehs-sc-all")) || !!w.__q.value);
    w.__foot.querySelector(".ehs-sc-all-btn span").textContent = w.classList.contains("ehs-sc-all") ? "Fit" : "Show all";
    w.__foot.querySelector(".ehs-sc-all-btn i").className = "bi " + (w.classList.contains("ehs-sc-all") ? "bi-arrows-collapse" : "bi-arrows-expand");
    // rows that just arrived (live updates mark them ehs-live-new)
    if (!first) {
      const fresh = rows.filter((r) => r.classList.contains("ehs-live-new") && !r.__scSeen);
      fresh.forEach((r) => { r.__scSeen = Date.now(); });
      if (fresh.length) arrived(w, fresh);
    } else rows.forEach((r) => { r.__scSeen = 1; });
    marks(w);
    onScroll(w);
  }

  function applyFilter(w, rows) {
    const q = w.__q.value.trim().toLowerCase();
    const words = q.split(/\s+/).filter(Boolean);
    let shown = 0;
    rows.forEach((r) => {
      const hit = !words.length || (() => { const t = (r.__scText = r.textContent.toLowerCase()); return words.every((x) => t.includes(x)); })();
      r.classList.toggle("ehs-sc-hide", !hit);
      r.classList.toggle("ehs-sc-hit", !!words.length && hit);
      if (hit) shown++;
    });
    w.__shown = shown; w.__total = rows.length;
    w.classList.toggle("ehs-sc-filtering", !!words.length);
    w.classList.toggle("ehs-sc-none", !!words.length && !shown);
    highlight(w, words);
  }

  // the matching words light up, without touching the page's markup (CSS Custom Highlight API)
  const HL = window.CSS && CSS.highlights && window.Highlight ? new Highlight() : null;
  if (HL) CSS.highlights.set("ehs-sc-q", HL);
  function highlight(w, words) {
    if (!HL) return;
    (w.__ranges || []).forEach((r) => HL.delete(r));
    w.__ranges = [];
    if (!words.length) return;
    let budget = 600;
    for (const row of rowsOf(w.__unit)) {
      if (row.classList.contains("ehs-sc-hide")) continue;
      const tw = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
      for (let n = tw.nextNode(); n && budget > 0; n = tw.nextNode()) {
        const t = n.nodeValue.toLowerCase();
        for (const x of words) {
          for (let i = t.indexOf(x); i >= 0 && budget > 0; i = t.indexOf(x, i + x.length)) {
            const r = new Range(); r.setStart(n, i); r.setEnd(n, i + x.length); HL.add(r); w.__ranges.push(r); budget--;
          }
        }
      }
      if (budget <= 0) break;
    }
  }

  // the rail: where the rows worth seeing are
  function marks(w) {
    const box = w.__box, rail = w.__rail;
    if (!w.classList.contains("ehs-sc-over")) { rail.innerHTML = ""; return; }
    rail.style.top = box.offsetTop + "px"; rail.style.height = box.clientHeight + "px";
    rail.style.right = Math.max(0, box.offsetWidth - box.clientWidth) + 1 + "px";   // beside the scrollbar, not under it
    const H = box.scrollHeight, top = box.getBoundingClientRect().top - box.scrollTop;
    const q = w.classList.contains("ehs-sc-filtering");
    const out = [], now = Date.now();
    let n = 0;
    for (const r of rowsOf(w.__unit)) {
      if (r.classList.contains("ehs-sc-hide") || n > 160) continue;
      const kind = r.classList.contains("table-danger") || r.querySelector(BAD) ? "bad"
        : r.classList.contains("table-warning") || r.querySelector(WARN) ? "warn"
        : r.__scSeen > 1 && now - r.__scSeen < 20000 ? "new" : q ? "hit" : null;
      if (!kind) continue;
      const y = (r.getBoundingClientRect().top - top) / H;
      out.push(`<i class="${kind}" style="top:${(y * 100).toFixed(2)}%" data-row="${rowsOf(w.__unit).indexOf(r)}" title="${esc(r.textContent.trim().replace(/\s+/g, " ").slice(0, 80))}"></i>`);
      n++;
    }
    rail.innerHTML = out.join("");
  }

  function arrived(w, fresh) {
    const box = w.__box, b = box.getBoundingClientRect();
    const head = w.__unit.__list.tHead ? w.__unit.__list.tHead.offsetHeight : 0;
    const above = fresh.filter((r) => r.getBoundingClientRect().bottom < b.top + head + 4);
    const below = fresh.filter((r) => r.getBoundingClientRect().top > b.bottom - 4);
    const pick = above.length ? above : below;
    if (!pick.length) return;
    w.__newRows = pick;
    w.__new.innerHTML = `<i class="bi bi-arrow-${above.length ? "up" : "down"}"></i> ${pick.length} new`;
    w.__new.classList.toggle("down", !above.length);
    w.__new.style.top = above.length ? box.offsetTop + head + 8 + "px" : "";
    w.__new.style.bottom = above.length ? "" : w.offsetHeight - box.offsetTop - box.clientHeight + 10 + "px";
    w.__new.hidden = false;
    clearTimeout(w.__newT); w.__newT = setTimeout(() => { w.__new.hidden = true; }, 30000);
  }

  function goTo(w, row) {
    if (!row) return;
    const box = w.__box, b = box.getBoundingClientRect(), r = row.getBoundingClientRect();
    box.scrollTo({ top: box.scrollTop + r.top - b.top - (b.height - r.height) / 2, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    row.classList.remove("ehs-sc-glow"); void row.offsetWidth; row.classList.add("ehs-sc-glow");
    setTimeout(() => row.classList.remove("ehs-sc-glow"), 2200);
  }

  // where you are: "41–60 of 230", the header's shadow, the fade at the bottom
  function onScroll(w) {
    const box = w.__box, rows = visibleRows(w);
    const atTop = box.scrollTop < 2, atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 2;
    w.classList.toggle("ehs-sc-scrolled", !atTop);
    w.classList.toggle("ehs-sc-more", !atEnd && w.classList.contains("ehs-sc-over"));
    const pos = w.__foot.querySelector(".ehs-sc-pos");
    const total = w.__total || 0, shown = w.__shown ?? total;
    if (!rows.length) { pos.textContent = w.__q.value ? "Nothing matches" : ""; if (w.__new) w.__new.hidden = true; return; }
    const b = box.getBoundingClientRect();
    const head = w.__unit.__list.tHead ? w.__unit.__list.tHead.offsetHeight : 0;
    const find = (y) => { let lo = 0, hi = rows.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (rows[m].getBoundingClientRect().bottom <= y) lo = m + 1; else hi = m; } return lo; };
    const a = find(b.top + head + 2), z = Math.max(a, find(b.bottom - 2));
    const range = w.classList.contains("ehs-sc-over") ? `${N(a + 1)}–${N(Math.min(z + 1, rows.length))} of ` : "";
    pos.innerHTML = w.__q.value
      ? `${range}<b>${N(shown)}</b> match${shown === 1 ? "" : "es"} <span class="text-muted">· ${N(total)} rows</span>`
      : `${range}<b>${N(total)}</b> row${total === 1 ? "" : "s"}`;
    if (w.__new && !w.__new.hidden && w.__newRows) {
      // gone, filtered out or now in sight: the pill has done its job
      w.__newRows = w.__newRows.filter((r) => r.isConnected && !r.classList.contains("ehs-sc-hide"));
      if (!w.__newRows.length || w.__newRows.some((r) => { const rr = r.getBoundingClientRect(); return rr.bottom > b.top + head && rr.top < b.bottom; })) w.__new.hidden = true;
    }
  }

  /* ---------------------------------------------------------------- controls */
  function wire(w) {
    const box = w.__box;
    let raf = 0, save = 0;
    box.addEventListener("scroll", () => {
      if (!raf) raf = requestAnimationFrame(() => { raf = 0; onScroll(w); });
      clearTimeout(save); save = setTimeout(() => store.pos(w.__id, box.scrollTop), 250);
    }, { passive: true });
    w.__foot.addEventListener("click", (e) => {
      const b = e.target.closest("[data-go]"); if (!b) return;
      const go = b.dataset.go;
      if (go === "top") box.scrollTo({ top: 0, behavior: "smooth" });
      else if (go === "end") box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
      else if (go === "all") {
        const all = !w.classList.contains("ehs-sc-all");
        if (!all) { const r = w.getBoundingClientRect(); if (r.top < 0) window.scrollBy({ top: r.top - 80 }); }
        w.classList.toggle("ehs-sc-all", all);
        store.set(w.__id, Object.assign(store.get(w.__id), { all }));
        refresh(w);
      }
    });
    w.__q.addEventListener("input", () => {
      try { sessionStorage.setItem("ehs.scq:" + page + ":" + w.__id, w.__q.value); } catch (e) {}
      box.scrollTop = 0; refresh(w);
    });
    w.__q.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { w.__q.value = ""; w.__q.dispatchEvent(new Event("input")); box.focus({ preventScroll: true }); }
      if (e.key === "Enter") { e.preventDefault(); goTo(w, visibleRows(w)[0]); }
    });
    w.__rail.addEventListener("click", (e) => { const i = e.target.dataset && e.target.dataset.row; if (i != null) goTo(w, rowsOf(w.__unit)[+i]); });
    w.__new.addEventListener("click", () => { goTo(w, w.__newRows && w.__newRows[0]); w.__new.hidden = true; });
    box.addEventListener("keydown", (e) => {
      if (e.target !== box) return;
      if (e.key === "Home") { box.scrollTop = 0; e.preventDefault(); }
      if (e.key === "End") { box.scrollTop = box.scrollHeight; e.preventDefault(); }
    });
    // the grip: drag to resize, double-click for the usual height
    const grip = w.__foot.querySelector(".ehs-sc-grip");
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault(); grip.setPointerCapture(e.pointerId);
      const y0 = e.clientY, h0 = box.clientHeight;
      w.classList.add("ehs-sc-resizing"); w.classList.remove("ehs-sc-all");
      const move = (ev) => w.style.setProperty("--sc-h", Math.max(140, Math.round(h0 + ev.clientY - y0)) + "px");
      const up = () => { grip.removeEventListener("pointermove", move); w.classList.remove("ehs-sc-resizing");
        store.set(w.__id, Object.assign(store.get(w.__id), { h: box.clientHeight, all: false })); refresh(w); };
      grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up, { once: true });
    });
    grip.addEventListener("dblclick", () => { w.style.removeProperty("--sc-h"); const s = store.get(w.__id); delete s.h; store.set(w.__id, s); refresh(w); });
    w.addEventListener("pointerenter", () => { hovered = w; });
    w.addEventListener("pointerleave", () => { if (hovered === w) hovered = null; });
  }
  let hovered = null;
  // "/" filters the list under the pointer (or the one with the focus)
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
    const w = (document.activeElement && document.activeElement.closest && document.activeElement.closest(".ehs-sc.ehs-sc-on")) ||
      (hovered && hovered.classList.contains("ehs-sc-on") ? hovered : null);
    if (!w) return;
    e.preventDefault(); w.__q.focus(); w.__q.select();
  });

  /* ---------------------------------------------------------------- keeping up with the page */
  function scan(root) {
    for (const f of frames) if (!f.isConnected || !f.contains(f.__unit)) { frames.delete(f); (f.__ranges || []).forEach((r) => HL && HL.delete(r)); }
    const scope = root && root.querySelectorAll ? root : document;
    const found = [...scope.querySelectorAll(CANDIDATES)];
    if (scope.matches && scope.matches(CANDIDATES)) found.unshift(scope);
    found.forEach((el) => { try { if (wanted(el)) frame(el); } catch (e) { console.error(e); } });
  }
  let queued = false, dirty = new Set(), lastScan = 0;
  function later() {
    if (queued) return;
    queued = true;
    const wait = Math.max(0, 200 - (Date.now() - lastScan));
    setTimeout(() => requestAnimationFrame(() => {
      queued = false; lastScan = Date.now();
      const touched = dirty; dirty = new Set();
      scan(document);
      for (const f of frames) if (touched.has(f)) refresh(f);
    }), wait);
  }
  const mo = new MutationObserver((list) => {
    let any = false;
    for (const m of list) {
      const t = m.target.nodeType === 1 ? m.target : m.target.parentElement;
      if (!t || t.closest("[data-ehs-ui]")) continue;
      const f = t.closest(".ehs-sc");
      if (m.type !== "childList" && (!f || t === f)) continue;    // the frame's own classes, a ticking clock outside any frame
      if (f) dirty.add(f);
      any = true;
    }
    if (any || dirty.size) later();
  });
  let ro = null;
  function start() {
    scan(document);
    mo.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["class", "hidden", "style"] });
    if (window.ResizeObserver) {
      ro = new ResizeObserver(() => { for (const f of frames) dirty.add(f); later(); });
      ro.observe(document.body);
    }
    // a frame inside a tab or a collapsed card measures itself again when it is shown
    document.addEventListener("shown.bs.tab", () => { for (const f of frames) dirty.add(f); later(); });
    document.addEventListener("shown.bs.collapse", () => { for (const f of frames) dirty.add(f); later(); });
  }
  EHS.scroll = { scan, refresh: (w) => (w ? refresh(w) : frames.forEach((f) => refresh(f))), frames };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
