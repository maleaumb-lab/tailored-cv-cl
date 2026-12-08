// Tests for the Job Spotter view: sorting, filtering and the window of rows on 2,000 offers
// (spotter_logic.js, offer_list.js), the offer sheet (offer_sheet.js), paste and drop
// (intake.js), the Table / Cards toggle (spotter.js), and the fit of the menu and tool rows in
// French and English at 1,100 and 1,280 px (spotter_frame.html). Invented offers only.
import { test, assert, assertEqual, run } from './harness.js';
import {
  checkTargets, changedFields, filterOffers, indexOffers, linesToList, precheckFile, reasonText, sortOffers, windowRange,
} from '/js/spotter/spotter_logic.js';
import { createTable, createCards, ROW_HEIGHT } from '/js/spotter/offer_list.js';
import { renderSheet } from '/js/spotter/offer_sheet.js';
import { intakeCard, resultLine } from '/js/spotter/intake.js';
import { leaveSpotter, loadPages, renderSpotter, replaceOffer } from '/js/spotter/spotter.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const t = i18n.t;

const handlers = {};
const calls = [];
window.pywebview = { api: new Proxy({ boot() {} }, {
  get: (target, name) => (name === 'then' ? undefined : name in target ? target[name] : (...args) => {
    calls.push([name, args]);
    return handlers[name] ? handlers[name](...args) : { ok: true, data: null };
  }),
}) };
const okEnv = (data) => ({ ok: true, data });
const failEnv = (code, message) => ({ ok: false, error: { code, message } });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(check, what, ms = 6000) {
  const end = Date.now() + ms;
  for (;;) {
    const value = check();
    if (value) return value;
    if (Date.now() > end) throw new Error(`timed out waiting for ${typeof what === "function" ? what() : what}`);
    await sleep(30);
  }
}
const reset = () => {
  for (const key of Object.keys(handlers)) delete handlers[key];
  calls.length = 0;
};

const COMPANIES = ['Nordvik Pumps', 'Alder & Finch', 'Brivel Matériaux', 'Tessaly Labs', 'Calvane Freight'];
const STAGE_CYCLE = ['new', 'shortlisted', 'applied', 'new', 'archived'];
function offer(i, extra = {}) {
  return {
    id: `o${i}`, title: `Sales role ${i}`, company: COMPANIES[i % COMPANIES.length], city: i % 2 ? 'Lyon' : 'Genève',
    country: i % 2 ? 'France' : 'Switzerland', contract: 'CDI', start_date: null, language: 'en', link: null,
    stage: STAGE_CYCLE[i % STAGE_CYCLE.length], quick_score: i % 7 === 0 ? null : (i * 37) % 101, quick_reasons: [],
    ai_score: null, ai_reasons: null, preference: 'none', note: null, adjust_reasons: [], adjustment: 0,
    rank_score: null, created_at: new Date(Date.UTC(2026, 10, 1) + i * 60000).toISOString(), excerpt: `Offer number ${i}`,
    ...extra,
  };
}
const many = (n) => indexOffers(Array.from({ length: n }, (_, i) => offer(i)));

// ---------- sorting and filtering ----------

test('sort by score: highest first, offers without a score last, ties newest first', () => {
  const at = (day) => ({ created_at: '2026-12-0' + day + 'T10:00:00' });
  const list = [offer(1, { quick_score: 40, ...at(1) }), offer(2, { quick_score: null, ...at(2) }), offer(3, { quick_score: 90, ...at(3) }), offer(4, { quick_score: 40, ...at(4) }), offer(5, { quick_score: null, ...at(5) })];
  assertEqual(sortOffers(list, { key: 'score', dir: 'desc' }).map((o) => o.id), ['o3', 'o4', 'o1', 'o5', 'o2']);
  assertEqual(sortOffers(list, { key: 'score', dir: 'asc' }).map((o) => o.id), ['o4', 'o1', 'o3', 'o5', 'o2']);
  const same = [offer(1, { quick_score: 40, ...at(1) }), offer(2, { quick_score: 40, ...at(1) })];
  assertEqual(sortOffers(same, { key: 'score', dir: 'desc' }).map((o) => o.id), ['o2', 'o1'], 'same date: the later stored one first');
});

test('the AI score and the "more like this" ranking win over the quick score', () => {
  const list = [offer(1, { quick_score: 80 }), offer(2, { quick_score: 20, ai_score: 95 }), offer(3, { quick_score: 50, rank_score: 85 })];
  assertEqual(sortOffers(list, { key: 'score', dir: 'desc' }).map((o) => o.id), ['o2', 'o3', 'o1']);
});

