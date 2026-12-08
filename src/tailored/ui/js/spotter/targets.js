// Job Spotter: "My targets", what the user wants. Target job titles, wanted and unwanted
// keywords, wanted places and places to avoid (one per line), the languages of the job, and the
// résumé the quick score compares with. "Fill from my résumé" proposes targets from that
// résumé (its headline, skills and keyword labels); nothing is saved until Save.

import { call } from '../bridge.js';
import { h } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { openModal } from '../analytics/application_form.js';
import { checkTargets, linesToList, TARGET_LISTS } from './spotter_logic.js';

// settings: {targets, resume_id}; resumes: [{id, title}]; onSaved({settings, offers}).
export function openTargets({ settings, resumes, onSaved }) {
  const modal = openModal(t('spotter.targets.title'));
  const targets = settings.targets || {};
  const error = h('p', { class: 'field-error', role: 'alert' });
  const status = h('p', { class: 'sp-hint', role: 'status' });

  const resume = h('select', { class: 'field', id: 'sp-t-resume' },
    h('option', { value: '', text: t('spotter.targets.no_resume') }),
    (resumes || []).map((doc) => h('option', { value: doc.id, text: doc.title || t('spotter.untitled'), props: { selected: doc.id === settings.resume_id } })));
  const fill = h('button', { type: 'button', class: 'btn', text: t('spotter.targets.fill'), props: { disabled: !(resumes || []).length } });

  const areas = {};
  const errors = {};
  const blocks = TARGET_LISTS.map((list) => {
    areas[list] = h('textarea', { class: 'field sp-t-list', id: `sp-t-${list}`, rows: '3', spellcheck: 'false',
      'aria-describedby': `sp-t-${list}-hint sp-t-${list}-error`, props: { value: (targets[list] || []).join('\n') } });
    errors[list] = h('p', { class: 'field-error', id: `sp-t-${list}-error`, role: 'alert' });
    return h('div', { class: 'sp-t-field' },
      h('label', { class: 'edit-label', for: `sp-t-${list}`, text: t(`spotter.targets.${list}`) }),
      h('p', { class: 'sp-hint', id: `sp-t-${list}-hint`, text: t(`spotter.targets.${list}_hint`) }),
      areas[list], errors[list]);
  });
  const languages = {};
  const languageBox = h('fieldset', { class: 'sp-t-languages' }, h('legend', { class: 'edit-label', text: t('spotter.targets.languages') }),
    ['en', 'fr'].map((code) => {
      languages[code] = h('input', { type: 'checkbox', id: `sp-t-lang-${code}`, props: { checked: (targets.languages || []).includes(code) } });
      return h('label', { class: 'sp-t-check', for: `sp-t-lang-${code}` }, languages[code], h('span', { text: t(`spotter.language.${code}`) }));
    }));

  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('spotter.cancel'), on: { click: () => modal.close() } });
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: t('spotter.targets.save') });

  function values() {
    const out = {};
    for (const list of TARGET_LISTS) out[list] = linesToList(areas[list].value);
    out.languages = ['en', 'fr'].filter((code) => languages[code].checked);
    return out;
  }

  fill.addEventListener('click', async () => {
    error.textContent = '';
    const id = resume.value || ((resumes || [])[0] || {}).id;
    if (!id) return;
    resume.value = id;
    fill.disabled = true;
    try {
      const proposed = await call('spotter_suggest_targets', id);
      for (const list of TARGET_LISTS) {
        const merged = linesToList([areas[list].value].concat(proposed[list] || []).join('\n'));
        areas[list].value = merged.join('\n');
      }
      for (const code of proposed.languages || []) if (languages[code]) languages[code].checked = true;
      status.textContent = t('spotter.targets.filled');
    } catch (exc) {
      error.textContent = errorText(exc);
    } finally {
      fill.disabled = false;
    }
  });

  const form = h('form', { class: 'sp-targets', novalidate: true },
    h('p', { class: 'dialog-lead', text: t('spotter.targets.lead') }),
    h('div', { class: 'sp-t-resume' },
      h('label', { class: 'edit-label', for: 'sp-t-resume', text: t('spotter.targets.resume') }),
      h('div', { class: 'sp-t-resume-row' }, resume, fill),
      status),
    h('div', { class: 'sp-t-grid' }, blocks),
    languageBox,
    error,
    h('footer', { class: 'dialog-actions' }, cancel, save));

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    error.textContent = '';
    for (const list of TARGET_LISTS) errors[list].textContent = '';
    const chosen = values();
    const problems = checkTargets(chosen);
    if (problems.length) {
      for (const p of problems) errors[p.list].textContent = t(p.key);
      areas[problems[0].list].focus();
      return;
    }
    save.disabled = true;
    try {
      const saved = await call('spotter_set_targets', chosen, resume.value || null);
      modal.close();
      onSaved(saved);
    } catch (exc) {
      save.disabled = false;
      error.textContent = errorText(exc);
    }
  });

  modal.body.replaceChildren(form);
  return modal;
}
