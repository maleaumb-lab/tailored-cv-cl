// The Job Spotter view: offers the user brings in (pasted or from files), scored against what
// they want, ranked, and followed from New to Applied. Two views (Table, Cards; remembered per
// profile), filters (stage, minimum score, text), an offer sheet beside the list, bulk actions.
// The app never searches job sites by itself: offers come in only by paste and by file.
//
// renderSpotter({state, go, setAi}) -> the view. Offer text and AI text: textContent only.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, formatNumber, t } from '../i18n.js';
import { openAiPanel } from '../ai_panel.js';
import { createProgress, isFinal, watchTask } from '../progress.js';
import { confirmModal, openApplicationForm } from '../analytics/application_form.js';
import { intakeCard } from './intake.js';
import { createCards, createTable } from './offer_list.js';
import { renderSheet } from './offer_sheet.js';
import { openTargets } from './targets.js';
import { debounce, filterOffers, indexOffers, LIMITS, MIN_SCORES, sortOffers, STAGE_FILTERS } from './spotter_logic.js';

const SEARCH_DELAY_MS = 150;

// What the view remembers while the app runs, for one profile at a time.
const FRESH = { stage: 'active', minScore: 0, query: '', sort: { key: 'score', dir: 'desc' }, openId: null, intake: false };
const memory = { profileId: null, ...FRESH };
let current = null; // {cleanup: [fn]}

export function leaveSpotter() {
  if (!current) return;
  for (const fn of current.cleanup) fn();
  current = null;
}

function segmented(name, options, value, onChange) {
  const group = h('div', { class: 'segmented sp-seg', role: 'radiogroup', 'aria-label': t(`spotter.${name}.label`) });
  for (const option of options) {
    const id = `sp-${name}-${option}`;
    group.append(
      h('input', { type: 'radio', name: `sp-${name}`, id, value: option, props: { checked: option === value },
        on: { change: () => onChange(option) } }),
      h('label', { for: id, text: t(`spotter.${name}.${option}`) }));
  }
  return group;
}

