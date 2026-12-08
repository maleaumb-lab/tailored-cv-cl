// The welcome tour: a few short cards over the app, each beside the part it talks about, with a
// thin copper outline round that part and the rest dimmed. Skip (always shown) ends it at once.
//
// Keys: Esc skips, Left and Right arrows go back and forth, Tab stays inside the card. The app
// underneath is inert while it shows; focus goes back where it was afterwards (else to the view's
// title). It never changes the view, so skipping at any step leaves the app as it was.
//
// It starts by itself once per app version (boot()'s tour_due), after a profile is opened and
// the opening screen and the picker are gone; skip or finish records the version (tour_mark_seen).
// Help > Welcome tour (help_menu.js) and Settings start it again at any time.

import { call } from '../bridge.js';
import { h, keepTabInside } from '../dom.js';
import { t } from '../i18n.js';
import { createTourState, placeCard, TOUR_STEPS, unionRect } from './tour_logic.js';

const SPOT_PAD = 6;
const READY_POLL_MS = 100;
const READY_GIVE_UP_MS = 15000;

let current = null; // the open tour's controller
let autoStarted = false; // the automatic start happens at most once per launch

export function tourIsOpen() {
  return current !== null;
}

// For the tests: forget that the automatic start already happened.
export function resetAutoStart() {
  autoStarted = false;
}

// Starts the tour when it is due and has not started by itself yet in this launch.
// start() is what opens it (startTour, or a test's stand-in). Returns whether it started.
export function autoStartTour({ due, start }) {
  if (!due || autoStarted) return false;
  autoStarted = true;
  start();
  return true;
}

// Another modal window: the picker or a dialog (the quit guard, an editor question, the AI panel).
const MODALS = '.picker-backdrop, .dialog-backdrop';

// Resolves once the opening screen, the profile picker and any dialog are gone (or after 15 s at most).
export function whenAppReady() {
  const busy = () => Boolean(document.getElementById('splash') || document.querySelector(MODALS));
  return new Promise((resolve) => {
    const end = Date.now() + READY_GIVE_UP_MS;
    (function check() {
      if (!busy() || Date.now() > end) requestAnimationFrame(() => resolve());
      else setTimeout(check, READY_POLL_MS);
    })();
  });
}

function visibleRect(el) {
  if (!el || !el.isConnected) return null;
  const r = el.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0) return null;
  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
}

function inViewport(r) {
  return r && r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight;
}

