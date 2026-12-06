"""Invariants of the composed goal catalogue: seed, graph and templates as one served document.

Two reviewed documents landed with their own loaders and manifests — the prerequisite graph over
the canonical seed and the goal templates a role, project or new-stack goal derives its targets from
(IDD §3.3 M5 note; plan §7.4; ADR-014) — and nothing joined them to the committed seed. These tests
are the gate for that composition:

* `load_goal_catalog` composes the three committed documents and reports each document's version and
  digest, plus the composed version string a support report quotes;
* a catalogue is accepted only when both authored documents are accepted, and its accessors answer
  the questions the goal gap and the learning path ask — prerequisites of a node, targets of a
  template, a template by slug — with a refusal for a slug no reviewed template carries;
* the composition refuses a document authored against another seed version than the seed that was
  loaded, naming the document and both versions;
* loading is deterministic and read-only: two loads share the digest, an audit hook on `open`
  observes no write mode, and the three committed documents are byte-identical afterwards;
* seeding writes the canonical vocabulary through the catalog adapter exactly once: the first call
  reports `WRITTEN`, the second `UNCHANGED`, and the stored row counts do not move. A database
  without the catalog schema fails with the adapter's own error, while a plain `load_goal_catalog()`
  still succeeds, which is what lets `/healthz` answer;
* `check-fixtures` verifies both new manifests — the named file, its exact bytes and its counts —
  and reports a drifted copy as a problem instead of raising.

Mutation probes work on a parsed copy under `tmp_path`: the loaders take bytes and the checks take
a root, so a red test never leaves a modified document, manifest or database in the repository.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import CANONICAL_ALIASES, CANONICAL_ENTRIES
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.dev import fixtures
from roleward.dev.fixtures import check_fixtures, check_knowledge_document_manifests
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.ports.knowledge_catalog import CatalogWrite
from roleward.engine.runtime import goal_catalog as goal_catalog_module
from roleward.engine.runtime.goal_catalog import (
    GOAL_CATALOG_VERSION,
    GoalCatalog,
    GoalCatalogError,
    GoalCatalogSeedReceipt,
    load_goal_catalog,
    seed_goal_catalog,
)
from roleward.engine.runtime.goal_templates import (
    GOAL_TEMPLATES_FILENAME,
    GoalTemplateDocument,
    load_committed_goal_templates,
)
from roleward.engine.runtime.knowledge_graph import (
    GRAPH_FILENAME,
    KnowledgeGraph,
    load_committed_graph,
)
from roleward.engine.runtime.knowledge_seed import (
    SEED_FILENAME,
    SEED_VERSION,
    SeedCatalog,
    load_committed_seed,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Repository root, which holds the reviewed evaluation manifests.
REPO_ROOT: Final[Path] = BACKEND_ROOT.parent

#: Directory the three composed documents are committed in.
DOCUMENT_DIRECTORY: Final[Path] = BACKEND_ROOT / "roleward" / "engine"

#: The committed seed document, which the other two are authored against.
SEED_PATH: Final[Path] = DOCUMENT_DIRECTORY / SEED_FILENAME

#: The committed graph document.
GRAPH_PATH: Final[Path] = DOCUMENT_DIRECTORY / GRAPH_FILENAME

#: The committed goal template document.
TEMPLATES_PATH: Final[Path] = DOCUMENT_DIRECTORY / GOAL_TEMPLATES_FILENAME

#: The reviewed evaluations root, which holds the two knowledge-document manifests.
EVALUATIONS_ROOT: Final[Path] = REPO_ROOT / "evaluations"

#: Mode characters that would mean a write or an update rather than a read.
WRITE_MODE_FLAGS: Final[str] = "wax+"

#: Template slug no reviewed document carries, used by the refusal probes.
UNKNOWN_SLUG: Final[str] = "no-such-reviewed-template"


class CatalogOpenRecorder:
    """Record every file open CPython reports while recording is switched on.

    CPython raises an `open` audit event for every `io.open`, which is the call behind `open` and
    `Path.read_bytes`, so the recorder sees a read whatever route the path took. Recording is inert
    until `start()` and again after `stop()`, which keeps a session-wide hook from observing the
    rest of the suite.
    """

    def __init__(self) -> None:
        """Create an inert recorder with no recorded opens."""
        self.opens: list[tuple[str, str]] = []
        self._active = False
        self._installed = False

    def install(self) -> CatalogOpenRecorder:
        """Install this recorder as an audit hook, at most once per process.

        Returns:
            This recorder, so the test can read what it collected. `sys.addaudithook` cannot be
            removed once installed, so the hook stays for the session and stays inert.
        """
        if not self._installed:
            sys.addaudithook(self._observe)
            self._installed = True
        return self

    def start(self) -> None:
        """Begin recording opens, discarding anything recorded earlier."""
        self.opens.clear()
        self._active = True

    def stop(self) -> None:
        """Stop recording, leaving the collected opens for the test to inspect."""
        self._active = False

    def _observe(self, event: str, args: tuple[object, ...]) -> None:
        """Audit callback: remember an open with its path and mode.

        Args:
            event: Audit event name; only `open` is recorded.
            args: Event arguments, `(path, mode, flags)`. A path that is neither `str` nor `bytes`
                is ignored rather than coerced, because the hook must never raise into the audited
                call.
        """
        if not self._active or event != "open" or len(args) < 2:
            return
        candidate = args[0]
        if isinstance(candidate, bytes):
            candidate = candidate.decode("utf-8", "replace")
        if not isinstance(candidate, str):
            return
        mode = args[1]
        self.opens.append((candidate, mode if isinstance(mode, str) else ""))


#: The one recorder for the session: an audit hook cannot be uninstalled, so there is one.
RECORDER: Final[CatalogOpenRecorder] = CatalogOpenRecorder()


def _catalog() -> GoalCatalog:
    """Load the committed catalogue once for the read-only assertions.

    Returns:
        The catalogue the application would serve.
    """
    return load_goal_catalog()


def _copied_evaluations_root(tmp_path: Path) -> Path:
    """Copy the evaluations tree so a mutation probe never edits the repository.

    Args:
        tmp_path: Pytest's private test directory.

    Returns:
        The copied evaluations root.
    """
    root = tmp_path / "evaluations"
    shutil.copytree(EVALUATIONS_ROOT, root)
    return root


def _manifest_path(root: Path, name: str) -> Path:
    """Return one knowledge-document manifest path under one evaluations root.

    Args:
        root: Evaluations root holding `manifests/`.
        name: Manifest file name.

    Returns:
        The manifest path inside that root.
    """
    return root / fixtures.MANIFESTS_DIRECTORY / name


def _manifest_document(path: Path) -> dict[str, object]:
    """Read one manifest into a mutable copy for a mutation probe.

    Args:
        path: Manifest path to read.

    Returns:
        The manifest as a mutable object tree the probe can edit in place.
    """
    parsed: object = json.loads(path.read_bytes())
    assert isinstance(parsed, dict)
    return cast("dict[str, object]", parsed)


def _rewrite_manifest(path: Path, document: dict[str, object]) -> None:
    """Write one mutated manifest copy back to its own path, never to the repository.

    Args:
        path: Manifest path inside the copied evaluations root.
        document: Mutated manifest object to store.
    """
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _catalog_row_counts(database_path: Path) -> tuple[int, int, int]:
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


def _seed_once(database_path: Path, catalog: GoalCatalog) -> GoalCatalogSeedReceipt:
    """Seed one composed catalogue into one database through the application's adapter.

    Args:
        database_path: Database file to seed; the adapter owns the transaction it opens.
        catalog: Composed catalogue whose vocabulary is written.

    Returns:
        The receipt `seed_goal_catalog` returned, so the caller asserts on its own fields.
    """
    engine = create_sqlite_engine(database_path)
    try:
        return seed_goal_catalog(catalog, catalog_store=SqliteKnowledgeCatalog(engine))
    finally:
        engine.dispose()


def test_the_catalog_composes_three_committed_documents() -> None:
    """One load returns the seed, the graph and the templates, each through its own loader."""
    catalog = _catalog()

    assert isinstance(catalog.seed, SeedCatalog)
    assert isinstance(catalog.graph, KnowledgeGraph)
    assert isinstance(catalog.templates, GoalTemplateDocument)
    # Each document is the one its own loader reads, so the composition adds no second reader.
    node_ids = frozenset(catalog.seed.by_id)
    assert catalog.graph == load_committed_graph(node_ids=node_ids)
    assert catalog.templates == load_committed_goal_templates(node_ids=node_ids)
    assert catalog.seed == load_committed_seed()
    # The documents are joined, not merely held: every graph endpoint and every template target is
    # an identifier the composed seed carries.
    assert catalog.graph.edges and catalog.templates.templates
    for edge in catalog.graph.edges:
        assert edge.from_id in node_ids and edge.to_id in node_ids
    for template in catalog.templates.templates:
        for target in template.targets:
            assert target.skill_id in node_ids


def test_the_catalog_reports_both_document_versions_and_the_seed_version() -> None:
    """The versions object names each document's version and digest, as `/healthz` prints them."""
    catalog = _catalog()
    versions = catalog.versions()

    assert versions.graph_version == catalog.graph_version()
    assert versions.graph_version == f"graph-v{catalog.graph.version}"
    assert versions.template_version == catalog.template_version() == catalog.templates.version
    assert versions.seed_version == catalog.seed.version == SEED_VERSION
    assert versions.graph_digest == catalog.graph.digest()
    assert versions.template_digest == catalog.templates.digest()
    # The composed version string is derived from both documents, so it can only name the versions
    # this build supports while the loaders accept them.
    assert catalog.catalog_version() == GOAL_CATALOG_VERSION
    assert GOAL_CATALOG_VERSION == f"graph-v{catalog.graph.version}+templates-v1"
    # The composed digest covers all three documents, and is none of the component digests.
    combined = catalog.digest()
    assert len(combined) == 64
    assert combined not in {versions.graph_digest, versions.template_digest}