test('sort by title, company, place, stage and date', () => {
  const list = [offer(1, { title: 'Zeta', company: 'b', city: 'Paris', stage: 'offer' }), offer(2, { title: 'alpha', company: 'A', city: 'Bern', stage: 'new' }), offer(3, { title: 'Émile', company: null, city: null, country: null, stage: 'applied' })];
  assertEqual(sortOffers(list, { key: 'title', dir: 'asc' }).map((o) => o.title), ['alpha', 'Émile', 'Zeta']);
  assertEqual(sortOffers(list, { key: 'company', dir: 'asc' }).map((o) => o.id), ['o2', 'o1', 'o3'], 'empty company last');
  assertEqual(sortOffers(list, { key: 'company', dir: 'desc' }).map((o) => o.id), ['o1', 'o2', 'o3'], 'still last');
  assertEqual(sortOffers(list, { key: 'place', dir: 'asc' }).map((o) => o.id), ['o2', 'o1', 'o3']);
  assertEqual(sortOffers(list, { key: 'stage', dir: 'asc' }).map((o) => o.stage), ['new', 'applied', 'offer']);
  assertEqual(sortOffers(list, { key: 'added', dir: 'desc' }).map((o) => o.id), ['o3', 'o2', 'o1']);
});

test('filters: archived hidden by default, one stage, a minimum score, words in any order and without accents', () => {
  const list = many(50);
  assert(filterOffers(list, {}).every((o) => o.stage !== 'archived'), 'active hides archived');
  assertEqual(filterOffers(list, { stage: 'all' }).length, 50);
  assert(filterOffers(list, { stage: 'applied' }).every((o) => o.stage === 'applied'));
  const scored = filterOffers(list, { stage: 'all', minScore: 60 });
  assert(scored.length > 0 && scored.every((o) => o.quick_score >= 60), 'minimum score');
  const found = filterOffers(list, { stage: 'all', query: 'materiaux GENEVE' });
  assert(found.length > 0 && found.every((o) => o.company === 'Brivel Matériaux' && o.city === 'Genève'), 'accents and case aside');
  assertEqual(filterOffers(list, { stage: 'all', query: 'number 17' }).map((o) => o.id), ['o17'], 'the excerpt is searched');
});

test('2,000 offers: filtering and sorting stay well under a frame budget per keystroke', () => {
  const list = many(2000);
  const start = performance.now();
  for (let i = 0; i < 5; i += 1) sortOffers(filterOffers(list, { stage: 'all', query: 'lyon sales' }), { key: 'title', dir: 'asc' });
  const each = (performance.now() - start) / 5;
  assert(each < 60, `took ${each.toFixed(1)} ms`);
});

test('window of rows: the rows in view and a few more, never past the end', () => {
  assertEqual(windowRange(0, 440, 44, 2000, 8), { start: 0, end: 26 });
  assertEqual(windowRange(44 * 1000, 440, 44, 2000, 8), { start: 992, end: 1018 });
  assertEqual(windowRange(44 * 5000, 440, 44, 2000, 8).end, 2000);
  assertEqual(windowRange(0, 440, 44, 0, 8), { start: 0, end: 0 });
});

test('targets: lines cleaned and de-duplicated, too many and too long refused', () => {
  assertEqual(linesToList('  Key account manager \n\nkey ACCOUNT manager\nExport'), ['Key account manager', 'Export']);
  assertEqual(checkTargets({ titles: Array.from({ length: 31 }, (_, i) => `t${i}`) }).map((p) => p.key), ['spotter.targets.too_many']);
  assertEqual(checkTargets({ wanted: ['x'.repeat(81)] }).map((p) => p.list), ['wanted']);
  assertEqual(checkTargets({ titles: ['Sales'] }), []);
});

test('only the fields that changed are saved; files checked before reading', () => {
  const o = offer(1, { note: null });
  assertEqual(changedFields(o, { title: 'Sales role 1', company: 'Other', note: '' }), { company: 'Other' });
  assertEqual(precheckFile({ name: 'offer.exe', size: 10 }), 'bad_type');
  assertEqual(precheckFile({ name: 'offer.PDF', size: 11 * 1024 * 1024 }), 'too_big');
  assertEqual(precheckFile({ name: 'alert.eml', size: 2000 }), null);
});

test('reasons in words, with values and languages', () => {
  assertEqual(reasonText({ key: 'target_title', value: 'sales manager', points: 40 }, t), 'Title matches “sales manager”');
  assertEqual(reasonText({ key: 'language_other', value: 'fr', points: -20 }, t), 'In French, not one of your languages');
  assertEqual(reasonText({ key: 'wanted', values: ['CRM', 'export'], points: 12 }, t), 'Wanted: CRM, export');
});

// ---------- the table and the cards ----------

function mount(element) {
  const host = document.createElement('div');
  host.style.cssText = 'position:absolute; left:-3000px; top:0; width:1000px; height:600px';
  host.append(element);
  document.body.append(host);
  return host;
}

