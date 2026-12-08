// Résumé content + template -> DOM. Used by the editor (on screen) and by print.html (PDF).
// A cover letter (content.kind === 'letter') is drawn by render_letter.js: renderDocument,
// renderBlock, updateBlock and fieldNodes hand it over, and layoutPages and fitToWidth work
// on its sheet unchanged.
//
// renderDocument(content, templateKey, opts) -> the sheet element (div.doc-sheet).
//   opts: {editable, showHidden, photoUrl, photoSlot}
//   - editable: every field of the section type is shown, empty ones with a placeholder
//     (data-placeholder, drawn by doc.css); links are not made live (no <a> outside rich text).
//   - showHidden: hidden sections and entries are rendered, dimmed (class is-hidden);
//     otherwise they are left out.
//   When reading (not editable), an entry with no text at all and a section with no entry
//   left to show are left out too (no title over nothing).
//   - photoUrl: a data:image/png or data:image/jpeg URL (from Api.document_photo), shown when
//     header.photo is set and header.photo_visible is not false. Anything else is ignored.
//   - photoSlot: with editable, a résumé without a photo shows an empty slot where the
//     template puts the photo (div.doc-photo-slot[data-photo-slot], the editor's "Add photo").
//     It takes no room (doc.css), so the page breaks are those of the printed page.
// Every text field carries data-path (ids, never indexes; tags use their index:
// "sections.s4.entries.e7.tags.0") and data-field (the content key: name, title, label,
// organisation, place, start, end, link, text, or "tag"). Fields with inline formatting
// (entry text, bullets) also carry data-rich; read them back with inline.fromNode.
// Sections, entries, bullets and contacts carry data-id; so do the blocks "header" and
// "contacts" (in Classic the contacts sit inside the header).
//
// renderBlock(content, templateKey, opts, blockId) -> the element to put in place of
//   sheet.querySelector('[data-id="<blockId>"]'), for a section id, "header" or "contacts";
//   null when the block is not shown (a hidden section without showHidden) or unknown.
//
// fieldNodes(fieldElement, text) -> the nodes inside one field drawn from its stored text.
// updateBlock(sheet, content, templateKey, opts, blockId) -> the block re-rendered in place
//   (see the function: replaces, places, moves or removes one section, or the header).
//
// layoutPages(sheet) -> {pages}: the sheet must be in the page. Moves each unbreakable block
//   (.doc-keep: the header; an entry's lead, that is its heading lines with its paragraph
//   and, without one or when it is short, its first bullet, plus the section title for a
//   section's first entry; each other bullet; a whole compact entry) that would cross a page
//   edge to the next page, as the printed PDF does, sizes the sheet to whole A4 pages and
//   draws the page-break guides. A page may break between an entry's bullets. A tall block
//   that would leave much of a page empty breaks between two lines of its paragraph instead
//   (.doc-flowing, .doc-cut: see findCut). Call it after rendering and after edits
//   (debounced); it starts over each time.
// The sheet carries the document's typography (content.style) as custom properties
//   (typography.applyStyle); updateBlock leaves them, so call applyStyle after a font change.
// fitToWidth(sheet, containerWidth) -> scale: draws the sheet at the largest scale <= 1 that
//   fits the width (CSS transform) and makes its layout box follow, so the parent's height
//   is the drawn height.

import { h } from '../dom.js';
import { t } from '../i18n.js';
import * as inline from './inline.js';
import * as templates from './templates.js';
import { applyStyle } from './typography.js';
import { renderLetter, renderLetterBlock, updateLetterBlock } from './render_letter.js'; // cover letters

// The printed page: A4 with these top and bottom margins on every page (the @page rule in
// doc.css says the same). Left and right margins are padding inside the sheet.
export const PAGE = { widthMm: 210, heightMm: 297, marginTopMm: 12, marginBottomMm: 12 };

