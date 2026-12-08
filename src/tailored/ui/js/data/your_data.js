// Your Data (it replaces History; the route key stays "history"). Four tabs:
// Résumés by industry, Production history, App log, and Your data: the notes about the user's
// life, one Markdown file per topic, kept by Python. Every text from the user or a file goes in
// through textContent (md_view.js); nothing here builds markup from strings.

import { call } from '../bridge.js';
import { h, icon, keepTabInside } from '../dom.js';
import { errorText, formatNumber, language, relativeTime, t } from '../i18n.js';
import { openAiPanel } from '../ai_panel.js';
import { renderNoteText } from './md_view.js';
import { renderReview } from './notes_review.js';

const TABS = ['industry', 'production', 'log', 'notes'];
const KINDS = [
  'profile_opened', 'document_created', 'document_saved', 'document_exported', 'document_deleted',
  'ai_request', 'notes_added', 'notes_captured', 'data_exported', 'data_imported',
  'source_added', 'source_deleted',
  'job_ad_added', 'resume_tailored', // Tailor a résumé to a job ad
  'application_recorded', 'application_status', // Analytics
  'letter_tailored', // Write a cover letter for a job ad
  'offers_added', 'offer_stage', // Job Spotter
];
const CATEGORIES = ['generic', 'specific', 'industry'];
const STATUS_KEYS = ['draft', 'sent', 'reply', 'interview', 'offer', 'rejected']; // Analytics
const SPOTTER_STAGES = ['new', 'shortlisted', 'applied', 'interview', 'offer', 'rejected', 'archived']; // Job Spotter
const MAX_INPUT = 30000;
const LIST_PAGE = 50; // rows per page in the client-side lists
const WARNINGS_SHOWN = 8;

// What the view remembers while the app runs (not saved), for one profile at a time.
const FRESH = { topic: null, notice: null, logKind: '', logPage: 1, productionPage: 0, topicPage: 0, focus: null };
const memory = { profileId: null, tab: 'industry', ...FRESH };

// ---------- small helpers ----------

function parseDate(iso) {
  const text = String(iso || '');
  const day = text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (day) return new Date(Number(day[1]), Number(day[2]) - 1, Number(day[3])); // a calendar day, local
  return new Date(text.replace(/(\.\d{3})\d+/, '$1')); // Python writes microseconds
}

function formatDate(iso, withTime = false) {
  const date = parseDate(iso);
  if (!isFinite(date.getTime())) return '';
  const options = { year: 'numeric', month: 'short', day: 'numeric' };
  if (withTime) Object.assign(options, { hour: '2-digit', minute: '2-digit' });
  try {
    return new Intl.DateTimeFormat(language(), options).format(date);
  } catch (ignored) {
    return date.toISOString().slice(0, 10);
  }
}

function count(n, key) {
  return t(n === 1 ? `${key}_one` : `${key}_many`, { count: formatNumber(n) });
}

// replaceChildren would turn a null into the text "null": the parts left out are dropped.
function fill(el, ...nodes) {
  el.replaceChildren(...nodes.flat().filter((node) => node !== null && node !== undefined && node !== false));
}

function loading() {
  return h('div', { class: 'data-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' }));
}

function emptyState(sentence, actionLabel, onAction, ...extra) {
  return h(
    'div',
    { class: 'card data-empty' },
    h('span', { class: 'placeholder-icon', 'aria-hidden': 'true' }, icon('layers')),
    h('p', { class: 'data-empty-text', text: sentence }),
    h(
      'div',
      { class: 'data-empty-actions' },
      h('button', { type: 'button', class: 'btn btn-primary', text: actionLabel, on: { click: onAction } }),
      ...extra
    )
  );
}

function problemBox(exc, retry) {
  return h(
    'div',
    { class: 'notice is-error', role: 'alert' },
    h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
    h('div', { class: 'data-notice-body' }, h('p', { text: errorText(exc) })),
    retry ? h('button', { type: 'button', class: 'btn', text: t('data.retry'), on: { click: retry } }) : null
  );
}

// "Previous · 1 to 50 of 120 · Next"; onPage(n) with n counted from 0.
function pager(page, pages, label, onPage) {
  if (pages <= 1) return null;
  const prev = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.pager.previous'), props: { disabled: page <= 0 } });
  const next = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.pager.next'), props: { disabled: page >= pages - 1 } });
  prev.addEventListener('click', () => onPage(page - 1));
  next.addEventListener('click', () => onPage(page + 1));
  return h('nav', { class: 'pager', 'aria-label': t('data.pager.label') }, prev, h('span', { class: 'pager-label', text: label }), next);
}

function rangeLabel(page, size, total) {
  return t('data.review.range', {
    first: formatNumber(page * size + 1),
    last: formatNumber(Math.min(total, (page + 1) * size)),
    count: formatNumber(total),
  });
}

// ---------- dialogs ----------

