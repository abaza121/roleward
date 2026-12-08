"""I1.41 acceptance tests: the application start-up records the reviewed catalog once.

Every analyst attempt reads the stored reviewed catalog, so the application factory's lifespan —
not a request path and not a test — records the committed seed document before the process serves
its first request. These tests prove the three properties the card states:

* against a temporary **migrated** database, starting the application writes the committed
  vocabulary with no test-side seeding: the catalog version is present, the stored entries and
  claims are the seed's own counts, and a catalog read returns the reviewed entry and claim;
* a **second** start over the same file is a no-op receipt: still one version, the same entry and
  claim counts, and the start records the unchanged event instead of the written one;
* against an **unmigrated** database — absent, and present but holding no schema — the application
  still starts, `/healthz` and `/api/v1/meta` still answer, and the skip is one `INFO` record that
  names the fixed reason and carries no path, statement or reviewed text.

The database is the migrated template from `tests/conftest.py` copied into this test's `tmp_path`,
the vocabulary is the committed reviewed seed, and no test here writes a catalog row itself. Every
fixture is synthetic; the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import CANONICAL_ALIASES, CANONICAL_ENTRIES
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.api.app import (
    CATALOG_LOGGER_NAME,
    CATALOG_SEED_SKIP_REASON,
    CATALOG_SEED_SKIPPED_EVENT,
    CATALOG_SEEDED_EVENT,
    CATALOG_SEEDED_UNCHANGED_EVENT,
    create_app,
)
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.engine.ports.knowledge_catalog import CatalogClaims, normalise_alias_key
from roleward.engine.runtime.knowledge_seed import load_committed_seed

#: Attributes the logging module puts on every record; anything else is a field a log call added.
STANDARD_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "args",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "msecs",
        "module",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)

#: Fields a start-up record may carry: a version and counts, or the fixed skip reason.
WRITTEN_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {"catalog_version", "entry_count", "alias_count"}
)
SKIPPED_RECORD_FIELDS: Final[frozenset[str]] = frozenset({"reason"})


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; a migrated copy, an absent path or
            an empty file depending on the test.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind and opens
        no provider.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env="test",
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from, so strict
        pyright can type a returned status and JSON document.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", client)


def _catalog_rows(database_path: Path) -> tuple[int, int, int]:
    """Count the stored catalog versions, entries and claims of one database.

    Args:
        database_path: Migrated database file to read; the read opens no write transaction.

    Returns:
        The number of distinct stored catalog versions, the number of canonical entry rows and the
        number of surface-form claim rows.
    """
    engine = create_sqlite_engine(database_path)
    try:
        with read_transaction(engine) as connection:
            versions = connection.execute(
                select(func.count(func.distinct(CANONICAL_ENTRIES.c.catalog_version)))
            ).scalar_one()
            entries = connection.execute(
                select(func.count()).select_from(CANONICAL_ENTRIES)
            ).scalar_one()
            claims = connection.execute(
                select(func.count()).select_from(CANONICAL_ALIASES)
            ).scalar_one()
    finally:
        engine.dispose()
    return int(versions), int(entries), int(claims)


def _read_claims(database_path: Path, surface: str) -> CatalogClaims:
    """Read the stored claims on one surface form, as a resolver would.

    Args:
        database_path: Migrated database file the start already seeded.
        surface: Reviewed display text to look up; it is normalised to its lookup key here.

    Returns:
        Every claim on that key in the current catalog version, with the version it was read from.
    """
    engine = create_sqlite_engine(database_path)
    try:
        return SqliteKnowledgeCatalog(engine).claims_for_keys([normalise_alias_key(surface)])
    finally:
        engine.dispose()


def _catalog_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the records this start-up path wrote, in order.

    Args:
        caplog: Capture fixture of the running test.

    Returns:
        Every captured record written to the catalog logger; another logger's record is ignored, so
        an unrelated start-up event cannot satisfy an assertion here.
    """
    return [record for record in caplog.records if record.name == CATALOG_LOGGER_NAME]


