// Tests for "Import a file": the review rules (import_logic.js) and the review screen
// (import_view.js) against the browser mock. Invented data only.
import { list as listTemplates } from '/js/doc/templates.js';
import { test, assert, assertEqual, run } from './harness.js';
import { call } from '/js/bridge.js';
import * as i18n from '/js/i18n.js';
import * as logic from '/js/import/import_logic.js';
import { confirmLeaveImport, leaveImport, renderImport } from '/js/import/import_view.js';

await i18n.load('en');
const t = i18n.t;
const view = document.getElementById('view');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function until(check, what, ms = 6000) {
  const end = Date.now() + ms;
  for (;;) {
    const value = check();
    if (value) return value;
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await sleep(40);
  }
}

// ---------- import_logic.js ----------

const LINES = [
  { n: 1, page: 1, text: 'Camille Durand', paths: ['header.name'], to_sort: false },
  { n: 2, page: 1, text: 'Contact', paths: ['header.contacts'], to_sort: false },
  { n: 3, page: 1, text: 'a@example.fr · Lyon', paths: ['header.contacts.c1.label', 'header.contacts.c2.label'], to_sort: false },
  { n: 4, page: 2, text: 'Skills: x, y', paths: ['sections.s1.entries.e1.tags'], to_sort: false },
  { n: 5, page: 2, text: 'Page 2', paths: ['sections.s9.entries.e9.text'], to_sort: true },
];

test('lines are grouped by page, in order', () => {
  assertEqual(logic.linesByPage(LINES).map((p) => [p.page, p.lines.map((l) => l.n)]), [[1, [1, 2, 3]], [2, [4, 5]]]);
  assertEqual(logic.linesByPage([]), []);
});

test('a line matches its field, and a block matches the fields inside it', () => {
  assert(logic.pathMatches('header.name', 'header.name'));
  assert(logic.pathMatches('header.contacts', 'header.contacts.c1.label'));
  assert(logic.pathMatches('sections.s1.entries.e1.tags', 'sections.s1.entries.e1.tags.0'));
  assert(!logic.pathMatches('header.name', 'header.name2'));
  assert(!logic.pathMatches('', 'header.name'));
  assertEqual(logic.linesForField(LINES, 'header.contacts.c2.label'), [2, 3]);
  assertEqual(logic.fieldsForLine(LINES[2], ['header.name', 'header.contacts.c1.label', 'header.contacts.c2.label']),
    ['header.contacts.c1.label', 'header.contacts.c2.label']);
});

test('each line says which part it went to', () => {
  assertEqual(LINES.map(logic.partKey), ['import.part.name', 'import.part.contacts', 'import.part.contacts', 'import.part.tags', 'import.part.to_sort']);
  assertEqual(logic.partKey({ paths: ['paragraphs.p1.text'] }), 'import.part.paragraph');
  assertEqual(logic.partKey({ paths: ['recipient.lines.r1.text'] }), 'import.part.recipient');
  for (const line of [...LINES, { paths: ['greeting'] }, { paths: ['zzz'] }]) {
    const key = logic.partKey(line);
    assert(t(key) !== key, key);
  }
});

test('the summary counts the lines to sort', () => {
  const words = (v) => logic.summaryParts(v).map((p) => t(p.key, p.vars));
  assertEqual(words({ lines: LINES, pages: 2, to_sort: 1 }), ['5 lines on 2 page(s)', '1 line to sort']);
  assertEqual(words({ lines: LINES, pages: 2, to_sort: 0 })[1], 'every line has its place');
  assertEqual(words({ lines: LINES, pages: 2, to_sort: 3 })[1], '3 lines to sort');
});

test('the AI notice lists what changed and which model answered', () => {
  const ai = { kind: 'resume', template: 'modern', fonts: ['name'], unknown: [99], duplicates: [], dropped_fonts: ['x'], model: 'opus',
    changes: { kind_changed: false, sections: [3, 5], to_sort: [2, 0], lines_moved: 4 } };
  const parts = logic.aiChangeParts(ai).map((p) => t(p.key, p.vars));
  assertEqual(parts, ['Sections: 3 before, 5 now', 'Lines moved to another part: 4', 'Lines to sort: 2 before, 0 now',
    'Template chosen: modern', 'Fonts set for 1 part(s) of the document',
    'Parts of the answer the app could not use and left out: 2', 'Answered by Claude Opus']);
  assertEqual(logic.aiChangeParts(null), []);
  assertEqual(logic.aiChangeParts({ model: 'default', changes: {} }).map((p) => p.key), ['import.ai.model_default']);
});

