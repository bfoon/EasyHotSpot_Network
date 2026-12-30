/* File server rooms: a window is a switch. */
(() => {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), all = [...document.querySelectorAll(".rm-r")], say = (t) => { $("#rmT").textContent = t; };
  const fur = window.EasyFur ? new window.EasyFur($("#rmE"), { fur: "mint", shape: "fluffy", wear: "none", size: .5 }) : null; if (fur) { fur.start(); fur.mood("happy"); $("#rm").addEventListener("pointermove", (e) => fur.look(e.pageX, e.pageY)); }
  const WORD = { on: "Open", admins: "Admins only", off: "Off" };
  function draw() { let n = 0; for (const r of all) { const s = r.dataset.state; if (s !== "off") n++; $(".rm-s b", r).textContent = WORD[s]; $(".rm-w", r).setAttribute("aria-checked", String(s !== "off")); $(".rm-a", r).hidden = s === "off"; $(".rm-a", r).textContent = s === "admins" ? "Open to everyone" : "Admins only"; } $("#rmN").textContent = `${n} of ${all.length} rooms open`; }
  async function set(r, state) {
    const need = r.dataset.needs && all.find((x) => x.dataset.key === r.dataset.needs); if (state !== "off" && need && need.dataset.state === "off") { if (fur) { fur.mood("think"); fur.act("shake"); } return say(`${r.dataset.label} needs ${r.dataset.needsLabel}. Switch that on first.`); }
    r.classList.add("busy");
    try {
      const res = await fetch("/files/rooms/", { method: "POST", headers: { "X-CSRFToken": (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || $("[name=csrfmiddlewaretoken]").value, Accept: "application/json" }, body: new URLSearchParams({ key: r.dataset.key, state }) }), j = await res.json(); if (!res.ok) throw new Error(j.error);
      for (const x of all) x.dataset.state = j.states[x.dataset.key]; draw(); const l = r.dataset.label;
      if (state === "off") { if (fur) { fur.mood("calm"); fur.act("nod"); } say(`${l} is off, and its pages are gone from the menu. ${r.dataset.stops}`.trim()); } else { if (fur) { fur.mood("happy"); fur.act(state === "on" ? "hop" : "nod"); } say(state === "on" ? `${l} is open to everyone again.` : `${l} is open to administrators only. Try it in peace, then open it to everyone.`); }
    } catch (_) { say("The box did not answer. Nothing was changed."); if (fur) fur.mood("worried"); } r.classList.remove("busy");
  }
  for (const r of all) { $(".rm-w", r).onclick = () => set(r, r.dataset.state === "off" ? "on" : "off"); $(".rm-a", r).onclick = () => set(r, r.dataset.state === "admins" ? "on" : "admins"); } draw();
})();
