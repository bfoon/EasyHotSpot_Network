/* Docker apps & build tools — templates/docker/*.html
   The monitor asks /docker/live.json every few seconds (it pauses with the page, through EHS.live.watch when the box
   has it) and draws the gauges, the cores, the network, the apps and the containers; /docker/history.json draws the
   chart of the last hours. The app page follows its own live.json and its logs. */
(function () {
  "use strict";
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); };

  function bytes(n) {
    n = +n || 0;
    var u = ["B", "KB", "MB", "GB", "TB"], i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i === 0 ? n.toFixed(0) : n.toFixed(n < 10 ? 1 : 0)) + " " + u[i];
  }
  function bits(n) {
    n = +n || 0;
    var u = ["b/s", "kb/s", "Mb/s", "Gb/s"], i = 0;
    while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
    return (i === 0 ? n.toFixed(0) : n.toFixed(n < 10 ? 1 : 0)) + " " + u[i];
  }
  function ago(s) {
    s = +s || 0;
    var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return d ? d + " d " + h + " h" : h ? h + " h " + m + " min" : m + " min";
  }
  function tone(p, warn, bad) { return p >= bad ? "bad" : p >= warn ? "warn" : ""; }
  function esc(t) { return String(t == null ? "" : t).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function every(fn, seconds) {
    if (window.EHS && EHS.live && EHS.live.watch) { EHS.live.watch("docker", fn, { every: seconds }); fn(); return; }
    var t = null;
    var tick = function () { if (!document.hidden) fn(); t = setTimeout(tick, seconds * 1000); };
    tick();
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { clearTimeout(t); tick(); } });
  }

  // ------------------------------------------------------------------ gauges, sparks
  var C = 169.6;
  var trail = { cpu: [], mem: [], disk: [], temp: [] };
  function gauge(key, pct, val, small, max) {
    var g = $('[data-g="' + key + '"]');
    if (!g) return;
    var ring = $(".dk-ring", g), fg = $(".fg", g);
    var p = pct == null ? 0 : Math.max(0, Math.min(100, pct / (max || 100) * 100));
    fg.setAttribute("stroke-dashoffset", (C - C * p / 100).toFixed(1));
    ring.className = "dk-ring " + tone(p, 75, 90);
    $("b", ring).textContent = pct == null ? "—" : Math.round(pct) + (key === "temp" ? "°" : "%");
    $("[data-v]", g).textContent = val;
    $("[data-s]", g).textContent = small;
    var t = trail[key];
    t.push(pct == null ? 0 : p);
    if (t.length > 40) t.shift();
    spark($(".dk-spark", g), t);
  }
  function spark(svg, pts) {
    if (!svg || pts.length < 2) return;
    var w = 100, h = 26, n = pts.length;
    var d = pts.map(function (v, i) { return (i ? "L" : "M") + (i / (n - 1) * w).toFixed(1) + " " + (h - 2 - v / 100 * (h - 4)).toFixed(1); }).join(" ");
    $("path.l", svg).setAttribute("d", d);
    $("path.a", svg).setAttribute("d", d + " L" + w + " " + h + " L0 " + h + " Z");
  }

  function drawHost(s) {
    var h = s.host;
    gauge("cpu", h.cpu, h.ncpu + " cores · " + h.procs + " processes", "load " + h.load.join(" · "));
    gauge("mem", h.mem.pct, bytes(h.mem.used) + " of " + bytes(h.mem.total), h.swap.total ? "swap " + Math.round(h.swap.pct) + "% of " + bytes(h.swap.total) : "no swap");
    var root = h.disks.filter(function (d) { return d.mount === "/"; })[0] || h.disks[0];
    if (root) gauge("disk", root.pct, bytes(root.total - root.used) + " free", root.mount + " · " + bytes(root.total));
    gauge("temp", h.temp, h.temp == null ? "no sensor" : h.temp + " °C", h.temp == null ? "" : h.temp >= 80 ? "hot" : h.temp >= 65 ? "warm" : "cool", 100);
    $("#dkUp").textContent = ago(h.uptime);
    $("#dkHost").textContent = h.hostname;
    $("#dkNcpu").textContent = h.ncpu + " cores";
    var cores = $("#dkCores");
    if (cores.children.length !== h.cores.length) cores.innerHTML = h.cores.map(function () { return "<i></i>"; }).join("");
    h.cores.forEach(function (v, i) { var b = cores.children[i]; b.style.setProperty("--v", v); b.className = tone(v, 75, 92); b.title = "core " + (i + 1) + ": " + v + "%"; });
    $("#dkIo").textContent = "↓" + bytes(h.disk_io.read) + "/s ↑" + bytes(h.disk_io.write) + "/s";
    var max = Math.max.apply(null, [1].concat(h.net.map(function (n) { return n.rx + n.tx; })));
    $("#dkNet").innerHTML = h.net.length ? h.net.map(function (n) {
      return '<div class="r"><b title="' + esc(n.dev) + '"><span class="dk-dot ' + (n.up ? "ok" : "") + '"></span> ' + esc(n.dev) + '</b><div class="twin">' +
        '<i style="width:' + (n.rx / max * 100).toFixed(1) + '%"></i><i style="width:' + (n.tx / max * 100).toFixed(1) + '%"></i></div>' +
        '<span class="rx">' + bits(n.rx) + '</span><span class="tx">' + bits(n.tx) + "</span></div>";
    }).join("") : '<div class="dk-muted">No network.</div>';
    $("#dkDisks").innerHTML = h.disks.map(function (d) {
      return '<div class="r" style="grid-template-columns:5.5rem minmax(0,1fr) 6.5rem"><b title="' + esc(d.device) + '">' + esc(d.mount) + '</b><div class="dk-bar ' + tone(d.pct, 80, 92) + '"><i style="--p:' + d.pct + '"></i></div>' +
        '<span>' + bytes(d.total - d.used) + " free</span></div>";
    }).join("");
  }

  function drawDocker(s) {
    var ct = s.containers || [];
    var full = 100 * Math.max(1, (s.host && s.host.ncpu) || 1);     // docker counts 100% per core
    var run = ct.filter(function (c) { return c.state === "running"; });
    $("#dkCt").textContent = run.length + " of " + ct.length;
    $("#dkDkCpu").textContent = run.reduce(function (a, c) { return a + c.cpu; }, 0).toFixed(1) + "%";
    $("#dkDkMem").textContent = bytes(run.reduce(function (a, c) { return a + c.mem; }, 0));
    $("#dkBuilds").textContent = (s.builds || []).length;
    var maxMem = Math.max.apply(null, [1].concat(run.map(function (c) { return c.mem; })));
    var body = $("#dkCtTable tbody");
    body.innerHTML = ct.length ? ct.slice(0, 14).map(function (c) {
      var what = c.app ? "app " + c.app + (c.part ? " · " + c.part : "") : c.job ? "pipeline step" : "";
      var dot = c.state === "running" ? (c.job ? "busy" : "ok") : c.state === "restarting" ? "warn" : c.state === "exited" ? "" : "bad";
      return "<tr><td><div class=\"nm\"><span class=\"dk-dot " + dot + "\"></span><div><b>" + esc(c.name) + "</b><small>" + esc(what || c.image) + " · " + esc(c.status) + "</small></div></div></td>" +
        '<td style="min-width:110px"><div class="d-flex align-items-center gap-2"><div class="dk-bar flex-grow-1 ' + tone(c.cpu / full * 100, 70, 90) + '"><i style="--p:' + Math.min(100, c.cpu / full * 100).toFixed(1) + '"></i></div><span class="dk-mono">' + c.cpu.toFixed(1) + "%</span></div></td>" +
        '<td style="min-width:120px"><div class="d-flex align-items-center gap-2"><div class="dk-bar blue flex-grow-1"><i style="--p:' + (c.mem / maxMem * 100).toFixed(1) + '"></i></div><span class="dk-mono">' + bytes(c.mem) + "</span></div></td>" +
        '<td class="num dk-mono">↓' + bits(c.rx) + " ↑" + bits(c.tx) + "</td></tr>";
    }).join("") : '<tr><td colspan="4" class="dk-muted">No containers yet.</td></tr>';
    (s.apps || []).forEach(function (a) {
      var el = $('[data-app="' + a.name + '"]');
      if (!el) return;
      var dot = $(".st", el);
      dot.className = "st dk-dot " + (a.status === "deploying" || a.status === "starting" ? "busy" : a.status === "failed" ? "bad" : a.status !== "running" ? "" : a.health === "down" ? "warn" : "ok");
      dot.title = a.status + (a.health ? " · " + a.health : "");
      $("[data-cpu]", el).style.setProperty("--p", Math.min(100, a.cpu / full * 100));
      $("[data-cpuv]", el).textContent = a.cpu.toFixed(1) + "%";
      $("[data-mem]", el).style.setProperty("--p", Math.min(100, a.mem / maxMem * 100));
      $("[data-memv]", el).textContent = bytes(a.mem);
    });
    $("#dkSvc").innerHTML = (s.services || []).map(function (v) {
      var dot = v.state === "active" ? "ok" : v.state === "failed" ? "bad" : v.state === "activating" ? "busy" : "";
      return '<div title="' + esc(v.sub) + (v.restarts ? " · " + v.restarts + " restarts" : "") + '"><span class="dk-dot ' + dot + '"></span><b>' + esc(v.name) + "</b><small>" + (v.memory ? bytes(v.memory) : esc(v.state)) + "</small></div>";
    }).join("") + (s.helpers || []).map(function (hh) {
      return '<div><span class="dk-dot ' + (hh.busy ? "busy" : hh.online ? "ok" : "") + '"></span><b><i class="bi bi-windows"></i> ' + esc(hh.name) + "</b><small>" + (hh.busy ? "building" : hh.online ? "online" : "offline") + "</small></div>";
    }).join("");
    $("#dkAt").textContent = "live · " + new Date(s.at).toLocaleTimeString();
  }

  function monitor() {
    if (!$("#dkHero")) return;
    every(function () {
      return fetch("/docker/live.json", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (s) {
        drawHost(s);
        drawDocker(s);
      }).catch(function () { $("#dkAt").textContent = "not answering…"; });
    }, 4);
    var range = 180;
    var load = function () {
      fetch("/docker/history.json?m=" + range, { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (h) {
        chart($("#dkChart"), [{ name: "Box CPU", color: "#0b7a4b", pts: h.cpu, unit: "%" },
          { name: "Docker CPU", color: "#2663eb", pts: h["docker:all:cpu"], unit: "%" },
          { name: "Memory", color: "#b07800", pts: h.mem, unit: "%" }]);
      });
    };
    load();
    setInterval(function () { if (!document.hidden) load(); }, 60000);
    $$("#dkRange button").forEach(function (b) {
      b.addEventListener("click", function () {
        $$("#dkRange button").forEach(function (x) { x.classList.toggle("on", x === b); });
        range = +b.getAttribute("data-m");
        load();
      });
    });
  }

  // ------------------------------------------------------------------ the history chart (SVG, one axis 0–100 %)
  function chart(box, series) {
    if (!box) return;
    var svg = $("svg", box), tip = $(".tip", box);
    var W = box.clientWidth || 600, H = box.clientHeight || 170, L = 30, B = 18;
    var all = [];
    series.forEach(function (s) { (s.pts || []).forEach(function (p) { all.push(p[0]); }); });
    if (all.length < 2) { svg.innerHTML = '<text x="' + W / 2 + '" y="' + H / 2 + '" text-anchor="middle" fill="#8b918c" font-size="12">The history fills in a few minutes.</text>'; return; }
    var t0 = Math.min.apply(null, all), t1 = Math.max.apply(null, all), top = 100;
    series.forEach(function (s) { (s.pts || []).forEach(function (p) { if (p[1] > top) top = Math.ceil(p[1] / 50) * 50; }); });
    var x = function (t) { return L + (t - t0) / Math.max(1, t1 - t0) * (W - L - 4); };
    var y = function (v) { return 4 + (1 - v / top) * (H - B - 6); };
    var g = '<g class="grid">';
    [0, 0.5, 1].forEach(function (f) { var yy = y(top * f); g += '<line x1="' + L + '" x2="' + W + '" y1="' + yy + '" y2="' + yy + '"/><text x="0" y="' + (yy + 3) + '">' + Math.round(top * f) + "%</text>"; });
    for (var k = 0; k <= 4; k++) { var tt = t0 + (t1 - t0) * k / 4; g += '<text x="' + x(tt) + '" y="' + (H - 3) + '" text-anchor="middle">' + new Date(tt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + "</text>"; }
    g += "</g>";
    var paths = series.map(function (s) {
      var pts = s.pts || [];
      if (pts.length < 2) return "";
      var d = pts.map(function (p, i) { return (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1); }).join(" ");
      return '<path class="a" fill="' + s.color + '" d="' + d + " L" + x(pts[pts.length - 1][0]).toFixed(1) + " " + y(0) + " L" + x(pts[0][0]).toFixed(1) + " " + y(0) + ' Z"/>' +
        '<path class="l" stroke="' + s.color + '" d="' + d + '"/>';
    }).join("");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = g + paths + '<line class="cross" y1="4" y2="' + (H - B) + '" x1="-9" x2="-9"/>';
    var cross = $(".cross", svg);
    svg.onmousemove = function (e) {
      var r = svg.getBoundingClientRect(), mx = (e.clientX - r.left) / r.width * W;
      var t = t0 + (mx - L) / (W - L - 4) * (t1 - t0);
      var lines = series.map(function (s) {
        var best = null;
        (s.pts || []).forEach(function (p) { if (!best || Math.abs(p[0] - t) < Math.abs(best[0] - t)) best = p; });
        return best ? '<span style="color:' + s.color + '">●</span> ' + s.name + " " + best[1].toFixed(1) + s.unit : "";
      }).filter(Boolean);
      cross.setAttribute("x1", mx); cross.setAttribute("x2", mx);
      tip.innerHTML = new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + "<br>" + lines.join("<br>");
      tip.style.left = (mx / W * 100) + "%"; tip.style.top = "20px"; tip.style.opacity = 1;
    };
    svg.onmouseleave = function () { tip.style.opacity = 0; cross.setAttribute("x1", -9); cross.setAttribute("x2", -9); };
  }

  // ------------------------------------------------------------------ the app page: live parts, logs
  function appPage() {
    var root = $("[data-dk-app]");
    if (!root) return;
    var name = root.getAttribute("data-dk-app");
    every(function () {
      return fetch("/docker/apps/" + name + "/live.json", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (s) {
        (s.parts || []).forEach(function (c) {
          var row = $('[data-part="' + c.part + '"]');
          if (!row) return;
          $("[data-cpu]", row).textContent = c.cpu.toFixed(1) + "%";
          var lim = +root.getAttribute("data-dk-limit") || 0;
          $("[data-mem]", row).textContent = bytes(c.mem) + (lim && c.part === root.getAttribute("data-dk-main") ? " of " + bytes(lim * 1048576) : "");
          $("[data-net]", row).textContent = "↓" + bits(c.rx) + " ↑" + bits(c.tx);
        });
      }).catch(function () {});
    }, 5);
    var pre = $("#dkLogs"), sel = $("#dkLogPart"), follow = $("#dkFollow");
    if (pre) {
      var logs = function () {
        if (follow && !follow.checked) return Promise.resolve();
        return fetch("/docker/apps/" + name + "/logs.json?tail=300&part=" + encodeURIComponent(sel ? sel.value : ""), { credentials: "same-origin" })
          .then(function (r) { return r.json(); }).then(function (r) {
            var stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
            pre.textContent = (r.text || "").trim() || "No output yet.";
            if (stick) pre.scrollTop = pre.scrollHeight;
          });
      };
      if (sel) sel.addEventListener("change", logs);
      every(logs, 5);
    }
  }

  // ------------------------------------------------------------------ the Django card: its check-up and buttons
  function djangoCard() {
    var card = $("[data-dk-django]"), root = $("[data-dk-app]");
    if (!card || !root || !card.getAttribute("data-dk-django")) return;
    var url = "/docker/apps/" + root.getAttribute("data-dk-app") + "/django.json", list = $("[data-dj-rows]", card), out = $("[data-dj-out]", card);
    var csrf = ($("[name=csrfmiddlewaretoken]", card) || {}).value || "";
    var ICON = { ok: "bi-check-circle-fill", warn: "bi-exclamation-circle-fill", bad: "bi-x-circle-fill" };
    var el = function (tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };
    var press = function (a, value) {                       // a switch: posted like the page's own forms
      var f = el("form"); f.method = "post";
      [["csrfmiddlewaretoken", csrf], ["a", a]].concat(value || []).forEach(function (kv) { var i = el("input"); i.type = "hidden"; i.name = kv[0]; i.value = kv[1]; f.appendChild(i); });
      document.body.appendChild(f); f.submit();
    };
    var DO = { migrate: ["Apply them", function () { run(new URLSearchParams({ what: "migrate" })); }],
      debug_off: ["Turn it off", function () { press("dj_debug", [["debug", "0"]]); }],
      key: ["Give it its own", function () { press("dj_key"); }] };
    var line = function (r) {
      var li = el("li"), i = el("i", "bi dk-dj-" + r.tone + " " + (ICON[r.tone] || "")), g = el("div", "grow");
      i.setAttribute("aria-hidden", "true"); li.appendChild(i);
      g.appendChild(el("b", "", r.title)); if (r.text) g.appendChild(el("small", "", r.text)); li.appendChild(g);
      if (r["do"] && DO[r["do"]] && csrf) { var b = el("button", "btn btn-sm btn-light text-nowrap", DO[r["do"]][0]); b.type = "button"; b.onclick = DO[r["do"]][1]; li.appendChild(b); }
      return li;
    };
    var look = function (fresh) {
      return fetch(url + (fresh ? "?fresh=1" : ""), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (r) {
        list.textContent = "";
        $("[data-dj-about]", card).textContent = r.about || "";
        (r.ok ? r.rows : [{ tone: "warn", title: "The check-up did not finish", text: r.text }]).forEach(function (x) { list.appendChild(line(x)); });
      }).catch(function () { list.textContent = ""; list.appendChild(line({ tone: "warn", title: "The box did not answer", text: "Press Check again." })); });
    };
    var run = function (body) {
      if (out) { out.hidden = false; out.textContent = "Working…"; }
      return fetch(url, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf }, body: body }).then(function (r) {
        return r.ok ? r.json() : { text: "Not allowed, or the box could not do it (" + r.status + ")." };
      }).then(function (r) { if (out) out.textContent = r.text; look(true); return r; }).catch(function () { if (out) out.textContent = "The box did not answer."; });
    };
    $$("[data-dj-run]", card).forEach(function (f) {
      f.addEventListener("submit", function (e) {
        e.preventDefault();
        run(new URLSearchParams(new FormData(f))).then(function (r) { var p = $("[type=password]", f); if (p && r && r.ok) p.value = ""; });
      });
    });
    var again = $("[data-dj-again]", card);
    if (again) again.addEventListener("click", function () { again.disabled = true; look(true).then(function () { again.disabled = false; }); });
    look(false);
  }

  // ------------------------------------------------------------------ the new-app picker, panes
  function panes() {
    $$("[data-dk-seg]").forEach(function (seg) {
      var show = function () {
        var v = ($("input:checked", seg) || {}).value;
        $$("[data-pane]", seg.closest("form") || document).forEach(function (p) { p.classList.toggle("on", p.getAttribute("data-pane") === v); });
      };
      seg.addEventListener("change", show);
      show();
    });
    $$("[data-dk-name-from]").forEach(function (inp) {
      var form = inp.closest("form"), touched = false;
      inp.addEventListener("input", function () { touched = true; });
      form.addEventListener("change", function (e) {
        if (touched || !e.target.matches("[data-suggest]")) return;
        inp.value = e.target.getAttribute("data-suggest");
        var prev = $("[data-dk-host]", form);
        if (prev) prev.textContent = inp.value;
      });
      inp.addEventListener("input", function () { var prev = $("[data-dk-host]", form); if (prev) prev.textContent = inp.value || "name"; });
    });
  }

  // ------------------------------------------------------------------ From GitHub: check the address as it is pasted
  function appName(t) {
    t = String(t || "").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^[^a-z]+/, "").replace(/-+/g, "-").replace(/-$/, "");
    return t.slice(0, 31).replace(/-$/, "") || "app";
  }
  function github() {
    var pane = $("[data-dk-gh]");
    if (!pane) return;
    var form = pane.closest("form"), url = $("[data-dk-gh-url]", pane), tok = $("[data-dk-gh-token]", pane);
    var say = $("[data-dk-gh-say]", pane), br = $("[data-dk-gh-branch]", pane), list = $("#dkGhBranches"), push = $("[data-dk-gh-push]", pane);
    var name = $("[data-dk-name-from]", form), csrf = ($("[name=csrfmiddlewaretoken]", form) || {}).value || "";
    var timer = null, asked = "";
    var tell = function (kind, html) { say.className = "dk-gh-say " + kind; say.innerHTML = html; };
    var check = function () {
      var u = url.value.trim(), key = u + "|" + (tok.value ? "t" : "");
      if (!u) { tell("", '<i class="bi bi-info-circle"></i> Public projects need nothing more. The box checks the address as you paste it.'); return; }
      if (key === asked) return;
      asked = key;
      tell("busy", '<span class="dk-spin" style="width:12px;height:12px"></span> Asking ' + esc(u) + "…");
      fetch("/api/v1/forge/peek/", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf }, body: JSON.stringify({ url: u, secret: tok.value }) })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (x) {
          if (asked !== key) return;
          if (!x.ok) { tell("bad", '<i class="bi bi-x-circle-fill"></i> ' + esc(x.j.error || "It did not answer.")); return; }
          var j = x.j;
          list.innerHTML = j.branches.slice(0, 200).map(function (b) { return '<option value="' + esc(b) + '">'; }).join("");
          if (!br.value && j.branch) br.placeholder = j.branch;
          if (name && !name.dataset.touched) { name.value = appName(j.name); name.dispatchEvent(new Event("input")); name.dataset.touched = ""; }
          tell("ok", '<i class="bi bi-check-circle-fill"></i> <a href="' + esc(j.web) + '" target="_blank" rel="noopener">' + esc(j.web.replace(/^https:\/\/(github\.com\/)?/, "")) + "</a> · " +
            (j.empty ? "empty: the first version waits for a push" : j.branches.length + " branch" + (j.branches.length === 1 ? "" : "es") + " · deploys <b>" + esc(br.value || j.branch) + "</b>") +
            (tok.value ? " · the token works for reading" : ""));
        }).catch(function () { if (asked === key) tell("bad", '<i class="bi bi-x-circle-fill"></i> The box did not answer.'); });
    };
    var soon = function () { clearTimeout(timer); timer = setTimeout(check, 500); };
    url.addEventListener("input", soon);
    url.addEventListener("paste", function () { setTimeout(check, 30); });
    tok.addEventListener("change", function () { asked = ""; check(); });
    tok.addEventListener("input", function () { push.disabled = !tok.value.trim(); if (push.disabled) push.checked = false; });
    if (name) name.addEventListener("input", function (e) { if (e.isTrusted) name.dataset.touched = "1"; });
    if (url.value) check();
  }

  // ------------------------------------------------------------------ a change that the firewall needs: save, then Apply
  function thenApply() {
    $$("form[data-dk-then-apply]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        if (!(window.EHS && EHS.apply && window.fetch)) return;           // a plain post; the page asks for Apply
        e.preventDefault();
        var btn = $("button", form);
        if (btn) btn.disabled = true;
        fetch(form.getAttribute("action") || location.pathname, { method: "POST", body: new FormData(form), credentials: "same-origin" })
          .then(function (r) { if (!r.ok) throw new Error(r.status); return EHS.apply(true); })
          .catch(function () { form.submit(); });
      });
    });
  }

  // ------------------------------------------------------------------ copy buttons, logs of any container
  document.addEventListener("click", function (e) {
    var c = e.target.closest("[data-dk-copy]");
    if (c) {
      var el = document.getElementById(c.getAttribute("data-dk-copy"));
      var text = el ? (el.value != null && el.tagName === "TEXTAREA" ? el.value : el.textContent) : "";
      var done = function () { var was = c.innerHTML; c.innerHTML = '<i class="bi bi-check2"></i> Copied'; setTimeout(function () { c.innerHTML = was; }, 1400); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text.trim()).then(done, done);
      else { var ta = document.createElement("textarea"); ta.value = text.trim(); document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); } catch (x) { /* */ } document.body.removeChild(ta); done(); }
      return;
    }
    var lg = e.target.closest("[data-dk-logs]");
    if (lg) {
      e.preventDefault();
      var box = $("#dkCtLogs"), pre = $("#dkCtLogsPre");
      if (!box) return;
      $("#dkCtLogsName").textContent = lg.getAttribute("data-dk-logs");
      pre.textContent = "Loading…";
      box.hidden = false;
      box.scrollIntoView({ behavior: "smooth", block: "nearest" });
      fetch("/docker/containers/logs.json?name=" + encodeURIComponent(lg.getAttribute("data-dk-logs")), { credentials: "same-origin" })
        .then(function (r) { return r.json(); }).then(function (r) { pre.textContent = (r.text || "").trim() || "No output."; pre.scrollTop = pre.scrollHeight; });
    }
  });

  // ------------------------------------------------------------------ an install or update that runs: follow it
  function progress() {
    var el = $("[data-dk-follow]");
    if (!el) return;
    var t = setInterval(function () {
      fetch("/docker/progress.json", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (p) {
        if (p.state && p.state !== "running") { clearInterval(t); location.reload(); }
      }).catch(function () {});
    }, 4000);
  }

  monitor();
  appPage();
  djangoCard();
  panes();
  github();
  thenApply();
  progress();
})();
