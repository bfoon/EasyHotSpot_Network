'use strict';
/* The ears of this device. The microphone is cut where somebody breathes, each piece goes to the box, and the box writes the words down. Nothing is recorded: a
   piece lives here only until the box has understood it. While the box is away the pieces wait on this device and go by themselves when it is back.
   Where the box has no ears yet, the browser itself can write (Chrome, Edge, Safari): then the sound goes to the maker of the browser. */
const CUT = (() => {
  /** Cuts a stream of pieces (0.24 s, 16 kHz) where nobody speaks. put(pcm) → null or {pcm, loud, secs, ago}; level: 0 to 1; talking */
  return () => {
    let floor = 120, buf = [], calm = 0, loudest = 0; const c = { level: 0, talking: false };
    const loud = (p) => { let s = 0; for (let k = 0; k < p.length; k += 2) s += p[k] * p[k]; return Math.sqrt(s / (p.length / 2)); };
    const out = (rest) => { const n = buf.reduce((a, b) => a + b.p.length, 0), pcm = new Int16Array(n); let at = 0; for (const b of buf) { pcm.set(b.p, at); at += b.p.length; } const r = { pcm, loud: Math.round(loudest), secs: n / 16000, ago: n / 16000 }; buf = rest || []; calm = 0; loudest = rest && rest.length ? Math.max(...rest.map((x) => x.l)) : 0; c.talking = !!(rest && rest.length); r.ago += buf.reduce((a, b) => a + b.p.length, 0) / 16000; return r; };
    c.put = (p) => {
      const l = loud(p); floor += l < floor ? (l - floor) * .35 : (l - floor) * (c.talking ? .002 : .03); floor = Math.max(18, Math.min(floor, 1400)); const on = l > Math.max(70, floor * 2.4); c.level = Math.min(1, Math.sqrt(l / 7000));
      buf.push({ p, l }); if (!c.talking) { if (on) { c.talking = true; calm = 0; loudest = l; } else if (buf.length > 2) buf.shift(); return null; }
      calm = on ? 0 : calm + 1; loudest = Math.max(loudest, l); const n = buf.length;
      if (calm >= 5 || (calm >= 2 && n >= 17)) return out();                 // 1.2 s of quiet, or a short breath after 4 s
      if (n >= 42) { let at = n - 1; for (let i = 24; i < n - 1; i++) if (buf[i].l < buf[at].l) at = i; const rest = buf.slice(at + 1); buf = buf.slice(0, at + 1); return out(rest); }          // 10 s without a breath: at the quietest place
      return null;
    };
    c.end = () => (c.talking && buf.length > 2 ? out() : null); return c;
  };
})();

