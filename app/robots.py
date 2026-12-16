"""robots.txt for the connectors that fetch from whatever site a listing links to (RFC 9309).

The call pages and documents come from dozens of institutions, and the list changes with every mart refresh, so
no one checks each site by hand. Before the first request to a host in a run the connector reads its robots.txt:
a path it disallows is not fetched, and its Crawl-delay (or Request-rate) spaces the requests to that host.
fers.mrpips.gov.pl, for one, asks for 5 seconds; the contracts' own delay is 1 second between any two requests.

As RFC 9309 says: robots.txt missing or refused (4xx) allows everything; one that cannot be read (5xx, network
error, still 429 after the client's retries) disallows the whole host for this run. A host that asks for a longer
delay than the contract's `max_crawl_delay_s` is skipped rather than fetched faster than it asks.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from app.http_client import FetchError

log = logging.getLogger(__name__)

# RFC 9309 2.5: crawlers must parse at least 500 KiB
MAX_ROBOTS_BYTES = 512 * 1024
# A refusal says nothing about the rules: no retries, and everything is allowed. 429 is left to the client's retries.
UNAVAILABLE = tuple(status for status in range(400, 500) if status != 429)


@dataclass
class HostRules:
    parser: RobotFileParser | None
    # Why the host is not fetched at all in this run, or None
    blocked: str | None = None
    delay_s: float = 0.0


@dataclass
class RobotsPolicy:
    http: object
    user_agent: str
    max_crawl_delay_s: float = 30.0
    # Looked up on each call, so that tests can patch app.robots.time
    clock: Callable[[], float] = lambda: time.monotonic()
    sleep: Callable[[float], None] = lambda seconds: time.sleep(seconds)
    _hosts: dict[str, HostRules] = field(default_factory=dict)
    _last_request: dict[str, float] = field(default_factory=dict)

    def refusal(self, url: str) -> str | None:
        """Why url must not be fetched, or None when robots.txt allows it."""
        rules = self._rules(url)
        if rules.blocked:
            return rules.blocked
        if rules.parser is not None and not rules.parser.can_fetch(self.user_agent, url):
            return "disallowed by robots.txt"
        return None

    def wait(self, url: str) -> None:
        """Sleep until the host's crawl delay has passed since the last request to it."""
        host = _host(url)
        delay = self._rules(url).delay_s
        last = self._last_request.get(host)
        if delay and last is not None:
            remaining = delay - (self.clock() - last)
            if remaining > 0:
                self.sleep(remaining)
        self._last_request[host] = self.clock()

    def _rules(self, url: str) -> HostRules:
        host = _host(url)
        if host not in self._hosts:
            self._hosts[host] = self._read(url)
        return self._hosts[host]

    def _read(self, url: str) -> HostRules:
        host = _host(url)
        # Pages are fetched over https first (call_pages._get), so their rules are the https origin's
        origins = [f"https://{host}"] + ([f"http://{host}"] if urlsplit(url).scheme == "http" else [])
        for origin in origins:
            self._last_request[host] = self.clock()
            try:
                resp = self.http.get(f"{origin}/robots.txt", ok_statuses=UNAVAILABLE)
            except FetchError as exc:
                log.info("robots: %s/robots.txt unreachable (%s)", origin, exc)
                continue
            if resp.status_code in UNAVAILABLE:
                return HostRules(parser=None)
            return self._parse(host, resp.content[:MAX_ROBOTS_BYTES].decode("utf-8", errors="replace"))
        return HostRules(parser=None, blocked="robots.txt unreachable: host skipped in this run")

    def _parse(self, host: str, text: str) -> HostRules:
        parser = RobotFileParser()
        parser.parse(text.splitlines())
        delay = float(parser.crawl_delay(self.user_agent) or 0)
        rate = parser.request_rate(self.user_agent)
        if rate and rate.requests:
            delay = max(delay, rate.seconds / rate.requests)
        if delay > self.max_crawl_delay_s:
            reason = f"robots.txt asks for {delay:g} s between requests, more than {self.max_crawl_delay_s:g} s"
            log.warning("robots: %s: %s", host, reason)
            return HostRules(parser=parser, blocked=reason, delay_s=delay)
        if delay:
            log.info("robots: %s asks for %g s between requests", host, delay)
        return HostRules(parser=parser, delay_s=delay)


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower()
