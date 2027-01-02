/* The pen of Docs and Slides (window.OXPEN): say what you want, an agent of the AI team comes and makes a draft, you look at it and put it in, ask for
   a better one, or throw it away. Nothing reaches the file before you press the button. apps/office/pen.py is the other half. */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc, DOC = window.OXDOC, DECK = window.OXSLIDES, FID = B.file && B.file.id, RO = !B.can_edit, LIKE = B.like || {};
  const P = B.pen || { on: false, why: B.guest ? "The AI team works for people with an account on this box." : "No AI agent can come here." };
  const KEY = "ox-pen-" + FID, wait = (ms) => new Promise((r) => setTimeout(r, ms));
  let box = null, D = null, job = "", trial = null, place = null;      // D: {job, wish, vers: [{id, state, …}], at}
  const cur = () => D && D.vers[D.at];
  const keepD = () => { try { const v = D && D.vers.filter((x) => x.state === "done"); v && v.length ? sessionStorage.setItem(KEY, JSON.stringify({ job: D.job, wish: D.wish, vers: v.slice(-6), at: Math.min(D.at, v.length - 1) })) : sessionStorage.removeItem(KEY); } catch (e) { /* too large: it lives as long as the page */ } };

  // ───────────────────────── who comes: small and furry, like in the AI team ─────────────────────────
  const FURS = { mint: ["#96dec0", "#183a30"], lilac: ["#c3b1ee", "#2c2150"], sun: ["#f7cf72", "#4a3206"], berry: ["#f0a0b6", "#4d1428"], snow: ["#dfe6ea", "#26323a"], night: ["#5b6a94", "#f4f6ff"] };
  const pal = (fur, busy) => { const [a, b] = FURS[fur] || FURS.mint; return `<svg class="pen-pal ${busy ? "busy" : ""}" viewBox="0 0 40 40" aria-hidden="true"><path d="M8 13 9.500 4l8 5M32 13 30.500 4l-8 5" fill="${a}"/><path d="M20 7c9 0 14 6 14 15s-5.500 13-14 13S6 31 6 22 11 7 20 7Z" fill="${a}"/><g class="eyes" fill="${b}"><circle cx="15" cy="21" r="2"/><circle cx="25" cy="21" r="2"/></g><path d="M18 26q2 1.800 4 0" stroke="${b}" stroke-width="1.600" fill="none" stroke-linecap="round"/><g class="quill"><path d="M29 33 37 20c1.500 4-.5 9.500-5 12.500Z" fill="#fff" stroke="${b}" stroke-width="1.200"/><path d="m28 35 5-8" stroke="${b}" stroke-width="1.400" stroke-linecap="round"/></g></svg>`; };

  // ───────────────────────── what it can do ─────────────────────────
  const JOBS = DOC ? { write: ["Write", "bi-pencil"], change: ["Rework", "bi-arrow-repeat"], format: ["Format", "bi-palette"] } : { deck: ["Whole presentation", "bi-collection-play"], slides: ["New slides", "bi-plus-square"], redo: ["This slide", "bi-arrow-repeat"], design: ["Design", "bi-palette"], notes: ["What I say", "bi-mic"] };
  const ASK = { write: "Write a letter to the city council that asks for a new street lamp…", change: "Make it friendlier and half as long…", format: "Elegant, dark blue, large headings, tables with stripes…", deck: "A presentation for shop owners: why Wi-Fi brings customers…", slides: "A slide that compares the three plans…", redo: "Turn it into three steps…", design: "Warm colours, playful font, for children…", notes: "Two easy sentences for each slide…" };
  const TRY = { write: [["Letter", "Write a letter to [whom] about "], ["Report", "Write a report about "], ["Go on here", "Go on writing where the mark ▮ is, in the same style: the next paragraph or two."], ["Summary", "Write a short summary of this document, for its beginning."], ["Ideas", "Give me an outline with headings and a few key words for "], ["Table", "Make a table of "]],
    change: [["Correct it", "Correct spelling and grammar. Change nothing else."], ["Shorter", "Say the same in half the words."], ["Friendlier", "Make it warmer and friendlier."], ["More formal", "Make it formal and official."], ["Plain words", "Use simple words and short sentences."], ["As a table", "Turn it into a table."], ["As points", "Turn it into clear points."], ["In French", "Translate it into French."]],
    format: [["Make it beautiful", "Make it beautiful and easy to read. Find the headings and lists that are not marked yet."], ["Official", "Like an official paper of a ministry."], ["Modern", "Modern and airy, with one strong colour."], ["Warm", "Warm earthy colours, friendly fonts."], ["For reading aloud", "Large letters and much room between the lines."], ["Save paper", "Small margins and letters, as few pages as possible."]],
    deck: [["Pitch", "A pitch that wins money for "], ["Training", "A training for new colleagues about "], ["Lesson", "A lesson for pupils about "], ["Report", "A monthly report about "]],
    slides: [["Next slide", "The slide that should come next."], ["Summary", "One slide that sums up everything so far."], ["Questions", "A slide with three questions people will ask, and the answers."], ["Numbers", "A chart slide about "]],
    redo: [["Fewer words", "Say it with half the words."], ["As steps", "Turn it into steps."], ["As cards", "Turn it into cards."], ["Stronger title", "Give it a title that says the point."]],
    design: [["Make it beautiful", "Make it beautiful. Give slides with too much text a better layout."], ["Serious", "Serious and calm, for a board meeting."], ["Bright", "Bright and friendly, for young people."], ["Dark", "Dark, for a big screen in the evening."], ["African warmth", "Warm colours and patterns from West Africa."]],
    notes: [["Write them", "What I say to each slide: two to four spoken sentences."], ["Like a story", "Tell it like a story, each slide leads to the next."], ["Very short", "Only the key words I must not forget."]] };
  const HOWS = [["shorter", "Shorter"], ["longer", "Longer"], ["simpler", "Simpler"], ["formal", "More formal"], ["warmer", "Warmer"]];

  // ───────────────────────── the document as simple text, with a mark where you are ─────────────────────────
  function md(root, mark) {
    const inl = (n) => { let o = ""; n.childNodes.forEach((k) => { if (k === mark) { o += "▮"; return; } if (k.nodeType === 3) { o += k.data.replace(/\u200b/g, ""); return; } if (k.nodeType !== 1) return; const t = k.tagName, i = inl(k); o += t === "BR" ? "\n" : /^(B|STRONG)$/.test(t) && i.trim() ? `**${i}**` : /^(I|EM)$/.test(t) && i.trim() ? `*${i}*` : t === "SUP" && k.dataset.note ? `[^ ${k.dataset.note} ]` : t === "A" ? `[${i}](${k.getAttribute("href")})` : t === "IMG" ? "[picture]" : i; }); return o; };
    const out = [], go = (n, deep) => n.childNodes.forEach((k) => {
      if (k === mark) { out.push("▮"); return; } if (k.nodeType === 3) { if (k.data.trim()) out.push(k.data.trim()); return; } if (k.nodeType !== 1) return; const t = k.tagName;
      if (/^H[1-4]$/.test(t)) out.push("#".repeat(+t[1]) + " " + inl(k).trim()); else if (t === "UL" || t === "OL") { let i = 0; out.push(Array.from(k.children).map((li) => `${"  ".repeat(deep)}${t === "OL" ? ++i + "." : li.dataset.checked ? `- [${li.dataset.checked === "true" ? "x" : " "}]` : "-"} ${inl(li).trim()}`).join("\n")); }
      else if (t === "TABLE") { if (k.matches(".t-cols")) { out.push(":::cols"); $$("td", k).forEach((c, i) => { if (i) out.push("---"); go(c, 0); }); out.push(":::"); return; } out.push($$("tr", k).map((r, i) => { const c = Array.from(r.children).map((x) => inl(x).replace(/\s+/g, " ").trim()); return `| ${c.join(" | ")} |${i ? "" : `\n|${"---|".repeat(c.length)}`}`; }).join("\n")); }
      else if (t === "BLOCKQUOTE") out.push("> " + inl(k).trim()); else if (t === "DIV") { if (k.className === "pb") out.push("[[page]]"); else { const c = { callout: "note", "callout warn": "warn", "callout ok": "ok", cover: "cover", "cover light": "cover light" }[k.className]; if (c) out.push(":::" + c); go(k, deep); if (c) out.push(":::"); } }
      else if (t === "HR") out.push("---"); else if (t === "P") { const i = inl(k).trim(); if (i) out.push(k.className ? `:::${k.className}\n${i}\n:::` : i); } else if (/^(THEAD|TBODY|TR|TD|TH)$/.test(t)) go(k, deep); else { const i = inl(k).trim(); if (i) out.push(i); }
    });
    go(root, 0); return out.join("\n\n");
  }
  const topOf = (n) => { while (n && n.parentNode && n.parentNode !== DOC.body) n = n.parentNode; return n && n.parentNode === DOC.body ? n : null; };
  const empty = () => DOC.body.textContent.replace(/\u200b/g, "").trim().length < 3 && !DOC.body.querySelector("img,table,hr");
  function where() {
    const r = DOC.hands.range; if (!r || !DOC.body.contains(r.startContainer)) return { at: DOC.body.lastElementChild, text: "" };
    if (r.collapsed) return { at: topOf(r.startContainer), text: "" };
    const a = topOf(r.startContainer), b = topOf(r.endContainer), d = document.createElement("div"); d.append(r.cloneContents());
    const whole = a !== b || r.toString().trim() === (a ? a.textContent.trim() : ""), list = []; if (whole) for (let n = a; n; n = n.nextElementSibling) { list.push(n); if (n === b) break; }
    if (whole) { const h = document.createElement("div"); list.forEach((n) => h.append(n.cloneNode(true))); return { at: b, list, text: md(h) }; }
    return { at: a, range: r.cloneRange(), text: md(d) || r.toString() };
  }
  const around = () => { if (empty()) return ""; const c = DOC.body.cloneNode(true), i = place && place.at ? Array.from(DOC.body.children).indexOf(place.at) : -1, m = document.createElement("i"); i >= 0 ? c.children[i].after(m) : c.append(m); const t = md(c, m), k = t.indexOf("▮"); return t.slice(Math.max(0, k - 7000), k + 4000); };
  const blocksOf = () => { const l = []; $$(":scope > *, :scope > ul > li, :scope > ol > li", DOC.body).forEach((n) => { if (/^(UL|OL)$/.test(n.tagName) || n.matches(".pb,hr")) return; l.push(n); }); return l; };

  // slides as text
  const words = (s) => (s.els || []).map((e) => { const d = document.createElement("div"); d.innerHTML = e.html || ""; return e.type === "text" ? ($$("li", d).length ? $$("li", d).map((x) => "- " + x.textContent).join("\n") : d.textContent.trim()) : e.type === "table" ? (e.rows || []).map((r) => `| ${r.join(" | ")} |`).join("\n") : e.type === "chart" ? "[chart] " + (((e.chart || {}).cats || []).join(", ")) : e.text && e.type === "shape" ? e.text : ""; }).filter(Boolean);
  const deckText = () => DECK.deck.slides.map((s, i) => { const w = words(s); return `# ${w[0] || "(no words)"}\n${w.slice(1).join("\n")}${i === DECK.cur ? "\n▮" : ""}`; }).join("\n\n").slice(0, 11000);
  const fresh = () => DECK.deck.slides.length === 1 && /^(Title\s*Subtitle)?$/.test(words(DECK.deck.slides[0]).join(" ").trim());

  // ───────────────────────── asking, and following ─────────────────────────
  async function ask(wish, how) {
    const old = how !== undefined && cur() && cur().state === "done" ? cur() : null, j = old ? D.job : job;
    if (trial) untry();
    if (DOC && !old) place = where(); if (!old && j === "change" && !(place && place.text)) { OX.toast("Mark the piece you want changed first.", "warn"); return; }
    const q = { file: FID, job: j, wish: wish || (old ? D.wish : ""), how: how || "", title: $("#oxName").value, prev: old ? old.text : "", but: old && how === "better" && old.by ? [old.by] : [] };
    if (DOC) { if (j === "write") q.around = around(); if (j === "change") q.text = old ? D.text : place.text; if (j === "format") { q.look = DOC.more.doc.look || null; q.blocks = blocksOf().map((n, i) => ({ i, t: n.tagName === "LI" ? "li" : n.className && n.tagName === "P" ? n.className : n.tagName.toLowerCase(), text: n.textContent.trim().slice(0, 150) })); } }
    else { q.cur = D && old ? D.cur : DECK.cur; if (["redo", "notes", "design"].includes(j)) q.content = { slides: DECK.deck.slides, themeName: DECK.deck.themeName, theme: DECK.deck.theme }; if (j === "slides" || (j === "deck" && !fresh())) q.around = deckText(); const n = box && $("[name=n]", box); if (j === "deck" && n) q.n = +n.value || 0; }
    const v = { id: "", state: "wait" }; if (!old) D = { job: j, wish, vers: [], at: 0, text: q.text, cur: DECK ? DECK.cur : 0 }; else if (wish) D.wish = D.wish + "\n" + wish;
    D.vers = [...D.vers.filter((x) => x.state === "done"), v]; D.at = D.vers.length - 1; draw();
    try { v.id = (await OX.api("/files/office/api/pen/", q)).id; } catch (e) { v.state = "bad"; v.error = e.message; return draw(); }
    for (let i = 0; i < 1500 && D && D.vers.includes(v) && v.state === "wait"; i++) {
      await wait(i < 20 ? 800 : 1800); if (!D || !D.vers.includes(v)) return; let r;
      try { r = await OX.api(`/files/office/api/pen/${v.id}/`); } catch (e) { if (e.offline) continue; r = { state: "bad", error: e.message }; }
      if (v.state !== "wait") return; const was = JSON.stringify([v.html, v.titles, v.who]); Object.assign(v, r); delete v.ok;
      if (v.state !== "wait") { if (D.vers[D.at] === v || v.state === "done") D.at = D.vers.indexOf(v); keepD(); draw(); if (v.state === "done" && (j === "format")) tryOn(); } else if (was !== JSON.stringify([v.html, v.titles, v.who])) live();
    }
  }
  function halt() { const v = cur(); if (v && v.state === "wait") { if (v.id) OX.api(`/files/office/api/pen/${v.id}/`, {}).catch(() => {}); D.vers = D.vers.filter((x) => x !== v); D.at = Math.max(0, D.vers.length - 1); if (!D.vers.length) D = null; } draw(); }

  // ───────────────────────── trying a format on the page itself ─────────────────────────
  const ROLE = { h1: "h1", h2: "h2", h3: "h3", p: "p", lead: "p", small: "p", quote: "blockquote" };
  function roles(map) {
    const l = blocksOf(), by = Object.entries(map || {}).map(([i, r]) => [l[+i], r]).filter(([n]) => n && !n.closest("table,div.cover"));
    const sw = (n, tag) => { const e = document.createElement(tag); e.append(...n.childNodes); if (n.getAttribute("style")) e.setAttribute("style", n.getAttribute("style")); if (/^H/.test(tag.toUpperCase())) { $$("b,strong", e).forEach((b) => { if (b.textContent.trim() === e.textContent.trim()) b.replaceWith(...b.childNodes); }); $$("span", e).forEach((s) => { s.style.fontSize = ""; s.style.fontFamily = ""; if (!s.getAttribute("style")) s.replaceWith(...s.childNodes); }); } return e; };
    for (const [n, r] of by) {
      if (n.tagName === "LI") { if (r === "ul" || r === "ol") { const u = n.parentNode; if (u.tagName.toLowerCase() !== r && !u.dataset.type) u.replaceWith(sw(u, r)); } continue; }
      if (r === "ul" || r === "ol") { const li = sw(n, "li"); li.innerHTML = li.innerHTML.replace(/^(\s|&nbsp;)*(?:[-–•*·▪]|\d{1,2}[.)]|[a-z][)])(\s|&nbsp;)+/i, ""); const pr = n.previousElementSibling; if (pr && pr._pen === r) { pr.append(li); n.remove(); } else { const u = document.createElement(r); u._pen = r; u.append(li); n.replaceWith(u); } continue; }
      if (["note", "warn", "ok"].includes(r)) { if (n.tagName === "P") { const d = document.createElement("div"); d.className = r === "note" ? "callout" : "callout " + r; n.replaceWith(d); d.append(n); } continue; }
      if (!ROLE[r] || n.tagName === "TABLE" || n.tagName === "DIV") continue; if (r === "quote") { if (n.tagName === "BLOCKQUOTE") continue; const q = document.createElement("blockquote"); n.replaceWith(q); q.append(sw(n, "p")); continue; }
      const e = n.tagName.toLowerCase() === ROLE[r] ? n : sw(n, ROLE[r]); if (r === "lead" || r === "small") e.className = r; else e.removeAttribute("class"); if (e !== n) n.replaceWith(e);
    }
  }
  function tryOn() {
    const v = cur(), X = DOC.more; if (!v || v.state !== "done") return; if (trial) untry();
    const text = X.body.textContent.replace(/\s+/g, ""); trial = { html: plainHtml(), look: X.doc.look, page: Object.assign({}, X.doc.page), numbers: X.doc.numbers, mark: X.doc.mark }; X.trying = X.current(); X.body.contentEditable = "false"; document.body.classList.add("pen-trying");
    roles(v.roles); const now = X.body.textContent.replace(/\s+/g, ""), bare = (t) => t.replace(/[-–•*·▪\d.)]/g, ""); if (bare(now) !== bare(text)) { X.body.innerHTML = trial.html; v.lost = 1; }
    if (v.look) X.doc.look = v.look; Object.assign(X.doc.page, v.page || {}); if ("numbers" in v) X.doc.numbers = v.numbers; if (v.mark) X.doc.mark = v.mark; X.applyPage(); trial.now = { html: plainHtml(), look: X.doc.look, page: X.doc.page, numbers: X.doc.numbers, mark: X.doc.mark }; draw();
  }
  const plainHtml = () => DOC.body.innerHTML.replace(/ ?class="pen-new"/g, "").replace(/ pen-new\b/g, "");
  const wearIt = (t) => { const X = DOC.more; if (X.body.innerHTML !== t.html) X.body.innerHTML = t.html; ["look", "mark"].forEach((k) => { if (t[k]) X.doc[k] = t[k]; else delete X.doc[k]; }); X.doc.page = Object.assign({}, t.page); X.doc.numbers = t.numbers; X.applyPage(); };
  function untry(keepIt) { const X = DOC.more, t = trial; if (!t) return; trial = null; if (!keepIt) wearIt(t); X.trying = null; X.body.contentEditable = "true"; document.body.classList.remove("pen-trying"); if (keepIt) { wearIt(t.now); X.dirty(); X.undoToast("Your document is dressed. The words are the same.", () => { wearIt(t); X.dirty(); }); } }

  // ───────────────────────── putting it in ─────────────────────────
  const glow = (l) => { l.forEach((n) => n.classList && n.classList.add("pen-new")); setTimeout(() => l.forEach((n) => { if (n.classList) { n.classList.remove("pen-new"); if (!n.className) n.removeAttribute("class"); } }), 2600); };
  function putDoc(how) {
    const v = cur(), X = DOC.more, before = { html: plainHtml(), look: X.doc.look, page: Object.assign({}, X.doc.page), numbers: X.doc.numbers, mark: X.doc.mark }, h = document.createElement("div"); h.innerHTML = X.clean(v.html || ""); let kids = Array.from(h.childNodes).filter((n) => n.nodeType === 1 || n.textContent.trim());
    if (!kids.length) return; const was = empty();
    if (D.job === "change" && place && place.range && kids.length === 1 && kids[0].tagName === "P" && X.body.contains(place.range.startContainer)) { const f = document.createDocumentFragment(); kids = Array.from(kids[0].childNodes); f.append(...kids); place.range.deleteContents(); place.range.insertNode(f); }
    else if (D.job === "change" && place && (place.list || place.at) && X.body.contains((place.list || [place.at])[0])) { const l = place.list || [place.at]; l[0].before(...kids); l.forEach((n) => n.remove()); }
    else if (how === "all" || was) { X.body.replaceChildren(...kids); if (v.look && (was || how === "all")) X.doc.look = OXW.named(v.look) || X.doc.look; X.applyPage(); }
    else { const at = place && place.at && X.body.contains(place.at) ? place.at : X.body.lastElementChild; at.after(...kids); if (at.tagName === "P" && !at.textContent.trim() && !at.querySelector("img")) at.remove(); }
    const first = kids.find((n) => n.nodeType === 1); if (first) first.scrollIntoView({ block: "center", behavior: "smooth" }); D = null; keepD(); close(); X.dirty(); glow(kids);
    X.undoToast("It is in your document.", () => { wearIt(before); X.dirty(); });
  }
  function putSlides(how) {
    const v = cur(), H = DECK.hands, d = DECK.deck, off = v.off || [], j = D.job; H.snap(); const k = H.undone - 1;
    if (j === "design") { if (v.theme) { d.themeName = v.theme; } d.theme = v.theme ? v.own || {} : Object.assign({}, d.theme, v.own); if ("plain" in v) d.plain = v.plain; if (v.moves) d.transition = v.moves; Object.entries(v.changed || {}).forEach(([i, s]) => { if (d.slides[+i] && !off.includes(+i)) d.slides[+i] = Object.assign({}, s, { notes: d.slides[+i].notes }); }); }
    else if (j === "notes") Object.entries(v.notes || {}).forEach(([i, t]) => { if (d.slides[+i - 1] && !off.includes(+i)) d.slides[+i - 1].notes = t; });
    else {
      const fre = (s) => Object.assign({}, s, { id: OX.uid("s"), els: s.els.map((e) => Object.assign({}, e, { id: OX.uid("e") })) }), l = v.slides.filter((_s, i) => !off.includes(i)).map(fre); if (!l.length) return;
      if (j === "redo") d.slides.splice(D.cur, 1, Object.assign(l[0], { id: d.slides[D.cur].id })); else if (how === "all" || (j === "deck" && fresh())) { d.slides.splice(0, d.slides.length, ...l); } else d.slides.splice(Math.min(D.cur, d.slides.length - 1) + 1, 0, ...l);
      if (j === "deck" && (v.wear || v.theme)) { d.themeName = v.wear || v.theme; d.theme = {}; }
    }
    const to = j === "redo" ? D.cur : j === "slides" || (j === "deck" && how !== "all" && d.slides.length > v.slides.length) ? D.cur + 1 : 0; D = null; keepD(); close(); OXS.fonts(d); H.changed(); DECK.go(to);
    $$(".ox-toast").forEach((x) => $("[data-u]", x) && x.remove());
    const t = OX.toast(`It is in your presentation. <button class="btn btn-sm btn-light ms-2 py-0" data-u>Take back</button>`, "ok", 9000); $("[data-u]", t).onclick = () => { t.remove(); H.undoTo(Math.max(0, k)); };
  }

  // ───────────────────────── the card ─────────────────────────
  const thumb = (s, i, off, pick) => `<label class="pen-th ${off ? "off" : ""}"><div class="t" data-s="${i}"></div>${pick ? `<input type="checkbox" data-pick="${i}" ${off ? "" : "checked"}><span>${i + 1}</span>` : ""}</label>`;
  const themed = (v) => { const d = DECK.deck; return D.job === "design" ? { themeName: v.theme || d.themeName, theme: v.theme ? v.own || {} : Object.assign({}, d.theme, v.own), plain: "plain" in v ? v.plain : d.plain } : D.job === "deck" ? { themeName: v.wear || v.theme, theme: {} } : d; };
  function body(v) {
    if (v.state === "wait") return `<div class="pen-work">${pal(v.fur, true)}<div><b>${esc(v.who || "The AI team")}</b> <span>${v.who ? { write: "writes for you", change: "reworks your text", format: "chooses fonts and colours", deck: "plans your slides", slides: "makes your slides", redo: "turns the slide around", notes: "thinks about what you say", design: "looks for the right colours" }[D.job] : "sends somebody"}…</span><small>${v.where === "box" ? "The box's own AI: nothing leaves the box. It takes its time." : v.blind ? "Only your words were sent, not the file." : ""}</small></div></div><div data-live></div>`;
    if (v.state === "bad") return `<p class="pen-bad"><i class="bi bi-emoji-frown"></i> ${esc(v.error || "That did not work.")}</p>`;
    const by = `<p class="pen-by">${pal(v.fur)}<span>${v.say ? esc(v.say) : `Draft by <b>${esc(v.who || "the AI team")}</b>. Nothing is in your file yet.`}</span></p>`;
    if (D.job === "format") return by + `<p class="small text-muted mb-1">You see it on the page now. ${v.lost ? "Headings and lists stay as they were. " : ""}<button class="pen-hold" data-hold><i class="bi bi-eye"></i> Hold to see it before</button></p>`;
    if (DOC) return by + `<div class="pen-paper"><div class="xd-body" data-page></div></div>`;
    if (D.job === "notes") return by + `<div class="pen-notes">${Object.entries(v.notes || {}).map(([i, t]) => `<label><input type="checkbox" data-pick="${i}" ${(v.off || []).includes(+i) ? "" : "checked"}><div><b>Slide ${i}</b><p>${esc(t)}</p></div></label>`).join("")}</div>`;
    const th = D.job === "deck" ? `<div class="pen-wear"><label>Theme <select class="form-select form-select-sm" data-wear>${Object.entries(OXS.THEMES).map(([k, t]) => `<option value="${k}" ${(v.wear || v.theme) === k ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label></div>` : "";
    const l = D.job === "design" ? DECK.deck.slides.slice(0, 12).map((s, i) => [v.changed && v.changed[i] && !(v.off || []).includes(i) ? v.changed[i] : s, i]) : v.slides.map((s, i) => [s, i]); v.show = l;
    return by + th + `<div class="pen-thumbs ${l.length === 1 ? "one" : ""}">${l.map(([s, i]) => thumb(s, i, (v.off || []).includes(i), D.job !== "redo" && (D.job !== "design" || (v.changed && v.changed[i])))).join("")}</div>`;
  }
  function acts(v) {
    if (v.state === "wait") return `<button class="btn btn-sm btn-light" data-x="stop"><i class="bi bi-stop-fill"></i> Stop</button>`;
    if (v.state === "bad") return `<button class="btn btn-sm btn-primary" data-x="again">Try again</button><button class="btn btn-sm btn-light" data-x="away">Close it</button>`;
    const main = D.job === "format" ? "Keep this look" : D.job === "design" ? "Use this design" : D.job === "notes" ? "Put them in" : D.job === "redo" ? "Use this slide" : D.job === "change" ? "Put it in place" : "Put it in", other = (D.job === "write" && !empty()) || (D.job === "deck" && !fresh());
    return `<button class="btn btn-sm btn-primary" data-x="put"><i class="bi bi-check-lg"></i> ${main}</button>${other ? `<button class="btn btn-sm btn-light" data-x="all">Instead of everything</button>` : ""}<button class="btn btn-sm btn-light" data-x="better"><i class="bi bi-stars"></i> Make it better</button><button class="btn btn-sm btn-light" data-x="away"><i class="bi bi-trash"></i> Throw away</button>`;
  }
  function draw() {
    if (!box) return; const v = cur(), j = D ? D.job : job, n = D ? D.vers.length : 0, typed = $("[name=w]", box), was = typed && typed.value, hot = document.activeElement === typed;
    const sel = DOC && !D ? where() : null;
    box.innerHTML = `<header>${v && v.state !== "bad" ? "" : pal("mint")}<h6>${D ? JOBS[j][0] : "What shall the AI team do?"}</h6>${n > 1 ? `<span class="pen-vers"><button data-x="prev" ${D.at ? "" : "disabled"} aria-label="The draft before"><i class="bi bi-chevron-left"></i></button>${D.at + 1} of ${n}<button data-x="next" ${D.at < n - 1 ? "" : "disabled"} aria-label="The next draft"><i class="bi bi-chevron-right"></i></button></span>` : ""}<button class="btn-close btn-sm" data-x="close" aria-label="Close"></button></header>
      ${!P.on ? `<div class="pen-off"><p>${esc(P.why || "No AI agent can come now.")}</p>${P.fix ? `<a class="btn btn-sm btn-light" href="${P.fix}" target="_blank">Open the settings</a>` : P.away ? "" : `<p class="small text-muted">An administrator of the box can change that.</p>`}<p class="mt-2">Without AI: ${DOC ? `<button class="btn btn-sm btn-light" data-x="look">Choose a look</button> <button class="btn btn-sm btn-light" data-x="pieces">Ready pieces</button>` : `<button class="btn btn-sm btn-light" data-x="ideas">Ideas for this slide</button>`}</p></div>`
      : D ? `<div class="pen-body">${body(v)}</div><div class="pen-acts">${acts(v)}</div>${v.state === "done" ? `<div class="pen-hows">${(["format", "design"].includes(j) ? [["", "Calmer", "Calmer, with less colour"], ["", "Bolder", "Bolder and with more contrast"], ["", "Other fonts", "Keep it, but choose other fonts"]] : HOWS).map(([k, l, w]) => `<button data-how="${k}" ${w ? `data-wish="${w}"` : ""}>${l}</button>`).join("")}</div>` : ""}`
      : `<div class="pen-tabs" role="tablist">${Object.entries(JOBS).map(([k, [l, i]]) => `<button role="tab" aria-selected="${k === j}" data-job="${k}"><i class="bi ${i}"></i>${l}</button>`).join("")}</div>${j === "change" ? `<p class="pen-sel">${sel && sel.text ? `<i class="bi bi-quote"></i> ${esc(sel.text.replace(/[*#]/g, "").slice(0, 150))}${sel.text.length > 150 ? "…" : ""}` : `<i class="bi bi-cursor-text"></i> Mark the words you want changed, then tell me.`}</p>` : ""}`}
      ${P.on && (!v || v.state === "done") ? `<form class="pen-ask"><textarea name="w" rows="${D ? 1 : 3}" maxlength="5000" placeholder="${D ? "Or say what should be different…" : esc(ASK[j])}"></textarea><button class="btn btn-primary" aria-label="Ask"><i class="bi bi-arrow-up"></i></button></form>` : ""}
      ${P.on && !D ? `<div class="pen-try">${TRY[j].map(([l, t], i) => `<button data-try="${i}" title="${esc(t)}">${l}</button>`).join("")}</div>${j === "deck" ? `<label class="pen-n">About <input type="number" name="n" min="3" max="30" value="10" class="form-control form-control-sm"> slides</label>` : ""}
        <footer><button data-x="like"><i class="bi bi-heart"></i> How I always want it</button><span>${P.blind ? "The agents may not read your files here; they get only your words." : P.home ? "Only the box's own AI reads this. It stays here, and takes its time." : "Agents of this box's AI team"}</span></footer>` : ""}`;
    const w = $("[name=w]", box); if (w) { if (was && hot) { w.value = was; } const size = () => { w.style.height = "auto"; w.style.height = Math.min(180, w.scrollHeight + 2) + "px"; }; w.oninput = size; w.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); w.form.requestSubmit(); } }; w.form.onsubmit = (e) => { e.preventDefault(); const t = w.value.trim(); if (!t && !["format", "design", "notes"].includes(j)) return w.focus(); ask(t, D ? "" : undefined); }; if (hot || !D) setTimeout(() => w.focus({ preventScroll: true })); }
    fill(v); live(); wire();
  }
  function fill(v) {
    if (!v || v.state !== "done") return; const p = $("[data-page]", box);
    if (p) { p.innerHTML = DOC.clean(v.html || ""); OXW.wear(p, (empty() && v.look && OXW.named(v.look)) || DOC.more.doc.look); }
    if (DECK && v.show) { const d = themed(v); OXS.fonts(Object.assign({}, d, { slides: v.show.map((x) => x[0]) })); $$("[data-s]", box).forEach((h, k) => OXS.render(h, v.show[k][0], d, { width: h.clientWidth || 190, plain: true })); }
  }
  function live() {
    const h = box && $("[data-live]", box), v = cur(); if (!h || !v) return; const w = $(".pen-work b", box); if (w && v.who && w.textContent !== v.who) return draw();
    if (v.html) { let p = $(".xd-body", h); if (!p) { h.innerHTML = `<div class="pen-paper"><div class="xd-body"></div></div>`; p = $(".xd-body", h); OXW.wear(p, DOC.more.doc.look || OXW.named("office")); } p.innerHTML = DOC.clean(v.html); const s = p.parentElement; s.scrollTop = s.scrollHeight; }
    else if (v.titles) h.innerHTML = `<ol class="pen-titles">${v.titles.map((t) => `<li>${esc(t)}</li>`).join("")}</ol>`;
  }
  const ACT = {
    close: () => close(), stop: halt, put: () => (D.job === "format" ? (untry(true), (D = null), keepD(), close()) : DOC ? putDoc() : putSlides()), all: () => (DOC ? putDoc("all") : putSlides("all")), better: () => ask("", "better"),
    away: () => { if (trial) untry(); const back = D && D.wish, j = D && D.job; D = null; keepD(); job = j || job; draw(); const w = $("[name=w]", box); if (w && back) w.value = back; }, again: () => { const w = D.wish, j = D.job; if (D.vers.length > 1) { D.vers = D.vers.filter((x) => x.state === "done"); D.at = D.vers.length - 1; draw(); } else { D = null; job = j; ask(w); } },
    prev: () => { D.at--; draw(); if (D.job === "format") tryOn(); }, next: () => { D.at++; draw(); if (D.job === "format") tryOn(); }, look: () => { close(); DOC.more.look(); }, pieces: () => { close(); DOC.more.blocks(); }, ideas: () => { close(); DECK.ideas(); },
    like: async () => { const r = await OX.dialog({ title: "How I always want it", icon: "bi-heart", body: `<p class="small text-muted">The agents mind this every time they write or format for you: your language, your tone, how you sign, what you never want.</p><textarea class="form-control" name="a" rows="5" maxlength="800" placeholder="British English. Short sentences. Dates like 2 January 2027. I sign as …">${esc(LIKE.always || "")}</textarea>`, buttons: [{ label: "Cancel", value: false }, { label: "Keep", value: true, cls: "btn-primary" }] }); if (r && r.value) try { Object.assign(LIKE, (await OX.api("/files/office/api/like/", { always: r.form.a })).like); OX.toast("Kept.", "ok"); } catch (e) { OX.fail(e); } },
  };
  function wire() {
    $$("[data-x]", box).forEach((b) => (b.onclick = () => ACT[b.dataset.x]())); $$("[data-job]", box).forEach((b) => (b.onclick = () => { job = b.dataset.job; draw(); }));
    $$("[data-how]", box).forEach((b) => (b.onclick = () => ask(b.dataset.wish || "", b.dataset.how)));
    $$("[data-try]", box).forEach((b) => (b.onclick = () => { const t = TRY[job][+b.dataset.try][1], w = $("[name=w]", box); if (/\s$/.test(t)) { w.value = t; w.focus(); w.setSelectionRange(t.length, t.length); } else ask(t); }));
    $$("[data-pick]", box).forEach((c) => (c.onchange = () => { const v = cur(), i = +c.dataset.pick; v.off = (v.off || []).filter((x) => x !== i); if (!c.checked) v.off.push(i); draw(); }));
    const we = $("[data-wear]", box); if (we) we.onchange = () => { cur().wear = we.value; keepD(); fill(cur()); };
    const ho = $("[data-hold]", box); if (ho) { const a = (e) => { e.preventDefault(); if (trial) wearIt(trial); }, b = () => { if (trial) wearIt(trial.now); }; ho.onpointerdown = a; ho.onpointerup = b; ho.onpointerleave = b; ho.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") a(e); }; ho.onkeyup = b; }
    $$("button", box).forEach((b) => b.addEventListener("mousedown", (e) => { if (!b.dataset.hold) e.preventDefault(); }));
  }
  function open(j, wish) {
    if (RO) return OX.toast("You can only read this file."); if (!D && DOC) place = where();
    job = j || (D ? D.job : DOC ? (place.text && place.text.length > 3 ? "change" : job === "change" ? "write" : job || "write") : job || (fresh() ? "deck" : "slides")); if (j && D && D.job !== j) { if (trial) untry(); D = null; }
    if (!box) { box = document.createElement("section"); box.className = "pen" + (DECK ? " wide" : ""); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "The pen of the AI team"); document.body.append(box); box.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } }); }
    draw(); if (wish) ask(wish);
  }
  function close() { if (!box) return; if (trial) untry(); box.remove(); box = null; if (DOC) DOC.body.focus({ preventScroll: true }); badge(); }
  function badge() { const b = $(".pen-open"); if (b) b.classList.toggle("has", !!(D && D.vers.length)); }
  if (DECK) document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j" && !$(".xp-show")) { e.preventDefault(); open(); } });
  window.OXPEN = { open, close, get draft() { return D; }, pal };
  if (B.guest) $$(".pen-open,[data-a=ideas]").forEach((x) => x.remove());                 // a visitor of a share link: the AI team works for people of this box
  // a wish brought along from the gallery, or a draft from before the page was loaded again
  try {
    const w = sessionStorage.getItem("ox-wish-" + FID), k = sessionStorage.getItem(KEY);
    if (w && !RO) { sessionStorage.removeItem("ox-wish-" + FID); setTimeout(() => open(DOC ? "write" : "deck", w), 300); } else if (k) { D = JSON.parse(k); if (!JOBS[D.job]) D = null; badge(); }
  } catch (e) { /* */ }
})();
