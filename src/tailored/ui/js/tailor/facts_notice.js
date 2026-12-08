// The Résumé Editor's notice for a tailored résumé: the facts the truth check could not find in
// the base résumé or the ticked notes, each with "Go to", above the page. Dismissible. A list,
// not underlines in the page (this version).
//
// addTailoringNotice(session, redraw): asks Python whether the open document is a tailoring
// result and, if it has facts to check, adds the notice to the editor's notices.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { t } from '../i18n.js';

function whereText(check) {
  if (check.where) return check.where;
  return check.path === 'header.title' ? t('tailor.where.headline') : '';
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
export function factsNotice(record, { onGo, onDismiss }) {
  const checks = record && Array.isArray(record.checks) ? record.checks : [];
  if (!checks.length) return null;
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
      h(
        'button',
        { type: 'button', class: 'btn btn-quiet ed-small tailor-facts-go', on: { click: () => onGo(check.path) } },
        h('span', { text: t('tailor.facts.go') })
      )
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
      h('p', { class: 'ed-notice-text tailor-facts-title', text: t('tailor.facts.title', { count: checks.length }) }),
      h('p', { class: 'tailor-facts-lead', text: t('tailor.facts.lead') }),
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
