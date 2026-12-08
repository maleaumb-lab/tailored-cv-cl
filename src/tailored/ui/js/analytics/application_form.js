// "Record an application" (and editing one): a small modal form. One application is one job:
// the résumé and the letter sent for it count once. Company, job title and industry suggest the
// profile's earlier values (a <datalist>). Problems are said in plain words under each field,
// before anything is sent to Python, and again if Python refuses a field.

import { call } from '../bridge.js';
import { h, icon, keepTabInside } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { groupedOptions } from '../doc_folders.js'; // long lists: grouped by industry

const MAX_TEXT = 120;
export const STATUSES = ['draft', 'sent', 'reply', 'interview', 'offer', 'rejected'];

const pad = (n) => String(n).padStart(2, '0');
export function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
const isDay = (text) => /^\d{4}-\d{2}-\d{2}$/.test(text) && new Date(`${text}T00:00:00Z`).toISOString().slice(0, 10) === text;

// { field: message key } for what cannot be saved; {} when the fields are fine.
export function checkFields(values, today = todayIso()) {
  const errors = {};
  const text = (key) => String(values[key] || '').trim();
  for (const key of ['company', 'role', 'industry']) {
    if (Array.from(text(key)).length > MAX_TEXT) errors[key] = 'analytics.form.error.too_long';
  }
  if (!text('company') && !text('role') && !errors.company) errors.company = 'analytics.form.error.company';
  if (values.status !== 'draft') {
    const day = text('sent_on');
    if (!day || !isDay(day)) errors.sent_on = 'analytics.form.error.sent_on';
    else if (day > today) errors.sent_on = 'analytics.form.error.future';
  }
  return errors;
}

// A modal in the style of the app's dialogs. Returns { body, close }.
export function openModal(title, onClose) {
  const appRoot = document.getElementById('app');
  const returnFocus = document.activeElement;
  const heading = h('h2', { class: 'dialog-title', id: 'app-form-title', tabindex: '-1', text: title });
  const closeButton = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('data.close'), title: t('data.close') }, icon('close'));
  const body = h('div', { class: 'dialog-body' });
  const card = h('div', { class: 'dialog app-form-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'app-form-title' },
    h('header', { class: 'dialog-head' }, heading, closeButton), body);
  const backdrop = h('div', { class: 'dialog-backdrop' }, card);
  function close() {
    if (!backdrop.isConnected) return;
    backdrop.remove();
    if (appRoot) {
      appRoot.inert = false;
      appRoot.removeAttribute('aria-hidden');
    }
    if (returnFocus && returnFocus.isConnected && returnFocus.focus) returnFocus.focus({ preventScroll: true });
    if (onClose) onClose();
  }
  closeButton.addEventListener('click', close);
  backdrop.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      return;
    }
    keepTabInside(card, event);
  });
  if (appRoot) {
    appRoot.inert = true;
    appRoot.setAttribute('aria-hidden', 'true');
  }
  document.body.append(backdrop);
  heading.focus({ preventScroll: true });
  return { body, close };
}

function fieldBox(id, labelKey, control, wide = false) {
  const error = h('p', { class: 'field-error', id: `${id}-error`, role: 'alert' });
  control.id = id;
  control.setAttribute('aria-describedby', `${id}-error`);
  return { box: h('div', { class: wide ? 'app-field is-wide' : 'app-field' }, h('label', { class: 'app-label', for: id, text: t(labelKey) }), control, error), error, control };
}

function datalist(id, values) {
  return h('datalist', { id }, (values || []).map((value) => h('option', { value })));
}

function select(options, value) {
  const el = h('select', { class: 'field app-select' }, options.map(([v, label]) => h('option', { value: v, text: label })));
  el.value = value;
  return el;
}

