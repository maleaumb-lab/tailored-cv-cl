// The built-in document templates and what each résumé section type shows.
//
// A template is data: its key, the i18n key of its name and its layout. The look itself,
// colours included, lives only in css/doc.css under .doc-tpl-<key> (the accent is the
// sheet's --doc-accent variable there: Classic library green, Modern deep oak).

const TEMPLATES = [
  {
    key: 'classic',
    nameKey: 'doc.template.classic',
    layout: 'single', // header, then every section in one column
  },
  {
    key: 'modern',
    nameKey: 'doc.template.modern',
    layout: 'sidebar', // a narrow tinted side column and a wide main column
    // Section types shown in the side column, after the photo and contacts; every other
    // type goes in the main column, under the name.
    sideTypes: ['skills', 'languages', 'interests'],
  },
  {
    key: 'editorial',
    nameKey: 'doc.template.editorial',
    layout: 'single',
  },
  {
    key: 'banner',
    nameKey: 'doc.template.banner',
    layout: 'single',
  },
  {
    key: 'timeline',
    nameKey: 'doc.template.timeline',
    layout: 'single',
  },
  {
    key: 'contrast',
    nameKey: 'doc.template.contrast',
    layout: 'sidebar',
    sideTypes: ['skills', 'languages', 'interests'],
  },
  {
    key: 'ledger',
    nameKey: 'doc.template.ledger',
    layout: 'single',
  },
  {
    key: 'compact',
    nameKey: 'doc.template.compact',
    layout: 'single',
  },
];

export function list() {
  return TEMPLATES.map(({ key, nameKey }) => ({ key, nameKey }));
}

export function get(key) {
  return TEMPLATES.find((t) => t.key === key) || TEMPLATES[0];
}

// The entry fields each section type offers when editing (an empty field of this list is
// shown with a placeholder). A field that has text is always shown, whatever the type.
const FIELDS = {
  summary: ['text'],
  experience: ['title', 'organisation', 'place', 'start', 'end', 'link', 'text', 'bullets'],
  education: ['title', 'organisation', 'place', 'start', 'end', 'link', 'text', 'bullets'],
  projects: ['title', 'organisation', 'start', 'end', 'link', 'text', 'bullets'],
  skills: ['title', 'tags'],
  languages: ['title', 'text'],
  certificates: ['title', 'organisation', 'start', 'end', 'link', 'text'],
  achievements: ['title', 'start', 'end', 'text', 'bullets'],
  interests: ['tags'],
  references: ['title', 'organisation', 'text'],
  custom: ['title', 'organisation', 'place', 'start', 'end', 'link', 'text', 'bullets', 'tags'],
};

export function entryFields(sectionType) {
  return FIELDS[sectionType] || FIELDS.custom;
}

// Types whose entries are one compact line ("Sales  Export sales · Negotiation").
export const COMPACT_TYPES = ['skills', 'languages', 'interests'];

// Words printed on the document itself, in the document's language (not the app's).
// (Interface strings stay in i18n/*.json; these follow content.language.)
const DOC_WORDS = {
  en: { email: 'Email', phone: 'Phone', city: 'City', linkedin: 'LinkedIn', github: 'GitHub', website: 'Web', other: '', contact: 'Contact' },
  fr: { email: 'E-mail', phone: 'Tél.', city: 'Ville', linkedin: 'LinkedIn', github: 'GitHub', website: 'Web', other: '', contact: 'Contact' },
};

export function docWord(key, language) {
  const words = DOC_WORDS[language] || DOC_WORDS.en;
  return words[key] || '';
}

// ---------------------------------------------------------------------------
// The content model's lists, as content.py has them (tests/test_editor_hooks.py compares them).

export const SECTION_TYPES = ['summary', 'experience', 'education', 'projects', 'skills', 'languages', 'certificates', 'achievements', 'interests', 'references', 'custom'];
export const CONTACT_TYPES = ['email', 'phone', 'city', 'linkedin', 'github', 'website', 'other'];

// A new section's title, in the document's language (content.DEFAULT_TITLES).
const DEFAULT_TITLES = {
  en: {
    summary: "Summary", experience: "Experience", education: "Education",
    projects: "Projects", skills: "Skills", languages: "Languages",
    certificates: "Certificates", achievements: "Achievements",
    interests: "Interests", references: "References", custom: "",
  },
  fr: {
    summary: "Profil", experience: "Expérience", education: "Formation",
    projects: "Projets", skills: "Compétences", languages: "Langues",
    certificates: "Certifications", achievements: "Réalisations",
    interests: "Centres d'intérêt", references: "Références", custom: "",
  },
};

export function defaultTitle(type, language) {
  const titles = DEFAULT_TITLES[language] || DEFAULT_TITLES.en;
  return Object.prototype.hasOwnProperty.call(titles, type) ? titles[type] : '';
}
