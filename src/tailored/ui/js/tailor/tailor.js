// The Tailor screen: one screen, three steps.
//   1. The job: the ad (pasted, from a file, or dropped), with company, role, industry and
//      language guessed by Python and correctable here.
//   2. Your angle: the résumé to start from, what to emphasise, the angle, notes, and which Your
//      Data topics to add. "Tailor my résumé" sends one request through the AI panel (Connected
//      or Copy-paste mode: the same panel).
//   3. The result: what changed, the facts to check, the gaps, and "Open in the editor".
//
// Write a cover letter for a job ad: step 2 starts with "What do you want?" (Résumé, Cover
// letter, Both); a letter adds its own fields (the letter for the layout, up to two letters as
// examples of tone, a hook, the length, the language). One request for Both. The result shows
// the letter too, its facts to check and a word when it runs onto a second page; "Both" with
// one part refused keeps the other and asks again only for that part.
//
// renderTailor({state, params, go, setAi}): params.jobAdId (an ad just added), params.tailoringId
// (Continue from Home), params.baseDocumentId (from the editor), params.cut (the ad was cut),
// params.choice ('letter' from the Cover Letter Editor's New menu or a finished résumé).
// AI text is shown with textContent only.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { openAiPanel } from '../ai_panel.js';
import { adInput } from './job_ad_card.js';
import { factLine, factNote } from './facts_notice.js';
import * as logic from './tailor_logic.js';
import { sentBar } from '../analytics/mark_sent.js'; // Analytics: Mark as sent
import * as render from '../doc/render.js'; // the letter measured as it prints (one page?)
import { docFolders, docLine, docTooltip, fold, folderName, groupedOptions, langTag, matchesFolded, searchText } from '../doc_folders.js';

let current = null; // {cleanup: []}

export function leaveTailor() {
  if (!current) return;
  for (const fn of current.cleanup) fn();
  current = null;
}

// ---------- small parts ----------

function field({ id, label, hint, control, error }) {
  return h(
    'div',
    { class: 'tailor-field' },
    h('label', { class: 'edit-label', for: id, text: label }),
    control,
    hint ? h('p', { class: 'tailor-hint', text: hint }) : null,
    error || null
  );
}

function notice(text, tone = 'info', ...extra) {
  return h(
    'div',
    { class: `notice tailor-notice is-${tone}`, role: tone === 'error' ? 'alert' : 'status' },
    h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon(tone === 'error' ? 'alert' : 'spark')),
    h('div', { class: 'tailor-notice-body' }, h('p', { text }), ...extra)
  );
}

function panel(titleText, leadText, ...content) {
  return h(
    'section',
    { class: 'card tailor-panel' },
    h('h2', { class: 'tailor-panel-title', tabindex: '-1', text: titleText }),
    leadText ? h('p', { class: 'tailor-panel-lead', text: leadText }) : null,
    ...content
  );
}

function stepper(step) {
  const items = [1, 2, 3].map((n) =>
    h(
      'li',
      {
        class: `tailor-step${n === step ? ' is-current' : ''}${n < step ? ' is-done' : ''}`,
        'aria-current': n === step ? 'step' : null,
      },
      h('span', { class: 'tailor-step-number', 'aria-hidden': 'true' }, n < step ? icon('check') : String(n)),
      h('span', { class: 'tailor-step-label', text: t(`tailor.step.${n}`) })
    )
  );
  return h('ol', { class: 'tailor-steps', 'aria-label': t('tailor.steps_label') }, items);
}

// ---------- the result (exported for the tests) ----------

function list(className, items) {
  return h('ul', { class: className }, items);
}

function block(titleText, ...content) {
  return h('section', { class: 'tailor-block' }, h('h3', { class: 'tailor-block-title', text: titleText }), ...content);
}

