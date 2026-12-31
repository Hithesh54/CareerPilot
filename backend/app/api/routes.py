"""Dashboard routes. Reached only through the local Next.js server."""

import logging
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import views
from app.api.schemas import (
    Approval, Approved, DiscoveredPage, DiscoveredRole, Health, JobDetail, JobPage, JobSummary,
    Metrics, SourceHealth, Status, StatusChange,
)
from app.db import SessionLocal
from app.models import (
    Application, Company, DiscoveredJob, Document, Evaluation, Job, ListSource, ScanRun,
    SubmissionAttempt,
)
from app.services import llm
from app.services.config import load_search
from app.services.profile import Profile, load_profile
from app.settings import BACKEND_DIR, DATA_DIR, PROJECT_ROOT, settings
from app.workers.discovered import approve

log = logging.getLogger("careerpilot.api")
router = APIRouter()

RowId = Annotated[int, Path(ge=1, le=2**31 - 1)]
Tier = Literal["preferred", "remote", "other", "unknown"]

# Where each status may go by hand. Submitted is final.
MOVES = {
    "queued": {"rejected"},
    "draft_ready": {"reviewed", "rejected"},
    "reviewed": {"draft_ready", "rejected", "submitted"},
    "rejected": {"draft_ready"},
    "confirmation_pending": {"reviewed", "submitted"},
    "submitted": set(),
}


def database():
    with SessionLocal.begin() as session:
        yield session


def start_worker() -> None:
    """Score and draft whatever is queued. A second worker waits for the first."""
    logs = PROJECT_ROOT / "logs"
    logs.mkdir(exist_ok=True)
    with (logs / "dashboard-worker.log").open("a") as output:
        subprocess.Popen(
            [sys.executable, "-m", "app.workers.process", "--wait"],
            cwd=BACKEND_DIR, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
            start_new_session=True,
        )


def worker():
    """Overridden in tests, so they never start a real worker."""
    return start_worker


def data_root():
    return DATA_DIR


def profile_now() -> Profile:
    return load_profile()


Database = Annotated[Session, Depends(database, scope="function")]  # commit before replying
CurrentProfile = Annotated[Profile, Depends(profile_now)]
Worker = Annotated[object, Depends(worker)]
Root = Annotated[object, Depends(data_root)]


def models_available() -> dict[str, bool]:
    try:
        reply = httpx.get(f"{llm.HOST}/api/tags", timeout=2).raise_for_status().json()
        names = {m["name"] for m in reply["models"]}
    except (httpx.HTTPError, KeyError, ValueError):
        names = set()
    found = {"8B": llm.EVAL_MODEL in names, "27B": llm.DRAFT_MODEL in names}
    if settings.letter_writer == "claude":
        found["Claude"] = bool(shutil.which("claude") or shutil.which("claude", path="/opt/homebrew/bin"))
    return found


@router.get("/health")
def health(response: Response) -> Health:
    run, sources, connected = None, [], True
    try:
        with SessionLocal() as session:
            run = session.scalars(select(ScanRun).order_by(ScanRun.id.desc()).limit(1)).first()
            rows = [
                *session.scalars(select(Company).where(Company.enabled).order_by(Company.name)),
                *session.scalars(select(ListSource).order_by(ListSource.name)),
            ]
            sources = [
                SourceHealth(name=r.name, last_success_at=r.last_success_at,
                             error="The last attempt failed. See logs/scan.log" if r.last_error else None)
                for r in rows
            ]
    except SQLAlchemyError:
        log.exception("the database is unavailable")
        connected, response.status_code = False, 503
    return Health(
        database=connected, models=models_available(), sources=sources, dry_run=settings.dry_run,
        last_scan_at=run.started_at if run else None, last_scan_status=run.status if run else None,
    )


