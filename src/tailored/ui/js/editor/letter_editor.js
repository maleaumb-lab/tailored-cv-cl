// The Cover Letter Editor view: the letter's page edited in place, its structure panel beside
// it. Everything an editor shares (session, save with history, undo and redo, the documents
// list, PDF, Mark as sent, Typography, the unsaved question, the quit guard) is
// editor_shell.js; this module adds the letter's own: the New letter form (a blank letter
// or the header of one of the user's résumés), the structure panel (letter_panel.js), the
// body's word count in the status line and a calm notice when the letter runs onto a second page.
//
// renderLetterEditor({state, params}) -> the view; params.documentId opens that letter.
// leaveLetterEditor(): another view is shown.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, language, t } from '../i18n.js';
import * as render from '../doc/render.js';
import { wordCount } from '../doc/render_letter.js';
import * as dialogs from './dialogs.js';
import { createDocumentEditor } from './editor_shell.js';
import { createLetterPanel } from './letter_panel.js';
import { createPage } from './page.js';
import { addTailoringNotice } from '../tailor/facts_notice.js'; // Write a cover letter for a job ad
import { groupedOptions } from '../doc_folders.js'; // many résumés: grouped by industry

const editor = createDocumentEditor({
  kind: 'letter',
  icon: 'letter',
  navKey: 'nav.letter_editor',
  // The words that name the document: "letter" where the résumé's say "résumé".
  keys: {
    'editor.unsaved.switch': 'letter.unsaved.switch',
    'editor.docs.choose': 'letter.docs.title',
    'editor.docs.title': 'letter.docs.title',
    'editor.docs.rename_title': 'letter.docs.rename_title',
    'editor.docs.duplicate_title': 'letter.docs.duplicate_title',
    'editor.docs.delete_title': 'letter.docs.delete_title',
    'editor.new.button': 'letter.new.button',
    'editor.new.dialog_title': 'letter.new.button',
    'editor.empty.title': 'letter.empty.title',
    'editor.empty.text': 'letter.empty.text',
    'editor.missing.text': 'letter.missing.text',
    'editor.missing.save_new': 'letter.missing.save_new',
    'editor.save.left_behind': 'letter.save.left_behind',
  },
  newForm: newLetterForm,
  // Write a cover letter for a job ad: a letter written for an ad opens with its facts to check
  opened(s, view) {
    addTailoringNotice(s, view.refreshNotices);
  },
  build,
});

export const renderLetterEditor = (ctx) => editor.render(ctx);
export const leaveLetterEditor = () => editor.leave();
export const hasUnsavedLetter = () => editor.hasUnsavedChanges();

// ---------------------------------------------------------------------------
// New letter: a title, a language, and what to start from.

