"""Move a résumé or a cover letter between a content JSON file and the app's database.

    python -m tailored.doc_io import --profile <name or id> --title <t> [--template classic]
                                     [--photo <image>] <file.json>
    python -m tailored.doc_io export --profile <name or id> --document <id> <out.json>

A file whose "kind" is "letter" is imported as a cover letter (letter_content.py), any other
as a résumé; --photo is for a résumé only. Export writes either kind as it is stored.
The database is the app's own (``TAILORED_DATA_DIR`` is honoured). Nothing here touches the
network. Any problem prints one plain message to stderr and exits with status 1.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, NoReturn, Optional, Sequence

from . import content as content_model
from . import activity, db, doc_export, documents, paths, profiles
from .content import ContentError
from .documents import DocumentError
from .profiles import ProfileError

# The app shows only PNG and JPEG photos of 2 MB or less (doc_export.photo_data_url): refuse
# anything else here rather than import a photo that would never show.
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png")
MAX_PHOTO_BYTES = doc_export.MAX_PHOTO_BYTES
NOT_AN_IMAGE = "The photo must be a PNG or JPEG image"


class CliError(Exception):
    """A problem to report in plain words."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise CliError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m tailored.doc_io", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    sub.required = True
    imp = sub.add_parser("import", help="create a document from a content JSON file")
    imp.add_argument("--profile", required=True, help="profile id, or its exact name")
    imp.add_argument("--title", required=True)
    imp.add_argument("--template", default="classic")
    imp.add_argument("--photo", help="an image to copy into the profile's photos folder")
    imp.add_argument("file", help="the content JSON file")
    exp = sub.add_parser("export", help="write a document's content to a JSON file")
    exp.add_argument("--profile", required=True, help="profile id, or its exact name")
    exp.add_argument("--document", required=True, help="document id")
    exp.add_argument("file", help="where to write the JSON")
    return parser


def resolve_profile(conn: sqlite3.Connection, reference: str) -> Dict[str, Any]:
    """The profile with this exact id, else the one with this exact name (any letter case)."""
    everyone = profiles.list_all(conn)
    by_id = [p for p in everyone if p["id"] == reference]
    if by_id:
        return by_id[0]
    wanted = reference.casefold()
    by_name = [p for p in everyone if str(p["name"]).casefold() == wanted]
    if not by_name:
        raise CliError("No profile has the id or name %r" % reference)
    if len(by_name) > 1:
        raise CliError(
            "More than one profile is named %r: use the profile id instead" % reference
        )
    return by_name[0]


def _read_json(path: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CliError("Cannot read %s: %s" % (path, exc.strerror or exc))
    except UnicodeDecodeError:
        raise CliError("%s is not UTF-8 text" % path)
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:  # RecursionError: nested too deeply
        raise CliError("%s is not valid JSON: %s" % (path, exc))


def _check_photo(path: str) -> Path:
    source = Path(path)
    if source.suffix.lower() not in PHOTO_SUFFIXES:
        raise CliError(NOT_AN_IMAGE)
    try:
        size = source.stat().st_size if source.is_file() else -1
        with open(str(source), "rb") as fh:
            head = fh.read(16)
    except OSError:
        size = -1
    if size < 0:
        raise CliError("Cannot read the photo %s" % path)
    if size > MAX_PHOTO_BYTES:
        raise CliError("The photo is larger than %d MB" % (MAX_PHOTO_BYTES // (1024 * 1024)))
    if not any(head.startswith(magic) for magic, _ in doc_export.PHOTO_TYPES):
        raise CliError(NOT_AN_IMAGE)
    return source


def _kind_of(value: Any) -> str:
    """The kind a content file holds: "letter" when it says so, else "resume"."""
    return "letter" if isinstance(value, dict) and value.get("kind") == "letter" else "resume"


def _import(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    profile = resolve_profile(conn, args.profile)
    value = _read_json(args.file)
    kind = _kind_of(value)
    if kind == "letter" and args.photo:
        raise CliError("A cover letter has no photo: leave out --photo")
    fixed, notes = content_model.repair_kind(value, kind)
    photo = _check_photo(args.photo) if args.photo else None
    copied: Optional[Path] = None
    try:
        if photo is not None:
            name = "photo-%s%s" % (uuid.uuid4().hex[:8], photo.suffix.lower())
            copied = paths.profile_photos_dir(str(profile["id"])) / name
            shutil.copyfile(str(photo), str(copied))
            fixed["header"]["photo"] = name
        created = documents.create(
            conn, str(profile["id"]), kind, args.title, fixed["language"], fixed,
            template=args.template,
        )
    except BaseException:
        if copied is not None:
            copied.unlink(missing_ok=True)  # only the file this run made
        raise
    # Your Data's App log shows it like a document made in the app.
    activity.log(conn, str(profile["id"]), "document_created", created["id"], {"title": created["title"]})
    if notes:
        print("Repaired the content: %s." % "; ".join(notes))
    word = "cover letter" if kind == "letter" else "document"
    print("Created %s %s (%s) in profile %s." % (word, created["id"], created["title"], profile["name"]))


def _export(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    profile = resolve_profile(conn, args.profile)
    document = documents.get(conn, str(profile["id"]), args.document)
    text = json.dumps(document["content"], ensure_ascii=False, indent=2) + "\n"
    try:
        Path(args.file).write_text(text, encoding="utf-8")
    except OSError as exc:
        raise CliError("Cannot write %s: %s" % (args.file, exc.strerror or exc))
    print("Wrote %s." % args.file)


def main(argv: Optional[Sequence[str]] = None) -> int:
    conn: Optional[sqlite3.Connection] = None
    try:
        args = _parser().parse_args(list(argv) if argv is not None else None)
        conn = db.open_db()
        if args.command == "import":
            _import(conn, args)
        else:
            _export(conn, args)
        return 0
    except (CliError, DocumentError, ProfileError, ContentError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
