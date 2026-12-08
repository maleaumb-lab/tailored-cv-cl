// Typography: the font, size and weight of each named part of a résumé.
//
// Stored in the content as an optional `style` object (content.py checks it):
//   {"fonts": {"<part>": {"family": "<font key>", "size": <points>, "weight": 400|500|700}}}
// Every field is optional; a part without a field uses the template's own value.
//
// The renderer sets CSS custom properties on the sheet (applyStyle): --doc-font-<part>,
// --doc-size-<part>, --doc-weight-<part> (part with "-" for "_": --doc-size-section-title).
// doc.css reads them with the template's own values as fallbacks, so a document without
// `style` looks exactly as before, on screen and in print.
//
// The families are only those macOS 11 (Big Sur) installs and enables (Apple's list "Fonts
// included with macOS Big Sur"), so a 2015 MacBook, this Mac and the PDF show the same
// letters. Each stack ends in a generic family. New York is the system serif: WebKit reaches
// it through ui-serif (Safari 13.1 and later); where ui-serif is unknown, Georgia is used.
// content.py has the same keys, parts and ranges (tests/test_typography.py compares them).
// A cover letter has parts of its own (LETTER_PARTS): the functions below take the
// document's kind as their last argument ('resume' when it is left out).

export const FONTS = [
  { key: 'helvetica_neue', name: 'Helvetica Neue', stack: '"Helvetica Neue", Helvetica, Arial, sans-serif', category: 'sans', weights: [400, 500, 700] },
  { key: 'helvetica', name: 'Helvetica', stack: 'Helvetica, Arial, sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'avenir', name: 'Avenir', stack: 'Avenir, "Avenir Next", sans-serif', category: 'sans', weights: [400, 500] },
  { key: 'avenir_next', name: 'Avenir Next', stack: '"Avenir Next", Avenir, sans-serif', category: 'sans', weights: [400, 500, 700] },
  { key: 'optima', name: 'Optima', stack: 'Optima, sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'gill_sans', name: 'Gill Sans', stack: '"Gill Sans", sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'futura', name: 'Futura', stack: 'Futura, sans-serif', category: 'sans', weights: [500, 700] },
  { key: 'arial', name: 'Arial', stack: 'Arial, Helvetica, sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'verdana', name: 'Verdana', stack: 'Verdana, sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'trebuchet_ms', name: 'Trebuchet MS', stack: '"Trebuchet MS", sans-serif', category: 'sans', weights: [400, 700] },
  { key: 'new_york', name: 'New York', stack: 'ui-serif, "New York", Georgia, serif', category: 'serif', weights: [400, 500, 700] },
  { key: 'georgia', name: 'Georgia', stack: 'Georgia, serif', category: 'serif', weights: [400, 700] },
  { key: 'times_new_roman', name: 'Times New Roman', stack: '"Times New Roman", Times, serif', category: 'serif', weights: [400, 700] },
  { key: 'palatino', name: 'Palatino', stack: 'Palatino, "Palatino Linotype", serif', category: 'serif', weights: [400, 700] },
  { key: 'baskerville', name: 'Baskerville', stack: 'Baskerville, serif', category: 'serif', weights: [400, 700] },
  { key: 'didot', name: 'Didot', stack: 'Didot, serif', category: 'serif', weights: [400, 700] },
  { key: 'hoefler_text', name: 'Hoefler Text', stack: '"Hoefler Text", serif', category: 'serif', weights: [400, 700] },
  { key: 'charter', name: 'Charter', stack: 'Charter, serif', category: 'serif', weights: [400, 700] },
  { key: 'menlo', name: 'Menlo', stack: 'Menlo, monospace', category: 'mono', weights: [400, 700] },
  { key: 'courier_new', name: 'Courier New', stack: '"Courier New", Courier, monospace', category: 'mono', weights: [400, 700] },
];

export const CATEGORIES = ['sans', 'serif', 'mono'];
export const WEIGHTS = [400, 500, 700];
export const SIZE_STEP = 0.5;
export const FONT_FIELDS = ['family', 'size', 'weight'];

// The parts, in the order the Typography tab lists them: the size range in points, the
// template's own size (what doc.css draws without an override), and the elements on the page.
export const PARTS = [
  { key: 'name', min: 16, max: 36, defaults: { classic: 25, modern: 24, compact: 20 }, selector: '.doc-name' },
  { key: 'headline', min: 9, max: 16, defaults: { classic: 11, modern: 8.6, compact: 10 }, selector: '.doc-headline' },
  { key: 'contacts', min: 8, max: 11, defaults: { classic: 8.6, modern: 8.4 }, selector: '.doc-contacts' },
  { key: 'section_title', min: 9, max: 16, defaults: { classic: 12, modern: 8.4, contrast: 10, ledger: 9, compact: 10 }, selector: '.doc-section-title' },
  { key: 'entry_title', min: 9, max: 13, defaults: { classic: 10, modern: 10 }, selector: '.doc-entry-title' },
  { key: 'organisation', min: 8, max: 12, defaults: { classic: 9.5, modern: 9.5 }, selector: '.doc-entry-org' },
  { key: 'meta', min: 8, max: 11, defaults: { classic: 8.6, modern: 8.6 }, selector: '.doc-entry-right' },
  { key: 'body', min: 8, max: 12, defaults: { classic: 9.5, modern: 9.5 }, selector: '.doc-entry-text, .doc-bullet' },
  { key: 'tags', min: 8, max: 11, defaults: { classic: 9.5, modern: 8 }, selector: '.doc-tag' },
];

// A cover letter's parts (render_letter.js draws them; doc.css has the template sizes).
// letter_content.FONT_PARTS in Python has the same keys and ranges.
export const LETTER_PARTS = [
  { key: 'name', min: 16, max: 36, defaults: { classic: 25, modern: 24, compact: 20 }, selector: '.doc-name' },
  { key: 'sender_title', min: 8, max: 14, defaults: { classic: 10.5, modern: 8.6 }, selector: '.lt-sender-title' },
  { key: 'sender_contacts', min: 7, max: 11, defaults: { classic: 8.6, modern: 8.6 }, selector: '.lt-sender .doc-contacts' },
  { key: 'recipient', min: 8, max: 12, defaults: { classic: 9.5, modern: 9.5 }, selector: '.lt-recipient' },
  { key: 'date', min: 8, max: 12, defaults: { classic: 9.5, modern: 9.5 }, selector: '.lt-date' },
  { key: 'subject', min: 9, max: 14, defaults: { classic: 10, modern: 10 }, selector: '.lt-subject' },
  { key: 'body', min: 9, max: 13, defaults: { classic: 10, modern: 10 }, selector: '.lt-greeting, .lt-paragraph' },
  { key: 'closing', min: 9, max: 13, defaults: { classic: 10, modern: 10 }, selector: '.lt-closing' },
  { key: 'signature', min: 9, max: 18, defaults: { classic: 12, modern: 11, editorial: 11, banner: 11, timeline: 11, contrast: 11, ledger: 11, compact: 11 }, selector: '.lt-signature' },
];

const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
const isObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);

