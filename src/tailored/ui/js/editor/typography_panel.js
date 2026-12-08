// The Typography tab of the editor's panel: a font, a size and a weight for each named part
// of the résumé or the cover letter (doc/typography.js; the kind is the state's content's),
// each with Reset, and Reset all. Also the panel's tabs
// (Structure, Typography) and the toolbar's "Aa" button that opens this tab.
//
// createTypographyPanel({state, page}) -> {element, refresh(), destroy()}
//   - Every change goes through state.apply (setFont, resetFonts): live on the page, undoable,
//     unsaved until saved, kept in the versions. Changes to one part within 1 s are one step.
//   - Hovering or focusing a part's row outlines that part on the page (page.highlightPart).
//   - The font list is a listbox in a popover; each family's name is drawn in that family.
// createPanelTabs({box, panels: [{key, label, element}], selected, onSelect(key)})
//   -> {show(key, {focus}), selected()}
// typographyButton(onClick) -> the "Aa" tool button.

import { h, icon } from '../dom.js';
import { language, t } from '../i18n.js';
import * as typography from '../doc/typography.js';
import { openPopover } from './dialogs.js';

const WEIGHT_KEYS = { 400: 'typography.weight.400', 500: 'typography.weight.500', 700: 'typography.weight.700' };

function points(n) {
  try {
    return new Intl.NumberFormat(language(), { maximumFractionDigits: 1 }).format(n);
  } catch (ignored) {
    return String(n);
  }
}

// A part's name in the tab: a cover letter's parts have their own (typography.letter_part.*).
const partName = (key, kind) => t(kind === 'letter' ? `typography.letter_part.${key}` : `typography.part.${key}`);

// ---------------------------------------------------------------------------
// The font list

function fontList(anchor, current, onChoose) {
  let chosen;
  const option = (value, text, stack) => {
    const el = h('div', {
      role: 'option', class: 'ty-option', tabindex: value === current ? '0' : '-1',
      'aria-selected': String(value === current), dataset: { value }, text,
    });
    if (stack) el.style.fontFamily = stack; // the name in its own font (CSSOM, not markup)
    return el;
  };
  const groups = typography.CATEGORIES.map((category) => h('div', { role: 'group', class: 'ty-group', 'aria-label': t(`typography.category.${category}`) },
    h('div', { class: 'ty-group-label', 'aria-hidden': 'true', text: t(`typography.category.${category}`) }),
    typography.FONTS.filter((f) => f.category === category).map((f) => option(f.key, f.name, f.stack))));
  const list = h('div', { role: 'listbox', class: 'ty-listbox', 'aria-label': t('typography.family') },
    option('', t('typography.default')), groups);
  // Opens left of the button, beside the panel, from the button's top: the list (about 410 px)
  // never covers the button or the row it belongs to.
  const r = anchor.getBoundingClientRect();
  const popover = openPopover({
    anchor: { top: r.top, bottom: r.top - 6, left: r.left - 256, right: r.left - 16 },
    label: t('typography.family'),
    className: 'ty-font-list',
    build: () => [list],
    onClose: () => {
      if (chosen !== undefined) onChoose(chosen);
    },
  });
  const options = () => Array.from(list.querySelectorAll('[role="option"]'));
  const choose = (el) => {
    chosen = el.dataset.value;
    popover.close();
  };
  const move = (to) => {
    for (const el of options()) el.tabIndex = el === to ? 0 : -1;
    to.focus();
    to.scrollIntoView({ block: 'nearest' });
  };
  list.addEventListener('click', (event) => {
    const el = event.target instanceof Element ? event.target.closest('[role="option"]') : null;
    if (el) choose(el);
  });
  list.addEventListener('keydown', (event) => {
    const all = options();
    const i = all.indexOf(document.activeElement);
    let to = null;
    if (event.key === 'ArrowDown') to = all[Math.min(all.length - 1, i + 1)];
    else if (event.key === 'ArrowUp') to = all[Math.max(0, i - 1)];
    else if (event.key === 'Home') to = all[0];
    else if (event.key === 'End') to = all[all.length - 1];
    else if ((event.key === 'Enter' || event.key === ' ') && i >= 0) {
      event.preventDefault();
      choose(all[i]);
      return;
    } else return;
    event.preventDefault();
    move(to);
  });
  return popover;
}