test('failures, editors, choices and titles', () => {
  assertEqual(logic.failureOf('import_too_long_letter'), { key: 'error.import_too_long_letter', kind: 'resume' });
  assertEqual(logic.failureOf('something_else'), { key: 'import.failed', kind: null });
  for (const code of ['import_no_text', 'import_unreadable', 'import_macros', 'import_too_long', 'import_encrypted', 'import_pages_export', 'import_too_long_resume']) {
    const { key } = logic.failureOf(code);
    assert(t(key) !== key, key);
  }
  assertEqual(logic.editorFor('letter'), 'letter_editor');
  assertEqual(logic.editorFor('resume'), 'resume_editor');
  assertEqual(logic.choiceChange({ kind: 'resume' }, 'kind', 'resume'), null);
  assertEqual(logic.choiceChange({ kind: 'resume' }, 'kind', 'letter'), { kind: 'letter' });
  assertEqual(logic.choiceChange({ kind: 'resume' }, 'evil', 'x'), null);
  assertEqual(logic.titleFor('  ', { title: 'From file' }), 'From file');
  assertEqual(logic.titleFor(' Mine ', { title: 'From file' }), 'Mine');
});

test('the PDF warning is the exact text', () => {
  assertEqual(t('import.pdf.warning'), 'A PDF does not store its layout. The text will be imported, but the layout will be approximate. A Word file gives a better result.');
});

// ---------- the screen, against the mock ----------

let profileCount = 0;
async function newProfile() {
  leaveImport();
  const profile = await call('profile_create', `Importer ${++profileCount}`);
  await call('profile_open', profile.id);
  return profile;
}

async function keptFile(name, kind = 'resume') {
  return call('source_add_dropped', kind, name, btoa('invented file bytes ' + name));
}

function open(params, extra = {}) {
  const went = [];
  const ctx = { state: { ai: { mode: 'copy_paste' } }, params, go: (v, p) => went.push([v, p || {}]), setParams: () => {}, ...extra };
  view.replaceChildren(renderImport(ctx));
  return { ctx, went };
}

test('a Word file: progress, then the lines beside the document', async () => {
  await newProfile();
  const row = await keptFile('Camille CV.docx');
  open({ fileId: row.id, kind: 'resume' });
  await until(() => view.querySelector('.import-lines-pane'), 'the review');
  assert(!view.querySelector('.import-warning'), 'no PDF warning for Word');
  assert(!/null|undefined/.test(view.textContent), 'absent review notices do not render as text');
  const lines = view.querySelectorAll('.import-line');
  assert(lines.length >= 10, 'the lines are listed');
  assert(view.querySelector('.import-preview .doc-sheet'), 'the document is drawn');
  assertEqual(view.querySelector('.import-title').value, 'Camille CV');
  assert(view.querySelector('.import-summary').textContent.includes('every line has its place'));
});

test('a click on a line shows its field, and a click on a field shows its line', async () => {
  const first = view.querySelector('.import-line[data-n="1"]');
  first.click();
  assert(first.classList.contains('is-linked'), 'the line is marked');
  const field = view.querySelector('.import-preview [data-path="header.name"]');
  assert(field.classList.contains('is-linked'), 'the name is marked');
  const contact = view.querySelector('.import-preview [data-path^="header.contacts."]');
  contact.click();
  assert(view.querySelector('.import-line[data-n="3"]').classList.contains('is-linked'), 'the contact line is marked');
  assert(!first.classList.contains('is-linked'), 'the first mark is cleared');
});

test('the summary matches the lines marked to sort', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  open({ fileId: row.id });
  await until(() => view.querySelector('.import-lines-pane'), 'the review');
  const toSort = view.querySelectorAll('.import-line.is-to-sort').length;
  const summary = view.querySelector('.import-summary').textContent;
  assert(toSort === 0 ? summary.includes('every line') : summary.includes(`${toSort} line`), summary);
});

