"""Production regressions: birth/death verb, nonsense closing questions, lone question block, dangling references."""
from __future__ import annotations

import pytest

from src.services.ai_service import AIService
from src.services.content_guard import EventRewriteRequest, validate_source_bound_content
from src.services.structured_fallback import (
    EVENT_QUESTIONS, _has_dangling_reference, best_overlap_sentence, build_structured_parts,
    choose_fallback_question, event_kind, format_event_sentence,
)

PERSON_QUESTION = "Bu kişi hakkında ne biliyordunuz?"
QUESTION = "Sizce bu olay tarih kitaplarında nasıl anlatılıyor?"


def test_format_event_sentence_states_birth_and_death() -> None:
    assert format_event_sentence("Gökhan Özen, Türk pop müzik şarkıcısı.", "births") == (
        "Gökhan Özen, Türk pop müzik şarkıcısı — bugün doğdu."
    )
    assert format_event_sentence("Eddie Howe, İngiliz futbolcu ve teknik direktör", "births").endswith("— bugün doğdu.")
    assert format_event_sentence("Diego Maradona, Arjantinli futbolcu (d. 1960)", "deaths").endswith(
        "— bugün hayatını kaybetti."
    )
    assert format_event_sentence("Ali bugün doğdu.", "births") == "Ali bugün doğdu."
    assert format_event_sentence("Ali vefat etti", "deaths") == "Ali vefat etti."
    assert format_event_sentence("Bir antlaşma imzalandı", None) == "Bir antlaşma imzalandı."


@pytest.mark.parametrize(("text", "category"), [
    ("Gökhan Özen, Türk pop müzik şarkıcısı.", "births"),
    ("Eddie Howe, İngiliz futbolcu ve teknik direktör.", "births"),
    ("Diego Maradona, Arjantinli futbolcu (d. 1960).", "deaths"),
])
def test_structured_parts_state_birth_or_death(text: str, category: str) -> None:
    request = EventRewriteRequest(original_text=text, formatted_date="1.1", source_category=category)
    parts, _ = build_structured_parts(request, [], "🕊️", 480)
    joined = " ".join(parts)
    assert ("bugün doğdu" if category == "births" else "bugün hayatını kaybetti") in joined
    assert PERSON_QUESTION in joined
    assert "Bu olayı daha önce duymuş muydunuz?" not in joined


def test_guard_allows_birth_and_death_words_for_category() -> None:
    births = EventRewriteRequest(
        original_text="Gökhan Özen, Türk pop müzik şarkıcısı.", formatted_date="1.1", source_category="births",
    )
    blocks = ["Gökhan Özen, Türk pop müzik şarkıcısı bugün doğdu.", PERSON_QUESTION]
    assert "unsupported_words" not in validate_source_bound_content(blocks, births, True, 500, summary_present=False)
    deaths = EventRewriteRequest(
        original_text="Gökhan Özen, Türk şarkıcı.", formatted_date="1.1", source_category="deaths",
    )
    blocks = ["Gökhan Özen, Türk şarkıcı bugün hayatını kaybetti ve vefat etti.", "Sizce nasıl biliniyor?"]
    assert "unsupported_words" not in validate_source_bound_content(blocks, deaths, True, 500, summary_present=False)


def test_user_message_carries_source_kind() -> None:
    births = EventRewriteRequest(original_text="X, şarkıcı.", formatted_date="1.1", source_category="births")
    deaths = EventRewriteRequest(original_text="X, şarkıcı.", formatted_date="1.1", source_category="deaths")
    plain = EventRewriteRequest(original_text="X.", formatted_date="1.1")
    assert "Kaynak türü: doğum (metinde bu kişinin bugün doğduğunu açıkça belirt)." in (
        AIService._build_source_bound_user_message(births, "", False)
    )
    assert "Kaynak türü: ölüm (metinde bu kişinin bugün hayatını kaybettiğini açıkça belirt)." in (
        AIService._build_source_bound_user_message(deaths, "", False)
    )
    assert "Kaynak türü" not in AIService._build_source_bound_user_message(plain, "", False)


