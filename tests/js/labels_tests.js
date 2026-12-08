// Keyword labels: the rules (doc/labels.js, the same as labels.py on the same texts), the state
// operations and how labels follow edits, the marks on the page (and none when hidden, none in
// print), and the editor's Labels tab against the browser mock. Every person is invented.
import { test, assert, assertEqual, run } from './harness.js';
import { call } from '/js/bridge.js';
import * as i18n from '/js/i18n.js';
import * as inline from '/js/doc/inline.js';
import * as rules from '/js/doc/labels.js';
import * as render from '/js/doc/render.js';
import { createEditorState } from '/js/editor/state.js';
import { createPage } from '/js/editor/page.js';
import { renderResumeEditor, leaveResumeEditor, resumeEditorSession } from '/js/editor/resume_editor.js';
import * as rich from '/js/editor/rich_text.js';

await i18n.load('en');
const sample = await (await fetch('/fixtures/sample_resume.json')).json();
const letterSample = await (await fetch('/fixtures/sample_letter_en.json')).json();
const demo = await (await fetch('/fixtures/sample_labels.json')).json();
const copy = (value) => JSON.parse(JSON.stringify(value));
const stage = document.getElementById('stage');
const view = document.getElementById('view');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const serial = (el) => new XMLSerializer().serializeToString(el);

async function until(check, what, ms = 6000) {
  const end = Date.now() + ms;
  for (;;) {
    const value = check();
    if (value) return value;
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await sleep(40);
  }
}

const B1 = 'sections.s2.entries.e2.bullets.b1.text';
const B2 = 'sections.s2.entries.e2.bullets.b2.text';
const TAGS = 'sections.s4.entries.e8.tags.';
const at = (content, path, words) => rules.valueAt(content, path).indexOf(words);

// Every state of these tests checks, after each operation, undo and redo, that its labels all
// hold: clean() finds nothing to take away.
function stateWith(labels = null, content = copy(sample)) {
  if (labels) content.labels = labels;
  let time = 0;
  const state = createEditorState(content, 'classic', { now: () => (time += 5000) });
  state.subscribe(({ op, cause }) => {
    const { dropped } = rules.clean(state.get());
    if (dropped) throw new Error(`${cause} ${op.type}: ${dropped} label(s) no longer hold`);
  });
  return state;
}

// A small random generator with a seed, so a failure can be replayed.
function random(seed) {
  let x = seed >>> 0 || 1;
  return () => {
    x ^= x << 13;
    x >>>= 0;
    x ^= x >>> 17;
    x ^= x << 5;
    x >>>= 0;
    return x / 4294967296;
  };
}

// The field drawn with these marks and read back: always the field's own text.
function drawnText(path, text, marks) {
  const el = document.createElement('div');
  el.dataset.path = path;
  if (rules.isRich(path)) el.dataset.rich = '';
  el.append(...rules.nodes(el, text, marks));
  return rules.isRich(path) ? inline.fromNode(el) : el.textContent;
}

function assertHold(content, where) {
  const list = content.labels || [];
  for (const l of list) {
    const text = rules.valueAt(content, l.path);
    assert(typeof text === 'string', `${where}: ${l.path} exists`);
    assertEqual(text.slice(l.start, l.end), l.text, `${where}: label text`);
  }
  for (const a of list) {
    for (const b of list) assert(a === b || a.path !== b.path || a.end <= b.start || b.end <= a.start, `${where}: overlap ${JSON.stringify([a, b])}`);
  }
}

function label(content, path, words, group = 'g1', id = `l${Math.random().toString(16).slice(2, 8)}`) {
  const start = at(content, path, words);
  assert(start >= 0, `"${words}" is in ${path}`);
  return { id, group_id: group, path, start, end: start + words.length, text: words };
}

// ---------------------------------------------------------------------------
// The rules: the same answers as labels.py (tests/test_labels.py has these texts)

const visible = (text) => rules.shownPositions('paragraphs.p.text', text).map((i) => text[i]).join('');

test('the shown text follows the renderer, as in labels.py', () => {
  const cases = [
    ['5 * 3 = 15', '5 * 3 = 15'],
    ['a ** b', 'a ** b'],
    ['***x***', 'x'],
    ['**unclosed', '**unclosed'],
    ['[label](javascript:alert(1))', '[label](javascript:alert(1))'],
    ['[a](https://x.y) [b](mailto:a@b.c)', 'a b'],
    ['*a **b** c*', 'a b c'],
    ['x**y**z', 'xyz'],
    // JavaScript's \s has none of these: the link is drawn (labels.py agrees)
    ...['\x1c', '\x1d', '\x1e', '\x1f', '\x85'].map((c) => [`[a](https://x.y/${c}z)`, 'a']),
    ['See **bold** and [our site](https://example.com) and *it*', 'See bold and our site and it'],
  ];
  for (const [text, shown] of cases) {
    assertEqual(visible(text), shown, text);
    const holder = document.createElement('p');
    holder.append(...inline.toNodes(text));
    assertEqual(holder.textContent, shown, `${text} (rendered)`);
  }
  // a plain field shows its stars
  assertEqual(rules.shownPositions(`${TAGS}0`, '**C**'), [0, 1, 2, 3, 4]);
});

test('snap widens to the edge of a marker, as in labels.py', () => {
  const text = 'See **bold** and [our site](https://example.com) and *it*';
  const shown = rules.shownPositions('paragraphs.p.text', text);
  const link = text.indexOf('[our');
  assertEqual(rules.snap(text, link, link + 6, shown), [link, link + 6]);
  assertEqual(rules.snap(text, link + 1, text.indexOf('](') + 2, shown), [link + 1, text.indexOf(')') + 1]);
  assertEqual(rules.snap(text, 4, 5, shown), null, 'markers only');
  assertEqual(rules.snap(text, 5, 8, shown), [4, 8]);
});

test('labelable fields: never a name, a contact, a link or an address', () => {
  for (const path of ['header.title', 'sections.s1.title', B1, `${TAGS}2`, 'sections.s2.entries.e2.organisation']) assert(rules.labelable(path, 'resume'), path);
  for (const path of ['header.name', 'header.contacts.c1.label', 'sections.s2.entries.e2.link', 'recipient.lines.r1.text']) assert(!rules.labelable(path, 'resume') && !rules.labelable(path, 'letter'), path);
  for (const path of ['subject', 'greeting', 'closing', 'paragraphs.p1.text', 'sender.title']) assert(rules.labelable(path, 'letter'), path);
});

test('the demo labels of the samples hold (fixtures/sample_labels.json)', () => {
  for (const [set, content] of [['resume', sample], ['letter_en', letterSample]]) {
    for (const item of demo[set]) assert(at(content, item.path, item.text) >= 0, `${set}: ${item.text}`);
  }
});

// ---------------------------------------------------------------------------
// State operations

