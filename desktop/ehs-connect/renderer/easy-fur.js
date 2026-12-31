/* Easy, the box's furry friend: a soft little body with a light inside. This file draws and moves him; easy.js talks.
 *
 * The fur is brushed once, hair by hair, onto a few small hidden pictures. After that every frame bends the body like
 * something soft (row by row, so he leans, breathes, stretches and wobbles), and draws the living parts on it: eyes, lids,
 * mouth, the light in his belly, and the sprout on his head. Everything that moves hangs on springs, so nothing jumps.
 * 60 pictures a second only while something happens, 30 while he sits, 12 while he sleeps, none while the tab is hidden.
 *
 *   const e = new EasyFur(canvas, {fur: "mint", shape: "fluffy", wear: "scarf", size: 1});
 *   e.look(x, y)       where to look, in page pixels      e.mood("happy" | "calm" | "worried" | "think" | "listen" | "sleepy" | "sad" | "proud")
 *   e.act("wave" | "hop" | "dance" | "yawn" | "sneeze" | "nod" | "shake" | "paper" | "cheer")
 *   e.mouth({open, wide, round, teeth, tongue})           the shape of a sound, from easy.js
 *   e.turn(-1 … 1, up) his whole face to the side, until e.turn(0): when he speaks with somebody beside him
 *   e.talking = true   e.pet(amount)   e.grab(true, vx)   e.sleep(true)
 */
