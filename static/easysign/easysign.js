/* EasySign in the browser: the PDF (pdf.js), placing fields, signing, checking a copy. */
(function () {
  "use strict";
  var ES = window.ES = {};
  var COLORS = ["#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2", "#dc2626", "#4d7c0f"];
  var KINDS = {
    signature: {label: "Signature", icon: "bi-pen", w: 170, h: 48},
    initials: {label: "Initials", icon: "bi-type", w: 62, h: 36},
    date: {label: "Date signed", icon: "bi-calendar-event", w: 96, h: 20},
    name: {label: "Full name", icon: "bi-person", w: 150, h: 20},
    text: {label: "Text", icon: "bi-input-cursor-text", w: 160, h: 20},
    check: {label: "Tick box", icon: "bi-check2-square", w: 15, h: 15}
  };

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "text") e.textContent = v;
      else if (k === "html") e.innerHTML = v;
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), v);
      else if (k === "style" && typeof v === "object") Object.keys(v).forEach(function (sk) {
        if (sk.slice(0, 2) === "--") e.style.setProperty(sk, v[sk]); else e.style[sk] = v[sk];
      });
      else e.setAttribute(k, v === true ? "" : v);
    });
    (kids || []).forEach(function (c) { if (c !== null && c !== undefined) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function csrf() {
    var i = document.querySelector("[name=csrfmiddlewaretoken]");
    if (i && i.value) return i.value;
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  function post(url, body) {
    return fetch(url, {method: "POST", credentials: "same-origin", body: JSON.stringify(body),
                       headers: {"Content-Type": "application/json", "X-CSRFToken": csrf()}})
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok || d.ok === false) throw new Error(d.error || ("The box answered " + r.status));
          return d;
        });
      });
  }
  function toast(msg, bad) {
    var t = el("div", {style: {position: "fixed", left: "50%", bottom: "84px", transform: "translateX(-50%)", zIndex: 80,
      background: bad ? "#b91c1c" : "#0f172a", color: "#fff", padding: ".55rem 1rem", borderRadius: "10px",
      boxShadow: "0 8px 24px rgba(0,0,0,.2)", fontSize: ".9rem", maxWidth: "92vw"}, text: msg});
    document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, bad ? 5200 : 2600);
  }
  ES.toast = toast;
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  /* ─────────── the PDF: one canvas per page, drawn when it comes near the screen ─────────── */
  ES.viewer = function (host, url, pages) {
    var doc = el("div", {"class": "es-doc"});
    host.appendChild(doc);
    var els = pages.map(function (p, i) {
      var d = el("div", {"class": "es-page", "data-page": i + 1, style: {aspectRatio: p[0] + " / " + p[1], maxWidth: Math.round(p[0] * 1.55) + "px"}},
        [el("span", {"class": "pno", text: String(i + 1)})]);
      doc.appendChild(d);
      return d;
    });
    var pdf = null, drawn = {};
    function draw(i) {
      if (drawn[i] || !pdf) return;
      drawn[i] = true;
      pdf.getPage(i + 1).then(function (pg) {
        var box = els[i], w = box.clientWidth || 800, one = pg.getViewport({scale: 1});
        var vp = pg.getViewport({scale: w / one.width * Math.min(window.devicePixelRatio || 1, 2)});
        var c = el("canvas");
        c.width = Math.floor(vp.width); c.height = Math.floor(vp.height);
        box.insertBefore(c, box.firstChild);
        pg.render({canvasContext: c.getContext("2d"), viewport: vp});
      });
    }
    /* isEvalSupported: false — an uploaded PDF must never run code in the box's pages (pdf.js fonts, CVE-2024-4367) */
    var ready = window.pdfjsLib.getDocument({url: url, withCredentials: true, isEvalSupported: false}).promise.then(function (d) {
      pdf = d;
      if ("IntersectionObserver" in window) {
        var io = new IntersectionObserver(function (es) {
          es.forEach(function (e) { if (e.isIntersecting) { draw(+e.target.dataset.page - 1); io.unobserve(e.target); } });
        }, {rootMargin: "800px 0px"});
        els.forEach(function (e) { io.observe(e); });
      } else {
        els.forEach(function (_e, i) { draw(i); });
      }
      return d;
    }).catch(function (e) { toast("The document could not be shown: " + e.message, true); });
    return {pages: els, ready: ready, root: doc};
  };

  function place(node, f) {
    node.style.left = (f.x * 100) + "%"; node.style.top = (f.y * 100) + "%";
    node.style.width = (f.w * 100) + "%"; node.style.height = (f.h * 100) + "%";
  }

  /* ─────────── the sender: people, fields, send ─────────── */
  ES.editor = function (root, data) {
    var side = root.querySelector("[data-side]"), stage = root.querySelector("[data-stage]");
    var people = data.signers.map(function (s) { return Object.assign({}, s, {key: s.id}); });
    var fields = data.fields.map(function (f) { return Object.assign({}, f); });
    var active = people.length ? people[0].key : null, placing = null, selected = null, dirty = false, seq = 0;
    var v = ES.viewer(stage, data.pdf, data.pages);
    stage.classList.add("es-edit");

    function colorOf(key) {
      var i = people.findIndex(function (p) { return p.key === key; });
      return i < 0 ? "#64748b" : COLORS[i % COLORS.length];
    }
    function nameOf(key) { var p = people.find(function (x) { return x.key === key; }); return p ? (p.name || "Person " + (people.indexOf(p) + 1)) : "?"; }
    function touch() { dirty = true; }
    window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

    /* fields on the pages */
    function drawFields() {
      root.querySelectorAll(".es-f").forEach(function (n) { n.remove(); });
      fields.forEach(function (f, i) {
        var page = v.pages[f.page - 1];
        if (!page) return;
        var k = KINDS[f.kind] || KINDS.signature;
        var n = el("div", {"class": "es-f" + (selected === f ? " sel" : ""), style: {"--c": colorOf(f.signer)}, title: k.label + " · " + nameOf(f.signer)},
          [el("span", {"class": "k", text: f.kind === "check" ? "✓" : (f.label || k.label) + (f.h > 0.02 && f.kind !== "check" ? " · " + nameOf(f.signer).split(" ")[0] : "")}),
           el("span", {"class": "h"}),
           el("button", {"class": "x", type: "button", title: "Remove", text: "×", onclick: function (e) { e.stopPropagation(); fields.splice(fields.indexOf(f), 1); if (selected === f) selected = null; touch(); drawFields(); drawSide(); }})]);
        place(n, f);
        drag(n, f, page);
        page.appendChild(n);
      });
      var c = {};
      fields.forEach(function (f) { c[f.signer] = (c[f.signer] || 0) + 1; });
      side.querySelectorAll("[data-count]").forEach(function (b) { b.textContent = c[b.dataset.count] || 0; });
    }
    function drag(n, f, page) {
      n.addEventListener("pointerdown", function (e) {
        if (e.target.classList.contains("x")) return;
        e.preventDefault(); e.stopPropagation();
        selected = f; root.querySelectorAll(".es-f.sel").forEach(function (x) { x.classList.remove("sel"); }); n.classList.add("sel");
        drawSelected();
        stage.classList.add("es-moving");
        var r = page.getBoundingClientRect(), sx = e.clientX, sy = e.clientY, o = {x: f.x, y: f.y, w: f.w, h: f.h};
        var resize = e.target.classList.contains("h");
        n.setPointerCapture(e.pointerId);
        function mv(ev) {
          var dx = (ev.clientX - sx) / r.width, dy = (ev.clientY - sy) / r.height;
          if (resize) { f.w = clamp(o.w + dx, 0.012, 1 - f.x); f.h = clamp(o.h + dy, 0.008, 1 - f.y); }
          else { f.x = clamp(o.x + dx, 0, 1 - f.w); f.y = clamp(o.y + dy, 0, 1 - f.h); }
          place(n, f);
        }
        function up() {
          n.removeEventListener("pointermove", mv); n.removeEventListener("pointerup", up);
          stage.classList.remove("es-moving");
          if (f.x !== o.x || f.y !== o.y || f.w !== o.w || f.h !== o.h) touch();
          drawSelected();
        }
        n.addEventListener("pointermove", mv); n.addEventListener("pointerup", up);
      });
    }
    function addAt(page, no, cx, cy, kind) {
      if (!active) { toast("Add the person who signs first.", true); return; }
      var k = KINDS[kind], pw = data.pages[no - 1][0], ph = data.pages[no - 1][1];
      var w = k.w / pw, h = k.h / ph;
      var f = {signer: active, kind: kind, page: no, w: w, h: h, x: clamp(cx - w / 2, 0, 1 - w), y: clamp(cy - h / 2, 0, 1 - h), label: "", required: kind !== "check"};
      fields.push(f); selected = f; touch(); drawFields(); drawSelected();
    }
    v.pages.forEach(function (page, i) {
      page.addEventListener("click", function (e) {
        if (e.target !== page && e.target.tagName !== "CANVAS") return;
        var r = page.getBoundingClientRect(), cx = (e.clientX - r.left) / r.width, cy = (e.clientY - r.top) / r.height;
        if (placing) { addAt(page, i + 1, cx, cy, placing); if (!e.shiftKey) setPlacing(null); }
        else if (selected) { selected = null; drawFields(); drawSelected(); }
      });
      page.addEventListener("dblclick", function (e) {
        if (e.target !== page && e.target.tagName !== "CANVAS") return;
        var r = page.getBoundingClientRect();
        addAt(page, i + 1, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, "signature");
      });
    });
    document.addEventListener("keydown", function (e) {
      if (!selected || /INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName)) return;
      if (e.key === "Delete" || e.key === "Backspace") { fields.splice(fields.indexOf(selected), 1); selected = null; touch(); drawFields(); drawSelected(); e.preventDefault(); }
      var step = e.shiftKey ? 0.01 : 0.002, m = {ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step]}[e.key];
      if (m) { selected.x = clamp(selected.x + m[0], 0, 1 - selected.w); selected.y = clamp(selected.y + m[1], 0, 1 - selected.h); touch(); drawFields(); e.preventDefault(); }
    });
    function setPlacing(kind) {
      placing = kind;
      stage.classList.toggle("es-placing", !!kind);
      side.querySelectorAll("[data-kind]").forEach(function (b) { b.classList.toggle("on", b.dataset.kind === kind); });
    }

    /* the side: people, the palette, the selected field */
    function drawSide() {
      var list = side.querySelector("[data-people]");
      list.innerHTML = "";
      people.forEach(function (p, i) {
        var c = COLORS[i % COLORS.length], open = p.key === active, card;
        function inp(key, ph, type) {
          return el("input", {"class": "form-control form-control-sm mt-1", placeholder: ph, type: type || "text", value: p[key] || "",
            oninput: function (e) { p[key] = e.target.value; touch(); if (key === "name") { drawFields(); card.querySelector("b").textContent = p.name || "New person"; labelFor(); } },
            onclick: function (e) { e.stopPropagation(); }});
        }
        var contact = [p.email, p.phone].filter(Boolean).join(" · ");
        card = el("div", {"class": "es-person" + (open ? " on" : " shut"), style: {"--c": c}, title: open ? null : "Pick " + (p.name || "this person"),
          onclick: function () { if (active !== p.key) { active = p.key; drawSide(); } }}, [
          el("div", {"class": "d-flex align-items-center gap-2"}, [
            el("span", {"class": "n", text: String(i + 1)}),
            el("div", {"class": "flex-fill", style: {minWidth: "0"}}, [el("b", {"class": "small d-block text-truncate", text: p.name || "New person"}),
              !open && contact ? el("div", {"class": "es-hint text-truncate", text: contact}) : null]),
            p.user ? el("i", {"class": "bi bi-people text-primary", title: "Team member: told on the box"}) : null,
            (p.code || p.newcode) ? el("i", {"class": "bi bi-key text-muted", title: "Has an access code"}) : null,
            el("span", {"class": "badge text-bg-light", title: "Fields for this person"}, [el("span", {"data-count": p.key, text: "0"})]),
            data.order === "sequence" && i > 0 ? el("button", {"class": "btn btn-sm btn-link p-0", type: "button", title: "Signs earlier", onclick: function (e) { e.stopPropagation(); people.splice(i, 1); people.splice(i - 1, 0, p); touch(); drawSide(); }}, [el("i", {"class": "bi bi-arrow-up"})]) : null,
            people.length > 1 ? el("button", {"class": "btn btn-sm btn-link text-danger p-0", type: "button", title: "Remove", onclick: function (e) {
              e.stopPropagation(); people.splice(i, 1); fields = fields.filter(function (f) { return f.signer !== p.key; });
              if (selected && selected.signer === p.key) selected = null;
              if (active === p.key) active = people.length ? people[0].key : null; touch(); drawSide(); }}, [el("i", {"class": "bi bi-x-lg"})]) : null
          ]),
          open ? el("div", {}, [inp("name", "Full name"), inp("email", "Email (optional)", "email"), inp("phone", "Phone / WhatsApp (optional)", "tel"),
            el("input", {"class": "form-control form-control-sm mt-1", placeholder: p.code ? "Access code: kept (type to change)" : "Access code (optional)",
              type: "text", autocomplete: "off", value: p.newcode || "", oninput: function (e) { p.newcode = e.target.value; touch(); }, onclick: function (e) { e.stopPropagation(); }})]) : null
        ]);
        card.dataset.key = p.key;
        list.appendChild(card);
      });
      labelFor();
      var meBtn = side.querySelector("[data-me]");
      if (meBtn && data.me) meBtn.disabled = people.some(function (p) { return (data.me.email && p.email === data.me.email) || p.name === data.me.name; });
      drawFields();
      drawSelected();
    }
    function labelFor() {        /* "Fields for Awa Jallow", in her colour */
      var forWho = side.querySelector("[data-for]"), a = people.findIndex(function (p) { return p.key === active; });
      if (!forWho) return;
      forWho.textContent = a < 0 ? "the person picked above" : (people[a].name || "person " + (a + 1));
      forWho.style.color = a < 0 ? "" : COLORS[a % COLORS.length];
    }
    function addPerson(name, email, user) {
      var key = "n" + (++seq);
      if (user && people.some(function (p) { return p.user === user; })) { toast(name + " is on the list already"); return; }
      people.push({key: key, name: name || "", email: email || "", phone: "", user: user || null});
      active = key; touch(); drawSide();
      var first = side.querySelector(".es-person.on input");
      if (!name && first) first.focus();
    }
    function drawSelected() {   /* the selected field's controls sit on the page, right by the field */
      root.querySelectorAll(".es-tools").forEach(function (t) { t.remove(); });
      var f = selected, page = f && v.pages[f.page - 1];
      if (!f || !page) return;
      var who = el("select", {"class": "form-select form-select-sm", title: "Who fills it in", style: {borderColor: colorOf(f.signer)},
        onchange: function (e) { f.signer = e.target.value; touch(); drawFields(); drawSelected(); }},
        people.map(function (p) { return el("option", {value: p.key, selected: p.key === f.signer, text: p.name || "New person"}); }));
      var kind = el("select", {"class": "form-select form-select-sm", title: "What it is",
        onchange: function (e) { f.kind = e.target.value; touch(); drawFields(); drawSelected(); }},
        Object.keys(KINDS).map(function (k) { return el("option", {value: k, selected: k === f.kind, text: KINDS[k].label}); }));
      var row = [who, kind];
      if (f.kind === "text" || f.kind === "check") {
        row.push(el("input", {"class": "form-control form-control-sm", placeholder: f.kind === "text" ? "What to fill in" : "Label", value: f.label || "",
          oninput: function (e) { f.label = e.target.value; touch(); var k = root.querySelector(".es-f.sel .k"); if (k) k.textContent = f.label || KINDS[f.kind].label; }}));
        row.push(el("label", {"class": "es-req", title: "Must be filled in"}, [el("input", {type: "checkbox", checked: f.required,
          onchange: function (e) { f.required = e.target.checked; touch(); }}), " Required"]));
      }
      row.push(el("button", {"class": "btn btn-sm btn-outline-danger", type: "button", title: "Remove this field (Delete)", onclick: function () {
        fields.splice(fields.indexOf(f), 1); selected = null; touch(); drawFields(); drawSelected(); }}, [el("i", {"class": "bi bi-trash"})]));
      var low = f.y + f.h > 0.8;
      var t = el("div", {"class": "es-tools " + (low ? "up" : "down"), onpointerdown: function (e) { e.stopPropagation(); }}, row);
      if (low) t.style.bottom = ((1 - f.y) * 100) + "%"; else t.style.top = ((f.y + f.h) * 100) + "%";
      if (f.x + f.w / 2 > 0.5) t.style.right = ((1 - f.x - f.w) * 100) + "%"; else t.style.left = (f.x * 100) + "%";
      page.appendChild(t);
    }
    side.querySelectorAll("[data-kind]").forEach(function (b) {
      b.addEventListener("click", function () { setPlacing(placing === b.dataset.kind ? null : b.dataset.kind); });
    });
    side.querySelector("[data-add]").addEventListener("click", function () { addPerson(); });
    var team = side.querySelector("[data-team]");
    if (team) team.addEventListener("click", function () {
      var box = side.querySelector(".es-team-find");
      if (box) { box.remove(); return; }
      box = el("div", {"class": "es-team-find position-relative mb-3"});
      team.after(box);
      ES.finder(box, "Type a name", function (x) { box.remove(); addPerson(x.name, x.email, x.id); });
    });
    var me = side.querySelector("[data-me]");
    if (me) me.addEventListener("click", function () { addPerson(data.me.name, data.me.email); });
    side.querySelectorAll("[name=order]").forEach(function (r) {
      r.addEventListener("change", function () { data.order = r.value; touch(); drawSide(); });
    });
    ["title", "message"].forEach(function (k) {
      var i = root.querySelector("[data-" + k + "]");
      if (i) i.addEventListener("input", function () { data[k] = i.value; touch(); });
    });

    function payload(send) {
      return {title: data.title, message: data.message, order: data.order, send: !!send,
        signers: people.map(function (p) { return {id: p.id || "", key: p.key, name: p.name, email: p.email, phone: p.phone, code: p.newcode || "", user: p.user || null}; }),
        fields: fields.map(function (f) { return {signer: f.signer, kind: f.kind, page: f.page, x: f.x, y: f.y, w: f.w, h: f.h, label: f.label, required: f.required}; })};
    }
    function save(send, btn) {
      if (send) {
        var bad = people.filter(function (p) { return !fields.some(function (f) { return f.signer === p.key && f.kind === "signature"; }); });
        if (bad.length) { toast("Place a signature for " + (bad[0].name || "everyone") + " (pick them, then Signature, then click the page).", true); active = bad[0].key; drawSide(); return; }
      }
      btn.disabled = true;
      post("/files/sign/" + data.id + "/save/", payload(send)).then(function (d) {
        dirty = false;
        if (send) { location.href = d.url; } else { toast("Saved"); location.reload(); }
      }).catch(function (e) { btn.disabled = false; toast(e.message, true); });
    }
    root.querySelector("[data-save]").addEventListener("click", function (e) { save(false, e.currentTarget); });
    root.querySelector("[data-send]").addEventListener("click", function (e) { save(true, e.currentTarget); });
    if (!people.length && data.me) { addPerson(data.me.name, data.me.email); dirty = false; }
    var sideTop = 0, framed = false;
    function fit() {             /* the title bar sticks under the admin's top bar, the panel under both */
      var top = document.querySelector(".ehs-top"), bar = root.querySelector(".es-editbar");
      var t = top ? top.getBoundingClientRect().height : 0;
      sideTop = t + (bar ? bar.getBoundingClientRect().height : 0) + 12;
      root.style.setProperty("--es-top", t + "px");
      root.style.setProperty("--es-side-top", sideTop + "px");
      size();
    }
    function size() {            /* the panel ends at the bottom of the window, wherever it starts */
      framed = false;
      if (window.innerWidth < 992) { side.style.maxHeight = ""; return; }
      side.style.maxHeight = Math.max(240, window.innerHeight - Math.max(side.getBoundingClientRect().top, sideTop) - 12) + "px";
    }
    fit();
    window.addEventListener("resize", fit);
    window.addEventListener("scroll", function () { if (!framed) { framed = true; requestAnimationFrame(size); } }, {passive: true});
    v.ready.then(function () { drawSide(); });
    drawSide();
  };

  /* ─────────── ink: a pad that writes like a pen (thinner when fast) ─────────── */
  function Pad(canvas, color) {
    var ctx = canvas.getContext("2d"), dpr = Math.min(window.devicePixelRatio || 1, 2), last = null, mid = null, width = 2.4, strokes = 0, t = 0;
    this.color = color || "#1e3a8a";
    var self = this;
    function size() {
      var r = canvas.getBoundingClientRect();
      canvas.width = Math.max(10, r.width * dpr); canvas.height = Math.max(10, r.height * dpr);
      ctx.lineCap = "round"; ctx.lineJoin = "round"; strokes = 0;
    }
    function at(e) { var r = canvas.getBoundingClientRect(); return {x: (e.clientX - r.left) * dpr, y: (e.clientY - r.top) * dpr}; }
    canvas.addEventListener("pointerdown", function (e) {
      e.preventDefault(); canvas.setPointerCapture(e.pointerId);
      last = at(e); mid = last; width = 2.6 * dpr; t = performance.now();
      ctx.fillStyle = self.color; ctx.beginPath(); ctx.arc(last.x, last.y, width / 2, 0, Math.PI * 2); ctx.fill();
    });
    canvas.addEventListener("pointermove", function (e) {
      if (!last) return;
      var p = at(e), now = performance.now(), d = Math.hypot(p.x - last.x, p.y - last.y), dt = Math.max(1, now - t);
      if (d < 1.5 * dpr) return;
      var target = clamp(3.6 - (d / dt / dpr) * 1.25, 1.0, 3.8) * dpr * (e.pressure && e.pointerType === "pen" ? 0.6 + e.pressure : 1);
      width = width * 0.65 + target * 0.35;
      var m = {x: (last.x + p.x) / 2, y: (last.y + p.y) / 2};
      ctx.strokeStyle = self.color; ctx.lineWidth = width;
      ctx.beginPath(); ctx.moveTo(mid.x, mid.y); ctx.quadraticCurveTo(last.x, last.y, m.x, m.y); ctx.stroke();
      mid = m; last = p; t = now;
    });
    function end() { if (last) { strokes++; last = null; if (self.onink) self.onink(); } }
    canvas.addEventListener("pointerup", end); canvas.addEventListener("pointercancel", end);
    this.clear = function () { ctx.clearRect(0, 0, canvas.width, canvas.height); strokes = 0; if (self.onink) self.onink(); };
    this.empty = function () { return strokes === 0; };
    this.png = function () { return canvas.toDataURL("image/png"); };
    this.size = size;
  }

  var STYLES = [
    {font: "'Brush Script MT','Segoe Script','Lucida Handwriting','Apple Chancery',cursive", weight: "400", italic: true, flourish: true},
    {font: "Georgia,'Times New Roman',serif", weight: "400", italic: true},
    {font: "'Trebuchet MS','Segoe UI',Verdana,sans-serif", weight: "700", italic: false}
  ];
  function typed(text, style, color, w, h) {
    var c = document.createElement("canvas"); c.width = w || 720; c.height = h || 180;
    var x = c.getContext("2d"), s = STYLES[style] || STYLES[0], size = c.height * 0.62;
    function f() { return (s.italic ? "italic " : "") + s.weight + " " + size + "px " + s.font; }
    x.font = f();
    while (size > 12 && x.measureText(text).width > c.width * 0.9) { size -= 2; x.font = f(); }
    x.fillStyle = color; x.textBaseline = "middle";
    var tw = x.measureText(text).width, x0 = (c.width - tw) / 2;
    x.fillText(text, x0, c.height * 0.5);
    if (s.flourish && text) {
      x.strokeStyle = color; x.lineWidth = Math.max(1.5, size / 26); x.lineCap = "round";
      x.beginPath(); x.moveTo(x0 + tw * 0.05, c.height * 0.8);
      x.bezierCurveTo(x0 + tw * 0.4, c.height * 0.9, x0 + tw * 0.75, c.height * 0.7, x0 + tw * 1.02, c.height * 0.78); x.stroke();
    }
    return c;
  }
  function initialsOf(name) {
    return (name || "").trim().split(/\s+/).filter(Boolean).slice(0, 3).map(function (w) { return w[0].toUpperCase(); }).join("");
  }

  /* ─────────── the person signing ─────────── */
  /* ─────────── team members: search, and the share dialog ─────────── */
  ES.finder = function (host, placeholder, pick) {
    var input = el("input", {"class": "form-control form-control-sm", placeholder: placeholder, autocomplete: "off"});
    var hits = el("div", {"class": "list-group position-absolute w-100 shadow-sm", style: {zIndex: 6}});
    host.appendChild(input); host.appendChild(hits);
    var t = null;
    function find() {
      fetch("/files/sign/people/?q=" + encodeURIComponent(input.value.trim()), {credentials: "same-origin"})
        .then(function (r) { return r.json(); }).then(function (d) {
          hits.innerHTML = "";
          (d.people || []).slice(0, 8).forEach(function (x) {
            hits.appendChild(el("button", {"class": "list-group-item list-group-item-action py-1 small", type: "button",
              onclick: function () { pick(x); }}, [el("b", {text: x.name}), x.email ? el("span", {"class": "text-muted ms-2", text: x.email}) : null]));
          });
          if (!(d.people || []).length) hits.appendChild(el("div", {"class": "list-group-item small text-muted", text: "Nobody by that name can use the file server."}));
        });
    }
    input.addEventListener("input", function () { clearTimeout(t); t = setTimeout(find, 200); });
    input.addEventListener("focus", find);
    input.focus();
    return input;
  };

  ES.share = function (modal, envId) {
    var list = modal.querySelector("[data-share-list]"), url = "/files/sign/" + envId + "/share/", manage = false;
    function draw(d) {
      manage = d.manage;
      list.innerHTML = "";
      if (!d.shares.length) list.appendChild(el("div", {"class": "small text-muted", text: "Only you (and file server admins)."}));
      d.shares.forEach(function (x) {
        var sel = manage ? el("select", {"class": "form-select form-select-sm w-auto", onchange: function (e) { set(x.user.id, e.target.value); }}, [
          el("option", {value: "view", selected: x.level === "view", text: "Can view"}),
          el("option", {value: "manage", selected: x.level === "manage", text: "Can manage"}),
          el("option", {value: "none", text: "Remove"})]) : el("span", {"class": "badge text-bg-light", text: x.level === "manage" ? "Can manage" : "Can view"});
        list.appendChild(el("div", {"class": "d-flex align-items-center gap-2 py-1 border-bottom"}, [
          el("i", {"class": "bi bi-person-circle text-secondary"}), el("div", {"class": "flex-fill small"}, [el("b", {text: x.user.name}),
            x.by ? el("span", {"class": "text-muted ms-1", text: "· shared by " + x.by}) : null]), sel]));
      });
    }
    function load() { fetch(url, {credentials: "same-origin"}).then(function (r) { return r.json(); }).then(draw); }
    function set(uid, level) {
      post(url, {user: uid, level: level}).then(function (d) { draw(d); toast(level === "none" ? "Removed" : "Shared"); })
        .catch(function (e) { toast(e.message, true); });
    }
    var find = modal.querySelector("[data-share-find]");
    if (find) {
      var host = find.parentNode;
      find.remove();
      host.querySelector("[data-share-hits]").remove();
      ES.finder(host, "Add a team member: type a name", function (x) { set(x.id, "view"); host.querySelector("input").value = ""; });
    }
    load();
  };

  ES.signer = function (root, data) {
    var stage = root.querySelector("[data-stage]"), bar = root.querySelector("[data-bar]");
    var sig = "", ini = "", how = "drawn", name = data.name, values = {}, nodes = [];
    var v = ES.viewer(stage, data.pdf, data.pages);
    var d0 = new Date(), today = ("0" + d0.getDate()).slice(-2) + " " +
      "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[d0.getMonth()] + " " + d0.getFullYear();   /* as the PDF says it */

    data.others.forEach(function (o) {
      var page = v.pages[o.page - 1];
      if (!page) return;
      var n = el("div", {"class": "es-of", style: {borderColor: o.color}, text: o.done ? "✓ " + o.name : (o.kind === "signature" ? o.name + " signs here" : "")});
      place(n, o); page.appendChild(n);
    });
    data.fields.forEach(function (f) {
      var page = v.pages[f.page - 1];
      if (!page) return;
      var n = el("div", {"class": "es-sf", style: {"--c": data.color}, "data-id": f.id});
      place(n, f);
      f.node = n;
      if (f.kind === "signature" || f.kind === "initials") {
        n.appendChild(el("span", {"class": "lbl", text: f.kind === "signature" ? "Sign" : "Initials"}));
        n.addEventListener("click", function () { openPad(f.kind); });
      } else if (f.kind === "date") {
        n.classList.add("filled"); n.appendChild(el("span", {"class": "small", text: today}));
      } else if (f.kind === "name") {
        var i = el("input", {type: "text", value: name, oninput: function (e) { name = e.target.value; data.fields.forEach(function (g) { if (g.kind === "name" && g.input !== e.target) g.input.value = name; }); update(); }});
        f.input = i; n.classList.add("filled"); n.appendChild(i);
      } else if (f.kind === "check") {
        var cb = el("input", {type: "checkbox", onchange: function (e) { values[f.id] = e.target.checked; update(); }});
        n.appendChild(cb);
      } else {
        var t = el("input", {type: "text", placeholder: f.label || "Type here", oninput: function (e) { values[f.id] = e.target.value; n.classList.toggle("filled", !!e.target.value.trim()); update(); }});
        n.appendChild(t);
      }
      page.appendChild(n);
      nodes.push(f);
    });

    function missing() {
      return data.fields.filter(function (f) {
        if (f.kind === "signature") return !sig;
        if (f.kind === "initials") return !ini;
        if (f.kind === "text") return f.required && !(values[f.id] || "").trim();
        if (f.kind === "name") return !name.trim();
        return false;
      });
    }
    var flag = el("div", {"class": "es-go", text: "SIGN HERE"});
    function update() {
      var left = missing(), consent = bar.querySelector("[data-consent]").checked;
      bar.querySelector("[data-left]").textContent = left.length ? left.length + (left.length === 1 ? " field" : " fields") + " to go" : "All filled in";
      bar.querySelector("[data-finish]").disabled = !!left.length || !consent;
      bar.querySelector("[data-next]").hidden = !left.length;
      data.fields.forEach(function (f) {
        if (f.kind === "signature" || f.kind === "initials") {
          var src = f.kind === "signature" ? sig : ini;
          f.node.classList.toggle("filled", !!src);
          f.node.innerHTML = "";
          f.node.appendChild(src ? el("img", {src: src, alt: ""}) : el("span", {"class": "lbl", text: f.kind === "signature" ? "Sign" : "Initials"}));
        }
      });
      flag.remove();
      if (left.length) { flag.textContent = left[0].kind === "initials" ? "INITIALS" : (left[0].kind === "signature" ? "SIGN HERE" : "FILL IN"); left[0].node.parentNode.appendChild(flag); flag.style.left = (left[0].x * 100) + "%"; flag.style.top = (left[0].y * 100) + "%"; }
    }
    bar.querySelector("[data-consent]").addEventListener("change", update);
    bar.querySelector("[data-next]").addEventListener("click", function () {
      var f = missing()[0];
      if (!f) return;
      f.node.scrollIntoView({behavior: "smooth", block: "center"});
      if (f.kind === "signature" || f.kind === "initials") setTimeout(function () { openPad(f.kind); }, 450);
      else { var i = f.node.querySelector("input"); if (i) setTimeout(function () { i.focus(); }, 450); }
    });

    /* the pad: draw or type */
    function openPad(kind) {
      var isSig = kind === "signature", mode = "draw", style = 0, ink = "#1e3a8a";
      var canvas = el("canvas", {"class": "es-pad", style: isSig ? {} : {height: "150px", maxWidth: "300px", margin: "0 auto"}});
      var pad;
      var typedName = el("input", {"class": "form-control", value: isSig ? name : initialsOf(name), maxlength: isSig ? 60 : 4,
        oninput: function () { drawStyles(); }});
      var styles = el("div", {"class": "es-styles"});
      function drawStyles() {
        styles.innerHTML = "";
        STYLES.forEach(function (_s, i) {
          var b = el("button", {type: "button", "class": i === style ? "on" : "", onclick: function () { style = i; drawStyles(); }}, [typed(typedName.value || " ", i, ink, 720, 160)]);
          styles.appendChild(b);
        });
      }
      var drawBox = el("div", {}, [canvas, el("div", {"class": "d-flex justify-content-between align-items-center mt-2"}, [
        el("span", {"class": "small text-muted", text: isSig ? "Sign with your finger, a pen or the mouse." : "Draw your initials."}),
        el("span", {}, [
          el("button", {"class": "btn btn-sm btn-light me-1", type: "button", title: "Blue ink", onclick: function () { ink = "#1e3a8a"; pad.color = ink; }}, [el("i", {"class": "bi bi-circle-fill", style: {color: "#1e3a8a"}})]),
          el("button", {"class": "btn btn-sm btn-light me-1", type: "button", title: "Black ink", onclick: function () { ink = "#111827"; pad.color = ink; }}, [el("i", {"class": "bi bi-circle-fill", style: {color: "#111827"}})]),
          el("button", {"class": "btn btn-sm btn-outline-secondary", type: "button", onclick: function () { pad.clear(); }}, [el("i", {"class": "bi bi-eraser"}), " Clear"])])])]);
      var typeBox = el("div", {hidden: true}, [typedName, el("div", {"class": "small text-muted mt-2 mb-1", text: "Pick a style"}), styles]);
      var tabs = el("div", {"class": "btn-group w-100 mb-3"}, [
        el("button", {"class": "btn btn-dark", type: "button", "data-m": "draw", onclick: function () { setMode("draw"); }}, [el("i", {"class": "bi bi-pencil"}), " Draw"]),
        el("button", {"class": "btn btn-outline-dark", type: "button", "data-m": "type", onclick: function () { setMode("type"); }}, [el("i", {"class": "bi bi-keyboard"}), " Type"])]);
      function setMode(m) {
        mode = m; drawBox.hidden = m !== "draw"; typeBox.hidden = m !== "type";
        tabs.querySelectorAll("button").forEach(function (b) { b.className = "btn " + (b.dataset.m === m ? "btn-dark" : "btn-outline-dark"); });
        if (m === "type") drawStyles();
      }
      var modal = el("div", {"class": "es-modal", onclick: function (e) { if (e.target === modal) modal.remove(); }}, [el("div", {"class": "box"}, [
        el("div", {"class": "d-flex align-items-center mb-2"}, [el("h5", {"class": "fw-bold mb-0 flex-fill", text: isSig ? "Your signature" : "Your initials"}),
          el("button", {"class": "btn-close", type: "button", onclick: function () { modal.remove(); }})]),
        tabs, drawBox, typeBox,
        el("p", {"class": "small text-muted mt-3 mb-2", text: isSig ? "It goes in every place marked for your signature in this document." : "They go in every place marked for your initials."}),
        el("button", {"class": "btn btn-success btn-lg w-100", type: "button", onclick: function () {
          var url;
          if (mode === "draw") { if (pad.empty()) { toast(isSig ? "Sign in the box first." : "Draw your initials first.", true); return; } url = pad.png(); how = "drawn"; }
          else { if (!typedName.value.trim()) { toast("Type it first.", true); return; } url = typed(typedName.value.trim(), style, ink).toDataURL("image/png"); how = "typed";
            if (isSig && !ini && data.fields.some(function (f) { return f.kind === "initials"; })) ini = typed(initialsOf(typedName.value), style, ink, 300, 160).toDataURL("image/png"); }
          if (isSig) sig = url; else ini = url;
          modal.remove(); update();
          var next = missing()[0];
          if (next) next.node.scrollIntoView({behavior: "smooth", block: "center"});
        }}, [el("i", {"class": "bi bi-check2-circle"}), isSig ? " Adopt and sign" : " Use these initials"])])]);
      document.body.appendChild(modal);
      pad = new Pad(canvas, ink);
      pad.size();
    }

    bar.querySelector("[data-finish]").addEventListener("click", function (e) {
      var btn = e.currentTarget;
      btn.disabled = true; btn.innerHTML = "<span class='spinner-border spinner-border-sm'></span> Signing…";
      post("/f/sign/" + data.token + "/sign/", {consent: true, signature: sig, initials: ini, how: how, name: name, values: values})
        .then(function (d) { location.href = "/f/sign/" + data.token + "/?done=" + (d.completed ? "all" : "me"); })
        .catch(function (err) { btn.disabled = false; btn.textContent = "Finish"; toast(err.message, true); });
    });
    var dec = root.querySelector("[data-decline]");
    if (dec) dec.addEventListener("click", function () {
      var r = el("textarea", {"class": "form-control", rows: 3, placeholder: "Why? (the sender sees this)"});
      var modal = el("div", {"class": "es-modal"}, [el("div", {"class": "box"}, [
        el("h5", {"class": "fw-bold", text: "Decline to sign?"}),
        el("p", {"class": "small text-muted", text: "Nobody will be able to sign this document afterwards; the sender has to send it again."}), r,
        el("div", {"class": "d-flex gap-2 mt-3"}, [
          el("button", {"class": "btn btn-light flex-fill", type: "button", text: "Back", onclick: function () { modal.remove(); }}),
          el("button", {"class": "btn btn-danger flex-fill", type: "button", text: "Decline", onclick: function () {
            post("/f/sign/" + data.token + "/decline/", {reason: r.value}).then(function () { location.reload(); }).catch(function (e) { toast(e.message, true); }); }})])])]);
      document.body.appendChild(modal); r.focus();
    });
    update();
  };

  /* ─────────── where everyone signs (a sent document) ─────────── */
  ES.preview = function (stage, data) {
    var v = ES.viewer(stage, data.pdf, data.pages), color = {}, who = {}, st = {};
    data.signers.forEach(function (p) { color[p.id] = p.color; who[p.id] = p.name; st[p.id] = p.status; });
    data.fields.forEach(function (f) {
      var page = v.pages[f.page - 1];
      if (!page) return;
      var done = st[f.signer] === "signed", k = KINDS[f.kind] || KINDS.signature;
      var n = el("div", {"class": "es-of", style: {borderColor: color[f.signer], borderStyle: done ? "solid" : "dashed", color: color[f.signer],
        background: done ? "rgba(220,252,231,.55)" : "rgba(255,255,255,.55)"}, title: k.label + " · " + who[f.signer],
        text: (done ? "✓ " : "") + (f.kind === "signature" ? who[f.signer] : (f.value || f.label || k.label))});
      place(n, f); page.appendChild(n);
    });
    return v;
  };

  /* ─────────── drop a PDF to check it ─────────── */
  ES.drop = function (zone) {
    var input = zone.querySelector("input[type=file]"), form = zone.closest("form");
    if (zone.tagName !== "LABEL") zone.addEventListener("click", function (e) { if (e.target !== input) input.click(); });
    input.addEventListener("change", function () { if (input.files.length) { zone.classList.add("over"); form.submit(); } });
    ["dragenter", "dragover"].forEach(function (t) { zone.addEventListener(t, function (e) { e.preventDefault(); zone.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (t) { zone.addEventListener(t, function (e) { e.preventDefault(); zone.classList.remove("over"); }); });
    zone.addEventListener("drop", function (e) { if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; form.submit(); } });
  };

  /* copy buttons */
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy]");
    if (!b) return;
    var text = b.getAttribute("data-copy");
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () { toast("Link copied"); })
      .catch(function () { window.prompt("Copy the link:", text); });
  });
})();
