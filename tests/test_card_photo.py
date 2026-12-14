"""Card pictures: no one-sided leader portraits, whole portraits, and polite retried downloads."""
import asyncio

import pytest
from PIL import Image

import src.services.image_service as image_module
from src.event_preparation import _neutral_image, is_person_page
from src.services.card_renderer import _fit_photo
from src.services.content_service import WIKIMEDIA_USER_AGENT


def _page(description: str | None, extract: str = "", name: str = "photo.jpg") -> dict[str, object]:
    return {"description": description, "extract": extract,
            "thumbnail": {"source": f"https://upload.wikimedia.org/{name}"}}


@pytest.mark.parametrize("page", [
    _page("Bosnalı siyasetçi (1925 – 2003)"),
    _page("Sırbistan'ın ilk cumhurbaşkanı"),
    _page("İtalyan diktatör"),
    _page(None, "Hans Blix, (d. 28 Haziran 1928, Uppsala) İsveçli eski başkan."),
])
def test_person_pages_are_recognised(page: dict[str, object]) -> None:
    assert is_person_page(page)


@pytest.mark.parametrize("page", [
    _page("1995'te Bosna Savaşı'nı sona erdiren barış antlaşması"),
    _page("Doğu Roma ve Osmanlı imparatorluklarının başkenti"),
    _page(None, "Hırvatistan Savaşı, 1991-1995 yılları arasında yaşanan savaştır."),
    _page("II. Abdülhamid padişah iken ilan edilen anayasal dönem"),
    _page("Türk halterci"),
])
def test_places_and_events_are_not_person_pages(page: dict[str, object]) -> None:
    assert not is_person_page(page)


def test_conflict_event_skips_a_leader_portrait_but_a_death_keeps_its_subject() -> None:
    pages = [_page("Bosnalı siyasetçi", name="leader.jpg"), _page("barış antlaşması", name="signing.jpg")]
    assert _neutral_image({"_category": "events", "pages": pages})[0].endswith("signing.jpg")
    assert _neutral_image({"_category": "events", "pages": pages[:1]}) is None
    assert _neutral_image({"_category": "deaths", "pages": pages[:1]})[0].endswith("leader.jpg")


def test_portrait_photo_is_not_cropped() -> None:
    portrait = Image.new("RGB", (300, 400), "white")
    portrait.paste((255, 0, 0), (0, 0, 300, 20))  # a marker on the very top, where a head would be
    fitted = _fit_photo(portrait, 960, 520)
    assert fitted.size == (960, 520)
    red, green, _ = fitted.getpixel((480, 8))
    assert red > 200 and green < 60


def test_download_identifies_the_bot_and_retries_a_rate_limit(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    statuses = [429, 200]
    seen: list[dict[str, str]] = []

    class Response:
        def __init__(self, status: int) -> None:
            self.status_code, self.headers = status, {"Retry-After": "0"}

        async def aiter_bytes(self):
            yield b"image"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    class Client:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def stream(self, method: str, url: str, headers: dict[str, str], timeout: float) -> Response:
            seen.append(headers)
            return Response(statuses.pop(0))

    monkeypatch.setattr(image_module.httpx, "AsyncClient", Client)
    target = str(tmp_path / "photo.jpg")

    result = asyncio.run(image_module.ImageService().download_image("https://upload.wikimedia.org/a.jpg", target))

    assert result == target
    assert [headers["User-Agent"] for headers in seen] == [WIKIMEDIA_USER_AGENT] * 2
