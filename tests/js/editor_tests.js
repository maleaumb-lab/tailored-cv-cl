// Tests for the Résumé Editor: the state and its operations, the page edited in place, the
// block updates of the renderer, the router's parameters.
import { test, assert, assertEqual, run } from './harness.js';
import { createEditorState, LIMITS } from '/js/editor/state.js';
import { createPage } from '/js/editor/page.js';
import { browserSpaces, pastedText } from '/js/editor/page_edit.js';
import * as render from '/js/doc/render.js';
import * as templates from '/js/doc/templates.js';
import { createRouter } from '/js/router.js';
import * as i18n from '/js/i18n.js';

await i18n.load('en');
const sample = await (await fetch('/fixtures/sample_resume.json')).json();
const copy = (value) => JSON.parse(JSON.stringify(value));
const json = (value) => JSON.stringify(value);

function fresh(options) {
  return createEditorState(copy(sample), 'classic', options);
}

const section = (content, id) => content.sections.find((s) => s.id === id);
const entry = (content, sid, eid) => section(content, sid).entries.find((e) => e.id === eid);

function allIds(content) {
  const ids = content.header.contacts.map((c) => c.id);
  for (const s of content.sections) {
    ids.push(s.id);
    for (const e of s.entries) {
      ids.push(e.id);
      for (const b of e.bullets) ids.push(b.id);
    }
  }
  return ids;
}

// Applies op, checks `expect(after, before)`, then undo gives the original exactly and redo the
// changed document exactly.
function roundTrip(op, expect, template = 'classic') {
  const state = createEditorState(copy(sample), template);
  const before = json(state.get());
  const result = state.apply(op);
  assert(result.ok, `${op.type} refused: ${json(result)}`);
  const after = json(state.get());
  assert(after !== before || op.type === 'setTemplate', `${op.type} changed nothing`);
  expect(state.get(), JSON.parse(before), result, state);
  assert(state.undo(), 'undo');
  assertEqual(json(state.get()), before, `${op.type} undone`);
  assertEqual(state.template(), template, `${op.type} undone template`);
  assert(state.redo(), 'redo');
  assertEqual(json(state.get()), after, `${op.type} redone`);
  return result;
}

// ---------------------------------------------------------------------------
// State: text

test('state: setText on every kind of field, undone exactly', () => {
  const cases = [
    ['header.name', 'Camille Rey', (c) => c.header.name],
    ['header.title', 'Head of Sales', (c) => c.header.title],
    ['header.contacts.c2.label', '+33 6 11 11 11 11', (c) => c.header.contacts[1].label],
    ['header.contacts.c2.url', 'https://example.com/call', (c) => c.header.contacts[1].url],
    ['header.contacts.c3.type', 'other', (c) => c.header.contacts[2].type],
    ['sections.s2.title', 'Work', (c) => section(c, 's2').title],
    ['sections.s2.entries.e2.organisation', 'Northwind', (c) => entry(c, 's2', 'e2').organisation],
    ['sections.s2.entries.e2.start', '2020', (c) => entry(c, 's2', 'e2').start],
    ['sections.s1.entries.e1.text', 'Line one\nLine **two**', (c) => entry(c, 's1', 'e1').text],
    ['sections.s2.entries.e2.bullets.b2.text', 'Grew *exports* 🚀 de 30 %', (c) => entry(c, 's2', 'e2').bullets[1].text],
    ['sections.s4.entries.e7.tags.1', 'Distribution', (c) => entry(c, 's4', 'e7').tags[1]],
  ];
  for (const [path, value, read] of cases) {
    roundTrip({ type: 'setText', path, value }, (after, before) => {
      assertEqual(read(after), value, path);
      assert(read(before) !== value, `${path} was already the value`);
    });
  }
});

test('state: an edit shares every untouched part (structural sharing)', () => {
  const state = fresh();
  const before = state.get();
  state.apply({ type: 'setText', path: 'sections.s2.entries.e3.title', value: 'Lead' });
  const after = state.get();
  assert(after !== before && after.sections !== before.sections, 'new top and list');
  assert(after.header === before.header, 'header shared');
  assert(after.sections[0] === before.sections[0] && after.sections[2] === before.sections[2], 'other sections shared');
  const s2a = section(after, 's2');
  const s2b = section(before, 's2');
  assert(s2a.entries[0] === s2b.entries[0] && s2a.entries[2] === s2b.entries[2], 'other entries shared');
  assert(s2b.entries[1].title === 'Key Account Manager', 'the old state is never changed');
});

test('state: text over the limits and unknown paths are refused with a reason', () => {
  const state = fresh();
  const before = json(state.get());
  const long = state.apply({ type: 'setText', path: 'sections.s2.entries.e2.title', value: 'x'.repeat(201) });
  assertEqual([long.ok, long.reason, long.vars.max], [false, 'editor.limit.title', 200]);
  const longText = state.apply({ type: 'setText', path: 'sections.s2.entries.e2.bullets.b1.text', value: 'x'.repeat(2001) });
  assertEqual([longText.ok, longText.reason, longText.vars.max], [false, 'editor.limit.text', 2000]);
  assert(state.apply({ type: 'setText', path: 'sections.s2.entries.e2.bullets.b1.text', value: 'x'.repeat(2000) }).ok, '2000 is allowed');
  state.undo();
  for (const path of ['header.photo', 'sections.s9.title', 'sections.s2.entries.e2.visible', 'sections.s2.entries.e2.bullets.b99.text',
    'sections.s4.entries.e7.tags.9', '__proto__.x', 'header.contacts.c1.id']) {
    const r = state.apply({ type: 'setText', path, value: 'x' });
    assertEqual([r.ok, r.reason], [false, 'editor.not_found'], path);
  }
  assertEqual(state.apply({ type: 'setText', path: 'header.contacts.c1.type', value: 'fax' }).ok, false);
  assertEqual(state.apply({ type: 'setText', path: 'header.name', value: 42 }).ok, false);
  assertEqual(json(state.get()), before);
  assertEqual(state.canUndo(), false, 'a refused op leaves no undo step');
});

// ---------------------------------------------------------------------------
// State: structure

test('state: sections: add after, remove, move, rename, hide, undone exactly', () => {
  const added = roundTrip({ type: 'addSection', sectionType: 'projects', afterId: 's2' }, (after) => {
    const ids = after.sections.map((s) => s.id);
    assertEqual(ids.length, 7);
    assertEqual(ids.indexOf('s2') + 1, ids.indexOf(after.sections[2].id));
    const s = after.sections[2];
    assertEqual([s.type, s.title, s.visible, s.entries.length], ['projects', 'Projects', true, 1]);
    assertEqual(s.entries[0].bullets.length, 1, 'a new entry of a type with bullets starts with one empty bullet');
  });
  assert(added.id && added.entryId, 'the new ids are returned');
  roundTrip({ type: 'addSection', sectionType: 'custom' }, (after) => {
    const s = after.sections[after.sections.length - 1];
    assertEqual([s.type, s.title], ['custom', ''], 'no afterId: at the end');
  });
  roundTrip({ type: 'removeSection', id: 's3' }, (after) => assertEqual(after.sections.map((s) => s.id), ['s1', 's2', 's4', 's5', 's6']));
  roundTrip({ type: 'moveSection', id: 's5', toIndex: 0 }, (after) => assertEqual(after.sections.map((s) => s.id), ['s5', 's1', 's2', 's3', 's4', 's6']));
  roundTrip({ type: 'moveSection', id: 's1', toIndex: 99 }, (after) => assertEqual(after.sections.map((s) => s.id), ['s2', 's3', 's4', 's5', 's6', 's1']));
  roundTrip({ type: 'renameSection', id: 's4', title: 'Compétences clés' }, (after) => assertEqual(section(after, 's4').title, 'Compétences clés'));
  roundTrip({ type: 'toggleSection', id: 's6' }, (after) => assertEqual(section(after, 's6').visible, false));
});