const PX_PER_MM = 96 / 25.4;
// WebKit prints 841 of the 841.89 points of an A4 page: a page holds 0.31 mm less than its
// nominal size, so a block must end this far above the bottom margin to stay.
const SLACK_MM = 0.4;
const PHOTO_URL = /^data:image\/(png|jpeg);base64,[A-Za-z0-9+/]+=*$/;

// ---------------------------------------------------------------------------
// Fields

// (field, link and nameField are shared with render_letter.js.)
export function field(tag, className, path, key, value, ctx, placeholderKey, rich = false) {
  const text = typeof value === 'string' ? value : '';
  if (!text && !ctx.editable) return null;
  const el = document.createElement(tag);
  el.className = className;
  el.dataset.path = path;
  el.dataset.field = key;
  if (rich) {
    el.dataset.rich = '';
    for (const node of inline.toNodes(text)) el.appendChild(node);
  } else {
    el.textContent = text;
  }
  if (ctx.editable && placeholderKey && known(placeholderKey)) el.dataset.placeholder = t(placeholderKey);
  return el;
}

// Interface strings are not loaded on every page (print.html has none): show no word then.
function known(key) {
  return t(key) !== key;
}

export function link(url, ...children) {
  return h('a', { href: url, rel: 'noopener noreferrer' }, ...children);
}

// The whole name in one field; the last word is the surname (shown bold by the templates).
// path: "header.name" (a résumé) or "sender.name" (a letter).
export function nameField(name, ctx, path = 'header.name') {
  const el = field('h1', 'doc-name', path, 'name', name, ctx, 'doc.field.name');
  if (!el || !name) return el;
  const match = /^([\s\S]*\s)(\S+)$/.exec(name);
  el.textContent = '';
  if (match) el.append(h('span', { class: 'doc-given', text: match[1] }), h('span', { class: 'doc-surname', text: match[2] }));
  else el.append(h('span', { class: 'doc-surname', text: name }));
  return el;
}

// The photo where the template puts it; none when header.photo_visible is false (the photo is
// kept, off the page; with no photo the field means nothing and the slot shows). With no photo, an editable sheet asked for a photoSlot gets an empty
// slot there instead: out of the flow (doc.css), so it never moves a page break, and never
// printed.
function photo(content, ctx) {
  const header = content.header;
  if (header.photo && header.photo_visible === false) return null; // (without a photo it means nothing)
  if (header.photo && typeof ctx.photoUrl === 'string' && PHOTO_URL.test(ctx.photoUrl)) {
    return h('div', { class: 'doc-photo-frame' }, h('img', { class: 'doc-photo', src: ctx.photoUrl, alt: '' }));
  }
  if (header.photo || !ctx.editable || !ctx.photoSlot) return null;
  const label = known('doc.photo_slot') ? t('doc.photo_slot') : '';
  return h('div', { class: 'doc-photo-slot-box', contenteditable: 'false' },
    h('div', {
      class: 'doc-photo-frame doc-photo-slot', 'data-photo-slot': '', role: 'button', tabindex: '0',
      'aria-label': label || null, title: label || null,
    }, h('span', { class: 'doc-photo-slot-label', 'aria-hidden': 'true', text: label })));
}

function contactItem(contact, ctx) {
  const value = field('span', 'doc-contact-value', `header.contacts.${contact.id}.label`, 'label', contact.label, ctx, 'doc.field.contact');
  if (!value) return null;
  if (!ctx.editable && inline.isSafeUrl(contact.url)) {
    const text = value.textContent;
    value.textContent = '';
    value.appendChild(link(contact.url, text));
  }
  const word = templates.docWord(contact.type, ctx.language);
  return h(
    'li',
    { class: 'doc-contact', 'data-id': contact.id, 'data-type': contact.type },
    word ? h('span', { class: 'doc-contact-label', text: word }) : null,
    value
  );
}