test('table of 2,000 offers: only the rows in view are drawn, and scrolling draws the next ones', async () => {
  const opened = [];
  const table = createTable({ onOpen: (id) => opened.push(id), onToggle() {}, isSelected: () => false, onSort() {}, onSelectAll() {} });
  const host = mount(table.element);
  try {
    table.element.style.maxHeight = '440px';
    const rows = many(2000);
    const start = performance.now();
    table.setRows(rows, { sort: { key: 'score', dir: 'desc' } });
    const took = performance.now() - start;
    assert(took < 100, `drawing took ${took.toFixed(1)} ms`);
    assert(table.drawnCount() > 0 && table.drawnCount() < 60, `drawn ${table.drawnCount()}`);
    const spacerTotal = Array.from(table.element.querySelectorAll('.sp-spacer')).reduce((n, tr) => n + parseFloat(tr.style.height), 0);
    assertEqual(spacerTotal + table.drawnCount() * ROW_HEIGHT, 2000 * ROW_HEIGHT, 'the scroll height is the whole list');
    table.element.scrollTop = ROW_HEIGHT * 1500;
    table.element.dispatchEvent(new Event('scroll'));
    await until(() => table.element.querySelector('tr[data-id="o1500"]'), 'row 1500');
    assert(!table.element.querySelector('tr[data-id="o0"]'), 'the first rows are gone');
    table.element.querySelector('tr[data-id="o1500"] .sp-open').click();
    assertEqual(opened, ['o1500']);
    assertEqual(table.element.querySelector('th[aria-sort]').className, 'sp-col-score');
  } finally {
    host.remove();
  }
});

test('table headers sort: a second click on the same column turns the order around', () => {
  const sorts = [];
  const table = createTable({ onOpen() {}, onToggle() {}, isSelected: () => false, onSort: (s) => sorts.push(s), onSelectAll() {} });
  const host = mount(table.element);
  try {
    table.setRows(many(3), { sort: { key: 'title', dir: 'asc' } });
    const button = (key) => table.element.querySelector(`th.sp-col-${key} .sp-sort`);
    button('title').click();
    button('company').click();
    button('score').click();
    assertEqual(sorts, [{ key: 'title', dir: 'desc' }, { key: 'company', dir: 'asc' }, { key: 'score', dir: 'desc' }]);
    assertEqual(table.element.querySelector('th.sp-col-title').getAttribute('aria-sort'), 'ascending');
  } finally {
    host.remove();
  }
});

test('cards: 60 at a time, then Show more', () => {
  const cards = createCards({ onOpen() {}, onToggle() {}, isSelected: () => false });
  const host = mount(cards.element);
  try {
    cards.setRows(many(130), { top: true });
    assertEqual(cards.drawnCount(), 60);
    const more = cards.element.querySelector('.sp-more');
    assertEqual(more.textContent, 'Show 60 more');
    more.click();
    assertEqual(cards.drawnCount(), 120);
    assertEqual(more.textContent, 'Show 10 more');
    more.click();
    assertEqual(cards.drawnCount(), 130);
    assert(cards.element.querySelector('.sp-more-row').hidden, 'nothing more');
  } finally {
    host.remove();
  }
});

test('hostile offer text stays text in the table, the cards and the sheet', () => {
  const evil = '<img src=x onerror="window.__pwned=1"><b>Boss</b>';
  const o = offer(1, { title: evil, company: evil, excerpt: evil, description: evil, quick_reasons: [{ key: 'wanted', values: [evil], points: 6 }], ai_score: 70, ai_reasons: { strengths: [evil], gaps: [evil], advice: evil } });
  const table = createTable({ onOpen() {}, onToggle() {}, isSelected: () => false, onSort() {}, onSelectAll() {} });
  const cards = createCards({ onOpen() {}, onToggle() {}, isSelected: () => false });
  const host = mount(table.element);
  host.append(cards.element);
  try {
    table.setRows([o]);
    cards.setRows([o]);
    host.append(renderSheet(o, { onClose() {}, act: async () => {} }));
    assertEqual(host.querySelectorAll('img, b').length, 0);
    assert(host.textContent.includes('<b>Boss</b>'), 'shown as text');
    assertEqual(window.__pwned, undefined);
  } finally {
    host.remove();
  }
});

// ---------- the offer sheet ----------

