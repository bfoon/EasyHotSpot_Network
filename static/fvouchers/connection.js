/* The box tests its public address the way a partner's phone uses it, and says what is wrong. */
(function () {
  "use strict";
  const n = document.querySelector("[data-fvtest]"); if (!n) return;
  const say = (ok, text) => { n.className = n.className.replace(/alert-\w+/, ok ? "alert-success" : "alert-danger"); n.innerHTML = `<i class="bi ${ok ? "bi-check-circle-fill" : "bi-exclamation-triangle-fill"}"></i> <span></span> `; n.querySelector("span").textContent = text; const b = document.createElement("button"); b.type = "button"; b.className = "btn btn-sm btn-light ms-1"; b.textContent = "Test again"; b.onclick = run; n.appendChild(b); };
  async function run() { n.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Testing the way through TapTap'; try { const d = await (await fetch("/files/vouchers/connection/test/", { headers: { "x-requested-with": "fetch" } })).json(); say(d.works, d.text); } catch (e) { say(false, "The test did not finish. Reload the page."); } }
  run();
})();
