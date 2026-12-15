"""Code-built fallback for events whose model attempts all failed.

Nothing here is generated: the header and hashtag come from code, the event sentence and the one
summary sentence are copied verbatim from the source. No closing question is added.
"""
from __future__ import annotations

import re

from src.services.content_guard import EventRewriteRequest, ends_with_ordinal_stub, source_summary_sentences, unattributed_loaded_terms
from src.services.source_context import _matches, _words, normalize_fact_text

_MIN_NEW_WORDS = 2  # a summary sentence must add at least this many meaningful words the event lacks
_REPEAT_SHARE = 0.5  # share of meaningful words already in the event at which a sentence counts as a repeat
_STOP = {"bir", "ile", "olan", "olarak", "hakkinda", "bilgi", "ve", "bu", "icin", "daha", "kadar", "gibi"}


_BORN_WORD = re.compile(r"\bdoğdu\b", re.IGNORECASE)
_DIED_WORD = re.compile(r"\b(?:öldü|vefat|hayatını kaybet)", re.IGNORECASE)


def format_event_sentence(event_text: str, source_category: str | None = None) -> str:
    """The event sentence, made to state the birth/death for births/deaths records; ends with .!?"""
    text = (event_text or "").strip()
    if source_category == "births" and not _BORN_WORD.search(text):
        return f"{text.rstrip('.').rstrip()} — bugün doğdu."
    if source_category == "deaths" and not _DIED_WORD.search(text):
        return f"{text.rstrip('.').rstrip()} — bugün hayatını kaybetti."
    if text and text[-1] not in ".!?":
        text += "."
    return text


_DEFINITION_END = re.compile(r"(?:d[ıiuü]r|t[ıiuü]r)\.?$|olarak da bilinir")


def is_definition_sentence(sentence: str, event_words: list[str]) -> bool:
    """'X, ... -dır': the encyclopedia definition of a person the event sentence already names."""
    head = re.match(r"([A-ZÇĞİÖŞÜ][^,]{2,70}),\s", sentence)
    if not head or not _DEFINITION_END.search(sentence.strip()):
        return False
    return any(_matches(word, event_words) for word in _words(head.group(1)) if len(word) >= 4)


_DANGLING_START = re.compile(
    r"^\W*(?:Devletin|Bu devlet|Bu şehir|Bu ülke|Bu dönem|Aynı yıl|Aynı gün|Ertesi yıl|O yıl)\b", re.IGNORECASE,
)
_RELATIVE_YEAR = re.compile(r"\b(?:aynı yıl|ertesi yıl|o yıl|sonraki yıl|önceki yıl)\b", re.IGNORECASE)
_FOUR_DIGIT_YEAR = re.compile(r"\b[12]\d{3}\b")


def _has_dangling_reference(sentence: str) -> bool:
    """True when the sentence leans on an antecedent or year that its own text does not provide."""
    if _DANGLING_START.search(sentence):
        return True
    return bool(_RELATIVE_YEAR.search(sentence)) and not _FOUR_DIGIT_YEAR.search(sentence)


def best_overlap_sentence(event_text: str, sentences: tuple[str, ...]) -> str | None:
    """The source sentence sharing the most meaningful words with the event; verbatim, or None."""
    event_words = [word for word in _words(event_text) if len(word) >= 4 and word not in _STOP]
    event_norm = normalize_fact_text(event_text).strip(" .")
    best: tuple[int, str] | None = None
    for sentence in sentences:
        if normalize_fact_text(sentence).strip(" .") == event_norm:
            continue
        if (unattributed_loaded_terms(sentence) or is_definition_sentence(sentence, event_words)
                or _has_dangling_reference(sentence)):
            continue
        sentence_words = [word for word in _words(sentence) if len(word) >= 4 and word not in _STOP]
        matched = [word for word in sentence_words if _matches(word, event_words)]
        new_words = [word for word in sentence_words if not _matches(word, event_words)]
        if not matched or len(new_words) < _MIN_NEW_WORDS:
            # No event link, or the sentence only repeats what the event already says.
            continue
        if len(matched) / len(sentence_words) >= _REPEAT_SHARE:
            # Root overlap with the event is high: the sentence repeats the event's facts.
            continue
        overlap = len(set(matched))
        if best is None or overlap > best[0]:
            best = (overlap, sentence)
    return best[1] if best else None


def build_structured_parts(
    request: EventRewriteRequest,
    header_emoji: str,
    block_limit: int,
) -> tuple[list[str], str | None]:
    """Return the blocks and the summary sentence used (if any). No closing question is added."""
    event = format_event_sentence(request.original_text, request.source_category)
    best = best_overlap_sentence(request.original_text, source_summary_sentences(request))
    if best and ends_with_ordinal_stub(best):
        best = None
    header = f"{header_emoji} Tarihte Bugün ({request.formatted_date})"
    first = f"{header}\n\n{event} #tarih"
    if len(first) > block_limit:
        first = first[:block_limit - 3].rstrip() + "..."
    if best and len(best) <= block_limit:
        return [first, best], best
    return [first], None