// The letter part of a result: its Open button, a word when it runs onto a second page (pages
// given once measured), its facts to check. Exported for the tests.
// The voice examples to tick (``state``: {base_letter_id, voice_ids}, changed in place). The
// base letter's box is off and unticked with a short note: its text is never sent, so it
// cannot be an example of tone. Call ``sync`` after the base letter changes.
//
// Many letters: a collapsed section (one line: what is ticked, and Choose… / Change…) that opens
// on a directory of folders by industry (doc_folders.js), each collapsed, with a filter on top.
// Returns {element, sync}. Opens collapsed every time.
let tonePanels = 0;
export function voicePicker(letters, state) {
  const rows = []; // {doc, box, note, label, item, text}
  const folderParts = []; // {head, list, ticked, li, rows, open}
  const summary = h('span', { class: 'tailor-tone-summary' });
  const toggleText = h('span');
  tonePanels += 1;
  const panelId = `tailor-tone-panel-${tonePanels}`;
  const toggle = h('button', { type: 'button', class: 'btn btn-quiet tailor-tone-toggle', 'aria-expanded': 'false', 'aria-controls': panelId }, toggleText);
  const filter = h('input', { type: 'search', class: 'field tailor-tone-filter', placeholder: t('tailor.tone.filter'), 'aria-label': t('tailor.tone.filter'), autocomplete: 'off', spellcheck: 'false' });
  const empty = h('p', { class: 'tailor-hint tailor-tone-empty', role: 'status', text: t('tailor.tone.no_match'), props: { hidden: true } });
  const byId = new Map();
  let query = ''; // the filter, folded

  const sync = () => {
    state.voice_ids = logic.withBase(state.voice_ids, state.base_letter_id);
    for (const row of rows) {
      const isBase = row.doc.id === state.base_letter_id;
      row.box.disabled = isBase;
      row.box.checked = state.voice_ids.includes(row.doc.id);
      row.note.hidden = !isBase;
      row.label.classList.toggle('is-base', isBase);
    }
    for (const f of folderParts) {
      const count = f.rows.filter((row) => row.box.checked).length;
      f.ticked.textContent = count ? t(logic.plural('tailor.tone.folder_ticked', count), { count }) : '';
      f.ticked.hidden = !count;
    }
    const names = state.voice_ids.map((id) => byId.get(id)).filter(Boolean).map(docLine);
    summary.textContent = names.length ? t('tailor.tone.ticked', { names: names.join(' · ') }) : t('tailor.tone.none');
    summary.classList.toggle('is-empty', !names.length);
    showToggle();
  };

  const panelBox = h('div', { class: 'tailor-tone-panel', id: panelId, props: { hidden: true } });
  function showToggle() {
    const open = !panelBox.hidden;
    toggle.setAttribute('aria-expanded', String(open));
    toggleText.textContent = open ? t('tailor.tone.hide') : t(state.voice_ids.length ? 'tailor.tone.change' : 'tailor.tone.choose');
  }
  toggle.addEventListener('click', () => {
    panelBox.hidden = !panelBox.hidden;
    showToggle();
  });

  const setOpen = (f, open) => {
    f.list.hidden = !open;
    f.head.setAttribute('aria-expanded', String(open));
    f.li.classList.toggle('is-open', open);
  };

  const folders = docFolders(letters).map((folder, n) => {
    const listId = `${panelId}-f${n}`;
    const f = { rows: [], open: false, filterOpen: null };
    const items = folder.docs.map((d) => {
      byId.set(d.id, d);
      const id = `tailor-voice-${d.id}`;
      const box = h('input', { type: 'checkbox', id, value: d.id, props: { checked: state.voice_ids.includes(d.id) } });
      const note = h('span', { class: 'tailor-voice-base', text: t('tailor.letter.voice_is_base') });
      box.addEventListener('change', () => {
        state.voice_ids = logic.toggleVoice(state.voice_ids, d.id, box.checked, state.base_letter_id);
        sync();
      });
      const tag = langTag(d);
      const label = h('label', { class: 'tailor-voice', for: id, title: docTooltip(d) }, box,
        h('span', { class: 'tailor-voice-name', text: docLine(d) }),
        tag ? h('span', { class: 'tailor-lang-tag', text: tag }) : null,
        note);
      const item = h('li', { class: 'tailor-folder-item' }, label);
      const row = { doc: d, box, note, label, item, text: searchText(d) };
      rows.push(row);
      f.rows.push(row);
      return item;
    });
    f.ticked = h('span', { class: 'tailor-folder-ticked' });
    f.head = h('button', { type: 'button', class: 'tailor-folder-head', 'aria-expanded': 'false', 'aria-controls': listId },
      h('span', { class: 'tailor-folder-chevron', 'aria-hidden': 'true' }, icon('chevron_right')),
      h('span', { class: 'tailor-folder-icon', 'aria-hidden': 'true' }, icon('folder')),
      h('span', { class: 'tailor-folder-name', text: folderName(folder) }),
      h('span', { class: 'tailor-folder-count', text: `· ${folder.docs.length}` }),
      f.ticked);
    f.list = h('ul', { class: 'tailor-folder-items', id: listId, props: { hidden: true } }, items);
    f.li = h('li', { class: 'tailor-folder' }, f.head, f.list);
    f.head.addEventListener('click', () => {
      const open = f.list.hidden;
      setOpen(f, open);
      // Without a filter: the state the folder goes back to after one. While filtering: kept
      // for the next keystrokes of the same filter.
      if (query) f.filterOpen = open;
      else f.open = open;
    });
    folderParts.push(f);
    return f.li;
  });

  // Filtering: only the matching letters and their folders, opened; cleared: as before.
  // A folder opened or closed by hand while filtering stays so until the filter is cleared.
  filter.addEventListener('input', () => {
    query = fold(filter.value); // folded once per keystroke
    let any = false;
    for (const f of folderParts) {
      let shown = 0;
      for (const row of f.rows) {
        const match = matchesFolded(row.text, query);
        row.item.hidden = !match;
        if (match) shown += 1;
      }
      f.li.hidden = !shown;
      any = any || shown > 0;
      if (!query) f.filterOpen = null;
      setOpen(f, query ? shown > 0 && f.filterOpen !== false : f.open);
    }
    empty.hidden = any;
  });

  panelBox.append(
    h('p', { class: 'tailor-hint', text: t('tailor.letter.voice_hint') }),
    letters.length > 5 ? filter : null,
    h('ul', { class: 'tailor-folders' }, folders),
    empty);
  const element = h('div', { class: 'tailor-tone' },
    h('div', { class: 'tailor-tone-bar' }, summary, toggle),
    panelBox);
  sync();
  return { element, sync };
}

// One fact to check of the result: its line, the AI's text around it, and "Add a note".
function checkItem(c, saveNote) {
  const note = factNote(c, { save: saveNote });
  return h('li', { class: 'tailor-check' },
    h('span', { class: 'tailor-check-fact', text: factLine(c) }),
    c.snippet ? h('span', { class: 'tailor-check-snippet selectable', text: c.snippet }) : null,
    note ? h('div', { class: 'tailor-check-actions' }, note.button) : null,
    note ? note.panel : null);
}

