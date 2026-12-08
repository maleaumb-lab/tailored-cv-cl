// Tests for typography: the font list and its checks, the sheet's custom properties and what
// doc.css draws with them, the state operations (setFont, resetFonts) and their undo, the
// page (no re-render, the highlighted part) and the Typography tab.
import { test, assert, assertEqual, run } from './harness.js';
import * as typo from '/js/doc/typography.js';
import { list as listTemplates } from '/js/doc/templates.js';
import * as render from '/js/doc/render.js';
import { createEditorState } from '/js/editor/state.js';
import { createPage } from '/js/editor/page.js';
import { createTypographyPanel, createPanelTabs } from '/js/editor/typography_panel.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const sample = await (await fetch('/fixtures/sample_resume.json')).json();
const copy = (value) => JSON.parse(JSON.stringify(value));
const json = (value) => JSON.stringify(value);
const stage = document.getElementById('stage');
const side = document.getElementById('side');
const PT = 96 / 72;

const near = (a, b, message) => assert(Math.abs(a - b) < 0.02, `${message}: expected ${b}, got ${a}`);

function sheetOf(content, template) {
  const sheet = render.renderDocument(content, template, {});
  stage.replaceChildren(sheet);
  return sheet;
}

// The part's element that shows the template's own size: in Modern, the main column's one
// when there is one (the side column draws a few parts smaller).
function main(sheet, partKey) {
  const all = Array.from(sheet.querySelectorAll(typo.part(partKey).selector));
  return all.find((el) => !el.closest('.doc-side')) || all[0];
}

// Where Modern draws a part at another size than the Typography tab's "Default", a chosen
// size keeps that proportion (doc.css): the side column's entry titles and text, main-column tags.
function scale(el, partKey, template) {
  if (template !== 'modern') return 1;
  const inSide = Boolean(el.closest('.doc-side'));
  if (inSide && partKey === 'entry_title') return 8.8 / 10;
  if (inSide && partKey === 'body') return 8.4 / 9.5;
  if (!inSide && partKey === 'tags') return 9.5 / 8;
  return 1;
}

function looks(sheet) {
  const out = {};
  for (const p of typo.PARTS) {
    out[p.key] = Array.from(sheet.querySelectorAll(p.selector)).map((el) => {
      const cs = getComputedStyle(el);
      return [cs.fontFamily, cs.fontSize, cs.fontWeight, cs.lineHeight];
    });
  }
  const surname = sheet.querySelector('.doc-surname');
  out.surname = getComputedStyle(surname).fontWeight;
  return out;
}

const FULL = {
  fonts: {
    name: { family: 'baskerville', size: 30, weight: 500 },
    headline: { family: 'georgia', size: 13, weight: 700 },
    contacts: { family: 'courier_new', size: 10, weight: 700 },
    section_title: { family: 'helvetica', size: 15, weight: 400 },
    entry_title: { family: 'didot', size: 12.5, weight: 400 },
    organisation: { family: 'verdana', size: 11, weight: 700 },
    meta: { family: 'menlo', size: 10.5, weight: 700 },
    body: { family: 'palatino', size: 11.5, weight: 700 },
    tags: { family: 'optima', size: 10.5, weight: 700 },
  },
};

// ---------- the list ----------

test('typography: 20 families from macOS 11, each with a stack ending in a generic family', () => {
  assertEqual(typo.FONTS.length, 20);
  assertEqual(new Set(typo.FONTS.map((f) => f.key)).size, 20);
  const generic = { sans: 'sans-serif', serif: 'serif', mono: 'monospace' };
  for (const f of typo.FONTS) {
    assert(f.stack.trim().endsWith(generic[f.category]), f.key);
    assert(f.weights.length > 0 && f.weights.every((w) => typo.WEIGHTS.includes(w)), f.key);
  }
  assert(typo.font('new_york').stack.startsWith('ui-serif'), 'New York through ui-serif');
  assertEqual(typo.font('iowan_old_style'), null);
});

