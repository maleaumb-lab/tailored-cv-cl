"""The truth check: the facts of a text written by the AI (numbers, years, capitalised names
and acronyms, degrees and certificates, language levels) that the user's own material does not
hold. Moved out of tailoring.py unchanged; the résumé tailoring and the cover letter tailoring
both use it. ``check_fields`` takes (path, text, context) triples, so it does not depend on the
shape of a résumé or a letter.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "hundred": 100,
    "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
    "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
    "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50, "cent": 100,
}
# "one", "un" and "une" are also pronouns and articles: they count as 1 only in the sources.
_SOURCE_ONLY_WORDS = {"one": 1, "un": 1, "une": 1, "first": 1, "premier": 1}
_MAGNITUDES = {
    "million": "million", "millions": "million", "mn": "million",
    "billion": "billion", "billions": "billion", "bn": "billion", "milliard": "billion", "milliards": "billion",
    "k": "thousand", "thousand": "thousand", "mille": "thousand",
}
_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)(?!\.?\d)(?:\s?(%))?(?:\s?("
    + "|".join(sorted(_MAGNITUDES, key=len, reverse=True))
    + r")\b)?"
)
_FACT_WORDS = {
    "master", "masters", "msc", "mba", "bachelor", "bachelors", "licence", "bts", "dut", "phd",
    "doctorate", "doctorat", "diploma", "diplome", "degree", "certified", "certification",
    "certificate", "certifie", "certifiee", "toeic", "toefl", "ielts", "native", "fluent",
    "bilingual", "bilingue", "courant", "natif", "maternelle", "a1", "a2", "b1", "b2", "c1", "c2",
}
_LANGUAGES = {
    "english", "french", "spanish", "german", "italian", "portuguese", "chinese", "mandarin",
    "arabic", "japanese", "russian", "dutch", "anglais", "francais", "espagnol", "allemand",
    "italien", "portugais", "chinois", "arabe", "japonais", "russe", "neerlandais",
}
_LEVELS = {
    "a1", "a2", "b1", "b2", "c1", "c2", "native", "fluent", "bilingual", "bilingue", "courant",
    "natif", "native", "maternelle", "intermediate", "intermediaire", "beginner", "debutant",
    "advanced", "avance", "professional", "professionnel", "proficiency", "notions", "basic",
    "conversational", "elementary", "upper",
}
_CONNECTORS = {"of", "de", "du", "des", "la", "le", "for", "&", "y", "di", "van", "von", "der"}
_NOT_NAMES = {"I"}  # capitalised, but never a fact
_LINK_MD = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")
_TOKEN_RE = re.compile(r"[^\W_](?:[\w'’&+./-]*[\w+&])?")
_WORD_RE = re.compile(r"[^\W_]+")
_SENTENCE_END = set(".!?:;•–—(\n")


_GROUPED_COMMA = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
_GROUPED_SPACE = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d,.])")


def _strip_markup(text: str) -> str:
    return _LINK_MD.sub(r"\1", text).replace("*", "")


def _fold(text: str) -> str:
    """Lower case, no accents, one space between words, decimal commas as points."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("’", "'").replace(" ", " ").replace(" ", " ")
    text = " ".join(text.split())
    # Digit groups first ("1,200", "3 400", "2 500 000" are one number), then decimal commas.
    text = _GROUPED_COMMA.sub(lambda m: m.group(0).replace(",", ""), text)
    text = _GROUPED_SPACE.sub(lambda m: m.group(0).replace(" ", ""), text)
    return re.sub(r"(?<=\d),(?=\d)", ".", text)


def _with_digits(folded: str, words: Dict[str, int]) -> str:
    return re.sub(
        r"\b(%s)\b" % "|".join(sorted(words, key=len, reverse=True)),
        lambda m: str(words[m.group(1)]),
        folded,
    )


def _numbers(text: str) -> List[Tuple[str, str, bool, Optional[str], int]]:
    """(shown, value, percent, magnitude, end) for each number of a folded text."""
    out = []
    for match in _NUMBER_RE.finditer(text):
        value = match.group(1)
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        magnitude = _MAGNITUDES.get(match.group(3)) if match.group(3) else None
        out.append((match.group(0).strip(), value, bool(match.group(2)), magnitude, match.end(1)))
    return out


