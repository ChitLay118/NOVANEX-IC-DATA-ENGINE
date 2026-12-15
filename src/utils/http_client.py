"""Resilient HTTP client with retry/backoff, size limits, rate-limit, and robots.txt checks."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

from src.utils.security import mask_secrets, validate_url

try:
    import requests as _requests  # type: ignore
except ImportError:  # pragma: no cover
    _requests = None

logger = logging.getLogger("novanex.http")


@dataclass
class HttpResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b""
    url: str = ""
    not_modified: bool = False

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class HttpClientError(RuntimeError):
    """Raised when an HTTP request fails after retries or violates size/security limits."""


class HttpClient:
    """HTTP client supporting exponential backoff, rate limits, and size caps."""

    def __init__(
        self,
        user_agent: str = "NOVANEX-IC-DATA-ENGINE/1.0",
        timeout_seconds: int = 20,
        max_retries: int = 3,
        backoff_base_seconds: float = 1.5,
        max_download_bytes: int = 52_428_800,
        respect_robots_txt: bool = True,
        rate_limit_min_remaining: int = 5,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.max_download_bytes = max_download_bytes
        self.respect_robots_txt = respect_robots_txt
        self.rate_limit_min_remaining = rate_limit_min_remaining
        self._robots_cache: dict[str, RobotFileParser | None] = {}

    def is_allowed_by_robots(self, url: str) -> bool:
        """Check robots.txt permission when respect_robots_txt is enabled."""
        if not self.respect_robots_txt:
            return True
        parsed = urlparse(url)
        if parsed.netloc == "api.github.com" or parsed.netloc == "raw.githubusercontent.com":
            return True
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_cache:
            rp = RobotFileParser()
            robots_url = f"{origin}/robots.txt"
            try:
                resp = self._raw_request("GET", robots_url, headers={"User-Agent": self.user_agent}, max_bytes=262_144)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                    self._robots_cache[origin] = rp
                else:
                    self._robots_cache[origin] = None
            except Exception:
                self._robots_cache[origin] = None
        cached = self._robots_cache[origin]
        if cached is None:
            return True
        return cached.can_fetch(self.user_agent, url)

    def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
        check_robots: bool = False,
    ) -> HttpResponse:
        return self.request("GET", url, headers=headers, max_bytes=max_bytes, check_robots=check_robots)

    def head(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        return self.request("HEAD", url, headers=headers, max_bytes=0, check_robots=False)

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
        check_robots: bool = False,
    ) -> HttpResponse:
        if not validate_url(url):
            raise HttpClientError(f"Invalid or unsafe URL: {url}")
        if check_robots and not self.is_allowed_by_robots(url):
            raise HttpClientError(f"Blocked by robots.txt policy: {url}")

        req_headers = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update(headers)
        limit = self.max_download_bytes if max_bytes is None else max_bytes

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._raw_request(method, url, headers=req_headers, max_bytes=limit)
                self._handle_rate_limit_headers(resp.headers)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    delay = self._retry_delay(resp.headers, attempt)
                    logger.warning("Transient HTTP %s from %s; retrying in %.1fs", resp.status_code, url, delay)
                    time.sleep(delay)
                    continue
                return resp
            except HttpClientError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.backoff_base_seconds * (2 ** attempt)
                    logger.warning(
                        "HTTP request error for %s (%s); retrying in %.1fs",
                        url,
                        mask_secrets(str(exc)),
                        delay,
                    )
                    time.sleep(delay)
        raise HttpClientError(f"HTTP {method} failed for {url}: {mask_secrets(str(last_error))}")

    def _retry_delay(self, headers: dict[str, str], attempt: int) -> float:
        retry_after = headers.get("retry-after") or headers.get("Retry-After")
        if retry_after and retry_after.isdigit():
            return min(float(retry_after), 60.0)
        return min(self.backoff_base_seconds * (2 ** attempt), 30.0)

    def _handle_rate_limit_headers(self, headers: dict[str, str]) -> None:
        lowered = {k.lower(): v for k, v in headers.items()}
        remaining_raw = lowered.get("x-ratelimit-remaining")
        if remaining_raw is not None and remaining_raw.isdigit():
            remaining = int(remaining_raw)
            if remaining <= self.rate_limit_min_remaining:
                logger.warning("API rate limit low (%s remaining).", remaining)

    def _raw_request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        max_bytes: int,
    ) -> HttpResponse:
        if _requests is not None:
            resp = _requests.request(
                method=method,
                url=url,
                headers=headers,
                timeout=self.timeout_seconds,
                stream=True,
                allow_redirects=True,
            )
            try:
                content_length = resp.headers.get("Content-Length")
                if content_length and content_length.isdigit() and max_bytes > 0:
                    if int(content_length) > max_bytes:
                        raise HttpClientError(
                            f"Remote payload ({content_length} bytes) exceeds max limit ({max_bytes} bytes)."
                        )
                chunks: list[bytes] = []
                total = 0
                if method.upper() != "HEAD":
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if max_bytes > 0 and total > max_bytes:
                            raise HttpClientError(
                                f"Downloaded stream exceeded max limit ({max_bytes} bytes)."
                            )
                        chunks.append(chunk)
                norm_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                return HttpResponse(
                    status_code=resp.status_code,
                    headers=norm_headers,
                    content=b"".join(chunks),
                    url=str(resp.url),
                    not_modified=(resp.status_code == 304),
                )
            finally:
                resp.close()

        req = Request(url, headers=headers, method=method.upper())
        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                norm_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                content_length = norm_headers.get("content-length")
                if content_length and content_length.isdigit() and max_bytes > 0:
                    if int(content_length) > max_bytes:
                        raise HttpClientError(
                            f"Remote payload ({content_length} bytes) exceeds max limit ({max_bytes} bytes)."
                        )
                data = b""
                if method.upper() != "HEAD":
                    chunks = []
                    total = 0
                    while True:
                        block = resp.read(65536)
                        if not block:
                            break
                        total += len(block)
                        if max_bytes > 0 and total > max_bytes:
                            raise HttpClientError(
                                f"Downloaded stream exceeded max limit ({max_bytes} bytes)."
                            )
                        chunks.append(block)
                    data = b"".join(chunks)
                return HttpResponse(
                    status_code=getattr(resp, "status", 200),
                    headers=norm_headers,
                    content=data,
                    url=resp.geturl(),
                    not_modified=False,
                )
        except HTTPError as err:
            norm_headers = {str(k).lower(): str(v) for k, v in err.headers.items()} if err.headers else {}
            body = err.read(65536) if err.fp else b""
            return HttpResponse(
                status_code=err.code,
                headers=norm_headers,
                content=body,
                url=url,
                not_modified=(err.code == 304),
            )
        except URLError as err:
            raise RuntimeError(str(err.reason)) from err
