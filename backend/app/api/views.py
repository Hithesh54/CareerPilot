"""Turn database rows into dashboard shapes. Profile details never leave this file."""

import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.agents.evaluate import WEIGHTS, quoted
from app.api.schemas import (
    Check, Count, DocumentLink, JobDetail, JobSummary, Metrics, PackagePreview, ScorePart, SkillMatch,
)
from app.models import Application, Document, Evaluation, Job
from app.services.config import Scoring, recommend
from app.services.profile import Profile

BANDS = ((0, 50, "Below 50"), (50, 65, "50–64"), (65, 75, "65–74"), (75, 80, "75–79"), (80, 101, "80+"))
DECIDED = ("rejected", "confirmation_pending", "submitted")


def web_link(url: str | None) -> str | None:
    """Job links come from outside, so only ordinary web links are passed on."""
    return url if url and url.startswith(("https://", "http://")) else None


def newest(documents: Iterable[Document]) -> dict[str, Document]:
    """The current package: the latest row of each kind."""
    return {d.kind: d for d in sorted(documents, key=lambda d: d.id)}


def package_state(application: Application | None, documents: dict[str, Document]) -> str:
    states = {d.status for d in documents.values()}
    if application is None:
        return "none"
    if application.status == "queued" and (not states or "pending" in states):
        return "queued"
    for state in ("failed", "blocked"):
        if state in states:
            return state
    return "ready" if states == {"valid"} else "none"


def summarize(job: Job, evaluation: Evaluation | None, application: Application | None,
              documents: dict[str, Document], scoring: Scoring) -> JobSummary:
    done = evaluation is not None and evaluation.result is not None
    score = evaluation.score if done else None
    eligibility = evaluation.eligibility if done else None
    return JobSummary(
        id=job.id,
        application_id=application.id if application else None,
        title=job.title,
        employer=job.employer,
        location=job.location,
        location_tier=job.location_tier,
        role_families=job.role_families,
        score=score,
        eligibility=eligibility,
        recommendation=recommend(eligibility, score, scoring),
        status=application.status if application else "not_started",
        package_state=package_state(application, documents),
        flag_count=len(job.review_flags),
        first_seen_at=job.first_seen_at,
        closed=job.closed_at is not None,
    )


def load_jobs(session: Session, scoring: Scoring) -> list[JobSummary]:
    documents: dict[int, list[Document]] = {}
    for row in session.scalars(select(Document)):
        documents.setdefault(row.application_id, []).append(row)
    rows = session.execute(
        select(Job, Evaluation, Application)
        .outerjoin(
            Evaluation,
            (Evaluation.job_id == Job.id) & (Evaluation.content_hash == Job.content_hash),
        )
        .outerjoin(Application, Application.job_id == Job.id)
        # A role that closed or stopped matching stays visible once you have acted on it.
        .where(Job.matches_search & Job.closed_at.is_(None) | Application.id.is_not(None))
        .options(defer(Job.description), defer(Job.raw))
    )
    return [
        summarize(job, evaluation, app, newest(documents.get(app.id, []) if app else []), scoring)
        for job, evaluation, app in rows
    ]


def needs_review(job: JobSummary) -> bool:
    """Something here is waiting for a person."""
    if job.status in DECIDED:
        return job.status == "confirmation_pending"
    return job.application_id is not None or job.recommendation in ("draft", "review")


def metrics(jobs: list[JobSummary]) -> Metrics:
    scores = [j.score for j in jobs if j.score is not None]
    families = Counter(f for j in jobs for f in j.role_families or ["other"])
    return Metrics(
        total=len(jobs),
        to_review=sum(needs_review(j) for j in jobs),
        packages_ready=sum(j.package_state == "ready" and j.status not in DECIDED for j in jobs),
        submitted=sum(j.status == "submitted" for j in jobs),
        average_score=round(sum(scores) / len(scores), 1) if scores else None,
        by_status=[Count(key=k, count=n) for k, n in Counter(j.status for j in jobs).most_common()],
        by_family=[Count(key=k, count=n) for k, n in families.most_common()],
        score_bands=[Count(key=name, count=sum(low <= s < high for s in scores)) for low, high, name in BANDS],
    )


