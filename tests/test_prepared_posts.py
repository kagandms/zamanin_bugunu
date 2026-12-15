"""A hand-written record decides one slot's event, text and picture; anything wrong falls back."""
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import src.event_preparation as preparation
from src.prepared_posts import PREPARED_POSTS_PATH, load_prepared_posts, split_by_slot
from src.publication_policy import ISTANBUL
from src.services.ai_service import AIService

MORNING = datetime(2026, 12, 16, 9, 10, tzinfo=ISTANBUL)
EVENT = "Ankara Antlaşması imzalandı."
URL = "https://tr.wikipedia.org/wiki/Ankara_Antla%C5%9Fmas%C4%B1"
IMAGE = "https://upload.wikimedia.org/signing.jpg"


def _candidate(text: str = EVENT) -> dict[str, object]:
    return {"text": text, "year": 1921, "_category": "events", "pages": [{
        "title": "Ankara Antlaşması", "extract": "Ankara Antlaşması, 1921'de TBMM ile Fransa arasında imzalandı.",
        "content_urls": {"desktop": {"page": URL}},
    }]}


def _record(**changes: object) -> dict[str, object]:
    return {"date": "2026-12-16", "slot": "morning", "event_text": EVENT, "year": 1921, "source_url": URL,
            "blocks": ["Ankara Antlaşması, TBMM ile Fransa arasında 1921'de imzalandı."],
            "image_url": IMAGE, **changes}


class History:
    def __init__(self, published: tuple[str, ...] = ()) -> None:
        self.published = published

    async def get_recent_topic_titles(self, days: int = 7) -> list[tuple[str, int | None]]:
        return []

    async def get_todays_posts(self) -> list[str]:
        return []

    async def exists(self, text: str) -> bool:
        return text in self.published


def _setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, records: object,
           items: list[dict[str, object]]) -> preparation.PreparationServices:
    path = tmp_path / "posts.json"
    path.write_text(json.dumps(records), encoding="utf-8")
    monkeypatch.setattr(preparation, "PREPARED_POSTS_PATH", path)
    ai = AIService()
    ai.last_generation_type = "source_fallback:test:structured"
    ai.rewrite_event_safe = AsyncMock(return_value=(["Normal akışın ürettiği metin burada duruyor."], [], None))
    content = SimpleNamespace(
        fetch_events=AsyncMock(return_value=items),
        select_best_event=AsyncMock(side_effect=lambda found, used: next(
            (item for item in found if item["text"] not in used), None)),
    )
    return preparation.PreparationServices(content, ai, SimpleNamespace())


@pytest.mark.asyncio
async def test_record_for_the_slot_picks_event_text_and_picture(monkeypatch, tmp_path) -> None:
    services = _setup(monkeypatch, tmp_path, [_record()], [_candidate("Başka bir olay oldu."), _candidate()])

    result = await preparation._select_event(services, History(), MORNING)

    assert result.candidate["text"] == EVENT  # history stores the source sentence, so dedup is unchanged
    assert result.blocks == (
        "🕊️ Tarihte Bugün (16.12.1921)\n\nAnkara Antlaşması, TBMM ile Fransa arasında 1921'de imzalandı. #tarih",)
    assert result.prepared_image == IMAGE
    assert services.ai.last_generation_type == "prepared"
    services.ai.rewrite_event_safe.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "published"), [
    ({"date": "2026-12-17"}, ()),
    ({"slot": "evening", "event_text": "Yok"}, ()),
    ({"year": 1922}, ()),
    ({"blocks": ["Ankara Antlaşması 1925 yılında imzalandı."]}, ()),
    ({"blocks": ["Bunu biliyor muydunuz?"]}, ()),
    ({}, (EVENT,)),
])
async def test_wrong_or_used_record_falls_back_to_the_normal_flow(monkeypatch, tmp_path, changes, published) -> None:
    services = _setup(monkeypatch, tmp_path, [_record(**changes)], [_candidate("Başka bir olay oldu."), _candidate()])

    result = await preparation._select_event(services, History(published), MORNING)

    assert result.blocks == ("Normal akışın ürettiği metin burada duruyor.",)


