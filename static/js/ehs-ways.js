/* "The ways to use the box": tabs that play by themselves, pause on hover / focus / hidden tab, keyboard arrows,
   and the SVG animations of hidden scenes paused so they cost nothing.  Reduced motion: no autoplay, no packets. */
(function () {
  "use strict";
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function setup(root) {
    if (root.dataset.ready) return;
    root.dataset.ready = "1";
    var tabs = Array.prototype.slice.call(root.querySelectorAll('[role="tab"]'));
    var panes = Array.prototype.slice.call(root.querySelectorAll(".ehs-way"));
    var dur = parseFloat(getComputedStyle(root).getPropertyValue("--w-dur")) * 1000 || 7000;
    var cur = 0, timer = null, hold = 0;

    function show(i, focus) {
      cur = (i + tabs.length) % tabs.length;
      tabs.forEach(function (t, k) {
        var on = k === cur;
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
      });
      restartBar();
      panes.forEach(function (p, k) {
        var on = k === cur;
        p.classList.toggle("is-on", on);
        var svg = p.querySelector("svg");
        if (svg && svg.pauseAnimations) {
          try {
            if (on && !reduce) { svg.setCurrentTime(0); svg.unpauseAnimations(); } else { svg.pauseAnimations(); }
          } catch (e) { /* older browsers */ }
        }
      });
      if (focus) tabs[cur].focus();
      schedule();
    }

    function restartBar() {
      var bar = tabs[cur] && tabs[cur].querySelector(".bar");
      if (bar) { bar.style.animation = "none"; void bar.offsetWidth; bar.style.animation = ""; }
    }

    function schedule() {
      clearTimeout(timer);
      if (reduce || hold || document.hidden) return;
      timer = setTimeout(function () { show(cur + 1); }, dur);
    }

    function pause(on) {
      hold += on ? 1 : -1;
      if (hold < 0) hold = 0;
      root.classList.toggle("paused", hold > 0);
      if (hold) clearTimeout(timer); else { restartBar(); schedule(); }
    }

    tabs.forEach(function (t, k) {
      t.addEventListener("click", function () { show(k); });
      t.addEventListener("keydown", function (e) {
        if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); show(cur + 1, true); }
        else if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); show(cur - 1, true); }
        else if (e.key === "Home") { e.preventDefault(); show(0, true); }
        else if (e.key === "End") { e.preventDefault(); show(tabs.length - 1, true); }
      });
    });
    root.addEventListener("mouseenter", function () { pause(true); });
    root.addEventListener("mouseleave", function () { pause(false); });
    root.addEventListener("focusin", function () { pause(true); });
    root.addEventListener("focusout", function (e) { if (!root.contains(e.relatedTarget)) pause(false); });
    document.addEventListener("visibilitychange", schedule);
    if (!reduce) root.classList.add("playing");
    show(0);
  }

  function init(scope) {
    Array.prototype.forEach.call((scope || document).querySelectorAll("[data-ways]"), setup);
  }
  window.EHSWays = { init: init };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { init(); });
  else init();
})();
