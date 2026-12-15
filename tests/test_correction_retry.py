"""A rejected model reply gets one corrected rewrite; apostrophe suffixes are not words."""
import pytest

from src.services.ai_service import AIService
from src.services.content_guard import EventRewriteRequest, _unsupported_roots
from tests.test_source_bound_generation import GOOD_BLOCK_ONE, GOOD_QUESTION, _body, _request, _use_scripted_responses

INVENTED = "Ankara Antlaşması imzalandı ve masaya görkemli bir huzur havası getirdi."


def test_apostrophe_suffix_is_not_an_unsupported_word() -> None:
    assert _unsupported_roots("Ankara'daki meclis Ankara’nın meclisi.", "Ankara meclisi toplandı.") == set()


@pytest.mark.asyncio
async def test_rejected_reply_is_rewritten_once_with_the_problem_named(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads = _use_scripted_responses(
        monkeypatch, [(200, _body(INVENTED, GOOD_QUESTION)), (200, _body(GOOD_BLOCK_ONE, GOOD_QUESTION))],
    )
    service = AIService()

    await service.rewrite_event_safe(_request())

    assert service.last_generation_type == "ai_source_bound"
    assert len(payloads) == 2
    correction = payloads[1]["messages"][-1]["content"]
    assert "gorke" in correction and "Aynı biçimde yeniden yaz" in correction
