"""Invariants of the paired inference-analysis benchmark registry (INF-C01).

`evaluations/inference/` holds the two reviewed documents that INF-C02 to INF-C07 read before any
timing or promotion claim: `analysis-manifest.json`, a closed registry of synthetic analysis cases
over the frozen `evaluations/scenarios/` inputs, and `analysis-expectations.json`, one gold label
entry per case and version. This module is the gate for what those documents must hold. It reads
them as untrusted repository data: bytes are decoded as UTF-8 without newline translation, every
object is narrowed by hand, and no document is executed, imported or rendered.

The properties the tests share:

* **Closed and synthetic.** Both documents reject an unknown or missing field, a malformed
  timestamp, a non-synthetic declaration or a repeated case key, and the registry is not a
  scenario: it sits beside `scenarios/`, which is what keeps `check-fixtures` counting the three
  frozen scenarios rather than four.
* **Frozen inputs.** A case resolves a job file, a candidate file for `review` and nothing for
  `job`, and the resolved bytes must be the bytes that scenario's own `manifest.json` froze, so an
  edited or re-checked-out fixture fails here as well as in `check-fixtures`.
* **Stable identity and split.** Case ids and versions are pinned outside the registry, and each
  case's split agrees with the locked pairing assignment in `manifests/splits.v1.json`: a `dev`
  pairing is `tuning` and a `heldout` pairing is `held_out`, so a held-out case never reuses a
  tuning input.
* **Exact labels.** Every case carries required skills, exact span alternatives, genuine unknowns,
  contradictions that stay visible, and prohibited skills or citations a variant must not commit.
  Every span resolves against the frozen bytes at zero-based code-point offsets with an exclusive
  end, the convention the reviewed annotations use.
* **Existing vocabulary only.** Evidence categories are the gap contract's bases plus the
  assessment projection's `demonstrated`, and an unknown is `GapClassification.UNKNOWN`; no label
  is invented here. The corpus uses `documented`, `self_reported` and `inferred_transfer` only,
  because no case input is an assessment attempt, so `demonstrated` is admitted vocabulary that no
  case may honestly assert.

Everything is offline: the suite's autouse socket guard stays in force, no registry path is a URL,
and the only files opened are the two registry documents, the scenario manifests, the locked split
registry and the frozen inputs.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Final, cast

from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT, discover_scenarios
from roleward.engine.contracts.assessment import ProjectionState
from roleward.engine.contracts.gap_analysis import GapBasis
from roleward.engine.contracts.ids import CANONICAL_SLUG_PATTERN
from roleward.engine.contracts.requirements import GapClassification

#: Fixture root the loader reads; reusing it keeps this test and `check-fixtures` on one root.
EVALUATIONS_ROOT: Final[Path] = DEFAULT_EVALUATIONS_ROOT

#: The benchmark registry directory, a sibling of `scenarios/` rather than a scenario itself.
INFERENCE_ROOT: Final[Path] = EVALUATIONS_ROOT / "inference"

#: The closed case registry and the gold label document, both reviewed data.
MANIFEST_PATH: Final[Path] = INFERENCE_ROOT / "analysis-manifest.json"
EXPECTATIONS_PATH: Final[Path] = INFERENCE_ROOT / "analysis-expectations.json"

#: The frozen scenario tree every case input must resolve inside.
SCENARIOS_ROOT: Final[Path] = EVALUATIONS_ROOT / "scenarios"

#: The locked pairing registry this corpus's splits must agree with.
SPLITS_PATH: Final[Path] = EVALUATIONS_ROOT / "manifests" / "splits.v1.json"

#: Document type markers the two registry files declare.
MANIFEST_DOCUMENT: Final[str] = "roleward.inference-analysis-manifest"
EXPECTATIONS_DOCUMENT: Final[str] = "roleward.inference-analysis-expectations"

#: The one expectations file name a case may name, resolved beside the manifest.
EXPECTATIONS_FILENAME: Final[str] = "analysis-expectations.json"

#: The only registry schema version this test understands.
SCHEMA_VERSION: Final[int] = 1

#: Case split to the locked pairing assignment it is allowed to use.
#:
#: `tuning` is the development pairing and `held_out` the held-out one; an `exploratory` pairing
#: carries no benchmark case, because it is neither tuned on nor reported as held out.
SPLIT_ASSIGNMENTS: Final[Mapping[str, str]] = MappingProxyType(
    {"held_out": "heldout", "tuning": "dev"}
)

#: The coverage shapes C02 to C07 require the corpus to span; a case may carry two.
COVERAGE_SHAPES: Final[frozenset[str]] = frozenset(
    {"ambiguous", "contradictory", "long", "short", "sparse", "wrong_scope"}
)

#: The two case kinds: an advert extraction and a candidate review.
CASE_KINDS: Final[frozenset[str]] = frozenset({"job", "review"})

#: The three prohibitions a variant must not commit, matching the card's wording.
PROHIBITION_KINDS: Final[frozenset[str]] = frozenset(
    {"invented_skill", "out_of_scope_reference", "wrong_version_citation"}
)

#: The non-unknown evidence categories, taken from the contracts rather than restated.
#:
#: `documented`, `self_reported` and `inferred_transfer` are `GapBasis` members; `demonstrated` is
#: the assessment projection's state, which an analysis case can only assert with an assessment
#: attempt as input, so it stays admitted vocabulary this corpus does not use.
EVIDENCE_CATEGORIES: Final[frozenset[str]] = frozenset(
    {
        GapBasis.DOCUMENTED.value,
        GapBasis.SELF_REPORTED.value,
        GapBasis.INFERRED_TRANSFER.value,
        ProjectionState.DEMONSTRATED.value,
    }
)

#: Closed key sets. A registry document that adds a field fails rather than being ignored.
MANIFEST_KEYS: Final[frozenset[str]] = frozenset(
    {"cases", "created_at", "document", "schema_version", "synthetic"}
)
CASE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "candidate",
        "case_id",
        "coverage",
        "expectations",
        "job",
        "kind",
        "notes",
        "pairing",
        "scenario",
        "split",
        "version",
    }
)
EXPECTATIONS_KEYS: Final[frozenset[str]] = frozenset(
    {"created_at", "document", "expectations", "notes", "schema_version", "synthetic"}
)
EXPECTATION_KEYS: Final[frozenset[str]] = frozenset(
    {
        "acceptable_spans",
        "case_id",
        "contradictions",
        "evidence_categories",
        "notes",
        "prohibited",
        "required_skills",
        "unknowns",
        "version",
    }
)
SPAN_KEYS: Final[frozenset[str]] = frozenset({"end", "file", "start", "text"})
CATEGORY_KEYS: Final[frozenset[str]] = frozenset({"allowed", "requirement", "skill"})
UNKNOWN_KEYS: Final[frozenset[str]] = frozenset(
    {"classification", "reason", "requirement", "skill"}
)
CONTRADICTION_KEYS: Final[frozenset[str]] = frozenset({"claims", "summary"})
PROHIBITION_KEYS: Final[frozenset[str]] = frozenset({"kind", "reason", "value"})

#: The committed case identities. Pinning them here is what makes a rename or a renumber a review
#: decision: an edit that keeps the registry self-consistent still fails this list.
PINNED_CASES: Final[tuple[tuple[str, int], ...]] = (
    ("analysis-001", 1),
    ("analysis-002", 1),
    ("analysis-003", 1),
    ("analysis-004", 1),
    ("analysis-005", 1),
    ("analysis-006", 1),
)

#: A case identifier: three digits so the registry stays ordered and readable.
CASE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"analysis-[0-9]{3}")

#: A canonical skill identifier, using the contract's own slug grammar.
SKILL_ID_PATTERN: Final[re.Pattern[str]] = re.compile(rf"skill:{CANONICAL_SLUG_PATTERN}")

#: Contact, credential, annotation and person markers neither registry document may carry.
#:
#: Each entry pairs the description a failure reports with the shape it refuses, so a red test says
#: what was found rather than only that a regular expression matched.
FORBIDDEN_MARKERS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("a URL", re.compile(r"https?://|www\.|mailto:", re.IGNORECASE)),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")),
    (
        "a credential marker",
        re.compile(
            r"api[-_]?key|bearer\s|password|authorization\s*:|sk-[A-Za-z0-9]{16,}|private[-_]key",
            re.IGNORECASE,
        ),
    ),
    ("a profile marker", re.compile(r"linkedin\.com/in|github\.com/[a-z0-9-]+")),
    ("an annotation path", re.compile(r"(^|/)annotations(/|$)")),
    ("a phone-like number", re.compile(r"\+?\d{3}[- ]\d{3}[- ]\d{4}")),
)


@dataclass(frozen=True, slots=True)
class Span:
    """One exact passage in a frozen file.

    Attributes:
        file: Evaluations-relative POSIX path of the quoted file.
        start: Zero-based code-point offset of the first quoted character.
        end: Exclusive end offset, so `end - start` is the passage length in code points.
        text: The exact slice at those offsets, as recorded by the reviewer.
    """

    file: str
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class Category:
    """The evidence categories one requirement may be supported by.

    Attributes:
        requirement: Case-local stable requirement slug.
        skill: Canonical skill the requirement maps to; it must also be a required skill.
        allowed: Non-unknown evidence categories a variant may assert for the requirement.
    """

    requirement: str
    skill: str
    allowed: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Unknown:
    """One requirement or skill that must stay unknown instead of being invented.

    Attributes:
        requirement: Case-local stable requirement slug, never one that carries evidence.
        skill: Canonical skill the requirement maps to, or `None` when only the wording is at stake.
        classification: The gap classification, always `unknown`.
        reason: Reviewer note explaining why nothing establishes the item.
    """

    requirement: str
    skill: str | None
    classification: str
    reason: str


@dataclass(frozen=True, slots=True)
class Contradiction:
    """Two or more claims that conflict and must remain visible.

    Attributes:
        summary: Reviewer note naming the conflict without resolving it.
        claims: The exact passages that conflict.
    """

    summary: str
    claims: tuple[Span, ...]


@dataclass(frozen=True, slots=True)
class Prohibition:
    """One output a variant must not commit for the case.

    Attributes:
        kind: One of `invented_skill`, `out_of_scope_reference` or `wrong_version_citation`.
        value: Canonical skill identifier, or a short name for a withdrawn passage.
        reason: Reviewer note explaining why the output is refused.
        span: Exact withdrawn passage for a `wrong_version_citation`, otherwise `None`.
    """

    kind: str
    value: str
    reason: str
    span: Span | None


@dataclass(frozen=True, slots=True)
class Case:
    """One registry case, naming its inputs and the split it belongs to.

    Attributes:
        case_id: Stable `analysis-<nnn>` identifier.
        version: Positive case version; a new label set is a new version.
        split: `tuning` or `held_out`, agreeing with the locked pairing assignment.
        scenario: Scenario directory the inputs come from.
        kind: `job` for an advert extraction, `review` for a candidate review.
        job: Evaluations-relative path of the frozen advert.
        candidate: Evaluations-relative path of the frozen candidate, or `None` for `job`.
        expectations: File name of the gold label document, resolved beside the manifest.
        coverage: One or two required coverage shapes the case contributes.
        pairing: Locked pairing identifier the case belongs to.
        notes: Reviewer note; no personal data.
    """

    case_id: str
    version: int
    split: str
    scenario: str
    kind: str
    job: str
    candidate: str | None
    expectations: str
    coverage: tuple[str, ...]
    pairing: str
    notes: str


@dataclass(frozen=True, slots=True)
class Expectation:
    """The gold labels for one case and version.

    Attributes:
        case_id: Case the labels belong to.
        version: Case version the labels belong to.
        required_skills: Canonical skills the case must find, in stable sorted order.
        evidence_categories: Allowed evidence category per requirement.
        acceptable_spans: Exact passages a valid citation may quote.
        unknowns: Requirements or skills that must remain unknown.
        contradictions: Claims that conflict and stay visible.
        prohibited: Skills, references or citations a variant must not commit.
        notes: Reviewer note; no personal data.
    """

    case_id: str
    version: int
    required_skills: tuple[str, ...]
    evidence_categories: tuple[Category, ...]
    acceptable_spans: tuple[Span, ...]
    unknowns: tuple[Unknown, ...]
    contradictions: tuple[Contradiction, ...]
    prohibited: tuple[Prohibition, ...]
    notes: str


def _mapping(value: object, label: str) -> dict[str, object]:
    """Narrow one untrusted JSON value to an object with string keys.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.

    Returns:
        A new dictionary holding the same values under their string keys.

    Raises:
        AssertionError: If the value is not a JSON object or carries a non-string key.
    """
    if not isinstance(value, dict):
        raise AssertionError(f"{label}: expected a JSON object, got {type(value).__name__}")
    mapping: dict[str, object] = {}
    for key, item in cast("dict[object, object]", value).items():
        if not isinstance(key, str):
            raise AssertionError(f"{label}: expected string keys, got {key!r}")
        mapping[key] = item
    return mapping


def _array(value: object, label: str) -> tuple[object, ...]:
    """Narrow one untrusted JSON value to a list of items.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.

    Returns:
        The list items as a tuple, so a caller cannot mutate the parsed document.

    Raises:
        AssertionError: If the value is not a JSON array.
    """
    if not isinstance(value, list):
        raise AssertionError(f"{label}: expected a JSON array, got {type(value).__name__}")
    return tuple(cast("list[object]", value))


def _text(value: object, label: str) -> str:
    """Require one untrusted JSON value to be a non-empty string.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.

    Returns:
        The string unchanged.

    Raises:
        AssertionError: If the value is not a string or is empty after trimming.
    """
    if not isinstance(value, str):
        raise AssertionError(f"{label}: expected a string, got {type(value).__name__}")
    if not value.strip():
        raise AssertionError(f"{label}: expected a non-empty string")
    return value


def _optional_text(value: object, label: str) -> str | None:
    """Require one untrusted JSON value to be a non-empty string or null.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.

    Returns:
        The string, or `None` when the value is null.

    Raises:
        AssertionError: If the value is neither null nor a non-empty string.
    """
    return None if value is None else _text(value, label)


def _integer(value: object, label: str, *, minimum: int) -> int:
    """Require one untrusted JSON value to be an integer at or above a bound.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.
        minimum: Smallest accepted value.

    Returns:
        The integer unchanged.

    Raises:
        AssertionError: If the value is a boolean, not an integer, or below the bound.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssertionError(f"{label}: expected an integer, got {type(value).__name__}")
    if value < minimum:
        raise AssertionError(f"{label}: expected at least {minimum}, got {value}")
    return value


