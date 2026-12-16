"""End-to-end tests for multi-part Threads chains, 4279009 propagation retries, and DB persistence."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.services.threads_service as threads_module
from src.data.database import migrate_db
from src.data.models import EventReservation, PostMetadata
from src.data.repository import HistoryRepository
from src.event_preparation import PreparedEvent, PreparedImage
from src.platform_publication import PublicationAdapters, PublicationContext, _publish_threads
from src.services.threads_service import (
    META_PROPAGATION_RETRY_DELAYS,
    ThreadPublishCallbacks,
    ThreadsService,
)


def _json_response(status_code: int, payload: dict[str, object]) -> httpx.Response:
    return httpx.Response(status_code, json=payload, request=httpx.Request("POST", "https://graph.threads.net/v1.0"))


def _service() -> ThreadsService:
    service = ThreadsService.__new__(ThreadsService)
    service.access_token = "test-token"
    service.user_id = "user-42"
    service.api_url = "https://graph.threads.net/v1.0"
    return service


@pytest.mark.asyncio
async def test_post_thread_publishes_full_three_part_chain_over_http(monkeypatch: pytest.MonkeyPatch) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr(threads_module.asyncio, "sleep", sleep_mock)
    monkeypatch.setattr(threads_module.settings, "DRY_RUN", False)

    create_payloads: list[dict[str, str]] = []
    publish_ids: list[str] = []
    container_seq = iter(["c-0", "c-1", "c-2"])
    post_seq = iter(["p-0", "p-1", "p-2"])
    status_polls: dict[str, int] = {}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, url: str, data: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            payload = dict(data or {})
            if url.endswith("/threads"):
                create_payloads.append(payload)
                return _json_response(200, {"id": next(container_seq)})
            if url.endswith("/threads_publish"):
                publish_ids.append(payload["creation_id"])
                return _json_response(200, {"id": next(post_seq)})
            raise AssertionError(f"Unexpected POST URL: {url}")

        async def get(self, url: str, params: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            if "fields=status" in url:
                cid = url.split("/")[-1].split("?")[0]
                status_polls[cid] = status_polls.get(cid, 0) + 1
                state = "IN_PROGRESS" if cid == "c-0" and status_polls[cid] == 1 else "FINISHED"
                return _json_response(200, {"status": state})
            if params and params.get("fields") == "timestamp":
                return _json_response(200, {"timestamp": "2026-12-16T06:08:10+0000"})
            raise AssertionError(f"Unexpected GET URL: {url}")

    monkeypatch.setattr(threads_module.httpx, "AsyncClient", FakeClient)

    published_events: list[tuple[int, str | None, str | None]] = []
    refined_events: list[tuple[int, str | None]] = []

    async def on_pub(part) -> None:
        published_events.append((part.part_index, part.external_id, part.parent_external_id))

    async def on_ref(part) -> None:
        refined_events.append((part.part_index, part.published_at_source))

    result = await _service().post_thread(
        [
            "🏛️ Tarihte Bugün (16.12.1989)\n\nRomanya'da devrim başladı. #tarih",
            "Gösteriler kısa sürede Bükreş'e yayıldı.",
            "Süreç sonunda yönetim değişti.",
        ],
        image_url="https://cdn.example.com/card.png",
        callbacks=ThreadPublishCallbacks(on_part_published=on_pub, on_part_timestamp_refined=on_ref),
    )

    assert result.status == "published"
    assert result.main_post_id == "p-0"
    assert len(result.parts) == 3
    assert publish_ids == ["c-0", "c-1", "c-2"]

    # Part 0: IMAGE root with topic_tag, no reply_to_id, inline #tarih removed
    assert create_payloads[0]["media_type"] == "IMAGE"
    assert create_payloads[0]["image_url"] == "https://cdn.example.com/card.png"
    assert create_payloads[0]["topic_tag"] == "Tarih"
    assert "reply_to_id" not in create_payloads[0]
    assert "#tarih" not in create_payloads[0]["text"]

    # Part 1 & 2: TEXT replies chained to previous external_id, without topic_tag or image_url
    assert create_payloads[1]["media_type"] == "TEXT"
    assert create_payloads[1]["reply_to_id"] == "p-0"
    assert "topic_tag" not in create_payloads[1]
    assert "image_url" not in create_payloads[1]

    assert create_payloads[2]["media_type"] == "TEXT"
    assert create_payloads[2]["reply_to_id"] == "p-1"

    assert published_events == [(0, "p-0", None), (1, "p-1", "p-0"), (2, "p-2", "p-1")]
    assert refined_events == [
        (0, "threads_media_timestamp"),
        (1, "threads_media_timestamp"),
        (2, "threads_media_timestamp"),
    ]


@pytest.mark.asyncio
async def test_reply_container_creation_retries_4279009_with_backoff_and_completes_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr(threads_module.asyncio, "sleep", sleep_mock)
    monkeypatch.setattr(threads_module.settings, "DRY_RUN", False)

    reply_create_attempts = 0
    err_4279009 = {
        "error": {
            "type": "OAuthException",
            "code": 24,
            "error_subcode": 4279009,
            "message": "The requested resource does not exist",
        }
    }

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, url: str, data: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            nonlocal reply_create_attempts
            payload = dict(data or {})
            if url.endswith("/threads"):
                if "reply_to_id" not in payload:
                    return _json_response(200, {"id": "c-root"})
                reply_create_attempts += 1
                if reply_create_attempts <= 2:
                    return _json_response(400, err_4279009)
                return _json_response(200, {"id": "c-reply"})
            if url.endswith("/threads_publish"):
                return _json_response(200, {"id": "p-root" if payload["creation_id"] == "c-root" else "p-reply"})
            raise AssertionError(url)

        async def get(self, url: str, params: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            if "fields=status" in url:
                return _json_response(200, {"status": "FINISHED"})
            return _json_response(200, {"timestamp": "2026-12-16T06:08:10+0000"})

    monkeypatch.setattr(threads_module.httpx, "AsyncClient", FakeClient)

    result = await _service().post_thread(["Ana gönderi #tarih", "İkinci parça yanıtı."])

    assert result.status == "published"
    assert [p.external_id for p in result.parts] == ["p-root", "p-reply"]
    assert result.parts[1].parent_external_id == "p-root"
    assert reply_create_attempts == 3
    assert [call.args[0] for call in sleep_mock.await_args_list] == [5, 10]


@pytest.mark.asyncio
async def test_publish_4279009_retries_three_times_5_10_20_before_succeeding_or_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr(threads_module.asyncio, "sleep", sleep_mock)
    service = _service()
    err = (None, False, 'publish_rejected:{"code": 24, "error_subcode": 4279009}')
    publish_mock = AsyncMock(side_effect=[err, err, err, ("p-reply", False, None)])
    monkeypatch.setattr(service, "_publish_container", publish_mock)

    readiness = SimpleNamespace(is_ready=True, status="ready", error_detail=None)
    _, post_id, is_uncertain, error = await service._publish_container_when_ready("c-reply", readiness=readiness)

    assert post_id == "p-reply"
    assert is_uncertain is False
    assert error is None
    assert publish_mock.await_count == 4
    assert [call.args[0] for call in sleep_mock.await_args_list] == list(META_PROPAGATION_RETRY_DELAYS)

    # Exhausting all 3 retries returns the rejection cleanly without looping forever.
    sleep_mock.reset_mock()
    always_fail = AsyncMock(return_value=err)
    monkeypatch.setattr(service, "_publish_container", always_fail)
    _, post_id2, _, error2 = await service._publish_container_when_ready("c-reply", readiness=readiness)
    assert post_id2 is None
    assert error2 == err[2]
    assert always_fail.await_count == 4
    assert [call.args[0] for call in sleep_mock.await_args_list] == list(META_PROPAGATION_RETRY_DELAYS)


@pytest.mark.asyncio
async def test_non_4279009_reply_rejection_does_not_retry_and_preserves_partial_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr(threads_module.asyncio, "sleep", sleep_mock)
    monkeypatch.setattr(threads_module.settings, "DRY_RUN", False)

    reply_attempts = 0

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, url: str, data: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            nonlocal reply_attempts
            payload = dict(data or {})
            if url.endswith("/threads"):
                if "reply_to_id" not in payload:
                    return _json_response(200, {"id": "c-root"})
                reply_attempts += 1
                return _json_response(400, {"error": {"code": 100, "error_subcode": 999, "message": "Invalid param"}})
            if url.endswith("/threads_publish"):
                return _json_response(200, {"id": "p-root"})
            raise AssertionError(url)

        async def get(self, url: str, params: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            if "fields=status" in url:
                return _json_response(200, {"status": "FINISHED"})
            return _json_response(200, {"timestamp": "2026-12-16T06:08:10+0000"})

    monkeypatch.setattr(threads_module.httpx, "AsyncClient", FakeClient)

    result = await _service().post_thread(["Ana gönderi #tarih", "İkinci parça."])

    assert result.status == "partial"
    assert result.main_post_id == "p-root"
    assert len(result.parts) == 1
    assert reply_attempts == 1
    sleep_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_publish_threads_persists_full_chain_to_sqlite(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(threads_module.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(threads_module.settings, "DRY_RUN", False)

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'chain.db'}"
    test_engine = create_async_engine(db_url)
    await migrate_db(test_engine)
    session_factory = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)

    container_seq = iter(["c-0", "c-1"])
    post_seq = iter(["th-100", "th-101"])

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, url: str, data: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            if url.endswith("/threads"):
                return _json_response(200, {"id": next(container_seq)})
            if url.endswith("/threads_publish"):
                return _json_response(200, {"id": next(post_seq)})
            raise AssertionError(url)

        async def get(self, url: str, params: dict[str, str] | None = None, **kwargs: object) -> httpx.Response:
            if "fields=status" in url:
                return _json_response(200, {"status": "FINISHED"})
            return _json_response(200, {"timestamp": "2026-12-16T06:08:10+0000"})

    monkeypatch.setattr(threads_module.httpx, "AsyncClient", FakeClient)

    async with session_factory() as session:
        history = HistoryRepository(session)
        reservation = EventReservation(
            text="Ankara Antlaşması imzalandı.",
            category="events",
            legacy_tweet_id="RESERVED",
            topic_category="SIYASET",
            metadata=PostMetadata(event_year="1921", generation_type="prepared"),
            source_evidence=None,
        )
        event_id = await history.reserve_event(reservation)
        pub_id = await history.reserve_publication(event_id, "threads")

        prepared = PreparedEvent(
            reservation=reservation,
            threads=(
                "🏛️ Tarihte Bugün (20.10.1921)\n\nAnkara Antlaşması imzalandı. #tarih",
                "Antlaşma TBMM ile Fransa arasında güney sınırını belirledi.",
            ),
            telegram_text="unused",
            image=PreparedImage("https://cdn.example.com/card.png", None, "history_card_r2"),
        )
        gate = SimpleNamespace(is_open=AsyncMock(return_value=True))
        context = PublicationContext(
            history=history,
            gate=gate,
            adapters=PublicationAdapters(telegram=None, threads=_service(), telegram_ready=False, threads_ready=True),
        )

        ok = await _publish_threads(prepared, context, pub_id)
        assert ok is True

        pub_row = (await session.execute(
            text("SELECT status, error_detail FROM platform_publications WHERE id = :id"), {"id": pub_id}
        )).fetchone()
        assert pub_row == ("published", None)

        parts = (await session.execute(
            text(
                "SELECT part_index, external_id, parent_external_id, media_type, is_main, status "
                "FROM publication_parts WHERE publication_id = :id ORDER BY part_index ASC"
            ),
            {"id": pub_id},
        )).fetchall()
        assert parts == [
            (0, "th-100", None, "IMAGE", 1, "published"),
            (1, "th-101", "th-100", "TEXT", 0, "published"),
        ]
    await test_engine.dispose()
