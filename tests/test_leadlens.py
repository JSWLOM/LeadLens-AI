"""Deterministic QA; no network or API key required."""
from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from leadlens.config import Settings
from leadlens.confidence import calculate_confidence
from leadlens.evidence import apply_extraction, recover_contacts
from leadlens.extractor import LLMExtractor, ExtractionError
from leadlens.models import ExtractionDraft, Claim, CompanyResult, Contact, CrawlResult, Extraction, Issue, Leadership, Link, PageData, Usage
from leadlens.preprocess import page_from_snapshot, build_context, DOM_SNAPSHOT
from leadlens.search import enrich_linkedin
from leadlens.urls import canonical, normalize_domain, is_linkedin, same_site, score_link
from leadlens.workflow import run_batch, run_domain

URL = "https://example.com/about"
PAGE = PageData(URL, "Example", "Example builds database software for developers. It runs cloud databases.\n"
                "Ada Example is Founder and CEO.", [Link("https://www.linkedin.com/in/ada-example", "Ada Example")],
                ["hello@example.com", "support@unrelated.com"], 20000)


def extraction() -> Extraction:
    return Extraction(
        company_overview=Claim(value="Example builds database software. It runs cloud databases.",
                               source_url=URL, evidence="Example builds database software for developers."),
        target_audience=Claim(value="Software developers", source_url=URL, evidence="Example builds database software for developers."),
        contact_points=[Contact(email="hello@example.com", source_url=URL, evidence="hello@example.com")],
        leadership=[Leadership(name="Ada Example", role="Founder and CEO", source_url=URL,
                               evidence="Ada Example is Founder and CEO.", linkedin_url=None,
                               linkedin_source_url=None, linkedin_evidence=None)])


class URLs(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalize_domain("https://www.Example.COM/"), "example.com")
        for invalid in ("localhost", "127.0.0.1", "http://u:p@example.com", "example.com/private",
                        "foo.internal", "http://example.com:1234"):
            with self.assertRaises(ValueError, msg=invalid):
                normalize_domain(invalid)

    def test_scoping_and_priority(self):
        self.assertTrue(same_site("https://www.example.com/team", "example.com"))
        self.assertFalse(same_site("https://example.com.evil.com/team", "example.com"))
        self.assertFalse(same_site("https://evil.com", "example.com"))
        self.assertGreater(score_link(Link("https://example.com/team", "Our team"), "example.com"),
                           score_link(Link("https://example.com/pricing", "Pricing"), "example.com"))
        self.assertEqual(score_link(Link("https://example.com/blog/team", ""), "example.com"), 0)
        self.assertEqual(canonical("/about?utm_source=test#bio", "https://example.com/"), URL)

    def test_linkedin(self):
        self.assertTrue(is_linkedin("https://www.linkedin.com/in/ada-example/"))
        self.assertFalse(is_linkedin("https://linkedin.com/company/example"))
        self.assertFalse(is_linkedin("https://linkedin.com.evil.com/in/ada-example"))


class Preprocess(unittest.TestCase):
    def test_snapshot_and_public_email_filter(self):
        p = page_from_snapshot(URL, {"title": "Example", "text": "Hello world\nHello world\n  About   us",
            "body": "sales@example.com abc@example.com", "raw_chars": 500,
            "links": [{"url": "mailto:support@example.com?subject=Hello", "label": "Support"},
                      {"url": "https://example.com/about?utm=foo", "label": "About"}]})
        self.assertEqual(p.text, "Hello world\nAbout us")
        self.assertEqual(p.emails, ["sales@example.com", "support@example.com"])
        self.assertEqual(len(p.links), 1)

    def test_budget_never_exceeded(self):
        pages = [replace(PAGE, text="\n".join(f"\"Line {i} about our product\"" for i in range(1000))) for _ in range(5)]
        ctx, metrics = build_context(pages, 2000)
        self.assertLessEqual(len(ctx), 2000)
        self.assertEqual(metrics["context_chars"], len(ctx))
        self.assertIsInstance(json.loads(ctx), list)
        self.assertNotIn("<html", ctx)

    def test_context_preserves_contact_links(self):
        ctx, _ = build_context([PAGE], 4000)
        record = json.loads(ctx)[0]
        self.assertIn("hello@example.com", record["emails"])
        self.assertEqual(record["linkedin_links"][0]["url"], PAGE.links[0].url)


