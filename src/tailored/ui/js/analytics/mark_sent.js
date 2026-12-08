// "Mark as sent" outside Analytics: in the Résumé Editor's tool row and on the tailoring
// result. Both look up the application that uses the résumé (a tailoring makes one, as a
// draft). Without one, the editor offers "Record an application" with this résumé filled in.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { openApplicationForm } from './application_form.js';
import { longDate } from './calendar.js';

function presetFor(doc) {
  return {
    resume_document_id: doc.kind === 'resume' ? doc.id : '',
    letter_document_id: doc.kind === 'letter' ? doc.id : '', // from the Cover Letter Editor
    company: doc.company || '', role: doc.role || '', industry: doc.industry || '',
    language: doc.language === 'en' || doc.language === 'fr' ? doc.language : '',
  };
}

// The editor's tool: hidden until it knows the application of `doc` (a document summary).
// ctx.go(view) opens a view; ctx.notify(text) shows a message to the user. A failure to mark
// as sent is always said in plain words (here through ctx.notify, on the tailoring result in
// the bar's own line), never only in the console.
export function applicationTool(doc, ctx = {}) {
  const label = h('span', { class: 'ed-tool-label' });
  const glyph = h('span', { class: 'btn-glyph', 'aria-hidden': 'true' });
  const button = h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-sent', hidden: true }, glyph, label);
  let current = null;

  function paint() {
    const sent = current && current.status !== 'draft';
    const key = !current ? 'analytics.record' : sent ? 'analytics.editor.sent' : 'analytics.mark_sent';
    label.textContent = t(key);
    button.setAttribute('aria-label', t(key)); // its name when the tool row shows icons only
    glyph.replaceChildren(icon(sent ? 'check' : current ? 'upload' : 'plus'));
    button.title = sent ? t('analytics.sent_on', { date: longDate(current.sent_on) }) : t(key);
    button.classList.toggle('is-done', Boolean(sent));
    button.hidden = false;
  }

  async function load() {
    try {
      current = await call('application_for_document', doc.id);
      paint();
    } catch (exc) {
      button.hidden = true; // nothing to offer without the bridge
    }
  }

  button.addEventListener('click', async () => {
    if (!current) {
      openApplicationForm({ preset: presetFor(doc), onSaved: (saved) => { current = saved; paint(); } });
      return;
    }
    if (current.status !== 'draft') {
      if (ctx.go) ctx.go('analytics');
      return;
    }
    button.disabled = true;
    try {
      current = await call('application_set_status', current.id, 'sent');
    } catch (exc) {
      if (ctx.notify) ctx.notify(errorText(exc));
    }
    button.disabled = false;
    paint();
  });

  load();
  return button;
}

// The tailoring result's line: "When you have sent this résumé, mark it as sent" + the button,
// then "Sent on 8 December 2026". Empty until it knows the application.
export function sentBar(documentId) {
  const bar = h('div', { class: 'notice sent-bar', hidden: true, 'aria-live': 'polite' });
  let current = null;
  let failure = '';

  function paint() {
    if (!current) {
      bar.hidden = true;
      return;
    }
    if (current.status !== 'draft') {
      bar.replaceChildren(
        h('span', { class: 'sent-bar-icon', 'aria-hidden': 'true' }, icon('check')),
        h('p', { class: 'sent-bar-text', tabindex: '-1', text: t('analytics.sent_on', { date: longDate(current.sent_on) }) })
      );
    } else {
      const button = h('button', { type: 'button', class: 'btn' }, icon('upload'), h('span', { text: t('analytics.mark_sent') }));
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          current = await call('application_set_status', current.id, 'sent');
          failure = '';
          paint();
          bar.querySelector('.sent-bar-text').focus();
        } catch (exc) {
          button.disabled = false;
          failure = errorText(exc);
          paint();
        }
      });
      bar.replaceChildren(...[
        h('p', { class: 'sent-bar-text', tabindex: '-1', text: t('analytics.tailor.lead') }),
        failure ? h('p', { class: 'field-error sent-bar-error', role: 'alert', text: failure }) : null,
        button,
      ].filter(Boolean));
    }
    bar.hidden = false;
  }

  call('application_for_document', documentId).then((found) => {
    current = found;
    paint();
  }).catch(() => {});
  return bar;
}
