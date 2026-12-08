"""The AI tidy step (import_ai.py): line numbers in, line numbers out, nothing reworded."""
from __future__ import annotations

import json

import pytest

import import_fixtures as F
from tailored import import_ai as A
from tailored import import_extract as X
from tailored import import_parse as P
from tailored.ai import copy_paste, prompting, registry
from tailored.doc_templates import TEMPLATES
from test_import_parse import assert_nothing_lost


@pytest.fixture
def cv(tmp_path):
    extracted = X.extract(F.resume_en_docx(tmp_path / "cv.docx"))
    local = P.parse(extracted["lines"], "resume", "en")
    return extracted, local


def numbers_of(extracted, *texts):
    out = []
    for text in texts:
        out.append(next(line["n"] for line in extracted["lines"] if line["text"].lstrip("•- ") == text))
    return out


def test_the_request_withholds_contacts_and_numbers_every_line(cv):
    extracted, local = cv
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    sent = payload["lines"]
    assert "jordan.blake@example.com" not in sent and "7700 900123" not in sent
    assert "[EMAIL]" in sent and "[PHONE]" in sent
    assert set(mapping.values()) >= {"jordan.blake@example.com"}
    rows = sent.split("\n")
    assert len(rows) == len(extracted["lines"])
    assert rows[0].startswith("1| ") and "Jordan Blake" in rows[0]
    prompt = prompting.build_prompt(registry.get(A.TASK), payload)
    assert "jordan.blake@example.com" not in prompt
    assert "<" in prompt  # the lines travel inside data tags


def test_both_tasks_are_registered_with_schemas():
    for name in A.TASKS:
        task = registry.get(name)
        assert task.untrusted_fields == ("lines",)
        assert "never" in task.instructions.lower()
    assert "layout" in registry.get(A.LAYOUT_TASK).schema["required"]


def resume_answer(extracted, **extra):
    n = lambda *t: numbers_of(extracted, *t)  # noqa: E731
    answer = {
        "kind": "resume",
        "language": "en",
        "resume": {
            "name": n("Jordan Blake")[0],
            "headline": n("Export Sales Manager")[:1],
            "sections": [
                {"type": "experience", "title": n("Experience")[0], "entries": [
                    {"head": [n("Export Sales Manager")[0] + 1], "bullets": [[x] for x in n(
                        "Built a network of eleven distributors in Southern Europe.",
                        "Grew export revenue from 6.2 to 9.4 million euros.")]},
                ]},
            ],
        },
    }
    answer.update(extra)
    return answer


def test_a_valid_answer_builds_the_document_from_the_users_lines(cv):
    extracted, local = cv
    result = A.apply_answer(extracted, resume_answer(extracted))
    c = result["content"]
    assert c["header"]["name"] == "Jordan Blake"
    assert c["sections"][0]["type"] == "experience"
    assert len(c["sections"][0]["entries"][0]["bullets"]) == 2
    # Every line the answer left out is in "To sort", word for word.
    assert set(result["ai"]["left_out"]) <= set(result["to_sort"])
    assert result["to_sort"]
    assert_nothing_lost(extracted["lines"], result)
    change = A.changes(local, result)
    assert change["to_sort"][1] == len(result["to_sort"])


def test_unknown_and_repeated_numbers_are_reported_and_ignored(cv):
    extracted, _ = cv
    answer = resume_answer(extracted)
    answer["resume"]["contacts"] = [9999, 1, 1, -3]
    result = A.apply_answer(extracted, answer)
    assert 9999 in result["ai"]["unknown"] or "9999" in result["ai"]["unknown"]
    assert 1 in result["ai"]["duplicates"]
    assert_nothing_lost(extracted["lines"], result)


def test_an_answer_cannot_carry_text():
    task = registry.get(A.TASK)
    sneaky = json.dumps({"kind": "resume", "language": "en", "resume": {"name": "Jordan Blake, CEO of everything"}})
    value, errors = copy_paste.parse_answer(task, sneaky)
    assert value is None and errors
    extra = json.dumps({"kind": "resume", "language": "en", "summary": "invented"})
    assert copy_paste.parse_answer(task, extra)[0] is None


