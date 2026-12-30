"""Load the verified profile. Every fact must cite a known source."""

import hashlib
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from app.settings import DATA_DIR

PROFILE_PATH = DATA_DIR / "profile" / "profile.json"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Strict):
    id: str
    description: str  # for example "Transcript, Fall 2026" or a repository path


class Fact(Strict):
    id: str
    kind: Literal["project", "employment", "coursework", "skill", "certification", "education"]
    title: str = ""
    dates: str = ""
    text: str
    skills: list[str] = []
    source_id: str


class Education(Strict):
    school: str | None = None
    degree: str | None = None
    enrolled: bool | None = None
    expected_graduation: date | None = None

    @field_validator("expected_graduation", mode="before")
    @classmethod
    def month_and_year(cls, value):
        for pattern in ("%B %Y", "%b %Y", "%m/%Y", "%Y-%m"):
            try:
                return datetime.strptime(value, pattern).date()
            except (TypeError, ValueError):
                continue
        return value


class Eligibility(Strict):
    """None means unanswered, so related requirements go to review."""

    us_work_authorized: bool | None = None
    needs_sponsorship: bool | None = None
    us_citizen: bool | None = None
    us_permanent_resident: bool | None = None
    willing_to_relocate: bool | None = None


class Profile(Strict):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    links: list[str] = []
    education: Education = Education()
    eligibility: Eligibility = Eligibility()
    sources: list[Source] = []
    facts: list[Fact] = []

    @model_validator(mode="after")
    def check_ids(self):
        for label, items in (("source", self.sources), ("fact", self.facts)):
            ids = [i.id for i in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id")
        known = {s.id for s in self.sources}
        for fact in self.facts:
            if fact.source_id not in known:
                raise ValueError(f"fact {fact.id} cites unknown source {fact.source_id}")
        return self

    @property
    def version(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:12]

    def blanks(self) -> list[str]:
        missing = [f for f in ("name", "email") if getattr(self, f) is None]
        for section in ("education", "eligibility"):
            values = getattr(self, section).model_dump()
            missing += [f"{section}.{k}" for k, v in values.items() if v is None]
        if not self.facts:
            missing.append("facts")
        return missing


def load_profile(path: Path = PROFILE_PATH) -> Profile:
    return Profile.model_validate_json(path.read_text())


if __name__ == "__main__":
    if not PROFILE_PATH.exists():
        PROFILE_PATH.write_text(Profile().model_dump_json(indent=2) + "\n")
        print(f"Created blank profile: {PROFILE_PATH}")
    try:
        profile = load_profile()
    except ValidationError as exc:
        sys.exit(f"Profile is invalid:\n{exc}")
    print(f"Valid. Version {profile.version}, {len(profile.facts)} facts.")
    print("Still blank:", ", ".join(profile.blanks()) or "nothing")