test('addLabel: one undo step, the document unsaved, snapped outward', () => {
  const state = stateWith();
  const content = state.get();
  const text = rules.valueAt(content, B1);
  const bold = text.indexOf('**+5');
  const made = state.apply({ type: 'addLabel', path: B1, start: bold + 2, end: bold + 4, groupId: 'g1' });
  assert(made.ok && made.id, JSON.stringify(made));
  const [l] = state.get().labels;
  assertEqual([l.start, l.end, l.group_id], [bold + 2, bold + 4, 'g1']);
  assert(state.dirty() && state.canUndo());
  state.undo();
  assertEqual(state.get().labels, undefined);
  assert(!state.dirty(), 'back to the saved document');
  // a range starting inside "**" widens to its start
  state.apply({ type: 'addLabel', path: B1, start: bold + 1, end: bold + 4, groupId: 'g1' });
  assertEqual(state.get().labels[0].start, bold);
});

test('addLabel refuses what cannot be labelled', () => {
  const state = stateWith();
  const c = state.get();
  const s = at(c, B1, 'export revenue');
  assertEqual(state.apply({ type: 'addLabel', path: 'header.name', start: 0, end: 3, groupId: 'g' }).reason, 'labels.not_here');
  assertEqual(state.apply({ type: 'addLabel', path: B1, start: 5, end: 5, groupId: 'g' }).reason, 'labels.nothing');
  assertEqual(state.apply({ type: 'addLabel', path: B1, start: s, end: s + 14, groupId: '' }).reason, 'editor.bad_value');
  assert(state.apply({ type: 'addLabel', path: B1, start: s, end: s + 14, groupId: 'g' }).ok);
  assertEqual(state.apply({ type: 'addLabel', path: B1, start: s + 3, end: s + 20, groupId: 'g' }).reason, 'labels.overlap');
  const long = state.apply({ type: 'addLabel', path: 'sections.s1.entries.e1.text', start: 0, end: 250, groupId: 'g' });
  assertEqual(long.reason, 'labels.too_long');
});

test('at most 300 labels; addLabels adds what fits in one step', () => {
  const content = copy(sample);
  const text = rules.valueAt(content, 'sections.s1.entries.e1.text');
  const items = [];
  for (let i = 0; i + 2 <= text.length && items.length < 320; i += 2) items.push({ path: 'sections.s1.entries.e1.text', start: i, end: i + 1, groupId: 'g' });
  const state = stateWith(null, content);
  const shown = rules.shownPositions('sections.s1.entries.e1.text', text).length;
  const res = state.apply({ type: 'addLabels', items });
  assert(res.ok);
  assert(res.ids.length <= rules.MAX_LABELS && res.ids.length > 0, String(res.ids.length));
  assert(shown < 600 || res.ids.length === rules.MAX_LABELS);
  state.undo();
  assertEqual(state.get().labels, undefined, 'one step');
});

test('setLabelGroup moves a label; removeLabel and removeLabels take them away', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue', 'g1', 'a'), label(content, B2, 'Led a team', 'g2', 'b')], content);
  assert(state.apply({ type: 'setLabelGroup', id: 'a', groupId: 'g2' }).ok);
  assertEqual(state.get().labels.map((l) => l.group_id), ['g2', 'g2']);
  assert(state.apply({ type: 'removeLabel', id: 'a' }).ok);
  assert(state.apply({ type: 'removeLabels', ids: ['b'] }).ok);
  assertEqual('labels' in state.get(), false, 'no labels key left');
  assertEqual(state.apply({ type: 'removeLabel', id: 'zz' }).reason, 'editor.not_found');
});

// ---------------------------------------------------------------------------
// Labels follow edits

function typed(state, path, value) {
  const res = state.apply({ type: 'setText', path, value, source: 'page' });
  assert(res.ok, JSON.stringify(res));
  return state.get().labels || [];
}

test('typing before a label moves it; inside makes it longer; across its edge cuts it; over all of it removes it', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue', 'g', 'a')], content);
  const text = rules.valueAt(content, B1);
  let [l] = typed(state, B1, `Truly ${text}`);
  assertEqual([l.start, l.text], [at(content, B1, 'export revenue') + 6, 'export revenue']);
  [l] = typed(state, B1, `Truly ${text}`.replace('export revenue', 'export net revenue'));
  assertEqual(l.text, 'export net revenue');
  [l] = typed(state, B1, `Truly ${text}`.replace('export revenue', 'xport net revenue'));
  assertEqual(l.text, 'xport net revenue', 'a letter deleted inside it');
  [l] = typed(state, B1, `Truly ${text}`.replace('Grew export revenue', 'Grewport net revenue'));
  assertEqual(l.text, 'port net revenue', 'an edit across its edge: what is left of it');
  [l] = typed(state, B1, `Truly ${text}`.replace('Grew export revenue', 'Grew sales'));
  assertEqual(l, undefined, 'all its words replaced');
  state.undo();
  assertEqual(state.get().labels[0].text, 'port net revenue', 'undo brings it back');
});

test('typing in another field leaves the labels as they are (same list)', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue')], content);
  const before = state.get().labels;
  typed(state, B2, `${rules.valueAt(content, B2)} More.`);
  assert(state.get().labels === before, 'not copied');
});

test('Enter inside a bullet sends the labels of its second part to the new bullet', () => {
  const content = copy(sample);
  const text = rules.valueAt(content, B1);
  const cut = text.indexOf(' in three years');
  const state = stateWith([label(content, B1, 'export revenue', 'g', 'a'), label(content, B1, 'three years', 'g', 'b')], content);
  const made = state.apply({ type: 'splitBullet', sectionId: 's2', entryId: 'e2', id: 'b1', before: text.slice(0, cut), after: text.slice(cut + 1) });
  assert(made.ok);
  const [a, b] = state.get().labels;
  assertEqual([a.path, a.text], [B1, 'export revenue']);
  assertEqual([b.path, b.start, b.text], [`sections.s2.entries.e2.bullets.${made.id}.text`, 3, 'three years']);
});

test('a keyword removed or added: the labels of the keywords after it follow', () => {
  const content = copy(sample);
  const state = stateWith([label(content, `${TAGS}0`, 'Salesforce', 'g', 'a'), label(content, `${TAGS}3`, 'Power BI', 'g', 'b')], content);
  state.apply({ type: 'removeTag', sectionId: 's4', entryId: 'e8', index: 0 });
  assertEqual(state.get().labels.map((l) => [l.id, l.path]), [['b', `${TAGS}2`]]);
  const added = state.apply({ type: 'addTag', sectionId: 's4', entryId: 'e8', index: 1, text: 'SAP' });
  assertEqual(added.index, 1);
  assertEqual(state.get().labels.map((l) => l.path), [`${TAGS}3`]);
});

