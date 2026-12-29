"""Keep the discovered queue in step with the public internship lists."""

import asyncio
import hashlib
import logging
import re
from datetime import UTC, datetime

import httpx
from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import Posting
from app.connectors.internship_lists import board_link, fetch, fetch_details
from app.models import DiscoveredJob, Job, ListSource
from app.services.config import InternshipList, SearchConfig
from app.services.matching import Match, match

log = logging.getLogger("careerpilot.discovery")

MAX_DETAILS_PER_SCAN = 20
MAX_DETAIL_ATTEMPTS = 3
MAX_CONCURRENT = 3
PLACES = {"nyc": "new york, ny", "sf": "san francisco, ca"}


def employer_key(name: str) -> str:
    name = re.sub(r"[^\w\s]", "", name.lower())
    return re.sub(r"\s+(inc|llc|ltd|corp|corporation|company|co)$", "", name).strip()


def title_key(title: str) -> str:
    return " ".join(re.findall(r"\w+", title.lower()))


def same_place(a: str, b: str) -> bool:
    def split(value: str) -> list[str]:
        places = [p.strip().lower() for p in value.split(";")]
        return [PLACES.get(p, p) for p in places if p]

    if "remote" in a.lower() and "remote" in b.lower():
        return True
    return any(fuzz.token_sort_ratio(x, y) >= 85 for x in split(a) for y in split(b))


def same_role(a: Posting | DiscoveredJob, employer: str, b: DiscoveredJob | Job) -> bool:
    return (
        employer_key(employer) == employer_key(b.employer)
        and fuzz.token_sort_ratio(title_key(a.title), title_key(b.title)) >= 90
        and same_place(a.location, b.location)
    )


def flags_for(found: Match, item: dict) -> list[str]:
    flags = list(found.review_flags)
    sponsorship = item.get("sponsorship")
    if sponsorship and sponsorship not in ("Other", "Offers Sponsorship"):
        flags.append(f"List says: {sponsorship}")
    degrees = item.get("degrees") or []
    if degrees and "Bachelor's" not in degrees:
        flags.append(f"Listed degrees: {', '.join(degrees)}")
    return flags


def store_list(
    session: Session, name: str, postings: list[Posting], search: SearchConfig
) -> dict[str, int]:
    counts = {"fetched": len(postings), "matched": 0, "new": 0, "merged": 0, "gone": 0}
    rows = list(session.scalars(select(DiscoveredJob).order_by(DiscoveredJob.id)))
    known = {row.entries[name]: row for row in rows if name in row.entries}
    matched = {p.external_id: (p, m) for p in postings if (m := match(p, search))}
    counts["matched"] = len(matched)

    for entry_id, (posting, found) in matched.items():
        employer = str(posting.raw["company_name"]).strip()
        row = known.get(entry_id)
        if row is None:
            # Merge across lists only. One list can hold two similar openings.
            row = next(
                (r for r in rows if name not in r.entries and same_role(posting, employer, r)),
                None,
            )
            if row is not None:
                row.entries = {**row.entries, name: entry_id}
                counts["merged"] += 1
        link = board_link(posting.job_url)
        if row is None:
            row = DiscoveredJob(entries={name: entry_id}, status="new")
            session.add(row)
            rows.append(row)
            counts["new"] += 1
        elif len(row.entries) > 1 and (row.board_source or not link):
            # Keep the first list's details unless this one has a better link.
            row.closed_at = None
            continue
        row.title = posting.title
        row.employer = employer
        row.location = posting.location
        row.posted_at = posting.source_updated_at
        row.role_families = found.role_families
        row.location_tier = found.location_tier
        row.review_flags = flags_for(found, posting.raw)
        row.closed_at = None
        if row.url != posting.job_url:
            row.url = posting.job_url
            row.board_source, row.board_id, row.external_id = link or (None, None, None)
            row.description, row.detail_error, row.detail_attempts = None, None, 0

    for entry_id, row in known.items():
        if entry_id not in matched:
            row.entries = {k: v for k, v in row.entries.items() if k != name}
            if not row.entries:
                # Keep the ID so the row is recognized if it returns.
                row.entries = {name: entry_id}
                if row.closed_at is None:
                    row.closed_at = datetime.now(UTC)
                    counts["gone"] += 1
    return counts


