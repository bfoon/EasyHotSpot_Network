/* A visitor of a share link sends a file (file request), or a new version of one. A dropped connection carries on. → true when it arrived */
window.FLSEND = async function (base, f, box, replace, from, dir) {
  "use strict";
  const row = document.createElement("div"), rep = replace ? "&replace=" + replace : "", say = (icon, t) => { row.innerHTML = icon ? `<i class="bi ${icon}"></i> ` : ""; row.appendChild(document.createTextNode(t)); };
  row.className = "small py-1"; say("", f.name + " — starting…"); box.appendChild(row);
  try {
    let r = await fetch(base + "?step=new" + rep, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: f.name, size: f.size, mime: f.type, from: from || "", ...(dir || {}) }) });
    let j = await r.json(); if (!r.ok) throw new Error(j.error || "refused");
    const id = j.id, chunk = j.chunk; let off = 0, tries = 0;
    while (off < f.size) {
      try { r = await fetch(`${base}?id=${id}&offset=${off}${rep}`, { method: "PUT", body: f.slice(off, off + chunk) }); j = await r.json(); if (!r.ok) throw new Error(j.error); off = j.received; tries = 0; say("", `${f.name} — ${Math.round(off * 100 / f.size)}%`); }
      catch (e) { if (++tries > 6) throw e; say("", `${f.name} — connection lost, trying again…`); await new Promise((ok) => setTimeout(ok, 1500 * tries)); try { off = (await (await fetch(`${base}?id=${id}${rep}`)).json()).received || off; } catch (e2) { /* still away */ } }
    }
    if (f.size) { r = await fetch(`${base}?id=${id}&step=finish${rep}`, { method: "POST" }); j = await r.json(); if (!r.ok) throw new Error(j.error); }
    say("bi-check-circle-fill text-success", f.name + " — delivered"); return true;
  } catch (e) { say("bi-x-circle-fill text-danger", `${f.name} — ${e.message || e}`); return false; }
};

/* A whole folder from a visitor: one line for all of it, and a line for each file that did not come. list: [{file, path}] */
window.FLFOLDER = async function (base, list, box, from) {
  "use strict";
  const JUNK = /^(\.DS_Store|Thumbs\.db|ehthumbs\.db|desktop\.ini|\.localized|\._.*|~\$.*|Icon\r)$/i, go = list.filter((x) => !JUNK.test(x.file.name)), batch = [...crypto.getRandomValues(new Uint8Array(12))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const name = (go.find((x) => x.path) || { path: "" }).path.split("/")[0] || "Files", row = document.createElement("div"), txt = document.createElement("div"), bar = document.createElement("progress"); row.className = "py-2"; bar.max = Math.max(1, go.length); bar.value = 0; bar.style.width = "100%"; row.append(txt, bar); box.prepend(row);
  let done = 0, bad = 0; const say = () => { bar.value = done + bad; txt.textContent = done + bad < go.length ? `${name}: ${done} of ${go.length} files` : `${name}: ${done} ${done === 1 ? "file" : "files"} delivered${bad ? `, ${bad} did not come` : ""}`; }; say();
  const next = async () => { for (let x; (x = go.shift_()); ) { const one = document.createElement("div"); if (await window.FLSEND(base, x.file, one, "", from, { path: x.path, batch })) done++; else { bad++; row.append(one); } say(); } };
  let at = 0; go.shift_ = () => go[at++]; await next_first(); await Promise.all([next(), next(), next()]); return !bad;
  async function next_first() { const x = go.shift_(); if (!x) return; const one = document.createElement("div"); if (await window.FLSEND(base, x.file, one, "", from, { path: x.path, batch })) done++; else { bad++; row.append(one); } say(); }   // the first one makes the folder
};
/* What was dropped, with the folders it was in */
window.FLDROPPED = async function (dt) {
  const en = [...(dt.items || [])].filter((i) => i.kind === "file").map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)).filter(Boolean), plain = [...dt.files]; if (!en.length) return plain.map((file) => ({ file, path: "" }));
  const out = [], walk = async (e, path) => { if (e.isFile) return new Promise((ok) => e.file((file) => { out.push({ file, path }); ok(); }, () => ok())); const rd = e.createReader(); for (;;) { const l = await new Promise((ok) => rd.readEntries(ok, () => ok([]))); if (!l.length) break; for (const x of l) await walk(x, path + e.name + "/"); } };
  for (const e of en) await walk(e, ""); return out;
};
