"""The `search-demo` developer command: one bounded live research run and its evidence report.

Usage:
    ROLEWARD_SEARCH_MODE=live uv run python -m roleward.dev.search [--report PATH] [--db PATH]

Plan §7.6 makes live search a bounded, free, degradable path, and card SEARCH.03 has to show it
working once rather than assert it: one synthetic objective with a missing facet is prepared through
`prepare_source_pack` in `live` mode, the configured free provider family finds public pages, the
safe extractor pins one, and the pack either cites an exact indexed passage or reports honestly that
it is limited. This module is that command and the report it records.

Why a module of its own
-----------------------
`roleward.dev.cli` owns the offline developer commands and the live model smoke, and neither is
this card's allowlist. `search-demo` therefore has its own entry point, so
`python -m roleward.dev.search` is a complete command and no other command's behaviour changes.
It opens one SQLite database, which is a private temporary file unless `--db` names one, seeds the
synthetic owner and journey, and prepares exactly one pack version.

The bounds, in the order they bite
----------------------------------
The run is the request's `ResearchBudget`, narrowed by the operator's settings and never widened:

* at most `min(ROLEWARD_SEARCH_MAX_QUERIES_PER_RUN, 3)` public queries, each a facet label, which is
  inside D-24's nine-queries-per-run ceiling and inside the port's three-topic cap;
* at most `min(ROLEWARD_SEARCH_MAX_RESULTS_PER_QUERY, 10)` results per query;
* at most `min(ROLEWARD_SEARCH_MAX_SOURCES_PER_TOPIC, 5)` fetched sources, each at most
  `min(ROLEWARD_SEARCH_MAX_SOURCE_BYTES, 2 MiB)` and at most
  `min(ROLEWARD_SEARCH_TIMEOUT_SECONDS, 30)` seconds;
* at most `min(ROLEWARD_SEARCH_MAX_RETRIES, 1)` transient retry inside the extractor.

Nothing loops on failure. A rate limit, an exhausted quota, a transport failure or a refused fetch
is recorded with its closed reason and the run stops there, because a limited result reported
honestly is this card's pass condition and a retry loop would spend a provider's free allowance to
hide a real outcome.

What the report records, and what it never records
--------------------------------------------------
The report is one JSON object: the synthetic objective's public text, the derived facets and their
coverage, the pack identifier, version and status, the per-source cards with their rights state,
every discovered hit (provider, query, rank, title, canonical URL), every refusal with its closed
reason, the citation's exact span and excerpt when one exists, the run's error states and the
counts. It holds no credential: this module never receives the search key, because the provider
adapter owns it, and `Settings` renders it masked. It holds no private content either: the objective
is synthetic, and the query plan is the request's public facet labels. The report is generated, so
the evidence file is written by a run and never edited by hand.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final
from uuid import uuid7

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, insert, select

from roleward.adapters.extract.html import SafeHtmlExtractor
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS
from roleward.adapters.search import build_search_provider
from roleward.api.settings import SearchMode, SearchProvider, Settings, load_settings
from roleward.engine.contracts.ids import ActivityId, PlanId, SourceId
from roleward.engine.contracts.notebook import (
    LessonSourcePackStatus,
    ResearchBudget,
    ResearchRun,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import PassageRecord
from roleward.engine.runtime.notebook import (
    DiscoveredHit,
    DiscoveryRefusal,
    EvaluatedSource,
    LivePackResearch,
    PackPreparationRequest,
    PackSearchMode,
    SourceCard,
    SourcePackPreparation,
    prepare_source_pack,
    resolve_pack_search_mode,
)

_LOGGER = logging.getLogger("roleward.dev.search")

#: Report schema marker, so a reader can tell which command produced the file.
REPORT_SCHEMA: Final[str] = "search-demo:v1"

#: Alembic configuration, resolved from this file so no working directory is assumed. The
#: expression matches `roleward.dev.cli`; this module does not import that one, because the CLI
#: pulls the whole application factory in and a search smoke needs no transport.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: Synthetic owner and journey the demo writes into. Both are literals, so two runs of the same
#: database reuse one principal instead of inventing a new one.
DEMO_OWNER: Final[str] = "owner-search-demo"
DEMO_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000e1"
DEMO_PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-0000000000e2"
DEMO_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-0000000000e3"

#: Ceilings the command never crosses, whatever the settings ask for (D-24; card SEARCH.03).
MAX_DEMO_QUERIES: Final[int] = 3
MAX_DEMO_RESULTS_PER_QUERY: Final[int] = 10
MAX_DEMO_FETCHED_SOURCES: Final[int] = 5
MAX_DEMO_SOURCE_BYTES: Final[int] = 2 * 1024 * 1024
MAX_DEMO_FETCH_SECONDS: Final[int] = 30
MAX_DEMO_RETRIES: Final[int] = 1

#: Exit status of a run that completed: a `ready` pack, or an honestly `limited` one.
EXIT_OK: Final[int] = 0

#: Exit status of a run that was refused before any request existed.
EXIT_REFUSED: Final[int] = 2

#: Safe text a run outside live mode reports.
FIXTURE_MODE_REASON: Final[str] = (
    "the search demo runs only in live mode; set ROLEWARD_SEARCH_MODE=live so the run can fetch a "
    "public source instead of reporting the fixture corpus as a live one"
)

#: Safe text a live run whose configured family needs a credential it was not given reports.
UNCONFIGURED_FAMILY_REASON: Final[str] = (
    "the configured search family needs a credential that is not set, so no request is made"
)


@dataclass(frozen=True, slots=True)
class SearchDemoConfig:
    """What one `search-demo` invocation was asked to do.

    Attributes:
        report_path: File to write the JSON report to, or `None` to print it only.
        database_path: Database to prepare the pack in, or `None` for a private temporary file.
            A named database keeps its sources and packs between runs, which is what a developer
            inspects; the demo's own evidence run uses the temporary default.
    """

    report_path: Path | None = None
    database_path: Path | None = None


@dataclass(frozen=True, slots=True)
class DemoLimits:
    """The bounds one demo run was given, recorded so a reader can check it stayed inside them.

    Attributes:
        queries: Most public queries the run may issue.
        results_per_query: Most results each query may keep.
        fetched_sources: Most sources the run may fetch and extract.
        source_bytes: Byte ceiling of one extracted source.
        fetch_seconds: Wall-clock ceiling of one fetch.
        transient_retries: Transient retries one fetch may make.
    """

    queries: int
    results_per_query: int
    fetched_sources: int
    source_bytes: int
    fetch_seconds: int
    transient_retries: int

    def as_summary(self) -> dict[str, object]:
        """Render the bounds as the JSON object the report carries.

        Returns:
            One object per ceiling, named after the budget field it bounds.
        """
        return {
            "queries": self.queries,
            "results_per_query": self.results_per_query,
            "fetched_sources": self.fetched_sources,
            "source_bytes": self.source_bytes,
            "fetch_seconds": self.fetch_seconds,
            "transient_retries": self.transient_retries,
        }


@dataclass(frozen=True, slots=True)
class DemoCitation:
    """One exact indexed passage the pack selected, with the offsets that make it checkable.

    Attributes:
        snapshot_id: `source:<uuid7>` snapshot the passage belongs to.
        passage_id: `span:<uuid7>` identifier the derived index allocated.
        span_start: Zero-based code-point offset of the first excerpt character.
        span_end: Exclusive end offset.
        locator: Display locator of the passage.
        excerpt: Exactly `source_text[span_start:span_end]`.
        exact: True when the excerpt equals the stored passage text, which is the citation's whole
            claim: the span addresses the passage and nothing was retyped.
    """

    snapshot_id: str
    passage_id: str
    span_start: int
    span_end: int
    locator: str
    excerpt: str
    exact: bool

    def as_summary(self) -> dict[str, object]:
        """Render the citation as the JSON object the report carries.

        Returns:
            The identity, the offsets, the locator and the exact excerpt.
        """
        return {
            "snapshot_id": self.snapshot_id,
            "passage_id": self.passage_id,
            "span_start": self.span_start,
            "span_end": self.span_end,
            "locator": self.locator,
            "excerpt": self.excerpt,
            "exact": self.exact,
        }


@dataclass(frozen=True, slots=True)
class DemoSourceCard:
    """One evaluated source as the report publishes it: identity, rights, decision and provenance.

    Attributes:
        source: The evaluated card the preparation returned.
    """

    source: EvaluatedSource

    def as_summary(self) -> dict[str, object]:
        """Render one card as the JSON object the report carries.

        Returns:
            The snapshot identity and metadata, the card state, the evaluation decision and reasons,
            and the discovery provenance when the card came from this run's search. No passage text
            and no credential is included.
        """
        snapshot = self.source.snapshot
        provenance = self.source.provenance
        return {
            "snapshot_id": snapshot.id,
            "version": snapshot.version,
            "title": snapshot.title,
            "publisher": snapshot.publisher,
            "locator": snapshot.locator,
            "applicability": snapshot.applicability,
            "retrieved_at": snapshot.fetched_at.isoformat(),
            "access_state": snapshot.access_state.value,
            "reuse_policy": snapshot.reuse_policy.value,
            "extraction_status": snapshot.extraction_status,
            "card": self.source.card.value,
            "stored": self.source.stored,
            "excerpt_available": self.source.excerpt_available,
            "authority": self.source.evaluation.authority.value,
            "decision": self.source.evaluation.decision.value,
            "relevance": self.source.evaluation.relevance,
            "licence_review": self.source.evaluation.licence_review_evidence,
            "reasons": list(self.source.evaluation.reasons),
            "coverage_passage_ids": list(self.source.coverage_passage_ids),
            "provider": None if provenance is None else provenance.provider,
            "family": None if provenance is None else provenance.family,
            "query": None if provenance is None else provenance.query,
            "rank": None if provenance is None else provenance.rank,
            "canonical_url": None if provenance is None else provenance.canonical_url,
        }


@dataclass(frozen=True, slots=True)
class SearchDemoReport:
    """One `search-demo` run's report: public facts, closed states and no secret.

    Attributes:
        outcome: `ready` when the pack covers every facet, `limited` when it honestly does not, and
            `refused` when the run never reached a provider.
        reason: Safe explanation of a limited or refused outcome, or `None` for a ready pack.
        search_mode: Mode the run was prepared under; always `live` for anything but a refusal.
        provider_family: Configured search family, for example `free_composite`.
        objective_id: Synthetic objective the demo prepared a pack for.
        objective_version: Version of that objective.
        facets: Pairs of facet label and coverage state, in derivation order.
        pack_id: Identifier of the pack version the run wrote, or `None` when it was refused.
        pack_version: Version of that pack, or `None`.
        pack_status: `ready`, `limited` or `blocked`, or `None` when it was refused.
        reasons: The pack's own reasons for a non-ready status, in pack order.
        run: The research run's provenance, or `None`.
        sources: Every card the preparation evaluated.
        discoveries: Every hit the run saw, fetched or not.
        refusals: Every query or fetch the run could not turn into a source.
        citation: The one exact selected citation the demo found, or `None`.
        limits: The bounds the run was given.
    """

    outcome: str
    reason: str | None
    search_mode: str
    provider_family: str
    objective_id: str
    objective_version: int
    facets: tuple[tuple[str, str], ...]
    pack_id: str | None
    pack_version: int | None
    pack_status: str | None
    reasons: tuple[str, ...]
    run: ResearchRun | None
    sources: tuple[DemoSourceCard, ...]
    discoveries: tuple[DiscoveredHit, ...]
    refusals: tuple[DiscoveryRefusal, ...]
    citation: DemoCitation | None
    limits: DemoLimits

    def as_summary(self) -> dict[str, object]:
        """Render the report as the JSON object the command prints and can write to a file.

        Returns:
            The report's own fields as JSON-compatible values, with the generated counts a reader
            checks first: what was discovered, fetched, captured, selected and cited. The object is
            sorted when it is serialised, so two reports of one run differ only in the values a run
            legitimately varies.
        """
        captured = sum(1 for card in self.sources if card.source.stored)
        fetched = sum(1 for hit in self.discoveries if hit.fetched)
        return {
            "schema": REPORT_SCHEMA,
            "outcome": self.outcome,
            "reason": self.reason,
            "search_mode": self.search_mode,
            "provider_family": self.provider_family,
            "objective": {
                "id": self.objective_id,
                "version": self.objective_version,
            },
            "facets": [{"label": label, "status": status} for label, status in self.facets],
            "pack": {
                "id": self.pack_id,
                "version": self.pack_version,
                "status": self.pack_status,
                "reasons": list(self.reasons),
            },
            "research_run": None if self.run is None else _run_summary(self.run),
            "counts": {
                "queries": 0 if self.run is None else len(self.run.queries),
                "discovered": len(self.discoveries),
                "fetched": fetched,
                "captured": captured,
                "selected": sum(
                    1
                    for card in self.sources
                    if card.source.card in (SourceCard.LIVE, SourceCard.SELECTED)
                ),
                "refusals": len(self.refusals),
                "citation_exact": None if self.citation is None else self.citation.exact,
            },
            "limits": self.limits.as_summary(),
            "sources": [card.as_summary() for card in self.sources],
            "discoveries": [_hit_summary(hit) for hit in self.discoveries],
            "refusals": [_refusal_summary(refusal) for refusal in self.refusals],
            "citation": None if self.citation is None else self.citation.as_summary(),
        }


def demo_objective() -> LearningObjective:
    """Build the one synthetic objective the demo prepares a pack for.

    The objective is public curriculum text about HTTP retry policy and names no learner, employer,
    CV or note. Its two evidence criteria are the two facets coverage is measured against: one the
    free public providers answer well, and one that is deliberately narrower, so the report shows
    either real coverage or an honest unresolved label.

    Returns:
        The validated objective, at version 1, with two observable evidence criteria.
    """
    return LearningObjective(
        id="objective:http-retry-resilience",
        target_id="skill:http-retry-policy",
        observable_action=(
            "Design a client retry policy that backs off exponentially with jitter and repeats "
            "only idempotent requests"
        ),
        essential=True,
        evidence_criteria=(
            "Explains exponential backoff with jitter for retry delays",
            "States that a client retries only idempotent requests",
        ),
        version=1,
    )


def demo_budget(settings: Settings) -> ResearchBudget:
    """Narrow the run budget to the demo's own ceilings and the operator's settings.

    Args:
        settings: Validated server settings; only its bounded search numbers are read.

    Returns:
        The budget each field takes as the smaller of the operator's setting and the card's hard
        ceiling, so a widened setting cannot widen the demo past D-24.
    """
    return ResearchBudget(
        max_queries=max(1, min(settings.search_max_queries_per_run, MAX_DEMO_QUERIES)),
        max_results_per_query=max(
            1, min(settings.search_max_results_per_query, MAX_DEMO_RESULTS_PER_QUERY)
        ),
        max_fetched_sources=max(
            1, min(settings.search_max_sources_per_topic, MAX_DEMO_FETCHED_SOURCES)
        ),
        max_missing_topics=max(1, min(settings.search_max_queries_per_run, MAX_DEMO_QUERIES)),
        max_extracted_bytes_per_source=max(
            1, min(settings.search_max_source_bytes, MAX_DEMO_SOURCE_BYTES)
        ),
        max_fetch_seconds=max(1, min(settings.search_timeout_seconds, MAX_DEMO_FETCH_SECONDS)),
    )


def demo_limits(budget: ResearchBudget, settings: Settings) -> DemoLimits:
    """Render the bounds a run was given, as the report records them.

    Args:
        budget: The narrowed research budget the run was prepared with.
        settings: Validated settings, read only for the configured transient retry count.

    Returns:
        The limits, with the retry count clamped to the card's one permitted retry.
    """
    return DemoLimits(
        queries=budget.max_queries,
        results_per_query=budget.max_results_per_query,
        fetched_sources=budget.max_fetched_sources,
        source_bytes=budget.max_extracted_bytes_per_source,
        fetch_seconds=budget.max_fetch_seconds,
        transient_retries=max(0, min(settings.search_max_retries, MAX_DEMO_RETRIES)),
    )


def run_search_demo(config: SearchDemoConfig) -> SearchDemoReport:
    """Prepare one live pack and return the report of what happened.

    The run makes at most the bounded requests the budget allows and nothing else: no model call, no
    retry loop and no second preparation. A refused configuration returns a `refused` report without
    contacting a provider; a provider or extraction outcome that produces no coverage returns a
    `limited` report with the closed reason.

    Args:
        config: Report destination and optional database path.

    Returns:
        The report. It is complete for a `ready` pack, honest for a `limited` one, and explicit
        about the reason for a `refused` one.

    Raises:
        SettingsError: If the process settings are unusable. The message names settings only.
        SQLAlchemyError: If the database cannot be migrated, seeded or read.
    """
    settings = load_settings()
    budget = demo_budget(settings)
    limits = demo_limits(budget, settings)
    if settings.search_mode is not SearchMode.LIVE:
        return _refused_report(
            reason=FIXTURE_MODE_REASON,
            provider_family=settings.search_provider.value,
            limits=limits,
        )
    mode = resolve_pack_search_mode(settings.search_mode.value)
    provider = build_search_provider(
        settings.search_provider.value,
        api_key=settings.search_api_key,
        timeout_seconds=min(settings.search_timeout_seconds, MAX_DEMO_FETCH_SECONDS),
    )
    if provider is None:
        return _refused_report(
            reason=UNCONFIGURED_FAMILY_REASON,
            provider_family=settings.search_provider.value,
            limits=limits,
        )
    extractor = SafeHtmlExtractor(
        timeout_seconds=budget.max_fetch_seconds,
        max_source_bytes=budget.max_extracted_bytes_per_source,
        max_retries=limits.transient_retries,
        allow_brave=settings.search_provider is SearchProvider.BRAVE,
    )
    research = LivePackResearch(
        provider=provider,
        extractor=extractor,
        new_source_id=lambda: f"source:{uuid7()}",
        applicability="version-independent",
    )
    if config.database_path is not None:
        return _prepare_live(
            database_path=config.database_path,
            research=research,
            mode=mode,
            budget=budget,
            limits=limits,
            provider_family=provider.name.value,
        )
    with TemporaryDirectory(prefix="roleward-search-demo-") as root:
        return _prepare_live(
            database_path=Path(root) / "search-demo.sqlite3",
            research=research,
            mode=mode,
            budget=budget,
            limits=limits,
            provider_family=provider.name.value,
        )


def write_report(report: SearchDemoReport, path: Path) -> None:
    """Write one report's JSON summary to a file as the command's durable evidence.

    Args:
        report: The report to serialise.
        path: Destination file; its parent directory is created first.

    The file is generated: sorted keys, two-space indent, UTF-8 and exactly one trailing newline, so
    a reader can diff two runs and the committed evidence was produced by the command rather than
    edited by hand.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # `newline=""` keeps the trailing newline the only one written: the report is a committed
    # artefact under `.gitattributes`' LF rule, and a Windows checkout must not turn it into CRLF.
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(json.dumps(report.as_summary(), indent=2, sort_keys=True) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the `search-demo` command and report its outcome.

    Args:
        argv: Arguments after the module name, or `None` to read `sys.argv[1:]`.

    Returns:
        `0` when the run produced a ready or honestly limited report, `2` when it was refused before
        contacting a provider, and argparse's own status for an invalid command line.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    arguments = _build_parser().parse_args(argv)
    report = run_search_demo(
        SearchDemoConfig(
            report_path=arguments.report,
            database_path=arguments.db,
        )
    )
    if arguments.report is not None:
        write_report(report, arguments.report)
    print(json.dumps(report.as_summary(), sort_keys=True))
    _LOGGER.info(
        "search_demo.report outcome=%s provider=%s citation=%s",
        report.outcome,
        report.provider_family,
        "none" if report.citation is None else "exact",
    )
    return EXIT_OK if report.outcome != "refused" else EXIT_REFUSED


def _build_parser() -> argparse.ArgumentParser:
    """Build the command's argument parser.

    Returns:
        A parser with the report and database options and no positional arguments.
    """
    parser = argparse.ArgumentParser(
        prog="roleward.dev.search",
        description=(
            "Run one bounded live source search for a synthetic objective and record what it found."
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        metavar="PATH",
        help="write the JSON report to this file instead of printing it only",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        metavar="PATH",
        help="prepare the pack in this database instead of a private temporary file",
    )
    return parser


def _prepare_live(
    *,
    database_path: Path,
    research: LivePackResearch,
    mode: PackSearchMode,
    budget: ResearchBudget,
    limits: DemoLimits,
    provider_family: str,
) -> SearchDemoReport:
    """Open one database, prepare one pack version and build the report.

    Args:
        database_path: SQLite file to migrate, seed and prepare in.
        research: The configured live research adapter.
        mode: Resolved search mode, always `live` here.
        budget: Narrowed research budget.
        limits: Bounds as the report records them.
        provider_family: Configured provider family name.

    Returns:
        The report of the one preparation this command makes.
    """
    _migrate_to_head(database_path)
    engine = create_sqlite_engine(database_path)
    try:
        scope = _seed_scope(engine)
        library = SqliteNotebookLibrary(engine)
        index = SqlitePassageIndex(engine)
        objective = demo_objective()
        request = PackPreparationRequest(
            plan_id=DEMO_PLAN,
            plan_version=1,
            activity_id=DEMO_ACTIVITY,
            objective=objective,
            domain_hints=("backend",),
            budget=budget,
        )
        preparation = prepare_source_pack(
            scope,
            request,
            library=library,
            index=index,
            clock=lambda: datetime.now(UTC),
            new_pack_id=lambda: _mint("pack:"),
            new_run_id=lambda: _mint("run:"),
            search_mode=mode,
            live_research=research,
        )
        source_texts = {record.snapshot.id: record.text for record in library.source_records(scope)}
        passages = _coverage_passages(preparation, index=index, scope=scope)
        return build_report(
            preparation=preparation,
            source_texts=source_texts,
            passages=passages,
            provider_family=provider_family,
            limits=limits,
        )
    finally:
        # Disposing first releases the file and its WAL sidecar, which a temporary directory needs
        # before it can be removed on every platform.
        engine.dispose()


def build_report(
    *,
    preparation: SourcePackPreparation,
    source_texts: Mapping[SourceId, str],
    passages: Mapping[str, PassageRecord],
    provider_family: str,
    limits: DemoLimits,
) -> SearchDemoReport:
    """Turn one finished preparation into the report the command records.

    It is a pure function of the preparation and the stored text it names, so the offline suite can
    prove the report's shape, its citation arithmetic and the absence of a credential without a
    socket.

    Args:
        preparation: Result of the one `prepare_source_pack` call.
        source_texts: Stored source text keyed by snapshot identifier.
        passages: Coverage passages keyed by `span:<uuid7>` identifier.
        provider_family: Configured provider family name.
        limits: Bounds the run was given.

    Returns:
        The report, with an exact citation when the pack selected at least one passage and an honest
        limited outcome with its reasons otherwise.
    """
    cards = tuple(DemoSourceCard(source) for source in preparation.sources)
    citation = _citation(preparation, source_texts=source_texts, passages=passages)
    ready = preparation.pack.status is LessonSourcePackStatus.READY
    reason: str | None = None
    if not ready:
        reason = " ".join(preparation.pack.reasons)
        if not reason:
            reason = (
                "no permitted indexed passage covered every derived facet, so the pack is "
                f"{preparation.pack.status.value} and the unresolved facets stay named"
            )
    return SearchDemoReport(
        outcome="ready" if ready else "limited",
        reason=reason,
        search_mode=preparation.search_mode.value,
        provider_family=provider_family,
        objective_id=preparation.pack.objective_id,
        objective_version=preparation.pack.objective_version,
        facets=tuple(
            (entry.facet, entry.status.value) for entry in preparation.pack.coverage.facets
        ),
        pack_id=preparation.pack.id,
        pack_version=preparation.pack.version,
        pack_status=preparation.pack.status.value,
        reasons=tuple(preparation.pack.reasons),
        run=preparation.research_run,
        sources=cards,
        discoveries=preparation.discoveries,
        refusals=preparation.refusals,
        citation=citation,
        limits=limits,
    )


def _refused_report(*, reason: str, provider_family: str, limits: DemoLimits) -> SearchDemoReport:
    """Build the report of a run that was refused before any request existed.

    Args:
        reason: Safe explanation of the refusal.
        provider_family: Configured provider family name, recorded for the reader.
        limits: Bounds the run would have had.

    Returns:
        A report with the `refused` outcome, no pack and no discovery, so a reader sees that nothing
        was fetched rather than an empty successful run.
    """
    objective = demo_objective()
    return SearchDemoReport(
        outcome="refused",
        reason=reason,
        search_mode=PackSearchMode.FIXTURE.value,
        provider_family=provider_family,
        objective_id=objective.id,
        objective_version=objective.version,
        facets=(),
        pack_id=None,
        pack_version=None,
        pack_status=None,
        reasons=(),
        run=None,
        sources=(),
        discoveries=(),
        refusals=(),
        citation=None,
        limits=limits,
    )


def _coverage_passages(
    preparation: SourcePackPreparation, *, index: SqlitePassageIndex, scope: Scope
) -> dict[str, PassageRecord]:
    """Read every coverage passage the preparation names, inside the caller's scope.

    Args:
        preparation: Finished preparation whose cards cite indexed passages.
        index: Derived passage index the pack read through.
        scope: Owner and journey the passages are scoped to.

    Returns:
        The passages keyed by `span:<uuid7>` identifier, read through the scope-filtered statement
        so a passage that is no longer current is simply absent.
    """
    passages: dict[str, PassageRecord] = {}
    for source in preparation.sources:
        for passage_id in source.coverage_passage_ids:
            if passage_id in passages:
                continue
            passages[passage_id] = index.read(scope, passage_id)
    return passages


def _citation(
    preparation: SourcePackPreparation,
    *,
    source_texts: Mapping[SourceId, str],
    passages: Mapping[str, PassageRecord],
) -> DemoCitation | None:
    """Pick the one exact citation the demo shows and prove its span addresses its text.

    Args:
        preparation: Finished preparation whose cards cite indexed passages.
        source_texts: Stored source text keyed by snapshot identifier.
        passages: Coverage passages keyed by `span:<uuid7>` identifier.

    Returns:
        The first selected card's first coverage passage with the excerpt sliced from the stored
        text, or `None` when the pack selected no passage. `exact` is the slice comparison, so a
        report can never claim a citation whose offsets do not address its text.
    """
    for source in sorted(preparation.sources, key=lambda card: card.snapshot.id):
        if source.card is not SourceCard.LIVE or not source.coverage_passage_ids:
            continue
        passage = passages.get(source.coverage_passage_ids[0])
        text = source_texts.get(source.snapshot.id)
        if passage is None or text is None:
            continue
        excerpt = text[passage.span_start : passage.span_end]
        return DemoCitation(
            snapshot_id=passage.source_id,
            passage_id=passage.passage_id,
            span_start=passage.span_start,
            span_end=passage.span_end,
            locator=passage.locator,
            excerpt=excerpt,
            exact=excerpt == passage.text,
        )
    return None


def _run_summary(run: ResearchRun) -> dict[str, object]:
    """Render one research run as the JSON object the report carries.

    Args:
        run: The run the preparation made.

    Returns:
        Identity, provider, approved queries, recoverable states and the usage flag. The usage is
        `unknown` because a search response reports no token or cost figure (T30).
    """
    return {
        "id": run.id,
        "provider": run.provider,
        "objective_id": run.objective_id,
        "objective_version": run.objective_version,
        "queries": list(run.queries),
        "public_scope": run.public_scope,
        "error_states": [state.value for state in run.error_states],
        "usage_unknown": run.usage.unknown,
    }


def _hit_summary(hit: DiscoveredHit) -> dict[str, object]:
    """Render one discovered hit as the JSON object the report carries.

    Args:
        hit: The hit the run saw.

    Returns:
        The provider, family, public query, rank, title, canonical URL, authority hint and whether
        the preparation fetched it.
    """
    return {
        "provider": hit.provider,
        "family": hit.family,
        "query": hit.query,
        "rank": hit.rank,
        "title": hit.title,
        "canonical_url": hit.canonical_url,
        "authority": hit.authority.value,
        "fetched": hit.fetched,
    }


def _refusal_summary(refusal: DiscoveryRefusal) -> dict[str, object]:
    """Render one refusal as the JSON object the report carries.

    Args:
        refusal: The refusal the run recorded.

    Returns:
        The provider, family, public query, canonical locator when there was one, the closed reason
        and the safe detail sentence.
    """
    return {
        "provider": refusal.provider,
        "family": refusal.family,
        "query": refusal.query,
        "canonical_url": refusal.canonical_url,
        "reason": refusal.reason,
        "detail": refusal.detail,
    }


def _mint(prefix: str) -> str:
    """Mint one application-owned instance identifier for the demo's own records.

    Args:
        prefix: D-04 prefix the identifier must carry, for example `pack:`.

    Returns:
        The prefixed UUID7 identifier. Identity is minted here, at the command's boundary, so no
        engine operation invents one.
    """
    return f"{prefix}{uuid7()}"


def _seed_scope(engine: Engine) -> Scope:
    """Seed the demo's synthetic owner and journey, then return the journey-scoped authorisation.

    Args:
        engine: Engine on the migrated database.

    Returns:
        The scope every store, index and preparation call takes first.
    """
    timestamp = datetime.now(UTC).isoformat()
    with engine.begin() as connection:
        owner = connection.execute(
            select(OWNERS.c.owner_id).where(OWNERS.c.owner_id == DEMO_OWNER)
        ).first()
        if owner is None:
            connection.execute(insert(OWNERS).values(owner_id=DEMO_OWNER, created_at=timestamp))
        journey = connection.execute(
            select(JOURNEYS.c.journey_id).where(JOURNEYS.c.journey_id == DEMO_JOURNEY)
        ).first()
        if journey is None:
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=DEMO_JOURNEY,
                    owner_id=DEMO_OWNER,
                    mode="career_transition",
                    status="active",
                    title="Synthetic search demo journey",
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=timestamp,
                    version=1,
                )
            )
    return Scope(owner_id=DEMO_OWNER, journey_id=DEMO_JOURNEY)


@contextmanager
def _database_selected(database_path: Path) -> Generator[None]:
    """Point the Alembic environment at one database for the duration of a call.

    Args:
        database_path: Database the migration should run against.

    Yields:
        Control while `ROLEWARD_DB_PATH` names `database_path`. The variable is restored afterwards,
        including when the migration raises, so a developer's exported path is never left pointing
        at the demo's database.
    """
    previous = os.environ.get(DATABASE_PATH_ENV)
    os.environ[DATABASE_PATH_ENV] = str(database_path)
    try:
        yield
    finally:
        if previous is None:
            del os.environ[DATABASE_PATH_ENV]
        else:
            os.environ[DATABASE_PATH_ENV] = previous


def _migrate_to_head(database_path: Path) -> None:
    """Apply every migration to one database, creating its parent directory first.

    Args:
        database_path: Database file to migrate. A second run on a migrated file is a no-op, so a
            developer can point `--db` at one file repeatedly.
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    config = Config(str(ALEMBIC_CONFIG_PATH))
    with _database_selected(database_path):
        command.upgrade(config, "head")


if __name__ == "__main__":
    raise SystemExit(main())
