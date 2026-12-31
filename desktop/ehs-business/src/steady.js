// Is the box there or not? One slow answer is no answer to that. A busy box may need seconds, and a page that just came from it says more
// than a question that got lost. So a line that works is given up only when it is sure, and one that comes and goes must first prove itself.
'use strict';

class Steady {
  /** now(): the time. nets(): what networks this computer is on (it changes when somebody leaves). */
  constructor({ now = Date.now, nets = () => '' } = {}) { Object.assign(this, { now, nets }); this.link = ''; this.good = 0; this.fails = 0; this.wins = 0; this.wish = ''; this.moves = []; this.place = nets(); }

  /** Anything at all came from the box on the line in use. */
  proof() { if (this.link && this.link !== 'off') { this.good = this.now(); this.fails = 0; } }

  /** seen: near, away or off, as just found out. hard: it was refused or there is no way there, not only silence. → the line to use */
  next(seen, hard = false) {
    const t = this.now(), net = this.nets(), left = net !== this.place;
    if (!this.link) return this.take(seen, t, net);
    if (seen === this.link) { this.fails = 0; this.wish = ''; this.wins = 0; if (seen !== 'off') this.good = t; if (!left || seen !== 'off') this.place = net; return this.link; }
    if (this.link === 'off' || (this.link === 'away' && seen === 'near')) {          // something better came up
      if (this.wish !== seen) { this.wish = seen; this.wins = 0; } this.wins++; const last = this.moves.at(-1) || 0, often = this.moves.filter((m) => t - m < 300000).length;
      const need = this.link === 'away' ? 3 : often >= 4 ? 4 : t - last < 20000 ? 2 : 1; return this.wins >= need ? this.take(seen, t, net) : this.link;
    }
    this.wish = ''; this.wins = 0;                                                    // the line in use did not answer
    if (!left && t - this.good < 12000 && this.fails === 0 && !hard) { this.fails = 1; this.since = t; return this.link; }
    if (!this.fails) this.since = t; this.fails++;
    const sure = left ? this.fails >= 2 : hard ? this.fails >= 3 : this.fails >= 4 && t - this.since >= 20000 && t - this.good >= 20000;
    return sure ? this.take(seen, t, net) : this.link;
  }
  take(link, t, net) { if (this.link) this.moves = [...this.moves.slice(-9), t]; this.link = link; this.fails = this.wins = 0; this.wish = ''; this.good = t; this.place = net; return link; }
  /** Not sure yet: ask again soon. */
  get unsure() { return this.fails > 0 || this.wins > 0; }
}

/** Was it refused, or is there no way there? (Silence alone can be a busy box.) */
const isHard = (e) => { for (let x = e, i = 0; x && i < 4; x = x.cause, i++) if (['ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH', 'EHOSTDOWN', 'ENETDOWN', 'EADDRNOTAVAIL', 'ENOTFOUND'].includes(x.code)) return true; return false; };
/** The networks this computer is on, as one word. */
const nets = (os = require('os')) => Object.entries(os.networkInterfaces()).flatMap(([n, l]) => (/^(docker|veth|br-|virbr|vEthernet|lo)/i.test(n) ? [] : (l || []).filter((a) => !a.internal && (a.family === 'IPv4' || a.family === 4)).map((a) => a.address.split('.').slice(0, 3).join('.')))).sort().join();

module.exports = { Steady, isHard, nets };
