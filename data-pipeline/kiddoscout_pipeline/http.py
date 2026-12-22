"""HTTP fetching with retries, robots.txt compliance, per-host politeness and fixture mode."""
from __future__ import annotations

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

USER_AGENT = "KiddoScoutDataBot/1.0 (+https://z6bfz9fvwy-star.github.io/kiddoscout/)"
ROBOTS_TOKEN = "kiddoscoutdatabot"
# Longest we honour a robots.txt Crawl-delay for; larger delays cap here (still polite, keeps CI bounded).
MAX_CRAWL_DELAY = 10.0
MIN_HOST_INTERVAL = 1.0


class FetchError(Exception):
    pass


def fetch(url: str, *, timeout: float = 20, retries: int = 2, headers: Optional[Dict[str, str]] = None,
          data: Optional[bytes] = None) -> bytes:
    """Fetch ``url`` (http(s) or file://). Retries on network errors and 5xx/429."""
    if url.startswith("file://"):
        path = urllib.parse.unquote(urllib.parse.urlparse(url).path)
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError as e:
            raise FetchError(str(e)) from e
    hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    hdrs.update(headers or {})
    last: Exception = FetchError("no attempt")
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = FetchError(f"HTTP {e.code}")
            if e.code < 500 and e.code != 429:
                break
        except Exception as e:  # URLError, timeout, connection reset
            last = FetchError(f"{type(e).__name__}: {e}")
        if attempt < retries:
            time.sleep(2 * (attempt + 1))
    raise last


# ---------------------------------------------------------------- robots.txt

def parse_robots(text: str, token: str = ROBOTS_TOKEN) -> Tuple[List[Tuple[str, bool]], Optional[float]]:
    """Return (rules, crawl_delay) applying to ``token``.

    Unlike ``urllib.robotparser`` this merges *all* groups that name the agent (or ``*``
    when no group names it), per RFC 9309, so a trailing ``User-agent: * / Disallow: /``
    group is honoured.
    """
    groups: List[Tuple[List[str], List[Tuple[str, bool]], Optional[float]]] = []
    agents: List[str] = []
    rules: List[Tuple[str, bool]] = []
    delay: Optional[float] = None
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip().lower(), val.strip()
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules, delay))
                agents, rules, delay, in_rules = [], [], None, False
            agents.append(val.lower())
        elif key in ("allow", "disallow"):
            in_rules = True
            if val or key == "allow":
                rules.append((val, key == "allow"))
        elif key == "crawl-delay":
            in_rules = True
            try:
                delay = float(val)
            except ValueError:
                pass
    if agents:
        groups.append((agents, rules, delay))
    named = [g for g in groups if any(a != "*" and a in token for a in g[0])]
    chosen = named or [g for g in groups if "*" in g[0]]
    all_rules: List[Tuple[str, bool]] = []
    max_delay: Optional[float] = None
    for _, r, d in chosen:
        all_rules.extend(r)
        if d is not None:
            max_delay = d if max_delay is None else max(max_delay, d)
    return all_rules, max_delay


def _rule_matches(pattern: str, path: str) -> bool:
    import re
    if not pattern:
        return False
    rx = "^" + re.escape(pattern).replace(r"\*", ".*")
    if rx.endswith(r"\$"):
        rx = rx[:-2] + "$"
    return re.match(rx, path) is not None


def robots_allows(rules: List[Tuple[str, bool]], path: str) -> bool:
    best_len, allowed = -1, True
    for pattern, allow in rules:
        if _rule_matches(pattern, path):
            ln = len(pattern)
            if ln > best_len or (ln == best_len and allow):
                best_len, allowed = ln, allow
    return allowed


class Fetcher:
    """Polite fetcher used by sources. In fixture mode, reads ``fixture_dir/<name>`` instead."""

    def __init__(self, fixture_dir: Optional[str] = None, check_robots: bool = True, no_network: bool = False):
        self.fixture_dir = fixture_dir
        self.no_network = no_network
        self.check_robots = check_robots
        self._robots: Dict[str, Tuple[List[Tuple[str, bool]], Optional[float]]] = {}
        self._last: Dict[str, float] = {}
        self.request_count = 0

    @property
    def offline(self) -> bool:
        return self.fixture_dir is not None or self.no_network

    def _host_rules(self, url: str) -> Tuple[List[Tuple[str, bool]], Optional[float]]:
        p = urllib.parse.urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self._robots:
            try:
                text = fetch(origin + "/robots.txt", timeout=15, retries=1).decode("utf-8", "replace")
                self._robots[origin] = parse_robots(text)
            except FetchError as e:
                if str(e).startswith("HTTP 4"):
                    self._robots[origin] = ([], None)  # no robots.txt → allowed
                else:
                    raise FetchError(f"robots.txt unavailable: {e}")
        return self._robots[origin]

    def robots_ok(self, url: str) -> bool:
        rules, _ = self._host_rules(url)
        p = urllib.parse.urlparse(url)
        path = p.path or "/"
        if p.query:
            path += "?" + p.query
        return robots_allows(rules, path)

    def get(self, url: str, fixture: Optional[str] = None, *, timeout: float = 20, retries: int = 2,
            headers: Optional[Dict[str, str]] = None, data: Optional[bytes] = None, robots: bool = True) -> bytes:
        if self.fixture_dir is not None:
            if not fixture:
                raise FetchError(f"no fixture for {url}")
            path = os.path.join(self.fixture_dir, fixture)
            if not os.path.exists(path):
                raise FetchError(f"fixture missing: {fixture}")
            with open(path, "rb") as f:
                return f.read()
        if self.no_network:
            raise FetchError("offline")
        delay = MIN_HOST_INTERVAL
        if self.check_robots and robots and url.startswith("http"):
            rules, crawl_delay = self._host_rules(url)
            if not self.robots_ok(url):
                raise FetchError("disallowed by robots.txt")
            if crawl_delay:
                delay = max(delay, min(crawl_delay, MAX_CRAWL_DELAY))
        host = urllib.parse.urlparse(url).netloc
        wait = self._last.get(host, 0) + delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            self.request_count += 1
            return fetch(url, timeout=timeout, retries=retries, headers=headers, data=data)
        finally:
            self._last[host] = time.monotonic()
