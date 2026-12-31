/* Easy in every file: the panel beside whatever is open — a preview in Files, a document, a sheet, a presentation, a PDF.
 *
 *   EASY.open(file, host)      file: {id, name, kind}; host: what the page around it can do (all of it may be missing)
 *     host.editor   true in an editor (the panel lies under its dialogs)          host.pad(on)   make room
 *     host.mark()   → {at, text} what the person has marked                       host.jump(ref, text) → true when it is shown
 *     host.flush()  save what is typed before Easy reads the file                 host.changed(file) the file has a new version
 *     host.area     the element whose marked words get the small “Ask Easy” menu
 *   EASY.close()   EASY.wanted()   → does this person keep Easy open?   EASY.button(file, host, class) → a button for a bar
 *
 * Nothing Easy proposes is saved before the person presses the button under it. */
(function () {
  "use strict";
  if (window.EASY) return;
  const me = document.getElementById("easyBeside"), FUR = me ? me.dataset.fur : "";
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = { get: (k) => { try { return localStorage.getItem("easy:" + k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem("easy:" + k, v); } catch (e) { /* private window */ } } };
  const csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  const toast = (t, bad) => { if (window.OX) OX.toast(esc(t), bad ? "bad" : "ok"); else if (window.EHF && EHF.toast) EHF.toast(esc(t), bad ? "error" : undefined); };
  let el, F, H = {}, D, fur, turns = [], poll, mark = null, second = null, busy = false, no = 0, talking = false, pop = null;
  const $ = (s) => el.querySelector(s);

  async function call(path, body) {
    let r;
    try { r = await fetch(`/files/easy/${F.id}/${path || ""}`, { method: body === undefined ? "GET" : "POST", credentials: "same-origin", body: body === undefined ? undefined : JSON.stringify(body), headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json", Accept: "application/json", "X-Requested-With": "fetch" } }); } catch (e) { throw new Error("The box cannot be reached. Check the connection."); }
    let d = {}; try { d = await r.json(); } catch (e) { /* no answer in words */ }
    if (!r.ok) throw new Error(d.error || `Something went wrong (${r.status}).`);
    return d;
  }

  // ------------------------------------------------------------------ words with a little shape; [[places]] become buttons
  const inline = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*\w])\*([^*\s][^*]*)\*(?!\w)/g, "$1<i>$2</i>")
    .replace(/\[\[([^\]]{1,80})\]\]/g, (_m, r) => r.split(/\s*[,;]\s*/).map((x) => `<button type="button" class="eb-ref" data-ref="${x}" title="Show it in the file">${x}</button>`).join(" "));
  function md(t) {
    const out = [], L = String(t || "").split("\n"); let list = "", i = 0, para = [];
    const end = () => { if (para.length) { out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } if (list) { out.push(`</${list}>`); list = ""; } };
    while (i < L.length) {
      const s = L[i]; let m;
      if (/^\s*```/.test(s)) { end(); const c = []; i++; while (i < L.length && !/^\s*```/.test(L[i])) c.push(L[i++]); i++; out.push(`<pre><code>${esc(c.join("\n"))}</code></pre>`); continue; }
      if (/^\s*\|.*\|\s*$/.test(s)) { end(); const rows = []; while (i < L.length && /^\s*\|/.test(L[i])) { if (!/^[\s|:-]+$/.test(L[i])) rows.push(L[i].trim().replace(/^\||\|$/g, "").split("|")); i++; } out.push(`<div class="tb"><table>${rows.map((r, k) => `<tr>${r.map((c) => (k ? `<td>${inline(c.trim())}</td>` : `<th>${inline(c.trim())}</th>`)).join("")}</tr>`).join("")}</table></div>`); continue; }
      if ((m = s.match(/^#{1,6}\s+(.*)/))) { end(); out.push(`<h4>${inline(m[1])}</h4>`); }
      else if ((m = s.match(/^\s*([-*•]|\d+[.)])\s+(.*)/))) { const k = /\d/.test(m[1]) ? "ol" : "ul"; if (para.length || (list && list !== k)) end(); if (!list) { out.push(`<${k}>`); list = k; } out.push(`<li>${inline(m[2])}</li>`); }
      else if (!s.trim()) end(); else { if (list) end(); para.push(s); }
      i++;
    }
    end(); return out.join("");
  }

  // the words that differ between two texts
  function diff(a, b) {
    if (b === "(taken out)" || b === "(moved)" || b === "(the slide is taken out)") return `<del>${esc(a)}</del> ${b === "(moved)" ? "<ins>moved</ins>" : ""}`;
    if (!a) return `<ins>${esc(b)}</ins>`;
    if (!b) return `<del>${esc(a)}</del>`;
    const A = a.match(/\d[\d.,]*\d|[\p{L}\p{N}]+|\s+|[^\s\p{L}\p{N}]/gu) || [], B = b.match(/\d[\d.,]*\d|[\p{L}\p{N}]+|\s+|[^\s\p{L}\p{N}]/gu) || [];
    if (A.length * B.length > 160000) return `<del>${esc(a)}</del> <ins>${esc(b)}</ins>`;
    const n = A.length, m = B.length, T = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) T[i][j] = A[i] === B[j] ? T[i + 1][j + 1] + 1 : Math.max(T[i + 1][j], T[i][j + 1]);
    if (T[0][0] < Math.min(n, m) * .25) return `<del>${esc(a)}</del> <ins>${esc(b)}</ins>`;
    let i = 0, j = 0, d = "", s = "", out = ""; const cut = () => { if (d) out += `<del>${esc(d)}</del>`; if (s) out += `<ins>${esc(s)}</ins>`; d = s = ""; };
    while (i < n || j < m) { if (i < n && j < m && A[i] === B[j]) { cut(); out += esc(A[i]); i++; j++; } else if (j >= m || (i < n && T[i + 1][j] >= T[i][j + 1])) d += A[i++]; else s += B[j++]; }
    cut(); return out;
  }

  // ------------------------------------------------------------------ the panel
  function build() {
    if (el) return;
    el = document.createElement("aside"); el.className = "eb"; el.setAttribute("aria-label", "Easy beside this file");
    el.innerHTML = `<div class="eb-h"><div class="eb-face"><canvas></canvas></div><div class="t"><b></b><small aria-live="polite"></small></div>
      <button class="eb-x" data-do="read" title="Read the answers aloud" hidden><i class="bi bi-volume-up"></i></button><button class="eb-x" data-do="forget" title="Throw this talk away"><i class="bi bi-trash3"></i></button><button class="eb-x" data-do="close" title="Close"><i class="bi bi-x-lg"></i></button></div>
      <div class="eb-b"></div><div class="eb-f"><div class="eb-mark" data-mark hidden></div><div class="eb-mark" data-second hidden></div>
      <div class="eb-in"><textarea rows="1" aria-label="Ask Easy about this file"></textarea><button class="eb-x" data-do="mic" title="Speak" hidden><i class="bi bi-mic"></i></button><button class="eb-send" data-do="send" title="Send (Enter)"><i class="bi bi-arrow-up"></i></button></div>
      <div class="eb-opt"></div></div>`;
    el.addEventListener("keydown", (e) => { if (e.key === "Escape") { if ($(".eb-pick")) $(".eb-pick").remove(); else if (document.activeElement) document.activeElement.blur(); } e.stopPropagation(); });
    el.addEventListener("click", onclick); el.addEventListener("change", onchange);
    const q = $("textarea"); q.addEventListener("input", grow); q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); ask(q.value); } });
    q.addEventListener("focus", () => mood("listen")); q.addEventListener("blur", () => { if (!busy) mood("calm"); });
    $(".eb-h").addEventListener("dblclick", () => el.classList.toggle("low"));
    if ("speechSynthesis" in window) $('[data-do="read"]').hidden = false;
    talking = store.get("aloud") === "1"; $('[data-do="read"]').classList.toggle("on", talking);
    if ((window.SpeechRecognition || window.webkitSpeechRecognition) && window.isSecureContext) $('[data-do="mic"]').hidden = false;
  }
  const grow = () => { const q = $("textarea"); q.style.height = "auto"; q.style.height = Math.min(160, q.scrollHeight) + "px"; };
  const say = (t) => { $(".eb-h small").textContent = t; };
  const mood = (m, act) => { if (fur) { fur.mood(m); if (act) fur.act(act); } };
  function face(l) {
    const go = () => { if (!window.EasyFur || !el) return; if (fur) fur.destroy(); const old = $(".eb-face canvas"), c = document.createElement("canvas"); old.replaceWith(c); fur = new window.EasyFur(c, { fur: l.fur, wear: l.wear, shape: l.shape, size: .2 }); if (!el.hidden) fur.start(); fur.act("wave"); };
    if (window.EasyFur) return go();
    if (!FUR) return;
    const old = document.querySelector("script[data-easy-fur]"); if (old) return old.addEventListener("load", go);
    const s = document.createElement("script"); s.src = FUR; s.dataset.easyFur = "1"; s.onload = go; document.head.appendChild(s);
  }
  const pad = (on) => { document.body.classList.toggle("eb-on", on); if (H.pad) H.pad(on); else document.body.classList.toggle("eb-pad", on); };

  async function open(file, host, o) {
    o = o || {}; build(); const other = !F || F.id !== file.id;
    if (H.pad && H !== host) H.pad(false);
    F = file; H = host || {}; el.classList.toggle("editor", !!H.editor); el.hidden = false; document.body.appendChild(el); pad(true); store.set("beside", "1"); buttons();
    if (fur) fur.start();
    if (!other && D) { if (o.ask) ask(o.ask); return; }
    clearTimeout(poll); turns = []; D = null; mark = second = null; busy = false; const mine = ++no;
    $(".eb-h b").textContent = "Easy"; say("looks at the file…"); $(".eb-b").innerHTML = `<div class="eb-live"><span class="eb-dots"><i></i><i></i><i></i></span> A moment…</div>`; bars();
    let d; try { d = await call(""); } catch (e) { if (mine === no) { $(".eb-b").innerHTML = `<div class="eb-err">${esc(e.message)}</div>`; say(""); } return; }
    if (mine !== no) return;
    D = d; turns = d.turns; $(".eb-h b").textContent = d.easy.name || "Easy"; face(d.easy); draw(true); options(); idle();
    const run = turns.find((t) => t.status === "run"); if (run) follow(run.id);
    if (o.ask) ask(o.ask); else if (innerWidth > 820 && !H.editor) $("textarea").focus({ preventScroll: true });
  }
  function close(keep) {
    if (!el || el.hidden) return; el.hidden = true; pad(false); clearTimeout(poll); hush(); if (fur) fur.stop(); if (pop) { pop.remove(); pop = null; } if (!keep) store.set("beside", "0"); F = F && D ? F : null; no++; D = null; buttons();
  }
  const shown = () => el && !el.hidden;
  const idle = () => say(!D ? "" : D.who.length ? (D.who.length === 1 ? (D.who[0].id === "box" ? "thinks inside this box" : `thinks with ${D.who[0].name}`) : "ready") : "sees the file, but has no AI yet");

  // ------------------------------------------------------------------ drawing
  const look = () => {
    const g = D.look;
    return `<div class="eb-card"><div class="eb-facts">${g.facts.map((f) => `<span${f[2] ? ` title="${esc(f[2])}"` : ""}><i class="bi ${esc(f[0])}"></i>${esc(f[1])}</span>`).join("")}</div>
      ${g.finds.map((f, i) => `<button type="button" class="eb-find${f.bad ? " bad" : ""}" data-find="${i}"${D.who.length ? "" : " disabled"}><i class="bi bi-${f.bad ? "exclamation-octagon-fill" : "lightbulb-fill"}"></i><span>${esc(f.text)}${f.at.length ? `<small>${esc(f.at.join(", "))}</small>` : ""}</span>${D.who.length ? "<em>Look ›</em>" : ""}</button>`).join("")}
      ${g.why ? `<p class="eb-why">${esc(g.why)}</p>` : ""}${!D.who.length ? `<p class="eb-why">${esc(D.why)}</p>` : ""}</div>` +
      (D.who.length && !turns.length ? `<div class="eb-chips">${g.chips.map((c) => `<button type="button" class="eb-chip" data-chip>${esc(c)}</button>`).join("")}</div>` : "");
  };
  const ICON = { look: "bi-eye", count: "bi-calculator", each: "bi-arrow-repeat", again: "bi-wrench", miss: "bi-dash-circle" };
  const steps = (t) => (t.steps || []).map((s) => `<div class="eb-step"><i class="bi ${ICON[s.k] || "bi-dot"}"></i> ${s.k === "look" ? "read " : s.k === "count" ? "counted: " : ""}${esc(s.text)}</div>`).join("");
  const KIND = { document: "bi-file-earmark-richtext", word: "bi-file-earmark-word", pdf: "bi-file-earmark-pdf", spreadsheet: "bi-file-earmark-spreadsheet", excel: "bi-file-earmark-excel", csv: "bi-filetype-csv", slides: "bi-file-earmark-slides", powerpoint: "bi-file-earmark-ppt", text: "bi-file-earmark-text", markdown: "bi-markdown", html: "bi-filetype-html" };
  const where = (f) => ({ ehdoc: `/files/office/doc/${f.id}/`, ehsheet: `/files/office/sheet/${f.id}/`, ehslides: `/files/office/slides/${f.id}/` }[f.name.split(".").pop().toLowerCase()] || "");
  const opener = (f) => { const u = where(f); return u ? `<a class="eb-go" href="${u}"${H.editor ? ' target="_blank" rel="noopener"' : ""}><i class="bi bi-box-arrow-up-right"></i> Open</a>` : window.EHF && EHF.viewer ? `<button type="button" class="eb-go" data-open="${esc(f.id)}"><i class="bi bi-eye"></i> Open</button>` : `<a class="eb-go" href="/api/v1/files/files/${esc(f.id)}/content"><i class="bi bi-download"></i> Download</a>`; };

  function changes(t) {
    if (!t.changes || !t.changes.length) return "";
    const good = t.changes.filter((c) => c.ok), done = t.applied && !t.undone, set = done && t.picked ? new Set(t.picked) : null, name = D.easy.name || "Easy";
    const op = (c) => `<div class="eb-op${c.ok ? "" : " no"}${set && !set.has(c.i) ? " off" : ""}"><label>${c.ok ? `<input type="checkbox" data-op="${c.i}"${!set || set.has(c.i) ? " checked" : ""}${done ? " disabled" : ""}>` : '<i class="bi bi-dash-circle"></i>'}<span>${esc(c.say)}${c.ok ? "" : `: ${esc(c.why)}`}</span></label>${c.rows.length ? `<div class="eb-dif">${c.rows.map((r) => `<div><button type="button" class="eb-ref" data-ref="${esc(r.at)}">${esc(r.at)}</button> ${r.how ? `${esc(r.before)} <ins>${esc(r.after)}</ins>` : diff(r.before, r.after)}</div>`).join("")}${c.more ? `<div class="eb-step">and ${c.more.toLocaleString()} more</div>` : ""}</div>` : ""}</div>`;
    let foot;
    if (t.applied === "file" && t.undone) foot = `<span><i class="bi bi-arrow-counterclockwise"></i> Taken back.</span><button type="button" class="eb-alt" data-apply="file">Do it after all</button>`;
    else if (t.applied === "file") foot = `<span><i class="bi bi-check-circle-fill" style="color:var(--g)"></i> Saved. The old version is kept.</span><button type="button" class="eb-alt" data-undo><i class="bi bi-arrow-counterclockwise"></i> Take it back</button>`;
    else if (t.applied === "copy") { const f = t.made[t.made.length - 1]; foot = `<span><i class="bi bi-check-circle-fill" style="color:var(--g)"></i> Saved as “${esc(f.name)}”</span>${opener(f)}`; }
    else if (!good.length) foot = "<span>None of it can be done.</span>";
    else foot = D.may && !D.always_new ? `<button type="button" class="eb-go" data-apply="file"><i class="bi bi-check2"></i> Change the file</button><button type="button" class="eb-alt" data-apply="copy">Save as a copy</button>` : `<button type="button" class="eb-go" data-apply="copy"><i class="bi bi-files"></i> Save as a new file</button>`;
    return `<section class="eb-work" data-turn="${t.id}"><header><i class="bi bi-magic"></i> ${good.length === 1 ? "One change" : `${good.length} changes`}${good.length > 1 && !done ? '<label><input type="checkbox" data-all checked> all</label>' : ""}</header><div class="eb-list">${t.changes.map(op).join("")}</div><div class="eb-act">${foot}</div>${t.track && good.length ? `<div class="eb-act eb-step">Word shows them as suggestions by ${esc(name)}; accept or refuse each one there.</div>` : ""}</section>`;
  }
  const fresh = (t) => (t.new || []).map((n) => `<section class="eb-work" data-turn="${t.id}"><div class="eb-new"><i class="bi ${KIND[n.kind] || "bi-file-earmark"}"></i><div><b>${esc(n.name)}</b><small>${n.saved ? "Saved beside this file" : "A new file. Not saved yet."}</small></div>${n.saved ? opener({ id: n.saved, name: n.name }) : `<button type="button" class="eb-go" data-new="${n.i}"><i class="bi bi-plus-lg"></i> Save it</button>`}</div><details><summary>What is in it</summary><div class="eb-md">${md(n.text)}</div></details></section>`).join("");
  function card(t) {
    const you = `<div class="eb-you">${t.at || t.pick ? `<small>${esc(t.at || "")}${t.at && t.pick ? ": " : ""}${esc(t.pick)}</small>` : ""}${esc(t.ask)}</div>`;
    if (t.status === "run") { const l = t.live || {}; return you + steps(t) + (l.text ? `<div class="eb-md">${md(l.text)}</div>` : "") + (l.parts ? `<div class="eb-prog"><div style="width:${Math.round((l.part + .5) / l.parts * 100)}%"></div></div>` : "") + `<div class="eb-live"><span class="eb-dots"><i></i><i></i><i></i></span> ${esc(D.easy.name || "Easy")} ${esc(l.doing || "thinks")}… <button type="button" data-stop="${t.id}">Stop</button></div>`; }
    return you + steps(t) + (t.answer ? `<div class="eb-md">${md(t.answer)}</div>` : "") + (t.status === "stop" ? '<div class="eb-step">Stopped.</div>' : "") + (t.error ? `<div class="eb-err">${esc(t.error)}</div>` : "") + changes(t) + fresh(t) +
      (t.answer ? `<div class="eb-tools" data-turn="${t.id}"><button type="button" data-copy title="Copy"><i class="bi bi-copy"></i></button>${"speechSynthesis" in window ? '<button type="button" data-aloud title="Read aloud"><i class="bi bi-volume-up"></i></button>' : ""}<button type="button" data-save title="Keep this answer as a document"><i class="bi bi-file-earmark-plus"></i></button></div>` : "");
  }
  function draw(all) {
    const b = $(".eb-b"), stick = b.scrollHeight - b.scrollTop - b.clientHeight < 120;
    if (all) b.innerHTML = `<div data-look>${look()}</div>`;
    for (const t of turns) { let n = b.querySelector(`[data-t="${t.id}"]`); const h = card(t); if (!n) { n = document.createElement("article"); n.dataset.t = t.id; b.appendChild(n); } if (n._h !== h) { const s = n.querySelector(".eb-list"), at = s && s.scrollTop; n.innerHTML = h; n._h = h; if (at && n.querySelector(".eb-list")) n.querySelector(".eb-list").scrollTop = at; } }
    if (stick || all) b.scrollTop = turns.length ? b.scrollHeight : 0;
  }
  function bars() {
    const m = $("[data-mark]"), s = $("[data-second]");
    m.hidden = !mark; if (mark) m.innerHTML = `<i class="bi bi-cursor-text"></i><span>${esc(mark.at || "")}${mark.at && mark.text ? ": " : ""}${esc((mark.text || "").slice(0, 120))}</span><button type="button" data-do="unmark" title="Ask about the whole file"><i class="bi bi-x-lg"></i></button>`;
    s.hidden = !second; if (second) s.innerHTML = `<i class="bi bi-files"></i><span>with “${esc(second.name)}”</span><button type="button" data-do="unsecond" title="Without it"><i class="bi bi-x-lg"></i></button>`;
    $("textarea").placeholder = second ? "What should I compare?" : mark ? "What about this place?" : "Ask, or say what I should do";
  }
  function options() {
    const w = store.get("who") || "", two = D.who.length > 1;
    $(".eb-opt").innerHTML = (D.who.length ? `<button type="button" data-do="second"><i class="bi bi-plus-lg"></i> A second file</button>` : "") + (D.track ? `<label title="Changes stand in Word as suggestions that can be accepted or refused"><input type="checkbox" data-track${store.get("track") === "1" ? " checked" : ""}> as suggestions</label>` : "") +
      (two ? `<select data-who aria-label="Who thinks">${D.who.map((x) => `<option value="${x.id}"${x.id === w ? " selected" : ""}>${x.id === "box" ? "inside this box" : "outside"}: ${esc(x.name)}</option>`).join("")}</select>` : "");
    $(".eb-in").style.opacity = D.who.length ? 1 : .5; $("textarea").disabled = !D.who.length; $('[data-do="send"]').disabled = !D.who.length;
  }

  // ------------------------------------------------------------------ asking
  async function ask(text) {
    text = String(text || "").trim(); if (!text || !D || !D.who.length) return; if (busy) return toast("One moment, I am still busy with your last question.", true);
    busy = true; hush(); $('[data-do="send"]').disabled = true; mood("think"); say("reads…"); const q = $("textarea"), m = mark || {};
    try {
      if (H.flush) await H.flush();
      const s = $("[data-who]"), tr = $("[data-track]"), d = await call("ask/", { ask: text, pick: m.text || "", at: m.at || "", where: s ? s.value : "", track: !!(tr && tr.checked), with: second ? [second.id] : [] });
      q.value = ""; grow(); mark = null; bars(); turns.push(d.turn); const c = $(".eb-chips"); if (c) c.remove(); draw(); const b = $(".eb-b"); b.scrollTop = b.scrollHeight; if (d.turn.status === "run") return follow(d.turn.id); ended(d.turn);
    } catch (e) { ended(null); toast(e.message, true); if (!q.value) q.value = text; }
  }
  function follow(id) {
    busy = true; $('[data-do="send"]').disabled = true; mood("think"); const mine = no; let wait = 500, miss = 0;
    const go = async () => {
      if (mine !== no) return;
      try { const { turn } = await call(`turn/${id}/`); if (mine !== no) return; miss = 0; put(turn); if (turn.status !== "run") return ended(turn); say(((turn.live || {}).doing || "thinks") + "…"); wait = Math.min(1500, wait + 60); } catch (e) { if (++miss > 8) { ended(null); return toast(e.message, true); } wait = 2500; }
      poll = setTimeout(go, document.hidden ? 3000 : wait);
    };
    poll = setTimeout(go, 350);
  }
  const put = (t) => { const i = turns.findIndex((x) => x.id === t.id); if (i < 0) turns.push(t); else turns[i] = t; draw(); };
  function ended(t) {
    busy = false; if (!el) return; $('[data-do="send"]').disabled = false; idle();
    if (!t) return mood("worried"); if (t.status !== "done") return mood(t.status === "stop" ? "calm" : "worried"); mood("happy", (t.changes || []).length || (t.new || []).length ? "hop" : "nod"); if (talking) aloud(t.answer);
  }

  // ------------------------------------------------------------------ voice
  function hush() { if ("speechSynthesis" in window) speechSynthesis.cancel(); if (fur) { fur.talking = false; fur.mouth && fur.mouth({ open: 0 }); } }
  function aloud(t) {
    hush(); t = String(t || "").replace(/```[\s\S]*?```/g, "").replace(/\[\[[^\]]*\]\]/g, "").replace(/[*`#|_]/g, " ").trim(); if (!t || !("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(t.slice(0, 3000)); u.lang = document.documentElement.lang || navigator.language; let flap; u.onstart = () => { if (fur) { fur.talking = true; let k = 0; flap = setInterval(() => fur && fur.mouth && fur.mouth({ open: [.15, .7, .35, .9, .2][k++ % 5] }), 95); } }; u.onend = u.onerror = () => { clearInterval(flap); if (fur) { fur.talking = false; fur.mouth && fur.mouth({ open: 0 }); } }; speechSynthesis.speak(u);
  }
  let rec;
  function mic(b) {
    if (rec) return rec.stop(); const S = window.SpeechRecognition || window.webkitSpeechRecognition, q = $("textarea"), was = q.value ? q.value.trim() + " " : ""; hush(); rec = new S(); rec.lang = document.documentElement.lang || navigator.language; rec.interimResults = true; b.classList.add("on"); mood("listen"); say("listens…");
    rec.onresult = (e) => { q.value = was + Array.from(e.results).map((r) => r[0].transcript).join(""); grow(); }; rec.onend = () => { rec = null; b.classList.remove("on"); idle(); q.focus(); }; rec.onerror = (e) => { if (e.error === "not-allowed") toast("The browser does not let me use the microphone.", true); }; rec.start();
  }

  // ------------------------------------------------------------------ a place in the file
  async function jump(ref) {
    if (innerWidth <= 820) el.classList.add("low");
    if (H.jump && await H.jump(ref, "")) return;
    let text = ""; try { text = (await call(`place/?at=${encodeURIComponent(ref)}`)).text; } catch (e) { /* no such place any more */ }
    if (text && H.jump && await H.jump(ref, text)) return;
    toast(text ? `${ref}: ${text.slice(0, 160)}` : `I cannot show ${ref} here.`);
  }
  const flat = (s) => s.replace(/\s+/g, " ").trim().toLowerCase();
  /* find a text in an element, scroll to it and let it light up */
  function show(root, text, sel) {
    const want = flat(text); if (!root || want.length < 2) return false; let best = null;
    for (const n of root.querySelectorAll(sel || "p,li,td,th,h1,h2,h3,h4,h5,h6,blockquote,pre,div")) { const t = flat(n.textContent); if (!t) continue; if (t === want) { best = n; break; } if (want.length > 8 && t.includes(want.slice(0, 80)) && (!best || t.length < flat(best.textContent).length)) best = n; }
    if (!best) return false; light(best); return true;
  }
  function light(n) { n.scrollIntoView({ block: "center", behavior: "smooth" }); n.classList.remove("eb-hit"); void n.offsetWidth; n.classList.add("eb-hit"); setTimeout(() => { n.classList.remove("eb-hit"); if (!n.className) n.removeAttribute("class"); }, 2700); }

  // ------------------------------------------------------------------ clicks
  async function onclick(e) {
    const b = e.target.closest("button,[data-ref]"); if (!b) { if (e.target.closest(".eb-face")) mood("happy", ["hop", "dance", "wave", "sneeze"][Math.random() * 4 | 0]); else if (innerWidth <= 820 && e.target.closest(".eb-h")) el.classList.toggle("low"); return; }
    const box = b.closest("[data-turn]"), id = box && box.dataset.turn, t = id && turns.find((x) => x.id === id), d = b.dataset;
    if (d.ref) return jump(d.ref);
    if ("chip" in d) return ask(b.textContent);
    if (d.find) return ask(D.look.finds[+d.find].ask);
    if (d.stop) { b.disabled = true; try { put((await call(`turn/${d.stop}/`, { a: "stop" })).turn); } catch (x) { toast(x.message, true); } return; }
    if ("copy" in d) { const x = t.answer.replace(/\[\[([^\]]+)\]\]/g, "($1)"); try { await navigator.clipboard.writeText(x); } catch (q) { const a = document.createElement("textarea"); a.value = x; document.body.appendChild(a); a.select(); document.execCommand("copy"); a.remove(); } return toast("Copied"); }
    if ("aloud" in d) return speechSynthesis.speaking ? hush() : aloud(t.answer);
    if (d.open) { const f = await EHF.get("files/" + d.open).catch((x) => toast(x.message, true)); if (f) EHF.viewer([f], 0); return; }
    if ("save" in d || d.new !== undefined || d.apply || "undo" in d) {
      const body = "save" in d ? { a: "save" } : d.new !== undefined ? { a: "new", i: +d.new } : "undo" in d ? { a: "undo" } : { a: "apply", how: d.apply, only: [...box.querySelectorAll("[data-op]:checked")].map((c) => +c.dataset.op) };
      if (body.a === "apply" && !body.only.length) return toast("Nothing is ticked.", true);
      box.querySelectorAll("button").forEach((x) => (x.disabled = true));
      try {
        if (H.flush && (body.a === "apply" || body.a === "undo")) await H.flush();
        const r = await call(`turn/${id}/`, body); put(r.turn);
        if (body.a === "save") toast(`Saved as “${r.file.name}” beside this file.`);
        if (r.skipped && r.skipped.length) toast(`Not done: ${r.skipped[0].say} (${r.skipped[0].why})`, true);
        mood("proud", "cheer");
        if (!r.copy) { F = Object.assign({}, F, { version: r.file.version }); if (H.changed) await H.changed(r.file); call("").then((n) => { if (D && n.file.id === F.id) { D.look = n.look; $("[data-look]").innerHTML = look(); } }).catch(() => {}); } else if (H.added) H.added(r.file);
      } catch (x) { mood("worried", "shake"); toast(x.message, true); }
      box.querySelectorAll("button").forEach((x) => (x.disabled = false)); return;
    }
    switch (d.do) {
      case "close": return close();
      case "send": return ask($("textarea").value);
      case "mic": return mic(b);
      case "read": talking = !talking; store.set("aloud", talking ? "1" : "0"); b.classList.toggle("on", talking); if (!talking) hush(); return toast(talking ? "I read my answers aloud now." : "I am quiet again.");
      case "unmark": mark = null; return bars();
      case "unsecond": second = null; return bars();
      case "second": return pick();
      case "forget": if (!turns.length) return; if (!b.classList.contains("sure")) { b.classList.add("sure", "on"); toast("Press once more to throw this talk away. The file stays as it is."); setTimeout(() => b.classList.remove("sure", "on"), 4000); return; }
        try { await call("forget/", {}); b.classList.remove("sure", "on"); clearTimeout(poll); no++; busy = false; turns = []; draw(true); options(); idle(); } catch (x) { toast(x.message, true); }
    }
  }
  function onchange(e) {
    const d = e.target.dataset; if ("track" in d) store.set("track", e.target.checked ? "1" : "0"); if ("who" in d) store.set("who", e.target.value);
    const w = e.target.closest(".eb-work"); if (!w) return; const ops = [...w.querySelectorAll("[data-op]")], all = w.querySelector("[data-all]");
    if ("all" in d) ops.forEach((o) => (o.checked = e.target.checked)); else if (all) { const n = ops.filter((o) => o.checked).length; all.checked = n === ops.length; all.indeterminate = n > 0 && n < ops.length; }
    ops.forEach((o) => o.closest(".eb-op").classList.toggle("off", !o.checked));
  }
  function pick() {
    const old = $(".eb-pick"); if (old) return old.remove(); const p = document.createElement("div"); p.className = "eb-pick"; p.innerHTML = '<input placeholder="Name of the second file" aria-label="Find a file"><div></div>'; el.appendChild(p); const i = p.querySelector("input"), l = p.querySelector("div"); let w;
    const find = async () => { try { const r = await fetch(`/api/v1/files/${i.value.trim() ? "search?q=" + encodeURIComponent(i.value.trim()) : "recent"}`, { credentials: "same-origin" }), d = await r.json(), fs = (d.files || []).filter((f) => f.id !== F.id).slice(0, 30); l.innerHTML = fs.map((f) => `<button type="button" data-f="${esc(f.id)}">${esc(f.name)}</button>`).join("") || '<p class="eb-why">Nothing found.</p>'; } catch (e) { l.innerHTML = ""; } };
    i.oninput = () => { clearTimeout(w); w = setTimeout(find, 250); }; l.onclick = (e) => { const b = e.target.closest("[data-f]"); if (!b) return; e.stopPropagation(); second = { id: b.dataset.f, name: b.textContent }; p.remove(); bars(); $("textarea").focus(); }; i.focus(); find();
  }

  // ------------------------------------------------------------------ marked words: a small menu beside them
  function seen(e) {
    if (!shown() || !D || !D.who.length) return; if (e && e.target && e.target.closest && e.target.closest(".eb,.eb-pop")) return;
    setTimeout(() => {
      const m = H.mark ? H.mark() : null, s = getSelection(), words = s && !s.isCollapsed && String(s).trim(); mark = m && (m.text || m.at) ? m : null; bars(); if (pop) { pop.remove(); pop = null; }
      if (H.quick || !mark || !words || busy || !s.rangeCount || H.area && !H.area.contains(s.anchorNode)) return; const r = s.getRangeAt(0).getBoundingClientRect(); if (!r.width) return;
      pop = document.createElement("div"); pop.className = "eb-pop"; pop.innerHTML = [["", '<i class="bi bi-stars"></i> Ask'], ["Explain this in simple words.", "Explain"], ...(D.look.kind === "code" ? [["Is there a mistake in this? Repair it.", "Check"]] : D.look.kind === "pdf" || D.look.kind === "other" ? [] : [["Make this shorter, without losing what matters.", "Shorter"], ["Correct spelling and grammar here.", "Correct"]])].map(([a, t]) => `<button type="button" data-a="${a}">${t}</button>`).join("");
      document.body.appendChild(pop); const w = pop.offsetWidth; pop.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + "px"; pop.style.top = (r.top > 60 ? r.top - 46 : r.bottom + 8) + "px";
      pop.onpointerdown = (x) => x.preventDefault(); pop.onclick = (x) => { const b = x.target.closest("button"); if (!b) return; pop.remove(); pop = null; el.classList.remove("low"); if (b.dataset.a) ask(b.dataset.a); else $("textarea").focus(); };
    }, 10);
  }
  document.addEventListener("pointerup", seen); document.addEventListener("keyup", (e) => { if (e.shiftKey || /Arrow|Home|End|Page/.test(e.key)) seen(e); });
  document.addEventListener("scroll", () => { if (pop) { pop.remove(); pop = null; } }, true);
  document.addEventListener("pointermove", (e) => { if (fur && shown()) fur.look(e.clientX, e.clientY); }, { passive: true });
  window.addEventListener("pagehide", hush);

  const made = new Set(), buttons = () => made.forEach((b) => (b.isConnected ? b.classList.toggle("on", !!shown()) : made.delete(b)));
  function button(file, host, cls) {
    const b = document.createElement("button"); b.type = "button"; b.className = (cls || "btn btn-sm") + " eb-btn"; b.title = "Easy tells you about this file, and works on it"; b.innerHTML = '<i class="bi bi-stars"></i> Easy'; b.setAttribute("aria-label", "Easy beside this file");
    b.onclick = () => { if (shown()) return close(); const f = typeof file === "function" ? file() : file; if (f) open(f, host); else toast("Choose a file first; then I look at it with you."); }; made.add(b); setTimeout(buttons, 0); return b;
  }
  const marked = (root) => { const s = getSelection(); return s && !s.isCollapsed && root && root.contains(s.anchorNode) ? { at: "", text: String(s).trim().slice(0, 12000) } : null; };
  window.EASY = { md, diff, open, close, button, show, light, marked, wanted: () => store.get("beside") === "1", shown, get file() { return F; } };
})();
