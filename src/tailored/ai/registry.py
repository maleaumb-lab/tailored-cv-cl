from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple

from .. import label_suggest, notes, tailoring


@dataclass(frozen=True)
class AITask:
    name: str
    instructions: str
    schema: dict
    untrusted_fields: Tuple[str, ...] = ()
    sent_labels: Dict[str, str] = field(default_factory=dict)


_PING = AITask(
    name="ping",
    instructions=(
        "You are checking that the connection works. Reply with a short, friendly "
        "greeting in the language given by the 'language' field (en or fr). "
        "Set ok to true, set assistant to your own name, and put the greeting in "
        "greeting. The note is only context for the greeting."
    ),
    schema={
        "type": "object",
        "required": ["ok", "assistant", "greeting"],
        "additionalProperties": False,
        "properties": {
            "ok": {"type": "boolean"},
            "assistant": {"type": "string", "maxLength": 40},
            "greeting": {"type": "string", "maxLength": 200},
        },
    },
    untrusted_fields=("note",),
    sent_labels={
        "language": "ai.sent.language",
        "note": "ai.sent.note",
    },
)

# ---------- Your Data: cut the user's notes into pieces and give each a topic ----------

_TOPIC_HELP = (
    "identity = name, contact details, where the person lives; "
    "experience = jobs, internships, employers, what they did there; "
    "education = degrees, schools, courses, certificates; "
    "skills = skills, tools, software, methods; "
    "projects = things they built or ran outside a job description; "
    "achievements = results, figures, awards, promotions; "
    "languages = languages spoken and their level; "
    "interests = hobbies, sports, activities; "
    "motivations = values, what drives them, why they want a kind of work; "
    "stories = anecdotes and hooks to open a letter; "
    "preferences = wanted job, salary, place, remote work, contract, start date; "
    "other = anything else."
)

_LABEL_NOTES = AITask(
    name="label_notes",
    instructions=(
        "The text in the data block was written by the user about their own life and career. "
        "Cut it into pieces, one idea per piece, and give each piece exactly one topic. "
        "Copy every piece exactly as the user wrote it: do not rewrite, correct, translate, "
        "shorten, summarise, reorder words or add anything. Changing spaces and line breaks is "
        "the only change allowed. Put every part of the text in a piece, in the order of the "
        "text. Topics: " + _TOPIC_HELP + " The language field is the user's interface language."
    ),
    schema={
        "type": "object",
        "required": ["pieces"],
        "additionalProperties": False,
        "properties": {
            "pieces": {
                "type": "array",
                "maxItems": notes.MAX_PIECES,
                "items": {
                    "type": "object",
                    "required": ["topic", "text"],
                    "additionalProperties": False,
                    "properties": {
                        "topic": {"type": "string", "enum": list(notes.TOPIC_KEYS)},
                        "text": {"type": "string", "maxLength": notes.MAX_PIECE},
                    },
                },
            }
        },
    },
    untrusted_fields=("text",),
    sent_labels={
        "language": "ai.sent.language",
        "text": "ai.sent.notes_text",
    },
)

# ---------- Tailor a résumé to a job ad (the instructions and their version live in tailoring.py) ----------

_TAILOR_RESUME = AITask(
    name=tailoring.TASK,
    instructions=tailoring.INSTRUCTIONS,
    schema=tailoring.ANSWER_SCHEMA,
    untrusted_fields=tailoring.UNTRUSTED_FIELDS,
    sent_labels=dict(tailoring.SENT_LABELS),
)

# ---------- Keyword labels: suggest labels for the open document (label_suggest.py) ----------

_SUGGEST_LABELS = AITask(
    name=label_suggest.TASK,
    instructions=label_suggest.INSTRUCTIONS,
    schema=label_suggest.ANSWER_SCHEMA,
    untrusted_fields=label_suggest.UNTRUSTED_FIELDS,
    sent_labels=dict(label_suggest.SENT_LABELS),
)

TASKS: Dict[str, AITask] = {
    _PING.name: _PING,
    _LABEL_NOTES.name: _LABEL_NOTES,
    _TAILOR_RESUME.name: _TAILOR_RESUME,
    _SUGGEST_LABELS.name: _SUGGEST_LABELS,
}

# ---------- Import a file: sort its lines into a document (and recreate its layout) ----------
# (the instructions and schemas live in import_ai.py)

from .. import import_ai  # noqa: E402

TASKS[import_ai.TASK] = AITask(
    name=import_ai.TASK,
    instructions=import_ai.INSTRUCTIONS,
    schema=import_ai.ANSWER_SCHEMA,
    untrusted_fields=import_ai.UNTRUSTED_FIELDS,
    sent_labels=dict(import_ai.SENT_LABELS),
)
TASKS[import_ai.LAYOUT_TASK] = AITask(
    name=import_ai.LAYOUT_TASK,
    instructions=import_ai.LAYOUT_INSTRUCTIONS,
    schema=import_ai.LAYOUT_SCHEMA,
    untrusted_fields=import_ai.UNTRUSTED_FIELDS,
    sent_labels=dict(import_ai.SENT_LABELS),
)


def get(name: str) -> AITask:
    return TASKS[name]
