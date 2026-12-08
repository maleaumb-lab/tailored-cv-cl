// Settings view: language, theme, AI connection and mode, diagnostics, version and data folder.

import { call } from './bridge.js';
import { h, icon } from './dom.js';
import { errorText, formatNumber, t } from './i18n.js';

// ctx: { state, setLanguage(lang), setTheme(theme), setSplash(show) -> Promise, setAi(aiState), showTour() }
export function renderSettings(ctx) {
  const { state } = ctx;
  return h(
    'section',
    { class: 'view' },
    h(
      'header',
      { class: 'view-head' },
      h('h1', { class: 'view-title', tabindex: '-1', text: t('nav.settings') }),
      h('p', { class: 'view-subtitle', text: t('settings.subtitle') })
    ),
    section(
      t('settings.appearance'),
      row(
        t('settings.language'),
        null,
        segmented('language', t('settings.language'), state.language, [
          ['en', t('settings.language_en')],
          ['fr', t('settings.language_fr')],
        ], ctx.setLanguage)
      ),
      row(
        t('settings.theme'),
        t('settings.theme_hint'),
        segmented('theme', t('settings.theme'), state.theme, [
          ['light', t('settings.theme_light')],
          ['dark', t('settings.theme_dark')],
          ['system', t('settings.theme_system')],
        ], ctx.setTheme)
      ),
      splashRow(ctx),
      ctx.showTour ? tourRow(ctx) : null // Welcome tour
    ),
    aiSection(ctx),
    diagnosticsSection(),
    section(
      t('settings.about'),
      row(t('settings.version'), null, h('span', { class: 'setting-value selectable', text: state.version })),
      h(
        'div',
        { class: 'setting-row' },
        h(
          'div',
          { class: 'setting-main' },
          h('div', { class: 'setting-label', text: t('settings.data_folder') }),
          h('code', { class: 'path', title: state.dataDir, text: state.dataDir }),
          h('p', { class: 'setting-hint', text: t('settings.data_note') })
        )
      )
    )
  );
}

function section(title, ...rows) {
  return h(
    'section',
    { class: 'settings-section' },
    h('h2', { class: 'section-title', text: title }),
    h('div', { class: 'card' }, ...rows)
  );
}

function row(label, hint, control) {
  return h(
    'div',
    { class: 'setting-row' },
    h(
      'div',
      { class: 'setting-main' },
      h('div', { class: 'setting-label', text: label }),
      hint ? h('p', { class: 'setting-hint', text: hint }) : null
    ),
    control
  );
}

// A radio group drawn as a segmented control; arrow keys work as in any radio group.
function segmented(name, label, value, options, onChange) {
  const group = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': label });
  for (const [optionValue, text] of options) {
    const id = `${name}-${optionValue}`;
    group.append(
      h('input', {
        type: 'radio',
        name,
        id,
        value: optionValue,
        props: { checked: optionValue === value },
        on: { change: () => onChange(optionValue) },
      }),
      h('label', { for: id, text })
    );
  }
  return group;
}

// "Show the opening screen at launch": an on/off switch, saved at once.
function splashRow(ctx) {
  const error = h('p', { class: 'field-error', role: 'alert' });
  const toggle = h('input', {
    type: 'checkbox',
    class: 'switch',
    id: 'setting-splash',
    role: 'switch',
    'aria-describedby': 'setting-splash-hint',
    props: { checked: ctx.state.splash !== false },
  });
  toggle.addEventListener('change', async () => {
    const wanted = toggle.checked;
    toggle.disabled = true;
    error.textContent = '';
    try {
      await ctx.setSplash(wanted);
    } catch (exc) {
      toggle.checked = !wanted;
      error.textContent = errorText(exc);
    }
    toggle.disabled = false;
    toggle.focus();
  });
  return h(
    'div',
    { class: 'setting-row' },
    h(
      'div',
      { class: 'setting-main' },
      h('label', { class: 'setting-label', for: 'setting-splash', text: t('settings.splash') }),
      h('p', { class: 'setting-hint', id: 'setting-splash-hint', text: t('settings.splash_hint') }),
      error
    ),
    toggle
  );
}

