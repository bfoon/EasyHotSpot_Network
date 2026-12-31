/* Easy where you highlight: mark cells, words, something on a slide or some tasks, and he sits down beside it. Press him and
   a small box asks what to do.

   What the box can do itself (bold, colours, totals, "add 10%" …) happens at once, without any AI: quick-tools.js knows how
   for each editor. Everything else goes to Easy as in the panel (beside.js, /files/easy/): he shows what would change, and
   it is done when the person says so — or at once, when they ticked that. Everything can be taken back.

   EASYQUICK.use(file, host, tools)   file and host as for EASY.open; tools: see quick-tools.js
   EASYQUICK.open()                   the box, for what is marked now (Alt+E) */
(function () {
  "use strict";
  if (window.EASYQUICK || !window.EASY) return;
  const me = document.getElementById("easyBeside"), FUR = me ? me.dataset.fur : "";
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = { get: (k) => { try { return localStorage.getItem("easy:" + k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem("easy:" + k, v); } catch (e) { /* private window */ } } };
  const csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  const COL = ["#fef08a", "#bbf7d0", "#bfdbfe", "#fecaca", "#fed7aa", "#ddd6fe", "#e5e7eb", "#0b7a4b", "#1d4ed8", "#dc2626", "#111827"];
  let F, H, T, bub, box, fur, info, target = null, busy = false, run = 0, down = false, paint = "fill", log = [], moved = false;
  const $ = (s) => box.querySelector(s);

  async function call(path, body) {
    let r; try { r = await fetch(`/files/easy/${F.id}/${path || ""}`, { method: body === undefined ? "GET" : "POST", credentials: "same-origin", body: body === undefined ? undefined : JSON.stringify(body), headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } }); } catch (e) { throw new Error("The box cannot be reached. Check the connection."); }
    let d = {}; try { d = await r.json(); } catch (e) { /* no answer in words */ }
    if (!r.ok) throw new Error(d.error || `Something went wrong (${r.status}).`); return d;
  }
  const know = () => (info = info || call("").catch((e) => { info = null; throw e; }));

  // ------------------------------------------------------------------ his face: one drawing that moves from the bubble into the box
  function face(into, size) {
    const go = async () => {
      if (!window.EasyFur) return; let l = {}; try { l = (await know()).easy; } catch (e) { /* the usual look */ }
      if (fur) fur.destroy(); const c = document.createElement("canvas"); into.innerHTML = ""; into.appendChild(c); fur = new window.EasyFur(c, { fur: l.fur, wear: l.wear, shape: l.shape, size }); fur.start(); fur.act("wave");
    };
    if (window.EasyFur) return go(); if (!FUR) return;
    const old = document.querySelector("script[data-easy-fur]"); if (old) return old.addEventListener("load", go);
    const s = document.createElement("script"); s.src = FUR; s.dataset.easyFur = "1"; s.onload = go; document.head.appendChild(s);
  }
  const mood = (m, act) => { if (fur) { fur.mood(m); if (act) fur.act(act); } };

  // ------------------------------------------------------------------ the bubble beside what is marked
  function place(el, r, below) {
    const w = el.offsetWidth, h = el.offsetHeight, P = 8;
    let x = r.right - 12, y = r.bottom + 8;
    if (below) { x = r.right + 12; y = r.top; if (x + w > innerWidth - P) x = r.left - w - 12; if (x < P) { x = Math.min(r.left, innerWidth - w - P); y = r.bottom + 10; } if (y + h > innerHeight - P) y = Math.max(P, innerHeight - h - P); }
    else { if (x + w > innerWidth - P) { x = Math.max(P, r.right - w - 6); y = r.bottom + 8; } if (y + h > innerHeight - P) { y = innerHeight - P - h - 40; x = r.right + 8 + w > innerWidth ? innerWidth - w - 24 : r.right + 8; } }
    el.style.left = Math.max(P, Math.min(x, innerWidth - w - P)) + "px"; el.style.top = Math.max(P, y) + "px";
  }
  function hide() { if (bub) { bub.remove(); bub = null; } }
  function look() {
    if (!T || down) return; const t = T.target();
    if (box) { if (t && !busy) { const other = !target || t.key !== target.key; target = t; if (other) head(); } return; }
    if (!t || !t.rect || !t.many) { target = t; return hide(); }
    target = t;
    if (!bub) {
      bub = document.createElement("button"); bub.type = "button"; bub.className = "eq-bub"; bub.title = "Ask Easy what to do with this (Alt+E)"; bub.setAttribute("aria-label", "Ask Easy about what is marked");
      bub.innerHTML = '<span class="f"><i class="bi bi-stars"></i></span><span class="w">What shall I do?</span>'; bub.onpointerdown = (e) => { e.preventDefault(); e.stopPropagation(); }; bub.onclick = open; document.body.appendChild(bub); face(bub.querySelector(".f"), .15);
    }
    place(bub, t.rect);
  }
  let wait; const soon = (ms) => { clearTimeout(wait); wait = setTimeout(look, ms || 120); };

  // ------------------------------------------------------------------ the box
  function open() {
    if (!T) return; const t = T.target() || target; if (!t) { if (window.OX) OX.toast("Mark something first: some cells, words, a thing on a slide or some tasks."); return; }
    target = t; hide(); if (box) { $("textarea").focus(); return head(); }
    log = []; moved = false; box = document.createElement("section"); box.className = "eq"; box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Easy: what shall I do with this?");
    box.innerHTML = `<header><span class="f"><i class="bi bi-stars"></i></span><div><b>What shall I do with it?</b><small data-where></small></div><button type="button" data-do="panel" title="Open the large panel"><i class="bi bi-layout-sidebar-reverse"></i></button><button type="button" data-do="close" title="Close (Esc)"><i class="bi bi-x-lg"></i></button></header>
      <div class="eq-b"><div data-tools></div><div data-log aria-live="polite"></div></div>
      <footer><button type="button" class="eq-guess" data-do="send" hidden></button><div class="eq-in"><textarea rows="1" aria-label="Tell Easy what to do"></textarea><button type="button" data-do="mic" title="Speak" hidden><i class="bi bi-mic"></i></button><button type="button" class="go" data-do="send" title="Do it (Enter)"><i class="bi bi-arrow-up"></i></button></div>
      <label class="eq-once" title="Easy does what he proposes without asking again. You can always take it back."><input type="checkbox" data-once${store.get("once") === "1" ? " checked" : ""}> Do it straight away</label></footer>`;
    document.body.appendChild(box); face($(".f"), .19); head(); tools();
    if (innerWidth > 640 && t.rect) place(box, t.rect, true);
    const q = $("textarea"); q.placeholder = T.hint || "For example: make it bold and yellow"; q.oninput = () => { grow(); clearTimeout(gt); gt = setTimeout(guess, 70); };
    q.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(q.value); } };
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); close(); } e.stopPropagation(); });
    ["copy", "cut", "paste"].forEach((k) => box.addEventListener(k, (e) => e.stopPropagation()));
    box.addEventListener("pointerdown", (e) => { e.stopPropagation(); if (e.target.closest("header") && !e.target.closest("button")) drag(e); else if (e.target.closest("button,label") && !e.target.closest("input")) e.preventDefault(); });
    box.addEventListener("click", click); if ((window.SpeechRecognition || window.webkitSpeechRecognition) && window.isSecureContext) $('[data-do="mic"]').hidden = false;
    $("[data-once]").onchange = (e) => store.set("once", e.target.checked ? "1" : "0");
    q.focus({ preventScroll: true }); if (T.opened) T.opened(target);
  }
  function close() { if (!box) return; run++; busy = false; if (rec) rec.stop(); box.remove(); box = null; if (fur) { fur.destroy(); fur = null; } if (T.closed) T.closed(); soon(60); }
  function grow() { const q = $("textarea"); q.style.height = "auto"; q.style.height = Math.min(130, q.scrollHeight) + "px"; }
  /* what it will be, while the person still writes: shown under their words before they press Enter */
  let gt = 0; function guess() { if (!box) return; const b = $(".eq-guess"), t = $("textarea").value.trim(), p = !busy && t.length > 2 && T.wish && !(T.now && T.now(t, T.target() || target)) ? T.wish(t) : null; b.hidden = !p; if (p) b.innerHTML = `<i class="bi bi-lightning-charge-fill"></i><span><b>${esc(p.head || "Formula")}</b> in ${esc(p.where)}<code>${esc(p.f)}</code></span>${p.taste.length ? `<em class="${p.taste[0].bad ? "bad" : ""}">${esc(p.taste[0].v)}</em>` : ""}`; }
  function head() { if (!box) return; $("[data-where]").innerHTML = `<em>${esc(target.label)}</em>${target.facts ? " · " + esc(target.facts) : ""}`; tools(); }
  function drag(e) {
    e.preventDefault(); const r = box.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top; moved = true;
    const mv = (m) => { box.style.left = Math.max(4, Math.min(innerWidth - 80, m.clientX - dx)) + "px"; box.style.top = Math.max(4, Math.min(innerHeight - 60, m.clientY - dy)) + "px"; }, up = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); };
    document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
  }
  let rows = [];
  function tools() {
    if (!box) return; rows = []; const g = T.groups(target);
    $("[data-tools]").innerHTML = (T.colour ? `<div class="eq-col"><span class="sw"><button type="button" data-paint="fill" class="${paint === "fill" ? "on" : ""}" title="Behind it"><i class="bi bi-paint-bucket"></i></button><button type="button" data-paint="text" class="${paint === "text" ? "on" : ""}" title="The letters"><i class="bi bi-fonts"></i></button></span>${COL.map((c) => `<button type="button" class="c" data-c="${c}" style="background:${c}" aria-label="Colour ${c}"></button>`).join("")}<button type="button" class="c none" data-c="" title="No colour" aria-label="No colour"></button><label class="c any" title="Any colour"><input type="color" data-any value="#22c55e"></label></div>` : "") +
      g.map((x) => `<div class="eq-g"><span>${esc(x.t)}</span>${x.items.filter(Boolean).map((i) => `<button type="button" data-i="${rows.push(i) - 1}"${i.title ? ` title="${esc(i.title)}"` : ""}>${i.i ? `<i class="bi ${i.i}"></i>` : ""}${esc(i.l)}</button>`).join("")}</div>`).join("");
    const any = $("[data-any]"); if (any) any.onchange = () => doNow({ say: "The colour is on it.", do: () => T.colour(any.value, paint, target) });
  }

  // ------------------------------------------------------------------ the talk in the box
  const foot = () => { const b = $(".eq-b"); b.scrollTop = b.scrollHeight; const r = box.getBoundingClientRect(); if (innerWidth > 640 && r.bottom > innerHeight - 8) box.style.top = Math.max(8, innerHeight - r.height - 8) + "px"; };
  function add(html, cls) { const n = document.createElement("div"); n.className = "eq-m" + (cls ? " " + cls : ""); n.innerHTML = html; $("[data-log]").appendChild(n); foot(); return n; }
  function doNow(x, said) {
    if (said) add(esc(said), "you");
    const mark = T.mark ? T.mark() : null; let out;
    try { out = x.do(target); } catch (e) { mood("worried", "shake"); add(esc(e.message), "bad"); return; }
    const done = (o) => {
      if (o && o.error) { mood("worried", "shake"); return add(esc(o.error), "bad"); }
      const n = add(`<i class="bi bi-check-circle-fill"></i> ${esc((o && o.say) || x.say || x.l || "Done.")}${T.back ? ` <button type="button" class="alt" data-back><i class="bi bi-arrow-counterclockwise"></i> Take it back</button>` : ""}`, "ok");
      const b = n.querySelector("[data-back]"); if (b) b.onclick = async () => { b.disabled = true; try { await T.back(mark); n.innerHTML = '<i class="bi bi-arrow-counterclockwise"></i> Taken back.'; } catch (e) { b.disabled = false; add(esc(e.message), "bad"); } };
      mood("happy", "nod"); target = T.target() || target; head(); foot(); if (box && !box.contains(document.activeElement)) $("textarea").focus({ preventScroll: true });
    };
    if (out && out.then) out.then(done, (e) => { mood("worried", "shake"); add(esc(e.message), "bad"); }); else done(out);
  }
  async function send(text) {
    text = String(text || "").trim(); if (!text || busy) return; const q = $("textarea"); q.value = ""; grow();
    target = T.target() || target; const now = T.now && T.now(text, target);
    guess(); if (now) return doNow(now, text);
    add(esc(text), "you"); const p = T.wish && T.wish(text); if (p) return plan(p, text, true);
    if (T.quick && T.quick(text)) return formula(text); await think(text);
  }
  /* a formula: what it is, what comes out, other ways to read the wish. One from the page itself is written at once; one from
     the AI waits for a yes, unless “Do it straight away” is ticked. Nothing that stands somewhere is written over unasked */
  function plan(p, text, own) {
    const n = add("", "fx"), first = !p.taken && (own || $("[data-once]").checked); let mark = null, on = false;
    const draw = () => {
      n.innerHTML = `<div class="t"><i class="bi bi-${on ? "check-circle-fill" : "calculator"}"></i> <b>${esc(p.head || "Formula")}</b> ${on ? "is" : "goes"} in <button type="button" class="at" data-see>${esc(p.where)}</button></div><code>${esc(p.f)}</code>${p.say ? `<div class="s">${esc(p.say)}</div>` : ""}<div class="v">${p.taste.map((x) => `<span class="${x.bad ? "bad" : ""}"><small>${esc(x.at)}</small> ${esc(x.v)}</span>`).join("") || "<small>The rows are still empty. The result comes when they are filled in.</small>"}</div>
        ${p.taken && !on ? `<div class="w"><i class="bi bi-exclamation-triangle"></i> ${p.taken === 1 ? "A cell there is" : `${p.taken} cells there are`} filled already.</div>` : ""}${p.alts.length ? `<div class="o">${p.alts.map((a, i) => `<button type="button" class="alt" data-alt="${i}">${esc(a.l)}</button>`).join("")}</div>` : ""}
        <div class="eq-act">${on ? '<button type="button" class="alt" data-back><i class="bi bi-arrow-counterclockwise"></i> Take it back</button>' : `<button type="button" class="go" data-yes>${p.taken ? "Write over it" : "Put it in"}</button>`}<button type="button" class="alt" data-build><i class="bi bi-puzzle"></i> As blocks</button>${own ? '<button type="button" class="alt" data-not>Not what I meant</button>' : ""}</div>`; foot();
    };
    const back = async () => { if (on) { await T.back(mark); on = false; } }, put = () => { mark = T.mark(); try { p.run(); } catch (e) { mood("worried", "shake"); return add(esc(e.message), "bad"); } on = true; mood("happy", "nod"); target = T.target() || target; };
    n.onclick = async (e) => {
      const b = e.target.closest("button"); if (!b) return; const d = b.dataset; e.stopPropagation();
      if ("yes" in d) { put(); draw(); } else if ("back" in d) { await back(); draw(); } else if ("see" in d) p.see(); else if (d.alt !== undefined) { const a = p.alts[+d.alt], was = on; await back(); p = a.get(); if (was || !p.taken && own) put(); draw(); }
      else if ("build" in d) { await back(); close(); p.build(); } else if ("not" in d) { await back(); n.remove(); add("Then I think about it.", "dim"); formula(text); }
      if (box && !box.contains(document.activeElement)) $("textarea").focus({ preventScroll: true });
    };
    if (first) put(); draw(); head();
  }
  /* a formula the page does not know: a short question to the AI, with the columns only. What is no work for a formula goes the long way */
  async function formula(text) {
    const mine = ++run; busy = true; mood("think"); const n = add('<span class="eq-dots"><i></i><i></i><i></i></span> <span>writes the formula…</span> <button type="button" class="alt" data-stop>Stop</button>', "wait"), end = () => { busy = false; n.remove(); }; n.querySelector("[data-stop]").onclick = () => { run++; end(); add("Stopped.", "dim"); };
    const api = async (path, body) => { const r = await fetch("/files/easy/formula/" + path, { method: body ? "POST" : "GET", credentials: "same-origin", body: body && JSON.stringify(body), headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } }), d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.error || "That did not work."); return d; };
    try {
      let d = await api("", { ...T.columns(), ask: text, where: store.get("who") || "" }), ms = 200;
      for (const id = d.job; d.status === "run"; ) { await new Promise((r) => setTimeout(r, ms)); if (mine !== run) return; ms = Math.min(700, ms + 40); d = await api(id + "/"); }
      if (mine !== run) return; end(); const p = d.status === "done" && T.plan(d); if (p) return plan(p, text, false);
    } catch (e) { if (mine !== run) return; end(); }
    await think(text);
  }
  async function think(text) {
    const mine = ++run, t = target; busy = true; mood("think"); const n = add('<span class="eq-dots"><i></i><i></i><i></i></span> <span data-say>reads…</span> <button type="button" class="alt" data-stop>Stop</button>', "wait"); let turn = null;
    n.querySelector("[data-stop]").onclick = async (e) => { e.target.disabled = true; if (turn) try { turn = (await call(`turn/${turn.id}/`, { a: "stop" })).turn; } catch (x) { /* it ends by itself */ } };
    const end = () => { busy = false; n.remove(); };
    try {
      const d = await know();
      if (!d.who.length) { end(); mood("worried"); return add(`${esc(d.why || "There is no AI on this box yet.")}<br><small>Without it I still do what stands above${T.examples ? `, and simple wishes like ${T.examples.map((x) => `“${esc(x)}”`).join(", ")}` : ""}.</small>`, "bad"); }
      if (H.flush) await H.flush();
      turn = (await call("ask/", { ask: text, at: t.at || "", pick: (t.text || "").slice(0, 12000), where: store.get("who") || "" })).turn;
      let ms = 400, miss = 0;
      while (turn.status === "run") {
        await new Promise((r) => setTimeout(r, document.hidden ? 2500 : ms)); if (mine !== run) return; ms = Math.min(1500, ms + 80);
        try { turn = (await call(`turn/${turn.id}/`)).turn; miss = 0; } catch (e) { if (++miss > 8) throw e; continue; }
        if (turn.live) n.querySelector("[data-say]").textContent = (turn.live.doing || "thinks") + "…";
      }
      if (mine !== run) return; end(); answer(turn);
    } catch (e) { if (mine !== run) return; end(); mood("worried", "shake"); add(esc(e.message), "bad"); }
  }
  function answer(t) {
    if (t.status === "stop") return add("Stopped.", "dim");
    if (t.error) { mood("worried", "shake"); add(esc(t.error), "bad"); }
    if (t.answer) { const n = add(EASY.md(t.answer)); if (T.accept && !t.changes.length) { const b = document.createElement("button"); b.type = "button"; b.className = "alt"; b.innerHTML = '<i class="bi bi-copy"></i> Copy'; b.onclick = () => { navigator.clipboard && navigator.clipboard.writeText(t.answer.replace(/\[\[([^\]]+)\]\]/g, "$1")); b.innerHTML = '<i class="bi bi-check2"></i> Copied'; }; n.appendChild(b); } }
    (t.new || []).forEach((x) => { const n = add(`<b>${esc(x.name)}</b> <button type="button" class="go">Save it</button>`); n.querySelector("button").onclick = async (e) => { e.target.disabled = true; try { await call(`turn/${t.id}/`, { a: "new", i: x.i }); n.innerHTML = `<i class="bi bi-check-circle-fill"></i> “${esc(x.name)}” is saved beside this file.`; } catch (y) { e.target.disabled = false; add(esc(y.message), "bad"); } }; });
    const good = (t.changes || []).filter((c) => c.ok), bad = (t.changes || []).filter((c) => !c.ok); if (!t.changes || !t.changes.length) { mood("happy", "nod"); return; }
    const n = add(`<ul class="eq-ch">${good.slice(0, 12).map((c) => `<li><b>${esc(c.say)}</b>${c.rows.slice(0, 5).map((r) => `<div><button type="button" class="at" data-at="${esc(r.at)}">${esc(r.at)}</button> ${r.how ? `<ins>${esc(r.after)}</ins>` : EASY.diff(r.before, r.after)}</div>`).join("")}${c.rows.length + (c.more || 0) > 5 ? `<small>and ${(c.rows.length + (c.more || 0) - 5).toLocaleString()} more</small>` : ""}</li>`).join("")}${good.length > 12 ? `<li><small>and ${good.length - 12} more changes</small></li>` : ""}${bad.map((c) => `<li class="no">${esc(c.say)}: ${esc(c.why)}</li>`).join("")}</ul><div class="eq-act"></div>`, "prop");
    n.querySelectorAll("[data-at]").forEach((b) => (b.onclick = () => H.jump && H.jump(b.dataset.at, "")));
    const act = n.querySelector(".eq-act"), show = () => T.preview && T.preview(good.flatMap((c) => c.rows.map((r) => r.at)));
    const state = (s) => {
      if (s === "ask") { act.innerHTML = good.length ? '<button type="button" class="go" data-yes><i class="bi bi-check2"></i> Do it</button><button type="button" class="alt" data-no>No, thanks</button>' : "<span>None of it can be done.</span>"; const y = act.querySelector("[data-yes]"), x = act.querySelector("[data-no]"); if (y) y.onclick = yes; if (x) x.onclick = () => { act.innerHTML = "<span>Left as it was.</span>"; if (T.preview) T.preview([]); }; }
      else if (s === "done") { act.innerHTML = '<span><i class="bi bi-check-circle-fill"></i> Done.</span><button type="button" class="alt" data-undo><i class="bi bi-arrow-counterclockwise"></i> Take it back</button>'; act.querySelector("[data-undo]").onclick = () => go({ a: "undo" }, "back"); }
      else act.innerHTML = '<span><i class="bi bi-arrow-counterclockwise"></i> Taken back.</span>'; foot();
    };
    const go = async (body, then) => {
      act.querySelectorAll("button").forEach((b) => (b.disabled = true));
      try { if (H.flush) await H.flush(); const r = await call(`turn/${t.id}/`, body); if (r.copy) { act.innerHTML = `<span><i class="bi bi-check-circle-fill"></i> Saved as a copy: “${esc(r.file.name)}”.</span>`; return; } if (H.changed) await H.changed(r.file); if (T.preview) T.preview([]); state(then); mood("proud", then === "done" ? "cheer" : "nod"); if (r.skipped && r.skipped.length) add(`Not done: ${esc(r.skipped[0].say)} (${esc(r.skipped[0].why)})`, "bad"); target = (T.target && T.target()) || target; }
      catch (e) { mood("worried", "shake"); add(esc(e.message), "bad"); act.querySelectorAll("button").forEach((b) => (b.disabled = false)); }
    };
    const yes = async () => { const d = await know().catch(() => ({ may: true })); go({ a: "apply", how: d.may ? "file" : "copy" }, "done"); };
    state("ask"); mood("happy", "hop"); if (good.length) show();
    if (good.length && !bad.length && $("[data-once]").checked) yes();
  }

  let rec;
  function mic(b) {
    if (rec) return rec.stop(); const R = window.SpeechRecognition || window.webkitSpeechRecognition, q = $("textarea"); rec = new R(); rec.lang = document.documentElement.lang || navigator.language; rec.interimResults = true; b.classList.add("on"); mood("listen");
    rec.onresult = (e) => { q.value = Array.from(e.results).map((r) => r[0].transcript).join(""); grow(); }; rec.onend = () => { rec = null; b.classList.remove("on"); if (box) q.focus(); }; rec.start();
  }
  function click(e) {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.i !== undefined) { const x = rows[+d.i]; if (busy) return; if (x.ask) { const s = typeof x.ask === "function" ? x.ask() : x.ask; if (!s) return; if (x.fill) { const q = $("textarea"); q.value = s; grow(); q.focus(); return; } add(esc(x.l), "you"); return think(s); } if (x.go) return x.go(target); return doNow(x); }
    if (d.c !== undefined) return doNow({ say: d.c ? "The colour is on it." : "The colour is gone.", do: () => T.colour(d.c, paint, target) });
    if (d.paint) { paint = d.paint; return tools(); }
    if (d.do === "close") close(); else if (d.do === "send") send($("textarea").value); else if (d.do === "mic") mic(b); else if (d.do === "panel") { close(); EASY.open(F, H); }
  }

  document.addEventListener("pointerdown", (e) => { down = true; if (bub && !e.target.closest(".eq-bub")) hide(); }, true);
  document.addEventListener("pointerup", () => { down = false; soon(); }, true); document.addEventListener("pointercancel", () => { down = false; }, true);
  document.addEventListener("keyup", (e) => { if (e.shiftKey || e.key === "Shift" || /^Arrow|^a$/i.test(e.key)) soon(200); });
  document.addEventListener("keydown", (e) => { if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "e" || e.key === "E" || e.code === "KeyE") && T) { e.preventDefault(); e.stopPropagation(); open(); } else if (box && e.key === "Escape" && !document.querySelector(".ox-dlg-back,.ox-menu")) { e.preventDefault(); e.stopPropagation(); close(); } else if (bub && e.key.length === 1 && !e.altKey) hide(); }, true);
  document.addEventListener("scroll", (e) => { if (bub && !(e.target.closest && e.target.closest(".eq"))) { hide(); soon(260); } }, true);
  window.addEventListener("resize", () => { hide(); soon(200); if (box && !moved && target && target.rect && innerWidth > 640) place(box, target.rect, true); });
  document.addEventListener("pointermove", (e) => { if (fur && (bub || box)) fur.look(e.clientX, e.clientY); }, { passive: true });
  window.EASYQUICK = { use: (file, host, t) => { F = file; H = host || {}; T = t; H.quick = true; }, open, close, soon, get on() { return !!box; } };
})();
