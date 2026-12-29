/* A visitor of a share link sends a file (file request), or a new version of one. A dropped connection carries on. → true when it arrived */
window.FLSEND = async function (base, f, box, replace, from) {
  "use strict";
  const row = document.createElement("div"), rep = replace ? "&replace=" + replace : "", say = (icon, t) => { row.innerHTML = icon ? `<i class="bi ${icon}"></i> ` : ""; row.appendChild(document.createTextNode(t)); };
  row.className = "small py-1"; say("", f.name + " — starting…"); box.appendChild(row);
  try {
    let r = await fetch(base + "?step=new" + rep, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: f.name, size: f.size, mime: f.type, from: from || "" }) });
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
