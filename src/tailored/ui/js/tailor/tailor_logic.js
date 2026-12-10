// Tailor a résumé to a job ad: the rules the screens follow, without the DOM (tested on their
// own in tests/js/tailor_tests.js). The limits are the ones Python enforces (job_ads.py,
// tailoring.py): the page checks first so the user hears about it before anything is sent.

export const LIMITS = { adText: 20000, field: 120, input: 2000, fileBytes: 10 * 1024 * 1024 };
export const FILE_EXTENSIONS = ['.pdf', '.docx', '.txt', '.md'];
export const AD_FIELDS = ['company', 'role', 'industry'];
export const INPUT_FIELDS = ['emphasis', 'angle', 'notes'];
export const CHECK_KINDS = ['number', 'year', 'name', 'fact', 'language', 'placeholder', 'moved_placeholder'];
// Write a cover letter for a job ad (letter_tailoring.py): the choice, the letter's own fields,
// and the kinds of facts to check only a letter has.
export const CHOICES = ['resume', 'letter', 'both'];
export const LENGTHS = { short: 180, standard: 280, long: 380 };
export const LETTER_LIMITS = { hook: 300, voice: 2 };
export const LETTER_CHECK_KINDS = ['from_ad', 'other_letter', 'copied', 'recipient', 'recipient_contact', 'language_name', 'link'];
// The facts to check that are claims about the person: each can get a note (true, not true,
// partly true) kept in Your Data and sent to the AI next time. A changed placeholder, a
// recipient line or a removed link is not a claim about the person.
export const NOTE_KINDS = ['number', 'year', 'name', 'fact', 'language', 'from_ad', 'language_name'];
export const MAX_NOTE_DETAIL = 4500; // characters typed; the note (with its first line) stays within notes.MAX_PIECE
export const canAddNote = (check) => Boolean(check && check.text && NOTE_KINDS.includes(check.kind));

const length = (value) => Array.from(String(value || '')).length;

// Problems with the job step: {field: i18n key}; empty when it can go on.
export function checkAdFields(fields) {
  const errors = {};
  const text = String((fields && fields.text) || '').trim();
  if (!text) errors.text = 'tailor.job.error_empty';
  else if (length(text) > LIMITS.adText) errors.text = 'tailor.job.error_long';
  for (const key of AD_FIELDS) {
    if (length(String((fields && fields[key]) || '').trim()) > LIMITS.field) errors[key] = 'tailor.job.error_field_long';
  }
  return errors;
}

// Problems with the angle step's typed fields (each optional, 2,000 characters at most).
export function checkInputs(inputs) {
  const errors = {};
  for (const key of INPUT_FIELDS) {
    if (length(String((inputs && inputs[key]) || '').trim()) > LIMITS.input) errors[key] = 'tailor.angle.error_long';
  }
  if (inputs && inputs.choice && inputs.choice !== 'resume' && length(oneLine(inputs.hook)) > LETTER_LIMITS.hook) {
    errors.hook = 'tailor.letter.error_hook';
  }
  return errors;
}

const oneLine = (value) => String(value || '').split(/\s+/).filter(Boolean).join(' ');

// The résumé to start from: the most recent one in the ad's language, else the most recent.
// `documents` come newest first (documents_list / tailor_choices).
export function defaultBase(documents, adLanguage) {
  const list = Array.isArray(documents) ? documents : [];
  if (!list.length) return null;
  const same = adLanguage ? list.find((d) => d.language === adLanguage) : null;
  return (same || list[0]).id;
}

// What to say when the ad and the chosen résumé are not in the same language, or null.
export function languageNotice(adLanguage, baseLanguage, documents) {
  if (!adLanguage || !baseLanguage || adLanguage === baseLanguage) return null;
  const other = (documents || []).some((d) => d.language === adLanguage);
  return {
    key: other ? 'tailor.angle.language_other' : 'tailor.angle.language_none',
    vars: { ad: `tailor.lang.${adLanguage}`, resume: `tailor.lang.${baseLanguage}` },
  };
}

export function plural(base, count) {
  return `${base}_${count === 1 ? 'one' : 'many'}`;
}

// The "what changed" lines of the result, from tailoring.py's stats: [{key, count?}].
export function summaryLines(stats) {
  const s = stats || {};
  const lines = [];
  if (s.summary_rewritten) lines.push({ key: 'tailor.result.summary' });
  if (s.title_changed) lines.push({ key: 'tailor.result.title' });
  const counted = [
    ['bullets_rewritten', 'tailor.result.rewritten'],
    ['bullets_reordered', 'tailor.result.reordered'],
    ['bullets_removed', 'tailor.result.removed'],
    ['entries_hidden', 'tailor.result.hidden'],
    ['entries_shown', 'tailor.result.shown'],
    ['tags_reordered', 'tailor.result.tags'],
  ];
  for (const [field, base] of counted) {
    const count = Number(s[field]) || 0;
    if (count > 0) lines.push({ key: plural(base, count), count });
  }
  if (s.sections_reordered) lines.push({ key: 'tailor.result.sections' });
  if (!lines.length) lines.push({ key: 'tailor.result.nothing' });
  return lines;
}

