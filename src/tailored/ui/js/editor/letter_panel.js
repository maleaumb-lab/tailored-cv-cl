// The Cover Letter Editor's structure panel, beside the page (the résumé has sections_panel.js).
//
// The fixed blocks in reading order: sender (with its contacts: type, link, move, remove, add),
// recipient (show or hide, its address lines: move, delete, add), place and date, subject
// (show or hide), greeting, the paragraphs, closing and signature. Each paragraph can be hidden,
// moved up or down, or deleted (never the last one), and "Add paragraph" adds one after the
// highlighted paragraph (or at the end).
// - Clicking a row scrolls the page to its block and outlines it in copper; clicking its name
//   puts the caret in its text.
// - Keyboard: every control is a button reachable with Tab; on a paragraph's row, Alt+Up and
//   Alt+Down move it and Delete deletes it.
// Every change goes through the editor state (one undo step each).
//
// createLetterPanel({state, page, notice(key, vars), editLink({anchor, href, title, apply})})
//   -> {element, refresh(), destroy()}

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';
import * as inline from '../doc/inline.js';
import * as templates from '../doc/templates.js';
import { openMenu } from './dialogs.js';
import { LETTER_LIMITS } from './letter_ops.js';
import { cleanUrl } from './page_edit.js';

const REBUILD_AFTER_TYPING_MS = 350;
const PREVIEW_CHARS = 60;

function plain(text) {
  const holder = document.createElement('span');
  for (const node of inline.toNodes(text || '')) holder.appendChild(node);
  return holder.textContent.replace(/\s+/g, ' ').trim();
}

function preview(text) {
  const clean = plain(text);
  return clean.length > PREVIEW_CHARS ? `${clean.slice(0, PREVIEW_CHARS - 1)}…` : clean;
}

