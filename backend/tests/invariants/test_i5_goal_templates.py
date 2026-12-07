"""Invariants of the reviewed role, project and new-stack goal templates.

A goal has no employer behind it when it is a project or a new stack, and a role goal has none
until its advert is analysed, so the target skills of such a goal have to come from reviewed data
(IDD §3.3 M5 note; plan §7.4; ADR-014). `goal_templates.v1.json` is that data and these tests are
its gate:

* the committed document is versioned, explains itself and declares a review status the loader
  accepts, and it carries the exact header, template, target and provenance keys the card fixes;
* every template type — role, project and new stack — carries at least two examples, and all three
  seeded domains appear, so no goal type is a single unreviewed sample and no domain is dropped;
* every target resolves to a canonical seed entry, no template repeats a target, every template has
  at least one essential target, and every target states a priority, a depth and a rationale;
* every target is a **skill**, not a concept: `GoalTemplateTarget.skill_id`, `GoalTarget.skill_id`
  and `PathStep.skill_id` are all `SkillId`, so a concept target would load here and then be
  refused when a goal was derived from the template. The test
  `test_a_concept_target_is_refused_by_the_loader` proves the loader refuses one by name;
* no title, summary or rationale names an employer, a person or a link, because a template is
  authored advice rather than a posting;
* the loader is deterministic and read-only: two loads share a digest, loading the committed
document opens it with a read mode and writes nothing, and it refuses a duplicate slug, an unknown
skill, a template without an essential target, a link in a summary and an unknown key;
* the manifest under `evaluations/manifests/` pins the document's exact bytes and counts, and the
  frozen seed bytes themselves are unchanged.

Mutation probes work on a parsed copy in memory: `load_goal_templates` takes bytes, so a red test
never leaves a modified document behind.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.runtime.goal_templates import (
    GOAL_TEMPLATES_DOCUMENT,
    GOAL_TEMPLATES_FILENAME,
    GOAL_TEMPLATES_VERSION,
    MAX_TARGETS,
    MIN_TARGETS,
    GoalTemplateDocument,
    GoalTemplatesError,
    GoalTemplateType,
    TemplateTarget,
    load_committed_goal_templates,
    load_goal_templates,
)
from roleward.engine.runtime.knowledge_seed import (
    SEED_FILENAME,
    SEED_VERSION,
    load_committed_seed,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Repository root, which holds the reviewed evaluation manifests.
REPO_ROOT: Final[Path] = BACKEND_ROOT.parent

#: The committed goal template document this milestone versions.
TEMPLATES_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / GOAL_TEMPLATES_FILENAME

#: The committed seed document the templates are authored against.
SEED_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / SEED_FILENAME

#: The reviewed manifest that pins the templates' bytes and counts.
MANIFEST_PATH: Final[Path] = REPO_ROOT / "evaluations" / "manifests" / "goal_templates.v1.json"

#: The exact top-level keys the document declares, per the delivery card.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "version", "seed_version", "comment", "change_note", "review_status", "templates"}
)

#: The exact keys one template declares.
TEMPLATE_KEYS: Final[frozenset[str]] = frozenset(
    {"slug", "type", "title", "summary", "document_version", "provenance", "targets"}
)

#: The exact keys one template's provenance declares.
TEMPLATE_PROVENANCE_KEYS: Final[frozenset[str]] = frozenset({"basis", "seed_entries", "note"})

#: The exact keys one target declares.
TARGET_KEYS: Final[frozenset[str]] = frozenset(
    {"skill_id", "priority", "depth", "rationale", "provenance"}
)

#: The exact keys one target's provenance declares.
TARGET_PROVENANCE_KEYS: Final[frozenset[str]] = frozenset({"basis", "seed_entry"})

#: The manifest's exact keys, so a pinned value cannot be added or renamed unnoticed.
MANIFEST_KEYS: Final[frozenset[str]] = frozenset(
    {
        "document",
        "version",
        "templates_file",
        "sha256",
        "bytes",
        "seed_version",
        "seed_sha256",
        "created_at",
        "counts",
        "notes",
    }
)

#: The three domains LKRES §10 uses for its fixture corpus, in the seed's review order.
EXPECTED_DOMAINS: Final[tuple[str, ...]] = (
    "backend-engineering",
    "cuda-gpu-engineering",
    "game-engineering",
)

#: Fewest templates each goal type must carry, straight from the card.
MIN_TEMPLATES_PER_TYPE: Final[int] = 2

#: RFC 3339 date-time with a mandatory offset, which is what a manifest timestamp must be.
RFC3339_WITH_OFFSET: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

#: A link, in the two forms a template must never carry: a scheme or a bare host prefix.
URL_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://|www\.")

#: Mode characters that would mean a write or an update rather than a read.
WRITE_MODE_FLAGS: Final[str] = "wax+"


class TemplateOpenRecorder:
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

    def install(self) -> TemplateOpenRecorder:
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
RECORDER: Final[TemplateOpenRecorder] = TemplateOpenRecorder()


def _templates_bytes() -> bytes:
    """Read the committed template document exactly as stored.

    Returns:
        The document's bytes, with no newline translation and no decoding.
    """
    return TEMPLATES_PATH.read_bytes()


def _templates_document() -> dict[str, object]:
    """Parse the committed template document into a mutable copy for a mutation probe.

    Returns:
        The document as a mutable object tree. `load_goal_templates` validates it again, so the
        probe only needs a copy the test can edit without touching the repository.
    """
    parsed: object = json.loads(_templates_bytes())
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _templates(document: dict[str, object]) -> list[dict[str, object]]:
    """List the document's template objects as a mutable list.

    Args:
        document: Parsed template document copy.

    Returns:
        The template objects, so a probe can edit, append or drop one in place.
    """
    templates = document["templates"]
    assert isinstance(templates, list)
    return cast(list[dict[str, object]], templates)


def _targets_of(template: dict[str, object]) -> list[dict[str, object]]:
    """List one template's target objects as a mutable list.

    Args:
        template: Template object of a parsed document copy.

    Returns:
        The target objects of that template.
    """
    targets = template["targets"]
    assert isinstance(targets, list)
    return cast(list[dict[str, object]], targets)


def _mapping(value: object) -> dict[str, object]:
    """Narrow one decoded JSON object to a string-keyed mapping for key comparison.

    Args:
        value: A value decoded from the document, still unknown to the checker.

    Returns:
        The same object typed as a mapping, so its exact key set can be compared without an
        unparameterised ``dict`` type at the call site.
    """
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _load(document: Mapping[str, object], node_ids: frozenset[str]) -> GoalTemplateDocument:
    """Load a mutated document copy through the same path the committed file uses.

    Args:
        document: Parsed document copy to validate.
        node_ids: Canonical seed identifiers the copy may reference.

    Returns:
        The document `load_goal_templates` built from the copy.
    """
    return load_goal_templates(json.dumps(document, indent=2).encode("utf-8"), node_ids=node_ids)


@pytest.fixture(scope="module")
def node_ids() -> frozenset[str]:
    """Return the canonical identifiers every target must resolve to.

    Returns:
        The seed's identifiers, read through the committed seed loader rather than the file.
    """
    return frozenset(load_committed_seed().by_id)


@pytest.fixture(scope="module")
def document(node_ids: frozenset[str]) -> GoalTemplateDocument:
    """Load the committed templates once for the read-only assertions.

    Args:
        node_ids: Canonical seed identifiers the templates may reference.

    Returns:
        The document the application would see.
    """
    return load_committed_goal_templates(node_ids=node_ids)


@pytest.fixture(scope="module")
def domain_by_skill() -> Mapping[str, str]:
    """Map each canonical seed identifier to the domain it is declared in.

    Returns:
        A map from skill identifier to domain slug, read from the committed seed, so a template's
        domain coverage is decided by the seed rather than by the template document.
    """
    return {entry.id: entry.domain for entry in load_committed_seed().entries}


def test_the_document_declares_its_version_and_review_status() -> None:
    """The file name, header marker, versions and review status agree with the loader."""
    assert GOAL_TEMPLATES_FILENAME == f"goal_templates.v{GOAL_TEMPLATES_VERSION}.json"
    document = _templates_document()
    assert set(document) == DOCUMENT_KEYS
    assert document["document"] == GOAL_TEMPLATES_DOCUMENT
    assert document["version"] == GOAL_TEMPLATES_VERSION
    assert document["seed_version"] == SEED_VERSION

    comment = document["comment"]
    change_note = document["change_note"]
    assert isinstance(comment, str) and isinstance(change_note, str)
    assert f"version {GOAL_TEMPLATES_VERSION}" in comment.casefold()
    assert len(comment) >= 200 and len(change_note) >= 200
    # The status is one the loader accepts, and the card accepts either reviewed value.
    assert document["review_status"] in {
        KnowledgeStatus.ACCEPTED.value,
        KnowledgeStatus.PENDING_REVIEW.value,
    }

    # Each template states its own document version and the exact keys the card fixes.
    for template in _templates(document):
        assert set(template) == TEMPLATE_KEYS
        assert template["document_version"] == GOAL_TEMPLATES_VERSION
        provenance = _mapping(template["provenance"])
        assert set(provenance) == TEMPLATE_PROVENANCE_KEYS
        for target in _targets_of(template):
            assert set(target) == TARGET_KEYS
            target_provenance = _mapping(target["provenance"])
            assert set(target_provenance) == TARGET_PROVENANCE_KEYS


def test_every_template_type_carries_at_least_two_examples(
    document: GoalTemplateDocument,
) -> None:
    """Role, project and new-stack goals each have at least two reviewed templates."""
    assert document.templates, "a document with no template gives the goal page nothing to show"
    for template_type in GoalTemplateType:
        of_type = document.templates_of(template_type)
        assert len(of_type) >= MIN_TEMPLATES_PER_TYPE, (
            f"{template_type.value} carries {len(of_type)} templates"
        )
        assert {template.type for template in of_type} == {template_type}


def test_every_target_resolves_to_a_seed_entry(
    document: GoalTemplateDocument, node_ids: frozenset[str]
) -> None:
    """No target, and no template basis, names knowledge outside the reviewed catalogue."""
    assert len(node_ids) == len(load_committed_seed().entries)
    for template in document.templates:
        assert MIN_TARGETS <= len(template.targets) <= MAX_TARGETS
        for target in template.targets:
            assert target.skill_id in node_ids, f"{template.slug} names an unseeded skill"
            # Membership is necessary but not sufficient: the seed holds concepts too, and a goal
            # target must be a `SkillId` that can become a path step.
            assert target.skill_id.startswith("skill:"), (
                f"{template.slug} targets {target.skill_id}, which is not a skill"
            )
            entry = target.provenance.seed_entry
            if target.provenance.basis == "seed_entry":
                assert entry in node_ids, f"{template.slug} cites an unseeded entry"
            else:
                assert entry is None
        for seed_entry in template.provenance.seed_entries:
            assert seed_entry in node_ids, f"{template.slug} is built from an unseeded entry"
        # The template's own basis names exactly the entries its targets resolve to, so a reviewer
        # reads the delta against the seed rather than a restatement of it.
        if template.provenance.basis == "seed_entries":
            assert set(template.provenance.seed_entries) == {
                target.skill_id for target in template.targets
            }, f"{template.slug} lists a basis its targets do not resolve to"


def test_no_template_repeats_a_target(document: GoalTemplateDocument) -> None:
    """One skill appears once in one template, and one target set is listed in one order."""
    slugs = [template.slug for template in document.templates]
    assert len(set(slugs)) == len(slugs), "two templates share a slug"
    for template in document.templates:
        skill_ids = [target.skill_id for target in template.targets]
        assert len(set(skill_ids)) == len(skill_ids), f"{template.slug} repeats a target"
        assert skill_ids == sorted(skill_ids), "the loader must order targets by skill id"
    # The templates are ordered by goal type then slug, so the document order never depends on the
    # order the file lists them in.
    keys = [template.sort_key() for template in document.templates]
    assert keys == sorted(keys)


def test_every_template_has_at_least_one_essential_target(
    document: GoalTemplateDocument,
) -> None:
    """A template always states what the goal cannot be prepared for without."""
    for template in document.templates:
        essential = template.essential_targets()
        assert essential, f"{template.slug} has no essential target"
        assert all(target.priority is RequirementPriority.ESSENTIAL for target in essential)
        assert len(essential) < len(template.targets), (
            f"{template.slug} marks every target essential, which states no priority at all"
        )


def test_every_target_states_a_priority_a_depth_and_a_rationale(
    document: GoalTemplateDocument,
) -> None:
    """Each target carries the fields that make it actionable, in the contract's vocabulary."""
    depths: set[str] = set()
    for template in document.templates:
        assert template.title.strip() == template.title and template.title
        assert template.summary.strip() == template.summary
        # The card asks for two sentences; a summary is judged by its full stops, not its length.
        assert template.summary.count(".") >= 2, f"{template.slug} summary is one sentence"
        for target in template.targets:
            assert isinstance(target.priority, RequirementPriority)
            assert target.depth.strip() == target.depth and target.depth
            assert target.rationale.strip() == target.rationale
            assert target.rationale.endswith("."), f"{template.slug} states no sentence"
            assert len(target.rationale) >= 60, f"{template.slug} states no real reason"
            depths.add(target.depth)
    # A depth is a non-empty string whose vocabulary belongs to objective extraction; a document
    # that used one value for everything would make the field decorative.
    assert len(depths) >= 3, f"the document uses only {sorted(depths)}"

    # The helper agrees with the target list it was built from.
    template = document.templates[0]
    assert template.target_for(template.targets[0].skill_id) == template.targets[0]
    assert template.target_for("skill:not-in-this-template") is None


