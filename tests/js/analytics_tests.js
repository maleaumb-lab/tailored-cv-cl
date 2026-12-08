// Tests for the Analytics view: the day calendar (calendar.js), the rankings and the empty
// states (analytics.js), and the checks of the Record an application form. Invented data only.
import { test, assert, assertEqual, run } from './harness.js';
import { buildGrid, stepOf, layout, renderCalendar } from '/js/analytics/calendar.js';
import { buildBody, rankingBars } from '/js/analytics/analytics.js';
import { checkFields, openApplicationForm } from '/js/analytics/application_form.js';
import { applicationTool, sentBar } from '/js/analytics/mark_sent.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const t = i18n.t;

// A stand-in for the desktop bridge, installed before the first call so every call lands here.
// `handlers` is what each test changes; answers are the app's envelopes.
const handlers = {};
window.pywebview = { api: new Proxy({ boot() {} }, {
  get: (target, name) => (name === 'then' ? undefined : name in target ? target[name] : (...args) => (handlers[name] ? handlers[name](...args) : { ok: true, data: null })),
}) };
const okEnv = (data) => ({ ok: true, data });
const failEnv = (code, message) => ({ ok: false, error: { code, message } });
const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

// A ResizeObserver we drive by hand (the headless page renders too few frames for a real one to
// report in time): it records who made it, what it watches, and whether it was let go of.
const observers = [];
window.ResizeObserver = class {
  constructor(callback) {
    this.callback = callback;
    this.targets = [];
    this.disconnected = false;
    observers.push(this);
  }

  observe(target) { this.targets.push(target); }

  disconnect() { this.disconnected = true; }
};
const live = () => observers.filter((o) => !o.disconnected);

const nextDay = (iso) => new Date(Date.parse(`${iso}T00:00:00Z`) + 86400000).toISOString().slice(0, 10);

function checkContinuous(grid, start, end) {
  assertEqual(grid.cells[0].date, start, 'first cell');
  assertEqual(grid.cells[grid.cells.length - 1].date, end, 'last cell');
  for (let i = 1; i < grid.cells.length; i += 1) {
    assertEqual(grid.cells[i].date, nextDay(grid.cells[i - 1].date), `day after ${grid.cells[i - 1].date}`);
  }
  for (const cell of grid.cells) {
    const weekday = (new Date(`${cell.date}T00:00:00Z`).getUTCDay() + 6) % 7; // Monday 0
    assertEqual(cell.row, weekday, `row of ${cell.date}`);
  }
}

// ---------- the grid ----------

test('a year with 29 February: every day once, weeks start on Monday, 53 columns', () => {
  const grid = buildGrid('2027-03-01', '2028-03-01');
  checkContinuous(grid, '2027-03-01', '2028-03-01');
  assertEqual(grid.weeks, 53);
  assertEqual(grid.cells.length, 367);
  const leap = grid.cells.find((c) => c.date === '2028-02-29');
  assert(leap, '29 February is there');
  assertEqual([leap.col, leap.row], [52, 1]); // a Tuesday, in the last week
  assertEqual(new Set(grid.cells.map((c) => c.date)).size, grid.cells.length);
});

test('a year where 1 January is a Sunday: it ends the first row of its week', () => {
  const grid = buildGrid('2021-12-27', '2023-01-01');
  checkContinuous(grid, '2021-12-27', '2023-01-01');
  assertEqual(grid.weeks, 53);
  const first = grid.cells.find((c) => c.date === '2023-01-01');
  assertEqual([first.col, first.row], [52, 6]);
  const daylight = grid.cells.filter((c) => c.date >= '2022-03-26' && c.date <= '2022-03-28');
  assertEqual(daylight.map((c) => c.date), ['2022-03-26', '2022-03-27', '2022-03-28']); // no day lost to summer time
});

test('month labels sit over the week of the 1st and never crowd each other', () => {
  const grid = buildGrid('2025-12-08', '2026-12-08');
  const labels = grid.months;
  assert(labels.length >= 11 && labels.length <= 13, `labels: ${labels.length}`);
  for (let i = 1; i < labels.length; i += 1) assert(labels[i].col - labels[i - 1].col >= 3, 'three columns apart');
  const march = labels.find((m) => m.month === 2 && m.year === 2026);
  const firstOfMarch = grid.cells.find((c) => c.date === '2026-03-01');
  assertEqual(march.col, firstOfMarch.col);
  assert(labels.every((m) => m.col <= grid.weeks - 2), 'no label hangs off the right edge');
});

