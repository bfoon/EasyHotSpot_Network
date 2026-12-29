/* The partner app. The same file runs in the Android app (mobile_partner/), in a phone's browser (/fv/app/) and on the
   box's own "Scan" page. It scans or takes a typed code, shows what the voucher is, asks for the bill, the amount or the
   payment when the voucher needs it, and books it on the box: directly on the office network, else through TapTap. */
(function () {
  "use strict";
  const N = window.EHSNative || null, BOX = window.FV_BOX || null, root = document.getElementById("fv"), VER = "1.1";
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (s, r) => (r || root).querySelector(s), $$ = (s, r) => [...(r || root).querySelectorAll(s)];
  const P = { scan: '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M4 12h16"/>', list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>', gear: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6 8-6s8 2 8 6"/>', lamp: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.8.8 1 1.5 1 2.5h6c0-1 .2-1.700 1-2.5A6 6 0 0 0 12 3z"/>', cam: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    fuel: '<path d="M5 21V5a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1v16M3 21h13M8 8h3M14 12h2a2 2 0 0 1 2 2v3a1.5 1.5 0 0 0 3 0V9l-3-3"/>', discount: '<path d="M6 18 18 6"/><circle cx="7.5" cy="7.5" r="2.5"/><circle cx="16.5" cy="16.5" r="2.5"/>', show: '<path d="M3 7h18v3a2 2 0 0 0 0 4v3H3v-3a2 2 0 0 0 0-4zM14 7v10"/>', gift: '<path d="M4 11h16v9H4zM3 7h18v4H3zM12 7v13M12 7c-3 0-5-1-5-3s4-2 5 3c1-5 5-5 5-3s-2 3-5 3"/>', meal: '<path d="M7 3v18M4 3v5a3 3 0 0 0 6 0V3M17 21V3c-3 1-4 4-4 9h4"/>', transport: '<path d="M5 17V6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v11zM5 11h14M8 17v3M16 17v3"/>', loyalty: '<path d="m12 3 2.700 5.600 6.300.8-4.600 4.300 1.200 6.200L12 17l-5.600 2.900 1.200-6.200L3 9.400l6.300-.8z"/>', tag: '<path d="M3 12V4h8l10 10-8 8z"/><path d="M7.5 8.5h.01"/>' };
  const ic = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${P[n] || P.tag}</svg>`;
  const store = { get(k) { try { return JSON.parse(localStorage.getItem("fv." + k)); } catch (e) { return null; } }, set(k, v) { try { v === null ? localStorage.removeItem("fv." + k) : localStorage.setItem("fv." + k, JSON.stringify(v)); } catch (e) { /* private window */ } } };
  let S = store.get("state") || {}, me = null, tab = "scan", stopCam = null, busy = false;
  let given = {}; try { given = N ? JSON.parse(N.config() || "{}") : {}; } catch (e) { given = {}; }
  const keep = () => store.set("state", S);
  const money = (n) => (me && me.currency ? me.currency + " " : "") + (+n || 0).toLocaleString("en", { minimumFractionDigits: (+n || 0) % 1 ? 2 : 0, maximumFractionDigits: 2 });
  const day = (t) => new Date(t).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const buzz = (p) => { try { N ? N.buzz(Array.isArray(p) ? 260 : p) : navigator.vibrate && navigator.vibrate(p); } catch (e) { /* none */ } };
  let au; const beep = (good) => { try { au = au || new (window.AudioContext || window.webkitAudioContext)(); const t = au.currentTime; (good ? [[880, 0], [1320, .11]] : [[220, 0], [170, .18]]).forEach(([f, d]) => { const o = au.createOscillator(), g = au.createGain(); o.frequency.value = f; o.type = good ? "sine" : "square"; g.gain.setValueAtTime(good ? .25 : .1, t + d); g.gain.exponentialRampToValueAtTime(.001, t + d + .18); o.connect(g).connect(au.destination); o.start(t + d); o.stop(t + d + .2); }); } catch (e) { /* silent phone */ } };
  const newRef = () => { const a = new Uint8Array(16); crypto.getRandomValues(a); return [...a].map((x) => x.toString(16).padStart(2, "0")).join(""); };

  // ───────────────────────── reaching the box ─────────────────────────
  const waiting = {}; let seq = 0;
  const REASON = { UnknownHostException: "address not found: is this phone online?", ConnectException: "nothing answers there", SocketTimeoutException: "no answer in time", NoRouteToHostException: "not on this network", SSLHandshakeException: "its certificate is not accepted", SSLException: "the secure connection failed" };
  const hostOf = (u) => u.replace(/^https?:\/\//, "").split("/")[0];
  window.__http = (id, status, text) => { const w = waiting[id]; delete waiting[id]; w && w(status, text); };
  function send(url, body, ms, key) {                                            // → [status, data]; throws when nobody answers
    const head = { "Content-Type": "application/json", "X-FV-App": (N ? "android " : "web ") + VER };
    if (key) head.Authorization = "Bearer " + key; if (BOX) { head["X-CSRFToken"] = BOX.csrf; head["x-requested-with"] = "fetch"; }
    const parse = (st, t) => { let d; try { d = JSON.parse(t); } catch (e) { d = null; } if (!d || typeof d.ok !== "boolean") throw new Error((d && d.error) || `answered with something else (${st})`); return [st, d]; };   // a router's page or the relay's own "box does not answer"
    if (N) return new Promise((ok, no) => { const id = String(++seq); waiting[id] = (st, t) => { try { st ? ok(parse(st, t)) : no(new Error(REASON[t] || t || "no answer")); } catch (e) { no(e); } }; N.http(id, url, JSON.stringify(head), JSON.stringify(body || {}), ms); });
    const c = new AbortController(), t = setTimeout(() => c.abort(), ms);
    return fetch(url, { method: "POST", headers: head, body: JSON.stringify(body || {}), signal: c.signal, credentials: BOX ? "same-origin" : "omit", cache: "no-store" }).then(async (r) => parse(r.status, await r.text())).finally(() => clearTimeout(t));
  }
  const here = () => location.origin + location.pathname.replace(/\/app\/.*$/, "");
  const bases = () => (N ? S.bases || [] : [{ via: "here", url: here() }]);
  let last = null, lastAt = 0;
  async function call(path, body, setup) {
    const list = BOX ? [{ url: BOX.url }] : (setup || bases()).slice(); if (last && Date.now() - lastAt < 90000) list.sort((a, b) => (b.url === last) - (a.url === last));
    const why = []; if (!list.length) why.push("this phone has no address yet");
    for (const b of list) {
      let r; try { r = await send(b.url.replace(/\/$/, "") + (BOX ? "/" + path + "/" : "/api/" + path), body, b.via === "network" && list.length > 1 ? 3500 : 20000, setup ? "" : S.key); } catch (e) { why.push(`${hostOf(b.url)}: ${e.name === "AbortError" ? "no answer in time" : e.message}`); continue; }
      const [st, d] = r; last = b.url; lastAt = Date.now(); line(true, b.via);
      if (d.ok) return d;
      const e = new Error(d.error || "That did not work."); e.code = d.code; e.voucher = d.voucher;
      if (st === 401 && !setup) { S = {}; me = null; keep(); hello(e.message); }
      throw e;
    }
    line(false); const e = new Error("The voucher office cannot be reached."); e.code = "away"; e.why = why.join("\n") + (list.length && !BOX && !list.some((b) => b.via !== "network") ? "\nThis app only knows the office network. Elsewhere it needs a new setup code." : ""); throw e;
  }
  function line(ok, via) { const n = $(".fv-link"); if (!n) return; n.className = "fv-link" + (ok ? "" : " off"); n.textContent = ok ? (via === "relay" ? "Online" : "Connected") : "No connection"; }

  // ───────────────────────── first start ─────────────────────────
  /* what a setup QR or link holds → {s: code, bases} */
  function setupOf(t) {
    t = String(t || "").trim();
    try { const j = JSON.parse(t); if (j.fv && j.s) return { s: j.s, bases: (j.b || []).map((u) => ({ via: /\/gw\//.test(u) ? "relay" : "network", url: u })) }; } catch (e) { /* a link then */ }
    const m = t.match(/^(https?:\/\/.+?)\/(?:get\/|app\/#)([\w-]{16,40})(?:\/app\.apk)?$/); return m ? { s: m[2], bases: [{ via: /\/gw\//.test(m[1]) ? "relay" : "network", url: m[1] }] } : null;
  }
  async function join(setup, name, say) {
    const d = await call("pair", { setup: setup.s, name, device: N ? N.device() : "" }, N ? setup.bases : [{ via: "here", url: here() }]);
    S = { key: d.key, bases: setup.bases, setup: setup.s, name, given: given.setup || "" }; took(d); keep(); say && say(); shell();
  }
  function took(d) { me = d; if (d.bases && d.bases.length) S.bases = d.bases.concat((S.bases || []).filter((o) => !d.bases.some((n) => n.via === o.via))); /* the office address from the setup stays when the box was asked from outside */ S.me = d; keep(); paint(d.partner); }
  function paint(p) { const c = /^#[0-9a-f]{6}$/i.test(p.color || "") ? p.color : "#0b7a4b", v = [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)); root.style.setProperty("--c", c); root.style.setProperty("--on", v[0] * .299 + v[1] * .587 + v[2] * .114 > 165 ? "#111" : "#fff"); }
  const logo = (p) => `<span class="fv-logo">${/^data:image\/png;base64,[\w+/=]+$/.test(p.logo || "") ? `<img alt="" src="${p.logo}">` : esc((p.name || "V").split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase())}</span>`;
  function hello(err, fresh) {
    quit(); const hash = decodeURIComponent(location.hash.slice(1)); let ready = fresh ? null : given.setup ? { s: given.setup, bases: given.bases || [] } : /^[\w-]{16,40}$/.test(hash) ? { s: hash, bases: [] } : null; const p = { name: given.partner || "", color: given.color || "", logo: given.logo || "" }; paint(p);
    const form = () => { root.innerHTML = `<div class="fv-main"><form class="fv-hello">${p.name ? logo(p) : `<span class="fv-logo">${ic("show")}</span>`}<h1>${p.name ? esc(p.name) : "Voucher scanner"}</h1>${err ? `<div class="fv-err" role="alert" style="white-space:pre-line">${esc(err)}</div>` : ""}
      ${ready ? `<p>One question, then you can scan: what should this phone be called?</p><input name="n" maxlength="60" placeholder="Till 1, or your name" autocomplete="off" required><button class="fv-btn main wide">Start</button><button type="button" class="fv-btn" data-other>Use another setup code</button>` : `<p>Scan the setup code you were given, or paste the setup link.</p><button type="button" class="fv-btn main wide" data-scan>${ic("scan")} Scan the setup code</button><input name="l" placeholder="Setup link" autocomplete="off" autocapitalize="off"><button class="fv-btn wide">Connect</button>`}${me && S.key ? '<button type="button" class="fv-btn" data-back>Back</button>' : ""}</form></div>`;
      if ($("[data-back]")) $("[data-back]").onclick = () => shell();
      const f = $("form"), o = $("[data-other]"), sc = $("[data-scan]"); if (o) o.onclick = () => { ready = null; err = ""; form(); };
      if (sc) sc.onclick = () => { root.innerHTML = `<div class="fv-main" style="padding-top:1rem"><h1>Scan the setup code</h1>${camHTML()}<div class="fv-acts"><button class="fv-btn wide">Back</button></div></div>`; $(".fv-acts button").onclick = () => { quit(); form(); }; camera((t) => { const s = setupOf(t); if (!s) return false; quit(); ready = s; err = ""; form(); return true; }); };
      f.onsubmit = async (e) => { e.preventDefault(); if (!ready) { ready = setupOf(f.l.value); err = ready ? "" : "This is not a setup link."; return form(); }
        const b = $("button.main"); b.disabled = true; b.innerHTML = '<span class="fv-spin"></span> Connecting'; try { await join(ready, f.n.value.trim(), () => { if (location.hash) history.replaceState(null, "", location.pathname); }); } catch (x) { err = x.message + (x.why ? "\n" + x.why : ""); if (x.code === "setup") { ready = null; given = Object.assign({}, given, { setup: "" }); } form(); } }; };
    form();
  }

  // ───────────────────────── camera ─────────────────────────
  const camHTML = () => `<div class="fv-cam"><video playsinline muted></video><div class="fv-aim"><i></i><i></i><i></i><i></i><span></span></div><div class="msg" hidden></div></div>`;
  function quit() { if (stopCam) stopCam(); stopCam = null; }
  async function camera(got) {
    quit(); let on = true, stream = null, timer = 0; const box = $(".fv-cam"), video = $("video", box), msg = $(".msg", box);
    stopCam = () => { on = false; clearTimeout(timer); if (stream) stream.getTracks().forEach((t) => t.stop()); };
    const cv = document.createElement("canvas"), g = cv.getContext("2d", { willReadFrequently: true }); let det = null;
    try { if (window.BarcodeDetector && (await BarcodeDetector.getSupportedFormats()).includes("qr_code")) det = new BarcodeDetector({ formats: ["qr_code"] }); } catch (e) { det = null; }
    const read = async (src, w, h, crop) => { const s = crop ? Math.min(w, h) * .86 : 0, sx = crop ? (w - s) / 2 : 0, sy = crop ? (h - s) / 2 : 0, sw = crop ? s : w, sh = crop ? s : h, k = Math.min(1, (crop ? 640 : 1400) / Math.max(sw, sh)); cv.width = Math.round(sw * k); cv.height = Math.round(sh * k); g.drawImage(src, sx, sy, sw, sh, 0, 0, cv.width, cv.height);
      if (det) { try { const r = await det.detect(cv); if (r.length) return r[0].rawValue; if (crop) return ""; } catch (e) { det = null; } } const im = g.getImageData(0, 0, cv.width, cv.height), q = jsQR(im.data, im.width, im.height, { inversionAttempts: "attemptBoth" }); return q ? q.data : ""; };
    const photo = (why) => { $(".fv-aim", box).hidden = true; $(".fv-aim", box).style.display = "none"; msg.hidden = false; msg.innerHTML = `<span>${why}</span><label class="fv-btn main">${ic("cam")} Take a photo of the code<input type="file" accept="image/*" capture="environment" hidden></label>`; $("input", msg).onchange = async (e) => { const f = e.target.files[0]; if (!f) return; const u = URL.createObjectURL(f), i = new Image(); i.onload = async () => { const t = await read(i, i.naturalWidth, i.naturalHeight, false); URL.revokeObjectURL(u); e.target.value = ""; if (!t) { $("span", msg).textContent = "No code found in this photo. Hold the phone closer and keep it still."; buzz([80, 60, 80]); } else got(t); }; i.src = u; }; };
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return photo("This browser does not open the camera here.");
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } } }); } catch (e) { return on && photo(e.name === "NotAllowedError" ? "The camera is not allowed. Allow it in the phone's settings, or take a photo." : "The camera did not start."); }
    if (!on) return stream.getTracks().forEach((t) => t.stop());
    video.srcObject = stream; await video.play().catch(() => 0); const tr = stream.getVideoTracks()[0]; try { if (tr.getCapabilities && tr.getCapabilities().torch) { const b = document.createElement("button"); let lit = false; b.className = "fv-lamp"; b.setAttribute("aria-label", "Light"); b.innerHTML = ic("lamp"); b.onclick = () => { lit = !lit; tr.applyConstraints({ advanced: [{ torch: lit }] }); }; box.appendChild(b); } } catch (e) { /* no lamp */ }
    const look = async () => { if (!on) return; if (video.videoWidth && !busy && !$(".fv-sheet") && !$(".fv-done")) { const t = await read(video, video.videoWidth, video.videoHeight, true).catch(() => ""); if (on && t) { box.classList.add("hit"); setTimeout(() => box.classList.remove("hit"), 260); if ((await got(t)) === false) buzz(40); } } timer = setTimeout(look, det ? 90 : 160); }; look();
  }

  // ───────────────────────── the pages ─────────────────────────
  function shell() {
    const p = me.partner; paint(p); quit();
    root.innerHTML = `${BOX ? "" : `<header class="fv-top">${logo(p)}<div><b>${esc(p.name)}</b><small>${esc(me.till || "")}</small></div><span class="fv-link">Connected</span></header>`}<main class="fv-main" id="fvMain"></main>${BOX ? "" : `<nav class="fv-tabs">${[["scan", "scan", "Scan"], ["past", "list", "Today and before"], ["me", "gear", "This phone"]].map(([k, i, n]) => `<button data-t="${k}">${ic(i)}${n}</button>`).join("")}</nav>`}`;
    $$("[data-t]").forEach((b) => (b.onclick = () => { tab = b.dataset.t; go(); })); go();
  }
  function go() { quit(); $$("[data-t]").forEach((b) => b.classList.toggle("on", b.dataset.t === tab)); ({ scan: pageScan, past: pagePast, me: pageMe }[tab])($("#fvMain")); }
  function pageScan(m) {
    m.innerHTML = `${camHTML()}<form class="fv-type"><input name="c" placeholder="Or type the code" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-label="Voucher code"><button class="fv-btn main">Check</button></form>${BOX ? "" : `<div class="fv-today"></div>`}`; today();
    $("form", m).onsubmit = (e) => { e.preventDefault(); const c = e.target.c.value.trim(); if (c) check(c, () => (e.target.c.value = "")); };
    camera((t) => { if (setupOf(t)) { result(false, "This is a setup code, not a voucher."); return true; } return check(t); });
  }
  function today() { const n = $(".fv-today"), t = me.today || {}; if (n) n.innerHTML = `<span><b>${t.scans || 0}</b>scans today</span>${+t.collected ? `<span><b>${money(t.collected)}</b>collected for vouchers</span>` : ""}${+t.off ? `<span><b>${money(t.off)}</b>discount given</span>` : ""}`; }
  async function check(code, after) {
    if (busy) return; busy = true; buzz(30);
    const w = document.createElement("div"); w.className = "fv-sheet"; w.style.alignItems = "center"; w.style.justifyContent = "center"; w.innerHTML = '<span class="fv-spin" style="font-size:3rem" role="status" aria-label="Checking"></span>'; root.appendChild(w);
    try { const d = await call("look", { code, partner: BOX ? BOX.partner() : undefined }); w.remove(); after && after(); ticket(d.voucher, code); } catch (e) { w.remove(); result(false, e.message, e.voucher ? [e.voucher.campaign, e.voucher.holder].filter(Boolean).join(" · ") : "", e.code === "away" ? { more: (e.why || "").split("\n").filter(Boolean), retry: () => check(code, after) } : {}); } finally { busy = false; }
  }
  /* the voucher, and what the till has to fill in */
  function ticket(v, code) {
    const ref = newRef(), ask = v.ask, due = +v.due, left = +v.left; let typed = "", method = "", people = 1;
    const s = document.createElement("div"); s.className = "fv-sheet"; const facts = [];
    if (v.holder) facts.push(["Name", v.holder]); if (v.label) facts.push(["Seat", v.label]); if (v.rule !== "stamps" && !(v.rule === "entry" && +v.start === 1)) facts.push(["Left", v.left_text]); if (v.event_at) facts.push(["Starts", day(v.event_at)]); if (v.venue) facts.push(["Where", v.venue]); if (v.ends) facts.push(["Until", day(v.ends)]);
    const words = { money: "How much are they spending?", units: `How many ${v.unit || "unit"}s?`, bill: "What is the bill?" }[ask];
    s.innerHTML = `<div class="fv-tick" role="dialog" aria-modal="true" aria-label="Voucher"><div class="fv-head"><span class="fv-ico">${ic(v.kind)}</span><div><h2>${esc(v.gives)}</h2><p>${esc(v.campaign)}</p></div></div>${facts.length ? `<div class="fv-cut"></div><div class="fv-facts">${facts.map(([a, b]) => `<div><small>${a}</small><b>${esc(b)}</b></div>`).join("")}</div>` : ""}${v.terms ? `<p style="margin-top:.8rem">${esc(v.terms)}</p>` : ""}
      ${v.rule === "stamps" ? `<div class="fv-cut"></div><div class="fv-stamps">${Array.from({ length: +v.amount }, (_, i) => `<i class="${i < left ? "on" : i === left ? "new" : ""}">${i <= left ? "✓" : i + 1}</i>`).join("")}</div>${v.next === "reward" ? `<p style="text-align:center;font-weight:700;color:#14241b;margin-top:.7rem">This stamp fills the card. Give: ${esc(v.reward || "the reward")}</p>` : ""}` : ""}
      ${ask ? `<div class="fv-cut"></div><div class="fv-num"><small>${words}</small><output>0</output><small class="now"></small></div>${ask === "bill" ? "" : `<div class="fv-quick">${[...new Set(ask === "money" ? [50, 100, 200, 500].filter((x) => x < left) : [1, 5, 10, 20].filter((x) => x < left))].map((x) => `<button data-q="${x}">${x}</button>`).join("")}<button data-q="${left}">All of it</button></div>`}<div class="fv-keys">${["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "⌫"].map((k) => `<button data-k="${k}"${k === "⌫" ? ' aria-label="Delete"' : ""}>${k}</button>`).join("")}</div>` : ""}
      ${v.rule === "entry" && left > 1 ? `<div class="fv-cut"></div><div class="fv-num"><small>How many now?</small><div style="display:flex;justify-content:center;align-items:center;gap:1.2rem"><button class="fv-btn" data-p="-1" aria-label="Fewer">−</button><output>1</output><button class="fv-btn" data-p="1" aria-label="More">+</button></div></div>` : ""}
      ${due ? `<div class="fv-due">Not paid yet. Collect <b>${money(due)}</b><div class="fv-pay">${me.methods.map(([k, n]) => `<button data-m="${k}">${esc(n)}</button>`).join("")}</div></div>` : ""}
      <div class="fv-acts"><button class="fv-btn" data-x>Cancel</button><button class="fv-btn main" data-go>${v.rule === "stamps" ? "Stamp it" : v.kind === "show" ? "Let them in" : "Use it"}</button></div></div>`;
    root.appendChild(s); const out = $("output", s), ok = $("[data-go]", s), now = $(".now", s);
    const draw = () => { if (ask && out) { const n = +typed || 0; out.textContent = (ask === "units" ? "" : (me.currency || "") + " ") + (typed || "0"); let good = n > 0; if (ask === "bill") { let off = v.percent ? n * v.amount / 100 : +v.amount; if (v.percent && +v.cap) off = Math.min(off, +v.cap); off = Math.min(off, n); now.style.color = ""; if (n && n < +v.min_bill) { now.textContent = `The bill must be at least ${money(v.min_bill)}`; now.style.color = "var(--bad)"; good = false; } else now.textContent = n ? `${money(off)} off. The customer pays ${money(n - off)}` : ""; } else { if (n > left) { now.textContent = `Only ${v.left_text} left`; now.style.color = "var(--bad)"; good = false; } else { now.style.color = ""; now.textContent = n ? `${(left - n).toLocaleString("en", { maximumFractionDigits: 2 })} left after this` : ""; } } ok.disabled = !good || (due && !method); } else ok.disabled = !!due && !method; };
    $$("[data-k]", s).forEach((b) => (b.onclick = () => { const k = b.dataset.k; if (k === "⌫") typed = typed.slice(0, -1); else if (k === "." ? !typed.includes(".") : !/\.\d\d$/.test(typed) && typed.length < 9) typed = (typed === "0" && k !== "." ? "" : typed || (k === "." ? "0" : "")) + k; buzz(8); draw(); }));
    $$("[data-q]", s).forEach((b) => (b.onclick = () => { typed = String(+b.dataset.q); draw(); })); $$("[data-p]", s).forEach((b) => (b.onclick = () => { people = Math.max(1, Math.min(left, people + +b.dataset.p)); out.textContent = people; }));
    $$("[data-m]", s).forEach((b) => (b.onclick = () => { method = b.dataset.m; $$("[data-m]", s).forEach((x) => x.classList.toggle("on", x === b)); draw(); })); $("[data-x]", s).onclick = () => s.remove();
    const book = async () => { if (busy) return; busy = true; ok.disabled = true; ok.innerHTML = '<span class="fv-spin"></span>'; const body = { code, ref, method, partner: BOX ? BOX.partner() : undefined }; if (ask === "bill") body.bill = typed; else if (ask) body.amount = typed; else if (v.rule === "entry") body.amount = people;
      try { const d = await call("take", body); s.remove(); if (me.today) { me.today.scans++; me.today.collected = +me.today.collected + +d.receipt.collected; me.today.off = +me.today.off + +d.receipt.off; today(); } done(d.receipt, v); } catch (e) { if (e.code === "away") { ok.textContent = "Try again"; ok.disabled = false; let w = $(".fv-wait", s); if (!w) { w = document.createElement("div"); w.className = "fv-due fv-wait"; w.setAttribute("role", "alert"); ok.parentNode.before(w); } w.textContent = "No answer yet. Do not hand anything over. Try again: this scan will only count once."; buzz([80, 60, 80]); } else { s.remove(); result(false, e.message, v.campaign); } } finally { busy = false; } };
    ok.onclick = book; const key = (e) => { if (!s.isConnected) return document.removeEventListener("keydown", key); if (e.key === "Escape") s.remove(); else if (e.key === "Enter" && !ok.disabled && document.activeElement.tagName !== "BUTTON") book(); else if (ask && /^[0-9.]$/.test(e.key)) $(`[data-k="${e.key}"]`, s).click(); else if (ask && e.key === "Backspace") $('[data-k="⌫"]', s).click(); }; document.addEventListener("keydown", key); draw(); ok.focus({ preventScroll: true });
  }
  function done(r, v) {
    const more = []; if (+r.bill) more.push(`The customer pays ${money(r.to_pay)}`); if (+r.collected) more.push(`${money(r.collected)} collected, ${r.method}`); if (!r.done && r.left_text) more.push(`${r.left_text} left`);
    result(true, r.said, [r.campaign, r.holder, r.label].filter(Boolean).join(" · "), { more, party: r.reward || v.kind === "gift" || (v.kind === "show" && r.done), undo: !BOX && me.partner.can_undo ? r.ref : null });
  }
  function result(good, text, sub, o) {
    o = o || {}; const d = document.createElement("div"); d.className = "fv-done" + (good ? "" : " bad"); d.setAttribute("role", "alert"); let t = 0;
    d.innerHTML = `<svg class="mark" viewBox="0 0 100 100">${good ? '<circle cx="50" cy="50" r="44"/><path d="m30 52 14 14 27-31"/>' : '<circle cx="50" cy="50" r="44"/><path d="m34 34 32 32M66 34 34 66"/>'}</svg><h2>${esc(text)}</h2>${(o.more || []).map((x) => `<div class="big">${esc(x)}</div>`).join("")}<p>${esc(sub || "")}</p><div class="fv-acts">${o.undo ? '<button class="fv-btn" data-u>Take back</button>' : ""}<button class="fv-btn main" data-n>${o.retry ? "Try again" : "Next"}</button></div>`;
    if (o.party && !matchMedia("(prefers-reduced-motion: reduce)").matches) for (let i = 0; i < 46; i++) { const b = document.createElement("i"); b.className = "fv-bit"; b.style.cssText = `left:${Math.random() * 100}%;background:${["#fff", "#f2b632", "#ff6b6b", "#7c5cff", "#17b3c1"][i % 5]};animation-delay:${Math.random() * .9}s`; d.appendChild(b); }
    root.appendChild(d); beep(good); buzz(good ? 90 : [120, 80, 120]); const close = () => { clearTimeout(t); d.remove(); }; $("[data-n]", d).onclick = () => { close(); o.retry && o.retry(); }; $("[data-n]", d).focus({ preventScroll: true });
    if (o.undo) $("[data-u]", d).onclick = async (e) => { clearTimeout(t); e.target.disabled = true; try { await call("undo", { ref: o.undo }); close(); refresh(); result(true, "Taken back", "The voucher is as it was before."); } catch (x) { close(); result(false, x.message); } };
    if (good && !o.undo) t = setTimeout(close, 6000);
  }
  async function pagePast(m) {
    m.innerHTML = '<h1>Scans</h1><div class="fv-list"><span class="fv-spin"></span></div>'; const l = $(".fv-list", m);
    try { const d = await call("history"); if (!l.isConnected) return; l.innerHTML = d.rows.map((r) => `<div><span class="fv-ico" style="width:42px;height:42px;font-size:1.05rem">${ic(r.kind)}</span><span class="g ${r.undone ? "undone" : ""}"><b>${esc(r.said)}</b><small>${esc(r.campaign)}${r.holder ? " · " + esc(r.holder) : ""}</small><small>${day(r.at)} · ${esc(r.till)}</small></span>${!r.undone && me.partner.can_undo && Date.now() - new Date(r.at) < (me.undo_minutes || 10) * 6e4 ? `<button data-u="${r.ref}">Take back</button>` : ""}</div>`).join("") || "<p>No scans yet. The first one shows up here.</p>";
      $$("[data-u]", l).forEach((b) => (b.onclick = async () => { b.disabled = true; try { await call("undo", { ref: b.dataset.u }); pagePast(m); refresh(); } catch (e) { result(false, e.message); } })); } catch (e) { if (l.isConnected) l.innerHTML = `<div class="fv-err">${esc(e.message)}</div>`; }
  }
  function pageMe(m) {
    m.innerHTML = `<h1>${esc(me.till)}</h1><p style="margin:0;color:#c7d8cf">Scans vouchers of ${esc(me.from || "")} for ${esc(me.partner.name)}.</p><h3>Accepted here</h3><div class="fv-list">${(me.accepts || []).map((a) => `<div><span class="g"><b>${esc(a.gives)}</b><small>${esc(a.name)}</small></span></div>`).join("") || "<p>Nothing at the moment.</p>"}</div><h3>Connection</h3><div class="fv-list" id="fvWays"></div><div class="fv-acts"><button class="fv-btn wide" data-n>Use a new setup code</button></div><div class="fv-acts"><button class="fv-btn wide" data-l>Disconnect this phone</button></div><p style="color:#93ad9f;font-size:.8rem">Voucher scanner ${VER}</p>`;
    $("[data-n]", m).onclick = () => hello("", true); $("#fvWays", m).innerHTML = bases().map((b) => `<div><span class="g"><b>${b.via === "relay" ? "From anywhere, through TapTap" : "On the office network"}</b><small>${esc(hostOf(b.url))}</small><small data-w>Testing</small></span></div>`).join("");
    bases().forEach(async (b, i) => { let t; try { await send(b.url.replace(/\/$/, "") + "/api/ping", {}, 9000, ""); t = "✓ Works"; } catch (e) { t = "✕ " + (e.name === "AbortError" ? "no answer in time" : e.message); } const n = $$("#fvWays [data-w]")[i]; if (n) n.textContent = t; });
    let sure = false; $("[data-l]", m).onclick = async (e) => { if (!sure) { sure = true; e.target.textContent = "Press again to disconnect"; return; } try { await call("leave"); } catch (x) { if (x.code === "away") return result(false, x.message); } S = {}; me = null; keep(); given.setup = ""; hello("This phone is disconnected. It needs a new setup code to scan again."); };
  }
  async function refresh() { if (BOX) return; try { took(await call("me")); today(); } catch (e) { /* the line shows it */ } }
  window.fvBack = () => { const t = $(".fv-done [data-n]") || $(".fv-sheet [data-x]"); if (t) { t.click(); return true; } if (me && tab !== "scan") { tab = "scan"; go(); return true; } return false; };

  // ───────────────────────── start ─────────────────────────
  if (BOX) { me = BOX.me; shell(); }
  else if (S.key && S.me && !(given.setup && S.setup !== given.setup && given.partner !== S.me.partner.name)) {
    // a newer app for the same partner was installed over this one: the phone stays connected and learns the new addresses
    if (given.setup && (S.given || S.setup) !== given.setup) { S.bases = (given.bases || []).concat((S.bases || []).filter((o) => !(given.bases || []).some((n) => n.via === o.via))); S.given = given.setup; keep(); }
    me = S.me; shell(); refresh();
  }
  else hello();
  document.addEventListener("visibilitychange", () => { if (BOX || !me || $(".fv-sheet") || $(".fv-done")) return; if (document.hidden) quit(); else { if (tab === "scan") go(); refresh(); } });
})();
