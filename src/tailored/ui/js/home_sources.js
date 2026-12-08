// The two drop zones on Home (Résumé, Cover letter): each takes a file through the "Choose a
// file" button (the Mac file window, opened by Python) or by drag and drop, keeps a copy of the
// original in the profile, and lists what was added. Nothing here reads the file's content.
//
// A dropped file never reaches Python as a path, so the page reads it with FileReader and sends
// it as base64 (limit 25 MB, checked here before reading and again in Python after decoding).

import { call } from './bridge.js';
import { h, icon } from './dom.js';
import { errorText, formatNumber, language, t } from './i18n.js';
import { createProgress } from './progress.js';

const MAX_BYTES = 25 * 1024 * 1024;
const EXTENSIONS = ['.docx', '.pdf', '.pages'];

const ZONES = [
  { kind: 'resume', icon: 'resume', label: 'home.zone_resume' },
  { kind: 'letter', icon: 'letter', label: 'home.zone_letter' },
];

// ---------- small helpers ----------

function carriesFiles(event) {
  const types = event.dataTransfer ? event.dataTransfer.types : null;
  return Boolean(types) && Array.prototype.indexOf.call(types, 'Files') >= 0;
}

function extensionOf(name) {
  const dot = String(name).lastIndexOf('.');
  return dot > 0 ? String(name).slice(dot).toLowerCase() : '';
}

function oneDecimal(n) {
  return formatNumber(Math.round(n * 10) / 10);
}

export function sizeText(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return t('source.size_bytes', { n: formatNumber(n) });
  if (n < 1024 * 1024) return t('source.size_kb', { n: oneDecimal(n / 1024) });
  return t('source.size_mb', { n: oneDecimal(n / (1024 * 1024)) });
}

function dateText(iso) {
  // Python writes microseconds; older WebKit only parses milliseconds.
  const date = new Date(String(iso).replace(/(\.\d{3})\d+/, '$1'));
  if (Number.isNaN(date.getTime())) return '';
  try {
    return date.toLocaleDateString(language(), { day: 'numeric', month: 'short', year: 'numeric' });
  } catch (ignored) {
    return date.toDateString();
  }
}

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => {
      const text = String(reader.result || '');
      resolve(text.slice(text.indexOf(',') + 1)); // "data:<type>;base64,<data>"
    });
    reader.addEventListener('error', () => reject({ code: 'bad_file' }));
    reader.addEventListener('abort', () => reject({ code: 'bad_file' }));
    try {
      reader.readAsDataURL(file);
    } catch (exc) {
      reject({ code: 'bad_file' });
    }
  });
}

// What the page can refuse without reading the file.
function precheck(file) {
  if (!EXTENSIONS.includes(extensionOf(file.name))) throw { code: 'bad_type' };
  if (file.size > MAX_BYTES) throw { code: 'too_big' };
}

// ---------- the "…" menu: one at a time, shared by both zones ----------

let openMenu = null; // { element, button }

function closeMenu({ restoreFocus = false } = {}) {
  if (!openMenu) return;
  const { element, button } = openMenu;
  openMenu = null;
  element.remove();
  button.setAttribute('aria-expanded', 'false');
  if (restoreFocus && button.isConnected) button.focus();
}

document.addEventListener('mousedown', (event) => {
  if (openMenu && !openMenu.element.contains(event.target) && !openMenu.button.contains(event.target)) closeMenu();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && openMenu) {
    event.preventDefault();
    closeMenu({ restoreFocus: true });
  }
});
window.addEventListener('resize', () => closeMenu());
window.addEventListener('scroll', () => closeMenu(), true);

