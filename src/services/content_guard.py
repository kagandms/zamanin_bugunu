from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

from src.services.calendar_guard import check_calendar_consistency, parse_formatted_date
from src.services.source_context import (
    SUMMARY_MAX_CHARS, SourceContextInput, _has_conflicting_sentence_year, _matches, _words, bounded_summary,
    complete_sentences, normalize_fact_text, relevant_source_sentences,
)


CONTENT_GUARD_VERSION = "fact-guard-v8"
SOURCE_RICH_MIN_CHARS = 200
KARS_SOURCE_URL = "https://kutuphane.ttk.gov.tr/details?id=541556&materialType=NE&query=G%C3%BCrcistan+_+T%C3%BCrkiye."
KARS_SCOPE_SOURCE_URL = "https://ttk.gov.tr/istiklal-harbi/"
II_MURAD_SOURCE_URL = "https://tr.wikipedia.org/wiki/II._Murad"
TDV_MURAD_II_SOURCE_URL = "https://islamansiklopedisi.org.tr/murad-ii"


@dataclass(frozen=True)
class EventRewriteRequest:
    original_text: str
    formatted_date: str
    year: Optional[str] = None
    source_title: Optional[str] = None
    source_url: Optional[str] = None
    source_context: Optional[str] = None
    linked_titles: tuple[str, ...] = ()
    source_category: Optional[str] = None


@dataclass(frozen=True)
class EventFactProfile:
    profile_id: str
    source_id: str
    source_url: str
    facts: tuple[str, ...]
    event_years: tuple[str, ...]
    context_years: tuple[str, ...]
    fallback_context: tuple[str, ...] = ()


def resolve_fact_profile(request: EventRewriteRequest) -> Optional[EventFactProfile]:
    """Return curated source facts only for an explicitly recognized event."""
    source_text = normalize_fact_text(request.original_text)
    has_kars_treaty = "kars antlasmas" in source_text or "kars muahedenames" in source_text
    has_1921 = "1921" in source_text or request.year == "1921"
    if not has_kars_treaty or not has_1921:
        return _resolve_ii_kosovo_profile(request)
    return EventFactProfile(
        profile_id="kars-treaty-1921",
        source_id="ttk-library-541556+ttk-istiklal-harbi",
        source_url=KARS_SOURCE_URL,
        facts=(
            "Kars Muahedenâmesi 13 Ekim 1921 tarihinde Kars'ta imzalandı.",
            "Türk Tarih Kurumu Kütüphanesi kaydı Türkiye, Ermenistan, Azerbaycan ve Gürcistan hükümetlerini taraf olarak listeler.",
            "Türk Tarih Kurumu İstiklal Harbi özeti, Batı Cephesi'ndeki mücadelenin Eylül 1922'ye kadar sürdüğünü kaydeder.",
        ),
        event_years=("1921",),
        context_years=("1922",),
    )


def _resolve_ii_kosovo_profile(request: EventRewriteRequest) -> Optional[EventFactProfile]:
    source_url = (request.source_url or "").rstrip("/")
    source_text = normalize_fact_text(request.original_text)
    is_ii_murad_source = source_url == II_MURAD_SOURCE_URL
    mentions_kosovo = "kosova" in source_text
    if not (is_ii_murad_source and mentions_kosovo and request.year == "1448"):
        return None
    return EventFactProfile(
        profile_id="ii-kosovo-1448",
        source_id="tdv-murad-ii",
        source_url=TDV_MURAD_II_SOURCE_URL,
        facts=(
            "II. Murad, 852 (1448) yazında Kosova ovasında Yanko'nun kuvvetlerini karşıladı; üç gün süren çetin muharebeden sonra Macarlar yenildi (18-21 Şaban 852 / 17-20 Ekim 1448).",
            "TDV, II. Murad döneminde Osmanlıların Balkanlar'da yayılmasının ve yerleşmesinin kesinleştiğini kaydeder.",
        ),
        event_years=("1448",),
        context_years=(),
        fallback_context=(
            "II. Kosova Muharebesi 17-20 Ekim 1448'te yapıldı. Üç gün süren çetin muharebeden sonra Macarlar yenildi.",
            "TDV İslâm Ansiklopedisi, II. Murad döneminde Osmanlıların Balkanlar'da yayılmasının ve yerleşmesinin kesinleştiğini kaydediyor.",
        ),
    )


def get_source_fact_status(profile: Optional[EventFactProfile]) -> str:
    """Distinguish scoped source checks from events with no fact profile."""
    return "checked_scoped" if profile is not None else "not_checked"


