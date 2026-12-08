// The editor's small windows: a modal question, the unsaved-changes question, a text prompt,
// an anchored menu and an anchored popover (the link address). Same look and keyboard rules
// as the rest of the app: Escape closes, Tab stays inside a modal, focus comes back after.

import { h, icon, keepTabInside, focusables } from '../dom.js';
import { t } from '../i18n.js';

let openCount = 0;

// True while one of these windows is open (the editor's shortcuts wait).
export function isOpen() {
  return openCount > 0;
}

// actions: [{label, value, kind: 'primary' | 'danger' | 'quiet' | undefined}]
// Resolves with the chosen value, or `dismiss` (Escape). beforeClose(value) may return false
// to keep the window open (a value that does not pass its check).
export function openDialog({ title, lead, body = [], actions, dismiss = 'cancel', focus = 0, beforeClose }) {
  return new Promise((resolve) => {
    const appRoot = document.getElementById('app');
    const returnFocus = document.activeElement;
    const id = `ed-dialog-${Date.now().toString(36)}`;
    const buttons = actions.map((a) => h('button', {
      type: 'button',
      class: `btn${a.kind === 'primary' ? ' btn-primary' : a.kind === 'danger' ? ' btn-danger' : a.kind === 'quiet' ? ' btn-quiet' : ''}`,
      on: { click: () => close(a.value) },
    }, a.label));
    const card = h('div', { class: 'dialog ed-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': id },
      h('header', { class: 'dialog-head' }, h('h2', { class: 'dialog-title', id, text: title })),
      h('div', { class: 'dialog-body' },
        lead ? h('p', { class: 'dialog-lead', text: lead }) : null,
        ...body,
        h('footer', { class: 'dialog-actions' }, buttons)));
    const backdrop = h('div', { class: 'dialog-backdrop' }, card);
    let closed = false;

    function close(value) {
      if (closed) return;
      if (beforeClose && value !== dismiss && beforeClose(value) === false) return;
      closed = true;
      openCount -= 1;
      backdrop.remove();
      if (appRoot && !document.querySelector('.dialog-backdrop, .picker-backdrop, .tour-layer')) {
        appRoot.inert = false;
        appRoot.removeAttribute('aria-hidden');
      }
      if (returnFocus && returnFocus.isConnected && returnFocus.focus) returnFocus.focus({ preventScroll: true });
      resolve(value);
    }

    backdrop.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        close(dismiss);
        return;
      }
      keepTabInside(card, event);
    });
    openCount += 1;
    if (appRoot) {
      appRoot.inert = true;
      appRoot.setAttribute('aria-hidden', 'true');
    }
    document.body.append(backdrop);
    const target = typeof focus === 'number' ? buttons[focus] : focus;
    (target || buttons[0]).focus();
    card.closeWith = close;
  });
}

// "Save" | "Discard" | "Cancel" before something that would lose the unsaved changes.
export function askUnsaved(title, reasonKey) {
  return openDialog({
    title: t('editor.unsaved.title'),
    lead: t(reasonKey, { title }),
    actions: [
      { label: t('editor.unsaved.cancel'), value: 'cancel', kind: 'quiet' },
      { label: t('editor.unsaved.discard'), value: 'discard' },
      { label: t('editor.unsaved.save'), value: 'save', kind: 'primary' },
    ],
    focus: 2,
  });
}

export async function confirmDanger({ title, lead, confirm }) {
  const value = await openDialog({
    title,
    lead,
    actions: [
      { label: t('editor.cancel'), value: false, kind: 'quiet' },
      { label: confirm, value: true, kind: 'danger' },
    ],
    dismiss: false,
    focus: 0,
  });
  return value === true;
}

// A one-line text question. check(text) -> error text or '' (shown under the field).
// Resolves with the text, or null.
export function promptText({ title, label, value = '', confirm, check }) {
  const input = h('input', { class: 'field', type: 'text', value, 'aria-label': label, maxlength: '120' });
  const error = h('p', { class: 'field-error', role: 'alert' });
  let result = null;
  const field = h('label', { class: 'ed-prompt' }, h('span', { class: 'edit-label', text: label }), input, error);
  const submit = () => {
    const text = input.value.trim();
    const problem = check ? check(text) : '';
    if (problem) {
      error.textContent = problem;
      input.setAttribute('aria-invalid', 'true');
      input.focus();
      return false;
    }
    result = text;
    return true;
  };
  const done = openDialog({
    title,
    body: [field],
    actions: [
      { label: t('editor.cancel'), value: 'cancel', kind: 'quiet' },
      { label: confirm, value: 'ok', kind: 'primary' },
    ],
    focus: input,
    beforeClose: (choice) => choice !== 'ok' || submit(),
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      input.closest('.dialog').closeWith('ok');
    }
  });
  input.select();
  return done.then((value) => (value === 'ok' ? result : null));
}