def test_the_catalog_is_accepted_only_when_both_documents_are() -> None:
    """An accepted graph with templates awaiting review is not presented as authoritative."""
    catalog = _catalog()
    assert catalog.graph.review_status is KnowledgeStatus.ACCEPTED
    assert catalog.templates.review_status is KnowledgeStatus.ACCEPTED
    assert catalog.review_status() is KnowledgeStatus.ACCEPTED

    pending_graph = GoalCatalog(
        seed=catalog.seed,
        graph=replace(catalog.graph, review_status=KnowledgeStatus.PENDING_REVIEW),
        templates=catalog.templates,
    )
    pending_templates = GoalCatalog(
        seed=catalog.seed,
        graph=catalog.graph,
        templates=replace(catalog.templates, review_status=KnowledgeStatus.PENDING_REVIEW),
    )
    rejected_graph = GoalCatalog(
        seed=catalog.seed,
        graph=replace(catalog.graph, review_status=KnowledgeStatus.REJECTED),
        templates=catalog.templates,
    )

    assert pending_graph.review_status() is KnowledgeStatus.PENDING_REVIEW
    assert pending_templates.review_status() is KnowledgeStatus.PENDING_REVIEW
    assert rejected_graph.review_status() is KnowledgeStatus.REJECTED


def test_the_catalog_exposes_prerequisites_and_template_targets() -> None:
    """The accessors answer the two questions the goal gap and the learning path ask."""
    catalog = _catalog()

    # The IDD's own worked pair, read through the composition rather than through the graph alone.
    assert "skill:concurrency-fundamentals" in catalog.prerequisites_of("skill:api-idempotency")
    assert catalog.prerequisites_of("skill:not-in-the-seed") == ()

    template = catalog.templates.templates[0]
    targets = catalog.targets_for(template.slug)
    assert targets == template.targets
    assert targets
    assert [target.skill_id for target in targets] == sorted(target.skill_id for target in targets)


