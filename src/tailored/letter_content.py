"""The cover letter content model: a blank letter, validation and repair.

A letter is plain JSON with fixed blocks (sender, recipient, place and date, subject,
greeting, closing, signature) and a list of paragraphs; lists carry stable ids. Text is plain
text with the same inline markers as a résumé (``**bold**``, ``*italic*``, ``[label](url)``),
used in the paragraphs. ``validate`` says what is wrong with a value; ``repair`` turns old or
damaged content into valid content and never raises on a value that is an object with a list
of paragraphs.

    {"schema": 1, "kind": "letter", "language": "en" | "fr",
     "sender": {"name", "title", "contacts": [résumé contact items]},
     "recipient": {"lines": [{"id", "text"}]},
     "place_date": str, "subject": str, "greeting": str,
     "paragraphs": [{"id", "text", "hidden"}],          # 1 to 12
     "closing": str, "signature": {"name": str},
     "hidden_blocks": ["recipient", "subject"],          # optional: blocks left off the page
     "style": {"fonts": {...}},                          # optional: content.py's typography
     "labels": [...]}                                    # optional: keyword labels (labels.py)

The résumé model (content.py) is untouched by this module; content.validate_kind and
content.repair_kind choose between the two.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import content as base
from .content import ContentError

KIND = "letter"
SCHEMA = base.SCHEMA
LANGUAGES = base.LANGUAGES

MIN_PARAGRAPHS = 1
MAX_PARAGRAPHS = 12
MAX_RECIPIENT_LINES = 8
MAX_TEXT = base.MAX_TEXT  # a paragraph
MAX_TITLE = base.MAX_TITLE  # every other text

TOP_KEYS = (
    "schema", "kind", "language", "sender", "recipient", "place_date", "subject", "greeting",
    "paragraphs", "closing", "signature", "hidden_blocks", "style", "labels",
)
SENDER_KEYS = ("name", "title", "contacts")
RECIPIENT_KEYS = ("lines",)
LINE_KEYS = ("id", "text")
PARAGRAPH_KEYS = ("id", "text", "hidden")
SIGNATURE_KEYS = ("name",)
TEXT_FIELDS = ("place_date", "subject", "greeting", "closing")
# Blocks the user may leave off the page (the structure panel's show and hide).
HIDEABLE = ("recipient", "subject")

# Typography parts of a letter -> (smallest, largest) size in points, in steps of 0.5. The
# same parts and ranges are in ui/js/doc/typography.js (LETTER_PARTS); tests compare them.
FONT_PARTS = {
    "name": (16, 36),
    "sender_title": (8, 14),  # the line under the name
    "sender_contacts": (7, 11),
    "recipient": (8, 12),
    "date": (8, 12),
    "subject": (9, 14),
    "body": (9, 13),
    "closing": (9, 13),
    "signature": (9, 18),
}

OLD_SENDER_PART = "sender"  # one part for both lines, before they were split


def _split_old_sender_part(style: Any) -> Any:
    """A style saved when one "sender" part set the title line and the contacts together: its
    setting goes to both new parts (unless they hold a usable setting of their own), and repair
    drops what does not fit."""
    if not isinstance(style, dict) or not isinstance(style.get("fonts"), dict):
        return style
    fonts = dict(style["fonts"])
    if OLD_SENDER_PART not in fonts:
        return style
    old = fonts.pop(OLD_SENDER_PART)
    if isinstance(old, dict):
        for part in ("sender_title", "sender_contacts"):
            if not _usable_font(part, fonts.get(part)):
                fonts[part] = dict(old)
    out = dict(style)
    out["fonts"] = fonts
    return out


def _usable_font(part: str, setting: Any) -> bool:
    """Whether a part's setting keeps at least one field once repair drops the unusable ones."""
    if not isinstance(setting, dict):
        return False
    bad = {key for key, _ in base._font_problems(part, setting, FONT_PARTS)}
    return any(key not in bad for key in setting)


STARTER_PATH = Path(__file__).resolve().parent / "ui" / "fixtures" / "letter_starter.json"


# ---------------------------------------------------------------------------
# A new letter


def _starter(language: str) -> Dict[str, Any]:
    texts = json.loads(STARTER_PATH.read_text(encoding="utf-8"))
    return texts[language]


