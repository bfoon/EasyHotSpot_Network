// Saved boxes (address book), groups, pinned certificates and remembered passwords.
// Passwords are encrypted with the operating system's own key store (Electron safeStorage: Windows DPAPI,
// the Linux keyring) — never written in clear. Without a key store, "remember" is switched off.
'use strict';
const fs = require('fs');
const path = require('path');

class Store {
  constructor(dir, crypt) {
    this.file = path.join(dir, 'ehs-connect.json');
    this.crypt = crypt;           // {available(), encrypt(str)→base64, decrypt(base64)→str}
    this.data = { boxes: {}, pins: {}, recent: [], settings: { ranges: [], theme: 'auto' } };
    try { this.data = { ...this.data, ...JSON.parse(fs.readFileSync(this.file, 'utf8')) }; } catch { /* first run */ }
  }

  save() {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    const tmp = this.file + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify(this.data, null, 1), { mode: 0o600 });
    fs.renameSync(tmp, this.file);
  }

  boxes() { return Object.values(this.data.boxes).sort((a, b) => (a.group || '').localeCompare(b.group || '') || (a.name || '').localeCompare(b.name || '')); }

  key(rec) { return rec.aid || rec.host; }

  upsert(rec) {
    const k = this.key(rec);
    const old = this.data.boxes[k] || {};
    const merged = { ...old, ...rec, key: k };
    if (rec.password !== undefined) {
      delete merged.password;
      if (rec.password && this.crypt.available()) merged.secret = this.crypt.encrypt(rec.password);
      else if (!rec.password) delete merged.secret;
    }
    this.data.boxes[k] = merged;
    this.save();
    return this.publicBox(merged);
  }

  remove(k) { delete this.data.boxes[k]; this.save(); }

  password(k) {
    const b = this.data.boxes[k];
    if (!b || !b.secret || !this.crypt.available()) return '';
    try { return this.crypt.decrypt(b.secret); } catch { return ''; }
  }

  publicBox(b) { const { secret, ...rest } = b; return { ...rest, remembered: !!secret }; }

  // pins: host-or-aid → sha256 hex of the box's certificate
  pin(k) { return this.data.pins[k] || ''; }
  setPin(k, fp) { if (fp) { this.data.pins[k] = fp; this.save(); } }
  forgetPin(k) { delete this.data.pins[k]; this.save(); }

  settings() { return this.data.settings; }
  setSettings(s) { this.data.settings = { ...this.data.settings, ...s }; this.save(); }
}

module.exports = { Store };
