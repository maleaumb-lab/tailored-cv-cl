"""Notes about the user's life: topic files, blocks, inbox, local split and checks."""
from __future__ import annotations

import re
import threading

import pytest

from tailored import notes, paths
from tailored.notes import NotesError

PID = "a" * 32
OTHER = "b" * 32

TRICKY = (
    "## A heading I typed\n"
    "---\n"
    "```python\nprint('<b>hi</b>')\n```\n"
    "<script>alert(1)</script> & <img src=x onerror=y>\n"
    "# Identity and contact"
)


def test_topics_are_the_fixed_list():
    keys = [k for k, _ in notes.TOPICS]
    assert keys == [
        "identity", "experience", "education", "skills", "projects", "achievements",
        "languages", "interests", "motivations", "stories", "preferences", "facts", "other",
    ]
    assert all(title_key == "data.topic.%s" % k for k, title_key in notes.TOPICS)
    assert notes.SOURCES == (
        "add_info", "hook", "angle", "notes", "emphasis", "import", "manual_edit", "fact_check",
    )


def test_topic_path_is_built_from_the_key(data_dir):
    path = notes.topic_path(PID, "skills")
    assert path == paths.data_dir() / "files" / PID / "notes" / "skills.md"
    assert notes.topic_path(PID, "_inbox").name == "_inbox.md"


@pytest.mark.parametrize(
    "key", ["../skills", "skills.md", "Skills", "", None, 3, "/etc/passwd", "notes/skills", "_other"]
)
def test_topic_path_refuses_anything_else(data_dir, key):
    with pytest.raises(NotesError) as exc:
        notes.topic_path(PID, key)
    assert exc.value.code == "bad_topic"


def test_topic_path_refuses_a_strange_profile_id(data_dir):
    with pytest.raises(NotesError):
        notes.topic_path("../x", "skills")


def test_append_creates_the_file_with_header_and_block(data_dir):
    block = notes.append(PID, "skills", "  I use Python every day.\n", "add_info")
    assert re.match(r"^[0-9a-f]{8}$", block["id"])
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", block["date"])
    assert block["source"] == "add_info" and block["text"] == "I use Python every day."
    raw = notes.topic_path(PID, "skills").read_text(encoding="utf-8")
    assert raw == (
        "# Skills and tools\n\n"
        "<!-- note id=%s date=%s source=add_info -->\nI use Python every day.\n\n"
        % (block["id"], block["date"])
    )
    topic = notes.read_topic(PID, "skills")
    assert topic["key"] == "skills" and topic["blocks"] == [block] and topic["raw"] == raw


def test_read_missing_topic_is_empty(data_dir):
    assert notes.read_topic(PID, "projects") == {"key": "projects", "blocks": [], "raw": ""}


def test_markdown_and_html_round_trip_verbatim(data_dir):
    notes.append(PID, "stories", TRICKY, "hook")
    notes.append(PID, "stories", "Second note.", "notes")
    blocks = notes.read_topic(PID, "stories")["blocks"]
    assert [b["text"] for b in blocks] == [TRICKY, "Second note."]
    assert [b["source"] for b in blocks] == ["hook", "notes"]


def test_a_line_that_looks_like_a_block_separator_stays_inside_the_note(data_dir):
    fake = "before\n<!-- note id=deadbeef date=2020-01-01 source=hook -->\nafter"
    escaped_already = "\\<!-- note id=00000000 date=2020-01-01 source=hook -->"
    notes.append(PID, "other", fake, "add_info")
    notes.append(PID, "other", escaped_already, "add_info")
    blocks = notes.read_topic(PID, "other")["blocks"]
    assert [b["text"] for b in blocks] == [fake, escaped_already]
    # replace and delete rewrite the file: still the same texts
    notes.replace_block(PID, "other", blocks[1]["id"], escaped_already + "!")
    again = notes.read_topic(PID, "other")["blocks"]
    assert [b["text"] for b in again] == [fake, escaped_already + "!"]


