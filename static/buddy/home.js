/* Easy's own page: try him on, hear him, choose the news. Saved as you click. */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s), $$ = (s) => [...document.querySelectorAll(s)], on = (k) => { const b = $(`[data-k=${k}].on`); return b && b.dataset.v; };
  const big = new EasyFur($("#big"), { fur: on("fur"), shape: on("shape"), wear: on("wear"), size: 1.12 }); big.mood("happy"); big.start(); setTimeout(() => big.act("wave"), 700); let T = 0;
  addEventListener("pointermove", (e) => big.look(e.clientX, e.clientY), { passive: true });
  $("#big").addEventListener("pointermove", (e) => { T += Math.abs(e.movementX) + Math.abs(e.movementY); if (T > 170) { T = 0; big.pet(.16); } }); $("#big").addEventListener("click", () => big.act("hop"));
  const save = async (d) => { const r = await fetch("/buddy/me/", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": $("input[name=csrfmiddlewaretoken]").value }, body: JSON.stringify(d) }); return r.json(); };
  $(".ezp").addEventListener("click", async (e) => {
    const t = e.target.closest("[data-try]"); if (t) { const k = t.dataset.try; big.sleep(k === "sleep"); big.paper = false; if (["wave", "dance", "cheer", "yawn", "sneeze", "paper"].includes(k)) { big.mood("happy"); big.act(k); } else if (k !== "sleep") big.mood(k); return; }
    const b = e.target.closest("[data-k]"); if (!b) return; const k = b.dataset.k, v = "b" in b.dataset ? !!b.dataset.b : b.dataset.v; b.parentNode.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
    if (["fur", "wear", "shape"].includes(k)) { big.dress(on("fur"), on("wear"), on("shape")); big.act("hop"); } if (k === "voice") $("#real").hidden = v !== "voice"; await save({ [k]: v }); if (window.Easy) { if (k === "movable" && !v) Easy.home(); Easy.dress({ [k]: v }); if (k === "voice" && v !== "off") hear(); }
  });
  $$("[data-c]").forEach((c) => c.addEventListener("change", () => save(c.dataset.c === "shown" ? { hidden: !c.checked } : { [c.dataset.c]: c.checked }).then(() => { if (c.dataset.c === "shown") location.reload(); })));
  // his voice
  const vo = $("#vo"), get = (k, d) => { try { return JSON.parse(localStorage.getItem("easy." + k)) ?? d; } catch (e) { return d; } }, put = (k, v) => { try { localStorage.setItem("easy." + k, JSON.stringify(v)); } catch (e) { /* private window */ } };
  function voices() { const all = window.speechSynthesis ? speechSynthesis.getVoices() : []; vo.replaceChildren(new Option(all.length ? "The best one for the language" : "This device has no voices", "")); all.forEach((v) => vo.add(new Option(`${v.name} (${v.lang})${v.localService ? "" : ", over the internet"}`, v.voiceURI))); vo.value = get("voice", ""); }
  voices(); if (window.speechSynthesis) speechSynthesis.addEventListener("voiceschanged", voices); $("#ra").value = get("rate", 1.04); $("#pi").value = get("pitch", 1.35);
  vo.addEventListener("change", () => { put("voice", vo.value); hear(); }); $("#ra").addEventListener("change", (e) => { put("rate", +e.target.value); hear(); }); $("#pi").addEventListener("change", (e) => { put("pitch", +e.target.value); hear(); });
  const LINES = ["Hello! I live in this box, and I keep an eye on everything.", "Shall I look how the Wi-Fi is doing?", "The light in my belly shows you how I feel."]; let n = 0;
  function hear() { if (!window.Easy) return big.act("wave"); Easy.say(LINES[n++ % LINES.length]); }
  $("#hear").addEventListener("click", hear); if (!window.Easy) $("#hear").disabled = true;
  // the big one speaks along with the small one
  if (window.Easy) { const m = Easy.fur.mouth.bind(Easy.fur); Easy.fur.mouth = (x) => { m(x); big.mouth(x); big.talking = Easy.fur.talking; }; }
  // the news
  const tags = $("#tags"); if (!tags) return; let topics = JSON.parse($("#topics").textContent);
  const draw = () => { tags.replaceChildren(...topics.map((t) => { const b = document.createElement("button"); b.type = "button"; b.textContent = t; b.title = "Take away"; b.insertAdjacentHTML("beforeend", ' <i class="bi bi-x"></i>'); b.onclick = async () => { topics = (await save({ topics: topics.filter((x) => x !== t) })).topics; draw(); }; return b; })); };
  draw(); $("#addT").addEventListener("submit", async (e) => { e.preventDefault(); const i = e.target.querySelector("input"); topics = (await save({ topics: topics.concat(i.value.split(",")) })).topics; i.value = ""; draw(); });
  const time = () => save({ paper_time: $("#daily").checked ? $("#at").value : "" }); $("#daily").addEventListener("change", time); $("#at").addEventListener("change", () => { if ($("#daily").checked) time(); });
})();
