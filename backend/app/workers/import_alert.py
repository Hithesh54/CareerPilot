"""Import a saved LinkedIn or Indeed alert email into the alert_items queue.

Run from backend/: uv run python -m app.workers.import_alert path/to/alert.eml
Reads the saved file only. Links are stored and never opened.
"""

import re
import sys
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup, Tag
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AlertItem, Company

MAX_CONTEXT = 300


def job_link(url: str) -> tuple[str, str, str] | None:
    """Return source, job ID and a clean link without tracking parameters."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        found = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)(?:/|$)", parts.path)
        if found:
            job_id = found.group(1)
            return "linkedin", job_id, f"https://www.linkedin.com/jobs/view/{job_id}/"
    if host == "indeed.com" or host.endswith(".indeed.com"):
        job_id = parse_qs(parts.query).get("jk", [""])[0]
        if re.fullmatch(r"[0-9a-f]{8,32}", job_id):
            return "indeed", job_id, f"https://www.indeed.com/viewjob?jk={job_id}"
    return None


def surrounding_text(anchor: Tag) -> str:
    """Widen from the link until its card ends, before the next job begins."""
    this_job = job_link(anchor["href"])
    best = anchor
    for parent in anchor.parents:
        links = {job_link(a["href"]) for a in parent.find_all("a", href=True)} - {None}
        if links != {this_job} or parent.name in ("body", "html", "[document]"):
            break
        best = parent
    return " ".join(best.get_text(" ").split())[:MAX_CONTEXT]


def parse_alert(message: EmailMessage) -> list[dict]:
    body = message.get_body(preferencelist=("html",))
    if body is None:
        return []
    received = None
    if message["Date"]:
        try:
            received = parsedate_to_datetime(str(message["Date"]))
        except ValueError:
            pass
    if received and received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    items: dict[tuple[str, str], dict] = {}
    for anchor in BeautifulSoup(body.get_content(), "html.parser").find_all("a", href=True):
        link = job_link(anchor["href"])
        title = " ".join(anchor.get_text(" ").split())
        if link and title:
            source, external_id, url = link
            items.setdefault(
                (source, external_id),
                {
                    "source": source,
                    "external_id": external_id,
                    "url": url,
                    "title": title,
                    "context": surrounding_text(anchor),
                    "received_at": received or datetime.now(UTC),
                },
            )
    return list(items.values())


def import_alert(session: Session, message: EmailMessage) -> tuple[int, int]:
    """Return the number of job links found and the number newly stored."""
    companies = list(session.scalars(select(Company)))
    items = parse_alert(message)
    added = 0
    for item in items:
        # Look past the title, which can name a product or another employer.
        rest = item["context"].replace(item["title"], " ")
        matches = [
            c.id
            for c in companies
            if re.search(rf"(?<!\w){re.escape(c.name)}(?!\w)", rest, re.IGNORECASE)
        ]
        company_id = matches[0] if len(matches) == 1 else None
        added += len(
            session.scalars(
                insert(AlertItem)
                .values(**item, company_id=company_id)
                .on_conflict_do_nothing()
                .returning(AlertItem.id)
            ).all()
        )
    return len(items), added


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: uv run python -m app.workers.import_alert path/to/alert.eml")
    from app.db import SessionLocal

    with Path(sys.argv[1]).open("rb") as handle:
        email = BytesParser(policy=policy.default).parse(handle)
    with SessionLocal.begin() as db:
        found, new = import_alert(db, email)
    print(f"{found} job links found, {new} new")
