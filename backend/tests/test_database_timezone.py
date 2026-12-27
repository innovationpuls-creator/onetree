from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import Session, SQLModel, create_engine

from app.database import build_engine, with_postgresql_utc_url
from app.models import User, UserProfile, WorkerHeartbeat
from app.services.learning_path_service import _date_text, get_canopy_overview
from app.services.worker_health_service import (
    WORKER_HEARTBEAT_MAX_AGE,
    WORKER_HEARTBEAT_NAME,
    is_worker_heartbeat_fresh,
    record_worker_heartbeat,
)
from tests.postgres import postgresql_test_url


def test_with_postgresql_utc_url_leaves_sqlite_untouched() -> None:
    assert with_postgresql_utc_url("sqlite://") == "sqlite://"
    assert with_postgresql_utc_url("sqlite:///tmp/test.db") == "sqlite:///tmp/test.db"


def test_with_postgresql_utc_url_sets_and_merges_options_idempotently() -> None:
    bare = with_postgresql_utc_url("postgresql://user:pass@localhost:5432/app")
    assert make_url(bare).query["options"] == "-c TimeZone=UTC"

    with_search_path = with_postgresql_utc_url(
        "postgresql://user:pass@localhost:5432/app"
        "?sslmode=require&options=-c%20search_path%3Dtest_schema"
    )
    parsed = make_url(with_search_path)
    assert parsed.query["sslmode"] == "require"
    assert parsed.query["options"] == "-c search_path=test_schema -c TimeZone=UTC"
    assert with_postgresql_utc_url(with_search_path) == with_search_path

    repeated = with_postgresql_utc_url(
        "postgresql://user:pass@localhost:5432/app"
        "?options=-c%20search_path%3Dtest_schema"
        "&options=-c%20timezone%3DAsia%2FShanghai"
    )
    assert (
        make_url(repeated).query["options"]
        == "-c search_path=test_schema -c timezone=Asia/Shanghai -c TimeZone=UTC"
    )

    reoverridden = with_postgresql_utc_url(
        "postgresql://user:pass@localhost:5432/app"
        "?options=-c%20TimeZone%3DUTC&options=-c%20timezone%3DAmerica%2FLos_Angeles"
    )
    assert (
        make_url(reoverridden).query["options"]
        == "-c TimeZone=UTC -c timezone=America/Los_Angeles -c TimeZone=UTC"
    )


def test_date_text_normalizes_aware_and_naive_timestamps_to_utc() -> None:
    assert _date_text(None) == "--"
    assert _date_text(datetime(2026, 6, 1, 23, 30)) == "2026.06.01"
    assert _date_text(datetime(2026, 6, 1, 0, 15, tzinfo=timezone.utc)) == "2026.06.01"
    assert (
        _date_text(datetime(2026, 6, 2, 1, 0, tzinfo=timezone(timedelta(hours=8))))
        == "2026.06.01"
    )
    assert (
        _date_text(datetime(2026, 5, 31, 20, 0, tzinfo=timezone(timedelta(hours=-7))))
        == "2026.06.01"
    )


@pytest.mark.parametrize(
    ("heartbeat_at", "observed_at", "expected"),
    [
        (
            datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 6, 1, 0, 2, tzinfo=timezone.utc),
            True,
        ),
        (
            datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 6, 1, 0, 2, 0, 1, tzinfo=timezone.utc),
            False,
        ),
        (
            datetime(2026, 6, 1, 8, 0, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 6, 1, 0, 1, tzinfo=timezone.utc),
            True,
        ),
        (
            datetime(2026, 6, 1, 8, 0, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 6, 1, 0, 3, tzinfo=timezone.utc),
            False,
        ),
        (
            datetime(2026, 5, 31, 17, 0, tzinfo=timezone(timedelta(hours=-7))),
            datetime(2026, 6, 1, 0, 2, tzinfo=timezone.utc),
            True,
        ),
        (
            datetime(2026, 5, 31, 17, 0, tzinfo=timezone(timedelta(hours=-7))),
            datetime(2026, 6, 1, 0, 3, tzinfo=timezone.utc),
            False,
        ),
        (
            datetime(2026, 6, 1, 0, 0),
            datetime(2026, 6, 1, 8, 1, tzinfo=timezone(timedelta(hours=8))),
            True,
        ),
        (
            datetime(2026, 6, 1, 0, 0),
            datetime(2026, 5, 31, 17, 3, tzinfo=timezone(timedelta(hours=-7))),
            False,
        ),
        (
            datetime(2026, 6, 1, 0, 0),
            datetime(2026, 6, 1, 0, 2),
            True,
        ),
        (
            datetime(2026, 6, 1, 0, 0),
            datetime(2026, 6, 1, 0, 0)
            + WORKER_HEARTBEAT_MAX_AGE
            + timedelta(seconds=1),
            False,
        ),
    ],
)
def test_is_worker_heartbeat_fresh_normalizes_timezones(
    heartbeat_at: datetime,
    observed_at: datetime,
    expected: bool,
) -> None:
    heartbeat = WorkerHeartbeat(
        worker_name=WORKER_HEARTBEAT_NAME,
        worker_id="worker-1",
        last_heartbeat_at=heartbeat_at,
    )
    assert is_worker_heartbeat_fresh(heartbeat, observed_at) is expected


