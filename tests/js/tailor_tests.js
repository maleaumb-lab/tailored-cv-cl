// Tests for "Tailor a résumé to a job ad": the step rules (tailor_logic.js), the result summary
// (tailor.js) and the facts-to-check notice of the editor (facts_notice.js). Invented data only.
import { test, assert, assertEqual, run } from './harness.js';
import * as logic from '/js/tailor/tailor_logic.js';
import { resultView } from '/js/tailor/tailor.js';
import { factsNotice } from '/js/tailor/facts_notice.js';
import { jobAdsList, removalText } from '/js/tailor/job_ad_card.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const t = i18n.t;

const DOCS = [
  { id: 'd3', title: 'CV FR', language: 'fr', updated_at: '2026-12-08T10:00:00' },
  { id: 'd2', title: 'CV EN new', language: 'en', updated_at: '2026-12-07T10:00:00' },
  { id: 'd1', title: 'CV EN old', language: 'en', updated_at: '2026-12-01T10:00:00' },
];

// ---------- validation ----------

test('the job step needs the ad text, within the limits', () => {
  assertEqual(logic.checkAdFields({ text: '   ' }), { text: 'tailor.job.error_empty' });
  assertEqual(logic.checkAdFields({ text: 'An ad', company: 'Nordvik' }), {});
  assertEqual(logic.checkAdFields({ text: 'x'.repeat(20001) }), { text: 'tailor.job.error_long' });
  assertEqual(logic.checkAdFields({ text: 'ok', role: 'r'.repeat(121) }), { role: 'tailor.job.error_field_long' });
  assertEqual(Object.keys(logic.checkAdFields({ text: 'ok', company: 'é'.repeat(120) })), []);
});

test('the angle fields are optional, 2,000 characters each', () => {
  assertEqual(logic.checkInputs({}), {});
  assertEqual(logic.checkInputs({ emphasis: 'x'.repeat(2000), angle: '', notes: 'y' }), {});
  assertEqual(logic.checkInputs({ notes: 'x'.repeat(2001) }), { notes: 'tailor.angle.error_long' });
});

test('a dropped file is checked before it is read', () => {
  logic.precheckFile({ name: 'ad.PDF', size: 10 });
  logic.precheckFile({ name: 'ad.md', size: 10 });
  const codes = [];
  for (const file of [{ name: 'ad.pages', size: 10 }, { name: 'ad.txt', size: 11 * 1024 * 1024 }, { name: 'ad.txt', size: 0 }, { name: 'ad', size: 3 }]) {
    try {
      logic.precheckFile(file);
      codes.push('ok');
    } catch (exc) {
      codes.push(exc.code);
    }
  }
  assertEqual(codes, ['bad_type', 'too_big', 'no_text', 'bad_type']);
  assertEqual(logic.adErrorKey('bad_type'), 'tailor.file.bad_type');
  assertEqual(logic.adErrorKey('too_big'), 'tailor.file.too_big');
  assertEqual(logic.adErrorKey('no_text'), 'error.no_text');
  for (const key of ['tailor.file.bad_type', 'tailor.file.too_big', 'error.no_text', 'error.unreadable']) {
    assert(t(key) !== key, key);
  }
});

// ---------- defaults ----------

test('the résumé to start from: the newest in the ad language, else the newest', () => {
  assertEqual(logic.defaultBase(DOCS, 'en'), 'd2');
  assertEqual(logic.defaultBase(DOCS, 'fr'), 'd3');
  assertEqual(logic.defaultBase(DOCS, ''), 'd3');
  assertEqual(logic.defaultBase(DOCS.slice(1), 'fr'), 'd2');
  assertEqual(logic.defaultBase([], 'en'), null);
});

test('the language notice says what will happen and whether another résumé exists', () => {
  assertEqual(logic.languageNotice('en', 'en', DOCS), null);
  assertEqual(logic.languageNotice('', 'fr', DOCS), null);
  assertEqual(logic.languageNotice('fr', 'en', DOCS).key, 'tailor.angle.language_other');
  assertEqual(logic.languageNotice('fr', 'en', DOCS.slice(1)).key, 'tailor.angle.language_none');
  const notice = logic.languageNotice('fr', 'en', DOCS);
  const text = t(notice.key, { ad: t(notice.vars.ad), resume: t(notice.vars.resume) });
  assert(text.includes(t('tailor.lang.fr')) && text.includes(t('tailor.lang.en')), text);
});

