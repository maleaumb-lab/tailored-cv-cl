// The small controls beside a section, entry or bullet the pointer is over: move up, move
// down, hide, delete, add after. They sit in the gutter left of the sheet (absolutely
// positioned in the sheet's wrapper, never in the sheet), so the page never moves under the
// pointer, and they are not part of the printed page (print.html renders on its own).
// They are a mouse shortcut: every action is also in the structure panel, by keyboard.
//
// createHoverControls({wrap, state, focusPath, notice, confirmDelete(title) -> Promise<bool>,
//   chooseSectionType(anchor) -> Promise<type | null>}) -> {show(el), hide(), refresh(), destroy()}

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';
import * as templates from '../doc/templates.js';

const HIDE_DELAY_MS = 320;
const SECTION_TITLE = /^sections\.([^.]+)\.title$/;

// Items are found through data-id and the content, never through the DOM nesting of the
// sheet (the renderer may wrap or split blocks to break pages).
export function createHoverControls(ctx) {
  const { wrap, state } = ctx;
  const buttons = {};
  const make = (action, iconName) => {
    buttons[action] = h('button', { type: 'button', class: 'ed-hover-btn', tabindex: '-1', 'data-action': action }, icon(iconName));
    return buttons[action];
  };
  const bar = h('div', { class: 'ed-hover', hidden: true, 'aria-hidden': 'true' },
    make('up', 'up'), make('down', 'down'), make('hide', 'eye'), make('delete', 'trash'), make('add', 'plus'));
  wrap.appendChild(bar);

  let target = null; // {level, id, sectionId, entryId}
  let hideTimer = null;
  let busy = false;

  function elementOf(spot) {
    return spot ? wrap.querySelector(`[data-id="${spot.id}"]`) : null;
  }

  // {level, id, sectionId, entryId} for a section, entry or bullet id; null for anything else.
  function locate(id) {
    for (const section of state.get().sections) {
      if (section.id === id) return { level: 'section', id, sectionId: id, entryId: null };
      for (const entry of section.entries) {
        if (entry.id === id) return { level: 'entry', id, sectionId: section.id, entryId: id };
        if (entry.bullets.some((b) => b.id === id)) return { level: 'bullet', id, sectionId: section.id, entryId: entry.id };
      }
    }
    return null;
  }

  // The innermost section, entry or bullet element around `node`. A section's title belongs
  // to the section, although the renderer draws it inside the first entry's lead.
  function itemAt(node) {
    const field = node && node.closest ? node.closest('[data-path]') : null;
    const title = field ? SECTION_TITLE.exec(field.dataset.path) : null;
    if (title && locate(title[1])) {
      const sectionEl = wrap.querySelector(`.doc-section[data-id="${title[1]}"]`);
      if (sectionEl) return sectionEl;
    }
    let el = node && node.closest ? node.closest('[data-id]') : null;
    while (el && wrap.contains(el)) {
      if (locate(el.dataset.id)) return el;
      el = el.parentElement ? el.parentElement.closest('[data-id]') : null;
    }
    return null;
  }

  // The ids around an item, as the page shows them: Modern draws side-column sections apart.
  function siblings(spot) {
    const content = state.get();
    if (spot.level === 'section') {
      const tpl = templates.get(state.template());
      const side = (s) => tpl.layout === 'sidebar' && (tpl.sideTypes || []).includes(s.type);
      const own = content.sections.find((s) => s.id === spot.id);
      return { list: content.sections, ids: content.sections.filter((s) => side(s) === side(own)).map((s) => s.id) };
    }
    const section = content.sections.find((s) => s.id === spot.sectionId);
    if (spot.level === 'entry') return { list: section.entries, ids: section.entries.map((e) => e.id) };
    const entry = section.entries.find((e) => e.id === spot.entryId);
    return { list: entry.bullets, ids: entry.bullets.map((b) => b.id) };
  }

  function neighbours(spot) {
    const { list, ids } = siblings(spot);
    const i = ids.indexOf(spot.id);
    const at = (id) => (id ? list.findIndex((item) => item.id === id) : -1);
    return { prev: at(ids[i - 1]), next: at(ids[i + 1]) };
  }

  function label(action, level) {
    if (action === 'hide') {
      const content = state.get();
      const item = level === 'section' ? content.sections.find((s) => s.id === target.id)
        : (content.sections.find((s) => s.id === target.sectionId) || { entries: [] }).entries.find((e) => e.id === target.id);
      return t(item && item.visible === false ? `editor.show.${level}` : `editor.hide.${level}`);
    }
    return t(`editor.${action}.${level}`);
  }

  function position(el) {
    const wrapRect = wrap.getBoundingClientRect();
    const rect = el.getBoundingClientRect();
    bar.style.top = `${Math.round(rect.top - wrapRect.top)}px`;
  }

  function show(el) {
    clearTimeout(hideTimer);
    const spot = el && el.dataset ? locate(el.dataset.id) : null;
    if (!spot) return;
    const prevEl = elementOf(target);
    if (prevEl && prevEl !== el) prevEl.classList.remove('ed-hovered');
    target = spot;
    const { prev, next } = neighbours(spot);
    buttons.up.disabled = prev < 0;
    buttons.down.disabled = next < 0;
    buttons.hide.hidden = spot.level === 'bullet';
    buttons.hide.replaceChildren(icon(el.classList.contains('is-hidden') ? 'eye_off' : 'eye'));
    for (const action of Object.keys(buttons)) {
      if (action === 'hide' && spot.level === 'bullet') continue;
      const text = label(action, spot.level);
      buttons[action].setAttribute('aria-label', text);
      buttons[action].title = text;
    }
    el.classList.add('ed-hovered');
    bar.hidden = false;
    position(el);
  }

  function hide() {
    clearTimeout(hideTimer);
    const el = elementOf(target);
    if (el) el.classList.remove('ed-hovered');
    target = null;
    bar.hidden = true;
  }

  function hideSoon() {
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, HIDE_DELAY_MS);
  }

  // After the page changed: the item may have moved or gone.
  function refresh() {
    if (!target) return;
    const el = elementOf(target);
    if (el) show(el);
    else hide();
  }

  async function perform(action) {
    if (!target || busy) return;
    const spot = target;
    if (!elementOf(spot)) return;
    const { prev, next } = neighbours(spot);
    const content = state.get();
    const section = content.sections.find((s) => s.id === spot.sectionId);
    let result = null;
    if (action === 'up' || action === 'down') {
      const toIndex = action === 'up' ? prev : next;
      if (toIndex < 0) return;
      if (spot.level === 'section') result = state.apply({ type: 'moveSection', id: spot.id, toIndex });
      else if (spot.level === 'entry') result = state.apply({ type: 'moveEntry', sectionId: spot.sectionId, id: spot.id, toIndex });
      else result = state.apply({ type: 'moveBullet', sectionId: spot.sectionId, entryId: spot.entryId, id: spot.id, toIndex });
    } else if (action === 'hide') {
      if (spot.level === 'section') result = state.apply({ type: 'toggleSection', id: spot.id });
      else if (spot.level === 'entry') result = state.apply({ type: 'toggleEntry', sectionId: spot.sectionId, id: spot.id });
    } else if (action === 'delete') {
      if (spot.level === 'section') {
        busy = true;
        const yes = await ctx.confirmDelete(section ? section.title : '');
        busy = false;
        if (!yes) return;
        result = state.apply({ type: 'removeSection', id: spot.id });
      } else if (spot.level === 'entry') {
        result = state.apply({ type: 'removeEntry', sectionId: spot.sectionId, id: spot.id });
      } else {
        result = state.apply({ type: 'removeBullet', sectionId: spot.sectionId, entryId: spot.entryId, id: spot.id });
      }
      if (result && result.ok) ctx.notice('editor.deleted');
    } else if (action === 'add') {
      if (spot.level === 'bullet') {
        result = state.apply({ type: 'addBullet', sectionId: spot.sectionId, entryId: spot.entryId, afterId: spot.id });
        if (result.ok) ctx.focusPath(`sections.${spot.sectionId}.entries.${spot.entryId}.bullets.${result.id}.text`, 'start');
      } else if (spot.level === 'entry') {
        result = state.apply({ type: 'addEntry', sectionId: spot.sectionId, afterId: spot.id });
        if (result.ok) ctx.focusFirst(result.id);
      } else {
        busy = true;
        const type = await ctx.chooseSectionType(buttons.add);
        busy = false;
        if (!type) return;
        result = state.apply({ type: 'addSection', sectionType: type, afterId: spot.id });
        if (result.ok) ctx.focusPath(`sections.${result.id}.title`, 'end');
      }
    }
    if (result && !result.ok) ctx.notice(result.reason, result.vars);
    refresh();
  }

  function onMouseOver(event) {
    if (bar.contains(event.target)) {
      clearTimeout(hideTimer);
      return;
    }
    const item = itemAt(event.target);
    if (item) show(item);
    else if (target) hideSoon();
  }

  function onClick(event) {
    const button = event.target.closest('.ed-hover-btn');
    if (button && !button.disabled) perform(button.dataset.action);
  }

  // Clicking a control never takes the caret out of the field being edited.
  const keepFocus = (event) => event.preventDefault();

  wrap.addEventListener('mouseover', onMouseOver);
  wrap.addEventListener('mouseleave', hideSoon);
  bar.addEventListener('mousedown', keepFocus);
  bar.addEventListener('click', onClick);

  return {
    show,
    hide,
    refresh,
    destroy() {
      clearTimeout(hideTimer);
      wrap.removeEventListener('mouseover', onMouseOver);
      wrap.removeEventListener('mouseleave', hideSoon);
      bar.remove();
    },
  };
}