// ---------- colour steps ----------

test('steps: 0 for nothing, then quartiles of the non-zero range', () => {
  assertEqual(stepOf(0, 10), 0);
  assertEqual(stepOf(1, 10), 1);
  assertEqual(stepOf(10, 10), 4);
  assertEqual(stepOf(1, 1), 4);
  assertEqual([2, 3, 5, 6, 8, 9].map((n) => stepOf(n, 10)), [1, 2, 2, 3, 4, 4]);
  assertEqual(stepOf(3, 0), 0);
  assertEqual(stepOf(undefined, 5), 0);
});

// ---------- sizes ----------

test('cells are about 11 px with 3 px gaps at the default width and shrink to fit 900 px', () => {
  const wide = layout(824);
  assertEqual([wide.cell, wide.gap], [11, 3]);
  assert(wide.width <= 824, 'fits the default card');
  const narrow = layout(536); // the card's inside at the minimum window width
  assert(narrow.width <= 536, `fits: ${narrow.width}`);
  assert(narrow.cell >= 6 && narrow.cell < 11, `smaller cells: ${narrow.cell}`);
});

// ---------- the calendar element ----------

function calendar(extra = {}) {
  const selected = [];
  const cal = renderCalendar({
    start: '2025-12-08', end: '2026-12-08', counts: { '2026-03-12': 3, '2026-03-13': 1 }, max: 3,
    measure: 'documents', selected: null, onSelect: (iso) => selected.push(iso), width: 824, ...extra,
  });
  document.body.append(cal.element);
  return { cal, selected };
}
const cellOf = (root, iso) => root.querySelector(`[data-date="${iso}"]`);

test('each cell says its date and count in words, in the interface language', async () => {
  const { cal } = calendar();
  const root = cal.element;
  assertEqual(root.querySelectorAll('.cal-cell').length, 366);
  assertEqual(cellOf(root, '2026-03-12').getAttribute('aria-label'), '3 documents on 12 March 2026');
  assertEqual(cellOf(root, '2026-03-13').getAttribute('aria-label'), '1 document on 13 March 2026');
  assertEqual(cellOf(root, '2026-03-14').getAttribute('aria-label'), 'No documents on 14 March 2026');
  assertEqual(cellOf(root, '2026-03-12').dataset.step, '4');
  assertEqual(cellOf(root, '2026-03-13').dataset.step, '2');
  assertEqual(cellOf(root, '2026-03-12').querySelector('title').textContent, '3 documents on 12 March 2026');
  assert(root.textContent.includes(t('analytics.legend.less')) && root.textContent.includes(t('analytics.legend.more')));
  root.remove();
  await i18n.load('fr');
  const fr = calendar({ measure: 'applications' }).cal.element;
  assertEqual(cellOf(fr, '2026-03-12').getAttribute('aria-label'), '3 candidatures le 12 mars 2026');
  fr.remove();
  await i18n.load('en');
});

test('arrows move a day or a week, Home and End jump, Enter selects', () => {
  const { cal, selected } = calendar();
  const root = cal.element;
  const key = (name) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true }));
  assertEqual(root.querySelectorAll('.cal-cell[tabindex="0"]').length, 1);
  cellOf(root, '2026-03-12').focus();
  key('ArrowRight');
  assertEqual(document.activeElement.dataset.date, '2026-03-19');
  key('ArrowDown');
  assertEqual(document.activeElement.dataset.date, '2026-03-20');
  key('ArrowLeft');
  key('ArrowUp');
  assertEqual(document.activeElement.dataset.date, '2026-03-12');
  key('Enter');
  assertEqual(selected, ['2026-03-12']);
  assert(cellOf(cal.element, '2026-03-12').classList.contains('is-selected'), 'outlined');
  assertEqual(cal.element.querySelectorAll('.is-selected').length, 1);
  key('End');
  assertEqual(document.activeElement.dataset.date, '2026-12-08');
  key('ArrowRight'); // past today: stays
  assertEqual(document.activeElement.dataset.date, '2026-12-08');
  key('Home');
  assertEqual(document.activeElement.dataset.date, '2025-12-08');
  assertEqual(cal.element.querySelectorAll('.cal-cell[tabindex="0"]').length, 1);
  cal.element.remove();
});