export function letterBlock(record, { onOpenLetter, pages = 1, saveNote }) {
  const checks = logic.letterChecks(record);
  const open = h('button', { type: 'button', class: 'btn tailor-open-letter' }, icon('letter'), h('span', { text: t('tailor.letter.open') }));
  open.addEventListener('click', () => onOpenLetter(record.letter_document_id));
  const words = record.letter && Number(record.letter.words);
  const pagesBox = h('div', { class: 'tailor-letter-pages' });
  showLetterPages(pagesBox, pages, () => onOpenLetter(record.letter_document_id));
  return h(
    'section',
    { class: `tailor-block tailor-letter${checks.length ? ' has-checks' : ''}` },
    h('div', { class: 'tailor-letter-head' },
      h('h3', { class: 'tailor-block-title', text: t('tailor.letter.result_title') }),
      open),
    words ? h('p', { class: 'tailor-block-lead', text: t('tailor.letter.words', { count: words }) }) : null,
    pagesBox,
    h('h4', { class: 'tailor-letter-checks-title', text: checks.length ? t('tailor.result.checks_title', { count: checks.length }) : t('tailor.result.checks_none_title') }),
    h('p', { class: 'tailor-block-lead', text: checks.length ? t('tailor.letter.checks_lead') : t('tailor.letter.no_checks') }),
    checks.length ? list('tailor-check-list', checks.map((c) => checkItem(c, saveNote))) : null
  );
}

// The second-page word inside a letter block (filled again once the letter is measured).
export function showLetterPages(box, pages, onOpen) {
  if (!(pages > 1)) {
    box.replaceChildren();
    return;
  }
  const open = h('button', { type: 'button', class: 'btn btn-quiet' }, h('span', { text: t('tailor.result.open') }));
  open.addEventListener('click', onOpen);
  box.replaceChildren(notice(t('tailor.letter.second_page', { pages }), 'info', h('div', { class: 'tailor-notice-actions' }, open)));
}

// How many pages a letter prints on, drawn out of sight in `box` (as the PDF: hidden blocks out).
export function letterPages(content, template, box) {
  const sheet = render.renderDocument(content, template || 'classic', {});
  box.replaceChildren(sheet);
  const { pages } = render.layoutPages(sheet);
  box.replaceChildren();
  return pages;
}