test('state: a French document gets French default titles', () => {
  const content = copy(sample);
  content.language = 'fr';
  const state = createEditorState(content, 'classic');
  const r = state.apply({ type: 'addSection', sectionType: 'interests', afterId: 's1' });
  assertEqual(section(state.get(), r.id).title, "Centres d'intérêt");
});

test('state: entries: add, remove, move, hide, undone exactly', () => {
  const r = roundTrip({ type: 'addEntry', sectionId: 's2', afterId: 'e2' }, (after) => {
    const list = section(after, 's2').entries;
    assertEqual(list.length, 4);
    assertEqual(list[0].id, 'e2');
    const e = list[1];
    assertEqual([e.title, e.organisation, e.visible, e.tags, e.bullets.length], ['', '', true, [], 1]);
  });
  assert(r.id, 'new entry id returned');
  roundTrip({ type: 'addEntry', sectionId: 's4' }, (after) => {
    const e = section(after, 's4').entries[2];
    assertEqual([e.bullets.length, e.tags.length], [0, 0], 'skills entries start without bullets');
  });
  roundTrip({ type: 'removeEntry', sectionId: 's2', id: 'e3' }, (after) => assertEqual(section(after, 's2').entries.map((e) => e.id), ['e2', 'e4']));
  roundTrip({ type: 'moveEntry', sectionId: 's2', id: 'e4', toIndex: 0 }, (after) => assertEqual(section(after, 's2').entries.map((e) => e.id), ['e4', 'e2', 'e3']));
  roundTrip({ type: 'toggleEntry', sectionId: 's3', id: 'e6' }, (after) => assertEqual(entry(after, 's3', 'e6').visible, false));
});

test('state: bullets: add, split, remove, move, undone exactly', () => {
  const r = roundTrip({ type: 'addBullet', sectionId: 's3', entryId: 'e5', afterId: 'b13' }, (after) => {
    const list = entry(after, 's3', 'e5').bullets;
    assertEqual(list.map((b) => b.text === '' ? '' : b.id), ['b13', '', 'b14']);
  });
  assert(r.id, 'new bullet id returned');
  roundTrip({ type: 'addBullet', sectionId: 's3', entryId: 'e5', afterId: null, text: 'First' }, (after) => {
    assertEqual(entry(after, 's3', 'e5').bullets[0].text, 'First', 'afterId null: at the start');
  });
  roundTrip({ type: 'splitBullet', sectionId: 's3', entryId: 'e5', id: 'b13', before: 'Thesis on', after: 'distributor contracts' }, (after) => {
    const list = entry(after, 's3', 'e5').bullets;
    assertEqual(list.length, 3);
    assertEqual([list[0].id, list[0].text, list[1].text], ['b13', 'Thesis on', 'distributor contracts']);
  });
  roundTrip({ type: 'removeBullet', sectionId: 's2', entryId: 'e2', id: 'b3' }, (after) => assertEqual(entry(after, 's2', 'e2').bullets.map((b) => b.id), ['b1', 'b2', 'b4', 'b5', 'b101']));
  roundTrip({ type: 'moveBullet', sectionId: 's2', entryId: 'e2', id: 'b101', toIndex: 0 }, (after) => assertEqual(entry(after, 's2', 'e2').bullets[0].id, 'b101'));
});

test('state: contacts, tags and photo: add, remove, move, undone exactly', () => {
  const r = roundTrip({ type: 'addContact', afterId: 'c1', contactType: 'github' }, (after) => {
    const c = after.header.contacts[1];
    assertEqual([after.header.contacts.length, c.type, c.label, c.url], [6, 'github', '', '']);
  });
  assert(r.id, 'new contact id');
  roundTrip({ type: 'removeContact', id: 'c4' }, (after) => assertEqual(after.header.contacts.map((c) => c.id), ['c1', 'c2', 'c3', 'c5']));
  roundTrip({ type: 'moveContact', id: 'c5', toIndex: 0 }, (after) => assertEqual(after.header.contacts[0].id, 'c5'));
  const tools = entry(sample, 's4', 'e8').tags;
  const tag = roundTrip({ type: 'addTag', sectionId: 's4', entryId: 'e8', index: 1, text: 'Notion' }, (after) => assertEqual(entry(after, 's4', 'e8').tags, [tools[0], 'Notion', ...tools.slice(1)]));
  assertEqual(tag.index, 1);
  roundTrip({ type: 'addTag', sectionId: 's6', entryId: 'e12' }, (after) => assertEqual(entry(after, 's6', 'e12').tags, [...entry(sample, 's6', 'e12').tags, '']));
  roundTrip({ type: 'removeTag', sectionId: 's4', entryId: 'e7', index: 0 }, (after) => assertEqual(entry(after, 's4', 'e7').tags, entry(sample, 's4', 'e7').tags.slice(1)));
  const withPhoto = copy(sample);
  withPhoto.header.photo = 'photo-1.png';
  const state = createEditorState(withPhoto, 'modern');
  assert(state.apply({ type: 'removePhoto' }).ok);
  assertEqual(state.get().header.photo, null);
  state.undo();
  assertEqual(state.get().header.photo, 'photo-1.png');
});

test('state: setPhoto: one undo step, unsaved, undone and redone exactly', () => {
  const state = fresh();
  assertEqual(state.get().header.photo, null);
  const before = json(state.get());
  const result = state.apply({ type: 'setPhoto', name: 'photo-1a2b3c4d.jpg' });
  assert(result.ok, 'setPhoto applied');
  assertEqual(state.get().header.photo, 'photo-1a2b3c4d.jpg');
  assert(state.dirty(), 'unsaved after setPhoto');
  const after = json(state.get());
  // A second photo replaces the first: its own step.
  assert(state.apply({ type: 'setPhoto', name: 'photo-99887766.png' }).ok);
  assert(state.undo());
  assertEqual(json(state.get()), after, 'back to the first photo');
  assert(state.undo());
  assertEqual(json(state.get()), before, 'one undo step back to no photo');
  assert(!state.dirty(), 'saved again once undone');
  assertEqual(state.canUndo(), false);
  assert(state.redo());
  assertEqual(json(state.get()), after, 'redo puts the photo back');
  // Not a name the app makes: refused, nothing changes.
  for (const bad of ['../x.png', 'photo.gif', '', null, '.hidden.png', 'a/b.jpg']) {
    assertEqual(state.apply({ type: 'setPhoto', name: bad }).ok, false, String(bad));
  }
  assertEqual(json(state.get()), after);
  // The same photo again makes no step.
  const steps = state.canUndo();
  state.apply({ type: 'setPhoto', name: 'photo-1a2b3c4d.jpg' });
  assert(state.undo() && state.get().header.photo === null && steps, 'still one step');
});

