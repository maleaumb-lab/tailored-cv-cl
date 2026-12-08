"""Write a cover letter for a job ad: what is sent, how the letter part of an answer is read,
the letter's truth check, and the letter document it makes.

The records (start, prepare, complete) stay in tailoring.py: a tailoring asks for a résumé, a
letter or both (``CHOICES``), and this module is its letter part.

- The request. "Both" is the résumé request of tailoring.py exactly, plus the letter's fields;
  "Cover letter" sends the résumé as the source of the facts and asks for no résumé. The hook
  and the ticked voice examples go through the same withholder as the résumé (the sender
  contacts of the user's letters are withheld too). Nothing of an unticked letter is sent; of
  the base letter only its layout and sender are used, by the app, and never sent.
- The answer's "letter": {subject, greeting, paragraphs (2 to 6), closing, recipient_lines}.
  ``read_letter`` checks it (types, sizes, no HTML), restores the placeholders and keeps only
  the recipient lines the job ad holds. Sender, place, date and signature are the app's.
- ``letter_checks``: every number, year, name, degree, tool or language level of the letter
  must be in the user's material (the résumé, the ticked notes, the typed fields and the
  hook); the job ad counts only for what is said about the employer. A name of another
  employer taken from a voice example, and a sentence copied nearly whole from one, are facts
  to check of their own kinds. Nothing is removed, nothing blocks.
- ``build_letter``: the new letter content (it passes letter_content.validate).
"""
from __future__ import annotations

import copy
import difflib
import re
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import content as content_model
from . import letter_content
from . import truth_check
from .withholding import _PLACEHOLDER_LIKE, restore_contacts

# ---------------------------------------------------------------------------
# Choices and limits

CHOICES = ("resume", "letter", "both")
TASK_LETTER = "tailor_letter"
TASK_BOTH = "tailor_both"
# tailor-letter-1 / tailor-both-1: the first letter prompts. The résumé-only request keeps
# tailoring.PROMPT_VERSION (tailor-resume-3), unchanged.
PROMPT_VERSION_LETTER = "tailor-letter-1"
PROMPT_VERSION_BOTH = "tailor-both-1"

LENGTHS = {"short": 180, "standard": 280, "long": 380}  # words, the paragraphs together
DEFAULT_LENGTH = "standard"
MIN_PARAGRAPHS = 2
MAX_PARAGRAPHS = 6
MAX_RECIPIENT_LINES = 6
MAX_HOOK = 300
MAX_VOICE = 2
MAX_VOICE_CHARS = 3000  # characters of one voice example sent
LETTER_INPUT_KEYS = ("choice", "hook", "length", "letter_language", "base_letter_id", "voice_ids")
DEFAULT_TEMPLATE = "classic"

# The payload keys of each request, in the order they are sent.
RESUME_KEYS = ("language", "user_language", "job_ad", "resume", "notes", "emphasis", "angle", "user_notes", "stress")
LETTER_KEYS = (
    "user_language", "letter_language", "letter_length", "job_ad", "company", "role", "resume", "notes",
    "emphasis", "angle", "user_notes", "stress", "hook", "voice_examples",
)
BOTH_KEYS = RESUME_KEYS + tuple(k for k in LETTER_KEYS if k not in RESUME_KEYS)

# ---------------------------------------------------------------------------
# The instructions (the résumé's are tailoring.INSTRUCTIONS, used as they are for "Both")