function contactsBlock(content, ctx) {
  const items = content.header.contacts.map((c) => contactItem(c, ctx)).filter(Boolean);
  const list = h('ul', { class: 'doc-contacts' }, items);
  if (ctx.tpl.layout === 'sidebar') {
    const word = templates.docWord('contact', ctx.language);
    return h(
      'div',
      { class: 'doc-side-head doc-keep', 'data-id': 'contacts' },
      photo(content, ctx),
      items.length ? h('h2', { class: 'doc-section-title doc-fixed-title', text: word }) : null,
      list
    );
  }
  list.dataset.id = 'contacts';
  return list;
}

function headerBlock(content, ctx) {
  const header = content.header;
  const identity = [
    nameField(header.name, ctx),
    field('p', 'doc-headline', 'header.title', 'title', header.title, ctx, 'doc.field.headline'),
  ];
  if (ctx.tpl.layout === 'sidebar') {
    return h('header', { class: 'doc-header doc-keep', 'data-id': 'header' }, identity);
  }
  return h(
    'header',
    { class: 'doc-header doc-keep', 'data-id': 'header' },
    h('div', { class: 'doc-identity' }, identity, contactsBlock(content, ctx)),
    photo(content, ctx)
  );
}

// ---------------------------------------------------------------------------
// Entries and sections

function dates(entry, base, show, ctx) {
  const start = show('start') ? field('span', 'doc-date', `${base}.start`, 'start', entry.start, ctx, 'doc.field.start') : null;
  const end = show('end') ? field('span', 'doc-date', `${base}.end`, 'end', entry.end, ctx, 'doc.field.end') : null;
  if (!start && !end) return null;
  const sep = start && end ? h('span', { class: 'doc-date-sep', 'aria-hidden': 'true', text: ' – ' }) : null;
  return h('span', { class: 'doc-dates' }, start, sep, end);
}

function entryHead(entry, base, show, ctx) {
  const title = show('title') ? field('span', 'doc-entry-title', `${base}.title`, 'title', entry.title, ctx, 'doc.field.title') : null;
  const org = show('organisation') ? field('span', 'doc-entry-org', `${base}.organisation`, 'organisation', entry.organisation, ctx, 'doc.field.organisation') : null;
  const place = show('place') ? field('span', 'doc-entry-place', `${base}.place`, 'place', entry.place, ctx, 'doc.field.place') : null;
  const when = dates(entry, base, show, ctx);
  if (!ctx.editable && inline.isSafeUrl(entry.link)) {
    const target = org || title;
    if (target) {
      const text = target.textContent;
      target.textContent = '';
      target.appendChild(link(entry.link, text));
    }
  }
  const left = [title, org].filter(Boolean);
  const right = [when, place].filter(Boolean);
  const rows = [];
  for (let i = 0; i < Math.max(left.length, right.length); i += 1) {
    rows.push(h('div', { class: 'doc-entry-row' }, h('div', { class: 'doc-entry-left' }, left[i] || null), right[i] ? h('div', { class: 'doc-entry-right' }, right[i]) : null));
  }
  return rows.length ? h('div', { class: 'doc-entry-head' }, rows) : null;
}

// A space between tags: a place to wrap the line, and words apart in the PDF's text.
function tagList(entry, base, ctx) {
  const items = entry.tags.map((tag, i) => field('li', 'doc-tag', `${base}.tags.${i}`, 'tag', tag, ctx, 'doc.field.tag')).filter(Boolean);
  if (!items.length) return null;
  const list = h('ul', { class: 'doc-tags' });
  items.forEach((item, i) => list.append(...(i ? [' ', item] : [item])));
  return list;
}

// An empty bullet is left out when reading (no stray dot) and kept, with a placeholder, when editing.
// A bullet never breaks across pages.
function bulletItems(entry, base, ctx) {
  return entry.bullets
    .map((bullet) => {
      const li = field('li', 'doc-bullet doc-keep', `${base}.bullets.${bullet.id}.text`, 'text', bullet.text, ctx, 'doc.field.bullet', true);
      if (li) li.dataset.id = bullet.id;
      return li;
    })
    .filter(Boolean);
}

