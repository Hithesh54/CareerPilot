"""Decide whether a posting belongs in the review queue. No model involved."""

import re
from dataclasses import dataclass
from functools import lru_cache

from app.connectors.base import Posting
from app.services.config import SearchConfig

SEASONS = {"spring": "spring", "summer": "summer", "fall": "fall", "autumn": "fall", "winter": "winter"}


@dataclass
class Match:
    role_families: list[str]
    location_tier: str
    review_flags: list[str]


@lru_cache
def _pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    parts = [
        re.escape(t.rstrip("*")) + (r"\w*" if t.endswith("*") else "") for t in terms
    ]
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)", re.IGNORECASE)


def contains(terms: list[str], text: str) -> bool:
    return bool(terms) and bool(_pattern(tuple(terms)).search(text))


def term_check(title: str, description: str, season: str, year: int) -> tuple[bool, str | None]:
    """Return whether to keep the posting, and a flag if the term is unconfirmed.

    Only the title can rule a posting out. Descriptions mention other dates.
    """
    years = {int(y) for y in re.findall(r"(?<!\d)20[2-4]\d(?!\d)", title)}
    seasons = {SEASONS[w] for w in re.findall(r"[a-z]+", title.lower()) if w in SEASONS}
    if (years and year not in years) or (seasons and season not in seasons):
        return False, None
    if years and seasons:
        return True, None
    if re.search(rf"\b{season}\b(?:\s+of)?[\s,]+{year}\b", description, re.IGNORECASE):
        return True, None
    return True, f"Start date not confirmed as {season.title()} {year}"


def location_check(posting: Posting, search: SearchConfig) -> tuple[str, str | None]:
    if contains(search.locations.preferred, posting.location):
        return "preferred", None
    if posting.is_remote or contains(search.locations.remote, posting.location):
        return "remote", "Check which locations the remote role accepts"
    words = re.sub(r"(?i)\b(hybrid|in-?office|on-?site)\b|[;,\s]", "", posting.location)
    if not words:
        return "unknown", "Location not stated"
    return "other", "Outside the preferred locations"


def match(posting: Posting, search: SearchConfig) -> Match | None:
    if not (posting.is_internship or contains(search.internship_terms, posting.title)):
        return None
    keep, term_flag = term_check(
        posting.title, posting.description, search.target.season, search.target.year
    )
    if not keep:
        return None
    if posting.term_confirmed:
        term_flag = None
    # "SoC" is a chip design term. "SOC" is a security operations center.
    heading = re.sub(r"\bSoCs?\b", "", " | ".join([posting.title, *posting.teams]))
    families = [name for name, terms in search.role_families.items() if contains(terms, heading)]
    flags = []
    if not families:
        if not contains(search.description_phrases, posting.description):
            return None
        flags.append("Security appears only in the description")
    tier, location_flag = location_check(posting, search)
    flags += [f for f in (term_flag, location_flag) if f]
    return Match(families, tier, flags)
