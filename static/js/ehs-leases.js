/* DHCP leases page (templates/network/leases.html): find, show only some devices, the address map.
   The lists are live regions (ehs-live.js redraws them every 15 s): the choices live on the wrapper around them
   (a CSS rule hides what is not chosen) and the search marks rows with a class ehs-live keeps, so a refresh never
   undoes what the person picked. */
(function () {
  "use strict";
  const wrap = document.getElementById("ldWrap");
  const rows = () => [...document.querySelectorAll(".lease-row")];
  const box = () => (wrap ? [...wrap.querySelectorAll(".lease-row")] : []);
  const FLAG = { in: "in", out: "out", off: "off", res: "res", soon: "soon", priv: "priv", blk: "blk" };
  const has = (r, f) => f === "all" || (f === "out" ? !r.hasAttribute("data-in") : r.hasAttribute("data-" + FLAG[f]));
  let query = "";

  const words = (r) => {           // what a row says, without its buttons and the network list of its Reserve form
    let t = "";
    r.querySelectorAll(":scope > :not(.ld-act), :scope > td:not(:last-child)").forEach((c) => (t += " " + c.textContent));
    return (t + " " + (r.dataset.ip || "")).toLowerCase();
  };
  window.leaseFind = function (q) {
    query = (q || "").trim().toLowerCase();
    rows().forEach((r) => r.classList.toggle("ehs-live-hide", !!query && words(r).indexOf(query) < 0));
    keep();
    count();
  };
  function keep() {
    const u = new URLSearchParams(location.search);
    query ? u.set("find", query) : u.delete("find");
    if (wrap) { wrap.dataset.f !== "all" ? u.set("show", wrap.dataset.f) : u.delete("show");
      wrap.dataset.net ? u.set("net", wrap.dataset.net) : u.delete("net"); }
    const s = u.toString();
    history.replaceState(null, "", location.pathname + (s ? "?" + s : "") + location.hash);
  }
  function count() {
    if (!wrap) return;
    const net = wrap.dataset.net, list = box().filter((r) => !net || r.dataset.net === net);
    document.querySelectorAll(".ld-chips [data-n]").forEach((b) => (b.textContent = list.filter((r) => has(r, b.dataset.n)).length));
    const shown = list.filter((r) => has(r, wrap.dataset.f) && !r.classList.contains("ehs-live-hide")).length;
    const none = wrap.querySelector(".ld-none");
    if (none) none.hidden = shown > 0 || !box().length;
  }
  function show(f) {
    if (!wrap) return;
    wrap.dataset.f = f in FLAG || f === "all" ? f : "all";
    document.querySelectorAll(".ld-chips [data-f]").forEach((b) => { const on = b.dataset.f === wrap.dataset.f;
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
    keep(); count();
  }
  function net(key) {
    if (!wrap) return;
    wrap.dataset.net = key || "";
    const note = wrap.querySelector(".ld-net-note"), pool = key && document.querySelector(`.ld-pool[data-key="${CSS.escape(key)}"] h3`);
    if (note) { note.hidden = !key; const v = note.querySelector("[data-v=net]"); if (v && pool) v.textContent = pool.firstChild.textContent.trim(); }
    document.querySelectorAll(".ld-pool").forEach((p) => p.classList.toggle("ehs-live-on", !!key && p.dataset.key === key));
    keep(); count();
  }

  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.ld-more[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
    const chip = e.target.closest(".ld-chips [data-f]");
    if (chip) return show(chip.dataset.f);
    const n = e.target.closest("[data-net]:not(.lease-row)");
    if (n && n.tagName === "BUTTON") { net(n.dataset.net === (wrap && wrap.dataset.net) ? "" : n.dataset.net);
      if (n.dataset.net && wrap) wrap.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
    if (e.target.closest("[data-clear]")) { const q = document.getElementById("leaseQ"); if (q) q.value = "";
      show("all"); net(""); return leaseFind(""); }
    const cell = e.target.closest(".ld-map .c");
    if (cell && !cell.classList.contains("st-free")) {           // a square of the map: that device in the list
      const ip = cell.dataset.ip, r = rows().find((x) => x.dataset.ip === ip || (x.querySelector(".mono") || {}).textContent === ip);
      if (!r) return;
      show("all"); net("");
      const q = document.getElementById("leaseQ"); if (q) q.value = ""; leaseFind("");
      r.scrollIntoView({ behavior: "smooth", block: "center" });
      r.classList.add("ehs-live-hit"); setTimeout(() => r.classList.remove("ehs-live-hit"), 2200);
    }
  });

  const u = new URLSearchParams(location.search);
  if (u.get("show")) show(u.get("show"));
  if (u.get("net")) net(u.get("net"));
  const q = document.getElementById("leaseQ");
  leaseFind(q ? q.value : "");
  document.addEventListener("ehs:live", () => { leaseFind(query); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.querySelectorAll("details.ld-more[open]").forEach((d) => (d.open = false)); });
})();
