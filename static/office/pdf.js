/* EasyOffice PDF tools: choose a tool, the files, the pages (thumbnails drawn by PDF.js), and get a new file next to
   the original. Every result can go straight into the next tool (compress it, protect it, sign it). */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  const work = $("#xfWork"), hello = work.innerHTML;
  const SRC_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
  const OFFICE = /\.(docx|xlsx|pptx|odt|ods|odp|csv|tsv|md|txt|html?|rtf|ehdoc|ehsheet|ehslides)$/i, IMAGE = /\.(jpe?g|png|gif|webp|bmp|tiff?|heic)$/i;
  const isPdf = (f) => /\.pdf$/i.test(f.name) || f.kind === "pdf";
  const TOOLS = {};
  $$("#xfTools [data-tool]").forEach((b) => (TOOLS[b.dataset.tool] = { icon: b.querySelector("i").className, name: b.querySelector("b").textContent, what: b.querySelector("small").textContent }));

  // what each tool takes and asks
  const SPEC = {
    organize: { multi: true, take: "pdf+", pages: "organize", go: "Save the new PDF" },
    merge: { multi: true, take: "pdf+", pages: null, go: "Merge into one PDF" },
    extract: { take: "pdf", pages: "select", go: "Make a PDF of these pages" },
    remove: { take: "pdf", pages: "select", go: "Remove these pages" },
    rotate: { take: "pdf", pages: "rotate", go: "Save turned PDF" },
    split: { take: "pdf", pages: null, go: "Split" },
    compress: { take: "pdf", go: "Make it smaller" },
    topdf: { multi: true, take: "convert", go: "Convert to PDF" },
    images: { take: "pdf", go: "Make pictures" },
    text: { take: "pdf", go: "Get the text" },
    watermark: { take: "pdf", preview: "wm", go: "Add the watermark" },
    numbers: { take: "pdf", preview: "pn", go: "Number the pages" },
    headerfooter: { take: "pdf", preview: "hf", go: "Add header and footer" },
    redact: { take: "pdf", pages: "redact", go: "Black out for good" },
    protect: { take: "pdf", go: "Protect with a password" },
    unlock: { take: "pdf", go: "Remove the password" },
    properties: { take: "pdf", go: "Save properties" },
    sign: { take: "pdf", go: "Open EasySign" },
  };
  let tool = null, files = [], plan = [], pdfDocs = {}, info = {}, sel = new Set(), boxes = [], redactPage = 0, rot = {};

  // ───────────────────────── PDF.js: page pictures ─────────────────────────
  const url = (id) => `/api/v1/files/files/${id}/content?inline=1`;
  async function docOf(f) {
    if (!pdfDocs[f.id]) pdfDocs[f.id] = EHP.pdfjs().then((lib) => lib.getDocument({ url: url(f.id), withCredentials: true, isEvalSupported: false }).promise);
    return pdfDocs[f.id];
  }
  const io = new IntersectionObserver((entries) => entries.forEach((en) => { if (en.isIntersecting) { io.unobserve(en.target); en.target._draw && en.target._draw(); } }), { rootMargin: "200px" });
  function lazyThumb(canvas, f, p, width) {
    canvas._draw = async () => {
      try {
        const d = await docOf(f), page = await d.getPage(p + 1), v1 = page.getViewport({ scale: 1 });
        const s = (width || 110) / v1.width, vp = page.getViewport({ scale: s * (devicePixelRatio || 1) });
        canvas.width = vp.width; canvas.height = vp.height; canvas.style.width = (width || 110) + "px";
        await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
      } catch (e) { canvas.replaceWith(Object.assign(document.createElement("div"), { className: "blank", textContent: "Locked or damaged" })); }
    };
    io.observe(canvas);
  }

  // ───────────────────────── files ─────────────────────────
  window.OXPDF = { get file() { return files.find(isPdf) || files[0] || null; } };          // for Easy beside the page
  async function addFiles(list) {
    for (const f of list) {
      if (files.some((x) => x.id === f.id)) continue;
      if (!SPEC[tool].multi && files.length) files = [];
      const ok = SPEC[tool].take === "convert" ? (OFFICE.test(f.name) || IMAGE.test(f.name)) : SPEC[tool].take === "pdf+" ? (isPdf(f) || OFFICE.test(f.name) || IMAGE.test(f.name)) : isPdf(f);
      if (!ok) { OX.toast(`“${esc(f.name)}” does not fit this tool`, "warn"); continue; }
      files.push(f);
      if (isPdf(f)) {
        try {
          const d = await OX.api(`/files/pdf/api/info/?file=${f.id}`);
          info[f.id] = d.pdf; f.size = d.file.size; f.folder = d.file.folder;
          if (d.locked && !["unlock"].includes(tool)) OX.toast(`“${esc(f.name)}” has a password. Use <b>Unlock</b> first.`, "warn", 6000);
        } catch (e) { OX.fail(e); }
      }
    }
    rebuildPlan(); draw();
  }
  function rebuildPlan() {
    const keep = plan.filter((p) => p.blank || files[p.f]);
    plan = [];
    files.forEach((f, i) => {
      const n = isPdf(f) && info[f.id] ? info[f.id].pages.length : 0;
      if (n) for (let p = 0; p < n; p++) plan.push({ f: i, p, r: 0 });
      else plan.push({ f: i, p: "all", r: 0 });
    });
    void keep; sel = new Set(); rot = {}; boxes = []; redactPage = 0;
  }
  async function pickFromFiles() {
    const kinds = SPEC[tool].take === "pdf" ? "pdf" : SPEC[tool].take === "convert" ? "doc,sheet,slides,image" : "pdf,doc,sheet,slides,image";
    const got = await OX.pick({ kinds, multiple: !!SPEC[tool].multi, title: SPEC[tool].multi ? "Choose the files" : "Choose a PDF", accept: SPEC[tool].take === "pdf" ? ".pdf" : undefined });
    if (got.length) addFiles(got);
  }
  async function uploadMany(fileList) {
    const t = OX.toast(`<span class="spinner-border spinner-border-sm"></span> Uploading…`, "", 60000), out = [];
    for (const file of fileList) { try { out.push(await OX.upload(file)); } catch (e) { OX.fail(e); } }
    t.remove(); return out;
  }

  // ───────────────────────── the workspace ─────────────────────────
  function open(t, keepFiles) {
    tool = t; $$("#xfTools [data-tool]").forEach((b) => b.classList.toggle("on", b.dataset.tool === t));
    if (!keepFiles) { files = []; plan = []; }
    else files = files.filter((f) => (SPEC[t].take === "pdf" ? isPdf(f) : true)).slice(0, SPEC[t].multi ? 60 : 1);
    rebuildPlan(); draw();
    history.replaceState(null, "", `/files/pdf/?tool=${t}${files[0] ? "&file=" + files[0].id : ""}`);
  }
  function draw() {
    const T = TOOLS[tool], S = SPEC[tool];
    work.innerHTML = `<div class="xf-head"><i class="${T.icon} fs-4 text-danger"></i><div><h3>${esc(T.name)}</h3><div class="small text-muted">${esc(T.what)}</div></div></div>
      <div class="xf-files" id="xfFiles">${files.map((f, i) => `<span class="xf-chip" draggable="${!!S.multi}" data-i="${i}">${S.multi ? `<i class="bi bi-grip-vertical h"></i>` : ""}<i class="bi ${OX.icon(f.kind, f.name)}" style="${S.pages === "organize" ? `color:${SRC_COLORS[i % 8]}` : ""}"></i><span>${esc(f.name)}</span><small>${info[f.id] ? info[f.id].pages.length + " p" : ""}</small><button title="Remove" data-x="${i}">✕</button></span>`).join("")}
        <button class="btn btn-sm btn-light" id="xfAdd"><i class="bi bi-folder2-open"></i> ${files.length && S.multi ? "Add more" : files.length ? "Choose another" : "Choose from Files"}</button>
        <label class="btn btn-sm btn-light m-0"><i class="bi bi-upload"></i> Upload<input type="file" hidden ${S.multi ? "multiple" : ""} id="xfUp"></label></div>
      ${files.length ? body() : `<label class="ox-drop xf-bigdrop"><input type="file" hidden ${S.multi ? "multiple" : ""} id="xfUp2"><i class="bi bi-cloud-arrow-up fs-2"></i><div class="fw-semibold">Drop ${S.multi ? "files" : "a PDF"} here</div><small class="text-muted">or use the buttons above</small></label>`}
      <div id="xfOut"></div>`;
    $("#xfAdd").onclick = pickFromFiles;
    ["#xfUp", "#xfUp2"].forEach((s) => { const i = $(s); if (i) i.onchange = async () => addFiles(await uploadMany(i.files)); });
    $$("[data-x]").forEach((b) => (b.onclick = () => { files.splice(+b.dataset.x, 1); rebuildPlan(); draw(); }));
    if (S.multi) wireChipOrder();
    if (files.length) wire();
  }
  function wireChipOrder() {
    let from = -1;
    $$(".xf-chip").forEach((c) => {
      c.ondragstart = () => (from = +c.dataset.i);
      c.ondragover = (e) => e.preventDefault();
      c.ondrop = (e) => { e.preventDefault(); const to = +c.dataset.i; if (from < 0 || from === to) return; const [f] = files.splice(from, 1); files.splice(to, 0, f); rebuildPlan(); draw(); };
    });
  }
  const opt = (name, label, html) => `<div><label class="t">${label}</label>${html}</div>`;
  const radio = (name, items, val) => `<div class="xf-choice">${items.map(([v, l]) => `<label><input type="radio" name="${name}" value="${v}" ${v === val ? "checked" : ""}>${l}</label>`).join("")}</div>`;
  function body() {
    const S = SPEC[tool], f0 = files[0], inf = info[f0 && f0.id] || {}, n = inf.pages ? inf.pages.length : 0;
    let h = "";
    if (S.pages === "organize") h += `<div class="small text-muted"><i class="bi bi-info-circle"></i> Drag pages to reorder. Hover a page to turn, copy or remove it. ${files.length > 1 ? "Colours show which file a page comes from." : ""}</div>
      <div class="xf-pages" id="xfPages"></div><div class="d-flex gap-2 mb-3"><button class="btn btn-sm btn-light" id="xfBlank"><i class="bi bi-file-earmark-plus"></i> Add a blank page</button><button class="btn btn-sm btn-light" id="xfRev"><i class="bi bi-arrow-down-up"></i> Reverse order</button></div>`;
    if (S.pages === "select" || S.pages === "rotate") h += `<div class="d-flex gap-2 align-items-center flex-wrap"><span class="small text-muted">Click pages to choose them, or type:</span><input class="form-control form-control-sm" style="width:200px" id="xfRange" placeholder="e.g. 1-3, 6, 9-">
      <button class="btn btn-sm btn-light" id="xfAll">All</button><button class="btn btn-sm btn-light" id="xfOdd">Odd</button><button class="btn btn-sm btn-light" id="xfEven">Even</button><button class="btn btn-sm btn-light" id="xfNone">None</button>
      ${S.pages === "rotate" ? `<span class="ms-2"></span><button class="btn btn-sm btn-outline-danger" id="xfL"><i class="bi bi-arrow-counterclockwise"></i> Left</button><button class="btn btn-sm btn-outline-danger" id="xfR"><i class="bi bi-arrow-clockwise"></i> Right</button>` : ""}</div>
      <div class="xf-pages" id="xfPages"></div>`;
    if (S.pages === "redact") h += `<div class="small text-muted mb-2"><i class="bi bi-info-circle"></i> Drag over what must disappear. Pages with black boxes become pictures, so nothing under the boxes can be copied or searched — for real.</div>
      <div class="d-flex gap-2 align-items-center mb-2"><button class="btn btn-sm btn-light" id="xfPrev"><i class="bi bi-chevron-left"></i></button><span class="small" id="xfPN"></span><button class="btn btn-sm btn-light" id="xfNext"><i class="bi bi-chevron-right"></i></button><span class="small text-muted ms-2" id="xfBN"></span></div>
      <div class="xf-redact" id="xfRed"><canvas></canvas></div>`;
    h += `<div class="xf-opts mt-2">`;
    if (tool === "split") h += opt("mode", "Split", radio("mode", [["each", "Every page on its own"], ["every", "Every few pages"], ["ranges", "These ranges"]], "ranges")) +
      opt("spec", "Ranges (one file each)", `<input class="form-control form-control-sm" name="spec" placeholder="1-3, 4-6, 7-" value="${n > 1 ? `1-${Math.ceil(n / 2)}, ${Math.ceil(n / 2) + 1}-${n}` : "1"}">`) + opt("every", "Pages in each file", `<input class="form-control form-control-sm" type="number" name="every" min="1" value="2">`);
    if (tool === "compress") h += opt("level", "How small", radio("level", [["screen", "Smallest (screens)"], ["ebook", "Balanced"], ["printer", "Best quality"]], "ebook")) + `<div class="small text-muted align-self-end">Now: <b>${OX.size(f0.size)}</b></div>`;
    if (tool === "topdf") h += opt("page", "Pictures on", radio("page", [["fit", "Pages the size of the picture"], ["A4", "A4 pages"]], "A4")) + opt("margin", "Margin around pictures", `<input class="form-control form-control-sm" type="number" name="margin" value="24" min="0" max="120">`) +
      `<div class="small text-muted align-self-end">Word, Excel, PowerPoint and EasyOffice files make one PDF each; all the pictures go into one PDF.</div>`;
    if (tool === "images") h += opt("fmt", "Format", radio("fmt", [["png", "PNG (sharp)"], ["jpg", "JPEG (small)"]], "jpg")) + opt("dpi", "Quality", radio("dpi", [["72", "Screen"], ["110", "Good"], ["200", "Print"]], "110"));
    if (tool === "watermark") h += opt("text", "Words", `<input class="form-control form-control-sm" name="text" value="CONFIDENTIAL" list="xfWmList"><datalist id="xfWmList"><option>CONFIDENTIAL</option><option>DRAFT</option><option>PAID</option><option>COPY</option><option>SAMPLE</option><option>APPROVED</option></datalist>`) +
      opt("color", "Colour", `<input class="form-control form-control-sm form-control-color" type="color" name="color" value="#dc2626">`) + opt("opacity", "See-through", `<input class="form-range" type="range" name="opacity" min="0.05" max="0.8" step="0.05" value="0.18">`) +
      opt("diagonal", "Direction", radio("diagonal", [["1", "Across"], ["0", "Straight"]], "1"));
    if (tool === "numbers") h += opt("fmt", "Text", `<select class="form-select form-select-sm" name="fmt"><option>Page {n} of {total}</option><option>{n}</option><option>- {n} -</option><option>{n} / {total}</option></select>`) +
      opt("where", "Where", `<div class="xf-pos" id="xfPos">${["top-left", "top-center", "top-right", "", "", "", "bottom-left", "bottom-center", "bottom-right"].map((w) => (w ? `<button type="button" data-w="${w}" class="${w === "bottom-center" ? "on" : ""}" title="${w}"></button>` : `<span></span>`)).join("")}</div>`) +
      opt("start", "First number", `<input class="form-control form-control-sm" type="number" name="start" value="1">`) + opt("skip_first", "", `<label class="small"><input type="checkbox" name="skip_first"> No number on the first page (cover)</label>`);
    if (tool === "headerfooter") h += opt("header", "Header (top of every page)", `<input class="form-control form-control-sm" name="header" placeholder="Company name — Confidential">`) + opt("footer", "Footer ({n} = page number)", `<input class="form-control form-control-sm" name="footer" placeholder="Page {n} of {total}">`);
    if (tool === "protect") h += opt("password", "Password to open", `<input class="form-control form-control-sm" type="password" name="password" autocomplete="new-password">`) + opt("password2", "Again", `<input class="form-control form-control-sm" type="password" name="password2" autocomplete="new-password">`) +
      opt("perm", "People who open it may", `<label class="small d-block"><input type="checkbox" name="allow_print" checked> print it</label><label class="small d-block"><input type="checkbox" name="allow_copy"> copy its text</label>`);
    if (tool === "unlock") h += opt("password", "Its password", `<input class="form-control form-control-sm" type="password" name="password" autocomplete="off">`);
    if (tool === "properties") h += ["title", "author", "subject", "keywords"].map((k) => opt(k, k[0].toUpperCase() + k.slice(1), `<input class="form-control form-control-sm" name="${k}" value="${esc(inf[k] || "")}">`)).join("");
    if (tool === "sign") h += `<div class="small">EasySign puts signature boxes on the pages, sends private links to the people who sign, and gives back a sealed PDF — recorded in a ledger nobody can rewrite.</div>`;
    h += `</div>`;
    if (SPEC[tool].preview) h += `<div class="mb-3"><div class="small text-muted mb-1">Preview of page 1</div><div class="xf-wm-preview" id="xfPrevw"><canvas></canvas><div class="wm"></div></div></div>`;
    h += `<div class="xf-go"><button class="btn btn-danger" id="xfGo"><i class="bi bi-lightning-charge"></i> ${esc(SPEC[tool].go)}</button><span class="small text-muted" id="xfSum"></span></div>`;
    return h;
  }
  const val = (name) => { const r = $(`[name="${name}"]:checked`) || $(`[name="${name}"]`); return r ? (r.type === "checkbox" ? r.checked : r.value) : undefined; };

  function wire() {
    const S = SPEC[tool];
    if (S.pages === "organize") pagesOrganize();
    if (S.pages === "select" || S.pages === "rotate") pagesSelect();
    if (S.pages === "redact") redactView();
    if (S.preview) previewStamp();
    const pos = $("#xfPos"); if (pos) $$("button", pos).forEach((b) => (b.onclick = () => { $$("button", pos).forEach((x) => x.classList.toggle("on", x === b)); pos.dataset.v = b.dataset.w; previewStamp(); }));
    $$(".xf-opts input, .xf-opts select").forEach((i) => i.addEventListener("input", () => S.preview && previewStamp()));
    $("#xfGo").onclick = run;
    summary();
  }
  function summary() {
    const s = $("#xfSum"); if (!s) return;
    if (tool === "organize") s.textContent = `${plan.filter((p) => !p.gone).length} pages in the new PDF`;
    else if (tool === "extract") s.textContent = sel.size ? `${sel.size} page${sel.size === 1 ? "" : "s"} chosen` : "Choose pages";
    else if (tool === "remove") s.textContent = sel.size ? `${sel.size} page${sel.size === 1 ? "" : "s"} will go` : "Choose pages to remove";
    else if (tool === "rotate") s.textContent = Object.keys(rot).filter((k) => rot[k] % 360).length + " pages turned";
    else if (tool === "redact") s.textContent = `${boxes.length} black box${boxes.length === 1 ? "" : "es"}`;
    else if (tool === "merge") s.textContent = `${files.length} files, in this order (drag the names to change it)`;
  }

  // organize: every page of every file, to drag around
  function pagesOrganize() {
    const host = $("#xfPages");
    host.innerHTML = plan.map((p, k) => {
      const f = files[p.f];
      return `<div class="xf-page ${p.gone ? "gone" : ""}" draggable="true" data-k="${k}">${p.blank ? `<div class="blank">Blank page</div>` : p.p === "all" ? `<div class="blank"><i class="bi ${OX.icon(f.kind, f.name)} fs-3"></i></div>` : `<canvas></canvas>`}
        ${!p.blank && files.length > 1 ? `<span class="src" style="background:${SRC_COLORS[p.f % 8]}"></span>` : ""}
        <div class="no">${p.blank ? "blank" : p.p === "all" ? esc(f.name.slice(0, 18)) : `${p.p + 1}`}</div>
        <div class="acts"><button data-a="l" title="Turn left"><i class="bi bi-arrow-counterclockwise"></i></button><button data-a="r" title="Turn right"><i class="bi bi-arrow-clockwise"></i></button><button data-a="c" title="Copy"><i class="bi bi-copy"></i></button><button data-a="x" title="${p.gone ? "Keep" : "Remove"}"><i class="bi bi-${p.gone ? "arrow-return-left" : "trash"}"></i></button></div></div>`;
    }).join("");
    $$(".xf-page", host).forEach((el) => {
      const k = +el.dataset.k, p = plan[k], c = el.querySelector("canvas");
      if (c) { lazyThumb(c, files[p.f], p.p); c.style.transform = `rotate(${p.r}deg)`; }
      $$(".acts button", el).forEach((b) => (b.onclick = (e) => {
        e.stopPropagation(); const a = b.dataset.a;
        if (a === "l" || a === "r") { p.r = (p.r + (a === "r" ? 90 : 270)) % 360; if (c) c.style.transform = `rotate(${p.r}deg)`; return; }
        if (a === "c") plan.splice(k + 1, 0, Object.assign({}, p));
        if (a === "x") p.gone = !p.gone;
        pagesOrganize(); summary();
      }));
      el.ondragstart = (e) => { e.dataTransfer.setData("text/xf", String(k)); };
      el.ondragover = (e) => { e.preventDefault(); el.classList.add("drag-over"); };
      el.ondragleave = () => el.classList.remove("drag-over");
      el.ondrop = (e) => { e.preventDefault(); el.classList.remove("drag-over"); const from = +e.dataTransfer.getData("text/xf"); if (from === k) return; const [m] = plan.splice(from, 1); plan.splice(from < k ? k - 1 + 1 : k, 0, m); pagesOrganize(); };
    });
    $("#xfBlank").onclick = () => { plan.push({ blank: true, r: 0 }); pagesOrganize(); summary(); };
    $("#xfRev").onclick = () => { plan.reverse(); pagesOrganize(); };
    summary();
  }
  // extract / remove / rotate: choose pages
  function pagesSelect() {
    const f = files[0], inf = info[f.id]; if (!inf) return;
    const n = inf.pages.length, host = $("#xfPages");
    host.innerHTML = inf.pages.map((_, p) => `<div class="xf-page ${sel.has(p) ? "sel" : ""}" data-p="${p}"><canvas></canvas><span class="chk"><i class="bi bi-check-lg"></i></span><div class="no">${p + 1}</div></div>`).join("");
    $$(".xf-page", host).forEach((el) => {
      const p = +el.dataset.p, c = el.querySelector("canvas");
      lazyThumb(c, f, p); c.style.transform = `rotate(${rot[p] || 0}deg)`;
      el.onclick = (e) => {
        if (e.shiftKey && sel.size) { const last = [...sel].pop(); for (let i = Math.min(last, p); i <= Math.max(last, p); i++) sel.add(i); } else sel.has(p) ? sel.delete(p) : sel.add(p);
        refresh();
      };
    });
    const refresh = () => { $$(".xf-page", host).forEach((el) => el.classList.toggle("sel", sel.has(+el.dataset.p))); $("#xfRange").value = rangeText([...sel].sort((a, b) => a - b)); summary(); };
    $("#xfRange").onchange = (e) => { try { sel = new Set(parse(e.target.value, n)); refresh(); } catch (er) { OX.toast(esc(er.message), "warn"); } };
    $("#xfAll").onclick = () => { sel = new Set([...Array(n).keys()]); refresh(); };
    $("#xfNone").onclick = () => { sel = new Set(); refresh(); };
    $("#xfOdd").onclick = () => { sel = new Set([...Array(n).keys()].filter((i) => i % 2 === 0)); refresh(); };
    $("#xfEven").onclick = () => { sel = new Set([...Array(n).keys()].filter((i) => i % 2 === 1)); refresh(); };
    const turn = (d) => { const targets = sel.size ? [...sel] : [...Array(n).keys()]; targets.forEach((p) => (rot[p] = ((rot[p] || 0) + d + 360) % 360)); $$(".xf-page", host).forEach((el) => { const c = el.querySelector("canvas"); if (c) c.style.transform = `rotate(${rot[+el.dataset.p] || 0}deg)`; }); summary(); };
    if ($("#xfL")) { $("#xfL").onclick = () => turn(-90); $("#xfR").onclick = () => turn(90); }
  }
  function parse(spec, n) {
    const out = [];
    for (const part of spec.split(/[,;]\s*/)) {
      if (!part.trim()) continue;
      const m = /^\s*(\d*)\s*-\s*(\d*)\s*$|^\s*(\d+)\s*$/.exec(part);
      if (!m) throw new Error(`“${part}” is not a page or a range`);
      const a = m[3] ? +m[3] : +(m[1] || 1), b = m[3] ? +m[3] : +(m[2] || n);
      if (a < 1 || b > n || a > b) throw new Error(`“${part}” is outside pages 1 to ${n}`);
      for (let i = a; i <= b; i++) out.push(i - 1);
    }
    return out;
  }
  function rangeText(list) {
    const out = []; let i = 0;
    while (i < list.length) { let j = i; while (j + 1 < list.length && list[j + 1] === list[j] + 1) j++; out.push(j > i ? `${list[i] + 1}-${list[j] + 1}` : `${list[i] + 1}`); i = j + 1; }
    return out.join(", ");
  }
  // redact: draw black boxes on the pages
  async function redactView() {
    const f = files[0], inf = info[f.id]; if (!inf) return;
    const n = inf.pages.length, host = $("#xfRed"), cv = host.querySelector("canvas");
    const show = async () => {
      $("#xfPN").textContent = `Page ${redactPage + 1} of ${n}`;
      const d = await docOf(f), page = await d.getPage(redactPage + 1), v1 = page.getViewport({ scale: 1 });
      const W = Math.min(760, work.clientWidth - 40), s = W / v1.width, vp = page.getViewport({ scale: s * (devicePixelRatio || 1) });
      cv.width = vp.width; cv.height = vp.height; cv.style.width = W + "px";
      await page.render({ canvasContext: cv.getContext("2d"), viewport: vp }).promise;
      paintBoxes();
    };
    const paintBoxes = () => {
      $$(".box", host).forEach((b) => b.remove());
      boxes.forEach((b, i) => {
        if (b.p !== redactPage) return;
        const el = document.createElement("div"); el.className = "box";
        el.style.cssText = `left:${b.x * 100}%;top:${b.y * 100}%;width:${b.w * 100}%;height:${b.h * 100}%`;
        el.innerHTML = `<button title="Remove">✕</button>`; el.querySelector("button").onclick = (e) => { e.stopPropagation(); boxes.splice(i, 1); paintBoxes(); };
        host.appendChild(el);
      });
      $("#xfBN").textContent = boxes.length ? `${boxes.length} box${boxes.length === 1 ? "" : "es"} on ${new Set(boxes.map((b) => b.p)).size} page(s)` : ""; summary();
    };
    host.onpointerdown = (e) => {
      if (e.target.closest("button")) return;
      const r = cv.getBoundingClientRect(), x0 = (e.clientX - r.left) / r.width, y0 = (e.clientY - r.top) / r.height;
      const el = document.createElement("div"); el.className = "box"; host.appendChild(el);
      const mv = (m) => { const x1 = Math.max(0, Math.min(1, (m.clientX - r.left) / r.width)), y1 = Math.max(0, Math.min(1, (m.clientY - r.top) / r.height)); el.style.cssText = `left:${Math.min(x0, x1) * 100}%;top:${Math.min(y0, y1) * 100}%;width:${Math.abs(x1 - x0) * 100}%;height:${Math.abs(y1 - y0) * 100}%`; el._b = { p: redactPage, x: Math.min(x0, x1), y: Math.min(y0, y1), w: Math.abs(x1 - x0), h: Math.abs(y1 - y0) }; };
      const up = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); if (el._b && el._b.w > 0.005 && el._b.h > 0.004) boxes.push(el._b); paintBoxes(); };
      document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
    };
    $("#xfPrev").onclick = () => { if (redactPage > 0) { redactPage--; show(); } };
    $("#xfNext").onclick = () => { if (redactPage < n - 1) { redactPage++; show(); } };
    show();
  }
  // a preview of watermark / numbers / header on page 1
  let prevDrawn = null;
  async function previewStamp() {
    const host = $("#xfPrevw"); if (!host) return;
    const cv = host.querySelector("canvas"), wm = host.querySelector(".wm");
    if (prevDrawn !== files[0].id) {
      prevDrawn = files[0].id;
      const d = await docOf(files[0]), page = await d.getPage(1), v1 = page.getViewport({ scale: 1 }), s = 260 / v1.width, vp = page.getViewport({ scale: s * 2 });
      cv.width = vp.width; cv.height = vp.height; cv.style.width = "260px";
      await page.render({ canvasContext: cv.getContext("2d"), viewport: vp }).promise;
    }
    host.querySelectorAll(".pn").forEach((x) => x.remove());
    wm.textContent = "";
    if (tool === "watermark") {
      const t = val("text") || "", op = +val("opacity") || 0.18, diag = val("diagonal") === "1";
      wm.innerHTML = `<span style="color:${esc(val("color"))};opacity:${op};font-size:${Math.max(12, 260 / Math.max(4, t.length * 0.55) * 1.0)}px;transform:rotate(${diag ? -35 : 0}deg)">${esc(t)}</span>`;
    } else if (tool === "numbers") {
      const w = ($("#xfPos") && $("#xfPos").dataset.v) || "bottom-center", [v, hz] = w.split("-");
      const el = document.createElement("div"); el.className = "pn";
      el.textContent = (val("fmt") || "{n}").replace("{n}", val("start") || 1).replace("{total}", (info[files[0].id] || { pages: [1] }).pages.length + (+val("start") || 1) - 1);
      el.style.cssText = `${v === "top" ? "top:2px" : "bottom:2px"};${hz === "left" ? "left:4px" : hz === "right" ? "right:4px" : "left:50%;transform:translateX(-50%)"}`;
      host.appendChild(el);
    } else if (tool === "headerfooter") {
      ["header", "footer"].forEach((k) => { const t = val(k); if (!t) return; const el = document.createElement("div"); el.className = "pn"; el.textContent = t.replace("{n}", 1).replace("{total}", (info[files[0].id] || { pages: [1] }).pages.length); el.style.cssText = `${k === "header" ? "top:2px" : "bottom:2px"};left:50%;transform:translateX(-50%);white-space:nowrap`; host.appendChild(el); });
    }
  }

  // ───────────────────────── run it ─────────────────────────
  async function run() {
    const S = SPEC[tool], ids = files.map((f) => f.id), body = { files: ids, file: ids[0] };
    if (!ids.length) return OX.toast("Choose a file first", "warn");
    if (tool === "sign") { location.href = `/files/sign/new/?file=${ids[0]}`; return; }
    if (tool === "organize") body.plan = plan.filter((p) => !p.gone).map((p) => (p.blank ? { blank: true, r: p.r } : { f: p.f, p: p.p, r: p.r }));
    if (tool === "extract" || tool === "remove") {
      const n = info[ids[0]].pages.length;
      if (!sel.size) return OX.toast("Click the pages first (or type them)", "warn");
      const keep = tool === "extract" ? [...sel].sort((a, b) => a - b) : [...Array(n).keys()].filter((p) => !sel.has(p));
      if (!keep.length) return OX.toast("That would remove every page", "warn");
      body.plan = keep.map((p) => ({ f: 0, p, r: 0 }));
    }
    if (tool === "rotate") body.plan = info[ids[0]].pages.map((_, p) => ({ f: 0, p, r: rot[p] || 0 }));
    if (tool === "redact") { if (!boxes.length) return OX.toast("Drag over what must disappear first", "warn"); body.boxes = boxes; }
    if (tool === "split") Object.assign(body, { mode: val("mode"), spec: val("spec"), every: +val("every") || 1 });
    if (tool === "compress") body.level = val("level");
    if (tool === "topdf") Object.assign(body, { page: val("page"), margin: +val("margin") || 0 });
    if (tool === "images") Object.assign(body, { fmt: val("fmt"), dpi: +val("dpi") });
    if (tool === "watermark") Object.assign(body, { text: val("text"), color: val("color"), opacity: +val("opacity"), diagonal: val("diagonal") === "1" });
    if (tool === "numbers") Object.assign(body, { fmt: val("fmt"), where: ($("#xfPos") && $("#xfPos").dataset.v) || "bottom-center", start: +val("start") || 1, skip_first: val("skip_first") });
    if (tool === "headerfooter") { Object.assign(body, { header: val("header"), footer: val("footer") }); if (!body.header && !body.footer) return OX.toast("Write a header or a footer", "warn"); }
    if (tool === "protect") { if (!val("password") || val("password").length < 4) return OX.toast("Use a password of at least 4 characters", "warn"); if (val("password") !== val("password2")) return OX.toast("The two passwords are not the same", "warn"); Object.assign(body, { password: val("password"), allow_print: val("allow_print"), allow_copy: val("allow_copy") }); }
    if (tool === "unlock") body.password = val("password");
    if (tool === "properties") ["title", "author", "subject", "keywords"].forEach((k) => (body[k] = val(k)));
    const go = $("#xfGo"), label = go.innerHTML;
    go.disabled = true; go.innerHTML = `<span class="spinner-border spinner-border-sm"></span> Working…`;
    try {
      const d = await OX.api(`/files/pdf/api/${tool}/`, body);
      result(d);
    } catch (e) { OX.fail(e); }
    go.disabled = false; go.innerHTML = label;
  }
  function result(d) {
    const out = $("#xfOut"), f = d.file;
    const many = d.folder && d.count;
    const NEXT = [["compress", "Make it smaller"], ["protect", "Add a password"], ["watermark", "Watermark"], ["numbers", "Page numbers"], ["sign", "Sign it"], ["organize", "Organize pages"]];
    out.innerHTML = `<div class="xf-result"><h4><i class="bi bi-check-circle-fill text-success"></i> Done</h4>
      ${many ? `<div>${d.count} file${d.count === 1 ? "" : "s"} in a new folder.</div>` : `<div><b>${esc(f.name)}</b> · ${OX.size(f.size)}${d.before ? ` · <b class="text-success">${Math.max(0, Math.round((1 - d.after / d.before) * 100))}% smaller</b> (was ${OX.size(d.before)})` : ""}</div>`}
      <div class="xf-next">
        ${many ? `<a class="btn btn-sm btn-success" href="/files/f/${d.folder}/"><i class="bi bi-folder2-open"></i> Open the folder</a>` : `<a class="btn btn-sm btn-success" href="/api/v1/files/files/${f.id}/content" download><i class="bi bi-download"></i> Download</a>
          ${/\.pdf$/i.test(f.name) ? `<a class="btn btn-sm btn-light" href="/api/v1/files/files/${f.id}/content?inline=1" target="_blank"><i class="bi bi-eye"></i> Look at it</a>` : ""}
          <a class="btn btn-sm btn-light" href="/files/f/${f.folder}/"><i class="bi bi-folder2"></i> In Files</a>`}
      </div>
      ${!many && /\.pdf$/i.test(f.name) ? `<div class="small text-muted mt-2">Keep going with this file:</div><div class="xf-next">${NEXT.filter(([k]) => k !== tool).map(([k, l]) => `<button class="btn btn-sm btn-outline-secondary" data-next="${k}"><i class="${TOOLS[k].icon}"></i> ${l}</button>`).join("")}</div>` : ""}</div>`;
    $$("[data-next]", out).forEach((b) => (b.onclick = () => { files = [{ id: f.id, name: f.name, kind: "pdf", size: f.size, folder: f.folder }]; pdfDocs = {}; open(b.dataset.next, true); addFiles([]); refreshInfo(); }));
    out.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  async function refreshInfo() { for (const f of files) if (isPdf(f)) { try { info[f.id] = (await OX.api(`/files/pdf/api/info/?file=${f.id}`)).pdf; } catch (e) { /* */ } } rebuildPlan(); draw(); }

  // ───────────────────────── start ─────────────────────────
  $$("#xfTools [data-tool]").forEach((b) => (b.onclick = () => open(b.dataset.tool, true)));
  function suggest(list) {         // dropped files on the welcome screen: guess the tool
    const pdfs = list.filter(isPdf), other = list.filter((f) => !isPdf(f));
    const t = other.length && !pdfs.length ? "topdf" : pdfs.length > 1 || (pdfs.length && other.length) ? "merge" : "organize";
    open(t); addFiles(list);
    OX.toast(t === "topdf" ? "These will become PDFs" : t === "merge" ? "Put them in order and merge" : "Here are its pages — or choose another tool on the left");
  }
  function wireHello() {
    const drop = $("#xfDrop"); if (!drop) return;
    drop.querySelector("input").onchange = async (e) => suggest(await uploadMany(e.target.files));
    $("#xfPickFiles").onclick = async () => { const got = await OX.pick({ kinds: "pdf,doc,sheet,slides,image", multiple: true, title: "Choose files" }); if (got.length) suggest(got); };
  }
  ["dragover", "drop"].forEach((ev) => work.addEventListener(ev, async (e) => {
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    e.preventDefault(); if (ev === "dragover") return;
    const got = await uploadMany(e.dataTransfer.files);
    if (!tool) suggest(got); else addFiles(got);
  }));
  wireHello();
  (async () => {
    const ids = (B.files || []).concat(B.file ? [B.file] : []);
    if (!ids.length && !B.tool) return;
    const list = [];
    for (const id of ids) { try { const d = await OX.api(`/files/pdf/api/info/?file=${id}`); list.push({ id: d.file.id, name: d.file.name, kind: d.file.kind, size: d.file.size, folder: d.file.folder }); } catch (e) { OX.fail(e); } }
    const t = B.tool && SPEC[B.tool] ? B.tool : list.length > 1 ? (list.every(isPdf) ? "merge" : "topdf") : list.length && !isPdf(list[0]) ? "topdf" : "organize";
    open(t); if (list.length) addFiles(list);
  })();
  void hello;
})();
