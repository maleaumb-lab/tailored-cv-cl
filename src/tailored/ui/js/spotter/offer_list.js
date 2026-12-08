// Job Spotter: the two views of the offers.
//   Table: sortable columns (score, title, company, place, stage, added). Only the rows in view
//          are drawn (a window over the list), so 2,000 offers scroll as fast as 20.
//   Cards: one card per offer, drawn 60 at a time with "Show more".
// Offer text is someone else's: it goes in through textContent only.

import { h } from '../dom.js';
import { formatNumber, language, t } from '../i18n.js';
import { placeText, scoreOf, SORT_KEYS, windowRange } from './spotter_logic.js';

export const ROW_HEIGHT = 44;
export const CARDS_PAGE = 60;

export function dayText(iso) {
  const date = new Date(String(iso || '').replace(/(\.\d{3})\d+/, '$1'));
  if (Number.isNaN(date.getTime())) return '';
  try {
    return date.toLocaleDateString(language() === 'fr' ? 'fr' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  } catch (ignored) {
    return date.toDateString();
  }
}

export function scoreBadge(offer) {
  const score = scoreOf(offer);
  const ai = typeof offer.ai_score === 'number';
  const level = score === null ? 'none' : score >= 70 ? 'high' : score >= 40 ? 'mid' : 'low';
  const label = score === null ? t('spotter.score.none') : t(ai ? 'spotter.score.ai_title' : 'spotter.score.quick_title', { score: formatNumber(score) });
  return h('span', { class: `sp-score is-${level}${ai ? ' is-ai' : ''}`, title: label, 'aria-label': label },
    score === null ? '–' : formatNumber(score));
}

const nameOf = (offer) => offer.title || offer.company || t('spotter.untitled');

function checkbox(offer, { isSelected, onToggle }) {
  return h('input', {
    type: 'checkbox', class: 'sp-check', 'aria-label': t('spotter.select_one', { name: nameOf(offer) }),
    props: { checked: isSelected(offer.id) },
    on: { change: (event) => onToggle(offer.id, event.target.checked) },
  });
}

// ---------- the table ----------

export function createTable({ onOpen, onToggle, isSelected, onSort, onSelectAll }) {
  let rows = [];
  let openId = null;
  let sort = { key: 'score', dir: 'desc' };
  let frame = 0;
  const scroller = h('div', { class: 'sp-table-wrap', role: 'region', tabindex: '0', 'aria-label': t('spotter.table.label') });
  const all = h('input', { type: 'checkbox', class: 'sp-check', 'aria-label': t('spotter.select_all'),
    on: { change: (event) => onSelectAll(event.target.checked) } });
  const head = h('tr', {}, h('th', { class: 'sp-col-check', scope: 'col' }, all));
  const headers = {};
  for (const key of SORT_KEYS) {
    const button = h('button', { type: 'button', class: 'sp-sort', text: t(`spotter.col.${key}`) });
    button.addEventListener('click', () => {
      const dir = sort.key === key ? (sort.dir === 'desc' ? 'asc' : 'desc') : (key === 'score' || key === 'added' ? 'desc' : 'asc');
      onSort({ key, dir });
    });
    headers[key] = h('th', { class: `sp-col-${key}`, scope: 'col' }, button);
    head.append(headers[key]);
  }
  const body = h('tbody');
  const table = h('table', { class: 'sp-table' }, h('thead', {}, head), body);
  scroller.append(table);

  function row(offer) {
    const open = h('button', { type: 'button', class: 'sp-open', text: nameOf(offer), title: nameOf(offer) });
    open.addEventListener('click', () => onOpen(offer.id));
    return h(
      'tr',
      { class: `sp-row${offer.id === openId ? ' is-open' : ''}${offer.stage === 'archived' ? ' is-archived' : ''}`, dataset: { id: offer.id } },
      h('td', { class: 'sp-col-check' }, checkbox(offer, { isSelected, onToggle })),
      h('td', { class: 'sp-col-score' }, scoreBadge(offer)),
      h('td', { class: 'sp-col-title' }, open),
      h('td', { class: 'sp-col-company', text: offer.company || '', title: offer.company || '' }),
      h('td', { class: 'sp-col-place', text: placeText(offer), title: placeText(offer) }),
      h('td', { class: 'sp-col-stage' }, h('span', { class: `sp-stage is-${offer.stage}`, text: t(`spotter.stage.${offer.stage}`) })),
      h('td', { class: 'sp-col-added', text: dayText(offer.created_at) })
    );
  }

  function spacer(height) {
    return h('tr', { class: 'sp-spacer', 'aria-hidden': 'true', style: `height:${height}px` }, h('td', { colspan: '7' }));
  }

  function draw() {
    frame = 0;
    const view = scroller.clientHeight || 600;
    const { start, end } = windowRange(scroller.scrollTop, view, ROW_HEIGHT, rows.length);
    const shown = rows.slice(start, end).map(row);
    body.replaceChildren(spacer(start * ROW_HEIGHT), ...shown, spacer(Math.max(0, rows.length - end) * ROW_HEIGHT));
    table.setAttribute('aria-rowcount', String(rows.length + 1));
  }

  scroller.addEventListener('scroll', () => {
    if (!frame) frame = requestAnimationFrame(draw);
  });

  function markSort() {
    for (const key of SORT_KEYS) {
      const th = headers[key];
      if (key === sort.key) th.setAttribute('aria-sort', sort.dir === 'asc' ? 'ascending' : 'descending');
      else th.removeAttribute('aria-sort');
    }
  }

  return {
    element: scroller,
    setRows(next, options = {}) {
      rows = next;
      if (options.sort) sort = options.sort;
      if ('openId' in options) openId = options.openId;
      if (options.top) scroller.scrollTop = 0;
      const selected = rows.filter((o) => isSelected(o.id)).length;
      all.checked = rows.length > 0 && selected === rows.length;
      all.indeterminate = selected > 0 && selected < rows.length;
      markSort();
      draw();
    },
    // Bring an offer's row into view (after the sheet closes, or a keyboard move).
    reveal(id) {
      const index = rows.findIndex((o) => o.id === id);
      if (index < 0) return;
      const top = index * ROW_HEIGHT;
      if (top < scroller.scrollTop || top > scroller.scrollTop + scroller.clientHeight - ROW_HEIGHT * 2) {
        scroller.scrollTop = Math.max(0, top - ROW_HEIGHT * 2);
      }
      draw();
    },
    drawnCount: () => body.querySelectorAll('tr.sp-row').length,
  };
}

// ---------- the cards ----------

export function createCards({ onOpen, onToggle, isSelected }) {
  let rows = [];
  let shown = CARDS_PAGE;
  let openId = null;
  const grid = h('div', { class: 'sp-cards', role: 'list' });
  const more = h('button', { type: 'button', class: 'btn sp-more' });
  const moreRow = h('div', { class: 'sp-more-row' }, more);
  const element = h('div', { class: 'sp-cards-wrap' }, grid, moreRow);

  function card(offer) {
    const open = h('button', { type: 'button', class: 'sp-card-title', text: nameOf(offer) });
    open.addEventListener('click', () => onOpen(offer.id));
    const meta = [offer.company, placeText(offer), offer.contract].filter(Boolean).join(' · ');
    return h(
      'article',
      { class: `card sp-card${offer.id === openId ? ' is-open' : ''}`, role: 'listitem', dataset: { id: offer.id } },
      h('div', { class: 'sp-card-head' }, checkbox(offer, { isSelected, onToggle }), scoreBadge(offer), open),
      meta ? h('p', { class: 'sp-card-meta', text: meta }) : null,
      offer.excerpt ? h('p', { class: 'sp-card-excerpt', text: offer.excerpt }) : null,
      h('div', { class: 'sp-card-foot' },
        h('span', { class: `sp-stage is-${offer.stage}`, text: t(`spotter.stage.${offer.stage}`) }),
        h('span', { class: 'sp-card-date', text: dayText(offer.created_at) }))
    );
  }

  function draw() {
    grid.replaceChildren(...rows.slice(0, shown).map(card));
    const left = rows.length - shown;
    moreRow.hidden = left <= 0;
    more.textContent = t('spotter.cards.more', { count: formatNumber(Math.min(CARDS_PAGE, Math.max(0, left))) });
  }

  more.addEventListener('click', () => {
    const before = shown;
    shown += CARDS_PAGE;
    grid.append(...rows.slice(before, shown).map(card));
    const left = rows.length - shown;
    moreRow.hidden = left <= 0;
    more.textContent = t('spotter.cards.more', { count: formatNumber(Math.min(CARDS_PAGE, Math.max(0, left))) });
  });

  return {
    element,
    setRows(next, options = {}) {
      rows = next;
      if ('openId' in options) openId = options.openId;
      if (options.top) shown = CARDS_PAGE;
      draw();
    },
    reveal() {},
    drawnCount: () => grid.children.length,
  };
}
