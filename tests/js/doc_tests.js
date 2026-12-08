// Tests for the résumé renderer: inline formatting, templates, render, page layout.
import { test, assert, assertEqual, run } from './harness.js';
import * as inline from '/js/doc/inline.js';
import * as templates from '/js/doc/templates.js';
import * as render from '/js/doc/render.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en'); // placeholders and page labels are interface strings
const sample = await (await fetch('/fixtures/sample_resume.json')).json();
const copy = (value) => JSON.parse(JSON.stringify(value));
const LONG_PARAGRAPH = Array.from({ length: 13 }, (_, i) => `Invented sentence number ${i + 1} about export sales, distributor networks, pricing reviews and trade fairs across several markets.`).join(' ');

function wrap(nodes) {
  const span = document.createElement('span');
  for (const node of nodes) span.appendChild(node);
  return span;
}

// ---------- inline ----------

const tags = (nodes) => nodes.map((n) => (n.nodeType === Node.TEXT_NODE ? '#text' : n.tagName.toLowerCase()));

test('inline: plain text is one text node', () => {
  const nodes = inline.toNodes('Grew revenue by 30 %.');
  assertEqual(tags(nodes), ['#text']);
  assertEqual(nodes[0].textContent, 'Grew revenue by 30 %.');
});

test('inline: bold', () => {
  const nodes = inline.toNodes('Grew **revenue** fast');
  assertEqual(tags(nodes), ['#text', 'strong', '#text']);
  assertEqual(nodes[1].textContent, 'revenue');
});

test('inline: italic', () => {
  const nodes = inline.toNodes('the *inside sales* team');
  assertEqual(tags(nodes), ['#text', 'em', '#text']);
  assertEqual(nodes[1].textContent, 'inside sales');
});

test('inline: link with an allowed scheme', () => {
  for (const url of ['https://example.com/a', 'http://example.com', 'mailto:a@example.com']) {
    const nodes = inline.toNodes(`see [the forum](${url}).`);
    assertEqual(tags(nodes), ['#text', 'a', '#text'], url);
    assertEqual(nodes[1].getAttribute('href'), url);
    assertEqual(nodes[1].textContent, 'the forum');
  }
});

test('inline: bold inside a link', () => {
  const nodes = inline.toNodes('[**Lyon** Export Forum](https://example.com/f)');
  assertEqual(tags(nodes), ['a']);
  assertEqual(tags(Array.from(nodes[0].childNodes)), ['strong', '#text']);
  assertEqual(nodes[0].querySelector('strong').textContent, 'Lyon');
});

test('inline: bold and italic together', () => {
  const nodes = inline.toNodes('a ***b*** c');
  assertEqual(tags(nodes), ['#text', 'strong', '#text']);
  assertEqual(tags(Array.from(nodes[1].childNodes)), ['em']);
});

test('inline: unbalanced markers stay as text', () => {
  for (const text of ['a **b', 'a *b', '5 * 3 = 15', '** b**', '[label](https://x', '[label]', 'a ** b', '*']) {
    const node = wrap(inline.toNodes(text));
    assertEqual(node.querySelectorAll('*').length, 0, text);
    assertEqual(node.textContent, text, text);
  }
});

test('inline: javascript: and other schemes render as plain text', () => {
  for (const text of ['[x](javascript:alert(1))', '[x](JavaScript:alert(1))', '[x](data:text/html,hi)', '[x](file:///etc)', '[x](vbscript:x)', '[x](//example.com)']) {
    const node = wrap(inline.toNodes(text));
    assertEqual(node.querySelectorAll('a').length, 0, text);
    assertEqual(node.textContent, text, text);
  }
});

test('inline: markup in the text is never parsed as HTML', () => {
  const node = wrap(inline.toNodes('<img src=x onerror=alert(1)> **<b>x</b>**'));
  assertEqual(node.querySelectorAll('img, b').length, 0);
  assertEqual(node.querySelector('strong').textContent, '<b>x</b>');
});

test('inline: round trip for well-formed input', () => {
  const texts = [
    '',
    'plain',
    'Grew **revenue** by *30 %* in [Lyon](https://example.com/lyon).',
    '[**Lyon** Export *Forum*](https://example.com/f?a=1&b=2)',
    'a ***b*** c',
    '**a** and **b**',
    'Line one\nline two',
    'Émoji 🚀 and accents: déjà vu, naïve',
    'a **b',
    '[x](javascript:alert(1))',
    'see [Foo (bar)](https://en.example.org/wiki/Foo_(bar))',
  ];
  for (const text of texts) {
    assertEqual(inline.fromNode(wrap(inline.toNodes(text))), text, text);
  }
});

test('inline: an italic around a bold, and a bold around an italic', () => {
  let nodes = inline.toNodes('*a **b** c* d');
  assertEqual(tags(nodes), ['em', '#text']);
  assertEqual(tags(Array.from(nodes[0].childNodes)), ['#text', 'strong', '#text']);
  nodes = inline.toNodes('**a *b* c** d *e*');
  assertEqual(tags(nodes), ['strong', '#text', 'em']);
  assertEqual(tags(Array.from(nodes[0].childNodes)), ['#text', 'em', '#text']);
  nodes = inline.toNodes('*a **b c* d');
  assertEqual(tags(nodes), ['em', '#text']);
  assertEqual(nodes[0].textContent, 'a **b c');
});

test('inline: many unbalanced markers parse quickly and stay as text', () => {
  const text = '*a **b '.repeat(Math.ceil(2000 / 7)).slice(0, 2000);
  inline.toNodes(text); // warm up
  const started = performance.now();
  const nodes = inline.toNodes(text);
  const took = performance.now() - started;
  assert(took < 50, `2,000 characters took ${took.toFixed(1)} ms`);
  assertEqual(wrap(nodes).textContent.length > 0, true);
  for (const unit of ['**a *b ', '[a *b **c ', '***a ']) {
    const many = unit.repeat(Math.ceil(2000 / unit.length)).slice(0, 2000);
    const t0 = performance.now();
    inline.toNodes(many);
    const spent = performance.now() - t0;
    assert(spent < 50, `${JSON.stringify(unit)} x2000 chars took ${spent.toFixed(1)} ms`);
  }
});

test('inline: fromNode reads b, i and a[href], keeps other text, drops scripts', () => {
  const div = document.createElement('div');
  const b = document.createElement('b');
  b.textContent = 'bold';
  const i = document.createElement('i');
  i.textContent = 'it';
  const a = document.createElement('a');
  a.setAttribute('href', 'https://example.com');
  a.textContent = 'link';
  const span = document.createElement('span');
  span.textContent = ' plain';
  const script = document.createElement('script');
  script.textContent = 'alert(1)';
  const bad = document.createElement('a');
  bad.setAttribute('href', 'javascript:alert(1)');
  bad.textContent = ' bad';
  div.append(b, ' ', i, ' ', a, span, script, bad);
  assertEqual(inline.fromNode(div), '**bold** *it* [link](https://example.com) plain bad');
});

