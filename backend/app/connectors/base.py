import asyncio
import hashlib
import html
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from bs4 import BeautifulSoup

MAX_ATTEMPTS = 3
MAX_WAIT_SECONDS = 60


class FeedError(Exception):
    """A board failed or returned something unexpected."""


@dataclass
class Posting:
    external_id: str
    title: str
    location: str
    description: str
    job_url: str
    apply_url: str
    raw: dict[str, Any]
    requisition_id: str | None = None
    compensation: str | None = None
    source_updated_at: datetime | None = None
    teams: list[str] = field(default_factory=list)
    is_remote: bool = False
    is_internship: bool = False
    # The source itself states the target season and year.
    term_confirmed: bool = False

    @property
    def content_hash(self) -> str:
        """Covers what an applicant would read, so timestamp changes do not count."""
        parts = [self.title, self.location, self.description, self.apply_url, self.compensation]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def html_to_text(value: str | None) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for tag in soup.find_all(["br", "p", "li", "div", "h1", "h2", "h3", "h4"]):
        tag.append("\n")
    lines = (" ".join(line.split()) for line in soup.get_text().splitlines())
    return "\n".join(line for line in lines if line)


def escaped_html_to_text(value: str | None) -> str:
    return html_to_text(html.unescape(value or ""))


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def retry_after_seconds(value: str | None) -> float | None:
    """Retry-After holds either seconds or an HTTP date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def decode(response: httpx.Response) -> Any:
    try:
        # PostgreSQL text and JSONB cannot store NUL characters.
        return json.loads(response.text.replace("\\u0000", ""))
    except ValueError as exc:
        raise FeedError("response was not JSON") from exc


async def get_json(client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> Any:
    return decode(await get(client, url, params))


async def get(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Return a successful or 304 response, retrying temporary failures."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        wait = 2.0**attempt
        try:
            response = await client.get(url, params=params, headers=headers)
        except httpx.TransportError as exc:
            problem = type(exc).__name__
        else:
            if response.is_success or response.status_code == 304:
                return response
            problem = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                raise FeedError(problem)
            wait = retry_after_seconds(response.headers.get("Retry-After")) or wait
        # A longer wait is left to the next scheduled scan.
        if attempt == MAX_ATTEMPTS or wait > MAX_WAIT_SECONDS:
            raise FeedError(f"{problem} after {attempt} attempt(s)")
        await asyncio.sleep(wait)
