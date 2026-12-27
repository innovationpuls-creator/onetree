"""Create textbookuploadcleanup table for retryable upload file deletion."""

from alembic import op

from app.knowledge_base_schema import create_textbook_upload_cleanup_table

revision = "0013_textbook_upload_cleanup"
down_revision = "0012_textbook_content_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_textbook_upload_cleanup_table(op.get_bind())


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS textbookuploadcleanup")
