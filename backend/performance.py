"""High-confidence cues for unfilmable directions. The model reviews the rest in context."""
import re

_MOOD = r"(?:anxious|afraid|sad|happy|worried|upset|angry|shocked|nervous|relieved|confused|guilty|heartbroken|determined|scared|devastated|overwhelmed|disappointed|uneasy)"
_SUBJECT = r"(?:[\w’'-]+\s+){1,4}"
_LABEL = re.compile(rf"(?:{_SUBJECT}(?:(?:feels?|felt|looks?|seems?|is|was|becomes?|appears?)\s+)(?:very\s+|deeply\s+)?{_MOOD}(?:\s+(?:about|that|at|by)\s+[^,;]+)?|{_MOOD})", re.I)
_MIND = re.compile(rf"{_SUBJECT}(?:realizes?|remembers?|understands?|wonders?|hopes?)\s+[^,;]+", re.I)


def unplayed_direction(text):
    for sentence in re.split(r"[.!?;]+", text):
        clause = sentence.strip(" \n:")
        if _LABEL.fullmatch(clause) or _MIND.fullmatch(clause):
            return clause
    return None