@pytest.mark.parametrize("text", [
    "Bir saldırıda 33 kişi öldü.",
    "Bir silahlı kişi üç kişiyi öldürdü.",
    "Bir kişi üç kişiyi öldürdü.",
    "John F. Kennedy, Dallas'ta öldürüldü.",
])
def test_violent_deaths_are_events_without_category(text: str) -> None:
    assert event_kind(text) == "event"


def test_event_kind_uses_source_category() -> None:
    assert event_kind("Gökhan Özen, Türk pop müzik şarkıcısı.", "births") == "person"
    assert event_kind("Diego Maradona, futbolcu.", "deaths") == "person"
    assert event_kind("Bir saldırıda 33 kişi öldü.", "events") == "event"
    assert event_kind("Bir kişi öldü (ö. 1900)", "selected") == "person"
    assert event_kind("Ali Veli (d. 1950)") == "person"
    assert event_kind("Ali doğdu") == "person"


def test_closing_question_matches_kind() -> None:
    assert choose_fallback_question([], "Gökhan Özen, şarkıcı.", "", "births") == PERSON_QUESTION
    assert choose_fallback_question([], "Bir kazada 33 kişi öldü.", "", "events") in EVENT_QUESTIONS
    assert choose_fallback_question([], "Bir kişi üç kişiyi öldürdü.") in EVENT_QUESTIONS


def test_lone_question_is_merged_and_extra_tarih_removed() -> None:
    blocks = ["Olay bir kasım günü oldu.", "Sonuçları büyüdü #tarih ve sürdü.", "Model sorusu?"]
    parts = AIService._assemble_source_bound_parts("🕊️", blocks, "28.11", QUESTION, 480)
    assert len(parts) == 2
    assert parts[0].count("#tarih") == 1
    assert "#tarih" not in parts[1]
    assert parts[1].endswith(f"\n\n{QUESTION}")
    assert parts[1] != QUESTION


def test_question_dropped_when_it_does_not_fit_and_never_alone() -> None:
    blocks = ["Olay bir kasım günü oldu.", "Sonuç " + "x" * 40, "Model sorusu?"]
    parts = AIService._assemble_source_bound_parts("🕊️", blocks, "28.11", QUESTION, 60)
    assert all(QUESTION not in part for part in parts)
    single = AIService._assemble_source_bound_parts("🕊️", ["Olay oldu.", "Soru?"], "28.11", QUESTION, 480)
    assert len(single) == 1 and single[0].endswith(QUESTION)


@pytest.mark.parametrize("sentence", [
    "Devletin başkenti her ne kadar Doğu Kudüs olsa da pek çok ülke Tel Aviv'i tanıdı.",
    "Fransız hükûmetinin aynı yıl içerisinde Daguerreotype'ın patentini satın aldı.",
    "Aynı gün birlikler geri çekildi.",
])
def test_dangling_reference_sentences_detected(sentence: str) -> None:
    assert _has_dangling_reference(sentence)


def test_dated_or_plain_sentences_are_not_dangling() -> None:
    assert not _has_dangling_reference("Fransız hükûmeti 1839 yılında aynı yıl içinde patenti satın aldı.")
    assert not _has_dangling_reference("Fransız hükûmeti patenti satın aldı.")


def test_best_overlap_sentence_skips_dangling_sentences() -> None:
    event = "BM Genel Kurulu, Filistin'in bölünmesini ve İsrail Devleti'nin kurulmasını öngören kararı kabul etti."
    sentences = ("Devletin başkenti her ne kadar Doğu Kudüs olsa da bölgedeki pek çok ülke Tel Aviv'i tanıdı kararı.",)
    assert best_overlap_sentence(event, sentences) is None
    event2 = "Louis Daguerre, fotoğrafçılık sürecini icat etti."
    sentences2 = (
        "Fransız hükûmetinin aynı yıl içerisinde Daguerreotype'ın patentini satın alarak fotoğrafçılık yayması sağlandı.",
    )
    assert best_overlap_sentence(event2, sentences2) is None


