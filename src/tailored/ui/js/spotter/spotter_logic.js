// Job Spotter: the parts without DOM (filters, sorting, the visible window of rows, reasons in
// words), kept apart so the tests can check them on thousands of offers.

export const STAGES = ['new', 'shortlisted', 'applied', 'interview', 'offer', 'rejected', 'archived'];
export const STAGE_FILTERS = ['active', 'all'].concat(STAGES);
export const MIN_SCORES = [0, 40, 60, 80];
export const SORT_KEYS = ['score', 'title', 'company', 'place', 'stage', 'added'];
export const FIELDS = ['title', 'company', 'city', 'country', 'contract', 'start_date', 'language', 'link'];
export const TARGET_LISTS = ['titles', 'wanted', 'unwanted', 'places_wanted', 'places_unwanted'];
export const LIMITS = { paste: 400000, field: 120, note: 2000, target: 80, targets: 30, fileBytes: 10 * 1024 * 1024, ai: 10 };
export const FILE_EXTENSIONS = ['.txt', '.md', '.eml', '.pdf', '.docx'];

// "Société Générale" -> "societe generale"
export function fold(text) {
  return String(text || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

export function placeText(offer) {
  return [offer.city, offer.country].filter(Boolean).join(', ');
}

// The score shown and sorted on: AI score when there is one, else the quick score, with the
// "more like this" adjustment (Python computes it as rank_score).
export function scoreOf(offer) {
  if (typeof offer.rank_score === 'number') return offer.rank_score;
  if (typeof offer.ai_score === 'number') return offer.ai_score;
  if (typeof offer.quick_score === 'number') return offer.quick_score;
  return null;
}

// Each offer gets its folded search text once, so a keystroke in the search box only compares.
export function indexOffers(offers) {
  for (const offer of offers) {
    offer._hay = fold([offer.title, offer.company, offer.city, offer.country, offer.contract, offer.note, offer.excerpt].filter(Boolean).join(' \u0001 '));
  }
  return offers;
}

export function filterOffers(offers, { stage = 'active', minScore = 0, query = '' } = {}) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  return offers.filter((offer) => {
    if (stage === 'active' && offer.stage === 'archived') return false;
    if (stage !== 'active' && stage !== 'all' && offer.stage !== stage) return false;
    if (minScore > 0) {
      const score = scoreOf(offer);
      if (score === null || score < minScore) return false;
    }
    if (words.length) {
      const hay = offer._hay === undefined ? indexOffers([offer])[0]._hay : offer._hay;
      for (const word of words) if (!hay.includes(word)) return false;
    }
    return true;
  });
}

const collator = typeof Intl !== 'undefined' ? new Intl.Collator(undefined, { sensitivity: 'base', numeric: true }) : null;
const compareText = (a, b) => (collator ? collator.compare(a, b) : a < b ? -1 : a > b ? 1 : 0);

// Sort a copy. Empty values always go last, whichever the direction; ties go newest first
// (by the date added, then by the given order, which is the stored order: later means newer).
export function sortOffers(offers, { key = 'score', dir = 'desc' } = {}) {
  const sign = dir === 'asc' ? 1 : -1;
  const value = (offer) => {
    if (key === 'score') return scoreOf(offer);
    if (key === 'place') return placeText(offer) || null;
    if (key === 'stage') return STAGES.indexOf(offer.stage);
    if (key === 'added') return offer.created_at || null;
    return offer[key] || null;
  };
  const indexed = offers.map((offer, index) => ({ offer, index, v: value(offer) }));
  const newestFirst = (a, b) => {
    const x = a.offer.created_at || '';
    const y = b.offer.created_at || '';
    if (x !== y) return x < y ? 1 : -1;
    return b.index - a.index;
  };
  indexed.sort((a, b) => {
    if (a.v === null && b.v === null) return newestFirst(a, b);
    if (a.v === null) return 1;
    if (b.v === null) return -1;
    const c = typeof a.v === 'number' && typeof b.v === 'number' ? a.v - b.v : compareText(String(a.v), String(b.v));
    return c !== 0 ? sign * c : newestFirst(a, b);
  });
  return indexed.map((x) => x.offer);
}

// Which rows to draw for a scroll position: the visible ones and `overscan` more on each side.
export function windowRange(scrollTop, viewHeight, rowHeight, total, overscan = 8) {
  const first = Math.max(0, Math.floor(Math.max(0, scrollTop) / rowHeight) - overscan);
  const count = Math.ceil(Math.max(viewHeight, rowHeight) / rowHeight) + 2 * overscan;
  return { start: Math.min(first, Math.max(0, total - 1)), end: Math.min(total, first + count) };
}

export function debounce(fn, ms) {
  let timer = null;
  const wrapped = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
  wrapped.cancel = () => clearTimeout(timer);
  return wrapped;
}

// A reason from Python ({key, value?, values?, points}) in words, with `t` from i18n.js.
export function reasonText(reason, t, listFormat) {
  const join = (values) => {
    const items = (values || []).map((v) => String(v));
    if (listFormat) return listFormat(items);
    return items.join(', ');
  };
  const key = `spotter.reason.${reason.key}`;
  const value = reason.key === 'language_ok' || reason.key === 'language_other'
    ? t(`spotter.language.${reason.value}`)
    : reason.value;
  return t(key, { value: value === undefined ? '' : String(value), values: join(reason.values) });
}

// "+40", "-30", "0"
export function pointsText(points) {
  const n = Number(points) || 0;
  return n > 0 ? `+${n}` : String(n);
}

// Lines of a textarea as a target list: trimmed, no empty line, no repeat (case and accents aside).
export function linesToList(text) {
  const seen = new Set();
  const out = [];
  for (const line of String(text || '').split('\n')) {
    const clean = line.replace(/\s+/g, ' ').trim();
    if (!clean || seen.has(fold(clean))) continue;
    seen.add(fold(clean));
    out.push(clean);
  }
  return out;
}

// Problems with targets before they are sent: [{list, key}] with an i18n key each.
export function checkTargets(targets) {
  const problems = [];
  for (const list of TARGET_LISTS) {
    const items = targets[list] || [];
    if (items.length > LIMITS.targets) problems.push({ list, key: 'spotter.targets.too_many' });
    else if (items.some((item) => item.length > LIMITS.target)) problems.push({ list, key: 'spotter.targets.too_long' });
  }
  return problems;
}

export function extensionOf(name) {
  const match = /\.[^./\\]+$/.exec(String(name || '').toLowerCase());
  return match ? match[0] : '';
}

// Before reading a dropped file: its type and size. Returns an error code or null.
export function precheckFile(file) {
  if (!FILE_EXTENSIONS.includes(extensionOf(file.name))) return 'bad_type';
  if (file.size > LIMITS.fileBytes) return 'too_big';
  if (file.size === 0) return 'no_text';
  return null;
}

// The fields of the offer sheet that changed, as sent to spotter_update.
export function changedFields(offer, values) {
  const out = {};
  for (const key of Object.keys(values)) {
    const before = offer[key] === null || offer[key] === undefined ? '' : String(offer[key]);
    const after = String(values[key] || '').trim();
    if (key === 'note' ? after !== before.trim() : after.replace(/\s+/g, ' ') !== before) out[key] = after;
  }
  return out;
}

// The offers to rate with the AI from a selection (best first, at most LIMITS.ai).
export function aiBatch(offers, selected) {
  const chosen = offers.filter((o) => selected.has(o.id));
  return chosen.slice(0, LIMITS.ai).map((o) => o.id);
}