def validate_event_content(
    parts: list[str], request: EventRewriteRequest, profile: Optional[EventFactProfile]
) -> tuple[str, ...]:
    """Reject known source contradictions without treating keywords as global bans."""
    if profile is None:
        return ("unprofiled_claims_unverified", *_validate_unprofiled_years(parts, request))

    normalized = normalize_fact_text("\n".join(parts))
    reasons: list[str] = []
    if _claims_unverified_source_absence(normalized):
        reasons.append("unverified_source_commentary")
    if _claims_moscow_as_kars_signing_place(normalized):
        reasons.append("unsupported_signing_location")
    if _claims_unsupported_georgian_border_change(normalized):
        reasons.append("unsupported_border_claim")
    if _claims_national_war_ended_or_was_still_ongoing(normalized):
        reasons.append("unsupported_war_scope")
    if _contains_unsupported_year(normalized, profile):
        reasons.append("unsupported_year")
    evidence = " ".join((request.original_text, request.source_context or "", *profile.facts))
    if detect_ai_cliches("\n".join(parts), evidence):
        reasons.append("ai_cliche")
    if check_calendar_consistency("\n".join(parts), parse_formatted_date(request.formatted_date)):
        reasons.append("calendar_mismatch")
    return tuple(reasons)


def _claims_unverified_source_absence(normalized_text: str) -> bool:
    if "sembolik" in normalized_text:
        return True
    return re.search(
        r"kaynak.{0,100}(?:yok|bulunm|yer alm|belirtm|icer(?:m|i)|aktar(?:m|i))",
        normalized_text,
    ) is not None


def get_relevant_source_sentences(request: EventRewriteRequest) -> tuple[str, ...]:
    """Filter complete source sentences against the event identity and relationship."""
    return relevant_source_sentences(SourceContextInput(
        request.original_text, request.year, request.source_title, request.source_context, request.linked_titles,
    ))


def has_relevant_source_context(request: EventRewriteRequest) -> bool:
    """Require evidence in the sentences used, rather than a page-title self-match."""
    return bool(get_relevant_source_sentences(request))


def _validate_unprofiled_years(parts: list[str], request: EventRewriteRequest) -> tuple[str, ...]:
    source_context = request.source_context if has_relevant_source_context(request) else ""
    evidence = normalize_fact_text(" ".join((request.original_text, source_context)))
    generated = normalize_fact_text("\n".join(parts))
    generated_years = re.findall(r"\b(?:1[0-9]{3}|20[0-9]{2})\b", generated)
    supported_years = set(re.findall(r"\b(?:1[0-9]{3}|20[0-9]{2})\b", evidence))
    if request.year:
        supported_years.add(request.year)
    if any(year not in supported_years for year in generated_years):
        return ("unsupported_year",)
    return ()


def _claims_moscow_as_kars_signing_place(text: str) -> bool:
    for sentence in re.split(r"[.!?\n]+", text):
        mentions_kars_treaty = re.search(r"kars\s+(?:antlasmas\w*|muahedenames\w*)", sentence)
        moscow_location = re.search(r"moskova[\W_]*(?:da|de|ta|te)\b", sentence)
        has_signing_verb = re.search(
            r"imzala\w*|imza\s+at\w*|akdet\w*|akdedil\w*", sentence
        )
        kars_location = re.search(r"kars[\W_]*(?:ta|te|da|de|kentinde)\b", sentence)
        if (mentions_kars_treaty and moscow_location and has_signing_verb and not kars_location
                and not _negates_moscow_signing_claim(sentence, moscow_location.end())):
            return True
    return False


def _negates_moscow_signing_claim(sentence: str, location_end: int) -> bool:
    following_text = sentence[location_end:location_end + 35]
    denies_location = re.match(r"[\W_]*degil\b", following_text)
    denies_signing = re.search(r"imzala(?:n)?m(?:adi|amis|ayacak|az)\b", following_text)
    return bool(denies_location or denies_signing)


def _claims_national_war_ended_or_was_still_ongoing(text: str) -> bool:
    for sentence in re.split(r"[.!?\n]+", text):
        names_national_war = re.search(r"kurtulus savasi|istiklal harbi", sentence)
        asserts_end = re.search(r"sona er\w*|bitt\w*|tamamlan\w*", sentence)
        implies_ongoing = re.search(r"devam ed\w*.{0,35}(?:gibi|mis gibi)|hala sur\w*", sentence)
        front_scoped = _is_front_scoped_war_statement(sentence)
        denies_claim = _denies_war_claim(sentence)
        if names_national_war and (asserts_end or implies_ongoing) and not front_scoped and not denies_claim:
            return True
    return False


