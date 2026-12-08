// The browser mock for "Import a file" (bridge.js installs it). Same envelopes and error codes as
// api.py; nothing persisted. Whatever the file, the mock "reads" the same invented résumé (or
// letter) of Camille Durand. Options: ?import=fail (the file has no text), ?import=pages (a Pages
// file without its preview), ?import=sort (three lines left "To sort"), ?import=check (the words
// differ: saving needs the second confirmation; so does a file whose name holds "differs").

import { list as listTemplates } from '../doc/templates.js';

const RESUME_LINES = [
  ['Camille Durand', 'header.name'],
  ['Responsable export', 'header.title'],
  ['camille.durand@example.fr · 06 12 34 56 78 · Lyon', 'header.contacts'],
  ['EXPÉRIENCE', 'sections.s1.title'],
  ['Responsable export · Maison Verlaine · depuis 09/2020', 'sections.s1.entries.e1'],
  ['• Ouverture de douze marchés en Europe du Sud.', 'sections.s1.entries.e1.bullets.b1.text'],
  ['• Suivi de 60 clients industriels.', 'sections.s1.entries.e1.bullets.b2.text'],
  ['FORMATION', 'sections.s2.title'],
  ['Master Commerce international · Université Lyon 3 · 2016 – 2018', 'sections.s2.entries.e2'],
  ['COMPÉTENCES', 'sections.s3.title'],
  ['Négociation, Salesforce, Prévisions', 'sections.s3.entries.e3.tags'],
  ['Références sur demande', null],
  ['Page 1/1', null],
  ['Mise à jour en décembre', null],
];

function resumeContent(toSort) {
  const content = {
    schema: 1,
    kind: 'resume',
    language: 'fr',
    header: {
      name: 'Camille Durand',
      title: 'Responsable export',
      photo: null,
      contacts: [
        { id: 'c1', type: 'email', label: 'camille.durand@example.fr', url: '' },
        { id: 'c2', type: 'phone', label: '06 12 34 56 78', url: '' },
        { id: 'c3', type: 'city', label: 'Lyon', url: '' },
      ],
    },
    sections: [
      { id: 's1', type: 'experience', title: 'EXPÉRIENCE', visible: true, entries: [entry('e1', {
        title: 'Responsable export', organisation: 'Maison Verlaine', start: 'depuis 09/2020',
        bullets: [{ id: 'b1', text: 'Ouverture de douze marchés en Europe du Sud.' }, { id: 'b2', text: 'Suivi de 60 clients industriels.' }],
      })] },
      { id: 's2', type: 'education', title: 'FORMATION', visible: true, entries: [entry('e2', {
        title: 'Master Commerce international', organisation: 'Université Lyon 3', start: '2016', end: '2018',
      })] },
      { id: 's3', type: 'skills', title: 'COMPÉTENCES', visible: true, entries: [entry('e3', { tags: ['Négociation', 'Salesforce', 'Prévisions'] })] },
    ],
  };
  if (toSort.length) {
    content.sections.push({ id: 's9', type: 'custom', title: 'À classer', visible: true, entries: [entry('e9', { text: toSort.join('\n') })] });
  }
  return content;
}

function entry(id, fields) {
  return { id, visible: true, title: '', organisation: '', place: '', start: '', end: '', link: '', tags: [], text: '', bullets: [], ...fields };
}

const LETTER_LINES = [
  ['Camille Durand', 'sender.name'],
  ['camille.durand@example.fr', 'sender.contacts.c1.label'],
  ['Calvane Pompes', 'recipient.lines.r1.text'],
  ['Lyon, le 8 décembre 2026', 'place_date'],
  ['Objet : candidature au poste de responsable export', 'subject'],
  ['Madame, Monsieur,', 'greeting'],
  ['Responsable export depuis cinq ans, j\'ai ouvert douze marchés en Europe du Sud.', 'paragraphs.p1.text'],
  ['Je serais heureuse de vous présenter mes résultats lors d\'un entretien.', 'paragraphs.p2.text'],
  ['Je vous prie d\'agréer, Madame, Monsieur, mes salutations distinguées.', 'closing'],
  ['Camille Durand', 'signature.name'],
];