def test_no_template_names_an_employer_a_person_or_a_url(
    document: GoalTemplateDocument,
) -> None:
    """No prose field carries a link, an '@' address or a company suffix."""
    company_suffixes = (" ltd", " llc", " inc", " gmbh", " plc", " corp", " corporation")
    for template in document.templates:
        for text in (template.title, template.summary, template.provenance.note):
            assert URL_PATTERN.search(text) is None, f"{template.slug} carries a link"
            assert "@" not in text, f"{template.slug} carries an address"
            assert not text.casefold().endswith(company_suffixes), (
                f"{template.slug} names a company"
            )
        for target in template.targets:
            assert URL_PATTERN.search(target.rationale) is None
            assert "@" not in target.rationale
    # The negative controls: the pattern really does catch the two shapes it is meant to catch.
    assert URL_PATTERN.search("see https://example.test/posting")
    assert URL_PATTERN.search("see www.example.test")


def test_the_loader_is_deterministic_and_writes_nothing(
    document: GoalTemplateDocument, node_ids: frozenset[str]
) -> None:
    """Two loads of the committed bytes share a digest, and neither opens a file for writing."""
    before_bytes = _templates_bytes()
    before_mtime = TEMPLATES_PATH.stat().st_mtime_ns
    assert load_committed_goal_templates(node_ids=node_ids) == document
    assert load_goal_templates(before_bytes, node_ids=node_ids).digest() == document.digest()

    recorder = RECORDER.install()
    recorder.start()
    try:
        loaded = load_committed_goal_templates(node_ids=node_ids)
    finally:
        recorder.stop()

    opened = recorder.opens
    # The positive control: the loader really did open the committed document.
    assert [path for path, _ in opened if path.endswith(GOAL_TEMPLATES_FILENAME)]
    assert not [open_ for open_ in opened if any(flag in open_[1] for flag in WRITE_MODE_FLAGS)]
    assert loaded.digest() == document.digest()
    assert _templates_bytes() == before_bytes
    assert TEMPLATES_PATH.stat().st_mtime_ns == before_mtime
    # CRLF is a checkout artefact, never a different document.
    assert load_goal_templates(before_bytes.replace(b"\n", b"\r\n"), node_ids=node_ids) == document


