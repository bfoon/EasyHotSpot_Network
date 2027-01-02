/* EasyHotSpot previews — used by Files, chat, share links and EasySign.

   PDFs are drawn by the box's own reader (pdf.js), page by page, in the page itself: no browser plug-in and no frame,
   so they show in Firefox, Chrome, Safari and on phones alike, and a "view only" link offers no download button.
   Documents, spreadsheets, presentations, text and archives come from the box's peek (apps/files/peek.py) and are
   drawn here with textContent only. A PDF signed with EasySign gets its seal on top: authentic, the unsigned
   original, or changed after signing. */
(function () {
  "use strict";
  var EHP = window.EHP = {};
  var STATIC = (document.querySelector("meta[name=ehs-static]") || {}).content || "/static/";

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "text") e.textContent = v;
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    });
    (kids || []).forEach(function (c) { if (c !== null && c !== undefined && c !== false) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function icon(name) { return el("i", {"class": "bi " + name}); }
  function bytes(n) {
    if (!n) return "0 B";
    var u = ["B", "KB", "MB", "GB", "TB"], i = Math.min(4, Math.floor(Math.log(n) / Math.log(1024)));
    return (n / Math.pow(1024, i)).toFixed(i ? 1 : 0) + " " + u[i];
  }
  function ext(name) { var m = /\.([^.]+)$/.exec(name || ""); return m ? m[1].toLowerCase() : ""; }
  EHP.el = el;

  var PEEK = "eml vcf ics sqlite sqlite3 db epub gpx kml kmz geojson ttf otf woff woff2 stl obj ipynb ehdesign tbz2 txz cbz txt log json xml yml yaml ini conf cfg py js ts html css sh sql java kt dart c cpp h go rs php rb csv tsv md svg env toml srt vtt docx xlsx pptx odt ods odp rtf zip apk jar epub tar tgz gz".split(" ");
  EHP.canPeek = function (name, kind) { return kind === "code" || kind === "other" || kind === "design" || PEEK.indexOf(ext(name)) >= 0; };

  /* the message shown when there is nothing to show */
  EHP.nothing = function (host, opts) {
    opts = opts || {};
    host.innerHTML = "";
    host.appendChild(el("div", {"class": "ehp-none"}, [
      icon((opts.icon || "bi-file-earmark") + " ehp-none-ic"),
      opts.name ? el("div", {"class": "fw-semibold mt-2 text-break", text: opts.name}) : null,
      el("div", {"class": "ehp-why", text: opts.why || "No preview for this kind of file."}),
      opts.download ? el("a", {"class": "btn btn-light mt-3", href: opts.download}, [icon("bi-download"), " Download"]) : null]));
  };

  /* video and audio the browser cannot play (MKV, AVI, WMV…), photos it cannot show (HEIC, TIFF, RAW…) */
  EHP.guard = function (media, host, opts) {
    media.addEventListener("error", function () {
      var e = ext(opts.name).toUpperCase();
      EHP.nothing(host, {icon: opts.icon, name: opts.name, download: opts.download,
        why: (e ? e + " files" : "This file") + " can't be shown in the browser." + (opts.download ? " Download it to open it on your device." : "")});
    }, true);
  };

  /* ─────────────────────────── PDF ─────────────────────────── */
  var loading = null;
  EHP.pdfjs = function () {
    if (window.pdfjsLib) return Promise.resolve(worker(window.pdfjsLib));
    if (!loading) loading = new Promise(function (ok, bad) {
      var s = el("script", {src: STATIC + "vendor/pdfjs/pdf.min.js"});
      s.onload = function () { ok(worker(window.pdfjsLib)); };
      s.onerror = function () { loading = null; bad(new Error("The PDF reader could not be loaded.")); };
      document.head.appendChild(s);
    });
    return loading;
  };
  function worker(lib) {
    if (!lib.GlobalWorkerOptions.workerSrc) lib.GlobalWorkerOptions.workerSrc = STATIC + "vendor/pdfjs/pdf.worker.min.js";
    return lib;
  }

  /* EHP.pdf(host, url, {dark, open, download, seal, onFile}) → {destroy} */
  EHP.pdf = function (host, url, opts) {
    opts = opts || {};
    host.innerHTML = "";
    var box = el("div", {"class": "ehp-pdf" + (opts.dark ? " dark" : "")});
    var pageNo = el("input", {"class": "ehp-no", type: "text", inputmode: "numeric", value: "1", "aria-label": "Page"});
    var total = el("span", {"class": "ehp-total", text: "/ …"});
    var zoomTxt = el("span", {"class": "ehp-zoom", text: "—"});
    function btn(ic, title, fn) { return el("button", {"class": "ehp-b", type: "button", title: title, "aria-label": title, onclick: fn}, [icon(ic)]); }
    var bar = el("div", {"class": "ehp-bar"}, [
      btn("bi-chevron-up", "Previous page", function () { goTo(cur - 1); }),
      el("span", {"class": "ehp-pg"}, [pageNo, total]),
      btn("bi-chevron-down", "Next page", function () { goTo(cur + 1); }),
      el("span", {"class": "ehp-sep"}),
      btn("bi-dash-lg", "Smaller", function () { zoom(scale / 1.25); }),
      zoomTxt,
      btn("bi-plus-lg", "Larger", function () { zoom(scale * 1.25); }),
      btn("bi-arrows-expand-vertical", "Fit the width", function () { mode = "width"; fit(); }),
      el("span", {"class": "ehp-wide"}, [btn("bi-file-earmark", "Whole page", function () { mode = "page"; fit(); })]),
      el("span", {"class": "flex-fill"}),
      opts.open ? el("a", {"class": "ehp-b", href: opts.open, target: "_blank", rel: "noopener", title: "Open in a new tab (to print)"}, [icon("bi-box-arrow-up-right")]) : null,
      opts.download ? el("a", {"class": "ehp-b", href: opts.download, title: "Download"}, [icon("bi-download")]) : null]);
    var sealBox = el("div", {"class": "ehp-seal-slot"});
    var scroll = el("div", {"class": "ehp-scroll", tabindex: "0"});
    var pagesBox = el("div", {"class": "ehp-pages"});
    var status = el("div", {"class": "ehp-status"}, [el("span", {"class": "spinner-border spinner-border-sm"}), " Opening the PDF…"]);
    scroll.appendChild(pagesBox);
    scroll.appendChild(status);
    box.appendChild(bar); box.appendChild(sealBox); box.appendChild(scroll);
    host.appendChild(box);

    var task = null, doc = null, sizes = [], nodes = [], drawn = {}, scale = 1, mode = "width", cur = 1, dead = false, io = null;
    if (opts.seal) Promise.resolve(opts.seal).then(function (s) { if (s && !dead) EHP.seal(sealBox, s, opts); }).catch(function () {});

    function fail(msg) {
      status.innerHTML = "";
      status.appendChild(el("div", {"class": "ehp-none"}, [icon("bi-file-earmark-pdf ehp-none-ic"), el("div", {"class": "ehp-why", text: msg}),
        opts.download ? el("a", {"class": "btn btn-light mt-3", href: opts.download}, [icon("bi-download"), " Download the PDF"]) : null]));
    }
    function askPassword(update, reason) {
      status.innerHTML = "";
      var inp = el("input", {"class": "form-control", type: "password", placeholder: "Password", autocomplete: "off"});
      var form = el("form", {"class": "ehp-pass", onsubmit: function (e) { e.preventDefault(); status.innerHTML = ""; status.appendChild(el("span", {"class": "spinner-border spinner-border-sm"})); update(inp.value); }}, [
        icon("bi-lock ehp-none-ic"), el("div", {"class": "fw-semibold mt-2", text: reason === 2 ? "That password is not right." : "This PDF is locked with a password."}),
        el("div", {"class": "d-flex gap-2 mt-2"}, [inp, el("button", {"class": "btn btn-success", type: "submit", text: "Open"})])]);
      status.appendChild(form);
      inp.focus();
    }

    EHP.pdfjs().then(function (lib) {
      if (dead) return;
      // isEvalSupported: false — a PDF must never run code in the box's pages (pdf.js fonts, CVE-2024-4367)
      task = lib.getDocument({url: url, withCredentials: true, isEvalSupported: false, disableAutoFetch: true});
      task.onPassword = askPassword;
      return task.promise.then(function (d) {
        if (dead) { d.destroy(); return; }
        doc = d;
        total.textContent = "/ " + d.numPages;
        var all = [];
        for (var i = 1; i <= d.numPages; i++) all.push(d.getPage(i).then(function (p) { var v = p.getViewport({scale: 1}); return [v.width, v.height]; }));
        return Promise.all(all).then(function (s) {
          if (dead) return;
          sizes = s;
          status.remove();
          nodes = sizes.map(function (sz, i) {
            var n = el("div", {"class": "ehp-page", "data-n": i + 1}, [el("span", {"class": "ehp-pn", text: String(i + 1)})]);
            pagesBox.appendChild(n);
            return n;
          });
          watch();
          fit();
        });
      });
    }).catch(function (e) {
      if (dead) return;
      fail(e && e.name === "PasswordException" ? "This PDF is locked with a password." :
           "This PDF could not be shown" + (e && e.message ? " (" + e.message + ")" : "") + ".");
    });

    function avail() { return Math.max(200, scroll.clientWidth - 32); }
    function fit() {
      if (!sizes.length) return;
      var w = sizes[0][0], h = sizes[0][1];
      var s = mode === "page" ? Math.min(avail() / w, (scroll.clientHeight - 32) / h) : avail() / w;
      if (mode === "width") s = Math.min(avail(), 980) / w;            // a readable width on a wide screen
      zoom(s, true);
    }
    function zoom(s, keepMode) {
      if (!sizes.length) return;
      if (!keepMode) mode = "free";
      var at = nodes[cur - 1] ? (scroll.scrollTop - nodes[cur - 1].offsetTop) / Math.max(1, nodes[cur - 1].offsetHeight) : 0;
      scale = Math.max(0.25, Math.min(5, s));
      zoomTxt.textContent = Math.round(scale * 100) + "%";
      nodes.forEach(function (n, i) {
        n.style.width = Math.floor(sizes[i][0] * scale) + "px";
        n.style.height = Math.floor(sizes[i][1] * scale) + "px";
      });
      drawn = {};
      nodes.forEach(function (n) { var c = n.querySelector("canvas"); if (c) c.dataset.stale = "1"; });
      if (nodes[cur - 1]) scroll.scrollTop = nodes[cur - 1].offsetTop + at * nodes[cur - 1].offsetHeight;
      visible().forEach(draw);
    }
    function visible() {
      var top = scroll.scrollTop, bottom = top + scroll.clientHeight, out = [];
      nodes.forEach(function (n, i) { if (n.offsetTop + n.offsetHeight > top - 600 && n.offsetTop < bottom + 600) out.push(i); });
      return out;
    }
    function draw(i) {
      if (drawn[i] || !doc) return;
      drawn[i] = scale;
      var want = scale;
      doc.getPage(i + 1).then(function (p) {
        if (dead || drawn[i] !== want) return;
        var dpr = Math.min(window.devicePixelRatio || 1, 2), s = want * dpr;
        var v1 = p.getViewport({scale: 1});
        if (v1.width * v1.height * s * s > 16e6) s = Math.sqrt(16e6 / (v1.width * v1.height));   // phones: canvas memory
        var vp = p.getViewport({scale: s});
        var c = el("canvas", {"class": "ehp-canvas"});
        c.width = Math.floor(vp.width); c.height = Math.floor(vp.height);
        return p.render({canvasContext: c.getContext("2d"), viewport: vp}).promise.then(function () {
          if (dead || drawn[i] !== want) return;
          var old = nodes[i].querySelector("canvas");
          if (old) old.remove();
          nodes[i].insertBefore(c, nodes[i].firstChild);
        });
      }).catch(function () { drawn[i] = 0; });
    }
    function watch() {
      var tick = false;
      scroll.addEventListener("scroll", function () {
        if (tick) return;
        tick = true;
        requestAnimationFrame(function () {
          tick = false;
          var mid = scroll.scrollTop + scroll.clientHeight / 3, n = 1;
          for (var i = 0; i < nodes.length; i++) { if (nodes[i].offsetTop <= mid) n = i + 1; else break; }
          if (n !== cur) { cur = n; if (document.activeElement !== pageNo) pageNo.value = String(n); }
          visible().forEach(draw);
        });
      }, {passive: true});
      scroll.addEventListener("wheel", function (e) {       // pinch on a trackpad, ctrl + wheel
        if (!e.ctrlKey) return;
        e.preventDefault();
        zoom(scale * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
      }, {passive: false});
      pageNo.addEventListener("change", function () { goTo(parseInt(pageNo.value, 10) || 1); });
      if (window.ResizeObserver) { io = new ResizeObserver(function () { if (mode !== "free") fit(); }); io.observe(scroll); }
    }
    function goTo(n) {
      if (!nodes.length) return;
      n = Math.max(1, Math.min(nodes.length, n));
      cur = n; pageNo.value = String(n);
      scroll.scrollTop = nodes[n - 1].offsetTop - 12;
    }
    return {
      destroy: function () { dead = true; if (io) io.disconnect(); if (doc) doc.destroy(); else if (task) task.destroy(); },
      goTo: goTo
    };
  };

  /* ─────────────────────────── EasySign's seal over a PDF ─────────────────────────── */
  function day(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"});
  }
  EHP.seal = function (slot, s, opts) {
    opts = opts || {};
    slot.innerHTML = "";
    var names = (s.signers || []).map(function (x) { return x.name; }).join(", ");
    var cfg = {
      authentic: ["ok", "bi-patch-check-fill", "Signed with EasySign — not changed since",
        (names ? "Signed by " + names : "") + (s.completed ? " · " + day(s.completed) : "") + (s.block ? " · ledger block #" + s.block : "") +
        (s.witnesses ? " · witnessed by " + s.witnesses + " server" + (s.witnesses > 1 ? "s" : "") : "")],
      original: ["warn", "bi-file-earmark", "The unsigned original of " + s.ref,
        "“" + (s.title || "") + "” " + ({completed: "was signed — this copy is not the signed one.", sent: "is out for signing.", declined: "was declined.", voided: "was withdrawn."}[s.status] || "")],
      added: ["warn", "bi-exclamation-triangle-fill", "Signed with EasySign — but added to afterwards",
        "The signed document " + s.ref + " is inside this file, unchanged; what was added after signing is not covered by the signatures."],
      altered: ["bad", "bi-x-octagon-fill", "Changed after signing — do not rely on it",
        "This PDF says it is " + s.ref + ", but it is not the file that was signed. Ask for the signed copy."],
      foreign: ["info", "bi-shield-check", "This PDF carries a digital signature",
        "It was not signed on this box. If it was signed with EasySign elsewhere, check it on TapTap."]
    }[s.verdict];
    if (!cfg) return;
    var acts = [];
    if (s.proof) acts.push(el("a", {"class": "ehp-sa", href: s.proof, target: "_blank", rel: "noopener"}, [icon("bi-patch-check"), " Proof"]));
    if (s.taptap) acts.push(el("a", {"class": "ehp-sa", href: s.taptap, target: "_blank", rel: "noopener"}, [icon("bi-cloud-check"), " Check on TapTap"]));
    if (s.signed_file && opts.onFile) acts.push(el("button", {"class": "ehp-sa", type: "button", onclick: function () { opts.onFile(s.signed_file); }}, [icon("bi-pen"), " Open the signed copy"]));
    if (s.manage) acts.push(el("a", {"class": "ehp-sa", href: s.manage}, [icon("bi-gear"), " In EasySign"]));
    slot.appendChild(el("div", {"class": "ehp-seal " + cfg[0], role: "status"}, [
      el("div", {"class": "ehp-seal-ic"}, [icon(cfg[1])]),
      el("div", {"class": "ehp-seal-t"}, [el("b", {text: cfg[2]}), el("div", {"class": "ehp-seal-d", text: cfg[3]})]),
      el("div", {"class": "ehp-seal-a"}, acts)]));
  };

  /* ─────────────────────────── documents, spreadsheets, slides, text, archives ─────────────────────────── */
  EHP.peek = function (host, url, opts) {
    opts = opts || {};
    host.innerHTML = "";
    host.appendChild(el("div", {"class": "ehp-status"}, [el("span", {"class": "spinner-border spinner-border-sm"}), " Opening…"]));
    return fetch(url, {credentials: "same-origin"}).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { if (!r.ok) throw new Error(d.error || "The box answered " + r.status); return d; });
    }).then(function (d) { EHP.show(host, d, opts); }).catch(function (e) {
      EHP.nothing(host, {name: opts.name, download: opts.download, icon: opts.icon, why: e.message});
    });
  };

  /* a presentation as it looks: drawn by EasyOffice's own slides code, or by Hanns' (slides-native.js), fetched when needed */
  var tools = null;
  function script(src) { return new Promise(function (ok, no) { var s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = no; document.head.appendChild(s); }); }
  function drawn(wrap, d, plain) {
    if (!tools) {
      d.tools.filter(function (t) { return /\.css(\?|$)/.test(t); }).forEach(function (t) { document.head.appendChild(el("link", {rel: "stylesheet", href: t})); });
      tools = d.tools.filter(function (t) { return /\.js(\?|$)/.test(t); }).reduce(function (p, t) { return p.then(function () { return script(t); }); }, Promise.resolve());
    }
    var list = el("div", {"class": "ehp-slides"}, d.deck.slides.map(function (_s, i) { return el("div", {"class": "ehp-s", role: "img", "aria-label": "Slide " + (i + 1) + ": " + ((d.slides[i] || {}).title || "")}); }));
    wrap.appendChild(list);
    tools.then(function () {
      var rows = [].slice.call(list.querySelectorAll(".ehp-s")), t = 0;
      var paint = function () {
        if (!list.isConnected) { window.removeEventListener("resize", again); return; }
        var exact = OXH.on(d.deck), w = list.clientWidth;
        rows.forEach(function (r, i) { if (exact) r.style.height = w * 9 / 16 + "px"; else OXS.render(r, d.deck.slides[i], d.deck, {width: w}); });
        if (exact) OXH.sheet(list, rows, d.deck);
      };
      var again = function () { clearTimeout(t); t = setTimeout(paint, 150); };
      OXH.fallback = function () { list.querySelectorAll(".xp-sheet").forEach(function (f) { f.remove(); }); paint(); };
      OXS.fonts(d.deck); setTimeout(paint); window.addEventListener("resize", again);
    }).catch(plain);
  }

  EHP.show = function (host, d, opts) {
    opts = opts || {};
    host.innerHTML = "";
    var wrap = el("div", {"class": "ehp-doc" + (opts.dark ? " dark" : "")});
    var cut = function (what) { return el("div", {"class": "ehp-cut"}, [icon("bi-scissors"), " " + what + (opts.download ? " Download the file to see all of it." : "")]); };
    if (d.type === "text") {
      var pre = el("pre", {"class": "ehp-code"});
      var lines = d.text.split("\n");
      var gutter = el("div", {"class": "ehp-gutter", "aria-hidden": "true", text: lines.map(function (_l, i) { return i + 1; }).join("\n")});
      pre.appendChild(el("code", {text: d.text}));
      wrap.appendChild(el("div", {"class": "ehp-codebox"}, [gutter, pre]));
      if (d.cut) wrap.appendChild(cut("Showing the beginning."));
    } else if (d.type === "markdown") {
      wrap.appendChild(markdown(d.text));
      if (d.cut) wrap.appendChild(cut("Showing the beginning."));
    } else if (d.type === "doc") {
      var paper = el("article", {"class": "ehp-paper"}), list = null;
      d.blocks.forEach(function (b) {
        if (b.t === "li") {
          if (!list) { list = el("ul"); paper.appendChild(list); }
          list.appendChild(el("li", {text: b.text}));
          return;
        }
        list = null;
        if (b.t === "table") paper.appendChild(table(b.rows, false));
        else if (/^h[1-3]$/.test(b.t)) paper.appendChild(el(b.t, {text: b.text}));
        else paper.appendChild(b.text.trim() ? el("p", {text: b.text}) : el("p", {"class": "ehp-gap"}));
      });
      if (!d.blocks.length) paper.appendChild(el("p", {"class": "text-muted", text: "This document has no text."}));
      wrap.appendChild(paper);
      if (d.cut) wrap.appendChild(cut("Showing the first part."));
    } else if (d.type === "table") {
      var sheets = d.sheets || [], tabs = el("div", {"class": "ehp-tabs"}), body = el("div", {"class": "ehp-sheet"});
      var pick = function (i) {
        body.innerHTML = "";
        var s = sheets[i];
        body.appendChild(s.rows.length ? table(s.rows, true) : el("div", {"class": "ehp-why p-4", text: "This sheet is empty."}));
        if (s.cut) body.appendChild(cut("Showing the first " + s.rows.length + " rows."));
        tabs.querySelectorAll("button").forEach(function (b, j) { b.classList.toggle("on", j === i); });
      };
      sheets.forEach(function (s, i) { tabs.appendChild(el("button", {type: "button", text: s.name || "Sheet " + (i + 1), onclick: function () { pick(i); }})); });
      wrap.appendChild(body);
      if (sheets.length > 1) wrap.appendChild(tabs);
      if (sheets.length) pick(0); else body.appendChild(el("div", {"class": "ehp-why p-4", text: "No sheets."}));
    } else if (d.type === "slides" && d.deck && d.tools && !opts.words) {
      drawn(wrap, d, function () { EHP.show(host, d, Object.assign({}, opts, {words: true})); });
    } else if (d.type === "slides") {
      var deck = el("div", {"class": "ehp-deck"});
      d.slides.forEach(function (s, i) {
        deck.appendChild(el("section", {"class": "ehp-slide"}, [el("span", {"class": "ehp-slide-n", text: String(i + 1)}),
          el("h3", {text: s.title || "Slide " + (i + 1)}),
          s.lines.length ? el("ul", {}, s.lines.map(function (l) { return el("li", {text: l}); })) : null]));
      });
      wrap.appendChild(deck);
      if (d.cut) wrap.appendChild(cut("Showing the first slides."));
    } else if (d.type === "list") {
      var files = d.entries.filter(function (e) { return !e[2]; }).length;
      var ul = el("div", {"class": "ehp-zip"}, [el("div", {"class": "ehp-zip-h"}, [icon("bi-file-zip"),
        " " + d.total + " item" + (d.total === 1 ? "" : "s") + " · " + bytes(d.bytes) + " unpacked"])]);
      var seen = {}, row = function (path, isDir, sz) {        /* a tree: the folders a zip only implies are shown too */
        var parts = path.replace(/\/$/, "").split("/"), depth = parts.length - 1;
        ul.appendChild(el("div", {"class": "ehp-zip-r", style: "padding-left:" + (0.7 + Math.min(depth, 8) * 1.1) + "rem"}, [
          icon(isDir ? "bi-folder-fill k-folder" : "bi-file-earmark"), el("span", {"class": "flex-fill text-truncate", text: parts[depth]}),
          isDir ? null : el("span", {"class": "ehp-zip-s", text: bytes(sz)})]));
      };
      d.entries.slice().sort(function (a, b) { return a[0] < b[0] ? -1 : 1; }).forEach(function (e) {
        var parts = e[0].replace(/\/$/, "").split("/");
        for (var k = 1; k < parts.length; k++) {
          var dir = parts.slice(0, k).join("/");
          if (!seen[dir]) { seen[dir] = true; row(dir, true, 0); }
        }
        if (e[2]) { if (!seen[e[0].replace(/\/$/, "")]) { seen[e[0].replace(/\/$/, "")] = true; row(e[0], true, 0); } }
        else row(e[0], false, e[1]);
      });
      wrap.appendChild(ul);
      if (d.cut) wrap.appendChild(cut("Showing the first " + d.entries.length + " of " + d.total + "."));
      if (!files && !d.entries.length) wrap.appendChild(el("div", {"class": "ehp-why p-3", text: "The archive is empty."}));
    } else if (MORE[d.type]) {
      host.appendChild(wrap);
      return MORE[d.type](wrap, d, opts, host);
    } else {
      return EHP.nothing(host, {name: opts.name, download: opts.download, icon: opts.icon, why: d.why});
    }
    host.appendChild(wrap);
  };

  /* emails, maps, fonts, 3D models, designs, and the first bytes of anything else (apps/files/viewers.py) */
  function body(opts) { return opts.raw ? Promise.resolve(opts.raw) : fetch(opts.src, {credentials: "same-origin"}).then(function (r) { if (!r.ok) throw new Error("The box answered " + r.status); return r.arrayBuffer(); }); }
  var MORE = {
    email: function (wrap, d) {
      var p = el("article", {"class": "ehp-paper"}, [el("div", {"class": "ehp-mail"}, d.head.map(function (h) { return el("div", {}, [el("b", {text: h[0]}), el("span", {text: h[1]})]); }))]);
      if (d.files.length) p.appendChild(el("div", {"class": "ehp-mailf"}, d.files.map(function (f) { return el("span", {}, [icon("bi-paperclip"), " " + f[0] + " · " + bytes(f[1])]); })));
      p.appendChild(el("div", {"class": "ehp-mailb", text: d.text || "(no text)"})); wrap.appendChild(p);
    },
    hex: function (wrap, d, opts) {
      wrap.appendChild(el("div", {"class": "ehp-hexh"}, [icon("bi-file-earmark-binary"), el("span", {text: (d.what ? "This seems to be " + d.what + ". " : "The box does not know this kind of file. ") + "These are its first bytes; the file is " + bytes(d.size) + "."}), opts.download ? el("a", {"class": "btn btn-sm btn-light", href: opts.download, text: "Download"}) : null]));
      wrap.appendChild(el("pre", {"class": "ehp-hex", text: d.rows.map(function (r) { return r[0] + "  " + (r[1] + new Array(48).join(" ")).slice(0, 48) + " " + r[2]; }).join("\n")}));
    },
    font: function (wrap, d, opts, host) {
      body(opts).then(function (b) { return new FontFace("ehp-seen", b).load(); }).then(function (f) {
        document.fonts.add(f);
        var line = el("div", {"class": "ehp-fontbig", contenteditable: "true", spellcheck: "false", text: "The quick brown fox jumps over the lazy dog"});
        wrap.appendChild(el("article", {"class": "ehp-paper ehp-font"}, [el("small", {text: "Click the words to type your own."}), line].concat([48, 32, 24, 18, 14].map(function (s) { return el("p", {style: "font-size:" + s + "px", text: "ABCDEFGHIJKLM abcdefghijklm 0123456789 ŋ ñ ë é & ? !"}); }))));
      }).catch(function () { EHP.nothing(host, {name: opts.name, download: opts.download, icon: opts.icon, why: "This font could not be opened."}); });
    },
    design: function (wrap, d, opts) {
      var box = el("div", {"class": "ehp-design"}); wrap.appendChild(box);
      if (!document.querySelector("link[data-stu]")) document.head.appendChild(el("link", {rel: "stylesheet", href: d.tools[0], "data-stu": "1"}));
      (window.STU ? Promise.resolve() : d.tools.slice(1).reduce(function (p, t) { return p.then(function () { return script(t); }); }, Promise.resolve())).then(function () {
        var src = opts.src || "", id = (src.match(/[0-9a-f]{8}-[0-9a-f-]{27}/) || [""])[0], base = /^\/f\//.test(src) ? src.replace(/content.*$/, "clip/") : "/files/office/studio/clip/" + id + "/", end = /^\/f\//.test(src) ? "" : "/";
        return window.STU.show(box, d.design, {clip: function (f) { return base + f + end; }}); }).catch(function () { box.textContent = "The design could not be drawn."; });
    },
    map: function (wrap, d) {
      var box = el("div", {"class": "ehp-map"}); wrap.appendChild(box);
      var css = "/static/vendor/leaflet/";
      if (!window.L) document.head.appendChild(el("link", {rel: "stylesheet", href: css + "leaflet.css"}));
      (window.L ? Promise.resolve() : script(css + "leaflet.js")).then(function () {
        var m = L.map(box, {attributionControl: false}), all = [];
        L.tileLayer("/maps/tiles/streets/{z}/{x}/{y}.png", {maxZoom: 19}).addTo(m);
        d.lines.forEach(function (l) { all.push(L.polyline(l, {color: "#be185d", weight: 4}).addTo(m)); });
        d.places.forEach(function (p) { var c = L.circleMarker([p[0], p[1]], {radius: 7, color: "#fff", weight: 2, fillColor: "#0b7a4b", fillOpacity: 1}).addTo(m); if (p[2]) c.bindTooltip(document.createTextNode(p[2]).textContent.replace(/[<&]/g, function (x) { return x === "<" ? "&lt;" : "&amp;"; })); all.push(c); });
        m.fitBounds(L.featureGroup(all).getBounds().pad(0.15), {maxZoom: 16});
      });
    },
    model: function (wrap, d, opts, host) {
      body(opts).then(function (b) {
        var t = d.format === "stl" ? stl(b) : obj(new TextDecoder().decode(b));
        if (!t.length) throw new Error("empty");
        turn(wrap, t);
      }).catch(function () { EHP.nothing(host, {name: opts.name, download: opts.download, icon: "bi-box", why: "This model could not be read."}); });
    }
  };
  /* triangles as one long list of x, y, z */
  function stl(b) {
    var v = new DataView(b), n = b.byteLength > 84 ? v.getUint32(80, true) : 0, out = [];
    if (84 + n * 50 === b.byteLength) { for (var i = 0; i < Math.min(n, 400000); i++) for (var k = 0; k < 9; k++) out.push(v.getFloat32(96 + i * 50 + k * 4, true)); return new Float32Array(out); }
    new TextDecoder().decode(b).replace(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/g, function (_m, x, y, z) { if (out.length < 3600000) out.push(+x, +y, +z); return ""; }); return new Float32Array(out);
  }
  function obj(t) {
    var p = [], out = [];
    t.split("\n").forEach(function (l) {
      var a = l.trim().split(/\s+/);
      if (a[0] === "v") p.push([+a[1], +a[2], +a[3]]);
      else if (a[0] === "f") { var q = a.slice(1).map(function (s) { var i = parseInt(s, 10); return p[i < 0 ? p.length + i : i - 1]; }).filter(Boolean); for (var i = 1; i < q.length - 1 && out.length < 3600000; i++) out.push.apply(out, q[0].concat(q[i], q[i + 1])); }
    }); return new Float32Array(out);
  }
  function turn(wrap, t) {
    var c = el("canvas", {"class": "ehp-3d"}), lo = [1e30, 1e30, 1e30], hi = [-1e30, -1e30, -1e30], n = t.length / 3, i, k; wrap.appendChild(c);
    for (i = 0; i < t.length; i++) { k = i % 3; if (t[i] < lo[k]) lo[k] = t[i]; if (t[i] > hi[k]) hi[k] = t[i]; }
    wrap.appendChild(el("div", {"class": "ehp-3dh", text: (n / 3).toLocaleString() + " faces · " + [0, 1, 2].map(function (j) { return (hi[j] - lo[j]).toFixed(1); }).join(" × ") + " · drag to turn, scroll to come closer"}));
    var g = c.getContext("webgl"); if (!g) { wrap.appendChild(el("p", {text: "This browser cannot show 3D."})); return; }
    var size = Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) || 1, pos = new Float32Array(t.length), nor = new Float32Array(t.length);
    for (i = 0; i < t.length; i++) pos[i] = (t[i] - (lo[i % 3] + hi[i % 3]) / 2) / size;
    for (i = 0; i < t.length; i += 9) { var ax = pos[i + 3] - pos[i], ay = pos[i + 4] - pos[i + 1], az = pos[i + 5] - pos[i + 2], bx = pos[i + 6] - pos[i], by = pos[i + 7] - pos[i + 1], bz = pos[i + 8] - pos[i + 2], x = ay * bz - az * by, y = az * bx - ax * bz, z = ax * by - ay * bx, m = Math.hypot(x, y, z) || 1; for (k = 0; k < 9; k += 3) { nor[i + k] = x / m; nor[i + k + 1] = y / m; nor[i + k + 2] = z / m; } }
    var sh = function (type, src) { var s = g.createShader(type); g.shaderSource(s, src); g.compileShader(s); return s; }, pr = g.createProgram();
    g.attachShader(pr, sh(g.VERTEX_SHADER, "attribute vec3 p,n;uniform vec2 r;uniform float z,a;varying float l;void main(){float cy=cos(r.x),sy=sin(r.x),cx=cos(r.y),sx=sin(r.y);mat3 Y=mat3(cy,sy,0.,-sy,cy,0.,0.,0.,1.);mat3 X=mat3(1.,0.,0.,0.,cx,sx,0.,-sx,cx);vec3 q=X*Y*p,m=X*Y*n;l=.35+.65*abs(dot(normalize(m),normalize(vec3(.3,.5,.8))));gl_Position=vec4(q.x*z/a,q.y*z,-q.z*.3,1.);}"));
    g.attachShader(pr, sh(g.FRAGMENT_SHADER, "precision mediump float;varying float l;void main(){gl_FragColor=vec4(vec3(.35,.78,.6)*l,1.);}")); g.linkProgram(pr); g.useProgram(pr);
    [["p", pos], ["n", nor]].forEach(function (a) { var b = g.createBuffer(), at = g.getAttribLocation(pr, a[0]); g.bindBuffer(g.ARRAY_BUFFER, b); g.bufferData(g.ARRAY_BUFFER, a[1], g.STATIC_DRAW); g.enableVertexAttribArray(at); g.vertexAttribPointer(at, 3, g.FLOAT, false, 0, 0); });
    g.enable(g.DEPTH_TEST); var r = [0.6, -1.1], zoom = 1.25, drag = null, un = function (n_) { return g.getUniformLocation(pr, n_); };
    var draw = function () { c.width = c.clientWidth * (window.devicePixelRatio || 1); c.height = c.clientHeight * (window.devicePixelRatio || 1); g.viewport(0, 0, c.width, c.height); g.clearColor(0, 0, 0, 0); g.clear(g.COLOR_BUFFER_BIT | g.DEPTH_BUFFER_BIT); g.uniform2f(un("r"), r[0], r[1]); g.uniform1f(un("z"), zoom); g.uniform1f(un("a"), c.width / Math.max(1, c.height)); g.drawArrays(g.TRIANGLES, 0, n); };
    c.onpointerdown = function (e) { drag = [e.clientX, e.clientY]; c.setPointerCapture(e.pointerId); }; c.onpointermove = function (e) { if (!drag) return; r[0] += (e.clientX - drag[0]) / 130; r[1] += (e.clientY - drag[1]) / 130; drag = [e.clientX, e.clientY]; draw(); }; c.onpointerup = function () { drag = null; };
    c.addEventListener("wheel", function (e) { e.preventDefault(); zoom = Math.max(0.2, Math.min(12, zoom * (e.deltaY < 0 ? 1.1 : 0.9))); draw(); }, {passive: false}); setTimeout(draw, 30);
  }

  function table(rows, numbered) {
    var t = el("table", {"class": "ehp-table" + (numbered ? " sheet" : "")});
    if (numbered && rows.length) {
      var w = rows[0].length, head = el("tr", {}, [el("th", {"class": "corner"})]);
      for (var c = 0; c < w; c++) head.appendChild(el("th", {text: colName(c)}));
      t.appendChild(el("thead", {}, [head]));
    }
    var tb = el("tbody");
    rows.forEach(function (r, i) {
      var tr = el("tr", {}, numbered ? [el("th", {text: String(i + 1)})] : []);
      r.forEach(function (v) { tr.appendChild(el("td", {text: v, "class": /^-?[\d\s.,%]+$/.test(v) && v.trim() ? "num" : null})); });
      tb.appendChild(tr);
    });
    t.appendChild(tb);
    return el("div", {"class": "ehp-tablebox"}, [t]);
  }
  function colName(i) { var s = ""; i += 1; while (i > 0) { var m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; }

  /* a small, safe markdown: headings, lists, quotes, code, bold, italic, inline code, http(s) links */
  function inline(text) {
    var out = document.createDocumentFragment(), re = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g, last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.appendChild(document.createTextNode(text.slice(last, m.index)));
      var t = m[0];
      if (t.slice(0, 2) === "**") out.appendChild(el("strong", {text: t.slice(2, -2)}));
      else if (t[0] === "`") out.appendChild(el("code", {text: t.slice(1, -1)}));
      else if (t[0] === "[") {
        var mm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(t);
        out.appendChild(/^(https?:|mailto:)/i.test(mm[2]) ? el("a", {href: mm[2], target: "_blank", rel: "noopener nofollow", text: mm[1]}) : document.createTextNode(mm[1]));
      } else out.appendChild(el("em", {text: t.slice(1, -1)}));
      last = m.index + t.length;
    }
    if (last < text.length) out.appendChild(document.createTextNode(text.slice(last)));
    return out;
  }
  function markdown(src) {
    var paper = el("article", {"class": "ehp-paper md"}), lines = src.replace(/\r/g, "").split("\n"), i = 0, list = null, para = [];
    function flush() { if (para.length) { var p = el("p"); p.appendChild(inline(para.join(" "))); paper.appendChild(p); para = []; } }
    while (i < lines.length) {
      var l = lines[i], m;
      if (/^```/.test(l)) {
        flush(); list = null;
        var code = []; i++;
        while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
        paper.appendChild(el("pre", {"class": "ehp-mdcode"}, [el("code", {text: code.join("\n")})]));
      } else if ((m = /^(#{1,6})\s+(.*)$/.exec(l))) {
        flush(); list = null;
        var h = el("h" + Math.min(4, m[1].length)); h.appendChild(inline(m[2])); paper.appendChild(h);
      } else if ((m = /^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(l))) {
        flush();
        var ordered = /\d/.test(m[1]);
        if (!list || list.ordered !== ordered) { list = el(ordered ? "ol" : "ul"); list.ordered = ordered; paper.appendChild(list); }
        var li = el("li"); li.appendChild(inline(m[2].replace(/^\[( |x)\]\s*/i, function (x) { return /x/i.test(x) ? "☑ " : "☐ "; }))); list.appendChild(li);
      } else if ((m = /^>\s?(.*)$/.exec(l))) {
        flush(); list = null;
        var q = el("blockquote"); q.appendChild(inline(m[1])); paper.appendChild(q);
      } else if (/^\s*(---|\*\*\*|___)\s*$/.test(l)) {
        flush(); list = null; paper.appendChild(el("hr"));
      } else if (!l.trim()) {
        flush(); list = null;
      } else {
        list = null; para.push(l.trim());
      }
      i++;
    }
    flush();
    return paper;
  }
})();
