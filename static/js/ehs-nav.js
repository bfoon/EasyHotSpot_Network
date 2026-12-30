/* EasyHotSpot menu search: find any page by its name, or by what it is for.

   Sidebar: type in "Find a page…" and the menu narrows as you type. Matching letters light up, empty groups fold
   away, and a page found by what it does rather than by its name shows why ("port forward"). ↑ ↓ choose,
   Enter opens it, Esc clears. Under the pages, the best tips from the manual for those words.

   Ctrl K (⌘ K on a Mac), from any page: the same search in a box in the middle of the screen, with the pages you
   pinned and the ones you opened last when you have typed nothing yet. Ctrl+Enter opens in a new tab.

   Pin a page: the star next to it in the menu (or Ctrl+P on a result). Pinned pages sit at the top of the menu.

   Typos are forgiven ("vouchres" finds Vouchers), and so are letters skipped ("dhl" finds DHCP leases). The words
   come from the manual: every tip says which pages it is about and the words people use for it (/help/nav/). */
(function () {
  "use strict";
  const EHS = (window.EHS = window.EHS || {});
  const nav = document.getElementById("ehsNav");
  const input = document.getElementById("navQ");
  if (!nav || !input) return;
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
  const stamp = (document.body.dataset.helpStamp || "0");
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const norm = (s) => String(s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/&/g, "and");
  const ls = {
    get(k, d) { try { const v = JSON.parse(localStorage.getItem(k)); return v == null ? d : v; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
  };
  const kbd = document.querySelector(".ehs-nav-kbd");
  if (kbd) kbd.textContent = isMac ? "⌘K" : "Ctrl K";

  /* ---------------------------------------------------------------- the pages */
  const items = [...nav.querySelectorAll(".ehs-nav-group a")].map((a) => {
    const group = a.closest(".ehs-nav-group").querySelector(".ehs-nav-title").textContent.trim();
    const lbl = a.querySelector(".lbl"), label = lbl.textContent.trim(), icon = (a.querySelector("i.bi") || {}).className || "bi bi-dot";
    const it = { a, lbl, label, group, icon, url: a.getAttribute("href"), n: norm(label), ng: norm(group), words: "", tips: [] };
    it.lw = it.n.split(/[^a-z0-9]+/).filter(Boolean);
    it.starts = []; { let i = 0; it.n.replace(/[a-z0-9]+/g, (m, off) => { it.starts.push(off); return m; }); }
    return it;
  });
  const byUrl = new Map(items.map((it) => [it.url, it]));

  // the manual's words for each page: fetched once per manual version, kept in the browser
  let index = null, loading = null;
  function loadIndex() {
    if (index || loading) return loading;
    const key = "ehs.nav.idx", cached = ls.get(key, null);
    if (cached && cached.stamp === stamp && cached.pages) { apply(cached.pages); return null; }
    loading = fetch("/help/nav/?s=" + encodeURIComponent(stamp), { credentials: "same-origin", headers: { "x-requested-with": "fetch" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d && d.pages) { ls.set(key, { stamp, pages: d.pages }); apply(d.pages); } })
      .catch(() => {})
      .finally(() => { loading = null; });
    return loading;
  }
  function apply(pages) {
    index = pages;
    items.forEach((it) => { const p = pages[it.url]; if (p) { it.words = norm(p.w); it.kw = it.words.split(" "); it.tips = p.t || []; } });
    if (input.value.trim()) run();
    if (pal && pal.open) palRun();
  }

  /* ---------------------------------------------------------------- matching */
  // one letter wrong, missing, extra or two swapped
  function near(a, b) {
    if (Math.abs(a.length - b.length) > 1) return false;
    let i = 0, j = 0, edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++edits > 1) return false;
      if (a[i + 1] === b[j] && a[i] === b[j + 1]) { i += 2; j += 2; continue; }   // swapped
      if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
    }
    return edits + (a.length - i) + (b.length - j) <= 1;
  }
  // letters in order, close together: "dhl" → "DHCP leases"
  function subseq(t, s) {
    const pos = []; let from = 0;
    for (const ch of t) { const k = s.indexOf(ch, from); if (k < 0) return null; pos.push(k); from = k + 1; }
    return pos[pos.length - 1] - pos[0] <= t.length * 3 + 6 ? pos : null;
  }
  function score(it, q) {
    const toks = norm(q).split(/\s+/).filter(Boolean);
    if (!toks.length) return null;
    let total = 0; const marks = []; let why = null;
    for (const t of toks) {
      let best = 0, mk = null, w = null;
      it.lw.forEach((lw, k) => {
        if (lw.startsWith(t)) { const sc = 14 + (k === 0 ? 4 : 0) + (lw === t ? 2 : 0); if (sc > best) { best = sc; mk = [it.starts[k], t.length]; } }
      });
      if (best < 9) { const k = it.n.indexOf(t); if (k >= 0 && t.length > 1) { best = 9; mk = [k, t.length]; } }
      if (best < 7 && t.length >= 2 && it.ng.split(/[^a-z0-9]+/).some((g) => g.startsWith(t))) { best = 7; mk = null; w = it.group; }
      if (best < 6 && t.length >= 2 && it.kw) {
        const k = it.kw.find((x) => x === t) || (t.length >= 3 ? it.kw.find((x) => x.startsWith(t)) : null);
        // words come in order of how much the page's tips are about them: earlier means more about this page
        if (k) { best = (k === t ? 6 : 5) - Math.min(1.5, it.kw.indexOf(k) / 40); mk = null; w = k; }
      }
      if (best < 5 && t.length >= 4) {                    // one letter off: "vouchres", "firwall"
        const k = it.lw.findIndex((lw) => near(t, lw) || (lw.length > t.length && near(t, lw.slice(0, t.length))));
        if (k >= 0) { best = 5; mk = [it.starts[k], Math.min(t.length, it.lw[k].length)]; }
        else if (it.kw) { const x = it.kw.find((x) => x.length >= 4 && near(t, x)); if (x) { best = 3; w = x; } }
      }
      if (best < 4 && t.length >= 2) {                     // letters in order: "dhl" → DHCP leases
        const p = subseq(t, it.n);
        if (p) { const loose = (p[p.length - 1] - p[0] + 1 - t.length) / t.length; best = Math.max(best, 4 - Math.min(3, loose * 2)); if (best > 1) mk = p.map((x) => [x, 1]); }
      }
      if (!best) return null;
      total += best;
      if (mk) { if (Array.isArray(mk[0])) marks.push(...mk); else marks.push(mk); }
      if (w && !mk) why = why ? why + " " + w : w;
    }
    const nq = norm(q).trim();
    if (it.n.startsWith(nq)) total += 12;
    if (it.n === nq) total += 10;
    if (pins.has(it.url)) total += 1.5;
    return { it, score: total, marks, why: why && why !== it.group ? why : null, viaGroup: why === it.group };
  }
  function search(q) {
    return items.map((it) => score(it, q)).filter(Boolean).sort((a, b) => b.score - a.score || a.it.label.localeCompare(b.it.label));
  }
  function lit(label, marks) {
    if (!marks || !marks.length) return esc(label);
    const on = new Array(label.length).fill(false);
    marks.forEach(([s, l]) => { for (let i = s; i < s + l && i < on.length; i++) on[i] = true; });
    let out = "", open = false;
    for (let i = 0; i < label.length; i++) {
      if (on[i] && !open) { out += "<mark>"; open = true; } else if (!on[i] && open) { out += "</mark>"; open = false; }
      out += esc(label[i]);
    }
    return out + (open ? "</mark>" : "");
  }

  /* ---------------------------------------------------------------- pins and recent pages */
  // the pages opened last (the one you're on is not "recent")
  const here = (() => { let best = null; items.forEach((it) => { const h = it.url;
    if (location.pathname === h || (h !== "/" && location.pathname.startsWith(h))) if (!best || h.length > best.url.length) best = it; }); return best; })();
  let recent = ls.get("ehs.nav.recent", []).filter((u) => byUrl.has(u));
  if (here) { recent = [here.url].concat(recent.filter((u) => u !== here.url)).slice(0, 8); ls.set("ehs.nav.recent", recent); }


  const pins = new Set(ls.get("ehs.nav.pins", []).filter((u) => byUrl.has(u)));
  const pinBox = document.createElement("div");
  pinBox.className = "ehs-nav-group ehs-nav-pins"; pinBox.setAttribute("data-ehs-pins", "");
  nav.insertBefore(pinBox, nav.firstChild);
  function drawPins() {
    pinBox.hidden = !pins.size;
    pinBox.innerHTML = '<div class="ehs-nav-title"><i class="bi bi-star-fill"></i> Pinned</div>' + [...pins].map((u) => {
      const it = byUrl.get(u);
      return `<a href="${esc(u)}" data-pinned class="${it === here ? "active" : ""}"><i class="${esc(it.icon)}"></i><span class="lbl">${esc(it.label)}</span></a>`;
    }).join("");
    items.forEach((it) => it.a.classList.toggle("is-pinned", pins.has(it.url)));
    addStars(pinBox.querySelectorAll("a"));
  }
  function togglePin(url) {
    if (pins.has(url)) pins.delete(url); else pins.add(url);
    ls.set("ehs.nav.pins", [...pins]); drawPins();
    if (input.value.trim()) run();
  }
  function addStars(list) {
    list.forEach((a) => {
      if (a.querySelector(".ehs-nav-star")) return;
      const b = document.createElement("button");
      b.type = "button"; b.className = "ehs-nav-star"; b.tabIndex = -1;
      const url = a.getAttribute("href"), on = pins.has(url);
      b.title = on ? "Unpin" : "Pin to the top of the menu"; b.setAttribute("aria-label", b.title);
      b.innerHTML = `<i class="bi bi-star${on ? "-fill" : ""}"></i>`;
      b.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); togglePin(url); refreshStars(); });
      a.appendChild(b);
    });
  }
  function refreshStars() {
    nav.querySelectorAll("a").forEach((a) => {
      const b = a.querySelector(".ehs-nav-star"); if (!b) return;
      const on = pins.has(a.getAttribute("href"));
      b.innerHTML = `<i class="bi bi-star${on ? "-fill" : ""}"></i>`; b.title = on ? "Unpin" : "Pin to the top of the menu";
    });
  }
  addStars(items.map((it) => it.a));
  drawPins();

  /* ---------------------------------------------------------------- the sidebar filter */
  const side = document.querySelector(".ehs-side");
  const more = document.createElement("div");
  more.className = "ehs-nav-more"; more.hidden = true;
  nav.appendChild(more);
  const head = document.createElement("div");
  head.className = "ehs-nav-count"; head.hidden = true; head.setAttribute("aria-live", "polite");
  nav.insertBefore(head, nav.firstChild);
  let shown = [], cur = -1, tipsCtl = null, tipsT = null, saveScroll = 0;

  function run() {
    const q = input.value.trim();
    nav.classList.toggle("is-finding", !!q);
    if (!q) {
      items.forEach((it) => { it.a.hidden = false; it.lbl.innerHTML = esc(it.label); it.a.classList.remove("kb"); dropWhy(it); it.a.style.order = ""; });
      nav.querySelectorAll(".ehs-nav-group").forEach((g) => { g.hidden = g === pinBox ? !pins.size : false; g.style.order = ""; });
      more.hidden = true; head.hidden = true; shown = []; cur = -1;
      if (side) side.scrollTop = saveScroll;
      return;
    }
    const res = search(q), hit = new Map(res.map((r) => [r.it, r]));
    items.forEach((it) => {
      const r = hit.get(it);
      it.a.hidden = !r; it.a.classList.remove("kb");
      it.lbl.innerHTML = r ? lit(it.label, r.marks) : esc(it.label);
      dropWhy(it);
      if (r && r.why) it.a.insertAdjacentHTML("beforeend", `<small class="ehs-nav-why" title="Found by what this page is for">${esc(r.why)}</small>`);
    });
    nav.querySelectorAll(".ehs-nav-group").forEach((g) => { g.hidden = g === pinBox || ![...g.querySelectorAll("a")].some((a) => !a.hidden); });
    // best first: groups by their best page, pages by how well they match (the menu order comes back on Esc)
    const rank = new Map(); res.forEach((r, i) => { r.it.a.style.order = i; const g = r.it.a.closest(".ehs-nav-group"); if (!rank.has(g)) rank.set(g, rank.size); });
    nav.querySelectorAll(".ehs-nav-group").forEach((g) => { g.style.order = rank.has(g) ? rank.get(g) : 900; });
    shown = res.map((r) => r.it.a).sort((a, b) => rank.get(a.closest(".ehs-nav-group")) - rank.get(b.closest(".ehs-nav-group")) || a.style.order - b.style.order);
    cur = shown.length ? 0 : -1;
    mark();
    head.hidden = false;
    head.innerHTML = res.length ? `${res.length} page${res.length === 1 ? "" : "s"} · <kbd>↵</kbd> opens <b>${esc(shown[0].querySelector(".lbl").textContent)}</b>`
      : `<i class="bi bi-compass"></i> No page called “${esc(q)}”.`;
    more.hidden = false;
    more.innerHTML = `<div class="ehs-nav-tips" data-tips></div><a class="ehs-nav-manual" href="/help/?q=${encodeURIComponent(q)}"><i class="bi bi-book"></i> Search the manual for “${esc(q)}”</a>`;
    clearTimeout(tipsT); tipsT = setTimeout(() => manualTips(q, more.querySelector("[data-tips]"), 3), 180);
    loadIndex();
  }
  function dropWhy(it) { const w = it.a.querySelector(".ehs-nav-why"); if (w) w.remove(); }
  function mark() {
    shown.forEach((a, i) => a.classList.toggle("kb", i === cur));
    const a = shown[cur]; if (a) a.scrollIntoView({ block: "nearest" });
  }
  function manualTips(q, box, n) {
    if (!box || q.length < 2) return;
    if (tipsCtl) tipsCtl.abort();
    tipsCtl = window.AbortController ? new AbortController() : null;
    fetch("/help/search/?limit=" + (n + 2) + "&q=" + encodeURIComponent(q), { credentials: "same-origin", signal: tipsCtl ? tipsCtl.signal : undefined })
      .then((r) => r.json())
      .then((d) => {
        if (!box.isConnected) return;
        const res = (d.results || []).filter((x) => !/^what.s new$/i.test(x.chapter)).slice(0, n);   // release notes are not how-tos
        box.innerHTML = res.length ? '<div class="ehs-nav-title">In the manual</div>' + res.map((x) =>
          `<a href="${esc(x.url)}" class="ehs-nav-tip"><i class="bi bi-lightbulb"></i><span><b>${esc(x.title)}</b><small>${esc(x.chapter)}</small></span></a>`).join("") : "";
      }).catch(() => {});
  }
  input.addEventListener("focus", () => { if (!input.value) saveScroll = side ? side.scrollTop : 0; loadIndex(); });
  input.addEventListener("input", run);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!shown.length) return;
      e.preventDefault(); cur = (cur + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length; mark();
    } else if (e.key === "Enter") {
      const a = shown[cur]; if (!a) return;
      e.preventDefault(); go(a.getAttribute("href"), e.ctrlKey || e.metaKey);
    } else if (e.key === "Escape") {
      if (input.value) { input.value = ""; run(); } else input.blur();
    }
  });
  function go(url, newTab) {
    if (newTab) { window.open(url, "_blank"); return; }
    location.href = url;
  }

  /* ---------------------------------------------------------------- Ctrl K: find anything from anywhere */
  let pal = null;
  function buildPal() {
    pal = document.createElement("div");
    pal.className = "ehs-pal"; pal.hidden = true;
    pal.setAttribute("role", "dialog"); pal.setAttribute("aria-modal", "true"); pal.setAttribute("aria-label", "Find a page");
    pal.innerHTML = `<div class="ehs-pal-box">
      <div class="ehs-pal-in"><i class="bi bi-search"></i><input type="search" placeholder="Where to? A page, a router, a voucher, a file…" autocomplete="off" spellcheck="false" aria-label="Find a page"><kbd>Esc</kbd></div>
      <div class="ehs-pal-list" role="listbox"></div>
      <div class="ehs-pal-foot"><span><kbd>↑</kbd><kbd>↓</kbd> choose</span><span><kbd>↵</kbd> open</span><span><kbd>${isMac ? "⌘" : "Ctrl"}</kbd><kbd>↵</kbd> new tab</span><span><kbd>${isMac ? "⌘" : "Ctrl"}</kbd><kbd>P</kbd> pin</span><span class="ms-auto">words come from the manual</span></div>
    </div>`;
    document.body.appendChild(pal);
    pal.q = pal.querySelector("input"); pal.list = pal.querySelector(".ehs-pal-list");
    pal.addEventListener("mousedown", (e) => { if (e.target === pal) closePal(); });
    pal.q.addEventListener("input", palRun);
    pal.q.addEventListener("keydown", (e) => {
      const opts = [...pal.list.querySelectorAll("[data-go]")];
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault(); if (!opts.length) return;
        pal.cur = (pal.cur + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length; palMark();
      } else if (e.key === "Enter") {
        const o = opts[pal.cur]; if (!o) return; e.preventDefault();
        closePal(); go(o.dataset.go, e.ctrlKey || e.metaKey);
      } else if (e.key === "Escape") { e.preventDefault(); closePal(); }
      else if ((e.key === "p" || e.key === "P") && (e.ctrlKey || e.metaKey)) {
        const o = opts[pal.cur]; e.preventDefault();
        if (o && byUrl.has(o.dataset.go)) { togglePin(o.dataset.go); refreshStars(); palRun(); }
      } else if (e.key === "Tab") e.preventDefault();
    });
    pal.list.addEventListener("mousemove", (e) => {
      const o = e.target.closest("[data-go]"); if (!o) return;
      const opts = [...pal.list.querySelectorAll("[data-go]")], i = opts.indexOf(o);
      if (i !== pal.cur) { pal.cur = i; palMark(false); }
    });
    pal.list.addEventListener("click", (e) => {
      const pin = e.target.closest("[data-pin]");
      if (pin) { e.preventDefault(); togglePin(pin.dataset.pin); refreshStars(); palRun(); pal.q.focus(); return; }
      const o = e.target.closest("[data-go]"); if (!o) return;
      e.preventDefault(); closePal(); go(o.dataset.go, e.ctrlKey || e.metaKey);
    });
  }
  function row(it, r, extra) {
    const star = pins.has(it.url);
    return `<a class="ehs-pal-item${it === here ? " here" : ""}" data-go="${esc(it.url)}" href="${esc(it.url)}" role="option">
      <i class="${esc(it.icon)} ico"></i><span class="t"><b>${r ? lit(it.label, r.marks) : esc(it.label)}</b><small>${esc(it.group)}${it === here ? " · you are here" : ""}${r && r.why ? ` · <em>${esc(r.why)}</em>` : ""}</small></span>
      ${extra || ""}<button type="button" class="pin${star ? " on" : ""}" data-pin="${esc(it.url)}" title="${star ? "Unpin" : "Pin to the top of the menu"}" tabindex="-1"><i class="bi bi-star${star ? "-fill" : ""}"></i></button></a>`;
  }
  function palRun() {
    if (!pal) return;
    const q = pal.q.value.trim();
    let html = "";
    if (!q) {
      const p = [...pins].map((u) => byUrl.get(u)).filter(Boolean);
      const r = recent.map((u) => byUrl.get(u)).filter((it) => it && it !== here && !pins.has(it.url)).slice(0, 6);
      if (p.length) html += `<div class="ehs-pal-h"><i class="bi bi-star-fill"></i> Pinned</div>` + p.map((it) => row(it)).join("");
      if (r.length) html += `<div class="ehs-pal-h"><i class="bi bi-clock-history"></i> Opened lately</div>` + r.map((it) => row(it)).join("");
      if (!p.length && !r.length) html += `<div class="ehs-pal-empty">Type a page's name or what you want to do: <em>vouchers</em>, <em>port forward</em>, <em>backup</em>, <em>who is online</em>…</div>`;
      if (here && here.tips && here.tips.length) html += `<div class="ehs-pal-h"><i class="bi bi-lightbulb"></i> Tips for this page</div>` +
        here.tips.slice(0, 3).map((t) => `<a class="ehs-pal-item tip" data-go="${esc(t[1])}" href="${esc(t[1])}" role="option"><i class="bi bi-book ico"></i><span class="t"><b>${esc(t[0])}</b><small>Manual</small></span></a>`).join("");
    } else {
      const res = search(q).slice(0, 9);
      html += res.length ? `<div class="ehs-pal-h"><i class="bi bi-signpost-2"></i> Pages</div>` + res.map((r) => row(r.it, r)).join("")
        : `<div class="ehs-pal-empty">No page called “${esc(q)}”. Here is what the manual says:</div>`;
      html += `<div data-things></div><div data-tips></div><a class="ehs-pal-item tip" data-go="/help/?q=${encodeURIComponent(q)}" href="/help/?q=${encodeURIComponent(q)}" role="option"><i class="bi bi-search ico"></i><span class="t"><b>Search the manual for “${esc(q)}”</b><small>Every tip, every chapter</small></span></a>`;
    }
    pal.list.innerHTML = html;
    pal.cur = 0; palMark();
    if (q.length >= 2) {
      // what is called like that on the box: a router, a device, a voucher, a file… (Easy knows, /buddy/find.json)
      clearTimeout(pal.th);
      pal.th = setTimeout(() => {
        fetch("/buddy/find.json?q=" + encodeURIComponent(q), { credentials: "same-origin", headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : { hits: [] })).then((d) => {
          const box = pal.list.querySelector("[data-things]"); if (!box || pal.q.value.trim() !== q || !(d.hits || []).length) return;
          box.innerHTML = `<div class="ehs-pal-h"><i class="bi bi-box"></i> On this box</div>` + d.hits.map((h) => `<a class="ehs-pal-item tip" data-go="${esc(h.url)}" href="${esc(h.url)}" role="option"><i class="bi ${esc(h.icon)} ico"></i><span class="t"><b>${esc(h.name)}</b><small>${esc(h.kind)}: ${esc(h.say)}</small></span></a>`).join("");
          palMark(false);
        }).catch(() => {});
      }, 260);
      clearTimeout(pal.t);
      pal.t = setTimeout(() => {
        const box = pal.list.querySelector("[data-tips]"); if (!box) return;
        fetch("/help/search/?limit=6&q=" + encodeURIComponent(q), { credentials: "same-origin" }).then((r) => r.json()).then((d) => {
          if (!box.isConnected || pal.q.value.trim() !== q) return;
          const keep = pal.list.querySelectorAll("[data-go]")[pal.cur];
          const res = (d.results || []).filter((x) => !/^what.s new$/i.test(x.chapter)).slice(0, 4);
          box.innerHTML = res.length ? `<div class="ehs-pal-h"><i class="bi bi-lightbulb"></i> In the manual</div>` + res.map((x) =>
            `<a class="ehs-pal-item tip" data-go="${esc(x.url)}" href="${esc(x.url)}" role="option"><i class="bi bi-book ico"></i><span class="t"><b>${esc(x.title)}</b><small>${esc(x.chapter)}</small></span></a>`).join("") : "";
          const opts = [...pal.list.querySelectorAll("[data-go]")]; pal.cur = Math.max(0, opts.indexOf(keep)); palMark(false);
        }).catch(() => {});
      }, 160);
    }
  }
  function palMark(scroll) {
    const opts = [...pal.list.querySelectorAll("[data-go]")];
    opts.forEach((o, i) => { o.classList.toggle("act", i === pal.cur); o.setAttribute("aria-selected", i === pal.cur); });
    if (scroll !== false && opts[pal.cur]) opts[pal.cur].scrollIntoView({ block: "nearest" });
  }
  let lastFocus = null;
  function openPal(seed) {
    if (!pal) buildPal();
    lastFocus = document.activeElement;
    pal.hidden = false; pal.open = true; document.body.classList.add("ehs-pal-on");
    pal.q.value = seed || ""; palRun(); pal.q.focus(); pal.q.select();
    loadIndex();
  }
  function closePal() {
    if (!pal || !pal.open) return;
    pal.hidden = true; pal.open = false; document.body.classList.remove("ehs-pal-on");
    if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
  }
  document.addEventListener("keydown", (e) => {
    if ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey) && !e.altKey) {
      e.preventDefault();
      if (pal && pal.open) closePal(); else openPal(input.value.trim());
    }
  });
  if (kbd) { kbd.style.cursor = "pointer"; kbd.addEventListener("click", () => openPal(input.value.trim())); }

  EHS.nav = { open: openPal, close: closePal, search, pin: togglePin };
})();