// application: the one to edit, or null to record a new one. preset: fields for a new one
// (for example the résumé open in the editor). onSaved(application) after a successful save.
export async function openApplicationForm({ application = null, preset = {}, onSaved = null } = {}) {
  const modal = openModal(t(application ? 'analytics.form.title_edit' : 'analytics.form.title_new'));
  modal.body.replaceChildren(h('div', { class: 'dialog-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  let found;
  try {
    const [suggestions, resumes, letters] = await Promise.all([
      call('application_suggestions'), call('documents_list', 'resume'), call('documents_list', 'letter'),
    ]);
    found = { suggestions, resumes, letters };
  } catch (exc) {
    modal.body.replaceChildren(h('p', { class: 'field-error', role: 'alert', text: errorText(exc) }));
    return;
  }
  const start = application
    ? {
      company: application.company || '', role: application.role || '', industry: application.industry || '',
      language: application.language || '', status: application.status, sent_on: application.sent_on || todayIso(),
      resume_document_id: application.resume ? application.resume.id : '', letter_document_id: application.letter ? application.letter.id : '',
    }
    : { company: '', role: '', industry: '', language: '', status: 'sent', sent_on: todayIso(), resume_document_id: '', letter_document_id: '', ...preset };

  const text = (value, list) => h('input', { class: 'field', type: 'text', maxlength: String(MAX_TEXT), autocomplete: 'off', list, props: { value } });
  // The résumés or letters, grouped by industry ("Company — Role · EN"), after "None".
  const docSelect = (docs, noneKey, current) => {
    const el = h('select', { class: 'field app-select' }, h('option', { value: '', text: t(noneKey) }), groupedOptions(docs, current));
    if (current && !docs.some((d) => d.id === current)) el.append(h('option', { value: current, text: t('analytics.table.removed') }));
    el.value = current;
    return el;
  };

  const company = fieldBox('app-company', 'analytics.form.company', text(start.company, 'app-companies'));
  const role = fieldBox('app-role', 'analytics.form.role', text(start.role, 'app-roles'));
  const industry = fieldBox('app-industry', 'analytics.form.industry', text(start.industry, 'app-industries'));
  const lang = fieldBox('app-language', 'analytics.form.language', select([
    ['', t('analytics.form.language_unset')], ['en', t('analytics.languages.en')], ['fr', t('analytics.languages.fr')],
  ], start.language));
  const resume = fieldBox('app-resume', 'analytics.form.resume', docSelect(found.resumes, 'analytics.form.none', start.resume_document_id));
  const letterSelect = docSelect(found.letters, found.letters.length ? 'analytics.form.none' : 'analytics.form.no_letters', start.letter_document_id);
  if (!found.letters.length && !start.letter_document_id) letterSelect.disabled = true;
  const letter = fieldBox('app-letter', 'analytics.form.letter', letterSelect);
  const status = fieldBox('app-status', 'analytics.form.status', select(STATUSES.map((s) => [s, t(`analytics.status.${s}`)]), start.status));
  const sentInput = h('input', { class: 'field', type: 'date', max: todayIso(), placeholder: t('analytics.form.date_placeholder'), props: { value: start.sent_on } });
  const sentOn = fieldBox('app-sent-on', 'analytics.form.sent_on', sentInput);
  const syncDate = () => {
    sentInput.disabled = status.control.value === 'draft';
  };
  status.control.addEventListener('change', syncDate);
  syncDate();

  const boxes = { company, role, industry, language: lang, resume_document_id: resume, letter_document_id: letter, status, sent_on: sentOn };
  const formError = h('p', { class: 'field-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel'), on: { click: () => modal.close() } });
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: t('analytics.form.save') });
  const form = h(
    'form',
    { class: 'app-form', novalidate: true },
    h('p', { class: 'dialog-lead', text: t('analytics.form.lead') }),
    h('div', { class: 'app-grid' }, company.box, role.box, industry.box, lang.box, resume.box, letter.box, status.box, sentOn.box),
    h('p', { class: 'app-hint', text: t('analytics.form.hint') }),
    datalist('app-companies', found.suggestions.companies),
    datalist('app-roles', found.suggestions.roles),
    datalist('app-industries', found.suggestions.industries),
    formError,
    h('footer', { class: 'dialog-actions' }, cancel, save)
  );

  function show(errors) {
    let first = null;
    for (const [key, box] of Object.entries(boxes)) {
      const message = errors[key] ? t(errors[key]) : '';
      box.error.textContent = message;
      if (message) box.control.setAttribute('aria-invalid', 'true');
      else box.control.removeAttribute('aria-invalid');
      if (message && !first) first = box.control;
    }
    if (first) first.focus();
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    formError.textContent = '';
    const values = {
      company: company.control.value, role: role.control.value, industry: industry.control.value,
      language: lang.control.value, status: status.control.value,
      sent_on: status.control.value === 'draft' ? '' : sentInput.value.trim(),
      resume_document_id: resume.control.value, letter_document_id: letter.control.value,
    };
    const errors = checkFields(values);
    show(errors);
    if (Object.keys(errors).length) return;
    save.disabled = true;
    try {
      const saved = application
        ? await call('application_update', application.id, values)
        : await call('application_create', values);
      modal.close();
      if (onSaved) onSaved(saved);
    } catch (exc) {
      save.disabled = false;
      const field = exc && exc.data && exc.data.field;
      if (exc && exc.code === 'invalid' && field && boxes[field]) {
        const key = field === 'sent_on' ? 'analytics.form.error.sent_on'
          : field.endsWith('_document_id') ? 'analytics.form.error.document'
          : field === 'company' ? 'analytics.form.error.company' : 'analytics.form.error.too_long';
        show({ [field]: key });
      } else {
        formError.textContent = errorText(exc);
      }
    }
  });

  modal.body.replaceChildren(form);
  company.control.focus();
}

// "Delete this application?" and the like: Cancel / a red confirm button; a refusal is shown.
export function confirmModal({ title, text, confirmLabel, onConfirm }) {
  const modal = openModal(title);
  const error = h('p', { class: 'field-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel'), on: { click: () => modal.close() } });
  const confirm = h('button', { type: 'button', class: 'btn btn-danger', text: confirmLabel });
  confirm.addEventListener('click', async () => {
    confirm.disabled = true;
    try {
      await onConfirm();
      modal.close();
    } catch (exc) {
      confirm.disabled = false;
      error.textContent = errorText(exc);
    }
  });
  modal.body.replaceChildren(h('p', { class: 'dialog-lead', text }), error, h('footer', { class: 'dialog-actions' }, cancel, confirm));
  cancel.focus();
}
