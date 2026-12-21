/* Code › Connect & editors: copy buttons, the repository picker. */
(function () {
  "use strict";
  function copy(text, btn) {
    const done = () => { const i = btn.querySelector("i"); if (!i) return; const c = i.className; i.className = "bi bi-check2"; setTimeout(() => { i.className = c; }, 1400); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done, () => fallback(text, done)); } else { fallback(text, done); }
  }
  function fallback(text, done) {
    const t = document.createElement("textarea"); t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    document.body.appendChild(t); t.select(); try { document.execCommand("copy"); done(); } catch (e) { /* nothing to do */ } t.remove();
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy],[data-copy-from]");
    if (!b) return;
    e.preventDefault();
    const from = b.getAttribute("data-copy-from");
    copy(from ? document.getElementById(from).textContent : b.getAttribute("data-copy"), b);
  });
  document.querySelectorAll("select[data-autosubmit]").forEach((s) => s.addEventListener("change", () => s.form.submit()));
})();
