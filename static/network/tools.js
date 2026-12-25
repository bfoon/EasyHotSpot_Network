/* Network doctor & tools — runs the tools over /network/diag/run/, follows the long ones (/network/diag/job/<id>/)
   and draws their results. */
(function () {
  "use strict";
  var COLORS = ["#257de0", "#f47230", "#0b7a4b", "#8b5cf6", "#c2410c", "#0e7490"];
  var ICON = {ok: "bi-check-circle-fill", warn: "bi-exclamation-triangle-fill", fail: "bi-x-octagon-fill",
              info: "bi-info-circle-fill", run: "bi-arrow-repeat"};
  var AREA = {box: "the box", lines: "lines", balance: "sharing", plans: "customers", routers: "routers", dns: "DNS"};

  function $(s, el) { return (el || document).querySelector(s); }
  function $$(s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); }
  function esc(s) { return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
  function csrf() { var i = $("[name=csrfmiddlewaretoken]"); return i ? i.value : ""; }
  function mb(v) { return v == null ? "—" : (v >= 100 ? Math.round(v) : (Math.round(v * 10) / 10)) + " Mbps"; }
  function ms(v) { return v == null ? "—" : Math.round(v) + " ms"; }
  function json(id) { var e = document.getElementById(id); try { return e ? JSON.parse(e.textContent || "null") : null; } catch (x) { return null; } }

  function post(url, data) {
    return fetch(url, {method: "POST", body: JSON.stringify(data || {}),
                       headers: {"Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": csrf(),
                                 "X-Requested-With": "fetch"}})
      .then(function (r) { return r.json().catch(function () { return {ok: false, error: "The box answered " + r.status}; }); });
  }
  function follow(jid, onTick) {
    return new Promise(function (resolve) {
      (function tick() {
        fetch("/network/diag/job/" + jid + "/", {headers: {"Accept": "application/json"}}).then(function (r) { return r.json(); })
          .then(function (rec) {
            onTick && onTick(rec);
            if (rec.state === "run") setTimeout(tick, 1000); else resolve(rec);
          }).catch(function () { setTimeout(tick, 2500); });
      })();
    });
  }
  function steps(rec) {
    return (rec.steps || []).map(function (s) {
      return '<div class="st ' + s.state + '"><i class="bi ' + (ICON[s.state] || ICON.info) + '"></i><span>' + esc(s.text) + "</span></div>";
    }).join("");
  }
  function err(out, e) { out.innerHTML = '<div class="alert alert-danger py-2 small mb-0"><i class="bi bi-x-octagon"></i> ' + esc(e) + "</div>"; }

  // ---------------------------------------------------------------- the doctor
  var report = $("#ntReport"), live = $("#ntLive"), last = $("#ntLast");
  function renderReport(rep, id) {
    if (!rep || !rep.chain) return;
    var fixed = rep.fixed || [];
    var chain = rep.chain.map(function (c, i) {
      return (i ? '<div class="nt-arrow"><i class="bi bi-arrow-right"></i></div>' : "") +
        '<div class="nt-node ' + esc(c.level) + (c.narrowest ? " narrowest" : "") + '"><div class="lb">' + esc(c.label) + '</div><div class="v">' +
        esc(c.value) + '</div><div class="d">' + esc(c.detail) + "</div></div>";
    }).join("");
    var bad = rep.findings.filter(function (f) { return f.level === "fail" || f.level === "warn" || f.level === "info"; });
    var good = rep.findings.filter(function (f) { return f.level === "ok"; });
    function row(f) {
      var done = f.fix && fixed.indexOf(f.fix) >= 0;
      return '<div class="nt-find ' + esc(f.level) + (done ? " done" : "") + '"><i class="ic bi ' + ICON[f.level] + '"></i><div><span class="area">' +
        esc(AREA[f.area] || f.area) + '</span><span class="t">' + esc(f.title) + "</span>" + (f.detail ? '<div class="dt">' + esc(f.detail) + "</div>" : "") +
        (done ? '<div class="small text-success mt-1"><i class="bi bi-check2"></i> Done — Apply to put it on</div>' : "") + "</div>" +
        (f.fix && !done ? '<button class="btn btn-sm btn-primary fixbtn" data-fix="' + esc(f.fix) + '">' + esc(f.fix_label || "Fix") + "</button>" : "<span></span>") + "</div>";
    }
    var at = rep.at ? new Date(rep.at).toLocaleString() : "";
    var used = (rep.speeds || []).reduce(function (a, s) { return a + (s.mb || 0); }, 0);
    report.innerHTML = '<div class="ehs-card"><div class="hd"><i class="bi bi-heart-pulse"></i> The network doctor\'s report' +
      '<span class="ms-auto small fw-normal text-muted">' + esc(at) + (rep.seconds ? " · " + rep.seconds + " s" : "") +
      (used ? " · about " + Math.round(used) + " MB used" : "") + (rep.quick ? " · quick" : "") + "</span></div>" +
      '<div class="bd"><div class="nt-chain">' + chain + '</div><div class="nt-answer mb-2">' +
      (rep.answer || []).map(function (a) { return "<p>" + esc(a) + "</p>"; }).join("") + "</div>" +
      bad.map(row).join("") +
      (good.length ? '<details class="mt-2"><summary class="small text-muted">What is fine (' + good.length + ")</summary>" + good.map(row).join("") + "</details>" : "") +
      '<div class="small text-muted mt-2" data-fix-msg></div></div></div>';
    report.hidden = false;
    report.dataset.id = id || rep.id || "";
  }
  report && report.addEventListener("click", function (e) {
    var b = e.target.closest("[data-fix]"); if (!b) return;
    b.disabled = true;
    post("/network/diag/fix/", {test: report.dataset.id, key: b.dataset.fix}).then(function (r) {
      var m = $("[data-fix-msg]", report);
      if (!r.ok) { b.disabled = false; m.innerHTML = '<span class="text-danger">' + esc(r.error) + "</span>"; return; }
      var f = b.closest(".nt-find"); f.classList.add("done");
      f.querySelector("div").insertAdjacentHTML("beforeend", '<div class="small text-success mt-1"><i class="bi bi-check2"></i> ' + esc(r.did) + "</div>");
      m.innerHTML = '<i class="bi bi-lightning-charge"></i> Box settings changed: press <b>Apply</b> at the top of the page (it appears after a reload) — the box tests the internet and goes back by itself if it loses it.';
    });
  });
  function runDoctor(quick) {
    var routers = $$("[data-router]:checked").map(function (c) { return c.value; });
    var all = $$("[data-router]").length;
    $$("[data-doctor]").forEach(function (b) { b.disabled = true; });
    live.hidden = false; last.hidden = true;
    live.innerHTML = '<div class="st run"><i class="bi ' + ICON.run + '"></i><span>Starting…</span></div>';
    post("/network/diag/run/", {tool: "doctor", quick: !!quick, routers: routers.length === all ? null : routers}).then(function (r) {
      if (!r.ok) { live.innerHTML = '<div class="st fail"><i class="bi bi-x-octagon-fill"></i><span>' + esc(r.error) + "</span></div>"; return; }
      watchDoctor(r.job);
    });
  }
  function watchDoctor(jid) {
    follow(jid, function (rec) { live.innerHTML = steps(rec); }).then(function (rec) {
      $$("[data-doctor]").forEach(function (b) { b.disabled = false; });
      if (rec.state === "error") { live.insertAdjacentHTML("beforeend", '<div class="st fail"><i class="bi bi-x-octagon-fill"></i><span>' + esc(rec.error) + "</span></div>"); return; }
      var rep = rec.result || {};
      last.innerHTML = '<div class="nt-last"><span class="k">Just now</span>' + (rep.answer || []).map(function (a) { return '<p class="mb-1 mt-1">' + esc(a) + "</p>"; }).join("") + "</div>";
      live.hidden = true; last.hidden = false;
      renderReport(rep, rep.id);
      report.scrollIntoView({behavior: "smooth", block: "start"});
    });
  }
  $$("[data-doctor]").forEach(function (b) { b.addEventListener("click", function () { runDoctor(b.dataset.doctor === "quick"); }); });
  var showLast = $("[data-show-report]");
  showLast && showLast.addEventListener("click", function () { renderReport(json("ntDoctor"), json("ntDoctorId")); report.scrollIntoView({behavior: "smooth"}); });
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-open-report]"); if (!b) return;
    fetch("/network/diag/test/" + b.dataset.openReport + "/").then(function (r) { return r.json(); }).then(function (t) {
      renderReport(t.result, t.id); report.scrollIntoView({behavior: "smooth"});
    });
  });
  $$("[data-router]").forEach(function (c) { c.addEventListener("change", function () { var n = $("[data-rcount]"); if (n) n.textContent = $$("[data-router]:checked").length; }); });
  if (live && live.dataset.running) watchDoctor(live.dataset.running);

  // ---------------------------------------------------------------- tabs
  $$("[data-tab]").forEach(function (a) {
    a.addEventListener("click", function (e) {
      e.preventDefault();
      $$("[data-tab]").forEach(function (x) { x.classList.toggle("on", x === a); });
      $$(".nt-pane").forEach(function (p) { p.hidden = "#" + p.id !== a.getAttribute("href"); });
      if (a.getAttribute("href") === "#t-history") drawHistory();
      history.replaceState(null, "", a.getAttribute("href"));
    });
  });
  if (location.hash) { var t = $('[data-tab][href="' + location.hash + '"]'); if (t) t.click(); }
  if ($('[data-out="path"] pre')) { var tp = $('[data-tab][href="#t-path"]'); if (tp) tp.click(); }   // the old one-tool form's answer

  // ---------------------------------------------------------------- the tools
  function fields(form) {
    var d = {};
    $$("input, select", form).forEach(function (i) {
      if (!i.name) return;
      if (i.type === "checkbox") d[i.name] = i.checked;
      else if (i.multiple) d[i.name] = $$("option:checked", i).map(function (o) { return o.value; });
      else d[i.name] = i.value;
    });
    return d;
  }
  function bar(v, max, up) { return '<div class="nt-bar' + (up ? " up" : "") + '"><i style="width:' + Math.max(2, Math.min(100, 100 * (v || 0) / (max || 1))) + '%"></i></div>'; }
  var R = {};
  R.text = function (out, r) { out.innerHTML = '<pre class="ehs-code mb-0">' + esc(r.output) + "</pre>"; };
  R.speed = function (out, r) {
    var ls = r.lines || [], max = Math.max.apply(null, ls.map(function (l) { return Math.max(l.down || 0, l.up || 0); }).concat([1]));
    out.innerHTML = '<table class="table nt-table"><thead><tr><th>Line</th><th>Download</th><th>Upload</th><th class="nt-num">Delay quiet → busy</th><th>Grade</th><th class="nt-num">Data</th></tr></thead><tbody>' +
      ls.map(function (l) {
        return "<tr><td><b>" + esc(l.line) + '</b><div class="small text-muted">' + esc(l.iface) + (l.server ? " · " + esc(l.server) : "") + "</div></td>" +
          (l.down_error ? '<td colspan="2" class="text-danger small">' + esc(l.down_error) + "</td>" :
           '<td style="min-width:170px"><div class="nt-big">' + mb(l.down).replace(" Mbps", " <small>Mbps</small>") + "</div>" + bar(l.down, max) + "</td>" +
           '<td style="min-width:150px">' + (l.up != null ? '<div class="nt-big">' + mb(l.up).replace(" Mbps", " <small>Mbps</small>") + "</div>" + bar(l.up, max, true) : '<span class="text-muted">—</span>') + "</td>") +
          '<td class="nt-num">' + ms(l.idle_ms) + " → " + ms(Math.max(l.loaded_ms || 0, l.up_loaded_ms || 0) || null) +
          (l.loss ? '<div class="small text-danger">' + l.loss + "% lost</div>" : "") + "</td>" +
          "<td>" + (l.grade ? '<span class="nt-grade ' + l.grade + '" title="How much the delay grows when the line is full">' + l.grade + "</span>" : "") + "</td>" +
          '<td class="nt-num small text-muted">' + (l.mb || 0) + " MB</td></tr>";
      }).join("") + "</tbody>" + (ls.length > 1 ? '<tfoot><tr><td>Together</td><td class="fw-bold">' + mb(r.total_down) + '</td><td class="fw-bold">' + mb(r.total_up) + "</td><td colspan=3></td></tr></tfoot>" : "") +
      '</table><div class="small text-muted">Grade: A/B fine · C noticeable · D/F calls and games break up when someone downloads — turn on the line\'s <b>smart queue</b> just below its upload speed (the doctor sets it for you).</div>';
  };
  R.watch = function (out, r, live) {
    var rounds = (live ? r.rounds : r.rounds) || [];
    var names = {};
    rounds.forEach(function (x) { Object.keys(x.lines || {}).forEach(function (n) { names[n] = 1; }); });
    var lanes = Object.keys(names).map(function (n, li) {
      var W = 600, H = 64, pts = [], miss = []; void li;
      var vals = rounds.map(function (x) {
        var v = x.lines[n] || {}, net = Object.keys(v).filter(function (k) { return k !== "gw"; }).map(function (k) { return v[k]; });
        var got = net.filter(function (z) { return z != null; });
        return {gw: v.gw, gwLost: "gw" in v && v.gw == null, net: got.length ? Math.min.apply(null, got) : null};
      });
      var maxv = Math.max.apply(null, vals.map(function (v) { return v.net || 0; }).concat([50]));
      var step = W / Math.max(vals.length - 1, 1);
      vals.forEach(function (v, i) {
        var x = (i * step).toFixed(1);
        if (v.net != null) pts.push(x + "," + (H - 6 - (H - 14) * v.net / maxv).toFixed(1));
        if (v.gwLost) miss.push('<rect x="' + (x - 1.5) + '" y="0" width="3" height="' + H + '" fill="#ce1126" opacity=".75"><title>Modem missed</title></rect>');
        else if (v.net == null) miss.push('<rect x="' + (x - 1.5) + '" y="0" width="3" height="' + H + '" fill="#f47230" opacity=".7"><title>Internet missed</title></rect>');
      });
      var verdict = (r.lines || []).filter(function (x) { return x.line === n; })[0];
      return '<div class="nt-lane"><div class="hd"><b>' + esc(n) + "</b>" + (verdict ? '<span class="nt-pill ' + verdict.verdict + '">' + esc(verdict.verdict) + "</span>" +
          '<span class="small text-muted">modem lost ' + verdict.gw_loss + "% · internet lost " + verdict.net_loss + "% · typical " + ms(verdict.median_ms) + " · worst " + ms(verdict.max_ms) + "</span>" : '<span class="small text-muted">' + vals.length + " s</span>") +
        '</div><svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none">' + miss.join("") +
        '<polyline fill="none" stroke="#257de0" stroke-width="2" vector-effect="non-scaling-stroke" points="' + pts.join(" ") + '"/></svg></div>';
    }).join("");
    var words = (r.lines || []).length ? '<div class="small mt-2">' + r.lines.map(function (x) {
      var w = {steady: "steady — no drops", local: "drops at its own modem: the cable, the modem or a radio link", isp: "the modem answers but the internet behind it drops: the ISP", spiky: "no drops, but the delay jumps (busy line or radio link)"}[x.verdict];
      return "<div><b>" + esc(x.line) + ":</b> " + esc(w) + "</div>";
    }).join("") + "</div>" : "";
    out.innerHTML = '<div class="nt-legend mb-2"><span><i style="background:#257de0"></i>delay to the internet (lower is better)</span><span><i style="background:#ce1126"></i>the line\'s modem missed</span><span><i style="background:#f47230"></i>the internet missed</span>' +
      (live ? '<span class="ms-auto">' + (r.n || 0) + " / " + (r.of || "?") + " s</span>" : "") + '</div><div class="nt-watch">' + (lanes || '<div class="text-muted small">Waiting for the first round…</div>') + "</div>" + words;
  };
  R.path = function (out, r) {
    if (r.output !== undefined && !r.hops) return R.text(out, r);
    out.innerHTML = (r.loss_from ? '<div class="alert alert-warning py-2 small"><i class="bi bi-exclamation-triangle"></i> Loss starts at <b>' + esc(r.loss_from) + "</b> and lasts to the end — the trouble is there or after it.</div>" :
      '<div class="small text-success mb-2"><i class="bi bi-check-circle"></i> No loss that lasts to the end.</div>') +
      '<table class="table table-sm nt-table"><thead><tr><th>#</th><th>Hop</th><th class="nt-num">Lost</th><th class="nt-num">Typical</th><th class="nt-num">Best</th><th class="nt-num">Worst</th></tr></thead><tbody>' +
      (r.hops || []).map(function (h) {
        return '<tr class="' + (h.loss >= 5 ? "table-warning" : "") + '"><td>' + h.hop + '</td><td class="mono">' + esc(h.host) + '</td><td class="nt-num">' + h.loss + '%</td><td class="nt-num">' + h.avg + ' ms</td><td class="nt-num">' + h.best + ' ms</td><td class="nt-num">' + h.worst + " ms</td></tr>";
      }).join("") + '</tbody></table><details class="small"><summary class="text-muted">The raw output</summary><pre class="ehs-code">' + esc(r.output) + "</pre></details>";
  };
  R.dnsbench = function (out, r) {
    var max = Math.max.apply(null, (r.servers || []).map(function (s) { return s.median_ms || 0; }).concat([1]));
    out.innerHTML = '<table class="table nt-table"><thead><tr><th>Server</th><th>Typical answer</th><th class="nt-num">Slowest</th><th class="nt-num">No answer</th></tr></thead><tbody>' +
      r.servers.map(function (s) {
        return "<tr><td><b>" + esc(s.name) + '</b><div class="small text-muted mono">' + esc(s.server) + '</div></td><td style="min-width:200px"><div class="d-flex gap-2 align-items-center"><span class="nt-num" style="width:60px">' + ms(s.median_ms) + "</span>" + bar(s.median_ms, max) + '</div></td><td class="nt-num">' + ms(s.max_ms) + '</td><td class="nt-num ' + (s.failed ? "text-danger" : "") + '">' + s.failed + "/" + s.asked + "</td></tr>";
      }).join("") + "</tbody></table>" + (r.fastest && r.fastest.length ? '<div class="small">Fastest from here: <b>' + esc(r.fastest.join(", ")) + "</b> — put them in Network › DNS & filtering › Upstream DNS (or let the doctor do it).</div>" : "");
  };
  R.mtu = function (out, r) {
    out.innerHTML = '<table class="table table-sm nt-table mb-0"><tbody>' + r.rows.map(function (x) {
      var note = x.mtu == null ? esc(x.error || "unknown") : x.mtu >= 1500 ? "normal" : x.mtu >= 1492 ? "PPPoE — normal for that line" : "small: big pages may hang — clamp the MSS";
      return "<tr><td><b>" + esc(x.line) + '</b></td><td class="nt-num">' + (x.mtu || "—") + '</td><td class="small">' + note + "</td></tr>";
    }).join("") + "</tbody></table>";
  };
  R.port = function (out, r) {
    out.innerHTML = '<table class="table table-sm nt-table mb-0"><tbody>' + r.rows.map(function (x) {
      return "<tr><td><b>" + esc(x.line) + "</b></td><td>" + (x.open ? '<span class="text-success"><i class="bi bi-unlock"></i> open</span> ' + ms(x.ms) : '<span class="text-danger"><i class="bi bi-lock"></i> closed</span> <span class="small">' + esc(x.error) + "</span>") + '</td><td class="small text-muted mono">' + esc(x.ip || "") + "</td></tr>";
    }).join("") + "</tbody></table>";
  };
  R.top = function (out, r) {
    out.innerHTML = '<div class="d-flex gap-4 mb-2"><div><div class="small text-muted">Online</div><div class="nt-big">' + r.online + '</div></div><div><div class="small text-muted">Downloading now</div><div class="nt-big">' + mb(r.total_down) +
      '</div></div><div><div class="small text-muted">Uploading now</div><div class="nt-big">' + mb(r.total_up) + "</div></div></div>" +
      '<table class="table table-sm nt-table"><thead><tr><th>Address</th><th>Who</th><th>Where</th><th class="nt-num">Down</th><th class="nt-num">Up</th><th class="nt-num">Plan</th></tr></thead><tbody>' +
      (r.rows.length ? r.rows.map(function (x) {
        return '<tr><td class="mono">' + esc(x.ip) + "</td><td>" + esc(x.who) + '</td><td class="small">' + esc(x.where) + (x.reported ? ' <span class="text-muted">(router)</span>' : "") + '</td><td class="nt-num">' + mb(x.down_mbps) + '</td><td class="nt-num">' + mb(x.up_mbps) + '</td><td class="nt-num">' + mb(x.plan_mbps) + "</td></tr>";
      }).join("") : '<tr><td colspan="6" class="text-muted">Nobody is moving data right now.</td></tr>') + "</tbody></table>";
  };
  R.share = function (out, r) {
    var tot = r.total || 1;
    out.innerHTML = '<div class="small text-muted mb-2">' + r.total + " connections in the box's table now.</div>" + Object.keys(r.lines || {}).map(function (n) {
      var l = r.lines[n];
      return '<div class="mb-3"><div class="d-flex"><b>' + esc(n) + '</b><span class="ms-auto small">' + l.conns + " connections · " + l.sources + " devices</span></div>" + bar(l.conns, tot) +
        '<div class="small text-muted mt-1">' + l.top.slice(0, 8).map(function (t) { return '<span class="mono">' + esc(t[0]) + "</span> " + t[1]; }).join(" · ") + "</div></div>";
    }).join("");
  };
  R.facts = function (out, r) {
    var f = r.facts || {}, c = f.cpu || {}, rows = Object.keys(f.ifaces || {}).sort().map(function (n) {
      var i = f.ifaces[n], bad = i.rx_errors + i.tx_errors + (i.rx_crc_errors || 0);
      var q = (f.qdisc || {})[n];
      return "<tr><td><b>" + esc(n) + '</b></td><td class="small">' + esc(i.state) + "</td><td>" + (i.speed ? i.speed + " Mb/s" : "—") + (i.duplex === "half" ? ' <span class="text-danger">half</span>' : "") +
        '</td><td class="nt-num ' + (bad > 100 ? "text-danger" : "") + '">' + bad + '</td><td class="nt-num">' + (i.rx_dropped + i.tx_dropped) + '</td><td class="small">' + (q ? esc(q.kind + (q.bandwidth ? " " + q.bandwidth : "") + (q.dropped ? " · " + q.dropped + " dropped" : "")) : "") + "</td></tr>";
    }).join("");
    out.innerHTML = '<div class="row g-3"><div class="col-lg-8"><table class="table table-sm nt-table"><thead><tr><th>Port</th><th>State</th><th>Link</th><th class="nt-num">Damaged</th><th class="nt-num">Dropped</th><th>Queue</th></tr></thead><tbody>' + rows + "</tbody></table></div>" +
      '<div class="col-lg-4"><div class="small text-muted">Processor</div><div class="nt-big">' + (c.busy != null ? Math.round(c.busy) + "%" : "—") + ' <small>busy · ' + (c.count || "?") + " cores</small></div>" +
      (c.cores || []).map(function (x) { return '<div class="d-flex gap-2 align-items-center small"><span style="width:44px">' + esc(x.cpu) + "</span>" + bar(x.busy, 100, x.busy > 85) + '<span class="nt-num" style="width:42px">' + Math.round(x.busy) + "%</span></div>"; }).join("") +
      '<div class="small mt-2">Connections: ' + ((f.conntrack || {}).count || 0) + " of " + ((f.conntrack || {}).max || "?") + (f.ips_inline ? '<br><i class="bi bi-shield"></i> Shield checks every packet (IPS)' : "") + "</div></div></div>";
  };
  R.router_speed = function (out, r) {
    if (!r.ok) return err(out, r.error || "The router did not answer.");
    var fb = r.from_box || {}, fn = r.from_net || {};
    function card(k, v, s, lvl) { return '<div class="col-6 col-lg-3"><div class="nt-node ' + (lvl || "ok") + '"><div class="lb">' + k + '</div><div class="v">' + v + '</div><div class="d">' + (s || "") + "</div></div></div>"; }
    out.innerHTML = '<div class="row g-2">' +
      card("Box → " + esc(r.name), mb(fb.mbps), fb.error ? esc(fb.error) : "the cable, switch or radio between them", fb.mbps ? "ok" : "warn") +
      card("From the internet", mb(fn.mbps), fn.error ? esc(fn.error) : (r.via_box ? "through the box" : "through its own lines"), fn.mbps ? "ok" : "warn") +
      card("Processor", (r.cpu_load != null ? r.cpu_load : r.cpu_idle) + "%", "quiet " + (r.cpu_idle != null ? r.cpu_idle + "%" : "—") + " · " + esc(r.board || ""), (r.cpu_load || 0) >= 85 ? "fail" : "ok") +
      card("Port " + esc(r.uplink || "?"), esc(r.uplink_rate || "—"), (r.uplink_errors || 0) + " damaged packets", (r.uplink_errors || 0) > 100 ? "warn" : "ok") + "</div>" +
      '<div class="small mt-2">' + esc(r.online || 0) + " customers online · " + Object.keys(r.limits || {}).map(function (k) { return r.limits[k] + " held at " + esc(k); }).join(", ") +
      (r.fasttrack ? " · fasttrack on" : "") + (r.pcc ? " · shares its own lines (PCC)" : "") + " · ping to 1.1.1.1 " + ms((r.ping || {}).avg) + ((r.ping || {}).loss ? ", " + r.ping.loss + "% lost" : "") + " · RouterOS " + esc(r.version || "") + "</div>";
  };
  R.router_top = function (out, r) {
    var g = r.grant, note = r.note ? '<div class="alert alert-info small py-2 mb-2"><i class="bi bi-info-circle"></i> ' + esc(r.note) +
      (g ? ' To see every address with Torch, give it that right: on the router page, <b>Fix the box\'s login on this router</b> does it, or paste this in the router\'s terminal as admin:<pre class="mono small mb-0 mt-1 user-select-all">' + esc(g.line) + "</pre>" : "") + "</div>" : "";
    out.innerHTML = note + '<div class="small text-muted mb-1">On ' + esc(r.iface) + ", over 3 seconds" + (r.how === "torch" ? "" : r.how === "hotspot" ? " (hotspot counters)" : " (simple queues)") + ":</div>" + '<table class="table table-sm nt-table"><thead><tr><th>Customer</th><th class="nt-num">Down</th><th class="nt-num">Up</th></tr></thead><tbody>' +
      (r.rows.length ? r.rows.map(function (x) { return '<tr><td class="mono">' + esc(x.ip) + (x.who ? ' <span class="text-muted small">' + esc(x.who) + "</span>" : "") + '</td><td class="nt-num">' + mb(x.down_mbps) + '</td><td class="nt-num">' + mb(x.up_mbps) + "</td></tr>"; }).join("") : '<tr><td colspan="3" class="text-muted">Nobody is moving data.</td></tr>') + "</tbody></table>";
  };
  R.router_ping = function (out, r) { out.innerHTML = '<div class="nt-big">' + ms(r.avg) + ' <small>from the router · ' + r.loss + "% lost" + (r.max != null ? " · worst " + ms(r.max) : "") + "</small></div>"; };
  R.capture = function (out, r) {
    out.innerHTML = '<a class="btn btn-sm btn-primary" href="/network/diag/capture/' + esc(r.name) + '"><i class="bi bi-download"></i> ' + esc(r.name) + "</a> <span class=\"small text-muted\">" +
      Math.round((r.bytes || 0) / 1024) + " KB" + (r.packets != null ? " · " + r.packets + " packets" : "") + " — open it in Wireshark.</span>";
  };
  var OUT = {ping: "path", traceroute: "path", mtr: "path", dns: "path", arping: "path", path: "path", share: "top", top: "top",
             router_speed: "router", router_top: "router", router_ping: "router"};

  function runTool(tool, form) {
    var d = fields(form); d.tool = tool;
    var out = $('[data-out="' + (OUT[tool] || tool) + '"]');
    var btns = $$("button", form); btns.forEach(function (b) { if (!b.dataset.stop) b.disabled = true; });
    out.innerHTML = '<div class="text-muted small"><span class="spinner-border spinner-border-sm"></span> Working…</div>';
    var done = function () { btns.forEach(function (b) { b.disabled = false; }); var s = $("[data-stop]", form); if (s) s.hidden = true; };
    post("/network/diag/run/", d).then(function (r) {
      if (!r.ok) { done(); return err(out, r.error); }
      if (!r.job) { done(); return (R[tool] || R.text)(out, r); }
      var stop = $("[data-stop]", form);
      if (stop) { stop.hidden = false; stop.onclick = function () { post("/network/diag/job/" + r.job + "/stop/"); }; }
      follow(r.job, function (rec) {
        if (tool === "watch") R.watch(out, rec.data || {}, true);
        else if (rec.state === "run") out.innerHTML = '<div class="nt-live" style="background:#0f172a">' + steps(rec) + "</div>";
      }).then(function (rec) {
        done();
        if (rec.state === "error") return err(out, rec.error);
        (R[tool] || R.text)(out, rec.result || {});
      });
    });
  }
  $$("form[data-tool]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var sel = form.querySelector("select[name=tool]");
      runTool(sel ? sel.value : form.dataset.tool, form);
    });
    $$("[data-tool-btn]", form).forEach(function (b) { b.addEventListener("click", function () { runTool(b.dataset.toolBtn, form); }); });
  });

  // ---------------------------------------------------------------- history chart
  var drawn = false;
  function drawHistory() {
    if (drawn) return; drawn = true;
    var box = $("#ntHist"), series = json("ntSeries") || {}, names = Object.keys(series);
    if (!box) return;
    if (!names.length) { box.innerHTML = '<div class="text-muted small">No speed tests in the last 30 days. Run one, or let the box test by itself (settings on the right).</div>'; return; }
    var W = 760, H = 220, L = 46, B = 26, T = 10, all = [];
    names.forEach(function (n) { series[n].forEach(function (p) { if (p[1] != null) all.push(p); }); });
    var t0 = Math.min.apply(null, all.map(function (p) { return Date.parse(p[0]); })), t1 = Math.max.apply(null, all.map(function (p) { return Date.parse(p[0]); }));
    var vmax = Math.max.apply(null, all.map(function (p) { return p[1]; }).concat([1])) * 1.1;
    function x(t) { return L + (W - L - 10) * (t1 > t0 ? (Date.parse(t) - t0) / (t1 - t0) : 0.5); }
    function y(v) { return T + (H - T - B) * (1 - v / vmax); }
    var g = "";
    for (var i = 0; i <= 4; i++) { var v = vmax * i / 4; g += '<line x1="' + L + '" x2="' + (W - 10) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="#efece4"/><text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" text-anchor="end" font-size="11" fill="#6b6f68">' + Math.round(v) + "</text>"; }
    g += '<text x="' + L + '" y="' + (H - 6) + '" font-size="11" fill="#6b6f68">' + new Date(t0).toLocaleDateString() + '</text><text x="' + (W - 10) + '" y="' + (H - 6) + '" font-size="11" fill="#6b6f68" text-anchor="end">' + new Date(t1).toLocaleDateString() + "</text>";
    names.forEach(function (n, k) {
      var c = COLORS[k % COLORS.length], pts = series[n].filter(function (p) { return p[1] != null; });
      g += '<polyline fill="none" stroke="' + c + '" stroke-width="2" points="' + pts.map(function (p) { return x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1); }).join(" ") + '"/>';
      g += pts.map(function (p) { return '<circle cx="' + x(p[0]).toFixed(1) + '" cy="' + y(p[1]).toFixed(1) + '" r="4" fill="' + c + '" stroke="#fff" stroke-width="2" data-t="' + esc(n + ": " + Math.round(p[1] * 10) / 10 + " Mbps · " + new Date(p[0]).toLocaleString()) + '"/>'; }).join("");
    });
    box.innerHTML = '<div class="nt-legend mb-1">' + names.map(function (n, k) { return '<span><i style="background:' + COLORS[k % COLORS.length] + '"></i>' + esc(n) + "</span>"; }).join("") + '<span class="ms-auto">Mbps</span></div><svg viewBox="0 0 ' + W + " " + H + '">' + g + "</svg>";
    var tip = document.createElement("div"); tip.className = "nt-tip"; document.body.appendChild(tip);
    box.addEventListener("mousemove", function (e) {
      var c = e.target.closest("circle[data-t]");
      if (!c) { tip.style.display = "none"; return; }
      tip.textContent = c.getAttribute("data-t"); tip.style.display = "block"; tip.style.left = (e.clientX + 12) + "px"; tip.style.top = (e.clientY - 28) + "px";
    });
    box.addEventListener("mouseleave", function () { tip.style.display = "none"; });
  }

  // ---------------------------------------------------------------- settings
  var sf = $("[data-settings]");
  sf && sf.addEventListener("submit", function (e) {
    e.preventDefault();
    post("/network/diag/settings/", fields(sf)).then(function (r) {
      $("[data-saved]", sf).innerHTML = r.ok ? '<span class="text-success">Saved</span>' : '<span class="text-danger">' + esc(r.error) + "</span>";
    });
  });
})();