def package_folder(root: Path, job_id: int) -> Path:
    return root / "applications" / str(job_id)


def document_file(root: Path, job_id: int, document: Document, extension: str) -> Path | None:
    """Find a file, refusing any stored path outside this job's own folder."""
    if document.status not in ("valid", "blocked") or not document.path:
        return None
    path = (root / document.path).with_suffix(f".{extension}").resolve()
    inside = path.parent == package_folder(root, job_id).resolve()
    return path if inside and path.is_file() else None


def preview(root: Path, job_id: int, documents: dict[str, Document], profile: Profile) -> PackagePreview | None:
    cover = documents.get("cover_letter")
    if cover is None or cover.status == "pending":
        return None
    letter: list[str] = []
    notes: list[str] = []
    saved = package_folder(root, job_id) / "evaluation.json"
    if cover.status in ("valid", "blocked") and saved.is_file():
        data = json.loads(saved.read_text())
        letter = [p["text"] for p in data["letter"]["paragraphs"]]
        notes = data.get("check_by_eye", [])
    problems = [p for d in documents.values() for p in d.problems if not p.startswith("Check: ")]
    links = [
        DocumentLink(kind=kind, format=extension)
        for kind in ("resume", "cover_letter")
        for extension in ("pdf", "docx")
        if kind in documents and document_file(root, job_id, documents[kind], extension)
    ]
    return PackagePreview(
        letter=letter,
        word_count=sum(len(p.split()) for p in letter),
        problems=list(dict.fromkeys(problems)),
        check_by_eye=notes,
        documents=links,
        created_at=cover.created_at,
        outdated=cover.profile_version != profile.version,
    )


def plain_basis(basis: str) -> str:
    """Turn "education.expected_graduation (2027-12-01)" into words."""
    text = re.sub(r"\b[a-z_]+\.([a-z_]+)", lambda m: m.group(1).replace("_", " "), basis)
    return text[:1].upper() + text[1:]


def detail(summary: JobSummary, job: Job, evaluation: Evaluation | None,
           application: Application | None, documents: dict[str, Document],
           profile: Profile, root: Path) -> JobDetail:
    result = (evaluation.result if evaluation else None) or {}
    titles = {f.id: f.title for f in profile.facts}
    checks = [
        Check(requirement=c["requirement"].strip("*•- "), result=c["result"],
              note=plain_basis(c.get("basis") or ""))
        for c in result.get("checks", [])
    ]
    checks += [
        Check(requirement=d["quote"], result=d["result"], note=f"Second opinion: {d['reason']}")
        for d in result.get("doubts", [])
    ]
    checks += [
        Check(requirement=q, result="unknown", note="Check this yourself")
        for q in result.get("unresolved_requirements", [])
        if not any(quoted(q, c.requirement) or quoted(c.requirement, q) for c in checks)
    ]
    parts = result.get("parts", {})
    return JobDetail(
        **summary.model_dump(),
        description=job.description,
        job_url=web_link(job.job_url),
        explanation=result.get("explanation", ""),
        score_parts=[ScorePart(key=k, weight=w, value=parts.get(k)) for k, w in WEIGHTS.items()] if parts else [],
        checks=checks,
        matched_skills=[
            SkillMatch(skill=m["skill"], evidence=[titles[i] for i in m["evidence_ids"] if i in titles])
            for m in result.get("matched_skills", [])
        ],
        missing_skills=result.get("missing_skills", []),
        flags=[*job.review_flags, *result.get("warnings", [])],
        package=preview(root, job.id, documents, profile),
        submitted_at=application.submitted_at if application else None,
        confirmation=application.confirmation if application else None,
    )
