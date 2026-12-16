"""Rumi and Hicri calendar conversion and consistency verification tests."""
from __future__ import annotations

from datetime import date

import pytest

from src.prepared_posts import PREPARED_POSTS_PATH, PreparedPost, load_prepared_posts, prepared_problem
from src.services.calendar_guard import (
    HICRI_TOLERANCE_DAYS,
    check_calendar_consistency,
    hicri_to_miladi,
    parse_formatted_date,
    rumi_to_miladi,
)
from src.services.content_guard import (
    EventRewriteRequest,
    resolve_fact_profile,
    validate_event_content,
    validate_source_bound_content,
)


@pytest.mark.parametrize(("rumi", "expected"), [
    # 19th century: 12-day Julian/Gregorian lag
    ((1300, 3, 1), date(1884, 3, 13)),
    ((1300, 1, 15), date(1885, 1, 27)),  # Kanunusani pre-1917 belongs to rumi_year + 585
    # 20th century pre-reform: 13-day lag
    ((1324, 7, 10), date(1908, 7, 23)),  # II. Meşrutiyet (10 Temmuz Bayramı)
    ((1325, 3, 31), date(1909, 4, 13)),  # 31 Mart Vakası
    ((1331, 3, 5), date(1915, 3, 18)),   # Çanakkale Deniz Zaferi
    ((1332, 2, 15), date(1917, 2, 28)),  # Last pre-reform Rumi day
    # Post-1917 reform: zero day lag, Gregorian year = rumi_year + 584
    ((1333, 3, 1), date(1917, 3, 1)),
    ((1335, 5, 19), date(1919, 5, 19)),
    ((1336, 4, 23), date(1920, 4, 23)),
    ((1339, 10, 29), date(1923, 10, 29)),
    ((1341, 12, 31), date(1925, 12, 31)),
])
def test_rumi_to_miladi_historical_benchmarks(rumi: tuple[int, int, int], expected: date) -> None:
    assert rumi_to_miladi(*rumi) == expected


@pytest.mark.parametrize("invalid", [
    (1332, 2, 16),  # Skipped by 1917 reform law
    (1333, 1, 10),  # Rumi 1333 had only 10 months (Mart-Aralık)
    (1342, 1, 1),   # Rumi calendar abolished on 1 Jan 1926
])
def test_rumi_to_miladi_rejects_nonexistent_dates(invalid: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError):
        rumi_to_miladi(*invalid)


@pytest.mark.parametrize(("hicri", "expected"), [
    ((463, 11, 27), date(1071, 8, 26)),   # Malazgirt (Julian)
    ((852, 8, 18), date(1448, 10, 17)),   # II. Kosova (Julian)
    ((857, 5, 20), date(1453, 5, 29)),    # İstanbul'un Fethi (Julian)
    ((932, 11, 21), date(1526, 8, 29)),   # Mohaç (Julian)
    ((1255, 8, 26), date(1839, 11, 3)),   # Tanzimat Fermanı (Gregorian)
])
def test_hicri_to_miladi_historical_benchmarks(hicri: tuple[int, int, int], expected: date) -> None:
    converted = hicri_to_miladi(*hicri)
    assert abs((converted - expected).days) <= HICRI_TOLERANCE_DAYS


def test_detects_classic_13_day_rumi_shift_error() -> None:
    wrong_paired = "31 Mart Vakası Rumi 31 Mart 1325 (31 Mart 1909) tarihinde başladı."
    right_paired = "31 Mart Vakası Rumi 31 Mart 1325 (13 Nisan 1909) tarihinde başladı."

    assert check_calendar_consistency(wrong_paired) == ("rumi_date_mismatch",)
    assert check_calendar_consistency(right_paired) == ()


def test_detects_unpaired_rumi_date_on_wrong_publication_day() -> None:
    text = "Olay Rumi 31 Mart 1325 tarihinde İstanbul'da patlak verdi."

    assert check_calendar_consistency(text, expected_miladi=date(1909, 3, 31)) == ("rumi_date_mismatch",)
    assert check_calendar_consistency(text, expected_miladi=date(1909, 4, 13)) == ()


