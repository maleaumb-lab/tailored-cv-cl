// The Cover Letter Editor: the letter's renderer (all templates, both languages), its state
// operations and their undo, Enter and Backspace on the page, its typography parts, and the
// view against the browser mock (panel, word count, the second-page notice, New letter, Mark
// as sent, the unsaved question).
import { test, assert, assertEqual, run } from './harness.js';
import { call } from '/js/bridge.js';
import { list as listTemplates } from '/js/doc/templates.js';
import * as render from '/js/doc/render.js';
import { LETTER_BLOCKS, wordCount } from '/js/doc/render_letter.js';
import * as typo from '/js/doc/typography.js';
import { createEditorState } from '/js/editor/state.js';
import { createPage } from '/js/editor/page.js';
import { createTypographyPanel } from '/js/editor/typography_panel.js';
import { leaveLetterEditor, renderLetterEditor } from '/js/editor/letter_editor.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const SAMPLES = {
  en: await (await fetch('/fixtures/sample_letter_en.json')).json(),
  fr: await (await fetch('/fixtures/sample_letter_fr.json')).json(),
};
const copy = (value) => JSON.parse(JSON.stringify(value));
const stage = document.getElementById('stage');
const view = document.getElementById('view');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const PT = 96 / 72;

async function until(check, what, ms = 6000) {
  const end = Date.now() + ms;
  for (;;) {
    const value = check();
    if (value) return value;
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await sleep(40);
  }
}

function sheetOf(content, template, opts = {}) {
  const sheet = render.renderDocument(content, template, opts);
  stage.replaceChildren(sheet);
  return sheet;
}

const blockIds = (sheet) => Array.from(sheet.querySelector('.lt-body').children).map((el) => el.dataset.id);

// ---------- the renderer ----------

for (const { key: tpl } of listTemplates()) {
  for (const lang of ['en', 'fr']) {
    test(`render ${tpl} ${lang}: the blocks in order, on one A4 page, the recipient on the ${lang === 'fr' ? 'right' : 'left'}`, () => {
      const content = copy(SAMPLES[lang]);
      const sheet = sheetOf(content, tpl);
      assert(sheet.classList.contains('doc-letter') && sheet.classList.contains(`doc-tpl-${tpl}`), 'letter sheet of the template');
      assertEqual(sheet.dataset.kind, 'letter');
      assertEqual(sheet.getAttribute('lang'), lang);
      assertEqual(blockIds(sheet), LETTER_BLOCKS);
      assertEqual(sheet.querySelector('.doc-name').textContent.replace(/\s+/g, ' ').trim(), 'Camille Durand');
      assertEqual(sheet.querySelectorAll('.lt-recipient-line').length, 4);
      assertEqual(sheet.querySelectorAll('.lt-paragraph').length, content.paragraphs.length);
      assertEqual(sheet.querySelector('.lt-paragraph strong').textContent.replace(/ /g, ' '), '30 %', 'bold kept');
      assertEqual(sheet.querySelector('.lt-signature').textContent, 'Camille Durand');
      assertEqual(sheet.querySelectorAll('.doc-contact').length, 3);
      const { pages } = render.layoutPages(sheet);
      assertEqual(pages, 1, 'the demo letter fits on one page');
      const body = sheet.querySelector('.lt-body').getBoundingClientRect();
      const recipient = sheet.querySelector('.lt-recipient').getBoundingClientRect();
      const middle = body.left + body.width / 2;
      if (lang === 'fr') assert(recipient.left > middle - 20, `French recipient on the right (${recipient.left} vs ${middle})`);
      else assert(recipient.left < body.left + 100, `English recipient on the left (${recipient.left} vs ${body.left})`);
      const dateEl = sheet.querySelector('.lt-date');
      const dateLeft = dateEl.getBoundingClientRect().left + parseFloat(getComputedStyle(dateEl).paddingLeft);
      if (lang === 'fr') assert(dateLeft > middle - 20, 'French date on the right');
      else assert(dateLeft < body.left + 100, 'English date on the left');
    });
  }
}

test('the Cover Letter Editor uses the full width of the content area, as the Résumé Editor does', () => {
  const style = getComputedStyle(view);
  assertEqual([style.paddingTop, style.paddingRight, style.paddingBottom, style.paddingLeft], ['0px', '0px', '0px', '0px']);
  assertEqual(style.overflowY, 'hidden');
});

test('render: a hidden recipient, subject or paragraph is left out; the editor shows it dimmed', () => {
  const content = copy(SAMPLES.en);
  content.hidden_blocks = ['recipient', 'subject'];
  content.paragraphs[1].hidden = true;
  let sheet = sheetOf(content, 'classic');
  assertEqual(blockIds(sheet), ['sender', 'date', 'greeting', 'body', 'signoff']);
  assertEqual(sheet.querySelectorAll('.lt-paragraph').length, content.paragraphs.length - 1);
  sheet = sheetOf(content, 'classic', { editable: true, showHidden: true });
  assertEqual(blockIds(sheet), LETTER_BLOCKS);
  assert(sheet.querySelector('[data-id="recipient"]').classList.contains('is-hidden'), 'recipient dimmed');
  assert(sheet.querySelector('[data-id="subject"]').classList.contains('is-hidden'), 'subject dimmed');
  assert(sheet.querySelector('[data-id="p2"]').classList.contains('is-hidden'), 'paragraph dimmed');
});

