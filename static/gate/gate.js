/* The setup gate: the key opens it; behind it you choose, and see each module slide into the box. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)], esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const B = JSON.parse($("#boot").textContent), body = document.body, gate = $("#gate"), room = $("#room"), small = matchMedia("(max-width:900px)"), KIT = Object.fromEntries(B.kits.map((k) => [k.key, k]));
  const S = { kits: [], on: new Set(), hand: {}, shelf: B.shelf || [], taptap: B.taptap }; let step = "", poll = 0;
  let fur = null; try { fur = new window.EasyFur($("#easy"), { fur: "mint", shape: "fluffy", wear: "none", size: small.matches ? .36 : .92 }); fur.start(); } catch (e) { /* without him it works too */ }
  addEventListener("pointermove", (e) => fur && fur.look && fur.look(e.clientX, e.clientY), { passive: true });
  let hush = 0; const say = (t, mood, act) => { const p = $("#say"); if (p.textContent === t) return; p.textContent = t; if (!fur) return; if (mood) fur.mood(mood); if (act) fur.act(act); fur.talking = true; clearTimeout(hush); hush = setTimeout(() => { fur.talking = false; }, 260 + t.length * 34); };
  const send = async (url, data, json) => { let r; try { r = await fetch(url, { method: data ? "POST" : "GET", credentials: "same-origin", headers: { "X-CSRFToken": $("[name=csrfmiddlewaretoken]").value, Accept: "application/json", ...(json ? { "Content-Type": "application/json" } : {}) }, body: data ? (json ? JSON.stringify(data) : new URLSearchParams(data)) : undefined }); } catch (e) { return { error: "The box does not answer. Is the cable or the Wi-Fi still connected?" }; } return r.json().catch(() => ({ error: "Something went wrong. Load the page again." })); };

  // ---------------------------------------------------------------- the key
  const key = $("#key"), cells = $$(".cells span"), plain = (t) => t.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 6); let asking = false;
  const show = () => { const t = plain(key.value); cells.forEach((c, i) => { c.textContent = t[i] || ""; c.classList.toggle("f", !!t[i]); c.classList.toggle("at", i === Math.min(t.length, 5)); }); return t; };
  key.oninput = () => { if (show().length === 6) knock(); else $("#lock .err").textContent = ""; }; $("#lock").onsubmit = (e) => { e.preventDefault(); knock(); };
  async function knock() {
    const t = plain(key.value); if (asking || t.length < 6) return; asking = true; const r = await send("/welcome/key/", { key: t }); asking = false;
    if (!r.ok) { $("#lock .err").textContent = r.error; $("#lock").classList.remove("no"); void $("#lock").offsetWidth; $("#lock").classList.add("no"); key.value = ""; show(); key.focus(); return; }
    S.shelf = r.shelf; S.taptap = r.taptap; enter();
  }
  function enter(now) { body.classList.add("turned"); setTimeout(() => { body.classList.add("leaving"); room.inert = false; go("kits"); mix(); say("Come in! I am Easy. What shall we do together?", "happy", "wave"); setTimeout(() => gate.classList.add("gone"), 1500); }, now ? 60 : 620); ask(); }
  // TapTap may answer a moment later: then the trials are known
  function ask() { clearTimeout(poll); if (S.taptap) return; poll = setTimeout(async () => { const r = await send("/welcome/shelf/"); if (r.ok) { S.shelf = r.shelf; S.taptap = r.taptap; if (step === "inside") mods(); } ask(); }, 6000); }

  // ---------------------------------------------------------------- steps
  const ORDER = ["kits", "inside", "place", "you"];
  function go(s) {
    step = s; body.dataset.step = s; const at = ORDER.indexOf(s); $$(".pane").forEach((p) => p.classList.toggle("on", p.dataset.pane === s)); $$("#path li").forEach((l, i) => { l.className = i < at ? "was" : i === at ? "on" : ""; i === at ? l.setAttribute("aria-current", "step") : l.removeAttribute("aria-current"); });
    const p = $(`[data-pane=${s}]`); $(".err", p).textContent = ""; if (s === "inside") mods(); scrollTo({ top: 0 }); const f = $("input:not([type=checkbox])", p); (f && !small.matches ? f : $("h1", p)).focus({ preventScroll: true });
    if (s === "inside") say(trials().length ? "Some of these cost money later. You try them first, for free." : "Take something out, or put more in.", "calm", "nod"); if (s === "place") say("Every box needs a good name.", "listen"); if (s === "you") say("Choose a password that only you know. I am not looking.", "think");
  }
  const bad = (p, r) => { $(".err", p).textContent = r.error; const f = r.field && $(`[name=${r.field}]`, p); $$(".wrong", p).forEach((x) => x.classList.remove("wrong")); if (f) { f.classList.add("wrong"); f.focus(); } say(r.field === "password" ? "Hm. Somebody could guess that one." : "Wait, something is missing.", "worried", "shake"); };
  $$(".back").forEach((b) => (b.onclick = () => go(ORDER[ORDER.indexOf(step) - 1])));
  $$(".pane").forEach((p) => { p.oninput = (e) => { e.target.classList.remove("wrong"); $(".err", p).textContent = ""; }; p.onsubmit = (e) => { e.preventDefault(); const s = p.dataset.pane; if (s === "kits" && !S.kits.length) return bad(p, { error: "Choose at least one. You can change it later." }); if (s === "place" && !$("[name=name]", p).value.trim()) return bad(p, { error: "Give the box a name.", field: "name" }); if (s === "you") return finish(p); go(ORDER[ORDER.indexOf(s) + 1]); }; });

  // ---------------------------------------------------------------- what for
  $("#kits").innerHTML = B.kits.map((k) => `<button type="button" class="kit" data-k="${k.key}" aria-pressed="false" style="--k:${k.color}"><i class="bi ${k.icon}"></i><span><b>${esc(k.name)}</b><small>${esc(k.line)}</small></span></button>`).join("");
  $("#kits").onclick = (e) => { const b = e.target.closest(".kit"); if (!b) return; const k = b.dataset.k, on = !S.kits.includes(k); S.kits = on ? [...S.kits, k] : S.kits.filter((x) => x !== k); b.setAttribute("aria-pressed", on); $(".err", b.closest("form")).textContent = ""; S.hand = {}; mix(); if (on) say(KIT[k].say, "happy", "hop"); };
  const able = (m) => m.how !== "no" && m.how !== "off", owner = (m) => S.kits.map((k) => KIT[k]).find((k) => k.modules.includes(m.key));
  function mix() { S.on = new Set(S.shelf.filter((m) => able(m) && (S.hand[m.key] ?? (m.base || !!owner(m)))).map((m) => m.key)); const c = S.kits.length ? KIT[S.kits[S.kits.length - 1]].color : "#2fd27d"; document.documentElement.style.setProperty("--c", c); fill(); }
  const trials = () => S.shelf.filter((m) => S.on.has(m.key) && m.how === "trial");
  // each module is a small cartridge in the front of the box
  const slots = $("#slots"); slots.innerHTML = "<i></i>".repeat(27);
  function fill() {
    const want = [...S.on], places = [...slots.children]; let n = 0; places.forEach((i) => { const b = $("b:not(.out)", i); if (b && !S.on.has(b.dataset.k)) { b.classList.add("out"); b.style.setProperty("--n", 0); setTimeout(() => b.remove(), 260); } });
    const there = new Set($$("#slots b:not(.out)").map((b) => b.dataset.k));
    want.filter((k) => !there.has(k)).forEach((k) => { let i = places.find((x) => !$("b:not(.out)", x)); if (!i) { i = document.createElement("i"); slots.append(i); places.push(i); } const m = S.shelf.find((x) => x.key === k), o = owner(m), b = document.createElement("b"); b.dataset.k = k; b.style.cssText = `--k:${o ? o.color : "#8fb8a4"};--n:${n++}`; b.innerHTML = `<i class="bi ${esc(m.icon)}" style="all:unset;font-family:bootstrap-icons"></i>`; b.firstChild.className = `bi ${m.icon}`; i.append(b); });
    $("#count").textContent = `${S.on.size} modules`;
  }

  // ---------------------------------------------------------------- what is inside
  const NOTE = { trial: (m) => [`Free for ${m.days} days, then you decide`, "t"], pay: () => ["Needs a subscription. It waits for you", "t"], local: () => ["Works on this box. From far away with a subscription", ""], off: (m) => [m.why || "Not offered for this box", ""], no: (m) => [m.why, ""] };
  function mods() {
    const top = $("#mods").scrollTop, G = [["For your work", (m) => owner(m)], ["Always good to have", (m) => !owner(m) && m.base], ["More, if you like", (m) => !owner(m) && !m.base]];
    $("#mods").innerHTML = G.map(([t, f]) => { const r = S.shelf.filter(f); return r.length ? `<h2>${t}</h2><div class="mods">${r.map((m) => { const o = owner(m), n = NOTE[m.how] ? NOTE[m.how](m) : [m.desc.split(/[.:]\s/)[0], ""]; return `<label class="mod${able(m) ? "" : " no"}" title="${esc(m.desc)}" style="${o ? `--k:${o.color}` : ""}"><i class="bi ${esc(m.icon)}"></i><span><b>${esc(m.name)}</b><small class="${n[1]}">${esc(n[0])}</small></span><input type="checkbox" value="${m.key}"${S.on.has(m.key) ? " checked" : ""}${able(m) ? "" : " disabled"}></label>`; }).join("")}</div>` : ""; }).join("");
    $("#mods").scrollTop = top; lead();
  }
  const lead = () => { const t = trials().length; $("#insideLead").textContent = t ? `${t === 1 ? "One module costs" : `${t} modules cost`} money. The free trial starts by itself, and nothing is charged without your yes.` : S.taptap ? "All of it is on from the start. Nothing here costs anything now." : "All of it is on from the start. If a module has a free trial, it starts by itself when the box is online."; };
  $("#mods").onchange = (e) => { const k = e.target.value; S.hand[k] = e.target.checked; mix(); lead(); if (fur) fur.act(e.target.checked ? "nod" : "shake"); };

  // ---------------------------------------------------------------- the business, and you
  const MONEY = [["GMD", "Dalasi"], ["XOF", "CFA franc (West)"], ["XAF", "CFA franc (Central)"], ["GNF", "Guinean franc"], ["SLE", "Leone"], ["NGN", "Naira"], ["GHS", "Cedi"], ["MRU", "Ouguiya"], ["LRD", "Liberian dollar"], ["CVE", "Escudo"], ["MAD", "Moroccan dirham"], ["KES", "Kenyan shilling"], ["UGX", "Ugandan shilling"], ["TZS", "Tanzanian shilling"], ["RWF", "Rwandan franc"], ["ZAR", "Rand"], ["EGP", "Egyptian pound"], ["ETB", "Birr"], ["EUR", "Euro"], ["USD", "US dollar"], ["GBP", "Pound"], ["INR", "Rupee"], ["AED", "UAE dirham"]];
  if (!MONEY.some((m) => m[0] === B.currency)) MONEY.unshift([B.currency, ""]); $("[name=currency]").innerHTML = MONEY.map(([c, n]) => `<option value="${esc(c)}"${c === B.currency ? " selected" : ""}>${esc(c)}${n ? ` · ${esc(n)}` : ""}</option>`).join("");
  const nm = $("[name=name]"), plate = () => { $("#plate").textContent = nm.value.trim() || "My box"; }; nm.value = B.name; nm.addEventListener("input", plate); plate();
  const full = $("[name=full]"), user = $("[name=username]"), pw = $("[name=password]"); let own = false; user.addEventListener("input", () => { own = !!user.value; }); full.addEventListener("input", () => { if (!own) user.value = full.value.trim().split(/\s+/)[0].normalize("NFD").replace(/[^A-Za-z0-9]/g, "").toLowerCase(); });
  $("#eye").onclick = () => { const s = pw.type === "password"; pw.type = s ? "text" : "password"; $("#eye i").className = `bi bi-eye${s ? "-slash" : ""}`; $("#eye").setAttribute("aria-label", s ? "Hide the password" : "Show the password"); };
  pw.addEventListener("input", () => { const v = pw.value, kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((x) => x.test(v)).length, n = !v ? 0 : v.length < 8 ? 1 : Math.min(4, 1 + (v.length >= 12) + (v.length >= 16) + (kinds > 1) + (kinds > 2)), m = $("#meter"); m.style.setProperty("--m", ["", "#ff9c8f", "#ffb454", "#b6e36a", "#2fd27d"][n]); $$("i", m).forEach((x, i) => x.classList.toggle("on", i < n)); $("span", m).textContent = ["", v.length < 8 ? "At least 8 signs" : "Easy to guess", "It works", "Good", "Very strong"][n]; });

  async function finish(p) {
    const go_ = $(".go", p); go_.disabled = true; $(".err", p).textContent = ""; say("One moment. I put everything in its place.", "think");
    const r = await send("/welcome/", { kits: S.kits, modules: [...S.on], name: nm.value, phone: $("[name=phone]").value, currency: $("[name=currency]").value, full: full.value, username: user.value.trim(), password: pw.value }, true); go_.disabled = false;
    if (!r.ok) { if (r.field === "name" || r.field === "currency") { go("place"); return bad($("[data-pane=place]"), r); } if (r.field === "key") return location.reload(); return bad(p, r); }
    say(`Welcome home${full.value.trim() ? ", " + full.value.trim().split(/\s+/)[0] : ""}!`, "proud", "cheer"); pw.value = ""; room.inert = true; body.classList.remove("turned");
    $("#lock").innerHTML = `<div class="ring"><i class="bi bi-check-lg"></i></div><h1>${esc(nm.value.trim())} is ready</h1><p>${r.trials.length ? `The free trial of ${esc(r.trials.join(", "))} starts now.` : "Sign in once, and it is yours."}</p>`;
    setTimeout(() => { gate.classList.remove("gone"); void gate.offsetWidth; body.classList.remove("leaving"); setTimeout(() => location.assign(r.next), 3000); }, 1500);
  }
  show(); if (B.inside) enter(true); else key.focus();
})();