class _Sources:
    """The base résumé and the selected notes, folded, for lookups."""

    def __init__(self, contexts: Sequence[str]) -> None:
        source_words = dict(_NUMBER_WORDS, **_SOURCE_ONLY_WORDS)
        self.contexts = [_with_digits(_fold(_strip_markup(c)), source_words) for c in contexts if c]
        self.text = "\n".join(self.contexts)
        self.words = set(_WORD_RE.findall(self.text))
        self._phrases: Dict[str, bool] = {}
        self.numbers: Dict[str, List[Tuple[bool, set]]] = {}
        for context in self.contexts:
            for _, value, percent, magnitude, end in _numbers(context):
                after = set(_WORD_RE.findall(context[end:end + 30])[:3])
                nearby = {_MAGNITUDES[w] for w in after if w in _MAGNITUDES}
                if magnitude:
                    nearby.add(magnitude)
                self.numbers.setdefault(value, []).append((percent, nearby))

    def has_phrase(self, phrase: str) -> bool:
        folded = _fold(phrase)
        if not folded or folded not in self.text:  # a plain search first: most names are not there
            return False
        found = self._phrases.get(folded)
        if found is None:
            # The phrase first (a literal start the regex engine finds fast), then the word
            # boundary before it by hand: a look-behind first is tried at every position.
            found = False
            for match in re.finditer(r"%s(?!\w)" % re.escape(folded), self.text):
                at = match.start()
                if at == 0 or not re.match(r"\w", self.text[at - 1]):
                    found = True
                    break
            self._phrases[folded] = found
        return found

    def number_problem(self, value: str, percent: bool, magnitude: Optional[str]) -> bool:
        found = self.numbers.get(value)
        if not found:
            return True
        if percent and not any(p for p, _ in found):
            return True
        if magnitude and not any(magnitude in near for _, near in found):
            return True
        return False

    def has_pair(self, language: str, level: str) -> bool:
        return any(
            re.search(r"\b%s\b" % language, c) and re.search(r"\b%s\b" % level, c) for c in self.contexts
        )


def _snippet(text: str, needle: str) -> str:
    at = text.casefold().find(needle.casefold())
    if at < 0:
        digits = re.sub(r"[^\d.]", "", needle)
        at = text.find(digits) if digits else -1
    if at < 0:
        return text[:90] + ("…" if len(text) > 90 else "")
    start = max(0, at - 40)
    end = min(len(text), at + len(needle) + 40)
    if start:  # begin and end on whole words
        space = text.find(" ", start, at)
        start = space + 1 if space >= 0 else start
    if end < len(text):
        space = text.rfind(" ", at + len(needle), end)
        end = space if space >= 0 else end
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def _sentence_start(text: str, at: int) -> bool:
    before = text[:at].rstrip(" \t*\"'“«")
    return not before or before[-1] in _SENTENCE_END or before.endswith("- ")


def _is_capital(token: str) -> bool:
    if re.match(r"^[ld]['’]\w", token):  # l'Est, d'Arc
        token = token[2:]
    return token[:1].isupper()


def _is_acronym(token: str) -> bool:
    letters = [c for c in token if c.isalpha()]
    return len(token) >= 2 and len(letters) >= 1 and all(c.isupper() for c in letters)


# Words that start a sentence without being a name: verbs ("Led", "Spearheaded", "Négocié"),
# articles, prepositions and the like. Any other capitalised first word is checked ("Oracle
# migration of...", "Head of Export").
_OPENERS = {
    "led", "built", "rebuilt", "won", "ran", "grew", "cut", "set", "drove", "made", "took", "gave",
    "kept", "sold", "brought", "taught", "wrote", "met", "found", "began", "became", "chose", "held",
    "spent", "sent", "rose", "saw", "oversaw", "undertook", "broke", "bought", "put", "read", "told",
    "thought", "understood", "spoke", "stood", "sought", "fed", "lent", "ran", "shaped",
    "the", "a", "an", "in", "on", "at", "as", "by", "of", "for", "from", "to", "into", "with",
    "without", "within", "over", "under", "across", "through", "after", "before", "during", "since",
    "while", "when", "where", "about", "around", "together", "then", "also", "now", "and", "but",
    "our", "my", "his", "her", "their", "its", "this", "that", "these", "those", "each", "every",
    "all", "both", "some", "other", "another", "more", "most", "many", "several", "new", "own",
    "key", "main", "first", "second", "third", "regular", "strong", "close", "daily", "weekly",
    "monthly", "quarterly", "annual", "yearly", "responsible", "member", "full", "sole", "joint",
    "top", "best", "high", "large", "small", "major", "early", "later", "solid", "proven", "hands",
    "le", "la", "les", "un", "une", "des", "du", "de", "en", "au", "aux", "avec", "pour", "par",
    "sur", "sous", "dans", "depuis", "chez", "entre", "vers", "plus", "moins", "très", "tout",
    "toute", "tous", "toutes", "chaque", "mon", "ma", "mes", "notre", "nos", "son", "sa", "ses",
    "leur", "leurs", "ce", "cette", "ces", "et", "puis", "premier", "première", "responsable",
    "membre", "mis", "mise", "pris", "fait", "conduit", "construit", "obtenu", "vendu", "ouvert",
    "réduit", "produit", "suivi", "élu", "élue", "promu", "promue",
}
_OPENER_ENDINGS = ("ed", "ing", "ly", "é", "ée", "és", "ées", "ait", "aient")


