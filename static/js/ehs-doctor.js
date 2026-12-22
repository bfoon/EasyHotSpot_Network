/* Router Doctor — templates/mikrotik/router_doctor.html */
(function () {
  "use strict";
  var form = document.getElementById("rdForm");
  var hint = document.getElementById("rdHint");
  var runWhat = document.getElementById("rdRunWhat");

  function picked() {
    if (!form) return [];
    return Array.prototype.map.call(form.querySelectorAll('input[name="symptom"]:checked'), function (i) {
      return i.getAttribute("data-name");
    });
  }
  function list(names) {
    if (names.length < 2) return names.join("");
    return names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
  }
  function showHint() {
    if (!hint) return;
    var p = picked();
    hint.textContent = p.length ? "Testing " + list(p).toLowerCase() + "." : hint.getAttribute("data-all");
    hint.classList.toggle("picked", p.length > 0);
  }
  if (form) {
    form.addEventListener("change", function (e) { if (e.target.name === "symptom") showHint(); });
    showHint();

    var busy = false;
    form.addEventListener("submit", function (e) {
      var b = e.submitter;                                 // data-confirm is asked by ehs.js before this
      if (busy) { e.preventDefault(); return; }
      busy = true;
      var what = "every place";
      if (b && b.name === "run") {
        var place = document.querySelector('input[name="symptom"][value="' + b.value.split(":")[1] + '"]');
        what = place ? place.getAttribute("data-name") : what;
      } else if (picked().length) {
        what = list(picked());
      }
      var how = !b ? "fix" : b.name === "run" ? b.value.split(":")[0] : b.value;
      if (runWhat) runWhat.textContent = what + (how === "look" ? " · only testing" : how === "all" ? " · every fix" : " · safe fixes");
      if (b) b.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + b.textContent.trim();
      form.classList.add("is-running");
    });
    window.addEventListener("pageshow", function (e) {      // back button: the page comes back live, not stuck
      if (e.persisted) { busy = false; form.classList.remove("is-running"); }
    });
  }

  document.addEventListener("click", function (e) {
    var c = e.target.closest("[data-rd-copy]");
    if (c) {
      var el = document.getElementById(c.getAttribute("data-rd-copy"));
      var text = el ? el.textContent.trim() : "";
      var done = function () {
        var was = c.innerHTML;
        c.classList.add("done");
        c.innerHTML = '<i class="bi bi-check2"></i>' + (c.textContent.trim() ? " Copied" : "");
        setTimeout(function () { c.classList.remove("done"); c.innerHTML = was; }, 1400);
      };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(done, function () { fallback(text); done(); });
      } else { fallback(text); done(); }
      return;
    }
    var all = e.target.closest("#rdOpenAll");
    if (all) {
      var groups = document.querySelectorAll(".rd-group");
      var open = Array.prototype.some.call(groups, function (g) { return !g.open; });
      groups.forEach(function (g) { g.open = open; });
      all.textContent = open ? "Close all" : "Open all";
    }
    var to = e.target.closest('.rd-place-main, a[href^="#find-"], a[href^="#area-"]');
    if (to) {
      var t = document.querySelector(to.getAttribute("href"));
      if (t && t.tagName === "DETAILS") t.open = true;
    }
  });

  function fallback(text) {
    var ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (err) { /* nothing to do */ }
    document.body.removeChild(ta);
  }

  if (location.hash.indexOf("#area-") === 0) {          // opened at one place: show its checks
    var g = document.querySelector(location.hash);
    if (g && g.tagName === "DETAILS") g.open = true;
  }
})();
