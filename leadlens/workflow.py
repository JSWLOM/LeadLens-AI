"""Autonomous multi-step pipeline, with conditional search and incremental checkpoints."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from typing import Callable, Protocol

from .config import Settings
from .confidence import calculate_confidence
from .evidence import apply_extraction, recover_contacts
from .models import CompanyResult, CrawlResult, Extraction, Issue, Usage
from .preprocess import build_context, LEADER_CUE
from .search import enrich_linkedin, discover_official_pages
from .urls import normalize_domain, site_page_key

LOG = logging.getLogger(__name__)


class Crawler(Protocol):
    def crawl(self, domain: str) -> CrawlResult: ...


class Extractor(Protocol):
    def extract(self, domain: str, context: str, usage: Usage) -> Extraction: ...


def run_domain(raw_domain: str, crawler: Crawler, extractor: Extractor,
               settings: Settings, search: Callable = enrich_linkedin) -> CompanyResult:
    start = time.monotonic()
    result = CompanyResult(domain=raw_domain)
    try:
        result.domain = normalize_domain(raw_domain)
    except (ValueError, TypeError):
        result.issues.append(Issue(stage="input", reason="Invalid public domain"))
        result.metrics["elapsed_seconds"] = round(time.monotonic() - start, 2)
        return result
    LOG.info("=== Processing %s ===", result.domain)
    try:
        crawl = crawler.crawl(result.domain)
        result.issues.extend(crawl.issues)
        pages = list(crawl.pages)
        attempted = crawl.attempted
        result.sources = [page.url for page in pages]
        result.metrics.update({"pages_attempted": attempted, "pages_retrieved": len(pages),
                               "extraction_passes": 0, "recovery_used": False})
        context, metrics = build_context(pages, settings.max_context_chars)
        result.metrics.update(metrics)
        result.contact_points = recover_contacts(pages, result.domain)

        def extract_pass(text: str) -> bool:
            result.metrics["extraction_passes"] += 1
            try:
                extracted = extractor.extract(result.domain, text, result.usage)
                apply_extraction(extracted, pages, result)
                return True
            except Exception as exc:
                from .extractor import ExtractionError
                reason = str(exc) if isinstance(exc, ExtractionError) else type(exc).__name__
                result.issues.append(Issue(stage="llm", reason=reason))
                LOG.warning("Extraction failed for %s: %s", result.domain, reason)
                return False

        if pages:
            first_ok = extract_pass(context)
            missing_core = not (result.company_overview and result.target_audience)
            missing_leaders = not result.leadership
            # A public search can identify new official pages, not supply invented
            # leadership details. The browser always retrieves and verifies them.
            added = []
            if (first_ok and settings.recovery_pass and missing_leaders
                    and settings.tavily_api_key and not crawl.access_restricted
                    and hasattr(crawler, "crawl_additional")):
                seeds = discover_official_pages(result, settings)
                if seeds:
                    LOG.info("Searching %d additional first-party leadership pages", len(seeds))
                    try:
                        extra = crawler.crawl_additional(result.domain, seeds)
                        attempted += extra.attempted
                        result.issues.extend(extra.issues)
                        known = {site_page_key(u) for u in result.sources}
                        for page in extra.pages:
                            key = site_page_key(page.url)
                            if key not in known:
                                known.add(key)
                                pages.append(page)
                                added.append(page)
                        result.sources = [p.url for p in pages]
                        result.metrics.update({"pages_attempted": attempted, "pages_retrieved": len(pages),
                                               "supplementary_pages": len(added)})
                        result.contact_points = recover_contacts(pages, result.domain)
                    except Exception as exc:
                        result.issues.append(Issue(stage="crawl", reason=f"Supplementary crawl: {type(exc).__name__}"))
            # Exactly one additional extraction, after successful initial API
            # response, only for missing core data or plausible leadership evidence.
            if (first_ok and settings.recovery_pass and
                    (missing_core or (missing_leaders and (added or any(LEADER_CUE.search(p.text) for p in pages))))):
                focus = "core" if missing_core else "leadership"
                LOG.info("Focused recovery (%s) for %s", focus, result.domain)
                # Give relevant/extra pages more space, and reduce duplicated context.
                if focus == "core":
                    # Keep homepage and key company content, but include freshly
                    # found leadership sources in the same bounded recovery call.
                    ordered = pages[:2] + added + [p for p in pages[2:] if p not in added]
                else:
                    ordered = sorted(pages, key=lambda p: (p not in added, not bool(LEADER_CUE.search(p.text))))
                selected = ordered[:5] if focus == "core" else [p for p in ordered if LEADER_CUE.search(p.text) or p in added][:5]
                selected = selected or ordered[:5]
                recovery_context, recovery_metrics = build_context(
                    selected, min(settings.max_context_chars, 10000), focus=focus)
                result.metrics["recovery_used"] = True
                result.metrics["recovery_context_chars"] = recovery_metrics["context_chars"]
                result.metrics["recovery_context_snippets"] = recovery_metrics["context_snippets"]
                extract_pass(recovery_context)
        else:
            result.issues.append(Issue(stage="crawl", reason="No usable pages; skipped LLM call"))
        # Conditional navigation/tool step: no search calls unless known leaders lack profile URLs.
        if settings.tavily_api_key and any(not m.linkedin_url for m in result.leadership):
            try:
                search(result, settings)
            except Exception as exc:
                result.issues.append(Issue(stage="search", reason=type(exc).__name__))
    except Exception as exc:
        result.issues.append(Issue(stage="pipeline", reason=type(exc).__name__))
        LOG.warning("Company pipeline failed: %s (%s)", result.domain, type(exc).__name__)
    if result.company_overview and result.target_audience:
        result.status = "ok"
    elif result.company_overview or result.target_audience or result.contact_points or result.leadership:
        result.status = "partial"
    calculate_confidence(result)
    result.metrics["elapsed_seconds"] = round(time.monotonic() - start, 2)
    result.metrics["usage_complete"] = result.usage.api_calls == result.usage.responses_with_usage
    LOG.info("%s: %s | confidence %.2f | %s pages | %s input tokens | est. $%.6f",
             result.domain, result.status, result.confidence_score, len(result.sources),
             result.usage.prompt_tokens, result.usage.estimated_llm_cost_usd)
    return result


def write_checkpoint(results: list[CompanyResult], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump([r.model_dump(mode="json") for r in results], f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(output)


def run_batch(domains: list[str], crawler: Crawler, extractor: Extractor, settings: Settings,
              output: Path, search: Callable = enrich_linkedin) -> list[CompanyResult]:
    results = []
    for domain in domains:
        result = run_domain(domain, crawler, extractor, settings, search=search)
        results.append(result)
        write_checkpoint(results, output)
    return results