def _is_front_scoped_war_statement(sentence: str) -> bool:
    front = re.search(r"(?:dogu|bati)\s+cephes\w*", sentence)
    war = re.search(r"kurtulus savasi|istiklal harbi", sentence)
    if not front or not war or front.start() > war.start():
        return False
    return war.start() - front.end() <= 45


def _denies_war_claim(sentence: str) -> bool:
    return bool(re.search(r"sona ermed\w*|bitmed\w*|devam etmiyor\w*|surmed\w*", sentence))


def _claims_unsupported_georgian_border_change(text: str) -> bool:
    return bool(re.search(r"gurciles\w*.{0,40}sinir|sinir.{0,40}gurciles\w*", text))


def _contains_unsupported_year(text: str, profile: EventFactProfile) -> bool:
    for sentence in re.split(r"[.!?\n]+", text):
        for year in re.findall(r"\b(?:1[0-9]{3}|20[0-9]{2})\b", sentence):
            if year in profile.event_years:
                continue
            if year in profile.context_years and _is_supported_year_context(sentence, year):
                continue
            return True
    return False


def _is_supported_year_context(sentence: str, year: str) -> bool:
    if year != "1922":
        return False
    return bool(
        re.search(r"bati\s+cephes", sentence)
        and re.search(r"eylul", sentence)
        and re.search(r"mucadele", sentence)
        and re.search(r"sur\w*|uzan\w*", sentence)
    )


# --- Source-bound generation (profile-less events, prompt event-rewrite-v5) ---

_SOURCE_BOUND_NUMBER_WORDS = ("iki", "dort", "bes", "alti", "yedi", "sekiz", "dokuz", "bin", "milyon")
# Function words, question frames and generic framing that may appear without being in the source.
_ALLOWED_EXACT_WORDS = {
    "bu", "bir", "ve", "ile", "icin", "olan", "olarak", "gibi", "daha", "once", "sonra", "ama", "ise",
    "veya", "hem", "ya", "da", "de", "ki", "kadar", "yani", "cok", "sadece", "mi", "mu", "misin", "misiniz",
    "yil", "yilinda", "gun", "ne", "her", "bunu", "bunun", "yok", "var",
    # Conjunctions and auxiliary verbs that carry no fact of their own.
    "ancak", "fakat", "lakin", "oysa", "hatta", "yine", "ayrica", "ayni", "diger", "baska", "oldu", "olmus",
    "olur", "olmak", "idi", "imis", "sonra", "once", "iken", "uzerine", "ardindan",
}
_ALLOWED_WORD_PREFIXES = (
    "olay", "sizce", "bugun", "muydu", "duymus", "biliyor", "nasil", "okuy", "dusun", "hatirl", "tarih",
    "bilin", "edil",
)
_MAX_UNSUPPORTED_ROOTS = 2
_SOURCE_BOUND_NON_NAMES = {"bugun", "tarihte", "tarih"} | {
    "ocak", "subat", "mart", "nisan", "mayis", "haziran", "temmuz", "agustos", "eylul", "ekim", "kasim", "aralik",
}
# Roots of words that take a side in conflicts and politics. They may appear in generated text only
# with attribution ("... göre", "... tarafından ... olarak adlandırılan", or inside quotation marks).
LOADED_TERM_ROOTS: tuple[str, ...] = (
    "isgal", "kurtar", "zafer", "soykirim", "katliam", "vahset", "hain", "kahraman",
    "sehit", "alcak", "zalim", "hakli", "haksiz", "teror",
)
_LOADED_EXEMPT_WORDS = {"kahramanmaras"}
# Accent-insensitive Turkish LLM clichés that degrade documentary credibility.
# Phrases appearing verbatim in the source evidence are exempt so real quotes are not falsely rejected.
AI_CLICHE_PHRASES: tuple[str, ...] = (
    "tarihin tozlu sayfalar",
    "zamanin tozlu sayfalar",
    "tarihin akisini degistir",
    "tarihin seyrini degistir",
    "tarihe altin harflerle",
    "tarihe damga vur",
    "insanlik tarihine damga",
    "unutulmaz bir iz birak",
    "silinmez bir iz birak",
    "derin izler birak",
    "tarihte derin bir iz",
    "yeni bir donemin kapilarini",
    "yeni bir cagin kapilarini",
    "yeni bir doneme kapi arala",
    "yeni bir donemin kapisini",
    "gozler onune ser",
    "perde arkasini arala",
    "tarihin derinliklerinde",
    "unutulmaya yuz tutmus",
    "ailenizde bu gunun hatirasi",
    "ailenizde boyle bir",
)
_QUOTED_SPAN = re.compile(r'["“„«][^"“”„«»]{2,}["”»]')
_COPY_SHARE = 0.6  # a body block this much a consecutive run of one source sentence counts as a copy
_APOSTROPHE_SUFFIX = re.compile(r"(?<=\w)['’]\w+")
_NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)*")
_WORD_PATTERN = re.compile(r"[^\W\d_]+")
_SENTENCE_BREAK = re.compile(r"[.!?\n:;]+")