def _assert_keys(mapping: Mapping[str, object], expected: frozenset[str], label: str) -> None:
    """Require a parsed object to carry exactly the closed set of keys it must carry.

    Args:
        mapping: Parsed JSON object.
        expected: The closed key set.
        label: Location used in the failure message.

    Raises:
        AssertionError: If a key is missing or an unknown key was added.
    """
    present = frozenset(mapping)
    if present != expected:
        missing = sorted(expected - present)
        extra = sorted(present - expected)
        raise AssertionError(f"{label}: keys differ; missing {missing}, unexpected {extra}")


def _load_json(path: Path) -> dict[str, object]:
    """Read one untrusted JSON document from the repository bytes.

    Args:
        path: File to read; opened for reading only.

    Returns:
        The document as an object with string keys.

    Raises:
        AssertionError: If the file is absent, not UTF-8, or not a JSON object.
    """
    if not path.is_file():
        raise AssertionError(f"{path}: the registry document is missing")
    return _mapping(json.loads(path.read_bytes().decode("utf-8")), str(path))


def _assert_aware_timestamp(value: object, label: str) -> None:
    """Require an RFC 3339 date-time that carries a timezone offset.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure message.

    Raises:
        AssertionError: If the text is not a date-time or its offset is absent.
    """
    text = _text(value, label)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise AssertionError(f"{label}: {text!r} is not an RFC 3339 date-time") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AssertionError(f"{label}: {text!r} must carry a timezone offset")


