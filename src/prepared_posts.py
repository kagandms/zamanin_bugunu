"""Hand-written posts that pick the event, text and picture of one publication slot.

A record is used only while it still matches the live source and passes the checks below;
otherwise publication continues with the normal selection and generation flow.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from src.core.logger import logger
from src.publication_policy import find_open_window
from src.services.calendar_guard import check_calendar_consistency, parse_formatted_date
from src.services.content_guard import (
    EventRewriteRequest, _unsupported_names, _unsupported_numbers, detect_ai_cliches, unattributed_loaded_terms,
)

PREPARED_POSTS_PATH = Path(__file__).resolve().parent.parent / "prepared" / "posts.json"
MAX_HEADLINE_CHARS = 200  # longer texts are cut with "…" on the history card
MAX_CONTEXT_CHARS = 260
_MONTHS = ("ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık")
IMAGE_HOSTS = frozenset({"upload.wikimedia.org", "thumb.wikimedia.org"})


@dataclass(frozen=True)
class PreparedPost:
    date: str
    slot: str
    event_text: str
    year: str
    source_url: str
    blocks: tuple[str, ...]
    emoji: str = ""
    image_url: str | None = None


def load_prepared_posts(path: Path) -> tuple[PreparedPost, ...]:
    """Read the file; a broken file or record is skipped with a warning, never fatal."""
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as error:
        logger.warning("Prepared posts unreadable ({})", type(error).__name__)
        return ()
    posts: list[PreparedPost] = []
    for index, record in enumerate(records if isinstance(records, list) else []):
        try:
            posts.append(PreparedPost(
                date=str(record["date"]), slot=str(record["slot"]), event_text=str(record["event_text"]),
                year=str(record["year"]), source_url=str(record["source_url"]),
                blocks=tuple(str(block).strip() for block in record["blocks"]),
                emoji=str(record.get("emoji") or ""), image_url=record.get("image_url") or None,
            ))
        except (KeyError, TypeError, AttributeError):
            logger.warning("Prepared post skipped index={} reason=incomplete_record", index)
    return tuple(posts)


def split_by_slot(
    posts: tuple[PreparedPost, ...], observed: datetime,
) -> tuple[PreparedPost | None, list[str]]:
    """The record for the open slot, and the event texts kept back for today's other slots."""
    if observed.tzinfo is None:
        return None, []
    window = find_open_window(observed)
    if window is None:
        return None, []
    today = [post for post in posts if post.date == window.local_day]
    current = next((post for post in today if post.slot == window.key), None)
    return current, [post.event_text for post in today if post.slot != window.key]


def prepared_problem(post: PreparedPost, request: EventRewriteRequest, candidate: dict[str, object]) -> str | None:
    """Why this record must not be published, or None. Evidence is the event and its linked page extracts."""
    pages = candidate.get("pages") or []
    urls = {((page.get("content_urls") or {}).get("desktop") or {}).get("page") for page in pages}
    if str(candidate.get("year")) != post.year or post.source_url not in urls:
        return "source_changed"
    if not 1 <= len(post.blocks) <= 2 or not all(post.blocks):
        return "block_count"
    if len(post.blocks[0]) > MAX_HEADLINE_CHARS or len(post.blocks[-1]) > (
        MAX_CONTEXT_CHARS if len(post.blocks) == 2 else MAX_HEADLINE_CHARS
    ):
        return "too_long"
    if any(block.endswith("?") for block in post.blocks):
        return "closing_question"
    evidence = " ".join([request.original_text, request.year or "",
                         *(str(page.get("extract") or "") for page in pages)])
    text = _without_event_date("\n".join(post.blocks), post.date)
    if _unsupported_numbers(text, evidence):
        return "unsupported_number"
    if _unsupported_names(text, evidence):
        return "unsupported_name"
    if unattributed_loaded_terms(text):
        return "loaded_term"
    if detect_ai_cliches(text, evidence):
        return "ai_cliche"
    if check_calendar_consistency("\n".join(post.blocks), parse_formatted_date(request.formatted_date)):
        return "calendar_mismatch"
    return None


def _without_event_date(text: str, iso_date: str) -> str:
    """The publication day is the event's day: "16 Aralık" on 16 December is not an invented number."""
    _, month, day = (int(part) for part in iso_date.split("-"))
    return re.sub(rf"\b{day}\s+{_MONTHS[month - 1]}\b", "", text, flags=re.IGNORECASE)


def is_image_host(url: str | None) -> bool:
    return bool(url) and urlsplit(url).scheme == "https" and urlsplit(url).hostname in IMAGE_HOSTS