def link_known_jobs(session: Session) -> int:
    """Take roles out of the queue that a configured board already supplied."""
    linked = 0
    jobs = list(session.scalars(select(Job).where(Job.closed_at.is_(None))))
    exact = {(j.source, j.board_id, j.external_id): j for j in jobs}
    for row in session.scalars(select(DiscoveredJob).where(DiscoveredJob.status == "new")):
        if row.board_source:
            job = exact.get((row.board_source, row.board_id, row.external_id))
        else:
            job = next((j for j in jobs if same_role(row, row.employer, j)), None)
        if job:
            row.job_id, row.status = job.id, "linked"
            linked += 1
    return linked


async def add_details(sessions: sessionmaker[Session], client: httpx.AsyncClient) -> int:
    with sessions() as session:
        rows = list(
            session.scalars(
                select(DiscoveredJob)
                .where(
                    DiscoveredJob.status == "new",
                    DiscoveredJob.closed_at.is_(None),
                    DiscoveredJob.board_source.is_not(None),
                    DiscoveredJob.description.is_(None),
                    DiscoveredJob.detail_attempts < MAX_DETAIL_ATTEMPTS,
                )
                .order_by(DiscoveredJob.detail_attempts, DiscoveredJob.id)
                .limit(MAX_DETAILS_PER_SCAN)
            )
        )
    slots = asyncio.Semaphore(MAX_CONCURRENT)

    async def one(row: DiscoveredJob) -> Posting:
        async with slots:
            return await fetch_details(client, row.board_source, row.board_id, row.external_id)

    results = await asyncio.gather(*(one(r) for r in rows), return_exceptions=True)
    added = 0
    with sessions.begin() as session:
        for old, result in zip(rows, results, strict=True):
            row = session.get_one(DiscoveredJob, old.id)
            row.detail_attempts += 1
            if isinstance(result, Exception):
                row.detail_error = f"{type(result).__name__}: {result}"[:500]
            else:
                row.description, row.detail_error = result.description, None
                added += 1
    return added


async def discover(
    sessions: sessionmaker[Session], search: SearchConfig, client: httpx.AsyncClient
) -> dict[str, dict]:
    enabled = [s for s in search.internship_lists if s.enabled]
    if not enabled:
        return {}
    search_hash = hashlib.sha256(search.model_dump_json().encode()).hexdigest()
    report: dict[str, dict] = {}
    for source in enabled:
        key = f"list/{source.name}"
        try:
            report[key] = await _update_list(sessions, source, search, search_hash, client)
            log.info("%s %s", key, report[key])
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:500]
            report[key] = {"error": message}
            log.error("%s failed: %s", key, message)
            with sessions.begin() as session:
                session.merge(ListSource(name=source.name, last_error=message))
    with sessions.begin() as session:
        linked = link_known_jobs(session)
    described = await add_details(sessions, client)
    with sessions() as session:
        waiting = session.scalar(
            select(func.count())
            .select_from(DiscoveredJob)
            .where(DiscoveredJob.status == "new", DiscoveredJob.closed_at.is_(None))
        )
    log.info(
        "discovered queue: %s waiting, %s linked to jobs, %s descriptions added",
        waiting, linked, described,
    )
    return report


async def _update_list(
    sessions: sessionmaker[Session],
    source: InternshipList,
    search: SearchConfig,
    search_hash: str,
    client: httpx.AsyncClient,
) -> dict:
    with sessions() as session:
        state = session.get(ListSource, source.name)
        etag = state.etag if state and state.search_hash == search_hash else None
    postings, new_etag = await fetch(client, source, search.target, etag)
    with sessions.begin() as session:
        counts = {"unchanged": True}
        if postings is not None:
            counts = store_list(session, source.name, postings, search)
        session.merge(
            ListSource(
                name=source.name,
                etag=new_etag,
                search_hash=search_hash,
                last_success_at=datetime.now(UTC),
                last_error=None,
            )
        )
    return counts
