"""Strict LLM contract and application-level records."""
from __future__ import annotations

from dataclasses import dataclass, field
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Claim(StrictModel):
    value: str
    source_url: str
    evidence: str


class Contact(StrictModel):
    email: str
    source_url: str
    evidence: str


class Leadership(StrictModel):
    name: str
    role: str
    source_url: str
    evidence: str
    linkedin_url: str | None
    linkedin_source_url: str | None
    linkedin_evidence: str | None


class Extraction(StrictModel):
    # Nullable fields remain required in JSON Schema, for constrained decoding.
    company_overview: Claim | None
    target_audience: Claim | None
    contact_points: list[Contact]
    leadership: list[Leadership]
    # Internal binding diagnostics; not part of the provider's output contract.
    resolution_issues: list[str] = Field(default_factory=list, exclude=True)


class DraftClaim(StrictModel):
    value: str
    evidence_id: str


class DraftContact(StrictModel):
    email: str
    page_id: str


class DraftLeader(StrictModel):
    name: str
    role: str
    evidence_id: str


class ExtractionDraft(StrictModel):
    """Provider-facing schema: choose an existing excerpt, never generate quotes."""
    company_overview: DraftClaim | None
    target_audience: DraftClaim | None
    contact_points: list[DraftContact]
    leadership: list[DraftLeader]


class Usage(BaseModel):
    api_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    responses_with_usage: int = 0
    estimated_llm_cost_usd: float = 0.0
    search_calls: int = 0


class Issue(BaseModel):
    stage: str
    url: str | None = None
    reason: str


class CompanyResult(BaseModel):
    domain: str
    status: str = "failed"
    company_overview: str | None = None
    target_audience: str | None = None
    contact_points: list[Contact] = Field(default_factory=list)
    leadership: list[Leadership] = Field(default_factory=list)
    confidence_score: float = Field(default=0, ge=0, le=1)
    confidence_breakdown: dict[str, float] = Field(default_factory=dict)
    evidence: dict[str, Claim] = Field(default_factory=dict)
    sources: list[str] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    metrics: dict = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)


@dataclass
class Link:
    url: str
    label: str


@dataclass
class PageData:
    url: str
    title: str
    text: str
    links: list[Link] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    raw_chars: int = 0


@dataclass
class CrawlResult:
    pages: list[PageData] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    attempted: int = 0
    access_restricted: bool = False
