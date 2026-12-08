// The welcome tour's steps and their order, without the DOM (tested in tests/js/tour_tests.js).
//
// Each step names its strings (tour.<id>.title, tour.<id>.text) and what it points at: a list
// of selectors, all matches outlined together; none, or nothing on screen, gives a centred card.
// The tour never changes the view: every target is on Home or in the sidebar.

export const TOUR_STEPS = [
  { id: 'welcome', target: [] },
  { id: 'bring_in', target: ['#home-body .zones'] },
  { id: 'documents', target: ['.sidebar [data-view="history"]'] },
  { id: 'editor', target: ['.sidebar [data-view="resume_editor"]', '.sidebar [data-view="letter_editor"]'] },
  { id: 'tailor', target: ['#home-body .tailor-home'] }, // the card, or the line asking for a résumé first
  { id: 'spotter', target: ['.sidebar [data-view="spotter"]'] },
  { id: 'help', target: ['#help-button'] },
];

// The walk through `count` steps. next() on the last step finishes; back() on the first stays;
// skip() ends at once. Once ended (outcome 'skipped' or 'finished'), every move does nothing.
export function createTourState(count) {
  const total = Math.max(1, Number(count) || 1);
  const state = {
    index: 0,
    total,
    outcome: null,
    get ended() {
      return state.outcome !== null;
    },
    get isFirst() {
      return state.index === 0;
    },
    get isLast() {
      return state.index === total - 1;
    },
    next() {
      if (state.ended) return state;
      if (state.isLast) state.outcome = 'finished';
      else state.index += 1;
      return state;
    },
    back() {
      if (!state.ended && !state.isFirst) state.index -= 1;
      return state;
    },
    skip() {
      if (!state.ended) state.outcome = 'skipped';
      return state;
    },
  };
  return state;
}

// Where the card goes beside a target rectangle {left, top, right, bottom} in a viewport
// {width, height}, for a card {width, height}: to the right, else below, else above, else to
// the left; with no room on any side, over the dimmed page at the top or the bottom of the
// window, whichever is further from the target, so its outline stays in sight. Null (centred)
// only without a target or in a window smaller than the card. Always `margin` inside the viewport.
export function placeCard(target, card, viewport, gap = 14, margin = 12) {
  if (!target) return null;
  const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
  const maxLeft = viewport.width - margin - card.width;
  const maxTop = viewport.height - margin - card.height;
  if (maxLeft < margin || maxTop < margin) return null;
  const middleY = (target.top + target.bottom) / 2 - card.height / 2;
  const middleX = (target.left + target.right) / 2 - card.width / 2;
  if (target.right + gap + card.width <= viewport.width - margin) {
    return { side: 'right', left: target.right + gap, top: clamp(middleY, margin, maxTop) };
  }
  if (target.bottom + gap + card.height <= viewport.height - margin) {
    return { side: 'below', left: clamp(middleX, margin, maxLeft), top: target.bottom + gap };
  }
  if (target.top - gap - card.height >= margin) {
    return { side: 'above', left: clamp(middleX, margin, maxLeft), top: target.top - gap - card.height };
  }
  if (target.left - gap - card.width >= margin) {
    return { side: 'left', left: target.left - gap - card.width, top: clamp(middleY, margin, maxTop) };
  }
  const roomAbove = target.top;
  const roomBelow = viewport.height - target.bottom;
  const left = clamp(middleX, margin, maxLeft);
  return roomBelow >= roomAbove ? { side: 'over-bottom', left, top: maxTop } : { side: 'over-top', left, top: margin };
}

// Help > Welcome tour and Settings: the tour runs over Home, where its steps point. A pending
// import asks first (confirmLeave() -> false keeps it, and no tour); going to Home is then what
// the sidebar's Home does. Returns whether the tour opened.
export async function replayTour({ isOpen, currentView, confirmLeave, goHome, open }) {
  if (isOpen()) return false;
  if (!(await confirmLeave())) return false;
  if (isOpen()) return false; // opened meanwhile
  if (currentView() !== 'home') goHome();
  open();
  return true;
}

// The smallest rectangle around several, or null for none.
export function unionRect(rects) {
  const list = (rects || []).filter((r) => r && r.right > r.left && r.bottom > r.top);
  if (!list.length) return null;
  return {
    left: Math.min(...list.map((r) => r.left)),
    top: Math.min(...list.map((r) => r.top)),
    right: Math.max(...list.map((r) => r.right)),
    bottom: Math.max(...list.map((r) => r.bottom)),
  };
}
