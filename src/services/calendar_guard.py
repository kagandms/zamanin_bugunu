"""Rumi and Hicri to Miladi calendar conversion and consistency guards.

Historical conventions followed by Turkish historiography:
- Before 15 October 1582 (JDN 2299161), Miladi dates are expressed in the Julian calendar.
- On and after 15 October 1582, Miladi dates are expressed in the Gregorian calendar.
- Rumi calendar (1088–1341):
  * Before 1 Mart 1333 (1 Mart 1917): Julian day/month with year starting 1 Mart
    (Jan/Feb belong to Rumi year + 585; Mar–Dec to Rumi year + 584), converted to Gregorian.
  * 16–28 Şubat 1332 were skipped by the 1917 calendar reform law.
  * From 1 Mart 1333 (1917-03-01) through 31 Aralık 1341 (1925-12-31):
    Gregorian day/month directly with Gregorian year = Rumi year + 584.
- Hicri calendar: tabular Islamic calendar conversion with ±2 day tolerance for lunar sighting.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from src.services.source_context import normalize_fact_text

_GREGORIAN_START_JDN = 2299161  # 15 October 1582 (Gregorian)
HICRI_TOLERANCE_DAYS = 2

_MILADI_MONTHS: dict[str, int] = {
    "ocak": 1,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "eylul": 9,
    "ekim": 10,
    "kasim": 11,
    "aralik": 12,
}

_OTTOMAN_ONLY_MONTHS: dict[str, int] = {
    "kanunusani": 1,
    "tesrinievvel": 10,
    "tesrinisani": 11,
    "kanunuevvel": 12,
}

_RUMI_MONTHS: dict[str, int] = {**_MILADI_MONTHS, **_OTTOMAN_ONLY_MONTHS}

_HICRI_MONTHS: dict[str, int] = {
    "muharrem": 1,
    "safer": 2,
    "rebiulevvel": 3,
    "rebiulahir": 4,
    "cemaziyelevvel": 5,
    "cemaziyelahir": 6,
    "recep": 7,
    "receb": 7,
    "saban": 8,
    "ramazan": 9,
    "sevval": 10,
    "zilkade": 11,
    "zilhicce": 12,
}

_MILADI_MONTH_ALT = "|".join(sorted(_MILADI_MONTHS, key=len, reverse=True))
_RUMI_MONTH_ALT = "|".join(sorted(_RUMI_MONTHS, key=len, reverse=True))
_OTTOMAN_MONTH_ALT = "|".join(sorted(_OTTOMAN_ONLY_MONTHS, key=len, reverse=True))
_HICRI_MONTH_ALT = "|".join(sorted(_HICRI_MONTHS, key=len, reverse=True))

_MILADI_DATE_RE = re.compile(
    rf"\b(?P<day>[1-9]|[12]\d|3[01])(?:\s*[-–]\s*(?P<day_end>[1-9]|[12]\d|3[01]))?\s+"
    rf"(?P<month>{_MILADI_MONTH_ALT})\s+(?P<year>[1-9]\d{{2,3}})\b"
)

_RUMI_PREFIX_RE = re.compile(
    rf"\brumi\b[^.\n]{{0,12}}?\b(?P<day>[1-9]|[12]\d|3[01])(?:\s*[-–]\s*(?P<day_end>[1-9]|[12]\d|3[01]))?\s+"
    rf"(?P<month>{_RUMI_MONTH_ALT})\s+(?P<year>1[0-3]\d{{2}})\b"
)

_RUMI_SUFFIX_RE = re.compile(
    rf"\b(?P<day>[1-9]|[12]\d|3[01])(?:\s*[-–]\s*(?P<day_end>[1-9]|[12]\d|3[01]))?\s+"
    rf"(?P<month>{_RUMI_MONTH_ALT})\s+(?P<year>1[0-3]\d{{2}})\s*(?:\(\s*rumi\s*\)|rumi\b|r\.)"
)

_OTTOMAN_MONTH_DATE_RE = re.compile(
    rf"\b(?P<day>[1-9]|[12]\d|3[01])(?:\s*[-–]\s*(?P<day_end>[1-9]|[12]\d|3[01]))?\s+"
    rf"(?P<month>{_OTTOMAN_MONTH_ALT})\s+(?P<year>1[0-3]\d{{2}})\b"
)

_HICRI_DATE_RE = re.compile(
    rf"\b(?P<day>[1-9]|[12]\d|30)(?:\s*[-–]\s*(?P<day_end>[1-9]|[12]\d|30))?\s+"
    rf"(?P<month>{_HICRI_MONTH_ALT})\s+(?P<year>[1-9]\d{{1,3}})\b"
)


@dataclass(frozen=True)
class CalendarDateSpan:
    calendar: str  # "rumi" or "hicri"
    start: date
    end: date
    raw_span: tuple[int, int]


def _julian_to_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def _gregorian_to_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def _jdn_to_gregorian(jdn: int) -> date:
    a = jdn + 32044
    b = (4 * a + 3) // 146097
    c = a - (146097 * b) // 4
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = 100 * b + d - 4800 + m // 10
    return date(year, month, day)


def _jdn_to_julian(jdn: int) -> date:
    c = jdn + 32082
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = d - 4800 + m // 10
    return date(year, month, day)


def _is_julian_leap(year: int) -> bool:
    return year % 4 == 0


def _julian_month_days(year: int, month: int) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month in (4, 6, 9, 11):
        return 30
    if month == 2:
        return 29 if _is_julian_leap(year) else 28
    raise ValueError(f"Invalid month: {month}")


def _historical_miladi_to_jdn(d: date) -> int:
    """Convert a historical Miladi date (Julian before 1582-10-15, Gregorian after) to JDN."""
    if (d.year, d.month, d.day) < (1582, 10, 15):
        return _julian_to_jdn(d.year, d.month, d.day)
    return _gregorian_to_jdn(d.year, d.month, d.day)


def rumi_to_miladi(year: int, month: int, day: int) -> date:
    """Convert an Ottoman Rumi date (1088–1341) to the Gregorian Miladi date."""
    if not 1088 <= year <= 1341:
        raise ValueError(f"Rumi year out of historical range (1088–1341): {year}")
    if not 1 <= month <= 12:
        raise ValueError(f"Invalid Rumi month: {month}")

    # Post-1917 reform: 1333 had only months 3–12 (1 Mart 1333 == 1 Mart 1917).
    if year == 1333:
        if month < 3:
            raise ValueError("Rumi year 1333 started on 1 Mart (months 1–2 did not exist).")
        return date(1917, month, day)
    if year >= 1334:
        return date(year + 584, month, day)

    # Pre-reform Julian-aligned Rumi period (year <= 1332).
    if year == 1332 and month == 2 and day > 15:
        raise ValueError("16–28 Şubat 1332 were skipped by the 1917 calendar reform.")
    julian_year = year + 585 if month in (1, 2) else year + 584
    max_day = _julian_month_days(julian_year, month)
    if not 1 <= day <= max_day:
        raise ValueError(f"Invalid Rumi day {day} for {year}-{month:02d}")
    return _jdn_to_gregorian(_julian_to_jdn(julian_year, month, day))


def hicri_to_miladi(year: int, month: int, day: int) -> date:
    """Convert a Hicri date to a historiographical Miladi date (Julian pre-1582, Gregorian post-1582)."""
    if year < 1 or year > 1600:
        raise ValueError(f"Hicri year out of range: {year}")
    if not 1 <= month <= 12:
        raise ValueError(f"Invalid Hicri month: {month}")
    if not 1 <= day <= 30:
        raise ValueError(f"Invalid Hicri day: {day}")

    jdn = (
        (11 * year + 3) // 30
        + 354 * year
        + 30 * month
        - (month - 1) // 2
        + day
        + 1948440
        - 385
    )
    if jdn < _GREGORIAN_START_JDN:
        return _jdn_to_julian(jdn)
    return _jdn_to_gregorian(jdn)


def parse_formatted_date(formatted_date: Optional[str]) -> Optional[date]:
    """Parse bot date strings like '13.4.1909' or '16.12.1989' into a date."""
    if not formatted_date:
        return None
    match = re.fullmatch(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{1,4})\s*", formatted_date)
    if not match:
        return None
    day, month, year = (int(group) for group in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _extract_calendar_spans(normalized_text: str) -> list[CalendarDateSpan]:
    spans: list[CalendarDateSpan] = []
    seen_ranges: set[tuple[str, int, int]] = set()

    for pattern in (_RUMI_PREFIX_RE, _RUMI_SUFFIX_RE, _OTTOMAN_MONTH_DATE_RE):
        for match in pattern.finditer(normalized_text):
            key = ("rumi", match.start("day"), match.end("year"))
            if key in seen_ranges:
                continue
            month = _RUMI_MONTHS[match.group("month")]
            year = int(match.group("year"))
            day_start = int(match.group("day"))
            day_end = int(match.group("day_end") or day_start)
            try:
                start = rumi_to_miladi(year, month, day_start)
                end = rumi_to_miladi(year, month, day_end)
            except ValueError:
                continue
            if end < start:
                start, end = end, start
            seen_ranges.add(key)
            spans.append(CalendarDateSpan("rumi", start, end, (match.start(), match.end())))

    for match in _HICRI_DATE_RE.finditer(normalized_text):
        key = ("hicri", match.start("day"), match.end("year"))
        if key in seen_ranges:
            continue
        month = _HICRI_MONTHS[match.group("month")]
        year = int(match.group("year"))
        day_start = int(match.group("day"))
        day_end = int(match.group("day_end") or day_start)
        try:
            start = hicri_to_miladi(year, month, day_start)
            end = hicri_to_miladi(year, month, day_end)
        except ValueError:
            continue
        if end < start:
            start, end = end, start
        seen_ranges.add(key)
        spans.append(CalendarDateSpan("hicri", start, end, (match.start(), match.end())))

    return spans


def _extract_paired_miladi_spans(normalized_text: str, span: CalendarDateSpan) -> list[tuple[date, date]]:
    """Find Miladi dates directly adjacent to a Rumi/Hicri date (e.g. '31 Mart 1325 / 13 Nisan 1909')."""
    window_start = max(0, span.raw_span[0] - 40)
    window_end = min(len(normalized_text), span.raw_span[1] + 40)
    window = normalized_text[window_start:window_end]
    paired: list[tuple[date, date]] = []
    for match in _MILADI_DATE_RE.finditer(window):
        abs_start = window_start + match.start()
        abs_end = window_start + match.end()
        if abs_start < span.raw_span[1] and abs_end > span.raw_span[0]:
            continue  # overlaps the Rumi/Hicri match itself
        between = (
            normalized_text[span.raw_span[1]:abs_start]
            if abs_start >= span.raw_span[1]
            else normalized_text[abs_end:span.raw_span[0]]
        )
        if not re.fullmatch(r"[\s/()\[\],;–-]*?(?:miladi\s*)?[\s/()\[\],;–-]*", between):
            continue
        year = int(match.group("year"))
        month = _MILADI_MONTHS[match.group("month")]
        day_start = int(match.group("day"))
        day_end = int(match.group("day_end") or day_start)
        try:
            start = date(year, month, day_start)
            end = date(year, month, day_end)
        except ValueError:
            continue
        paired.append((min(start, end), max(start, end)))
    return paired


def _within_span(target: date, span: CalendarDateSpan, tolerance_days: int) -> bool:
    target_jdn = _historical_miladi_to_jdn(target)
    start_jdn = _historical_miladi_to_jdn(span.start)
    end_jdn = _historical_miladi_to_jdn(span.end)
    return (start_jdn - tolerance_days) <= target_jdn <= (end_jdn + tolerance_days)


def _spans_overlap(pair: tuple[date, date], span: CalendarDateSpan, tolerance_days: int) -> bool:
    pair_start_jdn = _historical_miladi_to_jdn(pair[0])
    pair_end_jdn = _historical_miladi_to_jdn(pair[1])
    span_start_jdn = _historical_miladi_to_jdn(span.start)
    span_end_jdn = _historical_miladi_to_jdn(span.end)
    return (
        pair_start_jdn <= span_end_jdn + tolerance_days
        and pair_end_jdn >= span_start_jdn - tolerance_days
    )


def check_calendar_consistency(
    text: str,
    expected_miladi: Optional[date] = None,
) -> tuple[str, ...]:
    """Validate explicit Rumi/Hicri dates against paired Miladi dates and expected_miladi.

    Returns short mismatch codes ('rumi_date_mismatch', 'hicri_date_mismatch') when a
    converted Rumi or Hicri date contradicts its paired Miladi date or expected publication date.
    """
    if not text:
        return ()
    normalized = normalize_fact_text(text)
    spans = _extract_calendar_spans(normalized)
    if not spans:
        return ()

    issues: list[str] = []
    for span in spans:
        tolerance = 0 if span.calendar == "rumi" else HICRI_TOLERANCE_DAYS
        code = "rumi_date_mismatch" if span.calendar == "rumi" else "hicri_date_mismatch"

        paired = _extract_paired_miladi_spans(normalized, span)
        if paired:
            if not any(_spans_overlap(pair, span, tolerance) for pair in paired):
                issues.append(code)
            continue

        if expected_miladi is not None and abs(span.start.year - expected_miladi.year) <= 1:
            if not _within_span(expected_miladi, span, tolerance):
                issues.append(code)

    return tuple(dict.fromkeys(issues))
