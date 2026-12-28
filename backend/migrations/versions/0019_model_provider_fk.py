"""Repair owner cascades and bind custom models to the owning provider."""

from alembic import op

from migrations.custom_model_provider import CONSTRAINT, ensure_custom_model_provider
from migrations.model_config_owner_fks import set_model_config_owner_delete_action

revision = "0019_model_provider_fk"
down_revision = "0018_program_draft"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    set_model_config_owner_delete_action(connection, "CASCADE")
    ensure_custom_model_provider(connection)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE IF EXISTS user_custom_model "
        f"DROP CONSTRAINT IF EXISTS {CONSTRAINT}"
    )