# --- Living pop-culture births exclusion ---
import asyncio

from src.services.content_service import ContentService

_GOKHAN = {"text": "Gökhan Özen, Türk pop müzik şarkıcısı", "year": 1979, "_category": "births"}
_HOWE = {"text": "Eddie Howe, İngiliz futbolcu ve teknik direktör", "year": 1977, "_category": "births"}
_ULKU = {"text": "Ülkü Adatepe, Türk sinema oyuncusu (ö. 2012)", "year": 1932, "_category": "births"}
_ENVER = {"text": "Enver Paşa, Osmanlı Harbiye Nazırı (ö. 1922)", "year": 1881, "_category": "births"}
_FOREIGN_1945 = {"text": "John Smith, İngiliz müzisyen", "year": 1945, "_category": "births"}
_EVENT = {"text": "Osmanlı ordusu kuşatmayı kaldırdı", "year": 1683, "_category": "events"}


def test_living_births_are_excluded() -> None:
    service = ContentService()
    assert service._is_excluded_birth(_GOKHAN)
    assert service._is_excluded_birth(_HOWE)
    assert service._is_excluded_birth(_FOREIGN_1945)
    assert service._is_excluded_birth({"text": "Ali Veli, Türk şarkıcı", "_category": "births"})


def test_deceased_historical_births_are_kept() -> None:
    service = ContentService()
    assert not service._is_excluded_birth(_ULKU)
    assert not service._is_excluded_birth(_ENVER)
    assert not service._is_excluded_birth(_EVENT)


def _select(service: ContentService, items: list) -> dict | None:
    async def no_views(*_args, **_kwargs) -> int:
        return 0
    service._get_pageviews = no_views  # type: ignore[method-assign]
    return asyncio.run(service.select_best_event(items, []))


def test_select_best_event_skips_excluded_births() -> None:
    for _ in range(10):
        assert _select(ContentService(), [_GOKHAN, _HOWE, _ENVER, _EVENT]) in (_ENVER, _EVENT)


def test_select_best_event_falls_back_when_only_excluded_births() -> None:
    assert _select(ContentService(), [_GOKHAN, _HOWE]) in (_GOKHAN, _HOWE)


# --- Threads inline #tarih handling: strip from text, attach topic_tag on main posts only ---
from src.services.threads_service import ThreadsService

_TARIH_MAIN = "Bir kasım günü olay gerçekleşti. #tarih\n\nSoru?"


def _threads_payload(text: str, parent_id: str | None) -> dict[str, str]:
    service = ThreadsService.__new__(ThreadsService)
    service.access_token = "test-token"
    return service._build_container_payload(text, parent_id, None)


def test_threads_main_post_strips_tarih_and_sets_topic_tag() -> None:
    payload = _threads_payload(_TARIH_MAIN, None)
    assert payload["text"] == "Bir kasım günü olay gerçekleşti.\n\nSoru?"
    assert "tarih" not in payload["text"].lower()
    assert payload["topic_tag"] == "Tarih"


def test_threads_reply_strips_tarih_without_topic_tag() -> None:
    payload = _threads_payload(_TARIH_MAIN, "123")
    assert payload["text"] == "Bir kasım günü olay gerçekleşti.\n\nSoru?"
    assert "#tarih" not in payload["text"]
    assert payload["reply_to_id"] == "123"
    assert "topic_tag" not in payload


def test_threads_main_post_without_tarih_is_unchanged() -> None:
    text = "Bir kasım günü olay gerçekleşti.\n\nSoru?"
    payload = _threads_payload(text, None)
    assert payload["text"] == text
    assert "topic_tag" not in payload
