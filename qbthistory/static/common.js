// Shared by the charts page and the Insights page.

// ---- Settings you may want to change ----
const GiB = 1024 ** 3;
const SIZE_GROUPS = [ // smallest first; `under` is the upper limit
  { name: 'Under 2 GiB', under: 2 * GiB },
  { name: '2 to 20 GiB', under: 20 * GiB },
  { name: 'Over 20 GiB', under: Infinity },
];
// -----------------------------------------

const $ = id => document.getElementById(id);
const saved = (k, fallback) => { try { return localStorage.getItem(k) ?? fallback } catch { return fallback } };
const save = (k, v) => { try { localStorage.setItem(k, v) } catch {} };

const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e };
const sum = a => a ? a.reduce((x, y) => x + y, 0) : 0;
function bytes(b) {
  const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']; let i = 0;
  while (b >= 1024 && i < 5) { b /= 1024; i++ }
  return (i === 0 || b >= 100 ? b.toFixed(0) : b.toFixed(b >= 10 ? 1 : 2)) + ' ' + u[i];
}
const speed = b => bytes(b) + '/s';
const num = v => !v ? '0' : v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v >= .1 ? v.toFixed(2) : v >= .0001 ? String(+v.toPrecision(2)) : '<0.0001';
const count = v => Number.isInteger(v) ? v.toLocaleString() : String(+v.toFixed(1));
const swatch = c => { const s = el('i', { className: 'sw' }); s.style.background = c; return s };
const setText = (id, t) => { const e = $(id); if (e.textContent !== t) e.textContent = t };

// Some torrents are named with web codes in them, such as &amp; for &.
const cleanName = n => n.replace(/&(amp|lt|gt|quot|apos|#\d{1,6});/g, (all, c) => ({ amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" })[c] || String.fromCodePoint(Math.min(0x10ffff, +c.slice(1))));
const sizeGroup = t => t.size > 0 ? SIZE_GROUPS.findIndex(g => t.size < g.under) : -1;
function fillSizes(box, torrents) { // the size picker, with how many torrents are in each group
  const labels = ['All sizes', ...SIZE_GROUPS.map((g, i) => `${g.name} (${torrents.filter(t => sizeGroup(t) === i).length})`)];
  if (box.dataset.key !== labels.join()) {
    box.dataset.key = labels.join();
    box.replaceChildren(...labels.map((l, i) => new Option(l, i - 1)));
  }
  box.value = String(chosenSize());
}
const chosenSize = () => { const i = +saved('size', '-1'); return i < SIZE_GROUPS.length ? i : -1 };
const inSize = t => chosenSize() < 0 || sizeGroup(t) === chosenSize();

async function get(path) { const r = await fetch(path); if (!r.ok) throw Error(r.status); return r.json() }

function placeTip(x, y) {
  const tip = $('tip'); tip.style.display = 'block';
  tip.style.left = (x + 340 > innerWidth ? x - 336 : x + 16) + 'px';
  tip.style.top = Math.max(8, Math.min(y + 14, innerHeight - tip.offsetHeight - 8)) + 'px';
}
function themeButton() {
  const label = () => $('theme').textContent = document.documentElement.dataset.theme === 'dark' ? 'Light theme' : 'Dark theme';
  $('theme').onclick = () => { const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = t; save('theme', t); label() };
  label();
}
themeButton();
