/* The AI team talks. Two of Easy's friends turn to each other, open their mouths and speak their own language: chirps you can
 * switch on, and signs that nobody but them writes, which turn into plain words while they are spoken.
 *
 *   const t = new AiTalk({ box, find: (line, who) => ({ fur, el }) | null, under: true, after: (line) => … });
 *   t.play([{ id, src, dst, name, to_name, text }, …])      one after the other      t.stop()      t.voice(true)
 * box: a positioned element around all of them. find(line, "src" | "dst"): the creature and its card. */
(function (g) {
  "use strict";
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches, wait = (ms) => new Promise((r) => setTimeout(r, ms)), clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  // ------------------------------------------------------------ their script: 24 signs, each of two or three strokes of the same family
  const SIGNS = 24, sign = (() => {
    const r = ((s) => () => ((s = (s * 48271) % 2147483647) / 2147483647))(77), P = [[5, 5], [12, 5], [19, 5], [5, 12], [12, 12], [19, 12], [5, 19], [12, 19], [19, 19]], out = [];
    for (let i = 0; i < SIGNS; i++) {
      const p = () => P[(r() * 9) | 0], a = p(), b = p(), c = p(), d = p(); let s = `M${a}`; s += i % 3 === 0 ? `Q${b} ${c}` : i % 3 === 1 ? `L${b}L${c}` : `A6 6 0 0 ${i & 1} ${b[0] === a[0] && b[1] === a[1] ? [a[0] + 5, a[1] - 5] : b}`;
      out.push(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><path d='${s}' fill='none' stroke='black' stroke-width='2.7' stroke-linecap='round' stroke-linejoin='round'/><circle cx='${d[0]}' cy='${d[1]}' r='${i % 4 ? 2.4 : 3.4}'/></svg>`);
    } return out;
  })();
  const code = (c) => (c.toLowerCase().charCodeAt(0) * 7 + 3) % SIGNS;
  const css = document.createElement("style");
  css.textContent = `.tk-b{position:absolute;z-index:30;background:#fff;color:#17271f;border-radius:16px;padding:9px 14px 10px;font-size:15px;line-height:1.42;box-shadow:0 10px 34px #0004;pointer-events:none;opacity:0;transform:scale(.86);transition:opacity .16s,transform .2s cubic-bezier(.3,1.6,.6,1);text-align:left}
.tk-b.on{opacity:1;transform:none}.tk-b small{display:block;color:#5a7468;font-size:12.5px;margin-bottom:1px}.tk-b::after{content:"";position:absolute;left:var(--x,50%);width:16px;height:16px;margin-left:-8px;background:inherit;transform:rotate(45deg);border-radius:3px}.tk-b.up::after{top:-6px}.tk-b.down::after{bottom:-6px}
.tk-b w{display:inline-block;white-space:nowrap}.tk-b i{display:inline-block;width:.98em;height:1.08em;vertical-align:-.2em;margin-right:.05em;background:#0b8f5c}.tk-f{position:absolute;z-index:29;width:20px;height:20px;background:#8ff0c2;pointer-events:none}
${sign.map((s, i) => { const u = `url("data:image/svg+xml,${encodeURIComponent(s)}") center/contain no-repeat`; return `.tk-${i}{-webkit-mask:${u};mask:${u}}`; }).join("")}`;
  document.head.appendChild(css);

  // ------------------------------------------------------------ their voice: every letter a small whistle, the vowels sing
  const VOWEL = { a: [1, .92, .35, 0], e: [1.26, .5, .85, .25], i: [1.5, .32, 1, .55], o: [.84, .72, 0, 0, .95], u: [.7, .4, 0, 0, 1], y: [1.4, .3, .8, .5] };
  const mouthOf = (c) => { const v = VOWEL[c.normalize("NFD")[0]]; if (v) return { open: v[1], wide: v[2], teeth: v[3], round: v[4] || 0 }; if ("mbp".includes(c)) return { open: 0, wide: .1 }; if ("fvszcjx".includes(c)) return { open: .2, wide: .55, teeth: 1 }; if ("ldtn".includes(c)) return { open: .4, wide: .3, tongue: 1 }; if ("wq".includes(c)) return { open: .25, round: 1 }; return /\p{L}|\d/u.test(c) ? { open: .45, wide: .35, tongue: .3 } : { open: 0 }; };
  let ac = null;
  function chirp(c, base, last) {
    if (!ac || ac.state !== "running") return; const t = ac.currentTime, v = VOWEL[c.normalize("NFD")[0]], k = v ? v[0] : 1 + (code(c) % 7) * .11, f = base * k, len = v ? .085 : .038, o = ac.createOscillator(), q = ac.createOscillator(), a = ac.createGain(), b = ac.createBiquadFilter();
    o.type = "triangle"; q.type = "sine"; b.type = "bandpass"; b.frequency.value = f * 2.1; b.Q.value = 1.1; o.frequency.setValueAtTime(f, t); o.frequency.exponentialRampToValueAtTime(f * (last ? .72 : v ? 1.17 : .9), t + len); q.frequency.setValueAtTime(f * 2.01, t); q.frequency.exponentialRampToValueAtTime(f * 2.6, t + len);
    a.gain.setValueAtTime(.0001, t); a.gain.exponentialRampToValueAtTime(v ? .13 : .05, t + .012); a.gain.exponentialRampToValueAtTime(.0001, t + len); o.connect(b); q.connect(b); b.connect(a); a.connect(ac.destination); o.start(t); q.start(t); o.stop(t + len + .02); q.stop(t + len + .02);
  }
  const pitch = (s) => { let h = 7; for (const c of s || "") h = (h * 31 + c.charCodeAt(0)) % 997; return 250 + (h % 9) * 48; };

  g.AiTalk = class {
    constructor(o) { this.o = o; this.q = []; this.busy = false; this.n = 0; this.loud = false; try { this.loud = localStorage.getItem("ai:voice") === "1"; } catch (e) { /* private window */ } if (this.loud) addEventListener("pointerdown", () => this.loud && this.voice(true), { once: true }); }
    voice(on) { this.loud = on; try { localStorage.setItem("ai:voice", on ? "1" : "0"); } catch (e) { /* private window */ } if (on) { const A = g.AudioContext || g.webkitAudioContext; if (A) { ac = ac || new A(); ac.resume(); } } else if (ac) ac.suspend(); }
    play(rows) { this.q.push(...rows); if (this.q.length > 14) this.q.splice(0, this.q.length - 14); if (!this.busy) this.run(); }
    stop() { this.q = []; this.n++; }
    async run() { this.busy = true; while (this.q.length) { if (document.hidden) { await wait(800); continue; } const l = this.q.shift(); try { await this.line(l); } catch (e) { /* its card is gone */ } if (this.o.after) this.o.after(l); } this.busy = false; if (this.o.idle) this.o.idle(); }
    at(p) { const a = p.el.getBoundingClientRect(), c = p.fur.cv.getBoundingClientRect(), b = this.o.box.getBoundingClientRect(); return { x: c.left + c.width / 2 - b.left, y: c.top + c.height * .42 - b.top, l: a.left - b.left, r: a.right - b.left, t: a.top - b.top, w: b.width, head: c.top + c.height * .16 - b.top, feet: c.bottom - c.height * .02 - b.top }; }
    async line(l) {
      const run = this.n, S = this.o.find(l, "src"), L = this.o.find(l, "dst"); if (!S) return; const s = S.fur, e = L && L !== S ? L.fur : null, a = this.at(S), b = e && this.at(L);
      const dir = b ? (Math.abs(b.x - a.x) < 40 ? .35 : Math.sign(b.x - a.x)) : 0, up = b ? clamp((b.y - a.y) / 260, -1, 1) : 0; s.sleep(false); s.start(); s.turn(dir || .01, up); s.mood("happy"); if (e) { e.sleep(false); e.start(); e.turn(b.x === a.x || Math.abs(b.x - a.x) < 40 ? -.35 : -dir, -up); e.mood("listen"); }
      const others = (this.o.others ? this.o.others(l) : []).filter((p) => p !== S && p !== L); others.forEach((p) => { const c = this.at(p); p.fur.turn(clamp((a.x - c.x) / 300, -.7, .7) || .01, clamp((a.y - c.y) / 260, -1, 1)); });

      // the bubble, first in their signs
      const u = document.createElement("div"), W = Math.min(330, a.w - 8), under = this.o.under; u.className = `tk-b ${under ? "up" : "down"}`; u.style.width = W + "px"; u.setAttribute("aria-hidden", "true");
      const head = document.createElement("small"); head.textContent = l.to_name ? `${l.name} to ${l.to_name}` : l.name; u.appendChild(head); const cells = []; l.text.split(/(\s+)/).forEach((w) => { if (!w.trim()) return u.append(" "); const x = document.createElement("w"); for (const c of w) { const i = document.createElement(/[\p{L}\d]/u.test(c) ? "i" : "span"); if (i.tagName === "I") i.className = "tk-" + code(c); else i.textContent = c; x.appendChild(i); cells.push([i, c]); } cells.push([null, " "]); if (x.offsetWidth > W) x.style.whiteSpace = "normal"; u.appendChild(x); });
      this.o.box.appendChild(u); const left = clamp(a.x - W / 2 + dir * 40, 4, Math.max(4, a.w - W - 4)); u.style.left = left + "px"; u.style.setProperty("--x", clamp(a.x - left, 22, W - 22) + "px"); u.style.top = (under ? a.feet : Math.max(4, a.head - u.offsetHeight - 6)) + "px"; requestAnimationFrame(() => u.classList.add("on"));
      await wait(calm ? 150 : 420);
      const ms = clamp(4600 / Math.max(1, cells.length), 19, 46), voice = pitch(l.src || l.name); let k = 0; s.talking = true;
      while (k < cells.length && run === this.n) {
        const c = cells[k][1].toLowerCase(); if (!calm) { s.mouth(mouthOf(c)); if (this.loud && k % 2 === 0 && c !== " ") chirp(c, voice, !cells[k + 1] || cells[k + 1][1] === " "); if (e && c === " ") { if (k % 3 === 0) this.fly(a, b, cells[Math.max(0, k - 1)][1]); if (Math.random() < .12) e.act("nod"); } }
        const from = Math.max(0, k - 9); for (const [i, t] of calm ? cells : cells.slice(from, from + 1)) if (i && i.tagName === "I" && i.className) { i.className = ""; i.style.cssText = "all:unset"; i.textContent = t; }      // the words follow the voice by nine signs
        k++; if (!calm) await wait(/[.,:;!?]/.test(c) ? ms * 5 : ms);
      }
      s.mouth({}); s.talking = false; for (const [i, t] of cells) if (i && i.className) { i.className = ""; i.style.cssText = "all:unset"; i.textContent = t; } if (e && run === this.n) e.act("nod");
      if (run === this.n) await wait(clamp(l.text.length * 26, 900, 3600)); u.classList.remove("on"); [s, e, ...others.map((p) => p.fur)].forEach((f) => { if (f) { f.turn(0); f.mood("calm"); } }); setTimeout(() => u.remove(), 250); await wait(this.q.length ? 180 : 60);
    }
    fly(a, b, c) {                                              // a sign goes from the mouth to the ear
      const i = document.createElement("div"); i.className = "tk-f tk-" + code(c); i.style.left = a.x - 10 + "px"; i.style.top = a.y - 10 + "px"; this.o.box.appendChild(i); const x = b.x - a.x, y = b.y - a.y, h = -Math.min(56, 24 + Math.abs(x) * .1), w = (Math.random() - .5) * 30;
      i.animate([0, .25, .5, .75, 1].map((k) => ({ transform: `translate(${x * k}px,${y * k + (h + w) * 4 * k * (1 - k)}px) rotate(${k * 200}deg) scale(${.7 + Math.sin(k * 3.14) * .6})`, opacity: k === 0 || k === 1 ? 0 : 1 })), { duration: 900, easing: "ease-in-out" }).onfinish = () => i.remove();
    }
  };
})(window);
