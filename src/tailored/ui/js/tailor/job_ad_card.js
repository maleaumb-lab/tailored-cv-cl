// Home's main card once the profile has a résumé: "Tailor your résumé to a job ad", with a paste
// box, "Choose a file" (PDF, Word, text) and drag and drop; then the tailorings still open, with
// Continue. Without a résumé, one line says to make or bring one first.
//
// adInput({onAdded}) is the paste / file / drop block, shared with the Tailor screen's first step.
// A dropped file never reaches Python as a path: the page reads it and sends base64 (10 MB).

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { openDialog } from '../editor/dialogs.js';
import { errorText, language, t } from '../i18n.js';
import { adErrorKey, adTitle, LIMITS, precheckFile } from './tailor_logic.js';

function carriesFiles(event) {
  const types = event.dataTransfer ? event.dataTransfer.types : null;
  return Boolean(types) && Array.prototype.indexOf.call(types, 'Files') >= 0;
}

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => {
      const text = String(reader.result || '');
      resolve(text.slice(text.indexOf(',') + 1)); // "data:<type>;base64,<data>"
    });
    reader.addEventListener('error', () => reject({ code: 'unreadable' }));
    reader.addEventListener('abort', () => reject({ code: 'unreadable' }));
    try {
      reader.readAsDataURL(file);
    } catch (exc) {
      reject({ code: 'unreadable' });
    }
  });
}

export function adErrorText(exc) {
  const key = adErrorKey(exc && exc.code);
  return key.startsWith('error.') ? errorText(exc) : t(key);
}

// The paste box, "Choose a file" and the drop area. onAdded(ad) runs once the ad is saved.
export function adInput({ onAdded, idPrefix = 'tailor-ad' }) {
  let busy = false;
  let depth = 0;
  const box = h('textarea', {
    class: 'field tailor-paste',
    id: `${idPrefix}-text`,
    rows: '6',
    maxlength: String(LIMITS.adText * 2),
    placeholder: t('tailor.card.paste_placeholder'),
    spellcheck: 'false',
  });
  const error = h('p', { class: 'field-error', role: 'alert' });
  const choose = h('button', { type: 'button', class: 'btn' }, icon('upload'), h('span', { text: t('tailor.card.choose') }));
  const next = h('button', { type: 'submit', class: 'btn btn-primary tailor-continue', props: { disabled: true } },
    h('span', { text: t('tailor.card.continue') }));
  const status = h('p', { class: 'tailor-drop-status', role: 'status' });
  const form = h(
    'form',
    { class: 'dropzone tailor-drop', novalidate: true },
    h('label', { class: 'visually-hidden', for: `${idPrefix}-text`, text: t('tailor.card.paste_label') }),
    box,
    h(
      'div',
      { class: 'tailor-drop-row' },
      choose,
      h('span', { class: 'tailor-drop-hint', text: t('tailor.card.or_drop') }),
      h('span', { class: 'tailor-drop-gap' }),
      next
    ),
    status,
    error
  );

  function setBusy(on, message) {
    busy = on;
    choose.disabled = on;
    next.disabled = on || !box.value.trim();
    form.classList.toggle('is-busy', on);
    status.textContent = on ? message || t('tailor.card.reading') : '';
  }

  async function add(task) {
    if (busy) return;
    error.textContent = '';
    setBusy(true);
    let ad = null;
    try {
      ad = await task();
    } catch (exc) {
      setBusy(false);
      if (!exc || exc.code !== 'cancelled') error.textContent = adErrorText(exc);
      return;
    }
    setBusy(false);
    onAdded(ad);
  }

  box.addEventListener('input', () => {
    next.disabled = busy || !box.value.trim();
    if (error.textContent) error.textContent = '';
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const text = box.value.trim();
    if (!text) {
      error.textContent = t('tailor.job.error_empty');
      box.focus();
      return;
    }
    add(() => call('job_ad_add_text', text));
  });
  choose.addEventListener('click', () => add(() => call('job_ad_choose_file')));

  form.addEventListener('dragenter', (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    depth += 1;
    form.classList.add('is-over');
  });
  form.addEventListener('dragover', (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
  });
  form.addEventListener('dragleave', () => {
    depth = Math.max(0, depth - 1);
    if (!depth) form.classList.remove('is-over');
  });
  form.addEventListener('drop', (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    depth = 0;
    form.classList.remove('is-over');
    const file = (event.dataTransfer.files || [])[0];
    if (!file || busy) return;
    add(async () => {
      precheckFile(file);
      const data = await readBase64(file);
      return call('job_ad_add_dropped', file.name, data);
    });
  });

  return { element: form, focus: () => box.focus() };
}

