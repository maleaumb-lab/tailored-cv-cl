// The only way the interface talks to Python.
//
// In the app, pywebview injects window.pywebview after the page has loaded and fires
// "pywebviewready"; app.py opens the page as index.html#desktop so we know to wait.
// What the opening screen needs before the bridge is ready follows "#desktop", for example
// "#desktop&splash=0&lang=fr" (see launchHints).
// Opened in a plain browser (python -m http.server inside ui/), there is no Python:
// a small in-memory mock answers instead, so the screens can be viewed and clicked.
// Mock options in the query string: ?seed=1 (two sample profiles), ?claude=on|off|absent,
// ?os=old (macOS too old for Claude Code), ?lang=fr (system language), ?fail=1 (AI runs fail),
// ?measured=1 (AI runs report measured progress, to see the running and finishing states),
// ?interrupted=1 (one interrupted AI task at launch), ?pdf=fail (the PDF export test fails),
// ?pdf=wrong (the PDF export test makes a PDF with the wrong page count),
// ?signin=never|late (after "Connect your Claude", never sign in, or sign in at the 2nd status check),
// ?splash=0 (no opening screen at launch), ?splash_at=<ms> (hold the opening screen at that moment).
// ?docs=empty (a profile starts without the sample résumé; otherwise every profile opens with one,
// invented, "Camille Durand", read from fixtures/sample_resume.json: serve ui/ over http).
// ?photo=1 (the sample résumé has a photo: an invented drawing, made on a canvas).
// ?photo_choose=cancel|<error code> (Add photo's file window is cancelled or fails).
// ?save=fail (saving a document fails with invalid_content), ?repaired=1 (the sample opens as repaired).
// Every profile also opens with two invented sample cover letters (English and French, from
// fixtures/sample_letter_*.json); ?letters=empty leaves them out, ?letters=many adds about 40 more
// filed under six industries (the Tailor screen's examples of tone).
// ?source=cancel|slow|<error code> ("Choose a file" is cancelled, takes 4 s, or fails with that code;
// without it, each choice adds the next invented sample file), ?sources=two (a profile starts with
// two files in each zone).
// ?tour=0 (the welcome tour was already seen in this version: it does not start by itself).
// window.tailoredMockCalls counts the calls per method, for checks driven from DevTools.
// Your Data's mock (notes, events, download, import) and its options: data/mock_your_data.js.

import { installYourDataMock } from './data/mock_your_data.js';
import { installTailorMock } from './tailor/mock_tailor.js'; // Tailor a résumé to a job ad
import { installAnalyticsMock } from './analytics/mock_analytics.js'; // Analytics
import { installImportMock } from './import/mock_import.js'; // Import a file
import { installSpotterMock } from './spotter/mock_spotter.js'; // Job Spotter
import { installLabelsMock } from './editor/mock_labels.js'; // keyword labels
import * as labelRules from './doc/labels.js'; // keyword labels
import { styleErrors } from './doc/typography.js'; // Typography: content.style

const DESKTOP = /^#desktop(&|$)/.test(window.location.hash);
const READY_TIMEOUT_MS = 30000;

let apiPromise = null;

function hasPywebview() {
  return Boolean(window.pywebview && window.pywebview.api && typeof window.pywebview.api.boot === 'function');
}

function waitForPywebview() {
  return new Promise((resolve, reject) => {
    if (hasPywebview()) {
      resolve(window.pywebview.api);
      return;
    }
    const timer = setTimeout(() => reject({ code: 'no_bridge', message: 'pywebview did not start' }), READY_TIMEOUT_MS);
    window.addEventListener('pywebviewready', function onReady() {
      if (!hasPywebview()) return;
      clearTimeout(timer);
      window.removeEventListener('pywebviewready', onReady);
      resolve(window.pywebview.api);
    });
  });
}

function getApi() {
  if (!apiPromise) {
    apiPromise = DESKTOP || hasPywebview() ? waitForPywebview() : Promise.resolve(createMock());
  }
  return apiPromise;
}

export function isMock() {
  return !DESKTOP && !hasPywebview();
}

// Read at once, without the bridge: whether to show the opening screen, and in which language
// (null when unknown). In the app they follow "#desktop&"; in the browser mock, the query string.
export function launchHints() {
  const raw = DESKTOP ? window.location.hash.slice('#desktop'.length) : window.location.search;
  const params = new URLSearchParams(raw.replace(/^[?&]/, ''));
  const lang = params.get('lang');
  const hints = { splash: params.get('splash') !== '0', lang: lang === 'en' || lang === 'fr' ? lang : null };
  // Browser mock only: ?splash_at=<ms> holds the opening screen at that moment, for screenshots.
  const at = DESKTOP ? null : params.get('splash_at');
  if (at !== null && /^\d+$/.test(at)) hints.freezeAt = Number(at);
  return hints;
}

// Resolves with the envelope's data; throws {code, message, data?} on error.
export async function call(method, ...args) {
  const api = await getApi();
  if (typeof api[method] !== 'function') {
    throw { code: 'internal', message: `unknown method ${method}` };
  }
  let envelope;
  try {
    envelope = await api[method](...args);
  } catch (exc) {
    throw { code: 'internal', message: String((exc && exc.message) || exc) };
  }
  if (!envelope || typeof envelope !== 'object') {
    throw { code: 'internal', message: 'empty reply' };
  }
  if (envelope.ok) return envelope.data;
  const error = envelope.error || {};
  const thrown = { code: error.code || 'internal', message: error.message || '' };
  if (error.data !== undefined) thrown.data = error.data;
  throw thrown;
}

