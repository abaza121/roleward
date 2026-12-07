"""L5.04 proof that the seed objective corpus reaches the size LKRES §10 proposes.

`docs/job-readiness-platform-learning-knowledge-research-spec.md` §10 asks for at least twelve
objective packs (four per domain) across the backend, CUDA and game-engineering fixture domains,
twenty-four tutor questions including eight insufficient, conflicting or version-sensitive cases,
and labelled supporting and irrelevant passages. The corpus grew to that size in P.01a-b, so this
module proves the size instead of restating it, and every figure is recomputed from the committed
bytes rather than typed in as a claim:

* the target itself is read out of §10 of the specification in this repository, so a changed
  specification or a stale `lkres_target` in the corpus document fails here;
* a pack's domain is derived from the note codes of the sources it selects, so "four packs per
  domain" is counted rather than inferred from prose;
* every question declares a case and labels passages of its own pack, and no pack passage is left
  unlabelled, so a question is never scored against support it never named;
* the insufficient, conflicting and version-sensitive cases LKRES §10 asks for exist, and each
  carries the labels its own case can be scored against;
* every supporting label resolves to a pack passage;
* the reviewed and pending human labels are counted separately, with their denominators, from the
  one committed review record that settles them for this scenario;
* the corpus registry still records the counts and the exact hash of every file it pins;
* the corpus carries no real person, employer or URL, and each source states that it is invented.

Scope: synthetic, offline repository data only. Nothing here fetches, renders, calls a model or
writes a file, and the mutation-free checks run against the committed tree.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from roleward.dev import fixtures
from roleward.dev.fixtures import (
    ANNOTATIONS_DIRECTORY,
    CORPUS_FILENAME,
    DEFAULT_EVALUATIONS_ROOT,
    MANIFEST_FILENAME,
    MANIFESTS_DIRECTORY,
    SCENARIOS_DIRECTORY,
    SOURCES_DIRECTORY,
    CorpusCase,
    CorpusManifest,
    ObjectiveCorpus,
    ScenarioInputs,
    corpus_content_hash,
    load_scenario,
    passage_set_hash,
)

#: The committed seed corpus this module proves, and the registry that pins it.
SCENARIO_ID: Final[str] = "i2-i4"
REGISTRY_FILENAME: Final[str] = "corpus.i2-i4.v1.json"

#: The three fixture domains LKRES §10 names, in the order the corpus declares them.
BACKEND_DOMAIN: Final[str] = "backend engineering"
GPU_DOMAIN: Final[str] = "GPU accelerator engineering"
GAME_DOMAIN: Final[str] = "game engineering"
DECLARED_DOMAINS: Final[frozenset[str]] = frozenset({BACKEND_DOMAIN, GPU_DOMAIN, GAME_DOMAIN})

#: Note-code prefix of every synthetic source, mapped to the domain that source belongs to.
#:
#: A pack selects snapshot identifiers, not domains, so the domain of a pack is derived from the
#: codes of the notes it selects: REL, IDM, DI and DST are the backend notes; CUD and GPU are the
#: accelerator notes; GAM is the game-engineering notes. A prefix missing here fails the domain
#: test rather than being counted into an arbitrary domain.
DOMAIN_BY_NOTE_PREFIX: Final[Mapping[str, str]] = {
    "REL": BACKEND_DOMAIN,
    "IDM": BACKEND_DOMAIN,
    "DI": BACKEND_DOMAIN,
    "DST": BACKEND_DOMAIN,
    "CUD": GPU_DOMAIN,
    "GPU": GPU_DOMAIN,
    "GAM": GAME_DOMAIN,
}

#: `Synthetic <topic> note <CODE>: <title>`, the heading every corpus source carries.
NOTE_HEADING: Final[re.Pattern[str]] = re.compile(
    r"^Synthetic (?P<topic>[a-z-]+) note (?P<code>[A-Z]+-[0-9]{2}): "
)

#: The label counts the corpus document must still carry, one per corpus case.
EXPECTED_CASES: Final[Mapping[CorpusCase, int]] = {
    CorpusCase.ADEQUATE: 10,
    CorpusCase.MISSING: 5,
    CorpusCase.CONFLICTING: 5,
    CorpusCase.VERSION_SENSITIVE: 4,
}

#: Sizes the corpus must reach: twelve packs, twenty-four questions, twenty-seven of each kind.
EXPECTED_PACKS: Final[int] = 12
EXPECTED_QUESTIONS: Final[int] = 24
EXPECTED_PASSAGES: Final[int] = 27
EXPECTED_SOURCES: Final[int] = 27
EXPECTED_DOMAINS: Final[int] = 3

#: Fewest packs each declared domain may hold.
MINIMUM_PACKS_PER_DOMAIN: Final[int] = 4

#: The label kinds one question carries, as the entry kind this module counts.
SUPPORTING: Final[str] = "supporting"
IRRELEVANT: Final[str] = "irrelevant"

#: The closed review-status vocabulary, mirroring `roleward.dev.benchmark.ReviewStatus`.
REVIEWED: Final[str] = "reviewed"
PENDING: Final[str] = "pending"
REVIEW_STATUSES: Final[frozenset[str]] = frozenset({REVIEWED, PENDING})

#: The specification section the corpus target comes from, and its section boundaries.
SPEC_PATH: Final[Path] = (
    fixtures.REPOSITORY_ROOT / "docs" / "job-readiness-platform-learning-knowledge-research-spec.md"
)
SPEC_SECTION_HEADING: Final[str] = "## 10. Evaluation and acceptance"
SPEC_NEXT_HEADING: Final[str] = "## 11. Implementation backlog and dependencies"

#: Numbers §10 spells as a word instead of digits, in the one sentence that states the case floor.
WORD_NUMBERS: Final[Mapping[str, int]] = {"eight": 8, "seven": 7, "six": 6, "nine": 9, "ten": 10}

#: Repository paths this module reads: the scenario directory and the registry beside it.
SCENARIO_DIRECTORY: Final[Path] = DEFAULT_EVALUATIONS_ROOT / SCENARIOS_DIRECTORY / SCENARIO_ID
REGISTRY_PATH: Final[Path] = DEFAULT_EVALUATIONS_ROOT / MANIFESTS_DIRECTORY / REGISTRY_FILENAME

#: Shapes that would betray real content in a fixture that must be entirely invented.
URL_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?:https?|ftp)://|www\.", re.IGNORECASE)
EMAIL_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")
EMPLOYER_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:Incorporated|Inc|Ltd|Limited|LLC|GmbH|Corp|Corporation|PLC)\b\.?"
)

#: The disclaimer every synthetic source opens with, and the marker each snapshot publisher uses.
SOURCE_DISCLAIMER: Final[str] = (
    "Synthetic fixture - invented documentation written for Roleward evaluation."
)
SYNTHETIC_PUBLISHER: Final[str] = "Roleward synthetic corpus"


@dataclass(frozen=True, slots=True)
class LabelTally:
    """What one review status covers, counted without widening any denominator.

    Attributes:
        status: `reviewed` or `pending`.
        questions: Questions carrying at least one label of this status.
        entries: Labelled assertions: one question's statement about one passage.
        supporting_entries: How many of those assert support.
        passages: Passage identifiers those assertions address, once each.
    """

    status: str
    questions: int
    entries: int
    supporting_entries: int
    passages: frozenset[str]


def _scenario() -> ScenarioInputs:
    """Load the seed corpus through the read-only loader and require its corpus document.

    Returns:
        The verified scenario inputs, whose corpus, passages and snapshots are already validated.

    Raises:
        AssertionError: If the scenario carries no `corpus.json`.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.corpus is not None, "the seed scenario must carry corpus.json"
    return scenario