// A modal in the style of the AI panel. Returns { card, setBody(...nodes), close(), onClose }.
function openDialog({ title, wide = false, canEscape = () => true }) {
  const appRoot = document.getElementById('app');
  const returnFocus = document.activeElement;
  const heading = h('h2', { class: 'dialog-title', id: 'data-dialog-title', tabindex: '-1', text: title });
  const closeButton = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('data.close'), title: t('data.close') }, icon('close'));
  const body = h('div', { class: 'dialog-body' });
  const card = h(
    'div',
    { class: wide ? 'dialog data-dialog is-wide' : 'dialog data-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'data-dialog-title' },
    h('header', { class: 'dialog-head' }, heading, closeButton),
    body
  );
  const backdrop = h('div', { class: 'dialog-backdrop' }, card);
  const api = {
    card,
    onClose: null,
    setBody(...nodes) {
      fill(body, ...nodes);
      body.scrollTop = 0;
    },
    setTitle(text) {
      heading.textContent = text;
    },
    hold() {
      // The AI panel lifts the app's inert state when it closes: this dialog keeps it.
      if (appRoot) {
        appRoot.inert = true;
        appRoot.setAttribute('aria-hidden', 'true');
      }
    },
    close() {
      if (!backdrop.isConnected) return;
      backdrop.remove();
      if (appRoot) {
        appRoot.inert = false;
        appRoot.removeAttribute('aria-hidden');
      }
      if (returnFocus && returnFocus.isConnected && returnFocus.focus) returnFocus.focus({ preventScroll: true });
      if (api.onClose) api.onClose();
    },
  };
  closeButton.addEventListener('click', api.close);
  backdrop.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (canEscape()) {
        event.preventDefault();
        api.close();
      }
      return;
    }
    keepTabInside(card, event);
  });
  api.hold();
  document.body.append(backdrop);
  heading.focus({ preventScroll: true });
  return api;
}

function confirmDialog({ title, text, confirmLabel, onConfirm }) {
  const dialog = openDialog({ title });
  const error = h('p', { class: 'field-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel'), on: { click: () => dialog.close() } });
  const confirm = h('button', { type: 'button', class: 'btn btn-danger', text: confirmLabel });
  confirm.addEventListener('click', async () => {
    confirm.disabled = true;
    try {
      await onConfirm();
      dialog.close();
    } catch (exc) {
      confirm.disabled = false;
      error.textContent = errorText(exc);
    }
  });
  dialog.setBody(h('p', { class: 'dialog-lead', text }), error, h('footer', { class: 'dialog-actions' }, cancel, confirm));
  cancel.focus();
}

// ---------- the view ----------

// ctx: { state, go(view, params) }
export function renderYourData(ctx) {
  let generation = 0;
  const profileId = ctx.state.active ? ctx.state.active.id : null;
  if (profileId !== memory.profileId) {
    // Another profile: nothing of the previous one (a message, an open topic, a page) carries over.
    Object.assign(memory, FRESH, { profileId });
  }
  const panel = h('div', { class: 'data-panel', role: 'tabpanel', id: 'data-panel' });
  const buttons = TABS.map((key) =>
    h('button', {
      type: 'button',
      role: 'tab',
      class: 'data-tab',
      id: `data-tab-${key}`,
      'aria-controls': 'data-panel',
      text: t(`data.tab.${key}`),
      on: { click: () => select(key) },
    })
  );
  const tablist = h('div', { class: 'data-tabs', role: 'tablist', 'aria-label': t('data.tabs_label') }, buttons);
  tablist.addEventListener('keydown', (event) => {
    const index = TABS.indexOf(memory.tab);
    const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 };
    if (!(event.key in moves)) return;
    event.preventDefault();
    const target = (moves[event.key] + TABS.length) % TABS.length;
    select(TABS[target]);
    buttons[target].focus();
  });

  function select(key) {
    if (key !== memory.tab) {
      memory.notice = null;
      memory.topic = null;
    }
    memory.tab = key;
    buttons.forEach((button, i) => {
      const on = TABS[i] === key;
      button.setAttribute('aria-selected', String(on));
      button.tabIndex = on ? 0 : -1;
    });
    panel.setAttribute('aria-labelledby', `data-tab-${key}`);
    load();
  }

  function load() {
    generation += 1;
    const mine = generation;
    fill(panel, loading());
    const args = { panel, ctx, live: () => mine === generation, reload: load };
    RENDERERS[memory.tab](args).catch((exc) => {
      console.error('your data', exc);
      if (args.live()) fill(panel, problemBox(exc, load));
    });
  }

  const section = h(
    'section',
    { class: 'view view-data' },
    h(
      'header',
      { class: 'view-head' },
      h('h1', { class: 'view-title', tabindex: '-1', text: t('nav.history') }),
      h('p', { class: 'view-subtitle', text: t('data.subtitle') })
    ),
    tablist,
    panel
  );
  select(memory.tab);
  return section;
}

