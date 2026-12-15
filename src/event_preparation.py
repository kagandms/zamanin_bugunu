from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

from src.core.config import settings
from src.core.logger import logger
from src.data.models import EventReservation, EventSourceEvidenceData, PostMetadata
from src.data.repository import HistoryRepository
from src.data.source_evidence import build_source_evidence
from src.prepared_posts import (
    PREPARED_POSTS_PATH, PreparedPost, is_image_host, load_prepared_posts, prepared_problem, split_by_slot,
)
from src.services.ai_service import AIService
from src.services.content_guard import (
    EventRewriteRequest, get_relevant_source_sentences, resolve_fact_profile, source_summary_sentences,
    unattributed_loaded_terms,
)
from src.services.card_hosting import r2_config_from_settings, upload_card_to_r2
from src.services.card_renderer import HistoryCardData, render_history_card
from src.services.content_service import ContentService
from src.services.source_context import select_event_source, select_event_summary
from src.services.image_service import ImageService

TELEGRAM_FOOTER = "Tarihin perde arkasını ve unutulan dönüm noktalarını her gün keşfetmek için kanalımıza katılın:\n🔗 https://t.me/zamaninbugunu"
MIN_GENERATED_CONTENT_CHARS = 80
_DATE_HEADER = re.compile(r"^\s*🕊️\s*Tarihte Bugün\s*\([^)]*\)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class PreparationServices:
    content: ContentService
    ai: AIService
    image: ImageService


@dataclass(frozen=True)
class EventRewrite:
    candidate: dict[str, object]
    blocks: tuple[str, ...]
    image_prompt: str | None
    source_evidence: EventSourceEvidenceData
    prepared_image: str | None = None


@dataclass(frozen=True)
class PreparedImage:
    url: str | None
    filename: str | None
    source: str


@dataclass(frozen=True)
class PreparedEvent:
    reservation: EventReservation
    threads: tuple[str, ...]
    telegram_text: str
    image: PreparedImage


def _first_page(candidate: dict[str, object]) -> dict[str, object]:
    return (candidate.get("pages") or [{}])[0]


def _source_url(candidate: dict[str, object]) -> str | None:
    source = select_event_source(candidate)
    return source.url if source else None


def _rewrite_request(candidate: dict[str, object], observed: datetime) -> EventRewriteRequest:
    year = candidate.get("year")
    request = EventRewriteRequest(
        original_text=candidate["text"],
        formatted_date=f"{observed.day}.{observed.month}" + (f".{year}" if year else ""),
        year=str(year) if year is not None else None,
        source_category=str(candidate["_category"]) if candidate.get("_category") else None,
        linked_titles=tuple(
            str((page.get("titles") or {}).get("canonical") or page.get("title") or "")
            for page in candidate.get("pages") or []
        ),
    )
    # Curated profiles retain their explicit source identity even without a usable extract.
    for page in candidate.get("pages") or []:
        url = ((page.get("content_urls") or {}).get("desktop") or {}).get("page")
        profiled = replace(request, source_title=page.get("title"), source_url=url,
                           source_context=page.get("extract"))
        if resolve_fact_profile(profiled):
            return replace(profiled, source_context=" ".join(get_relevant_source_sentences(profiled)) or None)
    source = select_event_summary(candidate)
    return replace(request, source_title=source.title, source_url=source.url,
                   source_context=source.context) if source else request


def _repeats_recent_event(candidate: dict[str, object], recent: list[tuple[str, int | None]]) -> bool:
    """Same source page and year as a post of the last days: the same event under another sentence."""
    year = str(candidate.get("year"))
    titles = {source.title.replace("_", " ").casefold() for source in
              (select_event_summary(candidate), select_event_source(candidate)) if source}
    return any(title.casefold() in titles and (recent_year is None or str(recent_year) == year)
               for title, recent_year in recent)


def _selection_stop_reason(candidates: list[dict[str, object]], used_texts: list[str]) -> tuple[str, int]:
    used_count = sum(1 for item in candidates if item.get("text") in used_texts)
    if not candidates:
        return "no_candidates", used_count
    if used_count == len(candidates):
        return "all_candidates_used", used_count
    return "selector_returned_none", used_count


def _title_for_url(candidate: dict[str, object], url: str) -> str:
    for page in candidate.get("pages") or []:
        if ((page.get("content_urls") or {}).get("desktop") or {}).get("page") == url:
            return str((page.get("titles") or {}).get("canonical") or page.get("title") or "")
    return ""


async def _prepared_rewrite(services: PreparationServices, history: HistoryRepository,
                            post: PreparedPost, candidates: list[dict[str, object]],
                            used_texts: list[str], observed: datetime) -> EventRewrite | None:
    """The hand-written post for this slot, when its event is still live, unused and passes its checks."""
    candidate = next((item for item in candidates if item.get("text") == post.event_text), None)
    if candidate is None or post.event_text in used_texts or await history.exists(post.event_text):
        logger.warning("Prepared post unused reason=event_unavailable slot={}", post.slot)
        return None
    request = _rewrite_request(candidate, observed)
    problem = prepared_problem(post, request, candidate)
    if problem:
        logger.warning("Prepared post unused reason={} slot={}", problem, post.slot)
        return None
    candidate["_topic_category"] = ContentService.classify_topic(str(candidate["text"]))
    title = _title_for_url(candidate, post.source_url)
    blocks = services.ai.accept_prepared(request, post.emoji, post.blocks, title, post.source_url)
    evidence = build_source_evidence(candidate, source_title=title, source_url=post.source_url,
                                     used_sentences=source_summary_sentences(request))
    logger.info("Prepared post used slot={}", post.slot)
    return EventRewrite(candidate, tuple(blocks), None, evidence, post.image_url)


async def _select_event(services: PreparationServices, history: HistoryRepository,
                        observed: datetime) -> EventRewrite:
    candidates = await services.content.fetch_events(observed.month, observed.day)
    used_texts = list(await history.get_todays_posts())
    services.content.recent_topics = list(await history.get_recent_topic_titles(days=7))
    fresh = [item for item in candidates if not _repeats_recent_event(item, services.content.recent_topics)]
    if len(fresh) < len(candidates):
        logger.info("Event candidates dropped reason=recent_repeat count={}", len(candidates) - len(fresh))
    candidates = fresh
    prepared, held_back = split_by_slot(load_prepared_posts(PREPARED_POSTS_PATH), observed)
    if prepared:
        rewrite = await _prepared_rewrite(services, history, prepared, candidates, used_texts, observed)
        if rewrite:
            return rewrite
    used_texts.extend(held_back)
    for attempt in range(5):
        candidate = await services.content.select_best_event(candidates, used_texts)
        if not candidate:
            reason, used_count = _selection_stop_reason(candidates, used_texts)
            logger.warning("Event selection stopped reason={} candidates={} used={}",
                reason, len(candidates), used_count)
            break
        if await history.exists(candidate["text"]):
            logger.info("Event candidate rejected reason=already_published attempt={}", attempt + 1)
            used_texts.append(candidate["text"])
            continue
        request = _rewrite_request(candidate, observed)
        blocks, _, image_prompt = await services.ai.rewrite_event_safe(request)
        output_length = sum(len(block) for block in blocks if isinstance(block, str))
        rejection = _rewrite_rejection(candidate, blocks, services.ai.last_generation_type)
        if rejection is None:
            logger.info("Prepared candidate={} generation={} validation={}", attempt + 1,
                services.ai.last_generation_type, services.ai.last_validation_reason)
            generation_type = services.ai.last_generation_type or "unknown"
            selected_source_url = getattr(services.ai, "last_source_url", None) or request.source_url
            selected_source_title = request.source_title if selected_source_url == request.source_url else None
            evidence = build_source_evidence(
                candidate,
                source_title=selected_source_title,
                source_url=selected_source_url,
                used_sentences=_used_source_sentences(request, generation_type),
            )
            return EventRewrite(candidate, tuple(blocks), image_prompt, evidence)
        logger.info("Event candidate rejected reason={} chars={} attempt={}",
            rejection, output_length, attempt + 1)
        used_texts.append(candidate["text"])
    else:
        logger.warning("Event selection stopped reason=attempt_limit candidates={} attempts=5", len(candidates))
    raise RuntimeError("No event candidate passed existing source/fallback guards")


def _rewrite_rejection(candidate: dict[str, object], blocks: list[str], generation_type: str | None) -> str | None:
    if not blocks or not any(isinstance(block, str) and block.strip() for block in blocks):
        return "empty_output"
    rendered = "\n".join(block.strip() for block in blocks if isinstance(block, str)).strip()
    body = _DATE_HEADER.sub("", rendered, count=1).strip()
    if not body:
        return "header_only"
    title_values = {
        str((page.get("titles") or {}).get("canonical") or page.get("title") or "").strip().casefold()
        for page in candidate.get("pages") or []
    }
    if body.casefold() in title_values or len(body.split()) < 3:
        return "title_only"
    if (generation_type or "").startswith("source_fallback:") and unattributed_loaded_terms(body):
        # The fallback copies source sentences verbatim; a side-taking term without attribution skips the event.
        return "loaded_term"
    if len("".join(blocks)) < MIN_GENERATED_CONTENT_CHARS:
        if (generation_type or "").startswith("source_fallback:"):
            return None
        return "below_minimum_length"
    return None


def _used_source_sentences(request: EventRewriteRequest, generation_type: str) -> tuple[str, ...]:
    if generation_type in ("ai_source_bound", "prepared"):
        return source_summary_sentences(request)
    if generation_type.startswith("source_fallback:") and not generation_type.endswith(":source_context"):
        return ()
    sentences = get_relevant_source_sentences(request)
    if not generation_type.endswith(":source_context"):
        return sentences
    excerpt = AIService._source_excerpt(sentences, settings.MAX_THREAD_LENGTH - len("Kaynak özeti: "))
    if not excerpt:
        return ()
    selected: list[str] = []
    for sentence in sentences[:2]:
        candidate_excerpt = " ".join((*selected, sentence))
        if len(candidate_excerpt) > len(excerpt):
            break
        selected.append(sentence)
    return tuple(selected)


# Conflict and politics events never use a flag, emblem, leader portrait or poster as the picture:
# a single side's symbol would take that side in a post that tells both sides' story.
CONFLICT_TOPICS = ("SAVAS_ASKERI", "SIYASET")
BLOCKED_IMAGE_KEYS = ("flag_of", "coat_of_arms", "emblem", "logo", "portrait", "poster", "propaganda")
_IMAGE_FIELDS = (("thumbnail", "wikipedia_thumbnail"), ("originalimage", "wikipedia_original"))


def is_blocked_image(url: str) -> bool:
    lowered = unquote(url).lower()
    return any(key in lowered for key in BLOCKED_IMAGE_KEYS)


_ROLE_WORDS = (
    r"(?:siyasetçi|politikacı|devlet adamı|cumhurbaşkanı?|başkanı?|başbakan[ıi]?|bakanı?|padişah[ıi]?|sultan[ıi]?|kral[ıi]?|"
    r"kraliçe(?:si)?|imparator(?:u|içe|içesi)?|general[i]?|mareşal[i]?|amiral[i]?|komutan[ıi]?|subay[ıi]?|asker|"
    r"lider[i]?|diktatör[ü]?|hükümdar[ıi]?|şah[ıi]?|halife(?:si)?|sadrazam[ıi]?|paşa|diplomat|devrimci)"
)
_DESCRIBED_LEADER = re.compile(rf"\b{_ROLE_WORDS}\W*$", re.IGNORECASE)  # "Bosnalı siyasetçi", not "... başkenti"
_NAMED_ROLE = re.compile(rf"\b{_ROLE_WORDS}\b", re.IGNORECASE)
_LIFE_DATES = re.compile(r"\((?:d|ö)\.\s")


def is_person_page(page: dict[str, object]) -> bool:
    """True when a linked page is about a single leader, so its picture shows one side."""
    description = re.sub(r"\([^)]*\)", "", str(page.get("description") or "")).strip()
    if description:
        return bool(_DESCRIBED_LEADER.search(description))
    opening = str(page.get("extract") or "")[:200]
    return bool(_LIFE_DATES.search(opening) or _NAMED_ROLE.search(opening.split(". ")[0]))


def _neutral_image(candidate: dict[str, object]) -> tuple[str, str] | None:
    """Maps first, then other photographs from any linked page; None when every image is a side's symbol.

    A birth or death is about its own person, so person pages are only skipped for other events.
    """
    own_person = candidate.get("_category") in ("births", "deaths")
    options = [
        (page[field]["source"], source)
        for page in candidate.get("pages") or [] for field, source in _IMAGE_FIELDS
        if page.get(field) and page[field].get("source") and not is_blocked_image(page[field]["source"])
        and (own_person or not is_person_page(page))
    ]
    options.sort(key=lambda option: "map" not in unquote(option[0]).lower())
    return options[0] if options else None


def _prepared_image(rewrite: EventRewrite) -> str | None:
    """The record's picture, unless it is off Wikimedia or breaks the conflict picture rules."""
    url = rewrite.prepared_image
    if not is_image_host(url):
        return None
    candidate = rewrite.candidate
    if candidate.get("_topic_category") not in CONFLICT_TOPICS:
        return url
    if is_blocked_image(url):
        return None
    if candidate.get("_category") not in ("births", "deaths") and any(
        url in {(page.get(field) or {}).get("source") for field, _ in _IMAGE_FIELDS}
        for page in candidate.get("pages") or [] if is_person_page(page)
    ):
        return None
    return url


def _choose_image(rewrite: EventRewrite) -> tuple[str | None, str]:
    topic = rewrite.candidate.get("_topic_category") or ContentService.classify_topic(str(rewrite.candidate["text"]))
    if topic in CONFLICT_TOPICS:
        neutral = _neutral_image(rewrite.candidate)
        return neutral if neutral else (None, "no_neutral_image")
    page = _first_page(rewrite.candidate)
    for field, source in (("thumbnail", "wikipedia_thumbnail"), ("originalimage", "wikipedia_original")):
        if page.get(field):
            return page[field]["source"], source
    if rewrite.image_prompt:
        prompt = quote(rewrite.image_prompt[:800]) + ".jpg"
        return f"https://image.pollinations.ai/prompt/{prompt}?width=1024&height=1024&model=flux&nologo=true", "ai_generated"
    excerpt = re.sub(r"[^a-zA-Z0-9\s]", "", rewrite.candidate["text"][:100])
    prompt = quote(f"historical painting of {excerpt}") + ".jpg"
    return f"https://image.pollinations.ai/prompt/{prompt}?width=1024&height=1024&model=flux&seed={random.randint(0,9999)}&nologo=true", "event_fallback"


def _image_size(filename: str | None) -> int | None:
    if filename is None:
        return None
    try:
        return Path(filename).stat().st_size
    except OSError as error:
        logger.warning("Downloaded image size unavailable ({})", type(error).__name__)
        return None


def _metadata(rewrite: EventRewrite, ai: AIService, image: PreparedImage) -> PostMetadata:
    source = select_event_source(rewrite.candidate)
    source_id = ai.last_source_id or (source.title if source else None)
    year = rewrite.candidate.get("year")
    return PostMetadata(event_year=str(year) if year is not None else None,
        source_url=ai.last_source_url or _source_url(rewrite.candidate),
        source_id=str(source_id) if source_id is not None else None,
        prompt_version=ai.prompt_version, ai_model=ai.last_generation_model,
        generation_type=ai.last_generation_type,
        language_format_validation_status=ai.last_language_format_status,
        source_fact_validation_status=ai.last_source_fact_status,
        selected_image_source=image.source, selected_image_url=image.url,
        selected_image_local_path=image.filename, selected_image_bytes=_image_size(image.filename))


D03_EXPERIMENT_ID = "D-03-single-vs-thread"


def d03_variant_for_slot(observed: datetime, enabled: bool) -> tuple[str | None, str | None]:
    """Deterministically alternate single/control per day and morning/evening slot."""
    if not enabled:
        return None, None
    slot = (observed.toordinal() + (0 if observed.hour < 14 else 1)) % 2
    return D03_EXPERIMENT_ID, "single" if slot == 0 else "control"


def collapse_to_single_block(blocks: tuple[str, ...], max_length: int) -> tuple[str, ...]:
    """Merge a thread into its first block, keeping the closing question if it fits."""
    if len(blocks) <= 1:
        return blocks
    first = blocks[0]
    question = blocks[-1].split("\n\n")[-1].strip()
    if question.endswith("?") and question not in first:
        merged = f"{first}\n\n{question}"
        if len(merged) <= max_length:
            first = merged
    return (first,)


_CARD_HEADER = re.compile(r"^\s*[^\w\s]*\s*Tarihte Bugün\s*\([^)]*\)\s*", re.IGNORECASE)
_TRAILING_HASHTAG = re.compile(r"\s*#tarih\s*$", re.IGNORECASE)
HISTORY_CARD_FILENAME = "temp_card.png"


def _strip_card_copy(text: str, drop_question: bool) -> str:
    """Remove the trailing #tarih and (optionally) a closing question paragraph."""
    text = _TRAILING_HASHTAG.sub("", text).strip()
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    if drop_question and paragraphs and paragraphs[-1].endswith("?"):
        paragraphs.pop()
    return _TRAILING_HASHTAG.sub("", "\n\n".join(paragraphs)).strip()


def extract_card_fields(blocks: tuple[str, ...]) -> tuple[str, str | None]:
    """Clean documentary copy for the card: (headline, optional context text)."""
    first = _CARD_HEADER.sub("", blocks[0] if blocks else "", count=1)
    # A lone paragraph that happens to be a question stays; a merged closing question is dropped.
    headline = _strip_card_copy(first, drop_question="\n\n" in first.strip())
    context = _strip_card_copy(blocks[1], drop_question=True) if len(blocks) >= 2 else ""
    return headline, context or None


async def _prepare_history_card(rewrite: EventRewrite, blocks: tuple[str, ...], raw_image: PreparedImage,
                                observed: datetime) -> PreparedImage:
    """Render the card for Telegram; host it on R2 for Threads when configured, else keep the raw URL."""
    if not settings.ENABLE_HISTORY_CARD:
        return raw_image
    try:
        candidate = rewrite.candidate
        headline, context = extract_card_fields(blocks)
        year = candidate.get("year")
        data = HistoryCardData(
            formatted_date=f"{observed.day}.{observed.month}" + (f".{year}" if year else ""),
            event_year=int(year) if str(year).lstrip("-").isdigit() else None,
            topic_category=str(candidate.get("_topic_category") or
                               ContentService.classify_topic(str(candidate["text"]))),
            headline=headline, context_text=context, photo_path=raw_image.filename,
            reference_year=observed.year)
        card_path = render_history_card(data, HISTORY_CARD_FILENAME)
    except Exception as error:  # a rendering problem must never block publication
        logger.warning("History card render failed ({}); using raw image", type(error).__name__)
        return raw_image
    if raw_image.filename and Path(raw_image.filename).resolve() != Path(card_path).resolve():
        try:
            Path(raw_image.filename).unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Raw image cleanup failed ({})", type(error).__name__)
    r2 = r2_config_from_settings(settings)
    if r2:
        digest = hashlib.sha256(headline.encode("utf-8")).hexdigest()[:8]
        key = f"cards/{observed.strftime('%Y/%m/%d')}/{observed.strftime('%H%M%S')}-{digest}.png"
        public_url = await upload_card_to_r2(card_path, key, r2)
        if public_url:
            return PreparedImage(public_url, str(card_path), f"history_card_r2:{raw_image.source}")
    return PreparedImage(raw_image.url, str(card_path), f"history_card_local:{raw_image.source}")


async def prepare_event(services: PreparationServices, history: HistoryRepository,
                        observed: datetime) -> PreparedEvent:
    """Prepare existing guarded content/media without making social publication calls."""
    rewrite = await _select_event(services, history, observed)
    url = _prepared_image(rewrite)
    image = PreparedImage(url, await services.image.download_image(url) if url else None, "prepared")
    if image.filename is None:
        url, image_source = _choose_image(rewrite)
        image = PreparedImage(url, await services.image.download_image(url) if url else None, image_source)
    blocks = tuple(block if len(block) <= settings.MAX_THREAD_LENGTH else
        block[:settings.MAX_THREAD_LENGTH - 3] + "..." for block in rewrite.blocks)[:3]
    # Render before D-03 collapses the thread so the card keeps the ARKA PLAN context block.
    image = await _prepare_history_card(rewrite, blocks, image, observed)
    exp_id, variant = d03_variant_for_slot(observed, settings.EXPERIMENT_D03_ENABLED)
    if variant == "single":
        blocks = collapse_to_single_block(blocks, settings.MAX_THREAD_LENGTH)
    threads = blocks
    metadata = _metadata(rewrite, services.ai, image)
    metadata = replace(metadata, published_text="\n\n".join(threads))
    if exp_id is not None:
        metadata = replace(metadata, experiment_id=exp_id, variant=variant)
    candidate = rewrite.candidate
    reservation = EventReservation(text=candidate["text"], category=candidate.get("_category"),
        legacy_tweet_id="RESERVED", topic_category=candidate.get("_topic_category") or
        ContentService.classify_topic(candidate["text"]), metadata=metadata,
        source_evidence=rewrite.source_evidence)
    return PreparedEvent(reservation, threads, "\n\n".join(blocks + (TELEGRAM_FOOTER,)), image)
