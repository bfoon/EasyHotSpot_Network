/* Easy's agents: the page with all jobs, and the page of one job with its team at work. */
(function () {
  "use strict";
  const { $, $$, esc, toast, ago, fail } = EK, B = JSON.parse($("#agBoot").textContent), A = EK.api("/agents/");
  const md = (t) => (window.EHS && EHS.md ? EHS.md(t) : esc(t).replace(/\n/g, "<br>")), num = (n) => (n || 0).toLocaleString("en"), one = (n, a, b) => `${num(n)} ${n === 1 ? a : b || a + "s"}`;
  const TINT = { lilac: "#cdbcf7", sun: "#ffd58a", berry: "#f9b0cf", snow: "#e4ebf5", night: "#9fb2e6", mint: "#a6e6cc" };
  const OPEN = ["wait", "queue", "run", "watch", "nap", "ask", "build", "pause"], BUSY = ["queue", "run", "build"];

  // a still picture of a creature: drawn once for each look, then it costs nothing
  const seen = {};
  function portrait(l, asleep) {
    const k = [l.fur, l.shape, l.wear, asleep].join();
    return seen[k] || (seen[k] = new Promise((ok) => { const c = document.createElement("canvas"), f = new EasyFur(c, { ...l, size: .42 }); if (asleep) f.sleep(true); f.start(); setTimeout(() => { const d = c.toDataURL(); f.destroy(); ok(d); }, asleep ? 1500 : 500); }));
  }
  const minis = (el) => $$("[data-look]", el).forEach((i) => { const l = JSON.parse(i.dataset.look); delete i.dataset.look; portrait(l, i.dataset.z === "1").then((d) => (i.src = d)); });
  const mini = (l, z) => `<img alt="" height="118" data-z="${z ? 1 : 0}" data-look="${esc(JSON.stringify(l))}">`;

  // look again: soon while somebody works, seldom while all are asleep, never while nobody sees the page
  function every(fn, wait) { let t; const go = async () => { clearTimeout(t); if (!document.hidden) { try { await fn(); } catch (e) { /* next time */ } } t = setTimeout(go, wait()); }; document.addEventListener("visibilitychange", () => { if (!document.hidden) go(); }); t = setTimeout(go, wait()); return go; }

  if ($("#agForm")) home(); else team(B.order);

  // ------------------------------------------------------------------ all jobs
  function home() {
    const crew = $$("#agEasy canvas").map((c, i) => new EasyFur(c, { ...[{ fur: "sun", shape: "jelly", wear: "scarf" }, { fur: "lilac", shape: "puff", wear: "glasses" }, { fur: "berry", shape: "fluffy", wear: "bow" }][i], size: [.44, .5, .44][i] })), easy = { mood: (m) => crew.forEach((f) => f.mood(m)) };
    crew.forEach((f, i) => { f.start(); setTimeout(() => f.act(["wave", "hop", "wave"][i]), 700 + i * 260); });
    const w = $("#agW"), go = $("#agGo"); w.value = B.wish || ""; if (B.wish) w.focus();
    $("#agWhy").textContent = B.ai.ok ? "You see the team first. It begins when you press Start." : B.ai.why; go.disabled = !B.ai.ok;
    if (B.ai.who.length > 1) { const s = $("#agWho"); s.hidden = false; s.innerHTML = `<option value="">The AI team decides who thinks</option>` + B.ai.who.map((x) => `<option value="${esc(x.id)}">${esc(x.name)} first</option>`).join(""); }
    w.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#agForm").requestSubmit(); } }); w.addEventListener("input", () => easy.mood(w.value ? "listen" : "calm"));
    $("#agForm").addEventListener("submit", async (e) => { e.preventDefault(); if (!w.value.trim() || go.disabled) return w.focus(); go.disabled = true; easy.mood("think"); try { location.href = `/agents/${(await A.post("new/", { wish: w.value, who: $("#agWho").value })).id}/`; } catch (x) { go.disabled = false; easy.mood("worried"); fail(x); } });
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SR && window.isSecureContext) { const m = $("#agMic"); m.hidden = false; let r; m.onclick = () => { if (r) return r.stop(); r = new SR(); r.lang = document.documentElement.lang || navigator.language; const was = w.value ? w.value.trim() + " " : ""; r.interimResults = true; r.onresult = (e) => { w.value = was + [...e.results].map((x) => x[0].transcript).join(""); }; r.onerror = (e) => { if (e.error !== "aborted" && e.error !== "no-speech") toast("The microphone does not work here.", "error"); }; r.onend = () => { r = null; m.classList.remove("on"); easy.mood("calm"); }; r.start(); m.classList.add("on"); easy.mood("listen"); }; }
    $("#agReady").innerHTML = B.ready.map((t) => `<button type="button" data-key="${t.key}"><b><i class="bi ${t.icon}"></i>${esc(t.title)}</b>${t.ai ? "" : "<em>No AI needed</em>"}<small>${esc(t.say)}</small></button>`).join("");
    $("#agReady").onclick = async (e) => { const b = e.target.closest("[data-key]"); if (!b) return; b.disabled = true; try { location.href = `/agents/${(await A.post("new/", { key: b.dataset.key })).id}/`; } catch (x) { b.disabled = false; fail(x); } };
    $("#agDay").onclick = () => EK.modal({ title: "What the agents cost", ok: "Save", body: `<p>Today they looked <b>${one(D.meter.looks, "time")}</b> without AI, and woke the AI <b>${one(D.meter.wakes, "time")}</b>. That took <b>${num(D.meter.used)}</b> tokens of an outside service.</p><label class="form-label w-100">Tokens a day for all agents together<input class="form-control" type="number" min="0" step="10000" id="agLim" value="${D.meter.day}"></label><p class="text-muted mb-0">0 means no limit here. When it is used up, those who keep watch go on and tell you in plain words; the others wait until tomorrow. What the box's own AI thinks is not counted.</p>`,
      onOk: async (el) => { D.meter = await A.post("new/", { day: $("#agLim", el).value }); meter(); } });
    let D = B, was = ""; draw();
    function meter() { const m = D.meter; $("#agMeter").textContent = `Today: ${one(m.looks, "look")}, AI woke ${m.wakes === 1 ? "once" : num(m.wakes) + " times"}`; }
    function line(o) { const q = o.helpers.find((h) => h.status === "ask"); if (o.status === "plan") return "Easy thinks about the team"; if (o.status === "ready") return "Waits for your Start"; if (q) return `${q.name} asks: ${q.question}`; const r = o.helpers.find((h) => ["run", "build"].includes(h.status)); if (r) return `${r.name}: ${r.doing || r.said}`; const w = o.helpers.filter((h) => h.status === "watch"); if (w.length) return `${w.map((h) => h.name).join(" and ")} ${w.length === 1 ? "keeps" : "keep"} watch: ${one(w.reduce((a, h) => a + h.looks, 0), "look")}, AI woke ${one(w.reduce((a, h) => a + h.wakes, 0), "time")}`; const n = o.helpers.find((h) => OPEN.includes(h.status)); return n ? `${n.name}: ${n.doing || n.said}` : "Easy writes the summary"; }
    function draw() {
      meter(); const k = JSON.stringify([D.open, D.over]); if (k === was) return; was = k; $("#agOpenBox").hidden = !D.open.length; $("#agOverBox").hidden = !D.over.length;
      $("#agOpen").innerHTML = D.open.map((o) => `<a class="ag-job${o.helpers.some((h) => h.status === "ask") ? " ask" : ""}" href="/agents/${o.id}/"><div class="ag-mini">${(o.helpers.length ? o.helpers : [{ look: { fur: "mint", shape: "fluffy", wear: "scarf" } }]).map((h) => mini(h.look, h.status === "watch" || h.status === "nap")).join("")}</div><b>${esc(o.title)}</b><p title="${esc(line(o))}">${esc(line(o))}</p></a>`).join("");
      $("#agOver").innerHTML = D.over.map((o) => { const c = o.status === "done" ? o.level : o.status === "failed" ? "bad" : "stopped"; return `<a href="/agents/${o.id}/"><i class="bi ${{ ok: "bi-check-circle-fill", attention: "bi-exclamation-circle-fill", critical: "bi-exclamation-triangle-fill", bad: "bi-x-circle-fill" }[c] || "bi-stop-circle"} ag-lv-${c}"></i><span>${esc(o.title)} <small>${{ attention: "Look at it today", critical: "Look at it now", bad: "It did not work", stopped: "Stopped" }[c] || ""}</small></span><small>${ago(o.ended || o.created)}</small></a>`; }).join("");
      minis($("#agOpen"));
    }
    every(async () => { D = await A.get("rows/"); draw(); }, () => (D.open.some((o) => o.status === "plan" || o.helpers.some((h) => BUSY.includes(h.status))) ? 4000 : 20000));
  }

  // ------------------------------------------------------------------ one job
  function team(D) {
    const P = {}; let pick = 0, was = {}, boss = null;
    const url = D.id + "/", act = async (a, x) => { try { const r = await A.post(url + "act/", { a, ...x }); if (r.gone) return (location.href = "/agents/"); D = r; draw(); look(); return r; } catch (e) { fail(e); return null; } };
    const H = (n) => D.helpers.find((h) => h.n === n), tint = (n) => TINT[(H(n) || { look: {} }).look.fur] || TINT.mint;
    const ICON = { look: "bi-search", act: "bi-lightning-charge", say: "bi-chat-left-text", note: "bi-pin-angle", woke: "bi-bell", calm: "bi-moon", nap: "bi-moon-stars", ask: "bi-question-circle", you: "bi-person", info: "bi-info-circle", done: "bi-check2-circle", fail: "bi-x-circle" };

    function bubble(h) { if (D.status === "ready") return h.job === "watch" ? (h.eyes.length > 1 ? `${h.eyes.length} things to watch` : h.eyes[0] || "") : h.job === "build" ? `Builds in ${h.project || "a new project"}` : ""; if (h.status === "ask") return h.question; if (BUSY.includes(h.status)) { const s = h.steps[h.steps.length - 1]; return h.doing && h.doing !== "Thinks" ? h.doing : s ? s.text : h.doing || ""; } if (h.status === "nap" || h.status === "watch" && h.job !== "watch") return h.doing; if (h.status === "watch" && h.alarm) return h.steps.length ? h.steps[h.steps.length - 1].text : ""; return ""; }
    function feel(f, h, before) {
      const s = h.status, z = s === "watch" && !h.alarm || s === "nap" || s === "pause" || s === "wait" && D.status === "run"; f.sleep(z); if (z) return;
      f.mood({ run: "think", build: "think", queue: "listen", ask: "worried", failed: "sad", stopped: "sad", done: "proud", watch: "worried" }[s] || "calm"); if (before && before !== s) f.act({ done: "cheer", failed: "shake", ask: "wave", queue: "hop", run: "nod", build: "hop" }[s] || "nod");
    }
    function numbers(h) { const x = []; if (h.job === "watch") x.push(one(h.looks, "look"), `AI woke ${one(h.wakes, "time")}`); if (h.tokens || h.limit) x.push(h.limit ? `${num(h.tokens)} of ${num(h.limit)} tokens` : one(h.tokens, "token")); return x.join(", "); }
    const said = (h) => (D.status === "ready" || D.status === "plan" ? { work: "Finds out", watch: "Keeps watch", build: "Builds" }[h.job] : h.status === "watch" ? (h.job !== "watch" ? "Waits for its moment" : h.alarm ? "Watches, something is wrong" : "Asleep, eyes open") : h.said);

    // they speak to each other: src and dst are numbers of helpers here (ai/talk.js)
    const pal = (n) => { const h = H(n); return h && P[h.id] ? P[h.id] : null; }, T = new AiTalk({ box: $("#agFloor"), find: (l, k) => pal(k === "src" ? l.n : l.to), others: (l) => (l.to ? [] : D.helpers.map((h) => P[h.id]).filter((p) => p && !p.fur.asleep)), after: () => { D.helpers.forEach((h) => { const p = P[h.id]; if (p) p.k = ""; }); floor(); } });
    let heard = null; function hear() { const r = D.talk || []; if (!r.length) return; const fresh = heard === null ? r.filter((l) => Date.now() - new Date(l.at) < 90000) : r.filter((l) => l.id > heard); heard = r[r.length - 1].id; if (fresh.length) T.play(fresh); }
    { const v = $("#agVoice"), show = () => { v.setAttribute("aria-pressed", T.loud); v.innerHTML = `<i class="bi bi-volume-${T.loud ? "up" : "mute"}"></i> ${T.loud ? "Voices on" : "Voices off"}`; }; v.onclick = () => { T.voice(!T.loud); show(); }; show(); $("#agHear").onclick = () => T.play((D.talk || []).slice(-6)); }

    function floor() {
      const box = $("#agFloor"), ids = D.helpers.map((h) => h.id);
      if (D.status === "plan" && !D.helpers.length) { if (!boss) { box.innerHTML = `<div class="ag-p run" style="width:270px"><div class="ag-bub"><span>Whom do I need for this?</span></div><div class="ag-body" style="height:180px"><canvas></canvas></div><b>Easy</b><em>Puts a team together</em></div>`; boss = new EasyFur($("canvas", box), { fur: "mint", shape: "fluffy", wear: "scarf", size: .6 }); boss.start(); boss.mood("think"); } return; }
      if (boss) { boss.destroy(); boss = null; box.innerHTML = ""; }
      Object.keys(P).forEach((k) => { if (!ids.includes(k)) { P[k].fur.destroy(); P[k].el.remove(); delete P[k]; } });
      D.helpers.forEach((h) => {
        let p = P[h.id];
        if (!p) { const el = document.createElement("button"); el.type = "button"; el.innerHTML = `<span class="aft"></span><div class="ag-bub"></div><div class="ag-body"><canvas></canvas></div><b></b><em></em><span class="mind"></span><span class="ag-tok"><i></i></span><span class="nums"></span>`; box.appendChild(el); p = P[h.id] = { el, fur: new EasyFur($("canvas", el), { ...h.look, size: h.boss ? .38 : .5 }) }; p.fur.start(); el.onclick = () => { pick = pick === h.n ? 0 : h.n; draw(); }; }
        const el = p.el, b = bubble(h); el.className = `ag-p ${h.status === "watch" && h.job !== "watch" ? "nap" : D.status === "run" || h.status !== "wait" ? h.status : ""}${pick === h.n ? " on" : ""}`; el.setAttribute("aria-pressed", pick === h.n);
        const set = (q, t) => { const e = $(q, el); if (e.textContent !== t) e.textContent = t; }; set("b", h.name); set("em", said(h)); set(".nums", numbers(h)); set(".mind", h.mind ? `thinks with ${h.mind}` : ""); const tk = $(".ag-tok", el); tk.hidden = !h.limit; $("i", tk).style.width = h.limit ? Math.min(100, h.tokens / h.limit * 100) + "%" : 0; el.classList.toggle("small", !!h.boss); set(".aft", h.boss ? `helps ${(H(h.boss) || {}).name || h.boss}` : h.after.length ? "after " + h.after.map((n) => (H(n) || {}).name || n).join(", ") : "");
        const bb = $(".ag-bub", el); if ((bb.textContent || "") !== b) bb.innerHTML = b ? `<span>${esc(b.length > 110 ? b.slice(0, 108) + "…" : b)}</span>` : "";
        const k = h.status + h.alarm + D.status; if (p.k !== k && !T.busy) { feel(p.fur, h, p.s); p.k = k; p.s = h.status; }
      });
    }

    function ask() {
      const q = D.helpers.filter((h) => h.status === "ask"), k = q.map((h) => h.id + h.question).join(); if (was.ask === k) return; was.ask = k;
      $("#agAsk").innerHTML = q.map((h) => `<form class="ag-q" data-id="${h.id}"><b>${esc(h.name)} asks: ${esc(h.question)}</b><div class="ag-in"><input maxlength="4000" placeholder="Your answer" aria-label="Your answer" required><button class="btn btn-success">Answer</button></div></form>`).join("");
      $$("form", $("#agAsk")).forEach((f) => (f.onsubmit = (e) => { e.preventDefault(); act("answer", { helper: f.dataset.id, text: $("input", f).value }); }));
    }

    function plan() {
      const box = $("#agPlan"); box.hidden = D.status !== "ready"; if (box.hidden) { was.plan = ""; return; }
      const k = JSON.stringify(D.helpers.map((h) => [h.id, h.task, h.after])) + D.error; if (was.plan === k) return; was.plan = k;
      box.innerHTML = (D.error ? `<p class="text-danger mt-3 mb-0">${esc(D.error)}</p>` : "") + `<div class="ag-plan">${D.helpers.map((h) => `<div class="ag-h"><div><b>${esc(h.name)}</b><small>${{ work: "finds out and reports", watch: `looks every ${h.every < 120 ? h.every + " seconds" : Math.round(h.every / 60) + " minutes"}`, build: "builds in " + esc(h.project || "a new project") }[h.job]}</small></div><div><textarea data-id="${h.id}" maxlength="4000" aria-label="What ${esc(h.name)} does">${esc(h.task)}</textarea>${h.eyes.length ? `<div class="ag-c">${h.eyes.map((e) => `<span>${esc(e)}</span>`).join("")}</div>` : ""}${h.job === "watch" && !h.think ? "<small>Tells you in plain words, without AI</small>" : ""}</div>${D.helpers.length > 1 ? `<button class="btn btn-sm btn-light" data-drop="${h.id}" aria-label="Without ${esc(h.name)}"><i class="bi bi-x-lg"></i></button>` : "<span></span>"}</div>`).join("")}</div>
        <div class="ag-go"><button class="btn btn-success" id="agStart"><i class="bi bi-play-fill"></i> Start</button>${B.policy === "off" ? "" : `<label class="form-check m-0"><input class="form-check-input" type="checkbox" id="agAct"${D.act ? " checked" : ""}> They may also act, ${B.policy === "auto" ? "small things at once, bigger ones after your yes" : "each time after your yes"}</label>`}${B.mail ? `<label class="form-check m-0"><input class="form-check-input" type="checkbox" id="agMail"> Tell me by e-mail, too (${esc(B.mail)})</label>` : ""}</div>
        ${B.ai.ok ? `<form class="ag-in mt-3" id="agChange"><input class="form-control" style="border:1px solid var(--ehs-line)" maxlength="2000" placeholder="Something different? For example: look every five minutes, and only at night" aria-label="What should be different"><button class="btn btn-light">Change</button></form>` : ""}`;
      $("#agStart").onclick = (e) => { e.target.disabled = true; act("start", { act: !!($("#agAct") || {}).checked, mail: !!($("#agMail") || {}).checked }).then((r) => { if (!r) e.target.disabled = false; }); };
      $$("textarea", box).forEach((t) => (t.onchange = () => t.value.trim() && act("task", { helper: t.dataset.id, text: t.value }))); $$("[data-drop]", box).forEach((b) => (b.onclick = () => act("drop", { helper: b.dataset.drop })));
      if ($("#agChange")) $("#agChange").onsubmit = (e) => { e.preventDefault(); const v = $("input", e.target).value.trim(); if (v) act("change", { text: v }); };
    }

    function result() {
      const box = $("#agResult"), t = D.result || (D.status === "failed" ? D.error : ""), k = t + JSON.stringify(D.links) + D.status; box.hidden = !t && !D.links.length; if (was.res === k) return; was.res = k;
      box.innerHTML = (t ? md(t) : "") + (D.links.length ? `<div class="links">${D.links.map(([a, u]) => `<a class="btn btn-sm btn-success" href="${esc(u)}">${esc(a)}</a>`).join("")}</div>` : "");
    }

    function talk() {
      const el = $("#agTalk"), rows = D.notes, k = rows.map((n) => n.id).join(); $("#agTalkBox").hidden = D.status === "ready" || D.status === "plan"; $("#agTell").hidden = D.status !== "run"; if (was.talk === k) return; was.talk = k; const low = el.scrollHeight - el.scrollTop - el.clientHeight < 60 || !el.children.length;
      el.innerHTML = rows.map((n) => { const long = n.text.length > 700, t = n.kind === "you" ? `<p>${esc(n.text)}</p>` : long ? `${md(n.text.slice(0, n.text.lastIndexOf("\n", 420) > 80 ? n.text.lastIndexOf("\n", 420) : 420))}<details><summary>Everything</summary>${md(n.text)}</details>` : md(n.text); return `<div class="ag-n ${n.kind} ${n.level}">${n.kind === "you" ? "" : `<div class="ag-dot" style="background:${n.n ? tint(n.n) : TINT.mint}">${esc(n.name[0])}</div>`}<div><small>${n.kind === "you" ? "You" : esc(n.name) + ({ woke: " woke up", found: " reports", ask: " asks", act: " acted", done: " is done", fail: " gave up", calm: " sees" }[n.kind] || "")}${n.to && H(n.to) ? ` to ${esc(H(n.to).name)}` : ""}, ${EK.when(n.at)}</small>${t}</div></div>`; }).join("") || `<p class="text-muted">Nobody has said anything yet.</p>`;
      if (low) el.scrollTop = el.scrollHeight;
    }

    function steps() {
      const hs = pick ? [H(pick)].filter(Boolean) : D.helpers, h = pick && H(pick); $("#agWhoIs").textContent = h ? h.name : "What they did";
      const rows = hs.flatMap((x) => x.steps.map((s) => ({ ...s, who: x.name }))).sort((a, b) => (a.t < b.t ? 1 : a.t > b.t ? -1 : 0)).slice(0, 80);
      let top = "";
      if (h && h.job === "watch" && D.status === "run") top = `<div class="mb-2 d-flex gap-2"><button class="btn btn-sm btn-light" data-do="${h.status === "pause" ? "resume" : "pause"}">${h.status === "pause" ? "Go on" : "Pause"}</button>${h.status === "watch" && B.ai.ok ? `<button class="btn btn-sm btn-light" data-do="now">Look into it now</button>` : ""}</div>`; else if (h && D.status === "run" && ["queue", "wait", "nap", "pause"].includes(h.status)) top = `<div class="mb-2"><button class="btn btn-sm btn-light" data-do="${h.status === "pause" ? "resume" : "pause"}">${h.status === "pause" ? "Go on" : "Pause"}</button></div>`;
      const now = hs.flatMap((x) => x.now || []).filter((x) => x.v !== "unknown" || x.learn !== null);
      const html = top + (now.length ? `<div class="ag-now">${now.map((x) => `<div>${esc(x.name)}<b>${esc(x.v)}</b>${x.learn !== null && x.learn < 100 ? `Learns what is normal at this hour<progress max="100" value="${x.learn}"></progress>` : ""}</div>`).join("")}</div>` : "") + (h && h.memory ? `<p><b>Keeps in mind:</b> ${esc(h.memory)}</p>` : "") + (h && h.eyes.length && !now.length ? `<div class="ag-c mb-2">${h.eyes.map((e) => `<span>${esc(e)}</span>`).join("")}</div>` : "") + rows.map((s) => `<div class="ag-s"><i class="bi ${ICON[s.k] || "bi-dot"}"></i><span>${pick || D.helpers.length < 2 ? "" : `<b>${esc(s.who)}</b> `}${esc(s.text)}</span><small>${new Date(s.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</small></div>`).join("");
      if (was.steps === html) return; was.steps = html; $("#agSteps").innerHTML = html || `<p class="text-muted">Nothing yet.</p>`; $$("[data-do]", $("#agSteps")).forEach((b) => (b.onclick = () => act(b.dataset.do, { helper: h.id })));
    }

    function draw() {
      $("#agTitle").textContent = D.title; $("#agSay").textContent = D.status === "failed" && !D.helpers.length ? D.error : D.say || D.wish;
      const on = D.status === "run" || D.status === "plan", b = on ? `<button class="btn btn-sm btn-light" data-b="stop"><i class="bi bi-stop-fill"></i> Stop</button>` : `${D.helpers.length && D.status !== "ready" ? `<button class="btn btn-sm btn-light" data-b="again"><i class="bi bi-arrow-repeat"></i> Once more</button>` : ""}<button class="btn btn-sm btn-light" data-b="delete"><i class="bi bi-trash"></i> Delete</button>`;
      if (was.b !== b) { was.b = b; $("#agBtns").innerHTML = b; $$("[data-b]").forEach((x) => (x.onclick = async () => { if (x.dataset.b === "delete" && !(await EK.confirm("Delete this job?", "The team, its result and its talk are deleted. Programs it built stay.", "Delete", true))) return; act(x.dataset.b); })); }
      floor(); hear(); $("#agEars").hidden = !(D.talk || []).length; ask(); plan(); result(); talk(); steps();
      $("#agFloor").hidden = !D.helpers.length && D.status !== "plan";
    }
    $("#agTell").onsubmit = (e) => { e.preventDefault(); const i = $("input", e.target), v = i.value.trim(); if (v) act("say", { text: v }).then((r) => { if (r) i.value = ""; }); };
    draw(); const look = every(async () => { D = await A.get(url + "state/"); draw(); }, () => (D.status === "plan" || D.helpers.some((h) => BUSY.includes(h.status)) ? 2500 : D.status === "run" ? 10000 : 60000));
  }
})();
