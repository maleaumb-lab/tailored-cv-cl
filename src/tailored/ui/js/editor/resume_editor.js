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
// Tool row: Undo, Redo | Template | Photo (shown or not) | Zoom | Mark as sent, Tailor, Aa,
// Structure panel.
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
  const name = s.state.get().header.photo;
  s.photoName = name;
  try {
    const data = await call('document_photo', s.doc.id);
    photoCache(s)[name] = data.data_url;
    if (s.photoName === name) s.photoUrl = data.data_url;
  } catch (ignored) {
    // No photo on the page; the panel says the document names one. (Unless another photo was
    // chosen meanwhile: that one stays.)
    if (s.photoName === name) s.photoUrl = null;
  }
  view.photoChanged();
}

// The photos seen in this session, by name: undo, redo and a restored version switch between
// them without asking Python again.
function photoCache(s) {
  if (!s.photos) s.photos = {};
  return s.photos;
}

// header.photo changed (Add, Change, Remove, undo, redo, a restored version): the page and the
// panel follow with that photo's image.
function followPhoto(s, view) {
  const name = s.state.get().header.photo || null;
  if (name === (s.photoName || null)) return;
  s.photoName = name;
  const known = name ? photoCache(s)[name] : null;
  s.photoUrl = known || null;
  view.photoChanged();
  if (!name || known) return;
  call('document_photo', s.doc.id, name).then((data) => {
    photoCache(s)[name] = data.data_url;
    if (s.photoName !== name) return;
    s.photoUrl = data.data_url;
    view.photoChanged();
  }, () => {}); // a missing photo leaves its place empty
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

function build({ ctx, session: s, state, stage, showToast, showText, guard, dropSession }) {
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

  // The photo: the file window (Add photo, Change photo, the page's empty slot) or a dropped
  // image; Python keeps a copy and the editor names it (one undo step, unsaved until saved).
  let photoBusy = false;
  async function addPhoto(file) {
    if (photoBusy) return;
    photoBusy = true;
    try {
      const result = file
        ? await call('document_photo_add_dropped', s.doc.id, file.name, await readBase64(file))
        : await call('document_photo_choose', s.doc.id);
      if (!result || result.cancelled || editor.session() !== s) return;
      photoCache(s)[result.name] = result.data_url;
      const applied = state.apply({ type: 'setPhoto', name: result.name });
      if (!applied.ok) showToast(applied.reason, applied.vars);
    } catch (exc) {
      if (exc && exc.code === 'cancelled') return;
      showText(errorText(exc));
    } finally {
      photoBusy = false;
    }
  }

  // The tool row's switch: the photo on the page or kept off it (header.photo_visible).
  const photoSwitch = h('input', {
    type: 'checkbox', class: 'switch', id: 'ed-photo-switch', role: 'switch', 'aria-label': t('editor.photo.show'),
    on: { change: () => {
      const result = state.apply({ type: 'setPhotoVisible', visible: photoSwitch.checked });
      if (!result.ok) showToast(result.reason, result.vars);
    } },
  });
  const photoSetting = h('div', { class: 'ed-group' }, h('label', { class: 'ed-photo-setting', for: 'ed-photo-switch', title: t('editor.photo.show') },
    h('span', { class: 'ed-photo-setting-icon', 'aria-hidden': 'true' }, icon('photo')),
    h('span', { class: 'ed-group-label', text: t('editor.photo.label') }), photoSwitch));
  function refreshPhotoSwitch() {
    const header = state.get().header;
    photoSwitch.checked = header.photo_visible !== false;
    photoSetting.hidden = !header.photo; // no photo: nothing to show or hide (the page's slot adds one)
  }
  refreshPhotoSwitch();

  const page = createPage({
    state,
    scroller: stage,
    photoUrl: s.photoUrl,
    onAddPhoto: () => addPhoto(null),
    onDropPhoto: (file) => {
      if (file.size > MAX_DROP_BYTES) showText(errorText({ code: 'too_big' }));
      else addPhoto(file);
    },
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
    addPhoto: () => addPhoto(null),
    editLink: (opts) => dialogs.linkPopover(opts),
  });

  const view = {
    photoChanged() {
      page.setPhoto(s.photoUrl);
      panel.refresh();
    },
  };
  const unsubscribe = state.subscribe(() => {
    refreshPhotoSwitch();
    followPhoto(s, view);
  });

  return {
    page,
    panel,
    tools: [tailorButton],
    docTools: [photoSetting],
    photoChanged: view.photoChanged,
    cleanup: [unsubscribe],
  };
}

// A dropped photo reaches the page, not Python: its bytes go as base64 (Python checks the
// size again after decoding, and makes a large photo smaller).
const MAX_DROP_BYTES = 25 * 1024 * 1024;

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => {
      const text = String(reader.result || '');
      resolve(text.slice(text.indexOf(',') + 1)); // "data:<type>;base64,<data>"
    });
    reader.addEventListener('error', () => reject({ code: 'bad_file' }));
    reader.addEventListener('abort', () => reject({ code: 'bad_file' }));
    try {
      reader.readAsDataURL(file);
    } catch (exc) {
      reject({ code: 'bad_file' });
    }
  });
}

// The sections folded open or shut in the panel, for the session.
const toggled = new Set();