@router.get("/jobs")
def list_jobs(
    session: Database,
    view: Literal["review", "all"] = "all",
    search: Annotated[str, Query(max_length=100)] = "",
    status: Status | None = None,
    family: Annotated[str | None, Query(max_length=40)] = None,
    tier: Tier | None = None,
    sort: Literal["score", "newest", "employer"] = "score",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> JobPage:
    words = search.lower().split()
    jobs = [
        j for j in views.load_jobs(session, load_search().scoring)
        if (view == "all" or views.needs_review(j))
        and (status is None or j.status == status)
        and (family is None or family in j.role_families)
        and (tier is None or j.location_tier == tier)
        and all(w in f"{j.title} {j.employer} {j.location}".lower() for w in words)
    ]
    jobs.sort(key=lambda j: j.id)
    if sort == "score":
        jobs.sort(key=lambda j: -1 if j.score is None else j.score, reverse=True)
    elif sort == "newest":
        jobs.sort(key=lambda j: j.first_seen_at, reverse=True)
    else:
        jobs.sort(key=lambda j: j.employer.lower())
    start = (page - 1) * page_size
    return JobPage(items=jobs[start : start + page_size], total=len(jobs), page=page, page_size=page_size)


@router.get("/metrics")
def get_metrics(session: Database) -> Metrics:
    return views.metrics(views.load_jobs(session, load_search().scoring))


def job_detail(session: Session, job_id: int, profile: Profile, root) -> JobDetail:
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "That job does not exist")
    evaluation = session.scalars(
        select(Evaluation).where(Evaluation.job_id == job.id, Evaluation.content_hash == job.content_hash)
    ).one_or_none()
    application = session.scalars(select(Application).where(Application.job_id == job.id)).one_or_none()
    documents = views.newest(
        session.scalars(select(Document).where(Document.application_id == application.id))
        if application else []
    )
    summary: JobSummary = views.summarize(job, evaluation, application, documents, load_search().scoring)
    return views.detail(summary, job, evaluation, application, documents, profile, root)


@router.get("/jobs/{job_id}")
def get_job(job_id: RowId, session: Database, profile: CurrentProfile, root: Root) -> JobDetail:
    return job_detail(session, job_id, profile, root)


@router.get("/applications/{application_id}")
def get_application(
    application_id: RowId, session: Database, profile: CurrentProfile, root: Root
) -> JobDetail:
    return job_detail(session, find_application(session, application_id).job_id, profile, root)


def find_application(session: Session, application_id: int, lock: bool = False) -> Application:
    application = session.get(Application, application_id, with_for_update=lock or None)
    if application is None:
        raise HTTPException(404, "That application does not exist")
    return application


@router.post("/jobs/{job_id}/generate", status_code=202)
def generate(
    job_id: RowId, profile: CurrentProfile, root: Root, run_worker: Worker
) -> JobDetail:
    """Queue one package per job and profile version. Repeating the call changes nothing."""
    start = False
    # Commit before the worker starts, or it would not see the queued row.
    with SessionLocal.begin() as session:
        job = session.get(Job, job_id, with_for_update=True)
        if job is None:
            raise HTTPException(404, "That job does not exist")
        evaluation = session.scalars(
            select(Evaluation).where(
                Evaluation.job_id == job.id, Evaluation.content_hash == job.content_hash,
                Evaluation.status == "done",
            )
        ).one_or_none()
        if evaluation is None:
            raise HTTPException(409, "This job has not been scored yet")
        if evaluation.eligibility == "ineligible":
            raise HTTPException(409, "You do not meet a stated requirement for this job")
        application = session.scalars(
            select(Application).where(Application.job_id == job.id).with_for_update()
        ).one_or_none()
        if application is None:
            application = Application(job_id=job.id, status="queued")
            session.add(application)
            session.flush()
            start = True
        elif application.status in ("confirmation_pending", "submitted"):
            raise HTTPException(409, "This application was already sent")
        else:
            current = list(
                session.scalars(
                    select(Document).where(
                        Document.application_id == application.id,
                        Document.profile_version == profile.version,
                    )
                )
            )
            finished = len(current) == 3 and all(d.status == "valid" for d in current)
            if finished:
                if application.status == "rejected":
                    application.status = "draft_ready"
            else:
                start = True
                application.status = "queued"
                for document in current:
                    document.status, document.problems = "pending", []
    if start:
        run_worker()
    with SessionLocal() as session:
        return job_detail(session, job_id, profile, root)


