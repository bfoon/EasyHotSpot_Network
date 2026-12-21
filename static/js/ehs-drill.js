/* EasyHotSpot traffic analytics — the drill-down Explorer (templates/analytics/explore.html, ?view=drill).
   One question at a time, as deep as you like: Everything › a country › its vouchers › a voucher's devices › what each
   device used › the internet addresses. Every step is a column; pick a row to open the next one. The data comes from
   /analytics/api/drill (every column in one answer). Needs ehs-analytics.js (EHSA.util, EHSA.area). */
(function () {
  "use strict";
  const A = window.EHSA;
  if (!A || !A.util) return;
  const { esc, B, N, pct, get, V, empty, colours, tip, mix, liveLoad, SLOTS, OTHER } = A.util;
  const ICON = { voucher: "bi-ticket-perforated", device: "bi-phone", country: "bi-globe2", service: "bi-grid-3x3-gap",
    address: "bi-hdd-network" };
  const ONE = { voucher: "Voucher", device: "Device", country: "Country", service: "Service", address: "Internet address" };
  const MANY = { voucher: "vouchers", device: "devices", country: "countries", service: "services", address: "addresses" };
  const LINK = { voucher: "Open the voucher", device: "See it on DHCP leases", address: "Security events for it" };
  const REST = "#e4e1d9";
  const LOW = "#eef6f1", HIGH = "#0b6a42";

  const parse = (s) => String(s || "").split(";").map((p) => { const i = p.indexOf(":");
    return i > 0 ? { dim: p.slice(0, i), key: p.slice(i + 1) } : null; }).filter(Boolean);
  const text = (path) => path.map((p) => `${p.dim}:${p.key}`).join(";");

  A.drill = function (root) {
    const st = { range: root.dataset.range, source: root.dataset.source, path: parse(root.dataset.path),
      by: root.dataset.by || "", mrows: "voucher", mcols: "country" };
    const memory = {};          // the colour each split key got, so a refresh never repaints it
    let last = null, seq = 0, moved = true;
    const cols = V(root, "cols"), tipCols = tip(cols), tipMx = tip(V(root, "matrix"));

    const qs = (extra) => {
      const u = new URLSearchParams({ range: st.range, source: st.source });
      if (st.path.length) u.set("path", text(st.path));
      if (st.by) u.set("by", st.by);
      for (const k in extra || {}) u.set(k, extra[k]);
      return u.toString();
    };
    const matrixDims = () => {
      const used = new Set(st.path.map((p) => p.dim));
      const rows = [st.mrows, "voucher", "device", "service"].find((d) => !used.has(d) && d !== st.mcols);
      const colsD = [st.mcols, "country", "service", "voucher"].find((d) => !used.has(d) && d !== rows);
      return rows && colsD ? `${rows},${colsD}` : "";
    };
    const sync = () => {
      const u = new URLSearchParams(qs({ view: "drill" }));
      history.replaceState(null, "", "?" + u.toString());
      document.querySelectorAll(".ea-bar a[data-range]").forEach((a) => { const x = new URLSearchParams(u); x.set("range", a.dataset.range); a.href = "?" + x; });
    };
    const go = (path, by) => { st.path = path; st.by = by || ""; moved = true; sync(); load(); };

    async function load(quiet) {
      const my = ++seq;
      root.classList.add("busy");
      try {
        const d = await get("/analytics/api/drill?" + qs({ matrix: matrixDims() }));
        if (my !== seq) return;
        last = d; draw(d);
      } catch (e) {
        if (!quiet) cols.innerHTML = `<div class="ea-empty"><i class="bi bi-exclamation-triangle"></i> Could not read the traffic just now — it tries again by itself.</div>`;
      } finally { if (my === seq) root.classList.remove("busy"); }
    }

    /* ---------------------------------------------------------------- where you are */
    function trail(d) {
      const box = V(root, "trail");
      const crumbs = d.crumbs.map((c, i) => `<span class="ed-crumb${i === d.crumbs.length - 1 ? " on" : ""}" data-dim="${esc(c.dim)}">
          <button type="button" data-up="${i + 1}" title="Back to ${esc(c.label)}"><i class="bi ${ICON[c.dim]}"></i>${c.flag ? `<span class="ea-flag">${c.flag}</span>` : ""}<b>${esc(c.label)}</b><small>${esc(ONE[c.dim])}</small></button>
          <button type="button" class="x" data-drop="${i}" title="Leave out this step (keep the others)" aria-label="Leave out ${esc(c.label)}"><i class="bi bi-x"></i></button></span>`);
      box.innerHTML = `<span class="ed-crumb root${d.crumbs.length ? "" : " on"}"><button type="button" data-up="0"><i class="bi bi-globe2"></i><b>Everything</b></button></span>`
        + crumbs.map((c) => `<i class="bi bi-chevron-right ed-sep"></i>${c}`).join("");
    }

    /* ---------------------------------------------------------------- the step you are on */
    function focus(d) {
      const f = d.focus || { total: {}, parts: {} }, t = f.total || {};
      V(root, "sentence").textContent = f.sentence || "";
      const kp = [`<div class="ed-kpi big"><small>Traffic</small><b>${B(t.bytes)}</b>${t.down || t.up ? `<span>↓ ${B(t.down)} · ↑ ${B(t.up)}</span>` : `<span>${N(t.flows)} connections</span>`}</div>`];
      ["voucher", "device", "country", "service"].forEach((dim) => {
        const p = (f.parts || {})[dim];
        if (!p) return;
        const top = (p.top || []).find((x) => !x.small);
        kp.push(`<button type="button" class="ed-kpi" data-split="${dim}" title="Split this by ${MANY[dim]}">
          <small><i class="bi ${ICON[dim]}"></i> ${MANY[dim]}</small><b>${N(p.count)}</b>
          <span>${top ? `${top.flag ? top.flag + " " : ""}${esc(top.label)} ${pct(top.share)}` : "—"}</span></button>`);
      });
      V(root, "kpis").innerHTML = kp.join("");
      const links = d.crumbs.filter((c) => c.href).map((c) => `<a class="btn btn-sm ed-link" href="${esc(c.href)}"><i class="bi ${ICON[c.dim]}"></i> ${esc(LINK[c.dim] || "Open")}${c.dim === "address" ? "" : ` · ${esc(c.label)}`}</a>`);
      if (d.can_block) d.crumbs.filter((c) => c.dim === "country" && /^[A-Z]{2}$/.test(c.key)).forEach((c) =>
        links.push(`<a class="btn btn-sm ed-link block" href="/security/countries/?cc=${c.key}"><i class="bi bi-slash-circle"></i> Block ${esc(c.label)}…</a>`));
      const lastCol = d.columns[d.columns.length - 1];
      if (lastCol) links.push(`<a class="btn btn-sm ed-link" href="/analytics/explore/?${qs({ by: lastCol.by, format: "csv" })}"><i class="bi bi-download"></i> ${esc(lastCol.title)} as CSV</a>`);
      V(root, "links").innerHTML = links.join("");
      drawSeries(d);
    }
    const drawSeries = (d) => {
      const name = d.crumbs.length ? d.crumbs[d.crumbs.length - 1].label : "All traffic";
      A.area(V(root, "series"), { step: d.series.step, points: d.series.points.map((p) => [p[0], 0, 0, p[1]]) },
        { single: true, name, height: 190, empty: "Nothing here in this period." });
    };

    /* ---------------------------------------------------------------- the columns */
    function paint(col) {
      if (!col.mix_dim) return {};
      const id = `${col.path}|${col.by}|${col.mix_dim}`, weight = {};
      col.items.forEach((it) => it.mix.forEach((m) => { if (m.key !== "*") weight[m.key] = (weight[m.key] || 0) + m.share * it.bytes; }));
      const keys = Object.keys(weight).sort((a, b) => weight[b] - weight[a]);
      const had = memory[id] || {}, out = {}, used = new Set();
      keys.forEach((k) => { if (had[k] && had[k] !== OTHER) { out[k] = had[k]; used.add(had[k]); } });
      const fresh = colours(keys.filter((k) => !out[k]));   // fixed order, never cycled: the 7th split key is "Other"
      keys.forEach((k) => { if (out[k]) return; const c = fresh[k] !== OTHER && !used.has(fresh[k]) ? fresh[k] : SLOTS.find((s) => !used.has(s)) || OTHER;
        out[k] = c; if (c !== OTHER) used.add(c); });
      memory[id] = out;
      return out;
    }
    function column(col, i, d) {
      const pal = paint(col), label = {};
      col.items.forEach((it) => it.mix.forEach((m) => (label[m.key] = { label: m.label, flag: m.flag })));
      const max = Math.max(1, ...col.items.map((x) => x.bytes));
      const picked = col.pick, deepest = i === d.columns.length - 1;
      const rows = col.items.map((it) => {
        const segs = it.mix.map((m) => `<span style="width:${m.share}%;background:${m.key === "*" ? REST : pal[m.key] || OTHER}" data-seg="${esc((m.flag ? m.flag + " " : "") + m.label)}|${m.share}"></span>`).join("");
        const restShare = Math.max(0, 100 - it.mix.reduce((a, m) => a + m.share, 0));
        return `<button type="button" role="treeitem" class="ed-row${it.key === picked ? " on" : ""}${it.small ? " small" : ""}" data-col="${i}" data-key="${esc(it.key)}"
            ${it.small ? `disabled title="${esc(it.sub)}"` : `aria-selected="${it.key === picked}"`}>
          <span class="nm">${it.flag ? `<span class="ea-flag">${it.flag}</span>` : `<i class="bi ${ICON[col.by]} ic"></i>`}<b>${esc(it.label)}</b>${it.sub && it.sub !== it.label ? `<small>${esc(it.sub)}</small>` : ""}</span>
          <span class="v">${B(it.bytes)}<small>${pct(it.share)}</small></span>
          <span class="ed-bar"><span style="width:${Math.max(1.5, it.bytes / max * 100).toFixed(1)}%"></span></span>
          ${col.mix_dim && it.mix.length ? `<span class="ed-mix" aria-hidden="true">${segs}${restShare > 0.5 ? `<span style="width:${restShare}%;background:${REST}" data-seg="Others|${restShare.toFixed(1)}"></span>` : ""}</span>` : ""}
          ${it.small || !col.dims.length || col.by === "address" ? "" : `<i class="bi bi-chevron-right go"></i>`}
        </button>`;
      }).join("");
      const legendKeys = Object.keys(pal).filter((k) => pal[k] !== OTHER).slice(0, 6);
      const legend = col.mix_dim && legendKeys.length ? `<footer class="ed-legend"><span class="t">Bars split by ${MANY[col.mix_dim]}:</span>${legendKeys.map((k) =>
        `<span><i style="background:${pal[k]}"></i>${label[k] && label[k].flag ? label[k].flag + " " : ""}${esc(label[k] ? label[k].label : k)}</span>`).join("")}${
        Object.values(pal).includes(OTHER) || col.items.some((x) => x.mix.some((m) => m.key === "*")) ? `<span><i style="background:${OTHER}"></i>others</span>` : ""}</footer>` : "";
      const options = col.dims.map((x) => `<option value="${x.key}"${x.key === col.by ? " selected" : ""}>${esc(x.label)}</option>`).join("");
      return `<section class="ed-col${deepest ? " deepest" : ""}" data-i="${i}" aria-label="${esc(col.title)}">
        <header><i class="bi ${ICON[col.by]}"></i>
          <select class="form-select form-select-sm" data-dim="${i}" aria-label="Show">${options}</select>
          <span class="tot">${B(col.total.bytes)}</span></header>
        <div class="ed-list">${rows || `<div class="ea-empty">${i === 0 ? "Nothing counted with who and where yet." : "Nothing below this."}</div>`}</div>
        ${col.rest ? `<div class="ed-more">+ ${B(col.rest)} in smaller ones <a href="/analytics/explore/?${qs({ path: col.path, by: col.by, format: "csv" })}">all in CSV</a></div>` : ""}
        ${legend}</section>`;
    }
    function columns(d) {
      const old = cols.querySelectorAll(".ed-col").length, keep = cols.scrollLeft;
      if (!d.columns.length || (!d.columns[0].items.length && !d.crumbs.length)) {
        cols.innerHTML = `<div class="ea-empty ed-first"><i class="bi bi-hourglass-split"></i> Nothing counted with who and where yet for this period.
          Traffic is now recorded by voucher, device, country and service together — give it a minute or two, or pick a longer period above.</div>`;
        return;
      }
      const deep = d.columns[d.columns.length - 1], nextDim = { country: "vouchers", voucher: "devices", device: "services",
        service: "countries" }[deep.by];
      const ghost = deep && !deep.pick && deep.items.some((x) => !x.small) && deep.by !== "address"
        ? `<section class="ed-col ed-ghost" aria-hidden="true"><i class="bi bi-arrow-left-circle"></i><b>Pick ${{ country: "a country",
            voucher: "a voucher", device: "a device", service: "a service" }[deep.by] || "a row"}</b>
            <p>Its ${nextDim || "details"} open here — then keep going: every step is a filter, as deep as the internet addresses.
            The <i class="bi bi-x"></i> on a step above leaves just that one out.</p></section>` : "";
      cols.innerHTML = d.columns.map((c, i) => column(c, i, d)).join("") + ghost
        + (d.crumbs.length && d.crumbs[d.crumbs.length - 1].dim === "address" ? `<section class="ed-col ed-end"><i class="bi bi-flag"></i><b>The bottom</b><p>One device and one internet address: there is nothing finer. Its security events are a click away above.</p></section>` : "");
      if (moved) {
        cols.querySelectorAll(".ed-col").forEach((c, i) => { if (i >= old - 1) c.classList.add("new"); });
        requestAnimationFrame(() => cols.scrollTo({ left: cols.scrollWidth, behavior: old ? "smooth" : "auto" }));
      } else cols.scrollLeft = keep;
      moved = false;
    }

    /* ---------------------------------------------------------------- who × where */
    function matrix(d) {
      const box = V(root, "matrix"), m = d.matrix;
      const md = matrixDims();
      box.closest(".ed-matrix-card").hidden = !md;      // every dimension is already a step: nothing left to cross
      if (!md) return;
      const [rd, cd] = md.split(",");
      root.querySelectorAll("[data-v=mrows] [data-m]").forEach((b) => { b.classList.toggle("on", b.dataset.m === rd); b.disabled = st.path.some((p) => p.dim === b.dataset.m); });
      root.querySelectorAll("[data-v=mcols] [data-m]").forEach((b) => { b.classList.toggle("on", b.dataset.m === cd); b.disabled = st.path.some((p) => p.dim === b.dataset.m); });
      if (!m || !m.rows.length) return empty(box, "Nothing to cross here.");
      const max = Math.max(1, ...m.cells.flatMap((r) => r.slice(0, -1)));
      const head = `<div class="h corner">${esc(MANY[m.rows_dim])} ↓ · ${esc(MANY[m.cols_dim])} →</div>` + m.cols.map((c) =>
        `<div class="h" title="${esc(c.label)} · ${B(c.bytes)}">${c.flag ? `<span class="ea-flag">${c.flag}</span>` : ""}<span>${esc(c.label)}</span></div>`).join("") + `<div class="h rest">Rest</div>`;
      const body = m.rows.map((r, ri) => `<button type="button" class="rh" data-mr="${ri}" title="Drill into ${esc(r.label)}">${r.flag ? `<span class="ea-flag">${r.flag}</span>` : ""}<b>${esc(r.label)}</b><small>${B(r.bytes)}</small></button>`
        + m.cells[ri].map((v, ci) => {
          if (ci === m.cols.length) return `<div class="c rest" data-tip="${esc(r.label)}|elsewhere|${v}">${v ? B(v) : ""}</div>`;
          const t = v ? Math.sqrt(v / max) : 0, bg = v ? mix(LOW, HIGH, t) : "transparent";
          return `<button type="button" class="c${v ? "" : " zero"}" style="background:${bg};color:${t > 0.55 ? "#fff" : "#1f2621"}" data-mr="${ri}" data-mc="${ci}"
            data-tip="${esc(r.label)}|${esc((m.cols[ci].flag ? m.cols[ci].flag + " " : "") + m.cols[ci].label)}|${v}" ${v ? "" : "disabled"}
            aria-label="${esc(r.label)} with ${esc(m.cols[ci].label)}: ${B(v)}">${v ? B(v) : ""}</button>`;
        }).join("")).join("");
      box.innerHTML = `<div class="ed-mx" style="grid-template-columns:minmax(150px,1.6fr) repeat(${m.cols.length}, minmax(64px,1fr)) minmax(56px,.8fr)">${head}${body}</div>`;
      box._m = m;
    }

    function draw(d) { trail(d); focus(d); columns(d); matrix(d); }

    /* ---------------------------------------------------------------- clicks and keys */
    root.addEventListener("click", (e) => {
      const up = e.target.closest("[data-up]"), drop = e.target.closest("[data-drop]");
      if (drop) return go(st.path.filter((_, i) => i !== +drop.dataset.drop));
      if (up) return go(st.path.slice(0, +up.dataset.up));
      const row = e.target.closest(".ed-row");
      if (row && !row.disabled && last) {
        const i = +row.dataset.col, col = last.columns[i];
        if (!col) return;
        if (col.pick === row.dataset.key) return go(st.path.slice(0, i), col.by);       // second click: close it again
        return go([...st.path.slice(0, i), { dim: col.by, key: row.dataset.key }]);
      }
      const split = e.target.closest("[data-split]");
      if (split) return go(st.path, split.dataset.split);
      const mb = e.target.closest("[data-v=mrows] [data-m], [data-v=mcols] [data-m]");
      if (mb) { if (mb.closest("[data-v=mrows]")) st.mrows = mb.dataset.m; else st.mcols = mb.dataset.m;
        if (st.mrows === st.mcols) { if (mb.closest("[data-v=mrows]")) st.mcols = st.mrows === "country" ? "service" : "country"; else st.mrows = st.mcols === "voucher" ? "device" : "voucher"; }
        return load(); }
      const cell = e.target.closest("[data-mr]"), m = V(root, "matrix")._m;
      if (cell && m && !cell.disabled) {
        const add = [{ dim: m.rows_dim, key: m.rows[+cell.dataset.mr].key }];
        if (cell.dataset.mc !== undefined) add.push({ dim: m.cols_dim, key: m.cols[+cell.dataset.mc].key });
        return go([...st.path, ...add.filter((a) => a.key !== "*")]);
      }
    });
    root.addEventListener("change", (e) => {
      const sel = e.target.closest("select[data-dim]");
      if (sel) go(st.path.slice(0, +sel.dataset.dim), sel.value);
    });
    cols.addEventListener("mousemove", (e) => {
      const s = e.target.closest("[data-seg]");
      if (!s) return tipCols.hide();
      const [name, share] = s.dataset.seg.split("|");
      tipCols.show(`${esc(name)} <b>${pct(+share)}</b>`, e);
    });
    cols.addEventListener("mouseleave", () => tipCols.hide());
    V(root, "matrix").addEventListener("mousemove", (e) => {
      const c = e.target.closest("[data-tip]");
      if (!c) return tipMx.hide();
      const [who, where, v] = c.dataset.tip.split("|");
      tipMx.show(`${esc(who)} · ${esc(where)} <b>${B(+v)}</b>`, e);
    });
    V(root, "matrix").addEventListener("mouseleave", () => tipMx.hide());
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("input, select, textarea, [contenteditable]") || e.altKey || e.ctrlKey || e.metaKey) return;
      if ((e.key === "ArrowLeft" || e.key === "Backspace") && st.path.length) { e.preventDefault(); go(st.path.slice(0, -1)); }
    });

    A.util.onResize(() => last && drawSeries(last));
    sync();
    load();
    liveLoad("analytics", () => load(true), 60, 20);
  };
})();
