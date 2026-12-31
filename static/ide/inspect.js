/* In the page you are developing, only while EasyCode shows it: tells the editor about errors, and lets you point at things.
   Opened on its own, or by anything that is not a frame, it does nothing. */
(() => {
  "use strict";
  if (window.parent === window || window.__ehsIde) return;
  window.__ehsIde = true;
  const up = (k, d) => { try { window.parent.postMessage({ ehs: "ide", k, ...d }, "*"); } catch (e) { /* something that cannot be sent */ } };
  const str = (x) => { try { return x instanceof Error ? x.stack || x.message : typeof x === "object" && x !== null ? JSON.stringify(x).slice(0, 600) : String(x); } catch (e) { return String(x); } };
  up("new", {});
  const hi = () => up("hi", { url: location.pathname + location.search + location.hash, title: document.title });
  addEventListener("error", (e) => { const t = e.target; if (t && t !== window && (t.src || t.href)) up("log", { level: "error", text: `Could not load ${t.src || t.href}` }); else up("log", { level: "error", text: `${e.message}${e.filename ? `\n  at ${e.filename.replace(location.origin, "")}:${e.lineno}:${e.colno}` : ""}` }); }, true);
  addEventListener("unhandledrejection", (e) => up("log", { level: "error", text: "Unhandled: " + str(e.reason) }));
  for (const l of ["error", "warn", "log", "info"]) { const was = console[l]; console[l] = function (...a) { up("log", { level: l, text: a.map(str).join(" ").slice(0, 2000) }); return was.apply(console, a); }; }
  const nf = window.fetch; if (nf) window.fetch = async function (...a) { const r = await nf.apply(this, a); if (r.status >= 500) up("log", { level: "error", text: `${r.status} from ${String(a[0] && a[0].url || a[0]).slice(0, 200)}` }); return r; };
  document.readyState === "loading" ? addEventListener("DOMContentLoaded", hi) : hi(); addEventListener("popstate", hi); addEventListener("hashchange", hi);

  // two pages one over the other (Compare): they scroll together
  let told = 0; addEventListener("scroll", () => { if (Date.now() - told > 160) up("at", { y: scrollY }); }, { passive: true });

  // ---------------------------------------------------------------- pointing at something
  let on = false, box = null, at = null;
  const name = (e) => { const p = []; for (let x = e; x && x.nodeType === 1 && p.length < 5; x = x.parentElement) { let s = x.tagName.toLowerCase(); if (x.id) { p.unshift(s + "#" + x.id); break; } const c = [...x.classList].slice(0, 3).join("."); if (c) s += "." + c; const same = x.parentElement ? [...x.parentElement.children].filter((y) => y.tagName === x.tagName) : []; if (same.length > 1) s += `:nth-of-type(${same.indexOf(x) + 1})`; p.unshift(s); } return p.join(" > "); };
  const draw = () => {
    if (!box) { box = document.createElement("div"); box.style.cssText = "position:fixed;z-index:2147483647;pointer-events:none;border:2px solid #19b981;background:rgba(25,185,129,.14);border-radius:6px;transition:all .08s ease-out;box-shadow:0 0 0 4000px rgba(10,20,16,.12)"; const t = document.createElement("b"); t.style.cssText = "position:absolute;left:-2px;bottom:100%;font:600 11px/1.7 system-ui;color:#fff;background:#0b7a4b;padding:0 7px;border-radius:6px 6px 0 0;white-space:nowrap"; box.append(t); document.documentElement.append(box); }
    if (!at) { box.style.display = "none"; return; }
    const r = at.getBoundingClientRect(); box.style.display = ""; Object.assign(box.style, { left: r.left - 3 + "px", top: r.top - 3 + "px", width: r.width + 6 + "px", height: r.height + 6 + "px" });
    box.firstChild.textContent = at.tagName.toLowerCase() + (at.id ? "#" + at.id : at.classList[0] ? "." + at.classList[0] : "");
  };
  const move = (e) => { at = document.elementFromPoint(e.clientX, e.clientY); draw(); };
  const pick = (e) => {
    e.preventDefault(); e.stopImmediatePropagation(); if (e.type !== "click") return; const x = document.elementFromPoint(e.clientX, e.clientY) || at; if (!x) return; at = x; draw();
    const r = x.getBoundingClientRect(), c = getComputedStyle(x), h = x.outerHTML;
    up("pick", { spot: `Page: ${location.pathname}\nElement: ${name(x)}\nSize: ${Math.round(r.width)} \u00d7 ${Math.round(r.height)} px, window ${innerWidth} px wide\nStyle: color ${c.color}; background ${c.backgroundColor}; font ${c.fontSize} ${c.fontFamily.split(",")[0]}; padding ${c.padding}; margin ${c.margin}; display ${c.display}\nHTML: ${h.length > 1600 ? h.slice(0, 1200) + " \u2026 " + h.slice(-200) : h}`, label: (x.tagName.toLowerCase() + (x.id ? "#" + x.id : x.classList[0] ? "." + x.classList[0] : "") + (x.textContent.trim() ? " \u201c" + x.textContent.trim().replace(/\s+/g, " ").slice(0, 40) + "\u201d" : "")), x: r.left, y: r.top, w: r.width, h: r.height }); set(false, true);
  };
  const key = (e) => { if (e.key === "Escape") { set(false); up("nopick", {}); } };
  function set(v, keep) { if (v === on) { if (!v && !keep) { at = null; if (box) draw(); } return; } on = v; const f = v ? "addEventListener" : "removeEventListener"; document[f]("pointermove", move, true); for (const k of ["click", "pointerdown", "pointerup", "mousedown", "mouseup"]) window[f](k, pick, true); window[f]("keydown", key, true); document.documentElement.style.cursor = v ? "crosshair" : ""; if (!v && !keep) { at = null; if (box) draw(); } }
  // ---------------------------------------------------------------- a new version takes this page's place
  // An old copy that the browser keeps for offline use would come instead of the new version
  try { const sw = navigator.serviceWorker; if (sw) { sw.getRegistrations().then((r) => r.forEach((x) => x.unregister())).catch(() => {}); sw.register = () => new Promise(() => {}); if (window.caches) caches.keys().then((k) => k.forEach((x) => caches.delete(x))).catch(() => {}); } } catch (e) { /* not on this address; in a project without a container the browser refuses even to look */ }
  const fields = () => [...document.querySelectorAll("input,textarea,select")].filter((x) => !/^(password|hidden|file|submit|button|image|reset)$/.test(x.type)), key2 = (x, i) => (x.id || x.name || "") + "|" + x.type + (x.type === "radio" ? "|" + x.value : "") + (x.id || x.name ? "" : "|" + i);
  const sign = (x) => x.tagName + "|" + x.className + "|" + [...x.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data.trim()).join(" ") + "|" + (x.getAttribute("href") || x.getAttribute("src") || "").split("?")[0], all = () => [...document.body.querySelectorAll("*")].filter((x) => !/^(SCRIPT|STYLE|LINK|META|BR|OPTION)$/.test(x.tagName)).slice(0, 5000);
  function keep() {
    const a = document.activeElement, fs = fields(), out = []; fs.forEach((x, i) => { const box = /^(checkbox|radio)$/.test(x.type), was = x.tagName === "SELECT" ? [...x.options].some((o) => o.selected !== o.defaultSelected) : box ? x.checked !== x.defaultChecked : x.value !== x.defaultValue; if (was || x === a) out.push({ k: key2(x, i), v: box ? x.checked : x.value, f: x === a, s: x === a ? sel(x) : null }); });
    return { y: scrollY, x: scrollX, fields: out.slice(0, 300), open: [...document.querySelectorAll("details")].map((x) => x.open), rolls: [...document.querySelectorAll("[id]")].filter((x) => x.scrollTop > 0).map((x) => [x.id, x.scrollTop]).slice(0, 50), signs: [...new Set(all().map(sign))] };
  }
  const sel = (x) => { try { return [x.selectionStart, x.selectionEnd]; } catch (e) { return null; } };
  function restore(d) {
    const by = new Map(fields().map((x, i) => [key2(x, i), x])); for (const f of d.fields || []) { const x = by.get(f.k); if (!x) continue; if (typeof f.v === "boolean") x.checked = f.v; else x.value = f.v; if (f.f) { x.focus({ preventScroll: true }); try { f.s && x.setSelectionRange(...f.s); } catch (e) { /* a kind without one */ } } }
    document.querySelectorAll("details").forEach((x, i) => { if (d.open && i in d.open) x.open = d.open[i]; }); const to = () => { scrollTo({ left: d.x || 0, top: d.y || 0, behavior: "instant" }); for (const [id, y] of d.rolls || []) { const x = document.getElementById(id); if (x) x.scrollTop = y; } }; told = Date.now(); to(); setTimeout(to, 120);
    if (!d.signs || matchMedia("(prefers-reduced-motion:reduce)").matches) return; const was = new Set(d.signs), els = all(), neu = els.filter((x) => !was.has(sign(x))); if (!neu.length || neu.length > Math.max(12, els.length * .4)) return;
    const top = neu.filter((x) => !neu.some((y) => y !== x && y.contains(x))); setTimeout(() => top.slice(0, 30).forEach((x) => x.animate && x.animate([{ outline: "3px solid #19b981", outlineOffset: "3px", boxShadow: "0 0 0 8px #19b98144" }, { outline: "3px solid #19b98100", outlineOffset: "9px", boxShadow: "0 0 0 18px #19b98100" }], { duration: 1900, easing: "ease-out" })), 350);
  }
  // only style sheets changed: the page stays, its sheets are exchanged (their names may be new too)
  async function sheets() {
    try { const t = new DOMParser().parseFromString(await (await nf.call(window, location.href, { cache: "no-store", credentials: "same-origin" })).text(), "text/html"), neu = [...t.querySelectorAll('link[rel="stylesheet"]')], old = [...document.querySelectorAll('link[rel="stylesheet"]')].filter((l) => !l.dataset.ehsOut); if (!neu.length || neu.length !== old.length) return location.reload();
      old.forEach((l, i) => { const u = new URL(neu[i].getAttribute("href"), location.href); if (u.origin !== location.origin) return; u.searchParams.set("_ehs", Date.now()); const c = l.cloneNode(); c.href = u.href; l.dataset.ehsOut = 1; c.onload = c.onerror = () => l.remove(); l.after(c); }); } catch (e) { location.reload(); }
  }
  addEventListener("message", (e) => {
    const d = e.data; if (e.source !== window.parent || !d || d.ehs !== "ide") return;
    if (d.k === "pick") set(!!d.on);
    else if (d.k === "clear") { at = null; if (box) draw(); }
    else if (d.k === "reload") location.reload();
    else if (d.k === "back") history.back();
    else if (d.k === "to") { told = Date.now(); scrollTo({ top: +d.y || 0, behavior: "instant" }); }
    else if (d.k === "keep") up("kept", { kept: keep() });
    else if (d.k === "restore") restore(d.kept || {});
    else if (d.k === "css" && d.page) sheets();
    else if (d.k === "css") for (const l of document.querySelectorAll('link[rel="stylesheet"]')) { const u = new URL(l.href, location.href); if (u.origin === location.origin || location.origin === "null") { u.searchParams.set("_ehs", Date.now()); l.href = u.href; } }
  });
})();