@router.patch("/applications/{application_id}")
def change_status(
    application_id: RowId, change: StatusChange, session: Database, profile: CurrentProfile, root: Root
) -> JobDetail:
    application = find_application(session, application_id, lock=True)
    if change.status != application.status:
        if change.status not in MOVES[application.status]:
            old, new = (s.replace("_", " ") for s in (application.status, change.status))
            raise HTTPException(409, f"An application cannot go from {old} to {new}")
        documents = views.newest(
            session.scalars(select(Document).where(Document.application_id == application.id))
        )
        if change.status in ("draft_ready", "reviewed") and (
            views.package_state(application, documents) != "ready"
        ):
            raise HTTPException(409, "Generate a complete package first")
        attempt = session.scalars(
            select(SubmissionAttempt).where(
                SubmissionAttempt.application_id == application.id, SubmissionAttempt.status != "failed"
            )
        ).one_or_none()
        if change.status == "submitted":
            confirmation = (change.confirmation or "").strip()
            if len(confirmation) < 3:
                raise HTTPException(422, "Add the receipt number or how you know it was received")
            application.confirmation = confirmation
            application.submitted_at = datetime.now(UTC)
            if attempt:
                attempt.status, attempt.receipt = "confirmed", confirmation
        elif attempt:
            # You checked the portal and nothing had arrived.
            attempt.status, attempt.finished_at = "failed", datetime.now(UTC)
        application.status = change.status
        session.flush()
    return job_detail(session, application.job_id, profile, root)


@router.get("/applications/{application_id}/documents/{kind}")
def download(
    application_id: RowId,
    kind: Literal["resume", "cover_letter"],
    session: Database,
    root: Root,
    format: Literal["pdf", "docx"] = "pdf",
) -> FileResponse:
    application = find_application(session, application_id)
    document = views.newest(
        session.scalars(select(Document).where(Document.application_id == application.id))
    ).get(kind)
    path = views.document_file(root, application.job_id, document, format) if document else None
    if path is None:
        raise HTTPException(404, "That document is not available")
    return FileResponse(
        path, filename=path.name, content_disposition_type="inline" if format == "pdf" else "attachment"
    )


@router.get("/discovered")
def list_discovered(
    session: Database,
    search: Annotated[str, Query(max_length=100)] = "",
    family: Annotated[str | None, Query(max_length=40)] = None,
    tier: Tier | None = None,
    ready: bool = False,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> DiscoveredPage:
    where = [DiscoveredJob.status == "new", DiscoveredJob.closed_at.is_(None)]
    for word in search.split():
        where.append(or_(*(c.icontains(word, autoescape=True) for c in (
            DiscoveredJob.title, DiscoveredJob.employer, DiscoveredJob.location))))
    if family:
        where.append(DiscoveredJob.role_families.contains([family]))
    if tier:
        where.append(DiscoveredJob.location_tier == tier)
    if ready:
        where.append(DiscoveredJob.description.is_not(None))
    order = case({"preferred": 0, "remote": 1, "unknown": 2}, value=DiscoveredJob.location_tier, else_=3)
    total = session.scalar(select(func.count()).select_from(DiscoveredJob).where(*where)) or 0
    rows = session.scalars(
        select(DiscoveredJob).where(*where)
        .order_by(order, DiscoveredJob.posted_at.desc().nulls_last(), DiscoveredJob.id)
        .offset((page - 1) * page_size).limit(page_size)
    )
    items = [
        DiscoveredRole(
            id=r.id, title=r.title, employer=r.employer, location=r.location,
            location_tier=r.location_tier, role_families=r.role_families, url=views.web_link(r.url),
            flags=r.review_flags, posted_at=r.posted_at, has_description=bool(r.description),
        )
        for r in rows
    ]
    return DiscoveredPage(items=items, total=total, page=page, page_size=page_size)


def find_discovered(session: Session, row_id: int) -> DiscoveredJob:
    row = session.get(DiscoveredJob, row_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "That role does not exist")
    return row


@router.post("/discovered/{row_id}/dismiss", status_code=204)
def dismiss(row_id: RowId, session: Database) -> None:
    row = find_discovered(session, row_id)
    if row.status not in ("new", "dismissed"):
        raise HTTPException(409, "That role is already in your jobs")
    row.status = "dismissed"


@router.post("/discovered/{row_id}/restore", status_code=204)
def restore(row_id: RowId, session: Database) -> None:
    row = find_discovered(session, row_id)
    if row.status not in ("new", "dismissed"):
        raise HTTPException(409, "That role is already in your jobs")
    row.status = "new"


@router.post("/discovered/{row_id}/approve", status_code=201)
def approve_discovered(row_id: RowId, body: Approval, run_worker: Worker) -> Approved:
    with SessionLocal.begin() as session:
        row = find_discovered(session, row_id)
        try:
            job_id = approve(session, row, body.description, body.url).id
        except ValueError as exc:
            message = str(exc)
            if "full job description" in message:
                message = "Paste the full job description, at least 200 characters"
            raise HTTPException(422, message) from None
    run_worker()
    return Approved(job_id=job_id)
