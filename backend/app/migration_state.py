from __future__ import annotations

from typing import Literal
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Float, Table, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.reflection import Inspector
from sqlmodel import SQLModel

import app.models  # noqa: F401  # Register all SQLModel tables before inspection.
from migrations.custom_model_provider import ensure_custom_model_provider
from migrations.knowledge_gap_owners import ensure_knowledge_gap_owner_fks
from migrations.model_config_owner_fks import set_model_config_owner_delete_action

_RUNTIME_TABLES = {"chaptergenerationlease", "textbookindexclaim"}

SchemaState = Literal[
    "empty",
    "baseline_unversioned",
    "current_unversioned",
    "previous_unversioned",
    "legacy",
    "versioned",
]

_INGESTION_LEASE_COLUMNS = frozenset(
    {
        "attempt_count",
        "max_attempts",
        "available_at",
        "lease_expires_at",
        "worker_id",
        "request_id",
        "updated_at",
    }
)


def inspect_schema_state(engine: Engine) -> SchemaState:
    with engine.connect() as connection:
        return _inspect_schema_state(engine, inspect(connection))


def _inspect_schema_state(engine: Engine, inspector: Inspector) -> SchemaState:
    table_names = set(inspector.get_table_names())
    if "alembic_version" in table_names:
        return "versioned"

    expected_tables = set(SQLModel.metadata.tables)
    if not table_names:
        return "empty"
    if _matches_historical_baseline(engine, inspector, table_names):
        return "baseline_unversioned"
    if table_names not in (expected_tables, expected_tables - _RUNTIME_TABLES):
        return "legacy"
    if _matches_current_metadata(engine, inspector):
        return "current_unversioned"
    if _matches_previous_unversioned(engine, inspector):
        return "previous_unversioned"
    if _matches_production_baseline_metadata(engine, inspector):
        return "baseline_unversioned"
    return "legacy"


def assert_schema_at_head(engine: Engine) -> None:
    config = Config("alembic.ini")
    script = ScriptDirectory.from_config(config)
    expected_heads = set(script.get_heads())
    with engine.connect() as connection:
        current_heads = set(MigrationContext.configure(connection).get_current_heads())
    if current_heads != expected_heads:
        raise RuntimeError("数据库迁移版本不是 Alembic head")


def migrate_to_head(engine: Engine) -> None:
    state = inspect_schema_state(engine)
    if state == "legacy":
        raise RuntimeError("legacy 数据库结构不能自动 stamp")

    config = _alembic_config(engine)
    if state == "previous_unversioned":
        command.stamp(config, "0016_weakness_section_source")
        command.upgrade(config, "head")
        return
    if state == "baseline_unversioned":
        command.stamp(config, "0001_production_baseline")
        command.upgrade(config, "head")
        return
    if state == "current_unversioned":
        # Repair the known legacy FK actions before stamping.
        with engine.begin() as connection:
            set_model_config_owner_delete_action(connection, "CASCADE")
            ensure_custom_model_provider(connection)
            ensure_knowledge_gap_owner_fks(connection)
            from migrations.runtime_state import upgrade_runtime_state

            upgrade_runtime_state(connection)
        command.stamp(config, "head")
        return
    command.upgrade(config, "head")


def _alembic_config(engine: Engine) -> Config:
    config = Config("alembic.ini")
    database_url = engine.url.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def _matches_current_metadata(
    engine: Engine, inspector: Inspector | None = None
) -> bool:
    if inspector is None:
        with engine.connect() as connection:
            return _matches_current_metadata(engine, inspect(connection))
    return all(
        _table_matches_metadata(engine, inspector, table_name, table)
        for table_name, table in SQLModel.metadata.tables.items()
    )


def _matches_historical_baseline(
    engine: Engine, inspector: Inspector, table_names: set[str]
) -> bool:
    from migrations.historical_baseline import SQLModel as HistoricalSQLModel

    tables = HistoricalSQLModel.metadata.tables
    return table_names == set(tables) and all(
        _table_matches_metadata(engine, inspector, name, table)
        for name, table in tables.items()
    )


def _matches_previous_unversioned(engine: Engine, inspector: Inspector) -> bool:
    missing = {
        "user": frozenset({"auth_version"}),
        "cultivationprogram": frozenset({"draft_courses"}),
    }
    return all(
        _table_matches_metadata(
            engine, inspector, name, table, missing.get(name, frozenset())
        )
        for name, table in SQLModel.metadata.tables.items()
    )


