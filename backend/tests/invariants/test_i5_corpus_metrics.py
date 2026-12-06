"""P.01b: measure the seed corpus with the real lexical retrieval entry and pin the result.

The corpus now reaches the size LKRES §10 proposes — twelve objective packs, twenty-seven reviewed
passages and twenty-four labelled questions across three domains — but nothing measured retrieval
over it. This module is that measurement, and it is written to be repeatable rather than argued
with: it migrates a private database from the session template, captures the committed `i2-i4`
scenario's sources through the real notebook adapter, indexes their passages with the real derived
index, and then asks each of the twenty-four labelled questions of `retrieve_passages`. No model, no
provider, no network and no wall clock take part, so the same corpus yields the same numbers on
every run.

The two metrics, defined once here and computed once in `_measure`
----------------------------------------------------------------------------------------------
``recall@5`` is

    #(questions whose top five kept passages hold at least one supporting passage)
    ------------------------------------------------------------------------------
              #(questions that carry at least one supporting label)

The denominator is therefore the labelled questions minus the `missing` ones, whose case means the
corpus holds no supporting passage at all; those are excluded and counted separately, because a
question with no gold passage cannot be recalled. Every other question counts, including one whose
top five is shorter than five — a short list is a result of retrieval, not grounds for exclusion.

``support precision`` is

    #(passages kept in the top five that the question labels supporting)
    ------------------------------------------------------------------
                #(passages kept in the top five, over all questions)

Its denominator is every kept passage in the corpus, not every labelled question. It counts all
three kinds of miss against precision: a passage the question labels irrelevant, a passage of a
`missing` question (which labels nothing supporting by definition), and a passage the question does
not address at all — labelled by a different question, or labelled by none, as the scope preamble
the index chunks beside a source's cited guidance body is. None of those is excluded to make the
figure look better; the report states the split so the shortfall is legible.

What these numbers are not
--------------------------
This is a machine-computed lexical retrieval measurement over synthetic, hand-written sources. It is
**not** the human-reviewed gold benchmark LKRES §10 describes: nobody has reviewed the citation
support of a claim against a passage here, and support precision is a labelling agreement, not a
judgement that a passage entails an answer. The report at `docs/evidence/i2/i4/corpus-metrics.md`
states both numbers with their denominators and their LKRES §10 targets; this module asserts that
the report and the measurement still agree, so a change in retrieval, in the corpus or in a label
cannot leave the report claiming a number nobody can reproduce.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, insert

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS
from roleward.dev import fixtures
from roleward.engine.contracts.notebook import LessonSourcePack, PassageOrigin
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.ports.passages import MAX_SEARCH_LIMIT, PassageQuery, PassageRecord
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime import notebook

#: The committed seed scenario whose corpus is measured, and the case whose questions carry no gold.
SCENARIO_ID: Final[str] = "i2-i4"
MISSING_CASE: Final[str] = "missing"

#: The committed evidence report this measurement is pinned to (repo root is three levels up).
REPORT_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / "docs" / "evidence" / "i2" / "i4" / "corpus-metrics.md"
)

#: Synthetic principal and journey the corpus is captured under; no learner data is involved.
OWNER: Final[str] = "owner:i5-corpus-metrics"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000004a1"

#: The one instant every stored row is written at, so a rebuild cannot differ by timestamp.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

#: Reading depth the two metrics score. LKRES §10 names the top five, not the whole manifest.
TOP_K: Final[int] = 5

#: The LKRES §10 gates the report compares both numbers against, as the report writes them.
RECALL_TARGET: Final[str] = "80 %"
SUPPORT_PRECISION_TARGET: Final[str] = "90 %"

#: How many decimal places the report states a rate with, and what it prints at a zero denominator.
RATE_PLACES: Final[int] = 1
UNDEFINED_RATE: Final[str] = "n/a"

#: Most retained floating-point error a rate and the report's figure may differ by.
RATE_TOLERANCE: Final[float] = 0.05

#: One term of the corpus vocabulary: a run of letters and digits, as the index tokenises.
_TERM: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")


def _rate(numerator: int, denominator: int) -> float:
    """Return one ratio as a percentage, or `nan` when it has no denominator.

    Args:
        numerator: Counted successes.
        denominator: Counted opportunities; zero when the metric is undefined for this corpus.

    Returns:
        The percentage, or `float("nan")` for an empty denominator, so a caller can tell "zero
        percent" apart from "nothing to divide by" and neither is reported as the other.
    """
    if denominator == 0:
        return float("nan")
    return 100.0 * numerator / denominator


def _format_rate(numerator: int, denominator: int) -> str:
    """Render one ratio exactly as the committed report writes it.

    Args:
        numerator: Counted successes.
        denominator: Counted opportunities.

    Returns:
        ``"n/d (p.p%)"``, or ``"n/d (n/a)"`` when the denominator is zero. Rounding is Python's own,
        so the report and this format cannot disagree about a half-way value.
    """
    rate = _rate(numerator, denominator)
    rendered = UNDEFINED_RATE if rate != rate else f"{rate:.{RATE_PLACES}f}%"
    return f"{numerator}/{denominator} ({rendered})"


@dataclass(frozen=True, slots=True)
class CaseScore:
    """What one LKRES §10 corpus case scored under the two metrics.

    Attributes:
        case: The corpus case, for example `adequate` or `version_sensitive`.
        questions: Questions in this case, so a per-case line states its own denominator.
        scored_questions: Those with at least one supporting label, the case's recall denominator.
        recalled_questions: Those whose top five held at least one supporting passage.
        kept_passages: Passages this case's questions kept in their top five.
        supporting_kept: How many of those the question labelled supporting.
    """

    case: str
    questions: int
    scored_questions: int
    recalled_questions: int
    kept_passages: int
    supporting_kept: int


@dataclass(frozen=True, slots=True)
class Measurement:
    """One run of the harness over the whole corpus.

    Attributes:
        case_scores: Per-case scores, in the corpus case order the fixture contract declares.
        questions: Every labelled question the corpus carries; the evidence denominator for scope.
        scored_questions: Questions with a supporting label; the `recall@5` denominator.
        recalled_questions: Questions whose top five held a supporting passage.
        kept_passages: Every passage kept in any question's top five.
        supporting_kept: How many of those kept passages were labelled supporting.
        labelled_irrelevant_kept: Kept passages the same question explicitly labels irrelevant.
        other_kept: Kept passages that are neither supporting nor irrelevant for this question:
            they are labelled by another question, or by none, as the chunk of a source's scope
            preamble is. They count against precision because they were kept.
        missed: Keys of the scored questions whose top five held no supporting passage.
        ranked: Passage identifiers each question kept in its top five, by question key, so two
            runs can be compared without running retrieval again.
    """

    case_scores: tuple[CaseScore, ...]
    questions: int
    scored_questions: int
    recalled_questions: int
    kept_passages: int
    supporting_kept: int
    labelled_irrelevant_kept: int
    other_kept: int
    missed: tuple[str, ...]
    ranked: Mapping[str, tuple[str, ...]]


def _captured_records(scenario: fixtures.ScenarioInputs) -> tuple[CapturedSourceRecord, ...]:
    """Build the captured source document of every snapshot the scenario froze.

    The text is the scenario's own file bytes, normalised exactly as the loader normalised them, so
    the snapshot's recorded content hash describes the text the index then chunks.

    Args:
        scenario: Verified seed scenario.

    Returns:
        One captured record per snapshot, in manifest order.

    Raises:
        AssertionError: If a snapshot's locator does not name a source file the scenario loaded.
    """
    records: list[CapturedSourceRecord] = []
    for snapshot in scenario.snapshots:
        stem = Path(snapshot.locator).stem
        assert stem in scenario.sources, snapshot.locator
        records.append(
            CapturedSourceRecord(
                snapshot=snapshot, text=normalise_source_text(scenario.sources[stem])
            )
        )
    return tuple(records)


def _indexed_passages(
    index: SqlitePassageIndex, scope: Scope, source_texts: Mapping[str, str]
) -> dict[str, PassageRecord]:
    """Read every indexed passage of the scope through the index's own search entry.

    The index exposes no "list the rows" read, so the harness asks one query per distinct corpus
    term at the largest legal result count: a passage that holds any word of the corpus is returned
    by that word's query. A passage no vocabulary term matches would be invisible here, so the
    fixture proves the swept count equals the count the rebuild wrote.

    Args:
        index: The derived passage index of this test's database.
        scope: Owner and journey the searches are authorised for.
        source_texts: Stored source text keyed by snapshot identifier, the vocabulary source.

    Returns:
        Passage records keyed by `span:<uuid7>` identifier, in sweep order.
    """
    vocabulary = sorted(
        {term.casefold() for text in source_texts.values() for term in _TERM.findall(text)}
    )
    found: dict[str, PassageRecord] = {}
    for term in vocabulary:
        for passage in index.search(scope, PassageQuery(text=term, limit=MAX_SEARCH_LIMIT)):
            found.setdefault(passage.passage_id, passage)
    return found


def _resolve(span_id: str, span: SourceSpan, indexed: Mapping[str, PassageRecord]) -> str:
    """Return the one indexed passage that holds a cited gold span.

    A citation span is a character window inside a source; a derived passage is the chunk the index
    cut, which is at least as wide as the citation because the corpus keeps every passage to one
    whole section body. The mapping is therefore containment, not equality, and it must be unique:
    two chunks holding the same citation would make the label ambiguous.

    Args:
        span_id: `span:<uuid7>` identifier the corpus labels.
        span: The cited window, in the offsets of its own snapshot's text.
        indexed: Every passage the index holds for this scope.

    Returns:
        The passage identifier the label resolves to.

    Raises:
        AssertionError: If no indexed passage holds the span, or more than one does.
    """
    holders = [
        passage.passage_id
        for passage in indexed.values()
        if passage.source_id == span.snapshot_id
        and passage.span_start <= span.start
        and span.end <= passage.span_end
    ]
    assert len(holders) == 1, (
        f"{span_id} must resolve to exactly one indexed passage, not {holders}"
    )
    return holders[0]


def _resolved_labels(
    scenario: fixtures.ScenarioInputs, indexed: Mapping[str, PassageRecord], *, supporting: bool
) -> dict[str, frozenset[str]]:
    """Resolve every labelled gold span of the corpus to the passage the index holds it in.

    Args:
        scenario: Verified seed scenario, whose corpus carries the labels.
        indexed: Every passage the index holds for this scope.
        supporting: Whether to resolve the supporting labels or the irrelevant ones.

    Returns:
        Question key to the passage identifiers its labels resolve to.

    Raises:
        AssertionError: If the scenario carries no corpus.
    """
    corpus = scenario.corpus
    assert corpus is not None, "the seed scenario must carry corpus.json"
    resolved: dict[str, frozenset[str]] = {}
    for question in corpus.questions:
        cited = question.supporting_passage_ids if supporting else question.irrelevant_passage_ids
        resolved[question.key] = frozenset(
            _resolve(span_id, scenario.passages[span_id], indexed) for span_id in cited
        )
    return resolved


def _manifest(
    scope: Scope,
    pack: LessonSourcePack,
    question: str,
    target_version: str | None,
    *,
    index: SqlitePassageIndex,
    snapshots: Mapping[str, SourceSnapshot],
) -> notebook.ContextManifest:
    """Ask the real retrieval entry one labelled question under its own frozen pack.

    Args:
        scope: Owner and journey the retrieval is authorised for.
        pack: Frozen pack version the question's lesson reads, which is the frozen selection.
        question: The question text, exactly as the corpus labels it, used as the query.
        target_version: Version the question asks about, or `None` when it asks about none.
        index: The derived passage index of this test's database.
        snapshots: Source snapshots of the scope, read through the notebook adapter.

    Returns:
        The context manifest the retrieval built.
    """
    request = notebook.RetrievalRequest(query=question, pack=pack, target_version=target_version)
    return notebook.retrieve_passages(scope, request, index=index, snapshots=snapshots)


def _measure(
    scope: Scope,
    scenario: fixtures.ScenarioInputs,
    indexed: Mapping[str, PassageRecord],
    *,
    index: SqlitePassageIndex,
    snapshots: Mapping[str, SourceSnapshot],
) -> Measurement:
    """Score every labelled question and return the two metrics with their denominators.

    This is the one place either metric is computed. Each question is asked once; its top five kept
    passages are intersected with the passages its supporting labels resolve to for `recall@5`, and
    the same kept list is classified for support precision.

    The loop keeps three invariants: every kept passage is classified exactly once, the recall
    denominator only grows for a question with a supporting label, and the per-case tally sums to
    the overall totals, because a reader must be able to add the report's rows up and land on the
    headline figure.

    Args:
        scope: Owner and journey the retrieval is authorised for.
        scenario: Verified seed scenario whose corpus carries the questions and their packs.
        indexed: Every passage the index holds, which the labels are resolved against.
        index: The derived passage index.
        snapshots: Source snapshots of the scope.

    Returns:
        The measurement, with per-case scores, both totals and the questions that missed.

    Raises:
        AssertionError: If the scenario carries no corpus, or a question keeps no passage.
    """
    corpus = scenario.corpus
    assert corpus is not None, "the seed scenario must carry corpus.json"
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}
    supporting_labels = _resolved_labels(scenario, indexed, supporting=True)
    irrelevant_labels = _resolved_labels(scenario, indexed, supporting=False)
    case_order = [case.value for case in fixtures.CorpusCase]
    # One row per case: questions, scored questions, recalled questions, kept, supporting kept.
    tally = {case: [0, 0, 0, 0, 0] for case in case_order}
    ranked: dict[str, tuple[str, ...]] = {}
    missed: list[str] = []
    scored = recalled = kept_total = support_total = irrelevant_total = other_total = 0
    for question in corpus.questions:
        manifest = _manifest(
            scope,
            packs[question.pack_id],
            question.question,
            question.target_version,
            index=index,
            snapshots=snapshots,
        )
        top = tuple(entry.span_id for entry in manifest.passages)[:TOP_K]
        assert top, f"{question.key} retrieved no passage at all"
        ranked[question.key] = top
        support = supporting_labels[question.key]
        hits = [passage_id for passage_id in top if passage_id in support]
        kept_total += len(top)
        support_total += len(hits)
        # The two non-supporting buckets are split so the report can explain its shortfall instead
        # of asserting a number: a passage this question calls irrelevant, and a passage it does not
        # address (one labelled by another question, or by none where the index chunked a
        # source's scope preamble beside its cited guidance body).
        irrelevant = irrelevant_labels[question.key]
        irrelevant_total += sum(1 for passage_id in top if passage_id in irrelevant)
        other_total += sum(
            1 for passage_id in top if passage_id not in support and passage_id not in irrelevant
        )
        case_tally = tally[question.case.value]
        case_tally[0] += 1
        case_tally[3] += len(top)
        case_tally[4] += len(hits)
        # A question the corpus labels with no supporting passage cannot be recalled and is
        # excluded from that metric rather than scored as a failure; it is still counted above, and
        # its kept passages still count against support precision.
        if not support:
            continue
        scored += 1
        case_tally[1] += 1
        if hits:
            recalled += 1
            case_tally[2] += 1
        else:
            missed.append(question.key)
    return Measurement(
        case_scores=tuple(
            CaseScore(
                case=case,
                questions=tally[case][0],
                scored_questions=tally[case][1],
                recalled_questions=tally[case][2],
                kept_passages=tally[case][3],
                supporting_kept=tally[case][4],
            )
            for case in case_order
            if tally[case][0]
        ),
        questions=len(corpus.questions),
        scored_questions=scored,
        recalled_questions=recalled,
        kept_passages=kept_total,
        supporting_kept=support_total,
        labelled_irrelevant_kept=irrelevant_total,
        other_kept=other_total,
        missed=tuple(missed),
        ranked=ranked,
    )


def _report_text() -> str:
    """Read the committed evidence report this measurement is pinned to.

    Returns:
        The report's text.

    Raises:
        AssertionError: If the report is missing, which would leave the measurement unpinned.
    """
    assert REPORT_PATH.is_file(), REPORT_PATH
    return REPORT_PATH.read_text(encoding="utf-8")


def _report_figures(marker: str) -> tuple[int, int, float]:
    """Read one metric's numerator, denominator and rate out of the committed report.

    The report writes each figure as ``marker: `n/d (p.p%)```, which is the same string the
    measurement renders, so a number can only be claimed in the report if a reader can find it there
    and the test can parse it back.

    Args:
        marker: The report label that introduces one metric, without the numbers.

    Returns:
        The numerator, the denominator and the rate as a percentage.

    Raises:
        AssertionError: Unless the report states the metric exactly once in the expected shape.
    """
    matches = re.findall(rf"{re.escape(marker)}: `(\d+)/(\d+) \(([\d.]+)%\)`", _report_text())
    assert len(matches) == 1, f"{marker} must be stated exactly once in {REPORT_PATH.name}"
    numerator, denominator, rate = matches[0]
    return int(numerator), int(denominator), float(rate)


@dataclass(frozen=True, slots=True)
class Corpus:
    """The indexed corpus one test measures, with everything the assertions need beside it.

    Attributes:
        scenario: Verified seed scenario the corpus came from.
        indexed: Every passage the derived index holds for the scope.
        snapshots: Source snapshots of the scope, keyed by identifier.
        written: Passages the rebuild reported it wrote, so the sweep can be proven complete.
    """

    scenario: fixtures.ScenarioInputs
    indexed: Mapping[str, PassageRecord]
    snapshots: Mapping[str, SourceSnapshot]
    written: int


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scenario() -> fixtures.ScenarioInputs:
    """Load the committed seed scenario through the read-only loader.

    Returns:
        The verified scenario inputs, whose corpus and passages are already contract-validated.
    """
    return fixtures.load_scenario(SCENARIO_ID)


@pytest.fixture()
def scope(engine: Engine) -> Scope:
    """Seed one synthetic owner with one journey and return the retrieval scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner-and-journey authorisation every read takes first.
    """
    timestamp = FIXED_TIME.isoformat()
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=timestamp))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic corpus metrics journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=timestamp,
                version=1,
            )
        )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def library(engine: Engine) -> SqliteNotebookLibrary:
    """Build the notebook adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the corpus sources are captured through.
    """
    return SqliteNotebookLibrary(engine)


@pytest.fixture()
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the derived passage index with a pinned clock and a deterministic identifier factory.

    The passage identifier is minted by the index, not stored in the corpus, so the factory is a
    counter: two runs allocate the same identifiers, which keeps a ranking comparison between them
    about the ranking rather than about a random identifier.

    Args:
        engine: This test's engine.

    Returns:
        The index whose passages are reproducible across runs.
    """
    minted = 0

    def mint() -> str:
        """Allocate the next passage identifier of this test's deterministic sequence.

        Returns:
            A `span:<uuid7>` value whose tail is the allocation number.
        """
        nonlocal minted
        minted += 1
        return f"span:0190f3a0-0000-7000-8000-{minted:012d}"

    return SqlitePassageIndex(engine, clock=lambda: FIXED_TIME, id_factory=mint)


