// The Tailor screen: one screen, three steps.
//   1. The job: the ad (pasted, from a file, or dropped), with company, role, industry and
//      language guessed by Python and correctable here.
//   2. Your angle: the résumé to start from, what to emphasise, the angle, notes, and which Your
//      Data topics to add. "Tailor my résumé" sends one request through the AI panel (Connected
//      or Copy-paste mode: the same panel).
//   3. The result: what changed, the facts to check, the gaps, and "Open in the editor".
//
// renderTailor({state, params, go, setAi}): params.jobAdId (an ad just added), params.tailoringId
// (Continue from Home), params.baseDocumentId (from the editor), params.cut (the ad was cut).
// AI text is shown with textContent only.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, relativeTime, t } from '../i18n.js';
import { openAiPanel } from '../ai_panel.js';
import { adInput } from './job_ad_card.js';
import { factLine } from './facts_notice.js';
import * as logic from './tailor_logic.js';
import { sentBar } from '../analytics/mark_sent.js'; // Analytics: Mark as sent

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

function docLabel(doc) {
  const when = doc.updated_at ? relativeTime(doc.updated_at) : '';
  return [doc.title, t(`tailor.lang.${doc.language}`), when].filter(Boolean).join(' · ');
}

// ---------- the result (exported for the tests) ----------

function list(className, items) {
  return h('ul', { class: className }, items);
}

function block(titleText, ...content) {
  return h('section', { class: 'tailor-block' }, h('h3', { class: 'tailor-block-title', text: titleText }), ...content);
}

export function resultView(record, { onOpen }) {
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

  const open = h('button', { type: 'button', class: 'btn btn-primary tailor-open' }, icon('resume'), h('span', { text: t('tailor.result.open') }));
  open.addEventListener('click', () => onOpen(record.result_document_id));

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
        h('h2', { class: 'tailor-panel-title', tabindex: '-1', text: t('tailor.result.title_ready') }),
        h('p', { class: 'tailor-panel-lead', text: ad ? t('tailor.result.saved_for', { ad }) : t('tailor.result.saved') })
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
    checks.length
      ? list('tailor-check-list', checks.map((c) =>
        h('li', { class: 'tailor-check' },
          h('span', { class: 'tailor-check-fact', text: factLine(c) }),
          c.snippet ? h('span', { class: 'tailor-check-snippet selectable', text: c.snippet }) : null)))
      : null
  );

  const parts = [
    head,
    checksBlock,
    block(t('tailor.result.changed_title'),
      list('tailor-lines', logic.summaryLines(summary.stats).map((line) => h('li', { text: t(line.key, { count: line.count }) })))),
  ];
  if (gaps.length) {
    parts.push(block(t('tailor.result.gaps_title'),
      h('p', { class: 'tailor-block-lead', text: t('tailor.result.gaps_lead') }),
      list('tailor-gaps selectable', gaps.map((g) => h('li', { text: String(g) })))));
  }
  if (kept.length || placeholders.length) {
    parts.push(block(t('tailor.result.kept_title'),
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
  if (leftOut.length) {
    parts.push(h('details', { class: 'tailor-details' },
      h('summary', { text: t('tailor.result.left_out_title', { count: leftOut.length }) }),
      list('tailor-lines selectable', leftOut)));
  }
  if (changes.length) {
    parts.push(h('details', { class: 'tailor-details' },
      h('summary', { text: t('tailor.result.notes_title') }),
      list('tailor-lines selectable', changes.map((c) => h('li', { text: String(c) })))));
  }
  return h('div', { class: 'tailor-result' }, ...parts);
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
    choices: { documents: [], topics: [], open: [] },
    baseId: params.baseDocumentId || null,
    inputs: { emphasis: '', angle: '', notes: '', topics: [] },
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
    const select = h('select', { class: 'field', id: 'tailor-base' },
      docs.map((d) => h('option', { value: d.id, text: docLabel(d), props: { selected: d.id === view.baseId } })));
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
    const go = h('button', { type: 'submit', class: 'btn btn-primary tailor-go' }, icon('spark'), h('span', { text: t('tailor.angle.go') }));
    const noAi = ctx.state.ai.mode === 'none';
    if (noAi) go.disabled = true;
    const form = h(
      'form',
      { class: 'tailor-form', novalidate: true },
      field({ id: 'tailor-base', label: t('tailor.angle.base'), control: select }),
      languageBox,
      h('div', { class: 'tailor-inputs' }, ...typedFields),
      topics,
      noAi ? noAiBox() : null,
      problem,
      h('footer', { class: 'tailor-actions' }, back, h('span', { class: 'tailor-gap' }), go)
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const problems = logic.checkInputs(view.inputs);
      for (const key of logic.INPUT_FIELDS) typedErrors[key].textContent = problems[key] ? t(problems[key]) : '';
      if (Object.keys(problems).length) {
        typed[Object.keys(problems)[0]].focus();
        return;
      }
      view.baseId = select.value;
      send(go);
    });
    return panel(t('tailor.angle.title'), t('tailor.angle.lead'), form);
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
    return JSON.stringify([view.ad && view.ad.id, view.baseId, logic.cleanInputs(view.inputs)]);
  }

  async function send(button) {
    if (button) button.disabled = true;
    view.problem = null;
    const key = requestKey();
    try {
      // The same choices as the request already made: ask again for it (after a refused
      // answer, Copy-paste mode then gets a correction request for the same chat).
      if (!view.record || view.record.status === 'done' || view.sentKey !== key) {
        view.record = await call('tailoring_start', view.ad.id, view.baseId, logic.cleanInputs(view.inputs));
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
      task: 'tailor_resume',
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
    const result = resultView(view.record, { onOpen: (documentId) => ctx.go('resume_editor', { documentId }) });
    result.prepend(sentBar(view.record.result_document_id)); // Analytics: Mark as sent
    return result;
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
    if (view.record) {
      view.inputs = { ...logic.cleanInputs(view.record.inputs || {}) };
      view.baseId = view.record.base_document_id;
      view.sentKey = view.record.status === 'done' ? null : requestKey();
      if (view.record.status === 'failed' && view.record.error) {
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
