// Home: in order of need, the connect banner (no AI yet), the two import zones,
// the AI connection test, and tasks that were interrupted when the app last closed.

import { call } from './bridge.js';
import { h, icon } from './dom.js';
import { errorText, language, t } from './i18n.js';
import { openAiPanel } from './ai_panel.js';
import { createProgress, watchTask } from './progress.js';

const CONNECT_POLL_MS = 3000;
const CONNECT_POLL_FOR_MS = 120000;

// "Connect your Claude" re-checks every 3 s while the user signs in in Terminal, for 2 minutes.
// It only runs while Home is shown: leaving Home pauses it, showing Home again resumes it
// within the same 2 minutes. At most one check is scheduled or running at a time.
const connect = { phase: 'idle', timer: null, until: 0, checking: false }; // phase: idle | install | waiting | timeout
let connectNote = null; // the banner's note element in the current render

// Called by main.js whenever another view is shown.
export function leaveHome() {
  stopPolling();
}

// ctx: { state, setAi(ai), refresh() }
export function renderHome(ctx) {
  const { state } = ctx;
  if (state.ai.mode !== 'none') {
    stopPolling();
    if (connect.phase === 'waiting') connect.phase = 'idle';
  } else {
    resumePolling(ctx);
  }
  return h(
    'section',
    { class: 'view view-home' },
    h(
      'header',
      { class: 'view-head' },
      h('h1', { class: 'view-title', tabindex: '-1', text: t('nav.home') }),
      h('p', { class: 'view-subtitle', text: t('home.subtitle') })
    ),
    h(
      'div',
      { class: 'home-body', id: 'home-body' },
      state.ai.mode === 'none' ? banner(ctx) : null,
      documents(),
      aiCard(ctx),
      state.interrupted && state.interrupted.length ? interrupted(ctx) : null
    )
  );
}

function block(titleText, ...content) {
  return h('section', { class: 'home-section' }, h('h2', { class: 'section-title', text: titleText }), ...content);
}

// ---------- (a) connect banner ----------

function noteText() {
  if (connect.phase === 'install') return t('home.install_opened');
  if (connect.phase === 'waiting') return t('home.connect_waiting');
  if (connect.phase === 'timeout') return t('home.connect_timeout');
  return '';
}

function stopPolling() {
  clearTimeout(connect.timer);
  connect.timer = null;
}

function setPhase(phase) {
  connect.phase = phase;
  if (connectNote && connectNote.isConnected) {
    connectNote.textContent = noteText();
    connectNote.hidden = !connectNote.textContent;
  }
}

// True while the banner of the current Home render is in the page.
function onHome() {
  return Boolean(connectNote && connectNote.isConnected);
}

function pollStatus(ctx) {
  stopPolling();
  if (connect.checking) return; // the running check schedules the next one
  connect.timer = setTimeout(async () => {
    connect.timer = null;
    if (connect.phase !== 'waiting' || !onHome()) return; // paused: renderHome resumes it
    connect.checking = true;
    let ai = null;
    try {
      ai = await call('ai_status', true);
    } catch (ignored) {
      // try again on the next round
    }
    connect.checking = false;
    if (connect.phase !== 'waiting') return; // the user chose something else meanwhile
    if (ai && ai.mode !== 'none') {
      setPhase('idle');
      ctx.setAi(ai);
      if (onHome()) ctx.refresh(); // never re-render another view
      return;
    }
    if (Date.now() >= connect.until) setPhase('timeout');
    else if (onHome()) pollStatus(ctx);
  }, CONNECT_POLL_MS);
}

// Home is shown again: carry on within the original 2 minutes, or say it timed out.
function resumePolling(ctx) {
  if (connect.phase !== 'waiting' || connect.timer || connect.checking) return;
  if (Date.now() >= connect.until) connect.phase = 'timeout';
  else pollStatus(ctx);
}

