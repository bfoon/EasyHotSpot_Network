/* Code & pipelines pages. */
(function () {
  "use strict";
  const K = window.EK, F = (window.EF = {}), A = K.api("/api/v1/forge/"), esc = K.esc, $ = K.$;
  let canWrite = false, admin = false, repoName = "", timer = null;
  const root = () => $("#vkPage");
  const empty = (icon, text) => `<div class="vk-empty"><i class="bi ${icon}"></i>${text}</div>`;
  const dot = (s) => `<span class="vk-dot ${esc(s || "")}" title="${esc(s || "no pipeline")}"></span>`;
  const sha8 = (s) => `<code>${esc((s || "").slice(0, 8))}</code>`;
  const again = (fn, ms) => { clearTimeout(timer); timer = setTimeout(() => fn().catch(() => {}), ms); };
  const R = (p) => `repos/${repoName}/${p}`;
  const q = (o) => new URLSearchParams(o).toString();
  const hash = () => Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
  const go = (o) => { location.hash = q(o); };

  F.start = function (page, arg, w, a) {
    canWrite = w; admin = a; repoName = arg;
    const tabs = [["repos", "Repositories", "/forge/", "bi-git"], ["pipelines", "Pipelines", "/forge/pipelines/", "bi-play-circle"]];
    if (admin) tabs.push(["config", "Box configuration", "/forge/config/", "bi-clock-history"], ["settings", "Runner & secrets", "/forge/settings/", "bi-key"]);
    K.tabs($("#vkTabs"), tabs, page === "repo" ? "repos" : page);
    const run = { repos, pipelines: () => pipelines(""), config, settings, repo }[page];
    run().catch(K.fail);
    if (page === "repo") window.addEventListener("hashchange", () => repo().catch(K.fail));
    // live: new pushes, merge requests and pipeline results show up by themselves (not on the code browser, a
    // diff being read, or the settings forms)
    const liveTab = () => page !== "repo" || ["commits", "branches", "mrs", "pipelines"].includes(hash().tab || "code");
    if (page === "repos" || page === "pipelines" || page === "config" || page === "repo")
      K.live(root(), "forge,core", run, { every: 30, skip: () => !liveTab() || (page === "repo" && (!!hash().p || !!hash().n)) });
  };

  function diffHtml(d) {
    if (!d || !d.patch) return `<div class="text-muted small">No changes.</div>`;
    const lines = d.patch.split("\n").map((l) => {
      const c = l.startsWith("diff --git") ? "h" : l.startsWith("@@") ? "k" : l.startsWith("+") && !l.startsWith("+++") ? "a" : l.startsWith("-") && !l.startsWith("---") ? "r" : "";
      if (/^(index |--- |\+\+\+ |new file|deleted file|similarity|rename )/.test(l)) return "";
      return `<div class="${c}">${esc(c === "h" ? l.replace(/^diff --git a\/(.*) b\/.*$/, "$1") : l) || " "}</div>`;
    }).join("");
    return `<div class="small text-muted mb-1">${d.files.length} file${d.files.length === 1 ? "" : "s"} · <span class="text-success">+${d.files.reduce((n, f) => n + f.added, 0)}</span> <span class="text-danger">−${d.files.reduce((n, f) => n + f.removed, 0)}</span></div><div class="vk-diff">${lines}</div>${d.cut ? `<div class="small text-muted">The rest is too long to show.</div>` : ""}`;
  }

  // ------------------------------------------------------------------ repositories
  async function repos() {
    const { repos: rs, base } = await A.get("repos/");
    $("#vkActions").innerHTML = canWrite ? `<div class="d-flex gap-2"><button class="btn btn-outline-dark btn-sm" id="ghRepo"><i class="bi bi-github me-1"></i>From GitHub</button><button class="btn btn-dark btn-sm" id="newRepo"><i class="bi bi-plus-lg me-1"></i>New repository</button></div>` : "";
    root().innerHTML = `<div class="vk-card">${rs.map((r) => `<a class="vk-row text-decoration-none text-reset" href="/forge/r/${r.name}/"><span class="vk-ico"><i class="bi ${r.is_config ? "bi-router" : "bi-journal-code"}"></i></span>
      <div class="grow"><div class="t">${esc(r.name)} ${r.public ? K.pill("", "public on the network") : ""} ${r.mirror_mode === "link" ? K.pill("running", "⇄ linked") : r.mirror_mode !== "none" ? K.pill("", "mirror: " + r.mirror_mode) : ""}</div><small>${esc(r.description || "")}</small><small>${r.last_push ? "last change " + K.ago(r.last_push) : ""}</small></div>
      ${r.open_mrs ? K.pill("running", r.open_mrs + " to review") : ""} ${r.pipeline ? K.pill(r.pipeline) : ""}</a>`).join("") ||
      empty("bi-git", "No repository yet. Create one, then <code>git clone " + esc(base) + "name.git</code>.")}</div>
      <p class="small text-muted mt-3"><i class="bi bi-shield-check me-1"></i>Your code stays on the box: no accounts elsewhere, works without the internet. Sign in to git with your box user name and password (or an access token). Every repository is included in Backup › “Code & pipelines: every repository”.</p>`;
    const nb = $("#newRepo"); if (nb) nb.onclick = () => K.modal({ title: "New repository", ok: "Create", body: `${K.field("Name", "name", "", 'placeholder="shop-website"')}${K.field("What is it", "description")}
      ${K.field("Import from (optional: a Git address, e.g. GitHub)", "import_url", "", 'placeholder="https://github.com/you/project.git"')}${K.field("Access token for a private import (optional)", "import_secret", "", 'type="password" autocomplete="new-password"')}
      <div class="form-check"><input class="form-check-input" type="checkbox" name="pipeline" id="np" checked><label class="form-check-label" for="np">Start with an example pipeline (.ehs-ci.yml)</label></div>`,
      onOk: async (el) => { const imp = K.val(el, "import_url"); const r = await A.post("repos/", { name: K.val(el, "name"), description: K.val(el, "description"), import_url: imp, import_secret: K.val(el, "import_secret"), readme: !imp, pipeline: K.val(el, "pipeline") }); location.href = `/forge/r/${r.repo.name}/`; } });
    const gb = $("#ghRepo"); if (gb) gb.onclick = () => F.fromGitHub();
  }

  /* A project on GitHub as a repository of the box: the address is checked as it is pasted (its branches, a free name),
     and the box stays linked — its changes come in every 15 minutes, mine go out when I say (or by themselves). */
  F.fromGitHub = function () {
    let asked = "", timer = null, touched = false;
    K.modal({ title: '<i class="bi bi-github me-2"></i>From GitHub', ok: "Bring it in", body: `
      <label class="form-label small fw-semibold mb-1">The project</label><input class="form-control font-monospace" name="url" placeholder="github.com/owner/project" autocomplete="off" spellcheck="false">
      <div class="small mt-1 mb-2 text-muted" id="ghSay" aria-live="polite">Paste it from the browser: github.com/owner/project, owner/project or any https:// Git address.</div>
      ${K.field("Name on the box", "name", "", 'placeholder="project"')}
      ${K.field("GitHub token (optional: a private project, or to push back)", "secret", "", 'type="password" autocomplete="new-password" placeholder="github_pat_… or ghp_…"', '<a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">Make one on GitHub</a>: only this project, <b>Contents: Read and write</b>. Kept sealed on the box.')}
      <div class="form-check form-switch"><input class="form-check-input" type="checkbox" name="link" id="ghl" checked><label class="form-check-label small" for="ghl"><b>Stay linked</b>: its changes come in every 15 minutes (else: a copy, once)</label></div>
      <div class="form-check form-switch"><input class="form-check-input" type="checkbox" name="push" id="ghp" disabled><label class="form-check-label small" for="ghp"><b>Push back by itself</b>: what is pushed to the box goes to GitHub too (needs the token)</label></div>
      <p class="small text-muted mt-2 mb-0"><i class="bi bi-shield-check me-1"></i>Never forced: a branch changed on both sides waits for a merge, and a branch deleted on GitHub is not sent back.</p>`,
      onShow: (el) => {
        const u = el.querySelector("[name=url]"), n = el.querySelector("[name=name]"), t = el.querySelector("[name=secret]"), say = el.querySelector("#ghSay"), push = el.querySelector("[name=push]");
        n.addEventListener("input", () => { touched = true; });
        t.addEventListener("input", () => { push.disabled = !t.value.trim(); if (push.disabled) push.checked = false; });
        const check = async () => {
          const key = u.value.trim() + "|" + (t.value ? 1 : 0);
          if (!u.value.trim() || key === asked) return;
          asked = key; say.className = "small mt-1 mb-2 text-muted"; say.textContent = "Asking…";
          try {
            const j = await A.post("peek/", { url: u.value.trim(), secret: t.value });
            if (asked !== key) return;
            if (!touched) n.value = j.name;
            say.className = "small mt-1 mb-2 text-success";
            say.innerHTML = `<i class="bi bi-check-circle-fill me-1"></i><a href="${esc(j.web)}" target="_blank" rel="noopener">${esc(j.web.replace(/^https:\/\/(github\.com\/)?/, ""))}</a> · ${j.empty ? "empty: push to it from the box" : `${j.branches.length} branch${j.branches.length === 1 ? "" : "es"}, default <b>${esc(j.branch)}</b>`}`;
          } catch (e) { if (asked === key) { say.className = "small mt-1 mb-2 text-danger"; say.innerHTML = `<i class="bi bi-x-circle-fill me-1"></i>${esc(e.message)}`; } }
        };
        u.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(check, 500); });
        t.addEventListener("change", () => { asked = ""; check(); });
        u.focus();
      },
      onOk: async (el) => {
        const r = await A.post("repos/", { name: K.val(el, "name") || asked.split("|")[0].split("/").pop().replace(/\.git$/, ""), import_url: K.val(el, "url"), import_secret: K.val(el, "secret"),
          link: K.val(el, "link"), link_push_auto: K.val(el, "push"), readme: false });
        location.href = `/forge/r/${r.repo.name}/`;
      } });
  };

  // ------------------------------------------------------------------ one repository
  async function repo() {
    const h = hash(), tab = h.tab || "code";
    const info = await A.get(R(""));
    const r = info.repo;
    const tabs = [["code", "Code", "bi-code-slash"], ["commits", "Commits", "bi-clock-history"], ["branches", "Branches & tags", "bi-diagram-2"], ["mrs", `Merge requests${r.open_mrs ? " (" + r.open_mrs + ")" : ""}`, "bi-chat-square-text"],
      ["pipelines", "Pipelines", "bi-play-circle"], ["deploy", "Environments", "bi-rocket-takeoff"]].concat(canWrite ? [["settings", "Settings", "bi-gear"]] : []);
    const urls = info.clone_ssh ? [["SSH", info.clone_ssh], ["HTTPS", info.clone]] : [["HTTPS", info.clone]];
    if (info.clone_ssh && !info.prefer_ssh) urls.reverse();
    $("#vkActions").innerHTML = `<div class="d-flex gap-2 align-items-center"><div class="input-group input-group-sm" style="width:min(460px,56vw)">
      ${urls.length > 1 ? `<select class="form-select form-select-sm" id="fgProto" style="max-width:5.6rem">${urls.map(([k], i) => `<option value="${i}">${k}</option>`).join("")}</select>` : `<span class="input-group-text">git clone</span>`}
      <input class="form-control font-monospace" id="fgClone" readonly value="${esc(urls[0][1])}" onclick="this.select()"></div>
      <div class="dropdown"><button class="btn btn-sm btn-dark dropdown-toggle" data-bs-toggle="dropdown" aria-expanded="false"><i class="bi bi-window-stack me-1"></i>Open in</button>
        <ul class="dropdown-menu dropdown-menu-end">${(info.editors || []).map((e) => `<li><a class="dropdown-item" href="${esc(e.url)}"><i class="bi ${esc(e.icon)} me-2"></i>${esc(e.name)}</a></li>`).join("")}
        <li><hr class="dropdown-divider"></li><li><a class="dropdown-item" href="/forge/connect/?repo=${encodeURIComponent(r.name)}#get"><i class="bi bi-magic me-2"></i>Get it and build it, in one step</a></li>${(info.trust || []).length ? `<li><a class="dropdown-item" href="/forge/connect/?repo=${encodeURIComponent(r.name)}#trust"><i class="bi bi-patch-check me-2"></i>Git says “self-signed certificate”?</a></li>` : ""}<li><a class="dropdown-item" href="/forge/connect/?repo=${encodeURIComponent(r.name)}"><i class="bi bi-plug me-2"></i>Connect from anywhere, SSH keys…</a></li></ul></div></div>`;
    const proto = $("#fgProto");
    if (proto) proto.addEventListener("change", () => { $("#fgClone").value = urls[+proto.value][1]; });
    const st = Object.values(r.link_state || {}), toPush = st.filter((v) => v === "ahead" || v === "new").length, both = st.filter((v) => v === "diverged").length;
    const linkBar = r.mirror_mode === "link" ? `<div class="vk-card d-flex align-items-center gap-2 flex-wrap py-2 mb-2"><i class="bi ${/github\.com/.test(r.mirror_url) ? "bi-github" : "bi-cloud"} fs-5"></i>
      <div class="grow small"><a href="${esc(r.link_web)}" target="_blank" rel="noopener" class="fw-semibold">${esc((r.link_web || r.mirror_url).replace(/^https:\/\/(github\.com\/)?/, ""))}</a>
        <span class="text-muted"> · ${r.mirrored ? "looked " + K.ago(r.mirrored) : "not looked yet"}${r.link_push_auto ? " · both ways by itself" : ""}</span>
        ${r.mirror_note ? `<div class="text-danger">${esc(r.mirror_note)}</div>` : ""}</div>
      ${both ? K.pill("failed", both + " to merge") : toPush ? K.pill("running", toPush + " to push") : K.pill("success", "in step")}
      ${canWrite ? `<button class="btn btn-sm btn-outline-secondary" data-lk="pull_now"><i class="bi bi-cloud-arrow-down me-1"></i>Pull</button><button class="btn btn-sm ${toPush ? "btn-primary" : "btn-outline-secondary"}" data-lk="push_now" ${r.mirror_has_secret ? "" : 'disabled title="Add a token in Settings first"'}><i class="bi bi-cloud-arrow-up me-1"></i>Push</button>` : ""}</div>` : "";
    root().innerHTML = `${linkBar}<div id="fgHeld"></div><div class="vk-tabs" style="border:0;padding:0;background:none;margin-bottom:.6rem">${tabs.map(([k, l, i]) => `<a href="#tab=${k}" class="${k === tab ? "on" : ""}" style="border:1px solid var(--ehs-line)"><i class="bi ${i} me-1"></i>${l}</a>`).join("")}</div><div id="rp" data-live-ignore></div>`;
    K.$$("[data-lk]").forEach((b) => (b.onclick = async () => { b.disabled = true; try { const res = await A.post(R(""), { action: b.dataset.lk }); K.toast(saidLink(res.link_result)); repo(); } catch (e) { K.fail(e); b.disabled = false; } }));
    heldCard(r);
    const el = $("#rp");
    if (window.EHS && EHS.paintable) {
      EHS.paintable(el);   // the tab's own content morphs too (the page morph leaves it alone)
      if (el.__at !== location.hash) EHS.paint.fresh(el);   // another tab or item: drawn plainly, nothing to animate
      el.__at = location.hash;
    }
    const fn = { code, commits, branches, mrs, pipelines: () => pipelines(repoName, el), deploy, settings: repoSettings }[tab] || code;
    await fn(el, info, h);
  }
  /* A push that waits because a password is on its way to GitHub: what it is, and the four ways on. */
  let heldTimer = null;
  function heldCard(r) {
    const box = $("#fgHeld"), rows = Object.entries(r.held || {}).flatMap(([b, x]) => x.map((f) => ({ ...f, branch: b })));
    clearTimeout(heldTimer);
    if (!box || r.mirror_mode !== "link" || !rows.length) return;
    const release = async (how, extra) => { await A.post(R(""), { action: "release", how, ...(extra || {}) }).then((res) => { if (how !== "fix") K.toast(saidLink(res.link_result)); }); repo(); };
    const fixable = rows.some((f) => !f.now || f.how !== "hand");
    box.innerHTML = `<div class="vk-card mb-2" style="border-left:4px solid #d9942b" role="status"><h3 class="mb-1"><i class="bi bi-shield-exclamation"></i>${rows.length === 1 ? "This looks like a password" : `These ${rows.length} look like passwords`}: the push to GitHub waits for you</h3>
      <div class="small text-muted mb-2">${r.leaks_public ? "<b>Anyone can read this project on GitHub.</b> " : ""}GitHub does not have ${rows.length === 1 ? "it" : "them"} yet.</div>
      ${rows.map((f, i) => `<div class="vk-row flex-wrap"><div class="grow" style="min-width:min(16rem,100%);overflow-wrap:anywhere"><div class="t small"><code>${esc(f.path)}:${f.line}</code> ${esc(f.what)}${f.env ? ` <code>${esc(f.env)}</code>` : ""}</div><small>${f.hint ? `<span class="font-monospace">${esc(f.hint)}</span> · ` : ""}${esc(f.branch)}${f.now ? "" : `, only in the older commit ${esc(f.sha)}`}${f.now && f.how === "hand" ? ` · by hand: ${esc(f.why)}` : ""}</small></div>
        ${canWrite ? `${f.now ? `<a class="btn btn-sm btn-outline-secondary" href="#${q({ tab: "code", rev: f.branch, path: f.path, file: 1 })}"><i class="bi bi-pencil me-1"></i>Open the file</a>` : ""}<button class="btn btn-sm btn-outline-secondary" data-hok="${i}">Not a secret</button>` : ""}</div>`).join("")}
      <div id="fgHeldSteps" class="small mt-2"></div>
      ${canWrite ? `<div class="d-flex gap-2 flex-wrap mt-2" id="fgHeldGo">${fixable ? `<button class="btn btn-sm btn-success" id="hFix"><i class="bi bi-magic me-1"></i>Fix it and push</button>` : ""}<button class="btn btn-sm btn-outline-danger" id="hPush">Push anyway</button></div>
      <div class="small text-muted mt-2">${fixable ? "<b>Fix it</b> moves the value into the project's .env on the box, proves that the code does the same, and cleans the commits on the way. If anything fails, nothing changes. " : ""}To fix it yourself, open the file, or push a change to the box, then press Push.${admin ? ` <a href="#${q({ tab: "settings" })}">Always do the same</a>` : ""}</div>` : ""}</div>`;
    K.$$("[data-hok]").forEach((b) => (b.onclick = async () => { b.disabled = true; try { await release("ok", { fps: [rows[+b.dataset.hok].fp] }); } catch (e) { K.fail(e); b.disabled = false; } }));
    if ($("#hFix")) $("#hFix").onclick = async () => { $("#hFix").disabled = true; try { await release("fix"); } catch (e) { K.fail(e); $("#hFix").disabled = false; } };
    if ($("#hPush")) $("#hPush").onclick = async () => { if (await K.confirm("Push it with the password in it?", `${r.leaks_public ? "Anyone can read this project on GitHub, so treat it as known to everyone from then on. " : "Everyone who can open the project on GitHub sees it from then on. "}GitHub also keeps it in old versions.`, "Push anyway", true)) release("push").catch(K.fail); };
    let was = "";
    const steps = async () => {
      if (!$("#fgHeldSteps")) return;
      const s = await fetch(`/forge/r/${r.name}/secrets/state.json`, { credentials: "same-origin" }).then((x) => x.json()).catch(() => ({}));
      const mine = s.steps && Date.now() - Date.parse(s.at) < 864e5 && (s.state === "running" || s.state === "failed");
      if (mine && $("#fgHeldSteps")) $("#fgHeldSteps").innerHTML = s.steps.map((x) => `<div><i class="bi ${{ run: "bi-hourglass-split", ok: "bi-check-circle text-success", warn: "bi-exclamation-triangle text-warning", bad: "bi-x-circle text-danger" }[x.state] || "bi-dot"} me-1"></i>${esc(x.text)}${x.note ? ` <span class="text-muted">${esc(x.note)}</span>` : ""}</div>`).join("") + (s.text ? `<div class="mt-1 fw-semibold">${esc(s.text)}</div>` : "");
      if ($("#fgHeldGo")) $("#fgHeldGo").hidden = s.state === "running";
      if (s.state === "running") { was = "running"; heldTimer = setTimeout(steps, 1500); } else if (was) { if (s.text) K.toast(s.text); repo(); }
    };
    steps();
  }

  const revSel = (info, cur) => `<select class="form-select form-select-sm w-auto" id="rev">${info.branches.map((b) => `<option ${b.name === cur ? "selected" : ""}>${esc(b.name)}</option>`).join("")}${info.tags.map((t) => `<option ${t.name === cur ? "selected" : ""}>${esc(t.name)}</option>`).join("")}${[...info.branches, ...info.tags].some((x) => x.name === cur) ? "" : `<option selected>${esc(cur)}</option>`}</select>`;

  async function code(el, info, h) {
    const rev = h.rev || info.repo.default_branch, path = h.path || "";
    if (info.repo.empty) { el.innerHTML = `<div class="vk-card"><h3>Push your first commit</h3><div class="vk-code">${(info.trust || []).length ? "# once on this computer, so git knows your box\n" + esc(info.trust.join("\n")) + "\n\n" : ""}git clone ${esc(info.clone)}\ncd ${esc(info.repo.name)}\necho "# ${esc(info.repo.name)}" > README.md\ngit add . && git commit -m "First commit"\ngit push -u origin ${esc(info.repo.default_branch)}</div>
      <p class="small text-muted mt-2 mb-0">Or, in an existing project: <code>git remote add box ${esc(info.clone)} && git push box --all</code></p></div>`; return; }
    const crumbs = `<a href="#${q({ tab: "code", rev })}">${esc(info.repo.name)}</a>` + path.split("/").filter(Boolean).map((p, i, a) => ` / <a href="#${q({ tab: "code", rev, path: a.slice(0, i + 1).join("/"), ...(i === a.length - 1 && h.file ? { file: 1 } : {}) })}">${esc(p)}</a>`).join("");
    const bar = `<div class="d-flex gap-2 align-items-center mb-2 flex-wrap">${revSel(info, rev)}<div class="grow small">${crumbs}</div>${canWrite && !h.file ? `<button class="btn btn-sm btn-outline-secondary" id="newFile"><i class="bi bi-file-earmark-plus me-1"></i>New file</button>` : ""}</div>`;
    if (h.file) {
      const b = await A.get(R("blob/?" + q({ rev, path })));
      el.innerHTML = bar + `<div class="vk-card"><div class="d-flex align-items-center gap-2 mb-2"><b>${esc(path.split("/").pop())}</b><span class="text-muted small">${K.size(b.size)}</span><span class="ms-auto"></span>
        <a class="btn btn-sm btn-outline-secondary" href="/api/v1/forge/${R("blob/?" + q({ rev, path, raw: 1 }))}">Download</a>${canWrite && rev === info.repo.default_branch && /\.(py|sh|m?js|cjs|ts|php|rb|go|pl|lua|r|jl|exs?|dart|swift|java|c|cpp|rs)$/i.test(path) ? `<a class="btn btn-sm btn-success" href="/forge/r/${encodeURIComponent(repoName)}/terminal/#run=${encodeURIComponent(path)}"><i class="bi bi-play-fill me-1"></i>Run</a>` : ""}${canWrite && !b.binary && !b.cut ? `<button class="btn btn-sm btn-dark" id="edit"><i class="bi bi-pencil me-1"></i>Edit</button><button class="btn btn-sm btn-outline-danger" id="del">Delete</button>` : ""}</div>
        ${b.binary ? `<div class="vk-empty">A binary file.</div>` : `<div class="vk-codeview">${b.text.split("\n").map((l) => `<div>${esc(l) || " "}</div>`).join("")}</div>`}
        <div class="small text-muted mt-2">${b.history.map((c) => `<div>${sha8(c.sha)} ${esc(c.subject)} — ${esc(c.author)}, ${K.ago(c.time)}</div>`).join("")}</div></div>`;
      const ed = $("#edit"); if (ed) ed.onclick = () => editFile(info, rev, path, b.text);
      const dl = $("#del"); if (dl) dl.onclick = async () => { if (await K.confirm("Delete this file?", esc(path), "Delete", true)) { try { await A.post(R("blob/"), { branch: rev, path, delete: true, message: `Delete ${path}` }); go({ tab: "code", rev }); } catch (e) { K.fail(e); } } };
    } else {
      const t = await A.get(R("tree/?" + q({ rev, path })));
      el.innerHTML = bar + `<div class="vk-files mb-3">${t.last ? `<div class="f" style="background:#f6f8fa"><span class="n small">${sha8(t.last.sha)} ${esc(t.last.subject)} — ${esc(t.last.author)}</span><small style="width:auto">${K.ago(t.last.time)}</small></div>` : ""}
        ${t.items.map((i) => `<a class="f d text-reset text-decoration-none" href="#${q({ tab: "code", rev, path: i.path, ...(i.type === "file" ? { file: 1 } : {}) })}"><i class="bi ${i.type === "dir" ? "bi-folder-fill text-warning" : "bi-file-earmark-text"}"></i><span class="n">${esc(i.name)}</span><small>${i.type === "file" ? K.size(i.size) : ""}</small></a>`).join("")}</div>
        ${t.readme ? `<div class="vk-card"><h3><i class="bi bi-book"></i>README</h3><div style="white-space:pre-wrap">${esc(t.readme)}</div></div>` : ""}`;
      const nf = $("#newFile"); if (nf) nf.onclick = () => editFile(info, rev, (path ? path + "/" : ""), "", true);
    }
    $("#rev").onchange = (e) => go({ tab: "code", rev: e.target.value });
  }
  function editFile(info, rev, path, text, isNew) {
    const prot = (info.repo.protected || []).some((p) => new RegExp("^" + p.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*") + "$").test(rev));
    K.modal({ title: isNew ? "New file" : "Edit " + esc(path), size: "xl", ok: "Commit", body: `${isNew ? K.field("Path", "path", path, 'placeholder="docs/notes.md"') : ""}
      <textarea class="form-control font-monospace" name="content" rows="18" spellcheck="false" style="font-size:12.5px;white-space:pre">${esc(text)}</textarea>
      <div class="row g-2 mt-1"><div class="col-md-7">${K.field("What changed", "message", isNew ? "" : `Update ${path.split("/").pop()}`)}</div><div class="col-md-5">${K.field(prot ? `“${esc(rev)}” is protected: new branch` : "Commit to a new branch instead (optional)", "new_branch", prot ? "change-" + Date.now().toString(36) : "")}</div></div>`,
      onOk: async (el) => { const p = isNew ? K.val(el, "path") : path; const nb = K.val(el, "new_branch");
        const r = await A.post(R("blob/"), { branch: rev, path: p, content: el.querySelector("[name=content]").value, message: K.val(el, "message") || `Update ${p}`, new_branch: nb });
        K.toast("Committed " + r.sha.slice(0, 8)); if (nb) go({ tab: "mrs", new: nb }); else { go({ tab: "code", rev, path: p, file: 1 }); repo(); } } });
  }

  async function commits(el, info, h) {
    const rev = h.rev || info.repo.default_branch;
    if (h.sha) {
      const { commit: c, pipeline } = await A.get(R(`commits/${h.sha}/`));
      el.innerHTML = `<div class="vk-card"><div class="d-flex gap-2 align-items-center">${dot(pipeline)}<b>${esc(c.subject)}</b><span class="ms-auto small text-muted">${sha8(c.sha)} · ${esc(c.author)} · ${K.when(c.time)}</span></div>${c.body ? `<pre class="small mt-2 mb-0">${esc(c.body)}</pre>` : ""}<hr>${diffHtml(c)}</div>`;
      return;
    }
    const { commits: cs } = await A.get(R("commits/?" + q({ rev })));
    el.innerHTML = `<div class="mb-2">${revSel(info, rev)}</div><div class="vk-card">${cs.map((c) => `<a class="vk-row text-reset text-decoration-none" href="#${q({ tab: "commits", sha: c.sha })}">${dot(c.pipeline)}<div class="grow"><div class="t">${esc(c.subject)}</div><small>${esc(c.author)} · ${K.ago(c.time)}</small></div>${sha8(c.sha)}</a>`).join("") || empty("bi-clock-history", "No commits.")}</div>`;
    $("#rev").onchange = (e) => go({ tab: "commits", rev: e.target.value });
  }

  async function branches(el, info) {
    const def = info.repo.default_branch;
    el.innerHTML = `<div class="vk-card mb-3"><h3><i class="bi bi-diagram-2"></i>Branches${canWrite ? `<button class="btn btn-sm btn-outline-secondary ms-auto" id="nb">New branch</button><button class="btn btn-sm btn-outline-secondary" id="nt">New tag (release)</button>` : ""}</h3>
      ${info.branches.map((b) => `<div class="vk-row"><div class="grow"><div class="t"><a href="#${q({ tab: "code", rev: b.name })}">${esc(b.name)}</a> ${b.name === def ? K.pill("ok", "default") : ""} ${(info.repo.protected || []).includes(b.name) ? K.pill("warn", "protected") : ""}</div><small>${esc(b.subject)} — ${esc(b.author)}, ${K.ago(b.time)}</small></div>
        ${canWrite && b.name !== def ? `<a class="btn btn-sm btn-outline-secondary" href="#${q({ tab: "mrs", new: b.name })}">Merge request</a><button class="btn btn-sm btn-outline-danger" data-bdel="${esc(b.name)}"><i class="bi bi-trash"></i></button>` : ""}</div>`).join("")}</div>
      <div class="vk-card"><h3><i class="bi bi-tag"></i>Tags</h3>${info.tags.map((t) => `<div class="vk-row"><div class="grow"><div class="t">${esc(t.name)}</div><small>${esc(t.subject || "")} · ${K.ago(+t.time)}</small></div>${sha8(t.sha)}</div>`).join("") || `<div class="text-muted small">No tags. A tag marks a release; pipelines can run only for tags (<code>only: [tags]</code>).</div>`}</div>`;
    const mk = (title, action) => K.modal({ title, ok: "Create", body: `${K.field("Name", "name", "", action === "tag" ? 'placeholder="v1.0.0"' : 'placeholder="fix-login"')}<label class="form-label small fw-semibold mb-1">From</label><select class="form-select" name="from">${info.branches.map((b) => `<option ${b.name === def ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select>${action === "tag" ? K.field("Release notes", "message") : ""}`,
      onOk: async (m) => { await A.post(R("branch/"), { action, name: K.val(m, "name"), from: K.val(m, "from"), message: K.val(m, "message") }); repo(); } });
    if ($("#nb")) { $("#nb").onclick = () => mk("New branch", "create"); $("#nt").onclick = () => mk("New tag", "tag"); }
    K.$$("[data-bdel]").forEach((b) => (b.onclick = async () => { if (await K.confirm("Delete this branch?", esc(b.dataset.bdel), "Delete", true)) { await A.post(R("branch/"), { action: "delete", name: b.dataset.bdel }).catch(K.fail); repo(); } }));
  }

  async function mrs(el, info, h) {
    if (h.new) return newMr(el, info, h.new);
    if (h.n) return oneMr(el, info, h.n);
    const { mrs: ms } = await A.get(R("mrs/"));
    el.innerHTML = `<div class="vk-card">${ms.map((m) => `<a class="vk-row text-reset text-decoration-none" href="#${q({ tab: "mrs", n: m.number })}"><span class="vk-ico"><i class="bi ${m.status === "merged" ? "bi-check2-circle" : m.status === "closed" ? "bi-x-circle" : "bi-chat-square-text"}"></i></span>
      <div class="grow"><div class="t">!${m.number} ${esc(m.title)}</div><small>${esc(m.source)} → ${esc(m.target)} · ${esc(m.author)} · ${K.ago(m.created)} · ${m.comments} comment${m.comments === 1 ? "" : "s"}</small></div>${K.pill(m.status === "merged" ? "ok" : m.status === "open" ? "running" : "", m.status)}</a>`).join("") ||
      empty("bi-chat-square-text", "No merge request yet. Push a branch, then ask for it to be merged: others read the changes, comment on lines, and the pipeline must pass first.")}</div>`;
  }
  function newMr(el, info, src) {
    el.innerHTML = `<div class="vk-card" style="max-width:720px"><h3>New merge request</h3><div class="row g-2"><div class="col"><label class="form-label small fw-semibold mb-1">Merge</label><select class="form-select" name="source">${info.branches.map((b) => `<option ${b.name === src ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select></div>
      <div class="col"><label class="form-label small fw-semibold mb-1">into</label><select class="form-select" name="target">${info.branches.map((b) => `<option ${b.name === info.repo.default_branch ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select></div></div>
      ${K.field("Title", "title", src.replace(/[-_]/g, " "))}<label class="form-label small fw-semibold mb-1">Why</label><textarea class="form-control mb-2" name="description" rows="4"></textarea><button class="btn btn-dark" id="mk">Create</button></div>`;
    $("#mk").onclick = async () => { try { const r = await A.post(R("mrs/"), { source: K.val(el, "source"), target: K.val(el, "target"), title: K.val(el, "title"), description: el.querySelector("[name=description]").value }); go({ tab: "mrs", n: r.mr.number }); } catch (e) { K.fail(e); } };
  }
  async function oneMr(el, info, n) {
    const { mr: m } = await A.get(R(`mrs/${n}/`));
    const act = async (b) => { try { await A.post(R(`mrs/${n}/`), b); oneMr(el, info, n); } catch (e) { K.fail(e); } };
    el.innerHTML = `<div class="vk-card mb-3"><div class="d-flex gap-2 align-items-center flex-wrap">${K.pill(m.status === "merged" ? "ok" : m.status === "open" ? "running" : "", m.status)}<b style="font-size:1.1rem">!${m.number} ${esc(m.title)}</b>
      <span class="ms-auto small text-muted">${esc(m.author)} wants <code>${esc(m.source)}</code> in <code>${esc(m.target)}</code></span></div>
      ${m.description ? `<p class="mt-2 mb-0" style="white-space:pre-wrap">${esc(m.description)}</p>` : ""}
      ${m.status === "open" ? `<hr><div class="d-flex gap-2 align-items-center flex-wrap">${dot(m.pipeline)}<span class="small">${m.pipeline ? "pipeline " + m.pipeline : "no pipeline"} · ${m.ahead ?? 0} commit${m.ahead === 1 ? "" : "s"}${m.behind ? `, ${m.behind} behind ${esc(m.target)}` : ""} · approved by ${m.approved_by.length ? esc(m.approved_by.join(", ")) : "nobody yet"}</span><span class="ms-auto"></span>
        ${canWrite ? `<button class="btn btn-sm btn-outline-success" id="ap"><i class="bi bi-hand-thumbs-up me-1"></i>Approve</button><button class="btn btn-sm btn-outline-secondary" id="cl">Close</button>
        <div class="btn-group btn-group-sm"><button class="btn btn-dark" id="mg" ${m.can_merge ? "" : "disabled"}><i class="bi bi-sign-merge-right me-1"></i>Merge</button><button class="btn btn-dark" id="sq" ${m.can_merge ? "" : "disabled"} title="All its commits become one">Squash</button></div>` : ""}</div>
        ${m.can_merge ? "" : `<div class="small text-danger mt-1"><i class="bi bi-slash-circle me-1"></i>${esc(m.why_not || "")}</div>`}` : m.status === "merged" ? `<div class="small text-muted mt-2">Merged by ${esc(m.merged_by)}.</div>` : ""}</div>
      <div class="vk-card mb-3"><h3><i class="bi bi-chat-dots"></i>Discussion</h3>${m.thread.map((c) => `<div class="vk-row"><div class="grow"><div class="t small">${esc(c.author)} <span class="fw-normal text-muted">${K.ago(c.created)}${c.path ? ` · on <code>${esc(c.path)}${c.line ? ":" + c.line : ""}</code>` : ""}</span> ${c.path ? (c.resolved ? K.pill("ok", "resolved") : K.pill("warn", "open")) : ""}</div><div style="white-space:pre-wrap">${esc(c.body)}</div></div>
        ${c.path && canWrite ? `<button class="btn btn-sm btn-outline-secondary" data-res="${c.id}|${c.resolved ? 0 : 1}">${c.resolved ? "Reopen" : "Resolve"}</button>` : ""}</div>`).join("") || `<div class="text-muted small">Nothing yet.</div>`}
        ${canWrite ? `<div class="row g-2 mt-2"><div class="col-md-8"><textarea class="form-control" id="cb" rows="2" placeholder="Write a comment…"></textarea></div><div class="col-md-4"><input class="form-control form-control-sm mb-1" id="cp" placeholder="about a file (optional): path:line" list="mrfiles"><datalist id="mrfiles">${((m.diff || {}).files || []).map((f) => `<option value="${esc(f.path)}">`).join("")}</datalist><button class="btn btn-sm btn-dark" id="cs">Comment</button></div></div>` : ""}</div>
      ${m.diff ? `<div class="vk-card"><h3><i class="bi bi-file-diff"></i>Changes</h3>${diffHtml(m.diff)}</div>` : ""}`;
    const on = (id, fn) => { const b = $("#" + id); if (b) b.onclick = fn; };
    on("ap", () => act({ action: "approve" })); on("cl", () => act({ action: "close" }));
    on("mg", () => act({ action: "merge", delete_branch: true })); on("sq", () => act({ action: "merge", squash: true, delete_branch: true }));
    on("cs", () => { const [p, l] = $("#cp").value.split(":"); act({ action: "comment", body: $("#cb").value, path: (p || "").trim(), line: +l || null }); });
    K.$$("[data-res]").forEach((b) => (b.onclick = () => { const [id, v] = b.dataset.res.split("|"); act({ action: "resolve", comment: id, resolved: v === "1" }); }));
    if (m.status === "open" && (m.pipeline === "running" || m.pipeline === "pending")) again(() => oneMr(el, info, n), 4000);
  }

  // ------------------------------------------------------------------ pipelines
  async function pipelines(name, el) {
    el = el || root();
    const h = hash();
    if (h.p) return onePipeline(el, h.p);
    const { pipelines: ps, runner } = await A.get("pipelines/" + (name ? "?repo=" + name : ""));
    if (!name) $("#vkActions").innerHTML = "";
    el.innerHTML = `${runner ? "" : `<div class="alert alert-warning py-2">The runner is switched off — pipelines do not start.</div>`}
      ${canWrite && name ? `<div class="mb-2"><button class="btn btn-sm btn-dark" id="runP"><i class="bi bi-play-fill me-1"></i>Run a pipeline</button></div>` : ""}
      <div class="vk-card">${ps.map((p) => `<a class="vk-row text-reset text-decoration-none" href="${name ? "" : `/forge/r/${p.repo}/`}#${q({ tab: "pipelines", p: p.id })}">${dot(p.status)}
      <div class="grow"><div class="t">#${p.number} ${esc(p.message || p.ref)}</div><small>${name ? "" : esc(p.repo) + " · "}${esc(p.ref)} ${esc(p.sha.slice(0, 8))} · ${esc(p.trigger)} by ${esc(p.author)} · ${K.ago(p.created)}${p.finished && p.started ? " · " + K.dur((new Date(p.finished) - new Date(p.started)) / 1000) : ""}</small>${p.error ? `<small class="text-danger">${esc(p.error)}</small>` : ""}</div>${K.pill(p.status)}</a>`).join("") ||
      empty("bi-play-circle", `No pipeline yet. Add a file named <code>.ehs-ci.yml</code> to a repository:<div class="vk-code text-start mx-auto mt-3" style="max-width:520px">stages: [test, deploy]\n\ntests:\n  stage: test\n  script:\n    - pip install -r requirements.txt\n    - pytest -q\n\ngo live:\n  stage: deploy\n  only: [main]\n  when: manual\n  environment: production\n  backup: This box (daily)   # a restore point first\n  script: ./deploy.sh</div>`)}</div>`;
    const rp = $("#runP"); if (rp) rp.onclick = async () => { const info = await A.get(R(""));
      K.modal({ title: "Run a pipeline", ok: "Run", body: `<label class="form-label small fw-semibold mb-1">On</label><select class="form-select mb-2" name="ref">${info.branches.map((b) => `<option>${esc(b.name)}</option>`).join("")}${info.tags.map((t) => `<option>${esc(t.name)}</option>`).join("")}</select>
        <label class="form-label small fw-semibold mb-1">Variables (NAME=value, one per line)</label><textarea class="form-control font-monospace" name="vars" rows="2"></textarea>`,
        onOk: async (m) => { const vars = Object.fromEntries(m.querySelector("[name=vars]").value.split("\n").map((l) => l.split(/=(.*)/s).slice(0, 2).map((x) => x.trim())).filter((x) => x[0])); const r = await A.post("pipelines/", { repo: name, ref: K.val(m, "ref"), variables: vars }); go({ tab: "pipelines", p: r.pipeline.id }); } }); };
    if (ps.some((p) => p.status === "running" || p.status === "pending")) again(() => pipelines(name, el), 3000);
  }
  async function onePipeline(el, id) {
    let cur = null, off = 0, stop = false;
    window.addEventListener("hashchange", () => (stop = true), { once: true });
    el.innerHTML = `<div class="vk-card mb-3" id="ph"></div><div class="vk-card"><div class="d-flex align-items-center gap-2 mb-2"><b id="jn">Pick a step</b><span id="js"></span></div><div class="vk-log" id="jl" style="min-height:160px"></div></div>`;
    const draw = async () => {
      const { pipeline: p } = await A.get(`pipelines/${id}/`);
      const live = p.status === "running" || p.status === "pending";
      $("#ph").innerHTML = `<div class="d-flex gap-2 align-items-center flex-wrap mb-2">${K.pill(p.status)}<b>#${p.number} ${esc(p.message || "")}</b><span class="small text-muted">${esc(p.ref)} ${sha8(p.sha)} · ${esc(p.trigger)} by ${esc(p.author)} · ${K.ago(p.created)}</span><span class="ms-auto"></span>
        ${canWrite ? (live ? `<button class="btn btn-sm btn-outline-danger" id="pc">Cancel</button>` : `<button class="btn btn-sm btn-outline-secondary" id="pr"><i class="bi bi-arrow-repeat me-1"></i>Run again</button>`) : ""}</div>
        ${p.error ? `<div class="alert alert-danger py-2 mb-0">${esc(p.error)}</div>` : `<div class="vk-stage">${p.stages.map((s) => `<div><h4>${esc(s)}</h4>${p.jobs.filter((j) => j.stage === s).map((j) => `<div class="vk-jobchip ${cur === j.id ? "on" : ""}" data-job="${j.id}">${dot(j.status)}<span class="grow">${esc(j.name)}</span>
          ${j.seconds != null ? `<small class="text-muted">${K.dur(j.seconds)}</small>` : ""}${canWrite && j.status === "manual" ? `<button class="btn btn-sm btn-dark py-0" data-play="${j.id}" title="Run this step"><i class="bi bi-play-fill"></i></button>` : ""}</div>`).join("")}</div>`).join("")}</div>`}`;
      const on = (i, b) => { const x = $("#" + i); if (x) x.onclick = async () => { try { const r = await A.post(`pipelines/${id}/`, b); if (b.action === "retry") go({ tab: "pipelines", p: r.pipeline.id }); else draw(); } catch (e) { K.fail(e); } }; };
      on("pc", { action: "cancel" }); on("pr", { action: "retry" });
      K.$$("[data-job]").forEach((c) => (c.onclick = () => { cur = c.dataset.job; off = 0; $("#jl").textContent = ""; $("#jn").textContent = p.jobs.find((j) => j.id === cur).name; draw(); }));
      K.$$("[data-play]").forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); try { await A.post(`pipelines/${id}/`, { action: "play", job: b.dataset.play }); cur = b.dataset.play; off = 0; $("#jl").textContent = ""; setTimeout(draw, 600); } catch (x) { K.fail(x); } }));
      if (cur == null && p.jobs.length) { const pick = p.jobs.find((j) => j.status === "failed") || p.jobs.find((j) => j.status === "running") || p.jobs[p.jobs.length - 1]; cur = pick.id; $("#jn").textContent = pick.name; }
      let jl = false;
      if (cur != null) { const r = await A.get(`jobs/${cur}/log/?offset=${off}`); off = r.offset; const box = $("#jl"); box.textContent += r.text; box.scrollTop = box.scrollHeight; $("#js").innerHTML = K.pill(r.status) + (r.note ? ` <span class="small text-danger">${esc(r.note)}</span>` : ""); jl = r.status === "running" || r.status === "pending"; }
      if (!stop && (live || jl)) setTimeout(() => draw().catch(() => {}), 1500);
    };
    await draw();
  }

  async function deploy(el, info) {
    el.innerHTML = `<div class="vk-card">${info.environments.map((e) => `<div class="mb-3"><h3><i class="bi bi-rocket-takeoff"></i>${esc(e.name)} ${e.url ? `<a class="small fw-normal" href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.url)}</a>` : ""}</h3>
      ${e.history.map((d, i) => `<div class="vk-row"><div class="grow"><div class="t">${sha8(d.sha)} <span class="fw-normal">${esc(d.ref)}</span> ${i === 0 ? K.pill("ok", "running now") : ""}</div><small>pipeline #${d.pipeline ?? "?"} · ${esc(d.by)} · ${K.when(d.at)}</small></div>
        ${i > 0 && canWrite ? `<button class="btn btn-sm btn-outline-danger" data-rb="${esc(e.name)}|${d.sha}"><i class="bi bi-arrow-counterclockwise me-1"></i>Roll back to this</button>` : ""}</div>`).join("")}</div>`).join("") ||
      empty("bi-rocket-takeoff", "No deployment yet. Give a step <code>environment: production</code> and each successful run is recorded here — with one-click roll back to any earlier one.")}</div>`;
    K.$$("[data-rb]").forEach((b) => (b.onclick = async () => { const [environment, sha] = b.dataset.rb.split("|"); if (await K.confirm("Roll back?", `Run the pipeline of ${esc(sha.slice(0, 8))} again for “${esc(environment)}”. Manual steps still wait for you.`, "Roll back", true)) { try { const r = await A.post(R("rollback/"), { environment, sha }); go({ tab: "pipelines", p: r.pipeline.id }); } catch (e) { K.fail(e); } } }));
  }

  const LINK = { same: ["in step", "text-success"], ahead: ["work here, not there yet", "text-primary"], new: ["made here, not there yet", "text-primary"],
    behind: ["newer there: comes in", "text-muted"], theirs: ["new there: comes in", "text-muted"], diverged: ["changed on both sides: merge", "text-danger"],
    gone: ["deleted there, kept here", "text-warning"] };
  const saidLink = (r) => {
    if (!r) return "";
    const words = { arrived: "new from there", pulled: "brought up to date", pushed: "sent" };
    const out = [];
    for (const side of ["pulled", "pushed"]) for (const [b, v] of Object.entries(r[side] || {})) if (words[v] || /^(refused|deleted|changed on both|held back|the box takes)/.test(v)) out.push(`${b}: ${words[v] || v}`);
    return out.join(" · ") || r.note || "Nothing new on either side.";
  };

  async function repoSettings(el, info) {
    const r = info.repo;
    el.innerHTML = `<div class="vk-grid"><div class="vk-card"><h3><i class="bi bi-shield-lock"></i>Rules</h3>${K.field("What is it", "description", r.description)}
      <label class="form-label small fw-semibold mb-1">Protected branches (one per line, * allowed) — change only through merge requests</label><textarea class="form-control font-monospace mb-2" name="protected" rows="2" placeholder="main&#10;release/*">${esc((r.protected || []).join("\n"))}</textarea>
      <div class="row g-2"><div class="col">${K.field("Approvals needed to merge", "approvals", r.approvals, 'type="number" min="0"')}</div><div class="col"><label class="form-label small fw-semibold mb-1">Default branch</label><select class="form-select" name="default_branch">${info.branches.map((b) => `<option ${b.name === r.default_branch ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select></div></div>
      <div class="form-check"><input class="form-check-input" type="checkbox" name="require_green" id="rg" ${r.require_green ? "checked" : ""}><label class="form-check-label" for="rg">Merge only when the pipeline passed</label></div>
      <div class="form-check mb-2"><input class="form-check-input" type="checkbox" name="public" id="pb" ${r.public ? "checked" : ""}><label class="form-check-label" for="pb">Anyone on the network may clone it without signing in</label></div>
      <button class="btn btn-dark btn-sm" id="save">Save</button></div>
      <div class="vk-card"><h3><i class="bi bi-github"></i>GitHub (or GitLab, another box)</h3><select class="form-select mb-2" name="mirror_mode"><option value="none">Not linked</option><option value="link" ${r.mirror_mode === "link" ? "selected" : ""}>Linked both ways, safely: its changes come in, mine go out when I say</option><option value="pull" ${r.mirror_mode === "pull" ? "selected" : ""}>Mirror from it every 15 minutes (the box is a copy, overwritten)</option><option value="push" ${r.mirror_mode === "push" ? "selected" : ""}>Mirror to it every 15 minutes (it is a copy of the box, overwritten)</option></select>
      ${K.field("Address", "mirror_url", r.mirror_url, 'placeholder="github.com/you/project"')}${K.field(`Token (kept sealed; ${r.mirror_has_secret ? "one is kept — empty = unchanged" : "none yet"})`, "mirror_secret", "", 'type="password" autocomplete="new-password"', '<a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">Make one on GitHub</a>: only this project, Contents: Read and write.')}
      <div id="lkBox" ${r.mirror_mode === "link" ? "" : "hidden"}><div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" name="link_push_auto" id="lpa" ${r.link_push_auto ? "checked" : ""}><label class="form-check-label small" for="lpa">Send what is pushed to the box to it by itself</label></div>
        <label class="form-label small fw-semibold mb-1" for="osc">When a password is about to go there</label><select class="form-select form-select-sm mb-2" name="on_secret" id="osc">${[["ask", "Ask me first (fix, push anyway, or by hand)"], ["fix", "Fix it by itself, then push"], ["hold", "Hold it back quietly, I fix it myself"], ["push", "Push it anyway, never check"]].map(([v, t]) => `<option value="${v}" ${r.on_secret === v ? "selected" : ""} ${v === "push" && !admin && r.on_secret !== v ? "disabled" : ""}>${t}</option>`).join("")}</select>
        ${Object.keys(r.link_state || {}).length ? `<div class="small mb-2">${Object.entries(r.link_state).slice(0, 12).map(([b, v]) => `<div class="d-flex gap-2"><code>${esc(b)}</code><span class="ms-auto ${LINK[v] ? LINK[v][1] : ""}">${esc(LINK[v] ? LINK[v][0] : v)}</span></div>`).join("")}</div>` : ""}</div>
      <div class="small ${r.mirror_note ? "text-danger" : "text-muted"} mb-2">${esc(r.mirror_note || (r.mirrored ? "Last looked " + K.ago(r.mirrored) : ""))}</div>
      <div class="d-flex gap-2 flex-wrap">${r.mirror_mode === "link" ? `<button class="btn btn-outline-secondary btn-sm" id="lpull"><i class="bi bi-cloud-arrow-down me-1"></i>Save and pull</button><button class="btn btn-outline-primary btn-sm" id="lpush" ${r.mirror_has_secret ? "" : 'disabled title="Add a token first"'}><i class="bi bi-cloud-arrow-up me-1"></i>Save and push</button>${r.link_web ? `<a class="btn btn-link btn-sm" href="${esc(r.link_web)}" target="_blank" rel="noopener">Open it</a>` : ""}` : `<button class="btn btn-outline-secondary btn-sm" id="mnow">Save and mirror now</button>`}</div></div>
      <div class="vk-card"><h3><i class="bi bi-key"></i>Access tokens<button class="btn btn-sm btn-outline-secondary ms-auto" id="ntok">New</button></h3><div class="small text-muted mb-1">For scripts and servers: use the token as the git password (any user name).</div>
      ${info.tokens.map((t) => `<div class="vk-row"><div class="grow"><div class="t">${esc(t.name)} ${t.write ? K.pill("warn", "may push") : K.pill("", "clone only")}</div><small>${t.last_used ? "used " + K.ago(t.last_used) : "never used"}</small></div><button class="btn btn-sm btn-outline-danger" data-tdel="${t.id}"><i class="bi bi-trash"></i></button></div>`).join("")}</div>
      <div class="vk-card"><h3><i class="bi bi-alarm"></i>Scheduled pipelines<button class="btn btn-sm btn-outline-secondary ms-auto" id="nsch">New</button></h3>
      ${info.schedules.map((s) => `<div class="vk-row"><div class="grow"><div class="t">${esc(s.ref)} — ${esc(s.schedule.every)} ${esc(s.schedule.at || "")}</div><small>${esc(s.note)} · next ${K.ago(s.next)}</small></div><button class="btn btn-sm btn-outline-danger" data-sdel="${s.id}"><i class="bi bi-trash"></i></button></div>`).join("") || `<div class="text-muted small">None (nightly builds, weekly reports…).</div>`}</div>
      ${admin && !r.is_config ? `<div class="vk-card"><h3 class="text-danger"><i class="bi bi-trash"></i>Delete</h3><p class="small text-muted">${K.size(r.size)} of history. Backups made before still hold it.</p><button class="btn btn-outline-danger btn-sm" id="rdel">Delete this repository…</button></div>` : ""}</div>`;
    const save = async (extra) => { try { const res = await A.post(R(""), { description: K.val(el, "description"), protected: el.querySelector("[name=protected]").value.split("\n"), approvals: +K.val(el, "approvals"), default_branch: K.val(el, "default_branch"), require_green: K.val(el, "require_green"), public: K.val(el, "public"), mirror_mode: K.val(el, "mirror_mode"), mirror_url: K.val(el, "mirror_url"), mirror_secret: K.val(el, "mirror_secret"), ...(K.val(el, "mirror_mode") === "link" ? { link_push_auto: !!K.val(el, "link_push_auto") } : {}), ...extra });
      K.toast(saidLink(res.link_result) || "Saved."); repo(); } catch (e) { K.fail(e); } };
    $("#save").onclick = () => save({});
    const mn = $("#mnow"); if (mn) mn.onclick = () => save({ action: K.val(el, "mirror_mode") === "link" ? "pull_now" : "mirror_now" });
    const lp = $("#lpull"); if (lp) lp.onclick = () => save({ action: "pull_now" });
    const lq = $("#lpush"); if (lq) lq.onclick = () => save({ action: "push_now" });
    el.querySelector("[name=mirror_mode]").addEventListener("change", (e) => { $("#lkBox").hidden = e.target.value !== "link"; });
    $("#ntok").onclick = () => K.modal({ title: "New access token", ok: "Create", body: `${K.field("Name", "name", "", 'placeholder="build server"')}<div class="form-check"><input class="form-check-input" type="checkbox" name="write" id="tw"><label class="form-check-label" for="tw">May push</label></div>`,
      onOk: async (m) => { const t = await A.post(R("token/"), { name: K.val(m, "name"), write: K.val(m, "write") }); K.modal({ title: "The token (shown once)", ok: "Copy", cancel: "Close", body: `<div class="vk-code">${esc(t.token)}</div>`, onOk: () => { K.copy(t.token); return false; } }); repo(); } });
    $("#nsch").onclick = () => K.modal({ title: "Scheduled pipeline", ok: "Add", body: `<label class="form-label small fw-semibold mb-1">On</label><select class="form-select mb-2" name="ref">${info.branches.map((b) => `<option>${esc(b.name)}</option>`).join("")}</select><div class="row g-2"><div class="col"><label class="form-label small fw-semibold mb-1">Every</label><select class="form-select" name="every"><option value="daily">day</option><option value="hourly">hour</option></select></div><div class="col">${K.field("At", "at", "02:00", 'type="time"')}</div></div>${K.field("Note", "note", "", 'placeholder="nightly build"')}`,
      onOk: async (m) => { await A.post(R("schedule/"), { ref: K.val(m, "ref"), note: K.val(m, "note"), schedule: { every: K.val(m, "every"), at: K.val(m, "at") } }); repo(); } });
    K.$$("[data-tdel]").forEach((b) => (b.onclick = async () => { await A.post(R("token/"), { delete: b.dataset.tdel }); repo(); }));
    K.$$("[data-sdel]").forEach((b) => (b.onclick = async () => { await A.post(R("schedule/"), { delete: b.dataset.sdel }); repo(); }));
    const rd = $("#rdel"); if (rd) rd.onclick = () => K.modal({ title: "Delete " + esc(r.name), danger: true, ok: "Delete for ever", body: K.field("Type the repository's name", "confirm"), onOk: async (m) => { await A.del(R(""), { confirm: K.val(m, "confirm") }); location.href = "/forge/"; } });
  }

  // ------------------------------------------------------------------ the box's configuration
  async function config() {
    const { commits: cs, repo: name, enabled } = await A.get("config/");
    repoName = name;
    $("#vkActions").innerHTML = `<button class="btn btn-dark btn-sm" id="snap"><i class="bi bi-camera me-1"></i>Record the present state</button>`;
    root().innerHTML = `${enabled ? "" : `<div class="alert alert-warning py-2">Recording at every Apply is switched off (Runner & secrets).</div>`}
      <div class="row g-3"><div class="col-lg-5"><div class="vk-card">${cs.map((c, i) => `<div class="vk-row" data-c="${c.sha}" data-prev="${(cs[i + 1] || {}).sha || ""}" style="cursor:pointer"><span class="vk-dot ${i === 0 ? "ok" : ""}"></span><div class="grow"><div class="t small">${esc(c.subject)}</div><small>${esc(c.author)} · ${K.when(c.time)}</small></div>${sha8(c.sha)}</div>`).join("") ||
        empty("bi-clock-history", "Nothing recorded yet. Press Apply (or “Record the present state”): every Apply becomes a commit you can compare and put back.")}</div></div>
      <div class="col-lg-7"><div class="vk-card" id="cd"><div class="vk-empty"><i class="bi bi-file-diff"></i>Pick an Apply to see exactly what it changed.</div></div></div></div>
      <p class="small text-muted mt-3">It is an ordinary repository (<a href="/forge/r/${name}/">${name}</a>): clone it, read it, mirror it off the box. Customers' vouchers, sales and sessions are not in it — those belong to the backups.</p>`;
    $("#snap").onclick = async () => { try { const r = await A.post("config/", { action: "snapshot" }); K.toast(r.note || "Recorded " + r.sha.slice(0, 8)); config(); } catch (e) { K.fail(e); } };
    K.$$("[data-c]").forEach((row) => (row.onclick = async () => {
      const sha = row.dataset.c;
      try {
        const { commit: c } = await A.get(R(`commits/${sha}/`));
        $("#cd").innerHTML = `<div class="d-flex gap-2 align-items-center mb-2"><b>${esc(c.subject)}</b><span class="ms-auto"></span><button class="btn btn-sm btn-outline-danger" id="rb"><i class="bi bi-arrow-counterclockwise me-1"></i>Put this state back…</button></div>${diffHtml(c)}`;
        $("#rb").onclick = () => K.modal({ title: "Put this state back", danger: true, ok: "Roll back", body: `<p>The settings recorded in ${sha8(sha)} (${K.when(c.time)}) are loaded again. The present state is recorded first, so you can undo this too. Nothing reaches the network until you press <b>Apply</b>.</p>${K.field("Type ROLLBACK to confirm", "confirm")}`,
          onOk: async (m) => { const r = await A.post("config/", { action: "restore", sha, confirm: K.val(m, "confirm") }); K.toast(r.note); config(); } });
      } catch (e) { K.fail(e); }
    }));
  }

  // ------------------------------------------------------------------ runner & secrets
  async function settings() {
    const { secrets: ss, settings: s, repos: rs } = await A.get("secrets/");
    const sw = (k, l, hint) => `<div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" name="${k}" id="f-${k}" ${s[k] ? "checked" : ""}><label class="form-check-label" for="f-${k}">${l}<div class="form-text mt-0">${hint}</div></label></div>`;
    root().innerHTML = `<div class="vk-grid"><div class="vk-card"><h3><i class="bi bi-cpu"></i>Runner</h3>
      ${sw("runner_enabled", "Run pipelines on this box", "Each step runs as the unprivileged user ehs-ci in its own locked-down unit: read-only system, no access to the box's settings or keys, limits below.")}
      ${sw("allow_network", "Steps may use the network", "Needed to download packages. A step can also ask for none: <code>network: false</code>.")}
      ${sw("config_history", "Record the box's configuration at every Apply", "")}
      <div class="row g-2"><div class="col">${K.field("Time limit (s)", "job_timeout", s.job_timeout, 'type="number"')}</div><div class="col">${K.field("Memory (MB)", "memory_mb", s.memory_mb, 'type="number"')}</div><div class="col">${K.field("CPU (%)", "cpu_percent", s.cpu_percent, 'type="number"')}</div><div class="col">${K.field("Keep pipelines", "keep_pipelines", s.keep_pipelines, 'type="number"')}</div></div>
      <button class="btn btn-dark btn-sm" id="save">Save</button></div>
      <div class="vk-card"><h3><i class="bi bi-key"></i>Secrets<button class="btn btn-sm btn-outline-secondary ms-auto" id="ns">New</button></h3><div class="small text-muted mb-1">Given to steps as environment variables, hidden in logs, sealed in the database.</div>
      ${ss.map((x) => `<div class="vk-row"><div class="grow"><div class="t font-monospace">${esc(x.name)}</div><small>${x.repo ? esc(x.repo) : "every repository"}${x.protected_only ? " · protected branches only" : ""}</small></div><button class="btn btn-sm btn-outline-danger" data-xdel="${x.id}"><i class="bi bi-trash"></i></button></div>`).join("") || `<div class="text-muted small">None.</div>`}</div></div>`;
    $("#save").onclick = async () => { const el = root(); try { await A.post("settings/", Object.fromEntries(["runner_enabled", "allow_network", "config_history", "job_timeout", "memory_mb", "cpu_percent", "keep_pipelines"].map((k) => [k, K.val(el, k)]))); K.toast("Saved."); } catch (e) { K.fail(e); } };
    $("#ns").onclick = () => K.modal({ title: "New secret", ok: "Save", body: `${K.field("Name", "name", "", 'placeholder="DEPLOY_PASSWORD"')}${K.field("Value", "value", "", 'type="password" autocomplete="new-password"')}<label class="form-label small fw-semibold mb-1">For</label><select class="form-select mb-2" name="repo"><option value="">every repository</option>${rs.map((r) => `<option>${esc(r)}</option>`).join("")}</select>
      <div class="form-check"><input class="form-check-input" type="checkbox" name="protected_only" id="po"><label class="form-check-label" for="po">Only pipelines on protected branches get it</label></div>`,
      onOk: async (m) => { await A.post("secrets/", { name: K.val(m, "name"), value: m.querySelector("[name=value]").value, repo: K.val(m, "repo"), protected_only: K.val(m, "protected_only") }); settings(); } });
    K.$$("[data-xdel]").forEach((b) => (b.onclick = async () => { await A.post("secrets/", { delete: b.dataset.xdel }); settings(); }));
  }
})();
