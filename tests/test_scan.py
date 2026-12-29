import copy

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.connectors import base
from app.models import AlertItem, Application, Company, Evaluation, Job, ScanRun, SubmissionAttempt
from app.services.config import CompanyConfig, load_companies, load_search
from app.workers.scan import SCAN_LOCK, scan

SEARCH = load_search().model_copy(update={"internship_lists": []})
REGISTRY = [
    CompanyConfig(name="Acme", source="greenhouse", board_id="acme", enabled=True),
    CompanyConfig(name="Birch", source="lever", board_id="birch", enabled=True),
    CompanyConfig(name="Cedar", source="ashby", board_id="cedar", enabled=True),
]


def feeds():
    return {
        "boards-api.greenhouse.io": {
            "jobs": [
                {
                    "id": 1,
                    "title": "Security Engineer Intern (Summer 2027)",
                    "location": {"name": "Hybrid"},
                    "offices": [{"name": "HQ", "location": "Seattle, WA"}],
                    "absolute_url": "https://example.test/gh/1",
                    "content": "&lt;p&gt;Review &lt;b&gt;TLS&lt;/b&gt; settings&lt;/p&gt;",
                    "updated_at": "2026-12-01T10:00:00-05:00",
                    "requisition_id": "R1",
                },
                {
                    "id": 2,
                    "title": "Senior Security Engineer",
                    "location": {"name": "Seattle"},
                    "absolute_url": "https://example.test/gh/2",
                    "content": "",
                },
            ]
        },
        "api.lever.co": [
            {
                "id": f"lv-{n}",
                "text": "SOC Analyst Intern" if n == 104 else "Account Executive",
                "categories": {"location": "Remote", "commitment": "Full-time"},
                "descriptionPlain": "About the team",
                "lists": [{"text": "Requirements", "content": "<li>Enrolled in a degree</li>"}],
                "hostedUrl": f"https://example.test/lv/{n}",
                "applyUrl": f"https://example.test/lv/{n}/apply",
            }
            for n in range(105)
        ],
        "api.ashbyhq.com": {
            "jobs": [
                {
                    "title": "GRC Intern",
                    "location": "Bellevue",
                    "employmentType": "Intern",
                    "descriptionPlain": "Support audits in Summer 2027",
                    "jobUrl": "https://example.test/ab/1",
                    "applyUrl": "https://example.test/ab/1/apply",
                }
            ]
        },
    }


