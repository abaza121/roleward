"""Invariants of the reviewed canonical seed and its context-sensitive aliases.

I1-03 versions the canonical shared knowledge the resolver works against, so the data has to be
reviewable and the loader has to be boring. These tests are the gate for both:

* the committed document is versioned, explains itself, covers exactly the three LKRES §10 fixture
  domains and stays inside the card's 30–60 scope target instead of padding to a quota;
* every entry projects into the existing `Skill`/`Concept` contract, so the seed cannot drift from
  the entities the engine validates and cannot publish itself as accepted before CP8 reviews it;
* loading is repeatable and order-independent: the same bytes, the same data in another entry order
  and the same document with CRLF line endings produce an equal catalog, and nothing is written;
* the catalog is immutable and read-only, and loading the committed seed opens exactly that file
  with a read mode — no write and no path under `evaluations/`;
* a conflicting claim fails loudly — a duplicate canonical identifier, a second entry with the same
  label, the same alias text with the same context and sense under two entries, an alias taking
  another entry's label, an entry restating its own label, an undeclared domain, an unknown field
  or an unsupported version — while a surface form claimed with *different* contexts stays an
  ambiguity the resolver must defer (IDD §3.5 step 3, T06);
* `DI` is the worked example: dependency injection and constructor injection are techniques,
  ASP.NET Core dependency injection is a framework implementation and dependency inversion is a
  principle in its own `concept:` entry, so no two senses share one canonical skill;
* the addendum ADR-008 decision 5 directs is reachable: `skill:csharp` and
  `skill:distributed-systems` are reviewed backend entries, C# claims the `language` sense rather
  than `tool`, and each surface the frozen scenario states resolves to exactly one owner;
* the change note's addendum sentence states the entry, skill and concept counts the data holds,
  so a count claim cannot survive the next entry that quietly changes it;
* provenance is a citation a reviewer can open, written in this repository's own words, with a
  licence basis and no retrieval claim that nothing was fetched to support.

Mutation probes work on a parsed copy in memory: `load_seed` takes bytes, so a red test never
leaves a modified seed behind.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.knowledge import Concept, KnowledgeStatus, Skill
from roleward.engine.runtime.knowledge_seed import (
    SEED_DOCUMENT,
    SEED_FILENAME,
    SEED_VERSION,
    AmbiguousSurface,
    KnowledgeSeedError,
    PermissionBasis,
    SeedCatalog,
    SeedEntry,
    Sense,
    load_committed_seed,
    load_seed,
    normalise_surface,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The committed seed document this milestone versions.
SEED_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / SEED_FILENAME

#: The three domains LKRES §10 uses for its fixture corpus, in the seed's review order.
EXPECTED_DOMAINS: Final[tuple[str, ...]] = (
    "backend-engineering",
    "cuda-gpu-engineering",
    "game-engineering",
)

#: The card's scope target for skills, treated as a bound rather than a quota.
MIN_SKILLS: Final[int] = 30
MAX_SKILLS: Final[int] = 60

#: A per-domain floor and ceiling, so one domain cannot hollow out the seed and none can bloat it.
MIN_PER_DOMAIN: Final[int] = 8
MAX_PER_DOMAIN: Final[int] = 20

#: The four DI senses the seed must keep apart (IDD §3.5 example, T06, I1-13).
DI_ENTRIES: Final[Mapping[str, frozenset[str]]] = {
    "skill:dependency-injection": frozenset({Sense.TECHNIQUE}),
    "skill:constructor-injection": frozenset({Sense.TECHNIQUE}),
    "skill:aspnet-core-dependency-injection": frozenset({Sense.FRAMEWORK_IMPLEMENTATION}),
    "concept:dependency-inversion-principle": frozenset({Sense.PRINCIPLE}),
}

#: The two entries that legitimately share the bare surface form `DI`, one context each.
BARE_DI_OWNERS: Final[frozenset[str]] = frozenset(
    {"skill:dependency-injection", "skill:aspnet-core-dependency-injection"}
)

#: The addendum's two entries (ADR-008 decision 5) and the alias sense each one claims.
#:
#: C# is a `language`: a requirement naming it asks for a programming language, not a technique, a
#: mechanism or a named tool, so `tool` would misdescribe what the entry covers.
ADDENDUM_ENTRIES: Final[Mapping[str, frozenset[Sense]]] = {
    "skill:csharp": frozenset({Sense.LANGUAGE}),
    "skill:distributed-systems": frozenset({Sense.TECHNIQUE}),
}

#: Surface forms the frozen `backend-01` requirements state, and the one entry each must resolve to.
ADDENDUM_SURFACES: Final[Mapping[str, str]] = {
    "C#": "skill:csharp",
    "distributed systems": "skill:distributed-systems",
}

#: Directories whose names must not appear in the committed seed data: reviewer-only trees.
REVIEWER_ONLY_MARKERS: Final[tuple[str, ...]] = ("evaluations", "annotations", "heldout")

#: Mode characters that would mean a write or an update rather than a read.
WRITE_MODE_FLAGS: Final[str] = "wax+"


class SeedOpenRecorder:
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

    def install(self) -> SeedOpenRecorder:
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
RECORDER: Final[SeedOpenRecorder] = SeedOpenRecorder()


def _committed_bytes() -> bytes:
    """Read the committed seed exactly as stored.

    Returns:
        The document's bytes, with no newline translation and no decoding.
    """
    return SEED_PATH.read_bytes()


def _seed_document() -> dict[str, object]:
    """Parse the committed seed into a mutable copy for a mutation probe.

    Returns:
        The document as a mutable object tree. `load_seed` validates it again, so the probe only
        needs a copy the test can edit without touching the repository.
    """
    parsed: object = json.loads(_committed_bytes())
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _entries(document: dict[str, object]) -> list[dict[str, object]]:
    """List the document's entry objects as a mutable list.

    Args:
        document: Parsed seed document copy.

    Returns:
        The entry objects, so a probe can edit or append one in place.
    """
    entries = document["entries"]
    assert isinstance(entries, list)
    return cast(list[dict[str, object]], entries)


def _entry(entries: list[dict[str, object]], identifier: str) -> dict[str, object]:
    """Find one entry object by canonical identifier.

    Args:
        entries: Entry objects of a parsed document copy.
        identifier: Canonical identifier to find.

    Returns:
        The matching entry object.

    Raises:
        AssertionError: If the seed does not contain that identifier.
    """
    for entry in entries:
        if entry.get("id") == identifier:
            return entry
    raise AssertionError(f"the seed has no entry {identifier}")


def _aliases(entry: dict[str, object]) -> list[dict[str, object]]:
    """List one entry's alias objects as a mutable list.

    Args:
        entry: Entry object of a parsed document copy.

    Returns:
        The alias objects, so a probe can edit or append one in place.
    """
    aliases = entry["alias_contexts"]
    assert isinstance(aliases, list)
    return cast(list[dict[str, object]], aliases)


def _load(document: dict[str, object]) -> SeedCatalog:
    """Load a mutated document copy through the same path the committed file uses.

    Args:
        document: Parsed document copy to validate.

    Returns:
        The catalog `load_seed` built from the copy.
    """
    return load_seed(json.dumps(document, indent=2).encode("utf-8"))


@pytest.fixture(scope="module")
def catalog() -> SeedCatalog:
    """Load the committed seed once for the read-only assertions.

    Returns:
        The catalog the application would see.
    """
    return load_seed(_committed_bytes())


def test_the_committed_seed_is_versioned_and_explains_itself() -> None:
    """The file name, version field, header comment and change note agree."""
    assert SEED_FILENAME == f"knowledge_seed.v{SEED_VERSION}.json"
    document = _seed_document()
    assert document["document"] == SEED_DOCUMENT
    assert document["version"] == SEED_VERSION
    comment = document["comment"]
    change_note = document["change_note"]
    assert isinstance(comment, str) and isinstance(change_note, str)
    assert f"version {SEED_VERSION}" in comment.casefold()
    assert len(comment) >= 120 and len(change_note) >= 120
    assert document["review_status"] == KnowledgeStatus.ACCEPTED.value


def test_the_seed_covers_the_three_fixture_domains_within_the_scope_target(
    catalog: SeedCatalog,
) -> None:
    """Exactly the three LKRES domains are covered, and the seed stays honestly narrow."""
    assert tuple(domain.slug for domain in catalog.domains) == EXPECTED_DOMAINS
    for domain in catalog.domains:
        assert domain.label and domain.scope

    entries_per_domain = {
        slug: sum(1 for entry in catalog.entries if entry.domain == slug)
        for slug in EXPECTED_DOMAINS
    }
    for slug, count in entries_per_domain.items():
        assert MIN_PER_DOMAIN <= count <= MAX_PER_DOMAIN, f"{slug} has {count} entries"

    skills = [entry for entry in catalog.entries if entry.id.startswith("skill:")]
    assert MIN_SKILLS <= len(skills) <= MAX_SKILLS
    assert sum(entries_per_domain.values()) == len(catalog.entries)


def test_every_entry_projects_into_a_valid_contract_entity(catalog: SeedCatalog) -> None:
    """Each entry builds the contract entity its identifier declares, with its alias texts."""
    entities = catalog.shared_entities()
    assert len(entities) == len(catalog.entries)
    domain_labels = {domain.slug: domain.label for domain in catalog.domains}
    for entity, entry in zip(entities, catalog.entries, strict=True):
        assert entity.id == entry.id
        assert entity.status is KnowledgeStatus.ACCEPTED
        assert entity.label == entry.label and entity.definition == entry.definition
        assert entity.aliases == tuple(alias.text for alias in entry.alias_contexts)
        # Nothing was fetched for this seed, so no entry may claim a source snapshot.
        assert entity.source_refs == ()
        if entry.id.startswith("concept:"):
            assert isinstance(entity, Concept)
            assert entity.domain == domain_labels[entry.domain]
        else:
            assert isinstance(entity, Skill)


def test_loading_the_same_bytes_twice_produces_an_equal_catalog(
    catalog: SeedCatalog,
) -> None:
    """Repeatable loading from committed data, through both entry points."""
    raw = _committed_bytes()
    assert load_seed(raw) == load_seed(raw)
    assert load_committed_seed() == catalog
    assert load_seed(raw) == catalog


def test_reordering_entries_and_crlf_line_endings_do_not_change_the_catalog(
    catalog: SeedCatalog,
) -> None:
    """Order in the file and line endings in a checkout cannot rename or reorder skills."""
    raw = _committed_bytes()
    assert b"\r" not in raw, "the committed seed is LF; the CRLF probe below assumes no stray CR"

    document = _seed_document()
    entries = _entries(document)
    document["entries"] = list(reversed(entries))
    reordered = _load(document)
    assert reordered == catalog
    assert [entry.id for entry in reordered.entries] == [entry.id for entry in catalog.entries]
    assert reordered.alias_index == catalog.alias_index

    assert load_seed(raw.replace(b"\n", b"\r\n")) == catalog


def test_the_catalog_is_read_only(catalog: SeedCatalog) -> None:
    """The derived views and the entries refuse writes, so loading cannot be a mutation path."""
    assert isinstance(catalog.entries, tuple)
    assert isinstance(catalog.alias_index, MappingProxyType)
    assert isinstance(catalog.by_id, MappingProxyType)

    # The declared type has no setter, so the cast only restates the runtime write the test makes.
    mutable_index = cast(dict[str, tuple[str, ...]], catalog.alias_index)
    with pytest.raises(TypeError):
        mutable_index["di"] = ("skill:api-idempotency",)

    entry = catalog.entries[0]
    with pytest.raises(ValidationError):
        entry.label = "another label"


def test_loading_the_committed_seed_writes_nothing_and_opens_no_reviewer_tree() -> None:
    """One read-mode open of the seed file, no write, and no path under the reviewer trees."""
    before_bytes = _committed_bytes()
    before_mtime = SEED_PATH.stat().st_mtime_ns

    recorder = RECORDER.install()
    recorder.start()
    try:
        load_committed_seed()
    finally:
        recorder.stop()

    opened = recorder.opens
    # The positive control: the loader really did open the committed document.
    assert [path for path, _ in opened if path.endswith(SEED_FILENAME)]
    assert not [open_ for open_ in opened if any(flag in open_[1] for flag in WRITE_MODE_FLAGS)]
    assert not [path for path, _ in opened if "evaluations" in path.casefold()]
    assert _committed_bytes() == before_bytes
    assert SEED_PATH.stat().st_mtime_ns == before_mtime


def test_the_committed_seed_names_no_reviewer_only_tree() -> None:
    """The seed data itself points at no annotation, held-out or evaluation tree."""
    text = _committed_bytes().decode("utf-8").casefold()
    for marker in REVIEWER_ONLY_MARKERS:
        assert marker not in text, f"the committed seed names {marker}"


def test_every_alias_declares_its_context_and_sense(catalog: SeedCatalog) -> None:
    """Aliases are reviewable claims, and definitions define rather than restate the label."""
    identities: set[tuple[str, str, str]] = set()
    for entry in catalog.entries:
        assert entry.definition != entry.label
        assert len(entry.definition) >= 40
        assert entry.definition.endswith(".")
        assert len(entry.applicability.context) >= 20
        assert entry.alias_contexts, f"{entry.id} carries no alias context"

        surfaces: set[str] = set()
        for alias in entry.alias_contexts:
            surface = normalise_surface(alias.text)
            assert surface != normalise_surface(entry.label)
            assert surface not in surfaces, f"{entry.id} repeats the alias {alias.text!r}"
            assert len(alias.context) >= 15
            identity = (surface, normalise_surface(alias.context), alias.sense.value)
            assert identity not in identities, f"{entry.id} repeats a claim on {alias.text!r}"
            identities.add(identity)
            surfaces.add(surface)

        for alias in entry.alias_contexts:
            owners = catalog.alias_index[normalise_surface(alias.text)]
            assert entry.id in owners
        assert catalog.alias_index[normalise_surface(entry.label)] == (entry.id,)


def test_ambiguity_is_reported_instead_of_resolved(catalog: SeedCatalog) -> None:
    """A shared surface form is reported with every claim, not merged and not picked."""
    assert catalog.ambiguous_surfaces, "the seed must exercise the ambiguity the resolver defers"
    for ambiguous in catalog.ambiguous_surfaces:
        assert isinstance(ambiguous, AmbiguousSurface)
        identifiers = [owner.canonical_id for owner in ambiguous.owners]
        assert len(set(identifiers)) >= 2
        assert tuple(sorted(identifiers)) == catalog.alias_index[ambiguous.surface]
        # Each claim states something the others do not, which is what makes this ambiguity and
        # not the conflict the loader rejects.
        qualifiers = {(owner.context, owner.sense) for owner in ambiguous.owners}
        assert len(qualifiers) == len(ambiguous.owners)
        for owner in ambiguous.owners:
            assert owner.context is not None and owner.sense is not None


def test_the_four_di_senses_stay_distinct(catalog: SeedCatalog) -> None:
    """`DI` never collapses into one skill: each sense has its own entry, context and qualifier."""
    for identifier, expected_senses in DI_ENTRIES.items():
        entry = catalog.by_id[identifier]
        assert {alias.sense for alias in entry.alias_contexts} == expected_senses

    assert catalog.by_id["concept:dependency-inversion-principle"].id.startswith("concept:")
    framework = catalog.by_id["skill:aspnet-core-dependency-injection"]
    assert framework.applicability.technology is not None
    assert "ASP.NET Core" in framework.applicability.technology
    assert framework.applicability.version_range is not None
    # The composition technique is not bound to one product release.
    assert catalog.by_id["skill:dependency-injection"].applicability.version_range is None

    di_claims = {
        owner.canonical_id: (owner.context, owner.sense)
        for ambiguous in catalog.ambiguous_surfaces
        if ambiguous.surface == "di"
        for owner in ambiguous.owners
    }
    assert set(di_claims) == BARE_DI_OWNERS
    assert len({claim[0] for claim in di_claims.values()}) == 2


def test_provenance_states_a_citation_without_claiming_a_fetch(catalog: SeedCatalog) -> None:
    """Every entry cites a checkable reference and a licence, and version 1 claims no retrieval."""
    for entry in catalog.entries:
        provenance = entry.provenance
        assert provenance.publisher and provenance.reference and provenance.version
        assert provenance.licence
        assert len(provenance.reference) >= 20
        assert normalise_surface(provenance.reference) != normalise_surface(provenance.publisher)
        assert provenance.permission_basis in PermissionBasis
        # This milestone is offline: a retrieval date would be evidence nothing supports.
        assert provenance.retrieved_on is None


def test_the_addendum_entries_are_reviewed_backend_skills(catalog: SeedCatalog) -> None:
    """The two entries ADR-008 decision 5 adds are backend skills with their own alias senses."""
    for identifier, expected_senses in ADDENDUM_ENTRIES.items():
        entry = catalog.by_id[identifier]
        assert entry.id.startswith("skill:")
        assert entry.domain == "backend-engineering"
        assert {alias.sense for alias in entry.alias_contexts} == expected_senses
        # Nothing was fetched for the addendum either, so the citation claims no retrieval date.
        assert entry.provenance.retrieved_on is None

    assert catalog.by_id["skill:csharp"].label == "C#"
    assert catalog.by_id["skill:distributed-systems"].label == "Distributed systems"


def test_the_frozen_scenario_surfaces_resolve_to_exactly_one_entry(
    catalog: SeedCatalog,
) -> None:
    """`C#` and `distributed systems` are each owned once, so the resolver need not defer them."""
    ambiguous = {surface.surface for surface in catalog.ambiguous_surfaces}
    for surface, identifier in ADDENDUM_SURFACES.items():
        key = normalise_surface(surface)
        assert catalog.alias_index[key] == (identifier,)
        assert key not in ambiguous


def test_the_change_note_claims_the_count_the_document_carries(catalog: SeedCatalog) -> None:
    """The addendum sentence states the entry, skill and concept counts the data actually holds."""
    skills = [entry for entry in catalog.entries if entry.id.startswith("skill:")]
    concepts = [entry for entry in catalog.entries if entry.id.startswith("concept:")]
    note = catalog.change_note

    assert f"{len(catalog.entries)} entries" in note
    assert f"{len(skills)} skill:" in note
    assert len(concepts) == 1, "the note names one concept, so the data must carry exactly one"
    assert "one concept:" in note
    # The addendum sentence names the entries it introduced, so a reader can find them.
    for identifier in ADDENDUM_ENTRIES:
        assert identifier in note


def test_a_duplicate_canonical_identifier_fails_loudly() -> None:
    """One canonical identifier names one entry; a second copy stops the load."""
    document = _seed_document()
    entries = _entries(document)
    duplicated = dict(entries[0])
    entries.append(duplicated)
    duplicated_id = entries[0]["id"]
    assert isinstance(duplicated_id, str)
    with pytest.raises(KnowledgeSeedError, match=f"{duplicated_id} appears twice"):
        _load(document)


def test_a_second_entry_with_the_same_label_fails_loudly() -> None:
    """A repeated label is a duplicate node, not a synonym: a synonym belongs in the aliases."""
    document = _seed_document()
    entries = _entries(document)
    entries[1]["label"] = entries[0]["label"]
    with pytest.raises(KnowledgeSeedError, match="both declare the label"):
        _load(document)


def test_an_identical_alias_claim_fails_loudly() -> None:
    """The same form in the same context with the same sense states nothing distinguishing."""
    document = _seed_document()
    entries = _entries(document)
    technique = _entry(entries, "skill:dependency-injection")
    bare_di = next(alias for alias in _aliases(technique) if alias["text"] == "DI")
    _aliases(_entry(entries, "skill:constructor-injection")).append(dict(bare_di))
    with pytest.raises(KnowledgeSeedError, match="both claim"):
        _load(document)


def test_an_alias_cannot_take_another_entrys_label() -> None:
    """A published label is owned by its entry; another node cannot alias itself into it."""
    document = _seed_document()
    entries = _entries(document)
    alias = _aliases(_entry(entries, "skill:constructor-injection"))[0]
    alias["text"] = "Dependency injection"
    with pytest.raises(KnowledgeSeedError, match="is the label of skill:dependency-injection"):
        _load(document)


def test_an_entry_cannot_restate_its_own_label_as_an_alias() -> None:
    """An alias that only repeats the label adds nothing a reviewer can resolve."""
    document = _seed_document()
    entries = _entries(document)
    entry = _entry(entries, "skill:api-idempotency")
    _aliases(entry)[0]["text"] = entry["label"]
    with pytest.raises(KnowledgeSeedError, match="own label"):
        _load(document)


def test_an_undeclared_domain_fails_loudly() -> None:
    """An entry cannot fall outside the declared domains, which would hide a typo."""
    document = _seed_document()
    entries = _entries(document)
    entries[0]["domain"] = "embedded-engineering"
    with pytest.raises(KnowledgeSeedError, match="does not declare"):
        _load(document)


def test_an_unknown_field_or_unsupported_version_fails_loudly() -> None:
    """The document is closed and versioned: a stray field or a future version is refused."""
    with_extra_field = _seed_document()
    _entries(with_extra_field)[0]["owner_id"] = "profile:0190fixture"
    with pytest.raises(KnowledgeSeedError, match="does not meet its schema"):
        _load(with_extra_field)

    future_version = _seed_document()
    future_version["version"] = SEED_VERSION + 1
    with pytest.raises(KnowledgeSeedError, match=f"declares version {SEED_VERSION + 1}"):
        _load(future_version)


def test_the_contract_status_is_the_documents_review_status(catalog: SeedCatalog) -> None:
    """The document value and these three assertions flip together; entities follow the data."""
    assert isinstance(catalog.entries[0], SeedEntry)
    assert catalog.review_status is KnowledgeStatus.ACCEPTED
    assert {entity.status for entity in catalog.shared_entities()} == {catalog.review_status}
