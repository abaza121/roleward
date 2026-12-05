"""Machine-checked freeze and lint for the locked evaluation split registry.

Engine Spec section 8.1 fixes twenty-four job/profile pairings in three families: per family, job
variant A against profiles 1 and 2 is `dev`, job variant B against profiles 3 and 4 is `heldout`,
and the twelve remaining cross-group pairings are `exploratory`.
`evaluations/manifests/splits.v1.json` records that assignment so it cannot drift as fixture content
lands, and this module is the gate that keeps it locked:

* the registry has the documented shape, a timezone-aware `locked_at`, the rule in prose, and its
  version in its own file name;
* all twenty-four pairings are present once, sorted by pairing identifier, and each entry's family,
  job variant and profile agree with that identifier and with the family definitions;
* every assignment follows Engine Spec section 8.1, and the totals are exactly six `dev`, six
  `heldout` and twelve `exploratory`;
* the recorded hash equals a recomputation over the canonical assignment content, and version 1 is
  pinned to the hash it was locked with, so editing an assignment without a new registry version
  fails here instead of passing silently;
* the two pairings that carry content at I0 link to the scenario directories that exist on disk,
  which is also the proof that discovery walks more than one scenario directory.

The canonical hash input is stated in the registry itself and restated in `_assignments_sha256`.
Nothing here writes to the repository: both mutation probes work on a deep copy in memory, so a red
test never leaves a modified registry behind.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal, cast

import pytest
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from roleward.dev.fixtures import discover_scenarios

#: Repository root, resolved from this file so no working directory is assumed.
REPOSITORY_ROOT: Final[Path] = Path(__file__).resolve().parents[3]

#: The registry this version of the split is locked in; the file name carries its version.
REGISTRY_PATH: Final[Path] = REPOSITORY_ROOT / "evaluations" / "manifests" / "splits.v1.json"

#: Directory holding the locked registries, one file per version.
MANIFESTS_ROOT: Final[Path] = REGISTRY_PATH.parent

#: A registry file name; the numeric suffix must equal the `version` field inside the document.
REGISTRY_FILE_PATTERN: Final[str] = r"splits\.v(?P<version>[1-9][0-9]*)\.json"

#: A lowercase hex SHA-256, the only digest form a registry may record.
SHA256_PATTERN: Final[str] = r"^[0-9a-f]{64}$"

#: Number of pairings Engine Spec section 8.1 fixes for the reference dataset.
PAIRING_COUNT: Final[int] = 24

#: The exact totals Engine Spec section 8.1 fixes: six development and six held-out pairs.
EXPECTED_ASSIGNMENT_TOTALS: Final[Mapping[str, int]] = {
    "dev": 6,
    "heldout": 6,
    "exploratory": 12,
}

#: Per family, one job variant A and one job variant B supply two development and two held-out
#: pairings; the four cross-group pairings are exploratory.
EXPECTED_FAMILY_TOTALS: Final[Mapping[str, int]] = {
    "dev": 2,
    "heldout": 2,
    "exploratory": 4,
}

#: The three family slugs Engine Spec section 8.1 names, which the registry must declare.
EXPECTED_FAMILIES: Final[tuple[str, ...]] = ("backend", "gpu-cuda", "gameplay")

#: The scenario directories that carry content at I0, keyed by the pairing each one represents.
#:
#: `backend-01` is D2's golden development scenario (job variant A, Unity/C# transfer profile) and
#: `gameplay-01` is D3's deliberately minimal held-out scenario (job variant B, sparse profile).
CONTENT_SCENARIOS: Final[Mapping[str, str]] = {
    "backend.api-senior.profile-2": "backend-01",
    "gameplay.unreal-multiplayer.profile-3": "gameplay-01",
}

#: The assignment content version 1 was locked with, written down outside the registry.
#:
#: This is the second half of the freeze. The registry hashes its own assignment content, which
#: catches an edit that leaves the hash alone; this pin catches the self-consistent edit. Changing
#: an assignment therefore needs a new `splits.v<version>.json`, its own entry here and its own
#: `locked_at`, and never an edit to the locked file.
LOCKED_ASSIGNMENTS_SHA256: Final[Mapping[int, str]] = {
    1: "4257226c5131febd21e802c45106e6a898f8587d0711dd9cf50724c749f80fc1",
}


class RegistryError(RuntimeError):
    """Raised when the split registry is not the locked assignment set it claims to be.

    Every message names the registry file and the field at fault, because a reader of a red split
    test has to tell a stale hash from a malformed entry without reproducing this module.
    """


class JobDefinition(BaseModel):
    """One job variant of one family.

    Attributes:
        label: Specification name of the job variant, for a report or a reviewer.
        variant: `A` or `B`; the split rule is stated in terms of the variant, not the label.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1)
    variant: Literal["A", "B"]


