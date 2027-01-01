"""Storage and retryable cleanup of files owned by textbook uploads."""

from __future__ import annotations

import logging
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlmodel import Session, select

from app.models import Textbook, TextbookUploadCleanup

logger = logging.getLogger(__name__)
_RETRY_DELAY = timedelta(minutes=5)
_UPLOAD_NAME = re.compile(r"textbook-[0-9a-f]{32}-.+\.(?:pdf|docx)", re.IGNORECASE)


def upload_root() -> Path:
    return Path(
        os.getenv("KNOWLEDGE_BASE_UPLOAD_DIR")
        or ".codex-artifacts/knowledge-base-uploads"
    ).resolve()


def lock_upload_storage(session: Session) -> None:
    # Serialize adding references with checking references and unlinking. The lock
    # is scoped to this database transaction, including across worker processes.
    session.execute(text("SELECT pg_advisory_xact_lock(48359, 19)"))


def _local_path(value: str) -> Path | None:
    if not value or "://" in value or "\x00" in value:
        return None
    if _UPLOAD_NAME.fullmatch(value) and Path(value).name == value:
        return upload_root() / value
    return Path(value)


def ingestion_source(textbook: Textbook) -> str:
    """Resolve only the owned, single-component key of an uploaded book."""
    value = textbook.download_url
    path = _local_path(value)
    if path is None or not _UPLOAD_NAME.fullmatch(path.name):
        return value
    if (
        not path.name.startswith(f"{textbook.textbook_id}-")
        or path.parent != upload_root()
        or path.is_symlink()
    ):
        raise ValueError("教材上传文件不属于当前教材或目录。")
    return str(path)


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def owned_upload_paths(textbook: Textbook) -> set[Path]:
    root = upload_root()
    owned = set()
    for value in (textbook.download_url, textbook.file_asset_url):
        path = _local_path(value)
        if (
            path is not None
            and path.name.startswith(f"{textbook.textbook_id}-")
            and _UPLOAD_NAME.fullmatch(path.name)
            and _resolved(path.parent) == root
        ):
            # Resolve the directory only. A symlink at the filename never gives
            # the textbook ownership of its target.
            owned.add(root / path.name)
    return owned


def lock_and_validate_upload_references(session: Session, textbook: Textbook) -> None:
    # Resolve references only after taking the same lock that cleanup uses.
    lock_upload_storage(session)
    root = upload_root()
    for value in (textbook.download_url, textbook.file_asset_url):
        raw = _local_path(value)
        if raw is None:
            continue
        resolved = _resolved(raw)
        if resolved is not None and resolved.parent == root:
            if _UPLOAD_NAME.fullmatch(resolved.name) and not resolved.is_file():
                raise ValueError("教材引用的上传文件不存在。")
        elif _UPLOAD_NAME.fullmatch(raw.name) and _resolved(raw.parent) == root:
            raise ValueError("教材引用的上传文件必须位于教材上传目录内。")


def register_pending_upload(session: Session, path: Path) -> None:
    session.add(
        TextbookUploadCleanup(
            path=path.name, available_at=datetime.now(timezone.utc) + _RETRY_DELAY
        )
    )
    session.commit()


def install_upload(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f".uploading-{path.name}")
    with staged.open("xb") as file:
        file.write(content)
    staged.replace(path)


def enqueue_deleted_uploads(session: Session, textbook: Textbook) -> set[Path]:
    paths = owned_upload_paths(textbook)
    for path in paths:
        session.merge(
            TextbookUploadCleanup(
                path=path.name, available_at=datetime.now(timezone.utc)
            )
        )
    return paths


def clean_pending_upload(session: Session, path: Path | None = None) -> None:
    """Try a specific cleanup immediately, or take one due item from the queue."""
    try:
        _clean_pending_upload(session, path)
    except Exception:
        session.rollback()
        logger.exception("textbook_upload_cleanup_failed")


def _clean_pending_upload(session: Session, path: Path | None) -> None:
    now = datetime.now(timezone.utc)
    statement = select(TextbookUploadCleanup).order_by(
        TextbookUploadCleanup.available_at, TextbookUploadCleanup.path
    )
    if path is None:
        statement = statement.where(TextbookUploadCleanup.available_at <= now)
        if session.exec(statement.limit(1)).first() is None:
            session.rollback()
            return
    else:
        keys = [str(path)]
        if path.parent == upload_root():
            keys.append(path.name)
        statement = statement.where(TextbookUploadCleanup.path.in_(keys))

    lock_upload_storage(session)
    pending = session.exec(
        statement.limit(1).execution_options(populate_existing=True)
    ).first()
    if pending is None:
        session.rollback()
        return

    try:
        candidate = _local_path(pending.path)
        cleaned = candidate is not None and _remove_unreferenced_upload(
            session, candidate
        )
    except OSError:
        cleaned = False
        logger.exception("textbook_upload_unlink_failed")
    if cleaned:
        session.delete(pending)
    else:
        pending.available_at = now + _RETRY_DELAY
    session.commit()


def _remove_unreferenced_upload(session: Session, path: Path) -> bool:
    root = upload_root()
    if path.parent != root or not _UPLOAD_NAME.fullmatch(path.name):
        logger.warning("textbook_upload_cleanup_outside_managed_storage")
        return False

    references = session.exec(select(Textbook.download_url, Textbook.file_asset_url))
    for row in references:
        for value in row:
            reference = _local_path(value)
            if reference is not None and _resolved(reference) == path:
                return False
    try:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return True
    try:
        _unlink_regular_file(directory, path.name)
        _unlink_regular_file(directory, f".uploading-{path.name}")
    finally:
        os.close(directory)
    return True


def _unlink_regular_file(directory: int, filename: str) -> None:
    try:
        metadata = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISREG(metadata.st_mode):
            os.unlink(filename, dir_fd=directory)
    except FileNotFoundError:
        pass