LETTER_PART = """The cover letter ("letter"): a new letter from this person for this job.

Hard rules for the letter (a letter that breaks one cannot be used):
L1. Facts about the person (employers, schools, job titles, dates, numbers, tools, skills, languages and levels, degrees, certificates) come only from "resume", "notes", "hook", "emphasis", "angle" and "user_notes". Keep every figure exactly as written. A requirement of the ad that the material does not show is a gap: never write it as something the person has or did.
L2. Facts about the employer (its name, products, markets, figures) come only from "job_ad", "company" and "role".
L3. "voice_examples" are the person's earlier letters to other employers. Take only their tone, rhythm and formality. Never reuse their sentences, their facts or the names of the employers they were written to.
L4. Write in the language given by "letter_language". The paragraphs together run to about "letter_length", in 3 to 5 paragraphs (at least 2, at most 6). Plain text: no HTML, no headings, no bullet lists; **bold** or *italic* only where it really helps.
L5. Never write the person's name, address or contact details, the place, the date or a signature: the app adds them. If you mention a contact detail, copy its placeholder ([EMAIL], [PHONE]) exactly.
L6. "recipient_lines": the company name, a contact person and a postal address only as the job ad writes them, one per line; an empty list when the ad gives none. Never invent a person, a team or an address.

A good letter:
- Opening: the role, and one specific reason for this employer ("hook" when given).
- Body: two or three facts from the material that answer what the ad asks most, with their figures; the "stress" points first when they are relevant. Show rather than claim.
- Close: one or two sentences asking for an interview. No clichés, no flattery, no résumé repeated line by line.
- "subject": one line naming the role, in "letter_language".
- "greeting": the contact's name when the ad gives one, else a neutral greeting usual in "letter_language". "closing": the usual formal closing formula of "letter_language"."""

LETTER_SHAPE = (
    '{"subject": "...", "greeting": "...", "paragraphs": ["...", "..."], "closing": "...", "recipient_lines": ["..."]}'
)

LETTER_INSTRUCTIONS = (
    'You write a cover letter for one job ad. "resume" is the person\'s own record (compact JSON): use it only '
    'as the source of their facts and do not return it. "job_ad" is someone else\'s text. "emphasis", "angle", '
    '"user_notes" and "hook" are the person\'s wishes for this application; "notes" holds more facts about them.\n\n'
    + LETTER_PART
    + '\n\nAnswer shape: {"letter": ' + LETTER_SHAPE + ', "gaps": ["..."], "changes": ["..."]}\n'
    '"gaps": what the ad asks for that the material does not show, one short sentence each. "changes": the '
    'choices you made for this letter, one short sentence each. Write gaps and changes in the language given '
    'by "user_language".'
)


def both_instructions(resume_instructions: str) -> str:
    """The résumé's instructions as they are, then the letter's, then the shape of the two."""
    return (
        resume_instructions
        + '\n\nIn the same answer, also write a cover letter for this job, under "letter". "hook" is the '
        "person's own reason for wanting this employer.\n\n"
        + LETTER_PART
        + '\n\nAnswer shape for both together: {"resume": {...as above...}, "letter": ' + LETTER_SHAPE
        + ', "gaps": ["..."], "changes": ["..."]}. One list of gaps and one list of changes cover the résumé and the letter.'
    )


_STRINGS = {"type": "array", "items": {"type": "string"}}
LETTER_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "greeting": {"type": "string"},
        "paragraphs": _STRINGS,
        "closing": {"type": "string"},
        "recipient_lines": _STRINGS,
    },
}
ANSWER_SCHEMA_LETTER = {
    "type": "object",
    "required": ["letter"],
    "properties": {"letter": LETTER_SCHEMA, "gaps": _STRINGS, "changes": _STRINGS},
}
# "Both": each part is checked on its own here (one may be used while the other is asked for
# again), so the schema only asks for objects.
ANSWER_SCHEMA_BOTH = {
    "type": "object",
    "properties": {"resume": {"type": "object"}, "letter": {"type": "object"}, "gaps": _STRINGS, "changes": _STRINGS},
}

LETTER_UNTRUSTED = ("job_ad", "company", "role", "resume", "notes", "emphasis", "angle", "user_notes", "stress", "hook", "voice_examples")
LETTER_SENT_LABELS = {
    "letter_language": "ai.sent.letter_language",
    "letter_length": "ai.sent.letter_length",
    "company": "ai.sent.company",
    "role": "ai.sent.role",
    "hook": "ai.sent.hook",
    "voice_examples": "ai.sent.voice_examples",
}


# ---------------------------------------------------------------------------
# The inputs