class SchemaEvidence(unittest.TestCase):
    def test_strict_required_fields(self):
        with self.assertRaises(ValidationError):
            Extraction.model_validate_json('{"company_overview":null}')
        with self.assertRaises(ValidationError):
            Extraction.model_validate_json('{"company_overview":null,"target_audience":null,"contact_points":[],"leadership":[],"extra":1}')

    def test_valid_evidence_and_linkedin(self):
        result = CompanyResult(domain="example.com", sources=[URL])
        apply_extraction(extraction(), [PAGE], result)
        self.assertEqual(result.target_audience, "Software developers")
        self.assertEqual(result.leadership[0].linkedin_url, PAGE.links[0].url)
        self.assertEqual([c.email for c in result.contact_points], ["hello@example.com"])
        calculate_confidence(result)
        self.assertGreater(result.confidence_score, .8)
        self.assertLessEqual(result.confidence_score, 1)

    def test_reject_hallucination(self):
        e = extraction()
        e.company_overview.evidence = "Something never on the site"
        e.leadership[0].role = "CTO"
        e.contact_points.append(Contact(email="fake@example.com", source_url=URL, evidence="fake@example.com"))
        result = CompanyResult(domain="example.com")
        apply_extraction(e, [PAGE], result)
        self.assertIsNone(result.company_overview)
        self.assertEqual(result.leadership, [])
        self.assertEqual([c.email for c in result.contact_points], ["hello@example.com"])
        self.assertEqual(len(result.issues), 3)

    def test_missing_fields_zero(self):
        result = CompanyResult(domain="example.com")
        calculate_confidence(result)
        self.assertEqual(result.confidence_score, 0)


