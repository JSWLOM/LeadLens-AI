"""Deterministic completeness/evidence heuristic, not calibrated accuracy."""
from .models import CompanyResult


def calculate_confidence(result: CompanyResult) -> None:
    leadership = bool(result.leadership)
    linkedin_fraction = (sum(bool(m.linkedin_url) for m in result.leadership) / len(result.leadership)
                         if leadership else 0)
    # A direct company link is stronger than a public search snippet.
    linkedin_strength = (sum(1.0 if m.linkedin_source_url in result.sources else 0.75
                            for m in result.leadership if m.linkedin_url) / len(result.leadership)
                         if leadership else 0)
    coverage = min(len(result.sources) / 3, 1.0)
    breakdown = {
        "overview": 0.25 if result.company_overview else 0,
        "target_audience": 0.20 if result.target_audience else 0,
        "public_contacts": 0.15 if result.contact_points else 0,
        "leadership": 0.20 if leadership else 0,
        "linkedin": round(0.10 * linkedin_strength, 4),
        "source_coverage": round(0.10 * coverage, 4),
    }
    result.confidence_breakdown = breakdown
    result.confidence_score = round(min(1.0, sum(breakdown.values())), 4)
    result.metrics["linkedin_coverage_fraction"] = round(linkedin_fraction, 4)
