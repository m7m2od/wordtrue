const $ = s => document.querySelector(s), main = $('#main');
// Every piece of text goes in as text, never as HTML, so transcripts cannot inject markup.
function h(tag, props = {}, ...kids) {
  const [name, ...cls] = tag.split('.'), e = document.createElement(name || 'div');
  if (cls.length) e.className = cls.join(' ');
  for (const [k, v] of Object.entries(props)) k.startsWith('on') ? e.addEventListener(k.slice(2), v) : k === 'style' ? e.style.cssText = v : v === true ? e.setAttribute(k, '') : v !== false && v != null && e.setAttribute(k, v);
  e.append(...kids.flat(9).filter(k => k != null && k !== false)); return e;
}
function s(tag, props = {}, ...kids) { const e = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const k in props) e.setAttribute(k, props[k]); e.append(...kids.flat(9)); return e; }
async function api(path, body, method) {
  const form = body instanceof FormData;
  const r = await fetch('/api' + path, { method: method || (body ? 'POST' : 'GET'), body: form ? body : body && JSON.stringify(body), headers: body && !form ? { 'Content-Type': 'application/json' } : {} });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== '/login') throw Object.assign(Error(data.detail), { signIn: true });
  if (!r.ok) throw Error(Array.isArray(data.detail) ? data.detail.map(d => `${d.loc.at(-1)}: ${d.msg}`).join('. ') : data.detail || `The server answered with status ${r.status}.`);
  return data;
}
let toastTimer; const toast = t => { $('#toast').textContent = t; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('#toast').textContent = '', 6000); };
const act = fn => async e => { e?.preventDefault?.(); const b = e?.submitter || e?.currentTarget; if (b?.tagName === 'BUTTON') b.disabled = true; try { await fn(e); } catch (x) { toast(x.message); } finally { if (b?.tagName === 'BUTTON') b.disabled = false; } };
const tip = (el, text) => { el.addEventListener('pointermove', e => { const t = $('#tip'); t.hidden = false; t.textContent = typeof text === 'function' ? text(e) : text; t.style.left = Math.min(e.clientX + 14, innerWidth - 310) + 'px'; t.style.top = e.clientY + 14 + 'px'; }); el.addEventListener('pointerleave', () => $('#tip').hidden = true); return el; };
const pct = v => v == null ? 'n/a' : (v * 100).toFixed(1) + '%', mins = x => x < 90 ? Math.round(x) + ' s' : (x / 60).toFixed(1) + ' min';
const when = t => new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const STATUS = { queued: 'Waiting', running: 'Running', done: 'Done', failed: 'Failed', cancelled: 'Cancelled' };
const pill = j => h('span.pill' + ({ done: '.good', failed: '.bad' }[j.status] || ''), {}, STATUS[j.status]);
const PAGES = { overview: 'Overview', data: 'Data', benchmarks: 'Benchmarks', training: 'Training', deployments: 'Deployments', method: 'How it works' };
let O, timer, stopLive = () => {};
// A model's colour is its place in the benchmark on screen. A benchmark takes at most 8 models, so no colour repeats.
let order = []; const color = id => `var(--s${1 + order.indexOf(id)})`, modelName = id => O.models.find(m => m.id === id)?.name || id;
const setup = O => !O.model_ready && h('div.panel', {}, h('h3', {}, 'The speech model is not here yet'), h('p', {}, 'Data import and review work now. Drafts, benchmarks, training and deployments start to work when the download ends. See step 1 in the README.'));

