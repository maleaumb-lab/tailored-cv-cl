// Import a file: the rules of the review screen that need no page (tested in tests/js/import_tests.js).
//
// A line of the file (import_get's `lines`) says where it went: `paths`, the data-path of the
// field(s) of the document that hold it ("header.name", "sections.<id>.entries.<id>.bullets.<id>.text"…),
// or `to_sort`. The document drawn on the right carries the same data-path on each field.

// The lines grouped by page, in order: [{page, lines}].
export function linesByPage(lines) {
  const pages = [];
  for (const line of lines || []) {
    const last = pages[pages.length - 1];
    if (last && last.page === line.page) last.lines.push(line);
    else pages.push({ page: line.page, lines: [line] });
  }
  return pages;
}

// Does a line placed at `linePath` show in the field drawn at `fieldPath`? A line may name a whole
// block ("header.contacts", the "Contact" title the template draws itself, or "...tags" for a
// list of tags) and a field one part of it ("header.contacts.<id>.label", "...tags.2").
export function pathMatches(linePath, fieldPath) {
  if (!linePath || !fieldPath) return false;
  return fieldPath === linePath || fieldPath.startsWith(`${linePath}.`);
}

// The numbers of the lines shown in the field drawn at `fieldPath`.
export function linesForField(lines, fieldPath) {
  return (lines || []).filter((line) => (line.paths || []).some((p) => pathMatches(p, fieldPath))).map((line) => line.n);
}

// The fields (data-paths among `fieldPaths`) that show line `line`.
export function fieldsForLine(line, fieldPaths) {
  const paths = (line && line.paths) || [];
  return (fieldPaths || []).filter((fieldPath) => paths.some((p) => pathMatches(p, fieldPath)));
}

// The words of a line's paths, for the line's tooltip: which part of the document it went to.
const PART_KEYS = [
  [/^header\.name$/, 'import.part.name'],
  [/^header\.title$/, 'import.part.headline'],
  [/^header\.contacts/, 'import.part.contacts'],
  [/^sections\.[^.]+\.title$/, 'import.part.section_title'],
  [/^sections\.[^.]+\.entries\.[^.]+\.bullets/, 'import.part.bullet'],
  [/^sections\.[^.]+\.entries\.[^.]+\.tags/, 'import.part.tags'],
  [/^sections\.[^.]+\.entries\.[^.]+\.text$/, 'import.part.text'],
  [/^sections\.[^.]+\.entries/, 'import.part.entry'],
  [/^sender\.name$/, 'import.part.name'],
  [/^sender\.title$/, 'import.part.headline'],
  [/^sender\.contacts/, 'import.part.contacts'],
  [/^recipient/, 'import.part.recipient'],
  [/^place_date$/, 'import.part.date'],
  [/^subject$/, 'import.part.subject'],
  [/^greeting$/, 'import.part.greeting'],
  [/^paragraphs/, 'import.part.paragraph'],
  [/^closing$/, 'import.part.closing'],
  [/^signature/, 'import.part.signature'],
];

export function partKey(line) {
  if (!line || line.to_sort) return 'import.part.to_sort';
  const path = (line.paths || [])[0] || '';
  const found = PART_KEYS.find(([pattern]) => pattern.test(path));
  return found ? found[1] : 'import.part.other';
}

// What the review's summary line says: [{key, vars}].
export function summaryParts(view) {
  const parts = [];
  if (!view) return parts;
  const total = (view.lines || []).length;
  parts.push({ key: 'import.summary.lines', vars: { count: total, pages: view.pages || 1 } });
  parts.push(view.to_sort ? { key: view.to_sort === 1 ? 'import.summary.to_sort_one' : 'import.summary.to_sort', vars: { count: view.to_sort } }
    : { key: 'import.summary.to_sort_none', vars: {} });
  return parts;
}

// What the AI changed, for the notice above the document: [{key, vars}].
export function aiChangeParts(ai) {
  if (!ai) return [];
  const parts = [];
  const changes = ai.changes || {};
  if (changes.kind_changed) parts.push({ key: ai.kind === 'letter' ? 'import.ai.now_letter' : 'import.ai.now_resume', vars: {} });
  if (Array.isArray(changes.sections) && ai.kind === 'resume') {
    parts.push({ key: 'import.ai.sections', vars: { before: changes.sections[0], after: changes.sections[1] } });
  }
  if (typeof changes.lines_moved === 'number') parts.push({ key: 'import.ai.moved', vars: { count: changes.lines_moved } });
  if (Array.isArray(changes.to_sort)) parts.push({ key: 'import.ai.to_sort', vars: { before: changes.to_sort[0], after: changes.to_sort[1] } });
  if (ai.template) parts.push({ key: 'import.ai.template', vars: { template: ai.template } });
  if ((ai.fonts || []).length) parts.push({ key: 'import.ai.fonts', vars: { count: ai.fonts.length } });
  const ignored = (ai.unknown || []).length + (ai.duplicates || []).length + (ai.dropped_fonts || []).length;
  if (ignored) parts.push({ key: 'import.ai.ignored', vars: { count: ignored } });
  if (ai.model) parts.push({ key: ai.model === 'default' ? 'import.ai.model_default' : 'import.ai.model', vars: { model: modelName(ai.model) } });
  return parts;
}

export function modelName(model) {
  const known = { opus: 'Claude Opus', sonnet: 'Claude Sonnet', haiku: 'Claude Haiku' };
  return known[model] || String(model || '');
}

