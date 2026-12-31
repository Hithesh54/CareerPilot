from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.settings import CONFIG_DIR


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Target(Strict):
    season: Literal["spring", "summer", "fall", "winter"]
    year: int


class Locations(Strict):
    preferred: list[str]
    remote: list[str]


class InternshipList(Strict):
    name: str = Field(pattern=r"^[a-z0-9_-]+$")
    url: str = Field(pattern=r"^https://raw\.githubusercontent\.com/")
    year: int | None = None
    enabled: bool = False


class Scoring(Strict):
    draft_at: int = 80
    review_at: int = 75
    # Without a target, disclosed pay is not scored.
    target_monthly_pay: int | None = None


def recommend(eligibility: str | None, score: float | None, scoring: Scoring) -> str:
    """The one rule that decides what happens to a scored job."""
    if eligibility is None or score is None:
        return "unscored"
    if eligibility == "ineligible":
        return "not_eligible"
    if score < scoring.review_at:
        return "archive"
    return "draft" if eligibility == "eligible" and score >= scoring.draft_at else "review"


class SearchConfig(Strict):
    target: Target
    internship_terms: list[str]
    role_families: dict[str, list[str]]
    description_phrases: list[str]
    locations: Locations
    internship_lists: list[InternshipList] = []
    scoring: Scoring = Scoring()


class CompanyConfig(Strict):
    name: str
    source: Literal["greenhouse", "lever", "ashby"]
    board_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")  # goes into a URL path
    enabled: bool = False


class Registry(Strict):
    companies: list[CompanyConfig]

    @model_validator(mode="after")
    def unique_boards(self):
        keys = [(c.source, c.board_id) for c in self.companies]
        if len(keys) != len(set(keys)):
            raise ValueError("the same board is listed twice in companies.yaml")
        return self


def load_search(path: Path = CONFIG_DIR / "search.yaml") -> SearchConfig:
    return SearchConfig.model_validate(yaml.safe_load(path.read_text()))


def load_companies(path: Path = CONFIG_DIR / "companies.yaml") -> list[CompanyConfig]:
    return Registry.model_validate(yaml.safe_load(path.read_text())).companies
