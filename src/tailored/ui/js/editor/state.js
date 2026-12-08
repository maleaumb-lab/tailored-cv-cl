// The editor's document: the content and template being edited, every change as an operation,
// undo and redo, and whether it differs from what was last saved.
//
// createEditorState(content, template, {now, dirty}) -> {
//   get()          the content (never changed in place: every step makes a new object and shares
//                  the untouched parts with the one before, so undo is a reference swap)
//   template()     the template key
//   snapshot()     {content, template} as they are now (for markSaved after an async save)
//   dirty()        true when content or template differ from the last saved snapshot
//   apply(op)      -> {ok: true, ...made ids} | {ok: false, reason: <i18n key>, vars}
//   undo(), redo() -> true when a step was undone or redone
//   canUndo(), canRedo()
//   markSaved(snapshot = now)
//   discardChanges() back to the saved snapshot, with no undo or redo steps left
//   forgetLabelGroup(groupId) a deleted group's labels taken out of the document and its history
//   subscribe(fn)  -> unsubscribe; fn({op, cause: 'apply'|'undo'|'redo', changedSectionId})
// }
// changedSectionId is the id of the one section that changed, "header" for the name, title,
// contacts and photo, "style" for the typography (no block changes: the sheet's custom
// properties do), or null when the whole document changed (template, a restored version).
//
// Operations (afterId: omitted = at the end, null = at the start, an id = after that one):
//   setText {path, value, noMerge?}   path as in render.js data-path, plus
//                                     header.contacts.<id>.url and header.contacts.<id>.type
//   setTemplate {key}                 replaceAll {content, template}
//   addSection {sectionType, afterId, title?}   (with one blank entry) -> {id, entryId}
//   removeSection {id}  moveSection {id, toIndex}  renameSection {id, title}  toggleSection {id}
//   addEntry {sectionId, afterId} -> {id}   removeEntry / toggleEntry {sectionId, id}
//   moveEntry {sectionId, id, toIndex}
//   addBullet {sectionId, entryId, afterId, text?} -> {id}   removeBullet {sectionId, entryId, id}
//   moveBullet {sectionId, entryId, id, toIndex}
//   splitBullet {sectionId, entryId, id, before, after} -> {id}  (Enter inside a bullet)
//   addContact {afterId, contactType?} -> {id}   removeContact {id}   moveContact {id, toIndex}
//   addTag {sectionId, entryId, index?, text?} -> {index}   removeTag {sectionId, entryId, index}
//   removePhoto {}   setPhoto {name} (a photo the app stored; also shows it)
//   setPhotoVisible {visible}       header.photo_visible: false keeps the photo off the page
//                                   (absent = shown; shown again takes the field away)
//   setFont {part, family?, size?, weight?}   typography of one part (doc/typography.js); a
//                                     field given as null goes back to the template's own
//   resetFonts {part?}                one part, or every part, back to the template's own
// Keyword labels (doc/labels.js; both kinds; changedSectionId "labels": no block is drawn
// again, only the label marks):
//   addLabel {path, start, end, groupId} -> {id}     (snapped outward from markers)
//   addLabels {items: [{path, start, end, groupId}]} -> {ids}  (the ones that fit; one step)
//   removeLabel {id}   setLabelGroup {id, groupId}   removeLabels {ids}   setLabels {labels} (the save guard)
// Every other operation keeps the labels on their words (labels.follow): typing in a field
// moves only that field's labels, with no scan of the rest.
// Consecutive setText on the same path less than 1 s apart are one undo step (typing), never
// across a save, an undo or a redo; noMerge makes its own step (bold, a link). Consecutive
// setFont on the same part less than 1 s apart are one step too.
//
// A cover letter (content.kind === 'letter') has its own operations, in letter_ops.js, with
// the same undo, merging and saved marker; setTemplate, replaceAll, setFont and resetFonts
// are shared (fonts use the letter's typography parts). changedSectionId is then the letter
// block drawn again (sender, recipient, date, subject, greeting, body, signoff) or "style".

