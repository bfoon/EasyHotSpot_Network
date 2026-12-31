/* EasyOffice Planner: one plan in five views (board, list, calendar, timeline, charts), a task drawer, quick add
   ("Fix the router @lamin #urgent tomorrow"), and live updates when someone else moves a card. */
(function () {
  "use strict";
  const B = OX.boot(), $ = OX.$, $$ = OX.$$, esc = OX.esc;
  let P = B.plan;
  const me = B.me, API = "/files/planner/api/";
  let view = B.view || localStorage.getItem("pn-view") || "board", q = "", fLabel = null, fPerson = null, fDue = null, openTask = null, calMonth = null, sortBy = "due", busy = 0;
  const body = $("#pnBody");
  const AV = ["#0b7a4b", "#2563eb", "#d97706", "#db2777", "#7c3aed", "#0891b2", "#dc2626", "#475569"];
  const person = (id) => P.members.find((m) => m.id === id);
  const avatar = (id, title) => { const m = person(id) || { name: "?", initials: "?" }; return `<span class="ox-avatar" style="background:${AV[(id || 0) % AV.length]}" title="${esc(title || m.name)}">${esc(m.initials)}</span>`; };
  const label = (id) => (P.labels || []).find((l) => l.id === id);
  const bucket = (id) => P.buckets.find((b) => b.id === id);
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const today = iso(new Date());
  const day = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const nice = (s) => { if (!s) return ""; if (s === today) return "Today"; const d = day(s), t = new Date(); t.setDate(t.getDate() + 1); if (s === iso(t)) return "Tomorrow"; return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }); };
  const dueCls = (t) => (t.done ? "done" : !t.due ? "" : t.due < today ? "late" : t.due === today ? "today" : "");

  // ───────────────────────── server ─────────────────────────
  async function reload() { if (busy) return; try { const d = await OX.api(API + P.id + "/"); P = d.plan; render(); if (openTask) { const t = P.tasks.find((x) => x.id === openTask); if (t) drawerRefresh(t); else closeDrawer(); } } catch (e) { /* offline for a moment */ } }
  async function save(t, patch) {
    busy++;
    try {
      const d = await OX.api(API + "task/" + t.id + "/", patch);
      Object.assign(t, d.task);
      if (d.repeat) { P.tasks.push(d.repeat); OX.toast(`Done. It repeats: next on ${esc(nice(d.repeat.due))}`, "ok"); }
      return d.task;
    } catch (e) { OX.fail(e); reload(); } finally { busy--; }
  }
  async function addTask(bucketId, text, extra) {
    const t = Object.assign(parseQuick(text), extra || {});
    if (!t.title) return;
    busy++;
    try { const d = await OX.api(API + P.id + "/tasks/", Object.assign({ bucket: bucketId }, t)); P.tasks.push(d.task); render(); return d.task; } catch (e) { OX.fail(e); } finally { busy--; }
  }
  async function planPatch(patch) { try { const d = await OX.api(API + P.id + "/", patch); P = d.plan; render(); } catch (e) { OX.fail(e); } }
  async function bucketOp(op, extra) { try { const d = await OX.api(API + P.id + "/buckets/", Object.assign({ op }, extra)); P = d.plan; render(); } catch (e) { OX.fail(e); } }

  // "Fix router @lamin #urgent !! tomorrow" → title, people, labels, priority, due
  function parseQuick(text) {
    let s = " " + text.trim() + " ";
    const out = { assignees: [], labels: [] };
    s = s.replace(/\s@([\w.-]+)/g, (m, n) => { const p = P.members.find((x) => x.username.toLowerCase().startsWith(n.toLowerCase()) || x.name.toLowerCase().split(" ").some((w) => w.startsWith(n.toLowerCase()))); if (p) { out.assignees.push(p.id); return " "; } return m; });
    s = s.replace(/\s#([\w-]+)/g, (m, n) => { const l = (P.labels || []).find((x) => x.name.toLowerCase().startsWith(n.toLowerCase()) || x.id === n.toLowerCase()); if (l) { out.labels.push(l.id); return " "; } return m; });
    s = s.replace(/\s(!{1,3}|!high|!urgent|!low)(?=\s)/i, (m, p) => { out.priority = { "!": 2, "!!": 3, "!!!": 3, "!high": 2, "!urgent": 3, "!low": 0 }[p.toLowerCase()]; return " "; });
    const d = new Date(), set = (x) => { out.due = iso(x); return " "; };
    const days = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
    s = s.replace(/\s(today|tonight)(?=\s)/i, () => set(d))
      .replace(/\s(tomorrow|tmr)(?=\s)/i, () => { const x = new Date(); x.setDate(x.getDate() + 1); return set(x); })
      .replace(/\sin (\d{1,3}) days?(?=\s)/i, (m, n) => { const x = new Date(); x.setDate(x.getDate() + +n); return set(x); })
      .replace(/\snext week(?=\s)/i, () => { const x = new Date(); x.setDate(x.getDate() + 7); return set(x); })
      .replace(/\s(?:on |by )?(mon|tue|wed|thu|fri|sat|sun)[a-z]*(?=\s)/i, (m, w) => { const i = days.findIndex((x) => x.startsWith(w.toLowerCase())); const x = new Date(); x.setDate(x.getDate() + ((i - x.getDay() + 7) % 7 || 7)); return set(x); })
      .replace(/\s(\d{4}-\d{2}-\d{2})(?=\s)/, (m, v) => { out.due = v; return " "; })
      .replace(/\s(\d{1,2})[/.](\d{1,2})(?=\s)/, (m, a, b) => { const x = new Date(d.getFullYear(), +b - 1, +a); if (x < d) x.setFullYear(x.getFullYear() + 1); return set(x); })
      .replace(/\s(\d{1,2}) (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?=\s)/i, (m, a, mo) => { const x = new Date(d.getFullYear(), "janfebmaraprmayjunjulaugsepoctnovdec".indexOf(mo.toLowerCase()) / 3, +a); if (x < d) x.setFullYear(x.getFullYear() + 1); return set(x); });
    out.title = s.replace(/\s+/g, " ").trim();
    if (!out.assignees.length) delete out.assignees; if (!out.labels.length) delete out.labels;
    return out;
  }

  // ───────────────────────── filters ─────────────────────────
  function shown() {
    return P.tasks.filter((t) => (!q || (t.title + " " + t.notes).toLowerCase().includes(q)) && (!fLabel || t.labels.includes(fLabel)) && (!fPerson || t.assignees.includes(fPerson)) &&
      (!fDue || (fDue === "late" ? !t.done && t.due && t.due < today : fDue === "week" ? t.due && t.due >= today && t.due <= iso(new Date(Date.now() + 7 * 864e5)) : fDue === "open" ? !t.done : true)));
  }
  function chips() {
    $("#pnChips").innerHTML = (P.labels || []).map((l) => `<button class="pn-chip ${fLabel === l.id ? "on" : ""}" data-l="${esc(l.id)}"><span class="sw" style="background:${esc(l.color)}"></span>${esc(l.name)}</button>`).join("") +
      `<button class="pn-chip ${fPerson === me.id ? "on" : ""}" data-me><i class="bi bi-person"></i> Mine</button>` +
      [["late", "Late"], ["week", "This week"], ["open", "Not done"]].map(([k, l]) => `<button class="pn-chip ${fDue === k ? "on" : ""}" data-due="${k}">${l}</button>`).join("");
    $$("[data-l]", $("#pnChips")).forEach((b) => (b.onclick = () => { fLabel = fLabel === b.dataset.l ? null : b.dataset.l; render(); }));
    $("[data-me]").onclick = () => { fPerson = fPerson === me.id ? null : me.id; render(); };
    $$("[data-due]").forEach((b) => (b.onclick = () => { fDue = fDue === b.dataset.due ? null : b.dataset.due; render(); }));
    const done = P.tasks.filter((t) => t.done).length, late = P.tasks.filter((t) => !t.done && t.due && t.due < today).length;
    $("#pnStat").innerHTML = `${done} of ${P.tasks.length} done${late ? ` · <b class="text-danger">${late} late</b>` : ""}`;
    $("#pnPeople").innerHTML = P.members.slice(0, 6).map((m) => avatar(m.id)).join("") + `<button class="btn btn-sm btn-light ms-2" id="pnShare"><i class="bi bi-person-plus"></i></button>`;
    $("#pnShare").onclick = members;
  }

  // ───────────────────────── views ─────────────────────────
  function render() {
    $$("#pnViews [data-v]").forEach((b) => b.classList.toggle("on", b.dataset.v === view));
    $("#pnName").value = P.name; $("#pnIcon").style.background = P.color;
    chips();
    ({ board, list, calendar, timeline, charts })[view]();
  }
  function card(t) {
    const cl = t.checklist || [], n = cl.filter((c) => c.done).length;
    return `<div class="pn-card ${t.done ? "done" : ""}" draggable="true" data-t="${t.id}">
      ${t.labels.length ? `<div class="lbls">${t.labels.map((l) => (label(l) ? `<span style="background:${esc(label(l).color)}" title="${esc(label(l).name)}"></span>` : "")).join("")}</div>` : ""}
      <div class="pn-ct">${esc(t.title)}</div>
      <button class="pn-check ck ${t.done ? "on" : ""}" data-ck="${t.id}" title="${t.done ? "Not done" : "Done"}"><i class="bi bi-check-lg"></i></button>
      <div class="meta">${t.priority >= 2 ? `<span class="pn-pri p${t.priority}"><i class="bi bi-flag-fill"></i></span>` : ""}
        ${t.due ? `<span class="pn-due ${dueCls(t)}"><i class="bi bi-calendar-event"></i> ${esc(nice(t.due))}</span>` : ""}
        ${cl.length ? `<span title="Checklist"><i class="bi bi-check2-square"></i> ${n}/${cl.length}</span>` : ""}
        ${t.files.length ? `<span title="Files"><i class="bi bi-paperclip"></i> ${t.files.length}</span>` : ""}
        ${t.comments ? `<span title="Comments"><i class="bi bi-chat"></i> ${t.comments}</span>` : ""}
        ${t.repeat ? `<span title="Repeats ${t.repeat}"><i class="bi bi-arrow-repeat"></i></span>` : ""}
        ${t.notes ? `<span title="Notes"><i class="bi bi-text-left"></i></span>` : ""}
        <span class="ppl">${t.assignees.map((a) => avatar(a)).join("")}</span></div></div>`;
  }
  // several tasks marked at once: Ctrl-click, or pull a frame over them on the board. Easy sits down beside them (quick.js)
  const picked = new Set();
  const marks = () => { $$("[data-t]", body).forEach((c) => c.classList.toggle("picked", picked.has(c.dataset.t))); if (window.EASYQUICK) EASYQUICK.soon(); };
  const pick = (id) => { picked.has(id) ? picked.delete(id) : picked.add(id); marks(); };
  const unpick = () => { if (picked.size) { picked.clear(); marks(); } };
  body.addEventListener("pointerdown", (e) => {
    if (e.button || e.pointerType === "touch" || view !== "board" || e.target.closest(".pn-card,input,button,.pn-colh")) return;
    const x0 = e.clientX, y0 = e.clientY, base = e.ctrlKey || e.shiftKey || e.metaKey ? new Set(picked) : new Set(); let box = null;
    const mv = (m) => {
      if (!box) { if (Math.hypot(m.clientX - x0, m.clientY - y0) < 6) return; box = document.createElement("div"); box.className = "pn-lasso"; document.body.appendChild(box); }
      m.preventDefault(); const l = Math.min(x0, m.clientX), t = Math.min(y0, m.clientY), r = Math.max(x0, m.clientX), b = Math.max(y0, m.clientY); box.style.cssText = `left:${l}px;top:${t}px;width:${r - l}px;height:${b - t}px`;
      picked.clear(); base.forEach((i) => picked.add(i)); $$(".pn-card", body).forEach((c) => { const q = c.getBoundingClientRect(); if (q.left < r && q.right > l && q.top < b && q.bottom > t) picked.add(c.dataset.t); c.classList.toggle("picked", picked.has(c.dataset.t)); });
    };
    const up = () => { document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up); if (box) { box.remove(); marks(); } else if (!base.size) unpick(); };
    document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
  });
  body.addEventListener("mousedown", (e) => { if (view === "board" && !e.target.closest(".pn-card,input,button,.pn-colh")) { e.preventDefault(); if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur(); } });      // pulling a frame marks tasks, not words
  function wireCards(root) {
    $$(".pn-card", root).forEach((c) => {
      c.classList.toggle("picked", picked.has(c.dataset.t));
      c.onclick = (e) => { if (e.target.closest("[data-ck]")) return; if (e.ctrlKey || e.metaKey || e.shiftKey) return pick(c.dataset.t); if (picked.size) return unpick(); drawer(P.tasks.find((t) => t.id === c.dataset.t)); };
    });
    $$("[data-ck]", root).forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); const t = P.tasks.find((x) => x.id === b.dataset.ck); await save(t, { done: !t.done }); render(); if (t.done) OX.toast("Done ✓", "ok", 1400); }));
  }
  function board() {
    const list = shown();
    body.innerHTML = `<div class="pn-board">${P.buckets.map((b) => {
      const ts = list.filter((t) => t.bucket === b.id).sort((x, y) => x.position - y.position);
      return `<section class="pn-col ${b.done ? "done-col" : ""}" data-b="${b.id}"><div class="pn-colh">${b.done ? '<i class="bi bi-check2-circle text-success"></i>' : ""}<span>${esc(b.name)}</span><span class="n">${ts.length}</span><button data-bm="${b.id}"><i class="bi bi-three-dots"></i></button></div>
        <div class="pn-add"><input placeholder="+ Add a task" data-add="${b.id}" title="Tip: @name, #label, !, tomorrow, fri, 20 dec"></div>
        <div class="pn-cards" data-drop="${b.id}">${ts.map(card).join("")}</div></section>`;
    }).join("")}<button class="pn-newcol" id="pnNewCol"><i class="bi bi-plus-lg"></i> Add a bucket</button></div>`;
    wireCards(body);
    $$("[data-add]").forEach((i) => (i.onkeydown = async (e) => { if (e.key === "Enter" && i.value.trim()) { const v = i.value; i.value = ""; await addTask(i.dataset.add, v); const ni = $(`[data-add="${i.dataset.add}"]`); if (ni) ni.focus(); } }));
    $$("[data-bm]").forEach((b) => (b.onclick = () => bucketMenu(b, bucket(b.dataset.bm))));
    $("#pnNewCol").onclick = async () => { const n = await OX.ask("New bucket", "Name", "", { ok: "Add" }); if (n) bucketOp("add", { name: n }); };
    // drag cards between buckets
    let drag = null;
    $$(".pn-card").forEach((c) => {
      c.ondragstart = (e) => { drag = c.dataset.t; c.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/pn", drag); };
      c.ondragend = () => { c.classList.remove("dragging"); $$(".pn-drop").forEach((x) => x.remove()); };
    });
    $$("[data-drop]").forEach((zone) => {
      zone.ondragover = (e) => {
        e.preventDefault(); $$(".pn-drop").forEach((x) => x.remove());
        const after = [...zone.querySelectorAll(".pn-card:not(.dragging)")].find((c) => e.clientY < c.getBoundingClientRect().top + c.offsetHeight / 2);
        const m = document.createElement("div"); m.className = "pn-drop"; after ? zone.insertBefore(m, after) : zone.appendChild(m);
      };
      zone.ondrop = async (e) => {
        e.preventDefault();
        const id = e.dataTransfer.getData("text/pn") || drag, t = P.tasks.find((x) => x.id === id); if (!t) return;
        const marker = $(".pn-drop", zone), cards = [...zone.querySelectorAll(".pn-card:not(.dragging)")];
        const idx = marker ? [...zone.children].filter((x) => x !== marker && !x.classList.contains("dragging")).indexOf(marker.nextElementSibling) : cards.length;
        const before = cards[idx], prev = cards[idx - 1];
        const pos = (n) => (P.tasks.find((x) => x.id === n.dataset.t) || {}).position || 0;
        const p = before && prev ? (pos(before) + pos(prev)) / 2 : before ? pos(before) - 1 : prev ? pos(prev) + 1 : 0;
        $$(".pn-drop").forEach((x) => x.remove());
        const wasDone = t.done;
        t.bucket = zone.dataset.drop; t.position = p; render();
        await save(t, { bucket: zone.dataset.drop, position: p });
        if (!wasDone && t.done) OX.toast(`“${esc(t.title)}” is done 🎉`, "ok");
        render();
      };
    });
  }
  function bucketMenu(anchor, b) {
    OX.menu(anchor, [{ label: "Rename", icon: "bi-pencil", on: async () => { const n = await OX.ask("Rename bucket", "Name", b.name); if (n) bucketOp("rename", { id: b.id, name: n }); } },
      { label: b.done ? "Not a “done” bucket" : "Tasks here are done", icon: "bi-check2-circle", on: () => bucketOp("done", { id: b.id, done: !b.done }) },
      { label: "Move left", icon: "bi-arrow-left", on: () => { const i = P.buckets.indexOf(b); if (i > 0) bucketOp("move", { id: b.id, position: (P.buckets[i - 1].position + (P.buckets[i - 2] ? P.buckets[i - 2].position : P.buckets[i - 1].position - 2)) / 2 }); } },
      { label: "Move right", icon: "bi-arrow-right", on: () => { const i = P.buckets.indexOf(b); if (i < P.buckets.length - 1) bucketOp("move", { id: b.id, position: (P.buckets[i + 1].position + (P.buckets[i + 2] ? P.buckets[i + 2].position : P.buckets[i + 1].position + 2)) / 2 }); } },
      { sep: 1 }, { label: "Delete bucket (tasks move)", icon: "bi-trash", on: async () => { if (await OX.confirm("Delete this bucket?", `Its tasks move to another bucket.`, "Delete", true)) bucketOp("delete", { id: b.id }); } }]);
  }
  function list() {
    const L = shown().slice();
    const key = { due: (t) => t.due || "9999", title: (t) => t.title.toLowerCase(), bucket: (t) => (bucket(t.bucket) || {}).position || 0, priority: (t) => -t.priority, people: (t) => t.assignees.length ? person(t.assignees[0]).name : "~" }[sortBy];
    L.sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0));
    body.innerHTML = `<div class="pn-list"><table><thead><tr><th style="width:36px"></th><th data-s="title">Task</th><th data-s="bucket">Bucket</th><th data-s="priority">Priority</th><th data-s="people">People</th><th data-s="due">Due</th><th>Progress</th></tr></thead><tbody>
      ${L.map((t) => `<tr data-t="${t.id}"><td><button class="pn-check ${t.done ? "on" : ""}" data-ck="${t.id}"><i class="bi bi-check-lg"></i></button></td><td><b>${esc(t.title)}</b> ${t.labels.map((l) => (label(l) ? `<span class="badge" style="background:${esc(label(l).color)}">${esc(label(l).name)}</span>` : "")).join(" ")}</td>
        <td>${esc((bucket(t.bucket) || {}).name || "")}</td><td>${["Low", "Normal", "High", "Urgent"][t.priority]}</td><td>${t.assignees.map((a) => avatar(a)).join("")}</td>
        <td>${t.due ? `<span class="pn-due ${dueCls(t)}">${esc(nice(t.due))}</span>` : ""}</td><td>${t.checklist.length ? `${t.checklist.filter((c) => c.done).length}/${t.checklist.length}` : ""}</td></tr>`).join("") || `<tr><td colspan="7" class="text-muted text-center p-4">No tasks match.</td></tr>`}</tbody></table>
      <div class="p-2 border-top"><input class="form-control form-control-sm" placeholder="+ Add a task (to the first bucket)" id="pnListAdd"></div></div>`;
    $$("th[data-s]").forEach((th) => (th.onclick = () => { sortBy = th.dataset.s; list(); }));
    $$("tr[data-t]").forEach((tr) => (tr.onclick = (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey) return pick(tr.dataset.t); if (picked.size) return unpick(); if (!e.target.closest("[data-ck]")) drawer(P.tasks.find((t) => t.id === tr.dataset.t)); }));
    $$("[data-ck]").forEach((b) => (b.onclick = async () => { const t = P.tasks.find((x) => x.id === b.dataset.ck); await save(t, { done: !t.done }); render(); }));
    $("#pnListAdd").onkeydown = async (e) => { if (e.key === "Enter" && e.target.value.trim()) { await addTask((P.buckets.find((b) => !b.done) || P.buckets[0] || {}).id, e.target.value); } };
  }
  function calendar() {
    const base = calMonth || new Date(); base.setDate(1); calMonth = base;
    const first = new Date(base), startPad = (first.getDay() + 6) % 7; first.setDate(1 - startPad);
    const tasks = shown(), color = (t) => (t.labels[0] && label(t.labels[0]) ? label(t.labels[0]).color : P.color);
    let cells = "";
    for (let i = 0; i < 42; i++) {
      const d = new Date(first); d.setDate(first.getDate() + i); const s = iso(d);
      const ts = tasks.filter((t) => t.due === s);
      cells += `<div class="pn-day ${d.getMonth() !== base.getMonth() ? "out" : ""} ${s === today ? "today" : ""}" data-day="${s}"><div class="d">${d.getDate()}</div><button class="plus" data-plus="${s}" title="Add a task on this day">+</button>
        ${ts.map((t) => `<div class="pn-ev ${t.done ? "done" : ""}" draggable="true" data-t="${t.id}" style="background:${esc(color(t))}" title="${esc(t.title)}">${esc(t.title)}</div>`).join("")}</div>`;
    }
    body.innerHTML = `<div class="pn-cal"><div class="pn-calh"><button class="btn btn-sm btn-light" data-m="-1"><i class="bi bi-chevron-left"></i></button><b>${base.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</b><button class="btn btn-sm btn-light" data-m="1"><i class="bi bi-chevron-right"></i></button><button class="btn btn-sm btn-light" data-m="0">Today</button>
      <span class="ms-auto small text-muted">Drag a task to another day to move its date.</span></div><div class="pn-grid">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((x) => `<div class="dn">${x}</div>`).join("")}${cells}</div></div>`;
    $$("[data-m]").forEach((b) => (b.onclick = () => { const m = +b.dataset.m; calMonth = m ? new Date(base.getFullYear(), base.getMonth() + m, 1) : new Date(); calendar(); }));
    $$(".pn-ev").forEach((ev) => { ev.onclick = () => drawer(P.tasks.find((t) => t.id === ev.dataset.t)); ev.ondragstart = (e) => e.dataTransfer.setData("text/pn", ev.dataset.t); });
    $$(".pn-day").forEach((d) => {
      d.ondragover = (e) => { e.preventDefault(); d.classList.add("over"); }; d.ondragleave = () => d.classList.remove("over");
      d.ondrop = async (e) => { e.preventDefault(); d.classList.remove("over"); const t = P.tasks.find((x) => x.id === e.dataTransfer.getData("text/pn")); if (!t) return; const patch = { due: d.dataset.day }; if (t.start && t.due) { const len = (day(t.due) - day(t.start)) / 864e5; const s = day(d.dataset.day); s.setDate(s.getDate() - len); patch.start = iso(s); } t.due = d.dataset.day; calendar(); await save(t, patch); calendar(); };
    });
    $$("[data-plus]").forEach((b) => (b.onclick = async () => { const n = await OX.ask("New task on " + nice(b.dataset.plus), "Task", "", { ok: "Add" }); if (n) { await addTask((P.buckets.find((x) => !x.done) || P.buckets[0]).id, n, { due: b.dataset.plus }); } }));
  }
  function timeline() {
    const ts = shown().filter((t) => t.due || t.start).sort((a, b) => (a.start || a.due).localeCompare(b.start || b.due));
    const undated = shown().filter((t) => !t.due && !t.start).length;
    if (!ts.length) { body.innerHTML = `<div class="ox-tipcard"><i class="bi bi-calendar-range"></i><div>Give tasks a start or due date (open a task, or drag it in the Calendar) and they show here as bars.</div></div>`; return; }
    let lo = day(ts.reduce((m, t) => ((t.start || t.due) < m ? t.start || t.due : m), today)), hi = day(ts.reduce((m, t) => ((t.due || t.start) > m ? t.due || t.start : m), today));
    lo.setDate(lo.getDate() - 3); hi.setDate(hi.getDate() + 7);
    const days = []; for (let d = new Date(lo); d <= hi && days.length < 200; d.setDate(d.getDate() + 1)) days.push(new Date(d));
    const W = 28, idx = (s) => Math.round((day(s) - lo) / 864e5);
    const color = (t) => (t.done ? "#94a3b8" : t.labels[0] && label(t.labels[0]) ? label(t.labels[0]).color : P.color);
    body.innerHTML = `<div class="pn-tl"><table><thead><tr><th class="t">Task</th>${days.map((d) => `<th class="day ${[0, 6].includes(d.getDay()) ? "we" : ""} ${iso(d) === today ? "now" : ""}">${d.getDate() === 1 || days[0] === d ? d.toLocaleDateString(undefined, { month: "short" }) + "<br>" : ""}${d.getDate()}</th>`).join("")}</tr></thead><tbody>
      ${ts.map((t) => { const a = idx(t.start || t.due), b = idx(t.due || t.start); return `<tr><td class="t" data-t="${t.id}" style="cursor:pointer">${t.done ? "✓ " : ""}${esc(t.title)}</td><td class="day" colspan="${days.length}" style="position:relative"><div class="bar" data-bar="${t.id}" style="left:${a * W + 2}px;width:${Math.max(1, b - a + 1) * W - 4}px;background:${esc(color(t))}">${esc(t.title)}<span class="rz"></span></div></td></tr>`; }).join("")}
      </tbody></table></div>${undated ? `<div class="small text-muted mt-2">${undated} task${undated === 1 ? "" : "s"} without dates are not shown.</div>` : ""}`;
    const tl = $(".pn-tl"), nowI = idx(today);
    if (nowI >= 0) { const line = document.createElement("div"); line.className = "nowline"; line.style.left = 220 + 13 + nowI * W + "px"; tl.appendChild(line); }
    $$("td.t[data-t]").forEach((td) => (td.onclick = () => drawer(P.tasks.find((t) => t.id === td.dataset.t))));
    $$("[data-bar]").forEach((bar) => {
      bar.onpointerdown = (e) => {
        e.preventDefault();
        const t = P.tasks.find((x) => x.id === bar.dataset.bar), rs = e.target.classList.contains("rz"), x0 = e.clientX, L0 = parseFloat(bar.style.left), W0 = parseFloat(bar.style.width);
        let dd = 0;
        const mv = (m) => { dd = Math.round((m.clientX - x0) / W); if (rs) bar.style.width = Math.max(W - 4, W0 + dd * W) + "px"; else bar.style.left = L0 + dd * W + "px"; };
        const up = async () => {
          document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up);
          if (!dd) return drawer(t);
          const shift = (s, k) => { if (!s) return s; const x = day(s); x.setDate(x.getDate() + k); return iso(x); };
          const patch = rs ? { due: shift(t.due || t.start, dd) } : { start: shift(t.start, dd), due: shift(t.due, dd) };
          if (rs && !t.start) patch.start = t.due || t.start;
          Object.assign(t, patch); timeline(); await save(t, patch); timeline();
        };
        document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
      };
    });
    tl.scrollLeft = Math.max(0, nowI * W - 200);
  }
  function charts() {
    const ts = shown(), done = ts.filter((t) => t.done).length, late = ts.filter((t) => !t.done && t.due && t.due < today).length;
    const week = ts.filter((t) => !t.done && t.due && t.due >= today && t.due <= iso(new Date(Date.now() + 7 * 864e5))).length;
    body.innerHTML = `<div class="pn-stats"><div><b>${ts.length}</b><small>tasks</small></div><div><b class="text-success">${done}</b><small>done (${ts.length ? Math.round(done * 100 / ts.length) : 0}%)</small></div>
      <div><b class="text-danger">${late}</b><small>late</small></div><div><b style="color:#d97706">${week}</b><small>due this week</small></div></div>
      <div class="pn-charts"><div class="pn-tile"><h6>By bucket</h6><div class="ch" id="ch1"></div></div><div class="pn-tile"><h6>Open tasks per person</h6><div class="ch" id="ch2"></div></div>
      <div class="pn-tile"><h6>Finished per week</h6><div class="ch" id="ch3"></div></div><div class="pn-tile"><h6>By priority</h6><div class="ch" id="ch4"></div></div></div>`;
    OXC.draw($("#ch1"), { type: "doughnut", cats: P.buckets.map((b) => b.name), series: [{ name: "Tasks", values: P.buckets.map((b) => ts.filter((t) => t.bucket === b.id).length) }] });
    const people = P.members.filter((m) => ts.some((t) => t.assignees.includes(m.id)));
    OXC.draw($("#ch2"), { type: "bar", cats: people.map((m) => m.name).concat(["Nobody"]), series: [{ name: "Open tasks", values: people.map((m) => ts.filter((t) => !t.done && t.assignees.includes(m.id)).length).concat([ts.filter((t) => !t.done && !t.assignees.length).length]) }] });
    const weeks = []; for (let k = 7; k >= 0; k--) { const end = new Date(Date.now() - k * 7 * 864e5), start = new Date(end - 7 * 864e5); weeks.push([end.toLocaleDateString(undefined, { day: "numeric", month: "short" }), ts.filter((t) => t.done_at && new Date(t.done_at) > start && new Date(t.done_at) <= end).length]); }
    OXC.draw($("#ch3"), { type: "line", cats: weeks.map((w) => w[0]), series: [{ name: "Finished", values: weeks.map((w) => w[1]) }] });
    OXC.draw($("#ch4"), { type: "column", cats: ["Low", "Normal", "High", "Urgent"], series: [{ name: "Open", values: [0, 1, 2, 3].map((p) => ts.filter((t) => !t.done && t.priority === p).length) }, { name: "Done", values: [0, 1, 2, 3].map((p) => ts.filter((t) => t.done && t.priority === p).length) }], stacked: true });
  }

  // ───────────────────────── the task drawer ─────────────────────────
  let backdrop = null;
  function drawer(t) {
    if (!t) return;
    openTask = t.id;
    const d = $("#pnDrawer"); d.hidden = false;
    if (!backdrop) { backdrop = document.createElement("div"); backdrop.className = "pn-back-drop"; backdrop.onclick = closeDrawer; document.body.appendChild(backdrop); }
    history.replaceState(null, "", `?view=${view}&task=${t.id}`);
    drawerRefresh(t);
    OX.api(API + "task/" + t.id + "/").then((r) => { if (openTask === t.id) { t.comments = r.comments.length; comments(r.comments); } }).catch(() => {});
  }
  function closeDrawer() { openTask = null; $("#pnDrawer").hidden = true; if (backdrop) { backdrop.remove(); backdrop = null; } history.replaceState(null, "", `?view=${view}`); render(); }
  function drawerRefresh(t) {
    const d = $("#pnDrawer"), cl = t.checklist || [], n = cl.filter((c) => c.done).length;
    d.innerHTML = `<div class="pn-dh"><button class="pn-check ${t.done ? "on" : ""}" data-done title="Done"><i class="bi bi-check-lg"></i></button><textarea rows="2" data-f="title">${esc(t.title)}</textarea><button class="btn-close" data-close></button></div>
      <div class="pn-db">
        <div class="row g-2"><div class="col-6"><label class="t">Bucket</label><select class="form-select form-select-sm" data-f="bucket">${P.buckets.map((b) => `<option value="${b.id}" ${b.id === t.bucket ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select></div>
          <div class="col-6"><label class="t">Priority</label><select class="form-select form-select-sm" data-f="priority">${["Low", "Normal", "High", "Urgent"].map((p, i) => `<option value="${i}" ${i === t.priority ? "selected" : ""}>${p}</option>`).join("")}</select></div>
          <div class="col-6"><label class="t">Start</label><input type="date" class="form-control form-control-sm" data-f="start" value="${t.start}"></div>
          <div class="col-6"><label class="t">Due</label><input type="date" class="form-control form-control-sm" data-f="due" value="${t.due}"></div>
          <div class="col-6"><label class="t">Repeats</label><select class="form-select form-select-sm" data-f="repeat">${[["", "No"], ["daily", "Every day"], ["weekly", "Every week"], ["monthly", "Every month"]].map(([v, l]) => `<option value="${v}" ${t.repeat === v ? "selected" : ""}>${l}</option>`).join("")}</select></div></div>
        <label class="t">People</label><div>${P.members.map((m) => `<button class="pn-person ${t.assignees.includes(m.id) ? "on" : ""}" data-p="${m.id}">${avatar(m.id)}${esc(m.name)}</button>`).join("")}<button class="pn-person" data-addp><i class="bi bi-person-plus ms-1"></i> Someone else</button></div>
        <label class="t">Labels</label><div>${(P.labels || []).map((l) => `<button class="pn-lbl ${t.labels.includes(l.id) ? "on" : ""}" data-lbl="${esc(l.id)}" style="background:${esc(l.color)}">${esc(l.name)}</button>`).join("")}<button class="btn btn-sm btn-link p-0 ms-1" data-editl>edit</button></div>
        <label class="t">Notes</label><textarea class="form-control form-control-sm" rows="4" data-f="notes" placeholder="Details, addresses, phone numbers…">${esc(t.notes)}</textarea>
        <label class="t">Checklist ${cl.length ? `· ${n}/${cl.length}` : ""}</label>${cl.length ? `<div class="pn-prog"><span style="width:${(n * 100) / cl.length}%"></span></div>` : ""}
        <div id="pnCl">${cl.map((c, i) => `<div class="pn-cl ${c.done ? "done" : ""}"><input type="checkbox" data-ci="${i}" ${c.done ? "checked" : ""}><input type="text" value="${esc(c.t)}" data-ct="${i}"><button data-cx="${i}"><i class="bi bi-x-lg"></i></button></div>`).join("")}</div>
        <input class="form-control form-control-sm mt-1" placeholder="+ Add an item" data-cadd>
        <label class="t">Files</label><div>${t.files.map((f) => `<div class="pn-file"><i class="bi ${OX.icon(f.kind, f.name)}"></i><a href="${esc(f.url)}" target="_blank">${esc(f.name)}</a><button class="btn btn-sm p-0" data-fx="${f.id}"><i class="bi bi-x"></i></button></div>`).join("")}</div>
        <button class="btn btn-sm btn-light" data-addf><i class="bi bi-paperclip"></i> Attach from Files</button>
        <label class="t">Comments</label><div id="pnCmts"></div>
        <div class="d-flex gap-2"><input class="form-control form-control-sm" placeholder="Write a comment…" data-cmt><button class="btn btn-sm btn-primary" data-send><i class="bi bi-send"></i></button></div>
        <hr><div class="d-flex gap-2 small text-muted align-items-center">${t.by ? `Added by ${esc(t.by)} · ` : ""}${new Date(t.created).toLocaleDateString()}<button class="btn btn-sm btn-outline-danger ms-auto" data-del><i class="bi bi-trash"></i> Delete</button></div>
      </div>`;
    $("[data-close]", d).onclick = closeDrawer;
    $("[data-done]", d).onclick = async () => { await save(t, { done: !t.done }); drawerRefresh(t); render(); };
    $$("[data-f]", d).forEach((i) => (i.onchange = async () => { const k = i.dataset.f, v = k === "priority" ? +i.value : i.value; await save(t, { [k]: v }); drawerRefresh(t); render(); }));
    $$("[data-p]", d).forEach((b) => (b.onclick = async () => { const id = +b.dataset.p, a = t.assignees.includes(id) ? t.assignees.filter((x) => x !== id) : t.assignees.concat(id); await save(t, { assignees: a }); drawerRefresh(t); render(); }));
    $("[data-addp]", d).onclick = () => pickPerson(t);
    $$("[data-lbl]", d).forEach((b) => (b.onclick = async () => { const id = b.dataset.lbl, l = t.labels.includes(id) ? t.labels.filter((x) => x !== id) : t.labels.concat(id); await save(t, { labels: l }); drawerRefresh(t); render(); }));
    $("[data-editl]", d).onclick = labelsDialog;
    const saveCl = async (list) => { await save(t, { checklist: list }); drawerRefresh(t); render(); };
    $$("[data-ci]", d).forEach((c) => (c.onchange = () => { const l = cl.slice(); l[+c.dataset.ci] = Object.assign({}, l[+c.dataset.ci], { done: c.checked }); saveCl(l); }));
    $$("[data-ct]", d).forEach((c) => (c.onchange = () => { const l = cl.slice(); l[+c.dataset.ct] = Object.assign({}, l[+c.dataset.ct], { t: c.value }); saveCl(l); }));
    $$("[data-cx]", d).forEach((c) => (c.onclick = () => saveCl(cl.filter((_, i) => i !== +c.dataset.cx))));
    $("[data-cadd]", d).onkeydown = (e) => { if (e.key === "Enter" && e.target.value.trim()) saveCl(cl.concat({ t: e.target.value.trim(), done: false })).then(() => { const x = $("[data-cadd]"); if (x) x.focus(); }); };
    $("[data-addf]", d).onclick = async () => { const got = await OX.pick({ multiple: true, title: "Attach files to the task" }); if (got.length) { await save(t, { files: t.files.map((f) => f.id).concat(got.map((f) => f.id)) }); drawerRefresh(t); render(); } };
    $$("[data-fx]", d).forEach((b) => (b.onclick = async () => { await save(t, { files: t.files.map((f) => f.id).filter((x) => x !== b.dataset.fx) }); drawerRefresh(t); render(); }));
    const send = async () => { const i = $("[data-cmt]", d); if (!i.value.trim()) return; try { const r = await OX.api(API + "task/" + t.id + "/comment/", { text: i.value }); i.value = ""; t.comments = r.comments.length; comments(r.comments); } catch (e) { OX.fail(e); } };
    $("[data-send]", d).onclick = send; $("[data-cmt]", d).onkeydown = (e) => { if (e.key === "Enter") send(); };
    $("[data-del]", d).onclick = async () => { if (!(await OX.confirm("Delete this task?", esc(t.title), "Delete", true))) return; await OX.api(API + "task/" + t.id + "/", { delete: true }).catch(OX.fail); P.tasks = P.tasks.filter((x) => x.id !== t.id); closeDrawer(); };
  }
  function comments(list) { const h = $("#pnCmts"); if (h) h.innerHTML = list.map((c) => `<div class="pn-cmt"><b>${esc(c.user)}</b> <small>${OX.ago(c.at)}</small><div>${esc(c.text).replace(/\n/g, "<br>")}</div></div>`).join("") || `<div class="small text-muted mb-2">No comments yet.</div>`; }
  async function pickPerson(t) {
    const d = await OX.api(API + "people/");
    OX.menu($("[data-addp]"), d.people.filter((p) => !t.assignees.includes(p.id)).map((p) => ({ label: p.name, icon: "bi-person", on: async () => {
      if (!P.members.some((m) => m.id === p.id)) { await planPatch({ members: P.members.map((m) => m.id).filter((id) => id !== P.owner).concat(p.id) }); t = P.tasks.find((x) => x.id === t.id); }
      await save(t, { assignees: t.assignees.concat(p.id) }); drawerRefresh(t); render();
    } })));
  }
  async function members() {
    const d = await OX.api(API + "people/");
    const r = await OX.dialog({ title: "Who works on this plan", icon: "bi-people", body: `<p class="small text-muted">They see the plan in Planner, get tasks in “My tasks”, and can move cards.${P.can_manage ? "" : " Only the owner can change this list."}</p>
      ${d.people.map((p) => `<label class="d-flex align-items-center gap-2 py-1"><input type="checkbox" name="m${p.id}" ${P.members.some((m) => m.id === p.id) ? "checked" : ""} ${p.id === me.id || !P.can_manage ? "disabled" : ""}>${avatar(p.id)}<span>${esc(p.name)}</span><small class="text-muted">@${esc(p.username)}</small></label>`).join("")}`,
      buttons: [{ label: "Cancel", value: false }, { label: "Save", value: true, cls: "btn-primary" }] });
    if (!r || !r.value || !P.can_manage) return;
    planPatch({ members: d.people.filter((p) => r.form["m" + p.id]).map((p) => p.id) });
  }
  async function labelsDialog() {
    const ls = (P.labels || []).map((l) => Object.assign({}, l));
    const r = await OX.dialog({ title: "Labels", icon: "bi-tags", body: ls.map((l, i) => `<div class="d-flex gap-2 mb-2"><input type="color" class="form-control form-control-color" name="c${i}" value="${esc(l.color)}"><input class="form-control form-control-sm" name="n${i}" value="${esc(l.name)}"></div>`).join(""),
      buttons: [{ label: "Cancel", value: false }, { label: "Save", value: true, cls: "btn-primary" }] });
    if (!r || !r.value) return;
    planPatch({ labels: ls.map((l, i) => ({ id: l.id, name: r.form["n" + i], color: r.form["c" + i] })) });
  }

  // ───────────────────────── the plan menu ─────────────────────────
  $("#pnMore").onclick = (e) => OX.menu(e.currentTarget, [
    { label: "Download as CSV (Excel)", icon: "bi-filetype-csv", on: () => OX.download(API + P.id + "/export/csv/") },
    { label: "Open in Sheets", icon: "bi-table", on: async () => { try { const d = await OX.api(API + P.id + "/export/sheet/"); window.open(d.url, "_blank"); } catch (er) { OX.fail(er); } } },
    { label: "Add to your phone's calendar (.ics)", icon: "bi-calendar-plus", on: () => OX.download(API + P.id + "/export/ics/") },
    { sep: 1 }, { label: "People", icon: "bi-people", on: members }, { label: "Labels", icon: "bi-tags", on: labelsDialog },
    { label: "Colour", icon: "bi-palette", on: () => OX.menu($("#pnMore"), ["#0b7a4b", "#2563eb", "#7c3aed", "#db2777", "#d97706", "#0891b2", "#dc2626", "#475569"].map((c) => ({ html: `<span style="display:inline-block;width:14px;height:14px;border-radius:4px;background:${c}"></span> ${c}`, on: () => planPatch({ color: c }) }))) },
    { sep: 1 }, { label: "Archive the plan", icon: "bi-archive", disabled: !P.can_manage, on: async () => { if (await OX.confirm("Archive this plan?", "It disappears from Planner (nothing is deleted).", "Archive")) { await planPatch({ archived: true }); location.href = "/files/planner/"; } } },
    { label: "Delete the plan", icon: "bi-trash", disabled: !P.can_manage, on: async () => { if (await OX.confirm("Delete this plan?", `“${esc(P.name)}” and all its ${P.tasks.length} tasks. This cannot be undone.`, "Delete", true)) { await OX.api(API + P.id + "/delete/", {}); location.href = "/files/planner/"; } } }], { right: true });
  $("#pnName").onchange = (e) => planPatch({ name: e.target.value });
  $$("#pnViews [data-v]").forEach((b) => (b.onclick = () => { view = b.dataset.v; localStorage.setItem("pn-view", view); history.replaceState(null, "", `?view=${view}`); render(); }));
  let qt; $("#pnQ").oninput = (e) => { clearTimeout(qt); qt = setTimeout(() => { q = e.target.value.toLowerCase().trim(); render(); }, 150); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && openTask) closeDrawer(); });

  window.OXPLAN = { get plan() { return P; }, picked, unpick, reload, save, render, person, label, bucket, avatar, me, today, parse: parseQuick, open: (t) => drawer(t),
    rects: () => [...picked].map((id) => $(`[data-t="${id}"]`, body)).filter(Boolean).map((c) => c.getBoundingClientRect()),
    order: () => { const o = {}; P.buckets.forEach((b, i) => (o[b.id] = i)); return P.tasks.slice().sort((a, b) => (o[a.bucket] ?? 99) - (o[b.bucket] ?? 99) || a.position - b.position); },
    light: (ids) => $$("[data-t]", body).forEach((c) => c.classList.toggle("lit", ids.includes(c.dataset.t))) };
  render();
  if (B.task) drawer(P.tasks.find((t) => t.id === B.task));
  // someone else moved a card: the board follows (not while dragging or typing)
  if (window.EHS && EHS.live && EHS.live.watch) EHS.live.watch("office", () => { if (!document.querySelector(".pn-card.dragging") && !(document.activeElement && /INPUT|TEXTAREA/.test(document.activeElement.tagName))) return reload(); }, { every: 30 });
})();
