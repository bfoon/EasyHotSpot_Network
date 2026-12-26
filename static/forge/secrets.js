/* Secrets of a project: the steps while the box works; the page comes again when it is done. */
(function () {
  "use strict";
  var box = document.getElementById("sxSteps");
  if (!box || box.getAttribute("data-state") !== "running") return;
  var list = box.querySelector("[data-steps]");
  var draw = function (s) {
    list.textContent = "";
    (s.steps || []).forEach(function (x) {
      var li = document.createElement("li"), i = document.createElement("i"), g = document.createElement("div"), b = document.createElement("b");
      li.className = "st-" + x.state; i.className = "bi"; i.setAttribute("aria-hidden", "true"); g.className = "grow"; b.textContent = x.text; g.appendChild(b);
      if (x.note) { var n = document.createElement("small"); n.textContent = x.note; g.appendChild(n); }
      li.appendChild(i); li.appendChild(g); list.appendChild(li);
    });
  };
  var t = setInterval(function () {
    fetch(box.getAttribute("data-url"), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (s) {
      draw(s);
      if (s.state !== "running") { clearInterval(t); location.reload(); }
    }).catch(function () {});
  }, 1500);
})();
