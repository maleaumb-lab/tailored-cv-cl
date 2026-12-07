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
  mark: ['M7 4.5h7l3.5 3.5v11.5h-10.5z', 'M14 4.5V8h3.5', 'm9.5 14 1.8 1.8 3.5-3.6'],
  close: ['m6.5 6.5 11 11', 'm17.5 6.5-11 11'],
  copy: ['M9.5 8.5h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z', 'M15.5 8.5v-3a1 1 0 0 0-1-1h-9a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3'],
  check: ['m5 12.5 4.5 4.5 9.5-10'],
  back: ['M19 12H5.5', 'm11 6-6 6 6 6'],
  upload: ['M12 15V4.5', 'm7.5 9 4.5-4.5L16.5 9', 'M4.5 14.5v4a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4'],
  external: ['M13.5 4.5h6v6', 'm19.5 4.5-8.5 8.5', 'M17.5 14v4.5a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1H10'],
  alert: ['M10.3 4.6 3.2 17.5a1.9 1.9 0 0 0 1.7 2.9h14.2a1.9 1.9 0 0 0 1.7-2.9L13.7 4.6a1.9 1.9 0 0 0-3.4 0z', 'M12 9.5v4', 'M12 17h.01'],
  spark: ['M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.5l-1.9-5.7-5.6-1.9L10.1 9z', 'M18.5 3.5v3', 'M17 5h3'],
  retry: ['M19.5 12a7.5 7.5 0 1 1-2.3-5.4', 'M19.5 4.5v4h-4'],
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
