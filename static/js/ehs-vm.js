/* Virtual machines: live cards, their screens as small pictures, the new-machine form, uploads that go on after a break */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); }, $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var esc = encodeURIComponent;
  function size(n) { var u = ["B", "KB", "MB", "GB", "TB"], i = 0; n = +n || 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; }
  function span(s) { s = +s || 0; if (s < 90) return s + " s"; if (s < 5400) return Math.round(s / 60) + " min"; if (s < 172800) return Math.round(s / 3600) + " h"; return Math.round(s / 86400) + " days"; }
  function json(u, o) { return fetch(u, Object.assign({ credentials: "same-origin", headers: { Accept: "application/json" } }, o || {})).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }); }
  function every(ms, fn) { (function go() { var again = function () { setTimeout(go, ms); }; if (document.hidden) return again(); Promise.resolve(fn()).then(again, again); })(); }

  /* a picture appears only once it is really there (an off machine sends none) */
  $$("img[data-shot]").forEach(function (i) { var show = function () { i.hidden = !i.naturalWidth; }; i.addEventListener("load", show); i.addEventListener("error", function () { i.hidden = true; }); if (i.complete && i.naturalWidth) show(); });
  function shot(img, on) { if (!on) { img.hidden = true; img.removeAttribute("src"); return; } img.src = img.dataset.shot + "?" + Date.now(); }

  var page = $("[data-vm-page]"), list = $("[data-vm-list]"), wait = $("[data-vm-wait]"), typing = false;
  document.addEventListener("input", function (e) { if (e.target.closest("form")) typing = true; });
  function paint(root, m) {
    var t = $("[data-v=text]", root); if (t) { t.textContent = m.text + (m.busy && page ? "…" : ""); if (t.classList.contains("dk-chip")) t.className = "dk-chip " + m.tone; }
    var pill = t && t.closest(".dk-pill"); if (pill) pill.classList.toggle("off", !m.on);
    $$("[data-bar]", root).forEach(function (b) { b.style.setProperty("--p", m[b.dataset.bar]); });
    var set = function (k, v) { var e = $("[data-v=" + k + "]", root); if (e) e.textContent = v; };
    set("cpu", m.cpu + " %"); set("mem", m.mem + " %"); set("since", m.on ? span(m.since) : "—");
    set("net", m.on ? "↓ " + size(m.rate.down) + "/s  ↑ " + size(m.rate.up) + "/s" : "—");
  }
  if (list) {
    var known = {};
    every(5000, function () {
      return json("/vm/live.json").then(function (d) {
        d.machines.forEach(function (m) {
          var c = $('[data-vm="' + m.name + '"]', list); if (!c) return location.reload();
          if (known[m.name] !== undefined && known[m.name] !== m.on + "|" + m.busy) return location.reload();      // other buttons now
          known[m.name] = m.on + "|" + m.busy; paint(c, m); var i = $("img[data-shot]", c); if (i) shot(i, m.on);
        });
      });
    });
  }
  if (page) {
    var was = page.dataset.busy, on = null;
    every(was ? 2500 : 4000, function () {
      return json("/vm/live.json?m=" + esc(page.dataset.vmPage)).then(function (d) {
        var m = d.machines[0]; if (!m) return; paint(page, m);
        var img = $("img[data-shot]", page); if (img) shot(img, m.on);
        var changed = (was && !m.busy) || (!was && m.busy) || (on !== null && on !== m.on); on = m.on;
        if (changed && !typing) location.reload(); else if (changed) was = m.busy ? m.text : "";
      });
    });
    var lb = $("[data-vm-log]");
    if (lb) lb.addEventListener("click", function () {
      var bd = lb.closest(".dk-card").querySelector(".bd"), pre = $("pre", bd); bd.hidden = false; lb.textContent = "Look again"; pre.textContent = "…";
      json("/vm/m/" + esc(page.dataset.vmPage) + "/logs.json").then(function (d) { pre.textContent = d.ok ? (d.serial || "It wrote nothing on its serial line.") + "\n\n— the box —\n" + d.box : d.error; pre.scrollTop = pre.scrollHeight; }, function () { pre.textContent = "The box did not answer. Try again."; });
    });
    var rf = $("[data-rescue]");
    if (rf) { var pw = function () { var p = (rf.elements.task.value || "") === "password"; var b = $("[data-rescue-pw]", rf); b.hidden = !p; $$("input", b).forEach(function (i) { i.disabled = !p; }); }; rf.addEventListener("change", pw); pw(); }
  }
  if (wait) every(4000, function () { return json("/vm/live.json").then(function (d) { if ((d.progress || {}).state !== "running") location.reload(); }); });

  /* how far a download is */
  var gets = $$("[data-get]");
  if (gets.length) every(3000, function () {
    return json("/vm/media/live.json").then(function (d) {
      var by = {}; d.files.forEach(function (f) { by[f.id] = f; });
      gets.forEach(function (g) {
        var f = by[g.dataset.get]; if (!f) { if (!typing) location.reload(); return; }
        var s = $("span", g), b = $(".dk-bar", g);
        s.textContent = f.have ? (f.want && f.have >= f.want ? "checking it" : size(f.have) + (f.want ? " of " + size(f.want) : "")) : "getting ready";
        if (b && f.want) b.style.setProperty("--p", Math.min(100, 100 * f.have / f.want));
      });
    });
  });

  /* new machine: only what belongs to the choice */
  var nf = $("[data-vm-new]");
  if (nf) {
    var fit = function () {
      var s = nf.querySelector("input[name=system]:checked"), k = s ? s.dataset.pane : "cloud";
      $$("[data-for]", nf).forEach(function (p) { var on = p.dataset.for === k; p.hidden = !on; $$("input,select,textarea", p).forEach(function (i) { i.disabled = !on; }); });
      $("[data-size]", nf).hidden = k === "copy"; $("[data-win]", nf).hidden = !s || s.value !== "windows";
      var o = $("[data-own]", nf), z = nf.querySelector("input[name=size]:checked"); o.hidden = !z || z.value !== "own"; $$("input", o).forEach(function (i) { i.disabled = o.hidden; });
      var a = $("#pw"), b = $("#pw2"); b.setCustomValidity(a.value === b.value ? "" : "The two passwords are not the same.");
    };
    nf.addEventListener("change", fit); nf.addEventListener("input", fit); fit();
  }

  /* upload in pieces; a broken connection waits and goes on */
  var up = $("[data-up]");
  if (up) up.addEventListener("submit", function (e) {
    e.preventDefault();
    var f = $("input[type=file]", up).files[0], title = $("#ft").value.trim(), btn = $("button", up), box = $(".vm-get", up), say = $("span", box), bar = $(".dk-bar", box);
    if (!f || !title) return;
    var chunk = Math.min(+$("[data-vm-media]").dataset.chunk, 16 * 1048576), csrf = up.querySelector("[name=csrfmiddlewaretoken]").value, id = "", tries = 0;
    var leave = function (ev) { ev.preventDefault(); }; window.addEventListener("beforeunload", leave);
    function send(o) { var d = new FormData(); Object.keys(o).forEach(function (k) { d.append(k, o[k]); }); return json("/vm/media/upload/", { method: "POST", body: d, headers: { "X-CSRFToken": csrf, Accept: "application/json" } }); }
    function stop(t) { window.removeEventListener("beforeunload", leave); btn.disabled = false; say.textContent = t; }
    function piece(at) {
      if (at >= f.size) { say.textContent = "Reading it…"; return send({ a: "end", up: id, size: f.size, title: title, kind: /\.iso$/i.test(f.name) ? "iso" : "disk" }).then(function (r) { if (!r.ok) return stop(r.error); window.removeEventListener("beforeunload", leave); location.reload(); }); }
      return send({ up: id, at: at, piece: f.slice(at, at + chunk) }).then(function (r) {
        if (r.error) return stop(r.error); tries = 0; bar.style.setProperty("--p", 100 * r.have / f.size); say.textContent = size(r.have) + " of " + size(f.size); return piece(r.have);
      }, function () {
        if (++tries > 60) return stop("The box did not answer for a long time. Start again."); say.textContent = "Waiting for the connection…";
        return new Promise(function (ok) { setTimeout(ok, 5000); }).then(function () { return send({ up: id }).then(function (r) { return r.error ? stop(r.error) : piece(r.have || 0); }, function () { return piece(at); }); });
      });
    }
    btn.disabled = true; box.hidden = false; say.textContent = "Starting…";
    send({ a: "begin", size: f.size }).then(function (r) { if (!r.ok) return stop(r.error); id = r.up; return piece(0); }).catch(function () { stop("The box did not answer. Try again."); });
  });
})();
