"""Per-domain robots.txt compliance and polite crawl-delay throttling for Phase 3.

Role: Cache robots.txt rules per host so blocked paths are recorded cleanly as
`robots_blocked`, and space out consecutive requests to the same domain.
Inputs: Target URL, `httpx.Client`, user-agent string, and minimum domain delay.
Outputs: Boolean crawl permission checks and polite per-domain waits.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger("tx2assets")


class RobotsChecker:
    """Fetch, parse, and cache `robots.txt` policies per `(scheme, netloc)`."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        user_agent: str = "tx2assets",
        enabled: bool = True,
        timeout_s: float = 5.0,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s, follow_redirects=True)
        self._user_agent = user_agent
        self._enabled = enabled
        self._cache: dict[str, RobotFileParser | bool] = {}

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def is_allowed(self, url: str) -> bool:
        """Return True if `robots.txt` permits fetching `url`."""
        if not self._enabled:
            return True

        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False

        origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        policy = self._cache.get(origin)
        if policy is None:
            policy = self._fetch_policy(origin)
            self._cache[origin] = policy

        if isinstance(policy, bool):
            return policy
        return policy.can_fetch(self._user_agent, url)

    def _fetch_policy(self, origin: str) -> RobotFileParser | bool:
        robots_url = f"{origin}/robots.txt"
        try:
            response = self._client.get(
                robots_url,
                headers={"User-Agent": self._user_agent},
            )
        except httpx.HTTPError as exc:
            # Fail open when robots.txt is unreachable so transient DNS/timeouts don't block all.
            logger.debug("Could not fetch %s (%s); allowing target fetch.", robots_url, exc)
            return True

        if response.status_code in (401, 403):
            return False
        if response.status_code == 404 or response.status_code >= 500:
            return True
        if response.status_code >= 400:
            return True

        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        return parser


class DomainRateLimiter:
    """Enforce a minimum interval between consecutive requests to the same host."""

    def __init__(
        self,
        min_delay_s: float = 1.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_delay_s = max(0.0, min_delay_s)
        self._clock = clock
        self._sleep_fn = sleep_fn
        self._last_seen: dict[str, float] = {}

    def wait(self, url: str) -> None:
        """Sleep if needed before contacting the host in `url` again."""
        if self.min_delay_s <= 0:
            return
        host = (urlparse(url).hostname or "").lower()
        if not host:
            return

        now = self._clock()
        last = self._last_seen.get(host)
        if last is not None:
            elapsed = now - last
            if elapsed < self.min_delay_s:
                self._sleep_fn(self.min_delay_s - elapsed)
        self._last_seen[host] = self._clock()
