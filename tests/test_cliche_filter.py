"""AI cliché guard: reject generic LLM tropes unless verbatim in source evidence."""
from __future__ import annotations

import pytest

from src.prepared_posts import PREPARED_POSTS_PATH, PreparedPost, load_prepared_posts, prepared_problem
from src.services.ai_service import AIService
from src.services.content_guard import (
    EventRewriteRequest,
    detect_ai_cliches,
    resolve_fact_profile,
    validate_event_content,
    validate_source_bound_content,
)
from tests.test_source_bound_generation import (
    ANKARA_SUMMARY,
    ANKARA_TEXT,
    GOOD_BLOCK_ONE,
    GOOD_QUESTION,
    _body,
    _request,
    _use_scripted_responses,
)


@pytest.mark.parametrize("text", [
    "Tarihin tozlu sayfalarında kalan Ankara Antlaşması 1921'de imzalandı.",
    "TBMM ile Fransa arasındaki antlaşma tarihe altın harflerle yazıldı.",
    "Bu karar tarihin akışını değiştirdi ve bölgeyi etkiledi.",
    "Ankara Antlaşması yeni bir dönemin kapılarını araladı.",
    "Bu gelişme gerçeği gözler önüne serdi.",
    "Ailenizde bu günün hatırasını anlatan oldu mu?",
])
def test_banned_ai_cliches_are_detected(text: str) -> None:
    assert detect_ai_cliches(text) != ()


def test_clean_documentary_copy_has_no_cliche_hits() -> None:
    assert detect_ai_cliches(GOOD_BLOCK_ONE, ANKARA_SUMMARY) == ()


def test_verbatim_source_phrase_is_exempt_from_cliche_rejection() -> None:
    source = 'Dönemin gazetesi anlaşmayı "tarihe damga vuran" bir gelişme olarak yazdı.'
    generated = 'Dönemin gazetesi anlaşmayı "tarihe damga vuran" bir gelişme olarak aktardı.'

    assert detect_ai_cliches(generated, source) == ()


def test_source_bound_validator_flags_ai_cliche() -> None:
    cliche_block = "Tarihin tozlu sayfalarındaki Ankara Antlaşması, 1921'de TBMM ile Fransa arasında imzalandı."
    reasons = validate_source_bound_content([cliche_block, GOOD_QUESTION], _request(), True, 480)

    assert "ai_cliche" in reasons


def test_profiled_validator_flags_ai_cliche() -> None:
    request = EventRewriteRequest(
        original_text="Kars Antlaşması imzalandı.",
        formatted_date="13.10.1921",
        year="1921",
    )
    profile = resolve_fact_profile(request)
    assert profile is not None
    parts = [
        "Kars Antlaşması 13 Ekim 1921'de Kars'ta imzalandı ve tarihin tozlu sayfalarına geçti.",
    ]

    reasons = validate_event_content(parts, request, profile)

    assert "ai_cliche" in reasons


@pytest.mark.asyncio
async def test_ai_cliche_triggers_correction_retry_and_accepts_clean_rewrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cliche_reply = _body(
        "Tarihe damga vuran Ankara Antlaşması 1921'de TBMM ile Fransa arasında imzalandı.",
        GOOD_QUESTION,
    )
    payloads = _use_scripted_responses(
        monkeypatch,
        [(200, cliche_reply), (200, _body(GOOD_BLOCK_ONE, GOOD_QUESTION))],
    )
    service = AIService()

    parts, _, _ = await service.rewrite_event_safe(_request())

    assert service.last_generation_type == "ai_source_bound"
    assert len(payloads) == 2
    correction_msg = payloads[1]["messages"][-1]["content"]
    assert "klişe" in correction_msg.casefold()
    assert "damga" not in "\n".join(parts).casefold()


def test_prepared_post_rejects_cliche_and_existing_posts_are_clean() -> None:
    url = "https://tr.wikipedia.org/wiki/Ankara_Antla%C5%9Fmas%C4%B1"
    candidate = {
        "text": ANKARA_TEXT,
        "year": 1921,
        "pages": [{"title": "Ankara Antlaşması", "extract": ANKARA_SUMMARY, "content_urls": {"desktop": {"page": url}}}],
    }
    request = EventRewriteRequest(ANKARA_TEXT, "16.12.1921", "1921", source_context=ANKARA_SUMMARY)
    bad = PreparedPost(
        date="2026-12-16",
        slot="morning",
        event_text=ANKARA_TEXT,
        year="1921",
        source_url=url,
        blocks=("Ankara Antlaşması, 1921'de TBMM ile Fransa arasında imzalandı ve tarihin seyrini değiştirdi.",),
    )

    assert prepared_problem(bad, request, candidate) == "ai_cliche"

    for post in load_prepared_posts(PREPARED_POSTS_PATH):
        assert detect_ai_cliches("\n".join(post.blocks)) == (), f"Cliché found in prepared post: {post.date} {post.slot}"
