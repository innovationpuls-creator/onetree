from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import event
from sqlmodel import Session, create_engine, select

from app.api.knowledge_base import _delete_or_archive_textbook
from app.database import init_db
from app.models import (
    KnowledgeBaseIngestionJob,
    KnowledgeGap,
    KnowledgeGapFollow,
    Textbook,
    TextbookUploadCleanup,
    User,
)
from app.services import textbook_upload_storage as storage
from app.services.knowledge_base_service import (
    create_or_update_knowledge_gap,
    create_uploaded_textbook,
    follow_knowledge_gap,
)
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
        path = storage.upload_root() / textbook.download_url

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
        path = storage.upload_root() / textbook.download_url
        other_path = storage.upload_root() / other.download_url
        textbook_id = textbook.textbook_id

        def fail_unlink(*_args):
            raise PermissionError("simulated unlink failure")

        with monkeypatch.context() as patch:
            patch.setattr(storage, "_unlink_regular_file", fail_unlink)
            _delete_or_archive_textbook(session, textbook_id)

        assert path.exists()
        assert session.get(Textbook, textbook_id) is None
        pending = session.get(TextbookUploadCleanup, path.name)
        assert pending is not None
        moved = tmp_path / "snapshot-copy"
        storage.upload_root().rename(moved)
        monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(moved))
        path = moved / path.name
        other_path = moved / other_path.name
        assert path.is_file()
        pending.available_at = datetime.now(timezone.utc)
        session.commit()
        storage.clean_pending_upload(session)
        assert not path.exists()
        assert other_path.read_bytes() == b"upload"
        assert session.get(TextbookUploadCleanup, path.name) is None


def test_delete_keeps_other_references_and_never_follows_symlinks(
    engine, tmp_path, monkeypatch
):
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(tmp_path / "uploads"))
    with Session(engine) as session:
        textbook = _upload(session)
        path = storage.upload_root() / textbook.download_url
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
        assert session.get(TextbookUploadCleanup, path.name) is not None

        _delete_or_archive_textbook(session, "other")
        storage.clean_pending_upload(session, path)
        assert not path.exists()

        another = _upload(session)
        symlink = storage.upload_root() / another.download_url
        outside = tmp_path / "outside.pdf"
        outside.write_bytes(b"outside")
        symlink.unlink()
        symlink.symlink_to(outside)
        _delete_or_archive_textbook(session, another.textbook_id)
        assert outside.read_bytes() == b"outside"


@pytest.mark.parametrize("followers", [("one", "two"), ("same", "same")])
def test_concurrent_follow_count_matches_actual_inserts(engine, followers):
    with Session(engine) as session:
        session.add(KnowledgeGap(gap_id="gap", normalized_topic="矩阵"))
        for uid in dict.fromkeys(followers):
            session.add(User(uid=uid, username=uid, identifier=uid))
        session.commit()

    # Both requests must start before either obtains the gap lock.
    lock_gate = Barrier(2)

    def follow(uid: str):
        with Session(engine) as session:
            lock_gate.wait(timeout=5)
            return follow_knowledge_gap(session, "gap", uid).follow_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(follow, uid) for uid in followers]
        ids = {future.result(timeout=10) for future in pending}

    with Session(engine) as session:
        gap = session.get(KnowledgeGap, "gap")
        assert gap is not None
        assert gap.follow_count == len(set(followers)) == len(ids)
        assert {
            row.follow_id for row in session.exec(select(KnowledgeGapFollow))
        } == ids


def test_concurrent_create_or_update_knowledge_gap_keeps_exact_trigger_count(engine):
    def trigger(summary: str):
        with Session(engine) as session:
            return create_or_update_knowledge_gap(
                session, "并发主题", student_goal_summary=summary
            ).gap_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(trigger, s) for s in ("目标A", "目标B")]
        ids = {future.result(timeout=10) for future in pending}

    assert len(ids) == 1
    with Session(engine) as session:
        gap = session.get(KnowledgeGap, next(iter(ids)))
        assert gap is not None
        assert gap.trigger_count == 2
        assert set(gap.student_goal_summaries) == {"目标A", "目标B"}


def test_migrate_upload_keys_only_for_owned_paths(engine, tmp_path, monkeypatch):
    from migrations.runtime_state import migrate_upload_references

    old = tmp_path / "before"
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(old))
    with Session(engine) as session:
        textbook = _upload(session)
        name = textbook.download_url
        book_id = textbook.textbook_id
        textbook.download_url = str(old / name)
        textbook.file_asset_url = str(tmp_path / "unrelated" / name)
        session.add(
            TextbookUploadCleanup(
                path=str(old / name), available_at=datetime.now(timezone.utc)
            )
        )
        session.commit()
    with engine.begin() as db:
        migrate_upload_references(db)
    new = tmp_path / "after"
    old.rename(new)
    monkeypatch.setenv("KNOWLEDGE_BASE_UPLOAD_DIR", str(new))
    with Session(engine) as session:
        book = session.get(Textbook, book_id)
        assert book.download_url == name
        assert book.file_asset_url == str(tmp_path / "unrelated" / name)
        assert session.get(TextbookUploadCleanup, name)
        assert Path(storage.ingestion_source(book)).read_bytes() == b"upload"
    with engine.begin() as db:
        migrate_upload_references(db, downgrade=True)
    with Session(engine) as session:
        assert session.get(Textbook, book_id).download_url == str(new / name)
        assert session.get(TextbookUploadCleanup, str(new / name))
