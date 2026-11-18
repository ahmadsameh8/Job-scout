"use strict";
const $ = id => document.getElementById(id);
const statuses = ['new', 'shortlisted', 'applied', 'replied', 'interview', 'rejected', 'archived'];
const applicationStatuses = ['applied', 'replied', 'interview'];
const groups = ['Apply today', 'Confirm location', 'Watch', 'Excluded'];
const rolesPerCompany = 3;
const viewDescriptions = {
  '': 'Review AI roles and check where you can work.',
  applications: 'Track the roles you’ve applied for and update their status.',
  fresh_hiring: 'Review hiring posts from the current search.',
  verified_openings: 'Browse roles found on employer career pages and job boards.',
  startup_watchlist: 'Follow recently funded startups and check for openings.',
  old_posts: 'Revisit hiring posts from earlier searches.'
};
let searchTerms;
const searchPlaces = {
  '': ['remote worldwide', 'worldwide remote', 'global remote', 'globally remote', 'remote globally', 'work from anywhere', 'remote from anywhere', 'anywhere in the world', 'remote international'],
  Egypt: ['Egypt', 'Cairo', 'Giza'], Austria: ['Austria', 'Vienna', 'Wien', 'Linz', 'Graz'],
  Poland: ['Poland', 'Warsaw', 'Kraków', 'Wrocław'], Europe: ['Europe', 'EU', 'EMEA'],
  Canada: ['Canada', 'Toronto', 'Montreal', 'Vancouver'],
  'United States': ['US', 'United States', 'USA']
};
const linkedinPlaces = {
  '': '92000000', Egypt: '106155005', Austria: '103883259', Poland: '105072130',
  Europe: '100506914', Canada: '101174742', 'United States': '103644278'
};
const labels = {
  fresh_hiring: 'Hiring post',
  verified_openings: 'Employer listing',
  startup_watchlist: 'Funding announcement',
  listed: 'Open on employer source',
  page_checked: 'Employer page checked',
  not_listed: 'Absent from two board checks',
  closed: 'Closed'
};
const dateFormat = new Intl.DateTimeFormat('en-GB', {dateStyle: 'medium', timeStyle: 'short', timeZone: 'Africa/Cairo'});
const date = value => {
  if (!value || !Number.isFinite(Date.parse(value))) return 'Unknown';
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : dateFormat.format(new Date(value));
};
let jobs = [], runs = [], alerts = [], metrics = {}, queue = '', toastTimer;
let jobsSnapshot, alertsSnapshot, loadInProgress = false;

function el(tag, copy, className) {
  const node = document.createElement(tag);
  if (copy !== undefined) node.textContent = copy;
  if (className) node.className = className;
  return node;
}

function href(url, title) {
  const link = el('a', title);
  try {
    const parsed = new URL(url);
    if (['http:', 'https:'].includes(parsed.protocol)) link.href = parsed.href;
  } catch { return link; }
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function updateSearchLinks() {
  if (!searchTerms) return;
  const market = $('search-market').value;
  const focus = $('search-focus').value;
  const roles = focus ? searchTerms[focus] : Object.values(searchTerms).flat();
  const location = '(' + searchPlaces[market].map(place => `"${place}"`).join(' OR ') + ')';
  const since = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 10);
  const table = el('table', undefined, 'role-search-table');
  const headings = table.createTHead().insertRow();
  for (const title of ['Role title', 'LinkedIn jobs', 'LinkedIn posts', 'X latest posts']) {
    const heading = el('th', title);
    heading.scope = 'col';
    headings.append(heading);
  }
  const body = table.createTBody();
  for (const role of roles) {
    const keywords = `"${role}"`;
    const jobSearch = new URL('https://www.linkedin.com/jobs/search/');
    jobSearch.searchParams.set('keywords', keywords);
    jobSearch.searchParams.set('f_TPR', 'r604800');
    jobSearch.searchParams.set('geoId', linkedinPlaces[market]);
    if (!market) jobSearch.searchParams.set('f_WT', '2');

    const postSearch = new URL('https://www.linkedin.com/search/results/content/');
    postSearch.searchParams.set('keywords', `${keywords} AND ${location} AND (hiring OR recruiting)`);
    const xSearch = new URL('https://x.com/search');
    xSearch.searchParams.set('q', `${keywords} (hiring OR recruiting OR "join our team") ${location} since:${since} -filter:retweets`);
    xSearch.searchParams.set('f', 'live');

    const row = body.insertRow();
    const heading = el('th', role);
    heading.scope = 'row';
    row.append(heading);
    for (const [url, title] of [[jobSearch, 'LinkedIn jobs'], [postSearch, 'LinkedIn posts'], [xSearch, 'X latest posts']]) {
      const link = href(url.href, 'Search');
      link.setAttribute('aria-label', `Search ${title} for ${role}`);
      row.insertCell().append(link);
    }
  }
  $('role-searches').replaceChildren(table);
}

