"""Extract rendered content without passing HTML, scripts or CSS to the model."""
from __future__ import annotations

import json
import re
from .models import Link, PageData
from .urls import canonical, identity_page, is_linkedin
from urllib.parse import urlsplit

EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I)
GENERIC_EMAIL = re.compile(
    r"^(?:info|hello|hi|contact|support|sales|press|media|pr|marketing|partnerships?|"
    r"business|help|team|careers|jobs|security|privacy|legal|billing|accounts|"
    r"feedback|enquiries|inquiries|enterprise|customersuccess)(?:[._+-][a-z0-9]+)?$", re.I
)

# Runs in Chromium after hydration. Keep evidence-bearing links before removing layout noise.
DOM_SNAPSHOT = r"""() => {
  const noise = 'script,style,svg,noscript,nav,header,footer,aside,[role=navigation],[role=banner],[role=dialog], [hidden], [aria-hidden=true]';
  const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const body = document.body;
  if (!body) return {title:document.title,text:'',body:'',links:[],raw_chars:0};
  const links = [...body.querySelectorAll('a[href]')].slice(0,3000).map(a => ({
    url: a.href,
    label: ((a.innerText || a.getAttribute('aria-label') || a.querySelector('img')?.alt || '') + ' ' +
      (/linkedin\.com\/in\//i.test(a.href) ? (a.parentElement?.innerText || '') : '')).trim().slice(0,250)
  }));
  // Collect nonempty rendered text nodes, including custom div-based page layouts.
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  let node, lines = [], line = [], prior = null;
  const flush = () => { if(line.length) lines.push(line.join(' ')); line=[]; };
  while ((node=walker.nextNode()) && lines.length < 6000) {
    const parent=node.parentElement;
    const s=(node.nodeValue||'').replace(/\s+/g,' ').trim();
    if(!s || !parent || parent.closest(noise) || !visible(parent)) continue;
    const block=parent.closest('h1,h2,h3,h4,h5,h6,p,li,td,dd,dt,section,article,div') || parent;
    if(block!==prior) {flush();prior=block;}
    line.push(s);
  }
  flush();
  // Body fallback only for sparse sites, still remove major boilerplate by using visible nodes above.
  return {title:document.title,description:(document.querySelector('meta[name="description"]')?.content || document.querySelector('meta[property="og:description"]')?.content || '').slice(0,1000),text:lines.join('\n').slice(0,100000),
      body:body.innerText.slice(0,150000),links,raw_chars:document.documentElement.outerHTML.length};
}"""


def clean_lines(text: str) -> str:
    prior = None
    result = []
    for line in text.splitlines():
        line = " ".join(line.split())
        k = line.casefold()
        if line and k != prior and k not in {"accept all", "reject all", "cookie settings", "all rights reserved"}:
            prior = k
            result.append(line)
    return "\n".join(result)


def generic_emails(text: str) -> list[str]:
    return sorted({e.lower() for e in EMAIL_RE.findall(text)
                   if GENERIC_EMAIL.fullmatch(e.split("@")[0])})


def page_from_snapshot(url: str, snap: dict) -> PageData:
    links: dict[str, Link] = {}
    mailto = []
    for item in snap.get("links", []):
        raw = str(item.get("url", ""))
        if raw.lower().startswith("mailto:"):
            mailto.append(raw.split("?", 1)[0])
            continue
        normalized = canonical(raw, url)
        if normalized:
            label = " ".join(str(item.get("label", "")).split())[:250]
            if normalized not in links or len(label) > len(links[normalized].label):
                links[normalized] = Link(normalized, label)
    return PageData(
        url=url, title=str(snap.get("title", ""))[:300],
        text=clean_lines("\n".join(x for x in (str(snap.get("description", "")), str(snap.get("text", ""))) if x)),
        links=list(links.values()),
        emails=generic_emails(str(snap.get("body", "")) + "\n" + "\n".join(mailto)),
        raw_chars=int(snap.get("raw_chars", 0)),
    )


# Both headings and adjacent team card lines matter. Do not globally delete
# repeated role titles (e.g. several members can each be a Co-founder).
LEADER_CUE = re.compile(r"\b(?:co[- ]?founder|founder|founding|chief (?:executive|technology|technical|operating|product|financial|marketing|revenue|science)|CEO|CTO|COO|CFO|CPO|CMO|leadership|president|executive team)\b", re.I)
PRODUCT_CUE = re.compile(r"\b(?:platform|product|software|build|builders|developers|developer|engineers|teams|businesses|enterprises|customers|applications|API|database|agents|designed for|built for|for)\b", re.I)