// options: {appRoot, markSeen() -> Promise, onEnd(outcome)}
// Returns {element, state, end(outcome)}; a tour already open is returned as it is.
// end('skipped' | 'finished') records it as seen. A modal window opening meanwhile (the quit
// guard, for example) ends it as 'interrupted': not recorded, so it shows again at the next
// launch, and focus and the inert app are left to that window.
export function startTour(options = {}) {
  if (current) return current;
  const appRoot = options.appRoot || document.getElementById('app');
  const markSeen = options.markSeen || (() => call('tour_mark_seen'));
  const steps = TOUR_STEPS;
  const state = createTourState(steps.length);
  const returnFocus = document.activeElement;

  const counter = h('span', { class: 'tour-counter' });
  const skip = h('button', { type: 'button', class: 'btn tour-skip', text: t('tour.skip') });
  const title = h('h2', { class: 'tour-title', id: 'tour-title' });
  const text = h('p', { class: 'tour-text', id: 'tour-text' });
  const back = h('button', { type: 'button', class: 'btn btn-quiet tour-back', text: t('tour.back') });
  const next = h('button', { type: 'button', class: 'btn btn-primary tour-next' });
  const card = h(
    'div',
    { class: 'tour-card', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'tour-title', 'aria-describedby': 'tour-text' },
    h('div', { class: 'tour-head' }, counter, skip),
    h('div', { class: 'tour-words', 'aria-live': 'polite' }, title, text),
    h('div', { class: 'tour-actions' }, back, next)
  );
  const spot = h('div', { class: 'tour-spot', 'aria-hidden': 'true' });
  const layer = h('div', { class: 'tour-layer' }, spot, card);

  function targetElements(step) {
    const els = [];
    for (const selector of step.target) els.push(...Array.from(document.querySelectorAll(selector)));
    return els;
  }

  // Home fills in after it shows (the résumé check, the files): the outline follows its targets
  // and Home's body as they change size.
  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(() => place()) : null;
  function watchSizes(step) {
    if (!sizes) return;
    sizes.disconnect();
    const body = document.getElementById('home-body');
    for (const el of body ? targetElements(step).concat(body) : targetElements(step)) sizes.observe(el);
  }

  function targetRect(step) {
    const els = targetElements(step);
    if (!els.length) return null;
    let rect = unionRect(els.map(visibleRect));
    // Part of the target below the fold (a short window): bring it into view once.
    if (rect && !(rect.top >= 0 && rect.bottom <= window.innerHeight)) {
      try {
        els[0].scrollIntoView({ block: 'center' });
      } catch (ignored) {
        els[0].scrollIntoView(false);
      }
      rect = unionRect(els.map(visibleRect));
    }
    return inViewport(rect) ? rect : null;
  }

  function place() {
    const step = steps[state.index];
    const rect = targetRect(step);
    const pos = rect
      ? placeCard(
          { left: rect.left - SPOT_PAD, top: rect.top - SPOT_PAD, right: rect.right + SPOT_PAD, bottom: rect.bottom + SPOT_PAD },
          { width: card.offsetWidth, height: card.offsetHeight },
          { width: window.innerWidth, height: window.innerHeight }
        )
      : null;
    if (rect && pos) {
      layer.classList.remove('is-centred');
      spot.hidden = false;
      spot.style.left = `${rect.left - SPOT_PAD}px`;
      spot.style.top = `${rect.top - SPOT_PAD}px`;
      spot.style.width = `${rect.right - rect.left + SPOT_PAD * 2}px`;
      spot.style.height = `${rect.bottom - rect.top + SPOT_PAD * 2}px`;
      card.style.left = `${pos.left}px`;
      card.style.top = `${pos.top}px`;
      card.dataset.side = pos.side;
    } else {
      layer.classList.add('is-centred');
      spot.hidden = true;
      card.style.left = '';
      card.style.top = '';
      card.dataset.side = 'centre';
    }
  }

  function show() {
    const step = steps[state.index];
    counter.textContent = t('tour.counter', { current: state.index + 1, total: state.total });
    counter.setAttribute('aria-label', t('tour.counter_label', { current: state.index + 1, total: state.total }));
    title.textContent = t(`tour.${step.id}.title`);
    text.textContent = t(`tour.${step.id}.text`);
    next.textContent = state.isLast ? t('tour.done') : t('tour.next');
    const backHadFocus = document.activeElement === back;
    back.hidden = state.isFirst;
    layer.dataset.step = step.id;
    place();
    watchSizes(step);
    if (backHadFocus && back.hidden) next.focus();
  }

  function onKey(event) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'Escape' || event.key === 'Esc') controller.end('skipped');
    else if (event.key === 'ArrowRight') go(() => state.next());
    else if (event.key === 'ArrowLeft') go(() => state.back());
    else if (event.key === 'Tab') {
      keepTabInside(card, event);
      return;
    } else return;
    event.preventDefault();
    event.stopPropagation();
  }

  function go(move) {
    move();
    if (state.ended) controller.end(state.outcome);
    else show();
  }

  const onResize = () => place();

  // A modal window opening over the app ends the tour at once (see above).
  const modals = new MutationObserver(() => {
    if (document.querySelector(MODALS)) controller.end('interrupted');
  });

  const controller = {
    element: layer,
    state,
    end(outcome) {
      if (current !== controller) return;
      current = null;
      const interrupted = outcome === 'interrupted';
      if (!state.ended) state.outcome = interrupted ? 'interrupted' : outcome === 'finished' ? 'finished' : 'skipped';
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onResize);
      modals.disconnect();
      if (sizes) sizes.disconnect();
      layer.remove();
      // Another modal window keeps the app inert until it closes itself.
      if (appRoot && !document.querySelector(MODALS)) {
        appRoot.inert = false;
        appRoot.removeAttribute('aria-hidden');
      }
      if (!interrupted) {
        if (returnFocus && returnFocus.isConnected && returnFocus !== document.body) returnFocus.focus();
        else {
          const heading = document.querySelector('#view h1');
          if (heading) heading.focus({ preventScroll: true });
        }
        Promise.resolve()
          .then(() => markSeen())
          .catch((exc) => console.error('tour', exc)); // the tour shows again next launch: harmless
      }
      if (options.onEnd) options.onEnd(state.outcome);
    },
  };

  skip.addEventListener('click', () => controller.end('skipped'));
  back.addEventListener('click', () => go(() => state.back()));
  next.addEventListener('click', () => go(() => state.next()));
  window.addEventListener('keydown', onKey, true);
  window.addEventListener('resize', onResize);
  modals.observe(document.body, { childList: true });

  if (appRoot) {
    appRoot.inert = true; // older WebKit ignores this; aria-hidden, the layer and the Tab trap still apply
    appRoot.setAttribute('aria-hidden', 'true');
  }
  document.body.append(layer);
  current = controller;
  show();
  next.focus();
  return controller;
}
