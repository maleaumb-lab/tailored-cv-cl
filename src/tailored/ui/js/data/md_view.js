// A note as plain text: paragraphs at blank lines, line breaks kept (CSS pre-wrap).
// Nothing is interpreted: "## title", "**bold**", "<b>" or "<script>" show exactly as typed.

import { h } from '../dom.js';

export function paragraphs(text) {
  return String(text == null ? '' : text)
    .replace(/\r\n?/g, '\n')
    .split(/\n[ \t]*\n/)
    .map((part) => part.replace(/^\n+|\n+$/g, ''))
    .filter((part) => part.trim() !== '');
}

export function renderNoteText(text) {
  return h('div', { class: 'note-text selectable' }, paragraphs(text).map((part) => h('p', { class: 'note-para', text: part })));
}