function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4000);
}

async function req(path, data) {
  const response = await fetch(path, data ? {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Scout-Request': '1'},
    body: JSON.stringify(data)
  } : {});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Request failed');
  return result;
}

function option(value) {
  const label = value[0].toUpperCase() + value.slice(1);
  const node = el('option', label);
  node.value = value;
  return node;
}

function statusSelect(job) {
  const node = el('select');
  node.setAttribute('aria-label', 'Application status for ' + job.title);
  node.append(...statuses.map(option));
  node.value = job.status;
  node.onchange = async () => {
    try {
      await req('/api/status', {id: job.id, status: node.value});
      job.status = node.value;
      await load();
    } catch (error) {
      toast(error.message);
      node.value = job.status;
    }
  };
  return node;
}

function isApplication(job) {
  return applicationStatuses.includes(job.status) ||
    Boolean(job.applied_at && ['rejected', 'archived'].includes(job.status));
}

function appliedCheckbox(job) {
  const label = el('label', undefined, 'applied-checkbox');
  const checkbox = el('input');
  checkbox.type = 'checkbox';
  checkbox.setAttribute('aria-label', 'Mark ' + job.title + ' as applied');
  checkbox.onchange = async () => {
    if (!checkbox.checked) return;
    checkbox.disabled = true;
    try {
      await req('/api/status', {id: job.id, status: 'applied'});
      job.status = 'applied';
      renderLeads();
      renderAlerts();
      toast('Moved to Applications');
      await load();
    } catch (error) {
      checkbox.checked = false;
      checkbox.disabled = false;
      toast(error.message);
    }
  };
  label.append(checkbox, el('span', 'Applied'));
  return label;
}

function sourceLinks(job) {
  const links = el('div', undefined, 'lead-links');
  if (job.official_url && job.queue === 'verified_openings') {
    links.append(href(job.official_url, 'Official listing'));
  } else if (job.official_url) {
    links.append(href(job.official_url, 'Employer link from post'));
  }
  if (job.posts.length) {
    for (const [index, post] of job.posts.entries()) {
      links.append(href(post.url, index === 0 ? 'Original post' : 'Related post'));
    }
  }
  if (job.queue === 'startup_watchlist') links.append(href(job.url, 'Announcement'));
  if (job.careers_url) links.append(href(job.careers_url, 'Careers page'));
  if (job.application_url && !['Excluded', 'Watch'].includes(job.group)) links.append(href(job.application_url, 'Application route'));
  if (job.contact_url) links.append(href(job.contact_url, 'Public profile'));
  if (job.funding_url) links.append(href(job.funding_url, 'Earlier funding announcement'));
  for (const url of job.opening_urls || []) links.append(href(url, 'Opening found'));
  return links;
}

function evidence(job) {
  return job.analysis.location_evidence || 'Hiring location unspecified in the available source.';
}

