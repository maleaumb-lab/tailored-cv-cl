// What the Résumé Editor and the Cover Letter Editor share: one editing mode (the page edited
// in place, a panel beside it with the Structure and Typography tabs), the open document kept
// for the session, saving with history, the unsaved marker, undo and redo, the documents list
// (New, Rename, Duplicate, Delete), PDF export, Mark as sent and the quit guard.
//
// Top bar: the document (title, language, the list of the profile's documents of this kind),
// the save state, History, Save, Download PDF.
// Tool row: Undo, Redo | Template | the kind's settings | Zoom | the kind's own tools, Mark as
// sent, Aa, Structure.
//
// The open document lives in its editor for the whole session: switching to another view and
// back keeps it, unsaved changes included, without a question. The question (Save, Discard,
// Cancel) comes only when the changes would be lost: opening another document, opening another
// profile (confirmLeaveEditors, from main.js), restoring a version, quitting (app.py asks the
// page through window.__tailoredConfirmQuit, which asks for every editor with changes).
//
// createDocumentEditor(kind) -> {render(ctx), leave(), confirmLeave(), hasUnsavedChanges()}
//   kind: {
//     kind: 'resume' | 'letter', icon, navKey,
//     keys: {<editor.* key>: <the kind's own key>}   words that name the kind ("résumé")
//     newForm(ctx, onCreated(id)) -> {form, focus()}  the New dialog and the empty state's form
//     opened(session, repaint)                        after a document is opened (optional)
//     build({ctx, session, state, stage, showToast, showText, setNotice}) -> {
//       page, panel, tools: [elements before Mark as sent], docTools: [.ed-group elements: the
//       document's settings, after the template], statusExtra(): text,
//       photoChanged(), cleanup: [fn]}
//   }
// ctx (from main.js): {state, params, setParams(params), go(view, params)}

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, language, relativeTime, t } from '../i18n.js';
import * as templates from '../doc/templates.js';
import { createProgress } from '../progress.js';
import * as dialogs from './dialogs.js';
import { renderHistory } from './history_view.js';
import { createEditorState } from './state.js';
import { applicationTool } from '../analytics/mark_sent.js'; // Analytics: Mark as sent
import { createPanelTabs, createTypographyPanel, typographyButton } from './typography_panel.js'; // Typography
import * as labelRules from '../doc/labels.js'; // keyword labels
import { createLabels } from './labels_panel.js'; // keyword labels

const TOAST_MS = 3800;
const SAVED_FLASH_MS = 2600;

// Every editor of the page, for the unsaved flag Python reads and for the quit question.
const editors = [];
let unsavedSent = false;
let noticeSeq = 0;

function anyUnsaved() {
  return editors.some((e) => e.hasUnsavedChanges());
}

// Python is told when unsaved changes come and go (in any editor), so quitting can ask first.
function syncUnsaved() {
  const dirty = anyUnsaved();
  if (dirty === unsavedSent) return;
  unsavedSent = dirty;
  call('editor_set_unsaved', dirty).catch(() => {});
}

// Opening another profile: every editor with changes asks (Save, Discard, Cancel) in turn.
export async function confirmLeaveEditors() {
  for (const editor of editors) {
    if (!(await editor.confirmLeave())) return false;
  }
  return true;
}

// Closing the window or Command+Q with unsaved changes: app.py calls this and expects true
// at once (the page is alive and asks); the answer comes later through Api.app_quit. A
// question already on screen is not asked twice.
let quitAsking = false;

async function confirmQuit() {
  for (const editor of editors) {
    let fine;
    try {
      fine = await editor.askBeforeQuit();
    } catch (exc) {
      // The question could not be shown: rather than losing the changes or ignoring the
      // quit, they are saved (with history, as Save does) and the app quits only when that
      // worked; otherwise it stays open with the save error on screen.
      console.error('Tailored CV + CL: the quit question failed', exc);
      fine = await editor.saveBeforeQuit();
    }
    if (!fine) return;
  }
  call('app_quit').catch(() => {});
}