test('render: updateBlock draws one block again and leaves the others', () => {
  const content = copy(SAMPLES.en);
  const sheet = sheetOf(content, 'classic', { editable: true, showHidden: true });
  const before = Object.fromEntries(LETTER_BLOCKS.map((id) => [id, sheet.querySelector(`.lt-body > [data-id="${id}"]`)]));
  content.subject = 'Another subject';
  render.updateBlock(sheet, content, 'classic', { editable: true, showHidden: true }, 'subject');
  for (const id of LETTER_BLOCKS) {
    const now = sheet.querySelector(`.lt-body > [data-id="${id}"]`);
    if (id === 'subject') assert(now !== before[id] && now.textContent === 'Another subject', 'subject redrawn');
    else assert(now === before[id], `${id} untouched`);
  }
  // A block hidden in reading comes back in its place.
  content.hidden_blocks = ['recipient'];
  const read = sheetOf(content, 'classic');
  assertEqual(blockIds(read).includes('recipient'), false);
  delete content.hidden_blocks;
  render.updateBlock(read, content, 'classic', {}, 'recipient');
  assertEqual(blockIds(read), LETTER_BLOCKS);
});

test('render: the body word count (shown paragraphs, markers and lone signs left out)', () => {
  const content = copy(SAMPLES.en);
  content.paragraphs = [
    { id: 'a', text: 'Grew **export** revenue by 30 % – fast.', hidden: false },
    { id: 'b', text: 'Hidden words here', hidden: true },
    { id: 'c', text: '[link label](https://example.com) two', hidden: false },
  ];
  // Grew export revenue by 30 fast (the "%" and the dash are no words), link label two
  assertEqual(wordCount(content), 9);
  assertEqual(wordCount({ paragraphs: [{ id: 'x', text: '', hidden: false }] }), 0);
});

// ---------- typography ----------

test('typography: the letter has its own eight parts, with ranges and selectors that draw', () => {
  assertEqual(typo.partsFor('letter').map((p) => p.key), ['name', 'sender_title', 'sender_contacts', 'recipient', 'date', 'subject', 'body', 'closing', 'signature']);
  assert(!typo.part('section_title', 'letter'), 'a résumé part is no letter part');
  assert(typo.part('signature', 'letter'), 'signature');
  assertEqual(typo.sizeOk('subject', 14, 'letter'), true);
  assertEqual(typo.sizeOk('subject', 14.5, 'letter'), false);
  for (const { key: tpl } of listTemplates()) {
    const sheet = sheetOf(copy(SAMPLES.en), tpl);
    for (const p of typo.partsFor('letter')) {
      const els = sheet.querySelectorAll(p.selector);
      assert(els.length > 0, `${tpl}: ${p.key} draws something`);
    }
    const para = sheet.querySelector('.lt-paragraph');
    assert(Math.abs(parseFloat(getComputedStyle(para).fontSize) - 10 * PT) < 0.05, `${tpl}: body default 10 pt`);
    // Every part's "Default" size is the size the template draws.
    for (const p of typo.partsFor('letter')) {
      const el = sheet.querySelector(p.selector);
      const drawn = parseFloat(getComputedStyle(el).fontSize) / PT;
      const defaultSize = p.defaults[tpl] || p.defaults.classic;
      assert(Math.abs(drawn - defaultSize) < 0.05, `${tpl}: ${p.key} draws ${drawn} pt, its default says ${defaultSize}`);
    }
  }
});

test('typography: the title line and the contacts are set apart', () => {
  const content = copy(SAMPLES.en);
  content.style = { fonts: { sender_title: { size: 13, family: 'georgia' } } };
  const sheet = sheetOf(content, 'classic');
  const title = getComputedStyle(sheet.querySelector('.lt-sender-title'));
  const contacts = getComputedStyle(sheet.querySelector('.lt-sender .doc-contacts'));
  assert(Math.abs(parseFloat(title.fontSize) - 13 * PT) < 0.05, `title ${title.fontSize}`);
  assert(title.fontFamily.includes('Georgia'), title.fontFamily);
  assert(Math.abs(parseFloat(contacts.fontSize) - 8.6 * PT) < 0.05, `contacts keep 8.6 pt: ${contacts.fontSize}`);
  assert(!contacts.fontFamily.includes('Georgia'), 'contacts keep their font');
});

