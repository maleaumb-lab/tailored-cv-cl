// Text fields edited in place: where the caret is, and bold, italic and links on a selection.
//
// A field's visible text is its text nodes in order, each <br> counting as one "\n" (what
// inline.fromNode reads). Offsets are positions in that text; they stay the same when the
// field is drawn again from its stored text, so the caret and the selection survive it.
//
// Formatting works on character runs, not on the browser's editing commands (which differ
// between WebKit versions): the field is read as runs {text, bold, italic, href}, the runs in
// the selection are changed, and the runs are written back as stored text through
// inline.fromNode. The result is checked by drawing it again: if the stored text would not
// read back as the same visible text (a bold word touching an italic one: "**a***b*"), the
// change is refused (null).

import * as inline from '../doc/inline.js';

const SKIPPED = new Set(['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT', 'IMG', 'SVG', 'IFRAME', 'OBJECT', 'VIDEO', 'AUDIO', 'CANVAS']);

function visibleLength(node) {
  if (node.nodeType === Node.TEXT_NODE) return node.nodeValue.length;
  if (node.nodeType !== Node.ELEMENT_NODE && node.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return 0;
  if (node.nodeType === Node.ELEMENT_NODE) {
    const tag = node.tagName.toUpperCase();
    if (SKIPPED.has(tag)) return 0;
    if (tag === 'BR') return 1;
  }
  let n = 0;
  for (const child of node.childNodes) n += visibleLength(child);
  return n;
}

function offsetOf(field, node, offset) {
  const range = document.createRange();
  range.setStart(field, 0);
  range.setEnd(node, offset);
  return visibleLength(range.cloneContents());
}

// {start, end} of the selection inside `field`, or null when the selection is elsewhere.
export function selectionOffsets(field) {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) return null;
  const range = sel.getRangeAt(0);
  if (!field.contains(range.startContainer) || !field.contains(range.endContainer)) return null;
  return { start: offsetOf(field, range.startContainer, range.startOffset), end: offsetOf(field, range.endContainer, range.endOffset) };
}

// The DOM position of a visible-text offset.
function positionOf(field, offset) {
  let seen = 0;
  const walker = document.createTreeWalker(field, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  let node = walker.nextNode();
  while (node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const len = node.nodeValue.length;
      if (offset <= seen + len) return [node, offset - seen];
      seen += len;
    } else if (node.tagName.toUpperCase() === 'BR') {
      if (offset <= seen) return [node.parentNode, Array.prototype.indexOf.call(node.parentNode.childNodes, node)];
      seen += 1;
    }
    node = walker.nextNode();
  }
  return [field, field.childNodes.length];
}

export function setSelectionOffsets(field, start, end = start) {
  const total = visibleLength(field);
  const range = document.createRange();
  const [sn, so] = positionOf(field, Math.max(0, Math.min(total, start)));
  const [en, eo] = positionOf(field, Math.max(0, Math.min(total, end)));
  range.setStart(sn, so);
  range.setEnd(en, eo);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

// The stored text of a part of a field: from its start to the caret, or from the caret on.
export function textBefore(field, offset) {
  const range = document.createRange();
  range.setStart(field, 0);
  const [n, o] = positionOf(field, offset);
  range.setEnd(n, o);
  return fragmentText(range.cloneContents());
}

export function textAfter(field, offset) {
  const range = document.createRange();
  const [n, o] = positionOf(field, offset);
  range.setStart(n, o);
  range.setEnd(field, field.childNodes.length);
  return fragmentText(range.cloneContents());
}

function fragmentText(fragment) {
  const holder = document.createElement('span');
  holder.appendChild(fragment);
  return inline.fromNode(holder);
}

// ---------------------------------------------------------------------------
// Runs

function runsOf(field) {
  const runs = [];
  const walk = (node, marks) => {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.nodeValue) runs.push({ text: node.nodeValue, ...marks });
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const tag = node.tagName.toUpperCase();
    if (SKIPPED.has(tag)) return;
    if (tag === 'BR') {
      runs.push({ text: '\n', ...marks });
      return;
    }
    const next = { ...marks };
    if (tag === 'STRONG' || tag === 'B') next.bold = true;
    if (tag === 'EM' || tag === 'I') next.italic = true;
    if (tag === 'A' && !marks.href && inline.isSafeUrl(node.getAttribute('href'))) next.href = node.getAttribute('href');
    for (const child of node.childNodes) walk(child, next);
  };
  for (const child of field.childNodes) walk(child, { bold: false, italic: false, href: null });
  return runs;
}