import * as templates from '../doc/templates.js';
import * as typography from '../doc/typography.js';
import * as labelRules from '../doc/labels.js'; // keyword labels
import { collectLetterIds, createLetterOps } from './letter_ops.js';

// content.py's limits (tests/test_editor_hooks.py compares them).
export const LIMITS = {
  sections: 40,
  entries: 60,
  bullets: 30,
  tags: 20,
  contacts: 12,
  text: 2000,
  title: 200,
};

// The photo names the app makes (doc_export.PHOTO_NAME).
const PHOTO_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(png|jpe?g)$/i;

// The header with photo_visible set: shown is the field's absence (as in older documents).
function withPhotoVisible(header, visible) {
  const { photo_visible: ignored, ...rest } = header;
  return visible ? rest : { ...rest, photo_visible: false };
}

const UNDO_MAX = 200;
const MERGE_MS = 1000;
const ENTRY_TITLE_FIELDS = ['title', 'organisation', 'place', 'start', 'end'];
const ENTRY_TEXT_FIELDS = ['link', 'text'];

class Refused {
  constructor(reason, vars) {
    this.reason = reason;
    this.vars = vars || {};
  }
}

const refuse = (reason, vars) => {
  throw new Refused(reason, vars);
};

// ---------------------------------------------------------------------------
// Copy-on-write helpers: each returns a new list; the old one is left as it was.

const replaceAt = (list, i, item) => {
  const out = list.slice();
  out[i] = item;
  return out;
};
const insertAt = (list, i, item) => {
  const out = list.slice();
  out.splice(i, 0, item);
  return out;
};
const removeAt = (list, i) => {
  const out = list.slice();
  out.splice(i, 1);
  return out;
};
function moveTo(list, from, to) {
  const out = list.slice();
  const [item] = out.splice(from, 1);
  out.splice(Math.max(0, Math.min(out.length, to)), 0, item);
  return out;
}

function indexById(list, id) {
  const i = list.findIndex((item) => item.id === id);
  if (i < 0) refuse('editor.not_found');
  return i;
}

// Where an item goes for afterId: omitted = the end, null = the start, an id = after it.
function insertIndex(list, afterId) {
  if (afterId === undefined) return list.length;
  if (afterId === null) return 0;
  return indexById(list, afterId) + 1;
}

function checkText(value, max) {
  if (typeof value !== 'string') refuse('editor.bad_value');
  if (value.length > max) refuse(max === LIMITS.text ? 'editor.limit.text' : 'editor.limit.title', { max });
  return value;
}

function checkIndex(raw, length) {
  if (!/^\d+$/.test(String(raw))) refuse('editor.not_found');
  const i = Number(raw);
  if (i >= length) refuse('editor.not_found');
  return i;
}

function moveIndex(toIndex) {
  if (typeof toIndex !== 'number' || !isFinite(toIndex)) refuse('editor.bad_value');
  return Math.trunc(toIndex);
}

// The stored value at a data-path (see setText), or undefined.
export function valueAt(content, path) {
  const parts = String(path).split('.');
  let node = content;
  for (let i = 0; i < parts.length && node !== undefined; i += 1) {
    const part = parts[i];
    if (Array.isArray(node)) node = /^\d+$/.test(part) && parts[i - 1] === 'tags' ? node[Number(part)] : node.find((item) => item && item.id === part);
    else if (node && typeof node === 'object' && Object.prototype.hasOwnProperty.call(node, part)) node = node[part];
    else node = undefined;
  }
  return node;
}

// ---------------------------------------------------------------------------