(function (g) {
  "use strict";
  const W = 260, H = 300, TAU = Math.PI * 2;
  const mix = (a, b, k) => a + (b - a) * k, clamp = (v, a, b) => Math.max(a, Math.min(b, v)), smooth = (a, b, v) => { const k = clamp((v - a) / (b - a), 0, 1); return k * k * (3 - 2 * k); };
  const FUR = {
    mint: { name: "Mint", top: [214, 246, 230], base: [150, 222, 192], low: [92, 186, 160], ink: [24, 58, 48], glow: [255, 214, 120], nub: [120, 204, 174] },
    snow: { name: "Snow", top: [255, 255, 255], base: [232, 238, 246], low: [186, 204, 226], ink: [38, 46, 62], glow: [255, 190, 104], nub: [212, 222, 236] },
    berry: { name: "Berry", top: [255, 198, 222], base: [246, 138, 184], low: [214, 84, 146], ink: [70, 18, 46], glow: [255, 226, 140], nub: [232, 112, 164] },
    lilac: { name: "Lilac", top: [234, 222, 255], base: [188, 164, 244], low: [136, 110, 214], ink: [42, 30, 82], glow: [150, 240, 255], nub: [164, 138, 230] },
    sun: { name: "Sun", top: [255, 240, 186], base: [255, 204, 104], low: [238, 152, 56], ink: [84, 46, 12], glow: [255, 255, 214], nub: [246, 180, 80] },
    night: { name: "Night", top: [104, 132, 190], base: [58, 78, 134], low: [30, 42, 86], ink: [10, 14, 32], glow: [110, 255, 214], nub: [48, 64, 114] },
  };
  const WEAR = { none: "Nothing", scarf: "Scarf", kufi: "Kufi", glasses: "Glasses", bow: "Bow tie", flower: "Flower" };
  // his body: how wide he is at each height (0 = top of the head, 1 = the ground), how long his hair is
  const SHAPE = { fluffy: { name: "Fluffy", w: 80, h: 206, hair: 15, pow: 2.7, wide: [.8, 1], eye: .335 }, puff: { name: "Puff", w: 80, h: 160, hair: 24, pow: 2.05, wide: [.98, 1], eye: .41 }, jelly: { name: "Jelly", w: 84, h: 200, hair: 0, pow: 2.6, wide: [.78, 1], eye: .35 } };

  function rng(seed) { let s = seed >>> 0; return () => { s = (s + 0x6D2B79F5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
  const rgb = (c, k, a) => `rgba(${clamp(c[0] * k, 0, 255) | 0},${clamp(c[1] * k, 0, 255) | 0},${clamp(c[2] * k, 0, 255) | 0},${a == null ? 1 : a})`;
  const blend = (a, b, k) => [mix(a[0], b[0], k), mix(a[1], b[1], k), mix(a[2], b[2], k)];

  /* Brush fur into a new picture. inside(x, y) → 0 at the rim … 1 in the middle, <0 outside; way(x, y) → angle of the hair;
     tone(x, y) → colour. Three coats: a dark, long undercoat, the coat, and a few bright hairs on the side of the light. */
  function brush(w, h, scale, o) {
    const c = document.createElement("canvas"); c.width = Math.ceil(w * scale); c.height = Math.ceil(h * scale);
    const x = c.getContext("2d"), r = rng(o.seed || 7), len = o.len || 9; x.scale(scale, scale); x.lineCap = "round"; if (o.under) o.under(x);
    const coat = (n, l, wd, lo, hi, alpha, bright) => {
      for (let i = 0; i < n; i++) {
        const px = r() * w, py = r() * h, d = o.inside(px, py); if (d < 0) continue;
        if (bright && r() > smooth(1.05, -.2, (px / w) * .55 + (py / h) * .75)) continue;
        const a = o.way(px, py) + (r() - .5) * (o.wild || .6), ln = l * (.6 + r() * .7) * (.6 + .4 * Math.min(1, d * 3 + .3)) * (o.trim ? o.trim(py) : 1);
        const shade = (lo + (hi - lo) * r()) * mix(.74, 1.08, smooth(0, .55, d)) * mix(1.12, .86, py / h), bend = (r() - .5) * .9;
        x.strokeStyle = rgb(o.tone(px, py), shade, alpha); x.lineWidth = wd * (.6 + r() * .7); x.beginPath(); x.moveTo(px, py);
        x.quadraticCurveTo(px + Math.cos(a) * ln * .55, py + Math.sin(a) * ln * .55, px + Math.cos(a + bend) * ln, py + Math.sin(a + bend) * ln); x.stroke();
      }
    };
    const area = w * h * (o.dense || 1);
    coat(area * .32, len * 1.25, 1.7, .55, .78, 1); coat(area * .62, len, 1.15, .8, 1.06, .95); coat(area * .34, len * .85, .7, 1.02, 1.24, .8); coat(area * .13, len * .8, .55, 1.3, 1.5, .75, true);
    return { c, w, h };
  }
  const oval = (cx, cy, rx, ry, pow) => (x, y) => 1 - Math.pow(Math.pow(Math.abs(x - cx) / rx, pow || 2) + Math.pow(Math.abs(y - cy) / ry, pow || 2), 1 / (pow || 2));
  const near = (x, y, cx, cy, rx, ry) => smooth(1.12, .72, Math.hypot((x - cx) / rx, (y - cy) / ry));

  class Spring {
    constructor(v, k, d) { this.v = v; this.to = v; this.s = 0; this.k = k || 120; this.d = d || 14; }
    step(dt) { this.s += ((this.to - this.v) * this.k - this.s * this.d) * dt; this.v += this.s * dt; return this.v; }
  }

  class EasyFur {
    constructor(canvas, o) {
      o = o || {}; this.cv = canvas; this.x = canvas.getContext("2d"); this.fur = FUR[o.fur] ? o.fur : "mint"; this.shape = SHAPE[o.shape] ? o.shape : "fluffy"; this.wear = WEAR[o.wear] ? o.wear : "none"; this.size = o.size || 1;
      this.t = 0; this.last = 0; this.run = false; this.calm = matchMedia("(prefers-reduced-motion: reduce)").matches; this.r = rng((Date.now() & 0xffff) + 3);
      const S = (v, k, d) => new Spring(v, k, d);
      this.s = { tw: S(0, 55, 11), hx: S(0, 60, 11), hy: S(0, 60, 11), ex: S(0, 260, 26), ey: S(0, 260, 26), lid: S(0, 460, 38), joy: S(0, 170, 22), brow: S(0, 110, 16), big: S(0, 80, 12), smile: S(.5, 90, 15), open: S(0, 640, 42), wide: S(0, 420, 36), round: S(0, 420, 36), teeth: S(0, 500, 40), tongue: S(0, 420, 38),
        y: S(0, 170, 12), sq: S(0, 210, 9), lean: S(0, 70, 6.5), roll: S(0, 60, 9), bend: S(0, 90, 6), str: S(0, 80, 8), blush: S(0, 40, 12), paper: S(0, 90, 12), glow: S(.5, 60, 12), warn: S(0, 30, 10), aL: S(.42, 85, 9), aR: S(.42, 85, 9), fL: S(0, 90, 10), fR: S(0, 90, 10), in: S(0, 90, 14) };
      this.sprout = Array.from({ length: 9 }, () => ({ a: 0, s: 0 })); this.bits = []; this.moodName = "calm"; this.asleep = false; this.talking = false; this.held = false; this.love = 0; this.blinkAt = 1.5; this.twitchAt = 2.5; this.glanceAt = 2; this.glance = null; this.acts = []; this.eyeTo = null;
      this.resize(); this.bake(); this._vis = () => { document.hidden ? this.stop() : this.start(); }; document.addEventListener("visibilitychange", this._vis);
    }
    resize(size) { if (size) this.size = size; const dpr = Math.min(2, g.devicePixelRatio || 1); this.k = this.size * dpr; this.cv.width = Math.round(W * this.k); this.cv.height = Math.round(H * this.k); this.cv.style.width = W * this.size + "px"; this.cv.style.height = H * this.size + "px"; }
    dress(fur, wear, shape) { const b = FUR[fur] && fur !== this.fur || SHAPE[shape] && shape !== this.shape; if (FUR[fur]) this.fur = fur; if (SHAPE[shape]) this.shape = shape; if (WEAR[wear]) this.wear = wear; if (b) this.bake(); this.s.sq.s = 3; this.wake(); }

    // half his width at height k (0 top … 1 ground), without the hair
    girth(k) { const q = SHAPE[this.shape], y = clamp(k, 0, 1) * 2 - 1, top = Math.pow(1 - Math.pow(Math.abs(y), q.pow), 1 / q.pow); return q.w * (y > .2 && this.shape !== "puff" ? Math.max(top, .86 * (1 - smooth(.72, 1.02, y)) + top * smooth(.72, 1.02, y)) : top) * mix(q.wide[0], q.wide[1], smooth(.05, .72, k)); }
    bake() {
      const p = FUR[this.fur], q = SHAPE[this.shape], sc = Math.max(1, Math.min(2, this.k * 1.15)), PAD = 34, bw = 2 * (q.w + PAD), bh = q.h + 2 * PAD, cx = bw / 2, jelly = !q.hair;
      this.pad = PAD; this.bw = bw; this.bh = bh; this.sc = sc;
      const inside = (x, y) => { const k = (y - PAD) / q.h; if (k < 0 || k > 1) return -1; const w = this.girth(k); return Math.min((w - Math.abs(x - cx)) / 30, k * 4.4, (1 - k) * 7 + .02) - .02; };
      const tone = (x, y) => { const k = (y - PAD) / q.h; let c = k < .45 ? blend(p.top, p.base, smooth(0, .45, k)) : blend(p.base, p.low, smooth(.5, 1.02, k) * .9); return blend(c, p.low, smooth(.5, 1, Math.abs(x - cx) / q.w) * .28); };
      // hair falls down, stands off at the sides and on the head: that is the soft outline
      const way = (x, y) => { const k = (y - PAD) / q.h, side = (x - cx) / Math.max(20, this.girth(k)), phi = mix(-Math.PI / 2, Math.PI / 2, smooth(-.05, this.shape === "puff" ? 1 : .3, k)), sd = side < 0 ? Math.min(side, -.45) : Math.max(side, .45), dx = Math.cos(phi) * sd * 1.5 + side * .55, dy = Math.sin(phi); return Math.atan2(dy, dx) + Math.sin(x * .09) * .14 + Math.sin(y * .07 + x * .04) * .12; };
      const blob = (w, h, r1, r2, seed, len, col) => { if (!jelly) return brush(w, h, sc, { seed, len, wild: .7, dense: 1.05, inside: (x, y) => { const k = clamp((y - r1 - 7) / (h - r1 - r2 - 14), 0, 1), r = mix(r1, r2, k), yy = r1 + 7 + k * (h - r1 - r2 - 14); return 1 - Math.hypot(x - w / 2, y - yy) / r; }, way: (x, y) => Math.atan2(1, (x - w / 2) / r2 * .7), tone: (x, y) => blend(col, p.low, y / h * .55) }); const c = this.sheet(w, h, sc), x = c.x; x.beginPath(); x.moveTo(w / 2 - r1, r1 + 7); x.arc(w / 2, r1 + 7, r1, Math.PI, 0); x.lineTo(w / 2 + r2, h - r2 - 7); x.arc(w / 2, h - r2 - 7, r2, 0, Math.PI); x.closePath(); const gr = x.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, rgb(col, 1.03, .96)); gr.addColorStop(1, rgb(p.low, 1.02, .96)); x.fillStyle = gr; x.fill(); x.save(); x.clip(); x.strokeStyle = "rgba(255,255,255,.75)"; x.lineWidth = 3; x.beginPath(); x.moveTo(w / 2 - r1 * .5, r1 + 8); x.lineTo(w / 2 - r2 * .56, h * .62); x.stroke(); x.restore(); return c; };
      this.p = { arm: blob(50, 76, 13, 15, 73, 8, blend(p.base, p.nub, .35)), foot: blob(50, 42, 13, 14, 79, 6, p.nub), tuft: [81, 82, 83].map((n) => jelly ? this.ball(26, 9, p) : brush(26, 26, sc, { seed: n, len: 6, wild: 1, dense: 1.1, inside: oval(13, 13, 7.5, 7.5), way: (x, y) => Math.atan2(y - 13, x - 13), tone: () => blend(p.base, p.nub, .5) })) };
      if (jelly) this.p.body = this.jelly(p, q, bw, bh, cx, PAD, sc); else {
        this.p.body = brush(bw, bh, sc, { seed: 11, len: q.hair, wild: this.shape === "puff" ? .75 : .5, dense: this.shape === "puff" ? .8 : .85, inside, way, tone, trim: (y) => 1 - .62 * smooth(.86, .98, (y - PAD) / q.h),
          under: (x) => { x.beginPath(); for (let i = 0; i <= 80; i++) { const k = i / 40, a = k <= 1 ? k : 2 - k, w = Math.max(0, this.girth(a) - 5); x.lineTo(cx + (k <= 1 ? w : -w), PAD + 5 + a * (q.h - 9)); } x.closePath(); const gr = x.createLinearGradient(0, PAD, 0, PAD + q.h); gr.addColorStop(0, rgb(p.top, .93)); gr.addColorStop(.45, rgb(p.base, .92)); gr.addColorStop(1, rgb(p.low, .84)); x.fillStyle = gr; x.fill(); } });
        const x = this.p.body.c.getContext("2d"), r = rng(5); x.lineCap = "round";                          // the long fine hairs at the rim, against the light
        for (let i = 0; i < (this.shape === "puff" ? 900 : 620); i++) { const k = Math.pow(r(), 1.25) * .94, sd = r() < .5 ? -1 : 1, w = this.girth(k), px = cx + sd * w * (.9 + r() * .1), py = PAD + k * q.h, a = way(px, py) + (r() - .5) * .7, ln = q.hair * (.7 + r() * .75); x.strokeStyle = rgb(blend(tone(px, py), p.top, .6), 1.06, .5); x.lineWidth = .7; x.beginPath(); x.moveTo(px, py); x.quadraticCurveTo(px + Math.cos(a) * ln * .6, py + Math.sin(a) * ln * .6, px + Math.cos(a + .3 * sd) * ln, py + Math.sin(a + .3 * sd) * ln + 1.5); x.stroke(); }
        // shading: round like a pillow, lit from the upper left
        x.globalCompositeOperation = "source-atop"; const li = x.createRadialGradient(cx - q.w * .42, PAD + q.h * .16, 6, cx - q.w * .2, PAD + q.h * .3, q.h * .8); li.addColorStop(0, "rgba(255,255,255,.42)"); li.addColorStop(.4, "rgba(255,255,255,.07)"); li.addColorStop(1, rgb(p.ink, 1, .2)); x.fillStyle = li; x.fillRect(0, 0, bw, bh);
        // where the face is the fur lies short and calm
        const fy = PAD + q.h * (q.eye + .045), fc = x.createRadialGradient(cx, fy, 8, cx, fy, 62); fc.addColorStop(0, rgb(p.top, 1, .6)); fc.addColorStop(.62, rgb(p.top, 1, .34)); fc.addColorStop(1, rgb(p.top, 1, 0)); x.save(); x.translate(cx, fy); x.scale(1.05, .68); x.translate(-cx, -fy); x.fillStyle = fc; x.fillRect(0, 0, bw, bh * 1.4); x.restore(); x.globalCompositeOperation = "source-over";
      }
      this.warp = this.sheet(bw, bh, sc);
    }
    sheet(w, h, sc) { const c = document.createElement("canvas"); c.width = Math.ceil(w * sc); c.height = Math.ceil(h * sc); const x = c.getContext("2d"); x.scale(sc, sc); return { c, x, w, h }; }
    ball(z, r, p) { const o = this.sheet(z, z, this.sc), x = o.x, gr = x.createRadialGradient(z / 2 - r * .35, z / 2 - r * .4, 1, z / 2, z / 2, r); gr.addColorStop(0, "#fff"); gr.addColorStop(.35, rgb(p.base, 1.04)); gr.addColorStop(1, rgb(p.low, 1)); x.fillStyle = gr; x.beginPath(); x.arc(z / 2, z / 2, r, 0, TAU); x.fill(); return o; }
    jelly(p, q, bw, bh, cx, PAD, sc) {
      const o = this.sheet(bw, bh, sc), x = o.x, path = (d) => { x.beginPath(); for (let i = 0; i <= 60; i++) { const k = i / 60; x.lineTo(cx + Math.max(0, this.girth(k) - d), PAD + d + k * (q.h - 2 * d)); } for (let i = 60; i >= 0; i--) { const k = i / 60; x.lineTo(cx - Math.max(0, this.girth(k) - d), PAD + d + k * (q.h - 2 * d)); } x.closePath(); };
      const gr = x.createLinearGradient(0, PAD, 0, PAD + q.h); gr.addColorStop(0, rgb(p.top, 1.02, .97)); gr.addColorStop(.42, rgb(blend(p.base, p.glow, .2), 1.03, .95)); gr.addColorStop(1, rgb(p.low, 1.02, .97)); path(0); x.fillStyle = gr; x.fill(); x.save(); x.clip();
      for (let i = 0; i < 11; i++) { path(i * 1.5); x.strokeStyle = `rgba(255,255,255,${.24 * (1 - i / 11)})`; x.lineWidth = 2.2; x.stroke(); } const ed = x.createRadialGradient(cx, PAD + q.h * .45, q.w * .55, cx, PAD + q.h * .5, q.w * 1.35); ed.addColorStop(0, rgb(p.low, 1, 0)); ed.addColorStop(1, rgb(p.low, .92, .55)); x.fillStyle = ed; x.fillRect(0, 0, bw, bh);
      x.filter = "blur(5px)"; x.fillStyle = "rgba(255,255,255,.85)"; x.beginPath(); x.ellipse(cx + q.w * .5, PAD + q.h * .24, 11, 34, -.3, 0, TAU); x.fill(); x.fillStyle = "rgba(255,255,255,.5)"; x.beginPath(); x.ellipse(cx - q.w * .62, PAD + q.h * .52, 5, 44, .1, 0, TAU); x.fill(); x.fillStyle = "rgba(255,255,255,.35)"; x.beginPath(); x.ellipse(cx, PAD + q.h * .97, q.w * .6, 9, 0, 0, TAU); x.fill(); x.filter = "none"; x.fillStyle = "rgba(255,255,255,.95)"; x.beginPath(); x.ellipse(cx + q.w * .5, PAD + q.h * .2, 4, 13, -.32, 0, TAU); x.fill(); x.beginPath(); x.arc(cx + q.w * .61, PAD + q.h * .335, 3.4, 0, TAU); x.fill(); x.restore(); return o;
    }
    put(s, x, y, o) { const c = this.x; o = o || {}; c.save(); c.translate(x, y); if (o.rot) c.rotate(o.rot); c.scale((o.sx || o.s || 1) * (o.flip ? -1 : 1), o.sy || o.s || 1); c.drawImage(s.c, -(o.ax == null ? s.w / 2 : o.ax), -(o.ay == null ? s.h / 2 : o.ay), s.w, s.h); c.restore(); }

    // ------------------------------------------------------------ what he is told
    start() { if (this.run || document.hidden) return; this.run = true; this.last = performance.now(); const f = (n) => { if (!this.run) return; requestAnimationFrame(f); const every = 1000 / this.rate(); if (n - this.last < every - 3) return; const dt = Math.min(.05, (n - this.last) / 1000); this.last = n; this.frame(dt); }; requestAnimationFrame(f); }
    stop() { this.run = false; }
    destroy() { this.stop(); document.removeEventListener("visibilitychange", this._vis); }
    rate() { return this.talking || this.held || this.acts.length || this.love > .05 || this.busyUntil > this.t ? 60 : this.asleep ? 12 : 30; }
    wake() { this.busyUntil = this.t + 1.4; }
    look(px, py) { this.eyeTo = px == null ? null : [px, py]; this.lookT = this.t; }
    turn(v, y) { this.turned = v ? [clamp(v, -1, 1), clamp(y || 0, -1, 1)] : null; this.wake(); }
    mood(m) { this.moodName = m || "calm"; this.wake(); }
    sleep(v) { if (v === this.asleep) return; this.asleep = v; if (!v) { this.s.y.s = -140; this.blinkAt = this.t + .2; } this.wake(); }
    pet(a) { this.love = clamp(this.love + a, 0, 1); this.s.sq.s += .5; if (this.r() < a * 1.6) this.bit("heart", (this.r() - .5) * 90, -10); this.wake(); }
    mouth(m) { this.sound = m; }
    grab(v, vx) { if (v) { this.s.bend.s += clamp((vx || 0) * -.02, -5, 5); this.s.str.to = 1; } else if (this.held) { this.s.str.to = 0; this.s.sq.s = 7; this.s.y.s = 60; } this.held = v; this.wake(); }
    act(n) { const len = { wave: 1.9, hop: .8, dance: 4.4, yawn: 2.2, sneeze: 1.5, nod: .9, shake: .9, paper: 3.4, cheer: 2 }[n]; if (!len || n === "yawn" && this.talking) return; this.acts = this.acts.filter((a) => a.n !== n); this.acts.push({ n, t: 0, len }); }
    bit(kind, dx, dy) { if (this.bits.length < 14) this.bits.push({ kind, x: W / 2 + (dx || 0), y: 84 + (dy || 0), t: 0, vx: (this.r() - .5) * 16, r: this.r() }); }
    jump(v) { this.s.sq.s = 4.5; setTimeout(() => { this.s.y.s = -v; }, 90); }

    // ------------------------------------------------------------ a moment of his life
    step(dt) {
      const s = this.s, t = this.t += dt, m = this.moodName, sleep = this.asleep, happy = this.love > .25; let lx = 0, ly = 0;
      // the eyes go first, then the face, then the whole body leans after it
      const tu = this.turned; if (tu) { lx = tu[0]; ly = tu[1] * .7; }
      else if (this.eyeTo && t - this.lookT < 6) { const b = this.cv.getBoundingClientRect(); lx = clamp((this.eyeTo[0] - (b.left + b.width / 2)) / 260, -1, 1); ly = clamp((this.eyeTo[1] - (b.top + b.height * .5)) / 260, -1, 1); }
      else { if (t > this.glanceAt) { this.glanceAt = t + 1.4 + this.r() * 3.6; this.glance = this.r() < .42 ? null : [(this.r() - .5) * 1.6, (this.r() - .6) * .9]; } if (this.glance) [lx, ly] = this.glance; }
      if (m === "think") { lx = .5 + Math.sin(t * .8) * .3; ly = -.8; } if (sleep || happy) { lx *= .1; ly = sleep ? .6 : -.1; } const slow = this.calm ? .4 : 1;
      s.ex.to = lx * 3.4; s.ey.to = ly * 3; s.hx.to = lx * slow; s.hy.to = (ly * .8 + (sleep ? .7 : 0)) * slow; s.lean.to = lx * .05 * slow; s.roll.to = { listen: .1, think: -.08, sad: .04 }[m] || 0; if (sleep) s.roll.to = .09; if (happy) s.roll.to = Math.sin(t * 2.4) * .08; if (this.talking) s.roll.to += Math.sin(t * 1.9) * .03 + Math.sin(t * 3.3) * .015;
      s.tw.to = tu && !sleep ? tu[0] : 0; if (tu) { s.lean.to = tu[0] * (this.talking ? .1 : .05) * slow; s.hx.to *= .35; }
      if (t > this.blinkAt) { this.blinkAt = t + (this.r() < .18 ? .24 : 1.8 + this.r() * 4.2); this.blinking = .11; } this.blinking = Math.max(0, (this.blinking || 0) - dt);
      s.lid.to = sleep || this.blinking ? 1 : { sleepy: .5, sad: .22, think: .12 }[m] || 0; s.joy.to = happy ? 1 : 0; s.big.to = { listen: .16, worried: .1, sad: .1 }[m] || (this.held ? .2 : 0); s.brow.to = { worried: 1, sad: 1, think: -.5, listen: -.6, happy: -.3, proud: -.5 }[m] || 0;
      s.smile.to = happy ? 1 : { happy: .9, proud: .9, calm: .55, listen: .4, think: .02, worried: -.55, sad: -.65, sleepy: .3 }[m] || .5; s.blush.to = happy || m === "proud" ? 1 : m === "happy" ? .55 : .22;
      s.glow.to = sleep ? .16 + Math.sin(t * 1.3) * .1 : { think: .7 + Math.sin(t * 5) * .3, listen: .85, happy: .8, proud: .95, sad: .25, worried: .65 + Math.sin(t * 6) * .25 }[m] || .55 + Math.sin(t * 1.7) * .1; if (this.talking) s.glow.to = .6 + s.open.v * .55; if (happy) s.glow.to = 1; s.warn.to = m === "worried" ? 1 : 0;
      const q = this.sound || {}; s.open.to = q.open || 0; s.wide.to = q.wide || 0; s.round.to = q.round || 0; s.teeth.to = q.teeth || 0; s.tongue.to = q.tongue || 0;
      // stubby arms: an angle each, 0 hangs down, 2.7 points up; `in` brings them in front of him
      let L = .4 + Math.sin(t * 1.4) * .05, R = .4 + Math.sin(t * 1.4 + .8) * .05, inn = 0, fL = 0, fR = 0; s.y.to = 0; s.sq.to = 0;
      if (this.talking) { L = .75 + Math.sin(t * 3.1) * .34; R = .8 + Math.sin(t * 2.7 + 1.4) * .4; } if (m === "listen") R = 2.25; if (m === "worried") { L = R = .2; } if (happy) { L = R = 1 + Math.sin(t * 5) * .16; } if (sleep) { L = R = .16; } if (m === "proud") { L = R = .95; } if (m === "think") { R = .5; inn = .85; }
      for (const a of this.acts) {
        a.t += dt; const k = a.t / a.len, env = Math.sin(Math.min(1, k) * Math.PI), first = !a.go; a.go = 1;
        if (a.n === "hop" && first) this.jump(330); if (a.n === "wave") { R = 2.35 + Math.sin(a.t * 13) * .42; s.roll.to = .08; s.smile.to = 1; }
        if (a.n === "cheer") { L = R = 2.5 + Math.sin(a.t * 17) * .25; s.smile.to = 1; s.joy.to = 1; if (this.r() < dt * 9) this.bit("spark", (this.r() - .5) * 180, -10 + this.r() * 60); if (first || a.t % .62 < dt) this.jump(230); }
        if (a.n === "dance") { const b = a.t * 7.4; s.lean.to = Math.sin(b) * .2; s.roll.to = Math.sin(b + .7) * .09; L = 1.3 + Math.sin(b) * 1; R = 1.3 - Math.sin(b) * 1; s.sq.to = Math.cos(b * 2) * .07; fL = Math.max(0, Math.sin(b)) * 9; fR = Math.max(0, -Math.sin(b)) * 9; if (k > .55) s.joy.to = 1; if (this.r() < dt * 2.4) this.bit("note", (this.r() - .5) * 170, 0); }
        if (a.n === "yawn") { s.open.to = Math.max(s.open.to, env * 1.2); s.round.to = env * .6; s.lid.to = Math.max(s.lid.to, env); s.str.v = mix(s.str.v, env * .25, .1); if (env > .3) L = R = 1.6 * env; s.hy.to -= env * .6; }
        if (a.n === "sneeze") { if (a.t < .9) { s.str.v = mix(s.str.v, .22, .08); s.hy.to = -.9; s.lid.to = .8; s.open.to = .4; } else { if (!a.done) { a.done = 1; s.sq.s = 8; s.hy.s = 22; for (let i = 0; i < 4; i++) this.bit("dust", (this.r() - .5) * 40, 40); } s.lid.to = 1; } }
        if (a.n === "nod") s.hy.to = Math.sin(a.t * 14) * .9; if (a.n === "shake") { s.hx.to = Math.sin(a.t * 17); s.lean.to = Math.sin(a.t * 17) * .09; } if (a.n === "paper") this.paperTill = t + .1;
      }
      this.acts = this.acts.filter((a) => a.t < a.len); s.paper.to = this.paper || this.paperTill > t ? 1 : 0; if (s.paper.to) { L = R = .95; inn = 1; if (!this.talking) { s.ey.to = 3; s.ex.to = Math.sin(t * 1.3) * 3; s.hy.to = .4; } }
      if (this.held) { L = R = 2.3 + Math.sin(t * 9) * .18; fL = Math.sin(t * 8) * 5; fR = -fL; } s.aL.to = L; s.aR.to = R; s.in.to = inn; s.fL.to = fL; s.fR.to = fR;
      this.love = Math.max(0, this.love - dt * .33); if (sleep && this.r() < dt * .42) this.bit("z", 34, -20); if (m === "think" && this.r() < dt * .8) this.bit("dot", 58, -34); if (m === "worried" && this.r() < dt * .35) this.bit("drop", 56, -10);
      for (const k in s) { s[k].step(dt / 2); s[k].step(dt / 2); }
      if (t > this.twitchAt) { this.twitchAt = t + 2 + this.r() * 5; this.sprout[0].s += (this.r() - .5) * 7; }
      const push = s.lean.s * -.35 + s.bend.s * -.12 + s.y.s * .003, n = this.sprout.length; this.sprout.forEach((b, i) => { const want = mix(.05, .5, i / n) + ({ worried: .14, sad: .22, listen: -.12, happy: -.03 }[m] || 0) + (sleep ? .2 : 0) + Math.sin(t * (m === "happy" ? 4 : 1.8) - i * .6) * .035; b.s += ((want + push * (.4 + i / n) - b.a) * (150 - i * 7) - b.s * 8) * dt; b.a += b.s * dt; });
      this.bits.forEach((b) => { b.t += dt; }); this.bits = this.bits.filter((b) => b.t < 1.7);
    }

    // ------------------------------------------------------------ and how it looks
    // where a point of him is after bending: k = height (1 ground … 0 top)
    sway(k) { k = Math.max(0, k); const s = this.s, u = Math.max(0, 1 - k); return (s.lean.v * 150 * Math.pow(u, 1.45) + s.bend.v * 46 * (this.held ? Math.pow(k, 1.4) : Math.pow(u, 1.6))) + Math.sin(this.t * 1.6 + u * 2.4) * .9 * u; }
    swell(k) { const s = this.s, br = Math.sin(this.t * (this.asleep ? 1.5 : 2.2)); return 1 + br * .014 * Math.sin(k * Math.PI) + s.sq.v * .5 * Math.sin(Math.pow(k, 1.3) * Math.PI * .8) - s.str.v * .16 * Math.sin(k * Math.PI); }
    frame(dt) {
      this.step(dt); const c = this.x, s = this.s, p = FUR[this.fur], q = SHAPE[this.shape], y = Math.min(5, s.y.v), hang = s.str.v, top = 277 - q.h;
      c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, this.cv.width, this.cv.height); c.setTransform(this.k, 0, 0, this.k, 0, 0); c.imageSmoothingQuality = "high";
      const k0 = clamp(1 + y / 90, .4, 1) * (1 - clamp(hang, 0, 1)), sh = c.createRadialGradient(130, 0, 6, 130, 0, 92), wl = s.glow.v * .3; if (k0 > .02) { sh.addColorStop(0, `rgba(0,0,0,${.36 * k0})`); sh.addColorStop(1, "rgba(0,0,0,0)"); c.save(); c.translate(0, 287); c.scale(1, .12); c.fillStyle = sh; c.fillRect(30, -100, 200, 200); const w = c.createRadialGradient(130, 0, 6, 130, 0, 110); w.addColorStop(0, rgb(p.glow, 1, wl * k0)); w.addColorStop(1, rgb(p.glow, 1, 0)); c.fillStyle = w; c.fillRect(10, -115, 240, 230); c.restore(); }
      c.save(); c.translate(130, 284); c.rotate(s.roll.v); c.scale(1, 1 - s.sq.v * .42 + hang * .1 + clamp(s.y.s * -.0002, -.05, .07)); c.translate(-130, -284 + y - hang * 22);
      for (const d of [-1, 1]) this.put(this.p.foot, 130 + d * 32 + this.sway(1), 279 - (d < 0 ? s.fL.v : s.fR.v) + hang * 9, { ax: 25, ay: 20, rot: d * -.06 + (this.held ? Math.sin(this.t * 8 + d) * .3 : 0), sx: 1.12 });
      this.drawSprout(c, p, q, top); const front = s.in.v > .4; if (!front) for (const d of [-1, 1]) this.arm(d, q, top); else if (this.moodName === "think") this.arm(-1, q, top);
      // the body, bent row by row
      const o = this.warp, b = this.p.body.c, x = o.x, hh = b.height, st = Math.max(2, Math.round(this.sc * 2)), ww = b.width; x.setTransform(1, 0, 0, 1, 0, 0); x.clearRect(0, 0, ww, hh);
      for (let r = 0; r < hh; r += st) { const k = (r / this.sc - this.pad) / q.h, kk = clamp(k, -.1, 1.05), sw = this.swell(clamp(kk, 0, 1)), dx = this.sway(kk) * this.sc; x.drawImage(b, 0, r, ww, st, ww / 2 - ww / 2 * sw + dx, r, ww * sw, st); }
      this.light(x, p, q, ww, hh); c.drawImage(o.c, 130 - this.bw / 2, top - this.pad, this.bw, this.bh);
      const fk = q.eye, fx = 130 + this.sway(fk) + s.hx.v * 13 + Math.sin(s.tw.v * .62) * 58, fy = top + q.h * fk + s.hy.v * 7;
      if (this.wear === "scarf") this.scarf(c, 130 + this.sway(.58), top + q.h * .58, this.girth(.58) * this.swell(.58)); if (this.wear === "bow") this.bow(c, 130 + this.sway(.6) + s.hx.v * 6, top + q.h * .6);
      this.face(c, fx, fy, p); if (this.wear === "kufi") this.kufi(c, 130 + this.sway(.02) + s.hx.v * 3 + s.tw.v * 5, top + 13); if (this.wear === "flower") this.flower(c, 130 + this.sway(.1) + 42, top + 26);
      if (front) { if (s.paper.v > .03) this.news(c); if (this.moodName !== "think" || s.paper.v > .03) this.arm(-1, q, top, true); this.arm(1, q, top, true); }
      c.restore(); this.drawBits(c);
    }
    light(x, p, q, ww, hh) {                                    // inside him: a warm light, and three arcs of it
      const s = this.s, sc = this.sc, k = .72, cx = ww / 2 + this.sway(k) * sc + s.hx.v * 5 * sc, cy = (this.pad + q.h * k) * sc, col = blend(p.glow, [255, 96, 60], s.warn.v * .85), g0 = clamp(s.glow.v, 0, 1.2), R = q.w * 1.02 * sc; x.save(); x.globalCompositeOperation = "source-atop";
      const gr = x.createRadialGradient(cx, cy + 6 * sc, 2, cx, cy, R); gr.addColorStop(0, rgb(blend(col, [255, 255, 255], .4), 1, .82 * g0)); gr.addColorStop(.35, rgb(col, .97, .66 * g0)); gr.addColorStop(1, rgb(col, 1, 0)); x.fillStyle = gr; x.fillRect(0, 0, ww, hh);
      x.lineCap = "round"; const run = this.moodName === "think" || this.moodName === "listen" ? 5 : this.talking ? 6.5 : 1.9; for (let i = 0; i < 4; i++) { const a = clamp(.5 + .5 * Math.sin(this.t * run - i * 1.1), 0, 1) * .75 + .25, r = [0, 11, 21, 31][i] * sc; x.strokeStyle = x.fillStyle = `rgba(255,255,250,${a * Math.min(1, g0 * 1.05)})`; x.shadowColor = rgb(col, .95, 1); x.shadowBlur = 9 * sc; x.lineWidth = 5 * sc; x.beginPath(); if (!i) { x.arc(cx, cy + 14 * sc, 3.8 * sc, 0, TAU); x.fill(); } else { x.arc(cx, cy + 14 * sc, r, -Math.PI * .76, -Math.PI * .24); x.stroke(); } } x.restore();
    }
    arm(d, q, top, front) { const s = this.s, k = this.shape === "puff" ? .55 : .5, a = d < 0 ? s.aL.v : s.aR.v, w = this.girth(k) * this.swell(k); if (front) { const th = this.moodName === "think" && s.paper.v < .1; this.put(this.p.arm, 130 + this.sway(k) + d * (th ? 46 : 58), top + q.h * (th ? .68 : .66), { ax: 25, ay: 14, rot: d * (th ? 2.45 : 1.02) * mix(.5, 1, s.in.v), sx: .95, sy: th ? .8 : .78 }); return; }
      this.put(this.p.arm, 130 + this.sway(k) + d * (w - 11), top + q.h * k + 4 - Math.max(0, a - 1.4) * 5, { ax: 25, ay: 15, rot: -d * a, flip: d > 0, s: this.shape === "puff" ? .78 : 1 }); }
    drawSprout(c, p, q, top) {
      let x = 130 + this.sway(0) + this.s.hx.v * 5, y = top + (this.shape === "puff" ? -7 : 9), a = -Math.PI / 2 + this.s.lean.v * 1.4 - .12; const n = this.sprout.length, pts = [];
      for (let i = 0; i < n; i++) { a += this.sprout[i].a; x += Math.cos(a) * 5.7; y += Math.sin(a) * 5.7; pts.push([x, y, a, i / n]); } for (const [px, py, r, k] of pts) this.put(this.p.tuft[Math.round(k * n) % 3], px, py, { rot: r, s: mix(1, .5, k) });
      const col = this.s.warn.v > .5 ? [255, 92, 60] : this.moodName === "think" || this.moodName === "listen" ? [96, 196, 255] : [70, 224, 142], l = clamp(this.s.glow.v, .2, 1), R = 19 * (.75 + l * .4), gr = c.createRadialGradient(x, y, 1, x, y, R); gr.addColorStop(0, rgb(col, 1.1, .75 * l)); gr.addColorStop(1, rgb(col, 1, 0)); c.fillStyle = gr; c.fillRect(x - R, y - R, 2 * R, 2 * R); const b = c.createRadialGradient(x - 2, y - 2.4, .6, x, y, 6.8); b.addColorStop(0, "#fff"); b.addColorStop(.5, rgb(blend(col, [255, 255, 255], .25), 1)); b.addColorStop(1, rgb(col, .82)); c.fillStyle = b; c.beginPath(); c.arc(x, y, 6.8, 0, TAU); c.fill();
    }
    face(c, fx, fy, p) {
      const s = this.s, hx = s.hx.v; c.save(); c.translate(fx, fy); c.rotate(s.lean.v * .5);
      if (Math.abs(s.tw.v) > .02) {                            // turned: the face goes round the head, what is far gets narrow
        const a = s.tw.v * .62, at = (d) => [Math.sin(a + d) - Math.sin(a), Math.max(.12, Math.cos(a + d))];
        for (const d of [-1, 1]) { const [x, w] = at(d * .52); c.save(); c.translate(x * 60 - d * 30 * w, 0); c.scale(w, 1); if (this.wear === "glasses") this.glass(c, d); this.eye(c, d, p); c.restore(); }
        const [mx, mw] = at(s.tw.v * .06); c.save(); c.translate(mx * 60, 0); c.scale(mw, 1); this.lips(c, p); if (this.wear === "glasses") { c.beginPath(); c.lineWidth = 3; c.strokeStyle = "#2a2320"; c.moveTo(-9, -2); c.quadraticCurveTo(0, -7, 9, -2); c.stroke(); } c.restore(); c.restore(); return;
      }
      if (s.blush.v > .02) for (const d of [-1, 1]) { const x = d * 45 * (1 - d * hx * .16), gr = c.createRadialGradient(x, 21, 1, x, 21, 13); gr.addColorStop(0, `rgba(255,104,112,${.5 * s.blush.v})`); gr.addColorStop(1, "rgba(255,104,112,0)"); c.fillStyle = gr; c.fillRect(x - 14, 7, 28, 28); }
      for (const d of [-1, 1]) this.eye(c, d, p); this.lips(c, p); if (this.wear === "glasses") this.glasses(c); c.restore();
    }
    eye(c, d, p) {
      const s = this.s, near = 1 + d * s.hx.v * .09, x = d * 30 * (1 - d * s.hx.v * .13), z = 1 + s.big.v, rx = 10.6 * near * z, ry = 14 * near * z, lid = clamp(s.lid.v, 0, 1), joy = clamp(s.joy.v, 0, 1), ink = rgb(p.ink, 1); c.save(); c.translate(x, 0); c.lineCap = "round";
      if (joy > .55 || lid > .86) { c.strokeStyle = ink; c.lineWidth = 4.2; c.beginPath(); const up = joy > .55 ? -1 : 1; c.moveTo(-rx * .95, up < 0 ? 4 : 1); c.quadraticCurveTo(0, up * 12 + (up < 0 ? 2 : -2), rx * .95, up < 0 ? 4 : 1); c.stroke(); }
      else { const open = 1 - lid * .92; c.save(); c.beginPath(); c.ellipse(0, ry * lid * .45, rx, Math.max(1.6, ry * open), 0, 0, TAU); c.fillStyle = ink; c.fill(); c.clip(); const gr = c.createRadialGradient(s.ex.v, ry * .85 + s.ey.v, 1, s.ex.v, ry * .5, ry * 1.1); gr.addColorStop(0, rgb(blend(p.ink, p.glow, .72), 1.1, .95)); gr.addColorStop(.6, rgb(blend(p.ink, p.low, .4), 1, .5)); gr.addColorStop(1, rgb(p.ink, .7, 0)); c.fillStyle = gr; c.fillRect(-rx, -ry, 2 * rx, 2 * ry);
        c.fillStyle = "#fff"; c.beginPath(); c.ellipse(-3 + s.ex.v * .95, -5.2 + s.ey.v * .95, 3.7 * z, 4.5 * z, -.25, 0, TAU); c.fill(); c.globalAlpha = .8; c.beginPath(); c.arc(3.8 + s.ex.v * .8, 5 + s.ey.v * .8, 1.9 * z, 0, TAU); c.fill(); c.restore(); }
      const b = s.brow.v; c.globalAlpha = clamp(.45 + Math.abs(b) * .6, 0, 1); c.strokeStyle = rgb(p.ink, 1.1); c.lineWidth = 2.7; c.beginPath(); c.translate(0, -ry - 8 + Math.min(0, b) * 4); c.rotate(d * b * .36); c.moveTo(-6.5, 1); c.quadraticCurveTo(0, -3.6, 6.5, 1); c.stroke(); c.restore();
    }
    lips(c, p) {
      const s = this.s, o = clamp(s.open.v, 0, 1.3), my = 21, w = 8.6 + s.wide.v * 5.5 - s.round.v * 2.6 + Math.max(0, s.smile.v) * 2.8 * (1 - s.round.v) + o * 3, sm = s.smile.v * (1 - s.round.v * .8), cy = my - sm * 3.4, ink = rgb(p.ink, 1); c.save(); c.translate(s.hx.v * 2.5, 0); c.lineCap = "round"; c.lineJoin = "round";
      if (o > .045) { const dn = my + 2 + o * 20, up = my - 1.5 - s.round.v * 3; const m = new Path2D(); m.moveTo(-w, cy); m.quadraticCurveTo(0, up + sm * 2.4, w, cy); m.bezierCurveTo(w * 1.04, mix(cy, dn, .74), w * .58, dn, 0, dn); m.bezierCurveTo(-w * .58, dn, -w * 1.04, mix(cy, dn, .74), -w, cy); m.closePath(); c.save(); c.fillStyle = "#6b1f2c"; c.fill(m); c.clip(m); const tg = clamp(s.tongue.v, 0, 1); c.fillStyle = "#ff8f97"; c.beginPath(); c.ellipse(0, dn + 2 - tg * o * 9 - tg * 1.5, w * .74, 7, 0, 0, TAU); c.fill(); c.fillStyle = "#fffdf8"; const th = .8 + s.teeth.v * 3.4; c.fillRect(-w * .66, up - 6, w * 1.32, 6 + th + sm); if (s.teeth.v > .35) c.fillRect(-w * .5, dn - s.teeth.v * 3, w, 6); c.restore(); c.strokeStyle = ink; c.lineWidth = 2; c.stroke(m); }
      else { c.strokeStyle = ink; c.lineWidth = 3; c.beginPath(); c.moveTo(-w, cy); c.quadraticCurveTo(0, my + sm * 7, w, cy); c.stroke(); } c.restore();
    }
    // ------------------------------------------------------------ clothes and things
    scarf(c, x, y, w) { const sw = Math.sin(this.t * 1.7) * 2 - this.s.lean.s * 9; w -= 1; c.save(); c.translate(x, y); const stripe = (path) => { c.save(); path(); c.clip(); c.fillStyle = "#0b7a4b"; c.fillRect(-120, -30, 240, 110); for (let r = -2; r < 5; r++) [["#ce1126", 4], ["#fff", 1.2], ["#1b3f9c", 5], ["#fff", 1.2]].reduce((at, [q, h]) => { c.fillStyle = q; c.fillRect(-120, at, 240, h); return at + h; }, -14 + r * 25); c.restore(); path(); c.strokeStyle = "rgba(0,0,0,.22)"; c.lineWidth = 1; c.stroke(); };
      stripe(() => { c.beginPath(); c.moveTo(26, 6); c.lineTo(46, 3); c.quadraticCurveTo(51 + sw * .4, 28, 47 + sw, 54); c.lineTo(29 + sw, 57); c.quadraticCurveTo(33 + sw * .4, 30, 26, 6); c.closePath(); }); stripe(() => { c.beginPath(); c.moveTo(-w, -9); c.quadraticCurveTo(0, 13, w, -9); c.quadraticCurveTo(w + 5, 1, w - 1, 10); c.quadraticCurveTo(0, 32, -w + 1, 10); c.quadraticCurveTo(-w - 5, 1, -w, -9); c.closePath(); }); c.restore(); }
    bow(c, x, y) { c.save(); c.translate(x, y); c.fillStyle = "#c22637"; for (const d of [-1, 1]) { c.beginPath(); c.moveTo(0, 0); c.quadraticCurveTo(d * 12, -14, d * 26, -11); c.quadraticCurveTo(d * 21, 0, d * 26, 12); c.quadraticCurveTo(d * 12, 13, 0, 0); c.fill(); } c.fillStyle = "#8a1624"; c.beginPath(); c.ellipse(0, 0, 5.8, 6.8, 0, 0, TAU); c.fill(); c.fillStyle = "rgba(255,255,255,.8)"; for (const q of [[-15, -3], [-18, 5], [15, -3], [18, 5], [-9, 1], [10, 2]]) { c.beginPath(); c.arc(q[0], q[1], 1.5, 0, TAU); c.fill(); } c.restore(); }
    glass(c, d) { c.lineWidth = 3; c.strokeStyle = "#2a2320"; c.beginPath(); c.arc(d * 30 * (1 - d * this.s.hx.v * .13), 1, 21, 0, TAU); c.fillStyle = "rgba(225,242,255,.16)"; c.fill(); c.stroke(); }
    glasses(c) { for (const d of [-1, 1]) this.glass(c, d); c.beginPath(); c.moveTo(-9, -2); c.quadraticCurveTo(0, -7, 9, -2); c.stroke(); }
    kufi(c, x, y) { const w = this.girth(.1) * .98; c.save(); c.translate(x, y); c.rotate(this.s.lean.v * .9); c.beginPath(); c.moveTo(-w, 9); c.quadraticCurveTo(-w * .95, -25, 0, -27); c.quadraticCurveTo(w * .95, -25, w, 9); c.quadraticCurveTo(0, 22, -w, 9); c.closePath(); c.fillStyle = "#17324f"; c.fill(); c.save(); c.clip(); c.strokeStyle = "#e2b04a"; c.lineWidth = 1.7; for (let i = -8; i <= 8; i++) { c.beginPath(); c.moveTo(i * 9 - 4.5, 13); c.lineTo(i * 9, 2); c.lineTo(i * 9 + 4.5, 13); c.stroke(); } for (const [a, b] of [[0, 10], [-10, -1]]) { c.beginPath(); c.moveTo(-w, a); c.quadraticCurveTo(0, b, w, a); c.stroke(); } c.fillStyle = "#e2b04a"; for (let i = -5; i <= 5; i++) { c.beginPath(); c.arc(i * 9.4, -14 + Math.abs(i) * .5, 1.8, 0, TAU); c.fill(); } c.restore(); c.strokeStyle = "rgba(0,0,0,.3)"; c.lineWidth = 1; c.stroke(); c.restore(); }
    flower(c, x, y) { c.save(); c.translate(x, y); c.rotate(.25 + this.s.lean.v + Math.sin(this.t * 1.3) * .04); for (let i = 0; i < 6; i++) { c.save(); c.rotate(i / 6 * TAU); c.fillStyle = i % 2 ? "#ff5b88" : "#ff7ea1"; c.beginPath(); c.ellipse(0, -9.5, 5.8, 9, 0, 0, TAU); c.fill(); c.restore(); } c.fillStyle = "#ffd257"; c.beginPath(); c.arc(0, 0, 5.2, 0, TAU); c.fill(); c.restore(); }
    news(c) { const k = this.s.paper.v, y = mix(330, 236, Math.min(1.04, k)); c.save(); c.translate(130 + this.sway(.8), y); c.rotate(Math.sin(this.t * 1.2) * .012); for (const d of [-1, 1]) { c.save(); c.transform(1, d * -.06, 0, 1, 0, 0); c.fillStyle = d < 0 ? "#f3ecdc" : "#fbf6e9"; c.strokeStyle = "rgba(60,45,30,.35)"; c.lineWidth = 1; c.beginPath(); c.rect(d < 0 ? -53 : 0, -36, 53, 72); c.fill(); c.stroke(); c.fillStyle = "#2c2520"; if (d < 0) { c.font = "700 9.5px Georgia,serif"; c.textAlign = "center"; c.fillText("THE EASY", -26.5, -25.5); c.fillRect(-48, -21.5, 43, .9); } else c.fillRect(5, -30, 43, 3.2); c.fillStyle = "rgba(60,48,40,.5)"; for (let i = 0; i < 9; i++) if (!(d > 0 && i < 4)) c.fillRect(d < 0 ? -48 : 5, -16 + i * 5.4, i % 4 === 3 ? 26 : 43, 1.8); if (d > 0) { c.fillStyle = "#b9ad97"; c.fillRect(5, -23, 43, 25); c.fillStyle = "#857a68"; c.beginPath(); c.moveTo(5, 2); c.lineTo(19, -14); c.lineTo(30, -3); c.lineTo(37, -10); c.lineTo(48, 2); c.fill(); } c.restore(); } c.restore(); }
    drawBits(c) {
      for (const b of this.bits) { const k = b.t / 1.7, a = k < .15 ? k / .15 : 1 - smooth(.55, 1, k), x = b.x + b.vx * b.t + Math.sin(b.t * 3 + b.r * 6) * 5, y = b.y - b.t * (b.kind === "drop" ? -22 : 34); c.save(); c.globalAlpha = a; c.translate(x, y); const z = .7 + b.r * .5; c.scale(z, z);
        if (b.kind === "heart") { c.fillStyle = "#ee4b6a"; c.beginPath(); c.moveTo(0, 6); c.bezierCurveTo(-13, -4, -6, -13, 0, -5.5); c.bezierCurveTo(6, -13, 13, -4, 0, 6); c.fill(); }
        else if (b.kind === "z") { c.font = `800 ${13 + k * 9}px system-ui,sans-serif`; c.lineWidth = 3; c.strokeStyle = "rgba(15,40,28,.55)"; c.strokeText("z", 0, 0); c.fillStyle = "#e4f6ec"; c.fillText("z", 0, 0); }
        else if (b.kind === "note") { c.fillStyle = "#2fbf7c"; c.beginPath(); c.ellipse(-2, 6, 4.6, 3.4, -.3, 0, TAU); c.fill(); c.fillRect(1.4, -10, 1.9, 16); c.beginPath(); c.moveTo(1.4, -10); c.quadraticCurveTo(10, -7, 8, 1); c.quadraticCurveTo(8, -4, 1.4, -5); c.fill(); }
        else if (b.kind === "spark") { c.fillStyle = "#ffc93c"; c.beginPath(); for (let i = 0; i < 8; i++) { const q = i / 8 * TAU, r = i % 2 ? 2.4 : 8; c.lineTo(Math.cos(q) * r, Math.sin(q) * r); } c.fill(); }
        else if (b.kind === "drop") { c.fillStyle = "#74c3ee"; c.beginPath(); c.moveTo(0, -7); c.quadraticCurveTo(6, 2, 0, 5); c.quadraticCurveTo(-6, 2, 0, -7); c.fill(); }
        else { c.fillStyle = b.kind === "dust" ? "rgba(200,190,175,.8)" : "#d8efe2"; c.strokeStyle = "rgba(15,40,28,.25)"; c.beginPath(); c.arc(0, 0, b.kind === "dust" ? 4 : 4.6, 0, TAU); c.fill(); c.stroke(); } c.restore(); }
    }
  }
  EasyFur.FUR = FUR; EasyFur.WEAR = WEAR; EasyFur.SHAPE = SHAPE; EasyFur.W = W; EasyFur.H = H; g.EasyFur = EasyFur;
})(window);