// ---------- rankings ----------

test('ranking bars: ties get the same length, every leader is copper, numbers in words', () => {
  const el = rankingBars({ items: [
    { label: 'Software', count: 3, share: 0.3 }, { label: 'Banking', count: 3, share: 0.3 }, { label: 'Retail', count: 1, share: 0.1 },
  ], not_set: 2 }, 10);
  const rows = [...el.querySelectorAll('.rank-row')];
  assertEqual(rows.map((r) => r.querySelector('.rank-label').textContent), ['Software', 'Banking', 'Retail']);
  const widths = rows.map((r) => r.querySelector('.rank-fill').style.width);
  assertEqual(widths[0], widths[1]);
  assertEqual(widths[0], '100%');
  assert(parseFloat(widths[2]) > 30 && parseFloat(widths[2]) < 34, widths[2]);
  assertEqual(rows.map((r) => r.classList.contains('is-lead')), [true, true, false]);
  assert(rows[0].textContent.includes('30%'), rows[0].textContent);
  assert(el.textContent.includes(t('analytics.not_set', { count: '2' })), el.textContent);
});

test('a ranking with nothing to show says so', () => {
  const none = rankingBars({ items: [], not_set: 0 }, 0);
  assertEqual(none.querySelectorAll('.rank-row').length, 0);
  assertEqual(none.textContent, t('analytics.rank.empty'));
  const unset = rankingBars({ items: [], not_set: 4 }, 4);
  assertEqual(unset.textContent, t('analytics.rank.all_unset'));
});

// ---------- the whole body ----------

const EMPTY = {
  calendar: { start: '2025-12-08', end: '2026-12-08', documents: {}, applications: {}, max_documents: 0, max_applications: 0 },
  window: { size: 0 },
  top_industries: { items: [], not_set: 0 }, top_roles: { items: [], not_set: 0 }, top_companies: { items: [], not_set: 0 },
  totals: { week: 0, month: 0, all_time: 0, documents: 0 },
  streak: { current: 0, longest: 0 },
  weekly: Array.from({ length: 12 }, (_, i) => ({ week_start: nextDay('2026-09-20'), count: 0 + i * 0 })),
  outcomes: { reply: 0, interview: 0, offer: 0, rejected: 0, no_answer: 0, reply_rate: null },
  reply_rate_by_industry: [], languages: { en: 0, fr: 0, other: 0 }, busiest_weekday: null, notes: { count: 0, topics: 0 },
};

test('a new profile: every card has a helpful empty state, no NaN, no empty chart', () => {
  const body = buildBody(EMPTY, [], { go() {}, reload() {}, width: 824 });
  document.body.append(body);
  const text = body.textContent;
  for (const bad of ['NaN', 'undefined', 'null', 'Infinity']) assert(!text.includes(bad), `no ${bad}`);
  assert(text.includes(t('analytics.calendar.empty_documents')), 'calendar');
  assert(text.includes(t('analytics.rank.empty')), 'rankings');
  assert(text.includes(t('analytics.weekly.empty')), 'weekly');
  assert(text.includes(t('analytics.outcomes.empty')), 'outcomes');
  assert(text.includes(t('analytics.table.empty')), 'table');
  assert(!body.querySelector('.weekly-card svg'), 'no empty weekly chart');
  assertEqual([...body.querySelectorAll('.total-value')].map((el) => el.textContent), ['0', '0', '0', '0']);
  body.remove();
});

test('figures are formatted for the interface language and the window is named', () => {
  const data = JSON.parse(JSON.stringify(EMPTY));
  Object.assign(data, {
    window: { size: 37 },
    totals: { week: 2, month: 6, all_time: 1234, documents: 1500 },
    top_industries: { items: [{ label: 'Banking', count: 20, share: 0.5405 }], not_set: 17 },
    outcomes: { reply: 10, interview: 3, offer: 1, rejected: 6, no_answer: 17, reply_rate: 0.5405 },
    streak: { current: 1, longest: 6 },
    busiest_weekday: 2,
  });
  data.weekly[11].count = 4;
  const body = buildBody(data, [], { go() {}, reload() {}, width: 824 });
  document.body.append(body);
  assertEqual([...body.querySelectorAll('.total-value')].map((el) => el.textContent), ['2', '6', '1,234', '1,500']);
  assert(body.textContent.includes(t('analytics.based_on_many', { count: '37' })), 'based on 37');
  assert(body.textContent.includes('54%'), 'reply rate as a percentage');
  assert(body.textContent.includes('Wednesday'), 'busiest day by name');
  assert(body.querySelector('.weekly-card svg'), 'weekly chart drawn');
  body.remove();
});