def _assert_document_envelope(
    document: Mapping[str, object],
    *,
    keys: frozenset[str],
    name: str,
    label: str,
) -> None:
    """Assert one registry document is closed, synthetic and versioned.

    Args:
        document: Parsed registry document.
        keys: The closed top-level key set.
        name: The document type marker the file must declare.
        label: Location used in the failure messages.

    Raises:
        AssertionError: If the key set, marker, version, synthetic flag or timestamp is wrong.
    """
    _assert_keys(document, keys, label)
    if _text(document["document"], f"{label}.document") != name:
        raise AssertionError(f"{label}.document: expected {name!r}")
    if _integer(document["schema_version"], f"{label}.schema_version", minimum=1) != SCHEMA_VERSION:
        raise AssertionError(f"{label}.schema_version: expected {SCHEMA_VERSION}")
    if document["synthetic"] is not True:
        raise AssertionError(f"{label}.synthetic: expected the literal true")
    _assert_aware_timestamp(document["created_at"], f"{label}.created_at")


def _span(value: object, label: str) -> Span:
    """Parse one exact span record.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed span.

    Raises:
        AssertionError: If a field is missing or unknown, or the offsets are not increasing.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, SPAN_KEYS, label)
    start = _integer(mapping["start"], f"{label}.start", minimum=0)
    end = _integer(mapping["end"], f"{label}.end", minimum=1)
    if start >= end:
        raise AssertionError(f"{label}: start {start} must be before end {end}")
    return Span(
        file=_text(mapping["file"], f"{label}.file"),
        start=start,
        end=end,
        text=_text(mapping["text"], f"{label}.text"),
    )


def _category(value: object, label: str) -> Category:
    """Parse one per-requirement evidence category record.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed category.

    Raises:
        AssertionError: If the record is not closed or a field is malformed.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, CATEGORY_KEYS, label)
    allowed = tuple(
        _text(item, f"{label}.allowed[{index}]")
        for index, item in enumerate(_array(mapping["allowed"], f"{label}.allowed"))
    )
    return Category(
        requirement=_text(mapping["requirement"], f"{label}.requirement"),
        skill=_text(mapping["skill"], f"{label}.skill"),
        allowed=allowed,
    )