test('a bullet, entry or section removed takes its labels; undo brings them back', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue', 'g', 'a'), label(content, `${TAGS}0`, 'Salesforce', 'g', 'b')], content);
  state.apply({ type: 'removeBullet', sectionId: 's2', entryId: 'e2', id: 'b1' });
  assertEqual(state.get().labels.map((l) => l.id), ['b']);
  state.apply({ type: 'removeSection', id: 's4' });
  assertEqual('labels' in state.get() ? state.get().labels : [], []);
  state.undo();
  state.undo();
  assertEqual(state.get().labels.map((l) => l.id), ['a', 'b']);
});

test('a document without labels: operations never add a labels key', () => {
  const state = stateWith();
  typed(state, B1, 'Changed.');
  state.apply({ type: 'splitBullet', sectionId: 's2', entryId: 'e2', id: 'b1', before: 'Chan', after: 'ged.' });
  state.apply({ type: 'removeTag', sectionId: 's4', entryId: 'e8', index: 0 });
  assertEqual('labels' in state.get(), false);
});

test('a letter: labels on its paragraphs, Enter in a paragraph moves them', () => {
  const content = copy(letterSample);
  const P2 = 'paragraphs.p2.text';
  const text = rules.valueAt(content, P2);
  const state = stateWith([label(content, P2, 'three new distributor networks', 'g', 'a')], content);
  const cut = text.indexOf('three new');
  const made = state.apply({ type: 'splitParagraph', id: 'p2', before: text.slice(0, cut).trimEnd(), after: text.slice(cut) });
  assert(made.ok, JSON.stringify(made));
  assertEqual(state.get().labels[0].path, `paragraphs.${made.id}.text`);
  assertEqual(state.get().labels[0].start, 0);
  assertEqual(state.apply({ type: 'addLabel', path: 'recipient.lines.r1.text', start: 0, end: 2, groupId: 'g' }).reason, 'labels.not_here');
});

test('typing stays cheap with 300 labels (no scan of the other fields)', () => {
  const content = copy(sample);
  const list = [];
  const fields = Array.from(rules.fieldTexts(content)).filter(([, t]) => t.length > 4);
  let n = 0;
  for (const [path, text] of fields) {
    for (let i = 0; i + 1 < text.length && list.length < 300; i += 3) {
      if (rules.snap(text, i, i + 1, rules.shownPositions(path, text))?.[0] === i && rules.snap(text, i, i + 1, rules.shownPositions(path, text))[1] === i + 1) {
        list.push({ id: `x${n += 1}`, group_id: 'g', path, start: i, end: i + 1, text: text[i] });
      }
    }
  }
  // Counted, not timed (a time limit failed now and then on a busy machine): a label of another
  // field is never read beyond its path, its path is read only a few times in all (no loop over
  // the 300 labels at each keystroke), and it stays the same object.
  let reads = 0;
  let pathReads = 0;
  const watched = new Set();
  content.labels = list.slice(0, 300).map((l) => {
    if (l.path === B2) return l;
    const proxy = new Proxy(l, { get(target, key) { if (key === 'path') pathReads += 1; else reads += 1; return target[key]; } });
    watched.add(proxy);
    return proxy;
  });
  assert(watched.size > 100, `${watched.size} labels on other fields`);
  let time = 0;
  const state = createEditorState(content, 'classic', { now: () => (time += 5000) });
  reads = 0;
  pathReads = 0;
  let value = rules.valueAt(content, B2);
  for (let i = 0; i < 200; i += 1) {
    value += 'x';
    assert(state.apply({ type: 'setText', path: B2, value, source: 'page' }).ok);
  }
  assertEqual(reads, 0, 'reads of labels on other fields');
  // At most 2 path reads per keystroke on average: one index of the fields (300 reads) fits;
  // a loop over all the labels at each keystroke would read 60,000.
  assert(pathReads <= 2 * 200, `${pathReads} path reads for 200 keystrokes`);
  const after = state.get().labels;
  assertEqual(after.filter((l) => watched.has(l)).length, watched.size);
  assertEqual(rules.clean(state.get()).dropped, 0);
});

// ---------------------------------------------------------------------------
// Fix round 1: an edit never duplicates words, labels never overlap

test('deleting "and Pyt" across two labels: the second keeps what is left, nothing is drawn twice', () => {
  const content = copy(sample);
  content.sections[1].entries[0].bullets[0].text = 'Python and Python scripts';
  const state = stateWith([
    { id: 'a', group_id: 'g', path: B1, start: 0, end: 6, text: 'Python' },
    { id: 'b', group_id: 'g', path: B1, start: 11, end: 17, text: 'Python' },
  ], content);
  const labels = typed(state, B1, 'Python hon scripts');
  assertEqual(labels.map((l) => [l.start, l.end, l.text]), [[0, 6, 'Python'], [7, 10, 'hon']]);
  assertEqual(drawnText(B1, 'Python hon scripts', labels.map((l) => ({ ...l, color: 'blue', group: 'g' }))), 'Python hon scripts');
  // the whole of a label's words replaced: it goes (it never jumps to another copy)
  assertEqual(typed(state, B1, 'Python and scripts').map((l) => l.text), ['Python']);
});

test('pending suggestions after an edit: each at its own copy of the words, never two on one', () => {
  const p1 = { key: 'p1', path: B1, start: 0, end: 6, text: 'Python' };
  const p2 = { key: 'p2', path: B1, start: 11, end: 17, text: 'Python' };
  const taken = [];
  const one = rules.settle(p1, 'XX Python and Python', taken);
  taken.push(one);
  const two = rules.settle(p2, 'XX Python and Python', taken);
  assertEqual([one.start, two.start], [3, 14]);
  const only = rules.settle(p1, 'Python only', []);
  assertEqual(rules.settle(p2, 'Python only', [only]), null, 'one copy left: one suggestion');
  // a copy a label already covers is not taken
  assertEqual(rules.settle(p2, 'Python only', [{ path: B1, start: 0, end: 6 }]), null);
});

test('typing stars next to labels never makes them overlap or draws a word twice', () => {
  // each shown character labelled, then each two side by side ("a*" and "*b" in "a**b": a bold
  // typed after them hides the stars, both widen to the marker's edge and would overlap)
  for (const base of ['ab', '**ab', 'a*b', 'a**b', '*a b*', 'x a b y', 'a **b c']) {
    for (const insert of ['*', '**', '***']) {
      for (let at = 0; at <= base.length; at += 1) {
        for (const width of [1, 2]) {
          const content = copy(sample);
          content.sections[1].entries[0].bullets[0].text = base;
          const marks = [];
          const shown = rules.shownPositions(B1, base);
          for (let k = 0; k + width <= shown.length; k += width) {
            const [i, j] = [shown[k], shown[k + width - 1] + 1];
            marks.push({ id: `m${i}`, group_id: 'g', path: B1, start: i, end: j, text: base.slice(i, j) });
          }
          const state = stateWith(marks, content);
          const now = base.slice(0, at) + insert + base.slice(at);
          const labels = typed(state, B1, now);
          assertHold(state.get(), `${base} + ${insert} at ${at}`);
          assertEqual(drawnText(B1, now, labels.map((l) => ({ ...l, color: 'blue', group: 'g' }))), now, `${base} + ${insert} at ${at}`);
        }
      }
    }
  }
});