def _corpus(scenario: ScenarioInputs) -> ObjectiveCorpus:
    """Return the scenario's validated corpus, which the loader guarantees is present.

    Args:
        scenario: Verified seed scenario.

    Returns:
        The `ObjectiveCorpus` the scenario carries.

    Raises:
        AssertionError: If the scenario carries no corpus document.
    """
    assert scenario.corpus is not None, "the seed scenario must carry corpus.json"
    return scenario.corpus


def _lkres_section_10() -> str:
    """Read §10 of the LKRES specification, the section that states the corpus target.

    Returns:
        The section body, from its heading to the heading of §11.

    Raises:
        AssertionError: If the specification is missing or no longer carries both headings, in
            which case no target could be read and a restated number would be a claim rather than a
            proof.
    """
    assert SPEC_PATH.is_file(), SPEC_PATH
    text = SPEC_PATH.read_text(encoding="utf-8")
    assert SPEC_SECTION_HEADING in text, f"{SPEC_PATH.name} must still carry §10"
    assert SPEC_NEXT_HEADING in text, f"{SPEC_PATH.name} must still carry §11"
    start = text.index(SPEC_SECTION_HEADING)
    end = text.index(SPEC_NEXT_HEADING)
    return text[start:end]


def _lkres_target() -> tuple[int, int, int]:
    """Read the pack, question and case-floor numbers §10 proposes.

    The three figures are read from the sentence that states them, so this module cannot drift into
    proving a target the specification stopped asking for.

    Returns:
        The minimum packs, the minimum questions and the minimum count of insufficient,
        conflicting or version-sensitive cases.

    Raises:
        AssertionError: If §10 no longer states a pack count, a question count or a case floor this
            reader understands.
    """
    section = _lkres_section_10()
    packs = re.search(r"at least (?P<packs>\d+) objective packs", section)
    questions = re.search(r"(?P<questions>\d+) tutor questions", section)
    cases = re.search(r"including (?P<cases>[a-z]+|\d+) ", section)
    assert packs is not None, "§10 must state how many objective packs it proposes"
    assert questions is not None, "§10 must state how many tutor questions it proposes"
    assert cases is not None, "§10 must state how many hard cases it proposes"
    spelled = cases.group("cases")
    floor = int(spelled) if spelled.isdigit() else WORD_NUMBERS.get(spelled)
    assert floor is not None, f"§10 states an unwritten case floor: {spelled!r}"
    return int(packs.group("packs")), int(questions.group("questions")), floor


