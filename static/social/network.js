/* EHS Social — the box administrator's page (/social/network/): create or join (by address or through TapTap), validators,
   TapTap relay, peers, tamper check. */
(function () {
  "use strict";
  const API = "/api/v1/social/";
  const root = document.getElementById("sn");
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => (window.EHS && EHS.csrf && EHS.csrf()) || (document.cookie.match(/(?:^|; )(?:ehs_csrf|csrftoken)=([^;]+)/) || [])[1] || "";
  async function req(method, path, body) {
    const r = await fetch(API + path, { method, credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: body === undefined ? undefined : JSON.stringify(body) });
    let j = {}; try { j = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) throw new Error(j.error || "The box answered " + r.status);
    return j;
  }
  function say(m, bad) {
    const t = document.createElement("div");
    t.className = `toast show align-items-center text-bg-${bad ? "danger" : "dark"} border-0 position-fixed bottom-0 start-50 translate-middle-x mb-3`;
    t.style.zIndex = 3000; t.innerHTML = `<div class="toast-body">${esc(m)}</div>`;
    document.body.appendChild(t); setTimeout(() => t.remove(), bad ? 7000 : 4000);
  }
  const ago = (ts) => { const s = Date.now() / 1000 - ts; return s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; };
  const compact = (c) => new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 2 })
    .format(c.params.supply / 10 ** (c.params.decimals || 0)) + " " + (c.params.symbol || "LBE");
  const form = (el) => Object.fromEntries([...el.querySelectorAll("[name]")].map((i) => [i.name, i.type === "checkbox" ? i.checked : i.value]));

  function setup(s) {
    const rel = (s && s.relay) || {};
    root.innerHTML = `<div class="row g-3">
      <div class="col-lg-6"><div class="ehs-card h-100"><div class="hd"><i class="bi bi-stars"></i> Create the network</div><div class="bd">
        <p class="small text-muted">For the TapTap platform owner, once. This box becomes the network's authority and its first validator.
        You set <b>one total supply</b> — it all goes to the issuer wallet in block 0, and no more LBE can ever be made.</p>
        <form id="cf" class="row g-2">
          <div class="col-8"><label class="form-label small">Network name</label><input class="form-control" name="name" value="EHS Social"></div>
          <div class="col-4"><label class="form-label small">Symbol</label><input class="form-control" name="symbol" value="LBE" maxlength="8"></div>
          <div class="col-8"><label class="form-label small">Total supply (the one big number)</label><input class="form-control" name="supply" inputmode="numeric" value="1,000,000,000"></div>
          <div class="col-4"><label class="form-label small">Decimals</label><input class="form-control" name="decimals" type="number" min="0" max="8" value="2"></div>
          <div class="col-6"><label class="form-label small">Fee per transaction</label><input class="form-control" name="fee" inputmode="decimal" value="0.05">
            <div class="form-text">Paid to the box that records it.</div></div>
          <div class="col-6"><label class="form-label small">Issuer wallet password</label><input class="form-control" name="issuer_password" type="password" autocomplete="new-password">
            <div class="form-text">Locks the whole supply. Nobody can recover it.</div></div>
          <div class="col-6"><label class="form-label small">This box's name</label><input class="form-control" name="node_name" value="Easy Solutions"></div>
          <div class="col-6"><label class="form-label small">Where other boxes reach it</label><input class="form-control" name="url" placeholder="https://box.example.gm"></div>
          <div class="col-12"><button class="btn btn-primary">Create the network</button></div></form></div></div></div>
      <div class="col-lg-6"><div class="ehs-card h-100"><div class="hd"><i class="bi bi-link-45deg"></i> Join a network</div><div class="bd">
        <p class="small text-muted">This box copies the whole ledger from block 0, checks every block and signature, then asks the network's authority
        to let it keep the ledger and record transactions (and earn their fees).</p>
        <h6 class="small fw-bold"><i class="bi bi-cloud-arrow-up"></i> Through TapTap <span class="badge text-bg-success">works behind any NAT</span></h6>
        ${rel.connected ? `<form id="tf" class="row g-2 mb-3">
          <div class="col-12"><select class="form-select" name="chain" id="nets"><option value="">Looking for networks on TapTap…</option></select></div>
          <div class="col-8"><input class="form-control" name="node_name" placeholder="This box's name"></div>
          <div class="col-4"><button class="btn btn-primary w-100" disabled>Join</button></div></form>`
        : `<div class="small text-muted mb-3">Connect this box to TapTap first (<a href="/taptap/">TapTap Network</a>) — then it reaches the other boxes
          through TapTap, with no public address or open port.</div>`}
        <h6 class="small fw-bold"><i class="bi bi-globe2"></i> By a box's address</h6>
        <form id="jf" class="row g-2">
          <div class="col-12"><input class="form-control" name="url" placeholder="https://box.example.gm (a box on the network)"></div>
          <div class="col-6"><input class="form-control" name="node_name" placeholder="This box's name"></div>
          <div class="col-6"><input class="form-control" name="my_url" placeholder="Where other boxes reach this one (optional)"></div>
          <div class="col-12"><button class="btn btn-outline-primary">Join</button></div></form></div></div></div></div>`;
    root.querySelector("#cf").onsubmit = async (e) => {
      e.preventDefault(); const b = e.target.querySelector("button"); b.disabled = true;
      try { const r = await req("POST", "admin/create", form(e.target)); say(`Network created. The issuer wallet is “${r.issuer}” — write it down.`); load(); }
      catch (err) { say(err.message, true); } finally { b.disabled = false; }
    };
    const tf = root.querySelector("#tf");
    if (tf) {
      req("POST", "admin/action", { action: "relay_networks" }).then((r) => {
        const sel = tf.querySelector("#nets");
        sel.innerHTML = r.networks.length ? r.networks.map((n) => `<option value="${esc(n.chain)}"${n.genesis ? "" : " disabled"}>${esc(n.network || "unnamed")}
          · ${n.nodes} box${n.nodes === 1 ? "" : "es"} (${esc(n.boxes.slice(0, 3).join(", "))}) · block ${n.height}</option>`).join("")
          : `<option value="">No network on TapTap yet — create one, or join by address</option>`;
        tf.querySelector("button").disabled = !r.networks.length;
      }).catch((err) => { tf.querySelector("#nets").innerHTML = `<option value="">${esc(err.message)}</option>`; });
      tf.onsubmit = async (e) => {
        e.preventDefault(); const b = tf.querySelector("button"); b.disabled = true; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
        try { await req("POST", "admin/join", form(tf)); say("Joined through TapTap — the request to validate is on its way to the authority."); load(); }
        catch (err) { say(err.message, true); } finally { b.disabled = false; b.textContent = "Join"; }
      };
    }
    root.querySelector("#jf").onsubmit = async (e) => {
      e.preventDefault(); const b = e.target.querySelector("button"); b.disabled = true; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Copying the ledger…';
      try { await req("POST", "admin/join", form(e.target)); say("Joined — the request to validate is on its way to the authority."); load(); }
      catch (err) { say(err.message, true); } finally { b.disabled = false; b.textContent = "Join"; }
    };
  }

  function draw(c, s) {
    const me = s.node;
    root.innerHTML = `
      ${c.last_repair ? `<div class="alert alert-warning"><i class="bi bi-shield-exclamation"></i> ${esc(c.last_repair)}</div>` : ""}
      <div class="sn-grid">
        <div class="sn-kpi"><small>Network</small><b>${esc(c.network)}</b><span class="small text-muted">${s.authority ? "this box is the authority" : "joined"}</span></div>
        <div class="sn-kpi"><small>Height</small><b>${c.height.toLocaleString()}</b><span class="small text-muted">${c.waiting} waiting</span></div>
        <div class="sn-kpi"><small>Fixed supply</small><b title="${esc(c.supply_text)}">${esc(compact(c))}</b><span class="small text-muted">${esc(c.supply_text)} · ${esc(c.circulating_text)} in circulation</span></div>
        <div class="sn-kpi"><small>Fee</small><b>${esc(c.fee_text)}</b><span class="small text-muted">per transaction</span></div>
        <div class="sn-kpi"><small>Wallets</small><b>${c.accounts}</b><span class="small text-muted">on the ledger</span></div>
        <div class="sn-kpi"><small>This box</small><b class="${s.validator ? "sn-ok" : ""}">${s.validator ? "Validator" : "Copy only"}</b><span class="small text-muted">${esc(me.name || "unnamed")}</span></div>
      </div>
      <div class="row g-3">
        <div class="col-lg-7">
          ${s.requests.length ? `<div class="ehs-card mb-3"><div class="hd"><i class="bi bi-person-plus"></i> Boxes asking to join</div><div class="bd">
            ${s.requests.map((r) => `<div class="d-flex align-items-center gap-2 border-bottom py-2"><div class="flex-grow-1"><b>${esc(r.name || "unnamed box")}</b>
            <div class="sn-mono text-muted">${esc(r.pub)}</div><small class="text-muted">${esc(r.url)}</small></div>
            ${s.authority ? `<button class="btn btn-sm btn-success" data-approve="${esc(r.pub)}">Admit</button>` : `<span class="small text-muted">waiting for the authority</span>`}</div>`).join("")}</div></div>` : ""}
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-hdd-network"></i> Validators — the boxes keeping the ledger</div><div class="bd p-0">
            <table class="table mb-0 sn-blocks"><tbody>${c.validators.map((v) => `<tr><td><b>${esc(v.name || "unnamed")}</b>${v.pub === me.pub ? ' <span class="badge text-bg-success">this box</span>' : ""}
              <div class="sn-mono text-muted">${esc(v.pub)}</div></td><td class="text-end">${v.blocks} blocks</td>
              <td class="text-end">${s.authority && v.pub !== me.pub ? `<button class="btn btn-sm btn-outline-danger" data-remove="${esc(v.pub)}">Remove</button>` : ""}</td></tr>`).join("")}</tbody></table></div></div>
          <div class="ehs-card"><div class="hd"><i class="bi bi-boxes"></i> Latest blocks</div><div class="bd p-0"><table class="table mb-0 sn-blocks">
            <thead><tr><th>Height</th><th>Hash</th><th>Made by</th><th class="text-end">Tx</th><th class="text-end">When</th></tr></thead>
            <tbody>${c.blocks.map((b) => `<tr><td>${b.height.toLocaleString()}</td><td class="sn-mono">${esc(b.hash.slice(0, 16))}…</td><td>${esc(b.proposer)}${b.difficulty === 2 ? "" : ' <span class="badge text-bg-light">stand-in</span>'}</td>
              <td class="text-end">${b.txs}</td><td class="text-end text-muted">${ago(b.ts)}</td></tr>`).join("")}</tbody></table></div></div>
        </div>
        <div class="col-lg-5">
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-shield-check"></i> Tamper check</div><div class="bd">
            <p class="small text-muted">Every hour the box re-checks every block, every signature and every balance against the chain. A copy changed on this box is
            thrown away and fetched again from the other boxes.</p>
            <div class="small mb-2">Last check: <b>${c.checked ? new Date(c.checked).toLocaleString() : "not yet"}</b></div>
            <button class="btn btn-sm btn-outline-success" id="chk"><i class="bi bi-shield-check"></i> Check now</button> <span id="chkr" class="small"></span></div></div>
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-cloud-arrow-up"></i> Through TapTap</div><div class="bd">
            ${!s.relay.connected ? `<div class="small text-muted">This box is not connected to TapTap. <a href="/taptap/">Connect it</a> to reach the
              other boxes through TapTap — no public address or open port needed.</div>`
            : `<label class="form-check form-switch small mb-2"><input class="form-check-input" type="checkbox" id="relay" ${s.relay.on ? "checked" : ""}>
                Reach the other boxes through TapTap</label>
              ${s.relay.on ? `<div class="small mb-2"><i class="bi bi-circle-fill ${s.relay.ok ? "sn-ok" : "sn-bad"}" style="font-size:.6rem"></i>
                ${s.relay.at ? (s.relay.ok ? "Checked in " : "Last try ") + esc(ago(Date.parse(s.relay.at) / 1000)) : "Not checked in yet"}${s.relay.note ? ` · <span class="text-muted">${esc(s.relay.note)}</span>` : ""}</div>
                ${s.relay.boxes.map((x) => `<div class="d-flex gap-2 border-bottom py-1 small"><i class="bi bi-hdd"></i><b class="flex-grow-1">${esc(x.name)}</b>
                  <span class="text-muted">block ${Number(x.height).toLocaleString()} · ${esc(ago(Date.parse(x.seen) / 1000))}</span></div>`).join("")
                  || `<div class="small text-muted">No other box of this network has checked in on TapTap in the last 10 minutes.</div>`}` : ""}`}
          </div></div>
          <div class="ehs-card mb-3"><div class="hd"><i class="bi bi-diagram-2"></i> Other boxes by address (peers)</div><div class="bd">
            ${s.peers.map((p) => `<div class="d-flex align-items-center gap-2 border-bottom py-2"><i class="bi bi-circle-fill ${p.ok ? "sn-ok" : "sn-bad"}" style="font-size:.6rem"></i>
              <div class="flex-grow-1 small"><b>${esc(p.name || p.url)}</b><div class="text-muted">${esc(p.url)} · height ${p.height}${p.note ? " · " + esc(p.note) : ""}</div></div>
              <button class="btn btn-sm btn-link text-danger" data-peer="${p.id}"><i class="bi bi-x-lg"></i></button></div>`).join("") || `<div class="small text-muted">No peers yet.</div>`}
            <div class="input-group input-group-sm mt-2"><input class="form-control" id="peer" placeholder="https://other-box…"><button class="btn btn-outline-primary" id="padd">Add</button>
            <button class="btn btn-outline-secondary" id="sync" title="Fetch from the other boxes now"><i class="bi bi-arrow-repeat"></i></button></div></div></div>
          <div class="ehs-card"><div class="hd"><i class="bi bi-sliders"></i> This box</div><div class="bd"><form id="nf" class="row g-2">
            <div class="col-12"><label class="form-label small">Name</label><input class="form-control form-control-sm" name="name" value="${esc(me.name)}"></div>
            <div class="col-12"><label class="form-label small">Where other boxes reach it</label><input class="form-control form-control-sm" name="url" value="${esc(me.url)}"></div>
            <div class="col-12 sn-mono text-muted">Key: ${esc(me.pub)}</div>
            <div class="col-12"><label class="form-check small"><input class="form-check-input" type="checkbox" name="open_signup" ${s.settings.open_signup ? "checked" : ""}> Anyone may make a wallet on this box</label></div>
            <div class="col-12"><button class="btn btn-sm btn-primary">Save</button></div></form>
            ${s.issuer_wallets.length ? `<div class="small mt-3"><i class="bi bi-key"></i> Issuer wallet on this box: <b>${esc(s.issuer_wallets[0].nickname)}</b> — open it on the <a href="/social/" target="_blank">wallet page</a> to hand out LBE.</div>` : ""}
          </div></div>
        </div></div>`;
    const act = async (body, ok) => { try { const r = await req("POST", "admin/action", body); if (ok) say(ok); load(); return r; } catch (e) { say(e.message, true); } };
    root.querySelectorAll("[data-approve]").forEach((b) => (b.onclick = () => act({ action: "approve", pub: b.dataset.approve }, "Admitted — it takes effect with the next block")));
    root.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = () => confirm("Remove this box from the validators?") && act({ action: "remove", pub: b.dataset.remove }, "Removed with the next block")));
    root.querySelectorAll("[data-peer]").forEach((b) => (b.onclick = () => act({ action: "peer_remove", id: b.dataset.peer })));
    root.querySelector("#padd").onclick = () => act({ action: "peer_add", url: root.querySelector("#peer").value }, "Added — fetching from it");
    const rl = root.querySelector("#relay");
    if (rl) rl.onchange = () => act({ action: "settings", relay: rl.checked }, rl.checked ? "On — checking in with TapTap" : "Off");
    root.querySelector("#sync").onclick = async () => { const r = await act({ action: "sync" }); if (r) say(`${r.added} new block(s)` + (r.relay && r.relay.boxes !== undefined ? ` · ${r.relay.boxes} box(es) via TapTap` : "")); };
    root.querySelector("#chk").onclick = async () => {
      const r = await act({ action: "check" });
      if (r) root.querySelector("#chkr").innerHTML = r.report.repaired ? `<span class="sn-bad">Altered copy found and repaired: ${esc(r.report.reason)}</span>`
        : `<span class="sn-ok"><i class="bi bi-check2-circle"></i> ${r.report.blocks} blocks and all balances match the chain</span>`;
    };
    root.querySelector("#nf").onsubmit = async (e) => { e.preventDefault(); const f = form(e.target);
      await act({ action: "node", name: f.name, url: f.url }); await act({ action: "settings", open_signup: f.open_signup }, "Saved"); };
  }
  async function load() {
    try {
      const [c, s] = await Promise.all([req("GET", "chain"), req("GET", "admin/status")]);
      if (!c.joined) return setup(s);
      draw(c, s);
    } catch (e) { root.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
  }
  load();
  // live: new blocks, peers and validators show up by themselves (not while a form is being filled in)
  if (window.EHS && EHS.live && EHS.live.watch) {
    EHS.paintable(root);
    EHS.live.watch("social", load, { id: "social-page", every: 30, gap: 3, skip: () => {
      const a = document.activeElement;
      return !!document.querySelector(".modal.show") || !!(a && root.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.type !== "checkbox");
    } });
  }
})();
