"""Mocked browser orchestration tests; verifies crawl decisions without touching websites."""
import unittest
from unittest.mock import MagicMock, patch
from dataclasses import replace

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from leadlens.config import Settings
from leadlens.crawler import BrowserCrawler


def page(url, status=200, text="Rendered company", links=None, timeout=False):
    p = MagicMock()
    p.url = url
    if timeout:
        p.goto.side_effect = PlaywrightTimeout("simulated timeout")
    else:
        p.goto.return_value.status = status
        p.goto.return_value.headers = {"content-type": "text/html"}
    p.evaluate.return_value = {"title": "Company", "text": text, "body": text,
                               "links": links or [], "raw_chars": 2000}
    return p


class CrawlerTests(unittest.TestCase):
    def make_browser(self, pages, max_pages=3):
        crawler = BrowserCrawler(replace(Settings(), max_pages=max_pages, request_delay=0, render_wait_ms=0))
        crawler._browser = MagicMock()
        context = crawler._browser.new_context.return_value
        context.new_page.side_effect = pages
        return crawler, context

    @patch("leadlens.crawler.public_host", return_value=True)
    @patch("leadlens.crawler.Robots.crawl_delay", return_value=0)
    @patch("leadlens.crawler.Robots.allowed", return_value=(True, ""))
    def test_discovery_404_timeout_and_budget(self, *_):
        home = page("https://example.com/", links=[
            {"url": "https://example.com/pricing", "label": "Pricing"},
            {"url": "https://example.com/team", "label": "Team"},
            {"url": "https://example.com/contact", "label": "Contact"},
            {"url": "https://evil.com/team", "label": "Team"}])
        team = page("https://example.com/team", 404)
        contact = page("https://example.com/contact", timeout=True)
        crawler, context = self.make_browser([home, team, contact])
        result = crawler.crawl("example.com")
        self.assertEqual(result.attempted, 3)
        self.assertEqual([p.url for p in result.pages], ["https://example.com/"])
        self.assertEqual(team.goto.call_args.args[0], "https://example.com/team")
        self.assertEqual(contact.goto.call_args.args[0], "https://example.com/contact")
        self.assertTrue(any("404" in i.reason for i in result.issues))
        self.assertTrue(any("timeout" in i.reason for i in result.issues))
        context.close.assert_called_once()

    @patch("leadlens.crawler.public_host", return_value=True)
    @patch("leadlens.crawler.Robots.crawl_delay", return_value=0)
    @patch("leadlens.crawler.Robots.allowed", return_value=(True, ""))
    def test_blocker_stops_without_bypass(self, *_):
        crawler, context = self.make_browser([page("https://example.com/", 403)])
        result = crawler.crawl("example.com")
        self.assertEqual(result.attempted, 1)
        self.assertEqual(result.pages, [])
        self.assertIn("403", result.issues[0].reason)
        context.new_page.assert_called_once()

    @patch("leadlens.crawler.public_host", return_value=True)
    @patch("leadlens.crawler.Robots.allowed", return_value=(False, "robots.txt disallows URL"))
    def test_robots_disallow(self, *_):
        crawler, context = self.make_browser([])
        result = crawler.crawl("example.com")
        self.assertFalse(result.pages)
        self.assertIn("robots.txt", result.issues[0].reason)
        context.new_page.assert_not_called()
