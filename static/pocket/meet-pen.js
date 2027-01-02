'use strict';
/* The AI pen of a meeting. It lays a draft above the minutes; the person keeps it, keeps a part, asks for a better one, or throws it away.
   Every draft stays at hand until then: the arrows go back to the one before. */
const PEN = (() => {
  const NAME = { summary: 'Summary', english: 'Corrected words', notes: 'Notes worth having', actions: 'Decisions, promises, questions', all: 'The whole minutes' }, KIND = { decision: ['Decision', 'check'], action: ['Who does what', 'hands'], question: ['Still open', 'ask'], point: ['Notes', 'list'] };
  const TOOLS = [['summary', 'spark', 'Summarize'], ['english', 'edit', 'Correct the English'], ['notes', 'plus', 'Suggest notes'], ['actions', 'hands', 'Find actions'], ['all', 'list', 'Write it all']], HOWS = [['shorter', 'Shorter'], ['longer', 'Longer'], ['simpler', 'Simpler'], ['formal', 'More formal']];
  let D = null, key = '', busy = 0, drawn = '';                       // D: {what, vers: [{id, state, …, off: numbers not wanted, text}], at, all}
  const cur = () => D && D.vers[D.at], save = () => keep(key, D && { ...D, vers: D.vers.filter((v) => v.state !== 'bad') }), br = (t) => esc(t).replace(/\n/g, '<br>');
  async function open(R) { D = null; drawn = ''; key = 'pen:' + R.id; const id = R.id, k = await kept(key); if (k && k.vers && k.vers.length && R.id === id && !D) { D = k; D.at = Math.min(D.at, D.vers.length - 1); draw(R); for (const v of D.vers) if (v.state === 'wait') follow(R, v); } }

  // ---------------------------------------------------------------- ask, and wait for it
  async function ask(R, what, how) {
    if (busy) return; const base = D && D.what === what && cur() && cur().state === 'done' ? cur().id : ''; busy = 1;
    try { const { id } = await EHS.P(`meet/m/${R.id}/pen`, { what, how: how || '', base }), v = { id, state: 'wait', how: how || '', off: [] }; if (!D || D.what !== what) D = { what, vers: [], at: 0 }; D.vers = [...D.vers.filter((x) => x.state !== 'bad'), v].slice(-8); D.at = D.vers.length - 1; D.all = false; save(); draw(R); const b = $('.min'); if (b) b.scrollTo({ top: 0, behavior: 'smooth' }); follow(R, v); } catch (e) { toast(e.message); } finally { busy = 0; }
  }
  async function follow(R, v) {
    const id = R.id; for (let i = 0; i < 700 && R.id === id && D && D.vers.includes(v); i++) { await wait(i < 15 ? 700 : 2200); let r; try { r = await EHS.P(`meet/m/${id}/pen/${v.id}`); } catch (e) { if (e.off) continue; r = { state: 'bad', error: e.message }; } if (R.id !== id) return; const was = JSON.stringify(v.step); Object.assign(v, r); if (v.state === 'done') EHS.noai = v.by === 'ai' ? '' : v.why || EHS.noai; if (v.state !== 'wait') { save(); return draw(R); } if (JSON.stringify(v.step) !== was) draw(R); }
  }

  // ---------------------------------------------------------------- what changed, word by word
  function diff(a, b) {
    const x = a.split(/\s+/), y = b.split(/\s+/); if (x.length * y.length > 90000) return `<del>${esc(a)}</del> <ins>${esc(b)}</ins>`; const L = Array.from({ length: x.length + 1 }, () => new Uint16Array(y.length + 1)); for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    const out = [], add = (t, w) => { const l = out[out.length - 1]; if (l && l[0] === t) l[1].push(w); else out.push([t, [w]]); }; let i = 0, j = 0; while (i < x.length || j < y.length) if (i < x.length && j < y.length && x[i] === y[j]) { add('', x[i]); i++; j++; } else if (i < x.length && (j >= y.length || L[i + 1][j] >= L[i][j + 1])) add('del', x[i++]); else add('ins', y[j++]);
    return out.map(([t, w]) => (t ? `<${t}>${esc(w.join(' '))}</${t}>` : esc(w.join(' ')))).join(' ');
  }

  // ---------------------------------------------------------------- what stands there
  const WHY = { off: 'The AI of this box is switched off, so simple rules do what they can: they tidy the words and find what is said clearly.', key: 'The AI of this box is switched on, but its model or key is missing, so simple rules do what they can.', docs: 'The AI of this box works, but it may not read meetings yet, because it is outside of the box. So simple rules do what they can.', budget: 'The AI has used up its words for today, so simple rules help until tomorrow.' };
  const noai = () => (EHS.noai ? `<p class="why">${WHY[EHS.noai]} ${!EHS.ears.admin ? 'An admin of the box can change that here.' : EHS.noai === 'docs' ? '' : '<button data-p="settings">Open AI settings</button>'}</p>${EHS.ears.admin && EHS.noai === 'docs' ? `<div class="let"><button class="b go" data-p="let">${ic('spark')}Let the AI read meetings</button></div>` : ''}` : '');
  const tick = (v, i) => `<button class="tick" data-off="${i}" role="checkbox" aria-checked="${!v.off.includes(i)}" aria-label="Keep this one">${ic('check')}</button>`;
  function rows(R, v) {
    const l = v.items || [], out = []; for (const k of ['decision', 'action', 'question', 'point']) { const g = l.map((x, i) => [x, i]).filter(([x]) => x.kind === k); if (!g.length) continue; out.push(`<h4 class="k ${k}">${ic(KIND[k][1])}${KIND[k][0]}</h4>`); let t = ''; for (const [x, i] of g) { if (k === 'point' && x.topic && x.topic !== t) out.push(`<p class="tp">${esc(t = x.topic)}</p>`); const at = R.at(x.src); out.push(`<div class="row_ ${v.off.includes(i) ? 'no' : ''}">${tick(v, i)}<p>${br(x.text)}${x.who || x.due ? `<small>${esc([x.who, x.due && day(x.due + 'T12:00')].filter(Boolean).join(', '))}</small>` : ''}${x.gap ? '<small>Nobody settled this</small>' : ''}</p>${at ? `<button class="src" data-src="${i}">${at}</button>` : ''}</div>`); } } return out.join('');
  }
  function fixes(v) { const l = v.fixes || [], most = D.all ? l.length : 8, g = (x) => (x.key[0] === 'l' ? 'What was said' : 'The minutes'); let t = ''; return l.slice(0, most).map((x, i) => `${g(x) !== t ? `<h4>${t = g(x)}</h4>` : ''}<div class="row_ ${v.off.includes(i) ? 'no' : ''}">${tick(v, i)}<p>${diff(x.old, x.new)}</p></div>`).join('') + (l.length > most ? `<button class="plain" data-p="more">Show all ${l.length}</button>` : ''); }
  const count = (v) => (v.fixes || v.items || []).length - v.off.length;
  function card(R) {
    const v = cur(), n = D.vers.length, w = D.what, L = v.fixes || v.items; let body = '', acts = '';
    if (v.state === 'wait') body = `<p class="seek"><i></i>${v.step && v.step[1] > 1 ? `It reads part ${v.step[0] + 1} of ${v.step[1]}` : v.how ? 'It writes a better one' : 'It reads what was said'}</p><div class="ghost"><i></i><i></i><i></i></div>`; else if (v.state === 'bad') { body = `<p class="bad">${esc(v.error)}</p>`; acts = '<button class="b go" data-p="again">Try again</button>'; }
    else {
      const some = (L && L.length) || v.text; body = `${v.title && /^Meeting, /.test(R.m.title) ? `<p class="tt">${esc(v.title)}</p>` : ''}${v.text !== undefined ? `<textarea data-text rows="1" aria-label="Summary">${esc(v.mine ?? v.text)}</textarea>` : ''}${v.items ? rows(R, v) : ''}${v.fixes ? fixes(v) : ''}${v.next ? `<p class="tp">Next time</p><p>${br(v.next)}</p>` : ''}${some ? '' : `<p>${w === 'english' ? 'There is nothing to correct.' : 'It found nothing more. What matters stands in the minutes already.'}</p>`}${w === 'all' && some ? '<p class="by">This takes the place of what was written by itself. What people wrote by hand stays.</p>' : ''}${v.by === 'rules' ? '<p class="by">Made by simple rules, not by an AI.</p>' : ''}`;
      acts = `${some ? `<button class="b go" data-p="keep">${ic('check')}${w === 'all' ? 'Use these minutes' : L ? `Keep ${count(v) === L.length ? (L.length === 1 ? 'it' : `all ${L.length}`) : count(v)}` : 'Keep it'}</button>` : ''}${v.by === 'ai' && (some || w !== 'english') ? `<button class="b" data-p="better">${ic('spark')}Make it better</button>` : ''}`;
    }
    return `<section class="draft ${v.state}" aria-live="polite"><header><h3>${ic('spark')}${NAME[w]}</h3>${n > 1 ? `<span class="vers"><button data-p="prev" ${D.at ? '' : 'disabled'} aria-label="The one before">${ic('back')}</button>${D.at + 1} of ${n}<button data-p="next" ${D.at < n - 1 ? '' : 'disabled'} aria-label="The next one">${ic('back')}</button></span>` : ''}<button class="round" data-p="away" aria-label="Throw away">${ic('close')}</button></header><div class="in">${body}</div>${acts ? `<div class="pa">${acts}</div>` : ''}${v.state === 'done' && v.by === 'ai' ? `<div class="hows">${w === 'summary' || w === 'all' ? HOWS.map(([k, t]) => `<button data-how="${k}">${t}</button>`).join('') : ''}<form><input name="h" maxlength="500" autocomplete="off" placeholder="Or say what should be different" aria-label="Say what should be different"><button class="round" aria-label="Write it again">${ic('up')}</button></form></div>` : ''}</section>`;
  }
  function draw(R) {
    const b = R.box(); if (!b || !R.m) return; const m = R.m, show = R.edit() && m.state !== 'plan' && !m.pen; if (!show) { b.innerHTML = drawn = ''; return; }
    const html = `<div class="tools">${TOOLS.map(([k, i, t]) => `<button data-tool="${k}" class="${D && D.what === k ? 'on' : ''}">${ic(i)}${t}</button>`).join('')}${m.undo ? `<button data-p="undo" class="un">${ic('turn')}Take back</button>` : ''}</div>${D ? card(R) : ''}${D || m.by === 'rules' || !m.summary ? noai() : ''}`;
    if (html === drawn && b.firstChild) return; const h = $('[name=h]', b), was = h && h.value, at = document.activeElement, inH = h && at === h, t = $('[data-text]', b), sel = t && at === t ? [t.selectionStart, t.selectionEnd] : null; b.innerHTML = html; drawn = html;
    const h2 = $('[name=h]', b); if (h2) { h2.value = was || ''; if (inH) h2.focus(); h2.form.onsubmit = (e) => { e.preventDefault(); const q = h2.value.trim(); if (q) { h2.value = ''; ask(R, D.what, q); } }; } const t2 = $('[data-text]', b); if (t2) { const fit = () => { t2.style.height = 'auto'; t2.style.height = t2.scrollHeight + 2 + 'px'; }; fit(); t2.oninput = () => { cur().mine = t2.value; fit(); save(); }; if (sel) { t2.focus(); t2.setSelectionRange(...sel); } }
  }

  // ---------------------------------------------------------------- what is pressed
  const ACT = {
    prev: (R) => { D.at--; save(); draw(R); }, next: (R) => { D.at++; save(); draw(R); }, more: (R) => { D.all = true; draw(R); }, better: (R) => ask(R, D.what, 'better'), again: (R) => ask(R, D.what, ''), away: (R) => { D = null; keep(key); draw(R); }, settings: (R) => R.go('/ai/settings/'),
    let: async (R) => { if (!await allow()) return; const v = cur(); if (v && v.state === 'done' && v.by === 'rules') return ask(R, D.what, ''); draw(R); },
    keep: async (R) => { const v = cur(), l = v.fixes || v.items, r = await EHS.P(`meet/m/${R.id}/pen/${v.id}`, { rev: R.rev(), ...(l ? { pick: l.map((_, i) => i).filter((i) => !v.off.includes(i)) } : {}), ...(v.text !== undefined ? { text: v.mine ?? v.text } : {}) }); const w = D.what; D = null; keep(key); R.take(r); draw(R); toast(w === 'english' ? `${plural(r.n, 'text')} corrected` : 'It stands in the minutes', 'Take back', () => ACT.undo(R)); },
    undo: async (R) => { R.take(await EHS.P(`meet/m/${R.id}/do`, { do: 'undo', rev: R.rev() })); toast('As it was before'); },
  };
  const click = tried(async (e, R) => { const t = (s) => e.target.closest(s); let b; if ((b = t('[data-tool]'))) return D && D.what === b.dataset.tool && cur().state === 'wait' ? undefined : ask(R, b.dataset.tool, D && D.what === b.dataset.tool && cur().state === 'done' && cur().by === 'ai' ? 'better' : ''); if ((b = t('[data-how]'))) return ask(R, D.what, b.dataset.how); if ((b = t('[data-off]'))) { const v = cur(), i = +b.dataset.off; v.off = v.off.includes(i) ? v.off.filter((x) => x !== i) : [...v.off, i]; save(); return draw(R); } if ((b = t('[data-src]'))) return R.source(cur().items[+b.dataset.src]); if ((b = t('[data-p]'))) return ACT[b.dataset.p](R); });
  /** In the sheet of one line: a better wording, into the box where it can still be changed */
  function line(R, el) { const b = $('[data-better]', el); let n = 0, base = ''; if (b) b.onclick = tried(async () => { const f = b.closest('form'), s = $('span', b); if (b.disabled) return; b.disabled = true; s.textContent = 'It writes'; try { const { id } = await EHS.P(`meet/m/${R.id}/pen`, { what: 'one', text: f.t.value, how: n ? 'better' : '', base }); let r; for (let i = 0; i < 120; i++) { await wait(600); r = await EHS.P(`meet/m/${R.id}/pen/${id}`); if (r.state !== 'wait') break; } if (r.state !== 'done') throw new Error(r.error || 'No answer came.'); f.t.value = r.text; base = id; n++; } finally { b.disabled = false; s.textContent = n ? 'Another one' : 'Improve this line'; } }); }
  /** An admin lets the outside AI read meetings, and only meetings. What that means is said first */
  async function allow() {
    const who = (EHS.ears.reader || {}).who || 'the AI of your box', ok = await EHS.say(`<h2>Let the AI read meetings?</h2><p>What is said and written in every meeting on this box goes to <b>${esc(who)}</b>, over the internet, each time the AI writes. The sound never goes there, and your files stay closed to it.</p>`, [['Let it read', 1, 'go'], ['Not now', 0, '']]); if (!ok) return false;
    const r = await EHS.P('meet/ears', { do: 'ai', on: true }); EHS.ears = r.ears; EHS.noai = r.noai; EHS.ai = r.ai; if (r.noai) throw new Error('It is allowed, but the AI cannot write yet. Look in AI settings.'); toast('The AI writes the minutes now'); return true;
  }
  return { open, draw, click, line, diff, allow };
})();
if (typeof module !== 'undefined') module.exports = { PEN };
