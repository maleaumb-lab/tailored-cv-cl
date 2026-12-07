// Profile picker: a modal over the dimmed app, shown at every launch and from the
// sidebar chip. It closes only when a profile is opened (or created, which opens it).

import { call } from './bridge.js';
import { focusables, h, icon, initial } from './dom.js';
import { errorText, relativeTime, t } from './i18n.js';

// options: { root, appRoot, profiles, activeId, onOpened({profile, interrupted}), onProfilesChanged(list) }
export function openPicker(options) {
  const { root, appRoot, onOpened, onProfilesChanged } = options;
  let profiles = options.profiles.slice();
  let activeId = options.activeId || null;
  let editing = null; // { id, mode: 'rename' | 'delete' }
  let menu = null; // { element, button }
  let busy = false;
  let focusAfterRender = null;

  // ---------- static parts ----------

  const title = h('h1', { class: 'picker-title', id: 'picker-title' });
  const subtitle = h('p', { class: 'picker-subtitle', id: 'picker-subtitle' });
  const list = h('ul', { class: 'profile-list', 'aria-label': t('picker.list_label') });
  const listError = h('p', { class: 'field-error', role: 'alert' });

  const createInput = h('input', {
    class: 'field',
    type: 'text',
    id: 'new-profile',
    placeholder: t('picker.name_placeholder'),
    autocomplete: 'off',
    spellcheck: 'false',
    'aria-describedby': 'new-profile-error',
  });
  const createError = h('p', { class: 'field-error', id: 'new-profile-error', role: 'alert' });
  const createButton = h('button', { type: 'submit', class: 'btn btn-primary', text: t('picker.create') });
  const createForm = h(
    'form',
    { class: 'picker-create', novalidate: true },
    h('label', { class: 'edit-label', for: 'new-profile', text: t('picker.new_label') }),
    h('div', { class: 'create-row' }, createInput, createButton),
    createError
  );

  const card = h(
    'div',
    {
      class: 'picker',
      role: 'dialog',
      'aria-modal': 'true',
      'aria-labelledby': 'picker-title',
      'aria-describedby': 'picker-subtitle',
    },
    h('header', { class: 'picker-head' }, h('span', { class: 'picker-mark' }, icon('mark')), title, subtitle),
    list,
    listError,
    createForm
  );
  const backdrop = h('div', { class: 'picker-backdrop' }, card);

  // ---------- rendering ----------

  function render() {
    const first = profiles.length === 0;
    title.textContent = t(first ? 'picker.title_first' : 'picker.title');
    subtitle.textContent = t(first ? 'picker.subtitle_first' : 'picker.subtitle');
    list.hidden = first;
    createForm.classList.toggle('is-first', first);
    list.replaceChildren(...profiles.map(renderRow));
    if (focusAfterRender) {
      const fn = focusAfterRender;
      focusAfterRender = null;
      fn();
    }
  }

  function renderRow(profile) {
    if (editing && editing.id === profile.id) {
      return h('li', { class: 'profile-row' }, editing.mode === 'rename' ? renameForm(profile) : deleteForm(profile));
    }
    const meta = profile.last_opened_at
      ? t('picker.opened', { when: relativeTime(profile.last_opened_at) })
      : t('picker.never_opened');
    const open = h(
      'button',
      { type: 'button', class: 'profile-open', on: { click: () => choose(profile) } },
      h('span', { class: 'avatar', 'aria-hidden': 'true', text: initial(profile.name) }),
      h(
        'span',
        { class: 'profile-text' },
        h('span', { class: 'profile-name', text: profile.name }),
        h('span', { class: 'profile-meta', text: meta })
      ),
      profile.id === activeId ? h('span', { class: 'badge', text: t('picker.current') }) : null
    );
    const more = h(
      'button',
      {
        type: 'button',
        class: 'icon-btn',
        'aria-label': t('picker.more', { name: profile.name }),
        'aria-haspopup': 'menu',
        'aria-expanded': 'false',
      },
      icon('more')
    );
    more.addEventListener('click', () => toggleMenu(profile, more));
    return h('li', { class: 'profile-row', dataset: { id: profile.id } }, open, more);
  }

  function editField(id, value, label, errorId) {
    return h('input', {
      class: 'field',
      type: 'text',
      id,
      autocomplete: 'off',
      spellcheck: 'false',
      'aria-label': label,
      'aria-describedby': errorId,
      props: { value },
    });
  }

  function renameForm(profile) {
    const label = t('picker.rename_label', { name: profile.name });
    const input = editField('rename-input', profile.name, label, 'rename-error');
    const error = h('p', { class: 'field-error', id: 'rename-error', role: 'alert' });
    const save = h('button', { type: 'submit', class: 'btn btn-primary', text: t('picker.save') });
    const form = h(
      'form',
      { class: 'profile-edit', novalidate: true },
      h('label', { class: 'edit-label', for: 'rename-input', text: label }),
      input,
      error,
      h(
        'div',
        { class: 'edit-actions' },
        h('button', { type: 'button', class: 'btn', text: t('picker.cancel'), on: { click: () => stopEditing(profile.id) } }),
        save
      )
    );
    input.addEventListener('input', () => clearError(input, error));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy) return;
      await run(save, async () => {
        const renamed = await call('profile_rename', profile.id, input.value);
        profiles = profiles.map((p) => (p.id === renamed.id ? renamed : p));
        onProfilesChanged(profiles);
        stopEditing(profile.id);
      }, (exc) => showError(input, error, exc));
    });
    focusAfterRender = () => input.select();
    return form;
  }

  function deleteForm(profile) {
    const label = t('picker.delete_input_label', { name: profile.name });
    const input = editField('delete-input', '', label, 'delete-error');
    const error = h('p', { class: 'field-error', id: 'delete-error', role: 'alert' });
    const confirm = h('button', {
      type: 'submit',
      class: 'btn btn-danger',
      text: t('picker.delete_confirm'),
      props: { disabled: true },
    });
    const form = h(
      'form',
      { class: 'profile-edit is-danger', novalidate: true },
      h('p', { class: 'edit-title', text: t('picker.delete_title', { name: profile.name }) }),
      h('p', { class: 'edit-hint', id: 'delete-hint', text: t('picker.delete_hint') }),
      h('label', { class: 'edit-label', for: 'delete-input', text: label }),
      input,
      error,
      h(
        'div',
        { class: 'edit-actions' },
        h('button', { type: 'button', class: 'btn', text: t('picker.cancel'), on: { click: () => stopEditing(profile.id) } }),
        confirm
      )
    );
    input.addEventListener('input', () => {
      clearError(input, error);
      // Same rule as Python: trimmed, case-sensitive.
      confirm.disabled = input.value.trim() !== profile.name;
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy || confirm.disabled) return;
      await run(confirm, async () => {
        await call('profile_delete', profile.id, input.value);
        if (activeId === profile.id) activeId = null;
        profiles = await call('profiles_list');
        onProfilesChanged(profiles);
        editing = null;
        focusAfterRender = () => focusDefault();
        render();
      }, (exc) => showError(input, error, exc));
    });
    focusAfterRender = () => input.focus();
    return form;
  }

  // ---------- actions ----------

  async function run(button, action, onError) {
    busy = true;
    button.disabled = true;
    try {
      await action();
    } catch (exc) {
      onError(exc);
    } finally {
      busy = false;
      if (button.isConnected) button.disabled = false;
    }
  }

  function clearError(input, error) {
    input.removeAttribute('aria-invalid');
    error.textContent = '';
  }

  function showError(input, error, exc) {
    input.setAttribute('aria-invalid', 'true');
    error.textContent = errorText(exc);
    input.focus();
  }

  async function choose(profile) {
    if (busy) return;
    busy = true;
    listError.textContent = '';
    try {
      const opened = await call('profile_open', profile.id);
      close();
      onOpened(opened);
    } catch (exc) {
      listError.textContent = errorText(exc);
      await refreshList();
    } finally {
      busy = false;
    }
  }

  async function refreshList() {
    try {
      profiles = await call('profiles_list');
      onProfilesChanged(profiles);
      render();
    } catch (exc) {
      // keep the list we have; the error is already shown
    }
  }

  createInput.addEventListener('input', () => clearError(createInput, createError));
  createForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy) return;
    await run(createButton, async () => {
      const profile = await call('profile_create', createInput.value);
      profiles = [profile].concat(profiles);
      onProfilesChanged(profiles);
      const opened = await call('profile_open', profile.id);
      close();
      onOpened(opened);
    }, (exc) => {
      showError(createInput, createError, exc);
      render();
    });
  });

  function startEditing(profile, mode) {
    closeMenu();
    listError.textContent = '';
    editing = { id: profile.id, mode };
    render();
  }

  function stopEditing(profileId) {
    editing = null;
    focusAfterRender = () => {
      const row = list.querySelector(`[data-id="${CSS.escape(profileId)}"] .icon-btn`);
      if (row) row.focus();
      else focusDefault();
    };
    render();
  }

  // ---------- "…" menu ----------

  function toggleMenu(profile, button) {
    if (menu && menu.button === button) {
      closeMenu();
      return;
    }
    closeMenu();
    const items = [
      h('button', { type: 'button', class: 'menu-item', role: 'menuitem', on: { click: () => startEditing(profile, 'rename') } },
        icon('pencil'), h('span', { text: t('picker.rename') })),
      h('button', { type: 'button', class: 'menu-item is-danger', role: 'menuitem', on: { click: () => startEditing(profile, 'delete') } },
        icon('trash'), h('span', { text: t('picker.delete') })),
    ];
    const element = h('div', { class: 'menu', role: 'menu', 'aria-label': t('picker.more', { name: profile.name }) }, items);
    backdrop.append(element);
    const rect = button.getBoundingClientRect();
    let top = rect.bottom + 4;
    if (top + element.offsetHeight > window.innerHeight - 8) top = rect.top - 4 - element.offsetHeight;
    element.style.top = `${Math.max(8, top)}px`;
    element.style.left = `${Math.max(8, rect.right - element.offsetWidth)}px`;
    element.addEventListener('keydown', (event) => {
      const index = items.indexOf(document.activeElement);
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const step = event.key === 'ArrowDown' ? 1 : -1;
        items[(index + step + items.length) % items.length].focus();
      } else if (event.key === 'Tab') {
        event.preventDefault();
        closeMenu({ restoreFocus: true });
      }
    });
    button.setAttribute('aria-expanded', 'true');
    menu = { element, button };
    items[0].focus();
  }

  function closeMenu({ restoreFocus = false } = {}) {
    if (!menu) return;
    const { element, button } = menu;
    menu = null;
    element.remove();
    button.setAttribute('aria-expanded', 'false');
    if (restoreFocus && button.isConnected) button.focus();
  }

  backdrop.addEventListener('mousedown', (event) => {
    if (menu && !menu.element.contains(event.target) && !menu.button.contains(event.target)) closeMenu();
  });
  list.addEventListener('scroll', () => closeMenu());
  window.addEventListener('resize', onResize);
  function onResize() {
    closeMenu();
  }

  // ---------- keyboard: Escape closes menus and edits, never the picker; Tab stays inside ----------

  backdrop.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      if (menu) closeMenu({ restoreFocus: true });
      else if (editing) stopEditing(editing.id);
      return;
    }
    if (event.key !== 'Tab' || menu) return;
    const items = focusables(card);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && (document.activeElement === first || !card.contains(document.activeElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });

  function focusDefault() {
    const first = list.querySelector('.profile-open');
    (first && !list.hidden ? first : createInput).focus();
  }

  // ---------- open / close ----------

  function close() {
    closeMenu();
    window.removeEventListener('resize', onResize);
    backdrop.remove();
    appRoot.inert = false;
    appRoot.removeAttribute('aria-hidden');
  }

  appRoot.inert = true; // older WebKit ignores this; aria-hidden and the Tab trap still apply
  appRoot.setAttribute('aria-hidden', 'true');
  root.append(backdrop);
  focusAfterRender = focusDefault;
  render();

  return { close };
}