// One run per character, so a range can be changed character by character.
function chars(field) {
  const out = [];
  for (const run of runsOf(field)) {
    for (const ch of Array.from(run.text)) out.push({ text: ch, bold: run.bold, italic: run.italic, href: run.href });
  }
  return out;
}

// Array.from splits by code point; offsets count UTF-16 units: map one to the other.
function charIndex(list, offset) {
  let units = 0;
  for (let i = 0; i < list.length; i += 1) {
    if (units >= offset) return i;
    units += list[i].text.length;
  }
  return list.length;
}

function groupBy(list, key) {
  const groups = [];
  for (const item of list) {
    const last = groups[groups.length - 1];
    if (last && last.value === item[key]) last.items.push(item);
    else groups.push({ value: item[key], items: [item] });
  }
  return groups;
}

function build(list) {
  const holder = document.createElement('span');
  for (const linkGroup of groupBy(list, 'href')) {
    const linkParent = linkGroup.value ? document.createElement('a') : holder;
    if (linkGroup.value) {
      linkParent.setAttribute('href', linkGroup.value);
      holder.appendChild(linkParent);
    }
    for (const boldGroup of groupBy(linkGroup.items, 'bold')) {
      const boldParent = boldGroup.value ? linkParent.appendChild(document.createElement('strong')) : linkParent;
      for (const italicGroup of groupBy(boldGroup.items, 'italic')) {
        const italicParent = italicGroup.value ? boldParent.appendChild(document.createElement('em')) : boldParent;
        italicParent.appendChild(document.createTextNode(italicGroup.items.map((c) => c.text).join('')));
      }
    }
  }
  return holder;
}

function visibleTextOf(nodes) {
  const holder = document.createElement('span');
  for (const node of nodes) holder.appendChild(node);
  return runsOf(holder).map((r) => r.text).join('');
}

// Stored text for `list`, or null when it would not read back as the same visible text.
function store(list) {
  const text = inline.fromNode(build(list));
  const expected = list.map((c) => c.text).join('');
  return visibleTextOf(inline.toNodes(text)) === expected ? text : null;
}

// Marks over [start, end): {bold, italic} true when every character has it; href of a link
// the range touches (or null).
export function marksIn(field, start, end) {
  const list = chars(field);
  const part = list.slice(charIndex(list, start), charIndex(list, end)).filter((c) => c.text !== '\n');
  const linked = part.find((c) => c.href);
  return {
    bold: part.length > 0 && part.every((c) => c.bold),
    italic: part.length > 0 && part.every((c) => c.italic),
    href: linked ? linked.href : null,
  };
}

// Bold or italic on [start, end): on, unless every character already has it (then off).
// Returns the new stored text, or null when nothing can change.
export function toggleMark(field, start, end, mark) {
  const list = chars(field);
  const a = charIndex(list, start);
  const b = charIndex(list, end);
  if (b <= a) return null;
  const part = list.slice(a, b);
  const on = !part.filter((c) => c.text !== '\n').every((c) => c[mark]);
  for (const c of part) c[mark] = on;
  return store(list);
}

// A link on [start, end), or with href null, no link on every link the range touches.
export function setLink(field, start, end, href) {
  const list = chars(field);
  const a = charIndex(list, start);
  const b = charIndex(list, end);
  if (href) {
    if (b <= a) return null;
    for (let i = a; i < b; i += 1) list[i].href = href;
  } else {
    const touched = new Set(list.slice(a, Math.max(b, a + 1)).map((c) => c.href).filter(Boolean));
    if (!touched.size) return null;
    // the whole link the range sits in, not only the selected letters
    let lo = a;
    while (lo > 0 && touched.has(list[lo - 1].href)) lo -= 1;
    let hi = Math.max(b, a + 1);
    while (hi < list.length && touched.has(list[hi].href)) hi += 1;
    for (let i = lo; i < hi; i += 1) list[i].href = null;
  }
  return store(list);
}
