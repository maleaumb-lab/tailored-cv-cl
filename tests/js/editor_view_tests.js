// The Résumé Editor view against the browser mock: the paths where unsaved work could be lost.
import { test, assert, assertEqual, run } from './harness.js';
import { call } from '/js/bridge.js';
import * as i18n from '/js/i18n.js';
import { confirmLeaveEditor, leaveResumeEditor, renderResumeEditor } from '/js/editor/resume_editor.js';

await i18n.load('en');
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

let profileCount = 0;
// A fresh profile (the mock seeds it with invented résumés) and the editor open on the most
// recent one.
async function openEditor(extra = {}) {
  leaveResumeEditor();
  const profile = await call('profile_create', `Tester ${++profileCount}`);
  await call('profile_open', profile.id);
  const ctx = { state: { active: profile }, params: {}, ...extra };
  view.replaceChildren(renderResumeEditor(ctx));
  await until(() => view.querySelector('.ed-page .doc-sheet'), 'the page');
  return ctx;
}

// The document the editor opened: the most recent one.
async function openDoc() {
  return (await call('documents_list', 'resume'))[0];
}

function rerender(ctx) {
  leaveResumeEditor();
  view.replaceChildren(renderResumeEditor(ctx));
}

const field = (path) => view.querySelector(`[data-path="${path}"]`);
const status = () => view.querySelector('.ed-status').textContent;
function typeInto(path, text) {
  const el = field(path);
  el.focus();
  el.textContent = text;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
}
const button = (scope, label) => Array.from(scope.querySelectorAll('button')).find((b) => b.textContent.trim() === label);
const dialogButton = (label) => until(() => {
  const dialog = document.querySelector('.dialog-backdrop .ed-dialog');
  return dialog && button(dialog, label);
}, `the dialog's ${label}`);
const actions = () => Array.from(view.querySelectorAll('.ed-actions .btn'));

