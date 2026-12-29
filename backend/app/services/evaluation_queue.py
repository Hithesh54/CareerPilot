from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Evaluation, Job


def queue_evaluation(session: Session, job: Job) -> None:
    session.execute(
        update(Evaluation)
        .where(
            Evaluation.job_id == job.id,
            Evaluation.content_hash != job.content_hash,
            Evaluation.status == "pending",
        )
        .values(status="superseded")
    )
    # A listing can change back to an earlier version that was never evaluated.
    session.execute(
        insert(Evaluation)
        .values(job_id=job.id, content_hash=job.content_hash)
        .on_conflict_do_update(
            index_elements=["job_id", "content_hash"],
            set_={"status": "pending"},
            where=Evaluation.status == "superseded",
        )
    )
