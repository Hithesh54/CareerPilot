"""Score pending jobs, then draft packages, in small batches.

Run from backend/:
  uv run python -m app.workers.process             one batch, as the schedule does
  uv run python -m app.workers.process --list      show scores
  uv run python -m app.workers.process --draft 2   draft a package for job 2
  uv run python -m app.workers.process --wait      one batch, after any other worker ends
"""

import argparse
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime

from sqlalchemy import exists, or_, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.agents.evaluate import evaluate
from app.agents.second_opinion import combine, second_opinion
from app.models import Application, Document, Evaluation, Job
from app.services import llm
from app.services.config import SearchConfig, load_search, recommend
from app.services.packages import KINDS, build, set_document
from app.services.profile import Profile, load_profile

log = logging.getLogger("careerpilot.process")

PROCESS_LOCK = 727002
MAX_EVALUATIONS = 20
MAX_DRAFTS = 2


def stay_awake() -> None:
    """Block idle sleep until this process ends. Sleep once stretched 90 seconds to 52 minutes."""
    subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])


def score_pending(sessions: sessionmaker[Session], profile: Profile, search: SearchConfig) -> int:
    with sessions.begin() as session:
        # Holding the lock means a row still marked running was interrupted.
        # A changed profile makes earlier scores out of date.
        session.execute(
            update(Evaluation)
            .where(
                or_(
                    Evaluation.status == "running",
                    (Evaluation.status.in_(("done", "failed")))
                    & (Evaluation.profile_version != profile.version),
                )
            )
            .values(status="pending")
        )
        ids = list(
            session.scalars(
                select(Evaluation.id)
                .join(Job, Job.id == Evaluation.job_id)
                .where(
                    Evaluation.status == "pending",
                    Evaluation.content_hash == Job.content_hash,
                    Job.closed_at.is_(None),
                    Job.matches_search,
                )
                .order_by(Evaluation.id)
                .limit(MAX_EVALUATIONS)
            )
        )
    for evaluation_id in ids:
        with sessions.begin() as session:
            row = session.get_one(Evaluation, evaluation_id)
            row.status = "running"
            job = session.get_one(Job, row.job_id)
        try:
            result = evaluate(job, profile, search)
            values = {
                "status": "done",
                "result": result,
                "score": result["score"],
                "eligibility": result["eligibility"],
                "error": None,
            }
        except Exception as exc:
            log.error("job %s could not be scored: %s", job.id, exc)
            values = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:500]}
        with sessions.begin() as session:
            row = session.get_one(Evaluation, evaluation_id)
            for name, value in values.items():
                setattr(row, name, value)
            row.model, row.profile_version = llm.EVAL_MODEL, profile.version
            row.finished_at = datetime.now(UTC)
            if values["status"] == "done":
                log.info("job %s: %s, %s", job.id, row.score, row.eligibility)
    return len(ids)


def add_opinions(sessions: sessionmaker[Session], profile: Profile, search: SearchConfig) -> int:
    """Have the large model double-check every job the rules did not reject."""
    with sessions() as session:
        rows = list(
            session.execute(
                select(Evaluation.id, Job)
                .join(Job, Job.id == Evaluation.job_id)
                .where(
                    Evaluation.status == "done",
                    Evaluation.content_hash == Job.content_hash,
                    Evaluation.profile_version == profile.version,
                    Evaluation.eligibility != "ineligible",
                    ~Evaluation.result.has_key("second_opinion"),
                    Job.closed_at.is_(None),
                )
                .order_by(Evaluation.id)
                .limit(MAX_EVALUATIONS)
            )
        )
    for evaluation_id, job in rows:
        try:
            conditions, error = second_opinion(job, profile), None
        except Exception as exc:
            conditions, error = [], f"The second eligibility check failed: {exc}"[:300]
            log.error("job %s: %s", job.id, error)
        with sessions.begin() as session:
            row = session.get_one(Evaluation, evaluation_id)
            result = combine(row.result, conditions)
            if error:
                result["warnings"] = [*result["warnings"], error]
                result["eligibility"] = "needs_review"
            row.result, row.eligibility = result, result["eligibility"]
            log.info("job %s second opinion: %s", job.id, row.eligibility)
            if recommend(row.eligibility, row.score, search.scoring) == "draft":
                queue_application(session, job.id)
    return len(rows)