def test_is_worker_heartbeat_fresh_returns_false_when_missing() -> None:
    assert is_worker_heartbeat_fresh(None, datetime.now(timezone.utc)) is False


@pytest.mark.parametrize(
    "observed_at",
    [
        datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 6, 1, 8, 0, tzinfo=timezone(timedelta(hours=8))),
        datetime(2026, 5, 31, 17, 0, tzinfo=timezone(timedelta(hours=-7))),
        datetime(2026, 6, 1, 0, 0),
    ],
)
def test_record_worker_heartbeat_stores_naive_utc(observed_at: datetime) -> None:
    engine = create_engine("sqlite://")
    WorkerHeartbeat.__table__.create(engine)

    with Session(engine) as session:
        stored = record_worker_heartbeat(session, "worker-1", observed_at)

    assert stored.last_heartbeat_at == datetime(2026, 6, 1, 0, 0)


@pytest.mark.parametrize("db_timezone", ["America/Los_Angeles", "Asia/Shanghai"])
def test_build_engine_enforces_utc_and_preserves_search_path(
    tmp_path: Path, db_timezone: str
) -> None:
    raw_url = make_url(postgresql_test_url(tmp_path, f"tz-{db_timezone}"))
    schema_name = str(raw_url.query["options"]).removeprefix("-c search_path=")
    tz_url = raw_url.set(
        query={
            **raw_url.query,
            "options": f"-c timezone={db_timezone} -c search_path={schema_name}",
        }
    ).render_as_string(hide_password=False)

    engine = build_engine(tz_url)
    try:
        with Session(engine) as session:
            assert session.exec(text("SHOW TimeZone")).scalar_one() == "UTC"
            assert session.exec(text("SHOW search_path")).scalar_one() == schema_name

            session.rollback()
            assert session.exec(text("SHOW TimeZone")).scalar_one() == "UTC"
            assert session.exec(text("SHOW search_path")).scalar_one() == schema_name

            session.exec(text("RESET ALL"))
            assert session.exec(text("SHOW TimeZone")).scalar_one() == "UTC"
            assert session.exec(text("SHOW search_path")).scalar_one() == schema_name

        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(
                User(
                    uid="tz-user",
                    username="时区测试",
                    identifier="tz-test@example.com",
                )
            )
            session.add(
                UserProfile(
                    user_uid="tz-user",
                    profile_data={},
                    profile_text="test",
                    created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
                    updated_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
                )
            )
            record_worker_heartbeat(
                session, "worker-tz", datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
            )
            session.commit()

            overview = get_canopy_overview(session, "tz-user")
            heartbeat = session.get(WorkerHeartbeat, WORKER_HEARTBEAT_NAME)

        assert overview["milestones"][0]["date"] == "2026.06.01"  # type: ignore[index]
        assert heartbeat is not None
        assert heartbeat.last_heartbeat_at == datetime(2026, 6, 1, 0, 0)
        assert is_worker_heartbeat_fresh(
            heartbeat, datetime(2026, 6, 1, 0, 1, tzinfo=timezone.utc)
        )
        assert not is_worker_heartbeat_fresh(
            heartbeat, datetime(2026, 6, 1, 0, 3, tzinfo=timezone.utc)
        )
    finally:
        engine.dispose()
