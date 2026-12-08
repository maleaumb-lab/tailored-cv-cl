// print.html: draws one saved document, read-only, for the PDF export.
//
// print.html?doc=<id>&template=<key> asks the bridge for the document (document_get) and its
// photo (document_photo), renders it, sets the page title, waits for fonts and the photo,
// then sets window.__tailoredPrintReady = true. On failure it sets
// window.__tailoredPrintError to the error code instead. pdf_export polls both.
// In the browser mock (no Python), it opens a mock profile and shows the invented sample:
// print.html?template=modern (add &photo=1 for a sample photo; &kind=letter for the sample
// cover letter, &lang=fr for the French one).

import { call, isMock } from './bridge.js';
import * as render from './doc/render.js';
import * as templates from './doc/templates.js';

const LETTER_PAGE = { ...render.PAGE, widthMm: 215.9, heightMm: 279.4 };
const SETTLE_MS = 60; // one more layout pass after fonts and images (no rAF: the window is hidden)

async function loadDocument(id, kind) {
  if (isMock()) {
    const profile = await call('profile_create', 'Print preview');
    await call('profile_open', profile.id);
    const [first] = await call('documents_list', kind === 'letter' ? 'letter' : 'resume');
    return call('document_get', id || (first && first.id));
  }
  return call('document_get', id);
}

async function photoUrl(doc) {
  const header = doc.content.header;
  if (!header || !header.photo || header.photo_visible === false) return null; // a letter has none; a hidden one is not printed
  try {
    return (await call('document_photo', doc.id)).data_url;
  } catch (ignored) {
    return null; // a missing or refused photo leaves its place empty, the rest still prints
  }
}

async function settle(sheet) {
  if (document.fonts && document.fonts.ready) await document.fonts.ready;
  for (const img of sheet.querySelectorAll('img')) {
    try {
      await img.decode();
    } catch (ignored) {
      // a photo that cannot be decoded is simply not drawn
    }
  }
  await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
}

async function main() {
  const params = new URLSearchParams(window.location.search);
  try {
    const doc = await loadDocument(params.get('doc'), params.get('kind'));
    const key = templates.get(params.get('template') || doc.template).key;
    const sheet = render.renderDocument(doc.content, key, {
      editable: false,
      showHidden: false,
      photoUrl: await photoUrl(doc),
    });
    const usLetter = params.get('paper') === 'Letter';
    const paper = usLetter ? LETTER_PAGE : render.PAGE;
    if (usLetter) {
      const rule = document.createElement('style');
      rule.textContent = '@page { size: letter; }';
      document.head.appendChild(rule);
      document.documentElement.style.setProperty('--doc-paper-width', `${paper.widthMm}mm`);
      document.documentElement.style.setProperty('--doc-paper-height', `${paper.heightMm}mm`);
    }
    document.documentElement.lang = doc.content.language;
    // The root background (doc.css, print) paints the sidebar for résumé templates that use it.
    if (doc.content.kind === 'letter') document.documentElement.dataset.docKind = 'letter';
    else document.documentElement.dataset.docTemplate = key;
    document.title = doc.title;
    document.body.appendChild(sheet);
    await settle(sheet);
    // The page count the screen layout predicts (doc.css sizes the sidebar background with it; the
    // screen-only pushes are ignored in print, where WebKit breaks the pages itself).
    const { pages } = render.layoutPages(sheet, paper);
    document.documentElement.style.setProperty('--doc-print-pages', String(pages));
    window.__tailoredPrintPages = pages;
    window.__tailoredPrintReady = true;
  } catch (exc) {
    window.__tailoredPrintError = (exc && exc.code) || 'internal';
  }
}

main();