def _matches_production_baseline_metadata(engine: Engine, inspector: Inspector) -> bool:
    return all(
        _table_matches_metadata(
            engine,
            inspector,
            table_name,
            table,
            missing_columns=(
                _INGESTION_LEASE_COLUMNS
                if table_name == "knowledgebaseingestionjob"
                else frozenset()
            ),
        )
        for table_name, table in SQLModel.metadata.tables.items()
    )


def _table_matches_metadata(
    engine: Engine,
    inspector: Inspector,
    table_name: str,
    table: Table,
    missing_columns: frozenset[str] = frozenset(),
) -> bool:
    if table_name in _RUNTIME_TABLES and not inspector.has_table(table_name):
        return True
    if not _columns_match(engine, inspector, table_name, table, missing_columns):
        return False

    expected_primary_key = tuple(column.name for column in table.primary_key.columns)
    actual_primary_key = tuple(
        inspector.get_pk_constraint(table_name)["constrained_columns"]
    )
    if actual_primary_key != expected_primary_key:
        return False

    expected_unique = {
        (constraint.name, tuple(column.name for column in constraint.columns))
        for constraint in table.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    actual_unique = {
        (constraint["name"], tuple(constraint["column_names"]))
        for constraint in inspector.get_unique_constraints(table_name)
    }
    if actual_unique != expected_unique:
        return False

    expected_checks = {
        constraint.name
        for constraint in table.constraints
        if constraint.__class__.__name__ == "CheckConstraint"
    }
    actual_checks = {
        constraint["name"] for constraint in inspector.get_check_constraints(table_name)
    }
    if actual_checks != expected_checks:
        return False

    if not _expressions_match(inspector, table):
        return False

    if not _foreign_keys_match(inspector, table_name, table):
        return False

    expected_indexes = {
        (index.name, tuple(column.name for column in index.columns), index.unique)
        for index in table.indexes
    }
    actual_indexes = {
        (index["name"], tuple(index["column_names"]), bool(index["unique"]))
        for index in inspector.get_indexes(table_name)
        if not index.get("duplicates_constraint")
    }
    return actual_indexes == expected_indexes


def _columns_match(engine, inspector, table_name, table, missing_columns):
    actual_columns = {
        column["name"]: column for column in inspector.get_columns(table_name)
    }
    # The pending 0020 migration adds this display-only column to older
    # unversioned databases before stamping. Still check its type if present.
    if table_name == "user" and "identifier_display" not in actual_columns:
        missing_columns = missing_columns | {"identifier_display"}
    expected_column_names = set(table.columns.keys()) - missing_columns
    if set(actual_columns) != expected_column_names:
        return False
    for column in table.columns:
        if column.name in missing_columns:
            continue
        actual = actual_columns[column.name]
        if _type_signature(actual["type"], engine) != _type_signature(
            column.type, engine
        ):
            return False
        if bool(actual["nullable"]) != bool(column.nullable):
            return False

    return True


def _expressions_match(inspector: Inspector, table: Table) -> bool:
    """Compare expressions in PostgreSQL's own canonical syntax, including casts."""
    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if c.__class__.__name__ == "CheckConstraint"
    }
    partial = {
        i.name: str(i.dialect_options["postgresql"]["where"])
        for i in table.indexes
        if i.dialect_options["postgresql"]["where"] is not None
    }
    computed = {
        c.name: str(c.computed.sqltext) for c in table.columns if c.computed is not None
    }
    if not (checks or partial or computed):
        return True
    connection = inspector.bind
    probe = "verify_" + uuid4().hex
    quote = connection.dialect.identifier_preparer.quote
    columns = [
        f"{quote(c.name)} {c.type.compile(dialect=connection.dialect)}"
        for c in table.columns
    ]
    expressions = {**checks, **partial, **computed}
    # A temporary CHECK gives the same parse tree as a partial predicate.
    for name, value in {**checks, **partial}.items():
        columns.append(f"CONSTRAINT {quote(name)} CHECK ({value})")
    for name, value in computed.items():
        columns.append(
            f"probe_{name} {table.c[name].type.compile(dialect=connection.dialect)}"
            f" GENERATED ALWAYS AS ({value}) STORED"
        )
    connection.exec_driver_sql(
        f"CREATE TEMP TABLE {probe} ({', '.join(columns)}) ON COMMIT DROP"
    )
    statement = text("""
      SELECT conname, pg_get_expr(conbin, conrelid) FROM pg_constraint
        WHERE conrelid = to_regclass(:rel) AND contype='c'
      UNION ALL SELECT i.relname, pg_get_expr(x.indpred,x.indrelid)
        FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid
        WHERE x.indrelid=to_regclass(:rel) AND x.indpred IS NOT NULL
      UNION ALL SELECT a.attname,pg_get_expr(d.adbin,d.adrelid)
        FROM pg_attrdef d JOIN pg_attribute a
        ON a.attrelid=d.adrelid AND a.attnum=d.adnum
        WHERE d.adrelid=to_regclass(:rel) AND a.attgenerated <> ''
    """)
    expected = {
        key.removeprefix("probe_"): value
        for key, value in connection.execute(statement, {"rel": probe})
    }
    actual = dict(connection.execute(statement, {"rel": quote(table.name)}).all())
    if expected.keys() != expressions.keys() or actual.keys() != expected.keys():
        return False
    if actual == expected:
        return True
    # pg_dump replays pg_get_expr. PostgreSQL may distribute an array
    # cast over its elements during that parse. Replay only trusted metadata.
    replay = "verify_" + uuid4().hex
    definitions = [
        f"CONSTRAINT {quote(name)} CHECK ({expected[name]})"
        for name in {**checks, **partial}
    ]
    if not definitions:
        return False
    connection.exec_driver_sql(
        f"CREATE TEMP TABLE {replay} (LIKE {probe}, {', '.join(definitions)}) "
        "ON COMMIT DROP"
    )
    reparsed = dict(connection.execute(statement, {"rel": replay}).all())
    return all(actual[k] in (v, reparsed.get(k)) for k, v in expected.items())