test('state: setPhotoVisible keeps the photo, one undo step; setPhoto and removePhoto show again', () => {
  const withPhoto = copy(sample);
  withPhoto.header.photo = 'photo-1.png';
  const state = createEditorState(withPhoto, 'classic');
  const before = json(state.get());
  assert(!('photo_visible' in state.get().header), 'an older document has no field: shown');
  assert(state.apply({ type: 'setPhotoVisible', visible: false }).ok);
  assertEqual([state.get().header.photo, state.get().header.photo_visible], ['photo-1.png', false]);
  assert(state.dirty());
  assert(state.apply({ type: 'setPhotoVisible', visible: false }).ok, 'the same again: no step');
  assert(state.undo());
  assertEqual(json(state.get()), before, 'one step');
  assert(!state.dirty());
  state.redo();
  assert(state.apply({ type: 'setPhotoVisible', visible: true }).ok);
  assertEqual(json(state.get()), before, 'shown again: the field is taken away');
  state.apply({ type: 'setPhotoVisible', visible: false });
  state.apply({ type: 'setPhoto', name: 'photo-2.png' });
  assert(state.get().header.photo_visible !== false, 'a new photo is shown');
  state.apply({ type: 'setPhotoVisible', visible: false });
  state.apply({ type: 'removePhoto' });
  assert(!('photo_visible' in state.get().header), 'removed: the next photo and the slot show');
  assertEqual(state.apply({ type: 'setPhotoVisible', visible: false }).ok, false, 'no photo: nothing to hide');
  assertEqual(state.apply({ type: 'setPhotoVisible', visible: 'no' }).ok, false);
});

test('page: the empty photo slot, Add photo, and a hidden photo', () => {
  const box = document.createElement('div');
  box.style.cssText = 'width: 900px; height: 600px; overflow: auto';
  document.body.appendChild(box);
  const state = fresh();
  let asked = 0;
  const page = createPage({ state, scroller: box, onAddPhoto: () => { asked += 1; } });
  box.appendChild(page.element);
  page.render();
  const slot = () => page.sheet().querySelector('[data-photo-slot]');
  assert(slot(), 'a résumé without a photo shows the slot');
  slot().click();
  assertEqual(asked, 1, 'the slot asks for a photo');
  slot().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  assertEqual(asked, 2, 'Enter on the slot too');
  state.apply({ type: 'setPhoto', name: 'photo-1.png' });
  page.setPhoto('data:image/png;base64,iVBORw0KGgo=');
  assertEqual(slot(), null, 'no slot once there is a photo');
  assert(page.sheet().querySelector('img.doc-photo'), 'the photo is drawn at once');
  state.apply({ type: 'setPhotoVisible', visible: false });
  assertEqual(page.sheet().querySelectorAll('img.doc-photo, [data-photo-slot]').length, 0, 'hidden: no photo, no slot');
  state.undo();
  assert(page.sheet().querySelector('img.doc-photo'), 'undo shows it again');
  page.destroy();
  box.remove();
  // Without onAddPhoto (no way to add one), no slot.
  const other = createPage({ state: fresh(), scroller: document.createElement('div') });
  other.render();
  assertEqual(other.sheet().querySelector('[data-photo-slot]'), null);
  other.destroy();
});

test('state: template and a whole version: replaced, undone exactly', () => {
  roundTrip({ type: 'setTemplate', key: 'modern' }, (after, before, result, state) => assertEqual(state.template(), 'modern'));
  const other = copy(sample);
  other.header.name = 'Version 3';
  other.sections.pop();
  roundTrip({ type: 'replaceAll', content: other, template: 'modern' }, (after, before, result, state) => {
    assertEqual(after.header.name, 'Version 3');
    assertEqual(state.template(), 'modern');
  });
  const state = fresh();
  assertEqual(state.apply({ type: 'setTemplate', key: 'fancy' }).ok, false, 'unknown template');
  assertEqual(state.apply({ type: 'frobnicate' }).ok, false, 'unknown op');
});

test('state: text edit, section move, entry hide, undone three times, is the original (Review Focus 4)', () => {
  const state = fresh();
  const original = json(state.get());
  assert(state.apply({ type: 'setText', path: 'sections.s2.entries.e2.bullets.b1.text', value: 'Changed' }).ok);
  assert(state.apply({ type: 'moveSection', id: 's3', toIndex: 0 }).ok);
  assert(state.apply({ type: 'toggleEntry', sectionId: 's2', id: 'e4' }).ok);
  assert(state.undo() && state.undo() && state.undo(), 'three undos');
  assertEqual(json(state.get()), original);
  assertEqual(state.canUndo(), false);
  assertEqual(state.dirty(), false);
});

test('state: consecutive setText on one path within 1 s is one undo step', () => {
  let clock = 1000;
  const state = fresh({ now: () => clock });
  const path = 'sections.s2.entries.e2.title';
  const original = entry(state.get(), 's2', 'e2').title;
  state.apply({ type: 'setText', path, value: 'I' });
  clock += 500;
  state.apply({ type: 'setText', path, value: 'In' });
  clock += 900;
  state.apply({ type: 'setText', path, value: 'Int' });
  state.undo();
  assertEqual(entry(state.get(), 's2', 'e2').title, original, 'merged: one undo');
  assertEqual(state.canUndo(), false);

  state.apply({ type: 'setText', path, value: 'A' });
  clock += 1500;
  state.apply({ type: 'setText', path, value: 'AB' });
  state.undo();
  assertEqual(entry(state.get(), 's2', 'e2').title, 'A', 'more than 1 s apart: two steps');
  state.undo();

  state.apply({ type: 'setText', path, value: 'X' });
  clock += 100;
  state.apply({ type: 'setText', path: 'sections.s2.entries.e2.place', value: 'Y' });
  state.undo();
  assertEqual(entry(state.get(), 's2', 'e2').title, 'X', 'another path: a new step');
  state.undo();

  state.apply({ type: 'setText', path, value: 'S' });
  state.markSaved();
  clock += 100;
  state.apply({ type: 'setText', path, value: 'ST' });
  state.undo();
  assertEqual([entry(state.get(), 's2', 'e2').title, state.dirty()], ['S', false], 'never merged across a save');

  state.apply({ type: 'setText', path, value: 'S1' });
  clock += 100;
  state.apply({ type: 'setText', path, value: 'S1 bold', noMerge: true });
  state.undo();
  assertEqual(entry(state.get(), 's2', 'e2').title, 'S1', 'noMerge: its own step');
});

test('state: dirty after any op, clean after markSaved and after undoing back to it', () => {
  const state = fresh();
  assertEqual(state.dirty(), false);
  state.apply({ type: 'toggleSection', id: 's2' });
  assertEqual(state.dirty(), true);
  state.markSaved();
  assertEqual(state.dirty(), false);
  state.apply({ type: 'renameSection', id: 's2', title: 'Work' });
  assertEqual(state.dirty(), true);
  state.undo();
  assertEqual(state.dirty(), false, 'back to the saved point');
  state.undo();
  assertEqual(state.dirty(), true, 'before the saved point');
  state.redo();
  assertEqual(state.dirty(), false);
  // A save that sent an older snapshot leaves the later edits unsaved.
  const sent = state.snapshot();
  state.apply({ type: 'renameSection', id: 's2', title: 'Typed during the save' });
  state.markSaved(sent);
  assertEqual(state.dirty(), true);
  // Opened with repairs: dirty from the start.
  assertEqual(fresh({ dirty: true }).dirty(), true);
});