def _note_codes(scenario: ScenarioInputs) -> dict[str, str]:
    """Map every source snapshot to the note code its title and heading carry.

    Args:
        scenario: Verified seed scenario.

    Returns:
        Snapshot identifier to the note code, for example `CUD-02`.

    Raises:
        AssertionError: If a source title is not a synthetic note heading carrying a code, or two
            sources share a code.
    """
    codes: dict[str, str] = {}
    for snapshot in scenario.snapshots:
        match = NOTE_HEADING.match(snapshot.title)
        assert match is not None, snapshot.title
        codes[snapshot.id] = match.group("code")
    assert len(set(codes.values())) == len(codes), "each synthetic note carries its own code"
    return codes


def _packs_by_domain(scenario: ScenarioInputs, corpus: ObjectiveCorpus) -> dict[str, set[str]]:
    """Group the corpus packs by the domain their selected notes belong to.

    Args:
        scenario: Verified seed scenario.
        corpus: Validated corpus document whose packs are grouped.

    Returns:
        Domain to the pack identifiers that belong to it.

    Raises:
        AssertionError: If a pack selects a note code this module does not map to a domain.
    """
    codes = _note_codes(scenario)
    grouped: dict[str, set[str]] = {}
    for entry in corpus.packs:
        prefixes = {
            _note_prefix(codes[snapshot_id]) for snapshot_id in entry.pack.selected_snapshot_ids
        }
        assert prefixes <= set(DOMAIN_BY_NOTE_PREFIX), (entry.pack.id, sorted(prefixes))
        selected = {DOMAIN_BY_NOTE_PREFIX[prefix] for prefix in prefixes}
        assert len(selected) == 1, (entry.pack.id, sorted(selected))
        grouped.setdefault(selected.pop(), set()).add(entry.pack.id)
    return grouped


def _note_prefix(code: str) -> str:
    """Return the topic prefix of one note code, for example `CUD` for `CUD-02`.

    Args:
        code: Note code as the source heading spells it.

    Returns:
        The part before the hyphen, the key `DOMAIN_BY_NOTE_PREFIX` maps.

    Raises:
        AssertionError: If the code carries no prefix separator.
    """
    prefix, _, number = code.partition("-")
    assert prefix and number, code
    return prefix