def test_duplicate_text_is_skipped(data_dir):
    first = notes.append(PID, "skills", "Excel and SQL.", "add_info")
    assert notes.append(PID, "skills", "  Excel   and\nSQL.  ", "notes") is None
    assert notes.append(PID, "projects", "Excel and SQL.", "add_info") is not None
    assert notes.read_topic(PID, "skills")["blocks"] == [first]


def test_hand_edited_file_with_bom_crlf_and_loose_text(data_dir):
    path = notes.topic_path(PID, "experience")
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "﻿Some text I typed in TextEdit.\r\nSecond line.\r\n\r\n"
        "<!-- note id=0123abcd date=2026-01-02 source=hook -->\r\nA real block.\r\n\r\n"
        "<!-- note id=0123abcd date=bad source=weird -->\r\nSame id, typed by hand.\r\n"
    )
    path.write_bytes(content.encode("utf-8"))
    blocks = notes.read_topic(PID, "experience")["blocks"]
    assert [b["text"] for b in blocks] == [
        "Some text I typed in TextEdit.\nSecond line.",
        "A real block.",
        "Same id, typed by hand.",
    ]
    assert blocks[0]["source"] == "manual_edit"
    assert blocks[1] == {"id": "0123abcd", "date": "2026-01-02", "source": "hook", "text": "A real block."}
    assert blocks[2]["source"] == "manual_edit" and blocks[2]["id"] != "0123abcd"
    assert len({b["id"] for b in blocks}) == 3
    # appending keeps the hand-written text and adds one block
    added = notes.append(PID, "experience", "Appended by the app.", "add_info")
    after = notes.read_topic(PID, "experience")["blocks"]
    assert [b["text"] for b in after][:3] == [b["text"] for b in blocks]
    assert after[3] == added
    assert "\r" not in path.read_text(encoding="utf-8")
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    # ids are stable between reads, so the loose text can be edited and deleted
    assert notes.read_topic(PID, "experience")["blocks"][0]["id"] == blocks[0]["id"]
    notes.delete_block(PID, "experience", blocks[0]["id"])
    assert [b["text"] for b in notes.read_topic(PID, "experience")["blocks"]] == [
        "A real block.", "Same id, typed by hand.", "Appended by the app.",
    ]


def test_a_user_heading_at_the_top_is_not_taken_for_the_header(data_dir):
    path = notes.topic_path(PID, "stories")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# The day I met my mentor\nIt was raining.\n", encoding="utf-8")
    blocks = notes.read_topic(PID, "stories")["blocks"]
    assert [b["text"] for b in blocks] == ["# The day I met my mentor\nIt was raining."]


def test_deleted_file_is_recreated_on_append(data_dir):
    notes.append(PID, "skills", "One.", "add_info")
    notes.topic_path(PID, "skills").unlink()
    notes.append(PID, "skills", "Two.", "add_info")
    assert [b["text"] for b in notes.read_topic(PID, "skills")["blocks"]] == ["Two."]


def test_replace_and_delete_block(data_dir):
    a = notes.append(PID, "skills", "One.", "add_info")
    b = notes.append(PID, "skills", "Two.", "hook")
    changed = notes.replace_block(PID, "skills", b["id"], "  Two, edited.\n")
    assert changed == {"id": b["id"], "date": b["date"], "source": "hook", "text": "Two, edited."}
    notes.delete_block(PID, "skills", a["id"])
    assert notes.read_topic(PID, "skills")["blocks"] == [changed]
    raw = notes.topic_path(PID, "skills").read_text(encoding="utf-8")
    assert raw.startswith("# Skills and tools\n\n<!-- note id=%s " % b["id"])
    with pytest.raises(NotesError) as exc:
        notes.delete_block(PID, "skills", a["id"])
    assert exc.value.code == "not_found"
    with pytest.raises(NotesError) as exc:
        notes.replace_block(PID, "skills", "zzzzzzzz", "x")
    assert exc.value.code == "not_found"
    with pytest.raises(NotesError) as exc:
        notes.replace_block(PID, "skills", b["id"], "   ")
    assert exc.value.code == "empty_text"