def test_the_catalog_refuses_a_seed_version_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A document authored against another seed version stops the load, naming both versions."""
    # Each committed document is valid on its own, so the one disagreement no loader can catch is
    # composing them with a seed that declares another version: the probe replaces the seed load.
    later_seed = replace(load_committed_seed(), version=SEED_VERSION + 1)
    monkeypatch.setattr(goal_catalog_module, "load_committed_seed", lambda: later_seed)

    with pytest.raises(GoalCatalogError) as error:
        load_goal_catalog()

    message = str(error.value)
    assert "graph document is authored against seed version" in message
    assert f"seed version {SEED_VERSION}" in message
    assert f"version {SEED_VERSION + 1}" in message
    assert "same seed version" in message
    assert isinstance(error.value, ValueError)


def test_loading_the_catalog_writes_nothing() -> None:
    """An audit hook on `open` observes read modes only, and every document is byte-identical."""
    before = {path: path.read_bytes() for path in (SEED_PATH, GRAPH_PATH, TEMPLATES_PATH)}
    recorder = RECORDER.install()
    recorder.start()
    try:
        loaded = _catalog()
    finally:
        recorder.stop()

    opened = recorder.opens
    # The positive control: the composition really did read all three committed documents.
    for name in (SEED_FILENAME, GRAPH_FILENAME, GOAL_TEMPLATES_FILENAME):
        assert [path for path, _ in opened if path.endswith(name)]
    assert not [open_ for open_ in opened if any(flag in open_[1] for flag in WRITE_MODE_FLAGS)]
    assert loaded.catalog_version() == GOAL_CATALOG_VERSION
    assert {path: path.read_bytes() for path in before} == before


def test_loading_the_catalog_is_deterministic() -> None:
    """Two loads of the committed documents share the digest, the versions and every accessor."""
    first = _catalog()
    second = _catalog()

    assert first.digest() == second.digest()
    assert first.versions() == second.versions()
    assert first.catalog_version() == second.catalog_version()
    assert first.review_status() == second.review_status()
    # The seed digest is derived from the parsed entries, so a checkout that rewrote the seed's line
    # endings still composes to the same catalogue.
    crlf_seed = SEED_PATH.read_bytes().replace(b"\n", b"\r\n")
    assert load_goal_catalog(seed_payload=crlf_seed).digest() == first.digest()


def test_seeding_the_vocabulary_twice_adds_nothing(migrated_db_path: Path) -> None:
    """The first seed writes the reviewed vocabulary; the second is an unchanged no-op."""
    assert _catalog_row_counts(migrated_db_path) == (0, 0, 0)
    catalog = _catalog()

    first = _seed_once(migrated_db_path, catalog)
    assert first.vocabulary.outcome is CatalogWrite.WRITTEN
    assert first.vocabulary.catalog_version == catalog.seed.version
    assert first.vocabulary.entry_count == len(catalog.seed.entries)
    # The receipt composes the versions and counts the caller logs beside the adapter's own.
    assert first.versions == catalog.versions()
    assert first.review_status is catalog.review_status()
    assert first.edge_count == len(catalog.graph.edges)
    assert first.template_count == len(catalog.templates.templates)
    seeded_rows = _catalog_row_counts(migrated_db_path)
    assert seeded_rows[0] == 1
    assert seeded_rows[1] == len(catalog.seed.entries)

    second = _seed_once(migrated_db_path, catalog)
    assert second.vocabulary.outcome is CatalogWrite.UNCHANGED
    assert second.vocabulary.entry_count == first.vocabulary.entry_count
    assert second.vocabulary.alias_count == first.vocabulary.alias_count
    assert _catalog_row_counts(migrated_db_path) == seeded_rows
    # No graph or template row is written: the composed counts stay the documents' own.
    assert second.edge_count == len(catalog.graph.edges)
    assert second.template_count == len(catalog.templates.templates)


def test_seeding_a_database_without_the_catalog_schema_fails_typed(tmp_path: Path) -> None:
    """An unmigrated database fails as the adapter's own error, and the catalogue still loads."""
    database_path = tmp_path / "unmigrated.sqlite3"
    catalog = _catalog()

    with pytest.raises(OperationalError):
        _seed_once(database_path, catalog)

    # The failure is the adapter's and stays there: loading the catalogue needs no database, which
    # is what lets the start-up path answer `/healthz` after the documented skip.
    reloaded = load_goal_catalog()
    assert reloaded.digest() == catalog.digest()
    assert reloaded.catalog_version() == GOAL_CATALOG_VERSION