@pytest.mark.asyncio
async def test_normal_flow_leaves_the_evening_event_for_the_evening(monkeypatch, tmp_path) -> None:
    services = _setup(monkeypatch, tmp_path, [_record(slot="evening")], [_candidate(), _candidate("Başka olay oldu.")])

    result = await preparation._select_event(services, History(), MORNING)

    assert result.candidate["text"] == "Başka olay oldu."


def test_broken_file_or_record_is_ignored(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert load_prepared_posts(broken) == ()
    broken.write_text(json.dumps([{"date": "2026-12-16"}, _record()]), encoding="utf-8")
    assert len(load_prepared_posts(broken)) == 1
    assert load_prepared_posts(tmp_path / "missing.json") == ()


def test_repository_file_is_valid_and_has_one_record_per_slot() -> None:
    records = json.loads(PREPARED_POSTS_PATH.read_text(encoding="utf-8"))
    posts = load_prepared_posts(PREPARED_POSTS_PATH)
    assert len(posts) == len(records)
    assert len({(post.date, post.slot) for post in posts}) == len(posts)
    assert split_by_slot(posts, datetime(2026, 12, 16, 3, 0, tzinfo=ISTANBUL)) == (None, [])


@pytest.mark.parametrize(("url", "allowed"), [(IMAGE, True), ("https://thumb.wikimedia.org/x.jpg", True),
                                              ("https://example.com/x.jpg", False),
                                              ("http://upload.wikimedia.org/x.jpg", False)])
def test_prepared_picture_must_be_on_wikimedia(url: str, allowed: bool) -> None:
    rewrite = preparation.EventRewrite(_candidate(), (), None, None, url)
    assert (preparation._prepared_image(rewrite) == url) is allowed


def test_event_day_in_the_text_is_not_an_invented_number() -> None:
    from src.prepared_posts import prepared_problem
    from src.services.content_guard import EventRewriteRequest
    candidate = _candidate()
    request = EventRewriteRequest(EVENT, "16.12.1921", "1921")
    base = {"date": "2026-12-16", "slot": "morning", "event_text": EVENT, "year": "1921", "source_url": URL}
    from src.prepared_posts import PreparedPost
    same_day = PreparedPost(**base, blocks=("Ankara Antlaşması 16 Aralık 1921'de imzalandı.",))
    other_day = PreparedPost(**base, blocks=("Ankara Antlaşması 17 Aralık 1921'de imzalandı.",))
    assert prepared_problem(same_day, request, candidate) is None
    assert prepared_problem(other_day, request, candidate) == "unsupported_number"


def test_every_repository_record_is_well_formed_offline() -> None:
    """Live checks (source text, numbers, names) run at publication; these hold without a network."""
    from datetime import date
    from urllib.parse import urlsplit
    from src.prepared_posts import (
        MAX_CONTEXT_CHARS, MAX_HEADLINE_CHARS, is_image_host,
    )
    from src.publication_policy import is_noon_day
    from src.services.ai_service import EMOJI_CHOICES

    for post in load_prepared_posts(PREPARED_POSTS_PATH):
        day = date.fromisoformat(post.date)
        assert post.slot in ("morning", "noon", "evening")
        assert post.slot != "noon" or is_noon_day(day), post
        assert post.emoji in EMOJI_CHOICES
        assert urlsplit(post.source_url).hostname == "tr.wikipedia.org"
        assert post.image_url is None or is_image_host(post.image_url)
        assert 1 <= len(post.blocks) <= 2
        assert len(post.blocks[0]) <= MAX_HEADLINE_CHARS
        assert len(post.blocks[-1]) <= (MAX_CONTEXT_CHARS if len(post.blocks) == 2 else MAX_HEADLINE_CHARS)
        assert not any("?" in block for block in post.blocks), "no closing question in any record"
