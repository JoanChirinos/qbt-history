const NS = 'http://www.w3.org/2000/svg';
const HOUR = 3600, DAY = 24 * HOUR;
const RANGES = [['live', 'Live', HOUR / 2], ['6h', '6 hours', 6 * HOUR], ['24h', '24 hours', DAY], ['7d', '7 days', 7 * DAY], ['30d', '30 days', 30 * DAY], ['90d', '90 days', 90 * DAY], ['1y', '1 year', 365 * DAY], ['all', 'All']];
const DETAILS = [['auto', 'Auto'], ['2s', '2 s'], ['10s', '10 s'], ['1min', '1 min'], ['5min', '5 min'], ['1h', '1 hour'], ['day', '1 day'], ['week', '1 week']];
const AUTO = { '5min': '5 min', '30min': '30 min', '1h': '1 hour', '3h': '3 hours', day: '1 day', week: '1 week', month: '1 month' };
const UNIT = { '5min': 'per 5 minutes', '30min': 'per 30 minutes', '1h': 'per hour', '3h': 'per 3 hours', day: 'per day', week: 'per week', month: 'per month' };
const MAX_COLORS = 7, MAX_GRAY = 150;

// What the charts cover: { last: '24h' } follows the clock and { from, to } stays put. Both have a `detail`.
// It is also in the page's address, so Back undoes a zoom and any moment can be bookmarked.
const isRange = k => RANGES.some(r => r[0] === k);
function fromAddress() {
  const q = new URLSearchParams(location.search), from = +q.get('from'), to = +q.get('to'), detail = q.get('detail') || 'auto';
  if (from > 0 && to > from && from < Date.now() / 1000) return { from: Math.floor(from), to: Math.ceil(to), detail };
  const last = [q.get('last'), saved('view', 'live'), 'live'].find(isRange);
  return { last, detail };
}
const asQuery = v => (v.last ? `last=${v.last}` : `from=${v.from}&to=${v.to}`) + (v.detail === 'auto' ? '' : `&detail=${v.detail}`);
let view = fromAddress(), picking = false; // picking: the custom dates are open
let backupNote = '', dbBytes = 0, data = null, all = [], cat = null, sortKey = 'rGain', sortDir = -1;
let drag = null;
let picks = new Set(), slots = new Map(), rankedAt = 0, seq = 0, hover = null;
const logOn = k => saved('log-' + k, '0') === '1';

// Live and close-up views draw rates (per second); the others draw a total for each bar.
const rates = () => data ? data.unit === 'rate' : view.last === 'live';
const key = k => k + (rates() ? '-live' : '-history');
const chartStyle = () => saved(key('style'), rates() ? 'line' : 'bar');
const DEFAULTS = { live: ['up', 'down', 'gain'], history: ['level', 'up', 'gain', 'down'] };
// The charts on show, in order: the defaults for this view come first, then the rest.
const chartOrder = () => [...new Set([...DEFAULTS[rates() ? 'live' : 'history'], ...Object.keys(CHARTS)])];
function shown() {
  const on = saved(key('charts'), DEFAULTS[rates() ? 'live' : 'history'].join()).split(',');
  const list = chartOrder().filter(k => on.includes(k));
  return list.length ? list : [chartOrder()[0]];
}

// ---------------------------------------------------------------- helpers

const color = h => slots.has(h) ? `var(--s${slots.get(h)})` : 'var(--other)';

// ------------------------------------------------------------------- data

function derive(t) { // ratio = uploaded / torrent size, worked backwards from the current total
  const n = data.starts.length, known = t.size > 0, missed = new Map(t.missed || []);
  t.name = cleanName(t.name); t.rUp = sum(t.up); t.rDown = sum(t.down);
  t.gain = known && t.up ? t.up.map(v => v / t.size) : null;
  t.life = (t.endUp ?? t.allUp) + t.earlier; // everything it ever uploaded, up to the end of this view
  t.rGain = sum(t.gain); t.ratio = known ? t.allUp / t.size : 0;
  t.level = Array(n).fill(null); t.total = Array(n).fill(null); t.seeds = Array(n).fill(null); t.peers = Array(n).fill(null);
  const steps = [...t.swarm]; let now = null;
  for (let i = 0; i < n; i++) {
    while (steps.length && steps[0][0] <= i) now = steps.shift();
    if (now && (!t.removed || data.starts[i] <= t.seen)) { t.seeds[i] = now[1]; t.peers[i] = now[2] }
  }
  t.nowSeeds = t.removed || !now ? -1 : now[1]; t.nowPeers = t.removed || !now ? -1 : now[2];
  let total = t.endUp ?? t.allUp;
  for (let i = n - 1; i >= 0; i--) {
    const from = data.starts[i], to = data.starts[i + 1] || data.end + 1;
    const watched = data.cover ? data.cover[i] > 0 : to > data.started;
    if (watched && (!t.removed || from <= t.seen)) {
      // Deleted and added back: the total carries on, while the ratio starts again, as in qBittorrent.
      if (to > t.added || t.earlier && total + t.earlier > 0) t.total[i] = Math.max(0, total + t.earlier);
      if (known && to > t.added) t.level[i] = Math.max(0, total) / t.size;
    }
    if (t.up) total -= t.up[i];
    total -= missed.get(i) || 0;
  }
}

function applyFilter() { // the category picker only shows once there is something to pick between
  const cats = [...new Set(all.map(t => t.category || ''))].sort();
  if (!cats.includes(cat)) cat = null;
  const box = $('cat'), key = cats.join('\n');
  if (box.dataset.key !== key) {
    box.dataset.key = key; box.hidden = cats.length < 2;
    box.replaceChildren(new Option('All categories', '*'), ...cats.map(c => new Option(c || 'Uncategorized', '=' + c)));
  }
  box.value = cat == null ? '*' : '=' + cat;
  fillSizes($('size'), all);
  data.torrents = all.filter(t => (cat == null || (t.category || '') === cat) && inSize(t));
  const here = new Set(data.torrents.map(t => t.hash));
  picks.forEach(h => here.has(h) || picks.delete(h));
}

