"""Delete personal model data when its owning account is deleted."""

from alembic import op

from migrations.model_config_owner_fks import set_model_config_owner_delete_action

revision = "0014_model_config_owner_cascade"
down_revision = "0013_textbook_upload_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    set_model_config_owner_delete_action(op.get_bind(), "CASCADE")


def downgrade() -> None:
    set_model_config_owner_delete_action(op.get_bind(), "NO ACTION")
