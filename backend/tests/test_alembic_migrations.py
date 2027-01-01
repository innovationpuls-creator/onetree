from __future__ import annotations

from argparse import Namespace
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.core.config import load_settings
from app.main import create_app
from app.models import User
from tests.personal_model_fixtures import personal_model_rows
from tests.postgres import postgresql_test_url

_MODEL_CONFIG_TABLES = (
    "user_model_provider",
    "user_custom_model",
    "user_model_preferences",
    "user_model_usage_log",
)


def _assert_model_config_owner_delete_action(engine: Engine, action: str) -> None:
    inspector = inspect(engine)
    for table in _MODEL_CONFIG_TABLES:
        (fk,) = [
            key
            for key in inspector.get_foreign_keys(table)
            if key["constrained_columns"] == ["user_uid"]
        ]
        assert fk["constrained_columns"] == ["user_uid"]
        assert fk["referred_table"] == "user"
        assert fk["referred_columns"] == ["uid"]
        assert fk["options"].get("ondelete", "NO ACTION") == action


def _seed_legacy_model_config(engine: Engine) -> None:
    with engine.begin() as connection:
        for table in _MODEL_CONFIG_TABLES:
            connection.execute(
                text(
                    f"ALTER TABLE {table} DROP CONSTRAINT {table}_user_uid_fkey, "
                    f"ADD CONSTRAINT legacy_{table}_owner "
                    'FOREIGN KEY (user_uid) REFERENCES "user" (uid)'
                )
            )
    with Session(engine) as session:
        session.add(User(uid="existing", username="existing", identifier="existing"))
        session.flush()
        session.add_all(personal_model_rows("existing"))
        session.commit()
    _assert_model_config_owner_delete_action(engine, "NO ACTION")


def _model_config_snapshot(engine: Engine):
    with engine.connect() as connection:
        return [
            connection.execute(text(f"SELECT * FROM {table}")).one()
            for table in _MODEL_CONFIG_TABLES
        ]


def _production_settings(database_url: str):
    return load_settings(
        {
            "APP_ENV": "production",
            "DATABASE_URL": database_url,
            "JWT_SECRET": "alembic-production-jwt-secret",
            "INTERNAL_API_TOKEN": "test-production-internal-token",
            "AI_GATEWAY_URL": "http://ai-gateway:8100",
            "MODEL_SECRET_ENCRYPTION_KEY": "test-production-model-secret-key",
            "ALLOWED_ORIGINS": "https://onetree.chat",
        }
    )


def test_empty_schema_upgrades_to_alembic_head(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-empty")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    table_names = set(inspect(engine).get_table_names())
    assert table_names == set(SQLModel.metadata.tables) | {"alembic_version"}
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version"))
        assert revision.scalar_one() == "0020_runtime_state"
        column = connection.execute(
            text(
                "SELECT is_nullable, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'conversationsession' "
                "AND column_name = 'session_state'"
            )
        ).one()
    assert column[0] == "NO"
    assert "'{}'" in column[1]


def test_alembic_prefers_database_url_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-environment")
    config = Config("alembic.ini", cmd_opts=Namespace())
    config.set_main_option(
        "sqlalchemy.url",
        "postgresql://invalid:invalid@127.0.0.1:1/invalid",
    )
    monkeypatch.setenv("DATABASE_URL", database_url)

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version"))
        assert revision.scalar_one() == "0020_runtime_state"


def test_programmatic_alembic_config_precedes_database_url_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-programmatic")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://invalid:invalid@127.0.0.1:1/invalid",
    )

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version"))
        assert revision.scalar_one() == "0020_runtime_state"


def test_ingestion_job_lease_migration_preserves_existing_job(
    tmp_path: Path,
) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-ingestion-lease")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "0001_production_baseline")

    engine = create_engine(database_url)
    lease_columns = (
        "attempt_count",
        "max_attempts",
        "available_at",
        "lease_expires_at",
        "worker_id",
        "request_id",
        "updated_at",
    )
    with engine.begin() as connection:
        for column_name in lease_columns:
            connection.execute(
                text(
                    f'ALTER TABLE knowledgebaseingestionjob DROP COLUMN "{column_name}"'
                )
            )
        connection.execute(
            text(
                "INSERT INTO knowledgebaseingestionjob "
                "(job_id, textbook_id, job_type, status, error_message, created_at) "
                "VALUES ('existing-job', 'existing-textbook', 'agent_organize', "
                "'queued', '', CURRENT_TIMESTAMP)"
            )
        )

    command.upgrade(config, "head")

    with engine.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT attempt_count, max_attempts, available_at, updated_at "
                "FROM knowledgebaseingestionjob WHERE job_id = 'existing-job'"
            )
        ).one()
    assert stored.attempt_count == 0
    assert stored.max_attempts == 3
    assert stored.available_at is not None
    assert stored.updated_at is not None