test('typography: the parts, their ranges and sizes in steps of 0.5', () => {
  assertEqual(typo.PARTS.map((p) => p.key), ['name', 'headline', 'contacts', 'section_title', 'entry_title', 'organisation', 'meta', 'body', 'tags']);
  assertEqual(typo.sizes('body'), [8, 8.5, 9, 9.5, 10, 10.5, 11, 11.5, 12]);
  assertEqual(typo.sizes('name').length, 41);
  assert(typo.sizeOk('name', 16) && typo.sizeOk('name', 36) && !typo.sizeOk('name', 36.5) && !typo.sizeOk('name', 20.25));
  assert(!typo.sizeOk('body', '10') && !typo.sizeOk('body', NaN) && !typo.sizeOk('nope', 10));
});

test('typography: styleErrors says what content.validate says', () => {
  assertEqual(typo.styleErrors(undefined), []);
  assertEqual(typo.styleErrors(FULL), []);
  assertEqual(typo.styleErrors({}), []);
  assertEqual(typo.styleErrors('x'), ['style: must be an object']);
  assertEqual(typo.styleErrors({ fonts: [] }), ['style.fonts: must be an object']);
  assertEqual(typo.styleErrors({ colours: 1 }), ["style: unknown key 'colours'"]);
  assertEqual(typo.styleErrors({ fonts: { footer: {} } }), ['style.fonts.footer: unknown part']);
  assertEqual(typo.styleErrors({ fonts: { body: { size: 13 } } }), ['style.fonts.body.size: not usable']);
  assertEqual(typo.styleErrors({ fonts: { body: { weight: 600 } } }), ['style.fonts.body.weight: not usable']);
  assertEqual(typo.styleErrors({ fonts: { body: { family: 'comic_sans' } } }), ['style.fonts.body.family: not usable']);
  assertEqual(typo.styleErrors({ fonts: { body: { colour: 'red' } } }), ["style.fonts.body: unknown key 'colour'"]);
});

// ---------- the sheet ----------

test('render: a document without style sets no custom property and draws each part at the template size', () => {
  for (const { key: template } of listTemplates()) {
    const sheet = sheetOf(copy(sample), template);
    assert(!/--doc-(font|size|weight)-/.test(sheet.getAttribute('style') || ''), `${template}: no override on the sheet`);
    for (const p of typo.PARTS) {
      const el = main(sheet, p.key);
      assert(el, `${template}: the sample shows ${p.key}`);
      near(parseFloat(getComputedStyle(el).fontSize), (p.defaults[template] || p.defaults.classic) * PT, `${template} ${p.key} size`);
    }
  }
});

test('render: each override reaches its part and only its part, in both templates', () => {
  for (const template of ['classic', 'modern']) {
    const plain = looks(sheetOf(copy(sample), template));
    for (const p of typo.PARTS) {
      const content = copy(sample);
      content.style = { fonts: { [p.key]: FULL.fonts[p.key] } };
      const sheet = sheetOf(content, template);
      const styled = looks(sheet);
      const want = FULL.fonts[p.key];
      for (const el of sheet.querySelectorAll(p.selector)) {
        const cs = getComputedStyle(el);
        assertEqual(cs.fontFamily, typo.font(want.family).stack, `${template} ${p.key} family`);
        // Changed on purpose in the fix pass (A4): Modern's side column keeps its proportion.
        near(parseFloat(cs.fontSize), want.size * scale(el, p.key, template) * PT, `${template} ${p.key} size`);
        assertEqual(cs.fontWeight, String(want.weight), `${template} ${p.key} weight`);
      }
      for (const other of typo.PARTS) {
        if (other.key === p.key) continue;
        assertEqual(styled[other.key], plain[other.key], `${template}: ${p.key} leaves ${other.key} as it was`);
      }
    }
  }
});

