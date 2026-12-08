// The Analytics view: four totals, the day calendar with its two measures and the list behind
// the chosen day, the top 5 industries and roles of the last 100 applications sent, a row of
// smaller figures, and the recent applications with their status. Everything is computed in
// Python (analytics.py) in one call and drawn here with plain DOM and SVG, no chart library.
// Copper marks only the selected day and the leading bar of each ranking.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, formatNumber, t } from '../i18n.js';
import { confirmModal, openApplicationForm, STATUSES } from './application_form.js';
import { dayTitle, longDate, percent, renderCalendar, shortDate, weekdayName } from './calendar.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const TABLE_FIRST = 10;
const TABLE_MORE = 25;

// What the view remembers while the app runs, for one profile at a time.
const FRESH = { measure: 'documents', selected: null, shown: TABLE_FIRST };
const memory = { profileId: null, ...FRESH };

const plural = (n, key) => t(n === 1 ? `${key}_one` : `${key}_many`, { count: formatNumber(n) });
const nameOf = (app) => [app.company, app.role].filter(Boolean).join(' · ') || t('data.log.application_unnamed');

function card(className, titleText, ...content) {
  return h('section', { class: `card an-card ${className}` }, titleText ? h('h2', { class: 'an-card-title', text: titleText }) : null, ...content);
}
const quiet = (text) => h('p', { class: 'an-empty', text });

// ---------- totals ----------

function totalsRow(totals) {
  const tile = (key, value) => h('div', { class: 'card an-total' },
    h('span', { class: 'total-value', text: formatNumber(value || 0) }),
    h('span', { class: 'total-label', text: t(`analytics.totals.${key}`) }));
  return h('div', { class: 'an-totals', role: 'group', 'aria-label': t('analytics.totals.label') },
    ['week', 'month', 'all_time', 'documents'].map((key) => tile(key, totals[key])));
}

// ---------- the calendar ----------

