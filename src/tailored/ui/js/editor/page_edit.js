// Text edited in place on the page: every field of the sheet is its own editable element.
//
// prepareFields(root): makes the fields of a freshly rendered sheet or block editable (plain
//   fields "plaintext-only", formatted ones "true"), labels them for assistive tech, adds the
//   "+" chip to keyword lists, and marks which entries have content (an empty field of an
//   entry with content is hidden until the entry is being edited: see editor.css).
// attachEditing(element, ctx) -> {format(kind), link(href, saved), savedSelection(), detach()}
//   Typing applies setText (source "page": the page is already right, nothing is re-rendered).
//   Keys: Enter in a bullet splits it (at the end: a new empty bullet below), in a keyword
//   starts the next keyword, in the free-text fields (an entry's text, the summary) is a new
//   line, anywhere else leaves the field, like Escape. Backspace in an empty bullet or keyword
//   removes it. In a cover letter, a paragraph and a line of the address act like a bullet:
//   Enter splits it into two, Backspace in an empty one removes it (never the last paragraph). Command+B / Command+I in a formatted field. Paste and drop insert plain text.
//   ctx: {state, focusPath(path, where), notice(key, vars), layoutSoon(), undo(), redo(),
//         onSelectionBar(info | null)}
// pastedText(dataTransfer, multiline) -> the plain text a paste or a drop inserts.

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';
import * as inline from '../doc/inline.js';
import { fieldNodes } from '../doc/render.js';
import * as templates from '../doc/templates.js';
import * as rich from './rich_text.js';
import { valueAt } from './state.js';

// The parts of the page that become "being edited" together (outermost to innermost).
const SCOPES = '.doc-header, [data-id="contacts"], .doc-section, .doc-entry';

export function isRich(el) {
  return 'rich' in el.dataset;
}

// bullet | tag | multiline (an entry's text: summary and free text) | line, and in a cover
// letter: paragraph | address (a line of the recipient's address)
export function fieldKind(el) {
  if (/^paragraphs\.[^.]+\.text$/.test(el.dataset.path || '')) return 'paragraph';
  if (/^recipient\.lines\.[^.]+\.text$/.test(el.dataset.path || '')) return 'address';
  if (/\.bullets\.[^.]+\.text$/.test(el.dataset.path || '')) return 'bullet';
  if (el.dataset.field === 'tag') return 'tag';
  if (el.dataset.field === 'text') return 'multiline';
  return 'line';
}

// A browser shows a typed space that would otherwise collapse (at the start or the end of a
// line, or next to another space) as a no-break space (U+00A0): that one is a plain space. A
// no-break space between two characters ("Objet :", "12 000") was typed or stored as
// one and stays, as does every narrow no-break space (U+202F), which a browser never adds.
export function browserSpaces(text) {
  return text.replace(/ /g, (nbsp, at, all) => {
    const loose = (ch) => ch === undefined || ch === ' ' || ch === ' ' || ch === '\n';
    return loose(all[at - 1]) || loose(all[at + 1]) ? ' ' : nbsp;
  });
}

export function readField(el) {
  let text = isRich(el) ? inline.fromNode(el) : el.textContent;
  // A browser keeps a <br> at the end of an edited line so the caret has a place to be.
  if (el.lastChild && el.lastChild.nodeName === 'BR' && text.endsWith('\n')) text = text.slice(0, -1);
  text = browserSpaces(text);
  return keepsBreaks(el) ? text : text.replace(/\n/g, ' ');
}

// Fields whose line breaks are kept: free text, and a letter's paragraph (Shift+Return).
function keepsBreaks(el) {
  const kind = fieldKind(el);
  return kind === 'multiline' || kind === 'paragraph';
}

export function pastedText(data, multiline) {
  if (!data) return '';
  let text = data.getData('text/plain') || '';
  if (!text) {
    const markup = data.getData('text/html');
    if (markup) {
      // An inert document: nothing in it runs or loads; only its text is kept.
      const parsed = new DOMParser().parseFromString(markup, 'text/html');
      for (const node of parsed.querySelectorAll('script, style, template, noscript')) node.remove();
      text = parsed.body ? parsed.body.textContent || '' : '';
    }
  }
  text = text.replace(/\r\n?/g, '\n').replace(/[\t ]/g, ' ');
  if (!multiline) text = text.replace(/\s*\n\s*/g, ' ').replace(/ {2,}/g, ' ').trim();
  return text;
}

