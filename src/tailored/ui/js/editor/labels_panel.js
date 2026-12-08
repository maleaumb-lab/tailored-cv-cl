// Keyword labels in the editors: the Labels tab, the "Show labels" switch of the tool row,
// the label marks on the page, the popover that labels a selection, "Label every occurrence",
// AI suggestions (pending marks to accept or reject) and the experience bands.
//
// createLabels({state, page, scroller, showToast, showText, setNotice}) -> {
//   tab        {key, label, element} for createPanelTabs
//   toggle     the tool row's "Show labels" button
//   load()     reads the profile's groups and view (then drops the labels of deleted groups)
//   destroy()
// }
// With labels hidden the page is drawn exactly as without this module (page.setLabels(null)).
// The rules (snapping, following edits, checks) are in doc/labels.js; every change of the
// document's labels is one state operation: one undo step, and the document is unsaved.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { fieldNodes } from '../doc/render.js';
import * as rules from '../doc/labels.js';
import { openAiPanel } from '../ai_panel.js';
import * as dialogs from './dialogs.js';
import * as rich from './rich_text.js';

const MAX_NAME = 40;

const cssPath = (path) => (window.CSS && CSS.escape ? CSS.escape(path) : path.replace(/["\\]/g, '\\$&'));
// A group's swatch: its colour and its initial, so colour is never the only signal.
const swatch = (g) => h('span', { class: `lbl-swatch lbl-${g ? g.color : 'grey'}`, 'aria-hidden': 'true', text: g ? Array.from(g.name.trim())[0] || '' : '' });
const plural = (n, many, one, none) => (n === 0 && none ? t(none) : n === 1 ? t(one) : t(many, { n }));

export function createLabels({ state, page, scroller, showToast, showText, setNotice }) {
  let groups = []; // [{id, name, color, position}]
  let view = { shown: false, bands: false };
  let loaded = false;
  let focus = null; // a group id: its labels lit, the others dimmed
  const open = new Set(); // groups expanded in the tab
  let pending = []; // AI suggestions: [{key, path, start, end, text, group_id}]
  let drawn = new Map(); // path -> signature of the marks drawn in that field
  let destroyed = false;
  const isLetter = () => state.get().kind === 'letter';
  const groupOf = (id) => groups.find((g) => g.id === id) || null;
  const labels = () => state.get().labels || [];

  // ---------------------------------------------------------------------------
  // Drawing on the page

  function marksByPath() {
    const out = new Map();
    const add = (path, mark) => {
      if (!out.has(path)) out.set(path, []);
      out.get(path).push(mark);
    };
    for (const l of labels()) {
      const g = groupOf(l.group_id);
      if (g) add(l.path, { id: l.id, start: l.start, end: l.end, color: g.color, group: g.id, name: t('labels.mark_name', { group: g.name }) });
    }
    for (const p of pending) {
      const g = groupOf(p.group_id);
      if (g) add(p.path, { id: p.key, start: p.start, end: p.end, color: g.color, group: g.id, name: t('labels.mark_name', { group: g.name }), pending: true });
    }
    return out;
  }

  const signature = (marks) => (marks ? marks.map((m) => `${m.id}:${m.start}:${m.end}:${m.color}:${m.pending ? 1 : 0}`).sort().join('|') : '');

  function drawField(el, marks) {
    const value = rules.valueAt(state.get(), el.dataset.path);
    const active = document.activeElement === el;
    const offsets = active ? rich.selectionOffsets(el) : null;
    if (typeof value === 'string') el.replaceChildren(...(marks && marks.length ? rules.nodes(el, value, marks) : fieldNodes(el, value)));
    if (offsets) rich.setSelectionOffsets(el, offsets.start, offsets.end);
  }

  // The marks of every labelled field inside `root` (a block just drawn: its fields are new).
  function decorate(root) {
    const byPath = marksByPath();
    const fields = root.matches && root.matches('[data-path]') ? [root] : Array.from(root.querySelectorAll('[data-path]'));
    for (const el of fields) {
      const marks = byPath.get(el.dataset.path);
      drawn.set(el.dataset.path, signature(marks));
      if (marks) drawField(el, marks);
    }
    afterDraw();
  }

  // The labels changed: only the fields whose marks differ are drawn again.
  function refresh() {
    const sheet = page.sheet();
    if (!sheet || !view.shown) return;
    const byPath = marksByPath();
    const paths = new Set([...byPath.keys(), ...Array.from(drawn.keys()).filter((p) => drawn.get(p))]);
    for (const path of paths) {
      const sig = signature(byPath.get(path));
      if (drawn.get(path) === sig) continue;
      drawn.set(path, sig);
      const el = sheet.querySelector(`[data-path="${cssPath(path)}"]`);
      if (el) drawField(el, byPath.get(path));
    }
    afterDraw();
  }

  function afterDraw() {
    const sheet = page.sheet();
    if (!sheet) return;
    sheet.classList.toggle('lbl-focusing', Boolean(focus));
    for (const span of sheet.querySelectorAll('.lbl')) span.classList.toggle('is-focus', span.dataset.group === focus);
    drawBands(sheet);
  }

  // A thin band beside each experience entry, in the colour of the group it carries most.
  function drawBands(sheet) {
    for (const el of sheet.querySelectorAll('.lbl-band')) {
      el.classList.remove('lbl-band');
      el.style.removeProperty('--lbl-band');
    }
    if (!view.bands || isLetter()) return;
    for (const section of state.get().sections) {
      if (section.type !== 'experience') continue;
      for (const entry of section.entries) {
        const el = sheet.querySelector(`.doc-entry[data-id="${cssPath(entry.id)}"]`);
        if (!el) continue;
        const prefix = `sections.${section.id}.entries.${entry.id}.`;
        const counts = new Map();
        for (const l of labels()) if (l.path.startsWith(prefix) && groupOf(l.group_id)) counts.set(l.group_id, (counts.get(l.group_id) || 0) + 1);
        let best = null;
        for (const g of groups) if (counts.get(g.id) && (!best || counts.get(g.id) > counts.get(best.id))) best = g;
        el.classList.add('lbl-band');
        el.style.setProperty('--lbl-band', `var(--lbl-${best ? best.color : 'none'}-band)`);
      }
    }
  }

  const layer = {
    fieldNodes: (el, value) => {
      const marks = marksByPath().get(el.dataset.path);
      drawn.set(el.dataset.path, signature(marks));
      return marks ? rules.nodes(el, value, marks) : fieldNodes(el, value);
    },
    decorate,
    refresh: () => {
      refresh();
      drawPanel();
    },
  };

  // Shown or hidden: the whole sheet is drawn again, so hidden means exactly the plain page.
  // Only a change of "shown" draws the sheet again (opening with labels hidden draws nothing,
  // and the caret stays where it is); the bands alone need no new sheet.
  let layerOn = false;
  function applyShown() {
    toggle.setAttribute('aria-pressed', String(view.shown));
    toggle.classList.toggle('is-on', view.shown);
    if (!view.shown) hideChip();
    if (view.shown === layerOn) {
      if (view.shown && page.sheet()) afterDraw();
      return;
    }
    layerOn = view.shown;
    drawn = new Map();
    page.setLabels(view.shown ? layer : null);
    if (page.sheet()) page.render();
  }

  async function setView(next) {
    view = { ...view, ...next };
    applyShown();
    drawPanel();
    try {
      await call('labels_set_view', next);
    } catch (exc) {
      console.error(exc); // the switch still works for this session
    }
  }

  // Labels shown for this editor only: the profile's saved "shown" choice stays as it is.
  function showForSession() {
    view = { ...view, shown: true };
    applyShown();
    drawPanel();
  }

  // ---------------------------------------------------------------------------
  // Groups

  async function load() {
    try {
      const data = await call('label_groups_list');
      if (destroyed) return;
      groups = data.groups || [];
      view = { shown: Boolean(data.view && data.view.shown), bands: Boolean(data.view && data.view.bands) };
      loaded = true;
    } catch (exc) {
      if (destroyed) return;
      loaded = false;
      setNotice('labels', { tone: 'error', text: t('labels.load_failed', { reason: errorText(exc) }) });
      drawPanel();
      return;
    }
    dropUnknown();
    applyShown();
    drawPanel();
  }

  // Labels of groups deleted meanwhile (in another document's editor): taken away, one step.
  function dropUnknown() {
    const known = new Set(groups.map((g) => g.id));
    const gone = labels().filter((l) => !known.has(l.group_id)).map((l) => l.id);
    if (!gone.length) return;
    state.apply({ type: 'removeLabels', ids: gone });
    setNotice('labels', { tone: 'info', text: t('labels.dropped_on_open', { n: gone.length }) });
  }

  const nameCheck = (text) => (!text ? t('labels.name_empty') : Array.from(text).length > MAX_NAME ? t('labels.name_too_long') : '');

  async function newGroup() {
    const name = await dialogs.promptText({ title: t('labels.new_group_title'), label: t('labels.group_name'), confirm: t('labels.create'), check: nameCheck });
    if (name === null) return null;
    try {
      const group = await call('label_group_create', name, null);
      groups = groups.concat(group);
      drawPanel();
      return group;
    } catch (exc) {
      showText(errorText(exc));
      return null;
    }
  }

  async function addStarters() {
    try {
      await call('label_groups_add_starters');
      groups = (await call('label_groups_list')).groups;
    } catch (exc) {
      showText(errorText(exc));
    }
    drawPanel();
  }

  async function groupMenu(g, anchor) {
    const i = groups.indexOf(g);
    const value = await dialogs.openMenu({
      anchor,
      label: t('labels.more', { name: g.name }),
      items: [
        { label: t('labels.rename'), value: 'rename', icon: 'pencil' },
        { label: t('labels.recolour'), value: 'colour', icon: 'tag' },
        { label: t('labels.move_up'), value: 'up', icon: 'up', disabled: i === 0 },
        { label: t('labels.move_down'), value: 'down', icon: 'down', disabled: i === groups.length - 1 },
        { label: t('labels.delete'), value: 'delete', icon: 'trash', danger: true },
      ],
    });
    try {
      if (value === 'rename') {
        const name = await dialogs.promptText({ title: t('labels.rename_title'), label: t('labels.group_name'), value: g.name, confirm: t('labels.rename'), check: nameCheck });
        if (name === null || name === g.name) return;
        replaceGroup(await call('label_group_update', g.id, { name }));
      } else if (value === 'colour') {
        const color = await dialogs.openMenu({
          anchor,
          label: t('labels.recolour_title', { name: g.name }),
          items: rules.COLORS.map((c) => ({ label: t(`labels.color.${c}`), value: c, icon: c === g.color ? 'check' : null })),
        });
        if (!color || color === g.color) return;
        replaceGroup(await call('label_group_update', g.id, { color }));
      } else if (value === 'up' || value === 'down') {
        const ids = groups.map((x) => x.id);
        const j = value === 'up' ? i - 1 : i + 1;
        [ids[i], ids[j]] = [ids[j], ids[i]];
        groups = await call('label_groups_reorder', ids);
      } else if (value === 'delete') {
        const n = labels().filter((l) => l.group_id === g.id).length;
        const yes = await dialogs.confirmDanger({
          title: t('labels.delete_title', { name: g.name }),
          lead: plural(n, 'labels.delete_text', 'labels.delete_text_one', 'labels.delete_text_none'),
          confirm: t('labels.delete'),
        });
        if (!yes) return;
        await call('label_group_delete', g.id);
        groups = groups.filter((x) => x.id !== g.id);
        pending = pending.filter((p) => p.group_id !== g.id);
        resolveIfDone();
        if (focus === g.id) focus = null;
        // not undoable (the confirmation says so): no step brings back a label of no group
        state.forgetLabelGroup(g.id);
      } else {
        return;
      }
    } catch (exc) {
      showText(errorText(exc));
    }
    refresh();
    drawPanel();
  }

  function replaceGroup(next) {
    groups = groups.map((x) => (x.id === next.id ? next : x));
  }

  // ---------------------------------------------------------------------------
  // The tab

  const element = h('div', { class: 'lbl-panel' });

  function drawPanel() {
    if (destroyed) return;
    const counts = new Map();
    for (const l of labels()) counts.set(l.group_id, (counts.get(l.group_id) || 0) + 1);
    const parts = [h('p', { class: 'lbl-intro', text: t('labels.intro') })];
    if (!loaded) {
      element.replaceChildren(...parts);
      return;
    }
    parts.push(h('label', { class: 'lbl-switch' },
      h('input', { type: 'checkbox', 'data-k': 'shown', props: { checked: view.shown }, on: { change: (e) => setView({ shown: e.target.checked }) } }),
      h('span', { text: t('labels.show') })));
    if (!groups.length) {
      parts.push(h('div', { class: 'lbl-empty' },
        h('p', { text: t('labels.empty') }),
        h('button', { type: 'button', class: 'btn btn-primary ed-small', on: { click: addStarters } }, icon('plus'), h('span', { text: t('labels.add_starters') })),
        h('p', { class: 'lbl-hint', text: t('labels.add_starters_hint') })));
    }
    const list = h('ul', { class: 'lbl-groups' });
    for (const g of groups) {
      const n = counts.get(g.id) || 0;
      const expanded = open.has(g.id);
      const name = h('button', {
        type: 'button', class: 'lbl-group-name', 'data-k': `name-${g.id}`, 'aria-pressed': String(focus === g.id), title: t('labels.focus', { name: g.name }),
        on: { click: () => {
          focus = focus === g.id ? null : g.id;
          if (focus && !view.shown) setView({ shown: true });
          afterDraw();
          drawPanel();
        } },
      }, swatch(g), h('span', { class: 'lbl-group-text', text: g.name }));
      // the number is seen; the sentence is read (a plain span's aria-label is not)
      const count = h('span', { class: 'lbl-count' },
        h('span', { 'aria-hidden': 'true', text: String(n) }),
        h('span', { class: 'visually-hidden', text: plural(n, 'labels.count', 'labels.count_one') }));
      const expand = h('button', {
        type: 'button', class: 'icon-btn lbl-expand', 'data-k': `expand-${g.id}`, 'aria-expanded': String(expanded), 'aria-label': t('labels.expand', { name: g.name }), title: t('labels.expand', { name: g.name }),
        on: { click: () => {
          if (expanded) open.delete(g.id);
          else open.add(g.id);
          drawPanel();
        } },
      }, icon(expanded ? 'chevron_down' : 'chevron_right'));
      const more = h('button', { type: 'button', class: 'icon-btn', 'data-k': `more-${g.id}`, 'aria-haspopup': 'menu', 'aria-label': t('labels.more', { name: g.name }), title: t('labels.more', { name: g.name }) }, icon('more'));
      more.addEventListener('click', () => groupMenu(g, more));
      const row = h('li', { class: `lbl-group${focus === g.id ? ' is-focus' : ''}` }, h('div', { class: 'lbl-group-row' }, expand, name, count, more));
      if (expanded) {
        const mine = labels().filter((l) => l.group_id === g.id);
        row.append(mine.length
          ? h('ul', { class: 'lbl-texts' }, mine.map((l) => h('li', {}, h('button', {
            type: 'button', class: 'lbl-text', title: t('labels.go_to', { text: l.text }), text: l.text,
            on: { click: () => goTo(l) },
          }))))
          : h('p', { class: 'lbl-hint', text: t('labels.none_here') }));
      }
      list.append(row);
    }
    if (groups.length) parts.push(list);
    parts.push(h('div', { class: 'lbl-actions' },
      h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: newGroup } }, icon('plus'), h('span', { text: t('labels.new_group') })),
      h('button', { type: 'button', class: 'btn btn-quiet ed-small', title: t('labels.suggest_hint'), on: { click: suggest } }, icon('spark'), h('span', { text: t('labels.suggest') }))));
    if (pending.length) {
      parts.push(h('div', { class: 'lbl-pending', role: 'group', 'aria-label': plural(pending.length, 'labels.pending', 'labels.pending_one') },
        h('p', { class: 'lbl-pending-title', text: plural(pending.length, 'labels.pending', 'labels.pending_one') }),
        h('ul', { class: 'lbl-texts' }, pending.map((p) => {
          const g = groupOf(p.group_id);
          return h('li', { class: 'lbl-pending-row' },
            swatch(g),
            h('button', { type: 'button', class: 'lbl-text', text: p.text, title: g ? g.name : '', on: { click: () => goTo(p) } }),
            h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('labels.accept_text', { text: p.text }), title: t('labels.accept'), on: { click: () => accept([p]) } }, icon('check')),
            h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('labels.reject_text', { text: p.text }), title: t('labels.reject'), on: { click: () => reject([p]) } }, icon('close')));
        })),
        h('div', { class: 'lbl-actions' },
          h('button', { type: 'button', class: 'btn btn-primary ed-small', on: { click: () => accept(pending.slice()) } }, icon('check'), h('span', { text: t('labels.confirm_all') })),
          h('button', { type: 'button', class: 'btn btn-quiet ed-small', on: { click: () => reject(pending.slice()) } }, h('span', { text: t('labels.reject_all') })))));
    }
    if (!isLetter()) {
      parts.push(h('label', { class: 'lbl-switch', title: t('labels.bands_hint') },
        h('input', { type: 'checkbox', 'data-k': 'bands', props: { checked: view.bands }, on: { change: (e) => setView({ bands: e.target.checked, ...(e.target.checked ? { shown: true } : {}) }) } }),
        h('span', { text: t('labels.bands') })));
    }
    // The control that had the focus keeps it (the tab is drawn again after each change).
    const had = element.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    element.replaceChildren(...parts);
    const same = had ? element.querySelector(`[data-k="${cssPath(had)}"]`) : null;
    if (same) same.focus({ preventScroll: true });
  }

  function goTo(item) {
    if (!view.shown) setView({ shown: true });
    const sheet = page.sheet();
    if (!sheet) return;
    const id = item.id || item.key;
    const el = sheet.querySelector(`.lbl[data-label="${cssPath(id)}"]`) || sheet.querySelector(`[data-path="${cssPath(item.path)}"]`);
    if (!el) return;
    const box = scroller.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    scroller.scrollTop += r.top - box.top - box.height / 3;
    el.classList.add('is-flash');
    setTimeout(() => el.classList.remove('is-flash'), 1600);
  }

  // ---------------------------------------------------------------------------
  // Labelling a selection: a small "Label" chip by the selection, then the popover

  const chip = h('button', { type: 'button', class: 'lbl-chip', hidden: true, 'aria-keyshortcuts': 'Meta+Shift+L', title: t('labels.pop.title') }, icon('tag'), h('span', { text: t('labels.button') }));
  chip.addEventListener('mousedown', (event) => event.preventDefault()); // keep the selection
  chip.addEventListener('click', () => openPop(chip));
  document.body.append(chip);
  let target = null; // {path, start, end, field, label?, suggestion?}

  function hideChip() {
    chip.hidden = true;
    target = null;
  }

  // What the selection (or the caret on a mark) would label, or null.
  function selectionTarget(anyView = false) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !(view.shown || anyView) || !loaded) return null;
    const range = sel.getRangeAt(0);
    const sheet = page.sheet();
    const node = range.startContainer.nodeType === Node.ELEMENT_NODE ? range.startContainer : range.startContainer.parentElement;
    const field = node && node.closest('[data-path]');
    if (!field || !sheet || !sheet.contains(field) || !field.contains(range.endContainer)) return null;
    const path = field.dataset.path;
    if (!rules.labelable(path, isLetter() ? 'letter' : 'resume')) return null;
    if (range.collapsed) {
      const span = node.closest('.lbl');
      if (!span || !field.contains(span)) return null;
      const label = labels().find((l) => l.id === span.dataset.label);
      const suggestion = pending.find((p) => p.key === span.dataset.label);
      return label || suggestion ? { path, field, label, suggestion } : null;
    }
    const offsets = rich.selectionOffsets(field);
    const text = rules.valueAt(state.get(), path);
    if (!offsets || typeof text !== 'string' || offsets.start === offsets.end) return null;
    const shown = rules.shownPositions(path, text);
    const a = Math.min(offsets.start, offsets.end);
    const b = Math.max(offsets.start, offsets.end);
    if (a >= shown.length) return null;
    const start = shown[a];
    const end = shown[Math.min(b, shown.length) - 1] + 1;
    const label = labels().find((l) => l.path === path && l.start <= start && l.end >= end);
    return { path, field, start, end, label };
  }

  let chipFrame = 0;
  function onSelection() {
    if (chipFrame) return;
    chipFrame = requestAnimationFrame(() => {
      chipFrame = 0;
      if (destroyed) return;
      const next = selectionTarget();
      if (!next) {
        if (!dialogs.isOpen()) hideChip();
        return;
      }
      target = next;
      const sel = window.getSelection();
      const rect = sel.rangeCount ? sel.getRangeAt(0).getBoundingClientRect() : next.field.getBoundingClientRect();
      const r = rect.width || rect.height ? rect : next.field.getBoundingClientRect();
      chip.hidden = false;
      chip.style.top = `${Math.round(Math.min(window.innerHeight - chip.offsetHeight - 8, r.bottom + 8))}px`;
      chip.style.left = `${Math.round(Math.max(8, Math.min(window.innerWidth - chip.offsetWidth - 8, r.left + r.width / 2 - chip.offsetWidth / 2)))}px`;
    });
  }
  document.addEventListener('selectionchange', onSelection);
  const onScroll = () => {
    if (!chip.hidden) onSelection();
  };
  scroller.addEventListener('scroll', onScroll);

  function onKey(event) {
    if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
    // Command+1…8 with words selected on the page: label them with that group at once (the
    // keys are left alone without a selection in a page field that can carry labels).
    // Only while the page field holding the selection has the focus (never from a <select> or
    // an input of a panel).
    if (!event.shiftKey && /^[1-8]$/.test(event.key) && !dialogs.isOpen()) {
      const g = groups[Number(event.key) - 1];
      const at = g ? selectionTarget(true) : null;
      if (!at || document.activeElement !== at.field || (at.start === undefined && !at.label && !at.suggestion)) return;
      event.preventDefault();
      labelWith(g, at);
      if (!view.shown) showForSession(); // so the new label is seen
      return;
    }
    if (!event.shiftKey || event.key.toLowerCase() !== 'l') return;
    const next = selectionTarget();
    if (!next) return;
    event.preventDefault();
    target = next;
    openPop(chip.hidden ? next.field : chip);
  }
  document.addEventListener('keydown', onKey);

  function result(res, okText) {
    if (!res.ok) showToast(res.reason, res.vars);
    else if (okText) showText(okText);
    return res.ok;
  }

  function labelWith(group, at) {
    if (at.suggestion) {
      accept([{ ...at.suggestion, group_id: group.id }]);
      return;
    }
    if (at.label) {
      result(state.apply({ type: 'setLabelGroup', id: at.label.id, groupId: group.id }));
      return;
    }
    const res = state.apply({ type: 'addLabel', path: at.path, start: at.start, end: at.end, groupId: group.id });
    if (result(res)) at.label = labels().find((l) => l.id === res.id);
  }

  function everyOccurrence(label) {
    const spots = rules.occurrences(state.get(), label.text);
    const items = spots.filter((s) => !labels().some((l) => l.path === s.path && l.start < s.end && s.start < l.end))
      .map((s) => ({ ...s, groupId: label.group_id }));
    if (!items.length) {
      showText(t('labels.every_none'));
      return;
    }
    const res = state.apply({ type: 'addLabels', items });
    if (!res.ok) {
      showToast(res.reason, res.vars);
      return;
    }
    const n = res.ids.length;
    showText(n ? plural(n, 'labels.every_done', 'labels.every_done_one') : t('labels.every_none'));
  }

  function openPop(anchor) {
    const at = target || selectionTarget();
    if (!at) return;
    const field = at.field;
    const restore = document.activeElement === field ? rich.selectionOffsets(field) : null;
    const current = at.label ? at.label.group_id : at.suggestion ? at.suggestion.group_id : null;
    const popover = dialogs.openPopover({
      anchor,
      label: t('labels.pop.title'),
      className: 'menu ed-menu lbl-pop',
      onClose: () => {
        hideChip();
        if (field.isConnected && restore) {
          field.focus({ preventScroll: true });
          rich.setSelectionOffsets(field, restore.start, restore.end);
        }
      },
      build: (close) => {
        const items = [];
        if (!groups.length) items.push(h('p', { class: 'lbl-hint', text: t('labels.pop.no_group') }));
        groups.forEach((g, i) => {
          items.push(h('button', {
            type: 'button', class: 'menu-item lbl-pop-item', role: 'menuitemradio', 'aria-checked': String(g.id === current),
            'aria-keyshortcuts': i < 8 ? `Meta+${i + 1}` : null,
            on: { click: () => { labelWith(g, at); close({ restoreFocus: false }); } },
          }, swatch(g), h('span', { text: g.name }),
          i < 8 ? h('kbd', { class: 'lbl-key', 'aria-hidden': 'true', text: `⌘${i + 1}` }) : null));
        });
        items.push(h('button', { type: 'button', class: 'menu-item', role: 'menuitem', on: { click: async () => {
          close({ restoreFocus: false });
          const g = await newGroup();
          if (g) labelWith(g, at);
        } } }, icon('plus'), h('span', { text: t('labels.new_group') })));
        if (at.suggestion) {
          items.push(h('button', { type: 'button', class: 'menu-item', role: 'menuitem', on: { click: () => { accept([at.suggestion]); close({ restoreFocus: false }); } } }, icon('check'), h('span', { text: t('labels.accept') })));
          items.push(h('button', { type: 'button', class: 'menu-item', role: 'menuitem', on: { click: () => { reject([at.suggestion]); close({ restoreFocus: false }); } } }, icon('close'), h('span', { text: t('labels.reject') })));
        }
        if (at.label) {
          items.push(h('button', { type: 'button', class: 'menu-item', role: 'menuitem', on: { click: () => { everyOccurrence(at.label); close({ restoreFocus: false }); } } }, icon('layers'), h('span', { text: t('labels.pop.every') })));
          items.push(h('button', { type: 'button', class: 'menu-item is-danger', role: 'menuitem', on: { click: () => {
            result(state.apply({ type: 'removeLabel', id: at.label.id }));
            close({ restoreFocus: false });
          } } }, icon('trash'), h('span', { text: t('labels.pop.remove') })));
        }
        return [h('p', { class: 'ed-pop-title', text: t('labels.pop.title') }), ...items];
      },
    });
    popover.element.setAttribute('role', 'menu');
    popover.element.addEventListener('keydown', (event) => {
      const buttons = Array.from(popover.element.querySelectorAll('button:not([disabled])'));
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const i = buttons.indexOf(document.activeElement);
        buttons[(i + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length].focus();
      } else if ((event.metaKey || event.ctrlKey) && /^[1-8]$/.test(event.key)) {
        const g = groups[Number(event.key) - 1];
        if (!g) return;
        event.preventDefault();
        labelWith(g, at);
        popover.close({ restoreFocus: false });
      }
    });
  }

  // ---------------------------------------------------------------------------
  // AI suggestions: pending marks, accepted one by one or all at once

  let pendingSeq = 0;

  function suggest() {
    if (!groups.length) {
      showText(t('labels.suggest_need_group'));
      return;
    }
    openAiPanel({
      task: 'suggest_labels',
      prepare: () => call('labels_suggest_prepare', state.get(), isLetter() ? 'letter' : 'resume'),
      onResult: async (value, proposalId) => {
        try {
          const found = await call('labels_suggest_check', proposalId, state.get());
          if (destroyed) return;
          if (proposal) reject(pending.slice()); // an earlier answer still open: its suggestions go
          const taken = labels().slice();
          pending = [];
          for (const s of found.suggestions || []) {
            const placed = groupOf(s.group_id) ? rules.settle(s, rules.valueAt(state.get(), s.path), taken) : null;
            if (!placed) continue;
            taken.push(placed);
            pending.push({ ...placed, key: `pending-${++pendingSeq}` });
          }
          proposal = { id: proposalId, accepted: false };
          resolveIfDone(); // nothing usable: rejected at once
          if (!pending.length) showText(t('labels.suggest_none'));
          else if (found.dropped) showText(t('labels.suggest_dropped', { n: found.dropped }));
          if (pending.length && !view.shown) setView({ shown: true });
          refresh();
          drawPanel();
        } catch (exc) {
          showText(errorText(exc));
        }
      },
    });
  }

  // Suggestions still on their words after edits: in place, or at the nearest copy of their
  // words (snapped) that no label and no other suggestion covers; otherwise they go.
  function followPending() {
    if (!pending.length) return;
    const content = state.get();
    const taken = labels().slice();
    const next = [];
    for (const p of pending) {
      const placed = rules.settle(p, rules.valueAt(content, p.path), taken);
      if (!placed) continue;
      taken.push(placed);
      next.push(placed);
    }
    pending = next;
    resolveIfDone();
  }

  // The AI's answer is decided once no suggestion is left: accepted when one was kept.
  let proposal = null; // {id, accepted}
  function resolveIfDone() {
    if (!proposal || pending.length) return;
    const done = proposal;
    proposal = null;
    call('labels_suggest_decide', done.id, done.accepted).catch((exc) => console.error(exc));
  }

  function accept(items) {
    const res = state.apply({ type: 'addLabels', items: items.map((p) => ({ path: p.path, start: p.start, end: p.end, groupId: p.group_id })) });
    if (!res.ok) showToast(res.reason, res.vars);
    else if (proposal && res.ids.length) proposal.accepted = true;
    const keys = new Set(items.map((p) => p.key));
    pending = pending.filter((p) => !keys.has(p.key));
    resolveIfDone();
    refresh();
    drawPanel();
  }

  function reject(items) {
    const keys = new Set(items.map((p) => p.key));
    pending = pending.filter((p) => !keys.has(p.key));
    resolveIfDone();
    refresh();
    drawPanel();
  }

  // ---------------------------------------------------------------------------
  // The tool row's switch, and following the document

  const toggle = h('button', {
    type: 'button', class: 'btn btn-quiet ed-tool lbl-toggle', 'aria-pressed': 'false', title: t('labels.show_hint'), 'aria-label': t('labels.show'),
  }, icon('tag'), h('span', { class: 'ed-tool-label', text: t('labels.tab') }));
  toggle.addEventListener('click', () => setView({ shown: !view.shown }));

  let panelTimer = null;
  const unsubscribe = state.subscribe(({ op, cause, changedSectionId }) => {
    if (destroyed) return;
    followPending();
    // Typing: the counts are drawn again once it pauses (the marks are, when the field is left).
    if (cause === 'apply' && op.source === 'page') {
      clearTimeout(panelTimer);
      panelTimer = setTimeout(drawPanel, 400);
      return;
    }
    if (changedSectionId !== 'labels' && view.shown && page.sheet()) afterDraw();
    drawPanel();
  });

  drawPanel();

  return {
    tab: { key: 'labels', label: t('labels.tab'), element },
    toggle,
    load,
    destroy() {
      // the editor closes or another document opens: an AI answer still open is decided now
      // (its suggestions are gone with this panel)
      pending = [];
      resolveIfDone();
      destroyed = true;
      clearTimeout(panelTimer);
      if (chipFrame) cancelAnimationFrame(chipFrame);
      unsubscribe();
      document.removeEventListener('selectionchange', onSelection);
      document.removeEventListener('keydown', onKey);
      scroller.removeEventListener('scroll', onScroll);
      chip.remove();
      page.setLabels(null);
    },
  };
}