function detail(job) {
  const box = $('detail-body');
  const title = el('h2', job.title);
  title.id = 'detail-title';
  box.replaceChildren(title, el('p', job.company || 'Employer unconfirmed'), sourceLinks(job));
  if (job.queue === 'startup_watchlist') {
    if (job.stage) box.append(el('p', 'Stage · ' + job.stage));
    if (job.product) box.append(el('p', job.product));
    if (job.team) box.append(el('p', job.team));
  } else {
    box.append(el('h4', job.analysis.eligibility), el('p', evidence(job)),
      ...(job.location && job.location !== job.analysis.location_evidence ? [el('p', 'Listed locations · ' + job.location)] : []),
      el('p', job.analysis.employment + (job.employment_type ? ' · ' + job.employment_type : '')),
      el('p', job.analysis.timezone_overlap || 'Time-zone overlap unspecified.'),
      el('p', job.fit_reason));
    for (const flag of job.analysis.flags) box.append(el('p', flag));
    box.append(el('h4', 'Optional outreach'));
    const list = el('ol');
    for (const point of job.talking_points) list.append(el('li', point));
    box.append(list, el('h4', 'Application status'), statusSelect(job));
  }
  box.append(el('h4', 'Next step'), el('p', job.next_step), el('h4', 'Notes'));
  const note = el('textarea');
  note.value = job.notes;
  note.setAttribute('aria-label', 'Lead notes');
  const save = el('button', 'Save notes');
  save.onclick = async () => {
    try {
      await req('/api/status', {id: job.id, notes: note.value});
      job.notes = note.value;
      toast('Notes saved');
    } catch (error) { toast(error.message); }
  };
  box.append(note, save, el('h4', 'Source dates'));
  box.append(el('p', 'First seen · ' + date(job.first_seen) + (job.published ? ' / Published · ' + date(job.published) : '')));
  for (const post of job.posts) {
    const line = el('p', post.published ? 'Post published · ' + date(post.published) : 'Post first seen · ' + date(post.first_seen));
    line.append(' ', href(post.url, 'View post'));
    box.append(line);
  }
  if (job.body) box.append(el('h4', 'Source text'), el('pre', job.body));
  $('detail').showModal();
}

function card(job, application = false) {
  const node = el('article', undefined, 'card');
  const top = el('div', undefined, 'card-top');
  const header = el('div');
  header.append(el('div', job.company || 'Employer unconfirmed', 'company'), el('h3', job.title));
  top.append(header);
  const tag = job.analysis.eligibility;
  const isWatch = job.queue === 'startup_watchlist';
  const tags = el('div', undefined, 'tags');
  if (!isWatch) {
    tags.append(el('span', tag, 'tag ' + ({'Needs confirmation': 'warning', Excluded: 'bad'}[tag] || '')));
    top.append(el('span', `${job.fit}/100 fit`, 'score'));
  }
  tags.append(el('span', labels[job.verification] || labels[job.queue], 'tag neutral'));
  if (job.employment_type) tags.append(el('span', job.employment_type, 'tag neutral'));
  node.append(top, tags);
  if (!isWatch) node.append(el('blockquote', evidence(job)), el('p', job.fit_reason));
  else if (job.product) node.append(el('p', job.product));
  if (application) {
    if (job.applied_at) node.append(el('p', 'Applied · ' + date(job.applied_at)));
  } else node.append(el('p', (job.published ? 'Published · ' : 'First seen · ') + date(job.published || job.first_seen), 'card-date'));
  const foot = el('div', undefined, 'foot');
  const actions = el('div', undefined, 'actions');
  const view = el('button', 'Details', 'quiet');
  view.setAttribute('aria-label', 'Details for ' + job.title);
  view.onclick = () => detail(job);
  actions.append(view);
  if (!application) {
    const canApply = job.group === 'Apply today' && job.application_url;
    const url = canApply ? job.application_url : job.official_url || job.posts[0]?.url || (isWatch && job.url);
    const label = canApply ? 'Apply' : job.official_url ? 'Listing' : isWatch ? 'Announcement' : 'Post';
    if (url) {
      const link = href(url, label);
      link.className = canApply ? 'button' : 'button quiet';
      actions.prepend(link);
    }
  }
  foot.append(actions);
  if (!isWatch) foot.append(application ? statusSelect(job) : appliedCheckbox(job));
  node.append(foot);
  return node;
}

