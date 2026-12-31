import pytest
from sqlalchemy import select

from app.automation.local_form import TEST_SOURCE, Blocked, LocalForm, submit
from app.models import Application, Job, SubmissionAttempt

ANSWERS = {"name": "Alex Example", "email": "alex@example.test"}


@pytest.fixture
def ready(sessions, tmp_path):
    with sessions.begin() as s:
        for source in (TEST_SOURCE, "lever"):
            job = Job(source=source, board_id="b", external_id="1", title="Intern", employer="Acme",
                      location="", description="d", job_url="u", apply_url="u", role_families=[],
                      location_tier="other", review_flags=[], content_hash="h", raw={})
            s.add(job)
            s.flush()
            s.add(Application(job_id=job.id, status="reviewed"))
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 synthetic")
    return sessions, resume


def state(sessions):
    with sessions() as s:
        attempts = s.scalars(select(SubmissionAttempt).order_by(SubmissionAttempt.id)).all()
        return s.get_one(Application, 1), attempts


def test_receipt_marks_it_submitted_once(ready):
    sessions, resume = ready
    with LocalForm() as form:
        assert submit(sessions, 1, form, ANSWERS, resume) == "confirmed"
        with pytest.raises(Blocked, match="already sent"):
            submit(sessions, 1, form, ANSWERS, resume)
        assert form.received == 1
    application, _ = state(sessions)
    assert (application.status, application.confirmation) == ("submitted", "TEST-0001")


def test_timeout_after_submit_waits_for_you(ready):
    sessions, resume = ready
    with LocalForm(silent=True) as form:
        assert submit(sessions, 1, form, ANSWERS, resume, timeout=1.5) == "confirmation_pending"
        with pytest.raises(Blocked, match="already sent"):
            submit(sessions, 1, form, ANSWERS, resume)
        assert form.received == 1  # never sent twice
    assert state(sessions)[0].status == "confirmation_pending"


def test_unanswered_question_stops_before_sending(ready):
    sessions, resume = ready
    with LocalForm(extra_required=True) as form:
        assert submit(sessions, 1, form, ANSWERS, resume) == "failed"
        assert form.received == 0
    application, attempts = state(sessions)
    assert application.status == "reviewed" and "availability" in attempts[0].error


@pytest.mark.parametrize("url", ["https://jobs.lever.co/acme/1/apply", "http://127.0.0.1:1/", "http://localhost:3000/"])
def test_real_destinations_are_blocked(ready, url):
    sessions, resume = ready
    with LocalForm() as form, pytest.raises(Blocked, match="local test form"):
        submit(sessions, 1, form, ANSWERS, resume, url=url)
    assert state(sessions)[1] == []


def test_real_jobs_are_blocked(ready):
    sessions, resume = ready
    with LocalForm() as form, pytest.raises(Blocked, match="local test job"):
        submit(sessions, 2, form, ANSWERS, resume)