test('a PDF shows the warning and its three choices', async () => {
  await newProfile();
  const row = await keptFile('cv.pdf');
  open({ fileId: row.id });
  const warning = await until(() => view.querySelector('.import-warning'), 'the warning');
  assertEqual(warning.querySelector('.import-warning-text').textContent, t('import.pdf.warning'));
  const labels = Array.from(warning.querySelectorAll('button')).map((b) => b.textContent);
  assertEqual(labels, [t('import.pdf.word'), t('import.pdf.simple'), t('import.pdf.recreate')]);
  assert(warning.textContent.includes(t('import.pdf.attach_original')), 'copy-paste: attach the original');
  Array.from(warning.querySelectorAll('button'))[1].click();
  await until(() => !view.querySelector('.import-warning'), 'the warning gone');
  assertEqual(view.querySelectorAll('.import-choices select')[2].value, 'classic');
});

test('the file import picker previews each built-in template', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  open({ fileId: row.id });
  await until(() => view.querySelector('.import-preview .doc-sheet'), 'the review');
  const select = () => view.querySelectorAll('.import-choices select')[2];
  assertEqual(Array.from(select().options, (option) => option.value), listTemplates().map(({ key }) => key));
  for (const { key } of listTemplates()) {
    select().value = key;
    select().dispatchEvent(new Event('change'));
    await until(() => view.querySelector(`.import-preview .doc-tpl-${key}`), key);
  }
});

test('another kind parses again', async () => {
  const select = view.querySelector('.import-choices select');
  select.value = 'letter';
  select.dispatchEvent(new Event('change'));
  await until(() => view.querySelector('.import-preview .doc-letter'), 'the letter');
  assertEqual(view.querySelector('.import-footer .btn-primary').textContent, t('import.save_letter'));
});

test('the AI notice and undo', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  open({ fileId: row.id });
  await until(() => view.querySelector('.import-lines-pane'), 'the review');
  const importId = (await call('test_pending_imports'))[0].id;
  await call('ai_set_mode', 'copy_paste');
  const request = await call('import_ai_prepare', importId, false);
  await call('ai_submit_answer', request.proposal_id, '```json\n{"kind": "resume", "language": "fr"}\n```');
  await call('import_ai_apply', importId, request.proposal_id);
  // The screen draws what import_get gives: re-open it on the same import.
  open({ importId });
  const notice = await until(() => view.querySelector('.import-ai-notice'), 'the AI notice');
  assert(notice.textContent.includes(t('import.ai.applied')));
  notice.querySelector('button').click();
  await until(() => !view.querySelector('.import-ai-notice'), 'back to the app version');
});

test('save opens the right editor; cancel goes home and saves nothing', async () => {
  await newProfile();
  const row = await keptFile('Lettre.docx', 'letter');
  let { went } = open({ fileId: row.id, kind: 'letter' });
  await until(() => view.querySelector('.import-footer'), 'the review');
  view.querySelector('.import-footer .btn-primary').click();
  await until(() => went.length, 'the editor');
  assertEqual(went[0][0], 'letter_editor');
  assert(went[0][1].documentId, 'the new document');
  const letters = await call('documents_list', 'letter');
  assert(letters.some((d) => d.id === went[0][1].documentId && d.title === 'Lettre'), 'saved with the file name');

  const before = (await call('documents_list', 'resume')).length;
  ({ went } = open({ fileId: (await keptFile('Other.docx')).id }));
  await until(() => view.querySelector('.import-footer'), 'the review');
  view.querySelector('.import-footer .btn-quiet').click();
  await until(() => went.length, 'home');
  assertEqual(went[0][0], 'home');
  assertEqual((await call('documents_list', 'resume')).length, before);
  assertEqual(await call('test_pending_imports'), []);
});

test('leaving an unsaved import asks first', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  const { went } = open({ fileId: row.id });
  await until(() => view.querySelector('.import-footer'), 'the review');
  document.querySelector('#sidebar [data-view="settings"]').click();
  const dialog = await until(() => document.querySelector('.ed-dialog'), 'the question');
  const stay = Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === t('import.leave.stay'));
  stay.click();
  await sleep(50);
  assertEqual(went, []);
  assertEqual((await call('test_pending_imports')).length, 1);
  const asked = confirmLeaveImport();
  const second = await until(() => document.querySelector('.ed-dialog'), 'the question again');
  Array.from(second.querySelectorAll('button')).find((b) => b.textContent === t('import.leave.discard')).click();
  assertEqual(await asked, true);
  await sleep(50);
  assertEqual(await call('test_pending_imports'), []);
  leaveImport();
});

