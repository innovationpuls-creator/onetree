"""Foreign-key change shared by revision 0011 and unversioned schema upgrades."""

from typing import Literal

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

_TABLES = (
    "user_model_provider",
    "user_custom_model",
    "user_model_preferences",
    "user_model_usage_log",
)


def set_model_config_owner_delete_action(
    connection: Connection, ondelete: Literal["CASCADE", "NO ACTION"]
) -> None:
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    if "user" not in tables:
        # Partial recovery schemas can have model tables without the owner table.
        return

    operations = Operations(MigrationContext.configure(connection))
    for table in _TABLES:
        if table not in tables:
            continue
        owner_fks = [
            fk
            for fk in inspector.get_foreign_keys(table)
            if fk["constrained_columns"] == ["user_uid"]
            and fk["referred_table"] == "user"
            and fk["referred_schema"] in (None, inspector.default_schema_name)
            and fk["referred_columns"] == ["uid"]
        ]
        if len(owner_fks) == 1:
            current_action = owner_fks[0]["options"].get("ondelete", "NO ACTION")
            if current_action == ondelete:
                continue
        for fk in owner_fks:
            operations.drop_constraint(fk["name"], table, type_="foreignkey")
        operations.create_foreign_key(
            f"{table}_user_uid_fkey",
            table,
            "user",
            ["user_uid"],
            ["uid"],
            ondelete=ondelete,
        )
