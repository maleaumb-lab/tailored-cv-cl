// The loading bar for a task. Python computes `fill` (0..1) and `state`; this file only draws them.
//
// States: running (bar at `fill`), indeterminate (moving stripe), finishing (full bar, "Finishing…"),
// complete ("Complete", only once the result exists), failed and interrupted (message and Retry).

import { call } from './bridge.js';
import { h, icon } from './dom.js';
import { errorText, t } from './i18n.js';

const POLL_MS = 400;
const FINAL_STATES = ['complete', 'failed', 'interrupted'];

export function isFinal(task) {
  return Boolean(task) && FINAL_STATES.includes(task.state);
}

// Polls task_get until the task reaches a final state. Returns { stop() }.
// onError(err) runs if the task cannot be read (for example it was discarded).
export function watchTask(taskId, onUpdate, onError) {
  let stopped = false;
  let timer = null;

  async function tick() {
    timer = null;
    let task;
    try {
      task = await call('task_get', taskId);
    } catch (exc) {
      if (!stopped && onError) onError(exc);
      return;
    }
    if (stopped) return;
    onUpdate(task);
    if (!stopped && !isFinal(task)) timer = setTimeout(tick, POLL_MS);
  }

  tick();
  return {
    stop() {
      stopped = true;
      if (timer) clearTimeout(timer);
    },
  };
}

// A task's error is an error code ("timeout", "not_logged_in"…). Anything without a message
// of its own gets a plain sentence, with the raw text underneath for whoever helps.
function taskError(error) {
  const code = String(error || '');
  const key = `error.${code}`;
  if (code && t(key) !== key) return { text: t(key), detail: '' };
  return { text: t('progress.failed'), detail: code };
}

// options.onRetry(newTaskId): called after task_retry; without it the component watches the new task.
export function createProgress(el, options = {}) {
  const label = h('span', { class: 'progress-label' });
  const labelIcon = h('span', { class: 'progress-label-icon', 'aria-hidden': 'true' });
  const status = h('div', { class: 'progress-status', role: 'status', 'aria-live': 'polite' }, labelIcon, label);
  const fill = h('div', { class: 'progress-fill' });
  const track = h('div', { class: 'progress-track', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100' }, fill);

  const problemText = h('p', { class: 'progress-problem-text' });
  const problemDetail = h('p', { class: 'progress-problem-detail selectable' });
  const retry = h('button', { type: 'button', class: 'btn' }, icon('retry'), h('span', { text: t('task.retry') }));
  const problem = h(
    'div',
    { class: 'progress-problem', hidden: true },
    h('span', { class: 'progress-problem-icon', 'aria-hidden': 'true' }, icon('alert')),
    h('div', { class: 'progress-problem-body' }, problemText, problemDetail),
    retry
  );

  const root = h('div', { class: 'progress' }, status, track, problem);
  el.replaceChildren(root);

  let current = null;
  let watcher = null;
  let destroyed = false;

  function render(task) {
    const state = task.state || 'indeterminate';
    root.dataset.state = state;
    const failed = state === 'failed' || state === 'interrupted';
    track.hidden = failed;
    problem.hidden = !failed;
    status.hidden = failed;

    let text = task.stage ? t(task.stage) : t('progress.working');
    let width = Math.max(0, Math.min(1, Number(task.fill) || 0));
    if (state === 'finishing') {
      text = t('progress.finishing');
      width = 1;
    } else if (state === 'complete') {
      text = t('progress.complete');
      width = 1;
    }
    label.textContent = text;
    if (state === 'complete') labelIcon.replaceChildren(icon('check'));
    else labelIcon.replaceChildren();

    if (state === 'indeterminate') {
      fill.style.width = '';
      track.removeAttribute('aria-valuenow');
    } else {
      fill.style.width = `${(width * 100).toFixed(1)}%`;
      track.setAttribute('aria-valuenow', String(Math.round(width * 100)));
    }
    track.setAttribute('aria-valuetext', text);

    if (state === 'interrupted') {
      problemText.textContent = t('progress.interrupted');
      problemDetail.textContent = '';
    } else if (state === 'failed') {
      const { text: message, detail } = taskError(task.error);
      problemText.textContent = message;
      problemDetail.textContent = detail;
    }
    problemDetail.hidden = !problemDetail.textContent;
  }

  retry.addEventListener('click', async () => {
    if (!current) return;
    retry.disabled = true;
    let result;
    try {
      result = await call('task_retry', current.id);
    } catch (exc) {
      retry.disabled = false;
      problemText.textContent = errorText(exc);
      problemDetail.textContent = '';
      problemDetail.hidden = true;
      return;
    }
    retry.disabled = false;
    if (destroyed) return;
    api.update({ id: result.task_id, state: 'indeterminate', stage: null, fill: 0 });
    if (options.onRetry) {
      options.onRetry(result.task_id);
    } else {
      if (watcher) watcher.stop();
      watcher = watchTask(result.task_id, (task) => api.update(task));
    }
  });

  const api = {
    update(task) {
      if (destroyed || !task) return;
      current = task;
      render(task);
    },
    destroy() {
      destroyed = true;
      if (watcher) watcher.stop();
      root.remove();
    },
  };
  return api;
}