test('state: ids made by add ops are unique and never reused', () => {
  const state = fresh();
  const made = [];
  for (let i = 0; i < 10; i += 1) {
    const s = state.apply({ type: 'addSection', sectionType: 'custom', afterId: 's1' });
    made.push(s.id, s.entryId);
    const e = state.apply({ type: 'addEntry', sectionId: s.id, afterId: s.entryId });
    made.push(e.id);
    made.push(state.apply({ type: 'addBullet', sectionId: s.id, entryId: e.id, afterId: null }).id);
    if (i < 5) made.push(state.apply({ type: 'addContact', afterId: null }).id);
  }
  const ids = allIds(state.get());
  assertEqual(new Set(ids).size, ids.length, 'unique in the document');
  assert(made.every((id) => /^[a-f0-9]{8}$/.test(id)), 'ids look like content.new_id()');
  const removed = made[0];
  state.apply({ type: 'removeSection', id: removed });
  const again = state.apply({ type: 'addSection', sectionType: 'custom' });
  assert(!made.includes(again.id), 'a removed id is never given again');
});

test('state: limits refuse the op with a reason (the 31st bullet)', () => {
  const state = fresh();
  for (let i = entry(state.get(), 's2', 'e2').bullets.length; i < LIMITS.bullets; i += 1) {
    assert(state.apply({ type: 'addBullet', sectionId: 's2', entryId: 'e2', afterId: 'b1' }).ok, `bullet ${i + 1}`);
  }
  const before = json(state.get());
  const refused = state.apply({ type: 'addBullet', sectionId: 's2', entryId: 'e2', afterId: 'b1' });
  assertEqual([refused.ok, refused.reason, refused.vars], [false, 'editor.limit.bullets', { max: 30 }]);
  assert(i18n.t(refused.reason, refused.vars).includes('30'), 'the reason reads as a sentence');
  const split = state.apply({ type: 'splitBullet', sectionId: 's2', entryId: 'e2', id: 'b1', before: 'a', after: 'b' });
  assertEqual(split.reason, 'editor.limit.bullets');
  assertEqual(json(state.get()), before, 'nothing changed');

  const tags = fresh();
  for (let i = 3; i < LIMITS.tags; i += 1) tags.apply({ type: 'addTag', sectionId: 's4', entryId: 'e7', text: `t${i}` });
  assertEqual(tags.apply({ type: 'addTag', sectionId: 's4', entryId: 'e7', text: 'one too many' }).reason, 'editor.limit.tags');
  const contacts = fresh();
  for (let i = 5; i < LIMITS.contacts; i += 1) contacts.apply({ type: 'addContact' });
  assertEqual(contacts.apply({ type: 'addContact' }).reason, 'editor.limit.contacts');
  const sections = fresh();
  for (let i = 6; i < LIMITS.sections; i += 1) sections.apply({ type: 'addSection', sectionType: 'custom' });
  assertEqual(sections.apply({ type: 'addSection', sectionType: 'custom' }).reason, 'editor.limit.sections');
  assertEqual(sections.apply({ type: 'addSection', sectionType: 'nonsense' }).ok, false);
});

test('state: the undo stack keeps the last 200 steps', () => {
  const state = fresh();
  for (let i = 0; i < 205; i += 1) state.apply({ type: 'toggleSection', id: 's2' });
  let n = 0;
  while (state.undo()) n += 1;
  assertEqual(n, 200);
});

test('state: subscribers hear each change with the section that changed', () => {
  const state = fresh();
  const heard = [];
  const stop = state.subscribe((event) => heard.push([event.cause, event.op.type, event.changedSectionId]));
  state.apply({ type: 'setText', path: 'sections.s3.entries.e5.title', value: 'MSc' });
  state.apply({ type: 'setText', path: 'header.name', value: 'C D' });
  state.apply({ type: 'addContact' });
  state.apply({ type: 'moveEntry', sectionId: 's2', id: 'e2', toIndex: 2 });
  state.apply({ type: 'setTemplate', key: 'modern' });
  state.undo();
  state.redo();
  state.apply({ type: 'addBullet', sectionId: 's2', entryId: 'e2', afterId: 'b1', text: 'x'.repeat(3000) });
  stop();
  state.apply({ type: 'toggleSection', id: 's1' });
  assertEqual(heard, [
    ['apply', 'setText', 's3'],
    ['apply', 'setText', 'header'],
    ['apply', 'addContact', 'header'],
    ['apply', 'moveEntry', 's2'],
    ['apply', 'setTemplate', null],
    ['undo', 'setTemplate', null],
    ['redo', 'setTemplate', null],
  ]);
});

test('state: a setText that changes nothing makes no undo step and leaves the document clean', () => {
  const state = fresh();
  const title = entry(state.get(), 's2', 'e2').title;
  const before = state.get();
  assert(state.apply({ type: 'setText', path: 'sections.s2.entries.e2.title', value: title }).ok);
  assert(state.get() === before, 'the same content object');
  assertEqual([state.canUndo(), state.dirty()], [false, false]);
  assertEqual(state.apply({ type: 'setText', path: 'sections.s2.entries.e2.title', value: 'x'.repeat(201) }).ok, false, 'still checked');
  state.apply({ type: 'setText', path: 'header.title', value: 'Changed' });
  state.markSaved();
  state.apply({ type: 'setText', path: 'header.title', value: 'Changed', noMerge: true });
  assertEqual([state.canUndo(), state.dirty()], [true, false], 'only the earlier real change can be undone');
});

test('state: discardChanges goes back to the saved document and forgets the steps (edit, Discard, restore, Undo)', () => {
  const state = fresh();
  const saved = json(state.get());
  state.apply({ type: 'setText', path: 'header.title', value: 'Unsaved edit' });
  state.apply({ type: 'toggleSection', id: 's3' });
  state.discardChanges();
  assertEqual(json(state.get()), saved);
  assertEqual([state.dirty(), state.canUndo(), state.canRedo()], [false, false, false]);
  const version = copy(sample);
  version.header.name = 'An older version';
  state.apply({ type: 'replaceAll', content: version, template: 'modern' });
  assertEqual(state.dirty(), true);
  state.undo();
  assertEqual(json(state.get()), saved, 'Undo after the restore: the saved document, not the discarded edits');
  assertEqual([state.template(), state.dirty(), state.canUndo()], ['classic', false, false]);
  // A document opened dirty (repaired) has no saved point: it goes back to how it opened.
  const repaired = fresh({ dirty: true });
  const opened = json(repaired.get());
  repaired.apply({ type: 'setText', path: 'header.name', value: 'X' });
  repaired.discardChanges();
  assertEqual([json(repaired.get()), repaired.dirty()], [opened, true]);
});

// ---------------------------------------------------------------------------
// Templates and the renderer's block updates

