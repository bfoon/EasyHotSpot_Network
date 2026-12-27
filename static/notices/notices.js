/* Notifications and the two accounts: only the chosen service's fields count; a row wakes up with "its own choice". */
(function () {
  "use strict";
  var ways = document.querySelectorAll(".nt-ways input");
  function pick() {
    var on = document.querySelector(".nt-ways input:checked"); if (!on) return;
    document.querySelectorAll("[data-for]").forEach(function (el) {
      var mine = el.getAttribute("data-for") === on.value; el.hidden = !mine;
      el.querySelectorAll("input,textarea,button").forEach(function (i) { i.disabled = !mine; });      // the others' fields are not sent
    });
  }
  ways.forEach(function (w) { w.addEventListener("change", pick); }); pick();
  document.querySelectorAll(".nt-own input").forEach(function (c) { c.addEventListener("change", function () { c.closest(".nt-row").classList.toggle("same", !c.checked); }); });
  var form = document.getElementById("ntRules"), dirty = false;
  if (form) { form.addEventListener("change", function () { dirty = true; }); form.addEventListener("submit", function () { dirty = false; }); window.addEventListener("beforeunload", function (e) { if (dirty) e.preventDefault(); }); }
  if (location.hash === "#people") { var d = document.querySelector("#people details[open]"); if (d) d.scrollIntoView(); }
})();