// The picked torrents get colors. Otherwise each chart on show takes turns naming its biggest.
// A torrent keeps its color for as long as it stays on the charts.
function assignSlots(force) {
  const byHash = new Set(data.torrents.map(t => t.hash));
  // The tallest line on each chart always has a color. Otherwise, only look again every 30 seconds.
  const leaders = picks.size ? [] : shown().map(k => data.torrents.reduce((a, t) => CHARTS[k].rank(t) > (a ? CHARTS[k].rank(a) : 0) ? t : a, null));
  if (!force && Date.now() - rankedAt < 30000 && slots.size && [...slots.keys()].every(h => byHash.has(h)) && leaders.every(t => !t || slots.has(t.hash))) return;
  rankedAt = Date.now();
  let top = [...picks];
  if (!top.length) {
    const there = data.torrents.filter(t => !t.removed || t.rUp + t.rDown || t.total.some(v => v != null));
    const chosen = new Set(), room = () => chosen.size < MAX_COLORS;
    const ranked = k => there.filter(t => CHARTS[k].rank(t) > 0).sort((a, b) => CHARTS[k].rank(b) - CHARTS[k].rank(a));
    const lines = shown().map(ranked);
    for (let i = 0; i < there.length && room(); i++) for (const l of lines) if (l[i] && room()) chosen.add(l[i].hash);
    for (const t of ranked('level')) if (room()) chosen.add(t.hash); // use up any colors left over
    top = [...chosen];
  }
  const next = new Map(top.filter(h => slots.has(h)).map(h => [h, slots.get(h)])), used = new Set(next.values());
  for (const h of top) if (!next.has(h)) { let s = 1; while (used.has(s)) s++; used.add(s); next.set(h, s) }
  slots = next;
}

// Turns one measure into the series to draw. Live figures become rates; the rest are totals per bar.
function series(key, style, maxBars) {
  const size = data.step || 0;
  const step = rates() && style === 'bar' ? Math.ceil(data.starts.length / maxBars) : 1;
  const offset = step > 1 ? (step - data.starts[0] / size % step) % step : 0; // so bars don't change as they scroll
  const groups = [];
  for (let i = offset; i < data.starts.length; i += step) groups.push(i);
  const perSec = key === 'gain' ? 60 : 1; // ratio gained reads better per minute
  const value = (arr, i) => {
    if (!rates()) return (data.starts[i + 1] || data.end) <= data.started ? null : arr ? arr[i] : 0;
    let v = 0, secs = 0;
    for (let k = i; k < Math.min(i + step, data.starts.length); k++) { v += arr ? arr[k] : 0; secs += data.cover[k] }
    return secs < Math.min(3, size) ? null : v / secs * perSec; // too little to be a fair average
  };
  let show = data.torrents.filter(t => slots.has(t.hash) || (!picks.size && t[key]));
  const make = t => ({ name: t.name, slot: slots.get(t.hash) || 99, color: color(t.hash), vals: groups.map(i => value(t[key], i)) });
  let out = show.map(make).sort((a, b) => a.slot - b.slot);
  if (style === 'bar') {
    const rest = out.filter(s => s.slot === 99);
    out = out.filter(s => s.slot !== 99);
    if (rest.length) out.push({ name: rest.length + ' other torrents', color: 'var(--other)', slot: 99,
      vals: groups.map((_, i) => rest.every(s => s.vals[i] == null) ? null : rest.reduce((a, s) => a + (s.vals[i] || 0), 0)) });
  } else if (data.partial && groups.length > 1) {
    // The bar still filling up would make every line dive at the end, so lines leave it out.
    out.forEach(s => s.vals[groups.length - 1] = null);
  }
  return { list: out, starts: groups.map(i => data.starts[i]), secs: step * size };
}

// ----------------------------------------------------------------- charts

const midnight = d => !d.getHours() && !d.getMinutes() && !d.getSeconds();
function when(sec, next, long) {
  const d = new Date(sec * 1000), u = data.unit, day = { month: 'short', day: 'numeric' }, time = { hour: 'numeric', minute: '2-digit' };
  if (u === 'month') return d.toLocaleDateString([], { month: long ? 'long' : 'short', year: 'numeric' });
  if (u === 'week') return (long ? 'Week of ' : '') + d.toLocaleDateString([], day);
  if (u === 'day') return d.toLocaleDateString([], long ? { ...day, weekday: 'short', year: 'numeric' } : day);
  if (long && u === 'rate') return (view.last === 'live' ? '' : d.toLocaleDateString([], { ...day, weekday: 'short' }) + ', ') + d.toLocaleTimeString([], data.step < 60 ? { ...time, second: '2-digit' } : time);
  if (long) return d.toLocaleDateString([], { ...day, weekday: 'short' }) + ', ' + d.toLocaleTimeString([], time) + ' to ' + new Date(next * 1000).toLocaleTimeString([], time);
  return midnight(d) ? d.toLocaleDateString([], day) : d.toLocaleTimeString([], sec % 60 ? { ...time, second: '2-digit' } : time);
}
// Which points get a label: round clock times where possible, otherwise evenly spaced.
function labelled(starts, room) {
  const all = [...starts.keys()], span = starts.at(-1) - starts[0];
  if (!['day', 'week', 'month'].includes(data.unit)) {
    const gaps = [10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800];
    const fits = gaps.findIndex(g => span / g <= room);
    for (const gap of [gaps[fits], gaps[fits - 1]]) if (gap) {
      const hits = all.filter(i => (starts[i] - new Date(starts[i] * 1000).getTimezoneOffset() * 60) % gap === 0);
      if (hits.length > 1) return hits;
    }
  }
  const every = Math.ceil(all.length / room);
  return all.filter(i => i % every === 0);
}