def test_the_loader_refuses_a_duplicate_slug(node_ids: frozenset[str]) -> None:
    """Two templates under one slug are refused, naming the slug a goal would reference."""
    document = _templates_document()
    templates = _templates(document)
    templates.append(dict(templates[0]))
    with pytest.raises(GoalTemplatesError, match="appears twice"):
        _load(document, node_ids)


def test_the_loader_refuses_an_unknown_skill(node_ids: frozenset[str]) -> None:
    """A target outside the catalogue, or a basis entry outside it, is refused, not dropped."""
    unknown_target = _templates_document()
    _targets_of(_templates(unknown_target)[0])[0]["skill_id"] = "skill:not-in-the-seed"
    with pytest.raises(GoalTemplatesError, match="skill:not-in-the-seed"):
        _load(unknown_target, node_ids)

    unknown_basis = _templates_document()
    provenance = _templates(unknown_basis)[0]["provenance"]
    assert isinstance(provenance, dict)
    provenance["seed_entries"] = ["skill:not-in-the-seed"]
    with pytest.raises(GoalTemplatesError, match="skill:not-in-the-seed"):
        _load(unknown_basis, node_ids)

    unknown_entry = _templates_document()
    target_provenance = _targets_of(_templates(unknown_entry)[0])[0]["provenance"]
    assert isinstance(target_provenance, dict)
    target_provenance["seed_entry"] = "skill:not-in-the-seed"
    with pytest.raises(GoalTemplatesError, match="skill:not-in-the-seed"):
        _load(unknown_entry, node_ids)


