"""Repair historical custom-model links without discarding user configuration."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

CONSTRAINT = "fk_custom_model_provider"


def ensure_custom_model_provider(connection: Connection) -> None:
    inspector = inspect(connection)
    if not {"user_custom_model", "user_model_provider"} <= set(
        inspector.get_table_names()
    ):
        return
    operations = Operations(MigrationContext.configure(connection))
    for key in inspector.get_foreign_keys("user_custom_model"):
        if key["constrained_columns"] != ["user_uid", "provider_id"]:
            continue
        if (
            key["referred_table"] == "user_model_provider"
            and key["referred_columns"] == ["user_uid", "provider_id"]
            and key["options"].get("ondelete") == "CASCADE"
            and key["options"].get("initially") == "DEFERRED"
        ):
            return
        operations.drop_constraint(key["name"], "user_custom_model", type_="foreignkey")
    # Preserve orphan declarations under disabled, credential-free providers.
    connection.execute(
        text("""
        WITH orphans AS (
            UPDATE user_custom_model AS m SET enabled = false
            WHERE NOT EXISTS (SELECT FROM user_model_provider AS p
                WHERE (p.user_uid, p.provider_id) = (m.user_uid, m.provider_id))
            RETURNING user_uid, provider_id
        )
        INSERT INTO user_model_provider
            (id, user_uid, provider_id, display_name, is_builtin, protocol, base_url,
             auth_type, enabled, updated_at)
        SELECT replace(gen_random_uuid()::text, '-', ''), user_uid, provider_id,
               provider_id, false, '', '', 'api_key', false, now()
        FROM (SELECT DISTINCT user_uid, provider_id FROM orphans) AS missing
    """)
    )
    operations.create_foreign_key(
        CONSTRAINT,
        "user_custom_model",
        "user_model_provider",
        ["user_uid", "provider_id"],
        ["user_uid", "provider_id"],
        ondelete="CASCADE",
        deferrable=True,
        initially="DEFERRED",
    )