function niceTicks(peak, count, binary) {
  let unit = 1;
  if (binary) while (peak >= unit * 1024) unit *= 1024;
  const raw = peak / unit / count, mag = 10 ** Math.floor(Math.log10(raw));
  // Sizes go by 1024, so steps over 100 are 128, 256 and 512, which land evenly on the next unit.
  const steps = binary && mag >= 100 ? [128, 256, 512, 1024] : [1, 2, 2.5, 5, 10].map(x => x * mag);
  const step = steps.find(x => x >= raw * .9999) * unit;
  return Array.from({ length: Math.ceil(peak / step - 1e-9) + 1 }, (_, i) => i * step);
}

const EVENTS = { added: ['Added', '\u25b2'], completed: ['Finished', '\u25cf'], gone: ['Removed', '\u2715'] };
function eventsAt(starts, secs) { // point on the chart -> what happened to the torrents shown
  const out = new Map(), end = secs ? starts.at(-1) + secs : data.end;
  for (const t of data.torrents) if (!picks.size || picks.has(t.hash))
    for (const [kind, ts] of [['added', t.added], ['completed', t.completed], ['gone', t.removed ? t.seen : 0]])
      if (ts >= starts[0] && ts < end) { const i = starts.findLastIndex(s => s <= ts); out.set(i, [...out.get(i) || [], { kind, t }]) }
  return out;
}

function frame(svg, starts, values, fmt, { log = false, binary = false, whole = false, floor } = {}) {
  const n = starts.length, W = svg.clientWidth || 900, H = svg.clientHeight || 190, l = 64, r = 10, t = 20, b = 22;
  const pw = W - l - r, ph = H - t - b, bw = pw / n;
  svg.replaceChildren(); svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const add = (tag, a, txt) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); if (txt != null) e.textContent = txt; svg.append(e); return e };
  let peak = 0, low = Infinity;
  for (const v of values) { if (v > peak) peak = v; if (v > 0 && v < low) low = v }
  let ticks = [0], y = () => t + ph;
  if (peak && log) {
    // Gridlines at 1, 10, 100, and so on (for sizes: 1, 10, 100 MiB, then GiB...).
    const marks = binary ? Array.from({ length: 18 }, (_, i) => 10 ** (i % 3) * 1024 ** Math.floor(i / 3)) : Array.from({ length: 13 }, (_, i) => +(10 ** (i - 3)).toPrecision(1));
    low = Math.max(low, floor || (binary ? Math.min(1024 ** 2, peak / 10) : .001)); // zero and anything smaller sits on the bottom line
    const lo = Math.max(0, marks.findLastIndex(m => m <= low)), hi = Math.max(lo + 1, marks.findIndex(m => m >= peak * .9999));
    ticks = marks.slice(lo, hi + 1);
    const a = Math.log10(marks[lo]), b = Math.log10(marks[hi]);
    y = v => t + ph - (Math.log10(Math.max(v, marks[lo])) - a) / (b - a) * ph;
  } else if (peak) {
    ticks = niceTicks(whole ? Math.max(peak, 4) : peak, H > 220 ? 5 : 3, binary);
    const max = ticks.at(-1); y = v => t + ph - v / max * ph;
  }
  for (const v of ticks) {
    add('line', { x1: l, x2: W - r, y1: y(v), y2: y(v), stroke: 'var(--grid)' });
    if (peak) add('text', { x: l - 8, y: y(v) + 4, 'text-anchor': 'end' }, v ? fmt(v).replace(/(\.\d*?)0+(?=\D|$)/, '$1').replace(/\.(?=\D|$)/, '') : '0');
  }
  if (!peak) add('text', { x: l + pw / 2, y: t + ph / 2, 'text-anchor': 'middle' }, view.last === 'live' ? 'Nothing moving yet' : 'Nothing recorded here');
  labelled(starts, Math.max(2, Math.floor(pw / 82))).forEach(i => { const x = l + bw * (i + .5); if (x < W - 24) add('text', { x, y: H - 5, 'text-anchor': 'middle' }, when(starts[i])) });
  return { n, l, t, ph, bw, add, y, W };
}

// Hover lives on the svg itself, so it survives the redraw every two seconds.
function onHover(svg, f, starts, secs, content, mark) {
  const events = eventsAt(starts, secs);
  setText('events', events.size ? Object.values(EVENTS).map(e => e[1] + ' ' + e[0].toLowerCase()).join('   ') : '');
  for (const [i, list] of events) {
    // One mark per torrent in its line's color; the gray ones share a mark.
    const x = f.l + f.bw * (i + .5), marks = new Map(list.map(({ kind, t }) => [kind + color(t.hash), { kind, ink: slots.has(t.hash) ? color(t.hash) : 'var(--ink2)' }]));
    const some = [...marks.values()].sort((a, b) => (a.ink === 'var(--ink2)') - (b.ink === 'var(--ink2)')).slice(0, 5);
    f.add('line', { x1: x, x2: x, y1: f.t, y2: f.t + f.ph, stroke: some[0].ink, opacity: some[0].ink === 'var(--ink2)' ? .25 : .5 });
    const label = f.add('text', { x, y: 13, 'text-anchor': 'middle' });
    for (const { kind, ink } of some) { const m = document.createElementNS(NS, 'tspan'); m.style.fill = ink; m.textContent = EVENTS[kind][1]; label.append(m) }
  }
  const show = (cx, cy) => {
    const box = svg.getBoundingClientRect(), i = Math.floor((cx - box.left - f.l) / f.bw), tip = $('tip');
    if (i < 0 || i >= f.n) return hide();
    const { head = [], rows } = content(i, cy - box.top);
    mark(i);
    const next = starts[i + 1] || (rates() ? starts[i] + secs : data.end);
    tip.replaceChildren(el('div', { className: 'muted' }, when(starts[i], next, true)), ...head,
      ...(rows.length ? rows : [{ name: 'No reading', val: '' }]).map(r => el('div', { className: r.near ? 'near' : '' }, r.color ? swatch(r.color) : '', el('span', { className: 'nm' }, r.name), el('em', {}, r.val))),
      ...(events.get(i) || []).slice(0, 8).map(({ kind, t }) => el('div', { className: 'event' }, el('b', { style: `color:${slots.has(t.hash) ? color(t.hash) : 'var(--ink2)'}` }, EVENTS[kind][1]), el('b', {}, EVENTS[kind][0]), el('span', { className: 'nm' }, t.name))));
    placeTip(cx, cy);
  };
  const hide = () => { mark(null); $('tip').style.display = 'none' };
  // Dragging across a chart zooms into that stretch of time.
  const at = cx => Math.max(0, Math.min(f.n, (cx - svg.getBoundingClientRect().left - f.l) / f.bw));
  svg.onpointerdown = e => {
    if (e.button || at(e.clientX) <= 0 && e.offsetX < f.l - 4) return;
    drag = { from: at(e.clientX), x: e.clientX, box: f.add('rect', { y: f.t, height: f.ph, width: 0, fill: 'var(--strong)', opacity: .16 }) };
    svg.setPointerCapture(e.pointerId);
  };
  svg.onpointerup = e => {
    if (!drag) return;
    const a = Math.floor(Math.min(drag.from, at(e.clientX))), b = Math.ceil(Math.max(drag.from, at(e.clientX))), far = Math.abs(e.clientX - drag.x) > 6;
    drag.box.remove(); drag = null;
    if (far && b > a) { hover = null; hide(); zoomTo(starts[a], b < f.n ? starts[b] : Math.min(starts[f.n - 1] + (secs || Infinity), Math.ceil(data.end))) }
  };
  svg.onpointercancel = () => { if (drag) { drag.box.remove(); drag = null } };
  svg.onpointermove = e => {
    if (drag) {
      const a = Math.min(drag.from, at(e.clientX)), b = Math.max(drag.from, at(e.clientX));
      drag.box.setAttribute('x', f.l + a * f.bw); drag.box.setAttribute('width', (b - a) * f.bw);
    }
    hover = { svg, x: e.clientX, y: e.clientY }; show(e.clientX, e.clientY);
  };
  svg.onpointerleave = () => { hover = null; hide() };
  if (hover && hover.svg === svg) show(hover.x, hover.y);
}