def test_a_concept_target_is_refused_by_the_loader(node_ids: frozenset[str]) -> None:
    """A `concept:` target is refused by name, because a goal target must be a skill.

    The seed carries concepts as well as skills, so the catalogue membership check alone would
    admit one. `GoalTarget.skill_id` and `PathStep.skill_id` are `SkillId`, so a concept target
    would load here and only be refused later, when a goal was derived from the template. The
    probe mutates a copy: `concept:dependency-inversion-principle` is a real seed entry, so the
    refusal proves the prefix rule rather than an unseeded identifier.
    """
    document = _templates_document()
    template = next(
        entry for entry in _templates(document) if entry["slug"] == "csharp-background-service"
    )
    # The probe re-points an existing target at a seeded concept, so the only rule it can trip is
    # the skill-prefix one: the identifier stays catalogue knowledge.
    targets = _targets_of(template)
    assert targets
    targets[0]["skill_id"] = "concept:dependency-inversion-principle"
    provenance = _mapping(targets[0]["provenance"])
    provenance["seed_entry"] = "concept:dependency-inversion-principle"
    assert "concept:dependency-inversion-principle" in node_ids

    with pytest.raises(GoalTemplatesError) as refused:
        _load(document, node_ids)
    message = str(refused.value)
    assert "csharp-background-service" in message
    assert "concept:dependency-inversion-principle" in message
    assert "a goal target is a skill" in message


