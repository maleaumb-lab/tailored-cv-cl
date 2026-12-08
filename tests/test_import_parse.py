"""The local parser (import_parse.py): every line lands somewhere, nothing is reworded."""
from __future__ import annotations

import json
import random
from collections import Counter

import pytest

import import_fixtures as F
from tailored import content as model
from tailored import import_extract as X
from tailored import import_parse as P

FIXTURES = [
    ("en.docx", F.resume_en_docx, "resume"),
    ("fr2.docx", F.resume_fr_two_columns_docx, "resume"),
    ("hf.docx", F.resume_header_footer_docx, "resume"),
    ("lfr.docx", F.letter_fr_docx, "letter"),
    ("len.docx", F.letter_en_docx, "letter"),
    ("r.pdf", F.resume_pdf, "resume"),
    ("r2.pdf", F.resume_pdf_two_columns, "resume"),
]


def parsed(tmp_path, name, builder, kind=None):
    extracted = X.extract(builder(tmp_path / name))
    lines = extracted["lines"]
    wrapped = extracted["file_type"] != "docx"
    return lines, P.parse(lines, kind or P.guess_kind(lines), wrapped=wrapped)


def assert_nothing_lost(lines, result):
    """Every line is placed or "To sort", and the words of the file are the document's words."""
    numbers = {line["n"] for line in lines}
    placed = {int(n) for n, paths in result["placement"].items() if paths}
    assert numbers <= placed | set(result["to_sort"]), sorted(numbers - placed - set(result["to_sort"]))
    assert result["check"]["ok"], result["check"]
    source = Counter(w for line in lines for w in P.words(line["text"]))
    built = Counter(w for t in P.content_texts(result["content"]) for w in P.words(t))
    built.subtract(Counter(w for t in result["added"] for w in P.words(t)))
    built.update(Counter(result["separators"]))
    assert +built == source
    assert model.validate_kind(result["content"], result["kind"]) == []


@pytest.mark.parametrize("name,builder,kind", FIXTURES)
def test_every_fixture_keeps_every_word(tmp_path, name, builder, kind):
    lines, result = parsed(tmp_path, name, builder)
    assert result["kind"] == kind
    assert_nothing_lost(lines, result)


@pytest.mark.parametrize("name,builder,kind", FIXTURES)
def test_every_fixture_parses_as_the_other_kind_too(tmp_path, name, builder, kind):
    other = "letter" if kind == "resume" else "resume"
    lines, result = parsed(tmp_path, name, builder, other)
    assert result["kind"] == other
    assert_nothing_lost(lines, result)


def sections(result):
    return {s["type"]: s for s in result["content"]["sections"]}


def test_english_resume_from_word(tmp_path):
    _, result = parsed(tmp_path, "cv.docx", F.resume_en_docx)
    c = result["content"]
    assert result["language"] == "en"
    assert c["header"]["name"] == "Jordan Blake"
    assert c["header"]["title"] == "Export Sales Manager"
    types = [x["type"] for x in c["header"]["contacts"]]
    assert {"email", "phone", "city"} <= set(types)
    s = sections(result)
    assert list(s)[:2] == ["summary", "experience"]
    job = s["experience"]["entries"][0]
    assert (job["title"], job["organisation"], job["start"], job["end"]) == (
        "Export Sales Manager", "Harbourline Logistics", "Jan 2019", "present")
    assert len(job["bullets"]) == 2
    assert s["skills"]["entries"][0]["tags"] == ["Negotiation", "Salesforce", "Forecasting"]
    assert result["to_sort"] == []


def test_french_two_column_resume(tmp_path):
    _, result = parsed(tmp_path, "cv.docx", F.resume_fr_two_columns_docx)
    c = result["content"]
    assert result["language"] == "fr"
    assert c["header"]["name"] == "Camille Durand"
    assert {"skills", "languages", "experience", "education"} <= set(sections(result))
    assert result["separators"] == ["Contact"]  # the template draws its own "Contact" title


