// Tests for "Tailor a résumé to a job ad": the step rules (tailor_logic.js), the result summary
// (tailor.js) and the facts-to-check notice of the editor (facts_notice.js). Invented data only.
import { test, assert, assertEqual, run } from './harness.js';
import * as logic from '/js/tailor/tailor_logic.js';
import { resultView } from '/js/tailor/tailor.js';
import { factLine, factNote, factsNotice } from '/js/tailor/facts_notice.js';
import { h } from '/js/dom.js';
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

// ---------- Write a cover letter for a job ad ----------

const LETTER_CHECKS = [
  { path: 'paragraphs.p2.text', text: 'SAP', kind: 'from_ad', snippet: 'I have used SAP for years.', where: '', paragraph: 2 },
  { path: 'paragraphs.p1.text', text: 'Calder Valves', kind: 'other_letter', snippet: 'I admire Calder Valves.', where: '', paragraph: 1 },
  { path: '', text: 'Mr Invented Manager', kind: 'recipient', snippet: '', where: '' },
];
const BOTH = {
  ...RECORD,
  choice: 'both',
  letter_document_id: 'let7',
  parts: { resume: 'done', letter: 'done' },
  letter: { checks: LETTER_CHECKS, words: 274, recipient_dropped: [{ text: 'Mr Invented Manager', reason: 'not_in_ad' }] },
};

test('the choice keeps Résumé exactly as before and adds the letter fields otherwise', () => {
  const typed = { emphasis: ' x ', angle: '', notes: '', topics: ['skills'], hook: 'h', voice_ids: ['a'] };
  assertEqual(logic.cleanInputs({ ...typed, choice: 'resume' }), { emphasis: 'x', angle: '', notes: '', topics: ['skills'] });
  assertEqual(logic.cleanInputs(typed), { emphasis: 'x', angle: '', notes: '', topics: ['skills'] });
  assertEqual(logic.cleanInputs({ ...typed, choice: 'both', hook: '  two\n lines ', voice_ids: ['a', 'b', 'c'], length: 'epic' }), {
    emphasis: 'x', angle: '', notes: '', topics: ['skills'],
    choice: 'both', hook: 'two lines', length: 'standard', letter_language: '', base_letter_id: null, voice_ids: ['a', 'b'],
  });
  assertEqual(logic.checkInputs({ choice: 'letter', hook: 'x'.repeat(301) }), { hook: 'tailor.letter.error_hook' });
  assertEqual(logic.checkInputs({ choice: 'resume', hook: 'x'.repeat(301) }), {});
});

test('the choice step: its default, its button, two voice examples at most, the letter language', () => {
  assertEqual(logic.startChoice({ default_choice: 'resume' }), 'resume');
  assertEqual(logic.startChoice({}), 'both');
  assertEqual(logic.startChoice({ default_choice: 'resume' }, 'letter'), 'letter');
  assertEqual(['resume', 'letter', 'both'].map(logic.goKey), ['tailor.angle.go', 'tailor.angle.go_letter', 'tailor.angle.go_both']);
  let ids = logic.toggleVoice([], 'a', true);
  ids = logic.toggleVoice(ids, 'b', true);
  ids = logic.toggleVoice(ids, 'c', true);
  assertEqual(ids, ['b', 'c']);
  assertEqual(logic.toggleVoice(ids, 'b', false), ['c']);
  assertEqual(logic.letterLanguage('fr', 'en'), 'fr');
  assertEqual(logic.letterLanguage('', 'fr'), 'fr');
  assertEqual(logic.letterLanguage(null, null), 'en');
  for (const key of ['tailor.choice.title', 'tailor.choice.resume', 'tailor.choice.letter', 'tailor.choice.both', 'tailor.angle.go_both', 'tailor.letter.voice_hint']) {
    assert(t(key) !== key, key);
  }
});