function letterContent() {
  return {
    schema: 1,
    kind: 'letter',
    language: 'fr',
    sender: { name: 'Camille Durand', title: '', contacts: [{ id: 'c1', type: 'email', label: 'camille.durand@example.fr', url: '' }] },
    recipient: { lines: [{ id: 'r1', text: 'Calvane Pompes' }] },
    place_date: 'Lyon, le 8 décembre 2026',
    subject: 'Objet : candidature au poste de responsable export',
    greeting: 'Madame, Monsieur,',
    paragraphs: [
      { id: 'p1', text: LETTER_LINES[6][0], hidden: false },
      { id: 'p2', text: LETTER_LINES[7][0], hidden: false },
    ],
    closing: LETTER_LINES[8][0],
    signature: { name: 'Camille Durand' },
  };
}

export function installImportMock(api, env) {
  const { db, params, ok, fail, uid, copy, needProfile, aiState, addDocument, summary } = env;
  db.imports = {};
  db.importTasks = {};
  const option = params.get('import') || '';
  // How long the mock takes to read a file (?import_ms=, 900 by default; the JS tests use less).
  const readMs = Math.max(50, Number(params.get('import_ms')) || 900);

  function differs(item) {
    return option === 'check' || String(item.file_name).includes('differs');
  }

  function own(id) {
    const item = db.imports[id];
    return item && item.profile_id === db.active ? item : null;
  }

  function lines(item) {
    const keep = option === 'sort' || item.kind === 'letter' ? null : 11; // without ?import=sort: no leftovers
    const source = item.kind === 'letter' ? LETTER_LINES : RESUME_LINES.slice(0, keep || RESUME_LINES.length);
    const shown = source.map(([text, path], i) => ({ n: i + 1, page: 1, text, source: 'body', literal: false, paths: path ? [path] : [], to_sort: !path }));
    // A move: the mock only follows "To sort" (the real app builds the document again).
    for (const move of item.moves || []) {
      const line = shown.find((l) => l.n === move.n);
      if (!line) continue;
      if (move.target.to === 'to_sort') Object.assign(line, { paths: [], to_sort: true });
      else Object.assign(line, { to_sort: false, paths: line.paths.length ? line.paths : ['sections.s3.entries.e3.tags'] });
    }
    return shown;
  }

  function view(item) {
    if (!item.ready) return { id: item.id, ready: false, file_name: item.file_name };
    const shown = lines(item);
    const toSort = shown.filter((l) => l.to_sort).map((l) => l.text);
    const content = item.ai && item.ai.content ? item.ai.content : item.kind === 'letter' ? letterContent() : resumeContent(toSort);
    content.language = item.language;
    return copy({
      id: item.id, ready: true, file_id: item.file_id, file_name: item.file_name, file_type: item.file_type, pages: 1,
      title: item.file_name.replace(/\.[^.]+$/, ''), kind: item.kind, zone_kind: item.zone_kind, guessed_kind: item.zone_kind,
      language: item.language, template: item.template, content, lines: shown, to_sort: toSort.length,
      to_sort_lines: shown.filter((l) => l.to_sort).map((l) => l.n), dropped_words: [], notes: [],
      check: differs(item) ? { ok: false, missing: ['Verlaine'], extra: [] } : { ok: true, missing: [], extra: [] },
      source_check: item.file_type === 'docx' ? { kind: 'docx', ok: true, missing: [], extra: [], missing_count: 0, extra_count: 0 } : { kind: item.file_type, ok: null },
      warnings: [], hyphen_joins: 0, dropped_imports: [], can_undo_move: (item.moves || []).length > 0,
      outline: item.kind === 'letter' ? { kind: 'letter', paragraphs: [LETTER_LINES[6][0].slice(0, 60), LETTER_LINES[7][0].slice(0, 60)] }
        : { kind: 'resume', sections: [
          { type: 'experience', title: 'EXPÉRIENCE', entries: ['Responsable export · Maison Verlaine · depuis 09/2020'] },
          { type: 'education', title: 'FORMATION', entries: ['Master Commerce international'] },
          { type: 'skills', title: 'COMPÉTENCES', entries: ['Négociation, Salesforce, Prévisions'] }] },
      photo_url: null, use_photo: true,
      layout_warning: item.file_type !== 'docx', ai: item.ai ? item.ai.report : null,
    });
  }

  function taskView(task) {
    const elapsed = Date.now() - task.started;
    const done = elapsed > readMs;
    const failed = done && (option === 'fail' || option === 'pages' || task.fail);
    const status = failed ? 'failed' : done ? 'done' : 'running';
    if (done && !failed) db.imports[task.import_id].ready = true;
    const fill = done ? 1 : Math.min(0.9, elapsed / readMs);
    return {
      id: task.id, kind: 'import', profile_id: task.profile_id, status,
      stage: elapsed > readMs / 2 ? 'import.stage.structuring' : 'import.stage.reading', progress: fill, fill,
      state: failed ? 'failed' : done ? 'complete' : 'running',
      result: status === 'done' ? { import_id: task.import_id } : null,
      error: failed ? (option === 'pages' ? 'import_pages_export' : 'import_no_text') : null,
      input: { import_id: task.import_id },
    };
  }

  const baseTaskGet = api.task_get;
  api.task_get = (id) => {
    const task = db.importTasks[id];
    if (!task) return baseTaskGet(id);
    if (task.profile_id !== db.active) return fail('not_found');
    return ok(taskView(task));
  };
  const baseRetry = api.task_retry;
  api.task_retry = (id) => {
    const task = db.importTasks[id];
    if (!task) return baseRetry(id);
    delete db.importTasks[id];
    const next = { ...task, id: uid(), started: Date.now() };
    db.importTasks[next.id] = next;
    return ok({ task_id: next.id });
  };

  // Copy-paste mode: a pasted answer for an import needs "kind" and "language" (the real schema
  // checks the line numbers too).
  const submit = api.ai_submit_answer;
  api.ai_submit_answer = (proposalId, text) => {
    const proposal = db.proposals[proposalId];
    if (!proposal || !String(proposal.task).startsWith('import_')) return submit(proposalId, text);
    if (proposal.profile_id !== db.active) return fail('not_found');
    const fenced = String(text || '').match(/```[a-z]*\s*([\s\S]*?)```/i);
    let value = null;
    try {
      value = JSON.parse(fenced ? fenced[1] : String(text || ''));
    } catch (exc) {
      value = null;
    }
    if (!value || typeof value !== 'object' || !['resume', 'letter'].includes(value.kind)) {
      const errors = ['kind: is required but missing'];
      return fail('bad_answer', errors.join('\n'), { errors, correction: `Your previous answer could not be used. Please fix these problems:\n- ${errors[0]}` });
    }
    proposal.parsed = value;
    return ok({ value });
  };

  api.import_start = (fileId, kind) => {
    if (needProfile()) return needProfile();
    const file = (db.sources || []).find((s) => s.id === fileId && s.profile_id === db.active);
    if (!file) return fail('not_found');
    if (kind !== null && kind !== undefined && kind !== 'resume' && kind !== 'letter') return fail('bad_request');
    const item = {
      id: uid(), profile_id: db.active, file_id: file.id, file_name: file.original_name, zone_kind: file.kind,
      file_type: file.extension.replace('.', ''), kind: kind || file.kind, language: 'fr', template: 'classic',
      ready: false, ai: null, proposal: null,
    };
    db.imports[item.id] = item;
    const task = { id: uid(), profile_id: db.active, import_id: item.id, started: Date.now() };
    db.importTasks[task.id] = task;
    return ok({ import_id: item.id, task_id: task.id });
  };
  api.import_get = (id) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    return item ? ok(view(item)) : fail('not_found');
  };
  api.import_update = (id, choices) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item) return fail('not_found');
    if (!item.ready) return fail('not_pending');
    const next = { kind: item.kind, language: item.language, template: item.template, ...(choices || {}) };
    if (!['resume', 'letter'].includes(next.kind) || !['en', 'fr'].includes(next.language) || !listTemplates().some(({ key }) => key === next.template)) {
      return fail('bad_request');
    }
    if (next.kind !== item.kind) item.ai = null;
    Object.assign(item, { kind: next.kind, language: next.language, template: next.template });
    return ok(view(item));
  };
  api.import_ai_prepare = (id, layout) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item) return fail('not_found');
    const { mode } = aiState();
    if (mode === 'none') return fail('no_ai');
    const task = layout === true ? 'import_layout' : 'import_structure';
    const payload = { kind: item.kind, language: item.language, lines: lines(item).map((l) => `${l.n}| ${l.text}`).join('\n') };
    const proposal = { id: uid(), profile_id: db.active, task, payload, status: 'pending', parsed: null };
    db.proposals[proposal.id] = proposal;
    item.proposal = proposal.id;
    return ok({
      proposal_id: proposal.id,
      prompt: `(mock prompt)\n\n${payload.lines}\n\nAnswer with one JSON object inside a \`\`\`json code block and nothing else.`,
      sent: [{ label_key: 'import.sent.lines', chars: payload.lines.length }, { label_key: 'import.sent.contacts_withheld', chars: null }],
      mode, task, import_id: item.id, model: layout === true ? 'opus' : null,
    });
  };
  api.import_ai_apply = (id, proposalId) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item || item.proposal !== proposalId) return fail('not_found');
    const proposal = db.proposals[proposalId];
    const layout = proposal && proposal.task === 'import_layout';
    const shown = lines(item);
    const toSort = shown.filter((l) => l.to_sort).length;
    item.ai = {
      content: null,
      report: {
        kind: item.kind, unknown: [], duplicates: [], left_out: [], template: layout ? 'modern' : null, fonts: layout ? ['name'] : [],
        dropped_fonts: [], model: layout && aiState().mode === 'connected' ? 'opus' : null, task: proposal ? proposal.task : null,
        changes: { kind_changed: false, sections: [3, 3], entries: [3, 3], to_sort: [toSort, toSort], lines_moved: 0 },
      },
    };
    if (layout) item.template = 'modern';
    if (proposal) proposal.status = 'accepted';
    return ok(view(item));
  };
  api.import_ai_undo = (id) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item) return fail('not_found');
    item.ai = null;
    return ok(view(item));
  };
  api.import_move = (id, line, target) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item) return fail('not_found');
    if (!item.ready) return fail('not_pending');
    if (!Number.isInteger(line) || !lines(item).some((l) => l.n === line)) return fail('bad_request');
    if (!target || typeof target.to !== 'string') return fail('bad_request');
    item.moves = [...(item.moves || []), { n: line, target: copy(target) }];
    return ok(view(item));
  };
  api.import_move_undo = (id) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item) return fail('not_found');
    if (!(item.moves || []).length) return fail('not_pending');
    item.moves = item.moves.slice(0, -1);
    return ok(view(item));
  };
  api.import_confirm = (id, title, saveAnyway) => {
    if (needProfile()) return needProfile();
    const item = own(id);
    if (!item || !item.ready) return fail(item ? 'not_pending' : 'not_found');
    if (differs(item) && saveAnyway !== true) {
      return fail('check_failed', 'The words of the document differ from the file\'s', { document: { missing: ['Verlaine'], extra: [] } });
    }
    const shown = view(item);
    const name = typeof title === 'string' && title.trim() ? title.trim() : shown.title;
    const doc = addDocument(db.active, item.kind, name, item.language, shown.content, item.template);
    delete db.imports[id];
    return ok(summary(doc));
  };
  api.import_discard = (id) => {
    if (needProfile()) return needProfile();
    if (!own(id)) return fail('not_found');
    delete db.imports[id];
    return ok(null);
  };
  // For the JS tests only (the app has no such endpoint): the imports read but not saved.
  api.test_pending_imports = () => {
    if (needProfile()) return needProfile();
    return ok(Object.values(db.imports).filter((i) => i.profile_id === db.active && i.ready)
      .map((i) => ({ id: i.id, file_name: i.file_name, kind: i.kind })));
  };
}
