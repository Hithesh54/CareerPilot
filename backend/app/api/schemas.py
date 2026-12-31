"""What the dashboard may see. frontend/src/lib/contracts.ts mirrors these shapes."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

Eligibility = Literal["eligible", "needs_review", "ineligible"]
Recommendation = Literal["draft", "review", "archive", "not_eligible", "unscored"]
Status = Literal[
    "not_started", "queued", "draft_ready", "reviewed", "rejected", "confirmation_pending", "submitted"
]
PackageState = Literal["none", "queued", "ready", "blocked", "failed"]


class Out(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class In(Out):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class JobSummary(Out):
    id: int
    application_id: int | None
    title: str
    employer: str
    location: str
    location_tier: str
    role_families: list[str]
    score: float | None
    eligibility: Eligibility | None
    recommendation: Recommendation
    status: Status
    package_state: PackageState
    flag_count: int
    first_seen_at: datetime
    closed: bool


class JobPage(Out):
    items: list[JobSummary]
    total: int
    page: int
    page_size: int


class ScorePart(Out):
    key: str
    weight: int
    value: float | None  # 0 to 1, or None if it was left out


class Check(Out):
    requirement: str
    result: Literal["met", "not_met", "unknown"]
    note: str


class SkillMatch(Out):
    skill: str
    evidence: list[str]


class DocumentLink(Out):
    kind: Literal["resume", "cover_letter"]
    format: Literal["pdf", "docx"]


class PackagePreview(Out):
    letter: list[str]
    word_count: int
    problems: list[str]
    check_by_eye: list[str]
    documents: list[DocumentLink]
    created_at: datetime
    outdated: bool  # the profile changed after this was written


class JobDetail(JobSummary):
    description: str
    job_url: str | None
    explanation: str
    score_parts: list[ScorePart]
    checks: list[Check]
    matched_skills: list[SkillMatch]
    missing_skills: list[str]
    flags: list[str]
    package: PackagePreview | None
    submitted_at: datetime | None
    confirmation: str | None


class Count(Out):
    key: str
    count: int


class Metrics(Out):
    total: int
    to_review: int
    packages_ready: int
    submitted: int
    average_score: float | None
    by_status: list[Count]
    by_family: list[Count]
    score_bands: list[Count]


class StatusChange(In):
    status: Literal["draft_ready", "reviewed", "rejected", "submitted"]
    confirmation: str | None = Field(default=None, max_length=300)


class SourceHealth(Out):
    name: str
    last_success_at: datetime | None
    error: str | None


class Health(Out):
    database: bool
    models: dict[str, bool]
    last_scan_at: datetime | None
    last_scan_status: str | None
    sources: list[SourceHealth]
    dry_run: bool


class DiscoveredRole(Out):
    id: int
    title: str
    employer: str
    location: str
    location_tier: str
    role_families: list[str]
    url: str | None
    flags: list[str]
    posted_at: datetime | None
    has_description: bool


class DiscoveredPage(Out):
    items: list[DiscoveredRole]
    total: int
    page: int
    page_size: int


class Approval(In):
    description: str | None = Field(default=None, max_length=60_000)
    url: str | None = Field(default=None, max_length=2_000)


class Approved(Out):
    job_id: int