test('a "Both" result shows the letter, its facts to check and the résumé', () => {
  let letter = null;
  const view = resultView(BOTH, { onOpen() {}, onOpenLetter: (id) => { letter = id; } });
  document.body.append(view);
  assertEqual(view.querySelector('.tailor-panel-title').textContent, t('tailor.result.title_both'));
  const block = view.querySelector('.tailor-letter');
  assert(block && block.classList.contains('has-checks'), 'the letter block');
  const facts = Array.from(block.querySelectorAll('.tailor-check-fact')).map((el) => el.textContent);
  assertEqual(facts.length, 3);
  assert(facts[0].includes(t('tailor.check.kind.from_ad')) && facts[0].includes(t('tailor.where.paragraph', { n: 2 })), facts[0]);
  assert(facts[1].includes(t('tailor.check.kind.other_letter')), facts[1]);
  assert(facts[2].includes('Mr Invented Manager') && facts[2].includes(t('tailor.check.kind.recipient')), facts[2]);
  assertEqual(facts[2].split('left out').length - 1, 1, `"left out" said once: ${facts[2]}`);
  assert(block.textContent.includes(t('tailor.letter.words', { count: 274 })), 'word count');
  block.querySelector('.tailor-open-letter').click();
  assertEqual(letter, 'let7');
  assert(view.querySelector('.tailor-checks'), 'the résumé part is there too');
  assert(!view.querySelector('.tailor-write-letter'), 'no "Write a cover letter" when there is one');
  assertEqual(view.querySelector('.tailor-letter-pages').children.length, 0);
  view.remove();
});

test('a letter running onto a second page says so, with Open in the editor', () => {
  let opened = null;
  const view = resultView(BOTH, { onOpen() {}, onOpenLetter: (id) => { opened = id; }, letterPagesCount: 2 });
  const box = view.querySelector('.tailor-letter-pages');
  assert(box.textContent.includes(t('tailor.letter.second_page', { pages: 2 })), box.textContent);
  box.querySelector('button').click();
  assertEqual(opened, 'let7');
});

test('a letter-only result opens the letter from its head', () => {
  let opened = null;
  const record = { ...BOTH, choice: 'letter', result_document_id: null, parts: { resume: null, letter: 'done' }, checks: [], summary: { changes: [] } };
  const view = resultView(record, { onOpen() { opened = 'resume'; }, onOpenLetter: (id) => { opened = id; } });
  assertEqual(view.querySelector('.tailor-panel-title').textContent, t('tailor.result.title_letter'));
  assert(!view.querySelector('.tailor-checks'), 'no résumé part');
  view.querySelector('.tailor-open').click();
  assertEqual(opened, 'let7');
});

test('"Both" with the letter refused keeps the résumé and asks again only for the letter', () => {
  const record = {
    ...RECORD, choice: 'both', status: 'failed', letter_document_id: null, letter: null,
    parts: { resume: 'done', letter: 'pending' }, error: 'letter.paragraphs: needs 2 to 6 paragraphs (1 given)',
  };
  assertEqual(logic.partsOf(record).retry, 'letter');
  assertEqual(logic.stepOf(record), 3);
  let asked = 0;
  const view = resultView(record, { onOpen() {}, onRetry: () => { asked += 1; } });
  assertEqual(view.querySelector('.tailor-panel-title').textContent, t('tailor.result.title_partial'));
  assert(view.textContent.includes(t('tailor.result.partial_letter')), 'says what happened');
  assert(view.textContent.includes('needs 2 to 6 paragraphs'), 'the problem');
  const again = view.querySelector('.tailor-retry');
  assertEqual(again.textContent, t('tailor.result.retry_letter'));
  again.click();
  assertEqual(asked, 1);
  assert(!view.querySelector('.tailor-letter'), 'no letter yet');
});

test('a finished résumé offers "Write a cover letter for this job"', () => {
  let asked = false;
  const view = resultView({ ...RECORD, choice: 'resume', parts: { resume: 'done', letter: null } }, { onOpen() {}, onWriteLetter: () => { asked = true; } });
  const button = view.querySelector('.tailor-write-letter');
  assertEqual(button.textContent, t('tailor.result.write_letter'));
  button.click();
  assert(asked, 'asked');
});

test('the editor notice of a letter lists the letter facts; a left-out recipient has no Go to', () => {
  const went = [];
  const notice = factsNotice(BOTH, { documentId: 'let7', onGo: (path) => went.push(path), onDismiss() {} });
  assert(notice.textContent.includes(t('tailor.facts.title_letter', { count: 3 })), notice.textContent);
  assertEqual(notice.querySelectorAll('.tailor-facts-item').length, 3);
  const buttons = notice.querySelectorAll('.tailor-facts-go');
  assertEqual(buttons.length, 2);
  buttons[0].click();
  assertEqual(went, ['paragraphs.p2.text']);
  const resumeNotice = factsNotice(BOTH, { documentId: 'doc9', onGo() {}, onDismiss() {} });
  assertEqual(resumeNotice.querySelectorAll('.tailor-facts-item').length, 2); // the résumé's own
});

