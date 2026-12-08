// The day calendar of the Analytics view, in the style of a contribution graph: one square per
// day, weeks as columns starting on Monday, seven rows, the last 12 months ending today.
// Drawn as SVG through DOM APIs. Dates are calendar days ("2026-03-12"), computed in UTC so a
// change to or from summer time never doubles or skips a day. Colour comes from CSS
// (--cal-0 … --cal-4 in analytics.css): step 0 is an empty day, steps 1 to 4 the quartiles of
// the busiest day. Every cell has a text equivalent (a <title> and an aria-label).

import { h } from '../dom.js';
import { formatNumber, language, t } from '../i18n.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const DAY_MS = 86400000;
export const WEEKS = 53;
const LABEL_W = 30; // the weekday labels at the left
const TOP = 18; // the month labels above
const MIN_LABEL_GAP = 3; // columns between two month labels

// ---------- dates and words ----------

const parse = (iso) => Date.parse(`${iso}T00:00:00Z`);
const isoOf = (ms) => new Date(ms).toISOString().slice(0, 10);
export const addDays = (iso, n) => isoOf(parse(iso) + n * DAY_MS);
const weekdayOf = (iso) => (new Date(parse(iso)).getUTCDay() + 6) % 7; // Monday 0 … Sunday 6

// Day-month-year in English ("12 March 2026"), the French order in French.
function locale() {
  return language() === 'fr' ? 'fr' : 'en-GB';
}
function format(iso, options) {
  try {
    return new Intl.DateTimeFormat(locale(), { ...options, timeZone: 'UTC' }).format(new Date(parse(iso)));
  } catch (ignored) {
    return iso;
  }
}
export const longDate = (iso) => format(iso, { day: 'numeric', month: 'long', year: 'numeric' });
export const dayTitle = (iso) => format(iso, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
export const shortDate = (iso) => format(iso, { day: 'numeric', month: 'short' });
// 0 = Monday (1 January 2024 was a Monday)
export const weekdayName = (index, style = 'long') => format(addDays('2024-01-01', index), { weekday: style });
const monthName = (month) => format(`2024-${String(month + 1).padStart(2, '0')}-01`, { month: 'short' });

export function percent(ratio) {
  try {
    return new Intl.NumberFormat(language(), { style: 'percent', maximumFractionDigits: 0 }).format(ratio);
  } catch (ignored) {
    return `${Math.round(ratio * 100)}%`;
  }
}

// "3 documents on 12 March 2026", "No applications on …"
export function cellLabel(count, iso, measure) {
  const form = !count ? 'zero' : count === 1 ? 'one' : 'many';
  return t(`analytics.cell.${measure}_${form}`, { count: formatNumber(count || 0), date: longDate(iso) });
}

// ---------- pure parts (tested) ----------

// Every day from start (a Monday) to end, with its column (week) and row (weekday), and the
// month labels: over the column of each month's 1st, three columns apart at least, none on
// the last two columns (it would hang off the edge).
export function buildGrid(start, end) {
  const cells = [];
  const first = parse(start);
  const last = parse(end);
  const offset = weekdayOf(start);
  for (let ms = first, i = 0; ms <= last; ms += DAY_MS, i += 1) {
    const index = i + offset;
    cells.push({ date: isoOf(ms), col: Math.floor(index / 7), row: index % 7 });
  }
  const weeks = cells.length ? cells[cells.length - 1].col + 1 : 0;
  const firsts = cells
    .filter((c) => c.date.endsWith('-01') && c.col <= weeks - 2)
    .map((c) => ({ col: c.col, month: Number(c.date.slice(5, 7)) - 1, year: Number(c.date.slice(0, 4)) }));
  const candidates = [];
  if (cells.length && !cells[0].date.endsWith('-01') && (!firsts.length || firsts[0].col >= MIN_LABEL_GAP)) {
    candidates.push({ col: 0, month: Number(start.slice(5, 7)) - 1, year: Number(start.slice(0, 4)) });
  }
  const months = [];
  for (const label of candidates.concat(firsts)) {
    if (!months.length || label.col - months[months.length - 1].col >= MIN_LABEL_GAP) months.push(label);
  }
  return { cells, weeks, months };
}

// 0 for no activity, then 1 to 4: the quartiles of the busiest day.
export function stepOf(count, max) {
  if (!count || !max || count <= 0) return 0;
  return Math.max(1, Math.min(4, Math.ceil((4 * count) / max)));
}

// Sizes for a given width: about 11 px cells with 3 px gaps at the default window width,
// smaller cells (never a scroll bar) when the window is narrower.
export function layout(width) {
  const room = Math.max(0, Number(width) || 0) - LABEL_W;
  const step = Math.max(6, Math.min(14, Math.floor(room / WEEKS)));
  const gap = step >= 12 ? 3 : 2;
  const cell = step - gap;
  return { step, gap, cell, left: LABEL_W, top: TOP, width: LABEL_W + WEEKS * step - gap, height: TOP + 7 * step - gap };
}

// ---------- the element ----------

function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const key of Object.keys(attrs)) el.setAttribute(key, String(attrs[key]));
  for (const child of children) el.appendChild(child);
  return el;
}
function svgText(x, y, text, attrs = {}) {
  const el = svg('text', { x, y, ...attrs });
  el.textContent = text;
  return el;
}

