"""The big card headline is fitted by size and whole sentences; it is not cut with an ellipsis mid-sentence."""
import json

import pytest
from PIL import Image, ImageDraw

from src.event_preparation import extract_card_fields
from src.prepared_posts import PREPARED_POSTS_PATH
from src.services.ai_service import AIService
from src.services.card_renderer import fit_headline, layout_text

SIIRT = ("Recep Tayyip Erdoğan davet üzerine gittiği Siirt'te, miting sırasında Ziya Gökalp'in 1912 yılında Balkan "
         "Savaşı için yazdığı Asker Duası şiirinin değiştirilmiş bir versiyonu ile; orduyu öven dizeyi söylemeden "
         "yerine \"Minareler süngü/ Kubbeler miğfer/ Camiler kışlamız/ Müminler asker,\" mısralarını eklediği için "
         "Diyarbakır Devlet Güvenlik Mahkemesi'nde yargılanmaya başlandı.")
SHORT = "Bir şiir yüzünden 1997'de Diyarbakır'da bir dava açıldı."
SECOND = ("Yargılama sonucu Türk Ceza Kanunu'nun 312/2 maddesinden hüküm verildi ve karar uzun bir gerekçeyle "
          "açıklandı; dava Türkiye'de uzun süre tartışıldı ve siyasi hayatı derinden etkiledi.")


def _draw() -> ImageDraw.ImageDraw:
    return ImageDraw.Draw(Image.new("RGB", (10, 10)))


def test_short_headline_keeps_the_big_size() -> None:
    layout = layout_text(_draw(), "Kısa bir olay cümlesi oldu.", None)
    assert layout.headline_status == "fit" and layout.headline_size == 40


def test_two_sentences_that_do_not_fit_end_at_the_last_whole_sentence() -> None:
    headline = f"{SHORT} {SECOND} {SECOND}"
    _, size, lines, _, status = fit_headline(_draw(), headline, 140, 34)
    text = " ".join(lines)
    assert status == "sentences" and size == 26
    assert text.endswith(".") and "…" not in text and "..." not in text
    assert headline.startswith(text)


def test_one_long_sentence_is_shrunk_whole_instead_of_cut() -> None:
    _, size, lines, _, status = fit_headline(_draw(), SIIRT, 368, 40)
    assert status == "shrunk" and size < 26
    assert " ".join(lines) == SIIRT


def test_headline_cut_upstream_with_dots_drops_the_cut_sentence() -> None:
    cut = f"{SIIRT} Yargılama sonucu Türk Ceza Kanunu'nun 312/2 maddesinden “Halkı din ve..."
    _, _, lines, _, status = fit_headline(_draw(), cut, 368, 40)
    assert " ".join(lines) == SIIRT and status != "cut"


def test_a_sentence_that_fits_nowhere_is_reported_and_only_then_cut() -> None:
    from src.core.logger import logger
    messages: list[str] = []
    sink = logger.add(messages.append, level="WARNING", format="{message}")
    try:
        layout = layout_text(_draw(), "Hiç bitmeyen bir cümle " * 60 + "sonunda biter.", None)
    finally:
        logger.remove(sink)
    assert layout.headline_status == "cut"
    assert any("does not fit" in message for message in messages)


def test_every_prepared_record_headline_fits_without_trimming() -> None:
    for record in json.loads(PREPARED_POSTS_PATH.read_text(encoding="utf-8")):
        year, month, day = record["date"].split("-")
        parts = AIService._assemble_source_bound_parts(
            record["emoji"], record["blocks"], f"{int(day)}.{int(month)}.{record['year']}")
        headline, context = extract_card_fields(tuple(parts))
        layout = layout_text(_draw(), headline, context)
        assert layout.headline_status == "fit", (record["date"], record["slot"])
        assert layout.has_ctx == bool(context), (record["date"], record["slot"])
