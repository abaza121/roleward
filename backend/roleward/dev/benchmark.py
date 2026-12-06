"""The offline grounding benchmark: eight metrics over the seven dimensions of plan §10.

Plan §10.2, plan §11.2 and exit criterion 14 ask for one reproducible measurement of the offline
pipeline instead of an argument: requirement extraction, requirement provenance, retrieval recall@5,
citation structural validity, citation support, plan feasibility, assessment agreement and critical
false passes. This module is that measurement. `python -m roleward.dev.benchmark --report PATH`
writes one `BenchmarkReport`, and every figure in it carries a numerator, a denominator, the
or engine entry point it was measured from, and the cases that failed.

What makes the numbers reproducible
-----------------------------------
The run is deterministic and offline. It reads the verified scenario and corpus through
`roleward.dev.fixtures`, drives the real passage index, the real retrieval entry
(`roleward.engine.runtime.notebook.retrieve_passages`), the real citation validator
(`roleward.engine.library.citations.validate_citation`), the real scheduler
(`roleward.engine.runtime.planning.schedule_plan`) and the real published aggregate rule
(`roleward.engine.contracts.assessment.aggregate_criterion_results`), all over a migrated temporary
SQLite database that is deleted afterwards. It opens no socket, calls no provider, reads no model
consults no clock beyond the `now` the caller injects, so the same corpus yields the same report.
Where an engine entry point cannot be reached without an application surface, requirement extraction
runs through the extraction runner and a gateway, the metric is measured over the committed
the prompt is bound to, and `Metric.source` names that artefact. An artefact measurement is never
described as a model run.

Reviewed and pending labels are reported separately
--------------------------------------------------
Every reviewed or pending statement the expectation document under `evaluations/benchmark/` makes is
one label, and `BenchmarkReport.labels` counts the reviewed ones and the pending ones apart. A
pending label is measured all the same, so no figure depends on a review status; the count is what
tells a reader how much of the report rests on a settled judgement. A label whose recorded
expectation disagrees with a published rule stays pending until a reviewer settles it, and the
disagreement is reported as a named failure instead of being edited away.

A failed case stays in the denominator
--------------------------------------
Every metric counts opportunities before outcomes. A requirement the analysis missed, a requirement
it invented, a question no passage recalled, a citation that did not resolve, a plan week that
overran its availability, a case whose scripted judgement differs from the reviewed expectation, and
a case the judge passed although a required criterion failed, are each named in `Metric.failures`
**and** counted in the denominator, so removing a failing case can never lift a rate. A metric with
no opportunity at all reports `denominator == 0`, `rate() is None` and `measured() is False`; it is
never reported as zero, and a rate of zero is never reported as unmeasured.

Cost and latency are unmeasured, and the report says so
------------------------------------------------------
No provider is called, so there is no token cost and no request latency to observe.
`BenchmarkReport.cost` and `BenchmarkReport.latency` carry `measured: False` plus the reason, rather
than a zero a reader could mistake for a measured figure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal, Self, cast

from alembic import command
from alembic.config import Config
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Engine, insert

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS
from roleward.dev import fixtures
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    aggregate_criterion_results,
)
from roleward.engine.contracts.enums import RubricOutcome
from roleward.engine.contracts.ids import ActivityId
from roleward.engine.contracts.journey import JourneyConstraints
from roleward.engine.contracts.notebook import (
    Citation,
    CitationSupportStatus,
    CitationValidationState,
    LessonSourcePack,
)
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanInputKind,
    PlanInputVersion,
    PlanProposal,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSnapshot, normalise_source_text
from roleward.engine.library.citations import validate_citation
from roleward.engine.ports.passages import MAX_SEARCH_LIMIT, PassageQuery, PassageRecord
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.notebook import RetrievalRequest, retrieve_passages
from roleward.engine.runtime.planning import (
    ActivityCandidate,
    ObjectiveCandidate,
    ScheduleRequest,
    schedule_plan,
)

#: The scenario whose corpus the benchmark measures when the caller names none.
DEFAULT_SCENARIO: Final[str] = "i2-i4"

#: Directory under the evaluations root that holds the benchmark expectation set.
BENCHMARK_DIRECTORY: Final[str] = "benchmark"

#: Manifest that pins the bytes of every file in :data:`BENCHMARK_DIRECTORY`.
BENCHMARK_MANIFEST: Final[str] = "manifest.v1.json"

#: Suffix an expectation document carries, so a second format needs a new file.
EXPECTATIONS_SUFFIX: Final[str] = ".expectations.v1.json"

#: Document type an expectation document must declare.
EXPECTATIONS_FORMAT: Final[Literal["roleward.grounding-benchmark-expectations"]] = (
    "roleward.grounding-benchmark-expectations"
)

#: The only expectation-document version this harness understands.
EXPECTATIONS_VERSION: Final[Literal[1]] = 1

#: Reading depth the retrieval metric scores; LKRES §10 names the top five.
TOP_K: Final[int] = 5

#: Requirement basis of an item inferred by the analysis rather than stated by the employer.
EXPLICIT_BASIS: Final[str] = "explicit"

#: Requirement basis of an item the analysis inferred, which must state no employer span.
INFERRED_BASIS: Final[str] = "inferred"

#: A citation support judgement that says the passage entails the claim.
SUPPORTED: Final[str] = CitationSupportStatus.SUPPORTED.value

#: An assessment outcome that is a full pass; anything lower is progress or a failure, not a pass.
PASSING_OUTCOME: Final[str] = RubricOutcome.MET.value

#: The two review states one label may carry.
REVIEWED: Final[str] = "reviewed"

#: A label no reviewer has settled yet.
PENDING: Final[str] = "pending"

#: Decimal places a reported rate keeps, so two runs of the same input print the same figure.
RATE_DECIMALS: Final[int] = 4

#: Exit code of a run that produced its report, whatever the figures say about the pipeline.
EXIT_OK: Final[int] = 0

#: Exit code of a run that could not measure at all: an unreadable corpus or an unwritable path.
EXIT_INTERNAL_ERROR: Final[int] = 1

#: Why the report carries no cost figure: this harness never calls a provider.
COST_REASON: Final[str] = "offline fixture corpus; no provider call"

#: Why the report carries no latency figure: no request was made, so none was observed.
LATENCY_REASON: Final[str] = (
    "offline fixture corpus; no provider request was made, so no latency was observed"
)

#: Metric name of requirement extraction: agreement over the union of both requirement sets.
METRIC_REQUIREMENT_EXTRACTION: Final[str] = "requirement_extraction.agreement"

#: Metric name of the share of extracted requirements that carry exact provenance.
METRIC_PROVENANCE_COVERAGE: Final[str] = "requirement_provenance.coverage"

#: Metric name of retrieval recall over the top five passages of each labelled question.
METRIC_RETRIEVAL_RECALL: Final[str] = "retrieval.recall_at_5"

#: Metric name of citations whose structural verdict matches the reviewed expectation.
METRIC_CITATION_STRUCTURE: Final[str] = "citation.structural_validity"

#: Metric name of the share of judged citations a reviewer records as supported.
METRIC_CITATION_SUPPORT: Final[str] = "citation.support"

#: Metric name of plan weeks whose planned minutes fit the journey's declared availability.
METRIC_PLAN_FEASIBILITY: Final[str] = "plan.feasibility"

#: Metric name of cases whose scripted judgement matches the reviewed expected outcome.
METRIC_ASSESSMENT_AGREEMENT: Final[str] = "assessment.agreement"

#: Metric name of the share of judgeable cases the judge passed with a required criterion unmet.
METRIC_CRITICAL_FALSE_PASS: Final[str] = "assessment.critical_false_pass"

#: The seven dimensions plan §10 and exit criterion 14 name, and the metrics that measure each.
#:
#: Citation support is one dimension and two metrics, because structural validity (the span and
#: snapshot resolve) and support (the passage entails the claim) are different facts that LKRES §7
#: forbids combining.
PLAN_METRICS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "assessment_agreement": (METRIC_ASSESSMENT_AGREEMENT,),
        "citation_support": (METRIC_CITATION_STRUCTURE, METRIC_CITATION_SUPPORT),
        "critical_false_passes": (METRIC_CRITICAL_FALSE_PASS,),
        "plan_feasibility": (METRIC_PLAN_FEASIBILITY,),
        "requirement_extraction": (METRIC_REQUIREMENT_EXTRACTION,),
        "requirement_provenance": (METRIC_PROVENANCE_COVERAGE,),
        "retrieval_recall_at_5": (METRIC_RETRIEVAL_RECALL,),
    }
)

#: Source of the extraction metric: the committed proposal against the reviewed expectation set,
#: whose requirement labels restate the annotation under the benchmark's own manifest.
SOURCE_REQUIREMENT_EXTRACTION: Final[str] = (
    "backend/roleward/prompts/tasks/analyse-job/v2/response-backend-01.json against "
    "evaluations/benchmark/i2-i4.expectations.v1.json requirement labels"
)

#: Source of the provenance metric: the committed proposal, whose spans are the measured provenance.
SOURCE_PROVENANCE: Final[str] = (
    "backend/roleward/prompts/tasks/analyse-job/v2/response-backend-01.json"
)

#: Source of the retrieval metric: the engine entry point, over the committed corpus.
SOURCE_RETRIEVAL: Final[str] = (
    "roleward.engine.runtime.notebook.retrieve_passages over evaluations/scenarios/i2-i4"
)

#: Source of both citation metrics: the engine validator, over the committed citation manifest.
SOURCE_CITATIONS: Final[str] = (
    "roleward.engine.library.citations.validate_citation over "
    "evaluations/scenarios/backend-01/citations.json"
)

#: Source of the support metric: the reviewed judgement, because entailment needs a human reviewer.
SOURCE_CITATION_SUPPORT: Final[str] = (
    "evaluations/benchmark/i2-i4.expectations.v1.json citation labels"
)

#: Source of the plan metric: the engine scheduler, over the committed proposal.
SOURCE_PLAN: Final[str] = (
    "roleward.engine.runtime.planning.schedule_plan over "
    "backend/roleward/prompts/tasks/planner/v1/response-backend-01.json"
)

#: Source of the assessment metrics: the published aggregate rule, over the scripted judgements.
SOURCE_ASSESSMENT: Final[str] = (
    "roleward.engine.contracts.assessment.aggregate_criterion_results over "
    "backend/roleward/prompts/tasks/assessor/v1"
)

#: Synthetic principal the corpus is captured under; no learner data is involved.
OWNER: Final[str] = "owner:benchmark-grounding"

#: Synthetic journey the retrieved passages are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000004b5"

#: Declared weekly minutes of the synthetic journey row, which no metric reads.
JOURNEY_WEEK_MINUTES: Final[int] = 600

#: Plan identity the scheduler needs; a placement is always a draft, so the version is the first.
PLAN_ID: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000004b6"

#: Version every frozen planning input and every minted identifier carries in this harness.
FIXED_VERSION: Final[int] = 1

#: Alembic configuration, resolved from this module (`backend/roleward/dev/benchmark.py`).
ALEMBIC_CONFIG: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: One vocabulary term of a source document: a run of letters and digits, as the index tokenises.
_TERM: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")

#: A review status one label may carry.
type ReviewStatus = Literal["reviewed", "pending"]

#: A parsed JSON document, before it is narrowed to a typed shape.
type JsonDocument = dict[str, object]


class BenchmarkError(RuntimeError):
    """Raised when the benchmark cannot measure what it was asked to measure.

    Every message names the artefact, file or table at fault, because a reader of a failed benchmark
    run has to find the material without reproducing the harness. A figure the harness cannot stand
    behind is refused rather than reported.
    """


@dataclass(frozen=True)
class Metric:
    """One measured ratio, with the opportunities it counted and the cases that failed.

    Attributes:
        name: Stable metric name, for example `retrieval.recall_at_5`.
        numerator: Counted successes.
        denominator: Counted opportunities, including every counted failure. Zero means the metric
            had no opportunity in this material, and the metric is then unmeasured rather than zero.
        source: Artefact path or engine entry point the figure was measured from, as
            repository-relative POSIX text; it never states a machine path.
        failures: One entry per failure, naming the case. A failure is always counted in the
            denominator, except a plan-wide or deferral failure, which is named without a week
            because no single week owns it.
        excluded: Cases deliberately left out of the denominator, each under a metric rule.
        unjudged: Cases that carry no judgement at all, so no ratio about them exists.
    """

    name: str
    numerator: int
    denominator: int
    source: str
    failures: tuple[str, ...] = ()
    excluded: int = 0
    unjudged: int = 0

    def rate(self) -> float | None:
        """Return the ratio as a fraction, or `None` when there is nothing to divide by.

        Returns:
            `numerator / denominator`, or `None` for an empty denominator. `None` is not zero: an
            unmeasured metric and a metric that scored nothing are different facts.
        """
        if self.denominator == 0:
            return None
        return self.numerator / self.denominator

    def measured(self) -> bool:
        """Report whether this metric had at least one counted opportunity.

        Returns:
            True when the denominator is positive.
        """
        return self.denominator > 0

    def to_dict(self) -> dict[str, object]:
        """Render this metric as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping whose keys are `denominator`, `excluded`, `failures`,
            `measured`, `name`, `numerator`, `rate`, `source` and `unjudged`, in sorted order. The
            rate is rounded to :data:`RATE_DECIMALS` places, so two runs print the same figure.
        """
        rate = self.rate()
        return {
            "denominator": self.denominator,
            "excluded": self.excluded,
            "failures": list(self.failures),
            "measured": self.measured(),
            "name": self.name,
            "numerator": self.numerator,
            "rate": None if rate is None else round(rate, RATE_DECIMALS),
            "source": self.source,
            "unjudged": self.unjudged,
        }


@dataclass(frozen=True)
class LabelCounts:
    """How many reviewed and how many pending labels the measured material contributed.

    Attributes:
        reviewed: Labels a reviewer settled.
        pending: Labels still awaiting review. A pending label is measured all the same, so no
            figure depends on a status; this count says how much of the report rests on a settled
            judgement.
    """

    reviewed: int
    pending: int

    def to_dict(self) -> dict[str, object]:
        """Render the two counts as a JSON object with sorted keys.

        Returns:
            `{"pending": …, "reviewed": …}`.
        """
        return {"pending": self.pending, "reviewed": self.reviewed}


@dataclass(frozen=True)
class BenchmarkReport:
    """One reproducible grounding measurement over the committed fixture material.

    Attributes:
        corpus: Exactly what was measured: scenario id, scenario manifest SHA-256, corpus version,
            pack, question, passage and domain counts, the annotated scenario the labels were read
            from, and the expectation document's own digest.
        labels: Reviewed and pending label counts, reported apart.
        metrics: The metrics in sorted name order, so two reports of the same run compare equal.
        failures: Every metric failure, sorted and prefixed with its metric name, so one field lists
            everything the report could not pass.
        cost: `{"measured": False, "reason": …}`: no provider was called, so no cost was observed.
        latency: `{"measured": False, "reason": …}`: no request was made, so none was observed.
        generated_at: The instant the caller injected, recorded as the report's generation time.
    """

    corpus: dict[str, object]
    labels: LabelCounts
    metrics: tuple[Metric, ...]
    failures: tuple[str, ...]
    cost: dict[str, object]
    latency: dict[str, object]
    generated_at: datetime

    def to_dict(self) -> dict[str, object]:
        """Render the report as a JSON object with stable, sorted keys.

        Returns:
            A JSON-serialisable mapping whose keys are `corpus`, `cost`, `failures`, `generated_at`,
            `labels`, `latency` and `metrics`. Nested mappings are re-built in sorted key order and
            the instant is ISO-8601 text, so two runs of the same inputs serialise identically.
        """
        return {
            "corpus": {key: self.corpus[key] for key in sorted(self.corpus)},
            "cost": {key: self.cost[key] for key in sorted(self.cost)},
            "failures": list(self.failures),
            "generated_at": self.generated_at.isoformat(),
            "labels": self.labels.to_dict(),
            "latency": {key: self.latency[key] for key in sorted(self.latency)},
            "metrics": [metric.to_dict() for metric in self.metrics],
        }

    def summary_line(self) -> str:
        """Return one line naming the corpus, the label split and every metric's counts.

        Returns:
            A single line with no newline and no private text: no source excerpt, no answer text, no
            question text, no credential and no endpoint. Each metric is written
            `name=numerator/denominator`, so an unmeasured metric reads `0/0` and the reason is in
            the JSON document.
        """
        measured = sum(1 for metric in self.metrics if metric.measured())
        counts = " ".join(
            f"{metric.name}={metric.numerator}/{metric.denominator}" for metric in self.metrics
        )
        return (
            f"grounding-benchmark scenario={self.corpus['scenario']} "
            f"corpus_version={self.corpus['corpus_version']} "
            f"packs={self.corpus['packs']} questions={self.corpus['questions']} "
            f"passages={self.corpus['passages']} "
            f"labels={self.labels.reviewed} reviewed/{self.labels.pending} pending "
            f"metrics={len(self.metrics)} measured={measured} failures={len(self.failures)} "
            f"{counts}"
        )


@dataclass(frozen=True)
class RequirementRecord:
    """One requirement and the provenance it states, from either side of the comparison.

    Attributes:
        id: Requirement identifier. A gold label carries its `requirement:<uuid7>` value; an
            extracted requirement carries the gold identifier the reviewed pairing names, or an
            `unpaired:` value when the analysis produced a requirement no label pairs with.
        basis: `explicit` when the employer stated it, `inferred` when the analysis inferred it.
        span_document: Document the span addresses, or `None` when the record states no span.
        span_start: Inclusive code-point offset of the span, or `None`.
        span_end: Exclusive code-point offset of the span, or `None`.
        inference_note: What the record says when it states no span, which is the explicit
            inference label an inferred requirement must carry to count as covered. Empty when the
            record states nothing.
    """

    id: str
    basis: str
    span_document: str | None
    span_start: int | None
    span_end: int | None
    inference_note: str = ""

    def has_span(self) -> bool:
        """Report whether this record states one well-formed span.

        Returns:
            True when a document is named and the offsets are a non-empty ascending range.
        """
        return (
            self.span_document is not None
            and self.span_start is not None
            and self.span_end is not None
            and self.span_start < self.span_end
        )


@dataclass(frozen=True)
class RetrievalQuestion:
    """One labelled retrieval question and the passages a correct answer may rely on.

    Attributes:
        key: Fixture-local question key, used to pair the question with its ranking.
        supporting: Indexed passage identifiers the question labels supporting. Empty means the
            corpus records that no passage covers the question, so it is excluded from recall.
    """

    key: str
    supporting: frozenset[str]


@dataclass(frozen=True)
class CitationRecord:
    """One citation, the structural verdict it received, and the labels a reviewer recorded.

    Attributes:
        key: Stable case name for a failure line, for example the cited passage identifier.
        outcome: Structural verdict the engine validator returned, as its wire value.
        expected_outcome: Structural verdict the reviewed expectation records.
        support: Reviewed support judgement, or `None` when support was deliberately not judged.
    """

    key: str
    outcome: str
    expected_outcome: str
    support: str | None = None


@dataclass(frozen=True)
class PlanWeekLoad:
    """One plan week's planned minutes, to be compared with the journey's availability.

    Attributes:
        week: One-based week index, which a failure names.
        planned_minutes: Exact minutes the plan schedules in that week.
    """

    week: int
    planned_minutes: int


@dataclass(frozen=True)
class CriterionJudgement:
    """One criterion's judged outcome and whether the frozen rubric requires it.

    Attributes:
        criterion_id: Criterion identifier the judgement names.
        outcome: Closed rubric outcome the judge returned, as its wire value.
        required: Whether the frozen rubric marks the criterion required.
    """

    criterion_id: str
    outcome: str
    required: bool


@dataclass(frozen=True)
class AssessmentCase:
    """One assessment case: what the rubric expects, what the judge returned, and on what basis.

    Attributes:
        id: Case name used in a failure line.
        expected_outcome: Reviewed expected aggregate outcome.
        judged_outcome: Aggregate the published rule computes from the scripted judgement.
        criteria: The per-criterion judgements the scripted judge returned.
    """

    id: str
    expected_outcome: str
    judged_outcome: str
    criteria: tuple[CriterionJudgement, ...] = ()


def score_requirement_extraction(
    extracted: Sequence[RequirementRecord], gold: Sequence[RequirementRecord]
) -> Metric:
    """Score agreement between the extracted requirements and the reviewed gold set.

    Each requirement identifier is one opportunity: one a label names and the analysis produced is a
    success, one the analysis missed is a failure, and one the analysis invented is a failure. The
    denominator is therefore the union of both sets, so neither a miss nor an invention can hide
    by the other.

    Args:
        extracted: Requirements the committed analysis produced, paired to gold identifiers where
            the reviewed pairing names them.
        gold: Requirements the reviewed annotation records.

    Returns:
        The agreement metric, with every miss named `missing:<id>` and every invention named
        `invented:<id>`.
    """
    gold_ids = {record.id for record in gold}
    extracted_ids = {record.id for record in extracted}
    # A matched identifier is one success. The two differences are the failures, and both are in the
    # denominator below, so a miss and an invention can never cancel out.
    matched = gold_ids & extracted_ids
    failures = tuple(
        sorted(
            [f"missing:{identifier}" for identifier in gold_ids - extracted_ids]
            + [f"invented:{identifier}" for identifier in extracted_ids - gold_ids]
        )
    )
    return Metric(
        name=METRIC_REQUIREMENT_EXTRACTION,
        numerator=len(matched),
        denominator=len(matched) + len(failures),
        source=SOURCE_REQUIREMENT_EXTRACTION,
        failures=failures,
    )


def score_provenance_coverage(requirements: Sequence[RequirementRecord]) -> Metric:
    """Score the share of requirements that carry exact provenance.

    An explicit requirement is covered when it states one well-formed span. An inferred requirement
    is covered only when it carries no span and says what the inference rests on, so a span invented
    for a topic the employer never stated is a failure and an unlabelled inference is a failure too.

    Args:
        requirements: Requirements whose provenance is scored, normally the extracted set.

    Returns:
        The coverage metric, with every uncovered requirement named `uncovered:<id>`.
    """
    failures: list[str] = []
    for record in requirements:
        # The two bases are covered by different facts, and neither rule may stand in for the other:
        # an explicit requirement is covered by its span, and an inferred one only by stating what
        # the inference rests on, because a span it manufactured would be a citation to nothing.
        if record.basis == EXPLICIT_BASIS:
            covered = record.has_span()
        elif record.basis == INFERRED_BASIS:
            covered = not record.has_span() and bool(record.inference_note.strip())
        else:
            covered = False
        if not covered:
            failures.append(f"uncovered:{record.id}")
    return Metric(
        name=METRIC_PROVENANCE_COVERAGE,
        numerator=len(requirements) - len(failures),
        denominator=len(requirements),
        source=SOURCE_PROVENANCE,
        failures=tuple(failures),
    )


def score_retrieval_recall_at_5(
    questions: Sequence[RetrievalQuestion], ranked: Mapping[str, Sequence[str]]
) -> Metric:
    """Score how many labelled questions recalled a supporting passage in their top five.

    The denominator is the questions that carry at least one supporting label. A question with no
    supporting label is a corpus record that nothing covers, so it is excluded and counted, never
    scored as a success or a failure. A question whose ranking is absent is a failure, because
    a missing measurement is not a recall.

    Args:
        questions: Labelled questions with the passages they label supporting.
        ranked: Passage identifiers each question kept, in rank order.

    Returns:
        The recall metric, with every scored question that recalled nothing named
        `question:<key>`.
    """
    scored = [question for question in questions if question.supporting]
    failures = tuple(
        f"question:{question.key}"
        for question in scored
        if not set(ranked.get(question.key, ())) & question.supporting
    )
    return Metric(
        name=METRIC_RETRIEVAL_RECALL,
        numerator=len(scored) - len(failures),
        denominator=len(scored),
        source=SOURCE_RETRIEVAL,
        failures=failures,
        excluded=len(questions) - len(scored),
    )


def score_citation_support(
    citations: Sequence[CitationRecord], labelled: Sequence[CitationRecord]
) -> tuple[Metric, Metric]:
    """Score citation structural validity and citation support as two separate metrics.

    LKRES §7 makes these different facts: a citation can resolve exactly and still not entail its
    claim, so one figure can never stand for both. Structural validity compares each citation's
    engine verdict with the reviewed expectation. Support is scored only over citations a reviewer
    judged; a citation whose support is deliberately unjudged is excluded from that denominator and
    counted as unjudged, never as a success or a failure.

    Args:
        citations: Citations as the engine validator judged them.
        labelled: The reviewed labels for the same citations, paired by key. A labelled citation the
            engine never judged is scored as a structural failure, so a missing measurement cannot
            pass.

    Returns:
        The structural-validity metric and the support metric, in that order.
    """
    judged = {record.key: record for record in citations}
    labelled_keys = {label.key for label in labelled}
    structural_failures: list[str] = []
    support_failures: list[str] = []
    structural_successes = support_denominator = support_successes = unjudged = 0
    for label in labelled:
        measured = judged.get(label.key)
        # A reviewed label the engine never judged cannot pass: it is reported as a missing
        # measurement instead of silently shrinking the denominator.
        if measured is None:
            structural_failures.append(f"unmeasured:{label.key}")
            continue
        if measured.outcome == label.expected_outcome:
            structural_successes += 1
        else:
            structural_failures.append(
                f"structure:{label.key} is {measured.outcome}, expected {label.expected_outcome}"
            )
        # Support is scored only where a reviewer judged it; an unjudged citation is counted apart
        # so no percentage implies a semantic judgement that never happened.
        if label.support is None:
            unjudged += 1
            continue
        support_denominator += 1
        if label.support == SUPPORTED:
            support_successes += 1
        else:
            support_failures.append(f"support:{label.key} is {label.support}")
    # A measured citation no label covers is a structural failure too: an unreviewed verdict is not
    # a validated one, and dropping it would lift the rate.
    structural_failures.extend(f"unlabelled:{key}" for key in sorted(set(judged) - labelled_keys))
    return (
        Metric(
            name=METRIC_CITATION_STRUCTURE,
            numerator=structural_successes,
            denominator=len(labelled),
            source=SOURCE_CITATIONS,
            failures=tuple(structural_failures),
        ),
        Metric(
            name=METRIC_CITATION_SUPPORT,
            numerator=support_successes,
            denominator=support_denominator,
            source=SOURCE_CITATION_SUPPORT,
            failures=tuple(support_failures),
            unjudged=unjudged,
        ),
    )


def score_plan_feasibility(weeks: Sequence[PlanWeekLoad], availability: Sequence[int]) -> Metric:
    """Score plan weeks against the journey's declared availability.

    The denominator is the number of plan weeks. A week succeeds when its planned minutes fit the
    availability declared for it, and a week with no declared availability is a failure because
    nothing authorises its minutes. A plan-wide or deferral failure can also be named, and such a
    failure is documented rather than given a week it does not own.

    Args:
        weeks: Plan weeks with their planned minutes, in week order.
        availability: Declared capacity per week, in week order.

    Returns:
        The feasibility metric, with every infeasible week named `week:<n>` and its two figures.
    """
    failures: list[str] = []
    for load in weeks:
        declared = availability[load.week - 1] if 0 < load.week <= len(availability) else None
        if declared is None:
            failures.append(
                f"week:{load.week} plans {load.planned_minutes} minutes with no declared capacity"
            )
        elif load.planned_minutes > declared:
            failures.append(
                f"week:{load.week} plans {load.planned_minutes} minutes against {declared} minutes"
            )
    return Metric(
        name=METRIC_PLAN_FEASIBILITY,
        numerator=len(weeks) - len(failures),
        denominator=len(weeks),
        source=SOURCE_PLAN,
        failures=tuple(failures),
    )


def score_assessment_agreement(cases: Sequence[AssessmentCase]) -> Metric:
    """Score the scripted judge's aggregate outcome against the reviewed expectation per case.

    Args:
        cases: Assessment cases, each with its expected and its judged aggregate outcome.

    Returns:
        The agreement metric, with every disagreement named `case:<id>` and both outcomes.
    """
    failures = tuple(
        f"case:{case.id} judged {case.judged_outcome}, expected {case.expected_outcome}"
        for case in cases
        if case.judged_outcome != case.expected_outcome
    )
    return Metric(
        name=METRIC_ASSESSMENT_AGREEMENT,
        numerator=len(cases) - len(failures),
        denominator=len(cases),
        source=SOURCE_ASSESSMENT,
        failures=failures,
    )


def score_critical_false_passes(cases: Sequence[AssessmentCase]) -> Metric:
    """Score the cases a judge passed although a required rubric criterion was not met.

    The denominator is the cases that carry at least one required criterion, because only those can
    produce this failure. A case with no required criterion is excluded and counted, never counted
    a pass. A case counts as passed when the published aggregate is a full pass, so `partially_met`
    and `insufficient_evidence` are not passes here.

    Args:
        cases: Assessment cases with their per-criterion judgements and required flags.

    Returns:
        The false-pass metric, with every false pass named `case:<id>` and the criteria that failed.
    """
    judgeable = [case for case in cases if any(item.required for item in case.criteria)]
    failures: list[str] = []
    for case in judgeable:
        failed = sorted(
            item.criterion_id
            for item in case.criteria
            if item.required and item.outcome != PASSING_OUTCOME
        )
        if case.judged_outcome == PASSING_OUTCOME and failed:
            failures.append(f"case:{case.id} passed while {', '.join(failed)} was not met")
    return Metric(
        name=METRIC_CRITICAL_FALSE_PASS,
        numerator=len(judgeable) - len(failures),
        denominator=len(judgeable),
        source=SOURCE_ASSESSMENT,
        failures=tuple(failures),
        excluded=len(cases) - len(judgeable),
    )


class BenchmarkManifestFile(BaseModel):
    """Frozen identity of one file under `evaluations/benchmark/`.

    Attributes:
        bytes: Exact length of the file in bytes, never a character count.
        sha256: Lowercase hex SHA-256 of the file bytes exactly as stored.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bytes: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class BenchmarkManifest(BaseModel):
    """The manifest that pins every expectation byte the harness measures against.

    Attributes:
        algorithm: Digest algorithm, always `sha256`.
        created_at: When the expectation set was frozen, with a timezone.
        files: Frozen file entries keyed by file name. The manifest cannot hash itself, so it is
            never a key.
        notes: Reviewer note about the set; never personal data or a URL.
        synthetic: Always `True`; expectations that are not synthetic are not fixture expectations.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    algorithm: Literal["sha256"]
    created_at: AwareDatetime
    files: Mapping[str, BenchmarkManifestFile] = Field(min_length=1)
    notes: str
    synthetic: Literal[True]


class AvailabilityLabel(BaseModel):
    """The journey availability a plan is measured against.

    Attributes:
        week_capacity_minutes: Declared capacity per week, in week order.
        total_cap_minutes: Declared ceiling for the whole plan.
        review_status: Whether a reviewer settled the availability.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    week_capacity_minutes: tuple[int, ...] = Field(min_length=1)
    total_cap_minutes: int = Field(gt=0)
    review_status: ReviewStatus


