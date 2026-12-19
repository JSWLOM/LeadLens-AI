"""Safe domain normalization and a bounded, relevance-ranked link frontier."""
from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit
from .models import Link

DOMAIN = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
SKIP = re.compile(r"(?:^|/)(?:blog|docs|documentation|careers|jobs|legal|privacy|terms|login|signup|sign-up|changelog|community|developers|resources|security|status)(?:/|$)", re.I)
RELEVANCE = (("leadership", 12), ("founder", 12), ("team", 12), ("about", 11),
             ("company", 10), ("contact", 9), ("press", 8), ("pricing", 7),
             ("product", 6), ("solutions", 6), ("customers", 4))


def normalize_domain(value: str) -> str:
    raw = value.strip().lower()
    u = urlsplit(raw if "://" in raw else "https://" + raw)
    if u.scheme not in ("http", "https") or u.username or u.password or u.port is not None:
        raise ValueError("Use a public company domain without credentials or a port.")
    host = (u.hostname or "").removeprefix("www.").rstrip(".")
    if not DOMAIN.fullmatch(host) or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Invalid public company domain.")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError("Provide a domain, not a specific page.")
    return host


def same_site(url: str, domain: str) -> bool:
    try:
        u = urlsplit(url)
        return (
            u.scheme in ("http", "https") and not u.username and not u.password
            and u.port in (None, 80, 443)
            and (u.hostname or "").lower().rstrip(".") in (domain, "www." + domain)
        )
    except ValueError:
        return False


def public_host(host: str) -> bool:
    """Best-effort guard against private network navigation; not an SSRF sandbox."""
    try:
        addresses = socket.getaddrinfo(host, None)
        return bool(addresses) and all(ipaddress.ip_address(x[4][0]).is_global for x in addresses)
    except (OSError, ValueError):
        return False


def canonical(url: str, base: str = "") -> str:
    try:
        u = urlsplit(urljoin(base, url))
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return ""
        # Drop fragments and tracking/query variants to avoid repeated pages.
        return urlunsplit((u.scheme, u.netloc.lower(), u.path.rstrip("/") or "/", "", ""))
    except ValueError:
        return ""


# Reject localized duplicates on the default English-language crawl, account
# areas, customer-story detail pages and generic low-value blog content.
LOCALE = re.compile(r"^/(?:jp|ja|ko|kr|zh(?:-[a-z]+)?|fr|de|es|it|pt(?:-[a-z]+)?|ru|cn|tw|nl|pl|id|th|tr|vi|ar)(?:/|$)", re.I)
ACCOUNT = re.compile(r"(?:^|/)(?:dashboard|account|auth|signin|sign-in|checkout|app)(?:/|$)", re.I)
STORY = re.compile(r"^/(?:customers|customer-stories|case-studies)/.+", re.I)


def localized(url: str) -> bool:
    return bool(LOCALE.search(urlsplit(url).path))


def score_link(link: Link, domain: str) -> int:
    if not same_site(link.url, domain) or localized(link.url):
        return 0
    path = urlsplit(link.url).path.lower()
    label = link.label.lower()
    if ACCOUNT.search(path) or STORY.search(path) or path.startswith("/customer-stories"):
        return 0
    if re.search(r"\.(pdf|zip|png|jpg|svg|mp4|xml)$", path):
        return 0
    # Permit first-party leadership announcements, not arbitrary blog pages.
    if SKIP.search(path):
        if not (path.startswith("/blog/") and re.search(r"\b(?:founder|cofounder|leadership|founding)\b", path.replace("-", " ") + " " + label)):
            return 0
    leaf = path.rstrip("/").split("/")[-1]
    hay = leaf.replace("-", " ").replace("_", " ") + " " + label
    if re.search(r"\b(?:leadership|founders?|cofounders?|team|executives|management team|our story|founding)\b", hay):
        return 40
    # Specific terminal paths outrank a generic /company/ parent.
    if re.search(r"\b(?:contact|sales|support|help)\b", hay):
        return 26
    if re.search(r"\b(?:about|company|who we are|our mission)\b", hay):
        return 35
    if re.search(r"\b(?:press|media|newsroom)\b", hay):
        return 24
    if re.search(r"\b(?:pricing|product|solutions|platform)\b", hay):
        return 17
    if leaf in {"customers", "case-studies"}:
        return 4
    return 0


def is_linkedin(url: str) -> bool:
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and not u.username and not u.password and u.port is None
                and (u.hostname == "linkedin.com" or (u.hostname or "").endswith(".linkedin.com"))
                and bool(re.fullmatch(r"/in/[A-Za-z0-9_%.-]+/?", u.path)))
    except ValueError:
        return False


def site_page_key(url: str) -> str:
    """Deduplicate same public page across HTTP/HTTPS and www aliases."""
    u = urlsplit(canonical(url))
    return (u.hostname or "").removeprefix("www.").lower() + (u.path.rstrip("/") or "/")


def identity_page(url: str) -> bool:
    """First-party pages likely to contain the company's own biographies."""
    path = urlsplit(url).path.lower()
    return (bool(re.search(r"(?:^|/)(?:about(?:-[^/]+)?|company|team|leadership|founders?|press-media|newsroom|executives)(?:/|$)", path))
            and not bool(re.search(r"/(?:contact|sales|support|pricing|customer|customers|customer-stories|solutions|legal)", path))) or bool(re.match(r"^/blog/authors/[^/]+/?$", path))
