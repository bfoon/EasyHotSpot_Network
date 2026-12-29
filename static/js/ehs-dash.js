/* Overview: the picture of the network (canvas), the two small charts, and what moves when the numbers do. */
(function () {
  "use strict";
  const data = () => JSON.parse(document.getElementById("dxData").textContent), still = matchMedia("(prefers-reduced-motion: reduce)").matches; let D = data();

  // ───────────────────────── money and people, drawn ─────────────────────────
  const rev = document.getElementById("revChart"); let shown = "";
  function charts(first) {
    const now = JSON.stringify([D.sales, D.crowd]); if (now === shown) return; shown = now;
    rev.classList.toggle("first", first && !still); EHS.chart(rev, [{ color: "#c98900", points: D.sales.map((r) => [r[0], r[1]]) }], { type: "bar", fmt: (v) => EHS.num(v) });
    rev.querySelectorAll("rect[data-tip]").forEach((r, i) => { r.style.setProperty("--i", i); r.dataset.tip = `${D.sales[i][0]}: ${EHS.num(D.sales[i][1])} ${D.currency}, ${D.sales[i][2]} sale${D.sales[i][2] === 1 ? "" : "s"}`; });
    const box = document.getElementById("dxCrowd"), p = D.crowd.filter((x) => x[1] !== null); if (!box || p.length < 4) return void (box && (box.innerHTML = ""));
    const t0 = D.crowd[0][0], t1 = D.crowd[D.crowd.length - 1][0], max = Math.max(...p.map((x) => x[1]), 1), P = p.map(([t, v]) => [(t - t0) / (t1 - t0) * 200, 76 - v / max * 66]); let d = `M${P[0][0].toFixed(1)} ${P[0][1].toFixed(1)}`; for (let i = 1; i < P.length; i++) { const m = (P[i - 1][0] + P[i][0]) / 2; d += `C${m.toFixed(1)} ${P[i - 1][1].toFixed(1)} ${m.toFixed(1)} ${P[i][1].toFixed(1)} ${P[i][0].toFixed(1)} ${P[i][1].toFixed(1)}`; }
    box.innerHTML = `<svg viewBox="0 0 200 80" preserveAspectRatio="none"><defs><linearGradient id="dxg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#0b7a4b" stop-opacity=".28"/><stop offset="1" stop-color="#0b7a4b" stop-opacity="0"/></linearGradient></defs><path d="${d}L${P[P.length - 1][0].toFixed(1)} 80L${P[0][0].toFixed(1)} 80Z" fill="url(#dxg)"/><path class="l" d="${d}" fill="none" stroke="#0b7a4b" stroke-width="2" vector-effect="non-scaling-stroke" pathLength="1"/></svg>`;
  }

  // ───────────────────────── the living network ─────────────────────────
  const cv = document.getElementById("dxNet"), g = cv.getContext("2d"), GREEN = "#58d39b", GOLD = "#f3cf74", people = [], bits = [], rings = []; let W = 0, H = 0, cx = 0, cy = 0, R = 0, raf = 0, lastT = 0, seen = true;
  const MOST = 70;
  function size() { const b = cv.getBoundingClientRect(), k = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; cv.width = W * k; cv.height = H * k; g.setTransform(k, 0, 0, k, 0, 0); const narrow = W < 900 && W < 760; cx = narrow ? W / 2 : W * .7; cy = narrow ? H - 128 : H * .56; R = narrow ? Math.min(92, W * .24) : Math.min(H * .36, W * .17); if (still || !raf) paint(0); }
  const lines = () => D.wans.map((w, i) => { const n = D.wans.length, s = Math.min(170, R * 1.9), x = cx + (i - (n - 1) / 2) * s; return { w, x: Math.max(60, Math.min(W - 60, x)), y: W < 760 ? cy - R - 58 : 40 }; });
  function crowd(first) { const want = Math.min(MOST, D.online); while (people.length < want) { const i = people.length, ring = i < 14 ? 0 : i < 36 ? 1 : 2; people.push({ ring, a: Math.random() * 6.283, v: (.1 + Math.random() * .1) * (ring % 2 ? -1 : 1) / (1 + ring * .45), born: first ? 0 : 1, s: 2.2 + Math.random() * 1.5 }); if (!first) rings.push({ t: 0, c: GREEN }); } people.length = want; }
  /* how lively a line looks: 1 Mbps and 1 Gbps must both look like something */
  const pace = (bps) => (bps > 1000 ? Math.min(1, Math.log10(bps / 1000 + 1) / 5.5) : 0);
  const at = (l, k) => { const mx = (l.x + cx) / 2 + (l.x - cx) * .32, my = l.y + (cy - l.y) * .42, u = 1 - k; const y0 = l.y + 36; return [u * u * l.x + 2 * u * k * mx + k * k * cx, u * u * y0 + 2 * u * k * my + k * k * (cy - 24)]; };
  function cloud(x, y, s, c) { g.fillStyle = c; g.beginPath(); g.arc(x - s * .55, y + s * .12, s * .42, 0, 7); g.arc(x, y - s * .16, s * .58, 0, 7); g.arc(x + s * .58, y + s * .1, s * .44, 0, 7); g.rect(x - s * .55, y, s * 1.13, s * .54); g.fill(); }
  function paint(dt) {
    g.clearRect(0, 0, W, H); const L = lines();
    // the lines and what runs through them
    for (const l of L) {
      g.beginPath(); for (let k = 0; k <= 1.001; k += .05) { const [x, y] = at(l, k); k ? g.lineTo(x, y) : g.moveTo(x, y); } g.strokeStyle = l.w.up ? "rgba(255,255,255,.2)" : "rgba(255,110,125,.55)"; g.setLineDash(l.w.up ? [] : [5, 7]); g.lineWidth = 1.5; g.stroke(); g.setLineDash([]);
      if (l.w.up && dt) { for (const [b, dir] of [[l.w.rx, 1], [l.w.tx, -1]]) if (Math.random() < pace(b) * dt * 22 && bits.length < 260) bits.push({ n: l.w.n, k: dir > 0 ? 0 : 1, dir, v: .35 + pace(b) * .5, o: (Math.random() - .5) * 7 }); }
    }
    for (let i = bits.length - 1; i >= 0; i--) { const b = bits[i], l = L.find((x) => x.w.n === b.n); b.k += b.dir * b.v * dt; if (!l || b.k < 0 || b.k > 1) { bits.splice(i, 1); continue; } const [x, y] = at(l, b.k); g.globalAlpha = Math.min(1, Math.min(b.k, 1 - b.k) * 6); g.fillStyle = b.dir > 0 ? GREEN : GOLD; g.beginPath(); g.arc(x + b.o, y, 1.9, 0, 7); g.fill(); } g.globalAlpha = 1;
    // orbits and people
    for (let r = 0; r < 3; r++) { g.beginPath(); g.ellipse(cx, cy, R * (.62 + r * .3), R * (.62 + r * .3) * .62, 0, 0, 7); g.strokeStyle = `rgba(255,255,255,${.13 - r * .03})`; g.lineWidth = 1; g.stroke(); }
    const dots = people.map((p) => { p.a += p.v * dt; if (p.born > 0) p.born = Math.max(0, p.born - dt * .8); const k = (.62 + p.ring * .3) * (1 + p.born * 1.6); return { x: cx + Math.cos(p.a) * R * k, y: cy + Math.sin(p.a) * R * k * .62, z: Math.sin(p.a), s: p.s, o: 1 - p.born }; });
    const dot = (d) => { g.globalAlpha = (.5 + .5 * (d.z + 1) / 2) * d.o; g.fillStyle = "#d9fbe9"; g.beginPath(); g.arc(d.x, d.y, d.s * (.8 + .35 * (d.z + 1) / 2), 0, 7); g.fill(); g.globalAlpha = 1; };
    dots.filter((d) => d.z < 0).forEach(dot);
    // the box
    for (let i = rings.length - 1; i >= 0; i--) { const r = rings[i]; r.t += dt * .7; if (r.t > 1) { rings.splice(i, 1); continue; } g.beginPath(); g.arc(cx, cy, 30 + r.t * R, 0, 7); g.strokeStyle = r.c; g.globalAlpha = (1 - r.t) * .7; g.lineWidth = 2; g.stroke(); g.globalAlpha = 1; }
    const glow = g.createRadialGradient(cx, cy, 8, cx, cy, 78); glow.addColorStop(0, "rgba(88,211,155,.5)"); glow.addColorStop(1, "rgba(88,211,155,0)"); g.fillStyle = glow; g.fillRect(cx - 80, cy - 80, 160, 160);
    g.fillStyle = "#0e9a5e"; g.beginPath(); g.roundRect ? g.roundRect(cx - 26, cy - 26, 52, 52, 15) : g.rect(cx - 26, cy - 26, 52, 52); g.fill(); g.fillStyle = "#fff"; g.font = "800 27px Inter, system-ui, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText("E", cx, cy + 2);
    dots.filter((d) => d.z >= 0).forEach(dot); if (D.online > MOST) { g.font = "600 12px Inter, system-ui, sans-serif"; g.fillStyle = "#b7d6c6"; g.fillText(`and ${EHS.num(D.online - MOST)} more`, cx, cy + R * .92); }
    for (const l of L) { cloud(l.x, l.y, 17, l.w.up ? "#e8f7ef" : "#ff8c97"); g.font = "600 12px Inter, system-ui, sans-serif"; g.fillStyle = l.w.up ? "#d5e6dc" : "#ffc4ca"; g.textBaseline = "middle"; g.fillText(l.w.n.length > 18 ? l.w.n.slice(0, 17) + "…" : l.w.n + (l.w.up ? "" : " is down"), l.x, l.y + 25); }
  }
  function loop(t) { raf = requestAnimationFrame(loop); if (t - lastT < 30) return; const dt = Math.min(.1, (t - lastT) / 1000); lastT = t; paint(dt); }      // about 30 pictures a second is plenty
  function run() { const go = !still && !document.hidden && seen; if (go && !raf) { lastT = performance.now(); raf = requestAnimationFrame(loop); } else if (!go && raf) { cancelAnimationFrame(raf); raf = 0; } }
  crowd(true); size(); charts(true); new ResizeObserver(size).observe(cv); if (document.fonts) document.fonts.ready.then(() => still && paint(0));
  new IntersectionObserver((e) => { seen = e[0].isIntersecting; run(); }).observe(cv); document.addEventListener("visibilitychange", run); run();

  // numbers count up from nothing once, when the page opens
  if (!still) document.querySelectorAll(".dx-money [data-tween], .dx-tile [data-tween]").forEach((n) => { const last = n.textContent.trim(), to = parseFloat(last.replace(/,/g, "")); if (!(to > 0)) return; const t0 = performance.now(), step = (t) => { const k = Math.min(1, (t - t0) / 1100), v = to * (1 - (1 - k) ** 4); if (!n.isConnected) return; if (k < 1) { n.textContent = Math.round(v).toLocaleString("en"); requestAnimationFrame(step); } else n.textContent = last; }; requestAnimationFrame(step); });

  let money = D.sales[D.sales.length - 1][1];
  EHS.live.on("dash", () => { D = data(); crowd(false); charts(false); const m = D.sales[D.sales.length - 1][1]; if (m > money && !still) for (let i = 0; i < 3; i++) setTimeout(() => rings.push({ t: 0, c: GOLD }), i * 220); money = m; if (still) paint(0); });
})();
