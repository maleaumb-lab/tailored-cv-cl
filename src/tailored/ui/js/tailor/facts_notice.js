// The Résumé Editor's notice for a tailored résumé: the facts the truth check could not find in
// the base résumé or the ticked notes, each with "Go to", above the page. Dismissible. A list,
// not underlines in the page (this version). The Cover Letter Editor shows the same notice for
// a letter written for a job ad, with the letter's facts to check. Each fact about the person
// also has "Add a note" (factNote, shared with the Tailor screen's result): true, not true or
// partly true, in the user's words, kept in Your Data for the AI's next tailorings.
//
// addTailoringNotice(session, redraw): asks Python whether the open document is a tailoring
// result and, if it has facts to check, adds the notice to the editor's notices.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { canAddNote, MAX_NOTE_DETAIL } from './tailor_logic.js';

function whereText(check) {
  if (check.where) return check.where;
  if (check.path === 'header.title') return t('tailor.where.headline');
  // a letter's facts: the part of the letter they sit in
  if (check.paragraph) return t('tailor.where.paragraph', { n: check.paragraph });
  if (['subject', 'greeting', 'closing'].includes(check.path)) return t(`tailor.where.${check.path}`);
  if (check.kind === 'recipient' || check.kind === 'recipient_contact') return t('tailor.where.recipient');
  return '';
}

// The facts to check of the document open in an editor: the letter's when it is the letter a
// tailoring made, else the résumé's.
export function checksFor(record, documentId) {
  if (!record) return [];
  if (documentId && record.letter_document_id === documentId) {
    return record.letter && Array.isArray(record.letter.checks) ? record.letter.checks : [];
  }
  return Array.isArray(record.checks) ? record.checks : [];
}

// The text of one fact: “SAP” · number · Experience · Sales Representative, Alder & Finch
export function factLine(check) {
  return [
    t('tailor.facts.quoted', { text: check.text }),
    t(`tailor.check.kind.${check.kind}`),
    whereText(check),
  ].filter(Boolean).join(' · ');
}

// "Add a note" for one fact to check: the user says it is true, not true or partly true, and
// details it in plain text (a <textarea>: pasting works, no formatting). Saved as a note of the
// "facts" topic of Your Data (api.notes_add_fact), which every later tailoring sends to the AI.
// Returns {button, panel}: the button goes with the fact's other buttons, the panel (the form,
// then the confirmation) below the fact. null for a check that is not a claim about the person.
// save(fact, verdict, detail): a promise; by default the bridge call.
let noteCount = 0;
const VERDICTS = ['true', 'untrue', 'partly'];
const defaultSave = (fact, verdict, detail) => call('notes_add_fact', fact, verdict, detail);

export function factNote(check, { save = defaultSave, small = false } = {}) {
  if (!canAddNote(check)) return null;
  noteCount += 1;
  const id = `fact-note-${noteCount}`;
  const button = h(
    'button',
    { type: 'button', class: `btn btn-quiet${small ? ' ed-small' : ''} fact-note-add`, 'aria-expanded': 'false', 'aria-controls': id },
    h('span', { text: t('tailor.note.add') })
  );
  const radios = VERDICTS.map((verdict) => h('input', { type: 'radio', name: `${id}-verdict`, value: verdict, id: `${id}-${verdict}` }));
  const verdicts = h(
    'fieldset',
    { class: 'fact-note-verdicts' },
    h('legend', { class: 'fact-note-legend', text: t('tailor.note.verdict_label') }),
    ...radios.map((radio, i) => h('label', { class: 'fact-note-verdict', for: radio.id }, radio, h('span', { text: t(`tailor.note.verdict.${VERDICTS[i]}`) })))
  );
  const box = h('textarea', {
    class: 'field fact-note-box',
    id: `${id}-detail`,
    rows: '4',
    maxlength: String(MAX_NOTE_DETAIL),
    placeholder: t('tailor.note.placeholder'),
    'aria-describedby': `${id}-hint`,
  });
  const error = h('p', { class: 'field-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet ed-small fact-note-cancel', text: t('tailor.note.cancel') });
  const submit = h('button', { type: 'button', class: 'btn btn-primary ed-small fact-note-save', text: t('tailor.note.save'), props: { disabled: true } });
  const form = h(
    'div',
    { class: 'fact-note-form', hidden: true },
    h('p', { class: 'fact-note-about', text: t('tailor.note.about', { fact: t('tailor.facts.quoted', { text: check.text }) }) }),
    verdicts,
    h('label', { class: 'fact-note-label', for: box.id, text: t('tailor.note.detail_label') }),
    h('p', { class: 'fact-note-hint', id: `${id}-hint`, text: t('tailor.note.hint') }),
    box,
    error,
    h('div', { class: 'fact-note-actions' }, cancel, submit)
  );
  const done = h('p', { class: 'fact-note-done', role: 'status' });
  const panel = h('div', { class: 'fact-note', id }, form, done);

  const chosen = () => {
    const radio = radios.find((r) => r.checked);
    return radio ? radio.value : null;
  };
  const sync = () => {
    submit.disabled = !(chosen() || box.value.trim());
  };
  const list = () => panel.closest('.tailor-facts-list');
  function close() {
    form.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    const l = list();
    if (l && !l.querySelector('.fact-note-form:not([hidden])')) l.classList.remove('is-noting');
  }
  function reset() {
    radios.forEach((r) => { r.checked = false; });
    box.value = '';
    error.textContent = '';
    sync();
  }
  button.addEventListener('click', () => {
    if (!form.hidden) {
      close();
      return;
    }
    done.textContent = '';
    form.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    const l = list();
    if (l) l.classList.add('is-noting');
    box.focus();
  });
  radios.forEach((r) => r.addEventListener('change', sync));
  box.addEventListener('input', sync);
  cancel.addEventListener('click', () => {
    reset();
    close();
    button.focus();
  });
  submit.addEventListener('click', async () => {
    if (submit.disabled) return;
    submit.disabled = true;
    error.textContent = '';
    try {
      const result = await save(check.text, chosen(), box.value);
      reset();
      close();
      done.textContent = t(result && result.added === false ? 'tailor.note.already' : 'tailor.note.added');
      button.focus();
    } catch (exc) {
      error.textContent = errorText(exc);
      sync();
    }
  });
  return { button, panel };
}