def client_for(data, overrides=None):
    def handle(request):
        host = request.url.host
        if overrides and host in overrides:
            return overrides[host](request)
        body = data[host]
        if host == "api.lever.co":
            skip, limit = int(request.url.params["skip"]), int(request.url.params["limit"])
            body = body[skip : skip + limit]
        return httpx.Response(200, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.fixture
def waits(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(base.asyncio, "sleep", fake_sleep)
    return recorded


async def run(sessions, data, overrides=None, registry=REGISTRY):
    async with client_for(data, overrides) as client:
        return await scan(sessions, registry, SEARCH, client)


def job(session, external_id):
    return session.scalars(select(Job).where(Job.external_id == external_id)).one()


async def test_identical_replay_inserts_nothing(sessions):
    first = await run(sessions, feeds())
    second = await run(sessions, feeds())
    assert (first.status, first.inserted) == ("ok", 3)
    assert (second.inserted, second.updated, second.closed) == (0, 0, 0)
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 3
        assert s.scalar(select(func.count()).select_from(Evaluation)) == 3


async def test_field_mapping(sessions):
    await run(sessions, feeds())
    with sessions() as s:
        greenhouse = job(s, "1")
        assert greenhouse.description == "Review TLS settings"
        assert greenhouse.location == "Hybrid; Seattle, WA"
        assert (greenhouse.location_tier, greenhouse.review_flags) == ("preferred", [])
        lever = job(s, "lv-104")  # second page
        assert "Enrolled in a degree" in lever.description
        assert lever.location_tier == "remote"
        ashby = job(s, "https://example.test/ab/1")  # no ID in the feed
        assert (ashby.role_families, ashby.review_flags) == (["grc"], [])


async def test_one_failed_board_does_not_stop_the_others(sessions, waits):
    down = {"api.lever.co": lambda r: httpx.Response(503)}
    result = await run(sessions, feeds(), down)
    assert (result.status, result.inserted) == ("partial", 2)
    assert "HTTP 503" in result.boards["lever/birch"]["error"]
    with sessions() as s:
        birch = s.scalars(select(Company).where(Company.name == "Birch")).one()
        assert birch.last_success_at is None and birch.last_error


async def test_failed_or_empty_feed_closes_nothing(sessions):
    await run(sessions, feeds())
    data = feeds()
    data["api.ashbyhq.com"] = {"jobs": []}
    result = await run(sessions, data, {"api.lever.co": lambda r: httpx.Response(404)})
    assert result.closed == 0


async def test_malformed_feed_is_a_board_failure(sessions):
    data = feeds()
    data["api.ashbyhq.com"] = {"unexpected": True}
    result = await run(sessions, data)
    assert (result.status, result.inserted) == ("partial", 2)


async def test_retry_after_is_honored(sessions, waits):
    calls = []

    def throttled(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=feeds()["api.ashbyhq.com"])

    result = await run(sessions, feeds(), {"api.ashbyhq.com": throttled})
    assert result.status == "ok"
    assert waits == [7.0]


async def test_long_retry_after_is_left_to_the_next_scan(sessions, waits):
    busy = {"api.ashbyhq.com": lambda r: httpx.Response(429, headers={"Retry-After": "3600"})}
    result = await run(sessions, feeds(), busy)
    assert result.status == "partial"
    assert waits == []


async def test_changed_listing_is_requeued_and_keeps_its_application(sessions):
    await run(sessions, feeds())
    with sessions.begin() as s:
        first_seen = job(s, "1").first_seen_at
        s.add(Application(job_id=job(s, "1").id, status="reviewed", notes="keep me"))
    data = feeds()
    data["boards-api.greenhouse.io"]["jobs"][0]["content"] = "New duties"
    result = await run(sessions, data)
    assert (result.inserted, result.updated) == (0, 1)
    with sessions() as s:
        changed = job(s, "1")
        assert (changed.description, changed.first_seen_at) == ("New duties", first_seen)
        assert s.scalars(select(Application)).one().notes == "keep me"
        rows = s.scalars(select(Evaluation).where(Evaluation.job_id == changed.id)).all()
        assert sorted(r.status for r in rows) == ["pending", "superseded"]
    await run(sessions, feeds())  # changed back
    with sessions() as s:
        current = job(s, "1")
        pending = s.scalars(
            select(Evaluation).where(
                Evaluation.job_id == current.id, Evaluation.status == "pending"
            )
        ).one()
        assert pending.content_hash == current.content_hash


async def test_timestamp_only_change_is_ignored(sessions):
    await run(sessions, feeds())
    data = feeds()
    data["boards-api.greenhouse.io"]["jobs"][0]["updated_at"] = "2026-12-20T10:00:00-05:00"
    assert (await run(sessions, data)).updated == 0


async def test_removed_listing_closes_and_can_reopen(sessions):
    await run(sessions, feeds())
    data = feeds()
    data["boards-api.greenhouse.io"]["jobs"].pop(0)
    assert (await run(sessions, data)).closed == 1
    with sessions() as s:
        assert job(s, "1").closed_at
    await run(sessions, feeds())
    with sessions() as s:
        assert job(s, "1").closed_at is None


async def test_same_role_on_a_second_board_is_flagged(sessions):
    data = feeds()
    twin = copy.deepcopy(data["api.ashbyhq.com"]["jobs"][0])
    twin |= {"title": "Security Engineer Intern (Summer 2027)", "location": "Seattle, WA"}
    data["api.ashbyhq.com"]["jobs"] = [twin]
    registry = [
        REGISTRY[0],
        CompanyConfig(name="Acme", source="ashby", board_id="acme2", enabled=True),
    ]
    await run(sessions, data, registry=registry)
    with sessions() as s:
        assert job(s, twin["jobUrl"]).possible_duplicate_of == job(s, "1").id


async def test_overlapping_scan_is_skipped(sessions):
    with sessions() as other:
        other.execute(text("SELECT pg_advisory_lock(:k)"), {"k": SCAN_LOCK})
        assert await run(sessions, feeds()) is None
        other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SCAN_LOCK})
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(ScanRun)) == 0


async def test_database_blocks_repeat_applications(sessions):
    await run(sessions, feeds())
    with sessions.begin() as s:
        job_id = job(s, "1").id
        application = Application(job_id=job_id)
        s.add(application)
        s.flush()
        application_id = application.id
        s.add(
            SubmissionAttempt(
                application_id=application_id,
                destination="http://127.0.0.1",
                status="confirmation_pending",
            )
        )
    blocked = [
        Application(job_id=job_id),
        SubmissionAttempt(application_id=application_id, destination="http://127.0.0.1"),
    ]
    for row in blocked:
        with pytest.raises(IntegrityError), sessions.begin() as s:
            s.add(row)
    with pytest.raises(IntegrityError), sessions.begin() as s:
        s.get_one(Application, application_id).status = "submitted"


async def test_alert_email_goes_to_its_own_queue(sessions):
    from email.message import EmailMessage

    from app.workers.import_alert import import_alert

    await run(sessions, feeds())
    message = EmailMessage()
    message["Date"] = "Tue, 29 Dec 2026 09:00:00 -0800"
    message.set_content("plain")
    message.add_alternative(
        """<table>
        <tr><td><a href="https://www.linkedin.com/comm/jobs/view/123456?trk=x">Security Intern</a>
          <p>Acme · Seattle, WA</p></td></tr>
        <tr><td><a href="https://www.linkedin.com/comm/jobs/view/777">Acme Tools Intern</a>
          <p>Unlisted Co · Remote</p></td></tr>
        <tr><td><a href="https://linkedin.com.evil.test/jobs/view/9">Fake</a></td></tr>
        </table>""",
        subtype="html",
    )
    with sessions.begin() as s:
        assert import_alert(s, message) == (2, 2)
        assert import_alert(s, message) == (2, 0)
    with sessions() as s:
        known, unknown = s.scalars(select(AlertItem).order_by(AlertItem.id)).all()
        assert s.get_one(Company, known.company_id).name == "Acme"
        assert known.url == "https://www.linkedin.com/jobs/view/123456/"
        assert unknown.company_id is None
        assert s.scalar(select(func.count()).select_from(Job)) == 3


def test_project_registry_is_valid():
    assert {c.source for c in load_companies() if c.enabled} == {"greenhouse", "lever", "ashby"}
