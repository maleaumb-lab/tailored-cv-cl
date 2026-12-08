"""Keyword labels in Download my data and Import, Duplicate and version history."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from sample_content import sample
from tailored import data_archive, documents, label_groups, profiles

B1 = "sections.s2.entries.e2.bullets.b1.text"
TAG = "sections.s4.entries.e8.tags.0"
MANIFEST = {"app": "tailored-cv-cl", "format": 1, "exported_at": "2026-12-07T10:00:00+00:00"}


def labelled(results_id, tools_id):
    doc = sample()
    bullet = doc["sections"][1]["entries"][0]["bullets"][0]["text"]
    at = bullet.index("export revenue")
    doc["labels"] = [
        {"id": "l1", "group_id": results_id, "path": B1, "start": at, "end": at + 14, "text": "export revenue"},
        {"id": "l2", "group_id": tools_id, "path": TAG, "start": 0, "end": 10, "text": "Salesforce"},
    ]
    return doc


def test_groups_and_labels_round_trip_into_another_profile(conn, tmp_path):
    a = profiles.create(conn, "A")["id"]
    b = profiles.create(conn, "B")["id"]
    results = label_groups.create(conn, a, "Results", "pink")
    tools = label_groups.create(conn, a, "Tools", "teal")
    label_groups.create(conn, a, "Unused", "grey")
    documents.create(conn, a, "resume", "Labelled CV", "en", labelled(results["id"], tools["id"]))
    existing = label_groups.create(conn, b, "TOOLS", "blue")  # the same name in B: attached to it

    out = data_archive.export_zip(conn, a, tmp_path / "a.zip")["path"]
    with zipfile.ZipFile(out) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert [g["name"] for g in manifest["label_groups"]] == ["Results", "Tools", "Unused"]

    result = data_archive.import_zip(conn, b, Path(out))
    assert result["documents_added"] == 1 and result["warnings"] == []
    groups = {g["name"]: g for g in label_groups.list_groups(conn, b)}
    assert set(groups) == {"TOOLS", "Results", "Unused"}
    assert groups["Results"]["color"] == "pink" and groups["TOOLS"]["id"] == existing["id"]
    doc = documents.get(conn, b, documents.list_all(conn, b, "resume")[0]["id"])
    assert [(l["id"], l["group_id"]) for l in doc["content"]["labels"]] == [
        ("l1", groups["Results"]["id"]), ("l2", existing["id"]),
    ]
    again = data_archive.import_zip(conn, b, Path(out))
    assert again["documents_skipped"] == 1 and len(label_groups.list_groups(conn, b)) == 3


def test_an_archive_without_groups_imports_as_before_and_drops_orphan_labels(conn, tmp_path):
    b = profiles.create(conn, "B")["id"]
    path = tmp_path / "old.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("manifest.json", json.dumps(MANIFEST))
        zf.writestr("documents/Plain.json", json.dumps(sample()))
        zf.writestr("documents/Orphan.json", json.dumps(labelled("gone1", "gone2")))
    result = data_archive.import_zip(conn, b, path)
    assert result["documents_added"] == 2 and result["warnings"] == []
    assert label_groups.list_groups(conn, b) == []
    for summary in documents.list_all(conn, b, "resume"):
        content = documents.get(conn, b, summary["id"])["content"]
        assert content.get("labels", []) == []


def test_hostile_groups_in_a_manifest_are_skipped(conn, tmp_path):
    b = profiles.create(conn, "B")["id"]
    manifest = dict(MANIFEST, label_groups=[
        {"id": "g1", "name": "Good", "color": "gold"},  # the colour is not one of ours: a free one
        {"id": "g2", "name": ""},
        {"id": "g3", "name": "x" * 500},
        "junk",
        {"name": "No id"},
    ])
    path = tmp_path / "h.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("documents/Doc.json", json.dumps(labelled("g1", "g3")))
    result = data_archive.import_zip(conn, b, path)
    assert result["warnings"] == [{"code": "label_groups_skipped", "name": "4"}]  # one summary
    groups = label_groups.list_groups(conn, b)
    assert [(g["name"], g["color"]) for g in groups] == [("Good", "blue")]
    content = documents.get(conn, b, documents.list_all(conn, b, "resume")[0]["id"])["content"]
    assert [l["id"] for l in content["labels"]] == ["l1"]


def test_an_archive_with_50000_groups_is_fast_and_capped(conn, tmp_path):
    import time

    b = profiles.create(conn, "B")["id"]
    label_groups.create(conn, b, "Mine")
    manifest = dict(MANIFEST, label_groups=[{"id": "g%d" % i, "name": "Group %d" % i, "color": "teal"} for i in range(50000)])
    path = tmp_path / "many.zip"
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("documents/Doc.json", json.dumps(sample()))
    started = time.monotonic()
    result = data_archive.import_zip(conn, b, path)
    assert time.monotonic() - started < 2.0
    assert result["warnings"] == [{"code": "label_groups_skipped", "name": str(50000 - 39)}]
    assert len(label_groups.list_groups(conn, b)) == label_groups.MAX_GROUPS


def test_duplicate_and_versions_keep_the_labels(conn):
    pid = profiles.create(conn, "A")["id"]
    doc = labelled("gres", "gtools")
    made = documents.create(conn, pid, "resume", "CV", "en", sample())
    documents.save(conn, pid, made["id"], doc, "classic")
    copy = documents.duplicate(conn, pid, made["id"], "Copy")
    assert documents.get(conn, pid, copy["id"])["content"]["labels"] == doc["labels"]
    version = documents.versions(conn, pid, made["id"])[0]
    assert documents.version_get(conn, pid, made["id"], version["id"])["content"]["labels"] == doc["labels"]
