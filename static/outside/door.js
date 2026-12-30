/* The door, seen from outside. The one-time link carries its secret after #, so no server on the way writes it down. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id), next = document.body.dataset.next || "/", key = (location.hash.match(/^#k=([\w-]{20,80})$/) || [])[1];
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  const fur = window.EasyFur ? new window.EasyFur($("easy"), { fur: "mint", shape: "fluffy", wear: "none", size: .66 }) : null;
  if (fur) { fur.start(); if (key) { fur.mood("happy"); fur.act("wave"); } else fur.sleep(true); addEventListener("pointermove", (e) => fur.look(e.pageX, e.pageY)); document.addEventListener("focusin", () => { if (fur.asleep) { fur.sleep(false); fur.mood("calm"); } }); }
  const show = (id) => ["ways", "link", "wait"].forEach((x) => { $(x).hidden = x !== id; });
  const csrf = () => document.querySelector("[name=csrfmiddlewaretoken]").value;
  async function ask(what, data) {
    let r; try { r = await fetch(`/outside/door/${what}/`, { method: "POST", headers: { "X-CSRFToken": csrf(), Accept: "application/json" }, body: new URLSearchParams(data || {}) }); } catch (_) { throw new Error("The box does not answer at the moment."); }
    const j = await r.json().catch(() => ({ error: "The box does not answer at the moment." })); if (!r.ok) throw new Error(j.error); return j;
  }
  const bad = (e) => { $("err").textContent = e.message; if (fur) { fur.sleep(false); fur.mood("worried"); fur.act("shake"); } };
  const inside = () => { $("err").textContent = ""; $("card").classList.add("in"); if (fur) { fur.mood("proud"); fur.act("cheer"); } setTimeout(() => { location.replace(next); }, 900); };
  const on = (id, f) => { const el = $(id); if (el) el.onsubmit = async (e) => { e.preventDefault(); const b = el.querySelector("button"); b.disabled = true; $("err").textContent = ""; try { await f(new FormData(el)); } catch (x) { bad(x); } b.disabled = false; }; };
  if (key) show("link");
  on("fLink", async (d) => { d.set("secret", key); try { await ask("link", d); inside(); } catch (e) { show("ways"); throw e; } });
  on("fSpare", async (d) => { if (!String(d.get("secret")).trim()) return $("sp").focus(); await ask("spare", d); inside(); });
  on("fKnock", async (d) => {
    const j = await ask("knock", d), end = Date.now() + j.seconds * 1000; $("num").textContent = j.number; show("wait"); if (fur) { fur.sleep(false); fur.mood("listen"); fur.act("hop"); }
    const over = (t) => { show("ways"); bad(new Error(t)); };
    const look = async () => { $("bar").style.width = `${Math.max(0, (end - Date.now()) / j.seconds / 10)}%`; let s; try { s = await ask("wait"); } catch (_) { s = { state: "waiting" }; } if (s.in) return inside(); if (s.state === "no") return over("Nobody let you in."); if (s.state !== "waiting" || Date.now() > end + 4000) return over("Nobody came to the door. Try again later."); setTimeout(look, 2500); }; look();
  });
})();
