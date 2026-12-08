// Small DOM helpers. Text always goes in through textContent / text nodes.

const SVG_NS = 'http://www.w3.org/2000/svg';

const ICONS = {
  home: ['M3.5 10.5 12 3.5l8.5 7', 'M5.5 9v11h13V9', 'M10 20v-5.5h4V20'],
  resume: ['M14 3.5H6.5a1 1 0 0 0-1 1v15a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V8z', 'M14 3.5V8h4.5', 'M9 12.5h6', 'M9 16h6'],
  letter: ['M4.5 5.5h15a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1z', 'm4 7 8 6 8-6'],
  history: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M12 7.5V12l3 2'],
  analytics: ['M4 20h16', 'M7.5 16.5V12', 'M12 16.5V7.5', 'M16.5 16.5v-6'],
  settings: ['M4 7.5h9', 'M19 7.5h1', 'M4 16.5h2', 'M12 16.5h8', 'M16 5.5a2 2 0 1 1 0 4 2 2 0 0 1 0-4z', 'M9 14.5a2 2 0 1 1 0 4 2 2 0 0 1 0-4z'],
  chevrons: ['m8.5 9.5 3.5-3.5 3.5 3.5', 'm15.5 14.5-3.5 3.5-3.5-3.5'],
  more: ['M6.5 12h.01', 'M12 12h.01', 'M17.5 12h.01'],
  pencil: ['M4.5 19.5h4l10-10-4-4-10 10z', 'm13 7 4 4'],
  trash: ['M4.5 7h15', 'M9.5 7V4.5h5V7', 'M6.5 7l.8 12.5h9.4L17.5 7', 'M10 11v5', 'M14 11v5'],
  layers: ['M12 3.5 20.5 8 12 12.5 3.5 8z', 'm3.5 12 8.5 4.5 8.5-4.5', 'm3.5 16 8.5 4.5 8.5-4.5'],
  close: ['m6.5 6.5 11 11', 'm17.5 6.5-11 11'],
  copy: ['M9.5 8.5h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z', 'M15.5 8.5v-3a1 1 0 0 0-1-1h-9a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3'],
  check: ['m5 12.5 4.5 4.5 9.5-10'],
  back: ['M19 12H5.5', 'm11 6-6 6 6 6'],
  upload: ['M12 15V4.5', 'm7.5 9 4.5-4.5L16.5 9', 'M4.5 14.5v4a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4'],
  external: ['M13.5 4.5h6v6', 'm19.5 4.5-8.5 8.5', 'M17.5 14v4.5a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1H10'],
  alert: ['M10.3 4.6 3.2 17.5a1.9 1.9 0 0 0 1.7 2.9h14.2a1.9 1.9 0 0 0 1.7-2.9L13.7 4.6a1.9 1.9 0 0 0-3.4 0z', 'M12 9.5v4', 'M12 17h.01'],
  spark: ['M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.5l-1.9-5.7-5.6-1.9L10.1 9z', 'M18.5 3.5v3', 'M17 5h3'],
  retry: ['M19.5 12a7.5 7.5 0 1 1-2.3-5.4', 'M19.5 4.5v4h-4'],
  // the Résumé Editor
  undo: ['M9 14.5 4.5 10 9 5.5', 'M4.5 10h10a5 5 0 0 1 0 10H12'],
  redo: ['m15 14.5 4.5-4.5L15 5.5', 'M19.5 10h-10a5 5 0 0 0 0 10H12'],
  up: ['m6.5 14.5 5.5-5.5 5.5 5.5'],
  down: ['m6.5 9.5 5.5 5.5 5.5-5.5'],
  plus: ['M12 5.5v13', 'M5.5 12h13'],
  eye: ['M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z', 'M12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z'],
  eye_off: ['M2.5 12S6 5.5 12 5.5c1.6 0 3 .4 4.2 1.1', 'M21.5 12s-3.5 6.5-9.5 6.5c-1.6 0-3-.4-4.2-1.1', 'm4 20 16-16'],
  link: ['M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1', 'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1'],
  grip: ['M9.5 6.5h.01', 'M14.5 6.5h.01', 'M9.5 12h.01', 'M14.5 12h.01', 'M9.5 17.5h.01', 'M14.5 17.5h.01'],
  chevron_right: ['m9.5 6.5 5.5 5.5-5.5 5.5'],
  chevron_down: ['m6.5 9.5 5.5 5.5 5.5-5.5'],
  // download (the tray, like upload): shared with Your Data below
  save: ['M5.5 4.5h10l3 3v11a1 1 0 0 1-1 1h-12a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1z', 'M8.5 4.5v4.5h6V4.5', 'M8 19.5v-5.5h8v5.5'],
  panel: ['M4.5 5.5h15a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1z', 'M14.5 5.5v13'],
  photo: ['M4.5 6.5h15a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z', 'M12 10a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z'],
  user: ['M12 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z', 'M5 19.5c.8-3.3 3.6-5 7-5s6.2 1.7 7 5'],
  // Your Data (plus is shared with the editor above)
  download: ['M12 4.5V15', 'm7.5 10.5 4.5 4.5 4.5-4.5', 'M4.5 14.5v4a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4'],
  folder: ['M3.5 7.5v10a1 1 0 0 0 1 1h15a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-7.5l-2-2.5h-5.5a1 1 0 0 0-1 1z'],
  // Job Spotter: a magnifier over a list of offers
  spotter: ['M4.5 5.5h9', 'M4.5 10h5', 'M4.5 14.5h4', 'M15 9a4 4 0 1 1 0 8 4 4 0 0 1 0-8z', 'm18 16 2.5 2.5'],
  // keyword labels
  tag: ['M3.5 4.5v6.6l9 9 7.6-7.6-9-9H4.5a1 1 0 0 0-1 1z', 'M8 8.5h.01'],
  // Help (the welcome tour): a question mark in a circle
  help: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M9.7 9.5a2.4 2.4 0 1 1 3.4 2.2c-.7.3-1.1.9-1.1 1.6v.4', 'M12 16.8h.01'],
};

