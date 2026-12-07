from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple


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

TASKS: Dict[str, AITask] = {_PING.name: _PING}


def get(name: str) -> AITask:
    return TASKS[name]
