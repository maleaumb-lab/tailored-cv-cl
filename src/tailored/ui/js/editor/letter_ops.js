// The editing operations of a cover letter, for state.js (which keeps undo, redo, merging of
// typing and the saved marker for both kinds of document). Each operation takes the content
// and returns {content, changed, made?}: `changed` is the letter block drawn again
// (render_letter.LETTER_BLOCKS: sender, recipient, date, subject, greeting, body, signoff).
//
//   setText {path}      sender.name, sender.title, sender.contacts.<id>.label|url|type,
//                       recipient.lines.<id>.text, place_date, subject, greeting,
//                       paragraphs.<id>.text, closing, signature.name
//   addParagraph {afterId, text?} -> {id}     removeParagraph {id} (never the last one)
//   moveParagraph {id, toIndex}   toggleParagraph {id} (hide or show)
//   splitParagraph {id, before, after} -> {id}   (Enter inside a paragraph)
//   addLine {afterId, text?} -> {id}   removeLine {id}   moveLine {id, toIndex}
//   splitLine {id, before, after} -> {id}          (the recipient's address lines)
//   toggleBlock {block}  "recipient" or "subject" on or off the page (content.hidden_blocks)
//   addContact {afterId, contactType?} -> {id}   removeContact {id}   moveContact {id, toIndex}
// (afterId: omitted = at the end, null = at the start, an id = after that one.)
//
// The limits are letter_content.py's (tests/test_editor_hooks.py compares them).

export const LETTER_LIMITS = {
  paragraphs: 12,
  lines: 8,
  contacts: 12,
  text: 2000,
  title: 200,
};

export const HIDEABLE = ['recipient', 'subject'];

const TEXT_BLOCKS = { place_date: 'date', subject: 'subject', greeting: 'greeting', closing: 'signoff' };

export function collectLetterIds(content, used) {
  for (const c of content.sender.contacts) used.add(c.id);
  for (const line of content.recipient.lines) used.add(line.id);
  for (const p of content.paragraphs) used.add(p.id);
}