// ---------------------------------------------------------------------------
// Browser mock: same envelopes and error codes as api.py, nothing persisted.

function createMock() {
  const params = new URLSearchParams(window.location.search);
  const MAX_NAME = 60;
  const ok = (data = null) => ({ ok: true, data });
  const fail = (code, message = code, data) => ({
    ok: false,
    error: data === undefined ? { code, message } : { code, message, data },
  });
  const now = () => new Date().toISOString();
  const uid = () => Math.random().toString(16).slice(2) + Date.now().toString(16);
  const later = (value, ms = 90) => new Promise((resolve) => setTimeout(() => resolve(value), ms));

  const db = { profiles: [], settings: {}, aiMode: 'auto', proposals: {}, tasks: {}, active: null, documents: [], seeded: {},
    sources: [], sourcePicks: 0, sourcesSeeded: {} };

  const claudeParam = params.get('claude') || 'off';
  const claude = {
    os_supported: params.get('os') !== 'old',
    installed: claudeParam !== 'absent',
    logged_in: claudeParam === 'on',
    auth_method: claudeParam === 'on' ? 'claude.ai' : null,
  };

  const nameKey = (name) => name.split(/\s+/).filter(Boolean).join(' ').toLowerCase();
  function cleanName(name) {
    const clean = String(name == null ? '' : name).trim();
    if (!clean) return [null, 'name_empty'];
    if (Array.from(clean).length > MAX_NAME) return [null, 'name_too_long'];
    return [clean, null];
  }
  const taken = (name, exceptId) => db.profiles.some((p) => p.id !== exceptId && nameKey(p.name) === nameKey(name));
  const sorted = () =>
    db.profiles.slice().sort((a, b) => {
      if (!a.last_opened_at !== !b.last_opened_at) return a.last_opened_at ? -1 : 1;
      return (b.last_opened_at || b.created_at).localeCompare(a.last_opened_at || a.created_at);
    });
  const copy = (value) => JSON.parse(JSON.stringify(value));

  if (params.get('seed')) {
    const day = 86400000;
    db.profiles.push(
      { id: uid(), name: 'Alex Martin', created_at: now(), last_opened_at: new Date(Date.now() - day).toISOString() },
      { id: uid(), name: 'Summer jobs', created_at: now(), last_opened_at: null }
    );
  }

  function aiState() {
    let mode = 'none';
    if (db.aiMode === 'copy_paste') mode = 'copy_paste';
    else if (claude.logged_in) mode = 'connected';
    return { mode, claude: { ...claude }, can_connect: claude.os_supported };
  }

  function systemLanguage() {
    const wanted = params.get('lang') || navigator.language || 'en';
    return wanted.toLowerCase().startsWith('fr') ? 'fr' : 'en';
  }

  let signInAfter = 0; // ?signin=late: status checks left before the pretend sign-in lands

  const owns = (profileId) => profileId === null || profileId === db.active;

  // ----- source files (same rules as source_files.py; nothing persisted, nothing copied) -----
  const SOURCE_KINDS = ['resume', 'letter'];
  const SAMPLE_SOURCES = [
    { name: 'Camille Durand - Résumé.docx', size: 48210 },
    { name: 'Camille Durand - Résumé 2026.pdf', size: 1536000 },
    { name: 'Camille Durand - Résumé.pages', size: 9400000 },
  ];
  const publicSource = ({ id, kind, original_name, extension, size, created_at }) => ({
    id, kind, original_name, extension, size, created_at,
  });
  // `fingerprint` stands for the content hash: the same one in the same zone is a duplicate.
  function addSource(kind, name, size, fingerprint, profileId = db.active) {
    const same = db.sources.find(
      (s) => s.profile_id === profileId && s.kind === kind && s.fingerprint === fingerprint
    );
    if (same) return ok({ ...publicSource(same), duplicate: true });
    const row = {
      id: uid(), profile_id: profileId, kind, original_name: name.trim().slice(0, 200),
      extension: name.slice(name.lastIndexOf('.')).toLowerCase(), size, created_at: now(), fingerprint,
    };
    db.sources.push(row);
    return ok({ ...publicSource(row), duplicate: false });
  }
  function seedSources() {
    if (params.get('sources') !== 'two' || db.sourcesSeeded[db.active]) return;
    db.sourcesSeeded[db.active] = true;
    const day = 86400000;
    SAMPLE_SOURCES.slice(0, 2).forEach((sample, i) => {
      addSource('resume', sample.name, sample.size, sample.name);
      db.sources[db.sources.length - 1].created_at = new Date(Date.now() - (2 - i) * day).toISOString();
    });
    addSource('letter', 'Lettre de motivation - Camille Durand.docx', 31800, 'letter-1');
    db.sources[db.sources.length - 1].created_at = new Date(Date.now() - 3 * day).toISOString();
    addSource('letter', 'Cover letter (draft).pdf', 212000, 'letter-2');
  }

  // ----- documents (same rules as documents.py; nothing persisted) -----
  const LANGS = ['en', 'fr'];
  const CATEGORIES = ['generic', 'specific', 'industry'];
  const META = ['category', 'company', 'role', 'industry'];
  const MAX_VERSIONS = 50;
  let samplePromise = null;
  const loadSample = () => {
    if (!samplePromise) {
      samplePromise = fetch('fixtures/sample_resume.json').then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      });
    }
    return samplePromise;
  };
  // Cover letters: the two invented sample letters, and the starter wording of a new letter.
  const fixtures = {};
  const loadFixture = (name) => {
    if (!fixtures[name]) {
      fixtures[name] = fetch(`fixtures/${name}.json`).then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      });
    }
    return fixtures[name];
  };
  let seedLabels = null; // keyword labels (set by installLabelsMock below)
  async function seedSample(profileId) {
    if (params.get('docs') === 'empty' || db.seeded[profileId]) return;
    db.seeded[profileId] = true;
    // Keyword labels: three groups and a few labels on the samples (?labels=none: none).
    const demo = await loadFixture('sample_labels').catch(() => null);
    const groupLanguage = params.get('lang') === 'fr' ? 'fr' : 'en';
    try {
      const content = copy(await loadSample());
      if (params.get('photo')) content.header.photo = 'photo-sample.png';
      if (seedLabels) seedLabels(profileId, [{ content, set: 'resume' }], demo, groupLanguage);
      addDocument(profileId, 'resume', 'Sample résumé (Camille Durand)', 'en', content, 'classic', { category: 'generic' });
    } catch (exc) {
      console.warn('[mock] sample résumé not loaded (serve ui/ over http):', exc);
    }
    // ?letters=empty: no sample letter. ?lang=fr: the French one is the most recent.
    if (params.get('letters') === 'empty') return;
    try {
      const order = params.get('lang') === 'fr' ? ['en', 'fr'] : ['fr', 'en'];
      for (const lang of order) {
        const letter = copy(await loadFixture(`sample_letter_${lang}`));
        if (seedLabels) seedLabels(profileId, [{ content: letter, set: `letter_${lang}` }], demo, groupLanguage);
        const title = lang === 'fr' ? 'Lettre exemple (Camille Durand)' : 'Sample letter (Camille Durand)';
        addDocument(profileId, 'letter', title, lang, letter, 'classic', { category: 'generic' });
      }
      if (params.get('letters') === 'many') await seedManyLetters(profileId);
    } catch (exc) {
      console.warn('[mock] sample letters not loaded (serve ui/ over http):', exc);
    }
  }
  // ?letters=many: about 40 more invented letters across six industries (and a few without
  // one), older than the samples, to see the Tailor screen's tone directory with a long list.
  const MANY_LETTERS = {
    'Shipping & Logistics': [['Kestrel Freight', 'Operations Analyst'], ['Brume Cargo', 'Chargée de flux'], ['Halyard Lines', 'Chartering Assistant'], ['Northwind Ports', 'Terminal Planner'], ['Tessel Shipping', 'Fleet Coordinator'], ['Corvane Logistics', 'Supply Chain Analyst'], ['Baliseur Transports', 'Responsable d\'exploitation']],
    'Banking & Finance': [['Calder Bank', 'Risk Associate'], ['Verlaine Capital', 'Analyste crédit'], ['Ostrander Partners', 'Junior Analyst'], ['Mistral Banque', 'Chargé d\'affaires'], ['Quayside Credit', 'Compliance Officer'], ['Ferrow Asset Management', 'Investment Associate']],
    'Energy': [['Orbis Energy', 'Business Analyst'], ['Solenne Énergies', 'Chef de projet'], ['Thornfield Power', 'Commercial Analyst'], ['Ardent Grid', 'Market Analyst'], ['Lumière Renouvelables', 'Chargée d\'études'], ['Pellan Wind', 'Project Coordinator']],
    'Consulting': [['Brightmoor Advisory', 'Associate Consultant'], ['Cabinet Vauclair', 'Consultant junior'], ['Halden & Rowe', 'Strategy Analyst'], ['Ostrea Conseil', 'Consultante'], ['Pike Lane Partners', 'Business Analyst'], ['Talmont Group', 'Research Associate'], ['Wexley Consulting', 'Operations Consultant']],
    'Agri-food': [['Moulins Bréval', 'Acheteur'], ['Greenfold Foods', 'Category Analyst'], ['Laiterie du Vercors', 'Chef de produit junior'], ['Harrow Farms', 'Supply Planner'], ['Coopérative Sillon', 'Chargée export']],
    'Software': [['Quillon Software', 'Product Analyst'], ['Nimbra Labs', 'Customer Success Manager'], ['Tessaract Data', 'Data Analyst'], ['Logiciels Aubrac', 'Chef de projet'], ['Pixel Harbor', 'Product Owner']],
  };
  async function seedManyLetters(profileId) {
    const content = { en: await loadFixture('sample_letter_en'), fr: await loadFixture('sample_letter_fr') };
    const hour = 3600000;
    let n = 0;
    const add = (title, meta) => {
      n += 1;
      const lang = /[éèàç]|Chargé|Chef|Acheteur|Consultant junior|Consultante|Analyste|Responsable/.test(`${title} ${meta.role || ''}`) ? 'fr' : 'en';
      const doc = addDocument(profileId, 'letter', title, lang, copy(content[lang]), 'classic', meta);
      doc.updated_at = doc.created_at = new Date(Date.now() - (n * 7 + 2) * hour).toISOString();
    };
    for (const industry of Object.keys(MANY_LETTERS)) {
      for (const [company, role] of MANY_LETTERS[industry]) add(`Letter ${company}`, { category: 'specific', company, role, industry });
    }
    for (const title of ['Open application (spring)', 'Candidature spontanée', 'Letter for a referral']) add(title, { category: 'generic' });
  }
  // letter_content.new_letter: placeholder wording, and the sender from a résumé when given.
  async function newLetter(language, header) {
    const words = (await loadFixture('letter_starter'))[language];
    const id = () => uid().slice(0, 8);
    const sender = { name: '', title: '', contacts: [] };
    if (header) {
      sender.name = String(header.name || '').slice(0, 200);
      sender.title = String(header.title || '').slice(0, 200);
      sender.contacts = (header.contacts || []).slice(0, 12).map((c) => ({ id: id(), type: c.type, label: c.label, url: c.url }));
    }
    return {
      schema: 1, kind: 'letter', language, sender,
      recipient: { lines: words.recipient.map((text) => ({ id: id(), text })) },
      place_date: words.place_date, subject: words.subject, greeting: words.greeting,
      paragraphs: words.paragraphs.map((text) => ({ id: id(), text, hidden: false })),
      closing: words.closing, signature: { name: sender.name },
    };
  }
  function addDocument(profileId, kind, title, language, content, template, meta = {}) {
    const stamp = now();
    const doc = {
      id: uid(), profile_id: profileId, kind, title, language, template, content,
      created_at: stamp, updated_at: stamp, category: null, company: null, role: null, industry: null,
      versions: [], ...meta,
    };
    db.documents.push(doc);
    return doc;
  }
  const summary = (doc) => {
    const { content, versions, profile_id, ...rest } = doc;
    return copy(rest);
  };
  const ownDocument = (id) => db.documents.find((d) => d.id === id && d.profile_id === db.active) || null;
  function cleanTitle(title) {
    const clean = typeof title === 'string' ? title.trim() : '';
    if (!clean) return [null, 'title_empty'];
    if (Array.from(clean).length > 120) return [null, 'title_too_long'];
    return [clean, null];
  }
  function cleanMeta(meta) {
    const out = {};
    for (const key of Object.keys(meta)) {
      if (!META.includes(key)) return [null, `unknown field ${key}`];
      const value = meta[key];
      if (value === null || value === undefined) continue;
      if (typeof value !== 'string') return [null, `${key} must be text`];
      const clean = value.trim();
      if (Array.from(clean).length > 120) return [null, `${key} is too long`];
      if (key === 'category' && clean && !CATEGORIES.includes(clean)) return [null, 'unknown category'];
      out[key] = clean || null;
    }
    return [out, null];
  }
  function contentErrors(content, kind = 'resume') {
    if (!content || typeof content !== 'object' || Array.isArray(content)) return ['content: must be an object'];
    const errors = [];
    if (content.schema !== 1) errors.push('schema: must be 1');
    if (content.kind !== kind) errors.push(`kind: must be '${kind}'`);
    if (!LANGS.includes(content.language)) errors.push('language: must be one of: en, fr');
    if (kind === 'letter') {
      // letter_content.validate's main rules
      if (!content.sender || typeof content.sender !== 'object') errors.push('sender: must be an object');
      if (!content.recipient || !Array.isArray(content.recipient.lines)) errors.push('recipient.lines: must be a list');
      for (const key of ['place_date', 'subject', 'greeting', 'closing']) {
        if (typeof content[key] !== 'string') errors.push(`${key}: must be text`);
        else if (content[key].length > 200) errors.push(`${key}: must be at most 200 characters`);
      }
      const paragraphs = content.paragraphs;
      if (!Array.isArray(paragraphs) || paragraphs.length < 1 || paragraphs.length > 12) errors.push('paragraphs: must have 1 to 12 items');
      else paragraphs.forEach((p, i) => {
        if (!p || typeof p.text !== 'string' || p.text.length > 2000 || typeof p.hidden !== 'boolean') errors.push(`paragraphs[${i}]: not usable`);
      });
      if (!content.signature || typeof content.signature.name !== 'string') errors.push('signature.name: must be text');
    } else {
      if (!content.header || typeof content.header !== 'object') errors.push('header: must be an object');
      if (!Array.isArray(content.sections)) errors.push('sections: must be a list');
    }
    errors.push(...styleErrors(content.style, kind)); // Typography
    // Keyword labels: only labels that hold (labels.py's check, in short).
    if (content.labels !== undefined) {
      if (!Array.isArray(content.labels)) errors.push('labels: must be a list');
      else if (labelRules.clean(content).dropped) errors.push('labels: a label does not match its text');
    }
    return errors;
  }
  const needProfile = () => (db.active ? null : fail('no_profile', 'Open a profile first'));

  // Same curve as tasks.display_fill in Python.
  const displayFill = (p) => (p <= 0.5 ? p * 1.6 : p < 0.8 ? 0.8 + (p - 0.5) * (0.2 / 0.3) : 1);
  const measured = Boolean(params.get('measured'));
  const runFor = measured ? 4200 : 2200;

  function taskView(task) {
    const elapsed = Date.now() - task.started;
    let status = task.status;
    let stage = 'ai.stage.sending';
    if (status === 'running' && elapsed > 1200) stage = 'ai.stage.reading_answer';
    if (status === 'running' && elapsed > runFor) {
      if (params.get('fail')) {
        task.status = 'failed';
        task.error = 'not_logged_in';
      } else {
        task.status = 'done';
        task.result = { ok: true, assistant: 'Mock', greeting: 'Hello from the mock.' };
      }
      status = task.status;
    }
    if (status !== 'running') stage = 'ai.stage.reading_answer';
    const states = { done: 'complete', failed: 'failed', interrupted: 'interrupted' };
    let progress = status === 'done' ? 1 : null;
    let state = states[status] || 'indeterminate';
    if (measured && status === 'running') {
      progress = Math.min(1, elapsed / (runFor - 600));
      state = progress >= 0.8 ? 'finishing' : 'running';
    }
    return {
      id: task.id,
      kind: task.kind,
      profile_id: task.profile_id,
      status,
      stage,
      progress,
      fill: progress === null ? 0 : displayFill(progress),
      state,
      result: task.result || null,
      error: task.error || null,
      input: task.input,
    };
  }

  function startTask(proposal) {
    const task = {
      id: uid(),
      kind: 'ai',
      profile_id: proposal.profile_id,
      status: 'running',
      started: Date.now(),
      input: { proposal_id: proposal.id },
    };
    db.tasks[task.id] = task;
    return task.id;
  }

  if (params.get('interrupted')) {
    const task = { id: uid(), kind: 'ai', profile_id: null, status: 'interrupted', started: Date.now(), input: { proposal_id: 'seed' } };
    db.tasks[task.id] = task;
    db.proposals.seed = { id: 'seed', profile_id: null, task: 'ping', payload: { language: 'en' }, status: 'pending', parsed: null };
  }
  const interruptedList = () =>
    Object.values(db.tasks)
      .filter((task) => task.status === 'interrupted' && owns(task.profile_id))
      .map((task) => taskView(task));

  function findTask(id) {
    const task = db.tasks[id];
    return task && owns(task.profile_id) ? task : null;
  }

  function parsePaste(text) {
    const source = String(text || '');
    if (!source.trim()) return [null, ['Nothing was pasted.']];
    const fenced = source.match(/```[a-z]*\s*([\s\S]*?)```/i);
    try {
      const value = JSON.parse(fenced ? fenced[1] : source);
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        return [null, ['The answer must be a JSON object: expected an object.']];
      }
      const missing = ['ok', 'assistant', 'greeting'].filter((k) => !(k in value));
      if (missing.length) return [null, missing.map((k) => `$: missing required key '${k}'`)];
      return [value, []];
    } catch (exc) {
      return [null, ['The answer could not be read as JSON.']];
    }
  }

  const api = {
    boot() {
      db.active = null;
      return ok({
        version: '0.1.0',
        language: db.settings.language || systemLanguage(),
        theme: db.settings.theme || 'system',
        splash: 'splash' in db.settings ? db.settings.splash : params.get('splash') !== '0',
        profiles: copy(sorted()),
        active_profile: null,
        ai: aiState(),
        interrupted: interruptedList(),
        data_dir: '~/Library/Application Support/Tailored CV + CL (mock)',
        tour_due: db.settings.tour_version !== '0.1.0' && params.get('tour') !== '0', // Welcome tour
      });
    },
    profiles_list: () => ok(copy(sorted())),
    profile_create(name) {
      const [clean, code] = cleanName(name);
      if (code) return fail(code);
      if (taken(clean)) return fail('name_taken');
      const profile = { id: uid(), name: clean, created_at: now(), last_opened_at: null };
      db.profiles.push(profile);
      return ok(copy(profile));
    },
    async profile_open(id) {
      const profile = db.profiles.find((p) => p.id === id);
      if (!profile) return fail('not_found');
      profile.last_opened_at = now();
      db.active = id;
      await seedSample(id);
      return ok({ profile: copy(profile), interrupted: interruptedList() });
    },
    profile_rename(id, name) {
      const profile = db.profiles.find((p) => p.id === id);
      if (!profile) return fail('not_found');
      const [clean, code] = cleanName(name);
      if (code) return fail(code);
      if (taken(clean, id)) return fail('name_taken');
      profile.name = clean;
      return ok(copy(profile));
    },
    profile_delete(id, typed) {
      const profile = db.profiles.find((p) => p.id === id);
      if (!profile) return fail('not_found');
      if (String(typed == null ? '' : typed).trim() !== profile.name) return fail('confirm_mismatch');
      db.profiles = db.profiles.filter((p) => p.id !== id);
      db.documents = db.documents.filter((d) => d.profile_id !== id);
      db.sources = db.sources.filter((s) => s.profile_id !== id);
      if (db.active === id) db.active = null;
      return ok(null);
    },
    documents_list(kind) {
      if (needProfile()) return needProfile();
      if (kind !== 'resume' && kind !== 'letter') return fail('bad_request');
      const rows = db.documents.map((d, i) => [d, i]).filter(([d]) => d.profile_id === db.active && d.kind === kind);
      rows.sort(([a, i], [b, j]) => b.updated_at.localeCompare(a.updated_at) || j - i);
      return ok(rows.map(([d]) => summary(d)));
    },
    document_get(id) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (doc && params.get('repaired') && doc.title.startsWith('Sample')) {
        return ok({ ...summary(doc), content: copy(doc.content), repair_notes: ['sections[3].type: unknown type "hobbies", kept as custom'] });
      }
      return doc ? ok({ ...summary(doc), content: copy(doc.content) }) : fail('not_found');
    },
    async document_create(kind, title, language, fromResumeId = null) {
      if (needProfile()) return needProfile();
      if ((kind !== 'resume' && kind !== 'letter') || !LANGS.includes(language)) return fail('bad_request');
      const [clean, code] = cleanTitle(title);
      if (code) return fail(code);
      if (kind === 'letter') {
        let header = null;
        if (fromResumeId !== null && fromResumeId !== undefined) {
          const source = ownDocument(fromResumeId);
          if (!source) return fail('not_found');
          if (source.kind !== 'resume') return fail('bad_request');
          header = copy(source.content.header);
        }
        return ok(summary(addDocument(db.active, kind, clean, language, await newLetter(language, header), 'classic')));
      }
      if (fromResumeId !== null && fromResumeId !== undefined) return fail('bad_request');
      const fr = language === 'fr';
      const section = (type, name) => ({ id: uid().slice(0, 8), type, title: name, visible: true, entries: [] });
      const content = {
        schema: 1, kind: 'resume', language,
        header: { name: '', title: '', contacts: [], photo: null },
        sections: [
          section('summary', fr ? 'Profil' : 'Summary'),
          section('experience', fr ? 'Expérience' : 'Experience'),
          section('education', fr ? 'Formation' : 'Education'),
          section('skills', fr ? 'Compétences' : 'Skills'),
        ],
      };
      return ok(summary(addDocument(db.active, kind, clean, language, content, 'classic')));
    },
    document_save(id, content, template, note = null) {
      if (needProfile()) return needProfile();
      if (params.get('save') === 'fail') {
        return fail('invalid_content', 'sections[1].entries[0].title: longer than 200 characters', { errors: ['mock failure'] });
      }
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      const errors = contentErrors(content, doc.kind);
      if (errors.length) return fail('invalid_content', errors.join('; '), { errors });
      if (typeof template !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(template)) return fail('bad_request');
      const stamp = now();
      doc.content = copy(content);
      doc.template = template;
      doc.language = content.language;
      doc.updated_at = stamp;
      const clean = typeof note === 'string' ? note.trim().slice(0, 200) : '';
      doc.versions.push({ id: uid(), note: clean || null, created_at: stamp, template, content: copy(content) });
      if (doc.versions.length > MAX_VERSIONS) doc.versions.splice(0, doc.versions.length - MAX_VERSIONS);
      return ok(summary(doc));
    },
    document_rename(id, title) {
      if (needProfile()) return needProfile();
      const [clean, code] = cleanTitle(title);
      if (code) return fail(code);
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      doc.title = clean;
      return ok(summary(doc));
    },
    document_duplicate(id, title) {
      if (needProfile()) return needProfile();
      const [clean, code] = cleanTitle(title);
      if (code) return fail(code);
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      const meta = Object.fromEntries(META.map((k) => [k, doc[k]]));
      return ok(summary(addDocument(db.active, doc.kind, clean, doc.language, copy(doc.content), doc.template, meta)));
    },
    document_delete(id) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      db.documents = db.documents.filter((d) => d !== doc);
      return ok(null);
    },
    document_set_meta(id, meta) {
      if (needProfile()) return needProfile();
      if (!meta || typeof meta !== 'object' || Array.isArray(meta)) return fail('invalid_meta');
      const [clean, problem] = cleanMeta(meta);
      if (problem) return fail('invalid_meta', problem);
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      Object.assign(doc, clean);
      return ok(summary(doc));
    },
    document_versions(id) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      return ok(doc.versions.slice().reverse().map(({ id: vid, note, created_at }) => ({ id: vid, note, created_at })));
    },
    document_version_get(id, versionId) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      const version = doc.versions.find((v) => v.id === versionId);
      if (!version) return fail('not_found');
      return ok(copy(version));
    },
    // ---- source files: "Choose a file" has no Mac file window here, so it picks invented samples ----
    source_choose(kind) {
      if (needProfile()) return needProfile();
      if (!SOURCE_KINDS.includes(kind)) return fail('bad_request');
      const mode = params.get('source');
      if (mode && mode !== 'slow') return fail(mode === 'cancel' ? 'cancelled' : mode);
      seedSources();
      const sample = SAMPLE_SOURCES[db.sourcePicks % SAMPLE_SOURCES.length];
      db.sourcePicks += 1;
      return later(addSource(kind, sample.name, sample.size, sample.name), mode === 'slow' ? 4000 : 0);
    },
    source_add_dropped(kind, name, dataBase64) {
      if (needProfile()) return needProfile();
      if (!SOURCE_KINDS.includes(kind) || typeof name !== 'string') return fail('bad_request');
      const clean = name.split('/').pop();
      if (!/\.(docx|pdf|pages)$/i.test(clean)) return fail('bad_type');
      if (typeof dataBase64 !== 'string' || /[^A-Za-z0-9+/=]/.test(dataBase64)) return fail('bad_payload');
      const size = Math.floor((dataBase64.replace(/=+$/, '').length * 3) / 4);
      if (size > 25 * 1024 * 1024) return fail('too_big');
      if (!size) return fail('empty_file');
      return addSource(kind, clean, size, clean + ':' + dataBase64.slice(0, 64));
    },
    source_list() {
      if (needProfile()) return needProfile();
      seedSources();
      return ok(db.sources.filter((s) => s.profile_id === db.active).map(publicSource).reverse());
    },
    source_delete(id) {
      if (needProfile()) return needProfile();
      const found = db.sources.find((s) => s.id === id && s.profile_id === db.active);
      if (!found) return fail('not_found');
      db.sources = db.sources.filter((s) => s !== found);
      return ok(null);
    },
    source_reveal(id) {
      if (needProfile()) return needProfile();
      if (!db.sources.some((s) => s.id === id && s.profile_id === db.active)) return fail('not_found');
      console.info('[mock] would show the file in Finder');
      return ok(null);
    },
    // Welcome tour: skipped or finished in this version
    tour_mark_seen() {
      db.settings.tour_version = '0.1.0';
      return ok({ tour_due: false });
    },
    settings_set(key, value) {
      const allowed = { language: ['en', 'fr'], theme: ['light', 'dark', 'system'], splash: [true, false] }[key];
      if (!allowed || !allowed.includes(value)) return fail('bad_setting');
      db.settings[key] = value;
      return ok({ key, value });
    },
    ai_status() {
      if (signInAfter > 0) {
        signInAfter -= 1;
        if (signInAfter === 0) {
          claude.logged_in = true;
          claude.auth_method = 'claude.ai';
        }
      }
      return ok(aiState());
    },
    ai_connect_claude() {
      if (!claude.os_supported) return fail('unsupported_os');
      if (!claude.installed) return fail('not_installed');
      const signin = params.get('signin');
      if (signin === 'never') return ok(null);
      if (signin === 'late') {
        signInAfter = 2;
        return ok(null);
      }
      claude.logged_in = true; // pretend the Terminal sign-in worked
      claude.auth_method = 'claude.ai';
      return ok(null);
    },
    ai_set_mode(mode) {
      if (mode !== 'auto' && mode !== 'copy_paste') return fail('bad_mode');
      db.aiMode = mode;
      return ok(aiState());
    },
    ai_prepare(task, payload) {
      if (task !== 'ping') return fail('bad_task');
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return fail('bad_payload');
      const { mode } = aiState();
      if (mode === 'none') return fail('no_ai');
      const proposal = { id: uid(), profile_id: db.active, task, payload, status: 'pending', parsed: null };
      db.proposals[proposal.id] = proposal;
      const sent = Object.keys(payload)
        .filter((k) => payload[k] !== null && payload[k] !== '')
        .map((k) => ({ label_key: `ai.sent.${k}`, chars: String(payload[k]).length }));
      return ok({
        proposal_id: proposal.id,
        prompt: `(mock prompt)\n\n${JSON.stringify(payload, null, 2)}\n\nAnswer with one JSON object inside a \`\`\`json code block and nothing else.`,
        sent,
        mode,
      });
    },
    ai_run(proposalId) {
      const proposal = db.proposals[proposalId];
      if (!proposal || !owns(proposal.profile_id)) return fail('not_found');
      return ok({ task_id: startTask(proposal) });
    },
    ai_submit_answer(proposalId, text) {
      const proposal = db.proposals[proposalId];
      if (!proposal || !owns(proposal.profile_id)) return fail('not_found');
      const [value, errors] = parsePaste(text);
      if (!value) {
        const correction = `Your previous answer could not be used. Please fix these problems:\n${errors
          .map((e) => `- ${e}`)
          .join('\n')}`;
        return fail('bad_answer', errors.join('\n'), { errors, correction });
      }
      proposal.parsed = value;
      return ok({ value });
    },
    task_get(id) {
      const task = findTask(id);
      return task ? ok(taskView(task)) : fail('not_found');
    },
    task_retry(id) {
      const task = findTask(id);
      if (!task) return fail('not_found');
      const view = taskView(task);
      if (view.status === 'running') return fail('task_running');
      if (view.status === 'done') return fail('not_retryable');
      delete db.tasks[id];
      return ok({ task_id: startTask(db.proposals[task.input.proposal_id] || { id: null, profile_id: task.profile_id }) });
    },
    task_discard(id) {
      const task = findTask(id);
      if (!task) return fail('not_found');
      if (taskView(task).status === 'running') return fail('task_running');
      delete db.tasks[id];
      return ok(null);
    },
    selfcheck() {
      return ok({
        macos: params.get('os') === 'old' ? '11.7.10' : '15.5',
        arch: params.get('os') === 'old' ? 'x86_64' : 'arm64',
        python: '3.9.13',
        pywebview: '6.2.1',
        data_dir: '~/Library/Application Support/Tailored CV + CL (mock)',
        db_ok: true,
        claude: { ...claude },
        pdf_export: params.get('pdf') === 'fail'
          ? { ok: false, pages: 0, page_size: null, error: 'print_failed' }
          : { ok: true, pages: 3, page_size: [595, 842], error: null },
      });
    },
    export_pdf_proof() {
      if (params.get('pdf') === 'fail') {
        return fail('export_failed', 'print_failed: the print operation returned no file');
      }
      if (params.get('pdf') === 'wrong') {
        return fail('export_failed', 'The PDF came out wrong: it has 2 pages, first page 595.28 x 841.89 pt; expected 3 pages of 595 x 842 pt.');
      }
      return ok({ path: '~/Library/Application Support/Tailored CV + CL (mock)/files/pdf-proof.pdf', pages: 3, page_size: [595, 842] });
    },
    copy_text(text) {
      if (typeof text !== 'string') return fail('bad_request');
      if (text.length > 2000000) return fail('too_long');
      // No system clipboard from the mock: the interface falls back to its own ways to copy.
      return fail('copy_failed', 'mock: no system clipboard');
    },
    // ----- résumé rendering (same codes as api.py) -----
    document_photo(id, name = null) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc || doc.kind !== 'resume' || !(name || doc.content.header.photo)) return fail('not_found'); // a letter has none
      return ok({ data_url: mockPortrait() });
    },
    // ?photo_choose=cancel|<error code>: the photo window is cancelled or fails; otherwise it
    // gives the invented portrait under a new name.
    document_photo_choose(id) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      if (doc.kind !== 'resume') return fail('bad_request');
      const mode = params.get('photo_choose');
      if (mode === 'cancel') return ok({ cancelled: true });
      if (mode) return fail(mode);
      return ok({ name: `photo-${uid().slice(0, 8)}.png`, data_url: mockPortrait() });
    },
    document_photo_add_dropped(id, name, dataBase64) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      if (doc.kind !== 'resume' || typeof name !== 'string') return fail('bad_request');
      if (!/\.(png|jpe?g|heic)$/i.test(name)) return fail('photo_unreadable');
      if (typeof dataBase64 !== 'string' || !dataBase64 || /[^A-Za-z0-9+/=]/.test(dataBase64)) return fail('bad_payload');
      return ok({ name: `photo-${uid().slice(0, 8)}.png`, data_url: mockPortrait() });
    },
    document_export_pdf(id, paper = 'A4') {
      if (!['A4', 'Letter'].includes(paper)) return fail('bad_request', 'Unknown paper size');
      if (needProfile()) return needProfile();
      const doc = ownDocument(id);
      if (!doc) return fail('not_found');
      if (params.get('pdf') === 'fail') return fail('export_failed', 'The PDF could not be made: mock failure');
      const name = doc.title.replace(/[^\p{L}\p{N} _-]/gu, '').replace(/\s+/g, ' ').trim().slice(0, 60) || 'resume';
      return ok({ path: `~/Library/Application Support/Tailored CV + CL (mock)/files/exports/${name}.pdf`, pages: doc.kind === 'letter' ? 1 : 2 });
    },
    // ----- the Résumé Editor (same codes as api.py) -----
    document_reveal_export(path) {
      if (needProfile()) return needProfile();
      if (typeof path !== 'string' || !/\/exports\/[^/]+\.pdf$/.test(path)) return fail('bad_request');
      console.info('[mock] would show in Finder', path);
      return ok(null);
    },
    editor_set_unsaved(unsaved) {
      db.editorUnsaved = unsaved === true;
      return ok(null);
    },
    app_quit() {
      console.info('[mock] the app would quit now');
      return ok(null);
    },
    open_external(target) {
      const urls = {
        claude: 'https://claude.ai/new',
        chatgpt: 'https://chatgpt.com/',
        claude_code_install: 'https://code.claude.com/docs/en/setup',
      };
      if (!Object.prototype.hasOwnProperty.call(urls, target)) return fail('bad_target');
      console.info('[mock] would open', urls[target]);
      return ok(null);
    },
  };

  // An invented portrait for ?photo=1: a head and shoulders in warm tones, drawn once.
  let portrait = null;
  function mockPortrait() {
    if (portrait) return portrait;
    const canvas = document.createElement('canvas');
    canvas.width = 240;
    canvas.height = 240;
    const g = canvas.getContext('2d');
    const sky = g.createLinearGradient(0, 0, 0, 240);
    sky.addColorStop(0, '#C9B8A3');
    sky.addColorStop(1, '#8E7A66');
    g.fillStyle = sky;
    g.fillRect(0, 0, 240, 240);
    g.fillStyle = '#3B2C22';
    g.beginPath();
    g.ellipse(120, 250, 92, 70, 0, Math.PI, 2 * Math.PI);
    g.fill();
    g.fillStyle = '#E6C7A8';
    g.beginPath();
    g.ellipse(120, 104, 44, 52, 0, 0, 2 * Math.PI);
    g.fill();
    g.fillStyle = '#4A3326';
    g.beginPath();
    g.ellipse(120, 78, 48, 34, 0, Math.PI, 2 * Math.PI);
    g.fill();
    portrait = canvas.toDataURL('image/png');
    return portrait;
  }

  installYourDataMock(api, { db, params, ok, fail, now, uid, copy, needProfile, aiState, addDocument, ownDocument, summary });
  // Tailor a résumé to a job ad (its options: tailor/mock_tailor.js)
  installTailorMock(api, { db, params, ok, fail, now, uid, copy, needProfile, aiState, addDocument, ownDocument, summary });
  // Analytics: applications and figures (its option: analytics/mock_analytics.js)
  installAnalyticsMock(api, { db, params, ok, fail, now, uid, copy, needProfile, addDocument });
  // Import a file into an editable document (its options: import/mock_import.js)
  installImportMock(api, { db, params, ok, fail, uid, copy, needProfile, aiState, addDocument, summary });
  // Job Spotter: invented offers (its options: spotter/mock_spotter.js)
  installSpotterMock(api, { db, params, ok, fail, now, uid, copy, needProfile, aiState, addDocument, ownDocument, summary });
  // Keyword labels: groups, view, Suggest labels (editor/mock_labels.js)
  seedLabels = installLabelsMock(api, { db, params, ok, fail, uid, needProfile, aiState, copy });

  // Every mock answer arrives a moment later, like the real bridge.
  const delayed = {};
  const counts = {};
  window.tailoredMockCalls = counts;
  for (const name of Object.keys(api)) {
    delayed[name] = (...args) => {
      counts[name] = (counts[name] || 0) + 1;
      return later(api[name](...args));
    };
  }
  // The JS tests wrap a method here (a slower save, a failing one); never in the app.
  window.tailoredMock = delayed;
  console.info('[Tailored CV + CL] No Python bridge: using the in-memory browser mock.');
  return delayed;
}