function newLetterForm(ctx, onCreated) {
  const name = ctx.state.active ? ctx.state.active.name : '';
  const lang = language() === 'fr' ? 'fr' : 'en';
  const titleInput = h('input', { class: 'field', type: 'text', id: 'lt-new-title', maxlength: '120', value: t(`letter.new.default_title_${lang}`, { name }).trim() });
  const error = h('p', { class: 'field-error', role: 'alert' });
  const langGroup = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('letter.new.language') },
    ...['en', 'fr'].flatMap((code) => [
      h('input', { type: 'radio', name: 'lt-new-lang', id: `lt-new-lang-${code}`, value: code, props: { checked: code === lang } }),
      h('label', { for: `lt-new-lang-${code}`, text: t(`editor.lang.${code}`) }),
    ]));
  langGroup.addEventListener('change', (event) => {
    const before = t(`letter.new.default_title_${event.target.value === 'fr' ? 'en' : 'fr'}`, { name }).trim();
    if (titleInput.value.trim() === before) titleInput.value = t(`letter.new.default_title_${event.target.value}`, { name }).trim();
  });

  // Start from: a blank letter, or the header (name, title, contacts) of one of my résumés.
  const resumeSelect = h('select', { class: 'field lt-new-resume', id: 'lt-new-resume', 'aria-label': t('letter.new.which_resume'), disabled: true });
  const startGroup = h('div', { class: 'lt-new-start', role: 'radiogroup', 'aria-label': t('letter.new.start') },
    h('label', { class: 'lt-new-choice' },
      h('input', { type: 'radio', name: 'lt-new-start', value: 'blank', props: { checked: true } }),
      h('span', { text: t('letter.new.blank') })),
    h('label', { class: 'lt-new-choice' },
      h('input', { type: 'radio', name: 'lt-new-start', value: 'resume', id: 'lt-new-from-resume', disabled: true }),
      h('span', { text: t('letter.new.from_resume') })),
    resumeSelect);
  const fromResume = startGroup.querySelector('#lt-new-from-resume');
  startGroup.addEventListener('change', () => {
    resumeSelect.disabled = !fromResume.checked;
  });
  call('documents_list', 'resume').then((resumes) => {
    if (!Array.isArray(resumes) || !resumes.length) {
      fromResume.closest('label').title = t('letter.new.no_resume');
      return;
    }
    resumeSelect.replaceChildren(...groupedOptions(resumes, resumes[0].id)); // the newest chosen, as before
    fromResume.disabled = false;
  }).catch(() => {});

  const button = h('button', { type: 'submit', class: 'btn btn-primary' }, icon('plus'), h('span', { text: t('letter.new.button') }));
  // Write a cover letter for a job ad: the Tailor screen, on "Cover letter"
  const forAd = h('button', { type: 'button', class: 'btn lt-new-for-ad' }, icon('spark'), h('span', { text: t('letter.new.for_job_ad') }));
  forAd.addEventListener('click', () => {
    const dialog = forAd.closest('.dialog');
    if (dialog && dialog.closeWith) dialog.closeWith('cancel');
    ctx.go('tailor', { choice: 'letter' });
  });
  const form = h('form', { class: 'ed-new-form lt-new-form' },
    h('label', { class: 'edit-label', for: 'lt-new-title', text: t('editor.new.title_label') }),
    titleInput,
    h('span', { class: 'edit-label', text: t('letter.new.language') }),
    langGroup,
    h('span', { class: 'edit-label', text: t('letter.new.start') }),
    startGroup,
    error,
    h('div', { class: 'ed-new-actions' }, forAd, button));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const title = titleInput.value.trim();
    if (!title) {
      error.textContent = t('error.title_empty');
      titleInput.setAttribute('aria-invalid', 'true');
      titleInput.focus();
      return;
    }
    const chosen = form.querySelector('input[name="lt-new-lang"]:checked');
    const resumeId = fromResume.checked && resumeSelect.value ? resumeSelect.value : null;
    button.disabled = true;
    try {
      const doc = await call('document_create', 'letter', title, chosen ? chosen.value : lang, resumeId);
      onCreated(doc.id);
    } catch (exc) {
      error.textContent = errorText(exc);
      button.disabled = false;
    }
  });
  return { form, focus: () => titleInput.focus() };
}

// ---------------------------------------------------------------------------
// The letter's page and panel

// The pages the PDF will have. The editor draws hidden blocks and paragraphs (dimmed), the
// PDF leaves them out: with something hidden, the letter is drawn again as it prints, out of
// sight, and measured there.
function printedPages(content, template, editorPages, box) {
  const hasHidden = (Array.isArray(content.hidden_blocks) && content.hidden_blocks.length > 0)
    || content.paragraphs.some((p) => p.hidden);
  if (!hasHidden) return editorPages;
  const sheet = render.renderDocument(content, template, {});
  box.replaceChildren(sheet);
  const { pages } = render.layoutPages(sheet);
  box.replaceChildren();
  return pages;
}

function build({ state, stage, showToast, setNotice }) {
  const measureBox = h('div', { class: 'lt-measure', 'aria-hidden': 'true' });
  stage.append(measureBox);
  const page = createPage({
    state,
    scroller: stage,
    onNotice: showToast,
    openLink: ({ rect, href, apply: applyLink }) => dialogs.linkPopover({ anchor: rect, href, apply: applyLink }),
    // A letter fits on one page: a calm word when the PDF would run onto a second one.
    onLayout: (laid) => {
      const pages = printedPages(state.get(), state.template(), laid.pages, measureBox);
      setNotice('pages', pages > 1 ? { tone: 'info', text: t('letter.second_page', { pages }), persistent: true } : null);
    },
  });
  const panel = createLetterPanel({
    state,
    page,
    notice: showToast,
    editLink: (opts) => dialogs.linkPopover(opts),
  });
  return {
    page,
    panel,
    tools: [],
    statusExtra: () => {
      const n = wordCount(state.get());
      return t(n === 1 ? 'letter.words_one' : 'letter.words', { n });
    },
  };
}