// ---------------------------------------------------------------------------
// The tab

export function createTypographyPanel({ state, page }) {
  const rows = new Map();
  const resetAll = h('button', { type: 'button', class: 'btn btn-quiet ed-small ty-reset-all' }, icon('retry'), h('span', { text: t('typography.reset_all') }));
  const list = h('ul', { class: 'ty-parts' });
  const element = h('div', { class: 'ty-panel' },
    h('p', { class: 'ty-hint', text: t('typography.hint') }),
    list,
    h('div', { class: 'ty-foot' }, resetAll));

  const apply = (op) => state.apply(op);
  const kind = state.get().kind === 'letter' ? 'letter' : 'resume'; // the parts of a résumé or a letter
  const name = (key) => partName(key, kind);

  for (const p of typography.partsFor(kind)) {
    const label = h('span', { class: 'ty-label', id: `ty-label-${p.key}`, text: name(p.key) });
    const family = h('button', { type: 'button', class: 'ty-family', 'aria-haspopup': 'listbox' });
    const size = h('select', { class: 'ty-size', 'aria-label': t('typography.size_of', { part: name(p.key) }) },
      h('option', { value: '' }),
      typography.sizes(p.key, kind).map((n) => h('option', { value: String(n), text: t('typography.points', { n: points(n) }) })));
    const weight = h('select', { class: 'ty-weight', 'aria-label': t('typography.weight_of', { part: name(p.key) }) });
    const reset = h('button', { type: 'button', class: 'icon-btn ty-reset', 'aria-label': t('typography.reset_part', { part: name(p.key) }), title: t('typography.reset') }, icon('retry'));
    const row = h('li', { class: 'ty-row', dataset: { part: p.key } },
      h('div', { class: 'ty-row-head' }, label, reset),
      h('div', { class: 'ty-row-controls' }, family, size, weight));
    rows.set(p.key, { row, family, size, weight, reset });

    family.addEventListener('click', () => {
      const current = typography.settingOf(state.get(), p.key).family || '';
      fontList(family, current, (value) => {
        if (value === current) return;
        const setting = typography.settingOf(state.get(), p.key);
        const op = { type: 'setFont', part: p.key, family: value || null };
        // A weight the new family does not have goes back to the template's own.
        if (value && setting.weight && !typography.font(value).weights.includes(setting.weight)) op.weight = null;
        apply(op);
      });
    });
    size.addEventListener('change', () => apply({ type: 'setFont', part: p.key, size: size.value ? Number(size.value) : null }));
    weight.addEventListener('change', () => apply({ type: 'setFont', part: p.key, weight: weight.value ? Number(weight.value) : null }));
    reset.addEventListener('click', () => apply({ type: 'resetFonts', part: p.key }));
    row.addEventListener('mouseover', () => page.highlightPart(p.key));
    row.addEventListener('mouseout', (event) => {
      if (!row.contains(event.relatedTarget)) page.highlightPart(null);
    });
    row.addEventListener('focusin', () => page.highlightPart(p.key));
    row.addEventListener('focusout', (event) => {
      if (!row.contains(event.relatedTarget)) page.highlightPart(null);
    });
    list.append(row);
  }
  resetAll.addEventListener('click', () => apply({ type: 'resetFonts' }));

  // The controls show the document's settings (and the template's own size as "Default").
  function refresh() {
    const content = state.get();
    const template = state.template();
    for (const p of typography.partsFor(kind)) {
      const { family, size, weight, reset } = rows.get(p.key);
      const setting = typography.settingOf(content, p.key);
      const f = setting.family ? typography.font(setting.family) : null;
      family.textContent = f ? f.name : t('typography.default');
      family.style.fontFamily = f ? f.stack : '';
      family.classList.toggle('is-set', Boolean(f));
      family.setAttribute('aria-label', t('typography.family_of', { part: name(p.key), font: family.textContent }));
      size.options[0].textContent = t('typography.default_size', { n: points(p.defaults[template] || p.defaults.classic) });
      size.value = setting.size !== undefined ? String(setting.size) : '';
      size.classList.toggle('is-set', setting.size !== undefined);
      const offered = f ? f.weights : typography.WEIGHTS;
      const wanted = ['', ...offered.map(String)];
      if (setting.weight !== undefined && !wanted.includes(String(setting.weight))) wanted.push(String(setting.weight));
      if (Array.from(weight.options, (o) => o.value).join() !== wanted.join()) {
        weight.replaceChildren(...wanted.map((v) => h('option', { value: v, text: v ? t(WEIGHT_KEYS[v]) : t('typography.default') })));
      }
      weight.value = setting.weight !== undefined ? String(setting.weight) : '';
      weight.classList.toggle('is-set', setting.weight !== undefined);
      reset.disabled = !Object.keys(setting).length;
    }
    resetAll.disabled = !Object.prototype.hasOwnProperty.call(content, 'style');
  }

  const unsubscribe = state.subscribe(({ changedSectionId }) => {
    if (changedSectionId === 'style' || changedSectionId === null) refresh();
  });
  refresh();

  return {
    element,
    refresh,
    destroy() {
      unsubscribe();
      page.highlightPart(null);
    },
  };
}

