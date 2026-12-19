"""Bounded Playwright crawler with a relevance-driven frontier and page-level recovery."""
from __future__ import annotations

import heapq
import logging
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from playwright.sync_api import Browser, Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright

from .config import Settings
from .models import CrawlResult, Issue, Link
from .preprocess import DOM_SNAPSHOT, page_from_snapshot
from .urls import canonical, localized, public_host, same_site, score_link

LOG = logging.getLogger(__name__)
USER_AGENT = "LeadLensBot/1.0 (public company research; respects robots.txt)"
BLOCKED = ("verify you are human", "checking your browser", "attention required", "just a moment", "access denied", "captcha")


class Robots:
    def __init__(self, domain: str, timeout: float):
        self.domain = domain
        self.timeout = min(timeout, 10)
        self.cache: dict[str, tuple[RobotFileParser | None, str]] = {}

    def allowed(self, url: str) -> tuple[bool, str]:
        u = urlsplit(url)
        host = u.hostname or ""
        origin = f"{u.scheme}://{u.netloc}"
        if origin not in self.cache:
            robots_url = origin + "/robots.txt"
            parser = RobotFileParser(robots_url)
            try:
                with httpx.Client(timeout=self.timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=False) as client:
                    r = client.get(robots_url)
                    for _ in range(3):
                        if not r.is_redirect:
                            break
                        next_url = canonical(r.headers.get("location", ""), str(r.url))
                        if not next_url or not same_site(next_url, self.domain) or not public_host(urlsplit(next_url).hostname or ""):
                            raise ValueError("robots redirect outside scope")
                        r = client.get(next_url)
                if r.status_code in (404, 410):
                    parser.parse([])
                    self.cache[origin] = (parser, "")
                elif r.status_code == 200:
                    parser.parse(r.text[:250000].splitlines())
                    self.cache[origin] = (parser, "")
                else:
                    self.cache[origin] = (None, f"robots.txt unavailable: HTTP {r.status_code}")
            except (httpx.HTTPError, ValueError) as exc:
                self.cache[origin] = (None, f"robots.txt unavailable: {type(exc).__name__}")
        parser, reason = self.cache[origin]
        return (False, reason) if parser is None else (parser.can_fetch(USER_AGENT, url), "robots.txt disallows URL")

    def crawl_delay(self, url: str) -> float:
        u = urlsplit(url)
        parser, _ = self.cache.get(f"{u.scheme}://{u.netloc}", (None, ""))
        return float((parser.crawl_delay(USER_AGENT) or parser.crawl_delay("*") or 0) if parser else 0)