def _chunks(text: str, focus: str) -> list[str]:
    """Contiguous original excerpts, prioritized without rearranging their words."""
    lines = text.splitlines()
    candidates: list[tuple[int, int, str]] = []
    # Specific role-centered windows include the name above or below the title.
    for i, line in enumerate(lines):
        if LEADER_CUE.search(line):
            excerpt = "\n".join(lines[max(0, i-1):i+2])
            if len(excerpt) <= 1100:
                candidates.append((45 if focus == "leadership" else 30, i, excerpt))
    # Product/ICP excerpts span adjacent short headings and their descriptions.
    for i, line in enumerate(lines):
        excerpt = line
        if len(line) < 220:
            for adjacent in lines[i+1:i+3]:
                if len(excerpt) + 1 + len(adjacent) > 550:
                    break
                excerpt += "\n" + adjacent
        # Split long prose on word boundaries; all slices remain exact substrings.
        parts = re.findall(r"(?s).{1,800}(?:\s|$)|.{1,800}", excerpt) if len(excerpt) > 900 else [excerpt]
        for part in parts:
            part = part.strip()
            if len(part) < 18:
                continue
            weight = 12 + (15 if PRODUCT_CUE.search(part) else 0)
            if LEADER_CUE.search(part):
                weight += 18 if focus == "leadership" else 6
            if i < 6:
                weight += 18 if focus != "leadership" else 2
            elif i < 18:
                weight += 8 if focus != "leadership" else 2
            if focus == "core" and PRODUCT_CUE.search(part):
                weight += 20
            candidates.append((weight, i, part))
    seen: set[str] = set()
    out = []
    for _, _, excerpt in sorted(candidates, key=lambda x: (-x[0], x[1])):
        key = " ".join(excerpt.casefold().split())
        if key in seen or any(key in prior for prior in seen):
            continue
        seen.add(key)
        out.append(excerpt)
        if len(out) >= 100:
            break
    return out


def build_context(pages: list[PageData], max_chars: int, focus: str = "all") -> tuple[str, dict]:
    """Budget real excerpt IDs; the model selects IDs rather than copying text."""
    selected = []
    remaining = max_chars - 2
    seen_snippets = set()
    weights = []
    for p in pages:
        if focus == "leadership":
            weights.append(3 if identity_page(p.url) or LEADER_CUE.search(p.title + " " + p.text[:1800]) else 1)
        else:
            weights.append(3 if urlsplit(p.url).path in ("", "/") else (2 if identity_page(p.url) else 1))
    for i, p in enumerate(pages):
        allocation = remaining * weights[i] // max(1, sum(weights[i:]))
        linkedin = [{"url": l.url, "label": l.label} for l in p.links if is_linkedin(l.url)]
        record = {"page_id": f"p{i+1}", "url": p.url, "title": p.title,
                  "page_kind": ("homepage" if urlsplit(p.url).path in ("", "/") else
                                "company_identity" if identity_page(p.url) else "other"),
                  "emails": p.emails[:20], "linkedin_links": linkedin[:10], "snippets": []}

        def size():
            return len(json.dumps(record, ensure_ascii=False, separators=(",", ":"))) + 1

        while size() > allocation and record["linkedin_links"]:
            record["linkedin_links"].pop()
        while size() > allocation and record["emails"]:
            record["emails"].pop()
        if size() > allocation:
            continue
        for j, snippet in enumerate(_chunks(p.text, focus)):
            key = " ".join(snippet.casefold().split())
            if key in seen_snippets:
                continue
            item = {"id": f"p{i+1}s{j+1}", "text": snippet}
            record["snippets"].append(item)
            if size() > allocation:
                record["snippets"].pop()
                continue
            seen_snippets.add(key)
        selected.append(record)
        remaining -= size()
    context = json.dumps(selected, ensure_ascii=False, separators=(",", ":"))
    raw = sum(p.raw_chars for p in pages)
    clean = sum(len(p.text) for p in pages)
    return context, {
        "raw_html_chars": raw, "clean_text_chars": clean, "context_chars": len(context),
        "context_character_reduction_pct": round(100*(1-len(context)/raw), 2) if raw else None,
        "context_pages": len(selected),
        "context_snippets": sum(len(p["snippets"]) for p in selected),
    }
