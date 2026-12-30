"""Review roles found on the public internship lists.

Run from backend/:
  uv run python -m app.workers.discovered list [--all]
  uv run python -m app.workers.discovered dismiss 12
  uv run python -m app.workers.discovered approve 12
  pbpaste | uv run python -m app.workers.discovered approve 12 --description - --url LINK
  pbpaste | uv run python -m app.workers.discovered add --employer Acme --title "Security Intern" \
      --location "Seattle, WA" --url LINK --description -

Use add for a role you found yourself. It is approved straight away.

Approving needs the full description. Supported boards supply it. Otherwise copy
it from the employer's page. Listings without a target location are hidden
unless you pass --all.
"""

import argparse
import asyncio
import sys
from pathlib import Path

import httpx
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.connectors.base import FeedError, Posting
from app.connectors.internship_lists import board_link, fetch_details
from app.models import Company, DiscoveredJob, Job
from app.services.config import SearchConfig, load_search
from app.services.evaluation_queue import queue_evaluation
from app.services.matching import match

MIN_DESCRIPTION = 200


def approve(
    session: Session, row: DiscoveredJob, description: str | None = None, url: str | None = None
) -> Job:
    """Turn a discovered role into a job and queue its evaluation."""
    if row.status in ("approved", "linked"):
        raise ValueError(f"{row.id} is already job {row.job_id}")
    if url:
        if not url.startswith(("https://", "http://")):
            raise ValueError("The link must start with http:// or https://")
        row.url = url
        row.board_source, row.board_id, row.external_id = board_link(url) or (None, None, None)
    if description:
        row.description = description.replace("\x00", "").strip()
    if len(row.description or "") < MIN_DESCRIPTION:
        raise ValueError(
            f"{row.id} needs the full job description. Open {row.url}, copy the "
            "description, then use --description"
        )
    key = (
        (row.board_source, row.board_id, row.external_id)
        if row.board_source
        else ("discovered", "lists", str(row.id))
    )
    job = session.scalars(
        select(Job).where(Job.source == key[0], Job.board_id == key[1], Job.external_id == key[2])
    ).one_or_none()
    if job is None:
        posting = Posting(
            external_id=key[2],
            title=row.title,
            location=row.location,
            description=row.description,
            job_url=row.url,
            apply_url=row.url,
            raw={"discovered_id": row.id, "entries": row.entries},
        )
        job = Job(
            company_id=session.scalar(
                select(Company.id).where(Company.source == key[0], Company.board_id == key[1])
            ),
            source=key[0],
            board_id=key[1],
            external_id=key[2],
            title=posting.title,
            employer=row.employer,
            location=posting.location,
            description=posting.description,
            job_url=posting.job_url,
            apply_url=posting.apply_url,
            role_families=row.role_families,
            location_tier=row.location_tier,
            review_flags=row.review_flags,
            content_hash=posting.content_hash,
            raw=posting.raw,
        )
        session.add(job)
        session.flush()
        queue_evaluation(session, job)
    row.job_id, row.status = job.id, "approved"
    return job


def add(
    session: Session, search: SearchConfig, employer: str, title: str, location: str, url: str,
    description: str,
) -> Job:
    """Save a role you found yourself as an approved job."""
    if session.scalars(select(Job).where(Job.job_url == url)).first():
        raise ValueError("That link is already a job")
    found = match(
        Posting(external_id="", title=title, location=location, description=description,
                job_url=url, apply_url=url, raw={}),
        search,
    )
    if found is None:
        raise ValueError("That title does not match the internship or season in search.yaml")
    row = DiscoveredJob(
        title=title, employer=employer, location=location, url=url, entries={}, status="new",
        role_families=found.role_families, location_tier=found.location_tier,
        review_flags=found.review_flags,
    )
    session.add(row)
    session.flush()
    return approve(session, row, description, url)


def show(session: Session, everything: bool) -> None:
    tier = case({"preferred": 0, "remote": 1, "unknown": 2}, value=DiscoveredJob.location_tier, else_=3)
    waiting = [DiscoveredJob.status == "new", DiscoveredJob.closed_at.is_(None)]
    query = select(DiscoveredJob).where(*waiting)
    if not everything:
        query = query.where(DiscoveredJob.location_tier != "other")
    rows = list(session.scalars(query.order_by(tier, DiscoveredJob.posted_at.desc())))
    for row in rows:
        ready = "description ready" if row.description else "needs description"
        print(f"{row.id:>4}  {row.employer} | {row.title}")
        print(f"      {row.location} | {row.posted_at:%b %d} | {ready}")
        print(f"      {row.url}")
        for flag in row.review_flags:
            print(f"      - {flag}")
    total = session.scalar(select(func.count()).select_from(DiscoveredJob).where(*waiting))
    print(f"\n{len(rows)} shown, {total} waiting")

    registered = {tuple(r) for r in session.execute(select(Company.source, Company.board_id))}
    boards = session.execute(
        select(DiscoveredJob.employer, DiscoveredJob.board_source, DiscoveredJob.board_id)
        .where(*waiting, DiscoveredJob.board_source.is_not(None))
        .distinct()
        .order_by(DiscoveredJob.employer)
    )
    new = [b for b in boards if (b[1], b[2]) not in registered]
    if new:
        print("\nBoards you could add to config/companies.yaml:")
        for employer, source, board in new:
            print(f"  {employer}: source {source}, board_id {board}")


async def download(url: str) -> str | None:
    link = board_link(url)
    if not link:
        return None
    async with httpx.AsyncClient(
        timeout=30, headers={"User-Agent": "job-feed-reader/0.1"}
    ) as client:
        return (await fetch_details(client, *link)).description


def main() -> None:
    parser = argparse.ArgumentParser(prog="discovered")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list").add_argument("--all", action="store_true")
    actions.add_parser("dismiss").add_argument("id", type=int)
    approving = actions.add_parser("approve")
    approving.add_argument("id", type=int)
    approving.add_argument("--description", help="text file, or - for piped text")
    approving.add_argument("--url", help="the employer's own link")
    adding = actions.add_parser("add")
    for name in ("employer", "title", "location", "url", "description"):
        adding.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    text = None
    if getattr(args, "description", None):
        text = sys.stdin.read() if args.description == "-" else Path(args.description).read_text()

    from app.db import SessionLocal

    with SessionLocal.begin() as session:
        if args.action == "list":
            return show(session, args.all)
        if args.action == "add":
            try:
                job = add(session, load_search(), args.employer, args.title, args.location,
                          args.url, text)
            except ValueError as exc:
                sys.exit(str(exc))
            print(f"Added as job {job.id}: {job.employer} | {job.title}")
            return
        row = session.get(DiscoveredJob, args.id)
        if row is None:
            sys.exit(f"No discovered role {args.id}")
        if args.action == "dismiss":
            if row.status != "new":
                sys.exit(f"{row.id} is already {row.status}")
            row.status = "dismissed"
            print(f"Dismissed {row.employer} | {row.title}")
            return
        try:
            if not text and (args.url or not row.description):
                text = asyncio.run(download(args.url or row.url))
            job = approve(session, row, text, args.url)
        except (ValueError, FeedError) as exc:
            sys.exit(str(exc))
        print(f"Approved as job {job.id}: {job.employer} | {job.title}")


if __name__ == "__main__":
    main()
