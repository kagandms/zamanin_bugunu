import asyncio
import httpx
import os
from urllib.parse import urlsplit
from src.core.config import settings
from src.core.logger import logger
from src.services.content_service import WIKIMEDIA_USER_AGENT

BROWSER_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
RATE_LIMIT_RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 10.0


def request_headers(url: str) -> dict[str, str]:
    """Wikimedia asks bots to identify themselves and rate-limits browser impersonators."""
    host = urlsplit(url).hostname or ""
    if host.endswith((".wikimedia.org", ".wikipedia.org")):
        return {"User-Agent": WIKIMEDIA_USER_AGENT}
    return {"User-Agent": BROWSER_USER_AGENT, "Referer": "https://www.google.com"}


def retry_delay(value: str | None, attempt: int) -> float:
    """Honor a numeric Retry-After up to the cap; otherwise back off a little more each attempt."""
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER_SECONDS)
    except (TypeError, ValueError):
        return 2.0 * attempt

class ImageService:
    def __init__(self):
        self.max_size = 5 * 1024 * 1024 # 5MB

    async def download_image(self, url: str, filename: str = "temp_image.jpg") -> str:
        """Downloads an image from URL, waiting and retrying when the host rate-limits."""
        async with httpx.AsyncClient(follow_redirects=True) as client:
            try:
                for attempt in range(1, RATE_LIMIT_RETRIES + 2):
                    async with client.stream("GET", url, headers=request_headers(url), timeout=20.0) as resp:
                        if resp.status_code == 200:
                            return await self._save(resp, filename)
                        logger.warning(f"Image download failed: {resp.status_code}")
                        if resp.status_code != 429 or attempt > RATE_LIMIT_RETRIES:
                            return None
                        delay = retry_delay(resp.headers.get("Retry-After"), attempt)
                    await asyncio.sleep(delay)
            except Exception as e:
                logger.error(f"Image download error: {type(e).__name__}")
                return None

    async def _save(self, resp: httpx.Response, filename: str) -> str | None:
        with open(filename, "wb") as f:
            total_downloaded = 0
            async for chunk in resp.aiter_bytes():
                f.write(chunk)
                total_downloaded += len(chunk)
                if total_downloaded > self.max_size:
                    logger.warning("Image too large, aborting.")
                    return None
        return filename

    def cleanup(self, filename: str):
        """Removes the temporary file."""
        if os.path.exists(filename):
            os.remove(filename)
            logger.debug(f"Cleaned up {filename}")