// Puts the focus back on an element of the new render, if one was asked for.
function restoreFocus(panel) {
  if (!memory.focus) return;
  const target = panel.querySelector(memory.focus);
  memory.focus = null;
  if (target) target.focus({ preventScroll: false });
}

// ---------- tab 1: résumés by industry ----------

function categoryLabel(category) {
  return category ? t(`data.category.${category}`) : '';
}

async function industryTab({ panel, ctx, live, reload }) {
  const groups = await call('documents_by_industry');
  if (!live()) return;
  if (!groups.length) {
    fill(panel, emptyState(t('data.industry.empty'), t('data.open_editor_view'), () => ctx.go('resume_editor')));
    return;
  }
  const industries = groups.filter((g) => g.industry).map((g) => g.industry);
  fill(panel,
    h('p', { class: 'data-intro', text: t('data.industry.intro') }),
    h('datalist', { id: 'data-industries' }, industries.map((name) => h('option', { value: name }))),
    ...groups.map((group) =>
      h(
        'section',
        { class: 'data-group' },
        h(
          'h2',
          { class: 'data-group-title' },
          h('span', { text: group.industry || t('data.industry.none') }),
          h('span', { class: 'data-group-count', text: count(group.documents.length, 'data.count.resume') })
        ),
        h('ul', { class: 'card doc-list' }, group.documents.map((doc) => documentRow(doc, ctx, reload)))
      )
    )
  );
  restoreFocus(panel);
}

function documentRow(doc, ctx, reload) {
  const meta = [
    categoryLabel(doc.category),
    doc.company,
    doc.role,
    t(`data.language.${doc.language}`),
    t('data.industry.saved', { when: relativeTime(doc.updated_at) }),
  ].filter(Boolean);
  const row = h('li', { class: 'doc-row', dataset: { id: doc.id } });
  const edit = h(
    'button',
    { type: 'button', class: 'btn btn-quiet doc-edit', 'aria-label': t('data.industry.edit_label', { title: doc.title }) },
    icon('pencil'),
    h('span', { text: t('data.industry.edit') })
  );
  const open = h(
    'button',
    {
      type: 'button',
      class: 'btn',
      'aria-label': t('data.industry.open_label', { title: doc.title }),
      on: { click: () => ctx.go('resume_editor', { documentId: doc.id }) },
    },
    h('span', { text: t('data.industry.open') })
  );
  const summary = h(
    'div',
    { class: 'doc-summary' },
    h('div', { class: 'doc-main' }, h('p', { class: 'doc-title', text: doc.title }), h('p', { class: 'doc-meta', text: meta.join(' · ') })),
    h('div', { class: 'doc-actions' }, edit, open)
  );
  edit.addEventListener('click', () => {
    row.classList.add('is-editing');
    row.replaceChildren(metaForm(doc, row, summary, reload));
    row.querySelector('select').focus();
  });
  row.append(summary);
  return row;
}

function metaForm(doc, row, summary, reload) {
  const id = (name) => `meta-${name}-${doc.id}`;
  const category = h(
    'select',
    { class: 'field', id: id('category') },
    h('option', { value: '', text: t('data.category.none') }),
    CATEGORIES.map((c) => h('option', { value: c, text: t(`data.category.${c}`) }))
  );
  category.value = doc.category || '';
  const input = (name, list) =>
    h('input', { class: 'field', id: id(name), maxlength: '120', autocomplete: 'off', list, props: { value: doc[name] || '' } });
  const fields = { company: input('company'), role: input('role'), industry: input('industry', 'data-industries') };
  const field = (name, control) =>
    h('div', { class: 'meta-field' }, h('label', { class: 'meta-label', for: id(name), text: t(`data.meta.${name}`) }), control);
  const error = h('p', { class: 'field-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel') });
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: t('data.save') });
  const form = h(
    'form',
    { class: 'meta-form', novalidate: true, 'aria-label': t('data.industry.edit_label', { title: doc.title }) },
    h('p', { class: 'doc-title', text: doc.title }),
    h(
      'div',
      { class: 'meta-grid' },
      field('category', category),
      field('company', fields.company),
      field('role', fields.role),
      field('industry', fields.industry)
    ),
    error,
    h('div', { class: 'meta-actions' }, cancel, save)
  );
  function back() {
    row.classList.remove('is-editing');
    row.replaceChildren(summary);
    summary.querySelector('.doc-edit').focus();
  }
  cancel.addEventListener('click', back);
  form.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      back();
    }
  });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    save.disabled = true;
    error.textContent = '';
    try {
      await call('document_set_meta', doc.id, {
        category: category.value,
        company: fields.company.value,
        role: fields.role.value,
        industry: fields.industry.value,
      });
    } catch (exc) {
      save.disabled = false;
      error.textContent = errorText(exc);
      return;
    }
    memory.focus = `.doc-row[data-id="${doc.id}"] .doc-edit`;
    reload(); // the résumé may move to another group
  });
  return form;
}