test('templates: section types with their default titles in the document language', () => {
  assertEqual(templates.SECTION_TYPES.length, 11);
  assertEqual(templates.defaultTitle('education', 'en'), 'Education');
  assertEqual(templates.defaultTitle('education', 'fr'), 'Formation');
  assertEqual(templates.defaultTitle('custom', 'fr'), '');
  assertEqual(templates.CONTACT_TYPES, ['email', 'phone', 'city', 'linkedin', 'github', 'website', 'other']);
});

const stage = document.getElementById('stage');

function mount(content, templateKey) {
  const sheet = render.renderDocument(content, templateKey, { editable: true, showHidden: true });
  stage.replaceChildren(sheet);
  return sheet;
}

// Order on the page, without assuming how the renderer nests its blocks.
const before = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

test('render.updateBlock: a section is replaced, placed, moved and removed in its own column', () => {
  for (const tpl of ['classic', 'modern']) {
    const state = createEditorState(copy(sample), tpl);
    const sheet = mount(state.get(), tpl);
    const keep = sheet.querySelector('[data-id="s3"]');
    const header = sheet.querySelector('[data-id="header"]');
    const at = (id) => sheet.querySelector(`[data-id="${id}"]`);
    const opts = { editable: true, showHidden: true };
    const r = state.apply({ type: 'addSection', sectionType: 'projects', afterId: 's2' });
    const added = render.updateBlock(sheet, state.get(), tpl, opts, r.id);
    assert(added && added.isConnected, `${tpl}: added`);
    assert(before(at('s2'), added) && before(added, at('s3')), `${tpl}: between s2 and s3`);
    state.apply({ type: 'addSection', sectionType: 'interests', afterId: 's1' });
    const side = state.get().sections[1];
    const sideEl = render.updateBlock(sheet, state.get(), tpl, opts, side.id);
    if (tpl === 'modern') {
      assert(sideEl.closest('.doc-side'), 'interests go to the side column');
      assert(before(sideEl, at('s4')), 'before the other side sections');
    } else {
      assert(before(at('s1'), sideEl) && before(sideEl, at('s2')), 'after s1');
    }
    state.apply({ type: 'moveSection', id: 's2', toIndex: 99 });
    const moved = render.updateBlock(sheet, state.get(), tpl, opts, 's2');
    assert(['s3', r.id].every((id) => before(at(id), moved)), `${tpl}: moved after the other main sections`);
    state.apply({ type: 'removeSection', id: 's5' });
    assertEqual(render.updateBlock(sheet, state.get(), tpl, opts, 's5'), null);
    assertEqual(sheet.querySelector('[data-id="s5"]'), null, `${tpl}: removed`);
    assert(sheet.querySelector('[data-id="s3"]') === keep, `${tpl}: other sections untouched`);
    state.apply({ type: 'setText', path: 'header.name', value: 'Alex Rey' });
    const newHeader = render.updateBlock(sheet, state.get(), tpl, opts, 'header');
    assert(newHeader !== header && newHeader.isConnected && !header.isConnected, `${tpl}: header replaced`);
    assertEqual(newHeader.querySelector('.doc-surname').textContent, 'Rey');
  }
});

// ---------------------------------------------------------------------------
// The page edited in place

function setup(templateKey = 'classic', content = copy(sample)) {
  const state = createEditorState(content, templateKey);
  const notices = [];
  const page = createPage({ state, scroller: stage, onNotice: (key, vars) => notices.push([key, vars]) });
  stage.replaceChildren(page.element);
  page.render();
  const field = (path) => page.element.querySelector(`[data-path="${path}"]`);
  return { state, page, notices, field };
}

