"""Suggest labels: the AI proposes keyword labels for the open document with the profile's
groups. Nothing here touches a document: the editor shows the checked suggestions as pending
marks and stores only those the user accepts.

1. ``build_request`` lists the document's labelable fields (labels.py), with every contact
   detail withheld behind the tailoring placeholders ([EMAIL], [PHONE], [LINK 1]...), and the
   group names. Both are untrusted text (data tags).
2. The answer is ``{"labels": [{"path", "text", "group"}]}`` (schema-checked by the AI layer).
3. ``check_answer`` keeps an item only when its path is a labelable field of the document, its
   group is one of the profile's (by name, ignoring case), and its text (placeholders put back)
   occurs verbatim in that field, where no label (existing or accepted just before) already
   sits. Each kept item gets offsets in the field (UTF-16, as the editor counts).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import labels as labels_model
from . import tailoring

TASK = "suggest_labels"
MAX_SUGGESTIONS = 80

INSTRUCTIONS = """The person labels the words and phrases of their own résumé or cover letter with their own groups, to see what the document stresses. "fields" is the document's text fields (compact JSON, each with its "path" and "text"); "groups" is the person's group names. Propose labels for the points that clearly belong to a group.

Rules:
1. Copy each label's text EXACTLY as it is written in that field's text, character for character (markers such as ** included when they are inside the phrase). Never rewrite, translate or shorten words inside it.
2. A label is a short phrase: a skill, a tool, a result, a language, a responsibility (1 to 8 words).
3. Use only the paths of "fields" and only the names of "groups", written as they are.
4. Never label a placeholder such as [EMAIL], [PHONE] or [LINK 1].
5. At most one label per phrase; labels in one field must not overlap. Fewer good labels are better than many weak ones (at most 60).

Answer shape: {"labels": [{"path": "sections.s2.entries.e2.bullets.b1.text", "text": "export revenue", "group": "Results"}]}"""

ANSWER_SCHEMA = {
    "type": "object",
    "required": ["labels"],
    "additionalProperties": False,
    "properties": {
        "labels": {
            "type": "array",
            "maxItems": MAX_SUGGESTIONS,
            "items": {
                "type": "object",
                "required": ["path", "text", "group"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 200},
                    "text": {"type": "string", "maxLength": labels_model.MAX_LABEL_TEXT},
                    "group": {"type": "string", "maxLength": 40},
                },
            },
        }
    },
}

UNTRUSTED_FIELDS = ("fields", "groups")
SENT_LABELS = {
    "language": "ai.sent.resume_language",
    "kind": "ai.sent.document_kind",
    "fields": "ai.sent.document_fields",
    "groups": "ai.sent.label_groups",
}


def _contacts(content: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    holder = content.get("sender" if kind == "letter" else "header")
    contacts = holder.get("contacts") if isinstance(holder, dict) else None
    return [c for c in contacts or [] if isinstance(c, dict)]


def build_request(
    content: Dict[str, Any], kind: str, group_names: Sequence[str]
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """(payload, mapping): the request with every contact detail withheld, and the
    placeholders to put back."""
    texts = labels_model.field_texts(content, kind)
    shim = {"header": {"contacts": _contacts(content, kind)}, "texts": list(texts.values())}
    taken = tailoring.placeholder_literals(list(texts.values()) + list(group_names))
    w = tailoring._Withholder.for_content(shim, taken)
    fields = [{"path": path, "text": w.apply(text)} for path, text in texts.items() if text.strip()]
    payload = {
        "language": content.get("language") if content.get("language") in ("en", "fr") else "en",
        "kind": kind,
        "fields": json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
        # a group name is the person's own text too: contact details in it are withheld
        "groups": json.dumps([w.apply(n) for n in group_names], ensure_ascii=False),
    }
    return payload, dict(w.mapping)


def _restore(text: str, mapping: Dict[str, str]) -> str:
    for placeholder in sorted(mapping, key=len, reverse=True):
        text = text.replace(placeholder, mapping[placeholder])
    return text


def check_answer(
    answer: Any,
    content: Dict[str, Any],
    kind: str,
    groups: Sequence[Dict[str, Any]],
    mapping: Dict[str, str],
) -> Dict[str, Any]:
    """{"suggestions": [{path, start, end, text, group_id}], "dropped": n}: what can be shown
    as pending labels, and how many items of the answer could not be used."""
    items = answer.get("labels") if isinstance(answer, dict) else None
    items = items if isinstance(items, list) else []
    texts = labels_model.field_texts(content, kind)
    by_name = {" ".join(str(g["name"]).split()).casefold(): g["id"] for g in groups}
    taken: Dict[str, List[Tuple[int, int]]] = {}
    for label in content.get("labels") or []:
        if isinstance(label, dict) and type(label.get("start")) is int and type(label.get("end")) is int:
            taken.setdefault(str(label.get("path")), []).append((label["start"], label["end"]))
    out: List[Dict[str, Any]] = []
    dropped = 0
    for item in items[:MAX_SUGGESTIONS]:
        found = _place(item, texts, by_name, taken, mapping)
        if found is None:
            dropped += 1
            continue
        taken.setdefault(found["path"], []).append((found["start"], found["end"]))
        out.append(found)
    return {"suggestions": out, "dropped": dropped + max(0, len(items) - MAX_SUGGESTIONS)}


def _place(
    item: Any,
    texts: Dict[str, str],
    by_name: Dict[str, str],
    taken: Dict[str, List[Tuple[int, int]]],
    mapping: Dict[str, str],
) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    path, text, group = item.get("path"), item.get("text"), item.get("group")
    if not isinstance(path, str) or path not in texts or not isinstance(text, str) or not isinstance(group, str):
        return None
    group_id = by_name.get(" ".join(_restore(group, mapping).split()).casefold())
    if group_id is None:
        return None
    wanted = _restore(text, mapping)
    if not wanted.strip() or any(p in wanted for p in mapping):
        return None
    field16 = labels_model.u16(texts[path])
    wanted16 = labels_model.u16(wanted)
    shown = labels_model.shown_positions(path, field16)
    busy = taken.get(path, [])
    at = field16.find(wanted16)
    while at >= 0:
        span = labels_model.snap(field16, at, at + len(wanted16), shown)
        if span is not None and not any(s < span[1] and span[0] < e for s, e in busy):
            start, end = span
            copied = labels_model.from_u16(field16[start:end])
            if copied is not None and end - start <= labels_model.MAX_LABEL_TEXT:
                return {"path": path, "start": start, "end": end, "text": copied, "group_id": group_id}
        at = field16.find(wanted16, at + 1)
    return None
