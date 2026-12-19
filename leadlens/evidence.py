"""Reject unsupported model outputs and recover directly observed generic contacts."""
from __future__ import annotations
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from .models import Claim, CompanyResult, Contact, Extraction, Issue, Leadership, PageData
from .urls import canonical, identity_page, is_linkedin


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def contains(haystack: str, needle: str) -> bool:
    return bool(norm(needle)) and norm(needle) in norm(haystack)


def person_match(name: str, url: str, label: str) -> bool:
    if contains(label, name):
        return True
    tokens = [t for t in re.findall(r"[^\W\d_]+", name.casefold()) if len(t) > 1]
    slug = unquote(urlsplit(url).path).casefold()
    slug_tokens = re.findall(r"[^\W\d_]+", slug)
    return len(tokens) >= 2 and tokens[0] in slug_tokens and tokens[-1] in slug_tokens


def _role_form(text: str) -> str:
    text = norm(text)
    text = re.sub(r"co[\s\-‐‑–—]*founder", "cofounder", text)
    for phrase, abbreviation in (
        ("chief executive officer", "ceo"), ("chief technology officer", "cto"),
        ("chief technical officer", "cto"), ("chief operating officer", "coo"),
        ("chief financial officer", "cfo"), ("chief product officer", "cpo"),
        ("chief marketing officer", "cmo"), ("chief revenue officer", "cro"),
    ):
        text = text.replace(phrase, abbreviation)
    text = text.replace("&", " and ")
    return " ".join(re.findall(r"[^\W_]+", text))


def leadership_supports(evidence: str, name: str, role: str) -> bool:
    """Conservative literal title/name check with common title spelling equivalences."""
    if not name.strip() or not role.strip() or not contains(evidence, name):
        return False
    role_form = _role_form(role)
    if not role_form:
        return False
    text = _role_form(evidence)
    # Avoid accepting 'founder' merely as substring of 'cofounder'.
    name_form = _role_form(name)
    names = list(re.finditer(r"(?<!\w)" + re.escape(name_form) + r"(?!\w)", text))
    roles = list(re.finditer(r"(?<!\w)" + re.escape(role_form) + r"(?!\w)", text))
    return any(abs(n.start() - r.start()) <= 180 for n in names for r in roles)


def leadership_affiliation(evidence: str, name: str, role: str, domain: str, source_url: str) -> bool:
    """Reject bare titles on non-identity pages, especially customer testimonials.

    Look for an explicit employer/title relationship, not a mere brand mention.
    First-party leadership/about/press/author pages can supply own-team card evidence.
    """
    text = norm(evidence)
    brand = re.escape(domain.split(".")[0].replace("-", " "))
    # Preserve punctuation for employer relation ("@ Company", "Company's CEO").
    simplified = text.replace("’", "'").replace("‑", "-").replace("–", "-")
    role_pattern = r"(?:co[- ]?founder|founder|ceo|cto|coo|cfo|cpo|cmo|cro|chief [a-z ]{3,40} officer|vp(?: of [a-z ]{2,45})?|vice president(?: of [a-z ]{2,45})?|president|executive director)"
    role_block = role_pattern + r"(?:(?:\s*[/,&-]\s*|\s+and\s+)" + role_pattern + r"){0,2}"
    patterns = [
        r"(?<!\w)" + brand + r"(?:'s|\s+)\s*" + role_block,
        role_block + r"\s*(?:@|at|of|for|,)\s*" + brand + r"(?!\w)",
        r"\bour\s+" + role_block + r"\s*[,–—:]?\s*" + re.escape(norm(name)),
    ]
    target_role = _role_form(role)
    names = list(re.finditer(r"(?<!\w)" + re.escape(norm(name)) + r"(?!\w)", simplified))
    for pattern in patterns:
        for match in re.finditer(pattern, simplified, re.I):
            # Tie the explicit affiliation to the selected person's own title and
            # nearby name, rather than any unrelated company mention in the excerpt.
            if (re.search(r"(?<!\w)" + re.escape(target_role) + r"(?!\w)", _role_form(match.group()))
                    and any(abs(n.start() - match.start()) <= 100 for n in names)):
                return True
    if identity_page(source_url):
        # Do not admit generic testimonial/case-study sections even on about pages.
        return not bool(re.search(r"\b(?:customer testimonial|customer story|what our customers say|partner testimonial|guest speaker)\b", simplified))
    return False


def two_sentence_overview(value: str) -> bool:
    """Pragmatic sentence-shape check; proper abbreviations are normalized."""
    text = value.strip()
    text = re.sub(r"\b(?:e\.g\.|i\.e\.|Inc\.|Ltd\.|U\.S\.)", "ABBR", text, flags=re.I)
    # We want actual two-sentence prose, not a three-part slogan.
    return len(re.findall(r"[.!?](?=\s+|$)", text)) == 2 and text.endswith((".", "!", "?"))


