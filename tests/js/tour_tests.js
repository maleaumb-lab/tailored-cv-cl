// Tests for the welcome tour: the step logic (tour_logic.js), the card over the page (tour.js):
// next, back, skip, finish, Esc and the arrow keys, the seen flag on skip and on finish, focus
// kept in the card and given back, the outline or the centred card, and the automatic start
// that happens only once. No Python: markSeen is a counter.
import { test, assert, assertEqual, run } from './harness.js';
import { createTourState, placeCard, TOUR_STEPS, unionRect } from '/js/tour/tour_logic.js';
import { autoStartTour, resetAutoStart, startTour, tourIsOpen } from '/js/tour/tour.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const t = i18n.t;
const app = document.getElementById('app');

function key(name, extra = {}) {
  const event = new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true, ...extra });
  (document.activeElement || document.body).dispatchEvent(event);
  return event;
}

function open() {
  const marks = [];
  const ends = [];
  const tour = startTour({ appRoot: app, markSeen: () => marks.push(1), onEnd: (outcome) => ends.push(outcome) });
  const q = (selector) => tour.element.querySelector(selector);
  return { tour, marks, ends, q };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// ---------- the step logic ----------

test('the tour has 5 to 7 steps, each with a title and a text in both languages', async () => {
  assert(TOUR_STEPS.length >= 5 && TOUR_STEPS.length <= 7, `${TOUR_STEPS.length} steps`);
  const fr = await (await fetch('/i18n/fr.json')).json();
  const en = await (await fetch('/i18n/en.json')).json();
  for (const step of TOUR_STEPS) {
    for (const part of ['title', 'text']) {
      assert(en[`tour.${step.id}.${part}`], `en tour.${step.id}.${part}`);
      assert(fr[`tour.${step.id}.${part}`], `fr tour.${step.id}.${part}`);
    }
  }
});

test('next moves on, back moves back, back on the first step stays', () => {
  const s = createTourState(3);
  assertEqual([s.index, s.isFirst, s.isLast], [0, true, false]);
  s.back();
  assertEqual(s.index, 0);
  s.next().next();
  assertEqual([s.index, s.isLast, s.ended], [2, true, false]);
  s.back();
  assertEqual(s.index, 1);
});

test('next on the last step finishes; skip ends at once; nothing moves afterwards', () => {
  const s = createTourState(2);
  s.next().next();
  assertEqual([s.ended, s.outcome], [true, 'finished']);
  s.back().skip();
  assertEqual([s.index, s.outcome], [1, 'finished']);
  const k = createTourState(4);
  k.next().skip();
  assertEqual([k.outcome, k.index], ['skipped', 1]);
  k.next();
  assertEqual(k.index, 1);
});

test('the card goes right of a sidebar item, else below, else centred', () => {
  const view = { width: 1000, height: 700 };
  const card = { width: 300, height: 180 };
  assertEqual(placeCard({ left: 10, top: 100, right: 200, bottom: 132 }, card, view).side, 'right');
  const below = placeCard({ left: 300, top: 50, right: 990, bottom: 300 }, card, view);
  assertEqual([below.side, below.top], ['below', 314]);
  assert(below.left + card.width <= view.width - 12, 'kept inside');
  assertEqual(placeCard({ left: 0, top: 0, right: 1000, bottom: 700 }, card, view), null);
  assertEqual(placeCard(null, card, view), null);
});

test('several targets are outlined together', () => {
  assertEqual(unionRect([{ left: 10, top: 20, right: 50, bottom: 40 }, { left: 10, top: 40, right: 60, bottom: 70 }, null]),
    { left: 10, top: 20, right: 60, bottom: 70 });
  assertEqual(unionRect([{ left: 0, top: 0, right: 0, bottom: 0 }]), null);
});

// ---------- the card ----------

test('it opens as a labelled modal dialog with Skip, the counter and Next focused', () => {
  document.getElementById('before').focus();
  const { tour, q } = open();
  const card = q('[role="dialog"]');
  assertEqual(card.getAttribute('aria-modal'), 'true');
  assertEqual(document.getElementById(card.getAttribute('aria-labelledby')).textContent, t('tour.welcome.title'));
  assertEqual(q('.tour-skip').textContent, 'Skip tour');
  assert(!q('.tour-skip').hidden, 'Skip shows');
  assertEqual(q('.tour-counter').textContent, `1 / ${TOUR_STEPS.length}`);
  assertEqual(q('.tour-counter').getAttribute('aria-label'), `Step 1 of ${TOUR_STEPS.length}`);
  assert(q('.tour-back').hidden, 'no Back on the first step');
  assertEqual(document.activeElement, q('.tour-next'));
  assertEqual(app.getAttribute('aria-hidden'), 'true');
  assert(tourIsOpen(), 'open');
  assertEqual(startTour({ appRoot: app }), tour, 'a second start returns the open tour');
  tour.end('skipped');
});

test('Skip ends the tour at once, marks it seen and gives focus back', async () => {
  document.getElementById('before').focus();
  const { marks, ends, q } = open();
  q('.tour-next').click();
  q('.tour-skip').click();
  await tick();
  assertEqual(document.querySelector('.tour-layer'), null);
  assertEqual([marks.length, ends], [1, ['skipped']]);
  assertEqual(app.getAttribute('aria-hidden'), null);
  assertEqual(document.activeElement, document.getElementById('before'));
  assert(!tourIsOpen(), 'closed');
});

test('Next and Back walk the steps; Get started on the last one finishes and marks it seen', async () => {
  const { marks, ends, q } = open();
  q('.tour-next').click();
  assertEqual(q('.tour-counter').textContent, `2 / ${TOUR_STEPS.length}`);
  assert(!q('.tour-back').hidden, 'Back shows');
  q('.tour-back').click();
  assertEqual(q('.tour-counter').textContent, `1 / ${TOUR_STEPS.length}`);
  assertEqual(document.activeElement, q('.tour-next'), 'focus leaves the hidden Back');
  for (let i = 1; i < TOUR_STEPS.length; i += 1) q('.tour-next').click();
  assertEqual(q('.tour-next').textContent, 'Get started');
  assertEqual(q('#tour-title').textContent, t(`tour.${TOUR_STEPS[TOUR_STEPS.length - 1].id}.title`));
  q('.tour-next').click();
  await tick();
  assertEqual([marks.length, ends], [1, ['finished']]);
  assertEqual(document.querySelector('.tour-layer'), null);
});

test('Esc skips from any step and marks it seen', async () => {
  const { marks, ends, q } = open();
  q('.tour-next').click();
  q('.tour-next').click();
  const event = key('Escape');
  await tick();
  assert(event.defaultPrevented, 'the key stays with the tour');
  assertEqual([marks.length, ends], [1, ['skipped']]);
  assert(!tourIsOpen(), 'closed');
});

test('the arrow keys go forward and back; Right on the last step finishes', async () => {
  const { ends, q } = open();
  key('ArrowRight');
  key('ArrowRight');
  assertEqual(q('.tour-counter').textContent, `3 / ${TOUR_STEPS.length}`);
  key('ArrowLeft');
  assertEqual(q('.tour-counter').textContent, `2 / ${TOUR_STEPS.length}`);
  for (let i = 0; i < TOUR_STEPS.length; i += 1) key('ArrowRight');
  await tick();
  assertEqual(ends, ['finished']);
});

test('Tab stays inside the card', () => {
  const { tour, q } = open();
  key('ArrowRight'); // Back shows: Skip, Back, Next
  q('.tour-next').focus();
  const event = key('Tab');
  assert(event.defaultPrevented, 'Tab from the last button wraps');
  assertEqual(document.activeElement, q('.tour-skip'));
  key('Tab', { shiftKey: true });
  assertEqual(document.activeElement, q('.tour-next'));
  tour.end('skipped');
});

test('a step whose part is on screen outlines it and puts the card beside it', () => {
  const { tour, q } = open();
  key('ArrowRight'); // bring_in: no drop zones on this page
  assert(tour.element.classList.contains('is-centred'), 'centred without its part');
  assert(q('.tour-spot').hidden, 'no outline');
  key('ArrowRight'); // documents: the sidebar's Your Data
  assert(!tour.element.classList.contains('is-centred'), 'beside its part');
  const spot = q('.tour-spot').getBoundingClientRect();
  const item = document.querySelector('[data-view="history"]').getBoundingClientRect();
  assert(spot.left <= item.left && spot.right >= item.right && spot.top <= item.top, 'the outline surrounds it');
  assertEqual(q('.tour-card').dataset.side, 'right');
  tour.end('skipped');
});

test('a failed save of the flag still closes the tour', async () => {
  const errors = [];
  const original = console.error;
  console.error = (...args) => errors.push(args);
  const tour = startTour({ appRoot: app, markSeen: () => Promise.reject({ code: 'internal' }) });
  tour.end('skipped');
  await tick();
  await tick();
  console.error = original;
  assert(!tourIsOpen(), 'closed');
  assertEqual(errors.length, 1);
});

// ---------- the automatic start ----------

test('it starts by itself only when due, and only once per launch', () => {
  resetAutoStart();
  let started = 0;
  const start = () => { started += 1; };
  assertEqual(autoStartTour({ due: false, start }), false);
  assertEqual(started, 0);
  assertEqual(autoStartTour({ due: true, start }), true);
  assertEqual(autoStartTour({ due: true, start }), false, 'another profile opened in the same launch');
  assertEqual(started, 1);
  resetAutoStart();
});

run();
