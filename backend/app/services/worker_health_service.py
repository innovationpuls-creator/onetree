from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session

from app.models import WorkerHeartbeat

WORKER_HEARTBEAT_NAME = "knowledge-base-ingestion"
WORKER_HEARTBEAT_MAX_AGE = timedelta(minutes=2)


def record_worker_heartbeat(
    session: Session,
    worker_id: str,
    observed_at: datetime,
) -> WorkerHeartbeat:
    observed_utc = _as_utc_naive(observed_at)
    # Deep health needs any live worker. Container health must only count the
    # current process, even if a second worker just published its own heartbeat.
    names = [WORKER_HEARTBEAT_NAME]
    if worker_id.startswith("worker-"):
        names.append(worker_id)
    statement = insert(WorkerHeartbeat).values(
        [
            {
                "worker_name": name,
                "worker_id": worker_id,
                "last_heartbeat_at": observed_utc,
            }
            for name in names
        ]
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["worker_name"],
            set_={"worker_id": worker_id, "last_heartbeat_at": observed_utc},
        )
    )
    session.execute(
        delete(WorkerHeartbeat)
        .where(
            WorkerHeartbeat.worker_name.like("worker-%"),
            WorkerHeartbeat.last_heartbeat_at < observed_utc - WORKER_HEARTBEAT_MAX_AGE,
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    heartbeat = session.get(
        WorkerHeartbeat, WORKER_HEARTBEAT_NAME, populate_existing=True
    )
    assert heartbeat is not None
    return heartbeat


def instance_is_healthy(session: Session, worker_id: str, now: datetime) -> bool:
    if not worker_id.startswith("worker-"):
        return False
    heartbeat = session.get(WorkerHeartbeat, worker_id, populate_existing=True)
    return bool(
        heartbeat
        and heartbeat.worker_id == worker_id
        and is_worker_heartbeat_fresh(heartbeat, now)
    )


def is_worker_heartbeat_fresh(
    heartbeat: WorkerHeartbeat | None,
    observed_at: datetime,
) -> bool:
    if heartbeat is None:
        return False
    heartbeat_at = _as_utc(heartbeat.last_heartbeat_at)
    return (
        heartbeat_at <= _as_utc(observed_at) <= heartbeat_at + WORKER_HEARTBEAT_MAX_AGE
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _as_utc_naive(value: datetime) -> datetime:
    return _as_utc(value).replace(tzinfo=None)