def test_head_upgrade_repairs_missing_ingestion_job_lease_columns(
    tmp_path: Path,
) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-repair-ingestion-lease")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "0002_ingestion_job_leases")

    engine = create_engine(database_url)
    lease_columns = {
        "attempt_count",
        "max_attempts",
        "available_at",
        "lease_expires_at",
        "worker_id",
        "request_id",
        "updated_at",
    }
    with engine.begin() as connection:
        for column_name in lease_columns:
            connection.execute(
                text(
                    f'ALTER TABLE knowledgebaseingestionjob DROP COLUMN "{column_name}"'
                )
            )

    command.upgrade(config, "head")

    actual_columns = {
        column["name"]
        for column in inspect(engine).get_columns("knowledgebaseingestionjob")
    }
    assert lease_columns <= actual_columns


def test_worker_heartbeat_migration_upgrades_previous_head(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config

    database_url = postgresql_test_url(tmp_path, "alembic-worker-heartbeat")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "0003_repair_ingestion_job_leases")

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE workerheartbeat"))
    assert "workerheartbeat" not in inspect(engine).get_table_names()

    command.upgrade(config, "head")

    columns = {
        column["name"] for column in inspect(engine).get_columns("workerheartbeat")
    }
    assert columns == {"worker_name", "worker_id", "last_heartbeat_at"}


def test_baseline_unversioned_schema_upgrades_through_ingestion_migration(
    tmp_path: Path,
) -> None:
    from app.migration_state import inspect_schema_state, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-baseline-worker"))
    SQLModel.metadata.create_all(engine)
    lease_columns = (
        "attempt_count",
        "max_attempts",
        "available_at",
        "lease_expires_at",
        "worker_id",
        "request_id",
        "updated_at",
    )
    with engine.begin() as connection:
        for column_name in lease_columns:
            connection.execute(
                text(
                    f'ALTER TABLE knowledgebaseingestionjob DROP COLUMN "{column_name}"'
                )
            )
        connection.execute(
            text(
                "INSERT INTO knowledgebaseingestionjob "
                "(job_id, textbook_id, job_type, status, error_message, created_at) "
                "VALUES ('unversioned-job', 'existing-textbook', 'agent_organize', "
                "'queued', '', CURRENT_TIMESTAMP)"
            )
        )

    assert inspect_schema_state(engine) == "baseline_unversioned"
    migrate_to_head(engine)

    assert inspect_schema_state(engine) == "versioned"
    with engine.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT attempt_count, max_attempts FROM knowledgebaseingestionjob "
                "WHERE job_id = 'unversioned-job'"
            )
        ).one()
    assert stored.attempt_count == 0
    assert stored.max_attempts == 3


def test_current_sqlmodel_schema_is_current_unversioned(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-current"))
    SQLModel.metadata.create_all(engine)

    assert inspect_schema_state(engine) == "current_unversioned"


def test_schema_missing_exact_model_column_is_legacy(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-legacy"))
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE "user" (uid VARCHAR PRIMARY KEY)'))

    assert inspect_schema_state(engine) == "legacy"
    with pytest.raises(RuntimeError, match="legacy"):
        migrate_to_head(engine)


def test_schema_with_wrong_exact_column_type_is_legacy(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-wrong-type"))
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text('ALTER TABLE "user" ALTER COLUMN username TYPE TEXT'))

    assert inspect_schema_state(engine) == "legacy"


def test_schema_missing_exact_unique_constraint_is_legacy(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-missing-constraint"))
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE textbooksectioncontent "
                "DROP CONSTRAINT uq_textbooksectioncontent_textbook_section"
            )
        )

    assert inspect_schema_state(engine) == "legacy"


def test_current_unversioned_schema_is_verified_before_stamp(tmp_path: Path) -> None:
    from app.migration_state import (
        assert_schema_at_head,
        inspect_schema_state,
        migrate_to_head,
    )

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-stamp-current"))
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            User(
                uid="existing-user",
                username="现有用户",
                identifier="existing@example.com",
            )
        )
        session.commit()

    migrate_to_head(engine)

    assert inspect_schema_state(engine) == "versioned"
    assert_schema_at_head(engine)
    with Session(engine) as session:
        assert session.get(User, "existing-user") is not None