// tools: {newId, refuse, checkText, replaceAt, insertAt, removeAt, moveTo, indexById,
//         insertIndex, moveIndex, contactTypes}
export function createLetterOps(tools) {
  const { newId, refuse, replaceAt, insertAt, removeAt, moveTo, indexById, insertIndex, moveIndex } = tools;
  const text = (value) => tools.checkText(value, LETTER_LIMITS.text);
  const title = (value) => tools.checkText(value, LETTER_LIMITS.title);

  const withSender = (c, fn) => ({ ...c, sender: fn(c.sender) });
  const withLines = (c, fn) => ({ ...c, recipient: { ...c.recipient, lines: fn(c.recipient.lines) } });
  const withParagraphs = (c, fn) => ({ ...c, paragraphs: fn(c.paragraphs) });

  function setText(c, path, value) {
    if (typeof path !== 'string') refuse('editor.not_found');
    const parts = path.split('.');
    if (parts.length === 1 && Object.prototype.hasOwnProperty.call(TEXT_BLOCKS, parts[0])) {
      title(value);
      return [{ ...c, [parts[0]]: value }, TEXT_BLOCKS[parts[0]]];
    }
    if (path === 'signature.name') {
      title(value);
      return [{ ...c, signature: { ...c.signature, name: value } }, 'signoff'];
    }
    if (parts[0] === 'sender') {
      if (parts.length === 2 && (parts[1] === 'name' || parts[1] === 'title')) {
        title(value);
        return [withSender(c, (s) => ({ ...s, [parts[1]]: value })), 'sender'];
      }
      if (parts.length === 4 && parts[1] === 'contacts') {
        const ci = indexById(c.sender.contacts, parts[2]);
        const key = parts[3];
        if (key === 'label') title(value);
        else if (key === 'url') text(value);
        else if (key === 'type') {
          if (!tools.contactTypes.includes(value)) refuse('editor.bad_value');
        } else refuse('editor.not_found');
        return [withSender(c, (s) => ({ ...s, contacts: replaceAt(s.contacts, ci, { ...s.contacts[ci], [key]: value }) })), 'sender'];
      }
    }
    if (parts.length === 4 && parts[0] === 'recipient' && parts[1] === 'lines' && parts[3] === 'text') {
      const li = indexById(c.recipient.lines, parts[2]);
      title(value);
      return [withLines(c, (lines) => replaceAt(lines, li, { ...lines[li], text: value })), 'recipient'];
    }
    if (parts.length === 3 && parts[0] === 'paragraphs' && parts[2] === 'text') {
      const pi = indexById(c.paragraphs, parts[1]);
      text(value);
      return [withParagraphs(c, (list) => replaceAt(list, pi, { ...list[pi], text: value })), 'body'];
    }
    return refuse('editor.not_found');
  }

  return {
    setText,
    addParagraph(c, op) {
      if (c.paragraphs.length >= LETTER_LIMITS.paragraphs) refuse('letter.limit.paragraphs', { max: LETTER_LIMITS.paragraphs });
      const at = insertIndex(c.paragraphs, op.afterId);
      const paragraph = { id: newId(), text: op.text === undefined ? '' : text(op.text), hidden: false };
      return { content: withParagraphs(c, (list) => insertAt(list, at, paragraph)), changed: 'body', made: { id: paragraph.id } };
    },
    removeParagraph(c, op) {
      const pi = indexById(c.paragraphs, op.id);
      if (c.paragraphs.length <= 1) refuse('letter.last_paragraph');
      return { content: withParagraphs(c, (list) => removeAt(list, pi)), changed: 'body' };
    },
    moveParagraph(c, op) {
      const pi = indexById(c.paragraphs, op.id);
      return { content: withParagraphs(c, (list) => moveTo(list, pi, moveIndex(op.toIndex))), changed: 'body' };
    },
    toggleParagraph(c, op) {
      const pi = indexById(c.paragraphs, op.id);
      return { content: withParagraphs(c, (list) => replaceAt(list, pi, { ...list[pi], hidden: !list[pi].hidden })), changed: 'body' };
    },
    splitParagraph(c, op) {
      const pi = indexById(c.paragraphs, op.id);
      if (c.paragraphs.length >= LETTER_LIMITS.paragraphs) refuse('letter.limit.paragraphs', { max: LETTER_LIMITS.paragraphs });
      text(op.before);
      text(op.after);
      const paragraph = { id: newId(), text: op.after, hidden: false };
      const list = insertAt(replaceAt(c.paragraphs, pi, { ...c.paragraphs[pi], text: op.before }), pi + 1, paragraph);
      return { content: { ...c, paragraphs: list }, changed: 'body', made: { id: paragraph.id } };
    },
    addLine(c, op) {
      if (c.recipient.lines.length >= LETTER_LIMITS.lines) refuse('letter.limit.lines', { max: LETTER_LIMITS.lines });
      const at = insertIndex(c.recipient.lines, op.afterId);
      const line = { id: newId(), text: op.text === undefined ? '' : title(op.text) };
      return { content: withLines(c, (lines) => insertAt(lines, at, line)), changed: 'recipient', made: { id: line.id } };
    },
    removeLine(c, op) {
      const li = indexById(c.recipient.lines, op.id);
      return { content: withLines(c, (lines) => removeAt(lines, li)), changed: 'recipient' };
    },
    moveLine(c, op) {
      const li = indexById(c.recipient.lines, op.id);
      return { content: withLines(c, (lines) => moveTo(lines, li, moveIndex(op.toIndex))), changed: 'recipient' };
    },
    splitLine(c, op) {
      const li = indexById(c.recipient.lines, op.id);
      if (c.recipient.lines.length >= LETTER_LIMITS.lines) refuse('letter.limit.lines', { max: LETTER_LIMITS.lines });
      title(op.before);
      title(op.after);
      const line = { id: newId(), text: op.after };
      return { content: withLines(c, (lines) => insertAt(replaceAt(lines, li, { ...lines[li], text: op.before }), li + 1, line)), changed: 'recipient', made: { id: line.id } };
    },
    toggleBlock(c, op) {
      if (!HIDEABLE.includes(op.block)) refuse('editor.bad_value');
      const hidden = Array.isArray(c.hidden_blocks) ? c.hidden_blocks : [];
      const next = hidden.includes(op.block) ? hidden.filter((b) => b !== op.block) : hidden.concat(op.block);
      const { hidden_blocks: old, ...rest } = c;
      // A letter with every block shown has no "hidden_blocks" (as a new letter).
      return { content: next.length ? { ...rest, hidden_blocks: next } : rest, changed: op.block };
    },
    addContact(c, op) {
      const contacts = c.sender.contacts;
      if (contacts.length >= LETTER_LIMITS.contacts) refuse('editor.limit.contacts', { max: LETTER_LIMITS.contacts });
      const type = op.contactType === undefined ? 'other' : op.contactType;
      if (!tools.contactTypes.includes(type)) refuse('editor.bad_value');
      const contact = { id: newId(), type, label: '', url: '' };
      const at = insertIndex(contacts, op.afterId);
      return { content: withSender(c, (s) => ({ ...s, contacts: insertAt(s.contacts, at, contact) })), changed: 'sender', made: { id: contact.id } };
    },
    removeContact(c, op) {
      const ci = indexById(c.sender.contacts, op.id);
      return { content: withSender(c, (s) => ({ ...s, contacts: removeAt(s.contacts, ci) })), changed: 'sender' };
    },
    moveContact(c, op) {
      const ci = indexById(c.sender.contacts, op.id);
      return { content: withSender(c, (s) => ({ ...s, contacts: moveTo(s.contacts, ci, moveIndex(op.toIndex)) })), changed: 'sender' };
    },
  };
}
