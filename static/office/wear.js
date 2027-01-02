/* How a document wears its look (window.OXW): the same rules in the editor, in the pictures of the templates and in the drafts of the pen.
   The box does the same for PDF and Word (apps/office/html.py). */
(function () {
  "use strict";
  const L = window.OXLOOKS || { fonts: [], docs: {}, slides: {} }, OXW = (window.OXW = {}), esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const KIND = {}; L.fonts.forEach(([, l]) => l.forEach(([n, k]) => (KIND[n.toLowerCase()] = [n, k])));
  const REST = { sans: 'system-ui,"Segoe UI",Arial,sans-serif', serif: 'Georgia,"Times New Roman",serif', display: 'system-ui,Arial,sans-serif', hand: 'cursive', mono: 'Consolas,monospace' };
  OXW.LOOKS = L.docs; OXW.FONTS = L.fonts;
  OXW.canon = (v) => { const n = String(v || "").split(",")[0].replace(/["']/g, "").trim(), k = KIND[n.toLowerCase()]; return k ? k[0] : n; };
  OXW.stack = (n) => { const k = KIND[String(n || "").toLowerCase()]; return k ? `"${k[0]}",${REST[k[1]]}` : `"${String(n).replace(/["\\]/g, "")}",${REST.sans}`; };
  const ch = (c, i) => parseInt(c.slice(i, i + 2), 16), dark = (c) => (ch(c, 1) * 299 + ch(c, 3) * 587 + ch(c, 5) * 114) / 1000 < 140;
  const tint = (c, k) => "#" + [1, 3, 5].map((i) => Math.round(ch(c, i) * k + 255 * (1 - k)).toString(16).padStart(2, "0")).join("");
  OXW.named = (k) => (L.docs[k] ? Object.assign({ of: k }, L.docs[k], { name: undefined, say: undefined }) : null);
  OXW.wear = function (el, look) {
    const s = el.style, V = { "--hf": "", "--bf": "", "--acc": "", "--ink": "", "--txt": "", "--on": "", "--soft": "", "--z": "", "--lh": "", "--gap": "", "--hw": "" };
    if (look && look.accent) Object.assign(V, { "--hf": OXW.stack(look.head), "--bf": OXW.stack(look.body), "--acc": look.accent, "--ink": look.ink, "--txt": look.text, "--on": dark(look.accent) ? "#ffffff" : "#111111", "--soft": tint(look.accent, 0.1),
      "--z": look.size + "pt", "--lh": look.line, "--gap": look.gap + "pt", "--hw": look.w || 700 });
    for (const k in V) V[k] === "" ? s.removeProperty(k) : s.setProperty(k, V[k]);
    el.classList.toggle("worn", !!(look && look.accent));
    ["title", "h2", "table"].forEach((k) => { if (look && look.accent) el.dataset[k] = look[k]; else delete el.dataset[k]; });
  };
  // the first page of a document, small; content comes from the box and was made safe there
  OXW.mini = function (host, content, width) {
    const p = content.page || {}, land = p.orient === "landscape", MM = 96 / 25.4, W = (land ? 297 : 210) * MM, H = (land ? 210 : 297) * MM, k = width / W, m = (+p.margin || 20) * MM;
    host.innerHTML = `<div class="xd-mini" style="width:${width}px;height:${Math.round(H * k)}px"><div class="xd-body" style="width:${W}px;height:${H}px;min-height:0;padding:${m}px;transform:scale(${k})"></div></div>`;
    const b = host.querySelector(".xd-body"); b.innerHTML = content.html || ""; OXW.wear(b, content.look); return b;
  };
  OXW.fontMenu = (cur, blank) => `<option value="">${blank || "Font of the look"}</option>` + L.fonts.map(([g, l]) => `<optgroup label="${esc(g)}">${l.map(([n]) => `<option value="${esc(n)}" style="font-family:${esc(OXW.stack(n))}" ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>`).join("");
  OXW.tint = tint; OXW.dark = dark; OXW.esc = esc;
})();