def company_email(email: str, domain: str) -> bool:
    host = email.lower().rsplit("@", 1)[-1]
    return host == domain or host.endswith("." + domain)


def recover_contacts(pages: list[PageData], domain: str) -> list[Contact]:
    contacts = {}
    for p in pages:
        for email in p.emails:
            if company_email(email, domain):
                contacts.setdefault(email, Contact(email=email, source_url=p.url, evidence=email))
    return list(contacts.values())


def claim_has_anchors(value: str, excerpt: str, domain: str) -> bool:
    """Lightweight guard: no unsupported numeric claim, at least one content anchor.

    This is not an entailment model. It catches wholly unrelated excerpt IDs and
    invented statistics while allowing ordinary paraphrases and ICP inference.
    """
    def numbers(text):
        return {re.sub(r"[,\s]", "", m) for m in re.findall(
            r"(?<!\w)\d+(?:[,.\u202f\u00a0 ]\d+)*(?!\w)", text)}
    if not numbers(value).issubset(numbers(excerpt)):
        return False
    stop = {"with", "that", "this", "their", "they", "them", "from", "have", "more",
            "into", "about", "your", "company", "which", "provides", "offers", domain.split(".")[0]}
    def terms(text):
        words = re.findall(r"[^\W\d_]+", norm(text))
        return {w.rstrip("s") for w in words if len(w) >= 4 and w not in stop}
    return bool(terms(value) & terms(excerpt))


def apply_extraction(extraction: Extraction, pages: list[PageData], result: CompanyResult) -> None:
    by_url = {p.url: p for p in pages}
    result.issues.extend(Issue(stage="validation", reason=r) for r in extraction.resolution_issues)

    def evidence_ok(claim: Claim) -> bool:
        p = by_url.get(claim.source_url)
        # Require nontrivial exact excerpts. This checks existence, not semantic entailment.
        return bool(p and claim.value.strip() and len(norm(claim.evidence)) >= 12
                    and contains(p.text, claim.evidence)
                    and claim_has_anchors(claim.value, claim.evidence, result.domain))

    for field in ("company_overview", "target_audience"):
        claim = getattr(extraction, field)
        if claim is not None and not getattr(result, field):
            if evidence_ok(claim) and (field != "company_overview" or two_sentence_overview(claim.value)):
                setattr(result, field, claim.value.strip())
                result.evidence[field] = claim
            else:
                result.issues.append(Issue(stage="validation", url=claim.source_url, reason=f"Rejected unsupported {field}"))

    contacts = {c.email: c for c in [*result.contact_points, *recover_contacts(pages, result.domain)]}
    for c in extraction.contact_points:
        email = c.email.lower()
        p = by_url.get(c.source_url)
        if p and email in p.emails and company_email(email, result.domain):
            contacts[email] = Contact(email=email, source_url=p.url, evidence=email)
        else:
            result.issues.append(Issue(stage="validation", url=c.source_url, reason="Rejected unsupported contact"))
    result.contact_points = sorted(contacts.values(), key=lambda c: c.email)

    accepted = {norm(m.name): m for m in result.leadership}
    for m in extraction.leadership[:8]:
        p = by_url.get(m.source_url)
        if not (p and contains(p.text, m.evidence) and leadership_supports(m.evidence, m.name, m.role)):
            result.issues.append(Issue(stage="validation", url=m.source_url, reason="Rejected unsupported leadership claim"))
            continue
        if not leadership_affiliation(m.evidence, m.name, m.role, result.domain, p.url):
            result.issues.append(Issue(stage="validation", url=m.source_url, reason="Rejected leadership without target-company affiliation"))
            continue
        # Re-evaluate direct LinkedIn links rather than trusting an invented model URL.
        options = [(page, link) for page in pages for link in page.links
                   if is_linkedin(link.url) and person_match(m.name, link.url, link.label)]
        matched = next(((page, link) for page, link in options
                        if canonical(m.linkedin_url or "") == link.url and m.linkedin_source_url == page.url), None)
        if matched is None and len({link.url for _, link in options}) == 1:
            matched = options[0]
        if matched:
            page, link = matched
            m = m.model_copy(update={"linkedin_url": link.url, "linkedin_source_url": page.url,
                                    "linkedin_evidence": link.label or link.url})
        else:
            m = m.model_copy(update={"linkedin_url": None, "linkedin_source_url": None, "linkedin_evidence": None})
        accepted.setdefault(norm(m.name), m)
    result.leadership = list(accepted.values())[:8]
