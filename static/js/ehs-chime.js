/* The file server chat's sound, on every page of the box.
 *
 *   EHSchime.play("message")  a new message (another chat, or you are not looking): two bright notes
 *   EHSchime.play("soft")     a new message in the chat you are reading: one soft note
 *   EHSchime.play("test")     plays even when the sound is off (the bell button)
 *   EHSchime.fresh(key)       true once per message ("<chat>|<time>"), across every tab of this browser
 *   EHSchime.on() / set(bool) sound on or off on this browser (the bell in Chat)
 *
 * Browsers only make sound after you click or type on the page once; the first click anywhere unlocks it.
 */
(function () {
  "use strict";
  if (window.EHSchime) return;
  const KEY = "ehs.chat.sound", LAST = "ehs.chat.chimed";
  let ctx = null;

  function on() { try { return localStorage.getItem(KEY) !== "off"; } catch (e) { return true; } }
  function set(v) { try { localStorage.setItem(KEY, v ? "on" : "off"); } catch (e) { /* private mode */ } }
  function audio() {
    if (!ctx) {
      const A = window.AudioContext || window.webkitAudioContext;
      if (!A) return null;
      try { ctx = new A(); } catch (e) { return null; }
    }
    return ctx;
  }
  function unlock() { const c = audio(); if (c && c.state === "suspended") c.resume().catch(() => {}); }
  ["pointerdown", "keydown", "touchstart"].forEach((ev) => document.addEventListener(ev, unlock, {capture: true, passive: true}));

  function note(c, freq, at, len, vol) {
    const o = c.createOscillator(), g = c.createGain();
    o.type = "sine";
    o.frequency.setValueAtTime(freq, at);
    g.gain.setValueAtTime(0.0001, at);
    g.gain.exponentialRampToValueAtTime(vol, at + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, at + len);
    o.connect(g);
    g.connect(c.destination);
    o.start(at);
    o.stop(at + len + 0.03);
  }

  function play(kind) {
    if (!on() && kind !== "test") return false;
    const c = audio();
    if (!c) return false;
    if (c.state !== "running") { c.resume().catch(() => {}); if (c.state !== "running") return false; }
    const t = c.currentTime + 0.01;
    if (kind === "soft") {
      note(c, 1046.5, t, 0.13, 0.09);                  // C6
    } else {
      note(c, 880, t, 0.18, 0.2);                       // A5 …
      note(c, 1318.5, t + 0.12, 0.3, 0.18);             // … E6
    }
    if (navigator.vibrate && kind === "message" && document.hidden === false && matchMedia("(pointer: coarse)").matches) {
      try { navigator.vibrate([90, 60, 90]); } catch (e) { /* not allowed */ }
    }
    return true;
  }

  function fresh(key) {                               // key: "<chat id>|<message time>"
    if (!key) return true;
    try {
      const done = JSON.parse(localStorage.getItem(LAST) || "[]");
      if (done.indexOf(key) >= 0) return false;
      done.push(key);
      localStorage.setItem(LAST, JSON.stringify(done.slice(-80)));
    } catch (e) { /* private mode: every tab may chime */ }
    return true;
  }

  window.EHSchime = {play, on, set, fresh, unlock};
})();