def source_summary_sentences(request: EventRewriteRequest) -> tuple[str, ...]:
    """The source summary the model may see: complete, year-consistent sentences, bounded to SUMMARY_MAX_CHARS."""
    evidence = SourceContextInput(request.original_text, request.year, request.source_title, None, request.linked_titles)
    consistent = [sentence for sentence in complete_sentences(request.source_context or "")
                  if not _has_conflicting_sentence_year(sentence, evidence)]
    return bounded_summary(consistent, SUMMARY_MAX_CHARS)


def _source_evidence_text(request: EventRewriteRequest) -> str:
    return " ".join((request.original_text, request.year or "", " ".join(source_summary_sentences(request))))


def _numbers_in(text: str) -> set[str]:
    return {re.sub(r"[.,]", "", match) for match in _NUMBER_PATTERN.findall(text)}


def _is_attributed(sentence: str, term_positions: list[int]) -> bool:
    normalized = normalize_fact_text(sentence)
    if re.search(r"\bgore\b", normalized) or re.search(r"tarafindan\b.{0,80}adlandir", normalized):
        return True
    spans = [(match.start(), match.end()) for match in _QUOTED_SPAN.finditer(sentence)]
    return all(any(start <= position <= end for start, end in spans) for position in term_positions)


def detect_ai_cliches(text: str, source_evidence: str = "") -> tuple[str, ...]:
    """Return banned LLM cliché stems found in text unless already present in source evidence."""
    normalized_text = normalize_fact_text(text)
    normalized_evidence = normalize_fact_text(source_evidence) if source_evidence else ""
    hits = [
        phrase
        for phrase in AI_CLICHE_PHRASES
        if phrase in normalized_text and phrase not in normalized_evidence
    ]
    return tuple(hits)


def unattributed_loaded_terms(text: str) -> tuple[str, ...]:
    """Loaded-term roots used without attribution. Proper names (Zafer Bayramı, Kahramanmaraş) are exempt."""
    found: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        tokens = list(_WORD_PATTERN.finditer(sentence))
        hits: list[tuple[str, int]] = []
        for index, match in enumerate(tokens):
            token = match.group(0)
            capitalized = token[0].isupper()
            if (index > 0 and capitalized) or (index == 0 and capitalized and len(tokens) > 1 and tokens[1].group(0)[0].isupper()):
                continue  # proper noun or proper-noun compound at the start of a sentence
            normalized = normalize_fact_text(token)
            if normalized in _LOADED_EXEMPT_WORDS:
                continue
            root = next((root for root in LOADED_TERM_ROOTS if normalized.startswith(root)), None)
            if root:
                hits.append((root, match.start()))
        if hits and not _is_attributed(sentence, [position for _, position in hits]):
            found.extend(root for root, _ in hits)
    return tuple(dict.fromkeys(found))


def _copies_source(body_blocks: list[str], request: EventRewriteRequest) -> bool:
    """True when a block after the first repeats a long consecutive run of one source sentence."""
    sources = [*complete_sentences(request.original_text), request.original_text, *source_summary_sentences(request)]
    source_words = [_words(sentence) for sentence in sources if sentence.strip()]
    for block in body_blocks:
        words = _words(block)
        if len(words) < 5:
            continue
        for other in source_words:
            match = SequenceMatcher(None, words, other, autojunk=False).find_longest_match(0, len(words), 0, len(other))
            if match.size / len(words) >= _COPY_SHARE:
                return True
    return False


def _unsupported_numbers(text: str, evidence: str) -> bool:
    evidence_numbers = _numbers_in(evidence)
    if _numbers_in(text) - evidence_numbers:
        return True
    normalized_text = normalize_fact_text(text)
    normalized_evidence = normalize_fact_text(evidence)
    return any(
        re.search(rf"\b{word}\b", normalized_text) and not re.search(rf"\b{word}\b", normalized_evidence)
        for word in _SOURCE_BOUND_NUMBER_WORDS
    )


