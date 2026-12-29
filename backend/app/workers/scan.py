"""Fetch enabled boards, store matching jobs and queue them for evaluation.

Run from backend/: uv run python -m app.workers.scan
"""

import asyncio
import logging
import sys
from datetime import UTC, datetime

import httpx
from rapidfuzz import fuzz
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.connectors import FETCHERS
from app.connectors.base import Posting
from app.models import Company, Job, ScanRun
from app.services.config import CompanyConfig, SearchConfig, load_companies, load_search
from app.services.discovery import discover
from app.services.evaluation_queue import queue_evaluation
from app.services.matching import match

log = logging.getLogger("careerpilot.scan")

TIMEOUT_SECONDS = 30
MAX_CONCURRENT = 3
SCAN_LOCK = 727001  # arbitrary PostgreSQL advisory lock number


def sync_companies(session: Session, registry: list[CompanyConfig]) -> list[Company]:
    """Mirror companies.yaml. Removed entries are disabled, never deleted."""
    existing = {(c.source, c.board_id): c for c in session.scalars(select(Company))}
    for company in existing.values():
        company.enabled = False
    for item in registry:
        company = existing.get((item.source, item.board_id))
        if company is None:
            company = Company(source=item.source, board_id=item.board_id)
            session.add(company)
        company.name = item.name
        company.enabled = item.enabled
    session.flush()
    return list(session.scalars(select(Company).where(Company.enabled).order_by(Company.id)))


async def fetch_all(
    companies: list[Company], client: httpx.AsyncClient
) -> list[list[Posting] | Exception]:
    slots = asyncio.Semaphore(MAX_CONCURRENT)

    async def one(company: Company) -> list[Posting]:
        async with slots:
            return await FETCHERS[company.source](client, company.board_id)

    return await asyncio.gather(*(one(c) for c in companies), return_exceptions=True)


def find_duplicate(session: Session, job: Job) -> int | None:
    """Look for the same role on another board of the same employer."""
    others = session.scalars(
        select(Job)
        .where(
            func.lower(Job.employer) == job.employer.lower(),
            (Job.source != job.source) | (Job.board_id != job.board_id),
        )
        .order_by(Job.id)
    )
    for other in others:
        if job.requisition_id and job.requisition_id == other.requisition_id:
            return other.id
        if (
            fuzz.token_sort_ratio(job.title.lower(), other.title.lower()) >= 90
            and fuzz.token_set_ratio(job.location.lower(), other.location.lower()) >= 80
        ):
            return other.id
    return None


def store_board(
    session: Session, company: Company, postings: list[Posting], search: SearchConfig
) -> dict[str, int]:
    now = datetime.now(UTC)
    counts = {"fetched": len(postings), "matched": 0, "inserted": 0, "updated": 0, "closed": 0}
    known = {
        job.external_id: job
        for job in session.scalars(
            select(Job).where(Job.source == company.source, Job.board_id == company.board_id)
        )
    }
    for posting in {p.external_id: p for p in postings}.values():
        job = known.get(posting.external_id)
        found = match(posting, search)
        counts["matched"] += found is not None
        if job is None and found is None:
            continue

        is_new = job is None
        if job is None:
            job = Job(
                source=company.source,
                board_id=company.board_id,
                external_id=posting.external_id,
            )
            session.add(job)
        changed = is_new or job.content_hash != posting.content_hash
        reopened = job.closed_at is not None
        rematched = found is not None and job.matches_search is False

        # Set every time: an approved discovery starts without a company.
        job.company_id = company.id
        job.employer = company.name
        job.requisition_id = posting.requisition_id
        job.title = posting.title
        job.location = posting.location
        job.description = posting.description
        job.job_url = posting.job_url
        job.apply_url = posting.apply_url
        job.compensation = posting.compensation
        job.source_updated_at = posting.source_updated_at
        job.content_hash = posting.content_hash
        job.raw = posting.raw
        job.last_seen_at = now
        job.closed_at = None
        job.matches_search = found is not None
        if found:
            job.role_families = found.role_families
            job.location_tier = found.location_tier
            job.review_flags = found.review_flags
        session.flush()

        counts["inserted"] += is_new
        counts["updated"] += changed and not is_new
        if is_new:
            job.possible_duplicate_of = find_duplicate(session, job)
        if found and (changed or reopened or rematched):
            queue_evaluation(session, job)

    # An empty feed is more likely a fault than every role closing at once.
    if postings:
        seen = {p.external_id for p in postings}
        for external_id, job in known.items():
            if external_id not in seen and job.closed_at is None:
                job.closed_at = now
                counts["closed"] += 1
    return counts


async def scan(
    sessions: sessionmaker[Session],
    registry: list[CompanyConfig],
    search: SearchConfig,
    client: httpx.AsyncClient,
) -> ScanRun | None:
    """Run one scan. Returns None if another scan holds the lock."""
    with sessions() as lock_session:
        if not lock_session.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": SCAN_LOCK}):
            log.info("another scan is running, skipping")
            return None
        try:
            return await _scan(sessions, registry, search, client)
        finally:
            lock_session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SCAN_LOCK})


async def _scan(sessions, registry, search, client) -> ScanRun:
    with sessions.begin() as session:
        # Holding the lock means any run still marked running was interrupted.
        session.execute(
            update(ScanRun)
            .where(ScanRun.status == "running")
            .values(status="failed", finished_at=func.now())
        )
        run = ScanRun()
        session.add(run)
        companies = sync_companies(session, registry)
        session.flush()
        run_id = run.id

    results = await fetch_all(companies, client)

    boards: dict[str, dict] = {}
    for company, result in zip(companies, results, strict=True):
        key = f"{company.source}/{company.board_id}"
        error = result if isinstance(result, Exception) else None
        if error is None:
            try:
                with sessions.begin() as session:
                    boards[key] = store_board(session, company, result, search)
                    row = session.get_one(Company, company.id)
                    row.last_success_at = datetime.now(UTC)
                    row.last_error = None
                log.info("%s %s", key, boards[key])
                if not result:
                    log.warning("%s returned an empty feed", key)
            except Exception as exc:
                error = exc
        if error is not None:
            message = f"{type(error).__name__}: {error}"[:500]
            boards[key] = {"error": message}
            log.error("%s failed: %s", key, message)
            with sessions.begin() as session:
                session.get_one(Company, company.id).last_error = message

    boards |= await discover(sessions, search, client)

    failures = sum("error" in b for b in boards.values())
    with sessions.begin() as session:
        run = session.get_one(ScanRun, run_id)
        run.finished_at = datetime.now(UTC)
        run.boards = boards
        for name in ("inserted", "updated", "closed"):
            setattr(run, name, sum(b.get(name, 0) for b in boards.values()))
        if failures == 0:
            run.status = "ok"
        else:
            run.status = "failed" if failures == len(boards) else "partial"
        return run


async def main() -> int:
    from app.db import SessionLocal

    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, headers={"User-Agent": "job-feed-reader/0.1"}
    ) as client:
        run = await scan(SessionLocal, load_companies(), load_search(), client)
    if run is None:
        return 0
    log.info(
        "scan %s %s: %s inserted, %s updated, %s closed",
        run.id, run.status, run.inserted, run.updated, run.closed,
    )
    return 1 if run.status == "failed" else 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(asyncio.run(main()))
