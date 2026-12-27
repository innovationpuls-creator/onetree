"""Track the source section of quiz weaknesses."""

from alembic import op

revision = "0016_weakness_section_source"
down_revision = "0015_knowledge_gap_owners"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE IF EXISTS chapterweakness "
        "ADD COLUMN IF NOT EXISTS source_section_id VARCHAR(128)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE IF EXISTS chapterweakness DROP COLUMN IF EXISTS source_section_id"
    )
