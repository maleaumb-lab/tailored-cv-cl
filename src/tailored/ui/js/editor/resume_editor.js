// The Résumé Editor view: one editing mode. The page is edited in place and the structure
// panel sits beside it (it can be folded away to give the page the whole width).
//
// Top bar: the document (title, language, the list of the profile's résumés with New,
// Rename, Duplicate, Delete), the save state, History, Save, Download PDF.
// Tool row: Undo, Redo | Template | Zoom | Structure panel.
//
// The open document lives in this module for the whole session: switching to another view
// and back keeps it, unsaved changes included, without a question. The question (Save,
// Discard, Cancel) comes only when the changes would be lost: opening another document,
// opening another profile (confirmLeaveEditor, from main.js), restoring a version, quitting
// (app.py asks the page through window.__tailoredConfirmQuit).
//
// renderResumeEditor({state, params}) -> the view; params.documentId opens that document.
// leaveResumeEditor(): another view is shown. confirmLeaveEditor() -> Promise<bool>.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, language, relativeTime, t } from '../i18n.js';
import * as templates from '../doc/templates.js';
import { createProgress } from '../progress.js';
import * as dialogs from './dialogs.js';
import { renderHistory } from './history_view.js';
import { createPage } from './page.js';
import { createPanel } from './sections_panel.js';
import { createEditorState } from './state.js';
import { addTailoringNotice } from '../tailor/facts_notice.js'; // Tailor a résumé to a job ad
import { applicationTool } from '../analytics/mark_sent.js'; // Analytics: Mark as sent
import { createPanelTabs, createTypographyPanel, typographyButton } from './typography_panel.js'; // Typography

const TOAST_MS = 3800;
const SAVED_FLASH_MS = 2600;

// The open document and what belongs to it, kept across views for the session.
let session = null; // {profileId, doc, list, state, savedAt, saving, error, photoUrl, notices, mode}
// Layout choices, for the session.
const ui = { panelHidden: false, toggled: new Set(), zoom: 'fit' };
let mounted = null; // the view on screen: {root, ctx, cleanup: [], refreshChrome, photoChanged}
let unsavedSent = false;
let noticeSeq = 0;
// Tells the router which document is open, so a refresh (a language change) reopens it.
let setRouteParams = () => {};

export function hasUnsavedChanges() {
  return Boolean(session && session.state.dirty());
}

// Python is told when unsaved changes come and go, so quitting can ask first.
function syncUnsaved() {
  const dirty = hasUnsavedChanges();
  if (dirty === unsavedSent) return;
  unsavedSent = dirty;
  call('editor_set_unsaved', dirty).catch(() => {});
}

function dropSession() {
  session = null;
  syncUnsaved();
}

// ---------------------------------------------------------------------------
// Saving

async function save() {
  const s = session;
  if (!s) return false;
  if (s.saving) return s.saving;
  const snapshot = s.state.snapshot();
  s.saving = (async () => {
    try {
      if (s.missing) {
        // Deleted elsewhere while it had unsaved changes: saved as a new résumé.
        const created = await call('document_create', 'resume', s.doc.title, snapshot.content.language === 'fr' ? 'fr' : 'en');
        s.list = [created].concat((s.list || []).filter((d) => d.id !== s.doc.id));
        s.doc = { ...s.doc, ...created };
        s.missing = false;
        s.notices = s.notices.filter((n) => n.kind !== 'missing');
        setRouteParams({ documentId: created.id });
      }
      const doc = await call('document_save', s.doc.id, snapshot.content, snapshot.template, null);
      s.state.markSaved(snapshot);
      s.doc = { ...s.doc, ...doc };
      s.list = (s.list || []).map((d) => (d.id === doc.id ? { ...d, ...doc } : d));
      s.savedAt = new Date();
      s.error = null;
      s.notices = s.notices.filter((n) => n.kind !== 'save-error' && n.kind !== 'repaired');
      return true;
    } catch (exc) {
      s.error = exc;
      s.notices = s.notices.filter((n) => n.kind !== 'save-error');
      s.notices.push({ id: ++noticeSeq, kind: 'save-error', tone: 'error', text: t('editor.save.failed', { reason: errorText(exc) }), detail: exc.code === 'invalid_content' ? exc.message : '' });
      return false;
    } finally {
      s.saving = null;
      syncUnsaved();
      if (mounted && session === s) mounted.refreshChrome(true, true);
    }
  })();
  if (mounted && session === s) mounted.refreshChrome();
  return s.saving;
}

