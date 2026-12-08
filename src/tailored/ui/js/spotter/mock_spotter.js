// Job Spotter in the browser mock: the same endpoints as api.py (job_spotter.py is the source
// of truth), with a dozen invented offers from invented companies so the screens can be seen.
// The splitting, guessing and scoring here are a small part of Python's rules.
// Options: ?spotter=empty (no offers at first), ?spotter=many (2,000 invented offers, for speed),
// ?spotter=cancel (Choose files is cancelled).

const STAGES = ['new', 'shortlisted', 'applied', 'interview', 'offer', 'rejected', 'archived'];

const SEED = [
  ['Export Sales Manager', 'Nordvik Pumps', 'Lyon', 'France', 'CDI', 'en', 'Nordvik Pumps is hiring an Export Sales Manager to grow its distributor network in Southern Europe. You will lead key accounts and negotiation, forecast in Salesforce and travel two weeks a month.'],
  ['Key Account Manager', 'Alder & Finch', 'Geneva', 'Switzerland', 'Permanent', 'en', 'Alder & Finch makes premium kitchen tools. As Key Account Manager you will look after our ten largest retail customers, run quarterly business reviews and plan promotions with them.'],
  ['Responsable commercial export', 'Brivel Matériaux', 'Nantes', 'France', 'CDI', 'fr', 'Brivel Matériaux recrute un responsable commercial export pour développer ses ventes en Espagne et au Portugal. Vous animerez un réseau de distributeurs et piloterez les négociations annuelles.'],
  ['Business Developer', 'Tessaly Labs', 'Brussels', 'Belgium', 'Full-time', 'en', 'Tessaly Labs builds lab software for small clinics. We look for a Business Developer to open new accounts in Benelux, run demos and keep a clean pipeline in HubSpot.'],
  ['Chargée de développement commercial', 'Maison Elbaz', 'Bordeaux', 'France', 'CDD', 'fr', 'Maison Elbaz, maison de négoce familiale, recherche une chargée de développement commercial pour ouvrir de nouveaux marchés à l\'export. Anglais courant exigé.'],
  ['Area Sales Manager DACH', 'Calvane Freight', 'Munich', 'Germany', 'Permanent', 'en', 'Calvane Freight is looking for an Area Sales Manager for Germany, Austria and Switzerland. German and English are required; French is a plus. You will manage a team of four.'],
  ['Inside Sales Representative', 'Orvel Software', 'Lisbon', 'Portugal', 'Full-time', 'en', 'Orvel Software is hiring an Inside Sales Representative to qualify leads, book demos and support our account executives. Remote two days a week.'],
  ['Commis de cuisine', 'Le Petit Arnaud', 'Lyon', 'France', 'CDD', 'fr', 'Restaurant de quartier recherche un commis de cuisine pour la saison. Travail le week-end, horaires coupés.'],
  ['Customer Success Manager', 'Tessaly Labs', 'Remote', '', 'Full-time', 'en', 'Help our clinics get the most out of Tessaly. You will onboard new customers, run training sessions and turn feedback into product requests.'],
  ['Distributor Manager LATAM', 'Nordvik Pumps', 'Madrid', 'Spain', 'Permanent', 'en', 'Nordvik Pumps opens a regional office in Madrid. The Distributor Manager will recruit and train distributors across Latin America. Spanish and English are needed.'],
  ['Acheteur projets', 'Brivel Matériaux', 'Nantes', 'France', 'CDI', 'fr', 'Vous piloterez les achats pour les grands projets de construction, en lien avec nos agences et nos fournisseurs. Une première expérience en négociation est attendue.'],
  ['Sales Operations Analyst', 'Alder & Finch', 'London', 'United Kingdom', 'Permanent', 'en', 'Own our forecasting, pipeline reports and Power BI dashboards. You will work with sales leaders across Europe and help them plan the quarter.'],
];