test('sheet: fields, both scores with reasons, the original text, and the actions', async () => {
  const acted = [];
  const o = offer(2, {
    link: 'https://jobs.example.com/1', description: 'Full text of the offer.', note: 'Call back',
    quick_score: 64, quick_reasons: [{ key: 'target_title', value: 'sales', points: 40 }, { key: 'unwanted', values: ['night shifts'], points: -15 }],
    adjust_reasons: [{ key: 'like_self', points: 8 }],
    ai_score: 81, ai_reasons: { strengths: ['Export experience'], gaps: ['No German'], advice: 'Lead with results.' }, stage: 'shortlisted',
  });
  const sheet = renderSheet(o, { onClose() {}, act: async (name, offerArg, el, value) => { acted.push([name, value]); } });
  const host = mount(sheet);
  try {
    assertEqual(sheet.querySelector('#sp-f-title').value, 'Sales role 2');
    assertEqual(sheet.querySelector('#sp-f-note').value, 'Call back');
    const reasons = Array.from(sheet.querySelectorAll('.sp-reason')).map((li) => li.textContent);
    assertEqual(reasons, ['Title matches “sales”+40', 'Unwanted: night shifts-15', 'You asked for more like this+8']);
    assert(sheet.textContent.includes('Export experience') && sheet.textContent.includes('No German') && sheet.textContent.includes('Lead with results.'), 'AI reasons');
    assertEqual(sheet.querySelector('.sp-original-text').textContent, 'Full text of the offer.');
    const actions = Array.from(sheet.querySelectorAll('[data-action]')).map((b) => b.dataset.action);
    assertEqual(actions, ['tailor', 'letter', 'applied', 'open', 'ai', 'archive', 'delete']);
    sheet.querySelector('#sp-f-company').value = 'Orvel Software';
    sheet.querySelector('form.sp-fields').dispatchEvent(new Event('submit', { cancelable: true }));
    await until(() => acted.length, 'save');
    assertEqual(acted[0], ['save', { company: 'Orvel Software' }]);
    const stage = sheet.querySelector('#sp-sheet-stage');
    stage.value = 'applied';
    stage.dispatchEvent(new Event('change'));
    await until(() => acted.length > 1, 'stage');
    assertEqual(acted[1], ['applied', 'applied'], 'Applied by hand goes through Mark as applied');
    sheet.querySelector('.sp-pref').click();
    await until(() => acted.length > 2, 'preference');
    assertEqual(acted[2], ['preference', 'liked']);
  } finally {
    host.remove();
  }
});

test('sheet: an AI score with only strengths shows no "null" text', () => {
  const o = offer(3, { ai_score: 55, ai_reasons: { strengths: ['Export experience'], gaps: [], advice: '' } });
  const sheet = renderSheet(o, { onClose() {}, act: async () => {} });
  const host = mount(sheet);
  try {
    assert(sheet.textContent.includes('Export experience'), 'the strength is shown');
    assert(!sheet.textContent.includes('null'), 'no "null" text in the sheet');
  } finally {
    host.remove();
  }
});

test('sheet: no link, no Open; an archived offer has no Archive and no Mark as applied; Applied neither', () => {
  const sheet = renderSheet(offer(4, { link: null, stage: 'archived', description: '' }), { onClose() {}, act: async () => {} });
  const actions = Array.from(sheet.querySelectorAll('[data-action]')).map((b) => b.dataset.action);
  assertEqual(actions, ['tailor', 'letter', 'ai', 'delete']);
  const applied = renderSheet(offer(5, { stage: 'applied', description: '' }), { onClose() {}, act: async () => {} });
  assert(!applied.querySelector('[data-action="applied"]'));
});

test('sheet: an action that fails shows why, in words', async () => {
  const sheet = renderSheet(offer(6, { description: '' }), { onClose() {}, act: async () => { throw { code: 'not_found', message: 'gone' }; } });
  const host = mount(sheet);
  try {
    sheet.querySelector('[data-action="tailor"]').click();
    await until(() => sheet.querySelector('.field-error').textContent, 'the error');
    assertEqual(sheet.querySelector('.field-error').textContent, t('error.not_found'));
  } finally {
    host.remove();
  }
});

// ---------- paste and drop ----------

test('paste: the text and the optional link are sent, the result is said in words', async () => {
  reset();
  handlers.spotter_add_text = (text, link) => okEnv({ added: [offer(1), offer(2)], duplicates: 1, found: 3 });
  const added = [];
  const card = intakeCard({ onAdded: (list) => added.push(...list), onClose() {} });
  const host = mount(card.element);
  try {
    const box = card.element.querySelector('#sp-paste');
    box.value = 'Offer one\n---\nOffer two';
    box.dispatchEvent(new Event('input'));
    card.element.querySelector('#sp-link').value = ' https://jobs.example.com/a ';
    card.element.dispatchEvent(new Event('submit', { cancelable: true }));
    await until(() => added.length, 'added');
    assertEqual(calls.find((c) => c[0] === 'spotter_add_text')[1], ['Offer one\n---\nOffer two', 'https://jobs.example.com/a']);
    assertEqual(card.element.querySelector('.sp-intake-results li').textContent, '2 added, 1 already in your list.');
    assertEqual(box.value, '', 'the box is emptied');
  } finally {
    host.remove();
  }
});