def new_letter(language: str, sender: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A letter with placeholder wording in ``language``. ``sender`` (name, title, contacts)
    is copied in when given (from a résumé header); its contacts get fresh ids."""
    if language not in LANGUAGES:
        raise ContentError("language must be one of: %s" % ", ".join(LANGUAGES))
    words = _starter(language)
    out_sender: Dict[str, Any] = {"name": "", "title": "", "contacts": []}
    if sender:
        out_sender["name"] = str(sender.get("name") or "")[:MAX_TITLE]
        out_sender["title"] = str(sender.get("title") or "")[:MAX_TITLE]
        for contact in (sender.get("contacts") or [])[: base.MAX_CONTACTS]:
            out_sender["contacts"].append(
                {
                    "id": base.new_id(),
                    "type": contact.get("type") if contact.get("type") in base.CONTACT_TYPES else "other",
                    "label": str(contact.get("label") or "")[:MAX_TITLE],
                    "url": str(contact.get("url") or "")[:MAX_TEXT],
                }
            )
    return {
        "schema": SCHEMA,
        "kind": KIND,
        "language": language,
        "sender": out_sender,
        "recipient": {"lines": [{"id": base.new_id(), "text": line} for line in words["recipient"]]},
        "place_date": words["place_date"],
        "subject": words["subject"],
        "greeting": words["greeting"],
        "paragraphs": [{"id": base.new_id(), "text": text, "hidden": False} for text in words["paragraphs"]],
        "closing": words["closing"],
        "signature": {"name": out_sender["name"]},
    }


# ---------------------------------------------------------------------------
# validate


def validate(value: Any) -> List[str]:
    """Readable problems with ``value``, each starting with the path; empty when valid."""
    check = base._Check()
    if not check.obj("content", value):
        return check.errors
    check.unknown("content", value, TOP_KEYS)
    if "schema" not in value:
        check.add("schema", "missing")
    elif type(value["schema"]) is not int or value["schema"] != SCHEMA:
        check.add("schema", "must be %d" % SCHEMA)
    if value.get("kind", None) != KIND:
        check.add("kind", "must be %r" % KIND)
    if value.get("language", None) not in LANGUAGES:
        check.add("language", "must be one of: %s" % ", ".join(LANGUAGES))
    _check_sender(check, value)
    _check_recipient(check, value)
    for key in TEXT_FIELDS:
        check.text("", value, key, MAX_TITLE)
    paragraphs = check.items("", value, "paragraphs", MAX_PARAGRAPHS)
    if paragraphs is not None and len(paragraphs) < MIN_PARAGRAPHS:
        check.add("paragraphs", "must have at least %d item" % MIN_PARAGRAPHS)
    for i, paragraph in enumerate(paragraphs or []):
        path = base._join("paragraphs", i)
        if not check.obj(path, paragraph):
            continue
        check.unknown(path, paragraph, PARAGRAPH_KEYS)
        check.ident(path, paragraph)
        check.text(path, paragraph, "text", MAX_TEXT)
        check.flag(path, paragraph, "hidden")
    if "signature" not in value:
        check.add("signature", "missing")
    elif check.obj("signature", value["signature"]):
        check.unknown("signature", value["signature"], SIGNATURE_KEYS)
        check.text("signature", value["signature"], "name", MAX_TITLE)
    if "hidden_blocks" in value:
        hidden = value["hidden_blocks"]
        if not isinstance(hidden, list):
            check.add("hidden_blocks", "must be a list")
        else:
            for i, key in enumerate(hidden):
                if key not in HIDEABLE:
                    check.add(base._join("hidden_blocks", i), "must be one of: %s" % ", ".join(HIDEABLE))
            if len(set(k for k in hidden if isinstance(k, str))) != len(hidden):
                check.add("hidden_blocks", "must not repeat a block")
    if "style" in value:
        base._check_style(check, value["style"], FONT_PARTS)
    if "labels" in value:
        base.labels_model.check(check.add, value["labels"], value, KIND)
    return check.errors


def _check_sender(check: base._Check, value: Dict[str, Any]) -> None:
    if "sender" not in value:
        check.add("sender", "missing")
        return
    sender = value["sender"]
    if not check.obj("sender", sender):
        return
    check.unknown("sender", sender, SENDER_KEYS)
    check.text("sender", sender, "name", MAX_TITLE)
    check.text("sender", sender, "title", MAX_TITLE)
    contacts = check.items("sender", sender, "contacts", base.MAX_CONTACTS)
    for i, contact in enumerate(contacts or []):
        path = base._join("sender.contacts", i)
        if not check.obj(path, contact):
            continue
        check.unknown(path, contact, base.CONTACT_KEYS)
        check.ident(path, contact)
        if contact.get("type", None) not in base.CONTACT_TYPES:
            check.add(base._join(path, "type"), "must be one of: %s" % ", ".join(base.CONTACT_TYPES))
        check.text(path, contact, "label", MAX_TITLE)
        check.text(path, contact, "url", MAX_TEXT)


def _check_recipient(check: base._Check, value: Dict[str, Any]) -> None:
    if "recipient" not in value:
        check.add("recipient", "missing")
        return
    recipient = value["recipient"]
    if not check.obj("recipient", recipient):
        return
    check.unknown("recipient", recipient, RECIPIENT_KEYS)
    lines = check.items("recipient", recipient, "lines", MAX_RECIPIENT_LINES)
    for i, line in enumerate(lines or []):
        path = base._join("recipient.lines", i)
        if not check.obj(path, line):
            continue
        check.unknown(path, line, LINE_KEYS)
        check.ident(path, line)
        check.text(path, line, "text", MAX_TITLE)


# ---------------------------------------------------------------------------
# repair


def repair(value: Any) -> Tuple[Dict[str, Any], List[str]]:
    """Return ``(content, notes)``: a valid letter built from ``value``, and what was changed.

    Raises ``ContentError`` only when ``value`` is not an object or has no ``paragraphs`` list.
    """
    if not isinstance(value, dict):
        raise ContentError("The content is not an object")
    if not isinstance(value.get("paragraphs"), list):
        raise ContentError("The content has no list of paragraphs")
    fx = base._Fixer()
    fx.unknown(value, TOP_KEYS)
    if value.get("schema") != SCHEMA or type(value.get("schema")) is not int:
        fx.notes.add("defaulted")
    if value.get("kind") != KIND:
        fx.notes.add("defaulted")
    language = value.get("language")
    if language not in LANGUAGES:
        fx.notes.add("defaulted")
        language = "en"
    out: Dict[str, Any] = {
        "schema": SCHEMA,
        "kind": KIND,
        "language": language,
        "sender": _fix_sender(fx, value.get("sender")),
        "recipient": _fix_recipient(fx, value.get("recipient")),
    }
    for key in TEXT_FIELDS:
        out[key] = fx.text(value, key, MAX_TITLE)
    paragraphs = []
    for raw in fx.items(value, "paragraphs", MAX_PARAGRAPHS):
        if isinstance(raw, str):  # a bare string is a paragraph without an id
            raw = {"text": raw}
        if not isinstance(raw, dict):
            fx.notes.add("unusable")
            continue
        fx.unknown(raw, PARAGRAPH_KEYS)
        hidden = raw.get("hidden", False)
        if not isinstance(hidden, bool):
            fx.notes.add("defaulted")
            hidden = False
        paragraphs.append({"id": fx.ident(raw.get("id")), "text": fx.text(raw, "text", MAX_TEXT), "hidden": hidden})
    if len(paragraphs) < MIN_PARAGRAPHS:
        fx.notes.add("defaulted")
        paragraphs.append({"id": fx.ident(None), "text": "", "hidden": False})
    out["paragraphs"] = paragraphs
    out["closing"] = out.pop("closing")  # keep the reading order of the keys
    signature = value.get("signature")
    if not isinstance(signature, dict):
        fx.notes.add("defaulted")
        signature = {}
    fx.unknown(signature, SIGNATURE_KEYS)
    out["signature"] = {"name": fx.text(signature, "name", MAX_TITLE)}
    if "hidden_blocks" in value:
        raw_hidden = value["hidden_blocks"]
        hidden_blocks: List[str] = []
        if not isinstance(raw_hidden, list):
            fx.notes.add("defaulted")
            raw_hidden = []
        for key in raw_hidden:
            if key in HIDEABLE and key not in hidden_blocks:
                hidden_blocks.append(key)
            else:
                fx.notes.add("unusable")
        out["hidden_blocks"] = hidden_blocks
    if "style" in value:
        style = base._fix_style(fx, _split_old_sender_part(value["style"]), FONT_PARTS)
        if style is not None:
            out["style"] = style
    base.fix_labels(fx, value, out, KIND)
    return out, fx.notes.lines()


def _fix_sender(fx: base._Fixer, raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        fx.notes.add("defaulted")
        raw = {}
    fx.unknown(raw, SENDER_KEYS)
    sender: Dict[str, Any] = {
        "name": fx.text(raw, "name", MAX_TITLE),
        "title": fx.text(raw, "title", MAX_TITLE),
    }
    sender["contacts"] = base._fix_contacts(fx, raw)
    return sender


def _fix_recipient(fx: base._Fixer, raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        fx.notes.add("defaulted")
        raw = {}
    fx.unknown(raw, RECIPIENT_KEYS)
    lines = []
    for item in fx.items(raw, "lines", MAX_RECIPIENT_LINES):
        if isinstance(item, str):  # a bare string is a line without an id
            item = {"text": item}
        if not isinstance(item, dict):
            fx.notes.add("unusable")
            continue
        fx.unknown(item, LINE_KEYS)
        lines.append({"id": fx.ident(item.get("id")), "text": fx.text(item, "text", MAX_TITLE)})
    return {"lines": lines}
