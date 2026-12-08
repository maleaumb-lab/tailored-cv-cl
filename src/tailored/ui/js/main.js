// Entry point: boot, theme, language, sidebar, views and the profile picker.

import { call, launchHints } from './bridge.js';
import { brandMark, h, icon, initial } from './dom.js';
import * as i18n from './i18n.js';
import { leaveHome, renderHome } from './home.js';
import { openPicker } from './picker.js';
import { renderPlaceholder } from './placeholder.js';
import { createRouter } from './router.js';
import { renderSettings } from './settings.js';
import { showSplash } from './splash.js';
import { confirmLeaveEditor, leaveResumeEditor, renderResumeEditor } from './editor/resume_editor.js';
import { leaveLetterEditor, renderLetterEditor } from './editor/letter_editor.js'; // Cover Letter Editor
import { renderYourData } from './data/your_data.js';
import { leaveTailor, renderTailor } from './tailor/tailor.js'; // Tailor a résumé to a job ad
import { renderAnalytics } from './analytics/analytics.js'; // Analytics
import { confirmLeaveImport, leaveImport, renderImport } from './import/import_view.js'; // Import a file
import { leaveSpotter, renderSpotter } from './spotter/spotter.js'; // Job Spotter
import { autoStartTour, startTour, tourIsOpen, whenAppReady } from './tour/tour.js'; // Welcome tour
import { replayTour } from './tour/tour_logic.js'; // Welcome tour
import { wireHelpMenu } from './tour/help_menu.js'; // Welcome tour

const t = i18n.t;

const state = {
  version: '',
  language: 'en',
  theme: 'system',
  splash: true,
  dataDir: '',
  profiles: [],
  active: null,
  ai: { mode: 'none', claude: {}, can_connect: false },
  interrupted: [],
  tourDue: false, // the welcome tour has not been skipped or finished in this app version
};

const $ = (id) => document.getElementById(id);
const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');
let router = null;
let picker = null;

// ---------- theme ----------

