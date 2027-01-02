/* The gallery of templates: pictures of what is in them, found by words, and a place to say what you need instead. Office home and the pages of Docs
   and Slides. */
(function () {
  "use strict";
  const host = document.getElementById("oxStarts"); if (!host) return;
  const S = JSON.parse(document.getElementById("oxStartsData").textContent), $ = OX.$, $$ = OX.$$, esc = OX.esc, NAME = { doc: "document", slides: "presentation", sheet: "spreadsheet" }, folder = host.dataset.folder || "", only = host.dataset.kind || "";
  let kind = only || "doc", q = "";
  const tabs = Object.keys(S.kinds).filter((k) => S.kinds[k].length);
  const has = Object.fromEntries(["doc", "slides", "sheet"].map((k) => [k, new Map()]));
  async function go(k, key, wish, name) { const d = await OX.api("/files/office/api/new/", { kind: k, template: key || "blank", folder, name }); if (wish) try { sessionStorage.setItem("ox-wish-" + d.file.id, wish); } catch (e) { /* then the person says it again */ } location.href = d.url; }
  const nameOf = (w) => w.replace(/^(please |can you |could you )?(write|make|create|prepare|draft)( me)?( an?| the)?\s+/i, "").replace(/[\\/:*?"<>|\n]+/g, " ").split(/[.,;]/)[0].trim().slice(0, 60).replace(/^./, (c) => c.toUpperCase()) || undefined;
  function shell() {
    host.innerHTML = `${only === "sheet" ? "" : `<form class="ox-say"><i class="bi bi-magic"></i><input name="w" maxlength="1500" autocomplete="off" ${S.pen.on ? "" : "disabled"} aria-label="Say what you need" placeholder=""><button class="btn btn-primary" ${S.pen.on ? "" : "disabled"}>Make it</button></form><p class="ox-say-n">${S.pen.on ? "An agent of the box's AI team writes a draft. You look at it before anything is in the file." : esc(S.pen.why)}</p>`}
      <div class="ox-starts-bar">${only ? "" : `<div class="ox-tabs" role="tablist">${tabs.map((k) => `<button role="tab" data-k="${k}"><i class="bi ${{ doc: "bi-file-earmark-richtext", slides: "bi-easel2", sheet: "bi-table" }[k]}"></i> ${{ doc: "Documents", slides: "Presentations", sheet: "Spreadsheets" }[k]}</button>`).join("")}</div>`}<input type="search" class="form-control form-control-sm" placeholder="Find a template" aria-label="Find a template"></div><div class="ox-groups"></div>`;
    $$("[data-k]", host).forEach((b) => (b.onclick = () => { kind = b.dataset.k; draw(); })); $("input[type=search]", host).oninput = (e) => { q = e.target.value.trim().toLowerCase(); draw(); };
    const f = $(".ox-say", host); if (f) f.onsubmit = async (e) => { e.preventDefault(); const w = f.w.value.trim(); if (!w) return f.w.focus(); const k = only || (/\b(slides?|presentation|powerpoint|deck|pitch|talk)\b/i.test(w) ? "slides" : kind === "slides" ? "slides" : "doc"); const b = $("button", f); b.disabled = true; try { await go(k, "", w, nameOf(w)); } catch (er) { OX.fail(er); b.disabled = false; } };
  }
  const seen = new IntersectionObserver((l) => l.forEach((x) => { if (x.isIntersecting) { seen.unobserve(x.target); picture(x.target); } }), { rootMargin: "200px" });
  async function picture(el) {
    const k = el.dataset.kind, key = el.dataset.key, m = has[k]; if (k === "sheet") return;
    try { if (!m.has(key)) m.set(key, OX.api(`/files/office/api/template/${k}/${encodeURIComponent(key)}/`)); const c = (await m.get(key)).content, a = $(".art", el), w = a.clientWidth; a.innerHTML = ""; a.classList.add("real");
      if (k === "doc") OXW.mini(a, c, w); else { const d = document.createElement("div"); a.append(d); const show = (i) => OXS.render(d, c.slides[i % c.slides.length], c, { width: w, plain: true }); show(0); let i = 0, t; el.onmouseenter = () => { t = setInterval(() => show(++i), 900); }; el.onmouseleave = () => { clearInterval(t); i = 0; show(0); }; } } catch (e) { m.delete(key); }
  }
  function draw() {
    $$("[data-k]", host).forEach((b) => b.setAttribute("aria-selected", b.dataset.k === kind)); const w = $(".ox-say input", host); if (w) w.placeholder = S.pen.on ? { doc: "Say what you need: a letter to the landlord about the broken pump…", slides: "Say what you need: ten slides for shop owners on why Wi-Fi brings customers…", sheet: "Say what you need: a letter, a report, a presentation…" }[kind] : "No AI agent can come now";
    const l = S.kinds[kind].filter((t) => !q || (t.name + " " + t.group).toLowerCase().includes(q)), groups = [...new Set(l.map((t) => t.group))];
    $(".ox-groups", host).innerHTML = l.length ? groups.map((g) => `${g ? `<h4>${esc(g)}</h4>` : ""}<div class="ox-tpls">${l.filter((t) => t.group === g).map((t) => `<button class="ox-tpl ${kind}" data-kind="${kind}" data-key="${esc(t.key)}"><div class="art"><i class="bi ${t.icon}"></i></div><div class="n">${esc(t.name)}</div></button>`).join("")}</div>`).join("") : `<p class="text-muted small">No template has “${esc(q)}” in its name.${S.pen.on && kind !== "sheet" ? " Say above what you need, and it is written for you." : ""}</p>`;
    $$(".ox-tpl", host).forEach((b) => { seen.observe(b); b.onclick = async () => { b.disabled = true; try { await go(b.dataset.kind, b.dataset.key); } catch (e) { OX.fail(e); b.disabled = false; } }; });
  }
  shell(); draw();
})();
