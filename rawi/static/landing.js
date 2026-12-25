// The page shows the first call without this script. The script replays what each model wrote while the call was going on.
const $ = s => document.querySelector(s), key = w => w.toLowerCase().replace(/[^\p{L}\p{N}']/gu, '');
const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const SLOW = 2, still = matchMedia('(prefers-reduced-motion: reduce)').matches;
// Mark listed names that are right, and words that nobody said.
function mark(text, said, names) {
  const right = new Set(said.split(' ').map(key));
  return text.split(' ').flatMap((w, i) => [i ? ' ' : '', !right.has(key(w)) ? el('mark', { className: 'bad', title: 'Nobody said this' }, w) : names.has(key(w)) ? el('mark', { title: 'A listed name, written correctly' }, w) : w]);
}
const calls = await (await fetch('examples.json')).json(), lines = [...document.querySelectorAll('[data-model]')];
let c, names, frame;
function finish() {
  cancelAnimationFrame(frame); $('#ahead').hidden = true;
  for (const l of lines) { l.parentNode.classList.remove('now'); l.replaceChildren(...mark(c.out[l.dataset.model], c.said, names)); }
}
function play() {
  cancelAnimationFrame(frame); if (still) return finish();
  const begin = performance.now(), ahead = $('#ahead'); ahead.hidden = false;
  for (const l of lines) l.parentNode.classList.add('now');
  (function step(now) {
    const t = Math.max(0, now - begin) / 1000 / SLOW; if (t >= c.seconds) return finish();
    ahead.style.transform = `scaleX(${1 - t / c.seconds})`;
    for (const l of lines) { const text = c.live[l.dataset.model].findLast(x => x[0] <= t)?.[1] ?? ''; if (l.textContent !== text) l.textContent = text; }
    frame = requestAnimationFrame(step);
  })(begin);
}
function show(at) {
  c = calls[at]; names = new Set(c.list.map(key));
  $('#spec').src = `shots/call${at + 1}.jpg`; $('.said dd').replaceChildren(...mark(c.said, c.said, names));
  $('#list').textContent = c.list.join(', '); $('#meta').textContent = `${c.seconds} seconds, ${c.sound} sound`;
  [...$('#calls').children].forEach((b, i) => b.setAttribute('aria-pressed', String(i === at))); play();
}
$('#calls').append(...calls.map((_, i) => el('button', { type: 'button', onclick: () => show(i) }, `Call ${i + 1}`)));
$('#again').hidden = still; $('#again').onclick = play; show(0);
for (const b of document.querySelectorAll('[data-show]')) b.addEventListener('click', () => { for (const o of document.querySelectorAll('[data-show]')) { o.setAttribute('aria-pressed', String(o === b)); document.getElementById(o.dataset.show).hidden = o !== b; } });