test('render: in Modern, a chosen size keeps the side column smaller than the main column', () => {
  const content = copy(sample);
  content.style = { fonts: { body: { size: 12 }, entry_title: { size: 13 } } };
  const sheet = sheetOf(content, 'modern');
  const sideText = sheet.querySelector('.doc-side .doc-compact .doc-entry-text');
  const sideTitle = sheet.querySelector('.doc-side .doc-compact .doc-entry-title');
  assert(sideText && sideTitle, 'the sample has side entries');
  near(parseFloat(getComputedStyle(sideText).fontSize), 12 * 8.4 / 9.5 * PT, 'side text');
  near(parseFloat(getComputedStyle(sideTitle).fontSize), 13 * 0.88 * PT, 'side entry title');
  near(parseFloat(getComputedStyle(main(sheet, 'body')).fontSize), 12 * PT, 'main text at the chosen size');
  // the custom properties hold the chosen, validated values; the proportion is CSS's
  assertEqual(sheet.style.getPropertyValue('--doc-size-body'), '12pt');
  assertEqual(sheet.style.getPropertyValue('--doc-size-entry-title'), '13pt');
});

test('render: the name weight covers the surname; without one the surname stays bold', () => {
  const content = copy(sample);
  content.style = { fonts: { name: { weight: 400 } } };
  assertEqual(looks(sheetOf(content, 'classic')).surname, '400');
  assertEqual(looks(sheetOf(copy(sample), 'classic')).surname, '700');
});

test('applyStyle: overrides come and go; with none left the sheet draws exactly as without style', () => {
  for (const template of ['classic', 'modern']) {
    const sheet = sheetOf(copy(sample), template);
    const before = looks(sheet);
    const content = copy(sample);
    content.style = copy(FULL);
    typo.applyStyle(sheet, content);
    assert(json(looks(sheet)) !== json(before), 'the overrides show');
    typo.applyStyle(sheet, copy(sample));
    assertEqual(looks(sheet), before, `${template}: back to the template's own`);
    assert(!/--doc-/.test(sheet.getAttribute('style') || ''), 'no property left');
  }
});

test('applyStyle: unusable values are ignored', () => {
  const sheet = sheetOf(copy(sample), 'classic');
  typo.applyStyle(sheet, { style: { fonts: { body: { family: 'comic_sans', size: 99, weight: 600 }, footer: { size: 10 } } } });
  assert(!/--doc-/.test(sheet.getAttribute('style') || ''));
});

// The sample with its experience entries twice (about 3 pages).
function long() {
  const c = copy(sample);
  const exp = c.sections.find((s) => s.type === 'experience');
  exp.entries.push(...exp.entries.map((e, i) => ({ ...copy(e), id: `x${i}`, bullets: e.bullets.map((b, j) => ({ ...b, id: `x${i}b${j}` })) })));
  return c;
}

test('layout: bigger fonts take more room, and nothing crosses a page edge', () => {
  for (const template of ['classic', 'modern']) {
    const flowHeight = (sheet) => Math.max(...Array.from(sheet.querySelectorAll('.doc-flow'), (f) => f.getBoundingClientRect().height));
    const plainSheet = sheetOf(long(), template);
    const plain = render.layoutPages(plainSheet).pages;
    const plainHeight = flowHeight(plainSheet);
    const content = long();
    content.style = { fonts: { body: { family: 'verdana', size: 12 }, entry_title: { size: 13 }, organisation: { size: 12 }, section_title: { size: 16 }, meta: { size: 11 } } };
    const sheet = sheetOf(content, template);
    const { pages } = render.layoutPages(sheet);
    assert(flowHeight(sheet) > plainHeight * 1.2, `${template}: the text takes more room (${flowHeight(sheet)} vs ${plainHeight})`);
    assert(pages >= plain, `${template}: ${pages} pages >= ${plain}`);
    const top = sheet.getBoundingClientRect().top;
    const mm = 96 / 25.4;
    for (const unit of sheet.querySelectorAll('.doc-keep')) {
      if (unit.parentElement.closest('.doc-keep')) continue;
      const r = unit.getBoundingClientRect();
      if (r.height > 273 * mm) continue;
      const page = Math.floor((r.top - top) / (297 * mm));
      assert(r.bottom - top <= page * 297 * mm + 285 * mm + 1, `${template}: a unit crosses the bottom margin of page ${page + 1}`);
    }
  }
});

// ---------- the state ----------

function fresh(template = 'classic', content = copy(sample), options) {
  return createEditorState(content, template, options);
}