function caretAt(el, where) {
  el.focus();
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(where === 'start');
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

// Selects the characters [start, end) of the field's text.
function selectText(el, start, end) {
  el.focus();
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let seen = 0;
  let node;
  let startSet = false;
  while ((node = walker.nextNode())) {
    const len = node.nodeValue.length;
    if (!startSet && start <= seen + len) {
      range.setStart(node, start - seen);
      startSet = true;
    }
    if (end <= seen + len) {
      range.setEnd(node, end - seen);
      break;
    }
    seen += len;
  }
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

const key = (el, k, extra = {}) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const typeInto = (el, text) => {
  el.textContent = text;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
};

test('page: every text field is editable in place; empty optional fields wait until the entry is active', () => {
  const { page, field } = setup();
  const name = field('header.name');
  assertEqual(name.getAttribute('contenteditable'), 'plaintext-only');
  assertEqual(field('sections.s2.entries.e2.bullets.b1.text').getAttribute('contenteditable'), 'true');
  assert(page.element.querySelectorAll('[data-path][contenteditable]').length === page.element.querySelectorAll('[data-path]').length, 'all fields');
  const emptyLink = field('sections.s2.entries.e3.link');
  assert(emptyLink, 'the empty link field is rendered');
  assertEqual(getComputedStyle(emptyLink).display, 'none', 'hidden while the entry is not being edited');
  field('sections.s2.entries.e3.title').focus();
  assert(emptyLink.closest('.doc-entry').classList.contains('is-active'), 'the entry being edited is active');
  assert(getComputedStyle(emptyLink).display !== 'none', 'shown as a placeholder while editing');
  assertEqual(getComputedStyle(emptyLink, '::before').content, '"Link (https://…)"');
  page.destroy();
});

test('page: typing changes the state and re-renders nothing', () => {
  const { state, page, field } = setup();
  const blocks = Array.from(page.element.querySelectorAll('.doc-section, .doc-header'));
  const bullet = field('sections.s2.entries.e2.bullets.b1.text');
  caretAt(bullet, 'end');
  typeInto(bullet, 'Opened 4 markets');
  const org = field('sections.s2.entries.e3.organisation');
  org.focus();
  typeInto(org, 'Brightfield ');
  assertEqual(entry(state.get(), 's2', 'e2').bullets[0].text, 'Opened 4 markets');
  // Changed on purpose in the fix pass (A3): only the browser's no-break space (at an end or
  // next to another space) becomes a plain one; one between two characters stays.
  assertEqual(entry(state.get(), 's2', 'e3').organisation, 'Brightfield ', 'the browser\'s trailing no-break space is a space');
  typeInto(org, 'Brightfield Instruments SA  x');
  assertEqual(entry(state.get(), 's2', 'e3').organisation, 'Brightfield Instruments SA  x', 'between characters: kept');
  assertEqual(browserSpaces(' a b  c '), ' a b  c ');
  const after = Array.from(page.element.querySelectorAll('.doc-section, .doc-header'));
  assert(blocks.length === after.length && blocks.every((el, i) => el === after[i]), 'no block replaced');
  assert(state.dirty(), 'dirty');
  page.destroy();
});

for (const tpl of ['classic', 'modern']) {
  test(`page ${tpl}: an entry's paragraph growing long and short again re-renders its section, so the page breaks match print`, () => {
    const { state, page, field } = setup(tpl);
    // e2 (Experience) has no paragraph: its first bullet travels with the heading in the lead.
    const leadBullets = () => Array.from(page.element.querySelectorAll('[data-id="e2"] .doc-entry-lead .doc-bullet')).map((b) => b.dataset.id);
    const long = 'A long paragraph about invented export work. '.repeat(5);
    assertEqual(entry(state.get(), 's2', 'e2').text, '');
    assertEqual(leadBullets(), ['b1'], 'no paragraph: the first bullet is in the lead');
    const other = page.element.querySelector('[data-id="s3"]');
    // The empty paragraph shows (as a placeholder) once its entry is being edited.
    assert(page.focusPath('sections.s2.entries.e2.text'), 'the empty paragraph can be focused');
    let text = field('sections.s2.entries.e2.text');
    assertEqual(document.activeElement, text, 'the paragraph is focused');
    // A line or two (a subtitle) keeps the first bullet with it: nothing is drawn again.
    const s2 = page.element.querySelector('[data-id="s2"]');
    typeInto(text, 'A');
    assertEqual(entry(state.get(), 's2', 'e2').text, 'A');
    assertEqual(leadBullets(), ['b1'], 'a short paragraph: the first bullet stays in the lead');
    assert(page.element.querySelector('[data-id="s2"]') === s2, 'a short paragraph re-renders nothing');
    typeInto(text, long);
    assertEqual(leadBullets(), [], 'with a long paragraph: no bullet in the lead, as printed');
    assert(page.element.querySelector('[data-id="s3"]') === other, 'other sections untouched');
    text = field('sections.s2.entries.e2.text');
    assertEqual(document.activeElement, text, 'the paragraph keeps the focus after the re-render');
    assertEqual(text.textContent, long);
    // More typing changes nothing in the structure: no further re-render.
    const again = page.element.querySelector('[data-id="s2"]');
    typeInto(text, `${long}More.`);
    assert(page.element.querySelector('[data-id="s2"]') === again, 'typing more re-renders nothing');
    // Emptied again: the first bullet goes back into the lead.
    typeInto(text, '');
    assertEqual(entry(state.get(), 's2', 'e2').text, '');
    assertEqual(leadBullets(), ['b1'], 'empty again: the first bullet is back in the lead');
    assertEqual(document.activeElement && document.activeElement.dataset.path, 'sections.s2.entries.e2.text', 'focus kept');
    page.destroy();
  });
}

test('page: typing that changes a compact entry\'s shape draws its section again, the label keeping the focus', () => {
  const { state, page, field } = setup('classic');
  const shape = () => ['is-untitled', 'is-bare', 'is-long-label', 'is-labelled'].filter((c) => page.element.querySelector('[data-id="e7"]').classList.contains(c));
  assertEqual(shape(), ['is-labelled']);
  assert(page.focusPath('sections.s4.entries.e7.title'), 'the label can be focused');
  let title = field('sections.s4.entries.e7.title');
  typeInto(title, 'Sales and export development across markets');
  assertEqual(shape(), ['is-long-label'], 'a long label goes on its own line');
  title = field('sections.s4.entries.e7.title');
  assertEqual(document.activeElement, title, 'the label keeps the focus');
  const s4 = page.element.querySelector('[data-id="s4"]');
  typeInto(title, 'Sales and export development across all markets');
  assert(page.element.querySelector('[data-id="s4"]') === s4, 'the same shape re-renders nothing');
  typeInto(title, '');
  assertEqual(shape(), ['is-untitled'], 'no label: the values take the line');
  typeInto(field('sections.s4.entries.e7.title'), 'Sales');
  assertEqual(shape(), ['is-labelled']);
  assertEqual(entry(state.get(), 's4', 'e7').title, 'Sales');
  page.destroy();
});

test('page: no section is drawn again during an input-method composition, only once it ends', () => {
  const { state, page, field } = setup('classic');
  const shape = () => ['is-untitled', 'is-bare', 'is-long-label', 'is-labelled'].filter((c) => page.element.querySelector('[data-id="e7"]').classList.contains(c));
  assert(page.focusPath('sections.s4.entries.e7.title'), 'the label can be focused');
  let title = field('sections.s4.entries.e7.title');
  const s4 = page.element.querySelector('[data-id="s4"]');
  const composing = (text) => {
    title.textContent = text;
    title.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertCompositionText', isComposing: true }));
  };
  typeInto(title, '');
  assertEqual(shape(), ['is-untitled']);
  const untitled = page.element.querySelector('[data-id="s4"]');
  assert(untitled !== s4, 'typing outside a composition draws the section again');
  title = field('sections.s4.entries.e7.title');
  assert(document.activeElement === title, 'set-up: the new label has the focus');
  title.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true, data: '' }));
  composing('z');
  composing('zh');
  assert(page.element.querySelector('[data-id="s4"]') === untitled, 'the field being composed is left alone');
  assert(document.activeElement === title, 'the field keeps the focus');
  assertEqual(entry(state.get(), 's4', 'e7').title, 'zh', 'the text is still saved as it goes');
  composing('中文');
  title.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '中文' }));
  assertEqual(shape(), ['is-labelled'], 'drawn again once the composition ends');
  assertEqual(entry(state.get(), 's4', 'e7').title, '中文');
  assertEqual(document.activeElement && document.activeElement.dataset.path, 'sections.s4.entries.e7.title', 'focus kept');
  page.destroy();
});

test('page: a structural change re-renders only its section; undo puts the old text back', () => {
  const { state, page, field } = setup();
  const s3 = page.element.querySelector('[data-id="s3"]');
  const s4 = page.element.querySelector('[data-id="s4"]');
  state.apply({ type: 'toggleEntry', sectionId: 's2', id: 'e3' });
  assert(page.element.querySelector('[data-id="e3"]').classList.contains('is-hidden'), 'hidden entry dimmed');
  assert(page.element.querySelector('[data-id="s3"]') === s3 && page.element.querySelector('[data-id="s4"]') === s4, 'other sections untouched');
  const title = field('sections.s3.entries.e5.title');
  title.focus();
  typeInto(title, 'MSc');
  state.undo();
  assertEqual(field('sections.s3.entries.e5.title').textContent, entry(sample, 's3', 'e5').title, 'the page shows the undone text');
  page.destroy();
});

test('page: Enter at the end of a bullet adds one below and focuses it; in the middle it splits', () => {
  const { state, page, field } = setup();
  const b4 = field('sections.s2.entries.e2.bullets.b4.text');
  caretAt(b4, 'end');
  key(b4, 'Enter');
  const bullets = entry(state.get(), 's2', 'e2').bullets;
  assertEqual(bullets.length, 7);
  assertEqual(bullets[3].id, 'b4');
  assertEqual(bullets[4].text, '');
  const created = document.activeElement;
  assertEqual(created.dataset.path, `sections.s2.entries.e2.bullets.${bullets[4].id}.text`, 'the new bullet has the focus');
  typeInto(created, 'Hired two **account** managers');
  const split = field('sections.s2.entries.e2.bullets.b5.text');
  const text = entry(state.get(), 's2', 'e2').bullets[5].text;
  selectText(split, 5, 5);
  key(split, 'Enter');
  const after = entry(state.get(), 's2', 'e2').bullets;
  assertEqual([after[5].text, after[6].text], [text.slice(0, 5), text.slice(5)]);
  assertEqual(document.activeElement.dataset.path, `sections.s2.entries.e2.bullets.${after[6].id}.text`);
  page.destroy();
});