// The editor a saved import opens in.
export function editorFor(kind) {
  return kind === 'letter' ? 'letter_editor' : 'resume_editor';
}

// The import task's error, as the review shows it: {key, kind} (kind: another kind to offer).
export function failureOf(code) {
  const known = ['import_no_text', 'import_unreadable', 'import_macros', 'import_too_long', 'import_encrypted',
    'import_pages_export', 'import_too_long_letter', 'import_too_long_resume', 'import_cancelled', 'import_timeout', 'too_big', 'empty_file', 'bad_type', 'not_found'];
  const key = known.includes(code) ? `error.${code}` : 'import.failed';
  return { key, kind: code === 'import_too_long_letter' ? 'resume' : null };
}

// The choices of the bar above the document; null when nothing changed.
export function choiceChange(view, name, value) {
  if (!view || !['kind', 'language', 'template', 'use_photo'].includes(name)) return null;
  return view[name] === value ? null : { [name]: value };
}

// The title saved with the document: what the person typed, else the file's name.
export function titleFor(typed, view) {
  const clean = String(typed || '').trim();
  return clean || (view && view.title) || '';
}

// Where a line can be moved ("Move to…"), from import_get's `outline`: [{group, label, target}].
// `t` is the i18n function (passed in, so this stays free of the page).
export function moveTargets(view, t) {
  const out = [];
  if (!view) return out;
  const outline = view.outline || {};
  const add = (group, key, vars, target) => out.push({ group, label: t(key, vars), target });
  if (view.kind === 'letter') {
    const group = t('import.move.group_letter');
    for (const to of ['sender', 'recipient', 'place_date', 'subject', 'greeting']) add(group, `import.move.to.${to}`, {}, { to });
    (outline.paragraphs || []).forEach((text, k) => add(group, 'import.move.to.paragraph', { n: k + 1, text }, { to: 'paragraph', paragraph: k }));
    add(group, 'import.move.to.new_paragraph', {}, { to: 'new_paragraph' });
    for (const to of ['closing', 'signature']) add(group, `import.move.to.${to}`, {}, { to });
  } else {
    const top = t('import.move.group_header');
    for (const to of ['name', 'headline', 'contacts', 'summary', 'skills']) add(top, `import.move.to.${to}`, {}, { to });
    (outline.sections || []).forEach((section, i) => {
      const name = section.title || t('import.move.untitled_section', { n: i + 1 });
      add(name, 'import.move.to.section_title', { section: name }, { to: 'section_title', section: i });
      (section.entries || []).forEach((label, j) => {
        const entry = label || t('import.move.untitled_entry', { n: j + 1 });
        const vars = { section: name, entry };
        for (const field of ['title', 'organisation', 'place', 'dates']) {
          add(name, `import.move.to.field_${field}`, vars, { to: 'entry_field', section: i, entry: j, field });
        }
        add(name, 'import.move.to.entry_text', vars, { to: 'entry_text', section: i, entry: j });
        add(name, 'import.move.to.bullet', vars, { to: 'bullet', section: i, entry: j });
        add(name, 'import.move.to.tags', vars, { to: 'tags', section: i, entry: j });
      });
      add(name, 'import.move.to.new_entry', { section: name }, { to: 'new_entry', section: i });
    });
    add(t('import.move.group_new'), 'import.move.to.new_section', {}, { to: 'new_section' });
  }
  add(t('import.move.group_new'), 'import.move.to.to_sort', {}, { to: 'to_sort' });
  return out;
}

// The notices above the review, from the file's reading: [{key, vars}].
export function readingNotices(view) {
  const out = [];
  if (!view) return out;
  for (const w of view.warnings || []) {
    if (/^[a-z_]+$/.test(String(w.code))) out.push({ key: `import.warn.${w.code}`, vars: { count: w.count || 1 } });
  }
  if (view.hyphen_joins) out.push({ key: 'import.hyphen_joins', vars: { count: view.hyphen_joins } });
  if ((view.dropped_imports || []).length) out.push({ key: 'import.dropped_imports', vars: { names: view.dropped_imports.join(', ') } });
  return out;
}

// What the second confirmation lists: [{key, words}] (empty when nothing differs).
export function differenceParts(data) {
  const out = [];
  const doc = (data && data.document) || {};
  const file = (data && data.file) || {};
  if ((doc.missing || []).length) out.push({ key: 'import.save_anyway.missing', words: doc.missing.join(' ') });
  if ((doc.extra || []).length) out.push({ key: 'import.save_anyway.extra', words: doc.extra.join(' ') });
  if ((file.missing || []).length) out.push({ key: 'import.save_anyway.unread', words: file.missing.join(' ') });
  if ((file.extra || []).length) out.push({ key: 'import.save_anyway.extra', words: file.extra.join(' ') });
  return out;
}

// Lines imported as written (they hold "*", "[" or "]") that the renderer would still read as
// formatting: `shown(text)` gives the text the renderer shows. -> [line numbers]
export function literalProblems(lines, shown) {
  return (lines || []).filter((line) => line.literal && shown(line.text) !== line.text).map((line) => line.n);
}

// A badge for where a line came from, other than the body: an i18n key or null.
export function sourceKey(line) {
  const known = { footnote: 'import.source.footnote', endnote: 'import.source.endnote', header: 'import.source.header', footer: 'import.source.footer' };
  return (line && known[line.source]) || null;
}
