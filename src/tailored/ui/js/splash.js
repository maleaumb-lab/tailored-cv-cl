// The opening screen: about two seconds at every launch, over everything, then the picker.
//
// The panel is in index.html, so its background paints with the page. This file draws the rest
// (the icon tile in vector, the name, the line, the maker) and plays it once:
//   tile settles in, the page appears, the needle slides in along its axis, the thread stitches
//   itself from the eye round the loop and under the page, then the name, the line and the maker.
// Only opacity, transform and stroke-dashoffset move, through CSS keyframes started by one class.
// With reduced motion everything is shown at once, for the same time.
// After SHOW_MS it fades out (200 ms, none with reduced motion); a click or any key removes it at
// once. It never waits for Python or for an image: boot() runs at the same time, the picker it
// opens sits underneath, and a missing maker logo falls back to the maker's name.

import { brandMark, h, probeImage } from './dom.js';
import { translator } from './i18n.js';

const SHOW_MS = 2100;
const FADE_MS = 200;
const PLAYED_MS = 1900; // the sequence has ended: drop will-change
const LOGO_WAIT_MS = 1000; // the maker line appears at 1.45 s; a slower file falls back to text
const MAKER_FILE = 'img/maker-logo.png';

function within(promise, ms) {
  return Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve(null), ms))]);
}

function systemLanguage() {
  return String(navigator.language || '').toLowerCase().startsWith('fr') ? 'fr' : 'en';
}

// hints: { splash, lang, freezeAt } from bridge.launchHints(). freezeAt (browser mock only)
// holds the sequence at that many milliseconds, for screenshots.
export function showSplash(hints) {
  const panel = document.getElementById('splash');
  if (!panel) return;
  if (!hints.splash) {
    panel.remove();
    return;
  }

  let gone = false;
  const still = Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const frozen = typeof hints.freezeAt === 'number';

  function remove() {
    if (gone) return;
    gone = true;
    window.removeEventListener('keydown', onKey, true);
    panel.remove();
  }

  function leave() {
    if (gone) return;
    if (still) {
      remove();
      return;
    }
    panel.classList.add('is-leaving');
    setTimeout(remove, FADE_MS + 40);
  }

  // Any key skips it. The key is kept from the picker underneath, except Command shortcuts.
  function onKey(event) {
    if (!event.metaKey) {
      event.preventDefault();
      event.stopPropagation();
    }
    remove();
  }

  // The timer comes first, so the panel always goes, whatever happens below.
  if (!frozen) setTimeout(leave, SHOW_MS);
  panel.addEventListener('click', remove);
  window.addEventListener('keydown', onKey, true);

  const parts = build(panel, hints.lang || systemLanguage());
  if (!still) play(panel, parts, frozen ? hints.freezeAt : null);
}

function build(panel, lang) {
  const mark = brandMark({ tile: true });
  const name = h('p', { class: 'splash-name' });
  const tagline = h('p', { class: 'splash-tagline' });
  const by = h('span', { class: 'splash-by' });
  const maker = h('span', { class: 'splash-maker' });
  panel.append(
    h(
      'div',
      { class: 'splash-stage' },
      h('div', { class: 'splash-tile' }, mark),
      name,
      tagline,
      h('div', { class: 'splash-foot' }, by, maker)
    )
  );

  // Words and the logo arrive in a few milliseconds; they are only seen from 1 s on.
  translator(lang)
    .catch(() => () => '')
    .then((t) => {
      name.textContent = t('app.name');
      tagline.textContent = t('splash.tagline');
      by.textContent = t('splash.by');
      return within(probeImage(MAKER_FILE), LOGO_WAIT_MS).then((logo) => {
        if (logo) {
          logo.alt = t('splash.maker');
          logo.className = 'splash-maker-logo';
          maker.replaceChildren(logo);
        } else {
          maker.replaceChildren(h('span', { class: 'splash-maker-text', text: t('splash.maker') }));
        }
      });
    })
    .catch((exc) => console.error('splash', exc));

  return { threads: Array.from(mark.querySelectorAll('.mark-thread, .mark-thread-knock')) };
}

function play(panel, parts, freezeAt) {
  // The thread is hidden by a dash as long as itself, then drawn by moving the dash.
  for (const path of parts.threads) {
    let length = 1200;
    try {
      length = Math.ceil(path.getTotalLength()) + 2;
    } catch (ignored) {
      // keep the safe default: longer than the path
    }
    path.style.strokeDasharray = `${length} ${length}`;
    path.style.strokeDashoffset = String(length);
  }
  panel.classList.add('is-playing');
  setTimeout(() => panel.classList.add('is-played'), PLAYED_MS);

  if (freezeAt !== null && document.getAnimations) {
    requestAnimationFrame(() => {
      for (const animation of document.getAnimations()) {
        animation.pause();
        animation.currentTime = freezeAt;
      }
    });
  }
}