class API(unittest.TestCase):
    def test_rate_limit_schema_validation_and_usage(self):
        calls = []
        ctx, _ = build_context([PAGE], 4000)
        record = json.loads(ctx)[0]
        product = next(s["id"] for s in record["snippets"] if "database software" in s["text"])
        leader = next(s["id"] for s in record["snippets"] if "Ada Example" in s["text"])
        draft = {"company_overview":{"value":"Example builds database software. It runs cloud databases.","evidence_id":product},
                 "target_audience":{"value":"Software developers","evidence_id":product},
                 "contact_points":[{"email":"hello@example.com","page_id":record["page_id"]}],
                 "leadership":[{"name":"Ada Example","role":"Founder and CEO","evidence_id":leader}]}
        def handler(request):
            calls.append(json.loads(request.content))
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            content = "{}" if len(calls) == 2 else json.dumps(draft)
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            usage = Usage()
            got = LLMExtractor(Settings(llm_api_key="test"), client=client, sleep=lambda _: None).extract("example.com", ctx, usage)
        self.assertEqual(got.target_audience.value, "Software developers")
        self.assertEqual(usage.api_calls, 3)
        self.assertEqual(usage.prompt_tokens, 200)
        self.assertEqual(usage.completion_tokens, 100)
        self.assertAlmostEqual(usage.estimated_llm_cost_usd, .000137)
        self.assertEqual(got.target_audience.source_url, URL)
        self.assertTrue(calls[0]["response_format"]["json_schema"]["strict"])
        self.assertFalse(calls[0]["response_format"]["json_schema"]["schema"]["additionalProperties"])

    def test_nonretryable_http(self):
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401))) as client:
            usage = Usage()
            with self.assertRaises(ExtractionError):
                LLMExtractor(Settings(llm_api_key="test"), client=client, sleep=lambda _: None).extract("example.com", "[]", usage)
            self.assertEqual(usage.api_calls, 1)

    def test_search_conditional_match(self):
        result = CompanyResult(domain="example.com", leadership=extraction().leadership)
        def handler(req):
            return httpx.Response(200, json={"results": [
                {"url": "https://www.linkedin.com/in/ada-example", "title": "Ada Example - CEO at Example",
                 "content": "Ada Example founded Example."},
                {"url": "https://www.linkedin.com/in/another-person", "title": "Another Person", "content": "Example"}]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            enrich_linkedin(result, Settings(tavily_api_key="test"), client)
            enrich_linkedin(result, Settings(tavily_api_key="test"), client)
        self.assertEqual(result.leadership[0].linkedin_url, PAGE.links[0].url)
        self.assertEqual(result.usage.search_calls, 1)


class Workflow(unittest.TestCase):
    class Crawler:
        def crawl(self, domain):
            if domain == "broken.com":
                raise RuntimeError("simulated browser failure")
            return CrawlResult(pages=[PAGE], issues=[Issue(stage="crawl", reason="simulated 404")], attempted=2)

    class Extractor:
        def extract(self, domain, context, usage):
            return extraction()

    def test_batch_continues_and_writes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "output.json"
            results = run_batch(["broken.com", "example.com", "nope"], self.Crawler(), self.Extractor(), Settings(), path)
            saved = json.loads(path.read_text())
            self.assertEqual([r.status for r in results], ["failed", "ok", "failed"])
            self.assertEqual(len(saved), 3)
            self.assertEqual(saved[1]["metrics"]["pages_attempted"], 2)
            self.assertFalse(path.with_name("output.json.tmp").exists())

    def test_llm_outage_retains_contacts(self):
        class BrokenExtractor:
            def extract(self, *args):
                raise RuntimeError("simulated outage")
        r = run_domain("example.com", self.Crawler(), BrokenExtractor(), Settings())
        self.assertEqual(r.status, "partial")
        self.assertEqual(r.contact_points[0].email, "hello@example.com")

    def test_empty_pages_skips_llm(self):
        class Empty:
            def crawl(self, domain):
                return CrawlResult(attempted=1)
        class Never:
            def extract(self, *args):
                raise AssertionError("must not be called")
        r = run_domain("example.com", Empty(), Never(), Settings())
        self.assertEqual(r.status, "failed")
        self.assertFalse(any(i.stage == "llm" for i in r.issues))


@unittest.skipUnless(os.getenv("RUN_BROWSER_TESTS") == "1", "Set RUN_BROWSER_TESTS=1 after installing Chromium")
class BrowserDOM(unittest.TestCase):
    def test_js_rendered_dom(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            kwargs = {"headless": True}
            if os.getenv("CHROMIUM_EXECUTABLE"):
                kwargs["executable_path"] = os.getenv("CHROMIUM_EXECUTABLE")
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page()
            page.set_content("""<html><head><title>Fixture</title><style>.hidden {display:none}</style></head>
              <body><nav>Navigation noise</nav><main><h1>Rendered company</h1>
              <div id='app'></div><div class='hidden'>Hidden secret</div></main>
              <footer><a href='mailto:hello@example.com'>Email us</a></footer>
              <script>setTimeout(()=>{document.querySelector('#app').textContent='Dynamic founder Alice';},100)</script></body></html>""")
            page.locator("#app").wait_for(state="visible")
            raw = page.evaluate(DOM_SNAPSHOT)
            data = page_from_snapshot(URL, raw)
            self.assertIn("Dynamic founder Alice", data.text)
            self.assertNotIn("Navigation noise", data.text)
            self.assertNotIn("Hidden secret", data.text)
            self.assertIn("hello@example.com", data.emails)
            browser.close()


if __name__ == "__main__":
    unittest.main()