// ---------------------------------------------------------------------------
// Anchored menu and popover (not modal)

function place(el, rect, align = 'start') {
  const width = el.offsetWidth;
  const height = el.offsetHeight;
  let top = rect.bottom + 6;
  if (top + height > window.innerHeight - 8) top = Math.max(8, rect.top - 6 - height);
  // Never partly off screen, wherever the anchor is (scrolled away, near an edge).
  top = Math.max(8, Math.min(window.innerHeight - height - 8, top));
  let left = align === 'end' ? rect.right - width : rect.left;
  left = Math.max(8, Math.min(window.innerWidth - width - 8, left));
  el.style.top = `${Math.round(top)}px`;
  el.style.left = `${Math.round(left)}px`;
}

// A popover anchored to `anchor` (an element or a rect). build(close) -> its content.
// Closes on Escape, on a click outside, or through close(). Returns {close, element}.
export function openPopover({ anchor, label, build, align = 'start', onClose, className = '' }) {
  const returnFocus = document.activeElement;
  const el = h('div', { class: `ed-popover ${className}`.trim(), role: 'dialog', 'aria-label': label });
  let closed = false;
  function close({ restoreFocus = true } = {}) {
    if (closed) return;
    closed = true;
    openCount -= 1;
    el.remove();
    document.removeEventListener('mousedown', outside, true);
    window.removeEventListener('resize', onResize);
    if (restoreFocus && returnFocus && returnFocus.isConnected && returnFocus.focus) returnFocus.focus({ preventScroll: true });
    if (onClose) onClose();
  }
  const outside = (event) => {
    if (!el.contains(event.target) && !(anchor instanceof Element && anchor.contains(event.target))) close({ restoreFocus: false });
  };
  const onResize = () => close({ restoreFocus: false });
  el.append(...[].concat(build(close)));
  el.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === 'Tab') {
      keepTabInside(el, event);
    }
  });
  openCount += 1;
  document.body.append(el);
  place(el, anchor instanceof Element ? anchor.getBoundingClientRect() : anchor, align);
  document.addEventListener('mousedown', outside, true);
  window.addEventListener('resize', onResize);
  const first = focusables(el)[0];
  if (first) first.focus();
  return { close, element: el };
}

// items: [{label, value, icon?, danger?, disabled?}] -> Promise<value | null>
export function openMenu({ anchor, label, items, align = 'end' }) {
  return new Promise((resolve) => {
    let chosen = null;
    const buttons = [];
    const popover = openPopover({
      anchor,
      label,
      align,
      className: 'menu ed-menu',
      onClose: () => resolve(chosen),
      build: (close) => items.map((item) => {
        const button = h('button', {
          type: 'button', class: `menu-item${item.danger ? ' is-danger' : ''}`, role: 'menuitem', disabled: item.disabled,
          on: { click: () => { chosen = item.value; close(); } },
        }, item.icon ? icon(item.icon) : null, h('span', { text: item.label }));
        buttons.push(button);
        return button;
      }),
    });
    popover.element.setAttribute('role', 'menu');
    popover.element.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      const live = buttons.filter((b) => !b.disabled);
      const i = live.indexOf(document.activeElement);
      live[(i + (event.key === 'ArrowDown' ? 1 : -1) + live.length) % live.length].focus();
    });
  });
}

// The link address of a selection or a contact. apply(href) -> {ok, reason?}; "" removes it.
export function linkPopover({ anchor, href, apply, title }) {
  return openPopover({
    anchor,
    label: title || t('editor.link.title'),
    className: 'ed-link-pop',
    build(close) {
      const input = h('input', { class: 'field', type: 'text', value: href || '', placeholder: t('editor.link.placeholder'), 'aria-label': t('editor.link.address'), spellcheck: 'false', autocapitalize: 'off' });
      const error = h('p', { class: 'field-error', role: 'alert' });
      const submit = (value) => {
        const result = apply(value);
        if (result && result.ok === false) {
          error.textContent = t(result.reason || 'editor.link.invalid');
          input.setAttribute('aria-invalid', 'true');
          input.focus();
          return;
        }
        close({ restoreFocus: false });
      };
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          submit(input.value);
        }
      });
      input.addEventListener('input', () => {
        error.textContent = '';
        input.removeAttribute('aria-invalid');
      });
      setTimeout(() => input.select(), 0); // typing replaces the old address
      return [
        h('p', { class: 'ed-pop-title', text: title || t('editor.link.title') }),
        input,
        error,
        h('div', { class: 'ed-pop-actions' },
          href ? h('button', { type: 'button', class: 'btn btn-quiet', on: { click: () => submit('') } }, t('editor.link.remove')) : null,
          h('button', { type: 'button', class: 'btn btn-primary', on: { click: () => submit(input.value) } }, t('editor.link.apply'))),
      ];
    },
  });
}