test('"From a file…" offers the kept files of that kind', async () => {
  await newProfile();
  await keptFile('scan.pdf');
  await keptFile('Lettre.docx', 'letter');
  open({ kind: 'resume' });
  await until(() => view.querySelector('.import-pick-name'), 'the kept files');
  assertEqual(Array.from(view.querySelectorAll('.import-pick-name')).map((el) => el.textContent), ['scan.pdf']);
  view.querySelector('.import-pick-row .btn').click();
  await until(() => view.querySelector('.import-warning'), 'the review of the PDF');
  leaveImport();
});

// ---------- Fix round 1 ----------

test('"Move to…" offers every part of a résumé and of a letter', () => {
  const resume = { kind: 'resume', outline: { sections: [{ type: 'experience', title: 'EXPERIENCE', entries: ['Analyst, Acme'] }, { type: 'custom', title: '', entries: [] }] } };
  const targets = logic.moveTargets(resume, t);
  const tos = targets.map((x) => x.target.to);
  for (const to of ['name', 'headline', 'contacts', 'summary', 'skills', 'section_title', 'new_entry', 'entry_field', 'entry_text', 'bullet', 'tags', 'new_section', 'to_sort']) {
    assert(tos.includes(to), to);
  }
  assert(targets.some((x) => x.label === 'EXPERIENCE, Analyst, Acme: organisation'), 'labelled by section and entry');
  assert(targets.some((x) => x.group === t('import.move.untitled_section', { n: 2 })), 'an untitled section is numbered');
  for (const x of targets) assert(!x.label.includes('{'), x.label);
  const letter = logic.moveTargets({ kind: 'letter', outline: { paragraphs: ['I am writing', 'Thank you'] } }, t);
  assertEqual(letter.filter((x) => x.target.to === 'paragraph').map((x) => x.target.paragraph), [0, 1]);
  for (const to of ['sender', 'recipient', 'place_date', 'subject', 'greeting', 'new_paragraph', 'closing', 'signature', 'to_sort']) {
    assert(letter.some((x) => x.target.to === to), to);
  }
});

test('reading notices, differences and line sources', () => {
  const notes = logic.readingNotices({ warnings: [{ code: 'notes', count: 2 }, { code: '<b>', count: 1 }], hyphen_joins: 3, dropped_imports: ['old.docx'] });
  assertEqual(notes.map((n) => n.key), ['import.warn.notes', 'import.hyphen_joins', 'import.dropped_imports']);
  for (const code of ['alt_chunk', 'embedded_object', 'chart', 'diagram', 'symbols', 'links_as_text', 'notes', 'columns', 'repeated_lines', 'hidden', 'equations']) {
    assert(t(`import.warn.${code}`, { count: 1 }) !== `import.warn.${code}`, code);
  }
  assertEqual(logic.differenceParts({ document: { missing: ['Verlaine'], extra: [] }, file: { missing: ['Footnote', 'words'], extra: [] } }),
    [{ key: 'import.save_anyway.missing', words: 'Verlaine' }, { key: 'import.save_anyway.unread', words: 'Footnote words' }]);
  assertEqual(logic.differenceParts({}), []);
  assertEqual(logic.sourceKey({ source: 'footnote' }), 'import.source.footnote');
  assertEqual(logic.sourceKey({ source: 'body' }), null);
});

test('imported literal text reads back through the renderer exactly, or is reported', async () => {
  const { toNodes } = await import('/js/doc/inline.js');
  const shown = (text) => {
    const box = document.createElement('div');
    for (const node of toNodes(text)) box.appendChild(node);
    return box.textContent;
  };
  // What the Word reader keeps as written (a line holding "*", "[" or "]": no markers added).
  const kept = ['Rated 5* hotel * best * service', 'Notes [draft] see [x](javascript:alert(1))', 'My [best] site', 'Rating ****', '5 * 3 = 15'];
  for (const text of kept) assertEqual(shown(text), text);
  const lines = [...kept, 'a *word* in stars', '[label](https://example.com)'].map((text, i) => ({ n: i + 1, text, literal: true }));
  assertEqual(logic.literalProblems(lines, shown), [6, 7]);
  assertEqual(logic.literalProblems([{ n: 1, text: 'a *b* c', literal: false }], shown), []);
});

