// SOURCE OF TRUTH: src/tailored/analytics.py (the counting rules and every figure) and
// src/tailored/applications.py (the checks). This file only imitates them so the Analytics view
// can be previewed in a browser; when a rule changes there, change it here to match.
//
// Browser mock for Analytics (see bridge.js): applications and the figures, with the same
// envelopes, error codes and rules as applications.py and analytics.py. Invented data only:
// each profile opens with about 140 applications over the last year (9 industries, 20 roles),
// with bursts and quiet weeks, and the documents made for them. The data comes from a fixed
// seed, so every run looks the same. Nothing is persisted.
// Query option: ?analytics=empty (profiles start with no applications and no documents made).

const STATUSES = ['draft', 'sent', 'reply', 'interview', 'offer', 'rejected'];
const FIELDS = ['company', 'role', 'industry', 'language', 'resume_document_id', 'letter_document_id', 'status', 'sent_on'];
const ANSWERED = ['reply', 'interview', 'offer', 'rejected'];
const DOC_KINDS = { document_created: 'created', resume_tailored: 'tailored', document_exported: 'exported', letter_tailored: 'tailored' };
const MAX_TEXT = 120;

const INDUSTRIES = [
  ['Industrial equipment', 9], ['Banking', 7], ['Retail', 6], ['Logistics', 5], ['Software', 5],
  ['Food and drink', 3], ['Energy', 3], ['Healthcare', 2], ['Public sector', 1],
];
const ROLES = [
  'Export Sales Manager', 'Key Account Manager', 'Data Analyst', 'Business Analyst', 'Area Sales Manager',
  'Sales Engineer', 'Risk Analyst', 'Supply Chain Analyst', 'Product Owner', 'Customer Success Manager',
  'Category Manager', 'Project Manager', 'Business Developer', 'Pricing Analyst', 'Operations Manager',
  'Buyer', 'Account Executive', 'Market Analyst', 'Partnership Manager', 'Inside Sales Representative',
];
const COMPANY_PARTS = [
  ['Nordvik', 'Brightfield', 'Contoso', 'Northwind', 'Fabrikam', 'Larkspur', 'Tailspin', 'Woodgrove', 'Alpine', 'Bluewater',
    'Coho', 'Fourth Coffee', 'Litware', 'Proseware', 'Adatum', 'Lucerne', 'Margie', 'Wingtip', 'Humongous', 'Trey'],
  ['Pumps', 'Systems', 'Bank', 'Retail', 'Logistics', 'Foods', 'Energy', 'Health', 'Software', 'Partners'],
];

// mulberry32: a tiny seeded generator (the same invented year on every run)
function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let x = Math.imul(a ^ (a >>> 15), 1 | a);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

const pad = (n) => String(n).padStart(2, '0');
export const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const localDay = (stamp) => {
  const d = new Date(String(stamp).replace(/(\.\d{3})\d+/, '$1'));
  return isFinite(d.getTime()) ? isoDay(d) : null;
};
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const parseDay = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso));
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return isoDay(d) === iso ? d : null;
};
const monday = (d) => addDays(d, -((d.getDay() + 6) % 7));
const ratio = (part, whole) => Math.round((part / whole) * 10000) / 10000;
const squash = (s) => String(s).split(/\s+/).filter(Boolean).join(' ');

// Same as applications.group_labels: case and spaces aside, most used spelling, most used first.
function groupLabels(values) {
  const groups = new Map();
  for (const value of values) {
    const clean = typeof value === 'string' ? squash(value) : '';
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (!groups.has(key)) groups.set(key, new Map());
    const spellings = groups.get(key);
    spellings.set(clean, (spellings.get(clean) || 0) + 1);
  }
  const out = [];
  for (const [key, spellings] of groups) {
    const label = [...spellings.keys()].sort((a, b) => spellings.get(b) - spellings.get(a) || (a < b ? -1 : a > b ? 1 : 0))[0];
    out.push({ key, label, count: [...spellings.values()].reduce((s, n) => s + n, 0) });
  }
  out.sort((a, b) => b.count - a.count || a.label.toLowerCase().localeCompare(b.label.toLowerCase()) || (a.label < b.label ? -1 : 1));
  return out;
}

