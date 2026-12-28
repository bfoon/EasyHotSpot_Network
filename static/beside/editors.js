/* Easy in Docs, Sheets, Slides and the PDF tools: what he may do with the open editor (the panel itself is beside.js) */
(function () {
  "use strict";
  const slot = document.getElementById("oxEasy"); if (!slot || !window.EASY || !window.OX) return;
  if (window.OXPDF) { slot.appendChild(EASY.button(() => OXPDF.file, {}, "btn btn-sm btn-light")); return; }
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
  if (new URLSearchParams(location.search).get("easy") || EASY.wanted()) EASY.open(file, host);
})();
