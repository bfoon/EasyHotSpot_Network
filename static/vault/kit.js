/* Small UI kit shared by Backup & recovery and Code & pipelines: API calls, dialogs, formatting. Needs Bootstrap. */
(function () {
  "use strict";
  const K = (window.EK = {});
  K.$ = (s, r) => (r || document).querySelector(s);
  K.$$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  K.esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  K.csrf = () => (window.EHS && EHS.csrf && EHS.csrf()) || (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] ||
    (K.$("input[name=csrfmiddlewaretoken]") || {}).value || "";
  K.api = function (base) {
    const req = async (method, path, body) => {
      const opt = { method, headers: { "X-CSRFToken": K.csrf(), Accept: "application/json" }, credentials: "same-origin" };
      if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
      let r;
      try { r = await fetch(path.startsWith("/") ? path : base + path, opt); } catch (e) { throw new Error("The box cannot be reached."); }
      let j = {};
      try { j = await r.json(); } catch (e) { /* not JSON */ }
      if (!r.ok) { const err = new Error(j.error || `The box answered ${r.status}.`); err.status = r.status; throw err; }
      return j;
    };
    return { get: (p) => req("GET", p), post: (p, b) => req("POST", p, b || {}), del: (p, b) => req("DELETE", p, b) };
  };
  K.size = function (b) {
    b = +b || 0; if (b < 1000) return b + " B";
    const u = ["KB", "MB", "GB", "TB", "PB"]; let i = -1;
    do { b /= 1000; i++; } while (b >= 1000 && i < u.length - 1);
    return (b >= 100 ? b.toFixed(0) : b >= 10 ? b.toFixed(1) : b.toFixed(2)) + " " + u[i];
  };
  K.when = (d) => { if (!d) return "—"; const x = new Date(typeof d === "number" ? d * 1000 : d), now = new Date();
    const t = x.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return (x.toDateString() === now.toDateString() ? "Today" : x.toLocaleDateString([], { day: "numeric", month: "short", year: x.getFullYear() === now.getFullYear() ? undefined : "numeric" })) + " " + t; };
  K.ago = function (d) {
    if (!d) return "never"; const s = (Date.now() - new Date(typeof d === "number" ? d * 1000 : d)) / 1000;
    if (s < 0) { const f = -s; return f < 3600 ? "in " + Math.round(f / 60) + " min" : f < 86400 ? "in " + Math.round(f / 3600) + " h" : K.when(d); }
    if (s < 45) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago"; if (s < 86400) return Math.round(s / 3600) + " h ago";
    if (s < 86400 * 14) return Math.round(s / 86400) + " days ago"; return K.when(d);
  };
  K.dur = (s) => { s = Math.round(+s || 0); return s < 60 ? s + " s" : s < 3600 ? Math.floor(s / 60) + " min " + (s % 60) + " s" : Math.floor(s / 3600) + " h " + Math.floor(s % 3600 / 60) + " min"; };
  K.toast = function (msg, kind) {
    let box = K.$("#ekToasts");
    if (!box) { box = document.createElement("div"); box.id = "ekToasts"; box.className = "toast-container position-fixed bottom-0 start-50 translate-middle-x p-3"; box.style.zIndex = 3000; document.body.appendChild(box); }
    const t = document.createElement("div");
    t.className = `toast align-items-center text-bg-${kind === "error" ? "danger" : "dark"} border-0 show`;
    t.innerHTML = `<div class="d-flex"><div class="toast-body">${K.esc(msg)}</div><button class="btn-close btn-close-white me-2 m-auto"></button></div>`;
    t.querySelector("button").onclick = () => t.remove();
    box.appendChild(t); setTimeout(() => t.remove(), kind === "error" ? 8000 : 3500);
  };
  K.fail = (e) => K.toast(e.message || String(e), "error");
  /* K.modal({title, body, ok, danger, size, onOk(el) -> may throw / return false to stay open, onShow(el)}) */
  K.modal = function ({ title, body, ok = "OK", cancel = "Cancel", danger, size, onOk, onShow }) {
    const el = document.createElement("div");
    el.className = "modal fade"; el.tabIndex = -1;
    el.innerHTML = `<div class="modal-dialog modal-dialog-centered modal-dialog-scrollable ${size ? "modal-" + size : ""}"><div class="modal-content" style="border-radius:18px">
      <div class="modal-header"><h5 class="modal-title">${title}</h5><button class="btn-close" data-bs-dismiss="modal"></button></div>
      <div class="modal-body">${body}</div>
      <div class="modal-footer">${cancel ? `<button class="btn btn-light" data-bs-dismiss="modal">${cancel}</button>` : ""}
      ${ok ? `<button class="btn ${danger ? "btn-danger" : "btn-dark"}" data-ok>${ok}</button>` : ""}</div></div></div>`;
    document.body.appendChild(el);
    const m = new bootstrap.Modal(el);
    el.addEventListener("hidden.bs.modal", () => { m.dispose(); el.remove(); });
    const btn = el.querySelector("[data-ok]");
    if (btn) btn.onclick = async () => {
      btn.disabled = true;
      try { const r = onOk ? await onOk(el) : true; if (r !== false) m.hide(); } catch (e) { K.fail(e); }
      btn.disabled = false;
    };
    m.show(); if (onShow) onShow(el, m);
    return { el, hide: () => m.hide() };
  };
  K.confirm = (title, text, ok, danger) => new Promise((res) => { let done = false;
    const x = K.modal({ title, body: `<p class="mb-0">${text}</p>`, ok: ok || "Yes", danger, onOk: () => { done = true; res(true); } });
    x.el.addEventListener("hidden.bs.modal", () => { if (!done) res(false); }); });
  K.val = (el, name) => { const i = el.querySelector(`[name="${name}"]`); return !i ? undefined : i.type === "checkbox" ? i.checked : i.value.trim(); };
  K.field = (label, name, value = "", attrs = "", hint = "") =>
    `<div class="mb-2"><label class="form-label small fw-semibold mb-1">${label}</label><input class="form-control" name="${name}" value="${K.esc(value)}" ${attrs}>${hint ? `<div class="form-text">${hint}</div>` : ""}</div>`;
  K.tabs = function (el, items, current) {
    el.innerHTML = items.map(([key, label, url, icon]) => `<a href="${url}" class="${key === current ? "on" : ""}"><i class="bi ${icon} me-1"></i>${label}</a>`).join("");
  };
  /* live pages: root morphs in place on every redraw (EHS.paintable) and fn() runs within seconds of a change on the
     box (EHS.live.watch on `topics`); never while a dialog is open or someone is typing in the page */
  K.live = function (root, topics, fn, opt) {
    if (!(window.EHS && EHS.live && EHS.live.watch) || !root) return null;
    EHS.paintable(root);
    const busy = () => {
      const a = document.activeElement;
      return !!document.querySelector(".modal.show") || !!(opt && opt.skip && opt.skip()) ||
        !!(a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.type !== "checkbox" && !a.readOnly);
    };
    return EHS.live.watch(topics, () => fn().catch(() => {}), Object.assign({ id: "kit-page", every: 30, gap: 3 }, opt, { skip: busy }));
  };
  K.pill = (s, text) => `<span class="vk-pill ${K.esc(s || "")}">${K.esc(text || s || "—")}</span>`;
  K.copy = (text) => navigator.clipboard ? navigator.clipboard.writeText(text).then(() => K.toast("Copied.")) : K.toast("Select it and copy.");
})();
