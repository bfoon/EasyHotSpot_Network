/* Easy, in the corner of every page: he sits, watches, answers, talks and brings the paper.
 *
 * Voice. "voice": the voices of your own device read the answer, and each word they reach moves his mouth. "chirp": he
 * talks in soft chirps, made here with two tones; works everywhere. "off": he mouths the words silently while they appear.
 * In all three the mouth forms the sounds of the words (SOUNDS below), not just open and shut.
 *
 * Quiet by nature: one small question to the box every 45 seconds, none while the tab is hidden. */
(function () {
  "use strict";
  const el = document.getElementById("easyCfg"); if (!el || window.top !== window.self || window.Easy) return;
  const C = JSON.parse(el.textContent), SIZE = { s: .44, m: .6, l: .84 }, W = EasyFur.W, H = EasyFur.H;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"'`]/g, (c) => "&#" + c.charCodeAt(0) + ";"), store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem("easy." + k)) ?? d; } catch (e) { return d; } }, set: (k, v) => { try { localStorage.setItem("easy." + k, JSON.stringify(v)); } catch (e) { /* private window */ } } };
  const sess = { get: (k, d) => { try { return JSON.parse(sessionStorage.getItem("easy." + k)) ?? d; } catch (e) { return d; } }, set: (k, v) => { try { sessionStorage.setItem("easy." + k, JSON.stringify(v)); } catch (e) { /* full */ } } };
  const csrf = () => (document.querySelector("input[name=csrfmiddlewaretoken]") || {}).value || "", wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const post = async (u, d) => { const r = await fetch(u, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf(), Accept: "application/json" }, body: JSON.stringify(d) }); return r.json(); };
  const here = (u) => typeof u === "string" && u[0] === "/" && u[1] !== "/" && u[1] !== "\\";

  // ------------------------------------------------------------ the shapes of sounds
  const SOUNDS = { A: { open: .98, wide: .15, tongue: .35 }, E: { open: .62, wide: .5, teeth: .3, tongue: .2 }, I: { open: .36, wide: 1, teeth: .6 }, O: { open: .78, round: .9 }, U: { open: .3, round: 1 }, M: { open: 0, wide: -.2 }, F: { open: .13, teeth: 1, wide: .1 },
    L: { open: .46, wide: .2, tongue: 1 }, T: { open: .3, tongue: 1, teeth: .5 }, S: { open: .17, wide: .6, teeth: .9 }, C: { open: .27, round: .6, teeth: .7 }, K: { open: .4, wide: .1 }, R: { open: .34, round: .5 }, _: { open: 0 } };
  const LETTERS = [[/^(th)/, "T"], [/^(sh|ch|tch|j|zh|dj)/, "C"], [/^(oo|ou|ew|ue|u|w)/, "U"], [/^(ee|ea|ie|ey|i|y)/, "I"], [/^(ai|ay|au|a|ä|à|â|á)/, "A"], [/^(oa|ow|oi|oy|o|ö|ó|ô)/, "O"], [/^(e|é|è|ê)/, "E"], [/^(ph|f|v)/, "F"], [/^(m|b|p)+/, "M"], [/^(l|d|t|n)+/, "L"], [/^(s|z|c|x|ç|ß)+/, "S"], [/^(r)+/, "R"], [/^(ck|k|g|h|q)+/, "K"]];
  const NUM = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];
  function sounds(word) {
    let w = word.toLowerCase().replace(/\d/g, (d) => NUM[d] + " ").replace(/%/g, " percent").replace(/([^aeiou])e(d|s)?\b/g, (m, a, b) => word.length > 3 ? a + (b || "") : m), out = [];
    while (w) { const hit = LETTERS.find((l) => l[0].test(w)); if (!hit) { w = w.slice(1); continue; } const m = w.match(hit[0])[0]; if (!out.length || out[out.length - 1][0] !== hit[1]) out.push([hit[1], "AEIOU".includes(hit[1]) ? 1.7 : hit[1] === "M" ? 1 : .8]); w = w.slice(m.length); }
    return out.length ? out : [["K", 1]];
  }
  const weight = (word) => sounds(word).reduce((a, b) => a + b[1], 0) + .7;

  // ------------------------------------------------------------ talking
  const Mouth = { queue: [], play(word, ms, at) { const s = sounds(word), sum = s.reduce((a, b) => a + b[1], 0); let t = at == null ? performance.now() : at; if (at == null) this.queue = []; for (const [k, w] of s) { const d = ms * w / sum; this.queue.push([t, k]); t += d; } this.queue.push([t, "_"]); this.tick(); },
    tick() { if (this.on) return; this.on = true; const f = () => { const now = performance.now(); let k = null; while (this.queue.length && this.queue[0][0] <= now) k = this.queue.shift()[1]; if (k) fur.mouth(SOUNDS[k]); if (this.queue.length) requestAnimationFrame(f); else this.on = false; }; requestAnimationFrame(f); }, stop() { this.queue = []; fur.mouth(SOUNDS._); } };
  let turn = 0, pace = 66, actx = null;                     // pace: milliseconds for one weight of sound, learned from the voice
  const words = (t) => [...t.matchAll(/\S+/g)].map((m) => ({ w: m[0], i: m.index }));
  function hush() { turn++; if ("speechSynthesis" in window) speechSynthesis.cancel(); if (chirps) { chirps.forEach((o) => { try { o.stop(); } catch (e) { /* over */ } }); chirps = null; } Mouth.stop(); fur.talking = false; }
  let chirps = null;
  /* Say a text. onword(index of the first letter not yet said) → promise, when he is done */
  async function say(text, o) {
    o = o || {}; hush(); const me = turn, how = o.how || C.voice, clean = text.replace(/https?:\/\/\S+/g, "").replace(/[“”"]/g, ""); fur.talking = true;
    const part = (from, to) => { if (o.onword) o.onword(Math.round(to / Math.max(1, clean.length) * text.length)); };
    try { if (how === "voice" && await voice(clean, me, part)) return; if (turn !== me) return; if (how === "chirp") await chirp(clean, me, part); else await silent(clean, me, part); } finally { if (turn === me) { fur.talking = false; Mouth.stop(); if (o.onword) o.onword(text.length); } }
  }
  async function silent(t, me, part) { const ws = words(t), k = Math.min(1, 5200 / (t.length * 34 || 1)); for (const { w, i } of ws) { if (turn !== me) return; const ms = weight(w) * 34 * k; part(i, i + w.length); Mouth.play(w, ms * .82); await wait(ms); if (/[.!?]$/.test(w)) await wait(130 * k); } }
  async function chirp(t, me, part) {
    const A = window.AudioContext || window.webkitAudioContext; if (!A) return silent(t, me, part); actx = actx || new A(); if (actx.state === "suspended") { await Promise.race([actx.resume().catch(() => 0), wait(150)]); if (actx.state !== "running") return silent(t, me, part); }
    const out = actx.createGain(); out.gain.value = .16; out.connect(actx.destination); let at = actx.currentTime + .05; const t0 = performance.now() + 50, a0 = at; chirps = []; const ws = words(t).slice(0, 90), plan = []; Mouth.queue = [];
    for (const [n, { w, i }] of ws.entries()) {
      const q = /\?/.test(w), end = /[.!?]$/.test(w), sy = sounds(w); plan.push([t0 + (at - a0) * 1000, i, w]); let d = 0;
      for (const [k, wt] of sy) { const len = .043 * wt; if ("AEIOU".includes(k)) { const base = { A: 520, E: 610, I: 760, O: 470, U: 430 }[k] * (1 + .1 * Math.sin(n * 1.7) + (q ? .28 : end ? -.12 : 0)), o1 = actx.createOscillator(), o2 = actx.createOscillator(), g = actx.createGain(), f = actx.createBiquadFilter();
          o1.type = "triangle"; o2.type = "sine"; f.type = "bandpass"; f.frequency.value = base * 2.1; f.Q.value = .9; for (const [oo, m] of [[o1, 1], [o2, 2.01]]) { oo.frequency.setValueAtTime(base * m * .88, at + d); oo.frequency.exponentialRampToValueAtTime(base * m * 1.12, at + d + len * .45); oo.frequency.exponentialRampToValueAtTime(base * m * .95, at + d + len); oo.connect(f); oo.start(at + d); oo.stop(at + d + len + .03); chirps.push(oo); }
          f.connect(g); g.connect(out); g.gain.setValueAtTime(.0001, at + d); g.gain.exponentialRampToValueAtTime(1, at + d + .014); g.gain.exponentialRampToValueAtTime(.0001, at + d + len + .025); } d += len; }
      Mouth.play(w, d * 1000, t0 + (at - a0) * 1000); at += d + (end ? .2 : /[,;:]$/.test(w) ? .11 : .045);
    }
    for (const [when, i, w] of plan) { const ms = when - performance.now(); if (ms > 0) await wait(ms); if (turn !== me) return; part(i, i + w.length); } await wait(Math.max(0, (at - actx.currentTime) * 1000));
  }
  const synth = window.speechSynthesis;
  function voices() { return synth ? synth.getVoices() : []; }
  function pickVoice(text) {
    const all = voices(), mine = store.get("voice", ""), lang = /[\u0600-\u06ff]/.test(text) ? "ar" : (C.lang || "en"); if (!all.length) return null;
    const own = all.find((v) => v.voiceURI === mine); if (own && own.lang.slice(0, 2) === lang) return own;
    const near = all.filter((v) => v.lang.slice(0, 2).toLowerCase() === lang), sc = (v) => (v.localService ? 2 : 0) + (/natural|premium|enhanced|neural|siri/i.test(v.name) ? 3 : 0) + (/female|zira|samantha|aria|jenny|libby|sonia|ava/i.test(v.name) ? 1 : 0);
    const ok = C.engine === "outside" ? near : near.filter((v) => v.localService);     // box only: a voice that lives on this device
    return (ok.length ? ok : []).sort((a, b) => sc(b) - sc(a))[0] || null;
  }
  async function voice(t, me, part) {
    if (!synth || navigator.userActivation && !navigator.userActivation.hasBeenActive) return false; if (!voices().length) await Promise.race([new Promise((r) => synth.addEventListener("voiceschanged", r, { once: true })), wait(700)]);
    const v = pickVoice(t); if (!v) return false;
    const pieces = []; let base = 0; for (const m of t.matchAll(/[^.!?…]+[.!?…]*\s*/g)) { let s = m[0]; while (s.length > 190) { const c = s.lastIndexOf(" ", 180); const k = c > 40 ? c : 180; pieces.push([s.slice(0, k), base]); base += k; s = s.slice(k); } pieces.push([s, base]); base += s.length; }
    for (const [s, off] of pieces) {
      if (turn !== me) return true; if (!s.trim()) continue;
      const ok = await new Promise((done) => {
        const u = new SpeechSynthesisUtterance(s), ws = words(s); u.voice = v; u.lang = v.lang; u.rate = store.get("rate", 1.04); u.pitch = store.get("pitch", 1.35); let begun = false, told = false, last = null, guess = 0, guard = setTimeout(() => done(begun), 3500 + s.length * 160);
        // some voices never say where they are: then his mouth runs by the pace it learned
        const free = async () => { const my = ++guess; for (const { w, i } of ws) { if (told || my !== guess || turn !== me) return; const ms = weight(w) * pace / u.rate; part(off + i, off + i + w.length); Mouth.play(w, ms * .9); await wait(ms + (/[,;:]$/.test(w) ? 120 : 0)); } };
        u.onstart = () => { begun = true; fur.talking = true; setTimeout(() => { if (!told) free(); }, 60); };
        u.onboundary = (e) => { if (e.name && e.name !== "word" || turn !== me) return; told = true; const now = performance.now(), it = ws.find((x) => x.i + x.w.length > e.charIndex) || ws[ws.length - 1]; if (last && now - last.t < 1500 && !/[.,;:!?]$/.test(last.w)) pace = pace * .8 + .2 * Math.max(30, Math.min(140, (now - last.t) * u.rate / weight(last.w))); last = { t: now, w: it.w }; part(off + it.i, off + it.i + it.w.length); Mouth.play(it.w, weight(it.w) * pace / u.rate * .92); };
        u.onend = () => { clearTimeout(guard); guess++; done(true); }; u.onerror = (e) => { clearTimeout(guard); guess++; done(begun || e.error === "canceled" || e.error === "interrupted"); }; speak = u; synth.speak(u);
      });
      if (!ok) return false;
    }
    return true;
  }
  let speak = null;                                          // kept, or some browsers forget the utterance half way

  // ------------------------------------------------------------ his place on the page
  const root = document.createElement("div"); root.id = "easy"; root.className = "easy sz-" + C.size; root.setAttribute("role", "complementary"); root.setAttribute("aria-label", C.name);
  root.innerHTML = `<div class="ez-bubble" role="status" aria-live="polite" hidden></div>
    <section class="ez-panel" aria-label="Talk with ${esc(C.name)}" hidden><header><b>${esc(C.name)}</b><span class="ez-state"></span><button type="button" data-ez="voice"></button><a href="/buddy/paper/" title="Your newspaper" aria-label="Your newspaper"><i class="bi bi-newspaper"></i></a><a href="/buddy/" title="How he looks and talks" aria-label="Settings"><i class="bi bi-sliders"></i></a><button type="button" data-ez="close" title="Close" aria-label="Close"><i class="bi bi-x-lg"></i></button></header>
      <div class="ez-log" aria-live="polite"></div><div class="ez-chips"></div><form><button type="button" data-ez="mic" title="Talk to him" aria-label="Talk to him"><i class="bi bi-mic"></i></button><input type="text" maxlength="600" autocomplete="off" placeholder="Ask, or say: open, find, play, analyse…" aria-label="Your question"><button class="send" title="Send" aria-label="Send"><i class="bi bi-arrow-up"></i></button></form></section>
    <div class="ez-pet"><canvas aria-hidden="true"></canvas><button type="button" class="ez-hit" aria-label="Talk with ${esc(C.name)}" aria-expanded="false"></button><span class="ez-badge" hidden></span></div>`;
  document.body.append(root); document.body.classList.add("has-easy");
  const $ = (s) => root.querySelector(s), pet = $(".ez-pet"), hit = $(".ez-hit"), panel = $(".ez-panel"), bubble = $(".ez-bubble"), log = $(".ez-log"), chips = $(".ez-chips"), input = $("input"), form = $("form"), stateEl = $(".ez-state");
  const small = () => innerWidth < 600, scale = () => SIZE[C.size] * (small() ? .74 : 1), fur = new EasyFur($("canvas"), { fur: C.fur, wear: C.wear, shape: C.shape, size: scale() });
  let pos = store.get("pos", null), mood = "calm", lastUse = Date.now(), open = false, queue = [], busy = false;
  function place() {
    const w = W * scale(), h = H * scale(), m = small(); let x = m ? 0 : 38, y = innerHeight - h + 3;      // his own corner: bottom left
    if (pos && C.movable) { x = pos.x * (innerWidth - w); y = pos.y * (innerHeight - h) + (pos.y > .985 ? 3 : 0); }
    x = Math.max(-14, Math.min(innerWidth - w + 14, x)); y = Math.max(0, Math.min(innerHeight - h + 3, y)); pet.style.width = w + "px"; pet.style.height = h + "px"; pet.style.transform = `translate(${Math.round(x)}px,${Math.round(y)}px)`; pet._at = [x, y, w, h];
    const pw = Math.min(376, innerWidth - 16), ph = Math.min(560, innerHeight - 24); panel.style.width = pw + "px"; let px, bot;
    if (m) { px = 8; bot = Math.max(8, innerHeight - y - 12); if (innerHeight - bot < 330) bot = 8; } else { const right = x + w + pw + 12 < innerWidth; px = right ? x + w - 6 : Math.max(8, x - pw + 6); bot = Math.max(14, innerHeight - (y + h) + 14); if (bot + 360 > innerHeight) bot = Math.max(14, innerHeight - 380); }
    panel.style.left = px + "px"; panel.style.bottom = bot + "px"; panel.style.maxHeight = Math.min(ph, innerHeight - bot - 12) + "px";
    const left = x + w / 2 < innerWidth / 2, over = y < 150; bubble.className = "ez-bubble " + (left ? "l" : "r") + (over ? " under" : ""); bubble.style.left = left ? Math.max(8, x + w * .52) + "px" : "auto"; bubble.style.right = left ? "auto" : Math.max(8, innerWidth - x - w * .48) + "px"; bubble.style.bottom = over ? "auto" : innerHeight - y - h * .1 + "px"; bubble.style.top = over ? y + h * .92 + "px" : "auto";
  }
  addEventListener("resize", () => { fur.resize(scale()); place(); });

  // carry him, stroke him, tap him
  let drag = null, stroke = 0;
  const wakeUp = () => { lastUse = Date.now(); if (fur.asleep) { fur.sleep(false); fur.mood(mood); } };
  hit.addEventListener("pointerdown", (e) => { if (e.button) return; drag = { x: e.clientX, y: e.clientY, at: pet._at.slice(), go: false, lx: e.clientX, id: e.pointerId }; wakeUp(); });
  addEventListener("pointermove", (e) => {
    if (e.pointerType !== "touch" || drag) fur.look(e.clientX, e.clientY);
    if (drag && C.movable && e.pointerId === drag.id) { const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (!drag.go && Math.hypot(dx, dy) > 7) { drag.go = true; try { hit.setPointerCapture(e.pointerId); } catch (x) { /* gone */ } hideBubble(); root.classList.add("carry"); } if (drag.go) { const w = drag.at[2], h = drag.at[3], x = Math.max(-14, Math.min(innerWidth - w + 14, drag.at[0] + dx)), y = Math.max(-6, Math.min(innerHeight - h + 3, drag.at[1] + dy)); pet._at = [x, y, w, h]; pet.style.transform = `translate(${x}px,${y}px)`; fur.grab(true, (e.clientX - drag.lx) * 14); drag.lx = e.clientX; } }
    else if (!drag && e.target === hit && e.pointerType === "mouse") { const b = hit.getBoundingClientRect(); if (e.clientY < b.top + b.height * .45) { stroke += Math.abs(e.movementX) + Math.abs(e.movementY); if (stroke > 160) { stroke = 0; fur.pet(.16); wakeUp(); } } }
  }, { passive: true });
  const drop = () => { if (!drag) return; const d = drag; drag = null; root.classList.remove("carry"); if (d.go) { fur.grab(false); const [x, y, w, h] = pet._at; pos = { x: x / Math.max(1, innerWidth - w), y: y / Math.max(1, innerHeight - h) }; store.set("pos", pos); place(); setTimeout(() => { hit._moved = false; }, 60); hit._moved = true; } };
  addEventListener("pointerup", drop); addEventListener("pointercancel", drop);
  hit.addEventListener("click", () => { if (hit._moved) return; wakeUp(); open ? close() : show(); });
  hit.addEventListener("keydown", (e) => { const k = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[e.key]; if (!k || !C.movable) return; e.preventDefault(); const [x, y, w, h] = pet._at; pos = { x: Math.max(0, Math.min(1, (x + k[0]) / (innerWidth - w))), y: Math.max(0, Math.min(1, (y + k[1]) / (innerHeight - h))) }; store.set("pos", pos); place(); });

  // ------------------------------------------------------------ the talk
  let talk = sess.get("talk", []);
  const STARTERS = ["How is the box?", "What is using the processor?", "Play the last 24 hours", "Deep analysis of the box", "Who is online?", "What can I do on this page?"];
  function line(m) {
    const d = document.createElement("div"); d.className = "ez-m " + (m.me ? "me" : "he"); const p = document.createElement("p"); p.textContent = m.t; d.append(p);
    if (m.bars && m.bars.length) { const top = Math.max(...m.bars.map((b) => +b[1] || 0), 1), pct = m.bars.every((b) => /%$/.test(b[2])); const g = document.createElement("div"); g.className = "ez-bars"; g.innerHTML = m.bars.map((b) => `<span>${esc(b[0])}</span><i><u style="width:${Math.max(3, 100 * b[1] / (pct ? 100 : top))}%"></u></i><b>${esc(b[2])}</b>`).join(""); d.append(g); }
    if (m.heads) { const g = document.createElement("ul"); g.className = "ez-heads"; g.innerHTML = m.heads.map((x) => `<li>${esc(x)}</li>`).join(""); d.append(g); }
    if (m.links && m.links.length) { const l = document.createElement("div"); l.className = "ez-links"; l.innerHTML = m.links.filter((x) => here(x[1])).map((x) => `<a href="${esc(x[1])}"${x[2] ? ` data-point="${esc(x[2])}"` : ""}>${esc(x[0])}</a>`).join(""); d.append(l); }
    log.append(d); log.scrollTop = log.scrollHeight; return p;
  }
  const keep = (m) => { talk.push(m); talk = talk.slice(-24); sess.set("talk", talk); };
  function setChips(c) { chips.innerHTML = (c || []).slice(0, 6).map((x) => `<button type="button">${esc(x)}</button>`).join(""); }
  function voiceBtn() { const b = $("[data-ez=voice]"), k = { off: ["bi-volume-mute", "He is quiet. Click: soft chirps"], chirp: ["bi-music-note-beamed", "He chirps. Click: a real voice"], voice: ["bi-volume-up", "He talks. Click: quiet"] }[C.voice]; b.innerHTML = `<i class="bi ${k[0]}"></i>`; b.title = k[1]; b.setAttribute("aria-label", k[1]); }
  function show(quiet) { open = true; panel.hidden = false; hideBubble(); badge(0); hit.setAttribute("aria-expanded", "true"); log.innerHTML = ""; if (!talk.length) { keep({ t: `Hi, I'm ${C.name}! Ask me about the box, or tell me what news you like.` }); fur.act("wave"); } talk.forEach(line); setChips(talk.length < 3 ? STARTERS : []); place(); fur.mood("happy"); if (!quiet && !small()) input.focus(); sess.set("open", true); }
  function close() { open = false; panel.hidden = true; hit.setAttribute("aria-expanded", "false"); hush(); stopEar(); sess.set("open", false); fur.mood(mood); }
  async function answer(r, quiet) {
    const m = { t: r.text || "Hmm.", bars: r.bars, links: r.links }; keep(m); fur.mood(r.mood || "happy"); if (r.act === "sleep") setTimeout(() => { close(); fur.sleep(true); lastUse = 0; }, 2200); else if (r.act) fur.act(r.act);
    const p = line({ ...m, t: "" }), a = document.createElement("span"), b = document.createElement("span"); b.className = "ez-soon"; a.textContent = ""; b.textContent = m.t; p.append(a, b); setChips(r.chips); log.scrollTop = log.scrollHeight;
    const my = say(m.t, { onword: (n) => { a.textContent = m.t.slice(0, n); b.textContent = m.t.slice(n); } });
    if (r.go && (here(r.go) || r.go === "back")) { if (r.point) aim(r.point); if (innerWidth < 600) sess.set("open", false); setTimeout(() => { if (r.go === "back") history.back(); else location.href = r.go; }, C.voice === "off" ? 700 : 1500); return; }
    if (r.paper) press(r.paper); await my; if (!quiet) setTimeout(() => { if (!fur.talking) fur.mood(open ? "happy" : mood); }, 1500);
  }
  async function press(id) {
    const p = line({ t: "Printing…" }); p.parentNode.classList.add("press"); fur.mood("think");
    for (let i = 0; i < 150; i++) { await wait(i < 10 ? 1200 : 3000); let d; try { d = await (await fetch(`/buddy/paper/${encodeURIComponent(id)}/state.json`)).json(); } catch (e) { continue; } if (d.state === "printing") continue; p.parentNode.remove(); if (d.state === "ready") { told.add(id); fur.act("paper"); const m = { t: "Hot off the press!", heads: d.heads, links: [["Read your newspaper", d.url]] }; keep(m); if (open) { line(m); fur.mood("proud"); say(m.t + " " + (d.heads[0] || "")); } else notice({ text: "Your newspaper is ready!", links: m.links, mood: "proud", act: "paper" }); } else { const m = { t: d.note || "No news came in.", mood: "sad" }; answer({ text: m.t, mood: "sad" }); } return; }
  }
  const told = new Set();
  async function send(text) {
    text = text.trim(); if (!text || busy) return; busy = true; wakeUp(); hush(); keep({ me: 1, t: text }); line({ me: 1, t: text }); input.value = ""; setChips([]); fur.mood("think"); stateEl.textContent = "thinking…"; const dots = line({ t: "" }); dots.parentNode.classList.add("dots"); dots.innerHTML = "<i></i><i></i><i></i>";
    try {
      let r = await post("/buddy/ask/", { text, page: location.pathname });
      if (r.job) { const j = r.job; let n = 0; r = { state: "run" }; while (r.state !== "done" && n < 700) { await wait(n < 20 ? 450 : 900); n++; try { r = await (await fetch(`/buddy/job/${j}/`)).json(); } catch (e) { continue; } if (r.text && r.state !== "done") { if (dots.parentNode.classList.contains("dots")) dots.parentNode.classList.remove("dots"); dots.textContent = r.text; log.scrollTop = log.scrollHeight; } } if (r.state !== "done") r = { text: "That takes me too long. Ask me something smaller?", mood: "sad" }; }
      dots.parentNode.remove(); stateEl.textContent = ""; busy = false; await answer(r.error && !r.text ? { text: "I can't answer that for your account.", mood: "sad" } : r); if (hands && open) listen();
    } catch (e) { dots.parentNode.remove(); busy = false; stateEl.textContent = ""; answer({ text: "The box does not answer me. Is it restarting?", mood: "worried" }); }
  }
  // He takes you to a page and points at the thing you asked for. The name travels in this tab only, for half a minute.
  function aim(t) { sess.set("point", { t: String(t).slice(0, 80), at: Date.now() }); }
  root.addEventListener("click", (e) => { const a = e.target.closest("a[data-point]"); if (a) aim(a.dataset.point); }, true);
  async function arrive() {
    const p = sess.get("point", null); sess.set("point", null); if (!p || Date.now() - p.at > 30000) return; const want = p.t.toLowerCase(), area = document.querySelector(".ehs-content") || document.querySelector("main"); if (!area || !want) return;
    for (let i = 0; i < 14; i++) { const w = document.createTreeWalker(area, NodeFilter.SHOW_TEXT); let best = null;
      for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.trim().toLowerCase(); if (!t.includes(want) || !n.parentElement.offsetParent || n.parentElement.closest("script, style, option, h1")) continue; if (!best || t.length < best.nodeValue.trim().length) best = n; if (t === want) break; }
      if (best) { const x = best.parentElement.closest("tr, li, article, .list-group-item, .card, .ehs-card, a, button") || best.parentElement; x.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); x.classList.add("ez-found"); setTimeout(() => { const b = x.getBoundingClientRect(); fur.look(b.left + b.width / 2, b.top); fur.act("hop"); }, 500); setTimeout(() => x.classList.remove("ez-found"), 5200); return; }
      await wait(300); }
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); hands = false; send(input.value); });
  input.addEventListener("focus", () => { if (!busy) fur.mood("listen"); }); input.addEventListener("input", () => { lastUse = Date.now(); });
  chips.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) send(b.textContent); });
  root.addEventListener("click", (e) => { const b = e.target.closest("[data-ez]"); if (!b) return; const k = b.dataset.ez;
    if (k === "close") close(); if (k === "mic") { if (ear) { hands = false; stopEar(); } else { hands = true; listen(); } } if (k === "hide") hideBubble(true);
    if (k === "voice") { C.voice = { off: "chirp", chirp: "voice", voice: "off" }[C.voice]; voiceBtn(); post("/buddy/me/", { voice: C.voice }).catch(() => 0); if (C.voice === "off") hush(); else say(C.voice === "chirp" ? "Like this?" : "Hello! This is my real voice.").then(() => { if (C.voice === "voice" && !pickVoice("a")) line({ t: "This device has no voice of its own for me, so I only move my lips. Try the chirps." }); }); } });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && open && root.contains(document.activeElement)) { close(); hit.focus(); } });

  // ------------------------------------------------------------ listening
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition; let ear = null, hands = false;
  function stopEar() { if (ear) { const x = ear; ear = null; try { x.abort(); } catch (e) { /* over */ } } $("[data-ez=mic]").classList.remove("on"); if (!busy) stateEl.textContent = ""; }
  async function listen() {
    if (!SR) { hands = false; return answer({ text: "This browser cannot turn speech into text. Chrome, Edge and Safari can.", mood: "sad" }); }
    if (!window.isSecureContext) { hands = false; return answer({ text: `Browsers only let me hear you on a secure address. Open https://${location.hostname}, or just type.`, mood: "sad" }); }
    const lang = { en: "en-US", fr: "fr-FR", de: "de-DE", es: "es-ES", pt: "pt-PT", ar: "ar-SA" }[C.lang] || "en-US"; let onDevice = false;
    try { if (SR.available && await SR.available({ langs: [lang], processLocally: true }) === "available") onDevice = true; } catch (e) { /* an older browser */ }
    if (!onDevice && !store.get("mic", false)) { setChips([]); const d = line({ t: "To understand speech, your browser sends the sound to its maker (Google, Microsoft or Apple). The box does not get it. All right?" }).parentNode, l = document.createElement("div"); l.className = "ez-links"; l.innerHTML = `<button type="button">Yes, listen</button><button type="button">No</button>`; d.append(l); log.scrollTop = log.scrollHeight; const yes = await new Promise((r) => l.addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") r(e.target === l.firstChild); })); d.remove(); if (!yes) { hands = false; return; } store.set("mic", true); }
    hush(); stopEar(); const r = new SR(); ear = r; r.lang = lang; r.interimResults = true; if (onDevice) r.processLocally = true; let text = ""; fur.mood("listen"); $("[data-ez=mic]").classList.add("on"); stateEl.textContent = "listening…";
    r.onresult = (e) => { text = [...e.results].map((x) => x[0].transcript).join(" "); input.value = text; lastUse = Date.now(); };
    r.onerror = (e) => { if (e.error === "not-allowed" || e.error === "service-not-allowed") { hands = false; stopEar(); answer({ text: "The browser did not let me use the microphone.", mood: "sad" }); } else if (e.error === "network") { hands = false; stopEar(); answer({ text: "Speech needs the internet in this browser, and it is not there. You can type.", mood: "sad" }); } };
    r.onend = () => { if (ear !== r) return; ear = null; $("[data-ez=mic]").classList.remove("on"); stateEl.textContent = ""; if (text.trim()) send(text); else { hands = false; fur.mood("happy"); } };
    try { r.start(); } catch (e) { stopEar(); }
  }

  // ------------------------------------------------------------ telling you what is new
  function badge(n) { const b = $(".ez-badge"); b.hidden = !n; b.textContent = n || ""; }
  let bubbleT = 0;
  function hideBubble(next) { clearTimeout(bubbleT); bubble.hidden = true; if (next && queue.length) setTimeout(() => notice(queue.shift()), 500); }
  function notice(x) {
    if (open) { answer(x, true); return; } if (!bubble.hidden) { queue.push(x); badge(queue.length); return; } wakeUp(); mood = x.mood === "worried" ? "worried" : mood; fur.mood(x.mood || "happy"); if (x.act) fur.act(x.act);
    bubble.innerHTML = `<p></p><div class="ez-links">${(x.links || []).filter((l) => here(l[1])).map((l) => `<a href="${esc(l[1])}">${esc(l[0])}</a>`).join("")}</div><button type="button" data-ez="hide" aria-label="Close"><i class="bi bi-x"></i></button>`; bubble.hidden = false; place(); const p = bubble.querySelector("p"), s = document.createElement("span"), r = document.createElement("span"); r.className = "ez-soon"; r.textContent = x.text; p.append(s, r);
    keep({ t: x.text, links: x.links }); say(x.text, { onword: (n) => { s.textContent = x.text.slice(0, n); r.textContent = x.text.slice(n); } }); bubbleT = setTimeout(() => { hideBubble(true); fur.mood(mood); }, 7000 + x.text.length * 55); badge(queue.length);
  }
  async function pulse() {
    if (document.hidden) return; try { const d = await (await fetch("/buddy/pulse/", { headers: { Accept: "application/json" } })).json(); if (d.mood) { mood = d.mood; if (!open && !fur.asleep && bubble.hidden) fur.mood(mood); } (d.items || []).forEach((x) => { const id = ((x.links || [])[0] || [])[1] || ""; if (x.act === "paper" && [...told].some((t) => id.includes(t))) return; notice(x); }); } catch (e) { /* the box is busy; next time */ }
  }
  setInterval(pulse, 45000); setTimeout(pulse, 2500); document.addEventListener("visibilitychange", () => { if (!document.hidden) pulse(); });
  // a life of his own, between the questions
  setInterval(() => { if (document.hidden || open || fur.talking || drag || !bubble.hidden) return; const idle = Date.now() - lastUse, night = new Date().getHours() >= 23 || new Date().getHours() < 5; if (!fur.asleep && idle > (night ? 60000 : 240000)) { fur.act("yawn"); setTimeout(() => { if (!open && Date.now() - lastUse > 30000) fur.sleep(true); }, 2400); } else if (!fur.asleep && Math.random() < .12) fur.act(["sneeze", "yawn", "shake", "nod"][Math.random() * 4 | 0]); }, 9000);
  hit.addEventListener("pointerenter", () => { if (fur.asleep) { wakeUp(); fur.act("shake"); } }); document.addEventListener("click", () => { if (!fur.asleep) lastUse = Date.now(); }, { passive: true });

  voiceBtn(); place(); fur.mood("calm"); fur.start(); root.classList.add("in"); if (sess.get("open", false)) show(true); setTimeout(arrive, 350);
  window.Easy = { say, hush, fur, notice, voices, pickVoice, store, C, home() { pos = null; store.set("pos", null); place(); }, dress(d) { Object.assign(C, d); if (d.fur || d.wear || d.shape) fur.dress(C.fur, C.wear, C.shape); if (d.size) { root.className = root.className.replace(/sz-\w/, "sz-" + C.size); fur.resize(scale()); fur.bake(); } voiceBtn(); place(); }, ask(t) { if (!open) show(true); send(t); } };
})();
