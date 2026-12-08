// Keyword labels: the rules of src/tailored/labels.py, for the editor (tests compare them).
//
// A document's optional `labels` list holds {id, group_id, path, start, end, text}:
// - path: one text field (labelable(path, kind)); start..end: offsets in its STORED text
//   (markers included, UTF-16 code units, as JavaScript counts); text: a copy of that text.
// - A label never starts or ends inside a marker of a rich field (snap widens it); it covers
//   at least one shown character; labels of one field do not overlap; at most MAX_LABELS.
// - Labels are a working aid: drawn on screen only (decorate), never by print.html or the PDF.
//
// What is here:
//   COLORS, MAX_LABELS, MAX_TEXT, labelable(path, kind), isRich(path), fieldTexts(content)
//   shownPositions(path, text), snap(text, start, end, shown) -> [start, end] | null
//   check(content, label) -> null | i18n key        (a new label against the document)
//   follow(before, after, op, made) -> labels list    (after an edit: labels keep their words)
//   clean(content, groupIds) -> {content, dropped}    (labels of unknown groups, broken ones)
//   occurrences(content, text) -> [{path, start, end}] (whole words, case ignored)
//   nodes(el, value, marks) -> DOM nodes of a field with its labels drawn as <span class="lbl">

import * as inline from './inline.js';

export const COLORS = ['blue', 'teal', 'green', 'yellow', 'peach', 'pink', 'purple', 'grey'];
export const MAX_LABELS = 300;
export const MAX_TEXT = 200;

const RESUME_PATHS = [
  /^header\.title$/,
  /^sections\.[^.]+\.title$/,
  /^sections\.[^.]+\.entries\.[^.]+\.(?:title|organisation|place|start|end|text)$/,
  /^sections\.[^.]+\.entries\.[^.]+\.bullets\.[^.]+\.text$/,
  /^sections\.[^.]+\.entries\.[^.]+\.tags\.\d+$/,
];
const LETTER_PATHS = [/^sender\.title$/, /^(?:subject|greeting|closing)$/, /^paragraphs\.[^.]+\.text$/];
const RICH = /(?:\.entries\.[^.]+\.text|\.bullets\.[^.]+\.text|^paragraphs\.[^.]+\.text)$/;

export function labelable(path, kind) {
  if (typeof path !== 'string') return false;
  return (kind === 'letter' ? LETTER_PATHS : RESUME_PATHS).some((r) => r.test(path));
}

export function isRich(path) {
  return RICH.test(path);
}

export const kindOf = (content) => (content && content.kind === 'letter' ? 'letter' : 'resume');

// The stored value at a path (as state.js valueAt).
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