def _unsupported_names(text: str, evidence: str) -> bool:
    normalized_evidence = normalize_fact_text(evidence)
    for sentence in _SENTENCE_BREAK.split(text):
        tokens = _WORD_PATTERN.findall(sentence)
        for index, token in enumerate(tokens):
            if index == 0 or not token[0].isupper():
                continue
            normalized = normalize_fact_text(token)
            if normalized in _SOURCE_BOUND_NON_NAMES:
                continue
            probe = normalized[:5] if len(normalized) >= 5 else normalized
            if probe not in normalized_evidence:
                return True
    return False


_CATEGORY_ALLOWED_WORDS: dict[str, frozenset[str]] = {
    "births": frozenset({"dogdu", "bugun"}),
    "deaths": frozenset({"hayatini", "kaybetti", "vefat", "oldu", "bugun"}),
}


def _unsupported_roots(text: str, evidence: str, category: Optional[str] = None) -> set[str]:
    """Distinct 5-letter roots of meaningful words that appear neither in the source nor in the allowlist."""
    evidence_words = _words(evidence)
    text = _APOSTROPHE_SUFFIX.sub("", text)  # "Ankara'daki": the suffix is not a word of its own
    category_words = _CATEGORY_ALLOWED_WORDS.get(category or "", frozenset())
    roots: set[str] = set()
    for word in _words(text):
        if (len(word) < 3 or word in _ALLOWED_EXACT_WORDS or word in category_words
                or word.startswith(_ALLOWED_WORD_PREFIXES)):
            continue
        if not _matches(word, evidence_words):
            roots.add(word[:5])
    return roots


def body_blocks(blocks: list[str]) -> list[str]:
    """The model's blocks without its trailing question: a closing question is never published."""
    if len(blocks) > 1 and blocks[-1].rstrip().endswith("?"):
        return blocks[:-1]
    return list(blocks)


def _format_problem(blocks: list[str], emoji_line_present: bool, summary_present: bool) -> bool:
    if not emoji_line_present:
        return True
    body = body_blocks(blocks)
    if summary_present:
        if not 1 <= len(body) <= 2:
            return True
    else:
        # Without a source summary the model may only restate the event in 1-2 sentences.
        if len(body) != 1 or len([x for x in _SENTENCE_BREAK.split(body[0]) if x.strip()]) > 2:
            return True
    return any(len(block.strip()) < 20 for block in body)


def rejection_detail(blocks: list[str], request: EventRewriteRequest) -> str:
    """Words and numbers the guard could not find in the source; for logs only (model output, no secrets)."""
    evidence = _source_evidence_text(request)
    body = body_blocks(blocks)
    text = "\n".join(body)
    numbers = sorted(_numbers_in(text) - _numbers_in(evidence))
    roots = sorted(_unsupported_roots(text, evidence, request.source_category))
    return f"numbers={numbers} roots={roots}"


_ORDINAL_STUB = re.compile(r"\d+\.\s*(?:#tarih)?\s*$")


def ends_with_ordinal_stub(text: str) -> bool:
    """True for a block cut right after an ordinal number ("... 36." or "... 36. #tarih")."""
    return bool(_ORDINAL_STUB.search(text.strip()))


def validate_source_bound_content(
    blocks: list[str],
    request: EventRewriteRequest,
    emoji_line_present: bool,
    max_block_chars: int,
    summary_present: bool = True,
) -> tuple[str, ...]:
    """Automatic checks for model output grounded in the event sentence and source summary.

    Blocks are the model's body sections (no code-made header, no footer). Reasons are short codes so
    the caller can log why a candidate was rejected.
    """
    reasons: list[str] = []
    if _format_problem(blocks, emoji_line_present, summary_present):
        reasons.append("format")
    if any(len(block) > max_block_chars for block in blocks):
        reasons.append("length")
    evidence = _source_evidence_text(request)
    body = body_blocks(blocks)
    text = "\n".join(body)
    if _unsupported_numbers(text, evidence):
        reasons.append("unsupported_number")
    if _unsupported_names(text, evidence):
        reasons.append("unsupported_name")
    if len(_unsupported_roots(text, evidence, request.source_category)) > _MAX_UNSUPPORTED_ROOTS:
        reasons.append("unsupported_words")
    if unattributed_loaded_terms(text):
        reasons.append("loaded_term")
    if detect_ai_cliches(text, evidence):
        reasons.append("ai_cliche")
    if check_calendar_consistency(text, parse_formatted_date(request.formatted_date)):
        reasons.append("calendar_mismatch")
    if _copies_source(body[1:], request):
        reasons.append("copied_source")
    if any(ends_with_ordinal_stub(block) for block in body):
        reasons.append("truncated")
    return tuple(reasons)
