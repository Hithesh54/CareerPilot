import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api import routes
from app.main import app
from app.models import Application, DiscoveredJob, Document, Evaluation, Job, SubmissionAttempt
from app.services.profile import Profile

PROFILE = Profile.model_validate(
    {
        "name": "Alex Example", "email": "alex@example.test", "phone": "555-0100",
        "sources": [{"id": "cv", "description": "synthetic"}],
        "facts": [{"id": "secret-id", "kind": "project", "title": "Vault", "text": "TLS", "source_id": "cv"}],
    }
)
RESULT = {
    "parts": {"technical": 0.5, "experience": 1.0, "education": 1.0, "interest": 1.0, "location": 1.0, "pay": None},
    "checks": [{"basis": "eligibility.needs_sponsorship", "result": "met", "requirement": "* No sponsorship"}],
    "matched_skills": [{"skill": "TLS", "evidence_ids": ["secret-id"]}],
    "missing_skills": ["Go"], "warnings": [], "explanation": "Matches 1 of 2 skills.",
    "unresolved_requirements": ["Must be 21 or older"],
}
KINDS = {"resume": "resume.pdf", "cover_letter": "cover_letter.pdf", "answers": "answers.json"}


@pytest.fixture
def started(sessions, monkeypatch, tmp_path):
    """Point the API at the test database and count worker starts."""
    calls = []
    monkeypatch.setattr(routes, "SessionLocal", sessions)
    monkeypatch.setattr(routes, "models_available", lambda: {"8B": True})
    app.dependency_overrides = {
        routes.worker: lambda: lambda: calls.append(1),
        routes.profile_now: lambda: PROFILE,
        routes.data_root: lambda: tmp_path,
    }
    yield calls
    app.dependency_overrides = {}


@pytest.fixture
def client(started):
    return TestClient(app, base_url="http://127.0.0.1:8000", headers={"X-CareerPilot": "1"})


def add_job(sessions, number=1, score=85.0, eligibility="eligible", status=None, root=None, doc="valid", **values):
    with sessions.begin() as s:
        fields = {"title": "Security Intern", "employer": "Acme", "location": "Seattle, WA",
                  "location_tier": "preferred", "role_families": ["soc"], "job_url": "https://acme.test/1"}
        job = Job(source="lever", board_id="acme", external_id=str(number), description="d", apply_url="u",
                  review_flags=[], content_hash="h", raw={"secret": "raw"}, **(fields | values))
        s.add(job)
        s.flush()
        if score is not None:
            s.add(Evaluation(job_id=job.id, content_hash="h", status="done", score=score,
                             eligibility=eligibility, result=RESULT, profile_version=PROFILE.version))
        if status:
            application = Application(job_id=job.id, status=status)
            s.add(application)
            s.flush()
            folder = root / "applications" / str(job.id)
            folder.mkdir(parents=True)
            for name in ("resume.pdf", "resume.docx", "cover_letter.pdf"):
                (folder / name).write_bytes(b"file")
            (folder / "evaluation.json").write_text(json.dumps(
                {"letter": {"paragraphs": [{"text": "Two words", "evidence_ids": ["secret-id"]}]}, "check_by_eye": ["Look"]}))
            for kind, name in KINDS.items():
                s.add(Document(application_id=application.id, kind=kind, profile_version=PROFILE.version,
                               status=doc, path=f"applications/{job.id}/{name}"))
        return job.id


def test_only_the_dashboard_may_change_records(client, sessions):
    add_job(sessions)
    assert client.post("/jobs/1/generate", headers={"X-CareerPilot": ""}).status_code == 403
    assert client.get("/jobs", headers={"Host": "evil.test"}).status_code == 400
    assert "access-control-allow-origin" not in client.get("/jobs", headers={"Origin": "https://evil.test"}).headers
    assert client.get("/openapi.json").status_code == 404