// ---------- the form ----------

test('the form checks its fields in plain words', () => {
  const today = '2026-12-08';
  assertEqual(checkFields({ company: '', role: ' ', status: 'sent', sent_on: today }, today), { company: 'analytics.form.error.company' });
  assertEqual(checkFields({ company: 'Nordvik', status: 'sent', sent_on: '' }, today), { sent_on: 'analytics.form.error.sent_on' });
  assertEqual(checkFields({ company: 'Nordvik', status: 'sent', sent_on: '2026-12-09' }, today), { sent_on: 'analytics.form.error.future' });
  assertEqual(checkFields({ company: 'Nordvik', status: 'draft', sent_on: '' }, today), {});
  assertEqual(checkFields({ role: 'x'.repeat(121), company: 'A', status: 'draft' }, today), { role: 'analytics.form.error.too_long' });
  for (const key of ['analytics.form.error.company', 'analytics.form.error.sent_on', 'analytics.form.error.future', 'analytics.form.error.too_long']) {
    assert(t(key) !== key, key);
  }
});

// ---------- fix round 1 ----------

const unnamed = { id: 'a1', status: 'draft', sent_on: null, company: null, role: null };

test('the editor button says in words why Mark as sent failed, and can be tried again', async () => {
  let refuse = true;
  handlers.application_for_document = () => okEnv(unnamed);
  handlers.application_set_status = (id, status) => (refuse
    ? failEnv('invalid', 'Give the company or the job title')
    : okEnv({ ...unnamed, status, sent_on: '2026-12-08' }));
  const messages = [];
  const button = applicationTool({ id: 'd1', kind: 'resume' }, { notify: (text) => messages.push(text) });
  document.body.append(button);
  await settle();
  assertEqual(button.textContent, t('analytics.mark_sent'));
  button.click();
  await settle();
  assertEqual(messages, [t('error.invalid')]);
  assert(t('error.invalid') !== 'error.invalid' && !messages[0].includes('error.'), 'a sentence, not a key');
  assert(!button.disabled, 'the button can be used again');
  assertEqual(button.textContent, t('analytics.mark_sent'));
  refuse = false;
  button.click();
  await settle();
  assertEqual(button.textContent, t('analytics.editor.sent'));
  assertEqual(messages.length, 1);
  button.remove();
});

test('the tailoring result bar shows the failure next to the button and keeps it usable', async () => {
  let refuse = true;
  handlers.application_for_document = () => okEnv(unnamed);
  handlers.application_set_status = (id, status) => (refuse
    ? failEnv('internal', 'disk is full')
    : okEnv({ ...unnamed, status, sent_on: '2026-12-08' }));
  const bar = sentBar('d1');
  document.body.append(bar);
  await settle();
  assert(!bar.hidden && bar.querySelector('button'), 'the bar offers Mark as sent');
  assert(!bar.querySelector('.sent-bar-error'), 'no error before a click');
  bar.querySelector('button').click();
  await settle();
  const error = bar.querySelector('.sent-bar-error');
  assert(error, 'an error line');
  assertEqual(error.textContent, t('error.internal'));
  assertEqual(error.getAttribute('role'), 'alert');
  assert(!bar.querySelector('button').disabled, 'the button can be used again');
  refuse = false;
  bar.querySelector('button').click();
  await settle();
  assert(!bar.querySelector('.sent-bar-error') && !bar.querySelector('button'), 'sent: the line and the button are gone');
  assert(bar.textContent.includes('8 December 2026'), bar.textContent);
  bar.remove();
});

