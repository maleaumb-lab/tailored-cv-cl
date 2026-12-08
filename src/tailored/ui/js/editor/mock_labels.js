// The browser mock for keyword labels (bridge.js installs it): the profile's label groups, the
// "Show labels" view, and "Suggest labels". Same envelopes and error codes as api.py; nothing
// persisted. The sample résumé and letters open with three groups and a few labels
// (fixtures/sample_labels.json); ?labels=none leaves them out.
// Connected mode: a run answers with words found in the document (and one that is not, to
// show what is dropped). Copy-paste mode: window.tailoredMockLabelAnswer() gives an answer.

import * as rules from '../doc/labels.js';

const COLORS = rules.COLORS;
const STARTERS = {
  en: ['Skills', 'Results', 'Leadership', 'Tools', 'Languages'],
  fr: ['Compétences', 'Résultats', 'Leadership', 'Outils', 'Langues'],
};
// Words the canned answer looks for, by group name (case ignored).
const CANNED = {
  tools: ['HubSpot', 'Excel', 'Notion', 'Salesforce', 'CRM'],
  outils: ['HubSpot', 'Excel', 'Notion', 'Salesforce', 'CRM'],
  results: ['million euros', '24 industrial customers', '60 new accounts'],
  'résultats': ['millions d\'euros', 'trois nouveaux réseaux'],
  leadership: ['coached', 'Led a team'],
  skills: ['Negotiation', 'Forecasting', 'Key accounts'],
  'compétences': ['Negotiation', 'Forecasting'],
  languages: ['Spanish', 'English'],
  langues: ['espagnol', 'anglais'],
};

