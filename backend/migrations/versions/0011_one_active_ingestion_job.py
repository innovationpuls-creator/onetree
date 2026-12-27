"""Allow one queued or running ingestion job per textbook and job type.

``upgrade`` first marks duplicate active jobs as failed; no row is deleted.
``downgrade`` drops the index and leaves those jobs failed.
"""

from alembic import op

from app.knowledge_base_schema import enforce_single_active_ingestion_job

revision = "0011_one_active_ingestion_job"
down_revision = "0010_textbook_section_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    enforce_single_active_ingestion_job(op.get_bind())


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_kb_ingestion_active_textbook_type")