function topRolesPerCompany(candidates) {
  const ranked = [...candidates].sort((a, b) => b.fit - a.fit || groups.indexOf(a.group) - groups.indexOf(b.group));
  const counts = new Map();
  return ranked.filter(job => {
    const company = job.company?.trim().toLowerCase().replace(/\s+/g, ' ');
    if (!company || job.queue === 'startup_watchlist') return true;
    const count = counts.get(company) || 0;
    if (count >= rolesPerCompany) return false;
    counts.set(company, count + 1);
    return true;
  });
}

function renderLeads() {
  const q = $('search').value.toLowerCase();
  const label = $('location').value;
  const market = $('market').value;
  const status = $('status').value;
  const track = $('track').value;
  const applications = queue === 'applications';
  const filterCount = [status, ...(applications ? [] : [label, track])].filter(Boolean).length;
  $('filter-count').textContent = filterCount ? `${filterCount} active` : '';
  const matches = jobs.filter(job => {
    const isWatch = job.queue === 'startup_watchlist';
    const textMatches = !q || [job.title, job.company, job.location, job.body, job.product].join(' ').toLowerCase().includes(q);
    if (applications) return !isWatch && isApplication(job) && (!status || job.status === status) && textMatches;
    if (isApplication(job)) return false;
    if (!job.target_match && job.status === 'new' && !q) return false;
    if (queue && !job.queues.includes(queue)) return false;
    if (!queue && job.queues.includes('old_posts') && job.queue === 'fresh_hiring') return false;
    if (isWatch && !job.active_watch && queue !== 'startup_watchlist' && !q) return false;
    if (status ? job.status !== status : ['archived','rejected'].includes(job.status)) return false;
    if (track && track !== job.track) return false;
    if (market && !job.markets?.includes(market)) return false;
    if (label === 'Excluded' || label === 'Egypt eligible' || label === 'Needs confirmation') {
      if (job.analysis.eligibility !== label) return false;
    } else if (job.analysis.eligibility === 'Excluded' && label !== 'all' && !market) return false;
    return textMatches;
  });
  const box = $('results');
  box.replaceChildren();
  if (applications) {
    matches.sort((a, b) => (b.applied_at || '').localeCompare(a.applied_at || ''));
    $('count').textContent = matches.length + (matches.length === 1 ? ' application' : ' applications');
    const grid = el('div', undefined, 'card-grid');
    grid.append(...matches.map(job => card(job, true)));
    box.append(matches.length ? grid : el('div', status || q ? 'No applications match these filters.' :
      'When you apply for a role, check Applied on its card to save it here.', 'empty'));
    return;
  }
  const shown = topRolesPerCompany(matches);
  $('count').textContent = shown.length + (shown.length === 1 ? ' lead' : ' leads') +
    (shown.length < matches.length ? ' · Top ' + rolesPerCompany + ' roles per company' : '');
  for (const group of groups) {
    const rows = shown.filter(job => job.group === group);
    if (!rows.length) continue;
    const section = el('section', undefined, 'digest-section');
    section.append(el('h3', market && group === 'Excluded' ? 'Regional openings' : group, 'group-title'));
    const grid = el('div', undefined, 'card-grid');
    grid.append(...rows.map(job => card(job)));
    section.append(grid);
    box.append(section);
  }
  if (!shown.length) {
    const message = {
      fresh_hiring: 'No new hiring posts match these filters. Check Old posts for earlier results.',
      old_posts: 'No old posts match these filters. Search & import moves previously seen posts here.',
    }[queue] || 'No leads match these filters.';
    box.append(el('div', message, 'empty'));
  }
}

function renderMetrics() {
  const columns = {egypt_eligible: 'eligible', applications: 'applications', replies: 'replies', interviews: 'interviews'};
  const rows = Object.entries(metrics);
  for (const [key, id] of Object.entries(columns)) {
    $(id).textContent = rows.reduce((sum, [, row]) => sum + row[key], 0);
  }
  const table = $('metrics');
  table.replaceChildren();
  for (const [source, values] of rows) {
    const row = el('tr');
    row.append(el('th', source), ...Object.keys(columns).map(key => el('td', values[key])));
    table.append(row);
  }
}

