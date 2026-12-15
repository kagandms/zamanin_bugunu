"""Token refresh reports remaining lifetime and never writes a token value to the log."""
import asyncio

import pytest

import src.services.threads_service as module
from src.core.logger import logger


def _refresh(monkeypatch: pytest.MonkeyPatch, status: int, payload: dict[str, object]) -> str:
    class Response:
        status_code = status

        def json(self) -> dict[str, object]:
            return payload

    class Client:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str) -> Response:
            return Response()

    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    service = module.ThreadsService.__new__(module.ThreadsService)
    service.access_token = "secret-old-token"
    lines: list[str] = []
    sink = logger.add(lines.append, format="{level} {message}")
    try:
        asyncio.run(service.refresh_access_token())
    finally:
        logger.remove(sink)
    output = "".join(lines)
    assert "secret-" not in output
    return output


def test_long_lifetime_is_logged_as_information(monkeypatch: pytest.MonkeyPatch) -> None:
    output = _refresh(monkeypatch, 200, {"access_token": "secret-old-token", "expires_in": 60 * 86400})
    assert "INFO Threads token lifetime: 60 days." in output
    assert "WARNING" not in output


def test_short_lifetime_and_changed_token_warn(monkeypatch: pytest.MonkeyPatch) -> None:
    output = _refresh(monkeypatch, 200, {"access_token": "secret-new-token", "expires_in": 9 * 86400})
    assert "expires in 9 days" in output
    assert "different token" in output


def test_failed_refresh_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "WARNING Threads token refresh returned HTTP 400." in _refresh(monkeypatch, 400, {})