function parsePath(path) {
  const p = path.split('.');
  return { sectionId: p[1], entryId: p[3], id: p[5], index: p[4] === 'tags' ? Number(p[5]) : null };
}

const bulletPath = (sid, eid, bid) => `sections.${sid}.entries.${eid}.bullets.${bid}.text`;
const tagPath = (sid, eid, i) => `sections.${sid}.entries.${eid}.tags.${i}`;

// ---------------------------------------------------------------------------
// Preparing rendered fields

function fieldLabel(el) {
  return el.dataset.placeholder || t(`doc.field.${el.dataset.field === 'tag' ? 'tag' : el.dataset.field}`);
}

// The DOM nesting inside an entry belongs to the renderer: fields are found by their
// data-path only (an entry's own fields start with "sections.<s>.entries.<e>.").
function entryPrefix(entryEl) {
  const sectionEl = entryEl.closest('.doc-section[data-id]');
  return sectionEl ? `sections.${sectionEl.dataset.id}.entries.${entryEl.dataset.id}.` : null;
}

function ownFields(scope) {
  const all = Array.from(scope.querySelectorAll('[data-path]'));
  if (scope.matches('.doc-header')) return all.filter((f) => f.dataset.path.startsWith('header.'));
  const prefix = scope.matches('.doc-entry') ? entryPrefix(scope) : null;
  return prefix ? all.filter((f) => f.dataset.path.startsWith(prefix)) : all;
}

function addTagChip(entryEl) {
  const prefix = entryPrefix(entryEl);
  const tag = prefix ? entryEl.querySelector(`[data-path^="${prefix}tags."]`) : null;
  let list = tag ? tag.closest('.doc-tags') : null;
  if (!list) {
    list = h('ul', { class: 'doc-tags' });
    const bullets = entryEl.querySelector('.doc-bullets');
    if (bullets) bullets.parentNode.insertBefore(list, bullets);
    else entryEl.appendChild(list);
  }
  const button = h('button', { type: 'button', class: 'ed-tag-add-btn', contenteditable: 'false', 'aria-label': t('editor.tag.add'), title: t('editor.tag.add') }, icon('plus'));
  list.append(' ', h('li', { class: 'ed-tag-add', contenteditable: 'false' }, button));
}

export function prepareFields(root) {
  for (const el of root.querySelectorAll('[data-path]')) {
    el.setAttribute('contenteditable', isRich(el) ? 'true' : 'plaintext-only');
    el.setAttribute('role', 'textbox');
    el.setAttribute('aria-label', fieldLabel(el));
    if (keepsBreaks(el)) el.setAttribute('aria-multiline', 'true');
  }
  const entries = root.matches('.doc-entry') ? [root] : Array.from(root.querySelectorAll('.doc-entry'));
  for (const entryEl of entries) {
    const sectionEl = entryEl.closest('.doc-section[data-id]');
    if (sectionEl && templates.entryFields(sectionEl.dataset.type).includes('tags')) addTagChip(entryEl);
  }
  syncScopes(root);
}

// has-content on entries and the header, is-partial on dates, is-blank on contacts.
function syncOne(scope) {
  if (scope.matches('.doc-entry, .doc-header')) {
    const filled = ownFields(scope).some((f) => f.textContent.trim() !== '');
    scope.classList.toggle('has-content', filled);
  }
  for (const dates of scope.querySelectorAll('.doc-dates')) {
    dates.classList.toggle('is-partial', Array.from(dates.querySelectorAll('.doc-date')).some((d) => !d.textContent.trim()));
  }
  for (const contact of scope.matches('.doc-contact') ? [scope] : scope.querySelectorAll('.doc-contact')) {
    const value = contact.querySelector('[data-path]');
    contact.classList.toggle('is-blank', !value || !value.textContent.trim());
  }
}

function syncScopes(root) {
  const scopes = root.matches('.doc-entry, .doc-header') ? [root] : Array.from(root.querySelectorAll('.doc-entry, .doc-header'));
  for (const scope of scopes) syncOne(scope);
  syncOne(root);
}

export function syncField(el) {
  const scope = el.closest('.doc-entry, .doc-header');
  if (scope) syncOne(scope);
  const contact = el.closest('.doc-contact');
  if (contact) syncOne(contact);
}

