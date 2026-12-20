/* Background jobs, the browser half of apps/core/background.py.
 *
 * - Every form you send is labelled with the button you pressed, so its notification says "Connect" or
 *   "Bring in" rather than a web address. A form marked data-ehs-wait waits for its answer as before.
 * - A small chip shows how many jobs are still running (it opens the list).
 * - When a job ends — on this page or any other — a toast says whether it worked, what it said, and offers
 *   its link (Open · Download · See the result). Unseen ones show on the next page you open.
 */
(function () {
  "use strict";
  if (window.EHSbg) return;
  const FEED = "/bg/feed/";
  let running = 0, timer = null, busy = false;

  function csrf() {
    const i = document.querySelector("input[name=csrfmiddlewaretoken]");
    if (i) return i.value;
    const m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? m[1] : "";
  }
  const esc = t => String(t == null ? "" : t).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

  // ── label every form with the button pressed ─────────────────────────────
  document.addEventListener("submit", function (e) {
    const f = e.target;
    if (!(f instanceof HTMLFormElement) || (f.method || "").toLowerCase() !== "post") return;
    const put = (name, value) => {
      let i = f.querySelector(`input[type=hidden][name="${name}"]`);
      if (!i) { i = document.createElement("input"); i.type = "hidden"; i.name = name; f.appendChild(i); }
      i.value = value;
    };
    const b = e.submitter;
    let label = b ? (b.getAttribute("data-ehs-label") || b.title || b.textContent || b.value || "") : "";
    label = label.replace(/\s+/g, " ").trim();
    const where = (document.querySelector(".ehs-page-title h1") || {}).textContent || "";
    if (label && where && !label.toLowerCase().includes(where.trim().toLowerCase())) label = `${where.trim()}: ${label}`;
    if (label) put("_ehs_label", label.slice(0, 80));
    if (f.hasAttribute("data-ehs-wait") || (b && b.hasAttribute("data-ehs-wait"))) put("_ehs_wait", "1");
  }, true);

  // ── the chip and the toasts ──────────────────────────────────────────────
  function shell() {
    let box = document.getElementById("ehs-bg");
    if (box) return box;
    const st = document.createElement("style");
    st.textContent = `#ehs-bg{position:fixed;right:16px;bottom:16px;z-index:1090;display:flex;flex-direction:column;gap:8px;align-items:flex-end;max-width:min(420px,calc(100vw - 32px))}
#ehs-bg .bg-toast{background:#fff;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.15);padding:12px 14px;display:flex;gap:10px;border-left:4px solid #0b7a4b;animation:ehsbgIn .25s ease-out;width:100%}
#ehs-bg .bg-toast.failed{border-left-color:#c0392b}#ehs-bg .bg-toast .t{font-weight:600}#ehs-bg .bg-toast .x{font-size:.85rem;color:#555;word-break:break-word}
#ehs-bg .bg-toast.failed .x{color:#a52a1a}#ehs-bg .bg-toast .cl{border:0;background:none;margin-left:auto;color:#888;font-size:1.1rem;line-height:1}
#ehs-bg .bg-chip{background:#1d2120;color:#fff;border-radius:999px;padding:6px 12px;font-size:.85rem;text-decoration:none;display:flex;gap:8px;align-items:center;box-shadow:0 6px 18px rgba(0,0,0,.2)}
#ehs-bg .bg-toast.chat{border-left-color:#0c4da2;cursor:pointer}
.ehs-chat-n{margin-left:auto;background:#0b7a4b;color:#fff;border-radius:999px;font-size:.7rem;font-weight:700;padding:0 .45rem;line-height:1.35rem;min-width:1.35rem;text-align:center}
@keyframes ehsbgIn{from{transform:translateY(12px);opacity:0}to{transform:none;opacity:1}}`;
    document.head.appendChild(st);
    box = document.createElement("div");
    box.id = "ehs-bg";
    box.setAttribute("aria-live", "polite");
    document.body.appendChild(box);
    return box;
  }

  function chip(n, items) {
    const box = shell();
    let c = box.querySelector(".bg-chip");
    if (!n) { if (c) c.remove(); return; }
    if (!c) { c = document.createElement("a"); c.className = "bg-chip"; c.href = "/bg/"; box.appendChild(c); }
    const first = items && items[0] ? items[0].label : "";
    c.innerHTML = `<span class="spinner-border spinner-border-sm"></span> ${n === 1 ? esc(first || "1 job") + " — working…" : n + " jobs working…"}`;
  }

  function toast(x) {
    const box = shell();
    const t = document.createElement("div");
    t.className = "bg-toast" + (x.state === "failed" ? " failed" : x.state === "chat" ? " chat" : "");
    t.setAttribute("role", x.state === "failed" ? "alert" : "status");
    const icon = x.state === "failed" ? '<i class="bi bi-x-circle-fill text-danger fs-5"></i>'
      : x.state === "chat" ? '<i class="bi bi-chat-dots-fill text-primary fs-5"></i>' : '<i class="bi bi-check-circle-fill text-success fs-5"></i>';
    const link = x.link ? ` <a href="${esc(x.link)}" class="btn btn-sm btn-light mt-1">${esc(x.link_label || "Open")}</a>` : "";
    t.innerHTML = `${icon}<div><div class="t">${esc(x.label)}</div><div class="x">${esc(x.text)}</div>${link}</div><button class="cl" aria-label="Close">&times;</button>`;
    t.querySelector(".cl").onclick = (e) => { e.stopPropagation(); t.remove(); };
    if (x.state === "chat" && x.link) t.addEventListener("click", () => { location.href = x.link; });
    if (x.key) box.querySelectorAll(`.bg-toast[data-key="${x.key}"]`).forEach((o) => o.remove());   // one per chat
    if (x.key) t.dataset.key = x.key;
    box.insertBefore(t, box.firstChild);
    if (x.state !== "failed") setTimeout(() => t.remove(), 12000);   // a failure stays until you close it
  }

  // ── the file server chat: a chime, a toast and the badge on Chat, on every page ──────────────────
  function chatNews(c) {
    shell();
    const a = document.querySelector('#ehsNav a[href="/files/chat/"]');
    if (a) {
      let b = a.querySelector(".ehs-chat-n");
      if (c.unread) {
        if (!b) { b = document.createElement("span"); b.className = "ehs-chat-n"; a.appendChild(b); }
        b.textContent = c.unread > 99 ? "99+" : String(c.unread);
      } else if (b) b.remove();
    }
    if (!c.last) return;
    let seen = "";
    try { seen = sessionStorage.getItem("ehs.chat.seen") || ""; sessionStorage.setItem("ehs.chat.seen", c.last > seen ? c.last : seen); } catch (e) { /* private mode */ }
    if (!seen || c.last <= seen) return;              // a new tab's first look: what came before is not news
    if (window.EHSchatPage) return;                   // the chat page plays and shows its own
    const played = !!(window.EHSchime && EHSchime.fresh(c.chat + "|" + c.last) && EHSchime.play("message"));
    const body = (c.title !== c.sender ? c.sender + ": " : "") + c.text;
    toast({label: c.title, text: body, link: "/files/chat/?c=" + c.chat, link_label: "Open", state: "chat", key: "chat-" + c.chat});
    if (document.hidden && "Notification" in window && Notification.permission === "granted") {
      try { new Notification(c.title, {body: body, tag: "chat-" + c.chat, silent: played}); } catch (e) { /* not allowed here */ }
    }
  }

  async function poll() {
    if (busy) return;
    busy = true;
    try {
      const r = await fetch(FEED, {credentials: "same-origin", headers: {"Accept": "application/json"}});
      if (r.ok) {
        const d = await r.json();
        const was = running;
        running = (d.running || []).length;
        chip(running, d.running);
        (d.new || []).slice(0, 5).reverse().forEach(toast);
        if (d.chat) chatNews(d.chat);
        if ((d.new || []).length) {
          await fetch(FEED, {method: "POST", credentials: "same-origin",
            headers: {"X-CSRFToken": csrf(), "Accept": "application/json", "X-Requested-With": "fetch"}});
        }
        if (was && !running) document.dispatchEvent(new CustomEvent("ehs:bg-done"));
      }
    } catch (e) { /* offline for a moment: next time */ }
    busy = false;
    clearTimeout(timer);
    timer = setTimeout(poll, document.hidden ? 20000 : (running ? 2500 : 10000));
  }

  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  window.EHSbg = {poll};
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", poll); else poll();
})();