test('setFont: sets fields, null clears one, an emptied part and style go away; undo gives the original', () => {
  let clock = 0;
  const state = fresh('classic', copy(sample), { now: () => clock });
  const original = state.get();
  const events = [];
  state.subscribe((e) => events.push(e));
  assertEqual(state.apply({ type: 'setFont', part: 'body', family: 'georgia', size: 10.5 }).ok, true);
  assertEqual(state.get().style, { fonts: { body: { family: 'georgia', size: 10.5 } } });
  assertEqual(events[0].changedSectionId, 'style');
  assert(state.dirty(), 'dirty');
  assert(state.get().sections === original.sections && state.get().header === original.header, 'the rest is shared');
  clock += 5000;
  state.apply({ type: 'setFont', part: 'body', family: null });
  assertEqual(state.get().style, { fonts: { body: { size: 10.5 } } });
  clock += 5000;
  state.apply({ type: 'setFont', part: 'body', size: null });
  assert(!('style' in state.get()), 'no style left');
  state.undo();
  state.undo();
  state.undo();
  assert(state.get() === original && !state.dirty(), 'back to the original, clean');
});

test('setFont: unknown part, family, size or weight is refused with no step', () => {
  const state = fresh();
  for (const op of [
    { part: 'footer', size: 10 },
    { part: 'body', family: 'comic_sans' },
    { part: 'body', size: 12.5 },
    { part: 'body', size: '10' },
    { part: 'body', weight: 600 },
    { part: 'body' },
    { part: '__proto__', size: 10 },
  ]) {
    const result = state.apply({ type: 'setFont', ...op });
    assertEqual(result.ok, false, json(op));
    assertEqual(result.reason, 'editor.bad_value', json(op));
  }
  assert(!state.canUndo() && !('style' in state.get()));
});

test('setFont: changes to one part within 1 s are one undo step; another part or a pause makes a new one', () => {
  let clock = 0;
  const state = fresh('classic', copy(sample), { now: () => clock });
  state.apply({ type: 'setFont', part: 'body', size: 10 });
  clock += 400;
  state.apply({ type: 'setFont', part: 'body', size: 10.5 });
  clock += 400;
  state.apply({ type: 'setFont', part: 'body', family: 'georgia' });
  clock += 400;
  state.apply({ type: 'setFont', part: 'name', size: 30 });
  clock += 1500;
  state.apply({ type: 'setFont', part: 'name', size: 31 });
  state.undo();
  assertEqual(state.get().style.fonts.name, { size: 30 });
  state.undo();
  assertEqual(state.get().style, { fonts: { body: { size: 10.5, family: 'georgia' } } });
  state.undo();
  assert(!('style' in state.get()) && !state.canUndo(), 'three steps in all');
});

test('setFont: the same value again makes no step; a text edit in between is not merged into it', () => {
  let clock = 0;
  const state = fresh('classic', copy(sample), { now: () => clock });
  state.apply({ type: 'setFont', part: 'body', size: 10 });
  state.apply({ type: 'setFont', part: 'body', size: 10 });
  state.apply({ type: 'setText', path: 'header.title', value: 'X' });
  clock += 100;
  state.apply({ type: 'setFont', part: 'body', size: 11 });
  state.undo();
  assertEqual(state.get().header.title, 'X');
  assertEqual(state.get().style.fonts.body.size, 10);
  state.undo();
  state.undo();
  assert(!state.canUndo());
});

test('setFont: a merged step back to its start value leaves no step and nothing unsaved', () => {
  let clock = 0;
  const state = fresh('classic', copy(sample), { now: () => clock });
  const original = state.get();
  state.apply({ type: 'setFont', part: 'body', size: 10 });
  assert(state.dirty(), 'dirty while a size is tried');
  clock += 300;
  state.apply({ type: 'setFont', part: 'body', size: 11 });
  clock += 300;
  state.apply({ type: 'setFont', part: 'body', size: null });
  assert(state.get() === original, 'the document as it was');
  assert(!state.dirty(), 'not unsaved');
  assert(!state.canUndo(), 'no empty undo step');
  // the same with an earlier step kept: only the merged one goes
  state.apply({ type: 'setFont', part: 'name', size: 30 });
  clock += 2000;
  state.apply({ type: 'setFont', part: 'name', size: 31 });
  clock += 300;
  state.apply({ type: 'setFont', part: 'name', size: 30 });
  assertEqual(state.get().style.fonts.name, { size: 30 });
  state.undo();
  assert(!('style' in state.get()) && !state.canUndo(), 'one step left, for the 30');
});