function bulletList(items, className = 'doc-bullets') {
  return items.length ? h('ul', { class: className }, items) : null;
}

// A compact entry is drawn as a label column and a value column only when it has both and
// the label is short; otherwise one class says how its parts take the whole width (doc.css):
// is-untitled (no label: the values span the line, also in the editor, which hides the empty
// label field), is-bare (a label and nothing else), is-long-label (the label on its own line,
// the values under it), is-labelled (the two columns).
export const LONG_LABEL = 28; // characters: a longer label wraps badly in the label column

export function compactShape(entry) {
  const hasValue = Boolean(entry.text) || entry.tags.some(Boolean) || entry.bullets.some((b) => Boolean(b.text));
  if (!entry.title) return 'is-untitled';
  if (!hasValue) return 'is-bare';
  return Array.from(entry.title).length > LONG_LABEL ? 'is-long-label' : 'is-labelled';
}

// "Label: values" -> [label, separator, values], split on the first ": " only, when the label
// fits a label column (LONG_LABEL); null otherwise.

export function splitLabel(title) {
  const at = typeof title === 'string' ? title.indexOf(': ') : -1;
  if (at < 0) return null;
  const label = title.slice(0, at).replace(/\s+$/, '');
  const value = title.slice(at + 2).replace(/^\s+/, '');
  if (!label || !value || Array.from(label).length > LONG_LABEL) return null;
  return [label, title.slice(label.length, title.length - value.length), value];
}

// An entry paragraph of at most this many characters is a line or two: its first bullet
// stays with it (a heading and a subtitle never end a page alone).
export const SHORT_TEXT = 160;

// An entry with no text at all: left out when reading (kept, with placeholders, when editing).
function isBlank(entry) {
  return !['title', 'organisation', 'place', 'start', 'end', 'link', 'text'].some((key) => entry[key])
    && !entry.tags.some(Boolean) && !entry.bullets.some((b) => Boolean(b.text));
}

function renderEntry(section, entry, ctx) {
  if (!entry.visible && !ctx.showHidden) return null;
  if (!ctx.editable && isBlank(entry)) return null;
  const fields = templates.entryFields(section.type);
  const base = `sections.${section.id}.entries.${entry.id}`;
  const has = (key) => (Array.isArray(entry[key]) ? entry[key].length > 0 : Boolean(entry[key]));
  const show = (key) => has(key) || (ctx.editable && fields.includes(key));
  const compact = templates.COMPACT_TYPES.includes(section.type);
  // A compact entry is one unbreakable line; a longer one may break between its bullets.
  const el = h('article', {
    class: `doc-entry${compact ? ' doc-keep doc-compact' : ''}${entry.visible ? '' : ' is-hidden'}`,
    'data-id': entry.id,
  });
  const text = show('text') ? field(compact ? 'span' : 'div', 'doc-entry-text', `${base}.text`, 'text', entry.text, ctx, 'doc.field.text', true) : null;
  if (compact) {
    const title = show('title') ? field('span', 'doc-entry-title', `${base}.title`, 'title', entry.title, ctx, 'doc.field.title') : null;
    const shape = compactShape(entry);
    const split = shape === 'is-bare' && !ctx.editable ? splitLabel(entry.title) : null;
    if (split && title) {
      // "Languages: French, English" typed in the label: printed as a label (with its colon,
      // so the PDF's text still reads "Languages: French, English") and its values; the
      // field keeps its whole text.
      title.textContent = '';
      title.append(
        h('span', { class: 'doc-split-label' }, split[0], h('span', { class: 'doc-split-sep', text: split[1] })),
        h('span', { class: 'doc-split-value', text: split[2] })
      );
    }
    el.classList.add(split ? 'is-split' : shape);
    el.append(...[title, text, tagList(entry, base, ctx), bulletList(bulletItems(entry, base, ctx))].filter(Boolean));
    return el;
  }
  const linkField = ctx.editable && show('link') ? field('div', 'doc-entry-link', `${base}.link`, 'link', entry.link, ctx, 'doc.field.link') : null;
  // The lead never breaks: the heading lines travel with the paragraph and, without one or
  // when it is only a line or two (SHORT_TEXT), with the first bullet. The other bullets
  // follow, each its own unit. (An empty paragraph shown only for editing does not count, so
  // the page breaks match the printed ones.)
  const bullets = bulletItems(entry, base, ctx);
  const first = entry.text.length > SHORT_TEXT ? [] : bullets.splice(0, 1);
  const lead = h(
    'div',
    { class: 'doc-entry-lead doc-keep' },
    [entryHead(entry, base, show, ctx), linkField, text, tagList(entry, base, ctx), bulletList(first)].filter(Boolean)
  );
  el.append(...[lead, bulletList(bullets, first.length ? 'doc-bullets doc-bullets-more' : 'doc-bullets')].filter(Boolean));
  return el;
}

