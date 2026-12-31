/* EasyOffice formula engine (window.OXF): Excel-style formulas for Sheets.

   OXF.parse("=SUM(A1:B3)*2") → tree;  OXF.Book(content).recalc() fills every formula's result into cell.r
   Errors: #DIV/0! #VALUE! #REF! #NAME? #N/A #NUM! #CIRC!.  About 120 functions, each with help (OXF.FN[name].h). */
(function () {
  "use strict";
  const OXF = (window.OXF = {});

  // ─────────────── values ───────────────
  class XErr { constructor(c) { this.code = c; } toString() { return this.code; } }
  const ERR = {}; ["#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#N/A", "#NUM!", "#CIRC!", "#NULL!"].forEach((c) => (ERR[c] = new XErr(c)));
  const E = { div0: ERR["#DIV/0!"], value: ERR["#VALUE!"], ref: ERR["#REF!"], name: ERR["#NAME?"], na: ERR["#N/A"], num: ERR["#NUM!"], circ: ERR["#CIRC!"] };
  OXF.XErr = XErr; OXF.E = E; OXF.isErr = (v) => v instanceof XErr;
  const isErr = OXF.isErr;
  class Throw { constructor(e) { this.e = e; } }
  const fail = (e) => { throw new Throw(e); };

  // ─────────────── references ───────────────
  OXF.colName = (i) => { let s = ""; i += 1; while (i) { const r = (i - 1) % 26; s = String.fromCharCode(65 + r) + s; i = Math.floor((i - 1) / 26); } return s; };
  OXF.colIndex = (n) => { let x = 0; for (const ch of n.toUpperCase()) x = x * 26 + ch.charCodeAt(0) - 64; return x - 1; };
  OXF.ref = (c, r) => OXF.colName(c) + (r + 1);
  OXF.split = (ref) => { const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(ref); return m ? [OXF.colIndex(m[1]), +m[2] - 1] : null; };
  OXF.range = (spec) => {
    const m = /^\$?([A-Za-z]{1,3})\$?(\d+)(?::\$?([A-Za-z]{1,3})\$?(\d+))?$/.exec(String(spec || "").trim());
    if (!m) return null;
    const c1 = OXF.colIndex(m[1]), r1 = +m[2] - 1, c2 = m[3] ? OXF.colIndex(m[3]) : c1, r2 = m[4] ? +m[4] - 1 : r1;
    return { c1: Math.min(c1, c2), r1: Math.min(r1, r2), c2: Math.max(c1, c2), r2: Math.max(r1, r2) };
  };
  OXF.rangeName = (g) => OXF.ref(g.c1, g.r1) + (g.c1 === g.c2 && g.r1 === g.r2 ? "" : ":" + OXF.ref(g.c2, g.r2));

  // ─────────────── tokens ───────────────
  const T = [
    ["ws", /\s+/y],
    ["str", /"((?:[^"]|"")*)"/y],
    ["err", /#(?:DIV\/0!|VALUE!|REF!|NAME\?|N\/A|NUM!|CIRC!|NULL!)/y],
    ["sref", /(?:'((?:[^']|'')+)'|([A-Za-z_][\w.]*))!(\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+)/y],
    ["cols", /(\$?[A-Za-z]{1,3}):(\$?[A-Za-z]{1,3})(?![\w(])/y],
    ["rows", /(\$?\d+):(\$?\d+)(?![\w.])/y],
    ["ref", /(\$?)([A-Za-z]{1,3})(\$?)(\d+)(?![\w(])/y],
    ["num", /(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/y],
    ["func", /([A-Za-z_][\w.]*)\s*\(/y],
    ["bool", /(TRUE|FALSE)(?![\w(])/iy],
    ["name", /[A-Za-z_][\w.]*/y],
    ["op", /<>|<=|>=|[-+*/^&=<>%:]/y],
    ["lp", /\(/y], ["rp", /\)/y], ["sep", /[,;]/y],
  ];
  function tokenize(src) {
    const out = []; let i = 0;
    while (i < src.length) {
      let hit = null;
      for (const [type, re] of T) { re.lastIndex = i; const m = re.exec(src); if (m) { hit = { type, m, at: i, end: re.lastIndex, text: m[0] }; break; } }
      if (!hit) throw new Error("Unexpected “" + src[i] + "”");
      if (hit.type !== "ws") out.push(hit);
      i = hit.end;
    }
    return out;
  }
  OXF.tokenize = tokenize;

  function refNode(text, sheet) {
    let m = /^(\$?)([A-Za-z]{1,3})(\$?)(\d+)(?::(\$?)([A-Za-z]{1,3})(\$?)(\d+))?$/.exec(text);
    if (m) {
      const c1 = OXF.colIndex(m[2]), r1 = +m[4] - 1;
      if (!m[6]) return { t: "ref", sheet, c: c1, r: r1 };
      const c2 = OXF.colIndex(m[6]), r2 = +m[8] - 1;
      return { t: "range", sheet, c1: Math.min(c1, c2), r1: Math.min(r1, r2), c2: Math.max(c1, c2), r2: Math.max(r1, r2) };
    }
    m = /^\$?([A-Za-z]{1,3}):\$?([A-Za-z]{1,3})$/.exec(text);
    if (m) { const a = OXF.colIndex(m[1]), b = OXF.colIndex(m[2]); return { t: "range", sheet, c1: Math.min(a, b), c2: Math.max(a, b), r1: 0, r2: -1 }; }
    m = /^\$?(\d+):\$?(\d+)$/.exec(text);
    if (m) { const a = +m[1] - 1, b = +m[2] - 1; return { t: "range", sheet, r1: Math.min(a, b), r2: Math.max(a, b), c1: 0, c2: -1 }; }
    return { t: "err", v: E.ref };
  }

  // ─────────────── parser (precedence: compare < & < + - < * / < ^ < unary < % < :) ───────────────
  OXF.parse = function (src) {
    src = String(src || "");
    if (src[0] === "=") src = src.slice(1);
    const toks = tokenize(src);
    let p = 0;
    const peek = () => toks[p], next = () => toks[p++];
    const isOp = (o) => toks[p] && toks[p].type === "op" && toks[p].text === o;
    function primary() {
      const t = next();
      if (!t) throw new Error("The formula ends too early");
      if (t.type === "num") return { t: "num", v: parseFloat(t.text) };
      if (t.type === "str") return { t: "str", v: t.m[1].replace(/""/g, '"') };
      if (t.type === "bool") return { t: "bool", v: t.text.toUpperCase() === "TRUE" };
      if (t.type === "err") return { t: "err", v: ERR[t.text.toUpperCase()] };
      if (["ref", "cols", "rows"].includes(t.type)) return Object.assign(refNode(t.text, null), { x: t.text });      // x: as it is written, for the Formula builder
      if (t.type === "sref") return Object.assign(refNode(t.m[3], (t.m[1] || t.m[2]).replace(/''/g, "'")), { x: t.text });
      if (t.type === "func") {
        const name = t.m[1].toUpperCase().replace(/^_XLFN\./, "");
        const args = [];
        if (peek() && peek().type === "rp") { next(); return { t: "fn", name, args }; }
        for (;;) {
          if (peek() && (peek().type === "sep" || peek().type === "rp")) args.push({ t: "blank" });
          else args.push(compare());
          const s = next();
          if (!s) throw new Error("A “)” is missing");
          if (s.type === "rp") break;
          if (s.type !== "sep") throw new Error("Expected “,” or “)”");
        }
        return { t: "fn", name, args };
      }
      if (t.type === "lp") { const e = compare(); const r = next(); if (!r || r.type !== "rp") throw new Error("A “)” is missing"); return e; }
      if (t.type === "name") return { t: "name", v: t.text };
      if (t.type === "op" && (t.text === "-" || t.text === "+")) { const a = unary(); return t.text === "-" ? { t: "neg", a } : a; }
      throw new Error("Unexpected “" + t.text + "”");
    }
    function rangeOp() {
      let a = primary();
      while (isOp(":")) { next(); const b = primary(); a = { t: "colon", a, b }; }
      return a;
    }
    function postfix() { let a = rangeOp(); while (isOp("%")) { next(); a = { t: "pct", a }; } return a; }
    function unary() {
      if (isOp("-")) { next(); return { t: "neg", a: unary() }; }
      if (isOp("+")) { next(); return unary(); }
      return postfix();
    }
    function power() { let a = unary(); while (isOp("^")) { next(); a = { t: "bin", op: "^", a, b: unary() }; } return a; }
    function mul() { let a = power(); while (isOp("*") || isOp("/")) { const op = next().text; a = { t: "bin", op, a, b: power() }; } return a; }
    function add() { let a = mul(); while (isOp("+") || isOp("-")) { const op = next().text; a = { t: "bin", op, a, b: mul() }; } return a; }
    function concat() { let a = add(); while (isOp("&")) { next(); a = { t: "bin", op: "&", a, b: add() }; } return a; }
    function compare() {
      let a = concat();
      while (peek() && peek().type === "op" && ["=", "<>", "<", ">", "<=", ">="].includes(peek().text)) { const op = next().text; a = { t: "bin", op, a, b: concat() }; }
      return a;
    }
    if (!toks.length) return { t: "blank" };
    const tree = compare();
    if (p < toks.length) throw new Error("Unexpected “" + toks[p].text + "”");
    return tree;
  };

  // ─────────────── ranges & coercion ───────────────
  class Rng {
    constructor(book, si, c1, r1, c2, r2) { this.book = book; this.si = si; this.c1 = c1; this.r1 = r1; this.c2 = c2; this.r2 = r2; }
    get rows() { return this.r2 - this.r1 + 1; } get cols() { return this.c2 - this.c1 + 1; }
    at(i, j) { return this.book.val(this.si, this.c1 + j, this.r1 + i); }
    grid() { const g = []; for (let i = 0; i < this.rows; i++) { const row = []; for (let j = 0; j < this.cols; j++) row.push(this.at(i, j)); g.push(row); } return g; }
    *each() { for (let i = 0; i < this.rows; i++) for (let j = 0; j < this.cols; j++) yield this.at(i, j); }
  }
  OXF.Rng = Rng;
  const isArr = (v) => Array.isArray(v);
  const toGrid = (v) => v instanceof Rng ? v.grid() : isArr(v) ? v : [[v]];
  function scalar(v) {
    if (v instanceof Rng) { if (v.rows === 1 && v.cols === 1) return v.at(0, 0); return E.value; }
    if (isArr(v)) return v.length ? v[0][0] : E.value;
    return v;
  }
  function num(v) {
    v = scalar(v);
    if (isErr(v)) fail(v);
    if (typeof v === "number") return v;
    if (typeof v === "boolean") return v ? 1 : 0;
    if (v === null || v === undefined || v === "") return 0;
    const s = String(v).trim().replace(/,/g, "");
    if (/^-?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?%?$/i.test(s)) return s.endsWith("%") ? parseFloat(s) / 100 : parseFloat(s);
    const d = OXF.parseDate(String(v));
    if (d !== null) return d;
    fail(E.value);
  }
  function str(v) {
    v = scalar(v);
    if (isErr(v)) fail(v);
    if (v === null || v === undefined) return "";
    if (typeof v === "boolean") return v ? "TRUE" : "FALSE";
    if (typeof v === "number") return OXF.general(v);
    return String(v);
  }
  function bool(v) {
    v = scalar(v);
    if (isErr(v)) fail(v);
    if (typeof v === "boolean") return v;
    if (typeof v === "number") return v !== 0;
    if (v === null || v === undefined || v === "") return false;
    const s = String(v).toUpperCase();
    if (s === "TRUE") return true; if (s === "FALSE") return false;
    fail(E.value);
  }
  OXF.general = (v) => {
    if (!isFinite(v)) return "#NUM!";
    if (Number.isInteger(v) && Math.abs(v) < 1e15) return String(v);
    const s = (+v.toPrecision(10)).toString();
    return s.includes("e") ? v.toExponential(4).replace("e+", "E+").replace("e-", "E-") : s;
  };
  // every number in the arguments: ranges give their numbers only (text and blanks skipped), typed values are converted
  function nums(args, opt) {
    const out = [];
    for (const a of args) {
      if (a instanceof Rng || isArr(a)) {
        for (const row of toGrid(a)) for (const v of row) {
          if (isErr(v)) fail(v);
          if (typeof v === "number") out.push(v);
          else if (opt && opt.a && v !== null && v !== "" && v !== undefined) out.push(typeof v === "boolean" ? +v : 0);
        }
      } else if (a !== undefined && a !== BLANK) out.push(num(a));
    }
    return out;
  }
  function flat(args) {
    const out = [];
    for (const a of args) { if (a instanceof Rng || isArr(a)) toGrid(a).forEach((r) => r.forEach((v) => out.push(v))); else out.push(a); }
    return out;
  }
  const BLANK = { blank: true };
  const blank = (v) => v === null || v === undefined || v === "" || v === BLANK;

  // ─────────────── dates (serial numbers from 30 Dec 1899, as in Excel) ───────────────
  const EPOCH = Date.UTC(1899, 11, 30);
  OXF.toSerial = (y, m, d, hh, mm, ss) => (Date.UTC(y, m - 1, d, hh || 0, mm || 0, ss || 0) - EPOCH) / 864e5;
  OXF.fromSerial = (s) => new Date(EPOCH + Math.round(s * 864e5));
  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  OXF.parseDate = function (t) {
    t = String(t).trim();
    let m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(t);
    if (m) return OXF.toSerial(+m[1], +m[2], +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
    m = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?: (\d{1,2}):(\d{2}))?$/.exec(t);                 // day first (dd/mm/yyyy)
    if (m && +m[2] <= 12) return OXF.toSerial(+m[3], +m[2], +m[1], +(m[4] || 0), +(m[5] || 0));
    m = /^(\d{1,2})[ -]([A-Za-z]{3,9})[ -,]*(\d{4})$/.exec(t);
    if (m && MONTHS.indexOf(m[2].slice(0, 3).toLowerCase()) >= 0) return OXF.toSerial(+m[3], MONTHS.indexOf(m[2].slice(0, 3).toLowerCase()) + 1, +m[1]);
    m = /^([A-Za-z]{3,9}) (\d{1,2}),? (\d{4})$/.exec(t);
    if (m && MONTHS.indexOf(m[1].slice(0, 3).toLowerCase()) >= 0) return OXF.toSerial(+m[3], MONTHS.indexOf(m[1].slice(0, 3).toLowerCase()) + 1, +m[2]);
    m = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(t);
    if (m && +m[1] < 24) return (+m[1] * 3600 + +m[2] * 60 + +(m[3] || 0)) / 86400;
    return null;
  };
  const dparts = (s) => { const d = OXF.fromSerial(s); return { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate(), w: d.getUTCDay(), h: d.getUTCHours(), mi: d.getUTCMinutes(), s: d.getUTCSeconds() }; };
  OXF.dparts = dparts;

  // ─────────────── display formats (the same as the server's, apps/office/xl.py) ───────────────
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const DAY = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const p2 = (n) => String(n).padStart(2, "0");
  const grp = (v, d) => v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  OXF.format = function (v, fmt) {
    if (v === null || v === undefined || v === "") return "";
    if (isErr(v)) return v.code;
    if (typeof v === "boolean") return v ? "TRUE" : "FALSE";
    if (typeof v !== "number") return String(v);
    if (!isFinite(v)) return "#NUM!";
    switch (fmt || "") {
      case "0": return v.toFixed(0);
      case "0.00": return v.toFixed(2);
      case "#,##0": return grp(v, 0);
      case "#,##0.00": return grp(v, 2);
      case "pct": return (v * 100).toFixed(0) + "%";
      case "pct2": return (v * 100).toFixed(2) + "%";
      case "date": { const d = dparts(v); return `${p2(d.d)} ${MON[d.m - 1]} ${d.y}`; }
      case "time": { const d = dparts(v); return `${p2(d.h)}:${p2(d.mi)}`; }
      case "datetime": { const d = dparts(v); return `${p2(d.d)} ${MON[d.m - 1]} ${d.y} ${p2(d.h)}:${p2(d.mi)}`; }
      default:
        if (fmt && fmt.startsWith("cur:")) return (fmt.slice(4) + " " + grp(v, 2)).trim();
        return OXF.general(v);
    }
  };
  // TEXT(): a format written like Excel's ("#,##0.00", "0%", "dd/mm/yyyy", "mmm yyyy", "dddd", "hh:mm")
  OXF.textFormat = function (v, f) {
    f = String(f);
    if (/[dmyhs]/i.test(f.replace(/"[^"]*"/g, "")) && !/[0#]/.test(f)) {
      const d = dparts(v);
      return f.replace(/yyyy|yy|mmmm|mmm|mm|m|dddd|ddd|dd|d|hh|h|ss|AM\/PM|"[^"]*"/gi, (t, off, all) => {
        const lo = t.toLowerCase();
        if (t[0] === '"') return t.slice(1, -1);
        if (lo === "yyyy") return d.y; if (lo === "yy") return p2(d.y % 100);
        if (lo === "mmmm") return MONTH[d.m - 1]; if (lo === "mmm") return MON[d.m - 1];
        const time = /h/i.test(all.slice(Math.max(0, off - 3), off)) || /^:/.test(all.slice(off - 1, off));
        if (lo === "mm") return time ? p2(d.mi) : p2(d.m); if (lo === "m") return time ? d.mi : d.m;
        if (lo === "dddd") return DAY[d.w]; if (lo === "ddd") return DAY[d.w].slice(0, 3);
        if (lo === "dd") return p2(d.d); if (lo === "d") return d.d;
        const ampm = /AM\/PM/i.test(all);
        if (lo === "hh") return p2(ampm ? (d.h % 12 || 12) : d.h); if (lo === "h") return ampm ? (d.h % 12 || 12) : d.h;
        if (lo === "ss") return p2(d.s); if (lo === "am/pm") return d.h < 12 ? "AM" : "PM";
        return t;
      });
    }
    const pct = f.includes("%");
    if (pct) v *= 100;
    const m = /([#0,]*)(?:\.([0#]+))?/.exec(f.replace(/[^#0,.]/g, "")) || [];
    const dec = (m[2] || "").length, comma = (m[1] || "").includes(",");
    let s = comma ? grp(v, dec) : v.toFixed(dec);
    const pre = (f.match(/^[^#0,.%]*/) || [""])[0].replace(/"/g, ""), post = (f.match(/[^#0,.%]*$/) || [""])[0].replace(/"/g, "");
    return pre + s + (pct ? "%" : "") + post;
  };

  // ─────────────── comparing and criteria ───────────────
  function cmp(a, b) {
    const rank = (v) => (typeof v === "number" ? 0 : typeof v === "string" ? 1 : typeof v === "boolean" ? 2 : -1);
    if (a === null || a === undefined || a === "") a = typeof b === "string" ? "" : typeof b === "boolean" ? false : 0;
    if (b === null || b === undefined || b === "") b = typeof a === "string" ? "" : typeof a === "boolean" ? false : 0;
    const ra = rank(a), rb = rank(b);
    if (ra !== rb) return ra < rb ? -1 : 1;
    if (ra === 1) { const x = a.toLowerCase(), y = b.toLowerCase(); return x < y ? -1 : x > y ? 1 : 0; }
    return a < b ? -1 : a > b ? 1 : 0;
  }
  OXF.cmp = cmp;
  const wild = (pat) => new RegExp("^" + pat.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/~\*/g, "\u0001").replace(/~\?/g, "\u0002")
    .replace(/\*/g, ".*").replace(/\?/g, ".").replace(/\u0001/g, "\\*").replace(/\u0002/g, "\\?") + "$", "i");
  function crit(c) {
    c = scalar(c);
    if (typeof c === "number" || typeof c === "boolean") return (v) => cmp(v, c) === 0 && typeof v === typeof c;
    const m = /^(<=|>=|<>|<|>|=)?([\s\S]*)$/.exec(String(c ?? ""));
    const op = m[1] || "=", raw = m[2];
    const n = raw.trim() !== "" && !isNaN(+raw.replace(/,/g, "")) ? +raw.replace(/,/g, "") : (OXF.parseDate(raw) ?? null);
    if (n !== null) {
      return (v) => {
        const x = typeof v === "number" ? v : (typeof v === "string" && v.trim() !== "" && !isNaN(+v) ? +v : null);
        if (x === null) return op === "<>";
        return { "=": x === n, "<>": x !== n, "<": x < n, ">": x > n, "<=": x <= n, ">=": x >= n }[op];
      };
    }
    if (op === "=" || op === "<>") {
      const re = raw === "" ? null : wild(raw);
      const hit = (v) => raw === "" ? blank(v) : (v !== null && v !== undefined && re.test(typeof v === "boolean" ? (v ? "TRUE" : "FALSE") : String(v)));
      return op === "=" ? hit : (v) => !hit(v);
    }
    return (v) => { if (typeof v !== "string") return false; const r = cmp(v, raw); return { "<": r < 0, ">": r > 0, "<=": r <= 0, ">=": r >= 0 }[op]; };
  }
  OXF.crit = crit;

  // ─────────────── the functions ───────────────
  const FN = (OXF.FN = {});
  function def(cat, name, help, f, opt) { FN[name] = Object.assign({ c: cat, h: help, f }, opt || {}); }
  const pairs = (args, start) => { const out = []; for (let i = start; i + 1 < args.length; i += 2) out.push([args[i], args[i + 1]]); return out; };
  function ifs(args, start, sumRange) {
    const conds = pairs(args, start).map(([r, c]) => [toGrid(r), crit(c)]);
    const target = sumRange ? toGrid(sumRange) : null;
    const out = [];
    const rows = conds.length ? conds[0][0].length : target.length, cols = conds.length ? conds[0][0][0].length : target[0].length;
    for (let i = 0; i < rows; i++) for (let j = 0; j < cols; j++) {
      if (conds.every(([g, p]) => g[i] && p(g[i][j]))) out.push(target ? (target[i] || [])[j] : 1);
    }
    return out;
  }
  const numOnly = (a) => a.filter((v) => typeof v === "number");
  const mean = (a) => a.length ? a.reduce((x, y) => x + y, 0) / a.length : fail(E.div0);
  const variance = (a, pop) => { if (a.length < (pop ? 1 : 2)) fail(E.div0); const m = mean(a); return a.reduce((s, v) => s + (v - m) ** 2, 0) / (a.length - (pop ? 0 : 1)); };
  const round = (v, d) => { const k = Math.pow(10, d); return Math.round((Math.abs(v) * k) + 1e-9) / k * Math.sign(v); };

  // Math
  def("Math", "SUM", ["SUM(number1, [number2], …)", "Adds numbers and ranges.", "=SUM(B2:B10)"], (a) => nums(a).reduce((x, y) => x + y, 0));
  def("Math", "SUMIF", ["SUMIF(range, criteria, [sum_range])", "Adds the cells that meet a condition.", '=SUMIF(B2:B31,"1 day",C2:C31)'],
    (a) => numOnly(ifs([a[0], a[1]], 0, a[2] && a[2] !== BLANK ? a[2] : a[0])).reduce((x, y) => x + y, 0));
  def("Math", "SUMIFS", ["SUMIFS(sum_range, range1, criteria1, …)", "Adds the cells that meet several conditions.", '=SUMIFS(E:E,B:B,"1 day",C:C,">10")'],
    (a) => numOnly(ifs(a, 1, a[0])).reduce((x, y) => x + y, 0));
  def("Math", "SUMPRODUCT", ["SUMPRODUCT(array1, [array2], …)", "Multiplies matching items and adds the results.", "=SUMPRODUCT(C2:C10,D2:D10)"], (a) => {
    const gs = a.map(toGrid); let s = 0;
    for (let i = 0; i < gs[0].length; i++) for (let j = 0; j < gs[0][0].length; j++) { let p = 1; for (const g of gs) { const v = (g[i] || [])[j]; if (isErr(v)) fail(v); p *= typeof v === "number" ? v : 0; } s += p; }
    return s;
  });
  def("Math", "PRODUCT", ["PRODUCT(number1, …)", "Multiplies numbers.", "=PRODUCT(A2:A4)"], (a) => nums(a).reduce((x, y) => x * y, 1));
  def("Math", "ROUND", ["ROUND(number, digits)", "Rounds to a number of decimals.", "=ROUND(B2*15%,2)"], (a) => round(num(a[0]), num(a[1] ?? 0)));
  def("Math", "ROUNDUP", ["ROUNDUP(number, digits)", "Rounds away from zero.", "=ROUNDUP(2.341,1)"], (a) => { const k = 10 ** num(a[1] ?? 0), v = num(a[0]); return Math.sign(v) * Math.ceil(Math.abs(v) * k - 1e-9) / k; });
  def("Math", "ROUNDDOWN", ["ROUNDDOWN(number, digits)", "Rounds towards zero.", "=ROUNDDOWN(2.369,1)"], (a) => { const k = 10 ** num(a[1] ?? 0), v = num(a[0]); return Math.sign(v) * Math.floor(Math.abs(v) * k + 1e-9) / k; });
  def("Math", "INT", ["INT(number)", "Rounds down to a whole number.", "=INT(7.8)"], (a) => Math.floor(num(a[0])));
  def("Math", "TRUNC", ["TRUNC(number, [digits])", "Cuts off the decimals.", "=TRUNC(7.89,1)"], (a) => { const k = 10 ** num(a[1] ?? 0); return Math.trunc(num(a[0]) * k) / k; });
  def("Math", "MOD", ["MOD(number, divisor)", "The remainder of a division.", "=MOD(10,3)"], (a) => { const d = num(a[1]); if (!d) fail(E.div0); const n = num(a[0]); return n - d * Math.floor(n / d); });
  def("Math", "ABS", ["ABS(number)", "The number without its sign.", "=ABS(-5)"], (a) => Math.abs(num(a[0])));
  def("Math", "SQRT", ["SQRT(number)", "The square root.", "=SQRT(16)"], (a) => { const v = num(a[0]); if (v < 0) fail(E.num); return Math.sqrt(v); });
  def("Math", "POWER", ["POWER(number, power)", "A number raised to a power.", "=POWER(2,10)"], (a) => num(a[0]) ** num(a[1]));
  def("Math", "EXP", ["EXP(number)", "e raised to a power.", "=EXP(1)"], (a) => Math.exp(num(a[0])));
  def("Math", "LN", ["LN(number)", "The natural logarithm.", "=LN(10)"], (a) => { const v = num(a[0]); if (v <= 0) fail(E.num); return Math.log(v); });
  def("Math", "LOG", ["LOG(number, [base])", "The logarithm (base 10 unless you say).", "=LOG(8,2)"], (a) => { const v = num(a[0]); if (v <= 0) fail(E.num); return Math.log(v) / Math.log(a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 10); });
  def("Math", "LOG10", ["LOG10(number)", "The base-10 logarithm.", "=LOG10(1000)"], (a) => Math.log10(num(a[0])));
  def("Math", "PI", ["PI()", "3.14159…", "=PI()*R^2"], () => Math.PI);
  def("Math", "RAND", ["RAND()", "A random number from 0 to 1 (changes every time).", "=RAND()"], () => Math.random(), { vol: 1 });
  def("Math", "RANDBETWEEN", ["RANDBETWEEN(low, high)", "A random whole number between two numbers.", "=RANDBETWEEN(1,100)"], (a) => { const lo = Math.ceil(num(a[0])), hi = Math.floor(num(a[1])); return lo + Math.floor(Math.random() * (hi - lo + 1)); }, { vol: 1 });
  def("Math", "CEILING", ["CEILING(number, [step])", "Rounds up to the next step.", "=CEILING(23,5)"], (a) => { const s = a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 1; return s ? Math.ceil(num(a[0]) / s - 1e-12) * s : 0; });
  def("Math", "FLOOR", ["FLOOR(number, [step])", "Rounds down to the step below.", "=FLOOR(23,5)"], (a) => { const s = a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 1; return s ? Math.floor(num(a[0]) / s + 1e-12) * s : 0; });
  def("Math", "MROUND", ["MROUND(number, step)", "Rounds to the nearest step.", "=MROUND(37,5)"], (a) => { const s = num(a[1]); return s ? Math.round(num(a[0]) / s) * s : 0; });
  def("Math", "SIGN", ["SIGN(number)", "1, 0 or −1.", "=SIGN(-4)"], (a) => Math.sign(num(a[0])));
  def("Math", "SUBTOTAL", ["SUBTOTAL(kind, range, …)", "1 average, 2 count, 3 counta, 4 max, 5 min, 9 sum (101–111 the same).", "=SUBTOTAL(9,B2:B20)"], (a) => {
    const k = num(a[0]) % 100, rest = a.slice(1);
    return ({ 1: FN.AVERAGE, 2: FN.COUNT, 3: FN.COUNTA, 4: FN.MAX, 5: FN.MIN, 6: FN.PRODUCT, 7: FN.STDEV, 8: FN["STDEV.P"], 9: FN.SUM, 10: FN.VAR, 11: FN["VAR.P"] }[k] || fail(E.value)).f(rest);
  });
  // Statistics
  def("Statistics", "AVERAGE", ["AVERAGE(number1, …)", "The mean of the numbers.", "=AVERAGE(C2:C31)"], (a) => mean(nums(a)));
  def("Statistics", "AVERAGEIF", ["AVERAGEIF(range, criteria, [average_range])", "The mean of the cells that meet a condition.", '=AVERAGEIF(B:B,"1 day",C:C)'],
    (a) => mean(numOnly(ifs([a[0], a[1]], 0, a[2] && a[2] !== BLANK ? a[2] : a[0]))));
  def("Statistics", "AVERAGEIFS", ["AVERAGEIFS(average_range, range1, criteria1, …)", "The mean with several conditions.", '=AVERAGEIFS(C:C,B:B,"1 day",A:A,">="&DATE(2027,1,1))'], (a) => mean(numOnly(ifs(a, 1, a[0]))));
  def("Statistics", "MIN", ["MIN(number1, …)", "The smallest number.", "=MIN(B2:B10)"], (a) => { const n = nums(a); return n.length ? Math.min(...n) : 0; });
  def("Statistics", "MAX", ["MAX(number1, …)", "The largest number.", "=MAX(B2:B10)"], (a) => { const n = nums(a); return n.length ? Math.max(...n) : 0; });
  def("Statistics", "MINIFS", ["MINIFS(min_range, range1, criteria1, …)", "The smallest number that meets conditions.", '=MINIFS(C:C,B:B,"1 day")'], (a) => { const n = numOnly(ifs(a, 1, a[0])); return n.length ? Math.min(...n) : 0; });
  def("Statistics", "MAXIFS", ["MAXIFS(max_range, range1, criteria1, …)", "The largest number that meets conditions.", '=MAXIFS(C:C,B:B,"1 day")'], (a) => { const n = numOnly(ifs(a, 1, a[0])); return n.length ? Math.max(...n) : 0; });
  def("Statistics", "COUNT", ["COUNT(value1, …)", "How many numbers.", "=COUNT(B2:B100)"], (a) => flat(a).filter((v) => typeof v === "number").length);
  def("Statistics", "COUNTA", ["COUNTA(value1, …)", "How many cells are not empty.", "=COUNTA(A2:A100)"], (a) => flat(a).filter((v) => !blank(v)).length);
  def("Statistics", "COUNTBLANK", ["COUNTBLANK(range)", "How many cells are empty.", "=COUNTBLANK(B2:B50)"], (a) => flat(a).filter((v) => blank(v)).length);
  def("Statistics", "COUNTIF", ["COUNTIF(range, criteria)", "How many cells meet a condition.", '=COUNTIF(B2:H2,"✓")'], (a) => ifs([a[0], a[1]], 0).length);
  def("Statistics", "COUNTIFS", ["COUNTIFS(range1, criteria1, …)", "How many rows meet every condition.", '=COUNTIFS(B:B,"1 day",C:C,">5")'], (a) => ifs(a, 0).length);
  def("Statistics", "MEDIAN", ["MEDIAN(number1, …)", "The middle number.", "=MEDIAN(B2:B20)"], (a) => { const n = nums(a).sort((x, y) => x - y); if (!n.length) fail(E.num); const h = n.length >> 1; return n.length % 2 ? n[h] : (n[h - 1] + n[h]) / 2; });
  def("Statistics", "MODE", ["MODE(number1, …)", "The number that appears most often.", "=MODE(B2:B20)"], (a) => {
    const c = new Map(); let best = null, bn = 1; nums(a).forEach((v) => { const k = (c.get(v) || 0) + 1; c.set(v, k); if (k > bn) { bn = k; best = v; } });
    return best === null ? fail(E.na) : best;
  });
  def("Statistics", "STDEV", ["STDEV(number1, …)", "The standard deviation of a sample.", "=STDEV(B2:B20)"], (a) => Math.sqrt(variance(nums(a))));
  def("Statistics", "STDEV.P", ["STDEV.P(number1, …)", "The standard deviation of a whole population.", "=STDEV.P(B2:B20)"], (a) => Math.sqrt(variance(nums(a), true)));
  FN["STDEV.S"] = FN.STDEV;
  def("Statistics", "VAR", ["VAR(number1, …)", "The variance of a sample.", "=VAR(B2:B20)"], (a) => variance(nums(a)));
  def("Statistics", "VAR.P", ["VAR.P(number1, …)", "The variance of a population.", "=VAR.P(B2:B20)"], (a) => variance(nums(a), true));
  def("Statistics", "LARGE", ["LARGE(range, k)", "The k-th largest number.", "=LARGE(C2:C31,3)"], (a) => { const n = nums([a[0]]).sort((x, y) => y - x), k = num(a[1]); return k >= 1 && k <= n.length ? n[k - 1] : fail(E.num); });
  def("Statistics", "SMALL", ["SMALL(range, k)", "The k-th smallest number.", "=SMALL(C2:C31,1)"], (a) => { const n = nums([a[0]]).sort((x, y) => x - y), k = num(a[1]); return k >= 1 && k <= n.length ? n[k - 1] : fail(E.num); });
  def("Statistics", "RANK", ["RANK(number, range, [ascending])", "The position of a number in a list (1 = largest).", "=RANK(C2,C$2:C$31)"], (a) => {
    const v = num(a[0]), n = nums([a[1]]), asc = a[2] !== undefined && a[2] !== BLANK && bool(a[2]);
    if (!n.includes(v)) fail(E.na); return 1 + n.filter((x) => (asc ? x < v : x > v)).length;
  });
  FN["RANK.EQ"] = FN.RANK;
  def("Statistics", "PERCENTILE", ["PERCENTILE(range, k)", "The value below which k (0–1) of the numbers fall.", "=PERCENTILE(C2:C31,0.9)"], (a) => {
    const n = nums([a[0]]).sort((x, y) => x - y), k = num(a[1]); if (!n.length || k < 0 || k > 1) fail(E.num);
    const pos = (n.length - 1) * k, lo = Math.floor(pos); return n[lo] + (n[Math.min(lo + 1, n.length - 1)] - n[lo]) * (pos - lo);
  });
  def("Statistics", "QUARTILE", ["QUARTILE(range, quart)", "0 min, 1 first quarter, 2 median, 3 third quarter, 4 max.", "=QUARTILE(C2:C31,1)"], (a) => FN.PERCENTILE.f([a[0], num(a[1]) / 4]));
  def("Statistics", "CORREL", ["CORREL(range1, range2)", "How closely two lists move together (−1 to 1).", "=CORREL(B2:B13,C2:C13)"], (a) => {
    const x = flat([a[0]]), y = flat([a[1]]), px = [], py = [];
    x.forEach((v, i) => { if (typeof v === "number" && typeof y[i] === "number") { px.push(v); py.push(y[i]); } });
    const mx = mean(px), my = mean(py); let sxy = 0, sx = 0, sy = 0;
    px.forEach((v, i) => { sxy += (v - mx) * (py[i] - my); sx += (v - mx) ** 2; sy += (py[i] - my) ** 2; });
    return sx && sy ? sxy / Math.sqrt(sx * sy) : fail(E.div0);
  });
  def("Statistics", "FORECAST", ["FORECAST(x, known_y, known_x)", "A future value on the straight line through your numbers.", "=FORECAST(13,C2:C13,A2:A13)"], (a) => {
    const x = num(a[0]), ys = flat([a[1]]), xs = flat([a[2]]), px = [], py = [];
    xs.forEach((v, i) => { if (typeof v === "number" && typeof ys[i] === "number") { px.push(v); py.push(ys[i]); } });
    const mx = mean(px), my = mean(py); let b = 0, d = 0; px.forEach((v, i) => { b += (v - mx) * (py[i] - my); d += (v - mx) ** 2; });
    if (!d) fail(E.div0); return my + b / d * (x - mx);
  });
  FN["FORECAST.LINEAR"] = FN.FORECAST;
  // Logic
  def("Logic", "IF", ["IF(test, value_if_true, [value_if_false])", "One value when the test is true, another when it is false.", '=IF(D2<0,"Over budget","OK")'],
    (a, ev) => (bool(ev(a[0])) ? (a[1] ? ev(a[1]) : true) : (a[2] ? ev(a[2]) : false)), { lazy: 1 });
  def("Logic", "IFS", ["IFS(test1, value1, [test2, value2], …)", "The value of the first test that is true.", '=IFS(B2>=80,"A",B2>=60,"B",TRUE,"C")'],
    (a, ev) => { for (let i = 0; i + 1 < a.length; i += 2) if (bool(ev(a[i]))) return ev(a[i + 1]); return E.na; }, { lazy: 1 });
  def("Logic", "IFERROR", ["IFERROR(value, value_if_error)", "Shows something else instead of an error.", '=IFERROR(B2/C2,0)'],
    (a, ev) => { let v; try { v = scalar(ev(a[0])); } catch (e) { if (e instanceof Throw) v = e.e; else throw e; } return isErr(v) ? ev(a[1]) : v; }, { lazy: 1 });
  def("Logic", "IFNA", ["IFNA(value, value_if_na)", "Shows something else instead of #N/A.", '=IFNA(VLOOKUP(A2,F:G,2,FALSE),"—")'],
    (a, ev) => { let v; try { v = scalar(ev(a[0])); } catch (e) { if (e instanceof Throw) v = e.e; else throw e; } return v === E.na ? ev(a[1]) : v; }, { lazy: 1 });
  def("Logic", "AND", ["AND(test1, …)", "TRUE when every test is true.", "=AND(B2>0,C2>0)"], (a) => flat(a).filter((v) => !blank(v)).every((v) => bool(v)));
  def("Logic", "OR", ["OR(test1, …)", "TRUE when at least one test is true.", '=OR(B2="Yes",C2="Yes")'], (a) => flat(a).filter((v) => !blank(v)).some((v) => bool(v)));
  def("Logic", "XOR", ["XOR(test1, …)", "TRUE when an odd number of tests are true.", "=XOR(A1,B1)"], (a) => flat(a).filter((v) => !blank(v) && bool(v)).length % 2 === 1);
  def("Logic", "NOT", ["NOT(test)", "The opposite.", "=NOT(B2)"], (a) => !bool(a[0]));
  def("Logic", "TRUE", ["TRUE()", "The value TRUE.", "=TRUE()"], () => true);
  def("Logic", "FALSE", ["FALSE()", "The value FALSE.", "=FALSE()"], () => false);
  def("Logic", "SWITCH", ["SWITCH(value, match1, result1, …, [default])", "Picks the result whose match equals the value.", '=SWITCH(B2,"S","Small","M","Medium","Large")'],
    (a, ev) => { const v = scalar(ev(a[0])); for (let i = 1; i + 1 < a.length; i += 2) if (cmp(v, scalar(ev(a[i]))) === 0) return ev(a[i + 1]); return a.length % 2 === 0 ? ev(a[a.length - 1]) : E.na; }, { lazy: 1 });
  def("Logic", "CHOOSE", ["CHOOSE(index, value1, value2, …)", "The value at a position.", '=CHOOSE(WEEKDAY(A2),"Sun","Mon","Tue","Wed","Thu","Fri","Sat")'],
    (a, ev) => { const i = Math.floor(num(ev(a[0]))); if (i < 1 || i >= a.length) fail(E.value); return ev(a[i]); }, { lazy: 1 });
  def("Info", "ISBLANK", ["ISBLANK(value)", "TRUE when the cell is empty.", "=ISBLANK(B2)"], (a) => blank(scalar(a[0])));
  def("Info", "ISNUMBER", ["ISNUMBER(value)", "TRUE for a number.", "=ISNUMBER(B2)"], (a) => typeof scalar(a[0]) === "number");
  def("Info", "ISTEXT", ["ISTEXT(value)", "TRUE for text.", "=ISTEXT(B2)"], (a) => { const v = scalar(a[0]); return typeof v === "string" && v !== ""; });
  def("Info", "ISERROR", ["ISERROR(value)", "TRUE for any error.", "=ISERROR(B2/C2)"], (a) => isErr(scalar(a[0])), { errs: 1 });
  def("Info", "ISNA", ["ISNA(value)", "TRUE for #N/A.", "=ISNA(MATCH(A2,F:F,0))"], (a) => scalar(a[0]) === E.na, { errs: 1 });
  def("Info", "ISEVEN", ["ISEVEN(number)", "TRUE for an even number.", "=ISEVEN(ROW())"], (a) => Math.floor(Math.abs(num(a[0]))) % 2 === 0);
  def("Info", "ISODD", ["ISODD(number)", "TRUE for an odd number.", "=ISODD(ROW())"], (a) => Math.floor(Math.abs(num(a[0]))) % 2 === 1);
  def("Info", "NA", ["NA()", "The #N/A error (nothing available).", "=NA()"], () => E.na);
  // Text
  def("Text", "CONCAT", ["CONCAT(text1, …)", "Joins texts.", '=CONCAT(A2," ",B2)'], (a) => flat(a).map(str).join(""));
  FN.CONCATENATE = Object.assign({}, FN.CONCAT, { h: ["CONCATENATE(text1, …)", "Joins texts (the old name of CONCAT).", '=CONCATENATE(A2,", ",B2)'] });
  def("Text", "TEXTJOIN", ["TEXTJOIN(separator, skip_empty, text1, …)", "Joins texts with a separator.", '=TEXTJOIN(", ",TRUE,A2:A10)'],
    (a) => { const sep = str(a[0]), skip = bool(a[1]); return flat(a.slice(2)).filter((v) => !(skip && blank(v))).map(str).join(sep); });
  def("Text", "LEFT", ["LEFT(text, [count])", "The first characters.", "=LEFT(A2,3)"], (a) => str(a[0]).slice(0, a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 1));
  def("Text", "RIGHT", ["RIGHT(text, [count])", "The last characters.", "=RIGHT(A2,4)"], (a) => { const s = str(a[0]), n = a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 1; return n ? s.slice(-n) : ""; });
  def("Text", "MID", ["MID(text, start, count)", "Characters from the middle.", "=MID(A2,3,2)"], (a) => str(a[0]).substr(num(a[1]) - 1, num(a[2])));
  def("Text", "LEN", ["LEN(text)", "How many characters.", "=LEN(A2)"], (a) => str(a[0]).length);
  def("Text", "UPPER", ["UPPER(text)", "IN CAPITALS.", "=UPPER(A2)"], (a) => str(a[0]).toUpperCase());
  def("Text", "LOWER", ["LOWER(text)", "in small letters.", "=LOWER(A2)"], (a) => str(a[0]).toLowerCase());
  def("Text", "PROPER", ["PROPER(text)", "Each Word With A Capital.", "=PROPER(A2)"], (a) => str(a[0]).toLowerCase().replace(/(^|[^a-z'])([a-z])/g, (m, p, c) => p + c.toUpperCase()));
  def("Text", "TRIM", ["TRIM(text)", "Removes extra spaces.", "=TRIM(A2)"], (a) => str(a[0]).trim().replace(/ {2,}/g, " "));
  def("Text", "SUBSTITUTE", ["SUBSTITUTE(text, old, new, [which])", "Replaces some text with other text.", '=SUBSTITUTE(A2,"-"," ")'], (a) => {
    const s = str(a[0]), o = str(a[1]), n = str(a[2]); if (!o) return s;
    if (a[3] === undefined || a[3] === BLANK) return s.split(o).join(n);
    let k = num(a[3]), i = -1; while (k-- > 0) { i = s.indexOf(o, i + 1); if (i < 0) return s; } return s.slice(0, i) + n + s.slice(i + o.length);
  });
  def("Text", "REPLACE", ["REPLACE(text, start, count, new)", "Replaces characters at a position.", '=REPLACE(A2,1,3,"GMD")'], (a) => { const s = str(a[0]), st = num(a[1]) - 1; return s.slice(0, st) + str(a[3]) + s.slice(st + num(a[2])); });
  def("Text", "FIND", ["FIND(find, text, [start])", "Where some text starts (case matters).", '=FIND("@",B2)'], (a) => { const i = str(a[1]).indexOf(str(a[0]), (a[2] !== undefined && a[2] !== BLANK ? num(a[2]) : 1) - 1); return i < 0 ? fail(E.value) : i + 1; });
  def("Text", "SEARCH", ["SEARCH(find, text, [start])", "Where some text starts (any case, * and ? allowed).", '=SEARCH("wifi",A2)'], (a) => {
    const re = new RegExp(str(a[0]).replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, "."), "i");
    const st = (a[2] !== undefined && a[2] !== BLANK ? num(a[2]) : 1) - 1, m = re.exec(str(a[1]).slice(st)); return m ? m.index + st + 1 : fail(E.value);
  });
  def("Text", "TEXT", ["TEXT(value, format)", 'A number shown your way: "#,##0.00", "0%", "dd/mm/yyyy", "mmmm yyyy", "dddd".', '=TEXT(A2,"dddd d mmmm")'], (a) => OXF.textFormat(num(a[0]), str(a[1])));
  def("Text", "VALUE", ["VALUE(text)", "The number written in a text.", '=VALUE("1,250")'], (a) => num(a[0]));
  def("Text", "REPT", ["REPT(text, times)", "Repeats a text (good for little bar charts in cells).", '=REPT("█",B2/100)'], (a) => str(a[0]).repeat(Math.max(0, Math.min(5000, num(a[1])))));
  def("Text", "EXACT", ["EXACT(text1, text2)", "TRUE when two texts are exactly the same.", "=EXACT(A2,B2)"], (a) => str(a[0]) === str(a[1]));
  def("Text", "CHAR", ["CHAR(number)", "The character with that code.", "=CHAR(10)"], (a) => String.fromCharCode(num(a[0])));
  def("Text", "CODE", ["CODE(text)", "The code of the first character.", '=CODE("A")'], (a) => str(a[0]).charCodeAt(0) || fail(E.value));
  def("Text", "T", ["T(value)", "The text, or nothing for a number.", "=T(A2)"], (a) => { const v = scalar(a[0]); return typeof v === "string" ? v : ""; });
  def("Text", "DOLLAR", ["DOLLAR(number, [decimals])", "A number as money text.", "=DOLLAR(1250.5)"], (a) => grp(num(a[0]), a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 2));
  // Lookup
  function lookupIndex(v, list, mode) {      // mode 0 exact (wildcards for text), 1 largest ≤, -1 smallest ≥
    if (mode === 0) {
      const re = typeof v === "string" && /[*?]/.test(v) ? wild(v) : null;
      return list.findIndex((x) => re ? typeof x === "string" && re.test(x) : cmp(x, v) === 0 && (typeof x === typeof v || (blank(x) && blank(v))));
    }
    let best = -1;
    for (let i = 0; i < list.length; i++) {
      const c = cmp(list[i], v);
      if (mode === 1 ? c <= 0 && typeof list[i] === typeof v : c >= 0 && typeof list[i] === typeof v) {
        if (best < 0 || (mode === 1 ? cmp(list[i], list[best]) > 0 : cmp(list[i], list[best]) < 0)) best = i;
      }
    }
    return best;
  }
  def("Lookup", "VLOOKUP", ["VLOOKUP(find, table, column, [approximate])", "Finds a value in the first column of a table and gives the value from another column. Use FALSE for an exact match.", '=VLOOKUP(A2,Prices!A:C,3,FALSE)'], (a) => {
    const v = scalar(a[0]), g = toGrid(a[1]), col = num(a[2]), approx = a[3] === undefined || a[3] === BLANK ? true : bool(a[3]);
    if (col < 1 || col > (g[0] || []).length) fail(E.ref);
    const i = lookupIndex(v, g.map((r) => r[0]), approx ? 1 : 0);
    return i < 0 ? E.na : g[i][col - 1] ?? "";
  });
  def("Lookup", "HLOOKUP", ["HLOOKUP(find, table, row, [approximate])", "Like VLOOKUP, along the first row.", '=HLOOKUP("Mar",B1:M4,3,FALSE)'], (a) => {
    const v = scalar(a[0]), g = toGrid(a[1]), row = num(a[2]), approx = a[3] === undefined || a[3] === BLANK ? true : bool(a[3]);
    if (row < 1 || row > g.length) fail(E.ref);
    const i = lookupIndex(v, g[0], approx ? 1 : 0);
    return i < 0 ? E.na : g[row - 1][i] ?? "";
  });
  def("Lookup", "XLOOKUP", ["XLOOKUP(find, look_in, return, [if_not_found], [match_mode])", "Finds a value anywhere and returns the matching item — the modern VLOOKUP.", '=XLOOKUP(A2,Prices!A:A,Prices!C:C,"Not found")'], (a) => {
    const v = scalar(a[0]), look = flat([a[1]]), ret = toGrid(a[2]), mode = a[4] !== undefined && a[4] !== BLANK ? num(a[4]) : 0;
    const i = lookupIndex(v, look, mode === -1 ? 1 : mode === 1 ? -1 : 0);
    if (i < 0) return a[3] !== undefined && a[3] !== BLANK ? scalar(a[3]) : E.na;
    return ret.length === 1 ? ret[0][i] ?? "" : (ret[i] || [])[0] ?? "";
  });
  def("Lookup", "MATCH", ["MATCH(find, list, [type])", "The position of a value in a list (0 = exact).", '=MATCH("Lamin",A2:A50,0)'], (a) => {
    const i = lookupIndex(scalar(a[0]), flat([a[1]]), a[2] === undefined || a[2] === BLANK ? 1 : num(a[2]) === 0 ? 0 : num(a[2]) > 0 ? 1 : -1);
    return i < 0 ? E.na : i + 1;
  });
  FN.XMATCH = Object.assign({}, FN.MATCH, { h: ["XMATCH(find, list)", "The position of a value in a list.", '=XMATCH("Lamin",A2:A50)'], f: (a) => FN.MATCH.f([a[0], a[1], 0]) });
  def("Lookup", "INDEX", ["INDEX(range, row, [column])", "The value at a row and column of a range.", "=INDEX(B2:D20,MATCH(F1,A2:A20,0),2)"], (a) => {
    const g = toGrid(a[0]), r = num(a[1] ?? 0), c = a[2] !== undefined && a[2] !== BLANK ? num(a[2]) : 0;
    if (g.length === 1 && !c) return g[0][r - 1] ?? fail(E.ref);
    if (r < 1 || r > g.length) fail(E.ref);
    return g[r - 1][(c || 1) - 1] ?? fail(E.ref);
  });
  def("Lookup", "ROWS", ["ROWS(range)", "How many rows.", "=ROWS(A2:A50)"], (a) => toGrid(a[0]).length);
  def("Lookup", "COLUMNS", ["COLUMNS(range)", "How many columns.", "=COLUMNS(A1:F1)"], (a) => (toGrid(a[0])[0] || []).length);
  def("Lookup", "ROW", ["ROW([cell])", "The row number.", "=ROW()"], (a, ev, ctx) => (a[0] instanceof Rng ? a[0].r1 : ctx.r) + 1, { raw: 1 });
  def("Lookup", "COLUMN", ["COLUMN([cell])", "The column number.", "=COLUMN()"], (a, ev, ctx) => (a[0] instanceof Rng ? a[0].c1 : ctx.c) + 1, { raw: 1 });
  // Date and time
  def("Date", "TODAY", ["TODAY()", "Today's date (changes every day).", "=TODAY()-A2"], () => { const d = new Date(); return OXF.toSerial(d.getFullYear(), d.getMonth() + 1, d.getDate()); }, { vol: 1 });
  def("Date", "NOW", ["NOW()", "The date and time now.", "=NOW()"], () => { const d = new Date(); return OXF.toSerial(d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds()); }, { vol: 1 });
  def("Date", "DATE", ["DATE(year, month, day)", "A date from its parts.", "=DATE(2027,1,31)"], (a) => OXF.toSerial(num(a[0]), num(a[1]), num(a[2])));
  def("Date", "TIME", ["TIME(hour, minute, second)", "A time of day.", "=TIME(8,30,0)"], (a) => (num(a[0]) * 3600 + num(a[1]) * 60 + num(a[2] ?? 0)) / 86400);
  def("Date", "YEAR", ["YEAR(date)", "The year of a date.", "=YEAR(A2)"], (a) => dparts(num(a[0])).y);
  def("Date", "MONTH", ["MONTH(date)", "The month (1–12).", "=MONTH(A2)"], (a) => dparts(num(a[0])).m);
  def("Date", "DAY", ["DAY(date)", "The day of the month.", "=DAY(A2)"], (a) => dparts(num(a[0])).d);
  def("Date", "HOUR", ["HOUR(time)", "The hour (0–23).", "=HOUR(A2)"], (a) => dparts(num(a[0])).h);
  def("Date", "MINUTE", ["MINUTE(time)", "The minute.", "=MINUTE(A2)"], (a) => dparts(num(a[0])).mi);
  def("Date", "WEEKDAY", ["WEEKDAY(date, [type])", "The day of the week: 1 Sunday … 7 Saturday (type 2: 1 Monday … 7 Sunday).", "=WEEKDAY(A2,2)"], (a) => {
    const w = dparts(num(a[0])).w, t = a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 1; return t === 2 ? (w + 6) % 7 + 1 : t === 3 ? (w + 6) % 7 : w + 1;
  });
  def("Date", "WEEKNUM", ["WEEKNUM(date)", "The week of the year.", "=WEEKNUM(A2)"], (a) => { const s = num(a[0]), d = dparts(s), jan1 = OXF.toSerial(d.y, 1, 1); return Math.floor((s - jan1 + dparts(jan1).w) / 7) + 1; });
  def("Date", "EDATE", ["EDATE(date, months)", "The same day some months later.", "=EDATE(A2,3)"], (a) => {
    const d = dparts(num(a[0])), m = d.m - 1 + num(a[1]), y = d.y + Math.floor(m / 12), mm = ((m % 12) + 12) % 12;
    const last = new Date(Date.UTC(y, mm + 1, 0)).getUTCDate(); return OXF.toSerial(y, mm + 1, Math.min(d.d, last));
  });
  def("Date", "EOMONTH", ["EOMONTH(date, months)", "The last day of a month.", "=EOMONTH(A2,0)"], (a) => {
    const d = dparts(num(a[0])), m = d.m - 1 + num(a[1]) + 1, y = d.y + Math.floor(m / 12), mm = ((m % 12) + 12) % 12;
    return OXF.toSerial(y, mm + 1, 1) - 1;
  });
  def("Date", "DAYS", ["DAYS(end, start)", "Days between two dates.", "=DAYS(B2,A2)"], (a) => Math.floor(num(a[0])) - Math.floor(num(a[1])));
  def("Date", "DATEDIF", ["DATEDIF(start, end, unit)", 'Time between dates: "Y" years, "M" months, "D" days.', '=DATEDIF(A2,TODAY(),"Y")'], (a) => {
    const s = num(a[0]), e = num(a[1]), u = str(a[2]).toUpperCase(); if (e < s) fail(E.num);
    const x = dparts(s), y = dparts(e);
    const months = (y.y - x.y) * 12 + (y.m - x.m) - (y.d < x.d ? 1 : 0);
    if (u === "Y") return Math.floor(months / 12); if (u === "M") return months; if (u === "D") return Math.floor(e) - Math.floor(s);
    if (u === "YM") return months % 12; if (u === "MD") return y.d >= x.d ? y.d - x.d : y.d + new Date(Date.UTC(y.y, y.m - 1, 0)).getUTCDate() - x.d;
    fail(E.num);
  });
  def("Date", "NETWORKDAYS", ["NETWORKDAYS(start, end, [holidays])", "Working days (Monday to Friday) between two dates.", "=NETWORKDAYS(A2,B2)"], (a) => {
    let s = Math.floor(num(a[0])), e = Math.floor(num(a[1])), sign = 1; if (e < s) { [s, e] = [e, s]; sign = -1; }
    const hol = new Set(a[2] && a[2] !== BLANK ? nums([a[2]]).map(Math.floor) : []); let n = 0;
    for (let d = s; d <= e; d++) { const w = dparts(d).w; if (w && w < 6 && !hol.has(d)) n++; } return n * sign;
  });
  def("Date", "WORKDAY", ["WORKDAY(start, days)", "The date some working days later.", "=WORKDAY(A2,10)"], (a) => {
    let d = Math.floor(num(a[0])), n = num(a[1]); const step = n < 0 ? -1 : 1; n = Math.abs(n);
    while (n > 0) { d += step; const w = dparts(d).w; if (w && w < 6) n--; } return d;
  });
  // Money
  def("Money", "PMT", ["PMT(rate, periods, present_value, [future_value], [type])", "The payment for a loan (use the monthly rate: yearly/12).", "=PMT(18%/12,36,-100000)"], (a) => {
    const r = num(a[0]), n = num(a[1]), pv = num(a[2]), fv = a[3] !== undefined && a[3] !== BLANK ? num(a[3]) : 0, t = a[4] !== undefined && a[4] !== BLANK ? num(a[4]) : 0;
    if (!n) fail(E.num); if (!r) return -(pv + fv) / n;
    const q = Math.pow(1 + r, n); return -(r * (pv * q + fv)) / ((1 + r * t) * (q - 1));
  });
  def("Money", "FV", ["FV(rate, periods, payment, [present_value], [type])", "What savings grow to.", "=FV(5%/12,24,-1000)"], (a) => {
    const r = num(a[0]), n = num(a[1]), p = num(a[2]), pv = a[3] !== undefined && a[3] !== BLANK ? num(a[3]) : 0, t = a[4] !== undefined && a[4] !== BLANK ? num(a[4]) : 0;
    if (!r) return -(pv + p * n); const q = Math.pow(1 + r, n); return -(pv * q + p * (1 + r * t) * (q - 1) / r);
  });
  def("Money", "PV", ["PV(rate, periods, payment, [future_value], [type])", "What future payments are worth today.", "=PV(10%/12,12,-500)"], (a) => {
    const r = num(a[0]), n = num(a[1]), p = num(a[2]), fv = a[3] !== undefined && a[3] !== BLANK ? num(a[3]) : 0, t = a[4] !== undefined && a[4] !== BLANK ? num(a[4]) : 0;
    if (!r) return -(fv + p * n); const q = Math.pow(1 + r, n); return -(fv + p * (1 + r * t) * (q - 1) / r) / q;
  });
  def("Money", "NPER", ["NPER(rate, payment, present_value, [future_value])", "How many payments to pay off a loan.", "=NPER(18%/12,-3600,100000)"], (a) => {
    const r = num(a[0]), p = num(a[1]), pv = num(a[2]), fv = a[3] !== undefined && a[3] !== BLANK ? num(a[3]) : 0;
    if (!r) return -(pv + fv) / p; const x = (p - fv * r) / (p + pv * r); if (x <= 0) fail(E.num); return Math.log(x) / Math.log(1 + r);
  });
  def("Money", "NPV", ["NPV(rate, value1, …)", "Today's value of future cash flows.", "=NPV(10%,B2:B6)"], (a) => { const r = num(a[0]); return nums(a.slice(1)).reduce((s, v, i) => s + v / Math.pow(1 + r, i + 1), 0); });
  def("Money", "IRR", ["IRR(values, [guess])", "The interest rate that makes the cash flows worth zero.", "=IRR(B2:B8)"], (a) => {
    const v = nums([a[0]]); let r = a[1] !== undefined && a[1] !== BLANK ? num(a[1]) : 0.1;
    for (let k = 0; k < 100; k++) { let f = 0, d = 0; v.forEach((x, i) => { f += x / Math.pow(1 + r, i); d -= i * x / Math.pow(1 + r, i + 1); }); if (!d) break; const n = r - f / d; if (Math.abs(n - r) < 1e-10) return n; r = n; }
    return Number.isFinite(r) ? r : fail(E.num);
  });
  def("Money", "RATE", ["RATE(periods, payment, present_value, [future_value])", "The interest rate per period of a loan.", "=RATE(36,-3615,100000)*12"], (a) => {
    const n = num(a[0]), p = num(a[1]), pv = num(a[2]), fv = a[3] !== undefined && a[3] !== BLANK ? num(a[3]) : 0; let r = 0.01;
    for (let k = 0; k < 200; k++) { const q = Math.pow(1 + r, n), f = pv * q + p * (q - 1) / r + fv; const q2 = Math.pow(1 + r + 1e-7, n), f2 = pv * q2 + p * (q2 - 1) / (r + 1e-7) + fv; const d = (f2 - f) / 1e-7; if (!d) break; const nr = r - f / d; if (Math.abs(nr - r) < 1e-12) return nr; r = nr; }
    return Number.isFinite(r) ? r : fail(E.num);
  });

  OXF.CATS = ["Math", "Statistics", "Logic", "Text", "Lookup", "Date", "Money", "Info"];
  OXF.names = () => Object.keys(FN).sort();

  // ─────────────── evaluation ───────────────
  function evalNode(n, ctx) {
    switch (n.t) {
      case "num": case "str": case "bool": return n.v;
      case "err": return n.v;
      case "blank": return BLANK;
      case "name": return E.name;
      case "ref": {
        const si = ctx.sheetOf(n.sheet); if (si < 0) return E.ref;
        return new Rng(ctx.book, si, n.c, n.r, n.c, n.r);
      }
      case "range": {
        const si = ctx.sheetOf(n.sheet); if (si < 0) return E.ref;
        const ext = ctx.book.extent(si);
        return new Rng(ctx.book, si, n.c1, n.r1, n.c2 < 0 ? ext.c : n.c2, n.r2 < 0 ? ext.r : n.r2);
      }
      case "colon": {
        const a = evalNode(n.a, ctx), b = evalNode(n.b, ctx);
        if (!(a instanceof Rng) || !(b instanceof Rng) || a.si !== b.si) return E.ref;
        return new Rng(ctx.book, a.si, Math.min(a.c1, b.c1), Math.min(a.r1, b.r1), Math.max(a.c2, b.c2), Math.max(a.r2, b.r2));
      }
      case "neg": return map1(evalNode(n.a, ctx), (v) => -num(v));
      case "pct": return map1(evalNode(n.a, ctx), (v) => num(v) / 100);
      case "bin": return binop(n.op, evalNode(n.a, ctx), evalNode(n.b, ctx));
      case "fn": {
        const f = FN[n.name];
        if (!f) return E.name;
        if (f.vol) ctx.volatile = true;
        try {
          if (f.lazy) return f.f(n.args, (x) => { const v = evalNode(x, ctx); return v === BLANK ? "" : v; }, ctx);
          const args = n.args.map((x) => evalNode(x, ctx));
          if (!f.errs && !f.raw) for (const v of args) if (isErr(v)) return v;
          return f.f(args, null, ctx);
        } catch (e) { if (e instanceof Throw) return e.e; throw e; }
      }
    }
    return E.value;
  }
  function map1(v, fn) {
    if (v instanceof Rng || isArr(v)) return toGrid(v).map((r) => r.map((x) => { try { return fn(x); } catch (e) { if (e instanceof Throw) return e.e; throw e; } }));
    return fn(v);
  }
  function binop(op, a, b) {
    const arr = (a instanceof Rng && (a.rows > 1 || a.cols > 1)) || isArr(a) || (b instanceof Rng && (b.rows > 1 || b.cols > 1)) || isArr(b);
    if (arr) {
      const ga = toGrid(a), gb = toGrid(b), rows = Math.max(ga.length, gb.length), cols = Math.max(ga[0].length, gb[0].length);
      const at = (g, i, j) => g[g.length === 1 ? 0 : i] ? g[g.length === 1 ? 0 : i][g[0].length === 1 ? 0 : j] : E.na;
      const out = [];
      for (let i = 0; i < rows; i++) { const row = []; for (let j = 0; j < cols; j++) { try { row.push(bin1(op, at(ga, i, j), at(gb, i, j))); } catch (e) { if (e instanceof Throw) row.push(e.e); else throw e; } } out.push(row); }
      return out;
    }
    return bin1(op, scalar(a), scalar(b));
  }
  function bin1(op, a, b) {
    if (a === BLANK) a = null; if (b === BLANK) b = null;
    if (isErr(a)) return a; if (isErr(b)) return b;
    switch (op) {
      case "+": return num(a) + num(b);
      case "-": return num(a) - num(b);
      case "*": return num(a) * num(b);
      case "/": { const d = num(b); if (d === 0) return E.div0; return num(a) / d; }
      case "^": { const r = Math.pow(num(a), num(b)); return Number.isFinite(r) ? r : E.num; }
      case "&": return str(a) + str(b);
      case "=": return cmp(a, b) === 0;
      case "<>": return cmp(a, b) !== 0;
      case "<": return cmp(a, b) < 0;
      case ">": return cmp(a, b) > 0;
      case "<=": return cmp(a, b) <= 0;
      case ">=": return cmp(a, b) >= 0;
    }
    return E.value;
  }

  // ─────────────── a workbook: cells, results, recalculation ───────────────
  OXF.Book = class {
    constructor(content) { this.c = content; this.memo = new Map(); this.stack = new Set(); this.cache = new Map(); this.vol = new Set(); }
    sheets() { return this.c.sheets; }
    sheetOf(name, from) {
      if (!name) return from;
      const n = String(name).toLowerCase();
      return this.c.sheets.findIndex((s) => String(s.name).toLowerCase() === n);
    }
    extent(si) {
      if (this._ext && this._ext[si]) return this._ext[si];
      let c = 0, r = 0;
      for (const k in this.c.sheets[si].cells) { const p = OXF.split(k); if (p) { c = Math.max(c, p[0]); r = Math.max(r, p[1]); } }
      (this._ext = this._ext || {})[si] = { c, r };
      return this._ext[si];
    }
    raw(si, c, r) { return this.c.sheets[si].cells[OXF.ref(c, r)]; }
    // the value of a cell, computing its formula when needed
    val(si, c, r) {
      const cell = this.raw(si, c, r);
      if (!cell) return null;
      if (!cell.f) return cell.v === undefined ? null : cell.v;
      const key = si + ":" + c + ":" + r;
      if (this.memo.has(key)) return this.memo.get(key);
      if (this.stack.has(key)) return E.circ;
      this.stack.add(key);
      let v;
      try {
        let tree = this.cache.get(cell.f);
        if (!tree) { try { tree = OXF.parse(OXF.expand(cell.f, this.c.fns)); } catch (e) { tree = { t: "err", v: E.name, why: e.message }; } this.cache.set(cell.f, tree); }
        const ctx = { book: this, si, c, r, sheetOf: (n) => this.sheetOf(n, si) };
        v = evalNode(tree, ctx);
        if (ctx.volatile) this.vol.add(key);
        if (v instanceof Rng) v = v.rows === 1 && v.cols === 1 ? v.at(0, 0) : v.at(0, 0);
        else if (isArr(v)) v = v[0][0];
        if (v === BLANK || v === undefined || v === null) v = 0;
        if (typeof v === "number" && !Number.isFinite(v)) v = E.num;
      } catch (e) {
        if (e instanceof Throw) v = e.e; else { console.warn(e); v = E.value; }
      }
      this.stack.delete(key);
      this.memo.set(key, v);
      return v;
    }
    // the value of a formula that stands nowhere yet, as if it stood in this cell (the Formula builder); a range stays a range
    work(f, si, c, r) {
      try { const v = evalNode(OXF.parse(OXF.expand(f, this.c.fns)), { book: this, si, c, r, sheetOf: (n) => this.sheetOf(n, si) }); return v === BLANK || v === undefined ? null : v; }
      catch (e) { if (e instanceof Throw) return e.e; return E.name; }
    }
    // compute every formula; write results into cell.r → [refs whose result changed]
    recalc() {
      this.memo.clear(); this._ext = null; this.vol.clear();
      const changed = [];
      this.c.sheets.forEach((sh, si) => {
        for (const k in sh.cells) {
          const cell = sh.cells[k]; if (!cell.f) continue;
          const p = OXF.split(k); if (!p) continue;
          let v = this.val(si, p[0], p[1]);
          v = isErr(v) ? v.code : typeof v === "number" ? +v.toPrecision(15) : v;
          if (cell.r !== v) { cell.r = v; changed.push(si + "!" + k); }
        }
      });
      return changed;
    }
    // the value to show and use (results of formulas are XErr objects for errors)
    get(si, c, r) { return this.val(si, c, r); }
  };

  // ─────────────── functions people built themselves (book.fns, apps/office/functions.py: change both together) ───────────────
  // =PROFIT(B2,C2)*2 → =(B2-C2)*2. What is no call of ours stays letter for letter.
  OXF.expand = function (f, fns, deep) {
    deep = deep || 0;
    if (!fns || !f || !Object.keys(fns).some((n) => new RegExp("\\b" + n + "\\s*\\(", "i").test(f))) return f;
    if (deep > 12) return "=#REF!";
    let ts; try { ts = tokenize(f.replace(/^=/, "")); } catch (e) { return f; }
    const out = []; let i = 0;
    while (i < ts.length) {
      const t = ts[i++], fn = t.type === "func" ? fns[t.m[1].toUpperCase()] : null;
      if (!fn) { out.push(t.text); continue; }
      const args = []; let cur = [], depth = 0;
      while (i < ts.length) {
        const a = ts[i++];
        if (a.type === "func" || a.type === "lp") depth++;
        else if (a.type === "rp") { if (!depth) break; depth--; }
        else if (a.type === "sep" && !depth) { args.push(cur); cur = []; continue; }
        cur.push(a);
      }
      args.push(cur);
      const give = {};
      fn.args.forEach((a, n) => {
        const got = args[n] && args[n].length ? args[n] : null, s = got ? OXF.expand("=" + got.map((x) => x.text).join(""), fns, deep + 1).slice(1) : a.d || "#VALUE!";
        give[a.n.toLowerCase()] = got && got.length > 1 ? `(${s})` : s;
      });
      let body; try { body = tokenize(fn.f.replace(/^=/, "")).map((x) => (x.type === "name" && x.text.toLowerCase() in give ? give[x.text.toLowerCase()] : x.text)).join(""); } catch (e) { body = "#NAME?"; }
      out.push("(" + OXF.expand("=" + body, fns, deep + 1).slice(1) + ")");
      if (out.join("").length > 8000) return "=#VALUE!";
    }
    return "=" + out.join("");
  };
  // they stand among the others: help, suggestions while typing, the Functions panel
  OXF.learn = function (list) {
    for (const n in FN) if (FN[n].own) delete FN[n];
    list.forEach((d) => { if (!FN[d.name]) FN[d.name] = { c: "Mine", own: d, h: [`${d.name}(${d.args.map((a) => (a.d ? `[${a.n}]` : a.n)).join(", ")})`, d.h || "Your own function.", d.x || `=${d.name}(${d.args.map((a) => a.n).join(",")})`], f: () => fail(E.name) }; });
  };

  // ─────────────── moving formulas: copy/fill shifts relative references; inserting rows shifts every reference ───────────────
  OXF.shift = function (f, dc, dr) {
    if (!f || f[0] !== "=") return f;
    let toks; try { toks = tokenize(f.slice(1)); } catch (e) { return f; }
    let out = "=", last = 0; const src = f.slice(1);
    const mv = (abs, v, d, isCol) => abs ? null : v + d;
    const one = (s) => s.replace(/(\$?)([A-Za-z]{1,3})(\$?)(\d+)/g, (m, ac, col, ar, row) => {
      const c = ac ? OXF.colIndex(col) : mv(false, OXF.colIndex(col), dc), r = ar ? +row - 1 : mv(false, +row - 1, dr);
      if (c < 0 || r < 0) return "#REF!";
      return ac + OXF.colName(c) + ar + (r + 1);
    });
    for (const t of toks) {
      out += src.slice(last, t.at);
      if (t.type === "ref") out += one(t.text);
      else if (t.type === "sref") out += t.text.slice(0, t.text.length - t.m[3].length) + (/\d/.test(t.m[3]) ? one(t.m[3]) : t.m[3]);
      else out += t.text;
      last = t.end;
    }
    return out + src.slice(last);
  };
  // rows/columns inserted (n > 0) or deleted (n < 0) at index `at` of sheet `sheetName`, seen from a formula on sheet `here`
  OXF.adjust = function (f, isRow, at, n, sheetName, here) {
    if (!f || f[0] !== "=") return f;
    let toks; try { toks = tokenize(f.slice(1)); } catch (e) { return f; }
    const src = f.slice(1); let out = "=", last = 0;
    const fix = (s) => s.replace(/(\$?)([A-Za-z]{1,3})(\$?)(\d+)/g, (m, ac, col, ar, row) => {
      let c = OXF.colIndex(col), r = +row - 1, v = isRow ? r : c;
      if (v >= at) { if (n < 0 && v < at - n) return "#REF!"; v += n; }
      if (isRow) r = v; else c = v;
      return ac + OXF.colName(c) + ar + (r + 1);
    });
    for (const t of toks) {
      out += src.slice(last, t.at);
      const target = t.type === "sref" ? (t.m[1] || t.m[2]).replace(/''/g, "'") : here;
      const same = String(target).toLowerCase() === String(sheetName).toLowerCase();
      if (t.type === "ref" && same) out += fix(t.text);
      else if (t.type === "sref" && same && /\d/.test(t.m[3])) out += t.text.slice(0, t.text.length - t.m[3].length) + fix(t.m[3]);
      else out += t.text;
      last = t.end;
    }
    return out + src.slice(last);
  };

  // ─────────────── what the person typed → a cell ───────────────
  OXF.typed = function (text) {
    if (text === null || text === undefined || text === "") return null;
    const t = String(text);
    if (t[0] === "=" && t.length > 1) return { f: t };
    if (t[0] === "'") return { v: t.slice(1), s: { fmt: "text" } };
    const s = t.trim();
    if (/^[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?([eE][-+]?\d+)?$/.test(s)) return { v: parseFloat(s.replace(/,/g, "")), fmt: s.includes(",") ? (s.includes(".") ? "#,##0.00" : "#,##0") : "" };
    if (/^[-+]?\d+(\.\d+)?%$/.test(s)) return { v: parseFloat(s) / 100, fmt: s.includes(".") ? "pct2" : "pct" };
    const cur = /^(GMD|D|\$|€|£|USD|EUR|GBP|CFA|XOF|NGN|₦)\s?(-?[\d,]+(\.\d+)?)$/i.exec(s);
    if (cur) return { v: parseFloat(cur[2].replace(/,/g, "")), fmt: "cur:" + (cur[1].toUpperCase() === "D" ? "GMD" : cur[1].toUpperCase()) };
    if (/^(true|false)$/i.test(s)) return { v: s.toUpperCase() === "TRUE" };
    const d = OXF.parseDate(s);
    if (d !== null && /[-/.: a-z]/i.test(s)) return { v: d, fmt: /:/.test(s) ? (/^\d{1,2}:\d{2}/.test(s) ? "time" : "datetime") : "date" };
    return { v: t };
  };
})();