def _foreign_keys_match(inspector: Inspector, table_name: str, table: Table) -> bool:
    expected_foreign_keys = {
        (
            tuple(element.parent.name for element in constraint.elements),
            constraint.referred_table.name,
            tuple(element.column.name for element in constraint.elements),
        )
        for constraint in table.foreign_key_constraints
    }
    actual_foreign_keys = {
        (
            tuple(constraint["constrained_columns"]),
            constraint["referred_table"],
            tuple(constraint["referred_columns"]),
        )
        for constraint in inspector.get_foreign_keys(table_name)
    }
    # Unversioned installations before 0019 lack exactly this FK. Both stamp
    # paths install it, either directly or via the corrective revision.
    if table_name == "user_custom_model":
        provider_key = (
            ("user_uid", "provider_id"),
            "user_model_provider",
            ("user_uid", "provider_id"),
        )
        if provider_key not in actual_foreign_keys:
            expected_foreign_keys.discard(provider_key)
    if actual_foreign_keys != expected_foreign_keys:
        return False
    # These historical exceptions are corrected before stamping, including 0016.
    repairable = {
        "knowledgegapfollow",
        "knowledgegapnotice",
        "user_model_provider",
        "user_model_preferences",
        "user_custom_model",
        "user_model_usage_log",
    }
    for fk in inspector.get_foreign_keys(table_name):
        if table_name in repairable and fk["constrained_columns"] == ["user_uid"]:
            continue
        expected = next(
            c
            for c in table.foreign_key_constraints
            if list(c.column_keys) == fk["constrained_columns"]
        )
        if fk.get("options", {}).get("ondelete", "NO ACTION") != (
            expected.ondelete or "NO ACTION"
        ):
            return False
    return True


def _type_signature(column_type: object, engine: Engine) -> tuple[object, ...]:
    item_type = getattr(column_type, "item_type", None)
    if item_type is not None:
        return (column_type._type_affinity, _type_signature(item_type, engine))
    precision = getattr(column_type, "precision", None)
    if isinstance(column_type, Float) and precision is None:
        precision = 53
    return (
        column_type._type_affinity,
        getattr(column_type, "length", None),
        precision,
        getattr(column_type, "scale", None),
        getattr(column_type, "timezone", None),
    )
