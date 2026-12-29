/* Monitoring & alerts: one picture of time. Left is then, right is now, for the sky, the charts and the lines alike.
 *
 * The sky      dark at night and lighter by day, at the hours it really was. Sun at 13:00, moon at 01:00.
 * The hills    in front the people online, behind them what came in from the internet. No measurement: no hill.
 * The lanterns alerts nobody has looked at yet, at the moment they came. "Seen" lets one fly off, and leaves a small star.
 * The rain     an internet line was down.
 * The cursor   point anywhere and everything shows that moment. Replay walks through the whole time by itself.
 *
 * Data: /monitoring/scene/ (apps/monitoring/watch.py). Drawn about 30 times a second, never while nobody can see it. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id), root = $("watch"), sky = $("wtSky"), cv = $("wtCanvas"); if (!root) return;
  const g = cv.getContext("2d"), back = document.createElement("canvas"), b = back.getContext("2d"), still = matchMedia("(prefers-reduced-motion: reduce)").matches, esc = EHS.esc;
  const COL = ["#0b7a4b", "#0c4da2", "#c98900", "#7b4bb7", "#1a9aa0"], GLOW = { critical: "255,92,92", warning: "255,184,77", info: "134,190,255" }, RANK = { critical: 0, warning: 1, info: 2 };
  const clamp = (v, a, z) => Math.max(a, Math.min(z, v)), mix = (a, c, k) => a + (c - a) * k, ease = (k) => 1 - (1 - k) ** 3;
  const mem = { get(k, d) { try { return localStorage.getItem("ehs.watch." + k) || d; } catch (e) { return d; } }, set(k, v) { try { localStorage.setItem("ehs.watch." + k, v); } catch (e) { /* private window */ } } };
  let D = null, minutes = +mem.get("range", 1440), W = 0, H = 0, PAD = 26, hills = [], ridge = [], lamps = [], stars = [], flying = [], rings = [], known = null;
  let at = null, play = null, raf = 0, lastT = 0, seen = true, clock = 0, hot = null, asked = 0;

  // ------------------------------------------------------------ time and place
  const X = (t) => PAD + (t - D.from) / (D.to - D.from) * (W - 2 * PAD), T = (x) => D.from + clamp((x - PAD) / (W - 2 * PAD), 0, 1) * (D.to - D.from);
  const idx = (t, n) => clamp(Math.floor((t - D.from) / (D.to - D.from) * n), 0, n - 1);
  const two = (n) => String(n).padStart(2, "0"), hm = (d) => two(d.getHours()) + ":" + two(d.getMinutes());
  const when = (t) => { const d = new Date(t * 1000); return minutes > 1440 ? d.toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short" }) + ", " + hm(d) : hm(d); };
  const span = (s) => s < 90 ? Math.round(s) + " s" : s < 5400 ? Math.round(s / 60) + " min" : s < 172800 ? (s / 3600).toFixed(1).replace(".0", "") + " h" : Math.round(s / 86400) + " days";
  const horizon = () => H - 46, top = () => W < 700 ? 236 : 158;

  // ------------------------------------------------------------ the sky that does not move
  const HOURS = [[0, [7, 17, 29]], [4.6, [9, 21, 36]], [6.4, [22, 46, 64]], [7.8, [36, 80, 98]], [13, [38, 98, 118]], [17.4, [40, 82, 98]], [18.9, [27, 44, 66]], [20.4, [17, 28, 47]], [24, [7, 17, 29]]];
  function tint(t) { const d = new Date(t * 1000), h = d.getHours() + d.getMinutes() / 60; let i = 1; while (HOURS[i][0] < h) i++; const [a, p] = HOURS[i - 1], [z, q] = HOURS[i], k = (h - a) / (z - a); return p.map((v, j) => Math.round(mix(v, q[j], k))); }
  const warm = (t) => { const d = new Date(t * 1000), h = d.getHours() + d.getMinutes() / 60; return Math.max(0, 1 - Math.abs(h - 6.6) / 1.5, 1 - Math.abs(h - 18.9) / 1.5); };      // how much sunrise or sunset
  const night = (t) => { const h = new Date(t * 1000).getHours(); return h < 6 || h >= 20; };
  /* a smooth line through the points; a missing point breaks it */
  function land(vals, max, high) { const n = vals.length, w = (W - 2 * PAD) / n, base = horizon(), out = []; let run = null; vals.forEach((v, i) => { if (v == null) { run = null; return; } if (!run) out.push(run = []); run.push([PAD + (i + .5) * w, base - 10 - Math.max(0, v) / max * high]); });
    // the land runs on to both edges; where nothing was measured it slopes away
    for (const r of out) { const a = r[0], z = r[r.length - 1], s = Math.min(26, W * .02); if (a[0] < PAD + w * 3) r.unshift([-2, a[1]]); else r.unshift([a[0] - s, H + 2], [a[0] - w / 2, a[1]]); if (z[0] > W - PAD - w * 3) r.push([W + 2, z[1]]); else r.push([z[0] + w / 2, z[1]], [z[0] + s, H + 2]); } return out; }
  function trace(c, r) { c.moveTo(r[0][0], r[0][1]); for (let i = 1; i < r.length; i++) { const m = (r[i - 1][0] + r[i][0]) / 2; c.bezierCurveTo(m, r[i - 1][1], m, r[i][1], r[i][0], r[i][1]); } }
  function heightAt(x) { for (const r of hills) if (x >= r[0][0] - 1 && x <= r[r.length - 1][0] + 1) { let i = 1; while (i < r.length - 1 && r[i][0] < x) i++; const [ax, ay] = r[i - 1], [zx, zy] = r[i], k = clamp((x - ax) / Math.max(.01, zx - ax), 0, 1); return mix(ay, zy, k * k * (3 - 2 * k)); } return horizon(); }
  function fill(c, runs, colour, edge) { for (const r of runs) { c.beginPath(); trace(c, r); c.lineTo(r[r.length - 1][0], H); c.lineTo(r[0][0], H); c.closePath(); c.fillStyle = colour; c.fill(); if (edge) { c.beginPath(); trace(c, r); c.strokeStyle = edge; c.lineWidth = 1.5; c.stroke(); } } }
  const smooth = (v, k) => v.map((x, i) => { if (x == null) return null; let s = 0, n = 0; for (let j = Math.max(0, i - k); j <= Math.min(v.length - 1, i + k); j++) if (v[j] != null) { s += v[j]; n++; } return s / n; });

  function bake() {
    const k = Math.min(2, devicePixelRatio || 1); for (const c of [cv, back]) { c.width = W * k; c.height = H * k; } g.setTransform(k, 0, 0, k, 0, 0); b.setTransform(k, 0, 0, k, 0, 0);
    const day = (W - 2 * PAD) / ((D.to - D.from) / 86400), many_ = day < 60 ? .55 : 0;      // a month: thirty nights would be stripes
    const flat = b.createLinearGradient(0, 0, W, 0), n = Math.min(120, Math.max(24, Math.round((D.to - D.from) / 3600) * 2)); for (let i = 0; i <= n; i++) flat.addColorStop(i / n, `rgb(${tint(T(W * i / n)).map((v, j) => Math.round(mix(v, [22, 50, 68][j], many_)))})`); b.fillStyle = flat; b.fillRect(0, 0, W, H);
    const deep = b.createLinearGradient(0, 0, 0, H); deep.addColorStop(0, "rgba(3,10,17,.74)"); deep.addColorStop(.42, "rgba(3,10,17,.3)"); deep.addColorStop(1, "rgba(3,10,17,0)"); b.fillStyle = deep; b.fillRect(0, 0, W, H);
    // sunrise and sunset, a glow over the hills that fades upwards
    const glow = document.createElement("canvas"), q = glow.getContext("2d"); glow.width = W; glow.height = H; const red = q.createLinearGradient(0, 0, W, 0); for (let i = 0; i <= n; i++) red.addColorStop(i / n, `rgba(255,138,84,${(warm(T(W * i / n)) * (many_ ? .25 : .62)).toFixed(3)})`); q.fillStyle = red; q.fillRect(0, 0, W, H);
    q.globalCompositeOperation = "destination-in"; const up = q.createLinearGradient(0, top() - 30, 0, horizon()); up.addColorStop(0, "rgba(0,0,0,0)"); up.addColorStop(1, "#000"); q.fillStyle = up; q.fillRect(0, 0, W, H); b.drawImage(glow, 0, 0, W, H);
    // the sun and the moon of every day in the picture
    const size = clamp(day * .03, 3, 15), d = new Date(D.from * 1000); d.setMinutes(0, 0, 0);
    for (; d.getTime() / 1000 <= D.to; d.setHours(d.getHours() + 1)) { const t = d.getTime() / 1000, h = d.getHours(); if (t < D.from || many_ || h !== 13 && h !== 1) continue; const x = X(t), y = top() + 6;
      if (h === 13) { const s = b.createRadialGradient(x, y, 0, x, y, size * 5); s.addColorStop(0, "rgba(255,226,150,.55)"); s.addColorStop(1, "rgba(255,226,150,0)"); b.fillStyle = s; b.fillRect(x - size * 5, y - size * 5, size * 10, size * 10); b.fillStyle = "#ffe7ae"; b.beginPath(); b.arc(x, y, size, 0, 7); b.fill(); }
      else { b.fillStyle = "#e6eef4"; b.beginPath(); b.arc(x, y, size, -.9, 2.24); b.arc(x - size * .42, y - size * .33, size * .84, 2.0, -.66, true); b.closePath(); b.fill(); } }
    // hills
    const rx = D.lines.reduce((a, l) => l.rx.map((v, i) => v == null ? a[i] : (a[i] || 0) + v), D.people.map(() => null)), ppl = smooth(D.people, 2), traffic = smooth(rx, 3), tall = horizon() - top();
    ridge = land(traffic, Math.max(1e6, ...traffic.map((v) => v || 0)), tall * .52); hills = land(ppl, Math.max(4, ...ppl.map((v) => v || 0)), tall * .36);
    b.fillStyle = "rgba(9,34,30,.92)"; b.fillRect(0, horizon() + 1, W, H);
    const far = b.createLinearGradient(0, top(), 0, H); far.addColorStop(0, "rgba(94,154,178,.85)"); far.addColorStop(1, "rgba(34,72,88,.9)"); fill(b, ridge, far, "rgba(150,205,225,.5)");
    const near = b.createLinearGradient(0, horizon() - tall * .36, 0, H); near.addColorStop(0, "#2fa873"); near.addColorStop(1, "#0c3d2a"); fill(b, hills, near, "rgba(150,240,195,.75)");
    // stars where it was night; the same ones every time
    let r = 7; const rnd = () => (r = r * 16807 % 2147483647) / 2147483647; stars = []; for (let i = 0; i < W / 7; i++) { const x = PAD + rnd() * (W - 2 * PAD), y = 8 + rnd() * (top() + tall * .3), s = .5 + rnd() * 1.1, p = rnd() * 6.28; if (night(T(x))) stars.push({ x, y, s, p }); }
    hang();
  }

  // ------------------------------------------------------------ lanterns
  /* alerts close together share one: the worst decides its colour, the number says how many */
  function hang() {
    const gap = 30, open = D.alerts.filter((a) => !a.seen).sort((p, q) => p.t - q.t), old = new Map(lamps.map((l) => [l.key, l])); lamps = [];
    for (const a of open) { const x = X(a.t), l = lamps[lamps.length - 1]; if (l && x - l.x0 < gap) { l.all.push(a); if (RANK[a.l] < RANK[l.l]) l.l = a.l; } else lamps.push({ x0: x, x, all: [a], l: a.l }); }
    const tall = horizon() - top(); lamps.forEach((l, i) => { l.key = l.all[0].id; const w = old.get(l.key); l.born = w ? w.born : clock; l.x = clamp(l.x0, PAD + 9, W - PAD - 9); l.y = top() + tall * (l.x > W - PAD - 100 ? .07 : [.2, .37, .28][i % 3]);      // over Easy's head, never behind him
      l.p = (i * 1.7) % 6.28; l.r = (l.l === "critical" ? 12 : l.l === "warning" ? 10 : 8) + Math.min(4, Math.log2(l.all.length)); });
  }
  function lantern(x, y, r, l, n, o, glow) {
    const c = GLOW[l]; g.globalAlpha = o; const s = g.createRadialGradient(x, y, r * .3, x, y, r * 4.2); s.addColorStop(0, `rgba(${c},${.5 * glow})`); s.addColorStop(1, `rgba(${c},0)`); g.fillStyle = s; g.fillRect(x - r * 4.2, y - r * 4.2, r * 8.4, r * 8.4);
    const p = g.createLinearGradient(0, y - r * 1.25, 0, y + r * 1.25); p.addColorStop(0, `rgb(${c})`); p.addColorStop(.62, l === "critical" ? "#ffc2a8" : l === "warning" ? "#fff0c4" : "#eef6ff"); p.addColorStop(1, `rgb(${c})`);
    g.fillStyle = p; g.beginPath(); g.moveTo(x - r * .62, y - r * 1.2); g.bezierCurveTo(x - r * 1.35, y - r * .5, x - r * 1.05, y + r * .8, x - r * .5, y + r * 1.2); g.lineTo(x + r * .5, y + r * 1.2); g.bezierCurveTo(x + r * 1.05, y + r * .8, x + r * 1.35, y - r * .5, x + r * .62, y - r * 1.2); g.closePath(); g.fill();
    g.fillStyle = "rgba(60,24,6,.8)"; g.fillRect(x - r * .5, y + r * 1.1, r, r * .24); g.fillRect(x - r * .62, y - r * 1.32, r * 1.24, r * .2);
    const t = n > 1 ? (n > 99 ? "99" : String(n)) : l === "critical" ? "!" : ""; if (t) { g.fillStyle = "#3a1500"; g.font = `800 ${Math.round(r * 1.15)}px Inter, system-ui, sans-serif`; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(t, x, y + 1); } g.globalAlpha = 1;
  }

  // ------------------------------------------------------------ one picture
  function paint(dt) {
    if (!D || !W) return; clock += dt; const now = play ? play.t : D.to, edge = X(now); g.clearRect(0, 0, W, H); g.drawImage(back, 0, 0, W, H);
    for (const s of stars) { g.globalAlpha = still ? .7 : .4 + .45 * Math.sin(clock * 1.3 + s.p) ** 2; g.fillStyle = "#eaf3fa"; g.beginPath(); g.arc(s.x, s.y, s.s, 0, 7); g.fill(); } g.globalAlpha = 1;
    // what has been seen: small stars low over the hills
    for (const a of D.alerts) if (a.seen) { const x = X(a.t); if (x > edge + 1) continue; g.globalAlpha = .85; g.fillStyle = `rgb(${GLOW[a.l]})`; g.beginPath(); g.arc(x, Math.min(heightAt(x), horizon()) - 9, 2.1, 0, 7); g.fill(); } g.globalAlpha = 1;
    // rain
    for (const l of D.lines) for (const [from, to] of l.down) { const x0 = X(Math.max(from, D.from)), x1 = Math.min(edge, Math.max(X(to), x0 + 5)); if (x1 <= x0) continue; g.save(); g.beginPath(); g.rect(x0, top() - 20, x1 - x0, H); g.clip(); g.fillStyle = "rgba(20,30,44,.42)"; g.fillRect(x0, top() - 20, x1 - x0, H); g.strokeStyle = "rgba(176,214,246,.6)"; g.lineWidth = 1.1; g.beginPath(); const hgt = horizon() - top() + 20, n = clamp((x1 - x0) * hgt / 620, 9, 240); for (let i = 0; i < n; i++) { const x = x0 + (i * 37.7) % (x1 - x0 + 12), y = top() - 20 + ((i * 53.3 + (i * i * 7) % 90 + clock * 260) % hgt); g.moveTo(x, y); g.lineTo(x - 2.6, y + 11); } g.stroke(); g.restore(); }
    // the time that has not come yet, in a replay
    if (play) { g.fillStyle = "rgba(3,9,15,.72)"; g.fillRect(edge, 0, W - edge, H); }
    // lanterns
    for (const l of lamps) { if (l.x0 > edge + 1) continue; const age = still ? 9 : (play ? (now - l.all[0].t) / play.pace : clock - l.born), in_ = clamp(age / .7, 0, 1), sway = still ? 0 : Math.sin(clock * .9 + l.p) * 3.5, big = hot === l ? 1.25 : 1; l.yy = l.y + sway - (1 - ease(in_)) * -34;
      if (l.l === "critical" && !still) { const k = (clock * .55 + l.p) % 1; g.beginPath(); g.arc(l.x, l.yy, l.r + k * 30, 0, 7); g.strokeStyle = `rgba(${GLOW.critical},${(1 - k) * .75 * in_})`; g.lineWidth = 2; g.stroke(); }
      lantern(l.x, l.yy, l.r * big * mix(.4, 1, ease(in_)), l.l, l.all.length, in_, still ? .9 : .8 + .2 * Math.sin(clock * 5 + l.p * 3)); }
    for (let i = flying.length - 1; i >= 0; i--) { const f = flying[i]; f.k += dt / 3.2; if (f.k >= 1) { flying.splice(i, 1); continue; } lantern(f.x + Math.sin(f.k * 7) * 12 + f.k * 22, f.y - ease(f.k) * (f.y + 50) * .9, f.r * (1 - f.k * .35), f.l, 1, Math.min(1, (1 - f.k) * 2.2), 1); }
    for (let i = rings.length - 1; i >= 0; i--) { const r = rings[i]; r.k += dt / 1.6; if (r.k >= 1) { rings.splice(i, 1); continue; } g.beginPath(); g.arc(r.x, r.y, 10 + r.k * 150, 0, 7); g.strokeStyle = `rgba(${r.c},${(1 - r.k) * .8})`; g.lineWidth = 3; g.stroke(); }
    walk(edge);
  }

  // ------------------------------------------------------------ Easy keeps watch
  let fur = null, furX = null, furMood = "";
  function hire() { const el = $("wtEasy"), cfg = $("easyCfg"); if (!cfg || !window.EasyFur || fur) return; const c = JSON.parse(cfg.textContent); fur = new EasyFur(el.querySelector("canvas"), { fur: c.fur, wear: c.wear, shape: c.shape, size: W < 700 ? .3 : .38 }); el.hidden = false; mood(); if (still) fur.frame(1 / 60); else fur.start(); }
  function mood(m) { if (!fur) return; m = m || (D.alerts.some((a) => !a.seen && a.l === "critical") || D.lines.some((l) => l.on && !l.up) ? "worried" : D.alerts.some((a) => !a.seen && a.l === "warning") ? "think" : "happy"); if (m !== furMood) fur.mood(furMood = m); }
  function walk(edge) { if (!fur) return; const w = EasyFur.W * fur.size, h = EasyFur.H * fur.size, goal = clamp(edge - w * .5, PAD, W - PAD - w * .72); furX = furX == null || still || play ? goal : mix(furX, goal, .06); $("wtEasy").style.transform = `translate(${furX.toFixed(1)}px, ${(heightAt(clamp(furX + w / 2, PAD, W - PAD)) - h * .9).toFixed(1)}px)`; }

  // ------------------------------------------------------------ the charts under it
  const strips = $("wtStrips"); let S = [];
  const pc = (v) => Math.round(v) + " %", ms = (v) => Math.round(v) + " ms", many = (v) => EHS.num(Math.round(v));
  function build(first) {
    const line = (k) => D.lines.map((l, i) => ({ name: l.name, v: l[k], c: COL[i % COL.length] })).filter((s) => s.v.some((v) => v != null)), n = COL.length;
    S = [{ t: "The box", f: pc, max: 100, s: [{ name: "Processor", v: D.cpu, c: COL[0] }, { name: "Memory", v: D.mem, c: COL[1] }, { name: "Disk", v: D.disk, c: COL[2] }] },
      { t: "People online", f: many, min: 4, area: true, s: [{ name: "", v: D.people, c: COL[0] }] }, { t: "Coming in", f: EHS.bps, min: 1e6, s: line("rx").slice(0, n) }, { t: "Going out", f: EHS.bps, min: 1e6, s: line("tx").slice(0, n) }, { t: "Answer time", f: ms, min: 40, s: line("rtt").slice(0, n) }].filter((x) => x.s.some((s) => s.v.some((v) => v != null)));
    const w = 1000, h = 74; strips.classList.toggle("first", !!first && !still);
    const lanes = D.lines.map((l) => { const lost = l.lost; return `<div class="wt-strip"><header><strong>${esc(l.name)}</strong><span>${!l.on ? "Switched off" : l.up ? '<i class="bi bi-check-circle-fill" style="color:#0b7a4b;width:auto;height:auto"></i> Up now' : '<i class="bi bi-x-circle-fill" style="color:#ce1126;width:auto;height:auto"></i> <b>Down now</b>'}</span><em>${lost ? "down for " + span(lost) + (l.down.length > 1 ? ", " + l.down.length + " times" : "") : l.on ? "never down in this time" : ""}</em></header><div class="wt-lane${l.on ? "" : " off"}" role="img" aria-label="${esc(l.name)}: ${lost ? "down for " + span(lost) : "never down"}">${l.down.map(([a, z]) => { const p = clamp((a - D.from) / (D.to - D.from), 0, 1) * 100, q = clamp((z - D.from) / (D.to - D.from), 0, 1) * 100; return `<u style="left:${p}%;width:${q - p}%"></u>`; }).join("")}</div></div>`; }).join("");
    strips.innerHTML = lanes + S.map((x, i) => {
      const top_ = x.max || Math.max(x.min || 1, ...x.s.flatMap((s) => s.v.map((v) => v || 0))) * 1.08; x.top = top_;
      const paths = x.s.map((s) => { let d = "", a = "", run = []; const end = () => { if (!run.length) return; if (run.length === 1) run.push([run[0][0] + 1.5, run[0][1]]); const p = "M" + run.map((q) => q[0].toFixed(1) + "," + q[1].toFixed(1)).join("L"); d += p; a += p + `L${run[run.length - 1][0].toFixed(1)},${h}L${run[0][0].toFixed(1)},${h}Z`; run = []; }; s.v.forEach((v, j) => v == null ? end() : run.push([(j + .5) / s.v.length * w, h - 2 - Math.min(1, v / top_) * (h - 6)])); end(); return (x.area ? `<path class="a" d="${a}" fill="${s.c}" opacity=".12"/>` : "") + `<path class="l" d="${d}" stroke="${s.c}"/>`; }).join("");
      return `<div class="wt-strip" style="--i:${i}"><header><strong>${x.t}</strong>${x.s.map((s, j) => `<span>${x.s.length > 1 || s.name ? `<i style="background:${s.c}"></i>${esc(s.name)} ` : ""}<b data-r="${i},${j}"></b></span>`).join("")}<em>${x.max ? "" : "up to " + x.f(top_ / 1.08)}</em></header><svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${x.t} over the chosen time"><path class="g" d="M0 ${h - 2}H${w}M0 ${h / 2}H${w}M0 4H${w}" vector-effect="non-scaling-stroke"/>${paths}</svg></div>`; }).join("");
    if (!S.length) strips.insertAdjacentHTML("beforeend", '<div class="wt-wait">No measurements in this time yet. The box writes one down every minute.</div>');
    axis(); read();
  }
  /* the values at the cursor; without one, the newest there is */
  function read() { const t = play ? play.t : at; strips.querySelectorAll("[data-r]").forEach((n) => { const [i, j] = n.dataset.r.split(","), s = S[i].s[j].v; let v; if (t == null) v = s.slice(-3).reverse().find((q) => q != null); else v = s[idx(t, s.length)]; n.textContent = v == null ? "not measured" : S[i].f(v); }); }
  function axis() {
    const w = W - 2 * PAD, sec = D.to - D.from, room = Math.max(3, Math.floor(w / 92)), step = [300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600, 43200, 86400, 172800, 345600, 604800].find((s) => sec / s <= room) || 604800, out = [], d = new Date(D.from * 1000); d.setSeconds(0, 0); if (step >= 3600) d.setMinutes(0); if (step >= 86400) d.setHours(0); let last = -99;
    for (let guard = 0; guard < 3000 && d.getTime() / 1000 <= D.to; guard++) { const t = d.getTime() / 1000, day = Math.floor((d.getTime() - d.getTimezoneOffset() * 60000) / 86400000), sod = d.getHours() * 3600 + d.getMinutes() * 60, hit = step >= 86400 ? day % (step / 86400) === 0 : sod % step === 0, x = (t - D.from) / sec * w; if (t >= D.from && hit && x > 22 && x < w - 22 && x - last > 60) { last = x; out.push(`<span class="${sod ? "" : "day"}" style="left:${x.toFixed(1)}px">${sod ? hm(d) : (minutes > 10080 ? d.getDate() + " " + d.toLocaleDateString("en", { month: "short" }) : d.toLocaleDateString("en", { weekday: "short" }) + " " + d.getDate())}</span>`); } if (step >= 86400) d.setDate(d.getDate() + 1); else if (step >= 3600) d.setHours(d.getHours() + 1); else d.setMinutes(d.getMinutes() + 5 - d.getMinutes() % 5); }
    $("wtAxis").innerHTML = out.join("");
  }

  // ------------------------------------------------------------ pointing at a moment
  const cur = $("wtCursor"), veil = $("wtVeil"), tip = $("wtTip");
  function point(t) { at = t; const s = play ? play.t : t; cur.hidden = s == null; veil.hidden = !play; if (play) veil.style.left = X(s) + "px"; if (s != null) { const x = X(s); cur.style.transform = `translateX(${x.toFixed(1)}px)`; const l = cur.firstElementChild; l.textContent = when(s); const half = l.offsetWidth / 2 + 4; l.style.marginLeft = clamp(x, half, W - half) - x + "px"; } read(); }
  const place = (e) => { const r = sky.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const under = (x, y) => lamps.find((l) => Math.hypot(l.x - x, (l.yy || l.y) - y) < l.r + 9);
  root.addEventListener("pointermove", (e) => {
    if (!D || play) return; const [x, y] = place(e); if (e.target.closest("button, .wt-word")) return off(); point(T(x)); const l = y < H ? under(x, y) : null; if (l !== hot) { hot = l; sky.style.cursor = l ? "pointer" : ""; if (still) paint(0); }
    if (l) say(l.x, (l.yy || l.y) + l.r + 14, l.all.slice(-3).reverse().map((a) => `<b>${esc(a.title)}</b><small>${esc(a.s)}, ${when(a.t)}</small>`).join("") + (l.all.length > 3 ? `<small><br>and ${l.all.length - 3} more</small>` : "")); else if (y > top() && y < H) { const p = D.people[idx(T(x), D.people.length)]; say(x + 14, clamp(y - 20, 100, H - 90), `<b>${when(T(x))}</b>${p == null ? "not measured" : many(p) + (Math.round(p) === 1 ? " person" : " people") + " online"}${D.lines.filter((q) => q.down.some(([a, z]) => T(x) >= a && T(x) <= z)).map((q) => `<br>${esc(q.name)} was down`).join("")}`); } else tip.hidden = true; if (fur && !still) fur.look(e.clientX, e.clientY);
  });
  function say(x, y, html) { tip.innerHTML = html; tip.hidden = false; const w = tip.offsetWidth, h = tip.offsetHeight; tip.style.left = clamp(x, 8, W - w - 8) + "px"; tip.style.top = clamp(y, 8, H - h - 8) + "px"; }
  function off() { hot = null; tip.hidden = true; if (!play) point(null); if (fur) fur.look(null); }
  root.addEventListener("pointerleave", off);
  sky.addEventListener("click", (e) => { if (!D || e.target.closest("button")) return; if (play) return stop(); const [x, y] = place(e), l = under(x, y); if (l) show(l.all.map((a) => a.id)); });
  /* from a lantern to its line in the list */
  function show(ids) { filter(""); $("wtFind").value = ""; sift(); const hits = [...document.querySelectorAll(".wt-card")].filter((c) => c.dataset.ids.split(",").some((i) => ids.includes(i))); document.querySelectorAll(".lit").forEach((n) => n.classList.remove("lit")); hits.forEach((c) => c.classList.add("lit")); if (hits[0]) hits[0].scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" }); setTimeout(() => hits.forEach((c) => c.classList.remove("lit")), 3500); }

  // ------------------------------------------------------------ replay: the whole time in a quarter of a minute
  const btn = $("wtPlay"), tell = $("wtTell"); let told = 0;
  function start() { if (!D) return; off(); furMood = ""; play = { t: D.from, pace: (D.to - D.from) / 15, news: D.alerts.filter((a) => a.l !== "info").sort((p, q) => p.t - q.t), i: 0 }; btn.innerHTML = '<i class="bi bi-stop-fill"></i> <span>Stop</span>'; if (fur) fur.mood(furMood = "happy"); run(); }
  function stop() { play = null; btn.innerHTML = '<i class="bi bi-play-fill"></i> <span>Replay</span>'; tell.hidden = true; furMood = ""; mood(); point(null); paint(0); run(); }
  function advance(dt) { play.t += play.pace * dt; if (play.t >= D.to) return stop(); let a = null; while (play.i < play.news.length && play.news[play.i].t <= play.t) a = play.news[play.i++];
    if (a) { tell.innerHTML = `<small>${when(a.t)}</small>${esc(a.title)}`; tell.hidden = false; tell.classList.remove("in"); void tell.offsetWidth; tell.classList.add("in"); told = clock; if (fur) { fur.mood(furMood = a.l === "critical" ? "worried" : "think"); if (a.l === "critical") fur.act("hop"); } } else if (!tell.hidden && clock - told > 2.4) { tell.hidden = true; if (fur) fur.mood(furMood = "happy"); } point(null); }
  btn.addEventListener("click", (e) => { e.stopPropagation(); if (play) stop(); else start(); }); document.addEventListener("keydown", (e) => { if (e.key === "Escape" && play) stop(); }); if (still) btn.hidden = true;

  // ------------------------------------------------------------ the clockwork
  function loop(t) { raf = requestAnimationFrame(loop); if (t - lastT < 30) return; const dt = Math.min(.1, (t - lastT) / 1000); lastT = t; if (play) advance(dt); paint(dt); }
  function run() { const go = !still && !document.hidden && seen && D; if (go && !raf) { lastT = performance.now(); raf = requestAnimationFrame(loop); } else if (!go && raf) { cancelAnimationFrame(raf); raf = 0; } if (fur && !still) go ? fur.start() : fur.stop(); }
  function size() { const w = sky.clientWidth, h = sky.clientHeight; if (!w || w === W && h === H) return; W = w; H = h; PAD = parseFloat(getComputedStyle(root).getPropertyValue("--pad")) || 26; if (!D) return; bake(); axis(); paint(0); }
  new ResizeObserver(size).observe(sky); new IntersectionObserver((e) => { seen = e[0].isIntersecting; run(); }).observe(sky); document.addEventListener("visibilitychange", run);

  async function load(first) {
    const mine = ++asked, r = await fetch("/monitoring/scene/?minutes=" + minutes, { headers: { "x-requested-with": "fetch" }, cache: "no-store" }); if (!r.ok) throw new Error("scene " + r.status); const d = await r.json(); if (mine !== asked || play) return;
    const before = known; D = d; known = new Set(d.alerts.map((a) => a.id)); size(); bake(); build(first); if (at != null) point(clamp(at, D.from, D.to));
    if (before && !first) for (const a of d.alerts) if (!before.has(a.id) && !a.seen) { const l = lamps.find((q) => q.all.some((z) => z.id === a.id)); if (l && !still) { rings.push({ x: l.x, y: l.y, k: 0, c: GLOW[a.l] }); if (fur) fur.act("hop"); } }
    hire(); furMood = ""; mood(); paint(seen ? 0 : 1); run();      // out of sight nothing moves: hang the lanterns up at once
  }
  const fail = () => { if (!D) strips.innerHTML = '<div class="wt-wait">The measurements did not load. The page tries again by itself.</div>'; };
  function choose(m) { minutes = m; mem.set("range", m); if (play) stop(); document.querySelectorAll("#wtRange button").forEach((q) => { const on = +q.dataset.m === m; q.setAttribute("aria-checked", on); q.tabIndex = on ? 0 : -1; }); lamps = []; known = null; load(true).catch(fail); }
  const buttons = [...document.querySelectorAll("#wtRange button")]; if (!buttons.some((q) => +q.dataset.m === minutes)) minutes = 1440;
  $("wtRange").addEventListener("click", (e) => { const q = e.target.closest("button"); if (q) choose(+q.dataset.m); });
  $("wtRange").addEventListener("keydown", (e) => { const s = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (!s) return; e.preventDefault(); const q = buttons[(buttons.indexOf(document.activeElement) + s + buttons.length) % buttons.length]; q.focus(); choose(+q.dataset.m); });

  // ------------------------------------------------------------ the list
  const list = $("wtList"); let level = "";
  function filter(l) { level = l; paintChips(); }
  function paintChips() { document.querySelectorAll("#wtChips button").forEach((q) => q.setAttribute("aria-pressed", String(q.dataset.l === level))); }
  function sift() { const q = $("wtFind").value.trim().toLowerCase(); let n = 0, all = 0; document.querySelectorAll(".wt-card, .wt-old").forEach((c) => { const ok = (!level || c.dataset.level === level) && (!q || c.textContent.toLowerCase().includes(q)); c.hidden = !ok; if (c.classList.contains("wt-card")) { all++; n += ok; } }); $("wtNoHit").hidden = !all || n > 0; }
  $("wtChips").addEventListener("click", (e) => { const q = e.target.closest("button"); if (q) { filter(q.dataset.l); sift(); } }); $("wtFind").addEventListener("input", sift);
  ["chips", "alerts", "seen"].forEach((k) => EHS.live.on(k, () => { paintChips(); sift(); }));
  /* "Seen" lets the lantern go. Undo hangs it up again */
  const undo = $("wtUndo"); let undoT = 0, last = [];
  const release = (ids) => { if (!D || still) return; for (const l of lamps) if (l.all.some((a) => ids.includes(a.id))) flying.push({ x: l.x, y: l.yy || l.y, r: l.r, l: l.l, k: 0 }); };
  function leave(c) { c.classList.add("go"); if (still || !c.animate) { c.style.display = "none"; return; } const h = c.offsetHeight; c.gone = c.animate([{ height: h + "px", opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(-40px) scale(.95)", height: h + "px", offset: .5 }, { height: 0, paddingTop: 0, paddingBottom: 0, borderWidth: 0, marginBottom: "-.6rem", opacity: 0, transform: "translateY(-40px) scale(.95)" }], { duration: 620, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" }); }
  function comeBack(c) { c.classList.remove("go"); c.style.display = ""; if (c.gone) c.gone.cancel(); }
  async function ack(ids, card) {
    release(ids); if (card) leave(card); if (fur && !still) fur.act("wave"); if (D) { D.alerts.forEach((a) => { if (ids.includes(a.id)) a.seen = true; }); hang(); furMood = ""; mood(); if (still) paint(0); }
    try { const r = await EHS.post("/monitoring/", { action: "ack", alert: ids.join(",") }); if (!r || !r.ok) throw 0; last = ids; undo.firstElementChild.textContent = ids.length > 1 ? ids.length + " alerts marked as seen" : "Marked as seen"; undo.hidden = false; clearTimeout(undoT); undoT = setTimeout(() => { undo.hidden = true; }, 7000); setTimeout(() => EHS.live.refresh(), card ? 640 : 0); }
    catch (e) { if (card) comeBack(card); undo.firstElementChild.textContent = "That did not reach the box. Try again."; last = []; undo.hidden = false; load().catch(fail); }
  }
  list.addEventListener("submit", (e) => { const f = e.target.closest(".wt-ack"); if (!f) return; e.preventDefault(); const c = f.closest(".wt-card"); ack(c.dataset.ids.split(","), c); });
  undo.lastElementChild.addEventListener("click", async () => { undo.hidden = true; if (!last.length) return; await EHS.post("/monitoring/", { action: "unack", alert: last.join(",") }).catch(() => 0); last = []; document.querySelectorAll(".wt-card.go").forEach(comeBack); EHS.live.refresh(); load().catch(fail); });

  paintChips(); choose(minutes); EHS.live.watch("monitoring", () => load().catch(fail), { every: 60, skip: () => !!play });
})();