test('inline: fromNode keeps spaces outside the markers', () => {
  const div = document.createElement('div');
  const strong = document.createElement('strong');
  strong.textContent = 'bold ';
  div.append('a ', strong, 'b');
  assertEqual(inline.fromNode(div), 'a **bold** b');
  const empty = document.createElement('div');
  empty.append('x', document.createElement('strong'), 'y');
  assertEqual(inline.fromNode(empty), 'xy');
});

// ---------- templates ----------

test('templates: built-in choices have unique keys and translated names', async () => {
  const list = templates.list();
  assertEqual(list.slice(0, 2).map((tpl) => tpl.key), ['classic', 'modern']);
  assertEqual(new Set(list.map((tpl) => tpl.key)).size, list.length);
  for (const lang of ['en', 'fr']) {
    const words = await (await fetch(`/i18n/${lang}.json`)).json();
    for (const { key, nameKey } of list) {
      assertEqual(nameKey, `doc.template.${key}`);
      assert(words[nameKey], `${lang}: ${key}`);
    }
  }
});

test('templates: get falls back to classic', () => {
  assertEqual(templates.get('modern').key, 'modern');
  assertEqual(templates.get('nope').key, 'classic');
  assertEqual(templates.get(undefined).key, 'classic');
});

test('templates: the accent colour has one source, doc.css', () => {
  const stage = document.getElementById('stage');
  for (const { key } of templates.list()) {
    assertEqual(templates.get(key).accent, undefined, `no accent copy in templates.js (${key})`);
    stage.textContent = '';
    const sheet = render.renderDocument(copy(sample), key, { editable: false, showHidden: false });
    stage.appendChild(sheet);
    assert(/^#[0-9A-F]{6}$/i.test(getComputedStyle(sheet).getPropertyValue('--doc-accent').trim()), `--doc-accent for ${key}`);
  }
  stage.textContent = '';
});

// ---------- render ----------

function counts(sheet) {
  return {
    sections: sheet.querySelectorAll('.doc-section').length,
    entries: sheet.querySelectorAll('.doc-entry').length,
    bullets: sheet.querySelectorAll('.doc-bullet').length,
  };
}

function textFields(content) {
  // [path, value, rich] for every non-empty text the renderer shows.
  const out = [];
  const h = content.header;
  if (h.name) out.push(['header.name', h.name, false]);
  if (h.title) out.push(['header.title', h.title, false]);
  for (const c of h.contacts) if (c.label) out.push([`header.contacts.${c.id}.label`, c.label, false]);
  for (const s of content.sections) {
    if (!s.visible) continue;
    if (s.title) out.push([`sections.${s.id}.title`, s.title, false]);
    for (const e of s.entries) {
      if (!e.visible) continue;
      const base = `sections.${s.id}.entries.${e.id}`;
      for (const key of ['title', 'organisation', 'place', 'start', 'end']) if (e[key]) out.push([`${base}.${key}`, e[key], false]);
      if (e.text) out.push([`${base}.text`, e.text, true]);
      e.tags.forEach((tag, i) => out.push([`${base}.tags.${i}`, tag, false]));
      for (const b of e.bullets) out.push([`${base}.bullets.${b.id}.text`, b.text, true]);
    }
  }
  return out;
}

function checkPaths(sheet, content, label) {
  for (const [path, value, rich] of textFields(content)) {
    const els = sheet.querySelectorAll(`[data-path="${path}"]`);
    assertEqual(els.length, 1, `${label}: one element for ${path}`);
    const el = els[0];
    assert(el.dataset.field, `${label}: data-field on ${path}`);
    assertEqual(rich ? inline.fromNode(el) : el.textContent, value, `${label}: text of ${path}`);
  }
}

for (const { key } of templates.list()) {
  test(`render ${key}: the sample gives 6 sections, 12 entries, 20 bullets`, () => {
    const sheet = render.renderDocument(copy(sample), key, { editable: false, showHidden: false });
    assertEqual(counts(sheet), { sections: 6, entries: 12, bullets: 20 });
    assert(sheet.classList.contains('doc-sheet'), 'doc-sheet class');
    assertEqual(sheet.dataset.template, key);
  });

  test(`render ${key}: every text field carries data-path and data-field`, () => {
    for (const editable of [false, true]) {
      const sheet = render.renderDocument(copy(sample), key, { editable, showHidden: false });
      checkPaths(sheet, sample, `${key} editable=${editable}`);
    }
  });

  test(`render ${key}: sections and entries carry data-id`, () => {
    const sheet = render.renderDocument(copy(sample), key, { editable: false, showHidden: false });
    assertEqual(Array.from(sheet.querySelectorAll('.doc-section')).map((s) => s.dataset.id).sort(), ['s1', 's2', 's3', 's4', 's5', 's6']);
    for (const el of sheet.querySelectorAll('.doc-entry, .doc-bullet')) assert(el.dataset.id, 'data-id');
  });

  test(`render ${key}: hidden entry omitted, shown dimmed with showHidden`, () => {
    const content = copy(sample);
    content.sections[1].entries[1].visible = false; // e3
    content.sections[4].visible = false; // s5
    let sheet = render.renderDocument(content, key, { editable: false, showHidden: false });
    assertEqual(sheet.querySelectorAll('[data-id="e3"]').length, 0, 'entry omitted');
    assertEqual(sheet.querySelectorAll('[data-id="s5"]').length, 0, 'section omitted');
    assertEqual(counts(sheet), { sections: 5, entries: 8, bullets: 15 });
    sheet = render.renderDocument(content, key, { editable: false, showHidden: true });
    assert(sheet.querySelector('[data-id="e3"]').classList.contains('is-hidden'), 'entry dimmed');
    assert(sheet.querySelector('[data-id="s5"]').classList.contains('is-hidden'), 'section dimmed');
    assert(!sheet.querySelector('[data-id="e2"]').classList.contains('is-hidden'), 'visible entry not dimmed');
  });

  test(`render ${key}: a 40-line bullet, an empty section and an entry with only a title`, () => {
    const content = copy(sample);
    const long = Array.from({ length: 40 }, (_, i) => `Line ${i + 1} of a very long bullet with **bold** text`).join(' ').slice(0, 2000);
    content.sections[1].entries[0].bullets[0].text = long;
    content.sections.push({ id: 'empty1', type: 'projects', title: 'Projects', visible: true, entries: [] });
    content.sections.push({ id: 'only1', type: 'custom', title: '', visible: true, entries: [
      { id: 'ot1', visible: true, title: 'Only a title', organisation: '', place: '', start: '', end: '', link: '', tags: [], text: '', bullets: [] },
    ] });
    for (const editable of [false, true]) {
      const sheet = render.renderDocument(content, key, { editable, showHidden: false });
      assertEqual(inline.fromNode(sheet.querySelector('[data-id="b1"]')), long);
      const empty = sheet.querySelector('[data-id="empty1"]');
      if (editable) {
        assert(empty, 'empty section rendered for editing');
        assertEqual(empty.querySelectorAll('.doc-entry').length, 0);
      } else {
        assertEqual(empty, null, 'no title over nothing when reading');
      }
      assertEqual(sheet.querySelector('[data-path="sections.only1.entries.ot1.title"]').textContent, 'Only a title');
    }
  });

  test(`render ${key}: no on* attribute and no style with url(`, () => {
    const content = copy(sample);
    content.header.name = '<img src=x onerror=alert(1)>';
    content.header.photo = 'photo-abc.png';
    content.sections[0].entries[0].text = '[x](javascript:alert(1)) <script>alert(1)</script> url(x)';
    content.header.contacts[0].url = 'javascript:alert(1)';
    content.sections[1].entries[0].link = 'javascript:alert(1)';
    for (const editable of [false, true]) {
      const sheet = render.renderDocument(content, key, { editable, showHidden: true, photoUrl: 'data:image/png;base64,iVBORw0KGgo=' });
      for (const el of [sheet, ...sheet.querySelectorAll('*')]) {
        for (const attr of Array.from(el.attributes)) {
          assert(!/^on/i.test(attr.name), `on* attribute ${attr.name} on ${el.tagName}`);
          assert(!(attr.name === 'style' && /url\(/i.test(attr.value)), `style url( on ${el.tagName}`);
          if (attr.name === 'href') assert(/^(https?:|mailto:)/i.test(attr.value), `href ${attr.value}`);
        }
      }
      assertEqual(sheet.querySelectorAll('script, iframe, object, embed').length, 0);
      assertEqual(sheet.querySelectorAll('img').length, 1, 'only the photo is an image');
    }
  });

  test(`render ${key}: the photo uses only a data:image URL`, () => {
    const content = copy(sample);
    content.header.photo = 'photo-abc.png';
    let sheet = render.renderDocument(content, key, { editable: false, showHidden: false, photoUrl: 'data:image/jpeg;base64,/9j/4AAQ' });
    assertEqual(sheet.querySelector('img.doc-photo').getAttribute('src'), 'data:image/jpeg;base64,/9j/4AAQ');
    for (const bad of ['https://example.com/x.png', 'javascript:alert(1)', 'data:text/html;base64,PGI+', undefined]) {
      sheet = render.renderDocument(content, key, { editable: false, showHidden: false, photoUrl: bad });
      assertEqual(sheet.querySelectorAll('img').length, 0, String(bad));
    }
  });

  test(`render ${key}: renderBlock re-renders one section like renderDocument`, () => {
    const content = copy(sample);
    const opts = { editable: true, showHidden: false };
    const sheet = render.renderDocument(content, key, opts);
    const block = render.renderBlock(content, key, opts, 's2');
    assertEqual(block.dataset.id, 's2');
    assertEqual(block.textContent, sheet.querySelector('[data-id="s2"]').textContent);
    assertEqual(render.renderBlock(content, key, opts, 'header').dataset.id, 'header');
    assertEqual(render.renderBlock(content, key, opts, 'contacts').dataset.id, 'contacts');
    content.sections[1].visible = false;
    assertEqual(render.renderBlock(content, key, opts, 's2'), null);
    assert(render.renderBlock(content, key, { editable: true, showHidden: true }, 's2').classList.contains('is-hidden'));
    assertEqual(render.renderBlock(content, key, opts, 'nope'), null);
  });

  test(`render ${key}: editable fields show empty placeholders and are not links`, () => {
    const content = copy(sample);
    const sheet = render.renderDocument(content, key, { editable: true, showHidden: false });
    const place = sheet.querySelector('[data-path="sections.s2.entries.e2.link"]');
    assert(place, 'link field shown when editable');
    const live = Array.from(sheet.querySelectorAll('a')).filter((a) => !a.closest('[data-rich]'));
    assertEqual(live.length, 0, 'no live links outside rich text while editing');
    const emptyPlace = sheet.querySelector('[data-path="sections.s1.entries.e1.title"]');
    assertEqual(emptyPlace, null, 'summary entries have no title field');
    content.sections[1].entries[0].place = '';
    const again = render.renderDocument(content, key, { editable: true, showHidden: false });
    const empty = again.querySelector('[data-path="sections.s2.entries.e2.place"]');
    assert(empty && empty.textContent === '', 'empty place shown');
    assertEqual(empty.dataset.placeholder, 'Place');
    const read = render.renderDocument(content, key, { editable: false, showHidden: false });
    assertEqual(read.querySelector('[data-path="sections.s2.entries.e2.place"]'), null, 'empty field omitted when reading');
  });
}

for (const key of ['classic', 'modern']) {
  test(`render ${key}: page breaks may fall between an entry's bullets, never after its heading`, () => {
    for (const editable of [false, true]) {
      const content = copy(sample);
      content.sections[1].entries[1].text = LONG_PARAGRAPH; // e3: heading + paragraph, then bullets
      content.sections[1].entries[2].text = 'Lyon office, 4 people.'; // e4: a one-line paragraph
      const sheet = render.renderDocument(content, key, { editable, showHidden: false });
      const label = `${key} editable=${editable}`;
      // e2 is the first entry of Experience: the section title, the heading and the first bullet are one unit.
      const e2 = sheet.querySelector('[data-id="e2"]');
      assert(!e2.classList.contains('doc-keep'), `${label}: the entry itself may break`);
      const lead = e2.querySelector('.doc-entry-lead');
      assert(lead && lead.classList.contains('doc-keep'), `${label}: e2 has a kept lead`);
      assertEqual(lead.querySelector('.doc-section-title').dataset.path, 'sections.s2.title', `${label}: title in the lead`);
      assert(lead.querySelector('.doc-entry-head'), `${label}: heading in the lead`);
      assertEqual(Array.from(lead.querySelectorAll('.doc-bullet')).map((b) => b.dataset.id), ['b1'], `${label}: first bullet in the lead`);
      const rest = Array.from(e2.querySelectorAll('.doc-bullet')).filter((b) => !lead.contains(b));
      assertEqual(rest.length, 5, `${label}: other bullets follow the lead`);
      for (const b of rest) assert(b.classList.contains('doc-keep') && b.parentElement.closest('.doc-keep') === null, `${label}: each bullet is its own unit`);
      // e3 has a paragraph: the heading stays with the paragraph, every bullet is on its own.
      const e3lead = sheet.querySelector('[data-id="e3"] .doc-entry-lead');
      assert(e3lead.querySelector('.doc-entry-text'), `${label}: paragraph in the lead`);
      assertEqual(e3lead.querySelectorAll('.doc-bullet').length, 0, `${label}: no bullet in a lead with a paragraph`);
      // A paragraph of a line or two (a subtitle) does not stand at the bottom of a page alone:
      // the first bullet comes with it.
      const e4lead = sheet.querySelector('[data-id="e4"] .doc-entry-lead');
      assert(e4lead.querySelector('.doc-entry-text'), `${label}: short paragraph in the lead`);
      assertEqual(e4lead.querySelectorAll('.doc-bullet').length, 1, `${label}: the first bullet with a short paragraph`);
      assertEqual(e3lead.querySelectorAll('.doc-section-title').length, 0, `${label}: only the first entry carries the title`);
      // Compact entries (skills) stay whole, the title with the first one.
      const e7 = sheet.querySelector('[data-id="e7"]');
      assert(e7.classList.contains('doc-keep') && e7.parentElement.classList.contains('doc-section-start'), `${label}: compact entry kept whole`);
      // Text order and fields are unchanged by the split.
      checkPaths(sheet, content, label);
      assertEqual(counts(sheet), { sections: 6, entries: 12, bullets: 20 });
    }
  });
}

for (const key of ['classic', 'modern']) {
  test(`render ${key}: a hidden first entry shown in the editor does not carry (and dim) the section title`, () => {
    const content = copy(sample);
    content.sections[1].entries[0].visible = false; // e2, the first entry of Experience
    const sheet = render.renderDocument(content, key, { editable: true, showHidden: true });
    const title = sheet.querySelector('[data-path="sections.s2.title"]');
    assert(title, 'the title is drawn');
    assertEqual(title.closest('.is-hidden'), null, 'the title is not inside the hidden entry');
    const start = title.parentElement;
    assert(start.classList.contains('doc-section-start') && start.classList.contains('doc-keep'), 'the title sits in the section-start wrapper');
    assertEqual(start.parentElement.dataset.id, 's2', 'the wrapper is a child of its section');
    const e2 = sheet.querySelector('[data-id="e2"]');
    assert(e2.classList.contains('is-hidden'), 'the hidden entry is dimmed');
    assertEqual(e2.querySelectorAll('.doc-section-title').length, 0, 'the hidden entry holds no title');
    // A visible first entry still carries the title in its lead, and printing leaves the hidden one out.
    const shown = render.renderDocument(copy(sample), key, { editable: true, showHidden: true });
    assert(shown.querySelector('[data-id="e2"] .doc-entry-lead [data-path="sections.s2.title"]'), 'visible first entry: title in its lead');
    const printed = render.renderDocument(content, key, { editable: false, showHidden: false });
    assertEqual(printed.querySelectorAll('[data-id="e2"]').length, 0, 'printed without the hidden entry');
    assert(printed.querySelector('[data-id="e3"] .doc-entry-lead [data-path="sections.s2.title"]'), 'printed: title with the next entry');
  });
}

test('render: an empty bullet is left out when reading, kept when editing', () => {
  const content = copy(sample);
  content.sections[1].entries[0].bullets[0].text = '';
  const read = render.renderDocument(content, 'classic', { editable: false, showHidden: false });
  assertEqual(read.querySelectorAll('[data-id="b1"]').length, 0);
  assertEqual(read.querySelectorAll('.doc-bullet').length, 19);
  const edit = render.renderDocument(content, 'classic', { editable: true, showHidden: false });
  assertEqual(edit.querySelector('[data-id="b1"]').dataset.path, 'sections.s2.entries.e2.bullets.b1.text');
});

test('render: a section with nothing to print is left out when reading, kept when editing', () => {
  const blank = { id: 'bx', visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', text: '', tags: ['', ''], bullets: [{ id: 'bb', text: '' }] };
  for (const { key } of templates.list()) {
    const content = copy(sample);
    content.sections.push(
      { id: 'n1', type: 'skills', title: 'Professional skills', visible: true, entries: [] },
      { id: 'n2', type: 'custom', title: 'Volunteering', visible: true, entries: [{ ...copy(sample.sections[1].entries[0]), id: 'hx', visible: false }] },
      { id: 'n3', type: 'summary', title: 'About', visible: true, entries: [{ ...copy(blank), id: 'bz', bullets: [] }] },
    );
    content.sections[1].entries.push(copy(blank)); // a blank entry among real ones
    const read = render.renderDocument(content, key, { editable: false, showHidden: false });
    for (const id of ['n1', 'n2', 'n3']) assertEqual(read.querySelectorAll(`[data-id="${id}"]`).length, 0, `${key}: ${id} left out`);
    assertEqual(read.querySelectorAll('[data-id="bx"]').length, 0, `${key}: the blank entry is left out`);
    assertEqual(counts(read), { sections: 6, entries: 12, bullets: 20 }, key);
    const edit = render.renderDocument(content, key, { editable: true, showHidden: false });
    for (const id of ['n1', 'n2', 'n3', 'bx']) assertEqual(edit.querySelectorAll(`[data-id="${id}"]`).length, 1, `${key}: ${id} kept for editing`);
    assertEqual(render.renderBlock(content, key, { editable: true, showHidden: false }, 'n1').dataset.id, 'n1');
  }
});

test('render: unknown template falls back to classic', () => {
  const sheet = render.renderDocument(copy(sample), 'nope', { editable: false, showHidden: false });
  assertEqual(sheet.dataset.template, 'classic');
  assertEqual(counts(sheet), { sections: 6, entries: 12, bullets: 20 });
});

test('render: classic splits the surname out in bold', () => {
  const sheet = render.renderDocument(copy(sample), 'classic', { editable: false, showHidden: false });
  assertEqual(sheet.querySelector('.doc-surname').textContent, 'Durand');
  assertEqual(sheet.querySelector('[data-path="header.name"]').textContent, 'Camille Durand');
});

test('render: modern puts skills, languages and interests in the side column', () => {
  const sheet = render.renderDocument(copy(sample), 'modern', { editable: false, showHidden: false });
  const side = Array.from(sheet.querySelectorAll('.doc-side .doc-section')).map((s) => s.dataset.id);
  const main = Array.from(sheet.querySelectorAll('.doc-main .doc-section')).map((s) => s.dataset.id);
  assertEqual(side, ['s4', 's5', 's6']);
  assertEqual(main, ['s1', 's2', 's3']);
  assert(sheet.querySelector('.doc-side [data-id="contacts"]'), 'contacts in the side column');
});

test('render: links in reading mode keep only safe hrefs', () => {
  const sheet = render.renderDocument(copy(sample), 'classic', { editable: false, showHidden: false });
  const hrefs = Array.from(sheet.querySelectorAll('a')).map((a) => a.getAttribute('href'));
  assert(hrefs.includes('mailto:camille.durand@example.com'), 'email link');
  assert(hrefs.includes('https://example.com/export-forum'), 'inline link');
  assert(hrefs.includes('https://example.com/harbourline'), 'entry link');
});

// ---------- compact entries whose text sits in one field ----------

// A skills section of one compact entry (invented data), alone on a sheet in the stage.
function compactSheet(key, entry, { editable = false, type = 'skills' } = {}) {
  const content = copy(sample);
  const base = { id: 'kx1', visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', text: '', tags: [], bullets: [] };
  content.sections = [{ id: 'sx', type, title: 'Skills', visible: true, entries: [{ ...base, ...entry }] }];
  const sheet = render.renderDocument(content, key, { editable, showHidden: false });
  const stage = document.getElementById('stage');
  stage.textContent = '';
  stage.appendChild(sheet);
  return sheet;
}

// The editor hides an empty field of an entry that has content (editor.css, .has-content).
function hideEmptyFields(sheet) {
  for (const el of sheet.querySelectorAll('.doc-compact [data-path]')) if (!el.textContent) el.style.display = 'none';
}

function contentWidth(el) {
  const style = getComputedStyle(el);
  return el.getBoundingClientRect().width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
}

const LONG_LIST = 'Coordination of sales and marketing, project management, cross-team work, customer relations, CRM pipeline and forecasts, contract negotiation, market development, entry strategies, structural analysis, B2B prospecting, event coordination.';

for (const { key } of templates.list()) {
  test(`compact ${key}: an untitled entry's text spans the whole width (reading and editing)`, () => {
    for (const editable of [false, true]) {
      const sheet = compactSheet(key, { text: `**Technical:** ${LONG_LIST}` }, { editable });
      if (editable) hideEmptyFields(sheet);
      const entry = sheet.querySelector('[data-id="kx1"]');
      const text = entry.querySelector('.doc-entry-text');
      assert(entry.classList.contains('is-untitled'), `${key} editable=${editable}: marked untitled`);
      const ratio = text.getBoundingClientRect().width / contentWidth(entry);
      assert(ratio > 0.95, `${key} editable=${editable}: text is ${Math.round(ratio * 100)} % of the entry width`);
      assert(Math.abs(text.getBoundingClientRect().left - entry.getBoundingClientRect().left - parseFloat(getComputedStyle(entry).paddingLeft)) < 2, `${key} editable=${editable}: text starts at the left edge`);
    }
    document.getElementById('stage').textContent = '';
  });

  test(`compact ${key}: a label with no value spans the whole width (reading and editing)`, () => {
    for (const editable of [false, true]) {
      const sheet = compactSheet(key, { title: 'Excellent command of written and spoken French' }, { editable, type: 'languages' });
      if (editable) hideEmptyFields(sheet);
      const entry = sheet.querySelector('[data-id="kx1"]');
      const title = entry.querySelector('.doc-entry-title');
      assert(entry.classList.contains('is-bare'), `${key} editable=${editable}: marked bare`);
      const ratio = title.getBoundingClientRect().width / contentWidth(entry);
      assert(ratio > 0.95, `${key} editable=${editable}: label is ${Math.round(ratio * 100)} % of the entry width`);
    }
    document.getElementById('stage').textContent = '';
  });

  test(`compact ${key}: a long label goes on its own line above its values`, () => {
    const sheet = compactSheet(key, { title: 'Software, data and automation tools used daily', tags: ['Python', 'SQL', 'Excel', 'Playwright'] });
    const entry = sheet.querySelector('[data-id="kx1"]');
    const title = entry.querySelector('.doc-entry-title');
    const list = entry.querySelector('.doc-tags');
    assert(entry.classList.contains('is-long-label'), 'marked long');
    assert(title.getBoundingClientRect().width / contentWidth(entry) > 0.95, 'the label takes the whole line');
    assert(list.getBoundingClientRect().top >= title.getBoundingClientRect().bottom - 1, 'the values follow under the label');
    // A short label keeps its column beside the values.
    const short = compactSheet(key, { title: 'Tools', tags: ['Python', 'SQL'] }).querySelector('[data-id="kx1"]');
    assert(!short.classList.contains('is-long-label') && !short.classList.contains('is-bare') && !short.classList.contains('is-untitled'), 'a short label with values is a plain entry');
    document.getElementById('stage').textContent = '';
  });

  test(`compact ${key}: "Label: values" typed in the label prints as a label and its values`, () => {
    const sheet = compactSheet(key, { title: 'Languages: French, English, German' });
    const entry = sheet.querySelector('[data-id="kx1"]');
    const title = entry.querySelector('[data-path="sections.sx.entries.kx1.title"]');
    assertEqual(title.textContent, 'Languages: French, English, German', 'the field keeps its whole text');
    assertEqual(entry.querySelector('.doc-split-label').textContent, 'Languages: ', 'the colon stays in the text (a PDF reader sees "Languages: French")');
    assertEqual(entry.querySelector('.doc-split-value').textContent, 'French, English, German');
    assert(!entry.classList.contains('is-bare'), 'a split label has a value');
    const label = entry.querySelector('.doc-split-label').getBoundingClientRect();
    const value = entry.querySelector('.doc-split-value').getBoundingClientRect();
    if (!templates.get(key).sideTypes) assert(value.left > label.right, `${key}: the values sit beside the label`);
    else assert(value.top >= label.top - 1, `${key}: the values follow the label`);
    // The same length limit as a label column (render.LONG_LABEL): a label that fits is split.
    const fits = 'x'.repeat(render.LONG_LABEL);
    assertEqual(compactSheet(key, { title: `${fits}: v` }).querySelectorAll('.doc-split-label').length, 1, 'a label of LONG_LABEL characters');
    assertEqual(compactSheet(key, { title: `${fits}x: v` }).querySelectorAll('.doc-split-label').length, 0, 'one character more');
    // Only the first ": " splits; a long or empty label, or editing, does not.
    const twice = compactSheet(key, { title: 'Tools: Excel: pivot tables' }).querySelector('[data-id="kx1"]');
    assertEqual(twice.querySelector('.doc-split-value').textContent, 'Excel: pivot tables');
    for (const [title2, why] of [['A label far too long to be a label at all, really: values', 'long label'], [': values', 'empty label'], ['No colon here', 'no colon'], ['Time 10:30 sharp', 'no space after the colon']]) {
      const e = compactSheet(key, { title: title2 }).querySelector('[data-id="kx1"]');
      assertEqual(e.querySelectorAll('.doc-split-label').length, 0, why);
    }
    const edited = compactSheet(key, { title: 'Languages: French, English' }, { editable: true }).querySelector('[data-id="kx1"]');
    assertEqual(edited.querySelectorAll('.doc-split-label').length, 0, 'not split while editing');
    assertEqual(edited.querySelector('.doc-entry-title').textContent, 'Languages: French, English');
    // A label with text or tags is never split.
    const withText = compactSheet(key, { title: 'Languages: French', text: 'native' }).querySelector('[data-id="kx1"]');
    assertEqual(withText.querySelectorAll('.doc-split-label').length, 0, 'with text');
    document.getElementById('stage').textContent = '';
  });
}

// ---------- narrow columns: dates and ledger labels ----------

for (const { key } of templates.list()) {
  test(`render ${key}: a date never breaks inside itself, beside a long heading`, () => {
    const content = copy(sample);
    content.language = 'fr';
    const e = content.sections[1].entries[0];
    e.title = 'Regional Associate, Western Europe Inventco · Construction-tech (SaaS)';
    e.organisation = 'Lyon, France & Geneva, Switzerland';
    e.start = 'Déc. 2023';
    e.end = 'Oct. 2025';
    e.place = '';
    const stage = document.getElementById('stage');
    stage.textContent = '';
    const sheet = render.renderDocument(content, key, { editable: false, showHidden: false });
    stage.appendChild(sheet);
    for (const date of sheet.querySelectorAll('[data-id="e2"] .doc-date')) {
      const lh = parseFloat(getComputedStyle(date).lineHeight) || parseFloat(getComputedStyle(date).fontSize) * 1.4;
      assert(date.getClientRects().length === 1 && date.getBoundingClientRect().height < lh * 1.5, `${key}: "${date.textContent}" is on one line`);
    }
    stage.textContent = '';
  });
}

test('render ledger: a section title too long for the label column is hyphenated, not cut anywhere', () => {
  const content = copy(sample);
  content.language = 'fr';
  content.sections[1].title = 'Responsabilités associatives';
  const sheet = render.renderDocument(content, 'ledger', { editable: false, showHidden: false });
  document.getElementById('stage').appendChild(sheet);
  const title = sheet.querySelector('[data-path="sections.s2.title"]');
  const style = getComputedStyle(title);
  assertEqual(style.hyphens || style.webkitHyphens, 'auto');
  document.getElementById('stage').textContent = '';
});

// ---------- page layout on screen ----------

// The blocks that never break (.doc-keep not inside another one), in document order.
function topUnits(root) {
  return Array.from(root.querySelectorAll('.doc-keep')).filter((el) => el.parentElement.closest('.doc-keep') === null);
}

function describe(el) {
  return `${el.className} ${el.dataset.id || el.dataset.path || ''}`.trim();
}

test('layout: @page margins match the sheet page margins', () => {
  let page = null;
  for (const sheet of document.styleSheets) {
    for (const rule of sheet.cssRules) if (rule.type === CSSRule.PAGE_RULE) page = rule;
  }
  assert(page, '@page rule in doc.css');
  assertEqual(page.style.getPropertyValue('size').toLowerCase(), 'a4');
  assertEqual(page.style.getPropertyValue('margin-top'), `${render.PAGE.marginTopMm}mm`);
  assertEqual(page.style.getPropertyValue('margin-bottom'), `${render.PAGE.marginBottomMm}mm`);
  assertEqual(page.style.getPropertyValue('margin-left'), '0px');
});

for (const { key } of templates.list()) {
  test(`layout ${key}: page count, guides, and no unit crossing a page edge`, () => {
    const stage = document.getElementById('stage');
    stage.textContent = '';
    const content = copy(sample);
    // Five copies of the experience entries: several pages.
    const s2 = content.sections[1];
    const extra = [];
    for (let n = 0; n < 4; n += 1) {
      for (const e of sample.sections[1].entries) {
        const clone = copy(e);
        clone.id = `${e.id}x${n}`;
        clone.bullets.forEach((b) => { b.id = `${b.id}x${n}`; });
        extra.push(clone);
      }
    }
    s2.entries.push(...extra);
    // An entry long enough to span pages makes the bullet-break case independent of
    // the template's natural alignment of shorter entries with the page edges.
    const long = s2.entries[0];
    for (let n = 0; n < 36; n += 1) {
      long.bullets.push({ ...long.bullets[0], id: `long-${n}` });
    }
    const sheet = render.renderDocument(content, key, { editable: false, showHidden: false });
    stage.appendChild(sheet);
    const { pages } = render.layoutPages(sheet);
    assert(pages >= 3, `pages ${pages}`);
    assertEqual(sheet.querySelectorAll('.doc-page-guide').length, pages - 1);
    assertEqual(sheet.querySelector('.doc-page-guide').textContent, 'Page 2');
    const mm = 96 / 25.4;
    const pageH = 297 * mm;
    assert(Math.abs(sheet.offsetHeight - pages * pageH) < 2, 'sheet is a whole number of pages');
    const top = sheet.getBoundingClientRect().top;
    const pageOf = (y) => Math.floor((y - top) / pageH);
    for (const unit of topUnits(sheet)) {
      const r = unit.getBoundingClientRect();
      const a = pageOf(r.top);
      assertEqual(a, pageOf(r.bottom - 1), `unit ${describe(unit)} crosses a page edge`);
      const inPage = r.top - top - a * pageH;
      assert(inPage >= render.PAGE.marginTopMm * mm - 1, `unit ${describe(unit)} starts in the top margin`);
      assert(inPage + r.height <= (297 - render.PAGE.marginBottomMm) * mm, `unit ${describe(unit)} ends in the bottom margin`);
    }
    for (const flow of sheet.querySelectorAll('.doc-flow')) {
      const bottom = flow.getBoundingClientRect().bottom - top;
      assert(bottom <= (pages - 1) * pageH + (297 - render.PAGE.marginBottomMm) * mm, `a column reaches past page ${pages}'s content`);
    }
    // Entries may break between bullets: some entry starts on one page and ends on the next.
    const split = Array.from(sheet.querySelectorAll('.doc-entry')).filter((e) => {
      const r = e.getBoundingClientRect();
      return pageOf(r.top) !== pageOf(r.bottom - 1);
    });
    assert(split.length > 0, 'no entry breaks between its bullets');
    for (const entry of split) {
      const lead = entry.querySelector('.doc-entry-lead');
      assertEqual(pageOf(lead.getBoundingClientRect().top), pageOf(lead.getBoundingClientRect().bottom - 1), `${entry.dataset.id}: heading and first bullet together`);
    }
    // A section title stays on the page of its first entry's heading.
    for (const title of sheet.querySelectorAll('.doc-section-title')) {
      const head = title.parentElement.querySelector('.doc-entry-head, .doc-compact, .doc-entry-text');
      if (head) assertEqual(pageOf(title.getBoundingClientRect().top), pageOf(head.getBoundingClientRect().bottom - 1), `title ${title.textContent}`);
    }
    // A second layout gives the same result (pushes are reset first).
    assertEqual(render.layoutPages(sheet).pages, pages);
    stage.textContent = '';
  });
}

test('layout modern: a side column ending 3 mm above the bottom margin prints on the predicted pages', () => {
  const stage = document.getElementById('stage');
  stage.textContent = '';
  const mm = 96 / 25.4;
  const content = copy(sample);
  content.sections = content.sections.filter((s) => ['skills', 'languages', 'interests'].includes(s.type));
  const sheet = render.renderDocument(content, 'modern', { editable: false, showHidden: false });
  stage.appendChild(sheet);
  render.layoutPages(sheet);
  const side = sheet.querySelector('.doc-side');
  const units = topUnits(side);
  const last = units[units.length - 1];
  const origin = () => sheet.getBoundingClientRect().top + render.PAGE.marginTopMm * mm;
  const contentBottom = (297 - render.PAGE.marginTopMm - render.PAGE.marginBottomMm) * mm;
  const gap = contentBottom - 3 * mm - (last.getBoundingClientRect().bottom - origin());
  assert(gap > 0, 'set-up: the side column is shorter than a page');
  side.style.paddingTop = `${parseFloat(getComputedStyle(side).paddingTop) + gap}px`;
  const { pages } = render.layoutPages(sheet);
  const lastBottom = last.getBoundingClientRect().bottom - origin();
  assert(Math.abs(lastBottom - (contentBottom - 3 * mm)) < 1, `set-up: the last block ends ${((contentBottom - lastBottom) / mm).toFixed(2)} mm above the margin`);
  const flowBottom = side.getBoundingClientRect().bottom - origin();
  assert(flowBottom <= contentBottom, `the side column reaches ${((flowBottom - contentBottom) / mm).toFixed(2)} mm into the bottom margin: print would add a blank page`);
  assertEqual(pages, 1, 'predicted pages');
  // Space below the last block that does reach into the margin is counted as a page, as print does.
  side.style.paddingBottom = '6mm';
  assertEqual(render.layoutPages(sheet).pages, 2, 'an overflowing column counts one more page');
  stage.textContent = '';
});

// ---------- a tall block near the end of a page breaks between its lines ----------


// The line boxes of a field, as [top, bottom] in px from the sheet's top (one per line).
function lineBoxes(el, sheet) {
  const range = document.createRange();
  range.selectNodeContents(el);
  const top = sheet.getBoundingClientRect().top;
  const lines = [];
  for (const r of range.getClientRects()) {
    if (!r.width || !r.height) continue;
    const line = lines.find((l) => Math.abs(l[0] - (r.top - top)) < 3);
    if (line) line[1] = Math.max(line[1], r.bottom - top);
    else lines.push([r.top - top, r.bottom - top]);
  }
  return lines.sort((a, b) => a[0] - b[0]);
}

// Renders `content` and moves `section` down (padding) so that its top sits `leftMm` above
// the end of page 1's content area; returns the laid-out sheet.
function placeNearPageEnd(content, key, sectionId, leftMm) {
  const mm = 96 / 25.4;
  const stage = document.getElementById('stage');
  stage.textContent = '';
  const sheet = render.renderDocument(content, key, { editable: false, showHidden: false });
  stage.appendChild(sheet);
  render.layoutPages(sheet);
  const section = sheet.querySelector(`[data-id="${sectionId}"]`);
  const from = section.getBoundingClientRect().top - sheet.getBoundingClientRect().top;
  const target = (297 - render.PAGE.marginBottomMm) * mm - leftMm * mm;
  section.style.paddingTop = `${Math.max(0, target - from)}px`;
  render.layoutPages(sheet);
  return sheet;
}

function checkLinesInPages(el, sheet, label) {
  const mm = 96 / 25.4;
  const pageH = 297 * mm;
  const pagesSeen = new Set();
  for (const [top, bottom] of lineBoxes(el, sheet)) {
    const page = Math.floor(top / pageH);
    pagesSeen.add(page);
    assert(top >= page * pageH + render.PAGE.marginTopMm * mm - 1, `${label}: a line starts in page ${page + 1}'s top margin (${(top / mm).toFixed(1)} mm)`);
    assert(bottom <= page * pageH + (297 - render.PAGE.marginBottomMm) * mm + 1, `${label}: a line ends in page ${page + 1}'s bottom margin (${(bottom / mm).toFixed(1)} mm)`);
  }
  return pagesSeen;
}

for (const { key } of templates.list()) {
  test(`layout ${key}: a tall compact entry near a page end breaks between its lines, its section title kept with the first lines`, () => {
    const content = copy(sample);
    const base = { visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', tags: [], bullets: [] };
    content.sections = [{ id: 'sk', type: 'skills', title: 'Skills', visible: true, entries: [
      { ...base, id: 'k1', text: `**Technical:** ${templates.get(key).layout === 'sidebar' ? LONG_PARAGRAPH.slice(0, 700) : LONG_PARAGRAPH}` },
      { ...base, id: 'k2', title: 'Tools', tags: ['Excel', 'Salesforce'] },
    ] }];
    const sheet = placeNearPageEnd(content, key, 'sk', 60);
    const mm = 96 / 25.4;
    const pageH = 297 * mm;
    const top = sheet.getBoundingClientRect().top;
    const text = sheet.querySelector('[data-id="k1"] .doc-entry-text');
    const title = sheet.querySelector('[data-path="sections.sk.title"]');
    assertEqual(Math.floor((title.getBoundingClientRect().top - top) / pageH), 0, `${key}: the section title stays on page 1`);
    assert(text.classList.contains('doc-cut'), `${key}: the text is cut between two lines`);
    assert(title.closest('.doc-keep').classList.contains('doc-flowing'), `${key}: the unit may break in print`);
    const seen = checkLinesInPages(text, sheet, key);
    assert(seen.has(0) && seen.has(1), `${key}: the text runs from page 1 to page 2 (${Array.from(seen)})`);
    const k2 = sheet.querySelector('[data-id="k2"]').getBoundingClientRect();
    assertEqual(Math.floor((k2.top - top) / pageH), Math.floor((k2.bottom - 1 - top) / pageH), `${key}: the next entry does not cross a page edge`);
    const pages = render.layoutPages(sheet).pages;
    assertEqual(sheet.querySelectorAll('.doc-cut').length, 1, `${key}: a second layout gives one cut`);
    assertEqual(render.layoutPages(sheet).pages, pages, `${key}: same page count`);
    document.getElementById('stage').textContent = '';
  });

  test(`layout ${key}: a tall list of tags near a page end breaks between two rows`, () => {
    const content = copy(sample);
    const base = { visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', text: '', bullets: [] };
    const tags = Array.from({ length: 20 }, (_, i) => `Invented skill number ${i + 1} with several words`);
    content.sections = [{ id: 'sk', type: 'skills', title: 'Skills', visible: true, entries: [{ ...base, id: 'k1', title: 'Soft skills', tags }] }];
    const sheet = placeNearPageEnd(content, key, 'sk', 45);
    const pageH = 297 * (96 / 25.4);
    const top = sheet.getBoundingClientRect().top;
    const list = sheet.querySelector('[data-id="k1"] .doc-tags');
    assert(list.classList.contains('doc-cut'), `${key}: the list is cut between two rows`);
    const title = sheet.querySelector('[data-path="sections.sk.title"]');
    assertEqual(Math.floor((title.getBoundingClientRect().top - top) / pageH), 0, `${key}: the section title stays on page 1`);
    const seen = checkLinesInPages(list, sheet, key);
    assert(seen.has(0) && seen.has(1), `${key}: the tags run from page 1 to page 2 (${Array.from(seen)})`);
    document.getElementById('stage').textContent = '';
  });

  test(`layout ${key}: a block that would leave little room is moved whole, not cut`, () => {
    const content = copy(sample);
    const base = { visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', tags: [], bullets: [] };
    content.sections = [{ id: 'sk', type: 'skills', title: 'Skills', visible: true, entries: [{ ...base, id: 'k1', text: `**Technical:** ${templates.get(key).layout === 'sidebar' ? LONG_PARAGRAPH.slice(0, 700) : LONG_PARAGRAPH}` }] }];
    const sheet = placeNearPageEnd(content, key, 'sk', 12);
    const pageH = 297 * (96 / 25.4);
    const top = sheet.getBoundingClientRect().top;
    assertEqual(sheet.querySelectorAll('.doc-cut, .doc-flowing').length, 0, `${key}: not cut`);
    const title = sheet.querySelector('[data-path="sections.sk.title"]');
    assertEqual(Math.floor((title.getBoundingClientRect().top - top) / pageH), 1, `${key}: moved to page 2`);
    document.getElementById('stage').textContent = '';
  });

  test(`layout ${key}: a long paragraph under an entry heading near a page end breaks between its lines`, () => {
    const content = copy(sample);
    content.sections = content.sections.filter((s) => s.id === 's2');
    const entry = content.sections[0].entries[0];
    entry.text = LONG_PARAGRAPH;
    const sheet = placeNearPageEnd(content, key, 's2', 70);
    const text = sheet.querySelector('[data-path="sections.s2.entries.e2.text"]');
    const head = sheet.querySelector('[data-id="e2"] .doc-entry-head');
    const pageH = 297 * (96 / 25.4);
    const top = sheet.getBoundingClientRect().top;
    assertEqual(Math.floor((head.getBoundingClientRect().top - top) / pageH), 0, `${key}: the heading stays on page 1`);
    const seen = checkLinesInPages(text, sheet, key);
    assert(seen.has(0) && seen.has(1), `${key}: the paragraph runs on (${Array.from(seen)})`);
    for (const unit of topUnits(sheet).filter((u) => !u.classList.contains('doc-flowing'))) {
      const r = unit.getBoundingClientRect();
      assertEqual(Math.floor((r.top - top) / pageH), Math.floor((r.bottom - 1 - top) / pageH), `${key}: ${describe(unit)} crosses a page edge`);
    }
    document.getElementById('stage').textContent = '';
  });
}

test('layout: the sample fits two pages in both templates', () => {
  const stage = document.getElementById('stage');
  for (const key of ['classic', 'modern']) {
    stage.textContent = '';
    const sheet = render.renderDocument(copy(sample), key, { editable: false, showHidden: false });
    stage.appendChild(sheet);
    assertEqual(render.layoutPages(sheet).pages, 2, key);
  }
  stage.textContent = '';
});

test('fitToWidth: scales the sheet down to the width, never up', () => {
  const stage = document.getElementById('stage');
  stage.textContent = '';
  const sheet = render.renderDocument(copy(sample), 'classic', { editable: false, showHidden: false });
  stage.appendChild(sheet);
  render.layoutPages(sheet);
  const full = sheet.offsetWidth;
  const scale = render.fitToWidth(sheet, full / 2);
  assert(Math.abs(scale - 0.5) < 0.01, `scale ${scale}`);
  const r = sheet.getBoundingClientRect();
  assert(Math.abs(r.width - full / 2) < 1, `drawn width ${r.width}`);
  assert(Math.abs(stage.getBoundingClientRect().height - r.height) < 2, 'layout height follows the scale');
  assertEqual(render.fitToWidth(sheet, full * 3), 1);
  stage.textContent = '';
});

// ---------- the photo: shown, hidden, the editor's empty slot ----------

const PNG_URL = 'data:image/png;base64,iVBORw0KGgo=';
const slotOf = (sheet) => sheet.querySelector('[data-photo-slot]');

for (const { key } of templates.list()) {
  test(`photo ${key}: photo_visible false keeps it off the page; an older document without the field shows it`, () => {
    const content = copy(sample);
    content.header.photo = 'photo-abc.png';
    assert(!('photo_visible' in content.header), 'the sample is an older document');
    for (const editable of [false, true]) {
      let sheet = render.renderDocument(content, key, { editable, showHidden: !editable ? false : true, photoUrl: PNG_URL, photoSlot: editable });
      assertEqual(sheet.querySelectorAll('img.doc-photo').length, 1, 'no field: shown');
      content.header.photo_visible = true;
      sheet = render.renderDocument(content, key, { editable, showHidden: true, photoUrl: PNG_URL, photoSlot: editable });
      assertEqual(sheet.querySelectorAll('img.doc-photo').length, 1, 'true: shown');
      content.header.photo_visible = false;
      sheet = render.renderDocument(content, key, { editable, showHidden: true, photoUrl: PNG_URL, photoSlot: editable });
      assertEqual(sheet.querySelectorAll('img.doc-photo, .doc-photo-frame').length, 0, 'false: off the page, no slot either');
      const block = render.renderBlock(content, key, { editable, showHidden: true, photoUrl: PNG_URL }, templates.get(key).layout === 'sidebar' ? 'contacts' : 'header');
      assertEqual(block.querySelectorAll('img.doc-photo').length, 0, 'the block update too');
      delete content.header.photo_visible;
    }
  });

  test(`photo ${key}: the empty slot shows only when editing a résumé without a photo`, () => {
    const content = copy(sample);
    let sheet = render.renderDocument(content, key, { editable: true, showHidden: true, photoSlot: true });
    const slot = slotOf(sheet);
    assert(slot, 'editing, no photo: the slot');
    assert(slot.classList.contains('doc-photo-frame'), "at the template's photo size");
    assertEqual(slot.getAttribute('role'), 'button');
    assertEqual(slot.textContent, i18n.t('doc.photo_slot'));
    assertEqual(slot.closest('[contenteditable]').getAttribute('contenteditable'), 'false');
    for (const opts of [
      { editable: false, showHidden: false, photoSlot: true }, // read-only, print
      { editable: false, showHidden: true, photoSlot: true }, // the import preview, history
      { editable: true, showHidden: true }, // not asked for
    ]) {
      sheet = render.renderDocument(content, key, opts);
      assertEqual(slotOf(sheet), null, JSON.stringify(opts));
    }
    content.header.photo_visible = false; // left by a photo dropped on import: means nothing
    sheet = render.renderDocument(content, key, { editable: true, showHidden: true, photoSlot: true });
    assert(slotOf(sheet), 'no photo and photo_visible false: the slot still shows');
    delete content.header.photo_visible;
    content.header.photo = 'photo-abc.png';
    sheet = render.renderDocument(content, key, { editable: true, showHidden: true, photoSlot: true, photoUrl: PNG_URL });
    assertEqual(slotOf(sheet), null, 'a photo: no slot');
  });

  test(`photo ${key}: the slot does not move a page break`, () => {
    const stage = document.getElementById('stage');
    stage.textContent = '';
    const content = copy(sample);
    const s2 = content.sections.find((s) => s.id === 's2');
    for (let n = 0; n < 4; n += 1) s2.entries.push(...copy(s2.entries).map((e) => ({ ...e, id: `${e.id}p${n}`, bullets: e.bullets.map((b) => ({ ...b, id: `${b.id}p${n}` })) })));
    const measure = (photoSlot) => {
      const sheet = render.renderDocument(content, key, { editable: true, showHidden: true, photoSlot });
      stage.appendChild(sheet);
      const { pages } = render.layoutPages(sheet);
      const top = sheet.getBoundingClientRect().top;
      const units = Array.from(sheet.querySelectorAll('.doc-keep')).map((el) => Math.round((el.getBoundingClientRect().top - top) * 10) / 10);
      const header = sheet.querySelector('.doc-header').getBoundingClientRect().height;
      const hasSlot = Boolean(slotOf(sheet));
      stage.textContent = '';
      return { pages, units, header, hasSlot };
    };
    const without = measure(false);
    const withSlot = measure(true);
    assert(withSlot.hasSlot && !without.hasSlot);
    assert(without.pages >= 2, `pages ${without.pages}`);
    assertEqual(withSlot.pages, without.pages, 'same page count');
    assertEqual(withSlot.header, without.header, 'same header height');
    assertEqual(withSlot.units, without.units, 'every block where it was');
  });
}

run();