def test_page_footer_goes_to_sort_not_into_a_section(tmp_path):
    lines, result = parsed(tmp_path, "cv.docx", F.resume_header_footer_docx)
    footer = [line["n"] for line in lines if line["source"] == "footer"]
    assert footer and set(footer) <= set(result["to_sort"])
    last = result["content"]["sections"][-1]
    assert last["title"] == "To sort" and last["type"] == "custom"
    linkedin = [x for x in result["content"]["header"]["contacts"] if x["type"] == "linkedin"]
    assert linkedin and linkedin[0]["url"].startswith("https://www.linkedin.com/")


def test_pdf_resume_rejoins_wrapped_bullets(tmp_path):
    _, result = parsed(tmp_path, "cv.pdf", F.resume_pdf)
    job = sections(result)["experience"]["entries"][0]
    assert job["bullets"][0]["text"].startswith("Built a network")
    assert "Middle East" in job["bullets"][0]["text"]
    assert result["to_sort"] == []


def test_two_column_pdf(tmp_path):
    _, result = parsed(tmp_path, "cv.pdf", F.resume_pdf_two_columns)
    s = sections(result)
    assert result["language"] == "fr"
    assert s["experience"]["entries"][0]["start"] == "depuis 09/2020"
    assert s["experience"]["entries"][0]["organisation"] == "Maison Verlaine"


def test_french_letter_blocks(tmp_path):
    _, result = parsed(tmp_path, "l.docx", F.letter_fr_docx)
    c = result["content"]
    assert result["kind"] == "letter" and result["language"] == "fr"
    assert c["sender"]["name"] == "Camille Durand"
    assert {x["type"] for x in c["sender"]["contacts"]} >= {"email", "phone"}
    assert [line["text"] for line in c["recipient"]["lines"]][0] == "Calvane Pompes"
    assert c["place_date"].startswith("Lyon, le")
    assert c["subject"].startswith("Objet")
    assert c["greeting"] == "Madame, Monsieur,"
    assert [p["text"] for p in c["paragraphs"]] == F.LETTER_FR_PARAGRAPHS[: len(c["paragraphs"])]
    assert c["signature"]["name"] == "Camille Durand"


def test_english_letter(tmp_path):
    _, result = parsed(tmp_path, "l.docx", F.letter_en_docx)
    c = result["content"]
    assert result["language"] == "en"
    assert c["greeting"].startswith("Dear")
    assert c["closing"] and c["signature"]["name"] == "Jordan Blake"


# ---------- Helpers ----------


@pytest.mark.parametrize("text,start,end", [
    ("Jan 2019 – present", "Jan 2019", "present"),
    ("2015 - 2018", "2015", "2018"),
    ("de 2016 à 2018", "2016", "2018"),
    ("depuis 09/2020", "depuis 09/2020", ""),
    ("March 2020 to June 2022", "March 2020", "June 2022"),
])
def test_dates(text, start, end):
    found = P.find_dates(text)
    assert (found["start"], found["end"]) == (start, end)


@pytest.mark.parametrize("text,kind", [
    ("jordan.blake@example.com", "email"),
    ("+44 7700 900123", "phone"),
    ("06 12 34 56 78", "phone"),
    ("[LinkedIn](https://www.linkedin.com/in/someone)", "linkedin"),
    ("github.com/someone", "github"),
    ("12 rue des Lilas, 69003 Lyon", "other"),
    ("Lyon", "city"),
])
def test_contact_types(text, kind):
    assert P.contact_type(text)[0] == kind


@pytest.mark.parametrize("text,kind", [
    ("Experience", "experience"), ("EXPÉRIENCE PROFESSIONNELLE", "experience"), ("Formation", "education"),
    ("Skills:", "skills"), ("Langues", "languages"), ("Centres d'intérêt", "interests"), ("Contact", "contact"),
])
def test_section_titles(text, kind):
    assert P.title_type(text) == kind


def test_language_and_kind_guesses():
    fr = [{"n": 1, "text": "Je suis responsable des ventes pour la France et je travaille avec les clients de la région."}]
    assert P.guess_language_of(fr) == "fr"
    letter = [{"n": i + 1, "text": t} for i, t in enumerate(["Dear Ms Lee,", "I am writing.", "Yours sincerely,"])]
    assert P.guess_kind(letter) == "letter"


# ---------- The property: random line sets ----------

WORDS = ("export sales manager Leeds Lyon 2019 2020 present réseau ventes Négociation projet "
         "Harbourline Calvane distributeurs Europe clients growth revenue team Python").split()
