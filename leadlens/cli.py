"""Command-line entry point."""
from __future__ import annotations

import argparse
from dataclasses import replace
import logging
from pathlib import Path
import sys

from .config import Settings
from .crawler import BrowserCrawler
from .extractor import LLMExtractor
from .workflow import run_batch

DEFAULT_DOMAINS = ["postman.com", "supabase.com", "vapi.ai"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Autonomous public company lead enrichment")
    parser.add_argument("--domains", nargs="+", default=DEFAULT_DOMAINS,
                        help="Company domains (defaults to the three assessment targets)")
    parser.add_argument("--output", type=Path, default=Path("outputs/output.json"))
    parser.add_argument("--max-pages", type=int, help="Override page-attempt budget per company")
    parser.add_argument("--headed", action="store_true", help="Show Chromium for walkthrough")
    parser.add_argument("--skip-search", action="store_true", help="Disable optional Tavily search")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%H:%M:%S")
    # Avoid logging HTTP transport headers or bodies, even in debug mode.
    for name in ("httpx", "httpcore", "playwright"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
        settings = replace(settings, headed=args.headed,
                           max_pages=args.max_pages if args.max_pages is not None else settings.max_pages,
                           tavily_api_key="" if args.skip_search else settings.tavily_api_key)
        settings.validate()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        with BrowserCrawler(settings) as crawler:
            results = run_batch(args.domains, crawler, LLMExtractor(settings), settings, args.output)
    except KeyboardInterrupt:
        print("Interrupted; completed-company checkpoints are retained.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Run could not continue: {type(exc).__name__}. Check Chromium installation, configuration and output permissions.", file=sys.stderr)
        return 2
    print(f"\n{'DOMAIN':25} {'STATUS':9} {'CONF.':6} {'PAGES':6} {'TOKENS':8} {'USD EST.':10}")
    print("-" * 76)
    for r in results:
        print(f"{r.domain[:25]:25} {r.status:9} {r.confidence_score:6.2f} {len(r.sources):6} "
              f"{r.usage.prompt_tokens + r.usage.completion_tokens:8} {r.usage.estimated_llm_cost_usd:10.6f}")
    print(f"\nSaved {len(results)} records to {args.output.resolve()}")
    print("Estimated LLM costs exclude Tavily, cached-token discounts and requests without reported usage.")
    return 0 if all(r.status == "ok" for r in results) else 1