test('resetFonts: one part, then all; nothing to reset makes no step', () => {
  const state = fresh('classic', copy(sample), { now: () => 0 });
  assertEqual(state.apply({ type: 'resetFonts' }).ok, true);
  assert(!state.canUndo(), 'no step for nothing');
  state.apply({ type: 'setFont', part: 'body', size: 10 });
  state.apply({ type: 'setFont', part: 'name', size: 30 });
  state.apply({ type: 'resetFonts', part: 'body' });
  assertEqual(state.get().style, { fonts: { name: { size: 30 } } });
  state.apply({ type: 'resetFonts' });
  assert(!('style' in state.get()));
  state.undo();
  assertEqual(state.get().style, { fonts: { name: { size: 30 } } });
  assertEqual(state.apply({ type: 'resetFonts', part: 'footer' }).ok, false);
});

test('a template switch keeps the overrides; a restored version brings its own', () => {
  const state = fresh();
  state.apply({ type: 'setFont', part: 'name', family: 'didot' });
  state.apply({ type: 'setTemplate', key: 'modern' });
  assertEqual(state.get().style, { fonts: { name: { family: 'didot' } } });
  state.apply({ type: 'replaceAll', content: copy(sample), template: 'classic' });
  assert(!('style' in state.get()));
});

// ---------- the page ----------