function renderSection(section, ctx) {
  if (!section.visible && !ctx.showHidden) return null;
  const el = h('section', {
    class: `doc-section${section.visible ? '' : ' is-hidden'}`,
    'data-id': section.id,
    'data-type': section.type,
  });
  const title = field('h2', 'doc-section-title', `sections.${section.id}.title`, 'title', section.title, ctx, 'doc.field.section_title');
  const entries = section.entries.map((entry) => renderEntry(section, entry, ctx)).filter(Boolean);
  if (!entries.length && !ctx.editable) return null; // a title over nothing is not printed
  // The title travels with the first entry, never alone at the bottom of a page: inside the
  // entry's lead, or with the whole entry when it is compact (or when there is none). A hidden
  // first entry (drawn dimmed in the editor) takes the wrapper too, so the title is not dimmed.
  const first = entries.length && !entries[0].classList.contains('is-hidden') ? entries[0] : null;
  const lead = first ? first.querySelector('.doc-entry-lead') : null;
  if (lead) {
    if (title) {
      lead.prepend(title);
      lead.classList.add('doc-section-start');
    }
    el.append(...entries);
  } else {
    el.append(h('div', { class: 'doc-section-start doc-keep' }, title, entries.shift() || null), ...entries);
  }
  return el;
}

// ---------------------------------------------------------------------------
// Document

function context(content, templateKey, opts) {
  const o = opts || {};
  return {
    tpl: templates.get(templateKey),
    editable: Boolean(o.editable),
    showHidden: Boolean(o.showHidden),
    photoUrl: o.photoUrl,
    photoSlot: Boolean(o.photoSlot),
    language: content && content.language === 'fr' ? 'fr' : 'en',
  };
}

function isSide(ctx, section) {
  return ctx.tpl.layout === 'sidebar' && (ctx.tpl.sideTypes || []).includes(section.type);
}

const isLetter = (content) => Boolean(content) && content.kind === 'letter';

export function renderDocument(content, templateKey, opts) {
  const ctx = context(content, templateKey, opts);
  if (isLetter(content)) return renderLetter(content, ctx); // a cover letter: render_letter.js
  const sheet = h('div', {
    class: `doc-sheet doc-tpl-${ctx.tpl.key}${ctx.editable ? ' is-editable' : ''}`,
    'data-template': ctx.tpl.key,
    lang: ctx.language,
  });
  applyStyle(sheet, content); // the document's fonts per part (custom properties, doc.css)
  const sections = content.sections.map((s) => [s, renderSection(s, ctx)]).filter(([, el]) => el);
  if (ctx.tpl.layout === 'sidebar') {
    const side = h('aside', { class: 'doc-side doc-flow' }, contactsBlock(content, ctx));
    const main = h('div', { class: 'doc-main doc-flow' }, headerBlock(content, ctx));
    for (const [section, el] of sections) (isSide(ctx, section) ? side : main).appendChild(el);
    sheet.appendChild(h('div', { class: 'doc-columns' }, side, main));
  } else {
    sheet.appendChild(h('div', { class: 'doc-body doc-flow' }, headerBlock(content, ctx), sections.map(([, el]) => el)));
  }
  // A click on a link never takes the app window away (the PDF keeps its links).
  sheet.addEventListener('click', (event) => {
    if (event.target instanceof Element && event.target.closest('a')) event.preventDefault();
  });
  return sheet;
}

