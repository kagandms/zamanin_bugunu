from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from src.services import card_hosting
from src.services.card_hosting import R2Config, build_sigv4_headers, r2_config_from_settings, upload_card_to_r2

CONFIG = R2Config("acct", "AKID", "s3cr3t", "bucket", "https://cards.example.com/")
NOW = datetime(2026, 11, 30, 9, 15, 30, tzinfo=timezone.utc)


def _settings(**overrides: object) -> SimpleNamespace:
    values = dict(R2_ACCOUNT_ID="acct", R2_ACCESS_KEY_ID="AKID", R2_SECRET_ACCESS_KEY=SecretStr("s3cr3t"),
                  R2_BUCKET_NAME="bucket", R2_PUBLIC_BASE_URL="https://cards.example.com/")
    values.update(overrides)
    return SimpleNamespace(**values)


def test_config_from_settings_complete() -> None:
    assert r2_config_from_settings(_settings()) == CONFIG


@pytest.mark.parametrize("field", ["R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
                                   "R2_BUCKET_NAME", "R2_PUBLIC_BASE_URL"])
@pytest.mark.parametrize("empty", [None, "", "  "])
def test_config_from_settings_missing_field(field: str, empty: object) -> None:
    assert r2_config_from_settings(_settings(**{field: empty})) is None


def test_config_from_settings_empty_secret() -> None:
    assert r2_config_from_settings(_settings(R2_SECRET_ACCESS_KEY=SecretStr(""))) is None


def test_sigv4_headers_are_deterministic_and_well_formed() -> None:
    payload = b"png-bytes"
    args = ("PUT", "acct.r2.cloudflarestorage.com", "/bucket/cards/a.png", payload, "image/png",
            "AKID", "s3cr3t")
    headers = build_sigv4_headers(*args, now_utc=NOW)
    assert headers == build_sigv4_headers(*args, now_utc=NOW)
    assert headers["Host"] == "acct.r2.cloudflarestorage.com"
    assert headers["Content-Type"] == "image/png"
    assert headers["x-amz-date"] == "20261130T091530Z"
    assert headers["x-amz-content-sha256"] == hashlib.sha256(payload).hexdigest()
    auth = headers["Authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKID/20261130/auto/s3/aws4_request, ")
    assert "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date" in auth
    assert len(auth.rsplit("Signature=", 1)[1]) == 64
    assert "s3cr3t" not in auth


def test_sigv4_signature_depends_on_secret_and_payload() -> None:
    base = ("PUT", "h", "/b/k.png", b"a", "image/png", "AKID")
    first = build_sigv4_headers(*base, "one", now_utc=NOW)["Authorization"]
    assert first != build_sigv4_headers(*base, "two", now_utc=NOW)["Authorization"]
    other = build_sigv4_headers("PUT", "h", "/b/k.png", b"b", "image/png", "AKID", "one", now_utc=NOW)
    assert first != other["Authorization"]


class _Client:
    behaviour: object = httpx.Response(200)
    sent: dict[str, object] = {}

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> "_Client":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def put(self, url: str, content: bytes, headers: dict[str, str]) -> httpx.Response:
        type(self).sent = {"url": url, "content": content, "headers": headers}
        if isinstance(self.behaviour, Exception):
            raise self.behaviour
        return self.behaviour  # type: ignore[return-value]


@pytest.fixture()
def png(tmp_path):
    path = tmp_path / "card.png"
    path.write_bytes(b"\x89PNG fake")
    return path


@pytest.mark.asyncio
async def test_upload_returns_public_url_on_200(monkeypatch, png) -> None:
    monkeypatch.setattr(card_hosting.httpx, "AsyncClient", _Client)
    _Client.behaviour = httpx.Response(200)
    url = await upload_card_to_r2(png, "/cards/2026/11/30/a.png", CONFIG)
    assert url == "https://cards.example.com/cards/2026/11/30/a.png"
    assert _Client.sent["url"] == "https://acct.r2.cloudflarestorage.com/bucket/cards/2026/11/30/a.png"
    assert _Client.sent["content"] == b"\x89PNG fake"
    assert _Client.sent["headers"]["Content-Type"] == "image/png"
    assert _Client.sent["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256 ")


@pytest.mark.parametrize("status", [403, 500])
@pytest.mark.asyncio
async def test_upload_returns_none_on_http_error(monkeypatch, png, status) -> None:
    monkeypatch.setattr(card_hosting.httpx, "AsyncClient", _Client)
    _Client.behaviour = httpx.Response(status)
    assert await upload_card_to_r2(png, "cards/a.png", CONFIG) is None


@pytest.mark.asyncio
async def test_upload_returns_none_on_network_error_without_leaking_secrets(monkeypatch, png) -> None:
    monkeypatch.setattr(card_hosting.httpx, "AsyncClient", _Client)
    _Client.behaviour = httpx.ConnectError("boom s3cr3t")
    messages: list[str] = []
    monkeypatch.setattr(card_hosting.logger, "warning", lambda msg, *a, **k: messages.append(msg.format(*a)))
    assert await upload_card_to_r2(png, "cards/a.png", CONFIG) is None
    assert messages and not any("s3cr3t" in m or "AKID" in m for m in messages)


@pytest.mark.asyncio
async def test_upload_returns_none_when_file_missing(tmp_path) -> None:
    assert await upload_card_to_r2(tmp_path / "missing.png", "cards/a.png", CONFIG) is None
