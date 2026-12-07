// Settings view: language, theme, AI connection status, version and data folder.

import { call } from './bridge.js';
import { h } from './dom.js';
import { errorText, t } from './i18n.js';

// ctx: { state, setLanguage(lang), setTheme(theme), setAi(aiState) }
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
      )
    ),
    aiSection(ctx),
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
          h('span', { text: label })
        ),
        h('p', { class: 'setting-hint', text: detail }),
        error
      ),
      check
    )
  );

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