function calendarCard(data, env) {
  const cal = data.calendar;
  const box = h('div', { class: 'an-cal-box' });
  const summary = h('p', { class: 'an-cal-summary' });
  const empty = h('p', { class: 'an-empty an-cal-empty' });
  const dayPanel = h('div', { class: 'an-day', 'aria-live': 'polite' });
  let current = null;

  const name = 'an-measure';
  const switcher = h('div', { class: 'segmented an-seg', role: 'radiogroup', 'aria-label': t('analytics.measure.label') });
  for (const measure of ['documents', 'applications']) {
    const id = `${name}-${measure}`;
    switcher.append(
      h('input', { type: 'radio', name, id, value: measure, props: { checked: measure === memory.measure },
        on: { change: () => { memory.measure = measure; draw(); showDay(); } } }),
      h('label', { for: id, text: t(`analytics.measure.${measure}`) }));
  }

  function draw() {
    const measure = memory.measure;
    const counts = cal[measure] || {};
    const total = Object.values(counts).reduce((s, n) => s + n, 0);
    summary.textContent = total ? plural(total, `analytics.calendar.total_${measure}`) : '';
    empty.textContent = total ? '' : t(`analytics.calendar.empty_${measure}`);
    empty.hidden = Boolean(total);
    if (current) current.destroy(); // the old calendar's observer goes with it
    current = renderCalendar({
      start: cal.start, end: cal.end, counts, max: cal[`max_${measure}`], measure, selected: memory.selected,
      width: env.width || box.clientWidth || 800,
      onSelect: (iso) => { memory.selected = iso; showDay(); },
    });
    box.replaceChildren(current.element);
  }

  async function showDay() {
    const iso = memory.selected;
    if (!iso) {
      dayPanel.replaceChildren(quiet(t('analytics.day.prompt')));
      return;
    }
    const measure = memory.measure;
    const count = (cal[measure] || {})[iso] || 0;
    const head = h('h3', { class: 'an-day-title' }, h('span', { text: capitalised(dayTitle(iso)) }),
      count ? h('span', { class: 'an-day-count', text: plural(count, `analytics.day.count_${measure}`) }) : null);
    dayPanel.replaceChildren(head, h('div', { class: 'data-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
    let rows;
    try {
      rows = await call('analytics_day', iso, measure);
    } catch (exc) {
      if (memory.selected === iso && memory.measure === measure) dayPanel.replaceChildren(head, quiet(errorText(exc)));
      return;
    }
    if (memory.selected !== iso || memory.measure !== measure) return; // another day was chosen meanwhile
    if (!rows.length) {
      dayPanel.replaceChildren(head, quiet(t(`analytics.day.none_${measure}`)));
      return;
    }
    const list = h('ul', { class: 'an-day-list' }, rows.map((row) => (measure === 'documents' ? documentItem(row, env) : applicationItem(row))));
    dayPanel.replaceChildren(head, list);
  }

  const node = card('an-cal-card', null,
    h('header', { class: 'an-cal-head' },
      h('div', {}, h('h2', { class: 'an-card-title', text: t('analytics.calendar.title') }), summary),
      switcher),
    empty, box, dayPanel);
  draw();
  showDay();
  return node;
}

function documentItem(row, env) {
  const actions = row.actions.map((a) => t(`analytics.day.action.${a}`)).join(', ');
  const title = row.title || t('analytics.day.untitled');
  const open = (row.kind === 'resume' || row.kind === 'letter') && !row.removed
    ? h('button', { type: 'button', class: 'btn btn-small', text: t('analytics.open'), on: { click: () => env.go(row.kind === 'letter' ? 'letter_editor' : 'resume_editor', { documentId: row.document_id }) } })
    : null;
  return h('li', { class: 'an-day-item' },
    h('div', { class: 'an-day-main' },
      h('span', { class: 'an-day-name', text: title }),
      h('span', { class: 'an-day-meta', text: row.removed ? `${actions} · ${t('analytics.day.removed')}` : actions })),
    open);
}

function applicationItem(row) {
  return h('li', { class: 'an-day-item' },
    h('div', { class: 'an-day-main' },
      h('span', { class: 'an-day-name', text: nameOf(row) }),
      h('span', { class: 'an-day-meta', text: [row.industry, t(`analytics.status.${row.status}`)].filter(Boolean).join(' · ') })));
}

// ---------- rankings ----------

// Horizontal bars: label, bar, count and share. Every bar as long as the first is a leader
// (copper); ties have the same length.
export function rankingBars(ranking, size) {
  const items = (ranking && ranking.items) || [];
  const notSet = (ranking && ranking.not_set) || 0;
  if (!items.length) return h('div', { class: 'rank' }, quiet(t(notSet ? 'analytics.rank.all_unset' : 'analytics.rank.empty')));
  const top = items[0].count;
  const rows = items.map((item) => {
    const width = `${Math.round((item.count / top) * 1000) / 10}%`;
    const value = `${formatNumber(item.count)} · ${percent(item.share)}`;
    return h('li', { class: item.count === top ? 'rank-row is-lead' : 'rank-row', 'aria-label': `${item.label}: ${value}` },
      h('div', { class: 'rank-line' }, h('span', { class: 'rank-label', text: item.label, title: item.label }), h('span', { class: 'rank-value', text: value })),
      h('div', { class: 'rank-track', 'aria-hidden': 'true' }, h('div', { class: 'rank-fill', props: { style: `width: ${width}` } })));
  });
  return h('div', { class: 'rank' },
    h('ol', { class: 'rank-list' }, rows),
    notSet ? h('p', { class: 'rank-unset', text: t('analytics.not_set', { count: formatNumber(notSet) }) }) : null);
}

function basedOn(size) {
  return size ? h('p', { class: 'an-lead', text: plural(size, 'analytics.based_on') }) : null;
}

function rankingCard(titleKey, ranking, size) {
  return card('an-rank-card', t(titleKey), basedOn(size), rankingBars(ranking, size));
}

// ---------- smaller figures ----------

function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const key of Object.keys(attrs)) el.setAttribute(key, String(attrs[key]));
  for (const child of children) el.appendChild(child);
  return el;
}
function svgText(text, attrs) {
  const el = svg('text', attrs);
  el.textContent = text;
  return el;
}

function weeklyCard(weekly) {
  const total = weekly.reduce((s, w) => s + w.count, 0);
  if (!total) return card('weekly-card', t('analytics.weekly.title'), quiet(t('analytics.weekly.empty')));
  const W = 264;
  const H = 120;
  const base = H - 18;
  const top = 16;
  const gap = 4;
  const bar = (W - gap * (weekly.length - 1)) / weekly.length;
  const max = Math.max(...weekly.map((w) => w.count));
  const counts = weekly.map((w) => formatNumber(w.count)).join(', ');
  const chart = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'weekly-svg', role: 'img', 'aria-label': t('analytics.weekly.aria', { counts }) });
  weekly.forEach((w, i) => {
    const x = i * (bar + gap);
    const height = w.count ? Math.max(2, ((base - top) * w.count) / max) : 0;
    const label = t('analytics.weekly.bar', { date: shortDate(w.week_start), count: formatNumber(w.count) });
    const title = svg('title', {});
    title.textContent = label;
    chart.appendChild(svg('g', { class: 'weekly-bar' },
      svg('rect', { class: 'weekly-hit', x, y: top, width: bar, height: base - top }),
      svg('rect', { class: 'weekly-fill', x, y: base - height, width: bar, height, rx: 2 }),
      title));
    if (w.count && (w.count === max || i === weekly.length - 1)) {
      chart.appendChild(svgText(formatNumber(w.count), { x: x + bar / 2, y: base - height - 4, class: 'weekly-value', 'text-anchor': 'middle' }));
    }
  });
  chart.appendChild(svg('line', { x1: 0, x2: W, y1: base + 0.5, y2: base + 0.5, class: 'weekly-base' }));
  chart.appendChild(svgText(shortDate(weekly[0].week_start), { x: 0, y: H - 3, class: 'weekly-axis' }));
  chart.appendChild(svgText(shortDate(weekly[weekly.length - 1].week_start), { x: W, y: H - 3, class: 'weekly-axis', 'text-anchor': 'end' }));
  return card('weekly-card', t('analytics.weekly.title'), h('p', { class: 'an-lead', text: t('analytics.weekly.lead') }), chart);
}

