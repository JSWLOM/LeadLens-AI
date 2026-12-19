"""Validate generated submission output without making additional API calls."""
import argparse
import json
from pathlib import Path
from pydantic import ValidationError
from .cli import DEFAULT_DOMAINS
from .models import CompanyResult


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path("outputs/output.json"))
    parser.add_argument("--domains", nargs="+", default=DEFAULT_DOMAINS)
    args = parser.parse_args()
    try:
        raw = json.loads(args.path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Expected a JSON array.")
        results = [CompanyResult.model_validate(x) for x in raw]
        if [r.domain for r in results] != args.domains:
            raise ValueError(f"Expected domains in order: {args.domains}")
    except (OSError, ValueError, TypeError, ValidationError) as exc:
        print(f"FAIL: {exc}")
        return 2
    errors = []
    for r in results:
        print(f"{r.domain}: {r.status}; {r.confidence_score:.2f}; {len(r.sources)} sources; "
              f"{len(r.contact_points)} public contacts; {len(r.leadership)} leaders")
        if r.status != "ok" or not r.company_overview or not r.target_audience:
            errors.append(f"{r.domain}: incomplete core extraction; review issues")
        for field in ("company_overview", "target_audience"):
            claim = r.evidence.get(field)
            if getattr(r, field) and (not claim or claim.source_url not in r.sources or claim.value != getattr(r, field)):
                errors.append(f"{r.domain}: missing/inconsistent evidence for {field}")
        for claim in [*r.contact_points, *r.leadership]:
            if claim.source_url not in r.sources:
                errors.append(f"{r.domain}: contact or leadership source absent from sources")
        if abs(sum(r.confidence_breakdown.values()) - r.confidence_score) > 0.00011:
            errors.append(f"{r.domain}: inconsistent confidence score")
        if not r.contact_points or not r.leadership:
            print("  Note: optional evidence not found; review sources/limitations rather than inventing it.")
        if r.issues:
            print(f"  {len(r.issues)} recorded issue(s); inspect the JSON.")
    for error in errors:
        print(f"FAIL: {error}")
    print("Output structure/evidence bookkeeping check " + ("FAILED" if errors else "PASSED"))
    print("This does not independently verify website facts or semantic accuracy. Manually inspect evidence.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
