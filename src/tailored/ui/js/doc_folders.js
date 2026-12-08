// Long lists of résumés or letters, filed by industry (the document's own "industry" field):
// one folder per industry, A to Z, then "Other" for the documents without one; inside a
// folder, the newest first. Each document reads "Company — Role" (else what it has, else its
// title), with its language as a short tag. Used by the Tailor screen's pickers (the letter
// for the layout, the examples of tone, the résumé to start from) and other document selects.
// Tested in tests/js/tailor_tests.js.

import { h } from './dom.js';
import { relativeTime, t } from './i18n.js';

const clean = (value) => String(value == null ? '' : value).split(/\s+/).filter(Boolean).join(' ');

// Lower case, without accents: what the filter compares.
export function fold(value) {
  return clean(value).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

const newestFirst = (a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || ''));

// [{key, name, other, docs}]: the industries A to Z (case and accents ignored, named as the
// newest document of the folder writes it), then Other (name '', other: true).
export function docFolders(docs) {
  const byKey = new Map();
  const sorted = (Array.isArray(docs) ? docs : []).slice().sort(newestFirst);
  for (const doc of sorted) {
    const name = clean(doc.industry);
    const key = fold(name);
    if (!byKey.has(key)) byKey.set(key, { key, name, other: !key, docs: [] });
    byKey.get(key).docs.push(doc);
  }
  const folders = Array.from(byKey.values());
  const named = folders.filter((f) => !f.other)
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
  return named.concat(folders.filter((f) => f.other));
}

export function folderName(folder) {
  return folder.other ? t('docs.folder_other') : folder.name;
}

// "Company — Role", or the one of them given, or the title, or "Untitled document".
export function docLine(doc) {
  const company = clean(doc.company);
  const role = clean(doc.role);
  if (company && role) return t('docs.company_role', { company, role });
  return company || role || clean(doc.title) || t('docs.untitled');
}

export function langTag(doc) {
  return doc.language ? String(doc.language).toUpperCase() : '';
}

// The text of an option: "Company — Role · EN" (no date: it is in the tooltip).
export function docOptionText(doc) {
  return [docLine(doc), langTag(doc)].filter(Boolean).join(' · ');
}

// The tooltip: the title and when it was last changed.
export function docTooltip(doc) {
  return [clean(doc.title), doc.updated_at ? relativeTime(doc.updated_at) : ''].filter(Boolean).join(' · ');
}

// What the filter looks in: company, role, title and industry.
export function searchText(doc) {
  return fold([doc.company, doc.role, doc.title, doc.industry].filter(Boolean).join(' '));
}

export function matchesQuery(doc, query) {
  return matchesFolded(searchText(doc), fold(query));
}

// The same with the text and the query already folded (the filter folds the query once per
// keystroke and each letter's text once).
export function matchesFolded(text, foldedQuery) {
  return !foldedQuery || text.includes(foldedQuery);
}

// The <option>s of a document select, in <optgroup>s by folder (none when there is only one
// folder), with `selectedId` selected.
export function groupedOptions(docs, selectedId) {
  const option = (d) => h('option', { value: d.id, text: docOptionText(d), title: docTooltip(d), props: { selected: d.id === selectedId } });
  const folders = docFolders(docs);
  if (folders.length < 2) return folders.length ? folders[0].docs.map(option) : [];
  return folders.map((f) => h('optgroup', { label: folderName(f) }, f.docs.map(option)));
}