export function renderBlock(content, templateKey, opts, blockId) {
  const ctx = context(content, templateKey, opts);
  if (isLetter(content)) return renderLetterBlock(content, ctx, blockId);
  if (blockId === 'header') return headerBlock(content, ctx);
  if (blockId === 'contacts') return contactsBlock(content, ctx);
  const section = content.sections.find((s) => s.id === blockId);
  return section ? renderSection(section, ctx) : null;
}

// The nodes of one text field drawn from its stored text, as renderDocument draws them (the
// editor tidies a field this way when it is left, or puts it back after a refused edit).
export function fieldNodes(el, value) {
  const text = typeof value === 'string' ? value : '';
  if (!text) return [];
  if (el.dataset.path === 'header.name' || el.dataset.path === 'sender.name') return Array.from(nameField(text, { editable: false }).childNodes);
  if ('rich' in el.dataset) return inline.toNodes(text);
  return [document.createTextNode(text)];
}

// Puts the current rendering of one block into a sheet made by renderDocument, without
// touching the other blocks (the editor's cheap update after one change):
// - "header" / "contacts": replaced in place.
// - a section id: replaced, or placed in its column (Modern: side or main) before the next
//   section of that column in content order (a new or moved section), or removed (a deleted
//   section, or a hidden one without showHidden).
// Returns the block's new element, or null when it is not shown.
export function updateBlock(sheet, content, templateKey, opts, blockId) {
  if (isLetter(content)) return updateLetterBlock(sheet, content, context(content, templateKey, opts), blockId);
  const old = sheet.querySelector(`[data-id="${blockId}"]`);
  const el = renderBlock(content, templateKey, opts, blockId);
  if (blockId === 'header' || blockId === 'contacts') {
    if (old && el) old.replaceWith(el);
    return el && el.isConnected ? el : null;
  }
  if (old) old.remove();
  if (!el) return null;
  const ctx = context(content, templateKey, opts);
  const index = content.sections.findIndex((s) => s.id === blockId);
  const side = isSide(ctx, content.sections[index]);
  const flow = sheet.querySelector(ctx.tpl.layout === 'sidebar' ? (side ? '.doc-side' : '.doc-main') : '.doc-body');
  let before = null;
  for (const next of content.sections.slice(index + 1)) {
    if (isSide(ctx, next) !== side) continue;
    const found = flow.querySelector(`[data-id="${next.id}"]`);
    if (found) {
      before = found;
      break;
    }
  }
  if (before) before.parentNode.insertBefore(el, before);
  else flow.appendChild(el);
  return el;
}

// ---------------------------------------------------------------------------
// Pages on screen

function scaleOf(sheet) {
  const scale = Number(sheet.dataset.scale);
  return scale > 0 && scale <= 1 ? scale : 1;
}

function keepAncestor(el, stop) {
  for (let node = el.parentElement; node && node !== stop; node = node.parentElement) {
    if (node.classList.contains('doc-keep')) return node;
  }
  return null;
}

function applyScaleMargins(sheet) {
  const scale = scaleOf(sheet);
  sheet.style.marginRight = scale < 1 ? `${-(1 - scale) * sheet.offsetWidth}px` : '';
  sheet.style.marginBottom = scale < 1 ? `${-(1 - scale) * sheet.offsetHeight}px` : '';
}

// The pages a column fills when it ends at `bottom` (from the first page's top margin). A
// column whose box reaches into a page's bottom margin spills onto the next page in print,
// even when that is only padding, so that page counts too.
function pagesFilled(bottom, stride, usable) {
  const page = Math.floor(Math.max(0, bottom) / stride);
  return bottom - page * stride > usable + 1 ? page + 2 : page + 1;
}