def test_health(client):
    reply = client.get("/health").json()
    assert (reply["database"], reply["dryRun"], reply["lastScanAt"]) == (True, True, None)


def test_list_filters_sorting_and_pages(client, sessions):
    add_job(sessions, 1, 60)
    add_job(sessions, 2, 90, title="GRC Intern", role_families=["grc"], employer="Beta")
    add_job(sessions, 3, None, location_tier="other")
    add_job(sessions, 4, 95, "ineligible")

    def ids(query=""):
        return [j["id"] for j in client.get(f"/jobs?{query}").json()["items"]]

    assert ids() == [4, 2, 1, 3]
    assert ids("view=review") == [2]
    assert ids("family=grc") == ids("search=beta grc") == [2]
    assert ids("tier=other") == [3]
    assert ids("page=2&pageSize=3") == [3]
    assert client.get("/jobs?pageSize=1000").status_code == 422
    kinds = {j["id"]: j["recommendation"] for j in client.get("/jobs").json()["items"]}
    assert kinds == {1: "archive", 2: "draft", 3: "unscored", 4: "not_eligible"}


def test_detail_hides_private_values(client, sessions, tmp_path):
    add_job(sessions, status="draft_ready", root=tmp_path, job_url="javascript:alert(1)")
    reply = client.get("/jobs/1")
    body = reply.json()
    assert body["matchedSkills"] == [{"skill": "TLS", "evidence": ["Vault"]}]
    assert body["checks"][0] == {"requirement": "No sponsorship", "result": "met", "note": "Needs sponsorship"}
    assert body["checks"][1]["requirement"] == "Must be 21 or older"
    assert body["package"]["letter"] == ["Two words"] and body["package"]["wordCount"] == 2
    assert body["jobUrl"] is None
    for private in ("secret-id", "alex@example.test", "Alex Example", str(tmp_path), "raw"):
        assert private not in reply.text
    assert client.get("/applications/1").json() == body
    assert client.get("/jobs/99").status_code == client.get("/applications/99").status_code == 404


def test_metrics_count_each_state(client, sessions, tmp_path):
    add_job(sessions, 1, status="draft_ready", root=tmp_path)
    add_job(sessions, 2, 50)
    reply = client.get("/metrics").json()
    assert (reply["total"], reply["toReview"], reply["packagesReady"], reply["averageScore"]) == (2, 1, 1, 67.5)
    assert sum(b["count"] for b in reply["scoreBands"]) == 2


def test_generating_twice_queues_one_package(client, sessions, started):
    add_job(sessions)
    for _ in range(2):
        reply = client.post("/jobs/1/generate")
        assert (reply.status_code, reply.json()["packageState"]) == (202, "queued")
    with sessions() as s:
        assert len(s.scalars(select(Application)).all()) == 1


def test_finished_package_is_not_written_again(client, sessions, started, tmp_path):
    add_job(sessions, status="reviewed", root=tmp_path)
    assert client.post("/jobs/1/generate").json()["status"] == "reviewed"
    assert started == []


def test_blocked_package_can_be_tried_again(client, sessions, started, tmp_path):
    add_job(sessions, status="queued", root=tmp_path, doc="blocked")
    assert client.get("/jobs/1").json()["packageState"] == "blocked"
    assert client.post("/jobs/1/generate").json()["packageState"] == "queued"
    assert started == [1]


@pytest.mark.parametrize(("values", "status"), [({"score": None}, None), ({"eligibility": "ineligible"}, None), ({}, "submitted")])
def test_generation_is_refused(client, sessions, started, tmp_path, values, status):
    add_job(sessions, **values)
    if status:
        with sessions.begin() as s:
            s.add(Application(job_id=1, status="confirmation_pending"))
    assert client.post("/jobs/1/generate").status_code == 409
    assert started == []


def change(client, status, **more):
    return client.patch("/applications/1", json={"status": status, **more})


