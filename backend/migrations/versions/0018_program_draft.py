"""Separate draft course edits from the published snapshot."""

from alembic import op

revision = "0018_program_draft"
down_revision = "0017_user_auth_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE IF EXISTS cultivationprogram "
        "ADD COLUMN IF NOT EXISTS draft_courses JSONB"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE IF EXISTS cultivationprogram DROP COLUMN IF EXISTS draft_courses"
    )
