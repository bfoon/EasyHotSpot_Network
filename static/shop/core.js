/* What the till and the manager's pages share: asking the box, money, pictures for products, barcodes, receipts on paper. */
(() => {
  "use strict";
  const boot = JSON.parse(document.getElementById("shopBoot").textContent), S = (window.SH = { boot, cfg: boot.cfg });
  S.$ = (q, r) => (r || document).querySelector(q); S.$$ = (q, r) => [...(r || document).querySelectorAll(q)];
  const esc = (S.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`));
  S.csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (S.$("[name=csrfmiddlewaretoken]") || {}).value || "";
  class Away extends Error {}
  S.Away = Away;
  async function ask(url, o, ms) {
    const stop = new AbortController(), t = setTimeout(() => stop.abort(), ms || 15000); let r, j;
    try { r = await fetch(url, { ...o, signal: stop.signal, credentials: "same-origin" }); j = await r.json(); } catch (_) { if (r && r.redirected) { const e = new Error("You were signed out. Load this page again and sign in. The basket is kept."); e.status = 401; throw e; } if (r && r.status < 500) { throw new Error("The box did not understand."); } throw new Away("The box does not answer."); } finally { clearTimeout(t); }
    if (r.status >= 502) throw new Away("The box does not answer.");
    if (!r.ok) { const e = new Error(j.error || "It did not work."); e.status = r.status; throw e; }
    return j;
  }
  S.get = (w, q) => ask(`/files/shop/api/${w}/${q ? "?" + new URLSearchParams(q) : ""}`, { headers: { Accept: "application/json" } });
  S.post = (w, b, ms) => ask(`/files/shop/api/${w}/`, { method: "POST", headers: { "X-CSRFToken": S.csrf(), "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(b || {}) }, ms);
  S.r2 = (n) => Math.round((+n + Number.EPSILON * Math.sign(n || 1)) * 100) / 100;
  S.money = (n) => S.r2(n || 0).toLocaleString("en", { minimumFractionDigits: S.r2(n || 0) % 1 ? 2 : 0, maximumFractionDigits: 2 });
  S.cash = (n) => `${S.cfg.cur} ${S.money(n)}`; S.n = (n) => (+n || 0).toLocaleString("en", { maximumFractionDigits: 3 });
  S.time = (d) => new Date(d).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  S.day = (d) => new Date(d).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  S.id = () => (crypto.randomUUID ? crypto.randomUUID() : [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join(""));
  S.toast = (t, bad) => { let b = S.$("#shT"); if (!b) { b = document.createElement("div"); b.id = "shT"; b.setAttribute("role", "status"); document.body.append(b); } b.textContent = t; b.className = bad ? "bad on" : "on"; if (b.showPopover) { b.popover = "manual"; try { b.hidePopover(); } catch (_) { /* not shown */ } b.showPopover(); } clearTimeout(S.toast.t); S.toast.t = setTimeout(() => { b.className = ""; if (b.hidePopover) try { b.hidePopover(); } catch (_) { /* gone */ } }, bad ? 4600 : 2200); };

  /* a dialog: S.open(html, {form: f(data, form)}) → the element */
  S.open = (html, o = {}) => {
    const d = document.createElement("dialog"); d.className = "sh-dlg " + (o.cls || ""); d.innerHTML = html; document.body.append(d); d.showModal();
    d.addEventListener("close", () => { d.remove(); if (o.closed) o.closed(); }); S.$$("[data-x]", d).forEach((b) => (b.onclick = () => d.close()));
    let down = null; d.addEventListener("pointerdown", (e) => { down = e.target; }); d.addEventListener("click", (e) => { if (e.target === d && down === d && !o.stay) d.close(); }); if (o.stay) d.addEventListener("cancel", (e) => e.preventDefault());
    const f = S.$("form", d); if (f && o.form) f.onsubmit = async (e) => { e.preventDefault(); const b = e.submitter || S.$("button:not([type=button])", f), er = S.$(".sh-err", d); if (b) b.disabled = true; if (er) er.textContent = ""; try { if ((await o.form(Object.fromEntries(new FormData(f)), f, b)) !== false) d.close(); } catch (x) { if (er) er.textContent = x.message; else S.toast(x.message, 1); } if (b) b.disabled = false; };
    return d;
  };
  S.sure = (t, yes) => new Promise((ok) => { let r = false; const d = S.open(`<h3>${esc(t)}</h3><div class="sh-row"><button class="sh-b pri" data-y>${esc(yes || "Yes")}</button><button class="sh-b" data-x>No</button></div>`, { closed: () => ok(r) }); S.$("[data-y]", d).onclick = () => { r = true; d.close(); }; });

  /* sounds: a scan, a wrong one, and money */
  let au; S.beep = (k) => { try { au = au || new (window.AudioContext || window.webkitAudioContext)(); const seq = { ok: [[1320, 0, .07]], bad: [[220, 0, .16], [180, .17, .2]], paid: [[880, 0, .09], [1175, .09, .09], [1568, .18, .22]] }[k]; for (const [f, t, l] of seq) { const o = au.createOscillator(), g = au.createGain(); o.type = k === "bad" ? "square" : "sine"; o.frequency.value = f; g.gain.setValueAtTime(.12, au.currentTime + t); g.gain.exponentialRampToValueAtTime(.001, au.currentTime + t + l); o.connect(g).connect(au.destination); o.start(au.currentTime + t); o.stop(au.currentTime + t + l); } } catch (_) { /* no sound here */ } };

  /* a picture for what has none, guessed from its name */
  const G = "rice🍚 bread🍞 tapalapa🥖 baguette🥖 milk🥛 egg🥚 sugar🧂 salt🧂 oil🫗 butter🧈 cheese🧀 onion🧅 tomato🍅 potato🥔 pepper🌶️ garlic🧄 carrot🥕 cabbage🥬 lettuce🥬 banana🍌 mango🥭 orange🍊 apple🍎 lemon🍋 watermelon🍉 coconut🥥 grape🍇 peanut🥜 groundnut🥜 fish🐟 bonga🐟 shrimp🦐 chicken🍗 meat🥩 beef🥩 sausage🌭 burger🍔 pizza🍕 sandwich🥪 shawarma🌯 chips🍟 noodle🍜 indomie🍜 spaghetti🍝 pasta🍝 macaroni🍝 soup🍲 biscuit🍪 cookie🍪 cake🍰 donut🍩 candy🍬 sweet🍬 chocolate🍫 gum🍬 ice🧊 yoghurt🥣 yogurt🥣 cereal🥣 honey🍯 jam🍓 mayonnaise🥫 ketchup🥫 sardine🥫 tin🥫 coffee☕ nescafe☕ tea🍵 attaya🍵 water💧 juice🧃 coke🥤 cola🥤 fanta🥤 sprite🥤 soda🥤 drink🥤 malt🥤 beer🍺 soap🧼 omo🧺 detergent🧺 bleach🧴 shampoo🧴 lotion🧴 cream🧴 perfume🌸 toothpaste🪥 brush🪥 tissue🧻 toilet🧻 diaper🍼 pampers🍼 baby🍼 candle🕯️ match🔥 lighter🔥 charcoal🔥 gas🔥 battery🔋 bulb💡 lamp💡 torch🔦 cable🔌 charger🔌 plug🔌 phone📱 credit📱 sim📱 earphone🎧 headset🎧 speaker🔊 radio📻 laptop💻 mouse🖱️ keyboard⌨️ usb💾 memory💾 printer🖨️ print🖨️ copy📄 paper📄 book📚 notebook📓 pen🖊️ pencil✏️ scissors✂️ glue🧴 bag👜 plastic🛍️ shirt👕 dress👗 trouser👖 shoe👟 sandal🩴 slipper🩴 hat🧢 cap🧢 watch⌚ glasses🕶️ umbrella☂️ bucket🪣 broom🧹 mop🧹 pot🍲 pan🍳 plate🍽️ cup🥤 spoon🥄 knife🔪 chair🪑 mattress🛏️ paint🎨 cement🧱 nail🔩 screw🔩 hammer🔨 tool🔧 tyre🛞 medicine💊 paracetamol💊 tablet💊 bandage🩹 mask😷 wifi📶 internet📶 voucher🎟️ ticket🎟️ haircut💈 repair🔧 delivery🛵 cigarette🚬 flour🌾 couscous🌾 millet🌾 maize🌽 corn🌽 beans🫘 toy🧸 ball⚽ gift🎁 flower💐 key🔑 lock🔒 fuel⛽ petrol⛽".split(" ").map((x) => { const m = x.match(/^([a-z]+)(.+)$/); return [m[1], m[2]]; });
  S.guess = (name) => { const w = String(name || "").toLowerCase().match(/[a-z]+/g) || []; for (const x of w) { const h = G.find(([k]) => x === k || x === k + "s" || x === k + "es" || (k.length > 4 && x.startsWith(k))); if (h) return h[1]; } return ""; };
  S.pic = (p, cats) => { const c = (cats || []).find((x) => x.id === p.cat), g = p.icon || S.guess(p.name); return p.photo ? `<span class="sh-pic"><img src="${esc(p.photo)}" alt="" loading="lazy"></span>` : `<span class="sh-pic${g ? "" : " let"}" style="--c:${esc(c ? c.color : "#0f766e")}">${g ? esc(g) : esc((p.name || "?").trim().slice(0, 2))}</span>`; };

  /* barcodes as SVG: EAN-13 where the number is one, else Code 128 */
  const L = "0001101 0011001 0010011 0111101 0100011 0110001 0101111 0111011 0110111 0001011".split(" "), R = L.map((s) => s.replace(/./g, (c) => (c === "0" ? "1" : "0"))), GG = R.map((s) => [...s].reverse().join("")), PAR = "LLLLLL LLGLGG LLGGLG LLGGGL LGLLGG LGGLLG LGGGLL LGLGLG LGLGGL LGGLGL".split(" ");
  const C128 = "212222222122222221121223121322131222122213122312132212221213221312231212112232122132122231113222123122123221223211221132221231213212223112312131311222321122321221312212322112322211212123212321232121111323131123131321112313132113132311211313231113231311112133112331132131113123113321133121313121211331231131213113213311213131311123311321331121312113312311332111314111221411431111111224111422121124121421141122141221112214112412122114122411142112142211241211221114413111241112134111111242121142121241114212124112124211411212421112421211212141214121412121111143111341131141114113114311411113411311113141114131311141411131211412211214211232".match(/.{6}/g), STOP = "2331112";
  const bits = (code) => {
    const sum = (d) => (10 - ([...d].reduce((a, x, i) => a + x * (i % 2 ? 3 : 1), 0) % 10)) % 10;
    if (/^\d{13}$/.test(code) && sum(code.slice(0, 12)) === +code[12]) { const p = PAR[+code[0]]; return "101" + [...code.slice(1, 7)].map((x, i) => (p[i] === "L" ? L : GG)[+x]).join("") + "01010" + [...code.slice(7)].map((x) => R[+x]).join("") + "101"; }
    const v = [104, ...[...code].map((c) => { const n = c.charCodeAt(0) - 32; return n < 0 || n > 94 ? 0 : n; })], chk = v.reduce((a, x, i) => a + x * (i || 1), 0) % 103;
    return [...v, chk].map((x) => C128[x]).concat(STOP).map((s) => [...s].map((w, i) => (i % 2 ? "0" : "1").repeat(+w)).join("")).join("");
  };
  S.bits = bits;
  S.barcode = (code, h = 46) => { const b = bits(code); let o = "", i = 0; while (i < b.length) { let n = 1; while (b[i + n] === b[i]) n++; if (b[i] === "1") o += `<rect x="${i}" width="${n}" height="${h}"/>`; i += n; } return `<svg viewBox="-8 0 ${b.length + 16} ${h}" preserveAspectRatio="none" class="bc" shape-rendering="crispEdges">${o}</svg>`; };

  /* paper: a page of its own in a hidden frame, printed as it is */
  S.print = (html, css) => new Promise((ok) => {
    const f = document.createElement("iframe"); f.style.cssText = "position:fixed;left:-9999px;top:0;width:420px;height:700px;border:0"; document.body.append(f); const d = f.contentDocument; d.open(); d.write(`<!doctype html><meta charset="utf-8"><title> </title><style>*{box-sizing:border-box;margin:0}body{font:12.5px/1.35 system-ui,Arial,sans-serif;color:#000}${css || ""}</style>${html}`); d.close();
    const go = () => { S.lastPrint = d.body.innerText; f.contentWindow.focus(); f.contentWindow.print(); setTimeout(() => { f.remove(); ok(); }, 1500); }, im = [...d.images]; Promise.all(im.map((i) => (i.complete ? 1 : new Promise((r) => { i.onload = i.onerror = r; })))).then(() => setTimeout(go, 60));
  });
  const NAMES = { cash: "Cash", wave: "Wave", qmoney: "QMoney", afrimoney: "Afrimoney", card: "Card", bank: "Bank transfer", later: "Pay later" }; S.mname = (m) => NAMES[m] || m;
  S.receipt = (s) => {
    const c = S.cfg, w = c.paper === 58 ? 48 : 72, row = (a, b, x) => `<div class="r ${x || ""}"><span>${a}</span><b>${b}</b></div>`, back = s.of;
    return S.print(`<main><h1>${esc(c.name)}</h1>${c.address ? `<p>${esc(c.address)}</p>` : ""}${c.phone ? `<p>Tel ${esc(c.phone)}</p>` : ""}${c.tin ? `<p>TIN ${esc(c.tin)}</p>` : ""}<hr>${back ? `<h2>RETURN of ${esc(back)}</h2>` : ""}${row(esc(s.number), `${S.day(s.at)} ${S.time(s.at)}`)}${s.customer ? row("Customer", esc(s.customer)) : ""}<hr>${s.lines.map((l) => `<div class="l"><div>${esc(l.name)}</div>${row(`${S.n(l.qty)} × ${S.money(l.price)}${l.disc > 0 ? ` − ${S.money(l.disc)}` : ""}`, S.money(l.total))}${(l.codes || []).map((k) => `<div class="k">${esc(k)}</div>`).join("")}</div>`).join("")}<hr>${row("TOTAL", S.cash(s.total), "t")}${s.vat ? row(`VAT ${S.n(s.vatRate)} % in it`, S.money(s.vat)) : ""}${s.pays.map((p) => row(esc(S.mname(p.m)), S.money(p.amount))).join("")}${s.given > 0 ? row("Given", S.money(s.given)) + row("Change", S.money(s.given - s.pays.filter((p) => p.m === "cash").reduce((a, p) => a + +p.amount, 0))) : ""}<hr>${s.url ? `<img src="/files/shop/qr.png?t=${encodeURIComponent(s.url.split("/")[3])}">` : ""}<p>${esc(c.footer)}</p><p class="s">Served by ${esc(s.user || c.me)}</p></main>`,
      `@page{size:${c.paper}mm auto;margin:0}main{width:${w}mm;margin:2mm auto 8mm;text-align:center}h1{font-size:16px}h2{font-size:13px}hr{border:0;border-top:1px dashed #000;margin:5px 0}.r{display:flex;justify-content:space-between;gap:8px;text-align:left}.l{text-align:left;margin-bottom:3px}.t{font-size:17px}.k{font:700 17px monospace;text-align:center;border:1px solid #000;padding:2px;margin:2px 0}img{width:24mm;margin:4px}.s{font-size:10.5px}`);
  };
  S.labels = (list) => S.print(list.flatMap(([p, n]) => Array(n).fill(`<section><b>${esc(p.name)}</b><strong>${esc(S.cash(p.price))}</strong>${p.code ? `${S.barcode(p.code)}<small>${esc(p.code)}</small>` : ""}</section>`)).join(""), "@page{margin:6mm}body{display:flex;flex-wrap:wrap;gap:2mm}section{width:46mm;height:30mm;border:1px dotted #999;padding:1.5mm;text-align:center;display:flex;flex-direction:column;overflow:hidden;break-inside:avoid}b{font-size:11px;line-height:1.15;max-height:2.3em;overflow:hidden}strong{font-size:17px}.bc{width:100%;flex:1;min-height:0}small{font:10px monospace}");
  S.wa = (phone, text) => { let n = String(phone || "").replace(/\D/g, ""); if (n.length === 7) n = "220" + n; window.open(`https://wa.me/${n}?text=${encodeURIComponent(text)}`, "_blank", "noopener"); };

  /* the camera, where the browser can read barcodes and may use it (https or this computer) */
  S.canSee = "BarcodeDetector" in window && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  S.camera = async (found) => {
    let st, on = true; const d = S.open('<video playsinline muted></video><p class="sh-say">Hold the barcode in front of the camera.</p><div class="sh-row"><button class="sh-b" data-x>Done</button></div>', { cls: "cam", closed: () => { on = false; if (st) st.getTracks().forEach((t) => t.stop()); } }), v = S.$("video", d);
    try { st = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }); v.srcObject = st; await v.play(); } catch (_) { d.close(); return S.toast("The camera is not allowed here.", 1); }
    const bd = new window.BarcodeDetector(); let last = "", at = 0; while (on) { try { const r = await bd.detect(v); if (r[0] && (r[0].rawValue !== last || Date.now() - at > 1800)) { last = r[0].rawValue; at = Date.now(); found(last); } } catch (_) { /* next picture */ } await new Promise((r) => setTimeout(r, 160)); }
  };
  /* a scanner types very fast and ends with Enter: caught wherever the focus is not in a field */
  S.scanner = (found, ok) => { let b = "", at = 0; document.addEventListener("keydown", (e) => { const t = e.target, field = /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName); if (field || (ok && !ok()) || e.ctrlKey || e.metaKey || e.altKey) return; const n = e.timeStamp; if (n - at > 400) b = ""; at = n; if (e.key === "Enter") { if (b.length > 3) { e.preventDefault(); e.stopImmediatePropagation(); const c = b; b = ""; found(c); } } else if (e.key.length === 1) b += e.key; }, true); };
  S.store = { get(k, d) { try { return JSON.parse(localStorage.getItem(`shop:${S.cfg.me}:${k}`)) ?? d; } catch (_) { return d; } }, set(k, v) { try { localStorage.setItem(`shop:${S.cfg.me}:${k}`, JSON.stringify(v)); return true; } catch (_) { return false; } } };
  S.NOTES = [200, 100, 50, 20, 10, 5, 1]; S.notes = (n) => { let c = Math.round(n * 100); const o = []; for (const x of [...S.NOTES, .5, .25, .1, .05]) { const k = Math.floor(c / (x * 100) + 1e-9); if (k) { o.push([x, k]); c -= Math.round(k * x * 100); } } return o; };
})();
