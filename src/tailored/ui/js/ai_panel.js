// The panel every AI request goes through.
//
// 1. ai_prepare builds the request. The first time in this session for a kind of request (and mode),
//    a sheet lists what will be sent and where, with Continue / Cancel.
// 2. Connected mode: ai_run, then the loading bar until the answer is in.
//    Copy-paste mode: three numbered steps (copy, send in the browser, paste back) and Check answer.
// AI answers are data: shown with textContent only, never as markup.

import { call } from './bridge.js';
import { h, icon, keepTabInside } from './dom.js';
import { errorText, formatNumber, t } from './i18n.js';
import { createProgress, watchTask } from './progress.js';

const confirmedThisSession = new Set();
const COPIED_MS = 2000;
const CLOSE_AFTER_MS = 800;
const MAX_ERRORS_SHOWN = 6;

function taskTitle(task) {
  if (task === 'ping') return t('ai.task.ping');
  if (task === 'label_notes') return t('ai.task.label_notes');
  if (task === 'tailor_resume') return t('ai.task.tailor_resume');
  if (task === 'import_structure' || task === 'import_layout') return t(`ai.task.${task}`); // Import a file
  if (task === 'tailor_letter') return t('ai.task.tailor_letter'); // Write a cover letter for a job ad
  if (task === 'tailor_both') return t('ai.task.tailor_both');
  if (task === 'score_offers') return t('ai.task.score_offers'); // Job Spotter
  if (task === 'suggest_labels') return t('ai.task.suggest_labels'); // keyword labels
  return t('ai.task.other');
}

function charCount(n) {
  return n === 1 ? t('ai.sent.char_one') : t('ai.sent.chars', { count: formatNumber(n) });
}

// Copies text to the clipboard. Python writes to the system clipboard first (copy_text).
// If that fails (or in the browser mock), the async clipboard API is tried, then, for older
// WebKit that refuses it, a hidden textarea and execCommand('copy'). Resolves true when it worked.
export async function copyText(text) {
  try {
    await call('copy_text', text);
    return true;
  } catch (ignored) {
    // fall through to the web view's own ways
  }
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (ignored) {
    // fall through to the older way
  }
  const focused = document.activeElement;
  const area = h('textarea', { class: 'clipboard-proxy', readonly: true, 'aria-hidden': 'true', tabindex: '-1', props: { value: text } });
  document.body.append(area);
  area.select();
  area.setSelectionRange(0, text.length);
  let done = false;
  try {
    done = document.execCommand('copy');
  } catch (ignored) {
    done = false;
  }
  area.remove();
  if (focused && focused.focus) focused.focus({ preventScroll: true });
  return done;
}

// A button that copies getText() and says "Copied" for a moment. onFail runs when copying failed,
// onDone when it worked.
function copyButton({ label, getText, onFail, onDone }) {
  const text = h('span', { text: label });
  const glyph = h('span', { class: 'btn-glyph', 'aria-hidden': 'true' }, icon('copy'));
  const button = h('button', { type: 'button', class: 'btn' }, glyph, text);
  const live = h('span', { class: 'visually-hidden', role: 'status' });
  let timer = null;
  button.addEventListener('click', async () => {
    const ok = await copyText(getText());
    if (!ok) {
      if (onFail) onFail();
      return;
    }
    if (onDone) onDone();
    clearTimeout(timer);
    button.classList.add('is-done');
    glyph.replaceChildren(icon('check'));
    text.textContent = t('ai.paste.copied');
    live.textContent = t('ai.paste.copied');
    timer = setTimeout(() => {
      button.classList.remove('is-done');
      glyph.replaceChildren(icon('copy'));
      text.textContent = label;
      live.textContent = '';
    }, COPIED_MS);
  });
  return { button, live };
}