class BrowserCrawler:
    """One browser per batch, isolated browser context per company."""
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pw = None
        self._browser: Browser | None = None

    def __enter__(self):
        self._pw = sync_playwright().start()
        try:
            options = {"headless": not self.settings.headed}
            if self.settings.chromium_executable:
                options["executable_path"] = self.settings.chromium_executable
            self._browser = self._pw.chromium.launch(**options)
        except Exception:
            self._pw.stop()
            raise
        return self

    def __exit__(self, *args):
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    def crawl_additional(self, domain: str, seeds: list[str]) -> CrawlResult:
        return self.crawl(domain, seeds=seeds, limit=self.settings.max_discovery_pages)

    def crawl(self, domain: str, seeds: list[str] | None = None, limit: int | None = None) -> CrawlResult:
        assert self._browser is not None
        result = CrawlResult()
        robots = Robots(domain, self.settings.nav_timeout)
        frontier: list[tuple[int, int, str]] = []
        queued, visited = set(), set()
        counter = 0
        blocked = False
        dns_cache: dict[str, bool] = {}

        def safe_host(host: str) -> bool:
            if host not in dns_cache:
                dns_cache[host] = public_host(host)
            return dns_cache[host]

        def enqueue(url: str, priority: int):
            nonlocal counter
            url = canonical(url)
            if url and same_site(url, domain) and url not in queued:
                queued.add(url)
                counter += 1
                heapq.heappush(frontier, (-priority, counter, url))

        def enqueue_probes(home_url: str, links: list[Link] | None = None):
            u = urlsplit(home_url)
            if seeds is not None:
                return
            priorities = [score_link(link, domain) for link in (links or [])]
            probes = []
            if max(priorities, default=0) < 35:
                probes.extend([("about", 14), ("company", 12)])
            if 40 not in priorities:
                probes.append(("team", 13))
                if not self.settings.tavily_api_key:
                    probes.append(("leadership", 11))
            if 26 not in priorities:
                probes.append(("contact", 9))
            if 17 not in priorities:
                probes.append(("pricing", 8))
            # Real relevant links outrank path guesses.
            for path, priority in probes:
                enqueue(f"{u.scheme}://{u.netloc}/{path}", priority)

        if seeds is None:
            enqueue("https://" + domain, 100)
        else:
            for url in seeds:
                enqueue(url, 100)
        context = self._browser.new_context(accept_downloads=False, service_workers="block",
                                            user_agent=USER_AGENT)
        last = 0.0
        route_issue: list[str] = []

        def route_handler(route):
            request = route.request
            try:
                url = request.url
                u = urlsplit(url)
                if request.resource_type in ("image", "media", "font"):
                    route.abort()
                    return
                # Do not access private/local endpoints with any browser resource.
                if u.scheme in ("http", "https") and not safe_host(u.hostname or ""):
                    route.abort()
                    return
                # All top-level/frame document navigations must remain in scope.
                if request.is_navigation_request():
                    if not same_site(url, domain):
                        route_issue.append("navigation outside company scope")
                        route.abort()
                        return
                    allowed, reason = robots.allowed(url)
                    if not allowed:
                        route_issue.append(reason)
                        route.abort()
                        return
                route.continue_()
            except Exception:
                route.abort()

        context.route("**/*", route_handler)

        def issue(url: str, reason: str):
            LOG.warning("%s — %s", url, reason)
            result.issues.append(Issue(stage="crawl", url=url, reason=reason))

        try:
            while frontier and result.attempted < (self.settings.max_pages if limit is None else limit) and not blocked:
                _, _, url = heapq.heappop(frontier)
                if url in visited:
                    continue
                visited.add(url)
                result.attempted += 1
                if not safe_host(urlsplit(url).hostname or ""):
                    issue(url, "DNS lookup failed or host is not publicly routable")
                    if result.attempted == 1 and seeds is None:
                        enqueue("https://www." + domain, 99)
                    continue
                allowed, reason = robots.allowed(url)
                if not allowed:
                    issue(url, reason)
                    # Do not switch aliases in response to explicit robots disallow/block.
                    continue
                delay = max(self.settings.request_delay, robots.crawl_delay(url))
                if delay > 30:
                    issue(url, "robots.txt crawl delay exceeds run budget")
                    continue
                wait = delay - (time.monotonic() - last)
                if wait > 0:
                    time.sleep(wait)
                page = context.new_page()
                route_issue.clear()
                last = time.monotonic()
                LOG.info("Browsing %s", url)
                try:
                    response = page.goto(url, wait_until="domcontentloaded",
                                         timeout=self.settings.nav_timeout * 1000)
                    status = response.status if response else 0
                    if status in (401, 403, 429):
                        issue(url, f"HTTP {status}; stop rather than bypass access restrictions")
                        blocked = True
                        result.access_restricted = True
                        continue
                    if status >= 400:
                        issue(url, f"HTTP {status}")
                        if result.attempted == 1 and status != 503:
                            enqueue_probes(url)
                        continue
                    content_type = response.headers.get("content-type", "") if response else ""
                    if content_type and "html" not in content_type.lower():
                        issue(url, "Non-HTML response")
                        continue
                    if not same_site(page.url, domain):
                        issue(url, "Navigation left company scope")
                        continue
                    # Bounded hydration wait; no networkidle reliance.
                    page.locator("body").wait_for(state="attached", timeout=5000)
                    if self.settings.render_wait_ms:
                        page.wait_for_timeout(self.settings.render_wait_ms)
                    snap = page.evaluate(DOM_SNAPSHOT)
                    title = str(snap.get("title", "")).casefold()
                    body = str(snap.get("body", ""))[:1000].casefold()
                    if any(word in title or (len(body) < 500 and word in body) for word in BLOCKED):
                        issue(url, "Possible bot challenge; stopping without circumvention")
                        blocked = True
                        result.access_restricted = True
                        continue
                    final_url = canonical(page.url)
                    if not final_url or not same_site(final_url, domain):
                        issue(url, "Invalid final URL")
                        continue
                    if localized(final_url):
                        issue(url, "Localized redirect omitted from English-language crawl")
                        continue
                    # Some browser redirects may not re-enter the route handler.
                    # Recheck the destination before using its content.
                    allowed, reason = robots.allowed(final_url)
                    if not allowed:
                        issue(final_url, reason)
                        continue
                    visited.add(final_url)
                    data = page_from_snapshot(final_url, snap)
                    if not data.text and not data.emails:
                        issue(url, "No usable rendered content")
                    elif not any(p.url == final_url for p in result.pages):
                        result.pages.append(data)
                    if seeds is None:
                        for link in data.links:
                            priority = score_link(link, domain)
                            if priority:
                                enqueue(link.url, priority)
                    if result.attempted == 1 and seeds is None:
                        # Fallback paths compete only when the discovered identity pages are sparse.
                        enqueue_probes(final_url, data.links)
                except PlaywrightTimeout:
                    issue(url, "Navigation/render timeout; continuing")
                    if result.attempted == 1:
                        enqueue_probes(url)
                except PlaywrightError as exc:
                    # Preserve bounded Chromium network diagnostics rather than generic "Error".
                    import re
                    network = re.search(r"(?:net::ERR_[A-Z_]+|NS_ERROR_[A-Z_]+)", str(exc))
                    reason = route_issue[-1] if route_issue else (network.group(0) if network else type(exc).__name__)
                    issue(url, f"Browser error: {reason}")
                    if result.attempted == 1 and not route_issue:
                        enqueue_probes(url)
                finally:
                    page.close()
        finally:
            context.close()
        return result
