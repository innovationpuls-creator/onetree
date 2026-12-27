"""Enforce ownership of knowledge-gap follows and notices and repair counts."""

from alembic import op
from sqlalchemy import inspect

from migrations.knowledge_gap_owners import (
    OWNER_FKS,
    ensure_knowledge_gap_owner_fks,
    recalculate_knowledge_gap_follow_counts,
)

revision = "0015_knowledge_gap_owners"
down_revision = "0014_model_config_owner_cascade"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    ensure_knowledge_gap_owner_fks(connection)
    recalculate_knowledge_gap_follow_counts(connection)


def downgrade() -> None:
    inspector = inspect(op.get_bind())
    for table, (name, _) in OWNER_FKS.items():
        if inspector.has_table(table) and any(
            fk["name"] == name for fk in inspector.get_foreign_keys(table)
        ):
            op.drop_constraint(name, table, type_="foreignkey")