// ---------- the open tailorings ----------

function statusText(record) {
  if (record.status === 'waiting' && record.answer_ready) return t('tailor.status.ready');
  return t(`tailor.status.${record.status}`);
}

function openList(records, { go, onChange }) {
  const list = h('ul', { class: 'tailor-open-list' });
  function row(record) {
    const error = h('span', { class: 'field-error', role: 'alert' });
    const remove = h('button', { type: 'button', class: 'btn btn-quiet', text: t('tailor.open.remove') });
    const resume = h('button', { type: 'button', class: 'btn', text: t('tailor.open.continue') });
    const name = adTitle(record.job_ad) || t('tailor.open.untitled');
    const item = h(
      'li',
      { class: 'tailor-open-row', dataset: { ad: record.job_ad_id } },
      h(
        'span',
        { class: 'tailor-open-text' },
        h('span', { class: 'tailor-open-name', text: name, title: name }),
        h('span', { class: `tailor-open-status is-${record.status}`, text: statusText(record) }),
        error
      ),
      remove,
      resume
    );
    resume.addEventListener('click', () => go('tailor', { tailoringId: record.id }));
    remove.addEventListener('click', async () => {
      remove.disabled = true;
      try {
        await call('tailoring_discard', record.id);
        item.remove();
        onChange();
      } catch (exc) {
        error.textContent = errorText(exc);
        remove.disabled = false;
      }
    });
    return item;
  }
  list.append(...records.map(row));
  return list;
}

// ---------- the saved job ads (folded): Remove takes the ad and its tailorings away ----------

function dayText(iso) {
  const date = new Date(String(iso || '').replace(/(\.\d{3})\d+/, '$1'));
  if (Number.isNaN(date.getTime())) return '';
  try {
    return date.toLocaleDateString(language(), { day: 'numeric', month: 'short', year: 'numeric' });
  } catch (ignored) {
    return date.toDateString();
  }
}

// The lines of the question asked before an ad is removed, from job_ad_removal's counts
// {finished, checks, unfinished}: { lead, items: [text], keep }.
export function removalText(name, counts) {
  const c = counts || {};
  const plural = (key, n) => t(`tailor.ads.confirm_${key}_${n === 1 ? 'one' : 'many'}`, { count: n });
  const items = [];
  if (c.finished > 0) items.push(plural('finished', c.finished));
  if (c.checks > 0) items.push(plural('checks', c.checks));
  if (c.unfinished > 0) items.push(plural('unfinished', c.unfinished));
  // Write a cover letter: the letters made for the ad lose their "Facts to check" note (an
  // item of the list); the letters themselves stay, and the keep line says so.
  const letters = Number(c.letters) || 0;
  if (letters > 0) items.push(plural('letters', letters));
  return {
    lead: t(items.length ? 'tailor.ads.confirm_lead' : 'tailor.ads.confirm_lead_alone', { name }),
    items,
    keep: letters > 0 ? t('tailor.ads.confirm_keep_letters') : c.finished > 0 ? t('tailor.ads.confirm_keep') : '',
  };
}

// Asks before removing an ad, saying what goes with it. Resolves true to remove.
export async function confirmAdRemoval(ad, name) {
  const counts = await call('job_ad_removal', ad.id);
  const text = removalText(name, counts);
  const body = [];
  if (text.items.length) body.push(h('ul', { class: 'tailor-remove-list' }, ...text.items.map((item) => h('li', { text: item }))));
  if (text.keep) body.push(h('p', { class: 'dialog-lead', text: text.keep }));
  const value = await openDialog({
    title: t('tailor.ads.confirm_title'),
    lead: text.lead,
    body,
    actions: [
      { label: t('editor.cancel'), value: false, kind: 'quiet' },
      { label: t('tailor.ads.confirm'), value: true, kind: 'danger' },
    ],
    dismiss: false,
    focus: 0,
  });
  return value === true;
}