SPECIAL = ["Experience", "Education", "Skills", "Langues", "Contact", "Dear Sir,", "Madame, Monsieur,",
           "Yours sincerely,", "Cordialement,", "jordan@example.com", "+44 7700 900123", "2015 – 2018",
           "depuis 2020", "• ", "- ", "Objet : candidature", "Lyon, le 8 décembre 2026", "Jordan Blake",
           "[site](https://example.com)", "Anglais : courant", "a, b, c, d", "x" * 260, "Profile"]


def random_lines(rng, count):
    lines = []
    for n in range(1, count + 1):
        roll = rng.random()
        if roll < 0.35:
            text = rng.choice(SPECIAL)
            if text in ("• ", "- "):
                text += " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 12)))
        else:
            text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 40)))
            if rng.random() < 0.3:
                text += "."
        lines.append({
            "n": n, "page": 1 + n // 40, "text": text,
            "size": rng.choice([None, 10, 11, 14, 22]), "bold": rng.random() < 0.2,
            "italic": False, "heading": rng.choice([None, None, None, 1, 2]),
            "list": text.startswith(("• ", "- ")), "align": rng.choice(["left", "left", "center", "right"]),
            "source": rng.choice(["body", "body", "body", "table", "header", "footer", "textbox"]),
        })
    return lines


@pytest.mark.parametrize("seed", range(60))
def test_random_line_sets_lose_nothing(seed):
    rng = random.Random(seed)
    lines = random_lines(rng, rng.randint(1, 160))
    for kind in ("resume", "letter"):
        for wrapped in (False, True):
            try:
                result = P.parse(lines, kind, rng.choice(["en", "fr", None]), wrapped=wrapped)
            except P.TooLong:
                # Refused, never cut: only when the text cannot fit the kind of document.
                assert kind == "letter"
                assert sum(len(line["text"]) for line in lines) > 12000
                continue
            assert_nothing_lost(lines, result)


@pytest.mark.parametrize("seed", range(40))
def test_random_short_letters_always_fit(seed):
    rng = random.Random(1000 + seed)
    lines = random_lines(rng, rng.randint(1, 30))
    for wrapped in (False, True):
        assert_nothing_lost(lines, P.parse(lines, "letter", None, wrapped=wrapped))


def test_a_huge_document_overflows_into_to_sort():
    rng = random.Random(7)
    lines = [{"n": i + 1, "page": 1, "text": "Experience" if i % 3 == 0 else "• " + " ".join(
        rng.choice(WORDS) for _ in range(8)), "list": i % 3 != 0, "source": "body"} for i in range(1500)]
    assert_nothing_lost(lines, P.parse(lines, "resume", "en"))
    with pytest.raises(P.TooLong):
        P.parse(lines, "letter", "en")


# ---------------------------------------------------------------------------
# Fix round 1: headings, dates, cities, the name, columns, hyphens and notes


def made(texts, **extra):
    out = []
    for i, item in enumerate(texts, start=1):
        text, style = (item, {}) if isinstance(item, str) else item
        line = {"n": i, "page": 1, "text": text, "source": "body"}
        line.update(extra)
        line.update(style)
        out.append(line)
    return out


def section_titles(result):
    return [s["title"] for s in result["content"]["sections"]]


def test_a_short_capitalised_skill_is_no_section():
    lines = made(["Camille Durand", "camille@example.com", ("SKILLS", {"bold": True}), "PYTHON", "SQL", "EXCEL",
                  ("EXPERIENCE", {"bold": True}), "Analyst, Acme"])
    result = P.parse(lines, "resume", "en")
    assert section_titles(result) == ["SKILLS", "EXPERIENCE"]
    assert_nothing_lost(lines, result)


def test_a_bold_line_standing_alone_opens_a_custom_section():
    lines = made(["Camille Durand", ("EXPERIENCE", {"bold": True}), "Analyst, Acme",
                  ("VOLUNTEERING", {"bold": True}), "Food bank, Lyon"])
    assert "VOLUNTEERING" in section_titles(P.parse(lines, "resume", "en"))


@pytest.mark.parametrize("text", ["2019-2021", "09/2019-06/2021", "2015/2016", "2018 – 2020", "2015/16"])
def test_date_ranges_are_not_phone_numbers(text):
    assert P.contact_type(text) is None


