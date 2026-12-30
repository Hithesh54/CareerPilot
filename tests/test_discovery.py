import httpx
import pytest
from sqlalchemy import func, select

from app.connectors.internship_lists import board_link
from app.models import DiscoveredJob, Evaluation, Job
from app.services.config import CompanyConfig, InternshipList, load_search
from app.workers.discovered import add, approve
from app.workers.scan import scan

RAW = "https://raw.githubusercontent.com/"
SEARCH = load_search().model_copy(
    update={
        "internship_lists": [
            InternshipList(name="one", url=RAW + "one", enabled=True),
            InternshipList(name="two", url=RAW + "two", year=2027, enabled=True),
        ]
    }
)
GH_JOB = {
    "id": 5,
    "title": "Security Intern",
    "location": {"name": "Seattle, WA"},
    "absolute_url": "https://boards.greenhouse.io/acme/jobs/5",
    "content": "Monitor alerts. " * 30,
}


def entry(entry_id, title="Security Intern", **extra):
    return {
        "id": entry_id,
        "title": title,
        "company_name": "Acme",
        "locations": ["Seattle, WA"],
        "url": f"https://careers.example.test/{entry_id}",
        "active": True,
        "is_visible": True,
        "date_posted": 1798000000,
    } | extra


def one(entry_id, terms=("Summer 2027",), **extra):
    return entry(entry_id, terms=list(terms), **extra)


def two(entry_id, season="Summer", **extra):
    return entry(entry_id, season=season, url=f"https://short.test/{entry_id}", **extra)


