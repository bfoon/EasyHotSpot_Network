/* The newspaper: the reporter, waiting for the press, and reading aloud */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s), c = $("#npE"), L = window.Easy ? Easy.C : {};
  if (c) { const e = new EasyFur(c, { fur: L.fur, shape: L.shape, wear: "glasses", size: c.dataset.paper ? .72 : .9 }); e.mood(c.dataset.mood); if (c.dataset.paper) e.paper = true; e.start(); }
  const w = $("#npWait"); if (w) (async () => { for (let i = 0; i < 200; i++) { await new Promise((r) => setTimeout(r, 1500)); try { const d = await (await fetch(w.dataset.url)).json(); if (d.state !== "printing") return location.reload(); } catch (e) { /* again */ } } })();
  const b = $("#npRead"); if (!b) return; let on = 0; if (!window.Easy) { b.hidden = true; return; }
  b.addEventListener("click", async () => {
    if (on) { on = 0; Easy.hush(); return; } const me = on = Date.now(); b.innerHTML = '<i class="bi bi-stop-circle"></i> Stop'; const how = Easy.C.voice === "off" ? "voice" : Easy.C.voice;
    for (const el of [...document.querySelectorAll("#np [data-say]")].slice(0, 16)) { if (on !== me) break; el.classList.add("np-now"); el.scrollIntoView({ block: "center", behavior: "smooth" }); await Easy.say(el.textContent.trim() + (/[.!?]$/.test(el.textContent.trim()) ? "" : "."), { how }); el.classList.remove("np-now"); await new Promise((r) => setTimeout(r, 350)); }
    if (on === me) on = 0; document.querySelectorAll(".np-now").forEach((x) => x.classList.remove("np-now")); b.innerHTML = '<i class="bi bi-volume-up"></i> Read it to me';
  });
})();
