"""Read the public internship lists and the boards their links point to."""

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from app.connectors import ashby, greenhouse, lever
from app.connectors.base import FeedError, Posting, decode, get, get_json
from app.services.config import InternshipList, Target

UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
BOARD_LINKS = {
    "boards.greenhouse.io": ("greenhouse", r"/([\w.-]+)/jobs/(\d+)"),
    "job-boards.greenhouse.io": ("greenhouse", r"/([\w.-]+)/jobs/(\d+)"),
    "jobs.lever.co": ("lever", rf"/([\w.-]+)/({UUID})"),
    "jobs.ashbyhq.com": ("ashby", rf"/([\w.-]+)/({UUID})"),
}


def board_link(url: str) -> tuple[str, str, str] | None:
    """Return the platform, board ID and job ID for a supported board link."""
    parts = urlsplit(url)
    platform, pattern = BOARD_LINKS.get((parts.hostname or "").lower(), (None, None))
    found = re.match(pattern + r"(?:/|$)", parts.path) if pattern else None
    return (platform, found.group(1), found.group(2)) if found else None


def parse(item: dict, source: InternshipList, target: Target) -> Posting | None:
    """Return None when the entry is inactive or for another term."""
    if not item.get("active") or not item.get("is_visible", True):
        return None
    url = item["url"].strip()
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("unsupported link")
    if source.year:
        terms = [f"{item.get('season', '')} {source.year}"]
    else:
        terms = item.get("terms") or []
    terms = [t.lower() for t in terms if re.search(r"\d{4}", t) and t.split()[0].isalpha()]
    wanted = f"{target.season} {target.year}"
    if terms and wanted not in terms:
        return None
    return Posting(
        external_id=str(item["id"]),
        title=item["title"].strip(),
        location="; ".join(item.get("locations") or []),
        description="",
        job_url=url,
        apply_url=url,
        source_updated_at=datetime.fromtimestamp(item["date_posted"], UTC),
        is_internship=wanted in terms,
        term_confirmed=wanted in terms,
        raw=item,
    )


async def fetch(
    client: httpx.AsyncClient, source: InternshipList, target: Target, etag: str | None
) -> tuple[list[Posting] | None, str | None]:
    """Return postings and the ETag. Postings are None if nothing changed."""
    response = await get(client, source.url, headers={"If-None-Match": etag} if etag else None)
    if response.status_code == 304:
        return None, etag
    items = decode(response)
    if not isinstance(items, list) or not items:
        raise FeedError("list was empty or had an unexpected format")
    postings, bad = [], 0
    for item in items:
        try:
            posting = parse(item, source, target)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            bad += 1
            continue
        if posting:
            postings.append(posting)
    if bad > len(items) / 10:
        raise FeedError(f"{bad} of {len(items)} entries could not be read")
    return postings, response.headers.get("ETag")


async def fetch_details(
    client: httpx.AsyncClient, platform: str, board: str, job_id: str
) -> Posting:
    """Fetch one posting from its public board."""
    if platform == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
        return greenhouse.parse(await get_json(client, url, {}))
    if platform == "lever":
        url = f"https://api.lever.co/v0/postings/{board}/{job_id}"
        return lever.parse(await get_json(client, url, {"mode": "json"}))
    # Ashby has no public endpoint for a single posting.
    for posting in await ashby.fetch(client, board):
        if posting.external_id == job_id:
            return posting
    raise FeedError("the board no longer lists this job")