function figure(value, label) {
  return h('div', { class: 'an-figure' }, h('span', { class: 'an-figure-value', text: value }), label ? h('span', { class: 'an-figure-label', text: label }) : null);
}

function outcomesCard(outcomes, size) {
  if (!size) return card('outcomes-card', t('analytics.outcomes.title'), quiet(t('analytics.outcomes.empty')));
  const rows = ['reply', 'interview', 'offer', 'rejected', 'no_answer'].map((key) =>
    h('div', { class: 'an-row' }, h('dt', { text: t(`analytics.outcomes.${key}`) }), h('dd', { text: formatNumber(outcomes[key] || 0) })));
  return card('outcomes-card', t('analytics.outcomes.title'),
    figure(percent(outcomes.reply_rate || 0), t('analytics.outcomes.reply_rate')),
    basedOn(size),
    h('dl', { class: 'an-rows' }, rows));
}

function byIndustryCard(rows) {
  const content = rows.length
    ? h('ul', { class: 'an-rate-list' }, rows.map((r) => h('li', { class: 'an-rate' },
      h('div', { class: 'rank-line' }, h('span', { class: 'rank-label', text: r.label, title: r.label }),
        h('span', { class: 'rank-value', text: `${t('analytics.by_industry.row', { replied: formatNumber(r.replied), count: formatNumber(r.count) })} · ${percent(r.rate)}` })),
      h('div', { class: 'rank-track', 'aria-hidden': 'true' }, h('div', { class: 'rank-fill', props: { style: `width: ${Math.round(r.rate * 1000) / 10}%` } })))))
    : quiet(t('analytics.by_industry.empty'));
  return card('rate-card', t('analytics.by_industry.title'), rows.length ? h('p', { class: 'an-lead', text: t('analytics.by_industry.lead') }) : null, content);
}