// "Show the welcome tour again": the same tour as Help > Welcome tour, over Home.
function tourRow(ctx) {
  const button = h('button', { type: 'button', class: 'btn', id: 'settings-tour', text: t('tour.settings_button') });
  button.addEventListener('click', () => ctx.showTour());
  return row(t('tour.settings_label'), t('tour.settings_hint'), button);
}

function aiSummary(ai) {
  const claude = ai.claude || {};
  if (ai.mode === 'connected') return [t('settings.ai_connected'), t('settings.ai_detail_connected')];
  if (ai.mode === 'copy_paste') return [t('settings.ai_copy_paste'), t('settings.ai_detail_copy_paste')];
  let detail = t('settings.ai_detail_not_logged_in');
  if (!ai.can_connect) detail = t('settings.ai_detail_unsupported');
  else if (!claude.installed) detail = t('settings.ai_detail_not_installed');
  return [t('settings.ai_none'), detail];
}

function aiSection(ctx) {
  const [label, detail] = aiSummary(ctx.state.ai);
  const error = h('p', { class: 'field-error', role: 'alert' });
  const check = h('button', { type: 'button', class: 'btn', text: t('settings.ai_check') });

  const preference = ctx.state.ai.mode === 'copy_paste' ? 'copy_paste' : 'auto';
  const modeError = h('p', { class: 'field-error', role: 'alert' });
  const statusLabel = h('span', { text: label });

  const wrapper = section(
    t('settings.ai'),
    h(
      'div',
      { class: 'setting-row' },
      h(
        'div',
        { class: 'setting-main' },
        h(
          'div',
          { class: 'status' },
          h('span', { class: 'status-dot', dataset: { mode: ctx.state.ai.mode }, 'aria-hidden': 'true' }),
          statusLabel
        ),
        h('p', { class: 'setting-hint', text: detail }),
        error
      ),
      check
    ),
    row(
      t('settings.ai_mode'),
      t('settings.ai_mode_hint'),
      segmented('ai-mode', t('settings.ai_mode'), preference, [
        ['auto', t('settings.ai_mode_auto')],
        ['copy_paste', t('settings.ai_mode_copy_paste')],
      ], setMode)
    ),
    modeError
  );

  // Switch between automatic (Claude Code when signed in) and copy-paste.
  // The answer takes a moment (it asks Claude Code for its status): show that it is checking.
  async function setMode(mode) {
    const radios = Array.from(wrapper.querySelectorAll('input[name="ai-mode"]'));
    modeError.textContent = '';
    statusLabel.textContent = t('settings.ai_checking');
    check.disabled = true;
    for (const radio of radios) radio.disabled = true;
    try {
      ctx.setAi(await call('ai_set_mode', mode));
    } catch (exc) {
      modeError.textContent = errorText(exc);
      statusLabel.textContent = label;
      check.disabled = false;
      for (const radio of radios) radio.disabled = false;
      const previous = wrapper.querySelector(`#ai-mode-${preference}`);
      if (previous) previous.checked = true;
      return;
    }
    const fresh = aiSection(ctx);
    wrapper.replaceWith(fresh);
    const radio = fresh.querySelector(`#ai-mode-${mode}`);
    if (radio) radio.focus();
  }

  check.addEventListener('click', async () => {
    check.disabled = true;
    check.textContent = t('settings.ai_checking');
    error.textContent = '';
    try {
      ctx.setAi(await call('ai_status', true));
      const fresh = aiSection(ctx);
      wrapper.replaceWith(fresh);
      fresh.querySelector('button').focus();
    } catch (exc) {
      error.textContent = errorText(exc);
      check.disabled = false;
      check.textContent = t('settings.ai_check');
    }
  });
  return wrapper;
}

// ---------- diagnostics ----------

function pagesText(pages) {
  const n = Number(pages) || 0;
  return n === 1 ? t('diag.page_one') : t('diag.pages', { count: formatNumber(n) });
}

function sizeText(size) {
  if (!Array.isArray(size) || size.length < 2) return t('diag.unknown');
  return `${formatNumber(Math.round(Number(size[0])))} × ${formatNumber(Math.round(Number(size[1])))} pt`;
}