function lineChart(svg, { list, starts, secs }, fmt, opts) {
  const gray = list.filter(s => s.slot === 99).sort((a, b) => Math.max(...b.vals) - Math.max(...a.vals)).slice(0, MAX_GRAY);
  const bold = list.filter(s => s.slot !== 99), lines = [...gray, ...bold];
  const f = frame(svg, starts, lines.flatMap(s => s.vals), fmt, opts), { l, t, ph, bw, add, y } = f, x = i => l + bw * (i + .5);
  const rule = add('line', { y1: t, y2: t + ph, stroke: 'var(--ink2)', visibility: 'hidden' });
  for (const s of lines) {
    let d = '', open = false;
    s.vals.forEach((v, i) => { if (v == null) { open = false; return } d += (open ? 'L' : 'M') + x(i).toFixed(1) + ',' + y(v).toFixed(1); open = true });
    s.path = add('path', { d, fill: 'none', stroke: s.color, 'stroke-width': s.slot === 99 ? 1 : 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' });
  }
  for (const s of bold) {
    const k = s.vals.findLastIndex(v => v != null);
    if (k >= 0) add('circle', { cx: x(k), cy: y(s.vals[k]), r: 3.5, fill: s.color, stroke: 'var(--card)', 'stroke-width': 1.5 });
  }
  let lit = null;
  const unlight = () => { if (lit) { lit.path.setAttribute('stroke-width', lit.slot === 99 ? 1 : 2); if (lit.slot === 99) lit.path.setAttribute('stroke', lit.color); lit = null } };
  onHover(svg, f, starts, secs, (i, py) => {
    unlight();
    let gap = 14;
    for (const s of lines) if (s.vals[i] != null) { const g = Math.abs(y(s.vals[i]) - py); if (g < gap) { gap = g; lit = s } }
    if (lit) { lit.path.setAttribute('stroke-width', 3); if (lit.slot === 99) lit.path.setAttribute('stroke', 'var(--ink2)') }
    const rows = bold.filter(s => s.vals[i] != null);
    if (lit && lit.slot === 99) rows.push(lit);
    return { rows: rows.sort((a, b) => b.vals[i] - a.vals[i]).map(s => ({ color: s.color, name: s.name, val: fmt(s.vals[i]), near: s === lit })) };
  }, i => {
    if (i == null) { unlight(); return rule.setAttribute('visibility', 'hidden') }
    rule.setAttribute('visibility', 'visible'); rule.setAttribute('x1', x(i)); rule.setAttribute('x2', x(i));
  });
}

function barChart(svg, { list, starts, secs }, fmt, opts) {
  const tot = starts.map((_, i) => list.reduce((a, s) => a + (s.vals[i] || 0), 0));
  const f = frame(svg, starts, tot, fmt, opts), { n, l, t, ph, bw, add, y } = f;
  const gap = bw > 8 ? 2 : bw > 3 ? 1 : 0, w = Math.min(bw - gap, 36);
  const band = add('rect', { y: t, height: ph, width: bw, fill: 'var(--hover)', visibility: 'hidden' });
  const shapes = new Map(list.map(s => [s, ''])); // one shape per torrent, since there can be 2,000 bars
  for (let i = 0; i < n; i++) {
    let acc = 0; const x = l + bw * i + (bw - w) / 2, seen = list.filter(s => s.vals[i] > 0);
    seen.forEach((s, k) => {
      const y0 = y(acc); acc += s.vals[i]; const last = k === seen.length - 1;
      let h = y0 - y(acc); if (!last && h > 5) h -= bw > 8 ? 2 : 1;
      const top = y0 - h, q = last ? Math.min(3, w / 2, h) : 0;
      if (h > .2) shapes.set(s, shapes.get(s) + `M${x},${y0}V${top + q}Q${x},${top} ${x + q},${top}H${x + w - q}Q${x + w},${top} ${x + w},${top + q}V${y0}Z`);
    });
  }
  for (const [s, d] of shapes) if (d) add('path', { fill: s.color, d });
  onHover(svg, f, starts, secs, i => ({
    head: [el('div', { style: 'margin:2px 0 4px' }, el('b', {}, fmt(tot[i])), el('span', { className: 'muted' }, 'total'))],
    rows: list.filter(s => s.vals[i] > 0).sort((a, b) => b.vals[i] - a.vals[i]).map(s => ({ color: s.color, name: s.name, val: fmt(s.vals[i]) })),
  }), i => { band.setAttribute('visibility', i == null ? 'hidden' : 'visible'); if (i != null) band.setAttribute('x', l + bw * i) });
}

function drawLevels(svg, key, fmt, opts) { // measures with a value at each moment, rather than an amount per bar
  const list = data.torrents.filter(t => slots.has(t.hash) || !picks.size).filter(t => t[key].some(v => v != null))
    .map(t => ({ name: t.name, slot: slots.get(t.hash) || 99, color: color(t.hash), vals: t[key] })).sort((a, b) => a.slot - b.slot);
  lineChart(svg, { list, starts: data.starts, secs: data.step || 0 }, fmt, opts);
}

// Every chart the page can show. `rank` picks which torrents get a color on it.
// Log scale is for lines only: in stacked bars it would make the pieces' sizes meaningless.
const moved = (svg, k, fmt, opts = {}) => chartStyle() === 'bar' ? barChart(svg, series(k, 'bar', view.detail === 'auto' ? 180 : Infinity), fmt, opts)
  : lineChart(svg, series(k, 'line', 180), fmt, { ...opts, log: logOn(k), floor: opts.binary && rates() ? 1024 : undefined });
const amount = () => rates() ? speed : bytes;
const during = () => !view.last ? 'in this window' : view.last === 'live' ? 'in 30 min' : 'in ' + RANGES.find(r => r[0] === view.last)[1];
const per = what => rates() ? `${during()}, drawn ${what}` : UNIT[data.unit];
// How tall a torrent gets on a chart: its peak where speeds are drawn, its total otherwise.
const height = (t, k) => !t[k] ? 0 : rates() ? Math.max(...t[k]) : sum(t[k]);
const everyone = () => !picks.size && data.torrents.length === all.length;
const CHARTS = {
  up: { name: 'Upload', log: 'lines', rank: t => height(t, 'up'), draw: svg => moved(svg, 'up', amount(), { binary: true }),
    total: use => bytes(sum(use.map(t => t.rUp))), note: () => per('as speed') },
  down: { name: 'Download', log: 'lines', rank: t => height(t, 'down'), draw: svg => moved(svg, 'down', amount(), { binary: true }),
    total: use => bytes(sum(use.map(t => t.rDown))), note: () => per('as speed') },
  gain: { name: 'Ratio gained', log: 'lines', rank: t => height(t, 'gain'), draw: svg => moved(svg, 'gain', num),
    total: use => '+' + num(sum(use.map(t => t.rGain))), note: () => per('per minute') },
  level: { name: 'Ratio', log: true, rank: t => t.ratio, draw: svg => drawLevels(svg, 'level', num, { log: logOn('level') }),
    note: () => 'uploaded \u00f7 size, so 1 = one full copy' },
  total: { name: 'Total upload', log: true, rank: t => t.life, draw: svg => drawLevels(svg, 'total', bytes, { log: logOn('total'), binary: true }),
    total: use => bytes(sum(use.map(t => Math.max(0, t.life))) + (everyone() ? data.goneUp || 0 : 0)), note: () => 'all-time, including torrents you have deleted since recording began' },
  peers: { name: 'Downloaders', log: true, rank: t => t.nowPeers, draw: svg => drawLevels(svg, 'peers', count, { log: logOn('peers'), whole: true }),
    note: () => 'people without the full copy, as reported by the tracker' },
  seeds: { name: 'Seeders', log: true, rank: t => t.nowSeeds, draw: svg => drawLevels(svg, 'seeds', count, { log: logOn('seeds'), whole: true }),
    note: () => 'people with the full copy, as reported by the tracker' },
};
function makeCard(k) {
  const c = CHARTS[k], svg = document.createElementNS(NS, 'svg'), total = el('b'), note = el('span', { className: 'muted' });
  svg.id = 'c-' + k; svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', c.name + ' over time; values are in the table');
  const head = el('div', { className: 'head' }, el('h2', {}, c.name), total, note, el('span', { className: 'grow' }));
  const check = c.log && el('label', { className: 'check' }, el('input', { type: 'checkbox', checked: logOn(k), onchange(e) { save('log-' + k, e.target.checked ? '1' : '0'); drawCharts() } }), ' Log scale');
  if (check) head.append(check);
  return c.card = { box: el('section', { className: 'card' }, head, svg), svg, total, note, check };
}
function drawCharts() {
  const use = picks.size ? data.torrents.filter(t => picks.has(t.hash)) : data.torrents, list = shown();
  const boxes = list.map(k => (CHARTS[k].card || makeCard(k)).box), area = $('charts');
  if (boxes.length !== area.children.length || boxes.some((b, i) => area.children[i] !== b)) area.replaceChildren(...boxes);
  for (const k of list) {
    const c = CHARTS[k], total = c.total ? c.total(use) : '', note = c.note();
    if (c.card.total.textContent !== total) c.card.total.textContent = total;
    if (c.card.note.textContent !== note) c.card.note.textContent = note;
    if (c.log === 'lines') c.card.check.hidden = chartStyle() === 'bar';
    c.draw(c.card.svg);
  }
}
function toggleChart(k) {
  const now = shown(), next = now.includes(k) ? now.filter(x => x !== k) : [...now, k];
  if (next.length) { save(key('charts'), next.join()); redraw() }
}

// ------------------------------------------------------------------ table

const COLS = [['name', 'Name'], ['trend', 'Upload trend'], ['size', 'Size'], ['ratio', 'Ratio'], ['rGain', 'Gained'], ['rUp', 'Uploaded'], ['rDown', 'Downloaded'], ['life', 'All-time up'], ['nowPeers', 'Downloaders'], ['nowSeeds', 'Seeders']];
const CELL = { size: bytes, ratio: num, rGain: v => '+' + num(v), rUp: bytes, rDown: bytes, life: bytes, nowPeers: count, nowSeeds: count };
const rows = new Map(); // rows are kept and updated in place, so clicks and focus survive a refresh

function makeRow(hash) {
  const box = el('input', { type: 'checkbox' }), sw = swatch('transparent'), name = el('span', { className: 'nm' }), gone = el('span', { className: 'muted' });
  const svg = document.createElementNS(NS, 'svg'), path = document.createElementNS(NS, 'path');
  svg.setAttribute('viewBox', '0 0 114 22'); svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('fill', 'none'); path.setAttribute('stroke-width', '1.5'); path.setAttribute('stroke-linejoin', 'round'); svg.append(path);
  const cells = COLS.slice(2).map(() => el('td'));
  const tr = el('tr', {}, el('td', {}, el('div', { className: 'cell' }, box, sw, name, gone)), el('td', {}, svg), ...cells);
  tr.dataset.hash = hash;
  return { tr, box, sw, name, gone, path, cells };
}
function trend(a) {
  if (!a || !a.some(v => v)) return '';
  const n = 38, k = a.length / n, pts = k > 1 ? Array.from({ length: n }, (_, i) => sum(a.slice(Math.floor(i * a.length / n), Math.floor((i + 1) * a.length / n)))) : a;
  const max = Math.max(...pts);
  return pts.map((v, i) => (i ? 'L' : 'M') + (1 + i / Math.max(1, pts.length - 1) * 112).toFixed(1) + ',' + (20 - v / max * 18).toFixed(1)).join('');
}

// Column widths in pixels. Name fills whatever is left until you give it a width of its own.
const WIDTHS = { name: 0, trend: 134, size: 92, ratio: 80, rGain: 92, rUp: 104, rDown: 116, life: 110, nowPeers: 118, nowSeeds: 90 }, MIN_WIDTH = 48;
let widths = {};
try { widths = JSON.parse(saved('columns', '{}')) || {} } catch {}
const widthOf = k => widths[k] || WIDTHS[k];
function sizeColumns() {
  const others = sum(COLS.slice(1).map(([k]) => widthOf(k))), name = widths.name || Math.max(220, $('legend').clientWidth - 32 - others);
  if (!$('cg').children.length) $('cg').append(...COLS.map(() => el('col')));
  COLS.forEach(([k], i) => $('cg').children[i].style.width = (k === 'name' ? name : widthOf(k)) + 'px');
  $('list').style.width = name + others + 'px';
  $('resetCols').hidden = !Object.keys(widths).length;
}
function setWidth(k, px) { widths[k] = Math.round(Math.max(MIN_WIDTH, Math.min(2000, px))); sizeColumns() }
const keepWidths = () => save('columns', JSON.stringify(widths));
function fitColumn(k, i) { // as wide as its longest entry
  const pen = document.createElement('canvas').getContext('2d'), look = getComputedStyle($('list'));
  pen.font = `600 ${look.fontSize} ${look.fontFamily}`;
  const cells = k === 'trend' ? [] : [...$('tb').children].map(tr => tr.children[i].textContent);
  const label = pen.measureText(COLS[i][1] + ' \u2193').width + 28;
  setWidth(k, Math.max(label, k === 'trend' ? 134 : 0, ...cells.map(c => pen.measureText(c).width + (k === 'name' ? 78 : 20)))); keepWidths();
}
function makeHeader() {
  $('th').replaceChildren(...COLS.map(([k, label], i) => {
    const grip = el('span', { className: 'grip', tabIndex: 0, title: 'Drag to resize, double-click to fit' });
    grip.setAttribute('role', 'separator'); grip.ariaLabel = `Resize ${label}`;
    grip.onpointerdown = e => { e.preventDefault(); grip.setPointerCapture(e.pointerId); grip.classList.add('on'); grip.from = e.clientX - grip.getBoundingClientRect().right; grip.moving = true };
    grip.onpointermove = e => {
      // The section grows from its center, so adjust until the edge is back under the pointer.
      for (let n = 0; grip.moving && n < 8; n++) {
        const off = e.clientX - grip.from - grip.getBoundingClientRect().right;
        if (Math.abs(off) < 1) break;
        setWidth(k, $('th').children[i].offsetWidth + off);
      }
    };
    grip.onpointerup = grip.onpointercancel = () => { if (grip.moving) keepWidths(); grip.moving = false; grip.classList.remove('on') };
    grip.ondblclick = () => fitColumn(k, i);
    grip.onkeydown = e => { const d = { ArrowLeft: -16, ArrowRight: 16 }[e.key]; if (d) { e.preventDefault(); setWidth(k, $('th').children[i].offsetWidth + d); keepWidths() } else if (e.key === 'Enter') fitColumn(k, i) };
    const head = k === 'trend' ? el('span', { className: 'muted', style: 'font-weight:600' }, label)
      : el('button', { onclick() { sortDir = sortKey === k ? -sortDir : k === 'name' ? 1 : -1; sortKey = k; drawTable(true) } }, label);
    return el('th', {}, head, grip);
  }));
  sizeColumns();
}
function drawTable(reorder) {
  if (!$('th').children.length) makeHeader();
  COLS.forEach(([k, label], i) => {
    const th = $('th').children[i], text = label + (sortKey === k ? (sortDir < 0 ? ' \u2193' : ' \u2191') : '');
    if (th.firstChild.textContent !== text) th.firstChild.textContent = text;
    th.ariaSort = sortKey === k ? (sortDir < 0 ? 'descending' : 'ascending') : null;
  });
  const q = $('q').value.toLowerCase(), list = data.torrents.filter(t => t.name.toLowerCase().includes(q)), body = $('tb');
  for (const t of list) {
    if (!rows.has(t.hash)) rows.set(t.hash, makeRow(t.hash));
    const r = rows.get(t.hash), put = (e, v) => { if (e.textContent !== v) e.textContent = v };
    put(r.name, t.name); r.tr.title = t.name; put(r.gone, t.removed ? 'removed' : '');
    r.box.checked = picks.has(t.hash); r.box.ariaLabel = 'Compare ' + t.name;
    r.box.disabled = !picks.has(t.hash) && picks.size >= MAX_COLORS;
    r.tr.className = picks.has(t.hash) ? 'on' : '';
    r.sw.style.background = slots.has(t.hash) ? color(t.hash) : 'transparent';
    r.path.setAttribute('d', trend(t.up)); r.path.setAttribute('stroke', slots.has(t.hash) ? color(t.hash) : 'var(--ink2)');
    COLS.slice(2).forEach(([k], i) => put(r.cells[i], t[k] > 0 || t[k] === 0 && k.startsWith('now') ? CELL[k](t[k]) : '\u2013'));
  }
  list.sort((a, b) => sortDir * (sortKey === 'name' ? a.name.localeCompare(b.name) : a[sortKey] - b[sortKey]) || a.name.localeCompare(b.name));
  // Don't shuffle rows under the pointer during live updates.
  const want = list.map(t => rows.get(t.hash).tr), same = want.length === body.children.length && new Set(want).size === new Set([...want, ...body.children]).size;
  if (!reorder && same && body.matches(':hover')) return;
  if (!same || want.some((tr, i) => body.children[i] !== tr)) {
    const focus = document.activeElement; body.replaceChildren(...want);
    if (focus && body.contains(focus)) focus.focus({ preventScroll: true });
  }
}

// ------------------------------------------------------------------- page

function drawSummary(s) {
  setText('sRatio', s.ratio == null ? '\u2013' : num(s.ratio)); setText('sCount', s.count + (s.count === 1 ? ' torrent' : ' torrents'));
  setText('sUp', bytes(s.upToday)); setText('sUpNow', speed(s.upNow) + ' now');
  setText('sDown', bytes(s.downToday)); setText('sDownNow', speed(s.downNow) + ' now');
  setText('sActive', String(s.active));
  setText('sGain', s.gainer ? '+' + num(s.gainer.gain) : '\u2013'); setText('sGainName', s.gainer ? cleanName(s.gainer.name) : 'nothing yet');
  $('sGainName').title = s.gainer ? s.gainer.name : '';
  const [up, down] = s.allTime || [0, 0];
  setText('sAll', s.allTime ? bytes(up) : '\u2013');
  setText('sAllNote', s.allTime ? (down ? `ratio ${num(up / down)}, ` : '') + 'with deleted' : 'not known yet');
  $('sAllNote').title = s.allTime ? `${bytes(up)} up and ${bytes(down)} down, counted by qBittorrent. This ratio is upload \u00f7 download.` : '';
  const b = s.backup || {}, days = Math.floor((Date.now() / 1000 - (b.last || b.since)) / 86400);
  const late = b.folder && days >= 3;
  const bad = b.problem, lines = [];
  if (bad?.lost) lines.push(el('b', {}, `Some history is missing compared with the backup “${bad.good}”.`), `Missing: ${bad.lost.join('; ')}.`,
    'No old backups will be deleted until this is sorted out.', el('span', {}, 'To go back to that backup: ', el('code', {}, 'py qbt_history.py --restore'), '. If you removed it on purpose: ', el('code', {}, 'py qbt_history.py --backup-accept')));
  else if (bad?.unreadable) lines.push(el('b', {}, 'Some backups could not be opened: ' + bad.unreadable.join(', ')), 'No old backups will be deleted until a backup compares cleanly.');
  if (late) lines.push((b.last ? `The last backup was ${days} days ago.` : `No backup has worked yet, after ${days} days of trying.`) + (b.error ? ' ' + b.error : ''));
  const said = JSON.stringify([bad, late, days, b.error]);
  if ($('warn').dataset.said !== said) { $('warn').dataset.said = said; $('warn').hidden = !lines.length; $('warn').replaceChildren(...lines.map(l => el('div', {}, l))) }
  backupNote = !b.folder ? ' No backups set up.' : b.last ? ' Last backup ' + new Date(b.last * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) + '.' : b.error ? ' Backup hasn\u2019t worked yet: ' + b.error : ' First backup is on its way.';
  const err = s.status.error; $('err').hidden = !err; setText('err', err || '');
  $('state').replaceChildren(el('i', { className: err ? 'dot off' : 'dot' }), err ? 'Not recording' : 'Recording');
}
function drawControls() {
  const seg = (id, items, current, pick) => {
    const box = $(id);
    if (!box.children.length) box.append(...items.map(([k, label]) => { const b = el('button', { onclick: () => pick(k) }, label); b.dataset.k = k; return b }));
    for (const b of box.children) b.ariaPressed = String(b.dataset.k === current);
  };
  seg('ranges', [...RANGES, ['custom', 'Custom\u2026']], view.last || 'custom', k => {
    if (k === 'custom') { picking = !picking; return drawWindow(picking) }
    save('view', k); go({ last: k, detail: 'auto' });
  });
  seg('details', DETAILS, view.detail, k => go({ ...view, detail: k }));
  drawWindow();
  seg('styles', [['line', 'Lines'], ['bar', 'Bars']], chartStyle(), k => { save(key('style'), k); draw() });
  const box = $('views'), order = chartOrder().join();
  if (box.dataset.order !== order) { box.dataset.order = order; box.replaceChildren(...chartOrder().map(k => { const b = el('button', { onclick: () => data && toggleChart(k) }, CHARTS[k].name); b.dataset.k = k; return b })) }
  for (const b of box.children) b.ariaPressed = String(shown().includes(b.dataset.k));
}
function drawLegend() {
  const names = new Map(data.torrents.map(t => [t.hash, t.name]));
  const now = [...slots].join() + picks.size + chartStyle() + data.torrents.length;
  if ($('legend').dataset.key === now) return;
  $('legend').dataset.key = now;
  const items = [...slots].sort((a, b) => a[1] - b[1]).map(([h]) => el('button', { title: names.get(h) + (picks.has(h) ? ' (click to remove)' : ' (click to compare)'), onclick() { toggle(h) } }, swatch(color(h)), el('span', {}, names.get(h))));
  if (picks.size) items.push(el('button', { className: 'clear', onclick() { picks.clear(); redraw() } }, 'Show all'));
  else if (data.torrents.length > slots.size) items.push(el('div', { className: 'muted' }, swatch('var(--other)'), el('span', {}, 'Everything else')));
  $('legend').replaceChildren(...items);
}
function draw(reorder) {
  drawControls(); drawLegend();
  drawCharts(); drawTable(reorder);
  if (data.dbBytes) dbBytes = data.dbBytes;
  setText('foot', 'Drag across any chart to zoom in. Your browser\u2019s Back button undoes it.' + (!data.began ? '' : ' Recording since ' + new Date(data.began * 1000).toLocaleString() + '.') + (dbBytes ? ' The database is ' + bytes(dbBytes) + '.' : '') + backupNote);
}

// The controls for which stretch of time to show, and how finely.
const two = n => String(n).padStart(2, '0');
const forInput = ts => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}` };
const span = () => view.last ? RANGES.find(r => r[0] === view.last)[2] : view.to - view.from;
function drawWindow(focus) {
  $('window').hidden = !!view.last && !picking;
  $('ranges').lastChild.ariaExpanded = String(!$('window').hidden);
  const now = Math.floor(Date.now() / 1000), to = view.to || now, from = view.from || (span() ? now - span() : data?.began || now - DAY), shown = from + ' ' + to;
  // Fill in the dates when the window changes, but never while they are being typed.
  if (view.last ? focus : $('window').dataset.shown !== shown) {
    $('window').dataset.shown = shown; $('from').value = forInput(from); $('to').value = forInput(Math.ceil(to / 60) * 60); setText('windowNote', '');
  }
  if (focus) $('from').focus();
  $('earlier').disabled = !span() || !!data?.began && from <= data.began;
  $('later').disabled = !!view.last;
  const cannot = data?.cannot || {}, auto = !data || view.detail !== 'auto' ? '' : rates() ? (data.step < 60 ? data.step + ' s' : '1 min') : AUTO[data.unit];
  for (const b of $('details').children) {
    const why = cannot[b.dataset.k];
    b.disabled = !!why;
    b.title = why === 'many' ? 'Too many points for this much time. Pick a shorter time range first.' : why === 'short' ? 'Longer than the time shown' : why === 'none'
      ? (data.readingsFrom ? '2-second readings began ' + new Date(data.readingsFrom * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'There are no 2-second readings yet') + '. Before that there are only 5-minute totals.' : '';
    if (b.dataset.k === 'auto') { const label = auto ? `Auto (${auto})` : 'Auto'; if (b.textContent !== label) b.textContent = label }
  }
}
function go(next, replace) {
  view = next; picking = false;
  if (!replace && '?' + asQuery(view) !== location.search) history.pushState(null, '', '?' + asQuery(view));
  load(true);
}
const zoomTo = (from, to) => go({ from, to: Math.max(to, from + 20), detail: 'auto' });
function step(way) { // one window earlier or later
  const now = Date.now() / 1000, long = span(), to = (view.to || Math.floor(now)) + way * long;
  if (to <= now - long / 10) return go({ from: to - long, to, detail: view.detail });
  // Caught up with the present: go back to following the clock, if there is a button for this length.
  const last = RANGES.find(r => r[2] === long);
  if (last) save('view', last[0]);
  go(last ? { last: last[0], detail: view.detail } : { from: Math.floor(now - long), to: Math.floor(now), detail: view.detail });
}
$('earlier').onclick = () => step(-1);
$('later').onclick = () => step(1);
$('window').onsubmit = e => {
  e.preventDefault();
  const from = new Date($('from').value) / 1000, to = new Date($('to').value) / 1000;
  const wrong = !from || !to ? 'Fill in both dates and times.' : to <= from ? 'The end needs to be after the start.' : from >= Date.now() / 1000 ? 'That hasn\u2019t happened yet.' : '';
  setText('windowNote', wrong);
  if (!wrong) go({ from, to, detail: 'auto' });
};
addEventListener('popstate', () => { view = fromAddress(); picking = false; hover = null; $('tip').style.display = 'none'; load(true) });

function redraw() { assignSlots(true); draw() }
function toggle(h) { if (picks.has(h)) picks.delete(h); else if (picks.size < MAX_COLORS) picks.add(h); redraw() }

async function load(fresh) {
  const me = ++seq;
  try {
    const d = await get('/api/view?' + asQuery(view));
    if (me !== seq || drag) return;
    data = d; all = d.torrents; view.detail = d.detail; // Auto, if that detail isn't available here
    all.forEach(derive);
    drawSummary(d.summary); applyFilter(); assignSlots(fresh); draw(fresh);
  } catch (e) { if (me === seq) offline(e) }
}
function offline(e) {
  if (!(e instanceof TypeError) && !/^\d+$/.test(e.message)) console.error(e);
  $('err').hidden = false; setText('err', 'The history script is not responding. Is it still running?');
  $('state').replaceChildren(el('i', { className: 'dot off' }), 'Disconnected');
}

$('tb').onclick = e => { const tr = e.target.closest('tr'); if (tr) toggle(tr.dataset.hash) };
$('size').onchange = e => { save('size', e.target.value); applyFilter(); redraw() };
$('cat').onchange = e => { cat = e.target.value === '*' ? null : e.target.value.slice(1); applyFilter(); redraw() };
$('q').oninput = () => data && drawTable(true);
addEventListener('resize', () => { if (data) { drawCharts(); sizeColumns() } });
$('resetCols').onclick = () => { widths = {}; keepWidths(); sizeColumns() };
document.addEventListener('visibilitychange', () => document.hidden || load());

history.replaceState(null, '', '?' + asQuery(view)); // so that Back returns to this view, not to the last one saved
drawControls(); load(true);
let ticks = 0;
setInterval(() => { // live redraws every 2 seconds; the other ranges once a minute; fixed windows stay put
  if (document.hidden) return;
  ticks++;
  if (drag) return;
  if (!data || view.last && (view.last === 'live' && rates() || ticks % 30 === 0)) load();
  else get('/api/summary').then(drawSummary, offline);
}, 2000);