test('only the job fields that changed are sent', () => {
  const ad = { company: 'Nordvik Pumps', role: 'Export Sales Manager', industry: null, language: 'en', text: 'Ad text' };
  assertEqual(logic.changedFields(ad, { company: 'Nordvik Pumps', role: 'Export Sales Manager', industry: '', language: 'en', text: 'Ad text' }), {});
  assertEqual(logic.changedFields(ad, { company: ' Nordvik ', role: 'Export Sales Manager', industry: 'Pumps', language: 'fr', text: 'Ad text v2' }), {
    company: 'Nordvik', industry: 'Pumps', language: 'fr', text: 'Ad text v2',
  });
});

test('steps follow the record', () => {
  assertEqual(logic.stepOf(null), 1);
  assertEqual(logic.stepOf({ status: 'draft' }), 2);
  assertEqual(logic.stepOf({ status: 'failed' }), 2);
  assertEqual(logic.stepOf({ status: 'done' }), 3);
});

test('the request size is rounded like a person would say it', () => {
  assertEqual(logic.aboutChars(812), 812);
  assertEqual(logic.aboutChars(9865), 9900);
  assertEqual(logic.aboutChars(12049), 12000);
  assertEqual(logic.aboutChars(-3), 0);
});

// ---------- the summary counts ----------

test('summary lines: one per change, with one/many wording', () => {
  const lines = logic.summaryLines({
    summary_rewritten: true, title_changed: true, bullets_rewritten: 4, bullets_reordered: 1,
    bullets_removed: 2, entries_hidden: 0, entries_shown: 1, tags_reordered: 2, sections_reordered: true,
  });
  assertEqual(lines.map((l) => l.key), [
    'tailor.result.summary', 'tailor.result.title', 'tailor.result.rewritten_many', 'tailor.result.reordered_one',
    'tailor.result.removed_many', 'tailor.result.shown_one', 'tailor.result.tags_many', 'tailor.result.sections',
  ]);
  assertEqual(lines[2].count, 4);
  for (const line of lines) assert(t(line.key, { count: line.count }) !== line.key, line.key);
  assertEqual(logic.summaryLines({}).map((l) => l.key), ['tailor.result.nothing']);
  assertEqual(logic.summaryLines(null).map((l) => l.key), ['tailor.result.nothing']);
});

test('every one/many key exists in English and French', async () => {
  const fr = await (await fetch('/i18n/fr.json')).json();
  const en = await (await fetch('/i18n/en.json')).json();
  for (const base of ['rewritten', 'reordered', 'removed', 'hidden', 'shown', 'tags']) {
    for (const n of [1, 2]) {
      const key = logic.plural(`tailor.result.${base}`, n);
      assert(key in en && key in fr, key);
    }
  }
  for (const kind of logic.CHECK_KINDS) assert(`tailor.check.kind.${kind}` in en && `tailor.check.kind.${kind}` in fr, kind);
});

// ---------- the result ----------

const RECORD = {
  id: 't1',
  status: 'done',
  result_document_id: 'doc9',
  job_ad: { company: 'Nordvik Pumps', role: 'Export Sales Manager' },
  gaps: ['The ad asks for SAP; the résumé does not show it.', '<b>Portuguese</b>'],
  checks: [
    { path: 'sections.s2.entries.e4.bullets.b12.text', text: 'SAP', kind: 'name', snippet: 'Kept Salesforce and SAP clean', where: 'Experience · Sales Representative, Alder & Finch' },
    { path: 'header.title', text: 'Export Sales Manager', kind: 'name', snippet: 'Export Sales Manager', where: '' },
  ],
  summary: {
    stats: { summary_rewritten: true, bullets_rewritten: 2, bullets_removed: 1 },
    removed: [{ path: 'sections.s2.entries.e2.bullets.b2.text', id: 'b2', text: 'Led a team of five account managers.', where: 'Experience · International Sales Manager, Harbourline Logistics' }],
    kept_fields: [{ path: 'sections.s2.entries.e2.organisation', field: 'organisation', proposed: 'Harbourline Group', kept: 'Harbourline Logistics', where: 'Experience' }],
    restored_hidden: [{ kind: 'entry', id: 'e4', title: 'Sales Representative · Alder & Finch' }],
    dropped: [{ kind: 'bullet', id: 'b999', text: 'Implemented SAP across twelve countries.', reason: 'unknown' }],
    shown: [],
    placeholders: [{ path: 'sections.s1.entries.e1.text', text: '[E-MAIL]' }],
    changes: ['Led with distributor work.'],
  },
};