function randomId() {
  const bytes = new Uint8Array(4);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

function collectIds(content, used) {
  for (const l of Array.isArray(content.labels) ? content.labels : []) if (l && typeof l.id === 'string') used.add(l.id); // keyword labels
  if (content.kind === 'letter') {
    collectLetterIds(content, used);
    return;
  }
  for (const c of content.header.contacts) used.add(c.id);
  for (const s of content.sections) {
    used.add(s.id);
    for (const e of s.entries) {
      used.add(e.id);
      for (const b of e.bullets) used.add(b.id);
    }
  }
}

export function createEditorState(initialContent, initialTemplate, options = {}) {
  const now = options.now || (() => Date.now());
  const isLetter = Boolean(initialContent) && initialContent.kind === 'letter';
  const used = new Set();
  collectIds(initialContent, used);
  let current = { content: initialContent, template: templates.get(initialTemplate).key };
  let opened = current;
  let saved = options.dirty ? null : current;
  let savedStale = false; // the saved file still holds labels of a group deleted since
  let past = []; // [{before, after, op, changed, time}]
  let future = [];
  let mergeOpen = false;
  const listeners = new Set();

  function newId() {
    let id = randomId();
    while (used.has(id)) id = randomId();
    used.add(id);
    return id;
  }

  function blankEntry(sectionType) {
    const withBullets = templates.entryFields(sectionType).includes('bullets');
    return {
      id: newId(), visible: true, title: '', organisation: '', place: '', start: '', end: '',
      link: '', tags: [], text: '', bullets: withBullets ? [{ id: newId(), text: '' }] : [],
    };
  }

  // ---- paths: [content, changed block] ----

  const withSection = (content, si, fn) => ({ ...content, sections: replaceAt(content.sections, si, fn(content.sections[si])) });
  const withEntry = (content, si, ei, fn) =>
    withSection(content, si, (s) => ({ ...s, entries: replaceAt(s.entries, ei, fn(s.entries[ei])) }));
  const withHeader = (content, fn) => ({ ...content, header: fn(content.header) });

  function findEntry(content, sectionId, entryId) {
    const si = indexById(content.sections, sectionId);
    const ei = indexById(content.sections[si].entries, entryId);
    return [si, ei, content.sections[si], content.sections[si].entries[ei]];
  }

  function setText(content, path, value) {
    if (typeof path !== 'string') refuse('editor.not_found');
    const parts = path.split('.');
    if (parts[0] === 'header') {
      if (parts.length === 2 && (parts[1] === 'name' || parts[1] === 'title')) {
        checkText(value, LIMITS.title);
        return [withHeader(content, (h) => ({ ...h, [parts[1]]: value })), 'header'];
      }
      if (parts.length === 4 && parts[1] === 'contacts') {
        const ci = indexById(content.header.contacts, parts[2]);
        const key = parts[3];
        if (key === 'label') checkText(value, LIMITS.title);
        else if (key === 'url') checkText(value, LIMITS.text);
        else if (key === 'type') {
          if (!templates.CONTACT_TYPES.includes(value)) refuse('editor.bad_value');
        } else refuse('editor.not_found');
        return [withHeader(content, (h) => ({ ...h, contacts: replaceAt(h.contacts, ci, { ...h.contacts[ci], [key]: value }) })), 'header'];
      }
      refuse('editor.not_found');
    }
    if (parts[0] !== 'sections' || parts.length < 3) refuse('editor.not_found');
    const si = indexById(content.sections, parts[1]);
    const sid = parts[1];
    if (parts.length === 3 && parts[2] === 'title') {
      checkText(value, LIMITS.title);
      return [withSection(content, si, (s) => ({ ...s, title: value })), sid];
    }
    if (parts[2] !== 'entries' || parts.length < 5) refuse('editor.not_found');
    const ei = indexById(content.sections[si].entries, parts[3]);
    const field = parts[4];
    if (parts.length === 5 && (ENTRY_TITLE_FIELDS.includes(field) || ENTRY_TEXT_FIELDS.includes(field))) {
      checkText(value, ENTRY_TEXT_FIELDS.includes(field) ? LIMITS.text : LIMITS.title);
      return [withEntry(content, si, ei, (e) => ({ ...e, [field]: value })), sid];
    }
    if (parts.length === 7 && field === 'bullets' && parts[6] === 'text') {
      checkText(value, LIMITS.text);
      return [withEntry(content, si, ei, (e) => {
        const bi = indexById(e.bullets, parts[5]);
        return { ...e, bullets: replaceAt(e.bullets, bi, { ...e.bullets[bi], text: value }) };
      }), sid];
    }
    if (parts.length === 6 && field === 'tags') {
      checkText(value, LIMITS.title);
      return [withEntry(content, si, ei, (e) => ({ ...e, tags: replaceAt(e.tags, checkIndex(parts[5], e.tags.length), value) })), sid];
    }
    return refuse('editor.not_found');
  }

  // ---- operations: each returns {content, template?, changed, made?} ----

  const OPS = {
    setText(c, op) {
      const [content, changed] = setText(c, op.path, op.value);
      // The same value again (a field committed before Bold, a link, a split): no step.
      return { content: valueAt(c, op.path) === op.value ? c : content, changed };
    },
    setTemplate(c, op) {
      if (!templates.list().some((tpl) => tpl.key === op.key)) refuse('editor.bad_value');
      return { content: c, template: op.key, changed: null };
    },
    replaceAll(c, op) {
      const content = op.content;
      if (!content || typeof content !== 'object') refuse('editor.bad_value');
      // a version of the same kind of document only
      if (isLetter ? (content.kind !== 'letter' || !Array.isArray(content.paragraphs) || !content.sender || !content.recipient)
        : (content.kind === 'letter' || !Array.isArray(content.sections) || !content.header)) refuse('editor.bad_value');
      collectIds(content, used);
      return { content, template: templates.get(op.template).key, changed: null };
    },
    addSection(c, op) {
      if (!templates.SECTION_TYPES.includes(op.sectionType)) refuse('editor.bad_value');
      if (c.sections.length >= LIMITS.sections) refuse('editor.limit.sections', { max: LIMITS.sections });
      const at = insertIndex(c.sections, op.afterId);
      const title = op.title === undefined ? templates.defaultTitle(op.sectionType, c.language) : checkText(op.title, LIMITS.title);
      const first = blankEntry(op.sectionType);
      const section = { id: newId(), type: op.sectionType, title, visible: true, entries: [first] };
      return { content: { ...c, sections: insertAt(c.sections, at, section) }, changed: section.id, made: { id: section.id, entryId: first.id } };
    },
    removeSection(c, op) {
      const si = indexById(c.sections, op.id);
      return { content: { ...c, sections: removeAt(c.sections, si) }, changed: op.id };
    },
    moveSection(c, op) {
      const si = indexById(c.sections, op.id);
      return { content: { ...c, sections: moveTo(c.sections, si, moveIndex(op.toIndex)) }, changed: op.id };
    },
    renameSection(c, op) {
      const si = indexById(c.sections, op.id);
      checkText(op.title, LIMITS.title);
      return { content: withSection(c, si, (s) => ({ ...s, title: op.title })), changed: op.id };
    },
    toggleSection(c, op) {
      const si = indexById(c.sections, op.id);
      return { content: withSection(c, si, (s) => ({ ...s, visible: !s.visible })), changed: op.id };
    },
    addEntry(c, op) {
      const si = indexById(c.sections, op.sectionId);
      const s = c.sections[si];
      if (s.entries.length >= LIMITS.entries) refuse('editor.limit.entries', { max: LIMITS.entries });
      const entry = blankEntry(s.type);
      const at = insertIndex(s.entries, op.afterId);
      return { content: withSection(c, si, (sec) => ({ ...sec, entries: insertAt(sec.entries, at, entry) })), changed: s.id, made: { id: entry.id } };
    },
    removeEntry(c, op) {
      const [si, ei] = findEntry(c, op.sectionId, op.id);
      return { content: withSection(c, si, (s) => ({ ...s, entries: removeAt(s.entries, ei) })), changed: op.sectionId };
    },
    moveEntry(c, op) {
      const [si, ei] = findEntry(c, op.sectionId, op.id);
      return { content: withSection(c, si, (s) => ({ ...s, entries: moveTo(s.entries, ei, moveIndex(op.toIndex)) })), changed: op.sectionId };
    },
    toggleEntry(c, op) {
      const [si, ei] = findEntry(c, op.sectionId, op.id);
      return { content: withEntry(c, si, ei, (e) => ({ ...e, visible: !e.visible })), changed: op.sectionId };
    },
    addBullet(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      if (e.bullets.length >= LIMITS.bullets) refuse('editor.limit.bullets', { max: LIMITS.bullets });
      const text = op.text === undefined ? '' : checkText(op.text, LIMITS.text);
      const at = insertIndex(e.bullets, op.afterId);
      const bullet = { id: newId(), text };
      return { content: withEntry(c, si, ei, (en) => ({ ...en, bullets: insertAt(en.bullets, at, bullet) })), changed: op.sectionId, made: { id: bullet.id } };
    },
    splitBullet(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      const bi = indexById(e.bullets, op.id);
      if (e.bullets.length >= LIMITS.bullets) refuse('editor.limit.bullets', { max: LIMITS.bullets });
      checkText(op.before, LIMITS.text);
      checkText(op.after, LIMITS.text);
      const bullet = { id: newId(), text: op.after };
      const bullets = insertAt(replaceAt(e.bullets, bi, { ...e.bullets[bi], text: op.before }), bi + 1, bullet);
      return { content: withEntry(c, si, ei, (en) => ({ ...en, bullets })), changed: op.sectionId, made: { id: bullet.id } };
    },
    removeBullet(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      const bi = indexById(e.bullets, op.id);
      return { content: withEntry(c, si, ei, (en) => ({ ...en, bullets: removeAt(en.bullets, bi) })), changed: op.sectionId };
    },
    moveBullet(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      const bi = indexById(e.bullets, op.id);
      return { content: withEntry(c, si, ei, (en) => ({ ...en, bullets: moveTo(en.bullets, bi, moveIndex(op.toIndex)) })), changed: op.sectionId };
    },
    addContact(c, op) {
      const contacts = c.header.contacts;
      if (contacts.length >= LIMITS.contacts) refuse('editor.limit.contacts', { max: LIMITS.contacts });
      const type = op.contactType === undefined ? 'other' : op.contactType;
      if (!templates.CONTACT_TYPES.includes(type)) refuse('editor.bad_value');
      const contact = { id: newId(), type, label: '', url: '' };
      const at = insertIndex(contacts, op.afterId);
      return { content: withHeader(c, (h) => ({ ...h, contacts: insertAt(h.contacts, at, contact) })), changed: 'header', made: { id: contact.id } };
    },
    removeContact(c, op) {
      const ci = indexById(c.header.contacts, op.id);
      return { content: withHeader(c, (h) => ({ ...h, contacts: removeAt(h.contacts, ci) })), changed: 'header' };
    },
    moveContact(c, op) {
      const ci = indexById(c.header.contacts, op.id);
      return { content: withHeader(c, (h) => ({ ...h, contacts: moveTo(h.contacts, ci, moveIndex(op.toIndex)) })), changed: 'header' };
    },
    addTag(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      if (e.tags.length >= LIMITS.tags) refuse('editor.limit.tags', { max: LIMITS.tags });
      const text = op.text === undefined ? '' : checkText(op.text, LIMITS.title);
      const at = op.index === undefined ? e.tags.length : Math.max(0, Math.min(e.tags.length, moveIndex(op.index)));
      return { content: withEntry(c, si, ei, (en) => ({ ...en, tags: insertAt(en.tags, at, text) })), changed: op.sectionId, made: { index: at } };
    },
    removeTag(c, op) {
      const [si, ei, , e] = findEntry(c, op.sectionId, op.entryId);
      const ti = checkIndex(op.index, e.tags.length);
      return { content: withEntry(c, si, ei, (en) => ({ ...en, tags: removeAt(en.tags, ti) })), changed: op.sectionId };
    },
    // (Shown again too: the next photo, and the page's empty slot, are on the page.)
    removePhoto(c) {
      return { content: withHeader(c, (h) => withPhotoVisible({ ...h, photo: null }, true)), changed: 'header' };
    },
    // A photo the app stored (Api.document_photo_choose): put on the page, shown.
    setPhoto(c, op) {
      if (typeof op.name !== 'string' || !PHOTO_NAME.test(op.name)) refuse('editor.bad_value');
      if (c.header.photo === op.name && c.header.photo_visible !== false) return { content: c, changed: 'header' };
      return { content: withHeader(c, (h) => withPhotoVisible({ ...h, photo: op.name }, true)), changed: 'header' };
    },
    setPhotoVisible(c, op) {
      if (typeof op.visible !== 'boolean' || !c.header.photo) refuse('editor.bad_value');
      if ((c.header.photo_visible !== false) === op.visible) return { content: c, changed: 'header' };
      return { content: withHeader(c, (h) => withPhotoVisible(h, op.visible)), changed: 'header' };
    },
    // ---- Typography: fonts per part (content.style) ----
    setFont(c, op) {
      if (!typography.part(op.part, c.kind)) refuse('editor.bad_value');
      const given = typography.FONT_FIELDS.filter((f) => Object.prototype.hasOwnProperty.call(op, f) && op[f] !== undefined);
      if (!given.length) refuse('editor.bad_value');
      const before = typography.settingOf(c, op.part);
      const setting = { ...before };
      for (const f of given) {
        if (op[f] === null) delete setting[f];
        else if (typography.fieldOk(op.part, f, op[f], c.kind)) setting[f] = op[f];
        else refuse('editor.bad_value');
      }
      const same = typography.FONT_FIELDS.every((f) => setting[f] === before[f]);
      return { content: same ? c : withFonts(c, op.part, setting), changed: 'style' };
    },
    resetFonts(c, op) {
      if (op.part !== undefined) {
        if (!typography.part(op.part, c.kind)) refuse('editor.bad_value');
        const fonts = c.style && c.style.fonts;
        const has = Boolean(fonts) && Object.prototype.hasOwnProperty.call(fonts, op.part);
        return { content: has ? withFonts(c, op.part, {}) : c, changed: 'style' };
      }
      if (!Object.prototype.hasOwnProperty.call(c, 'style')) return { content: c, changed: 'style' };
      const { style: dropped, ...rest } = c;
      return { content: rest, changed: 'style' };
    },
  };

  // ---- Keyword labels: shared by both kinds ----
  const withLabels = (c, labels) => {
    if (labels.length) return { ...c, labels };
    const { labels: dropped, ...rest } = c;
    return rest;
  };
  function newLabel(c, item, taken) {
    if (!item || typeof item.groupId !== 'string' || !item.groupId) refuse('editor.bad_value');
    const text = labelRules.valueAt(c, item.path);
    if (!labelRules.labelable(item.path, labelRules.kindOf(c))) refuse('labels.not_here');
    if (typeof text !== 'string' || !Number.isInteger(item.start) || !Number.isInteger(item.end)
      || item.start < 0 || item.end > text.length || item.start >= item.end) refuse('labels.nothing');
    const span = labelRules.snap(text, item.start, item.end, labelRules.shownPositions(item.path, text));
    if (!span) refuse('labels.nothing');
    const label = { id: newId(), group_id: item.groupId, path: item.path, start: span[0], end: span[1], text: text.slice(span[0], span[1]) };
    const why = labelRules.check({ ...c, labels: taken }, label);
    if (why) refuse(why, { max: why === 'labels.limit' ? labelRules.MAX_LABELS : labelRules.MAX_TEXT });
    return label;
  }
  const labelIndex = (c, id) => {
    const i = (c.labels || []).findIndex((l) => l.id === id);
    if (i < 0) refuse('editor.not_found');
    return i;
  };
  const LABEL_OPS = {
    addLabel(c, op) {
      const label = newLabel(c, op, c.labels || []);
      return { content: withLabels(c, (c.labels || []).concat(label)), changed: 'labels', made: { id: label.id } };
    },
    addLabels(c, op) {
      if (!Array.isArray(op.items)) refuse('editor.bad_value');
      let list = c.labels || [];
      const ids = [];
      for (const item of op.items) {
        try {
          const label = newLabel(c, item, list);
          list = list.concat(label);
          ids.push(label.id);
        } catch (exc) {
          if (!(exc instanceof Refused)) throw exc;
          if (exc.reason === 'labels.limit') break;
        }
      }
      return { content: ids.length ? withLabels(c, list) : c, changed: 'labels', made: { ids } };
    },
    removeLabel(c, op) {
      return { content: withLabels(c, removeAt(c.labels, labelIndex(c, op.id))), changed: 'labels' };
    },
    removeLabels(c, op) {
      const ids = new Set(Array.isArray(op.ids) ? op.ids : []);
      const list = (c.labels || []).filter((l) => !ids.has(l.id));
      return { content: list.length === (c.labels || []).length ? c : withLabels(c, list), changed: 'labels' };
    },
    // The labels as labels.clean left them (the save guard): one step, so Undo brings them back.
    setLabels(c, op) {
      if (!Array.isArray(op.labels)) refuse('editor.bad_value');
      for (const l of op.labels) if (l && typeof l.id === 'string') used.add(l.id);
      return { content: withLabels(c, op.labels), changed: 'labels' };
    },
    setLabelGroup(c, op) {
      if (typeof op.groupId !== 'string' || !op.groupId) refuse('editor.bad_value');
      const i = labelIndex(c, op.id);
      if (c.labels[i].group_id === op.groupId) return { content: c, changed: 'labels' };
      return { content: withLabels(c, replaceAt(c.labels, i, { ...c.labels[i], group_id: op.groupId })), changed: 'labels' };
    },
  };
  Object.assign(OPS, LABEL_OPS);

  // A letter: its own operations (letter_ops.js), and the shared template, version and fonts.
  const ops = !isLetter ? OPS : {
    ...createLetterOps({
      newId, refuse, checkText, replaceAt, insertAt, removeAt, moveTo, indexById, insertIndex, moveIndex,
      contactTypes: templates.CONTACT_TYPES,
    }),
    setTemplate: OPS.setTemplate,
    replaceAll: OPS.replaceAll,
    setFont: OPS.setFont,
    resetFonts: OPS.resetFonts,
    ...LABEL_OPS,
  };
  // setText's result for either kind (the same value again makes no step).
  if (isLetter) {
    const letterSetText = ops.setText;
    ops.setText = (c, op) => {
      const [content, changed] = letterSetText(c, op.path, op.value);
      return { content: valueAt(c, op.path) === op.value ? c : content, changed };
    };
  }

  // The content with one part's setting (an empty one is taken away, and so is a style left
  // with no font: a document without overrides has no "style").
  function withFonts(c, part, setting) {
    const fonts = { ...((c.style && c.style.fonts) || {}) };
    if (Object.keys(setting).length) fonts[part] = setting;
    else delete fonts[part];
    const { style: old, ...rest } = c;
    const style = { ...(old || {}), fonts };
    if (!Object.keys(fonts).length) delete style.fonts;
    return Object.keys(style).length ? { ...rest, style } : rest;
  }

  // The same font settings, whatever the order of their keys (style holds only small objects).
  function sameStyle(a, b) {
    const canon = (v) => (v && typeof v === 'object' && !Array.isArray(v)
      ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon(v[k])}`).join(',')}}`
      : JSON.stringify(v));
    return canon(a) === canon(b);
  }

  // Steps that are one undo step when they follow each other within MERGE_MS.
  function mergeable(a, b) {
    if (a.type === 'setText' && b.type === 'setText') return !a.noMerge && !b.noMerge && a.path === b.path;
    return a.type === 'setFont' && b.type === 'setFont' && a.part === b.part;
  }

  function emit(op, cause, changedSectionId) {
    for (const fn of Array.from(listeners)) fn({ op, cause, changedSectionId });
  }

  function apply(op) {
    if (!op || !Object.prototype.hasOwnProperty.call(ops, op.type)) return { ok: false, reason: 'editor.bad_value', vars: {} };
    let step;
    try {
      step = ops[op.type](current.content, op);
    } catch (exc) {
      if (exc instanceof Refused) return { ok: false, reason: exc.reason, vars: exc.vars };
      throw exc;
    }
    // Keyword labels keep their words through every other edit (a version restored brings its own).
    if (!(op.type in LABEL_OPS) && op.type !== 'replaceAll' && step.content !== current.content
      && Array.isArray(step.content.labels) && step.content.labels.length) {
      const labels = labelRules.follow(current.content, step.content, op, step.made || {});
      if (labels !== step.content.labels) step.content = withLabels(step.content, labels);
    }
    const next = { content: step.content, template: step.template === undefined ? current.template : step.template };
    const made = step.made || {};
    if (next.content === current.content && next.template === current.template) return { ok: true, ...made };
    const time = now();
    const last = past[past.length - 1];
    const merge = mergeOpen && last && mergeable(last.op, op) && time - last.time < MERGE_MS;
    if (merge && op.type === 'setFont' && last.before.template === next.template
      && sameStyle(last.before.content.style, next.content.style)) {
      // Back to where the merged step started (a size tried and put back): no step is left,
      // and the document is the one it was, so it is not unsaved if that one was saved.
      past.pop();
      future = [];
      mergeOpen = false;
      current = last.before;
      emit(op, 'apply', step.changed);
      return { ok: true, ...made };
    }
    if (merge) {
      last.after = next;
      last.op = op;
      last.time = time;
    } else {
      past.push({ before: current, after: next, op, changed: step.changed, time });
      if (past.length > UNDO_MAX) past = past.slice(past.length - UNDO_MAX);
    }
    mergeOpen = (op.type === 'setText' && !op.noMerge) || op.type === 'setFont';
    future = [];
    current = next;
    emit(op, 'apply', step.changed);
    return { ok: true, ...made };
  }

  function undo() {
    const step = past.pop();
    if (!step) return false;
    future.push(step);
    current = step.before;
    mergeOpen = false;
    emit(step.op, 'undo', step.changed);
    return true;
  }

  function redo() {
    const step = future.pop();
    if (!step) return false;
    past.push(step);
    current = step.after;
    mergeOpen = false;
    emit(step.op, 'redo', step.changed);
    return true;
  }

  return {
    get: () => current.content,
    template: () => current.template,
    snapshot: () => current,
    dirty: () => savedStale || !saved || saved.content !== current.content || saved.template !== current.template,
    apply,
    undo,
    redo,
    canUndo: () => past.length > 0,
    canRedo: () => future.length > 0,
    markSaved(snapshot) {
      saved = snapshot || current;
      savedStale = false;
      mergeOpen = false;
    },
    // A label group deleted: its labels leave the document and every undo and redo step (no
    // step of its own), so Undo never brings back a label of a group that no longer exists.
    // True when the document had some.
    forgetLabelGroup(groupId) {
      const done = new Map();
      const strip = (snap) => {
        if (!snap) return snap;
        if (!done.has(snap)) {
          const list = snap.content.labels;
          done.set(snap, Array.isArray(list) && list.some((l) => l.group_id === groupId)
            ? { ...snap, content: withLabels(snap.content, list.filter((l) => l.group_id !== groupId)) }
            : snap);
        }
        return done.get(snap);
      };
      const was = current;
      current = strip(current);
      past = past.map((step) => ({ ...step, before: strip(step.before), after: strip(step.after) }));
      future = future.map((step) => ({ ...step, before: strip(step.before), after: strip(step.after) }));
      opened = strip(opened);
      const file = saved;
      saved = strip(saved);
      if (saved !== file) savedStale = true; // the file still has them until the next save
      mergeOpen = false;
      if (current !== was) emit({ type: 'forgetLabelGroup', groupId }, 'apply', 'labels');
      return current !== was;
    },
    // "Discard": back to the last saved document (or, never saved, to how it opened), and
    // the steps that led away from it are forgotten, so Undo cannot bring them back.
    discardChanges() {
      current = saved || opened;
      past = [];
      future = [];
      mergeOpen = false;
      emit({ type: 'replaceAll', content: current.content, template: current.template }, 'apply', null);
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}