function languagesCard(languages, size) {
  if (!size) return card('languages-card', t('analytics.languages.title'), quiet(t('analytics.outcomes.empty')));
  const rows = ['fr', 'en', 'other'].filter((k) => k !== 'other' || languages.other).map((key) =>
    h('div', { class: 'an-row' }, h('dt', { text: t(`analytics.languages.${key}`) }),
      h('dd', { text: `${formatNumber(languages[key] || 0)} · ${percent((languages[key] || 0) / size)}` })));
  return card('languages-card', t('analytics.languages.title'), basedOn(size), h('dl', { class: 'an-rows' }, rows));
}

function streakCard(streak) {
  return card('streak-card', t('analytics.streak.title'),
    figure(plural(streak.current || 0, 'analytics.days'), t('analytics.streak.current')),
    h('p', { class: 'an-lead', text: t('analytics.streak.longest', { value: plural(streak.longest || 0, 'analytics.days') }) }),
    h('p', { class: 'an-hint', text: t('analytics.streak.hint') }));
}

// "mercredi" stands alone as a figure: "Mercredi"
const capitalised = (text) => text.charAt(0).toLocaleUpperCase() + text.slice(1);

function weekdayCard(index) {
  return card('weekday-card', t('analytics.weekday.title'),
    index === null || index === undefined
      ? quiet(t('analytics.weekday.empty'))
      : figure(capitalised(weekdayName(index)), t('analytics.weekday.hint')));
}

function notesCard(notes, env) {
  return card('notes-card', t('analytics.notes.title'),
    figure(plural(notes.count || 0, 'analytics.notes.value'), notes.count ? plural(notes.topics || 0, 'analytics.notes.topics') : t('analytics.notes.empty')),
    h('button', { type: 'button', class: 'btn btn-small', text: t('analytics.notes.open'), on: { click: () => env.go('history') } }));
}

// ---------- recent applications ----------

function statusSelect(app, env) {
  const el = h('select', { class: 'field an-status', 'aria-label': t('analytics.table.status_for', { name: nameOf(app) }), dataset: { focusKey: `status-${app.id}` } },
    STATUSES.map((s) => h('option', { value: s, text: t(`analytics.status.${s}`) })));
  el.value = app.status;
  el.addEventListener('change', async () => {
    el.disabled = true;
    try {
      await call('application_set_status', app.id, el.value);
      env.reload({ focusKey: `status-${app.id}` });
    } catch (exc) {
      el.disabled = false;
      el.value = app.status;
      env.notify(errorText(exc));
    }
  });
  return el;
}

function documentLinks(app, env) {
  const parts = [];
  for (const kind of ['resume', 'letter']) {
    const link = app[kind];
    if (!link) continue;
    if (link.removed) {
      parts.push(h('span', { class: 'an-doc is-removed', text: t(`analytics.table.${kind}_removed`) }));
    } else {
      // the résumé opens in the Résumé Editor, the letter in the Cover Letter Editor
      parts.push(h('button', { type: 'button', class: 'an-doc-link', text: link.title, title: t('analytics.open'),
        on: { click: () => env.go(kind === 'resume' ? 'resume_editor' : 'letter_editor', { documentId: link.id }) } }));
    }
  }
  return parts.length ? h('div', { class: 'an-docs' }, parts) : null;
}

function confirmDelete(app, env) {
  confirmModal({
    title: t('analytics.delete.title'),
    text: t('analytics.delete.text', { name: nameOf(app) }),
    confirmLabel: t('analytics.table.delete'),
    onConfirm: async () => {
      await call('application_delete', app.id);
      env.reload({});
    },
  });
}

