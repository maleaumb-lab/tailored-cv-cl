// Cover letter content + template -> DOM, for the editor (on screen), the history preview and
// print.html (PDF). render.js hands a letter (content.kind === 'letter') to this module, so
// renderDocument, renderBlock, updateBlock and layoutPages work for both kinds.
//
// The sheet is the résumé's (div.doc-sheet, A4, the same @page margins and page layout) with
// the class doc-letter; its one column (.doc-body.doc-flow) holds these blocks, each with a
// data-id, in this order (LETTER_BLOCKS):
//   sender     header.doc-header.lt-sender: the name (surname bold, as on the résumé), the title
//              line and the contacts (Classic: under a rule; Modern: on a tinted band)
//   recipient  the address lines: on the right for a French letter, on the left for an English one
//   date       "Lyon, 8 December 2026" (on the right in French)
//   subject    hidden in reading when empty
//   greeting
//   body       the paragraphs, each its own unbreakable unit (data-id = the paragraph id)
//   signoff    the closing and the signature name
// "recipient" and "subject" can be left off the page (content.hidden_blocks); a hidden
// paragraph has "hidden": true. With showHidden (the editor) they are drawn dimmed.
// Every text field carries data-path ("sender.name", "sender.contacts.<id>.label",
// "recipient.lines.<id>.text", "place_date", "subject", "greeting", "paragraphs.<id>.text",
// "closing", "signature.name"); the paragraphs carry data-rich (bold, italic, links).

import { h } from '../dom.js';
import * as inline from './inline.js';
import * as templates from './templates.js';
import { applyStyle } from './typography.js';
import { field, link, nameField } from './render.js';

export const LETTER_BLOCKS = ['sender', 'recipient', 'date', 'subject', 'greeting', 'body', 'signoff'];
export const HIDEABLE_BLOCKS = ['recipient', 'subject'];

const isHidden = (content, block) => Array.isArray(content.hidden_blocks) && content.hidden_blocks.includes(block);

function contactItem(contact, ctx) {
  const value = field('span', 'doc-contact-value', `sender.contacts.${contact.id}.label`, 'label', contact.label, ctx, 'doc.field.contact');
  if (!value) return null;
  if (!ctx.editable && inline.isSafeUrl(contact.url)) {
    const text = value.textContent;
    value.textContent = '';
    value.appendChild(link(contact.url, text));
  }
  const word = templates.docWord(contact.type, ctx.language);
  return h('li', { class: 'doc-contact', 'data-id': contact.id, 'data-type': contact.type },
    word ? h('span', { class: 'doc-contact-label', text: word }) : null,
    value);
}

function senderBlock(content, ctx) {
  const sender = content.sender;
  const contacts = sender.contacts.map((c) => contactItem(c, ctx)).filter(Boolean);
  return h('header', { class: 'doc-header lt-sender doc-keep', 'data-id': 'sender' },
    nameField(sender.name, ctx, 'sender.name'),
    field('p', 'lt-sender-title', 'sender.title', 'title', sender.title, ctx, 'letter.field.title'),
    h('ul', { class: 'doc-contacts', 'data-id': 'contacts' }, contacts));
}

function hiddenClass(hidden) {
  return hidden ? ' is-hidden' : '';
}

function recipientBlock(content, ctx) {
  const hidden = isHidden(content, 'recipient');
  if (hidden && !ctx.showHidden) return null;
  const lines = content.recipient.lines
    .map((line) => {
      const el = field('p', 'lt-recipient-line', `recipient.lines.${line.id}.text`, 'line', line.text, ctx, 'letter.field.recipient_line');
      if (el) el.dataset.id = line.id;
      return el;
    })
    .filter(Boolean);
  if (!lines.length && !ctx.editable) return null;
  return h('div', { class: `lt-address doc-keep${hiddenClass(hidden)}`, 'data-id': 'recipient' },
    h('div', { class: 'lt-recipient' }, lines));
}

function dateBlock(content, ctx) {
  const el = field('p', 'lt-date doc-keep', 'place_date', 'place_date', content.place_date, ctx, 'letter.field.place_date');
  if (el) el.dataset.id = 'date';
  return el;
}

