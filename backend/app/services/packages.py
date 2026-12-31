"""Build one application package in data/applications/<job_id>/."""

import json
from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.letter import write_letter
from app.models import Application, Document, Evaluation, Job
from app.services import documents
from app.services.profile import Profile
from app.settings import DATA_DIR, settings

KINDS = {"resume": "resume.pdf", "cover_letter": "cover_letter.pdf", "answers": "answers.json"}


def answers(profile: Profile) -> dict:
    """Prepare common answers. Sensitive questions always stay blank."""
    e = profile.eligibility
    return {
        "from_profile": {
            "authorized_to_work_in_us": e.us_work_authorized,
            "needs_sponsorship": e.needs_sponsorship,
            "willing_to_relocate": e.willing_to_relocate,
            "expected_graduation": str(profile.education.expected_graduation or "") or None,
        },
        "answer_yourself": {
            "citizenship_or_us_person_status": None,
            "gender": None,
            "race_or_ethnicity": None,
            "veteran_status": None,
            "disability_status": None,
        },
    }


def set_document(
    session: Session, application: Application, kind: str, version: str, **values
) -> None:
    row = session.scalars(
        select(Document).where(
            Document.application_id == application.id,
            Document.kind == kind,
            Document.profile_version == version,
        )
    ).one_or_none()
    if row is None:
        row = Document(application_id=application.id, kind=kind, profile_version=version)
        session.add(row)
    for name, value in values.items():
        setattr(row, name, value)
    session.flush()


def build(
    session: Session, application: Application, profile: Profile, root: Path = DATA_DIR
) -> list[str]:
    """Create the files and record them. Returns the blocking problems."""
    job = session.get_one(Job, application.job_id)
    evaluation = session.scalars(
        select(Evaluation).where(
            Evaluation.job_id == job.id,
            Evaluation.content_hash == job.content_hash,
            Evaluation.status == "done",
        )
    ).one_or_none()
    if evaluation is None:
        raise ValueError(f"job {job.id} has not been scored yet")
    result = evaluation.result
    evidence = [i for m in result["matched_skills"] for i in m["evidence_ids"]]

    for path, make in (
        (documents.RESUME_TEMPLATE, documents.make_resume_template),
        (documents.LETTER_TEMPLATE, documents.make_letter_template),
    ):
        if not path.exists():
            make(profile, path)

    letter, letter_problems, notes = write_letter(job, profile, result["matched_skills"])
    body = [p.text for p in letter.paragraphs]

    folder = root / "applications" / str(job.id)
    folder.mkdir(parents=True, exist_ok=True)
    resume, cover = folder / "resume.docx", folder / "cover_letter.docx"
    documents.fill_resume(profile, evidence, resume)
    today = date.today()
    documents.fill_letter(
        {"DATE": f"{today:%B} {today.day}, {today.year}", "EMPLOYER": job.employer, "TITLE": job.title},
        body,
        cover,
    )
    resume_pdf, cover_pdf = documents.to_pdf([resume, cover])

    contact = [v for v in (profile.name, profile.email, profile.phone) if v]
    facts = [f.text for f in profile.facts if f.kind in ("project", "skill", "education") and f.text]
    resume_problems = documents.check_pdf(resume_pdf, contact + facts)
    letter_problems = letter_problems + documents.check_pdf(cover_pdf, [*contact, job.employer, *body])

    used = list(dict.fromkeys(i for p in letter.paragraphs for i in p.evidence_ids))
    (folder / "answers.json").write_text(json.dumps(answers(profile), indent=2))
    (folder / "evaluation.json").write_text(
        json.dumps(
            {
                "job": {"title": job.title, "employer": job.employer, "url": job.job_url},
                "profile_version": profile.version,
                "evaluation": result,
                "letter": {"writer": settings.letter_writer, "duties": letter.duties, "paragraphs": [
                    {"text": p.text, "evidence_ids": p.evidence_ids} for p in letter.paragraphs]},
                "letter_problems": letter_problems,
                "check_by_eye": notes,
            },
            indent=2,
            ensure_ascii=False,
        )
    )

    def record(kind: str, problems: list[str], ids: list[str], extra: list[str] = []) -> None:
        set_document(
            session, application, kind, profile.version,
            status="blocked" if problems else "valid",
            path=str((folder / KINDS[kind]).relative_to(root)),
            evidence_ids=ids,
            problems=problems + [f"Check: {n}" for n in extra],
            created_at=func.now(),
        )

    record("resume", resume_problems, list(dict.fromkeys(evidence)))
    record("cover_letter", letter_problems, used, notes)
    record("answers", [], [])
    problems = resume_problems + letter_problems
    # Drafting takes about a minute. Keep any decision made in the dashboard meanwhile.
    session.refresh(application, ["status"], with_for_update=True)
    if application.status == "queued" and not problems:
        application.status = "draft_ready"
    return problems
