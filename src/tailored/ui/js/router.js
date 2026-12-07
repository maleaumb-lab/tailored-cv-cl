// Left-sidebar navigation between the app's views.

export const VIEWS = ['home', 'resume_editor', 'letter_editor', 'history', 'analytics', 'settings'];

// render(view) returns the element for a view; the sidebar's [data-view] buttons select it.
export function createRouter({ container, sidebar, render }) {
  let current = null;

  function markCurrent() {
    for (const button of sidebar.querySelectorAll('[data-view]')) {
      if (button.dataset.view === current) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
  }

  function go(view, { focus = true } = {}) {
    current = VIEWS.includes(view) ? view : 'home';
    markCurrent();
    container.replaceChildren(render(current));
    container.scrollTop = 0;
    if (focus) {
      const heading = container.querySelector('h1');
      if (heading) heading.focus({ preventScroll: true });
    }
  }

  sidebar.addEventListener('click', (event) => {
    const button = event.target.closest('[data-view]');
    if (button && sidebar.contains(button)) go(button.dataset.view);
  });

  return {
    go,
    current: () => current,
    // Re-render the current view in place (after a language change, for example).
    refresh() {
      if (current) go(current, { focus: false });
    },
  };
}
