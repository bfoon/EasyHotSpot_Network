/* Help everywhere: the Help panel (button, "?" or F1) with the tips for this page and search-as-you-type, the
   manual home's instant results, copy buttons on commands, and the "something new" dot after an update. */
(function () {
  "use strict";
  var KEY = "ehsHelpSeen";
  var stamp = +(document.body && document.body.dataset.helpStamp) || 0;

  function seen() { try { return +localStorage.getItem(KEY) || 0; } catch (e) { return 0; } }
  function markSeen() { try { localStorage.setItem(KEY, String(stamp)); } catch (e) { /* private mode */ } dots(); }
  function dots() {
    var show = stamp > 0 && stamp > seen();
    Array.prototype.forEach.call(document.querySelectorAll(".ehs-help-dot"), function (d) { d.hidden = !show; });
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    var ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (e) { /* nothing to do */ }
    document.body.removeChild(ta);
    return Promise.resolve();
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest(".ehs-copy");
    if (!b) return;
    var code = b.parentNode.querySelector("code");
    if (!code) return;
    copyText(code.textContent).then(function () {
      b.innerHTML = '<i class="bi bi-check2"></i>'; b.classList.add("done");
      setTimeout(function () { b.innerHTML = '<i class="bi bi-clipboard"></i>'; b.classList.remove("done"); }, 1400);
    });
  });

  // ------------------------------------------------------------------ the panel
  var panel = document.getElementById("helpPanel");
  if (panel && window.bootstrap) {
    var body = document.getElementById("helpBody"), q = document.getElementById("helpQ"), btn = document.getElementById("helpBtn");
    var loadedFor = null, timer = null, ctrl = null;

    var load = function (query) {
      var url = "/help/panel/?path=" + encodeURIComponent(location.pathname) + (query ? "&q=" + encodeURIComponent(query) : "");
      if (ctrl) ctrl.abort();
      ctrl = window.AbortController ? new AbortController() : null;
      body.classList.add("loading");
      fetch(url, { credentials: "same-origin", signal: ctrl ? ctrl.signal : undefined })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
        .then(function (html) {
          body.innerHTML = html; body.classList.remove("loading"); body.scrollTop = 0; loadedFor = location.pathname;
        })
        .catch(function (e) {
          if (e && e.name === "AbortError") return;
          body.classList.remove("loading");
          body.innerHTML = '<p class="text-muted small">The manual could not be loaded. <a href="/help/">Open the manual</a></p>';
        });
    };
    var ask = document.getElementById("helpAsk");
    if (ask && location.pathname.indexOf("/help/support") !== 0) ask.href = "/help/support/?from=" + encodeURIComponent(location.pathname);
    var open = function () {
      if (loadedFor !== location.pathname || q.value) { q.value = ""; load(""); }
      bootstrap.Offcanvas.getOrCreateInstance(panel).show();
    };
    panel.addEventListener("shown.bs.offcanvas", function () { q.focus(); });
    if (btn) btn.addEventListener("click", open);
    q.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { load(q.value.trim()); }, 140);
    });
    q.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && q.value.trim()) { e.preventDefault(); location.href = "/help/?q=" + encodeURIComponent(q.value.trim()); }
    });
    document.addEventListener("keydown", function (e) {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
      var t = e.target, typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
      if (e.key === "F1" || (e.key === "?" && !typing)) {
        if (panel.classList.contains("show") && e.key === "?") return;
        e.preventDefault(); open();
      }
    });
  }

  // ------------------------------------------------------------------ the manual home: instant results
  var form = document.querySelector("[data-help-search]");
  if (form) {
    var input = form.querySelector("input[name=q]"), box = form.querySelector("[data-help-suggest]");
    var t2 = null, c2 = null, act = -1;
    var esc = function (s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
    var items = function () { return box.querySelectorAll("a"); };
    var mark = function (i) {
      var list = items(); act = Math.max(-1, Math.min(i, list.length - 1));
      Array.prototype.forEach.call(list, function (a, k) { a.classList.toggle("act", k === act); a.setAttribute("aria-selected", k === act); });
    };
    var run = function () {
      var v = input.value.trim();
      if (v.length < 2) { box.hidden = true; box.innerHTML = ""; return; }
      if (c2) c2.abort();
      c2 = window.AbortController ? new AbortController() : null;
      fetch("/help/search/?limit=6&q=" + encodeURIComponent(v), { credentials: "same-origin", signal: c2 ? c2.signal : undefined })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          act = -1;
          if (!d.results.length) { box.innerHTML = '<div class="none">Nothing yet — press Enter to search everywhere.</div>'; box.hidden = false; return; }
          box.innerHTML = d.results.map(function (x) {
            return '<a role="option" href="' + esc(x.url) + '"><b>' + esc(x.title) + '</b><small>' + esc(x.chapter) +
              '</small><span>' + x.html + "</span></a>";
          }).join("");
          box.hidden = false;
        })
        .catch(function () { /* typing on */ });
    };
    input.addEventListener("input", function () { clearTimeout(t2); t2 = setTimeout(run, 120); });
    input.addEventListener("keydown", function (e) {
      if (box.hidden) return;
      if (e.key === "ArrowDown") { e.preventDefault(); mark(act + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); mark(act - 1); }
      else if (e.key === "Enter" && act >= 0) { e.preventDefault(); location.href = items()[act].href; }
      else if (e.key === "Escape") { box.hidden = true; }
    });
    document.addEventListener("click", function (e) { if (!form.contains(e.target)) box.hidden = true; });
  }

  // a tip opened from a link glows for a moment
  var glow = function () {
    var id = decodeURIComponent(location.hash.slice(1));
    var el = id && document.getElementById(id);
    if (el && el.classList.contains("ehs-mtip")) { el.classList.remove("glow"); void el.offsetWidth; el.classList.add("glow"); }
  };
  window.addEventListener("hashchange", glow);
  glow();

  if (location.pathname.indexOf("/help/whats-new") === 0) markSeen(); else dots();
})();