def _entries(corpus: ObjectiveCorpus) -> tuple[tuple[str, str, str], ...]:
    """Return one entry per labelled assertion the corpus makes.

    Args:
        corpus: Validated corpus document.

    Returns:
        Every supporting and irrelevant label of every question, as label kind, question key and
        passage identifier, in corpus order. A passage two questions label is two entries, because
        each is a separate judgement a reviewer settles.
    """
    entries: list[tuple[str, str, str]] = []
    for question in corpus.questions:
        entries.extend(
            (SUPPORTING, question.key, span_id) for span_id in question.supporting_passage_ids
        )
        entries.extend(
            (IRRELEVANT, question.key, span_id) for span_id in question.irrelevant_passage_ids
        )
    return tuple(entries)


def _annotation_files() -> tuple[Path, ...]:
    """List every committed annotation file of the seed corpus, if a reviewer committed any.

    Returns:
        The annotation files under `evaluations/annotations/i2-i4/`, sorted, or an empty tuple when
        that directory does not exist. Annotations are review evidence rather than fixture content,
        so they are what settles a label's review status and the corpus document is not.
    """
    root = DEFAULT_EVALUATIONS_ROOT / ANNOTATIONS_DIRECTORY / SCENARIO_ID
    if not root.is_dir():
        return ()
    return tuple(sorted(path for path in root.rglob("*") if path.is_file()))


def _review_status() -> str:
    """Return the review status every label of this corpus shares, from its review record.

    Returns:
        `reviewed` when a reviewer has committed an annotation record for this scenario, otherwise
        `pending`. The corpus document carries no per-label status field, so this one record is the
        only thing that distinguishes a label a reviewer settled from one nobody has read; adding an
        annotation tree therefore moves every label at once, and both counts in the split test must
        be recomputed in the same change.
    """
    return REVIEWED if _annotation_files() else PENDING


def _status_of(corpus: ObjectiveCorpus, question_key: str) -> str:
    """Return the review status of the labels one question carries.

    Args:
        corpus: Validated corpus document the key is read from, kept for the assertion message.
        question_key: Key of the question that makes the assertions.

    Returns:
        The status `_review_status` settles for that question.

    Raises:
        AssertionError: If the key names no question of the corpus, so a status is never read for a
            question that does not exist.
    """
    assert any(question.key == question_key for question in corpus.questions), question_key
    return _review_status()


def _tally(corpus: ObjectiveCorpus, status: str) -> LabelTally:
    """Count the labels of one review status, with the denominators a reader needs.

    Args:
        corpus: Validated corpus document.
        status: `reviewed` or `pending`.

    Returns:
        The questions, entries, supporting entries and distinct passages of that status. A question
        of the other status contributes nothing, so the two tallies partition the corpus instead of
        overlapping it.
    """
    covered = status == _review_status()
    entries = _entries(corpus) if covered else ()
    return LabelTally(
        status=status,
        questions=len(corpus.questions) if covered else 0,
        entries=len(entries),
        supporting_entries=sum(1 for kind, _, _ in entries if kind is SUPPORTING),
        passages=frozenset(span_id for _, _, span_id in entries),
    )


