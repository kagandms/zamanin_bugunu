from pathlib import Path

import pytest
from PIL import Image

from src.services.card_renderer import (
    HistoryCardData,
    format_turkish_display_date,
    render_history_card,
)

ROOT = Path(__file__).resolve().parent.parent


def test_format_turkish_display_date():
    assert format_turkish_display_date("24.11.2015") == "24 KASIM 2015"
    assert format_turkish_display_date("1.1.1924") == "1 OCAK 1924"
    assert format_turkish_display_date("30.8.1071") == "30 AĞUSTOS 1071"


@pytest.mark.parametrize("raw", ["", "abc", "24.11", "32.13.2015", "x.y.z"])
def test_format_turkish_display_date_fallback(raw):
    assert format_turkish_display_date(raw) == raw.upper()


def _assert_valid_png(path: Path):
    assert path.exists()
    with Image.open(path) as im:
        assert im.format == "PNG"
        assert im.size == (1080, 1350)
        assert im.mode == "RGB"
        im.load()
        small = im.resize((64, 80))
        assert len(set(getattr(small, "get_flattened_data", small.getdata)())) > 10


def test_render_without_photo(tmp_path):
    data = HistoryCardData(
        formatted_date="24.11.2015",
        event_year=2015,
        topic_category="SIYASET",
        headline="Türkiye, Rus savaş uçağını düşürdü.",
        reference_year=2026,
    )
    out = render_history_card(data, tmp_path / "sub" / "dir" / "card.png")
    assert out == tmp_path / "sub" / "dir" / "card.png"
    _assert_valid_png(out)


def test_render_with_photo_long_turkish_and_context(tmp_path):
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (800, 600), (120, 80, 40)).save(photo)
    long_headline = ("ğüşıİöçĞÜŞÖÇ " * 3 + "Osmanlı Devleti'nin başkenti İstanbul'da büyük bir "
                     "değişim başladı ve şehrin çehresi yıllar içinde köklü biçimde dönüştü. " * 2)
    data = HistoryCardData(
        formatted_date="29.10.1923",
        event_year=1923,
        topic_category="GENEL",
        headline=long_headline,
        context_text="Ankara'da toplanan meclis, çok sayıda önemli kararı oy birliğiyle kabul etti. " * 4,
        photo_path=str(photo),
        reference_year=2026,
    )
    out = render_history_card(data, tmp_path / "c.png")
    _assert_valid_png(out)


@pytest.mark.parametrize("category", ["SAVAS_ASKERI", "BILIM_TEKNOLOJI", "KULTUR_SANAT",
                                      "AFET_DEPREM", "GENEL", "UNKNOWN"])
def test_render_all_categories_and_no_year(tmp_path, category):
    data = HistoryCardData("1.1.1924", None, category, "Kısa başlık")
    _assert_valid_png(render_history_card(data, tmp_path / f"{category}.png"))


def test_missing_and_corrupt_photo_do_not_raise(tmp_path):
    corrupt = tmp_path / "bad.jpg"
    corrupt.write_bytes(b"not an image")
    for p in (str(tmp_path / "missing.jpg"), str(corrupt)):
        data = HistoryCardData("24.11.2015", 2015, "GENEL", "Başlık", "Bağlam", photo_path=p,
                               reference_year=2026)
        _assert_valid_png(render_history_card(data, tmp_path / "o.png"))


def test_deterministic(tmp_path):
    data = HistoryCardData("24.11.2015", 2015, "SIYASET", "Başlık", "Bağlam", reference_year=2026)
    a = render_history_card(data, tmp_path / "a.png")
    b = render_history_card(data, tmp_path / "b.png")
    assert a.read_bytes() == b.read_bytes()


def test_requirements_includes_pillow():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "pillow>=10.0.0" in text