// A tall unit near a page end is not moved whole when that would leave much of the page
// empty: it breaks between two lines of its paragraph (.doc-entry-text) or two rows of its
// tags (.doc-tags) instead, keeping at least MIN_LINES lines on each side (the heading and
// section title stay with the first ones).
const FLOW_MIN_HEIGHT_MM = 30; // shorter units are always moved whole
const FLOW_MIN_ROOM_MM = 25; // moving the unit would leave at least this much empty
const MIN_LINES = 2; // the print rule (orphans and widows, doc.css) says the same
// WebKit's print keeps a last line whose box ends within the page's whole 273 mm of content,
// a little past `usable` (measured over 260 printed cuts in all templates: line boxes ending
// at up to 273.04 mm always stayed, from 273.2 mm some went over; between, print's own line
// wrapping decides, one line either way).
const LINE_FIT_MM = 0.45;

// The lines of a field: [top, bottom] of each line BOX (not of its glyphs) in unscaled px from
// `origin`. Glyphs sit in the middle of their line box, so two lines meet halfway between the
// glyphs of one and those of the next; the first and last lines get the same half-leading.
function lineBoxes(el, origin, scale) {
  const range = document.createRange();
  range.selectNodeContents(el);
  const glyphs = [];
  for (const r of range.getClientRects()) {
    if (!r.width || !r.height) continue;
    const top = (r.top - origin) / scale;
    const bottom = (r.bottom - origin) / scale;
    const line = glyphs.find((l) => Math.abs(l[0] - top) < 2);
    if (line) line[1] = Math.max(line[1], bottom);
    else glyphs.push([top, bottom]);
  }
  glyphs.sort((a, b) => a[0] - b[0]);
  const lead = glyphs.length > 1 ? Math.max(0, (glyphs[1][0] - glyphs[0][1]) / 2) : 0;
  return glyphs.map(([top, bottom], i) => [
    i ? (glyphs[i - 1][1] + top) / 2 : top - lead,
    i < glyphs.length - 1 ? (bottom + glyphs[i + 1][0]) / 2 : bottom + lead,
  ]);
}

// Where a unit that crosses the end of the page (`limit`) may break: the paragraph and the
// first line that goes to the next page, or null when it must move whole. A line stays when
// its whole box fits. On screen (doc.css .doc-cut) the float's shape starts at the middle of
// that line: WebKit checks a line against a float with the block's line height, which can
// reach a little past the line's own box, so starting at its top would catch the line above
// too. The line is pushed to the end of the shape: the next page's first line.
function findCut(unit, limit, shift, origin, scale) {
  for (const el of unit.querySelectorAll('.doc-entry-text, .doc-tags')) {
    const lines = lineBoxes(el, origin, scale).map(([a, b]) => [a + shift, b + shift]);
    const over = lines.findIndex(([, bottom]) => bottom > limit + LINE_FIT_MM * PX_PER_MM);
    if (over < 0) continue; // this paragraph ends on the page
    // As print does (widows): the last lines go over together, taking one more if needed.
    const index = Math.min(over, lines.length - MIN_LINES);
    if (index < MIN_LINES) return null;
    const fieldTop = (el.getBoundingClientRect().top - origin) / scale + shift;
    const middle = (lines[index][0] + lines[index][1]) / 2;
    return { el, at: middle - fieldTop, shapeTop: middle, lineTop: lines[index][0] };
  }
  return null;
}

function clearCuts(sheet) {
  for (const el of sheet.querySelectorAll('.doc-cut')) {
    el.classList.remove('doc-cut');
    el.style.removeProperty('--doc-cut-at');
    el.style.removeProperty('--doc-cut-gap');
  }
  for (const el of sheet.querySelectorAll('.doc-flowing')) el.classList.remove('doc-flowing');
}

