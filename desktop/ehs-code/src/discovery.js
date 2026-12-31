// Finding EasyHotSpot boxes — like WinBox's "Neighbors".
//
//  1. Listen:    boxes announce themselves every 30 s on UDP 5680 ({"ehs":"here", …}).
//  2. Ask:       broadcast {"ehs":"who"} on every network this computer is on; boxes answer at once.
//  3. Sweep:     boxes behind a router (no broadcast reaches them): GET /api/v1/desktop/hello on every address of a
//                range, a few at a time (e.g. 10.10.10.0/29, the link to the box behind TapTap K).
'use strict';
const dgram = require('dgram');
const os = require('os');
const http = require('http');
const { EventEmitter } = require('events');

const PORT = 5680;

function ipToInt(ip) {
  return ip.split('.').reduce((a, o) => ((a << 8) >>> 0) + (parseInt(o, 10) & 255), 0) >>> 0;
}
function intToIp(n) {
  return [24, 16, 8, 0].map((s) => (n >>> s) & 255).join('.');
}

/** "10.10.10.0/29" or "192.168.88.10-192.168.88.50" or "10.10.10.2" → list of host addresses (max 1024). */
function expandRange(text, max = 1024) {
  const t = String(text || '').trim();
  let lo, hi;
  let m = t.match(/^(\d+\.\d+\.\d+\.\d+)\/(\d{1,2})$/);
  if (m) {
    const bits = parseInt(m[2], 10);
    if (bits < 16 || bits > 32) throw new Error('Use a network of /16 to /32');
    const mask = bits === 0 ? 0 : (0xffffffff << (32 - bits)) >>> 0;
    const net = (ipToInt(m[1]) & mask) >>> 0;
    const size = 2 ** (32 - bits);
    if (bits >= 31) { lo = net; hi = net + size - 1; } else { lo = net + 1; hi = net + size - 2; }
  } else if ((m = t.match(/^(\d+\.\d+\.\d+\.\d+)\s*-\s*(\d+\.\d+\.\d+\.\d+)$/))) {
    lo = ipToInt(m[1]); hi = ipToInt(m[2]);
  } else if (/^\d+\.\d+\.\d+\.\d+$/.test(t)) {
    lo = hi = ipToInt(t);
  } else {
    throw new Error('Type a network (10.10.10.0/29), a range (192.168.1.2-192.168.1.40) or one address');
  }
  if (hi < lo) [lo, hi] = [hi, lo];
  const out = [];
  for (let n = lo; n <= hi && out.length < max; n++) out.push(intToIp(n));
  return out;
}

/** This computer's IPv4 networks: [{iface, ip, netmask, broadcast, cidr}] (no loopback). */
function localNetworks() {
  const out = [];
  for (const [iface, addrs] of Object.entries(os.networkInterfaces())) {
    for (const a of addrs || []) {
      if (a.family !== 'IPv4' && a.family !== 4) continue;
      if (a.internal) continue;
      const ip = ipToInt(a.address), mask = ipToInt(a.netmask);
      const bits = a.netmask.split('.').reduce((c, o) => c + (parseInt(o, 10).toString(2).match(/1/g) || []).length, 0);
      out.push({ iface, ip: a.address, netmask: a.netmask, broadcast: intToIp((ip | (~mask >>> 0)) >>> 0),
                 cidr: `${intToIp((ip & mask) >>> 0)}/${bits}` });
    }
  }
  return out;
}

/** A box's answer (UDP or hello) → a clean record, or null when it isn't one. */
function parseIdentity(obj, from) {
  if (!obj || typeof obj !== 'object' || obj.app !== 'easyhotspot') return null;
  const s = (v, n = 120) => String(v == null ? '' : v).slice(0, n);
  const addrs = Array.isArray(obj.addrs) ? obj.addrs.slice(0, 16).map((a) => ({
    iface: s(a.iface, 32), ip: s(a.ip, 15), net: s(a.net, 18), mac: s(a.mac, 17) })) : [];
  const key = s(obj.aid, 40) || (addrs[0] && addrs[0].mac) || from;
  return {
    key, aid: s(obj.aid, 40), name: s(obj.name), hostname: s(obj.hostname, 63), version: s(obj.version, 40),
    uptime: Number.isFinite(+obj.uptime) ? +obj.uptime : null, fp: /^[0-9a-f]{64}$/.test(obj.fp || '') ? obj.fp : '',
    https: !!obj.https, from, addrs, mac: (addrs.find((a) => a.ip === from) || addrs[0] || {}).mac || '',
    fresh: obj.new === true, seen: Date.now(),
  };
}

