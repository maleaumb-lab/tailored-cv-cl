// Views that later stages build: their title and one line.

import { h, icon } from './dom.js';
import { t } from './i18n.js';

export function renderPlaceholder(view) {
  return h(
    'section',
    { class: 'view' },
    h('header', { class: 'view-head' }, h('h1', { class: 'view-title', tabindex: '-1', text: t(`nav.${view}`) })),
    h(
      'div',
      { class: 'card placeholder' },
      h('span', { class: 'placeholder-icon' }, icon('layers')),
      h('p', { text: t('placeholder.later') })
    )
  );
}
