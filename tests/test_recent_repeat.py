"""The same event must not be published twice under two differently worded source sentences."""
from src.event_preparation import _repeats_recent_event


def _candidate(text: str, year: int, title: str) -> dict[str, object]:
    return {
        "text": text, "year": year, "_category": "events",
        "pages": [{
            "titles": {"canonical": title}, "title": title.replace("_", " "),
            "extract": f"{title.replace('_', ' ')}, {year} yılında imzalanan ve savaşı sona erdiren anlaşmadır. "
                       "Anlaşma taraflar arasında uzun görüşmelerden sonra imzalanmıştır.",
            "content_urls": {"desktop": {"page": f"https://tr.wikipedia.org/wiki/{title}"}},
        }],
    }


DAYTON = _candidate("Dayton Anlaşması imzalandı.", 1995, "Dayton_Anlaşması")


def test_same_source_page_and_year_is_a_repeat() -> None:
    assert _repeats_recent_event(DAYTON, [("Dayton Anlaşması", 1995)])
    assert _repeats_recent_event(DAYTON, [("Dayton Anlaşması", None)])


def test_other_year_or_page_is_not_a_repeat() -> None:
    assert not _repeats_recent_event(DAYTON, [("Dayton Anlaşması", 1996)])
    assert not _repeats_recent_event(DAYTON, [("Kore Savaşı", 1995)])
    assert not _repeats_recent_event(DAYTON, [])