// ---------- tab 2: production history ----------

async function productionTab({ panel, ctx, live, reload }) {
  const rows = await call('activity_production');
  if (!live()) return;
  if (!rows.length) {
    fill(panel, emptyState(t('data.production.empty'), t('data.open_editor_view'), () => ctx.go('resume_editor')));
    return;
  }
  const pages = Math.ceil(rows.length / LIST_PAGE);
  const page = Math.min(memory.productionPage, pages - 1);
  const shown = rows.slice(page * LIST_PAGE, (page + 1) * LIST_PAGE);
  const head = h(
    'tr',
    {},
    ['document', 'created', 'saves', 'exports'].map((key) => h('th', { scope: 'col', class: `col-${key}`, text: t(`data.production.${key}`) }))
  );
  fill(panel,
    h('p', { class: 'data-intro', text: t('data.production.intro') }),
    h(
      'div',
      { class: 'card data-table-wrap' },
      h('table', { class: 'data-table' }, h('thead', {}, head), h('tbody', {}, shown.map(productionRow)))
    ),
    pager(page, pages, rangeLabel(page, LIST_PAGE, rows.length), (n) => {
      memory.productionPage = n;
      reload();
    })
  );
}

function productionRow(doc) {
  const exports = doc.exports.length
    ? h('ul', { class: 'export-list' }, doc.exports.map(exportItem))
    : h('span', { class: 'data-muted', text: t('data.production.no_exports') });
  return h(
    'tr',
    {},
    h(
      'td',
      { class: 'col-document' },
      h('p', { class: 'doc-title', text: doc.title }),
      h('p', { class: 'doc-meta', text: [t(`data.kind.${doc.kind}`), t(`data.language.${doc.language}`)].join(' · ') })
    ),
    h('td', { class: 'col-created', text: formatDate(doc.created_at) }),
    h('td', { class: 'col-saves', text: formatNumber(doc.saves) }),
    h('td', { class: 'col-exports' }, exports)
  );
}

function exportItem(item) {
  const note = h('span', { class: 'field-error', role: 'alert' });
  const parts = [
    h('span', { class: 'export-date', text: formatDate(item.date, true) }),
    h('span', { class: 'export-file selectable', text: item.file }),
  ];
  if (item.exists) {
    const reveal = h(
      'button',
      { type: 'button', class: 'btn btn-quiet btn-small', 'aria-label': t('data.production.reveal_label', { file: item.file }) },
      icon('folder'),
      h('span', { text: t('data.production.reveal') })
    );
    reveal.addEventListener('click', async () => {
      note.textContent = '';
      try {
        await call('activity_reveal', item.id);
      } catch (exc) {
        note.textContent = errorText(exc);
      }
    });
    parts.push(reveal);
  } else {
    parts.push(h('span', { class: 'data-muted', text: t('data.production.missing') }));
  }
  return h('li', { class: 'export-item' }, ...parts, note);
}

// ---------- tab 3: app log ----------

function taskLabel(task) {
  const known = ['ping', 'label_notes', 'tailor_resume', 'tailor_letter', 'tailor_both', 'score_offers'];
  return known.includes(task) ? t(`ai.task.${task}`) : t('ai.task.other');
}

