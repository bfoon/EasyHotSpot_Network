/* Sentences → formulas (static/office/wish.js), run by tests/test_formula_wishes.py. Prints one JSON list of what is wrong. */
const path = require("path"), root = path.join(__dirname, "..", "static", "office");
global.window = global; global.document = {}; require(path.join(root, "formula.js")); require(path.join(root, "wish.js"));
const F = OXF, W = OXWISH;
function hands(rows, sel, bold = true) {
  const cells = {}; rows.forEach((row, r) => row.forEach((v, c) => { if (v === "" || v === undefined || v === null) return; const t = F.typed(v), x = t.f ? { f: t.f } : { v: t.v }; if (t.fmt) x.s = { fmt: t.fmt }; if (!r && bold) x.s = Object.assign(x.s || {}, { b: 1, bg: "#0b7a4b" }); cells[F.ref(c, r)] = x; }));
  const book = { sheets: [{ name: "A", cells }], fns: {} }, eng = new F.Book(book), sh = () => book.sheets[0];
  const H = { S: { sel: F.range(sel), hidden: new Set() }, F, eng, si: 0, sh, cell: (c, r) => cells[F.ref(c, r)], val: (c, r) => eng.get(0, c, r), ref: F.ref, snap() {}, changed() { eng.cache.clear(); eng.recalc(); }, extent: () => { let c = -1, r = -1; for (const k in cells) { const p = F.split(k); c = Math.max(c, p[0]); r = Math.max(r, p[1]); } return { c, r }; }, setCell: (c, r, t) => { const x = F.typed(t), k = F.ref(c, r), s = (cells[k] || {}).s; if (!x) return delete cells[k]; cells[k] = Object.assign(x.f ? { f: x.f } : { v: x.v }, s ? { s: Object.assign({}, s) } : {}); } };
  eng.recalc(); return H;
}
const LEAVE = [["Number", "Your name", "Kind of leave?", "First day away", "Last day away", "Anything your manager should know?", "Doctor's note, if you are sick"], ["1", "Awa", "Sick", "'2026-12-01", "'2026-12-04"], ["2", "Lamin", "Annual", "2026-12-07", "2026-12-18"], ["3", "Fatou", "Annual"]];
const EMPTY = [LEAVE[0]];
const SHOP = [["Item", "Town", "Status", "Price", "Cost", "Quantity", "Due date"], ["Rice", "Banjul", "Paid", "1450", "1200", "3", "2026-11-01"], ["Oil", "Brikama", "Open", "350", "300", "10", "2027-01-20"], ["Tea", "Banjul", "Paid", "90", "60", "0", "2026-12-30"]];
const STAFF = [["First name", "Last name", "Date of birth", "Basic salary", "Allowance", "Clock in", "Clock out"], ["Awa", "Jallow", "1990-05-01", "12000", "1500", "8:00", "17:30"], ["Lamin", "Ceesay", "1985-02-11", "9000", "0", "22:00", "6:00"]];
const D = (a, b, x) => `=IF(OR(${a}="",${b}=""),"",${x})`, O = (a, x) => `=IF(${a}="","",${x})`;
const cases = [   // rows, marked, words, formula or null, where
  [EMPTY, "D3:E3", "I want to now how many days leave is taken the result should be put on Col H", D("D2", "E2", "E2-D2+1"), "H2"],
  [LEAVE, "D3:E3", "I want to now how many days leave is taken the result should be put on Col H", D("D2", "E2", "E2-D2+1"), "H2"],
  [LEAVE, "D2:E4", "how many days", D("D2", "E2", "E2-D2+1"), "H2"], [LEAVE, "D2", "number of days away in column H", D("D2", "E2", "E2-D2+1"), "H2"],
  [LEAVE, "A1", "count the days from first day away to last day away", D("D2", "E2", "E2-D2+1"), "H2"], [LEAVE, "D2:E4", "working days", D("D2", "E2", "NETWORKDAYS(D2,E2)"), "H2"],
  [LEAVE, "D2:E4", "how many days without weekends, put it in H", D("D2", "E2", "NETWORKDAYS(D2,E2)"), "H2"], [LEAVE, "D2:E4", "nights", D("D2", "E2", "E2-D2"), "H2"],
  [LEAVE, "D2:E4", "difference between D and E in days", D("D2", "E2", "E2-D2+1"), "H2"], [LEAVE, "H2", "days of leave", D("D2", "E2", "E2-D2+1"), "H2"],
  [LEAVE, "D2:E4", "how many people are on annual leave", null], [LEAVE, "C2", "how many are annual", '=COUNTIF(C$2:C$4,"Annual")', "C5"],
  [LEAVE, "C2", "count where kind of leave is sick", '=COUNTIF(C$2:C$4,"Sick")', "C5"], [LEAVE, "D2:E4", "how many days leave is left of 21", null],
  [SHOP, "D2", "price minus cost", D("D2", "E2", "D2-E2"), "H2"], [SHOP, "D2", "price times quantity in H", D("D2", "F2", "D2*F2"), "H2"], [SHOP, "D2", "profit", null], [SHOP, "D2:E4", "profit", D("D2", "E2", "D2-E2"), "H2"],
  [SHOP, "D2", "multiply price by quantity", D("D2", "F2", "D2*F2"), "H2"], [SHOP, "D2", "multiply price with quantity", D("D2", "F2", "D2*F2"), "H2"], [SHOP, "D2", "(price - cost) x quantity", '=IF(OR(D2="",E2="",F2=""),"",(D2-E2)*F2)', "H2"],
  [SHOP, "D2", "total of price", "=SUM(D$2:D$4)", "D5"], [SHOP, "D2:D4", "average", "=AVERAGE(D$2:D$4)", "D5"], [SHOP, "D2", "sum of price where status is paid", '=SUMIF(C$2:C$4,"Paid",D$2:D$4)', "D5"],
  [SHOP, "D2", "total price where status is paid and town is banjul in J2", '=SUMIFS(D$2:D$4,C$2:C$4,"Paid",B$2:B$4,"Banjul")', "J2"], [SHOP, "D2", "total price for banjul", '=SUMIF(B$2:B$4,"Banjul",D$2:D$4)', "D5"], [SHOP, "D2", "how many are paid", '=COUNTIF(C$2:C$4,"Paid")', "C5"],
  [SHOP, "D2", "how many rows where price is more than 100", '=COUNTIF(D$2:D$4,">100")', "D5"], [SHOP, "D2", "highest price", "=MAX(D$2:D$4)", "D5"], [SHOP, "D2", "15% of price", O("D2", "D2*15%"), "H2"], [SHOP, "D2", "add 15% vat to the price", O("D2", "D2*(1+15%)"), "H2"],
  [SHOP, "D2", "price less 10%", O("D2", "D2*(1-10%)"), "H2"], [SHOP, "D2", "price plus 10 percent", O("D2", "D2*(1+10%)"), "H2"], [SHOP, "D2", "if price is more than 100 write high otherwise low", O("D2", 'IF(D2>100,"High","Low")'), "H2"],
  [SHOP, "D2", "if status is paid then yes else no", O("C2", 'IF(C2="Paid","Yes","No")'), "H2"], [SHOP, "D2", "days until due date", O("G2", "G2-TODAY()"), "H2"], [SHOP, "G2", "days overdue", O("G2", "MAX(0,TODAY()-G2)"), "H2"],
  [SHOP, "D2:D4", "share of the total", O("D2", "D2/SUM($D$2:$D$4)"), "H2"], [SHOP, "D2:D4", "rank", O("D2", "RANK(D2,$D$2:$D$4)"), "H2"], [SHOP, "D2:D4", "running total", O("D2", "SUM(D$2:D2)"), "H2"], [SHOP, "D2", "cost as a percentage of price", D("E2", "D2", 'IF(D2=0,"",E2/D2)'), "H2"], [SHOP, "D2", "D - E", D("D2", "E2", "D2-E2"), "H2"],
  [SHOP, "D2", "column D minus column E into column J", D("D2", "E2", "D2-E2"), "J2"], [SHOP, "D2", "D2*F2", D("D2", "F2", "D2*F2"), "H2"], [SHOP, "D2", "prise minus cost", D("D2", "E2", "D2-E2"), "H2"],
  [SHOP, "D2", "price minus cost but only for shops that my uncle owns", null], [SHOP, "D2", "commission of 5% above 1000 and 3% below", null], [SHOP, "D2", "colour the paid rows", null], [SHOP, "D2", "what stands out?", null], [SHOP, "D2", "make it nicer", null], [SHOP, "D2", "price of gold today", null], [SHOP, "D2", "total price where status is lost", null], [SHOP, "D2", "explain this formula", null], [SHOP, "D2", "price", null], [SHOP, "D2", "sum of price except oil", null], [SHOP, "D2", "how many shops are there in Banjul and Serrekunda", null],
  [STAFF, "C2", "age", O("C2", 'DATEDIF(C2,TODAY(),"Y")'), "H2"], [STAFF, "A2", "how old is each person", O("C2", 'DATEDIF(C2,TODAY(),"Y")'), "H2"], [STAFF, "A2:B3", "full name", '=TRIM(A2&" "&B2)', "H2"], [STAFF, "A2", "join first name and last name", '=TRIM(A2&" "&B2)', "H2"],
  [STAFF, "D2", "basic salary plus allowance", D("D2", "E2", "D2+E2"), "H2"], [STAFF, "D2:E3", "total for each person", '=IF(COUNT(D2:E2)=0,"",SUM(D2:E2))', "H2"], [STAFF, "F2:G3", "hours worked", D("F2", "G2", "ROUND(MOD(G2-F2,1)*24,2)"), "H2"], [STAFF, "D2", "average salary", "=AVERAGE(D$2:D$3)", "D4"], [STAFF, "D2", "total salary bill for next year with a raise", null],
];
const bad = []; let ms = 0;
for (const [rows, sel, words, want, at] of cases) { let got = null, H; try { H = hands(rows, sel); const T = W.table(H); const t0 = performance.now(); got = W.read(words, T); ms = Math.max(ms, performance.now() - t0); if (got) F.parse(got.f); } catch (e) { bad.push([words, "broke: " + e.stack.slice(0, 200)]); continue; } if ((got ? got.f : null) !== want) bad.push([words, got && got.f, want]); else if (got && F.ref(got.c, got.r) !== at) bad.push([words, "goes to " + F.ref(got.c, got.r), at]); }
{ const H = hands(LEAVE, "D3:E3"), T = W.table(H), w = W.read("how many days, in col H", T), p = W.put(H, w, T), v = ["H1", "H2", "H3", "H4"].map((k) => { const [c, r] = F.split(k); return H.val(c, r); }); if (JSON.stringify(v) !== '["Days away",4,12,""]') bad.push(["put", v, p]); if (H.cell(7, 1).s.fmt !== "0" || !H.cell(7, 0).s.b) bad.push(["looks", H.cell(7, 1)]); if (W.taken(H, w, T) !== 3) bad.push(["taken", W.taken(H, w, T)]); }
{ const H = hands(LEAVE, "D3:E3"), T = W.table(H), w = W.read("working days", T), t = W.taste(H, w, T); if (t.length !== 2 || t[0].v !== "4" || H.cell(7, 1)) bad.push(["taste", t]); }
{ const w = W.read("working days", W.table(hands(LEAVE, "D3:E3"))); if (w.l !== "Only Monday to Friday") bad.push(["name of the way back", w.l]); }
console.log(JSON.stringify({ bad, ms: Math.round(ms * 10) / 10, n: cases.length }, null, 1));
