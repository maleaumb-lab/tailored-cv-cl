// Logic tests for the Your Data review list and the note text view, run by tests/test_js_logic.py
// with Node (no browser): a tiny DOM stand-in below covers what the two modules use.
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';

// ---------- a minimal DOM ----------

class FakeNode {
  constructor() {
    this.childNodes = [];
    this.parentNode = null;
  }
  append(...nodes) {
    for (const node of nodes) {
      const child = typeof node === 'string' ? new FakeText(node) : node;
      child.remove();
      child.parentNode = this;
      this.childNodes.push(child);
    }
  }
  appendChild(node) {
    this.append(node);
    return node;
  }
  replaceChildren(...nodes) {
    for (const child of this.childNodes) child.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    const parent = this.parentNode;
    parent.childNodes = parent.childNodes.filter((c) => c !== this);
    this.parentNode = null;
  }
  get isConnected() {
    let node = this;
    while (node.parentNode) node = node.parentNode;
    return node === globalThis.document.body;
  }
  get textContent() {
    return this.childNodes.map((c) => c.textContent).join('');
  }
  set textContent(value) {
    this.replaceChildren(new FakeText(String(value)));
  }
}

class FakeText extends FakeNode {
  constructor(text) {
    super();
    this.data = text;
  }
  get textContent() {
    return this.data;
  }
}

