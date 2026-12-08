// The sheet on screen, edited in place: rendering, cheap updates after a change, zoom, the
// highlighted item, the hover controls and the selection bar.
//
// createPage({state, scroller, onNotice(key, vars), confirmDelete(title), chooseSectionType(anchor),
//             openLink({rect, href, apply(href) -> {ok, reason}}), photoUrl, onLayout({pages}),
//             onAddPhoto(), onDropPhoto(file)}) -> {
// With onAddPhoto, a résumé without a photo shows the empty photo slot (render.js photoSlot),
// which calls it; onDropPhoto gets an image file dropped on the slot or the photo.
// A cover letter (state.get().kind === 'letter') uses the same page: its blocks are drawn
// again by id (render.updateBlock hands them to render_letter.js); it has no hover controls.
// onLayout is told the page count each time the page breaks are measured.
//   element      put it in `scroller` (the element that scrolls), then call render()
//   render()     the whole sheet (also after a template change)
//   focusPath(path, 'start'|'end'), focusFirst(entryId)
//   select(id)   outline one section, entry or the header in copper and scroll to it (null: none)
//   peek(id)     show the empty fields of one entry as placeholders (the panel's hover)
//   setZoom('fit'|'100'), zoom(), fit(), setPhoto(dataUrl)
//   format('bold'|'italic'), link(href, saved)   on the current selection
//   hover(el)    show the inline controls of an item (what the pointer does)
//   highlightPart(part)  outline every element of one typography part in copper (null: none)
//   layoutSoon(), destroy()
//   setLabels(layer)  keyword labels: layer = {fieldNodes(el, value), decorate(root), refresh()}
//                     draws the label marks after each redraw (null: none, the page as before)
// }
// Performance (a 2015 MacBook): typing re-renders nothing (except the section of an entry
// whose paragraph it fills or empties); a change of structure re-renders the one section it
// touched (render.updateBlock); page breaks are measured again once the typing pauses.

import { h, icon } from '../dom.js';
import { t } from '../i18n.js';
import * as render from '../doc/render.js';
import * as templates from '../doc/templates.js';
import * as typography from '../doc/typography.js';
import { attachEditing, prepareFields } from './page_edit.js';
import { createHoverControls } from './page_controls.js';
import * as rich from './rich_text.js';

const GUTTER = 48; // px left and right of the sheet: room for the hover controls
const LAYOUT_DELAY_MS = 300;
const ENTRY_TEXT = /^sections\.([^.]+)\.entries\.([^.]+)\.text$/;
const ENTRY_FIELD = /^sections\.([^.]+)\.entries\.([^.]+)\./;