function applicationRow(app, env) {
  const sent = app.status === 'draft'
    ? h('div', { class: 'an-sent' }, h('span', { class: 'an-muted', text: t('analytics.table.not_sent') }),
      h('button', { type: 'button', class: 'btn btn-small', dataset: { focusKey: `sent-${app.id}` }, text: t('analytics.mark_sent'), on: { click: async (event) => {
        event.currentTarget.disabled = true;
        try {
          await call('application_set_status', app.id, 'sent');
          env.reload({ focusKey: `status-${app.id}` });
        } catch (exc) {
          env.notify(errorText(exc));
        }
      } } }))
    : h('span', { text: app.sent_on ? longDate(app.sent_on) : '' });
  const edit = h('button', { type: 'button', class: 'icon-btn', 'aria-label': `${t('analytics.table.edit')}: ${nameOf(app)}`, title: t('analytics.table.edit'),
    on: { click: () => openApplicationForm({ application: app, onSaved: () => env.reload({}) }) } }, icon('pencil'));
  const remove = h('button', { type: 'button', class: 'icon-btn', 'aria-label': `${t('analytics.table.delete')}: ${nameOf(app)}`, title: t('analytics.table.delete'),
    on: { click: () => confirmDelete(app, env) } }, icon('trash'));
  return h('tr', {},
    h('td', { class: 'col-app' },
      h('span', { class: 'an-company', text: app.company || app.role || t('data.log.application_unnamed') }),
      app.company && app.role ? h('span', { class: 'an-role', text: app.role }) : null,
      documentLinks(app, env)),
    h('td', { class: 'col-industry', text: app.industry || '' }),
    h('td', { class: 'col-sent' }, sent),
    h('td', { class: 'col-status' }, statusSelect(app, env)),
    h('td', { class: 'col-actions' }, edit, remove));
}

// page: {items, total}: the first rows and how many there are in all (an array counts as all of them).
function tableCard(page, env) {
  const record = h('button', { type: 'button', class: 'btn', on: { click: () => openApplicationForm({ onSaved: () => env.reload({}) }) } }, icon('plus'), h('span', { text: t('analytics.record') }));
  const items = page.items.slice();
  let total = Math.max(page.total, items.length);
  if (!items.length) return card('an-table-card', t('analytics.table.title'), quiet(t('analytics.table.empty')), h('div', { class: 'an-actions' }, record));
  const columns = { company: 'col-app', industry: 'col-industry', sent_on: 'col-sent', status: 'col-status' };
  const head = h('tr', {}, Object.keys(columns).map((key) => h('th', { scope: 'col', class: columns[key], text: t(`analytics.table.${key}`) })),
    h('th', { scope: 'col' }, h('span', { class: 'visually-hidden', text: t('analytics.table.actions') })));
  const tbody = h('tbody', {});
  const more = h('button', { type: 'button', class: 'btn btn-quiet' });
  const actions = h('div', { class: 'an-actions' }, more);
  const paint = () => {
    tbody.replaceChildren(...items.map((app) => applicationRow(app, env)));
    more.textContent = t('analytics.table.more', { count: formatNumber(Math.min(TABLE_MORE, total - items.length)) });
    actions.hidden = items.length >= total;
  };
  // The next rows come from the app, so every application can be reached however many there are.
  more.addEventListener('click', async () => {
    more.disabled = true;
    const firstNew = items.length;
    try {
      const next = await call('applications_list', TABLE_MORE, items.length);
      items.push(...next.items);
      total = next.total;
      memory.shown = Math.max(items.length, TABLE_FIRST);
    } catch (exc) {
      env.notify(errorText(exc));
    }
    more.disabled = false;
    paint();
    const target = tbody.rows[firstNew] && tbody.rows[firstNew].querySelector('select');
    if (target && actions.hidden) target.focus({ preventScroll: true });
  });
  paint();
  return card('an-table-card', t('analytics.table.title'),
    h('div', { class: 'data-table-wrap an-table-wrap' },
      h('table', { class: 'data-table an-table' }, h('thead', {}, head), tbody)),
    actions);
}

