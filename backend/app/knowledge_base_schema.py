"""Schema changes shared by an Alembic migration and the local schema upgrades."""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

_ACTIVE_JOB_INDEX = "uq_kb_ingestion_active_textbook_type"
_DUPLICATE_JOB_MESSAGE = "该教材已有进行中的整理任务，此重复任务已结束。"


def enforce_single_active_ingestion_job(connection: Connection) -> None:
    """Allow one queued or running ingestion job per textbook and job type.

    Duplicates that already exist are marked failed, never deleted, so a client
    polling one still sees it end. The job that stays is chosen in this order: a
    running job whose lease is live, then a queued job, then a running job whose
    lease has expired or is missing. The oldest wins within each group.

    Safe to run again. Revision 0011 calls this, so change the behaviour in a
    new revision rather than here.
    """
    inspector = inspect(connection)
    if not inspector.has_table("knowledgebaseingestionjob"):
        return
    indexes = inspector.get_indexes("knowledgebaseingestionjob")
    if any(index["name"] == _ACTIVE_JOB_INDEX for index in indexes):
        return
    columns = {c["name"] for c in inspector.get_columns("knowledgebaseingestionjob")}
    if "lease_expires_at" not in columns:
        # A local schema older than job leases cannot run ingestion jobs at all.
        return

    # Also blocks row locks, so a live worker cannot deadlock with the update.
    # Plain reads continue.
    connection.execute(text("LOCK TABLE knowledgebaseingestionjob IN EXCLUSIVE MODE"))
    connection.execute(
        text(
            """
            WITH ranked AS (
                SELECT job_id, row_number() OVER (
                    PARTITION BY textbook_id, job_type
                    ORDER BY
                        CASE
                            WHEN status = 'running'
                                AND lease_expires_at > timezone('UTC', now()) THEN 0
                            WHEN status = 'queued' THEN 1
                            ELSE 2
                        END,
                        created_at,
                        job_id
                ) AS duplicate_rank
                FROM knowledgebaseingestionjob
                WHERE status IN ('queued', 'running')
            )
            UPDATE knowledgebaseingestionjob AS job
            SET status = 'failed',
                error_message = :message,
                lease_expires_at = NULL,
                finished_at = timezone('UTC', now()),
                updated_at = timezone('UTC', now())
            FROM ranked
            WHERE job.job_id = ranked.job_id AND ranked.duplicate_rank > 1
            """
        ),
        {"message": _DUPLICATE_JOB_MESSAGE},
    )
    connection.execute(
        text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_ACTIVE_JOB_INDEX} "
            "ON knowledgebaseingestionjob (textbook_id, job_type) "
            "WHERE status IN ('queued', 'running')"
        )
    )


def upgrade_textbook_content_revision(connection: Connection) -> None:
    """Add content_revision to textbook for optimistic outline locking."""
    connection.execute(
        text(
            "ALTER TABLE IF EXISTS textbook "
            "ADD COLUMN IF NOT EXISTS content_revision INTEGER NOT NULL DEFAULT 0"
        )
    )


def create_textbook_upload_cleanup_table(connection: Connection) -> None:
    """Create the retry queue table for deleted or failed textbook uploads."""
    inspector = inspect(connection)
    if inspector.has_table("textbookuploadcleanup"):
        return
    connection.execute(
        text(
            "CREATE TABLE IF NOT EXISTS textbookuploadcleanup ("
            "path VARCHAR(1024) PRIMARY KEY, "
            "available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL"
            ")"
        )
    )