class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase();
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this.hidden = false;
    this.disabled = false;
    this.value = '';
  }
  get className() {
    return this.attributes.class || '';
  }
  set className(value) {
    this.attributes.class = String(value);
  }
  setAttribute(key, value) {
    this.attributes[key] = String(value);
  }
  getAttribute(key) {
    return key in this.attributes ? this.attributes[key] : null;
  }
  removeAttribute(key) {
    delete this.attributes[key];
  }
  addEventListener(type, fn) {
    (this.listeners[type] = this.listeners[type] || []).push(fn);
  }
  fire(type) {
    for (const fn of this.listeners[type] || []) fn({ type, target: this, preventDefault() {} });
  }
  click() {
    if (!this.disabled) this.fire('click');
  }
  focus() {
    globalThis.document.activeElement = this;
  }
  scrollIntoView() {}
  matches(selector) {
    const [tag, cls] = selector.startsWith('.') ? ['', selector.slice(1)] : selector.split('.');
    if (tag && this.tagName !== tag.toUpperCase()) return false;
    return !cls || this.className.split(/\s+/).includes(cls);
  }
  querySelectorAll(selector) {
    const out = [];
    const walk = (node) => {
      for (const child of node.childNodes) {
        if (child instanceof FakeElement) {
          if (child.matches(selector)) out.push(child);
          walk(child);
        }
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

globalThis.document = {
  body: new FakeElement('body'),
  activeElement: null,
  createElement: (tag) => new FakeElement(tag),
  createElementNS: (ns, tag) => new FakeElement(tag),
  createTextNode: (text) => new FakeText(text),
};
globalThis.Node = FakeNode;

const { createReviewModel, renderReview, PAGE_SIZE, MAX_PIECE, MAX_PIECES } = await import('../../src/tailored/ui/js/data/notes_review.js');
const { paragraphs, renderNoteText } = await import('../../src/tailored/ui/js/data/md_view.js');

const results = [];
async function test(name, fn) {
  try {
    await fn();
    results.push(`ok - ${name}`);
  } catch (exc) {
    results.push(`not ok - ${name}\n${exc.stack}`);
    process.exitCode = 1;
  }
}

const pieces = (n) => Array.from({ length: n }, (_, i) => ({ text: `Piece number ${i + 1}.`, topic: 'skills' }));

// ---------- the model ----------

await test('model: unknown topics fall back to other, left_out is kept', () => {
  const model = createReviewModel([{ text: 'a', topic: '../evil' }, { text: 'b', topic: 'skills', left_out: true }]);
  assert.equal(model.get(0).topic, 'other');
  assert.equal(model.get(1).leftOut, true);
});

await test('model: edit, retopic, remove and the confirm payload', () => {
  const model = createReviewModel([
    { text: ' One. ', topic: 'skills' },
    { text: 'Two.', topic: 'projects' },
    { text: 'Three.', topic: 'other' },
  ]);
  model.setText(1, '  Two, edited.\n');
  model.setTopic(1, 'achievements');
  model.setTopic(1, 'not-a-topic'); // ignored
  model.remove(2);
  assert.deepEqual(model.payload(), [
    { text: 'One.', topic: 'skills' },
    { text: 'Two, edited.', topic: 'achievements' },
  ]);
  model.setText(0, '   ');
  assert.deepEqual(model.payload(), [{ text: 'Two, edited.', topic: 'achievements' }]);
  assert.equal(model.count(), 2);
});

await test('model: origins stay with their piece through edit, retopic and removal', () => {
  const model = createReviewModel([
    { text: 'From note A.', topic: 'other', origins: ['aaaaaaaa'] },
    { text: 'From A and B.', topic: 'other', origins: ['aaaaaaaa', 'bbbbbbbb'] },
    { text: 'From C.', topic: 'other', origins: ['cccccccc'] },
    { text: 'Typed in Add info.', topic: 'other' },
  ]);
  model.setText(1, 'From A and B, edited.');
  model.setTopic(1, 'stories');
  model.remove(0);
  model.setText(2, '   '); // emptied: not sent, so note C stays in the inbox
  assert.deepEqual(model.payload(), [
    { text: 'From A and B, edited.', topic: 'stories', origins: ['aaaaaaaa', 'bbbbbbbb'] },
    { text: 'Typed in Add info.', topic: 'other' },
  ]);
});

await test('render: origins go back with Confirm all after edits in the DOM', async () => {
  let sent = null;
  const view = renderReview({
    pieces: [{ text: 'Remote work only.', topic: 'other', origins: ['0000000a'] }],
    onConfirm: async (payload) => { sent = payload; },
    onCancel: () => {},
  });
  const box = view.element.querySelector('textarea');
  box.value = 'Remote work only, or hybrid.';
  box.fire('input');
  view.element.querySelector('.btn-primary').click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(sent, [{ text: 'Remote work only, or hybrid.', topic: 'other', origins: ['0000000a'] }]);
});

await test('model: a piece over the limit is a problem', () => {
  const model = createReviewModel([{ text: 'x'.repeat(MAX_PIECE + 1), topic: 'other' }, { text: 'ok', topic: 'other' }]);
  assert.deepEqual(model.problems(), [0]);
});

await test('model: 400 pieces make 8 pages of 50', () => {
  const model = createReviewModel(pieces(400));
  assert.equal(PAGE_SIZE, 50);
  assert.equal(model.pages(), 8);
  assert.equal(model.page(7).length, 50);
  assert.equal(model.page(7)[49].text, 'Piece number 400.');
});

// ---------- the rendered list ----------

await test('render: 400 pieces in under a second, one page of rows in the DOM', () => {
  const start = performance.now();
  const view = renderReview({ pieces: pieces(400), onConfirm: async () => {}, onCancel: () => {} });
  const elapsed = performance.now() - start;
  assert.ok(elapsed < 1000, `took ${elapsed} ms`);
  const rows = view.element.querySelectorAll('.review-item');
  assert.equal(rows.length, 50);
  assert.equal(view.element.querySelector('.pager').hidden, false);
  const next = view.element.querySelector('.pager').querySelectorAll('button')[1];
  next.click();
  assert.equal(view.element.querySelector('textarea').value, 'Piece number 51.');
  assert.equal(view.element.querySelectorAll('.review-item').length, 50);
});

await test('render: change the topic, edit the text, remove, then confirm sends the payload', async () => {
  let sent = null;
  const view = renderReview({
    pieces: [
      { text: 'Python every day.', topic: 'skills' },
      { text: 'I ran the chess club.', topic: 'other' },
      { text: 'Drop me.', topic: 'other' },
    ],
    onConfirm: async (payload) => {
      sent = payload;
    },
    onCancel: () => {},
  });
  const selects = view.element.querySelectorAll('select');
  selects[1].value = 'interests';
  selects[1].fire('change');
  const boxes = view.element.querySelectorAll('textarea');
  boxes[0].value = 'Python and SQL every day.';
  boxes[0].fire('input');
  view.element.querySelectorAll('.review-remove')[2].click();
  assert.equal(view.element.querySelectorAll('.review-item').length, 2);
  assert.equal(view.element.querySelector('.pager').hidden, true);
  const confirm = view.element.querySelector('.btn-primary');
  assert.equal(confirm.disabled, false);
  confirm.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(sent, [
    { text: 'Python and SQL every day.', topic: 'skills' },
    { text: 'I ran the chess club.', topic: 'interests' },
  ]);
});

await test('render: confirm is disabled when nothing is left or a piece is too long', () => {
  const view = renderReview({ pieces: [{ text: 'Only one.', topic: 'other' }], onConfirm: async () => {}, onCancel: () => {} });
  const confirm = view.element.querySelector('.btn-primary');
  const box = view.element.querySelector('textarea');
  box.value = 'y'.repeat(MAX_PIECE + 1);
  box.fire('input');
  assert.equal(confirm.disabled, true);
  assert.equal(box.getAttribute('aria-invalid'), 'true');
  box.value = 'fine';
  box.fire('input');
  assert.equal(confirm.disabled, false);
  view.element.querySelector('.review-remove').click();
  assert.equal(confirm.disabled, true);
});

await test('render: Back calls onCancel', () => {
  let cancelled = false;
  const view = renderReview({ pieces: pieces(2), onConfirm: async () => {}, onCancel: () => { cancelled = true; } });
  view.element.querySelector('.btn-quiet').click();
  assert.equal(cancelled, false); // the first quiet button is the pager's Previous
  const footer = view.element.querySelectorAll('footer')[0];
  footer.querySelectorAll('button')[0].click();
  assert.equal(cancelled, true);
});

await test('render: above the 400-piece limit Confirm all is disabled and says why', () => {
  const view = renderReview({ pieces: pieces(MAX_PIECES + 2), onConfirm: async () => {}, onCancel: () => {} });
  const confirm = view.element.querySelector('.btn-primary');
  const limit = view.element.querySelector('.review-limit');
  assert.equal(confirm.disabled, true);
  assert.equal(limit.hidden, false);
  assert.ok(limit.textContent.includes('data.review.too_many'));
  view.element.querySelectorAll('.review-remove')[0].click();
  assert.equal(confirm.disabled, true);
  view.element.querySelectorAll('.review-remove')[0].click();
  assert.equal(confirm.disabled, false);
  assert.equal(limit.hidden, true);
});

await test('render: the lead says what happens to removed pieces', () => {
  const view = renderReview({ pieces: pieces(2), removedHint: 'Removed pieces stay in the inbox.', onConfirm: async () => {}, onCancel: () => {} });
  assert.ok(view.element.querySelector('.review-lead').textContent.endsWith('Removed pieces stay in the inbox.'));
});

// ---------- note text ----------

await test('md_view: paragraphs and line breaks only, nothing interpreted', () => {
  const text = 'First line\nsecond line\r\n\r\n## Not a heading\n<script>alert(1)</script>\n\n\n**not bold**';
  assert.deepEqual(paragraphs(text), ['First line\nsecond line', '## Not a heading\n<script>alert(1)</script>', '**not bold**']);
  const view = renderNoteText(text);
  const paras = view.querySelectorAll('p');
  assert.equal(paras.length, 3);
  assert.equal(paras[1].textContent, '## Not a heading\n<script>alert(1)</script>');
  assert.equal(view.querySelectorAll('script').length, 0);
  assert.equal(paras[1].childNodes.length, 1);
  assert.ok(paras[1].childNodes[0] instanceof FakeText);
});

console.log(results.join('\n'));