test('nodes() draws each character once, whatever the marks', () => {
  const next = random(7);
  const texts = Array.from(rules.fieldTexts(sample)).filter(([, t]) => t.length > 3).slice(0, 25);
  texts.push([B1, 'See **bold** and [our site](https://example.com) and *it*'], [B1, '***x*** a ** b'], [`${TAGS}0`, '**C**']);
  for (let round = 0; round < 400; round += 1) {
    const [path, text] = texts[Math.floor(next() * texts.length)];
    const marks = [];
    const n = Math.floor(next() * 6);
    for (let i = 0; i < n; i += 1) {
      const a = Math.floor(next() * (text.length + 10)) - 5;
      const b = a + Math.floor(next() * 30) - 3;
      marks.push({ id: `r${i}`, start: a, end: b, color: 'teal', group: 'g', pending: next() < 0.3 });
    }
    if (next() < 0.2) marks.push({ id: 'nan', start: NaN, end: 4, color: 'teal', group: 'g' });
    assertEqual(drawnText(path, text, marks), text, `${path} ${JSON.stringify(marks)}`);
  }
});

// Random edits against the same document without labels. The bullets start with the same word
// labelled several times ("Python" three times in one field), and the steps type, delete over a
// selection, split, merge, undo, redo, add a label and "Label every occurrence", with emoji,
// flags, ZWJ sequences and accents. After each step: the texts are the reference's, labels hold
// whole characters, nothing is drawn twice, and a label never jumps: after an edit it still
// covers some of its own characters (or characters typed inside it).
test('random edits on labelled bullets: the text is the one without labels; labels hold', () => {
  const words = ['Python', 'Led', ' ', '*', '**', 'x', '😀', '🙂', 'é', '́', '👩‍💻', '🇫🇷', '[a](https://x.y)'];
  const start = (content) => {
    const bullets = content.sections[1].entries[0].bullets;
    bullets[0].text = 'Python and Python scripts in Python';
    bullets[1].text = 'Led 😀 team, Led café 🇫🇷 sales';
    return content;
  };
  const runs = [];
  for (const seed of [1, 2, 3, 4, 5, 6, 7, 8]) {
    const next = random(seed);
    const pick = (list) => list[Math.floor(next() * list.length)];
    const content = start(copy(sample));
    const plain = createEditorState(start(copy(sample)), 'classic', { now: (() => { let t = 0; return () => (t += 5000); })() });
    const b1 = rules.valueAt(content, B1);
    const b2 = rules.valueAt(content, B2);
    const own = (path, text, w, from = 0, id = `${w}${from}`) => ({ id: id.replace(/[^\w]/g, '_'), group_id: 'g', path, start: text.indexOf(w, from), end: text.indexOf(w, from) + w.length, text: w });
    const state = stateWith([
      own(B1, b1, 'Python', 0, 'p1'), own(B1, b1, 'Python', 1, 'p2'), own(B1, b1, 'Python', 12, 'p3'),
      own(B2, b2, 'Led', 0, 'l1'), own(B2, b2, 'Led', 1, 'l2'), own(B2, b2, '😀', 0, 'e1'), own(B2, b2, 'café', 0, 'c1'),
    ], content);
    const bulletsOf = (s) => s.get().sections[1].entries[0].bullets;
    let steps = 0;
    for (let step = 0; step < 150; step += 1) {
      const where = `seed ${seed} step ${step}`;
      const both = (fn) => {
        const r1 = fn(plain);
        const r2 = fn(state);
        assertEqual(Boolean(r1), Boolean(r2), `${where}: same outcome`);
      };
      const i = Math.floor(next() * bulletsOf(plain).length);
      const pathIn = (s) => `sections.s2.entries.e2.bullets.${bulletsOf(s)[i].id}.text`;
      const text = bulletsOf(plain)[i].text;
      // a caret is never inside a surrogate pair (the page counts whole code points)
      const whole = (p) => (p > 0 && p < text.length && /[\udc00-\udfff]/.test(text[p]) && /[\ud800-\udbff]/.test(text[p - 1]) ? p - 1 : p);
      const a = whole(Math.floor(next() * (text.length + 1)));
      const b = Math.max(a, whole(Math.min(text.length, a + Math.floor(next() * 12))));
      const kind = next();
      // a typed edit: [a, b) of field `path` replaced by `word`; each label must still cover
      // some of its own characters, or characters typed inside it
      let edit = null;
      const before = new Map((state.get().labels || []).map((l) => [l.id, l]));
      if (kind < 0.3) {
        const word = pick(words);
        edit = { at: a, to: a, word };
        both((s) => s.apply({ type: 'setText', path: pathIn(s), value: text.slice(0, a) + word + text.slice(a), source: 'page' }).ok);
      } else if (kind < 0.42) {
        const word = next() < 0.5 ? '' : pick(words);
        edit = { at: a, to: b, word };
        both((s) => s.apply({ type: 'setText', path: pathIn(s), value: text.slice(0, a) + word + text.slice(b), source: 'page' }).ok);
      } else if (kind < 0.52 && bulletsOf(plain).length < 25) {
        both((s) => s.apply({ type: 'splitBullet', sectionId: 's2', entryId: 'e2', id: bulletsOf(s)[i].id, before: text.slice(0, a), after: text.slice(a) }).ok);
      } else if (kind < 0.6 && i + 1 < bulletsOf(plain).length) {
        // merge: Backspace at the start of the next bullet joins it to this one
        const second = bulletsOf(plain)[i + 1].text;
        edit = { at: text.length, to: text.length, word: second };
        both((s) => s.apply({ type: 'setText', path: pathIn(s), value: text + second, noMerge: true }).ok);
        both((s) => s.apply({ type: 'removeBullet', sectionId: 's2', entryId: 'e2', id: bulletsOf(s)[i + 1].id }).ok);
      } else if (kind < 0.7) {
        both((s) => s.undo());
      } else if (kind < 0.78) {
        both((s) => s.redo());
      } else if (kind < 0.88) {
        // "Label every occurrence" of a label's words (the reference takes a step that changes
        // no text, so both have the same undo steps)
        const list = state.get().labels || [];
        if (list.length) {
          const l = pick(list);
          const items = rules.occurrences(state.get(), l.text)
            .filter((s) => !list.some((x) => x.path === s.path && x.start < s.end && s.start < x.end))
            .map((s) => ({ ...s, groupId: 'g' }));
          const res = state.apply({ type: 'addLabels', items });
          if (res.ok && res.ids.length) plain.apply({ type: 'toggleSection', id: 's6' });
        }
      } else if (b > a) {
        const had = (state.get().labels || []).length;
        state.apply({ type: 'addLabel', path: pathIn(state), start: a, end: b, groupId: 'g' });
        if ((state.get().labels || []).length !== had) plain.apply({ type: 'toggleSection', id: 's6' });
      }
      steps += 1;
      assertEqual(Array.from(rules.fieldTexts(state.get()).values()), Array.from(rules.fieldTexts(plain.get()).values()), where);
      assertWhole(state.get(), where);
      if (edit) {
        const path = pathIn(state);
        const d = edit.word.length - (edit.to - edit.at);
        for (const l of state.get().labels || []) {
          const old = before.get(l.id);
          if (!old || old.path !== path) continue;
          // the old label's characters where they are now, and what was typed
          const spans = [[old.start, Math.min(old.end, edit.at)], [Math.max(old.start, edit.to) + d, old.end + d], [edit.at, edit.at + edit.word.length]];
          assert(spans.some(([x, y]) => x < y && l.start < y && x < l.end), `${where}: ${JSON.stringify(old)} jumped to ${JSON.stringify(l)}`);
        }
      }
      for (const [path, value] of rules.fieldTexts(state.get())) {
        const marks = (state.get().labels || []).filter((l) => l.path === path).map((l) => ({ ...l, color: 'blue', group: 'g' }));
        if (marks.length) assertEqual(drawnText(path, value, marks), value, `${where}: ${path} drawn`);
      }
    }
    runs.push(steps);
  }
  assertEqual(runs.length, 8);
});

