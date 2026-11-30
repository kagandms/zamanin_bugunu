"""Code-built fallback for events whose model attempts all failed.

Nothing here is generated: the header and hashtag come from code, the event sentence and the one
summary sentence are copied verbatim from the source, and the closing question comes from a fixed bank.
"""
from __future__ import annotations

import re

from src.services.content_guard import EventRewriteRequest, ends_with_ordinal_stub, source_summary_sentences, unattributed_loaded_terms
from src.services.source_context import _matches, _words, normalize_fact_text

# General questions: safe for every event, including conflicts and politics.
GENERAL_QUESTIONS: tuple[str, ...] = (
    "Bu olayı bugün nasıl okuyorsunuz?",
    "Bu olay hakkında ne biliyordunuz?",
    "Bu olayı daha önce duymuş muydunuz?",
    "Bu konuda daha önce bir bilginiz var mıydı?",
)
# Only when the second part carries a concrete number or name that "this detail" can point to.
DETAIL_QUESTION = "Bu ayrıntıyı daha önce duymuş muydunuz?"
# Open questions that invite an opinion; not used for conflict and politics events.
OPEN_QUESTIONS: tuple[str, ...] = (
    "Bu olayın izlerini bugün hâlâ görmek mümkün mü?",
    "Sizce bu olay tarih kitaplarında nasıl anlatılıyor?",
)
EVENT_QUESTIONS: tuple[str, ...] = GENERAL_QUESTIONS + (DETAIL_QUESTION,) + OPEN_QUESTIONS
# "Do you know this name?" was dropped: the code cannot tell little-known people from famous ones, and it
# read as nonsense for figures like Maradona. Every person record gets the neutral question.
KNOWN_PERSON_QUESTIONS: tuple[str, ...] = ("Bu kişi hakkında ne biliyordunuz?",)
PERSON_QUESTIONS: tuple[str, ...] = KNOWN_PERSON_QUESTIONS
LEADER_ROOTS: tuple[str, ...] = (
    "cumhurbaskan", "basbakan", "padisah", "halife", "kral", "imparator", "maresal", "baskomutan", "kurucu",
)
_MEMORIAL = re.compile(r"\böldü\b|vefat|hayatını kaybet|ulusal yas|\banma\b|ölümü|ölüm yıl", re.IGNORECASE)
FALLBACK_QUESTIONS: tuple[str, ...] = EVENT_QUESTIONS + PERSON_QUESTIONS
CONFLICT_ROOTS: tuple[str, ...] = (
    "savas", "muhareb", "catis", "saldir", "isgal", "darbe", "isyan", "katliam", "soykirim", "teror",
    "secim", "hukumet", "iktidar", "anayasa", "referandum", "devrim", "ihtilal", "cumhurbaskan", "basbakan", "parti",
)
_MIN_NEW_WORDS = 2  # a summary sentence must add at least this many meaningful words the event lacks
_REPEAT_SHARE = 0.5  # share of meaningful words already in the event at which a sentence counts as a repeat
_STOP = {"bir", "ile", "olan", "olarak", "hakkinda", "bilgi", "ve", "bu", "icin", "daha", "kadar", "gibi"}


_PERSON_EVENT = re.compile(r"\((?:d|ö)\.\s*\d|\bdoğdu\b|\bhayatını kaybetti\b|\böldü\b", re.IGNORECASE)
_PERSON_DATES = re.compile(r"\((?:d|ö)\.\s*\d", re.IGNORECASE)
_MASS_DEATH = re.compile(r"\b\d+\s+(?:kadar\s+)?kişi\s+öldü\b|öldürdü|öldürüldü", re.IGNORECASE)
_BORN_WORD = re.compile(r"\bdoğdu\b", re.IGNORECASE)
_DIED_WORD = re.compile(r"\b(?:öldü|vefat|hayatını kaybet)", re.IGNORECASE)


def event_kind(event_text: str, source_category: str | None = None) -> str:
    """'person' for birth/death records, otherwise 'event' (battles, treaties, decisions, etc.)."""
    text = event_text or ""
    if source_category in ("births", "deaths"):
        return "person"
    if source_category in ("events", "selected"):
        return "person" if _PERSON_DATES.search(text) else "event"
    if _MASS_DEATH.search(text):
        return "event"
    return "person" if _PERSON_EVENT.search(text) else "event"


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