test('the removal question lists the letters as an item and in the keep line', async () => {
  const text = removalText('Calvane Pumps', { finished: 1, checks: 3, unfinished: 0, letters: 1, letter_checks: 2 });
  assertEqual(text.keep, t('tailor.ads.confirm_keep_letters'));
  assertEqual(text.items, [
    t('tailor.ads.confirm_finished_one', { count: 1 }), t('tailor.ads.confirm_checks_many', { count: 3 }),
    t('tailor.ads.confirm_letters_one', { count: 1 }),
  ]);
  const two = removalText('Calvane Pumps', { finished: 2, checks: 0, unfinished: 0, letters: 2 });
  assert(two.items.includes(t('tailor.ads.confirm_letters_many', { count: 2 })), two.items.join(' | '));
  assert(two.items[1].includes('2'), two.items[1]);
  await i18n.load('fr');
  const fr = removalText('Calvane Pumps', { finished: 2, checks: 0, unfinished: 0, letters: 2 });
  assert(fr.items[1].includes('2 lettres de motivation') && !fr.items[1].includes('—'), fr.items[1]);
  await i18n.load('en');
});

test('a recipient line left out says so once, in English and in French', async () => {
  for (const kind of ['recipient', 'recipient_contact']) {
    const en = factLine({ text: 'Mr Invented Manager', kind });
    assertEqual(en.split('left out').length - 1, 1, en);
  }
  await i18n.load('fr');
  try {
    for (const kind of ['recipient', 'recipient_contact']) {
      const fr = factLine({ text: 'M. Exemple', kind });
      assertEqual(fr.split('laiss').length - 1, 1, fr);
    }
  } finally {
    await i18n.load('en');
  }
});

// ---------- the letters filed by industry (doc_folders.js, the tone directory) ----------

const FILED = [
  { id: 'a1', title: 'Letter Kestrel', company: 'Kestrel Freight', role: 'Ops Analyst', industry: 'Shipping & Logistics', language: 'en', updated_at: '2026-12-01T10:00:00' },
  { id: 'a2', title: 'Lettre Brume', company: 'Brume Cargo', role: 'Chargée de flux', industry: 'shipping & logistics', language: 'fr', updated_at: '2026-12-05T10:00:00' },
  { id: 'a3', title: 'Open letter', company: null, role: null, industry: null, language: 'en', updated_at: '2026-12-07T10:00:00' },
  { id: 'a4', title: 'Letter Calder', company: 'Calder Bank', role: 'Risk Associate', industry: 'Banking', language: 'en', updated_at: '2026-12-03T10:00:00' },
  { id: 'a5', title: 'Letter Zephyr', company: 'Zephyr Air', role: '', industry: '  ', language: 'fr', updated_at: '2026-12-02T10:00:00' },
  { id: 'a6', title: 'Letter Orbis', company: 'Orbis Energy', role: 'Analyst', industry: 'Energy', language: 'en', updated_at: '2026-12-04T10:00:00' },
];

test('letters are filed by industry: A to Z, Other last, newest first inside', async () => {
  const folders = (await import('/js/doc_folders.js')).docFolders(FILED);
  assertEqual(folders.map((f) => f.name), ['Banking', 'Energy', 'shipping & logistics', '']);
  assertEqual(folders.map((f) => f.docs.map((d) => d.id)), [['a4'], ['a6'], ['a2', 'a1'], ['a3', 'a5']]);
  assert(folders[3].other, 'the last folder is Other');
  assertEqual((await import('/js/doc_folders.js')).docFolders([]), []);
});

test('a filed letter reads "Company — Role", else what it has, else its title', async () => {
  const { docLine, docOptionText } = await import('/js/doc_folders.js');
  assertEqual(docLine(FILED[0]), t('docs.company_role', { company: 'Kestrel Freight', role: 'Ops Analyst' }));
  assertEqual(docLine(FILED[4]), 'Zephyr Air');
  assertEqual(docLine(FILED[2]), 'Open letter');
  assertEqual(docOptionText(FILED[0]), `${docLine(FILED[0])} · EN`);
  assert(!docOptionText(FILED[0]).includes('ago'), 'no relative date');
});

