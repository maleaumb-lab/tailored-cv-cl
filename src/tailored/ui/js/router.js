// Left-sidebar navigation between the app's views.

export const VIEWS = ['home', 'resume_editor', 'letter_editor', 'history', 'analytics', 'settings', 'tailor', 'spotter', 'import'];

// render(view, params) returns the element for a view; the sidebar's [data-view] buttons select it.
// go(view, params, {focus}) can pass parameters to the view (for example {documentId}, from Your
// Data's "Open in editor"); render receives a copy, and params() gives them too. A sidebar click
// passes none. The container's data-view names the view.
export function createRouter({ container, sidebar, render }) {
  let current = null;
  let currentParams = {};

  function markCurrent() {
    for (const button of sidebar.querySelectorAll('[data-view]')) {
      if (button.dataset.view === current) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
  }

  function go(view, params, { focus = true } = {}) {
    current = VIEWS.includes(view) ? view : 'home';
    currentParams = params && typeof params === 'object' ? { ...params } : {};
    container.dataset.view = current;
    markCurrent();
    container.replaceChildren(render(current, { ...currentParams }));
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
    params: () => ({ ...currentParams }),
    // A view records what it shows now (the editor's open document) without being drawn again.
    setParams(params) {
      currentParams = params && typeof params === 'object' ? { ...params } : {};
    },
    // Re-render the current view in place (after a language change, for example).
    refresh() {
      if (current) go(current, currentParams, { focus: false });
    },
  };
}
