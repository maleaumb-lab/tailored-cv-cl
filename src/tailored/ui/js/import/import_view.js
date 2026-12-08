// Import a file: read a kept Word, PDF or Pages file, review what went where, save it as a document.
//
// Route "import" with params:
//   {fileId, kind}  start reading that kept file (Home's "Make it editable")
//   {kind}          pick a kept file of that kind or choose a new one (the editors' "From a file…")
//   {importId}      show an import already read (after a language change, for example)
// Nothing is saved before "Save"; "Cancel" and leaving (after a question) forget the import.
// The left column lists the file's lines page by page; the right side draws the document with
// the real renderer. A click on one side shows the matching part of the other. Each line has a
// "Move to…" button: the document is built again from the lines (undo just above the panes).
// Saving while the words of the file and of the document differ needs a second confirmation
// that lists what differs. Quitting the app with an import not saved asks first (the editors'
// quit guard, editor_shell.js).
import { call } from '../bridge.js';
import { h, icon } from '../dom.js';
import { errorText, t } from '../i18n.js';
import { createProgress, watchTask } from '../progress.js';
import { openAiPanel } from '../ai_panel.js';
import { openDialog } from '../editor/dialogs.js';
import { registerQuitGuard } from '../editor/editor_shell.js';
import * as render from '../doc/render.js';
import { list as listTemplates } from '../doc/templates.js';
import { toNodes } from '../doc/inline.js';
import * as logic from './import_logic.js';

let current = null; // {importId, pending, cleanup: [], go}

function setPending(mine, value) {
  mine.pending = value;
  quitGuard.changed();
}

// Command+Q or closing the window with an import read but not saved: the same question as the
// editors' (they are asked in turn); "Quit without saving" forgets the import.
const quitGuard = registerQuitGuard({
  hasUnsavedChanges: () => Boolean(current && current.pending && current.importId),
  async askBeforeQuit() {
    if (!current || !current.pending || !current.importId) return true;
    const value = await openDialog({
      title: t('import.quit.title'),
      lead: t('import.quit.lead'),
      actions: [
        { label: t('import.quit.stay'), value: 'stay', kind: 'quiet' },
        { label: t('import.quit.quit'), value: 'quit', kind: 'danger' },
      ],
      dismiss: 'stay',
    });
    if (value !== 'quit') return false;
    const id = current && current.importId;
    if (current) setPending(current, false);
    if (id) await call('import_discard', id).catch(() => {});
    return true;
  },
  // The question could not be shown: an import is never saved without its review; stay open.
  saveBeforeQuit: async () => !(current && current.pending && current.importId),
  confirmLeave: () => confirmLeaveImport(),
});

// The text the renderer shows for a stored text.
function shownText(text) {
  const box = document.createElement('div');
  for (const node of toNodes(text)) box.appendChild(node);
  return box.textContent;
}

export function leaveImport() {
  if (!current) return;
  for (const fn of current.cleanup) fn();
  current = null;
  quitGuard.changed();
}

// Before another view or profile: an import read but not saved asks first. -> Promise<bool>
export async function confirmLeaveImport() {
  if (!current || !current.pending || !current.importId) return true;
  const value = await openDialog({
    title: t('import.leave.title'),
    lead: t('import.leave.lead'),
    actions: [
      { label: t('import.leave.stay'), value: 'stay', kind: 'quiet' },
      { label: t('import.leave.discard'), value: 'discard', kind: 'danger' },
    ],
    dismiss: 'stay',
  });
  if (value !== 'discard') return false;
  const id = current && current.importId;
  if (current) setPending(current, false);
  if (id) call('import_discard', id).catch(() => {});
  return true;
}