// ---------------------------------------------------------------------------
// clean, occurrences, drawing

test('clean drops labels that no longer hold, and moves outward an edge inside a character', () => {
  const content = copy(sample);
  content.sections[1].entries[0].bullets[1].text = 'Team spirit 🙂es and café';
  content.labels = [
    label(content, B1, 'export revenue', 'g1', 'a'),
    { ...label(content, B1, 'three years', 'g1', 'c'), text: 'nope' },
    { id: 'd', group_id: 'g1', path: B2, start: 5, end: 13, text: 'spirit \ud83d' }, // the reproduced case
    { id: 'e', group_id: 'g1', path: B2, start: 21, end: 25, text: 'cafe' }, // its accent left out
    { id: 'f', group_id: 'g1', path: B2, start: 0, end: 4, text: 'Te\ud800m' }, // not well formed
  ];
  const { content: out, dropped } = rules.clean(content);
  assertEqual(out.labels.map((l) => [l.id, l.text]), [['a', 'export revenue'], ['d', 'spirit 🙂'], ['e', 'café']]);
  assertEqual(dropped, 4, 'two dropped, two repaired: all counted');
  const same = rules.clean(out);
  assert(same.content === out && same.dropped === 0, 'nothing to do: the same object');
});

// The same cases as labels.py (tests/test_labels.py CHARACTER_CASES).
test('an offset inside a character is found as in labels.py', () => {
  const cases = [
    ['a\u{1F600}b', [2]],
    ['éx', [1]],
    ['\u{1F469}‍\u{1F4BB}', [1, 2, 3, 4]],
    ['\u{1F1EB}\u{1F1F7}\u{1F1EB}\u{1F1F7}', [1, 2, 3, 5, 6, 7]],
    ['x‍y', [1, 2]],
    ['\u{1F44D}\u{1F3FD}', [1, 2, 3]],
    ['a\ud83d b', []],
    ['1️⃣', [1, 2]],
  ];
  for (const [text, inside] of cases) {
    const found = [];
    for (let p = 0; p <= text.length; p += 1) if (rules.splits(text, p)) found.push(p);
    assertEqual(found, inside, JSON.stringify(text));
  }
  const shown = (t) => [...Array(t.length).keys()];
  assertEqual(rules.snap('Dev 👩‍💻 lead', 5, 7, shown('Dev 👩‍💻 lead')), [4, 9], 'a ZWJ sequence stays whole');
  assertEqual(rules.snap('café bar', 0, 4, shown('café bar')), [0, 5], 'the accent goes with its letter');
  assertEqual(rules.snap('Made in 🇫🇷🇫🇷', 10, 14, shown('Made in 🇫🇷🇫🇷')), [8, 16], 'flags stay whole');
});

// Replace `from..to` of the field by `insert`, as typing over a selection does.
function retype(state, path, from, to, insert) {
  const text = rules.valueAt(state.get(), path);
  return typed(state, path, text.slice(0, from) + insert + text.slice(to));
}

function assertWhole(content, where) {
  assertHold(content, where);
  for (const l of content.labels || []) {
    const text = rules.valueAt(content, l.path);
    assert(!rules.splits(text, l.start) && !rules.splits(text, l.end), `${where}: ${JSON.stringify(l)} cuts a character`);
    assert(rules.wellFormed(l.text), `${where}: ${JSON.stringify(l.text)} holds half a character`);
  }
}

test('😀 replaced by 🙂 (same first unit) never leaves half a character in a label', () => {
  const base = 'Team spirit 😀 yes';
  const e = base.indexOf('😀');
  const setup = (words) => {
    const content = copy(sample);
    content.sections[1].entries[0].bullets[0].text = base;
    return stateWith([{ id: 'a', group_id: 'g', path: B1, start: base.indexOf(words), end: base.indexOf(words) + words.length, text: words }], content);
  };
  // the reproduced case: "😀 y" selected, "🙂" typed
  let state = setup('spirit 😀');
  let labels = retype(state, B1, e, e + 4, '🙂');
  assertWhole(state.get(), 'reproduced');
  assertEqual(labels.map((l) => l.text), ['spirit ']);
  // across its end edge: the emoji replaced
  state = setup('spirit 😀');
  assertEqual(retype(state, B1, e, e + 2, '🙂').map((l) => l.text), ['spirit 🙂']);
  // across its start edge
  state = setup('😀 yes');
  assertEqual(retype(state, B1, e, e + 2, '🙂').map((l) => l.text), ['🙂 yes']);
  state = setup('😀 yes');
  assertEqual(retype(state, B1, e - 3, e + 2, '🙂').map((l) => l.text), [' yes']);
  // both edges: the label was only the emoji, all its words replaced
  state = setup('😀');
  assertEqual(retype(state, B1, e, e + 2, '🙂'), []);
  assertWhole(state.get(), 'both edges');
});

