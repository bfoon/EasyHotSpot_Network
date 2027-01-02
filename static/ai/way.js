/* The door: three ways for a question, and what suits this box (apps/ai/way.py) */
(() => {
  "use strict";
  const K = window.EK, $ = K.$, $$ = K.$$, esc = K.esc, A = K.api("/ai/way/api/"), calm = matchMedia("(prefers-reduced-motion:reduce)").matches; let S = JSON.parse($("#wyBoot").textContent), job = "pages", timer = 0, run = 0;
  const WAYS = [["outside", "bi-cloud", "Outside first"], ["box", "bi-house-door", "The box first"], ["only", "bi-lock", "Only the box"]], PAT = [30, 60, 120, 300, 600, 1800, 0];
  const dur = (s) => s < 90 ? `${Math.max(1, Math.round(s))} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`, long = (s) => s === 0 ? "as long as it likes" : s < 90 ? `${s} seconds` : `${Math.round(s / 60)} minutes`;
  const out = () => S.outside.length ? S.outside.length > 2 ? `${S.outside[0]} and ${S.outside.length - 1} more` : S.outside.join(" and ") : "an outside AI";
  const fur = (c, o) => { const f = new window.EasyFur(c, o); f.start(); return f; }, rooms = {};
  $$(".wy-room").forEach((r) => {
    $(".wy-scene", r).innerHTML = `<div class="wy-in"><span class="wy-tag">The box</span><canvas></canvas></div><div class="wy-frame"></div><div class="wy-out"><span class="wy-tag"></span><canvas></canvas></div><div class="wy-door"><em><i class="bi bi-lock-fill"></i></em></div><div class="wy-leaf"></div><div class="wy-leaf b"></div>`;
    const [a, b] = $$("canvas", r); rooms[r.dataset.room] = { el: r, box: fur(a, { fur: "mint", shape: "fluffy", wear: "none", size: .62 }), out: fur(b, { fur: "sun", shape: "puff", wear: "scarf", size: .5 }) };
    $(".wy-ways", r).addEventListener("click", (e) => { const b_ = e.target.closest("button"); if (b_) choose(r.dataset.room, b_.dataset.way); });
  });
  const pal = fur($("#pal"), { fur: "mint", shape: "fluffy", wear: "glasses", size: .56 }), rb = fur($("#cBox"), { fur: "mint", shape: "fluffy", wear: "none", size: .29 }), ro = fur($("#cOut"), { fur: "sun", shape: "puff", wear: "scarf", size: .31 });
  function truth(what, w) {
    const it = what === "docs" ? "documents" : "questions", none = !S.model ? " It has no model yet, so its AI is silent." : !S.running ? " Its engine is not running just now." : "";
    if (what === "docs" && S.closed) return "The whole box is closed, so documents are too." + none;
    if (w === "only") return (what === "docs" ? "The words of your documents are never sent to an outside AI." + (S.meetings ? " Except meetings: you allowed those." : "") : "Nothing is sent to an outside AI.") + none;
    if (w === "box") return S.outside.length ? `The box takes ${it} first. When it cannot${S.patience ? `, or would need more than ${long(S.patience)}` : ""}, ${out()} ${S.outside.length > 1 ? "go" : "goes"} on.` : `The box takes ${it}. There is no outside AI that could help it.`;
    return `${out()} ${S.outside.length > 1 ? "take" : "takes"} ${it} first.` + (S.model ? " The box helps when nobody outside can." : "");
  }
  function draw() {
    for (const [what, r] of Object.entries(rooms)) {
      const w = S[what], tip = S.advice[what]; r.el.dataset.way = w; $(".wy-out .wy-tag", r.el).textContent = S.outside.length ? out() : "Nobody yet"; $(".wy-door em i", r.el).className = `bi ${w === "only" ? "bi-lock-fill" : "bi-unlock-fill"}`;
      $(".wy-ways", r.el).innerHTML = WAYS.map(([k, i, l]) => `<button type="button" data-way="${k}" aria-pressed="${k === w}"${k === tip ? ' class="hint"' : ""}><i class="bi ${i}"></i>${l}${k === tip ? "<small>suits this box</small>" : ""}</button>`).join("");
      $(".wy-true", r.el).textContent = truth(what, w) + (S.chosen[what] ? "" : " You have not chosen yet; this is how it is now."); r.box.mood(w === "outside" ? "calm" : "happy"); r.box.sleep(!S.model); r.out.mood(w === "only" ? "sad" : "happy"); r.out.sleep(!S.outside.length);
    }
    const d = S.advice; $("#adT").textContent = d.title; $("#adX").textContent = d.text; $("#adH").innerHTML = d.hints.map((h) => `<li>${esc(h)}</li>`).join("");
    const todo = ["all", "docs"].filter((k) => d[k] && d[k] !== S[k]), m = S.measure.state; $("#adB").innerHTML = (todo.length ? '<button class="btn btn-primary" data-a="take">Follow this advice</button>' : d.all ? '<span class="badge text-bg-success">The box is set this way</span>' : "") + (S.model ? `<button class="btn btn-light" data-a="measure"${m === "run" ? " disabled" : ""}>${m === "run" ? '<span class="spinner-border spinner-border-sm"></span> Measuring, up to a few minutes' : d.known ? "Measure again" : "Measure this box"}</button>` : '<a class="btn btn-light" href="/ai/local/">Put an AI on the box</a>') + (!S.outside.length ? '<a class="btn btn-light" href="/ai/team/">Add an outside AI</a>' : "") + (m === "failed" ? `<span class="wy-mute">Not measured: ${esc(S.measure.why || "")}.</span>` : "");
    $("#nOut").textContent = S.outside[0] || "Outside"; $("#jobs").innerHTML = d.pace.map((p) => `<button type="button" data-job="${p.key}" aria-pressed="${p.key === job}">${esc(p.name)}</button>`).join("");
    $("#rN").textContent = `${d.known ? "The box: measured here" : "The box: a guess from its processor, until you measure it"}, with ${d.model}. Outside: from its last answers, and only as quick as your internet.`;
    const i = PAT.indexOf(S.patience); $("#patR").value = i < 0 ? 2 : i; $("#patT").textContent = long(S.patience); $("#pat").hidden = !(S.all === "box" || S.docs === "box"); times();
    clearTimeout(timer); if (m === "run") timer = setTimeout(async () => { try { S = await A.get(""); } catch (e) { S.measure = {}; } draw(); if (S.measure.state === "done") { pal.act("cheer"); race(); } }, 3000);
  }
  function times(a, b) { const p = S.advice.pace.find((x) => x.key === job); $("#tBox").textContent = dur(a ?? p.box); $("#tOut").textContent = S.outside.length ? dur(b ?? p.out) : "nobody"; }
  function race() {
    const p = S.advice.pace.find((x) => x.key === job), most = Math.max(p.box, S.outside.length ? p.out : 0), me = ++run, t0 = performance.now(), L = 5200, put = (el, k) => { el.style.left = `calc((100% - 66px) * ${Math.min(1, k)})`; };
    if (calm) { put($("#rBox"), 1); put($("#rOut"), S.outside.length ? 1 : 0); return times(); } let won = false;
    (function step(t) { if (me !== run) return; const s = Math.min(1, (t - t0) / L) * most; put($("#rBox"), s / p.box); put($("#rOut"), S.outside.length ? s / p.out : 0); times(Math.min(s, p.box), Math.min(s, p.out)); if (!won && (s >= p.box || S.outside.length && s >= p.out)) { won = true; (s >= p.box ? rb : ro).act("cheer"); } if (s < most) requestAnimationFrame(step); else times(); })(t0);
  }
  function bad(e, room) { const el = room ? $(".wy-ask", rooms[room].el) : null; if (!el) return K.toast ? K.toast(e.message, "error") : alert(e.message); el.hidden = false; el.innerHTML = `${esc(e.message)}${e.message.includes("outside AI is set up") ? ' <a href="/ai/team/">Add one to the AI team</a>' : e.message.includes("model of its own") ? ' <a href="/ai/local/">Put one on it</a>' : ""}`; }
  async function choose(what, way, sure) {
    const el = $(".wy-ask", rooms[what].el); el.hidden = true;
    try {
      const d = await A.post("", { do: "choose", what, way, sure });
      if (d.ask) return new Promise((ok) => { el.hidden = false; el.innerHTML = `${esc(d.ask)}<div><button class="btn btn-sm btn-warning" data-y>Yes, open it</button><button class="btn btn-sm btn-light" data-n>Keep it closed</button></div>`; $("[data-y]", el).onclick = () => ok(choose(what, way, true)); $("[data-n]", el).onclick = () => { el.hidden = true; ok(false); }; $("[data-y]", el).focus(); });
      S = d; draw(); if (d.text) { const t = $(".wy-true", rooms[what].el); t.textContent = d.text; } rooms[what].box.act(way === "only" ? "hop" : "wave"); if (way !== "only") rooms[what].out.act("wave"); return true;
    } catch (e) { bad(e, what); return false; }
  }
  const TRY = ["Close this box to local AI only", "Use outside AI first", "Use the box's AI first for documents", "Which AI is best for this box?"], chips = (c, hot) => { $("#sayC").innerHTML = c.map((x) => `<button type="button"${hot ? ' class="hot"' : ""}>${esc(x)}</button>`).join(""); };
  async function say(text) {
    if (!text.trim()) return; const p = $("#sayA"); p.hidden = false; p.textContent = "…";
    try { const d = await A.post("", { do: "say", text }); S = d; draw(); p.innerHTML = esc(d.say.text) + (d.say.links || []).filter((l) => l[1] !== "/ai/way/").map((l) => ` <a href="${esc(l[1])}">${esc(l[0])}</a>`).join(""); chips(d.say.chips && d.say.chips.length ? d.say.chips : TRY, d.say.chips && d.say.chips.length && !d.say.done); if (d.say.done) { $("#sayT").value = ""; pal.act("nod"); } } catch (e) { p.textContent = e.message; }
  }
  $("#say").onsubmit = (e) => { e.preventDefault(); say($("#sayT").value); }; $("#sayC").onclick = (e) => { const b = e.target.closest("button"); if (b) say(b.textContent); }; chips(TRY);
  $("#jobs").onclick = (e) => { const b = e.target.closest("button"); if (b) { job = b.dataset.job; $$("#jobs button").forEach((x) => x.setAttribute("aria-pressed", x === b)); race(); } }; $("#go").onclick = race;
  $("#adB").onclick = async (e) => { const a = (e.target.closest("[data-a]") || {}).dataset; if (!a) return; if (a.a === "measure") { try { S = await A.post("", { do: "measure" }); draw(); } catch (x) { bad(x, "all"); } return; } const d = { ...S.advice }; for (const k of ["all", "docs"]) if (d[k] && d[k] !== S[k]) { rooms[k].el.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" }); if (!await choose(k, d[k])) break; } };
  $("#patR").oninput = (e) => { $("#patT").textContent = long(PAT[e.target.value]); }; $("#patR").onchange = async (e) => { try { S = await A.post("", { do: "patience", seconds: PAT[e.target.value] }); draw(); } catch (x) { bad(x, "all"); } };
  addEventListener("pointermove", (e) => [pal, ...Object.values(rooms).flatMap((r) => [r.box, r.out])].forEach((f) => f.look(e.clientX, e.clientY)), { passive: true });
  // Easy, or somebody else, may turn the key meanwhile
  setInterval(async () => { if (document.hidden || S.measure.state === "run" || $$(".wy-ask").some((x) => !x.hidden)) return; try { const d = await A.get(""); if (d.all !== S.all || d.docs !== S.docs || d.closed !== S.closed || d.patience !== S.patience) { S = d; draw(); } } catch (e) { /* next time */ } }, 6000);
  draw(); race();
})();
