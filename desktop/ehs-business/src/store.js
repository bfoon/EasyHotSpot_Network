// What the app remembers: the boxes it knows, which of them are open, and the certificate of each.
// No password is kept: a box stays open through its own sign-in (a cookie in that box's own store), until you sign out.
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

class Store {
  constructor(dir) {
    this.file = path.join(dir, 'ehs-connect.json');
    this.data = { boxes: {}, pins: {}, settings: {} };
    try { this.data = { ...this.data, ...JSON.parse(fs.readFileSync(this.file, 'utf8')) }; } catch { /* the first start, or a broken file */ }
    let old = false;
    for (const [id, b] of Object.entries(this.data.boxes)) {      // version 1 kept them by their number, some with a password
      if (!b.id) { b.id = id; old = true; }
      for (const k of ['secret', 'key', 'group', 'username']) if (k in b) { delete b[k]; old = true; }
    }
    if (old) this.save();
  }

  save() {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    const tmp = this.file + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify(this.data, null, 1), { mode: 0o600 });
    fs.renameSync(tmp, this.file);
  }

  boxes() { return Object.values(this.data.boxes).sort((a, b) => (a.order || 0) - (b.order || 0) || (a.name || '').localeCompare(b.name || '')); }
  box(id) { return this.data.boxes[id] || null; }
  open() { return this.boxes().filter((b) => b.open); }

  /** The box with this number, or else at this address (a box without a number yet, or one that got its number later). */
  find({ aid = '', host = '' }) {
    const all = this.boxes();
    return (aid && all.find((b) => b.aid === aid)) || all.find((b) => b.host === host && (!aid || !b.aid)) || null;
  }

  put(rec) {
    const old = (rec.id && this.box(rec.id)) || this.find(rec) || {};
    const b = { ...old, ...rec, id: old.id || rec.id || crypto.randomUUID() };
    if (b.open && !old.open) b.order = Math.max(0, ...this.open().map((x) => x.order || 0)) + 1;
    this.data.boxes[b.id] = b;
    this.save();
    return b;
  }

  remove(id) {
    const b = this.box(id);
    if (!b) return;
    delete this.data.boxes[id];
    delete this.data.pins[b.host];
    if (b.aid) delete this.data.pins[b.aid];
    this.save();
  }

  // number or address of a box → sha256 of its certificate
  pin(...keys) { for (const k of keys) if (k && this.data.pins[k]) return this.data.pins[k]; return ''; }
  setPin(fp, ...keys) { if (fp) { for (const k of keys) if (k) this.data.pins[k] = fp; this.save(); } }
  forgetPin(...keys) { for (const k of keys) delete this.data.pins[k]; this.save(); }

  settings() { return this.data.settings; }
  setSettings(s) { this.data.settings = { ...this.data.settings, ...s }; this.save(); return this.data.settings; }
}

module.exports = { Store };
