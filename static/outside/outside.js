/* System > Open from anywhere. The scene follows the door: closed, open, and somebody knocking. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id), esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  let S = JSON.parse($("ouState").textContent), got = Date.now(), known = new Set(), first = true;
  const hero = $("ouHero"), fur = window.EasyFur ? new window.EasyFur($("ouEasy"), { fur: "mint", shape: "fluffy", wear: "none", size: .62 }) : null;
  if (fur) { fur.start(); hero.addEventListener("pointermove", (e) => fur.look(e.pageX, e.pageY)); }
  const csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  async function ask(what, data) {
    const r = await fetch(`/system/outside/do/${what}/`, { method: "POST", headers: { "X-CSRFToken": csrf(), Accept: "application/json" }, body: new URLSearchParams(data || {}) });
    const j = await r.json().catch(() => ({ error: "The box did not answer." })); if (j.state) { S = j.state; got = Date.now(); draw(); } if (!r.ok) throw new Error(j.error || "It did not work."); return j;
  }
  const when = (iso) => { const s = (Date.now() - new Date(iso)) / 1000; return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`; };
  const day = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  function left() {
    if (!S.open || S.left == null) return ""; const s = Math.max(0, S.left - (Date.now() - got) / 1000);
    return s > 172800 ? `${Math.round(s / 86400)} days left` : s > 5400 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min left` : s > 90 ? `${Math.ceil(s / 60)} min left` : "closing soon";
  }
  function draw() {
    const was = hero.classList.contains("open"); hero.classList.toggle("open", S.open); $("ouClosed").hidden = S.open; $("ouIsOpen").hidden = !S.open;
    if (S.open) { $("ouUrl").textContent = S.url; $("ouLine").textContent = S.line ? "" : S.line_text || "The line to TapTap is being made. This takes a few seconds."; }
    $("ouLeft").textContent = left();
    if (fur && (first || was !== S.open)) { if (S.open) { fur.sleep(false); fur.mood("happy"); fur.act(first ? "wave" : "cheer"); } else { fur.mood("calm"); fur.sleep(true); } }
    const news = S.knocks.filter((k) => !known.has(k.id)); hero.classList.toggle("knock", !!S.knocks.length);
    if (news.length && fur) { fur.sleep(false); fur.mood("listen"); fur.act("hop"); } if (!S.knocks.length && known.size && fur) fur.mood("happy"); known = new Set(S.knocks.map((k) => k.id));
    const html = S.knocks.map((k) => `<div data-id="${esc(k.id)}"><p><b>${esc(k.name)} knocks</b>${esc(k.browser)}, from ${esc(k.ip)}. Which number do they see?</p>${k.choices.map((n) => `<button type="button" data-n="${n}">${n}</button>`).join("")}<button type="button" class="no">Not let in</button></div>`).join("");
    if ($("ouKnocks").dataset.h !== html) { $("ouKnocks").innerHTML = html; $("ouKnocks").dataset.h = html; }
    $("ouKeys").innerHTML = S.keys.map((k) => `<div class="ou-k${k.here ? " here" : ""}"><i class="bi ${/iPhone|Android|iPad/.test(k.browser) ? "bi-phone" : "bi-laptop"}"></i><div><b>${esc(k.name)}</b>${k.mine ? " (this browser)" : ""}<small>${k.here ? "here now" : k.last ? "last here " + when(k.last) : "not used yet"}${k.user ? ", as " + esc(k.user) : ""} · until ${day(k.until)}</small></div><button class="btn btn-sm btn-outline-danger" data-id="${esc(k.id)}">Take away</button></div>`).join("") || '<p class="ou-none">No key yet. Open the door, then make one for your phone.</p>';
    if ($("ouSpares")) $("ouSpares").textContent = S.spares ? `${S.spares} unused. Each opens the door once, from any browser.` : "Codes on paper, for the day your phone is gone.";
    $("ouBook").innerHTML = S.visits.map((v) => `<div${v.good ? "" : ' class="bad"'}><time>${when(v.at)}</time><span>${esc(v.text || v.what)}${v.ip ? ` <small>${esc(v.ip)}</small>` : ""}</span></div>`).join("") || '<p class="ou-none">Nobody came yet.</p>'; first = false;
  }
  const err = (e) => { const el = S.open ? $("ouLine") : $("ouNote"); el.textContent = e.message; if (fur) { fur.sleep(false); fur.mood("worried"); fur.act("shake"); } };
  async function busy(btn, f) { btn.disabled = true; try { return await f(); } catch (e) { err(e); } finally { btn.disabled = false; } }
  $("ouOpen").onsubmit = (e) => { e.preventDefault(); const f = e.target; $("ouNote").textContent = ""; if (fur) { fur.sleep(false); fur.mood("think"); } busy(f.querySelector("button"), async () => { await ask("open", new FormData(f)); f.reset(); }); };
  $("ouClose").onclick = (e) => busy(e.currentTarget, () => ask("close"));
  $("ouUrl").onclick = async () => { const u = S.url, b = $("ouUrl"); try { await navigator.clipboard.writeText(u); } catch (_) { const r = document.createRange(); r.selectNodeContents(b); getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand("copy"); } b.textContent = "Copied"; setTimeout(() => { b.textContent = S.url; }, 900); };
  const dlg = $("ouDlg"), show = (h) => { dlg.innerHTML = h; if (!dlg.open) dlg.showModal(); dlg.querySelectorAll("[data-x]").forEach((b) => (b.onclick = () => dlg.close())); };
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  $("ouKey").onclick = (e) => busy(e.currentTarget, async () => {
    const j = await ask("key"), n = S.keys.length, end = Date.now() + j.seconds * 1000;
    show(`<h3>Scan this with the phone</h3><p>It works once, for one browser. For a laptop, send it the link.</p><img src="${j.qr}" alt="QR code with the key"><p id="ouT"></p><div class="row1"><button class="btn btn-outline-primary" id="ouCp">Copy the link</button><button class="btn btn-light" data-x>Done</button></div>`);
    $("ouCp").onclick = async () => { try { await navigator.clipboard.writeText(j.link); $("ouCp").textContent = "Copied"; } catch (_) { prompt("The link", j.link); } };
    const t = setInterval(() => { if (!dlg.open || !$("ouT")) return clearInterval(t); if (S.keys.length > n) { clearInterval(t); show(`<h3>${esc(S.keys[0].name)} has a key</h3><p>It can open the door until ${day(S.keys[0].until)}.</p><div class="row1"><button class="btn btn-primary" data-x>Good</button></div>`); return; } const s = Math.max(0, Math.round((end - Date.now()) / 1000)); $("ouT").textContent = s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} left` : "Too late now. Make a new one."; }, 1000);
  });
  if ($("ouSpare")) $("ouSpare").onclick = (e) => busy(e.currentTarget, async () => { const j = await ask("spares"); show(`<h3>Spare keys</h3><p>Print or write them down now. They are not shown again, and older ones stopped.</p><ol>${j.spares.map((c) => `<li>${c}</li>`).join("")}</ol><div class="row1"><button class="btn btn-outline-primary" onclick="print()">Print</button><button class="btn btn-light" data-x>Done</button></div>`); });
  $("ouKeys").onclick = (e) => { const b = e.target.closest("button"); if (b) busy(b, () => ask("forget", { id: b.dataset.id })); };
  $("ouKnocks").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; const id = b.closest("[data-id]").dataset.id; busy(b, () => ask(b.dataset.n ? "yes" : "no", { id, number: b.dataset.n || "" })); };
  $("ouRules").onsubmit = (e) => { e.preventDefault(); const b = e.target.querySelector("button"); busy(b, async () => { await ask("rules", new FormData(e.target)); b.textContent = "Saved"; setTimeout(() => { b.textContent = "Save"; }, 1200); }); };
  draw(); setInterval(() => { $("ouLeft").textContent = left(); }, 5000);
  setInterval(async () => { if (document.hidden) return; try { const r = await fetch("/system/outside/live.json", { headers: { Accept: "application/json" } }); if (r.ok) { S = await r.json(); got = Date.now(); draw(); } } catch (_) { /* away for a moment */ } }, 3000);
})();