async def run(sessions, lists, registry=(), seen=None):
    def handle(request):
        if seen is not None:
            seen.append(request)
        path = request.url.path
        if request.url.host == "raw.githubusercontent.com":
            body = lists[path.strip("/")]
            if isinstance(body, int):
                return httpx.Response(body)
            if request.headers.get("If-None-Match") == '"v1"':
                return httpx.Response(304)
            return httpx.Response(200, json=body, headers={"ETag": '"v1"'})
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(200, json=GH_JOB if path.endswith("/5") else {"jobs": [GH_JOB]})
        raise AssertionError(f"unexpected request to {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        return await scan(sessions, list(registry), SEARCH, client)


def rows(sessions):
    with sessions() as s:
        return list(s.scalars(select(DiscoveredJob).order_by(DiscoveredJob.id)))


OTHER = "Accounting Intern"  # keeps a list from being empty


async def test_filters_by_title_and_term(sessions):
    result = await run(
        sessions,
        {
            "one": [
                one("a"),
                one("b", terms=["Fall 2027"]),
                one("c", terms=["N/A"], title="GRC Intern"),
                one("d", title="SoC Design Intern"),
                one("e", active=False),
                one("f", title=OTHER),
            ],
            "two": [two("g", season="Winter")],
        },
    )
    assert result.status == "ok"
    assert result.inserted == 0  # discoveries are not jobs yet
    first, second = rows(sessions)
    assert (first.entries, first.review_flags) == ({"one": "a"}, [])
    assert second.title == "GRC Intern"
    assert "Start date not confirmed as Summer 2027" in second.review_flags


async def test_same_role_on_both_lists_is_one_row(sessions):
    lists = {"one": [one("a"), one("b")], "two": [two("x"), two("y"), two("z", locations=["Austin, TX"])]}
    await run(sessions, lists)
    found = rows(sessions)
    # Two similar openings on one list stay separate, and so does another city.
    assert [r.entries for r in found] == [{"one": "a", "two": "x"}, {"one": "b", "two": "y"}, {"two": "z"}]
    assert found[0].url == "https://careers.example.test/a"


async def test_punctuation_does_not_split_a_role(sessions):
    lists = {
        "one": [one("a", title="Software Engineer Intern - Trust and Safety Engineering")],
        "two": [two("x", title="Software Engineer Intern, Trust and Safety-Engineering")],
    }
    await run(sessions, lists)
    assert len(rows(sessions)) == 1


async def test_short_links_are_never_opened(sessions):
    seen = []
    await run(sessions, {"one": [one("a", title=OTHER)], "two": [two("x")]}, seen=seen)
    assert {r.url.host for r in seen} == {"raw.githubusercontent.com"}


async def test_unchanged_list_uses_its_etag(sessions):
    lists = {"one": [one("a")], "two": [two("x", title=OTHER)]}
    await run(sessions, lists)
    second = await run(sessions, lists)
    assert second.boards["list/one"] == {"unchanged": True}
    assert len(rows(sessions)) == 1


async def test_failed_list_keeps_its_rows(sessions):
    await run(sessions, {"one": [one("a")], "two": [two("x", title=OTHER)]})
    result = await run(sessions, {"one": 404, "two": [two("x", title=OTHER)]})
    assert result.status == "partial"
    assert rows(sessions)[0].closed_at is None


async def test_description_comes_from_the_board(sessions):
    link = "https://job-boards.greenhouse.io/acme/jobs/5"
    await run(sessions, {"one": [one("a", url=link)], "two": [two("x", title=OTHER)]})
    row = rows(sessions)[0]
    assert (row.board_source, row.board_id, row.external_id) == ("greenhouse", "acme", "5")
    assert row.description.startswith("Monitor alerts")
    with sessions.begin() as s:
        approve(s, s.get_one(DiscoveredJob, row.id))
    # Adding the employer later must reuse the approved job.
    acme = CompanyConfig(name="Acme", source="greenhouse", board_id="acme", enabled=True)
    result = await run(sessions, {"one": 404, "two": 404}, [acme])
    assert result.inserted == 0
    with sessions() as s:
        assert s.scalars(select(Job)).one().company_id


async def test_role_already_supplied_by_a_board_is_linked(sessions):
    acme = CompanyConfig(name="Acme", source="greenhouse", board_id="acme", enabled=True)
    await run(sessions, {"one": [one("a", title=OTHER)], "two": [two("x")]}, [acme])
    assert rows(sessions)[0].status == "linked"


async def test_approval_needs_a_description(sessions):
    await run(sessions, {"one": [one("a", title=OTHER)], "two": [two("x")]})
    row_id = rows(sessions)[0].id
    with pytest.raises(ValueError, match="full job description"), sessions.begin() as s:
        approve(s, s.get_one(DiscoveredJob, row_id))
    with sessions.begin() as s:
        approve(s, s.get_one(DiscoveredJob, row_id), "Monitor alerts. " * 30, "https://acme.test/1")
    with pytest.raises(ValueError, match="already job"), sessions.begin() as s:
        approve(s, s.get_one(DiscoveredJob, row_id))
    with sessions() as s:
        assert s.scalars(select(Job)).one().job_url == "https://acme.test/1"
        assert s.scalar(select(func.count()).select_from(Evaluation)) == 1


def test_role_you_found_yourself_becomes_a_job(sessions):
    role = ("Acme", "GRC Intern", "Seattle, WA", "https://acme.test/9", "Support audits. " * 30)
    with sessions.begin() as s:
        job = add(s, SEARCH, *role)
        assert (job.role_families, job.location_tier) == (["grc"], "preferred")
        assert s.scalar(select(func.count()).select_from(Evaluation)) == 1
    with pytest.raises(ValueError, match="already a job"), sessions.begin() as s:
        add(s, SEARCH, *role)
    with pytest.raises(ValueError, match="does not match"), sessions.begin() as s:
        add(s, SEARCH, "Acme", "Chef", "Seattle, WA", "https://acme.test/10", "Cook food. " * 30)


def test_board_link_rejects_lookalikes():
    assert board_link("https://jobs.lever.co.evil.test/acme/1") is None
    assert board_link("https://boards.greenhouse.io/embed/job_app?token=1") is None