const HEAR = (() => {
  const H = { on: false, how: '', level: 0, wait: 0, behind: 0, half: '', bad: '', tell: () => {} }, SR = typeof window !== 'undefined' && (window.SpeechRecognition || window.webkitSpeechRecognition);
  let stop = [], dev = '', n = 0, M = null, opt = {}, queue = [], busy = false, skew = 0, lock = null;
  const rid = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (x) => x.toString(36).padStart(2, '0')).join('').slice(0, 14);
  H.browser = !!SR && typeof EHS !== 'undefined' && !EHS.native && !/Electron|EHS-Business/.test(navigator.userAgent); H.clock = (now) => { skew = new Date(now) - Date.now(); }; H.at = () => (M && M.began ? Math.max(0, (Date.now() + skew - new Date(M.began)) / 1000) : 0); H.skew = () => skew;
  H.meeting = (m) => { M = m; if (H.on && m.state !== 'live') H.stop(); if (H.on && quiet() && H.how === 'browser') hush(true); else hush(false); };
  const quiet = () => M && M.hush && (H.how === 'browser' || opt.outside);          // off the record: what would leave the house is not even sent
  let rec = null, held = false; const hush = (v) => { if (!rec || held === v) return; held = v; if (v) rec.abort(); else try { rec.start(); } catch { /* it runs */ } };

  // ---------------------------------------------------------------- pieces that wait: also after the page was closed
  const id = (q) => `${q.dev}.${q.n}`, sid = rid(), leave = (f) => { const was = queue; queue = queue.filter(f); const gone = was.filter((q) => !queue.includes(q)); gone.forEach((q) => keep('ear:' + id(q))); if (gone.length) H.wait = queue.length; return gone.length; };
  H.open = async () => { const L = navigator.locks; if (L) L.request('ear:' + sid, () => new Promise(() => {})).catch(() => {}); const here = new Set(L ? ((await L.query().catch(() => ({}))).held || []).map((x) => x.name) : []); for (const k of await keptKeys('ear:')) { const q = await kept(k); if (q && !here.has('ear:' + q.sid)) { q.sent = 0; queue.push(q); } } queue.sort((a, b) => (a.dev < b.dev ? -1 : a.dev > b.dev ? 1 : a.n - b.n)); H.wait = queue.length; if (queue.length) send(); };
  H.got = (ear, mid) => { if (!ear) return; H.bad = ear.bad || ''; if (ear.n === undefined) return; for (const q of queue) if (q.sent && Date.now() - q.sent > 180000) q.sent = 0; if (leave((q) => q.mid !== mid || q.dev !== dev || q.n > ear.n)) H.tell(); if (queue.some((q) => !q.sent)) send(); };
  H.dev = () => dev;
  async function send() {
    if (busy) return; busy = true;
    try {
      for (let q; (q = queue.find((x) => !x.sent));) {
        const p = `/api/v1/pocket/meet/m/${q.mid}/hear?dev=${q.dev}&n=${q.n}&at=${q.at.toFixed(2)}&loud=${q.loud}&mine=${q.mine ? 1 : 0}&fmt=small`; let s = 0, b = {};
        try { if (EHS.native) { const r = await EHS.ask('http', { method: 'PUT', path: p, raw: await b64(new Blob([q.b])) }); s = r.status; b = r.body; } else { const r = await fetch(p, { method: 'PUT', credentials: 'same-origin', headers: { 'X-CSRFToken': EHS.csrf, 'Content-Type': 'application/octet-stream' }, body: q.b }); s = r.status; b = await r.json().catch(() => ({})); } } catch { s = 0; }
        if (s === 200) { q.sent = Date.now(); H.behind = b.behind || 0; if (q.dev !== dev) leave((x) => x !== q); } else if (s === 400 || s === 403 || s === 404) leave((x) => x !== q); else { H.bad = s === 503 ? 'The ears of the box are waking up. What you say waits here.' : s ? '' : 'Your box does not answer. What you say waits on this device.'; H.tell(); await wait(4000); if (!queue.length) break; continue; }
        H.tell();
      }
    } finally { busy = false; }
  }
  function piece(c) { if (!c || !M || M.state !== 'live' || quiet()) return; const at = Math.max(0, H.at() - c.ago); const q = { sid, mid: M.id, dev, n: ++n, at, loud: c.loud, mine: !!opt.mine, b: VOICE.pack(c.pcm) }; queue.push(q); keep('ear:' + id(q), q); H.wait = queue.length; H.tell(); send(); }

  // ---------------------------------------------------------------- begin and end
  /** o: {how: 'box'|'browser', mine: only my own voice, calls: also what the computer plays, outside} */
  H.start = async (m, o = {}) => {
    if (H.on) return; M = m; opt = o; dev = rid(); n = 0; H.half = ''; H.bad = '';
    if (EHS.native) { await EHS.ask('allow', {}); }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error(location.protocol === 'http:' ? 'The browser gives the microphone only to a safe address. Open this page with https:// in front.' : 'This browser does not give the microphone.');
    H.how = o.how || 'box'; if (H.how === 'browser') return words(m, o);
    const mic = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: !!o.calls, noiseSuppression: !!o.mine, autoGainControl: true } }).catch((e) => { throw new Error(e.name === 'NotAllowedError' ? 'The microphone is not allowed for this page. Press the sign beside the address, and allow it.' : e.name === 'NotFoundError' ? 'This device has no microphone.' : 'The microphone did not open: ' + e.message); });
    const tracks = [...mic.getTracks()], from = [mic]; stop.push(() => tracks.forEach((t) => t.stop()));
    if (o.calls) { try { const d = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true }); tracks.push(...d.getTracks()); if (d.getAudioTracks().length) from.push(new MediaStream(d.getAudioTracks())); else toast('That window gives no sound. Choose a tab, and tick the sound below it.'); } catch { toast('Only the microphone listens now.'); } }
    let c; try { c = new AudioContext({ sampleRate: 16000 }); c.createMediaStreamSource(mic).disconnect(); } catch { c = new AudioContext(); }
    await c.resume(); await c.audioWorklet.addModule(EHS.mic || 'mic.js'); const node = new AudioWorkletNode(c, 'mic', { channelCount: 1, channelCountMode: 'explicit', channelInterpretation: 'speakers' }), z = c.createGain(), cut = CUT(); z.gain.value = 0;
    from.forEach((s) => c.createMediaStreamSource(s).connect(node)); node.connect(z); z.connect(c.destination);
    node.port.onmessage = (e) => { const r = cut.put(e.data); H.level = cut.level; H.talking = cut.talking; if (r) piece(r); };
    mic.getAudioTracks()[0].onended = () => { H.stop(); toast('The microphone was taken away.'); };
    stop.push(() => { piece(cut.end()); node.port.onmessage = null; c.close(); }); await begun();
  };
  async function begun() { H.on = true; const wake = async () => { try { if (navigator.wakeLock && document.visibilityState === 'visible') lock = await navigator.wakeLock.request('screen'); } catch { /* it sleeps when it wants */ } }; if (EHS.native) EHS.ask('hear', { on: true }).catch(() => {}); else { wake(); document.addEventListener('visibilitychange', wake); } stop.push(() => { if (EHS.native) EHS.ask('hear', { on: false }).catch(() => {}); else document.removeEventListener('visibilitychange', wake); if (lock) lock.release().catch(() => {}); lock = null; }); H.tell(); }
  /** The browser writes the words itself */
  async function words(m, o) {
    let on = true, t0 = 0, fails = 0; rec = new SR(); rec.lang = { en: 'en-GB', fr: 'fr-FR', ar: 'ar', pt: 'pt-PT', es: 'es-ES', sw: 'sw', de: 'de-DE' }[m.lang] || navigator.language || 'en-GB'; rec.continuous = true; rec.interimResults = true;
    rec.onresult = (e) => { let half = ''; for (let i = e.resultIndex; i < e.results.length; i++) { const r = e.results[i], t = r[0].transcript.trim(); if (!r.isFinal) { if (!t0) t0 = H.at(); half += t + ' '; continue; } if (t) { const at = t0 || H.at(); say(t, at, Math.max(.5, H.at() - at), o.mine); } t0 = 0; } H.half = half.trim(); H.level = half ? .5 : .08; fails = 0; H.tell(); };
    rec.onerror = (e) => { if (e.error === 'not-allowed' || e.error === 'service-not-allowed') { on = false; H.stop(); toast('The microphone is not allowed for this page.'); } else if (e.error === 'network' && ++fails > 3) { on = false; H.stop(); toast('The browser cannot reach its own service for speech.'); } };
    rec.onend = () => { if (on && !held) setTimeout(() => { if (on && !held) try { rec.start(); } catch { /* it runs */ } }, 250); }; rec.start(); stop.push(() => { on = false; const r = rec; rec = null; held = false; r.onend = null; r.stop(); }); await begun();
  }
  const say = (text, at, dur, mine) => { const d = { text, at, dur, mine: !!mine, heard: true, dev, n: ++n }; const go = (k) => EHS.P(`meet/m/${M.id}/say`, d).then((r) => H.came && H.came(r)).catch((e) => { if (e.off && k < 40) setTimeout(() => go(k + 1), 5000); }); go(0); };
  H.stop = () => { if (!H.on) return; H.on = false; stop.splice(0).reverse().forEach((f) => { try { f(); } catch { /* it was over */ } }); H.level = 0; H.half = ''; H.talking = false; H.tell(); };
  return H;
})();
if (typeof module !== 'undefined') module.exports = { CUT };