export function layoutPages(sheet, paper = PAGE) {
  for (const el of sheet.querySelectorAll('[data-pushed]')) {
    el.style.marginTop = '';
    delete el.dataset.pushed;
  }
  clearCuts(sheet);
  for (const guide of sheet.querySelectorAll('.doc-page-guide')) guide.remove();
  sheet.style.setProperty('--doc-pages', '1');

  const scale = scaleOf(sheet);
  const stride = paper.heightMm * PX_PER_MM;
  const usable = (paper.heightMm - paper.marginTopMm - paper.marginBottomMm - SLACK_MM) * PX_PER_MM;
  const origin = sheet.getBoundingClientRect().top + paper.marginTopMm * PX_PER_MM * scale;
  const box = new Map();
  for (const el of sheet.querySelectorAll('.doc-keep')) {
    const r = el.getBoundingClientRect();
    box.set(el, { top: (r.top - origin) / scale, height: r.height / scale });
  }

  const pushes = [];
  const cuts = [];
  let pages = 1;
  for (const flow of sheet.querySelectorAll('.doc-flow')) {
    let shift = 0;
    const place = (units) => {
      for (const unit of units) {
        const { top: measured, height } = box.get(unit);
        const top = measured + shift;
        const page = Math.floor(top / stride);
        const limit = page * stride + usable;
        if (top + height > limit) {
          // A unit taller than a page always breaks somewhere: between its lines, or else
          // between the units inside it.
          const cut = height > usable || (height > FLOW_MIN_HEIGHT_MM * PX_PER_MM && limit - top > FLOW_MIN_ROOM_MM * PX_PER_MM)
            ? findCut(unit, limit, shift, origin, scale)
            : null;
          if (cut) {
            // The shape ends at the next page; everything below moves as far as the line does.
            cuts.push([unit, cut.el, cut.at, (page + 1) * stride - cut.shapeTop]);
            shift += (page + 1) * stride - cut.lineTop;
            continue;
          }
          if (height > usable) {
            place(Array.from(unit.querySelectorAll('.doc-keep')).filter((el) => keepAncestor(el, flow) === unit));
            continue;
          }
          const push = (page + 1) * stride - top;
          pushes.push([unit, push]);
          shift += push;
        }
      }
    };
    place(Array.from(flow.querySelectorAll('.doc-keep')).filter((el) => !keepAncestor(el, flow)));
    const r = flow.getBoundingClientRect();
    pages = Math.max(pages, pagesFilled((r.bottom - origin) / scale + shift, stride, usable));
  }
  for (const [unit, push] of pushes) {
    unit.style.marginTop = `${push}px`;
    unit.dataset.pushed = '';
  }
  // A cut unit may break in print; on screen its paragraph skips the page edge (doc.css).
  for (const [unit, el, at, gap] of cuts) {
    for (let node = el; node && node !== unit.parentElement; node = node.parentElement) {
      if (node.classList.contains('doc-keep')) node.classList.add('doc-flowing');
    }
    el.classList.add('doc-cut');
    el.style.setProperty('--doc-cut-at', `${at}px`);
    el.style.setProperty('--doc-cut-gap', `${gap}px`);
  }

  sheet.style.setProperty('--doc-pages', String(pages));
  for (let n = 1; n < pages; n += 1) {
    const guide = h(
      'div',
      { class: 'doc-page-guide', 'aria-hidden': 'true', contenteditable: 'false' },
      known('doc.page') ? h('span', { class: 'doc-page-label', text: t('doc.page', { n: n + 1 }) }) : null
    );
    guide.style.top = `${n * stride}px`;
    sheet.appendChild(guide);
  }
  applyScaleMargins(sheet);
  return { pages };
}

export function fitToWidth(sheet, containerWidth) {
  const natural = sheet.offsetWidth;
  const scale = natural > 0 && containerWidth > 0 ? Math.min(1, containerWidth / natural) : 1;
  sheet.dataset.scale = String(scale);
  sheet.style.transform = scale < 1 ? `scale(${scale})` : '';
  applyScaleMargins(sheet);
  return scale;
}