function renderAlerts() {
  const box = $('alert-list');
  box.replaceChildren();
  const alertIds = new Set(alerts.map(alert => alert.job_id));
  for (const job of topRolesPerCompany(jobs.filter(job => alertIds.has(job.id) && !isApplication(job)))) {
    const row = el('div', undefined, 'alert-row');
    const open = el('button', job.company ? job.title + ' · ' + job.company : job.title, 'quiet');
    open.onclick = () => detail(job);
    const dismiss = el('button', 'Dismiss', 'quiet');
    dismiss.onclick = async () => {
      try {
        await req('/api/alerts', {id: job.id});
        alerts = alerts.filter(a => a.job_id !== job.id);
        renderAlerts();
      } catch (error) { toast(error.message); }
    };
    row.append(open, dismiss);
    box.append(row);
  }
  $('alerts').hidden = !box.children.length;
}

function renderSources() {
  const latest = runs[0];
  const lastCollection = runs.find(run => run.finished && run.summary.scope !== 'social');
  const stale = lastCollection && Date.now() - Date.parse(lastCollection.finished) > 8 * 3600000;
  const failed = lastCollection?.summary.failed || 0;
  const reached = lastCollection?.summary.ok || 0;
  const collecting = latest && !latest.finished && Date.now() - Date.parse(latest.started) < 30 * 60000;
  $('health').textContent = collecting ? 'Collecting leads…' :
    !lastCollection ? 'No completed lead refresh yet' : stale ? 'Lead refresh overdue' :
    failed ? `${failed} ${failed === 1 ? 'source' : 'sources'} failed on last refresh` : `${reached} sources checked`;
  $('health').parentElement.classList.toggle('attention', !collecting && Boolean(stale || failed));
  $('last').textContent = lastCollection ? 'Last refresh · ' + date(lastCollection.finished) + ' Cairo time' : '';
  const lastSocial = runs.find(run => run.finished && Object.keys(run.summary.social_platforms || {}).length);
  const warning = lastSocial?.summary.social_warning || '';
  $('coverage').textContent = warning;
  $('coverage').hidden = !warning;
  const platforms = Object.entries(lastSocial?.summary.social_platforms || {});
  $('social-summary').textContent = platforms.map(([platform, totals]) =>
    `${platform} ${totals.kept} matches${totals.failed ? ` (${totals.failed} failed)` : ''}`).join(' · ');
  const lastSearch = runs.find(run => run.finished && run.summary.scope === 'social');
  $('social-status').hidden = !lastSocial;
  if (lastSocial) $('social-status').textContent = 'Last social check · ' + date(lastSocial.finished) +
    (lastSearch ? ' · Last manual import saved ' + lastSearch.summary.new +
      (lastSearch.summary.posts_archived ? ' and moved ' + lastSearch.summary.posts_archived + ' to Old posts' : '') : '');
  const box = $('sources');
  box.replaceChildren();
  for (const run of runs.slice(0, 4)) {
    box.append(el('h4', (run.summary.scope === 'social' ? 'Social search' : 'Lead refresh') + ' · ' + date(run.started) +
      (run.finished ? ` · ${run.summary.new || 0} new leads` : ' · Run has no completion record')));
    for (const [platform, search] of Object.entries(run.summary.social_platforms || {})) {
      box.append(el('div', platform + ' · ' + search.queries + ' searches · ' + search.kept + ' matches' +
        (search.failed ? ' · ' + search.failed + ' failed' : ''), 'source'));
    }
    for (const source of run.summary.sources || []) {
      const status = source.status === 'ok' ? source.found + ' fetched / ' + source.kept + ' kept' : source.error;
      box.append(el('div', source.source + ' · ' + status + (source.note ? ' · ' + source.note : ''), 'source ' + source.status));
    }
  }
}