export function font(key) {
  return FONTS.find((f) => f.key === key) || null;
}

// The parts of a kind of document ('resume' when left out), in the Typography tab's order.
export function partsFor(kind) {
  return kind === 'letter' ? LETTER_PARTS : PARTS;
}

export function part(key, kind) {
  return partsFor(kind).find((p) => p.key === key) || null;
}

export function sizes(partKey, kind) {
  const p = part(partKey, kind);
  const out = [];
  if (!p) return out;
  for (let n = p.min; n <= p.max + 1e-9; n += SIZE_STEP) out.push(Math.round(n * 2) / 2);
  return out;
}

export function sizeOk(partKey, size, kind) {
  const p = part(partKey, kind);
  return Boolean(p) && typeof size === 'number' && isFinite(size) && size >= p.min && size <= p.max && Number.isInteger(size * 2);
}

// Is one field of a part's setting usable? (content.py's rules.)
export function fieldOk(partKey, field, value, kind) {
  if (field === 'family') return typeof value === 'string' && Boolean(font(value));
  if (field === 'size') return sizeOk(partKey, value, kind);
  if (field === 'weight') return WEIGHTS.includes(value);
  return false;
}

// The problems content.validate would report for `style` (the browser mock's check).
export function styleErrors(style, kind) {
  if (style === undefined) return [];
  if (!isObject(style)) return ['style: must be an object'];
  const errors = Object.keys(style).filter((k) => k !== 'fonts').map((k) => `style: unknown key '${k}'`);
  if (!own(style, 'fonts')) return errors;
  if (!isObject(style.fonts)) return errors.concat('style.fonts: must be an object');
  for (const [key, setting] of Object.entries(style.fonts)) {
    const path = `style.fonts.${key}`;
    if (!part(key, kind)) errors.push(`${path}: unknown part`);
    else if (!isObject(setting)) errors.push(`${path}: must be an object`);
    else {
      for (const [field, value] of Object.entries(setting)) {
        if (!FONT_FIELDS.includes(field)) errors.push(`${path}: unknown key '${field}'`);
        else if (!fieldOk(key, field, value, kind)) errors.push(`${path}.${field}: not usable`);
      }
    }
  }
  return errors;
}

// The overrides of one part ({} when none).
export function settingOf(content, partKey) {
  const fonts = content && isObject(content.style) && isObject(content.style.fonts) ? content.style.fonts : {};
  return isObject(fonts[partKey]) ? fonts[partKey] : {};
}

export const cssPart = (partKey) => partKey.replace(/_/g, '-');

// Puts the document's overrides on the sheet as custom properties (and takes away the ones
// it no longer has). Only usable values are set.
export function applyStyle(sheet, content) {
  const kind = content && content.kind === 'letter' ? 'letter' : 'resume';
  for (const p of partsFor(kind)) {
    const setting = settingOf(content, p.key);
    const name = cssPart(p.key);
    const values = {
      font: fieldOk(p.key, 'family', setting.family, kind) ? font(setting.family).stack : '',
      size: fieldOk(p.key, 'size', setting.size, kind) ? `${setting.size}pt` : '',
      weight: fieldOk(p.key, 'weight', setting.weight, kind) ? String(setting.weight) : '',
    };
    for (const [kind, value] of Object.entries(values)) {
      if (value) sheet.style.setProperty(`--doc-${kind}-${name}`, value);
      else sheet.style.removeProperty(`--doc-${kind}-${name}`);
    }
  }
}