// ads: job_ads_list rows; remove(id) -> Promise; confirm(ad, name) -> Promise<boolean>, asked
// first (the card asks with confirmAdRemoval). Returns the block, or null when there is none.
export function jobAdsList(ads, { remove, confirm }) {
  if (!Array.isArray(ads) || !ads.length) return null;
  const summaryText = h('summary', { text: t('tailor.ads.title', { count: ads.length }) });
  const list = h('ul', { class: 'tailor-open-list tailor-ad-list' });
  const block = h('details', { class: 'tailor-ads' }, summaryText, h('p', { class: 'tailor-hint', text: t('tailor.ads.hint') }), list);
  for (const ad of ads) {
    const name = adTitle(ad) || t('tailor.open.untitled');
    const error = h('span', { class: 'field-error', role: 'alert' });
    const button = h('button', { type: 'button', class: 'btn btn-quiet tailor-ad-remove', text: t('tailor.ads.remove'),
      'aria-label': t('tailor.ads.remove_named', { name }) });
    const row = h('li', { class: 'tailor-open-row tailor-ad-row' },
      h('span', { class: 'tailor-open-text' },
        h('span', { class: 'tailor-open-name', text: name, title: name }),
        h('span', { class: 'tailor-open-status', text: dayText(ad.created_at) }),
        error),
      button);
    button.addEventListener('click', async () => {
      button.disabled = true;
      error.textContent = '';
      try {
        if (confirm && !(await confirm(ad, name))) {
          button.disabled = false;
          return;
        }
        await remove(ad.id);
      } catch (exc) {
        if (!exc || exc.code !== 'not_found') {
          error.textContent = errorText(exc);
          button.disabled = false;
          return;
        }
      }
      row.remove();
      const left = list.children.length;
      if (!left) block.remove();
      else summaryText.textContent = t('tailor.ads.title', { count: left });
    });
    list.append(row);
  }
  return block;
}

// ---------- the card ----------

// ctx: { state, go(view, params), setAi(ai), refresh() }
export function jobAdCard(ctx) {
  const holder = h('div', { class: 'tailor-home', 'aria-busy': 'true' });

  function noResume() {
    const open = h('button', { type: 'button', class: 'btn', on: { click: () => ctx.go('resume_editor') } },
      icon('resume'), h('span', { text: t('tailor.card.open_editor') }));
    holder.replaceChildren(
      h('div', { class: 'tailor-need' },
        h('span', { class: 'tailor-need-icon', 'aria-hidden': 'true' }, icon('spark')),
        h('p', { class: 'tailor-need-text', text: t('tailor.card.need_resume') }),
        open)
    );
  }

  function noAiNote() {
    if (ctx.state.ai.mode !== 'none') return null;
    const error = h('span', { class: 'field-error', role: 'alert' });
    const use = h('button', { type: 'button', class: 'btn', text: t('home.use_copy_paste') });
    use.addEventListener('click', async () => {
      use.disabled = true;
      try {
        ctx.setAi(await call('ai_set_mode', 'copy_paste'));
        ctx.refresh();
      } catch (exc) {
        error.textContent = errorText(exc);
        use.disabled = false;
      }
    });
    return h('div', { class: 'tailor-noai' }, h('p', { text: t('tailor.card.no_ai') }), use, error);
  }

  function card(open, jobAds) {
    const input = adInput({ onAdded: (ad) => ctx.go('tailor', { jobAdId: ad.id, cut: Boolean(ad.cut) }) });
    const section = h(
      'section',
      { class: 'card tailor-card', 'aria-labelledby': 'tailor-card-title' },
      h(
        'div',
        { class: 'tailor-card-head' },
        h('span', { class: 'tailor-card-icon', 'aria-hidden': 'true' }, icon('spark')),
        h(
          'div',
          { class: 'tailor-card-intro' },
          h('h2', { class: 'tailor-card-title', id: 'tailor-card-title', text: t('tailor.card.title') }),
          h('p', { class: 'tailor-card-lead', text: t('tailor.card.lead') })
        )
      ),
      noAiNote(),
      input.element
    );
    const parts = [section];
    if (open.length) {
      const block = h('div', { class: 'tailor-open' }, h('h3', { class: 'section-title', text: t('tailor.open.title') }));
      const list = openList(open, { go: ctx.go, onChange: () => { if (!list.children.length) block.remove(); } });
      block.append(list);
      parts.push(block);
    }
    const ads = jobAdsList(jobAds, {
      confirm: confirmAdRemoval,
      remove: async (id) => {
        await call('job_ad_delete', id);
        // its tailorings went with it
        for (const row of Array.from(holder.querySelectorAll('.tailor-open .tailor-open-row'))) {
          if (row.dataset.ad === id) row.remove();
        }
        const openBlock = holder.querySelector('.tailor-open');
        if (openBlock && !openBlock.querySelector('.tailor-open-row')) openBlock.remove();
      },
    });
    if (ads) parts.push(ads);
    holder.replaceChildren(...parts);
  }

  async function load() {
    let choices;
    try {
      choices = await call('tailor_choices');
    } catch (ignored) {
      holder.replaceChildren(); // no profile yet: nothing to show
      holder.removeAttribute('aria-busy');
      return;
    }
    holder.removeAttribute('aria-busy');
    if (!choices.documents.length) noResume();
    else card(choices.open || [], choices.job_ads || []);
  }

  load();
  return holder;
}