def clean_letter_inputs(inputs: Dict[str, Any], error: Any) -> Dict[str, Any]:
    """The letter's choices from the user's inputs (``error(code, message)`` makes the error
    to raise). ``choice`` "resume" (or none) gives {}: the résumé path stores what it always did."""
    choice = inputs.get("choice", "resume")
    if choice is None:
        choice = "resume"
    if choice not in CHOICES:
        raise error("bad_request", "Choose a résumé, a cover letter or both")
    if choice == "resume":
        return {}
    out: Dict[str, Any] = {"choice": choice}
    hook = inputs.get("hook")
    if hook is not None and not isinstance(hook, str):
        raise error("bad_request", "hook must be text")
    hook = " ".join((hook or "").split())
    if len(hook) > MAX_HOOK:
        raise error("too_long", "hook can be at most %d characters" % MAX_HOOK)
    out["hook"] = hook
    length = inputs.get("length") or DEFAULT_LENGTH
    if length not in LENGTHS:
        raise error("bad_request", "Unknown length of letter")
    out["length"] = length
    language = inputs.get("letter_language") or ""
    if language not in content_model.LANGUAGES and language != "":
        raise error("bad_request", "The letter is written in English or French")
    out["letter_language"] = language
    base = inputs.get("base_letter_id")
    if base is not None and not isinstance(base, str):
        raise error("bad_request", "base_letter_id must be a document id")
    out["base_letter_id"] = base or None
    voice = inputs.get("voice_ids", [])
    if voice is None:
        voice = []
    if not isinstance(voice, list) or not all(isinstance(v, str) for v in voice):
        raise error("bad_request", "voice_ids must be a list of document ids")
    if len(set(voice)) != len(voice) or len(voice) > MAX_VOICE:
        raise error("bad_request", "Choose at most %d different letters as examples" % MAX_VOICE)
    out["voice_ids"] = list(voice)
    return out


def parts_of(choice: str) -> Tuple[str, ...]:
    if choice == "letter":
        return ("letter",)
    if choice == "both":
        return ("resume", "letter")
    return ("resume",)


def task_for(parts: Sequence[str], resume_task: str) -> str:
    """The task that asks for these parts: both, the letter alone, or the résumé alone."""
    if "resume" in parts and "letter" in parts:
        return TASK_BOTH
    if "letter" in parts:
        return TASK_LETTER
    return resume_task


def keys_for(task: str) -> Tuple[str, ...]:
    if task == TASK_BOTH:
        return BOTH_KEYS
    if task == TASK_LETTER:
        return LETTER_KEYS
    return RESUME_KEYS