def test_the_loader_refuses_a_template_without_an_essential_target(
    node_ids: frozenset[str],
) -> None:
    """A template that requires nothing is refused, naming the template."""
    document = _templates_document()
    template = _templates(document)[0]
    for target in _targets_of(template):
        target["priority"] = RequirementPriority.DESIRABLE.value
    slug = template["slug"]
    with pytest.raises(GoalTemplatesError, match="no essential target"):
        _load(document, node_ids)
    assert isinstance(slug, str)


def test_the_loader_refuses_a_url_in_a_summary(node_ids: frozenset[str]) -> None:
    """A link in a summary, a rationale or a title is refused rather than trusted to review."""
    summary = _templates_document()
    _templates(summary)[0]["summary"] = (
        "Read the posting at https://example.test/jobs first. It is."
    )
    with pytest.raises(GoalTemplatesError, match="carries a URL"):
        _load(summary, node_ids)

    rationale = _templates_document()
    _targets_of(_templates(rationale)[0])[0]["rationale"] = (
        "The learner must read www.example.test before starting the work."
    )
    with pytest.raises(GoalTemplatesError, match="carries a URL"):
        _load(rationale, node_ids)

    address = _templates_document()
    _templates(address)[0]["title"] = "Backend engineer, ask recruiting@example.test"
    with pytest.raises(GoalTemplatesError, match="carries an '@'"):
        _load(address, node_ids)