export function icon(name) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  for (const d of ICONS[name] || []) {
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', d);
    if (name === 'more') path.setAttribute('stroke-width', '3.2');
    else if (d.endsWith('h.01')) path.setAttribute('stroke-width', '2.6'); // a dot, as in "alert"
    svg.appendChild(path);
  }
  return svg;
}

// The Tailored CV + CL symbol, drawn in vector after the owner's icon: a cream page with a folded
// corner and two text lines, a gold needle from lower left to upper right with its eye at the
// top, and the thread looping down from the eye and running under the page to the left.
// Coordinates follow the 1024 x 1024 icon artwork. Colours come from CSS: --mark-paper,
// --mark-gold and --mark-knock (the colour behind the symbol, used for the thin gaps).
// The parts carry classes (mark-page, mark-needle, mark-thread) so the opening screen can
// animate them. `tile`: the view box of the whole app-icon tile, else of the symbol alone.
const MARK_THREAD = 'M772 350C758 385 740 430 740 468C740 505 772 540 780 575C788 610 756 630 732 612C710 596 702 560 678 544C654 528 626 538 606 560C590 578 570 590 548 594L238 654';
const MARK_NEEDLE = 'M538 582L753 331.1A24 24 0 0 1 787 364.9Z';
const MARK_EYE = 'M754.5 356.5L772.9 338.1A5 5 0 0 1 780 345.1L761.6 363.5A5 5 0 0 1 754.5 356.5Z';

function svgEl(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const key of Object.keys(attrs)) el.setAttribute(key, attrs[key]);
  for (const child of children) el.appendChild(child);
  return el;
}

export function brandMark({ tile = false } = {}) {
  return svgEl(
    'svg',
    { viewBox: tile ? '97 82 830 830' : '212 200 600 600', class: 'brand-mark', 'aria-hidden': 'true', focusable: 'false' },
    svgEl(
      'g',
      { class: 'mark-page' },
      svgEl('path', { class: 'mark-paper', d: 'M330 252H516V352Q516 388 552 388H648V703Q648 745 606 745H330Q288 745 288 703V294Q288 252 330 252Z' }),
      svgEl('path', { class: 'mark-paper', d: 'M546 268L636 360H566Q546 360 546 340Z' }),
      svgEl('path', { class: 'mark-line', d: 'M366 418H500' }),
      svgEl('path', { class: 'mark-line', d: 'M366 470H452' })
    ),
    svgEl('path', { class: 'mark-thread-knock', d: MARK_THREAD }),
    svgEl('path', { class: 'mark-thread', d: MARK_THREAD }),
    svgEl(
      'g',
      { class: 'mark-needle' },
      svgEl('path', { class: 'mark-needle-knock', d: MARK_NEEDLE }),
      svgEl('path', { class: 'mark-needle-body', d: MARK_NEEDLE + MARK_EYE })
    )
  );
}

// An optional image file under ui/img/ (see img/README.md), tried once. The promise resolves
// with a fresh loaded <img>, or with null when the file is missing. No call to Python.
const probes = {};
export function probeImage(src) {
  if (!probes[src]) {
    probes[src] = new Promise((resolve) => {
      const img = new Image();
      img.addEventListener('load', () => resolve(img));
      img.addEventListener('error', () => resolve(null));
      img.src = src;
    });
  }
  return probes[src].then((img) => (img ? img.cloneNode() : null));
}

// h('button', {class: 'btn', type: 'button', text: 'Save', on: {click: fn}}, ...children)
// Other keys: dataset, props (assigned as DOM properties); anything else is an attribute.
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  const p = props || {};
  for (const key of Object.keys(p)) {
    const value = p[key];
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = String(value);
    else if (key === 'on') {
      for (const type of Object.keys(value)) el.addEventListener(type, value[type]);
    } else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key === 'props') Object.assign(el, value);
    else el.setAttribute(key, value === true ? '' : String(value));
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function initial(name) {
  const first = Array.from(String(name || '').trim())[0];
  return first ? first.toLocaleUpperCase() : '';
}

const FOCUSABLE =
  'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [href], [tabindex]:not([tabindex="-1"])';

export function focusables(root) {
  return Array.from(root.querySelectorAll(FOCUSABLE)).filter((el) => el.offsetParent !== null);
}

// For a keydown on a modal: keeps Tab and Shift+Tab cycling inside `container`.
export function keepTabInside(container, event) {
  if (event.key !== 'Tab') return;
  const items = focusables(container);
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (event.shiftKey && (document.activeElement === first || !container.contains(document.activeElement))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || !container.contains(document.activeElement))) {
    event.preventDefault();
    first.focus();
  }
}
