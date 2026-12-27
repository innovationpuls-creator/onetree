"""Add content_revision column for optimistic textbook outline updates."""

from alembic import op

from app.knowledge_base_schema import upgrade_textbook_content_revision

revision = "0012_textbook_content_revision"
down_revision = "0011_one_active_ingestion_job"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_textbook_content_revision(op.get_bind())


def downgrade() -> None:
    op.execute("ALTER TABLE IF EXISTS textbook DROP COLUMN IF EXISTS content_revision")