def test_the_loader_refuses_an_unknown_key(node_ids: frozenset[str]) -> None:
    """An added field at any level is refused, so a reviewed document stays closed."""
    extra_document_key = _templates_document()
    extra_document_key["owner_id"] = "profile:0190fixture"
    with pytest.raises(GoalTemplatesError, match="unknown"):
        _load(extra_document_key, node_ids)

    extra_template_key = _templates_document()
    _templates(extra_template_key)[0]["employer"] = "a named company"
    with pytest.raises(GoalTemplatesError, match="unknown"):
        _load(extra_template_key, node_ids)

    extra_target_key = _templates_document()
    _targets_of(_templates(extra_target_key)[0])[0]["salary"] = "not a template field"
    with pytest.raises(GoalTemplatesError, match="unknown"):
        _load(extra_target_key, node_ids)


def test_the_manifest_pins_the_template_bytes_and_counts(
    document: GoalTemplateDocument,
) -> None:
    """The reviewed manifest hashes the committed bytes and records their counts."""
    parsed: object = json.loads(MANIFEST_PATH.read_bytes())
    assert isinstance(parsed, dict)
    manifest = cast(dict[str, object], parsed)
    assert set(manifest) == MANIFEST_KEYS
    assert manifest["document"] == "roleward.goal-templates-manifest"
    assert manifest["version"] == GOAL_TEMPLATES_VERSION
    assert manifest["templates_file"] == GOAL_TEMPLATES_FILENAME
    assert manifest["sha256"] == hashlib.sha256(_templates_bytes()).hexdigest()
    assert manifest["bytes"] == len(_templates_bytes())
    assert manifest["seed_version"] == document.seed_version
    assert manifest["seed_sha256"] == hashlib.sha256(SEED_PATH.read_bytes()).hexdigest()

    created_at = manifest["created_at"]
    assert isinstance(created_at, str) and RFC3339_WITH_OFFSET.match(created_at)

    counts = cast(dict[str, object], manifest["counts"])
    by_type = cast(dict[str, int], counts["by_type"])
    by_priority = cast(dict[str, int], counts["by_priority"])
    assert counts["templates"] == len(document.templates)
    assert counts["targets"] == sum(len(template.targets) for template in document.templates)
    # The manifest is the pinned record, so it must agree with the loader rather than with itself.
    assert by_type == {
        template_type.value: len(document.templates_of(template_type))
        for template_type in GoalTemplateType
        if document.templates_of(template_type)
    }
    assert by_priority == {
        priority.value: sum(
            1
            for template in document.templates
            for target in template.targets
            if target.priority is priority
        )
        for priority in RequirementPriority
        if any(
            target.priority is priority
            for template in document.templates
            for target in template.targets
        )
    }
    # The flattened count map the loader offers says the same thing under its own keys.
    flattened = document.counts()
    assert flattened["templates"] == counts["templates"]
    assert flattened["targets"] == counts["targets"]
    for type_name, type_count in by_type.items():
        assert flattened[f"by_type.{type_name}"] == type_count
    for priority_name, priority_count in by_priority.items():
        assert flattened[f"by_priority.{priority_name}"] == priority_count

    notes = manifest["notes"]
    assert isinstance(notes, str)
    assert "not_covered" in notes and "CP14" in notes


def test_the_seed_bytes_are_unchanged() -> None:
    """The frozen seed is exactly the catalogue these templates were authored against."""
    assert SEED_FILENAME == f"knowledge_seed.v{SEED_VERSION}.json"
    assert (
        hashlib.sha256(SEED_PATH.read_bytes()).hexdigest()
        == "c3675432903fdcdbf978a36e5be930f01571d9651b90f184a6702da59f379b27"
    )


def test_the_three_domains_are_represented(domain_by_skill: Mapping[str, str]) -> None:
    """Backend, CUDA/GPU and game engineering each appear in a template of every goal type."""
    document = load_committed_goal_templates(node_ids=frozenset(domain_by_skill))
    assert tuple(sorted(set(domain_by_skill.values()))) == tuple(sorted(EXPECTED_DOMAINS))
    for template_type in GoalTemplateType:
        covered = {
            domain_by_skill[target.skill_id]
            for template in document.templates_of(template_type)
            for target in template.targets
        }
        assert covered == set(EXPECTED_DOMAINS), (
            f"{template_type.value} does not cover {sorted(set(EXPECTED_DOMAINS) - covered)}"
        )
    # Every target is a TemplateTarget, so a projection cannot smuggle in a plain mapping.
    for template in document.templates:
        for target in template.targets:
            assert isinstance(target, TemplateTarget)
