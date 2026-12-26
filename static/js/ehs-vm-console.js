/* A machine's screen, keyboard and mouse in the browser (noVNC, static/vendor/novnc). */
const b = document.body, name = b.dataset.vm, $ = (s) => document.querySelector(s);
const say = (t) => { $("#say").textContent = t; }, over = $("#over");
const { default: RFB } = await import(b.dataset.rfb);
let rfb = null, wait = 1000, leaving = false;

async function open() {
  let pw = "";
  try {
    const r = await fetch(location.pathname, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": b.dataset.csrf, Accept: "application/json" } });
    pw = (await r.json()).password || "";
  } catch (e) { return again("The box does not answer."); }
  rfb = new RFB($("#scr"), (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/vm/ws/" + name, { credentials: { password: pw } });
  rfb.scaleViewport = true; rfb.focusOnClick = true; rfb.background = "#0a1210"; rfb.qualityLevel = 7; rfb.compressionLevel = 2;
  rfb.addEventListener("connect", () => { over.hidden = true; wait = 1000; say("Connected"); rfb.focus(); });
  rfb.addEventListener("disconnect", () => again("Its screen is off."));
  rfb.addEventListener("securityfailure", () => say("The screen did not accept the box."));
}
/* off, restarting or a break in the line: look again, a little slower each time */
function again(text) {
  rfb = null; if (leaving) return;
  say(text + " Looking again…"); over.hidden = false; $("#over p").textContent = text; $("#over button").hidden = false;
  setTimeout(open, wait); wait = Math.min(wait * 1.6, 8000);
}
addEventListener("pagehide", () => { leaving = true; });

const ENTER = 0xff0d, TAB = 0xff09, SHIFT = 0xffe1;
const sym = (c) => c === "\n" ? ENTER : c === "\t" ? TAB : (c.codePointAt(0) < 256 ? c.codePointAt(0) : 0x1000000 + c.codePointAt(0));
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
async function type(text) {
  for (const c of text.replace(/\r\n?/g, "\n")) {
    if (!rfb) return;
    const up = /[A-Z~!@#$%^&*()_+{}|:"<>?]/.test(c);          // many systems want to see Shift itself
    if (up) rfb.sendKey(SHIFT, "ShiftLeft", true);
    rfb.sendKey(sym(c), null, true); rfb.sendKey(sym(c), null, false);
    if (up) rfb.sendKey(SHIFT, "ShiftLeft", false);
    await pause(18);
  }
}
const soft = $("#soft"), dlg = $("#typer");
soft.addEventListener("input", () => { const t = soft.value; soft.value = ""; type(t); });
soft.addEventListener("keydown", (e) => { const k = { Backspace: 0xff08, Enter: ENTER, Tab: TAB, Escape: 0xff1b, ArrowLeft: 0xff51, ArrowUp: 0xff52, ArrowRight: 0xff53, ArrowDown: 0xff54 }[e.key]; if (k && rfb) { e.preventDefault(); rfb.sendKey(k, null); } });
dlg.addEventListener("close", async () => { const t = $("#tx").value; $("#tx").value = ""; if (dlg.returnValue === "go") await type(t + ($("#ent").checked ? "\n" : "")); if (rfb) rfb.focus(); });
$("nav").addEventListener("click", async (e) => {
  const k = e.target.closest("button")?.dataset.k;
  if (k === "cad" && rfb) { rfb.sendCtrlAltDel(); rfb.focus(); }
  if (k === "type") dlg.showModal();
  if (k === "kb") soft.focus();
  if (k === "full") { if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen?.(); }
  if (k === "moment") {
    const d = new FormData(); d.append("a", "snap"); d.append("label", "From its screen"); d.append("csrfmiddlewaretoken", b.dataset.csrf);
    say("Keeping this moment. The screen may stand still for a few seconds…");
    fetch("/vm/m/" + name + "/", { method: "POST", credentials: "same-origin", body: d, redirect: "manual" }).catch(() => say("The box did not answer."));
  }
});
open();