// env: { db, params, ok, fail, now, uid, copy, needProfile, addDocument }
export function installAnalyticsMock(api, env) {
  const { db, params, ok, fail, now, uid, copy, needProfile } = env;
  db.applications = [];
  const seededFor = {};

  const invalid = (field, message) => fail('invalid', message, { field });

  function seed(pid) {
    if (seededFor[pid] || params.get('analytics') === 'empty') return;
    seededFor[pid] = true;
    const random = seeded(20261208);
    const pick = (list) => list[Math.floor(random() * list.length)];
    const weighted = INDUSTRIES.flatMap(([name, weight]) => Array(weight).fill(name));
    const today = new Date();
    const sample = db.documents.find((d) => d.profile_id === pid && d.kind === 'resume' && d.content);
    const at = (day, hour) => { // never later than now
      const when = new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour, Math.floor(random() * 60));
      return new Date(Math.min(when.getTime(), Date.now() - 60000)).toISOString();
    };
    let made = 0;
    for (let back = 364; back >= 0; back -= 1) {
      const day = addDays(today, -back);
      const week = Math.floor(back / 7);
      // bursts (a job hunt in spring and in autumn), quiet weeks (holidays), lighter weekends
      const burst = (week >= 30 && week <= 36) || (week >= 6 && week <= 10) || week === 0;
      const quiet = (week >= 20 && week <= 24) || week === 44 || week === 45;
      const weekend = day.getDay() === 0 || day.getDay() === 6;
      let chance = burst ? 0.85 : quiet ? 0.02 : 0.3;
      if (weekend) chance *= 0.3;
      if (random() >= chance) continue;
      const count = burst && random() < 0.45 ? 2 + Math.floor(random() * 2) : 1;
      for (let i = 0; i < count; i += 1) {
        const industry = pick(weighted);
        const role = ROLES[Math.min(ROLES.length - 1, Math.floor(random() ** 1.6 * ROLES.length))];
        const company = `${pick(COMPANY_PARTS[0])} ${pick(COMPANY_PARTS[1])}`;
        const language = random() < 0.62 ? 'fr' : 'en';
        const title = `${company} - ${role}`;
        let docId = `mock-doc-${made}`;
        if (sample) { // a real (invented) résumé, so the lists and the editor can open it
          const content = copy(sample.content);
          content.language = language;
          const doc = env.addDocument(pid, 'resume', title, language, content, 'classic', { category: 'specific', company, role, industry });
          doc.created_at = doc.updated_at = at(day, 9 + i);
          docId = doc.id;
        }
        db.events.push({ id: uid(), profile_id: pid, kind: random() < 0.5 ? 'resume_tailored' : 'document_created', ref_id: docId, data: { title }, created_at: at(day, 9 + i) });
        if (random() < 0.7) db.events.push({ id: uid(), profile_id: pid, kind: 'document_exported', ref_id: docId, data: { file: `${title}.pdf`, path: `~/Documents/${title}.pdf`, exists: true }, created_at: at(day, 10 + i) });
        if (random() < 0.12) continue; // made, then not sent
        const age = back;
        const r = random();
        let status = 'sent';
        if (age > 10) status = r < 0.42 ? 'sent' : r < 0.62 ? 'rejected' : r < 0.84 ? 'reply' : r < 0.96 ? 'interview' : 'offer';
        else if (r < 0.15) status = 'reply';
        db.applications.push({
          id: uid(), profile_id: pid, job_ad_id: null, company, role, industry, language,
          resume_document_id: docId, letter_document_id: null,
          status, sent_on: isoDay(day), created_at: at(day, 11 + i), updated_at: at(day, 11 + i),
        });
        made += 1;
      }
    }
    // two drafts made by tailorings this week, not sent yet
    for (const [company, role, industry] of [['Larkspur Energy', 'Pricing Analyst', 'Energy'], ['Nordvik Pumps', 'Export Sales Manager', 'Industrial equipment']]) {
      db.applications.push({
        id: uid(), profile_id: pid, job_ad_id: null, company, role, industry, language: 'en',
        resume_document_id: null, letter_document_id: null, status: 'draft', sent_on: null, created_at: now(), updated_at: now(),
      });
    }
  }

  function docOf(id) {
    return db.documents.find((d) => d.id === id && d.profile_id === db.active) || null;
  }
  function link(id) {
    if (!id) return null;
    const doc = docOf(id);
    return { id, title: doc ? doc.title : null, removed: !doc };
  }
  function publicApp(a) {
    const { profile_id, resume_document_id, letter_document_id, ...rest } = a;
    return { ...copy(rest), resume: link(resume_document_id), letter: link(letter_document_id) };
  }
  const mine = () => db.applications.filter((a) => a.profile_id === db.active);
  const own = (id) => db.applications.find((a) => a.id === id && a.profile_id === db.active) || null;
  const newestFirst = (list) =>
    list.slice().sort((a, b) => (a.sent_on === null) !== (b.sent_on === null) ? (a.sent_on === null ? -1 : 1)
      : (b.sent_on || '').localeCompare(a.sent_on || '') || b.created_at.localeCompare(a.created_at));
  function log(kind, a) {
    db.events.push({ id: uid(), profile_id: db.active, kind, ref_id: a.id, data: { company: a.company, role: a.role, status: a.status }, created_at: now() });
  }

  // The checks of applications.py, with the same fields and plain messages.
  function clean(given, current = null) {
    if (!given || typeof given !== 'object' || Array.isArray(given)) return { error: fail('bad_request', 'The fields must be an object') };
    const unknown = Object.keys(given).filter((k) => !FIELDS.includes(k));
    if (unknown.length) return { error: fail('invalid', `These fields cannot be set: ${unknown.join(', ')}`, { field: null }) };
    const out = {};
    for (const key of Object.keys(given)) {
      const value = given[key];
      if (['company', 'role', 'industry'].includes(key)) {
        if (value !== null && value !== undefined && typeof value !== 'string') return { error: invalid(key, `The ${key} must be text`) };
        const text = squash(value || '');
        if (text.length > MAX_TEXT) return { error: invalid(key, `The ${key} can be at most ${MAX_TEXT} characters`) };
        out[key] = text || null;
      } else if (key === 'language') {
        if (value && value !== 'en' && value !== 'fr') return { error: invalid(key, 'The language must be English or French') };
        out[key] = value || null;
      } else if (key === 'status') {
        if (!STATUSES.includes(value)) return { error: invalid(key, 'Choose one of the listed statuses') };
        out[key] = value;
      } else if (key === 'sent_on') {
        if (value === null || value === undefined || value === '') out[key] = null;
        else {
          const day = parseDay(value);
          if (!day) return { error: invalid(key, 'Give the date sent as a calendar date') };
          if (value > isoDay(new Date())) return { error: invalid(key, 'The date sent cannot be in the future') };
          out[key] = value;
        }
      } else {
        const kind = key === 'resume_document_id' ? 'resume' : 'letter';
        // the id the application already holds is kept, even when that document was deleted
        if (value && current && value === current[key]) {
          out[key] = value;
          continue;
        }
        if (value) {
          const doc = docOf(value);
          if (!doc || doc.kind !== kind) return { error: invalid(key, `Choose a ${kind === 'resume' ? 'résumé' : 'letter'} of this profile`) };
        }
        out[key] = value || null;
      }
    }
    return { fields: out };
  }
  // The company-or-job-title rule applies to what the user types (create, and update of those fields).
  const unnamed = (record) => (!record.company && !record.role ? invalid('company', 'Give the company or the job title') : null);
  function settle(record) {
    if (record.status === 'draft') record.sent_on = null;
    else if (!record.sent_on) record.sent_on = isoDay(new Date());
    return null;
  }

  // ----- the figures (analytics.compute) -----
  function compute() {
    const today = new Date();
    const todayIso = isoDay(today);
    const start = monday(addDays(today, -364));
    const startIso = isoDay(start);
    const produced = new Set();
    const ever = new Set();
    for (const e of db.events) {
      if (e.profile_id !== db.active || !(e.kind in DOC_KINDS)) continue;
      const day = localDay(e.created_at);
      const ref = e.ref_id || `event:${e.id}`;
      produced.add(`${day}|${ref}`);
      ever.add(ref);
    }
    const docDays = {};
    for (const key of produced) {
      const day = key.split('|')[0];
      docDays[day] = (docDays[day] || 0) + 1;
    }
    const sent = newestFirst(mine().filter((a) => a.status !== 'draft' && a.sent_on));
    const appDays = {};
    for (const a of sent) appDays[a.sent_on] = (appDays[a.sent_on] || 0) + 1;
    const inRange = (counts) => Object.fromEntries(Object.keys(counts).sort().filter((d) => d >= startIso && d <= todayIso).map((d) => [d, counts[d]]));
    const calDocs = inRange(docDays);
    const calApps = inRange(appDays);
    const weekStart = monday(today);
    const weekly = [];
    for (let i = 11; i >= 0; i -= 1) {
      const first = addDays(weekStart, -7 * i);
      const from = isoDay(first);
      const to = isoDay(addDays(first, 7));
      weekly.push({ week_start: from, count: Object.keys(appDays).filter((d) => d >= from && d < to).reduce((s, d) => s + appDays[d], 0) });
    }
    const sum = (from) => Object.keys(appDays).filter((d) => d >= from && d <= todayIso).reduce((s, d) => s + appDays[d], 0);
    const window = sent.slice(0, 100);
    const size = window.length;
    const ranking = (field) => {
      const groups = groupLabels(window.map((a) => a[field]));
      const filled = groups.reduce((s, g) => s + g.count, 0);
      return { items: groups.slice(0, 5).map((g) => ({ label: g.label, count: g.count, share: ratio(g.count, size) })), not_set: size - filled };
    };
    const count = (status) => window.filter((a) => a.status === status).length;
    const answered = window.filter((a) => ANSWERED.includes(a.status)).length;
    const languages = { en: 0, fr: 0, other: 0 };
    for (const a of window) languages[a.language === 'en' || a.language === 'fr' ? a.language : 'other'] += 1;
    const byIndustry = groupLabels(window.map((a) => a.industry)).filter((g) => g.count >= 5).map((g) => {
      const replied = window.filter((a) => a.industry && squash(a.industry).toLowerCase() === g.key && ANSWERED.includes(a.status)).length;
      return { label: g.label, count: g.count, replied, rate: ratio(replied, g.count) };
    }).sort((a, b) => b.rate - a.rate || b.count - a.count || a.label.localeCompare(b.label));
    const weekdays = [0, 0, 0, 0, 0, 0, 0];
    for (const counts of [calDocs, calApps]) {
      for (const d of Object.keys(counts)) weekdays[(parseDay(d).getDay() + 6) % 7] += counts[d];
    }
    const active = new Set([...Object.keys(docDays), ...Object.keys(appDays)]);
    let longest = 0;
    for (const d of active) {
      if (active.has(isoDay(addDays(parseDay(d), -1)))) continue;
      let n = 1;
      while (active.has(isoDay(addDays(parseDay(d), n)))) n += 1;
      longest = Math.max(longest, n);
    }
    let end = active.has(todayIso) ? today : addDays(today, -1);
    let current = 0;
    while (active.has(isoDay(addDays(end, -current)))) current += 1;
    const notes = db.notes && db.notes[db.active] ? db.notes[db.active] : {};
    const topics = Object.keys(notes).filter((k) => k !== '_inbox' && notes[k].length);
    return {
      calendar: {
        start: startIso, end: todayIso, documents: calDocs, applications: calApps,
        max_documents: Math.max(0, ...Object.values(calDocs)), max_applications: Math.max(0, ...Object.values(calApps)),
      },
      window: { size },
      top_industries: ranking('industry'),
      top_roles: ranking('role'),
      top_companies: ranking('company'),
      totals: { week: sum(isoDay(weekStart)), month: sum(`${todayIso.slice(0, 8)}01`), all_time: sent.length, documents: ever.size },
      streak: { current, longest },
      weekly,
      outcomes: {
        reply: count('reply'), interview: count('interview'), offer: count('offer'), rejected: count('rejected'),
        no_answer: count('sent'), reply_rate: size ? ratio(answered, size) : null,
      },
      reply_rate_by_industry: byIndustry,
      languages,
      busiest_weekday: weekdays.some(Boolean) ? weekdays.indexOf(Math.max(...weekdays)) : null,
      notes: { count: topics.reduce((s, k) => s + notes[k].length, 0), topics: topics.length },
    };
  }

  Object.assign(api, {
    analytics() {
      if (needProfile()) return needProfile();
      seed(db.active);
      return ok(compute());
    },
    analytics_day(dateIso, measure) {
      if (needProfile()) return needProfile();
      if (measure !== 'documents' && measure !== 'applications') return fail('bad_request', 'Unknown measure');
      if (typeof dateIso !== 'string' || !parseDay(dateIso)) return fail('bad_request', 'The day must be a date such as 2026-12-08');
      if (measure === 'applications') {
        return ok(mine().filter((a) => a.status !== 'draft' && a.sent_on === dateIso).sort((a, b) => a.created_at.localeCompare(b.created_at)).map(publicApp));
      }
      const items = new Map();
      const events = db.events.filter((e) => e.profile_id === db.active && e.kind in DOC_KINDS && localDay(e.created_at) === dateIso)
        .sort((a, b) => a.created_at.localeCompare(b.created_at));
      for (const e of events) {
        const ref = e.ref_id || `event:${e.id}`;
        if (!items.has(ref)) items.set(ref, { document_id: e.ref_id, title: (e.data && (e.data.title || e.data.file)) || null, kind: null, removed: true, actions: [], at: e.created_at });
        const item = items.get(ref);
        if (!item.actions.includes(DOC_KINDS[e.kind])) item.actions.push(DOC_KINDS[e.kind]);
      }
      for (const item of items.values()) {
        const doc = item.document_id ? docOf(item.document_id) : null;
        if (doc) Object.assign(item, { title: doc.title, kind: doc.kind, removed: false });
      }
      return ok([...items.values()]);
    },
    application_create(fields) {
      if (needProfile()) return needProfile();
      const checked = clean(fields);
      if (checked.error) return checked.error;
      const record = Object.fromEntries(FIELDS.map((k) => [k, null]));
      record.status = 'sent';
      Object.assign(record, checked.fields);
      const problem = unnamed(record) || settle(record);
      if (problem) return problem;
      const stamp = now();
      const row = { id: uid(), profile_id: db.active, job_ad_id: null, ...record, created_at: stamp, updated_at: stamp };
      db.applications.push(row);
      log('application_recorded', row);
      return ok(publicApp(row));
    },
    application_update(id, fields) {
      if (needProfile()) return needProfile();
      const row = own(id);
      if (!row) return fail('not_found');
      const checked = clean(fields, row);
      if (checked.error) return checked.error;
      const record = Object.fromEntries(FIELDS.map((k) => [k, row[k]]));
      Object.assign(record, checked.fields);
      const problem = ('company' in fields || 'role' in fields ? unnamed(record) : null) || settle(record);
      if (problem) return problem;
      const before = row.status;
      Object.assign(row, record, { updated_at: now() });
      if (row.status !== before) log('application_status', row);
      return ok(publicApp(row));
    },
    application_set_status(id, status) {
      return api.application_update(id, { status });
    },
    applications_list(limit = 200, offset = 0) {
      if (needProfile()) return needProfile();
      for (const [value, low] of [[limit, 1], [offset, 0]]) {
        if (!Number.isInteger(value) || value < low) return fail('bad_request', 'The page must be given as whole numbers');
      }
      if (limit > 5000) return fail('bad_request', 'A page can hold at most 5000 applications');
      seed(db.active);
      const all = newestFirst(mine());
      return ok({ items: all.slice(offset, offset + limit).map(publicApp), total: all.length });
    },
    application_delete(id) {
      if (needProfile()) return needProfile();
      const row = own(id);
      if (!row) return fail('not_found');
      db.applications = db.applications.filter((a) => a !== row);
      return ok(null);
    },
    application_suggestions() {
      if (needProfile()) return needProfile();
      seed(db.active);
      const sources = [...mine(), ...db.documents.filter((d) => d.profile_id === db.active), ...(db.jobAds || []).filter((a) => a.profile_id === db.active)];
      const of = (field) => groupLabels(sources.map((s) => s[field])).map((g) => g.label).slice(0, 50);
      return ok({ companies: of('company'), roles: of('role'), industries: of('industry') });
    },
    application_for_document(documentId) {
      if (needProfile()) return needProfile();
      const found = mine().filter((a) => a.resume_document_id === documentId || a.letter_document_id === documentId)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
      return ok(found ? publicApp(found) : null);
    },
  });

  // A finished tailoring makes (or points) the job ad's application, as tailoring.complete does.
  const complete = api.tailoring_complete;
  if (complete) {
    api.tailoring_complete = (...args) => {
      const result = complete(...args);
      if (!result || !result.ok || !result.data || !result.data.result_document_id) return result;
      const record = result.data;
      const ad = record.job_ad || {};
      const adId = record.job_ad_id;
      const existing = db.applications.find((a) => a.profile_id === db.active && a.job_ad_id === adId);
      if (existing) {
        existing.resume_document_id = record.result_document_id;
        existing.updated_at = now();
      } else {
        const row = {
          id: uid(), profile_id: db.active, job_ad_id: adId, company: ad.company || null, role: ad.role || null,
          industry: ad.industry || null, language: ad.language === 'en' || ad.language === 'fr' ? ad.language : null,
          resume_document_id: record.result_document_id, letter_document_id: null, status: 'draft', sent_on: null,
          created_at: now(), updated_at: now(),
        };
        db.applications.push(row);
        log('application_recorded', row);
      }
      return result;
    };
  }
  const deleteProfile = api.profile_delete;
  api.profile_delete = (id, typed) => {
    const result = deleteProfile(id, typed);
    if (result.ok) db.applications = db.applications.filter((a) => a.profile_id !== id);
    return result;
  };
}
