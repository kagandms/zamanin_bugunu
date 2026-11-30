from __future__ import annotations

import hashlib
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from src import event_preparation
from src.event_preparation import (
    EventRewrite, PreparationServices, PreparedImage, _prepare_history_card, extract_card_fields, prepare_event,
)
from src.services.card_hosting import R2Config
from tests.test_event_preparation import HistoryStub

HEADER = "🕊️ Tarihte Bugün (22.10.1921)"
QUESTION = "Sizce bu antlaşma neyi değiştirdi?"
OBSERVED = datetime(2026, 10, 22, 9, 5, 7)  # even ordinal+morning combos are asserted via settings below


def test_extract_one_part_strips_header_hashtag_and_merged_question() -> None:
    headline, context = extract_card_fields((f"{HEADER}\n\nAnkara Antlaşması imzalandı.\n\n{QUESTION}\n\n#tarih",))
    assert headline == "Ankara Antlaşması imzalandı."
    assert context is None


def test_extract_keeps_lone_question_and_strips_plain_hashtag() -> None:
    headline, _ = extract_card_fields((f"{HEADER}\n\nBu olay neden önemliydi? #tarih",))
    assert headline == "Bu olay neden önemliydi?"


def test_extract_two_part_context_without_question_or_hashtag() -> None:
    blocks = (f"{HEADER}\n\nAnkara Antlaşması imzalandı.", f"ARKA PLAN: Savaş sonrası süreç.\n\n{QUESTION}\n\n#tarih")
    headline, context = extract_card_fields(blocks)
    assert headline == "Ankara Antlaşması imzalandı."
    assert context == "ARKA PLAN: Savaş sonrası süreç."


def test_extract_context_none_when_only_question() -> None:
    assert extract_card_fields(("Olay.", QUESTION))[1] is None


def _rewrite(blocks: tuple[str, ...]) -> EventRewrite:
    candidate = {"text": "Ankara Antlaşması imzalandı.", "year": 1921, "_topic_category": "SIYASET",
                 "pages": [{"title": "Ankara Antlaşması"}]}
    return EventRewrite(candidate, blocks, None, SimpleNamespace())


def _raw(tmp_path) -> PreparedImage:
    path = tmp_path / "temp_image.jpg"
    Image.new("RGB", (640, 480), (90, 120, 160)).save(path)
    return PreparedImage("https://upload.example/raw.jpg", str(path), "wikipedia_thumbnail")


@pytest.fixture()
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME",
                 "R2_PUBLIC_BASE_URL"):
        monkeypatch.setattr(event_preparation.settings, name, None)
    monkeypatch.setattr(event_preparation.settings, "ENABLE_HISTORY_CARD", True)
    return tmp_path


BLOCKS = (f"{HEADER}\n\nAnkara Antlaşması imzalandı.", "ARKA PLAN: Savaş sonrası süreç.\n\n" + QUESTION)


@pytest.mark.asyncio
async def test_disabled_returns_raw_image_untouched(workdir, monkeypatch) -> None:
    monkeypatch.setattr(event_preparation.settings, "ENABLE_HISTORY_CARD", False)
    raw = _raw(workdir)
    assert await _prepare_history_card(_rewrite(BLOCKS), BLOCKS, raw, OBSERVED) is raw
    assert not (workdir / "temp_card.png").exists()


@pytest.mark.asyncio
async def test_local_card_for_telegram_and_raw_url_for_threads(workdir) -> None:
    raw = _raw(workdir)
    result = await _prepare_history_card(_rewrite(BLOCKS), BLOCKS, raw, OBSERVED)
    assert result.url == raw.url
    assert result.source == "history_card_local:wikipedia_thumbnail"
    with Image.open(result.filename) as card:
        assert card.format == "PNG" and card.size == (1080, 1350)
    assert not (workdir / "temp_image.jpg").exists()  # raw download cleaned up


