const DAY = 86400, WEEK = 7 * DAY, ROWS = 8;
let data = null;
const date = ts => new Date(ts * 1000).toLocaleDateString([], { month: 'short', day: 'numeric', year: new Date(ts * 1000).getFullYear() === new Date().getFullYear() ? undefined : 'numeric' });
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
function span(s) { // a rough length of time
  if (s < 3600) return plural(Math.max(1, Math.round(s / 60)), 'minute');
  if (s < 2 * DAY) return plural(Math.round(s / 3600), 'hour');
  if (s < 3 * WEEK) return plural(Math.round(s / DAY), 'day');
  if (s < 90 * DAY) return plural(Math.round(s / WEEK), 'week');
  if (s < 2 * 365 * DAY) return plural(Math.round(s / 30.4 / DAY), 'month');
  return plural(Math.round(s / 365 / DAY), 'year');
}

function board(id, rows, empty) { // rows: [name, value, share of the longest bar]
  $(id).replaceChildren(...(rows.length ? rows.map(([name, value, share]) => {
    const bar = el('i'); bar.style.width = Math.max(1, share * 100) + '%';
    return el('li', { title: name }, el('div', {}, el('span', { className: 'nm' }, name), el('em', {}, value)), bar);
  }) : [el('li', { className: 'muted' }, empty)]));
}
function best(list, value, show) {
  const rows = list.filter(t => value(t) > 0).sort((a, b) => value(b) - value(a)).slice(0, ROWS), max = rows.length ? value(rows[0]) : 1;
  return rows.map(t => [t.name, show(t), value(t) / max]);
}

function heatmap() {
  const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], t = data.times;
  const peak = t ? Math.max(0, ...t.flat().map(v => v || 0)) : 0, grid = el('div', { className: 'heat' });
  const hour = h => new Date(2026, 0, 1, h).toLocaleTimeString([], { hour: 'numeric' });
  names.forEach((name, d) => {
    grid.append(el('span', { className: 'muted' }, name));
    for (let h = 0; h < 24; h++) {
      const v = t ? t[d][h] : null, c = el('i', { className: v == null ? 'none' : '' });
      if (v != null) c.style.background = `color-mix(in oklab, var(--s1) ${Math.round(peak ? 6 + 94 * v / peak : 6)}%, var(--card))`;
      c.onpointermove = e => { $('tip').replaceChildren(el('div', { className: 'muted' }, `${name}, ${hour(h)} to ${hour(h + 1)}`), el('div', {}, el('b', {}, v == null ? 'No data yet' : speed(v)))); placeTip(e.clientX, e.clientY) };
      c.onpointerleave = () => $('tip').style.display = 'none';
      grid.append(c);
    }
  });
  grid.append(el('span'), ...Array.from({ length: 8 }, (_, i) => el('span', { className: 'muted hour' }, hour(i * 3))));
  const scale = el('div', { className: 'scale muted' }, '0', el('i'), speed(peak), el('i', { className: 'none' }), 'no data yet');
  $('times').replaceChildren(grid, scale);
}

function dead(list) {
  const days = +saved('deadDays', '30'), box = $('days');
  if (!box.children.length) box.append(...[30, 60, 90].map(n => { const b = el('button', { onclick() { save('deadDays', n); draw() } }, n + ' days'); b.dataset.n = n; return b }));
  for (const b of box.children) b.ariaPressed = String(+b.dataset.n === days);
  const rows = list.filter(t => t.done && data.now - t.quietSince >= days * DAY).sort((a, b) => b.size - a.size);
  const ready = data.started + days * DAY;
  setText('deadSize', rows.length ? bytes(sum(rows.map(t => t.size))) : '');
  setText('deadNote', rows.length ? `${plural(rows.length, 'torrent')} with no uploads in ${days} days, biggest first.` : '');
  board('dead', rows.slice(0, 12).map(t => [t.name, bytes(t.size), t.size / rows[0].size]),
    data.now < ready ? `Needs ${days} days of history, so check back on ${date(ready)}.` : `Nothing has gone ${days} days without an upload.`);
}

function milestones(list) {
  const marks = [1, 5, 10], cell = (...kids) => el('td', {}, ...kids);
  $('mh').replaceChildren(el('th', {}, 'Name'), el('th', {}, 'Ratio'), ...marks.map(m => el('th', {}, 'Passed ' + m)), el('th', {}, 'Next'));
  const rows = list.filter(t => t.ratio != null && (!t.removed || Object.keys(t.passed).length))
    .sort((a, b) => a.removed - b.removed || (a.eta ?? Infinity) - (b.eta ?? Infinity) || b.ratio - a.ratio);
  $('mb').replaceChildren(...rows.map(t => el('tr', { title: t.name },
    el('td', {}, el('div', { className: 'cell' }, el('span', { className: 'nm' }, t.name), t.removed ? el('span', { className: 'muted' }, 'removed') : '')), cell(num(t.ratio)),
    ...marks.map(m => cell(!(m in t.passed) ? '\u2013' : t.passed[m] ? date(t.passed[m]) : el('span', { className: 'muted' }, 'before tracking'))),
    cell(t.removed ? '\u2013' : !t.next ? 'all passed' : t.eta != null ? `${t.next} in about ${t.eta > 10 * 365 * DAY ? '10+ years' : span(t.eta)}` : el('span', { className: 'muted' }, data.canForecast ? 'no recent uploads' : 'needs a day of data')))));
  setText('mileNote', 'estimates assume the pace of the last two weeks');
}

function draw() {
  fillSizes($('size'), data.torrents.filter(t => !t.removed));
  const list = data.torrents.filter(inSize), here = list.filter(t => !t.removed);
  const pace = t => t.seeding >= DAY && t.ratio ? t.ratio / (t.seeding / WEEK) : 0, quiet = t => t.done && data.now - t.quietSince >= DAY ? data.now - t.quietSince : 0;
  board('perWeek', best(here, pace, t => num(pace(t))), 'Nothing has seeded for a day yet.');
  board('month', best(list, t => t.month, t => bytes(t.month)), 'No uploads yet this month.');
  setText('monthNote', 'Since ' + date(Math.max(data.month, data.started)) + '.');
  board('dry', best(here, quiet, t => (t.everSeen ? '' : 'at least ') + span(quiet(t))), data.now - data.started < DAY ? 'Needs a day of history.' : 'Everything has uploaded something in the last day.');
  heatmap(); dead(here); milestones(list);
  setText('foot', `Everything here counts from ${new Date(data.started * 1000).toLocaleString()}, when recording began.`);
}
async function load() {
  try { data = await get('/api/insights'); data.torrents.forEach(t => t.name = cleanName(t.name)); $('err').hidden = true; draw() }
  catch (e) { if (!(e instanceof TypeError)) console.error(e); $('err').hidden = false; setText('err', 'The history script is not responding. Is it still running?') }
}
$('size').onchange = e => { save('size', e.target.value); draw() };
load(); setInterval(() => document.hidden || load(), 60000);