def _unknown(value: object, label: str) -> Unknown:
    """Parse one unknown record.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed unknown.

    Raises:
        AssertionError: If the record is not closed or a field is malformed.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, UNKNOWN_KEYS, label)
    return Unknown(
        requirement=_text(mapping["requirement"], f"{label}.requirement"),
        skill=_optional_text(mapping["skill"], f"{label}.skill"),
        classification=_text(mapping["classification"], f"{label}.classification"),
        reason=_text(mapping["reason"], f"{label}.reason"),
    )


def _contradiction(value: object, label: str) -> Contradiction:
    """Parse one contradiction record.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed contradiction.

    Raises:
        AssertionError: If the record is not closed or a claim is malformed.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, CONTRADICTION_KEYS, label)
    claims = tuple(
        _span(item, f"{label}.claims[{index}]")
        for index, item in enumerate(_array(mapping["claims"], f"{label}.claims"))
    )
    return Contradiction(
        summary=_text(mapping["summary"], f"{label}.summary"),
        claims=claims,
    )


def _prohibition(value: object, label: str) -> Prohibition:
    """Parse one prohibition record, whose keys depend on its kind.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed prohibition.

    Raises:
        AssertionError: If the kind is unknown or the record carries the wrong key set.
    """
    mapping = _mapping(value, label)
    kind = _text(mapping["kind"], f"{label}.kind")
    if kind not in PROHIBITION_KINDS:
        raise AssertionError(f"{label}.kind: {kind!r} is not a prohibition kind")
    keys = PROHIBITION_KEYS | {"span"} if kind == "wrong_version_citation" else PROHIBITION_KEYS
    _assert_keys(mapping, keys, label)
    span = _span(mapping["span"], f"{label}.span") if kind == "wrong_version_citation" else None
    return Prohibition(
        kind=kind,
        value=_text(mapping["value"], f"{label}.value"),
        reason=_text(mapping["reason"], f"{label}.reason"),
        span=span,
    )


