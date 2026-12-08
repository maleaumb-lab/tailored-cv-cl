// The structure panel, always beside the page: the header (photo, contacts), then each
// section with its entries, as a tree.
//
// - Sections and entries: drag handle (drag and drop), hide or show, move up, move down, and a
//   "…" menu (rename, add entry or add bullet, delete). Deleting a section asks first.
// - Contacts: type, link (a small popover), "…" menu (move up, move down, remove); the text
//   itself is edited on the page. Photo: Add photo; or shown or kept off the page (a switch),
//   Change photo, Remove photo.
// - Clicking an item scrolls the page to it and outlines it in copper; hovering an entry shows
//   its empty fields on the page.
// - Keyboard: the rows are a tree (arrows, Home, End, Enter to show on the page, F2 to rename,
//   Alt+Up / Alt+Down to move, Delete to delete); every button is reachable with Tab.
//
// createPanel({state, page, notice, confirmDelete(title), chooseSectionType(anchor),
//              editLink({anchor, href, apply}), photoUrl(), addPhoto(), toggled: Set})
//   -> {element, refresh(), destroy()}   (addPhoto: the file window; without it, no Add or Change)
// `toggled` keeps which rows the user opened or closed (sections start open, the header
// closed); the view keeps it for the session.

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';
import * as inline from '../doc/inline.js';
import * as templates from '../doc/templates.js';
import { openMenu } from './dialogs.js';
import { cleanUrl } from './page_edit.js';

const REBUILD_AFTER_TYPING_MS = 350;

function plain(text) {
  const holder = document.createElement('span');
  for (const node of inline.toNodes(text || '')) holder.appendChild(node);
  return holder.textContent.replace(/\s+/g, ' ').trim();
}

function entryLabel(entry) {
  const text = [entry.title, entry.organisation].filter(Boolean).join(' · ')
    || plain(entry.text)
    || entry.tags.filter(Boolean).join(', ')
    || (entry.bullets[0] ? plain(entry.bullets[0].text) : '');
  return text || t('editor.panel.empty_entry');
}

export function sectionLabel(section) {
  return section.title || t(`editor.type.${section.type}`);
}