test('the filter matches company, role and title, without accents or case', async () => {
  const { matchesQuery } = await import('/js/doc_folders.js');
  assert(matchesQuery(FILED[1], 'chargee'), 'accents ignored');
  assert(matchesQuery(FILED[0], 'KESTREL'), 'case ignored');
  assert(matchesQuery(FILED[0], 'ops'), 'role');
  assert(matchesQuery(FILED[2], 'open'), 'title');
  assert(matchesQuery(FILED[0], '  '), 'an empty filter keeps everything');
  assert(!matchesQuery(FILED[0], 'calder'), 'no match');
});

test('the layout select groups its options by the same folders, Other last', async () => {
  const { groupedOptions } = await import('/js/doc_folders.js');
  const select = document.createElement('select');
  select.append(...groupedOptions(FILED, 'a6'));
  const groups = Array.from(select.querySelectorAll('optgroup')).map((g) => g.label);
  assertEqual(groups, ['Banking', 'Energy', 'shipping & logistics', t('docs.folder_other')]);
  assertEqual(select.value, 'a6');
  assertEqual(Array.from(select.querySelectorAll('optgroup')[2].children).map((o) => o.value), ['a2', 'a1']);
  // one folder only: no group at all
  const flat = document.createElement('select');
  flat.append(...groupedOptions([FILED[2], FILED[4]], null));
  assertEqual(flat.querySelectorAll('optgroup').length, 0);
  assertEqual(flat.options.length, 2);
});

test('examples of my tone: collapsed at first, one line saying what is ticked', async () => {
  const { voicePicker } = await import('/js/tailor/tailor.js');
  const { docLine } = await import('/js/doc_folders.js');
  const state = { base_letter_id: null, voice_ids: [] };
  const picker = voicePicker(FILED, state);
  document.body.append(picker.element);
  const toggle = picker.element.querySelector('.tailor-tone-toggle');
  const panelBox = picker.element.querySelector('.tailor-tone-panel');
  const summary = picker.element.querySelector('.tailor-tone-summary');
  assertEqual(toggle.getAttribute('aria-expanded'), 'false');
  assert(panelBox.hidden, 'collapsed by default');
  assertEqual(toggle.getAttribute('aria-controls'), panelBox.id);
  assertEqual(summary.textContent, t('tailor.tone.none'));
  assertEqual(toggle.textContent, t('tailor.tone.choose'));
  toggle.click();
  assert(!panelBox.hidden && toggle.getAttribute('aria-expanded') === 'true', 'opens');
  const folders = panelBox.querySelectorAll('.tailor-folder');
  assertEqual(folders.length, 4);
  const heads = panelBox.querySelectorAll('.tailor-folder-head');
  assert(Array.from(heads).every((b) => b.getAttribute('aria-expanded') === 'false'), 'folders collapsed');
  assert(heads[2].textContent.includes('shipping & logistics') && heads[2].querySelector('.tailor-folder-count').textContent.includes('2'), heads[2].textContent);
  assert(heads[3].textContent.includes(t('docs.folder_other')), 'Other');
  heads[2].click();
  assertEqual(heads[2].getAttribute('aria-expanded'), 'true');
  const items = folders[2].querySelectorAll('.tailor-voice');
  assert(!items[0].closest('.tailor-folder-items').hidden, 'the folder shows its letters');
  assert(items[0].textContent.includes('Brume Cargo') && items[0].querySelector('.tailor-lang-tag').textContent === 'FR', items[0].textContent);
  assert(!items[0].textContent.includes('ago'), 'no relative date in the row');
  const box = items[0].querySelector('input');
  box.checked = true;
  box.dispatchEvent(new Event('change'));
  assertEqual(state.voice_ids, ['a2']);
  assertEqual(heads[2].querySelector('.tailor-folder-ticked').textContent, t('tailor.tone.folder_ticked_one', { count: 1 }));
  assert(summary.textContent.includes(docLine(FILED[1])), summary.textContent);
  toggle.click();
  assert(panelBox.hidden, 'closes again');
  assertEqual(toggle.textContent, t('tailor.tone.change'));
  picker.element.remove();
});