// ---------------------------------------------------------------------------
// Editing

function placeCaret(range) {
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

function caretRange(field) {
  const sel = window.getSelection();
  if (sel && sel.rangeCount) {
    const range = sel.getRangeAt(0);
    if (field.contains(range.startContainer) && field.contains(range.endContainer)) return range;
  }
  const range = document.createRange();
  range.selectNodeContents(field);
  range.collapse(false);
  return range;
}

function insertPlain(field, text) {
  const range = caretRange(field);
  range.deleteContents();
  const node = document.createTextNode(text);
  range.insertNode(node);
  range.setStartAfter(node);
  range.collapse(true);
  placeCaret(range);
}

// A line break in a free-text field: a <br>, and a second one when it ends the field (the
// browser needs it to show the empty new line; readField drops it).
function insertLineBreak(field) {
  const range = caretRange(field);
  range.deleteContents();
  const br = document.createElement('br');
  range.insertNode(br);
  let next = br.nextSibling;
  while (next && next.nodeType === Node.TEXT_NODE && !next.nodeValue) next = next.nextSibling;
  if (!next && br.parentNode === field) field.appendChild(document.createElement('br'));
  range.setStartAfter(br);
  range.collapse(true);
  placeCaret(range);
}

const LINK_SCHEME = /^[a-z][a-z0-9+.-]*:/i;

// What the user typed as a link address, made whole: "example.com" -> https://example.com,
// "name@example.com" -> mailto:. null when it is not an address the document can keep.
export function cleanUrl(raw) {
  const text = String(raw || '').trim();
  if (!text) return '';
  let url = text;
  if (!LINK_SCHEME.test(url)) {
    if (/^[^\s@/]+@[^\s@/]+\.[^\s@/]+$/.test(url)) url = `mailto:${url}`;
    else if (/^[^\s/]+\.[^\s/]+/.test(url) && !url.startsWith('//')) url = `https://${url}`;
  }
  return inline.isSafeUrl(url) ? url : null;
}

export function attachEditing(element, ctx) {
  const { state } = ctx;
  // A field drawn from its stored text (with its keyword labels when they are shown).
  const nodesFor = (field, value) => (ctx.fieldNodes ? ctx.fieldNodes(field, value) : fieldNodes(field, value));
  let active = [];
  let lastNotice = 0;

  const fieldOf = (node) => {
    const el = node && (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement);
    const field = el ? el.closest('[data-path]') : null;
    return field && element.contains(field) ? field : null;
  };

  function notice(key, vars) {
    const at = Date.now();
    if (at - lastNotice < 1500) return; // one notice for a burst of refused keys
    lastNotice = at;
    ctx.notice(key, vars);
  }

  // Draw the field from what is stored, keeping the selection where it was.
  function redraw(field, value) {
    const offsets = document.activeElement === field ? rich.selectionOffsets(field) : null;
    field.replaceChildren(...nodesFor(field, value));
    if (offsets) rich.setSelectionOffsets(field, offsets.start, offsets.end);
  }

  function commit(field, extra = {}) {
    const value = readField(field);
    const result = state.apply({ type: 'setText', path: field.dataset.path, value, source: 'page', ...extra });
    if (!result.ok) {
      notice(result.reason, result.vars);
      redraw(field, valueAt(state.get(), field.dataset.path));
      return result;
    }
    if (value === '' && field.childNodes.length) {
      field.replaceChildren(); // :empty again, so the placeholder shows
      if (document.activeElement === field) rich.setSelectionOffsets(field, 0);
    }
    syncField(field);
    ctx.layoutSoon();
    return result;
  }

  function setActive(field) {
    const chain = [];
    for (let el = field; el && el !== element; el = el.parentElement) {
      if (el.matches(SCOPES)) chain.push(el);
    }
    for (const el of active) if (!chain.includes(el)) el.classList.remove('is-active');
    for (const el of chain) el.classList.add('is-active');
    active = chain;
  }

  // ---- keys ----

  function splitBullet(field) {
    const { sectionId, entryId, id } = parsePath(field.dataset.path);
    const offsets = rich.selectionOffsets(field) || { start: field.textContent.length, end: field.textContent.length };
    // A trailing <br> is the browser's caret holder, not text; a bullet is one line.
    const clean = (text) => browserSpaces(text.replace(/\n+$/, '')).replace(/\n/g, ' ');
    const before = clean(rich.textBefore(field, offsets.start));
    const after = clean(rich.textAfter(field, offsets.end)).replace(/^ +/, '');
    const result = state.apply({ type: 'splitBullet', sectionId, entryId, id, before, after });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return;
    }
    ctx.focusPath(bulletPath(sectionId, entryId, result.id), 'start');
  }

  function removeEmptyBullet(field) {
    const { sectionId, entryId, id } = parsePath(field.dataset.path);
    const bullets = valueAt(state.get(), `sections.${sectionId}.entries.${entryId}.bullets`) || [];
    const i = bullets.findIndex((b) => b.id === id);
    const target = bullets[i - 1] || bullets[i + 1] || null;
    if (!state.apply({ type: 'removeBullet', sectionId, entryId, id }).ok) return;
    if (target) ctx.focusPath(bulletPath(sectionId, entryId, target.id), bullets[i - 1] ? 'end' : 'start');
  }

  // A cover letter: Enter inside a paragraph (or an address line) cuts it in two at the caret,
  // the second part a new paragraph (line) after it; Backspace in an empty one removes it.
  // One undo step each. op: splitParagraph | splitLine; path(id) -> the new field's path.
  function splitLetterItem(field, type, path) {
    const id = field.dataset.path.split('.')[type === 'splitLine' ? 2 : 1];
    const offsets = rich.selectionOffsets(field) || { start: field.textContent.length, end: field.textContent.length };
    let before = isRich(field) ? rich.textBefore(field, offsets.start) : field.textContent.slice(0, offsets.start);
    let after = isRich(field) ? rich.textAfter(field, offsets.end) : field.textContent.slice(offsets.end);
    // A <br> at the very end is the browser's caret holder, not text: only that one goes. The
    // paragraph's own line breaks (Shift+Return) stay; an address line is one line.
    // (French no-break spaces stay too.)
    const holder = field.lastChild && field.lastChild.nodeName === 'BR';
    if (holder && after.endsWith('\n')) after = after.slice(0, -1);
    else if (holder && !after && before.endsWith('\n')) before = before.slice(0, -1);
    const clean = (text) => (type === 'splitLine' ? text.replace(/\n/g, ' ') : text);
    const result = state.apply({ type, id, before: clean(before).replace(/ +$/, ''), after: clean(after).replace(/^ +/, '') });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return;
    }
    ctx.focusPath(path(result.id), 'start');
  }

  function removeEmptyLetterItem(field, kind) {
    const isLine = kind === 'address';
    const id = field.dataset.path.split('.')[isLine ? 2 : 1];
    const list = (isLine ? valueAt(state.get(), 'recipient.lines') : valueAt(state.get(), 'paragraphs')) || [];
    const i = list.findIndex((item) => item.id === id);
    const target = list[i - 1] || list[i + 1] || null;
    const result = state.apply({ type: isLine ? 'removeLine' : 'removeParagraph', id });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return;
    }
    const path = (to) => (isLine ? `recipient.lines.${to}.text` : `paragraphs.${to}.text`);
    if (target) ctx.focusPath(path(target.id), list[i - 1] ? 'end' : 'start');
  }

  function nextTag(field) {
    const { sectionId, entryId, index } = parsePath(field.dataset.path);
    commit(field);
    const result = state.apply({ type: 'addTag', sectionId, entryId, index: index + 1, text: '' });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return;
    }
    ctx.focusPath(tagPath(sectionId, entryId, result.index), 'end');
  }

  function removeEmptyTag(field, refocus) {
    const { sectionId, entryId, index } = parsePath(field.dataset.path);
    if (!state.apply({ type: 'removeTag', sectionId, entryId, index }).ok) return;
    if (!refocus) return;
    const left = (valueAt(state.get(), `sections.${sectionId}.entries.${entryId}.tags`) || []).length;
    if (left) ctx.focusPath(tagPath(sectionId, entryId, Math.max(0, index - 1)), index > 0 ? 'end' : 'start');
  }

  function onKeyDown(event) {
    const field = fieldOf(event.target);
    // Safari sends the Enter that ends an input-method composition with isComposing false
    // but keyCode 229: it belongs to the input method.
    if (!field || event.isComposing || event.keyCode === 229) return;
    const kind = fieldKind(field);
    const mod = event.metaKey || event.ctrlKey;
    const key = event.key;
    if (mod && !event.altKey && (key === 'b' || key === 'i' || key === 'B' || key === 'I')) {
      event.preventDefault();
      format(key.toLowerCase() === 'b' ? 'bold' : 'italic');
      return;
    }
    if (key === 'Escape') {
      event.preventDefault();
      field.blur();
      return;
    }
    if (key === 'Enter') {
      event.preventDefault();
      if ((kind === 'multiline' || (kind === 'paragraph' && event.shiftKey)) && !mod) {
        insertLineBreak(field);
        commit(field);
      } else if (kind === 'bullet' && !event.shiftKey && !mod) {
        commit(field);
        splitBullet(field);
      } else if (kind === 'tag' && !mod) {
        nextTag(field);
      } else if ((kind === 'paragraph' || kind === 'address') && !event.shiftKey && !mod) {
        commit(field);
        splitLetterItem(field, kind === 'address' ? 'splitLine' : 'splitParagraph',
          (id) => (kind === 'address' ? `recipient.lines.${id}.text` : `paragraphs.${id}.text`));
      } else {
        field.blur();
      }
      return;
    }
    if (key === 'Backspace' && !mod && readField(field) === '') {
      if (kind === 'bullet') {
        event.preventDefault();
        removeEmptyBullet(field);
      } else if (kind === 'tag') {
        event.preventDefault();
        removeEmptyTag(field, true);
      } else if (kind === 'paragraph' || kind === 'address') {
        event.preventDefault();
        removeEmptyLetterItem(field, kind);
      }
    }
  }

  function onInput(event) {
    const field = fieldOf(event.target);
    if (field) commit(field);
  }

  function onBeforeInput(event) {
    const type = event.inputType || '';
    if (type === 'historyUndo' || type === 'historyRedo') {
      event.preventDefault();
      if (type === 'historyUndo') ctx.undo();
      else ctx.redo();
      return;
    }
    const field = fieldOf(event.target);
    if (!field) return;
    if (type.startsWith('format')) {
      // Bold and italic come from our own commands only (the Edit menu's too).
      event.preventDefault();
      if (type === 'formatBold') format('bold');
      else if (type === 'formatItalic') format('italic');
    } else if (type === 'insertParagraph' || type === 'insertLineBreak') {
      event.preventDefault(); // Enter is handled on keydown
    }
  }

  function onPaste(event) {
    const field = fieldOf(event.target);
    if (!field) return;
    event.preventDefault();
    const text = pastedText(event.clipboardData, keepsBreaks(field));
    if (!text) return;
    insertPlain(field, text);
    commit(field, { noMerge: true });
  }

  function onDrop(event) {
    const field = fieldOf(event.target);
    if (!field) return;
    event.preventDefault();
    const text = pastedText(event.dataTransfer, keepsBreaks(field));
    if (!text) return;
    field.focus();
    const at = document.caretRangeFromPoint ? document.caretRangeFromPoint(event.clientX, event.clientY) : null;
    if (at && field.contains(at.startContainer)) placeCaret(at);
    insertPlain(field, text);
    commit(field, { noMerge: true });
  }

  function onFocusIn(event) {
    const field = fieldOf(event.target);
    if (!field) return;
    setActive(field);
    ctx.layoutSoon();
  }

  function onFocusOut(event) {
    const field = fieldOf(event.target);
    if (!field) return;
    const next = fieldOf(event.relatedTarget);
    if (!next) setActive(null);
    // Tidy the field it leaves: drawn again from its stored text (the surname in bold,
    // formatting as the renderer makes it).
    const value = valueAt(state.get(), field.dataset.path);
    if (typeof value === 'string' && field.isConnected) field.replaceChildren(...nodesFor(field, value));
    syncField(field);
    if (fieldKind(field) === 'tag' && value === '') {
      // after the focus has moved, so the element it moved to is known
      setTimeout(() => {
        if (field.isConnected && document.activeElement !== field && valueAt(state.get(), field.dataset.path) === '') removeEmptyTag(field, false);
      }, 0);
    }
    ctx.layoutSoon();
  }

  function onClick(event) {
    const add = event.target.closest('.ed-tag-add-btn');
    if (!add || !element.contains(add)) return;
    event.preventDefault();
    const entryEl = add.closest('.doc-entry[data-id]');
    const sectionEl = add.closest('.doc-section[data-id]');
    const result = state.apply({ type: 'addTag', sectionId: sectionEl.dataset.id, entryId: entryEl.dataset.id, text: '' });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return;
    }
    ctx.focusPath(tagPath(sectionEl.dataset.id, entryEl.dataset.id, result.index), 'end');
  }

  // ---- formatting ----

  function currentField() {
    const sel = window.getSelection();
    return (sel && sel.rangeCount && fieldOf(sel.getRangeAt(0).startContainer)) || fieldOf(document.activeElement);
  }

  function rewrite(field, text, offsets) {
    const result = state.apply({ type: 'setText', path: field.dataset.path, value: text, source: 'page', noMerge: true });
    if (!result.ok) {
      notice(result.reason, result.vars);
      return false;
    }
    field.replaceChildren(...nodesFor(field, text));
    rich.setSelectionOffsets(field, offsets.start, offsets.end);
    ctx.layoutSoon();
    updateBar();
    return true;
  }

  function format(kind) {
    const field = currentField();
    if (!field || !isRich(field)) return false;
    const offsets = rich.selectionOffsets(field);
    if (!offsets || offsets.start === offsets.end) return false;
    commit(field);
    const text = rich.toggleMark(field, offsets.start, offsets.end, kind);
    if (text === null) {
      notice('editor.format.refused');
      return false;
    }
    return rewrite(field, text, offsets);
  }

  // {path, start, end} of the selection, to put it back after a popover took the focus.
  function savedSelection() {
    const field = currentField();
    const offsets = field ? rich.selectionOffsets(field) : null;
    return field && offsets ? { path: field.dataset.path, ...offsets } : null;
  }

  // href "" removes the link the selection touches. -> {ok, reason?}
  function link(href, saved) {
    if (saved) {
      const target = element.querySelector(`[data-path="${saved.path}"]`);
      if (!target) return { ok: false, reason: 'editor.not_found' };
      target.focus();
      rich.setSelectionOffsets(target, saved.start, saved.end);
    }
    const url = cleanUrl(href);
    if (url === null) return { ok: false, reason: 'editor.link.invalid' };
    const field = currentField();
    if (!field || !isRich(field)) return { ok: false, reason: 'editor.not_found' };
    const offsets = rich.selectionOffsets(field);
    if (!offsets) return { ok: false, reason: 'editor.not_found' };
    commit(field);
    const text = rich.setLink(field, offsets.start, offsets.end, url || null);
    if (text === null) return url ? { ok: false, reason: 'editor.format.refused' } : { ok: true };
    return rewrite(field, text, offsets) ? { ok: true } : { ok: false, reason: 'editor.format.refused' };
  }

  // ---- the selection bar ----

  let barFrame = 0;
  function updateBar() {
    if (!ctx.onSelectionBar) return;
    const sel = window.getSelection();
    const field = sel && sel.rangeCount && !sel.isCollapsed ? fieldOf(sel.getRangeAt(0).commonAncestorContainer) : null;
    if (!field || !isRich(field) || !element.isConnected) {
      ctx.onSelectionBar(null);
      return;
    }
    const offsets = rich.selectionOffsets(field);
    if (!offsets || offsets.start === offsets.end) {
      ctx.onSelectionBar(null);
      return;
    }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    ctx.onSelectionBar({ rect, marks: rich.marksIn(field, offsets.start, offsets.end) });
  }
  function onSelectionChange() {
    if (barFrame) return;
    barFrame = requestAnimationFrame(() => {
      barFrame = 0;
      updateBar();
    });
  }

  const listeners = [
    [element, 'keydown', onKeyDown],
    [element, 'input', onInput],
    [element, 'beforeinput', onBeforeInput],
    [element, 'paste', onPaste],
    [element, 'drop', onDrop],
    [element, 'focusin', onFocusIn],
    [element, 'focusout', onFocusOut],
    [element, 'click', onClick],
    [document, 'selectionchange', onSelectionChange],
  ];
  for (const [target, type, fn] of listeners) target.addEventListener(type, fn);

  return {
    // Before focusing a field that may be hidden (an empty field of an entry not being edited).
    activate: setActive,
    format,
    link,
    savedSelection,
    updateBar,
    detach() {
      for (const [target, type, fn] of listeners) target.removeEventListener(type, fn);
      if (barFrame) cancelAnimationFrame(barFrame);
    },
  };
}