function claudeText(claude) {
  if (!claude || typeof claude !== 'object') return t('diag.unknown');
  if (!claude.os_supported) return t('diag.claude_unsupported');
  if (!claude.installed) return t('diag.claude_absent');
  return claude.logged_in ? t('diag.claude_signed_in') : t('diag.claude_signed_out');
}

function pdfText(pdf) {
  if (!pdf || typeof pdf !== 'object') return [t('diag.unknown'), false];
  if (pdf.ok) return [t('diag.pdf_ok', { pages: pagesText(pdf.pages), size: sizeText(pdf.page_size) }), true];
  return [t('diag.pdf_failed', { error: String(pdf.error || t('diag.unknown')) }), false];
}

function plain(value) {
  return value === undefined || value === null || value === '' ? t('diag.unknown') : String(value);
}

function selfcheckTable(data) {
  const [pdf, pdfOk] = pdfText(data.pdf_export);
  const rows = [
    [t('diag.macos'), plain(data.macos), true],
    [t('diag.arch'), plain(data.arch), true],
    [t('diag.python'), plain(data.python), true],
    [t('diag.pywebview'), plain(data.pywebview), true],
    [t('settings.data_folder'), plain(data.data_dir), true, 'path'],
    [t('diag.db'), data.db_ok ? t('diag.ok') : t('diag.problem'), Boolean(data.db_ok)],
    [t('diag.claude'), claudeText(data.claude), true],
    [t('diag.pdf'), pdf, pdfOk],
  ];
  return h(
    'table',
    { class: 'diag-table' },
    h(
      'tbody',
      null,
      rows.map(([label, value, ok, kind]) =>
        h(
          'tr',
          null,
          h('th', { scope: 'row', text: label }),
          h('td', { class: `selectable${ok ? '' : ' is-problem'}${kind === 'path' ? ' is-path' : ''}`, title: kind === 'path' ? value : null, text: value })
        )
      )
    )
  );
}

function problemNotice(exc) {
  const detail = exc && exc.message && exc.message !== exc.code ? String(exc.message) : '';
  return h(
    'div',
    { class: 'notice is-error', role: 'alert' },
    h('span', { class: 'notice-icon', 'aria-hidden': 'true' }, icon('alert')),
    h('div', null, h('p', { text: errorText(exc) }), detail ? h('p', { class: 'notice-detail selectable', text: detail }) : null)
  );
}

// A row with a button that runs `method` and shows what came back underneath.
function diagnostic({ label, hint, button, busy, method, show }) {
  const result = h('div', { class: 'diag-result', hidden: true });
  const run = h('button', { type: 'button', class: 'btn', text: button });
  run.addEventListener('click', async () => {
    run.disabled = true;
    run.textContent = busy;
    result.hidden = true;
    try {
      result.replaceChildren(...show(await call(method)));
    } catch (exc) {
      result.replaceChildren(problemNotice(exc));
    }
    result.hidden = false;
    run.disabled = false;
    run.textContent = button;
  });
  return h('div', { class: 'diag' }, row(label, hint, run), result);
}

function diagnosticsSection() {
  return section(
    t('settings.diagnostics'),
    diagnostic({
      label: t('settings.selfcheck'),
      hint: t('settings.selfcheck_hint'),
      button: t('settings.selfcheck_run'),
      busy: t('settings.selfcheck_running'),
      method: 'selfcheck',
      show: (data) => [selfcheckTable(data || {}), h('p', { class: 'setting-hint', text: t('settings.selfcheck_saved') })],
    }),
    diagnostic({
      label: t('diag.pdf'),
      hint: t('settings.pdf_hint'),
      button: t('settings.pdf_run'),
      busy: t('settings.pdf_running'),
      method: 'export_pdf_proof',
      show: (data) => [
        h(
          'p',
          { class: 'diag-ok' },
          icon('check'),
          h('span', { text: t('settings.pdf_result', { pages: pagesText(data && data.pages), size: sizeText(data && data.page_size) }) })
        ),
        data && data.path ? h('code', { class: 'path', title: String(data.path), text: String(data.path) }) : null,
      ].filter(Boolean),
    })
  );
}