test('the result lists what changed, the facts to check, the gaps and what was kept', () => {
  let opened = null;
  const view = resultView(RECORD, { onOpen: (id) => { opened = id; } });
  document.body.append(view);
  const text = view.textContent;
  assert(text.includes(t('tailor.result.summary')), 'summary line');
  assert(text.includes(t('tailor.result.rewritten_many', { count: 2 })), 'rewritten');
  assertEqual(view.querySelectorAll('.tailor-check').length, 2);
  assert(text.includes('SAP') && text.includes('Alder & Finch'), 'check and where');
  assert(text.includes(t('tailor.where.headline')), 'the headline is named by the interface');
  assertEqual(view.querySelectorAll('.tailor-gaps li').length, 2);
  assert(text.includes('<b>Portuguese</b>') && !view.querySelector('.tailor-gaps b'), 'AI text is text, never markup');
  assert(text.includes('Harbourline Group') && text.includes('Harbourline Logistics'), 'kept field');
  assert(text.includes('Led a team of five account managers.'), 'removed bullet');
  assert(text.includes('Implemented SAP across twelve countries.'), 'dropped text');
  assert(text.includes('[E-MAIL]'), 'altered placeholder');
  const open = view.querySelector('.tailor-open');
  assert(open && open.classList.contains('btn-primary'), 'open button');
  open.click();
  assertEqual(opened, 'doc9');
  view.remove();
});

test('a result with nothing to check says so', () => {
  const view = resultView({ ...RECORD, checks: [], gaps: [], summary: { stats: {} } }, { onOpen() {} });
  assert(view.textContent.includes(t('tailor.result.no_checks')));
  assertEqual(view.querySelectorAll('.tailor-check').length, 0);
});

// ---------- the editor notice ----------

test('the facts notice lists each fact with a Go to button, and can be dismissed', () => {
  const went = [];
  let dismissed = false;
  const notice = factsNotice(RECORD, { onGo: (path) => went.push(path), onDismiss: () => { dismissed = true; } });
  assert(notice, 'a notice');
  const buttons = notice.querySelectorAll('.tailor-facts-go');
  assertEqual(buttons.length, 2);
  buttons[0].click();
  assertEqual(went, ['sections.s2.entries.e4.bullets.b12.text']);
  notice.querySelector('.tailor-facts-dismiss').click();
  assert(dismissed, 'dismissed');
  assertEqual(factsNotice({ ...RECORD, checks: [] }, { onGo() {}, onDismiss() {} }), null);
  assertEqual(factsNotice(null, { onGo() {}, onDismiss() {} }), null);
});

// ---------- fix round 1 ----------

test('a changed placeholder is a fact to check in the result and the editor notice', () => {
  const record = {
    ...RECORD,
    checks: [{ path: 'sections.s2.entries.e2.bullets.b1.text', text: '[EMAIL 3]', kind: 'placeholder', snippet: 'Write to [EMAIL 3].', where: 'Experience · International Sales Manager' }],
    summary: { ...RECORD.summary, repair_notes: ['Truncated 1 text(s) that were over the limit'] },
  };
  assert(logic.CHECK_KINDS.includes('placeholder'), 'kind known');
  const view = resultView(record, { onOpen() {} });
  const fact = view.querySelector('.tailor-check-fact').textContent;
  assert(fact.includes('[EMAIL 3]') && fact.includes(t('tailor.check.kind.placeholder')), fact);
  assert(view.textContent.includes('Truncated 1 text(s) that were over the limit'), 'repair note shown');
  const went = [];
  const notice = factsNotice(record, { onGo: (p) => went.push(p), onDismiss() {} });
  assert(notice.textContent.includes('[EMAIL 3]'), 'in the editor notice');
  notice.querySelector('.tailor-facts-go').click();
  assertEqual(went, ['sections.s2.entries.e2.bullets.b1.text']);
});

