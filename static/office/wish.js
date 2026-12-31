/* A formula from plain words, at once (window.OXWISH): no AI, no request to the box, a few thousandths of a second.

   read(text, table) → {f, rows, to, head, fmt, say, alts} or null. It answers only when it understood every part of the wish;
   with a word it does not know it says nothing, and Easy's AI thinks about it (apps/beside/words.py).

   table   {r0: row of the headings or -1, r1, r2: the rows of data, cols: [{c, name, kind: number date time text yesno empty, vals}],
            pick: the marked columns, at: {c, r} the marked cell, free: the first empty column}
   f       the formula as it stands in row r1 (rows: "each") or the one formula ("one"), with the signs of Sheets: =E3-D3+1 */
(function () {
  "use strict";
  const F = window.OXF, L = (c) => F.colName(c);
  const DAY = /\b(?:day|date|from|until|till|start|begin|end|arriv|depart|check ?in|check ?out|due|birth|dob|born|hired|joined|return|expir|deadline|when)/i, CLOCK = /\b(?:clock|time|hour)\b/i;
  const FIRST = /\b(?:first|start|begin|from|arriv|check ?in|clock ?in|time ?in|hired|joined|open|in$)/i, LAST = /\b(?:last|end|until|till|to\b|depart|check ?out|clock ?out|time ?out|return|close|left|finish|out$)/i;
  const AWAY = /\b(?:leave|away|off|holiday|vacation|sick|absen|trip|travel|event|first|last)\b/i;
  const MONEY = /price|cost|amount|total|salary|wage|pay|fee|value|sales|revenue|income|expense|budget|balance|discount|tax|vat|profit/i;
  // words that say nothing about what to work out
  const FILL = new Set(("a an the i we you me my our it its is are be was were been will would should could can may that which this these those of to for in on at by into onto and then as so just please easy kindly want need like know now see get have has had give show tell find calculate compute work out make write put add create build formula formulas result results answer value values number numbers no amount each every all row rows line lines cell cells column columns col person people one from with using use do does did how many much what between them their there here also new total taken take used spent marked selected data table sheet field name called his her he she they than up down below under beside next right after per").split(" "));
  const norm = (s) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[“”„]/g, '"').replace(/[‘’]/g, "'");
  const stem = (w) => (w.length > 4 ? w.replace(/(?:ies)$/, "y").replace(/(?:ing|ed|es|s)$/, "") : w.length > 3 ? w.replace(/s$/, "") : w);
  const toks = (s) => norm(s).replace(/[^a-z0-9% ]+/g, " ").split(/\s+/).filter(Boolean);
  const near = (a, b) => { if (a === b) return true; if (a.length < 5 || b.length < 5 || Math.abs(a.length - b.length) > 1) return false; let i = 0, j = 0, d = 0; while (i < a.length && j < b.length) { if (a[i] === b[j]) { i++; j++; continue; } if (++d > 1) return false; if (a[i] === b[j + 1] && a[i + 1] === b[j]) { i += 2; j += 2; } else if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; } } return d + (a.length - i) + (b.length - j) <= 1; };
  const lit = (v) => (/^-?\d+(\.\d+)?$/.test(v) ? v : `"${String(v).replace(/"/g, '""')}"`);

  /* ── the columns that are named: “column D”, D2, or words of a heading. Each becomes §n§ in the text ── */
  function columns(s, T) {
    const found = [], use = (c, how) => { let i = found.findIndex((x) => x.c === c); if (i < 0) i = found.push({ c, how }) - 1; return ` §${i}§ `; };
    const has = (c) => T.cols.some((x) => x.c === c);
    s = s.replace(/\bcol(?:umn)?s? ([a-z]{1,2})((?:\s*(?:,|and|&|to|-|minus|plus|times|x|\*|\+|\/)\s*(?:col(?:umn)? )?[a-z]\b)+)/g, (m, a, more) => `column ${a}` + more.replace(/(^|[^a-z])(?:col(?:umn)? )?([a-z])\b/g, "$1column $2"));
    s = s.replace(/(^|[^a-z0-9§])([a-z])(\s*(?:[-+*/]|and|to|minus|plus|times|x|less|over|divided by|multiplied by)\s*)([a-z])(?![a-z0-9])/g, (m, a, x, op, y) => (x !== y && has(F.colIndex(x)) && has(F.colIndex(y)) ? `${a}column ${x}${op}column ${y}` : m));
    s = s.replace(/\bcol(?:umn)? \$?([a-z]{1,2})\b/g, (m, a) => (has(F.colIndex(a)) ? use(F.colIndex(a), "letter") : m)).replace(/\b\$?([a-z]{1,2})\$?(\d{1,6})\b/g, (m, a, n) => (has(F.colIndex(a)) && +n - 1 >= T.r1 && +n - 1 <= T.r2 ? use(F.colIndex(a), "letter") : m));
    // headings: the longest first, all of their words together; then a single telling word that only one heading has
    const H = T.cols.filter((x) => x.name).map((x) => ({ c: x.c, w: toks(x.name).filter((w) => !/^(the|a|an|of|is|your|you|if|are|and|or)$/.test(w)) })).filter((x) => x.w.length);
    H.sort((a, b) => b.w.length - a.w.length || b.w.join().length - a.w.join().length);
    for (const h of H) { const rx = new RegExp(`(^|[^§\\w])(?:the )?(${h.w.map((w) => stem(w).replace(/[^a-z0-9]/g, ".") + "\\w{0,3}").join("[^a-z0-9§]+(?:(?:the|a|of|and)\\s+)?")})(?![\\w§])`, "g"); if (h.w.length === 1 && FILL.has(h.w[0]) && !/^(number|amount|total|value|name|result)$/.test(h.w[0])) continue; s = s.replace(rx, (m, a) => a + use(h.c, "name")); }
    const once = (w) => { const m = H.filter((h) => h.w.some((x) => near(stem(x), stem(w)))); return m.length === 1 && !found.some((f) => f.c === m[0].c && f.how === "name") ? m[0].c : -1; };
    s = s.replace(/[a-z]{4,}/g, (w, i, all) => { if (all[i - 1] === "§" || FILL.has(w) || KNOW.has(w) || KNOW.has(stem(w))) return w; if (T.cols.some((k) => k.kind === "text" && k.vals.some((v) => norm(String(v)).trim() === w))) return w; const c = once(w); return c < 0 ? w : use(c, "word"); });
    s = s.replace(/\s+/g, " ").trim(); const seq = []; s = s.replace(/§(\d+)§/g, (m, i) => { if (!seq.includes(+i)) seq.push(+i); return `§${seq.indexOf(+i)}§`; });      // in the order they are said
    return { s, found: seq.map((i) => found[i]) };
  }
  // words of the wish itself: never taken for a part of a heading
  const KNOW = new Set("days day nights night weeks week months month years year hours hour minutes minute long duration length working work weekday weekdays weekend weekends today since until left remain remaining overdue late age old sum average mean median highest largest biggest maximum lowest smallest minimum count percent percentage share rank position running cumulative difference minus less plus times multiply multiplied divide divided where when with only equal equals more greater above over below under than least most otherwise else join combine full first last there without excluding include including both counting birth born today's days' round rounded".split(" "));

  // ── where the result goes ──
  function target(s, T) {
    let to = null, m;
    const say = "(?:(?:and )?(?:(?:the |its |this )?(?:results?|answers?|total|totals?|it|this|that|them|value)\\s+)?(?:(?:should|must|has to|will|to)\\s+)?(?:(?:be|go|come|stand|appear|show)\\s+)?(?:(?:put|written?|placed?|shown?|entered|saved|displayed)\\s+)?(?:(?:the |its )?(?:results?|answers?|it|this|that|them|total)\\s+)?)?";
    const rx = new RegExp(`[,;.]?\\s*${say}\\b(?:in|on|into|onto|to|at|inside)\\s+(?:the )?(?:(?:col(?:umn)?s?|cells?)\\s+([a-z]{1,2})(\\d{1,6})?|([a-z]{1,2})(\\d{1,6})|(h|[b-z])(?=\\s*$|[,.]))(?![a-z0-9])`, "i");
    if ((m = rx.exec(s))) { const c = F.colIndex(m[1] || m[3] || m[5]), n = m[2] || m[4], known = T.cols.some((x) => x.c === c && !/^empty$/.test(x.kind)); if (!(known && !/result|answer|put|write|written|place/.test(m[0]))) { to = { c, r: n ? +n - 1 : null }; s = s.slice(0, m.index) + " " + s.slice(m.index + m[0].length); } }
    return { s: s.trim(), to };
  }

  function read(text, T) {
    if (!T || !T.cols.length || text.length > 260) return null;
    let s0 = norm(text).replace(/\bi want to (?:now|no)\b/g, "i want to know").replace(/\s+/g, " ").replace(/[.!?]+\s*$/, ""), t = target(s0, T);
    if (/\b(?:colou?r|highlight|chart|graph|sort|translate|explain|why|delete|remove|replace|bold|filter|mistake|holidays? list|lookup|look up|except|unless|formula for)\b/.test(t.s.replace(/\bformula for\b/, ""))) return null;
    t.s = t.s.replace(/\b(?:formula|calculation) (?:for|to|that)\b/g, " ");
    const { s, found } = columns(t.s, T), C = found.map((x) => T.cols.find((k) => k.c === x.c)), pick = T.pick.map((c) => T.cols.find((k) => k.c === c)).filter(Boolean);
    const cx = { s, C, pick, T, two: C.length ? C : pick };
    for (const k of RULES) { const r = k(cx); if (r) { const o = finish(r, t.to, T); if (o) return o; } }
    return null;
  }
  /* every word must be known: the ones a rule used (as patterns), columns, and words that say nothing */
  const clear = (s, ...used) => { let x = s; for (const u of used) x = x.replace(u, " "); return !toks(x.replace(/§\d+§/g, " ")).some((w) => !FILL.has(w)); };
  const cell = (k, T) => L(k.c) + (T.r1 + 1), full = (k, T) => `${L(k.c)}$${T.r1 + 1}:${L(k.c)}$${Math.max(T.r2, T.r1) + 1}`;
  const nm = (k) => (k.name ? `“${k.name}”` : `column ${L(k.c)}`), some = (k) => k.name || `column ${L(k.c)}`;
  const isDate = (k) => k.kind === "date" || k.kind === "empty" && DAY.test(k.name || ""), isNum = (k) => k.kind === "number" || k.kind === "empty" && !DAY.test(k.name || "");
  const guard = (ks, T, x) => (ks.length === 1 ? `=IF(${cell(ks[0], T)}="","",${x})` : `=IF(OR(${ks.map((k) => cell(k, T) + '=""').join(",")}),"",${x})`);
  const each = (ks, x, T, o) => Object.assign({ rows: "each", f: guard(ks, T, x) }, o);
  function order(a, b) { const na = a.name || "", nb = b.name || ""; const sa = (FIRST.test(na) ? 1 : 0) - (LAST.test(na) ? 1 : 0), sb = (FIRST.test(nb) ? 1 : 0) - (LAST.test(nb) ? 1 : 0); return sa < sb || sa === sb && a.c > b.c ? [b, a] : [a, b]; }

  // ── days, hours and age ──
  function span({ s, C, pick, T }) {
    const W = /\b(?:how long|count|days?|nights?|weeks?|months?|years?|hours?|minutes?|duration|length|working|work|business|week ?days?|week ?ends?|without|excluding|not counting|include|including|counting|both|long|difference|passed|gone|stay(?:ed)?|leave|away|off|holidays?|vacation|sick|absent|absence|lasts?|worked|first|last|start|end|dates?|inclusive|there|time)\b/g;
    const m = /\b(?:how long|days?|nights?|weeks?|months?|years?|hours?|minutes?|duration|length)\b/.exec(s); if (!m || /\b(?:today|since|until|left|remain|overdue|late|age|old|birth|sum|average|total days)\b/.test(s) || !clear(s, W)) return null;
    let D = C.filter(isDate); const timed = (k) => k.kind === "time" || k.kind === "empty" && CLOCK.test(k.name || "");
    if (/\bhours?|minutes?\b/.test(s)) {
      let H = C.filter((k) => timed(k) || isDate(k)); if (H.length < 2) H = pick.filter((k) => timed(k) || isDate(k)); if (H.length < 2) H = T.cols.filter(timed); if (H.length !== 2) return null; const [a, b] = order(H[0], H[1]), min = /minute/.test(s), x = H.every(timed) ? `MOD(${cell(b, T)}-${cell(a, T)},1)` : `(${cell(b, T)}-${cell(a, T)})`;
      return each([a, b], `ROUND(${x}*${min ? 1440 : 24},${min ? 0 : 2})`, T, { head: min ? "Minutes" : "Hours", fmt: min ? "0" : "0.00", say: `${min ? "Minutes" : "Hours"} from ${nm(a)} to ${nm(b)}` });
    }
    if (D.length < 2) D = pick.filter(isDate); if (D.length < 2) D = T.cols.filter(isDate); if (D.length > 2) { const a = D.filter((k) => FIRST.test(k.name || "")), b = D.filter((k) => LAST.test(k.name || "") && !a.includes(k)); if (a.length === 1 && b.length === 1) D = [a[0], b[0]]; } if (D.length !== 2) return null;
    const [a, b] = order(D[0], D[1]), A = cell(a, T), B = cell(b, T), g = (x) => guard([a, b], T, x), from = `from ${nm(a)} to ${nm(b)}`;
    if (/\bnights?\b/.test(s)) return { rows: "each", f: g(`${B}-${A}`), head: "Nights", fmt: "0", say: `Nights ${from}` };
    if (/\b(?:months?|years?)\b/.test(s) && !/\bdays?\b/.test(s)) { const y = /year/.test(s); return { rows: "each", f: g(`DATEDIF(${A},${B},"${y ? "Y" : "M"}")`), head: y ? "Years" : "Months", fmt: "0", say: `Full ${y ? "years" : "months"} ${from}` }; }
    const away = AWAY.test(s) || AWAY.test(`${a.name || ""} ${b.name || ""}`), work = /\b(?:working|work|business|week ?days?)\b/.test(s) || /\b(?:without|excluding|not counting|no) (?:the )?week ?ends?\b/.test(s);
    if (/\bweeks?\b/.test(s) && !/\bdays?|week ?(?:day|end)/.test(s)) return { rows: "each", f: g(`ROUND((${B}-${A}${away ? "+1" : ""})/7,1)`), head: "Weeks", fmt: "0.0", say: `Weeks ${from}` };
    const both = { l: "Both days count", f: g(`${B}-${A}+1`), head: away ? "Days away" : "Days", say: `Days ${from}, both days counted` }, plain = { l: "Without the last day", f: g(`${B}-${A}`), head: "Days", say: `Days ${from}, the last day not counted` }, wk = { l: "Only Monday to Friday", f: g(`NETWORKDAYS(${A},${B})`), head: "Working days", say: `Working days ${from}, Monday to Friday` };
    const main = work ? wk : away || /both|including|inclusive|include/.test(s) ? both : plain; return { rows: "each", f: main.f, say: main.say, head: main.head, l: main.l, fmt: "0", alts: [both, plain, wk].filter((x) => x !== main) };
  }
  function clock({ s, C, pick, T }) {
    const old = /\b(?:age|how old|years old)\b/.test(s), left = /\b(?:until|left|remain(?:ing)?|to go|before)\b/.test(s), since = /\b(?:since|ago|passed|overdue|late|old)\b/.test(s); if (!old && !left && !since) return null;
    if (!clear(s, /\b(?:age|old|years?|days?|today|until|left|remain(?:ing)?|to go|before|since|ago|passed|overdue|late|date|birth|born|dob|full|deadline|due)\b/g)) return null;
    let D = C.filter(isDate); if (D.length !== 1) D = pick.filter(isDate); if (D.length !== 1) D = T.cols.filter((k) => isDate(k) && (old ? /birth|dob|born/i.test(k.name || "") : true)); if (D.length !== 1) return null; const a = D[0], A = cell(a, T);
    if (old && !/days?/.test(s)) return each([a], `DATEDIF(${A},TODAY(),"Y")`, T, { head: "Age", fmt: "0", say: `Full years from ${nm(a)} until today` });
    if (left) return each([a], `${A}-TODAY()`, T, { head: "Days left", fmt: "0", say: `Days from today until ${nm(a)}` });
    return /overdue|late/.test(s) ? each([a], `MAX(0,TODAY()-${A})`, T, { head: "Days late", fmt: "0", say: `Days since ${nm(a)} has passed; 0 before that` }) : each([a], `TODAY()-${A}`, T, { head: "Days since", fmt: "0", say: `Days from ${nm(a)} until today` });
  }

  // ── one number for a whole column, also “where …” ──
  const AGG = [[/\b(?:sum|total|altogether|add up|adds? together)\b/, "SUM", "Total"], [/\b(?:average|mean|avg)\b/, "AVERAGE", "Average"], [/\bmedian\b/, "MEDIAN", "Middle"], [/\b(?:highest|largest|biggest|maximum|max|most expensive)\b/, "MAX", "Largest"], [/\b(?:lowest|smallest|minimum|min|cheapest)\b/, "MIN", "Smallest"], [/\b(?:how many|count|number of|no of)\b/, "COUNT", "Count"]];
  const CMP = [[/(?:is |are |being )?(?:greater|more|higher|larger|bigger|above|over|after)(?: than)?|>(?!=)/, ">"], [/(?:is |are |being )?(?:less|lower|smaller|fewer|below|under|before)(?: than)?|<(?![=>])/, "<"], [/(?:is |are )?at least|>=/, ">="], [/(?:is |are )?at most|<=/, "<="], [/(?:is |are )?not(?: equal to)?|isn't|<>|!=/, "<>"], [/(?:is |are )?(?:equals?(?: to)?|=)|is|are|was/, "="]];
  /* “§1§ is paid”, “§1§ > 500” → {k, crit, words} */
  function where(q, cx) {
    q = q.trim(); let m = /^§(\d+)§\s*(.*)$/.exec(q);
    if (m) for (const [rx, op] of CMP) { const x = new RegExp(`^(?:${rx.source})\\s+(.+)$`).exec(m[2]) || (/^[<>=!]/.test(m[2]) ? new RegExp(`^(?:${rx.source})\\s*(.+)$`).exec(m[2]) : null); if (!x) continue; const v = value(x[x.length - 1], cx.C[+m[1]]); return v === null ? null : { k: cx.C[+m[1]], op, v }; }
    // only the value: “paid”, “from Banjul”. It must stand in exactly one column
    const w = (m ? m[2] : q).replace(/^(?:(?:who|that|which|they|it) )?(?:is|are|was|were|from|in|of|with|have|has|marked|status|the) /, "").replace(/§\d+§/g, "").trim(); if (!w) return null; const K = (m ? [cx.C[+m[1]]] : cx.T.cols).filter((k) => k && k.kind === "text" && k.vals.some((v) => norm(String(v)).trim() === w)); if (K.length !== 1) return null; return { k: K[0], op: "=", v: K[0].vals.find((v) => norm(String(v)).trim() === w) };
  }
  function value(t, k) { t = t.trim().replace(/^(?:the |a |an )/, "").replace(/^["'](.*)["']$/, "$1"); if (!t || /§/.test(t)) return null; const n = t.replace(/(?:gmd|d|usd|\$|€|£|dalasis?|,|\s)/g, ""); if (/^-?\d+(\.\d+)?%?$/.test(n)) return n.endsWith("%") ? String(+n.slice(0, -1) / 100) : n; if (t === "empty" || t === "blank") return ""; if (t === "today") return "TODAY()"; const v = k && k.vals.find((x) => norm(String(x)).trim() === t); if (v !== undefined && v !== null) return String(v); return /^[a-z][a-z -]{0,24}$/.test(t) && k && k.kind === "text" && !k.vals.length ? t : null; }
  const crit = (w) => (w.v === "TODAY()" ? `"${w.op}"&TODAY()` : w.op === "=" ? (w.v === "" ? '""' : lit(w.v)) : `"${w.op}${String(w.v).replace(/"/g, '""')}"`), said = (w) => `${nm(w.k)} ${{ "=": "is", "<>": "is not", ">": "is more than", "<": "is less than", ">=": "is at least", "<=": "is at most" }[w.op]} ${w.v === "TODAY()" ? "today" : w.v === "" ? "empty" : w.v}`;
  function whole(cx) {
    const { s, T, pick } = cx; if (/\b(?:each|every|per) (?:row|line|person|one)\b|\brunning|cumulative|\bpercent|%|\brank\b/.test(s)) return null;
    const a = AGG.find((x) => x[0].test(s)); if (!a) return null; let [head, ...tail] = s.split(/\b(?:where|when|whose|only (?:if|for|when|where)|if|for which|with)\b/); let cond = tail.join(" ").trim(); if (tail.length > 1) return null;
    const cnt = a[1] === "COUNT"; if (!cond && cnt) { const m = /\b(?:how many|count|number of|no of)\b(?: (?:of|the|rows?|people|are|is|there))*\s+(.+)$/.exec(s); if (m && where(m[1], cx)) { cond = m[1]; head = s.slice(0, m.index) + " count "; } }
    if (!cond) { const m = /^(.*§\d+§)\s+(?:for|from|in|of)\s+([^§]+)$/.exec(head.trim()); if (m && where(m[2], cx)) { head = m[1]; cond = m[2]; } }
    const conds = cond ? cond.split(/\s+and\s+(?=§)/).map((q) => where(q, cx)) : []; if (conds.some((x) => !x)) return null; if (!clear(head, a[0], /\b(?:where|only|rows?|people|entries|overall|whole)\b/g)) return null;
    const used = [...head.matchAll(/§(\d+)§/g)].map((m) => cx.C[+m[1]]), num = used.filter(isNum); let k = num.length === 1 ? num[0] : null; if (!k && !used.length) { const p = pick.filter((x) => x.kind === "number"); if (p.length === 1) k = p[0]; else if (!cnt || !conds.length) { const n = T.cols.filter((x) => x.kind === "number"); if (n.length === 1 && !cnt) k = n[0]; } }
    if (cnt && !conds.length) { k = used[0] || pick[0]; if (!k || used.length > 1) return null; return { rows: "one", k, f: `=COUNTA(${full(k, T)})`, head: "Count", fmt: "0", say: `How many cells of ${nm(k)} are filled` }; }
    if (cnt) { const p = conds.map((w) => `${full(w.k, T)},${crit(w)}`).join(","); return { rows: "one", k: conds[0].k, f: conds.length > 1 ? `=COUNTIFS(${p})` : `=COUNTIF(${p})`, head: "Count", fmt: "0", say: `How many rows where ${conds.map(said).join(" and ")}` }; }
    if (!k || used.length > 1 && num.length !== 1) return null; const R = full(k, T), o = { rows: "one", k, like: 1, head: `${a[2]}${conds.length === 1 && conds[0].op === "=" && conds[0].v ? ` (${conds[0].v})` : ""}` };
    if (!conds.length) return Object.assign(o, { f: `=${a[1]}(${R})`, say: `${a[2]} of ${nm(k)}` }); if (a[1] === "MEDIAN") return null;
    const p = conds.map((w) => `${full(w.k, T)},${crit(w)}`).join(","), one = conds.length === 1 && /SUM|AVERAGE/.test(a[1]); return Object.assign(o, { f: one ? `=${a[1]}IF(${p},${R})` : `=${a[1]}IFS(${R},${p})`, say: `${a[2]} of ${nm(k)} where ${conds.map(said).join(" and ")}` });
  }

  // ── in every row: a × b, a − b, percent, share, rank, running total, joined words, if ──
  const opOf = (w) => (/^(?:x|\*|times|multipl)/.test(w) ? "*" : /^(?:-|minus|less|without|take away|subtract)/.test(w) ? "-" : /^(?:\/|÷|divided?|per|over)/.test(w) ? "/" : "+");
  function rowwise(cx) {
    const { s, T, C, pick } = cx; let m; const R = (ks, x, o) => each(ks, x, T, o), N = (k) => k && isNum(k), money = (...k) => (k.find((x) => MONEY.test(x.name || "")) || k[0]);
    // 10% of the price · price plus 15% · price less 5%
    if ((m = /(\d+(?:\.\d+)?) ?(?:%|percent) (?:(?:vat|tax|commission|discount|tip|fee|bonus|deposit|interest) )?(?:of |from |on |to )?(?:the )?§(\d+)§/.exec(s)) && C.length === 1 && N(C[+m[2]]) && clear(s.replace(m[0], " "), /\b(?:tax|vat|commission|discount|tip|fee|bonus|deposit|interest|plus|add(?:ed)?|with|less|minus|off|without|deduct|take|taken|away)\b/g)) {
      const k = C[+m[2]], A = cell(k, T), v = +m[1], rest = s.replace(m[0], " "), less = /\b(?:less|minus|off|deduct|discount(?:ed)?|take|taken)\b/.test(rest), plus = !less && /\b(?:plus|add|added|with)\b/.test(rest), part = { l: `Only the ${v}%`, f: guard([k], T, `${A}*${v}%`), say: `${v}% of ${nm(k)}` }, up = { l: `With the ${v}%`, f: guard([k], T, `${A}*(1+${v}%)`), say: `${nm(k)} plus ${v}%` }, down = { l: `Less ${v}%`, f: guard([k], T, `${A}*(1-${v}%)`), say: `${nm(k)} less ${v}%` }, x = less ? down : plus ? up : part; return { rows: "each", f: x.f, l: x.l, say: x.say, like: 1, k, head: /tax|vat/.test(s) && x === part ? "Tax" : /commission/.test(s) ? "Commission" : x === part ? `${v}%` : `${some(k)} ${x === up ? "+" : "−"} ${v}%`, alts: [part, up, down].filter((y) => y !== x) };
    }
    if ((m = /§(\d+)§ (plus|\+|with|and|less|minus|-) (\d+(?:\.\d+)?) ?(?:%|percent)/.exec(s)) && C.length === 1 && N(C[0]) && clear(s.replace(m[0], " "), /\b(?:tax|vat|commission|discount)\b/g)) { const k = C[0], neg = /less|minus|-/.test(m[2]); return R([k], `${cell(k, T)}*(1${neg ? "-" : "+"}${m[3]}%)`, { like: 1, k, head: `${some(k)} ${neg ? "−" : "+"} ${m[3]}%`, say: `${nm(k)} ${neg ? "less" : "plus"} ${m[3]}%` }); }
    const two = C.length === 2 ? C : !C.length && pick.length === 2 ? pick : null;
    // share of the total, rank, running total
    if (/\b(?:share|part|percent(?:age)?|%)\b.*\b(?:total|sum|whole|all)\b|\bshare\b/.test(s) && clear(s, /\b(?:share|part|percent(?:age)?|total|sum|whole|overall)\b|%/g)) { const k = C.length === 1 ? C[0] : !C.length && pick.length === 1 ? pick[0] : null; if (N(k)) return R([k], `${cell(k, T)}/SUM(${full(k, T).replace(/([A-Z]+)\$/g, "$$$1$$")})`, { head: "Share", fmt: "pct", say: `The part of all ${nm(k)} together` }); }
    if (/\b(?:rank|ranking|position|place)\b/.test(s) && clear(s, /\b(?:rank|ranking|position|place|highest|largest|first|best)\b/g)) { const k = C.length === 1 ? C[0] : !C.length && pick.length === 1 ? pick[0] : null; if (N(k)) return R([k], `RANK(${cell(k, T)},${full(k, T).replace(/([A-Z]+)\$/g, "$$$1$$")})`, { head: "Place", fmt: "0", say: `The place of ${nm(k)}: 1 is the largest` }); }
    if (/\b(?:running|cumulative)\b/.test(s) && clear(s, /\b(?:running|cumulative|total|sum|balance)\b/g)) { const k = C.length === 1 ? C[0] : !C.length && pick.length === 1 ? pick[0] : null; if (N(k)) return R([k], `SUM(${L(k.c)}$${T.r1 + 1}:${cell(k, T)})`, { like: 1, k, head: "Running total", say: `All of ${nm(k)} up to this row` }); }
    // if … then … otherwise …
    if ((m = /\bif (§.+?)(?:,| then| write| put| show| say| mark(?: it)?(?: as)?| call it)+ ["']?([a-z][a-z ]{0,24}|-?\d+(?:\.\d+)?)["']?,? (?:otherwise|else|if not|or else)(?: (?:write|put|show|say|it is))? ["']?([a-z][a-z ]{0,24}|-?\d+(?:\.\d+)?|nothing|empty)["']?$/.exec(s)) && clear(s.slice(0, m.index))) {
      const i = where(m[1], cx), P = (t) => { if (/^(?:nothing|empty|blank)$/.test(t.trim())) return '""'; t = t.trim(); return /^-?\d/.test(t) ? t : `"${t[0].toUpperCase()}${t.slice(1)}"`; }; if (i) return R([i.k], `IF(${cell(i.k, T)}${i.op}${i.v === "TODAY()" ? i.v : lit(i.v)},${P(m[2])},${P(m[3])})`, { head: "Result", say: `${P(m[2])} when ${said(i)}, otherwise ${P(m[3])}` });
    }
    // joined words
    if (/\b(?:join|combine|full name|together|merge|connect)\b/.test(s) && two && two.every((k) => k.kind === "text" || k.kind === "empty") && clear(s, /\b(?:join|combine|full|names?|together|merge|connect|space|first|last)\b/g)) return { rows: "each", f: `=TRIM(${two.map((k) => cell(k, T)).join('&" "&')})`, head: /name/i.test(two.map((k) => k.name).join()) ? "Full name" : "Together", say: `${nm(two[0])} and ${nm(two[1])} with a space between` };
    // a op b op c
    if (C.length >= 2 && (m = /§\d+§(?: (?:x|\*|times|multiplied (?:by|with)|minus|-|less|plus|\+|and|with|divided by|\/|over|per) (?:the )?§\d+§)+/.exec(s))) {
      const parts = m[0].split(/(§\d+§)/).map((x) => x.trim()).filter(Boolean), ks = [], ops = []; for (const p of parts) { const q = /^§(\d+)§$/.exec(p); if (q) ks.push(C[+q[1]]); else ops.push(p.replace(/ the$/, "")); }
      const left = s.replace(m[0], " "); if (/§/.test(left)) return null; let verb = /\bmultipl|\btimes|\bproduct\b/.test(left) ? "*" : /\bdivid|\bratio\b/.test(left) ? "/" : /\bsubtract|\bdifference|\bprofit|\bmargin/.test(left) ? "-" : null;
      if (ks.length === ops.length + 1 && new Set(ks).size === ks.length && clear(left, /\b(?:multipl\w*|times|product|divid\w*|ratio|subtract\w*|difference|profit|margin|sum|total|totals|add|plus|together|both|left|remain\w*|balance|cost)\b/g)) {
        const o = ops.map((w) => (/^(?:and|with)$/.test(w) ? verb || "+" : opOf(w))); const pct = /margin|percent/.test(left); if (ks.every((k) => k.kind === "date" || N(k)) && !pct) {
          if (verb === "-" && /\bsubtract\b/.test(left) && /from/.test(left)) ks.reverse(); let x = cell(ks[0], T); for (let i = 1; i < ks.length; i++) x = (/[*/]/.test(o[i - 1]) && /[+-]/.test(o.slice(0, i - 1).join("")) ? `(${x})` : x) + o[i - 1] + cell(ks[i], T); const dv = o.includes("/"), sign = { "*": " × ", "-": " − ", "+": " + ", "/": " ÷ " }; if (dv && ks.length > 2) return null; if (dv) x = `IF(${cell(ks[1], T)}=0,"",${x})`;
          return R(ks, x, { like: dv ? 0 : 1, k: money(...ks), head: /profit/.test(left) ? "Profit" : o.every((y) => y === "-") ? "Difference" : dv ? "Result" : "Total", say: ks.map((k, i) => (i ? sign[o[i - 1]] : "") + nm(k)).join("") });
        } } }
    if (!two || !two.every((k) => N(k))) return null; const [a, b] = two, A = cell(a, T), B = cell(b, T);
    if (/\b(?:difference|minus|subtract|profit|left over|balance|remaining)\b/.test(s) && clear(s, /\b(?:difference|minus|subtract|profit|left over|balance|remaining)\b/g)) return R(two, `${A}-${B}`, { like: 1, k: money(a, b), head: /profit/.test(s) ? "Profit" : "Difference", say: `${nm(a)} − ${nm(b)}`, alts: [{ l: "The other way round", f: guard(two, T, `${B}-${A}`), say: `${nm(b)} − ${nm(a)}` }] });
    if (/\b(?:multiply|times|product|multiplied)\b/.test(s) && clear(s, /\b(?:multiply|times|product|multiplied|together)\b/g)) return R(two, `${A}*${B}`, { like: 1, k: money(a, b), head: "Total", say: `${nm(a)} × ${nm(b)}` });
    if (/\b(?:percent(?:age)?|%)\b|%/.test(s) && clear(s, /\b(?:percent(?:age)?)\b|%/g)) return R(two, `IF(${B}=0,"",${A}/${B})`, { head: "Percent", fmt: "pct", say: `${nm(a)} as a part of ${nm(b)}`, alts: [{ l: "The other way round", f: guard(two, T, `IF(${A}=0,"",${B}/${A})`), say: `${nm(b)} as a part of ${nm(a)}` }] });
    return null;
  }
  /* “total of each row”: all marked columns with numbers */
  function across({ s, C, pick, T }) {
    if (!/\b(?:each|every|per) (?:row|line|person|one)\b/.test(s)) return null; const a = AGG.find((x) => x[0].test(s)); if (!a || /MEDIAN|COUNT/.test(a[1]) || !clear(s, a[0])) return null; let K = (C.length > 1 ? C : pick.length > 1 ? pick : T.cols).filter((k) => k.kind === "number"); if (K.length < 2) return null; K = K.sort((x, y) => x.c - y.c); const flat = K.every((k, i) => !i || k.c === K[i - 1].c + 1), x = flat ? `${cell(K[0], T)}:${cell(K[K.length - 1], T)}` : K.map((k) => cell(k, T)).join(",");
    return { rows: "each", f: `=IF(COUNT(${x})=0,"",${a[1]}(${x}))`, like: 1, k: K[0], head: a[2], say: `${a[2]} of ${K.map(nm).slice(0, 4).join(", ")} in each row` };
  }
  /* written like a sum: “(price - cost) x quantity”, “D2*F2/100” */
  function sum({ s, C, T }) {
    const x = s.replace(/\b(?:x|times|multiplied by)\b/g, "*").replace(/\bdivided by\b/g, "/").replace(/\bminus\b/g, "-").replace(/\bplus\b/g, "+").replace(/[×]/g, "*").replace(/[÷]/g, "/").replace(/\s+/g, ""); if (!C.length || !/^[-+*/().\d%§]+$/.test(x) || !/§[-+*/]|[-+*/(]§/.test(x) || !C.every((k) => k.kind === "date" || isNum(k))) return null;
    const f = x.replace(/§(\d+)§/g, (m, i) => cell(C[+i], T)); try { F.parse("=" + f); } catch (e) { return null; } if (/[A-Z]\d+[\d(]*[A-Z]/.test(f)) return null;
    return each(C, f, T, { like: 1, k: C.find((k) => MONEY.test(k.name || "")) || C[0], head: "Result", say: s.replace(/§(\d+)§/g, (m, i) => nm(C[+i])).replace(/ x /g, " × ") });
  }
  const RULES = [across, clock, span, rowwise, sum, whole];

  /* where it goes: the place that was named, the marked empty cell, or the first free column (under the column for one number) */
  function finish(r, to, T) {
    let c, row;
    if (r.rows === "each") { c = to ? to.c : T.at && T.at.empty && T.r1 <= T.at.r ? T.at.c : T.free; row = T.r1; if (new RegExp(`(?<![A-Z$])\\$?${L(c)}\\$?\\d`).test(r.f)) return null; }          // never into a column it reads
    else if (to && to.r !== null) { c = to.c; row = to.r; } else if (to) { const k = T.cols.find((x) => x.c === to.c); c = to.c; row = k && k.kind !== "empty" ? T.r2 + 1 + (T.tail || 0) : T.r1; } else if (T.at && T.at.empty) { c = T.at.c; row = T.at.r; } else { c = r.k ? r.k.c : T.free; row = T.r2 + 1 + (T.tail || 0); }
    if (r.rows === "one" && c === r.k.c && row >= T.r1 && row <= T.r2) return null;
    const fn = r.like && r.k ? r.k.fmt || "" : ""; return { f: r.f, l: r.l || "", rows: r.rows, c, r: row, head: r.head || "", fmt: r.fmt || fn, say: r.say, alts: r.alts || [] };
  }

  // ───────────────────────── the table around what is marked, read from the sheet ─────────────────────────
  function table(H) {
    const S = H.S, e = H.extent(), g = S.sel, val = (c, r) => { const v = H.val(c, r); return v === undefined || v === "" ? null : v; }, full = (c, r) => val(c, r) !== null; if (e.c < 0) return null;
    const words = (r) => { let t = 0, n = 0; for (let c = 0; c <= Math.min(e.c, 200); c++) { const v = val(c, r); if (typeof v === "string") t++; else if (v !== null) n++; } return n ? 0 : t; }, bold = (r) => { for (let c = 0; c <= Math.min(e.c, 200); c++) if (full(c, r)) return !!((H.cell(c, r) || {}).s || {}).b; return false; }, any = (r) => { for (let c = 0; c <= Math.min(e.c, 200); c++) if (full(c, r)) return true; return false; };
    let r0 = -1; for (let r = Math.min(g.r1, e.r); r >= 0; r--) if (words(r) > 1 && (bold(r) || !r || !any(r - 1))) { r0 = r; break; } if (r0 >= 0 && !bold(r0)) for (let r = r0 - 1; r >= Math.max(0, r0 - 3); r--) if (words(r) > 1 && bold(r)) { r0 = r; break; }
    let r1 = r0 + 1, r2 = r1 - 1, gap = 0; if (r0 < 0) { r1 = Math.min(g.r1, e.r); while (r1 > 0 && any(r1 - 1)) r1--; }
    for (let r = r1; r <= e.r && gap < 3; r++) if (any(r)) { r2 = r; gap = 0; } else gap++;
    let tail = 0; const sums = (r) => { let f = 0; for (let c = 0; c <= e.c; c++) { const x = H.cell(c, r); if (x && x.f && /^=\s*(?:SUM|AVERAGE|MAX|MIN|COUNT|COUNTA|MEDIAN|SUBTOTAL|SUMIFS?|COUNTIFS?|AVERAGEIFS?)\(/i.test(x.f)) f++; else if (x && x.v !== undefined && x.v !== "" && typeof x.v !== "string") return false; } return f; }; while (r2 > r1 && (sums(r2) || !any(r2))) { r2--; tail++; }
    if (r2 < r1) r2 = Math.max(r1 - 1, Math.min(g.r2, r1 + 999)); const a = r2 < r1 ? r1 : r2;
    let some = false; for (let r = r1; r <= a && !some; r++) some = any(r); while (some && r1 < a && !any(r1) && !(g.r1 <= r1 && g.r1 > r0)) r1++;                                        // an empty line under the headings is no data
    const cols = []; for (let c = 0; c <= Math.min(e.c, 200); c++) {
      const head = r0 >= 0 ? val(c, r0) : null, vals = []; for (let r = r1; r <= a && vals.length < 400; r++) { const v = val(c, r); if (v !== null && !H.F.isErr(v)) vals.push(v); } if (head === null && !vals.length) continue;
      const v = vals[0], x = (() => { for (let r = r1; r <= a; r++) if (full(c, r)) return H.cell(c, r) || {}; return {}; })(), fmt = (x.s || {}).fmt || "", d = typeof v === "string" ? H.F.parseDate(v) : null;
      cols.push({ c, name: head === null ? "" : String(head).trim(), fmt, vals, kind: v === undefined ? "empty" : typeof v === "number" ? (/time$/.test(fmt) && fmt !== "datetime" ? "time" : /date/.test(fmt) ? "date" : "number") : typeof v === "boolean" ? "yesno" : d !== null && vals.slice(0, 20).every((y) => typeof y !== "string" || H.F.parseDate(y) !== null) ? (d < 1 ? "time" : "date") : "text" });
    }
    if (!cols.length) return null; let free = cols[cols.length - 1].c + 1; const single = g.c1 === g.c2 && g.r1 === g.r2, pick = []; if (!(single && !full(g.c1, g.r1))) for (const k of cols) if (k.c >= g.c1 && k.c <= Math.min(g.c2, e.c)) pick.push(k.c);
    return { r0, r1, r2: a, tail, cols, pick, free, at: single && !full(g.c1, g.r1) ? { c: g.c1, r: g.r1, empty: 1 } : null };
  }
  /* is what stands there free? → the cells that hold something else */
  function taken(H, w, T) { let n = 0; const to = w.rows === "each" ? T.r2 : w.r; for (let r = w.r; r <= to; r++) { const x = H.cell(w.c, r); if (x && (x.v !== undefined && x.v !== "" || x.f)) n++; } return n; }
  /* write it: the formula in its rows, a heading when there is none, the look of the column beside it */
  function put(H, w, T) {
    const F = H.F, n = w.rows === "each" ? T.r2 - w.r : 0; H.snap(); for (let k = 0; k <= n; k++) { if (H.S.hidden.has(w.r + k) && 0) continue; H.setCell(w.c, w.r + k, F.shift(w.f, 0, k)); const x = H.sh().cells[H.ref(w.c, w.r + k)]; if (w.fmt && x && !((x.s || {}).fmt)) x.s = Object.assign({}, x.s, { fmt: w.fmt }); if (w.rows === "one" && x) x.s = Object.assign({}, x.s, { b: 1 }); }
    if (w.rows === "each" && w.head && T.r0 >= 0 && !H.cell(w.c, T.r0)) { const near = [w.c - 1, T.cols[T.cols.length - 1].c].map((c) => H.cell(c, T.r0)).find((x) => x && x.s); H.setCell(w.c, T.r0, w.head); if (near) H.sh().cells[H.ref(w.c, T.r0)].s = Object.assign({}, near.s); }
    H.changed(); return { at: H.ref(w.c, w.r), end: H.ref(w.c, w.r + n), n: n + 1 };
  }
  /* what comes out, without writing anything: the first rows with a value */
  function taste(H, w, T, most) { const out = []; const n = w.rows === "each" ? Math.min(T.r2 - w.r, 300) : 0; for (let k = 0; k <= n && out.length < (most || 3); k++) { let v; try { v = H.eng.work(H.F.shift(w.f, 0, k), H.si, w.c, w.r + k); } catch (e) { continue; } if (v === "" || v === null || v === undefined) continue; out.push({ at: H.ref(w.c, w.r + k), v: H.F.isErr(v) ? v.code : H.F.format(v, w.fmt || ""), bad: H.F.isErr(v) }); } return out; }
  window.OXWISH = { read, table, taken, put, taste };
})();
