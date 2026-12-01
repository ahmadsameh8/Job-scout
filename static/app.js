'use strict';

const state = { tab: 'new', data: null, filter: '' };
const $ = (id) => document.getElementById(id);

function ago(iso) {
  if (!iso) return '';
  const mins = Math.max(0, (Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return Math.round(mins) + ' min ago';
  if (mins < 1440) return Math.round(mins / 60) + 'h ago';
  return Math.round(mins / 1440) + 'd ago';
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null && c !== false) node.append(c);
  return node;
}

async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Scout-Request': '1' },
    body: JSON.stringify(body),
  });
  if (!res.ok && res.status !== 409) throw new Error((await res.json()).error || res.statusText);
  return res;
}

async function load() {
  try {
    const res = await fetch('/api/board');
    state.data = await res.json();
    render();
  } catch (e) {
    $('status').replaceChildren(el('div', { class: 'notice error' }, 'Cannot reach Job Scout. Is it running?'));
  }
  // Poll only while a search you started is running; otherwise the page stays exactly as it is.
  clearTimeout(load.timer);
  if (state.data?.collection?.active) load.timer = setTimeout(load, 2500);
}

function renderStatus() {
  const d = state.data;
  const busy = d.collection?.active;
  const btn = $('refresh');
  btn.disabled = !!busy;
  btn.classList.toggle('busy', !!busy);
  btn.querySelector('.label').textContent = busy ? 'Searching…' : 'Refresh';

  const lines = [];
  if (busy) {
    lines.push(el('div', { class: 'line' },
      el('span', {}, 'Searching LinkedIn, Google and X. New jobs appear below as they are found. ',
        el('strong', {}, d.new.length + ' so far'))));
  } else if (d.last_run) {
    const r = d.last_run;
    const parts = Object.entries(r.platforms || {}).map(([name, p]) =>
      el('span', {}, name + ': ' + p.found + ' checked' +
        (p.failed ? ` (${p.failed}/${p.searches} searches failed)` : '')));
    lines.push(el('div', { class: 'line' },
      el('span', {}, 'Last refresh ', el('strong', {}, ago(r.finished || r.started))),
      el('span', {}, el('strong', {}, String(d.new.length)), ' new'), ...parts));
    if (r.warning) lines.push(el('div', { class: 'notice' }, r.warning));
    for (const [name, p] of Object.entries(r.platforms || {}))
      if (p.failed && p.failed === p.searches)
        lines.push(el('div', { class: 'notice error' }, `${name} failed: ${(p.errors || []).filter(Boolean)[0] || 'unavailable'}`));
  }
  if (d.collection?.error) lines.push(el('div', { class: 'notice error' }, 'Last refresh failed: ' + d.collection.error));
  $('status').replaceChildren(...lines);
}

function card(job) {
  const applied = state.tab === 'applied';
  const tags = [
    ...job.platforms.map((p) => el('span', { class: 'tag ' + p }, p)),
    job.eligibility === 'Egypt eligible' ? el('span', { class: 'tag ok' }, 'Open to Egypt') : null,
    job.published ? el('span', { class: 'tag' }, 'Posted ' + ago(job.published)) : null,
    applied && job.applied_at ? el('span', { class: 'tag' }, 'Applied ' + ago(job.applied_at)) : null,
  ];
  const setStatus = (status) => async (ev) => {
    ev.currentTarget.disabled = true;
    await post('/api/status', { id: job.id, status });
    load();
  };
  const actions = applied
    ? [el('button', { class: 'btn small ghost', type: 'button', onclick: setStatus('new') }, 'Undo')]
    : [
        el('button', { class: 'btn small ghost', type: 'button', title: 'Hide this job', onclick: setStatus('archived') }, 'Hide'),
        el('button', { class: 'btn small', type: 'button', onclick: setStatus('applied') }, 'Mark applied'),
      ];
  return el('li', { class: 'job' },
    el('div', { class: 'main' },
      el('a', { class: 'title', href: job.url, target: '_blank', rel: 'noopener noreferrer' }, job.title),
      el('div', { class: 'meta' }, [job.company, job.location].filter(Boolean).join(' · ')),
      el('div', { class: 'tags' }, tags)),
    el('div', { class: 'actions' }, actions));
}

function render() {
  const d = state.data;
  if (!d || !d.new) return;
  renderStatus();
  $('c-new').textContent = d.new.length;
  $('c-old').textContent = d.old_total ?? d.old.length;
  $('c-applied').textContent = d.applied.length;
  for (const b of document.querySelectorAll('.tabs button'))
    b.setAttribute('aria-selected', String(b.dataset.tab === state.tab));

  const q = state.filter.trim().toLowerCase();
  const jobs = d[state.tab].filter((j) => !q || [j.title, j.company, j.location].join(' ').toLowerCase().includes(q));
  $('list').replaceChildren(...jobs.map(card));

  const empty = $('empty');
  empty.hidden = jobs.length > 0;
  empty.textContent = q ? 'No jobs match your filter.'
    : state.tab === 'new' ? (d.collection?.active ? 'Searching…'
        : d.last_run ? 'No new jobs since your last refresh. Click Refresh to search again.'
        : 'Nothing yet. Click Refresh to search for jobs.')
    : state.tab === 'old' ? 'Jobs from earlier refreshes will show up here.'
    : 'Jobs you mark as applied will show up here.';
}

$('refresh').addEventListener('click', async () => {
  $('refresh').disabled = true;
  state.tab = 'new';
  try { await post('/api/collect', {}); } catch (e) { alert(e.message); }
  load();
});
for (const b of document.querySelectorAll('.tabs button'))
  b.addEventListener('click', () => { state.tab = b.dataset.tab; render(); });
$('filter').addEventListener('input', (e) => { state.filter = e.target.value; render(); });

load();