function showMenu(button, name, entries) {
  if (openMenu && openMenu.button === button) {
    closeMenu();
    return;
  }
  closeMenu();
  const items = entries.map((entry) =>
    h(
      'button',
      {
        type: 'button',
        class: entry.danger ? 'menu-item is-danger' : 'menu-item',
        role: 'menuitem',
        on: {
          click: () => {
            closeMenu();
            entry.run();
          },
        },
      },
      icon(entry.icon),
      h('span', { text: entry.label })
    )
  );
  const element = h('div', { class: 'menu', role: 'menu', 'aria-label': t('source.more', { name }) }, items);
  document.body.append(element);
  const rect = button.getBoundingClientRect();
  let top = rect.bottom + 4;
  if (top + element.offsetHeight > window.innerHeight - 8) top = rect.top - 4 - element.offsetHeight;
  element.style.top = `${Math.max(8, top)}px`;
  element.style.left = `${Math.max(8, rect.right - element.offsetWidth)}px`;
  element.addEventListener('keydown', (event) => {
    const index = items.indexOf(document.activeElement);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      items[(index + step + items.length) % items.length].focus();
    } else if (event.key === 'Tab') {
      event.preventDefault();
      closeMenu({ restoreFocus: true });
    }
  });
  button.setAttribute('aria-expanded', 'true');
  openMenu = { element, button };
  items[0].focus();
}

// ---------- one zone ----------