class FamilyDefinition(BaseModel):
    """One technical role family: its label, its two job variants and its four profiles.

    Attributes:
        label: Specification name of the family.
        jobs: Job variant slug to its definition; exactly the two variants Engine Spec section 8.1
            names for the family.
        profiles: Profile index to its label; the four candidate profiles the family reuses.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1)
    jobs: Mapping[str, JobDefinition] = Field(min_length=2)
    profiles: Mapping[int, str] = Field(min_length=4)


class PairingEntry(BaseModel):
    """One job/profile pairing and its single locked assignment.

    Attributes:
        pairing_id: Stable identifier, `<family>.<job>.profile-<index>`, which encodes the other
            fields so a rename or a transposed entry is visible rather than plausible.
        family: Family slug the pairing belongs to.
        job: Job variant slug within that family.
        job_variant: `A` or `B`, repeated from the family definition so the split rule can be read
            from an entry alone.
        profile: Candidate profile index, 1 to 4.
        assignment: Exactly one of `dev`, `heldout` or `exploratory`.
        scenario: Scenario directory that carries content for this pairing, if any. Planned
            pairings have no content until the evaluation milestones add it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    pairing_id: str = Field(min_length=1)
    family: str = Field(min_length=1)
    job: str = Field(min_length=1)
    job_variant: Literal["A", "B"]
    profile: int = Field(ge=1, le=4, strict=True)
    assignment: Literal["dev", "heldout", "exploratory"]
    scenario: str | None = None


class AssignmentsHash(BaseModel):
    """The recorded digest of the assignment content and the input it covers.

    Attributes:
        algorithm: Always `sha256`; the loader has no second digest form.
        input: Prose stating exactly what was hashed, so the digest is reproducible from the file.
        value: Lowercase hex SHA-256 over that input.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    algorithm: Literal["sha256"]
    input: str = Field(min_length=1)
    value: str = Field(pattern=SHA256_PATTERN)


class SplitRegistry(BaseModel):
    """The frozen split registry: version, lock time, rule in prose, pairings and their digest.

    Attributes:
        version: Registry version, starting at 1 and equal to the file name's numeric suffix.
        locked_at: Timezone-aware instant the split was locked, so a later change is visibly later.
        split_rule: The rule in prose, so an assignment can be judged without reading this module.
        families: Family slug to its label, jobs and profiles.
        entries: The pairings, sorted by `pairing_id`.
        assignments_hash: Digest over the frozen assignment content.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1, strict=True)
    locked_at: AwareDatetime
    split_rule: str = Field(min_length=1)
    families: Mapping[str, FamilyDefinition] = Field(min_length=1)
    entries: tuple[PairingEntry, ...] = Field(min_length=1)
    assignments_hash: AssignmentsHash