function applyTheme(preference) {
  state.theme = preference;
  const dark = preference === 'dark' || (preference === 'system' && darkQuery.matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}

function onSystemThemeChange() {
  if (state.theme === 'system') applyTheme('system');
}
if (darkQuery.addEventListener) darkQuery.addEventListener('change', onSystemThemeChange);
else if (darkQuery.addListener) darkQuery.addListener(onSystemThemeChange);

// A file dropped anywhere outside a drop zone must not replace the app with the file.
// Dragged text is left alone, so it can still be dropped into a text box.
function carriesFiles(event) {
  const types = event.dataTransfer ? event.dataTransfer.types : null;
  return Boolean(types) && Array.prototype.indexOf.call(types, 'Files') >= 0;
}
window.addEventListener('dragover', (event) => {
  if (!carriesFiles(event)) return;
  event.preventDefault();
  const zone = event.target && event.target.closest ? event.target.closest('.dropzone') : null;
  if (!zone) event.dataTransfer.dropEffect = 'none';
});
window.addEventListener('drop', (event) => {
  if (carriesFiles(event)) event.preventDefault();
});

// ---------- views ----------

// The router hands each view the parameters another view passed to router.go(view, params),
// for example {documentId} from Your Data's "Open in editor".
function renderView(view, params) {
  const go = (target, targetParams) => router.go(target, targetParams);
  if (view !== 'tailor') leaveTailor();
  if (view !== 'import') leaveImport();
  if (view !== 'spotter') leaveSpotter(); // Job Spotter
  if (view === 'resume_editor') {
    leaveHome();
    leaveLetterEditor();
    return renderResumeEditor({ state, params: params || {}, setParams: (next) => router.setParams(next), go });
  }
  leaveResumeEditor();
  // Cover Letter Editor
  if (view === 'letter_editor') {
    leaveHome();
    return renderLetterEditor({ state, params: params || {}, setParams: (next) => router.setParams(next), go });
  }
  leaveLetterEditor();
  if (view === 'home') return renderHome({ state, setAi, refresh: () => router.refresh(), go });
  leaveHome();
  // Tailor a résumé to a job ad (from Home's card, Home's "Continue" or the editor's toolbar)
  if (view === 'tailor') return renderTailor({ state, params: params || {}, go, setAi });
  if (view === 'settings') {
    return renderSettings({ state, setLanguage, setTheme, setSplash, setAi, showTour });
  }
  // Your Data keeps the route key "history" (the sidebar item it replaced).
  if (view === 'history') {
    return renderYourData({ state, go: (target, targetParams) => router.go(target, targetParams) });
  }
  // Import a file into an editable document (Home's "Make it editable", the editors' "From a file…")
  if (view === 'import') return renderImport({ state, params: params || {}, setParams: (next) => router.setParams(next), go });
  // Analytics: the day calendar, rankings and applications
  if (view === 'analytics') return renderAnalytics({ state, go });
  // Job Spotter: offers pasted or dropped, scored and followed
  if (view === 'spotter') return renderSpotter({ state, go, setAi });
  return renderPlaceholder(view);
}

// ---------- settings actions ----------

async function setLanguage(language) {
  try {
    await call('settings_set', 'language', language);
    state.language = await i18n.load(language);
  } catch (exc) {
    console.error('language', exc);
  }
  i18n.apply();
  renderChrome();
  router.refresh();
  const radio = $(`language-${state.language}`);
  if (radio) radio.focus();
}

async function setTheme(theme) {
  const previous = state.theme;
  applyTheme(theme);
  try {
    await call('settings_set', 'theme', theme);
  } catch (exc) {
    applyTheme(previous);
    router.refresh();
  }
}

// The opening screen shows at the next launch; nothing changes now.
async function setSplash(show) {
  await call('settings_set', 'splash', show);
  state.splash = show;
}

function setAi(ai) {
  state.ai = ai;
}

// ---------- welcome tour ----------

// From Help > Welcome tour and Settings: the tour runs over Home, where its steps point.
// A pending import asks first, as when another profile is opened; an open document stays as it
// is in its editor (as with the sidebar's Home).
function showTour() {
  return replayTour({
    isOpen: tourIsOpen,
    currentView: () => router.current(),
    confirmLeave: confirmLeaveImport,
    goHome: () => router.go('home', {}, { focus: false }),
    open: openTour,
  });
}

function openTour() {
  startTour({
    appRoot: $('app'),
    onEnd(outcome) {
      if (outcome !== 'interrupted') state.tourDue = false;
    },
  });
}

// ---------- sidebar ----------

function renderChrome() {
  const name = state.active ? state.active.name : t('sidebar.no_profile');
  $('chip-avatar').textContent = state.active ? initial(state.active.name) : '';
  $('chip-name').textContent = name;
  $('profile-chip').title = state.active ? `${t('sidebar.switch')} (${name})` : t('sidebar.switch');
  $('sidebar-version').textContent = t('sidebar.version', { version: state.version });
}

function fillIcons() {
  for (const slot of document.querySelectorAll('[data-icon]')) {
    slot.replaceChildren(icon(slot.getAttribute('data-icon')));
  }
  $('brand-mark').replaceChildren(brandMark());
}

// ---------- profiles ----------

function showPicker() {
  if (picker) return;
  picker = openPicker({
    root: $('picker-root'),
    appRoot: $('app'),
    profiles: state.profiles,
    activeId: state.active && state.active.id,
    onOpened(opened) {
      picker = null;
      state.active = opened.profile;
      state.interrupted = opened.interrupted || [];
      state.profiles = [opened.profile].concat(state.profiles.filter((p) => p.id !== opened.profile.id));
      renderChrome();
      router.go('home');
      // Once per app version: after the first profile is opened, when the app is ready.
      autoStartTour({ due: state.tourDue, start: () => whenAppReady().then(openTour) });
    },
    onProfilesChanged(list) {
      state.profiles = list;
      if (state.active) {
        state.active = list.find((p) => p.id === state.active.id) || null;
      }
      renderChrome();
    },
  });
}

// ---------- start ----------

async function showBootError(exc) {
  try {
    await i18n.load(navigator.language && navigator.language.startsWith('fr') ? 'fr' : 'en');
  } catch (ignored) {
    // strings unavailable: the keys below still say what happened
  }
  const note = $('boot-note');
  note.replaceChildren(
    h(
      'span',
      { class: 'boot-error' },
      h('strong', { text: t('app.boot_failed') }),
      h('span', { text: exc && exc.code === 'no_bridge' ? i18n.errorText(exc) : t('app.boot_failed_hint') })
    )
  );
  console.error('boot failed', exc);
}

async function start() {
  let data;
  try {
    data = await call('boot');
    state.language = await i18n.load(data.language);
  } catch (exc) {
    await showBootError(exc);
    return;
  }
  state.version = data.version;
  state.dataDir = data.data_dir || '';
  state.splash = data.splash !== false;
  state.profiles = data.profiles || [];
  state.active = data.active_profile || null;
  state.ai = data.ai || state.ai;
  state.interrupted = data.interrupted || [];
  state.tourDue = data.tour_due === true;
  applyTheme(data.theme);

  fillIcons();
  i18n.apply();
  renderChrome();
  router = createRouter({ container: $('view'), sidebar: $('sidebar'), render: renderView });
  // Unsaved résumé changes are saved or discarded before another profile can be opened.
  $('profile-chip').addEventListener('click', async () => {
    if ((await confirmLeaveEditor()) && (await confirmLeaveImport())) showPicker();
  });
  wireHelpMenu($('help-button'), showTour);
  router.go('home', {}, { focus: false });

  $('boot-note').textContent = '';
  document.documentElement.dataset.ready = '1';
  showPicker();
}

// The opening screen and boot() run side by side: neither waits for the other.
try {
  showSplash(launchHints());
} catch (exc) {
  console.error('splash', exc); // the panel's own fail-safe still hides it
}
start();
