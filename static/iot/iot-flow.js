/* EasyHotSpot Sense — the automation editor: drag blocks from the left onto the canvas, drag from a block's dot to
   another block to link them, click a block to set it up on the right.  WHEN (blue) starts a flow, IF (amber) goes
   on by "yes" or "no", THEN (green) does something.  Test runs the flow now and lights up what it did. */
(function () {
  "use strict";
  const C = window.EHC, I = window.EHI;
  const { $, $$, esc } = C;
  const GROUPS = { when: ["WHEN", "var(--io-when)"], if: ["IF", "var(--io-if)"], do: ["THEN", "var(--io-do)"] };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const OPS = [["is", "is"], ["is_not", "is not"], ["above", "goes above"], ["below", "goes below"], ["changes", "changes (any value)"]];
  const LEVELS = [["critical", "Critical (red)"], ["warning", "Warning"], ["info", "Information"]];
  const W = 210;
  const arr = (v) => (Array.isArray(v) ? v.filter((x) => x && x !== "auto") : []);

  window.EHIFlow = async function (root, rid) {
    const [r, list, ch] = await Promise.all([I.get(`rules/${rid}`), I.get("rules"), I.choices(true)]);
    let rule = r.rule, g = JSON.parse(JSON.stringify(rule.graph || { nodes: [], edges: [] }));
    const PAL = Object.fromEntries(list.palette.map((p) => [p.type, p]));
    let sel = null, dirty = false, zoom = 1, lastRun = null;
    const thingName = (id) => (ch.things.find((t) => t.id === id) || {}).name;
    const camName = (id) => (ch.cameras.find((c) => c.id === id) || {}).name || "?";
    const kindLabel = (k) => (ch.kinds.find((x) => x.key === k) || {}).label || k;
    const propsOf = (c) => {
      const t = ch.things.find((x) => x.id === c.thing);
      const k = ch.kinds.find((x) => x.key === (t ? t.kind : c.kind));
      const base = t ? t.props : k ? k.show : [];
      return [...new Set(base.concat(["contact", "occupancy", "smoke", "water_leak", "gas", "panic", "tamper", "state", "temperature", "humidity", "battery", "action", "door", "access", "input", "power", "online"]))];
    };
    const valuesOf = (p) => (ch.props.find((x) => x.key === p) || {}).values || [];
    const thingTargets = (special) => [["", "— choose —"]].concat(special ? [["trigger", "↳ the device that started it"],
      ...ch.kinds.filter((k) => k.commands.length).map((k) => [`kind:${k.key}`, `every ${k.label.toLowerCase()}`]),
      ...ch.kinds.filter((k) => k.commands.length).map((k) => [`area:${k.key}`, `${k.label.toLowerCase()} in the same area`])] : [])
      .concat(ch.things.map((t) => [t.id, `${t.name}${t.area ? " · " + t.area : ""}`]));
    const COMMANDS = [["on", "switch on"], ["off", "switch off"], ["toggle", "toggle"], ["open", "open (door / gate)"], ["unlock", "unlock"], ["lock", "lock"], ["siren", "sound (siren)"], ["sync", "send staff (terminal)"], ["reboot", "reboot (terminal)"]];

    // ------------------------------------------------------------------ what each block asks for
    const F = {
      "when.thing": [
        { k: "thing", l: "Device", t: "select", o: () => [["", "Any device of a kind…"]].concat(ch.things.map((t) => [t.id, `${t.name}${t.area ? " · " + t.area : ""}`])) },
        { k: "kind", l: "Kind", t: "select", o: () => [["", "any kind"]].concat(ch.kinds.map((k) => [k.key, k.label])), show: (c) => !c.thing },
        { k: "area", l: "In the area (contains)", t: "text", list: ch.areas, show: (c) => !c.thing },
        { k: "prop", l: "Its", t: "select", o: (c) => [["", "any event"]].concat(propsOf(c).map((p) => [p, p])) },
        { k: "op", l: "", t: "select", o: () => OPS, show: (c) => c.prop },
        { k: "value", l: "Value", t: "text", list: (c) => valuesOf(c.prop), show: (c) => c.prop && !["changes", "any"].includes(c.op || "changes") },
        { k: "for_seconds", l: "…and stays so for (seconds)", t: "number", help: "0 = at once. E.g. 120: “door open for 2 minutes”.", show: (c) => c.prop },
      ],
      "when.camera": [
        { k: "cameras", l: "Cameras (none = any)", t: "multi", o: () => ch.cameras.map((c) => [c.id, c.name]) },
        { k: "kinds", l: "Sees", t: "checks", o: () => ch.camera_kinds },
        { k: "zone", l: "In the zone named (contains)", t: "text" },
        { k: "armed_only", l: "Only when the camera is armed", t: "bool" },
      ],
      "when.punch": [
        { k: "result", l: "When", t: "select", o: () => [["any", "anyone punches"], ["in", "someone punches in (first of the day)"], ["out", "someone punches out"], ["late", "someone arrives late"], ["denied", "someone is refused (card, face, finger)"], ["unknown", "an unknown user punches"]] },
        { k: "person", l: "Who", t: "select", o: () => [["", "anyone"]].concat(ch.people.map((p) => [p.id, p.name])) },
        { k: "terminal", l: "At", t: "select", o: () => [["", "any terminal / door"]].concat(ch.things.filter((t) => ["attendance", "access"].includes(t.kind)).map((t) => [t.id, t.name])) },
      ],
      "when.presence": [
        { k: "event", l: "When", t: "select", o: () => [["arrived", "someone arrives"], ["left", "someone leaves"], ["first_in", "the first person arrives"], ["last_out", "the last person leaves"]] },
        { k: "who", l: "Who", t: "select", o: () => [["", "anyone"], ["vip", "a VIP (marked in People)"], ["person", "a person…"]] },
        { k: "person", l: "Person", t: "select", o: () => ch.people.map((p) => [p.id, p.name]), show: (c) => c.who === "person" },
      ],
      "when.time": [
        { k: "at", l: "At", t: "time+", help: "A time (HH:MM), or sunrise / sunset." },
        { k: "offset", l: "Minutes after (− before)", t: "number", show: (c) => ["sunrise", "sunset"].includes(c.at) },
        { k: "days", l: "On", t: "days" },
      ],
      "when.arm": [{ k: "mode", l: "Changes to", t: "select", o: () => [["any", "any mode"], ["disarmed", "Disarmed"], ["home", "Home"], ["away", "Away"], ["night", "Night"]] }],
      "when.incident": [{ k: "level", l: "At least", t: "select", o: () => LEVELS.slice().reverse() }, { k: "area", l: "Area contains", t: "text", list: ch.areas }],
      "when.box": [{ k: "contains", l: "The alert mentions", t: "text", help: "e.g. wan, offline, fibre — empty = any alert" }, { k: "level", l: "At least", t: "select", o: () => LEVELS.slice().reverse() }],
      "when.button": [{ k: "label", l: "Button text", t: "text" }, { k: "icon", l: "Icon (Bootstrap icon name)", t: "text", help: "e.g. bi-door-open, bi-lightbulb" }],
      "if.armed": [{ k: "modes", l: "The box is", t: "checks", o: () => [["disarmed", "Disarmed"], ["home", "Home"], ["away", "Away"], ["night", "Night"]] }],
      "if.time": [{ k: "from", l: "From", t: "time" }, { k: "to", l: "To", t: "time", help: "May be after midnight (19:00 → 06:00)." }, { k: "days", l: "On", t: "days" }],
      "if.state": [
        { k: "thing", l: "Device", t: "select", o: () => [["", "↳ the device that started it"]].concat(ch.things.map((t) => [t.id, t.name])) },
        { k: "prop", l: "Its", t: "select", o: (c) => propsOf(c).map((p) => [p, p]) },
        { k: "op", l: "", t: "select", o: () => OPS.slice(0, 4) },
        { k: "value", l: "Value", t: "text", list: (c) => valuesOf(c.prop) },
      ],
      "if.presence": [{ k: "who", l: "", t: "select", o: () => [["anyone", "somebody is in"], ["nobody", "nobody is in"], ["person", "this person is in…"]] },
        { k: "person", l: "Person", t: "select", o: () => ch.people.map((p) => [p.id, p.name]), show: (c) => c.who === "person" }],
      "if.dark": [],
      "do.show": [
        { k: "title", l: "Title", t: "text", help: "Words in braces are filled in: {thing_name} {area} {value} {person} {camera_name} {time}" },
        { k: "detail", l: "More", t: "text" },
        { k: "level", l: "Level", t: "select", o: () => LEVELS },
        { k: "cameras", l: "Cameras (none = the ones that watch the device / the camera that saw it)", t: "multi", o: () => ch.cameras.map((c) => [c.id, c.name + (c.location ? " · " + c.location : "")]) },
        { k: "takeover", l: "Fill the whole screen", t: "bool" },
        { k: "pictures", l: "Take pictures", t: "bool", def: true }, { k: "notify", l: "Send to the alert channels", t: "bool", def: true }, { k: "sound", l: "Sound", t: "bool", def: true },
      ],
      "do.notify": [{ k: "text", l: "Message", t: "textarea", help: "{thing_name} {area} {value} {person} {late_minutes} {alert} {time}" }, { k: "level", l: "Level", t: "select", o: () => LEVELS }],
      "do.thing": [
        { k: "thing", l: "Device", t: "select", o: () => thingTargets(true) },
        { k: "command", l: "Do", t: "select", o: () => COMMANDS },
        { k: "seconds", l: "…and back after (seconds)", t: "number", help: "0 = leave it. E.g. 300: a light on for 5 minutes." },
      ],
      "do.camera": [
        { k: "op", l: "Do", t: "select", o: () => [["siren", "sound the camera's siren"], ["light", "switch on the camera's light"], ["ptz", "turn to a preset (PTZ)"], ["bookmark", "bookmark the timeline"], ["record", "record continuously for a while"]] },
        { k: "cameras", l: "Cameras (none = the ones that watch it)", t: "multi", o: () => ch.cameras.map((c) => [c.id, c.name]) },
        { k: "preset", l: "Preset", t: "text", show: (c) => c.op === "ptz" },
        { k: "seconds", l: "For (seconds)", t: "number", show: (c) => ["siren", "light", "record"].includes(c.op || "siren") },
        { k: "note", l: "Bookmark text", t: "text", show: (c) => c.op === "bookmark" },
      ],
      "do.arm": [{ k: "mode", l: "Set the box to", t: "select", o: () => [["away", "Away"], ["home", "Home"], ["night", "Night"], ["disarmed", "Disarmed"]] }, { k: "minutes", l: "For (minutes, empty = until changed)", t: "number" }],
      "do.wait": [{ k: "seconds", l: "Wait (seconds)", t: "number", help: "60 = a minute, 3600 = an hour. Kept even if the box restarts." }],
      "do.webhook": [{ k: "url", l: "Address", t: "text" }, { k: "method", l: "Method", t: "select", o: () => [["POST", "POST"], ["GET", "GET"], ["PUT", "PUT"]] }, { k: "body", l: "Body", t: "textarea", help: "e.g. {\"text\": \"{thing_name} {value}\"}" }],
      "do.ai": [{ k: "cameras", l: "Cameras (none = the ones that watch it)", t: "multi", o: () => ch.cameras.map((c) => [c.id, c.name]) }, { k: "question", l: "Ask", t: "textarea" }, { k: "level", l: "Level", t: "select", o: () => LEVELS }],
      "do.report": [],
    };

    function summary(n) {
      const c = n.cfg || {}, t = n.type;
      const warn = (s) => `<span class="warn">${s}</span>`;
      switch (t) {
        case "when.thing": return `${c.thing ? `<b>${esc(thingName(c.thing) || "?")}</b>` : `any <b>${esc(c.kind ? kindLabel(c.kind) : "device")}</b>${c.area ? " in " + esc(c.area) : ""}`}${c.prop ? `: ${esc(c.prop)} ${esc((OPS.find((o) => o[0] === (c.op || "changes")) || ["", ""])[1])} <b>${esc(["changes", "any"].includes(c.op || "changes") ? "" : c.value ?? "")}</b>` : " does something"}${+c.for_seconds ? ` for ${c.for_seconds} s` : ""}`;
        case "when.camera": return `${arr(c.cameras).length ? arr(c.cameras).map(camName).map(esc).join(", ") : "any camera"} sees <b>${esc((c.kinds || []).join(", ") || "anything")}</b>${c.zone ? " in " + esc(c.zone) : ""}`;
        case "when.punch": return `${c.person ? esc((ch.people.find((p) => p.id === c.person) || {}).name || "?") : "someone"}: <b>${esc(c.result || "any")}</b>`;
        case "when.presence": return `<b>${esc((c.event || "arrived").replace("_", " "))}</b>${c.who === "vip" ? " (VIP)" : c.person ? " — " + esc((ch.people.find((p) => p.id === c.person) || {}).name || "") : ""}`;
        case "when.time": return c.at ? `at <b>${esc(c.at)}</b>${+c.offset ? ` ${c.offset > 0 ? "+" : ""}${c.offset} min` : ""} · ${c.days && c.days.length && c.days.length < 7 ? c.days.map((d) => DAYS[d]).join(" ") : "every day"}` : warn("choose a time");
        case "when.arm": return `→ <b>${esc(c.mode || "any")}</b>`;
        case "when.incident": return `level ≥ ${esc(c.level || "info")}${c.area ? " in " + esc(c.area) : ""}`;
        case "when.box": return c.contains ? `alert mentions “${esc(c.contains)}”` : "any box alert";
        case "when.button": return `<b>${esc(c.label || "Button")}</b> pressed`;
        case "if.armed": return `mode is ${esc((c.modes || ["home", "away", "night"]).join(" / "))}`;
        case "if.time": return `${esc(c.from || "18:00")} → ${esc(c.to || "06:00")}`;
        case "if.state": return `${c.thing ? esc(thingName(c.thing) || "?") : "that device"}: ${esc(c.prop || "?")} ${esc(c.op || "is")} <b>${esc(c.value ?? "")}</b>`;
        case "if.presence": return esc({ anyone: "somebody is in", nobody: "nobody is in", person: "a person is in" }[c.who || "anyone"]);
        case "if.dark": return "sun is down";
        case "do.show": return `<b>${esc(c.title || "{trigger}")}</b><br>${arr(c.cameras).length ? arr(c.cameras).map(camName).map(esc).join(", ") : "its cameras"}${c.takeover ? " · full screen" : ""}`;
        case "do.notify": return c.text ? esc(c.text).slice(0, 90) : warn("write the message");
        case "do.thing": return c.thing ? `${esc((thingTargets(true).find((x) => x[0] === c.thing) || ["", "?"])[1])}: <b>${esc(c.command || "on")}</b>${+c.seconds ? ` for ${c.seconds} s` : ""}` : warn("choose the device");
        case "do.camera": return `${esc(c.op || "siren")} · ${arr(c.cameras).length ? arr(c.cameras).map(camName).map(esc).join(", ") : "its cameras"}`;
        case "do.arm": return `<b>${esc(c.mode || "away")}</b>${c.minutes ? ` for ${c.minutes} min` : ""}`;
        case "do.wait": return `<b>${fmtS(+c.seconds || 60)}</b>`;
        case "do.webhook": return c.url ? `${esc(c.method || "POST")} ${esc(c.url).slice(0, 60)}` : warn("the address");
        case "do.ai": return "describe what the cameras see";
        case "do.report": return "who is in, late, absent";
      }
      return "";
    }
    const fmtS = (s) => s >= 3600 ? `${+(s / 3600).toFixed(1)} h` : s >= 60 ? `${+(s / 60).toFixed(1)} min` : `${s} s`;

    // ------------------------------------------------------------------ layout
    root.innerHTML = `<div class="d-flex gap-2 mb-2 align-items-center flex-wrap">
        <a href="/iot/automations/" class="btn btn-sm btn-light"><i class="bi bi-arrow-left"></i></a>
        <input class="form-control form-control-sm fw-semibold" style="max-width:340px" id="fName" value="${esc(rule.name)}">
        <div class="form-check form-switch m-0"><input class="form-check-input" type="checkbox" id="fOn" ${rule.enabled ? "checked" : ""}><label class="form-check-label small" for="fOn">On</label></div>
        <label class="small text-secondary ms-2">Not again within</label><input type="number" class="form-control form-control-sm" style="width:80px" id="fCool" value="${rule.cooldown}"><span class="small text-secondary">s</span>
        <span id="fProb" class="small text-danger ms-2"></span>
        <div class="ms-auto d-flex gap-2"><button class="btn btn-sm btn-outline-primary" id="fTest"><i class="bi bi-play-fill"></i> Test now</button><button class="btn btn-sm btn-primary" id="fSave"><i class="bi bi-check2"></i> Save</button></div></div>
      <div class="io-editor"><div class="io-palette" id="fPal"></div>
        <div class="io-canvas" id="fCanvas"><div class="world" id="fWorld"><svg class="wires" id="fWires"></svg></div>
          <div class="io-zoom"><button class="btn btn-sm btn-light" data-z="-1"><i class="bi bi-zoom-out"></i></button><button class="btn btn-sm btn-light" data-z="1"><i class="bi bi-zoom-in"></i></button><button class="btn btn-sm btn-light" data-z="0" title="Tidy up"><i class="bi bi-magic"></i></button></div></div>
        <div class="io-props" id="fProps"></div></div>`;
    const world = $("#fWorld"), wires = $("#fWires"), canvas = $("#fCanvas");
    $("#fPal").innerHTML = Object.entries(GROUPS).map(([gk, [gl, col]]) => `<h6><span class="chip" style="background:${col}">${gl}</span>${gk === "when" ? "something happens" : gk === "if" ? "only if" : "do this"}</h6>` +
      list.palette.filter((p) => p.group === gk).map((p) => `<div class="io-pal ${gk}" draggable="true" data-type="${p.type}" title="${esc(p.help || "")}"><i class="bi ${esc(p.icon)}"></i>${esc(p.label)}</div>`).join("")).join("");
    $$("#fPal .io-pal").forEach((el) => {
      el.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/ehs-node", el.dataset.type));
      el.addEventListener("dblclick", () => {
        const s = g.nodes.find((n) => n.id === sel);
        if (s && !el.dataset.type.startsWith("when.")) {
          const taken = g.edges.filter((e) => e.from === s.id).length;
          return addNode(el.dataset.type, s.x + 250, s.y + taken * 130);
        }
        const low = g.nodes.reduce((m, n) => Math.max(m, n.y), -100);
        addNode(el.dataset.type, 40, low + 140);
      });
    });
    canvas.addEventListener("dragover", (e) => e.preventDefault());
    canvas.addEventListener("drop", (e) => {
      e.preventDefault();
      const t = e.dataTransfer.getData("text/ehs-node"); if (!t) return;
      const r = world.getBoundingClientRect();
      addNode(t, (e.clientX - r.left) / zoom - 20, (e.clientY - r.top) / zoom - 14);
    });

    function addNode(type, x, y) {
      let i = g.nodes.length + 1; while (g.nodes.some((n) => n.id === "n" + i)) i++;
      const cfg = {};
      (F[type] || []).forEach((f) => { if (f.def !== undefined) cfg[f.k] = f.def; });
      const n = { id: "n" + i, type, cfg, x: Math.max(0, Math.round(x)), y: Math.max(0, Math.round(y)) };
      // dropped next to a selected block with a free exit: link them
      if (sel && !type.startsWith("when.")) {
        const s = g.nodes.find((m) => m.id === sel);
        if (s) { const port = s.type.startsWith("if.") ? (g.edges.some((e) => e.from === s.id && e.port === "yes") ? "no" : "yes") : "out";
          if (!g.edges.some((e) => e.from === s.id && e.port === port) || s.type.startsWith("do.")) g.edges.push({ from: s.id, port, to: n.id }); }
      }
      g.nodes.push(n); dirty = true; select(n.id); draw();
    }

    // ------------------------------------------------------------------ drawing
    function portY(n, port) { return port === "no" ? 52 : port === "yes" ? 22 : 17; }
    function draw() {
      $$(".io-node", world).forEach((x) => x.remove());
      const ran = new Set((lastRun || []).filter((x) => x.ok).map((x) => x.node));
      const bad = new Set((lastRun || []).filter((x) => !x.ok).map((x) => x.node));
      for (const n of g.nodes) {
        const p = PAL[n.type] || { label: n.type, icon: "bi-question", group: n.type.split(".")[0] };
        const gk = n.type.split(".")[0];
        const el = document.createElement("div");
        el.className = `io-node ${gk} ${sel === n.id ? "sel" : ""} ${ran.has(n.id) ? "ran" : ""} ${bad.has(n.id) ? "bad" : ""}`;
        el.style.left = n.x + "px"; el.style.top = n.y + "px"; el.dataset.id = n.id;
        const ports = gk === "if" ? ["yes", "no"] : ["out"];
        el.innerHTML = `<div class="hd"><i class="bi ${esc(p.icon)}"></i>${GROUPS[gk][0]} · ${esc(p.label)}<i class="bi bi-x-lg x" title="Remove"></i></div>
          <div class="bd">${summary(n)}${bad.has(n.id) ? `<div class="warn small mt-1">${esc((lastRun.find((x) => x.node === n.id) || {}).note || "")}</div>` : ""}</div>
          ${gk !== "when" ? '<span class="io-port in" title="In"></span>' : ""}
          ${ports.map((pt) => `<span class="io-port out ${pt}" data-port="${pt}" style="top:${portY(n, pt) - 8}px" title="Drag to the next block">${pt !== "out" ? `<span class="pl">${pt}</span>` : ""}</span>`).join("")}`;
        world.appendChild(el);
        el.addEventListener("mousedown", (e) => { if (!e.target.closest(".io-port,.x")) select(n.id); });
        el.querySelector(".x").onclick = (e) => { e.stopPropagation(); removeNode(n.id); };
        dragMove(el, n);
        $$(".io-port.out", el).forEach((pe) => dragWire(pe, n));
      }
      drawWires();
      const probs = problems();
      $("#fProb").textContent = probs[0] || "";
      if (!g.nodes.length) world.insertAdjacentHTML("beforeend", '<div class="io-node" style="left:40px;top:40px;width:320px;pointer-events:none"><div class="bd">Drag a <b style="color:var(--io-when)">WHEN</b> block from the left to start, then <b style="color:var(--io-if)">IF</b> and <b style="color:var(--io-do)">THEN</b> blocks — and link them with the dots.</div></div>');
    }
    function nodeEl(id) { return world.querySelector(`.io-node[data-id="${id}"]`); }
    function drawWires(temp) {
      const paths = g.edges.map((e, i) => {
        const a = g.nodes.find((n) => n.id === e.from), b = g.nodes.find((n) => n.id === e.to);
        if (!a || !b) return "";
        const x1 = a.x + W, y1 = a.y + portY(a, e.port || "out"), x2 = b.x, y2 = b.y + 17;
        const dx = Math.max(40, Math.abs(x2 - x1) / 2);
        return `<path class="${e.port || "out"}" data-i="${i}" d="M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}"><title>Click to remove this link</title></path>`;
      }).join("");
      wires.innerHTML = paths + (temp || "");
      $$("path[data-i]", wires).forEach((p) => p.onclick = () => { g.edges.splice(+p.dataset.i, 1); dirty = true; draw(); });
    }
    function dragMove(el, n) {
      const hd = el.querySelector(".hd");
      hd.addEventListener("mousedown", (e) => {
        if (e.target.closest(".x")) return;
        e.preventDefault();
        const sx = e.clientX, sy = e.clientY, ox = n.x, oy = n.y;
        const mv = (ev) => { n.x = Math.max(0, Math.round(ox + (ev.clientX - sx) / zoom)); n.y = Math.max(0, Math.round(oy + (ev.clientY - sy) / zoom)); el.style.left = n.x + "px"; el.style.top = n.y + "px"; drawWires(); dirty = true; };
        const up = () => { document.removeEventListener("mousemove", mv); document.removeEventListener("mouseup", up); };
        document.addEventListener("mousemove", mv); document.addEventListener("mouseup", up);
      });
    }
    function dragWire(pe, n) {
      pe.addEventListener("mousedown", (e) => {
        e.preventDefault(); e.stopPropagation();
        const port = pe.dataset.port;
        const r0 = world.getBoundingClientRect();
        const x1 = n.x + W, y1 = n.y + portY(n, port);
        const mv = (ev) => {
          const x2 = (ev.clientX - r0.left) / zoom, y2 = (ev.clientY - r0.top) / zoom;
          drawWires(`<path class="temp" d="M${x1},${y1} C${x1 + 60},${y1} ${x2 - 60},${y2} ${x2},${y2}"/>`);
        };
        const up = (ev) => {
          document.removeEventListener("mousemove", mv); document.removeEventListener("mouseup", up);
          const target = document.elementFromPoint(ev.clientX, ev.clientY);
          const ne = target && target.closest(".io-node");
          if (ne && ne.dataset.id && ne.dataset.id !== n.id) {
            const to = g.nodes.find((m) => m.id === ne.dataset.id);
            if (to.type.startsWith("when.")) C.toast("A WHEN block starts a flow: nothing leads into it.", "error");
            else if (!g.edges.some((x) => x.from === n.id && x.to === to.id && (x.port || "out") === port)) { g.edges.push({ from: n.id, port, to: to.id }); dirty = true; }
          }
          draw();
        };
        document.addEventListener("mousemove", mv); document.addEventListener("mouseup", up);
      });
    }
    function removeNode(id) {
      g.nodes = g.nodes.filter((n) => n.id !== id); g.edges = g.edges.filter((e) => e.from !== id && e.to !== id);
      if (sel === id) sel = null; dirty = true; draw(); props();
    }
    document.addEventListener("keydown", (e) => {
      if ((e.key === "Delete" || e.key === "Backspace") && sel && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); removeNode(sel); }
      if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(); }
    });
    function setZoom(z) { zoom = Math.min(1.6, Math.max(0.4, z)); world.style.transform = `scale(${zoom})`; }
    $$("[data-z]", root).forEach((b) => b.onclick = () => { const z = +b.dataset.z; if (z) setZoom(zoom + z * 0.15); else tidy(); });
    function tidy() {   // columns by distance from a WHEN block
      const depth = {}; const q = g.nodes.filter((n) => n.type.startsWith("when.")).map((n) => [n.id, 0]);
      while (q.length) { const [id, d] = q.shift(); if (depth[id] !== undefined && depth[id] >= d) continue; depth[id] = d; g.edges.filter((e) => e.from === id).forEach((e) => q.push([e.to, d + 1])); }
      const rows = {};
      g.nodes.forEach((n) => { const d = depth[n.id] ?? 0; rows[d] = (rows[d] || 0) + 1; n.x = 40 + d * 260; n.y = 40 + (rows[d] - 1) * 140; });
      dirty = true; draw();
    }

    // ------------------------------------------------------------------ the block's settings
    function select(id) { sel = id; $$(".io-node", world).forEach((x) => x.classList.toggle("sel", x.dataset.id === id)); props(); }
    function props() {
      const box = $("#fProps");
      const n = g.nodes.find((x) => x.id === sel);
      if (!n) {
        box.innerHTML = `<div class="small text-secondary mb-2">Click a block to set it up. Double-click a block in the list to add it.</div>
          <label>Description</label><textarea class="form-control form-control-sm" rows="2" id="fDesc">${esc(rule.description || "")}</textarea>
          <div class="fw-semibold small mt-3 mb-1">Last runs ${r.waiting ? `<span class="badge text-bg-warning">${r.waiting} waiting</span>` : ""}</div>
          <div class="io-trace">${(r.runs || []).slice(0, 12).map((x) => `<details><summary class="${x.ok ? "" : "text-danger"}">${C.when(x.at)} · ${esc(x.trigger)}${x.test ? " (test)" : ""}</summary><ul class="ps-3 mb-1">${x.trace.map((t) => `<li class="${t.ok ? "" : "bad"}">${esc((g.nodes.find((m) => m.id === t.node) || {}).type || t.node)}: ${esc(t.note)}</li>`).join("")}</ul></details>`).join("") || '<span class="text-secondary">Never ran yet.</span>'}</div>`;
        $("#fDesc").oninput = (e) => { rule.description = e.target.value; dirty = true; };
        return;
      }
      const p = PAL[n.type] || {};
      const c = n.cfg = n.cfg || {};
      const fields = F[n.type] || [];
      box.innerHTML = `<div class="d-flex align-items-center gap-2 mb-1"><i class="bi ${esc(p.icon)}"></i><b>${esc(p.label)}</b></div>${p.help ? `<div class="help mb-2">${esc(p.help)}</div>` : ""}<div id="fFields"></div>
        ${!fields.length ? '<div class="small text-secondary">Nothing to set.</div>' : ""}
        <button class="btn btn-sm btn-outline-danger mt-3" id="fDel"><i class="bi bi-trash"></i> Remove the block</button>`;
      const ff = $("#fFields", box);
      const render = () => {
        ff.innerHTML = fields.filter((f) => !f.show || f.show(c)).map((f) => {
          const v = c[f.k] ?? (f.def !== undefined ? f.def : "");
          const lst = typeof f.list === "function" ? f.list(c) : f.list;
          const dl = lst && lst.length ? `<datalist id="dl_${f.k}">${lst.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>` : "";
          let inp = "";
          if (f.t === "select") inp = `<select class="form-select form-select-sm" data-k="${f.k}">${f.o(c).map(([a, b]) => `<option value="${esc(a)}" ${String(v) === String(a) ? "selected" : ""}>${esc(b)}</option>`).join("")}</select>`;
          else if (f.t === "multi") inp = `<select class="form-select form-select-sm" data-k="${f.k}" multiple size="${Math.min(6, Math.max(3, f.o(c).length))}">${f.o(c).map(([a, b]) => `<option value="${esc(a)}" ${arr(v).includes(a) ? "selected" : ""}>${esc(b)}</option>`).join("")}</select>`;
          else if (f.t === "checks") inp = `<div class="d-flex flex-wrap gap-2">${f.o(c).map(([a, b]) => `<label class="form-check small"><input type="checkbox" class="form-check-input" data-ck="${f.k}" value="${esc(a)}" ${arr(v).includes(a) ? "checked" : ""}> ${esc(b)}</label>`).join("")}</div>`;
          else if (f.t === "days") inp = `<div class="d-flex flex-wrap gap-2">${DAYS.map((d, i) => `<label class="form-check small"><input type="checkbox" class="form-check-input" data-ck="${f.k}" value="${i}" ${!(Array.isArray(v) && v.length) || v.map(Number).includes(i) ? "checked" : ""}> ${d}</label>`).join("")}</div>`;
          else if (f.t === "bool") return `<div class="form-check form-switch mt-2"><input class="form-check-input" type="checkbox" data-k="${f.k}" id="b_${f.k}" ${v ? "checked" : ""}><label class="form-check-label small" for="b_${f.k}">${esc(f.l)}</label></div>`;
          else if (f.t === "textarea") inp = `<textarea class="form-control form-control-sm" rows="3" data-k="${f.k}">${esc(v)}</textarea>`;
          else if (f.t === "time+") inp = `<div class="d-flex gap-1"><select class="form-select form-select-sm" data-sun style="max-width:120px"><option value="">a time</option><option value="sunrise" ${v === "sunrise" ? "selected" : ""}>sunrise</option><option value="sunset" ${v === "sunset" ? "selected" : ""}>sunset</option></select>
            <input type="time" class="form-control form-control-sm ${["sunrise", "sunset"].includes(v) ? "d-none" : ""}" data-k="${f.k}" value="${["sunrise", "sunset"].includes(v) ? "" : esc(v)}"></div>`;
          else inp = `<input type="${f.t === "number" ? "number" : f.t === "time" ? "time" : "text"}" class="form-control form-control-sm" data-k="${f.k}" value="${esc(v)}" ${dl ? `list="dl_${f.k}"` : ""}>${dl}`;
          return `<label>${esc(f.l)}</label>${inp}${f.help ? `<div class="help">${esc(f.help)}</div>` : ""}`;
        }).join("");
        $$("[data-k]", ff).forEach((x) => x.addEventListener(x.tagName === "SELECT" || x.type === "checkbox" ? "change" : "input", () => {
          const f = fields.find((y) => y.k === x.dataset.k);
          c[f.k] = x.type === "checkbox" ? x.checked : x.multiple ? $$("option:checked", x).map((o) => o.value) : f.t === "number" ? (x.value === "" ? "" : +x.value) : x.value;
          dirty = true; refreshNode(n);
          if (x.tagName === "SELECT") render();
        }));
        $$("[data-ck]", ff).forEach((x) => x.onchange = () => {
          const k = x.dataset.ck; c[k] = $$(`[data-ck="${k}"]`, ff).filter((y) => y.checked).map((y) => (k === "days" ? +y.value : y.value)); dirty = true; refreshNode(n);
        });
        const sun = $("[data-sun]", ff);
        if (sun) sun.onchange = () => { c.at = sun.value || "08:00"; dirty = true; refreshNode(n); render(); };
      };
      render();
      $("#fDel", box).onclick = () => removeNode(n.id);
    }
    function refreshNode(n) { const el = nodeEl(n.id); if (el) el.querySelector(".bd").innerHTML = summary(n); }
    function problems() {
      const out = [];
      if (!g.nodes.some((n) => n.type.startsWith("when."))) out.push("Add a WHEN block.");
      if (g.nodes.length > 1 && !g.edges.length) out.push("Link the blocks with the dots.");
      g.nodes.forEach((n) => { if (n.type === "do.thing" && !(n.cfg || {}).thing) out.push("A “switch a device” block has no device."); });
      return out;
    }

    // ------------------------------------------------------------------ save and test
    async function save(quiet) {
      try {
        const res = await I.post(`rules/${rid}`, { name: $("#fName").value, enabled: $("#fOn").checked, cooldown: +$("#fCool").value || 0, description: rule.description || "", graph: g });
        rule = res.rule; r.runs = res.runs; r.waiting = res.waiting; dirty = false;
        if ($("#fOn").checked && !rule.enabled) { $("#fOn").checked = false; C.toast("Saved, but left off: " + rule.problems.join(" "), "error"); }
        else if (!quiet) C.toast("Saved");
        return true;
      } catch (e) { C.fail(e); return false; }
    }
    $("#fSave").onclick = () => save();
    ["fName", "fCool"].forEach((id) => $("#" + id).oninput = () => (dirty = true));
    $("#fOn").onchange = () => save();
    $("#fTest").onclick = async () => {
      if (!(await save(true))) return;
      const start = sel && (g.nodes.find((n) => n.id === sel) || {}).type?.startsWith("when.") ? sel : undefined;
      try {
        const res = await I.post(`rules/${rid}`, { action: "test", node: start });
        lastRun = res.run.trace; draw();
        C.toast(res.run.ok ? "Test ran — the lit blocks did their work" : "Test: a block failed (in red)", res.run.ok ? "" : "error");
        const rr = await I.get(`rules/${rid}`); r.runs = rr.runs; r.waiting = rr.waiting; if (!sel) props();
      } catch (e) { C.fail(e); }
    };
    window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
    canvas.addEventListener("mousedown", (e) => { if (e.target === canvas || e.target === world || e.target === wires) select(null); });
    // the whole flow in view when it opens
    const maxX = g.nodes.reduce((m, n) => Math.max(m, n.x + W + 40), 0), maxY = g.nodes.reduce((m, n) => Math.max(m, n.y + 120), 0);
    if (maxX > canvas.clientWidth || maxY > canvas.clientHeight) setZoom(Math.min(canvas.clientWidth / maxX, canvas.clientHeight / maxY, 1));
    draw(); props();
  };
})();