def test_append_checks_source_text_and_limits(data_dir):
    with pytest.raises(NotesError) as exc:
        notes.append(PID, "skills", "x", "invented")
    assert exc.value.code == "bad_source"
    with pytest.raises(NotesError) as exc:
        notes.append(PID, "skills", " \n ", "add_info")
    assert exc.value.code == "empty_text"
    with pytest.raises(NotesError) as exc:
        notes.append(PID, "skills", "x" * (notes.MAX_PIECE + 1), "add_info")
    assert exc.value.code == "note_too_long"
    assert notes.append(PID, "skills", "y" * notes.MAX_PIECE, "add_info") is not None


def test_topic_file_size_limit(data_dir, monkeypatch):
    monkeypatch.setattr(notes, "MAX_FILE", 400)
    notes.append(PID, "skills", "a" * 200, "add_info")
    with pytest.raises(NotesError) as exc:
        notes.append(PID, "skills", "b" * 200, "add_info")
    assert exc.value.code == "topic_full"
    assert len(notes.read_topic(PID, "skills")["blocks"]) == 1


def test_append_many_writes_each_topic_once(data_dir, monkeypatch):
    notes.append(PID, "skills", "Already here.", "add_info")
    writes = []
    real_write = notes._write
    monkeypatch.setattr(notes, "_write", lambda path, text: (writes.append(path), real_write(path, text)))
    items = [("One.", "add_info"), ("Already  here.", "hook"), ("Two.", "notes"), ("One.", "add_info")]
    out = notes.append_many(PID, "skills", items)
    assert [b["text"] if b else None for b in out] == ["One.", None, "Two.", None]
    assert len(writes) == 1
    assert [b["source"] for b in notes.read_topic(PID, "skills")["blocks"]] == ["add_info", "add_info", "notes"]
    assert notes.append_many(PID, "skills", [("One.", "add_info")]) == [None] and len(writes) == 1
    with pytest.raises(NotesError):
        notes.append_many(PID, "skills", [("Three.", "add_info"), ("", "add_info")])
    monkeypatch.setattr(notes, "MAX_FILE", 200)
    with pytest.raises(NotesError) as exc:
        notes.append_many(PID, "skills", [("Four." * 10, "add_info"), ("Five.", "add_info")])
    assert exc.value.code == "topic_full"
    assert len(notes.read_topic(PID, "skills")["blocks"]) == 3


def test_control_characters_are_dropped_but_tabs_and_newlines_kept(data_dir):
    block = notes.append(PID, "other", "a\x00b\tc\nd\x07", "add_info")
    assert block["text"] == "ab\tc\nd"


def test_overview_counts_every_topic(data_dir):
    notes.append(PID, "skills", "Python.", "add_info")
    notes.append(PID, "skills", "SQL and more.", "add_info")
    notes.capture(PID, "A hook.", "hook")
    view = notes.overview(PID)
    assert [t["key"] for t in view] == [k for k, _ in notes.TOPICS]
    skills = next(t for t in view if t["key"] == "skills")
    assert skills["blocks"] == 2 and skills["characters"] == len("Python.") + len("SQL and more.")
    assert skills["updated_at"]
    empty = next(t for t in view if t["key"] == "projects")
    assert empty == {"key": "projects", "blocks": 0, "characters": 0, "updated_at": None}


def test_capture_goes_to_the_inbox(data_dir):
    block = notes.capture(PID, "My hook for this company.", "hook")
    assert block["source"] == "hook"
    assert notes.read_topic(PID, "_inbox")["blocks"] == [block]
    assert notes.capture(PID, "My hook for this company.", "hook") is None
    assert notes.capture(PID, "   ", "notes") is None
    with pytest.raises(NotesError):
        notes.capture(PID, "x", "add_info")
    with pytest.raises(NotesError) as exc:
        notes.capture(PID, "x" * (notes.MAX_INPUT + 1), "notes")
    assert exc.value.code == "notes_too_long"


def test_profiles_never_mix(data_dir):
    notes.append(PID, "skills", "Mine.", "add_info")
    assert notes.read_topic(OTHER, "skills")["blocks"] == []
    assert all(t["blocks"] == 0 for t in notes.overview(OTHER))


