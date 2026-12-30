/* Workflows: what every page shares — asking the box, dialogs, choosing people, and the map: blocks on a river.
   A line between two blocks is water; what somebody asked for is a paper boat on it. */
(() => {
  "use strict";
  const F = (window.FL = { boot: JSON.parse(document.getElementById("flBoot").textContent) });
  F.$ = (q, r) => (r || document).querySelector(q); F.$$ = (q, r) => [...(r || document).querySelectorAll(q)];
  const $ = F.$, $$ = F.$$, esc = (F.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`));
  F.calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const csrf = () => ($("[name=csrfmiddlewaretoken]") || {}).value || (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || "";
  async function ask(url, o, ms) {
    const stop = new AbortController(), t = setTimeout(() => stop.abort(), ms || 45000); let r, j;
    try { r = await fetch(url, { ...o, signal: stop.signal, credentials: "same-origin" }); j = await r.json(); } catch (_) { throw new Error(r && r.redirected ? "You were signed out. Load this page again and sign in." : "The box does not answer. Try again in a moment."); } finally { clearTimeout(t); }
    if (!r.ok) { const e = new Error(j.error || "It did not work."); e.status = r.status; throw e; }
    return j;
  }
  F.get = (w, q) => ask(`/files/flows/api/${w}/${q ? "?" + new URLSearchParams(q) : ""}`, { headers: { Accept: "application/json" } });
  F.post = (w, b, ms) => ask(`/files/flows/api/${w}/`, { method: "POST", headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(b || {}) }, ms);
  F.upload = (file, more) => { const d = new FormData(); if (file) d.append("file", file); for (const [k, v] of Object.entries(more || {})) d.append(k, v); return ask("/files/flows/upload/", { method: "POST", headers: { "X-CSRFToken": csrf() }, body: d }, 600000).then((x) => x.file); };

  // ---------------------------------------------------------------- words
  F.day = (d) => new Date(d).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  F.when = (d) => { const x = new Date(d); return `${F.day(x)}, ${x.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`; };
  F.span = (h) => (h == null ? "–" : h < 1 ? `${Math.max(1, Math.round(h * 60))} min` : h < 48 ? `${+h.toFixed(h < 10 ? 1 : 0)} h` : `${+(h / 24).toFixed(h < 240 ? 1 : 0)} days`);
  F.ago = (d) => { const h = (Date.now() - new Date(d)) / 36e5; return h < .02 ? "just now" : `${F.span(h)} ago`; };
  F.due = (d) => { if (!d) return ""; const h = (new Date(d) - Date.now()) / 36e5; return h < 0 ? `${F.span(-h)} late` : `${F.span(h)} left`; };
  F.n = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

  // ---------------------------------------------------------------- things on top
  F.toast = (t, bad) => { let b = $("#flT"); if (!b) { b = document.createElement("div"); b.id = "flT"; b.setAttribute("role", "status"); document.body.append(b); } b.textContent = t; b.className = bad ? "bad on" : "on"; if (b.showPopover) { b.popover = "manual"; try { b.hidePopover(); } catch (_) { /* closed */ } b.showPopover(); } clearTimeout(b.t); b.t = setTimeout(() => { b.className = ""; try { b.hidePopover(); } catch (_) { /* closed */ } }, bad ? 6000 : 2800); };
  F.fail = (e) => F.toast(e.message || String(e), true);
  F.open = (html, o = {}) => {
    const d = document.createElement("dialog"); d.className = "fl-dlg " + (o.cls || ""); d.innerHTML = html; document.body.append(d); d.showModal();
    d.addEventListener("close", () => { d.remove(); if (o.closed) o.closed(); }); d.addEventListener("click", (e) => { if (e.target.closest("[data-x]")) d.close(); });
    let down = null; d.addEventListener("pointerdown", (e) => { down = e.target; }); d.addEventListener("click", (e) => { if (e.target === d && down === d && !o.stay) d.close(); });
    const f = $("form", d); if (f && o.form) f.onsubmit = async (e) => { e.preventDefault(); const b = $("button:not([type=button])", f), er = $(".fl-err", d); if (b) b.disabled = true; if (er) er.textContent = ""; try { if ((await o.form(Object.fromEntries(new FormData(f)), f)) !== false) d.close(); } catch (x) { if (er) er.textContent = x.message; else F.fail(x); } if (b) b.disabled = false; };
    return d;
  };
  F.sure = (t, yes, more) => new Promise((ok) => { let r = false; const d = F.open(`<h3>${esc(t)}</h3>${more ? `<p>${esc(more)}</p>` : ""}<div class="fl-row"><button class="fl-b pri" data-y>${esc(yes || "Yes")}</button><button class="fl-b" data-x>No</button></div>`, { closed: () => ok(r) }); $("[data-y]", d).onclick = () => { r = true; d.close(); }; });
  F.drop = (el, f) => { el.addEventListener("dragover", (e) => { e.preventDefault(); el.classList.add("over"); }); el.addEventListener("dragleave", () => el.classList.remove("over")); el.addEventListener("drop", (e) => { e.preventDefault(); el.classList.remove("over"); const x = e.dataTransfer.files[0]; if (x) f(x); }); };
  // one of my files: → {id, name}
  F.file = (title, accept) => new Promise((ok) => {
    let got = null, t; const d = F.open(`<h3>${esc(title)}</h3><label class="fl-up"><input type="file" hidden${accept ? ` accept="${esc(accept)}"` : ""}><i class="bi bi-cloud-arrow-up"></i><span><b>Upload a file</b><small>or drop it here</small></span></label><input type="search" class="fl-in" placeholder="Or look in Files" aria-label="Look in Files"><div class="fl-files"></div><p class="fl-err" role="alert"></p>`, { closed: () => ok(got) });
    const up = async (f) => { $(".fl-up span", d).innerHTML = `<b>${esc(f.name)}</b><small>on its way…</small>`; try { got = await F.upload(f); d.close(); } catch (e) { $(".fl-err", d).textContent = e.message; $(".fl-up span", d).innerHTML = "<b>Upload a file</b><small>or drop it here</small>"; } };
    $("input[type=file]", d).onchange = (e) => e.target.files[0] && up(e.target.files[0]); F.drop($(".fl-up", d), up);
    const look = async (q) => { try { const r = await F.get("files", { q }); $(".fl-files", d).innerHTML = r.files.map((f) => `<button type="button" data-f="${f.id}"><i class="bi ${f.kind === "image" ? "bi-image" : "bi-file-earmark-text"}"></i> ${esc(f.name)}</button>`).join("") || "<p>Nothing found.</p>"; $$("[data-f]", d).forEach((b) => (b.onclick = () => { got = { id: b.dataset.f, name: b.textContent.trim() }; d.close(); })); } catch (e) { $(".fl-err", d).textContent = e.message; } };
    $("input[type=search]", d).oninput = (e) => { clearTimeout(t); t = setTimeout(() => look(e.target.value), 250); }; look("");
  });

  // ---------------------------------------------------------------- the house: people and seats
  F.house = F.boot.house || null;
  F.whoName = (w) => { if (w === "starter") return "Who asked"; if (w === "boss") return "Their manager"; if (w === "owner") return "Who runs this"; const h = F.house; if (w.startsWith("u:")) return (h.people.find((p) => p.id === +w.slice(2)) || { name: "Somebody" }).name; return (h.seats.find((s) => "seat:" + s.id === w) || { name: "A seat that is gone" }).name; };
  F.empty = (w) => w.startsWith("seat:") && !(F.house.seats.find((s) => "seat:" + s.id === w) || { users: [] }).users.length;
  F.seat = (s, done) => {                                                                          // who sits there
    const h = F.house, may = !s || s.mine; const d = F.open(`<form><h3>${s ? "Who sits here?" : "A new seat"}</h3><p>A seat is a role in your house. Workflows go to the seat, so nothing changes in them when somebody else sits there.</p><label>Name of the seat<input class="fl-in" name="name" required maxlength="80" value="${esc(s ? s.name : "")}"${may ? "" : " readonly"} placeholder="Finance manager"></label><fieldset class="fl-pick"><legend>People</legend>${h.people.map((p) => `<label><input type="checkbox" value="${p.id}"${s && s.users.includes(p.id) ? " checked" : ""}${may ? "" : " disabled"}> ${esc(p.name)}</label>`).join("")}</fieldset><p class="fl-err" role="alert"></p><div class="fl-row">${may ? `<button class="fl-b pri">Save</button>` : "<small>An administrator says who sits here.</small>"}<button type="button" class="fl-b" data-x>Close</button>${s && s.mine ? `<button type="button" class="fl-b red" data-del>Remove the seat</button>` : ""}</div></form>`, {
      form: async (v, f) => { const r = await F.post("house", { do: "seat", id: s ? s.id : "", name: v.name, users: $$("input[type=checkbox]:checked", f).map((i) => i.value) }); F.house = r.house; done && done("seat:" + r.id); } });
    const x = $("[data-del]", d); if (x) x.onclick = async () => { try { F.house = (await F.post("house", { do: "unseat", id: s.id })).house; d.close(); done && done(null); } catch (e) { $(".fl-err", d).textContent = e.message; } };
  };
  // chips for "who"; change(list) after every change
  F.who = (el, list, change, o = {}) => {
    const draw = () => {
      el.innerHTML = `<div class="fl-who">${list.map((w, i) => `<span class="fl-chip${F.empty(w) ? " bad" : ""}"><button type="button" data-s="${i}" title="${w.startsWith("seat:") ? "Who sits here?" : ""}"><i class="bi ${w.startsWith("seat:") ? "bi-person-workspace" : w.startsWith("u:") ? "bi-person" : "bi-person-raised-hand"}"></i> ${esc(F.whoName(w))}${F.empty(w) ? " <em>nobody yet</em>" : ""}</button><button type="button" data-r="${i}" aria-label="Remove ${esc(F.whoName(w))}"><i class="bi bi-x"></i></button></span>`).join("")}<select aria-label="${esc(o.label || "Add somebody")}"><option value="">+ ${list.length ? "Add" : "Who?"}</option><optgroup label="From the request"><option value="starter">Who asked</option><option value="boss">Their manager</option><option value="owner">Who runs this workflow</option></optgroup><optgroup label="Seats">${F.house.seats.map((s) => `<option value="seat:${s.id}">${esc(s.name)}</option>`).join("")}<option value="+">A new seat…</option></optgroup><optgroup label="People">${F.house.people.map((p) => `<option value="u:${p.id}">${esc(p.name)}</option>`).join("")}</optgroup></select></div>`;
      const put = () => { change(list); draw(); };
      $("select", el).onchange = (e) => { const v = e.target.value; if (v === "+") { e.target.value = ""; F.seat(null, (w) => { if (w) list.push(w); put(); }); } else if (v && !list.includes(v)) { list.push(v); put(); } };
      $$("[data-r]", el).forEach((b) => (b.onclick = () => { list.splice(+b.dataset.r, 1); put(); }));
      $$("[data-s]", el).forEach((b) => (b.onclick = () => { const w = list[+b.dataset.s]; if (w.startsWith("seat:")) F.seat(F.house.seats.find((s) => "seat:" + s.id === w), () => put()); }));
    }; draw();
  };

  // ---------------------------------------------------------------- the map
  const K = (F.K = { start: ["Start", "bi-play-fill", "#0b7a4b"], approve: ["Approval", "bi-person-check", "#0c4da2"], task: ["Task", "bi-clipboard-check", "#6d3fc0"], sign: ["Signature", "bi-pen", "#b7472a"], check: ["Rule", "bi-signpost-split", "#a16207"], ai: ["Easy looks", "bi-stars", "#0d8f78"], warn: ["Warning", "bi-exclamation-triangle", "#c2570c"], tell: ["Message", "bi-megaphone", "#0b7fa8"], wait: ["Wait", "bi-hourglass-split", "#5d6b64"], keep: ["Keep the record", "bi-archive", "#5d6b64"], join: ["Wait for all", "bi-sign-merge-right", "#5d6b64"], end: ["End", "bi-flag-fill", "#5d6b64"] });
  const WAYS = { start: [["out", ""]], approve: [["yes", "Approved"], ["no", "Rejected"]], task: [["out", "Done"]], sign: [["yes", "Signed"], ["no", "Declined"]], ai: [["ok", "Fits"], ["doubt", "Not sure"], ["no", "Against it"]], warn: [["out", ""]], tell: [["out", ""]], wait: [["out", ""]], keep: [["out", ""]], join: [["out", ""]], end: [] };
  F.ways = (n) => (n.kind === "check" ? [...(n.cfg.branches || []).map((b) => [b.id, b.label || "If"]), ["else", "Otherwise"]] : WAYS[n.kind]);
  const H = (F.H = 92); F.wide = (n) => Math.max(236, 104 * F.ways(n).length);                       // apps/flows/graph.py says the same
  F.color = (n) => (n.kind === "end" ? { approved: "#0b7a4b", rejected: "#b3261e" }[n.cfg.result] || "#5d6b64" : n.kind === "warn" && n.cfg.level === "red" ? "#b3261e" : K[n.kind][2]);
  F.port = (n, p) => { const w = F.ways(n), i = Math.max(0, w.findIndex((x) => x[0] === p)); return [n.x + (F.wide(n) * (i + .5)) / Math.max(1, w.length), n.y + H]; };
  const bad = (p, n) => p === "no" || (n && n.kind === "end" && n.cfg.result === "rejected");
  F.path = (a, p, b) => {                                                                          // from a way out to the top of a block
    const [x, y] = F.port(a, p), X = b.x + F.wide(b) / 2, Y = b.y;
    if (Y > y + 20) { const k = Math.min(110, Math.max(34, (Y - y) * .5)); return `M${x} ${y}C${x} ${y + k} ${X} ${Y - k} ${X} ${Y}`; }
    const s = X >= x ? 1 : -1, side = s > 0 ? Math.max(a.x + F.wide(a), b.x + F.wide(b)) + 46 : Math.min(a.x, b.x) - 46; return `M${x} ${y}C${x} ${y + 54} ${side} ${y + 54} ${side} ${(y + Y) / 2}S${X} ${Y - 54} ${X} ${Y}`;
  };
  F.sum = (n, names) => {                                                                          // one line under the title
    if (n.sum != null) return n.sum; const c = n.cfg, who = (c.who || []).map(F.house ? F.whoName : (w) => w).join(", "), q = (f) => { const m = /^days:(\w+):(\w+)$/.exec(f); return m ? "days" : { _times30: "requests in 30 days", _warnings: "warnings", _weekday: "weekday" }[f] || (names || {})[f] || f; };
    const op = { eq: "is", neq: "is not", gt: ">", gte: "≥", lt: "<", lte: "≤", has: "contains", answered: "filled in", empty: "empty", within: "in under", beyond: "in over" };
    if (n.kind === "approve" || n.kind === "sign" || n.kind === "task") return who ? who + (c.hours ? ` · ${c.hours % 24 ? c.hours + " h" : c.hours / 24 + (c.hours === 24 ? " day" : " days")}` : "") : "Who?";
    if (n.kind === "check") { const b = (c.branches || [])[0], x = b && b.if[0]; return x ? `${q(x.f)} ${op[x.op] || ""} ${x.op === "answered" || x.op === "empty" ? "" : x.v}${x.op === "within" || x.op === "beyond" ? " days" : ""}${c.branches.length > 1 || b.if.length > 1 ? " …" : ""}` : "If what?"; }
    if (n.kind === "tell") return who ? "to " + who : "Who?"; if (n.kind === "warn") return c.text || "What?"; if (n.kind === "ai") return c.ask || "Against the rules"; if (n.kind === "wait") return c.until ? `until “${(names || {})[c.until] || c.until}”` : c.hours ? `${c.hours} hours` : "How long?";
    if (n.kind === "end") return c.text || { approved: "Approved", rejected: "Rejected", done: "Finished" }[c.result]; if (n.kind === "start") return "The form is sent"; if (n.kind === "join") return "until all are here"; return "as a PDF in Files";
  };
  F.card = (n, names, o = {}) => { const w = F.wide(n), ws = F.ways(n); return `<div class="nd k-${n.kind}${o.cls ? " " + o.cls : ""}" data-n="${n.id}" style="left:${n.x}px;top:${n.y}px;width:${w}px;--c:${F.color(n)}"${o.tab ? ` tabindex="0" role="button" aria-label="${esc(K[n.kind][0] + ": " + n.title)}"` : ""}><div class="nd-in"><i class="bi ${n.kind === "end" && n.cfg.result === "rejected" ? "bi-x-lg" : n.kind === "end" && n.cfg.result === "approved" ? "bi-check-lg" : K[n.kind][1]}"></i><div><b>${esc(n.title)}</b>${F.sum(n, names) ? `<small>${esc(F.sum(n, names))}</small>` : ""}</div></div>${o.badge || ""}${ws.map(([p, t], i) => `<span class="pt${bad(p) ? " no" : ""}" data-p="${p}" style="left:${((i + .5) / ws.length) * 100}%;max-width:${Math.floor(w / ws.length) - 6}px" title="${esc(t)}">${o.ports ? "<u></u>" : ""}${t ? `<em>${esc(t)}</em>` : ""}</span>`).join("")}</div>`; };
  F.river = (g, o = {}) => { const by = Object.fromEntries(g.nodes.map((n) => [n.id, n])); return g.edges.map((e, i) => { const d = F.path(by[e.a], e.p, by[e.b]), c = (bad(e.p, by[e.b]) ? " no" : "") + (o.went ? (o.went.has(e.a + ">" + e.p) ? " went" : " dry") : ""); return `<g class="rv${c}" data-e="${i}"><path class="bed" d="${d}"/><path class="cur" d="${d}"/></g>`; }).join(""); };
  F.box = (g) => { const x = Math.min(...g.nodes.map((n) => n.x)), y = Math.min(...g.nodes.map((n) => n.y)), X = Math.max(...g.nodes.map((n) => n.x + F.wide(n))), Y = Math.max(...g.nodes.map((n) => n.y + H)); return { x, y, w: X - x, h: Y - y }; };
  F.boat = (cls) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "g"); s.setAttribute("class", "boat " + (cls || "")); s.innerHTML = '<g class="bob"><path d="M-20 -3L-7 -3L0 -19L7 -3L20 -3L11 9L-11 9Z" fill="#fff" stroke="#17352a" stroke-width="2" stroke-linejoin="round"/><path d="M-7 -3L0 3L7 -3" fill="none" stroke="#17352a" stroke-width="1.6"/><path d="M0 -19L0 3" stroke="#17352a" stroke-width="1.2" opacity=".5"/></g>'; return s; };
  F.put = (b, x, y) => b.setAttribute("transform", `translate(${x} ${y})`);
  F.sail = (b, d, ms) => new Promise((ok) => {                                                     // along one line of water
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", d); const L = p.getTotalLength(), T = F.calm ? 0 : ms || Math.min(1500, 340 + L * 2.2), t0 = performance.now();
    const f = (t) => { const k = T ? Math.min(1, (t - t0) / T) : 1, s = k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2, q = p.getPointAtLength(L * s); F.put(b, q.x, q.y - (1 - Math.abs(2 * k - 1)) * 2); if (k < 1 && b.isConnected) requestAnimationFrame(f); else ok(); }; requestAnimationFrame(f);
  });
  // a map to look at: where a request has been, and where it is
  F.look = (el, g, o) => {
    const by = Object.fromEntries(g.nodes.map((n) => [n.id, n])), b = F.box(g), pad = 46, went = new Set((o.trail || []).map(([a, p]) => a + ">" + p)), been = new Set((o.trail || []).map((t) => t[0])), here = new Set(o.now || []);
    el.innerHTML = `<div class="fl-map" style="width:${b.w + pad * 2}px;height:${b.h + pad * 2 + 20}px"><svg width="100%" height="100%"><g transform="translate(${pad - b.x} ${pad - b.y})">${F.river(g, { went })}<g class="boats"></g></g></svg><div class="nds" style="transform:translate(${pad - b.x}px,${pad - b.y}px)">${g.nodes.map((n) => F.card(n, o.names, { cls: here.has(n.id) ? "here" : been.has(n.id) ? "been" : "far" })).join("")}</div><svg class="top" width="100%" height="100%"><g transform="translate(${pad - b.x} ${pad - b.y})"></g></svg></div>`;
    const m = $(".fl-map", el), top = $(".top g", m), fit = () => { const k = Math.min(1, el.clientWidth / (b.w + pad * 2)), z = Math.max(k, .42); m.style.zoom = z; }; fit(); new ResizeObserver(fit).observe(el);
    for (const i of o.now || []) { const n = by[i]; if (!n) continue; const s = F.boat(); top.append(s); const X = n.x + F.wide(n) / 2, last = [...(o.trail || [])].reverse().map(([a, p]) => g.edges.find((e) => e.a === a && e.p === p && e.b === i)).find(Boolean); F.put(s, X, n.y - 6); if (last && !F.calm) F.sail(s, F.path(by[last.a], last.p, n), 1500).then(() => F.put(s, X, n.y - 6)); }
    const h = (o.now || [])[0] || (o.trail || []).slice(-1).map((t) => t[0])[0]; if (h && by[h]) { const z = +m.style.zoom || 1; el.scrollLeft = (by[h].x - b.x + pad + F.wide(by[h]) / 2) * z - el.clientWidth / 2; el.scrollTop = (by[h].y - b.y) * z - el.clientHeight / 2 + 60; }
  };
  F.easy = (cv, size, o) => { if (!window.EasyFur || !cv) return null; try { const e = new EasyFur(cv, { fur: "mint", shape: "fluffy", ...o, size }); e.start(); return e; } catch (_) { return null; } };
})();