test('page: Backspace in an empty bullet removes it and goes to the end of the one above', () => {
  const { state, page, field } = setup();
  const r = state.apply({ type: 'addBullet', sectionId: 's3', entryId: 'e5', afterId: 'b13' });
  const empty = field(`sections.s3.entries.e5.bullets.${r.id}.text`);
  caretAt(empty, 'end');
  key(empty, 'Backspace');
  assertEqual(entry(state.get(), 's3', 'e5').bullets.map((b) => b.id), ['b13', 'b14']);
  assertEqual(document.activeElement.dataset.path, 'sections.s3.entries.e5.bullets.b13.text');
  const full = field('sections.s3.entries.e5.bullets.b14.text');
  caretAt(full, 'end');
  assertEqual(key(full, 'Backspace'), true, 'a bullet with text deletes characters as usual');
  page.destroy();
});

test('page: Enter and Escape leave a single-line field; Enter in free text is a new line', () => {
  const { state, page, field } = setup();
  const title = field('header.title');
  caretAt(title, 'end');
  assertEqual(key(title, 'Enter'), false, 'Enter is taken');
  assert(document.activeElement !== title, 'left the field');
  const org = field('sections.s2.entries.e2.organisation');
  caretAt(org, 'end');
  key(org, 'Enter', { shiftKey: true });
  assert(document.activeElement !== org, 'Shift+Enter is no line break in a single-line field');
  const place = field('sections.s2.entries.e2.place');
  caretAt(place, 'end');
  key(place, 'Escape');
  assert(document.activeElement !== place, 'Escape leaves');
  const summary = field('sections.s1.entries.e1.text');
  const before = entry(state.get(), 's1', 'e1').text;
  caretAt(summary, 'end');
  key(summary, 'Enter');
  assertEqual(document.activeElement, summary, 'stays in the free-text field');
  assertEqual(entry(state.get(), 's1', 'e1').text, before + '\n');
  typeInto(summary, 'Line one\nLine two');
  assertEqual(entry(state.get(), 's1', 'e1').text, 'Line one\nLine two');
  page.destroy();
});

function clipboard(data) {
  const dt = new DataTransfer();
  for (const type of Object.keys(data)) dt.setData(type, data[type]);
  return dt;
}

test('page: pasting rich text inserts plain text only (Review Focus 1)', () => {
  const { state, page, field } = setup();
  const bullet = field('sections.s2.entries.e2.bullets.b2.text');
  bullet.textContent = '';
  caretAt(bullet, 'end');
  const event = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: clipboard({ 'text/html': '<b onclick=x>Hi</b><img src=x>', 'text/plain': 'Hi' }) });
  bullet.dispatchEvent(event);
  assert(event.defaultPrevented, 'the browser paste is replaced');
  assertEqual(entry(state.get(), 's2', 'e2').bullets[1].text, 'Hi');
  assertEqual(bullet.querySelectorAll('*').length, 0, 'no element reached the field');

  const htmlOnly = field('sections.s2.entries.e2.bullets.b3.text');
  htmlOnly.textContent = '';
  caretAt(htmlOnly, 'end');
  htmlOnly.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: clipboard({ 'text/html': '<b onclick=x>Hi</b><img src=x><script>window.pwned=1</script>' }) }));
  assertEqual(entry(state.get(), 's2', 'e2').bullets[2].text, 'Hi');
  assertEqual(window.pwned, undefined);
  assertEqual(htmlOnly.querySelectorAll('*').length, 0);

  assertEqual(pastedText(clipboard({ 'text/plain': 'a\r\nb\n\nc\t d' }), false), 'a b c d');
  assertEqual(pastedText(clipboard({ 'text/plain': 'a\r\nb\n\nc' }), true), 'a\nb\n\nc');
  page.destroy();
});

test('page: Bold and Italic toggle markers on the selection; a link must be safe', () => {
  const { state, page, field } = setup();
  const path = 'sections.s2.entries.e3.bullets.b6.text';
  state.apply({ type: 'setText', path, value: 'Signed three new accounts' });
  let bullet = field(path);
  selectText(bullet, 7, 12);
  page.format('bold');
  assertEqual(entry(state.get(), 's2', 'e3').bullets[0].text, 'Signed **three** new accounts');
  bullet = field(path);
  assertEqual(bullet.querySelector('strong').textContent, 'three', 'the page shows it bold');
  selectText(bullet, 7, 12);
  page.format('bold');
  assertEqual(entry(state.get(), 's2', 'e3').bullets[0].text, 'Signed three new accounts', 'toggled off');
  selectText(field(path), 0, 6);
  page.format('italic');
  assertEqual(entry(state.get(), 's2', 'e3').bullets[0].text, '*Signed* three new accounts');
  selectText(field(path), 13, 16);
  assertEqual(page.link('javascript:alert(1)').ok, false, 'unsafe address refused');
  assertEqual(page.link('https://example.com/new').ok, true);
  assertEqual(entry(state.get(), 's2', 'e3').bullets[0].text, '*Signed* three [new](https://example.com/new) accounts');
  assertEqual(field(path).querySelector('a').getAttribute('href'), 'https://example.com/new');
  selectText(field(path), 14, 15);
  assertEqual(page.link('').ok, true, 'an empty address removes the link');
  assertEqual(entry(state.get(), 's2', 'e3').bullets[0].text, '*Signed* three new accounts');
  const plain = field('sections.s2.entries.e3.title');
  selectText(plain, 0, 3);
  assertEqual(page.format('bold'), false, 'no formatting in a plain field');
  key(plain, 'b', { metaKey: true });
  assertEqual(entry(state.get(), 's2', 'e3').title, 'Key Account Manager');
  page.destroy();
});

test('page: Bold on a clean document, then Undo: clean again, nothing more to undo', () => {
  const { state, page, field } = setup();
  const path = 'sections.s2.entries.e3.bullets.b7.text';
  const original = entry(state.get(), 's2', 'e3').bullets[1].text;
  selectText(field(path), 4, 9);
  assert(page.format('bold'), 'bold applied');
  assertEqual(state.dirty(), true);
  state.undo();
  assertEqual(entry(state.get(), 's2', 'e3').bullets[1].text, original);
  assertEqual([state.dirty(), state.canUndo()], [false, false], 'the commit before the format made no step');
  page.destroy();
});

test('page: the Enter that ends an IME composition (keyCode 229) does not split the bullet', () => {
  const { state, page, field } = setup();
  const bullet = field('sections.s2.entries.e2.bullets.b4.text');
  caretAt(bullet, 'end');
  assertEqual(key(bullet, 'Enter', { keyCode: 229 }), true, 'left to the input method');
  assertEqual(entry(state.get(), 's2', 'e2').bullets.length, entry(sample, 's2', 'e2').bullets.length);
  page.destroy();
});

test('page: tags are chips: Enter adds the next, Backspace on an empty one removes it', () => {
  const { state, page, field } = setup();
  const tools = entry(sample, 's4', 'e8').tags;
  const n = tools.length;
  const last = field(`sections.s4.entries.e8.tags.${n - 1}`);
  caretAt(last, 'end');
  key(last, 'Enter');
  assertEqual(entry(state.get(), 's4', 'e8').tags, [...tools, '']);
  assertEqual(document.activeElement.dataset.path, `sections.s4.entries.e8.tags.${n}`);
  typeInto(document.activeElement, 'Trello');
  assertEqual(entry(state.get(), 's4', 'e8').tags[n], 'Trello');
  key(document.activeElement, 'Enter');
  const empty = document.activeElement;
  assertEqual(empty.dataset.path, `sections.s4.entries.e8.tags.${n + 1}`);
  key(empty, 'Backspace');
  assertEqual(entry(state.get(), 's4', 'e8').tags, [...tools, 'Trello']);
  assertEqual(document.activeElement.dataset.path, `sections.s4.entries.e8.tags.${n}`);
  const add = page.element.querySelector('[data-id="e12"] .ed-tag-add-btn');
  assert(add, 'a "+" chip to add a keyword');
  const interests = entry(sample, 's6', 'e12').tags.length;
  add.click();
  assertEqual(entry(state.get(), 's6', 'e12').tags.length, interests + 1);
  assertEqual(document.activeElement.dataset.path, `sections.s6.entries.e12.tags.${interests}`);
  page.destroy();
});

