/* The Formula builder of Sheets (window.OXBUILD): a formula as blocks. Pull functions, columns and values from the left into
   the empty places; every block shows its own result, the formula is written below, and one sentence says what it does.

   OXBUILD.open()            the formula of the cell that is chosen, or an empty table
   OXBUILD.open({formula})   this formula      OXBUILD.open({fn})   a function of one's own (Functions › Mine)

   A block is {id, k, …}: fn {name, args} · op {op, a: [x, y]} · num/str/bool {v} · pct {v} · ref {x: "B2"} · name {v} (an input of
   a function of one's own) · neg {a: [x]} · raw {x} (what no block can show). null is an empty place. */
(function () {
  "use strict";
  const X = window.OXSHEET; if (!X) return;
  const H = X.hands, F = H.F, S = H.S, esc = OX.esc, FN = F.FN;
  let W, root = null, sel = null, at = null, table = null, fn = null, past = [], q = "", drag = null, uid = 0, last = 0, asked = "";
  const $ = (s) => W.querySelector(s), $$ = (s) => [...W.querySelectorAll(s)], id = () => "b" + ++uid;

  // ───────────────────────── plain words for functions and their places ─────────────────────────
  const PLAIN = { SUM: "Add up", AVERAGE: "Average", COUNT: "Count numbers", COUNTA: "Count filled cells", MAX: "Largest", MIN: "Smallest", SUMIF: "Add up only where…", COUNTIF: "Count only where…", AVERAGEIF: "Average only where…", SUMIFS: "Add up where all are true", COUNTIFS: "Count where all are true",
    IF: "If … then … else", IFERROR: "If it fails, show…", AND: "All are true", OR: "One is true", NOT: "The opposite", ROUND: "Round", ROUNDUP: "Round up", XLOOKUP: "Look it up", VLOOKUP: "Look up in a table", CONCAT: "Join texts", TEXT: "Number as text", TODAY: "Today", DATEDIF: "Time between days", LEFT: "First letters", UPPER: "Capitals", TRIM: "Clean spaces", ABS: "Without the minus", MOD: "What is left over", MEDIAN: "Middle value", RANK: "Place in the order", PMT: "Payment of a loan" };
  const MOST = ["SUM", "AVERAGE", "COUNT", "IF", "SUMIF", "COUNTIF", "ROUND", "XLOOKUP", "MAX", "MIN", "IFERROR", "AND", "OR", "CONCAT", "TODAY", "DATEDIF"];
  const LAB = { range: "look in", criteria: "what must be true", sum_range: "add up", average_range: "average of", logical_test: "if", test: "if", condition: "if", value_if_true: "then", value_if_false: "otherwise", then: "then", else: "otherwise", number: "number", number1: "numbers", value1: "values", digits: "decimals", num_digits: "decimals", lookup: "what to find", lookup_value: "what to find", lookup_array: "look in", return_array: "give back", if_not_found: "if it is not there", text: "text", value: "value", start: "from", end: "to", unit: "in", find: "what to find", look_in: "look in", return: "give back", value_if_error: "show instead", column: "which column" };
  const OPS = { "+": "plus", "-": "less", "*": "times", "/": "divided by", "^": "to the power of", "&": "joined with", "=": "is", "<>": "is not", ">": "is more than", "<": "is less than", ">=": "is at least", "<=": "is at most" };
  const SHOW = { "*": "×", "/": "÷", "-": "−", "<>": "≠", ">=": "≥", "<=": "≤" };
  const PREC = { "=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5 };
  const sig = (n) => { const h = FN[n] && FN[n].h, m = h && /\((.*)\)/.exec(h[0]); if (!m || !m[1].trim()) return []; return m[1].split(/,\s*/).map((p) => ({ n: p.replace(/[[\]]/g, "").trim(), opt: /^\[/.test(p.trim()) })).filter((p) => p.n && !p.n.includes("…")); };
  const many = (n) => { const h = FN[n] && FN[n].h; return !!h && /…/.test(h[0]); };
  const pair = (n) => /^(SUMIFS|COUNTIFS|AVERAGEIFS|MINIFS|MAXIFS)$/.test(n);
  function part(n, i) { const p = sig(n); if (i < p.length) return p[i]; if (!p.length) return { n: "value", opt: true }; if (pair(n)) { const k = n === "COUNTIFS" ? i : i - 1; return { n: k % 2 ? "criteria" : "range", opt: true }; } return { n: p[p.length - 1].n.replace(/\d+$/, "") + (i + 1), opt: true }; }
  const label = (n, i) => { const p = part(n, i).n; return LAB[p.toLowerCase()] || LAB[p.replace(/\d+$/, "").toLowerCase()] || p.replace(/_/g, " "); };
  const wide = (n, i) => { if (!n || (FN[n] && FN[n].own)) return false; const p = part(n, i).n.toLowerCase(); return /range|array|table|look_in|^return$/.test(p) || (/^(number|value)\d+$/.test(p) && !/^(CONCAT|AND|OR)$/.test(n)); };
  const isCrit = (n, i) => /criteri/.test(part(n, i).n.toLowerCase());
  const tone = (b) => (b.k === "fn" ? { Math: "m", Statistics: "m", Money: "m", Logic: "l", Lookup: "f", Text: "t", Date: "d", Info: "l", Mine: "o" }[(FN[b.name] || {}).c] || "m" : b.k === "op" ? (PREC[b.op] === 1 ? "l" : b.op === "&" ? "t" : "m") : b.k === "neg" ? "m" : "v");

  // ───────────────────────── formula ⇄ blocks ─────────────────────────
  function blocks(t) {
    const n = (k, o) => Object.assign({ id: id(), k }, o); if (!t || t.t === "blank") return null;
    switch (t.t) {
      case "num": return n("num", { v: t.v }); case "str": return n("str", { v: t.v }); case "bool": return n("bool", { v: t.v }); case "ref": case "range": return n("ref", { x: t.x }); case "name": return n("name", { v: t.v });
      case "pct": return t.a.t === "num" ? n("pct", { v: t.a.v }) : n("op", { op: "/", a: [blocks(t.a), n("num", { v: 100 })] }); case "neg": return t.a.t === "num" ? n("num", { v: -t.a.v }) : n("neg", { a: [blocks(t.a)] });
      case "bin": return n("op", { op: t.op, a: [blocks(t.a), blocks(t.b)] }); case "fn": { const args = t.args.map(blocks), need = sig(t.name).filter((p) => !p.opt).length; while (args.length < need) args.push(null); return n("fn", { name: t.name, args }); }
      case "err": return n("raw", { x: String(t.v) }); default: return n("raw", { x: "#REF!" });
    }
  }
  const kids = (b) => (!b ? [] : b.k === "fn" ? b.args : b.a || []);
  const each = (b, f, up, i) => { if (!b) return; f(b, up, i); kids(b).forEach((x, j) => each(x, f, b, j)); };
  const lit = (v) => (v < 0 ? `(${v})` : String(v));
  function text(b, names) {
    if (!b) return ""; const T = (x) => text(x, names);
    switch (b.k) {
      case "num": return String(b.v === "" ? 0 : b.v); case "pct": return b.v + "%"; case "str": return '"' + String(b.v).replace(/"/g, '""') + '"'; case "bool": return b.v ? "TRUE" : "FALSE"; case "ref": case "raw": return b.x; case "name": return names ? names(b.v) : b.v;
      case "neg": return "-" + (b.a[0] && b.a[0].k === "op" ? `(${T(b.a[0])})` : T(b.a[0]));
      case "op": { const p = PREC[b.op], side = (x, r) => { const s = x && x.k === "num" && x.v < 0 ? (r ? lit(x.v) : String(x.v)) : T(x); return x && x.k === "op" && (PREC[x.op] < p || (r && PREC[x.op] === p && !(b.op === x.op && "+*&".includes(b.op)))) || (x && x.k === "neg" && (r || b.op === "^")) || (x && x.k === "num" && x.v < 0 && b.op === "^") ? `(${s.replace(/^\((.*)\)$/, "$1")})` : s; }; return side(b.a[0]) + b.op + side(b.a[1], 1); }
      case "fn": { const a = b.args.slice(); while (a.length && !a[a.length - 1]) a.pop(); return `${b.name}(${a.map(T).join(",")})`; }
    } return "";
  }
  const full = () => (root ? "=" + text(root) : "");
  const tryOf = (n) => { const a = fn && fn.args.find((x) => x.n.toLowerCase() === n.toLowerCase()); return a && String(a.try || a.d || "").trim() ? `(${String(a.try || a.d).trim()})` : "#N/A"; };
  function holes(b) { const out = []; each(b, (x) => { if (x.k === "fn") x.args.forEach((a, i) => { if (!a && !part(x.name, i).opt) out.push([x, i]); }); else if (x.a) x.a.forEach((a, i) => { if (!a) out.push([x, i]); }); }); return out; }
  function value(b, dr) {
    if (!b || holes(b).length) return undefined; let f = "=" + text(b, tryOf); if (dr) f = F.shift(f, 0, dr);
    return H.eng.work(f, H.si, at.c, at.r + (dr || 0));
  }
  function shown(v) {
    if (v === undefined) return ""; if (v instanceof F.Rng) { const n = v.rows * v.cols; return n === 1 ? shown(v.at(0, 0)) : `${n.toLocaleString()} cells`; } if (Array.isArray(v)) return `${v.length * (v[0] || []).length} values`;
    if (F.isErr(v)) return v.code; if (v === null || v === "") return "empty"; if (typeof v === "boolean") return v ? "yes" : "no"; if (typeof v === "number") return Math.abs(v) >= 1000 ? F.format(v, Number.isInteger(v) ? "#,##0" : "#,##0.00") : F.general(+v.toPrecision(7)); const s = String(v); return s.length > 26 ? s.slice(0, 25) + "…" : s;
  }
  const WHY = { "#DIV/0!": "it divides by nothing or by zero", "#VALUE!": "a text stands where a number is needed", "#REF!": "it points at a cell that is gone", "#NAME?": "a name in it is not known", "#N/A": "it was not found, or a value to try is missing", "#NUM!": "the number is too large or not possible", "#CIRC!": "it needs its own result" };

  // ───────────────────────── one sentence ─────────────────────────
  const colName = (x) => { const g = F.range(x.replace(/\$/g, "")); if (!table || !g || x.includes("!")) return ""; const c = table.cols.find((k) => k.c === g.c1); return c && g.c1 === g.c2 && g.r2 >= table.r1 && g.r1 <= table.r2 ? c.name : ""; };
  const crit = (b) => { if (b && b.k === "str") { const m = /^(<=|>=|<>|<|>|=)?(.*)$/.exec(b.v); return (m[1] ? OPS[m[1]] : "is") + " " + (m[2] || "empty"); } return "is " + say(b); };
  function say(b) {
    if (!b) return "…"; const A = b.k === "fn" ? b.args.map(say) : [], a = (i) => A[i] || "…";
    switch (b.k) {
      case "num": return String(b.v); case "pct": return b.v + "%"; case "str": return b.v === "" ? "nothing" : `“${b.v}”`; case "bool": return b.v ? "yes" : "no"; case "name": return b.v; case "raw": return b.x; case "ref": { const n = colName(b.x); return n ? (/:/.test(b.x) ? `all of ${n}` : /\$\w+\$/.test(b.x) ? `${n} in ${b.x.replace(/\$/g, "")}` : n) : b.x.replace(/\$/g, ""); }
      case "neg": return "minus " + say(b.a[0]); case "op": { const s = (x) => (x && x.k === "op" && PREC[x.op] < PREC[b.op] ? `(${say(x)})` : say(x)); return `${s(b.a[0])} ${OPS[b.op]} ${s(b.a[1])}`; }
      case "fn": { const k = b.args; switch (b.name) {
        case "SUM": return `the sum of ${A.filter((_, i) => k[i]).join(" and ") || "…"}`; case "AVERAGE": return `the average of ${a(0)}`; case "COUNT": case "COUNTA": return `how many there are in ${a(0)}`; case "MAX": return `the largest of ${A.filter((_, i) => k[i]).join(", ") || "…"}`; case "MIN": return `the smallest of ${A.filter((_, i) => k[i]).join(", ") || "…"}`;
        case "IF": return `if ${a(0)}, then ${a(1)}, otherwise ${k[2] ? a(2) : "“no”"}`; case "IFERROR": return `${a(0)}, or ${a(1)} when that fails`; case "ROUND": return `${a(0)}, rounded to ${a(1)} decimals`; case "SUMIF": return `the sum of ${k[2] ? a(2) : a(0)} where ${a(0).replace(/^all of /, "")} ${crit(k[1])}`; case "COUNTIF": return `how many times ${a(0).replace(/^all of /, "")} ${crit(k[1])}`; case "AVERAGEIF": return `the average of ${k[2] ? a(2) : a(0)} where ${a(0).replace(/^all of /, "")} ${crit(k[1])}`;
        case "AND": return A.join(" and "); case "OR": return A.join(" or "); case "NOT": return `not ${a(0)}`; case "TODAY": return "today"; case "XLOOKUP": return `find ${a(0)} in ${a(1)} and give back ${a(2)}`; case "CONCAT": return A.filter((_, i) => k[i]).join(" and then "); }
        return `${(FN[b.name] && FN[b.name].own && FN[b.name].own.h ? b.name : PLAIN[b.name] || b.name).replace("…", "")}${A.length ? ` of ${A.filter((_, i) => k[i]).join(", ") || "…"}` : ""}`; }
    } return "";
  }

  // ───────────────────────── the table around the cell ─────────────────────────
  function around() {
    let g = H.tableRange(); const size = (x) => (x.c2 - x.c1 + 1) * (x.r2 - x.r1 + 1), e = H.extent();
    if (size(g) < 4) { const full = (c, r) => { const x = H.cell(c, r); return !!x && (x.v !== undefined || !!x.f); }; g = null;
      for (let d = 1; d <= 3 && !g; d++) for (const [c, r] of [[S.c - d, S.r], [S.c, S.r - d], [S.c + d, S.r], [S.c - d, S.r - d]]) if (c >= 0 && r >= 0 && full(c, r)) { let c1 = c, c2 = c, r1 = r, r2 = r; const row = (y) => { for (let x = c1; x <= c2; x++) if (full(x, y)) return true; return false; }, col = (x) => { for (let y = r1; y <= r2; y++) if (full(x, y)) return true; return false; }; for (let more = true; more;) { more = false; if (c1 > 0 && col(c1 - 1)) { c1--; more = true; } if (c2 < e.c && col(c2 + 1)) { c2++; more = true; } if (r1 > 0 && row(r1 - 1)) { r1--; more = true; } if (r2 < e.r && row(r2 + 1)) { r2++; more = true; } } g = { c1, c2, r1, r2 }; break; }
      if (!g) g = { c1: 0, r1: 0, c2: Math.max(0, e.c), r2: Math.max(0, e.r) }; }
    const top = []; for (let c = g.c1; c <= g.c2; c++) top.push(H.val(c, g.r1)); const head = top.some((v) => typeof v === "string" && v) && top.every((v) => typeof v !== "number") && g.r2 > g.r1 ? 1 : 0, r1 = g.r1 + head; let r2 = g.r2;
    const sums = (r) => { let f = 0; for (let c = g.c1; c <= g.c2; c++) { const x = H.cell(c, r); if (!x || (x.v === undefined && !x.f)) continue; if (x.f && /^=\s*(SUM|AVERAGE|MAX|MIN|COUNT|COUNTA|MEDIAN|SUBTOTAL)\(/i.test(x.f)) f++; else return false; } return f > 0; };
    while (r2 > r1 && sums(r2)) r2--;
    while (r2 > r1 && ((v) => typeof v === "string" && /^(grand )?(total|sum|average)/i.test(v))(H.val(g.c1, r2))) r2--;                       // a line of totals is no data
    const cols = []; for (let c = g.c1; c <= Math.min(g.c2, g.c1 + 40); c++) { let v = null; for (let r = r1; r <= r2 && (v === null || v === ""); r++) v = H.val(c, r); if (v === null && !(head && top[c - g.c1])) continue; const f = ((H.cell(c, r1) || {}).s || {}).fmt || ""; cols.push({ c, name: head && top[c - g.c1] !== null && String(top[c - g.c1]).trim() ? String(top[c - g.c1]).trim().slice(0, 40) : "Column " + F.colName(c), kind: typeof v === "number" ? (/date/.test(f) ? "date" : "number") : typeof v === "boolean" ? "yes or no" : v === null ? "empty" : "text", sample: F.format(v, f) }); }
    return { c1: g.c1, r1, r2, cols };
  }
  const rowNow = () => (at.r >= table.r1 && at.r <= table.r2 ? at.r : table.r1);
  const refOf = (c, all) => (all ? `$${F.colName(c)}$${table.r1 + 1}:$${F.colName(c)}$${table.r2 + 1}` : F.colName(c) + (rowNow() + 1));

  // ───────────────────────── new blocks ─────────────────────────
  function make(d, slot) {
    const n = (k, o) => Object.assign({ id: id(), k }, o), all = slot && slot.b && slot.b.k === "fn" && wide(slot.b.name, slot.i);
    switch (d.p) {
      case "fn": { const s = sig(d.v), a = s.filter((p) => !p.opt).map(() => null); if (many(d.v) && a.length < 1) a.push(null); if (d.v === "IF" && a.length < 3) while (a.length < 3) a.push(null); if (d.v === "SUMIF" && a.length < 3) a.push(null); const b = n("fn", { name: d.v, args: a }); if (d.v === "ROUND" && a.length > 1) b.args[1] = n("num", { v: 2 }); return b; }
      case "op": return n("op", { op: d.v, a: [null, null] }); case "num": return n("num", { v: d.v === undefined ? 0 : +d.v }); case "pct": return n("pct", { v: 10 }); case "str": return n("str", { v: slot && slot.b && slot.b.k === "fn" && isCrit(slot.b.name, slot.i) ? "" : d.v || "" }); case "bool": return n("bool", { v: true });
      case "col": return n("ref", { x: refOf(+d.v, all) }); case "ref": return n("ref", { x: d.v }); case "name": return n("name", { v: d.v });
    } return null;
  }
  const spot = (b) => { let out = null; each(root, (x, up, i) => { if (x === b) out = { b: up || null, i: i || 0 }; }); return out; };
  const get = (s) => (!s.b ? root : kids(s.b)[s.i]), set = (s, v) => { if (!s.b) root = v; else kids(s.b)[s.i] = v; };
  const byId = (i) => { let o = null; each(root, (x) => { if (x.id === i) o = x; }); return o; }, inside = (b, x) => { let y = false; each(b, (z) => { if (z === x) y = true; }); return y; };
  const snap = () => { past.push(JSON.stringify([root, fn])); if (past.length > 60) past.shift(); };
  function undo() { if (!past.length) return; [root, fn] = JSON.parse(past.pop()); sel = null; draw(); }
  function drop(s, b, moved) {
    const old = get(s); if (moved) { const from = spot(b); if (!from || (s.b && inside(b, s.b)) || old === b) return; snap(); set(from, null); if (from.b && from.b.k === "fn") trim(from.b); set(s, b); if (old && from) set(from, old); }          // two blocks change places
    else { snap(); if (old && kids(b).length) { const i = Math.max(0, kids(b).findIndex((x, k) => !x && !(b.k === "fn" && isCrit(b.name, k)))); kids(b)[i] = old; } set(s, b); }                                        // a function put on something takes it in
    const h = holes(b)[0]; sel = h ? { b: h[0], i: h[1] } : { on: b }; draw(true);
  }
  const trim = (b) => { while (b.args.length > Math.max(1, sig(b.name).filter((p) => !p.opt).length) && !b.args[b.args.length - 1]) b.args.pop(); };
  function take(b, keep) { const s = spot(b); if (!s) return; snap(); const in1 = keep ? kids(b).find(Boolean) || null : null; set(s, in1); if (s.b && s.b.k === "fn" && !in1) trim(s.b); sel = in1 ? { on: in1 } : s.b ? s : null; draw(); }
  function tap(d) {           // a tap instead of pulling: into the chosen place, else the first empty one, else around everything
    let s = sel && "i" in sel && (sel.b ? inside(root, sel.b) : 1) ? sel : null; if (!s && root) { const h = holes(root)[0]; if (h) s = { b: h[0], i: h[1] }; } if (!s && !root) s = { b: null, i: 0 };
    if (!s && sel && sel.on) s = spot(sel.on); if (!s) s = { b: null, i: 0 }; const b = make(d, s); if (!b) return; if (get(s) && !kids(b).length && !(sel && sel.on)) return OX.toast("Choose the empty place first, or put a calculation around it."); drop(s, b);
  }

  // ───────────────────────── drawing ─────────────────────────
  const slot = (b, i, cls) => { const x = kids(b)[i], on = sel && sel.b === b && sel.i === i, bad = !x && !(b.k === "fn" && part(b.name, i).opt); return `<span class="fb-slot ${cls || ""} ${x ? "full" : ""} ${on ? "on" : ""} ${bad ? "need" : ""}" data-slot="${b.id}:${i}">${x ? block(x, b, i) : `<button type="button" class="fb-hole">${b.k === "fn" && isCrit(b.name, i) ? "for example &gt;100" : "put something here"}</button>`}</span>`; };
  function block(b, up, i) {
    const on = sel && sel.on === b, v = value(b), err = F.isErr(v), res = b.k === "fn" || b.k === "op" || b.k === "neg" ? `<output class="${err ? "bad" : ""}" title="${err ? "Why: " + (WHY[v.code] || "") : "The result of this block"}">${esc(shown(v))}</output>` : "", c = `fb-b t-${tone(b)} ${on ? "on" : ""}`;
    switch (b.k) {
      case "fn": return `<div class="${c} fn" data-b="${b.id}"><div class="h"><i class="bi bi-grip-vertical"></i><b>${esc(PLAIN[b.name] || (FN[b.name] && FN[b.name].own ? b.name : b.name))}</b>${PLAIN[b.name] ? `<small>${esc(b.name)}</small>` : ""}${res}</div>${b.args.map((_, k) => `<div class="a"><label>${esc(label(b.name, k))}</label>${slot(b, k)}</div>`).join("")}${more(b)}</div>`;
      case "op": return `<div class="${c} op" data-b="${b.id}"><div class="h"><i class="bi bi-grip-vertical"></i>${slot(b, 0, "in")}<select data-op="${b.id}" aria-label="Sign">${Object.keys(OPS).map((o) => `<option value="${esc(o)}" ${o === b.op ? "selected" : ""}>${esc(SHOW[o] || o)}</option>`).join("")}</select>${slot(b, 1, "in")}${res}</div></div>`;
      case "neg": return `<div class="${c} op" data-b="${b.id}"><div class="h"><i class="bi bi-grip-vertical"></i><b>−</b>${slot(b, 0, "in")}${res}</div></div>`;
      case "ref": { const n = colName(b.x); return `<div class="${c} v ref" data-b="${b.id}"><i class="bi ${/:/.test(b.x) ? "bi-layout-three-columns" : "bi-square"}"></i><b>${esc(n || b.x.replace(/\$/g, ""))}</b><small>${esc(n ? (/:/.test(b.x) ? "whole column" : b.x.replace(/\$/g, "")) : "")}</small><em>${esc(shown(v))}</em></div>`; }
      case "name": return `<div class="${c} v ref" data-b="${b.id}"><i class="bi bi-box-arrow-in-right"></i><b>${esc(b.v)}</b><em>${esc(shown(v))}</em></div>`;
      case "str": if (up && up.k === "fn" && isCrit(up.name, i)) { const m = /^(<=|>=|<>|<|>|=)?(.*)$/s.exec(b.v); return `<div class="${c} v crit" data-b="${b.id}"><select data-sign="${b.id}" aria-label="Compare">${["", "<>", ">", "<", ">=", "<="].map((o) => `<option value="${esc(o)}" ${o === (m[1] === "=" ? "" : m[1] || "") ? "selected" : ""}>${esc(OPS[o || "="])}</option>`).join("")}</select><input data-lit="${b.id}" value="${esc(m[2])}" placeholder="Paid, 100 …" size="${Math.max(6, m[2].length + 1)}"></div>`; }
        return `<div class="${c} v" data-b="${b.id}"><i>“</i><input data-lit="${b.id}" value="${esc(b.v)}" placeholder="text" size="${Math.max(4, String(b.v).length + 1)}"><i>”</i></div>`;
      case "num": case "pct": return `<div class="${c} v" data-b="${b.id}"><i class="bi bi-hash"></i><input data-lit="${b.id}" inputmode="decimal" value="${esc(b.v)}" size="${Math.max(3, String(b.v).length + 1)}" aria-label="Number">${b.k === "pct" ? "<b>%</b>" : ""}</div>`;
      case "bool": return `<div class="${c} v" data-b="${b.id}"><select data-bool="${b.id}"><option value="1" ${b.v ? "selected" : ""}>yes</option><option value="" ${b.v ? "" : "selected"}>no</option></select></div>`;
      default: return `<div class="${c} v" data-b="${b.id}"><code>${esc(b.x)}</code></div>`;
    }
  }
  const more = (b) => { const s = sig(b.name), own = FN[b.name] && FN[b.name].own; if (b.args.length < s.length) { const p = s[b.args.length]; return `<button type="button" class="fb-more" data-more="${b.id}"><i class="bi bi-plus"></i> ${esc(LAB[p.n.toLowerCase()] || p.n.replace(/_/g, " "))}</button>`; } return !own && many(b.name) && b.args.length < 30 ? `<button type="button" class="fb-more" data-more="${b.id}" data-n="${pair(b.name) ? 2 : 1}"><i class="bi bi-plus"></i> one more</button>` : ""; };

  const chip = (p, v, l, i, t, cls) => `<button type="button" class="fb-p ${cls || ""}" data-p="${p}" data-v="${esc(v)}" title="${esc(t || "")}">${i ? `<i class="bi ${i}"></i>` : ""}<span>${esc(l)}</span></button>`;
  function palette() {
    const Q = q.trim().toLowerCase(), hit = (...s) => !Q || s.some((x) => String(x || "").toLowerCase().includes(Q)), out = [], box = (t, h, c) => h && out.push(`<div class="fb-g ${c || ""}"><h4>${t}</h4>${h}</div>`);
    if (fn) box("Inputs of the function", fn.args.filter((a) => hit(a.n)).map((a) => chip("name", a.n, a.n, "bi-box-arrow-in-right", a.h)).join("") + '<button type="button" class="fb-p add" data-addin><i class="bi bi-plus-lg"></i><span>New input</span></button>');
    else { box("Your table", table.cols.filter((c) => hit(c.name)).map((c) => chip("col", c.c, c.name, { number: "bi-123", date: "bi-calendar3", text: "bi-fonts" }[c.kind] || "bi-square", `${c.kind}${c.sample ? ", like " + c.sample : ""}. In a sum it is the whole column, in a calculation the cell of this row.`, "col")).join(""));
      const g = S.sel; if ((g.c1 !== g.c2 || g.r1 !== g.r2) && hit("marked")) box("Marked", chip("ref", F.rangeName(g), F.rangeName(g), "bi-bounding-box", "The cells you marked")); }
    box("Values", [["num", "", "Number", "bi-hash"], ["pct", "", "Percent", "bi-percent"], ["str", "", "Text", "bi-fonts"], ["bool", "", "Yes / no", "bi-toggle-on"]].filter((x) => hit(x[2])).map((x) => chip(...x)).join(""));
    box("Calculate and compare", Object.keys(OPS).filter((o) => hit(o, OPS[o])).map((o) => chip("op", o, SHOW[o] || o, "", OPS[o], "sq")).join(""));
    const f = (n) => chip("fn", n, PLAIN[n] || n, "", `${n}: ${FN[n].h[1]}`, "fn t-" + tone({ k: "fn", name: n })), own = H.mine().filter((d) => FN[d.name] && hit(d.name, d.h) && !(fn && fn.name === d.name)); box("Mine", own.map((d) => f(d.name)).join(""));
    if (!Q) box("Most used", MOST.filter((n) => FN[n]).map(f).join("")); const rest = Object.keys(FN).filter((n) => !FN[n].own && FN[n].h && (Q ? hit(n, PLAIN[n], FN[n].h[1]) : 1)).sort();
    if (Q) box("Functions", rest.slice(0, 40).map(f).join("")); else out.push(`<details class="fb-g"><summary>All ${rest.length} functions</summary>${F.CATS.map((c) => `<h4>${c}</h4>${rest.filter((n) => FN[n].c === c).map((n) => f(n)).join("")}`).join("")}</details>`);
    const p = $(".fb-pal"), top = p.scrollTop, open = p.querySelector("details[open]"); p.innerHTML = out.join("") || '<p class="fb-dim">Nothing with that word.</p>'; if (open && p.querySelector("details")) p.querySelector("details").open = true; p.scrollTop = top;
  }
  function config() {
    const b = sel && (sel.on || (sel.b && kids(sel.b)[sel.i]) || null), h = sel && !b && sel.b && sel.b.k === "fn" ? sel : null, d = $(".fb-cfg"); let o = "";
    if (fn) o += `<section class="fb-fn"><h4>Your function</h4><label>Name<input data-fn="name" value="${esc(fn.name)}" placeholder="PROFIT" spellcheck="false"></label><label>What it does<input data-fn="h" value="${esc(fn.h || "")}" placeholder="What is left after the cost"></label>
      <h4>Its inputs</h4>${fn.args.map((a, i) => `<div class="fb-arg"><input data-an="${i}" value="${esc(a.n)}" aria-label="Name of the input" spellcheck="false"><input data-at="${i}" value="${esc(a.try || "")}" placeholder="try: B2 or 100" aria-label="A value to try" title="A cell or a value to try it with"><input data-ad="${i}" value="${esc(a.d || "")}" placeholder="if left out" aria-label="Used when it is left out" title="Used when this input is left out"><button type="button" data-ax="${i}" title="Take this input away"><i class="bi bi-x-lg"></i></button></div>`).join("") || '<p class="fb-dim">None yet. Pull “New input” from the left.</p>'}
      <label class="ck"><input type="checkbox" data-fn="shared" ${fn.shared ? "checked" : ""}> Everybody on this box may use it</label></section>`;
    if (b) {
      const s = spot(b), up = s && s.b; o += `<section><h4>${esc(b.k === "fn" ? `${PLAIN[b.name] || b.name}` : { op: "A calculation", ref: "Cells", name: "An input", num: "A number", pct: "A percentage", str: "A text", bool: "Yes or no", neg: "Minus", raw: "A part" }[b.k])}</h4>`;
      if (b.k === "fn" && FN[b.name]) { const own = FN[b.name].own; o += `<p>${esc(FN[b.name].h[1])}</p><code>${esc(own ? own.f : FN[b.name].h[2] || "")}</code>`; }
      if (b.k === "op") o += `<p>${esc(say(b))}</p>`;
      if (b.k === "ref") { const g = F.range(b.x.replace(/\$/g, "")), c = g && !b.x.includes("!") && g.c1 === g.c2 && table.cols.some((k) => k.c === g.c1) ? g.c1 : null, one = c !== null ? F.colName(c) + (rowNow() + 1) : ""; o += (c !== null ? `<div class="fb-pick">${[[one, "The cell of this row", "Moves down with every row"], [refOf(c, 1), "The whole column", `${table.r2 - table.r1 + 1} rows`], [`$${F.colName(c)}$${rowNow() + 1}`, "Always this one cell", "Stays when you fill down"]].map(([x, t, h2]) => `<button type="button" data-setref="${esc(x)}" class="${x === b.x ? "on" : ""}"><b>${t}</b><small>${esc(x.replace(/\$/g, ""))} · ${h2}</small></button>`).join("")}</div>` : "") + `<label>Address<input data-ref value="${esc(b.x)}" spellcheck="false"></label>`; }
      if (b.k === "num") o += `<p>${fn ? "" : "If this number may change one day, put it in a cell and use the cell here."}</p>`;
      o += `<div class="fb-acts">${kids(b).some(Boolean) ? `<button type="button" data-take="keep"><i class="bi bi-box-arrow-up"></i> Take the block away, keep what is in it</button>` : ""}<button type="button" data-take="all"><i class="bi bi-trash3"></i> Take it out</button>${up ? "" : ""}</div></section>`;
    } else if (h) o += `<section><h4>${esc(label(h.b.name, h.i))}</h4><p>${wide(h.b.name, h.i) ? "A whole column or some cells go here. Pull a column in." : isCrit(h.b.name, h.i) ? "What must be true: pull “Text” or “Number” in, then choose <b>is</b>, <b>is more than</b> and so on." : "Pull a column, a value or another block in, or tap one on the left."}</p><small class="fb-dim">${esc(FN[h.b.name] ? FN[h.b.name].h[0] : "")}</small></section>`;
    else if (!fn) o += `<section class="fb-how"><h4>How it works</h4><ol><li>Pull a block into the middle, or tap it.</li><li>Fill its empty places with columns, values or other blocks.</li><li>Every block shows its result. Red says what is wrong.</li></ol></section>`;
    if (d.innerHTML !== o) d.innerHTML = o;
  }
  function foot(typing) {
    const f = full(), miss = root ? holes(root).length : 0, v = root && !miss ? value(root) : undefined, e = F.isErr(v); if (!typing) { $("[data-text]").value = f; $("[data-bad]").textContent = ""; }
    $("[data-say]").innerHTML = root ? `<i class="bi bi-chat-square-quote"></i> ${esc((asked || say(root)).replace(/^./, (c) => c.toUpperCase()))}` : ""; $("[data-res]").innerHTML = !root ? "" : miss ? `<span class="need">${miss} empty place${miss === 1 ? "" : "s"}</span>` : `<b class="${e ? "bad" : ""}">${esc(shown(v))}</b>${e ? `<small>${esc(WHY[v.code] || "")}</small>` : ""}`;
    const go = $("[data-put]"), n = fillRows(); go.disabled = !root || miss; go.innerHTML = fn ? '<i class="bi bi-check2"></i> Save the function' : `<i class="bi bi-check2"></i> Put it into ${F.ref(at.c, at.r)}`; $("[data-fnbtn]").hidden = !!fn; $("[data-fnbtn]").disabled = !root || !!miss; $("[data-fill]").parentNode.hidden = !!fn || n < 1; $("[data-filln]").textContent = `and the ${n} row${n === 1 ? "" : "s"} below`; $("[data-to]").parentNode.hidden = !!fn;
    let t = ""; if (root && !miss && !fn && n > 0 && /[A-Z]{1,3}\d/.test(f.replace(/\$[A-Z]+\$\d+/g, ""))) { const rows = []; for (let k = 0; k <= Math.min(n, 4); k++) { const x = value(root, k), nm = table.cols.length ? F.format(H.val(table.cols[0].c, at.r + k), ((H.cell(table.cols[0].c, at.r + k) || {}).s || {}).fmt) : ""; rows.push(`<span class="${F.isErr(x) ? "bad" : ""}"><small>${esc(String(nm || "row " + (at.r + k + 1)).slice(0, 18))}</small>${esc(shown(x))}</span>`); } t = rows.join(""); }
    $("[data-rows]").innerHTML = t;
  }
  const fillRows = () => (!fn && at.r >= table.r1 && at.r < table.r2 ? table.r2 - at.r : 0);
  function draw(focus) {
    asked = focus === "keep" ? asked : ""; const c = $(".fb-can"); c.innerHTML = root ? `<div class="fb-root ${sel && sel.b === null && "i" in sel ? "on" : ""}" data-slot="root:0">${block(root, null, 0)}</div>` : `<div class="fb-root empty" data-slot="root:0"><i class="bi bi-puzzle"></i><b>${fn ? "What does your function work out?" : "What should this cell work out?"}</b><span>Pull a block in here, or tap one on the left. Or say it in words above.</span></div>`;
    palette(); config(); foot(); if (focus && sel && sel.on) { const i = c.querySelector(`[data-b="${sel.on.id}"] > input`); if (i) { i.focus(); i.select(); } }
  }
  /* only the numbers and frames: the field somebody is typing in stays as it is */
  function fresh() { each(root, (b) => { const n = W.querySelector(`[data-b="${b.id}"]`); if (!n) return; const v = value(b), o = n.querySelector(":scope > .h > output") || n.querySelector(":scope > em"); if (o) { o.textContent = shown(v); o.classList.toggle("bad", F.isErr(v)); } }); config(); foot(); }

  // ───────────────────────── pulling ─────────────────────────
  function down(e) {
    if (e.button || e.target.closest("input,select,textarea,.fb-more")) return; const p = e.target.closest("[data-p]"), b = !p && e.target.closest("[data-b]"); if (!p && !b) return; if (b || e.pointerType !== "touch") e.preventDefault();
    const x0 = e.clientX, y0 = e.clientY, src = p ? { d: { p: p.dataset.p, v: p.dataset.v } } : { b: byId(b.dataset.b) }, node = p || b; let ghost = null, over = null; if (document.activeElement && document.activeElement.blur && W.contains(document.activeElement)) document.activeElement.blur();
    const mv = (m) => {
      if (!ghost) { const dx = Math.abs(m.clientX - x0), dy = Math.abs(m.clientY - y0); if (Math.hypot(dx, dy) < 6) return; if (p && m.pointerType === "touch" && dy > dx) return end(); ghost = document.createElement("div"); ghost.className = "fb-ghost"; ghost.innerHTML = p ? `<div class="fb-p ${p.className.replace("fb-p", "")}">${p.innerHTML}</div>` : `<div class="fb-b t-${tone(src.b)}">${esc(say(src.b).slice(0, 60))}</div>`; document.body.appendChild(ghost); W.classList.add("pulling"); if (b) b.classList.add("lift"); }
      m.preventDefault(); ghost.style.transform = `translate(${m.clientX + 6}px,${m.clientY - 14}px)`; const el = document.elementFromPoint(m.clientX, m.clientY); let s = el && el.closest && el.closest(".fb-w [data-slot]"); if (!s && el && el.closest && el.closest(".fb-can")) s = W.querySelector(".fb-root");
      if (s && b && b.contains(s)) s = null; if (s !== over) { if (over) over.classList.remove("over"); over = s; if (over) over.classList.add("over"); } W.classList.toggle("bin", !!b && !!el && !!el.closest && !!el.closest(".fb-pal"));
    };
    const end = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", end); if (ghost) ghost.remove(); if (over) over.classList.remove("over"); if (b) b.classList.remove("lift"); W.classList.remove("pulling"); drag = null; };
    const up = () => {
      const moved = !!ghost, o = over, bin = W.classList.contains("bin"); end(); W.classList.remove("bin"); if (moved) last = performance.now();
      if (!moved) { if (src.b) { sel = { on: src.b }; draw("keep"); } return; } if (bin && src.b) return take(src.b); if (!o) return;
      const [i, k] = o.dataset.slot.split(":"), s = i === "root" ? { b: null, i: 0 } : { b: byId(i), i: +k }; if (src.b) drop(s, src.b, 1); else { const nb = make(src.d, s); if (nb) drop(s, nb); }
    };
    void node; document.addEventListener("pointermove", mv, { passive: false }); document.addEventListener("pointerup", up); document.addEventListener("pointercancel", end);
  }

  // ───────────────────────── words → formula ─────────────────────────
  async function words() {
    const i = $("[data-ask]"), b = $("[data-askgo]"), t = i.value.trim(); if (!t) return i.focus(); const now = b.innerHTML; b.disabled = true; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span>'; const st = $("[data-asksay]"); st.textContent = "Easy thinks…"; st.className = "";
    const T0 = !fn && window.OXWISH && OXWISH.table(H), w = T0 && OXWISH.read(t, T0);                 // simple wishes need no AI
    if (w) { snap(); root = blocks(F.parse(w.rows === "each" ? F.shift(w.f, 0, rowNow() - T0.r1) : w.f)); sel = null; draw(); asked = w.say || ""; foot(); st.textContent = "There it is. Change what you like."; b.disabled = false; b.innerHTML = now; return; }
    try {
      const cols = fn ? fn.args.map((a) => ({ name: a.n, cell: a.n, range: a.n, kind: "input", sample: a.try || a.d || "" })) : table.cols.map((c) => ({ name: c.name, cell: refOf(c.c), range: refOf(c.c, 1), kind: c.kind, sample: c.sample }));
      let d = await OX.api("/files/easy/formula/", { ask: t, columns: cols, at: fn ? "" : F.ref(at.c, at.r), now: full(), functions: H.mine().map((d) => ({ name: d.name, args: d.args, f: d.f, h: d.h })) });
      const job = d.job; for (let k = 0, miss = 0; W; k++) {
        if (d.status === "run") { await new Promise((r) => setTimeout(r, Math.min(900, 200 + k * 50))); try { d = await OX.api(`/files/easy/formula/${job}/`); } catch (e) { if (++miss > 4) throw e; continue; } } if (d.status === "run") continue; if (d.status === "fail") throw new Error(d.error);
        snap(); root = blocks(F.parse(d.formula)); sel = null; draw(); asked = d.say || ""; foot(); st.textContent = "There it is. Change what you like."; break;
      }
    } catch (e) { if (W) { st.textContent = e.message; st.className = "bad"; } }
    if (W) { b.disabled = false; b.innerHTML = now; }
  }

  // ───────────────────────── becoming a function, saving, putting in ─────────────────────────
  const slug = (s, used) => { let n = s.toLowerCase().normalize("NFD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 24) || "value"; if (/^\d/.test(n) || /^[a-z]{1,3}\d+$/.test(n)) n = "x_" + n; let m = n, k = 2; while (used.has(m)) m = n + "_" + k++; used.add(m); return m; };
  function toFn() {
    const used = new Set(), by = new Map(); snap(); each(root, (b) => { if (b.k !== "ref") return; if (!by.has(b.x)) { const n = colName(b.x); by.set(b.x, slug(n ? n + (/:/.test(b.x) && [...by.keys()].some((x) => colName(x) === n) ? "_all" : "") : "value", used)); } });
    each(root, (b) => { if (b.k === "ref") { const x = b.x; b.k = "name"; b.v = by.get(x); delete b.x; } }); fn = { name: "", h: "", args: [...by].map(([x, n]) => ({ n, h: "", d: "", try: x })), shared: false, from: 1 }; sel = null; draw(); const i = $("[data-fn=name]"); if (i) i.focus();
  }
  async function put() {
    if (!root || holes(root).length) return;
    if (!fn) {
      const to = F.range($("[data-to]").value.toUpperCase().replace(/\s/g, "")); if (!to) return OX.toast("Where should it go? Write a cell like E2.", "warn"); at = { c: to.c1, r: to.r1 }; const n = $("[data-fill]").checked ? fillRows() : 0, f = full(); H.snap(); for (let k = 0; k <= n; k++) H.setCell(at.c, at.r + k, F.shift(f, 0, k));
      H.changed(); H.selectRange({ c1: at.c, r1: at.r, c2: at.c, r2: at.r + n }); close(); return OX.toast(n ? `The formula is in ${n + 1} rows` : "The formula is in " + F.ref(at.c, at.r), "ok");
    }
    const b = $("[data-put]"); b.disabled = true;
    try {
      const r = await OX.api("/files/office/api/functions/", { name: fn.name, args: fn.args.map((a) => ({ n: a.n, h: a.h, d: a.d })), f: full(), h: fn.h, x: "", shared: fn.shared }), d = r.fn; H.keepFn(d, r.functions);
      const use = fn.from && fn.args.every((a) => a.try) ? `=${d.name}(${fn.args.map((a) => a.try).join(",")})` : ""; const keep = at, n = use && at.r >= table.r1 && at.r < table.r2 && /[A-Z]\d/.test(use) ? table.r2 - at.r : 0; close(); H.openSide("fx");
      if (use && (await OX.confirm(`${d.name} is saved`, `You find it under Functions › Mine, and it is suggested while you type. Put <code>${esc(use)}</code> into ${F.ref(keep.c, keep.r)}${n ? ` and the ${n} row${n === 1 ? "" : "s"} below` : ""} now?`, "Put it in"))) { H.snap(); for (let k = 0; k <= n; k++) H.setCell(keep.c, keep.r + k, F.shift(use, 0, k)); H.changed(); } else if (!use) OX.toast(`${esc(d.name)} is saved under Functions › Mine`, "ok");
    } catch (e) { b.disabled = false; OX.fail(e); }
  }

  // ───────────────────────── the window ─────────────────────────
  function close() { if (W) { W.remove(); W = null; root = sel = fn = null; H.back(); } }
  function open(o) {
    if (H.RO) return OX.toast("You can only view this spreadsheet."); o = o || {}; let f = o.formula || ""; if (S.edit) { const t = document.getElementById("xsEdit").value; at = { c: S.edit.c, r: S.edit.r }; if (t[0] === "=") f = f || t; H.cancelEdit(); } else at = null;
    if (W) close(); table = around(); const g = S.sel, multi = g.c1 !== g.c2 || g.r1 !== g.r2, filled = (c, r) => { const x = H.cell(c, r); return !!x && (x.v !== undefined || !!x.f); };
    if (!at) { at = { c: g.c1, r: g.r1 }; if (multi) { let any = false; for (let r = g.r1; r <= Math.min(g.r2, H.extent().r); r++) for (let c = g.c1; c <= Math.min(g.c2, H.extent().c); c++) any = any || filled(c, r); if (any) { at = g.c1 === g.c2 ? { c: g.c1, r: g.r2 + 1 } : { c: g.c2 + 1, r: Math.max(g.r1, table.r1) }; while (filled(at.c, at.r)) g.c1 === g.c2 ? at.r++ : at.c++; } } }
    const x = H.cell(at.c, at.r); if (!f && x && x.f && !o.fn) f = x.f; root = null; past = []; sel = null; q = ""; asked = ""; fn = null;
    if (o.fn) { fn = { name: o.fn.name, h: o.fn.h || "", shared: !!o.fn.shared, args: o.fn.args.map((a, i) => ({ n: a.n, h: a.h || "", d: a.d || "", try: a.d ? "" : String([100, 60, 12, 5][i] || 1) })) }; f = o.fn.f; }
    if (f) try { root = blocks(F.parse(f)); } catch (e) { OX.toast("I cannot read that formula: " + esc(e.message), "warn"); }
    W = document.createElement("div"); W.className = "fb-w"; W.setAttribute("role", "dialog"); W.setAttribute("aria-label", "Formula builder"); W.tabIndex = -1;
    W.innerHTML = `<header><i class="bi bi-puzzle"></i><b>Formula builder</b><form class="fb-ask"><i class="bi bi-stars"></i><input data-ask placeholder="Say it in words: the price less the cost, only where Status is Paid" aria-label="Say in words what the formula should do"><button type="submit" data-askgo>Build it</button></form><small data-asksay aria-live="polite"></small><button type="button" data-undo title="Undo (Ctrl+Z)"><i class="bi bi-arrow-counterclockwise"></i></button><button type="button" data-close title="Close (Esc)"><i class="bi bi-x-lg"></i></button></header>
      <main><aside class="fb-left"><input class="fb-q" type="search" placeholder="Find a block" aria-label="Find a block"><div class="fb-pal"></div><div class="fb-bin"><i class="bi bi-trash3"></i> Drop it here to take it out</div></aside><div class="fb-can"></div><aside class="fb-cfg"></aside></main>
      <footer><div class="fb-line"><span data-say></span><span class="fb-res" data-res></span></div><div class="fb-line"><input class="fb-text" data-text spellcheck="false" aria-label="The formula" placeholder="="><small data-bad></small></div><div class="fb-rows" data-rows></div>
      <div class="fb-line end"><label>Into <input data-to value="${F.ref(at.c, at.r)}" size="6" spellcheck="false" aria-label="Into which cell"></label><label><input type="checkbox" data-fill ${fillRows() ? "checked" : ""}> <span data-filln></span></label><span class="sp"></span><button type="button" class="btn btn-light btn-sm" data-fnbtn title="Give it a name and use it like SUM"><i class="bi bi-bookmark-star"></i> Save as my function</button><button type="button" class="btn btn-primary btn-sm" data-put></button></div></footer>`;
    document.body.appendChild(W); $(".fb-ask").hidden = OX.guest() ? true : false;
    W.addEventListener("pointerdown", down);
    W.addEventListener("keydown", (e) => { e.stopPropagation(); const typing = /INPUT|SELECT/.test(e.target.tagName); if (e.key === "Escape") { e.preventDefault(); if (typing && e.target.value && e.target.closest(".fb-ask,.fb-left")) return e.target.blur(); close(); } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !typing) { e.preventDefault(); undo(); } else if ((e.key === "Delete" || e.key === "Backspace") && !typing && sel && sel.on) { e.preventDefault(); take(sel.on); } else if (e.key === "Enter" && e.target.dataset && "text" in e.target.dataset) { e.preventDefault(); if (!$("[data-put]").disabled) put(); } });
    ["copy", "cut", "paste"].forEach((k) => W.addEventListener(k, (e) => e.stopPropagation()));
    $(".fb-ask").onsubmit = (e) => { e.preventDefault(); words(); }; $(".fb-q").oninput = (e) => { q = e.target.value; palette(); };
    W.addEventListener("click", (e) => {
      if (performance.now() - last < 120) return; const b = e.target.closest("button"), d = b ? b.dataset : {};
      if ("close" in d) return close(); if ("undo" in d) return undo(); if (d.p) return tap({ p: d.p, v: d.v }); if ("put" in d) return put(); if ("fnbtn" in d) return toFn();
      if ("addin" in d) { snap(); const used = new Set(fn.args.map((a) => a.n)); const n = slug("input", used); fn.args.push({ n, h: "", d: "", try: "1" }); draw(); const i = $$("[data-an]").pop(); if (i) { i.focus(); i.select(); } return; }
      if (d.ax !== undefined) { const a = fn.args[+d.ax]; let busy = false; each(root, (x) => { if (x.k === "name" && x.v.toLowerCase() === a.n.toLowerCase()) busy = true; }); if (busy) return OX.toast("The blocks still use this input. Take it out there first.", "warn"); snap(); fn.args.splice(+d.ax, 1); return draw(); }
      if (d.more) { const x = byId(d.more); snap(); for (let k = 0; k < +(d.n || 1); k++) x.args.push(null); sel = { b: x, i: x.args.length - +(d.n || 1) }; return draw(); }
      if (d.setref) { snap(); sel.on.x = d.setref; return draw(); } if (d.take) return take(sel.on || get(sel), d.take === "keep");
      const h = e.target.closest(".fb-hole"); if (h) { const [i, k] = h.parentNode.dataset.slot.split(":"); sel = { b: byId(i), i: +k }; return draw("keep"); }
    });
    W.addEventListener("input", (e) => {
      const t = e.target, d = t.dataset, b = d.lit && byId(d.lit);
      if (b) { asked = ""; if (b.k === "str") { const s = W.querySelector(`[data-sign="${b.id}"]`); b.v = (s ? s.value : "") + t.value; } else { const n = parseFloat(t.value.replace(/,/g, "")); b.v = Number.isFinite(n) ? n : 0; } t.size = Math.max(b.k === "str" ? 6 : 3, t.value.length + 1); return fresh(); }
      if ("text" in d) { try { const r = t.value.trim() ? blocks(F.parse(t.value.trim())) : null; root = r; sel = null; asked = ""; $("[data-bad]").textContent = ""; $(".fb-can").innerHTML = root ? `<div class="fb-root" data-slot="root:0">${block(root, null, 0)}</div>` : ""; config(); foot(true); } catch (x) { $("[data-bad]").textContent = x.message; } return; }
      if (d.fn && t.type !== "checkbox") fn[d.fn] = d.fn === "name" ? t.value.toUpperCase().replace(/[^A-Z0-9_]+/g, "_") : t.value; if (d.fn === "name") { const p = t.selectionStart; t.value = fn.name; t.setSelectionRange(p, p); } if (d.at !== undefined) { fn.args[+d.at].try = t.value; freshOnly(); } if (d.ad !== undefined) { fn.args[+d.ad].d = t.value; freshOnly(); }
      if ("to" in d) { const g2 = F.range(t.value.toUpperCase()); if (g2) { at = { c: g2.c1, r: g2.r1 }; foot(); } }
    });
    const freshOnly = () => { each(root, (b) => { const n = W.querySelector(`[data-b="${b.id}"]`), v = value(b), o2 = n && (n.querySelector(":scope > .h > output") || n.querySelector(":scope > em")); if (o2) { o2.textContent = shown(v); o2.classList.toggle("bad", F.isErr(v)); } }); foot(); };
    W.addEventListener("change", (e) => {
      const t = e.target, d = t.dataset; if (d.op) { snap(); byId(d.op).op = t.value; return draw(); } if (d.sign) { const b = byId(d.sign); snap(); b.v = t.value + b.v.replace(/^(<=|>=|<>|<|>|=)/, ""); return draw(); } if (d.bool) { byId(d.bool).v = !!t.value; return draw(); } if (d.fn === "shared") fn.shared = t.checked; if ("fill" in d) return foot();
      if (d.an !== undefined) { const a = fn.args[+d.an], old = a.n, used = new Set(fn.args.filter((y) => y !== a).map((y) => y.n)); snap(); a.n = slug(t.value || "value", used); each(root, (b) => { if (b.k === "name" && b.v.toLowerCase() === old.toLowerCase()) b.v = a.n; }); return draw(); }
      if ("ref" in d) { try { const r = F.parse("=" + t.value.trim().toUpperCase().replace(/^([^!]+)!/, () => /^([^!]+)!/.exec(t.value.trim())[0])); if (!r.x) throw 0; snap(); sel.on.x = r.x; draw(); } catch (x) { OX.toast("Write an address like B2 or B2:B20", "warn"); } }
    });
    draw(); W.focus({ preventScroll: true });
  }
  window.OXBUILD = { open, close };
})();
