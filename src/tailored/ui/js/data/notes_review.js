// The review list shown before anything is added to Your data: each piece with its topic menu,
// an editable text box and a remove button, then Confirm all. Long lists are shown PAGE_SIZE at a
// time, so 400 pieces stay quick on an old Mac. Text goes in through textContent and value only.

import { h, icon } from '../dom.js';
import { formatNumber, t } from '../i18n.js';

export const PAGE_SIZE = 50;
export const MAX_PIECE = 5000;
export const MAX_PIECES = 400; // as notes.MAX_PIECES: Confirm all sends at most this many
export const TOPICS = [
  'identity', 'experience', 'education', 'skills', 'projects', 'achievements',
  'languages', 'interests', 'motivations', 'stories', 'preferences', 'facts', 'other',
];

// The pieces and what the user changed; no DOM, so it can be tested on its own.
export function createReviewModel(pieces) {
  let items = (pieces || []).map((piece, index) => ({
    key: index,
    text: String((piece && piece.text) || ''),
    topic: piece && TOPICS.includes(piece.topic) ? piece.topic : 'other',
    leftOut: Boolean(piece && piece.left_out),
    // Sorting the inbox: the ids of the inbox notes this piece came from. Never shown, never
    // changed by edits; sent back so the server empties exactly those notes.
    origins: piece && Array.isArray(piece.origins) ? piece.origins.slice() : null,
  }));
  const find = (key) => items.find((item) => item.key === key) || null;
  return {
    count: () => items.length,
    get: find,
    indexOf: (key) => items.findIndex((item) => item.key === key),
    setText(key, text) {
      const item = find(key);
      if (item) item.text = String(text);
    },
    setTopic(key, topic) {
      const item = find(key);
      if (item && TOPICS.includes(topic)) item.topic = topic;
    },
    remove(key) {
      items = items.filter((item) => item.key !== key);
    },
    pages: () => Math.max(1, Math.ceil(items.length / PAGE_SIZE)),
    page: (n) => items.slice(n * PAGE_SIZE, (n + 1) * PAGE_SIZE),
    // Keys of the pieces that are too long to be kept.
    problems: () => items.filter((item) => item.text.trim().length > MAX_PIECE).map((item) => item.key),
    // What Confirm all sends: an emptied box counts as removed.
    payload: () =>
      items
        .filter((item) => item.text.trim())
        .map((item) => {
          const piece = { text: item.text.trim(), topic: item.topic };
          if (item.origins) piece.origins = item.origins.slice();
          return piece;
        }),
  };
}

function rowsFor(text) {
  const lines = text.split('\n').length + Math.floor(text.length / 80);
  return Math.min(8, Math.max(2, lines));
}

