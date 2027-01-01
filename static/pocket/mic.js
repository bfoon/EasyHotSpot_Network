/* Runs beside the page, in the sound thread: gives the microphone in pieces of 0.24 s at 16 kHz. */
class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.b = new Int16Array(3840); this.n = 0; this.at = 0; this.k = sampleRate / 16000; }
  process(inp) {
    const x = inp[0][0]; if (!x) return true;
    for (; this.at < x.length; this.at += this.k) { const v = x[Math.floor(this.at)]; this.b[this.n++] = Math.max(-1, Math.min(1, v)) * 32767; if (this.n === this.b.length) { const c = this.b.slice(); this.port.postMessage(c, [c.buffer]); this.n = 0; } }
    this.at -= x.length; return true;
  }
}
registerProcessor('mic', Mic);
