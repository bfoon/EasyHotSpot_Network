/* Easy in Docs, Sheets, Slides, the PDF tools and the Planner: what he may do with the open editor. The panel is beside.js,
   the box beside a selection quick.js with quick-tools.js. */
(function () {
  "use strict";
  const slot = document.getElementById("oxEasy"); if (!slot || !window.EASY || !window.OX) return;
  if (window.OXPDF) { slot.appendChild(EASY.button(() => OXPDF.file, {}, "btn btn-sm btn-light")); return; }
  if (window.OXPLAN) {
    const P = window.OXPLAN, it = { id: "plan-" + P.plan.id, name: P.plan.name, kind: "plan" };
    const host = { editor: true, area: document.body, mark: () => { const t = tools && P.picked.size ? tools.target() : null; return t ? { at: t.at, text: t.text } : null; }, jump: (ref) => { const m = /^T(\d+)/.exec(ref), t = m && P.order()[+m[1] - 1]; if (!t) return false; P.light([t.id]); P.open(t); return true; }, changed: () => P.reload() };
    const tools = window.EASYTOOLS && EASYTOOLS.plan(); slot.appendChild(EASY.button(it, host, "btn btn-sm btn-light")); if (tools) EASYQUICK.use(it, host, tools); return;
  }
  const B = OX.boot(), doc = window.OXDOC, sheet = window.OXSHEET, deck = window.OXSLIDES, app = doc || sheet || deck; if (!app || !B.file) return;
  const file = { id: B.file.id, name: B.file.name, kind: B.file.kind };
  const colOf = (s) => s.split("").reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0) - 1;
  const quote = (n) => (/^[A-Za-z_][\w.]*$/.test(n) ? n : "'" + n.replace(/'/g, "''") + "'");
  const host = {
    editor: true, area: doc ? doc.body : document.body, flush: app.flush,
    mark: () => {
      if (doc) return EASY.marked(doc.body);
      if (sheet) { const w = sheet.where(); return w.many ? { at: `${quote(w.sheet)}!${w.range}`, text: "" } : null; }
      const m = EASY.marked(document.getElementById("xpStage")); return m ? Object.assign(m, { at: "S" + (deck.cur + 1) }) : null;
    },
    jump: (ref, text) => {
      if (sheet) { const m = /^(?:(?:'((?:[^']|'')+)'|([^!]+))!)?\$?([A-Z]{1,3})\$?(\d+)/.exec(ref); return !!m && sheet.go((m[1] || m[2] || "").replace(/''/g, "'"), colOf(m[3]), +m[4] - 1); }
      if (deck) { const m = /^S(\d+)/.exec(ref); if (!m || +m[1] > deck.deck.slides.length) return false; deck.go(+m[1] - 1); return true; }
      return !!text && EASY.show(doc.body, text);
    },
    changed: async () => { const d = await OX.api(`/files/office/api/${file.id}/`); app.load(d.content, d.file.rev); },
  };
  slot.appendChild(EASY.button(file, host, "btn btn-sm btn-light"));
  if (window.EASYTOOLS) EASYQUICK.use(file, host, sheet ? EASYTOOLS.sheet() : doc ? EASYTOOLS.doc() : EASYTOOLS.slides());
  if (new URLSearchParams(location.search).get("easy") || EASY.wanted()) EASY.open(file, host);
})();