test('every edit next to emoji, flags, ZWJ sequences and accents keeps labels whole', () => {
  const bases = ['Team spirit 😀 yes', 'Dev 👩‍💻 lead', 'Made in 🇫🇷🇫🇷 now', 'café bar', 'ok 👍🏽 1️⃣'];
  const inserts = ['', '🙂', '😀', '́', '‍', '🇫', '🏽', 'x', '👩‍💻'];
  for (const base of bases) {
    const content = copy(sample);
    content.sections[1].entries[0].bullets[0].text = base;
    // labelled word by word, then character by character (labels side by side: a flag typed
    // before two flags pairs them up anew, and the snapped labels would overlap)
    const byWord = [];
    let at = 0;
    base.split(' ').forEach((w, i) => {
      if (w) byWord.push({ id: `w${i}`, group_id: 'g', path: B1, start: at, end: at + w.length, text: w });
      at += w.length + 1;
    });
    const byCharacter = [];
    let from = 0;
    for (let p = 1; p <= base.length; p += 1) {
      if (rules.splits(base, p)) continue;
      if (base.slice(from, p) !== ' ') byCharacter.push({ id: `c${from}`, group_id: 'g', path: B1, start: from, end: p, text: base.slice(from, p) });
      from = p;
    }
    for (const labels of [byWord, byCharacter]) {
      content.labels = labels;
      assertWhole(content, `${base} as given`);
      for (let a = 0; a <= base.length; a += 1) {
        for (let b = a; b <= Math.min(base.length, a + 6); b += 1) {
          for (const insert of inserts) {
            const now = base.slice(0, a) + insert + base.slice(b);
            if (!rules.wellFormed(now)) continue; // the page never makes half a character
            const state = createEditorState({ ...content }, 'classic');
            state.apply({ type: 'setText', path: B1, value: now, source: 'page' });
            assertWhole(state.get(), `${JSON.stringify(base)} [${a},${b}) <- ${JSON.stringify(insert)}`);
          }
        }
      }
    }
  }
});

test('pending suggestions next to emoji stay whole', () => {
  const text = 'Team spirit 🙂es';
  const one = rules.settle({ key: 'p', path: B1, start: 5, end: 13, text: 'spirit \ud83d' }, text, []);
  assertEqual([one.start, one.end, one.text], [5, 14, 'spirit 🙂']);
  const two = rules.settle({ key: 'q', path: B1, start: 0, end: 4, text: 'Team' }, `😀${text}`, []);
  assertEqual([two.start, two.text], [2, 'Team'], 'shifted past the emoji');
  assertEqual(rules.settle({ key: 'r', path: B1, start: 0, end: 1, text: '\ud83d' }, text, []).text, '🙂', 'half a character is never suggested: the whole one is');
  const accented = copy(sample);
  accented.sections[1].entries[0].bullets[0].text = 'café and cafe';
  assertEqual(rules.occurrences(accented, 'cafe').filter((s) => s.path === B1).map((s) => s.start), [10], 'an accented copy is another word');
});

test('every occurrence: whole words, case ignored, never inside a marker', () => {
  const content = copy(sample);
  const spots = rules.occurrences(content, 'MILLION EUROS');
  assert(spots.length >= 2, JSON.stringify(spots));
  for (const s of spots) assertEqual(rules.valueAt(content, s.path).slice(s.start, s.end).toLowerCase(), 'million euros');
  assertEqual(rules.occurrences(content, 'sales').some((s) => rules.valueAt(content, s.path).slice(s.start, s.end + 1) === 'salesf'), false);
});

test('a decorated field reads back as its stored text', () => {
  const content = copy(sample);
  const text = rules.valueAt(content, B1);
  const el = document.createElement('li');
  el.dataset.rich = '';
  el.dataset.path = B1;
  const bold = text.indexOf('**+5');
  el.append(...rules.nodes(el, text, [{ id: 'a', start: 0, end: bold + 4, color: 'blue', group: 'g' }]));
  assertEqual(inline.fromNode(el), text);
  assert(el.querySelectorAll('.lbl').length >= 2, 'the mark is cut at the bold');
  assertEqual(Array.from(el.querySelectorAll('.lbl')).map((s) => s.textContent).join(''), text.slice(0, bold).concat(text.slice(bold + 2, bold + 4)));
});

test('print and the PDF never draw labels', () => {
  const content = copy(sample);
  content.labels = [label(content, B1, 'export revenue')];
  const sheet = render.renderDocument(content, 'classic', {});
  assertEqual(sheet.querySelectorAll('.lbl, [data-label]').length, 0);
  const plain = render.renderDocument(copy(sample), 'classic', {});
  assertEqual(serial(sheet), serial(plain));
});

// ---------------------------------------------------------------------------
// The page

function layerFor(state, page, color = 'green') {
  const byPath = () => {
    const out = new Map();
    for (const l of state.get().labels || []) {
      if (!out.has(l.path)) out.set(l.path, []);
      out.get(l.path).push({ id: l.id, start: l.start, end: l.end, color, group: l.group_id });
    }
    return out;
  };
  const draw = (el) => {
    const marks = byPath().get(el.dataset.path);
    const value = rules.valueAt(state.get(), el.dataset.path);
    el.replaceChildren(...(marks ? rules.nodes(el, value, marks) : render.fieldNodes(el, value)));
  };
  return {
    fieldNodes: (el, value) => (byPath().get(el.dataset.path) ? rules.nodes(el, value, byPath().get(el.dataset.path)) : render.fieldNodes(el, value)),
    decorate: (root) => root.querySelectorAll('[data-path]').forEach(draw),
    refresh: () => page.sheet().querySelectorAll('[data-path]').forEach(draw),
  };
}

test('hidden labels: the page is exactly the page of a document without labels', () => {
  const content = copy(sample);
  content.labels = [label(content, B1, 'export revenue')];
  const a = createPage({ state: stateWith(null, content), scroller: stage });
  stage.replaceChildren(a.element);
  a.render();
  const withLabels = serial(a.sheet());
  a.destroy();
  const b = createPage({ state: stateWith(), scroller: stage });
  stage.replaceChildren(b.element);
  b.render();
  assertEqual(withLabels, serial(b.sheet()));
  b.destroy();
});

test('shown labels: marks on the page; a label change draws only the marks', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue', 'g', 'a')], content);
  const page = createPage({ state, scroller: stage });
  stage.replaceChildren(page.element);
  page.setLabels(layerFor(state, page));
  page.render();
  const sheet = page.sheet();
  assertEqual(Array.from(sheet.querySelectorAll('.lbl')).map((s) => s.textContent), ['export revenue']);
  const section = sheet.querySelector('[data-id="s2"]');
  state.apply({ type: 'addLabel', path: B2, start: 0, end: 3, groupId: 'g' });
  assert(sheet.querySelector('[data-id="s2"]') === section, 'the section was not drawn again');
  assertEqual(sheet.querySelectorAll('.lbl').length, 2);
  state.undo();
  assertEqual(sheet.querySelectorAll('.lbl').length, 1);
  page.setLabels(null);
  page.render();
  assertEqual(page.sheet().querySelectorAll('.lbl').length, 0);
  page.destroy();
});