def test_review_steps(client, sessions, tmp_path):
    add_job(sessions, status="draft_ready", root=tmp_path)
    assert change(client, "submitted", confirmation="Receipt 123").status_code == 409  # not reviewed yet
    assert change(client, "reviewed").json()["status"] == "reviewed"
    assert change(client, "submitted").status_code == 422
    assert change(client, "submitted", confirmation="   ").status_code == 422
    sent = change(client, "submitted", confirmation="Receipt 123").json()
    assert (sent["status"], sent["confirmation"]) == ("submitted", "Receipt 123") and sent["submittedAt"]
    assert change(client, "reviewed").status_code == 409  # final
    assert client.get("/jobs?view=review").json()["total"] == 0
    assert change(client, "sent").status_code == change(client, "reviewed", extra=1).status_code == 422


def test_blocked_package_cannot_be_reviewed(client, sessions, tmp_path):
    add_job(sessions, status="queued", root=tmp_path, doc="blocked")
    assert change(client, "reviewed").status_code == 409
    assert change(client, "rejected").status_code == 200
    assert change(client, "draft_ready").status_code == 409


def test_pending_confirmation_is_settled_by_you(client, sessions, tmp_path):
    add_job(sessions, status="confirmation_pending", root=tmp_path)
    with sessions.begin() as s:
        s.add(SubmissionAttempt(application_id=1, destination="x", status="confirmation_pending"))
    assert client.get("/jobs?view=review").json()["total"] == 1
    assert change(client, "reviewed").status_code == 200
    with sessions() as s:
        assert s.scalars(select(SubmissionAttempt)).one().status == "failed"


def test_downloads_stay_inside_the_job_folder(client, sessions, tmp_path):
    add_job(sessions, status="draft_ready", root=tmp_path)
    url = "/applications/1/documents/"
    assert client.get(url + "resume").content == b"file"
    assert "attachment" in client.get(url + "resume?format=docx").headers["content-disposition"]
    assert client.get(url + "cover_letter?format=docx").status_code == 404  # no such file
    assert client.get(url + "answers").status_code == client.get(url + "resume?format=json").status_code == 422
    (tmp_path / "private.pdf").write_bytes(b"private")
    for path in ("private.pdf", "applications/1/../../private.pdf", str(tmp_path / "private.pdf")):
        with sessions.begin() as s:
            s.scalars(select(Document).where(Document.kind == "resume")).one().path = path
        assert client.get(url + "resume").status_code == 404


def add_discovered(sessions, **values):
    with sessions.begin() as s:
        fields = {"title": "SOC Intern", "employer": "Acme", "location": "Seattle, WA", "url": "https://acme.test/2",
                  "entries": {"one": "a"}, "role_families": ["soc"], "location_tier": "preferred", "review_flags": []}
        s.add(DiscoveredJob(**(fields | values)))


def test_discovered_roles_can_be_sorted_through(client, sessions, started):
    add_discovered(sessions)
    add_discovered(sessions, title="GRC 100% Intern", role_families=["grc"], location_tier="other", description="x" * 300)

    def total(query=""):
        return client.get(f"/discovered?{query}").json()["total"]

    assert [total(), total("tier=preferred"), total("family=grc"), total("ready=true"), total("search=100%25")] == [2, 1, 1, 1, 1]
    assert client.post("/discovered/1/dismiss").status_code == 204
    assert total() == 1
    assert client.post("/discovered/1/restore").status_code == 204
    short = client.post("/discovered/1/approve", json={"description": "short"})
    assert short.status_code == 422 and "Paste" in short.json()["detail"]
    assert started == []
    assert client.post("/discovered/1/approve", json={"description": "Watch alerts. " * 30}).json() == {"jobId": 1}
    assert started == [1] and total() == 1
    assert client.post("/discovered/1/dismiss").status_code == 409
    with sessions() as s:
        assert s.scalars(select(Evaluation)).one().status == "pending"