export function installLabelsMock(api, env) {
  const { db, params, ok, fail, uid, needProfile, aiState, copy } = env;
  db.labelGroups = db.labelGroups || {}; // profile id -> [{id, name, color, position}]
  db.labelViews = db.labelViews || {};
  const mine = () => (db.labelGroups[db.active] = db.labelGroups[db.active] || []);
  const key = (name) => String(name).trim().split(/\s+/).join(' ').normalize('NFC').toLowerCase(); // label_groups._key

  function nameError(name, except = null) {
    if (typeof name !== 'string' || !name.trim()) return fail('name_empty', 'Give the group a name');
    if (Array.from(name.trim()).length > 40) return fail('name_too_long', 'At most 40 characters');
    if (mine().some((g) => g.id !== except && key(g.name) === key(name))) return fail('name_taken', 'A group has this name');
    return null;
  }

  function make(name, color) {
    const list = mine();
    const used = new Set(list.map((g) => g.color));
    const group = { id: uid().slice(0, 12), name: name.trim(), color: color || COLORS.find((c) => !used.has(c)) || COLORS[list.length % COLORS.length], position: list.length };
    list.push(group);
    return group;
  }

  const renumber = () => mine().forEach((g, i) => { g.position = i; });

  Object.assign(api, {
    label_groups_list() {
      if (needProfile()) return needProfile();
      return ok({ groups: copy(mine()), view: { shown: false, bands: false, ...(db.labelViews[db.active] || {}) }, colors: COLORS.slice() });
    },
    label_group_create(name, color = null) {
      if (needProfile()) return needProfile();
      const bad = nameError(name);
      if (bad) return bad;
      if (color !== null && !COLORS.includes(color)) return fail('bad_color', 'Not a label colour');
      if (mine().length >= 40) return fail('too_many_groups', 'At most 40 groups');
      return ok(copy(make(name, color)));
    },
    label_group_update(id, fields) {
      if (needProfile()) return needProfile();
      const g = mine().find((x) => x.id === id);
      if (!g) return fail('not_found');
      if (!fields || typeof fields !== 'object' || !Object.keys(fields).length || Object.keys(fields).some((k) => k !== 'name' && k !== 'color')) return fail('bad_request');
      if ('name' in fields) {
        const bad = nameError(fields.name, id);
        if (bad) return bad;
      }
      if ('color' in fields && !COLORS.includes(fields.color)) return fail('bad_color', 'Not a label colour');
      if ('name' in fields) g.name = fields.name.trim();
      if ('color' in fields) g.color = fields.color;
      return ok(copy(g));
    },
    label_groups_reorder(ids) {
      if (needProfile()) return needProfile();
      const list = mine();
      if (!Array.isArray(ids) || ids.length !== list.length || new Set(ids).size !== ids.length || ids.some((id) => !list.some((g) => g.id === id))) return fail('bad_request');
      db.labelGroups[db.active] = ids.map((id) => list.find((g) => g.id === id));
      renumber();
      return ok(copy(mine()));
    },
    label_group_delete(id) {
      if (needProfile()) return needProfile();
      if (!mine().some((g) => g.id === id)) return fail('not_found');
      db.labelGroups[db.active] = mine().filter((g) => g.id !== id);
      renumber();
      return ok(null);
    },
    label_groups_add_starters() {
      if (needProfile()) return needProfile();
      const lang = (db.settings && db.settings.language) === 'fr' || params.get('lang') === 'fr' ? 'fr' : 'en';
      for (const name of STARTERS[lang]) if (!mine().some((g) => key(g.name) === key(name)) && mine().length < 40) make(name, null);
      return ok(copy(mine()));
    },
    labels_set_view(view) {
      if (needProfile()) return needProfile();
      if (!view || typeof view !== 'object' || !Object.keys(view).length || Object.entries(view).some(([k, v]) => (k !== 'shown' && k !== 'bands') || typeof v !== 'boolean')) return fail('bad_request');
      db.labelViews[db.active] = { shown: false, bands: false, ...(db.labelViews[db.active] || {}), ...view };
      return ok(copy(db.labelViews[db.active]));
    },
    labels_suggest_prepare(content, kind) {
      if (needProfile()) return needProfile();
      if (kind !== 'resume' && kind !== 'letter') return fail('bad_request');
      if (!content || content.kind !== kind) return fail('invalid_content', 'Not a document of this kind');
      if (!mine().length) return fail('bad_request', 'Make a label group first');
      const { mode } = aiState();
      if (mode === 'none') return fail('no_ai');
      const fields = Array.from(rules.fieldTexts(content), ([path, text]) => ({ path, text })).filter((f) => f.text.trim());
      const payload = { language: content.language, kind, fields: JSON.stringify(fields), groups: JSON.stringify(mine().map((g) => g.name)) };
      const proposal = { id: uid(), profile_id: db.active, task: 'suggest_labels', payload, status: 'pending', parsed: null, content: copy(content) };
      db.proposals[proposal.id] = proposal;
      return ok({
        proposal_id: proposal.id,
        prompt: `(mock prompt: suggest labels)\n\n${JSON.stringify(payload, null, 2)}\n\nAnswer with one JSON object inside a \`\`\`json code block and nothing else.`,
        sent: [
          { label_key: 'ai.sent.resume_language', chars: payload.language.length },
          { label_key: 'ai.sent.document_kind', chars: kind.length },
          { label_key: 'ai.sent.document_fields', chars: payload.fields.length },
          { label_key: 'ai.sent.label_groups', chars: payload.groups.length },
          { label_key: 'ai.sent.contacts_withheld', chars: null },
        ],
        mode,
        task: 'suggest_labels',
      });
    },
    labels_suggest_check(proposalId, content) {
      if (needProfile()) return needProfile();
      const proposal = db.proposals[proposalId];
      if (!proposal || proposal.profile_id !== db.active || proposal.task !== 'suggest_labels') return fail('not_found');
      if (!proposal.parsed) return fail('not_pending', 'No answer yet');
      return ok(check(proposal.parsed, content));
    },
    labels_suggest_decide(proposalId, accepted) {
      if (needProfile()) return needProfile();
      if (typeof accepted !== 'boolean') return fail('bad_request');
      const proposal = db.proposals[proposalId];
      if (!proposal || proposal.profile_id !== db.active || proposal.task !== 'suggest_labels') return fail('not_found');
      if (proposal.status === 'pending') proposal.status = accepted ? 'accepted' : 'rejected';
      return ok(null);
    },
  });

  // label_suggest.check_answer: each item verbatim in its field, its group known, no overlap.
  function check(answer, content) {
    const out = [];
    let dropped = 0;
    const kind = rules.kindOf(content);
    const taken = (content.labels || []).slice();
    for (const item of (answer && Array.isArray(answer.labels) ? answer.labels : [])) {
      const g = item && mine().find((x) => key(x.name) === key(item.group));
      const text = item && rules.valueAt(content, item.path);
      if (!g || !rules.labelable(item.path, kind) || typeof text !== 'string' || typeof item.text !== 'string' || !item.text || item.text.length > rules.MAX_TEXT) {
        dropped += 1;
        continue;
      }
      const shown = rules.shownPositions(item.path, text);
      let found = null;
      for (let at = text.indexOf(item.text); at >= 0 && !found; at = text.indexOf(item.text, at + 1)) {
        const span = rules.snap(text, at, at + item.text.length, shown);
        if (span && !taken.some((l) => l.path === item.path && l.start < span[1] && span[0] < l.end)) found = span;
      }
      if (!found) {
        dropped += 1;
        continue;
      }
      const s = { path: item.path, start: found[0], end: found[1], text: text.slice(found[0], found[1]), group_id: g.id };
      taken.push(s);
      out.push(s);
    }
    return { suggestions: out, dropped };
  }

  function canned(content) {
    const labels = [];
    const fields = rules.fieldTexts(content);
    for (const g of mine()) {
      for (const words of CANNED[key(g.name)] || []) {
        for (const [path, text] of fields) {
          if (text.includes(words)) {
            labels.push({ path, text: words, group: g.name });
            break;
          }
        }
      }
    }
    if (!labels.length && mine().length) {
      const first = Array.from(fields).find(([, text]) => text.trim().split(/\s+/).length >= 2);
      if (first) labels.push({ path: first[0], text: first[1].trim().split(/\s+/).slice(0, 2).join(' '), group: mine()[0].name });
    }
    labels.push({ path: labels.length ? labels[0].path : 'header.title', text: 'words that are not there', group: mine().length ? mine()[0].name : 'x' });
    return { labels };
  }

  // Copy-paste mode: the answer's shape is label_suggest.ANSWER_SCHEMA.
  const submit = api.ai_submit_answer;
  api.ai_submit_answer = (proposalId, text) => {
    const proposal = db.proposals[proposalId];
    if (!proposal || proposal.task !== 'suggest_labels') return submit(proposalId, text);
    if (proposal.profile_id !== db.active) return fail('not_found');
    const source = String(text || '');
    const fenced = /```(?:json)?\s*([\s\S]*?)```/.exec(source);
    let value = null;
    try {
      value = JSON.parse(fenced ? fenced[1] : source);
    } catch (ignored) {
      value = null;
    }
    const keys = ['path', 'text', 'group'];
    const good = value && typeof value === 'object' && Array.isArray(value.labels) && Object.keys(value).length === 1
      && value.labels.every((l) => l && typeof l === 'object' && Object.keys(l).length === 3 && keys.every((k) => typeof l[k] === 'string'));
    if (!good) {
      const errors = ['$: must be {"labels": [{"path", "text", "group"}]}'];
      return fail('bad_answer', errors.join('\n'), { errors, correction: `Your previous answer could not be used. Please fix these problems:\n- ${errors[0]}` });
    }
    proposal.parsed = value;
    return ok({ value });
  };

  // Connected mode: the run ends with the canned answer.
  const getTask = api.task_get;
  api.task_get = (id) => {
    const result = getTask(id);
    const task = db.tasks[id];
    const proposal = task && db.proposals[task.input.proposal_id];
    if (result.ok && proposal && proposal.task === 'suggest_labels' && result.data.status === 'done') {
      proposal.parsed = proposal.parsed || canned(proposal.content);
      result.data.result = proposal.parsed;
    }
    return result;
  };
  // the status of the last suggest_labels proposal (pending, accepted, rejected), for the tests
  window.tailoredMockLabelProposal = () => {
    const proposal = Object.values(db.proposals).filter((p) => p.task === 'suggest_labels' && p.profile_id === db.active).slice(-1)[0];
    return proposal ? proposal.status : null;
  };
  window.tailoredMockLabelAnswer = () => {
    const proposal = Object.values(db.proposals).filter((p) => p.task === 'suggest_labels' && p.profile_id === db.active).slice(-1)[0];
    return proposal ? `\`\`\`json\n${JSON.stringify(canned(proposal.content), null, 2)}\n\`\`\`` : '';
  };

  // The samples' demo labels (fixtures/sample_labels.json), with their three groups.
  return function seedLabels(profileId, docs, demo, language) {
    if (params.get('labels') === 'none' || !demo) return;
    const before = db.active;
    db.active = profileId;
    const ids = {};
    for (const g of demo.groups) {
      const name = language === 'fr' ? g.fr : g.en;
      const found = mine().find((x) => key(x.name) === key(name));
      ids[g.key] = (found || make(name, g.color)).id;
    }
    db.active = before;
    for (const { content, set } of docs) {
      const list = [];
      for (const item of demo[set] || []) {
        const text = rules.valueAt(content, item.path);
        const at = typeof text === 'string' ? text.indexOf(item.text) : -1;
        if (at >= 0) list.push({ id: uid().slice(0, 8), group_id: ids[item.group], path: item.path, start: at, end: at + item.text.length, text: item.text });
      }
      if (list.length) content.labels = list;
    }
  };
}
