/* EHS Social — the LBE wallet page (/social/). Phones first. */
(function () {
  "use strict";
  const API = "/api/v1/social/";
  const root = document.getElementById("sw");
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => (document.cookie.match(/(?:^|; )(?:ehs_csrf|csrftoken)=([^;]+)/) || [])[1] || "";
  const S = { chain: null, w: null, tab: "wallet", poll: null, busy: false };

  async function req(method, path, body) {
    let r;
    try {
      r = await fetch(API + path, { method, credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
        body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (e) { throw new Error("The box cannot be reached."); }
    let j = {}; try { j = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) { const er = new Error(j.error || "The box answered " + r.status); er.status = r.status; throw er; }
    return j;
  }
  const ago = (ts) => {
    const s = Date.now() / 1000 - ts;
    if (s < 60) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago"; if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(ts * 1000).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  };
  function toast(msg, bad) {
    const t = document.createElement("div");
    t.className = `position-fixed start-50 translate-middle-x px-3 py-2 rounded-3 shadow ${bad ? "bg-danger" : "bg-dark"} text-white`;
    t.style.cssText = "bottom:5.5rem;z-index:3000;max-width:90vw;font-size:.9rem"; t.textContent = msg;
    document.body.appendChild(t); setTimeout(() => t.remove(), bad ? 6000 : 3000);
  }
  function modal(title, body, ok, onOk) {
    const el = document.createElement("div"); el.className = "modal fade sw"; el.tabIndex = -1; el.style.color = "#0d1f17";
    el.innerHTML = `<div class="modal-dialog modal-dialog-centered"><div class="modal-content"><div class="modal-header"><h5 class="modal-title fw-bold">${title}</h5>
      <button class="btn-close" data-bs-dismiss="modal"></button></div><div class="modal-body">${body}</div>
      ${ok ? `<div class="modal-footer"><button class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-success" data-ok>${ok}</button></div>` : ""}</div></div>`;
    document.body.appendChild(el);
    const m = new bootstrap.Modal(el); el.addEventListener("hidden.bs.modal", () => el.remove());
    const b = el.querySelector("[data-ok]");
    if (b) b.onclick = async () => { b.disabled = true; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
      try { if ((await onOk(el)) !== false) m.hide(); } catch (e) { toast(e.message, true); } finally { b.disabled = false; b.textContent = ok; } };
    m.show(); return { el, close: () => m.hide() };
  }

  // ---------------------------------------------------------------- screens
  function top(extra) {
    return `<div class="sw-top"><span class="logo">E</span><div><b>${esc(S.chain && S.chain.network || "EHS Social")}</b>
      <small>${esc(S.chain && S.chain.params && S.chain.params.symbol || "LBE")} wallet · anonymous</small></div><span class="ms-auto">${extra || ""}</span></div>`;
  }
  function chainLine() {
    const c = S.chain; if (!c || !c.joined) return "";
    return `<div class="sw-chain"><i class="bi bi-shield-check"></i> Block ${c.height.toLocaleString()} · ${c.validators.length} box${c.validators.length === 1 ? "" : "es"} keep the ledger
      ${c.checked ? ` · checked ${ago(new Date(c.checked) / 1000)}` : ""}</div>`;
  }
  function notJoined() {
    root.innerHTML = top() + `<div class="sw-card text-center"><i class="bi bi-diagram-3" style="font-size:2.4rem;color:#0b7a4b"></i>
      <h5 class="mt-2">This box is not on the network yet</h5><p class="text-muted mb-0">Its administrator joins it in <b>EHS Social › Network &amp; ledger</b>.</p></div>`;
  }
  function welcome() {
    root.innerHTML = top() + `
      <div class="sw-card"><h5><i class="bi bi-wallet2"></i> Open your wallet</h5>
        <input class="form-control mb-2" id="nk" placeholder="Your nickname, e.g. SwiftBaobab-4821" autocomplete="username" autocapitalize="none">
        <input class="form-control mb-3" id="pw" type="password" placeholder="Password" autocomplete="current-password">
        <button class="btn btn-success btn-lg w-100" id="go">Open</button></div>
      <div class="sw-card"><h5><i class="bi bi-plus-circle"></i> New here?</h5>
        <p class="text-muted small mb-2">You get a wallet with a nickname the box makes up — no name, no phone number, no email. Only your password unlocks it.</p>
        <button class="btn btn-outline-success btn-lg w-100" id="new">Make my wallet</button></div>` + chainLine();
    const go = async () => {
      const b = root.querySelector("#go"); b.disabled = true;
      try { S.w = (await req("POST", "wallet/login", { nickname: root.querySelector("#nk").value, password: root.querySelector("#pw").value })).wallet; draw(); }
      catch (e) { toast(e.message, true); } finally { b.disabled = false; }
    };
    root.querySelector("#go").onclick = go;
    root.querySelector("#pw").onkeydown = (e) => { if (e.key === "Enter") go(); };
    root.querySelector("#new").onclick = () => modal("Make your wallet", `
      <div class="sw-warn mb-3"><i class="bi bi-exclamation-triangle"></i> Your password is the only key. <b>Nobody can recover it</b> — not the box, not the network.</div>
      <input class="form-control mb-2" id="p1" type="password" placeholder="Password (8 or more characters)" autocomplete="new-password">
      <input class="form-control" id="p2" type="password" placeholder="The same password again" autocomplete="new-password">`, "Make it", async (el) => {
        const p1 = el.querySelector("#p1").value;
        if (p1 !== el.querySelector("#p2").value) { toast("The two passwords differ.", true); return false; }
        S.w = (await req("POST", "wallet/new", { password: p1 })).wallet;
        setTimeout(() => modal("Your wallet is ready", `<p class="mb-1">Your nickname is</p><div class="sw-nick">${esc(S.w.nickname)}</div>
          <p class="small text-muted mt-2 mb-0">Write it down with your password: you open your wallet with both, on any box of the network that keeps it (this one).</p>`), 400);
        draw();
      });
  }
  function balanceCard(w) {
    return `<div class="sw-bal"><div class="nick"><i class="bi bi-incognito"></i> ${esc(w.nickname)}${w.role === "issuer" ? ' <span class="badge text-bg-light">issuer</span>' : ""}</div>
      <div class="id">${esc(w.id)}</div><div class="amt">${esc(w.balance_text)}</div>
      <div class="sub">${w.pending.length ? `${esc(w.available_text)} available · ${w.pending.length} waiting for a block` : `Fee per transaction: ${esc(w.fee_text)}`}</div>
      <div class="sw-acts"><button class="main" data-a="send"><i class="bi bi-send"></i> Send</button><button data-a="receive"><i class="bi bi-qr-code"></i> Receive</button></div></div>`;
  }
  function row(e) {
    const inn = e.amount > 0, fee = e.kind === "fee";
    const what = e.kind === "supply" ? "Fixed supply (block 0)" : fee ? (inn ? "Fee earned by this box" : "Network fee") : inn ? `From ${esc(e.other_name)}` : `To ${esc(e.other_name)}`;
    return `<div class="sw-row"><span class="ic ${fee ? "fee" : inn ? "in" : "out"}"><i class="bi ${fee ? "bi-receipt" : inn ? "bi-arrow-down-left" : "bi-arrow-up-right"}"></i></span>
      <div class="w"><b>${what}</b><small>${e.memo && !fee ? esc(e.memo) + " · " : ""}block ${e.height} · ${ago(e.at)}</small></div>
      <span class="v ${inn ? "in" : "out"}">${inn ? "+" : "−"}${esc(e.amount_text)}</span></div>`;
  }
  function walletScreen() {
    const w = S.w;
    const waiting = w.pending.map((t) => `<div class="sw-row"><span class="ic wait"><i class="bi bi-clock"></i></span>
      <div class="w"><b>${t.type === "transfer" ? `To ${esc(t.to_name)}` : t.type === "profile" ? "Putting your nickname on the ledger" : esc(t.type)}</b><small>waiting for the next block…</small></div>
      ${t.amount_text ? `<span class="v out">−${esc(t.amount_text)}</span>` : ""}</div>`).join("") +
      w.incoming.map((t) => `<div class="sw-row"><span class="ic wait"><i class="bi bi-clock"></i></span><div class="w"><b>From ${esc(t.from_name)}</b><small>arriving with the next block…</small></div>
      <span class="v in">+${esc(t.amount_text)}</span></div>`).join("");
    root.innerHTML = top(`<button class="btn btn-sm btn-outline-light" id="out"><i class="bi bi-box-arrow-right"></i></button>`) + balanceCard(w) +
      (waiting ? `<div class="sw-sec">On its way</div><div class="sw-list">${waiting}</div>` : "") +
      `<div class="sw-sec">History</div><div class="sw-list">${w.history.map(row).join("") || `<div class="sw-empty">Nothing yet. Share your nickname to receive LBE.</div>`}</div>` + chainLine();
    root.querySelector("#out").onclick = async () => { await req("POST", "wallet/logout"); S.w = null; draw(); };
    root.querySelectorAll("[data-a]").forEach((b) => (b.onclick = () => (b.dataset.a === "send" ? send() : receive())));
  }
  function send(prefill) {
    const w = S.w;
    const d = modal("Send " + esc(w.symbol), `
      <label class="form-label small text-muted">To (nickname)</label><input class="form-control" id="to" autocapitalize="none" autocomplete="off" value="${esc(prefill || "")}"><div id="sug"></div>
      <label class="form-label small text-muted mt-2">Amount</label><input class="form-control" id="am" inputmode="decimal" placeholder="0.00">
      <label class="form-label small text-muted mt-2">Note (optional, public on the ledger)</label><input class="form-control" id="me" maxlength="140">
      <label class="form-label small text-muted mt-2">Your password (it signs the payment)</label><input class="form-control" id="pw" type="password" autocomplete="current-password">
      <div class="small text-muted mt-2">You have ${esc(w.available_text)} · fee ${esc(w.fee_text)} goes to the box that records it.</div>`, "Send", async (el) => {
        if (S.busy) return false; S.busy = true;
        try {
          const r = await req("POST", "wallet/send", { to: el.querySelector("#to").value, amount: el.querySelector("#am").value, memo: el.querySelector("#me").value, password: el.querySelector("#pw").value });
          S.w = r.wallet; toast(`Sent — it is final with the next block`); draw();
        } finally { S.busy = false; }
      });
    const to = d.el.querySelector("#to"), sug = d.el.querySelector("#sug"); let t;
    to.oninput = () => { clearTimeout(t); t = setTimeout(async () => {
      const r = await req("GET", "lookup?q=" + encodeURIComponent(to.value)).catch(() => ({ people: [] }));
      sug.innerHTML = r.people.length ? `<div class="sw-sug">${r.people.filter((p) => p.nickname !== w.nickname).map((p) => `<div data-n="${esc(p.nickname)}"><b>${esc(p.nickname)}</b> <small class="text-muted">${esc(p.id)}</small></div>`).join("")}</div>` : "";
      sug.querySelectorAll("[data-n]").forEach((x) => (x.onclick = () => { to.value = x.dataset.n; sug.innerHTML = ""; d.el.querySelector("#am").focus(); }));
    }, 250); };
  }
  function receive() {
    const w = S.w;
    const d = modal("Receive " + esc(w.symbol), `<p class="text-center mb-1 small text-muted">Your nickname</p><div class="sw-nick text-center">${esc(w.nickname)}</div>
      <img class="sw-qr" src="${API}qr/${encodeURIComponent(w.nickname)}" alt="QR code of your nickname">
      <button class="btn btn-light w-100" id="cp"><i class="bi bi-clipboard"></i> Copy my nickname</button>
      <details class="mt-3 small"><summary>Back up my wallet key</summary><p class="mt-2 text-muted">With the key, the wallet can be opened on another box even if this one is lost. Anyone who has it can spend your LBE — keep it secret.</p>
      <input class="form-control mb-2" id="pw" type="password" placeholder="Your password"><button class="btn btn-sm btn-outline-danger" id="ex">Show my key</button><div id="key" class="sn-mono mt-2"></div></details>`);
    d.el.querySelector("#cp").onclick = () => navigator.clipboard && navigator.clipboard.writeText(w.nickname).then(() => toast("Copied"));
    d.el.querySelector("#ex").onclick = async () => {
      try { const r = await req("POST", "wallet/export", { password: d.el.querySelector("#pw").value }); d.el.querySelector("#key").textContent = r.private_key; }
      catch (e) { toast(e.message, true); }
    };
  }
  function explorer() {
    const c = S.chain;
    root.innerHTML = top() + `<div class="sw-card"><h5><i class="bi bi-boxes"></i> The ledger</h5>
      <div class="row g-2 small"><div class="col-6 text-muted">Height</div><div class="col-6 text-end fw-bold">${c.height.toLocaleString()}</div>
      <div class="col-6 text-muted">Fixed supply</div><div class="col-6 text-end fw-bold">${esc(c.supply_text)}</div>
      <div class="col-6 text-muted">In circulation</div><div class="col-6 text-end fw-bold">${esc(c.circulating_text)}</div>
      <div class="col-6 text-muted">Fee</div><div class="col-6 text-end fw-bold">${esc(c.fee_text)}</div>
      <div class="col-6 text-muted">Wallets</div><div class="col-6 text-end fw-bold">${c.accounts}</div>
      <div class="col-6 text-muted">Boxes keeping it</div><div class="col-6 text-end fw-bold">${c.validators.length}</div></div>
      ${c.last_repair ? `<div class="sw-warn mt-3 small"><i class="bi bi-shield-exclamation"></i> ${esc(c.last_repair)}</div>` : ""}</div>
      <div class="sw-sec">Latest blocks</div><div class="sw-list">${c.blocks.map((b) => `<div class="sw-row" data-h="${b.height}" style="cursor:pointer">
        <span class="ic fee"><i class="bi bi-box"></i></span><div class="w"><b>Block ${b.height.toLocaleString()}</b><small class="sw-blk">${b.hash.slice(0, 20)}… · by ${esc(b.proposer)}</small></div>
        <span class="small text-muted">${b.txs} tx · ${ago(b.ts)}</span></div>`).join("")}</div>` + chainLine();
    root.querySelectorAll("[data-h]").forEach((x) => (x.onclick = async () => {
      const b = await req("GET", "chain/block/" + x.dataset.h);
      modal(`Block ${b.height}`, `<div class="sn-mono mb-2">${esc(b.hash)}</div><div class="small text-muted mb-2">after ${esc(b.prev.slice(0, 16))}… · ${new Date(b.ts * 1000).toLocaleString()} · difficulty ${b.difficulty}</div>
        ${b.transactions.map((t) => `<div class="border-top py-2 small"><b>${esc(t.type)}</b> ${t.type === "transfer" ? `${esc(t.from_name)} → ${esc(t.to_name)} · <b>${esc(t.amount_text)}</b>${t.memo ? ` · “${esc(t.memo)}”` : ""}` : esc(t.from_name)}
        <div class="sn-mono text-muted">${esc(t.hash)}</div></div>`).join("") || '<div class="small text-muted">No transactions (a heartbeat block).</div>'}`);
    }));
  }
  function tabs() {
    let t = document.querySelector(".sw-tabs");
    if (!t) { t = document.createElement("nav"); t.className = "sw-tabs"; document.body.appendChild(t); }
    t.innerHTML = `<button data-t="wallet" class="${S.tab === "wallet" ? "on" : ""}"><i class="bi bi-wallet2"></i>Wallet</button>
      <button data-t="ledger" class="${S.tab === "ledger" ? "on" : ""}"><i class="bi bi-boxes"></i>Ledger</button>`;
    t.querySelectorAll("button").forEach((b) => (b.onclick = () => { S.tab = b.dataset.t; draw(); }));
  }
  function draw() {
    if (!S.chain || !S.chain.joined) return notJoined();
    tabs();
    if (S.tab === "ledger") return explorer();
    if (!S.w) return welcome();
    walletScreen();
  }
  async function refresh(first) {
    try {
      S.chain = await req("GET", "chain");
      if (S.chain.joined) { try { S.w = (await req("GET", "wallet/me")).wallet; } catch (e) { if (e.status === 401) S.w = null; } }
      if (first || !document.querySelector(".modal.show")) draw();
    } catch (e) { if (first) root.innerHTML = top() + `<div class="sw-card">${esc(e.message)}</div>`; }
  }
  refresh(true);
  S.poll = setInterval(() => { if (document.visibilityState === "visible") refresh(false); }, 6000);
})();