def test_migration_cli_stamps_current_unversioned_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.migration_cli import main
    from app.migration_state import assert_schema_at_head, inspect_schema_state

    database_url = postgresql_test_url(tmp_path, "alembic-cli-current")
    engine = create_engine(database_url)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setenv("DATABASE_URL", database_url)

    assert main() == 0
    assert inspect_schema_state(engine) == "versioned"
    assert_schema_at_head(engine)


def test_production_create_app_does_not_run_startup_ddl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_url = postgresql_test_url(tmp_path, "production-no-startup-ddl")

    def fail_startup_ddl(*_args, **_kwargs) -> None:
        raise AssertionError("production startup executed DDL")

    monkeypatch.setattr("app.main.init_db", fail_startup_ddl)
    monkeypatch.setattr("app.main.assert_schema_at_head", lambda _engine: None)

    create_app(database_url=database_url, settings=_production_settings(database_url))


def test_admin_program_drop_embed_migration_upgrades_legacy_columns(
    tmp_path: Path,
) -> None:
    from alembic import command
    from alembic.config import Config

    from app.migration_state import assert_schema_at_head

    database_url = postgresql_test_url(tmp_path, "alembic-admin-program-drop-embed")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "0005_quiz_submission_recovery")

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE textbook ADD COLUMN embedding FLOAT[]"))
        connection.execute(
            text(
                "ALTER TABLE cultivationprogram RENAME COLUMN admin_uid TO teacher_uid"
            )
        )
        connection.execute(text("DROP INDEX IF EXISTS idx_cultivation_program_admin"))
        connection.execute(text("DROP INDEX IF EXISTS ix_cultivationprogram_admin_uid"))
        connection.execute(
            text(
                "CREATE INDEX idx_cultivation_program_teacher "
                "ON cultivationprogram (teacher_uid)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX ix_cultivationprogram_teacher_uid "
                "ON cultivationprogram (teacher_uid)"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE cultivationprogram "
                "RENAME CONSTRAINT cultivationprogram_admin_uid_fkey "
                "TO cultivationprogram_teacher_uid_fkey"
            )
        )
        connection.execute(
            text(
                'INSERT INTO "user" (uid, username, identifier, role, school, '
                "major, class_name, provider, is_active, created_at, updated_at) "
                "VALUES ('legacy-teacher', '教师', 'legacy-teacher@example.com', "
                "'teacher', '南山', '软工', '一班', 'password', true, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO cultivationprogram (program_id, teacher_uid, "
                "school, major, class_name, courses, created_at, updated_at) "
                "VALUES ('prog-1', 'legacy-teacher', '南山', '软工', '一班', "
                "'[]'::jsonb, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    command.upgrade(config, "head")
    assert_schema_at_head(engine)

    insp = inspect(engine)
    assert "embedding" not in {c["name"] for c in insp.get_columns("textbook")}
    program_cols = {c["name"] for c in insp.get_columns("cultivationprogram")}
    assert "admin_uid" in program_cols
    assert "teacher_uid" not in program_cols
    program_indexes = {idx["name"] for idx in insp.get_indexes("cultivationprogram")}
    assert "idx_cultivation_program_admin" in program_indexes
    assert "ix_cultivationprogram_admin_uid" in program_indexes
    assert "idx_cultivation_program_teacher" not in program_indexes
    assert "ix_cultivationprogram_teacher_uid" not in program_indexes
    with engine.connect() as connection:
        role = connection.execute(
            text("SELECT role FROM \"user\" WHERE uid = 'legacy-teacher'")
        ).scalar_one()
        owner_uid = connection.execute(
            text("SELECT admin_uid FROM cultivationprogram WHERE program_id = 'prog-1'")
        ).scalar_one()
    assert role == "admin"
    assert owner_uid == "legacy-teacher"


def test_section_index_migration_goes_down_and_replaces_leftover_tables(
    tmp_path: Path,
) -> None:
    from alembic import command

    from app.migration_state import _alembic_config, assert_schema_at_head

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-section-index"))
    config = _alembic_config(engine)
    command.upgrade(config, "head")
    assert inspect(engine).has_table("textbooksectionindex")
    command.downgrade(config, "0009_kb_job_triggered_by")
    assert not inspect(engine).has_table("textbooksectionindex")
    assert not inspect(engine).has_table("textbookindexstate")

    # A restored older backup leaves newer tables in place.
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE textbooksectionindex (stale int)"))
        connection.execute(text("CREATE TABLE textbookindexstate (stale int)"))
    command.upgrade(config, "head")
    assert_schema_at_head(engine)
    columns = {c["name"] for c in inspect(engine).get_columns("textbooksectionindex")}
    assert "embedding" in columns and "stale" not in columns


def test_section_index_migration_keeps_textbook_rows(tmp_path: Path) -> None:
    from alembic import command

    from app.migration_state import _alembic_config
    from app.models import Textbook, TextbookSectionContent

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-section-rows"))
    config = _alembic_config(engine)
    command.upgrade(config, "0009_kb_job_triggered_by")
    # The baseline revision creates every current model; a real database at 0009
    # does not have these two.
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE textbooksectionindex, textbookindexstate"))
    with Session(engine) as session:
        session.add(
            Textbook(
                textbook_id="kept",
                source_id="source",
                title="教材",
                tags=["标签"],
                outline={"sections": [{"section_id": "1.1", "title": "小节"}]},
                student_availability_status="published",
            )
        )
        session.add(
            TextbookSectionContent(
                section_content_id="kept-1",
                textbook_id="kept",
                section_id="1.1",
                order_index=1,
                title="小节",
                content_original="Original text.",
                content_zh="中文正文。",
            )
        )
        session.commit()

    def rows() -> list:
        with engine.connect() as connection:
            return [
                connection.execute(text(f"SELECT * FROM {table}")).all()
                for table in ("textbook", "textbooksectioncontent")
            ]

    before = rows()
    assert [len(table) for table in before] == [1, 1]
    command.upgrade(config, "0010_textbook_section_index")
    assert inspect(engine).has_table("textbooksectionindex")
    assert rows() == before
    command.downgrade(config, "0009_kb_job_triggered_by")
    assert rows() == before


def test_model_config_owner_migration_preserves_existing_rows(tmp_path: Path) -> None:
    from alembic import command

    from app.migration_state import _alembic_config

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-model-config"))
    config = _alembic_config(engine)
    previous_revision = "0013_textbook_upload_cleanup"
    command.upgrade(config, previous_revision)
    _seed_legacy_model_config(engine)
    before = _model_config_snapshot(engine)

    command.upgrade(config, "head")
    _assert_model_config_owner_delete_action(engine, "CASCADE")
    assert _model_config_snapshot(engine) == before

    command.downgrade(config, previous_revision)
    _assert_model_config_owner_delete_action(engine, "NO ACTION")
    assert _model_config_snapshot(engine) == before

    command.upgrade(config, "head")
    with engine.begin() as connection:
        connection.execute(
            text('DELETE FROM "user" WHERE uid = :uid'), {"uid": "existing"}
        )
        for table in _MODEL_CONFIG_TABLES:
            assert connection.execute(text(f"SELECT * FROM {table}")).first() is None


@pytest.mark.parametrize("bootstrap", ["development", "stamp"])
def test_unversioned_schema_repairs_model_config_owner_foreign_keys(
    tmp_path: Path, bootstrap: str
) -> None:
    from app.database import init_db
    from app.migration_state import assert_schema_at_head, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "unversioned-model-config"))
    SQLModel.metadata.create_all(engine)
    _seed_legacy_model_config(engine)
    before = _model_config_snapshot(engine)

    if bootstrap == "development":
        init_db(engine, seed_users=False)
    else:
        migrate_to_head(engine)
        assert_schema_at_head(engine)

    _assert_model_config_owner_delete_action(engine, "CASCADE")
    assert _model_config_snapshot(engine) == before