class PlanLabel(BaseModel):
    """Where the measured plan and the availability it is scored against come from.

    Attributes:
        plan_proposal: Repository-relative path of the committed planner proposal.
        constraints_document: Repository-relative path of the frozen journey constraints, which the
            availability must agree with.
        availability: The availability weeks and total cap the plan is scored against.
        notes: Why the proposal and the availability belong together.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_proposal: str
    constraints_document: str
    availability: AvailabilityLabel
    notes: str


class ExtractionLabel(BaseModel):
    """Where the extracted and the gold requirement sets come from.

    Attributes:
        extracted: Repository-relative path of the committed analyst proposal.
        gold: Repository-relative path of the reviewed annotation.
        review_status: Whether a reviewer settled the pairing.
        notes: Why these two documents are the compared pair.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    extracted: str
    gold: str
    review_status: ReviewStatus
    notes: str


class RequirementLabel(BaseModel):
    """One reviewed requirement of the gold set, with the provenance it must carry.

    Attributes:
        id: `requirement:<uuid7>` identifier the annotation records.
        analysis_reference: Call-scoped key the committed analysis used for the same requirement, so
            the pairing is a reviewed statement rather than a guess in code.
        basis: `explicit` or `inferred`.
        span_document: Document the span addresses, or `None` for an inferred requirement.
        span_start: Inclusive code-point offset of the span, or `None`.
        span_end: Exclusive code-point offset of the span, or `None`.
        review_status: Whether a reviewer settled this label.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    analysis_reference: str
    basis: Literal["explicit", "inferred"]
    span_document: str | None = None
    span_start: int | None = None
    span_end: int | None = None
    review_status: ReviewStatus

    @model_validator(mode="after")
    def _basis_matches_the_span(self) -> Self:
        """Require an explicit label to carry one span and an inferred label to carry none.

        Returns:
            The validated label unchanged.

        Raises:
            ValueError: If an explicit requirement states no complete span, or an inferred one
                a span. PRD US-05 makes the two bases mutually exclusive, and a span on an inferred
                requirement would let the harness score a manufactured citation as provenance.
        """
        complete = (
            self.span_document is not None
            and self.span_start is not None
            and self.span_end is not None
        )
        partial = (
            self.span_document is not None
            or self.span_start is not None
            or self.span_end is not None
        )
        if self.basis == INFERRED_BASIS and partial:
            raise ValueError(
                f"requirement {self.id} is inferred but names a span; an inferred requirement must "
                "state no employer passage (PRD US-05)."
            )
        if self.basis == EXPLICIT_BASIS and not complete:
            raise ValueError(
                f"requirement {self.id} is explicit but states no complete span; provenance "
                "coverage is only measurable when the label names the passage it quotes."
            )
        return self


class CitationLabel(BaseModel):
    """One reviewed citation expectation: its structure and its support judgement.

    Attributes:
        answer: File-name stem of the frozen answer the claim offsets address.
        claim_start: Inclusive code-point offset of the claim in the answer.
        claim_end: Exclusive code-point offset of the claim.
        expected_validation: Structural verdict the expectation records.
        pack_version: Pack version the citation must be pinned to.
        scenario: Scenario the citation belongs to, so a citation cannot be scored against another.
        snapshot_id: `source:<uuid7>` snapshot the cited passage belongs to.
        span_id: `span:<uuid7>` passage the claim rests on.
        support: Reviewed support judgement, or `None` when support was deliberately not judged.
        support_judged: Whether a reviewer judged support at all.
        review_status: Whether a reviewer settled this label.
        notes: Why support was or was not judged.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    answer: str
    claim_start: int = Field(ge=0, strict=True)
    claim_end: int = Field(ge=0, strict=True)
    expected_validation: str
    pack_version: int = Field(ge=1, strict=True)
    scenario: str
    snapshot_id: str
    span_id: str
    support: str | None = None
    support_judged: bool
    review_status: ReviewStatus
    notes: str

    @model_validator(mode="after")
    def _support_and_its_judgement_agree(self) -> Self:
        """Require a judged support value exactly when support was judged.

        Returns:
            The validated label unchanged.

        Raises:
            ValueError: If a support value is recorded while support is unjudged, or support is
                recorded as judged with no value. The two must agree, because an unjudged citation
                has to stay out of the support denominator instead of defaulting to a pass.
        """
        if self.support_judged != (self.support is not None):
            raise ValueError(
                f"citation {self.span_id} must either state a support value and judge it, or "
                "state neither; an unjudged citation stays out of the support denominator."
            )
        if self.expected_validation not in {state.value for state in CitationValidationState}:
            raise ValueError(
                f"citation {self.span_id} records validation {self.expected_validation!r}, which "
                "outside the closed citation-validation vocabulary."
            )
        return self


