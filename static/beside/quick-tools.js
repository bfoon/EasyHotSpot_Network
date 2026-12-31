/* What the box beside a selection (quick.js) can do by itself, for each editor. No AI, no waiting.

   A set of tools: target()  what is marked now → {key, label, facts, rect, many, at, text} or null
                   groups(t) rows of buttons: {l, i, do(t)} at once · {l, i, ask} a wish for Easy · {…, fill} only written into the line
                   now(s, t) a wish in plain words that needs no AI → {say, do} or null (then Easy thinks about it)
                   colour(hex, "fill"|"text", t)   mark() and back(mark)  the step before, and going back to it
                   preview(places)  show where a proposal would change something */
(function () {
  "use strict";
  if (!window.EASYQUICK) return;
  const WORDS = { yellow: "#fef08a", "light yellow": "#fef9c3", green: "#bbf7d0", "light green": "#dcfce7", "dark green": "#0b7a4b", blue: "#bfdbfe", "light blue": "#dbeafe", "dark blue": "#1d4ed8", red: "#fecaca", "light red": "#fee2e2", "dark red": "#991b1b", orange: "#fed7aa", purple: "#ddd6fe", pink: "#fbcfe8", grey: "#e5e7eb", gray: "#e5e7eb", black: "#111827", white: "#ffffff" };
  const INK = { yellow: "#ca8a04", green: "#15803d", blue: "#1d4ed8", red: "#dc2626", orange: "#ea580c", purple: "#7c3aed", pink: "#db2777", grey: "#6b7280", gray: "#6b7280", black: "#111827", white: "#ffffff", "dark green": "#0b7a4b", "dark blue": "#1e3a8a", "dark red": "#991b1b" };
  const CN = "(?:light |dark )?(?:yellow|green|blue|red|orange|purple|pink|gr[ea]y|black|white)|#[0-9a-f]{6}";
  const hexOf = (w, ink) => (w[0] === "#" ? w : (ink ? INK[w] : null) || WORDS[w] || INK[w.replace(/^(light|dark) /, "")]);
  const dark = (h) => { const n = parseInt(h.slice(1), 16); return (n >> 16) * .299 + ((n >> 8) & 255) * .587 + (n & 255) * .114 < 140; };
  const tidy = (s) => s.toLowerCase().replace(/[.!]+$/, "").replace(/^(please|easy|can you|could you|i want(?: you)? to|now)[, ]+/g, "").replace(/\s+/g, " ").trim();
  /* bold, colours … in plain words, the same for all editors → [{b: 1} | {fill} | {ink} | {al}] or null */
  function looks(s) {
    const s0 = s.replace(/^(?:make|set|turn|put)(?: (?:it|them|this|these|that|everything|the (?:cells?|words?|text|selection|box)))?(?: (?:to|in(?:to)?|as))? /, ""); let m;
    if ((m = /^(not |no |un)?(bold|italics?|underlined?|strike ?(?:through)?|struck through)(?: (?:it|them|this))?$/.exec(s0))) { const k = { b: "b", i: "i", u: "u", s: "st" }[m[2][0]]; return { [k]: m[1] ? 0 : 1 }; }
    if ((m = new RegExp(`^(?:the )?(?:text|letters|words|font|writing)(?: colou?r)?(?: (?:in|to|is|be))? (${CN})$`).exec(s0)) || (m = new RegExp(`^(${CN}) (?:text|letters|words|font|writing)$`).exec(s0)) || (m = new RegExp(`^write (?:it )?in (${CN})$`).exec(s))) return { ink: hexOf(m[1], 1) };
    if ((m = new RegExp(`^(?:(?:fill|paint|highlight|mark|shade|colou?r)(?: (?:it|them|this|these))?(?: (?:in|with|to))? |(?:the )?(?:background|fill)(?: (?:in|to|is))? )?(${CN})(?: (?:background|fill))?$`).exec(s0))) return { fill: hexOf(m[1]) };
    if (/^(?:no|remove(?: the)?|take away(?: the)?) (?:colou?rs?|background|fill)$/.test(s0)) return { fill: "" };
    if ((m = /^(?:align(?: (?:it|them|this))?(?: (?:to the|to))? )?(left|right|cent(?:er|re)d?|middle)(?: aligned)?$/.exec(s0))) return { al: m[1][0] === "l" ? "left" : m[1][0] === "r" ? "right" : "center" };
    return null;
  }
  const parts = (s) => (/\breplace\b|\bchange\b.* to |\bwith\b.* and /.test(s) ? [s] : s.split(/\s*(?:,| and then | then | and )\s*/).filter(Boolean));
  /* every part must be understood, or none is done */
  function all(s, one) { const got = parts(tidy(s)).map(one); return got.length && got.every(Boolean) ? got : null; }
  const LANG = "Translate this into French. Keep names and numbers.";

  // ================================================================== Sheets
  function sheet() {
    const X = window.OXSHEET, H = X.hands, { S, F } = H, RO = H.RO; let lit = false;
    const used = () => { const g = S.sel, e = H.extent(); return { c1: g.c1, r1: g.r1, c2: Math.min(g.c2, Math.max(g.c1, e.c)), r2: Math.min(g.r2, Math.max(g.r1, e.r)) }; };
    const numbers = (g) => { const n = []; for (let r = g.r1; r <= g.r2; r++) { if (S.hidden.has(r)) continue; for (let c = g.c1; c <= g.c2; c++) { const v = H.val(c, r); if (typeof v === "number") n.push(v); } } return n; };
    const nf = (v) => (Math.round(v * 100) / 100).toLocaleString();
    const fmtOf = (g) => { for (let r = g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) { const x = H.cell(c, r); if (x && (x.v !== undefined || x.f) && typeof H.val(c, r) === "number") return (x.s || {}).fmt || ""; } return ""; };
    const edit = (fn, say) => { const g = used(); let n = 0; H.snap(); for (let r = g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) { const x = H.cell(c, r); if (fn(x, c, r)) n++; } if (!n) { H.undoTo(H.undone - 1); throw new Error("There is nothing to change in what is marked."); } H.changed(); return { say: `${say} (${n} cell${n === 1 ? "" : "s"})` }; };
    const num = (fn, say) => edit((x, c, r) => { if (!x || typeof H.val(c, r) !== "number" || /date|time/.test((x.s || {}).fmt || "")) return 0; if (x.f) x.f = "=" + fn(`(${x.f.slice(1)})`, 1); else x.v = +fn(x.v, 0).toPrecision(12); return 1; }, say);
    /* a total under every column with numbers (or right of a single row) */
    function total(fn, name) {
      const g = used(), one = g.r1 === g.r2 && g.c2 > g.c1, head = H.hasHeader(g) ? 1 : 0; H.snap(); let n = 0, first = null;
      if (one) { const c = g.c2 + 1; H.setCell(c, g.r1, `=${fn}(${H.ref(g.c1, g.r1)}:${H.ref(g.c2, g.r1)})`); look(c, g.r1, g.c2, g.r1); n = 1; first = H.ref(c, g.r1); }
      else {
        let row = g.r2 + 1; const busy = (r) => { for (let c = g.c1; c <= g.c2; c++) { const x = H.cell(c, r); if (x && (x.v !== undefined || x.f)) return true; } return false; };
        while (busy(row)) row++;
        for (let c = g.c1; c <= g.c2; c++) {
          let k = 0, last = g.r2; for (let r = g.r1 + head; r <= g.r2; r++) if (typeof H.val(c, r) === "number") { k++; last = r; }
          if (!k && fn !== "COUNTA" || /date/.test((((H.cell(c, last) || {}).s) || {}).fmt || "")) continue;
          H.setCell(c, row, `=${fn}(${H.ref(c, g.r1 + head)}:${H.ref(c, g.r2)})`); look(c, row, c, last); first = first || H.ref(c, row); n++;
        }
        const c0 = g.c1; if (n && !H.cell(c0, row) && typeof H.val(c0, g.r2) === "string") { H.setCell(c0, row, name); H.cell(c0, row).s = { b: 1 }; }
      }
      function look(c, r, c0, r0) { const st = ((H.cell(c0, r0) || {}).s) || {}, x = H.cell(c, r); x.s = Object.assign({}, x.s, { b: 1 }, st.fmt && fn !== "COUNT" && fn !== "COUNTA" ? { fmt: st.fmt } : {}); }
      if (!n) { H.undoTo(H.undone - 1); throw new Error("I see no numbers in what is marked."); } H.changed(); X.glow(H.sh().name, [first]); lit = true; return { say: `${name} in ${first}${n > 1 ? ` and ${n - 1} more` : ""}.` };
    }
    const text = (fn, say) => edit((x) => { if (!x || x.f || typeof x.v !== "string") return 0; const v = fn(x.v); if (v === x.v) return 0; x.v = v; return 1; }, say);
    const cap = (s) => s.toLowerCase().replace(/(^|[^\p{L}])(\p{L})/gu, (m, a, b) => a + b.toUpperCase());
    const TOT = { sum: ["SUM", "Total"], average: ["AVERAGE", "Average"], max: ["MAX", "Largest"], min: ["MIN", "Smallest"], count: ["COUNT", "Count"], median: ["MEDIAN", "Middle"] };
    const totalOf = (w) => (/^(sum|total|add)/.test(w) ? TOT.sum : /^(av|mean)/.test(w) ? TOT.average : /^(max|high|larg|big)/.test(w) ? TOT.max : /^(min|low|small)/.test(w) ? TOT.min : /^med/.test(w) ? TOT.median : TOT.count);
    function one(s) {
      let m; const l = looks(s);
      if (l) { const p = {}; if ("ink" in l) p.c = l.ink; else if ("fill" in l) { p.bg = l.fill || null; if (l.fill && dark(l.fill)) p.c = "#ffffff"; } else if ("al" in l) p.al = l.al; else for (const k in l) p[k] = l[k] || null; return () => H.style(p); }
      if (/^(?:show (?:it |them )?)?(?:as )?(?:money|currency|gmd|dalasis?)$/.test(s = s.replace(/^(?:make|format|show|turn)(?: (?:it|them|this|these))?(?: (?:as|into|in))? /, ""))) return () => H.style({ fmt: "cur:GMD" });
      if ((m = /^(?:as )?(usd|dollars?|eur|euros?|gbp|pounds?|cfa|ngn|naira)$/.exec(s))) return () => H.style({ fmt: "cur:" + ({ d: "USD", u: "USD", e: "EUR", g: "GBP", p: "GBP", c: "CFA", n: "NGN" }[m[1][0]]) });
      if (/^(?:as )?(?:a )?(?:percent(?:age)?s?|%)$/.test(s)) return () => H.style({ fmt: "pct" }); if (/^(?:as )?(?:a )?dates?$/.test(s)) return () => H.style({ fmt: "date" });
      if (/^(?:no|without|0) (?:decimals?|cents?)$|^whole numbers?$/.test(s)) return () => H.style({ fmt: /,|cur/.test(fmtOf(used())) || numbers(used()).some((x) => Math.abs(x) >= 1000) ? "#,##0" : "0" }); if (/^(?:with )?(?:2|two) decimals?$/.test(s)) return () => H.style({ fmt: "#,##0.00" }); if (/^(?:with )?thousands?(?: separators?)?$/.test(s)) return () => H.style({ fmt: "#,##0" });
      if ((m = /^(?:add |put |write |give me |show |calculate |work out )?(?:the |a |an )?(sum|total|add up|add|average|mean|max(?:imum)?|highest|largest|biggest|min(?:imum)?|lowest|smallest|median|count)(?: (?:up|row|it|them|this|these|all|below|under|here|of|the|numbers?|column|columns|value|right))*$/.exec(s))) { const t = totalOf(m[1]); return () => total(...t); }
      if ((m = /^(?:sort|order)(?: (?:it|them|this|these))?(?: by [a-z]{1,2})?(?: (?:from )?(a ?(?:-|to) ?z|ascending|smallest first|z ?(?:-|to) ?a|descending|largest first|biggest first|highest first|newest first|oldest first|lowest first))?$/.exec(s))) return () => H.sortSel(!/^z|desc|larg|big|high|new/.test(m[1] || ""));
      if (/^(?:in )?(?:upper ?case|capitals?|capital letters|all caps)$/.test(s)) return () => text((v) => v.toUpperCase(), "In capitals"); if (/^(?:in )?(?:lower ?case|small letters)$/.test(s)) return () => text((v) => v.toLowerCase(), "In small letters"); if (/^(?:in )?(?:title case|proper case|capitali[sz]ed?(?: (?:each|every) word)?|names)$/.test(s)) return () => text(cap, "Each word with a capital");
      if (/^(?:trim|clean(?: up)?|remove (?:the )?(?:extra |double )?spaces)(?: (?:it|them|this))?$/.test(s)) return () => text((v) => v.replace(/\s+/g, " ").trim(), "Spaces cleaned"); if (/^(?:remove|delete|take out) (?:the )?(?:duplicates?|doubles?)(?: rows?)?$/.test(s)) return () => H.dedupe();
      if (/^(?:clear|empty|delete|erase)(?: (?:it|them|this|these|the (?:cells?|contents?|values?|numbers?|text)))?$/.test(s)) return () => H.clearSel(); if (/^(?:clear|remove|delete)(?: the| all)? (?:formatting|formats?|styles?)$|^plain$/.test(s)) return () => edit((x, c, r) => { if (!x || !x.s) return 0; delete x.s; if (x.v === undefined && !x.f && !x.n) delete H.sh().cells[H.ref(c, r)]; return 1; }, "Looks taken away");
      if ((m = /^(?:increase|raise|add|put up)(?: (?:it|them|these|this|the (?:numbers?|prices?|values?)))?(?: (?:by|with))? (\d+(?:\.\d+)?) ?(%|percent)?(?: (?:to (?:it|them|each|all|every(?: one| cell)?)|more))?$/.exec(s))) return () => num((v, f) => (m[2] ? (f ? `${v}*${1 + m[1] / 100}` : v * (1 + m[1] / 100)) : f ? `${v}+${m[1]}` : v + +m[1]), `${m[1]}${m[2] ? "%" : ""} added`);
      if ((m = /^(?:decrease|reduce|lower|subtract|take(?: off| away)?|minus|discount)(?: (?:it|them|these|this|the (?:numbers?|prices?|values?)))?(?: (?:by|of))? (\d+(?:\.\d+)?) ?(%|percent)?(?: (?:off|from (?:it|them|each|all)|less))?$/.exec(s))) return () => num((v, f) => (m[2] ? (f ? `${v}*${1 - m[1] / 100}` : v * (1 - m[1] / 100)) : f ? `${v}-${m[1]}` : v - m[1]), `${m[1]}${m[2] ? "%" : ""} taken off`);
      if ((m = /^(multiply|times|divide)(?: (?:it|them|these|this))?(?: (?:by|with))? (\d+(?:\.\d+)?)$/.exec(s))) { const d = m[1] === "divide"; if (d && !+m[2]) return null; return () => num((v, f) => (f ? `${v}${d ? "/" : "*"}${m[2]}` : d ? v / m[2] : v * m[2]), d ? `Divided by ${m[2]}` : `Times ${m[2]}`); }
      if ((m = /^double(?: (?:it|them|these))?$/.exec(s))) return () => num((v, f) => (f ? `${v}*2` : v * 2), "Doubled"); if ((m = /^halve(?: (?:it|them|these))?$/.exec(s))) return () => num((v, f) => (f ? `${v}/2` : v / 2), "Halved");
      if ((m = /^round(?: (?:it|them|these|this|off))?(?: to (?:(\d) decimals?|the nearest (\d+)|whole numbers?|(\d+)))?$/.exec(s))) { const st = +(m[2] || m[3] || 0), k = 10 ** +(m[1] || 0); return () => num((v, f) => (f ? (st ? `ROUND(${v}/${st},0)*${st}` : `ROUND(${v},${m[1] || 0})`) : st ? Math.round(v / st) * st : Math.round((v + Number.EPSILON) * k) / k), "Rounded"); }
      if (/^(?:add |with |put )?(?:all )?(?:borders?|lines|a grid)(?: (?:around|on)(?: (?:it|them))?)?$/.test(s)) return () => H.style({ bd: 1 }); if (/^(?:no|remove(?: the)?) (?:borders?|lines)$/.test(s)) return () => H.style({ bd: null }); if (/^(?:un)?merge(?: (?:it|them|cells))?$/.test(s)) return () => H.merge(); if (/^wrap(?: (?:it|them|the text|text))?$/.test(s)) return () => H.style({ wrap: 1 });
      if (/^(?:fit|widen|auto ?fit)(?: (?:it|them|the (?:columns?|width)|columns?|width))?$/.test(s)) return () => { const g = used(); for (let c = g.c1; c <= g.c2; c++) H.autofit(c); };
      if ((m = /^(?:add |make |draw |a |an )*(bar|column|line|pie|area|doughnut)? ?(?:chart|graph)(?: (?:of|from) (?:it|this|these|them))?$/.exec(s))) return () => { if (!H.addChart({ bar: "bar", column: "column", line: "line", pie: "pie", area: "area", doughnut: "doughnut" }[m[1]])) throw new Error("Mark the names and the numbers for the chart."); };
      if (/^(?:fill|copy)(?: (?:it|them|this))? down$/.test(s)) return () => { const g = S.sel; if (g.r2 === g.r1) throw new Error("Mark the first cell and the cells below it."); H.fill({ c1: g.c1, r1: g.r1, c2: g.c2, r2: g.r1 }, g); };
      return null;
    }
    // formulas from words (static/office/wish.js): the table is read once for each state of the sheet
    const W = window.OXWISH; let tb = null, tk = ""; const table = () => { const k = [H.si, H.undone, F.rangeName(S.sel)].join(); if (k !== tk || !tb) { tb = W.table(H); tk = k; } return tb; };
    function planOf(w, T) {
      const last = w.rows === "each" ? T.r2 : w.r; return { f: w.f, head: w.head, say: w.say, taken: W.taken(H, w, T), taste: W.taste(H, w, T, 4), where: H.ref(w.c, w.r) + (last > w.r ? ":" + H.ref(w.c, last) : ""), alts: w.alts.map((a, i) => ({ l: a.l, get: () => planOf(Object.assign({}, w, { f: a.f, say: a.say, head: a.head || w.head, alts: w.alts.map((x, j) => (j === i ? { l: w.l || "The first one", f: w.f, say: w.say, head: w.head } : x)), l: a.l }), T) })),
        run() { W.put(H, w, T); X.glow(H.sh().name, [H.ref(w.c, w.r)]); lit = true; }, see() { X.go(H.sh().name, w.c, w.r); }, build() { X.go(H.sh().name, w.c, w.r); OXBUILD.open({ formula: w.f }); } };
    }
    const MATH = /formula|calculat|work out|comput|how (?:many|much|long|old)|\b(?:sum|totals?|average|mean|median|count|number of|percent\w*|differen\w*|minus|plus|times|multipl\w*|divid\w*|subtract\w*|days?|months?|years?|hours?|rate|tax|vat|commission|balance|age|rank|profit|margin|interest|instal\w*|overtime|bonus|deduct\w*|otherwise|lookup|look up|round\w*|join|initials|extract)\b|%|[-+*/=]\s*\d/i, NOTMATH = /colou?r|highlight|chart|graph|explain|\bwhy\b|mistake|translat|\bsort|replace|delete|remove|correct|stands? out|summar|\bbold\b|\bnew sheet\b|\bpivot/i;
    const step = (run) => { const n = H.undone, say = []; try { for (const f of run) { const o = f(); if (o && o.say) say.push(o.say); } } catch (e) { H.undoTo(n); throw e; } return { say: say.join(" ") || "Done." }; };
    const make = (f) => ({ do: () => { const n = H.undone, o = f(); if (H.undone === n && !(o && o.say)) throw new Error("Nothing changed."); return o; } });
    return {
      hint: "Like: how many days, add 10%, bold", examples: ["make it bold and yellow", "add 10%", "sum below"],
      target() {
        if (S.edit || S.chart) return null; const g = used(), many = S.sel.c1 !== S.sel.c2 || S.sel.r1 !== S.sel.r2, at = `${H.sheetRef(H.sh().name)}!${F.rangeName(g)}`, n = numbers(g), cells = (g.c2 - g.c1 + 1) * (g.r2 - g.r1 + 1);
        const x = !many && H.cell(g.c1, g.r1), sum = n.reduce((a, b) => a + b, 0);
        return { key: at, label: F.rangeName(g), at, text: x && x.f ? x.f : "", many, rect: H.rectOf(S.sel), nums: n.length, cells, facts: n.length > 1 ? `${n.length} numbers, together ${nf(sum)}` : many ? `${cells.toLocaleString()} cells` : x ? (x.f || String(x.v ?? "").slice(0, 40) || "empty") : "empty" };
      },
      groups(t) {
        if (RO) return [{ t: "Ask", items: [{ l: "Explain this", ask: "Explain what stands here, in simple words." }, { l: "What stands out?", ask: "What stands out in these cells?" }] }];
        const single = !t.many, rows = S.sel.r2 > S.sel.r1;
        return [t.nums ? { t: "Work it out", items: [...["sum", "average", "max", "min", "count"].map((k) => ({ l: { sum: "Sum", average: "Average", max: "Largest", min: "Smallest", count: "Count" }[k], i: k === "sum" ? "bi-plus-slash-minus" : "", do: () => total(...TOT[k]) })), { l: "Money", do: make(() => H.style({ fmt: "cur:GMD" })).do }, { l: "%", title: "As percent", do: make(() => H.style({ fmt: "pct" })).do }, { l: "1,000", title: "Whole numbers with commas", do: make(() => H.style({ fmt: "#,##0" })).do }] } : null,
          { t: "Look", items: [{ l: "Bold", i: "bi-type-bold", do: make(() => H.toggle("b")).do }, { l: "Centre", i: "bi-text-center", do: make(() => H.style({ al: "center" })).do }, { l: "Borders", i: "bi-border-all", do: make(() => H.style({ bd: 1 })).do }, { l: "Fit width", i: "bi-arrows-expand-vertical", do: make(() => { const g = used(); for (let c = g.c1; c <= g.c2; c++) H.autofit(c); }).do }, !single && { l: "As a table", i: "bi-table", title: "Heading, lines and stripes", do: () => dress() }] },
          rows ? { t: "Tidy up", items: [{ l: "A → Z", i: "bi-sort-alpha-down", do: make(() => H.sortSel(true)).do }, { l: "Z → A", i: "bi-sort-alpha-up-alt", do: make(() => H.sortSel(false)).do }, { l: "Clean spaces", do: () => text((v) => v.replace(/\s+/g, " ").trim(), "Spaces cleaned") }, { l: "No doubles", do: make(() => H.dedupe()).do }, { l: "Chart", i: "bi-bar-chart-line", do: make(() => { H.addChart(); }).do }, { l: "Colour rules", i: "bi-palette2", go: () => { EASYQUICK.close(); H.cfDialog(); } }] } : null,
          { t: "Easy thinks with you", items: [{ l: "Build a formula", i: "bi-puzzle", go: () => { EASYQUICK.close(); OXBUILD.open(); } }, single && t.text ? { l: "Explain the formula", i: "bi-stars", ask: "Explain this formula step by step, in simple words." } : { l: "What stands out?", i: "bi-stars", ask: "What stands out in these cells? The three most useful things, with their places." }, { l: "Find mistakes", i: "bi-stars", ask: "Look for mistakes in these cells: wrong or missing values, text that should be a number, formulas that do not fit the others. Propose corrections." }, { l: "Colour what matters", i: "bi-stars", ask: "Which cells here need attention? Give them a colour rule that follows the numbers." }] }].filter(Boolean);
      },
      now(s) {
        if (RO) return null; let m = /^\s*replace\s+["“']?(.+?)["”']?\s+(?:with|by)\s+["“']?(.*?)["”']?\s*$/i.exec(s);
        if (m) { const rx = new RegExp(m[1].replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi"); return { do: () => { return edit((x) => { if (!x || x.f || x.v === undefined || x.v === null || typeof x.v === "boolean") return 0; const a = String(x.v), b = a.replace(rx, () => m[2]); if (a === b) return 0; if (typeof x.v === "number") { if (!/^-?\d+(\.\d+)?$/.test(b)) return 0; x.v = +b; } else x.v = b; return 1; }, `“${m[1]}” is “${m[2]}” now`); } }; }
        m = /^\s*(?:write|type|set (?:it |them )?to|put)\s+["“'](.*)["”']\s*(?:in|into)?(?: (?:it|them|here|every cell|all))?\s*$/i.exec(s) || /^\s*(=.+)$/.exec(s);
        if (m) return { do: () => { const g = S.sel; if ((g.c2 - g.c1 + 1) * (g.r2 - g.r1 + 1) > 5000) throw new Error("That is too many cells for the same text."); if (m[1][0] === "=") F.parse(m[1]); H.snap(); for (let r = g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) H.setCell(c, r, m[1][0] === "=" ? F.shift(m[1], c - g.c1, r - g.r1) : m[1]); H.changed(); return { say: "Written." }; } };
        const run = all(s, one); return run ? { do: () => step(run) } : null;
      },
      /* a formula the page understands by itself → what quick.js shows and does, or null */
      wish(s) { if (RO || !W) return null; const T = table(), w = T && W.read(s, T); return w ? planOf(w, T) : null; },
      quick: (s) => !RO && !!W && MATH.test(s) && !NOTMATH.test(s) && !!table(),
      columns() {
        const T = table(); return { place: 1, free: F.colName(T.free), marked: T.pick.map((c) => F.colName(c)).slice(0, 12).join(", "), columns: T.cols.slice(0, 40).map((k) => ({ name: k.name, cell: H.ref(k.c, T.r1), range: `${F.colName(k.c)}$${T.r1 + 1}:${F.colName(k.c)}$${T.r2 + 1}`, kind: k.kind, sample: [...new Set(k.vals.slice(0, 40).map((v) => F.format(v, k.fmt)))].slice(0, 4).join(" / ") })), functions: H.mine().map((d) => ({ name: d.name, args: d.args, f: d.f, h: d.h })) };
      },
      /* what the AI wrote, in the same shape */
      plan(d) {
        const T = table(); try { F.parse(d.formula); } catch (e) { return null; } const p = d.to ? /^([A-Z]+)(\d*)$/.exec(d.to) : null, one = d.rows === "one", c = p ? F.colIndex(p[1]) : T.at ? T.at.c : T.free, k = T.cols.find((x) => x.c === c), r = !one ? T.r1 : p && p[2] ? +p[2] - 1 : T.at && !p ? T.at.r : k && k.kind !== "empty" ? T.r2 + 1 + T.tail : T.r1;
        if (!one && new RegExp(`(?<![A-Z$])\\$?${F.colName(c)}\\$?${T.r1 + 1}(?!\\d)`).test(d.formula)) return null; const money = T.cols.find((x) => /^cur:/.test(x.fmt));
        return planOf({ f: d.formula, rows: one ? "one" : "each", c, r, head: d.head || "", say: d.say || "", fmt: { percent: "pct", date: "date", money: money ? money.fmt : "#,##0.00" }[d.fmt] || "", alts: [] }, T);
      },
      opened() { if (!RO && !OX.guest()) OX.api("/files/easy/formula/", { warm: 1 }).catch(() => {}); },
      colour(hex, how) { if (RO) throw new Error("You can only view this spreadsheet."); H.style(how === "text" ? { c: hex || null } : Object.assign({ bg: hex || null }, hex && dark(hex) ? { c: "#ffffff" } : {})); },
      mark: () => H.undone, back: (n) => { H.undoTo(n); if (lit) { X.glow("", []); lit = false; } },
      preview(at) { const m = at.map((a) => /^(?:'((?:[^']|'')+)'|([^!]+))!([A-Z]{1,3}\d+)$/.exec(a)).filter(Boolean), here = m.filter((x) => (x[1] || x[2]).replace(/''/g, "'") === H.sh().name).map((x) => x[3]); X.glow(H.sh().name, here); },
      closed() { X.glow("", []); H.back(); },
    };
    /* heading, lines and stripes on what is marked */
    function dress() {
      const g = used(); if (g.r2 <= g.r1) throw new Error("A table has more than one row."); H.snap();
      for (let r = g.r1; r <= g.r2; r++) for (let c = g.c1; c <= g.c2; c++) { const k = H.ref(c, r), x = H.sh().cells[k] || (H.sh().cells[k] = {}); x.s = Object.assign({}, x.s, { bd: 1 }, r === g.r1 ? { b: 1, bg: "#0b7a4b", c: "#ffffff" } : { bg: (r - g.r1) % 2 ? "#ffffff" : "#f0fdf4" }); }
      H.changed(); return { say: "Dressed as a table." };
    }
  }

  // ================================================================== Docs
  function doc() {
    const X = window.OXDOC, H = X.hands, body = X.body, RO = H.RO; let steps = 0;
    const cmd = (c, v) => { H.exec(c, v); H.keep(); steps++; };            // keep: the words may stand in new elements now
    const block = (t) => { H.block(t); H.keep(); steps++; };
    const glow = (r) => { if (!window.CSS || !CSS.highlights || !window.Highlight) return; if (r) CSS.highlights.set("easy-mark", new Highlight(r)); else CSS.highlights.delete("easy-mark"); };      // while the box is open the words stay visibly marked
    const range = () => { const r = H.range; return r && !r.collapsed && body.contains(r.startContainer) && body.contains(r.endContainer) ? r : null; };
    const on = (c, want) => { H.back(); if (document.queryCommandState(c) !== !!want) cmd(c); };
    const C = { b: "bold", i: "italic", u: "underline", st: "strikeThrough" };
    function one(s) {
      const l = looks(s); let m;
      if (l) return () => { if ("ink" in l) cmd("foreColor", l.ink); else if ("fill" in l) cmd("hiliteColor", l.fill || "transparent"); else if ("al" in l) cmd({ left: "justifyLeft", right: "justifyRight", center: "justifyCenter" }[l.al]); else for (const k in l) on(C[k], l[k]); };
      s = s.replace(/^(?:make|turn|set)(?: (?:it|them|this|these))?(?: (?:into|in|as|a|an|to))* /, "");
      if ((m = /^(title|big heading|heading 1|heading|heading 2|subheading|heading 3|normal(?: text)?|quote|quotation)$/.exec(s))) { const t = /title|big|1/.test(m[1]) ? "h1" : /sub|3/.test(m[1]) ? "h3" : /head/.test(m[1]) ? "h2" : /quot/.test(m[1]) ? "blockquote" : "p"; return () => block(t); }
      if (/^(?:bullets?|bullet (?:points|list)|points|a list|list)$/.test(s)) return () => cmd("insertUnorderedList"); if (/^(?:numbers|numbered(?: list)?)$/.test(s)) return () => cmd("insertOrderedList");
      if (/^(?:clear|remove)(?: the| all)? (?:formatting|looks?)$|^plain$/.test(s)) return () => cmd("removeFormat"); if (/^(?:delete|remove|erase)(?: (?:it|this|them))?$/.test(s)) return () => cmd("delete");
      const up = /^(?:upper ?case|capitals?|all caps)$/.test(s) ? (x) => x.toUpperCase() : /^(?:lower ?case|small letters)$/.test(s) ? (x) => x.toLowerCase() : null;
      if (up) return () => letters(up); return null;
    }
    const letters = (fn) => { const r = range(); if (!r) throw new Error("Mark some words first."); const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT), L = []; while (w.nextNode()) if (r.intersectsNode(w.currentNode)) L.push(w.currentNode); if (L.length > 1) throw new Error("Do that for the words of one paragraph."); cmd("insertText", fn(String(r))); };
    const act = (l, i, f) => ({ l, i, do: () => { f(); return { say: `${l}.` }; } });
    const easy = (l, ask) => ({ l, i: "bi-stars", ask });
    return {
      hint: "Like: friendlier, for a customer", examples: ["make it bold and red", "heading", "bullets"], accept: true,
      target() { const r = range(); if (!r) return null; const t = String(r).trim(); if (!t) return null; if (EASYQUICK.on) glow(r); const q = r.getBoundingClientRect(), n = t.split(/\s+/).length; const seen = q.bottom > 90 && q.top < innerHeight - 10; return { key: t.slice(0, 200) + n, label: `“${t.slice(0, 44)}${t.length > 44 ? "…" : ""}”`, facts: `${n} word${n === 1 ? "" : "s"}`, text: t, at: "", many: true, rect: q.width && seen ? { left: q.left, right: q.right, top: Math.max(90, q.top), bottom: Math.min(innerHeight - 10, q.bottom) } : null }; },
      groups: () => [RO ? null : { t: "Look", items: [act("Bold", "bi-type-bold", () => cmd("bold")), act("Italic", "bi-type-italic", () => cmd("italic")), act("Underline", "bi-type-underline", () => cmd("underline")), act("Heading", "bi-type-h2", () => block("h2")), act("Quote", "bi-quote", () => block("blockquote")), act("Bullets", "bi-list-ul", () => cmd("insertUnorderedList")), act("Plain", "bi-eraser", () => cmd("removeFormat"))] },
        { t: "The words", items: RO ? [easy("Explain", "Explain this in simple words."), easy("Summarise", "Summarise this in three points.")] : [easy("Shorter", "Make this shorter, without losing what matters."), easy("Correct", "Correct spelling and grammar here. Change nothing else."), easy("Friendlier", "Make this friendlier and warmer. The facts stay."), easy("More formal", "Make this more formal, for a letter to an office. The facts stay."), easy("Simpler", "Say this in simple words that everybody understands."), easy("Longer", "Say a little more here, only with what the document already says."), { l: "Translate", i: "bi-translate", ask: LANG, fill: 1, title: "Write the language, then press Enter" }] },
        { t: "Make something of it", items: RO ? [] : [easy("A table", "Turn this into a table, in this place."), easy("Points", "Turn this into short points."), easy("A summary at the top", "Write a summary of three sentences from the document and put it at the top."), { l: "What is missing?", i: "bi-stars", ask: "What is missing or unclear in this part? Name it, do not change anything yet." }] }].filter((g) => g && g.items.length),
      now(s) { if (RO) return null; const run = all(s, one); return run ? { do: () => { run.forEach((f) => f()); return { say: "Done." }; } } : null; },
      colour(hex, how) { if (RO) throw new Error("You can only view this document."); cmd(how === "text" ? "foreColor" : "hiliteColor", hex || (how === "text" ? "#111827" : "transparent")); },
      mark: () => steps, back: (n) => { body.focus({ preventScroll: true }); while (steps > n) { document.execCommand("undo"); steps--; } H.keep(); H.dirty(); },
      opened() { glow(range()); }, closed() { glow(null); if (range()) H.back(); },
      preview() { /* the box shows the words */ },
    };
  }

  // ================================================================== Slides
  function slides() {
    const X = window.OXSLIDES, H = X.hands, RO = H.RO, KIND = { text: "text", shape: "shape", image: "picture", chart: "chart", table: "table", qr: "QR code", live: "part from Hanns" };
    const el = () => H.el(), st = (e) => (e.style = e.style || {}); let words = 0;
    const plain = (e) => { const d = document.createElement("div"); d.innerHTML = e.type === "text" ? OXS.clean ? OXS.clean(e.html || "") : String(e.html || "").replace(/<[^>]*>/g, " ") : ""; return (e.type === "shape" ? e.text || "" : e.type === "table" ? (e.rows || []).map((r) => r.join(" | ")).join("\n") : e.type === "chart" ? (e.chart || {}).title || "" : d.textContent).replace(/\s+/g, " ").trim(); };
    const edit = (f, say) => { const e = el(); if (!e) throw new Error("Choose something on the slide first."); H.snap(); const o = f(e); H.changed(true); return { say: (o && o.say) || say || "Done." }; };
    const only = (kinds, e) => { if (!kinds.includes(e.type)) throw new Error(`A ${KIND[e.type] || "thing"} has no ${kinds.includes("text") ? "letters" : "fill"} to change.`); };
    const inText = () => { const s = getSelection(); return H.editing && s && !s.isCollapsed && H.stage.contains(s.anchorNode) ? s : null; };
    const size = (k) => edit((e) => { if (e.type === "text") { st(e).size = Math.max(8, Math.min(160, Math.round((+e.style.size || 26) * k))); } else { const w = e.w, h = e.h; e.w = Math.round(w * k); e.h = Math.round(h * k); e.x -= (e.w - w) / 2; e.y -= (e.h - h) / 2; } }, k > 1 ? "Larger." : "Smaller.");
    const PLACE = { left: (e) => (e.x = 60), right: (e) => (e.x = 900 - e.w), top: (e) => (e.y = 40), bottom: (e) => (e.y = 500 - e.h), centre: (e) => (e.x = Math.round((960 - e.w) / 2)), middle: (e) => { e.x = Math.round((960 - e.w) / 2); e.y = Math.round((540 - e.h) / 2); } };
    function one(s) {
      const l = looks(s); let m;
      if (l && inText()) return () => { document.execCommand("styleWithCSS", false, true); if ("ink" in l) document.execCommand("foreColor", false, l.ink); else if ("fill" in l) document.execCommand("hiliteColor", false, l.fill || "transparent"); else if ("al" in l) document.execCommand({ left: "justifyLeft", right: "justifyRight", center: "justifyCenter" }[l.al]); else for (const k in l) document.execCommand({ b: "bold", i: "italic", u: "underline", st: "strikeThrough" }[k]); words++; };
      if (l) return () => edit((e) => { if ("ink" in l) { only(["text", "shape"], e); st(e).color = l.ink; } else if ("fill" in l) fill(e, l.fill); else if ("al" in l) { if (e.type === "text") e.style = Object.assign(st(e), { align: l.al }); else PLACE[l.al === "center" ? "centre" : l.al](e); } else { only(["text", "shape"], e); for (const k in l) mark(e, k, l[k]); } });
      if (/^(?:make )?(?:it |this )?(?:much )?(?:bigger|larger)$/.test(s)) return () => size(1.2); if (/^(?:make )?(?:it |this )?(?:much )?smaller$/.test(s)) return () => size(1 / 1.2);
      if ((m = /^(?:move|put|place)(?: it| this)?(?: (?:to|in|at|into))?(?: the)? (left|right|top|bottom|cent(?:er|re)|middle)$/.exec(s))) return () => edit((e) => { PLACE[/^cent|mid/.test(m[1]) ? "middle" : m[1]](e); }, "Moved.");
      if (/^(?:delete|remove|take (?:it )?away)(?: (?:it|this))?$/.test(s)) return () => { H.del(); return { say: "Taken away." }; }; if (/^(?:copy|duplicate)(?: (?:it|this))?$/.test(s)) return () => { H.dup(); return { say: "A second one is beside it." }; };
      return null;
    }
    const fill = (e, c) => { if (e.type === "shape") { e.fill = c || "none"; if (e.text && c && !dark(c) && !(st(e).color && dark(st(e).color))) st(e).color = "#111827"; else if (e.text && c && dark(c) && (e.style || {}).color === "#111827") delete e.style.color; } else if (e.type === "text") { if (c) st(e).bg = c; else delete st(e).bg; } else only(["shape"], e); };
    const mark = (e, k, v) => { const p = { b: "bold", i: "italic", u: "underline" }[k]; if (e.type === "shape" || k === "b") { if (v) st(e)[p] = 1; else delete st(e)[p]; } else { const t = { i: "em", u: "u", st: "s" }[k]; if (t && v) e.html = String(e.html || "").replace(/<(p|li|h[1-4])([^>]*)>([\s\S]*?)<\/\1>/g, `<$1$2><${t}>$3</${t}></$1>`); else if (t) e.html = String(e.html || "").replace(new RegExp(`</?${t}>`, "g"), ""); } };
    const act = (l, i, f) => ({ l, i, do: f }), easy = (l, ask) => ({ l, i: "bi-stars", ask });
    return {
      hint: "Like: larger and white", examples: ["make it larger", "white text", "move it to the middle"],
      target() {
        const s = inText(), e = el() || (H.editing && H.slide().els.find((x) => x.id === H.editing)); if (!e) return null; const box = H.stage.querySelector(`.oxs-el[data-id="${e.id}"]`); if (!box) return null;
        const q = s ? s.getRangeAt(0).getBoundingClientRect() : box.getBoundingClientRect(), t = s ? String(s).trim() : plain(e); if (H.editing && !s) return null;
        return { key: e.id + (s ? t : "") + X.cur, label: s ? `“${t.slice(0, 40)}”` : t ? `“${t.slice(0, 40)}${t.length > 40 ? "…" : ""}”` : `the ${KIND[e.type] || "thing"}`, facts: `${KIND[e.type] || ""} on slide ${X.cur + 1}`, text: t, at: `S${X.cur + 1}#${e.id}`, many: true, kind: e.type, rect: { left: q.left, right: q.right, top: q.top, bottom: Math.min(q.bottom, innerHeight - 10) } };
      },
      groups(t) {
        const T = t.kind === "text"; return [RO ? null : { t: "Look", items: [T || t.kind === "shape" ? act("Bold", "bi-type-bold", () => (inText() ? (document.execCommand("bold"), words++, { say: "Bold." }) : edit((e) => mark(e, "b", !(e.style || {}).bold), "Bold."))) : null, act("Larger", "bi-zoom-in", () => size(1.2)), act("Smaller", "bi-zoom-out", () => size(1 / 1.2)), act("Middle", "bi-align-center", () => edit(PLACE.middle, "In the middle.")), act("A second one", "bi-copy", () => { H.dup(); return { say: "A second one is beside it." }; }), act("Take away", "bi-trash3", () => { H.del(); return { say: "Taken away." }; })] },
          RO ? { t: "Ask", items: [easy("Explain", "Explain this slide in simple words.")] } : { t: "The words", items: [easy("Shorter", "Shorten this for a slide: few words, easy to see from the last row."), easy("Correct", "Correct spelling and grammar here."), easy("Catchier", "Make this catchier, without inventing facts."), { l: "Translate", i: "bi-translate", ask: LANG, fill: 1, title: "Write the language, then press Enter" }] },
          RO ? null : { t: "This slide", items: [easy("More beautiful", "Make this slide more beautiful: background, colours that fit together, sizes and places of what stands on it. The words stay."), easy("Speaker notes", "Write speaker notes for this slide."), easy("A next slide", "Make a good next slide after this one."), easy("Same look for all", "Give all slides one look: the same background and colours that fit together. The words stay.")] }].filter(Boolean);
      },
      now(s) { if (RO) return null; const run = all(s, one); return run ? { do: () => { const n = H.undone; try { run.forEach((f) => f()); } catch (e) { H.undoTo(n); throw e; } return { say: "Done." }; } } : null; },
      colour(hex, how) { if (RO) throw new Error("You can only view this presentation."); if (inText()) { document.execCommand("styleWithCSS", false, true); document.execCommand(how === "text" ? "foreColor" : "hiliteColor", false, hex || (how === "text" ? "#111827" : "transparent")); words++; return; } edit((e) => { if (how === "text") { only(["text", "shape"], e); if (hex) st(e).color = hex; else delete st(e).color; } else fill(e, hex); }); },
      mark: () => ({ n: H.undone, w: words }), back: (m) => { while (words > m.w && H.editing) { document.execCommand("undo"); words--; } H.undoTo(m.n); }, preview() { /* the box shows it */ },
    };
  }

  // ================================================================== Planner
  function plan() {
    const X = window.OXPLAN, API = "/files/planner/api/task/", esc = OX.esc, KEEP = ["title", "notes", "bucket", "position", "priority", "labels", "assignees", "start", "due", "checklist", "done", "repeat"], past = [];
    const picked = () => X.order().map((t, i) => [t, i]).filter(([t]) => X.picked.has(t.id));
    const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`, shift = (s, n) => { if (!s) return s; const [y, m, d] = s.split("-").map(Number); return iso(new Date(y, m - 1, d + n)); };
    /* the same for every marked task; what was before is kept for “take it back” */
    async function patch(fn, say) {
      const L = picked().map(([t]) => t); if (!L.length) throw new Error("Mark some tasks first."); const was = [], todo = L.map((t) => [t, fn(t)]).filter(([, p]) => p && Object.keys(p).length); if (!todo.length) throw new Error("Nothing changes with that.");
      for (const [t, p] of todo) { const o = {}; KEEP.forEach((k) => (o[k] = JSON.parse(JSON.stringify(t[k])))); was.push([t.id, Object.keys(p).concat("done" in p || "bucket" in p ? ["done", "bucket", "position"] : []).reduce((a, k) => ((a[k] = o[k]), a), {})]); const r = await OX.api(API + t.id + "/", p); Object.assign(t, r.task); if (r.repeat) X.plan.tasks.push(r.repeat); }
      past.push(was); X.render(); return { say: `${say} (${todo.length} task${todo.length === 1 ? "" : "s"})` };
    }
    const find = (list, w) => { w = w.trim().toLowerCase(); const hit = list.filter((x) => x.name.toLowerCase() === w); return hit.length ? hit : list.filter((x) => x.name.toLowerCase().split(/\s+/).some((y) => y.startsWith(w)) || x.name.toLowerCase().startsWith(w)); };
    function one(s) {
      let m; const pri = { low: 0, normal: 1, high: 2, urgent: 3 };
      if (/^(?:(?:mark|set|tick)(?: (?:it|them|these|this))?(?: (?:as|off))?(?: (?:done|finished))?|done|finished|finish(?: (?:it|them))?|complete(?: (?:it|them))?)$/.test(s)) return (t) => (t.done ? {} : { done: true }); if (/^(?:not done|(?:re)?open(?: (?:it|them))?(?: again)?|mark(?: (?:it|them))? (?:as )?not done)$/.test(s)) return (t) => (t.done ? { done: false } : {});
      if ((m = /^(?:(?:make|set|mark)(?: (?:it|them|these|this))?(?: (?:as|to))? )?(low|normal|high|urgent)(?: priority)?$/.exec(s))) return (t) => (t.priority === pri[m[1]] ? {} : { priority: pri[m[1]] });
      if ((m = /^(?:move|put|shift)(?: (?:it|them|these|this))? (?:to|into|in) (.+)$/.exec(s))) { const b = find(X.plan.buckets, m[1].replace(/^(?:the )?(?:bucket )?/, "")); if (b.length === 1) return (t) => (t.bucket === b[0].id ? {} : { bucket: b[0].id }); }
      if ((m = /^(?:give(?: (?:it|them|these|this))? to|assign(?: (?:it|them|these|this))?(?: to)?|for) (.+)$/.exec(s))) { const w = m[1].replace(/^@/, ""), p = w === "me" ? [X.me] : find(X.plan.members, w); if (p.length === 1) return (t) => (t.assignees.includes(p[0].id) ? {} : { assignees: t.assignees.concat(p[0].id) }); }
      if ((m = /^(?:label(?: (?:it|them|these|this))?(?: (?:as|with))?|tag(?: (?:it|them|these|this))?(?: (?:as|with))?|#) ?(.+)$/.exec(s))) { const l = find(X.plan.labels || [], m[1]); if (l.length === 1) return (t) => (t.labels.includes(l[0].id) ? {} : { labels: t.labels.concat(l[0].id) }); }
      if ((m = /^(?:move|delay|push|shift|postpone)(?: (?:it|them|these|this|the dates?))?(?: (?:back|by))* (\d{1,3}|a|one|two) (days?|weeks?)(?: (?:later|back))?$/.exec(s)) || (m = /^(\d{1,3}|a|one|two) (days?|weeks?) (?:later)$/.exec(s))) { const n = ({ a: 1, one: 1, two: 2 }[m[1]] || +m[1]) * (/^w/.test(m[2]) ? 7 : 1); return (t) => (t.due || t.start ? Object.assign({}, t.due ? { due: shift(t.due, n) } : {}, t.start ? { start: shift(t.start, n) } : {}) : {}); }
      if ((m = /^(?:due|by|until|for|set (?:it |them )?(?:due )?(?:to|for)|finish by)(?: on)? (.+)$/.exec(s))) { const d = X.parse("x " + m[1]); if (d.due && d.title === "x") return (t) => (t.due === d.due ? {} : { due: d.due }); }
      if (/^(?:no|remove(?: the)?) (?:date|due date|dates)$/.test(s)) return (t) => (t.due || t.start ? { due: "", start: "" } : {});
      return null;
    }
    const easy = (l, ask) => ({ l, i: "bi-stars", ask }), menu = (l, i, list, f) => ({ l, i, go: () => { const b = [...document.querySelectorAll(".eq-g button")].find((x) => x.textContent.trim() === l); OX.menu(b, list().map((x) => ({ label: x.name, on: () => f(x) }))); const M = [...document.querySelectorAll(".ox-menu")].pop(); if (M) M.style.zIndex = 1600; } });
    const say = (p) => { const box = document.querySelector(".eq [data-log]"); return p.then((r) => note(box, r.say, "ok"), (e) => note(box, e.message, "bad")); }, note = (box, t, c) => { if (!box) return; const n = document.createElement("div"); n.className = "eq-m " + c; n.innerHTML = (c === "ok" ? '<i class="bi bi-check-circle-fill"></i> ' : "") + esc(t) + (c === "ok" ? ' <button type="button" class="alt"><i class="bi bi-arrow-counterclockwise"></i> Take it back</button>' : ""); const b = n.querySelector("button"), at = past.length - 1; if (b) b.onclick = async () => { b.disabled = true; await back(at); n.textContent = "Taken back."; }; box.appendChild(n); box.parentNode.scrollTop = 1e6; };
    async function back(n) { while (past.length > n) for (const [id, o] of past.pop()) { const t = X.plan.tasks.find((x) => x.id === id); if (!t) continue; const r = await OX.api(API + id + "/", o); Object.assign(t, r.task); } X.render(); }
    return {
      hint: "Like: to Lamin, due Friday", examples: ["done", "due friday", "urgent", "one week later"],
      target() { const L = picked(); if (!L.length) return null; const R = X.rects(), r = R.length ? { left: Math.min(...R.map((x) => x.left)), top: Math.min(...R.map((x) => x.top)), right: Math.max(...R.map((x) => x.right)), bottom: Math.min(innerHeight - 10, Math.max(...R.map((x) => x.bottom))) } : null; return { key: L.map(([t]) => t.id).join(), label: L.length === 1 ? `“${L[0][0].title.slice(0, 40)}”` : `${L.length} tasks`, facts: L.length === 1 ? (X.bucket(L[0][0].bucket) || {}).name || "" : `${L.filter(([t]) => t.done).length} done`, many: true, rect: r, at: L.map(([, i]) => "T" + (i + 1)).join(", "), text: L.map(([t, i]) => `T${i + 1} ${t.title}`).join("\n") }; },
      groups: () => [{ t: "Do it now", items: [{ l: "Done", i: "bi-check2-circle", do: () => patch(one("done"), "Done") }, { l: "Urgent", i: "bi-flag-fill", do: () => patch(one("urgent"), "Urgent") }, { l: "Due tomorrow", i: "bi-calendar-event", do: () => patch(one("due tomorrow"), "Due tomorrow") }, { l: "One week later", i: "bi-calendar-plus", do: () => patch(one("one week later"), "One week later") },
        menu("Move to…", "bi-arrow-right-square", () => X.plan.buckets, (b) => say(patch((t) => (t.bucket === b.id ? {} : { bucket: b.id }), `In “${b.name}”`))), menu("Give to…", "bi-person", () => X.plan.members, (p) => say(patch((t) => (t.assignees.includes(p.id) ? {} : { assignees: t.assignees.concat(p.id) }), `For ${p.name}`))), menu("Label…", "bi-tag", () => X.plan.labels || [], (l) => say(patch((t) => (t.labels.includes(l.id) ? {} : { labels: t.labels.concat(l.id) }), `Label “${l.name}”`)))] },
        { t: "Easy thinks with you", items: [easy("Break into steps", "Break this into small steps and add them as checklist."), easy("Good dates", "Propose good dates for these tasks, one after the other, not on Sundays, and set them."), easy("Clearer titles", "Give these tasks short, clear titles that begin with what is to do."), easy("Report", "Write a short report about these tasks, to send by WhatsApp.")] }],
      now(s) { const run = all(s, one); return run ? { do: () => patch((t) => run.reduce((a, f) => Object.assign(a, f(t)), {}), "Done") } : null; },
      mark: () => past.length, back, preview(at) { const O = X.order(); X.light(at.map((a) => (O[+String(a).slice(1) - 1] || {}).id).filter(Boolean)); }, closed() { X.light([]); X.unpick(); },
    };
  }

  window.EASYTOOLS = { sheet, doc, slides, plan, looks };
})();