// path -> stored text of every field that can carry labels, in document order.
export function fieldTexts(content) {
  const out = new Map();
  const put = (path, value) => {
    if (typeof value === 'string') out.set(path, value);
  };
  if (kindOf(content) === 'letter') {
    if (content.sender) put('sender.title', content.sender.title);
    put('subject', content.subject);
    put('greeting', content.greeting);
    for (const p of content.paragraphs || []) put(`paragraphs.${p.id}.text`, p.text);
    put('closing', content.closing);
    return out;
  }
  if (content.header) put('header.title', content.header.title);
  for (const s of content.sections || []) {
    put(`sections.${s.id}.title`, s.title);
    for (const e of s.entries || []) {
      const base = `sections.${s.id}.entries.${e.id}`;
      for (const key of ['title', 'organisation', 'place', 'start', 'end', 'text']) put(`${base}.${key}`, e[key]);
      (e.tags || []).forEach((tag, i) => put(`${base}.tags.${i}`, tag));
      for (const b of e.bullets || []) put(`${base}.bullets.${b.id}.text`, b.text);
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Shown characters and snapping

// The offsets of the characters the page shows for the field (a rich field hides its markers).
export function shownPositions(path, text) {
  const out = [];
  if (!isRich(path)) {
    for (let i = 0; i < text.length; i += 1) out.push(i);
    return out;
  }
  const sink = [];
  inline.toNodes(text, sink);
  for (const { node, start } of sink) for (let i = 0; i < node.nodeValue.length; i += 1) out.push(start + i);
  return out;
}

// [start, end] widened so neither edge is inside a marker, or null when nothing shown is in it.
export function snap(text, start, end, shown) {
  const seen = new Set(shown);
  const n = text.length;
  const edge = (p) => p <= 0 || p >= n || seen.has(p - 1) || seen.has(p);
  let a = start;
  let b = end;
  while (a > 0 && !edge(a)) a -= 1;
  while (b < n && !edge(b)) b += 1;
  for (let p = a; p < b; p += 1) if (seen.has(p)) return [a, b];
  return null;
}

// The place of `label` in `text` after an edit: the nearest occurrence of its words, or null.
function nearest(text, words, near) {
  if (!words) return -1;
  let best = -1;
  for (let at = text.indexOf(words); at >= 0; at = text.indexOf(words, at + 1)) {
    if (best < 0 || Math.abs(at - near) < Math.abs(best - near)) best = at;
  }
  return best;
}

const overlaps = (a, b) => a.path === b.path && a.start < b.end && b.start < a.end;

// Why a new label {path, start, end} cannot be added to the document (an i18n key), or null.
// The label must already be snapped.
export function check(content, label, ignoreId = null) {
  const kind = kindOf(content);
  if (!labelable(label.path, kind)) return 'labels.not_here';
  const text = valueAt(content, label.path);
  if (typeof text !== 'string' || !(label.start >= 0 && label.end <= text.length && label.start < label.end)) return 'labels.nothing';
  if (label.end - label.start > MAX_TEXT) return 'labels.too_long';
  const list = content.labels || [];
  if (list.some((l) => l.id !== ignoreId && overlaps(l, label))) return 'labels.overlap';
  if (list.filter((l) => l.id !== ignoreId).length >= MAX_LABELS) return 'labels.limit';
  return null;
}

// A label placed again on `text` at [start, end], snapped; null when it cannot stay.
function placed(label, text, start, end, path = label.path) {
  if (!(start >= 0 && end <= text.length && start < end)) return null;
  const span = snap(text, start, end, shownPositions(path, text));
  if (!span || span[1] - span[0] > MAX_TEXT) return null;
  const words = text.slice(span[0], span[1]);
  if (label.path === path && label.start === span[0] && label.end === span[1] && label.text === words) return label;
  return { ...label, path, start: span[0], end: span[1], text: words };
}

// Where a label of a field goes when the field's text is now `text`: kept, moved to its words
// (nearest), or null.
function reanchor(label, text, path = label.path) {
  if (typeof text !== 'string') return null;
  if (text.slice(label.start, label.end) === label.text) return placed(label, text, label.start, label.end, path);
  const at = nearest(text, label.text, label.start);
  return at < 0 ? null : placed(label, text, at, at + label.text.length, path);
}

// One field typed in: the labels of that field follow the edit (typing inside a label makes it
// longer; an edit across its edge sends it to its words, or it goes).
function followText(labels, path, before, after) {
  const old = typeof before === 'string' ? before : '';
  const now = typeof after === 'string' ? after : '';
  let p = 0;
  const max = Math.min(old.length, now.length);
  while (p < max && old[p] === now[p]) p += 1;
  let s = 0;
  while (s < max - p && old[old.length - 1 - s] === now[now.length - 1 - s]) s += 1;
  const editEnd = old.length - s;
  const delta = now.length - old.length;
  const out = [];
  let changed = false;
  for (const label of labels) {
    if (label.path !== path) {
      out.push(label);
      continue;
    }
    let next;
    if (label.end <= p) next = placed(label, now, label.start, label.end);
    else if (label.start >= editEnd) next = placed(label, now, label.start + delta, label.end + delta);
    else if (p >= label.start && editEnd <= label.end) next = placed(label, now, label.start, label.end + delta);
    else next = reanchor(label, now);
    if (next !== label) changed = true;
    if (next) out.push(next);
  }
  return changed ? out : labels;
}

const TAG_PATH = /^(sections\.[^.]+\.entries\.[^.]+\.tags\.)(\d+)$/;

// The labels after an operation of the editor (state.js): `before` and `after` are the content
// before and after it, `made` what the operation made ({id} of a split's new item, {index} of
// a new tag). Returns after.labels itself when nothing moved.
export function follow(before, after, op, made = {}) {
  const labels = after.labels;
  if (!Array.isArray(labels) || !labels.length || before === after) return labels;
  if (op.type === 'setText') return followText(labels, op.path, valueAt(before, op.path), valueAt(after, op.path));
  let list = labels;
  // A keyword added or removed: the keywords after it change their index.
  if (op.type === 'addTag' || op.type === 'removeTag') {
    const prefix = `sections.${op.sectionId}.entries.${op.entryId}.tags.`;
    const at = op.type === 'addTag' ? made.index : op.index;
    list = list.flatMap((l) => {
      const m = TAG_PATH.exec(l.path);
      if (!m || m[1] !== prefix) return [l];
      const i = Number(m[2]);
      if (op.type === 'removeTag') {
        if (i === Number(at)) return [];
        return i > at ? [{ ...l, path: prefix + (i - 1) }] : [l];
      }
      return i >= at ? [{ ...l, path: prefix + (i + 1) }] : [l];
    });
  }
  // Enter inside a bullet or a paragraph: the labels of the second part go with it.
  let splitFrom = null;
  let splitTo = null;
  if (op.type === 'splitBullet' && made.id) {
    const base = `sections.${op.sectionId}.entries.${op.entryId}.bullets.`;
    splitFrom = `${base}${op.id}.text`;
    splitTo = `${base}${made.id}.text`;
  } else if (op.type === 'splitParagraph' && made.id) {
    splitFrom = `paragraphs.${op.id}.text`;
    splitTo = `paragraphs.${made.id}.text`;
  }
  const out = [];
  let changed = list !== labels;
  for (const label of list) {
    let next;
    if (label.path === splitFrom) {
      const old = valueAt(before, splitFrom) || '';
      const second = valueAt(after, splitTo) || '';
      const first = valueAt(after, splitFrom) || '';
      const cut = old.length - second.length; // where the second part began in the old text
      if (label.end <= first.length && first.slice(label.start, label.end) === label.text) next = placed(label, first, label.start, label.end);
      else if (label.start >= cut && second.slice(label.start - cut, label.end - cut) === label.text) next = placed(label, second, label.start - cut, label.end - cut, splitTo);
      else next = reanchor(label, first) || reanchor(label, second, splitTo);
    } else {
      next = reanchor(label, valueAt(after, label.path));
    }
    if (next !== label) changed = true;
    if (next) out.push(next);
  }
  // Two labels that now overlap (rare: a re-anchor): the earlier stays.
  const kept = dropOverlaps(out);
  if (kept.length !== out.length) changed = true;
  return changed ? kept : labels;
}

function dropOverlaps(list) {
  const sorted = list.map((l, i) => [l, i]).sort((a, b) => (a[0].path < b[0].path ? -1 : a[0].path > b[0].path ? 1 : a[0].start - b[0].start || a[1] - b[1]));
  const gone = new Set();
  let last = null;
  for (const [l] of sorted) {
    if (last && overlaps(last, l)) gone.add(l);
    else last = l;
  }
  return gone.size ? list.filter((l) => !gone.has(l)) : list;
}

// The document with only labels that hold (a known group when groupIds is given, a field, their
// words, no overlap, at most MAX_LABELS). dropped: how many went.
export function clean(content, groupIds = null) {
  const labels = content && content.labels;
  if (!Array.isArray(labels)) return { content, dropped: 0 };
  const kind = kindOf(content);
  const out = [];
  const ids = new Set();
  for (const label of labels) {
    if (!label || typeof label !== 'object' || typeof label.id !== 'string' || ids.has(label.id)) continue;
    if (groupIds && !groupIds.has(label.group_id)) continue;
    if (!labelable(label.path, kind) || typeof label.text !== 'string' || !Number.isInteger(label.start) || !Number.isInteger(label.end)) continue;
    const next = reanchor(label, valueAt(content, label.path));
    if (!next) continue;
    ids.add(label.id);
    out.push(next);
  }
  const kept = dropOverlaps(out).slice(0, MAX_LABELS);
  const dropped = labels.length - kept.length;
  const same = !dropped && kept.every((l, i) => l === labels[i]);
  return { content: same ? content : { ...content, labels: kept }, dropped };
}

// Every whole-word occurrence of `words` (case ignored) in the labelable fields, snapped, in
// document order.
export function occurrences(content, words) {
  const out = [];
  const needle = String(words || '').toLocaleLowerCase();
  if (!needle.trim()) return out;
  const wordChar = /[\p{L}\p{N}_]/u;
  for (const [path, text] of fieldTexts(content)) {
    const hay = text.toLocaleLowerCase();
    if (hay.length !== text.length) continue; // a case change that moves offsets: left alone
    let shown = null;
    for (let at = hay.indexOf(needle); at >= 0; at = hay.indexOf(needle, at + 1)) {
      const end = at + needle.length;
      if ((at > 0 && wordChar.test(text[at - 1])) || (end < text.length && wordChar.test(text[end]))) continue;
      if (!shown) shown = shownPositions(path, text);
      const span = snap(text, at, end, shown);
      if (span) out.push({ path, start: span[0], end: span[1] });
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Drawing (on screen only)

// The nodes of one field (as render.fieldNodes draws it), with each mark of `marks`
// ({id, start, end, color, group, pending}) wrapped in <span class="lbl ...">.
export function nodes(el, value, marks) {
  const text = typeof value === 'string' ? value : '';
  if (!text) return [];
  const sink = [];
  const holder = document.createElement('span');
  if ('rich' in el.dataset) holder.append(...inline.toNodes(text, sink));
  else {
    const node = document.createTextNode(text);
    sink.push({ node, start: 0 });
    holder.append(node);
  }
  const sorted = marks.slice().sort((a, b) => a.start - b.start);
  for (const { node, start } of sink) {
    const end = start + node.nodeValue.length;
    const here = sorted.filter((m) => m.start < end && m.end > start);
    if (!here.length) continue;
    const parts = [];
    let at = start;
    for (const m of here) {
      const a = Math.max(m.start, start);
      const b = Math.min(m.end, end);
      if (a > at) parts.push(document.createTextNode(node.nodeValue.slice(at - start, a - start)));
      const span = document.createElement('span');
      span.className = `lbl lbl-${m.color}${m.pending ? ' is-pending' : ''}`;
      span.dataset.label = m.id;
      span.dataset.group = m.group;
      span.textContent = node.nodeValue.slice(a - start, b - start);
      parts.push(span);
      at = b;
    }
    if (at < end) parts.push(document.createTextNode(node.nodeValue.slice(at - start)));
    node.replaceWith(...parts);
  }
  return Array.from(holder.childNodes);
}