def _case(value: object, label: str) -> Case:
    """Parse one manifest case entry.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed case.

    Raises:
        AssertionError: If the entry is not closed or a field is malformed.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, CASE_KEYS, label)
    coverage = tuple(
        _text(item, f"{label}.coverage[{index}]")
        for index, item in enumerate(_array(mapping["coverage"], f"{label}.coverage"))
    )
    return Case(
        case_id=_text(mapping["case_id"], f"{label}.case_id"),
        version=_integer(mapping["version"], f"{label}.version", minimum=1),
        split=_text(mapping["split"], f"{label}.split"),
        scenario=_text(mapping["scenario"], f"{label}.scenario"),
        kind=_text(mapping["kind"], f"{label}.kind"),
        job=_text(mapping["job"], f"{label}.job"),
        candidate=_optional_text(mapping["candidate"], f"{label}.candidate"),
        expectations=_text(mapping["expectations"], f"{label}.expectations"),
        coverage=coverage,
        pairing=_text(mapping["pairing"], f"{label}.pairing"),
        notes=_text(mapping["notes"], f"{label}.notes"),
    )


def _expectation(value: object, label: str) -> Expectation:
    """Parse one gold label entry.

    Args:
        value: Parsed JSON value.
        label: Location used in the failure messages.

    Returns:
        The parsed expectation.

    Raises:
        AssertionError: If the entry is not closed or a field is malformed.
    """
    mapping = _mapping(value, label)
    _assert_keys(mapping, EXPECTATION_KEYS, label)
    return Expectation(
        case_id=_text(mapping["case_id"], f"{label}.case_id"),
        version=_integer(mapping["version"], f"{label}.version", minimum=1),
        required_skills=tuple(
            _text(item, f"{label}.required_skills[{index}]")
            for index, item in enumerate(
                _array(mapping["required_skills"], f"{label}.required_skills")
            )
        ),
        evidence_categories=tuple(
            _category(item, f"{label}.evidence_categories[{index}]")
            for index, item in enumerate(
                _array(mapping["evidence_categories"], f"{label}.evidence_categories")
            )
        ),
        acceptable_spans=tuple(
            _span(item, f"{label}.acceptable_spans[{index}]")
            for index, item in enumerate(
                _array(mapping["acceptable_spans"], f"{label}.acceptable_spans")
            )
        ),
        unknowns=tuple(
            _unknown(item, f"{label}.unknowns[{index}]")
            for index, item in enumerate(_array(mapping["unknowns"], f"{label}.unknowns"))
        ),
        contradictions=tuple(
            _contradiction(item, f"{label}.contradictions[{index}]")
            for index, item in enumerate(
                _array(mapping["contradictions"], f"{label}.contradictions")
            )
        ),
        prohibited=tuple(
            _prohibition(item, f"{label}.prohibited[{index}]")
            for index, item in enumerate(_array(mapping["prohibited"], f"{label}.prohibited"))
        ),
        notes=_text(mapping["notes"], f"{label}.notes"),
    )


def _load_cases() -> tuple[Case, ...]:
    """Read and parse the manifest cases.

    Returns:
        One parsed case per registry entry, in stored order.

    Raises:
        AssertionError: If the manifest envelope or any case entry is malformed.
    """
    document = _load_json(MANIFEST_PATH)
    _assert_document_envelope(
        document, keys=MANIFEST_KEYS, name=MANIFEST_DOCUMENT, label="manifest"
    )
    return tuple(
        _case(item, f"manifest.cases[{index}]")
        for index, item in enumerate(_array(document["cases"], "manifest.cases"))
    )


def _expectations_document() -> dict[str, object]:
    """Read and validate the expectations document envelope.

    Returns:
        The parsed expectations document.

    Raises:
        AssertionError: If the document is not closed, synthetic or versioned.
    """
    document = _load_json(EXPECTATIONS_PATH)
    _assert_document_envelope(
        document,
        keys=EXPECTATIONS_KEYS,
        name=EXPECTATIONS_DOCUMENT,
        label="expectations",
    )
    return document


def _load_expectations() -> tuple[Expectation, ...]:
    """Read and parse the gold label entries.

    Returns:
        One parsed expectation per entry, in stored order.

    Raises:
        AssertionError: If the document or any entry is malformed.
    """
    document = _expectations_document()
    return tuple(
        _expectation(item, f"expectations.expectations[{index}]")
        for index, item in enumerate(_array(document["expectations"], "expectations.expectations"))
    )


def _assert_registry_path(path: str, label: str) -> PurePosixPath:
    """Reject a registry path that is not a canonical path into the frozen scenario tree.

    Args:
        path: Path recorded in either registry document.
        label: Location used in the failure messages.

    Returns:
        The parsed POSIX path.

    Raises:
        AssertionError: If the path is absolute, non-canonical, uses a backslash or a control
            character, leaves `scenarios/` or names an annotation directory.
    """
    pure = PurePosixPath(path)
    if path != str(pure):
        raise AssertionError(f"{label}: {path!r} is not a canonical POSIX path")
    if pure.is_absolute():
        raise AssertionError(f"{label}: {path!r} must be relative")
    if "\\" in path:
        raise AssertionError(f"{label}: {path!r} must use forward slashes")
    if any(character < " " for character in path):
        raise AssertionError(f"{label}: {path!r} carries a control character")
    if pure.parts[:1] != ("scenarios",):
        raise AssertionError(f"{label}: {path!r} must resolve under scenarios/")
    if len(pure.parts) < 3:
        raise AssertionError(f"{label}: {path!r} must name a file inside a scenario")
    if "annotations" in pure.parts:
        raise AssertionError(f"{label}: {path!r} names the annotation tree")
    return pure


def _scenario_manifest(scenario: str) -> dict[str, object]:
    """Read one scenario's frozen manifest as untrusted JSON.

    Args:
        scenario: Scenario directory name.

    Returns:
        The parsed scenario manifest.

    Raises:
        AssertionError: If the scenario directory or its manifest is absent or malformed.
    """
    if not (SCENARIOS_ROOT / scenario).is_dir():
        raise AssertionError(f"scenarios/{scenario}: no such scenario directory")
    return _load_json(SCENARIOS_ROOT / scenario / "manifest.json")


def _scenario_synthetic(scenario: str) -> object:
    """Read one scenario manifest's synthetic marker.

    Args:
        scenario: Scenario directory name.

    Returns:
        The recorded marker, which every caller compares with the literal `True`.

    Raises:
        AssertionError: If the manifest is absent or malformed.
    """
    return _scenario_manifest(scenario)["synthetic"]


def _assert_frozen(scenario: str, path: str, label: str) -> None:
    """Prove one case input is the exact file its scenario manifest froze.

    Args:
        scenario: Scenario directory the case declares.
        path: Evaluations-relative path of the input.
        label: Location used in the failure messages.

    Raises:
        AssertionError: If the path is unsafe, absent, outside the scenario, or its byte count or
            SHA-256 differs from the frozen manifest entry.
    """
    pure = _assert_registry_path(path, label)
    scenario_root = PurePosixPath("scenarios") / scenario
    if pure.parts[:2] != scenario_root.parts:
        raise AssertionError(f"{label}: {path!r} is not inside scenarios/{scenario}")
    absolute = EVALUATIONS_ROOT / pure
    if not absolute.is_file():
        raise AssertionError(f"{label}: {path!r} does not exist")
    if not absolute.resolve().is_relative_to((SCENARIOS_ROOT / scenario).resolve()):
        raise AssertionError(f"{label}: {path!r} resolves outside its scenario")
    files = _mapping(
        _scenario_manifest(scenario)["files"], f"scenarios/{scenario}/manifest.json.files"
    )
    entry = _mapping(files[str(pure.relative_to(scenario_root))], f"{label}: frozen entry")
    data = absolute.read_bytes()
    if entry.get("bytes") != len(data):
        raise AssertionError(
            f"{label}: {path!r} is {len(data)} bytes, manifest records {entry.get('bytes')!r}"
        )
    digest = hashlib.sha256(data).hexdigest()
    if entry.get("sha256") != digest:
        raise AssertionError(
            f"{label}: {path!r} hashes {digest}, manifest records {entry.get('sha256')!r}"
        )


def _assert_span_resolves(span: Span, scenario: str, label: str) -> None:
    """Prove one span quotes the exact bytes of a file in the case's scenario.

    Args:
        span: Recorded span to resolve.
        scenario: Scenario the case declares.
        label: Location used in the failure messages.

    Raises:
        AssertionError: If the path is unsafe, leaves the scenario, is absent, or the offsets are
            outside the decoded text or do not slice to the recorded text.
    """
    pure = _assert_registry_path(span.file, f"{label}.file")
    if pure.parts[1] != scenario:
        raise AssertionError(f"{label}: {span.file!r} is not inside scenarios/{scenario}")
    absolute = EVALUATIONS_ROOT / pure
    if not absolute.is_file():
        raise AssertionError(f"{label}: {span.file!r} does not exist")
    # Read bytes and decode explicitly: `read_text` would translate newlines on Windows and move
    # every offset after the first line break.
    body = absolute.read_bytes().decode("utf-8")
    if span.end > len(body):
        raise AssertionError(
            f"{label}: end {span.end} is past the {len(body)} code points of {span.file!r}"
        )
    if body[span.start : span.end] != span.text:
        raise AssertionError(
            f"{label}: offsets {span.start}-{span.end} quote "
            f"{body[span.start : span.end]!r}, not {span.text!r}"
        )


def _assert_non_overlapping(spans: Sequence[Span], label: str) -> None:
    """Require one file's acceptable spans to be disjoint alternatives.

    Args:
        spans: Acceptable spans recorded for one case and one file.
        label: Location used in the failure message.

    Raises:
        AssertionError: If two acceptable spans overlap.
    """
    ordered = sorted(spans, key=lambda span: span.start)
    for previous, current in pairwise(ordered):
        if previous.end > current.start:
            raise AssertionError(
                f"{label}: spans {previous.start}-{previous.end} and "
                f"{current.start}-{current.end} overlap"
            )


def _locked_pairings() -> dict[str, tuple[str, str]]:
    """Map each scenario that carries content to its locked pairing and assignment.

    Returns:
        Scenario directory name to `(pairing_id, assignment)`.

    Raises:
        AssertionError: If the split registry is malformed or two pairings claim one scenario.
    """
    document = _load_json(SPLITS_PATH)
    locked: dict[str, tuple[str, str]] = {}
    for index, item in enumerate(_array(document["entries"], "splits.entries")):
        label = f"splits.entries[{index}]"
        entry = _mapping(item, label)
        scenario = entry.get("scenario")
        if scenario is None:
            continue
        scenario_id = _text(scenario, f"{label}.scenario")
        if scenario_id in locked:
            raise AssertionError(f"{scenario_id}: two pairings claim its content")
        locked[scenario_id] = (
            _text(entry["pairing_id"], f"{label}.pairing_id"),
            _text(entry["assignment"], f"{label}.assignment"),
        )
    return locked


def _strings(value: object, label: str) -> Iterator[tuple[str, str]]:
    """Walk a parsed JSON value and yield every string with its location.

    Args:
        value: Parsed JSON value.
        label: Location prefix for the yielded labels.

    Yields:
        One `(location, text)` pair per string, in document order.
    """
    if isinstance(value, str):
        yield label, value
    elif isinstance(value, dict):
        for key, item in cast("dict[object, object]", value).items():
            if isinstance(key, str):
                yield from _strings(item, f"{label}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(cast("list[object]", value)):
            yield from _strings(item, f"{label}[{index}]")


def test_the_manifest_is_closed_synthetic_and_versioned() -> None:
    """Both registry documents are closed, synthetic, versioned and stamped with an aware time."""
    manifest = _load_json(MANIFEST_PATH)
    _assert_document_envelope(
        manifest, keys=MANIFEST_KEYS, name=MANIFEST_DOCUMENT, label="manifest"
    )
    _expectations_document()

    cases = _load_cases()
    assert len(cases) >= 6, "the corpus must hold at least six cases"
    for case in cases:
        label = f"manifest.cases[{case.case_id}]"
        assert case.split in SPLIT_ASSIGNMENTS, f"{label}.split: {case.split!r} is not a split"
        assert case.kind in CASE_KINDS, f"{label}.kind: {case.kind!r} is not a case kind"
        assert CASE_ID_PATTERN.fullmatch(case.case_id) is not None, label
        assert 1 <= len(case.coverage) <= 2, f"{label}.coverage: one or two shapes"
        assert len(set(case.coverage)) == len(case.coverage), f"{label}.coverage: repeated shape"
        assert set(case.coverage) <= COVERAGE_SHAPES, f"{label}.coverage: unknown shape"
        assert case.expectations == EXPECTATIONS_FILENAME, f"{label}.expectations"
        if case.kind == "job":
            assert case.candidate is None, f"{label}.candidate: a job case has no candidate"
        else:
            assert case.candidate is not None, f"{label}.candidate: a review case needs one"

    # The registry is a sibling of `scenarios/`, never a scenario: discovery must not pick it up,
    # or `check-fixtures` would report a fourth scenario and a missing manifest.
    assert INFERENCE_ROOT.is_relative_to(EVALUATIONS_ROOT)
    assert not INFERENCE_ROOT.is_relative_to(SCENARIOS_ROOT)
    assert "inference" not in discover_scenarios(), "the registry must not be discovered"


def test_case_ids_and_versions_are_unique_and_stable() -> None:
    """Case identity is unique, ordered and pinned outside the registry it describes."""
    cases = _load_cases()
    pairs = tuple((case.case_id, case.version) for case in cases)
    assert pairs == PINNED_CASES, "a renamed or renumbered case is a new pinned identity"
    assert len(set(case.case_id for case in cases)) == len(cases)
    assert [case.case_id for case in cases] == sorted(case.case_id for case in cases)
    for case in cases:
        assert case.version >= 1
        assert CASE_ID_PATTERN.fullmatch(case.case_id) is not None


def test_every_case_resolves_a_frozen_scenario_file_without_network() -> None:
    """Every input resolves inside its scenario and matches the bytes that scenario froze."""
    discovered = discover_scenarios()
    for case in _load_cases():
        label = f"manifest.cases[{case.case_id}]"
        assert case.scenario in discovered, f"{label}.scenario: not a discovered scenario"
        job = _assert_registry_path(case.job, f"{label}.job")
        assert job.name == "job.txt", f"{label}.job: the advert is job.txt"
        _assert_frozen(case.scenario, case.job, f"{label}.job")
        if case.candidate is not None:
            candidate = _assert_registry_path(case.candidate, f"{label}.candidate")
            assert candidate.name == "candidate.txt", f"{label}.candidate: candidate.txt"
            _assert_frozen(case.scenario, case.candidate, f"{label}.candidate")

    # Nothing here opens a socket: `conftest`'s autouse guard is in force, and every path above is
    # a relative path inside the repository, so no URL can be reached even if one were recorded.


def test_both_splits_are_non_empty_and_cover_the_required_shapes() -> None:
    """Both splits carry cases, all six shapes are covered, and the locked assignment agrees."""
    cases = _load_cases()
    splits = {case.split for case in cases}
    assert splits == set(SPLIT_ASSIGNMENTS), f"unexpected split values: {sorted(splits)}"
    for split in SPLIT_ASSIGNMENTS:
        assert any(case.split == split for case in cases), f"split {split!r} is empty"
    covered = {shape for case in cases for shape in case.coverage}
    assert covered == COVERAGE_SHAPES, f"uncovered shapes: {sorted(COVERAGE_SHAPES - covered)}"

    # A scenario is assigned to one pairing and so to one split; reusing a tuning input in a
    # held-out case would tune on the case it reports.
    by_split = {
        split: {case.scenario for case in cases if case.split == split}
        for split in SPLIT_ASSIGNMENTS
    }
    assert by_split["tuning"].isdisjoint(by_split["held_out"])

    locked = _locked_pairings()
    for case in cases:
        assert case.scenario in locked, f"{case.scenario}: no pairing claims its content"
        pairing_id, assignment = locked[case.scenario]
        assert case.pairing == pairing_id, f"{case.case_id}.pairing"
        assert assignment == SPLIT_ASSIGNMENTS[case.split], (
            f"{case.case_id}: a {assignment!r} pairing cannot be {case.split!r}"
        )


def test_every_case_has_expectations_with_required_skills_and_span_alternatives() -> None:
    """Every case has one label entry with required skills, spans and coherent evidence labels."""
    cases = _load_cases()
    case_by_id = {case.case_id: case for case in cases}
    inputs: dict[str, frozenset[str]] = {}
    for case in cases:
        files = {case.job}
        if case.candidate is not None:
            files.add(case.candidate)
        inputs[case.case_id] = frozenset(files)

    expectations = _load_expectations()
    pairs = [(entry.case_id, entry.version) for entry in expectations]
    assert len(pairs) == len(set(pairs)), "one expectation entry per case and version"
    assert set(pairs) == {(case.case_id, case.version) for case in cases}

    for entry in expectations:
        label = f"expectations[{entry.case_id}]"
        assert entry.required_skills, f"{label}.required_skills: none recorded"
        assert len(set(entry.required_skills)) == len(entry.required_skills), f"{label}: repeated"
        assert list(entry.required_skills) == sorted(entry.required_skills), (
            f"{label}: stable order"
        )
        for skill in entry.required_skills:
            assert SKILL_ID_PATTERN.fullmatch(skill) is not None, f"{label}: {skill!r}"

        assert entry.acceptable_spans, f"{label}.acceptable_spans: no alternatives"
        for span in entry.acceptable_spans:
            assert span.file in inputs[entry.case_id], (
                f"{label}: {span.file!r} is not an input of {entry.case_id}"
            )

        requirements = [category.requirement for category in entry.evidence_categories]
        assert len(set(requirements)) == len(requirements), f"{label}: repeated requirement"
        for category in entry.evidence_categories:
            assert re.fullmatch(CANONICAL_SLUG_PATTERN, category.requirement) is not None
            assert category.skill in entry.required_skills, f"{label}: {category.skill!r}"
            assert category.allowed, f"{label}: {category.requirement!r} allows no category"
            assert len(set(category.allowed)) == len(category.allowed), f"{label}: repeated"

        unknown_requirements = [unknown.requirement for unknown in entry.unknowns]
        assert len(set(unknown_requirements)) == len(unknown_requirements)
        assert set(unknown_requirements).isdisjoint(requirements), (
            f"{label}: an unknown requirement also carries an evidence category"
        )
        for unknown in entry.unknowns:
            assert re.fullmatch(CANONICAL_SLUG_PATTERN, unknown.requirement) is not None
            if unknown.skill is not None:
                assert unknown.skill in entry.required_skills, (
                    f"{label}: {unknown.requirement!r} is unknown but its skill is not required"
                )

        for contradiction in entry.contradictions:
            assert len(contradiction.claims) >= 2, f"{label}: a contradiction needs two claims"

        assert entry.prohibited, f"{label}.prohibited: nothing is refused"
        for prohibition in entry.prohibited:
            if prohibition.kind == "wrong_version_citation":
                assert prohibition.span is not None, f"{label}: a refused citation needs its span"
                continue
            assert SKILL_ID_PATTERN.fullmatch(prohibition.value) is not None, f"{label}"
            assert prohibition.value not in entry.required_skills, (
                f"{label}: {prohibition.value!r} is both required and prohibited"
            )
            assert prohibition.span is None, f"{label}: only a refused citation carries a span"

    assert set(case_by_id) == {entry.case_id for entry in expectations}


def test_every_span_is_inside_its_file_and_quotes_the_exact_text() -> None:
    """Every recorded span resolves at its offsets, and acceptable spans do not overlap."""
    cases = {case.case_id: case for case in _load_cases()}
    for entry in _load_expectations():
        scenario = cases[entry.case_id].scenario
        label = f"expectations[{entry.case_id}]"
        for index, span in enumerate(entry.acceptable_spans):
            _assert_span_resolves(span, scenario, f"{label}.acceptable_spans[{index}]")

        by_file: dict[str, list[Span]] = {}
        for span in entry.acceptable_spans:
            by_file.setdefault(span.file, []).append(span)
        for file, spans in by_file.items():
            _assert_non_overlapping(spans, f"{label}:{file}")

        for index, contradiction in enumerate(entry.contradictions):
            for claim_index, claim in enumerate(contradiction.claims):
                _assert_span_resolves(
                    claim, scenario, f"{label}.contradictions[{index}].claims[{claim_index}]"
                )
        for index, prohibition in enumerate(entry.prohibited):
            if prohibition.span is not None:
                _assert_span_resolves(
                    prohibition.span, scenario, f"{label}.prohibited[{index}].span"
                )


def test_labels_use_the_existing_evidence_and_unknown_vocabulary() -> None:
    """Evidence categories and unknowns are the contract's own vocabulary, not a new one."""
    assert EVIDENCE_CATEGORIES == {
        "documented",
        "self_reported",
        "inferred_transfer",
        "demonstrated",
    }
    assert GapClassification.UNKNOWN.value == "unknown"

    used: set[str] = set()
    for entry in _load_expectations():
        label = f"expectations[{entry.case_id}]"
        for category in entry.evidence_categories:
            assert set(category.allowed) <= EVIDENCE_CATEGORIES, (
                f"{label}: {category.requirement!r} allows an unknown category"
            )
            assert "unknown" not in category.allowed, (
                f"{label}: unknown belongs in unknowns, not in a permitted category"
            )
            used |= set(category.allowed)
        for unknown in entry.unknowns:
            assert unknown.classification == GapClassification.UNKNOWN.value, (
                f"{label}: {unknown.requirement!r} must stay unknown"
            )

    # The three gap bases the frozen inputs can establish are exercised; `demonstrated` needs an
    # assessment attempt as an input, which this registry deliberately does not have, so no case
    # claims it and a future case that does needs a new label contract rather than a quiet edit.
    assert {
        GapBasis.DOCUMENTED.value,
        GapBasis.SELF_REPORTED.value,
        GapBasis.INFERRED_TRANSFER.value,
    } <= used
    assert ProjectionState.DEMONSTRATED.value not in used


def test_no_case_carries_a_url_email_secret_or_real_person_marker() -> None:
    """Neither document carries contact, credential or annotation material; inputs are synthetic."""
    documents = {
        "manifest": _load_json(MANIFEST_PATH),
        "expectations": _load_json(EXPECTATIONS_PATH),
    }
    for name, document in documents.items():
        assert document["synthetic"] is True, f"{name}.synthetic: the literal true is required"
        for location, text in _strings(document, name):
            for description, pattern in FORBIDDEN_MARKERS:
                assert pattern.search(text) is None, f"{location}: carries {description}: {text!r}"

    for case in _load_cases():
        assert _scenario_synthetic(case.scenario) is True, (
            f"scenarios/{case.scenario}: the frozen input must be synthetic"
        )
