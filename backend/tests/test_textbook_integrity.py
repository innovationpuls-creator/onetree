from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlmodel import Session, create_engine, select

from app.api.knowledge_base import _delete_or_archive_textbook
from app.database import init_db
from app.models import (
    KnowledgeBaseIngestionJob,
    Textbook,
    TextbookUploadCleanup,
)
from app.services import textbook_upload_storage as storage
from app.services.knowledge_base_service import create_uploaded_textbook
from tests.fixtures.knowledge_base import enabled_source
from tests.postgres import postgresql_test_url


@pytest.fixture()
def engine(tmp_path: Path):
    engine = create_engine(postgresql_test_url(tmp_path, "textbook-integrity"))
    init_db(engine, seed_users=False)
    with Session(engine) as session:
        session.add(enabled_source())
        session.commit()
    yield engine
    engine.dispose()


def _upload(session: Session) -> Textbook:
    textbook, _ = create_uploaded_textbook(
        session,
        source_id="source-admitted",
        title="教材原文",
        language="zh",
        description="",
        tags=[],
        file_name="raw.pdf",
        file_bytes=b"upload",
    )
    return textbook


def test_upload_commit_failure_rolls_back_draft_and_job(engine, tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(root))

    failed = False

    def fail_after_file_install(session):
        nonlocal failed
        if not failed and any(
            isinstance(row, TextbookUploadCleanup) for row in session.deleted
        ):
            assert any(root.iterdir())
            failed = True
            raise RuntimeError("simulated database commit failure")

    with Session(engine) as session:
        event.listen(session, "before_commit", fail_after_file_install)
        with pytest.raises(RuntimeError, match="simulated database commit failure"):
            _upload(session)
    assert list(root.iterdir()) == []
    with Session(engine) as session:
        assert session.exec(select(Textbook)).first() is None
        assert session.exec(select(KnowledgeBaseIngestionJob)).first() is None
        assert session.exec(select(TextbookUploadCleanup)).first() is None


def test_delete_commit_failure_keeps_upload(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(tmp_path / "uploads"))
    with Session(engine) as session:
        textbook = _upload(session)
        textbook_id = textbook.textbook_id
        path = Path(textbook.download_url)

        def fail_commit(_session):
            raise RuntimeError("simulated database commit failure")

        event.listen(session, "before_commit", fail_commit)
        with pytest.raises(RuntimeError, match="simulated database commit failure"):
            _delete_or_archive_textbook(session, textbook_id)
    assert path.read_bytes() == b"upload"
    with Session(engine) as session:
        assert session.get(Textbook, textbook_id) is not None
        assert session.exec(select(TextbookUploadCleanup)).first() is None


def test_delete_owned_upload_retries_unlink_failure(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(tmp_path / "uploads"))
    with Session(engine) as session:
        textbook = _upload(session)
        other = _upload(session)
        path = Path(textbook.download_url)
        other_path = Path(other.download_url)
        textbook_id = textbook.textbook_id

        def fail_unlink(*_args):
            raise PermissionError("simulated unlink failure")

        with monkeypatch.context() as patch:
            patch.setattr(storage, "_unlink_regular_file", fail_unlink)
            _delete_or_archive_textbook(session, textbook_id)

        assert path.exists()
        assert session.get(Textbook, textbook_id) is None
        pending = session.get(TextbookUploadCleanup, str(path))
        assert pending is not None
        pending.available_at = datetime.now(timezone.utc)
        session.commit()
        storage.clean_pending_upload(session)
        assert not path.exists()
        assert other_path.read_bytes() == b"upload"
        assert session.get(TextbookUploadCleanup, str(path)) is None


def test_delete_keeps_other_references_and_never_follows_symlinks(
    engine, tmp_path, monkeypatch
):
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(tmp_path / "uploads"))
    with Session(engine) as session:
        textbook = _upload(session)
        path = Path(textbook.download_url)
        alias = tmp_path / "alias.pdf"
        alias.symlink_to(path)
        session.add(
            Textbook(
                textbook_id="other",
                source_id="source-admitted",
                title="引用同一文件",
                file_asset_url=str(alias),
            )
        )
        session.commit()
        _delete_or_archive_textbook(session, textbook.textbook_id)
        assert path.read_bytes() == b"upload"
        assert session.get(TextbookUploadCleanup, str(path)) is not None

        _delete_or_archive_textbook(session, "other")
        storage.clean_pending_upload(session, path)
        assert not path.exists()

        another = _upload(session)
        symlink = Path(another.download_url)
        outside = tmp_path / "outside.pdf"
        outside.write_bytes(b"outside")
        symlink.unlink()
        symlink.symlink_to(outside)
        _delete_or_archive_textbook(session, another.textbook_id)
        assert outside.read_bytes() == b"outside"