// options: { pieces, removedHint, onConfirm(payload) -> Promise, onCancel() }. removedHint: one
// sentence on what becomes of removed pieces, added to the lead. Returns { element, model, focus() }.
export function renderReview({ pieces, removedHint = '', onConfirm, onCancel }) {
  const model = createReviewModel(pieces);
  let page = 0;
  let busy = false;

  const lead = h('p', { class: 'review-lead' });
  const list = h('ol', { class: 'review-list' });
  const pageLabel = h('span', { class: 'pager-label', 'aria-live': 'polite' });
  const prev = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.pager.previous') });
  const next = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.pager.next') });
  const pager = h('nav', { class: 'pager', 'aria-label': t('data.pager.label') }, prev, pageLabel, next);
  const problem = h('p', { class: 'field-error', role: 'alert' });
  const limit = h('p', { class: 'field-error review-limit', role: 'status', hidden: true });
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('data.review.cancel') });
  const confirm = h('button', { type: 'button', class: 'btn btn-primary' });
  const element = h(
    'div',
    { class: 'review' },
    lead,
    list,
    pager,
    limit,
    problem,
    h('footer', { class: 'dialog-actions' }, cancel, confirm)
  );

  function updateCounts() {
    const kept = model.payload().length;
    const n = model.count();
    const notes = t(n === 1 ? 'data.count.note_one' : 'data.count.note_many', { count: formatNumber(n) });
    lead.textContent = n
      ? [t('data.review.lead', { notes }), removedHint].filter(Boolean).join(' ')
      : t('data.review.none_left');
    confirm.textContent = t('data.review.confirm', { count: formatNumber(kept) });
    const tooMany = kept > MAX_PIECES;
    limit.hidden = !tooMany;
    limit.textContent = tooMany
      ? t('data.review.too_many', { count: formatNumber(kept), max: formatNumber(MAX_PIECES) })
      : '';
    confirm.disabled = busy || kept === 0 || tooMany || model.problems().length > 0;
    const pages = model.pages();
    pager.hidden = pages <= 1;
    const first = page * PAGE_SIZE + 1;
    const last = Math.min(model.count(), (page + 1) * PAGE_SIZE);
    pageLabel.textContent = t('data.review.range', {
      first: formatNumber(first),
      last: formatNumber(last),
      count: formatNumber(model.count()),
    });
    prev.disabled = page === 0;
    next.disabled = page >= pages - 1;
  }

  function row(item) {
    const number = model.indexOf(item.key) + 1;
    const textId = `review-text-${item.key}`;
    const topicId = `review-topic-${item.key}`;
    const select = h(
      'select',
      { class: 'field review-topic', id: topicId },
      TOPICS.map((topic) => h('option', { value: topic, text: t(`data.topic.${topic}`), selected: topic === item.topic }))
    );
    select.value = item.topic;
    select.addEventListener('change', () => model.setTopic(item.key, select.value));
    const error = h('p', { class: 'field-error' });
    const box = h('textarea', {
      class: 'field review-text',
      id: textId,
      rows: String(rowsFor(item.text)),
      spellcheck: 'true',
      'aria-label': t('data.review.text_label', { number }),
      props: { value: item.text },
    });
    box.addEventListener('input', () => {
      model.setText(item.key, box.value);
      const tooLong = box.value.trim().length > MAX_PIECE;
      error.textContent = tooLong ? t('data.review.too_long', { max: formatNumber(MAX_PIECE) }) : '';
      if (tooLong) box.setAttribute('aria-invalid', 'true');
      else box.removeAttribute('aria-invalid');
      updateCounts();
    });
    const remove = h(
      'button',
      {
        type: 'button',
        class: 'icon-btn review-remove',
        'aria-label': t('data.review.remove', { number }),
        title: t('data.review.remove', { number }),
      },
      icon('trash')
    );
    remove.addEventListener('click', () => {
      const index = model.indexOf(item.key);
      model.remove(item.key);
      if (page > model.pages() - 1) page = model.pages() - 1;
      draw();
      // Keep the keyboard where it was: the next piece's remove button, else the previous one.
      const buttons = list.querySelectorAll('.review-remove');
      const target = buttons[Math.min(index - page * PAGE_SIZE, buttons.length - 1)];
      if (target) target.focus();
      else confirm.focus();
    });
    return h(
      'li',
      { class: item.leftOut ? 'review-item is-left-out' : 'review-item', value: String(number) },
      h(
        'div',
        { class: 'review-item-head' },
        h('span', { class: 'review-number', 'aria-hidden': 'true', text: String(number) }),
        h('label', { class: 'visually-hidden', for: topicId, text: t('data.review.topic_label', { number }) }),
        select,
        item.leftOut ? h('span', { class: 'badge review-badge', text: t('data.review.left_out') }) : null,
        h('span', { class: 'review-spacer' }),
        remove
      ),
      box,
      error
    );
  }

  function draw() {
    list.replaceChildren(...model.page(page).map(row));
    list.start = page * PAGE_SIZE + 1;
    updateCounts();
  }

  prev.addEventListener('click', () => {
    if (page > 0) {
      page -= 1;
      draw();
      list.scrollIntoView({ block: 'start' });
    }
  });
  next.addEventListener('click', () => {
    if (page < model.pages() - 1) {
      page += 1;
      draw();
      list.scrollIntoView({ block: 'start' });
    }
  });
  cancel.addEventListener('click', () => {
    if (!busy && onCancel) onCancel();
  });
  confirm.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    problem.textContent = '';
    confirm.textContent = t('data.review.saving');
    confirm.disabled = true;
    try {
      await onConfirm(model.payload());
    } catch (exc) {
      problem.textContent = (exc && exc.message) || String(exc);
    }
    busy = false;
    if (element.isConnected) updateCounts();
  });

  draw();
  return { element, model, focus: () => (list.querySelector('select') || confirm).focus() };
}
