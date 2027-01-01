"""Build a private SQL plan from a verified, isolated copy of the dump."""

import json
import os
import re
from pathlib import Path

import psycopg2

from app.models import SQLModel

# A rollback runs with the old application's metadata. Keep later dependencies
# here too, so restoring a pre-migration dump drops the new child tables.
LATER_TABLES = {
    "chaptergenerationlease", "textbookindexclaim", "textbookuploadcleanup",
    "user_model_provider", "user_custom_model", "user_model_preferences",
    "user_model_usage_log", "textbooksectionindex", "textbookindexstate",
}
UPLOAD_NAME = re.compile(r"textbook-[0-9a-f]{32}-.+\.(?:pdf|docx)", re.I)


def prepare(cur, staging, target, first_import):
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    tables = {name for (name,) in cur.fetchall()}
    managed = set(SQLModel.metadata.tables) | LATER_TABLES | {"alembic_version"}
    drop = ", ".join(f'public."{name}"' for name in sorted(managed))
    (staging / "reset.sql").write_text(f"DROP TABLE IF EXISTS {drop};\n")
    commands = []
    # Snapshots taken before 0020 are still loaded by the old application
    # during rollback. Its reader requires an absolute path in the new root.
    def upload_reference(name):
        return name if "chaptergenerationlease" in tables else str(target / name)


    def update(statement, args):
        commands.append(cur.mogrify(statement, args).decode("utf-8") + ";\n")

    cur.execute("SELECT textbook_id, download_url, file_asset_url FROM public.textbook")
    for book_id, download, asset in cur.fetchall():
        for column, value in (("download_url", download), ("file_asset_url", asset)):
            if not value or "://" in value:
                continue
            name = Path(value).name
            if not UPLOAD_NAME.fullmatch(name):
                continue
            if (
                not name.startswith(book_id + "-")
                or not (staging / "uploads" / name).is_file()
            ):
                raise ValueError("missing upload")
            if target:
                update(
                    f"UPDATE public.textbook SET {column}=%s WHERE textbook_id=%s",
                    (upload_reference(name), book_id),
                )
    if "textbookuploadcleanup" in tables and target:
        cur.execute("SELECT path FROM public.textbookuploadcleanup")
        for (value,) in cur.fetchall():
            name = Path(value).name
            if "://" not in value and UPLOAD_NAME.fullmatch(name):
                update(
                    "UPDATE public.textbookuploadcleanup SET path=%s WHERE path=%s",
                    (upload_reference(name), value),
                )

    if first_import:
        update(
            'UPDATE public."user" SET is_active=false WHERE uid=%s AND identifier=%s AND role=%s',
            ("00000000-0000-0000-0000-000000000001", "demo@mutiagent.local", "student"),
        )
    if "user_model_provider" in tables:
        from app.core.crypto import DEV_ENCRYPTION_KEY, SecretCipher, SecretDecryptError
        target_cipher = SecretCipher(
            os.getenv("MODEL_SECRET_ENCRYPTION_KEY") or DEV_ENCRYPTION_KEY
        )
        source_cipher = SecretCipher(
            os.getenv("ONETREE_SOURCE_MODEL_KEY") or DEV_ENCRYPTION_KEY
        )
        cur.execute(
            "SELECT id, secret_encrypted, headers_encrypted, oauth_refresh_encrypted "
            "FROM public.user_model_provider"
        )
        for row in cur.fetchall():
            for desc, encrypted in zip(cur.description[1:], row[1:]):
                if not encrypted:
                    continue
                try:
                    target_cipher.decrypt(encrypted)
                except SecretDecryptError:
                    if not first_import or not os.getenv("MODEL_SECRET_ENCRYPTION_KEY"):
                        raise
                    fresh = target_cipher.encrypt(source_cipher.decrypt(encrypted))
                    update(
                        f"UPDATE public.user_model_provider SET {desc.name}=%s WHERE id=%s",
                        (fresh, row[0]),
                    )
    (staging / "post.sql").write_text("".join(commands), encoding="utf-8")


if __name__ == "__main__":
    path = os.getenv("RESTORE_UPLOADS")
    with (
        psycopg2.connect(service="onetree_validation") as connection,
        connection.cursor() as cursor,
    ):
        prepare(
            cursor,
            Path(os.environ["RESTORE_STAGING"]),
            Path(path) if path else None,
            os.getenv("RESTORE_FIRST_IMPORT") == "1",
        )
    print(json.dumps(True))