@pytest.mark.asyncio
async def test_r2_upload_failure_falls_back_to_local(workdir, monkeypatch) -> None:
    for name, value in (("R2_ACCOUNT_ID", "a"), ("R2_ACCESS_KEY_ID", "k"), ("R2_SECRET_ACCESS_KEY", "s"),
                        ("R2_BUCKET_NAME", "b"), ("R2_PUBLIC_BASE_URL", "https://cards.example.com")):
        monkeypatch.setattr(event_preparation.settings, name, value)
    monkeypatch.setattr(event_preparation, "upload_card_to_r2", AsyncMock(return_value=None))
    raw = _raw(workdir)
    result = await _prepare_history_card(_rewrite(BLOCKS), BLOCKS, raw, OBSERVED)
    assert result.url == raw.url and result.source.startswith("history_card_local:")


@pytest.mark.asyncio
async def test_r2_card_for_both_platforms(workdir, monkeypatch) -> None:
    for name, value in (("R2_ACCOUNT_ID", "a"), ("R2_ACCESS_KEY_ID", "k"), ("R2_SECRET_ACCESS_KEY", "s"),
                        ("R2_BUCKET_NAME", "b"), ("R2_PUBLIC_BASE_URL", "https://cards.example.com")):
        monkeypatch.setattr(event_preparation.settings, name, value)
    upload = AsyncMock(return_value="https://cards.example.com/x.png")
    monkeypatch.setattr(event_preparation, "upload_card_to_r2", upload)
    result = await _prepare_history_card(_rewrite(BLOCKS), BLOCKS, _raw(workdir), OBSERVED)
    assert result.url == "https://cards.example.com/x.png"
    assert result.source == "history_card_r2:wikipedia_thumbnail"
    with Image.open(result.filename) as card:
        assert card.size == (1080, 1350)
    path, key, config = upload.await_args.args
    digest = hashlib.sha256("Ankara Antlaşması imzalandı.".encode("utf-8")).hexdigest()[:8]
    assert key == f"cards/2026/10/22/090507-{digest}.png"
    assert isinstance(config, R2Config) and config.bucket_name == "b"


@pytest.mark.asyncio
async def test_render_failure_falls_back_to_raw_image(workdir, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise ValueError("render broke")
    monkeypatch.setattr(event_preparation, "render_history_card", boom)
    raw = _raw(workdir)
    assert await _prepare_history_card(_rewrite(BLOCKS), BLOCKS, raw, OBSERVED) is raw


@pytest.mark.asyncio
async def test_d03_single_collapses_threads_but_card_keeps_context(workdir, monkeypatch) -> None:
    monkeypatch.setattr(event_preparation.settings, "EXPERIMENT_D03_ENABLED", True)
    monkeypatch.setattr(event_preparation, "d03_variant_for_slot",
                        lambda observed, enabled: ("D-03-single-vs-thread", "single"))
    seen: list[tuple[str, ...]] = []
    real = event_preparation._prepare_history_card

    async def spy(rewrite, blocks, raw_image, observed):
        seen.append(blocks)
        return await real(rewrite, blocks, raw_image, observed)

    monkeypatch.setattr(event_preparation, "_prepare_history_card", spy)
    raw = _raw(workdir)
    ai = SimpleNamespace(
        rewrite_event_safe=AsyncMock(return_value=(list(BLOCKS), [], None)),
        last_generation_type="ai_source_bound", last_validation_reason=None, last_source_url=None,
        last_source_id=None, prompt_version="t", last_generation_model="m",
        last_language_format_status="ok", last_source_fact_status="ok")
    content = SimpleNamespace(
        fetch_events=AsyncMock(return_value=[_rewrite(BLOCKS).candidate]),
        select_best_event=AsyncMock(return_value=_rewrite(BLOCKS).candidate))
    image = SimpleNamespace(download_image=AsyncMock(return_value=raw.filename))
    prepared = await prepare_event(PreparationServices(content, ai, image), HistoryStub(), OBSERVED)

    assert len(seen) == 1 and len(seen[0]) == 2  # card saw both blocks before collapse
    assert extract_card_fields(seen[0])[1] == "ARKA PLAN: Savaş sonrası süreç."
    assert len(prepared.threads) == 1
    assert prepared.image.source.startswith("history_card_local:")