export function resultView(record, { onOpen, onOpenLetter = () => {}, onRetry = null, onWriteLetter = null, letterPagesCount = 1, saveNote }) {
  const summary = record.summary || {};
  const checks = Array.isArray(record.checks) ? record.checks : [];
  const gaps = Array.isArray(record.gaps) ? record.gaps : [];
  const kept = Array.isArray(summary.kept_fields) ? summary.kept_fields : [];
  const placeholders = Array.isArray(summary.placeholders) ? summary.placeholders : [];
  const removed = Array.isArray(summary.removed) ? summary.removed : [];
  const dropped = Array.isArray(summary.dropped) ? summary.dropped : [];
  const restored = Array.isArray(summary.restored_hidden) ? summary.restored_hidden : [];
  const changes = Array.isArray(summary.changes) ? summary.changes : [];
  const repairs = Array.isArray(summary.repair_notes) ? summary.repair_notes : [];
  const ad = logic.adTitle(record.job_ad);
  const parts = logic.partsOf(record);
  const resumeDone = parts.resume === 'done' || (!record.parts && Boolean(record.result_document_id));
  const letterDone = parts.letter === 'done';
  const titleKey = parts.retry ? 'tailor.result.title_partial'
    : resumeDone && letterDone ? 'tailor.result.title_both'
      : letterDone ? 'tailor.result.title_letter' : 'tailor.result.title_ready';
  const leadKey = resumeDone && letterDone ? 'tailor.result.saved_both'
    : letterDone ? 'tailor.result.saved_letter' : 'tailor.result.saved';

  const open = h('button', { type: 'button', class: 'btn btn-primary tailor-open' }, icon(resumeDone ? 'resume' : 'letter'), h('span', { text: t('tailor.result.open') }));
  open.addEventListener('click', () => (resumeDone ? onOpen(record.result_document_id) : onOpenLetter(record.letter_document_id)));

  const head = h(
    'section',
    { class: 'card tailor-panel tailor-done' },
    h(
      'div',
      { class: 'tailor-done-head' },
      h('span', { class: 'tailor-done-icon', 'aria-hidden': 'true' }, icon('check')),
      h(
        'div',
        { class: 'tailor-done-text' },
        h('h2', { class: 'tailor-panel-title', tabindex: '-1', text: t(titleKey) }),
        h('p', { class: 'tailor-panel-lead', text: ad ? t(`${leadKey}_for`, { ad }) : t(leadKey) })
      ),
      open
    )
  );

  const checksBlock = h(
    'section',
    { class: `tailor-block tailor-checks${checks.length ? ' has-checks' : ''}` },
    h('h3', { class: 'tailor-block-title', text: checks.length ? t('tailor.result.checks_title', { count: checks.length }) : t('tailor.result.checks_none_title') }),
    checks.length
      ? h('p', { class: 'tailor-block-lead', text: t('tailor.result.checks_lead') })
      : h('p', { class: 'tailor-block-lead', text: t('tailor.result.no_checks') }),
    checks.length ? list('tailor-check-list', checks.map((c) => checkItem(c, saveNote))) : null
  );

  const out = [head];
  // "Both" with one part refused: the part made is here; ask again only for the other one.
  if (parts.retry) {
    const errors = String(record.error || '').split('\n').filter(Boolean).slice(0, 6);
    const again = h('button', { type: 'button', class: 'btn btn-primary tailor-retry' }, icon('spark'), h('span', { text: t(`tailor.result.retry_${parts.retry}`) }));
    if (onRetry) again.addEventListener('click', () => onRetry(again));
    out.push(notice(t(`tailor.result.partial_${parts.retry}`), 'error',
      errors.length ? h('ul', { class: 'tailor-problem-list selectable' }, errors.map((line) => h('li', { text: line }))) : null,
      h('p', { class: 'tailor-hint', text: t('tailor.problem.bad_answer_hint') }),
      h('div', { class: 'tailor-notice-actions' }, again)));
  }
  if (letterDone) out.push(letterBlock(record, { onOpenLetter, pages: letterPagesCount, saveNote }));
  if (resumeDone) {
    if (letterDone) out.push(h('h3', { class: 'tailor-part-title', text: t('tailor.result.resume_part') }));
    out.push(checksBlock, block(t('tailor.result.changed_title'),
      list('tailor-lines', logic.summaryLines(summary.stats).map((line) => h('li', { text: t(line.key, { count: line.count }) })))));
  }
  // A résumé made alone: its letter can be written next, from this résumé.
  if (resumeDone && !letterDone && !parts.letter && onWriteLetter) {
    const write = h('button', { type: 'button', class: 'btn tailor-write-letter' }, icon('letter'), h('span', { text: t('tailor.result.write_letter') }));
    write.addEventListener('click', () => onWriteLetter());
    out.push(h('div', { class: 'tailor-actions tailor-next' }, write));
  }
  if (gaps.length) {
    out.push(block(t('tailor.result.gaps_title'),
      h('p', { class: 'tailor-block-lead', text: t('tailor.result.gaps_lead') }),
      list('tailor-gaps selectable', gaps.map((g) => h('li', { text: String(g) })))));
  }
  if (resumeDone && (kept.length || placeholders.length)) {
    out.push(block(t('tailor.result.kept_title'),
      list('tailor-lines', [
        ...kept.map((k) => h('li', { text: [t('tailor.result.kept_line', { proposed: k.proposed, kept: k.kept }), k.where].filter(Boolean).join(' · ') })),
        ...placeholders.map((p) => h('li', { text: t('tailor.result.placeholder_line', { text: p.text }) })),
      ])));
  }
  const leftOut = [
    ...removed.map((r) => h('li', { text: [r.text, r.where].filter(Boolean).join(' · ') })),
    ...restored.map((r) => h('li', { text: t('tailor.result.restored_line', { title: r.title || '' }) })),
    ...dropped.filter((d) => d.text).map((d) => h('li', { text: t('tailor.result.dropped_line', { text: d.text }) })),
    ...repairs.map((note) => h('li', { text: t('tailor.result.repair_line', { text: String(note) }) })),
  ];
  if (resumeDone && leftOut.length) {
    out.push(h('details', { class: 'tailor-details' },
      h('summary', { text: t('tailor.result.left_out_title', { count: leftOut.length }) }),
      list('tailor-lines selectable', leftOut)));
  }
  if (changes.length) {
    out.push(h('details', { class: 'tailor-details' },
      h('summary', { text: t('tailor.result.notes_title') }),
      list('tailor-lines selectable', changes.map((c) => h('li', { text: String(c) })))));
  }
  return h('div', { class: 'tailor-result' }, ...out);
}

// ---------- the view ----------

