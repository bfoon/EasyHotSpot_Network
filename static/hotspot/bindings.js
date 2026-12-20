/* Hotspot › IP bindings — reads every place (this box, each router), merges them into one list with who made each
   binding and the time it has left, and makes, extends, pauses and ends them (/hotspot/bindings/…). */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const csrf = () => ($("[name=csrfmiddlewaretoken]") || {}).value || "";
  const PLACES = JSON.parse($("#ibPlaces").textContent || "[]");
  const KIND = {bypassed: "Free access", blocked: "Blocked", regular: "Regular", local: "Network only"};
  const KIND_ICON = {bypassed: "bi-door-open", blocked: "bi-slash-circle", regular: "bi-pin-map", local: "bi-hdd-network"};
  const MADE = {ehs: ["bi-hdd-network", "This box"], taptap: ["bi-cloud", "TapTap"], router: ["bi-router", "On the router"]};
  const data = {}, devCache = {};
  let fPlace = "", fWhat = "", q = "";

  function api(url, body) {
    return fetch(url, body === undefined ? {headers: {Accept: "application/json"}} : {method: "POST", body: JSON.stringify(body),
      headers: {"Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": csrf(), "X-Requested-With": "fetch"}})
      .then((r) => r.json().catch(() => ({ok: false, error: "The box answered " + r.status})));
  }
  function toast(text, bad) {
    let box = $("#ibToast");
    if (!box) { box = document.createElement("div"); box.id = "ibToast"; box.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:1080;display:flex;flex-direction:column;gap:8px;max-width:420px"; document.body.appendChild(box); }
    const t = document.createElement("div");
    t.className = "alert py-2 px-3 mb-0 shadow " + (bad ? "alert-danger" : "alert-success");
    t.innerHTML = `<i class="bi ${bad ? "bi-x-octagon" : "bi-check2-circle"}"></i> ${esc(text)}`;
    box.appendChild(t);
    setTimeout(() => t.remove(), bad ? 9000 : 5000);
  }

  // ---------------------------------------------------------------- time
  function left(b) {
    if (!b || !b.ends_at) return null;
    return Math.round((Date.parse(b.ends_at) - Date.now()) / 1000);
  }
  function span(s) {
    if (s <= 0) return "ending now";
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d) return `${d} day${d > 1 ? "s" : ""}${h ? " " + h + " h" : ""} left`;
    if (h) return `${h} h ${m} min left`;
    return `${m} min ${s % 60} s left`;
  }
  function timeCell(b) {
    if (!b) return '<div class="when text-muted">No end<div class="small">kept by whoever made it</div></div>';
    const s = left(b);
    let html = `<div class="ib-state ${b.state}">${esc(b.state_label)}</div>`;
    if (b.ends_at) {
      const frac = b.total ? Math.max(0, Math.min(1, s / b.total)) : 1;
      html += `<div class="when"><span class="left" data-ends="${esc(b.ends_at)}">${b.state === "ended" ? "ended" : span(s)}</span></div>` +
        `<div class="bar ${s < 3600 ? "late" : s < 86400 ? "soon" : ""}" data-bar="${esc(b.ends_at)}" data-total="${b.total || 0}"><i style="width:${(frac * 100).toFixed(1)}%"></i></div>`;
    }
    html += `<div class="small text-muted">${esc(b.when)}${b.at_end === "disable" && b.ends_at ? " · then switched off" : ""}${b.router_timer ? ' · <i class="bi bi-router" title="The router ends it by itself on time, even if the box is off"></i>' : ""}</div>`;
    if (b.error) html += `<div class="ib-err"><i class="bi bi-exclamation-triangle"></i> ${esc(b.error)}</div>`;
    return `<div class="ib-time">${html}</div>`;
  }
  setInterval(() => {
    $$("[data-ends]").forEach((el) => { const s = Math.round((Date.parse(el.dataset.ends) - Date.now()) / 1000); el.textContent = span(s); });
    $$("[data-bar]").forEach((el) => { const s = (Date.parse(el.dataset.bar) - Date.now()) / 1000, t = +el.dataset.total;
      if (t) el.firstChild.style.width = (Math.max(0, Math.min(1, s / t)) * 100).toFixed(1) + "%";
      el.className = "bar " + (s < 3600 ? "late" : s < 86400 ? "soon" : ""); });
  }, 1000);

  // ---------------------------------------------------------------- the list
  function items() {
    const out = [];
    PLACES.forEach((p) => {
      const d = data[p.key];
      if (!d) return;
      (d.rows || []).forEach((r) => out.push({place: p, row: r, b: r.binding}));
      (d.waiting || []).forEach((b) => out.push({place: p, row: null, b: b}));
    });
    return out;
  }
  // A comment as a name: TapTap's plain "TapTap" says nothing the badge doesn't; "TapTap-Studio:block:thief-phone" → "thief-phone".
  function nice(c) {
    c = String(c || "").trim();
    if (/^taptap$/i.test(c)) return "";
    if (/^TapTap-Studio:/i.test(c)) return c.split(":").pop().trim();
    return c.replace(/^EHS #[A-Z2-9]{8}\s*·?\s*/, "").split(" · ")[0];
  }
  // "MAC · address → to-address", without the part already shown as its name
  function addr(r, b, name) {
    const mac = r.mac || (b && b.mac) || "", ip = r.address || (b && b.address) || "", to = r.to_address || (b && b.to_address) || "";
    return esc([mac === name ? "" : mac, ip === name ? "" : ip].filter(Boolean).join(" · ")) + (to ? " → " + esc(to) : "");
  }
  function origin(it) { return it.row ? it.row.origin : (it.b ? it.b.source : "ehs"); }
  function keep(it) {
    if (fPlace && it.place.key !== fPlace) return false;
    const o = origin(it), b = it.b, s = left(b);
    if (fWhat === "ehs" && o !== "ehs") return false;
    if (fWhat === "taptap" && o !== "taptap") return false;
    if (fWhat === "router" && o !== "router") return false;
    if (fWhat === "timed" && !(b && b.ends_at)) return false;
    if (fWhat === "soon" && !(b && s !== null && s > 0 && s < 86400)) return false;
    if (q) {
      const hay = [b && b.name, it.row && it.row.comment, it.row ? it.row.mac : b && b.mac, it.row ? it.row.address : b && b.address].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }
  function acts(it) {
    const b = it.b, can = it.place.can_change;
    if (!can) return '<span class="small text-muted">watch-only</span>';
    if (!b) {
      if (!it.row || !KIND[it.row.type] || it.row.type === "local") return "";
      return `<button class="btn btn-sm btn-light" data-adopt="${esc(it.row.id)}" data-place="${esc(it.place.key)}"><i class="bi bi-hourglass-split"></i> Give it an end</button>`;
    }
    const id = esc(b.id), live = ["on", "off", "failed", "scheduled"].includes(b.state);
    return (live && b.ends_at ? `<button class="btn btn-sm btn-light" data-do="extend" data-d="1h" data-id="${id}" title="One hour more">+1 h</button>
        <button class="btn btn-sm btn-light" data-do="extend" data-d="1d" data-id="${id}" title="One day more">+1 day</button>` : "") +
      (b.state === "gone" ? `<button class="btn btn-sm btn-primary" data-do="put_back" data-id="${id}"><i class="bi bi-arrow-counterclockwise"></i> Put it back</button>` : "") +
      `<div class="dropdown d-inline-block"><button class="btn btn-sm btn-light" data-bs-toggle="dropdown"><i class="bi bi-three-dots"></i></button><div class="dropdown-menu dropdown-menu-end">
        <button class="dropdown-item" data-setend="${id}"><i class="bi bi-calendar-check"></i> ${b.ends_at ? "Change the end" : "Give it an end"}</button>
        ${b.ends_at ? `<button class="dropdown-item" data-do="set_end" data-id="${id}" data-none="1"><i class="bi bi-infinity"></i> No end</button>` : ""}
        ${["on", "off"].includes(b.state) ? `<button class="dropdown-item" data-do="pause" data-id="${id}"><i class="bi bi-pause-circle"></i> Pause (switch off)</button>` : ""}
        ${["paused", "failed"].includes(b.state) ? `<button class="dropdown-item" data-do="resume" data-id="${id}"><i class="bi bi-play-circle"></i> ${b.state === "failed" ? "Try again" : "Resume"}</button>` : ""}
        ${live || b.state === "paused" ? `<button class="dropdown-item" data-do="end" data-id="${id}"><i class="bi bi-stop-circle"></i> End it now</button>` : ""}
        <div class="dropdown-divider"></div>
        <button class="dropdown-item text-danger" data-do="forget" data-id="${id}"><i class="bi bi-trash"></i> ${b.source === "ehs" ? "Delete (and take it off)" : "Forget the end (leave it on the router)"}</button>
      </div></div>`;
  }
  function render() {
    const list = items().filter(keep);
    const tb = $("[data-rows]");
    const loading = PLACES.filter((p) => !data[p.key]).length;
    if (!list.length) {
      tb.innerHTML = `<tr><td colspan="6" class="text-center text-muted p-5">${loading ? '<span class="spinner-border spinner-border-sm"></span> Reading the routers…'
        : '<i class="bi bi-unlock fs-1 d-block mb-2"></i>No binding here. <a href="#" data-new>Make one</a> — for a guest, a staff phone, a printer.'}</td></tr>`;
    } else {
      tb.innerHTML = list.map((it) => {
        const r = it.row || {}, b = it.b, kind = r.type || (b && b.kind), o = origin(it);
        const name = (b && b.name) || nice(r.comment) || r.mac || r.address || "—";
        const off = r.disabled || (b && ["off", "paused", "scheduled", "ended"].includes(b.state));
        const madeBy = MADE[o] || MADE.router;
        const adopted = b && b.source !== "ehs" ? '<div class="small text-muted">end kept here</div>' : "";
        return `<tr class="${off ? "off" : ""} ${b && ["failed", "gone"].includes(b.state) ? "problem" : ""}">
          <td><b>${esc(name)}</b><div class="mono">${addr(r, b, name)}</div>
            ${r.comment && r.comment !== name && r.comment !== "TapTap" ? `<div class="small text-muted" title="Its comment on the router">${esc(r.comment)}</div>` : ""}</td>
          <td class="small">${esc(it.place.name)}</td>
          <td><span class="ib-kind ${esc(kind)}"><i class="bi ${KIND_ICON[kind] || "bi-question"}"></i> ${esc(KIND[kind] || kind)}</span>${r.disabled ? '<div class="small text-muted">switched off</div>' : ""}</td>
          <td><span class="ib-made ${o}"><i class="bi ${madeBy[0]}"></i> ${madeBy[1]}</span>${adopted}</td>
          <td>${timeCell(b)}</td>
          <td class="ib-acts">${acts(it)}</td></tr>`;
      }).join("");
    }
    counters();
    const errs = PLACES.filter((p) => data[p.key] && !data[p.key].ok);
    $("[data-foot]").innerHTML = `${list.length} shown` + (loading ? ` · reading ${loading} more…` : "") +
      errs.map((p) => ` · <span class="bad"><i class="bi bi-wifi-off"></i> ${esc(p.name)}: ${esc(data[p.key].error)}</span>`).join("") +
      ' · <span title="The box checks every minute: starts, daily hours, reminders and ends">checked by the box every minute</span>';
  }
  // The four counters at the top, from what the routers answered (the page drew them once from the box's records).
  function counters() {
    if (PLACES.some((p) => !data[p.key])) return;
    const kept = items().map((it) => it.b).filter(Boolean), n = (fn) => kept.filter(fn).length;
    const set = (k, v) => { const el = $(`[data-stat="${k}"]`); if (el) el.textContent = v; };
    set("on", n((b) => b.state === "on"));
    set("ending", n((b) => ["on", "off", "scheduled"].includes(b.state) && b.ends_at && left(b) > 0 && left(b) < 86400));
    set("later", n((b) => b.state === "scheduled"));
    const bad = n((b) => ["failed", "gone"].includes(b.state));
    set("problems", bad);
    const box = $('[data-stat-box="problems"]'); if (box) box.classList.toggle("bad", bad > 0);
  }
  function load(key) {
    const keys = key ? [key] : PLACES.map((p) => p.key);
    keys.forEach((k) => api(`/hotspot/bindings/place/${k}/`).then((d) => {
      data[k] = d;
      const dot = $(`[data-state="${k}"]`); if (dot) dot.className = "dot " + (d.ok ? "ok" : "bad");
      render();
    }));
    if (!keys.length) render();
  }

  $("[data-places]").addEventListener("click", (e) => {
    const b = e.target.closest("[data-place]"); if (!b) return;
    fPlace = b.dataset.place; $$("[data-place]", $("[data-places]")).forEach((x) => x.classList.toggle("on", x === b)); render();
  });
  $("[data-filters]").addEventListener("click", (e) => {
    const b = e.target.closest("[data-f]"); if (!b) return;
    fWhat = b.dataset.f; $$("[data-f]").forEach((x) => x.classList.toggle("on", x === b)); render();
  });
  $("[data-q]").addEventListener("input", (e) => { q = e.target.value.trim().toLowerCase(); render(); });

  function placeOf(id) {
    for (const p of PLACES) { const d = data[p.key]; if (!d) continue;
      if ((d.waiting || []).some((b) => b.id === id) || (d.rows || []).some((r) => r.binding && r.binding.id === id)) return p.key; }
    return "";
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-do]");
    if (a) {
      e.preventDefault();
      const act = a.dataset.do;
      if (act === "forget" && !confirm("Delete it?")) return;
      if (act === "end" && !confirm("End it now?")) return;
      const body = {action: act};
      if (a.dataset.d) body.duration = a.dataset.d;
      api(`/hotspot/bindings/${a.dataset.id}/do/`, body).then((r) => {
        if (!r.ok) return toast(r.error, true);
        toast({extend: "Extended", set_end: "No end now", pause: "Paused", resume: "Back on", end: "Ended", put_back: "Put back", forget: "Deleted"}[act] +
          (r.binding && r.binding.ends_at ? ` — ${r.binding.when}` : ""));
        load(placeOf(a.dataset.id) || null);
      });
      return;
    }
    const n = e.target.closest("[data-new]");
    if (n) { e.preventDefault(); openNew(); return; }
    const ad = e.target.closest("[data-adopt]");
    if (ad) { openEnd({adopt: ad.dataset.adopt, place: ad.dataset.place}); return; }
    const se = e.target.closest("[data-setend]");
    if (se) { openEnd({id: se.dataset.setend}); return; }
    const ag = e.target.closest("[data-again]");
    if (ag) api(`/hotspot/bindings/${ag.dataset.again}/do/`, {action: "extend", duration: "1h"}).then((r) => {
      if (!r.ok) return toast(r.error, true);
      toast("On again for 1 hour"); ag.closest("tr").remove(); load();
    });
  });

  // ---------------------------------------------------------------- a new binding
  const M = $("#ibNew"), modal = window.bootstrap ? new bootstrap.Modal(M) : null;
  const f = (n) => $(`[name="${n}"]`, M);
  const seg = (k) => ($(`[data-seg="${k}"] .on`, M) || {}).dataset.v;
  function setSeg(k, v) { $$(`[data-seg="${k}"] button`, M).forEach((b) => b.classList.toggle("on", b.dataset.v === v)); if (k === "time") showTime(); preview(); }
  function showTime() { const t = seg("time"); $$("[data-t]", M).forEach((x) => (x.hidden = x.dataset.t !== t)); }
  function dur() {
    const n = $("[data-dn]", M).value;
    if (n) return n + $("[data-du]", M).value;
    return (($("[data-dur] .on", M) || {}).dataset || {}).d || "3h";
  }
  function iso(v) { return v ? new Date(v).toISOString() : ""; }
  function localInput(d) { const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000); return z.toISOString().slice(0, 16); }
  function payload() {
    const t = seg("time"), d = {place: f("place").value, name: f("name").value.trim(), mac: f("mac").value.trim(), address: f("address").value.trim(),
      to_address: f("to_address").value.trim(), kind: seg("kind"), at_end: f("at_end").value, remind_minutes: f("remind_minutes").value};
    if (t === "for") d.duration = dur();
    if (t === "until") d.ends_at = iso(f("ends_at_until").value);
    if (t === "range") { d.starts_at = iso(f("starts_at").value); d.ends_at = iso(f("ends_at_range").value); }
    if ($("[data-hours]", M).checked) {
      d.time_from = f("time_from").value; d.time_to = f("time_to").value;
      d.days = $$("[data-days] input:checked", M).map((x) => +x.value);
    }
    return d;
  }
  function fmt(d) { return d.toLocaleString([], {weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}); }
  function preview() {
    const d = payload(), place = PLACES.find((p) => p.key === d.place) || {name: "?"};
    $$("[data-only-router]", M).forEach((x) => (x.hidden = d.place === "box"));
    if (d.place === "box" && d.kind === "regular") setSeg("kind", "bypassed");
    const what = {bypassed: "gets <b>free access</b> (no login)", blocked: "is <b>blocked</b>", regular: "keeps a <b>fixed address</b>"}[d.kind];
    let when = "with <b>no end</b>";
    const units = {m: 60e3, h: 3600e3, d: 864e5, w: 6048e5};
    if (d.duration) { const m = d.duration.match(/^(\d+(?:\.\d+)?)([mhdw])/); if (m) when = `for <b>${esc(m[1])} ${({m: "min", h: "h", d: "day(s)", w: "week(s)"})[m[2]]}</b> — until ${fmt(new Date(Date.now() + m[1] * units[m[2]]))}`; }
    if (d.ends_at && !d.starts_at) when = `until <b>${fmt(new Date(d.ends_at))}</b>`;
    if (d.starts_at && d.ends_at) when = `from <b>${fmt(new Date(d.starts_at))}</b> to <b>${fmt(new Date(d.ends_at))}</b>`;
    const hours = d.time_from ? `, only <b>${esc(d.time_from)}–${esc(d.time_to)}</b> on ${d.days.length === 7 || !d.days.length ? "every day" : d.days.map((x) => ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][x]).join(" ")}` : "";
    const ends = (d.duration || d.ends_at) ? ` Then it is ${d.at_end === "disable" ? "switched off" : "removed"}${d.place !== "box" ? " — the router does it by itself if the box is off" : ""}.` : "";
    $("[data-preview]", M).innerHTML = `<b>${esc(d.name || d.mac || d.address || "The device")}</b> ${what} on <b>${esc(place.name)}</b> ${when}${hours}.${ends}` +
      (d.place !== "box" ? `<div class="mt-1 small">On the router its comment reads <code>EHS #…${d.name ? " · " + esc(d.name) : ""}${d.time_from ? " · " + esc(d.time_from) + "–" + esc(d.time_to) : ""}${(d.duration || d.ends_at) ? " · until …" : ""}</code> — Winbox and TapTap show it too.</div>` : "");
  }
  function devices() {
    const key = f("place").value, box = $("[data-devs]", M);
    const draw = () => {
      const list = (devCache[key] || []).filter((x) => { const s = $("[data-dq]", M).value.toLowerCase(); return !s || (x.mac + x.address + x.name).toLowerCase().includes(s); });
      box.innerHTML = list.length ? list.slice(0, 80).map((x) => `<button type="button" data-dev="${esc(x.mac)}" data-ip="${esc(x.address)}" data-nm="${esc(x.name)}">
          <i class="bi bi-phone"></i><span><b>${esc(x.name || "—")}</b> <span class="m">${esc(x.mac)} ${esc(x.address)}</span></span><span class="w">${esc(x.where)}</span></button>`).join("")
        : '<div class="text-muted small p-2">No device seen here right now — type its MAC address below.</div>';
    };
    if (devCache[key]) return draw();
    box.innerHTML = '<div class="text-muted small p-2"><span class="spinner-border spinner-border-sm"></span> Asking the router…</div>';
    api(`/hotspot/bindings/place/${key}/devices/`).then((r) => { devCache[key] = r.ok ? r.devices : []; if (!r.ok) box.innerHTML = `<div class="text-danger small p-2">${esc(r.error)}</div>`; else draw(); });
  }
  function openNew(preset) {
    $("[data-nerr]", M).textContent = "";
    ["name", "mac", "address", "to_address"].forEach((n) => (f(n).value = ""));
    $("[data-dn]", M).value = "";
    const can = PLACES.filter((p) => p.can_change);
    f("place").value = (fPlace && can.some((p) => p.key === fPlace)) ? fPlace : (can[0] || {}).key || "";
    setSeg("kind", "bypassed"); setSeg("time", "for"); $("[data-hours]", M).checked = false; $("[data-hours-box]", M).hidden = true;
    const now = new Date(), later = new Date(now.getTime() + 864e5);
    f("ends_at_until").value = localInput(later); f("starts_at").value = localInput(new Date(now.getTime() + 3600e3)); f("ends_at_range").value = localInput(later);
    devices(); preview(); if (modal) modal.show();
    if (preset) applyPreset(preset);
  }
  function chip(box, d) { $$("button", box).forEach((b) => b.classList.toggle("on", b.dataset.d === d)); }
  function applyPreset(p) {
    $("[data-hours]", M).checked = false; $("[data-hours-box]", M).hidden = true; $("[data-dn]", M).value = "";
    if (p === "guest") { setSeg("kind", "bypassed"); setSeg("time", "for"); chip($("[data-dur]", M), "1d"); }
    if (p === "staff") { setSeg("kind", "bypassed"); setSeg("time", "none"); $("[data-hours]", M).checked = true; $("[data-hours-box]", M).hidden = false;
      f("time_from").value = "08:00"; f("time_to").value = "17:00"; $$("[data-days] input", M).forEach((x) => (x.checked = +x.value < 5)); }
    if (p === "event") { setSeg("kind", "bypassed"); setSeg("time", "range"); }
    if (p === "block") { setSeg("kind", "blocked"); setSeg("time", "for"); chip($("[data-dur]", M), "1h"); }
    if (p === "fixed") { const r = PLACES.find((x) => x.key !== "box" && x.can_change); if (r && f("place").value === "box") { f("place").value = r.key; devices(); }
      setSeg("kind", "regular"); setSeg("time", "none"); }
    preview();
  }
  M.addEventListener("click", (e) => {
    const s = e.target.closest("[data-seg] button"); if (s) { e.preventDefault(); setSeg(s.parentElement.dataset.seg, s.dataset.v); return; }
    const c = e.target.closest("[data-dur] button"); if (c) { e.preventDefault(); chip(c.parentElement, c.dataset.d); $("[data-dn]", M).value = ""; preview(); return; }
    const p = e.target.closest("[data-preset]"); if (p) { e.preventDefault(); applyPreset(p.dataset.preset); return; }
    const d = e.target.closest("[data-dev]");
    if (d) { e.preventDefault(); f("mac").value = d.dataset.dev; if (!f("address").value && seg("kind") === "regular") f("address").value = d.dataset.ip;
      if (!f("name").value) f("name").value = d.dataset.nm; $$("[data-dev]", M).forEach((x) => x.classList.toggle("on", x === d)); preview(); }
  });
  M.addEventListener("input", preview);
  M.addEventListener("change", (e) => { if (e.target === f("place")) devices(); preview(); });
  $("[data-hours]", M).addEventListener("change", (e) => { $("[data-hours-box]", M).hidden = !e.target.checked; preview(); });
  $("[data-dq]", M).addEventListener("input", devices);
  $("[data-save]", M).addEventListener("click", () => {
    const btn = $("[data-save]", M); btn.disabled = true; $("[data-nerr]", M).textContent = "";
    api("/hotspot/bindings/new/", payload()).then((r) => {
      btn.disabled = false;
      if (!r.ok) { $("[data-nerr]", M).textContent = r.error; return; }
      if (modal) modal.hide();
      const b = r.binding;
      toast(`${b.name || b.mac || b.address} — ${b.kind_label.toLowerCase()} on ${b.where}, ${b.when}` + (b.state === "failed" ? ` (not put on yet: ${b.error})` : ""), b.state === "failed");
      load(b.place);
    });
  });

  // ---------------------------------------------------------------- an end for one
  const E = $("#ibEnd"), emodal = window.bootstrap ? new bootstrap.Modal(E) : null;
  let endFor = null;
  function openEnd(o) {
    endFor = o; $("[data-eerr]", E).textContent = ""; $("[data-end-until]", E).value = "";
    chip($("[data-end-dur]", E), "1d");
    $("[data-end-atend]", E).hidden = !o.adopt;
    $("[data-end-title]", E).textContent = o.adopt ? "Give it an end" : "Change the end";
    $("[data-end-sub]", E).textContent = o.adopt ? "The box keeps the time and takes it off (or switches it off) when it comes. Its comment on the router is left as it is." : "";
    if (emodal) emodal.show();
  }
  E.addEventListener("click", (e) => { const c = e.target.closest("[data-end-dur] button"); if (c) { e.preventDefault(); chip(c.parentElement, c.dataset.d); $("[data-end-until]", E).value = ""; } });
  $("[data-end-save]", E).addEventListener("click", () => {
    const until = $("[data-end-until]", E).value, d = until ? {ends_at: iso(until)} : {duration: (($("[data-end-dur] .on", E) || {}).dataset || {}).d || "1d"};
    const go = endFor.adopt ? api(`/hotspot/bindings/place/${endFor.place}/adopt/`, Object.assign({row: endFor.adopt, at_end: $("[data-end-how]", E).value}, d))
      : api(`/hotspot/bindings/${endFor.id}/do/`, Object.assign({action: "set_end"}, d));
    go.then((r) => {
      if (!r.ok) { $("[data-eerr]", E).textContent = r.error; return; }
      if (emodal) emodal.hide();
      toast(`Ends ${r.binding.when.replace(/^.*until /, "")}`);
      load(endFor.place || placeOf(endFor.id) || null);
    });
  });

  load();
  setInterval(() => { if (!document.hidden && !$(".modal.show")) load(); }, 60000);
})();
