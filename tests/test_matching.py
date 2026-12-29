import pytest
from pydantic import ValidationError

from app.connectors.base import Posting
from app.services.config import load_search
from app.services.matching import match
from app.services.profile import Profile

SEARCH = load_search()


def posting(title, description="", location="Seattle, WA", **extra):
    return Posting("1", title, location, description, "u", "u", {}, **extra)


@pytest.mark.parametrize(
    "title",
    [
        "Security Engineer Intern, Fall 2027",
        "Security Engineer Intern (Summer 2026)",
        "International Security Manager",
        "Internal Audit and Security Lead",
        "Social Media Intern",
    ],
)
def test_rejected_titles(title):
    assert match(posting(title), SEARCH) is None


def test_missing_date_goes_to_review():
    assert "Start date not confirmed as Summer 2027" in match(
        posting("Security Intern"), SEARCH
    ).review_flags


def test_generic_internship_needs_security_in_the_description():
    assert match(posting("Software Engineer Intern", "Build web pages"), SEARCH) is None
    found = match(posting("Software Engineer Intern", "Work on threat detection"), SEARCH)
    assert "Security appears only in the description" in found.review_flags


def test_distant_location_is_flagged_not_dropped():
    found = match(posting("Security Intern", location="Austin, TX"), SEARCH)
    assert found.location_tier == "other"


def test_profile_rejects_facts_without_a_known_source():
    fact = {"id": "f1", "kind": "project", "text": "Built a thing", "source_id": "nope"}
    with pytest.raises(ValidationError, match="unknown source"):
        Profile.model_validate({"facts": [fact]})
