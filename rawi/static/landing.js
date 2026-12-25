// The page shows the first call without this script. The script adds the waveform and the choices.
const $ = s => document.querySelector(s), calls = await (await fetch('examples.json')).json();
const words = t => t.toLowerCase().replace(/[^\p{L}\p{N}' ]/gu, '').split(/\s+/);
let at = 0;
function draw() {
  const c = calls[at], who = document.querySelector('[name=m]:checked').value, text = c.out[who], said = words(c.said), names = c.list.map(n => n.toLowerCase());
  const wrongName = text.split(' ').find(w => names.includes(words(w)[0]) && !said.includes(words(w)[0]));
  const right = words(text).join(' ') === said.join(' ');
  $('#line').replaceChildren(...text.split(' ').flatMap(w => {
    const k = words(w)[0], m = document.createElement(said.includes(k) && !names.includes(k) ? 'span' : 'mark');
    if (m.tagName === 'MARK') m.className = said.includes(k) ? 'good' : 'bad';
    m.textContent = w; return [m, ' '];
  }));
  const missed = c.list.filter(n => said.includes(n.toLowerCase()) && !words(text).includes(n.toLowerCase())).join(' and ');
  $('#verdict').textContent = right ? 'Every word is right.' : wrongName ? `The caller said ${missed}. ${wrongName} was only on the list.` : `Wrong. The caller said: ${c.said}.`;
  $('#list').textContent = c.list.join(', ');
  const step = 1200 / c.peaks.length;
  $('#wave').innerHTML = `<path d="${c.peaks.map((p, i) => { const y = Math.max(2, p * 78); return `M${(i + .5) * step} ${90 - y}V${90 + y}`; }).join('')}" stroke="currentColor" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`;
}
$('#models').addEventListener('change', draw);
$('#next').addEventListener('click', () => { at = (at + 1) % calls.length; document.querySelector('[value=open]').checked = true; draw(); });
draw();