test('typography: setFont on a letter part changes the sheet without a re-render; a résumé part is refused', () => {
  const { state, page } = setup();
  const sheet = page.element.querySelector('.doc-sheet');
  const para = page.element.querySelector('.lt-paragraph');
  assert(state.apply({ type: 'setFont', part: 'body', family: 'georgia', size: 11.5, weight: 700 }).ok, 'set');
  assert(page.element.querySelector('.doc-sheet') === sheet && page.element.querySelector('.lt-paragraph') === para, 'nothing redrawn');
  const cs = getComputedStyle(para);
  assert(Math.abs(parseFloat(cs.fontSize) - 11.5 * PT) < 0.05, `11.5 pt, got ${cs.fontSize}`);
  assertEqual(cs.fontWeight, '700');
  assert(cs.fontFamily.includes('Georgia'), cs.fontFamily);
  assert(getComputedStyle(page.element.querySelector('.lt-greeting')).fontFamily.includes('Georgia'), 'the greeting follows the body');
  assertEqual(state.apply({ type: 'setFont', part: 'section_title', size: 12 }).ok, false);
  assertEqual(state.apply({ type: 'setFont', part: 'signature', size: 18.5 }).ok, false, 'over the range');
  state.undo();
  assert(Math.abs(parseFloat(getComputedStyle(para).fontSize) - 10 * PT) < 0.05, 'undone');
  page.destroy();
});

test('typography: the tab lists the letter parts with their names', () => {
  const state = createEditorState(copy(SAMPLES.en), 'classic');
  const panel = createTypographyPanel({ state, page: { highlightPart() {} } });
  stage.replaceChildren(panel.element);
  const labels = Array.from(panel.element.querySelectorAll('.ty-label')).map((el) => el.textContent);
  assertEqual(labels, typo.partsFor('letter').map((p) => i18n.t(`typography.letter_part.${p.key}`)));
  assert(labels.every((l) => !l.startsWith('typography.')), 'every name translated');
  panel.destroy();
});

// ---------- state ----------

const ids = (state) => state.get().paragraphs.map((p) => p.id);

test('state: add, move, hide, delete paragraphs; each one undo step; never the last paragraph', () => {
  const state = createEditorState(copy(SAMPLES.en), 'classic');
  const seen = [];
  state.subscribe(({ changedSectionId }) => seen.push(changedSectionId));
  const added = state.apply({ type: 'addParagraph', afterId: 'p1', text: 'New one' });
  assert(added.ok && added.id, 'added');
  assertEqual(ids(state), ['p1', added.id, 'p2', 'p3', 'p4']);
  assert(state.apply({ type: 'moveParagraph', id: 'p4', toIndex: 0 }).ok, 'moved');
  assertEqual(ids(state), ['p4', 'p1', added.id, 'p2', 'p3']);
  assert(state.apply({ type: 'toggleParagraph', id: 'p2' }).ok, 'hidden');
  assertEqual(state.get().paragraphs[3].hidden, true);
  assert(state.apply({ type: 'removeParagraph', id: added.id }).ok, 'removed');
  assertEqual(ids(state), ['p4', 'p1', 'p2', 'p3']);
  assertEqual(seen, ['body', 'body', 'body', 'body'], 'only the body is drawn again');
  state.undo();
  assertEqual(ids(state), ['p4', 'p1', added.id, 'p2', 'p3']);
  state.undo();
  state.undo();
  state.undo();
  assertEqual(ids(state), ['p1', 'p2', 'p3', 'p4']);
  assertEqual(state.dirty(), false, 'back to the saved letter');
  state.redo();
  assertEqual(ids(state), ['p1', added.id, 'p2', 'p3', 'p4']);
  // never the last paragraph
  const one = createEditorState({ ...copy(SAMPLES.en), paragraphs: [{ id: 'only', text: 'x', hidden: false }] }, 'classic');
  const refused = one.apply({ type: 'removeParagraph', id: 'only' });
  assertEqual([refused.ok, refused.reason], [false, 'letter.last_paragraph']);
  // at most 12
  for (let i = 0; i < 8; i += 1) state.apply({ type: 'addParagraph' });
  assertEqual(state.get().paragraphs.length, 12);
  assertEqual(state.apply({ type: 'addParagraph' }).reason, 'letter.limit.paragraphs');
});