def test_ottoman_month_name_checked_without_explicit_rumi_word() -> None:
    text = "Belge 17 Teşrinievvel 1334 tarihinde imzalandı."

    assert check_calendar_consistency(text, expected_miladi=date(1918, 10, 17)) == ()
    assert check_calendar_consistency(text, expected_miladi=date(1918, 10, 30)) == ("rumi_date_mismatch",)


def test_hicri_span_and_mismatch_detection() -> None:
    right = "II. Kosova Muharebesi 18-21 Şaban 852 / 17-20 Ekim 1448 tarihlerinde yapıldı."
    wrong = "II. Kosova Muharebesi 18 Şaban 852 / 30 Ekim 1448 tarihinde yapıldı."

    assert check_calendar_consistency(right, expected_miladi=date(1448, 10, 17)) == ()
    assert check_calendar_consistency(wrong, expected_miladi=date(1448, 10, 30)) == ("hicri_date_mismatch",)


def test_unrelated_background_year_is_not_falsely_flagged() -> None:
    text = "1923'te yayımlanan karar, 26 Şaban 1255 tarihli fermanla kurulan düzeni değiştirdi."

    assert check_calendar_consistency(text, expected_miladi=date(1923, 10, 29)) == ()


def test_parse_formatted_date() -> None:
    assert parse_formatted_date("13.4.1909") == date(1909, 4, 13)
    assert parse_formatted_date("16.12") is None
    assert parse_formatted_date(None) is None


def test_source_bound_and_profiled_guards_flag_calendar_mismatch() -> None:
    request = EventRewriteRequest(
        original_text="31 Mart Vakası 13 Nisan 1909 (Rumi 31 Mart 1325) tarihinde başladı.",
        formatted_date="31.3.1909",
        year="1909",
        source_context="31 Mart Vakası, Rumi 31 Mart 1325 ve Miladi 13 Nisan 1909 tarihinde başladı.",
    )
    reasons = validate_source_bound_content(
        ["31 Mart Vakası Rumi 31 Mart 1325 (31 Mart 1909) tarihinde başladı."],
        request,
        True,
        480,
    )
    assert "calendar_mismatch" in reasons

    kosovo_req = EventRewriteRequest(
        original_text="II. Kosova Muharebesi yapıldı.",
        formatted_date="17.10.1448",
        year="1448",
        source_url="https://tr.wikipedia.org/wiki/II._Murad",
    )
    profile = resolve_fact_profile(kosovo_req)
    assert profile is not None
    assert "calendar_mismatch" not in validate_event_content(
        ["II. Kosova Muharebesi 18-21 Şaban 852 / 17-20 Ekim 1448'te yapıldı."],
        kosovo_req,
        profile,
    )
    assert "calendar_mismatch" in validate_event_content(
        ["II. Kosova Muharebesi 18 Şaban 852 / 30 Ekim 1448'te yapıldı."],
        kosovo_req,
        profile,
    )


def test_prepared_posts_reject_calendar_mismatch_and_existing_posts_pass() -> None:
    url = "https://tr.wikipedia.org/wiki/31_Mart_Vakas%C4%B1"
    event = "31 Mart Vakası başladı."
    extract = "31 Mart Vakası, Rumi 31 Mart 1325 (Miladi 13 Nisan 1909) tarihinde başladı."
    candidate = {
        "text": event,
        "year": 1909,
        "pages": [{"title": "31 Mart Vakası", "extract": extract, "content_urls": {"desktop": {"page": url}}}],
    }
    request = EventRewriteRequest(event, "31.3.1909", "1909", source_context=extract)
    bad = PreparedPost(
        date="2026-03-31",
        slot="morning",
        event_text=event,
        year="1909",
        source_url=url,
        blocks=("31 Mart Vakası Rumi 31 Mart 1325 (31 Mart 1909) tarihinde başladı.",),
    )
    assert prepared_problem(bad, request, candidate) == "calendar_mismatch"

    for post in load_prepared_posts(PREPARED_POSTS_PATH):
        month, day = (int(part) for part in post.date.split("-")[1:])
        expected = date(int(post.year), month, day) if str(post.year).isdigit() else None
        assert check_calendar_consistency("\n".join(post.blocks), expected) == ()