function eventText(event) {
  const d = event.data || {};
  const n = (value) => formatNumber(Number(value) || 0);
  switch (event.kind) {
    case 'document_created':
    case 'document_saved':
    case 'document_deleted':
      return t(`data.log.${event.kind}`, { title: d.title || t('data.log.untitled') });
    case 'document_exported':
      return t('data.log.document_exported', { file: d.file || '' });
    case 'ai_request':
      return t('data.log.ai_request', { task: taskLabel(d.task) });
    case 'notes_added':
      return t('data.log.notes_added', { added: n(d.added), skipped: n(d.skipped) });
    case 'notes_captured':
      return t('data.log.notes_captured', { source: d.source ? t(`data.source.${d.source}`) : '' });
    case 'data_exported': // events from before cover letters have no "letters"
      return t(typeof d.letters === 'number' ? 'data.log.data_exported_letters' : 'data.log.data_exported', {
        file: d.file || '',
        notes: count(Number(d.notes) || 0, 'data.count.note'),
        documents: count(Number(d.documents) || 0, 'data.count.resume'),
        letters: count(Number(d.letters) || 0, 'data.count.letter'),
      });
    case 'source_added':
    case 'source_deleted':
      return t(`data.log.${event.kind}`, {
        file: d.file || '',
        kind: t(d.kind === 'letter' ? 'data.log.source_kind.letter' : 'data.log.source_kind.resume'),
      });
    case 'data_imported':
      return t(typeof d.letters_added === 'number' ? 'data.log.data_imported_letters' : 'data.log.data_imported', {
        file: d.file || '',
        notes: count(Number(d.notes_added) || 0, 'data.count.note'),
        documents: count(Number(d.documents_added) || 0, 'data.count.resume'),
        letters: count(Number(d.letters_added) || 0, 'data.count.letter'),
      });
    // Tailor a résumé to a job ad
    case 'job_ad_added':
      return t('data.log.job_ad_added', {
        name: [d.company, d.role].filter(Boolean).join(' · ') || d.file || t('data.log.job_ad_unnamed'),
      });
    case 'resume_tailored':
    case 'letter_tailored': // Write a cover letter for a job ad
      return t(`data.log.${event.kind}`, { title: d.title || t('data.log.untitled') });
    // Analytics
    case 'application_recorded':
    case 'application_status':
      return t(`data.log.${event.kind}`, {
        name: [d.company, d.role].filter(Boolean).join(' · ') || t('data.log.application_unnamed'),
        status: STATUS_KEYS.includes(d.status) ? t(`analytics.status.${d.status}`) : '',
      });
    // Job Spotter
    case 'offers_added':
      return t(d.file ? 'data.log.offers_added_file' : 'data.log.offers_added', {
        count: n(d.count), duplicates: n(d.duplicates), file: d.file || '',
      });
    case 'offer_stage':
      return t('data.log.offer_stage', {
        name: [d.company, d.title].filter(Boolean).join(' · ') || t('spotter.untitled'),
        stage: SPOTTER_STAGES.includes(d.stage) ? t(`spotter.stage.${d.stage}`) : '',
      });
    default:
      return t('data.log.profile_opened');
  }
}

async function logTab({ panel, live, reload }) {
  const data = await call('activity_list', memory.logKind || null, memory.logPage);
  if (!live()) return;
  if (data.page > data.pages) {
    memory.logPage = data.pages;
    reload();
    return;
  }
  const filter = h(
    'select',
    { class: 'field log-filter', id: 'log-filter' },
    h('option', { value: '', text: t('data.log.all') }),
    KINDS.map((kind) => h('option', { value: kind, text: t(`data.kind_filter.${kind}`) }))
  );
  filter.value = memory.logKind;
  filter.addEventListener('change', () => {
    memory.logKind = filter.value;
    memory.logPage = 1;
    memory.focus = '#log-filter';
    reload();
  });
  const bar = h(
    'div',
    { class: 'data-toolbar is-quiet' },
    h('label', { class: 'log-filter-label', for: 'log-filter', text: t('data.log.show') }),
    filter,
    h('span', { class: 'data-muted log-total', text: count(data.total, 'data.count.event') })
  );
  if (!data.events.length) {
    const showAll = () => {
      memory.logKind = '';
      memory.logPage = 1;
      reload();
    };
    fill(panel,
      bar,
      memory.logKind
        ? emptyState(t('data.log.empty_filtered'), t('data.log.show_all'), showAll)
        : emptyState(t('data.log.empty'), t('data.retry'), reload)
    );
    restoreFocus(panel);
    return;
  }
  const rows = data.events.map((event) =>
    h(
      'tr',
      {},
      h('td', { class: 'col-when', text: formatDate(event.created_at, true) }),
      h('td', { class: 'col-what', text: eventText(event) })
    )
  );
  fill(panel,
    bar,
    h(
      'div',
      { class: 'card data-table-wrap' },
      h(
        'table',
        { class: 'data-table log-table' },
        h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'col-when', text: t('data.log.when') }), h('th', { scope: 'col', text: t('data.log.what') }))),
        h('tbody', {}, rows)
      )
    ),
    pager(data.page - 1, data.pages, t('data.log.page', { page: formatNumber(data.page), pages: formatNumber(data.pages) }), (n) => {
      memory.logPage = n + 1;
      reload();
    })
  );
  restoreFocus(panel);
}

// ---------- tab 4: your data (notes) ----------

function noticeBox(reload) {
  const notice = memory.notice;
  if (!notice) return h('div', { class: 'data-status', role: 'status' });
  const dismiss = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('data.close'), title: t('data.close') }, icon('close'));
  dismiss.addEventListener('click', () => {
    memory.notice = null;
    reload();
  });
  return h(
    'div',
    { class: 'data-status', role: notice.kind === 'error' ? 'alert' : 'status' },
    h(
      'div',
      { class: notice.kind === 'error' ? 'notice is-error' : 'notice is-done' },
      h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon(notice.kind === 'error' ? 'alert' : 'check')),
      h(
        'div',
        { class: 'data-notice-body' },
        h('p', { class: 'data-notice-title', text: notice.title }),
        notice.lines && notice.lines.length ? h('ul', { class: 'data-notice-list selectable' }, notice.lines.map((line) => h('li', { text: line }))) : null
      ),
      dismiss
    )
  );
}