export function renderSpotter(ctx) {
  leaveSpotter();
  const me = { cleanup: [] };
  current = me;
  const live = () => current === me;
  const profileId = ctx.state.active ? ctx.state.active.id : null;
  if (memory.profileId !== profileId) Object.assign(memory, FRESH, { profileId });

  const heading = h('h1', { class: 'view-title', tabindex: '-1', text: t('spotter.title') });
  const root = h('section', { class: 'view sp-view' },
    h('header', { class: 'view-head sp-head' }, h('div', { class: 'sp-head-text' }, heading, h('p', { class: 'view-subtitle', text: t('spotter.lead') }))),
    h('div', { class: 'sp-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));

  if (!profileId) {
    root.lastChild.replaceWith(h('p', { class: 'sp-empty', text: t('spotter.no_profile') }));
    return root;
  }

  call('spotter_overview')
    .then((data) => { if (live()) build(root, data, ctx, me, live); })
    .catch((exc) => {
      if (live()) root.lastChild.replaceWith(h('p', { class: 'field-error', role: 'alert', text: errorText(exc) }));
    });
  return root;
}

// The ranked list comes in pages (spotter_list): the first page is given, the others are asked
// for one after the other. An offer met twice (the list changed between two pages) is kept once.
export async function loadPages(first) {
  const seen = new Set();
  const out = [];
  const take = (page) => {
    for (const offer of page.offers || []) {
      if (seen.has(offer.id)) continue;
      seen.add(offer.id);
      out.push(offer);
    }
  };
  let page = first || (await call('spotter_list', 0));
  take(page);
  for (let n = 1; n < (page.pages || 1); n += 1) {
    page = await call('spotter_list', n);
    take(page);
  }
  return out;
}

// An offer changed alone (stage, fields, note): it replaces its row where it is, keeping the
// "more like this" adjustment the last full ranking gave it.
export function replaceOffer(offers, updated) {
  const index = offers.findIndex((o) => o.id === updated.id);
  const before = index >= 0 ? offers[index] : null;
  const row = { ...updated };
  delete row.description;
  row.adjustment = before ? before.adjustment || 0 : 0;
  row.adjust_reasons = before ? before.adjust_reasons || [] : [];
  if (!row.excerpt && before) row.excerpt = before.excerpt;
  const base = typeof row.ai_score === 'number' ? row.ai_score : row.quick_score;
  row.rank_score = typeof base === 'number' ? Math.max(0, Math.min(100, base + row.adjustment)) : null;
  indexOffers([row]);
  if (index >= 0) offers[index] = row;
  else offers.push(row);
  return row;
}

const BULK_BATCH = 2000; // the most ids one call may name (job_spotter.MAX_IDS)

function build(root, data, ctx, me, live) {
  const firstPage = data.page || { offers: [], total: 0, pages: 1 };
  let offers = indexOffers(firstPage.offers || []);
  let settings = data.settings || { targets: {}, resume_id: null, view: 'table' };
  const resumes = data.resumes || [];
  const selected = new Set();
  let shown = [];
  let sheetOffer = null;

  const notice = h('p', { class: 'sp-notice', role: 'status' });
  const say = (text) => { notice.textContent = text; };

  // ----- header actions -----
  const addButton = h('button', { type: 'button', class: 'btn btn-primary', 'aria-expanded': 'false' }, icon('plus'), h('span', { text: t('spotter.add') }));
  const targetsButton = h('button', { type: 'button', class: 'btn' }, icon('settings'), h('span', { text: t('spotter.targets.open') }));
  const rateTop = h('button', { type: 'button', class: 'btn' }, icon('spark'), h('span', { text: t('spotter.ai.top', { count: formatNumber(LIMITS.ai) }) }));
  const viewSwitch = segmented('view', ['table', 'cards'], settings.view === 'cards' ? 'cards' : 'table', (view) => {
    settings.view = view;
    call('spotter_set_view', view).catch(() => {});
    mountList();
  });
  root.querySelector('.sp-head').append(h('div', { class: 'sp-head-actions' }, viewSwitch, rateTop, targetsButton, addButton));

  // ----- intake -----
  const intakeHost = h('div', { class: 'sp-intake-host' });
  const intake = intakeCard({
    onAdded: (added) => {
      if (added.length) reload({ top: true });
    },
    onClose: () => showIntake(false),
  });
  function showIntake(on) {
    memory.intake = on;
    intakeHost.replaceChildren(on ? intake.element : '');
    addButton.setAttribute('aria-expanded', on ? 'true' : 'false');
  }
  addButton.addEventListener('click', () => {
    showIntake(!memory.intake);
    if (memory.intake) intake.focus();
  });

  // ----- filters -----
  const stage = h('select', { class: 'field sp-filter', id: 'sp-filter-stage' },
    STAGE_FILTERS.map((s) => h('option', { value: s, text: t(`spotter.filter.${s}`), props: { selected: s === memory.stage } })));
  const minScore = h('select', { class: 'field sp-filter', id: 'sp-filter-score' },
    MIN_SCORES.map((n) => h('option', { value: String(n), text: n ? t('spotter.filter.min', { score: formatNumber(n) }) : t('spotter.filter.any_score'),
      props: { selected: n === memory.minScore } })));
  const search = h('input', { class: 'field sp-search', id: 'sp-search', type: 'search', autocomplete: 'off', spellcheck: 'false',
    placeholder: t('spotter.filter.search_placeholder'), props: { value: memory.query } });
  const count = h('p', { class: 'sp-count', 'aria-live': 'polite' });
  const filters = h('div', { class: 'sp-filters' },
    h('label', { class: 'sp-filter-label' }, h('span', { text: t('spotter.filter.stage') }), stage),
    h('label', { class: 'sp-filter-label' }, h('span', { text: t('spotter.filter.score') }), minScore),
    h('label', { class: 'sp-filter-label sp-filter-search' }, h('span', { class: 'visually-hidden', text: t('spotter.filter.search') }), search),
    count);
  stage.addEventListener('change', () => { memory.stage = stage.value; refresh({ top: true }); });
  minScore.addEventListener('change', () => { memory.minScore = Number(minScore.value) || 0; refresh({ top: true }); });
  const onSearch = debounce(() => { memory.query = search.value; refresh({ top: true }); }, SEARCH_DELAY_MS);
  search.addEventListener('input', onSearch);
  me.cleanup.push(() => onSearch.cancel());

  // ----- selection -----
  const selectionText = h('span', { class: 'sp-selection-text' });
  const bulk = (labelKey, run, danger = false) => {
    const b = h('button', { type: 'button', class: `btn${danger ? ' btn-quiet' : ''}`, text: t(labelKey) });
    b.addEventListener('click', run);
    return b;
  };
  const selectionBar = h('div', { class: 'sp-selection', role: 'region', 'aria-label': t('spotter.selection.label'), hidden: true },
    selectionText,
    bulk('spotter.selection.ai', () => rateWithAi(shown.filter((o) => selected.has(o.id)).map((o) => o.id))),
    bulk('spotter.selection.archive', () => archive(Array.from(selected))),
    bulk('spotter.selection.delete', () => removeOffers(Array.from(selected)), true),
    bulk('spotter.selection.clear', () => { selected.clear(); refresh(); }, true));
  function showSelection() {
    for (const id of Array.from(selected)) if (!offers.some((o) => o.id === id)) selected.delete(id);
    selectionBar.hidden = selected.size === 0;
    selectionText.textContent = t(selected.size === 1 ? 'spotter.selection.one' : 'spotter.selection.many', { count: formatNumber(selected.size) });
  }

  // ----- the list and the sheet -----
  const listHost = h('div', { class: 'sp-list-host' });
  const sheetHost = h('div', { class: 'sp-sheet-host' });
  const main = h('div', { class: 'sp-main' }, listHost, sheetHost);
  const listEvents = {
    onOpen: (id) => openSheet(id),
    onToggle: (id, on) => { if (on) selected.add(id); else selected.delete(id); showSelection(); list.setRows(shown); },
    isSelected: (id) => selected.has(id),
    onSort: (sort) => { memory.sort = sort; refresh(); },
    onSelectAll: (on) => { for (const o of shown) { if (on) selected.add(o.id); else selected.delete(o.id); } showSelection(); list.setRows(shown); },
  };
  let list = null;
  function mountList() {
    list = settings.view === 'cards' ? createCards(listEvents) : createTable(listEvents);
    listHost.replaceChildren(list.element);
    refresh({ top: true });
  }

  const empty = h('div', { class: 'card sp-empty-state' },
    h('h2', { class: 'sp-empty-title', text: t('spotter.empty.title') }),
    h('p', { text: t('spotter.empty.text') }));
  const nothingShown = h('p', { class: 'sp-empty', text: t('spotter.filter.nothing') });

  function refresh({ top = false } = {}) {
    shown = sortOffers(filterOffers(offers, memory), memory.sort);
    const total = offers.length;
    count.textContent = shown.length === total
      ? t(total === 1 ? 'spotter.count.one' : 'spotter.count.many', { count: formatNumber(total) })
      : t('spotter.count.filtered', { shown: formatNumber(shown.length), total: formatNumber(total) });
    empty.hidden = total > 0;
    filters.hidden = total === 0;
    nothingShown.hidden = total === 0 || shown.length > 0;
    listHost.hidden = total === 0;
    rateTop.disabled = total === 0;
    showSelection();
    list.setRows(shown, { sort: memory.sort, openId: memory.openId, top });
  }

  async function reload({ top = false } = {}) {
    try {
      offers = indexOffers(await loadPages());
    } catch (exc) {
      say(errorText(exc));
      return;
    }
    if (!live()) return;
    if (!memory.openId || !offers.some((o) => o.id === memory.openId)) closeSheet(false);
    refresh({ top });
    if (memory.openId) await openSheet(memory.openId, { focus: false });
  }

  function closeSheet(focusRow = true) {
    const id = memory.openId;
    memory.openId = null;
    sheetOffer = null;
    sheetHost.replaceChildren();
    main.classList.remove('has-sheet');
    if (list) list.setRows(shown, { openId: null });
    if (focusRow && id) {
      list.reveal(id);
      const button = listHost.querySelector(`[data-id="${id}"] .sp-open, [data-id="${id}"] .sp-card-title`);
      if (button) button.focus();
    }
  }

  async function openSheet(id, { focus = true } = {}) {
    let offer;
    try {
      offer = await call('spotter_get', id);
    } catch (exc) {
      say(errorText(exc));
      if (exc && exc.code === 'not_found') reload();
      return;
    }
    if (!live()) return;
    memory.openId = id;
    sheetOffer = offer;
    sheetHost.replaceChildren(renderSheet(offer, { onClose: () => closeSheet(true), act }));
    main.classList.add('has-sheet');
    list.setRows(shown, { openId: id });
    if (focus) {
      const title = sheetHost.querySelector('.sp-sheet-title');
      if (title) title.focus({ preventScroll: true });
    }
  }

  // One offer changed alone: its row is replaced where it is (no full reload), and its sheet
  // shows the new state.
  function changed(updated) {
    if (!live() || !updated) return;
    replaceOffer(offers, updated);
    refresh();
    if (memory.openId === updated.id && updated.description !== undefined) {
      sheetOffer = updated;
      sheetHost.replaceChildren(renderSheet(updated, { onClose: () => closeSheet(true), act }));
    }
  }

  // ----- actions -----
  function resumeForLetter() {
    if (settings.resume_id && resumes.some((d) => d.id === settings.resume_id)) return settings.resume_id;
    return resumes.length ? resumes[0].id : null;
  }

  async function markApplied(offer) {
    const result = await call('spotter_mark_applied', offer.id);
    changed(result.offer);
    if (!result.needs_form) {
      say(t('spotter.applied.sent'));
      return;
    }
    say(t('spotter.applied.record'));
    openApplicationForm({
      preset: { company: offer.company || '', role: offer.title || '', language: offer.language || '', status: 'sent' },
      onSaved: async (application) => {
        try {
          changed(await call('spotter_link_application', offer.id, application.id));
          say(t('spotter.applied.recorded'));
        } catch (exc) {
          say(errorText(exc));
        }
      },
    });
  }

  async function act(name, offer, element, value) {
    if (name === 'tailor') {
      const { job_ad_id: jobAdId } = await call('spotter_tailor', offer.id);
      ctx.go('tailor', { jobAdId });
    } else if (name === 'letter') {
      const letter = await call('spotter_letter', offer.id, resumeForLetter());
      ctx.go('letter_editor', { documentId: letter.id });
    } else if (name === 'applied') {
      await markApplied(offer);
    } else if (name === 'stage') {
      changed(await call('spotter_set_stage', offer.id, value));
    } else if (name === 'preference') {
      await call('spotter_set_preference', offer.id, value);
      say(t(value === 'none' ? 'spotter.preference.cleared' : `spotter.preference.${value}`));
      await reload();
    } else if (name === 'save') {
      changed(await call('spotter_update', offer.id, value));
    } else if (name === 'open') {
      await call('spotter_open_link', offer.id);
    } else if (name === 'ai') {
      rateWithAi([offer.id]);
    } else if (name === 'archive') {
      await archive([offer.id]);
    } else if (name === 'delete') {
      removeOffers([offer.id]);
    }
  }

  // A bulk call names at most 2,000 offers: more are sent in batches.
  async function inBatches(name, ids, key) {
    let total = 0;
    for (let start = 0; start < ids.length; start += BULK_BATCH) {
      let done;
      try {
        done = await call(name, ids.slice(start, start + BULK_BATCH));
      } catch (exc) {
        // the batches before this one are done: the list is read again so it shows them,
        // then the error is said
        if (start > 0 && live()) await reload();
        throw exc;
      }
      total += Number(done[key]) || 0;
    }
    return total;
  }

  async function archive(ids) {
    if (!ids.length) return;
    try {
      const archived = await inBatches('spotter_archive', ids, 'archived');
      const gone = new Set(ids);
      for (const offer of offers) if (gone.has(offer.id)) offer.stage = 'archived';
      for (const id of ids) selected.delete(id);
      say(t(archived === 1 ? 'spotter.archived_one' : 'spotter.archived_many', { count: formatNumber(archived) }));
      refresh();
      if (memory.openId && gone.has(memory.openId)) openSheet(memory.openId, { focus: false });
    } catch (exc) {
      say(errorText(exc));
    }
  }

  function removeOffers(ids) {
    if (!ids.length) return;
    confirmModal({
      title: t(ids.length === 1 ? 'spotter.delete.title_one' : 'spotter.delete.title_many', { count: formatNumber(ids.length) }),
      text: t('spotter.delete.text'),
      confirmLabel: t('spotter.delete.confirm'),
      onConfirm: async () => {
        const deleted = await inBatches('spotter_delete', ids, 'deleted');
        const gone = new Set(ids);
        for (const id of ids) selected.delete(id);
        if (gone.has(memory.openId)) closeSheet(false);
        say(t(deleted === 1 ? 'spotter.deleted_one' : 'spotter.deleted_many', { count: formatNumber(deleted) }));
        if (!live()) return;
        offers = offers.filter((o) => !gone.has(o.id));
        refresh();
      },
    });
  }

  function rateWithAi(ids) {
    if (!ids.length) return;
    const batch = ids.slice(0, LIMITS.ai);
    if (ids.length > batch.length) say(t('spotter.ai.first_ten', { count: formatNumber(LIMITS.ai) }));
    openAiPanel({
      task: 'score_offers',
      prepare: () => call('spotter_ai_prepare', batch),
      onResult: async (value, proposalId) => {
        try {
          const done = await call('spotter_ai_apply', proposalId);
          say(t(done.rated.length === 1 ? 'spotter.ai.rated_one' : 'spotter.ai.rated_many', { count: formatNumber(done.rated.length) }));
          if (live()) await reload(); // an AI score moves the offer in the ranking
        } catch (exc) {
          say(errorText(exc));
        }
      },
    });
  }

  rateTop.addEventListener('click', () => rateWithAi(shown.filter((o) => o.stage !== 'archived').map((o) => o.id)));
  targetsButton.addEventListener('click', () => openTargets({
    settings, resumes,
    onSaved: (saved) => {
      settings = Object.assign({}, settings, saved.settings);
      say(t('spotter.targets.saved'));
      if (saved.task_id) followRescore(saved.task_id);
    },
  }));

  // Scoring every offer again runs in the background, a few offers at a time: the list stays
  // usable, the app's progress bar shows how far it is, and the list is read again at the end.
  const rescoreHost = h('div', { class: 'sp-rescore', hidden: true });
  let rescoreWatch = null;
  me.cleanup.push(() => { if (rescoreWatch) rescoreWatch.stop(); });
  function followRescore(taskId) {
    if (rescoreWatch) rescoreWatch.stop();
    rescoreHost.hidden = false;
    const progress = createProgress(rescoreHost, { onRetry: followRescore });
    progress.update({ id: taskId, state: 'indeterminate', stage: 'spotter.rescore.stage', fill: 0 });
    rescoreWatch = watchTask(taskId, async (task) => {
      progress.update(task);
      if (!isFinal(task) || !live()) return;
      if (task.state === 'complete') {
        await reload();
        if (live()) setTimeout(() => { if (live()) rescoreHost.hidden = true; }, 1500);
      }
    }, (exc) => { rescoreHost.hidden = true; say(errorText(exc)); });
  }

  // Escape closes the sheet (when no dialog is open above it).
  const onKey = (event) => {
    if (event.key === 'Escape' && sheetOffer && !document.querySelector('.dialog-backdrop')) {
      event.preventDefault();
      closeSheet(true);
    }
  };
  root.addEventListener('keydown', onKey);

  root.querySelector('.sp-loading').replaceWith(h('div', { class: 'sp-body' }, notice, rescoreHost, empty, intakeHost, filters, selectionBar, nothingShown, main));
  mountList();
  showIntake(memory.intake || (firstPage.total || 0) === 0);
  if (memory.openId && offers.some((o) => o.id === memory.openId)) openSheet(memory.openId, { focus: false });
  else memory.openId = null;
  if ((firstPage.pages || 1) > 1) {
    loadPages(firstPage).then((all) => {
      if (!live()) return;
      offers = indexOffers(all);
      refresh();
    }).catch((exc) => { if (live()) say(errorText(exc)); });
  }
  if (data.rescore_task) {
    call('task_get', data.rescore_task).then((task) => {
      if (live() && !isFinal(task)) followRescore(data.rescore_task);
    }).catch(() => {});
  }
}