// opts: { start, end, counts: {iso: n}, max, measure: 'documents'|'applications', selected,
//         onSelect(iso), width (px, before the element is placed) }
// Returns { element, select(iso), focusDay(iso) }.
export function renderCalendar(opts) {
  const grid = buildGrid(opts.start, opts.end);
  const counts = opts.counts || {};
  let selected = opts.selected || null;
  let active = selected && selected >= opts.start && selected <= opts.end ? selected : opts.end;
  let size = layout(opts.width || 800);

  const tip = h('div', { class: 'cal-tip', role: 'presentation', hidden: true });
  const frame = h('div', { class: 'cal-frame' });
  const legend = h(
    'div',
    { class: 'cal-legend', 'aria-hidden': 'true' },
    h('span', { text: t('analytics.legend.less') }),
    [0, 1, 2, 3, 4].map((step) => h('span', { class: 'cal-swatch', dataset: { step: String(step) } })),
    h('span', { text: t('analytics.legend.more') })
  );
  const element = h('div', { class: 'cal' }, frame, legend, tip);

  function cellEl(iso) {
    return frame.querySelector(`[data-date="${iso}"]`);
  }

  function draw() {
    const { step, cell, left, top, width, height } = size;
    const root = svg('svg', {
      class: 'cal-svg', width, height, viewBox: `0 0 ${width} ${height}`, role: 'grid',
      'aria-label': t('analytics.calendar.label'), focusable: 'false',
    });
    const months = svg('g', { class: 'cal-months', 'aria-hidden': 'true' });
    for (const m of grid.months) months.appendChild(svgText(left + m.col * step, top - 6, monthName(m.month)));
    const days = svg('g', { class: 'cal-weekdays', 'aria-hidden': 'true' });
    for (const row of [0, 2, 4]) days.appendChild(svgText(0, top + row * step + cell - 1, weekdayName(row, 'short')));
    root.append(months, days);
    const rows = [0, 1, 2, 3, 4, 5, 6].map((row) => svg('g', { role: 'row' }));
    for (const c of grid.cells) {
      const count = counts[c.date] || 0;
      const label = cellLabel(count, c.date, opts.measure);
      const title = document.createElementNS(SVG_NS, 'title'); // the hover text
      title.textContent = label;
      const rect = svg('rect', {
        class: c.date === selected ? 'cal-cell is-selected' : 'cal-cell',
        x: left + c.col * step, y: top + c.row * step, width: cell, height: cell, rx: cell >= 9 ? 2 : 1.5,
        role: 'gridcell', tabindex: c.date === active ? 0 : -1, 'aria-label': label,
        'aria-selected': c.date === selected ? 'true' : 'false',
        'data-date': c.date, 'data-step': stepOf(count, opts.max),
      }, title);
      rows[c.row].appendChild(rect);
    }
    root.append(...rows);
    const hadFocus = frame.contains(document.activeElement);
    frame.replaceChildren(root);
    if (hadFocus) focusDay(active);
  }

  function showTip(rect) {
    const box = rect.getBoundingClientRect();
    const host = element.getBoundingClientRect();
    tip.textContent = rect.getAttribute('aria-label');
    tip.hidden = false;
    const x = box.left - host.left + box.width / 2;
    tip.style.left = `${Math.max(0, Math.min(host.width - tip.offsetWidth, x - tip.offsetWidth / 2))}px`;
    tip.style.top = `${box.top - host.top - tip.offsetHeight - 6}px`;
  }

  function focusDay(iso) {
    const target = cellEl(iso);
    if (!target) return;
    const old = cellEl(active);
    if (old) old.setAttribute('tabindex', '-1');
    active = iso;
    target.setAttribute('tabindex', '0');
    target.focus();
  }

  function select(iso) {
    const old = selected && cellEl(selected);
    if (old) {
      old.classList.remove('is-selected');
      old.setAttribute('aria-selected', 'false');
    }
    selected = iso;
    const now = iso && cellEl(iso);
    if (now) {
      now.classList.add('is-selected');
      now.setAttribute('aria-selected', 'true');
    }
  }

  frame.addEventListener('keydown', (event) => {
    const cell = event.target.closest && event.target.closest('.cal-cell');
    if (!cell) return;
    const iso = cell.dataset.date;
    const moves = { ArrowRight: 7, ArrowLeft: -7, ArrowDown: 1, ArrowUp: -1 };
    let next = null;
    if (event.key in moves) next = addDays(iso, moves[event.key]);
    else if (event.key === 'Home') next = opts.start;
    else if (event.key === 'End') next = opts.end;
    else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      select(iso);
      if (opts.onSelect) opts.onSelect(iso);
      return;
    } else return;
    event.preventDefault();
    if (next >= opts.start && next <= opts.end) focusDay(next);
  });
  frame.addEventListener('click', (event) => {
    const cell = event.target.closest && event.target.closest('.cal-cell');
    if (!cell) return;
    focusDay(cell.dataset.date);
    select(cell.dataset.date);
    if (opts.onSelect) opts.onSelect(cell.dataset.date);
  });
  for (const type of ['pointerover', 'focusin']) {
    frame.addEventListener(type, (event) => {
      const cell = event.target.closest && event.target.closest('.cal-cell');
      if (cell) showTip(cell);
    });
  }
  frame.addEventListener('pointerleave', () => {
    if (!frame.contains(document.activeElement)) tip.hidden = true;
  });
  frame.addEventListener('focusout', (event) => {
    if (!frame.contains(event.relatedTarget)) tip.hidden = true;
  });

  // Redraw when the room changes enough to change the cell size (window resized).
  // The observer is let go of by destroy(), and by itself once the element has left the page
  // (a reload, another measure, another view): a removed element reports a size of 0.
  let observer = null;
  if (typeof ResizeObserver === 'function') {
    observer = new ResizeObserver(() => {
      if (!element.isConnected) {
        observer.disconnect();
        return;
      }
      const width = element.clientWidth;
      if (!width) return;
      const next = layout(width);
      if (next.step !== size.step) {
        size = next;
        draw();
      }
    });
    observer.observe(element);
  }

  draw();
  return {
    element, select, focusDay,
    destroy() {
      if (observer) observer.disconnect();
    },
  };
}