export function renderImport(ctx) {
  leaveImport();
  const params = ctx.params || {};
  const mine = { importId: params.importId || null, pending: false, cleanup: [], go: ctx.go };
  current = mine;
  const alive = () => current === mine && root.isConnected;
  let view = null; // import_get's answer
  let warningDone = false;
  let selected = null; // {line} or {path}
  let moved = null; // {n}: the last line moved (its notice offers Undo)

  const subtitle = h('p', { class: 'view-subtitle' });
  const body = h('div', { class: 'import-body' });
  const root = h(
    'section',
    { class: 'view view-import' },
    h('header', { class: 'view-head' }, h('h1', { class: 'view-title', tabindex: '-1', text: t('import.title') }), subtitle),
    body
  );

  // Leaving through the sidebar asks first (capture: before the router's own listener).
  const sidebar = document.getElementById('sidebar');
  if (sidebar) {
    const guard = async (event) => {
      const button = event.target.closest && event.target.closest('[data-view]');
      if (!button || !mine.pending || !alive()) return;
      event.preventDefault();
      event.stopPropagation();
      if (await confirmLeaveImport()) ctx.go(button.dataset.view);
    };
    sidebar.addEventListener('click', guard, true);
    mine.cleanup.push(() => sidebar.removeEventListener('click', guard, true));
  }

  function problem(text, ...extra) {
    return h(
      'div',
      { class: 'notice is-error', role: 'alert' },
      h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
      h('div', {}, h('p', { class: 'import-problem-text', text }), ...extra)
    );
  }

  function backHome() {
    return h('button', { type: 'button', class: 'btn', text: t('import.back_home'), on: { click: () => ctx.go('home') } });
  }

  // ---------- 1. which file (from the editors' "From a file…") ----------

  async function pickStep(kind) {
    subtitle.textContent = t(kind === 'letter' ? 'import.pick.subtitle_letter' : 'import.pick.subtitle_resume');
    const list = h('ul', { class: 'import-pick-list' });
    const note = h('p', { class: 'field-error', role: 'alert' });
    const choose = h('button', { type: 'button', class: 'btn btn-primary', text: t('import.pick.choose') });
    choose.addEventListener('click', async () => {
      note.textContent = '';
      try {
        const row = await call('source_choose', kind);
        if (alive()) start(row.id, kind);
      } catch (exc) {
        if (alive() && exc.code !== 'cancelled') note.textContent = errorText(exc);
      }
    });
    body.replaceChildren(h('div', { class: 'card import-pick' }, h('p', { text: t('import.pick.lead') }), list, h('div', { class: 'import-actions' }, choose, backHome()), note));
    let rows = [];
    try {
      rows = (await call('source_list')).filter((row) => row.kind === kind);
    } catch (exc) {
      note.textContent = errorText(exc);
    }
    if (!alive()) return;
    list.replaceChildren(...rows.map((row) => h('li', { class: 'import-pick-row' },
      h('span', { class: 'import-pick-name', text: row.original_name }),
      h('button', { type: 'button', class: 'btn', text: t('import.make_editable'), on: { click: () => start(row.id, kind) } }))));
    list.hidden = rows.length === 0;
  }

  // ---------- 2. reading ----------

  async function start(fileId, kind) {
    subtitle.textContent = t('import.reading');
    const holder = h('div', { class: 'import-progress' });
    const stop = h('button', { type: 'button', class: 'btn btn-quiet', text: t('import.progress.cancel') });
    stop.addEventListener('click', async () => {
      stop.disabled = true;
      const id = mine.importId;
      setPending(mine, false);
      if (id) await call('import_discard', id).catch(() => {}); // the reading stops at its next check
      if (alive()) ctx.go('home');
    });
    body.replaceChildren(holder, h('div', { class: 'import-actions' }, stop));
    let begun;
    try {
      begun = await call('import_start', fileId, kind || null);
    } catch (exc) {
      if (alive()) body.replaceChildren(problem(errorText(exc)), h('div', { class: 'import-actions' }, backHome()));
      return;
    }
    if (!alive()) {
      call('import_discard', begun.import_id).catch(() => {});
      return;
    }
    mine.importId = begun.import_id;
    if (ctx.setParams) ctx.setParams({ importId: begun.import_id });
    follow(holder, begun.task_id);
  }

  function follow(holder, taskId) {
    let watcher = null;
    const progress = createProgress(holder, { onRetry: (next) => watch(next) });
    function watch(id) {
      if (watcher) watcher.stop();
      watcher = watchTask(id, (task) => {
        if (!alive()) return;
        if (task.status === 'failed') {
          showFailure(task.error);
          return;
        }
        if (task.status === 'done' || task.status === 'failed') stopButton(false);
        progress.update(task);
        if (task.status === 'done') {
          const result = task.result || {};
          if (result.import_id) mine.importId = result.import_id;
          load();
        }
      }, (exc) => {
        if (alive()) body.replaceChildren(problem(errorText(exc)), h('div', { class: 'import-actions' }, backHome()));
      });
    }
    watch(taskId);
    mine.cleanup.push(() => watcher && watcher.stop());
  }

  function stopButton(shown) {
    const button = body.querySelector('.import-actions .btn-quiet');
    if (button && !shown) button.hidden = true;
  }

  function showFailure(code) {
    const failure = logic.failureOf(code);
    const extra = [];
    if (code === 'import_pages_export') extra.push(h('p', { class: 'import-steps', text: t('import.pages_steps') }));
    const buttons = [backHome()];
    if (failure.kind && view === null) {
      buttons.unshift(h('button', { type: 'button', class: 'btn btn-primary', text: t('import.as_resume'), on: { click: () => retryAs(failure.kind) } }));
    }
    setPending(mine, false);
    body.replaceChildren(problem(t(failure.key), ...extra), h('div', { class: 'import-actions' }, ...buttons));
  }

  async function retryAs(kind) {
    // The file was read; another kind only parses it again.
    try {
      view = await call('import_update', mine.importId, { kind });
      if (alive()) draw();
    } catch (exc) {
      if (alive()) body.replaceChildren(problem(errorText(exc)), h('div', { class: 'import-actions' }, backHome()));
    }
  }

  async function load() {
    try {
      view = await call('import_get', mine.importId);
    } catch (exc) {
      if (alive()) body.replaceChildren(problem(errorText(exc)), h('div', { class: 'import-actions' }, backHome()));
      return;
    }
    if (!alive()) return;
    if (!view.ready) {
      body.replaceChildren(problem(t('import.not_ready')), h('div', { class: 'import-actions' }, backHome()));
      return;
    }
    draw();
  }

  // ---------- 3. review ----------

  async function change(name, value) {
    const choice = logic.choiceChange(view, name, value);
    if (!choice) return;
    try {
      view = await call('import_update', mine.importId, choice);
    } catch (exc) {
      if (!alive()) return;
      if (exc.code === 'import_too_long_letter' || exc.code === 'import_too_long_resume') {
        notice(t(`error.${exc.code}`));
      } else notice(errorText(exc));
      draw();
      return;
    }
    if (alive()) draw();
  }

  let pendingNotice = '';
  function notice(text) {
    pendingNotice = text;
  }

  function select(label, name, options, value) {
    const el = h('select', { class: 'field import-select', 'aria-label': label },
      ...options.map(([v, key]) => h('option', { value: v, text: t(key), props: { selected: v === value } })));
    el.addEventListener('change', () => change(name, el.value));
    return h('label', { class: 'import-choice' }, h('span', { class: 'import-choice-label', text: label }), el);
  }

  function bar() {
    const choices = [
      select(t('import.kind'), 'kind', [['resume', 'import.kind.resume'], ['letter', 'import.kind.letter']], view.kind),
      select(t('import.language'), 'language', [['en', 'import.language.en'], ['fr', 'import.language.fr']], view.language),
      select(t('import.template'), 'template', listTemplates().map(({ key, nameKey }) => [key, nameKey]), view.template),
    ];
    if (view.photo_url && view.kind === 'resume') {
      const box = h('input', { type: 'checkbox', props: { checked: view.use_photo } });
      box.addEventListener('change', () => change('use_photo', box.checked));
      choices.push(h('label', { class: 'import-choice import-photo' }, box, h('span', { text: t('import.use_photo') })));
    }
    const summary = logic.summaryParts(view).map((p) => t(p.key, p.vars)).join(' · ');
    const guessed = view.guessed_kind && view.guessed_kind !== view.kind
      ? h('p', { class: 'import-hint', text: t(view.guessed_kind === 'letter' ? 'import.guessed_letter' : 'import.guessed_resume') })
      : null;
    return h('div', { class: 'import-bar' },
      h('div', { class: 'import-choices' }, ...choices),
      h('p', { class: `import-summary${view.to_sort ? ' has-to-sort' : ''}`, role: 'status', text: summary }),
      guessed);
  }

  function aiMode() {
    const state = ctx.state && ctx.state.ai;
    return (state && state.mode) || 'none';
  }

  function aiBlock() {
    const mode = aiMode();
    const tidy = h('button', { type: 'button', class: 'btn', props: { disabled: mode === 'none' }, on: { click: () => askAi(false) } },
      icon('spark'), h('span', { text: t('import.ai.tidy') }));
    const items = [tidy];
    if (mode === 'none') items.push(h('span', { class: 'import-hint', text: t('import.ai.none') }));
    const block = h('div', { class: 'import-ai' }, h('div', { class: 'import-ai-row' }, ...items));
    if (view.ai) {
      const parts = logic.aiChangeParts(view.ai).map((p) => t(p.key, p.vars));
      const undo = h('button', { type: 'button', class: 'btn btn-quiet', text: t('import.ai.undo'), on: { click: undoAi } });
      block.appendChild(h('div', { class: 'notice import-ai-notice', role: 'status' },
        h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('spark')),
        h('div', {}, h('p', { text: t('import.ai.applied') }), h('ul', { class: 'import-ai-list' }, ...parts.map((p) => h('li', { text: p })))),
        undo));
    }
    return block;
  }

  // The PDF and Pages warning, with its three choices (until one is taken).
  function warning() {
    if (!view.layout_warning || warningDone || view.ai) return null;
    const mode = aiMode();
    const word = h('button', { type: 'button', class: 'btn', text: t('import.pdf.word'), on: { click: chooseWord } });
    const simple = h('button', { type: 'button', class: 'btn', text: t('import.pdf.simple'), on: { click: useSimple } });
    const recreate = h('button', { type: 'button', class: 'btn btn-primary', props: { disabled: mode === 'none' }, on: { click: () => askAi(true) } },
      icon('spark'), h('span', { text: t('import.pdf.recreate') }));
    const hint = mode === 'connected' ? t('import.pdf.model_connected', { model: logic.modelName('opus') })
      : mode === 'copy_paste' ? t('import.pdf.attach_original') : t('import.ai.none');
    return h('div', { class: 'card import-warning', role: 'region', 'aria-label': t('import.pdf.label') },
      h('p', { class: 'import-warning-text', text: t('import.pdf.warning') }),
      h('div', { class: 'import-actions' }, word, simple, recreate),
      h('p', { class: 'import-hint', text: t('import.pdf.own_templates') }),
      h('p', { class: 'import-hint', text: hint }));
  }

  async function chooseWord() {
    try {
      const row = await call('source_choose', view.zone_kind || view.kind);
      if (!alive()) return;
      const old = mine.importId;
      setPending(mine, false);
      call('import_discard', old).catch(() => {});
      view = null;
      warningDone = false;
      start(row.id, null);
    } catch (exc) {
      if (alive() && exc.code !== 'cancelled') {
        notice(errorText(exc));
        draw();
      }
    }
  }

  async function useSimple() {
    warningDone = true;
    if (view.template !== 'classic') await change('template', 'classic');
    else draw();
  }

  function askAi(layout) {
    openAiPanel({
      task: layout ? 'import_layout' : 'import_structure',
      prepare: () => call('import_ai_prepare', mine.importId, layout),
      sizeHint: true,
      onResult: async (value, proposalId) => {
        try {
          const next = await call('import_ai_apply', mine.importId, proposalId);
          if (!alive()) return;
          view = next;
          warningDone = true;
        } catch (exc) {
          if (!alive()) return;
          notice(exc.code === 'bad_answer' ? t('import.ai.unusable') : errorText(exc));
        }
        draw();
      },
    });
  }

  async function undoAi() {
    try {
      view = await call('import_ai_undo', mine.importId);
    } catch (exc) {
      notice(errorText(exc));
    }
    if (alive()) draw();
  }

  // Left: the file's lines, page by page.
  function linesPane() {
    const pages = logic.linesByPage(view.lines).map(({ page, lines }) => h('section', { class: 'import-page' },
      h('h3', { class: 'import-page-title', text: t('import.page', { n: page }) }),
      h('ol', { class: 'import-lines' }, ...lines.map((line) => h('li', { class: 'import-line-row' },
        h('button', {
          type: 'button',
          class: `import-line${line.to_sort ? ' is-to-sort' : ''}`,
          dataset: { n: String(line.n) },
          title: t(logic.partKey(line)),
          on: { click: () => highlight({ line }) },
        },
        h('span', { class: 'import-line-n', text: String(line.n) }),
        h('span', { class: 'import-line-text', text: line.text }),
        logic.sourceKey(line) ? h('span', { class: 'import-line-badge is-source', text: t(logic.sourceKey(line)) }) : null,
        line.to_sort ? h('span', { class: 'import-line-badge', text: t('import.part.to_sort') }) : null),
        h('button', {
          type: 'button',
          class: 'btn btn-quiet import-move',
          text: t('import.move.button'),
          'aria-label': t('import.move.button_line', { n: line.n }),
          on: { click: () => moveLine(line) },
        }))))));
    return h('div', { class: 'import-lines-pane', role: 'region', 'aria-label': t('import.lines_label') }, ...pages);
  }

  let sheet = null;
  let previewBox = null;

  function previewPane() {
    sheet = render.renderDocument(view.content, view.template, { editable: false, showHidden: true, photoUrl: view.use_photo ? view.photo_url : null });
    previewBox = h('div', { class: 'import-preview' }, sheet);
    sheet.addEventListener('click', (event) => {
      const fieldEl = event.target.closest && event.target.closest('[data-path]');
      if (fieldEl) highlight({ path: fieldEl.dataset.path });
    });
    return h('div', { class: 'import-preview-pane', role: 'region', 'aria-label': t('import.preview_label') }, previewBox);
  }

  function fit() {
    if (!sheet || !sheet.isConnected) return;
    render.fitToWidth(sheet, Math.max(240, previewBox.clientWidth - 24));
    render.layoutPages(sheet);
  }

  function highlight(target) {
    selected = target;
    for (const el of root.querySelectorAll('.is-linked')) el.classList.remove('is-linked');
    if (!sheet) return;
    const fields = Array.from(sheet.querySelectorAll('[data-path]'));
    let lines = [];
    let shown = [];
    if (target.line) {
      lines = [target.line.n];
      const paths = logic.fieldsForLine(target.line, fields.map((el) => el.dataset.path));
      shown = fields.filter((el) => paths.includes(el.dataset.path));
    } else if (target.path) {
      lines = logic.linesForField(view.lines, target.path);
      shown = fields.filter((el) => el.dataset.path === target.path);
    }
    for (const el of shown) el.classList.add('is-linked');
    const buttons = lines.map((n) => root.querySelector(`.import-line[data-n="${n}"]`)).filter(Boolean);
    for (const el of buttons) el.classList.add('is-linked');
    const scrollTo = target.line ? shown[0] : buttons[0];
    if (scrollTo && scrollTo.scrollIntoView) scrollTo.scrollIntoView({ block: 'nearest' });
  }

  // ---------- Move to… ----------

  async function moveLine(line) {
    const targets = logic.moveTargets(view, t);
    const groups = new Map();
    targets.forEach((item, i) => {
      if (!groups.has(item.group)) groups.set(item.group, h('optgroup', { label: item.group }));
      groups.get(item.group).appendChild(h('option', { value: String(i), text: item.label }));
    });
    const picker = h('select', { class: 'field import-move-select', 'aria-label': t('import.move.where') }, ...groups.values());
    const value = await openDialog({
      title: t('import.move.title'),
      lead: t('import.move.lead', { n: line.n, text: line.text.slice(0, 120) }),
      body: [h('label', { class: 'import-choice' }, h('span', { class: 'import-choice-label', text: t('import.move.where') }), picker)],
      actions: [
        { label: t('import.move.cancel'), value: 'cancel', kind: 'quiet' },
        { label: t('import.move.ok'), value: 'move', kind: 'primary' },
      ],
      focus: picker,
    });
    if (value !== 'move' || !alive()) return;
    const chosen = targets[Number(picker.value)];
    if (!chosen) return;
    try {
      view = await call('import_move', mine.importId, line.n, chosen.target);
      moved = { n: line.n };
      selected = { line };
    } catch (exc) {
      if (!alive()) return;
      notice(exc.code === 'import_too_long_letter' || exc.code === 'import_too_long_resume' ? t(`error.${exc.code}`) : errorText(exc));
    }
    if (alive()) draw();
  }

  async function undoMove() {
    try {
      view = await call('import_move_undo', mine.importId);
    } catch (exc) {
      notice(errorText(exc));
    }
    moved = null;
    if (alive()) draw();
  }

  function moveNotice() {
    if (!view.can_undo_move) return null;
    return h('div', { class: 'notice import-move-notice', role: 'status' },
      h('p', { text: moved ? t('import.move.done', { n: moved.n }) : '' }),
      h('button', { type: 'button', class: 'btn btn-quiet', text: t('import.move.undo'), on: { click: undoMove } }));
  }

  // Saving while the words differ: a second question that lists what differs.
  async function saveAnyway(data) {
    const parts = logic.differenceParts(data);
    const value = await openDialog({
      title: t('import.save_anyway.title'),
      lead: t('import.save_anyway.lead'),
      body: [h('ul', { class: 'import-differences' }, ...parts.map((p) => h('li', { text: t(p.key, { words: p.words }) })))],
      actions: [
        { label: t('import.save_anyway.back'), value: 'back', kind: 'quiet' },
        { label: t('import.save_anyway.save'), value: 'save', kind: 'danger' },
      ],
      dismiss: 'back',
    });
    return value === 'save';
  }

  // ---------- what the reading found ----------

  function readingBlock() {
    const items = [];
    const source = view.source_check || {};
    if (source.ok === false) {
      items.push(problem(t('import.source_check_failed', { count: source.missing_count || (source.missing || []).length }),
        h('p', { class: 'notice-detail', text: (source.missing || []).join(' ') }),
        (source.extra || []).length ? h('p', { class: 'notice-detail', text: t('import.source_check_extra', { words: source.extra.join(' ') }) }) : null));
    } else if (source.ok === true) {
      items.push(h('p', { class: 'import-hint import-source-ok', text: t('import.source_check_ok') }));
    }
    if (view.file_type === 'pdf' || view.file_type === 'pages') items.push(h('p', { class: 'import-hint import-honest', text: t('import.pdf.honest') }));
    if (view.file_type === 'pages') items.push(h('p', { class: 'import-hint', text: t('import.pages_note') }));
    for (const part of logic.readingNotices(view)) items.push(h('p', { class: 'import-hint import-reading-note', text: t(part.key, part.vars) }));
    const literal = logic.literalProblems(view.lines, shownText);
    if (literal.length) {
      items.push(h('p', { class: 'import-hint import-literal', role: 'status', text: t('import.literal_report', { count: literal.length, lines: literal.join(', ') }) }));
    }
    return items.length ? h('div', { class: 'import-reading', role: 'region', 'aria-label': t('import.lines_label') }, ...items) : null;
  }

  function footer() {
    const title = h('input', { class: 'field import-title', type: 'text', maxlength: '120', value: view.title, 'aria-label': t('import.doc_title') });
    const save = h('button', { type: 'button', class: 'btn btn-primary', text: t(view.kind === 'letter' ? 'import.save_letter' : 'import.save_resume') });
    const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('import.cancel') });
    const note = h('p', { class: 'field-error', role: 'alert' });
    save.addEventListener('click', async () => {
      save.disabled = true;
      note.textContent = '';
      const name = logic.titleFor(title.value, view);
      try {
        let created;
        try {
          created = await call('import_confirm', mine.importId, name, false);
        } catch (exc) {
          if (exc.code !== 'check_failed' || !alive()) throw exc;
          if (!(await saveAnyway(exc.data))) {
            save.disabled = false;
            return;
          }
          created = await call('import_confirm', mine.importId, name, true);
        }
        setPending(mine, false);
        if (alive()) ctx.go(logic.editorFor(created.kind), { documentId: created.id });
      } catch (exc) {
        save.disabled = false;
        note.textContent = errorText(exc);
      }
    });
    cancel.addEventListener('click', async () => {
      setPending(mine, false);
      try {
        await call('import_discard', mine.importId);
      } catch (ignored) {
        // already forgotten
      }
      ctx.go('home');
    });
    return h('footer', { class: 'import-footer' },
      h('label', { class: 'import-choice import-title-box' }, h('span', { class: 'import-choice-label', text: t('import.doc_title') }), title),
      h('div', { class: 'import-actions' }, cancel, save), note);
  }

  function draw() {
    setPending(mine, true);
    subtitle.textContent = view.file_name;
    const messages = [];
    if (pendingNotice) messages.push(problem(pendingNotice));
    pendingNotice = '';
    if (view.check && !view.check.ok) {
      messages.push(problem(t('import.check_failed'), h('p', { class: 'notice-detail', text: [...view.check.missing, ...view.check.extra].join(' ') })));
    }
    const dropped = (view.dropped_words || []).length
      ? h('p', { class: 'import-hint', text: t('import.dropped_words', { words: view.dropped_words.join(' ') }) }) : null;
    body.replaceChildren(...[
      ...messages,
      warning(),
      readingBlock(),
      bar(),
      aiBlock(),
      dropped,
      moveNotice(),
      h('div', { class: 'import-panes' }, linesPane(), previewPane()),
      footer()
    ].filter(Boolean));
    requestAnimationFrame(() => {
      fit();
      if (selected) highlight(selected.line ? { line: view.lines.find((l) => l.n === selected.line.n) || selected.line } : selected);
    });
  }

  const onResize = () => fit();
  window.addEventListener('resize', onResize);
  mine.cleanup.push(() => window.removeEventListener('resize', onResize));

  if (params.importId) {
    subtitle.textContent = '';
    load();
  } else if (params.fileId) {
    start(params.fileId, params.kind || null);
  } else {
    pickStep(params.kind === 'letter' ? 'letter' : 'resume');
  }
  return root;
}
