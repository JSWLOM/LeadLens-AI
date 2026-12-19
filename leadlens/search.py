"""Optional search-engine enrichment for missing individual LinkedIn URLs."""
from __future__ import annotations
import logging
import re
import httpx

from .config import Settings
from .evidence import norm, person_match
from .models import CompanyResult, Issue
from .urls import canonical, is_linkedin

LOG = logging.getLogger(__name__)


def enrich_linkedin(result: CompanyResult, settings: Settings, client: httpx.Client | None = None) -> None:
    if not settings.tavily_api_key or not settings.max_searches:
        return
    brand = result.domain.split(".")[0].replace("-", " ")
    missing = sorted((m for m in result.leadership if m.linkedin_url is None),
                     key=lambda m: "founder" not in m.role.casefold())
    owned = client is None
    client = client or httpx.Client(timeout=min(settings.api_timeout, 30))
    try:
        for person in missing[:max(0, settings.max_searches - result.usage.search_calls)]:
            query = f'"{person.name}" "{brand}" LinkedIn {person.role}'
            result.usage.search_calls += 1
            try:
                r = client.post("https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {settings.tavily_api_key}"},
                    json={"query": query, "search_depth": "basic", "max_results": 5,
                          "include_domains": ["linkedin.com"], "include_answer": False,
                          "include_raw_content": False}, timeout=min(settings.api_timeout, 30))
                if r.status_code >= 400:
                    result.issues.append(Issue(stage="search", reason=f"Search HTTP {r.status_code}"))
                    if r.status_code in (401, 403, 429):
                        break
                    continue
                candidates = {}
                for item in r.json().get("results", []):
                    url = canonical(str(item.get("url", "")))
                    title = str(item.get("title", ""))
                    snippet = str(item.get("content", ""))
                    combined = norm(title + " " + snippet)
                    # Require person-and-company evidence in the public search result.
                    if (is_linkedin(url) and norm(person.name) in combined
                            and re.search(r"\b" + re.escape(brand.casefold()) + r"\b", combined)
                            and person_match(person.name, url, title)):
                        candidates[url] = (title + " — " + snippet)[:500]
                if len(candidates) == 1:
                    url, snippet = next(iter(candidates.items()))
                    person.linkedin_url = url
                    person.linkedin_source_url = url
                    person.linkedin_evidence = snippet
                    LOG.info("Search result matched %s", person.name)
                elif len(candidates) > 1:
                    result.issues.append(Issue(stage="search", reason="Ambiguous LinkedIn search result"))
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                result.issues.append(Issue(stage="search", reason="Search unavailable or malformed response"))
    finally:
        if owned:
            client.close()


def discover_official_pages(result: CompanyResult, settings: Settings,
                            client: httpx.Client | None = None) -> list[str]:
    """Discover new first-party URLs with targeted roles; never use snippets as facts."""
    from .models import Link
    from .urls import identity_page, localized, same_site, score_link, site_page_key
    from .preprocess import LEADER_CUE
    from urllib.parse import urlsplit

    if (not settings.tavily_api_key or not settings.max_discovery_pages
            or result.usage.search_calls >= settings.max_searches):
        return []
    owned = client is None
    client = client or httpx.Client(timeout=min(settings.api_timeout, 30))
    brand = result.domain.split(".")[0].replace("-", " ")
    queries = [
        f'"{brand}" "co-founder" CEO CTO founder biography leadership',
        f'site:{result.domain} {brand} founder CEO CTO author profile founding team conference announcement',
    ]
    known = {site_page_key(url) for url in result.sources}
    # Exclude root aliases, customer stories, protected/account paths and generic support.
    bad = re.compile(r"^/(?:customers|customer-stories|case-studies|dashboard|account|auth|login|signup|docs|legal|privacy|terms|pricing|contact|support|sales)(?:/|$)", re.I)
    candidates = {}
    try:
        for query in queries:
            if result.usage.search_calls >= settings.max_searches:
                break
            result.usage.search_calls += 1
            r = client.post("https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {settings.tavily_api_key}"},
                json={"query": query, "search_depth": "basic", "max_results": 10,
                      "include_domains": [result.domain], "include_answer": False,
                      "include_raw_content": False}, timeout=min(settings.api_timeout, 30))
            if r.status_code >= 400:
                result.issues.append(Issue(stage="search", reason=f"Official page search HTTP {r.status_code}"))
                break
            for item in r.json().get("results", []):
                url = canonical(str(item.get("url", "")))
                title = str(item.get("title", ""))
                snippet = str(item.get("content", ""))
                if not url or not same_site(url, result.domain) or localized(url):
                    continue
                key, path = site_page_key(url), urlsplit(url).path
                if key in known or path == "/" or bad.search(path):
                    continue
                # Search may discover author bios, leadership announcements, or conference
                # pages missing from normal nav. Relevance is based only on candidate metadata.
                rank = score_link(Link(url, title), result.domain)
                if LEADER_CUE.search(title + " " + snippet):
                    rank = max(rank, 15) + 30
                    if identity_page(url):
                        rank += 15
                elif identity_page(url):
                    rank = max(rank, 32)
                if rank >= 30:
                    previous = candidates.get(key)
                    if previous is None or rank > previous[0]:
                        candidates[key] = (rank, url)
            # A second search is useful only if first query found too few strong pages.
            if len(candidates) >= settings.max_discovery_pages:
                break
        return [url for _, url in sorted(candidates.values(), key=lambda x: (-x[0], x[1]))[:settings.max_discovery_pages]]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        result.issues.append(Issue(stage="search", reason="Official page discovery unavailable"))
        return [url for _, url in sorted(candidates.values(), reverse=True)[:settings.max_discovery_pages]]
    finally:
        if owned:
            client.close()
