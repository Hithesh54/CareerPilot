"""Review roles found on the public internship lists.

Run from backend/:
  uv run python -m app.workers.discovered list [--all]
  uv run python -m app.workers.discovered dismiss 12
  uv run python -m app.workers.discovered approve 12
  pbpaste | uv run python -m app.workers.discovered approve 12 --description - --url LINK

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
from app.services.evaluation_queue import queue_evaluation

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
    args = parser.parse_args()

    from app.db import SessionLocal

    with SessionLocal.begin() as session:
        if args.action == "list":
            return show(session, args.all)
        row = session.get(DiscoveredJob, args.id)
        if row is None:
            sys.exit(f"No discovered role {args.id}")
        if args.action == "dismiss":
            if row.status != "new":
                sys.exit(f"{row.id} is already {row.status}")
            row.status = "dismissed"
            print(f"Dismissed {row.employer} | {row.title}")
            return
        text = None
        if args.description:
            text = sys.stdin.read() if args.description == "-" else Path(args.description).read_text()
        try:
            if not text and (args.url or not row.description):
                text = asyncio.run(download(args.url or row.url))
            job = approve(session, row, text, args.url)
        except (ValueError, FeedError) as exc:
            sys.exit(str(exc))
        print(f"Approved as job {job.id}: {job.employer} | {job.title}")


if __name__ == "__main__":
    main()
