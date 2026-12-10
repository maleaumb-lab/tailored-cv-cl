// Browser mock for Your Data (see bridge.js): notes, events, download and import, with the same
// envelopes and error codes as api.py. Invented data only. Nothing is persisted.
// Query options: ?notes=empty (no sample notes), ?notes=first (sample data in the first profile
// opened only), ?dialog=cancel (the file dialogs are cancelled),
// ?import=hostile (the chosen file is not one of ours), ?import=warnings (some files skipped),
// ?ai_answer=rewrite (in connected mode, the pretend AI rewrites a piece: the answer is refused).

const TOPICS = [
  'identity', 'experience', 'education', 'skills', 'projects', 'achievements',
  'languages', 'interests', 'motivations', 'stories', 'preferences', 'facts', 'other',
];
const SOURCES = ['add_info', 'hook', 'angle', 'notes', 'emphasis', 'import', 'manual_edit', 'fact_check'];
const KINDS = [
  'profile_opened', 'document_created', 'document_saved', 'document_exported', 'document_deleted',
  'ai_request', 'notes_added', 'notes_captured', 'data_exported', 'data_imported',
];
const MAX_INPUT = 30000;
const MAX_PIECES = 400;
const MAX_PIECE = 5000;
const PAGE = 100;

// A few words per topic, in English and French (the real list lives in notes.py).
const WORDS = {
  identity: ['email', 'phone', 'address', 'linkedin', 'telephone', 'adresse'],
  experience: ['worked', 'job', 'company', 'intern', 'manager', 'analyst', 'bank', 'poste', 'entreprise', 'stage', 'analyste'],
  education: ['degree', 'university', 'school', 'master', 'diplome', 'universite', 'ecole', 'formation'],
  skills: ['python', 'excel', 'sql', 'tools', 'skills', 'competences', 'outils'],
  projects: ['project', 'built', 'website', 'app', 'projet'],
  achievements: ['increased', 'reduced', 'cut', 'award', '%', 'reduit', 'augmente'],
  languages: ['english', 'french', 'spanish', 'fluent', 'native', 'anglais', 'espagnol', 'courant'],
  interests: ['hobby', 'piano', 'hiking', 'running', 'chess', 'loisirs', 'randonnee'],
  motivations: ['values', 'believe', 'motivated', 'valeurs', 'motive'],
  stories: ['story', 'remember', 'once', 'histoire', 'souvenir'],
  preferences: ['salary', 'remote', 'hybrid', 'contract', 'salaire', 'teletravail'],
};