def is_conflict_or_politics(event_text: str) -> bool:
    words = _words(event_text)
    return any(word.startswith(root) for word in words for root in CONFLICT_ROOTS)


def mentions_leader(*texts: str) -> bool:
    words = _words(" ".join(texts))
    return any(word.startswith(root) for word in words for root in LEADER_ROOTS)


def is_memorial_of_leader(event_text: str, context_text: str = "") -> bool:
    """A death/mourning record of a leader or political figure: no closing question, it would be off-tone."""
    joined = f"{event_text} {context_text}"
    return bool(_MEMORIAL.search(joined)) and (mentions_leader(joined) or is_conflict_or_politics(joined))


def has_concrete_detail(context_text: str, event_text: str = "") -> bool:
    """A number that is not a year, or a proper name the event sentence does not already carry."""
    if not context_text.strip():
        return False
    if any(len(number) < 4 for number in re.findall(r"\d+", context_text)):
        return True
    event_norm = normalize_fact_text(event_text)
    for sentence in re.split(r"[.!?\n]+", context_text):
        for token in re.findall(r"[^\W\d_]+", sentence)[1:]:
            if token[0].isupper() and normalize_fact_text(token)[:5] not in event_norm:
                return True
    return False


def question_bank(
    event_text: str, context_text: str = "", source_category: str | None = None,
) -> tuple[str, ...]:
    """Questions allowed for this event: kind, topic sensitivity and whether a concrete detail exists."""
    if event_kind(event_text, source_category) == "person":
        return KNOWN_PERSON_QUESTIONS if mentions_leader(event_text, context_text) else PERSON_QUESTIONS
    bank = list(GENERAL_QUESTIONS)
    if has_concrete_detail(context_text, event_text):
        bank.append(DETAIL_QUESTION)
    if not is_conflict_or_politics(event_text):
        bank.extend(OPEN_QUESTIONS)
    return tuple(bank)


def choose_fallback_question(
    recent_texts: list[str] | tuple[str, ...], event_text: str = "", context_text: str = "",
    source_category: str | None = None,
) -> str:
    """The least-used allowed question in recent published texts; bank order on ties; '' when none fits."""
    if is_memorial_of_leader(event_text, context_text):
        return ""
    bank = question_bank(event_text, context_text, source_category)
    recent = normalize_fact_text("\n".join(recent_texts))
    counts = [recent.count(normalize_fact_text(question.rstrip("?"))) for question in bank]
    return bank[counts.index(min(counts))]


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


def _question_parts(header: str, event: str, summary: str | None, question: str, block_limit: int) -> list[str] | None:
    """Blocks that carry the question with content; None when nothing fits.

    With a summary sentence: the event alone in block 1, the summary followed by the question in block 2.
    Without one: a single block, event then question. A question is never left alone in a block.
    """
    if summary:
        lead = f"{header}\n\n{event} #tarih"
        tail = f"{summary}\n\n{question}"
        if len(lead) <= block_limit and len(tail) <= block_limit:
            return [lead, tail]
    body = f"{event} {summary} #tarih" if summary else f"{event} #tarih"
    single = f"{header}\n\n{body}\n\n{question}"
    return [single] if len(single) <= block_limit else None


def build_structured_parts(
    request: EventRewriteRequest,
    recent_texts: list[str] | tuple[str, ...],
    header_emoji: str,
    block_limit: int,
) -> tuple[list[str], str | None]:
    """Return the blocks and the summary sentence used (if any). The question is never a block on its own."""
    event = format_event_sentence(request.original_text, request.source_category)
    best = best_overlap_sentence(request.original_text, source_summary_sentences(request))
    if best and ends_with_ordinal_stub(best):
        best = None
    header = f"{header_emoji} Tarihte Bugün ({request.formatted_date})"
    question = choose_fallback_question(recent_texts, request.original_text, best or "", request.source_category)
    if question:
        for summary in ((best, None) if best else (None,)):
            parts = _question_parts(header, event, summary, question, block_limit)
            if parts:
                return parts, summary
    # No question (memorial), or none fits with it: one plain block, the summary dropped first if too long.
    body = f"{event} {best} #tarih" if best else f"{event} #tarih"
    first = f"{header}\n\n{body}"
    if len(first) > block_limit and best:
        best = None
        first = f"{header}\n\n{event} #tarih"
    if len(first) > block_limit:
        first = first[:block_limit - 3].rstrip() + "..."
    return [first], best
