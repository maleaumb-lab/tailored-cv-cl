// History: the saved versions of the open document, newest first. Choosing one shows it
// read-only beside the list; "Restore this version" hands it to the editor, where it becomes
// an unsaved change (Undo brings the page back).
//
// renderHistory({documentId, photoUrl, onRestore(version), onBack()}) -> {element, mount(), destroy()}

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, language, relativeTime, t } from '../i18n.js';
import * as render from '../doc/render.js';

function stamp(iso) {
  const date = new Date(String(iso).replace(/(\.\d{3})\d+/, '$1'));
  if (!isFinite(date.getTime())) return '';
  try {
    return new Intl.DateTimeFormat(language(), { dateStyle: 'medium', timeStyle: 'short' }).format(date);
  } catch (ignored) {
    return date.toLocaleString();
  }
}

export function renderHistory({ documentId, photoUrl, onRestore, onBack }) {
  const list = h('ol', { class: 'ed-versions', 'aria-label': t('editor.history.list') });
  const preview = h('div', { class: 'ed-history-preview' });
  const status = h('p', { class: 'ed-history-status', role: 'status' });
  const restore = h('button', { type: 'button', class: 'btn btn-primary', disabled: true }, icon('retry'), h('span', { text: t('editor.history.restore') }));
  const back = h('button', { type: 'button', class: 'btn', on: { click: () => onBack() } }, icon('back'), h('span', { text: t('editor.history.back') }));
  const caption = h('p', { class: 'ed-history-caption' });
  const element = h('div', { class: 'ed-history' },
    h('div', { class: 'ed-history-side' },
      h('div', { class: 'ed-history-head' }, back),
      h('h2', { class: 'ed-panel-title', text: t('editor.history.title') }),
      status,
      list),
    h('div', { class: 'ed-history-main' },
      h('div', { class: 'ed-history-bar' }, caption, restore),
      h('div', { class: 'ed-history-stage' }, preview)));
  let chosen = null;
  let destroyed = false;
  let sheet = null;

  function fit() {
    if (!sheet || !sheet.isConnected) return;
    render.fitToWidth(sheet, Math.max(240, preview.parentElement.clientWidth - 64));
    render.layoutPages(sheet);
  }
  const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(() => fit()) : null;

  // Two clicks whose answers arrive out of order: only the latest click is shown, so the
  // highlighted row, the preview and the version Restore loads always agree.
  let seq = 0;
  async function show(version, button) {
    const token = ++seq;
    chosen = null;
    for (const b of list.querySelectorAll('button')) b.setAttribute('aria-current', String(b === button));
    restore.disabled = true;
    caption.textContent = '';
    preview.replaceChildren(h('span', { class: 'boot-spinner', 'aria-hidden': 'true' }));
    let full;
    try {
      full = await call('document_version_get', documentId, version.id);
    } catch (exc) {
      if (!destroyed && token === seq) preview.replaceChildren(h('p', { class: 'field-error', text: errorText(exc) }));
      return;
    }
    if (destroyed || token !== seq) return;
    chosen = full;
    sheet = render.renderDocument(full.content, full.template, { editable: false, showHidden: false, photoUrl });
    preview.replaceChildren(sheet);
    caption.textContent = t('editor.history.showing', { when: stamp(full.created_at) });
    restore.disabled = false;
    fit();
  }

  restore.addEventListener('click', () => {
    if (chosen) onRestore(chosen);
  });

  async function load() {
    status.textContent = t('editor.history.loading');
    let versions;
    try {
      versions = await call('document_versions', documentId);
    } catch (exc) {
      if (!destroyed) status.textContent = errorText(exc);
      return;
    }
    if (destroyed) return;
    status.textContent = versions.length ? '' : t('editor.history.empty');
    status.hidden = !status.textContent;
    list.replaceChildren(...versions.map((version, i) => {
      const button = h('button', { type: 'button', class: 'ed-version' },
        h('span', { class: 'ed-version-when', text: stamp(version.created_at) }),
        h('span', { class: 'ed-version-meta', text: i === 0 ? t('editor.history.latest') : relativeTime(version.created_at) }),
        version.note ? h('span', { class: 'ed-version-note', text: version.note }) : null);
      button.addEventListener('click', () => show(version, button));
      return h('li', null, button);
    }));
    list.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      const buttons = Array.from(list.querySelectorAll('button'));
      const i = buttons.indexOf(document.activeElement);
      if (i < 0) return;
      event.preventDefault();
      const next = buttons[i + (event.key === 'ArrowDown' ? 1 : -1)];
      if (next) {
        next.focus();
        next.click();
      }
    });
    const first = list.querySelector('button');
    if (first) show(versions[0], first);
  }

  return {
    element,
    mount() {
      if (observer) observer.observe(preview.parentElement);
      load();
      back.focus();
    },
    destroy() {
      destroyed = true;
      if (observer) observer.disconnect();
    },
  };
}