test('a document deleted elsewhere while it has unsaved changes is kept, with Save as a new résumé', async () => {
  const ctx = await openEditor();
  typeInto('header.title', 'Kept after deletion');
  assertEqual(status(), i18n.t('editor.status.unsaved'));
  const doc = await openDoc();
  const others = (await call('documents_list', 'resume')).length - 1;
  await call('document_delete', doc.id);
  rerender(ctx); // back to the editor from another view
  const notice = await until(() => Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text'))), 'the missing-document notice');
  assertEqual(field('header.title').textContent, 'Kept after deletion', 'the unsaved page is still there');
  button(notice, i18n.t('editor.missing.save_new')).click();
  await until(() => status().startsWith('Saved at'), 'saved');
  const list = await call('documents_list', 'resume');
  assertEqual(list.length, others + 1, 'one new résumé');
  assert(list[0].id !== doc.id && list[0].title === doc.title, 'a new document with the same title');
  const stored = await call('document_get', list[0].id);
  assertEqual(stored.content.header.title, 'Kept after deletion');
  assertEqual(stored.title, doc.title);
  assertEqual(view.querySelectorAll('.ed-notice').length, 0, 'the notice is gone');
});

test('the same, with Discard: the changes go and the most recent résumé left opens', async () => {
  const ctx = await openEditor();
  typeInto('header.title', 'To be discarded');
  const doc = await openDoc();
  await call('document_delete', doc.id);
  const next = await openDoc();
  rerender(ctx);
  const notice = await until(() => Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text'))), 'the notice');
  button(notice, i18n.t('editor.missing.discard')).click();
  await until(() => view.querySelector('.ed-doc-title') && view.querySelector('.ed-doc-title').textContent === next.title, 'the next résumé open');
  assertEqual(status().startsWith(i18n.t('editor.status.unsaved')), false, 'nothing unsaved');
  assertEqual(view.querySelectorAll('.ed-notice').length, 0);
  // Without unsaved changes, a deleted document simply gives way to the next one.
  const gone = await openDoc();
  await call('document_delete', gone.id);
  rerender(ctx);
  await until(() => view.querySelector('.ed-doc-title') && view.querySelector('.ed-doc-title').textContent !== gone.title, 'another résumé');
  assertEqual(view.querySelectorAll('.ed-notice').length, 0, 'no question when nothing was unsaved');
});

test('restore a version, Discard the unsaved edits, then Undo: the saved page, clean', async () => {
  await openEditor();
  const original = field('header.title').textContent;
  actions()[1].click(); // Save: version 1 is the original
  await until(() => status().startsWith('Saved at'), 'saved');
  typeInto('header.title', 'Unsaved edit');
  actions()[0].click(); // History
  const restore = await until(() => { const b = button(view, i18n.t('editor.history.restore')); return b && !b.disabled && b; }, 'Restore enabled');
  restore.click();
  (await dialogButton(i18n.t('editor.unsaved.discard'))).click();
  await until(() => field('header.title') && !view.querySelector('.ed-history'), 'back to editing');
  assertEqual(field('header.title').textContent, original, 'the restored version');
  button(view, i18n.t('editor.undo')).click();
  await sleep(50);
  assertEqual(field('header.title').textContent, original, 'Undo goes back to the saved document, not the discarded edit');
  assertEqual(status().startsWith(i18n.t('editor.status.unsaved')), false, 'and it is clean');
  assert(button(view, i18n.t('editor.undo')).disabled, 'nothing more to undo');
  assertEqual(view.querySelectorAll('.ed-notice').length, 0, 'the "restored" notice went with the Undo');
});

test('"Save" while a save is still running saves the newest changes too', async () => {
  await openEditor();
  typeInto('header.title', 'First');
  actions()[1].click(); // a save starts (snapshot "First")
  typeInto('header.title', 'First and second');
  const leaving = confirmLeaveEditor();
  (await dialogButton(i18n.t('editor.unsaved.save'))).click();
  assertEqual(await leaving, true);
  const stored = await call('document_get', (await openDoc()).id);
  assertEqual(stored.content.header.title, 'First and second');
});

test('quitting asks once, however many times the window is asked to close', async () => {
  await openEditor();
  typeInto('header.title', 'Unsaved');
  assertEqual(window.__tailoredConfirmQuit(), true, 'the page takes the question at once');
  assertEqual(window.__tailoredConfirmQuit(), true);
  await until(() => document.querySelector('.ed-dialog'), 'the question');
  await sleep(100);
  assertEqual(document.querySelectorAll('.dialog-backdrop').length, 1, 'one question');
  (await dialogButton(i18n.t('editor.unsaved.cancel'))).click();
  await until(() => !document.querySelector('.ed-dialog'), 'closed');
  await sleep(50); // a later close
  assertEqual(window.__tailoredConfirmQuit(), true);
  (await dialogButton(i18n.t('editor.unsaved.cancel'))).click(); // asked again after a Cancel
});

test('opening another résumé from the list updates the router parameters', async () => {
  const seen = [];
  const ctx = await openEditor({ setParams: (params) => seen.push(params) });
  const doc = await openDoc();
  const copy = await call('document_duplicate', doc.id, 'Second résumé');
  rerender(ctx);
  await until(() => view.querySelector('.ed-docs-btn'), 'the editor');
  view.querySelector('.ed-docs-btn').click();
  const row = await until(() => Array.from(document.querySelectorAll('.ed-doc-open')).find((b) => b.textContent.includes('Second résumé')), 'the second résumé in the list');
  row.click();
  await until(() => view.querySelector('.ed-doc-title') && view.querySelector('.ed-doc-title').textContent === 'Second résumé', 'the second résumé open');
  assertEqual(seen[seen.length - 1], { documentId: copy.id });
  ctx.params = seen[seen.length - 1]; // what router.refresh() would hand back
  rerender(ctx);
  await until(() => view.querySelector('.ed-doc-title'), 'open again');
  assertEqual(view.querySelector('.ed-doc-title').textContent, 'Second résumé', 'a refresh keeps the document');
});

// ---------- fix pass A6 ----------

// Wraps one mock method for the time of a test; returns the function that puts it back.
function wrapMock(name, wrapper) {
  const mock = window.tailoredMock;
  const original = mock[name];
  mock[name] = (...args) => wrapper(original, ...args);
  return () => { mock[name] = original; };
}

test('Discard while a save is running waits for it: the editor and the stored résumé agree', async () => {
  await openEditor();
  const doc = await openDoc();
  const restore = wrapMock('document_save', async (original, ...args) => { await sleep(400); return original(...args); });
  try {
    typeInto('header.title', 'Being saved');
    actions()[1].click(); // Save: still running for 400 ms
    typeInto('header.title', 'Being saved, then discarded');
    const leaving = confirmLeaveEditor();
    (await dialogButton(i18n.t('editor.unsaved.discard'))).click();
    assertEqual(await leaving, true);
    const stored = await call('document_get', doc.id);
    assertEqual(stored.content.header.title, 'Being saved', 'the save had ended when Discard went back to it');
  } finally {
    restore();
  }
});

test('Save as a new résumé that fails half-way leaves no empty résumé behind', async () => {
  const ctx = await openEditor();
  typeInto('header.title', 'Kept after deletion');
  const doc = await openDoc();
  await call('document_delete', doc.id);
  const before = (await call('documents_list', 'resume')).map((d) => d.id);
  rerender(ctx);
  const notice = await until(() => Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text'))), 'the missing-document notice');
  let restore = wrapMock('document_save', async () => ({ ok: false, error: { code: 'internal', message: 'disk full' } }));
  try {
    button(notice, i18n.t('editor.missing.save_new')).click();
    await until(() => view.querySelectorAll('.ed-notice.is-error').length >= 2, 'the save error next to the missing notice');
    assertEqual((await call('documents_list', 'resume')).map((d) => d.id), before, 'the new, empty résumé was taken back');
    assert(Array.from(view.querySelectorAll('.ed-notice')).some((n) => n.textContent.includes(i18n.t('editor.missing.text'))), 'still offered as a new résumé');
    assertEqual(field('header.title').textContent, 'Kept after deletion', 'the work is still on the page');
  } finally {
    restore();
  }
  const again = Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text')));
  button(again, i18n.t('editor.missing.save_new')).click();
  await until(() => status().startsWith('Saved at'), 'saved the second time');
  const list = await call('documents_list', 'resume');
  assertEqual(list.length, before.length + 1, 'exactly one new résumé');
  assertEqual((await call('document_get', list[0].id)).content.header.title, 'Kept after deletion');
});

test('Save as a new résumé that fails, and whose new résumé cannot be taken back, says so', async () => {
  const ctx = await openEditor();
  typeInto('header.title', 'Kept once more');
  const doc = await openDoc();
  await call('document_delete', doc.id);
  const before = (await call('documents_list', 'resume')).map((d) => d.id);
  rerender(ctx);
  const notice = await until(() => Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text'))), 'the missing-document notice');
  const failing = async () => ({ ok: false, error: { code: 'internal', message: 'disk full' } });
  const restoreSave = wrapMock('document_save', failing);
  const restoreDelete = wrapMock('document_delete', failing);
  try {
    button(notice, i18n.t('editor.missing.save_new')).click();
    const left = await until(() => Array.from(view.querySelectorAll('.ed-notice.is-error')).find((n) => n.textContent.includes('may remain in your list')), 'the notice about the empty résumé left behind');
    assert(left.textContent.includes(`“${doc.title}”`), left.textContent);
    assertEqual(field('header.title').textContent, 'Kept once more', 'the work is still on the page');
  } finally {
    restoreSave();
    restoreDelete();
  }
  // tidy up: the leftover goes, and the résumé is saved as new
  for (const d of await call('documents_list', 'resume')) if (!before.includes(d.id)) await call('document_delete', d.id);
  const again = Array.from(view.querySelectorAll('.ed-notice')).find((n) => n.textContent.includes(i18n.t('editor.missing.text')));
  button(again, i18n.t('editor.missing.save_new')).click();
  await until(() => status().startsWith('Saved at'), 'saved the second time');
});

// A ResizeObserver driven by hand (the headless page renders too few frames for a real one to
// report in time): it records what it watches and whether it was let go of.
test('the tool row fits again when its own width changes, the window staying as it is', async () => {
  const Real = window.ResizeObserver;
  const observers = [];
  window.ResizeObserver = class {
    constructor(callback) { this.callback = callback; this.targets = []; this.disconnected = false; observers.push(this); }
    observe(target) { this.targets.push(target); }
    unobserve() {}
    disconnect() { this.disconnected = true; }
  };
  let watcher = null;
  const width = view.style.width;
  try {
    await openEditor();
    const tools = view.querySelector('.ed-tools');
    await until(() => view.querySelector('.ed-sent:not([hidden])'), 'every tool shown');
    await sleep(100);
    watcher = observers.find((o) => o.targets.includes(tools));
    assert(watcher, 'the tool row is watched');
    const wide = tools.className;
    assert(!wide.includes('is-icons'), `the labels show at first (${wide}, row ${tools.clientWidth} px)`);
    const report = () => watcher.callback([{ target: tools }], watcher);
    view.style.width = '620px';
    report();
    assert(tools.classList.contains('is-icons'), 'labels hidden in a narrow row');
    report(); // the same width again: nothing changes, nothing loops
    assert(tools.classList.contains('is-icons'), 'still icons');
    view.style.width = width;
    report();
    assertEqual(tools.className, wide, 'labels back at the first width');
  } finally {
    view.style.width = width;
    window.ResizeObserver = Real;
  }
  leaveResumeEditor();
  assert(watcher.disconnected, 'let go of when the editor closes');
});

test('Command+Z and Shift+Command+Z work while a size menu has the focus', async () => {
  await openEditor();
  view.querySelector('.ed-fonts').click(); // the Typography tab
  const size = await until(() => { const s = view.querySelector('[data-part="body"] select.ty-size'); return s && !s.closest('[hidden]') && s; }, 'the size menu');
  size.focus();
  size.value = '11';
  size.dispatchEvent(new Event('change', { bubbles: true }));
  const sheet = () => view.querySelector('.ed-page .doc-sheet');
  assertEqual(sheet().style.getPropertyValue('--doc-size-body'), '11pt');
  const press = (shiftKey) => size.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, shiftKey, bubbles: true, cancelable: true }));
  press(false);
  assertEqual(size.value, '', 'undone');
  assertEqual(sheet().style.getPropertyValue('--doc-size-body'), '');
  press(true);
  assertEqual(size.value, '11', 'redone');
  assertEqual(sheet().style.getPropertyValue('--doc-size-body'), '11pt');
});

// Last: the failing dialog leaves the dialog counter as it was when it threw.
test('when the quit question cannot be shown, the changes are saved and the app quits', async () => {
  await openEditor();
  const doc = await openDoc();
  typeInto('header.title', 'Unsaved at quit');
  const quits = window.tailoredMockCalls.app_quit || 0;
  const append = document.body.append;
  document.body.append = () => { throw new Error('no dialog'); };
  const errors = console.error;
  console.error = () => {};
  try {
    assertEqual(window.__tailoredConfirmQuit(), true);
    await until(() => (window.tailoredMockCalls.app_quit || 0) > quits, 'the quit');
  } finally {
    document.body.append = append;
    console.error = errors;
  }
  assertEqual((await call('document_get', doc.id)).content.header.title, 'Unsaved at quit', 'saved before quitting');
});

run();