function subjectBlock(content, ctx) {
  const hidden = isHidden(content, 'subject');
  if (hidden && !ctx.showHidden) return null;
  const el = field('p', `lt-subject doc-keep${hiddenClass(hidden)}`, 'subject', 'subject', content.subject, ctx, 'letter.field.subject');
  if (el) el.dataset.id = 'subject';
  return el;
}

function greetingBlock(content, ctx) {
  const el = field('p', 'lt-greeting doc-keep', 'greeting', 'greeting', content.greeting, ctx, 'letter.field.greeting');
  if (el) el.dataset.id = 'greeting';
  return el;
}

function bodyBlock(content, ctx) {
  const paragraphs = content.paragraphs
    .filter((p) => !p.hidden || ctx.showHidden)
    .map((p) => {
      const el = field('p', `lt-paragraph doc-keep${hiddenClass(p.hidden)}`, `paragraphs.${p.id}.text`, 'paragraph', p.text, ctx, 'letter.field.paragraph', true);
      if (el) el.dataset.id = p.id;
      return el;
    })
    .filter(Boolean);
  return h('div', { class: 'lt-paragraphs', 'data-id': 'body' }, paragraphs);
}

function signoffBlock(content, ctx) {
  const closing = field('p', 'lt-closing', 'closing', 'closing', content.closing, ctx, 'letter.field.closing');
  const signature = field('p', 'lt-signature', 'signature.name', 'signature', content.signature.name, ctx, 'letter.field.signature');
  if (!closing && !signature) return null;
  return h('div', { class: 'lt-signoff doc-keep', 'data-id': 'signoff' }, closing, signature);
}

const BUILDERS = {
  sender: senderBlock,
  recipient: recipientBlock,
  date: dateBlock,
  subject: subjectBlock,
  greeting: greetingBlock,
  body: bodyBlock,
  signoff: signoffBlock,
};

export function renderLetter(content, ctx) {
  const sheet = h('div', {
    class: `doc-sheet doc-letter doc-tpl-${ctx.tpl.key}${ctx.editable ? ' is-editable' : ''}`,
    'data-template': ctx.tpl.key,
    'data-kind': 'letter',
    lang: ctx.language,
  });
  applyStyle(sheet, content); // the letter's fonts per part (custom properties, doc.css)
  const blocks = LETTER_BLOCKS.map((id) => BUILDERS[id](content, ctx)).filter(Boolean);
  sheet.appendChild(h('div', { class: `doc-body doc-flow lt-body lt-lang-${ctx.language}` }, blocks));
  return sheet;
}

// One block (an id of LETTER_BLOCKS, or "contacts" for the sender's contacts, drawn with it).
export function renderLetterBlock(content, ctx, blockId) {
  const id = blockId === 'contacts' ? 'sender' : blockId;
  return Object.prototype.hasOwnProperty.call(BUILDERS, id) ? BUILDERS[id](content, ctx) : null;
}

// The block drawn again in place: replaced, or put back where it belongs (a shown block that
// was hidden), or removed (a block that is no longer shown). The element, or null.
export function updateLetterBlock(sheet, content, ctx, blockId) {
  const id = blockId === 'contacts' ? 'sender' : blockId;
  if (!LETTER_BLOCKS.includes(id)) return null;
  const flow = sheet.querySelector('.lt-body');
  const old = flow ? flow.querySelector(`:scope > [data-id="${id}"]`) : null;
  const el = renderLetterBlock(content, ctx, id);
  if (old && el) {
    old.replaceWith(el);
    return el;
  }
  if (old) old.remove();
  if (!el || !flow) return null;
  let before = null;
  for (const next of LETTER_BLOCKS.slice(LETTER_BLOCKS.indexOf(id) + 1)) {
    before = flow.querySelector(`:scope > [data-id="${next}"]`);
    if (before) break;
  }
  flow.insertBefore(el, before);
  return el;
}

// The words of the letter's body (its shown paragraphs), as a reader counts them: the inline
// markers are not words, a link counts by its label, "30 %" is one word.
export function wordCount(content) {
  if (!content || !Array.isArray(content.paragraphs)) return 0;
  const texts = content.paragraphs.filter((p) => !p.hidden).map((p) => {
    const holder = document.createElement('span');
    for (const node of inline.toNodes(p.text || '')) holder.appendChild(node);
    return holder.textContent;
  });
  return texts.join(' ').split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
}