// ---------------------------------------------------------------------------
// The panel's tabs

export function createPanelTabs({ box, panels, selected, onSelect }) {
  let current = panels.some((p) => p.key === selected) ? selected : panels[0].key;
  const tabs = panels.map((p) => h('button', {
    type: 'button', role: 'tab', class: 'ed-tab', id: `ed-tab-${p.key}`, 'aria-controls': `ed-tabpanel-${p.key}`, text: p.label,
  }));
  const tablist = h('div', { class: 'ed-tabs', role: 'tablist', 'aria-label': t('typography.tabs') }, tabs);
  for (const p of panels) {
    p.element.setAttribute('role', 'tabpanel');
    p.element.id = `ed-tabpanel-${p.key}`;
    p.element.setAttribute('aria-labelledby', `ed-tab-${p.key}`);
  }
  box.append(tablist, ...panels.map((p) => p.element));
  box.classList.add('has-tabs');

  function draw() {
    panels.forEach((p, j) => {
      p.element.hidden = p.key !== current;
      tabs[j].setAttribute('aria-selected', String(p.key === current));
      tabs[j].tabIndex = p.key === current ? 0 : -1;
    });
  }

  function show(key, { focus = false } = {}) {
    const i = panels.findIndex((p) => p.key === key);
    if (i < 0) return;
    const changed = key !== current;
    current = key;
    draw();
    if (focus) tabs[i].focus();
    if (changed && onSelect) onSelect(key);
  }

  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => show(panels[i].key));
    tab.addEventListener('keydown', (event) => {
      let to = -1;
      if (event.key === 'ArrowRight') to = (i + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') to = (i - 1 + tabs.length) % tabs.length;
      else if (event.key === 'Home') to = 0;
      else if (event.key === 'End') to = tabs.length - 1;
      if (to < 0) return;
      event.preventDefault();
      show(panels[to].key, { focus: true });
    });
  });
  draw();
  return { show, selected: () => current };
}

export function typographyButton(onClick) {
  return h('button', { type: 'button', class: 'btn btn-quiet ed-tool ed-fonts', 'aria-controls': 'ed-panel', title: t('typography.open'), 'aria-label': t('typography.tab'), on: { click: onClick } },
    h('span', { class: 'ed-aa', 'aria-hidden': 'true', text: 'Aa' }),
    h('span', { class: 'ed-tool-label', text: t('typography.tab') }));
}
