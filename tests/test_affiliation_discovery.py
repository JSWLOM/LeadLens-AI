"""Regression tests derived from the second live run's QA findings."""
import json
from dataclasses import replace
from unittest import TestCase
import httpx

from leadlens.config import Settings
from leadlens.evidence import apply_extraction, leadership_affiliation, two_sentence_overview
from leadlens.models import Claim, CompanyResult, Extraction, Leadership, Link, PageData
from leadlens.preprocess import build_context, page_from_snapshot
from leadlens.search import discover_official_pages
from leadlens.urls import score_link, site_page_key


class AffiliationTests(TestCase):
    def test_testimonial_title_does_not_establish_employment(self):
        page = PageData("https://example.com/", "Example",
            "Our customers love our voice tools.\nCustomer Speaker\nVP of Software Development\nTrusted at enterprise scale")
        m = Leadership(name="Customer Speaker", role="VP of Software Development",
                       source_url=page.url, evidence="Customer Speaker\nVP of Software Development\nTrusted at enterprise scale",
                       linkedin_url=None, linkedin_source_url=None, linkedin_evidence=None)
        result = CompanyResult(domain="example.com", sources=[page.url])
        apply_extraction(Extraction(company_overview=None, target_audience=None,
            contact_points=[], leadership=[m]), [page], result)
        self.assertEqual(result.leadership, [])
        self.assertIn("affiliation", result.issues[0].reason)

    def test_explicit_first_party_event_affiliation(self):
        self.assertTrue(leadership_affiliation("Ada Example\nFounder & CEO @ Example",
            "Ada Example","Founder & CEO","example.com","https://example.com/conference"))
        self.assertTrue(leadership_affiliation("Example's CEO, Ada Example, announced the product.",
            "Ada Example","CEO","example.com","https://example.com/blog/announcement"))
        self.assertFalse(leadership_affiliation("Ada Example, CEO at Another Corp. We use Example daily.",
            "Ada Example","CEO","example.com","https://example.com/"))
        self.assertFalse(leadership_affiliation("Ada Example, VP of Engineering at OtherCorp. Ben Example, CEO @ Example.",
            "Ada Example","VP of Engineering","example.com","https://example.com/event"))

    def test_official_company_team_and_author_profiles(self):
        for path in ("/company/about-example","/company/press-media","/blog/authors/ada_example"):
            self.assertTrue(leadership_affiliation("Ada Example\nCEO and Co-founder", "Ada Example",
                "CEO and Co-founder","example.com","https://example.com"+path))

    def test_overview_requires_two_sentences(self):
        self.assertTrue(two_sentence_overview("Example creates software. Its platform supports developers."))
        self.assertFalse(two_sentence_overview("Voice agents for builders. Your agents, your rules. Build agents fast."))
        self.assertFalse(two_sentence_overview("Example builds software"))


class DiscoveryTests(TestCase):
    def test_dedup_and_discover_author_or_conference_page(self):
        result = CompanyResult(domain="example.com", sources=["https://www.example.com/","https://example.com/company"])
        search = {"results":[
            {"url":"http://example.com/","title":"Example CEO","content":"Founder and CEO"},
            {"url":"http://www.example.com/company/","title":"Leadership","content":"Founder and CEO"},
            {"url":"https://example.com/blog/authors/ada","title":"Ada Example","content":"CEO and Co-founder"},
            {"url":"https://example.com/conference-2026","title":"Conference","content":"Founder & CTO @ Example"},
            {"url":"https://example.com/customers/acme","title":"Acme CEO","content":"Founder and CEO"},
            {"url":"https://evil.com/team","title":"Founder","content":"CEO"}]}
        with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(200,json=search))) as client:
            urls = discover_official_pages(result, Settings(tavily_api_key="test"), client)
        self.assertEqual(urls, ["https://example.com/blog/authors/ada","https://example.com/conference-2026"])
        self.assertEqual(site_page_key("http://www.example.com/"), site_page_key("https://example.com/"))

    def test_product_management_not_mistaken_for_team(self):
        self.assertLess(score_link(Link("https://example.com/solutions/api-lifecycle-management","API Lifecycle Management"),"example.com"),
                        score_link(Link("https://example.com/about","About"),"example.com"))

    def test_prefer_company_positioning_metadata(self):
        home = page_from_snapshot("https://example.com/", {"description":"Example is a database platform for application developers.",
                 "title":"Example","text":"Build fast.\nStorage for files.","body":"","links":[],"raw_chars":1000})
        feature = replace(home, url="https://example.com/storage", text="Storage for rich media.")
        context,_ = build_context([home,feature], 1600)
        records=json.loads(context)
        self.assertEqual(records[0]["page_kind"], "homepage")
        self.assertTrue(any("database platform for application developers" in x["text"] for x in records[0]["snippets"]))
        self.assertLessEqual(len(context),1600)