def test_an_answer_without_any_known_line_is_refused(cv):
    extracted, _ = cv
    with pytest.raises(A.ImportAnswerError):
        A.apply_answer(extracted, {"kind": "resume", "language": "en", "resume": {"name": 5000}})
    with pytest.raises(A.ImportAnswerError):
        A.apply_answer(extracted, {"kind": "letter", "language": "en"})
    with pytest.raises(A.ImportAnswerError):
        A.apply_answer(extracted, ["not", "an", "object"])


def test_a_letter_answer(tmp_path):
    extracted = X.extract(F.letter_en_docx(tmp_path / "l.docx"))
    lines = extracted["lines"]
    total = [line["n"] for line in lines]
    answer = {"kind": "letter", "language": "en", "letter": {
        "sender": total[:1], "paragraphs": [[n] for n in total[1:-1]], "signature": total[-1:]}}
    result = A.apply_answer(extracted, answer)
    assert result["kind"] == "letter"
    assert result["content"]["signature"]["name"] == lines[-1]["text"]
    assert_nothing_lost(lines, result)


@pytest.mark.parametrize("template", TEMPLATES)
def test_layout_accepts_each_built_in_template(cv, template):
    extracted, _ = cv
    answer = resume_answer(extracted, layout={"template": template})
    parsed, errors = copy_paste.parse_answer(registry.get(A.LAYOUT_TASK), json.dumps(answer))
    assert not errors
    assert A.apply_answer(extracted, parsed)["ai"]["template"] == template


def test_layout_keeps_only_what_the_app_can_draw(cv):
    extracted, _ = cv
    answer = resume_answer(extracted, layout={"template": "modern", "fonts": {
        "name": {"family": "georgia", "size": 28, "weight": 700},
        "headline": {"family": "comic_sans", "size": 11},
        "contacts": {"size": 99},
        "made_up": {"size": 10},
    }})
    result = A.apply_answer(extracted, answer)
    assert result["ai"]["template"] == "modern"
    fonts = result["content"]["style"]["fonts"]
    assert fonts["name"] == {"family": "georgia", "size": 28, "weight": 700}
    assert fonts["headline"] == {"size": 11}
    assert "contacts" not in fonts and "made_up" not in fonts
    assert set(result["ai"]["dropped_fonts"]) >= {"headline.family", "contacts.size", "made_up"}
    value, errors = copy_paste.parse_answer(registry.get(A.LAYOUT_TASK), json.dumps(answer))
    assert errors and value is None  # the schema itself already refuses a family outside the list


# ---------------------------------------------------------------------------
# Fix round 1: every line is searched for contact details, and the exact payload is checked