export function createPanel(ctx) {
  const { state, page } = ctx;
  const toggled = ctx.toggled || new Set();
  const isOpen = (key) => (key === 'header' ? toggled.has(key) : !toggled.has(key));
  const open = (key) => {
    if (!isOpen(key)) toggle(key, false);
  };
  const tree = h('ul', { class: 'ed-tree', role: 'tree', 'aria-label': t('editor.panel.tree') });
  const addSection = h('button', { type: 'button', class: 'btn ed-add-section' }, icon('plus'), h('span', { text: t('editor.panel.add_section') }));
  const element = h('div', { class: 'ed-panel-inner' },
    h('h2', { class: 'ed-panel-title', text: t('editor.panel.title') }),
    tree,
    h('div', { class: 'ed-panel-foot' }, addSection));
  let selectedKey = null;
  let focusKey = null; // the row that holds the tree's tab stop
  let timer = null;
  let drag = null;

  // ---- actions ----

  function report(result) {
    if (result && !result.ok) ctx.notice(result.reason, result.vars);
    return result;
  }

  function select(key, id) {
    selectedKey = key;
    for (const row of tree.querySelectorAll('[role="treeitem"]')) row.setAttribute('aria-selected', String(row.dataset.key === key));
    page.select(id);
  }

  async function deleteSection(section) {
    if (!(await ctx.confirmDelete(sectionLabel(section)))) return;
    report(state.apply({ type: 'removeSection', id: section.id }));
  }

  async function sectionMenu(section, anchor) {
    const fields = templates.entryFields(section.type);
    const value = await openMenu({
      anchor,
      label: t('editor.panel.more', { name: sectionLabel(section) }),
      items: [
        { label: t('editor.panel.rename'), value: 'rename', icon: 'pencil' },
        { label: t('editor.add.entry'), value: 'add', icon: 'plus', disabled: !fields.length },
        { label: t('editor.delete.section'), value: 'delete', icon: 'trash', danger: true },
      ],
    });
    if (value === 'rename') rename(section);
    else if (value === 'add') addEntry(section);
    else if (value === 'delete') deleteSection(section);
  }

  function addEntry(section, afterId) {
    const result = report(state.apply({ type: 'addEntry', sectionId: section.id, afterId }));
    if (result.ok) {
      open(`s:${section.id}`);
      page.focusFirst(result.id);
    }
  }

  async function entryMenu(section, entry, anchor) {
    const hasBullets = templates.entryFields(section.type).includes('bullets') || entry.bullets.length > 0;
    const value = await openMenu({
      anchor,
      label: t('editor.panel.more', { name: entryLabel(entry) }),
      items: [
        { label: t('editor.add.bullet'), value: 'bullet', icon: 'plus', disabled: !hasBullets },
        { label: t('editor.delete.entry'), value: 'delete', icon: 'trash', danger: true },
      ],
    });
    if (value === 'bullet') {
      const last = entry.bullets[entry.bullets.length - 1];
      const result = report(state.apply({ type: 'addBullet', sectionId: section.id, entryId: entry.id, afterId: last ? last.id : undefined }));
      if (result.ok) page.focusPath(`sections.${section.id}.entries.${entry.id}.bullets.${result.id}.text`, 'start');
    } else if (value === 'delete') {
      if (report(state.apply({ type: 'removeEntry', sectionId: section.id, id: entry.id })).ok) ctx.notice('editor.deleted');
    }
  }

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
    if (value === 'up' || value === 'down') report(state.apply({ type: 'moveContact', id: contact.id, toIndex: index + (value === 'up' ? -1 : 1) }));
    else if (value === 'delete') report(state.apply({ type: 'removeContact', id: contact.id }));
  }

  function rename(section) {
    const row = tree.querySelector(`[data-key="s:${section.id}"]`);
    const label = row && row.querySelector('.ed-row-label');
    if (!label) return;
    const input = h('input', { class: 'field ed-rename', type: 'text', value: section.title, maxlength: '200', 'aria-label': t('editor.panel.rename_label') });
    let done = false;
    const finish = (keep) => {
      if (done) return;
      done = true;
      const title = input.value.trim();
      if (keep && title !== section.title) report(state.apply({ type: 'renameSection', id: section.id, title }));
      rebuild();
      focusRow(`s:${section.id}`);
    };
    input.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Enter') {
        event.preventDefault();
        finish(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        finish(false);
      }
    });
    input.addEventListener('blur', () => finish(true));
    label.replaceWith(input);
    input.focus();
    input.select();
  }

  function move(kind, ids, delta) {
    const content = state.get();
    if (kind === 'section') {
      const i = content.sections.findIndex((s) => s.id === ids.id);
      return report(state.apply({ type: 'moveSection', id: ids.id, toIndex: i + delta }));
    }
    const section = content.sections.find((s) => s.id === ids.sectionId);
    const i = section.entries.findIndex((e) => e.id === ids.id);
    return report(state.apply({ type: 'moveEntry', sectionId: ids.sectionId, id: ids.id, toIndex: i + delta }));
  }

  // ---- rows ----

  function iconButton(name, label, onClick, extra = {}) {
    return h('button', { type: 'button', class: 'icon-btn ed-row-btn', 'aria-label': label, title: label, on: { click: onClick }, ...extra }, icon(name));
  }

  function row({ key, level, label, kids, selectId, buttons = [], lead = [], hidden = false, draggable = false, kind }) {
    const isExpanded = isOpen(key);
    const labelEl = h('span', { class: 'ed-row-label', text: label });
    const item = h('li', {
      class: `ed-row ed-row-${kind}${hidden ? ' is-hidden' : ''}`,
      role: 'treeitem',
      'aria-level': String(level),
      'aria-selected': String(selectedKey === key),
      'aria-expanded': kids ? String(isExpanded) : undefined,
      tabindex: '-1',
      dataset: { key, kind },
    });
    const chevron = kids
      ? h('span', { class: 'ed-row-chevron', 'aria-hidden': 'true', on: { click: (event) => { event.stopPropagation(); toggle(key); } } }, icon(isExpanded ? 'chevron_down' : 'chevron_right'))
      : h('span', { class: 'ed-row-chevron is-empty', 'aria-hidden': 'true' });
    const grip = draggable ? h('span', { class: 'ed-row-grip', draggable: 'true', title: t('editor.panel.drag'), 'aria-hidden': 'true' }, icon('grip')) : null;
    const line = h('div', { class: 'ed-row-line' }, grip, chevron, ...lead, labelEl, hidden ? h('span', { class: 'ed-row-badge', text: t('editor.panel.hidden') }) : null, h('span', { class: 'ed-row-tools' }, buttons));
    line.addEventListener('click', (event) => {
      if (event.target.closest('button, select, input')) return;
      focusKey = key;
      select(key, selectId);
    });
    item.append(line);
    if (kids && isExpanded) item.append(h('ul', { class: 'ed-subtree', role: 'group' }, kids));
    return item;
  }

  function headerRow(content) {
    const header = content.header;
    const contacts = header.contacts.map((contact, i) => {
      const select = h('select', {
        class: 'ed-contact-type', 'aria-label': t('editor.contact.type'),
        on: { change: () => report(state.apply({ type: 'setText', path: `header.contacts.${contact.id}.type`, value: select.value })) },
      }, templates.CONTACT_TYPES.map((type) => h('option', { value: type, selected: type === contact.type, text: t(`editor.contact.${type}`) })));
      const linkButton = iconButton('link', contact.url ? t('editor.contact.link_edit', { url: contact.url }) : t('editor.contact.link_add'), () => {
        ctx.editLink({
          anchor: linkButton,
          href: contact.url,
          title: t('editor.contact.link_title'),
          apply(href) {
            const url = cleanUrl(href);
            if (url === null) return { ok: false, reason: 'editor.link.invalid' };
            return report(state.apply({ type: 'setText', path: `header.contacts.${contact.id}.url`, value: url }));
          },
        });
      }, { class: `icon-btn ed-row-btn${contact.url ? ' is-on' : ''}` });
      const more = iconButton('more', t('editor.panel.more', { name: contact.label || t(`editor.contact.${contact.type}`) }), () => contactMenu(contact, i, header.contacts.length, more), { 'aria-haspopup': 'menu' });
      const item = row({
        key: `c:${contact.id}`, level: 2, kind: 'contact', selectId: contact.id,
        label: contact.label || t('editor.panel.empty_contact'),
        lead: [select], buttons: [linkButton, more],
      });
      item.querySelector('.ed-row-label').addEventListener('click', () => page.focusPath(`header.contacts.${contact.id}.label`, 'end'));
      return item;
    });
    const photo = photoRow(header);
    const add = h('li', { class: 'ed-row-add', role: 'none' },
      h('button', {
        type: 'button', class: 'btn btn-quiet ed-small', on: {
          click: () => {
            const used = new Set(header.contacts.map((c) => c.type));
            const type = templates.CONTACT_TYPES.find((ty) => ty !== 'other' && !used.has(ty)) || 'other';
            const result = report(state.apply({ type: 'addContact', contactType: type }));
            if (result.ok) page.focusPath(`header.contacts.${result.id}.label`, 'end');
          },
        },
      }, icon('plus'), h('span', { text: t('editor.panel.add_contact') })));
    return row({ key: 'header', level: 1, kind: 'header', selectId: 'header', label: t('editor.panel.header'), kids: [photo, ...contacts, add] });
  }

  // The photo: Add photo without one; with one, its thumbnail, a switch to show it on the
  // page or keep it off (header.photo_visible), Change photo and Remove photo.
  function photoRow(header) {
    const small = (key, run) => h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: run } }, t(key));
    if (!header.photo) {
      return h('li', { class: 'ed-row-note ed-photo-row', role: 'none' },
        h('span', { class: 'ed-photo-icon' }, icon('photo')),
        h('span', { class: 'ed-note-text', text: t('editor.photo.none') }),
        ctx.addPhoto ? small('editor.photo.add', () => ctx.addPhoto()) : null);
    }
    const shown = header.photo_visible !== false;
    const toggle = h('input', {
      type: 'checkbox', class: 'switch ed-photo-switch', role: 'switch', 'aria-label': t('editor.photo.show'), title: t('editor.photo.show'),
      props: { checked: shown },
      on: { change: () => report(state.apply({ type: 'setPhotoVisible', visible: toggle.checked })) },
    });
    return h('li', { class: `ed-row-note ed-photo-row${shown ? '' : ' is-off'}`, role: 'none' },
      h('div', { class: 'ed-photo-line' },
        ctx.photoUrl() ? h('img', { class: 'ed-photo-thumb', src: ctx.photoUrl(), alt: '' }) : h('span', { class: 'ed-photo-icon' }, icon('photo')),
        h('span', { class: 'ed-note-text', text: t(shown ? 'editor.photo.shown' : 'editor.photo.hidden') }),
        toggle),
      h('div', { class: 'ed-photo-actions' },
        ctx.addPhoto ? small('editor.photo.change', () => ctx.addPhoto()) : null,
        small('editor.photo.remove', () => report(state.apply({ type: 'removePhoto' })))));
  }

  function sectionRow(section, index, count) {
    const key = `s:${section.id}`;
    const entries = section.entries.map((entry, i) => {
      const eye = iconButton(entry.visible ? 'eye' : 'eye_off', t(entry.visible ? 'editor.hide.entry' : 'editor.show.entry'), () => report(state.apply({ type: 'toggleEntry', sectionId: section.id, id: entry.id })), { 'aria-pressed': String(!entry.visible) });
      const up = iconButton('up', t('editor.up.entry'), () => move('entry', { sectionId: section.id, id: entry.id }, -1), { disabled: i === 0 });
      const down = iconButton('down', t('editor.down.entry'), () => move('entry', { sectionId: section.id, id: entry.id }, 1), { disabled: i === section.entries.length - 1 });
      const more = iconButton('more', t('editor.panel.more', { name: entryLabel(entry) }), () => entryMenu(section, entry, more), { 'aria-haspopup': 'menu' });
      const item = row({
        key: `e:${section.id}:${entry.id}`, level: 2, kind: 'entry', selectId: entry.id, label: entryLabel(entry),
        hidden: !entry.visible, draggable: true, buttons: [eye, up, down, more],
      });
      item.addEventListener('mouseenter', () => page.peek(entry.id));
      item.addEventListener('mouseleave', () => page.peek(null));
      return item;
    });
    // "Add entry" as a row only where the section is empty; otherwise in the "…" menu and
    // on the page, to keep the tree calm.
    const add = section.entries.length ? null : h('li', { class: 'ed-row-add', role: 'none' },
      h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: () => addEntry(section) } },
        icon('plus'), h('span', { text: t('editor.add.entry') })));
    const eye = iconButton(section.visible ? 'eye' : 'eye_off', t(section.visible ? 'editor.hide.section' : 'editor.show.section'), () => report(state.apply({ type: 'toggleSection', id: section.id })), { 'aria-pressed': String(!section.visible) });
    const up = iconButton('up', t('editor.up.section'), () => move('section', { id: section.id }, -1), { disabled: index === 0 });
    const down = iconButton('down', t('editor.down.section'), () => move('section', { id: section.id }, 1), { disabled: index === count - 1 });
    const more = iconButton('more', t('editor.panel.more', { name: sectionLabel(section) }), () => sectionMenu(section, more), { 'aria-haspopup': 'menu' });
    const item = row({
      key, level: 1, kind: 'section', selectId: section.id, label: sectionLabel(section),
      hidden: !section.visible, draggable: true, kids: [...entries, add].filter(Boolean), buttons: [eye, up, down, more],
    });
    item.querySelector('.ed-row-label').addEventListener('dblclick', () => rename(section));
    return item;
  }

  // ---- building, focus ----

  function visibleRows() {
    return Array.from(tree.querySelectorAll('[role="treeitem"]'));
  }

  function focusRow(key) {
    const target = tree.querySelector(`[data-key="${key}"]`) || visibleRows()[0];
    if (!target) return;
    setTabStop(target.dataset.key);
    target.focus({ preventScroll: false });
  }

  function setTabStop(key) {
    focusKey = key;
    for (const r of visibleRows()) r.tabIndex = r.dataset.key === key ? 0 : -1;
  }

  function rebuild() {
    clearTimeout(timer);
    timer = null;
    const active = document.activeElement;
    const activeRow = active && tree.contains(active) ? active.closest('[role="treeitem"]') : null;
    const restore = activeRow ? { key: activeRow.dataset.key, button: active === activeRow ? null : Array.from(activeRow.querySelectorAll('button, select')).indexOf(active) } : null;
    const scroll = tree.parentElement ? tree.parentElement.scrollTop : 0;
    const content = state.get();
    tree.replaceChildren(headerRow(content), ...content.sections.map((s, i) => sectionRow(s, i, content.sections.length)));
    const keys = visibleRows().map((r) => r.dataset.key);
    setTabStop(keys.includes(focusKey) ? focusKey : keys[0]);
    if (tree.parentElement) tree.parentElement.scrollTop = scroll;
    if (restore) {
      const target = tree.querySelector(`[data-key="${restore.key}"]`);
      if (target) {
        const controls = Array.from(target.querySelectorAll('button, select'));
        const focus = restore.button !== null && restore.button >= 0 ? controls[restore.button] : target;
        (focus && !focus.disabled ? focus : target).focus({ preventScroll: true });
      }
    }
  }

  function toggle(key, focus = true) {
    if (toggled.has(key)) toggled.delete(key);
    else toggled.add(key);
    rebuild();
    if (focus) focusRow(key);
  }

  // ---- keyboard ----

  tree.addEventListener('keydown', (event) => {
    const rowEl = event.target.closest('[role="treeitem"]');
    if (!rowEl || event.target !== rowEl) return;
    const rows = visibleRows();
    const i = rows.indexOf(rowEl);
    const key = rowEl.dataset.key;
    const content = state.get();
    const go = (target) => {
      if (!target) return;
      event.preventDefault();
      setTabStop(target.dataset.key);
      target.focus();
    };
    if (event.altKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
      event.preventDefault();
      const delta = event.key === 'ArrowUp' ? -1 : 1;
      if (key.startsWith('s:')) move('section', { id: key.slice(2) }, delta);
      else if (key.startsWith('e:')) {
        const [, sid, eid] = key.split(':');
        move('entry', { sectionId: sid, id: eid }, delta);
      }
      focusRow(key);
      return;
    }
    switch (event.key) {
      case 'ArrowDown': go(rows[i + 1]); break;
      case 'ArrowUp': go(rows[i - 1]); break;
      case 'Home': go(rows[0]); break;
      case 'End': go(rows[rows.length - 1]); break;
      case 'ArrowRight':
        if (rowEl.getAttribute('aria-expanded') === 'false') {
          event.preventDefault();
          toggle(key);
        } else if (rowEl.getAttribute('aria-expanded') === 'true') go(rowEl.querySelector('[role="treeitem"]'));
        break;
      case 'ArrowLeft':
        if (rowEl.getAttribute('aria-expanded') === 'true') {
          event.preventDefault();
          toggle(key);
        } else go(rowEl.parentElement.closest('[role="treeitem"]'));
        break;
      case 'Enter':
      case ' ':
        event.preventDefault();
        rowEl.querySelector('.ed-row-line').click();
        break;
      case 'F2':
        if (key.startsWith('s:')) {
          event.preventDefault();
          rename(content.sections.find((s) => s.id === key.slice(2)));
        }
        break;
      case 'Delete':
      case 'Backspace':
        event.preventDefault();
        if (key.startsWith('s:')) deleteSection(content.sections.find((s) => s.id === key.slice(2)));
        else if (key.startsWith('e:')) {
          const [, sid, eid] = key.split(':');
          if (report(state.apply({ type: 'removeEntry', sectionId: sid, id: eid })).ok) ctx.notice('editor.deleted');
        } else if (key.startsWith('c:')) report(state.apply({ type: 'removeContact', id: key.slice(2) }));
        break;
      default:
    }
  });
  tree.addEventListener('focusin', (event) => {
    const rowEl = event.target.closest('[role="treeitem"]');
    if (rowEl && event.target === rowEl) setTabStop(rowEl.dataset.key);
  });

  // ---- drag and drop (doubled by the up and down buttons) ----

  tree.addEventListener('dragstart', (event) => {
    const grip = event.target.closest ? event.target.closest('.ed-row-grip') : null;
    if (!grip) return;
    const rowEl = grip.closest('[role="treeitem"]');
    drag = { key: rowEl.dataset.key, kind: rowEl.dataset.kind };
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', drag.key);
    try {
      event.dataTransfer.setDragImage(rowEl.querySelector('.ed-row-line'), 16, 14);
    } catch (ignored) {
      // older WebKit: the default image
    }
    rowEl.classList.add('is-dragging');
  });

  function dropTarget(event) {
    if (!drag) return null;
    const rowEl = event.target.closest ? event.target.closest('[role="treeitem"]') : null;
    if (!rowEl || rowEl.dataset.kind !== drag.kind || rowEl.dataset.key === drag.key) return null;
    if (drag.kind === 'entry' && rowEl.dataset.key.split(':')[1] !== drag.key.split(':')[1]) return null; // same section only
    const box = rowEl.querySelector('.ed-row-line').getBoundingClientRect();
    return { rowEl, after: event.clientY > box.top + box.height / 2 };
  }

  function clearMarks() {
    for (const el of tree.querySelectorAll('.drop-before, .drop-after')) el.classList.remove('drop-before', 'drop-after');
  }

  tree.addEventListener('dragover', (event) => {
    const target = dropTarget(event);
    clearMarks();
    if (!target) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    target.rowEl.classList.add(target.after ? 'drop-after' : 'drop-before');
  });

  tree.addEventListener('drop', (event) => {
    const target = dropTarget(event);
    clearMarks();
    if (!target) return;
    event.preventDefault();
    const content = state.get();
    if (drag.kind === 'section') {
      const ids = content.sections.map((s) => s.id);
      const from = ids.indexOf(drag.key.slice(2));
      let to = ids.indexOf(target.rowEl.dataset.key.slice(2)) + (target.after ? 1 : 0);
      if (from < to) to -= 1;
      report(state.apply({ type: 'moveSection', id: ids[from], toIndex: to }));
    } else {
      const [, sid, eid] = drag.key.split(':');
      const ids = content.sections.find((s) => s.id === sid).entries.map((e) => e.id);
      const from = ids.indexOf(eid);
      let to = ids.indexOf(target.rowEl.dataset.key.split(':')[2]) + (target.after ? 1 : 0);
      if (from < to) to -= 1;
      report(state.apply({ type: 'moveEntry', sectionId: sid, id: eid, toIndex: to }));
    }
  });

  tree.addEventListener('dragend', () => {
    clearMarks();
    drag = null;
    for (const el of tree.querySelectorAll('.is-dragging')) el.classList.remove('is-dragging');
  });

  addSection.addEventListener('click', async () => {
    const type = await ctx.chooseSectionType(addSection);
    if (!type) return;
    const result = report(state.apply({ type: 'addSection', sectionType: type }));
    if (result.ok) page.focusPath(`sections.${result.id}.title`, 'end');
  });

  // Rebuilt after every change; after typing on the page, once the typing pauses.
  const unsubscribe = state.subscribe(({ op, cause, changedSectionId }) => {
    if (changedSectionId === 'style' || changedSectionId === 'labels') return; // Typography, labels: nothing in the tree changes
    if (cause === 'apply' && op.source === 'page') {
      clearTimeout(timer);
      timer = setTimeout(rebuild, REBUILD_AFTER_TYPING_MS);
    } else {
      rebuild();
    }
  });
  rebuild();

  return {
    element,
    refresh: rebuild,
    destroy() {
      clearTimeout(timer);
      unsubscribe();
    },
  };
}