async function download(reload) {
  try {
    const done = await call('data_export');
    memory.notice = {
      kind: 'ok',
      title: t('data.download.done', { file: done.file }),
      lines: [t('data.download.contents', {
        notes: count(done.notes, 'data.count.note'),
        documents: count(done.documents, 'data.count.resume'),
        letters: count(Number(done.letters) || 0, 'data.count.letter'),
      })],
    };
    if (typeof done.offers === 'number') memory.notice.lines.push(t('data.download.offers', { count: formatNumber(done.offers) }));
  } catch (exc) {
    if (exc && exc.code === 'cancelled') return;
    memory.notice = { kind: 'error', title: errorText(exc) };
  }
  reload();
}

async function importData(reload) {
  try {
    const done = await call('data_import');
    const lines = [
      t('data.import.notes', { added: count(done.notes_added, 'data.count.note'), skipped: formatNumber(done.notes_skipped) }),
      t('data.import.documents', { added: count(done.documents_added, 'data.count.resume'), skipped: formatNumber(done.documents_skipped) }),
      t('data.import.letters', { added: count(Number(done.letters_added) || 0, 'data.count.letter'), skipped: formatNumber(Number(done.letters_skipped) || 0) }),
    ];
    if (typeof done.offers_added === 'number') { // Job Spotter
      lines.push(t('data.import.offers', { added: formatNumber(done.offers_added), skipped: formatNumber(Number(done.offers_skipped) || 0) }));
    }
    const warnings = done.warnings || [];
    warnings.slice(0, WARNINGS_SHOWN).forEach((w) => lines.push(t(`data.import.warning.${w.code}`, { name: w.name })));
    if (warnings.length > WARNINGS_SHOWN) lines.push(t('data.import.more', { count: formatNumber(warnings.length - WARNINGS_SHOWN) }));
    memory.notice = { kind: 'ok', title: t('data.import.done', { file: done.file }), lines };
  } catch (exc) {
    if (exc && exc.code === 'cancelled') return;
    memory.notice = { kind: 'error', title: errorText(exc) };
  }
  memory.topic = null;
  reload();
}

function toolbarButton(label, glyph, onClick, primary = false) {
  return h(
    'button',
    { type: 'button', class: primary ? 'btn btn-primary' : 'btn', on: { click: onClick } },
    icon(glyph),
    h('span', { text: label })
  );
}

async function notesTab(args) {
  if (memory.topic) {
    await topicView(args, memory.topic);
    return;
  }
  const { panel, ctx, live, reload } = args;
  const data = await call('notes_overview');
  if (!live()) return;
  const add = () => openNotesDialog({ ctx, reload });
  const total = data.topics.reduce((sum, topic) => sum + topic.blocks, 0);
  if (!total && !data.inbox) {
    fill(panel,
      noticeBox(reload),
      emptyState(
        t('data.notes.empty'),
        t('data.notes.add'),
        add,
        h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.notes.import'), on: { click: () => importData(reload) } }),
        // résumés can be downloaded even before there are notes
        data.documents
          ? h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.notes.download'), on: { click: () => download(reload) } })
          : null
      )
    );
    return;
  }
  const toolbar = h(
    'div',
    { class: 'data-toolbar' },
    toolbarButton(t('data.notes.add'), 'plus', add, true),
    h('span', { class: 'data-toolbar-spacer' }),
    toolbarButton(t('data.notes.download'), 'download', () => download(reload)),
    toolbarButton(t('data.notes.import'), 'upload', () => importData(reload))
  );
  const inbox = data.inbox
    ? h(
        'div',
        { class: 'card inbox-card' },
        h(
          'div',
          { class: 'inbox-main' },
          h('p', { class: 'inbox-title', text: count(data.inbox, 'data.inbox.waiting') }),
          h('p', { class: 'inbox-hint', text: t('data.inbox.hint') })
        ),
        h('button', { type: 'button', class: 'btn', text: t('data.inbox.sort'), on: { click: () => sortInbox(ctx, reload) } })
      )
    : null;
  const cards = data.topics.map((topic) => {
    const figures = topic.blocks
      ? [count(topic.blocks, 'data.count.note'), topic.updated_at ? relativeTime(topic.updated_at) : ''].filter(Boolean).join(' · ')
      : t('data.notes.none');
    const card = h(
      'button',
      {
        type: 'button',
        class: topic.blocks ? 'card topic-card' : 'card topic-card is-empty',
        dataset: { topic: topic.key },
        'aria-label': `${t(`data.topic.${topic.key}`)}, ${figures}`,
      },
      h('span', { class: 'topic-card-title', text: t(`data.topic.${topic.key}`) }),
      h('span', { class: 'topic-card-figures', text: figures })
    );
    card.addEventListener('click', () => {
      memory.topic = topic.key;
      memory.topicPage = 0;
      memory.notice = null; // a message about the whole list does not follow into a topic
      reload();
    });
    return card;
  });
  fill(panel,
    toolbar,
    noticeBox(reload),
    inbox,
    h('p', { class: 'data-intro', text: t('data.notes.intro') }),
    h('div', { class: 'topic-grid' }, cards)
  );
  restoreFocus(panel);
}

