"""A tall block that the screen layout cuts between two lines (render.layoutPages, .doc-cut)
prints with the same break in WebKit's own PDF, in every template: the words after the cut
start the next PDF page, the words before it end the previous one, and the page count is the
one predicted. Printed through pdf_export.export_page (the app's export path) in a fresh
process; skipped where WebKit printing is unavailable (no macOS graphical session)."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tailored import pdf_export
from tailored.doc_templates import TEMPLATES

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent / "src"
SAMPLE = SRC / "tailored" / "ui" / "fixtures" / "sample_resume.json"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not pdf_export.gui_session_available(),
    reason="WebKit PDF printing needs a macOS graphical session",
)

BLANK = dict(visible=True, title="", organisation="", place="", start="", end="", link="", text="", tags=[], bullets=[])


def words(prefix, n, comma=3):
    """n invented words, unique in the document (<prefix>000 ...), a comma every `comma`."""
    return " ".join("%s%03d%s" % (prefix, i, "," if i % comma == comma - 1 else "") for i in range(n))


def tall_resume():
    """The invented sample, then blocks taller than a third of a page, one after the other:
    whatever the template, page ends fall inside some of them, with room to cut."""
    content = json.loads(SAMPLE.read_text(encoding="utf-8"))
    sections = content["sections"][:2]
    experience = sections[1]
    experience["entries"] = experience["entries"][:1]
    for n in range(4):
        experience["entries"].append(dict(BLANK, id="p%d" % n, title="Invented role %d" % n, organisation="Inventco",
                                          start="2020", end="2021", text=words("pa%d" % n, 150)))
    for n in range(4):
        sections.append({"id": "k%d" % n, "type": "skills", "title": "Skills %d" % n, "visible": True, "entries": [
            dict(BLANK, id="kt%d" % n, text="**Technical:** " + words("sk%d" % n, 150)),
            dict(BLANK, id="kg%d" % n, title="Tools", tags=["tg%d%02da tg%d%02db" % (n, i, n, i) for i in range(20)]),
        ]})
    sections[-1]["entries"].append(dict(BLANK, id="kl", title="Languages: Frenchish, Germanish"))
    content["sections"] = sections
    return content


def skills_first_resume(fill):
    """The sample with a summary of `fill` words, then a skills section whose first entry is a
    long untitled paragraph: the section title and that entry are one unit (in Ledger, a grid
    of the title and the entry), cut where the summary's length puts it."""
    content = json.loads(SAMPLE.read_text(encoding="utf-8"))
    content["sections"][0]["entries"][0]["text"] = words("fill", fill)
    skills = content["sections"][3]
    skills["entries"] = [
        dict(BLANK, id="kt", text="**Technical:** " + words("sk", 130)),
        dict(BLANK, id="kg", title="Tools", tags=["Python", "SQL"]),
    ]
    content["sections"] = [content["sections"][0], skills] + [s for s in content["sections"][1:] if s is not skills]
    return content


def long_role_resume(fill):
    """The sample with a summary of `fill` words and a 230-word paragraph in its second role:
    the page ends near a line's bottom edge in some templates (the screen must keep that line
    where print keeps it)."""
    content = json.loads(SAMPLE.read_text(encoding="utf-8"))
    content["sections"][0]["entries"][0]["text"] = words("fill", fill, comma=1000)
    content["sections"][1]["entries"][1]["text"] = words("pa", 230, comma=9)
    return content


DOCUMENTS = {"tall": tall_resume()}
DOCUMENTS.update({"role%d" % fill: long_role_resume(fill) for fill in (245, 305, 365)})
DOCUMENTS.update({"skills%d" % fill: skills_first_resume(fill) for fill in (470, 520, 570, 620, 670)})


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    """Every document in every template, printed by WebKit in one fresh process."""
    folder = tmp_path_factory.mktemp("split")
    jobs = []
    for name, content in DOCUMENTS.items():
        source = folder / ("%s.json" % name)
        source.write_text(json.dumps(content), encoding="utf-8")
        for template in TEMPLATES:
            jobs.append([str(source), template, str(folder / ("%s-%s.pdf" % (name, template)))])
    listing = folder / "jobs.json"
    listing.write_text(json.dumps(jobs), encoding="utf-8")
    run = subprocess.run(
        [sys.executable, str(TESTS / "webkit_split_probe.py"), str(listing)],
        env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True, timeout=600, check=True,
    )
    results = json.loads(run.stdout.strip().splitlines()[-1])
    return {(name, template): result for (name, template), result in zip(
        [(n, t) for n in DOCUMENTS for t in TEMPLATES], results)}


def pages_holding(pages, snippet):
    return [i for i, text in enumerate(pages) if snippet in text]


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_cut_block_prints_with_the_same_break_in_webkit(printed, template):
    """WebKit's print lays text out a hair wider than the screen (it prints 841 of the page's
    841.89 points), so a long paragraph can keep one more line on the page than the screen
    shows; everything else must match, and no line may be sliced by the page edge."""
    cuts = 0
    for name in DOCUMENTS:
        result = printed[(name, template)]
        pages = result["pages"]
        for page, lowest in enumerate(result["lowest_baseline_mm"]):
            # a line whose baseline is in the bottom margin was cut through by the page edge
            assert lowest <= 297 - 12, "%s: page %d has text %.1f mm from the top" % (name, page + 1, lowest)
        if not result["cuts"]:
            continue
        assert result["predicted"] == len(pages), "%s: predicted %s pages, printed %d" % (name, result["predicted"], len(pages))
        for cut in result["cuts"]:
            cuts += 1
            # one invented word each side (unique in the document; tags print with "·" between)
            after = re.sub(r"[^\w]", "", cut["after"].replace("Technical:", "").split()[0])
            before = re.sub(r"[^\w]", "", cut["before"].split()[-1])
            # once each (a line sliced by the page edge prints on both pages), on each side of the break
            assert pages_holding(pages, before) == [cut["page"] - 1], "%s: %r should end page %d" % (name, before, cut["page"])
            assert pages_holding(pages, after) in ([cut["page"]], [cut["page"] - 1]), "%s: %r should start page %d" % (name, after, cut["page"] + 1)
    assert cuts, "set-up: nothing was cut in %s" % template


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_label_split_from_its_values_still_reads_label_colon_values(printed, template):
    """"Languages: ..." typed in a label prints as a label and its values (render.splitLabel);
    the PDF's text keeps the colon, as an applicant tracking system reads it."""
    text = " ".join(printed[("tall", template)]["pages"])
    assert re.search(r"Languages:\s+Frenchish, Germanish", text), template
