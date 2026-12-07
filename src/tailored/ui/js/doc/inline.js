// Inline formatting in résumé text: **bold**, *italic* and [label](url).
//
// toNodes(text) turns a stored text into DOM nodes (text nodes, <strong>, <em>, <a>), built
// with DOM APIs only: the text is never parsed as HTML. fromNode(element) reads an element
// back into stored text (the inverse, for a field edited in place).
//
// Rules:
// - A marker opens only before a non-space character and closes only after one, so "5 * 3"
//   and "a ** b" stay as typed. A marker without its closing pair stays as text.
// - "***x***" is bold and italic. Inside a run of asterisks, "**" closes with the first two
//   stars of the run, except a run of exactly three, where it closes with the last two.
// - A link is [label](url) with no space in the url; the label may hold bold and italic, not
//   another link. Only https:, http: and mailto: become links; anything else
//   (javascript:, data:, file:, a relative url...) stays as plain text, exactly as written.
// - fromNode(wrapper of toNodes(t)) === t for well-formed text.

const SAFE_URL = /^(https?:\/\/|mailto:)[^\s]+$/i;

export function isSafeUrl(url) {
  return typeof url === 'string' && SAFE_URL.test(url);
}

const isSpace = (ch) => ch === undefined || /\s/.test(ch);

function runLength(text, at) {
  let n = 0;
  while (text[at + n] === '*') n += 1;
  return n;
}

// Index of the "**" that closes a bold opened just before `from`, or -1.
function closeBold(text, from) {
  if (isSpace(text[from])) return -1;
  let j = from + 1;
  while (j < text.length) {
    if (text[j] === '*') {
      const run = runLength(text, j);
      if (run >= 2 && !isSpace(text[j - 1])) return run === 3 ? j + 1 : j;
      j += run;
    } else {
      j += 1;
    }
  }
  return -1;
}

// Index of the "*" that closes an italic opened just before `from`, or -1.
// A bold inside the italic is skipped as a whole.
function closeItalic(text, from) {
  if (isSpace(text[from])) return -1;
  let j = from + 1;
  while (j < text.length) {
    if (text[j] !== '*') {
      j += 1;
      continue;
    }
    const run = runLength(text, j);
    if (run === 1 || run === 3) {
      if (!isSpace(text[j - 1])) return j;
      j += run;
    } else if (run === 2) {
      const end = closeBold(text, j + 2);
      j = end < 0 ? j + 2 : end + 2;
    } else {
      j += run;
    }
  }
  return -1;
}

// {label, url, end} for a [label](url) starting at `at`, or null.
function matchLink(text, at) {
  let depth = 0;
  let close = -1;
  for (let j = at + 1; j < text.length; j += 1) {
    if (text[j] === '[') depth += 1;
    else if (text[j] === ']') {
      if (depth === 0) {
        close = j;
        break;
      }
      depth -= 1;
    } else if (text[j] === '\n') return null;
  }
  if (close <= at + 1 || text[close + 1] !== '(') return null;
  let parens = 0;
  for (let j = close + 2; j < text.length; j += 1) {
    const ch = text[j];
    if (/\s/.test(ch)) return null;
    if (ch === '(') parens += 1;
    else if (ch === ')') {
      if (parens === 0) {
        return { label: text.slice(at + 1, close), url: text.slice(close + 2, j), end: j + 1 };
      }
      parens -= 1;
    }
  }
  return null;
}

function parse(text, allowLinks) {
  const out = [];
  let buffer = '';
  const flush = () => {
    if (buffer) out.push(document.createTextNode(buffer));
    buffer = '';
  };
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === '[' && allowLinks) {
      const link = matchLink(text, i);
      if (link && isSafeUrl(link.url)) {
        flush();
        const a = document.createElement('a');
        a.setAttribute('href', link.url);
        a.setAttribute('rel', 'noopener noreferrer');
        for (const node of parse(link.label, false)) a.appendChild(node);
        out.push(a);
        i = link.end;
        continue;
      }
    }
    if (ch === '*') {
      const run = runLength(text, i);
      if (run >= 2) {
        const end = closeBold(text, i + 2);
        if (end > 0) {
          flush();
          const strong = document.createElement('strong');
          for (const node of parse(text.slice(i + 2, end), allowLinks)) strong.appendChild(node);
          out.push(strong);
          i = end + 2;
          continue;
        }
      } else {
        const end = closeItalic(text, i + 1);
        if (end > 0) {
          flush();
          const em = document.createElement('em');
          for (const node of parse(text.slice(i + 1, end), allowLinks)) em.appendChild(node);
          out.push(em);
          i = end + 1;
          continue;
        }
      }
      // Not a marker: keep the whole run as text, so "**" is never split into two "*".
      buffer += text.slice(i, i + run);
      i += run;
      continue;
    }
    buffer += ch;
    i += 1;
  }
  flush();
  return out;
}

export function toNodes(text) {
  return parse(typeof text === 'string' ? text : '', true);
}

// ---------------------------------------------------------------------------
// Back from the DOM

const SKIPPED = new Set(['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT', 'IMG', 'SVG', 'svg', 'IFRAME', 'OBJECT', 'VIDEO', 'AUDIO', 'CANVAS']);

// Wrap `inner` in markers, keeping its leading and trailing spaces outside them
// ("**bold **" would not read back as bold). Empty formatting gives nothing.
function marked(inner, open, close) {
  const match = /^(\s*)([\s\S]*?)(\s*)$/.exec(inner);
  if (!match[2]) return inner;
  return `${match[1]}${open}${match[2]}${close}${match[3]}`;
}

function read(node, state) {
  if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
  if (node.nodeType !== Node.ELEMENT_NODE) return '';
  const tag = node.tagName.toUpperCase();
  if (SKIPPED.has(node.tagName) || SKIPPED.has(tag)) return '';
  if (tag === 'BR') return '\n';
  if ((tag === 'STRONG' || tag === 'B') && !state.bold) {
    return marked(children(node, { ...state, bold: true }), '**', '**');
  }
  if ((tag === 'EM' || tag === 'I') && !state.italic) {
    return marked(children(node, { ...state, italic: true }), '*', '*');
  }
  if (tag === 'A' && !state.link) {
    const href = node.getAttribute('href');
    const label = children(node, { ...state, link: true });
    if (isSafeUrl(href) && label.trim()) return `[${label}](${href})`;
    return label;
  }
  return children(node, state);
}

function children(node, state) {
  let out = '';
  for (const child of node.childNodes) out += read(child, state);
  return out;
}

// The stored text of an element's content (the element's own tag is not read).
export function fromNode(node) {
  if (!node) return '';
  if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
  return children(node, { bold: false, italic: false, link: false });
}