// ---------- the body (exported for the tests) ----------

// env: { go(view, params), reload({focusKey}), notify(text), width (px, optional) }
// apps: {items, total} (the rows to show and how many applications there are), or a plain array.
export function buildBody(data, apps, env) {
  const page = Array.isArray(apps) ? { items: apps, total: apps.length } : (apps || { items: [], total: 0 });
  const size = (data.window && data.window.size) || 0;
  const full = { notify: () => {}, ...env };
  return h('div', { class: 'an-body' },
    totalsRow(data.totals || {}),
    calendarCard(data, full),
    h('div', { class: 'an-pair' },
      rankingCard('analytics.top_industries', data.top_industries, size),
      rankingCard('analytics.top_roles', data.top_roles, size)),
    h('div', { class: 'an-grid' },
      weeklyCard(data.weekly || []),
      outcomesCard(data.outcomes || {}, size),
      byIndustryCard(data.reply_rate_by_industry || []),
      card('companies-card', t('analytics.companies.title'), basedOn(size), rankingBars(data.top_companies, size)),
      languagesCard(data.languages || {}, size),
      streakCard(data.streak || {}),
      weekdayCard(data.busiest_weekday),
      notesCard(data.notes || {}, full)),
    tableCard(page, full));
}

// ---------- the view ----------

// ctx: { state, go(view, params) }
export function renderAnalytics(ctx) {
  const profileId = ctx.state && ctx.state.active ? ctx.state.active.id : null;
  if (profileId !== memory.profileId) Object.assign(memory, FRESH, { profileId });
  let generation = 0;
  const body = h('div', { class: 'an-holder' }, h('div', { class: 'data-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  const notice = h('p', { class: 'field-error an-notice', role: 'alert' });
  const record = h('button', { type: 'button', class: 'btn btn-primary' }, icon('plus'), h('span', { text: t('analytics.record') }));
  record.addEventListener('click', () => openApplicationForm({ onSaved: () => load({}) }));

  async function load({ focusKey = null } = {}) {
    generation += 1;
    const mine = generation;
    notice.textContent = '';
    let data;
    let apps;
    try {
      [data, apps] = await Promise.all([call('analytics'), call('applications_list', Math.min(Math.max(memory.shown, TABLE_FIRST), 5000), 0)]);
    } catch (exc) {
      if (mine !== generation) return;
      const retry = h('button', { type: 'button', class: 'btn', text: t('data.retry'), on: { click: () => load({}) } });
      body.replaceChildren(h('div', { class: 'notice is-error', role: 'alert' },
        h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
        h('div', { class: 'data-notice-body' }, h('p', { text: errorText(exc) })), retry));
      return;
    }
    if (mine !== generation) return;
    const scroller = section.parentElement;
    const top = scroller ? scroller.scrollTop : 0;
    // the calendar card's inside: the body less the card's padding and border
    const env = { go: ctx.go, reload: load, notify: (text) => { notice.textContent = text; }, width: Math.max(0, body.clientWidth - 42) || undefined };
    body.replaceChildren(buildBody(data, apps, env));
    if (scroller) scroller.scrollTop = top;
    if (focusKey) {
      const target = body.querySelector(`[data-focus-key="${focusKey}"]`);
      if (target) target.focus({ preventScroll: true });
    }
  }

  const section = h('section', { class: 'view view-analytics' },
    h('header', { class: 'view-head an-head' },
      h('div', { class: 'an-head-text' },
        h('h1', { class: 'view-title', tabindex: '-1', text: t('nav.analytics') }),
        h('p', { class: 'view-subtitle', text: t('analytics.subtitle') })),
      record),
    notice, body);
  load({});
  return section;
}