async function topicView({ panel, ctx, live, reload }, key) {
  const data = await call('notes_topic', key);
  if (!live()) return;
  const back = h('button', { type: 'button', class: 'btn btn-quiet back-btn' }, icon('back'), h('span', { text: t('data.notes.all_topics') }));
  back.addEventListener('click', () => {
    memory.topic = null;
    memory.focus = `.topic-card[data-topic="${key}"]`;
    reload();
  });
  const blocks = data.blocks.slice().reverse(); // newest first
  const head = h(
    'div',
    { class: 'topic-head' },
    back,
    h('h2', { class: 'topic-title', tabindex: '-1', text: t(`data.topic.${key}`) }),
    h('p', { class: 'data-muted', text: blocks.length ? count(blocks.length, 'data.count.note') : t('data.notes.none') })
  );
  if (!blocks.length) {
    fill(panel, head, emptyState(t('data.topic_view.empty'), t('data.notes.add'), () => openNotesDialog({ ctx, reload })));
    restoreFocus(panel);
    return;
  }
  const pages = Math.ceil(blocks.length / LIST_PAGE);
  const page = Math.min(memory.topicPage, pages - 1);
  const shown = blocks.slice(page * LIST_PAGE, (page + 1) * LIST_PAGE);
  fill(panel,
    head,
    noticeBox(reload),
    h('ol', { class: 'note-list' }, shown.map((block) => noteItem(key, block, reload))),
    pager(page, pages, rangeLabel(page, LIST_PAGE, blocks.length), (n) => {
      memory.topicPage = n;
      reload();
    })
  );
  if (memory.focus) restoreFocus(panel);
  else head.querySelector('.topic-title').focus({ preventScroll: true });
}

function noteItem(key, block, reload) {
  const text = renderNoteText(block.text);
  const edit = h('button', { type: 'button', class: 'btn btn-quiet btn-small note-edit' }, icon('pencil'), h('span', { text: t('data.note.edit') }));
  const remove = h(
    'button',
    { type: 'button', class: 'icon-btn', 'aria-label': t('data.note.delete'), title: t('data.note.delete') },
    icon('trash')
  );
  const actions = h('div', { class: 'note-actions' }, edit, remove);
  const item = h(
    'li',
    { class: 'card note-item', dataset: { id: block.id } },
    h(
      'div',
      { class: 'note-head' },
      h('span', { class: 'note-date', text: formatDate(block.date) }),
      h('span', { class: 'note-source', text: t(`data.source.${block.source}`) }),
      h('span', { class: 'data-toolbar-spacer' }),
      actions
    ),
    text
  );
  edit.addEventListener('click', () => {
    const box = h('textarea', {
      class: 'field note-box',
      rows: String(Math.min(14, Math.max(3, block.text.split('\n').length + Math.floor(block.text.length / 90)))),
      'aria-label': t('data.note.edit_label'),
      props: { value: block.text },
    });
    const error = h('p', { class: 'field-error', role: 'alert' });
    const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel') });
    const save = h('button', { type: 'button', class: 'btn btn-primary', text: t('data.save') });
    const editor = h('div', { class: 'note-editor' }, box, error, h('div', { class: 'meta-actions' }, cancel, save));
    actions.hidden = true;
    text.replaceWith(editor);
    box.focus();
    cancel.addEventListener('click', () => {
      editor.replaceWith(text);
      actions.hidden = false;
      edit.focus();
    });
    save.addEventListener('click', async () => {
      save.disabled = true;
      try {
        await call('notes_block_replace', key, block.id, box.value);
      } catch (exc) {
        save.disabled = false;
        error.textContent = errorText(exc);
        return;
      }
      memory.focus = `.note-item[data-id="${block.id}"] .note-edit`;
      reload();
    });
  });
  remove.addEventListener('click', () =>
    confirmDialog({
      title: t('data.note.delete_title'),
      text: t('data.note.delete_text'),
      confirmLabel: t('data.note.delete'),
      onConfirm: async () => {
        await call('notes_block_delete', key, block.id);
        memory.focus = '.topic-title';
        reload();
      },
    })
  );
  return item;
}

// ---------- adding notes: write, sort (here or with the AI), review, confirm ----------

async function sortInbox(ctx, reload) {
  let inbox;
  try {
    inbox = await call('notes_inbox');
  } catch (exc) {
    memory.notice = { kind: 'error', title: errorText(exc) };
    reload();
    return;
  }
  if (!inbox.count) {
    reload();
    return;
  }
  openNotesDialog({ ctx, reload, inbox });
}