test('the calendar lets go of its ResizeObserver when it is destroyed or has left the page', () => {
  const before = observers.length;
  const { cal } = calendar();
  assertEqual(observers.length - before, 1);
  const first = observers[before];
  assertEqual(first.targets, [cal.element]);
  cal.destroy();
  assert(first.disconnected, 'destroy() disconnects');
  cal.element.remove();
  const second = calendar();
  const other = observers[before + 1];
  second.cal.element.remove(); // the view is left: the element goes away without a call to destroy
  assert(!other.disconnected, 'not yet: nothing has reported');
  other.callback([]); // the observer reports the element gone (size 0)
  assert(other.disconnected, 'a detached calendar is let go of when it reports');
});

test('a calendar still on the page keeps its observer when it reports', () => {
  const { cal } = calendar();
  const mine = observers[observers.length - 1];
  mine.callback([]);
  assert(!mine.disconnected, 'still watching');
  cal.element.remove();
  mine.callback([]);
  assert(mine.disconnected, 'let go once gone');
});

test('switching measure replaces the calendar and its observer: one live observer at a time', () => {
  const before = live().length;
  const body = buildBody(EMPTY, [], { go() {}, reload() {}, width: 824 });
  document.body.append(body);
  assertEqual(live().length - before, 1);
  for (const measure of ['applications', 'documents', 'applications']) {
    body.querySelector(`input[value="${measure}"]`).click();
    assertEqual(live().length - before, 1, `after switching to ${measure}`);
  }
  const last = live()[live().length - 1];
  body.remove(); // leaving the view
  last.callback([]);
  assertEqual(live().length - before, 0, 'leaving the view lets go of the last one');
  body.querySelector('input[value="documents"]').click(); // back to the first measure for the next tests
  live().forEach((o) => o.disconnect());
});