class AssessmentCaseLabel(BaseModel):
    """One scripted assessment case: what the rubric expects and which response judges it.

    Attributes:
        id: Case name used in a failure line.
        answer: File-name stem of the frozen answer the case judges.
        assistance_level: Assistance the answer was produced with, as the annotation records it.
        attempt_number: Attempt ordinal the scripted gateway selects its response by.
        expected_outcome: Reviewed expected aggregate outcome.
        expected_outcome_review_status: Whether a reviewer settled that expected outcome.
        judge_response: Repository-relative path of the committed assessor response document.
        required_criteria: Criterion identifiers the case's rubric requires.
        scripted_judge_outcome: Aggregate the published rule computes from the scripted judgement.
        review_status: Whether a reviewer settled this case.
        notes: Why the case is scored as it is.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    answer: str
    assistance_level: str
    attempt_number: int = Field(ge=1, strict=True)
    expected_outcome: str
    expected_outcome_review_status: ReviewStatus
    judge_response: str
    required_criteria: tuple[str, ...] = Field(min_length=1)
    scripted_judge_outcome: str
    review_status: ReviewStatus
    notes: str

    @model_validator(mode="after")
    def _outcomes_are_in_the_closed_vocabulary(self) -> Self:
        """Require both recorded outcomes to be rubric outcomes the engine publishes.

        Returns:
            The validated case unchanged.

        Raises:
            ValueError: If either recorded outcome is outside the closed rubric vocabulary, which
                would make an agreement comparison meaningless.
        """
        published = {outcome.value for outcome in RubricOutcome}
        for field in ("expected_outcome", "scripted_judge_outcome"):
            value = getattr(self, field)
            if value not in published:
                raise ValueError(
                    f"assessment case {self.id} records {field} {value!r}, which is outside the "
                    "closed rubric vocabulary (IDD §5.2)."
                )
        return self


class AssessmentLabel(BaseModel):
    """The assessment cases, their rubric and the cases the false-pass metric counts.

    Attributes:
        rubric: Repository-relative path of the reviewed rubric annotation.
        rubric_contract: Repository-relative path of the document carrying the frozen rubric record,
            whose required and critical flags the published aggregate rule reads.
        answer_documents: Frozen answer path per answer stem, so no answer text sits in this file.
        cases: The scripted cases, at least one.
        critical_false_pass_cases: Case identifiers the false-pass metric counts, at least one.
        notes: Why these cases and this rubric belong together.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    rubric: str
    rubric_contract: str
    answer_documents: Mapping[str, str] = Field(min_length=1)
    cases: tuple[AssessmentCaseLabel, ...] = Field(min_length=1)
    critical_false_pass_cases: tuple[str, ...] = Field(min_length=1)
    notes: str

    @model_validator(mode="after")
    def _every_named_case_exists(self) -> Self:
        """Require every named case to be one declared case, and each case to be declared once.

        Returns:
            The validated assessment set unchanged.

        Raises:
            ValueError: If a case identifier repeats, a case names an answer with no document, or a
                critical-false-pass identifier names no declared case. An identifier that names
                nothing would silently shrink a metric's denominator, so it is refused.
        """
        identifiers = [case.id for case in self.cases]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("the assessment set declares each case identifier once")
        for identifier in self.critical_false_pass_cases:
            if identifier not in set(identifiers):
                raise ValueError(
                    f"critical false pass names case {identifier!r}, which the assessment set does "
                    "not declare; a case identifier that names nothing would shrink a denominator."
                )
        for case in self.cases:
            if case.answer not in self.answer_documents:
                raise ValueError(
                    f"assessment case {case.id} names answer {case.answer!r}, which has no frozen "
                    "answer document."
                )
        return self


