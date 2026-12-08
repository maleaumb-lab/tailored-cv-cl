"""Prints one résumé content file through the app's PDF path (print.html in a hidden WebKit
window, pdf_export.export_page) and reports, as one JSON line on stdout, where the screen layout
cut each tall block (render.layoutPages: .doc-cut) and what the PDF holds.

    python tests/webkit_split_probe.py <jobs.json>   ([[content.json, template, out.pdf], ...])

Run in its own process (it owns the native event loop); used by test_doc_split_pdf.py."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from tailored import doc_export, pdf_export

# For every cut block: the words just before the cut and just after it, and the screen page
# (0-based) of each, read character by character from the laid-out sheet.
CUTS_JS = r"""(function () {
  var mm = 96 / 25.4, stride = 297 * mm, sheet = document.querySelector('.doc-sheet');
  var top = sheet.getBoundingClientRect().top, out = [];
  document.querySelectorAll('.doc-cut').forEach(function (el) {
    var chars = [], walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), node;
    while ((node = walker.nextNode())) {
      for (var i = 0; i < node.data.length; i += 1) {
        var r = document.createRange(); r.setStart(node, i); r.setEnd(node, i + 1);
        var b = r.getBoundingClientRect();
        chars.push([node.data[i], b.height ? Math.floor((b.top - top) / stride) : null]);
      }
    }
    var first = null;
    for (var j = 0; j < chars.length; j += 1) if (chars[j][1] !== null) { first = chars[j][1]; break; }
    for (var k = 0; k < chars.length; k += 1) {
      if (chars[k][1] !== null && chars[k][1] > first) {
        var text = chars.map(function (c) { return c[0]; }).join('');
        var unit = el, up = el;
        while (up && up !== sheet) { if (up.classList && up.classList.contains('doc-flowing')) unit = up; up = up.parentElement; }
        out.push({ before: text.slice(Math.max(0, k - 40), k), after: text.slice(k, k + 40), page: chars[k][1], unit: unit.className });
        break;
      }
    }
  });
  return JSON.stringify(out);
})()"""


def probe(content, template, out):
    """Exports one document; returns {"predicted", "pages" (text per page), "cuts"}."""

    class Api:
        def boot(self):
            return {"ok": True, "data": {}}

        def document_get(self, document_id):
            data = {"id": "x", "kind": "resume", "title": "x", "template": template, "content": content}
            return {"ok": True, "data": data}

        def document_photo(self, document_id):
            return {"ok": False, "error": {"code": "not_found", "message": "no photo"}}

    seen = {}
    predicted = pdf_export.predicted_pages

    def read_cuts(window):
        seen["cuts"] = json.loads(window.evaluate_js(CUTS_JS))
        return predicted(window)

    pdf_export.predicted_pages = read_cuts
    report = {}
    try:
        pdf_export.export_page(
            doc_export.PRINT_PAGE, Path(out), query="?doc=x&template=%s#desktop" % template,
            js_api=Api(), wait_ready=True, report=report,
        )
    finally:
        pdf_export.predicted_pages = predicted
    from pypdf import PdfReader

    pages, lowest = [], []
    for page in PdfReader(str(out)).pages:
        height = float(page.mediabox.height)
        baselines = []

        def visit(text, cm, tm, font, size, baselines=baselines, height=height):
            if text.strip():
                baselines.append((height - (cm[3] * tm[5] + cm[5])) * 25.4 / 72)  # mm from the top

        pages.append(re.sub(r"\s+", " ", page.extract_text(visitor_text=visit) or ""))
        lowest.append(max(baselines) if baselines else 0)
    return {"predicted": report.get("predicted_pages"), "pages": pages, "lowest_baseline_mm": lowest,
            "cuts": seen.get("cuts", [])}


def main(argv):
    """argv: a JSON file holding [[content_path, template, out_pdf], ...]; prints a JSON list."""
    jobs = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    results = []
    for content_path, template, out in jobs:
        content = json.loads(Path(content_path).read_text(encoding="utf-8"))
        results.append(probe(content, template, out))
    print(json.dumps(results))


if __name__ == "__main__":
    main(sys.argv[1:])