test('paste: an empty box is refused here, a bad link is explained', async () => {
  reset();
  handlers.spotter_add_text = () => failEnv('bad_link', 'no');
  const card = intakeCard({ onAdded() {}, onClose() {} });
  const host = mount(card.element);
  try {
    card.element.dispatchEvent(new Event('submit', { cancelable: true }));
    assertEqual(card.element.querySelector('.field-error').textContent, t('spotter.intake.error_empty'));
    assertEqual(calls.length, 0);
    card.element.querySelector('#sp-paste').value = 'Some offer text that is long enough';
    card.element.querySelector('#sp-link').value = 'javascript:alert(1)';
    card.element.dispatchEvent(new Event('submit', { cancelable: true }));
    await until(() => card.element.querySelector('.field-error').textContent === t('error.bad_link'), 'the link error');
  } finally {
    host.remove();
  }
});

async function dropFiles(element, fixtures) {
  const transfer = new DataTransfer();
  const contents = new Map();
  for (const [name, text, type] of fixtures) {
    transfer.items.add(new File([text], name, { type }));
    contents.set(name, text);
  }
  const now = Date.now;
  const reader = window.FileReader;
  const reads = [];
  Date.now = () => { throw new Error('drop tests must complete without reading the wall clock'); };
  window.FileReader = class extends EventTarget {
    readAsDataURL(file) {
      reads.push(file.name);
      queueMicrotask(() => {
        this.result = `data:${file.type};base64,${btoa(contents.get(file.name))}`;
        this.dispatchEvent(new Event('load'));
      });
    }
  };
  try {
    element.dispatchEvent(new DragEvent('drop', { dataTransfer: transfer, cancelable: true, bubbles: true }));
    // File reads and stubbed bridge replies finish as microtasks before the next timer tick.
    await sleep(0);
    return reads;
  } finally {
    window.FileReader = reader;
    Date.now = now;
  }
}

test('drop: several files, each read and sent; a wrong type is refused before reading', async () => {
  reset();
  handlers.spotter_add_dropped = (name, data) => (name === 'scan.pdf' ? failEnv('no_text', 'none') : okEnv({ added: [offer(9)], duplicates: 0, found: 1 }));
  const added = [];
  const card = intakeCard({ onAdded: (list) => added.push(...list), onClose() {} });
  const host = mount(card.element);
  try {
    const reads = await dropFiles(card.element, [
      ['alert.txt', 'Export Sales Manager\nNordvik Pumps', 'text/plain'],
      ['scan.pdf', '%PDF-1.4', 'application/pdf'],
      ['tool.exe', 'MZ'],
    ]);
    assertEqual(reads, ['alert.txt', 'scan.pdf']);
    const sent = calls.filter((c) => c[0] === 'spotter_add_dropped');
    assertEqual(sent.map((c) => c[1][0]), ['alert.txt', 'scan.pdf']);
    assertEqual(atob(sent[0][1][1]), 'Export Sales Manager\nNordvik Pumps');
    const lines = Array.from(card.element.querySelectorAll('.sp-intake-results li')).map((li) => li.textContent).reverse();
    assertEqual(lines[0], 'alert.txt: 1 offer added.');
    assertEqual(lines[1], `scan.pdf: ${t('error.no_text')}`);
    assertEqual(lines[2], `tool.exe: ${t('error.bad_type')}`);
    assertEqual(added.map((o) => o.id), ['o9']);
  } finally {
    host.remove();
  }
});

test('result lines: nothing found, duplicates only', () => {
  assertEqual(resultLine({ added: [], duplicates: 0 }), 'No offer found.');
  assertEqual(resultLine({ added: [], duplicates: 1 }), 'This offer is already in your list.');
  assertEqual(resultLine({ added: [], duplicates: 4 }, 'a.eml'), 'a.eml: These 4 offers are already in your list.');
});

// ---------- the view: Table / Cards, empty state, selection ----------

function overview(offers, view = 'table') {
  const page = { offers: offers.slice(0, 500), total: offers.length, page: 0, pages: Math.max(1, Math.ceil(offers.length / 500)) };
  handlers.spotter_list = handlers.spotter_list || ((n) => okEnv({ offers: offers.slice(n * 500, (n + 1) * 500), total: offers.length, page: n, pages: page.pages }));
  return okEnv({ page, settings: { targets: { titles: ['sales'] }, resume_id: null, view }, resumes: [], rescore_task: null });
}

let viewCount = 0;
async function openView() {
  const host = document.createElement('div');
  host.style.cssText = 'position:absolute; left:-3000px; top:0; width:1180px; height:800px';
  document.body.append(host);
  // a new profile each time: the view remembers its filters per profile while the app runs
  viewCount += 1;
  host.append(renderSpotter({ state: { active: { id: `p${viewCount}`, name: 'Test' } }, go: () => {}, setAi: () => {} }));
  await until(() => host.querySelector('.sp-body'), 'the view');
  return host;
}