function banner(ctx) {
  const ai = ctx.state.ai;
  const error = h('p', { class: 'field-error', role: 'alert' });
  const note = h('p', { class: 'banner-note', role: 'status' });
  connectNote = note;
  note.textContent = noteText();
  note.hidden = !note.textContent;

  const copyPaste = h('button', { type: 'button', class: ai.can_connect ? 'btn' : 'btn btn-primary', text: t('home.use_copy_paste') });
  copyPaste.addEventListener('click', async () => {
    copyPaste.disabled = true;
    error.textContent = '';
    try {
      const fresh = await call('ai_set_mode', 'copy_paste');
      stopPolling();
      setPhase('idle');
      ctx.setAi(fresh);
      ctx.refresh();
    } catch (exc) {
      error.textContent = errorText(exc);
      copyPaste.disabled = false;
    }
  });

  let connectButton = null;
  if (ai.can_connect) {
    connectButton = h('button', { type: 'button', class: 'btn btn-primary', text: t('home.connect_claude') });
    connectButton.addEventListener('click', async () => {
      connectButton.disabled = true;
      connectButton.textContent = t('settings.ai_checking');
      error.textContent = '';
      const done = () => {
        connectButton.disabled = false;
        connectButton.textContent = t('home.connect_claude');
      };
      try {
        // The state may be stale (Claude Code installed since launch): ask again first.
        const fresh = await call('ai_status', true);
        ctx.setAi(fresh);
        if (fresh.mode !== 'none' || !fresh.can_connect) {
          ctx.refresh();
          return;
        }
        if (!fresh.claude || !fresh.claude.installed) {
          await call('open_external', 'claude_code_install');
          setPhase('install');
          done();
          return;
        }
        await call('ai_connect_claude');
        connect.until = Date.now() + CONNECT_POLL_FOR_MS;
        setPhase('waiting');
        pollStatus(ctx);
        done();
      } catch (exc) {
        error.textContent = errorText(exc);
        done();
      }
    });
  }

  return h(
    'div',
    { class: 'card banner' },
    h('span', { class: 'banner-icon', 'aria-hidden': 'true' }, icon('spark')),
    h(
      'div',
      { class: 'banner-main' },
      h('p', { class: 'banner-title', text: t('home.banner') }),
      h('p', { class: 'banner-hint', text: ai.can_connect ? t('home.banner_hint') : t('settings.ai_detail_unsupported') }),
      h('div', { class: 'banner-actions' }, connectButton, copyPaste),
      note,
      error
    )
  );
}

// ---------- (b) import zones ----------

function documents() {
  const holder = h('div', { class: 'zones' });
  const zones = [
    { kind: 'resume', icon: 'resume', label: t('home.zone_resume'), title: t('home.import_resume') },
    { kind: 'letter', icon: 'letter', label: t('home.zone_letter'), title: t('home.import_letter') },
  ];

  function showZones(focusKind) {
    holder.classList.remove('is-focused');
    holder.replaceChildren(...zones.map(zone));
    if (focusKind) {
      const target = holder.querySelector(`[data-kind="${focusKind}"]`);
      if (target) target.focus();
    }
  }

  function zone(info) {
    let depth = 0; // dragenter/dragleave also fire for children
    const button = h(
      'button',
      { type: 'button', class: 'dropzone', dataset: { kind: info.kind } },
      h('span', { class: 'dropzone-icon', 'aria-hidden': 'true' }, icon(info.icon), h('span', { class: 'dropzone-badge' }, icon('upload'))),
      h('span', { class: 'dropzone-title', text: info.label }),
      h('span', { class: 'dropzone-hint', text: t('home.zone_hint') }),
      h('span', { class: 'dropzone-formats', text: t('home.zone_formats') })
    );
    button.addEventListener('click', () => showPanel(info));
    button.addEventListener('dragenter', (event) => {
      event.preventDefault();
      depth += 1;
      button.classList.add('is-over');
    });
    button.addEventListener('dragover', (event) => {
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
    });
    button.addEventListener('dragleave', () => {
      depth = Math.max(0, depth - 1);
      if (!depth) button.classList.remove('is-over');
    });
    button.addEventListener('drop', (event) => {
      event.preventDefault(); // files are not read in this version
      depth = 0;
      button.classList.remove('is-over');
      showPanel(info);
    });
    return button;
  }

  function showPanel(info) {
    const back = h('button', { type: 'button', class: 'btn btn-quiet back-btn' }, icon('back'), h('span', { text: t('home.back') }));
    back.addEventListener('click', () => showZones(info.kind));
    const heading = h('h3', { class: 'import-title', tabindex: '-1', text: info.title });
    const panel = h(
      'div',
      { class: 'card import-panel' },
      back,
      h(
        'div',
        { class: 'import-main' },
        h('span', { class: 'dropzone-icon', 'aria-hidden': 'true' }, icon(info.icon)),
        heading,
        h('p', { class: 'import-text', text: t('home.import_later') })
      )
    );
    panel.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        showZones(info.kind);
      }
    });
    holder.classList.add('is-focused');
    holder.replaceChildren(panel);
    heading.focus();
  }

  showZones(null);
  return block(t('home.documents'), holder);
}

// ---------- (c) AI connection test ----------