def test_the_corpus_meets_the_lkres_section_10_target() -> None:
    """The corpus reaches the pack, question and hard-case floors §10 states."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    packs, questions, hard_cases = _lkres_target()

    section = _lkres_section_10()
    assert "backend, CUDA and game-engineering fixture domains" in section
    assert corpus.lkres_target.packs == packs >= EXPECTED_PACKS
    assert corpus.lkres_target.questions == questions >= EXPECTED_QUESTIONS
    assert corpus.lkres_target.domains == EXPECTED_DOMAINS

    hard = sum(
        1
        for question in corpus.questions
        if question.case
        in {CorpusCase.MISSING, CorpusCase.CONFLICTING, CorpusCase.VERSION_SENSITIVE}
    )
    assert len(corpus.packs) >= packs, "the corpus must hold at least the packs §10 proposes"
    assert len(corpus.questions) >= questions, (
        "the corpus must hold at least the questions §10 asks"
    )
    assert hard >= hard_cases, f"the corpus must hold at least {hard_cases} hard cases, not {hard}"
    assert len({entry.pack.id for entry in corpus.packs}) == len(corpus.packs)
    assert len(set(corpus.domains)) == len(corpus.domains) == corpus.lkres_target.domains
    assert set(corpus.domains) == DECLARED_DOMAINS


def test_every_domain_carries_at_least_four_packs() -> None:
    """Each declared domain holds its own packs, and none of the three holds fewer than four."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    grouped = _packs_by_domain(scenario, corpus)

    assert set(grouped) == set(corpus.domains) == DECLARED_DOMAINS
    assert sum(len(packs) for packs in grouped.values()) == len(corpus.packs)
    for domain, packs in sorted(grouped.items()):
        assert len(packs) >= MINIMUM_PACKS_PER_DOMAIN, (domain, sorted(packs))
    assert {domain: len(packs) for domain, packs in grouped.items()} == {
        domain: MINIMUM_PACKS_PER_DOMAIN for domain in DECLARED_DOMAINS
    }


def test_every_question_declares_its_case_and_its_passage_labels() -> None:
    """Each question states its case, asks a question and labels passages of its own pack."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    assert len({question.key for question in corpus.questions}) == len(corpus.questions)

    for question in corpus.questions:
        assert isinstance(question.case, CorpusCase), question.key
        assert question.question.rstrip().endswith("?"), question.key
        assert question.rationale.strip(), question.key
        assert question.irrelevant_passage_ids, f"{question.key} labels no irrelevant passage"
        support = set(question.supporting_passage_ids)
        assert not support & set(question.irrelevant_passage_ids), question.key
        if question.case is CorpusCase.MISSING:
            assert not support, f"{question.key} claims support its case forbids"
        elif question.case is CorpusCase.CONFLICTING:
            assert len(support) >= 2, f"{question.key} names fewer than two conflicting passages"
        else:
            assert support, f"{question.key} names no supporting passage"
        for span_id in support | set(question.irrelevant_passage_ids):
            assert span_id in scenario.passages, (question.key, span_id)


def test_the_eight_insufficient_conflicting_and_version_sensitive_cases_exist() -> None:
    """The hard cases §10 asks for exist, each with the labels its own case is scored by."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    _, _, hard_cases = _lkres_target()
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}

    counts = {
        case: sum(1 for question in corpus.questions if question.case is case)
        for case in CorpusCase
    }
    assert counts == EXPECTED_CASES
    hard = counts[CorpusCase.MISSING] + counts[CorpusCase.CONFLICTING]
    hard += counts[CorpusCase.VERSION_SENSITIVE]
    assert hard >= hard_cases, (hard, hard_cases)

    for question in corpus.questions:
        facets = packs[question.pack_id].coverage.facets
        if question.case is CorpusCase.MISSING:
            # An insufficient-source question names no support and its pack records why.
            assert not question.supporting_passage_ids, question.key
            assert any(facet.status.value == "missing" for facet in facets), question.key
        if question.case is CorpusCase.CONFLICTING:
            conflicting = [facet for facet in facets if facet.status.value == "conflicting"]
            assert len(conflicting) == 1, question.key
            assert set(question.supporting_passage_ids) == set(conflicting[0].passage_ids), (
                question.key
            )
        if question.case is CorpusCase.VERSION_SENSITIVE:
            assert question.target_version, question.key
            assert question.supporting_passage_ids, question.key


