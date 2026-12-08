// Job Spotter: how offers come in. A paste box for one offer or several at once (a whole alert
// email, a results page copied by hand: Python splits it), an optional link, "Choose files" and
// a drop area for .txt, .md, .eml, .pdf and .docx files, several at once.
// A dropped file never reaches Python as a path: the page reads it and sends base64 (10 MB).
// No network: nothing here fetches a page or a job board.

import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, formatNumber, t } from '../i18n.js';
import { LIMITS, precheckFile } from './spotter_logic.js';

function carriesFiles(event) {
  const types = event.dataTransfer ? event.dataTransfer.types : null;
  return Boolean(types) && Array.prototype.indexOf.call(types, 'Files') >= 0;
}

export function readBase64(file) {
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

// One line for what a paste or a file gave: "3 offers added", "2 added, 1 already here".
export function resultLine(result, name) {
  const added = (result.added || []).length;
  const dup = Number(result.duplicates) || 0;
  let text;
  if (!added && !dup) text = t('spotter.intake.none_found');
  else if (!dup) text = t(added === 1 ? 'spotter.intake.added_one' : 'spotter.intake.added_many', { count: formatNumber(added) });
  else if (!added) text = t(dup === 1 ? 'spotter.intake.dup_one' : 'spotter.intake.dup_many', { count: formatNumber(dup) });
  else text = t('spotter.intake.added_and_dup', { added: formatNumber(added), dup: formatNumber(dup) });
  // a refused repeat is always named, never dropped in silence
  const names = (result.duplicate_titles || []).filter(Boolean).map(String);
  if (names.length) {
    text = `${text} ${t('spotter.intake.dup_names', { names: names.join(' ; ') })}`;
    if (dup > names.length) text = `${text} ${t('spotter.intake.dup_more', { count: formatNumber(dup - names.length) })}`;
  }
  return name ? t('spotter.intake.file_line', { name, text }) : text;
}

export const MAX_DROPPED = 20; // files taken from one drop or one choice

function fileError(name, exc) {
  return t('spotter.intake.file_line', { name, text: errorText(exc) });
}

// The intake card. onAdded(offers) runs after each paste or file with the offers kept.
export function intakeCard({ onAdded, onClose }) {
  let busy = false;
  let depth = 0;
  const box = h('textarea', {
    class: 'field sp-paste', id: 'sp-paste', rows: '7', maxlength: String(LIMITS.paste),
    placeholder: t('spotter.intake.paste_placeholder'), spellcheck: 'false',
  });
  const link = h('input', {
    class: 'field sp-link', id: 'sp-link', type: 'url', inputmode: 'url', maxlength: '2000', autocomplete: 'off',
    placeholder: 'https://', spellcheck: 'false',
  });
  const add = h('button', { type: 'submit', class: 'btn btn-primary', props: { disabled: true } }, h('span', { text: t('spotter.intake.add') }));
  const choose = h('button', { type: 'button', class: 'btn' }, icon('upload'), h('span', { text: t('spotter.intake.choose') }));
  const close = onClose ? h('button', { type: 'button', class: 'btn btn-quiet', text: t('spotter.intake.close') }) : null;
  const status = h('p', { class: 'sp-intake-status', role: 'status' });
  const results = h('ul', { class: 'sp-intake-results', 'aria-live': 'polite' });
  const error = h('p', { class: 'field-error', role: 'alert' });

  const form = h(
    'form',
    { class: 'card dropzone sp-intake', novalidate: true },
    h('h2', { class: 'sp-intake-title', text: t('spotter.intake.title') }),
    h('p', { class: 'sp-intake-lead', text: t('spotter.intake.lead') }),
    h('label', { class: 'edit-label', for: 'sp-paste', text: t('spotter.intake.paste_label') }),
    box,
    h('div', { class: 'sp-intake-link' },
      h('label', { class: 'edit-label', for: 'sp-link', text: t('spotter.intake.link_label') }),
      link,
      h('p', { class: 'sp-hint', text: t('spotter.intake.link_hint') })),
    h('div', { class: 'sp-intake-row' },
      choose,
      h('span', { class: 'sp-hint', text: t('spotter.intake.or_drop') }),
      h('span', { class: 'sp-gap' }),
      close,
      add),
    status,
    error,
    results
  );

  function setBusy(on) {
    busy = on;
    choose.disabled = on;
    add.disabled = on || !box.value.trim();
    form.classList.toggle('is-busy', on);
    status.textContent = on ? t('spotter.intake.reading') : '';
  }

  function say(line, isError = false) {
    results.prepend(h('li', { class: isError ? 'is-error' : '', text: line }));
    while (results.children.length > 8) results.lastChild.remove();
  }

  async function run(task) {
    if (busy) return;
    error.textContent = '';
    setBusy(true);
    try {
      await task();
    } finally {
      setBusy(false);
    }
  }

  box.addEventListener('input', () => {
    add.disabled = busy || !box.value.trim();
    if (error.textContent) error.textContent = '';
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const text = box.value;
    if (!text.trim()) {
      error.textContent = t('spotter.intake.error_empty');
      box.focus();
      return;
    }
    run(async () => {
      try {
        const result = await call('spotter_add_text', text, link.value.trim() || null);
        say(resultLine(result));
        box.value = '';
        link.value = '';
        add.disabled = true;
        onAdded(result.added || []);
      } catch (exc) {
        error.textContent = errorText(exc);
      }
    });
  });

  choose.addEventListener('click', () => run(async () => {
    try {
      const done = await call('spotter_choose_files');
      const kept = [];
      for (const file of done.files || []) {
        if (file.ok) {
          say(resultLine(file, file.name));
          kept.push(...(file.added || []));
        } else {
          say(fileError(file.name, file.error), true);
        }
      }
      if (done.skipped) say(t('spotter.intake.too_many_files', { count: formatNumber(done.skipped), max: formatNumber(MAX_DROPPED) }), true);
      onAdded(kept);
    } catch (exc) {
      if (!exc || exc.code !== 'cancelled') error.textContent = errorText(exc);
    }
  }));

  async function addFiles(files) {
    const kept = [];
    for (const file of files) {
      const problem = precheckFile(file);
      if (problem) {
        say(fileError(file.name, { code: problem }), true);
        continue;
      }
      try {
        const data = await readBase64(file);
        const result = await call('spotter_add_dropped', file.name, data);
        say(resultLine(result, file.name));
        kept.push(...(result.added || []));
      } catch (exc) {
        say(fileError(file.name, exc), true);
      }
    }
    onAdded(kept);
  }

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
    const all = Array.prototype.slice.call(event.dataTransfer.files || []);
    const files = all.slice(0, MAX_DROPPED);
    if (!files.length || busy) return;
    run(async () => {
      await addFiles(files);
      if (all.length > files.length) {
        say(t('spotter.intake.too_many_files', { count: formatNumber(all.length - files.length), max: formatNumber(MAX_DROPPED) }), true);
      }
    });
  });
  if (close) close.addEventListener('click', onClose);

  return { element: form, focus: () => box.focus(), addFiles: (files) => run(() => addFiles(files)) };
}