export function createLetterPanel(ctx) {
  const { state, page } = ctx;
  const list = h('ul', { class: 'ed-tree lt-tree', 'aria-label': t('letter.panel.tree') });
  const addParagraph = h('button', { type: 'button', class: 'btn ed-add-section' }, icon('plus'), h('span', { text: t('letter.panel.add_paragraph') }));
  const element = h('div', { class: 'ed-panel-inner' },
    h('h2', { class: 'ed-panel-title', text: t('editor.panel.title') }),
    list,
    h('div', { class: 'ed-panel-foot' }, addParagraph));
  let selectedKey = null;
  let timer = null;

  const report = (result) => {
    if (result && !result.ok) ctx.notice(result.reason, result.vars);
    return result;
  };
  const apply = (op) => report(state.apply(op));

  function select(key, blockId) {
    selectedKey = key;
    for (const row of list.querySelectorAll('.ed-row')) row.setAttribute('aria-selected', String(row.dataset.key === key));
    page.select(blockId);
  }

  function iconButton(name, label, onClick, extra = {}) {
    return h('button', { type: 'button', class: 'icon-btn ed-row-btn', 'aria-label': label, title: label, on: { click: onClick }, ...extra }, icon(name));
  }

  // One row: a name (a button: the caret goes into `path`), its tools, and what it holds.
  function row({ key, level = 1, kind, label, blockId, path, buttons = [], lead = [], hidden = false, kids = null }) {
    const name = h('button', { type: 'button', class: 'ed-row-label lt-row-name', text: label });
    name.addEventListener('click', () => {
      select(key, blockId);
      if (path) page.focusPath(path, 'end');
    });
    const item = h('li', {
      class: `ed-row ed-row-${kind}${hidden ? ' is-hidden' : ''}`,
      'aria-level': String(level),
      'aria-selected': String(selectedKey === key),
      dataset: { key, kind },
    });
    const line = h('div', { class: 'ed-row-line' }, h('span', { class: 'ed-row-chevron is-empty', 'aria-hidden': 'true' }), ...lead, name,
      hidden ? h('span', { class: 'ed-row-badge', text: t('editor.panel.hidden') }) : null,
      h('span', { class: 'ed-row-tools' }, buttons));
    line.addEventListener('click', (event) => {
      if (event.target.closest('button, select, input')) return;
      select(key, blockId);
    });
    item.append(line);
    if (kids) item.append(h('ul', { class: 'ed-subtree' }, kids));
    return item;
  }

  function addRow(label, onClick) {
    return h('li', { class: 'ed-row-add' }, h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: onClick } }, icon('plus'), h('span', { text: label })));
  }

  // ---- sender ----

  async function contactMenu(contact, index, count, anchor) {
    const value = await openMenu({
      anchor,
      label: t('editor.panel.more', { name: contact.label || t(`editor.contact.${contact.type}`) }),
      items: [
        { label: t('editor.up.contact'), value: 'up', icon: 'up', disabled: index === 0 },
        { label: t('editor.down.contact'), value: 'down', icon: 'down', disabled: index === count - 1 },
        { label: t('editor.delete.contact'), value: 'delete', icon: 'trash', danger: true },
      ],
    });
    if (value === 'up' || value === 'down') apply({ type: 'moveContact', id: contact.id, toIndex: index + (value === 'up' ? -1 : 1) });
    else if (value === 'delete') apply({ type: 'removeContact', id: contact.id });
  }

  function senderRow(content) {
    const contacts = content.sender.contacts.map((contact, i) => {
      const select = h('select', {
        class: 'ed-contact-type', 'aria-label': t('editor.contact.type'),
        on: { change: () => apply({ type: 'setText', path: `sender.contacts.${contact.id}.type`, value: select.value }) },
      }, templates.CONTACT_TYPES.map((type) => h('option', { value: type, selected: type === contact.type, text: t(`editor.contact.${type}`) })));
      const linkButton = iconButton('link', contact.url ? t('editor.contact.link_edit', { url: contact.url }) : t('editor.contact.link_add'), () => {
        ctx.editLink({
          anchor: linkButton,
          href: contact.url,
          title: t('editor.contact.link_title'),
          apply(href) {
            const url = cleanUrl(href);
            if (url === null) return { ok: false, reason: 'editor.link.invalid' };
            return report(state.apply({ type: 'setText', path: `sender.contacts.${contact.id}.url`, value: url }));
          },
        });
      }, { class: `icon-btn ed-row-btn${contact.url ? ' is-on' : ''}` });
      const more = iconButton('more', t('editor.panel.more', { name: contact.label || t(`editor.contact.${contact.type}`) }), () => contactMenu(contact, i, content.sender.contacts.length, more), { 'aria-haspopup': 'menu' });
      return row({
        key: `c:${contact.id}`, level: 2, kind: 'contact', blockId: 'sender', path: `sender.contacts.${contact.id}.label`,
        label: contact.label || t('editor.panel.empty_contact'), lead: [select], buttons: [linkButton, more],
      });
    });
    const add = addRow(t('editor.panel.add_contact'), () => {
      const result = apply({ type: 'addContact', contactType: 'other' });
      if (result.ok) page.focusPath(`sender.contacts.${result.id}.label`, 'end');
    });
    return row({
      key: 'sender', kind: 'header', blockId: 'sender', path: 'sender.name',
      label: content.sender.name || t('letter.panel.sender'), kids: [...contacts, add],
    });
  }

  // ---- recipient ----

  function hideButton(block, hidden) {
    return iconButton(hidden ? 'eye_off' : 'eye', t(hidden ? `letter.show.${block}` : `letter.hide.${block}`),
      () => apply({ type: 'toggleBlock', block }), { 'aria-pressed': String(hidden) });
  }

  function recipientRow(content, hidden) {
    const lines = content.recipient.lines;
    const kids = lines.map((line, i) => {
      const up = iconButton('up', t('letter.up.line'), () => apply({ type: 'moveLine', id: line.id, toIndex: i - 1 }), { disabled: i === 0 });
      const down = iconButton('down', t('letter.down.line'), () => apply({ type: 'moveLine', id: line.id, toIndex: i + 1 }), { disabled: i === lines.length - 1 });
      const del = iconButton('trash', t('letter.delete.line'), () => apply({ type: 'removeLine', id: line.id }));
      return row({
        key: `l:${line.id}`, level: 2, kind: 'contact', blockId: 'recipient', path: `recipient.lines.${line.id}.text`,
        label: line.text || t('letter.panel.empty_line'), buttons: [up, down, del],
      });
    });
    kids.push(addRow(t('letter.panel.add_line'), () => {
      const result = apply({ type: 'addLine' });
      if (result.ok) page.focusPath(`recipient.lines.${result.id}.text`, 'end');
    }));
    return row({
      key: 'recipient', kind: 'header', blockId: 'recipient', path: lines.length ? `recipient.lines.${lines[0].id}.text` : null,
      label: t('letter.panel.recipient'), hidden, buttons: [hideButton('recipient', hidden)], kids,
    });
  }

  // ---- paragraphs ----

  function moveParagraph(id, delta) {
    const i = state.get().paragraphs.findIndex((p) => p.id === id);
    return apply({ type: 'moveParagraph', id, toIndex: i + delta });
  }

  function deleteParagraph(id) {
    if (apply({ type: 'removeParagraph', id }).ok) ctx.notice('editor.deleted');
  }

  function paragraphRows(content) {
    const paragraphs = content.paragraphs;
    return paragraphs.map((p, i) => {
      const label = preview(p.text) || t('letter.panel.empty_paragraph');
      const eye = iconButton(p.hidden ? 'eye_off' : 'eye', t(p.hidden ? 'letter.show.paragraph' : 'letter.hide.paragraph'),
        () => apply({ type: 'toggleParagraph', id: p.id }), { 'aria-pressed': String(p.hidden) });
      const up = iconButton('up', t('letter.up.paragraph'), () => moveParagraph(p.id, -1), { disabled: i === 0 });
      const down = iconButton('down', t('letter.down.paragraph'), () => moveParagraph(p.id, 1), { disabled: i === paragraphs.length - 1 });
      const del = iconButton('trash', t('letter.delete.paragraph'), () => deleteParagraph(p.id), { disabled: paragraphs.length <= 1 });
      const item = row({
        key: `p:${p.id}`, kind: 'entry', blockId: p.id, path: `paragraphs.${p.id}.text`,
        label: t('letter.panel.paragraph', { n: i + 1, text: label }), hidden: p.hidden, buttons: [eye, up, down, del],
      });
      item.addEventListener('keydown', (event) => {
        if (event.target.closest('select')) return;
        if (event.altKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
          event.preventDefault();
          if (moveParagraph(p.id, event.key === 'ArrowUp' ? -1 : 1).ok) focusRow(`p:${p.id}`);
        } else if ((event.key === 'Delete' || event.key === 'Backspace') && event.target.classList.contains('lt-row-name')) {
          event.preventDefault();
          deleteParagraph(p.id);
        }
      });
      return item;
    });
  }

  // ---- the list ----

  function textRow(key, blockId, path, value, labelKey, extra = {}) {
    return row({ key, kind: 'header', blockId, path, label: `${t(labelKey)}${value ? ` · ${preview(value)}` : ''}`, ...extra });
  }

  function build() {
    const content = state.get();
    const hidden = new Set(Array.isArray(content.hidden_blocks) ? content.hidden_blocks : []);
    list.replaceChildren(
      senderRow(content),
      recipientRow(content, hidden.has('recipient')),
      textRow('date', 'date', 'place_date', content.place_date, 'letter.panel.date'),
      textRow('subject', 'subject', 'subject', content.subject, 'letter.panel.subject', {
        hidden: hidden.has('subject'), buttons: [hideButton('subject', hidden.has('subject'))],
      }),
      textRow('greeting', 'greeting', 'greeting', content.greeting, 'letter.panel.greeting'),
      ...paragraphRows(content),
      textRow('closing', 'signoff', 'closing', content.closing, 'letter.panel.closing'),
      textRow('signature', 'signoff', 'signature.name', content.signature.name, 'letter.panel.signature'));
    addParagraph.disabled = content.paragraphs.length >= LETTER_LIMITS.paragraphs;
  }

  function focusRow(key) {
    const name = list.querySelector(`[data-key="${key}"] .lt-row-name`);
    if (name) name.focus();
  }

  // A rebuild keeps the focused control (by its row and its place in the row).
  function refresh() {
    clearTimeout(timer);
    timer = null;
    const active = document.activeElement;
    const rowEl = active && list.contains(active) ? active.closest('.ed-row') : null;
    const key = rowEl ? rowEl.dataset.key : null;
    const controls = rowEl ? Array.from(rowEl.querySelector('.ed-row-line').querySelectorAll('button, select')) : [];
    const index = controls.indexOf(active);
    build();
    if (key) {
      const again = list.querySelector(`[data-key="${key}"] .ed-row-line`);
      const target = again ? again.querySelectorAll('button, select')[Math.max(0, index)] : null;
      if (target && !target.disabled) target.focus();
      else focusRow(key);
    }
  }

  addParagraph.addEventListener('click', () => {
    const content = state.get();
    const selected = selectedKey && selectedKey.startsWith('p:') ? selectedKey.slice(2) : null;
    const afterId = selected && content.paragraphs.some((p) => p.id === selected) ? selected : undefined;
    const result = apply({ type: 'addParagraph', afterId });
    if (result.ok) {
      select(`p:${result.id}`, result.id);
      page.focusPath(`paragraphs.${result.id}.text`, 'start');
    }
  });

  const unsubscribe = state.subscribe(({ op, changedSectionId }) => {
    if (changedSectionId === 'style' || changedSectionId === 'labels') return; // the typography and labels tabs' business
    // Typing on the page changes only a row's preview: drawn again once the typing pauses.
    if (op.type === 'setText' && op.source === 'page') {
      clearTimeout(timer);
      timer = setTimeout(refresh, REBUILD_AFTER_TYPING_MS);
      return;
    }
    refresh();
  });
  build();

  return {
    element,
    refresh,
    destroy() {
      clearTimeout(timer);
      unsubscribe();
    },
  };
}