test('state: split a paragraph, edit every text field, show and hide blocks, the address lines', () => {
  const state = createEditorState(copy(SAMPLES.fr), 'modern');
  const split = state.apply({ type: 'splitParagraph', id: 'p1', before: 'Début.', after: 'Suite.' });
  assert(split.ok, 'split');
  assertEqual(state.get().paragraphs.slice(0, 2).map((p) => p.text), ['Début.', 'Suite.']);
  assertEqual(state.get().paragraphs[1].id, split.id);
  state.undo();
  assertEqual(state.get().paragraphs[0].text, SAMPLES.fr.paragraphs[0].text, 'one undo step');
  const paths = {
    'sender.name': 'Camille Martin', 'sender.title': 'Directrice', 'sender.contacts.c1.label': 'x@example.com',
    'recipient.lines.r1.text': 'Madame Test', place_date: 'Paris, le 9 décembre 2026', subject: 'Objet : test',
    greeting: 'Chère Madame,', 'paragraphs.p2.text': 'Nouveau texte', closing: 'Bien à vous.', 'signature.name': 'C. Martin',
  };
  const changed = [];
  state.subscribe(({ changedSectionId }) => changed.push(changedSectionId));
  for (const [path, value] of Object.entries(paths)) assert(state.apply({ type: 'setText', path, value, noMerge: true }).ok, path);
  assertEqual(changed, ['sender', 'sender', 'sender', 'recipient', 'date', 'subject', 'greeting', 'body', 'signoff', 'signoff']);
  assertEqual(state.get().subject, 'Objet : test', 'the no-break space kept');
  assertEqual(state.apply({ type: 'setText', path: 'header.name', value: 'x' }).ok, false, 'a résumé path is refused');
  assertEqual(state.apply({ type: 'setText', path: 'subject', value: 'x'.repeat(201) }).ok, false, 'too long');
  // blocks
  assert(state.apply({ type: 'toggleBlock', block: 'subject' }).ok, 'hide subject');
  assertEqual(state.get().hidden_blocks, ['subject']);
  assert(state.apply({ type: 'toggleBlock', block: 'subject' }).ok, 'show subject');
  assertEqual('hidden_blocks' in state.get(), false, 'nothing hidden: no list');
  assertEqual(state.apply({ type: 'toggleBlock', block: 'greeting' }).ok, false, 'only recipient and subject');
  // address lines
  const line = state.apply({ type: 'addLine', afterId: 'r2', text: 'Service RH' });
  assertEqual(state.get().recipient.lines.map((l) => l.id), ['r1', 'r2', line.id, 'r3', 'r4']);
  assert(state.apply({ type: 'moveLine', id: line.id, toIndex: 0 }).ok, 'moved');
  assert(state.apply({ type: 'removeLine', id: 'r4' }).ok, 'removed');
  assertEqual(state.get().recipient.lines.map((l) => l.id), [line.id, 'r1', 'r2', 'r3']);
  // contacts
  const contact = state.apply({ type: 'addContact', contactType: 'linkedin' });
  assert(contact.ok, 'contact added');
  assertEqual(state.get().sender.contacts.length, 4);
  // a résumé operation means nothing for a letter
  assertEqual(state.apply({ type: 'addSection', sectionType: 'custom' }).ok, false);
});

test('state: replaceAll takes a letter version and refuses a résumé', async () => {
  const state = createEditorState(copy(SAMPLES.en), 'classic');
  const resume = await (await fetch('/fixtures/sample_resume.json')).json();
  assertEqual(state.apply({ type: 'replaceAll', content: resume, template: 'classic' }).ok, false);
  const other = copy(SAMPLES.en);
  other.greeting = 'Hello,';
  assert(state.apply({ type: 'replaceAll', content: other, template: 'modern' }).ok, 'a letter version');
  assertEqual([state.get().greeting, state.template()], ['Hello,', 'modern']);
  state.undo();
  assertEqual([state.get().greeting, state.template()], [SAMPLES.en.greeting, 'classic']);
});

// ---------- the page: Enter and Backspace ----------

function setup(templateKey = 'classic', content = copy(SAMPLES.en)) {
  const state = createEditorState(content, templateKey);
  const notices = [];
  const layouts = [];
  const page = createPage({ state, scroller: stage, onNotice: (key, vars) => notices.push([key, vars]), onLayout: (laid) => layouts.push(laid.pages) });
  stage.replaceChildren(page.element);
  page.render();
  const field = (path) => page.element.querySelector(`[data-path="${path}"]`);
  return { state, page, notices, field, layouts };
}

const key = (el, k, extra = {}) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const typeInto = (el, text) => {
  el.textContent = text;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
};