export function renderTailor(ctx) {
  leaveTailor();
  const mine = { cleanup: [] };
  current = mine;
  const params = ctx.params || {};
  const view = {
    step: 1,
    ad: null,
    record: null,
    choices: { documents: [], topics: [], open: [], letters: [] },
    baseId: params.baseDocumentId || null,
    inputs: { emphasis: '', angle: '', notes: '', topics: [] },
    // Write a cover letter: what to make, and the letter's own choices
    choice: null,
    letter: { hook: '', length: 'standard', letter_language: '', base_letter_id: null, voice_ids: [] },
    letterPages: 1,
    sentKey: null, // the inputs and résumé of the request made for view.record
    cut: Boolean(params.cut),
    problem: null, // {text, details: [], retry: bool}
    working: false,
  };

  const subtitle = h('p', { class: 'view-subtitle' });
  const steps = h('div', { class: 'tailor-steps-box' });
  const body = h('div', { class: 'tailor-body' });
  const root = h(
    'section',
    { class: 'view view-tailor' },
    h('header', { class: 'view-head' }, h('h1', { class: 'view-title', tabindex: '-1', text: t('tailor.title') }), subtitle),
    steps,
    body
  );
  const alive = () => current === mine && root.isConnected;

  function show(step, { focus = true } = {}) {
    view.step = step;
    subtitle.textContent = view.ad ? logic.adTitle(view.ad) || t('tailor.subtitle') : t('tailor.subtitle');
    steps.replaceChildren(stepper(step));
    if (step === 1) body.replaceChildren(view.ad ? jobStep() : newAdStep());
    else if (step === 2) body.replaceChildren(angleStep());
    else body.replaceChildren(view.working ? workingStep() : resultStep());
    if (focus) {
      const heading = body.querySelector('h2');
      if (heading) heading.focus({ preventScroll: true });
    }
  }

  function fail(exc) {
    body.replaceChildren(panel(t('tailor.title'), '', notice(errorText(exc), 'error')));
  }

  // ---- step 1 ----

  function newAdStep() {
    const input = adInput({
      idPrefix: 'tailor-new',
      onAdded: (ad) => {
        view.ad = ad;
        view.cut = Boolean(ad.cut);
        show(1);
      },
    });
    return panel(t('tailor.job.title'), t('tailor.job.lead_new'), input.element);
  }

  function jobStep() {
    const ad = view.ad;
    const errors = {};
    const inputs = {};
    const fields = logic.AD_FIELDS.map((key) => {
      const id = `tailor-${key}`;
      inputs[key] = h('input', { class: 'field', type: 'text', id, maxlength: String(logic.LIMITS.field + 20), value: ad[key] || '' });
      errors[key] = h('p', { class: 'field-error', role: 'alert' });
      return field({ id, label: t(`tailor.field.${key}`), control: inputs[key], error: errors[key] });
    });
    const langs = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('tailor.field.language') },
      ...[['en', t('tailor.lang.en')], ['fr', t('tailor.lang.fr')], ['', t('tailor.lang.unknown')]].flatMap(([code, label]) => [
        h('input', { type: 'radio', name: 'tailor-lang', id: `tailor-lang-${code || 'x'}`, value: code, props: { checked: (ad.language || '') === code } }),
        h('label', { for: `tailor-lang-${code || 'x'}`, text: label }),
      ]));
    const text = h('textarea', { class: 'field tailor-ad-text', id: 'tailor-text', rows: '12', spellcheck: 'false', props: { value: ad.text || '' } });
    errors.text = h('p', { class: 'field-error', role: 'alert' });
    const saveError = h('p', { class: 'field-error', role: 'alert' });
    const next = h('button', { type: 'submit', class: 'btn btn-primary' }, h('span', { text: t('tailor.job.next') }));
    const form = h(
      'form',
      { class: 'tailor-form', novalidate: true },
      view.cut ? notice(t('tailor.job.cut'), 'info') : null,
      h('div', { class: 'tailor-grid' }, ...fields,
        h('div', { class: 'tailor-field' }, h('span', { class: 'edit-label', text: t('tailor.field.language') }), langs)),
      field({ id: 'tailor-text', label: t('tailor.field.text'), control: text, error: errors.text,
        hint: ad.source_name ? t('tailor.job.from_file', { name: ad.source_name }) : '' }),
      saveError,
      h('footer', { class: 'tailor-actions' }, next)
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const checked = form.querySelector('input[name="tailor-lang"]:checked');
      const values = { text: text.value };
      for (const key of logic.AD_FIELDS) values[key] = inputs[key].value;
      values.language = checked ? checked.value : '';
      const problems = logic.checkAdFields(values);
      for (const key of Object.keys(errors)) {
        errors[key].textContent = problems[key] ? t(problems[key], { max: logic.LIMITS.field }) : '';
        const control = key === 'text' ? text : inputs[key];
        if (problems[key]) control.setAttribute('aria-invalid', 'true');
        else control.removeAttribute('aria-invalid');
      }
      const first = Object.keys(problems)[0];
      if (first) {
        (first === 'text' ? text : inputs[first]).focus();
        return;
      }
      const changed = logic.changedFields(ad, values);
      next.disabled = true;
      saveError.textContent = '';
      try {
        if (Object.keys(changed).length) view.ad = await call('job_ad_update', ad.id, changed);
      } catch (exc) {
        saveError.textContent = errorText(exc);
        next.disabled = false;
        return;
      }
      view.cut = false;
      if (!view.baseId || !view.choices.documents.some((d) => d.id === view.baseId)) {
        view.baseId = logic.defaultBase(view.choices.documents, view.ad.language);
      }
      show(2);
    });
    return panel(t('tailor.job.title'), t('tailor.job.lead'), form);
  }

  // ---- step 2 ----

  function angleStep() {
    const docs = view.choices.documents;
    if (!docs.length) {
      return panel(t('tailor.angle.title'), '', notice(t('tailor.card.need_resume'), 'info'),
        h('footer', { class: 'tailor-actions' }, h('button', { type: 'button', class: 'btn btn-primary', on: { click: () => ctx.go('resume_editor') } }, h('span', { text: t('tailor.card.open_editor') }))));
    }
    // Many résumés (one per tailoring): grouped by industry, as the letters below.
    const select = h('select', { class: 'field', id: 'tailor-base' }, groupedOptions(docs, view.baseId));
    const languageBox = h('div', { class: 'tailor-language' });
    function showLanguage() {
      const base = docs.find((d) => d.id === select.value);
      const note = logic.languageNotice(view.ad && view.ad.language, base && base.language, docs);
      languageBox.replaceChildren(note ? notice(t(note.key, { ad: t(note.vars.ad), resume: t(note.vars.resume) }), 'info') : '');
    }
    select.addEventListener('change', () => {
      view.baseId = select.value;
      showLanguage();
    });
    showLanguage();

    const typed = {};
    const typedErrors = {};
    const typedFields = logic.INPUT_FIELDS.map((key) => {
      const id = `tailor-input-${key}`;
      typed[key] = h('textarea', {
        class: 'field tailor-input', id, rows: key === 'notes' ? '3' : '2',
        placeholder: t(`tailor.input.${key}_placeholder`), props: { value: view.inputs[key] || '' },
      });
      typed[key].addEventListener('input', () => {
        view.inputs[key] = typed[key].value;
      });
      typedErrors[key] = h('p', { class: 'field-error', role: 'alert' });
      return field({ id, label: t(`tailor.input.${key}`), hint: t(`tailor.input.${key}_hint`), control: typed[key], error: typedErrors[key] });
    });

    const anyNotes = view.choices.topics.some((topic) => topic.blocks > 0);
    const boxes = view.choices.topics.map((topic) => {
      const id = `tailor-topic-${topic.key}`;
      const box = h('input', {
        type: 'checkbox', id, value: topic.key,
        props: { checked: view.inputs.topics.includes(topic.key), disabled: !topic.blocks },
      });
      box.addEventListener('change', () => {
        view.inputs.topics = view.choices.topics.map((x) => x.key).filter((key) => {
          const el = document.getElementById(`tailor-topic-${key}`);
          return el && el.checked;
        });
      });
      return h('label', { class: `tailor-topic${topic.blocks ? '' : ' is-empty'}`, for: id }, box,
        h('span', { class: 'tailor-topic-name', text: t(`tailor.topic.${topic.key}`) }),
        h('span', { class: 'tailor-topic-count', text: topic.blocks === 1 ? t('tailor.topic.count_one') : t('tailor.topic.count_many', { count: topic.blocks }) }));
    });
    const topics = h('fieldset', { class: 'tailor-topics' },
      h('legend', { class: 'edit-label', text: t('tailor.angle.use_notes') }),
      h('p', { class: 'tailor-hint', text: anyNotes ? t('tailor.angle.use_notes_hint') : t('tailor.angle.no_notes') }),
      anyNotes ? h('div', { class: 'tailor-topic-grid' }, boxes) : null);

    const problem = h('div', { class: 'tailor-problem' });
    if (view.problem) problem.append(problemBox(view.problem));
    const back = h('button', { type: 'button', class: 'btn btn-quiet', on: { click: () => show(1) } }, icon('back'), h('span', { text: t('tailor.angle.back') }));
    const goLabel = h('span', { text: t(logic.goKey(view.choice)) });
    const go = h('button', { type: 'submit', class: 'btn btn-primary tailor-go' }, icon('spark'), goLabel);
    const letterBox = h('div', { class: 'tailor-letter-box' });
    const hookError = h('p', { class: 'field-error', role: 'alert' });
    const baseLabel = h('label', { class: 'edit-label', for: 'tailor-base' });
    function showLetter() {
      goLabel.textContent = t(logic.goKey(view.choice));
      baseLabel.textContent = t(view.choice === 'letter' ? 'tailor.angle.base_facts' : 'tailor.angle.base');
      languageBox.hidden = view.choice === 'letter';
      letterBox.replaceChildren(view.choice === 'resume' ? '' : letterFields(hookError));
    }
    const choiceGroup = choiceStep(() => showLetter());
    showLetter();
    const noAi = ctx.state.ai.mode === 'none';
    if (noAi) go.disabled = true;
    const form = h(
      'form',
      { class: 'tailor-form', novalidate: true },
      choiceGroup,
      h('div', { class: 'tailor-field' }, baseLabel, select),
      languageBox,
      h('div', { class: 'tailor-inputs' }, ...typedFields),
      topics,
      letterBox,
      noAi ? noAiBox() : null,
      problem,
      h('footer', { class: 'tailor-actions' }, back, h('span', { class: 'tailor-gap' }), go)
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const problems = logic.checkInputs(currentInputs());
      for (const key of logic.INPUT_FIELDS) typedErrors[key].textContent = problems[key] ? t(problems[key]) : '';
      hookError.textContent = problems.hook ? t(problems.hook, { max: logic.LETTER_LIMITS.hook }) : '';
      if (Object.keys(problems).length) {
        const first = Object.keys(problems)[0];
        const target = first === 'hook' ? document.getElementById('tailor-hook') : typed[first];
        if (target) target.focus();
        return;
      }
      view.baseId = select.value;
      send(go);
    });
    return panel(t('tailor.angle.title'), t('tailor.angle.lead'), form);
  }

  // "What do you want?": Résumé, Cover letter or Both. onChange() redraws the letter's fields.
  function choiceStep(onChange) {
    const group = h('div', { class: 'segmented tailor-choice', role: 'radiogroup', 'aria-label': t('tailor.choice.title') },
      ...logic.CHOICES.flatMap((code) => [
        h('input', { type: 'radio', name: 'tailor-choice', id: `tailor-choice-${code}`, value: code, props: { checked: view.choice === code } }),
        h('label', { for: `tailor-choice-${code}`, text: t(`tailor.choice.${code}`) }),
      ]));
    group.addEventListener('change', (event) => {
      view.choice = event.target.value;
      onChange();
    });
    return h('div', { class: 'tailor-field' }, h('span', { class: 'edit-label', text: t('tailor.choice.title') }), group,
      h('p', { class: 'tailor-hint', text: t('tailor.choice.hint') }));
  }

  // The letter's own fields: the letter for the layout and sender, up to two letters as
  // examples of tone (none ticked at first), the hook, the length, the language.
  function letterFields(hookError) {
    const letters = view.choices.letters || [];
    const L = view.letter;
    const baseSelect = h('select', { class: 'field', id: 'tailor-base-letter' },
      h('option', { value: '', text: t('tailor.letter.base_none'), props: { selected: !L.base_letter_id } }),
      ...groupedOptions(letters, L.base_letter_id));
    const picker = letters.length ? voicePicker(letters, L) : null;
    baseSelect.addEventListener('change', () => {
      L.base_letter_id = baseSelect.value || null;
      if (picker) picker.sync();
    });
    const hook = h('input', { class: 'field', type: 'text', id: 'tailor-hook', maxlength: String(logic.LETTER_LIMITS.hook + 20), placeholder: t('tailor.letter.hook_placeholder'), value: L.hook || '' });
    hook.addEventListener('input', () => {
      L.hook = hook.value;
    });
    const lengths = h('div', { class: 'segmented tailor-length', role: 'radiogroup', 'aria-label': t('tailor.letter.length') },
      ...Object.keys(logic.LENGTHS).flatMap((code) => [
        h('input', { type: 'radio', name: 'tailor-length', id: `tailor-length-${code}`, value: code, props: { checked: L.length === code } }),
        // the name, and its length in small under it (one line each, in English and French)
        h('label', { for: `tailor-length-${code}` },
          h('span', { class: 'tailor-length-name', text: t(`tailor.letter.length_${code}`) }),
          h('span', { class: 'tailor-length-words', text: t('tailor.letter.length_words', { count: logic.LENGTHS[code] }) })),
      ]));
    lengths.addEventListener('change', (event) => {
      L.length = event.target.value;
    });
    const base = view.choices.documents.find((d) => d.id === view.baseId);
    const lang = L.letter_language || logic.letterLanguage(view.ad && view.ad.language, base && base.language);
    const langs = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('tailor.letter.language') },
      ...['en', 'fr'].flatMap((code) => [
        h('input', { type: 'radio', name: 'tailor-letter-lang', id: `tailor-letter-lang-${code}`, value: code, props: { checked: lang === code } }),
        h('label', { for: `tailor-letter-lang-${code}`, text: t(`tailor.lang.${code}`) }),
      ]));
    langs.addEventListener('change', (event) => {
      L.letter_language = event.target.value;
    });
    return h('fieldset', { class: 'tailor-letter-fields' },
      h('legend', { class: 'tailor-letter-legend', text: t('tailor.letter.title') }),
      field({ id: 'tailor-base-letter', label: t('tailor.letter.base'), hint: t('tailor.letter.base_hint'), control: baseSelect }),
      h('fieldset', { class: 'tailor-topics' },
        h('legend', { class: 'edit-label', text: t('tailor.letter.voice') }),
        picker ? picker.element : h('p', { class: 'tailor-hint', text: t('tailor.letter.no_letters') })),
      field({ id: 'tailor-hook', label: t('tailor.letter.hook'), hint: t('tailor.letter.hook_hint'), control: hook, error: hookError }),
      h('div', { class: 'tailor-grid' },
        h('div', { class: 'tailor-field' }, h('span', { class: 'edit-label', text: t('tailor.letter.length') }), lengths),
        h('div', { class: 'tailor-field' }, h('span', { class: 'edit-label', text: t('tailor.letter.language') }), langs)));
  }

  // What the request is made from: the typed fields, and the letter's when one is asked for.
  function currentInputs() {
    const base = view.choices.documents.find((d) => d.id === view.baseId);
    const letter = { ...view.letter };
    if (!letter.letter_language) letter.letter_language = logic.letterLanguage(view.ad && view.ad.language, base && base.language);
    return logic.cleanInputs({ ...view.inputs, ...(view.choice === 'resume' ? {} : letter), choice: view.choice });
  }

  function noAiBox() {
    const error = h('span', { class: 'field-error', role: 'alert' });
    const use = h('button', { type: 'button', class: 'btn', text: t('home.use_copy_paste') });
    use.addEventListener('click', async () => {
      use.disabled = true;
      try {
        ctx.setAi(await call('ai_set_mode', 'copy_paste'));
        show(2, { focus: false });
      } catch (exc) {
        error.textContent = errorText(exc);
        use.disabled = false;
      }
    });
    return notice(t('tailor.angle.no_ai'), 'info', h('div', { class: 'tailor-notice-actions' }, use, error));
  }

  function problemBox(p) {
    const details = (p.details || []).slice(0, 6).map((line) => h('li', { text: line }));
    return notice(p.text, 'error',
      p.hint ? h('p', { class: 'tailor-hint', text: p.hint }) : null,
      details.length ? h('ul', { class: 'tailor-problem-list selectable' }, details) : null);
  }

  // ---- sending ----

  function requestKey() {
    return JSON.stringify([view.ad && view.ad.id, view.baseId, currentInputs()]);
  }

  // again: "Ask again" for the part of a "Both" still missing (the same request, that part).
  async function send(button, again = false) {
    if (button) button.disabled = true;
    view.problem = null;
    const key = requestKey();
    try {
      // The same choices as the request already made: ask again for it (after a refused
      // answer, Copy-paste mode then gets a correction request for the same chat).
      if (!again && (!view.record || view.record.status === 'done' || view.sentKey !== key)) {
        view.record = await call('tailoring_start', view.ad.id, view.baseId, currentInputs());
        view.sentKey = key;
      }
    } catch (exc) {
      view.problem = { text: errorText(exc) };
      if (alive()) show(2, { focus: false });
      return;
    }
    if (button) button.disabled = false;
    const record = view.record;
    openAiPanel({
      task: record.task || 'tailor_resume', // the résumé, the letter, both, or the part asked again
      prepare: () => call('tailoring_prepare', record.id),
      sizeHint: true,
      onResult: (value, proposalId) => complete(record.id, proposalId),
    });
  }

  async function complete(tailoringId, proposalId) {
    if (!alive()) return; // the answer is kept: Home shows it under "In progress"
    view.working = true;
    show(3);
    try {
      view.record = await call('tailoring_complete', tailoringId, proposalId);
      view.working = false;
      view.letterPages = 1;
      if (alive()) show(3);
    } catch (exc) {
      view.working = false;
      const data = (exc && exc.data) || {};
      view.problem = exc && exc.code === 'bad_answer'
        ? { text: t('tailor.problem.bad_answer'), hint: t('tailor.problem.bad_answer_hint'), details: Array.isArray(data.errors) ? data.errors.map(String) : [] }
        : { text: errorText(exc) };
      try {
        view.record = await call('tailoring_get', tailoringId);
      } catch (ignored) {
        // keep the record we had
      }
      if (alive()) show(2, { focus: false });
    }
  }

  // ---- step 3 ----

  function workingStep() {
    return panel(t('tailor.result.working'), t('tailor.result.working_hint'),
      h('div', { class: 'tailor-working' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  }

  function resultStep() {
    const record = view.record;
    const result = resultView(record, {
      onOpen: (documentId) => ctx.go('resume_editor', { documentId }),
      onOpenLetter: (documentId) => ctx.go('letter_editor', { documentId }),
      onRetry: (button) => send(button, true),
      // "Write a cover letter for this job": the same ad, from the résumé just made
      onWriteLetter: () => {
        refreshDocuments(); // the résumé just made joins the list, chosen
        view.choice = 'letter';
        view.baseId = record.result_document_id;
        view.record = null;
        view.sentKey = null;
        view.problem = null;
        show(2);
      },
      letterPagesCount: view.letterPages,
    });
    // Analytics: Mark as sent (one application for the job: the résumé's, else the letter's)
    const sentDoc = record.result_document_id || record.letter_document_id;
    if (sentDoc) result.prepend(sentBar(sentDoc));
    if (record.letter_document_id) measureLetter(record, result);
    return result;
  }

  // The résumés to start from again (the one just made is among them).
  function refreshDocuments() {
    call('tailor_choices').then((choices) => {
      if (!alive()) return;
      view.choices = choices;
      if (view.step === 2) show(2, { focus: false });
    }, () => {});
  }

  // The letter drawn as it prints, out of sight: a word when it runs onto a second page.
  async function measureLetter(record, result) {
    let doc = null;
    try {
      doc = await call('document_get', record.letter_document_id);
    } catch (exc) {
      return; // the letter cannot be read now: no word about its pages
    }
    if (!alive() || !result.isConnected || view.record !== record) return;
    const box = h('div', { class: 'tailor-measure', 'aria-hidden': 'true' });
    result.append(box);
    const pages = letterPages(doc.content, doc.template, box);
    box.remove();
    view.letterPages = pages;
    const target = result.querySelector('.tailor-letter-pages');
    if (target) showLetterPages(target, pages, () => ctx.go('letter_editor', { documentId: record.letter_document_id }));
  }

  // ---- start ----

  async function start() {
    body.replaceChildren(h('div', { class: 'tailor-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
    steps.replaceChildren(stepper(1));
    subtitle.textContent = t('tailor.subtitle');
    try {
      view.choices = await call('tailor_choices');
      if (params.tailoringId) {
        view.record = await call('tailoring_get', params.tailoringId);
        view.ad = await call('job_ad_get', view.record.job_ad_id);
      } else if (params.jobAdId) {
        view.ad = await call('job_ad_get', params.jobAdId);
        view.record = view.choices.open.find((r) => r.job_ad_id === params.jobAdId) || null;
      }
    } catch (exc) {
      if (alive()) fail(exc);
      return;
    }
    if (!alive()) return;
    view.choice = logic.startChoice(view.choices, params.choice);
    if (view.record) {
      const inputs = view.record.inputs || {};
      view.inputs = { ...logic.cleanInputs({ ...inputs, choice: 'resume' }) };
      view.choice = logic.CHOICES.includes(inputs.choice) ? inputs.choice : 'resume';
      if (view.choice !== 'resume') {
        const clean = logic.cleanInputs(inputs);
        view.letter = { hook: clean.hook, length: clean.length, letter_language: clean.letter_language, base_letter_id: clean.base_letter_id, voice_ids: clean.voice_ids };
      }
      view.baseId = view.record.base_document_id;
      view.sentKey = view.record.status === 'done' ? null : requestKey();
      if (view.record.status === 'failed' && view.record.error && !logic.partsOf(view.record).retry) {
        view.problem = { text: t('tailor.problem.bad_answer'), hint: t('tailor.problem.bad_answer_hint'), details: String(view.record.error).split('\n').filter(Boolean) };
      }
    }
    if (!view.baseId || !view.choices.documents.some((d) => d.id === view.baseId)) {
      view.baseId = logic.defaultBase(view.choices.documents, view.ad && view.ad.language);
    }
    if (view.record && view.record.answer_ready && view.record.proposal_id) {
      complete(view.record.id, view.record.proposal_id); // the answer came while the screen was away
      return;
    }
    show(view.record ? logic.stepOf(view.record) : 1, { focus: false });
  }

  start();
  return root;
}
