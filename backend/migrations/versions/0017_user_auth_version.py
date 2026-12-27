"""Revoke old tokens when a password changes."""

from alembic import op

revision = "0017_user_auth_version"
down_revision = "0016_weakness_section_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        'ALTER TABLE IF EXISTS "user" ADD COLUMN IF NOT EXISTS auth_version INTEGER '
        "NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute('ALTER TABLE IF EXISTS "user" DROP COLUMN auth_version')
