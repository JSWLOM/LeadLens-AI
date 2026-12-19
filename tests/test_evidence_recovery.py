"""Regression coverage targeting the observed first-run validation failures."""
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch
import httpx

from leadlens.binding import bind_draft
from leadlens.config import Settings
from leadlens.evidence import apply_extraction, claim_has_anchors, leadership_supports
from leadlens.models import CompanyResult, CrawlResult, Extraction, ExtractionDraft, Link, PageData
from leadlens.preprocess import build_context, clean_lines
from leadlens.search import discover_official_pages
from leadlens.urls import score_link
from leadlens.workflow import run_domain
from tests.test_leadlens import PAGE, URL, extraction


class EvidenceIDRegression(TestCase):
    def test_binding_exact_source_instead_of_model_quote(self):
        ctx, _ = build_context([PAGE], 4000)
        r = json.loads(ctx)[0]
        snippet = next(x for x in r["snippets"] if "database software" in x["text"])
        draft = ExtractionDraft.model_validate({
            "company_overview": {"value": "Example builds database software. It runs cloud databases.", "evidence_id": snippet["id"]},
            "target_audience": {"value": "Developers building databases", "evidence_id": snippet["id"]},
            "contact_points": [{"email": "hello@example.com", "page_id": r["page_id"]}],
            "leadership": [],
        })
        out = bind_draft(draft, ctx)
        self.assertEqual(out.target_audience.evidence, snippet["text"])
        self.assertIn(snippet["text"], PAGE.text)
        result = CompanyResult(domain="example.com", sources=[URL])
        apply_extraction(out, [PAGE], result)
        self.assertEqual(result.target_audience, "Developers building databases")
        self.assertIsNotNone(result.company_overview)

    def test_invalid_ids_and_fabricated_email_are_rejected(self):
        ctx, _ = build_context([PAGE], 4000)
        draft = ExtractionDraft.model_validate({
            "company_overview": {"value":"Invented","evidence_id":"missing"},
            "target_audience":None,
            "contact_points":[{"email":"madeup@example.com","page_id":"p1"}],
            "leadership":[{"name":"Fake Person","role":"CEO","evidence_id":"missing"}]})
        out = bind_draft(draft, ctx)
        self.assertIsNone(out.company_overview)
        self.assertFalse(out.contact_points)
        self.assertFalse(out.leadership)
        self.assertEqual(len(out.resolution_issues), 3)

    def test_preserve_repeated_roles_and_contiguous_card_evidence(self):
        text = clean_lines("About us\nAda Example\nCo-founder\nBen Example\nCo-founder\nOur values")
        self.assertEqual(text.count("Co-founder"), 2)
        page = replace(PAGE, text=text)
        ctx, _ = build_context([page], 3000, focus="leadership")
        snippets = json.loads(ctx)[0]["snippets"]
        self.assertTrue(any("Ada Example\nCo-founder" in s["text"] for s in snippets))
        self.assertTrue(any("Ben Example\nCo-founder" in s["text"] for s in snippets))
        self.assertTrue(all(s["text"] in text for s in snippets))

    def test_unrelated_excerpt_and_invented_statistics(self):
        self.assertFalse(claim_has_anchors("Example serves 2 million developers.", "Example builds software for developers.", "example.com"))
        self.assertFalse(claim_has_anchors("Airline maintenance teams", "Voice agents for builders", "example.com"))
        self.assertTrue(claim_has_anchors("Voice agent builders", "Voice agents for builders", "example.com"))

    def test_role_equivalence_but_not_guessed_role(self):
        self.assertTrue(leadership_supports("Ada Example\nChief Executive Officer", "Ada Example", "CEO"))
        self.assertTrue(leadership_supports("Ada Example\nCo‑founder & CEO", "Ada Example", "Co-founder and CEO"))
        self.assertFalse(leadership_supports("Ada Example\nCo-founder", "Ada Example", "CTO"))
        self.assertFalse(leadership_supports("Ada Example\nCo-founder", "Ada Example", "Founder"))