def test_parallel_appends_lose_nothing(data_dir):
    def add(n):
        notes.append(PID, "projects", "Project number %d." % n, "add_info")

    threads = [threading.Thread(target=add, args=(n,)) for n in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(notes.read_topic(PID, "projects")["blocks"]) == 20
    leftovers = [p.name for p in notes.topic_path(PID, "projects").parent.iterdir() if p.name.startswith(".")]
    assert leftovers == []


# ---------- local split and topic suggestion ----------


def test_split_on_blank_lines():
    text = "First idea.\nStill first.\n\n\n  Second idea.  \r\n\r\nThird."
    assert notes.split_local(text) == ["First idea.\nStill first.", "Second idea.", "Third."]


def test_split_long_paragraph_on_sentences():
    sentence = "This sentence is about forty characters. "
    paragraph = (sentence * 40).strip()  # about 1,640 characters
    pieces = notes.split_local(paragraph)
    assert len(pieces) >= 3
    assert all(len(p) <= 600 for p in pieces)
    assert " ".join(pieces) == paragraph
    assert notes.check_verbatim(paragraph, pieces) == []


def test_split_keeps_a_code_fence_whole():
    text = "Intro.\n\n```\nline one\n\nline two\n```\n\nOutro."
    assert notes.split_local(text) == ["Intro.", "```\nline one\n\nline two\n```", "Outro."]


def test_split_cuts_a_huge_sentence_under_the_piece_limit():
    words = " ".join(["word"] * 3000)  # 14,999 characters, no full stop
    pieces = notes.split_local(words)
    assert all(len(p) <= notes.MAX_PIECE for p in pieces)
    assert " ".join(pieces) == words


def test_split_of_30000_characters_is_verbatim_and_complete():
    paragraphs = ["Paragraph %d talks about Python and leading a team." % i for i in range(500)]
    text = "\n\n".join(paragraphs)[: notes.MAX_INPUT]
    pieces = notes.split_local(text)
    assert notes.check_verbatim(text, pieces) == []
    assert notes.left_out(text, pieces) == []


@pytest.mark.parametrize(
    "piece,topic",
    [
        ("I speak fluent English and some Spanish.", "languages"),
        ("Je parle anglais couramment.", "languages"),
        ("I worked as a project manager at a logistics company.", "experience"),
        ("Two years as a risk analyst at a regional bank.", "experience"),
        ("Trois ans comme ingénieure chez un constructeur.", "experience"),
        ("J'ai fait un stage en entreprise pendant six mois.", "experience"),
        ("Master's degree from the University of Lyon.", "education"),
        ("Diplômée d'une école de commerce.", "education"),
        ("I am proficient in Python, SQL and Excel.", "skills"),
        ("I increased sales by 30% in one year.", "achievements"),
        ("I play the piano and love hiking.", "interests"),
        ("I prefer remote work and a full-time contract.", "preferences"),
        ("Je préfère le télétravail, salaire minimum 40k.", "preferences"),
        ("My email is camille@example.com and my phone is 06 00 00 00 00.", "identity"),
        ("I built a side project: a website for a local bakery.", "projects"),
        ("Blue.", "other"),
    ],
)
def test_suggest_topic(piece, topic):
    assert notes.suggest_topic(piece, "en") == topic


# ---------- verbatim check ----------


def test_check_verbatim_allows_whitespace_changes_only():
    original = "I led a team of five.\n\nWe shipped   the app\nin March."
    good = ["I led a team of five.", "We shipped the app in March.", "the app\n  in"]
    bad = ["I led a team of 5.", "We shipped the app in March!", "", "   ", "Ileda team"]
    assert notes.check_verbatim(original, good) == []
    assert notes.check_verbatim(original, good + bad) == [3, 4, 5, 6, 7]


def test_left_out_spans_give_the_place_in_the_original():
    original = "One idea.\n\nA second idea.\n\nA third idea.\n\nA third idea."
    found = notes.left_out_spans(original, ["One idea.", "A third idea."])
    assert [text for text, _ in found] == ["A second idea.", "A third idea."]
    for text, (start, end) in found:
        assert original[start:end] == text
    assert found[1][1][0] == original.rindex("A third idea.")


def test_left_out_finds_what_the_pieces_did_not_cover():
    original = "One idea.\n\nA second idea.\n\nA third idea."
    assert notes.left_out(original, ["One idea.", "A third idea."]) == ["A second idea."]
    assert notes.left_out(original, ["One idea.", "A second idea.", "A third idea."]) == []
    assert notes.left_out("Same. Same.", ["Same.", "Same."]) == []


# ---------- a note about a fact to check ----------


def test_a_fact_note_starts_with_the_verdict_and_the_quoted_fact():
    assert notes.fact_note_text("SAP", "untrue", "  I never used SAP, only Odoo.\r\n", "en") == (
        "Not true: “SAP”\nI never used SAP, only Odoo."
    )
    assert notes.fact_note_text("SAP", "true", "", "en") == "True: “SAP”"
    assert notes.fact_note_text("12 people", "partly", "A team of 5.", "fr") == "En partie vrai : « 12 people »\nA team of 5."
    assert notes.fact_note_text("2019", None, "It was 2020.", "fr") == "À propos de : « 2019 »\nIt was 2020."
    assert notes.fact_note_text("“Oslo”\n office", "", "Remote only.", "xx") == "About: “Oslo office”\nRemote only."
    assert notes.fact_note_text("x" * 400, "true", None).startswith("True: “" + "x" * notes.MAX_FACT + "…”")


@pytest.mark.parametrize(
    "fact, verdict, detail, code",
    [
        ("SAP", None, "   ", "empty_text"),
        ("SAP", "", "", "empty_text"),
        ("   ", "true", "ok", "empty_text"),
        (None, "true", "ok", "bad_request"),
        ("SAP", "maybe", "ok", "bad_request"),
        ("SAP", "true", "x" * (notes.MAX_PIECE + 1), "note_too_long"),
        ("SAP", "true", 12, "bad_request"),
    ],
)
def test_a_fact_note_refuses_what_it_cannot_keep(fact, verdict, detail, code):
    with pytest.raises(NotesError) as info:
        notes.fact_note_text(fact, verdict, detail)
    assert info.value.code == code


def test_only_what_the_user_says_is_true_vouches_for_a_fact():
    plain = "At Brightfield I ran the SAP order module."
    assert notes.truth_source(plain) == plain
    true = notes.fact_note_text("SAP", "true", "Daily, for two years.", "en")
    assert notes.truth_source(true) == true
    assert notes.truth_source(notes.fact_note_text("SAP", "untrue", "I never used SAP.", "en")) == ""
    assert notes.truth_source(notes.fact_note_text("Faux", "untrue", "", "fr")) == ""
    assert notes.truth_source(notes.fact_note_text("12 people", "partly", "A team of 5.", "en")) == "A team of 5."
    assert notes.truth_source(notes.fact_note_text("12", "partly", "Cinq personnes.", "fr")) == "Cinq personnes."
    assert notes.truth_source(notes.fact_note_text("2019", None, "It was 2020.", "en")) == "It was 2020."
    # a note of the user's own that merely starts like one is kept whole
    assert notes.truth_source("Not true that I hate travel.") == "Not true that I hate travel."


def test_a_fact_note_is_kept_in_the_facts_topic(data_dir):
    text = notes.fact_note_text("SAP", "untrue", "Only Odoo.", "en")
    block = notes.append(PID, notes.FACT_TOPIC, text, notes.FACT_SOURCE)
    assert block["source"] == "fact_check"
    assert notes.append(PID, notes.FACT_TOPIC, text, notes.FACT_SOURCE) is None  # same note: skipped
    raw = notes.topic_path(PID, "facts").read_text(encoding="utf-8")
    assert raw.startswith("# Facts checked (true or not)\n")
    assert [b["text"] for b in notes.read_topic(PID, "facts")["blocks"]] == [text]
    assert notes.suggest_topic("I never used SAP.") != "facts"  # only this button files a note there