def test_actual_historical_unversioned_baseline_upgrades(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state, migrate_to_head
    from migrations.historical_baseline import SQLModel as HistoricalSQLModel

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-original-baseline"))
    HistoricalSQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                'INSERT INTO "user" (uid, username, identifier, role, school, major, '
                "class_name, provider, is_active, created_at, updated_at) "
                "VALUES ('history', '历史', 'history@example.com', 'student', '', '', "
                "'', 'password', true, now(), now())"
            )
        )
    assert inspect_schema_state(engine) == "baseline_unversioned"
    migrate_to_head(engine)
    assert inspect_schema_state(engine) == "versioned"
    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == set(SQLModel.metadata.tables) | {
        "alembic_version"
    }
    for name, table in SQLModel.metadata.tables.items():
        assert {col["name"] for col in inspector.get_columns(name)} == set(
            table.columns.keys()
        ), name
    with Session(engine) as session:
        assert session.get(User, "history").auth_version == 0


def test_previous_current_unversioned_schema_upgrades(tmp_path: Path) -> None:
    from app.migration_state import inspect_schema_state, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "alembic-old-current"))
    SQLModel.metadata.create_all(engine)
    _seed_legacy_model_config(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE user_custom_model DROP CONSTRAINT fk_custom_model_provider"
            )
        )
        connection.execute(text("DELETE FROM user_model_provider"))
        connection.execute(text('ALTER TABLE "user" DROP COLUMN auth_version'))
        connection.execute(
            text("ALTER TABLE cultivationprogram DROP COLUMN draft_courses")
        )
    assert inspect_schema_state(engine) == "previous_unversioned"
    migrate_to_head(engine)
    _assert_model_config_owner_delete_action(engine, "CASCADE")
    with engine.begin() as connection:
        assert (
            connection.scalar(text("SELECT enabled FROM user_model_provider")) is False
        )
        assert connection.scalar(text("SELECT enabled FROM user_custom_model")) is False
        connection.execute(text("DELETE FROM user_model_provider"))
        assert connection.scalar(text("SELECT count(*) FROM user_custom_model")) == 0
    assert inspect_schema_state(engine) == "versioned"
    assert {c["name"] for c in inspect(engine).get_columns("user")} >= {"auth_version"}
    assert {c["name"] for c in inspect(engine).get_columns("cultivationprogram")} >= {
        "draft_courses"
    }