function setupPage(template = 'classic') {
  const state = fresh(template);
  const page = createPage({ state, scroller: stage });
  stage.replaceChildren(page.element);
  page.render();
  return { state, page };
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test('page: a font change re-renders nothing, sets the property at once and lays out the pages again', async () => {
  for (const template of ['classic', 'modern']) {
    const { state, page } = setupPage(template);
    const sheet = page.sheet();
    const nodes = Array.from(sheet.querySelectorAll('[data-id]'));
    // Where the page breaks fall: the blocks moved to the next page, and by how much.
    const breaks = () => json(Array.from(sheet.querySelectorAll('[data-pushed]'), (el) => [el.dataset.id || el.dataset.path || el.className, el.style.marginTop]));
    const before = breaks();
    assert(before !== '[]', `${template}: the sample breaks onto page 2`);
    state.apply({ type: 'setFont', part: 'body', size: 12, family: 'verdana' });
    assert(page.sheet() === sheet, 'the same sheet');
    assert(nodes.every((n) => n.isConnected), 'every block is the same node');
    assertEqual(sheet.style.getPropertyValue('--doc-size-body'), '12pt');
    assertEqual(breaks(), before, 'the layout waits (debounced)');
    await wait(450);
    const after = breaks();
    assert(after !== before, `${template}: the page breaks are measured again`);
    const redrawn = render.renderDocument(state.get(), template, { editable: true, showHidden: true });
    assertEqual(redrawn.style.getPropertyValue('--doc-size-body'), '12pt', 'a fresh render has the same overrides');
    state.undo();
    assertEqual(sheet.style.getPropertyValue('--doc-size-body'), '');
    await wait(450);
    assertEqual(breaks(), before, 'undo: the breaks are back');
    page.destroy();
  }
});

test('page: a template switch draws the new template with the overrides', () => {
  const { state, page } = setupPage('classic');
  state.apply({ type: 'setFont', part: 'name', family: 'didot', size: 30 });
  state.apply({ type: 'setTemplate', key: 'modern' });
  const sheet = page.sheet();
  assertEqual(sheet.dataset.template, 'modern');
  assertEqual(getComputedStyle(sheet.querySelector('.doc-name')).fontFamily, typo.font('didot').stack);
  page.destroy();
});

test('page: highlightPart outlines the part on the page, and only it', () => {
  const { page } = setupPage('classic');
  page.highlightPart('meta');
  const marked = Array.from(page.sheet().querySelectorAll('.ed-part-hl'));
  assert(marked.length > 3, 'several dates and places');
  assert(marked.every((el) => el.matches('.doc-entry-right')), 'only meta');
  assert(getComputedStyle(marked[0]).outlineStyle !== 'none', 'outlined');
  page.highlightPart(null);
  assertEqual(page.sheet().querySelectorAll('.ed-part-hl').length, 0);
  page.destroy();
});

// ---------- the Typography tab ----------

function setupPanel(template = 'classic') {
  const ctx = setupPage(template);
  const panel = createTypographyPanel({ state: ctx.state, page: ctx.page });
  side.replaceChildren(panel.element);
  return { ...ctx, panel };
}

function choose(select, value) {
  select.value = String(value);
  select.dispatchEvent(new Event('change', { bubbles: true }));
}

test('panel: nine parts, each with family, size, weight and Reset, plus Reset all', () => {
  const { panel, page } = setupPanel();
  const rows = panel.element.querySelectorAll('[data-part]');
  assertEqual(Array.from(rows, (r) => r.dataset.part), typo.PARTS.map((p) => p.key));
  for (const row of rows) {
    assert(row.querySelector('.ty-family'), 'family');
    const size = row.querySelector('select.ty-size');
    const weight = row.querySelector('select.ty-weight');
    assert(size && weight, 'size and weight');
    assert(size.getAttribute('aria-label') && weight.getAttribute('aria-label'), 'labelled');
    assertEqual(size.value, '', 'layout default first');
    assert(size.options[0].textContent.includes(String(typo.part(row.dataset.part).defaults.classic)), 'the default size is shown');
    assert(row.querySelector('.ty-reset'), 'reset');
  }
  assert(panel.element.querySelector('.ty-reset-all'), 'Reset all');
  assertEqual(panel.element.querySelector('[data-part="name"] .ty-label').textContent, 'Name');
  panel.destroy();
  page.destroy();
});

test('panel: choosing a size or weight applies it; Reset and Reset all take it away; undo puts it back', () => {
  const { panel, page, state } = setupPanel();
  const row = (key) => panel.element.querySelector(`[data-part="${key}"]`);
  choose(row('body').querySelector('select.ty-size'), 11);
  assertEqual(state.get().style.fonts.body, { size: 11 });
  choose(row('name').querySelector('select.ty-weight'), 400);
  assertEqual(state.get().style.fonts.name, { weight: 400 });
  assert(!row('meta').querySelector('.ty-reset').disabled === false, 'nothing to reset on meta');
  row('body').querySelector('.ty-reset').click();
  assertEqual(state.get().style, { fonts: { name: { weight: 400 } } });
  assertEqual(row('body').querySelector('select.ty-size').value, '');
  panel.element.querySelector('.ty-reset-all').click();
  assert(!('style' in state.get()));
  state.undo();
  assertEqual(row('name').querySelector('select.ty-weight').value, '400', 'the panel follows undo');
  panel.destroy();
  page.destroy();
});

test('panel: the family list shows each name in its own font and a choice keeps only weights it has', async () => {
  const { panel, page, state } = setupPanel();
  const row = panel.element.querySelector('[data-part="headline"]');
  choose(row.querySelector('select.ty-weight'), 500);
  const button = row.querySelector('.ty-family');
  button.click();
  const list = document.querySelector('.ty-font-list');
  assert(list, 'the list opens');
  const options = Array.from(list.querySelectorAll('[role="option"]'));
  assertEqual(options.length, typo.FONTS.length + 1, 'layout default + every family');
  const georgia = options.find((o) => o.dataset.value === 'georgia');
  assertEqual(georgia.style.fontFamily, typo.font('georgia').stack);
  assertEqual(georgia.textContent, 'Georgia');
  georgia.click();
  assertEqual(state.get().style.fonts.headline, { family: 'georgia' }, 'Medium is not in Georgia: the weight goes');
  assert(!document.querySelector('.ty-font-list'), 'the list closes');
  assertEqual(button.textContent, 'Georgia');
  assertEqual(button.style.fontFamily, typo.font('georgia').stack);
  const weights = Array.from(row.querySelectorAll('select.ty-weight option'), (o) => o.value);
  assertEqual(weights, ['', '400', '700']);
  panel.destroy();
  page.destroy();
});

test('panel: the family list always opens inside the window', () => {
  const { panel, page } = setupPanel();
  for (const key of ['name', 'tags']) { // the first row, and the last one (below the window here)
    const button = panel.element.querySelector(`[data-part="${key}"] .ty-family`);
    button.click();
    const list = document.querySelector('.ty-font-list');
    const r = list.getBoundingClientRect();
    assert(r.top >= 7.5 && r.bottom <= window.innerHeight - 7.5, `${key}: ${r.top}..${r.bottom} in 0..${window.innerHeight}`);
    assert(r.left >= 7.5 && r.right <= window.innerWidth - 7.5, `${key}: ${r.left}..${r.right}`);
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    assert(!document.querySelector('.ty-font-list'), 'closed');
  }
  panel.destroy();
  page.destroy();
});

test('panel: the family list works with the keyboard', async () => {
  const { panel, page, state } = setupPanel();
  const button = panel.element.querySelector('[data-part="body"] .ty-family');
  button.focus();
  button.click();
  const list = document.querySelector('.ty-font-list');
  const key = (k) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
  assertEqual(document.activeElement.dataset.value, '', 'focus on the current choice');
  key('ArrowDown');
  key('ArrowDown');
  assertEqual(document.activeElement.dataset.value, typo.FONTS[1].key);
  key('End');
  assertEqual(document.activeElement.dataset.value, typo.FONTS[typo.FONTS.length - 1].key);
  document.activeElement.click();
  assertEqual(state.get().style.fonts.body.family, 'courier_new');
  assert(!list.isConnected && document.activeElement === button, 'closed, focus back on the button');
  panel.destroy();
  page.destroy();
});

test('panel: hovering or focusing a row outlines its part on the page', () => {
  const { panel, page } = setupPanel();
  const row = panel.element.querySelector('[data-part="section_title"]');
  row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  assert(page.sheet().querySelectorAll('.doc-section-title.ed-part-hl').length >= 5, 'the section titles');
  row.dispatchEvent(new MouseEvent('mouseout', { bubbles: true, relatedTarget: document.body }));
  assertEqual(page.sheet().querySelectorAll('.ed-part-hl').length, 0);
  row.querySelector('select.ty-size').dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  assert(page.sheet().querySelectorAll('.ed-part-hl').length >= 5, 'focus too');
  panel.destroy();
  page.destroy();
});

test('panel: Modern shows its own defaults', () => {
  const { panel, page } = setupPanel('modern');
  const first = panel.element.querySelector('[data-part="section_title"] select.ty-size').options[0].textContent;
  assert(first.includes('8.4'), first);
  panel.destroy();
  page.destroy();
});

test('tabs: Structure and Typography, with arrow keys; show() picks one', () => {
  const a = document.createElement('div');
  const b = document.createElement('div');
  const box = document.createElement('div');
  side.replaceChildren(box);
  const picked = [];
  const tabs = createPanelTabs({ box, panels: [{ key: 'structure', label: 'Structure', element: a }, { key: 'typography', label: 'Typography', element: b }], selected: 'structure', onSelect: (k) => picked.push(k) });
  const buttons = box.querySelectorAll('[role="tab"]');
  assertEqual(Array.from(buttons, (x) => x.textContent), ['Structure', 'Typography']);
  assert(!a.hidden && b.hidden, 'structure first');
  assertEqual(a.getAttribute('role'), 'tabpanel');
  buttons[0].focus();
  buttons[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  assert(a.hidden && !b.hidden && document.activeElement === buttons[1], 'arrow moves and selects');
  assertEqual(buttons[1].getAttribute('aria-selected'), 'true');
  tabs.show('structure');
  assert(!a.hidden && b.hidden);
  assertEqual(picked, ['typography', 'structure']);
});

run();