test('views toggle: Cards then Table, remembered through the API', async () => {
  reset();
  handlers.spotter_overview = () => overview(indexOffers([offer(1), offer(2), offer(3)]));
  handlers.spotter_set_view = (view) => okEnv(view);
  const host = await openView();
  try {
    assert(host.querySelector('.sp-table'), 'table first');
    host.querySelector('#sp-view-cards').click();
    await until(() => host.querySelector('.sp-cards'), 'cards');
    assert(!host.querySelector('.sp-table'), 'the table is gone');
    assertEqual(calls.filter((c) => c[0] === 'spotter_set_view').map((c) => c[1]), [['cards']]);
    host.querySelector('#sp-view-table').click();
    await until(() => host.querySelector('.sp-table'), 'table again');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('views: a profile that chose Cards opens on Cards', async () => {
  reset();
  handlers.spotter_overview = () => overview([offer(1)], 'cards');
  const host = await openView();
  try {
    assert(host.querySelector('.sp-cards .sp-card'), 'cards');
    assert(host.querySelector('#sp-view-cards').checked);
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('empty state: two sentences and the paste box open; no filters', async () => {
  reset();
  handlers.spotter_overview = () => overview([]);
  const host = await openView();
  try {
    const empty = host.querySelector('.sp-empty-state');
    assert(!empty.hidden, 'shown');
    const sentences = empty.querySelector('p').textContent.split(/(?<=\.)\s+/).filter(Boolean);
    assertEqual(sentences.length, 2);
    assert(host.querySelector('#sp-paste'), 'the paste box is open');
    assert(host.querySelector('.sp-filters').hidden, 'no filters');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('search is debounced, then filters; selecting shows the bulk actions', async () => {
  reset();
  handlers.spotter_overview = () => overview(many(40));
  const host = await openView();
  try {
    const search = host.querySelector('#sp-search');
    search.value = 'sales role 17';
    search.dispatchEvent(new Event('input'));
    assert(host.querySelectorAll('tr.sp-row').length > 1, 'not filtered on the keystroke itself');
    await until(() => host.querySelectorAll('tr.sp-row').length === 1, 'one row');
    assertEqual(host.querySelector('.sp-count').textContent, '1 of 40 offers');
    host.querySelector('tr.sp-row .sp-check').click();
    assert(!host.querySelector('.sp-selection').hidden, 'bulk actions');
    assertEqual(host.querySelector('.sp-selection-text').textContent, '1 selected');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('opening an offer shows the sheet; Escape closes it', async () => {
  reset();
  const list = indexOffers([offer(1), offer(2)]);
  handlers.spotter_overview = () => overview(list);
  handlers.spotter_get = (id) => okEnv({ ...list.find((o) => o.id === id), description: 'Text' });
  const host = await openView();
  try {
    host.querySelector('tr[data-id="o2"] .sp-open').click();
    await until(() => host.querySelector('.sp-sheet'), 'the sheet');
    assertEqual(host.querySelector('.sp-sheet-title').textContent, 'Sales role 2');
    assert(host.querySelector('tr[data-id="o2"]').classList.contains('is-open'));
    host.querySelector('.sp-sheet').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await until(() => !host.querySelector('.sp-sheet'), 'closed');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('Write a cover letter opens Tailor on "Cover letter" for the offer\'s job ad', async () => {
  reset();
  const list = indexOffers([offer(1)]);
  handlers.spotter_overview = () => overview(list);
  handlers.spotter_get = (id) => okEnv({ ...list.find((o) => o.id === id), description: 'Text' });
  handlers.spotter_tailor = () => okEnv({ job_ad_id: 'ad7' });
  const host = document.createElement('div');
  host.style.cssText = 'position:absolute; left:-3000px; top:0; width:1180px; height:800px';
  document.body.append(host);
  viewCount += 1;
  const went = [];
  host.append(renderSpotter({ state: { active: { id: `p${viewCount}`, name: 'Test' } }, go: (...args) => went.push(args), setAi: () => {} }));
  try {
    await until(() => host.querySelector('.sp-body'), 'the view');
    host.querySelector('tr[data-id="o1"] .sp-open').click();
    await until(() => host.querySelector('[data-action="letter"]'), 'the sheet');
    host.querySelector('[data-action="letter"]').click();
    await until(() => went.length, 'the Tailor screen');
    assertEqual(went[0], ['tailor', { jobAdId: 'ad7', choice: 'letter' }]);
    assertEqual(calls.filter((c) => c[0] === 'spotter_tailor').map((c) => c[1]), [['o1']]);
  } finally {
    leaveSpotter();
    host.remove();
  }
});

// ---------- fix round 1 ----------

test('the list comes in pages: every page is asked for, an offer met twice is kept once', async () => {
  reset();
  const all = many(1203);
  handlers.spotter_list = (n) => okEnv({ offers: all.slice(n * 500, (n + 1) * 500).concat(n === 1 ? [all[0]] : []), total: 1203, page: n, pages: 3 });
  const loaded = await loadPages();
  assertEqual(loaded.length, 1203);
  assertEqual(calls.filter((c) => c[0] === 'spotter_list').map((c) => c[1][0]), [0, 1, 2]);
});

test('a view of 1,200 offers loads the other pages after the first', async () => {
  reset();
  handlers.spotter_overview = () => overview(many(1200));
  const host = await openView();
  try {
    await until(() => host.querySelector('.sp-count').textContent.includes('1,200'), 'all pages');
    host.querySelector('#sp-filter-stage').value = 'all';
    host.querySelector('#sp-filter-stage').dispatchEvent(new Event('change'));
    assertEqual(host.querySelector('.sp-count').textContent, '1,200 offers');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('one offer changed: its row is replaced where it is, its adjustment kept', () => {
  const list = indexOffers([offer(1, { adjustment: 8, adjust_reasons: [{ key: 'like_self', points: 8 }], quick_score: 50 }), offer(2)]);
  const row = replaceOffer(list, { ...offer(1, { stage: 'interview', quick_score: 60 }), description: 'text', adjustment: undefined });
  assertEqual(list.length, 2);
  assertEqual(list[0].stage, 'interview');
  assertEqual(row.rank_score, 68);
  assert(!('description' in list[0]), 'no full text kept in the list');
});

test('a stage change updates the row without reading the whole list again', async () => {
  reset();
  const list = indexOffers([offer(1), offer(2)]);
  handlers.spotter_overview = () => overview(list);
  handlers.spotter_get = (id) => okEnv({ ...list.find((o) => o.id === id), description: 'Text' });
  handlers.spotter_set_stage = (id, stage) => okEnv({ ...list.find((o) => o.id === id), stage, description: 'Text' });
  const host = await openView();
  try {
    host.querySelector('tr[data-id="o1"] .sp-open').click();
    await until(() => host.querySelector('#sp-sheet-stage'), 'the sheet');
    const before = calls.filter((c) => c[0] === 'spotter_list').length;
    const stage = host.querySelector('#sp-sheet-stage');
    stage.value = 'interview';
    stage.dispatchEvent(new Event('change'));
    await until(() => host.querySelector('tr[data-id="o1"] .sp-stage').textContent === 'Interview', 'the row');
    assertEqual(calls.filter((c) => c[0] === 'spotter_list').length, before, 'no list reload');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('sheet: Applied chosen from Interview, Offer or Rejected is a plain move, no form', async () => {
  for (const from of ['interview', 'offer', 'rejected']) {
    const acted = [];
    const sheet = renderSheet(offer(3, { stage: from, description: '' }), { onClose() {}, act: async (name, o, el, value) => { acted.push([name, value]); } });
    const host = mount(sheet);
    try {
      assert(!sheet.querySelector('[data-action="applied"]'), `no Mark as applied at ${from}`);
      const stage = sheet.querySelector('#sp-sheet-stage');
      stage.value = 'applied';
      stage.dispatchEvent(new Event('change'));
      await until(() => acted.length, 'the change');
      assertEqual(acted[0], ['stage', 'applied']);
    } finally {
      host.remove();
    }
  }
});

test('a refused repeat is named; too many dropped files are said', async () => {
  assertEqual(resultLine({ added: [], duplicates: 2, duplicate_titles: ['Sales Manager · Nordvik Pumps', 'Buyer'] }),
    'These 2 offers are already in your list. Already in your list: Sales Manager · Nordvik Pumps ; Buyer.');
  reset();
  handlers.spotter_add_dropped = () => okEnv({ added: [], duplicates: 0, found: 0 });
  const card = intakeCard({ onAdded() {}, onClose() {} });
  const host = mount(card.element);
  try {
    const files = Array.from({ length: 23 }, (_, i) => [`offer-${i}.txt`, `Offer ${i} text`, 'text/plain']);
    const reads = await dropFiles(card.element, files);
    assertEqual(reads, files.slice(0, 20).map(([name]) => name));
    assertEqual(calls.filter((c) => c[0] === 'spotter_add_dropped').length, 20);
    assertEqual(card.element.querySelector('.sp-intake-results li.is-error').textContent,
      '3 more files were not read: at most 20 files at a time. Add them in another go.');
  } finally {
    host.remove();
  }
});

test('bulk archive of more than 2,000 selected offers goes in batches', async () => {
  reset();
  const list = many(2300).map((o) => ({ ...o, stage: 'new' }));
  handlers.spotter_overview = () => overview(list);
  handlers.spotter_archive = (ids) => (ids.length > 2000 ? failEnv('bad_request', 'too many') : okEnv({ archived: ids.length }));
  const host = await openView();
  try {
    await until(() => host.querySelector('.sp-count').textContent.includes('2,300'), 'all pages');
    host.querySelector('th.sp-col-check .sp-check').click();
    await until(() => host.querySelector('.sp-selection-text').textContent === '2,300 selected', 'selected');
    Array.from(host.querySelectorAll('.sp-selection button')).find((b) => b.textContent === 'Archive').click();
    await until(() => host.querySelector('.sp-notice').textContent === '2,300 offers archived.', 'archived');
    assertEqual(calls.filter((c) => c[0] === 'spotter_archive').map((c) => c[1][0].length), [2000, 300]);
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('pages come in stored order; the view ranks them by score', async () => {
  reset();
  const list = many(620).map((o, i) => ({ ...o, quick_score: i % 97, rank_score: i % 97 }));
  handlers.spotter_overview = () => overview(list); // stored order, not ranked
  const host = await openView();
  try {
    await until(() => host.querySelector('.sp-count').textContent.includes('620'), 'all pages');
    const scores = Array.from(host.querySelectorAll('tr[data-id]')).slice(0, 5).map((tr) => tr.dataset.id);
    const best = list.filter((o) => o.rank_score === 96).map((o) => o.id);
    assert(best.includes(scores[0]), `the best offer first, got ${scores[0]}`);
  } finally {
    leaveSpotter();
    host.remove();
  }
});

test('a later bulk batch that fails: the list is read again, then the error is said', async () => {
  reset();
  const list = many(2300).map((o) => ({ ...o, stage: 'new' }));
  handlers.spotter_overview = () => overview(list);
  handlers.spotter_archive = (ids) => (ids.length === 2000 ? okEnv({ archived: 2000 }) : failEnv('internal', 'The disk is full'));
  const host = await openView();
  try {
    await until(() => host.querySelector('.sp-count').textContent.includes('2,300'), 'all pages');
    const before = calls.filter((c) => c[0] === 'spotter_list').length;
    host.querySelector('th.sp-col-check .sp-check').click();
    Array.from(host.querySelectorAll('.sp-selection button')).find((b) => b.textContent === 'Archive').click();
    await until(() => host.querySelector('.sp-notice').textContent === i18n.t('error.internal'), () => `the error (${host.querySelector('.sp-notice').textContent})`);
    assert(calls.filter((c) => c[0] === 'spotter_list').length > before, 'the list was read again');
    const listIndex = calls.map((c) => c[0]).lastIndexOf('spotter_list');
    const archiveIndex = calls.map((c) => c[0]).lastIndexOf('spotter_archive');
    assert(listIndex > archiveIndex, 'read again after the failed batch');
  } finally {
    leaveSpotter();
    host.remove();
  }
});

// ---------- fit at the app window's widths ----------

for (const ui of ['fr', 'en']) {
  for (const width of [1100, 1280]) {
    test(`fit: in ${ui === 'fr' ? 'French' : 'English'} at ${width} px, the menu and the Job Spotter tool rows fit`, async () => {
      const frame = document.createElement('iframe');
      frame.style.cssText = `width: ${width}px; height: 800px; border: 0; position: absolute; left: -${width + 50}px; top: 0`;
      frame.src = `/tests/spotter_frame.html?lang=${ui}&ui=${ui}&splash=0`;
      document.body.appendChild(frame);
      try {
        await until(() => frame.contentWindow && frame.contentWindow.__measure, 'the frame', 10000);
        const result = await frame.contentWindow.__measure;
        assertEqual(result.problems, [], `at ${width} px (window ${result.window}; menu ${result.menu.join(' | ')})`);
        assert(result.menu.includes(ui === 'fr' ? "Repérage d'offres" : 'Job Spotter'), `the menu has the section: ${result.menu.join(' | ')}`);
      } finally {
        frame.remove();
      }
    });
  }
}

test('targets: the résumé select is grouped by industry, keeps the saved résumé, else None', async () => {
  const { openTargets } = await import('/js/spotter/targets.js');
  const resumes = [
    { id: 'r2', title: 'CV energy', company: 'Orbis Invented', role: 'Analyst', industry: 'Energy', language: 'en', updated_at: '2026-12-05T10:00:00' },
    { id: 'r1', title: 'CV bank', company: 'Calder Invented', role: 'Risk Associate', industry: 'Banking', language: 'fr', updated_at: '2026-12-01T10:00:00' },
  ];
  for (const [saved, expected] of [['r1', 'r1'], ['gone', '']]) {
    openTargets({ settings: { targets: {}, resume_id: saved }, resumes, onSaved() {} });
    const select = await until(() => document.querySelector('#sp-t-resume'), 'the targets form');
    assertEqual(Array.from(select.querySelectorAll('optgroup')).map((g) => g.label), ['Banking', 'Energy']);
    assertEqual(select.value, expected, saved);
    if (expected) assertEqual(select.selectedOptions[0].textContent, `${t('docs.company_role', { company: 'Calder Invented', role: 'Risk Associate' })} · FR`);
    Array.from(document.querySelectorAll('.dialog button')).find((b) => b.textContent === t('spotter.cancel')).click();
    await until(() => !document.querySelector('#sp-t-resume'), 'closed');
  }
});

run();