// Save until nothing is left unsaved: a save that was already running when "Save" was
// chosen covered an older snapshot, so the newest changes get their own save.
async function saveAll() {
  let ok = await save();
  if (ok && hasUnsavedChanges()) ok = await save();
  return ok && !hasUnsavedChanges();
}

// true when it is fine to go on (nothing unsaved, saved now, or discarded).
async function guard(reasonKey) {
  if (!hasUnsavedChanges()) return true;
  const choice = await dialogs.askUnsaved(session.doc.title, reasonKey);
  if (choice === 'save') return saveAll();
  if (choice === 'discard') {
    // Back to the saved document, with no undo step that could bring the changes back.
    session.state.discardChanges();
    syncUnsaved();
    return true;
  }
  return false;
}

// Opening another profile (main.js asks before the profile window opens).
export async function confirmLeaveEditor() {
  if (!hasUnsavedChanges()) return true;
  const fine = await guard('editor.unsaved.profile');
  if (fine) dropSession();
  return fine;
}

// Closing the window or Command+Q with unsaved changes: app.py calls this and expects true
// at once (the page is alive and asks); the answer comes later through Api.app_quit. A
// question already on screen is not asked twice.
let quitAsking = false;

async function confirmQuit() {
  if (hasUnsavedChanges()) {
    const choice = await dialogs.askUnsaved(session.doc.title, 'editor.unsaved.quit');
    if (choice === 'cancel') return;
    if (choice === 'save' && !(await saveAll())) return;
  }
  call('app_quit').catch(() => {});
}

window.__tailoredConfirmQuit = () => {
  if (!quitAsking) {
    quitAsking = true;
    confirmQuit().catch(() => {}).then(() => {
      quitAsking = false;
    });
  }
  return true;
};

// ---------------------------------------------------------------------------
// The view

export function leaveResumeEditor() {
  if (!mounted) return;
  for (const fn of mounted.cleanup) fn();
  mounted = null;
}