// Another view with work that is not saved (an import being reviewed) takes part in the same
// guard: {hasUnsavedChanges(), askBeforeQuit() -> Promise<bool>, saveBeforeQuit() -> Promise<bool>,
// confirmLeave() -> Promise<bool>}. Returns {changed(): tell Python, remove()}.
export function registerQuitGuard(guard) {
  editors.push(guard);
  return {
    changed: syncUnsaved,
    remove() {
      const at = editors.indexOf(guard);
      if (at >= 0) editors.splice(at, 1);
      syncUnsaved();
    },
  };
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

export function toolButton(iconName, label, onClick, extra = {}) {
  return h('button', { type: 'button', class: 'btn btn-quiet ed-tool', title: label, 'aria-label': label, on: { click: onClick }, ...extra }, icon(iconName), h('span', { class: 'ed-tool-label', text: label }));
}

// What the tool row gives up, in this order, when it is short of room (editor.css): first the
// group names and the labels of Undo, Redo, Aa and the panel; then every tool's label.
const TOOL_STEPS = ['is-tight', 'is-icons'];

function timeText(date) {
  try {
    return new Intl.DateTimeFormat(language(), { hour: '2-digit', minute: '2-digit' }).format(date);
  } catch (ignored) {
    return date.toTimeString().slice(0, 5);
  }
}

export function createDocumentEditor(kind) {
  const k = (key) => (kind.keys && kind.keys[key]) || key;

  // The open document and what belongs to it, kept across views for the session.
  let session = null; // {profileId, doc, list, state, savedAt, saving, error, photoUrl, notices, mode, missing}
  // Layout choices, for the session.
  const ui = { panelHidden: false, toggled: new Set(), zoom: 'fit' };
  let mounted = null; // the view on screen: {root, ctx, cleanup: [], refreshChrome, photoChanged}
  // Tells the router which document is open, so a refresh (a language change) reopens it.
  let setRouteParams = () => {};

  function hasUnsavedChanges() {
    return Boolean(session && session.state.dirty());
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
    // Keyword labels: only labels that hold are saved (one whose words went, one cutting a
    // character). What the guard changes is an undoable step on the document itself, and a
    // notice says how many, so the editor and the file agree.
    const labelsNotice = (n) => {
      console.warn(`[labels] ${n} label(s) removed or moved before saving`);
      s.notices = s.notices.filter((x) => x.kind !== 'labels-cleaned');
      s.notices.push({ id: ++noticeSeq, kind: 'labels-cleaned', tone: 'info', text: t(n === 1 ? 'labels.cleaned_on_save_one' : 'labels.cleaned_on_save', { n }) });
    };
    const cleaned = labelRules.clean(s.state.get());
    if (cleaned.content !== s.state.get()) {
      s.state.apply({ type: 'setLabels', labels: cleaned.content.labels || [] });
      labelsNotice(cleaned.dropped);
    }
    const snapshot = s.state.snapshot();
    s.saving = (async () => {
      let undoCreate = null; // a document made for this save, taken back if the save fails
      let leftBehind = null; // its title, when taking it back failed too
      try {
        if (s.missing) {
          // Deleted elsewhere while it had unsaved changes: saved as a new document.
          const created = await call('document_create', kind.kind, s.doc.title, snapshot.content.language === 'fr' ? 'fr' : 'en');
          const before = { doc: s.doc, list: s.list, notices: s.notices };
          undoCreate = async () => {
            try {
              await call('document_delete', created.id);
            } catch (deleteError) {
              console.error(deleteError);
              leftBehind = created.title || s.doc.title;
            }
            Object.assign(s, before, { missing: true });
            setRouteParams({ documentId: before.doc.id });
          };
          s.list = [created].concat((s.list || []).filter((d) => d.id !== s.doc.id));
          s.doc = { ...s.doc, ...created };
          s.missing = false;
          s.notices = s.notices.filter((n) => n.kind !== 'missing');
          setRouteParams({ documentId: created.id });
        }
        let doc;
        try {
          doc = await call('document_save', s.doc.id, snapshot.content, snapshot.template, null);
        } catch (exc) {
          // The new document holds only the starter content: never left behind as an orphan.
          if (undoCreate) await undoCreate();
          throw exc;
        }
        // The file never refuses the text for its labels: those it could not keep were left out
        // (doc.labels: what it stored), and the editor takes the same list when nothing changed
        // meanwhile.
        const { labels: storedLabels, labels_changed: labelsChanged, ...summary } = doc;
        doc = summary;
        if (labelsChanged && Array.isArray(storedLabels)) {
          labelsNotice(labelsChanged);
          if (s.state.snapshot() === snapshot) {
            s.state.apply({ type: 'setLabels', labels: storedLabels });
            s.state.markSaved(s.state.snapshot());
          }
        } else {
          s.state.markSaved(snapshot);
        }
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
        if (leftBehind !== null) {
          s.notices.push({ id: ++noticeSeq, kind: 'save-error', tone: 'error', text: t(k('editor.save.left_behind'), { title: leftBehind }) });
        }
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

  // A save still running ends first: what it sends is then saved, and "Discard" goes back to
  // that, never to an older state the document on disk no longer has.
  async function saveSettled(s) {
    if (s && s.saving) await s.saving;
  }

  // "Discard": back to the saved document, with no undo step that could bring the changes back.
  async function discard() {
    const s = session;
    await saveSettled(s);
    if (session !== s || !s) return;
    s.state.discardChanges();
    syncUnsaved();
  }

  // true when it is fine to go on (nothing unsaved, saved now, or discarded).
  async function guard(reasonKey) {
    if (!hasUnsavedChanges()) return true;
    const choice = await dialogs.askUnsaved(session.doc.title, k(reasonKey));
    if (choice === 'save') return saveAll();
    if (choice === 'discard') {
      await discard();
      return true;
    }
    return false;
  }

  async function confirmLeave() {
    if (!hasUnsavedChanges()) return true;
    const fine = await guard('editor.unsaved.profile');
    if (fine) dropSession();
    return fine;
  }

  // false when quitting is cancelled (or the save failed).
  async function askBeforeQuit() {
    if (!hasUnsavedChanges()) return true;
    const choice = await dialogs.askUnsaved(session.doc.title, 'editor.unsaved.quit');
    if (choice === 'cancel') return false;
    if (choice === 'save' && !(await saveAll())) return false;
    await saveSettled(session); // "Discard": the app never closes in the middle of a save
    return true;
  }

  // When the quit question cannot be asked: true once nothing is left unsaved.
  async function saveBeforeQuit() {
    if (!hasUnsavedChanges()) return true;
    return saveAll();
  }

  // ---------------------------------------------------------------------------
  // The view

  function leave() {
    if (!mounted) return;
    for (const fn of mounted.cleanup) fn();
    mounted = null;
  }

  function heading() {
    return h('h1', { class: 'visually-hidden', tabindex: '-1', text: t(kind.navKey) });
  }

  function render(ctx) {
    leave();
    setRouteParams = typeof ctx.setParams === 'function' ? ctx.setParams : () => {};
    const root = h('section', { class: `view view-editor view-editor-${kind.kind}` },
      heading(),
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
      list = await call('documents_list', kind.kind);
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
        // work stays here until the user saves it as a new document or discards it.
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
      id: ++noticeSeq, kind: 'missing', tone: 'error', text: t(k('editor.missing.text')),
      actions: [
        { label: t(k('editor.missing.save_new')), icon: 'save', run: () => save() },
        {
          label: t('editor.missing.discard'),
          run: async () => {
            await saveSettled(s);
            if (session !== s) return;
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
    leave();
    root.replaceChildren(
      heading(),
      h('div', { class: 'ed-center' }, h('div', { class: 'card ed-message', role: 'alert' },
        h('span', { class: 'placeholder-icon' }, icon('alert')),
        h('p', { text }),
        retry ? h('button', { type: 'button', class: 'btn', on: { click: retry } }, icon('retry'), h('span', { text: t('editor.retry') })) : null)));
  }

  async function openDocument(ctx, root, id, list) {
    leave();
    root.replaceChildren(heading(), h('div', { class: 'ed-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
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
    if (root.isConnected) mount(ctx, root);
    const opened = session;
    if (kind.opened) {
      kind.opened(opened, {
        photoChanged: () => {
          if (mounted && session === opened) mounted.photoChanged();
        },
        refreshNotices: () => {
          if (mounted && session === opened) mounted.refreshChrome(false, true);
        },
      });
    }
  }

  // ---------------------------------------------------------------------------
  // New document, and the empty state

  async function afterCreated(ctx, root, id, close) {
    if (close) close();
    const list = await call('documents_list', kind.kind).catch(() => []);
    openDocument(ctx, root, id, list);
  }

  function emptyState(ctx, root) {
    leave();
    const form = kind.newForm(ctx, (id) => afterCreated(ctx, root, id));
    root.replaceChildren(
      heading(),
      h('div', { class: 'ed-center' },
        h('div', { class: 'card ed-empty' },
          h('span', { class: 'placeholder-icon' }, icon(kind.icon)),
          h('h2', { class: 'ed-empty-title', text: t(k('editor.empty.title')) }),
          h('p', { class: 'ed-empty-text', text: t(k('editor.empty.text')) }),
          form.form)));
    form.focus();
  }

  function openNewDialog(ctx, root) {
    let close = () => {};
    const form = kind.newForm(ctx, (id) => afterCreated(ctx, root, id, close));
    const done = dialogs.openDialog({
      title: t(k('editor.new.dialog_title')),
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

  function mount(ctx, root) {
    leave();
    const s = session;
    const state = s.state;
    const cleanup = [];

    // ---- top bar ----
    const title = h('h1', { class: 'ed-doc-title', tabindex: '-1', text: s.doc.title, title: s.doc.title });
    const lang = h('span', { class: 'ed-lang', title: t(`editor.lang.${s.doc.language}`), text: s.doc.language.toUpperCase() });
    const docsButton = h('button', { type: 'button', class: 'icon-btn ed-docs-btn', 'aria-haspopup': 'dialog', 'aria-label': t(k('editor.docs.choose')), title: t(k('editor.docs.choose')) }, icon('chevrons'));
    const statusText = h('span', { class: 'ed-status-text' });
    const status = h('span', { class: 'ed-status', role: 'status' }, h('span', { class: 'ed-status-dot', 'aria-hidden': 'true' }), statusText);
    const statusExtra = h('span', { class: 'ed-status-extra' }); // not announced on each keystroke
    const historyButton = h('button', { type: 'button', class: 'btn', 'aria-pressed': 'false' }, icon('history'), h('span', { text: t('editor.history.button') }));
    const saveButton = h('button', { type: 'button', class: 'btn', title: t('editor.save.hint') }, icon('save'), h('span', { text: t('editor.save.button') }));
    const pdfButton = h('button', { type: 'button', class: 'btn' }, icon('download'), h('span', { text: t('editor.pdf.button') }));
    const bar = h('header', { class: 'ed-bar' },
      h('div', { class: 'ed-doc' }, title, lang, docsButton),
      h('div', { class: 'ed-actions' }, statusExtra, status, historyButton, saveButton, pdfButton));

    // ---- tool row ----
    const undoButton = toolButton('undo', t('editor.undo'), () => state.undo(), { 'aria-keyshortcuts': 'Meta+Z' });
    const redoButton = toolButton('redo', t('editor.redo'), () => state.redo(), { 'aria-keyshortcuts': 'Shift+Meta+Z' });
    const templatePicker = h('select', {
      class: 'field ed-template',
      'aria-label': t('editor.template'),
      on: { change: (event) => apply({ type: 'setTemplate', key: event.currentTarget.value }) },
    }, templates.list().map(({ key, nameKey }) => h('option', { value: key, text: t(nameKey) })));
    templatePicker.value = state.template();
    const templateGroup = h('div', { class: 'ed-group' }, h('span', { class: 'ed-group-label', 'aria-hidden': 'true', text: t('editor.template') }), templatePicker);
    const zoomPicker = segmented('ed-zoom', t('editor.zoom'), ui.zoom, [['fit', t('editor.zoom.fit')], ['100', t('editor.zoom.full')]], (value) => {
      ui.zoom = value;
      page.setZoom(value);
    });
    const panelToggle = h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-panel-toggle', 'aria-controls': 'ed-panel', title: t('editor.panel.toggle'), 'aria-label': t('editor.panel.title') },
      icon('panel'), h('span', { class: 'ed-tool-label', text: t('editor.panel.title') }));
    const endGroup = h('div', { class: 'ed-group ed-group-end' }, applicationTool(s.doc, { ...ctx, notify: (text) => showText(text) }), panelToggle); // Analytics: Mark as sent
    const tools = h('div', { class: 'ed-tools', role: 'toolbar', 'aria-label': t('editor.tools') },
      h('div', { class: 'ed-group' }, undoButton, redoButton),
      templateGroup,
      h('div', { class: 'ed-group' }, h('span', { class: 'ed-group-label', 'aria-hidden': 'true', text: t('editor.zoom') }), zoomPicker),
      endGroup);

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

    function apply(op) {
      const result = state.apply(op);
      if (!result.ok) showToast(result.reason, result.vars);
      return result;
    }

    // A notice the kind keeps up to date (one per `noticeKind`; null takes it away).
    function setNotice(noticeKind, notice) {
      const had = s.notices.find((n) => n.kind === noticeKind);
      if (!notice && !had) return;
      if (notice && had && had.text === notice.text) return;
      s.notices = s.notices.filter((n) => n.kind !== noticeKind);
      if (notice) s.notices.push({ id: ++noticeSeq, kind: noticeKind, ...notice });
      if (mounted && mounted.root === root) renderNotices();
    }

    // ---- the kind's page, panel and tools ----
    const parts = kind.build({ ctx, session: s, state, stage, showToast, showText, setNotice, guard, dropSession });
    const { page, panel } = parts;
    stage.append(page.element);
    for (const tool of parts.tools || []) endGroup.insertBefore(tool, panelToggle); // after Mark as sent
    // The document's own settings (the résumé's photo switch): groups after the template.
    templateGroup.after(...(parts.docTools || []));
    cleanup.push(() => page.destroy(), () => panel.destroy(), () => clearTimeout(toastTimer), ...(parts.cleanup || []));

    // ---- Typography: fonts per part, a tab beside the structure tree, and the "Aa" button ----
    const typoPanel = createTypographyPanel({ state, page });
    // ---- Keyword labels: a tab, the "Show labels" switch, the marks on the page ----
    const labelsUi = createLabels({ state, page, scroller: stage, showToast, showText, setNotice });
    cleanup.push(() => labelsUi.destroy());
    const panelTabs = createPanelTabs({
      box: panelBox,
      panels: [
        { key: 'structure', label: t('editor.panel.title'), element: panel.element },
        { key: 'typography', label: t('typography.tab'), element: typoPanel.element },
        labelsUi.tab,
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
    panelToggle.before(labelsUi.toggle);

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
      const extra = parts.statusExtra ? parts.statusExtra() : '';
      if (statusExtra.textContent !== extra) statusExtra.textContent = extra;
      statusExtra.hidden = !extra;
      saveButton.classList.toggle('btn-primary', dirty);
      saveButton.disabled = Boolean(s.saving);
      undoButton.disabled = !state.canUndo();
      redoButton.disabled = !state.canRedo();
      templatePicker.value = state.template();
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
        if (n.element) return n.element; // a notice with its own look: progress, the tailoring's facts
        return h('div', { class: `notice ed-notice is-${n.tone}`, role: n.tone === 'error' ? 'alert' : null },
          h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon(n.tone === 'error' ? 'alert' : n.tone === 'success' ? 'check' : 'spark')),
          h('div', { class: 'ed-notice-body' },
            h('p', { class: 'ed-notice-text', text: n.text }),
            n.detail ? h('p', { class: 'notice-detail selectable', text: n.detail }) : null),
          ...(n.actions || []).map((a) => h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: a.run } }, a.icon ? icon(a.icon) : null, h('span', { text: a.label }))),
          n.persistent ? null : dismiss);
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
          text: t(kind.kind === 'letter' && result.pages === 1 ? 'letter.pdf.done_one' : 'editor.pdf.done', { name, pages: result.pages }),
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
        label: t(k('editor.docs.title')),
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
          } } }, icon('plus'), h('span', { text: t(k('editor.new.button')) }));
          // Import a file: a Word, PDF or Pages file made editable (import/import_view.js)
          const fromFile = h('button', { type: 'button', class: 'btn btn-quiet ed-small ed-docs-new', on: { click: async () => {
            close({ restoreFocus: false });
            if (await guard('editor.unsaved.switch')) ctx.go('import', { kind: kind.kind });
          } } }, icon('upload'), h('span', { text: t('import.from_file') }));
          return [h('p', { class: 'ed-pop-title', text: t(k('editor.docs.title')) }), h('ul', { class: 'ed-doc-list' }, rows), add, fromFile];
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
          const next = await dialogs.promptText({ title: t(k('editor.docs.rename_title')), label: t('editor.new.title_label'), value: d.title, confirm: t('editor.docs.rename'), check: titleCheck });
          if (next === null || next === d.title) return;
          const renamed = await call('document_rename', d.id, next);
          s.list = s.list.map((x) => (x.id === d.id ? { ...x, ...renamed } : x));
          if (d.id === s.doc.id) s.doc = { ...s.doc, title: renamed.title };
        } else if (value === 'duplicate') {
          const next = await dialogs.promptText({ title: t(k('editor.docs.duplicate_title')), label: t('editor.new.title_label'), value: t('editor.docs.copy_of', { title: d.title }).slice(0, 120), confirm: t('editor.docs.duplicate'), check: titleCheck });
          if (next === null) return;
          const copy = await call('document_duplicate', d.id, next);
          s.list = [copy].concat(s.list);
          showToast('editor.docs.duplicated', { title: copy.title });
        } else if (value === 'delete') {
          const yes = await dialogs.confirmDanger({ title: t(k('editor.docs.delete_title')), lead: t('editor.docs.delete_text', { title: d.title }), confirm: t('editor.docs.delete') });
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
      // A text field has its own undo; a <select> (a size, a weight) has none: the document's.
      const typing = event.target && /^(INPUT|TEXTAREA)$/.test(event.target.tagName);
      if (typing || s.mode === 'history') return;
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
        if (parts.photoChanged) parts.photoChanged();
      },
    };

    // The tool row fits its width: when it does not, labels give way step by step (TOOL_STEPS),
    // each button keeping its icon, its name (aria-label or title) and its place in the tab
    // order. Checked again when the window changes size and when a tool appears or changes its
    // label (Mark as sent, shown once loaded).
    function fitTools() {
      tools.classList.remove(...TOOL_STEPS);
      for (const step of TOOL_STEPS) {
        if (tools.scrollWidth <= tools.clientWidth + 1) return;
        tools.classList.add(step);
      }
    }
    const toolWatcher = new MutationObserver(() => fitTools());
    toolWatcher.observe(tools, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['hidden'] });
    window.addEventListener('resize', fitTools);
    // The row's own width changes without the window's too (the panel shown or hidden). Only a
    // change of width re-runs it: fitTools changes the row's content, never its width, so it
    // cannot set itself off again. Old WebKit has no ResizeObserver: the window's resize serves.
    let rowWidth = -1;
    const rowWatcher = typeof ResizeObserver === 'function' ? new ResizeObserver(() => {
      if (tools.clientWidth === rowWidth) return;
      rowWidth = tools.clientWidth;
      fitTools();
    }) : null;
    if (rowWatcher) rowWatcher.observe(tools);
    cleanup.push(() => {
      toolWatcher.disconnect();
      if (rowWatcher) rowWatcher.disconnect();
      window.removeEventListener('resize', fitTools);
    });

    applyPanel();
    refreshChrome(false, true);
    page.render();
    labelsUi.load(); // keyword labels: the profile's groups, then the marks if shown
    if (ui.zoom !== 'fit') page.setZoom(ui.zoom);
    if (s.mode === 'history') showHistory(true);
    fitTools();
    title.focus({ preventScroll: true });
  }

  const editor = {
    kind: kind.kind,
    render,
    leave,
    confirmLeave,
    askBeforeQuit,
    saveBeforeQuit,
    hasUnsavedChanges,
    // what a view built on this editor needs to read about the open document
    session: () => session,
    dropSession,
  };
  editors.push(editor);
  return editor;
}
