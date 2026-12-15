"""The ARKA PLAN text ends at a whole sentence; it is never cut mid-sentence with an ellipsis."""
import pytest
from PIL import Image, ImageDraw

from src.services.card_renderer import HistoryCardData, fit_context, render_history_card

WIDTH = 904
FIRST = ("Karar Avrupa Birliği içinde işçilerin serbestçe dolaşımını ve iş birliği özgürlüğünü güvenceye alarak "
         "futbol ve diğer tüm spor dallarını birer ekonomik sektör olarak değerlendirdi.")
SECOND = ("Avrupa Birliği üyesi ülkelerin ulusal liglerinde transfer edilen oyuncunun Avrupa Birliği vatandaşı olması "
          "ile ilgili sınırlamalar bu kararla kaldırıldı ve sözleşmesi biten oyuncular serbestçe takım değiştirebildi.")
BOSMAN = f"{FIRST} {SECOND}"  # the ending of the live 15 Dec card text was not stored; this one is a stand-in


def _draw() -> ImageDraw.ImageDraw:
    return ImageDraw.Draw(Image.new("RGB", (10, 10)))


def _text(lines: list[str]) -> str:
    return " ".join(lines)


def test_text_that_fits_is_unchanged() -> None:
    _, _, lines = fit_context(_draw(), "Kısa bir bağlam cümlesi.", WIDTH)
    assert _text(lines) == "Kısa bir bağlam cümlesi."


def test_overlong_text_ends_at_the_last_whole_sentence() -> None:
    _, _, lines = fit_context(_draw(), BOSMAN, WIDTH)
    assert _text(lines) == FIRST
    assert len(lines) <= 4


def test_no_ellipsis_even_when_the_model_text_itself_was_cut() -> None:
    cut = f"{FIRST} {SECOND[:60]}..."
    _, _, lines = fit_context(_draw(), cut, WIDTH)
    assert _text(lines) == FIRST


def test_when_the_first_sentence_does_not_fit_the_shortest_whole_sentence_is_used() -> None:
    long_first = "Uzun bir cümle " * 30 + "burada biter."
    short = "Kısa tam cümle."
    _, _, lines = fit_context(_draw(), f"{long_first} {short}", WIDTH)
    assert _text(lines) == short


def test_nothing_that_fits_leaves_the_box_out_instead_of_cutting() -> None:
    _, size, lines = fit_context(_draw(), "Hiç bitmeyen bir cümle " * 60 + "sonunda biter.", WIDTH)
    assert lines == [] and size == 0


@pytest.mark.parametrize("context", [BOSMAN, FIRST, None])
def test_card_renders_with_each_context(context: str | None, tmp_path) -> None:
    card = render_history_card(HistoryCardData("15.12.1995", 1995, "SIYASET", "Bosman kararı açıklandı.", context,
                                               None, 2026), tmp_path / "card.png")
    assert card.exists()