// inbox: the result of notes_inbox when sorting it; otherwise the user writes new text.
function openNotesDialog({ ctx, reload, inbox = null }) {
  let text = inbox ? inbox.text : '';
  let box = null;
  let stage = 'write'; // write | review
  const dialog = openDialog({
    title: inbox ? t('data.sort.title') : t('data.add.title'),
    wide: true,
    // A stray Escape never throws away the review, nor what the user typed.
    canEscape: () => stage !== 'review' && (inbox !== null || !(box && box.isConnected && box.value.trim())),
  });

  function finish(result) {
    const added = count(result.added, 'data.count.note');
    memory.notice = {
      kind: 'ok',
      title: result.skipped
        ? t('data.add.result', { added, skipped: formatNumber(result.skipped) })
        : t('data.add.result_all_new', { added }),
    };
    memory.topic = null;
    dialog.close();
    reload();
  }

  function review(pieces) {
    stage = 'review';
    dialog.hold();
    dialog.setTitle(t('data.review.title'));
    const view = renderReview({
      pieces,
      removedHint: inbox ? t('data.review.removed_inbox') : t('data.review.removed_add'),
      onCancel: () => write(),
      onConfirm: async (payload) => {
        let result;
        try {
          result = await call('notes_confirm', payload, inbox ? 'notes' : 'add_info');
        } catch (exc) {
          throw new Error(errorText(exc));
        }
        finish(result);
      },
    });
    dialog.setBody(view.element);
    view.focus();
  }

  function write(problem = '') {
    stage = 'write';
    dialog.setTitle(inbox ? t('data.sort.title') : t('data.add.title'));
    box = h('textarea', {
      class: 'field add-box',
      id: 'add-info-box',
      rows: '12',
      spellcheck: 'true',
      readonly: inbox !== null,
      placeholder: t('data.add.placeholder'),
      props: { value: text },
    });
    const counter = h('p', { class: 'add-count', 'aria-live': 'polite' });
    const error = h('p', { class: 'field-error', role: 'alert', text: problem });
    const ai = ctx.state.ai && ctx.state.ai.mode !== 'none';
    const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.cancel'), on: { click: () => dialog.close() } });
    const here = h('button', { type: 'button', class: 'btn btn-primary', text: t('data.add.sort_here') });
    const withAi = ai ? h('button', { type: 'button', class: 'btn', text: t('data.add.sort_ai') }) : null;
    const update = () => {
      text = box.value;
      const size = text.length;
      counter.textContent = t('data.add.count', { count: formatNumber(size), max: formatNumber(MAX_INPUT) });
      counter.classList.toggle('is-over', size > MAX_INPUT);
      const blocked = !text.trim() || size > MAX_INPUT;
      here.disabled = blocked;
      if (withAi) withAi.disabled = blocked;
    };
    box.addEventListener('input', update);

    async function prepare(useAi) {
      error.textContent = '';
      here.disabled = true;
      if (withAi) withAi.disabled = true;
      let prepared;
      try {
        prepared = await call('notes_prepare', inbox ? null : text, useAi, inbox ? inbox.ids : null);
      } catch (exc) {
        error.textContent = errorText(exc);
        update();
        return;
      }
      if (prepared.mode === 'local') {
        review(prepared.pieces);
        return;
      }
      update();
      openAiPanel({
        task: prepared.task,
        payload: prepared.payload,
        async onResult(value, proposalId) {
          try {
            const checked = await call('notes_from_answer', proposalId, inbox ? inbox.ids : null);
            review(checked.pieces);
          } catch (exc) {
            const numbers = exc && exc.data && Array.isArray(exc.data.pieces) ? exc.data.pieces : [];
            write(
              exc && exc.code === 'bad_answer' && numbers.length
                ? t('data.add.ai_changed', { pieces: numbers.map((n) => formatNumber(n)).join(', ') })
                : errorText(exc)
            );
          }
        },
      });
    }
    here.addEventListener('click', () => prepare(false));
    if (withAi) withAi.addEventListener('click', () => prepare(true));

    const hints = [
      h('p', { class: 'dialog-lead', text: inbox ? t('data.sort.lead') : t('data.add.lead') }),
      inbox && inbox.more ? h('p', { class: 'data-muted', text: count(inbox.more, 'data.sort.more') }) : null,
      ai ? h('p', { class: 'data-muted add-privacy', text: t('data.add.privacy') }) : null,
    ];
    dialog.setBody(
      ...hints,
      h('label', { class: 'visually-hidden', for: 'add-info-box', text: t('data.add.box_label') }),
      box,
      counter,
      error,
      h('footer', { class: 'dialog-actions' }, cancel, withAi, here)
    );
    update();
    if (!inbox) box.focus();
    else here.focus();
  }

  write();
}

const RENDERERS = { industry: industryTab, production: productionTab, log: logTab, notes: notesTab };