def test_every_supporting_label_resolves_to_a_pack_passage() -> None:
    """Every supporting label names a stored passage of a note its own pack selects."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}
    supporting_entries = 0

    for question in corpus.questions:
        pack = packs[question.pack_id]
        for span_id in question.supporting_passage_ids:
            assert span_id in scenario.passages, (question.key, span_id)
            passage = scenario.passages[span_id]
            assert passage.snapshot_id in pack.selected_snapshot_ids, (question.key, span_id)
            # The pack must itself claim the passage somewhere in its coverage, so a supporting
            # label cannot lean on a note the pack selected without ever assessing.
            covered = {span for facet in pack.coverage.facets for span in facet.passage_ids}
            assert span_id in covered, (question.key, span_id)
            assert passage.excerpt.strip(), span_id
            supporting_entries += 1

    assert supporting_entries == sum(len(q.supporting_passage_ids) for q in corpus.questions)
    # Every passage is cited as support by exactly one question, so the supporting entries and the
    # labelled passages are the same twenty-seven records seen from two sides.
    assert supporting_entries == EXPECTED_PASSAGES


def test_no_question_carries_an_unlabelled_supporting_passage() -> None:
    """Every passage of every selected note is labelled by a question of that pack."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    passages_by_snapshot: dict[str, set[str]] = {}
    for span_id, passage in scenario.passages.items():
        passages_by_snapshot.setdefault(passage.snapshot_id, set()).add(span_id)

    labelled: set[str] = set()
    for entry in corpus.packs:
        questions = [q for q in corpus.questions if q.pack_id == entry.pack.id]
        assert questions, f"{entry.pack.id} carries no question to score its passages"
        named = {
            span_id
            for question in questions
            for span_id in set(question.supporting_passage_ids)
            | set(question.irrelevant_passage_ids)
        }
        pack_passages = {
            span_id
            for snapshot_id in entry.pack.selected_snapshot_ids
            for span_id in passages_by_snapshot.get(snapshot_id, set())
        }
        assert pack_passages, entry.pack.id
        assert pack_passages <= named, (entry.pack.id, sorted(pack_passages - named))
        labelled |= named

    assert labelled == set(scenario.passages), "an unlabelled passage cannot be scored"
    assert len(labelled) == len(scenario.passages) == EXPECTED_PASSAGES


def test_every_human_label_declares_its_review_status() -> None:
    """Every label resolves to one status of the closed vocabulary, through its review record."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    status = _review_status()
    annotations = _annotation_files()

    assert status in REVIEW_STATUSES, status
    assert status == (REVIEWED if annotations else PENDING)
    for question in corpus.questions:
        assert _status_of(corpus, question.key) in REVIEW_STATUSES, question.key
    tallied = sum(_tally(corpus, candidate).questions for candidate in REVIEW_STATUSES)
    assert tallied == len(corpus.questions), (tallied, len(corpus.questions))
    entries = sum(_tally(corpus, candidate).entries for candidate in REVIEW_STATUSES)
    assert entries == len(_entries(corpus)) == 62
    # The corpus document says in its own words what this status means, so the split below is not
    # contradicted by the document it describes.
    assert "rather than a reviewed gold benchmark" in corpus.coverage_statement


def test_reviewed_and_pending_labels_are_counted_separately() -> None:
    """The split states both counts with their denominators, and never merges one into the other."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    reviewed = _tally(corpus, REVIEWED)
    pending = _tally(corpus, PENDING)
    entries = _entries(corpus)

    for tally in (reviewed, pending):
        assert tally.status in REVIEW_STATUSES, tally.status
        assert 0 <= tally.questions <= EXPECTED_QUESTIONS, tally.status
        assert tally.entries >= tally.supporting_entries >= 0, tally.status
    assert reviewed.questions + pending.questions == EXPECTED_QUESTIONS
    assert reviewed.entries + pending.entries == len(entries) == 62
    assert reviewed.supporting_entries + pending.supporting_entries == EXPECTED_PASSAGES
    assert reviewed.passages.isdisjoint(pending.passages)
    assert reviewed.passages | pending.passages == set(scenario.passages)
    assert len(reviewed.passages | pending.passages) == EXPECTED_PASSAGES
    # Nobody has reviewed a label of this corpus, so the whole split is pending and the reviewed
    # count is zero rather than absent: a reader sees what a reviewer still has to settle.
    assert reviewed.entries == 0
    assert reviewed.passages == frozenset()
    assert pending.entries == len(entries)
    assert pending.questions == len(corpus.questions)
    assert pending.supporting_entries == EXPECTED_PASSAGES


