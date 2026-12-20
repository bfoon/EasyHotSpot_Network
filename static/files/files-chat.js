/* EasyHotSpot Files — chat (/files/chat/). Full-quality attachments of any size, resumable; replies, reactions,
   edits, delete for everyone, read receipts, typing, media drawer, search. */
(function () {
  "use strict";
  const EHF = window.EHF, $ = EHF.$, $$ = EHF.$$, esc = EHF.esc;
  const linkify = (t) => esc(t).replace(/\bhttps?:\/\/[^\s<]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`)
    .replace(/\*([^*\n]+)\*/g, "<b>$1</b>").replace(/_([^_\n]+)_/g, "<i>$1</i>");
  const day = (iso) => { const d = new Date(iso), t = new Date(), y = new Date(Date.now() - 864e5);
    if (d.toDateString() === t.toDateString()) return "Today"; if (d.toDateString() === y.toDateString()) return "Yesterday";
    return d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }); };
  const hm = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  EHF.chat = function (root, start) {
    const S = { me: null, chats: [], cur: null, msgs: [], last: null, pending: [], reply: null, poll: null, listPoll: null, typingAt: 0, seen: new Set(), since: new Date().toISOString() };
    window.EHSchatPage = true;                  // this page chimes itself (static/js/ehs-chime.js); the others' toast stays away
    const chime = window.EHSchime || { play() { return false; }, fresh() { return true; }, on() { return false; }, set() {} };
    root.innerHTML = `<div class="fc" id="fc"><div class="fc-list"><div class="top"><input class="form-control" placeholder="Search chats" id="fcQ">
        <button class="btn btn-light" id="fcBell" title="Message sound"><i class="bi bi-bell-fill"></i></button>
        <button class="btn btn-primary" id="fcNew" title="New chat"><i class="bi bi-pencil-square"></i></button></div><div class="fc-convs" id="fcConvs"></div></div>
      <div class="fc-main" id="fcMain"><div class="fc-blank"><div><i class="bi bi-chat-heart"></i><h5 class="fw-bold text-dark mt-2">Private chat on your own server</h5>
        <p class="small">Send photos and videos at full quality, documents of any size, or files already on the server — instantly.<br>Messages are encrypted on the box and never leave it.</p>
        <button class="btn btn-primary" id="fcNew2"><i class="bi bi-plus-lg"></i> Start a chat</button></div></div></div></div>`;
    const fc = $("#fc", root), main = $("#fcMain", root);
    const bell = $("#fcBell", root);
    function drawBell() {
      const on = chime.on();
      bell.innerHTML = `<i class="bi ${on ? "bi-bell-fill" : "bi-bell-slash"}"></i>`;
      bell.title = on ? "Message sound on — click to turn it off on this browser" : "Message sound off — click to turn it on";
      bell.setAttribute("aria-pressed", on ? "true" : "false");
    }
    bell.onclick = () => { chime.set(!chime.on()); if (chime.on()) chime.play("test"); drawBell(); };
    drawBell();

    // ---------------------------------------------------------------- list
    async function loadList() {
      try {
        const r = await EHF.get("chats"); S.chats = r.chats; drawList();
        document.title = (r.unread ? `(${r.unread}) ` : "") + "Chat · EasyHotSpot";
      } catch (e) { $("#fcConvs", root).innerHTML = `<div class="p-3 text-danger small">${esc(e.message)}</div>`; }
    }
    function drawList() {
      const q = $("#fcQ", root).value.toLowerCase();
      const list = S.chats.filter((c) => !q || c.title.toLowerCase().includes(q) || c.people.some((p) => p.name.toLowerCase().includes(q)));
      $("#fcConvs", root).innerHTML = list.length ? list.map((c) => `<div class="fc-conv ${S.cur && S.cur.id === c.id ? "on" : ""}" data-c="${c.id}">
        ${c.kind === "group" ? `<span class="fx-av" style="background:#0c4da2"><i class="bi bi-people-fill"></i></span>` : EHF.avatar(c.title)}
        <div class="info"><div class="t"><b>${esc(c.title)}</b><small>${EHF.ago(c.last_at)}</small></div>
        <div class="p"><span>${c.pinned ? '<i class="bi bi-pin-angle-fill"></i> ' : ""}${esc(c.preview || "No messages yet")}</span>${c.muted ? '<i class="bi bi-bell-slash"></i>' : ""}${c.unread ? `<span class="u">${c.unread}</span>` : ""}</div></div></div>`).join("")
        : `<div class="p-4 text-center text-muted small">${q ? "No chat matches." : "No chats yet. Press ✎ to start one."}</div>`;
      $$("[data-c]", root).forEach((x) => (x.onclick = () => open(x.dataset.c)));
    }
    $("#fcQ", root).oninput = drawList;
    const newChat = async () => {
      const ppl = await EHF.pickPeople({ title: "New chat", multi: true, ok: "Start" });
      if (!ppl) return;
      let body = { users: ppl.map((p) => p.id) };
      if (ppl.length > 1) {
        const t = await EHF.ask("Group name", "Name the group", ppl.map((p) => p.name.split(" ")[0]).join(", "), "Create group");
        if (t === null) return; body = { ...body, title: t, group: true };
      }
      try { const c = (await EHF.post("chats", body)).chat; await loadList(); open(c.id); } catch (e) { EHF.fail(e); }
    };
    $("#fcNew", root).onclick = newChat; $("#fcNew2", root).onclick = newChat;

    // ---------------------------------------------------------------- conversation
    async function open(id) {
      clearInterval(S.poll); S.reply = null; S.pending = []; S.msgs = []; S.last = null;
      try {
        const r = await EHF.get("chats/" + id);
        S.cur = r.chat; S.members = r.members; S.msgs = r.messages; S.more = r.more; S.readUpto = r.read_upto; S.last = r.now;
      } catch (e) { return EHF.fail(e); }
      history.replaceState(null, "", "/files/chat/?c=" + id);
      fc.classList.add("open");
      main.innerHTML = `<div class="fc-head"><button class="btn btn-light btn-sm d-md-none" data-back><i class="bi bi-arrow-left"></i></button>
          ${S.cur.kind === "group" ? `<span class="fx-av" style="background:#0c4da2"><i class="bi bi-people-fill"></i></span>` : EHF.avatar(S.cur.title)}
          <div class="who"><b>${esc(S.cur.title)}</b><small data-sub>${S.cur.kind === "group" ? S.members.map((m) => esc(m.name.split(" ")[0])).join(", ") : esc((S.members.find((m) => m.name === S.cur.title) || {}).title || "")}</small></div>
          <button class="btn btn-light btn-sm" data-h="search" title="Search"><i class="bi bi-search"></i></button>
          <button class="btn btn-light btn-sm" data-h="media" title="Photos & files"><i class="bi bi-images"></i></button>
          <div class="dropdown"><button class="btn btn-light btn-sm" data-bs-toggle="dropdown"><i class="bi bi-three-dots-vertical"></i></button><ul class="dropdown-menu dropdown-menu-end">
            <li><a class="dropdown-item" href="#" data-h="${S.cur.pinned ? "unpin" : "pin"}">${S.cur.pinned ? "Unpin" : "Pin to top"}</a></li>
            <li><a class="dropdown-item" href="#" data-h="${S.cur.muted ? "unmute" : "mute"}">${S.cur.muted ? "Turn notifications on" : "Mute"}</a></li>
            ${S.cur.kind === "group" ? `<li><a class="dropdown-item" href="#" data-h="info">Group members…</a></li>` : ""}
            <li><a class="dropdown-item" href="/files/f/${S.cur.folder}/" target="_blank">Open the shared files folder</a></li>
            <li><hr class="dropdown-divider"></li><li><a class="dropdown-item text-danger" href="#" data-h="leave">${S.cur.kind === "group" ? "Leave group" : "Remove chat"}</a></li></ul></div></div>
        <div class="fc-msgs" id="fcMsgs"></div><div class="fc-typing" id="fcTyping"></div>
        <div class="fc-compose"><div id="fcReply"></div><div class="fc-pending" id="fcPend"></div>
          <div class="row1"><div class="dropdown"><button class="btn btn-light btn-round" data-bs-toggle="dropdown" title="Attach"><i class="bi bi-paperclip"></i></button>
            <ul class="dropdown-menu"><li><a class="dropdown-item" href="#" data-at="pc"><i class="bi bi-upload"></i> From this computer</a></li>
            <li><a class="dropdown-item" href="#" data-at="server"><i class="bi bi-folder2-open"></i> From my files (instant)</a></li></ul></div>
          <textarea class="form-control" rows="1" id="fcText" placeholder="Message — paste or drop files too"></textarea>
          <button class="btn btn-primary btn-round" id="fcSend" title="Send"><i class="bi bi-send-fill"></i></button></div>
          <input type="file" multiple hidden id="fcFile"></div>`;
      const back = $("[data-back]", main); if (back) back.onclick = () => { fc.classList.remove("open"); clearInterval(S.poll); S.cur = null; drawList(); };
      $$("[data-h]", main).forEach((b) => (b.onclick = (e) => { e.preventDefault(); head(b.dataset.h); }));
      wireCompose();
      outbox().filter((o) => o.chat === id).forEach((o) => merge(localMsg(o)));
      drawMsgs(true);
      retryOutbox(id);
      markRead();
      drawList();
      S.poll = setInterval(tick, 2500);
    }

    function drawMsgs(scroll) {
      const box = $("#fcMsgs", main); if (!box) return;
      const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
      let html = S.more ? `<div class="text-center"><button class="btn btn-sm btn-light" data-older>Earlier messages</button></div>` : "";
      let lastDay = "";
      S.msgs.forEach((m) => {
        const d = day(m.at); if (d !== lastDay) { html += `<div class="fc-day">${d}</div>`; lastDay = d; }
        if (m.kind === "system") { html += `<div class="fc-sys">${esc(m.text)}</div>`; return; }
        html += bubble(m);
      });
      if (!S.msgs.length) html += `<div class="fc-sys mt-5"><i class="bi bi-lock"></i> Messages and files here stay on this organisation's server.</div>`;
      box.innerHTML = html;
      if (scroll || nearBottom) {
        box.scrollTop = box.scrollHeight;
        // photos above arrive later and push the last message down: keep the bottom in view while they load
        $$("img", box).forEach((im) => { if (!im.complete) im.addEventListener("load", () => { box.scrollTop = box.scrollHeight; }, { once: true }); });
      }
      $$("[data-m]", box).forEach(wireBubble);
      const older = $("[data-older]", box);
      if (older) older.onclick = async () => {
        const h = box.scrollHeight;
        const r = await EHF.get(`chats/${S.cur.id}?before=${encodeURIComponent(S.msgs[0].at)}`);
        S.msgs = r.messages.concat(S.msgs); S.more = r.more; drawMsgs(false); box.scrollTop = box.scrollHeight - h;
      };
    }
    function attachments(m) {
      const media = m.files.filter((f) => (f.kind === "image" || f.kind === "video")), docs = m.files.filter((f) => !media.includes(f));
      let h = "";
      if (media.length) {
        const show = media.slice(0, 4), n = Math.min(media.length, 4);
        h += `<div class="fc-att n${n}">${show.map((f, i) => `<div class="m" data-view="${m.id}:${f.id}">
          ${f.thumb ? `<img loading="lazy" src="/api/v1/files/files/${f.id}/thumb?size=${n === 1 ? "m" : "s"}">` : `<div class="h-100 d-grid" style="place-items:center;min-height:140px"><i class="bi ${EHF.icon(f.kind)} fs-1"></i></div>`}
          ${f.kind === "video" ? '<div class="play"><i class="bi bi-play-circle-fill"></i></div>' : ""}${i === 3 && media.length > 4 ? `<div class="more">+${media.length - 4}</div>` : ""}</div>`).join("")}</div>`;
      }
      h += docs.map((f) => `<div class="fc-doc" data-view="${m.id}:${f.id}"><i class="bi ${EHF.icon(f.kind)} k-${f.kind}"></i><div class="flex-grow-1"><div class="n">${esc(f.name)}</div>
        <small>${EHF.size(f.size)} · ${esc(f.kind.toUpperCase())}</small></div><a href="/api/v1/files/files/${f.id}/content" title="Download" onclick="event.stopPropagation()"><i class="bi bi-download fs-5"></i></a></div>`).join("");
      return h;
    }
    function bubble(m) {
      const rx = Object.entries(m.reactions || {});
      if (m.local) {
        return `<div class="fc-msg mine fc-local ${m.local}" data-m="${m.id}" id="m-${m.id}"><div class="bub">
          ${m.reply ? `<div class="reply"><b>${esc(m.reply.sender)}</b>${esc(m.reply.text)}</div>` : ""}
          ${m.files.length ? `<div class="small mb-1">${m.files.map((f) => `${f.local ? `<img src="${f.local}" style="max-width:120px;max-height:120px;border-radius:8px;margin:2px">` : `<i class="bi ${EHF.icon(f.kind)}"></i> ${esc(f.name)}`}`).join(" ")}</div>` : ""}
          ${m.text ? `<div class="txt">${linkify(m.text)}</div>` : ""}
          <div class="ft">${hm(m.at)} ${m.local === "failed" ? `<span class="text-danger"><i class="bi bi-exclamation-circle"></i> Not sent</span> <button class="btn btn-link btn-sm p-0" data-retry="${esc(m.client_id)}">Try again</button>`
            : `<i class="bi bi-clock" title="Sending…"></i>`}</div></div></div>`;
      }
      const seen = m.mine && S.readUpto && new Date(S.readUpto) >= new Date(m.at);
      return `<div class="fc-msg ${m.mine ? "mine" : ""} ${m.deleted ? "deleted" : ""}" data-m="${m.id}" id="m-${m.id}">
        ${m.deleted ? "" : `<div class="tools">${EHF.me.reactions.slice(0, 6).map((e) => `<button data-rx="${e}">${e}</button>`).join("")}
          <button data-act="reply" title="Reply"><i class="bi bi-reply"></i></button>
          ${m.files.length ? `<button data-act="save" title="Save to my files"><i class="bi bi-folder-plus"></i></button>` : ""}
          ${m.mine && m.text ? `<button data-act="edit" title="Edit"><i class="bi bi-pencil"></i></button>` : ""}
          ${m.mine || S.cur.admin ? `<button data-act="delete" title="Delete for everyone"><i class="bi bi-trash"></i></button>` : ""}</div>`}
        <div class="bub">${S.cur.kind === "group" && !m.mine ? `<div class="snd">${esc(m.sender)}</div>` : ""}
          ${m.reply ? `<div class="reply" data-jump="${m.reply.id}"><b>${esc(m.reply.sender)}</b>${esc(m.reply.text)}</div>` : ""}
          ${attachments(m)}
          ${m.deleted ? `<div class="txt"><i class="bi bi-slash-circle"></i> This message was deleted</div>` : m.text ? `<div class="txt">${linkify(m.text)}</div>` : ""}
          <div class="ft">${m.edited ? "edited · " : ""}${hm(m.at)}${m.mine && !m.deleted ? ` <i class="bi ${seen ? "bi-check2-all seen" : "bi-check2"}" title="${seen ? "Read" : "Delivered"}"></i>` : ""}</div></div>
        ${rx.length ? `<span class="rx">${rx.map(([e, n]) => `${e}${n > 1 ? n : ""}`).join(" ")}</span>` : ""}</div>`;
    }
    function wireBubble(el) {
      const m = S.msgs.find((x) => x.id === el.dataset.m); if (!m) return;
      const rt = $("[data-retry]", el);
      if (rt) rt.onclick = () => { const o = outbox().find((x) => x.client_id === rt.dataset.retry); if (o) deliver(o); };
      if (m.local) return;
      $$("[data-rx]", el).forEach((b) => (b.onclick = () => act(m, "react", { emoji: b.dataset.rx })));
      $$("[data-act]", el).forEach((b) => (b.onclick = async () => {
        const a = b.dataset.act;
        if (a === "reply") { S.reply = m; drawReply(); $("#fcText", main).focus(); }
        else if (a === "edit") { const t = await EHF.ask("Edit message", "Text", m.text); if (t !== null) act(m, "edit", { text: t }); }
        else if (a === "delete") { if (await EHF.confirm("Delete for everyone?", "The message and its files are removed for everyone in this chat.", "Delete", true)) act(m, "delete"); }
        else if (a === "save") {
          const to = await EHF.pickFolder("Save to", "Save here"); if (!to) return;
          for (const f of m.files) await EHF.post(`files/${f.id}/action`, { action: "save", to });
          EHF.toast(`Saved ${m.files.length} file${m.files.length > 1 ? "s" : ""} — same full quality, no extra space`);
        }
      }));
      $$("[data-view]", el).forEach((x) => (x.onclick = () => {
        const all = S.msgs.filter((mm) => !mm.local).flatMap((mm) => mm.files.map((f) => ({ ...f, key: mm.id + ":" + f.id })));
        EHF.viewer(all, Math.max(0, all.findIndex((f) => f.key === x.dataset.view)), { noInfo: true });
      }));
      const j = $("[data-jump]", el);
      if (j) j.onclick = () => { const t = $("#m-" + j.dataset.jump, main); if (t) { t.scrollIntoView({ block: "center", behavior: "smooth" }); t.classList.add("flash"); setTimeout(() => t.classList.remove("flash"), 1300); } };
    }
    async function act(m, action, extra) {
      try { const r = await EHF.post("messages/" + m.id, { action, ...(extra || {}) }); Object.assign(m, r.message); drawMsgs(false); }
      catch (e) { EHF.fail(e); }
    }

    // ---------------------------------------------------------------- compose
    function drawReply() {
      $("#fcReply", main).innerHTML = S.reply ? `<div class="fc-replying"><i class="bi bi-reply text-success"></i><div><b>${esc(S.reply.sender)}</b> ${esc(S.reply.text || "📎 file")}</div>
        <button class="btn-close" style="font-size:.6rem"></button></div>` : "";
      const x = $("#fcReply .btn-close", main); if (x) x.onclick = () => { S.reply = null; drawReply(); };
    }
    function drawPending() {
      $("#fcPend", main).innerHTML = S.pending.map((p, i) => `<div class="p" title="${esc(p.name)}">${p.preview ? `<img src="${p.preview}">` : `<span><i class="bi ${EHF.icon(EHF.kindOf(p.name))} fs-4"></i><br>${esc(p.name.slice(0, 14))}</span>`}
        <button class="x" data-x="${i}">×</button>${p.state === "up" ? `<span class="pct" style="width:${p.pct || 3}%"></span>` : ""}${p.state === "err" ? '<span class="pct" style="width:100%;background:var(--ehs-red)"></span>' : ""}</div>`).join("");
      $$("[data-x]", main).forEach((b) => (b.onclick = () => { S.pending.splice(+b.dataset.x, 1); drawPending(); }));
    }
    function addLocal(files) {
      for (const f of files) {
        const p = { name: f.name, file: f, state: "up", pct: 0 };
        if (f.type.startsWith("image/") && f.size < 30e6) p.preview = URL.createObjectURL(f);
        S.pending.push(p);
        p.job = EHF.uploader.add(f, { folder: S.cur.folder }).then((r) => { p.id = r.id; p.state = "ok"; drawPending(); return r; }, (e) => { p.state = "err"; drawPending(); EHF.fail(e); });
      }
      drawPending();
    }
    function wireCompose() {
      const ta = $("#fcText", main);
      ta.oninput = () => {
        ta.style.height = "auto"; ta.style.height = Math.min(160, ta.scrollHeight) + "px";
        if (Date.now() - S.typingAt > 3000) { S.typingAt = Date.now(); EHF.post(`chats/${S.cur.id}/action`, { action: "typing" }).catch(() => {}); }
      };
      ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
      ta.onpaste = (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); addLocal(fs); } };
      $("#fcSend", main).onclick = send;
      $("#fcFile", main).onchange = (e) => { addLocal([...e.target.files]); e.target.value = ""; };
      $$("[data-at]", main).forEach((a) => (a.onclick = async (e) => {
        e.preventDefault();
        if (a.dataset.at === "pc") return $("#fcFile", main).click();
        pickServerFiles().then((list) => { if (list) { list.forEach((f) => S.pending.push({ name: f.name, id: f.id, state: "ok", preview: f.thumb ? `/api/v1/files/files/${f.id}/thumb` : "" })); drawPending(); } });
      }));
      const box = $("#fcMsgs", main);
      main.ondragover = (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); box.style.outline = "3px dashed var(--ehs-green)"; } };
      main.ondragleave = () => (box.style.outline = "");
      main.ondrop = (e) => { e.preventDefault(); box.style.outline = ""; addLocal([...e.dataTransfer.files]); };
    }
    // ---------------------------------------------------------------- outbox: a message is kept here until the box has it
    const newId = () => Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
    const OUT = () => "ehf-outbox-" + (EHF.me ? EHF.me.user.id : "");
    const outbox = () => { try { return JSON.parse(localStorage.getItem(OUT()) || "[]"); } catch (e) { return []; } };
    const saveOutbox = (list) => { try { localStorage.setItem(OUT(), JSON.stringify(list)); } catch (e) { /* private mode: memory only */ } };
    const putOut = (o) => saveOutbox(outbox().filter((x) => x.client_id !== o.client_id).concat([o]));
    const dropOut = (cid) => saveOutbox(outbox().filter((x) => x.client_id !== cid));
    function localMsg(o) {
      return { id: "local-" + o.client_id, client_id: o.client_id, local: o.state, kind: "text", at: o.at, mine: true, sender: EHF.me.user.name,
        text: o.text, deleted: false, edited: null, reply: o.reply || null, reactions: {}, files: o.preview || [] };
    }
    function merge(m) {                       // a server message replaces its local copy (same client_id)
      const i = S.msgs.findIndex((x) => x.id === m.id || (m.client_id && x.client_id === m.client_id));
      if (i >= 0) S.msgs[i] = m; else S.msgs.push(m);
    }
    function setSending(on) {
      S.sending = on;
      const b = $("#fcSend", main); if (!b) return;
      b.disabled = on;
      b.innerHTML = on ? '<span class="spinner-border spinner-border-sm"></span>' : '<i class="bi bi-send-fill"></i>';
    }
    async function deliver(o) {
      o.state = "sending"; putOut(o); merge(localMsg(o)); drawMsgs(true);
      try {
        const r = await EHF.post("chats/" + o.chat, { text: o.text, files: o.files, reply_to: o.reply_to, client_id: o.client_id });
        dropOut(o.client_id);
        if (S.cur && S.cur.id === o.chat) { merge(r.message); drawMsgs(true); }
        loadList();
        return true;
      } catch (e) {
        o.state = "failed"; o.error = e.message; putOut(o);
        if (S.cur && S.cur.id === o.chat) { merge(localMsg(o)); drawMsgs(false); }
        return false;
      }
    }
    async function send() {
      if (S.sending) return;                    // one press, one message
      const ta = $("#fcText", main), text = ta.value.trim();
      if (!text && !S.pending.length) return;
      setSending(true);
      const pend = S.pending.slice(); S.pending = []; drawPending();
      const reply = S.reply; S.reply = null; drawReply();
      ta.value = ""; ta.style.height = "auto";
      const o = { client_id: newId(), chat: S.cur.id, text, files: [], reply_to: reply ? reply.id : null, at: new Date().toISOString(), state: "sending",
        reply: reply ? { id: reply.id, sender: reply.sender, text: reply.text || "📎 file" } : null,
        preview: pend.map((p) => ({ id: p.id || "", name: p.name, kind: EHF.kindOf(p.name), size: p.file ? p.file.size : 0, thumb: false, local: p.preview || "" })) };
      putOut(o); merge(localMsg(o)); drawMsgs(true);           // on screen and saved at once
      try {
        await Promise.all(pend.filter((p) => p.job).map((p) => p.job.catch(() => null)));
        o.files = pend.filter((p) => p.state === "ok" && p.id).map((p) => p.id);
        if (!o.text && !o.files.length) { dropOut(o.client_id); S.msgs = S.msgs.filter((m) => m.client_id !== o.client_id); drawMsgs(false); return; }
        await deliver(o);
      } finally { setSending(false); ta.focus(); }
    }
    async function retryOutbox(chatId) {        // left over from a closed page or a lost connection
      for (const o of outbox().filter((x) => !chatId || x.chat === chatId)) {
        if (o.state === "sending" && Date.now() - new Date(o.at) < 15000) continue;   // still on its way from this page
        await deliver(o);
      }
    }
    function pickServerFiles() {
      return new Promise((res) => {
        const chosen = new Map(); let done = false;
        const d = EHF.modal({ title: "Send files from the server", ok: "Send", wide: true, body: `<input class="form-control mb-2" placeholder="Search files…">
          <div class="fx-pick" id="sp" style="max-height:420px"></div><div class="small text-muted mt-2">They are sent at once, at full quality, without using more space.</div>`,
          onOk: () => { done = true; res([...chosen.values()]); } });
        d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(null); });
        const box = d.el.querySelector("#sp"), inp = d.el.querySelector("input");
        const draw = async () => {
          const r = inp.value.trim() ? await EHF.get("search?q=" + encodeURIComponent(inp.value.trim())) : await EHF.get("recent");
          box.innerHTML = r.files.map((f) => `<div class="it ${chosen.has(f.id) ? "on" : ""}" data-f="${f.id}">
            ${f.thumb ? `<img src="/api/v1/files/files/${f.id}/thumb" style="width:34px;height:34px;object-fit:cover;border-radius:6px">` : `<i class="bi ${EHF.icon(f.kind)} k-${f.kind} fs-4"></i>`}
            <div class="flex-grow-1">${esc(f.name)}<br><small class="text-muted">${EHF.size(f.size)} · ${esc(f.folder_name || "")}</small></div></div>`).join("") || `<div class="p-3 small text-muted">Nothing found.</div>`;
          $$("[data-f]", box).forEach((x) => (x.onclick = () => { const f = r.files.find((y) => y.id === x.dataset.f); if (chosen.has(f.id)) chosen.delete(f.id); else chosen.set(f.id, f); x.classList.toggle("on"); }));
        };
        let t; inp.oninput = () => { clearTimeout(t); t = setTimeout(draw, 250); }; draw().catch(EHF.fail);
      });
    }

    // ---------------------------------------------------------------- header actions
    async function head(a) {
      try {
        if (["mute", "unmute", "pin", "unpin"].includes(a)) { await EHF.post(`chats/${S.cur.id}/action`, { action: a }); await loadList(); open(S.cur.id); }
        else if (a === "leave") {
          if (await EHF.confirm(S.cur.kind === "group" ? "Leave the group?" : "Remove this chat?", S.cur.kind === "group" ? "You stop getting its messages." : "It comes back if they write again.", "Yes", true)) {
            await EHF.post(`chats/${S.cur.id}/action`, { action: "leave" }); S.cur = null; clearInterval(S.poll); main.innerHTML = ""; fc.classList.remove("open"); loadList();
          }
        } else if (a === "media") mediaDrawer();
        else if (a === "search") {
          const q = await EHF.ask("Search this chat", "Words or a file name", "", "Search"); if (!q) return;
          const r = await EHF.get(`chats/${S.cur.id}/search?q=${encodeURIComponent(q)}`);
          EHF.modal({ title: `“${esc(q)}”`, ok: null, cancel: "Close", body: r.messages.length ? r.messages.map((m) => `<div class="border-bottom py-2 small" data-go="${m.id}" style="cursor:pointer">
            <b>${esc(m.sender || "")}</b> <span class="text-muted">${new Date(m.at).toLocaleString()}</span><div>${esc(m.text || m.files.map((f) => f.name).join(", "))}</div></div>`).join("") : "Nothing found.",
            onShow: (el) => $$("[data-go]", el).forEach((x) => (x.onclick = () => { const t = $("#m-" + x.dataset.go, main); if (t) { bootstrap.Modal.getInstance(el).hide(); t.scrollIntoView({ block: "center" }); t.classList.add("flash"); } else EHF.toast("Scroll up for earlier messages"); })) });
        } else if (a === "info") groupInfo();
      } catch (e) { EHF.fail(e); }
    }
    async function mediaDrawer() {
      const r = await EHF.get(`chats/${S.cur.id}/media`);
      const media = r.files.filter((f) => f.kind === "image" || f.kind === "video"), docs = r.files.filter((f) => !media.includes(f));
      const d = EHF.modal({ title: "Shared in this chat", ok: null, cancel: "Close", wide: true, body: `
        <div class="fx-section">Photos & videos (${media.length})</div><div class="fx-photos">${media.map((f, i) => `<div class="ph" data-i="${i}">${f.thumb ? `<img src="/api/v1/files/files/${f.id}/thumb">` : ""}</div>`).join("") || '<span class="small text-muted">None</span>'}</div>
        <div class="fx-section mt-3">Documents (${docs.length})</div>${docs.map((f) => `<div class="fc-doc" data-d="${f.id}"><i class="bi ${EHF.icon(f.kind)} k-${f.kind}"></i><div class="flex-grow-1"><div class="n">${esc(f.name)}</div><small>${EHF.size(f.size)} · ${EHF.ago(f.created)}</small></div>
        <a href="/api/v1/files/files/${f.id}/content"><i class="bi bi-download"></i></a></div>`).join("") || '<span class="small text-muted">None</span>'}` });
      $$("[data-i]", d.el).forEach((x) => (x.onclick = () => { d.close(); EHF.viewer(media, +x.dataset.i, { noInfo: true }); }));
    }
    async function groupInfo() {
      const r = await EHF.get("chats/" + S.cur.id);
      const d = EHF.modal({ title: esc(S.cur.title), ok: null, cancel: "Close", body: `${S.cur.admin ? `<div class="d-flex gap-2 mb-3"><button class="btn btn-sm btn-light" data-g="rename"><i class="bi bi-pencil"></i> Rename</button>
        <button class="btn btn-sm btn-light" data-g="add"><i class="bi bi-person-plus"></i> Add people</button></div>` : ""}
        ${r.members.map((m) => `<div class="fx-person">${EHF.avatar(m.name)}<div class="flex-grow-1">${esc(m.name)}${m.admin ? ' <span class="badge text-bg-light">admin</span>' : ""}</div>
        ${S.cur.admin && m.id !== EHF.me.user.id ? `<button class="btn btn-sm btn-link text-danger" data-rm="${m.id}">Remove</button>` : ""}</div>`).join("")}` });
      $$("[data-rm]", d.el).forEach((b) => (b.onclick = async () => { await EHF.post(`chats/${S.cur.id}/action`, { action: "remove", user: +b.dataset.rm }); d.close(); open(S.cur.id); }));
      const g = (k) => $(`[data-g="${k}"]`, d.el);
      if (g("rename")) g("rename").onclick = async () => { const t = await EHF.ask("Group name", "Name", S.cur.title); if (t) { await EHF.post(`chats/${S.cur.id}/action`, { action: "rename", title: t }); d.close(); loadList(); open(S.cur.id); } };
      if (g("add")) g("add").onclick = async () => { const p = await EHF.pickPeople({ title: "Add to the group", multi: true, ok: "Add", exclude: r.members.map((m) => m.id) }); if (p) { await EHF.post(`chats/${S.cur.id}/action`, { action: "add", users: p.map((x) => x.id) }); d.close(); open(S.cur.id); } };
    }

    // ---------------------------------------------------------------- live updates
    async function markRead() { if (S.cur && document.visibilityState === "visible") EHF.post(`chats/${S.cur.id}/action`, { action: "read" }).catch(() => {}); }
    async function tick() {
      if (!S.cur) return;
      try {
        const r = await EHF.get(`chats/${S.cur.id}?after=${encodeURIComponent(S.last)}`);
        S.last = r.now; S.readUpto = r.read_upto;
        let changed = false;
        const incoming = r.messages.filter((m) => !m.mine && !m.deleted && !S.msgs.some((x) => x.id === m.id));
        r.messages.forEach((m) => { merge(m); changed = true; });
        if (incoming.length && !S.cur.muted && incoming.filter((m) => chime.fresh(S.cur.id + "|" + m.at)).length) {
          chime.play(document.visibilityState === "visible" && document.hasFocus() ? "soft" : "message");   // reading it: a soft note
        }
        const ty = $("#fcTyping", main); if (ty) ty.textContent = r.typing.length ? `${r.typing.join(", ")} ${r.typing.length > 1 ? "are" : "is"} typing…` : "";
        if (changed) { drawMsgs(false); markRead(); loadList(); }
        else $$(".fc-msg.mine .ft i.bi-check2", main).forEach((i) => { const el = i.closest("[data-m]"), m = S.msgs.find((x) => x.id === el.dataset.m);
          if (m && S.readUpto && new Date(S.readUpto) >= new Date(m.at)) { i.className = "bi bi-check2-all seen"; } });
      } catch (e) { /* offline for a moment */ }
    }
    async function notify() {
      try {
        const r = await EHF.get("chats/sync?since=" + encodeURIComponent(S.since)); S.since = r.now;
        const fresh = r.messages.filter((m) => !S.cur || m.chat !== S.cur.id || document.visibilityState !== "visible");
        if (r.messages.length) loadList();
        const unheard = fresh.filter((m) => chime.fresh(m.chat + "|" + m.at));
        const played = unheard.length > 0 && chime.play("message");   // another chat, or you are away
        if (fresh.length && "Notification" in window && Notification.permission === "granted" && document.visibilityState !== "visible")
          fresh.slice(-3).forEach((m) => new Notification(m.title, { body: (m.title !== m.sender ? m.sender + ": " : "") + m.text, tag: m.chat, silent: !!played }));
      } catch (e) { /* ignore */ }
    }
    document.addEventListener("visibilitychange", markRead);
    window.addEventListener("online", () => retryOutbox(S.cur ? S.cur.id : null));
    if ("Notification" in window && Notification.permission === "default") setTimeout(() => Notification.requestPermission().catch(() => {}), 4000);
    S.listPoll = setInterval(notify, 6000);

    (async () => {
      try { EHF.me = await EHF.get("me"); } catch (e) { main.innerHTML = `<div class="fc-blank"><div>${esc(e.message)}</div></div>`; return; }
      if (!EHF.me.chat) { root.innerHTML = `<div class="fx-empty"><i class="bi bi-chat-dots"></i><b>Chat is not available for you</b>An administrator can turn it on in File server › People &amp; teams.</div>`; return; }
      await loadList();
      if (start) open(start);
    })();
  };
})();