function createZone(info, go) {
  const label = t(info.label);
  let files = [];
  let busy = false;
  let depth = 0; // dragenter / dragleave also fire for children

  const choose = h('button', { type: 'button', class: 'btn btn-primary', text: t('home.choose_file') });
  const progressHolder = h('div', { class: 'source-progress', hidden: true });
  const note = h('p', { class: 'source-note', role: 'status', hidden: true });
  const list = h('ul', { class: 'source-list' });
  const next = h('p', { class: 'source-next', text: t('import.home_hint') }); // Import a file
  const filesBlock = h('div', { class: 'source-files', hidden: true }, list, next);

  const el = h(
    'div',
    { class: 'dropzone', role: 'group', 'aria-label': label, dataset: { kind: info.kind } },
    h('span', { class: 'dropzone-icon', 'aria-hidden': 'true' }, icon(info.icon), h('span', { class: 'dropzone-badge' }, icon('upload'))),
    h('span', { class: 'dropzone-title', text: label }),
    choose,
    h('span', { class: 'dropzone-hint', text: t('home.or_drop') }),
    h('span', { class: 'dropzone-formats', text: t('home.zone_formats') }),
    progressHolder,
    note,
    filesBlock
  );

  const progress = createProgress(progressHolder);

  function setNote(text, tone) {
    note.textContent = text || '';
    note.hidden = !text;
    note.classList.toggle('is-error', tone === 'error');
    note.setAttribute('role', tone === 'error' ? 'alert' : 'status');
  }

  function setBusy(on) {
    busy = on;
    choose.disabled = on;
    el.classList.toggle('is-busy', on);
    progressHolder.hidden = !on;
    if (on) progress.update({ id: 'source', state: 'indeterminate', stage: 'source.reading', fill: 0 });
  }

  function renderFiles() {
    list.replaceChildren(...files.map(row));
    filesBlock.hidden = files.length === 0;
    el.classList.toggle('has-files', files.length > 0);
    choose.textContent = files.length ? t('source.add_another') : t('home.choose_file');
  }

  function row(file) {
    const more = h(
      'button',
      {
        type: 'button',
        class: 'icon-btn',
        'aria-label': t('source.more', { name: file.original_name }),
        'aria-haspopup': 'menu',
        'aria-expanded': 'false',
      },
      icon('more')
    );
    const item = h(
      'li',
      { class: 'source-row', dataset: { id: file.id } },
      h('span', { class: 'source-row-icon', 'aria-hidden': 'true' }, icon(info.icon)),
      h(
        'span',
        { class: 'source-row-text' },
        h('span', { class: 'source-name', title: file.original_name, text: file.original_name }),
        h('span', { class: 'source-meta', text: [sizeText(file.size), dateText(file.created_at)].filter(Boolean).join(' · ') })
      ),
      // Import a file: read it into an editable document (import/import_view.js)
      go ? h('button', { type: 'button', class: 'btn btn-quiet source-editable', text: t('import.make_editable'),
        'aria-label': t('import.make_editable_named', { name: file.original_name }),
        on: { click: () => go('import', { fileId: file.id, kind: info.kind }) } }) : null,
      more
    );
    more.addEventListener('click', () =>
      showMenu(more, file.original_name, [
        { icon: 'external', label: t('source.show_in_finder'), run: () => reveal(file) },
        { icon: 'trash', label: t('source.remove'), danger: true, run: () => confirmRemove(item, file, more) },
      ])
    );
    return item;
  }

  async function reveal(file) {
    try {
      await call('source_reveal', file.id);
    } catch (exc) {
      setNote(errorText(exc), 'error');
    }
  }

  function confirmRemove(item, file, more) {
    const error = h('span', { class: 'source-confirm-error', role: 'alert', hidden: true });
    const yes = h('button', { type: 'button', class: 'btn btn-danger', text: t('source.remove') });
    const no = h('button', { type: 'button', class: 'btn', text: t('source.cancel') });
    const box = h(
      'div',
      { class: 'source-confirm', role: 'group', 'aria-label': t('source.remove_confirm', { name: file.original_name }) },
      h('p', { class: 'source-confirm-text', text: t('source.remove_confirm', { name: file.original_name }) }),
      error,
      h('div', { class: 'source-confirm-actions' }, no, yes)
    );
    const bar = Array.from(item.children);
    item.classList.add('is-confirming');
    item.replaceChildren(box);
    function back() {
      item.classList.remove('is-confirming');
      item.replaceChildren(...bar);
      if (more.isConnected) more.focus();
    }
    no.addEventListener('click', back);
    box.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        back();
      }
    });
    yes.addEventListener('click', async () => {
      yes.disabled = true;
      no.disabled = true;
      try {
        await call('source_delete', file.id);
      } catch (exc) {
        if (exc && exc.code !== 'not_found') {
          error.textContent = errorText(exc);
          error.hidden = false;
          yes.disabled = false;
          no.disabled = false;
          return;
        }
      }
      files = files.filter((f) => f.id !== file.id);
      renderFiles();
      setNote('');
      choose.focus();
    });
    no.focus();
  }

  // Runs one "add" (the dialog, or one dropped file) and shows what came of it.
  async function add(task) {
    setNote('');
    setBusy(true);
    let row = null;
    try {
      row = await task();
    } catch (exc) {
      if (!exc || exc.code !== 'cancelled') setNote(errorText(exc), 'error');
      setBusy(false);
      return false;
    }
    setBusy(false);
    if (row.duplicate) {
      setNote(t('source.duplicate'));
    } else {
      files = [row, ...files.filter((f) => f.id !== row.id)];
      renderFiles();
    }
    return true;
  }

  choose.addEventListener('click', () => {
    if (busy) return;
    add(() => call('source_choose', info.kind));
  });

  async function addDropped(file) {
    return add(async () => {
      precheck(file);
      const data = await readBase64(file);
      return call('source_add_dropped', info.kind, file.name, data);
    });
  }

  el.addEventListener('dragenter', (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    depth += 1;
    el.classList.add('is-over');
  });
  el.addEventListener('dragover', (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
  });
  el.addEventListener('dragleave', () => {
    depth = Math.max(0, depth - 1);
    if (!depth) el.classList.remove('is-over');
  });
  el.addEventListener('drop', async (event) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    depth = 0;
    el.classList.remove('is-over');
    if (busy) return;
    const dropped = Array.from(event.dataTransfer.files || []);
    for (const file of dropped) {
      if (!(await addDropped(file))) break; // the problem is shown; the rest wait for another drop
    }
  });

  return {
    el,
    setFiles(rows) {
      files = rows;
      renderFiles();
    },
  };
}

// The zones for Home. They fill in with the profile's files once Python has listed them.
export function sourceZones({ go } = {}) {
  closeMenu();
  const zones = ZONES.map((info) => ({ info, zone: createZone(info, go) }));
  const holder = h('div', { class: 'zones' }, ...zones.map((z) => z.zone.el));
  call('source_list')
    .then((rows) => {
      for (const { info, zone } of zones) zone.setFiles(rows.filter((row) => row.kind === info.kind));
    })
    .catch(() => {
      // No profile yet or the list could not be read: the zones simply start empty.
    });
  return holder;
}
