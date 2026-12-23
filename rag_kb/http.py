"""A polite HTTP client: one identity, robots.txt, per-host rate limit, retries, conditional GET."""
from __future__ import annotations

import time
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


@dataclass
class Response:
    status: int
    url: str
    text: str = ""
    content_type: str = ""
    etag: str | None = None
    last_modified: str | None = None

    @property
    def not_modified(self) -> bool:
        return self.status == 304

    @property
    def gone(self) -> bool:
        return self.status in (404, 410)


class RobotsDisallowed(Exception):
    pass


class PoliteClient:
    def __init__(self, user_agent: str, min_interval: float = 1.0, timeout: float = 30.0):
        self.user_agent = user_agent
        self.min_interval = min_interval
        self._client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip"},
            timeout=timeout,
            follow_redirects=True,
        )
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def close(self) -> None:
        self._client.close()

    def _wait(self, host: str) -> None:
        delay = self._last_hit.get(host, 0) + self.min_interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._last_hit[host] = time.monotonic()

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser: urllib.robotparser.RobotFileParser | None = None
            try:
                self._wait(parts.netloc)
                r = self._client.get(origin + "/robots.txt")
                if r.status_code == 200 and "text/plain" in r.headers.get("content-type", ""):
                    parser = urllib.robotparser.RobotFileParser()
                    parser.parse(r.text.splitlines())
            except httpx.HTTPError:
                parser = None  # robots.txt unreachable: treated as "no rules"
            self._robots[origin] = parser
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        params: dict | None = None,
        retries: int = 3,
        check_robots: bool = True,
    ) -> Response:
        if check_robots and not self.allowed(url):
            raise RobotsDisallowed(url)
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        host = urlsplit(url).netloc
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            self._wait(host)
            try:
                r = self._client.get(url, headers=headers, params=params)
            except httpx.HTTPError as e:
                last_error = e
                time.sleep(2**attempt)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = r.headers.get("retry-after", "")
                time.sleep(min(float(retry_after), 60) if retry_after.isdigit() else 2 ** (attempt + 1))
                continue
            return Response(
                status=r.status_code,
                url=str(r.url),
                text=r.text if r.status_code == 200 else "",
                content_type=r.headers.get("content-type", ""),
                etag=r.headers.get("etag"),
                last_modified=r.headers.get("last-modified"),
            )
        raise httpx.HTTPError(f"giving up on {url}: {last_error}")