def _opener(token: str, extra: frozenset = frozenset()) -> bool:
    """``extra``: more words that start a sentence without being a name (a letter's prose:
    "Your", "Thank", "J'ai"); none for a résumé."""
    if _is_acronym(token):
        return False
    word = token.casefold()
    if extra and (word in extra or word.replace("’", "'").split("'")[0] in extra):
        return True
    return word in _OPENERS or (len(word) >= 4 and word.endswith(_OPENER_ENDINGS))


def _names(text: str, openers: frozenset = frozenset()) -> Iterator[str]:
    """Capitalised names (one or more words, joined by "of", "de", "&"...) and acronyms. A verb
    or a small word that starts a sentence is left out of the name it starts."""
    tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]
    groups: List[List[Tuple[str, int, int]]] = []
    current: List[Tuple[str, int, int]] = []
    for token in tokens:
        word, start, _ = token
        joined = bool(current) and text[current[-1][2]:start].strip() == ""
        if _is_capital(word) or (word[:1].isdigit() and _is_acronym(word)):
            if current and not joined:
                groups.append(current)
                current = []
            current.append(token)
        elif current and joined and word.casefold() in _CONNECTORS:
            current.append(token)
        else:
            if current:
                groups.append(current)
            current = []
    if current:
        groups.append(current)
    for group in groups:
        while group and group[-1][0].casefold() in _CONNECTORS:
            group = group[:-1]
        if group and _sentence_start(text, group[0][1]) and _opener(group[0][0], openers):
            group = group[1:]
            while group and group[0][0].casefold() in _CONNECTORS:
                group = group[1:]
        if not group or (len(group) == 1 and group[0][0] in _NOT_NAMES):
            continue
        yield text[group[0][1]:group[-1][2]].rstrip(".")


def check_fields(
    fields: Iterable[Tuple[str, str, str]], sources: Any, openers: frozenset = frozenset(),
    extra_levels: frozenset = frozenset(),
) -> List[Dict[str, str]]:
    """Facts of the tailored text that the sources do not hold, each with where it is.

    Numbers (with their % sign or "million"), years, capitalised names and acronyms, degrees,
    certificates and language levels must appear in the sources (case, accents and the way a
    number is written aside: "nine" is 9, "52%" is "52 %", "1,200" and "1 200" are 1200).

    Known limits (the check finds new facts, not moved ones):
    - a number present anywhere in the sources is accepted, wherever it is used;
    - a year moved from one job to another passes (so does a figure moved between bullets);
    - tool names written in lower case ("excel", "sap") are not checked;
    - a claim built only from words that are in the sources is not caught.
    A placeholder the AI altered is added by ``complete`` (kind "placeholder").
    ``sources``: the texts, or a ``Sources`` already built from them (the letter's check calls
    this once per clause and builds its sources once). ``extra_levels``: more language level
    words (the letter's prose: "couramment"); the résumé's check passes none."""
    src = sources if isinstance(sources, _Sources) else _Sources(sources)
    out: List[Dict[str, str]] = []
    seen = set()

    def flag(path: str, shown: str, kind: str, field_text: str) -> None:
        if (path, shown.casefold()) in seen:
            return
        seen.add((path, shown.casefold()))
        out.append({"path": path, "text": shown, "kind": kind, "snippet": _snippet(field_text, shown)})

    for path, raw, context in fields:
        text = _strip_markup(raw)
        folded = _with_digits(_fold(text), _NUMBER_WORDS)
        for shown, value, percent, magnitude, _ in _numbers(folded):
            if src.number_problem(value, percent, magnitude):
                kind = "year" if re.fullmatch(r"(19|20)\d\d", value) and not percent and not magnitude else "number"
                flag(path, shown, kind, text)
        for name in _names(text, openers):
            if not src.has_phrase(name):
                flag(path, name, "name", text)
        for word in set(_WORD_RE.findall(_fold(text))):
            if word in _FACT_WORDS and word not in src.words:
                original = re.search(r"(?i)\b%s\b" % re.escape(word), unicodedata.normalize("NFKD", text))
                flag(path, original.group(0) if original else word, "fact", text)
        folded_context = _fold(_strip_markup(context))
        words = set(_WORD_RE.findall(folded_context))
        spoken = words & _LANGUAGES
        if len(spoken) == 1:
            language = next(iter(spoken))
            for level in sorted(words & (_LEVELS | extra_levels)):
                if not src.has_pair(language, level):
                    match = re.search(r"(?i)\b%s\b" % re.escape(level), unicodedata.normalize("NFKD", text))
                    flag(path, match.group(0) if match else level, "language", text)
    return out


# Public names for the cover letter's check (letter_tailoring.py).
Sources = _Sources
names = _names
snippet = _snippet
strip_markup = _strip_markup
WORD_RE = _WORD_RE
LANGUAGES = frozenset(_LANGUAGES)
NUMBER_WORDS = frozenset(_NUMBER_WORDS)


def fold(text: str) -> str:
    """Lower case, no accents, one space between words, digit groups and decimal commas read
    as numbers: the form every lookup of the check compares."""
    return _fold(text)
