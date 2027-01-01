"""Persist generation and indexing ownership and normalize login identities."""

from alembic import op

from migrations.runtime_state import migrate_upload_references, upgrade_runtime_state

revision = "0020_runtime_state"
down_revision = "0019_model_provider_fk"
branch_labels = None
depends_on = None


def upgrade():
    upgrade_runtime_state(op.get_bind())


def downgrade():
    migrate_upload_references(op.get_bind(), downgrade=True)
    op.execute(
        'UPDATE "user" SET identifier=identifier_display '
        "WHERE identifier_display IS NOT NULL"
    )
    op.drop_column("user", "identifier_display")
    op.drop_table("textbookindexclaim")
    op.drop_table("chaptergenerationlease")
