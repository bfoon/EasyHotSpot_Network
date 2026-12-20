/* Change plan: a live preview of what moves (GET /hotspot/plan-swap/preview/), then the change (POST). */
(function () {
  "use strict";
  const form = document.querySelector("[data-ps]");
  if (!form) return;
  const box = form.querySelector("[data-ps-preview]"), go = form.querySelector("[data-ps-go]");
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const val = (n) => (form.querySelector(`[name="${n}"]:checked`) || form.querySelector(`[name="${n}"][type=hidden]`) || {}).value || "";
  const money = (n) => Number(n || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
  let seq = 0, last = null;

  function draw(d) {
    last = d;
    if (!d.ok) { box.className = "ps-preview bad"; box.textContent = d.error || "Could not work it out."; go.disabled = true; return; }
    const parts = [];
    if (d.unused) parts.push(`<span class="pill"><i class="bi bi-ticket"></i> ${d.unused} not used yet</span>`);
    if (d.in_use) parts.push(`<span class="pill"><i class="bi bi-hourglass-split"></i> ${d.in_use} in use</span>`);
    if (d.repriced) parts.push(`<span class="pill"><i class="bi bi-tag"></i> ${d.repriced} new price</span>`);
    if (d.online) parts.push(`<span class="pill"><i class="bi bi-wifi"></i> ${d.online} online now get the new speed at once</span>`);
    let html = `<div class="big">${d.moved ? `${d.moved} voucher${d.moved === 1 ? "" : "s"} move to ${esc(d.to.name)}` : "Nothing would move"}</div>`;
    if (parts.length) html += `<div class="pills">${parts.join("")}</div>`;
    if (d.moved) html += `<div class="small">${esc(d.to.time)} · ${esc(d.to.speed)} · ${esc(d.to.data)} · ${d.to.devices} device${d.to.devices === 1 ? "" : "s"} · ${money(d.to.price)} each</div>`;
    if (d.value_before !== d.value_after) {
      const up = d.value_after > d.value_before;
      html += `<div class="money"><i class="bi bi-cash-stack"></i> Unsold stock ${money(d.value_before)} → <b class="${up ? "up" : "down"}">${money(d.value_after)}</b> (${up ? "+" : ""}${money(d.value_after - d.value_before)})</div>`;
    }
    if (d.samples && d.samples.length) {
      html += `<table><tr><td class="text-muted">In use</td><td class="text-muted">left now</td><td class="text-muted">after</td></tr>` +
        d.samples.map((s) => `<tr><td class="mono">${esc(s.code)}</td><td>${esc(s.now)}</td><td><b>${esc(s.after)}</b></td></tr>`).join("") + "</table>";
    }
    if (d.skipped_words && d.skipped_words.length)
      html += `<div class="skip"><i class="bi bi-dash-circle"></i> Left as they are: ${d.skipped_words.map((s) => `${s.n} ${esc(s.text)}`).join(" · ")}</div>`;
    box.className = "ps-preview" + (d.moved ? "" : " bad");
    box.innerHTML = html;
    go.disabled = !d.moved;
  }

  function refresh() {
    const to = val("to");
    if (!to) return;
    const n = ++seq;
    box.style.opacity = ".55";
    const q = new URLSearchParams(form.dataset.ps);
    q.set("to", to); q.set("in_use", val("in_use") || "stay");
    q.set("reprice", form.querySelector('[name="reprice"]').checked ? "1" : "0");
    fetch(`/hotspot/plan-swap/preview/?${q}`, {headers: {Accept: "application/json"}})
      .then((r) => r.json()).catch(() => ({ok: false, error: "The box did not answer."}))
      .then((d) => { if (n === seq) { box.style.opacity = ""; draw(d); } });
  }
  form.addEventListener("change", refresh);
  form.addEventListener("submit", (e) => {
    if (!last || !last.moved) { e.preventDefault(); return; }
    if (!confirm(`Move ${last.moved} voucher${last.moved === 1 ? "" : "s"} to ${last.to.name}?`)) e.preventDefault();
    else go.disabled = true;
  });
})();