@pytest.fixture()
def corpus(
    scenario: fixtures.ScenarioInputs,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> Corpus:
    """Capture the committed scenario's sources, index their passages and prove the sweep complete.

    Args:
        scenario: Verified seed scenario.
        scope: This test's owner and journey.
        library: Source storage the committed sources are captured through.
        index: Derived passage index, rebuilt once after the captures.

    Returns:
        The indexed corpus, with every passage the rebuild wrote.

    Raises:
        AssertionError: If the rebuild disagrees with its own rows, or the term sweep used to read
            the passages back missed one.
    """
    records = _captured_records(scenario)
    for record in records:
        library.store_source(scope, record, created_at=FIXED_TIME)
    receipt = index.rebuild(scope)
    assert receipt.expected_digest == receipt.stored_digest, "the rebuild must verify its own rows"
    source_texts = {record.snapshot.id: record.text for record in records}
    indexed = _indexed_passages(index, scope, source_texts)
    assert len(indexed) == receipt.written, (
        "the term sweep must read back every passage the rebuild wrote"
    )
    snapshots = {record.snapshot.id: record.snapshot for record in library.source_records(scope)}
    return Corpus(scenario=scenario, indexed=indexed, snapshots=snapshots, written=receipt.written)


def test_every_gold_label_resolves_to_one_indexed_passage(corpus: Corpus) -> None:
    """Every supporting and irrelevant label names exactly one passage the index really holds."""
    scenario = corpus.scenario
    assert len(corpus.indexed) == corpus.written
    supporting = _resolved_labels(scenario, corpus.indexed, supporting=True)
    irrelevant = _resolved_labels(scenario, corpus.indexed, supporting=False)
    corpus_document = scenario.corpus
    assert corpus_document is not None
    for question in corpus_document.questions:
        if question.case.value == MISSING_CASE:
            assert not supporting[question.key], question.key
        else:
            assert supporting[question.key], question.key
        assert question.irrelevant_passage_ids, question.key
        assert supporting[question.key].isdisjoint(irrelevant[question.key]), question.key
    resolved = {passage_id for labels in supporting.values() for passage_id in labels}
    resolved |= {passage_id for labels in irrelevant.values() for passage_id in labels}
    assert len(resolved) == len(scenario.passages)
    assert resolved <= set(corpus.indexed)


def test_the_labelled_corpus_carries_the_questions_the_metrics_need(corpus: Corpus) -> None:
    """The corpus holds twenty-four questions, of which nineteen carry a supporting label."""
    corpus_document = corpus.scenario.corpus
    assert corpus_document is not None
    assert len(corpus_document.questions) == 24
    missing = [q for q in corpus_document.questions if q.case.value == MISSING_CASE]
    assert len(missing) == 5
    assert all(not question.supporting_passage_ids for question in missing)
    assert sum(1 for q in corpus_document.questions if q.supporting_passage_ids) == 19
    assert len({entry.pack.id for entry in corpus_document.packs}) == 12
    assert corpus_document.lkres_target.packs == 12
    assert corpus_document.lkres_target.questions == 24
    assert len({question.pack_id for question in corpus_document.questions}) == 12


def test_the_pack_band_precedes_the_library_in_every_question(
    scope: Scope, corpus: Corpus, index: SqlitePassageIndex
) -> None:
    """Each question's frozen selection forms the first band, and no question retrieves nothing."""
    corpus_document = corpus.scenario.corpus
    assert corpus_document is not None
    packs = {entry.pack.id: entry.pack for entry in corpus_document.packs}
    for question in corpus_document.questions:
        pack = packs[question.pack_id]
        manifest = _manifest(
            scope,
            pack,
            question.question,
            question.target_version,
            index=index,
            snapshots=corpus.snapshots,
        )
        assert manifest.passages, question.key
        assert manifest.query == question.question
        assert manifest.target_version == question.target_version
        assert manifest.mode is notebook.RetrievalMode.PACK_THEN_LIBRARY
        # LKRES §4 retrieval order: every pack passage ranks before every library passage, so the
        # frozen selection is the first band of every question's context.
        origins = [entry.origin for entry in manifest.passages]
        first_library = (
            origins.index(PassageOrigin.LIBRARY)
            if PassageOrigin.LIBRARY in origins
            else len(origins)
        )
        assert all(origin is PassageOrigin.PACK for origin in origins[:first_library]), question.key
        assert all(origin is PassageOrigin.LIBRARY for origin in origins[first_library:])
        assert any(
            entry.snapshot_id in pack.selected_snapshot_ids for entry in manifest.passages
        ), question.key


def test_the_ranking_is_stable_across_two_runs_with_shuffled_inputs(
    scope: Scope, corpus: Corpus, index: SqlitePassageIndex
) -> None:
    """The measurement is a function of the corpus: two runs, reversed mappings, agree exactly."""
    first = _measure(
        scope, corpus.scenario, corpus.indexed, index=index, snapshots=corpus.snapshots
    )
    second = _measure(
        scope,
        fixtures.load_scenario(SCENARIO_ID),
        dict(reversed(list(corpus.indexed.items()))),
        index=index,
        snapshots=dict(reversed(list(corpus.snapshots.items()))),
    )

    assert first == second
    assert sorted(first.ranked) == sorted(second.ranked)
    for key, ranking in first.ranked.items():
        assert ranking == second.ranked[key], key
    assert first.missed == second.missed


def test_the_measurement_is_the_two_metrics_the_report_states(
    scope: Scope, corpus: Corpus, index: SqlitePassageIndex
) -> None:
    """Both metrics equal the committed report's figures, or the pin fails and the report is stale.

    This is the drift gate: a change in retrieval, in the corpus or in a label that moves either
    number fails here until `docs/evidence/i2/i4/corpus-metrics.md` is updated in the same change.
    The report is read, never rewritten.
    """
    measured = _measure(
        scope, corpus.scenario, corpus.indexed, index=index, snapshots=corpus.snapshots
    )

    recall = _report_figures("recall@5")
    precision = _report_figures("support precision")
    assert recall[0] == measured.recalled_questions
    assert recall[1] == measured.scored_questions
    assert abs(recall[2] - _rate(measured.recalled_questions, measured.scored_questions)) < (
        RATE_TOLERANCE
    )
    assert precision[0] == measured.supporting_kept
    assert precision[1] == measured.kept_passages
    assert abs(precision[2] - _rate(measured.supporting_kept, measured.kept_passages)) < (
        RATE_TOLERANCE
    )
    # The denominators are the ones the definitions above state, so a percentage is never ambiguous.
    assert measured.scored_questions < measured.questions
    assert measured.kept_passages == sum(len(top) for top in measured.ranked.values())
    # Every kept passage falls in exactly one of the three buckets the report states: supporting
    # for this question, irrelevant for this question, or labelled by some other question or not at
    # all.
    assert (
        measured.supporting_kept + measured.labelled_irrelevant_kept + measured.other_kept
        == measured.kept_passages
    )

    report = _report_text()
    for figure in (
        _format_rate(measured.recalled_questions, measured.scored_questions),
        _format_rate(measured.supporting_kept, measured.kept_passages),
    ):
        assert figure in report, f"the report must state {figure}"
    assert sum(score.questions for score in measured.case_scores) == measured.questions
    per_case_scored = sum(score.scored_questions for score in measured.case_scores)
    assert per_case_scored == measured.scored_questions
    assert sum(score.kept_passages for score in measured.case_scores) == measured.kept_passages
    assert sum(score.supporting_kept for score in measured.case_scores) == measured.supporting_kept
    for score in measured.case_scores:
        assert _format_rate(score.recalled_questions, score.scored_questions) in report, score.case
        assert _format_rate(score.supporting_kept, score.kept_passages) in report, score.case
    labels = _resolved_labels(corpus.scenario, corpus.indexed, supporting=True)
    for key, top in measured.ranked.items():
        # Each question's own line states how many of its kept passages were supporting.
        supporting = sum(1 for passage_id in top if passage_id in labels[key])
        assert f"| `{key}` | {supporting}/{len(top)} |" in report, key


def test_the_report_states_its_corpus_targets_and_its_own_limitation() -> None:
    """The report names the corpus, both LKRES targets, the verdicts and what it cannot claim."""
    report = _report_text()
    corpus_document = fixtures.load_scenario(SCENARIO_ID).corpus
    assert corpus_document is not None

    assert "i2-i4" in report
    assert "evaluations/scenarios/i2-i4/" in report
    assert str(corpus_document.lkres_target.packs) in report
    assert str(corpus_document.lkres_target.questions) in report
    assert str(corpus_document.lkres_target.domains) in report
    assert RECALL_TARGET in report
    assert SUPPORT_PRECISION_TARGET in report
    # The honest limitation: machine-computed, synthetic, lexical and not a human-reviewed gold set.
    for phrase in ("machine-computed", "synthetic", "lexical", "human-reviewed", "gold benchmark"):
        assert phrase in report, phrase
    assert "not" in report
    # Both verdicts are stated, not left to be inferred from a table alone.
    assert "met" in report
    assert "not met" in report