test('examples of my tone: two at most, the base off, the filter opens matching folders', async () => {
  const { voicePicker } = await import('/js/tailor/tailor.js');
  const state = { base_letter_id: 'a4', voice_ids: [] };
  const picker = voicePicker(FILED, state);
  document.body.append(picker.element);
  const tick = (id) => {
    const box = picker.element.querySelector(`#tailor-voice-${id}`);
    box.checked = true;
    box.dispatchEvent(new Event('change'));
  };
  tick('a1');
  tick('a2');
  tick('a6');
  assertEqual(state.voice_ids, ['a2', 'a6']);
  assert(!picker.element.querySelector('#tailor-voice-a1').checked, 'the oldest tick goes');
  const base = picker.element.querySelector('#tailor-voice-a4');
  assert(base.disabled && !base.checked, 'the base letter is off');
  const baseNote = base.closest('.tailor-voice').querySelector('.tailor-voice-base');
  assert(!baseNote.hidden && baseNote.textContent === t('tailor.letter.voice_is_base'), 'its note');
  tick('a4');
  assertEqual(state.voice_ids, ['a2', 'a6']);
  const filter = picker.element.querySelector('.tailor-tone-filter');
  filter.value = 'orbis';
  filter.dispatchEvent(new Event('input'));
  const folders = Array.from(picker.element.querySelectorAll('.tailor-folder'));
  assertEqual(folders.filter((f) => !f.hidden).length, 1);
  const energy = folders.find((f) => !f.hidden);
  assertEqual(energy.querySelector('.tailor-folder-head').getAttribute('aria-expanded'), 'true');
  filter.value = 'nothing like it';
  filter.dispatchEvent(new Event('input'));
  assert(!picker.element.querySelector('.tailor-tone-empty').hidden, 'says nothing matches');
  filter.value = '';
  filter.dispatchEvent(new Event('input'));
  assert(folders.every((f) => !f.hidden), 'all folders back');
  assert(folders.every((f) => f.querySelector('.tailor-folder-head').getAttribute('aria-expanded') === 'false'), 'closed again as they were');
  picker.element.remove();
});

test('the tone directory words exist in English and French, the French without em dashes', async () => {
  const keys = ['docs.folder_other', 'docs.company_role', 'tailor.tone.none', 'tailor.tone.ticked', 'tailor.tone.choose', 'tailor.tone.change',
    'tailor.tone.hide', 'tailor.tone.filter', 'tailor.tone.no_match', 'tailor.tone.folder_ticked_one', 'tailor.tone.folder_ticked_many'];
  for (const key of keys) assert(t(key) !== key, key);
  await i18n.load('fr');
  try {
    for (const key of keys) assert(t(key) !== key && !t(key).includes('—'), key);
  } finally {
    await i18n.load('en');
  }
});

test('the base letter cannot also be ticked as an example of tone', async () => {
  const { voicePicker } = await import('/js/tailor/tailor.js');
  const letters = [
    { id: 'l1', title: 'Calder letter', updated_at: '2026-12-01T10:00:00' },
    { id: 'l2', title: 'Orbis letter', updated_at: '2026-12-02T10:00:00' },
  ];
  const state = { base_letter_id: null, voice_ids: ['l1'] };
  const picker = voicePicker(letters, state);
  const grid = picker.element;
  document.body.append(grid);
  assert(!grid.querySelector('.tailor-tone-filter'), 'no filter for two letters');
  const boxes = ['l1', 'l2'].map((id) => grid.querySelector(`#tailor-voice-${id}`));
  const notes = boxes.map((box) => box.closest('.tailor-voice').querySelector('.tailor-voice-base'));
  assert(!boxes[0].disabled && boxes[0].checked && notes[0].hidden, 'no base: l1 ticked and free');
  state.base_letter_id = 'l1';
  picker.sync();
  assert(boxes[0].disabled && !boxes[0].checked && !notes[0].hidden, 'l1 is the base: off, unticked, with a note');
  assertEqual(state.voice_ids, []);
  assertEqual(notes[0].textContent, t('tailor.letter.voice_is_base'));
  boxes[1].checked = true;
  boxes[1].dispatchEvent(new Event('change'));
  assertEqual(state.voice_ids, ['l2']);
  state.base_letter_id = 'l2';
  picker.sync();
  assert(!boxes[0].disabled && boxes[1].disabled && !boxes[1].checked, 'the note follows the base');
  assertEqual(state.voice_ids, []);
  assertEqual(logic.toggleVoice(['l1'], 'l2', true, 'l2'), ['l1']);
  assertEqual(logic.withBase(['l1', 'l2'], 'l1'), ['l2']);
  grid.remove();
});