const plain = (text) => text.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
const squash = (text) => String(text).split(/\s+/).filter(Boolean).join(' ');
const today = () => {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

function suggest(piece) {
  const text = plain(piece);
  let best = 'other';
  let score = 0;
  for (const topic of TOPICS) {
    const found = (WORDS[topic] || []).filter((w) => text.includes(w)).length;
    if (found > score) {
      best = topic;
      score = found;
    }
  }
  return best;
}

function split(text) {
  return String(text)
    .replace(/\r\n?/g, '\n')
    .split(/\n[ \t]*\n/)
    .map((p) => p.trim())
    .filter(Boolean);
}

const SAMPLE_NOTES = {
  experience: [
    ['add_info', 'Two years as a junior analyst at a regional bank: I built the weekly risk report and cut its preparation from two days to three hours.'],
    ['add_info', 'Internship at a logistics company, six months: cleaned the supplier database and wrote the first dashboard the buyers used every morning.'],
  ],
  skills: [['add_info', 'Python, SQL and Excel every day; Power BI for the monthly reports.']],
  languages: [['add_info', 'French (native), English (fluent, TOEIC 945), Spanish (intermediate).']],
  achievements: [['add_info', 'Cut report preparation time by 80%.']],
  stories: [
    ['hook', '## The night the report broke\nThe day before a board meeting the export failed.\nI rebuilt it by hand overnight, then automated the check so it never happened again.\n\n<b>Not bold</b>, and `not code`: shown exactly as typed.'],
  ],
  preferences: [['add_info', 'Hybrid work, Lyon or Paris, permanent contract.']],
  interests: [['add_info', 'Piano on weekends, trail running, chess club on Thursdays.']],
};
const SAMPLE_INBOX = [
  ['hook', 'I want to work where data decisions reach real people.'],
  ['notes', 'Mention the volunteering with the food bank: I run their stock spreadsheet.'],
];

// env: { db, params, ok, fail, now, uid, copy, needProfile, aiState, addDocument, ownDocument, summary }
export function installYourDataMock(api, env) {
  const { db, params, ok, fail, now, uid, copy, needProfile, aiState } = env;
  db.notes = {}; // profile id -> topic key -> [blocks]
  db.events = [];
  db.lastExport = null;
  const seededNotes = {};
  const stamps = {}; // "profile/topic" -> when the topic last changed
  const touch = (pid, key, when = now()) => {
    stamps[`${pid}/${key}`] = when;
  };

  const notesOf = (pid) => {
    if (!db.notes[pid]) db.notes[pid] = {};
    return db.notes[pid];
  };
  const topicOf = (pid, key) => {
    const all = notesOf(pid);
    if (!all[key]) all[key] = [];
    return all[key];
  };
  const blockId = () => Math.random().toString(16).slice(2, 10).padEnd(8, '0');
  function log(pid, kind, refId = null, data = {}) {
    if (pid) db.events.push({ id: uid(), profile_id: pid, kind, ref_id: refId, data, created_at: now() });
  }
  function append(pid, key, text, source) {
    const clean = String(text).trim();
    const blocks = topicOf(pid, key);
    if (blocks.some((b) => squash(b.text) === squash(clean))) return null;
    const block = { id: blockId(), date: today(), source, text: clean };
    blocks.push(block);
    touch(pid, key);
    return block;
  }
  const isTopic = (key) => TOPICS.includes(key) || key === '_inbox';
  // The active profile's inbox notes named by ids, in that order (unknown ids left out).
  function inboxBlocks(ids) {
    if (!Array.isArray(ids) || !ids.every((id) => typeof id === 'string')) return { error: fail('bad_request') };
    const inbox = topicOf(db.active, '_inbox');
    return ids.map((id) => inbox.find((b) => b.id === id)).filter(Boolean);
  }
  // Newest first, as in Python (later pushes first when the times are equal).
  const newestFirst = (events) =>
    events.map((e, i) => [e, i]).sort(([a, i], [b, j]) => b.created_at.localeCompare(a.created_at) || j - i).map(([e]) => e);

  function seed(pid) {
    if (seededNotes[pid]) return;
    // ?notes=first: only the first profile opened gets the sample data (to try download, then import).
    if (params.get('notes') === 'first' && Object.keys(seededNotes).length) return;
    seededNotes[pid] = true;
    const ago = (days) => new Date(Date.now() - days * 86400000).toISOString();
    if (params.get('notes') !== 'empty') {
      for (const key of Object.keys(SAMPLE_NOTES)) {
        for (const [source, text] of SAMPLE_NOTES[key]) append(pid, key, text, source);
      }
      for (const [source, text] of SAMPLE_INBOX) append(pid, '_inbox', text, source);
      Object.keys(SAMPLE_NOTES).forEach((key, i) => touch(pid, key, ago(1 + i * 4)));
      db.events.push(
        { id: uid(), profile_id: pid, kind: 'notes_added', ref_id: null, data: { added: 9, skipped: 0, source: 'add_info' }, created_at: ago(6) },
        { id: uid(), profile_id: pid, kind: 'ai_request', ref_id: null, data: { task: 'ping', provider: 'copy_paste' }, created_at: ago(5) }
      );
    }
    if (params.get('docs') === 'empty') return;
    const sample = db.documents.find((d) => d.profile_id === pid && d.kind === 'resume');
    if (!sample) return;
    sample.industry = sample.industry || 'Banking';
    const extra = [
      ['Retail analyst résumé', { category: 'industry', industry: 'Retail', company: 'Northwind Retail', role: 'Data analyst' }],
      ['Bank risk résumé', { category: 'specific', industry: 'banking', company: 'Contoso Bank', role: 'Risk analyst' }],
      ['Generic résumé, French', { category: 'generic' }],
    ];
    for (const [title, meta] of extra) {
      const doc = env.addDocument(pid, 'resume', title, title.includes('French') ? 'fr' : 'en', copy(sample.content), 'classic', meta);
      if (doc.language === 'fr') doc.content.language = 'fr';
      db.events.push({ id: uid(), profile_id: pid, kind: 'document_created', ref_id: doc.id, data: { title }, created_at: ago(4) });
    }
    db.events.push(
      { id: uid(), profile_id: pid, kind: 'document_saved', ref_id: sample.id, data: { title: sample.title }, created_at: ago(3) },
      { id: uid(), profile_id: pid, kind: 'document_exported', ref_id: sample.id, data: { path: '~/Documents/Camille Durand CV.pdf', file: 'Camille Durand CV.pdf', exists: true }, created_at: ago(3) },
      { id: uid(), profile_id: pid, kind: 'document_exported', ref_id: sample.id, data: { path: '~/Desktop/old CV.pdf', file: 'old CV.pdf', exists: false }, created_at: ago(9) }
    );
  }

  // ----- wrap the existing methods so they log, as api.py does -----
  const wrap = (name, after) => {
    const original = api[name];
    api[name] = async (...args) => {
      const result = await original(...args);
      if (result && result.ok) after(result.data, ...args);
      return result;
    };
  };
  wrap('profile_open', (data) => {
    seed(data.profile.id);
    log(data.profile.id, 'profile_opened');
  });
  wrap('document_create', (doc) => log(db.active, 'document_created', doc.id, { title: doc.title }));
  wrap('document_duplicate', (doc) => log(db.active, 'document_created', doc.id, { title: doc.title }));
  wrap('document_save', (doc) => log(db.active, 'document_saved', doc.id, { title: doc.title }));
  wrap('document_export_pdf', (data, id) => {
    const file = String(data.path).split('/').pop();
    log(db.active, 'document_exported', id, { path: data.path, file, exists: true });
  });
  const sourceAdded = (row) => {
    if (!row.duplicate) log(db.active, 'source_added', row.id, { file: row.original_name, kind: row.kind });
  };
  wrap('source_choose', sourceAdded);
  wrap('source_add_dropped', sourceAdded);
  const deleteSource = api.source_delete;
  api.source_delete = (id) => {
    const listed = api.source_list();
    const row = listed && listed.ok ? listed.data.find((f) => f.id === id) : null;
    const result = deleteSource(id);
    if (result.ok && row) log(db.active, 'source_deleted', id, { file: row.original_name, kind: row.kind });
    return result;
  };
  const deleteDocument = api.document_delete;
  api.document_delete = (id) => {
    const doc = env.ownDocument(id);
    const result = deleteDocument(id);
    if (result.ok && doc) log(db.active, 'document_deleted', id, { title: doc.title });
    return result;
  };
  const deleteProfile = api.profile_delete;
  api.profile_delete = (id, typed) => {
    const result = deleteProfile(id, typed);
    if (result.ok) {
      delete db.notes[id];
      db.events = db.events.filter((e) => e.profile_id !== id);
    }
    return result;
  };

  // ----- the AI path for label_notes -----
  function labelAnswer(text, rewrite) {
    const pieces = split(text).map((piece) => ({ topic: suggest(piece), text: piece }));
    if (rewrite && pieces.length) pieces[0].text = `${pieces[0].text} (polished by the AI)`;
    return { pieces };
  }
  const prepare = api.ai_prepare;
  api.ai_prepare = (task, payload) => {
    if (task !== 'label_notes') return prepare(task, payload);
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return fail('bad_payload');
    if (typeof payload.text !== 'string' || !payload.text.trim()) return fail('bad_payload');
    if (payload.text.trim().length > MAX_INPUT) return fail('notes_too_long');
    const { mode } = aiState();
    if (mode === 'none') return fail('no_ai');
    const proposal = { id: uid(), profile_id: db.active, task, payload, status: 'pending', parsed: null };
    db.proposals[proposal.id] = proposal;
    log(db.active, 'ai_request', proposal.id, { task, provider: mode === 'connected' ? 'claude_code' : 'copy_paste' });
    const sent = [
      { label_key: 'ai.sent.language', chars: String(payload.language || '').length },
      { label_key: 'ai.sent.notes_text', chars: String(payload.text || '').length },
      { label_key: 'ai.sent.notes_contacts_withheld', chars: null },
    ];
    return ok({
      proposal_id: proposal.id,
      prompt: `(mock prompt) Cut the text into pieces, copy each exactly, give each a topic.\n\n<data name="text">\n${payload.text}\n</data>\n\nAnswer with one JSON object inside a \`\`\`json code block and nothing else.`,
      sent,
      mode,
    });
  };
  const submit = api.ai_submit_answer;
  api.ai_submit_answer = (proposalId, text) => {
    const proposal = db.proposals[proposalId];
    if (!proposal || proposal.task !== 'label_notes') return submit(proposalId, text);
    const fenced = String(text || '').match(/```[a-z]*\s*([\s\S]*?)```/i);
    let value = null;
    try {
      value = JSON.parse(fenced ? fenced[1] : String(text || ''));
    } catch (exc) {
      value = null;
    }
    if (!value || !Array.isArray(value.pieces)) {
      const errors = ['pieces: is required but missing'];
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
    if (result.ok && proposal && proposal.task === 'label_notes' && result.data.status === 'done') {
      const value = proposal.parsed || labelAnswer(proposal.payload.text, params.get('ai_answer') === 'rewrite');
      proposal.parsed = value;
      result.data.result = value;
    }
    return result;
  };

  // ----- Your Data methods -----
  Object.assign(api, {
    notes_overview() {
      if (needProfile()) return needProfile();
      const all = notesOf(db.active);
      const topics = TOPICS.map((key) => {
        const blocks = all[key] || [];
        return {
          key,
          blocks: blocks.length,
          characters: blocks.reduce((n, b) => n + b.text.length, 0),
          updated_at: blocks.length ? stamps[`${db.active}/${key}`] || now() : null,
        };
      });
      const documents = db.documents.filter((d) => d.profile_id === db.active && d.kind === 'resume').length;
      return ok({ topics, inbox: (all._inbox || []).length, documents });
    },
    notes_topic(key) {
      if (needProfile()) return needProfile();
      if (!isTopic(key)) return fail('bad_topic');
      return ok({ key, blocks: copy(topicOf(db.active, key)) });
    },
    notes_prepare(text, useAi = false, inboxIds = null) {
      if (needProfile()) return needProfile();
      // Sorting the inbox: the server builds the text from the notes and keeps their ids (origins).
      const blocks = inboxIds === null ? null : inboxBlocks(inboxIds);
      if (blocks && blocks.error) return blocks.error;
      if (blocks) {
        if (!blocks.length) return fail('empty_text');
        text = blocks.map((b) => b.text).join('\n\n');
      }
      if (typeof text !== 'string') return fail('bad_request');
      const clean = text.trim();
      if (!clean) return fail('empty_text');
      if (clean.length > MAX_INPUT) return fail('notes_too_long', `Add at most ${MAX_INPUT} characters at a time`);
      if (useAi === true) {
        if (aiState().mode === 'none') return fail('no_ai');
        return ok({ mode: 'ai', task: 'label_notes', payload: { language: db.settings.language || 'en', text: clean } });
      }
      const cut = blocks
        ? blocks.flatMap((b) => split(b.text).map((p) => [p, [b.id]]))
        : split(clean).map((p) => [p, null]);
      if (cut.length > MAX_PIECES) return fail('too_many_pieces', `This text makes ${cut.length} notes`);
      return ok({
        mode: 'local',
        pieces: cut.map(([p, origins]) => (origins ? { text: p, topic: suggest(p), origins } : { text: p, topic: suggest(p) })),
      });
    },
    notes_from_answer(proposalId, inboxIds = null) {
      if (needProfile()) return needProfile();
      const blocks = inboxIds === null ? null : inboxBlocks(inboxIds);
      if (blocks && blocks.error) return blocks.error;
      const proposal = db.proposals[proposalId];
      if (!proposal || proposal.profile_id !== db.active) return fail('not_found');
      if (proposal.task !== 'label_notes') return fail('bad_task');
      if (proposal.status !== 'pending') return fail('not_pending');
      if (!proposal.parsed) return fail('bad_answer', 'There is no answer to use yet');
      const original = squash(proposal.payload.text);
      const items = proposal.parsed.pieces.filter((p) => p && typeof p === 'object');
      const bad = items.map((p, i) => (squash(p.text || '') && original.includes(squash(p.text)) ? 0 : i + 1)).filter(Boolean);
      if (bad.length) {
        proposal.status = 'rejected';
        const errors = bad.map((n) => `Piece ${n} is not the text as you wrote it.`);
        return fail('bad_answer', errors.join('\n'), { pieces: bad, errors });
      }
      const covered = items.map((p) => squash(p.text));
      const missing = split(proposal.payload.text).filter((p) => !covered.some((c) => c.includes(squash(p))));
      const pieces = items
        .map((p) => ({ text: p.text.trim(), topic: TOPICS.includes(p.topic) ? p.topic : 'other', left_out: false }))
        .concat(missing.map((p) => ({ text: p, topic: suggest(p), left_out: true })));
      if (blocks) {
        // The mock's stand-in for locating spans: a note is an origin when its text and the
        // piece's text contain one another (the inbox must still be the text that was sent).
        const same = squash(blocks.map((b) => b.text).join('\n\n')) === squash(proposal.payload.text);
        for (const piece of pieces) {
          const words = squash(piece.text);
          piece.origins = same
            ? blocks.filter((b) => squash(b.text).includes(words) || words.includes(squash(b.text))).map((b) => b.id)
            : [];
        }
      }
      proposal.status = pieces.length > MAX_PIECES ? 'rejected' : 'accepted';
      if (pieces.length > MAX_PIECES) return fail('too_many_pieces', `This text makes ${pieces.length} notes`);
      return ok({ pieces, left_out: missing.length });
    },
    notes_confirm(pieces, source) {
      if (needProfile()) return needProfile();
      if (!SOURCES.includes(source)) return fail('bad_source');
      if (!Array.isArray(pieces)) return fail('bad_request');
      if (pieces.length > MAX_PIECES) return fail('too_many_pieces');
      for (const piece of pieces) {
        if (!piece || typeof piece !== 'object') return fail('bad_request');
        if (!TOPICS.includes(piece.topic)) return fail('bad_topic');
        if (typeof piece.text !== 'string' || !piece.text.trim()) return fail('empty_text');
        if (piece.text.trim().length > MAX_PIECE) return fail('note_too_long');
      }
      const inbox = topicOf(db.active, '_inbox');
      let added = 0;
      let skipped = 0;
      const topics = new Set();
      const used = new Set(); // inbox notes named by a confirmed piece: only those leave the inbox
      for (const piece of pieces) {
        const origins = Array.isArray(piece.origins) ? piece.origins.filter((o) => typeof o === 'string') : [];
        const known = inbox.filter((b) => origins.includes(b.id));
        known.forEach((b) => used.add(b));
        const origin = known[0];
        if (append(db.active, piece.topic, piece.text, origin ? origin.source : source)) {
          added += 1;
          topics.add(piece.topic);
        } else {
          skipped += 1;
        }
      }
      notesOf(db.active)._inbox = inbox.filter((b) => !used.has(b));
      if (pieces.length) log(db.active, 'notes_added', null, { added, skipped, source, topics: Array.from(topics).sort() });
      return ok({ added, skipped });
    },
    // A note about a fact to check (notes.fact_note_text): the app's first line, then the details.
    notes_add_fact(fact, verdict, detail) {
      if (needProfile()) return needProfile();
      if (typeof fact !== 'string' || !squash(fact)) return fail('empty_text');
      const choice = verdict === '' || verdict === null || verdict === undefined ? null : verdict;
      if (choice !== null && !['true', 'untrue', 'partly'].includes(choice)) return fail('bad_request');
      const details = typeof detail === 'string' ? detail.trim() : '';
      if (choice === null && !details) return fail('empty_text');
      const fr = (db.settings.language || 'en') === 'fr';
      const labels = fr
        ? { true: 'Vrai', untrue: 'Faux', partly: 'En partie vrai', none: 'À propos de' }
        : { true: 'True', untrue: 'Not true', partly: 'Partly true', none: 'About' };
      const label = labels[choice || 'none'];
      const line = fr ? `${label} : « ${squash(fact)} »` : `${label}: “${squash(fact)}”`;
      const text = details ? `${line}\n${details}` : line;
      if (text.length > MAX_PIECE) return fail('note_too_long');
      const block = append(db.active, 'facts', text, 'fact_check');
      log(db.active, 'notes_added', null, { added: block ? 1 : 0, skipped: block ? 0 : 1, source: 'fact_check', topics: block ? ['facts'] : [] });
      return ok({ added: Boolean(block), topic: 'facts' });
    },
    notes_inbox() {
      if (needProfile()) return needProfile();
      const blocks = copy(topicOf(db.active, '_inbox'));
      return ok({ blocks, count: blocks.length, ids: blocks.map((b) => b.id), text: blocks.map((b) => b.text).join('\n\n'), more: 0 });
    },
    notes_block_replace(key, id, text) {
      if (needProfile()) return needProfile();
      if (!isTopic(key)) return fail('bad_topic');
      if (typeof text !== 'string') return fail('bad_request');
      if (!text.trim()) return fail('empty_text');
      if (text.trim().length > MAX_PIECE) return fail('note_too_long');
      const block = topicOf(db.active, key).find((b) => b.id === id);
      if (!block) return fail('not_found');
      block.text = text.trim();
      touch(db.active, key);
      return ok(copy(block));
    },
    notes_block_delete(key, id) {
      if (needProfile()) return needProfile();
      if (!isTopic(key)) return fail('bad_topic');
      const blocks = topicOf(db.active, key);
      const index = blocks.findIndex((b) => b.id === id);
      if (index < 0) return fail('not_found');
      blocks.splice(index, 1);
      touch(db.active, key);
      return ok(null);
    },
    activity_list(kind, page) {
      if (needProfile()) return needProfile();
      if (kind !== null && !KINDS.includes(kind)) return fail('bad_request');
      if (!Number.isInteger(page) || page < 1) return fail('bad_request');
      const mine = newestFirst(db.events.filter((e) => e.profile_id === db.active && (!kind || e.kind === kind)));
      const total = mine.length;
      return ok({
        events: copy(mine.slice((page - 1) * PAGE, page * PAGE)).map(({ profile_id, ...rest }) => rest),
        page,
        pages: Math.max(1, Math.ceil(total / PAGE)),
        total,
      });
    },
    activity_production() {
      if (needProfile()) return needProfile();
      const mine = db.events.filter((e) => e.profile_id === db.active);
      const rows = db.documents
        .filter((d) => d.profile_id === db.active)
        .slice()
        .reverse()
        .map((d) => ({
          id: d.id,
          title: d.title,
          kind: d.kind,
          language: d.language,
          created_at: d.created_at,
          updated_at: d.updated_at,
          saves: Math.max(mine.filter((e) => e.kind === 'document_saved' && e.ref_id === d.id).length, d.versions.length),
          exports: newestFirst(mine.filter((e) => e.kind === 'document_exported' && e.ref_id === d.id))
            .map((e) => ({ id: e.id, date: e.created_at, path: e.data.path, file: e.data.file, exists: e.data.exists !== false })),
        }));
      return ok(rows);
    },
    activity_reveal(id) {
      if (needProfile()) return needProfile();
      const event = db.events.find((e) => e.id === id && e.profile_id === db.active && e.kind === 'document_exported');
      if (!event || event.data.exists === false) return fail('not_found');
      console.info('[mock] would show in Finder:', event.data.path);
      return ok(null);
    },
    documents_by_industry() {
      if (needProfile()) return needProfile();
      const groups = new Map();
      const docs = db.documents.filter((d) => d.profile_id === db.active && d.kind === 'resume');
      docs.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
      for (const doc of docs) {
        const name = (doc.industry || '').trim();
        const key = name.toLowerCase();
        if (!groups.has(key)) groups.set(key, { names: [], documents: [] });
        const group = groups.get(key);
        if (name) group.names.push(name);
        group.documents.push(env.summary(doc));
      }
      const keys = Array.from(groups.keys()).filter(Boolean).sort();
      if (groups.has('')) keys.push('');
      return ok(keys.map((key) => ({ industry: key ? groups.get(key).names.sort()[0] : null, documents: groups.get(key).documents })));
    },
    data_export() {
      if (needProfile()) return needProfile();
      if (params.get('dialog') === 'cancel') return fail('cancelled');
      const profile = db.profiles.find((p) => p.id === db.active);
      const stamp = today().replace(/-/g, '');
      const file = `tailored-data-${profile ? profile.name : 'profile'}-${stamp}.zip`;
      const notes = copy(notesOf(db.active));
      const documents = copy(db.documents.filter((d) => d.profile_id === db.active && d.kind === 'resume'));
      const letters = copy(db.documents.filter((d) => d.profile_id === db.active && d.kind === 'letter'));
      db.lastExport = { file, notes, documents, letters };
      const count = Object.values(notes).reduce((n, blocks) => n + blocks.length, 0);
      log(db.active, 'data_exported', null, { file, notes: count, documents: documents.length, letters: letters.length });
      return ok({ path: `~/Downloads/${file}`, file, notes: count, documents: documents.length, letters: letters.length });
    },
    data_import() {
      if (needProfile()) return needProfile();
      if (params.get('dialog') === 'cancel') return fail('cancelled');
      if (params.get('import') === 'hostile') {
        return fail('not_our_archive', "This file was not made by Tailored CV + CL's Download my data");
      }
      const archive = db.lastExport || {
        file: 'tailored-data-Camille Durand-20261201.zip',
        notes: Object.fromEntries(Object.entries(SAMPLE_NOTES).map(([k, list]) => [k, list.map(([source, text]) => ({ source, text }))])),
        documents: [],
      };
      const result = { notes_added: 0, notes_skipped: 0, documents_added: 0, documents_skipped: 0, letters_added: 0, letters_skipped: 0, warnings: [], file: archive.file };
      for (const key of Object.keys(archive.notes)) {
        for (const block of archive.notes[key]) {
          if (append(db.active, key, block.text, 'import')) result.notes_added += 1;
          else result.notes_skipped += 1;
        }
      }
      const incoming = archive.documents.map((doc) => ['resume', doc]).concat((archive.letters || []).map((doc) => ['letter', doc]));
      for (const [kind, doc] of incoming) {
        const counter = kind === 'letter' ? 'letters' : 'documents';
        const same = db.documents.some(
          (d) => d.profile_id === db.active && d.kind === kind && d.title === doc.title && JSON.stringify(d.content) === JSON.stringify(doc.content)
        );
        if (same) {
          result[`${counter}_skipped`] += 1;
          continue;
        }
        const meta = { category: doc.category, company: doc.company, role: doc.role, industry: doc.industry };
        env.addDocument(db.active, kind, doc.title, doc.language, copy(doc.content), doc.template, meta);
        result[`${counter}_added`] += 1;
      }
      if (params.get('import') === 'warnings') {
        result.warnings.push(
          { code: 'unsafe_name', name: '../../evil.md' },
          { code: 'unknown_file', name: 'notes/diary.md' },
          { code: 'not_text', name: 'notes/skills.md' }
        );
      }
      log(db.active, 'data_imported', null, { file: archive.file, notes_added: result.notes_added, documents_added: result.documents_added, letters_added: result.letters_added });
      return ok(result);
    },
  });
}