async function load() {
  if (loadInProgress) return;
  loadInProgress = true;
  try {
    const [leads, history, notifications, totals] = await Promise.all(
      ['/api/jobs', '/api/runs', '/api/alerts', '/api/metrics'].map(url => req(url))
    );
    const nextJobs = JSON.stringify(leads.jobs);
    const nextAlerts = JSON.stringify(notifications.alerts);
    const jobsChanged = nextJobs !== jobsSnapshot || JSON.stringify(jobs) !== jobsSnapshot;
    const alertsChanged = nextAlerts !== alertsSnapshot;
    jobs = leads.jobs;
    runs = history.runs;
    alerts = notifications.alerts;
    metrics = totals.sources;
    if (jobsChanged || alertsChanged) renderAlerts();
    if (jobsChanged) renderLeads();
    jobsSnapshot = nextJobs;
    alertsSnapshot = nextAlerts;
    renderMetrics();
    renderSources();
    $('load-error').hidden = true;
  } catch (error) {
    $('load-error').textContent = 'Couldn’t load the latest dashboard data. ' + error.message;
    $('load-error').hidden = false;
  } finally { loadInProgress = false; }
}

async function startCollection(button, scope) {
  button.disabled = true;
  try {
    await req('/api/collect', scope ? {scope} : {});
    if (scope === 'social') selectQueue('fresh_hiring');
    toast(scope === 'social' ? 'LinkedIn and X search queued' : 'Collection queued');
  } catch (error) { toast(error.message); }
  finally { setTimeout(() => { button.disabled = false; load(); }, 4000); }
}
$('collect').onclick = () => startCollection($('collect'));
$('social-search').onclick = () => startCollection($('social-search'), 'social');
function updateStatusFilter() {
  const applications = queue === 'applications';
  const all = el('option', applications ? 'All application statuses' : 'All active statuses');
  all.value = '';
  $('status').replaceChildren(all, ...statuses
    .filter(status => applications ? !['new', 'shortlisted'].includes(status) : !applicationStatuses.includes(status))
    .map(option));
  for (const id of ['location', 'track', 'market']) $(id).hidden = applications;
}

updateStatusFilter();
req('/social-roles.json').then(roles => {
  searchTerms = roles;
  updateSearchLinks();
}).catch(() => { $('role-searches').textContent = 'Couldn’t load role searches. Reload the dashboard to retry.'; });
for (const id of ['search-market', 'search-focus']) $(id).addEventListener('change', updateSearchLinks);
for (const id of ['search', 'location', 'track', 'status', 'market']) $(id).addEventListener('input', renderLeads);
const tabs = document.querySelectorAll('.tab');
function selectQueue(nextQueue) {
  const wasApplications = queue === 'applications';
  queue = nextQueue;
  $('view-description').textContent = viewDescriptions[queue];
  $('social-panel').hidden = queue === 'applications';
  if (wasApplications !== (queue === 'applications')) updateStatusFilter();
  for (const item of tabs) {
    const active = item.dataset.queue === queue;
    item.classList.toggle('active', active);
    item.setAttribute('aria-pressed', String(active));
    if (active) $('view-title').textContent = item.textContent;
  }
  renderLeads();
}
for (const tab of tabs) tab.onclick = () => selectQueue(tab.dataset.queue);
for (const link of document.querySelectorAll('a[href="#activity"]')) {
  link.addEventListener('click', () => { $('activity').open = true; });
}
$('close').onclick = () => $('detail').close();
$('intake').onclick = () => $('intake-dialog').showModal();
$('close-intake').onclick = () => $('intake-dialog').close();
$('intake-queue').onchange = () => {
  const watch = $('intake-queue').value === 'startup_watchlist';
  $('watch-fields').hidden = !watch;
  $('post-fields').hidden = watch;
};
$('intake-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries([...new FormData(form)].filter(([key, value]) => value &&
    !(key === 'stage' && $('intake-queue').value !== 'startup_watchlist')));
  const button = form.querySelector('[type=submit]');
  button.disabled = true;
  try {
    await req('/api/intake', data);
    form.reset();
    $('intake-queue').onchange();
    $('intake-dialog').close();
    toast('Lead saved');
    await load();
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
};
load();
setInterval(load, 20000);