def test_the_manifest_counts_and_hashes_match_the_committed_corpus() -> None:
    """The registry's counts, case split and every pinned digest equal the committed content."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    assert REGISTRY_PATH.is_file(), REGISTRY_PATH
    registry = CorpusManifest.model_validate_json(REGISTRY_PATH.read_bytes())
    assert registry.scenario == SCENARIO_ID
    assert registry.synthetic is True

    packed = {entry.pack.id for entry in corpus.packs}
    assert registry.actual.packs == len(corpus.packs) == len(packed) == EXPECTED_PACKS
    assert registry.actual.questions == len(corpus.questions) == EXPECTED_QUESTIONS
    assert registry.actual.passages == len(scenario.passages) == EXPECTED_PASSAGES
    assert registry.actual.domains == len(corpus.domains) == EXPECTED_DOMAINS
    computed_cases = {
        case.value: sum(1 for q in corpus.questions if q.case is case) for case in CorpusCase
    }
    assert registry.actual.cases.model_dump() == computed_cases
    assert computed_cases == {case.value: count for case, count in EXPECTED_CASES.items()}
    # One passage per source: 27 snapshots, 27 source files and 27 passages, so the recorded
    # passage count is also the source count and the registry needs no separate figure for it.
    assert len(scenario.snapshots) == EXPECTED_SOURCES
    assert len(scenario.sources) == len(scenario.snapshots)
    assert len(scenario.passages) == len(scenario.snapshots)

    present = {
        path.relative_to(SCENARIO_DIRECTORY).as_posix()
        for path in SCENARIO_DIRECTORY.rglob("*")
        if path.is_file()
    }
    assert set(registry.files) == present
    assert MANIFEST_FILENAME in registry.files
    assert CORPUS_FILENAME in registry.files
    for name, recorded in registry.files.items():
        raw = (SCENARIO_DIRECTORY / name).read_bytes()
        assert recorded.bytes == len(raw), name
        assert recorded.sha256 == hashlib.sha256(raw).hexdigest(), name

    assert registry.corpus_hash == corpus_content_hash(corpus)
    assert registry.passage_set_hash == passage_set_hash(scenario.passages)
    assert registry.lkres_target == corpus.lkres_target
    assert registry.coverage_statement == corpus.coverage_statement
    assert fixtures.check_corpus_manifests().problems == ()


def test_the_corpus_carries_no_real_person_employer_or_url() -> None:
    """No source, title, locator or label quotes a URL, an address or a real employer."""
    scenario = _scenario()
    corpus = _corpus(scenario)
    documents = {
        CORPUS_FILENAME: (SCENARIO_DIRECTORY / CORPUS_FILENAME).read_text(encoding="utf-8"),
        "citations.json": (SCENARIO_DIRECTORY / "citations.json").read_text(encoding="utf-8"),
    }
    documents.update(scenario.sources)

    for name, text in sorted(documents.items()):
        assert not URL_PATTERN.findall(text), f"{name} quotes a URL"
        assert not EMAIL_PATTERN.findall(text), f"{name} quotes an address"
        assert not EMPLOYER_PATTERN.findall(text), f"{name} names an employer"

    for snapshot in scenario.snapshots:
        assert snapshot.publisher == SYNTHETIC_PUBLISHER, snapshot.id
        assert snapshot.title.startswith("Synthetic "), snapshot.id
        assert snapshot.locator.startswith(f"evaluations/scenarios/{SCENARIO_ID}/"), snapshot.id
        assert snapshot.locator.endswith(f"{SOURCES_DIRECTORY}/{Path(snapshot.locator).stem}.md")
        text = scenario.sources[Path(snapshot.locator).stem]
        assert SOURCE_DISCLAIMER in text, snapshot.id
        assert "no external text is quoted" in text, snapshot.id
        assert not URL_PATTERN.findall(snapshot.applicability), snapshot.id

    for question in corpus.questions:
        assert not URL_PATTERN.findall(question.question), question.key
        assert not URL_PATTERN.findall(question.rationale), question.key
    for domain in corpus.domains:
        assert not URL_PATTERN.findall(domain), domain
    assert not URL_PATTERN.findall(corpus.coverage_statement)
    assert not EMAIL_PATTERN.findall(corpus.coverage_statement)