class NavigationRegression(TestCase):
    def test_filter_low_value_and_locale_paths(self):
        for path in ("/jp/company/about-postman", "/customer-stories/anonymized",
                     "/customers/amazon-ring", "/dashboard/support/new"):
            self.assertEqual(score_link(Link("https://example.com"+path, "Company Team"), "example.com"), 0)
        self.assertGreater(score_link(Link("https://example.com/company/about-postman","About"),"example.com"),
                           score_link(Link("https://example.com/company/contact-sales","Contact sales"),"example.com"))
        self.assertGreater(score_link(Link("https://example.com/leadership","Leadership"),"example.com"),
                           score_link(Link("https://example.com/pricing","Pricing"),"example.com"))

    def test_search_returns_only_new_official_relevant_urls(self):
        result = CompanyResult(domain="example.com", sources=[URL])
        search = {"results":[
            {"url":"https://example.com/about","title":"About","content":"Our founders"},
            {"url":"https://example.com/blog/funding","title":"Our funding announcement","content":"CEO and co-founder"},
            {"url":"https://evil.com/team","title":"Team","content":"CEO"},
            {"url":"https://example.com/jp/team","title":"Team","content":"CEO"}]}
        with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json=search))) as client:
            urls = discover_official_pages(result, Settings(tavily_api_key="test"), client)
        self.assertEqual(urls, ["https://example.com/blog/funding"])
        self.assertEqual(result.usage.search_calls, 2)


class RecoveryRegression(TestCase):
    class Crawler:
        def crawl(self, domain):
            return CrawlResult([PAGE], [], 1)

    def test_recovery_fills_missing_fields_and_preserves_valid(self):
        first = extraction()
        first.target_audience = None
        first.leadership = []
        second = extraction()
        second.company_overview.value = "This should not replace an accepted overview."
        class Extractor:
            def __init__(self): self.calls = 0
            def extract(self, domain, ctx, usage):
                self.calls += 1
                return first if self.calls == 1 else second
        ex = Extractor()
        result = run_domain("example.com", self.Crawler(), ex, Settings())
        self.assertEqual(ex.calls, 2)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.company_overview, first.company_overview.value)
        self.assertEqual(result.target_audience, second.target_audience.value)
        self.assertEqual(result.leadership[0].name, "Ada Example")
        self.assertTrue(result.metrics["recovery_used"])

    @patch("leadlens.workflow.discover_official_pages", return_value=["https://example.com/team"])
    def test_recovery_crawls_search_discovered_first_party_page(self, discovery):
        first = extraction()
        first.leadership = []
        first.target_audience = None
        second = extraction()
        extra = replace(PAGE, url="https://example.com/team")
        second.leadership[0].source_url = extra.url
        class Crawler(self.Crawler):
            def crawl_additional(self, domain, seeds):
                return CrawlResult([extra], [], 1)
        class Extractor:
            def __init__(self): self.calls = 0
            def extract(self, domain, ctx, usage):
                self.calls += 1
                if self.calls == 2:
                    assert extra.url in ctx
                return first if self.calls == 1 else second
        result = run_domain("example.com", Crawler(), Extractor(), Settings(tavily_api_key="test"),
                            search=lambda *_: None)
        self.assertEqual(result.status, "ok")
        self.assertIn(extra.url, result.sources)
        self.assertEqual(result.leadership[0].source_url, extra.url)
        discovery.assert_called_once()

    @patch("leadlens.workflow.discover_official_pages")
    def test_do_not_search_and_recrawl_access_restricted_site(self, discovery):
        first = extraction()
        first.leadership = []
        class Crawler:
            def crawl(self, domain):
                return CrawlResult([PAGE], [], 1, access_restricted=True)
            def crawl_additional(self, domain, seeds):
                raise AssertionError("Must not bypass a blocked site")
        class Extractor:
            def extract(self,*args): return first
        run_domain("example.com", Crawler(), Extractor(), Settings(tavily_api_key="test"),
                   search=lambda *_: None)
        discovery.assert_not_called()