test('a late error for one measure does not overwrite the day panel of another', async () => {
  const gate = {};
  const never = (name) => new Promise((resolve) => { gate[name] = resolve; });
  handlers.analytics_day = (iso, measure) => (measure === 'documents' ? never('documents') : okEnv([]));
  const data = JSON.parse(JSON.stringify(EMPTY));
  data.calendar.documents = { '2026-03-12': 2 };
  data.calendar.max_documents = 2;
  const body = buildBody(data, [], { go() {}, reload() {}, width: 824 });
  document.body.append(body);
  body.querySelector('input[value="documents"]').click();
  body.querySelector('[data-date="2026-03-12"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await settle(); // the documents list is on its way
  body.querySelector('input[value="applications"]').click();
  await settle();
  const panel = body.querySelector('.an-day');
  assert(panel.textContent.includes(t('analytics.day.none_applications')), panel.textContent);
  gate.documents(failEnv('internal', 'late'));
  await settle();
  assert(!panel.textContent.includes(t('error.internal')), `the late error must not show: ${panel.textContent}`);
  assert(panel.textContent.includes(t('analytics.day.none_applications')), panel.textContent);
  body.remove();
  delete handlers.analytics_day;
});

test('the table reaches every application: 230 rows, 25 more at a time, and says how many are left', async () => {
  const all = Array.from({ length: 230 }, (_, i) => ({
    id: `a${i}`, company: `Company ${i}`, role: 'Analyst', industry: null, language: 'en', status: 'sent',
    sent_on: '2026-01-01', resume: null, letter: null,
  }));
  const asked = [];
  handlers.applications_list = (limit, offset) => {
    asked.push([limit, offset]);
    return okEnv({ items: all.slice(offset, offset + limit), total: all.length });
  };
  const body = buildBody(EMPTY, { items: all.slice(0, 10), total: 230 }, { go() {}, reload() {}, width: 824 });
  document.body.append(body);
  const rows = () => body.querySelectorAll('.an-table tbody tr').length;
  const more = () => [...body.querySelectorAll('.an-table-card button')].find((b) => !(b.closest('.an-actions') || { hidden: true }).hidden && /^Show \d+ more$/.test(b.textContent));
  assertEqual(rows(), 10);
  assertEqual(more().textContent, t('analytics.table.more', { count: '25' }));
  let clicks = 0;
  while (more() && clicks < 20) {
    more().click();
    await settle();
    clicks += 1;
  }
  assertEqual(rows(), 230);
  assertEqual(clicks, 9); // 10 + 8 x 25 = 210, then the last 20
  assertEqual(asked[0], [25, 10]);
  assertEqual(asked[asked.length - 1], [25, 210]);
  const last = [...body.querySelectorAll('.an-table tbody tr')].pop();
  assert(last.textContent.includes('Company 229'), 'the very last application is there');
  assert(!more(), 'no button left');
  assert(body.querySelector('.an-table-card .an-actions').hidden, 'the actions row is hidden');
  body.remove();
  delete handlers.applications_list;
});

test('a failed "Show more" says so and leaves the rows', async () => {
  handlers.applications_list = () => failEnv('internal', 'x');
  const items = Array.from({ length: 10 }, (_, i) => ({ id: `b${i}`, company: `Co ${i}`, status: 'sent', sent_on: '2026-01-01', resume: null, letter: null }));
  const notes = [];
  const body = buildBody(EMPTY, { items, total: 40 }, { go() {}, reload() {}, width: 824, notify: (text) => notes.push(text) });
  document.body.append(body);
  [...body.querySelectorAll('.an-table-card button')].find((b) => b.textContent.includes('more')).click();
  await settle();
  assertEqual(notes, [t('error.internal')]);
  assertEqual(body.querySelectorAll('.an-table tbody tr').length, 10);
  body.remove();
  delete handlers.applications_list;
});

test('a draft sent bar omits the absent error entirely', async () => {
  handlers.application_for_document = () => okEnv({ id: 'a1', status: 'draft' });
  const bar = sentBar('d1');
  await settle();
  assertEqual(bar.childNodes.length, 2, 'only the instructions and button');
});


test('the date sent placeholder is in the language of the app', async () => {
  handlers.application_suggestions = () => okEnv({ companies: [], roles: [], industries: [] });
  handlers.documents_list = () => okEnv([]);
  for (const [lang, expected] of [['fr', 'AAAA-MM-JJ'], ['en', 'YYYY-MM-DD']]) {
    await i18n.load(lang);
    await openApplicationForm();
    let input = null;
    for (let i = 0; i < 50 && !input; i += 1) {
      input = document.querySelector('.app-form-dialog input[type="date"]');
      if (!input) await settle();
    }
    assert(input, 'the date field');
    assertEqual(input.getAttribute('placeholder'), expected, lang);
    document.querySelector('.app-form-dialog .dialog-head .icon-btn').click();
    await settle();
  }
  delete handlers.application_suggestions;
  delete handlers.documents_list;
  await i18n.load('en');
});

test('the form\'s document selects are grouped by industry and keep a removed document', async () => {
  handlers.application_suggestions = () => okEnv({ companies: [], roles: [], industries: [] });
  const docs = {
    resume: [
      { id: 'r2', title: 'CV energy', company: 'Orbis Invented', role: 'Analyst', industry: 'Energy', language: 'en', updated_at: '2026-12-05T10:00:00' },
      { id: 'r1', title: '', company: null, role: null, industry: 'Banking', language: 'en', updated_at: '2026-12-01T10:00:00' },
    ],
    letter: [{ id: 'l1', title: 'Letter', company: 'Orbis Invented', role: 'Analyst', industry: 'Energy', language: 'en', updated_at: '2026-12-05T10:00:00' }],
  };
  handlers.documents_list = (kind) => okEnv(docs[kind]);
  await openApplicationForm({ application: { id: 'a1', company: 'Orbis Invented', role: 'Analyst', status: 'sent', sent_on: '2026-12-01', resume: { id: 'gone' }, letter: { id: 'l1' } } });
  const resume = await (async () => {
    for (let i = 0; i < 50; i += 1) {
      const el = document.querySelector('#app-resume');
      if (el) return el;
      await settle();
    }
    return null;
  })();
  assert(resume, 'the résumé select');
  assertEqual(Array.from(resume.querySelectorAll('optgroup')).map((g) => g.label), ['Banking', 'Energy']);
  assertEqual(resume.value, 'gone');
  assertEqual(resume.selectedOptions[0].textContent, t('analytics.table.removed'));
  assert(Array.from(resume.options).some((o) => o.textContent === `${t('docs.untitled')} · EN`), 'an untitled résumé is named');
  const letter = document.querySelector('#app-letter');
  assertEqual(letter.value, 'l1');
  assertEqual(letter.querySelectorAll('optgroup').length, 0, 'one folder: no group');
  document.querySelector('.app-form-dialog .dialog-head .icon-btn').click();
  await settle();
  delete handlers.application_suggestions;
  delete handlers.documents_list;
});

run();
