// Job Spotter: the offer sheet, beside the list. The fields (every guess can be corrected), the
// stage, both scores with their reasons, "More like this" / "Less like this", the note, the
// original text, and the actions: Tailor my résumé for this offer, Write a cover letter, Mark as
// applied, Open the offer, Rate with AI, Archive, Delete.
// Offer text and AI text are someone else's: shown with textContent only.

import { h, icon } from '../dom.js';
import { errorText, formatNumber, t } from '../i18n.js';
import { dayText } from './offer_list.js';
import { changedFields, LIMITS, pointsText, placeText, reasonText, STAGES } from './spotter_logic.js';

const BEFORE_APPLIED = ['new', 'shortlisted'];

function listFormat(items) {
  try {
    return new Intl.ListFormat(document.documentElement.lang || 'en', { style: 'long', type: 'conjunction' }).format(items);
  } catch (ignored) {
    return items.join(', ');
  }
}

export function reasonList(reasons, className) {
  const items = (Array.isArray(reasons) ? reasons : []).map((reason) =>
    h('li', { class: `sp-reason${Number(reason.points) < 0 ? ' is-minus' : ''}` },
      h('span', { class: 'sp-reason-text', text: reasonText(reason, t, listFormat) }),
      reason.points ? h('span', { class: 'sp-reason-points', text: pointsText(reason.points) }) : null));
  return h('ul', { class: className || 'sp-reasons' }, items);
}

function field(id, labelKey, control) {
  return h('div', { class: 'sp-field' }, h('label', { class: 'edit-label', for: id, text: t(labelKey) }), control);
}

function textInput(id, value, max = LIMITS.field) {
  return h('input', { class: 'field', id, type: 'text', maxlength: String(max), autocomplete: 'off', spellcheck: 'false', props: { value: value || '' } });
}

