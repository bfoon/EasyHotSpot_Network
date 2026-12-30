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
  addEventListener("message", (e) => {
    const d = e.data; if (e.source !== window.parent || !d || d.ehs !== "ide") return;
    if (d.k === "pick") set(!!d.on);
    else if (d.k === "clear") { at = null; if (box) draw(); }
    else if (d.k === "reload") location.reload();
    else if (d.k === "back") history.back();
    else if (d.k === "to") { told = Date.now(); scrollTo({ top: +d.y || 0, behavior: "instant" }); }
    else if (d.k === "css") for (const l of document.querySelectorAll('link[rel="stylesheet"]')) { const u = new URL(l.href, location.href); if (u.origin === location.origin || location.origin === "null") { u.searchParams.set("_ehs", Date.now()); l.href = u.href; } }
  });
})();
