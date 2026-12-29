"""Database tables. Status values are enforced by CHECK constraints."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
    }


def one_of(column: str, *values: str) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("source", "board_id"),
        one_of("source", "greenhouse", "lever", "ashby"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    source: Mapped[str]
    board_id: Mapped[str]
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None]


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source", "board_id", "external_id"),
        one_of("location_tier", "preferred", "remote", "other", "unknown"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Empty for an approved discovery whose employer is not in the registry.
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    source: Mapped[str]
    board_id: Mapped[str]
    external_id: Mapped[str]
    requisition_id: Mapped[str | None]
    title: Mapped[str]
    employer: Mapped[str]
    location: Mapped[str]
    description: Mapped[str]
    job_url: Mapped[str]
    apply_url: Mapped[str]
    compensation: Mapped[str | None]
    source_updated_at: Mapped[datetime | None]
    role_families: Mapped[list[Any]]
    location_tier: Mapped[str]
    # Points a person must check, such as a missing start date.
    review_flags: Mapped[list[Any]]
    # False once an updated listing stops matching the search.
    matches_search: Mapped[bool] = mapped_column(server_default=text("true"))
    content_hash: Mapped[str]
    raw: Mapped[dict[str, Any]]
    possible_duplicate_of: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL")
    )
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    closed_at: Mapped[datetime | None]

    company: Mapped[Company | None] = relationship()


class ScanRun(Base):
    __tablename__ = "scan_runs"
    __table_args__ = (one_of("status", "running", "ok", "partial", "failed"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default="running")
    inserted: Mapped[int] = mapped_column(server_default=text("0"))
    updated: Mapped[int] = mapped_column(server_default=text("0"))
    closed: Mapped[int] = mapped_column(server_default=text("0"))
    # Per-board fetched and matched counts, or the error.
    boards: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Evaluation(Base):
    """Queue and result. Each version of a listing is evaluated once."""

    __tablename__ = "evaluations"
    __table_args__ = (
        UniqueConstraint("job_id", "content_hash"),
        one_of("status", "pending", "running", "done", "failed", "superseded"),
        one_of("eligibility", "eligible", "ineligible", "needs_review"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    content_hash: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending", index=True)
    profile_version: Mapped[str | None]
    model: Mapped[str | None]
    eligibility: Mapped[str | None]
    score: Mapped[float | None]
    result: Mapped[dict[str, Any] | None]
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("job_id"),
        one_of(
            "status",
            "queued",
            "draft_ready",
            "reviewed",
            "rejected",
            "confirmation_pending",
            "submitted",
        ),
        CheckConstraint(
            "status <> 'submitted' OR (submitted_at IS NOT NULL AND confirmation IS NOT NULL)",
            name="submitted_needs_confirmation",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    status: Mapped[str] = mapped_column(server_default="queued", index=True)
    notes: Mapped[str | None]
    submitted_at: Mapped[datetime | None]
    # Receipt reference, or a note that the user confirmed it.
    confirmation: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("application_id", "kind", "profile_version"),
        one_of("kind", "resume", "cover_letter", "answers"),
        one_of("status", "pending", "running", "valid", "blocked", "failed"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    kind: Mapped[str]
    profile_version: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending")
    path: Mapped[str | None]  # relative to data/
    evidence_ids: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    problems: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SubmissionAttempt(Base):
    __tablename__ = "submission_attempts"
    __table_args__ = (
        one_of("status", "in_progress", "confirmation_pending", "confirmed", "failed"),
        # Only a definite failure allows another attempt.
        Index(
            "uq_submission_attempts_one_live",
            "application_id",
            unique=True,
            postgresql_where=text("status <> 'failed'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    destination: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="in_progress")
    receipt: Mapped[str | None]
    error: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class AlertItem(Base):
    """Links from LinkedIn and Indeed alert emails, kept apart from jobs."""

    __tablename__ = "alert_items"
    __table_args__ = (
        UniqueConstraint("source", "external_id"),
        one_of("source", "linkedin", "indeed"),
        one_of("status", "new", "dismissed", "linked"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]
    external_id: Mapped[str]
    title: Mapped[str]
    context: Mapped[str]
    url: Mapped[str]
    # Set only when the employer is in the approved registry.
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"))
    status: Mapped[str] = mapped_column(server_default="new")
    received_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ListSource(Base):
    """Download state for each public internship list."""

    __tablename__ = "list_sources"

    name: Mapped[str] = mapped_column(primary_key=True)
    etag: Mapped[str | None]
    # The stored ETag is ignored once the search settings change.
    search_hash: Mapped[str | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None]


class DiscoveredJob(Base):
    """A match from a public list, waiting for approval."""

    __tablename__ = "discovered_jobs"
    __table_args__ = (
        one_of("status", "new", "dismissed", "approved", "linked"),
        one_of("location_tier", "preferred", "remote", "other", "unknown"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    employer: Mapped[str]
    location: Mapped[str]
    url: Mapped[str]
    # List name to that list's entry ID. Two lists can share one row.
    entries: Mapped[dict[str, Any]]
    role_families: Mapped[list[Any]]
    location_tier: Mapped[str]
    review_flags: Mapped[list[Any]]
    posted_at: Mapped[datetime | None]
    # Known only when the link points to a supported job board.
    board_source: Mapped[str | None]
    board_id: Mapped[str | None]
    external_id: Mapped[str | None]
    description: Mapped[str | None]
    detail_attempts: Mapped[int] = mapped_column(server_default=text("0"))
    detail_error: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="new", index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    closed_at: Mapped[datetime | None]