test('the saved job ads list removes an ad', async () => {
  const removed = [];
  const ads = [
    { id: 'a1', company: 'Calvane Pumps', role: 'Export Sales Manager', created_at: '2026-12-08T10:00:00' },
    { id: 'a2', company: null, role: null, source_name: 'ad.pdf', created_at: '2026-12-07T10:00:00' },
  ];
  const block = jobAdsList(ads, { remove: async (id) => { removed.push(id); } });
  document.body.append(block);
  assertEqual(block.querySelectorAll('.tailor-ad-row').length, 2);
  assert(block.textContent.includes('Calvane Pumps · Export Sales Manager') && block.textContent.includes('ad.pdf'));
  block.querySelector('.tailor-ad-row .tailor-ad-remove').click();
  await new Promise((r) => setTimeout(r, 0));
  assertEqual(removed, ['a1']);
  assertEqual(block.querySelectorAll('.tailor-ad-row').length, 1);
  block.remove();
  assertEqual(jobAdsList([], { remove: async () => {} }), null);
});

test('removing a saved job ad asks first and keeps it on Cancel', async () => {
  const removed = [];
  const asked = [];
  let answer = false;
  const ads = [{ id: 'a1', company: 'Calvane Pumps', role: 'Export Sales Manager', created_at: '2026-12-08T10:00:00' }];
  const block = jobAdsList(ads, {
    confirm: async (ad, name) => { asked.push([ad.id, name]); return answer; },
    remove: async (id) => { removed.push(id); },
  });
  document.body.append(block);
  const button = block.querySelector('.tailor-ad-remove');
  button.click();
  await new Promise((r) => setTimeout(r, 0));
  assertEqual(asked, [['a1', 'Calvane Pumps · Export Sales Manager']]);
  assertEqual(removed, [], 'Cancel removes nothing');
  assert(!button.disabled, 'the button works again');
  answer = true;
  button.click();
  await new Promise((r) => setTimeout(r, 0));
  assertEqual(removed, ['a1']);
  block.remove();
});

test('the removal question counts what goes with the ad', () => {
  const full = removalText('Calvane Pumps', { finished: 2, checks: 1, unfinished: 1 });
  assertEqual(full.lead, t('tailor.ads.confirm_lead', { name: 'Calvane Pumps' }));
  assertEqual(full.items, ['2 finished tailorings', 'the note “Facts to check” of the tailored résumés (1 fact)', '1 tailoring in progress']);
  assertEqual(full.keep, 'The résumés made from it stay.');
  const alone = removalText('Calvane Pumps', { finished: 0, checks: 0, unfinished: 0 });
  assertEqual(alone.items, []);
  assertEqual(alone.keep, '');
  assert(alone.lead.includes('only the ad is removed'), alone.lead);
});

test('a line whose rewrite was refused for a moved contact says so and shows the original line', () => {
  const check = { path: 'sections.s2.entries.e2.bullets.b1.text', text: '[ADDRESS 2]', kind: 'moved_placeholder', snippet: 'Grew export revenue from 6.2 to 9.4 million euros.', where: 'Experience · International Sales Manager' };
  assert(logic.CHECK_KINDS.includes('moved_placeholder'), 'kind known');
  const notice = factsNotice({ ...RECORD, checks: [check] }, { onGo() {}, onDismiss() {} });
  assert(notice.textContent.includes("the AI's rewrite of this line was not used, because it moved your contact details here; your original line was kept"), notice.textContent);
  assert(notice.textContent.includes('Grew export revenue from 6.2 to 9.4 million euros.'), 'the original line');
  const view = resultView({ ...RECORD, checks: [check] }, { onOpen() {} });
  assert(view.querySelector('.tailor-check-fact').textContent.includes(t('tailor.check.kind.moved_placeholder')), 'in the result too');
});

run();
