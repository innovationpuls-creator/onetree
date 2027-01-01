"""Ownership repair for knowledge-gap follows and notices."""

import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.engine.reflection import Inspector

logger = logging.getLogger(__name__)

OWNER_FKS = {
    "knowledgegapfollow": ("fk_knowledgegapfollow_user_uid", "NO ACTION"),
    "knowledgegapnotice": ("fk_knowledgegapnotice_user_uid", "CASCADE"),
}


def ensure_knowledge_gap_owner_fks(
    connection: Connection, inspector: Inspector | None = None
) -> bool:
    inspector = inspector or inspect(connection)
    if not inspector.has_table("user"):
        return False
    repairs = {}
    for table, (name, action) in OWNER_FKS.items():
        if not inspector.has_table(table):
            continue
        keys = [
            key
            for key in inspector.get_foreign_keys(table)
            if key["constrained_columns"] == ["user_uid"]
            and key["referred_table"] == "user"
            and key["referred_columns"] == ["uid"]
        ]
        if (
            len(keys) != 1
            or keys[0]["name"] != name
            or keys[0].get("options", {}).get("ondelete", "NO ACTION") != action
        ):
            repairs[table] = keys
    if not repairs:
        return False

    connection.execute(
        text(f'LOCK TABLE "user", {", ".join(repairs)} IN SHARE ROW EXCLUSIVE MODE')
    )
    for table, keys in repairs.items():
        name, delete_action = OWNER_FKS[table]
        for key in keys:
            constraint = connection.dialect.identifier_preparer.quote(key["name"])
            connection.exec_driver_sql(
                f"ALTER TABLE {table} DROP CONSTRAINT {constraint}"
            )
        result = connection.execute(
            text(
                f"DELETE FROM {table} AS child WHERE NOT EXISTS "
                '(SELECT 1 FROM "user" AS owner WHERE owner.uid = child.user_uid)'
            )
        )
        deleted = result.rowcount or 0
        if deleted:
            logger.warning(
                "knowledge_gap_orphan_cleanup table=%s deleted=%d", table, deleted
            )
        connection.execute(
            text(
                f"ALTER TABLE {table} ADD CONSTRAINT {name} "
                'FOREIGN KEY (user_uid) REFERENCES "user" (uid) '
                f"ON DELETE {delete_action}"
            )
        )
    return True


def recalculate_knowledge_gap_follow_counts(
    connection: Connection, inspector: Inspector | None = None
) -> None:
    inspector = inspector or inspect(connection)
    if not inspector.has_table("knowledgegap") or not inspector.has_table(
        "knowledgegapfollow"
    ):
        return

    gap_columns = {column["name"] for column in inspector.get_columns("knowledgegap")}
    follow_columns = {
        column["name"] for column in inspector.get_columns("knowledgegapfollow")
    }
    if (
        "follow_count" not in gap_columns
        or not {"gap_id", "follow_id"} <= follow_columns
    ):
        return

    # Take the count snapshot after any in-flight follow inserts or deletes finish.
    connection.execute(
        text("LOCK TABLE knowledgegapfollow IN SHARE ROW EXCLUSIVE MODE")
    )
    connection.execute(
        text(
            """
            WITH counts AS (
                SELECT gaps.gap_id, count(follows.follow_id) AS follow_count
                FROM knowledgegap AS gaps
                LEFT JOIN knowledgegapfollow AS follows ON follows.gap_id = gaps.gap_id
                GROUP BY gaps.gap_id
            )
            UPDATE knowledgegap AS gaps SET follow_count = counts.follow_count
            FROM counts
            WHERE gaps.gap_id = counts.gap_id
              AND gaps.follow_count IS DISTINCT FROM counts.follow_count
            """
        )
    )
