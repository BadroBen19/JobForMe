"""Polite collection transport; trusted configuration supplies all request origins."""

import asyncio
import re
import time
from collections import defaultdict
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

AGENT = "StudentJobAgent"
LIMIT = 12 * 1024 * 1024


class SourceError(Exception):
    pass


class Skipped(Exception):
    """A source that is configured but not usable yet (e.g. missing API keys)."""


class Robots:
    def __init__(self, text):
        groups, agents, rules = [], [], []
        for line in text.splitlines() + ["user-agent: sentinel"]:
            key, sep, val = line.partition("#")[0].partition(":")
            if not sep:
                continue
            key, val = key.strip().lower(), val.strip()
            if key == "user-agent":
                if rules:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(val.lower())
            elif agents and key in ("allow", "disallow", "crawl-delay", "request-rate"):
                rules.append((key, val))
        specific = [r for a, r in groups if any(x != "*" and x in AGENT.lower() for x in a)]
        self.rules = sum(specific or [r for a, r in groups if "*" in a], [])
        delays = [
            float(v)
            for k, v in self.rules
            if k == "crawl-delay" and re.fullmatch(r"\d+(?:\.\d+)?", v)
        ]
        for k, v in self.rules:
            if k == "request-rate" and (m := re.fullmatch(r"([1-9]\d*)/(\d+)", v)):
                delays.append(int(m[2]) / int(m[1]))
        self.delay = max(delays, default=0)

    def allows(self, url):
        u = urlsplit(url)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        matches = []
        for key, value in self.rules:
            if not value or key not in ("allow", "disallow"):
                continue
            pattern = re.escape(value.rstrip("$")).replace(r"\*", ".*")
            if re.match(pattern + ("$" if value.endswith("$") else ""), path):
                matches.append((len(value.replace("*", "").rstrip("$")), key == "allow"))
        return max(matches, default=(0, True))[1]


def retry_wait(response, attempt):
    header = response.headers.get("Retry-After", "")
    try:
        wait = (
            float(header)
            if header.isdigit()
            else (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds()
        )
    except (ValueError, TypeError, OverflowError):
        wait = 0
    return max(2**attempt, wait)


class Network:
    def __init__(self, client):
        self.client = client
        self.rules = {}
        self.locks = defaultdict(asyncio.Lock)
        self.last = {}

    async def _request(self, method, url, interval, **kwargs):
        origin = urlsplit(url).netloc
        for attempt in range(3):
            try:
                async with self.locks[origin]:
                    await asyncio.sleep(
                        max(0, self.last.get(origin, 0) + interval - time.monotonic())
                    )
                    self.last[origin] = time.monotonic()
                    async with self.client.stream(method, url, **kwargs) as res:
                        buf = bytearray()
                        async for block in res.aiter_bytes():
                            buf.extend(block)
                            if len(buf) > LIMIT:
                                raise SourceError("response_too_large")
                        response = httpx.Response(
                            res.status_code,
                            headers={
                                k: v
                                for k, v in res.headers.items()
                                if k.lower() not in ("content-encoding", "content-length")
                            },
                            content=bytes(buf),
                        )
                if response.status_code not in (429, 500, 502, 503, 504):
                    return response
                delay = retry_wait(response, attempt)
                if delay > 60:
                    raise SourceError("rate_limited")
            except httpx.TransportError:
                delay = 2**attempt
            if attempt < 2:
                await asyncio.sleep(delay)
        raise SourceError("source_unavailable")

    async def fetch(self, url, method="GET", interval=2, robots=True, **kwargs):
        u = urlsplit(url)
        if u.scheme != "https" or u.username or u.password:
            raise SourceError("invalid_origin")
        if not robots:
            # Authenticated, documented APIs used under their own terms. Their hosts
            # publish "Disallow: /" for crawlers, which does not apply to API clients.
            res = await self._request(method, url, interval, **kwargs)
            if res.status_code not in (200, 204, 206):
                raise SourceError(f"http_{res.status_code}")
            return res
        origin = f"https://{u.netloc}"
        if origin not in self.rules:
            r = await self._request("GET", origin + "/robots.txt", interval)
            if r.status_code in (404, 410):
                self.rules[origin] = Robots("")
            elif r.status_code == 200 and not r.text.lstrip().startswith("<"):
                self.rules[origin] = Robots(r.text)
            else:
                raise SourceError("robots_unavailable")
        policy = self.rules[origin]
        target = str(httpx.URL(url).copy_merge_params(kwargs.get("params") or {}))
        if not policy.allows(target) or policy.delay > 120:
            raise SourceError("robots_restricted")
        res = await self._request(method, url, max(interval, policy.delay), **kwargs)
        if res.status_code not in (200, 204, 206):
            raise SourceError(f"http_{res.status_code}")
        return res