function progress(j) {
  const p = j.progress, share = p.total ? p.step / p.total : 0, left = p.step && j.started ? (Date.now() / 1000 - j.started) * (1 / share - 1) : null;
  return h('div.row', {}, pill(j), j.status === 'running' && [h('div.bar', { role: 'progressbar', 'aria-valuenow': Math.round(share * 100), 'aria-label': j.name }, h('i', { style: `width:${share * 100}%` })), h('span.small.soft', {}, p.total ? `${p.step} of ${p.total}${left ? `, about ${mins(left)} left` : ''}` : 'Starting')],
    ['queued', 'running'].includes(j.status) && h('button.quiet', { onclick: act(async () => { await api(`/jobs/${j.id}/cancel`, {}); route(); }) }, 'Cancel'), j.error && h('span', { style: 'color:var(--bad)' }, j.error));
}
let playing; function wave(id, peaks) {
  const b = h('button.wave', { 'aria-label': 'Play this clip', onclick: () => { if (playing) { playing.a.pause(); playing.b.classList.remove('on'); if (playing.b === b) return playing = null; } const a = new Audio(`/api/clips/${id}/audio`); playing = { a, b }; b.classList.add('on'); a.onended = () => { b.classList.remove('on'); playing = null; }; a.play().catch(() => toast('This clip could not be played.')); } });
  b.append(s('svg', { viewBox: `0 0 ${peaks.length * 3} 48`, preserveAspectRatio: 'none', 'aria-hidden': 'true' }, s('path', { d: peaks.map((p, i) => `M${i * 3 + 1.5} ${24 - Math.max(1, p * 22)}V${24 + Math.max(1, p * 22)}`).join(''), stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round' }))); return b;
}
const norm = t => t.toLowerCase().replace(/[^\p{L}\p{N}' ]/gu, ' ').split(/\s+/).filter(Boolean).join(' ');
const terms = (list, said) => h('div.terms', {}, list.map(t => { const right = ` ${norm(said || '')} `.includes(` ${norm(t)} `); return h('span' + (right ? '.right' : ''), { title: right ? 'Said in this clip' : 'Not said in this clip' }, t); }));
const diff = m => h('div.said', {}, m.diff.map(([k, r, w, term]) => [h(`mark.${k}${term && k === 'ok' ? '.term' : ''}`, { title: { ok: '', sub: `Should be: ${r}`, ins: 'Written but not said', del: 'Said but not written' }[k] }, w ?? r), ' ']));
const field = (label, input) => h('label', {}, label, input);
const pick = (name, items, chosen) => h('select', { name }, items.map(([v, t]) => h('option', { value: v, selected: v === chosen }, t)));
const values = form => Object.fromEntries(new FormData(form));

async function overview() {
  const n = O.datasets.reduce((a, d) => a + d.clips, 0), open = O.datasets.reduce((a, d) => a + d.clips - d.reviewed, 0), bench = O.jobs.filter(j => j.kind === 'benchmark' && j.status === 'done'), own = O.models.filter(m => m.kind === 'adapter'), up = O.deployments.filter(d => d.active);
  const step = (page, title, big, text) => h('a', { href: '#' + page }, h('b', {}, title), h('strong', {}, big), h('span', {}, text));
  return [h('h1', {}, 'Teach an open speech model the words your business uses'), h('p.soft', {}, 'Collect calls, measure what goes wrong, train on it, then put your own model behind an API. Each round starts from better data.'), setup(O),
    h('div.loop', {}, step('data', 'Data', n, `clips, ${open} to review`), step('benchmarks', 'Benchmarks', bench.length, 'comparisons on your audio'), step('training', 'Training', own.length, 'models you own'), step('deployments', 'Deployments', up.length, 'live now')),
    !O.datasets.length && h('div.panel', {}, h('h2', { style: 'margin-top:0' }, 'Start with demo calls'), h('p', {}, 'Rawi records 360 short pharmacy calls with the voices on this Mac. The medicine names are invented, so the open model has never seen them.'), h('div.row', {}, h('button', { onclick: act(async () => { await api('/demo', {}); route(); }) }, 'Record demo calls'), h('a.button.quiet', { href: '#data' }, 'Use my own audio'))),
    bench[0] && [h('h2', {}, `Latest benchmark: ${bench[0].name}`), h('div.panel', {}, bars(bench[0].result, 1), h('a', { href: '#benchmarks/' + bench[0].id }, 'Open the full comparison'))],
    h('h2', {}, 'Activity'), h('div.panel', {}, O.jobs.length ? O.jobs.slice(0, 8).map(j => h('div.row', { style: 'padding:7px 0' }, h('b', { style: 'min-width:240px' }, j.name), progress(j))) : 'No jobs yet.')];
}

async function data(id, status = '', condition = '', offset = 0) {
  const ds = O.datasets.find(d => d.id === id) || O.datasets[0];
  const create = h('details', { open: !ds }, h('summary', {}, 'New dataset'), h('form.cols', { style: 'margin-top:12px', onsubmit: act(async e => { const v = values(e.target); const r = await api('/datasets', { name: v.name, language: v.language, catalogue: v.terms.split('\n') }); location.hash = 'data/' + r.id; }) },
    field('Name', h('input', { name: 'name', required: true, maxlength: 80 })), field('Language', pick('language', ['English', 'Arabic', 'French', 'German', 'Spanish', 'Italian', 'Portuguese'].map(x => [x, x]))), field('Terms that matter, one per line', h('textarea', { name: 'terms', rows: 4 })), h('div', {}, h('button', {}, 'Create dataset'))));
  if (!ds) return [h('h1', {}, 'Data'), h('p.soft', {}, 'A dataset holds audio clips, their correct transcripts and the terms that matter.'), h('div.panel', {}, create)];
  const r = await api(`/datasets/${ds.id}/clips?` + new URLSearchParams({ status, condition, offset, limit: 25 }));
  const go = (st, co, off = 0) => location.hash = `data/${ds.id}/${st || '-'}/${co || '-'}/${off}`;
  const jobRunning = O.jobs.find(j => j.kind === 'label' && ['queued', 'running'].includes(j.status));
  return [h('div.row.between', {}, h('h1', {}, ds.name), O.datasets.length > 1 && h('select', { 'aria-label': 'Dataset', style: 'width:auto', onchange: e => location.hash = 'data/' + e.target.value }, O.datasets.map(d => h('option', { value: d.id, selected: d.id === ds.id }, d.name)))),
    h('p.soft', {}, `${ds.clips} clips, ${mins(ds.seconds)} of audio. ${ds.reviewed} have a checked transcript. ${ds.test} are kept for testing and never used in training.`),
    h('div.panel', {}, h('div.cols', {},
      h('form', { onsubmit: act(async e => { const x = await api(`/datasets/${ds.id}/clips`, new FormData(e.target)); toast(`Imported ${x.imported} clips, ${x.with_transcript} with a transcript.`); route(); }) }, h('h3', {}, 'Import audio'), h('p.small.soft', {}, 'WAV, FLAC, OGG or MP3, up to 60 seconds each. Add a CSV with the columns file and transcript if you have one.'), h('input', { type: 'file', name: 'files', multiple: true, required: true, accept: 'audio/*,.csv', 'aria-label': 'Audio files' }), h('div.row', { style: 'margin-top:8px' }, pick('split', [['train', 'Use for training'], ['test', 'Keep for testing']]), h('button', {}, 'Import'))),
      h('form', { onsubmit: act(async e => { await api(`/datasets/${ds.id}/catalogue`, { catalogue: values(e.target).terms.split('\n') }, 'PUT'); toast('Term list saved.'); await refresh(); }) }, h('h3', {}, `Term list (${ds.catalogue.length})`), h('textarea', { name: 'terms', rows: 4, 'aria-label': 'Terms, one per line' }, ds.catalogue.join('\n')), h('button.quiet', { style: 'margin-top:8px' }, 'Save terms'))), h('hr', { style: 'border:0;border-top:1px solid var(--line);margin:18px 0' }), h('div.row.between', { style: 'align-items:start' }, create, h('button.quiet', { onclick: remove('/datasets/' + ds.id, `Delete ${ds.name}, its ${ds.clips} clips and their benchmark texts?`) }, 'Delete dataset'))),
    h('div.row.between', {}, h('h2', {}, status === 'review' ? 'To review, least certain first' : 'Clips'), h('div.row', {}, h('select', { 'aria-label': 'Review status', onchange: e => go(e.target.value, condition) }, [['', 'All clips'], ['review', 'To review'], ['done', 'Reviewed']].map(([v, t]) => h('option', { value: v, selected: v === status }, t))), h('select', { 'aria-label': 'Sound', onchange: e => go(status, e.target.value) }, [['', 'Any sound'], ['clean', 'Clean'], ['noisy', 'Noisy'], ['phone', 'Phone line'], ['unknown', 'Not set']].map(([v, t]) => h('option', { value: v, selected: v === condition }, t))), h('button', { disabled: !O.model_ready || !!jobRunning || ds.reviewed === ds.clips, onclick: act(async () => { await api('/label', { dataset_id: ds.id }); route(); }) }, 'Draft transcripts'))),
    jobRunning && h('div.panel', {}, progress(jobRunning)),
    h('div.panel', {}, r.clips.length ? r.clips.map(clipRow) : h('p', {}, 'No clips match. Change the filters or import audio.')),
    r.total > 25 && h('div.row', {}, h('button.quiet', { disabled: offset < 1, onclick: () => go(status, condition, offset - 25) }, 'Previous'), h('span', {}, `${offset + 1} to ${Math.min(offset + 25, r.total)} of ${r.total}`), h('button.quiet', { disabled: offset + 25 >= r.total, onclick: () => go(status, condition, offset + 25) }, 'Next'))];
}
function clipRow(c) {
  const text = h('textarea', { rows: 2, 'aria-label': 'Correct transcript' }, c.transcript ?? c.draft ?? '');
  const state = h('span.pill' + (c.reviewed ? '.good' : ''), {}, c.reviewed ? 'Reviewed' : c.confidence == null ? 'No draft yet' : `Draft, ${Math.round(c.confidence * 100)}% sure`);
  return h('div.clip', {}, h('div', {}, wave(c.id, c.peaks), h('div.small.soft', {}, `${c.seconds.toFixed(1)} s, ${c.condition === 'unknown' ? c.source : c.condition}, ${c.split === 'test' ? 'test' : 'training'}`)),
    h('div', {}, text, h('div.row', { style: 'margin-top:8px' }, state, h('button.quiet', { onclick: act(async () => { await api('/clips/' + c.id, { transcript: text.value }, 'PUT'); state.textContent = 'Reviewed'; state.classList.add('good'); }) }, c.reviewed ? 'Save change' : 'Confirm transcript'), h('button.quiet', { onclick: act(async () => { if (!confirm('Delete this clip and its audio? This cannot be undone.')) return; await api('/clips/' + c.id, null, 'DELETE'); route(); }) }, 'Delete')), c.context.length > 0 && terms(c.context, c.transcript)));
}

const METRICS = [['wer', 'Words wrong', 'WER: wrong, missing and extra words, divided by the words said. Lower is better.'], ['b_wer', 'Listed terms wrong', 'B-WER: errors on listed terms that were really said. Lower is better.'], ['invented_rate', 'Clips with an invented term', 'A listed term was written but nobody said it. Lower is better.'], ['intact', 'Clips with every key word right', 'All content words match. Small words such as "the" are ignored. Higher is better.']];
function bars(result, mode) {
  order = [...new Set(result.runs.map(r => r.model_id))];
  const runs = result.runs.filter(r => r.with_context === mode);
  return h('div.cols.two', {}, METRICS.filter(([k]) => runs.some(r => r[k] != null)).map(([k, title, help]) => { const top = k === 'intact' ? 1 : Math.max(.01, ...runs.map(r => r[k] || 0)); return h('div', {}, h('h3', { title: help }, title), h('div.small.soft', {}, help), runs.map(r => tip(h('div.metric', {}, h('span', {}, h('i.dot', { style: `background:${color(r.model_id)}` }), r.model), h('div.track', {}, h('i', { style: `width:${(r[k] || 0) / top * 100}%;background:${color(r.model_id)}` })), h('span.num', {}, pct(r[k]))), `${r.model}: ${title.toLowerCase()} ${pct(r[k])}, ${r.clips} clips`))); }));
}
async function benchmarks(id, modeText) {
  const all = O.jobs.filter(j => j.kind === 'benchmark'), j = all.find(x => x.id === id) || all[0], mode = modeText === '0' ? 0 : 1;
  const form = h('details', { open: !all.length }, h('summary', {}, 'New benchmark'), h('form.cols', { style: 'margin-top:12px', onsubmit: act(async e => { const f = new FormData(e.target); const r = await api('/benchmarks', { name: f.get('name'), dataset_id: f.get('dataset'), model_ids: f.getAll('model') }); location.hash = 'benchmarks/' + r.job_id; route(); }) },
    field('Name', h('input', { name: 'name', required: true, maxlength: 80, value: `Comparison ${all.length + 1}` })), field('Test clips from', pick('dataset', O.datasets.filter(d => d.test).map(d => [d.id, `${d.name} (${d.test})`]))), h('fieldset', { style: 'border:0;padding:0;margin:0' }, h('legend', { style: 'font-weight:550;font-size:14px' }, 'Models. The first one is the baseline.'), O.models.map(m => h('label.check', {}, h('input', { type: 'checkbox', name: 'model', value: m.id, checked: m.kind !== 'api' }), m.name))), h('div', {}, h('button', { disabled: !O.model_ready || !O.datasets.some(d => d.test) }, 'Run benchmark'))),
    h('details', { style: 'margin-top:12px' }, h('summary', {}, 'Compare with an outside service'), h('p.small.soft', {}, 'Works with any service that has an OpenAI-style transcription address. Your test audio is sent to that service when you run a benchmark. Rawi reads the key from an environment variable and does not store it.'), h('form.cols', { onsubmit: act(async e => { await api('/models', values(e.target)); route(); }) }, field('Name', h('input', { name: 'name', required: true })), field('Address', h('input', { name: 'url', type: 'url', required: true, placeholder: 'https://.../audio/transcriptions' })), field('Model', h('input', { name: 'model', required: true })), field('Environment variable with the key', h('input', { name: 'key_env', required: true, pattern: '[A-Z][A-Z0-9_]*' })), h('div', {}, h('button.quiet', {}, 'Add service')))));
  const out = [h('div.row.between', {}, h('h1', {}, 'Benchmarks'), all.length > 1 && h('select', { style: 'width:auto', 'aria-label': 'Benchmark', onchange: e => location.hash = 'benchmarks/' + e.target.value }, all.map(x => h('option', { value: x.id, selected: x === j }, x.name)))), h('p.soft', {}, 'Every model hears the same test clips, once with the term list and once without it.'), setup(O), h('div.panel', {}, form)];
  if (!j) return out;
  out.push(h('h2', {}, j.name)); if (j.status !== 'done') return [...out, h('div.panel', {}, progress(j))];
  const R = j.result, clips = await api(`/benchmarks/${j.id}/clips`), hasList = R.runs.some(r => r.with_context === 1), m = hasList ? mode : 0, name = k => METRICS.find(x => x[0] === k)[1];
  const facts = R.versus.filter(v => v.with_context === m);
  out.push(hasList && h('div.row', { role: 'group', 'aria-label': 'Term list' }, [[1, 'With term list'], [0, 'Without term list']].map(([v, t]) => h('button' + (v === m ? '' : '.quiet'), { 'aria-pressed': String(v === m), onclick: () => location.hash = `benchmarks/${j.id}/${v}` }, t))),
    h('div.panel', {}, bars(R, m)),
    facts.length > 0 && h('div.panel', {}, h('h3', {}, `Is the change from ${R.runs[0].model} real?`), h('p.small.soft', {}, 'The range comes from drawing the same clips again 2,000 times. If it does not include zero, luck is an unlikely explanation.'), h('div.scroll', {}, h('table', {}, h('tr', {}, ['Model', 'Measure', '95% range of the change', 'Verdict'].map(t => h('th', {}, t))), facts.map(v => { const better = v.metric === 'intact' ? v.low > 0 : v.high < 0; return h('tr', {}, h('td', {}, modelName(v.model_id)), h('td', {}, name(v.metric)), h('td', {}, `${(v.low * 100).toFixed(1)} to ${(v.high * 100).toFixed(1)} points`), h('td', {}, h('span.pill' + (v.significant ? better ? '.good' : '.bad' : ''), {}, v.significant ? better ? 'Better' : 'Worse' : 'No clear change'))); })))),
    h('div.panel.scroll', {}, h('h3', {}, 'All numbers'), h('table', {}, h('tr', {}, ['Model', 'WER', 'B-WER', 'U-WER', 'Invented', 'List dumps', 'Key words right', 'Speed'].map(t => h('th', {}, t))), R.runs.filter(r => r.with_context === m).map(r => h('tr', {}, h('td', {}, r.model), ['wer', 'b_wer', 'u_wer', 'invented_rate'].map(k => h('td', {}, pct(r[k]))), h('td', {}, r.dumps), h('td', {}, pct(r.intact)), h('td', {}, `${r.speed.toFixed(0)}× real time`))))),
    h('h2', {}, 'Clips, hardest first'), h('div.panel', {}, clips.slice(0, 40).map(c => h('div.clip', {}, h('div', {}, wave(c.clip_id, c.peaks), h('div.small.soft', {}, `${c.seconds.toFixed(1)} s, ${c.condition}`)), h('div', {}, h('div.out', {}, h('b.small', {}, 'Really said'), h('div.said', {}, c.transcript), c.outputs.filter(o => o.with_context === m).map(o => [h('span.small', {}, h('i.dot', { style: `background:${color(o.model_id)}` }), modelName(o.model_id)), diff(o.metrics)])), m === 1 && c.context.length > 0 && terms(c.context, c.transcript))))));
  return out;
}

function lossChart(p) {
  const L = p.losses, W = 760, H = 230, x = i => 44 + i / Math.max(1, (p.total || L.length) - 1) * (W - 60), top = Math.max(...L) * 1.05 || 1, y = v => H - 28 - v / top * (H - 44);
  const avg = L.map((_, i) => { const w = L.slice(Math.max(0, i - 7), i + 1); return w.reduce((a, b) => a + b) / w.length; }), line = a => a.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('');
  const cross = s('line', { y1: 10, y2: H - 28, stroke: 'var(--soft)', visibility: 'hidden' });
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'chart', role: 'img', 'aria-label': `Training error from ${avg[0].toFixed(2)} to ${avg.at(-1).toFixed(2)}` }, [0, .5, 1].map(t => [s('line', { class: 'grid', x1: 44, x2: W - 16, y1: y(top * t), y2: y(top * t) }), s('text', { x: 38, y: y(top * t) + 4, 'text-anchor': 'end' }, (top * t).toFixed(2))]), s('text', { x: 44, y: H - 6 }, 'Step 1'), s('text', { x: W - 16, y: H - 6, 'text-anchor': 'end' }, `Step ${p.total}`), s('path', { d: line(L), fill: 'none', stroke: 'var(--s1)', 'stroke-width': 1, opacity: .35 }), s('path', { d: line(avg), fill: 'none', stroke: 'var(--s1)', 'stroke-width': 2.5, 'stroke-linejoin': 'round' }), cross);
  return tip(svg, e => { const b = svg.getBoundingClientRect(), i = Math.max(0, Math.min(L.length - 1, Math.round(((e.clientX - b.left) / b.width * W - 44) / (W - 60) * Math.max(1, p.total - 1)))); cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible'); return `Step ${i + 1}: error ${L[i].toFixed(3)}, recent average ${avg[i].toFixed(3)}`; });
}
const KINDS = { none: ['No list', 's1'], distractors: ['Only wrong terms', 's2'], oracle: ['Right and wrong terms', 's3'] };
function mix(k) { const sum = Object.values(k).reduce((a, b) => a + b) || 1, shown = Object.keys(KINDS).filter(n => k[n]); return h('div', {}, h('div.mix', {}, shown.map(n => tip(h('i', { style: `flex:${k[n]};background:var(--${KINDS[n][1]})` }), `${KINDS[n][0]}: ${pct(k[n] / sum)}`))), h('div.row.small', {}, shown.map(n => h('span', {}, h('i.dot', { style: `background:var(--${KINDS[n][1]})` }), `${KINDS[n][0]} ${Math.round(k[n] / sum * 100)}%`)))); }
async function training() {
  const all = O.jobs.filter(j => j.kind === 'training');
  return [h('h1', {}, 'Training'), h('p.soft', {}, 'Training adds a small adapter to the open model. The base model does not change, and the adapter file is yours.'), setup(O),
    h('div.panel', {}, h('form.cols', { onsubmit: act(async e => { const v = values(e.target); await api('/trainings', { ...v, epochs: +v.epochs, lr: +v.lr }); route(); }) }, field('Model name', h('input', { name: 'name', required: true, maxlength: 80 })), field('Dataset', pick('dataset_id', O.datasets.map(d => [d.id, `${d.name} (${d.clips - d.test} training clips)`]))),
      field('Recipe', pick('recipe', [['contextual', 'Contextual: also learn when to ignore the list'], ['standard', 'Standard: transcripts only']])), h('div.row', { style: 'flex-wrap:nowrap' }, field('Passes over the data', h('input', { name: 'epochs', type: 'number', value: 3, min: 1, max: 20 })), field('Learning rate', h('input', { name: 'lr', type: 'number', value: .0001, step: 'any', min: 0, max: .01 }))), h('div', {}, h('button', { disabled: !O.model_ready || !O.datasets.length }, 'Start training')))),
    all.map(j => h('div.panel', {}, h('div.row.between', {}, h('h3', {}, j.name), h('span.small.soft', {}, `${j.params.recipe === 'contextual' ? 'Contextual' : 'Standard'} recipe, ${when(j.created)}`)), progress(j), j.progress.losses?.length > 1 && h('div.cols', { style: 'margin-top:14px;grid-template-columns:2fr 1fr' }, h('div', {}, h('b.small', {}, 'Training error at each step'), lossChart(j.progress)), h('div', {}, h('b.small', {}, 'Term lists shown so far'), mix(j.progress.kinds))),
      j.result && (O.models.some(m => m.id === j.result.model_id) ? h('div.row', { style: 'margin-top:12px' }, h('a.button.quiet', { href: `/api/models/${j.result.model_id}/download` }, 'Download adapter'), h('a.button.quiet', { href: '#benchmarks' }, 'Benchmark it'), h('a.button.quiet', { href: '#deployments' }, 'Deploy it'), h('button.quiet', { onclick: remove('/models/' + j.result.model_id, `Delete the model ${j.name}?`) }, 'Delete model')) : h('p.small.soft', {}, 'This model was deleted.'))))];
}

let fresh; // {id, key} of the deployment made last; the key exists only in this tab
async function deployments() {
  return [h('h1', {}, 'Deployments'), h('p.soft', {}, 'A deployment puts one model behind an HTTP address for files and a WebSocket for live audio. It finds the end of each turn.'), setup(O),
    fresh && h('div.panel', { style: 'outline:3px solid var(--sun)' }, h('h3', {}, 'Copy this key now'), h('p', {}, 'Rawi keeps only a fingerprint of it, so it cannot be shown again after you reload the page.'), h('pre', {}, fresh.key)),
    h('div.panel', {}, h('form.cols', { onsubmit: act(async e => { const v = values(e.target); fresh = await api('/deployments', { ...v, silence_ms: +v.silence_ms, dataset_id: v.dataset_id || null }); route(); }) }, field('Name', h('input', { name: 'name', required: true, maxlength: 80 })), field('Model', pick('model_id', O.models.filter(m => m.kind !== 'api').map(m => [m.id, m.name]), O.models.filter(m => m.kind === 'adapter').at(-1)?.id)), field('Longest silence inside a turn (ms)', h('input', { name: 'silence_ms', type: 'number', value: 1500, min: 200, max: 5000 })), field('Where to keep live audio, if the caller allows it', pick('dataset_id', [['', 'Do not keep'], ...O.datasets.map(d => [d.id, d.name])])), h('div', {}, h('button', {}, 'Deploy')))),
    O.deployments.map(d => h('div.panel', {}, h('div.row.between', {}, h('h3', {}, d.name), h('div.row', {}, h('span.pill' + (d.active ? '.good' : ''), {}, d.active ? 'Live' : 'Paused'), h('button.quiet', { onclick: act(async () => { await api('/deployments/' + d.id, { active: !d.active }, 'PATCH'); route(); }) }, d.active ? 'Pause' : 'Resume'), h('button.quiet', { onclick: act(async () => { if (!confirm('Make a new key? The old key stops working at once.')) return; fresh = await api(`/deployments/${d.id}/key`, {}); route(); }) }, 'Replace key'), h('button.quiet', { onclick: remove('/deployments/' + d.id, `Delete the deployment ${d.name}? Apps that use it stop working.`) }, 'Delete'))),
      h('p.soft', {}, `${modelName(d.model_id)}. ${d.calls} turns, ${mins(d.seconds)} of audio.` + (d.calls ? ` A turn takes ${(d.busy_seconds / d.calls * 1000).toFixed(0)} ms on average.` : '')), d.active === 1 && player(d),
      h('details', {}, h('summary', {}, 'Call it from code'), h('pre', {}, `curl ${location.origin}/v1/${d.id}/transcribe \\\n  -H "Authorization: Bearer $RAWI_KEY" \\\n  -F audio=@call.wav \\\n  -F 'terms=["Lorvex","Norvax"]'`), h('pre', {}, `ws://${location.host}/v1/${d.id}/stream\n\nsend  {"type":"session.start","turns":"auto","terms":["Lorvex"]}\nsend  binary frames, 16 kHz mono int16\nget   {"type":"turn.partial","turn":1,"text":"I need a"}\nget   {"type":"turn.final","turn":1,"text":"I need a refill of Lorvex","reason":"complete"}`))))];
}
function player(d) {
  const live = h('div.live', { 'aria-live': 'polite' }), log = h('div'), key = h('input', { type: 'password', autocomplete: 'off', placeholder: 'rawi_...', value: fresh?.id === d.id ? fresh.key : '' }), list = h('input', { value: 'Lorvex, Norvax, Tamidol', maxlength: 600 }), keep = h('input', { type: 'checkbox' });
  const btn = h('button', { onclick: act(async () => {
    if (btn.dataset.on) return stopLive();
    stopLive(); const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } }), ctx = new AudioContext({ sampleRate: 16000 });
    await ctx.audioWorklet.addModule('mic.js'); const node = new AudioWorkletNode(ctx, 'mic'), ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/v1/${d.id}/stream`);
    stopLive = () => { stopLive = () => {}; ws.close(); stream.getTracks().forEach(t => t.stop()); ctx.close(); btn.textContent = 'Start talking'; delete btn.dataset.on; };
    btn.textContent = 'Stop'; btn.dataset.on = 1; live.textContent = 'Connecting'; const end = stopLive;
    ws.onopen = () => ws.send(JSON.stringify({ type: 'session.start', key: key.value, turns: 'auto', keep_audio: keep.checked, terms: list.value.split(',').map(t => t.trim()).filter(Boolean) }));
    ws.onclose = () => { if (stopLive === end) end(); };
    ws.onmessage = e => { const m = JSON.parse(e.data);
      if (m.type === 'session.ready') { live.textContent = 'Listening'; ctx.createMediaStreamSource(stream).connect(node); node.port.onmessage = x => ws.readyState === 1 && ws.send(x.data); }
      if (m.type === 'turn.started') live.textContent = '…'; if (m.type === 'turn.partial') live.textContent = m.text;
      if (m.type === 'turn.final') { live.textContent = 'Listening'; m.text && log.prepend(h('div.row', {}, h('span.said', {}, m.text), h('span.small.soft', {}, `${m.took_ms} ms`))); } if (m.type === 'error') { live.textContent = ''; toast(m.message); } };
  }) }, 'Start talking');
  return h('details', { open: fresh?.id === d.id }, h('summary', {}, 'Try it with your microphone'), h('div.cols', { style: 'margin:12px 0' }, field('Key', key), field('Terms you expect', list)), h('div.row', {}, btn, d.dataset_id && h('label.check', {}, keep, 'Keep this audio for review')), live, log);
}

const REFS = [['Contextual post-training, Blynt (2026)', 'https://blynt.ai/research/contextual-post-training', 'The training idea and the invented-term measure. Rawi studied this product.'], ['Qwen3-ASR technical report (2026)', 'https://arxiv.org/abs/2601.21337', 'The open base model.'], ['Deep shallow fusion for RNN-T, Le et al. (2021)', 'https://arxiv.org/abs/2104.02194', 'B-WER, U-WER and lists with wrong terms.'], ['CTC-assisted LLM-based contextual ASR (2024)', 'https://arxiv.org/abs/2411.06437', 'Rare words mixed with wrong terms as a test.'], ['BR-ASR (2025)', 'https://arxiv.org/abs/2505.19179', 'How to handle very long term lists.'], ['LOGIC (2026)', 'https://arxiv.org/abs/2601.15397', 'Another route: bias the decoder, not the prompt.'], ['Contextual exposure bias (2026)', 'https://arxiv.org/abs/2603.24034', 'Why training context must look like real context.'], ['Turn-aware streaming ASR (2026)', 'https://arxiv.org/abs/2609.04225', 'How to label the end of a turn.'], ['Smart Turn v3.2, Pipecat', 'https://github.com/pipecat-ai/smart-turn', 'The open turn-end model used in deployments.']];
async function method() {
  const out = h('div'), line = h('input', { value: 'I need a refill of Lorvex please' }), cat = h('textarea', { rows: 3 }, 'Lorvex, Norvax, Tamidol, Tamizol, Zelphin, Selfrin, Corvane, Brixal, Ostrel, Miravon');
  const draw = async () => { const r = await api('/context-sample', { transcript: line.value, catalogue: cat.value.split(','), count: 8 }); out.replaceChildren(h('table', {}, r.map(x => h('tr', {}, h('td', { style: 'width:190px' }, h('i.dot', { style: `background:var(--${KINDS[x.kind][1]})` }), KINDS[x.kind][0]), h('td', {}, x.terms.length ? terms(x.terms, line.value) : h('span.soft', {}, 'The model hears the clip with no help')))))); };
  await draw();
  const ex = (text, d, note) => h('tr', {}, h('td', {}, h('div.said', {}, d.map(([w, k]) => [h('mark' + (k ? '.' + k : ''), {}, w), ' ']))), h('td', {}, note));
  return [h('h1', {}, 'A list helps the model, until the model trusts it too much'), h('p', {}, 'General speech models miss names they have never met. An app often knows which names to expect, so it can send a list. But a model that trusts the list can write names that nobody said. That error is worse, because it looks correct.'),
    h('div.panel', {}, h('h3', {}, 'Three answers to the same call'), h('p.small.soft', {}, 'The caller said "refill the Lorvex today". The list was Lorvex, Norvax, Tamidol.'), h('table', {}, ex('', [['refill'], ['the'], ['Lorvex', 'term'], ['today']], 'Correct'), ex('', [['refill'], ['the'], ['Norvax', 'sub'], ['today']], 'Invented term: a listed name replaced the right one'), ex('', [['refill'], ['the'], ['Lorvex', 'term'], ['Norvax', 'ins'], ['Tamidol', 'ins'], ['today']], 'List dump: the model copied the list'))),
    h('h2', {}, 'What contextual training changes'), h('p', {}, 'Each time a clip is used, Rawi chooses what list to show with it. The correct answer is always the true transcript. So the model learns three habits: work without a list, ignore a useless list, and use a good one. Wrong terms include names that sound like the right one.'),
    h('div.panel', {}, h('h3', {}, 'Draw some training examples'), h('div.cols', {}, field('What the caller says', line), field('Term list, separated by commas', cat)), h('p', { style: 'margin-top:10px' }, h('button', { onclick: act(draw) }, 'Draw 8 again')), mix(O.recipes.contextual), out),
    h('h2', {}, 'What happens in each step'), h('div.panel', {}, h('table', {}, [['Data', 'The model writes a draft for each new clip and says how sure it is. You check the least certain ones first.'], ['Benchmarks', 'Test clips are never used in training. A change counts only if it survives 2,000 random redraws of the clips.'], ['Training', 'Give the term list many names. In our first test, 28 names were too few: the model learned them by heart and read the list less well. A LoRA adapter learns on the text part of Qwen3-ASR 0.6B. The error is measured on the transcript only, never on the list.'], ['Deployments', 'Audio streams in. At each short pause, a small open model (Smart Turn) judges from the voice if the caller has finished. A long silence always ends the turn. Live audio goes back to Data only if the caller allows it.']].map(([a, b]) => h('tr', {}, h('td', { style: 'width:140px' }, h('b', {}, a)), h('td', {}, b))))),
    h('h2', {}, 'References'), h('div.panel', {}, REFS.map(([t, u, d]) => h('p', {}, h('a', { href: u, target: '_blank', rel: 'noreferrer' }, t), h('br'), h('span.soft', {}, d))))];
}

function signIn() {
  clearTimeout(timer); stopLive(); $('#nav').replaceChildren(); $('#running').textContent = '';
  main.replaceChildren(h('form.panel', { style: 'max-width:420px;margin:12vh auto', onsubmit: act(async e => { await api('/login', values(e.target)); route(); }) }, h('h1', { style: 'margin-top:0' }, 'Sign in to Rawi'), field('Password', h('input', { type: 'password', name: 'password', required: true, autocomplete: 'current-password' })), h('button', { style: 'margin-top:14px' }, 'Sign in')));
  main.querySelector('input').focus();
}
const remove = (path, question) => act(async () => { if (!confirm(question + ' This cannot be undone.')) return; await api(path, null, 'DELETE'); if (path.startsWith('/datasets')) history.replaceState(0, '', '#data'); route(); });
const views = { overview, data, benchmarks, training, deployments, method };
async function refresh() { O = await api('/overview'); const run = O.jobs.filter(j => ['queued', 'running'].includes(j.status)); $('#running').textContent = run.length ? `${run.length} job${run.length > 1 ? 's' : ''} in progress` : ''; return run; }
let turn = 0;
async function route(quiet) {
  const mine = ++turn, [page, ...args] = location.hash.slice(1).split('/'), name = views[page] ? page : 'overview'; clearTimeout(timer);
  try {
    const run = await refresh();
    const body = await views[name](...args.map((a, i) => name === 'data' && i === 3 ? +a : a === '-' ? '' : a)); if (mine !== turn) return;
    if (!quiet) stopLive();
    $('#nav').replaceChildren(...Object.entries(PAGES).map(([k, t]) => h('a', { href: '#' + k, 'aria-current': k === name && 'page' }, t)), O.has_password && h('button.quiet', { onclick: act(async () => { await api('/logout', {}); signIn(); }) }, 'Sign out'));
    main.replaceChildren(...body.flat(9).filter(Boolean)); document.title = `${PAGES[name]} | Rawi`;
    if (run.length) timer = setTimeout(watch, 2000);
  } catch (e) { if (mine === turn && e.signIn) signIn(); else if (mine === turn) main.replaceChildren(h('div.panel', {}, h('h1', {}, 'This page could not load'), h('p', {}, e.message), h('button', { onclick: () => route() }, 'Try again'))); }
}
// Redraw while a job runs, but never while someone is typing, listening or talking.
async function watch() {
  const busy = playing || document.querySelector('[data-on]') || (main.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName));
  if (busy) return timer = setTimeout(watch, 2000);
  const y = scrollY; await route(true); scrollTo(0, y);
}
addEventListener('hashchange', () => { route(); scrollTo(0, 0); }); route();