function aiStatusLabel(ai) {
  if (ai.mode === 'connected') return t('settings.ai_connected');
  if (ai.mode === 'copy_paste') return t('settings.ai_copy_paste');
  return t('settings.ai_none');
}

function aiCard(ctx) {
  const ai = ctx.state.ai;
  const usable = ai.mode !== 'none';
  const result = h('div', { class: 'ping-result', hidden: true });
  const test = h('button', { type: 'button', class: 'btn', text: t('home.test_ai'), props: { disabled: !usable } });
  test.addEventListener('click', () => {
    openAiPanel({
      task: 'ping',
      payload: { language: language() },
      onResult(value) {
        const answer = value || {};
        result.replaceChildren(
          h(
            'p',
            { class: 'ping-from' },
            icon('check'),
            h('span', { text: answer.assistant ? t('home.test_result', { assistant: String(answer.assistant) }) : t('home.test_result_unnamed') })
          ),
          h('blockquote', { class: 'ping-greeting selectable', text: String(answer.greeting || '') })
        );
        result.hidden = false;
      },
    });
  });

  return block(
    t('settings.ai'),
    h(
      'div',
      { class: 'card ai-card' },
      h(
        'div',
        { class: 'setting-row' },
        h(
          'div',
          { class: 'setting-main' },
          h(
            'div',
            { class: 'status' },
            h('span', { class: 'status-dot', dataset: { mode: ai.mode }, 'aria-hidden': 'true' }),
            h('span', { text: aiStatusLabel(ai) })
          ),
          h('p', { class: 'setting-hint', text: usable ? t('home.test_hint') : t('error.no_ai') })
        ),
        test
      ),
      result
    )
  );
}

// ---------- (d) interrupted tasks ----------

function kindLabel(kind) {
  return kind === 'ai' ? t('task.kind_ai') : t('task.kind_other');
}

function interrupted(ctx) {
  const list = h('ul', { class: 'card task-list' });

  function forget(taskId) {
    ctx.state.interrupted = ctx.state.interrupted.filter((task) => task.id !== taskId);
  }

  function removeRow(row, taskId) {
    forget(taskId);
    row.remove();
    if (!list.children.length) list.closest('.home-section').remove();
  }

  function row(task) {
    const error = h('p', { class: 'field-error', role: 'alert' });
    const retry = h('button', { type: 'button', class: 'btn' }, icon('retry'), h('span', { text: t('task.retry') }));
    const discard = h('button', { type: 'button', class: 'btn btn-quiet', text: t('task.discard') });
    const progressHolder = h('div', { class: 'task-progress', hidden: true });
    const item = h(
      'li',
      { class: 'task-row' },
      h(
        'div',
        { class: 'task-head' },
        h(
          'div',
          { class: 'setting-main' },
          h('div', { class: 'setting-label', text: kindLabel(task.kind) }),
          task.stage ? h('p', { class: 'setting-hint', text: t('task.last_step', { step: t(task.stage) }) }) : null
        ),
        h('div', { class: 'task-actions' }, discard, retry)
      ),
      progressHolder,
      error
    );

    discard.addEventListener('click', async () => {
      discard.disabled = true;
      error.textContent = '';
      try {
        await call('task_discard', task.id);
        removeRow(item, task.id);
      } catch (exc) {
        error.textContent = errorText(exc);
        discard.disabled = false;
      }
    });

    retry.addEventListener('click', async () => {
      retry.disabled = true;
      discard.disabled = true;
      error.textContent = '';
      let started;
      try {
        started = await call('task_retry', task.id);
      } catch (exc) {
        error.textContent = errorText(exc);
        retry.disabled = false;
        discard.disabled = false;
        return;
      }
      forget(task.id); // the old task is gone; the new one is shown here until it ends
      item.querySelector('.task-actions').hidden = true;
      progressHolder.hidden = false;
      let watcher = null;
      const progress = createProgress(progressHolder, { onRetry: follow });
      progress.update({ id: started.task_id, state: 'indeterminate', stage: null, fill: 0 });
      function follow(taskId) {
        if (watcher) watcher.stop();
        watcher = watchTask(
          taskId,
          (view) => {
            if (!item.isConnected) {
              watcher.stop();
              return;
            }
            progress.update(view);
            if (view.state === 'complete') setTimeout(() => removeRow(item, taskId), 1200);
          },
          (exc) => progress.update({ id: taskId, state: 'failed', error: exc && exc.code, fill: 0 })
        );
      }
      follow(started.task_id);
    });
    return item;
  }

  list.append(...ctx.state.interrupted.map(row));
  return block(t('home.interrupted'), h('p', { class: 'section-hint', text: t('home.interrupted_hint') }), list);
}
