// The Résumé Editor's notice for a tailored résumé: the facts the truth check could not find in
// the base résumé or the ticked notes, each with "Go to", above the page. Dismissible. A list,
// not underlines in the page (this version). The Cover Letter Editor shows the same notice for
// a letter written for a job ad, with the letter's facts to check.
//
// addTailoringNotice(session, redraw): asks Python whether the open document is a tailoring
// result and, if it has facts to check, adds the notice to the editor's notices.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { t } from '../i18n.js';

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

// The notice element, or null when there is nothing to check.
export function factsNotice(record, { onGo, onDismiss, documentId = null }) {
  const checks = checksFor(record, documentId);
  if (!checks.length) return null;
  const isLetter = Boolean(documentId && record.letter_document_id === documentId);
  const items = checks.map((check) =>
    h(
      'li',
      { class: 'tailor-facts-item' },
      h(
        'span',
        { class: 'tailor-facts-text' },
        h('span', { class: 'tailor-facts-fact', text: factLine(check) }),
        check.snippet ? h('span', { class: 'tailor-facts-snippet selectable', text: check.snippet }) : null
      ),
      check.path // a recipient line left out has no place on the page
        ? h(
          'button',
          { type: 'button', class: 'btn btn-quiet ed-small tailor-facts-go', on: { click: () => onGo(check.path) } },
          h('span', { text: t('tailor.facts.go') })
        )
        : null
    )
  );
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
