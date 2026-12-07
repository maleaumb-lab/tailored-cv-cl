// The opening screen: about two seconds at every launch, over everything, then the picker.
//
// The panel is in index.html, so its background paints with the page. This file draws the rest
// (the icon tile in vector, the name, the line, the maker).
// After SHOW_MS it fades out (200 ms, none with reduced motion); a click or any key removes it at
// once. It never waits for Python or for an image: boot() runs at the same time, the picker it
// opens sits underneath, and a missing maker logo falls back to the maker's name.

import { brandMark, h, probeImage } from './dom.js';
import { translator } from './i18n.js';

const SHOW_MS = 2100;
const FADE_MS = 200;
const LOGO_WAIT_MS = 1000; // a slower file falls back to text
const MAKER_FILE = 'img/maker-logo.png';

function within(promise, ms) {
  return Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve(null), ms))]);
}

function systemLanguage() {
  return String(navigator.language || '').toLowerCase().startsWith('fr') ? 'fr' : 'en';
}

// hints: { splash, lang } from bridge.launchHints().
export function showSplash(hints) {
  const panel = document.getElementById('splash');
  if (!panel) return;
  if (!hints.splash) {
    panel.remove();
    return;
  }

  let gone = false;
  const still = Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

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
  setTimeout(leave, SHOW_MS);
  panel.addEventListener('click', remove);
  window.addEventListener('keydown', onKey, true);

  build(panel, hints.lang || systemLanguage());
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

  // Words and the logo arrive in a few milliseconds.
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
}