def _fields(record: logging.LogRecord) -> dict[str, object]:
    """Return the fields one log call added to a record.

    Args:
        record: Captured log record.

    Returns:
        The record's own attributes minus the standard ones the logging module creates, which is
        exactly the field set the start-up path passed with `extra`.
    """
    return {
        name: value for name, value in vars(record).items() if name not in STANDARD_RECORD_FIELDS
    }


def test_a_start_records_the_committed_catalog_without_a_test_side_seed(
    migrated_db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A migrated database serves a reviewed vocabulary after one start and no seeding by a test."""
    # The migrated template carries the schema only: nothing has recorded a reviewed catalog yet.
    assert _catalog_rows(migrated_db_path) == (0, 0, 0)
    seed = load_committed_seed()
    entry = seed.entries[0]
    expected_claims = sum(1 + len(candidate.alias_contexts) for candidate in seed.entries)
    caplog.set_level(logging.INFO, logger=CATALOG_LOGGER_NAME)

    with TestClient(create_app(_settings(migrated_db_path))) as raw_client:
        health = _typed_client(raw_client).get("/healthz")
        claims = _read_claims(migrated_db_path, entry.label)

    assert health.status_code == 200
    # One version, and the seed's own entry and claim counts: the start wrote the whole document.
    assert _catalog_rows(migrated_db_path) == (1, len(seed.entries), expected_claims)
    # A catalog read returns the reviewed entry, so the stored version is the committed vocabulary.
    assert claims.catalog_version == seed.version
    reviewed = [claim for claim in claims.claims if claim.canonical_id == entry.id]
    assert reviewed
    assert all(claim.label == entry.label for claim in reviewed)

    written = _catalog_records(caplog)
    assert [record.message for record in written] == [CATALOG_SEEDED_EVENT]
    assert [record.levelno for record in written] == [logging.INFO]
    assert _fields(written[0]) == {
        "catalog_version": seed.version,
        "entry_count": len(seed.entries),
        "alias_count": expected_claims,
    }
    assert set(_fields(written[0])) == WRITTEN_RECORD_FIELDS


def test_a_second_start_over_the_same_database_adds_no_catalog_version(
    migrated_db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A restart records the same version once: the second start is an unchanged no-op receipt."""
    caplog.set_level(logging.INFO, logger=CATALOG_LOGGER_NAME)

    with TestClient(create_app(_settings(migrated_db_path))):
        first = _catalog_rows(migrated_db_path)
    with TestClient(create_app(_settings(migrated_db_path))):
        second = _catalog_rows(migrated_db_path)

    assert first == second
    assert first[0] == 1
    assert [record.message for record in _catalog_records(caplog)] == [
        CATALOG_SEEDED_EVENT,
        CATALOG_SEEDED_UNCHANGED_EVENT,
    ]
    assert _fields(_catalog_records(caplog)[1]) == {
        "catalog_version": load_committed_seed().version,
        "entry_count": first[1],
        "alias_count": first[2],
    }


@pytest.mark.parametrize("existing_file", [False, True], ids=["absent-file", "empty-file"])
def test_an_unmigrated_database_starts_answers_health_and_skips_the_seed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, existing_file: bool
) -> None:
    """A database the migration gate has not seen starts, answers liveness and logs one skip."""
    database_path = tmp_path / "unmigrated.sqlite3"
    if existing_file:
        database_path.touch()
    caplog.set_level(logging.INFO, logger=CATALOG_LOGGER_NAME)

    with TestClient(create_app(_settings(database_path))) as raw_client:
        client = _typed_client(raw_client)
        health = client.get("/healthz")
        meta = client.get("/api/v1/meta")

    assert health.status_code == 200
    assert health.json() == {"schema_version": 1, "status": "ok"}
    assert meta.status_code == 200
    skipped = _catalog_records(caplog)
    assert [record.message for record in skipped] == [CATALOG_SEED_SKIPPED_EVENT]
    assert [record.levelno for record in skipped] == [logging.INFO]
    # The record names the reason and carries nothing else: no path, no statement, no seed text.
    assert set(_fields(skipped[0])) == SKIPPED_RECORD_FIELDS
    assert _fields(skipped[0])["reason"] == CATALOG_SEED_SKIP_REASON
    assert str(database_path) not in skipped[0].getMessage()
    if not existing_file:
        # The start neither created the configured database nor its directory.
        assert not database_path.exists()