def test_check_fixtures_verifies_both_new_manifests(tmp_path: Path) -> None:
    """A drifted manifest copy is reported as a problem, and the committed tree stays clean."""
    # The positive control: the committed manifests verify, and both are found by the pass.
    committed = check_knowledge_document_manifests()
    assert committed.manifests == 2
    assert committed.problems == ()
    assert check_fixtures().problems == ()
    committed_graph_manifest = _manifest_path(
        EVALUATIONS_ROOT, fixtures.GRAPH_MANIFEST_FILENAME
    ).read_bytes()

    root = _copied_evaluations_root(tmp_path)
    digest_path = _manifest_path(root, fixtures.GRAPH_MANIFEST_FILENAME)
    counts_path = _manifest_path(root, fixtures.GOAL_TEMPLATES_MANIFEST_FILENAME)
    stale_digest = _manifest_document(digest_path)
    stale_digest["sha256"] = "0" * 64
    _rewrite_manifest(digest_path, stale_digest)
    # The template manifest still names the right bytes but pins a count the document contradicts,
    # which is the second drift this pass must catch.
    stale_counts = _manifest_document(counts_path)
    recorded = stale_counts["counts"]
    assert isinstance(recorded, dict)
    cast("dict[str, object]", recorded)["targets"] = 1
    _rewrite_manifest(counts_path, stale_counts)

    outcome = check_fixtures(root)

    assert outcome.status == "drift"
    assert any(
        fixtures.GRAPH_MANIFEST_FILENAME in problem and "sha256 mismatch" in problem
        for problem in outcome.problems
    )
    assert any(
        fixtures.GOAL_TEMPLATES_MANIFEST_FILENAME in problem and "targets" in problem
        for problem in outcome.problems
    )
    # The copy probe changed nothing in the repository.
    assert check_fixtures().status == "clean"
    assert (
        _manifest_path(EVALUATIONS_ROOT, fixtures.GRAPH_MANIFEST_FILENAME).read_bytes()
        == committed_graph_manifest
    )
    assert hashlib.sha256(committed_graph_manifest).hexdigest() != "0" * 64

    # A reviewed document nothing pins is drift too, so a deleted manifest is reported by name
    # rather than skipped once the copied root still holds a `manifests/` directory.
    digest_path.unlink()
    missing = check_fixtures(root)
    assert missing.status == "drift"
    assert any(
        fixtures.GRAPH_MANIFEST_FILENAME in problem and "cannot be read" in problem
        for problem in missing.problems
    )


def test_a_template_slug_the_document_does_not_carry_is_refused() -> None:
    """A slug no reviewed template carries raises a named refusal instead of an empty target set."""
    catalog = _catalog()

    with pytest.raises(KeyError, match="no reviewed goal template carries the slug"):
        catalog.template(UNKNOWN_SLUG)
    with pytest.raises(KeyError, match="no reviewed goal template carries the slug"):
        catalog.targets_for(UNKNOWN_SLUG)
    # The refusal names the slugs the document does carry, so a caller can correct the request.
    with pytest.raises(KeyError) as error:
        catalog.template(UNKNOWN_SLUG)
    assert catalog.templates.templates[0].slug in str(error.value)
