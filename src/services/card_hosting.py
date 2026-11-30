"""Cloudflare R2 uploader for history cards (S3-compatible PutObject, SigV4 over httpx)."""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from src.core.logger import logger


@dataclass(frozen=True)
class R2Config:
    account_id: str
    access_key_id: str
    secret_access_key: str
    bucket_name: str
    public_base_url: str


def _text(value: object) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    raw = getter() if callable(getter) else value
    return raw.strip() if isinstance(raw, str) else ""


def r2_config_from_settings(cfg) -> R2Config | None:
    values = [_text(getattr(cfg, name, None)) for name in (
        "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME", "R2_PUBLIC_BASE_URL")]
    return R2Config(*values) if all(values) else None


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def build_sigv4_headers(method: str, host: str, canonical_uri: str, payload: bytes, content_type: str,
                        access_key_id: str, secret_access_key: str, now_utc: datetime | None = None,
                        region: str = "auto", service: str = "s3") -> dict[str, str]:
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()
    signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
    canonical_headers = (f"content-type:{content_type}\nhost:{host}\n"
                         f"x-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n")
    canonical_request = "\n".join((method.upper(), quote(canonical_uri, safe="/-_.~"), "",
                                   canonical_headers, signed_headers, payload_hash))
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(("AWS4-HMAC-SHA256", amz_date, scope,
                                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()))
    key = _hmac(("AWS4" + secret_access_key).encode("utf-8"), date_stamp)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "Host": host,
        "Content-Type": content_type,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "Authorization": (f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
                          f"SignedHeaders={signed_headers}, Signature={signature}"),
    }


async def upload_card_to_r2(local_path: str | Path, object_key: str, config: R2Config,
                            timeout: float = 15.0) -> str | None:
    """Upload a PNG and return its public URL; None on any failure (callers fall back safely)."""
    try:
        payload = Path(local_path).read_bytes()
        key = object_key.lstrip("/")
        host = f"{config.account_id}.r2.cloudflarestorage.com"
        uri = f"/{config.bucket_name}/{key}"
        headers = build_sigv4_headers("PUT", host, uri, payload, "image/png",
                                      config.access_key_id, config.secret_access_key)
        headers.pop("Host")  # httpx derives Host from the URL; it is still part of the signature
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.put(f"https://{host}{quote(uri, safe='/-_.~')}", content=payload,
                                        headers=headers)
        if not response.is_success:
            logger.warning("R2 card upload rejected status={}", response.status_code)
            return None
        return f"{config.public_base_url.rstrip('/')}/{key}"
    except (httpx.HTTPError, OSError) as error:
        logger.warning("R2 card upload failed ({})", type(error).__name__)
        return None