@pytest.mark.parametrize(
    "change",
    [
        """DROP INDEX uq_kb_ingestion_active_textbook_type;
       CREATE UNIQUE INDEX uq_kb_ingestion_active_textbook_type
       ON knowledgebaseingestionjob (textbook_id,job_type) WHERE status='failed'""",
        """ALTER TABLE textbook DROP CONSTRAINT ck_textbook_ingestion_status,
       ADD CONSTRAINT ck_textbook_ingestion_status CHECK (true)""",
    ],
)
def test_semantic_schema_drift_prevents_stamp(tmp_path, change):
    from app.migration_state import inspect_schema_state, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "semantic-drift"))
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(change)
    assert inspect_schema_state(engine) == "legacy"
    with pytest.raises(RuntimeError, match="legacy"):
        migrate_to_head(engine)
    assert not inspect(engine).has_table("alembic_version")


def test_identifier_collision_aborts_upgrade_without_merging(tmp_path):
    from app.migration_state import migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "account-drift"))
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                User(uid=str(i), username="用户", identifier=identifier)
                for i, identifier in enumerate(["A@Example.test", "A@example.test"])
            ]
        )
        session.commit()
    with pytest.raises(RuntimeError, match="重复"):
        migrate_to_head(engine)
    with engine.connect() as connection:
        assert connection.scalar(text('SELECT count(*) FROM "user"')) == 2
    assert not inspect(engine).has_table("alembic_version")


@pytest.mark.parametrize("versioned", [True, False])
def test_preserve_display_on_identifier_upgrade_and_restore_on_downgrade(
    tmp_path, versioned
):
    from alembic import command

    from app.migration_state import _alembic_config, migrate_to_head

    engine = create_engine(postgresql_test_url(tmp_path, "identifier-display"))
    config = _alembic_config(engine)
    command.upgrade(config, "head")
    with Session(engine) as session:
        session.add(User(uid="old", username="A", identifier="A@Example.COM"))
        session.commit()
    command.downgrade(config, "0019_model_provider_fk")
    if not versioned:
        with engine.begin() as db:
            db.exec_driver_sql("DROP TABLE alembic_version")
    migrate_to_head(engine)
    with Session(engine) as session:
        user = session.get(User, "old")
        assert user.identifier == "A@example.com"
        assert user.display_identifier == "A@Example.COM"
    command.downgrade(config, "0019_model_provider_fk")
    with engine.connect() as db:
        assert db.scalar(text('SELECT identifier FROM "user"')) == "A@Example.COM"
        assert "identifier_display" not in {
            c["name"] for c in inspect(db).get_columns("user")
        }