// ---------------------------------------------------------------------------
// The editor, against the browser mock

async function openEditor() {
  leaveResumeEditor();
  const profile = await call('profile_create', `Labeller ${Math.random().toString(16).slice(2, 6)}`);
  await call('profile_open', profile.id);
  view.replaceChildren(renderResumeEditor({ state: { active: profile }, params: {}, setParams: () => {}, go: () => {} }));
  await until(() => view.querySelector('.ed-page .doc-sheet'), 'the page');
  await until(() => view.querySelector('.lbl-panel .lbl-groups'), 'the label groups');
  return profile;
}

test('the side panel tabs fit in French', async () => {
  await i18n.load('fr');
  try {
    await openEditor();
    await document.fonts.ready;
    const bar = view.querySelector('.ed-tabs');
    const tabs = Array.from(bar.querySelectorAll('[role="tab"]'));
    assertEqual(tabs.map((tab) => tab.textContent), ['Structure', 'Typographie', 'Étiquettes']);
    const right = bar.getBoundingClientRect().right;
    for (const tab of tabs) {
      assert(tab.getBoundingClientRect().right <= right + 0.5, `${tab.textContent} is not cut off`);
      assert(tab.scrollWidth <= tab.clientWidth + 1, `${tab.textContent} fits in its tab`);
    }
  } finally {
    leaveResumeEditor();
    await i18n.load('en');
  }
});

test('the sample opens with three groups and its labels; Show labels draws them', async () => {
  await openEditor();
  const toggle = view.querySelector('.ed-tools .lbl-toggle');
  assert(toggle, 'the switch is in the tool row');
  assertEqual(toggle.getAttribute('aria-pressed'), 'false');
  assertEqual(view.querySelectorAll('.ed-page .lbl').length, 0, 'hidden by default');
  const names = Array.from(view.querySelectorAll('.lbl-group-text')).map((el) => el.textContent);
  assertEqual(names, ['Results', 'Leadership', 'Tools']);
  assertEqual(Array.from(view.querySelectorAll('.lbl-count [aria-hidden]')).map((el) => el.textContent), ['2', '1', '2']);
  toggle.click();
  await until(() => view.querySelectorAll('.ed-page .lbl').length >= 5, 'the marks');
  assertEqual(toggle.getAttribute('aria-pressed'), 'true');
  assertEqual((await call('label_groups_list')).view.shown, true, 'remembered for the profile');
  toggle.click();
  await until(() => view.querySelectorAll('.ed-page .lbl').length === 0, 'no marks');
});

test('focusing a group dims the others; expanding lists its texts', async () => {
  await openEditor();
  view.querySelector('.lbl-group-name').click(); // Results: also shows the labels
  await until(() => view.querySelector('.ed-page .doc-sheet.lbl-focusing'), 'focus');
  const lit = Array.from(view.querySelectorAll('.ed-page .lbl.is-focus')).map((s) => s.textContent);
  assert(lit.includes('export revenue') && !lit.includes('Salesforce'), lit.join(', '));
  view.querySelector('.lbl-expand').click();
  await until(() => view.querySelector('.lbl-texts .lbl-text'), 'the texts');
  assertEqual(Array.from(view.querySelectorAll('.lbl-group .lbl-texts .lbl-text')).map((b) => b.textContent), ['export revenue', 'Ranked first of twelve representatives']);
});

test('experience bands: one per experience entry, only when on', async () => {
  await openEditor();
  assertEqual(view.querySelectorAll('.ed-page .lbl-band').length, 0);
  const bands = Array.from(view.querySelectorAll('.lbl-switch input'))[1];
  bands.click();
  await until(() => view.querySelectorAll('.ed-page .lbl-band').length === 3, 'three bands');
  const first = view.querySelector('.ed-page .doc-entry[data-id="e2"]');
  assert(first.style.getPropertyValue('--lbl-band').includes('green'), first.style.getPropertyValue('--lbl-band'));
});

test('suggestions arrive as pending marks; Confirm all is one undo step', async () => {
  await openEditor();
  await call('ai_set_mode', 'copy_paste');
  const before = (await call('documents_list', 'resume'))[0];
  view.querySelector('.lbl-actions .btn:nth-child(2)').click(); // Suggest labels
  const proceed = await until(() => Array.from(document.querySelectorAll('.dialog .btn-primary')).find((b) => b.textContent === 'Continue') || document.querySelector('#ai-paste-box'), 'the AI panel');
  if (proceed.click && proceed.tagName === 'BUTTON') proceed.click();
  const answer = window.tailoredMockLabelAnswer();
  assert(answer.includes('labels'), answer);
  const box = await until(() => document.querySelector('#ai-paste-box'), 'the paste box');
  box.value = answer;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  const check = Array.from(document.querySelectorAll('.dialog button')).find((b) => b.textContent === 'Check answer');
  check.click();
  await until(() => view.querySelector('.lbl-pending'), 'the pending list', 8000).catch((exc) => { throw new Error(`${exc.message}: ${(document.querySelector('.dialog') || {}).textContent} | ${(document.querySelector('.ed-toast') || {}).textContent}`); });
  const pending = view.querySelectorAll('.lbl-pending-row').length;
  assert(pending >= 2, String(pending));
  await until(() => view.querySelectorAll('.ed-page .lbl.is-pending').length >= 2, 'pending marks');
  const count = () => view.querySelectorAll('.ed-page .lbl:not(.is-pending)').length;
  const had = count();
  Array.from(view.querySelectorAll('.lbl-pending .btn')).find((b) => b.textContent === 'Confirm all').click();
  await until(() => !view.querySelector('.lbl-pending') && count() >= had + pending, 'accepted');
  view.querySelector('.ed-tools button[aria-keyshortcuts="Meta+Z"]').click();
  await until(() => count() === had, 'undone in one step');
  assert(before, 'a document');
});

test('Command+1 labels the selected words with the first group, labels hidden or not', async () => {
  await openEditor();
  const state = resumeEditorSession().state;
  const path = 'sections.s2.entries.e3.bullets.b6.text';
  const field = view.querySelector(`[data-path="${path}"]`);
  field.focus();
  rich.setSelectionOffsets(field, 0, 7); // "Managed"
  const before = state.get().labels.length;
  const key = new KeyboardEvent('keydown', { key: '1', metaKey: true, bubbles: true, cancelable: true });
  field.dispatchEvent(key);
  assert(key.defaultPrevented, 'the keys are taken with a selection');
  const added = state.get().labels.find((l) => l.path === path);
  assertEqual([state.get().labels.length, added.text], [before + 1, 'Managed']);
  const results = (await call('label_groups_list')).groups[0];
  assertEqual(added.group_id, results.id);
  await until(() => view.querySelector('.ed-tools .lbl-toggle').getAttribute('aria-pressed') === 'true', 'labels shown');
  assertEqual((await call('label_groups_list')).view.shown, false, 'shown for this session only: the saved choice is unchanged');
  // no selection: the keys are left alone
  window.getSelection().removeAllRanges();
  const free = new KeyboardEvent('keydown', { key: '2', metaKey: true, bubbles: true, cancelable: true });
  document.body.dispatchEvent(free);
  assert(!free.defaultPrevented, 'not taken without a selection');
});

