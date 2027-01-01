"""Upgrade unversioned installations as well as Alembic databases."""

import os
import re
from pathlib import Path

from sqlalchemy import inspect, text


def normalize_identifiers(connection):
    from app.schemas import canonical_identifier

    if "identifier_display" not in {
        col["name"] for col in inspect(connection).get_columns("user")
    }:
        connection.execute(
            text('ALTER TABLE "user" ADD COLUMN identifier_display VARCHAR(128)')
        )
    rows = connection.execute(text('SELECT uid, identifier FROM "user"')).all()
    seen = set()
    changes = []
    for uid, old in rows:
        new = canonical_identifier(old)
        if new in seen:
            raise RuntimeError(
                "登录标识规范化后有重复，请先由管理员核对账号归属，未自动合并。"
            )
        seen.add(new)
        if new != old:
            changes.append({"uid": uid, "identifier": new})
    if changes:
        connection.execute(
            text(
                'UPDATE "user" SET identifier_display=identifier, '
                "identifier=:identifier WHERE uid=:uid"
            ),
            changes,
        )


_UPLOAD_NAME = re.compile(r"textbook-[0-9a-f]{32}-.+\.(?:pdf|docx)", re.I)


def _upload_reference(value: str | None, root: Path, downgrade: bool) -> str | None:
    if not value or "://" in value:
        return None
    name = Path(value).name
    if not _UPLOAD_NAME.fullmatch(name):
        return None
    absolute = str(root / name)
    if downgrade:
        return absolute if value == name else None
    return name if value == absolute else None


def migrate_upload_references(connection, *, downgrade=False):
    """Only convert this installation's managed filenames, never external links."""
    root = Path(
        os.getenv("KNOWLEDGE_BASE_UPLOAD_DIR")
        or ".codex-artifacts/knowledge-base-uploads"
    ).resolve()

    for column in ("download_url", "file_asset_url"):
        rows = connection.execute(
            text(
                f"SELECT textbook_id, {column} FROM textbook WHERE {column} IS NOT NULL"
            )
        )
        changes = []
        for book_id, old in rows:
            new = _upload_reference(old, root, downgrade)
            if new and Path(new).name.startswith(book_id + "-"):
                changes.append({"book": book_id, "old": old, "new": new})
        if changes:
            connection.execute(
                text(
                    f"UPDATE textbook SET {column}=:new "
                    f"WHERE textbook_id=:book AND {column}=:old"
                ),
                changes,
            )
    for (old,) in connection.execute(
        text("SELECT path FROM textbookuploadcleanup")
    ).all():
        new = _upload_reference(old, root, downgrade)
        if new:
            connection.execute(
                text("UPDATE textbookuploadcleanup SET path=:new WHERE path=:old"),
                {"old": old, "new": new},
            )


def ensure_vector(connection):
    # The optional extension belongs to the database, not a pytest schema.
    if connection.scalar(
        text("""SELECT current_schema()='public' AND
          EXISTS (SELECT FROM pg_available_extensions WHERE name='vector') AND
          NOT EXISTS (SELECT FROM pg_extension WHERE extname='vector') AND
          (SELECT rolsuper FROM pg_roles WHERE rolname=current_user)""")
    ):
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public"))


def upgrade_runtime_state(connection):
    from migrations.knowledge_gap_owners import ensure_knowledge_gap_owner_fks

    connection.execute(
        text("""
        CREATE TABLE IF NOT EXISTS chaptergenerationlease (
            user_uid varchar NOT NULL, course_id varchar(128) NOT NULL,
            chapter_id varchar NOT NULL, lease_id varchar NOT NULL,
            section_weaknesses jsonb NOT NULL, expires_at timestamp NOT NULL,
            PRIMARY KEY(user_uid,course_id,chapter_id),
            CONSTRAINT fk_generation_outline FOREIGN KEY(user_uid,course_id)
            REFERENCES usercourseknowledgeoutline(user_uid,course_id) ON DELETE CASCADE
        )
    """)
    )
    connection.execute(
        text("""
        CREATE TABLE IF NOT EXISTS textbookindexclaim (
            textbook_id varchar PRIMARY KEY
                REFERENCES textbook(textbook_id) ON DELETE CASCADE,
            owner varchar NOT NULL, expires_at timestamp NOT NULL
        )
    """)
    )
    normalize_identifiers(connection)
    migrate_upload_references(connection)
    ensure_knowledge_gap_owner_fks(connection)
    ensure_vector(connection)