def payload_for(task: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """The part of a stored request a task sends (a "Both" request asking again for one part)."""
    return {k: payload[k] for k in keys_for(task) if k in payload}


# ---------------------------------------------------------------------------
# The request


def voice_text(letter: Dict[str, Any]) -> str:
    """What a voice example sends: its paragraphs as the page shows them, nothing else (no
    sender, recipient, subject, date or signature), cut at MAX_VOICE_CHARS."""
    texts = [p["text"].strip() for p in letter.get("paragraphs", []) if not p.get("hidden") and p.get("text", "").strip()]
    text = "\n\n".join(texts)
    if len(text) > MAX_VOICE_CHARS:
        text = text[:MAX_VOICE_CHARS].rsplit(" ", 1)[0] + " …"
    return text


def letter_contacts(letters: Sequence[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The sender contacts of the user's letters (withheld like the résumé's)."""
    out: List[Dict[str, Any]] = []
    for letter in letters:
        if isinstance(letter, dict):
            out.extend(c for c in letter.get("sender", {}).get("contacts", []) if isinstance(c, dict))
    return out


def letter_fields(
    w: Any,
    letter_language: str,
    length: str,
    ad: Dict[str, Any],
    hook: str,
    voice_texts: Sequence[str],
) -> Dict[str, Any]:
    """The letter's own fields of a request; ``w`` is the withholder of the résumé request, so
    the hook and the voice examples get the same placeholders."""
    out: Dict[str, Any] = {
        "letter_language": letter_language,
        "letter_length": "about %d words" % LENGTHS.get(length, LENGTHS[DEFAULT_LENGTH]),
    }
    for key in ("company", "role"):
        value = ad.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value.strip()
    if hook:
        out["hook"] = w.apply(hook)
    examples = [w.apply(text) for text in voice_texts if text.strip()]
    if examples:
        out["voice_examples"] = "\n\n".join(
            "Example %d:\n%s" % (i + 1, text) for i, text in enumerate(examples)
        )
    return out


def ordered(payload: Dict[str, Any], keys: Sequence[str]) -> Dict[str, Any]:
    return {k: payload[k] for k in keys if k in payload}


# ---------------------------------------------------------------------------
# Reading the letter part of an answer

_HTML_RE = re.compile(r"<\s*/?\s*[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?\s*>")
_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s")
_LIST_RE = re.compile(r"(?m)^\s*(?:[-•–]|\*(?!\*))\s+\S")
IGNORED_KEYS = ("sender", "name", "date", "place_date", "place", "signature", "contacts", "address")


def _err(path: str, message: str) -> str:
    return "%s: %s" % (path, message)


def _norm(text: str) -> str:
    """Words only, folded: "Calvane Pumps S.A., Building 4" -> "calvane pumps s a building 4"."""
    return " ".join(truth_check.WORD_RE.findall(truth_check.fold(truth_check.strip_markup(text))))


def found_in(phrase: str, text: str) -> bool:
    needle = _norm(phrase)
    return bool(needle) and re.search(r"(?<!\w)%s(?!\w)" % re.escape(needle), _norm(text)) is not None


def _text_problems(path: str, value: str) -> List[str]:
    out = []
    tag = _HTML_RE.search(value)
    if tag:
        out.append(_err(path, "HTML is not allowed (found %s); write plain text, with **bold** or *italic* at most" % tag.group(0)[:40]))
    if _HEADING_RE.search(value) or _LIST_RE.search(value):
        out.append(_err(path, "headings and bullet lists are not allowed in a letter; write paragraphs"))
    return out


def read_letter(
    raw: Any,
    mapping: Dict[str, str],
    literals: Sequence[str],
    ad_text: str,
    company: Optional[str],
    error: Any,
) -> Dict[str, Any]:
    """The letter part of an answer, checked and with its placeholders restored:
    {"subject", "greeting", "paragraphs": [{"id", "text"}], "closing", "recipient_lines": [str],
    "recipient_dropped": [{"text", "reason"}], "placeholders": [{"path", "text"}], "ignored": [key]}.
    Raises ``error("bad_answer", message, errors)`` with every problem found."""
    if raw is None:
        raise error("bad_answer", 'The answer has no "letter" object.', [_err("letter", "is required but missing")])
    if not isinstance(raw, dict):
        raise error("bad_answer", '"letter" is not an object.', [_err("letter", "expected an object")])
    errors: List[str] = []

    def text_field(key: str, required: bool) -> str:
        path = "letter.%s" % key
        value = raw.get(key)
        if value is None:
            if required:
                errors.append(_err(path, "is required but missing"))
            return ""
        if not isinstance(value, str):
            errors.append(_err(path, "expected a string"))
            return ""
        value = value.strip()
        if required and not value:
            errors.append(_err(path, "is empty"))
        if "\n" in value:
            value = " ".join(value.split())
        if len(value) > letter_content.MAX_TITLE:
            errors.append(_err(path, "too long (%d characters, at most %d)" % (len(value), letter_content.MAX_TITLE)))
        errors.extend(_text_problems(path, value))
        return value

    subject = text_field("subject", False)
    greeting = text_field("greeting", True)
    closing = text_field("closing", True)

    paragraphs: List[str] = []
    raw_paragraphs = raw.get("paragraphs")
    if raw_paragraphs is None:
        errors.append(_err("letter.paragraphs", "is required but missing"))
    elif not isinstance(raw_paragraphs, list):
        errors.append(_err("letter.paragraphs", "expected a list"))
    else:
        if not MIN_PARAGRAPHS <= len(raw_paragraphs) <= MAX_PARAGRAPHS:
            errors.append(_err(
                "letter.paragraphs",
                "needs %d to %d paragraphs (%d given)" % (MIN_PARAGRAPHS, MAX_PARAGRAPHS, len(raw_paragraphs)),
            ))
        for i, item in enumerate(raw_paragraphs[: MAX_PARAGRAPHS + 4]):
            path = "letter.paragraphs[%d]" % i
            if not isinstance(item, str):
                errors.append(_err(path, "expected a string"))
                continue
            text = re.sub(r"[ \t]+\n", "\n", item.strip())
            if not text:
                errors.append(_err(path, "is empty"))
            elif len(text) > letter_content.MAX_TEXT:
                errors.append(_err(path, "too long (%d characters, at most %d)" % (len(text), letter_content.MAX_TEXT)))
            errors.extend(_text_problems(path, text))
            paragraphs.append(text)

    lines: List[str] = []
    raw_lines = raw.get("recipient_lines", [])
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list):
        errors.append(_err("letter.recipient_lines", "expected a list"))
        raw_lines = []
    for i, item in enumerate(raw_lines):
        if not isinstance(item, str):
            errors.append(_err("letter.recipient_lines[%d]" % i, "expected a string"))
            continue
        line = " ".join(item.split())
        if line:
            lines.append(line[: letter_content.MAX_TITLE])
    if errors:
        raise error("bad_answer", "The letter cannot be used: " + "; ".join(errors[:5]), errors)

    out_paragraphs = [{"id": content_model.new_id(), "text": text} for text in paragraphs]
    fields = {"subject": subject, "greeting": greeting, "closing": closing}
    for p in out_paragraphs:
        fields["paragraphs.%s.text" % p["id"]] = p["text"]
    restored, altered = restore_contacts(fields, mapping, literals)
    placeholders = [{"path": a["path"], "text": a["text"]} for a in altered]

    kept_lines: List[str] = []
    dropped: List[Dict[str, str]] = []
    for line in lines:
        if any(p in line for p in mapping) or any(
            m.group(0).upper() not in {l.upper() for l in literals} for m in _PLACEHOLDER_LIKE.finditer(line)
        ):
            dropped.append({"text": line, "reason": "contact"})  # one of the user's own details
        elif len(kept_lines) >= MAX_RECIPIENT_LINES:
            dropped.append({"text": line, "reason": "too_many"})
        elif found_in(line, ad_text) or (company and _norm(line) == _norm(company)):
            kept_lines.append(line)
        else:
            dropped.append({"text": line, "reason": "not_in_ad"})
    return {
        "subject": restored["subject"],
        "greeting": restored["greeting"],
        "closing": restored["closing"],
        "paragraphs": [{"id": p["id"], "text": restored["paragraphs.%s.text" % p["id"]]} for p in out_paragraphs],
        "recipient_lines": kept_lines,
        "recipient_dropped": dropped,
        "placeholders": placeholders,
        "ignored": [k for k in IGNORED_KEYS if k in raw],
    }


# ---------------------------------------------------------------------------
# The letter document

_MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"),
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre"),
}


def today() -> date:
    """The day a letter is dated (the Mac's date; the user can edit it)."""
    return date.today()


def long_date(day: date, language: str) -> str:
    """8 December 2026 / 8 décembre 2026 (1er décembre 2026)."""
    if language == "fr":
        return "%s %s %d" % ("1er" if day.day == 1 else str(day.day), _MONTHS["fr"][day.month - 1], day.year)
    return "%d %s %d" % (day.day, _MONTHS["en"][day.month - 1], day.year)


def sender_city(sender: Dict[str, Any]) -> str:
    for contact in sender.get("contacts", []):
        if contact.get("type") == "city":
            label = str(contact.get("label") or "").strip()
            city = label.split(",")[0].strip()
            if city and not any(c.isdigit() for c in city):
                return city
            if city:  # "75011 Paris": the words without a digit
                words = [w for w in city.split() if not any(c.isdigit() for c in w)]
                return " ".join(words)
    return ""


def place_date(sender: Dict[str, Any], language: str, day: date) -> str:
    """"Lyon, 8 December 2026" / "Lyon, le 8 décembre 2026", from the sender's city (editable)."""
    city = sender_city(sender)
    when = long_date(day, language)
    if language == "fr":
        return "%s, le %s" % (city, when) if city else "Le %s" % when
    return "%s, %s" % (city, when) if city else when


def sender_for(base_letter: Optional[Dict[str, Any]], resume_header: Dict[str, Any], language: str) -> Dict[str, Any]:
    """The base letter's sender when there is one, else the résumé header's name, title and
    contacts (as "Use the header of one of my résumés" copies them)."""
    if base_letter is not None:
        return copy.deepcopy(base_letter["sender"])
    return letter_content.new_letter(language, resume_header)["sender"]


def build_letter(
    parts: Dict[str, Any],
    sender: Dict[str, Any],
    language: str,
    day: date,
    base_letter: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """(content, repair notes): a valid letter from the read answer and the app's own parts.
    The base letter gives its shown-or-hidden blocks and its typography (never its text)."""
    value: Dict[str, Any] = {
        "schema": letter_content.SCHEMA,
        "kind": letter_content.KIND,
        "language": language,
        "sender": copy.deepcopy(sender),
        "recipient": {"lines": [{"id": content_model.new_id(), "text": line} for line in parts["recipient_lines"]]},
        "place_date": place_date(sender, language, day),
        "subject": parts["subject"],
        "greeting": parts["greeting"],
        "paragraphs": [{"id": p["id"], "text": p["text"], "hidden": False} for p in parts["paragraphs"]],
        "closing": parts["closing"],
        "signature": {"name": sender.get("name", "")},
    }
    if base_letter is not None:
        hidden = [b for b in base_letter.get("hidden_blocks", []) if b in letter_content.HIDEABLE]
        if hidden:
            value["hidden_blocks"] = hidden
        if isinstance(base_letter.get("style"), dict):
            value["style"] = copy.deepcopy(base_letter["style"])
    return letter_content.repair(value)


def word_count(content: Dict[str, Any]) -> int:
    text = " ".join(p["text"] for p in content["paragraphs"] if not p.get("hidden"))
    return len(re.findall(r"[^\W_][\w'’-]*", truth_check.strip_markup(text)))


# ---------------------------------------------------------------------------
# The letter's truth check

# Words that start a sentence of a letter without naming anything ("Your", "Thank", "J'ai").
LETTER_OPENERS = frozenset({
    "you", "your", "yours", "we", "us", "thank", "thanks", "please", "dear", "should", "would", "could",
    "may", "might", "will", "can", "let", "being", "if", "because", "although", "though", "given", "here",
    "there", "what", "why", "how", "which", "who", "today", "currently", "recently", "finally", "last",
    "next", "besides", "moreover", "furthermore", "however", "indeed", "overall", "such", "sincerely",
    "regards", "kind", "best", "faithfully", "respectfully", "looking", "having", "write", "contact",
    "call", "reach", "feel", "join", "see", "find", "attached", "enclosed", "application", "subject", "re",
    "it", "do", "is", "are", "was", "this", "that", "with", "at", "in", "as", "for",
    "objet", "candidature", "écrivez", "ecrivez", "contactez", "n'hésitez", "vous", "voici", "ci",
    "je", "j", "nous", "vous", "votre", "vos", "il", "elle", "ils", "elles", "on", "merci", "bonjour",
    "cher", "chère", "chers", "enfin", "ainsi", "aujourd", "actuellement", "c", "cela", "ceci", "ici",
    "pourquoi", "comment", "lors", "parce", "si", "comme", "mais", "or", "donc", "car", "ensuite",
    "également", "egalement", "convaincu", "convaincue", "persuadé", "persuadée", "motivé", "motivée",
    "ravi", "ravie", "heureux", "heureuse", "veuillez", "cordialement", "n", "qu", "d", "l", "s",
})
# Capitalised words of greetings, closings and addresses that are no facts ("Hiring Team",
# "Madame, Monsieur").
GENERIC_WORDS = frozenset({
    "hiring", "team", "manager", "managers", "recruitment", "recruiting", "recruiter", "sir", "sirs", "madam",
    "madame", "monsieur", "messieurs", "mesdames", "mademoiselle", "dear", "cher", "chere", "human",
    "resources", "talent", "acquisition", "people", "ms", "mr", "mrs", "mme", "m", "mlle", "department",
    "service", "equipe", "responsable", "recrutement", "ressources", "humaines", "yours", "sincerely",
    "faithfully", "regards", "kind", "best", "cordialement", "to", "whom", "it", "concern", "hr", "rh",
    "directeur", "directrice", "direction", "application", "applications", "candidature", "position",
    "poste", "role", "job", "subject", "objet", "re", "dr", "prof", "i",
})
FIRST_PERSON = frozenset({
    "i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves",
    "je", "j", "m", "moi", "mon", "ma", "mes", "nous", "notre", "nos",
})
COPY_MIN_WORDS = 10
COPY_RATIO = 0.8
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text) if s and s.strip()]


def _words(text: str) -> List[str]:
    return truth_check.WORD_RE.findall(truth_check.fold(truth_check.strip_markup(text)))


def _generic(name: str) -> bool:
    words = _words(name)
    return bool(words) and all(w in GENERIC_WORDS for w in words)


def voice_profile(
    letters: Sequence[Dict[str, Any]], user_sources: Sequence[str], ad_text: str
) -> Dict[str, Any]:
    """What the new letter must not take from the voice examples: the names they hold that
    the user's material and this ad do not (the employers they were written to, their people,
    their products), and their sentences. ``letters``: {"content", "company"} of each one."""
    user = truth_check.Sources(user_sources)
    ad = truth_check.Sources([ad_text])
    found: Dict[str, str] = {}
    out_sentences: List[List[str]] = []
    for letter in letters:
        content = letter.get("content") or {}
        texts = [line.get("text", "") for line in content.get("recipient", {}).get("lines", [])]
        texts.append(content.get("subject", ""))
        texts += [p.get("text", "") for p in content.get("paragraphs", [])]
        candidates = [str(letter.get("company") or "")]
        for text in texts:
            for sentence in sentences(truth_check.strip_markup(text)):
                candidates.extend(truth_check.names(sentence, LETTER_OPENERS))
                words = _words(sentence)
                if len(words) >= COPY_MIN_WORDS:
                    out_sentences.append(words)
        for name in candidates:
            name = name.strip()
            if len(name) < 2 or _generic(name) or user.has_phrase(name) or ad.has_phrase(name):
                continue
            found.setdefault(_norm(name), name)
    return {"names": sorted(found.values()), "sentences": out_sentences}


def letter_fields_to_check(content: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(path, text) of what the AI wrote, with the editor's data-paths."""
    out = [("subject", content.get("subject", "")), ("greeting", content.get("greeting", ""))]
    out += [("paragraphs.%s.text" % p["id"], p["text"]) for p in content["paragraphs"] if not p.get("hidden")]
    out.append(("closing", content.get("closing", "")))
    return [(path, text) for path, text in out if text]


def _short(sentence: str, limit: int = 240) -> str:
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rsplit(" ", 1)[0] + "…"


def letter_checks(
    content: Dict[str, Any],
    user_sources: Sequence[str],
    ad_text: str,
    employer: Sequence[str],
    voice: Dict[str, Any],
) -> List[Dict[str, str]]:
    """Facts of the letter to check, each with its path, kind and the sentence it sits in.

    Kinds: those of the résumé check (number, year, name, fact, language) for what the user's
    material does not hold; "from_ad" for a fact only the job ad holds, written in a sentence
    about the person (with I, my, we, je, mon...); "other_letter" for a name taken from a voice
    example; "copied" for a sentence copied nearly whole from one. A fact the ad holds in a
    sentence about the employer (no first person), and the employer's name and the role from
    the ad, are fine. Generic words of a greeting ("Hiring Team", "Madame, Monsieur") are not
    facts. Never blocks; nothing is removed."""
    out: List[Dict[str, str]] = []
    seen = set()
    employer_keys = [_norm(e) for e in employer if e and _norm(e)]
    voice_names = [(n, _norm(n)) for n in voice.get("names", [])]
    voice_sentences = voice.get("sentences", [])

    def add(path: str, text: str, kind: str, sentence: str) -> None:
        key = (path, _norm(text) or text.casefold())
        if key in seen:
            return
        seen.add(key)
        out.append({"path": path, "text": text, "kind": kind, "snippet": _short(sentence)})

    user = truth_check.Sources(user_sources)
    ad = truth_check.Sources([ad_text] + list(employer))

    def cleaned(name: str) -> str:
        """A name without the titles and pronouns caught with it ("Mr Berg" -> "Berg",
        "Harbourline Logistics I" -> "Harbourline Logistics")."""
        tokens = name.split()
        while tokens and _generic(tokens[0]):
            tokens = tokens[1:]
        while tokens and _generic(tokens[-1]):
            tokens = tokens[:-1]
        return " ".join(tokens).strip(" ,.;:")

    for path, field in letter_fields_to_check(content):
        for sentence in sentences(field):
            plain = truth_check.strip_markup(sentence)
            items = truth_check.check_fields([(path, sentence, sentence)], user_sources, LETTER_OPENERS)
            in_ad = truth_check.check_fields([(path, sentence, sentence)], [ad_text] + list(employer), LETTER_OPENERS)
            not_in_ad = {(i["kind"], _norm(i["text"])) for i in in_ad}
            about_person = bool(set(_words(plain)) & FIRST_PERSON)
            folded = _norm(plain)
            for item in items:
                if item["kind"] == "name":
                    name = cleaned(item["text"])
                    if not name or user.has_phrase(name):
                        continue
                    if name != item["text"]:
                        item = dict(item, text=name)
                        if ad.has_phrase(name):
                            if not about_person or any(_norm(name) in e for e in employer_keys):
                                continue
                            add(path, name, "from_ad", sentence)
                            continue
                key = _norm(item["text"])
                if any(v and (v == key or re.search(r"(?<!\w)%s(?!\w)" % re.escape(v), key)) for _, v in voice_names):
                    add(path, item["text"], "other_letter", sentence)
                    continue
                if (item["kind"], key) not in not_in_ad:  # the ad holds it
                    if not about_person or any(key and key in e for e in employer_keys):
                        continue
                    add(path, item["text"], "from_ad", sentence)
                    continue
                add(path, item["text"], item["kind"], sentence)
            for name, key in voice_names:
                if key and re.search(r"(?<!\w)%s(?!\w)" % re.escape(key), folded):
                    add(path, name, "other_letter", sentence)
            words = _words(plain)
            if len(words) >= COPY_MIN_WORDS:
                for other in voice_sentences:
                    if difflib.SequenceMatcher(None, words, other, autojunk=False).ratio() >= COPY_RATIO:
                        add(path, " ".join(plain.split()[:8]) + "…", "copied", sentence)
                        break
    return out


def recipient_checks(dropped: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    """A recipient line left out (not in the ad, or one of the user's own details): a fact to
    check without a place on the page (no path)."""
    return [
        {"path": "", "text": d["text"], "kind": "recipient" if d["reason"] != "contact" else "recipient_contact",
         "snippet": ""}
        for d in dropped
    ]


def placeholder_checks(placeholders: Sequence[Dict[str, str]], content: Dict[str, Any]) -> List[Dict[str, str]]:
    out = []
    texts = dict(letter_fields_to_check(content))
    for p in placeholders:
        field = texts.get(p["path"], "")
        sentence = next((s for s in sentences(field) if p["text"] in s), field)
        out.append({"path": p["path"], "text": p["text"], "kind": "placeholder", "snippet": _short(sentence)})
    return out