SECRETS = ("camille.durand@example.com", "+33 6 12 34 56 78", "6 12 34 56 78", "linkedin.com/in/camille-durand-123",
           "github.com/cdurand42", "06 98 76 54 32", "cdurand.example.org", "rue des Lilas", "75011", "Chemin du Moulin",
           "69002", "cdurand.dev", "camille-durand.fr")


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_the_exact_payload_withholds_every_contact_detail(tmp_path, kind):
    extracted = X.extract(F.contacts_docx(tmp_path / "c.docx"))
    local = P.parse(extracted["lines"], kind, "en")
    payload, mapping = A.build_payload(extracted, local, kind, "en")
    sent = json.dumps(payload, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in sent, secret
    rows = payload["lines"].split("\n")
    assert rows[0] == "1| [11pt] Camille Durand"
    assert rows[1] == "2| [11pt] Data Analyst"
    assert rows[2] == "3| [11pt] [EMAIL] | [PHONE]"
    assert rows[6] == "7| [11pt] Analyst, Acme\t2019 - 2021"  # a date range is no phone
    assert "Node.js" in rows[10] and "ASP.NET" in rows[10]  # not web addresses
    assert "Personal address for mail: [ADDRESS" in rows[9]
    # The mapping lists exactly the placeholders sent, and each stands for text of the file.
    file_text = "\n".join(line["text"] for line in extracted["lines"])
    assert mapping and all(p in payload["lines"] for p in mapping)
    assert all(original in file_text for original in mapping.values())
    # Nothing is restored in the document: it is built from the file's own lines.
    assert "[EMAIL]" not in json.dumps(local["content"])


def test_the_withheld_summary_lists_each_placeholder():
    summary = A.withheld_summary({"[PHONE]": "06 12 34 56 78", "[EMAIL]": "a@example.com"})
    assert summary == [{"placeholder": "[EMAIL]", "original": "a@example.com"},
                       {"placeholder": "[PHONE]", "original": "06 12 34 56 78"}]


# ---------------------------------------------------------------------------
# Fix round 2: a number is withheld only as a postcode; web addresses in any case

EXPECTED_ROWS = {
    6: "Managed 15000 customers across Europe",
    7: "Team of 1200 people in Lyon",
    8: "Grew sales by 3500 units",
    9: "ISO 9001 audits",
    12: "Built with Node.js, Vue.js and ASP.NET",
    15: "Visited 12 road shows",
}


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_numbers_are_sent_and_only_postcodes_and_addresses_are_withheld(tmp_path, kind):
    extracted = X.extract(F.numbers_and_links_docx(tmp_path / "n.docx"))
    local = P.parse(extracted["lines"], kind, "en")
    payload, mapping = A.build_payload(extracted, local, kind, "en")
    rows = {int(r.split("|", 1)[0]): r.split("] ", 1)[1] for r in payload["lines"].split("\n")}
    for n, text in EXPECTED_ROWS.items():
        assert rows[n] == text, (n, rows[n])  # sent as written
    placeholders = {v: k for k, v in mapping.items()}
    assert rows[4] == "Paris " + placeholders["75011"]  # the contact zone: "City 75011"
    assert rows[13] == "Office: %s Paris" % placeholders["75011"]  # "75011 City" alone
    assert rows[10] == "Portfolio: " + placeholders["GitHub.com/cdurand42"]
    assert rows[11] == "See " + placeholders["LinkedIn.com/in/camille-d"]
    assert rows[14] == "Contact address: %s %s Lyon" % (placeholders["4 Chemin du Moulin"], placeholders["69002"])
    for secret in ("75011", "69002", "GitHub.com", "LinkedIn.com", "Chemin du Moulin", "camille@example.com"):
        assert secret not in payload["lines"], secret
    assert set(mapping.values()) == {"camille@example.com", "75011", "GitHub.com/cdurand42",
                                     "LinkedIn.com/in/camille-d", "4 Chemin du Moulin", "69002"}


@pytest.mark.parametrize("text, zone, streets, postcodes", [
    ("Managed 15000 customers across Europe", False, [], []),
    ("Team of 1200 people in Lyon", False, [], []),
    ("ISO 9001 audits", False, [], []),
    ("ISO 9001", False, [], []),
    ("Paris 75011", False, [], ["75011"]),
    ("75011 Paris", False, [], ["75011"]),
    ("1003 Lausanne", False, [], ["1003"]),
    ("Founded in 2019", True, [], []),
    ("Lyon 2019", False, [], []),
    ("12 rue des Lilas, 75011 Paris", False, ["12 rue des Lilas"], ["75011"]),
    ("Grew sales by 3500 units", True, [], []),  # in the contact zone too: no sign of an address
    ("+33 6 12 34 56 78", True, [], []),
    ("London SW1A 1AA", False, [], ["SW1A 1AA"]),
])
def test_address_pieces(text, zone, streets, postcodes):
    found_streets, spans = A.address_pieces(text, zone)
    assert found_streets == streets
    assert [text[a:b] for a, b in spans] == postcodes


@pytest.mark.parametrize("text, found", [
    ("Portfolio: GitHub.com/cdurand42", ["GitHub.com/cdurand42"]),
    ("See LinkedIn.com/in/camille-d", ["LinkedIn.com/in/camille-d"]),
    ("Profile on LinkedIn.com", ["LinkedIn.com"]),
    ("WWW.Example.org", ["WWW.Example.org"]),
    ("Site cdurand.dev", ["cdurand.dev"]),
    ("Built with Node.js, Vue.js and ASP.NET or asp.net", []),
])
def test_web_addresses_in_any_case(text, found):
    assert sorted(set(A._domains(text))) == sorted(found)


# ---------------------------------------------------------------------------
# Fix round 3: postcodes in more shapes, a short contact zone, streets in it, domains in any case


def _rows(path, kind):
    extracted = X.extract(path)
    local = P.parse(extracted["lines"], kind, "en")
    payload, mapping = A.build_payload(extracted, local, kind, "en")
    rows = {int(r.split("|", 1)[0]): r.split("] ", 1)[1] for r in payload["lines"].split("\n")}
    return rows, {v: k for k, v in mapping.items()}, A.contact_zone(extracted, local)


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_round3_lines_in_both_directions(tmp_path, kind):
    rows, ph, _ = _rows(F.lines_docx(tmp_path / "z.docx", F.ZONE_RESUME), kind)
    # outside the contact zone (after the section title): withheld
    assert rows[9] == "Office: %s PARIS" % ph["75011"]
    assert rows[10] == "%s Paris" % ph["F-75011"]
    assert rows[11] == "%s Luxembourg" % ph["L-1234"]
    assert rows[12] == "San Francisco, CA %s" % ph["94105"]
    assert rows[13] == "Mail stop %s" % ph["94105-1234"]
    assert rows[14] == "%s Amsterdam" % ph["1012 AB"]
    assert rows[15] == "Hauptstraße 12, %s Berlin" % ph["10115"]  # outside the zone: the street needs its number first
    assert rows[16] == ph["12 Hauptstraße"]
    # outside the contact zone: sent as written
    for n in range(17, 23):
        assert rows[n] == F.ZONE_RESUME[n - 1], rows[n]
    if kind == "resume":
        # the top of a résumé is its contact zone
        assert rows[2] == "10000 hours of flight"  # no other sign of an address on the line
        assert rows[3] == "%s, Lyon" % ph["rue des Lilas"]
        assert rows[4] == "%s, %s" % (ph["Résidence Les Pins"], ph["bât. B"])
        assert rows[5].startswith("%s Lausanne | " % ph["CH-1003"])
        assert rows[6] == "%s, Madrid" % ph["Calle Mayor 5"]
        assert rows[7] == "Visit %s" % ph["Camille-Durand.fr"]


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_a_letter_s_blocks_and_body(tmp_path, kind):
    rows, ph, zone = _rows(F.lines_docx(tmp_path / "l.docx", F.ZONE_LETTER), kind)
    assert {2, 3, 4, 6} <= zone
    assert rows[2] == ph["Hauptstraße 12"]
    assert rows[3] == "%s Berlin" % ph["10115"]
    assert rows[4] == "Visit %s" % ph["Camille-Durand.fr"]
    assert rows[6] == "%s, Madrid" % ph["Calle Mayor 5"]
    assert rows[9] == F.ZONE_LETTER[8]  # 15000 customers, 10000 hours: sent
    assert rows[10] == "My portfolio is at %s and I work with Node.js and ASP.NET." % ph["Camille-Durand.fr"]


def test_contact_section_after_the_main_pdf_column_is_withheld():
    source = X._Lines()
    for text in ["Avery Finch", "EXPERIENCE", "Service Engineer", "2020 - 2024"] + ["Managed 15000 customers"] * 5:
        source.add(text, column=1)
    for text in ["CONTACT", "Hauptstraße 12, Berlin", "Calle Mayor 5", "Avenue Foch, Paris",
                 "SKILLS", "Built dashboards for 15000 customers", "Calle Nueva 31"]:
        source.add(text, column=2)
    extracted = {"file_type": "pdf", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    assert set(local["roles"]["contact_titles"]) == {10}
    assert {"Hauptstraße 12", "Calle Mayor 5", "Avenue Foch"} <= set(mapping.values())
    for text in ("Hauptstraße 12", "Calle Mayor 5", "Avenue Foch"):
        assert text not in payload["lines"]
    for text in ("Managed 15000 customers", "Built dashboards for 15000 customers", "Calle Nueva 31"):
        assert text in payload["lines"]


@pytest.mark.parametrize("title", [
    "KONTAKT", "Kontakt", "Contatti", "Contacto", "Contato", "Contactgegevens", "Kontaktdaten",
])
def test_international_contact_titles_start_a_contact_zone(title):
    source = X._Lines()
    for text in ["Avery Finch", "EXPERIENCE"] + ["Managed 15000 customers"] * 7:
        source.add(text, column=1)
    source.add(title, column=2)
    source.add("Hauptstraße, Berlin", column=2)
    extracted = {"file_type": "pdf", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    assert local["roles"]["contact_titles"] == [10]
    assert "Hauptstraße" in mapping.values()
    assert "Hauptstraße" not in payload["lines"]


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_footer_streets_are_withheld(kind):
    source = X._Lines()
    source.add("Avery Finch", size=22)
    for text in ["EXPERIENCE", "Dear Hiring Team,"] + ["Managed 15000 customers"] * 7:
        source.add(text)
    source.add("Hauptstraße, Berlin", source="footer")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(extracted["lines"], kind, "en")
    payload, mapping = A.build_payload(extracted, local, kind, "en")
    assert 11 in A.contact_zone(extracted, local)
    assert "Hauptstraße" in mapping.values()
    assert "Hauptstraße" not in payload["lines"]


@pytest.mark.parametrize("street, town", [
    ("Place Bellecour", "Lyon"), ("Bd Voltaire", "Paris"),
    ("Cours Lafayette", "Lyon"), ("Av. Foch", "Paris"),
])
def test_unnumbered_street_prefixes_in_a_contact_zone(street, town):
    line = "%s, %s" % (street, town)
    assert A.address_pieces(line, True) == ([street], [])
    assert A.address_pieces(line, False) == ([], [])


@pytest.mark.parametrize("heading", ["Things I did", "What I worked on", "WORK HISTORY NOTES"])
def test_plain_heading_ends_the_contact_zone(heading):
    source = X._Lines()
    for text in ["Avery Finch", "Service Engineer", "CONTACT", "ADDRESS", "Avenue Foch, Paris",
                 "avery@example.org", heading, "Opened 3 stores on Calle Mayor",
                 "Ran the Avenue project for Booking.com", "Managed 15000 customers",
                 "Moved 2500 pallets to the 75011 depot", "Lyon 2024"]:
        source.add(text)
    extracted = {"file_type": "pdf", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    assert 5 in A.contact_zone(extracted, local)
    assert A.contact_zone(extracted, local).isdisjoint(range(7, 13))
    assert "Avenue Foch" in mapping.values()
    assert "Opened 3 stores on Calle Mayor" in payload["lines"]
    assert "Ran the Avenue project" in payload["lines"]


@pytest.mark.parametrize("street", ["Place Bellecour", "Via Roma", "Hauptstraße"])
def test_last_unnumbered_contact_street_is_not_read_as_a_plain_heading(street):
    source = X._Lines()
    for text in ["Avery Finch", "Service Engineer", "CONTACT", "avery@example.org",
                 street, "Opened 3 stores last year"]:
        source.add(text)
    extracted = {"file_type": "pdf", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    assert street in mapping.values()
    assert street not in payload["lines"]


@pytest.mark.parametrize("source_type", ["body", "header"])
def test_address_late_in_the_header_is_withheld(source_type):
    source = X._Lines()
    source.add("Avery Finch", size=22)
    source.add("Service Engineer")
    for n in range(6):
        source.add("Profile line %d" % n)
    source.add("Avenue Foch, Paris", source=source_type)
    if source_type == "body":
        source.add("avery@example.org")  # the parser places the adjacent address in the header
    source.add("EXPERIENCE")
    source.add("Managed 15000 customers", list=True)
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en")
    assert 9 in A.contact_zone(extracted, local)
    payload, _ = A.build_payload(extracted, local, "resume", "en")
    assert "Avenue Foch" not in payload["lines"]
    assert "Managed 15000 customers" in payload["lines"]


def test_without_section_titles_body_figures_are_still_sent(tmp_path):
    rows, _, _ = _rows(F.lines_docx(tmp_path / "n.docx", F.NO_TITLES), "resume")
    assert rows[5] == "Planned 2500 deliveries"  # in the zone, no sign of an address
    assert rows[9] == "Managed 15000 customers across Europe"
    assert rows[10] == "Shipped 12000 parcels to Lyon"


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_titleless_document_keeps_structured_contacts_beyond_the_bounded_fallback(kind):
    source = X._Lines()
    source.add("Avery Finch")
    for i in range(10):
        source.add("contact%d@example.org" % i)
    source.add("Hauptstraße, Berlin", source="footer")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(extracted["lines"], kind, "en")
    prefix = "header.contacts." if kind == "resume" else "sender.contacts."
    assert any(path.startswith(prefix) for path in local["placement"]["9"])
    structured = {n for n in range(9, 12) if any(path.startswith(prefix) for path in local["placement"][str(n)])}
    assert 9 in structured
    assert A.contact_zone(extracted, local) == set(range(1, 9)) | {12} | structured


@pytest.mark.parametrize("text, zone, streets, postcodes", [
    ("75011 PARIS", False, [], ["75011"]),
    ("Budget 5000 EUR", False, [], []),
    ("CH-1003 Lausanne", True, [], ["CH-1003"]),
    ("CH-1003 Lausanne", False, [], ["CH-1003"]),
    ("CA 94105", False, [], ["94105"]),
    ("94105-1234", False, [], ["94105-1234"]),
    ("Projects 2019-2021", False, [], []),
    ("1012 AB Amsterdam", False, [], ["1012 AB"]),
    ("2012 AB Haarlem", False, [], ["2012 AB"]),
    ("2012 AB Haarlem", True, [], ["2012 AB"]),
    ("2012 AB Aerdenhout", True, [], ["2012 AB"]),
    ("2012 AB", True, [], ["2012 AB"]),
    ("2012 AB", False, [], []),
    ("Kerkstraat 5, 1012 AB Amsterdam (NL)", True, ["Kerkstraat 5"], ["1012 AB"]),
    ("avery@example.org | 1012 AB Amsterdam NL", True, [], ["1012 AB"]),
    ("Phone +31 6 12345678, 2012 AB Haarlem (Noord-Holland)", True, [], ["2012 AB"]),
    ("2019 AB Testing", False, [], []),
    ("2019 AB Testing", True, [], []),
    ("Since 2019 AB Testing at Acme", False, [], []),
    ("Since 2019 AB Testing at Acme", True, [], []),
    ("Top 1000 Paris", False, [], []),
    ("Lyon 2024", True, [], []),
    ("10000 hours of flight", True, [], []),
    ("Lyon, 69002", True, [], ["69002"]),
    ("rue des Lilas, Lyon", True, ["rue des Lilas"], []),
    ("rue des Lilas, Lyon", False, [], []),
    ("Hauptstraße 12", True, ["Hauptstraße 12"], []),
    ("Via Roma 12, 00184 Roma", True, ["Via Roma 12"], ["00184"]),
    ("Applied via LinkedIn", True, [], []),
])
def test_address_pieces_round3(text, zone, streets, postcodes):
    found_streets, spans = A.address_pieces(text, zone)
    assert found_streets == streets
    assert [text[a:b] for a, b in spans] == postcodes


@pytest.mark.parametrize("text", [
    "2018 IT Strategy", "2023 HR Transformation", "2021 QA Lead", "2020 US Election",
    "2019 BV Holland", "2019 AB Volvo partnership", "2019 EU Commission grant",
])
def test_dutch_postcode_like_body_text_is_sent(text):
    assert A.address_pieces(text, False) == ([], [])


@pytest.mark.parametrize("text, any_case, found", [
    ("Visit Camille-Durand.fr", True, ["Camille-Durand.fr"]),
    ("Visit Camille-Durand.fr", False, []),
    ("Node.js, Vue.js, ASP.NET, Socket.IO", True, []),
    ("e.g. the U.S. market", True, []),
])
def test_mixed_case_domains_in_the_zone_and_letters(text, any_case, found):
    assert sorted(set(A._domains(text, any_case))) == found


@pytest.mark.parametrize("sidebar", [
    [("Address", {}), ("• Kerkstraat 5", {}), ("• Calle Mayor 5", {}), ("• Hauptstraße 12", {})],
    [("Avery Finch", {}), ("Kerkstraat 5", {"list": True}), ("Hauptstraße 12", {"list": True}),
     ("Calle Mayor 5, Madrid", {"list": True})],
    [("Home address", {}), ("Kerkstraat 5", {"list": True}), ("Office", {}), ("• Hauptstraße 12", {})],
    [("Postal", {}), ("Led Zeppelin Straße 4? no", {}), ("Lyon Office", {}),
     ("Opened Monday to Friday", {}), ("Hauptstraße 12", {})],
    [("Visitor Information", {}), ("Opened Monday to Friday", {}), ("Hauptstraße 12", {})],
    [("Lyon Office", {}), ("Opened Monday to Friday", {}), ("SKILLS", {}), ("Calle Nueva 31", {})],
])
def test_contact_sidebar_keeps_addresses_after_labels(sidebar):
    source = X._Lines()
    for text in ["Avery Finch", "EXPERIENCE"] + ["Managed 15000 customers"] * 7:
        source.add(text, column=1)
    source.add("CONTACT", column=2)
    for text, options in sidebar:
        source.add(text, column=2, **options)
    extracted = {"file_type": "pdf", "lines": source.items}
    local = P.parse(extracted["lines"], "resume", "en", wrapped=True)
    payload, mapping = A.build_payload(extracted, local, "resume", "en")
    for street in ("Kerkstraat 5", "Calle Mayor 5", "Hauptstraße 12"):
        if any(street in text for text, _ in sidebar):
            assert street not in payload["lines"]
            assert street in " ".join(mapping.values())
    if any(text == "SKILLS" for text, _ in sidebar):
        assert local["roles"]["sections"][-1]["type"] == "skills"
        assert "Calle Nueva 31" in payload["lines"]
    assert "Managed 15000 customers" in payload["lines"]


@pytest.mark.parametrize("kind", ["resume", "letter"])
def test_untitled_docx_keeps_page_headers_beyond_the_top_fallback(kind):
    source = X._Lines()
    source.add("Avery Finch")
    for _ in range(8):
        source.add("Did things for 15000 customers")
    source.add("Hauptstraße 12, Berlin", source="header")
    source.add("Kerkstraat 5", source="header")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(source.items, kind, "en")
    payload, mapping = A.build_payload(extracted, local, kind, "en")
    assert {10, 11} <= A.contact_zone(extracted, local)
    assert {"Hauptstraße 12", "Kerkstraat 5"} <= set(mapping.values())
    assert "Hauptstraße" not in payload["lines"]
    assert "Kerkstraat" not in payload["lines"]
    assert "Did things for 15000 customers" in payload["lines"]


@pytest.mark.parametrize("zone", [False, True])
@pytest.mark.parametrize("line, postcode", [
    ("1971 AB IJmuiden", "1971 AB"),
    ("2042 AB Zandvoort", "2042 AB"),
    ("1941 AB Beverwijk", "1941 AB"),
    ("2061 AB Bloemendaal", "2061 AB"),
    ("1901 AB Castricum", "1901 AB"),
    ("Office: 2042 AB Zandvoort", "2042 AB"),
    ("2042 PR Zandvoort", "2042 PR"),
    ("1921 AB Akersloot", "1921 AB"),
    ("1976 AB IJmuiden", "1976 AB"),
    ("2071 AB Santpoort-Noord", "2071 AB"),
    ("2511 AB 's-Gravenhage", "2511 AB"),
    ("2018 IT Strategy", None),
    ("Since 2019 AB Testing at Acme", None),
])
def test_dutch_address_postcodes_survive_year_disambiguation(line, postcode, zone):
    _, spans = A.address_pieces(line, zone)
    assert [line[a:b] for a, b in spans] == ([postcode] if postcode else [])


@pytest.mark.parametrize("recipient_align", ["left", "right"])
def test_letter_sender_and_recipient_are_withheld_without_greeting_or_subject(recipient_align):
    source = X._Lines()
    source.add("Avery Finch")
    for i in range(8):
        source.add("sender%d@example.org" % i)
    source.add("12 rue des Lilas", align="left")
    source.add("Nordvik Pumps", align=recipient_align)
    source.add("Calle Mayor 5, Madrid", align=recipient_align)
    source.add("I am writing to apply for the advertised role.")
    source.add("Opened 3 stores on Calle Nueva.")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(source.items, "letter", "en")
    payload, mapping = A.build_payload(extracted, local, "letter", "en")
    assert not local["roles"]["greeting"] and not local["roles"]["subject"]
    assert {10, 11, 12} <= A.contact_zone(extracted, local)
    assert local["roles"]["recipient"] == [11, 12]
    assert "Calle Mayor 5" in mapping.values()
    assert "Calle Mayor 5" not in payload["lines"]
    assert "Opened 3 stores on Calle Nueva." in payload["lines"]


@pytest.mark.parametrize("language, greeting, closing", [
    ("en", "Dear Hiring Team,", "Yours sincerely,"),
    ("fr", "Madame, Monsieur,", "Cordialement,"),
    ("en", None, "Yours sincerely,"),
])
def test_letter_sender_street_is_withheld_after_closing(language, greeting, closing):
    source = X._Lines()
    if greeting:
        source.add(greeting)
    for _ in range(9):
        source.add("I bring ten years of service work to the team.")
    source.add("I opened 3 stores on Calle Mayor.")
    source.add(closing)
    source.add("Avery Finch")
    source.add("Hauptstraße 12")
    source.add("10115 Berlin")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(source.items, "letter", language)
    payload, mapping = A.build_payload(extracted, local, "letter", language)
    assert source.items[-2]["n"] in A.contact_zone(extracted, local)
    assert "Hauptstraße 12" in mapping.values()
    assert "Hauptstraße 12" not in payload["lines"]
    assert "I opened 3 stores on Calle Mayor." in payload["lines"]


@pytest.mark.parametrize("zone", [False, True])
@pytest.mark.parametrize("line", [
    "2023 PR Campaign", "Led the 2023 PR Campaign for Acme", "2022 PR Manager", "2021 PR Team, Lyon",
    "2020 PR Agency of the year",
])
def test_a_year_before_a_common_word_is_not_a_dutch_postcode(line, zone):
    _, spans = A.address_pieces(line, zone)
    assert spans == [], [line[a:b] for a, b in spans]


@pytest.mark.parametrize("ps", ["P.S. I visited your Rue de la Paix store.", "PS: I visited your Rue de la Paix store.",
                                "P.-S. J'ai visité votre boutique Rue de la Paix."])
def test_a_postscript_ends_the_contact_zone_after_the_closing(ps):
    source = X._Lines()
    source.add("Dear Hiring Team,")
    for _ in range(9):
        source.add("I bring ten years of service work to the team.")
    source.add("Yours sincerely,")
    source.add("Avery Finch")
    source.add("Hauptstraße 12")
    source.add(ps)
    source.add("Rue de la Paix is where I first met your team.")
    extracted = {"file_type": "docx", "lines": source.items}
    local = P.parse(source.items, "letter", "en")
    zone = A.contact_zone(extracted, local)
    numbers = [line["n"] for line in source.items]
    assert numbers[-3] in zone, "the signature block stays in the zone"
    assert numbers[-2] not in zone and numbers[-1] not in zone, "the postscript and what follows are text"
    payload, mapping = A.build_payload(extracted, local, "letter", "en")
    assert "Hauptstraße 12" in mapping.values()
    assert "Rue de la Paix" not in mapping.values()


@pytest.mark.parametrize("line, postscript", [
    ("P.S. I visited your store.", True), ("P.S I visited your store.", True), ("PS: I visited your store.", True),
    ("P.-S. J'ai visité votre boutique.", True), ("PS. I visited your store.", True), ("PS - one more thing.", True),
    ("PS sorry for the long letter.", True),
    ("PS I visited your store.", False), ("PS Media Group", False), ("PSG supporter", False), ("PS5 owner", False),
])
def test_what_counts_as_a_postscript(line, postscript):
    assert bool(A._POSTSCRIPT.match(line)) is postscript