test('Command+1 is left alone while a panel control has the focus', async () => {
  await openEditor();
  const state = resumeEditorSession().state;
  const path = 'sections.s2.entries.e3.bullets.b6.text';
  const field = view.querySelector(`[data-path="${path}"]`);
  view.querySelector('#ed-tab-labels').click(); // the Labels tab
  const input = view.querySelector('.lbl-panel .lbl-switch input');
  input.focus();
  // words selected on the page while the focus stays in the panel (as WebKit keeps a page
  // selection when a control takes the focus; Chrome would move the focus to an editable field,
  // so the field is not editable while the range is set)
  const editable = field.getAttribute('contenteditable');
  field.setAttribute('contenteditable', 'false');
  const range = document.createRange();
  range.setStart(document.createTreeWalker(field, NodeFilter.SHOW_TEXT).nextNode(), 0);
  range.setEnd(range.startContainer, 7);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
  if (editable === null) field.removeAttribute('contenteditable');
  else field.setAttribute('contenteditable', editable);
  assert(document.activeElement === input, 'the panel control has the focus');
  assertEqual(window.getSelection().toString(), 'Managed', 'the words are selected on the page');
  const before = state.get().labels.length;
  const key = new KeyboardEvent('keydown', { key: '1', metaKey: true, bubbles: true, cancelable: true });
  input.dispatchEvent(key);
  assert(!key.defaultPrevented, 'not taken from a panel control');
  assertEqual(state.get().labels.length, before);
});

test('deleting a group takes its labels for good: Undo never brings them back', async () => {
  await openEditor();
  const state = resumeEditorSession().state;
  const group = (await call('label_groups_list')).groups[0];
  const n = state.get().labels.filter((l) => l.group_id === group.id).length;
  assert(n > 0, 'the group labels something');
  // a step before the delete, so there is something to undo
  const s = at(state.get(), B2, 'three time zones');
  assert(state.apply({ type: 'addLabel', path: B2, start: s, end: s + 16, groupId: group.id }).ok);
  view.querySelector(`[data-k="more-${group.id}"]`).click();
  const del = await until(() => Array.from(document.querySelectorAll('.menu-item.is-danger')).find((b) => b.textContent.includes('Delete')), 'the menu');
  del.click();
  const dialog = await until(() => document.querySelector('.dialog'), 'the confirmation');
  assert(dialog.textContent.includes('This cannot be undone.'), dialog.textContent);
  Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === 'Delete').click();
  await until(() => !state.get().labels.some((l) => l.group_id === group.id), 'its labels gone');
  while (state.undo());
  assert(!state.get().labels.some((l) => l.group_id === group.id), 'no undo step brings one back');
  while (state.redo());
  assert(!state.get().labels.some((l) => l.group_id === group.id), 'nor a redo');
  assert(state.dirty(), 'the file still holds them: the document is unsaved');
});

test('the state forgets a group in every step, the saved one included', () => {
  const content = copy(sample);
  const state = stateWith([label(content, B1, 'export revenue', 'gone', 'a'), label(content, B2, 'Led a team', 'kept', 'b')], content);
  state.markSaved();
  state.apply({ type: 'addLabel', path: B1, start: 0, end: 4, groupId: 'gone' });
  assert(state.forgetLabelGroup('gone'));
  assertEqual(state.get().labels.map((l) => l.id), ['b']);
  assert(state.dirty(), 'unsaved: the file still has them');
  state.undo();
  assertEqual(state.get().labels.map((l) => l.id), ['b']);
  state.discardChanges();
  assertEqual(state.get().labels.map((l) => l.id), ['b'], 'discard goes back to the saved document, without them');
  assertEqual(state.forgetLabelGroup('none'), false);
});

test('the save guard: a label cutting a character is adjusted as an undoable step, with a notice; the file agrees', async () => {
  await openEditor();
  const state = resumeEditorSession().state;
  const value = `${rules.valueAt(state.get(), B2)} Team spirit 😀 yes`;
  assert(state.apply({ type: 'setText', path: B2, value }).ok);
  const e = value.indexOf('😀');
  // a label ending between the two halves of 😀 (as the old rules left it)
  const broken = { id: 'brk', group_id: state.get().labels[0].group_id, path: B2, start: e - 7, end: e + 1, text: value.slice(e - 7, e + 1) };
  assert(state.apply({ type: 'setLabels', labels: state.get().labels.concat(broken) }).ok);
  view.querySelector('.ed-actions .btn:nth-of-type(2)').click(); // Save
  await until(() => !state.dirty(), 'saved');
  const fixed = state.get().labels.find((l) => l.id === 'brk');
  assertEqual(fixed.text, 'spirit 😀');
  assert(view.querySelector('.ed-notices').textContent.includes('removed or adjusted before saving'), view.querySelector('.ed-notices').textContent);
  const saved = await call('document_get', (await call('documents_list', 'resume'))[0].id);
  assertEqual(saved.content.labels, state.get().labels, 'the editor and the file agree');
  state.undo();
  assertEqual(state.get().labels.find((l) => l.id === 'brk').end, e + 1, 'Undo brings back what was there');
});

test('an AI answer still open when the editor closes is decided (never pending for ever)', async () => {
  await openEditor();
  await call('ai_set_mode', 'copy_paste');
  view.querySelector('.lbl-actions .btn:nth-child(2)').click(); // Suggest labels
  const proceed = await until(() => Array.from(document.querySelectorAll('.dialog .btn-primary')).find((b) => b.textContent === 'Continue') || document.querySelector('#ai-paste-box'), 'the AI panel');
  if (proceed.click && proceed.tagName === 'BUTTON') proceed.click();
  const box = await until(() => document.querySelector('#ai-paste-box'), 'the paste box');
  box.value = window.tailoredMockLabelAnswer();
  box.dispatchEvent(new Event('input', { bubbles: true }));
  Array.from(document.querySelectorAll('.dialog button')).find((b) => b.textContent === 'Check answer').click();
  await until(() => view.querySelector('.lbl-pending'), 'the pending list', 8000);
  assertEqual(window.tailoredMockLabelProposal(), 'pending');
  leaveResumeEditor();
  await until(() => window.tailoredMockLabelProposal() === 'rejected', 'decided when the editor closed');
});

await run();
leaveResumeEditor();
