/* The bar over a file that is linked to Kura or Hanns: how it stands, and what can be done.
 *   KNOCK.bar(after, file, host)   host.changed() – the file has a new version · host.dark · host.flush() – save what is typed
 * In EasyOffice editors it starts by itself. */
(function () {
  "use strict";
  if (window.KNOCK) return;
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  const toast = (t, bad) => { if (window.OX) OX.toast(esc(t), bad ? "bad" : "ok"); else if (window.EHF) EHF.toast(esc(t), bad ? "error" : undefined); };
  async function call(id, body) {
    let r; try { r = await fetch(`/files/knock/api/file/${id}/`, { method: body ? "POST" : "GET", credentials: "same-origin", body: body ? JSON.stringify(body) : undefined, headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } }); } catch (e) { throw new Error("The box cannot be reached."); }
    const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.error || `Something went wrong (${r.status}).`); return d;
  }
  const ago = (t) => { if (!t) return ""; const s = Math.max(0, (Date.now() - new Date(t)) / 1000); return s < 50 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t).toLocaleDateString(); };
  const colOf = (s) => s.split("").reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0) - 1;

  // a small menu that closes on any press outside
  function menu(btn, items) {
    const old = document.querySelector(".kn-menu"); if (old) { old._shut(); if (old._btn === btn) return; }
    const m = document.createElement("div"); m.className = "kn-menu"; m._btn = btn;
    m.innerHTML = items.map((x, i) => (x === "-" ? "<hr>" : x.href ? `<a href="${esc(x.href)}" target="_blank" rel="noopener" data-i="${i}"><i class="bi ${x.icon}"></i>${esc(x.label)}</a>` : `<button type="button" data-i="${i}"><i class="bi ${x.icon}"></i>${esc(x.label)}</button>`)).join("");
    document.body.appendChild(m); const r = btn.getBoundingClientRect(); m.style.left = Math.max(6, Math.min(innerWidth - m.offsetWidth - 6, r.right - m.offsetWidth)) + "px"; m.style.top = Math.min(innerHeight - m.offsetHeight - 6, r.bottom + 5) + "px";
    const out = (e) => { if (e.type === "keydown" ? e.key === "Escape" : !m.contains(e.target) && !btn.contains(e.target)) { if (e.type === "keydown") e.stopPropagation(); m._shut(); } };
    m._shut = () => { m.remove(); ["pointerdown", "contextmenu", "wheel", "keydown"].forEach((t) => document.removeEventListener(t, out, true)); }; ["pointerdown", "contextmenu", "wheel", "keydown"].forEach((t) => document.addEventListener(t, out, true));
    m.onclick = (e) => { const b = e.target.closest("[data-i]"); if (!b) return; m._shut(); const x = items[+b.dataset.i]; if (x.on) x.on(); };
  }

  let now = null;                                              // the bar that is shown (one at a time)
  function bar(after, file, host) {
    if (now) now.stop();
    const el = document.createElement("div"); el.className = "kn-bar" + (host.dark ? " dark" : ""); el.hidden = true; after.after(el);
    let L = null, rev = file.version || file.rev || 0, busy = "", timer = 0, over = false, glow = true;
    const S = window.OXSHEET, kura = () => (L.kind === "deck" ? "Hanns" : "Kura");

    function draw() {
      if (!L) { el.hidden = true; return; }
      el.hidden = false; const n = L.news || {}, st = busy ? "busy" : L.state;
      let title, sub = L.note, acts = "";
      if (L.kind === "data") {
        const news = L.words;
        title = `Live from Kura: <b>${esc(L.title)}</b>${L.label ? ` · ${esc(L.label)}` : ""}`;
        if (st === "ok") sub = `${news ? `Last change: ${news}, ${ago(L.synced)}. ` : `Up to date. Taken ${ago(L.synced)}. `}Read-only: the answers in Kura cannot be changed from here.`;
        acts = `<button type="button" class="go" data-a="copy"><i class="bi bi-files"></i> Save a copy to work on</button>${L.can && /^pipeline/.test(L.what) ? '<button type="button" data-a="run"><i class="bi bi-play-fill"></i> Run the cleaning</button>' : ""}`;
      } else if (L.kind === "form") {
        title = `Questionnaire in Kura: <b>${esc(L.title)}</b>${L.version ? ` · version ${L.version}` : " · not published yet"}`;
        if (st === "ok") sub = L.note || `Saved in Kura ${ago(L.synced)}.`; if (st === "changed") sub = L.note || "Your changes are saved on the box, but not in Kura yet.";
      } else if (L.kind === "deck") {
        title = `Presentation in Hanns: <b>${esc(L.title)}</b>`; if (st === "ok") sub = L.note || `The same as in Hanns, ${ago(L.synced)}.`; if (st === "changed") sub = L.note || "Your changes are not in Hanns yet.";
      } else { title = `Feeds a cleaning pipeline in Kura: <b>${esc(L.code)}</b>`; if (st === "changed") sub = "The file changed. It goes to Kura by itself."; }
      if (L.kind !== "data" && L.can) {
        const next = L.kind === "form" ? (L.draft ? "Save to Kura as a draft" : `Save to Kura as version ${L.version + 1}`) : L.kind === "deck" ? "Send to Hanns" : "Send to Kura";
        if (st === "conflict") acts = `<button type="button" class="go" data-a="force">Keep mine</button><button type="button" data-a="theirs">Take the one from ${kura()}</button>`;
        else if (["changed", "problem"].includes(st) || (st === "error" && L.sent === false)) acts = `<button type="button" class="go" data-a="push"><i class="bi bi-cloud-arrow-up"></i> ${next}</button>`;
      }
      if (st === "error") { title = `<b>${esc(L.title)}</b>: no answer from ${kura()}`; sub = `${L.note} It is tried again by itself. This is how it was ${ago(L.synced)}.`; }
      if (st === "gone") { sub = `${L.note} The file here stays as it is.`; acts = '<button type="button" data-a="unlink">Make it an ordinary file</button>'; }
      if (busy) { sub = busy; acts = ""; }
      const iss = L.state === "problem" || (L.state === "ok" && L.kind === "form") ? n.issues || [] : [];
      el.innerHTML = `<span class="kn-dot ${st}"></span><div class="w" aria-live="polite">${title}<small>${esc(sub || "")}</small></div>${acts}<button type="button" data-a="more" title="More" aria-label="More"><i class="bi bi-three-dots"></i></button>` +
        (iss.length ? `<div class="kn-issues">${iss.slice(0, 40).map((x) => `<button type="button" class="${esc(x.level)}" data-cell="${esc(x.cell || "")}" data-sheet="${esc(x.sheet || "Questions")}"><b>${esc(x.cell || x.sheet || "")}</b>${esc(x.msg)}${x.fix ? ` <small>${esc(x.fix)}</small>` : ""}</button>`).join("")}</div>` : "");
      if (S && S.glow) S.glow("Data", glow && L.kind === "data" ? n.cells : null);
    }
    async function take(d) {
      L = d.link; if (!L) { stop(); el.remove(); return; }
      const newer = L.rev !== rev; const mine = newer && host.rev && host.rev() === L.rev; rev = L.rev; draw(); if (newer && !mine && host.changed) await host.changed(L);
    }
    async function act(a, more) {
      if (busy) return;
      if (a === "unlink" && !confirmTwice()) return; if (a === "theirs" && !confirmTwice("Press once more: your changes here become an older version of the file.")) return;
      busy = { push: `Sending to ${kura()}…`, force: `Sending to ${kura()}…`, pull: "Asking…", theirs: "Fetching…", run: "Kura is cleaning the data…", copy: "Making a copy…", version: "Fetching…" }[a] || "One moment…"; draw();
      try {
        if (host.flush && /push|force/.test(a)) await host.flush();
        const d = await call(file.id, Object.assign({ a }, more)); busy = "";
        if (a === "copy") { draw(); location.href = d.url; return; }
        if (d.link !== undefined) { await take(d); if (d.link && /push|force|run|pull|theirs/.test(a)) toast(d.link.state === "ok" ? d.link.note || "Done." : d.link.note, d.link.state !== "ok"); }
        return d;
      } catch (e) { busy = ""; draw(); toast(e.message, true); }
    }
    let sure = 0; const confirmTwice = (t) => { if (performance.now() - sure < 5000) { sure = 0; return true; } sure = performance.now(); toast(t || "Press once more. The file stays, but it no longer follows the other side."); return false; };
    async function versions() {
      const d = await act("versions"); if (!d) return; draw(); const btn = el.querySelector('[data-a="more"]');
      if (!d.versions.length) return toast("There are no older versions."); const deck = L.kind === "deck";
      menu(btn, d.versions.slice(0, 14).map((v) => ({ icon: v.current ? "bi-check2-circle" : "bi-clock-history", label: deck ? `${new Date(v.when).toLocaleString()} · ${v.slides} slides · ${v.note}` : `Version ${v.version}${v.current ? " (in use)" : ""} · ${new Date(v.when).toLocaleDateString()} · ${v.questions} questions · ${v.answers} answers`, on: () => act("version", { id: deck ? v.id : v.version }) })));
    }
    el.addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return; const a = b.dataset.a;
      if (b.dataset.cell !== undefined) { const m = /^([A-Z]+)(\d+)$/.exec(b.dataset.cell); if (m && S) S.go(b.dataset.sheet, colOf(m[1]), +m[2] - 1); return; }
      if (a !== "more") return act(a);
      if (!L.can) return menu(b, [{ icon: "bi-box-arrow-up-right", label: `Open in ${kura()}`, href: L.there }]);
      const it = [{ icon: "bi-arrow-repeat", label: "Look for news now", on: () => act("pull") }, { icon: "bi-box-arrow-up-right", label: `Open in ${kura()}`, href: L.there }];
      if (L.kind === "source") it.shift();
      if (L.kind === "data" && S) it.push({ icon: glow ? "bi-lightbulb-off" : "bi-lightbulb", label: glow ? "Do not mark what is new" : "Mark what is new", on: () => { glow = !glow; draw(); } });
      if (L.kind === "form" || L.kind === "deck") it.push({ icon: "bi-clock-history", label: `Versions in ${kura()}…`, on: versions });
      if (L.kind === "form") it.push({ icon: L.draft ? "bi-toggle-on" : "bi-toggle-off", label: "Save only as a draft in Kura", on: () => act("set", { draft: !L.draft }) });
      if (L.kind !== "data") it.push({ icon: L.auto ? "bi-toggle-on" : "bi-toggle-off", label: "Send new versions by itself", on: () => act("set", { auto: !L.auto }) });
      if (L.kind !== "data" && L.state === "ok") it.push({ icon: "bi-cloud-arrow-up", label: "Send once more", on: () => act("push") });
      it.push("-", { icon: "bi-link-45deg", label: "Disconnect this file", on: () => act("unlink") }); menu(b, it);
    });
    const tick = async () => { if (over) return; if (!busy) { try { await take(await call(file.id)); } catch (e) { /* asked again in a moment */ } } if (!el.isConnected) return stop(); timer = setTimeout(tick, document.hidden ? 60000 : L && L.state === "busy" ? 2000 : 9000); };
    const stop = () => { over = true; clearTimeout(timer); if (now && now.el === el) now = null; };
    now = { el, stop, act, get link() { return L; } }; tick(); return now;
  }
  window.KNOCK = { bar, menu, esc };

  // -- in Sheets and Slides
  if (!window.OX || !document.getElementById("oxBoot")) return;
  const B = OX.boot(); if (!B.knock) return;
  const app = window.OXSHEET || window.OXSLIDES; if (!app) return;
  let mine = B.file.rev;
  const nowBar = bar(document.querySelector(".ox-bar"), { id: B.file.id, rev: B.file.rev }, {
    flush: app.flush, rev: () => mine,
    changed: async () => {
      const d = await OX.api(`/files/office/api/${B.file.id}/`);
      if (d.file.rev === mine) return;
      const at = window.OXSHEET && OXSHEET.where(); mine = d.file.rev; app.load(d.content, d.file.rev); if (at) { const m = /^([A-Z]+)(\d+)/.exec(at.range); if (m) OXSHEET.go(at.sheet, colOf(m[1]), +m[2] - 1); }
    },
  });
  if (B.knock.kind === "form" && window.OXSHEET) { const q = OXSHEET.book.sheets.find((x) => x.name === "Questions"); if (q) OXSHEET.go("Questions", 0, 0); }   // the first sheet only explains
  // what this page saves itself is not news
  const real = window.fetch; window.fetch = async function (u, o) { const r = await real.apply(this, arguments); if (o && o.method === "POST" && String(u).includes(`/files/office/api/${B.file.id}/`) && r.ok) r.clone().json().then((d) => { if (d.rev) mine = d.rev; }).catch(() => {}); return r; };
  if (B.knock.locked) window.KNOCK.copyFirst = async () => { if (await OX.confirm("This table is live from Kura", "It cannot be changed here, and the answers in Kura stay as they are. Make a copy? You can change everything in it.", "Save a copy to work on")) nowBar.act("copy"); };
  else document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "s") { e.preventDefault(); e.stopPropagation(); app.flush().then(() => nowBar.act("push"), (x) => OX.fail(x)); } }, true);
})();
