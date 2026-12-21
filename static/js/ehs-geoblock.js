/* Shield › Country blocking (templates/security/countries.html): the world map — shaded by knocks or by the
   customers' traffic, blocked countries in their colours — and the side panel for the country picked on it
   (/security/countries/panel/?cc=…: what blocking it would have done, and the form). Needs ehs-analytics.js. */
(function () {
  "use strict";
  const A = window.EHSA;
  const root = document.getElementById("gbMap"), panel = document.getElementById("gbPanel");
  const dataEl = document.getElementById("gb-data");
  if (!A || !A.util || !root || !panel || !dataEl) return;
  const { esc, B, N, mix } = A.util;
  const D = JSON.parse(dataEl.textContent);
  const S = (tag, attrs, parent) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const LAND = "#1d3329";
  // blocked: striped (a closed door, and never mistaken for the shading); watching: an amber outline over the shading
  const STRIPE = { in: ["#e5484d", "gbIn"], out: ["#8e6cf0", "gbOut"], both: ["#b4232f", "gbBoth"] };
  const HEAT = { knocks: "#ff8f7d", bytes: "#3ddc84" };
  const SAYS = { in: "its knocks are blocked", out: "customers may not go there", both: "knocks and customers blocked",
    watch: "watching (nothing blocked)", only: "may not knock (only some countries may)" };
  let shade = "knocks", m = null, picked = D.pick || "";
  const tipEl = root.querySelector(".gb-tip");

  const state = (cc) => {
    const b = D.blocks[cc];
    if (b) return b.watch ? "watch" : b.in && b.out ? "both" : b.in ? "in" : "out";
    if (D.only && D.only.length && !D.only.includes(cc) && !D.paused) return "only";
    return "";
  };

  function paint() {
    if (!m) return;
    const max = Math.max(1, ...Object.values(D.world).map((c) => c[shade] || 0));
    m.land.forEach((p, cc) => {
      const s = state(cc), v = (D.world[cc] || {})[shade] || 0;
      let fill = v ? mix(LAND, HEAT[shade], 0.22 + 0.78 * Math.sqrt(v / max)) : LAND;
      if (STRIPE[s]) fill = `url(#${STRIPE[s][1]})`;
      else if (s === "only") fill = "url(#gbHatch)";
      p.style.fill = fill;
      p.classList.toggle("gb-only", s === "only");
      p.classList.toggle("gb-watch", s === "watch");
      p.classList.toggle("gb-pick", cc === picked);
    });
    const pk = picked && m.land.get(picked);
    if (pk) pk.parentNode.appendChild(pk);                        // the picked country on top: its outline shows
  }

  async function draw() {
    let Wd;
    try { Wd = await A.util.world(root.dataset.world); } catch (e) { return; }
    m = A.util.baseMap(root, Wd, "World map: click a country to block it");
    const defs = m.svg.querySelector("defs") || S("defs", {}, m.svg);
    const stripes = (id, base, line, w) => {
      const pat = S("pattern", { id, width: 5, height: 5, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
      S("rect", { width: 5, height: 5, fill: base }, pat);
      S("line", { x1: 0, y1: 0, x2: 0, y2: 5, stroke: line, "stroke-width": w }, pat);
    };
    stripes("gbHatch", "#3a1f22", "#e5484d", 1.6);                // may not knock (only some countries may)
    Object.values(STRIPE).forEach(([c, id]) => stripes(id, c, "rgba(255,255,255,.45)", 1.2));
    ramp();
    if (D.homexy) A.util.homeMark(m, D.homexy);
    paint();
  }

  function ramp() {
    const r = root.querySelector("[data-ramp]"), w = root.querySelector("[data-ramp-what]");
    if (r) r.style.background = `linear-gradient(90deg, ${mix(LAND, HEAT[shade], 0.22)}, ${HEAT[shade]})`;
    if (w) w.textContent = shade === "knocks" ? "knocks" : "customers' traffic";
  }

  // ---------------------------------------------------------------- the tooltip
  root.addEventListener("mousemove", (e) => {
    const p = e.target.closest && e.target.closest(".land");
    if (!p || !tipEl) { if (tipEl) tipEl.hidden = true; return; }
    const cc = p.dataset.cc, n = D.names[cc] || [cc, ""], c = D.world[cc] || {}, s = state(cc);
    tipEl.innerHTML = `<b>${n[1]} ${esc(n[0])}</b>${s ? `<em class="s-${s}">${SAYS[s]}</em>` : ""}
      <span>${N(c.knocks || 0)} knocks · ${N(c.attacks || 0)} attacks</span><span>customers: ${B(c.bytes || 0)}</span>
      ${cc === D.home ? "<span>the box's own country</span>" : ""}<small>last 7 days · click to ${s && s !== "only" ? "change" : "block"}</small>`;
    const r = root.getBoundingClientRect();
    tipEl.hidden = false;
    tipEl.style.left = Math.min(r.width - 230, e.clientX - r.left + 14) + "px";
    tipEl.style.top = Math.max(8, e.clientY - r.top - 10) + "px";
  });
  root.addEventListener("mouseleave", () => { if (tipEl) tipEl.hidden = true; });
  root.addEventListener("click", (e) => {
    const p = e.target.closest && e.target.closest(".land");
    if (p && D.names[p.dataset.cc]) pick(p.dataset.cc);
    const sh = e.target.closest && e.target.closest("[data-shade]");
    if (sh) { shade = sh.dataset.shade; root.querySelectorAll("[data-shade]").forEach((b) => b.classList.toggle("on", b === sh)); paint(); ramp(); }
  });

  // ---------------------------------------------------------------- the panel
  async function pick(cc) {
    picked = cc || "";
    paint();
    const u = new URLSearchParams(location.search);
    picked ? u.set("cc", picked) : u.delete("cc");
    history.replaceState(null, "", location.pathname + (u.toString() ? "?" + u : "") + location.hash);
    panel.classList.add("busy");
    try {
      const r = await fetch("/security/countries/panel/" + (picked ? "?cc=" + encodeURIComponent(picked) : ""),
        { credentials: "same-origin", headers: { "x-requested-with": "fetch" } });
      if (r.ok) { panel.innerHTML = await r.text(); wire(); }
    } finally { panel.classList.remove("busy"); }
    if (window.innerWidth < 1100) panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  function wire() {
    const f = panel.querySelector(".gb-form");
    if (!f) return;
    const sync = () => {
      f.classList.toggle("hours", !!f.querySelector("input[name=when][value=hours]:checked"));
      const going = f.querySelector("input[name=going]");
      const who = f.querySelector("select[name=who]");
      if (going && who) who.disabled = !going.checked;
      const btn = f.querySelector("button[value=save]"), watch = f.querySelector("input[name=mode][value=watch]:checked");
      if (btn && !btn.dataset.text) btn.dataset.text = btn.innerHTML;
      if (btn) btn.innerHTML = watch ? '<i class="bi bi-eye"></i> Start watching' : btn.dataset.text;
      if (btn) btn.classList.toggle("btn-warning", !!watch), btn.classList.toggle("btn-danger", !watch);
    };
    f.addEventListener("change", sync);
    sync();
  }
  panel.addEventListener("change", (e) => { const s = e.target.closest("[data-pick]"); if (s && s.value) pick(s.value); });
  panel.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) pick(""); });
  document.addEventListener("click", (e) => {
    const o = e.target.closest("[data-open]");
    if (o) { e.preventDefault(); pick(o.dataset.open); window.scrollTo({ top: 0, behavior: "smooth" }); }
  });

  // ---------------------------------------------------------------- "only these countries may knock"
  const only = document.querySelector("[data-only]"), add = document.querySelector("[data-only-add]");
  if (only && add) {
    add.addEventListener("change", () => {
      const cc = add.value; if (!cc) return;
      if (!only.querySelector(`input[value="${cc}"]`)) {
        const n = D.names[cc] || [cc, ""], chip = document.createElement("span");
        chip.className = "gb-chip";
        chip.innerHTML = `${n[1]} ${esc(n[0])}<input type="hidden" name="only" value="${cc}"><button type="button" aria-label="Remove ${esc(n[0])}" data-drop>×</button>`;
        only.appendChild(chip);
      }
      add.value = "";
    });
    only.addEventListener("click", (e) => { const d = e.target.closest("[data-drop]"); if (d) d.parentNode.remove(); });
  }

  wire();
  draw();
})();