def _json_object(value: object) -> dict[str, object] | None:
    """Narrow one parsed JSON value to a string-keyed mapping.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The value when it is a JSON object, otherwise `None`. JSON object keys are strings by the
        grammar itself, so the cast restates the JSON shape rather than hiding a type error.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _read_registry(path: Path) -> dict[str, object]:
    """Read one registry file as a JSON object without trusting its shape.

    Args:
        path: Registry file to read.

    Returns:
        The parsed document.

    Raises:
        RegistryError: If the file is missing, is not UTF-8, is not JSON, or is not a JSON object.
    """
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise RegistryError(f"{path}: registry cannot be read: {error}") from error
    try:
        parsed: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RegistryError(f"{path}: registry is not UTF-8 JSON: {error}") from error
    document = _json_object(parsed)
    if document is None:
        raise RegistryError(f"{path}: registry is not a JSON object")
    return document


def _summarise_validation(error: ValidationError) -> str:
    """Flatten a pydantic validation failure into one report line.

    Args:
        error: Failure raised while validating the registry document.

    Returns:
        Up to three `location: message` details joined by semicolons, with `<root>` for a failure
        about the whole document, so a malformed registry stays readable in one assertion message.
    """
    details = error.errors(include_url=False)[:3]
    rendered = (
        f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['msg']}"
        for detail in details
    )
    return "; ".join(rendered)


def _canonical_bytes(document: object) -> bytes:
    """Serialise one JSON document canonically, as the recorded hash input requires.

    Args:
        document: JSON value to serialise; the registry document is the only caller.

    Returns:
        UTF-8 bytes with sorted object keys, no insignificant whitespace, no ASCII escaping and no
        NaN or infinity, which JSON does not carry. Array order is preserved, so the entry order a
        reviewer reads is the entry order that was hashed.
    """
    return json.dumps(
        document,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _assignments_sha256(document: Mapping[str, object]) -> str:
    """Hash the frozen assignment content of one registry document.

    Args:
        document: Parsed registry document, including its `assignments_hash` field.

    Returns:
        Lowercase hex SHA-256 over the canonical JSON of the document with `locked_at` and
        `assignments_hash` removed. `locked_at` is excluded because it records when the lock
        happened rather than what was locked, and the digest object is excluded because a value
        cannot hash itself; every other field, including the families and the rule prose, is frozen.
    """
    frozen = {
        key: value
        for key, value in document.items()
        if key not in {"locked_at", "assignments_hash"}
    }
    return hashlib.sha256(_canonical_bytes(frozen)).hexdigest()


def _require_version_matches_file_name(registry: SplitRegistry, path: Path) -> None:
    """Require the version inside the registry to be the version in its file name.

    Args:
        registry: Validated registry document.
        path: File the document came from.

    Raises:
        RegistryError: If the file is not named `splits.v<version>.json`, because one version per
            file is what makes the locked file immutable in practice rather than in intent.
    """
    match = re.fullmatch(REGISTRY_FILE_PATTERN, path.name)
    if match is None:
        raise RegistryError(
            f"{path.name}: a split registry is named splits.v<version>.json so a version is a file"
        )
    if int(match.group("version")) != registry.version:
        raise RegistryError(
            f"{path.name}: records version {registry.version}, which contradicts the file name; a "
            "later version is a new file, never an edit to a locked one"
        )


def _require_locked_hash(registry: SplitRegistry, path: Path) -> None:
    """Require version 1 to still carry the assignment digest it was locked with.

    Args:
        registry: Validated registry document.
        path: File the document came from.

    Raises:
        RegistryError: If the version is not a locked version, or the recorded digest differs from
            the digest this test pins for that version. This is what fails a self-consistent edit
            that recomputes the registry's own hash without publishing a new version.
    """
    pinned = LOCKED_ASSIGNMENTS_SHA256.get(registry.version)
    if pinned is None:
        raise RegistryError(
            f"{path.name}: version {registry.version} is not a locked split version; a content "
            "change needs a new splits.v<version>.json plus an entry in LOCKED_ASSIGNMENTS_SHA256"
        )
    if registry.assignments_hash.value != pinned:
        raise RegistryError(
            f"{path.name}: version {registry.version} is locked to assignments hash {pinned} but "
            f"the registry records {registry.assignments_hash.value}; a changed assignment needs a "
            "new registry version, not a rewritten hash"
        )


def _require_recorded_hash(
    registry: SplitRegistry, document: Mapping[str, object], path: Path
) -> None:
    """Require the recorded digest to match a recomputation over the frozen content.

    Args:
        registry: Validated registry document.
        document: The same document as parsed JSON, which is what the digest covers.
        path: File the document came from.

    Raises:
        RegistryError: Naming both digests when the content and the record disagree, so an edit that
            left the hash alone is caught with the value it should have had.
    """
    recomputed = _assignments_sha256(document)
    if recomputed != registry.assignments_hash.value:
        raise RegistryError(
            f"{path.name}: assignments hash mismatch; the registry records "
            f"{registry.assignments_hash.value} but the assignment content hashes to {recomputed}; "
            "update the hash only as part of a new registry version"
        )


def _require_unique_sorted_entries(registry: SplitRegistry, path: Path) -> None:
    """Require each pairing to appear once and the entries to be sorted by pairing identifier.

    Args:
        registry: Validated registry document.
        path: File the document came from.

    Raises:
        RegistryError: If a pairing identifier repeats or the order is not strictly ascending, so
            two registries with the same assignments are byte-comparable and a duplicate pairing
            cannot silently escape a count.
    """
    identifiers = [entry.pairing_id for entry in registry.entries]
    duplicates = sorted(
        {identifier for identifier in identifiers if identifiers.count(identifier) > 1}
    )
    if duplicates:
        raise RegistryError(f"{path.name}: duplicate pairing ids: {duplicates}")
    ordered = sorted(identifiers)
    if identifiers != ordered:
        first = next(
            later for earlier, later in zip(identifiers, ordered, strict=True) if earlier != later
        )
        raise RegistryError(
            f"{path.name}: entries are not sorted by pairing_id; the first out-of-order entry is "
            f"{first}"
        )


def _require_entries_match_their_id(registry: SplitRegistry, path: Path) -> None:
    """Require every entry's family, job, variant and profile to agree with its identifier.

    Args:
        registry: Validated registry document.
        path: File the document came from.

    Raises:
        RegistryError: If the identifier does not read
            `<family>.<job>.profile-<index>`, if the family or job is not declared, if the profile
            index is not one of the four the family defines, or if a declared field contradicts the
            identifier. A transposed entry then fails instead of moving a pairing between groups.
    """
    for entry in registry.entries:
        parts = entry.pairing_id.split(".")
        if len(parts) != 3 or parts[2] != f"profile-{entry.profile}":
            raise RegistryError(
                f"{path.name}: {entry.pairing_id!r} is not <family>.<job>.profile-<index> with the "
                f"entry's own profile {entry.profile}"
            )
        family = registry.families.get(entry.family)
        if family is None:
            raise RegistryError(f"{path.name}: {entry.pairing_id}: unknown family {entry.family!r}")
        if parts[0] != entry.family:
            raise RegistryError(
                f"{path.name}: {entry.pairing_id!r} names family {parts[0]!r} but the entry says "
                f"{entry.family!r}"
            )
        job = family.jobs.get(entry.job)
        if job is None:
            raise RegistryError(f"{path.name}: {entry.pairing_id}: unknown job {entry.job!r}")
        if parts[1] != entry.job:
            raise RegistryError(
                f"{path.name}: {entry.pairing_id!r} names job {parts[1]!r} but the entry says "
                f"{entry.job!r}"
            )
        if job.variant != entry.job_variant:
            raise RegistryError(
                f"{path.name}: {entry.pairing_id}: job variant {entry.job_variant!r} contradicts "
                f"the family definition's {job.variant!r}"
            )
        if entry.profile not in family.profiles:
            raise RegistryError(
                f"{path.name}: {entry.pairing_id}: profile {entry.profile} is not one of the four "
                f"profiles {sorted(family.profiles)} the family declares"
            )


def _required_assignment(job_variant: str, profile: int) -> str:
    """Return the assignment Engine Spec section 8.1 requires for one variant and profile.

    Args:
        job_variant: `A` or `B`, the family's two job variants.
        profile: Candidate profile index, 1 to 4.

    Returns:
        `dev` for variant A with profiles 1 or 2, `heldout` for variant B with profiles 3 or 4, and
        `exploratory` for every cross-group pairing.
    """
    if profile in (1, 2):
        return "dev" if job_variant == "A" else "exploratory"
    return "heldout" if job_variant == "B" else "exploratory"


def _require_split_rule(registry: SplitRegistry, path: Path) -> None:
    """Require every entry's assignment to be the one Engine Spec section 8.1 requires.

    Args:
        registry: Validated registry document.
        path: File the document came from.

    Raises:
        RegistryError: Naming the first entry whose assignment contradicts the rule. The counts are
            checked separately, because a matching total can still hide two compensating errors.
    """
    for entry in registry.entries:
        required = _required_assignment(entry.job_variant, entry.profile)
        if entry.assignment != required:
            raise RegistryError(
                f"{path.name}: {entry.pairing_id} is assigned {entry.assignment!r} but variant "
                f"{entry.job_variant} with profile {entry.profile} must be {required!r}"
            )


def _validate_registry(document: dict[str, object], *, path: Path) -> SplitRegistry:
    """Validate one split registry: shape, version lock, hash, entries and rule.

    Args:
        document: Parsed registry document, untrusted repository content.
        path: File the document came from, so the version in its name is checked too.

    Returns:
        The validated registry.

    Raises:
        RegistryError: On any shape, version, hash, ordering, identifier, assignment or count
            violation, with the file name and the offending field in the message.
    """
    try:
        registry = SplitRegistry.model_validate(document)
    except ValidationError as error:
        raise RegistryError(
            f"{path.name}: not a split registry: {_summarise_validation(error)}"
        ) from error
    _require_version_matches_file_name(registry, path)
    _require_locked_hash(registry, path)
    _require_recorded_hash(registry, document, path)
    _require_unique_sorted_entries(registry, path)
    _require_entries_match_their_id(registry, path)
    _require_split_rule(registry, path)
    counts = _assignment_totals(registry)
    if counts != dict(EXPECTED_ASSIGNMENT_TOTALS):
        raise RegistryError(
            f"{path.name}: assignment totals {counts} are not "
            f"{dict(EXPECTED_ASSIGNMENT_TOTALS)}; Engine Spec section 8.1 fixes that split"
        )
    if len(registry.entries) != PAIRING_COUNT:
        raise RegistryError(
            f"{path.name}: holds {len(registry.entries)} pairings, not the {PAIRING_COUNT} job and "
            "profile pairings Engine Spec section 8.1 fixes"
        )
    return registry


def _assignment_totals(registry: SplitRegistry) -> dict[str, int]:
    """Count the entries by assignment, in the fixed order of the three groups.

    Args:
        registry: Validated registry document.

    Returns:
        Assignment to count, with a zero for any group the registry happens not to use, so a
        comparison against the expected totals cannot pass by comparing disjoint key sets.
    """
    return {
        assignment: sum(1 for entry in registry.entries if entry.assignment == assignment)
        for assignment in EXPECTED_ASSIGNMENT_TOTALS
    }


@pytest.fixture(scope="module")
def registry_document() -> dict[str, object]:
    """Return the parsed registry document this module validates.

    Returns:
        The parsed `evaluations/manifests/splits.v1.json`, before any validation.
    """
    return _read_registry(REGISTRY_PATH)


@pytest.fixture(scope="module")
def registry(registry_document: dict[str, object]) -> SplitRegistry:
    """Return the validated split registry the tests below inspect.

    Args:
        registry_document: Parsed registry document.

    Returns:
        The validated registry, already proven locked and internally consistent.
    """
    return _validate_registry(registry_document, path=REGISTRY_PATH)


def test_registry_is_the_locked_version_one(registry: SplitRegistry) -> None:
    """The registry is version 1, named for version 1, and records when it was locked."""
    assert registry.version == 1
    assert REGISTRY_PATH.name == "splits.v1.json"
    assert registry.locked_at.utcoffset() is not None, "locked_at must carry a timezone offset"
    assert registry.assignments_hash.algorithm == "sha256"


def test_only_known_registry_versions_exist_on_disk() -> None:
    """Every registry file on disk is a version this test pins, one file per version."""
    paths = sorted(MANIFESTS_ROOT.glob("splits.v*.json"))
    assert paths == [REGISTRY_PATH], f"unexpected split registries: {[path.name for path in paths]}"
    versions = [
        int(match.group("version"))
        for path in paths
        if (match := re.fullmatch(REGISTRY_FILE_PATTERN, path.name)) is not None
    ]
    assert versions == sorted(LOCKED_ASSIGNMENTS_SHA256), (
        "every registry version needs a pinned assignments hash in LOCKED_ASSIGNMENTS_SHA256"
    )


def test_split_rule_is_stated_in_prose(registry: SplitRegistry) -> None:
    """The rule a reviewer reads matches the rule the tests enforce, in the file itself."""
    for token in ("dev", "heldout", "exploratory", "Engine Spec section 8.1"):
        assert token in registry.split_rule, f"split_rule does not mention {token!r}"


def test_all_twenty_four_pairings_are_present_once(registry: SplitRegistry) -> None:
    """Three families of two jobs and four profiles give exactly twenty-four unique pairings."""
    assert set(registry.families) == set(EXPECTED_FAMILIES)
    for family, definition in registry.families.items():
        assert len(definition.jobs) == 2, f"{family} must declare exactly two job variants"
        assert set(definition.profiles) == {1, 2, 3, 4}, (
            f"{family} must declare four profile indexes"
        )
    assert len(registry.entries) == PAIRING_COUNT
    identifiers = [entry.pairing_id for entry in registry.entries]
    assert len(set(identifiers)) == PAIRING_COUNT


def test_entries_are_sorted_and_their_fields_agree_with_their_id(registry: SplitRegistry) -> None:
    """Ordering is deterministic and no entry can be transposed into another group unnoticed."""
    identifiers = [entry.pairing_id for entry in registry.entries]
    assert identifiers == sorted(identifiers)
    for entry in registry.entries:
        family, job, profile = entry.pairing_id.split(".")
        assert family == entry.family
        assert job == entry.job
        assert profile == f"profile-{entry.profile}"
        assert entry.family in registry.families
        definition = registry.families[entry.family]
        assert job in definition.jobs
        assert entry.job_variant == definition.jobs[job].variant
        assert entry.profile in definition.profiles


def test_every_assignment_follows_the_engine_spec_split_rule(registry: SplitRegistry) -> None:
    """Each pairing carries the assignment section 8.1 gives its variant and profile."""
    for entry in registry.entries:
        assert entry.assignment == _required_assignment(entry.job_variant, entry.profile), (
            f"{entry.pairing_id} contradicts the split rule"
        )


def test_split_totals_are_six_dev_six_heldout_and_twelve_exploratory(
    registry: SplitRegistry,
) -> None:
    """The dataset has the six development and six held-out pairs section 8.1 fixes."""
    assert _assignment_totals(registry) == {"dev": 6, "heldout": 6, "exploratory": 12}


@pytest.mark.parametrize("family", EXPECTED_FAMILIES)
def test_each_family_contributes_two_dev_and_two_heldout(
    registry: SplitRegistry, family: str
) -> None:
    """Every family carries the same 2/2/4 shape, so no family is a development-only fixture set."""
    totals = {
        assignment: sum(
            1
            for entry in registry.entries
            if entry.family == family and entry.assignment == assignment
        )
        for assignment in EXPECTED_ASSIGNMENT_TOTALS
    }
    assert totals == dict(EXPECTED_FAMILY_TOTALS)


def test_recorded_hash_matches_the_canonical_assignment_content(
    registry: SplitRegistry, registry_document: dict[str, object]
) -> None:
    """The recorded digest is reproducible and covers exactly the documented content."""
    assert _assignments_sha256(registry_document) == registry.assignments_hash.value
    # The digest must exclude the lock time and itself, and cover everything else: a change to the
    # rule, a family definition or one assignment has to move the digest.
    assert "canonical JSON" in registry.assignments_hash.input
    assert "locked_at" in registry.assignments_hash.input


def test_editing_an_assignment_without_a_new_version_fails(
    registry_document: dict[str, object],
) -> None:
    """A changed assignment with version 1 and the old hash fails, naming both digests."""
    edited = copy.deepcopy(registry_document)
    entries = cast("list[dict[str, object]]", edited["entries"])
    changed = next(entry for entry in entries if entry["assignment"] == "dev")
    changed["assignment"] = "exploratory"

    with pytest.raises(RegistryError, match="assignments hash mismatch") as caught:
        _validate_registry(edited, path=REGISTRY_PATH)

    assert registry_document["entries"] != edited["entries"], "the probe must change the content"
    assert "assignments hash mismatch" in str(caught.value)


def test_editing_an_assignment_and_its_hash_without_a_new_version_fails(
    registry_document: dict[str, object],
) -> None:
    """A self-consistent edit still fails, because version 1 is pinned to its locked digest."""
    edited = copy.deepcopy(registry_document)
    entries = cast("list[dict[str, object]]", edited["entries"])
    changed = next(entry for entry in entries if entry["assignment"] == "heldout")
    changed["assignment"] = "exploratory"
    recorded = cast("dict[str, object]", edited["assignments_hash"])
    recorded["value"] = _assignments_sha256(edited)

    with pytest.raises(RegistryError, match="locked to assignments hash") as caught:
        _validate_registry(edited, path=REGISTRY_PATH)

    assert "a changed assignment needs a new registry version" in str(caught.value)


def test_scenario_links_resolve_to_scenario_directories_on_disk(registry: SplitRegistry) -> None:
    """Every content link names a discoverable scenario, and the tree really holds two of them."""
    linked = {entry.scenario: entry.pairing_id for entry in registry.entries if entry.scenario}
    assert set(linked) == set(discover_scenarios()) - {"i2-i4"}
    assert set(linked) == set(CONTENT_SCENARIOS.values())


def test_content_covers_one_dev_and_one_heldout_pairing(registry: SplitRegistry) -> None:
    """Content exists for a development pairing and a held-out one, not only for development."""
    by_pairing = {entry.pairing_id: entry for entry in registry.entries}
    for pairing_id, scenario in CONTENT_SCENARIOS.items():
        entry = by_pairing[pairing_id]
        assert entry.scenario == scenario
    assert {by_pairing[pairing_id].assignment for pairing_id in CONTENT_SCENARIOS} == {
        "dev",
        "heldout",
    }