// options: { task, payload, onResult(value, proposalId) }. Returns { close() }.
// Tailor a résumé: `prepare` (a function returning the promise of an already prepared request,
// the shape ai_prepare returns) replaces ai_prepare; `sizeHint` shows the request's size before
// it is copied.
export function openAiPanel({ task, payload, onResult, prepare, sizeHint }) {
  const appRoot = document.getElementById('app');
  const returnFocus = document.activeElement;
  let prepared = null; // { proposal_id, prompt, sent, mode }
  let watcher = null;
  let closeTimer = null;
  let closed = false;
  let busy = false;
  let pasteBox = null;

  const title = h('h2', { class: 'dialog-title', id: 'ai-panel-title', tabindex: '-1', text: taskTitle(task) });
  const closeButton = h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('ai.close'), title: t('ai.close') }, icon('close'));
  const body = h('div', { class: 'dialog-body' });
  const card = h(
    'div',
    { class: 'dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'ai-panel-title' },
    h('header', { class: 'dialog-head' }, title, closeButton),
    body
  );
  const backdrop = h('div', { class: 'dialog-backdrop' }, card);

  function close() {
    if (closed) return;
    closed = true;
    if (watcher) watcher.stop();
    clearTimeout(closeTimer);
    backdrop.remove();
    if (appRoot) {
      appRoot.inert = false;
      appRoot.removeAttribute('aria-hidden');
    }
    if (returnFocus && returnFocus.isConnected && returnFocus.focus) returnFocus.focus({ preventScroll: true });
  }

  function show(...children) {
    body.replaceChildren(...children);
  }

  function actions(...buttons) {
    return h('footer', { class: 'dialog-actions' }, ...buttons);
  }

  function finish(value) {
    const holder = h('div', { class: 'dialog-done' });
    show(holder);
    createProgress(holder).update({ state: 'complete', fill: 1 });
    if (onResult) onResult(value, prepared.proposal_id);
    closeTimer = setTimeout(close, CLOSE_AFTER_MS);
  }

  function showProblem(message) {
    const ok = h('button', { type: 'button', class: 'btn', text: t('ai.close'), on: { click: close } });
    show(
      h(
        'div',
        { class: 'notice is-error', role: 'alert' },
        h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
        h('p', { text: message })
      ),
      actions(ok)
    );
    ok.focus();
  }

  // ---------- what is sent ----------

  function showSheet() {
    const items = (prepared.sent || []).map((item) =>
      h(
        'li',
        { class: 'sent-item' },
        h('span', { class: 'sent-label', text: t(item.label_key, item.vars) }),
        item.chars === null ? null : h('span', { class: 'sent-size', text: charCount(Number(item.chars) || 0) }),
        // An item may carry the exact text it stands for (the import's lines, as sent).
        item.text ? h('details', { class: 'sent-exact' }, h('summary', { text: t('ai.sent.show_exact') }), h('pre', { class: 'sent-exact-text', text: String(item.text) })) : null
      )
    );
    items.push(h('li', { class: 'sent-item is-quiet' }, h('span', { class: 'sent-label', text: t('ai.sent.instructions') })));
    const destination = prepared.mode === 'connected' ? t('ai.sent.to_claude_code') : t('ai.sent.to_copy_paste');
    const cancel = h('button', { type: 'button', class: 'btn btn-quiet', text: t('ai.cancel'), on: { click: close } });
    const proceed = h('button', { type: 'button', class: 'btn btn-primary', text: t('ai.continue') });
    proceed.addEventListener('click', () => {
      confirmedThisSession.add(`${task}|${prepared.mode}`);
      showRequest();
    });
    show(
      h('h3', { class: 'dialog-subtitle', text: t('ai.sent.title') }),
      h('p', { class: 'dialog-lead', text: t('ai.sent.intro') }),
      h('ul', { class: 'sent-list' }, items),
      h('p', { class: 'sent-total', text: t('ai.sent.total', { size: charCount(String(prepared.prompt || '').length) }) }),
      h(
        'div',
        { class: 'sent-destination' },
        h('span', { class: 'sent-to', text: t('ai.sent.to') }),
        h('p', { class: 'sent-where', text: destination })
      ),
      actions(cancel, proceed)
    );
    proceed.focus();
  }

  function showRequest() {
    if (prepared.mode === 'connected') runConnected();
    else showCopyPaste();
  }

  // ---------- connected ----------

  async function runConnected() {
    const holder = h('div', { class: 'dialog-progress' });
    const hide = h('button', { type: 'button', class: 'btn btn-quiet', text: t('ai.close'), on: { click: close } });
    show(holder, actions(hide));
    const progress = createProgress(holder, { onRetry: follow });
    progress.update({ state: 'indeterminate', stage: 'ai.stage.sending', fill: 0 });
    hide.focus();

    function follow(taskId) {
      if (watcher) watcher.stop();
      watcher = watchTask(
        taskId,
        (view) => {
          if (closed) return;
          if (view.state === 'complete') {
            finish(view.result);
            return;
          }
          progress.update(view);
        },
        (exc) => progress.update({ id: taskId, state: 'failed', error: exc && exc.code, fill: 0 })
      );
    }

    try {
      const started = await call('ai_run', prepared.proposal_id);
      if (!closed) follow(started.task_id);
    } catch (exc) {
      if (!closed) showProblem(errorText(exc));
    }
  }

  // ---------- copy-paste ----------

  function step(number, heading, hint, ...content) {
    return h(
      'li',
      { class: 'step' },
      h('span', { class: 'step-number', 'aria-hidden': 'true', text: String(number) }),
      h(
        'div',
        { class: 'step-body' },
        h('h3', { class: 'step-title' }, h('span', { class: 'visually-hidden', text: `${number}. ` }), heading),
        hint ? h('p', { class: 'step-hint', text: hint }) : null,
        ...content
      )
    );
  }

  function showCopyPaste() {
    // The step to do now is marked (in copper): copy, then open, then paste.
    let steps = [];
    const markStep = (n) =>
      steps.forEach((li, i) => {
        li.classList.toggle('is-current', i === n - 1);
        if (i === n - 1) li.setAttribute('aria-current', 'step');
        else li.removeAttribute('aria-current');
      });

    // Step 1: copy the request. If copying fails, the request appears selected for Command + C.
    const requestText = h('textarea', {
      class: 'field request-text',
      readonly: true,
      hidden: true,
      'aria-label': t('ai.paste.step1'),
      props: { value: prepared.prompt },
    });
    const copyError = h('p', { class: 'field-error', role: 'alert' });
    const copyRequest = copyButton({
      label: t('ai.paste.copy'),
      getText: () => prepared.prompt,
      onDone: () => markStep(2),
      onFail() {
        requestText.hidden = false;
        copyError.textContent = t('ai.paste.copy_failed');
        requestText.focus();
        requestText.select();
      },
    });

    // Step 2: open the AI in the browser.
    const openError = h('p', { class: 'field-error', role: 'alert' });
    const openButton = (target, labelKey) =>
      h(
        'button',
        {
          type: 'button',
          class: 'btn',
          on: {
            click: async () => {
              markStep(3);
              openError.textContent = '';
              try {
                await call('open_external', target);
              } catch (exc) {
                openError.textContent = errorText(exc);
              }
            },
          },
        },
        h('span', { text: t(labelKey) }),
        icon('external')
      );

    // Step 3: paste the answer back.
    pasteBox = h('textarea', {
      class: 'field paste-box',
      id: 'ai-paste-box',
      placeholder: t('ai.paste.placeholder'),
      spellcheck: 'false',
      autocomplete: 'off',
      'aria-describedby': 'ai-paste-problem',
    });
    const problem = h('div', { class: 'paste-problem', id: 'ai-paste-problem', role: 'alert', hidden: true });
    const check = h('button', { type: 'submit', class: 'btn btn-primary', text: t('ai.paste.check'), props: { disabled: true } });
    pasteBox.addEventListener('input', () => {
      if (pasteBox.value.trim()) markStep(3);
      check.disabled = busy || !pasteBox.value.trim();
    });

    function showAnswerProblem(exc) {
      const data = (exc && exc.data) || {};
      const errors = Array.isArray(data.errors) ? data.errors.map(String) : [];
      const parts = [h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert'))];
      const text = h('div', { class: 'paste-problem-body' });
      if (exc && exc.code === 'bad_answer') {
        text.append(
          h('p', { class: 'paste-problem-title', text: t('ai.paste.problem_title') }),
          h('p', { class: 'paste-problem-hint', text: t('ai.paste.problem_hint') })
        );
        if (errors.length) {
          const shown = errors.slice(0, MAX_ERRORS_SHOWN).map((line) => h('li', { text: line }));
          if (errors.length > MAX_ERRORS_SHOWN) {
            shown.push(h('li', { text: t('ai.paste.more_problems', { count: errors.length - MAX_ERRORS_SHOWN }) }));
          }
          text.append(
            h('p', { class: 'paste-problem-label', text: t('ai.paste.problem_details') }),
            h('ul', { class: 'paste-problem-list selectable' }, shown)
          );
        }
        if (data.correction) {
          // If copying fails, the correction appears selected for Command + C; the pasted answer stays.
          const correctionText = h('textarea', {
            class: 'field request-text',
            readonly: true,
            hidden: true,
            'aria-label': t('ai.paste.copy_correction'),
            props: { value: String(data.correction) },
          });
          const copyFixError = h('p', { class: 'field-error' });
          const copyFix = copyButton({
            label: t('ai.paste.copy_correction'),
            getText: () => String(data.correction),
            onFail() {
              correctionText.hidden = false;
              copyFixError.textContent = t('ai.paste.copy_failed');
              correctionText.focus();
              correctionText.select();
            },
          });
          text.append(h('div', { class: 'step-actions' }, copyFix.button, copyFix.live), copyFixError, correctionText);
          problem.replaceChildren(...parts, text);
          problem.hidden = false;
          copyFix.button.focus();
          return;
        }
      } else {
        text.append(h('p', { class: 'paste-problem-title', text: errorText(exc) }));
      }
      problem.replaceChildren(...parts, text);
      problem.hidden = false;
    }

    const form = h(
      'form',
      { class: 'paste-form', novalidate: true },
      h('label', { class: 'visually-hidden', for: 'ai-paste-box', text: t('ai.paste.box_label') }),
      problem,
      pasteBox,
      h('div', { class: 'step-actions is-end' }, check)
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const answer = pasteBox.value;
      if (busy || !answer.trim()) return;
      busy = true;
      check.disabled = true;
      check.textContent = t('ai.paste.checking');
      let result = null;
      try {
        result = await call('ai_submit_answer', prepared.proposal_id, answer);
      } catch (exc) {
        // The pasted text stays in the box: nothing is cleared on error.
        busy = false;
        check.textContent = t('ai.paste.check');
        check.disabled = !pasteBox.value.trim();
        if (!closed) showAnswerProblem(exc);
        return;
      }
      if (!closed) finish(result.value);
    });

    const length = String(prepared.prompt || '').length;
    const rounded = length < 1000 ? length : Math.round(length / 100) * 100;
    steps = [
      step(
        1,
        t('ai.paste.step1'),
        t('ai.paste.step1_hint'),
        sizeHint ? h('p', { class: 'step-hint step-size', text: t(length > 30000 ? 'ai.paste.size_long' : 'ai.paste.size', { size: formatNumber(rounded) }) }) : null,
        h('div', { class: 'step-actions' }, copyRequest.button, copyRequest.live),
        copyError,
        requestText
      ),
      step(
        2,
        t('ai.paste.step2'),
        t('ai.paste.step2_hint'),
        h('div', { class: 'step-actions' }, openButton('claude', 'ai.paste.open_claude'), openButton('chatgpt', 'ai.paste.open_chatgpt')),
        openError
      ),
      step(3, t('ai.paste.step3'), t('ai.paste.step3_hint'), form),
    ];
    markStep(1);
    show(
      h(
        'p',
        { class: 'paste-stage', role: 'status' },
        h('span', { class: 'paste-stage-dot', 'aria-hidden': 'true' }),
        h('span', { text: t('ai.stage.waiting_paste') })
      ),
      h('ol', { class: 'steps' }, steps)
    );
    copyRequest.button.focus();
  }

  // ---------- keyboard and start ----------

  closeButton.addEventListener('click', close);
  backdrop.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      // Never throw away a pasted answer with a stray Escape.
      const hasPaste = pasteBox && pasteBox.isConnected && pasteBox.value.trim();
      if (!busy && !hasPaste) {
        event.preventDefault();
        close();
      }
      return;
    }
    keepTabInside(card, event);
  });

  if (appRoot) {
    appRoot.inert = true; // older WebKit ignores this; aria-hidden and the Tab trap still apply
    appRoot.setAttribute('aria-hidden', 'true');
  }
  show(h('div', { class: 'dialog-loading' }, h('span', { class: 'boot-spinner', 'aria-hidden': 'true' })));
  document.body.append(backdrop);
  title.focus({ preventScroll: true });

  (prepare ? prepare() : call('ai_prepare', task, payload)).then(
    (data) => {
      if (closed) return;
      prepared = data;
      if (confirmedThisSession.has(`${task}|${data.mode}`)) showRequest();
      else showSheet();
    },
    (exc) => {
      if (!closed) showProblem(errorText(exc));
    }
  );

  return { close };
}