test('the new letter check kinds have their words', () => {
  for (const kind of ['language_name', 'link']) {
    assert(logic.LETTER_CHECK_KINDS.includes(kind), kind);
    assert(t(`tailor.check.kind.${kind}`) !== `tailor.check.kind.${kind}`, kind);
  }
});

test('the "what is sent" sheet names every item of a "Both" request', async () => {
  const sent = [
    'ai.sent.resume_language', 'ai.sent.user_language', 'ai.sent.job_ad', 'ai.sent.resume', 'ai.sent.letter_language',
    'ai.sent.letter_length', 'ai.sent.company', 'ai.sent.role', 'ai.sent.hook', 'ai.sent.voice_examples',
  ].map((label_key) => ({ label_key, chars: 12 }));
  sent.push({ label_key: 'ai.sent.contacts_withheld', chars: null }, { label_key: 'ai.sent.letters_not_sent', chars: null });
  const { openAiPanel } = await import('/js/ai_panel.js');
  openAiPanel({
    task: 'tailor_both',
    prepare: async () => ({ proposal_id: 'p1', prompt: 'x'.repeat(40), sent, mode: 'copy_paste', task: 'tailor_both' }),
    onResult() {},
  });
  for (let i = 0; i < 20 && !document.querySelector('.sent-list'); i += 1) await new Promise((r) => setTimeout(r, 10));
  const title = document.querySelector('#ai-panel-title').textContent;
  assertEqual(title, t('ai.task.tailor_both'));
  const labels = Array.from(document.querySelectorAll('.sent-label')).map((el) => el.textContent);
  for (const item of sent) assert(labels.includes(t(item.label_key)) && t(item.label_key) !== item.label_key, item.label_key);
  document.querySelector('.dialog-backdrop').remove();
});

test('the Standard fixture letter prints on one page', async () => {
  const { letterPages } = await import('/js/tailor/tailor.js');
  const fixture = await (await fetch('/fixtures/letter_answer_standard.json')).json();
  const box = document.createElement('div');
  box.className = 'tailor-measure';
  document.body.append(box);
  const pages = letterPages(fixture.letter, 'classic', box);
  box.remove();
  assertEqual(pages, 1);
  const longer = JSON.parse(JSON.stringify(fixture.letter));
  longer.paragraphs = [...longer.paragraphs, ...longer.paragraphs, ...longer.paragraphs].map((p, i) => ({ ...p, id: `q${i}` }));
  document.body.append(box);
  assert(letterPages(longer, 'classic', box) > 1, 'three times longer runs onto a second page');
  box.remove();
});

test('a document with no company, role or title reads "Untitled document"', async () => {
  const { docLine, docOptionText, groupedOptions } = await import('/js/doc_folders.js');
  const bare = { id: 'u1', title: '  ', company: null, role: '', industry: null, language: 'fr', updated_at: '2026-12-01T10:00:00' };
  assertEqual(docLine(bare), t('docs.untitled'));
  assertEqual(docOptionText(bare), `${t('docs.untitled')} · FR`);
  const select = document.createElement('select');
  select.append(...groupedOptions([bare], 'u1'));
  assertEqual(select.options[0].textContent, `${t('docs.untitled')} · FR`);
  await i18n.load('fr');
  try {
    assert(t('docs.untitled') !== 'docs.untitled' && !t('docs.untitled').includes('—'), t('docs.untitled'));
  } finally {
    await i18n.load('en');
  }
});

test('examples of my tone: a folder toggled while filtering stays so as the filter is typed', async () => {
  const { voicePicker } = await import('/js/tailor/tailor.js');
  const state = { base_letter_id: null, voice_ids: [] };
  const picker = voicePicker(FILED, state);
  document.body.append(picker.element);
  const filter = picker.element.querySelector('.tailor-tone-filter');
  const type = (value) => {
    filter.value = value;
    filter.dispatchEvent(new Event('input'));
  };
  const head = (name) => Array.from(picker.element.querySelectorAll('.tailor-folder-head')).find((b) => b.textContent.includes(name));
  type('a');
  assertEqual(head('Banking').getAttribute('aria-expanded'), 'true');
  head('Banking').click(); // closed by hand while filtering
  type('an');
  assertEqual(head('Banking').getAttribute('aria-expanded'), 'false', 'still closed on the next keystroke');
  assertEqual(head('Energy').getAttribute('aria-expanded'), 'true', 'the others still open');
  type('');
  type('an');
  assertEqual(head('Banking').getAttribute('aria-expanded'), 'true', 'a new filter starts afresh');
  picker.element.remove();
});