def queue_application(session: Session, job_id: int) -> Application:
    application = session.scalars(
        select(Application).where(Application.job_id == job_id)
    ).one_or_none()
    if application is None:
        application = Application(job_id=job_id, status="queued")
        session.add(application)
        session.flush()
    return application


def draft_queued(sessions: sessionmaker[Session], profile: Profile, only: int | None = None) -> int:
    has_documents = exists().where(
        Document.application_id == Application.id,
        Document.profile_version == profile.version,
        Document.status != "pending",  # pending means someone asked for another try
    )
    query = select(Application.id).where(Application.status == "queued")
    # A blocked or failed package waits for a person instead of looping.
    query = query.where(Application.id == only) if only else query.where(~has_documents)
    with sessions() as session:
        ids = list(session.scalars(query.order_by(Application.id).limit(MAX_DRAFTS)))
    for application_id in ids:
        try:
            with sessions.begin() as session:
                application = session.get_one(Application, application_id)
                problems = build(session, application, profile)
                log.info(
                    "job %s package: %s", application.job_id, "blocked" if problems else "ready"
                )
                for problem in problems:
                    log.warning("  %s", problem)
        except Exception as exc:
            log.error("application %s could not be drafted: %s", application_id, exc)
            with sessions.begin() as session:
                application = session.get_one(Application, application_id)
                message = f"{type(exc).__name__}: {exc}"[:500]
                for kind in KINDS:
                    set_document(session, application, kind, profile.version,
                                 status="failed", problems=[message])
    return len(ids)


def process(
    sessions: sessionmaker[Session],
    profile: Profile,
    search: SearchConfig,
    draft_job: int | None = None,
    wait: bool = False,
) -> bool:
    """Run one batch. Returns False if another worker holds the lock and wait is off."""
    with sessions() as lock_session:
        if wait:
            lock_session.execute(text("SELECT pg_advisory_lock(:k)"), {"k": PROCESS_LOCK})
        elif not lock_session.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": PROCESS_LOCK}):
            log.info("another worker is processing, skipping")
            return False
        try:
            if score_pending(sessions, profile, search):
                # Free memory before the larger model loads.
                llm.unload(llm.EVAL_MODEL)
            used_large = add_opinions(sessions, profile, search)
            only = None
            if draft_job:
                with sessions.begin() as session:
                    application = queue_application(session, draft_job)
                    if application.status not in ("queued", "draft_ready"):
                        raise ValueError(f"job {draft_job} is already {application.status}")
                    application.status = "queued"
                    only = application.id
            if draft_queued(sessions, profile, only) or used_large:
                llm.unload(llm.DRAFT_MODEL)
        finally:
            lock_session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": PROCESS_LOCK})
    return True


def show(session: Session, search: SearchConfig) -> None:
    rows = session.execute(
        select(Job, Evaluation)
        .join(Evaluation, (Evaluation.job_id == Job.id) & (Evaluation.content_hash == Job.content_hash))
        .where(Evaluation.status == "done", Job.closed_at.is_(None))
        .order_by(Evaluation.score.desc())
    )
    for job, row in rows:
        action = recommend(row.eligibility, row.score, search.scoring).replace("_", " ")
        print(f"{job.id:>4}  {row.score:>5}  {action:<12}  {job.employer} | {job.title}")
        for check in row.result["checks"]:
            if check["result"] != "met":
                print(f"        {check['result']}: {check['requirement'][:140]}")
        for doubt in row.result.get("doubts", []):
            print(f"        27B says {doubt['result']}: {doubt['quote'][:120]} ({doubt['reason']})")
        if row.result["missing_skills"]:
            print(f"        not in profile: {', '.join(row.result['missing_skills'])}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="process")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--draft", type=int, metavar="JOB_ID")
    parser.add_argument("--wait", action="store_true")
    args = parser.parse_args()
    from app.db import SessionLocal

    search = load_search()
    if args.list:
        with SessionLocal() as session:
            return show(session, search)
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stay_awake()
    try:
        process(SessionLocal, load_profile(), search, args.draft, args.wait)
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
