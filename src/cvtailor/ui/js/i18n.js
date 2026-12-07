// Interface strings: one flat JSON file per language in ../i18n/.

const LANGUAGES = ['en', 'fr'];
const cache = {};
let current = 'en';

async function fetchStrings(lang) {
  if (!cache[lang]) {
    const res = await fetch(`i18n/${lang}.json`);
    if (!res.ok) throw new Error(`i18n ${lang}: HTTP ${res.status}`);
    cache[lang] = await res.json();
  }
  return cache[lang];
}

export async function load(lang) {
  const next = LANGUAGES.includes(lang) ? lang : 'en';
  await fetchStrings('en'); // fallback for any missing key
  await fetchStrings(next);
  current = next;
  document.documentElement.lang = next;
  return next;
}

// A t() for one language that leaves the app's current language alone (the opening screen
// needs its strings before boot() has said which language the app is in).
export async function translator(lang) {
  const next = LANGUAGES.includes(lang) ? lang : 'en';
  const fallback = await fetchStrings('en');
  const table = await fetchStrings(next);
  return (key) => (key in table ? table[key] : key in fallback ? fallback[key] : '');
}

export function language() {
  return current;
}

export function t(key, vars) {
  const table = cache[current] || {};
  const fallback = cache.en || {};
  let text = key in table ? table[key] : key in fallback ? fallback[key] : key;
  if (vars) {
    text = text.replace(/\{(\w+)\}/g, (match, name) => (name in vars ? String(vars[name]) : match));
  }
  return text;
}

// 1234 -> "1,234" (en) or "1 234" (fr).
export function formatNumber(n) {
  try {
    return new Intl.NumberFormat(current).format(n);
  } catch (ignored) {
    return String(n);
  }
}

// A readable message for an error thrown by bridge.call().
export function errorText(error) {
  const code = error && error.code;
  const key = `error.${code}`;
  return code && t(key) !== key ? t(key) : t('error.internal');
}

const ATTRS = ['placeholder', 'aria-label', 'title'];

export function apply(root = document) {
  for (const el of root.querySelectorAll('[data-i18n]')) {
    el.textContent = t(el.getAttribute('data-i18n'));
  }
  for (const attr of ATTRS) {
    for (const el of root.querySelectorAll(`[data-i18n-${attr}]`)) {
      el.setAttribute(attr, t(el.getAttribute(`data-i18n-${attr}`)));
    }
  }
}

// "yesterday", "3 days ago", "il y a 2 heures"…
export function relativeTime(iso) {
  // Python writes microseconds; older WebKit only parses milliseconds.
  const date = new Date(String(iso).replace(/(\.\d{3})\d+/, '$1'));
  const seconds = (date.getTime() - Date.now()) / 1000;
  if (!isFinite(seconds)) return '';
  const steps = [
    ['year', 31536000],
    ['month', 2592000],
    ['week', 604800],
    ['day', 86400],
    ['hour', 3600],
    ['minute', 60],
  ];
  const format = new Intl.RelativeTimeFormat(current, { numeric: 'auto' });
  for (const [unit, size] of steps) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
  }
  return format.format(0, 'second');
}
