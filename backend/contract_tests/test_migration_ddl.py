"""Offline schema checks for the migrations still awaiting integration verification."""

from importlib import import_module
from io import StringIO

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from researchos.models import Manuscript, ManuscriptVersion, WeeklyReportVersion


@pytest.mark.parametrize(
    ("module", "models"),
    [
        ("0021_manuscripts", (Manuscript, ManuscriptVersion)),
        ("0022_weekly_reports", (WeeklyReportVersion,)),
    ],
)
def test_offline_postgresql_ddl_matches_models(module, models):
    migration = import_module(f"migrations.versions.{module}")
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        migration.upgrade()
    emitted = [
        " ".join(statement.split())
        for statement in output.getvalue().split(";")
        if statement.strip()
    ]
    models_ddl = [
        " ".join(str(CreateTable(model.__table__).compile(dialect=postgresql.dialect())).split())
        for model in models
    ]
    assert emitted == models_ddl
    output.seek(0)
    output.truncate()
    with Operations.context(context):
        migration.downgrade()
    assert output.getvalue().split() == [
        token
        for model in reversed(models)
        for token in ("DROP", "TABLE", f"{model.__tablename__};")
    ]