test('a line moves to another part, and the move can be undone', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  open({ fileId: row.id });
  await until(() => view.querySelector('.import-move'), 'the Move to… buttons');
  const button = view.querySelectorAll('.import-move')[1];
  assertEqual(button.getAttribute('aria-label'), t('import.move.button_line', { n: 2 }));
  const line = button.parentElement.querySelector('.import-line');
  assert(line.getBoundingClientRect().right <= button.getBoundingClientRect().left,
    'the move button sits beside its line');
  assert(button.getBoundingClientRect().height <= 28, 'the move button stays compact');
  button.click();
  const dialog = await until(() => document.querySelector('.ed-dialog'), 'the move dialog');
  const select = dialog.querySelector('select');
  assertEqual(document.activeElement, select, 'the keyboard starts on the list');
  const toSort = Array.from(select.options).find((o) => o.textContent === t('import.move.to.to_sort'));
  select.value = toSort.value;
  Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === t('import.move.ok')).click();
  await until(() => view.querySelector('.import-move-notice'), 'the undo notice');
  assert(view.querySelector('.import-line[data-n="2"]').classList.contains('is-to-sort'), 'line 2 is to sort');
  view.querySelector('.import-move-notice button').click();
  await until(() => !view.querySelector('.import-move-notice'), 'the move undone');
  assert(!view.querySelector('.import-line[data-n="2"]').classList.contains('is-to-sort'), 'line 2 is back');
  leaveImport();
});

test('saving while the words differ asks a second time and lists what differs', async () => {
  await newProfile();
  const row = await keptFile('cv-differs.docx');
  const { went } = open({ fileId: row.id });
  await until(() => view.querySelector('.import-footer'), 'the review');
  view.querySelector('.import-footer .btn-primary').click();
  let dialog = await until(() => document.querySelector('.ed-dialog'), 'the second question');
  assert(dialog.textContent.includes(t('import.save_anyway.missing', { words: 'Verlaine' })), 'the differences are listed');
  Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === t('import.save_anyway.back')).click();
  await sleep(50);
  assertEqual(went, []);
  view.querySelector('.import-footer .btn-primary').click();
  dialog = await until(() => document.querySelector('.ed-dialog'), 'the question again');
  Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === t('import.save_anyway.save')).click();
  await until(() => went.length, 'the editor');
  assertEqual(went[0][0], 'resume_editor');
});

test('quitting with an import not saved asks first', async () => {
  await newProfile();
  const row = await keptFile('cv.docx');
  open({ fileId: row.id });
  await until(() => view.querySelector('.import-footer'), 'the review');
  assertEqual(window.__tailoredConfirmQuit(), true);
  const dialog = await until(() => document.querySelector('.ed-dialog'), 'the quit question');
  assert(dialog.textContent.includes(t('import.quit.lead')));
  Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === t('import.quit.stay')).click();
  await sleep(50);
  assertEqual((await call('test_pending_imports')).length, 1, 'still open');
  leaveImport();
});

test('reading shows a Cancel button, and the review states what the reading found', async () => {
  await newProfile();
  const row = await keptFile('scan.pdf');
  const { went } = open({ fileId: row.id });
  const cancel = await until(() => view.querySelector('.import-progress + .import-actions .btn'), 'the Cancel button');
  assertEqual(cancel.textContent, t('import.progress.cancel'));
  cancel.click();
  await until(() => went.length, 'home');
  assertEqual(went[0][0], 'home');
  assertEqual(await call('test_pending_imports'), []);

  open({ fileId: (await keptFile('cv2.pdf')).id });
  await until(() => view.querySelector('.import-honest'), 'the PDF note');
  assertEqual(view.querySelector('.import-honest').textContent, t('import.pdf.honest'));
  leaveImport();
  open({ fileId: (await keptFile('cv3.docx')).id });
  await until(() => view.querySelector('.import-source-ok'), 'the Word check');
  leaveImport();
});

run();
