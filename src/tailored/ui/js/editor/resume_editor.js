// The Résumé Editor view: one editing mode. The page is edited in place and the structure
// panel sits beside it (it can be folded away to give the page the whole width).
//
// What it shares with the Cover Letter Editor (the session, saving, the unsaved question,
// undo and redo, history, the documents list, PDF, Mark as sent, Typography, the quit guard)
// is editor_shell.js; this module adds what is a résumé's own: the photo, the sections
// panel, "Tailor to a job ad", the tailoring's facts to check and the New résumé form.
//
// Top bar: the document (title, language, the list of the profile's résumés with New,
// Rename, Duplicate, Delete), the save state, History, Save, Download PDF.
// Tool row: Undo, Redo | Template | Zoom | Mark as sent, Tailor, Aa, Structure panel.
//
// renderResumeEditor({state, params}) -> the view; params.documentId opens that document.
// leaveResumeEditor(): another view is shown. confirmLeaveEditor() -> Promise<bool> (every
// editor with unsaved changes asks, the letter's included).

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, language, t } from '../i18n.js';
import * as templates from '../doc/templates.js';
import * as dialogs from './dialogs.js';
import { confirmLeaveEditors, createDocumentEditor } from './editor_shell.js';
import { createPage } from './page.js';
import { createPanel } from './sections_panel.js';
import { createEditorState } from './state.js';
import { addTailoringNotice } from '../tailor/facts_notice.js'; // Tailor a résumé to a job ad

const editor = createDocumentEditor({
  kind: 'resume',
  icon: 'resume',
  navKey: 'nav.resume_editor',
  keys: {},
  newForm: newResumeForm,
  opened(s, view) {
    if (s.state.get().header && s.state.get().header.photo) loadPhoto(s, view);
    // Tailor a résumé to a job ad: a tailored résumé opens with its facts to check
    addTailoringNotice(s, view.refreshNotices);
  },
  build,
});

export function hasUnsavedChanges() {
  return editor.hasUnsavedChanges();
}

export const renderResumeEditor = (ctx) => editor.render(ctx);
export const leaveResumeEditor = () => editor.leave();
// The open document's session (its state): for the views built on this editor, and the tests.
export const resumeEditorSession = () => editor.session();

// Opening another profile (main.js asks before the profile window opens).
export function confirmLeaveEditor() {
  return confirmLeaveEditors();
}

async function loadPhoto(s, view) {
  try {
    const data = await call('document_photo', s.doc.id);
    s.photoUrl = data.data_url;
  } catch (ignored) {
    s.photoUrl = null; // no photo on the page; the panel says the document names one
  }
  view.photoChanged();
}

// ---------------------------------------------------------------------------
// New résumé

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

// ---------------------------------------------------------------------------
// The résumé's page, panel and tools

function build({ ctx, session: s, state, stage, showToast, guard, dropSession }) {
  // Tailor a résumé to a job ad: this résumé (saved first) is the one to start from. In the tool
  // row, which has room for it (the top bar would squeeze the title).
  const tailorButton = h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-tailor', title: t('tailor.editor_hint'), 'aria-label': t('tailor.editor_button') }, icon('spark'), h('span', { class: 'ed-tool-label', text: t('tailor.editor_button') }));
  tailorButton.addEventListener('click', async () => {
    const wasDirty = hasUnsavedChanges();
    if (!(await guard('tailor.editor_unsaved'))) return;
    const documentId = s.doc.id;
    if (wasDirty) dropSession(); // saved or discarded: the editor reads it again next time
    if (ctx.go) ctx.go('tailor', { baseDocumentId: documentId });
  });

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

  const page = createPage({
    state,
    scroller: stage,
    photoUrl: s.photoUrl,
    onNotice: showToast,
    confirmDelete,
    chooseSectionType,
    openLink: ({ rect, href, apply: applyLink }) => dialogs.linkPopover({ anchor: rect, href, apply: applyLink }),
  });
  const panel = createPanel({
    state,
    page,
    notice: showToast,
    confirmDelete,
    chooseSectionType,
    toggled: toggled,
    photoUrl: () => s.photoUrl,
    editLink: (opts) => dialogs.linkPopover(opts),
  });

  return {
    page,
    panel,
    tools: [tailorButton],
    photoChanged() {
      page.setPhoto(s.photoUrl);
      panel.refresh();
    },
  };
}

// The sections folded open or shut in the panel, for the session.
const toggled = new Set();