const fold = (text) => String(text || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

export function installSpotterMock(api, env) {
  const { db, params, ok, fail, now, uid, copy, needProfile, aiState, ownDocument } = env;
  db.offers = [];
  db.spotterSettings = {};
  const option = params.get('spotter');

  const settingsOf = (pid) => {
    if (!db.spotterSettings[pid]) db.spotterSettings[pid] = { targets: emptyTargets(), resume_id: null, view: 'table' };
    return db.spotterSettings[pid];
  };
  function emptyTargets() {
    return { titles: [], wanted: [], unwanted: [], places_wanted: [], places_unwanted: [], languages: [] };
  }
  const own = (id) => db.offers.find((o) => o.id === id && o.profile_id === db.active) || null;
  const mine = () => db.offers.filter((o) => o.profile_id === db.active);

  // ----- the quick score (a small part of spotter_score.py) -----
  function score(offer) {
    const targets = settingsOf(offer.profile_id).targets;
    const has = Object.keys(targets).some((k) => targets[k].length);
    if (!has) return [null, [{ key: 'no_targets', points: 0 }]];
    const body = fold([offer.title, offer.company, offer.city, offer.country, offer.contract, offer.description].join(' '));
    const title = fold(offer.title);
    const reasons = [];
    let positive = 0;
    let possible = 0;
    let negative = 0;
    if (targets.titles.length) {
      possible += 40;
      const inTitle = targets.titles.find((p) => title.includes(fold(p)));
      const inText = targets.titles.find((p) => body.includes(fold(p)));
      if (inTitle) { positive += 40; reasons.push({ key: 'target_title', value: inTitle, points: 40 }); }
      else if (inText) { positive += 20; reasons.push({ key: 'target_text', value: inText, points: 20 }); }
    }
    if (targets.wanted.length) {
      possible += 24;
      const found = targets.wanted.filter((w) => body.includes(fold(w)));
      if (found.length) { const p = Math.min(24, 6 * found.length); positive += p; reasons.push({ key: 'wanted', values: found.slice(0, 5), points: p }); }
    }
    if (targets.places_wanted.length) {
      possible += 10;
      const hit = targets.places_wanted.find((p) => body.includes(fold(p)));
      if (hit) { positive += 10; reasons.push({ key: 'place_wanted', value: hit, points: 10 }); }
    }
    if (targets.languages.length) {
      possible += 5;
      if (targets.languages.includes(offer.language)) { positive += 5; reasons.push({ key: 'language_ok', value: offer.language, points: 5 }); }
      else if (offer.language) { negative -= 20; reasons.push({ key: 'language_other', value: offer.language, points: -20 }); }
    }
    const badPlace = targets.places_unwanted.find((p) => body.includes(fold(p)));
    if (badPlace) { negative -= 30; reasons.push({ key: 'place_unwanted', value: badPlace, points: -30 }); }
    const bad = targets.unwanted.filter((w) => body.includes(fold(w)));
    if (bad.length) { const p = Math.max(-45, -15 * bad.length); negative += p; reasons.push({ key: 'unwanted', values: bad.slice(0, 5), points: p }); }
    if (!reasons.length) reasons.push({ key: 'nothing_matched', points: 0 });
    const base = possible ? Math.round((100 * positive) / possible) : 0;
    return [Math.max(0, Math.min(100, base + negative)), reasons];
  }
  function rescore(offer) {
    const [value, reasons] = score(offer);
    offer.quick_score = value;
    offer.quick_reasons = reasons;
  }

  // ----- ranking with "more like this" -----
  const words = (text) => new Set(fold(text).split(/[^a-z0-9]+/).filter((w) => w.length >= 3));
  function similar(a, b) {
    if (a.company && fold(a.company) === fold(b.company)) return true;
    const wa = words(a.title);
    const wb = words(b.title);
    let shared = 0;
    for (const w of wa) if (wb.has(w)) shared += 1;
    return shared > 0 && shared * 2 >= Math.max(wa.size, wb.size);
  }
  function summary(offer) {
    const { profile_id: ignored, description, ...rest } = offer;
    return { ...copy(rest), excerpt: String(description).slice(0, 180).replace(/\s+/g, ' ') };
  }
  function full(offer) {
    const listed = ranked().find((o) => o.id === offer.id) || summary(offer);
    return { ...listed, description: offer.description };
  }
  function ranked() {
    const list = mine().map(summary);
    const marked = list.filter((o) => o.preference !== 'none');
    for (const offer of list) {
      let total = 0;
      const reasons = [];
      for (const other of marked) {
        if (!similar(offer, other)) continue;
        const step = other.preference === 'liked' ? 8 : -8;
        total += step;
        if (reasons.length < 2) {
          const self = other.id === offer.id;
          const key = step > 0 ? (self ? 'like_self' : 'like_similar') : (self ? 'dislike_self' : 'dislike_similar');
          reasons.push({ key, value: other.title || other.company || '', points: step });
        }
      }
      offer.adjustment = Math.max(-16, Math.min(16, total));
      offer.adjust_reasons = reasons;
      const base = typeof offer.ai_score === 'number' ? offer.ai_score : offer.quick_score;
      offer.rank_score = typeof base === 'number' ? Math.max(0, Math.min(100, base + offer.adjustment)) : null;
    }
    list.sort((a, b) => (b.created_at > a.created_at ? 1 : b.created_at < a.created_at ? -1 : 0));
    list.sort((a, b) => (b.rank_score === null ? -1 : b.rank_score) - (a.rank_score === null ? -1 : a.rank_score));
    return list;
  }

  // The offers in pages of 500 in the order they were stored, each with its rank score, as
  // job_spotter.list_page (the page sorts).
  const PAGE_SIZE = 500;
  function pageOf(page) {
    const scored = new Map(ranked().map((o) => [o.id, o]));
    const all = mine().map((o) => scored.get(o.id));
    return { offers: all.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE), total: all.length, page, pages: Math.max(1, Math.ceil(all.length / PAGE_SIZE)) };
  }

  // ----- offers in -----
  function guess(text) {
    const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
    const label = (re) => { const m = text.match(re); return m ? m[1].trim().slice(0, 120) : ''; };
    const title = label(/^(?:job title|title|position|poste)\s*:\s*(.+)$/im) || (lines[0] && lines[0].length <= 80 ? lines[0].replace(/\s*\(?[hfmwdx](?:\/[hfmwdx]){1,2}\)?$/i, '') : '');
    let company = label(/^(?:company|entreprise|employer)\s*:\s*(.+)$/im) || ((text.match(/([A-Z][\w&'-]*(?: [A-Z&][\w&'-]*){0,3}) (?:is hiring|recrute)\b/) || [])[1] || '');
    const place = label(/^(?:location|lieu)\s*:\s*(.+)$/im) || (lines.slice(1, 4).find((l) => /^[A-ZÀ-Ý][\w' .-]+, [A-ZÀ-Ý][\w' .-]+$/.test(l)) || '');
    if (!company && text.length <= 800 && lines[1] && lines[1].length <= 60 && !lines[1].includes(':') && lines[1] !== place) company = lines[1];
    const [city, country] = place.split(/\s*,\s*/);
    const contract = (text.match(/\b(CDI|CDD|internship|stage|freelance|full-time|part-time|permanent)\b/i) || [])[1] || '';
    const lower = ` ${fold(text)} `;
    const fr = (lower.match(/ (le|la|les|des|et|vous|nous|pour|avec|une) /g) || []).length;
    const en = (lower.match(/ (the|and|you|we|for|with|our|will|your) /g) || []).length;
    const link = (text.match(/https?:\/\/[^\s<>"'()]+/i) || [])[0] || null;
    return { title, company, city: city || '', country: country || '', contract, start_date: '', language: fr + en < 3 ? '' : fr > en ? 'fr' : 'en', link };
  }
  function split(text) {
    const clean = text.replace(/\r\n?/g, '\n').trim();
    const bySeparator = clean.split(/^[ \t]*(?:[-=*_~•][ \t]*){3,}$/m).map((p) => p.trim()).filter((p) => p.length >= 40);
    if (bySeparator.length >= 2) return bySeparator.slice(0, 100);
    const ends = [];
    const re = /^[ \t]*(?:view (?:the )?job|voir l['’]offre|apply now|postuler)\b.*$/gim;
    let m;
    while ((m = re.exec(clean))) ends.push(m.index + m[0].length);
    if (ends.length >= 2) {
      const blocks = ends.map((end, i) => clean.slice(i ? ends[i - 1] : 0, end).trim()).filter(Boolean);
      const paras = (b) => b.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
      const usual = Math.max(1, paras(blocks[1] || '').length);
      const first = paras(blocks[0]);
      if (first.length > usual) blocks[0] = first.slice(-usual).join('\n\n');
      return blocks;
    }
    return [clean];
  }
  const keyOf = (fields, description) => ['v2', fold(fields.title), fold(fields.company), fold(fields.city), fold(fields.country), fields.link || '', fold(description).replace(/\s+/g, ' ').trim()].join('|');
  function addOffers(pieces, source, sourceName, link) {
    const added = [];
    const duplicateTitles = [];
    let duplicates = 0;
    const today = now().slice(0, 10);
    for (const piece of pieces) {
      const description = String(piece).replace(/[\x00-\x08\x0b-\x1f\x7f]/g, '').trim().slice(0, 20000);
      if (!description) continue;
      const fields = guess(description);
      const key = keyOf(fields, description);
      if (mine().some((o) => o.source_key === key)) {
        duplicates += 1;
        duplicateTitles.push([fields.title, fields.company].filter(Boolean).join(' · ') || description.slice(0, 60));
        continue;
      }
      const offer = {
        id: uid(), profile_id: db.active, ...fields, link: pieces.length === 1 && link ? link : fields.link,
        description, source, source_name: sourceName || null, source_key: key, stage: 'new', stage_dates: { new: today },
        quick_score: null, quick_reasons: [], ai_score: null, ai_reasons: null, preference: 'none', note: null,
        job_ad_id: null, application_id: null, created_at: now(), updated_at: now(),
      };
      for (const k of ['title', 'company', 'city', 'country', 'contract', 'start_date', 'language']) offer[k] = offer[k] || null;
      rescore(offer);
      db.offers.push(offer);
      added.push(summary(offer));
    }
    return { added, duplicates, duplicate_titles: duplicateTitles.slice(0, 20) };
  }
  const cleanLink = (value) => (typeof value === 'string' && /^https?:\/\/[^\s/?#]+\S*$/i.test(value.trim()) && value.trim().length <= 2000 ? value.trim() : null);

  function seed(pid) {
    if (option === 'empty' || db.offers.some((o) => o.profile_id === pid)) return;
    const previous = db.active;
    db.active = pid;
    const day = Date.now();
    const rows = option === 'many'
      ? Array.from({ length: 2000 }, (_, i) => {
        const base = SEED[i % SEED.length];
        return [`${base[0]} ${Math.floor(i / SEED.length) + 1}`].concat(base.slice(1));
      })
      : SEED;
    rows.forEach((row, i) => {
      const [title, company, city, country, contract, language, text] = row;
      const description = `${title}\n${company}\n${city}${country ? `, ${country}` : ''}\n\n${text}`;
      const at = new Date(day - i * 3600 * 1000 * 7).toISOString();
      db.offers.push({
        id: uid(), profile_id: pid, title, company, city, country: country || null, contract, start_date: null, link: `https://jobs.example.com/view/${1000 + i}`,
        language, description, source: 'paste', source_name: null, source_key: keyOf({ title, company }, description),
        stage: i === 1 ? 'shortlisted' : i === 3 ? 'applied' : 'new', stage_dates: { new: at.slice(0, 10) }, quick_score: null, quick_reasons: [],
        ai_score: i === 0 ? 86 : null,
        ai_reasons: i === 0 ? { strengths: ['Export sales and distributor management match the role.', 'Salesforce and forecasting are on the résumé.'], gaps: ['No Italian mentioned.'], advice: 'Lead with the distributor network you grew.', at } : null,
        preference: 'none', note: null, job_ad_id: null, application_id: null, created_at: at, updated_at: at,
      });
    });
    const s = settingsOf(pid);
    s.targets = { ...emptyTargets(), titles: ['sales manager', 'account manager'], wanted: ['distributor', 'negotiation', 'Salesforce'], unwanted: ['week-end'], languages: ['en', 'fr'] };
    for (const o of db.offers) if (o.profile_id === pid) rescore(o);
    db.active = previous;
  }

  const openProfile = api.profile_open;
  api.profile_open = async (id) => {
    const result = await openProfile(id);
    if (result.ok) seed(result.data.profile.id);
    return result;
  };

  // ----- endpoints (same codes as api.py) -----
  Object.assign(api, {
    spotter_overview() {
      if (needProfile()) return needProfile();
      return ok({ page: pageOf(0), rescore_task: null, settings: copy(settingsOf(db.active)), resumes: db.documents.filter((d) => d.profile_id === db.active && d.kind === 'resume').map((d) => ({ id: d.id, title: d.title, language: d.language })) });
    },
    spotter_list(page = 0) {
      if (needProfile()) return needProfile();
      if (!Number.isInteger(page) || page < 0) return fail('bad_request');
      return ok(pageOf(page));
    },
    spotter_get(id) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      return offer ? ok(full(offer)) : fail('not_found');
    },
    spotter_counts() {
      if (needProfile()) return needProfile();
      const out = {};
      for (const s of STAGES) out[s] = mine().filter((o) => o.stage === s).length;
      return ok(out);
    },
    spotter_add_text(text, link) {
      if (needProfile()) return needProfile();
      if (typeof text !== 'string' || !text.trim()) return fail('empty_text');
      if (text.length > 400000) return fail('too_long');
      if (link && !cleanLink(link)) return fail('bad_link');
      const pieces = split(text);
      return ok({ ...addOffers(pieces, 'paste', null, cleanLink(link)), found: pieces.length });
    },
    spotter_add_dropped(name, data) {
      if (needProfile()) return needProfile();
      const clean = String(name || '').split(/[\\/]/).pop();
      const ext = (/\.[^.]+$/.exec(clean.toLowerCase()) || [''])[0];
      if (!['.txt', '.md', '.eml', '.pdf', '.docx'].includes(ext)) return fail('bad_type');
      let text = '';
      if (ext === '.txt' || ext === '.md' || ext === '.eml') {
        try {
          const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
          text = new TextDecoder('utf-8').decode(bytes);
        } catch (exc) {
          return fail('bad_payload');
        }
        if (ext === '.eml') text = text.replace(/^[\s\S]*?\r?\n\r?\n/, ''); // the mock drops the headers only
      } else {
        text = `${SEED[2][0]}\n${SEED[2][1]}\n${SEED[2][2]}, ${SEED[2][3]}\n\n${SEED[2][6]}`; // the mock cannot read PDF or Word
      }
      if (!text.trim()) return fail('no_text');
      const pieces = split(text);
      return ok({ ...addOffers(pieces, 'file', clean, null), found: pieces.length });
    },
    spotter_choose_files() {
      if (needProfile()) return needProfile();
      if (option === 'cancel') return fail('cancelled');
      const pieces = split(`${SEED[6][0]}\n${SEED[6][1]}\n${SEED[6][2]}, ${SEED[6][3]}\n\n${SEED[6][6]} (from a file)`);
      const result = addOffers(pieces, 'file', 'offer.pdf', null);
      return ok({ files: [{ name: 'offer.pdf', ok: true, ...result, found: pieces.length }, { name: 'scan.pdf', ok: false, error: { code: 'no_text', message: 'This PDF has no text in it.' } }], skipped: 0 });
    },
    spotter_update(id, fields) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (!fields || typeof fields !== 'object') return fail('bad_request');
      for (const key of Object.keys(fields)) {
        if (!['title', 'company', 'city', 'country', 'contract', 'start_date', 'language', 'link', 'note'].includes(key)) return fail('bad_request');
        const value = String(fields[key] || '').trim();
        if (key === 'link' && value && !cleanLink(value)) return fail('bad_link');
        if (key !== 'note' && value.length > 120 && key !== 'link') return fail('too_long');
        if (key === 'note' && value.length > 2000) return fail('too_long');
      }
      for (const key of Object.keys(fields)) offer[key] = String(fields[key] || '').trim() || null;
      offer.updated_at = now();
      rescore(offer);
      return ok(full(offer));
    },
    spotter_set_stage(id, stage) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (!STAGES.includes(stage)) return fail('bad_request');
      offer.stage = stage;
      offer.stage_dates[stage] = now().slice(0, 10);
      return ok(full(offer));
    },
    spotter_set_preference(id, preference) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (!['liked', 'disliked', 'none'].includes(preference)) return fail('bad_request');
      offer.preference = preference;
      return ok(full(offer));
    },
    spotter_archive(ids) {
      if (needProfile()) return needProfile();
      if (!Array.isArray(ids) || !ids.length) return fail('bad_request');
      let archived = 0;
      for (const id of ids) {
        const offer = own(id);
        if (offer) { offer.stage = 'archived'; offer.stage_dates.archived = now().slice(0, 10); archived += 1; }
      }
      return ok({ archived });
    },
    spotter_delete(ids) {
      if (needProfile()) return needProfile();
      if (!Array.isArray(ids) || !ids.length) return fail('bad_request');
      const before = db.offers.length;
      db.offers = db.offers.filter((o) => !(o.profile_id === db.active && ids.includes(o.id)));
      return ok({ deleted: before - db.offers.length });
    },
    spotter_set_targets(targets, resumeId) {
      if (needProfile()) return needProfile();
      if (!targets || typeof targets !== 'object') return fail('bad_request');
      const clean = emptyTargets();
      for (const key of Object.keys(targets)) {
        if (!(key in clean) || !Array.isArray(targets[key])) return fail('bad_request');
        clean[key] = targets[key].map((x) => String(x).trim()).filter(Boolean);
        if (clean[key].length > 30 || clean[key].some((x) => x.length > 80)) return fail('bad_request');
      }
      if (resumeId && !ownDocument(resumeId)) return fail('not_found');
      const s = settingsOf(db.active);
      s.targets = clean;
      s.resume_id = resumeId || null;
      for (const o of mine()) rescore(o);
      // Python scores again in a background task; here it is done at once and the task is done.
      const task = { id: uid(), kind: 'spotter_rescore', profile_id: db.active, status: 'done', started: Date.now(), input: { profile_id: db.active } };
      db.tasks[task.id] = task;
      return ok({ settings: copy(s), task_id: task.id });
    },
    spotter_suggest_targets(resumeId) {
      if (needProfile()) return needProfile();
      const doc = ownDocument(resumeId);
      if (!doc || doc.kind !== 'resume') return fail('not_found');
      const tags = [];
      for (const section of doc.content.sections || []) for (const entry of section.entries || []) tags.push(...(entry.tags || []));
      return ok({ ...emptyTargets(), titles: doc.content.header.title ? [doc.content.header.title] : [], wanted: tags.slice(0, 15), languages: [doc.language] });
    },
    spotter_set_view(view) {
      if (needProfile()) return needProfile();
      if (view !== 'table' && view !== 'cards') return fail('bad_request');
      settingsOf(db.active).view = view;
      return ok(view);
    },
    spotter_tailor(id) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (offer.job_ad_id && api.job_ad_get(offer.job_ad_id).ok) return ok({ job_ad_id: offer.job_ad_id });
      const added = api.job_ad_add_text(offer.description);
      if (!added.ok) return added;
      api.job_ad_update(added.data.id, { company: offer.company || '', role: offer.title || '', language: offer.language || '' });
      offer.job_ad_id = added.data.id;
      return ok({ job_ad_id: added.data.id });
    },
    async spotter_letter(id, resumeId) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      const language = offer.language || 'en';
      const title = [offer.company, offer.title].filter(Boolean).join(' · ') || 'Cover letter';
      const made = await api.document_create('letter', title, language, resumeId || null);
      if (!made.ok) return made;
      const doc = ownDocument(made.data.id);
      if (doc && doc.content && doc.content.recipient) {
        if (offer.company && doc.content.recipient.lines[1]) doc.content.recipient.lines[1].text = offer.company;
        if (offer.title) doc.content.subject = doc.content.subject.replace(/\[[^\]]*\]/, offer.title);
      }
      return made;
    },
    spotter_mark_applied(id) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (['new', 'shortlisted'].includes(offer.stage)) { offer.stage = 'applied'; offer.stage_dates.applied = now().slice(0, 10); }
      return ok({ offer: full(offer), application: null, needs_form: !offer.application_id });
    },
    spotter_link_application(id, applicationId) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer || typeof applicationId !== 'string') return fail('not_found');
      offer.application_id = applicationId;
      return ok(full(offer));
    },
    spotter_open_link(id) {
      if (needProfile()) return needProfile();
      const offer = own(id);
      if (!offer) return fail('not_found');
      if (!cleanLink(offer.link)) return fail('bad_link');
      console.info('[mock] would open', offer.link);
      return ok(null);
    },
    spotter_ai_prepare(ids) {
      if (needProfile()) return needProfile();
      if (!Array.isArray(ids) || !ids.length) return fail('bad_request');
      if (ids.length > 10) return fail('too_many');
      const s = settingsOf(db.active);
      if (!s.resume_id && !Object.keys(s.targets).some((k) => s.targets[k].length)) return fail('no_targets');
      const { mode } = aiState();
      if (mode === 'none') return fail('no_ai');
      const offers = ids.map(own).filter(Boolean).map((o) => ({ id: o.id, title: o.title, company: o.company, text: o.description.slice(0, 4000) }));
      const payload = { user_language: 'en', targets: JSON.stringify(s.targets), offers: JSON.stringify(offers) };
      const proposal = { id: uid(), profile_id: db.active, task: 'score_offers', payload, status: 'pending', parsed: null, ids: offers.map((o) => o.id) };
      db.proposals[proposal.id] = proposal;
      const sent = [{ label_key: 'spotter.ai.sent_targets', chars: payload.targets.length }, { label_key: 'spotter.ai.sent_offers', chars: payload.offers.length }];
      const prompt = `(mock prompt) Rate these offers.\n\n<data name="offers">\n${payload.offers}\n</data>\n\nAnswer with one JSON object inside a \`\`\`json code block and nothing else.`;
      return ok({ proposal_id: proposal.id, prompt, sent, mode, task: 'score_offers', count: offers.length });
    },
    spotter_ai_apply(proposalId) {
      if (needProfile()) return needProfile();
      const proposal = db.proposals[proposalId];
      if (!proposal || proposal.profile_id !== db.active || proposal.task !== 'score_offers') return fail('not_found');
      if (proposal.status !== 'pending' || !proposal.parsed) return fail('not_pending');
      const rated = [];
      const problems = [];
      for (const item of proposal.parsed.scores || []) {
        const offer = proposal.ids.includes(item.id) ? own(item.id) : null;
        if (!offer || typeof item.score !== 'number' || item.score < 0 || item.score > 100) { problems.push('an item was left out'); continue; }
        offer.ai_score = Math.round(item.score);
        offer.ai_reasons = { strengths: (item.strengths || []).slice(0, 3), gaps: (item.gaps || []).slice(0, 3), advice: item.advice || '', at: now() };
        rated.push(offer.id);
      }
      proposal.status = rated.length ? 'accepted' : 'rejected';
      if (!rated.length) return fail('bad_answer');
      return ok({ rated, problems, offers: rated.map((id) => summary(own(id))) });
    },
  });

  // The AI answer for a Job Spotter request: copy-paste checks the shape, Connected invents one.
  function canned(proposal) {
    return { scores: proposal.ids.map((id, i) => ({ id, score: Math.max(20, 88 - i * 9), strengths: ['Sales experience in the same field.'], gaps: ['A language the offer asks for is not on the résumé.'], advice: 'Name one result that matches the role.' })) };
  }
  const submit = api.ai_submit_answer;
  api.ai_submit_answer = (proposalId, text) => {
    const proposal = db.proposals[proposalId];
    if (!proposal || proposal.task !== 'score_offers') return submit(proposalId, text);
    if (proposal.profile_id !== db.active) return fail('not_found');
    const fenced = String(text || '').match(/```[a-z]*\s*([\s\S]*?)```/i);
    let value = null;
    try {
      value = JSON.parse(fenced ? fenced[1] : String(text || ''));
    } catch (exc) {
      value = null;
    }
    if (!value || !Array.isArray(value.scores)) {
      const errors = [value ? 'scores: is required but missing' : 'The answer could not be read as JSON.'];
      return fail('bad_answer', errors.join('\n'), { errors, correction: `Your previous answer could not be used. Please fix these problems:\n- ${errors[0]}` });
    }
    proposal.parsed = value;
    return ok({ value });
  };
  const getTask = api.task_get;
  api.task_get = (id) => {
    const result = getTask(id);
    const task = db.tasks[id];
    const proposal = task && db.proposals[task.input.proposal_id];
    if (result.ok && proposal && proposal.task === 'score_offers' && result.data.status === 'done') {
      proposal.parsed = proposal.parsed || canned(proposal);
      result.data.result = proposal.parsed;
    }
    return result;
  };
  // For checks driven from DevTools: the answer to paste for the last Job Spotter request.
  window.tailoredMockSpotterAnswer = () => {
    const last = Object.values(db.proposals).filter((p) => p.task === 'score_offers').slice(-1)[0];
    return last ? `\`\`\`json\n${JSON.stringify(canned(last), null, 2)}\n\`\`\`` : '';
  };
}