test('a ticked letter stays ticked once its folder is closed or filtered out', async () => {
  const { voicePicker } = await import('/js/tailor/tailor.js');
  const state = { base_letter_id: null, voice_ids: [] };
  const picker = voicePicker(FILED, state);
  document.body.append(picker.element);
  const box = picker.element.querySelector('#tailor-voice-a6');
  const energyHead = box.closest('.tailor-folder').querySelector('.tailor-folder-head');
  energyHead.click();
  box.checked = true;
  box.dispatchEvent(new Event('change'));
  energyHead.click();
  assertEqual(energyHead.getAttribute('aria-expanded'), 'false');
  assertEqual(state.voice_ids, ['a6']);
  const filter = picker.element.querySelector('.tailor-tone-filter');
  filter.value = 'kestrel';
  filter.dispatchEvent(new Event('input'));
  assert(box.closest('.tailor-folder').hidden, 'filtered out');
  assertEqual(state.voice_ids, ['a6']);
  assert(box.checked, 'still ticked');
  assert(picker.element.querySelector('.tailor-tone-summary').textContent.includes('Orbis Energy'), 'and said');
  picker.element.remove();
});

test('the letter length words exist in both languages', async () => {
  for (const lang of ['en', 'fr']) {
    await i18n.load(lang);
    for (const key of ['tailor.letter.length_short', 'tailor.letter.length_standard', 'tailor.letter.length_long', 'tailor.letter.length_words']) {
      assert(t(key) !== key && !t(key).includes('('), `${lang} ${key}: ${t(key)}`);
    }
    assert(t('tailor.letter.length_words', { count: 280 }).includes('280'), lang);
  }
  await i18n.load('en');
});

// ---------- "Add a note" on a fact to check ----------

const tick = () => new Promise((r) => setTimeout(r, 0));

test('only facts about the person get "Add a note"', () => {
  assertEqual(logic.NOTE_KINDS.filter((k) => !logic.CHECK_KINDS.includes(k) && !logic.LETTER_CHECK_KINDS.includes(k)), []);
  assert(logic.canAddNote({ text: 'SAP', kind: 'name' }), 'a name');
  assert(logic.canAddNote({ text: 'SAP', kind: 'from_ad' }), 'from the ad');
  for (const kind of ['placeholder', 'moved_placeholder', 'recipient', 'recipient_contact', 'link', 'copied', 'other_letter']) {
    assert(!logic.canAddNote({ text: 'x', kind }), kind);
  }
  assert(!logic.canAddNote({ text: '', kind: 'name' }), 'no text');
  assertEqual(factNote({ text: '[EMAIL 3]', kind: 'placeholder' }), null);
});

test('the note form: plain textarea, the fact quoted, saved as said, then a confirmation', async () => {
  const saved = [];
  const note = factNote(RECORD.checks[0], { save: async (...args) => { saved.push(args); return { added: true, topic: 'facts' }; } });
  const box = h('div', {}, note.button, note.panel);
  document.body.append(box);
  const form = note.panel.querySelector('.fact-note-form');
  assert(form.hidden, 'closed at first');
  assertEqual(note.button.textContent, t('tailor.note.add'));
  note.button.click();
  assert(!form.hidden && note.button.getAttribute('aria-expanded') === 'true', 'opened');
  const area = form.querySelector('textarea');
  assert(area && document.activeElement === area, 'a plain textarea, focused');
  assert(form.textContent.includes(t('tailor.note.about', { fact: t('tailor.facts.quoted', { text: 'SAP' }) })), 'the fact is quoted');
  assert(form.textContent.includes(t('tailor.note.hint')), 'the hint');
  const save = form.querySelector('.fact-note-save');
  assert(save.disabled, 'nothing to save yet');
  form.querySelector('input[value="partly"]').click();
  assert(!save.disabled, 'a verdict is enough');
  area.value = 'Six months in an internship,\nnot every day. <b>not bold</b>';
  area.dispatchEvent(new Event('input'));
  save.click();
  await tick();
  assertEqual(saved, [['SAP', 'partly', 'Six months in an internship,\nnot every day. <b>not bold</b>']]);
  assert(form.hidden, 'closed after saving');
  assertEqual(note.panel.querySelector('.fact-note-done').textContent, t('tailor.note.added'));
  assertEqual(area.value, '', 'emptied for the next note');
  assert(!form.querySelector('input:checked'), 'no verdict left');
  box.remove();
});