class BenchmarkExpectations(BaseModel):
    """The reviewed expectations the offline benchmark measures against.

    Attributes:
        format: Document type, always `roleward.grounding-benchmark-expectations`.
        version: Document version; a changed shape is a new file rather than an in-place edit.
        synthetic: Always `True`; the expectations describe synthetic fixtures.
        notes: What the set expects and what it deliberately leaves pending.
        annotation_scenario: Scenario directory the reviewed annotations belong to.
        plan: Where the measured plan and its availability come from.
        requirement_extraction: Where the extracted and gold requirement sets come from.
        requirements: Reviewed gold requirements, at least one.
        citations: Reviewed citation expectations, at least one.
        assessment: The scripted assessment cases.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["roleward.grounding-benchmark-expectations"]
    version: Literal[1]
    synthetic: Literal[True]
    notes: str
    annotation_scenario: str
    plan: PlanLabel
    requirement_extraction: ExtractionLabel
    requirements: tuple[RequirementLabel, ...] = Field(min_length=1)
    citations: tuple[CitationLabel, ...] = Field(min_length=1)
    assessment: AssessmentLabel


def benchmark_directory(evaluations_root: Path | None = None) -> Path:
    """Return the directory that holds the benchmark expectation set.

    Args:
        evaluations_root: Evaluations root to resolve against; `None` means this checkout's
            `evaluations/`.

    Returns:
        The `benchmark/` path, which need not exist before the first expectation lands.
    """
    root = fixtures.DEFAULT_EVALUATIONS_ROOT if evaluations_root is None else evaluations_root
    return root / BENCHMARK_DIRECTORY


def expectations_path(scenario_id: str, evaluations_root: Path | None = None) -> Path:
    """Return the expectation document path for one scenario.

    Args:
        scenario_id: Scenario the expectations describe, for example `i2-i4`.
        evaluations_root: Evaluations root to resolve against; `None` means this checkout's.

    Returns:
        `evaluations/benchmark/<scenario_id>.expectations.v1.json`.
    """
    return benchmark_directory(evaluations_root) / f"{scenario_id}{EXPECTATIONS_SUFFIX}"


def check_benchmark_manifest(evaluations_root: Path | None = None) -> tuple[str, ...]:
    """Verify every expectation file against the manifest that pins its bytes.

    Args:
        evaluations_root: Evaluations root to inspect; `None` means this checkout's.

    Returns:
        Sorted problem descriptions; empty when the manifest's file set, byte counts and digests all
        match the directory. A missing manifest, an unregistered file and a drifted digest are each
        one problem, so a changed expectation fails the harness instead of changing a metric.
    """
    directory = benchmark_directory(evaluations_root)
    manifest_path = directory / BENCHMARK_MANIFEST
    if not manifest_path.is_file():
        return (f"{BENCHMARK_DIRECTORY}/{BENCHMARK_MANIFEST}: is missing",)
    try:
        document = _read_json_document(manifest_path, BENCHMARK_MANIFEST)
        manifest = BenchmarkManifest.model_validate(document)
    except (BenchmarkError, ValidationError) as error:
        return (f"{BENCHMARK_DIRECTORY}/{BENCHMARK_MANIFEST}: {error}",)
    present = {
        path.name
        for path in directory.iterdir()
        if path.is_file() and path.name != BENCHMARK_MANIFEST
    }
    problems = [
        f"{BENCHMARK_DIRECTORY}/{name}: registered but absent"
        for name in sorted(set(manifest.files) - present)
    ]
    problems.extend(
        f"{BENCHMARK_DIRECTORY}/{name}: present but not registered"
        for name in sorted(present - set(manifest.files))
    )
    for name in sorted(present & set(manifest.files)):
        recorded = manifest.files[name]
        data = (directory / name).read_bytes()
        # Both facts are checked: a same-length edit is as much drift as a longer one.
        if len(data) != recorded.bytes:
            problems.append(
                f"{BENCHMARK_DIRECTORY}/{name}: manifest records {recorded.bytes} bytes but the "
                f"file is {len(data)} bytes"
            )
        elif hashlib.sha256(data).hexdigest() != recorded.sha256:
            problems.append(
                f"{BENCHMARK_DIRECTORY}/{name}: sha256 mismatch; the expectation drifted from the "
                "manifest"
            )
    return tuple(sorted(problems))


def load_expectations(
    evaluations_root: Path | None = None, scenario_id: str = DEFAULT_SCENARIO
) -> BenchmarkExpectations:
    """Load one verified expectation document.

    Args:
        evaluations_root: Evaluations root to read; `None` means this checkout's.
        scenario_id: Scenario whose expectations are loaded.

    Returns:
        The validated expectations, read from bytes the manifest pins.

    Raises:
        BenchmarkError: If the manifest reports drift, the expectation file is missing, unreadable,
            not UTF-8 JSON, or not the shape this harness understands. Nothing is measured from a
            set whose bytes are not the reviewed bytes.
    """
    problems = check_benchmark_manifest(evaluations_root)
    if problems:
        raise BenchmarkError("; ".join(problems))
    path = expectations_path(scenario_id, evaluations_root)
    if not path.is_file():
        raise BenchmarkError(f"{BENCHMARK_DIRECTORY}/{path.name}: is missing")
    document = _read_json_document(path, path.name)
    try:
        return BenchmarkExpectations.model_validate(document)
    except ValidationError as error:
        raise BenchmarkError(f"{BENCHMARK_DIRECTORY}/{path.name}: {_summarise(error)}") from error


def run_offline_benchmark(
    *,
    scenario_root: Path,
    now: datetime,
    scenario_id: str = DEFAULT_SCENARIO,
) -> BenchmarkReport:
    """Measure the offline pipeline over one committed scenario and return the report.

    Args:
        scenario_root: Evaluations root holding `scenarios/`, `manifests/`, `annotations/` and
            `benchmark/`.
        now: Instant recorded as the report's generation time. The only clock this harness reads.
        scenario_id: Scenario whose corpus is measured; the committed seed corpus by default, so the
            CLI's `--scenario` can name another one.

    Returns:
        The report, whose metrics are in sorted name order and whose corpus field names exactly what
        was measured.

    Raises:
        BenchmarkError: If the scenario, its corpus or the expectation set cannot be read, or the
            material a metric needs is missing. A figure is refused rather than invented.
    """
    expectations = load_expectations(scenario_root, scenario_id)
    scenario = fixtures.load_scenario(scenario_id, root=scenario_root)
    corpus = scenario.corpus
    if corpus is None:
        raise BenchmarkError(
            f"{scenario_id}: the scenario carries no {fixtures.CORPUS_FILENAME}, so nothing about "
            "requirement extraction or retrieval can be measured."
        )
    # Artefact measurements first: the extraction and provenance figures come from the committed
    # analyst proposal, because reaching the extraction runner needs an application surface.
    extraction = _measure_requirement_extraction(expectations)
    provenance = _measure_provenance_coverage(expectations)
    # Retrieval needs the real derived index, so it runs inside a migrated temporary database.
    with _indexed_corpus(scenario) as indexed:
        retrieval = _measure_retrieval(scenario, indexed)
    structure, support = _measure_citations(expectations, scenario_root)
    feasibility = _measure_plan(expectations)
    agreement, false_passes = _measure_assessment(expectations, scenario_root)
    metrics = tuple(
        sorted(
            (
                extraction,
                provenance,
                retrieval,
                structure,
                support,
                feasibility,
                agreement,
                false_passes,
            ),
            key=lambda metric: metric.name,
        )
    )
    failures = tuple(
        sorted(f"{metric.name}: {failure}" for metric in metrics for failure in metric.failures)
    )
    return BenchmarkReport(
        corpus=_corpus_facts(scenario, expectations, scenario_root),
        labels=_label_counts(expectations),
        metrics=metrics,
        failures=failures,
        cost={"measured": False, "reason": COST_REASON},
        latency={"measured": False, "reason": LATENCY_REASON},
        generated_at=now,
    )


def write_report(report: BenchmarkReport, path: Path) -> None:
    """Write one report as canonical UTF-8 JSON, atomically.

    Args:
        report: Report to serialise.
        path: Destination file. Its parent directory must exist.

    Raises:
        OSError: If the destination cannot be written. The temporary file is removed, so a failed
            write leaves whatever was at `path` untouched and no partial report behind.

    Notes:
        The document is written to a temporary sibling, flushed and closed, then moved with
        `os.replace`, which is atomic on the same filesystem. Sorted keys, LF and exactly one
        trailing newline make two runs of the same inputs byte-identical.
    """
    document = report.to_dict()
    text = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    handle, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: Sequence[str] | None = None) -> int:
    """Run the benchmark from the command line and write its report.

    Args:
        argv: Argument list, or `None` to read `sys.argv`.

    Returns:
        :data:`EXIT_OK` when the report was produced, whatever the figures say about the pipeline,
        :data:`EXIT_INTERNAL_ERROR` when the corpus could not be read or the path could not be
        written. A metric below its target is a finding, not a failure of the command.

    Notes:
        One summary line goes to stdout, or the whole JSON document with `--json`. Neither output
        carries source text, answer text, a credential or an endpoint.
    """
    parser = argparse.ArgumentParser(
        prog="roleward.dev.benchmark",
        description=(
            "Measure the offline grounding pipeline over a committed fixture corpus and write one "
            "report; no provider is called."
        ),
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        type=Path,
        required=True,
        help="file to write the JSON report to",
    )
    parser.add_argument(
        "--scenario",
        metavar="ID",
        default=DEFAULT_SCENARIO,
        help=f"scenario whose corpus is measured; defaults to {DEFAULT_SCENARIO}",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the whole report document instead of the one summary line",
    )
    arguments = parser.parse_args(argv)
    # Only the two refusals a command can report are caught: an unreadable corpus and an unwritable
    # path. A metric below its target is a finding and still exits zero.
    try:
        report = run_offline_benchmark(
            scenario_root=fixtures.DEFAULT_EVALUATIONS_ROOT,
            now=datetime.now(UTC),
            scenario_id=arguments.scenario,
        )
        write_report(report, arguments.report)
    except (BenchmarkError, OSError) as error:
        print(f"grounding-benchmark: {error}", file=sys.stderr)
        return EXIT_INTERNAL_ERROR
    # The document goes to stdout only when asked for, so the default output stays one log line.
    if arguments.json:
        print(json.dumps(report.to_dict(), sort_keys=True, indent=2, ensure_ascii=False))
    else:
        print(report.summary_line())
    return EXIT_OK


def _read_json_document(path: Path, label: str) -> JsonDocument:
    """Read one JSON file as a document object.

    Args:
        path: File to read.
        label: Human-readable name used in a failure message.

    Returns:
        The parsed JSON object.

    Raises:
        BenchmarkError: If the file cannot be read, is not UTF-8, is not valid JSON or is not a JSON
            object. Fixture JSON is data, so it is narrowed before any field is read.
    """
    try:
        data = path.read_bytes()
    except OSError as error:
        raise BenchmarkError(f"{label}: cannot be read: {error}") from error
    try:
        loaded = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BenchmarkError(f"{label}: is not UTF-8 JSON: {error}") from error
    if not isinstance(loaded, dict):
        raise BenchmarkError(f"{label}: must be a JSON object")
    return cast("JsonDocument", loaded)


def _summarise(error: ValidationError) -> str:
    """Flatten a validation failure into one readable line.

    Args:
        error: Failure raised while validating an expectation document.

    Returns:
        Up to three `location: message` details joined by semicolons, with `<root>` for a failure
        about the whole document.
    """
    details = error.errors(include_url=False)[:3]
    rendered = (
        f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['msg']}"
        for detail in details
    )
    return "; ".join(rendered)


def _repository_file(relative: str) -> Path:
    """Resolve one repository-relative path an expectation names.

    Args:
        relative: POSIX path relative to the repository root.

    Returns:
        The absolute path, so a checkpoint or a message never states a machine path of its own.
    """
    return fixtures.REPOSITORY_ROOT / _relative_path(relative)


def _relative_path(relative: str) -> str:
    """Refuse an absolute or escaping path an expectation names.

    Args:
        relative: Repository-relative POSIX path.

    Returns:
        The path unchanged when it is relative and carries no `..` component.

    Raises:
        BenchmarkError: If the path is absolute, uses a backslash or escapes the repository. An
            expectation is reviewed data, so a path that leaves the tree is refused rather than
            followed, and a Windows separator is refused so one document resolves identically on
            every platform.
    """
    if "\\" in relative:
        raise BenchmarkError(f"expectation path {relative!r} is not a POSIX relative path")
    parts = relative.split("/")
    if relative.startswith("/") or Path(relative).is_absolute() or ".." in parts or "" in parts:
        raise BenchmarkError(f"expectation path {relative!r} is not a repository-relative path")
    return relative


def _measure_requirement_extraction(expectations: BenchmarkExpectations) -> Metric:
    """Measure requirement extraction from the committed proposal and the reviewed gold set.

    Args:
        expectations: Reviewed expectations naming both documents and the pairing.

    Returns:
        The agreement metric over the union of the two requirement sets.

    Raises:
        BenchmarkError: If either document cannot be read or the proposal is not a proposal the
            analyst contract accepts.
    """
    extracted = _extracted_requirements(expectations)
    gold = tuple(
        RequirementRecord(
            id=label.id,
            basis=label.basis,
            span_document=label.span_document,
            span_start=label.span_start,
            span_end=label.span_end,
        )
        for label in expectations.requirements
    )
    return score_requirement_extraction(extracted, gold)


def _measure_provenance_coverage(expectations: BenchmarkExpectations) -> Metric:
    """Measure provenance coverage over the requirements the committed analysis extracted.

    Args:
        expectations: Reviewed expectations naming the analysed proposal.

    Returns:
        The coverage metric over the extracted set, which is the set a learner would be shown.
    """
    return score_provenance_coverage(_extracted_requirements(expectations))


def _extracted_requirements(
    expectations: BenchmarkExpectations,
) -> tuple[RequirementRecord, ...]:
    """Read the committed analyst proposal as requirement records.

    Args:
        expectations: Reviewed expectations naming the proposal and the gold pairing.

    Returns:
        One record per proposed requirement, in proposal order. A requirement the reviewed pairing
        names carries the gold identifier, so it can match; one the pairing does not name carries an
        `unpaired:` identifier, so it is counted as invented rather than silently dropped.

    Raises:
        BenchmarkError: If the proposal cannot be read, does not carry a requirement list, or a
            requirement is not an object with the fields this harness reads.
    """
    relative = expectations.requirement_extraction.extracted
    document = _read_json_document(_repository_file(relative), relative)
    requirements = document.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        raise BenchmarkError(f"{relative}: carries no requirement list")
    paired = {label.analysis_reference: label for label in expectations.requirements}
    records: list[RequirementRecord] = []
    for entry in cast("list[object]", requirements):
        if not isinstance(entry, dict):
            raise BenchmarkError(f"{relative}: a requirement is not a JSON object")
        requirement = cast("JsonDocument", entry)
        reference = requirement.get("temporary_id")
        basis = requirement.get("basis")
        if not isinstance(reference, str) or not isinstance(basis, str):
            raise BenchmarkError(f"{relative}: a requirement names no temporary id or basis")
        label = paired.get(reference)
        records.append(
            RequirementRecord(
                id=label.id if label is not None else f"unpaired:{reference}",
                basis=basis,
                span_document=_span_document(requirement),
                span_start=_span_offset(requirement, "start"),
                span_end=_span_offset(requirement, "end"),
                inference_note=_basis_note(requirement),
            )
        )
    return tuple(records)


def _span_document(requirement: JsonDocument) -> str | None:
    """Return the document one proposed requirement's first span addresses.

    Args:
        requirement: One parsed proposed requirement.

    Returns:
        The document name a span states, or the job document when a span states offsets only, which
        is the shape the committed analyst contract uses; `None` when no span is stated.
    """
    spans = _spans(requirement)
    if not spans:
        return None
    document = spans[0].get("document")
    return document if isinstance(document, str) else "job"


def _span_offset(requirement: JsonDocument, name: str) -> int | None:
    """Return one offset of a proposed requirement's first span.

    Args:
        requirement: One parsed proposed requirement.
        name: Offset name, `start` or `end`.

    Returns:
        The integer offset, or `None` when the requirement states no span or the value is not an
        integer.
    """
    spans = _spans(requirement)
    if not spans:
        return None
    value = spans[0].get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _spans(requirement: JsonDocument) -> list[JsonDocument]:
    """Return the span objects one proposed requirement states.

    Args:
        requirement: One parsed proposed requirement.

    Returns:
        The span objects, empty when the requirement states none. A span that is not an object is
        dropped here and then fails the provenance metric, which is where it belongs.
    """
    spans = requirement.get("spans")
    if not isinstance(spans, list):
        return []
    return [
        cast("JsonDocument", span) for span in cast("list[object]", spans) if isinstance(span, dict)
    ]


def _basis_note(requirement: JsonDocument) -> str:
    """Return the inference note one proposed requirement carries.

    Args:
        requirement: One parsed proposed requirement.

    Returns:
        The note's text, or empty when the requirement states nothing about its basis. This is the
        "explicit inference label" an inferred requirement must carry to count as covered.
    """
    note = requirement.get("basis_note")
    return note if isinstance(note, str) else ""


@dataclass(frozen=True)
class IndexedCorpus:
    """The migrated temporary database one retrieval measurement reads.

    Attributes:
        scope: Synthetic owner and journey every search is authorised for.
        index: The real derived passage index of that database.
        passages: Every indexed passage, keyed by `span:<uuid7>`, read back through the index.
        snapshots: Source snapshots of the scope, keyed by identifier, as the notebook adapter reads
            them.
    """

    scope: Scope
    index: SqlitePassageIndex
    passages: Mapping[str, PassageRecord]
    snapshots: Mapping[str, SourceSnapshot]


@contextmanager
def _indexed_corpus(scenario: fixtures.ScenarioInputs) -> Generator[IndexedCorpus]:
    """Migrate a private database, capture the corpus's sources and index their passages.

    Args:
        scenario: Verified scenario whose sources are captured.

    Yields:
        The indexed corpus, which the retrieval measurement then questions.

    Raises:
        BenchmarkError: If the sources cannot be captured, or the rebuild disagrees with its rows.

    Notes:
        The database lives under a temporary directory that is deleted when the caller exits the
        block, so a run leaves no database behind. The clock and the identifier factory are pinned,
        so two runs allocate the same passage identifiers and the ranking comparison is about the
        ranking rather than about a random value.
    """
    with tempfile.TemporaryDirectory(prefix="roleward-benchmark-") as directory:
        database = Path(directory) / "benchmark.sqlite3"
        _migrate(database)
        engine = create_sqlite_engine(database)
        try:
            scope = _seed_scope(engine)
            library = SqliteNotebookLibrary(engine)
            minted = 0

            def mint() -> str:
                """Allocate the next passage identifier of this run's deterministic sequence.

                Returns:
                    A `span:<uuid7>` value whose tail is the allocation number.
                """
                nonlocal minted
                minted += 1
                return f"span:0190f3a0-0000-7000-8000-{minted:012d}"

            index = SqlitePassageIndex(engine, clock=lambda: _FIXED_TIME, id_factory=mint)
            source_texts: dict[str, str] = {}
            for snapshot in scenario.snapshots:
                stem = Path(snapshot.locator).stem
                if stem not in scenario.sources:
                    raise BenchmarkError(
                        f"{scenario.scenario_id}: {snapshot.locator} names no source the scenario "
                        "loaded"
                    )
                text = normalise_source_text(scenario.sources[stem])
                library.store_source(
                    scope,
                    CapturedSourceRecord(snapshot=snapshot, text=text),
                    created_at=_FIXED_TIME,
                )
                source_texts[snapshot.id] = text
            receipt = index.rebuild(scope)
            # A rebuild that does not verify its own rows cannot be the basis of a measurement.
            if receipt.expected_digest != receipt.stored_digest:
                raise BenchmarkError(
                    f"{scenario.scenario_id}: the passage rebuild did not verify its own rows"
                )
            passages = _indexed_passages(index, scope, source_texts)
            if len(passages) != receipt.written:
                raise BenchmarkError(
                    f"{scenario.scenario_id}: the passage sweep read {len(passages)} of "
                    f"{receipt.written} written passages"
                )
            snapshots = {
                record.snapshot.id: record.snapshot for record in library.source_records(scope)
            }
            yield IndexedCorpus(scope=scope, index=index, passages=passages, snapshots=snapshots)
        finally:
            engine.dispose()


#: The one instant every stored row of a benchmark run is written at, so a rebuild cannot differ by
#: timestamp. It is fixed rather than injected because no metric reads it.
_FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


def _migrate(database: Path) -> None:
    """Create one database and migrate it to head with this checkout's Alembic environment.

    Args:
        database: Destination file; its parent directory must exist.

    Raises:
        BenchmarkError: If the migration fails. Without the migrated schema no passage can be
            indexed, so the retrieval metric cannot be measured at all.
    """
    previous = os.environ.get(DATABASE_PATH_ENV)
    os.environ[DATABASE_PATH_ENV] = str(database)
    try:
        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
    except Exception as error:  # noqa: BLE001 - Alembic raises its own command errors
        raise BenchmarkError(f"the benchmark database could not be migrated: {error}") from error
    finally:
        # A developer's exported path is restored, so a benchmark run never re-points their shell.
        if previous is None:
            del os.environ[DATABASE_PATH_ENV]
        else:
            os.environ[DATABASE_PATH_ENV] = previous


def _seed_scope(engine: Engine) -> Scope:
    """Insert one synthetic owner and one journey, and return the retrieval scope.

    Args:
        engine: Engine over the freshly migrated database.

    Returns:
        The owner-and-journey authorisation every search takes first.
    """
    timestamp = _FIXED_TIME.isoformat()
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=timestamp))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic grounding benchmark journey",
                target_date=None,
                hours_per_week=JOURNEY_WEEK_MINUTES // 60,
                capacity_minutes=[JOURNEY_WEEK_MINUTES, JOURNEY_WEEK_MINUTES],
                updated_at=timestamp,
                version=1,
            )
        )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


def _indexed_passages(
    index: SqlitePassageIndex, scope: Scope, source_texts: Mapping[str, str]
) -> dict[str, PassageRecord]:
    """Read every indexed passage back through the index's own search entry.

    Args:
        index: The derived passage index of this run's database.
        scope: Owner and journey the searches are authorised for.
        source_texts: Stored source text keyed by snapshot identifier, the vocabulary source.

    Returns:
        Passage records keyed by `span:<uuid7>`, in sweep order. The sweep asks one query per
        distinct corpus term at the largest legal result count, so a passage holding any word of the
        corpus is returned by that word's query.
    """
    vocabulary = sorted(
        {term.casefold() for text in source_texts.values() for term in _TERM.findall(text)}
    )
    found: dict[str, PassageRecord] = {}
    for term in vocabulary:
        for passage in index.search(scope, PassageQuery(text=term, limit=MAX_SEARCH_LIMIT)):
            found.setdefault(passage.passage_id, passage)
    return found


def _resolve_supporting(
    scenario: fixtures.ScenarioInputs, indexed: IndexedCorpus
) -> dict[str, frozenset[str]]:
    """Resolve every supporting label to the passage the index holds it in.

    Args:
        scenario: Verified scenario whose corpus carries the labels.
        indexed: The indexed corpus the labels are resolved against.

    Returns:
        Question key to the passage identifiers its supporting labels resolve to.

    Raises:
        BenchmarkError: If the scenario carries no corpus, or a cited span is held by no indexed
            passage or by more than one, which would make the label ambiguous.
    """
    corpus = scenario.corpus
    if corpus is None:
        raise BenchmarkError(f"{scenario.scenario_id}: the scenario carries no corpus")
    resolved: dict[str, frozenset[str]] = {}
    for question in corpus.questions:
        holders: set[str] = set()
        for span_id in question.supporting_passage_ids:
            span = scenario.passages[span_id]
            found = [
                passage.passage_id
                for passage in indexed.passages.values()
                if passage.source_id == span.snapshot_id
                and passage.span_start <= span.start
                and span.end <= passage.span_end
            ]
            if len(found) != 1:
                raise BenchmarkError(
                    f"{span_id} must resolve to exactly one indexed passage, not {found}"
                )
            holders.add(found[0])
        resolved[question.key] = frozenset(holders)
    return resolved


def _measure_retrieval(scenario: fixtures.ScenarioInputs, indexed: IndexedCorpus) -> Metric:
    """Ask every labelled corpus question of the real retrieval entry and score recall@5.

    Args:
        scenario: Verified scenario whose corpus carries the questions and their packs.
        indexed: The indexed corpus the questions are asked of.

    Returns:
        The recall metric, whose denominator is the questions that carry a supporting label.

    Raises:
        BenchmarkError: If the scenario carries no corpus or a question names a pack the corpus does
            not declare.
    """
    corpus = scenario.corpus
    if corpus is None:
        raise BenchmarkError(f"{scenario.scenario_id}: the scenario carries no corpus")
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}
    supporting = _resolve_supporting(scenario, indexed)
    questions = tuple(
        RetrievalQuestion(key=question.key, supporting=supporting[question.key])
        for question in corpus.questions
    )
    ranked: dict[str, tuple[str, ...]] = {}
    for question in corpus.questions:
        pack = packs.get(question.pack_id)
        if pack is None:
            raise BenchmarkError(
                f"question {question.key} names pack {question.pack_id}, which the corpus does not "
                "declare"
            )
        manifest = retrieve_passages(
            indexed.scope,
            RetrievalRequest(
                query=question.question,
                pack=pack,
                target_version=question.target_version,
            ),
            index=indexed.index,
            snapshots=indexed.snapshots,
        )
        # Only the top five are scored, which is the depth LKRES §10 names; a shorter list is a
        # result of retrieval, not grounds for exclusion.
        ranked[question.key] = tuple(entry.span_id for entry in manifest.passages)[:TOP_K]
    return score_retrieval_recall_at_5(questions, ranked)


def _measure_citations(
    expectations: BenchmarkExpectations, evaluations_root: Path
) -> tuple[Metric, Metric]:
    """Judge every committed citation structurally and score it against the reviewed labels.

    Args:
        expectations: Reviewed expectations naming the citation labels and the annotation scenario.
        evaluations_root: Evaluations root the annotated scenario is read from.

    Returns:
        The structural-validity metric and the support metric.

    Raises:
        BenchmarkError: If the citation labels, the annotated scenario, its citation manifest, the
            pack or an answer document cannot be read, or the labels do not cover the committed
            citations one for one.
    """
    for reviewed in expectations.citations:
        # A label of another scenario would score one corpus's citation against another's answer.
        if reviewed.scenario != expectations.annotation_scenario:
            raise BenchmarkError(
                f"citation {reviewed.span_id} belongs to scenario {reviewed.scenario!r}, not to "
                f"{expectations.annotation_scenario!r}, which the expectations annotate"
            )
    scenario = fixtures.load_scenario(expectations.annotation_scenario, root=evaluations_root)
    if not scenario.citations:
        raise BenchmarkError(
            f"{expectations.annotation_scenario}: carries no citation manifest to validate"
        )
    pack = _lesson_pack(expectations, evaluations_root)
    source_texts = {
        snapshot.id: normalise_source_text(_source_text(scenario, snapshot.locator))
        for snapshot in scenario.snapshots
    }
    snapshots = {snapshot.id: snapshot for snapshot in scenario.snapshots}
    # `labelled` is keyed by the citation it expects, so the pairing between a committed citation
    # its reviewed expectation is exact rather than positional.
    labelled = {_citation_key(label): label for label in expectations.citations}
    records: list[CitationRecord] = []
    for citation in scenario.citations:
        # The answer the claim offsets address is the document its expectation names, so no answer
        # text is read by guesswork.
        key = _citation_key_from_citation(citation)
        label = labelled.get(key)
        if label is None:
            raise BenchmarkError(
                f"citation {citation.span_id} at claim [{citation.claim_start}:"
                f"{citation.claim_end}] has no reviewed expectation"
            )
        # Popping as the pairing is consumed leaves only unreached labels, which the check below
        # refuses, so a label can never be silently dropped from the denominator.
        del labelled[key]
        claim_text = _claim_text(scenario, label)
        result = validate_citation(
            citation=citation,
            pack=pack,
            claim_text=claim_text,
            passages=scenario.passages,
            snapshots=snapshots,
            source_texts=source_texts,
        )
        records.append(
            CitationRecord(
                key=label.span_id,
                outcome=result.outcome.value,
                expected_outcome=label.expected_validation,
                support=label.support,
            )
        )
    if labelled:
        # A label without a committed citation would shrink the denominator, so it is refused.
        raise BenchmarkError(
            f"reviewed citation expectation {sorted(labelled)[0]} names no committed citation"
        )
    return score_citation_support(tuple(records), _citation_labels(expectations))


def _claim_text(scenario: fixtures.ScenarioInputs, label: CitationLabel) -> str:
    """Return the frozen answer text one reviewed citation's claim offsets address.

    Args:
        scenario: Verified annotation scenario, whose answers the loader typed.
        label: Reviewed citation expectation naming the answer the claim belongs to.

    Returns:
        The answer text exactly as the loader read it.

    Raises:
        BenchmarkError: If the answer the expectation names is not one the scenario loaded, because
            then no claim span could be checked against it.
    """
    text = scenario.answers.get(label.answer)
    if text is None:
        raise BenchmarkError(
            f"citation {label.span_id} names answer {label.answer!r}, which the scenario does not "
            "load"
        )
    return text


def _citation_labels(expectations: BenchmarkExpectations) -> tuple[CitationRecord, ...]:
    """Render the reviewed citation labels as the records the scorer compares.

    Args:
        expectations: Reviewed expectations whose citation labels are measured.

    Returns:
        One record per label, carrying the expectation and the support judgement, so the scorer
        compares measured citations with reviewed ones and never with a second rule.
    """
    return tuple(
        CitationRecord(
            key=label.span_id,
            outcome=label.expected_validation,
            expected_outcome=label.expected_validation,
            support=label.support,
        )
        for label in expectations.citations
    )


def _citation_key(label: CitationLabel) -> tuple[str, int, int]:
    """Return the pairing key of one reviewed citation label.

    Args:
        label: Reviewed citation expectation.

    Returns:
        The span identifier with the claim offsets, which together identify one citation.
    """
    return (label.span_id, label.claim_start, label.claim_end)


def _citation_key_from_citation(citation: Citation) -> tuple[str, int, int]:
    """Return the pairing key of one committed citation.

    Args:
        citation: Committed citation record.

    Returns:
        The same key shape :func:`_citation_key` produces, so the two sides pair exactly.
    """
    return (citation.span_id, citation.claim_start, citation.claim_end)


def _lesson_pack(expectations: BenchmarkExpectations, evaluations_root: Path) -> LessonSourcePack:
    """Read the frozen source pack the committed citations are pinned to.

    Args:
        expectations: Reviewed expectations naming the annotated scenario.
        evaluations_root: Evaluations root the scenario sits under.

    Returns:
        The validated pack record.

    Raises:
        BenchmarkError: If the scenario carries no pack document or the document is not a pack.
    """
    relative = (
        f"evaluations/{fixtures.SCENARIOS_DIRECTORY}/{expectations.annotation_scenario}/pack.json"
    )
    path = _repository_file(relative)
    if not path.is_file():
        raise BenchmarkError(
            f"{relative}: is missing, so no citation can be validated against a pack"
        )
    document = _read_json_document(path, relative)
    try:
        return LessonSourcePack.model_validate(document)
    except ValidationError as error:
        raise BenchmarkError(f"{relative}: {_summarise(error)}") from error


def _source_text(scenario: fixtures.ScenarioInputs, locator: str) -> str:
    """Return the stored text of one snapshot's source document.

    Args:
        scenario: Verified scenario the snapshot belongs to.
        locator: Snapshot locator naming a `sources/<name>.md` document.

    Returns:
        The document text exactly as the loader read it.

    Raises:
        BenchmarkError: If the locator names no source the scenario loaded.
    """
    stem = Path(locator).stem
    text = scenario.sources.get(stem)
    if text is None:
        raise BenchmarkError(f"{locator}: names no source the scenario loaded")
    return text


def _measure_plan(expectations: BenchmarkExpectations) -> Metric:
    """Place the committed plan proposal with the real scheduler and score its weeks.

    Args:
        expectations: Reviewed expectations naming the proposal and the availability.

    Returns:
        The feasibility metric over the planned weeks, plus any plan-wide failure the scheduler
        reports.

    Raises:
        BenchmarkError: If the proposal or the constraints document cannot be read, the availability
            disagrees with the frozen journey, or the scheduler refuses the proposal.
    """
    plan_label = expectations.plan
    proposal_relative = plan_label.plan_proposal
    proposal_document = _read_json_document(_repository_file(proposal_relative), proposal_relative)
    try:
        proposal = PlanProposal.model_validate(proposal_document)
    except ValidationError as error:
        raise BenchmarkError(f"{proposal_relative}: {_summarise(error)}") from error
    constraints_relative = plan_label.constraints_document
    constraints = _journey_constraints(constraints_relative)
    availability = plan_label.availability
    # The expectation must agree with the frozen journey, or the metric would score the plan against
    # a capacity nobody approved.
    if constraints.week_capacity_minutes != availability.week_capacity_minutes:
        raise BenchmarkError(
            f"{constraints_relative}: declares {list(constraints.week_capacity_minutes)} minutes "
            f"week but the expectation declares {list(availability.week_capacity_minutes)}"
        )
    if constraints.total_cap_minutes != availability.total_cap_minutes:
        raise BenchmarkError(
            f"{constraints_relative}: declares a total cap of {constraints.total_cap_minutes} "
            f"minutes but the expectation declares {availability.total_cap_minutes}"
        )
    try:
        placement = schedule_plan(_schedule_request(proposal, availability))
    except (ValidationError, ValueError, RuntimeError) as error:
        raise BenchmarkError(
            f"{proposal_relative}: the scheduler refused the proposal: {error}"
        ) from error
    weeks = tuple(
        PlanWeekLoad(week=load.week, planned_minutes=load.scheduled_minutes)
        for load in placement.schedule.week_loads
    )
    metric = score_plan_feasibility(weeks, availability.week_capacity_minutes)
    # A deferral and a plan-wide cap overrun are real failures that no single week owns, so they are
    # named beside the week failures rather than folded into a week's line.
    extra = [f"deferred:{deferred.key}" for deferred in placement.deferred_activities]
    scheduled_total = placement.schedule.scheduled_minutes
    if scheduled_total > availability.total_cap_minutes:
        extra.append(
            f"total:{scheduled_total} minutes planned against a {availability.total_cap_minutes} "
            "minute cap"
        )
    if extra:
        return Metric(
            name=metric.name,
            numerator=metric.numerator,
            denominator=metric.denominator,
            source=metric.source,
            failures=metric.failures + tuple(extra),
        )
    return metric


def _journey_constraints(relative: str) -> JourneyConstraints:
    """Read the frozen journey constraints an expectation names.

    Args:
        relative: Repository-relative path of the constraints document.

    Returns:
        The validated constraints, whose capacity the plan is scored against.

    Raises:
        BenchmarkError: If the document cannot be read or is not a journey-constraints document.
    """
    document = _read_json_document(_repository_file(relative), relative)
    try:
        return JourneyConstraints.model_validate(document)
    except ValidationError as error:
        raise BenchmarkError(f"{relative}: {_summarise(error)}") from error


def _schedule_request(proposal: PlanProposal, availability: AvailabilityLabel) -> ScheduleRequest:
    """Build the scheduler request one proposal and one availability describe.

    Args:
        proposal: Validated planner proposal, whose keys become canonical identifiers.
        availability: Declared capacity per week and the plan-wide cap.

    Returns:
        The request `schedule_plan` places. Identifiers are minted deterministically from the
        proposal's own order, so two runs of the same proposal produce the same plan.
    """
    objectives = tuple(
        ObjectiveCandidate(
            key=objective.key,
            objective=LearningObjective(
                id=f"objective:{objective.key}",
                target_id=objective.target_id,
                observable_action=objective.observable_action,
                depth=objective.depth,
                essential=objective.essential,
                evidence_criteria=objective.criteria,
                version=FIXED_VERSION,
            ),
        )
        for objective in proposal.objectives
    )
    # Declaration order is the caller's priority rank, which the scheduler uses before the key, so
    # the placement depends on the proposal alone and never on a set iteration.
    activities = tuple(
        ActivityCandidate(
            key=activity.key,
            id=_minted_identifier("activity", position),
            title=activity.title,
            activity_type=activity.activity_type,
            objective_keys=activity.objective_keys,
            minutes=activity.minutes,
            deliverable=activity.deliverable,
            rationale=activity.rationale,
            priority=position,
            depends_on_keys=activity.depends_on_keys,
        )
        for position, activity in enumerate(proposal.activities, start=1)
    )
    return ScheduleRequest(
        plan_id=PLAN_ID,
        plan_version=FIXED_VERSION,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=FIXED_VERSION),),
        objectives=objectives,
        activities=activities,
        week_capacity_minutes=availability.week_capacity_minutes,
        total_cap_minutes=availability.total_cap_minutes,
    )


def _minted_identifier(prefix: str, position: int) -> ActivityId:
    """Mint one deterministic activity identifier for the plan measurement.

    Args:
        prefix: Instance identifier prefix, for example `activity`.
        position: One-based position of the item in the proposal.

    Returns:
        A lowercase UUIDv7-shaped identifier with a fixed tail, so two runs mint the same value and
        no clock or random source is read.
    """
    return f"{prefix}:0190f3a0-0000-7000-8000-{position:012x}"


def _measure_assessment(
    expectations: BenchmarkExpectations, evaluations_root: Path
) -> tuple[Metric, Metric]:
    """Judge every scripted case with the published rule and score agreement and false passes.

    Args:
        expectations: Reviewed expectations naming the rubric, the answers and the judgements.
        evaluations_root: Evaluations root the annotated scenario sits under.

    Returns:
        The agreement metric and the critical-false-pass metric, in that order.

    Raises:
        BenchmarkError: If a rubric, an answer document or a scripted judgement cannot be read, or
            the reviewed required criteria disagree with the frozen rubric record.
    """
    assessment = expectations.assessment
    ordinals = [label.attempt_number for label in assessment.cases]
    if len(set(ordinals)) != len(ordinals):
        raise BenchmarkError(
            "two assessment cases share an attempt ordinal; the scripted gateway selects its "
            "response by that ordinal, so each case must name its own attempt"
        )
    rubric = _rubric(assessment.rubric_contract)
    required = {criterion.id for criterion in rubric.criteria if criterion.required}
    if required != set(assessment.cases[0].required_criteria):
        raise BenchmarkError(
            f"{assessment.rubric}: reviewed required criteria disagree with the frozen rubric "
            f"record in {assessment.rubric_contract}"
        )
    scenario = fixtures.load_scenario(expectations.annotation_scenario, root=evaluations_root)
    cases: list[AssessmentCase] = []
    for label in assessment.cases:
        response_relative = label.judge_response
        response_document = _read_json_document(
            _repository_file(response_relative), response_relative
        )
        try:
            proposal = AssessorProposal.model_validate(response_document)
        except ValidationError as error:
            raise BenchmarkError(f"{response_relative}: {_summarise(error)}") from error
        answer = scenario.answers.get(label.answer)
        if answer is None:
            raise BenchmarkError(
                f"{assessment.answer_documents[label.answer]}: is named by case {label.id} but the "
                "scenario does not load it"
            )
        _require_excerpts_quote_the_answer(proposal, answer, response_relative)
        judged = aggregate_criterion_results(rubric, proposal.criterion_results)
        cases.append(
            AssessmentCase(
                id=label.id,
                expected_outcome=label.expected_outcome,
                judged_outcome=judged.value,
                criteria=tuple(
                    CriterionJudgement(
                        criterion_id=result.criterion_id,
                        outcome=result.outcome.value,
                        required=result.criterion_id in required,
                    )
                    for result in proposal.criterion_results
                ),
            )
        )
    measured = tuple(cases)
    # The false-pass metric counts only the cases the expectation names, the reviewed set the
    # set the dimension is judged on; an identifier naming no case was already refused at load time.
    claimed = set(assessment.critical_false_pass_cases)
    counted = tuple(case for case in measured if case.id in claimed)
    return score_assessment_agreement(measured), score_critical_false_passes(counted)


def _require_excerpts_quote_the_answer(proposal: AssessorProposal, answer: str, label: str) -> None:
    """Require every criterion excerpt to be the exact answer slice at its own offsets.

    Args:
        proposal: Scripted assessor judgement.
        answer: Frozen answer text the judgement was produced for.
        label: Path used in the failure message.

    Raises:
        BenchmarkError: If an excerpt is not the exact slice, which would mean the scripted
            judgement is not a judgement of this answer and no agreement figure about it is
            meaningful.
    """
    for result in proposal.criterion_results:
        excerpt = result.response_excerpt
        if answer[excerpt.start : excerpt.end] != excerpt.excerpt:
            raise BenchmarkError(
                f"{label}: the excerpt of {result.criterion_id} is not the answer slice at "
                f"[{excerpt.start}:{excerpt.end}]"
            )


def _rubric(relative: str) -> Rubric:
    """Read the frozen rubric record the scripted judgements are validated against.

    Args:
        relative: Repository-relative path of the document carrying the rubric, which is the
            committed planner proposal.

    Returns:
        The rubric the aggregate rule reads, with its required and critical flags.

    Raises:
        BenchmarkError: If the document cannot be read, is not a proposal, or carries no activity
            rubric. Without a frozen rubric no aggregate can be published.
    """
    document = _read_json_document(_repository_file(relative), relative)
    try:
        proposal = PlanProposal.model_validate(document)
    except ValidationError as error:
        raise BenchmarkError(f"{relative}: {_summarise(error)}") from error
    for position, activity in enumerate(proposal.activities, start=1):
        proposed = activity.rubric
        if proposed is None:
            continue
        criteria = tuple(
            RubricCriterion(
                id=criterion.id,
                statement=criterion.statement,
                observable_evidence=criterion.observable_evidence,
                required=criterion.required,
                critical=criterion.critical,
            )
            for criterion in proposed.criteria
        )
        return Rubric(
            id=proposed.id,
            activity_id=_minted_identifier("activity", position),
            version=proposed.version,
            criteria=criteria,
        )
    raise BenchmarkError(f"{relative}: carries no activity rubric, so no judgement can be scored")


def _corpus_facts(
    scenario: fixtures.ScenarioInputs,
    expectations: BenchmarkExpectations,
    evaluations_root: Path,
) -> dict[str, object]:
    """Name exactly what the report measured.

    Args:
        scenario: Verified scenario whose corpus was measured.
        expectations: Reviewed expectations the figures were measured against.
        evaluations_root: Evaluations root the scenario sits under.

    Returns:
        The corpus facts: scenario id, scenario manifest SHA-256, corpus version, pack, question,
        passage and domain counts, the annotated scenario, and the expectation document's digest.
    """
    corpus = scenario.corpus
    if corpus is None:  # pragma: no cover - the caller refuses a scenario without a corpus
        raise BenchmarkError(f"{scenario.scenario_id}: the scenario carries no corpus")
    manifest = (scenario.directory / fixtures.MANIFEST_FILENAME).read_bytes()
    path = expectations_path(scenario.scenario_id, evaluations_root)
    return {
        "annotation_scenario": expectations.annotation_scenario,
        "corpus_manifest": f"evaluations/{fixtures.MANIFESTS_DIRECTORY}/"
        f"corpus.{scenario.scenario_id}.v{corpus.version}.json",
        "corpus_version": corpus.version,
        "domains": len(corpus.domains),
        "expectations_file": f"{BENCHMARK_DIRECTORY}/{path.name}",
        "expectations_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "packs": len(corpus.packs),
        "passages": len(scenario.passages),
        "questions": len(corpus.questions),
        "scenario": scenario.scenario_id,
    }


def _label_counts(expectations: BenchmarkExpectations) -> LabelCounts:
    """Count the reviewed and pending labels the measured expectations contribute.

    Args:
        expectations: Reviewed expectations the run measured against.

    Returns:
        The counts, one label per review-status statement the document carries: the extraction
        pairing, the plan availability, each gold requirement, each citation expectation, and each
        assessment case together with its expected outcome. The two sides are reported apart, so a
        reader can see how much of the report rests on a settled judgement.
    """
    statuses = [expectations.requirement_extraction.review_status]
    statuses.append(expectations.plan.availability.review_status)
    statuses.extend(label.review_status for label in expectations.requirements)
    statuses.extend(label.review_status for label in expectations.citations)
    statuses.extend(case.review_status for case in expectations.assessment.cases)
    statuses.extend(case.expected_outcome_review_status for case in expectations.assessment.cases)
    pending = sum(1 for status in statuses if status == PENDING)
    return LabelCounts(reviewed=len(statuses) - pending, pending=pending)


if __name__ == "__main__":
    raise SystemExit(main())