// The notice element, or null when there is nothing to check.
export function factsNotice(record, { onGo, onDismiss, documentId = null, saveNote }) {
  const checks = checksFor(record, documentId);
  if (!checks.length) return null;
  const isLetter = Boolean(documentId && record.letter_document_id === documentId);
  const items = checks.map((check) => {
    const note = factNote(check, { save: saveNote, small: true });
    return h(
      'li',
      { class: 'tailor-facts-item' },
      h(
        'span',
        { class: 'tailor-facts-text' },
        h('span', { class: 'tailor-facts-fact', text: factLine(check) }),
        check.snippet ? h('span', { class: 'tailor-facts-snippet selectable', text: check.snippet }) : null
      ),
      h(
        'span',
        { class: 'tailor-facts-actions' },
        check.path // a recipient line left out has no place on the page
          ? h(
            'button',
            { type: 'button', class: 'btn btn-quiet ed-small tailor-facts-go', on: { click: () => onGo(check.path) } },
            h('span', { text: t('tailor.facts.go') })
          )
          : null,
        note ? note.button : null
      ),
      note ? note.panel : null
    );
  });
  const dismiss = h(
    'button',
    {
      type: 'button',
      class: 'icon-btn tailor-facts-dismiss',
      'aria-label': t('editor.notice.dismiss'),
      title: t('editor.notice.dismiss'),
      on: { click: () => onDismiss() },
    },
    icon('close')
  );
  return h(
    'div',
    { class: 'notice ed-notice tailor-facts', role: 'region', 'aria-label': t('tailor.facts.title') },
    h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
    h(
      'div',
      { class: 'ed-notice-body' },
      h('p', { class: 'ed-notice-text tailor-facts-title', text: t(isLetter ? 'tailor.facts.title_letter' : 'tailor.facts.title', { count: checks.length }) }),
      h('p', { class: 'tailor-facts-lead', text: t(isLetter ? 'tailor.facts.lead_letter' : 'tailor.facts.lead') }),
      h('ul', { class: 'tailor-facts-list' }, items)
    ),
    dismiss
  );
}

// Focus a field of the page by its data-path (ids, the same paths the truth check gives).
export function goToField(path) {
  const field = Array.from(document.querySelectorAll('.view-editor [data-path]')).find((el) => el.dataset.path === path);
  if (!field) return false;
  field.scrollIntoView({ block: 'center' });
  field.focus({ preventScroll: true });
  field.classList.add('tailor-flash');
  setTimeout(() => field.classList.remove('tailor-flash'), 1600);
  return true;
}

// s: the editor's session ({doc, notices}); redraw(): draws the notices again if still shown.
export function addTailoringNotice(s, redraw) {
  const documentId = s && s.doc && s.doc.id;
  if (!documentId) return;
  call('tailoring_for_document', documentId).then(
    (record) => {
      if (!record || s.notices.some((n) => n.kind === 'tailoring')) return;
      let entry = null;
      const element = factsNotice(record, {
        documentId,
        onGo: (path) => goToField(path),
        onDismiss: () => {
          s.notices = s.notices.filter((n) => n !== entry);
          redraw();
        },
      });
      if (!element) return;
      entry = { id: `tailoring-${record.id}`, kind: 'tailoring', element };
      s.notices.unshift(entry);
      redraw();
    },
    () => {} // not a tailored résumé, or it cannot be told now: no notice
  );
}