export function renderResumeEditor(ctx) {
  leaveResumeEditor();
  setRouteParams = typeof ctx.setParams === 'function' ? ctx.setParams : () => {};
  const root = h('section', { class: 'view view-editor' },
    h('h1', { class: 'visually-hidden', tabindex: '-1', text: t('nav.resume_editor') }),
    h('div', { class: 'ed-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  start(ctx, root);
  return root;
}

async function start(ctx, root) {
  const profile = ctx.state.active;
  if (!profile) {
    message(root, t('error.no_profile'));
    return;
  }
  if (session && session.profileId !== profile.id) dropSession();
  let list;
  try {
    list = await call('documents_list', 'resume');
  } catch (exc) {
    if (root.isConnected) message(root, errorText(exc), () => start(ctx, root));
    return;
  }
  if (!root.isConnected) return;
  const wanted = ctx.params && ctx.params.documentId;
  if (session) {
    session.list = list;
    const stillThere = list.some((d) => d.id === session.doc.id);
    if (wanted && wanted !== session.doc.id && list.some((d) => d.id === wanted)) {
      if (await guard('editor.unsaved.switch')) {
        openDocument(ctx, root, wanted, list);
        return;
      }
    }
    if (stillThere) {
      mount(ctx, root);
      return;
    }
    if (session.state.dirty()) {
      // Deleted elsewhere (Your Data, another window) while it holds unsaved changes: the
      // work stays here until the user saves it as a new résumé or discards it.
      markMissing(session);
      mount(ctx, root);
      return;
    }
    dropSession();
  }
  if (!list.length) {
    emptyState(ctx, root);
    return;
  }
  const id = wanted && list.some((d) => d.id === wanted) ? wanted : list[0].id;
  openDocument(ctx, root, id, list);
}

function markMissing(s) {
  s.missing = true;
  if (s.notices.some((n) => n.kind === 'missing')) return;
  s.notices.push({
    id: ++noticeSeq, kind: 'missing', tone: 'error', text: t('editor.missing.text'),
    actions: [
      { label: t('editor.missing.save_new'), icon: 'save', run: () => save() },
      {
        label: t('editor.missing.discard'),
        run: () => {
          const m = mounted;
          dropSession();
          setRouteParams({});
          if (m) start(m.ctx, m.root);
        },
      },
    ],
  });
}

function message(root, text, retry) {
  leaveResumeEditor();
  root.replaceChildren(
    h('h1', { class: 'visually-hidden', tabindex: '-1', text: t('nav.resume_editor') }),
    h('div', { class: 'ed-center' }, h('div', { class: 'card ed-message', role: 'alert' },
      h('span', { class: 'placeholder-icon' }, icon('alert')),
      h('p', { text }),
      retry ? h('button', { type: 'button', class: 'btn', on: { click: retry } }, icon('retry'), h('span', { text: t('editor.retry') })) : null)));
}

async function openDocument(ctx, root, id, list) {
  leaveResumeEditor();
  root.replaceChildren(h('h1', { class: 'visually-hidden', tabindex: '-1', text: t('nav.resume_editor') }),
    h('div', { class: 'ed-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  let doc;
  try {
    doc = await call('document_get', id);
  } catch (exc) {
    if (root.isConnected) message(root, errorText(exc), () => start(ctx, root));
    return;
  }
  const notes = Array.isArray(doc.repair_notes) ? doc.repair_notes : [];
  const { content, repair_notes: ignored, ...summary } = doc;
  session = {
    profileId: ctx.state.active.id,
    doc: summary,
    list: list || [],
    state: createEditorState(content, doc.template, { dirty: notes.length > 0 }),
    savedAt: null,
    saving: null,
    error: null,
    photoUrl: null,
    mode: 'edit',
    notices: notes.length
      ? [{ id: ++noticeSeq, kind: 'repaired', tone: 'info', text: t('editor.repaired'), detail: notes.slice(0, 4).join(' · ') }]
      : [],
  };
  syncUnsaved();
  setRouteParams({ documentId: summary.id });
  if (content.header && content.header.photo) loadPhoto(session);
  if (root.isConnected) mount(ctx, root);
  // Tailor a résumé to a job ad: a tailored résumé opens with its facts to check
  const opened = session;
  addTailoringNotice(opened, () => {
    if (mounted && session === opened) mounted.refreshChrome(false, true);
  });
}

async function loadPhoto(s) {
  try {
    const data = await call('document_photo', s.doc.id);
    s.photoUrl = data.data_url;
  } catch (ignored) {
    s.photoUrl = null; // no photo on the page; the panel says the document names one
  }
  if (mounted && session === s) mounted.photoChanged();
}

// ---------------------------------------------------------------------------
// New résumé, and the empty state

function newResumeForm(ctx, onCreated) {
  const name = ctx.state.active ? ctx.state.active.name : '';
  const lang = language() === 'fr' ? 'fr' : 'en';
  const titleInput = h('input', { class: 'field', type: 'text', id: 'ed-new-title', maxlength: '120', value: t(`editor.new.default_title_${lang}`, { name }).trim() });
  const error = h('p', { class: 'field-error', role: 'alert' });
  const langGroup = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('editor.new.language') },
    ...['en', 'fr'].flatMap((code) => [
      h('input', { type: 'radio', name: 'ed-new-lang', id: `ed-new-lang-${code}`, value: code, props: { checked: code === lang } }),
      h('label', { for: `ed-new-lang-${code}`, text: t(`editor.lang.${code}`) }),
    ]));
  const button = h('button', { type: 'submit', class: 'btn btn-primary' }, icon('plus'), h('span', { text: t('editor.new.button') }));
  // The suggested title follows the language until it is edited.
  langGroup.addEventListener('change', (event) => {
    const before = t(`editor.new.default_title_${event.target.value === 'fr' ? 'en' : 'fr'}`, { name }).trim();
    if (titleInput.value.trim() === before) titleInput.value = t(`editor.new.default_title_${event.target.value}`, { name }).trim();
  });
  const form = h('form', { class: 'ed-new-form' },
    h('label', { class: 'edit-label', for: 'ed-new-title', text: t('editor.new.title_label') }),
    titleInput,
    h('span', { class: 'edit-label', text: t('editor.new.language') }),
    langGroup,
    error,
    h('div', { class: 'ed-new-actions' }, button));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const title = titleInput.value.trim();
    if (!title) {
      error.textContent = t('error.title_empty');
      titleInput.setAttribute('aria-invalid', 'true');
      titleInput.focus();
      return;
    }
    const chosen = form.querySelector('input[name="ed-new-lang"]:checked');
    button.disabled = true;
    try {
      const id = await createResume(ctx, title, chosen ? chosen.value : lang);
      onCreated(id);
    } catch (exc) {
      error.textContent = errorText(exc);
      button.disabled = false;
    }
  });
  return { form, focus: () => titleInput.focus() };
}

// A blank résumé with the profile's name on it and one empty entry in each section (so the
// page shows where to type), saved once so it opens clean.
async function createResume(ctx, title, lang) {
  const doc = await call('document_create', 'resume', title, lang);
  const name = ctx.state.active ? ctx.state.active.name.slice(0, 200) : '';
  try {
    const full = await call('document_get', doc.id);
    const draft = createEditorState(full.content, full.template);
    if (name && !full.content.header.name) draft.apply({ type: 'setText', path: 'header.name', value: name });
    for (const section of full.content.sections) {
      if (!section.entries.length) draft.apply({ type: 'addEntry', sectionId: section.id });
    }
    if (draft.dirty()) await call('document_save', doc.id, draft.get(), draft.template(), null);
  } catch (ignored) {
    // the résumé exists; the rest can be typed on the page
  }
  return doc.id;
}

function emptyState(ctx, root) {
  leaveResumeEditor();
  const form = newResumeForm(ctx, async (id) => {
    const list = await call('documents_list', 'resume').catch(() => []);
    openDocument(ctx, root, id, list);
  });
  root.replaceChildren(
    h('h1', { class: 'visually-hidden', tabindex: '-1', text: t('nav.resume_editor') }),
    h('div', { class: 'ed-center' },
      h('div', { class: 'card ed-empty' },
        h('span', { class: 'placeholder-icon' }, icon('resume')),
        h('h2', { class: 'ed-empty-title', text: t('editor.empty.title') }),
        h('p', { class: 'ed-empty-text', text: t('editor.empty.text') }),
        form.form)));
  form.focus();
}

function openNewDialog(ctx, root) {
  const form = newResumeForm(ctx, async (id) => {
    close();
    const list = await call('documents_list', 'resume').catch(() => []);
    openDocument(ctx, root, id, list);
  });
  let close = () => {};
  const done = dialogs.openDialog({
    title: t('editor.new.dialog_title'),
    body: [form.form],
    actions: [{ label: t('editor.cancel'), value: 'cancel', kind: 'quiet' }],
    focus: form.form.querySelector('input'),
  });
  const card = form.form.closest('.dialog');
  close = () => card.closeWith('done');
  form.form.querySelector('.ed-new-actions').classList.add('is-in-dialog');
  return done;
}

// ---------------------------------------------------------------------------
// The editor on screen

function segmented(name, label, value, options, onChange) {
  const group = h('div', { class: 'segmented ed-seg', role: 'radiogroup', 'aria-label': label });
  for (const [optionValue, text] of options) {
    const id = `${name}-${optionValue}`;
    group.append(
      h('input', { type: 'radio', name, id, value: optionValue, props: { checked: optionValue === value }, on: { change: () => onChange(optionValue) } }),
      h('label', { for: id, text }));
  }
  return group;
}

function setChecked(group, value) {
  for (const input of group.querySelectorAll('input')) input.checked = input.value === value;
}

function toolButton(iconName, label, onClick, extra = {}) {
  return h('button', { type: 'button', class: 'btn btn-quiet ed-tool', title: label, on: { click: onClick }, ...extra }, icon(iconName), h('span', { class: 'ed-tool-label', text: label }));
}

function timeText(date) {
  try {
    return new Intl.DateTimeFormat(language(), { hour: '2-digit', minute: '2-digit' }).format(date);
  } catch (ignored) {
    return date.toTimeString().slice(0, 5);
  }
}

function mount(ctx, root) {
  leaveResumeEditor();
  const s = session;
  const state = s.state;
  const cleanup = [];

  // ---- top bar ----
  const title = h('h1', { class: 'ed-doc-title', tabindex: '-1', text: s.doc.title, title: s.doc.title });
  const lang = h('span', { class: 'ed-lang', title: t(`editor.lang.${s.doc.language}`), text: s.doc.language.toUpperCase() });
  const docsButton = h('button', { type: 'button', class: 'icon-btn ed-docs-btn', 'aria-haspopup': 'dialog', 'aria-label': t('editor.docs.choose'), title: t('editor.docs.choose') }, icon('chevrons'));
  const statusText = h('span', { class: 'ed-status-text' });
  const status = h('span', { class: 'ed-status', role: 'status' }, h('span', { class: 'ed-status-dot', 'aria-hidden': 'true' }), statusText);
  const historyButton = h('button', { type: 'button', class: 'btn', 'aria-pressed': 'false' }, icon('history'), h('span', { text: t('editor.history.button') }));
  const saveButton = h('button', { type: 'button', class: 'btn', title: t('editor.save.hint') }, icon('save'), h('span', { text: t('editor.save.button') }));
  const pdfButton = h('button', { type: 'button', class: 'btn' }, icon('download'), h('span', { text: t('editor.pdf.button') }));
  const bar = h('header', { class: 'ed-bar' },
    h('div', { class: 'ed-doc' }, title, lang, docsButton),
    h('div', { class: 'ed-actions' }, status, historyButton, saveButton, pdfButton));

  // Tailor a résumé to a job ad: this résumé (saved first) is the one to start from. In the tool
  // row, which has room for it (the top bar would squeeze the title).
  const tailorButton = h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-tailor', title: t('tailor.editor_hint') }, icon('spark'), h('span', { class: 'ed-tool-label', text: t('tailor.editor_button') }));
  tailorButton.addEventListener('click', async () => {
    const wasDirty = hasUnsavedChanges();
    if (!(await guard('tailor.editor_unsaved'))) return;
    const documentId = s.doc.id;
    if (wasDirty) dropSession(); // saved or discarded: the editor reads it again next time
    if (ctx.go) ctx.go('tailor', { baseDocumentId: documentId });
  });

  // ---- tool row ----
  const undoButton = toolButton('undo', t('editor.undo'), () => state.undo(), { 'aria-keyshortcuts': 'Meta+Z' });
  const redoButton = toolButton('redo', t('editor.redo'), () => state.redo(), { 'aria-keyshortcuts': 'Shift+Meta+Z' });
  const templatePicker = segmented('ed-template', t('editor.template'), state.template(),
    templates.list().map((tpl) => [tpl.key, t(tpl.nameKey)]), (key) => apply({ type: 'setTemplate', key }));
  const zoomPicker = segmented('ed-zoom', t('editor.zoom'), ui.zoom, [['fit', t('editor.zoom.fit')], ['100', t('editor.zoom.full')]], (value) => {
    ui.zoom = value;
    page.setZoom(value);
  });
  const panelToggle = h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-panel-toggle', 'aria-controls': 'ed-panel', title: t('editor.panel.toggle') },
    icon('panel'), h('span', { class: 'ed-tool-label', text: t('editor.panel.title') }));
  const tools = h('div', { class: 'ed-tools', role: 'toolbar', 'aria-label': t('editor.tools') },
    h('div', { class: 'ed-group' }, undoButton, redoButton),
    h('div', { class: 'ed-group' }, h('span', { class: 'ed-group-label', 'aria-hidden': 'true', text: t('editor.template') }), templatePicker),
    h('div', { class: 'ed-group' }, h('span', { class: 'ed-group-label', 'aria-hidden': 'true', text: t('editor.zoom') }), zoomPicker),
    h('div', { class: 'ed-group ed-group-end' }, applicationTool(s.doc, { ...ctx, notify: (text) => showText(text) }), tailorButton, panelToggle)); // Analytics: Mark as sent

  // ---- body ----
  const notices = h('div', { class: 'ed-notices', 'aria-live': 'polite' });
  const toast = h('div', { class: 'ed-toast', role: 'status', hidden: true });
  const stage = h('div', { class: 'ed-stage' });
  const panelBox = h('aside', { class: 'ed-panel', id: 'ed-panel', 'aria-label': t('editor.panel.title') });
  const editBody = h('div', { class: 'ed-body' }, h('div', { class: 'ed-stage-box' }, stage, toast), panelBox);
  const historyBox = h('div', { class: 'ed-body ed-body-history', hidden: true });
  root.replaceChildren(bar, tools, notices, editBody, historyBox);

  let toastTimer = null;
  function showToast(key, vars) {
    showText(t(key, vars));
  }
  function showText(text) {
    toast.textContent = text;
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, TOAST_MS);
  }

  function chooseSectionType(anchor) {
    const docLang = state.get().language;
    return dialogs.openMenu({
      anchor,
      label: t('editor.panel.add_section'),
      align: 'start',
      items: templates.SECTION_TYPES.map((type) => ({
        value: type,
        label: type === 'custom' ? t('editor.type.custom') : templates.defaultTitle(type, docLang),
      })),
    });
  }

  function confirmDelete(name) {
    return dialogs.confirmDanger({
      title: t('editor.delete.section_title'),
      lead: t('editor.delete.section_text', { name: name || t('editor.type.custom') }),
      confirm: t('editor.delete.confirm'),
    });
  }

  function apply(op) {
    const result = state.apply(op);
    if (!result.ok) showToast(result.reason, result.vars);
    return result;
  }

  const page = createPage({
    state,
    scroller: stage,
    photoUrl: s.photoUrl,
    onNotice: showToast,
    confirmDelete,
    chooseSectionType,
    openLink: ({ rect, href, apply: applyLink }) => dialogs.linkPopover({ anchor: rect, href, apply: applyLink }),
  });
  stage.append(page.element);
  const panel = createPanel({
    state,
    page,
    notice: showToast,
    confirmDelete,
    chooseSectionType,
    toggled: ui.toggled,
    photoUrl: () => session && session.photoUrl,
    editLink: (opts) => dialogs.linkPopover(opts),
  });
  cleanup.push(() => page.destroy(), () => panel.destroy(), () => clearTimeout(toastTimer));

  // ---- Typography: fonts per part, a tab beside the structure tree, and the "Aa" button ----
  const typoPanel = createTypographyPanel({ state, page });
  const panelTabs = createPanelTabs({
    box: panelBox,
    panels: [
      { key: 'structure', label: t('editor.panel.title'), element: panel.element },
      { key: 'typography', label: t('typography.tab'), element: typoPanel.element },
    ],
    selected: ui.panelTab,
    onSelect: (key) => { ui.panelTab = key; },
  });
  panelToggle.before(typographyButton(() => {
    if (ui.panelHidden) {
      ui.panelHidden = false;
      applyPanel();
      page.fit();
    }
    panelTabs.show('typography', { focus: true });
  }));
  cleanup.push(() => typoPanel.destroy());

  // ---- chrome that follows the state ----
  // Cheap: it runs on every keystroke (notices are drawn again only when asked).
  let flashTimer = null;
  function refreshChrome(justSaved = false, withNotices = false) {
    const dirty = state.dirty();
    status.className = 'ed-status';
    if (s.saving) {
      status.classList.add('is-saving');
      statusText.textContent = t('editor.status.saving');
    } else if (s.error && dirty) {
      status.classList.add('is-error');
      statusText.textContent = t('editor.status.not_saved');
    } else if (dirty) {
      status.classList.add('is-dirty');
      statusText.textContent = t('editor.status.unsaved');
    } else if (s.savedAt) {
      statusText.textContent = t('editor.status.saved_at', { time: timeText(s.savedAt) });
      if (justSaved) {
        status.classList.add('is-flash');
        clearTimeout(flashTimer);
        flashTimer = setTimeout(() => status.classList.remove('is-flash'), SAVED_FLASH_MS);
      }
    } else {
      statusText.textContent = t('editor.status.saved_when', { when: relativeTime(s.doc.updated_at) });
    }
    saveButton.classList.toggle('btn-primary', dirty);
    saveButton.disabled = Boolean(s.saving);
    undoButton.disabled = !state.canUndo();
    redoButton.disabled = !state.canRedo();
    setChecked(templatePicker, state.template());
    if (title.textContent !== s.doc.title) {
      title.textContent = s.doc.title;
      title.title = s.doc.title;
    }
    if (withNotices) renderNotices();
    syncUnsaved();
  }
  cleanup.push(() => clearTimeout(flashTimer));

  function renderNotices() {
    notices.replaceChildren(...s.notices.map((n) => {
      const dismiss = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('editor.notice.dismiss'), title: t('editor.notice.dismiss'), on: { click: () => {
        s.notices = s.notices.filter((x) => x !== n);
        renderNotices();
      } } }, icon('close'));
      if (n.kind === 'progress') return n.element;
      if (n.kind === 'tailoring') return n.element; // its own list and dismiss (tailor/facts_notice.js)
      return h('div', { class: `notice ed-notice is-${n.tone}`, role: n.tone === 'error' ? 'alert' : null },
        h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon(n.tone === 'error' ? 'alert' : n.tone === 'success' ? 'check' : 'spark')),
        h('div', { class: 'ed-notice-body' },
          h('p', { class: 'ed-notice-text', text: n.text }),
          n.detail ? h('p', { class: 'notice-detail selectable', text: n.detail }) : null),
        ...(n.actions || []).map((a) => h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: a.run } }, a.icon ? icon(a.icon) : null, h('span', { text: a.label }))),
        dismiss);
    }));
  }

  cleanup.push(state.subscribe(({ op, cause }) => {
    // Undoing a restore: the notice about the restored version no longer holds.
    if (cause === 'undo' && op.type === 'replaceAll' && s.notices.some((n) => n.kind === 'restored')) {
      s.notices = s.notices.filter((n) => n.kind !== 'restored');
      refreshChrome(false, true);
      return;
    }
    refreshChrome();
  }));

  // ---- panel and zoom ----
  function applyPanel() {
    panelBox.hidden = ui.panelHidden;
    panelToggle.setAttribute('aria-expanded', String(!ui.panelHidden));
    panelToggle.setAttribute('aria-pressed', String(!ui.panelHidden));
    root.classList.toggle('is-panel-hidden', ui.panelHidden);
  }
  panelToggle.addEventListener('click', () => {
    ui.panelHidden = !ui.panelHidden;
    applyPanel();
    page.fit();
  });

  // ---- history ----
  let history = null;
  function showHistory(on) {
    s.mode = on ? 'history' : 'edit';
    historyButton.setAttribute('aria-pressed', String(on));
    editBody.hidden = on;
    tools.hidden = on;
    historyBox.hidden = !on;
    if (history) {
      history.destroy();
      history = null;
    }
    if (on) {
      history = renderHistory({
        documentId: s.doc.id,
        photoUrl: s.photoUrl,
        onBack: () => showHistory(false),
        onRestore: async (version) => {
          if (!(await guard('editor.unsaved.restore'))) return;
          showHistory(false);
          const result = apply({ type: 'replaceAll', content: version.content, template: version.template });
          if (result.ok) {
            s.notices.push({ id: ++noticeSeq, kind: 'restored', tone: 'info', text: t('editor.history.restored') });
            refreshChrome(false, true);
          }
        },
      });
      historyBox.replaceChildren(history.element);
      history.mount();
    } else {
      historyBox.replaceChildren();
      page.fit();
      title.focus({ preventScroll: true });
    }
  }
  historyButton.addEventListener('click', () => showHistory(s.mode !== 'history'));
  cleanup.push(() => history && history.destroy());

  // ---- save and PDF ----
  saveButton.addEventListener('click', () => save());

  let exporting = false;
  async function downloadPdf() {
    if (exporting) return;
    exporting = true;
    pdfButton.disabled = true;
    s.notices = s.notices.filter((n) => n.kind !== 'export' && n.kind !== 'progress');
    try {
      if (state.dirty() && !(await save())) return;
      const holder = h('div', { class: 'ed-progress' });
      const progress = createProgress(holder);
      progress.update({ state: 'indeterminate', stage: 'editor.pdf.stage', fill: 0 });
      const entry = { id: ++noticeSeq, kind: 'progress', element: holder };
      s.notices.push(entry);
      renderNotices();
      let result;
      try {
        result = await call('document_export_pdf', s.doc.id);
      } catch (exc) {
        s.notices = s.notices.filter((n) => n !== entry);
        s.notices.push({ id: ++noticeSeq, kind: 'export', tone: 'error', text: t('editor.pdf.failed', { reason: errorText(exc) }), detail: exc.message || '' });
        return;
      }
      progress.update({ state: 'complete', fill: 1 });
      await new Promise((resolve) => setTimeout(resolve, 500));
      s.notices = s.notices.filter((n) => n !== entry);
      const name = String(result.path).split('/').pop();
      s.notices.push({
        id: ++noticeSeq, kind: 'export', tone: 'success',
        text: t('editor.pdf.done', { name, pages: result.pages }),
        actions: [{ label: t('editor.pdf.reveal'), icon: 'external', run: () => call('document_reveal_export', result.path).catch((exc) => showToast('editor.pdf.reveal_failed', { reason: errorText(exc) })) }],
      });
    } finally {
      exporting = false;
      pdfButton.disabled = false;
      if (mounted && mounted.root === root) renderNotices();
    }
  }
  pdfButton.addEventListener('click', downloadPdf);

  // ---- the documents list ----
  docsButton.addEventListener('click', () => openDocs(docsButton));

  function openDocs(anchor) {
    const popover = dialogs.openPopover({
      anchor,
      label: t('editor.docs.title'),
      className: 'ed-docs',
      build: (close) => {
        const rows = (s.list.length ? s.list : [s.doc]).map((d) => {
          const current = d.id === s.doc.id;
          const more = h('button', { type: 'button', class: 'icon-btn', 'aria-haspopup': 'menu', 'aria-label': t('editor.panel.more', { name: d.title }), title: t('editor.docs.actions') }, icon('more'));
          more.addEventListener('click', () => docMenu(d, more, close));
          return h('li', { class: `ed-doc-row${current ? ' is-current' : ''}` },
            h('button', { type: 'button', class: 'ed-doc-open', 'aria-current': current ? 'true' : null, on: { click: async () => {
              close({ restoreFocus: false });
              if (current) return;
              if (await guard('editor.unsaved.switch')) openDocument(ctx, root, d.id, s.list);
            } } },
            h('span', { class: 'ed-doc-name', text: d.title }),
            h('span', { class: 'ed-doc-meta', text: `${t(`editor.lang.${d.language}`)} · ${t('editor.status.saved_when', { when: relativeTime(d.updated_at) })}` })),
            current ? h('span', { class: 'ed-doc-check', 'aria-hidden': 'true' }, icon('check')) : null,
            more);
        });
        const add = h('button', { type: 'button', class: 'btn btn-quiet ed-small ed-docs-new', on: { click: async () => {
          close({ restoreFocus: false });
          if (await guard('editor.unsaved.switch')) openNewDialog(ctx, root);
        } } }, icon('plus'), h('span', { text: t('editor.new.button') }));
        return [h('p', { class: 'ed-pop-title', text: t('editor.docs.title') }), h('ul', { class: 'ed-doc-list' }, rows), add];
      },
    });
    return popover;
  }

  async function docMenu(d, anchor, closeDocs) {
    const value = await dialogs.openMenu({
      anchor,
      label: t('editor.panel.more', { name: d.title }),
      items: [
        { label: t('editor.docs.rename'), value: 'rename', icon: 'pencil' },
        { label: t('editor.docs.duplicate'), value: 'duplicate', icon: 'copy' },
        { label: t('editor.docs.delete'), value: 'delete', icon: 'trash', danger: true },
      ],
    });
    if (!value) return;
    closeDocs({ restoreFocus: false });
    const titleCheck = (text) => (!text ? t('error.title_empty') : Array.from(text).length > 120 ? t('error.title_too_long') : '');
    try {
      if (value === 'rename') {
        const next = await dialogs.promptText({ title: t('editor.docs.rename_title'), label: t('editor.new.title_label'), value: d.title, confirm: t('editor.docs.rename'), check: titleCheck });
        if (next === null || next === d.title) return;
        const renamed = await call('document_rename', d.id, next);
        s.list = s.list.map((x) => (x.id === d.id ? { ...x, ...renamed } : x));
        if (d.id === s.doc.id) s.doc = { ...s.doc, title: renamed.title };
      } else if (value === 'duplicate') {
        const next = await dialogs.promptText({ title: t('editor.docs.duplicate_title'), label: t('editor.new.title_label'), value: t('editor.docs.copy_of', { title: d.title }).slice(0, 120), confirm: t('editor.docs.duplicate'), check: titleCheck });
        if (next === null) return;
        const copy = await call('document_duplicate', d.id, next);
        s.list = [copy].concat(s.list);
        showToast('editor.docs.duplicated', { title: copy.title });
      } else if (value === 'delete') {
        const yes = await dialogs.confirmDanger({ title: t('editor.docs.delete_title'), lead: t('editor.docs.delete_text', { title: d.title }), confirm: t('editor.docs.delete') });
        if (!yes) return;
        await call('document_delete', d.id);
        s.list = s.list.filter((x) => x.id !== d.id);
        if (d.id === s.doc.id) {
          dropSession();
          setRouteParams({});
          start(ctx, root);
          return;
        }
        showToast('editor.docs.deleted', { title: d.title });
      }
    } catch (exc) {
      showToast('editor.docs.failed', { reason: errorText(exc) });
    }
    if (mounted && mounted.root === root) refreshChrome(false, true);
  }

  // ---- keyboard ----
  function onKey(event) {
    if (!root.isConnected || dialogs.isOpen()) return;
    const mod = event.metaKey || event.ctrlKey;
    if (!mod || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 's') {
      event.preventDefault();
      save();
      return;
    }
    const typing = event.target && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
    if (typing || s.mode === 'history') return; // their own undo
    if (key === 'z' || key === 'y') {
      event.preventDefault();
      if (key === 'y' || event.shiftKey) state.redo();
      else state.undo();
    }
  }
  document.addEventListener('keydown', onKey);
  cleanup.push(() => document.removeEventListener('keydown', onKey));

  mounted = {
    root,
    ctx,
    cleanup,
    refreshChrome,
    photoChanged() {
      page.setPhoto(s.photoUrl);
      panel.refresh();
    },
  };

  applyPanel();
  refreshChrome(false, true);
  page.render();
  if (ui.zoom !== 'fit') page.setZoom(ui.zoom);
  if (s.mode === 'history') showHistory(true);
  title.focus({ preventScroll: true });
}
