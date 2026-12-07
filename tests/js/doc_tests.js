// Tests for the résumé renderer: inline formatting, templates, render, page layout.
import { test, assert, assertEqual, run } from './harness.js';
import * as inline from '/js/doc/inline.js';
import * as templates from '/js/doc/templates.js';
import * as render from '/js/doc/render.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en'); // placeholders and page labels are interface strings
const sample = await (await fetch('/fixtures/sample_resume.json')).json();
const copy = (value) => JSON.parse(JSON.stringify(value));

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

test('templates: list has classic and modern with name keys', () => {
  const list = templates.list();
  assertEqual(list.map((t) => t.key), ['classic', 'modern']);
  for (const t of list) assert(typeof t.nameKey === 'string' && t.nameKey.startsWith('doc.template.'), t.key);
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

for (const key of ['classic', 'modern']) {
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
      assert(empty, 'empty section rendered');
      assertEqual(empty.querySelectorAll('.doc-entry').length, 0);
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

test('render: an empty bullet is left out when reading, kept when editing', () => {
  const content = copy(sample);
  content.sections[1].entries[0].bullets[0].text = '';
  const read = render.renderDocument(content, 'classic', { editable: false, showHidden: false });
  assertEqual(read.querySelectorAll('[data-id="b1"]').length, 0);
  assertEqual(read.querySelectorAll('.doc-bullet').length, 19);
  const edit = render.renderDocument(content, 'classic', { editable: true, showHidden: false });
  assertEqual(edit.querySelector('[data-id="b1"]').dataset.path, 'sections.s2.entries.e2.bullets.b1.text');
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

// ---------- page layout on screen ----------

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

for (const key of ['classic', 'modern']) {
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
    for (const unit of sheet.querySelectorAll('.doc-entry')) {
      const r = unit.getBoundingClientRect();
      if (r.height > pageH * 0.8) continue;
      const a = Math.floor((r.top - top) / pageH);
      const b = Math.floor((r.bottom - top - 1) / pageH);
      assertEqual(a, b, `entry ${unit.dataset.id} crosses a page edge`);
      const inPage = r.top - top - a * pageH;
      assert(inPage >= render.PAGE.marginTopMm * mm - 1, `entry ${unit.dataset.id} starts in the top margin`);
    }
    // A second layout gives the same result (pushes are reset first).
    assertEqual(render.layoutPages(sheet).pages, pages);
    stage.textContent = '';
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

run();