class Discovery extends EventEmitter {
  constructor() {
    super();
    this.boxes = new Map();
    this.sock = null;
  }

  start() {
    if (this.sock) return;
    const sock = dgram.createSocket({ type: 'udp4', reuseAddr: true });
    sock.on('message', (msg, rinfo) => {
      let obj;
      try { obj = JSON.parse(msg.toString('utf8').slice(0, 4096)); } catch { return; }
      if (obj && obj.ehs === 'here') this._found(parseIdentity(obj, rinfo.address));
    });
    sock.on('error', (e) => this.emit('error', e));
    sock.bind(PORT, () => { try { sock.setBroadcast(true); } catch { /* */ } this.ask(); });
    this.sock = sock;
    const place = () => localNetworks().map((n) => n.cidr).sort().join(); this.place = place();
    this.timer = setInterval(() => { this.ask(); const p = place(); if (p !== this.place) { this.place = p; if (p) this.near(); } }, 15000);     // on another network now: is a box here too?
  }

  stop() {
    clearInterval(this.timer);
    if (this.sock) { try { this.sock.close(); } catch { /* */ } this.sock = null; }
  }

  /** Broadcast "who is there?" on every network of this computer (and the global broadcast). */
  ask() {
    if (!this.sock) return;
    const q = Buffer.from(JSON.stringify({ ehs: 'who' }));
    const targets = new Set(['255.255.255.255', ...localNetworks().map((n) => n.broadcast)]);
    for (const t of targets) this.sock.send(q, PORT, t, () => {});
  }

  _found(rec) {
    if (!rec) return;
    const old = this.boxes.get(rec.key);
    this.boxes.set(rec.key, { ...(old || {}), ...rec });
    this.emit('box', this.boxes.get(rec.key));
  }

  list() {
    return [...this.boxes.values()].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
  }

  /** Nobody answered the call (some networks and firewalls drop it): knock at each address of the networks this computer is on. */
  async near() {
    for (const n of localNetworks()) if (+n.cidr.split('/')[1] >= 23) await this.sweep(n.cidr, { concurrency: 48, timeout: 900 }).catch(() => {});
  }

  /** Sweep a range over HTTP (boxes behind a router). onProgress(done, total). */
  async sweep(range, { concurrency = 24, timeout = 1500, onProgress } = {}) {
    const ips = expandRange(range);
    let i = 0, done = 0;
    const found = [];
    const worker = async () => {
      while (i < ips.length) {
        const ip = ips[i++];
        const rec = await hello(ip, timeout).catch(() => null);
        if (rec) { this._found(rec); found.push(rec); }
        done++;
        if (onProgress) onProgress(done, ips.length);
      }
    };
    await Promise.all(Array.from({ length: Math.min(concurrency, ips.length) }, worker));
    return found;
  }
}

/** GET http://ip/api/v1/desktop/hello → identity (plain HTTP: it carries nothing secret, and gives the TLS pin). */
function hello(ip, timeout = 2500) {
  return new Promise((resolve, reject) => {
    const req = http.get({ host: ip, port: 80, path: '/api/v1/desktop/hello', timeout,
                           headers: { 'User-Agent': 'EHS-Connect' } }, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (c) => { body += c; if (body.length > 8192) req.destroy(); });
      res.on('end', () => {
        try { const rec = parseIdentity(JSON.parse(body), ip); rec ? resolve(rec) : reject(new Error('not a box')); }
        catch (e) { reject(e); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}

module.exports = { Discovery, expandRange, localNetworks, parseIdentity, hello, ipToInt, intToIp, PORT };
