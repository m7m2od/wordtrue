// The page shows the first call without this script. The script lines the words up and adds the other calls.
const $ = s => document.querySelector(s), key = w => w.toLowerCase().replace(/[^\p{L}\p{N}']/gu, '');
const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const ROWS = [['open', 'Open model'], ['standard', 'Standard training'], ['contextual', "Rawi's training"]];
// Put each written word under the word that was said (smallest number of changes). Extra words join the word before them.
function lineUp(said, wrote) {
  const n = said.length, m = wrote.length, cost = (i, j) => key(said[i]) === key(wrote[j]) ? 0 : 1, d = Array.from({ length: n + 1 }, (_, i) => Array.from({ length: m + 1 }, (_, j) => i && j ? 0 : i + j));
  for (let i = 1; i <= n; i++) for (let j = 1; j <= m; j++) d[i][j] = Math.min(d[i - 1][j - 1] + cost(i - 1, j - 1), d[i - 1][j] + 1, d[i][j - 1] + 1);
  const out = said.map(() => []); let i = n, j = m;
  while (i || j) { if (i && j && d[i][j] === d[i - 1][j - 1] + cost(i - 1, j - 1)) out[--i].unshift(wrote[--j]); else if (i && d[i][j] === d[i - 1][j] + 1) i--; else out[Math.max(0, i - 1)].push(wrote[--j]); }
  return out.map(x => x.join(' '));
}
const calls = await (await fetch('examples.json')).json();
function show(at) {
  const c = calls[at], said = c.said.split(' '), names = new Set(c.list.map(key));
  const row = (title, cells) => el('tr', {}, Object.assign(el('th', {}, title), { scope: 'row' }), ...cells.map((w, i) => { const right = key(w) === key(said[i]); return el('td', {}, right && !names.has(key(w)) ? w : el('mark', { className: right ? 'good' : w ? 'bad' : 'gone', title: right ? 'A listed name, written correctly' : w ? 'Wrong word' : 'This word is missing' }, w || 'missing')); }));
  $('#align tbody').replaceChildren(row('The caller said', said), ...ROWS.map(([k, t]) => row(t, lineUp(said, c.out[k].split(' ')))));
  $('#list').textContent = c.list.join(', '); $('#meta').textContent = `${c.seconds} seconds, ${c.sound} sound`;
  const step = 1200 / c.peaks.length, path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  for (const [k, v] of Object.entries({ d: c.peaks.map((p, i) => { const y = Math.max(1.5, p * 58), x = (i + .5) * step; return `M${x} ${60 - y}V${60 + y}`; }).join(''), stroke: 'currentColor', 'stroke-linecap': 'round', 'vector-effect': 'non-scaling-stroke' })) path.setAttribute(k, v);
  $('#wave').replaceChildren(path); [...$('#calls').children].forEach((b, i) => b.setAttribute('aria-pressed', String(i === at)));
}
$('#calls').append(...calls.map((_, i) => el('button', { type: 'button', onclick: () => show(i) }, `Call ${i + 1}`))); show(0);
for (const b of document.querySelectorAll('[data-show]')) b.addEventListener('click', () => { for (const o of document.querySelectorAll('[data-show]')) { o.setAttribute('aria-pressed', String(o === b)); document.getElementById(o.dataset.show).hidden = o !== b; } });