test('page: the inline controls of a hovered item move, hide, delete and add without moving the page', () => {
  const { state, page } = setup();
  const target = page.element.querySelector('[data-id="e3"]');
  const top = target.getBoundingClientRect().top;
  page.hover(target);
  const bar = page.element.querySelector('.ed-hover');
  assert(bar && !bar.hidden, 'controls shown');
  assertEqual(getComputedStyle(bar).position, 'absolute');
  assertEqual(target.getBoundingClientRect().top, top, 'no layout shift');
  const labels = Array.from(bar.querySelectorAll('button')).map((b) => b.getAttribute('aria-label'));
  assertEqual(labels.length, 5);
  bar.querySelector('[data-action="up"]').click();
  assertEqual(section(state.get(), 's2').entries.map((e) => e.id), ['e3', 'e2', 'e4']);
  page.hover(page.element.querySelector('[data-id="b14"]'));
  bar.querySelector('[data-action="add"]').click();
  assertEqual(entry(state.get(), 's3', 'e5').bullets.length, 3);
  page.hover(page.element.querySelector('[data-id="s5"]'));
  bar.querySelector('[data-action="hide"]').click();
  assertEqual(section(state.get(), 's5').visible, false);
  page.destroy();
});

for (const tpl of ['classic', 'modern']) {
  test(`page ${tpl}: the pointer over a section title shows that section's controls, not its first entry's`, () => {
    const { state, page, field } = setup(tpl);
    const over = (el) => el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    const bar = page.element.querySelector('.ed-hover');
    // The renderer puts a section's title inside its first entry's lead (page breaks).
    const title = field('sections.s2.title');
    assert(title.closest('[data-id="e2"]'), 'the title sits inside the first entry');
    over(title);
    assert(!bar.hidden, 'controls shown');
    assertEqual(page.element.querySelector('.ed-hovered').dataset.id, 's2', 'the section is the hovered item');
    assertEqual(bar.querySelector('[data-action="hide"]').getAttribute('aria-label'), i18n.t('editor.hide.section'));
    bar.querySelector('[data-action="hide"]').click();
    assertEqual(section(state.get(), 's2').visible, false, 'the section was hidden, not its first entry');
    assertEqual(entry(state.get(), 's2', 'e2').visible, true);
    // The first entry's own heading still gives the entry's controls.
    over(field('sections.s2.entries.e2.title'));
    assertEqual(page.element.querySelector('.ed-hovered').dataset.id, 'e2');
    assertEqual(bar.querySelector('[data-action="hide"]').getAttribute('aria-label'), i18n.t('editor.hide.entry'));
    // A compact section (skills) keeps its title outside the entries: the section too.
    over(field('sections.s4.title'));
    assertEqual(page.element.querySelector('.ed-hovered').dataset.id, 's4');
    page.destroy();
  });
}

for (const tpl of ['classic', 'modern']) {
  test(`page ${tpl}: an empty bullet shows its placeholder on one line, not one letter per line`, () => {
    const { state, page, field } = setup(tpl);
    const result = state.apply({ type: 'addBullet', sectionId: 's2', entryId: 'e3', afterId: 'b7' });
    assert(result.ok, 'bullet added');
    const li = field(`sections.s2.entries.e3.bullets.${result.id}.text`);
    assert(li && li.textContent === '', 'the new bullet is empty');
    page.focusPath(li.dataset.path); // its entry is being edited: the placeholder shows
    const before = getComputedStyle(li, '::before');
    assertEqual(before.content, '"Bullet point"');
    assertEqual(before.position, 'static', 'the placeholder flows as text, not in the dot box');
    const line = field('sections.s2.entries.e3.bullets.b7.text');
    const oneLine = parseFloat(getComputedStyle(line).lineHeight) || 16;
    assert(li.getBoundingClientRect().height < oneLine * 2.2, `one line high (${li.getBoundingClientRect().height}px)`);
    page.destroy();
  });
}

test('page: zoom fits the width by default and can show 100 %', () => {
  stage.style.width = '700px';
  const { page } = setup();
  const sheet = page.element.querySelector('.doc-sheet');
  assert(Number(sheet.dataset.scale) < 1, 'fit: scaled to the 700 px stage');
  assert(sheet.getBoundingClientRect().width <= 700 - 2 * 48 + 1, 'fits between the gutters');
  page.setZoom('100');
  assertEqual(sheet.dataset.scale, '1');
  page.setZoom('fit');
  assert(Number(sheet.dataset.scale) < 1);
  page.destroy();
  stage.style.width = '1000px';
});

// ---------------------------------------------------------------------------
// Router parameters

test('router: go(view, params) passes parameters; a sidebar click passes none', () => {
  const container = document.createElement('div');
  const sidebar = document.createElement('nav');
  const button = document.createElement('button');
  button.dataset.view = 'resume_editor';
  sidebar.append(button);
  const seen = [];
  const router = createRouter({ container, sidebar, render: (view) => { seen.push([view, router.params()]); return document.createElement('section'); } });
  router.go('resume_editor', { documentId: 'abc' });
  assertEqual(router.params(), { documentId: 'abc' });
  button.click();
  assertEqual(router.params(), {});
  router.go('home');
  assertEqual(seen, [['resume_editor', { documentId: 'abc' }], ['resume_editor', {}], ['home', {}]]);
  assertEqual(container.dataset.view, 'home');
});

test('router: render(view, params) receives the parameters (main.js hands them to the view)', () => {
  const container = document.createElement('div');
  const sidebar = document.createElement('nav');
  const seen = [];
  const router = createRouter({ container, sidebar, render: (view, params) => { seen.push([view, params]); return document.createElement('section'); } });
  router.go('resume_editor', { documentId: 'abc' });
  router.refresh();
  router.go('history');
  assertEqual(seen, [['resume_editor', { documentId: 'abc' }], ['resume_editor', { documentId: 'abc' }], ['history', {}]]);
  seen[0][1].documentId = 'changed'; // a view cannot change what the router keeps
  assertEqual(router.params(), {});
});

test('router: setParams records what the view shows; refresh hands it back without a new render', () => {
  const container = document.createElement('div');
  const sidebar = document.createElement('nav');
  const seen = [];
  const router = createRouter({ container, sidebar, render: (view, params) => { seen.push([view, params]); return document.createElement('section'); } });
  router.go('resume_editor', { documentId: 'first' });
  router.setParams({ documentId: 'second' });
  assertEqual(seen.length, 1, 'no render');
  router.refresh();
  assertEqual(seen[1], ['resume_editor', { documentId: 'second' }]);
});

run();