// ctx: {onClose, onSaved(offer), act(name, offer, button) -> Promise}
export function renderSheet(offer, ctx) {
  const title = h('h2', { class: 'sp-sheet-title', id: 'sp-sheet-title', tabindex: '-1', text: offer.title || t('spotter.untitled') });
  const close = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('spotter.sheet.close'), title: t('spotter.sheet.close') }, icon('close'));
  close.addEventListener('click', ctx.onClose);
  const sub = [offer.company, placeText(offer)].filter(Boolean).join(' · ');
  const error = h('p', { class: 'field-error', role: 'alert' });
  const status = h('p', { class: 'sp-sheet-status', role: 'status' });

  // ----- actions -----
  const button = (name, labelKey, glyph, primary = false) => {
    const b = h('button', { type: 'button', class: `btn${primary ? ' btn-primary' : ''}`, dataset: { action: name } },
      glyph ? icon(glyph) : null, h('span', { text: t(labelKey) }));
    b.addEventListener('click', async () => {
      error.textContent = '';
      b.disabled = true;
      try {
        await ctx.act(name, offer, b);
      } catch (exc) {
        error.textContent = errorText(exc);
      } finally {
        if (b.isConnected) b.disabled = false;
      }
    });
    return b;
  };
  const actions = h('div', { class: 'sp-sheet-actions' },
    button('tailor', 'spotter.sheet.tailor', 'resume', true),
    button('letter', 'spotter.sheet.letter', 'letter'),
    BEFORE_APPLIED.includes(offer.stage) ? button('applied', 'spotter.sheet.applied', 'check') : null,
    offer.link ? button('open', 'spotter.sheet.open', 'external') : null);

  // ----- stage and preference -----
  const stage = h('select', { class: 'field sp-stage-select', id: 'sp-sheet-stage' },
    STAGES.map((s) => h('option', { value: s, text: t(`spotter.stage.${s}`), props: { selected: s === offer.stage } })));
  stage.addEventListener('change', async () => {
    error.textContent = '';
    const previous = offer.stage;
    stage.disabled = true;
    try {
      // From New or Shortlisted, Applied goes through Mark as applied (and may offer the Record an
      // application form); from a later stage it is a plain move back, set by hand.
      await ctx.act(stage.value === 'applied' && BEFORE_APPLIED.includes(previous) ? 'applied' : 'stage', offer, stage, stage.value);
    } catch (exc) {
      stage.value = previous;
      error.textContent = errorText(exc);
    } finally {
      if (stage.isConnected) stage.disabled = false;
    }
  });
  const prefButton = (value, labelKey) => {
    const pressed = offer.preference === value;
    const b = h('button', { type: 'button', class: `btn btn-quiet sp-pref${pressed ? ' is-on' : ''}`, 'aria-pressed': pressed ? 'true' : 'false', text: t(labelKey) });
    b.addEventListener('click', async () => {
      error.textContent = '';
      b.disabled = true;
      try {
        await ctx.act('preference', offer, b, pressed ? 'none' : value);
      } catch (exc) {
        error.textContent = errorText(exc);
      } finally {
        if (b.isConnected) b.disabled = false;
      }
    });
    return b;
  };
  const tracking = h('div', { class: 'sp-sheet-track' },
    field('sp-sheet-stage', 'spotter.sheet.stage', stage),
    h('div', { class: 'sp-prefs', role: 'group', 'aria-label': t('spotter.sheet.preference') },
      prefButton('liked', 'spotter.sheet.more_like'), prefButton('disliked', 'spotter.sheet.less_like')));

  // ----- scores -----
  const quick = typeof offer.quick_score === 'number' ? formatNumber(offer.quick_score) : '–';
  const scores = h('section', { class: 'sp-sheet-block sp-scores' },
    h('h3', { class: 'sp-block-title', text: t('spotter.sheet.scores') }),
    h('div', { class: 'sp-score-line' },
      h('span', { class: 'sp-score-name', text: t('spotter.sheet.quick_score') }),
      h('span', { class: 'sp-score-value', text: quick })),
    reasonList(offer.quick_reasons),
    offer.adjust_reasons && offer.adjust_reasons.length ? reasonList(offer.adjust_reasons, 'sp-reasons is-adjust') : null);
  const ai = offer.ai_reasons;
  if (typeof offer.ai_score === 'number' && ai) {
    scores.append(...[
      h('div', { class: 'sp-score-line' },
        h('span', { class: 'sp-score-name', text: t('spotter.sheet.ai_score') }),
        h('span', { class: 'sp-score-value', text: formatNumber(offer.ai_score) })),
      (ai.strengths || []).length ? h('p', { class: 'sp-ai-label', text: t('spotter.sheet.strengths') }) : null,
      (ai.strengths || []).length ? h('ul', { class: 'sp-ai-list' }, ai.strengths.map((s) => h('li', { text: s }))) : null,
      (ai.gaps || []).length ? h('p', { class: 'sp-ai-label', text: t('spotter.sheet.gaps') }) : null,
      (ai.gaps || []).length ? h('ul', { class: 'sp-ai-list' }, ai.gaps.map((s) => h('li', { text: s }))) : null,
      ai.advice ? h('p', { class: 'sp-ai-advice', text: ai.advice }) : null,
    ].filter(Boolean));
  }
  scores.append(h('div', { class: 'sp-sheet-row' }, button('ai', typeof offer.ai_score === 'number' ? 'spotter.sheet.ai_again' : 'spotter.sheet.ai', 'spark')));

  // ----- fields and note -----
  const inputs = {
    title: textInput('sp-f-title', offer.title),
    company: textInput('sp-f-company', offer.company),
    city: textInput('sp-f-city', offer.city),
    country: textInput('sp-f-country', offer.country),
    contract: textInput('sp-f-contract', offer.contract),
    start_date: textInput('sp-f-start', offer.start_date),
    link: h('input', { class: 'field', id: 'sp-f-link', type: 'url', maxlength: '2000', autocomplete: 'off', spellcheck: 'false', placeholder: 'https://', props: { value: offer.link || '' } }),
    language: h('select', { class: 'field', id: 'sp-f-language' },
      [['', 'spotter.language.unset'], ['en', 'spotter.language.en'], ['fr', 'spotter.language.fr']].map(([v, k]) =>
        h('option', { value: v, text: t(k), props: { selected: (offer.language || '') === v } }))),
    note: h('textarea', { class: 'field sp-note', id: 'sp-f-note', rows: '3', maxlength: String(LIMITS.note), props: { value: offer.note || '' } }),
  };
  const save = h('button', { type: 'submit', class: 'btn', text: t('spotter.sheet.save') });
  const form = h('form', { class: 'sp-sheet-block sp-fields', novalidate: true },
    h('h3', { class: 'sp-block-title', text: t('spotter.sheet.details') }),
    h('div', { class: 'sp-field-grid' },
      field('sp-f-title', 'spotter.field.title', inputs.title),
      field('sp-f-company', 'spotter.field.company', inputs.company),
      field('sp-f-city', 'spotter.field.city', inputs.city),
      field('sp-f-country', 'spotter.field.country', inputs.country),
      field('sp-f-contract', 'spotter.field.contract', inputs.contract),
      field('sp-f-start', 'spotter.field.start_date', inputs.start_date),
      field('sp-f-language', 'spotter.field.language', inputs.language),
      field('sp-f-link', 'spotter.field.link', inputs.link)),
    field('sp-f-note', 'spotter.field.note', inputs.note),
    h('div', { class: 'sp-sheet-row' }, save));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    error.textContent = '';
    const values = {};
    for (const key of Object.keys(inputs)) values[key] = inputs[key].value;
    const changes = changedFields(offer, values);
    if (!Object.keys(changes).length) {
      status.textContent = t('spotter.sheet.nothing_changed');
      return;
    }
    save.disabled = true;
    try {
      await ctx.act('save', offer, save, changes);
      status.textContent = t('spotter.sheet.saved');
    } catch (exc) {
      error.textContent = errorText(exc);
    } finally {
      if (save.isConnected) save.disabled = false;
    }
  });

  // ----- original text -----
  const original = h('details', { class: 'sp-sheet-block sp-original' },
    h('summary', { text: t('spotter.sheet.original', { count: formatNumber((offer.description || '').length) }) }),
    h('pre', { class: 'sp-original-text selectable', text: offer.description || '' }));

  const added = t(offer.source === 'file' && offer.source_name ? 'spotter.sheet.added_file' : 'spotter.sheet.added', {
    date: dayText(offer.created_at), name: offer.source_name || '',
  });

  const danger = h('div', { class: 'sp-sheet-row sp-sheet-end' },
    offer.stage === 'archived' ? null : button('archive', 'spotter.sheet.archive', null),
    button('delete', 'spotter.sheet.delete', 'trash'));

  return h(
    'aside',
    { class: 'card sp-sheet', 'aria-labelledby': 'sp-sheet-title', dataset: { id: offer.id } },
    h('header', { class: 'sp-sheet-head' },
      h('div', { class: 'sp-sheet-heading' }, title, sub ? h('p', { class: 'sp-sheet-sub', text: sub }) : null,
        h('p', { class: 'sp-sheet-added', text: added })),
      close),
    actions,
    error,
    status,
    tracking,
    scores,
    form,
    original,
    danger
  );
}
