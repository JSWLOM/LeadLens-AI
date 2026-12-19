"""Convert model-selected IDs to exact, locally retrieved evidence."""
import json
from .models import Claim, Contact, Extraction, ExtractionDraft, Leadership


def bind_draft(draft: ExtractionDraft, context: str) -> Extraction:
    records = json.loads(context)
    pages = {p["page_id"]: p for p in records}
    excerpts = {s["id"]: (p["url"], s["text"]) for p in records for s in p["snippets"]}
    errors: list[str] = []

    def claim(field, item):
        if item is None:
            return None
        hit = excerpts.get(item.evidence_id)
        if not hit:
            errors.append(f"Rejected unknown excerpt ID for {field}")
            return None
        return Claim(value=item.value.strip(), source_url=hit[0], evidence=hit[1])

    overview = claim("company_overview", draft.company_overview)
    audience = claim("target_audience", draft.target_audience)
    contacts = []
    for c in draft.contact_points:
        p = pages.get(c.page_id)
        if not p or c.email.lower() not in p["emails"]:
            errors.append("Rejected contact not in selected page")
            continue
        contacts.append(Contact(email=c.email.lower(), source_url=p["url"], evidence=c.email.lower()))
    leaders = []
    for m in draft.leadership[:8]:
        hit = excerpts.get(m.evidence_id)
        if not hit:
            errors.append("Rejected unknown excerpt ID for leadership")
            continue
        leaders.append(Leadership(name=m.name.strip(), role=m.role.strip(),
            source_url=hit[0], evidence=hit[1], linkedin_url=None,
            linkedin_source_url=None, linkedin_evidence=None))
    return Extraction(company_overview=overview, target_audience=audience,
                      contact_points=contacts, leadership=leaders, resolution_issues=errors)
