// The sidebar's Help button and its small menu: "Welcome tour" starts the tour again.
// The menu opens beside the button; Esc, Tab or a click elsewhere closes it.

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';

// button: the sidebar's #help-button. onTour(): start the tour.
export function wireHelpMenu(button, onTour) {
  let menu = null;

  function close({ restoreFocus = false } = {}) {
    if (!menu) return;
    menu.remove();
    menu = null;
    button.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', onOutside, true);
    window.removeEventListener('resize', onResize);
    if (restoreFocus) button.focus();
  }

  function onOutside(event) {
    if (menu && !menu.contains(event.target) && !button.contains(event.target)) close();
  }

  const onResize = () => close();

  function open() {
    const item = h(
      'button',
      {
        type: 'button',
        class: 'menu-item',
        role: 'menuitem',
        id: 'help-tour',
        on: {
          click: () => {
            close({ restoreFocus: true }); // the tour gives focus back to the Help button
            onTour();
          },
        },
      },
      icon('spark'),
      h('span', { text: t('tour.help_tour') })
    );
    menu = h('div', { class: 'menu help-menu', role: 'menu', 'aria-label': t('tour.help') }, item);
    menu.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' || event.key === 'Esc' || event.key === 'Tab') {
        event.preventDefault();
        close({ restoreFocus: true });
      }
    });
    document.body.append(menu);
    const rect = button.getBoundingClientRect();
    const top = Math.min(rect.top, window.innerHeight - 8 - menu.offsetHeight);
    menu.style.left = `${rect.right + 6}px`;
    menu.style.top = `${Math.max(8, top)}px`;
    button.setAttribute('aria-expanded', 'true');
    document.addEventListener('mousedown', onOutside, true);
    window.addEventListener('resize', onResize);
    item.focus();
  }

  button.setAttribute('aria-haspopup', 'menu');
  button.setAttribute('aria-expanded', 'false');
  button.addEventListener('click', () => (menu ? close() : open()));
  return { close };
}