// Which step a tailoring is at: the result once done, else the angle (the job is saved).
export function stepOf(record) {
  if (!record) return 1;
  if (record.status === 'done') return 3;
  return partsOf(record).retry ? 3 : 2; // "Both" with one part made: its result, and "Ask again"
}

// "about N characters": exact below 1,000, else to the nearest hundred.
export function aboutChars(n) {
  const value = Math.max(0, Number(n) || 0);
  return value < 1000 ? value : Math.round(value / 100) * 100;
}

export function extensionOf(name) {
  const text = String(name || '');
  const dot = text.lastIndexOf('.');
  return dot > 0 ? text.slice(dot).toLowerCase() : '';
}

// What the page can refuse about a dropped file without reading it: throws {code}.
export function precheckFile(file) {
  if (!FILE_EXTENSIONS.includes(extensionOf(file && file.name))) throw { code: 'bad_type' };
  if (Number(file.size) > LIMITS.fileBytes) throw { code: 'too_big' };
  if (!Number(file.size)) throw { code: 'no_text' };
}

// The message key for a problem with a job ad file: the shared error.bad_type and
// error.too_big speak of résumé files (Word, PDF, Pages, 25 MB), so ads have their own.
export function adErrorKey(code) {
  if (code === 'bad_type') return 'tailor.file.bad_type';
  if (code === 'too_big') return 'tailor.file.too_big';
  return `error.${code || 'internal'}`;
}

// "Nordvik Pumps · Export Sales Manager", or the file name, or ''.
export function adTitle(ad) {
  if (!ad) return '';
  const parts = [ad.company, ad.role].filter(Boolean);
  return parts.length ? parts.join(' · ') : ad.source_name || '';
}

// The typed fields worth keeping as they are sent (trimmed; empty ones left as ''). "Résumé"
// sends exactly what it always did; "Cover letter" and "Both" add the letter's choices.
export function cleanInputs(raw) {
  const out = { emphasis: '', angle: '', notes: '', topics: [] };
  for (const key of INPUT_FIELDS) out[key] = String((raw && raw[key]) || '').trim();
  out.topics = Array.isArray(raw && raw.topics) ? raw.topics.slice() : [];
  const choice = CHOICES.includes(raw && raw.choice) ? raw.choice : 'resume';
  if (choice === 'resume') return out;
  out.choice = choice;
  out.hook = oneLine(raw.hook);
  out.length = LENGTHS[raw.length] ? raw.length : 'standard';
  out.letter_language = ['en', 'fr'].includes(raw.letter_language) ? raw.letter_language : '';
  out.base_letter_id = raw.base_letter_id || null;
  out.voice_ids = Array.isArray(raw.voice_ids) ? raw.voice_ids.slice(0, LETTER_LIMITS.voice) : [];
  return out;
}

// The choice to start on: the one Python remembers for the profile (tailor_choices), else Both.
export function startChoice(choices, wanted) {
  if (CHOICES.includes(wanted)) return wanted;
  const remembered = choices && choices.default_choice;
  return CHOICES.includes(remembered) ? remembered : 'both';
}

// The voice examples after ticking (on) or unticking one: at most two, in the order ticked.
export function toggleVoice(ids, id, on, baseId = null) {
  const list = (Array.isArray(ids) ? ids : []).filter((x) => x !== id);
  if (on && id !== baseId) list.push(id);
  return list.slice(-LETTER_LIMITS.voice);
}

// The letter chosen for the layout is never an example of tone too (its text is not sent):
// choosing it as the base unticks it.
export function withBase(ids, baseId) {
  return (Array.isArray(ids) ? ids : []).filter((x) => x !== baseId);
}

// The label of the button that sends the request.
export function goKey(choice) {
  if (choice === 'letter') return 'tailor.angle.go_letter';
  if (choice === 'both') return 'tailor.angle.go_both';
  return 'tailor.angle.go';
}

// The letter's language by default: the ad's, else the starting résumé's, else English.
export function letterLanguage(adLanguage, resumeLanguage) {
  if (['en', 'fr'].includes(adLanguage)) return adLanguage;
  return ['en', 'fr'].includes(resumeLanguage) ? resumeLanguage : 'en';
}

// What a tailoring made and what it still asks for: {resume, letter, retry} where each part is
// 'done', 'pending', 'missing' or null (not asked for) and retry the part to ask again for.
export function partsOf(record) {
  const parts = (record && record.parts) || { resume: record && record.result_document_id ? 'done' : 'pending', letter: null };
  const retry = record && record.status === 'failed'
    ? ['resume', 'letter'].find((p) => parts[p] === 'pending' && ['resume', 'letter'].some((q) => parts[q] === 'done')) || null
    : null;
  return { resume: parts.resume || null, letter: parts.letter || null, retry };
}

// The facts to check of the letter a tailoring made.
export function letterChecks(record) {
  const letter = record && record.letter;
  return letter && Array.isArray(letter.checks) ? letter.checks : [];
}

// The fields of step 1 that changed, for job_ad_update (nothing when nothing changed).
export function changedFields(ad, fields) {
  const out = {};
  for (const key of [...AD_FIELDS, 'language']) {
    const before = (ad && ad[key]) || '';
    const after = String((fields && fields[key]) || '').trim();
    if (before !== after) out[key] = after;
  }
  const text = String((fields && fields.text) || '').trim();
  if (ad && text && text !== ad.text) out.text = text;
  return out;
}