function caretAt(el, where) {
  el.focus();
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(where === 'start');
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

function caretAtOffset(el, offset) {
  el.focus();
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let seen = 0;
  let node;
  while ((node = walker.nextNode())) {
    if (offset <= seen + node.nodeValue.length) break;
    seen += node.nodeValue.length;
  }
  const range = document.createRange();
  range.setStart(node, offset - seen);
  range.collapse(true);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

test('page: every letter field is editable in place; typing redraws nothing', () => {
  const { state, page, field } = setup();
  for (const path of ['sender.name', 'sender.title', 'recipient.lines.r1.text', 'place_date', 'subject', 'greeting', 'paragraphs.p1.text', 'closing', 'signature.name']) {
    assert(field(path) && field(path).hasAttribute('contenteditable'), path);
  }
  const blocks = Array.from(page.element.querySelectorAll('.lt-body > *'));
  const greeting = field('greeting');
  greeting.focus();
  typeInto(greeting, 'Dear hiring team,');
  assertEqual(state.get().greeting, 'Dear hiring team,');
  const after = Array.from(page.element.querySelectorAll('.lt-body > *'));
  assert(blocks.every((el, i) => el === after[i]), 'no block replaced');
  page.destroy();
});

test('page: a typed or stored no-break space stays (French "Objet :" never breaks at the colon)', () => {
  const { state, page, field } = setup();
  const subject = field('subject');
  subject.focus();
  typeInto(subject, 'Objet : candidature à Lyon ');
  assertEqual(state.get().subject, 'Objet : candidature à Lyon ', 'between words kept; the trailing one is the browser\'s');
  const paragraph = field('paragraphs.p1.text');
  paragraph.focus();
  typeInto(paragraph, '« Merci » et 12 000 €');
  assertEqual(state.get().paragraphs[0].text, '« Merci » et 12 000 €');
  page.destroy();
});

test('page: Enter in a paragraph makes a new paragraph after it (one undo step); at the end, an empty one', () => {
  const { state, page, field } = setup();
  const p2 = field('paragraphs.p2.text');
  const text = state.get().paragraphs[1].text;
  const cut = text.indexOf(' I lead');
  caretAtOffset(p2, cut - 4); // visible text: the four * of the bold are not shown
  assertEqual(key(p2, 'Enter'), false, 'Enter is taken');
  const list = state.get().paragraphs;
  assertEqual(list.length, 5);
  assertEqual(list[1].text, text.slice(0, cut), 'the first part, its bold kept');
  assertEqual(list[2].text, text.slice(cut + 1), 'the second part, a new paragraph');
  assertEqual(document.activeElement.dataset.path, `paragraphs.${list[2].id}.text`, 'the caret in the new paragraph');
  assert(page.element.querySelector(`[data-id="${list[2].id}"]`), 'drawn on the page');
  state.undo();
  assertEqual(state.get().paragraphs.map((p) => p.text), SAMPLES.en.paragraphs.map((p) => p.text), 'one undo step');
  // at the end of the last paragraph: a new empty one
  const p4 = field('paragraphs.p4.text');
  caretAt(p4, 'end');
  key(p4, 'Enter');
  const now = state.get().paragraphs;
  assertEqual([now.length, now[4].text], [5, '']);
  assertEqual(document.activeElement.dataset.path, `paragraphs.${now[4].id}.text`);
  page.destroy();
});

test('page: Shift+Return is a line break kept in the paragraph; Enter before or after it keeps it', () => {
  const content = copy(SAMPLES.en);
  content.paragraphs[0].text = 'Line one here\nLine two there';
  const { state, page, field } = setup('classic', content);
  const p1 = () => field('paragraphs.p1.text');
  // Enter before the break: the break stays in the second half
  caretAtOffset(p1(), 5);
  key(p1(), 'Enter');
  let list = state.get().paragraphs;
  assertEqual([list[0].text, list[1].text], ['Line', 'one here\nLine two there']);
  state.undo();
  assertEqual(state.get().paragraphs[0].text, 'Line one here\nLine two there', 'undo restores the paragraph');
  assertEqual(state.get().paragraphs.length, 4);
  // Enter after the break: the break stays in the first half
  caretAtOffset(p1(), 18);
  key(p1(), 'Enter');
  list = state.get().paragraphs;
  assertEqual([list[0].text, list[1].text], ['Line one here\nLine', 'two there']);
  state.undo();
  assertEqual(state.get().paragraphs[0].text, 'Line one here\nLine two there');
  // Shift+Return types a break that is stored
  const p2 = field('paragraphs.p2.text');
  caretAtOffset(p2, 7);
  key(p2, 'Enter', { shiftKey: true });
  assert(state.get().paragraphs[1].text.includes('\n'), `a break stored: ${JSON.stringify(state.get().paragraphs[1].text.slice(0, 20))}`);
  assertEqual(state.get().paragraphs.length, 4, 'no new paragraph');
  page.destroy();
});

test('page: Backspace at the start of an empty paragraph removes it (one undo step); never the last', () => {
  const { state, page, field } = setup();
  const r = state.apply({ type: 'addParagraph', afterId: 'p2' });
  const empty = field(`paragraphs.${r.id}.text`);
  caretAt(empty, 'start');
  assertEqual(key(empty, 'Backspace'), false, 'taken');
  assertEqual(ids(state), ['p1', 'p2', 'p3', 'p4']);
  assertEqual(document.activeElement.dataset.path, 'paragraphs.p2.text', 'the caret at the end of the one above');
  state.undo();
  assertEqual(ids(state), ['p1', 'p2', r.id, 'p3', 'p4'], 'undo brings it back');
  const full = field('paragraphs.p1.text');
  caretAt(full, 'start');
  assertEqual(key(full, 'Backspace'), true, 'a paragraph with text deletes characters as usual');
  page.destroy();
  // the last paragraph stays, with a notice
  const one = setup('classic', { ...copy(SAMPLES.en), paragraphs: [{ id: 'only', text: '', hidden: false }] });
  const only = one.field('paragraphs.only.text');
  caretAt(only, 'start');
  key(only, 'Backspace');
  assertEqual(one.state.get().paragraphs.length, 1);
  assertEqual(one.notices.map((n) => n[0]), ['letter.last_paragraph']);
  one.page.destroy();
});

test('page: Enter in an address line adds the next line; Backspace in an empty one removes it', () => {
  const { state, page, field } = setup();
  const r2 = field('recipient.lines.r2.text');
  caretAt(r2, 'end');
  key(r2, 'Enter');
  const lines = state.get().recipient.lines;
  assertEqual(lines.length, 5);
  assertEqual(lines[2].text, '');
  const created = document.activeElement;
  assertEqual(created.dataset.path, `recipient.lines.${lines[2].id}.text`);
  key(created, 'Backspace');
  assertEqual(state.get().recipient.lines.map((l) => l.id), ['r1', 'r2', 'r3', 'r4']);
  page.destroy();
});

test('page: a structural change redraws only its block; the page count is reported', async () => {
  const { state, page, layouts } = setup();
  const sender = page.element.querySelector('[data-id="sender"]');
  const signoff = page.element.querySelector('[data-id="signoff"]');
  state.apply({ type: 'toggleBlock', block: 'subject' });
  assert(page.element.querySelector('[data-id="subject"]').classList.contains('is-hidden'), 'dimmed while editing');
  state.apply({ type: 'toggleParagraph', id: 'p3' });
  assert(page.element.querySelector('[data-id="sender"]') === sender && page.element.querySelector('[data-id="signoff"]') === signoff, 'other blocks untouched');
  page.layoutSoon();
  await until(() => layouts.length, 'a layout');
  assertEqual(layouts[layouts.length - 1], 1, 'one page');
  const long = 'A sentence long enough to fill the page quickly, again and again. '.repeat(25).trim();
  for (const id of ['p1', 'p2', 'p4']) assert(state.apply({ type: 'setText', path: `paragraphs.${id}.text`, value: long }).ok, id);
  page.layoutSoon();
  await until(() => layouts[layouts.length - 1] === 2, 'two pages reported');
  page.destroy();
});

// ---------- the view, against the browser mock ----------

let profileCount = 0;
async function openEditor(extra = {}) {
  leaveLetterEditor();
  const profile = await call('profile_create', `Letter tester ${++profileCount}`);
  await call('profile_open', profile.id);
  const ctx = { state: { active: profile }, params: {}, setParams: () => {}, go: () => {}, ...extra };
  view.replaceChildren(renderLetterEditor(ctx));
  await until(() => view.querySelector('.ed-page .doc-sheet.doc-letter'), 'the letter page');
  return ctx;
}
const vfield = (path) => view.querySelector(`[data-path="${path}"]`);
const status = () => view.querySelector('.ed-status').textContent;
const button = (scope, label) => Array.from(scope.querySelectorAll('button')).find((b) => b.textContent.trim() === label || b.getAttribute('aria-label') === label);
const notices = () => Array.from(view.querySelectorAll('.ed-notice')).map((n) => n.textContent);

test('view: opens the most recent letter with its panel, the letter parts and the word count', async () => {
  await openEditor();
  const doc = (await call('documents_list', 'letter'))[0];
  assertEqual(view.querySelector('.ed-doc-title').textContent, doc.title);
  const rows = Array.from(view.querySelectorAll('.lt-tree > .ed-row')).map((r) => r.dataset.key);
  assertEqual(rows, ['sender', 'recipient', 'date', 'subject', 'greeting', 'p:p1', 'p:p2', 'p:p3', 'p:p4', 'closing', 'signature']);
  const words = wordCount((await call('document_get', doc.id)).content);
  assertEqual(view.querySelector('.ed-status-extra').textContent, `${words} words`);
  assert(words > 100, 'the sample has a real body');
  assertEqual(view.querySelectorAll('.ed-tailor').length, 0, 'no Tailor button on a letter');
  typeInto(vfield('paragraphs.p1.text'), 'Three short words');
  assertEqual(view.querySelector('.ed-status-extra').textContent, `${words - wordCount({ paragraphs: [SAMPLES.en.paragraphs[0]] }) + 3} words`);
  assertEqual(status(), i18n.t('editor.status.unsaved'));
});

test('view: the panel adds, moves, hides and deletes paragraphs, hides the recipient; Save keeps it', async () => {
  await openEditor();
  const doc = (await call('documents_list', 'letter'))[0];
  const tree = view.querySelector('.lt-tree');
  button(view, i18n.t('letter.panel.add_paragraph')).click();
  let list = await until(() => view.querySelectorAll('.lt-tree > .ed-row-entry').length === 5 && view.querySelectorAll('.lt-tree > .ed-row-entry'), 'five paragraphs');
  const added = list[list.length - 1].dataset.key.slice(2);
  assertEqual(document.activeElement.dataset.path, `paragraphs.${added}.text`, 'the caret in the new paragraph');
  // move p2 up with the button, then with Alt+Down from its name
  button(tree.querySelector('[data-key="p:p2"]'), i18n.t('letter.up.paragraph')).click();
  const name = () => view.querySelector('[data-key="p:p2"] .lt-row-name');
  name().focus();
  name().dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', altKey: true, bubbles: true, cancelable: true }));
  const order = () => Array.from(view.querySelectorAll('.lt-tree > .ed-row-entry')).map((r) => r.dataset.key.slice(2));
  assertEqual(order(), ['p1', 'p2', 'p3', 'p4', added]);
  assertEqual(document.activeElement, name(), 'the moved row keeps the focus');
  button(view.querySelector('[data-key="p:p3"]'), i18n.t('letter.hide.paragraph')).click();
  assert(view.querySelector('[data-key="p:p3"]').classList.contains('is-hidden'), 'hidden in the panel');
  assert(view.querySelector('.lt-paragraph[data-id="p3"]').classList.contains('is-hidden'), 'dimmed on the page');
  button(view.querySelector(`[data-key="p:${added}"]`), i18n.t('letter.delete.paragraph')).click();
  assertEqual(order(), ['p1', 'p2', 'p3', 'p4']);
  button(view.querySelector('[data-key="recipient"]'), i18n.t('letter.hide.recipient')).click();
  assert(view.querySelector('.lt-address').classList.contains('is-hidden'), 'recipient dimmed');
  button(view, i18n.t('editor.save.button')).click();
  await until(() => status().startsWith('Saved at'), 'saved');
  const stored = (await call('document_get', doc.id)).content;
  assertEqual(stored.hidden_blocks, ['recipient']);
  assertEqual(stored.paragraphs.map((p) => [p.id, p.hidden]), [['p1', false], ['p2', false], ['p3', true], ['p4', false]]);
  // undo all the way back with the toolbar
  for (let i = 0; i < 6; i += 1) button(view, i18n.t('editor.undo')).click();
  assertEqual(order(), ['p1', 'p2', 'p3', 'p4']);
  assertEqual(view.querySelector('.lt-address').classList.contains('is-hidden'), false, 'recipient back');
});

test('view: a calm notice when the letter runs onto a second page, gone when it fits again', async () => {
  await openEditor();
  const text = i18n.t('letter.second_page');
  assertEqual(notices().some((n) => n.includes(text)), false, 'the sample fits');
  const long = 'This sentence makes the paragraph much longer than any letter should be. '.repeat(14).trim();
  typeInto(vfield('paragraphs.p1.text'), long);
  typeInto(vfield('paragraphs.p2.text'), long);
  await until(() => notices().some((n) => n.includes(text)), 'the second-page notice');
  const notice = Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(text));
  assertEqual(notice.getAttribute('role'), null, 'not an alert');
  assert(notice.classList.contains('is-info'), 'calm (info)');
  assert(!view.querySelector('.dialog-backdrop'), 'nothing blocks');
  button(view, i18n.t('editor.undo')).click();
  button(view, i18n.t('editor.undo')).click();
  assertEqual(vfield('paragraphs.p1.text').textContent, SAMPLES.en.paragraphs[0].text, 'undone');
  // The page measures again on the next frame after an undo; headless Chrome draws no frames
  // here, so a keystroke (measured after a pause) stands in for it.
  typeInto(vfield('paragraphs.p1.text'), vfield('paragraphs.p1.text').textContent);
  await until(() => !notices().some((n) => n.includes(text)), 'the notice gone');
});

test('view: the second-page notice counts what prints: hidden paragraphs are left out', async () => {
  await openEditor();
  const text = i18n.t('letter.second_page');
  const shown = () => notices().some((n) => n.includes(text));
  const long = 'This sentence makes the paragraph much longer than any letter should be. '.repeat(14).trim();
  typeInto(vfield('paragraphs.p1.text'), long);
  typeInto(vfield('paragraphs.p2.text'), long);
  await until(shown, 'the notice');
  button(view.querySelector('[data-key="p:p1"]'), i18n.t('letter.hide.paragraph')).click();
  assert(view.querySelector('.lt-paragraph[data-id="p1"]').classList.contains('is-hidden'), 'p1 still drawn, dimmed');
  // a keystroke stands in for the frame headless Chrome does not draw (see above)
  typeInto(vfield('greeting'), vfield('greeting').textContent);
  await until(() => !shown(), 'the notice gone: the PDF holds one page');
  assertEqual(view.querySelectorAll('.lt-measure .doc-sheet').length, 0, 'nothing left in the measuring box');
  button(view.querySelector('[data-key="p:p1"]'), i18n.t('letter.show.paragraph')).click();
  typeInto(vfield('greeting'), vfield('greeting').textContent);
  await until(shown, 'the notice again');
});

test('view: New letter from the header of a résumé copies only name, title and contacts', async () => {
  await openEditor();
  const resume = (await call('documents_list', 'resume'))[0];
  const full = (await call('document_get', resume.id)).content;
  view.querySelector('.ed-docs-btn').click();
  const add = await until(() => button(document.body, i18n.t('letter.new.button')), 'New letter');
  add.click();
  const form = await until(() => document.querySelector('.dialog .lt-new-form'), 'the New letter form');
  const fromResume = form.querySelector('#lt-new-from-resume');
  await until(() => !fromResume.disabled, 'the résumés listed');
  form.querySelector('#lt-new-title').value = 'Letter for Nordvik';
  form.querySelector('#lt-new-lang-fr').checked = true;
  fromResume.checked = true;
  fromResume.dispatchEvent(new Event('change', { bubbles: true }));
  assertEqual(form.querySelector('#lt-new-resume').disabled, false);
  form.querySelector('#lt-new-resume').value = resume.id;
  form.requestSubmit();
  await until(() => view.querySelector('.ed-doc-title') && view.querySelector('.ed-doc-title').textContent === 'Letter for Nordvik', 'the new letter open');
  const doc = (await call('documents_list', 'letter'))[0];
  const content = (await call('document_get', doc.id)).content;
  assertEqual([doc.language, content.language], ['fr', 'fr']);
  assertEqual(content.sender.name, full.header.name);
  assertEqual(content.sender.title, full.header.title);
  assertEqual(content.sender.contacts.map((c) => [c.type, c.label]), full.header.contacts.map((c) => [c.type, c.label]));
  assertEqual(content.signature.name, full.header.name);
  assert(content.paragraphs.every((p) => /^\[/.test(p.text)), 'placeholder wording in brackets');
  assertEqual(view.querySelector('.ed-lang').textContent, 'FR');
  // a blank letter
  const blank = await call('document_create', 'letter', 'Blank', 'en');
  const bc = (await call('document_get', blank.id)).content;
  assertEqual(bc.sender.name, '');
  assert(bc.paragraphs.length >= 1, 'starter paragraphs');
});

test('view: Mark as sent offers this letter as the application\'s letter', async () => {
  await openEditor();
  const doc = (await call('documents_list', 'letter'))[0];
  const sent = await until(() => { const b = view.querySelector('.ed-sent'); return b && !b.hidden && b; }, 'the Mark as sent button');
  sent.click();
  const select = await until(() => {
    const dialog = document.querySelector('.dialog');
    return dialog && Array.from(dialog.querySelectorAll('select')).find((s) => Array.from(s.options).some((o) => o.value === doc.id));
  }, 'the letter select');
  assertEqual(select.value, doc.id, 'the letter is preset');
  const cancel = Array.from(document.querySelectorAll('.dialog button')).find((b) => /cancel/i.test(b.textContent));
  if (cancel) cancel.click();
  await until(() => !document.querySelector('.dialog'), 'the dialog closed');
});

test('view: unsaved letter changes are asked about when quitting; the letter keeps them across views', async () => {
  const ctx = await openEditor();
  typeInto(vfield('greeting'), 'Kept greeting,');
  leaveLetterEditor();
  view.replaceChildren(renderLetterEditor(ctx));
  await until(() => vfield('greeting'), 'the page again');
  assertEqual(vfield('greeting').textContent, 'Kept greeting,', 'the session kept the change');
  assertEqual(window.__tailoredConfirmQuit(), true);
  const cancel = await until(() => {
    const dialog = document.querySelector('.dialog-backdrop .ed-dialog');
    return dialog && dialog.textContent.includes('quitting') && button(dialog, i18n.t('editor.unsaved.cancel'));
  }, 'the quit question');
  cancel.click();
  await until(() => !document.querySelector('.dialog-backdrop'), 'closed');
  button(view, i18n.t('editor.save.button')).click();
  await until(() => status().startsWith('Saved at'), 'saved');
});

// The tool row and top bar of both editors at the app window's usual widths, in French and in
// English: nothing wraps, overlaps or is cut, and the document's title keeps room (measured in
// an iframe that wide, so editor.css's media queries apply).
const TITLE_MIN = 160; // px of the title drawn, unless the whole title is shorter
const described = (name, r, width) => `${name} at ${width} px (window ${r.window}, row ${r.toolsWidth} for ${r.toolsNeeded} [${r.toolsClass}], title ${r.title.shown} of ${r.title.full}, bar ${r.bar.join(' | ')}, groups ${r.groups.join('/')}; ${r.labels.join(' | ')})`;
for (const ui of ['fr', 'en']) {
  for (const width of [1100, 1280]) {
    test(`toolbar: in ${ui === 'fr' ? 'French' : 'English'} at ${width} px, both editors' top bar and tool row fit`, async () => {
      const frame = document.createElement('iframe');
      frame.style.cssText = `width: ${width}px; height: 800px; border: 0; position: absolute; left: -${width + 50}px; top: 0`;
      frame.src = `/tests/letter_toolbar_frame.html?lang=${ui}&ui=${ui}&splash=0`;
      document.body.appendChild(frame);
      try {
        await until(() => frame.contentWindow && frame.contentWindow.__measure, 'the frame', 10000);
        const result = await frame.contentWindow.__measure;
        for (const name of ['letter', 'resume']) {
          const r = result[name];
          assertEqual(r.problems, [], described(name, r, width));
          assert(r.title.shown >= Math.min(TITLE_MIN, r.title.full) - 1, `the title keeps room: ${described(name, r, width)}`);
        }
      } finally {
        frame.remove();
      }
    });
  }
}

test('view: New letter from my résumé lists them by industry and starts on the newest', async () => {
  await openEditor();
  const older = await call('document_create', 'resume', 'CV agri', 'en');
  await call('document_set_meta', older.id, { company: 'Moulins Invented', role: 'Buyer', industry: 'Agri-food' });
  const newer = await call('document_create', 'resume', 'CV zeta', 'en');
  await call('document_set_meta', newer.id, { company: 'Zeta Invented', role: 'Analyst', industry: 'Zoology' });
  const newest = (await call('documents_list', 'resume'))[0];
  view.querySelector('.ed-docs-btn').click();
  const add = await until(() => button(document.body, i18n.t('letter.new.button')), 'New letter');
  add.click();
  const form = await until(() => document.querySelector('.dialog .lt-new-form'), 'the New letter form');
  const select = form.querySelector('#lt-new-resume');
  await until(() => select.options.length >= 3, 'the résumés listed');
  assert(select.querySelectorAll('optgroup').length >= 2, 'grouped by industry');
  assert(select.options[0].value !== newest.id, 'the newest is not the first option shown');
  assertEqual(select.value, newest.id, 'the newest résumé is chosen, as before');
  const dialog = form.closest('.dialog');
  const cancel = Array.from(dialog.querySelectorAll('button')).find((b) => /cancel/i.test(b.textContent));
  if (cancel) cancel.click();
  else document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  await until(() => !document.querySelector('.dialog .lt-new-form'), 'the form closed');
});

run();