test('the note form: Cancel closes it, an error is shown and keeps the text, a known note says so', async () => {
  let fail = true;
  const note = factNote({ text: '12', kind: 'number' }, {
    save: async () => {
      if (fail) throw { code: 'note_too_long' };
      return { added: false, topic: 'facts' };
    },
  });
  document.body.append(note.button, note.panel);
  const form = note.panel.querySelector('.fact-note-form');
  const area = form.querySelector('textarea');
  note.button.click();
  area.value = 'A team of 5, not 12.';
  area.dispatchEvent(new Event('input'));
  form.querySelector('.fact-note-cancel').click();
  assert(form.hidden && area.value === '', 'Cancel closes and forgets');
  note.button.click();
  form.querySelector('input[value="untrue"]').click();
  form.querySelector('.fact-note-save').click();
  await tick();
  assert(!form.hidden, 'stays open on an error');
  assertEqual(form.querySelector('.field-error').textContent, t('error.note_too_long'));
  assert(form.querySelector('input[value="untrue"]').checked, 'the verdict is kept');
  fail = false;
  form.querySelector('.fact-note-save').click();
  await tick();
  assertEqual(note.panel.querySelector('.fact-note-done').textContent, t('tailor.note.already'));
  note.button.remove();
  note.panel.remove();
});

test('"Add a note" is in the result, the letter block and both editor notices', async () => {
  const saved = [];
  const saveNote = async (...args) => { saved.push(args); return { added: true }; };
  const view = resultView(BOTH, { onOpen() {}, saveNote });
  // the résumé's 2 facts, and the letter's SAP (Calder Valves and the recipient line are not claims about the person)
  assertEqual(view.querySelectorAll('.tailor-checks .fact-note-add').length, 2);
  assertEqual(view.querySelectorAll('.tailor-letter .fact-note-add').length, 1);
  const resumeNotice = factsNotice(BOTH, { documentId: 'doc9', onGo() {}, onDismiss() {}, saveNote });
  assertEqual(resumeNotice.querySelectorAll('.tailor-facts-item .fact-note-add').length, 2);
  const letterNotice = factsNotice(BOTH, { documentId: 'let7', onGo() {}, onDismiss() {}, saveNote });
  assertEqual(letterNotice.querySelectorAll('.fact-note-add').length, 1);
  document.body.append(letterNotice);
  letterNotice.querySelector('.fact-note-add').click();
  assert(letterNotice.querySelector('.tailor-facts-list').classList.contains('is-noting'), 'the list grows to show the form');
  letterNotice.querySelector('input[value="untrue"]').click();
  letterNotice.querySelector('.fact-note-save').click();
  await tick();
  assertEqual(saved, [['SAP', 'untrue', '']]);
  assert(!letterNotice.querySelector('.tailor-facts-list').classList.contains('is-noting'), 'back to its size');
  letterNotice.remove();
});

test('the note strings exist in both languages, and the French has no em dash', async () => {
  const en = await (await fetch('/i18n/en.json')).json();
  const fr = await (await fetch('/i18n/fr.json')).json();
  const keys = ['add', 'about', 'verdict_label', 'verdict.true', 'verdict.untrue', 'verdict.partly', 'detail_label', 'hint', 'placeholder', 'save', 'cancel', 'added', 'already']
    .map((k) => `tailor.note.${k}`).concat(['data.topic.facts', 'data.source.fact_check']);
  for (const key of keys) {
    assert(key in en && key in fr, key);
    assert(!fr[key].includes('—'), key);
  }
  assertEqual(fr['tailor.note.add'], 'Ajouter une note');
  assert(fr['tailor.note.added'].startsWith('Note ajoutée à vos données'), fr['tailor.note.added']);
});

run();