@pytest.mark.parametrize("text", ["06 12 34 56 78", "+44 7700 900123"])
def test_phone_numbers_are_still_phones(text):
    assert P.contact_type(text)[0] == "phone"


@pytest.mark.parametrize("text", ["Analyst at Acme", "Responsable export chez Verlaine", "Data Analyst",
                                  "Sales and Marketing Manager", "Head of Data"])
def test_a_job_line_is_not_a_city(text):
    found = P.contact_type(text)
    assert found is None or found[0] != "city", found


@pytest.mark.parametrize("text", ["Paris", "Lyon, France", "Saint-Étienne", "New York", "Aix-en-Provence"])
def test_places_are_cities(text):
    assert P.contact_type(text) == ("city", text, "")


def test_a_job_title_above_the_name_is_the_headline():
    lines = made(["Product Manager", ("Camille Durand", {"bold": True, "size": 20}), "camille@example.com",
                  ("EXPERIENCE", {"bold": True}), "Product Manager, Acme"])
    result = P.parse(lines, "resume", "en")
    header = result["content"]["header"]
    assert header["name"] == "Camille Durand" and header["title"] == "Product Manager"
    assert_nothing_lost(lines, result)


def test_two_columns_the_name_at_the_top_of_the_right_column():
    left = ["CONTACT", "Paris", "camille@example.com", "SKILLS", "Python", "SQL", "LANGUAGES", "English", "French"]
    right = [("Camille Durand", {"bold": True, "size": 20}), "EXPERIENCE", "Data Analyst at Acme Corporation, Paris",
             "Built dashboards used by the sales teams"]
    lines = made([(t, {"column": 1}) for t in left] + [(t if isinstance(t, str) else t[0],
                                                          dict({"column": 2}, **(t[1] if not isinstance(t, str) else {})))
                                                         for t in right])
    result = P.parse(lines, "resume", "en", wrapped=True)
    assert result["content"]["header"]["name"] == "Camille Durand"
    languages = next(s for s in result["content"]["sections"] if s["type"] == "languages")
    assert "Camille Durand" not in json.dumps(languages, ensure_ascii=False)
    assert_nothing_lost(lines, result)


def test_hyphenated_pdf_lines_are_joined_and_counted(tmp_path):
    extracted = X.extract(F.hyphenated_pdf(tmp_path / "h.pdf"))
    result = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    texts = json.dumps(result["content"], ensure_ascii=False)
    assert "manage-ment of a team" in texts  # no space added; the hyphen stays (the file's characters)
    assert "well- Known" in texts  # a capital after the hyphen: kept with its space
    assert result["hyphen_joins"] == 1
    assert result["check"]["ok"], result["check"]


def test_footnotes_go_to_sort_in_a_resume_and_a_letter(tmp_path):
    extracted = X.extract(F.notes_docx(tmp_path / "n.docx"))
    notes = [line["n"] for line in extracted["lines"] if line["source"] in ("footnote", "endnote")]
    for kind in ("resume", "letter"):
        result = P.parse(extracted["lines"], kind, "en")
        assert set(notes) <= set(result["to_sort"]), kind
        assert result["check"]["ok"], kind


def test_literal_lines_reach_the_document_exactly_as_written(tmp_path):
    extracted = X.extract(F.literal_marks_docx(tmp_path / "l.docx"))
    result = P.parse(extracted["lines"], "resume", "en")
    texts = P.content_texts(result["content"])
    joined = "\n".join(texts)
    for text in ("Rated 5* hotel * best * service", "Rating ****", "a *bold*", "My [best] site"):
        assert text in joined, text
    assert "**" not in joined.replace("Rating ****", "")
    assert result["check"]["ok"]


def test_the_result_carries_the_roles_it_was_built_from(tmp_path):
    lines, result = parsed(tmp_path, "en.docx", F.resume_en_docx)
    again = P.build_resume(lines, "en", result["roles"])
    strip = lambda h: dict(h, contacts=[(c["type"], c["label"]) for c in h["contacts"]])
    assert strip(again["content"]["header"]) == strip(result["content"]["header"])
    assert [s["title"] for s in again["content"]["sections"]] == section_titles(result)