export function createPage(options) {
  const { state, scroller } = options;
  const notice = options.onNotice || (() => {});
  const isLetter = state.get().kind === 'letter'; // a cover letter: render_letter.js draws it
  const wrap = h('div', { class: 'ed-sheet-wrap' });
  const selbar = selectionBar();
  const element = h('div', { class: 'ed-page' }, wrap, selbar.element);
  let sheet = null;
  let zoom = 'fit';
  let photo = options.photoUrl || null;
  let selected = null;
  let peeked = null;
  let partShown = null; // Typography: the part whose row is hovered or focused
  let layoutTimer = null;
  let frame = 0;
  let destroyed = false;
  let labelLayer = null; // keyword labels, when shown

  const opts = () => ({ editable: true, showHidden: true, photoUrl: photo, photoSlot: Boolean(options.onAddPhoto) });
  const find = (id) => (sheet && id ? sheet.querySelector(`[data-id="${id}"]`) : null);

  // ---- rendering ----

  function renderSheet() {
    const next = render.renderDocument(state.get(), state.template(), opts());
    prepareFields(next);
    if (sheet && sheet.parentNode === wrap) sheet.replaceWith(next);
    else wrap.prepend(next);
    sheet = next;
    if (labelLayer) labelLayer.decorate(sheet);
    marks();
    fit();
  }

  function refreshHeader() {
    const header = render.updateBlock(sheet, state.get(), state.template(), opts(), 'header');
    if (header) prepareFields(header);
    if (header && labelLayer) labelLayer.decorate(header);
    if (templates.get(state.template()).layout === 'sidebar') {
      const contacts = render.updateBlock(sheet, state.get(), state.template(), opts(), 'contacts');
      if (contacts) prepareFields(contacts);
    }
  }

  // The copper outline and the panel's peek survive a re-render.
  function marks() {
    const el = find(selected);
    if (el) el.classList.add('ed-selected');
    const peek = find(peeked);
    if (peek) peek.classList.add('is-peek');
    markPart();
  }

  // Typography: the elements of one part, outlined (editor.css .ed-part-hl).
  function markPart() {
    if (!sheet) return;
    for (const el of sheet.querySelectorAll('.ed-part-hl')) el.classList.remove('ed-part-hl');
    const p = partShown ? typography.part(partShown, state.get().kind) : null;
    if (p) for (const el of sheet.querySelectorAll(p.selector)) el.classList.add('ed-part-hl');
  }

  function captureFocus() {
    const el = document.activeElement;
    if (!el || !sheet || !sheet.contains(el) || !el.dataset.path) return null;
    return { path: el.dataset.path, offsets: rich.selectionOffsets(el) };
  }

  function restoreFocus(saved, op) {
    if (!saved || (document.activeElement && sheet.contains(document.activeElement) && document.activeElement.dataset.path)) return;
    let path = saved.path;
    // A keyword removed before the one being edited shifts its index.
    if (op && op.type === 'removeTag') {
      const prefix = `sections.${op.sectionId}.entries.${op.entryId}.tags.`;
      if (path.startsWith(prefix) && Number(path.slice(prefix.length)) > op.index) path = prefix + (Number(path.slice(prefix.length)) - 1);
    }
    const el = sheet.querySelector(`[data-path="${path}"]`);
    if (!el) return;
    editing.activate(el); // an empty field of a redrawn entry is hidden until its entry is active
    el.focus({ preventScroll: true });
    if (saved.offsets) rich.setSelectionOffsets(el, saved.offsets.start, saved.offsets.end);
  }

  // An entry's lead holds its first bullet only while the entry has no paragraph or a short
  // one (render.js, SHORT_TEXT), so typing that makes a paragraph long or short again moves a
  // possible page break: that section is drawn again, or the screen's page guides would not
  // match the PDF.
  function sectionWithStaleLead(op) {
    const m = op.type === 'setText' && typeof op.path === 'string' ? ENTRY_TEXT.exec(op.path) : null;
    if (!m) return null;
    const section = state.get().sections.find((s) => s.id === m[1]);
    const entry = section ? section.entries.find((e) => e.id === m[2]) : null;
    const el = find(m[2]);
    const lead = el ? el.querySelector('.doc-entry-lead') : null;
    if (!entry || !lead) return null; // compact entries have no lead
    const wantsBullet = entry.text.length <= render.SHORT_TEXT && entry.bullets.length > 0;
    return wantsBullet === Boolean(lead.querySelector('.doc-bullet')) ? null : section.id;
  }

  // A compact entry is drawn by its shape (render.compactShape: no label, a label alone, a
  // long label, or label and values): typing that changes the shape draws its section again.
  function sectionWithStaleShape(op) {
    const m = op.type === 'setText' && typeof op.path === 'string' ? ENTRY_FIELD.exec(op.path) : null;
    if (!m) return null;
    const el = find(m[2]);
    if (!el || !el.classList.contains('doc-compact')) return null;
    const section = state.get().sections.find((s) => s.id === m[1]);
    const entry = section ? section.entries.find((e) => e.id === m[2]) : null;
    return entry && !el.classList.contains(render.compactShape(entry)) ? section.id : null;
  }

  function onChange({ op, cause, changedSectionId }) {
    if (!sheet || destroyed) return;
    if (changedSectionId === 'style') {
      // Typography: no block is drawn again; the sheet's custom properties change and the
      // page breaks are measured again once the changes pause.
      typography.applyStyle(sheet, state.get());
      controls.refresh();
      layoutSoon();
      return;
    }
    if (changedSectionId === 'labels') {
      // Keyword labels: only their marks are drawn again (nothing moves on the page).
      if (labelLayer) labelLayer.refresh();
      return;
    }
    if (cause === 'apply' && op.source === 'page') {
      if (composing) {
        // An input method is composing in the field (pinyin, a dead key): drawing it again
        // would end the composition and corrupt the text. Once it ends.
        deferredOp = op;
        return;
      }
      changedSectionId = sectionWithStaleLead(op) || sectionWithStaleShape(op);
      if (!changedSectionId) return; // the page already shows it
    }
    const focus = captureFocus();
    if (changedSectionId === null) renderSheet();
    else if (changedSectionId === 'header') refreshHeader();
    else {
      const el = render.updateBlock(sheet, state.get(), state.template(), opts(), changedSectionId);
      if (el) prepareFields(el);
      if (el && labelLayer) labelLayer.decorate(el);
    }
    marks();
    restoreFocus(focus, op);
    controls.refresh();
    layoutNextFrame();
  }

  // ---- page breaks and zoom ----

  function layoutNow() {
    clearTimeout(layoutTimer);
    layoutTimer = null;
    if (!sheet || !sheet.isConnected || destroyed) return;
    const laid = render.layoutPages(sheet);
    controls.refresh();
    if (options.onLayout) options.onLayout(laid);
  }

  function layoutSoon() {
    clearTimeout(layoutTimer);
    layoutTimer = setTimeout(layoutNow, LAYOUT_DELAY_MS);
  }

  function layoutNextFrame() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      layoutNow();
    });
  }

  function fit() {
    if (!sheet || !sheet.isConnected) return;
    const width = zoom === 'fit' ? Math.max(240, scroller.clientWidth - 2 * GUTTER) : Number.MAX_SAFE_INTEGER;
    render.fitToWidth(sheet, width);
    layoutNow();
  }

  let lastWidth = 0;
  const resizeObserver = typeof ResizeObserver === 'function'
    ? new ResizeObserver(() => {
      if (scroller.clientWidth !== lastWidth) {
        lastWidth = scroller.clientWidth;
        if (zoom === 'fit') fit();
      }
    })
    : null;
  if (resizeObserver) resizeObserver.observe(scroller);

  // ---- focus and the highlighted item ----

  function scrollToShow(el, where = 'nearest') {
    const box = scroller.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    if (where === 'top') scroller.scrollTop += r.top - box.top - 72;
    else if (r.top < box.top + 24) scroller.scrollTop += r.top - box.top - 72;
    else if (r.bottom > box.bottom - 24) scroller.scrollTop += r.bottom - box.bottom + 72;
  }

  function focusPath(path, where = 'end') {
    const el = sheet ? sheet.querySelector(`[data-path="${path}"]`) : null;
    if (!el) return false;
    editing.activate(el);
    el.focus({ preventScroll: true });
    const length = el.textContent.length;
    rich.setSelectionOffsets(el, where === 'start' ? 0 : length);
    scrollToShow(el);
    return true;
  }

  // The first field of an entry, found by its data-path (not by the DOM nesting).
  function focusFirst(entryId) {
    const section = state.get().sections.find((sec) => sec.entries.some((e) => e.id === entryId));
    const first = section && sheet ? sheet.querySelector(`[data-path^="sections.${section.id}.entries.${entryId}."]`) : null;
    return first ? focusPath(first.dataset.path, 'start') : false;
  }

  function select(id) {
    const old = find(selected);
    if (old) old.classList.remove('ed-selected');
    selected = id || null;
    const el = find(selected);
    if (el) {
      el.classList.add('ed-selected');
      scrollToShow(el, 'top');
    }
  }

  function peek(id) {
    const old = find(peeked);
    if (old) old.classList.remove('is-peek');
    peeked = id || null;
    const el = find(peeked);
    if (el) el.classList.add('is-peek');
    layoutSoon();
  }

  // ---- the selection bar: Bold, Italic, Link ----

  function selectionBar() {
    const bold = h('button', { type: 'button', class: 'ed-selbar-btn is-bold', 'aria-label': t('editor.format.bold'), title: t('editor.format.bold_hint'), 'aria-pressed': 'false' }, 'B');
    const italic = h('button', { type: 'button', class: 'ed-selbar-btn is-italic', 'aria-label': t('editor.format.italic'), title: t('editor.format.italic_hint'), 'aria-pressed': 'false' }, 'I');
    const linkButton = h('button', { type: 'button', class: 'ed-selbar-btn', 'aria-label': t('editor.format.link'), title: t('editor.format.link'), 'aria-pressed': 'false' }, icon('link'), h('span', { text: t('editor.format.link') }));
    const el = h('div', { class: 'ed-selbar', role: 'toolbar', 'aria-label': t('editor.format.bar'), hidden: true }, bold, italic, linkButton);
    let info = null;
    el.addEventListener('mousedown', (event) => event.preventDefault()); // keep the selection
    bold.addEventListener('click', () => editing.format('bold'));
    italic.addEventListener('click', () => editing.format('italic'));
    linkButton.addEventListener('click', () => {
      if (!info || !options.openLink) return;
      const saved = editing.savedSelection();
      const rect = el.getBoundingClientRect();
      options.openLink({ rect, href: info.marks.href || '', apply: (href) => editing.link(href, saved) });
    });
    return {
      element: el,
      update(next) {
        info = next;
        if (!next || destroyed) {
          el.hidden = true;
          return;
        }
        bold.setAttribute('aria-pressed', String(next.marks.bold));
        italic.setAttribute('aria-pressed', String(next.marks.italic));
        linkButton.setAttribute('aria-pressed', String(Boolean(next.marks.href)));
        el.hidden = false;
        const width = el.offsetWidth;
        const height = el.offsetHeight;
        let top = next.rect.top - height - 8;
        if (top < 8) top = next.rect.bottom + 8;
        const left = Math.max(8, Math.min(window.innerWidth - width - 8, next.rect.left + next.rect.width / 2 - width / 2));
        el.style.top = `${Math.round(top)}px`;
        el.style.left = `${Math.round(left)}px`;
      },
    };
  }

  const editing = attachEditing(element, {
    state,
    focusPath,
    notice,
    layoutSoon,
    undo: () => state.undo(),
    redo: () => state.redo(),
    onSelectionBar: (info) => selbar.update(info),
    fieldNodes: (field, value) => (labelLayer ? labelLayer.fieldNodes(field, value) : render.fieldNodes(field, value)),
  });

  // The hover controls move and delete résumé sections, entries and bullets; a cover letter's
  // paragraphs are moved from its structure panel (and by keyboard there).
  const controls = isLetter ? { show() {}, hide() {}, refresh() {}, destroy() {} } : createHoverControls({
    wrap,
    state,
    focusPath,
    focusFirst,
    notice,
    confirmDelete: options.confirmDelete || (() => Promise.resolve(true)),
    chooseSectionType: options.chooseSectionType || (() => Promise.resolve('custom')),
  });

  // Input-method compositions on the page: see onChange.
  let composing = false;
  let deferredOp = null;
  const onCompositionStart = () => {
    composing = true;
  };
  const onCompositionEnd = () => {
    composing = false;
    const op = deferredOp;
    deferredOp = null;
    if (op) onChange({ op, cause: 'apply', changedSectionId: null });
  };
  element.addEventListener('compositionstart', onCompositionStart);
  element.addEventListener('compositionend', onCompositionEnd);

  // The photo: the empty slot (render.js photoSlot) opens the file window; an image dropped
  // on the slot or on the photo is used instead (options.onDropPhoto(file)).
  const photoTarget = (event) => (event.target instanceof Element ? event.target.closest('[data-photo-slot], .doc-photo-frame') : null);
  const carriesFiles = (event) => Boolean(event.dataTransfer) && Array.prototype.indexOf.call(event.dataTransfer.types || [], 'Files') >= 0;
  const onSlotClick = (event) => {
    const slot = event.target instanceof Element ? event.target.closest('[data-photo-slot]') : null;
    if (!slot || !options.onAddPhoto) return;
    if (event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    options.onAddPhoto();
  };
  const onPhotoDrag = (event) => {
    const target = photoTarget(event);
    if (!target || !carriesFiles(event) || !options.onDropPhoto) return;
    event.preventDefault();
    event.stopPropagation(); // main.js refuses drops outside a drop zone
    if (event.type === 'dragleave' || event.type === 'drop') target.classList.remove('is-drop');
    else {
      event.dataTransfer.dropEffect = 'copy';
      target.classList.add('is-drop');
    }
    if (event.type === 'drop' && event.dataTransfer.files && event.dataTransfer.files[0]) options.onDropPhoto(event.dataTransfer.files[0]);
  };
  if (!isLetter) {
    wrap.addEventListener('click', onSlotClick);
    wrap.addEventListener('keydown', onSlotClick);
    for (const type of ['dragenter', 'dragover', 'dragleave', 'drop']) wrap.addEventListener(type, onPhotoDrag);
  }

  const onScroll = () => {
    if (!selbar.element.hidden) editing.updateBar();
  };
  scroller.addEventListener('scroll', onScroll);
  const unsubscribe = state.subscribe(onChange);

  return {
    element,
    render: renderSheet,
    sheet: () => sheet,
    focusPath,
    focusFirst,
    select,
    selected: () => selected,
    peek,
    setZoom(next) {
      zoom = next === '100' ? '100' : 'fit';
      fit();
    },
    zoom: () => zoom,
    fit,
    setPhoto(url) {
      photo = url || null;
      if (sheet && !isLetter) refreshHeader();
      layoutNextFrame();
    },
    format: (kind) => editing.format(kind),
    link: (href, saved) => editing.link(href, saved),
    hover: (el) => controls.show(el),
    highlightPart(partKey) {
      partShown = partKey || null;
      markPart();
    },
    layoutSoon,
    setLabels(layer) {
      labelLayer = layer || null;
    },
    editingField: () => {
      const el = document.activeElement;
      return el && sheet && sheet.contains(el) && el.dataset.path ? el : null;
    },
    destroy() {
      destroyed = true;
      clearTimeout(layoutTimer);
      if (frame) cancelAnimationFrame(frame);
      unsubscribe();
      editing.detach();
      controls.destroy();
      if (resizeObserver) resizeObserver.disconnect();
      scroller.removeEventListener('scroll', onScroll);
      element.removeEventListener('compositionstart', onCompositionStart);
      element.removeEventListener('compositionend', onCompositionEnd);
      selbar.element.remove();
    },
  };
}
