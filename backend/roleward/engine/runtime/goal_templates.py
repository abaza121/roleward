"""The reviewed goal templates: one versioned document and one read-only, deterministic loader.

A role goal has an advert that the Job Analyst turns into employer requirements, but a project goal
and a new-stack goal have no advert at all, and a role goal whose advert has not been analysed yet
has no requirements either. IDD §3.3 (M5 note) and plan §7.4 make a reviewed template the source of
those targets, and ADR-014 decision 2 keeps a template target labelled inferred: it is authored
preparation advice, never an employer requirement. The committed `goal_templates.v1.json` is that
reviewed document, and this module validates it into the read-only view the goal gap and path read.

Rules this module implements
----------------------------
* **Every target is catalogue knowledge.** A target names a canonical seed identifier from
  `knowledge_seed.v1.json`, so a template can never point a learner at a skill the reviewed
  catalogue does not hold (ADR-014 decision 9). An identifier outside `node_ids` stops the load
  instead of being dropped, because a silently shortened template would derive a quieter gap.
* **Every target is a skill, not a concept.** The seed carries both `skill:` and `concept:` entries,
  so membership alone would admit a concept. `GoalTemplateTarget.skill_id`, `GoalTarget.skill_id`
  and `PathStep.skill_id` are all `SkillId` (`^skill:`), so a concept target would load here and
  then be refused by the goal contract when a goal was derived from the template. The loader
  therefore requires the `skill:` prefix as well, and refuses a concept target by name.
* **Priority and depth reuse the contract's own vocabularies.** `RequirementPriority` is the closed
  `essential`/`desirable`/`uncertain` set (Engine Spec §5.2, §5.4; PRD US-02) and `ObjectiveDepth`
  is the non-empty depth string §3.1 describes, so a template target and a job requirement are
  counted and shown the same way without this module inventing a second vocabulary. Every template
  keeps at least one essential target, so a template never describes a goal with no required skill.
* **Provenance names seed entries, never a copied source.** A template's provenance is either
  `seed_entries`, listing the seed entries its targets are built from, or `authored` when it rests
  on no single entry. A target's provenance is `seed_entry` with the entry it is taken from, or
  `authored` with `null`. No template carries a citation, an excerpt or a URL: the seed entry is
  the citable unit, and restating a publisher here would claim a reading nobody performed.
* **Nothing here can identify an employer.** A template is not a posting, so a URL, an `@` address,
  a project requirement or a company name has no place in it. The loader refuses a link in a title,
  a summary or a rationale rather than trusting review alone.

Determinism and what this module never does
-------------------------------------------
`load_goal_templates` parses the bytes it is given, sorts targets by `skill_id` and templates by
`(type, slug)`, and writes nothing: no file, no cache, no clock, no network and no mutation of
committed data. The same bytes produce an equal `GoalTemplateDocument` and the same `digest()` in
one process or two, and a checkout with LF or CRLF resolves to the same values because everything is
derived from parsed data. The document is committed, reviewed and immutable at runtime, so a
malformed one is a defect in this repository: it stops the load with a message naming the template
or target, never a partial document.

Out of scope: this module derives no gap, orders no path, ranks no template and picks a template for
a goal. Selecting a template, recording a goal version and applying a learner's target edit are I6
work above this loader; the model never writes here, and the seed stays a separate frozen document.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from types import MappingProxyType
from typing import Final, cast

from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.planning import ObjectiveDepth
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.runtime.knowledge_seed import SEED_VERSION

#: Document type this loader accepts, so another committed JSON file cannot load as a template set.
GOAL_TEMPLATES_DOCUMENT: Final[str] = "roleward.goal-templates"

#: The only template document version this loader understands; the file name carries it as well.
GOAL_TEMPLATES_VERSION: Final[int] = 1

#: Committed template document this loader reads, beside the `roleward.engine` package.
GOAL_TEMPLATES_FILENAME: Final[str] = "goal_templates.v1.json"

#: Exact top-level keys of the document, so a header field cannot be renamed or added unnoticed.
_DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "version", "seed_version", "comment", "change_note", "review_status", "templates"}
)

#: Exact keys of one template, so an unversioned extra field cannot ride along with reviewed data.
_TEMPLATE_KEYS: Final[frozenset[str]] = frozenset(
    {"slug", "type", "title", "summary", "document_version", "provenance", "targets"}
)

#: Exact keys of one template's provenance record.
_TEMPLATE_PROVENANCE_KEYS: Final[frozenset[str]] = frozenset({"basis", "seed_entries", "note"})

#: Exact keys of one target, matching every field of `TemplateTarget` and its provenance.
_TARGET_KEYS: Final[frozenset[str]] = frozenset(
    {"skill_id", "priority", "depth", "rationale", "provenance"}
)

#: Exact keys of one target's provenance record.
_TARGET_PROVENANCE_KEYS: Final[frozenset[str]] = frozenset({"basis", "seed_entry"})

#: Fewest targets a template may carry: below this it describes no goal worth deriving a gap for.
MIN_TARGETS: Final[int] = 3

#: Most targets a template may carry, so a template stays a goal rather than a whole syllabus.
MAX_TARGETS: Final[int] = 10

#: Review statuses a reviewed template document may be published under.
_DOCUMENT_STATUSES: Final[frozenset[KnowledgeStatus]] = frozenset(
    {KnowledgeStatus.ACCEPTED, KnowledgeStatus.PENDING_REVIEW}
)

#: Bases a whole template may state: built from named seed entries, or authored without them.
_TEMPLATE_BASES: Final[frozenset[str]] = frozenset({"seed_entries", "authored"})

#: Bases one target may state: taken from a named seed entry, or authored without it.
_TARGET_BASES: Final[frozenset[str]] = frozenset({"seed_entry", "authored"})

#: Prefix every goal target must carry: the contracts' `SkillId` grammar, not the concept one.
_SKILL_PREFIX: Final[str] = "skill:"

#: A link, in the two forms a written document would carry one: a scheme or a bare host prefix.
_URL_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://|www\.", re.IGNORECASE
)


class GoalTemplateType(StrEnum):
    """Which kind of goal one template serves, mirroring the `GoalType` plan §7.1 freezes.

    `engine/contracts/goal.py` does not exist in this checkout — X5.03 owns the new contract models
    — so this local vocabulary carries the same three values and is the only place a template type
    is decided here. When X5.03 lands, this enum is replaced by `contracts.goal.GoalType` and the
    loader's wire values stay identical, because they are the ones PRD US-24 closes.

    Attributes:
        ROLE: A goal to prepare for a role, whose advert supplies requirements once it is analysed.
        PROJECT: A goal to deliver a project, which has no advert and no employer.
        NEW_STACK: A goal to become productive in a technology stack the learner is new to.
    """

    ROLE = "role"  # PRD US-24 closed goal type; plan §7.1 `GoalType`.
    PROJECT = "project"  # PRD US-24; ADR-014 decision 1.
    NEW_STACK = "new_stack"  # PRD US-24; ADR-014 decision 2 `stack_template`.


class GoalTemplatesError(ValueError):
    """Raised when the committed goal templates cannot be loaded as reviewed data.

    A template failure is a defect in this repository, never a learner-facing outcome: the document
    is committed, reviewed and immutable at runtime, so a broken one — an unknown key, a duplicate
    slug, a target the seed does not carry, a template with no essential target, a link in a summary
    — stops the call loudly instead of being dropped, defaulted or partially loaded. The message
    names the offending template or target and the rule that rejected it, so a reviewer can correct
    the data without a debugger; it carries only document and seed text, never learner content.
    """


@dataclass(frozen=True, slots=True)
class TemplateTargetProvenance:
    """Where one target comes from: a named seed entry, or the author's own judgement.

    Attributes:
        basis: `seed_entry` when the target is taken from one seed entry, `authored` when it
            rests on no single entry.
        seed_entry: Canonical seed identifier the target is taken from, or `None` for an authored
            target. A `seed_entry` basis always carries one.
    """

    basis: str
    seed_entry: str | None

    def as_payload(self) -> Mapping[str, object]:
        """Render this provenance as the JSON object the digest is taken over.

        Returns:
            A read-only map of the two provenance fields, in their declared order.
        """
        return MappingProxyType({"basis": self.basis, "seed_entry": self.seed_entry})


@dataclass(frozen=True, slots=True)
class TemplateProvenance:
    """What whole template is built from, so a reviewer can read the delta against the seed.

    Attributes:
        basis: `seed_entries` when the template is built from named entries, `authored` when it is
            not.
        seed_entries: Canonical seed identifiers the template is built from, sorted; empty only for
            an authored template.
        note: One sentence saying why these entries form this template.
    """

    basis: str
    seed_entries: tuple[str, ...]
    note: str

    def as_payload(self) -> Mapping[str, object]:
        """Render this provenance as the JSON object the digest is taken over.

        Returns:
            A read-only map of the three provenance fields, with the entries as a list so the
            canonical JSON is a JSON array.
        """
        return MappingProxyType(
            {"basis": self.basis, "seed_entries": list(self.seed_entries), "note": self.note}
        )


@dataclass(frozen=True, slots=True)
class TemplateTarget:
    """One skill a goal template requires, with the depth it is required at.

    Attributes:
        skill_id: Canonical seed identifier the target names; always in the reviewed catalogue.
        priority: How strongly the target bears on the goal (`essential`, `desirable` or
            `uncertain`), reusing the contract vocabulary a job requirement uses.
        depth: How far the learner must take the skill, for example `explain and apply`.
        rationale: One sentence in this repository's own words naming what the learner must be able
            to do.
        provenance: Which seed entry the target is taken from, or that it was authored.
    """

    skill_id: str
    priority: RequirementPriority
    depth: ObjectiveDepth
    rationale: str
    provenance: TemplateTargetProvenance

    def as_payload(self) -> Mapping[str, object]:
        """Render this target as the JSON object the digest is taken over.

        Returns:
            A read-only map of every authored field, with the priority as its wire value and the
            provenance as a nested object.
        """
        return MappingProxyType(
            {
                "skill_id": self.skill_id,
                "priority": self.priority.value,
                "depth": self.depth,
                "rationale": self.rationale,
                "provenance": dict(self.provenance.as_payload()),
            }
        )


@dataclass(frozen=True, slots=True)
class GoalTemplate:
    """One reviewed template: the targets a goal of this kind starts from.

    The template is derived data: `load_goal_templates` builds every field from the document's bytes
    and nothing here is written back. Targets are ordered by `skill_id`, so two checkouts that list
    the same targets in another order produce an equal template and the same digest.

    Attributes:
        slug: Lowercase kebab-case identifier, unique across the document.
        type: Which kind of goal the template serves.
        title: Human-readable title, naming no employer.
        summary: Two sentences describing the goal the template prepares for.
        document_version: Template document version this template is authored against.
        provenance: What the template is built from.
        targets: Every target, sorted by canonical skill identifier.
    """

    slug: str
    type: GoalTemplateType
    title: str
    summary: str
    document_version: int
    provenance: TemplateProvenance
    targets: tuple[TemplateTarget, ...]

    def essential_targets(self) -> tuple[TemplateTarget, ...]:
        """List the targets the goal cannot be prepared for without.

        Returns:
            Every target whose priority is `essential`, in `skill_id` order; never empty, because
            the loader refuses a template without one.
        """
        return tuple(
            target for target in self.targets if target.priority is RequirementPriority.ESSENTIAL
        )

    def target_for(self, skill_id: str) -> TemplateTarget | None:
        """Find this template's target for one skill.

        Args:
            skill_id: Canonical seed identifier to look up.

        Returns:
            The target naming that skill, or `None` when the template does not require it — a
            template covers a subset of the catalogue, so a missing target is an ordinary answer.
        """
        return next((target for target in self.targets if target.skill_id == skill_id), None)

    def sort_key(self) -> tuple[str, str]:
        """Return the deterministic ordering key of this template.

        Returns:
            The goal type's wire value, then the slug. Sorting on the wire value rather than the
            enum keeps the order stable whatever member order the vocabulary declares.
        """
        return (self.type.value, self.slug)

    def as_payload(self) -> Mapping[str, object]:
        """Render this template as the JSON object the digest is taken over.

        Returns:
            A read-only map of every authored field, with the type as its wire value and the
            provenance and targets as nested objects.
        """
        return MappingProxyType(
            {
                "slug": self.slug,
                "type": self.type.value,
                "title": self.title,
                "summary": self.summary,
                "document_version": self.document_version,
                "provenance": dict(self.provenance.as_payload()),
                "targets": [dict(target.as_payload()) for target in self.targets],
            }
        )


@dataclass(frozen=True, slots=True)
class GoalTemplateDocument:
    """Immutable, ordered view of one loaded goal template document.

    Attributes:
        version: Template document version that was loaded.
        seed_version: Seed version the templates are authored against.
        review_status: Review lifecycle the whole document is published under.
        templates: Every template, sorted by goal type then slug.
    """

    version: int
    seed_version: int
    review_status: KnowledgeStatus
    templates: tuple[GoalTemplate, ...]

    def template(self, slug: str) -> GoalTemplate:
        """Find one template by its slug.

        Args:
            slug: Lowercase kebab-case template slug.

        Returns:
            The template carrying that slug.

        Raises:
            GoalTemplatesError: If no loaded template carries the slug, so a caller never receives
                an empty template it would then derive a gap from.
        """
        found = next((template for template in self.templates if template.slug == slug), None)
        # A missing slug is refused rather than answered with an empty template, because a caller
        # would otherwise derive a gap from no targets and report a goal as already met.
        if found is None:
            raise GoalTemplatesError(
                f"no reviewed goal template carries the slug {slug!r}; the document holds "
                f"{', '.join(template.slug for template in self.templates)}."
            )
        return found

    def templates_of(self, template_type: GoalTemplateType) -> tuple[GoalTemplate, ...]:
        """Select the templates serving one kind of goal, in document order.

        Args:
            template_type: Goal type to select.

        Returns:
            The matching templates in `(type, slug)` order; empty when the document serves none of
            that kind.
        """
        return tuple(template for template in self.templates if template.type is template_type)

    def accepted(self) -> bool:
        """Report whether the document is reviewed and accepted.

        Returns:
            True only when the document's review status is `accepted`; a `pending_review` document
            is loadable for review but must not be presented as authoritative.
        """
        return self.review_status is KnowledgeStatus.ACCEPTED

    def digest(self) -> str:
        """Return the deterministic SHA-256 of this document's templates.

        Returns:
            Sixty-four lowercase hexadecimal characters over the canonical JSON of the sorted
            templates. No path, clock or platform value reaches the hash, so two processes that
            load the same bytes compute the same value.
        """
        payload = [dict(template.as_payload()) for template in self.templates]
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def counts(self) -> Mapping[str, int]:
        """Count the templates and targets overall and by their closed vocabularies.

        The keys are flattened so one mapping carries every pinned count without a nested lookup:
        `templates` and `targets` are totals, `by_type.<MEMBER>` is a goal type's count and
        `by_priority.<value>` is a priority's count.

        Returns:
            A read-only map from count key to count, sorted by key.
        """
        counts: dict[str, int] = {"templates": len(self.templates), "targets": 0}
        for template in self.templates:
            # The type count is per template and the priority count per target, because that is what
            # the manifest pins: how many goals each kind serves, and how many skills each priority
            # demands across the document.
            type_key = f"by_type.{template.type.value}"
            counts[type_key] = counts.get(type_key, 0) + 1
            for target in template.targets:
                priority_key = f"by_priority.{target.priority.value}"
                counts[priority_key] = counts.get(priority_key, 0) + 1
                counts["targets"] += 1
        return MappingProxyType(dict(sorted(counts.items())))


def _object(value: object, where: str) -> dict[str, object]:
    """Require one parsed JSON value to be an object.

    Args:
        value: Parsed JSON value to check.
        where: Description of the position, so a refusal names it.

    Returns:
        The value as a string-keyed dictionary.

    Raises:
        GoalTemplatesError: If the value is not a JSON object.
    """
    if not isinstance(value, dict):
        raise GoalTemplatesError(f"{where} is not a JSON object; the template document is closed.")
    return cast(dict[str, object], value)


def _keys_exactly(actual: Collection[str], expected: frozenset[str], where: str) -> None:
    """Require a parsed object to carry exactly the expected keys.

    Args:
        actual: Keys the object carries.
        expected: Keys the shape allows.
        where: Description of the position, so a refusal names it.

    Raises:
        GoalTemplatesError: If a key is missing or an unknown one is present, naming both sets.
    """
    missing = sorted(expected - set(actual))
    unknown = sorted(set(actual) - expected)
    if missing or unknown:
        raise GoalTemplatesError(
            f"{where} does not carry the required keys: missing {missing}, unknown {unknown}; the "
            "document shape is closed, so a renamed or added field must be a new document version."
        )


def _text(value: object, where: str) -> str:
    """Require one field to be a non-empty, already-trimmed string.

    Args:
        value: Parsed JSON value of the field.
        where: Field description, so a refusal names it.

    Returns:
        The field's text.

    Raises:
        GoalTemplatesError: If the field is absent, not a string, blank or padded with whitespace.
    """
    if not isinstance(value, str) or not value.strip():
        raise GoalTemplatesError(f"{where} must be a non-empty string; it is {value!r}.")
    if value != value.strip():
        raise GoalTemplatesError(f"{where} carries surrounding whitespace: {value!r}.")
    return value


def _no_link(value: object, where: str) -> str:
    """Require one prose field to name no link and no mail address.

    A template is authored preparation advice for a goal that has no posting behind it, so a URL or
    an `@` address in its prose is either a copied source or an employer detail. Either way the
    document would claim something a reviewer cannot check, so it is refused here rather than left
    to a review that has already happened.

    Args:
        value: Parsed JSON value of the field.
        where: Field description, so a refusal names it.

    Returns:
        The field's text, once it is known to carry no link.

    Raises:
        GoalTemplatesError: If the field is not usable prose, carries a URL, or carries an `@`.
    """
    text = _text(value, where)
    if _URL_PATTERN.search(text) is not None:
        raise GoalTemplatesError(
            f"{where} carries a URL: {text!r}; a goal template is authored advice and cites no "
            "link, because the seed entry is the only citable unit."
        )
    if "@" in text:
        raise GoalTemplatesError(
            f"{where} carries an '@': {text!r}; a template names no address, mailbox or account."
        )
    return text


def _slug(value: object, where: str) -> str:
    """Validate one template slug against the lowercase kebab-case grammar.

    Args:
        value: Parsed `slug` value.
        where: Position description, so a refusal names it.

    Returns:
        The slug, once it is lowercase kebab-case.

    Raises:
        GoalTemplatesError: If the slug is blank, padded, or carries a character the grammar
            refuses. A slug is the stable way a goal names a template, so it is not free text.
    """
    raw = _text(value, where)
    if not all(part.isalnum() and part.islower() or part.isdigit() for part in raw.split("-")):
        raise GoalTemplatesError(
            f"{where} slug {raw!r} is not lowercase kebab-case; a slug names a template stably, so "
            "it carries lowercase letters and digits separated by single hyphens."
        )
    if raw.startswith("-") or raw.endswith("-") or "--" in raw:
        raise GoalTemplatesError(
            f"{where} slug {raw!r} has an empty segment; a slug separates its words with single "
            "hyphens and neither starts nor ends with one."
        )
    return raw


def _priority(value: object, where: str) -> RequirementPriority:
    """Resolve one target's priority in the contract's closed vocabulary.

    Args:
        value: Parsed `priority` value.
        where: Target description, so a refusal names the target.

    Returns:
        The priority the target states.

    Raises:
        GoalTemplatesError: If the value is not one of `RequirementPriority`'s members, because a
            priority outside the vocabulary would not be counted by the readiness projection.
    """
    raw = _text(value, f"{where} priority")
    try:
        return RequirementPriority(raw)
    except ValueError as exc:
        raise GoalTemplatesError(
            f"{where} names priority {raw!r}; a target states "
            f"{', '.join(member.value for member in RequirementPriority)}."
        ) from exc


def _template_type(value: object, where: str) -> GoalTemplateType:
    """Resolve one template's goal type in the closed goal vocabulary.

    Args:
        value: Parsed `type` value.
        where: Template description, so a refusal names the template.

    Returns:
        The goal type the template serves.

    Raises:
        GoalTemplatesError: If the value is not one of `GoalTemplateType`'s members.
    """
    raw = _text(value, f"{where} type")
    try:
        return GoalTemplateType(raw)
    except ValueError as exc:
        raise GoalTemplatesError(
            f"{where} names goal type {raw!r}; PRD US-24 closes the set to "
            f"{', '.join(member.value for member in GoalTemplateType)}."
        ) from exc


def _target_provenance(
    value: object, skill_id: str, node_ids: Collection[str], where: str
) -> TemplateTargetProvenance:
    """Validate one target's provenance and resolve the seed entry it names.

    Args:
        value: Parsed provenance object of one target.
        skill_id: Canonical identifier of the target it belongs to, for the refusal message.
        node_ids: Canonical seed identifiers the entry may reference.
        where: Target description, so a refusal names the target.

    Returns:
        The validated provenance.

    Raises:
        GoalTemplatesError: If a key is missing or unknown, the basis is outside the vocabulary, or
            a `seed_entry` basis names nothing, names `null` or names an entry the seed lacks.
    """
    payload = _object(value, f"{where} provenance")
    _keys_exactly(payload, _TARGET_PROVENANCE_KEYS, f"{where} provenance")
    basis = _text(payload["basis"], f"{where} provenance basis")
    if basis not in _TARGET_BASES:
        raise GoalTemplatesError(
            f"{where} provenance names basis {basis!r}; a target is "
            f"{', '.join(sorted(_TARGET_BASES))}."
        )
    entry = payload["seed_entry"]
    # The two bases are mutually exclusive, so each arm states what the other cannot: `authored`
    # names no entry, because a null on a seed-backed target would silently lose the citation.
    if basis == "authored":
        if entry is not None:
            raise GoalTemplatesError(
                f"{where} ({skill_id}) states basis 'authored' and names seed entry {entry!r}; an "
                "authored target rests on no single entry, so the field is null."
            )
        return TemplateTargetProvenance(basis=basis, seed_entry=None)
    if entry is None:
        raise GoalTemplatesError(
            f"{where} ({skill_id}) states basis 'seed_entry' and names no entry; a target taken "
            "from the seed names the entry it is taken from."
        )
    resolved = _text(entry, f"{where} provenance seed_entry")
    # The entry is resolved against the caller's catalogue, not against the target's own skill: a
    # target may be taken from an entry other than the one it names, and either must exist.
    if resolved not in node_ids:
        raise GoalTemplatesError(
            f"{where} ({skill_id}) is taken from seed entry {resolved!r}, which the committed seed "
            "does not carry; a target resolves to reviewed catalogue knowledge or it is refused."
        )
    return TemplateTargetProvenance(basis=basis, seed_entry=resolved)


def _template_provenance(
    value: object, slug: str, node_ids: Collection[str], where: str
) -> TemplateProvenance:
    """Validate one template's provenance and resolve every seed entry it names.

    Args:
        value: Parsed provenance object of one template.
        slug: Slug of the template it belongs to, for the refusal message.
        node_ids: Canonical seed identifiers the entries may reference.
        where: Template description, so a refusal names the template.

    Returns:
        The validated provenance, with its entries sorted and de-duplicated.

    Raises:
        GoalTemplatesError: If a key is missing or unknown, the basis is outside the vocabulary, a
            `seed_entries` basis lists nothing or repeats one entry, or an entry the seed lacks is
            named.
    """
    payload = _object(value, f"{where} provenance")
    _keys_exactly(payload, _TEMPLATE_PROVENANCE_KEYS, f"{where} provenance")
    basis = _text(payload["basis"], f"{where} provenance basis")
    if basis not in _TEMPLATE_BASES:
        raise GoalTemplatesError(
            f"{where} provenance names basis {basis!r}; a template is "
            f"{', '.join(sorted(_TEMPLATE_BASES))}."
        )
    raw_entries = payload["seed_entries"]
    if not isinstance(raw_entries, list):
        raise GoalTemplatesError(
            f"{where} provenance seed_entries for {slug!r} must be a JSON array of seed ids."
        )
    entries = tuple(
        _text(entry, f"{where} provenance seed_entries[{position}]")
        for position, entry in enumerate(cast(list[object], raw_entries))
    )
    # A repeat adds no reviewer-checkable claim, so it is refused rather than quietly collapsed; the
    # returned tuple is sorted so two files listing the same entries produce an equal template.
    if len(set(entries)) != len(entries):
        raise GoalTemplatesError(
            f"{where} provenance for {slug!r} lists a seed entry twice; one entry is one basis "
            "claim, so a repeat says nothing a reviewer can use."
        )
    if basis == "seed_entries" and not entries:
        raise GoalTemplatesError(
            f"{where} provenance for {slug!r} states basis 'seed_entries' and lists none; a "
            "template built from the seed names the entries it is built from."
        )
    # Every named entry must exist in the seed the caller passed, so a template cannot be built from
    # knowledge the reviewed catalogue dropped.
    unknown = sorted(set(entries) - set(node_ids))
    if unknown:
        raise GoalTemplatesError(
            f"{where} provenance for {slug!r} names seed entries the committed seed does not "
            f"carry: {unknown}; a template's basis is reviewed catalogue knowledge."
        )
    return TemplateProvenance(
        basis=basis,
        seed_entries=tuple(sorted(entries)),
        note=_no_link(payload["note"], f"{where} provenance note"),
    )


def _target(value: object, node_ids: Collection[str], where: str) -> TemplateTarget:
    """Validate one target object into the frozen target model.

    Args:
        value: Parsed target object at this position in its template.
        node_ids: Canonical seed identifiers the target may name.
        where: Target position description, so a refusal names it.

    Returns:
        The validated target.

    Raises:
        GoalTemplatesError: If the object does not carry exactly the target keys, if the skill is
            not catalogue knowledge, or if the priority, depth, rationale or provenance is unusable.
    """
    payload = _object(value, where)
    _keys_exactly(payload, _TARGET_KEYS, where)
    skill_id = _text(payload["skill_id"], f"{where} skill_id")
    # The skill is the one field the catalogue decides: a target outside it would derive a gap for
    # knowledge no reviewed entry defines (PRD US-24, ADR-014 decision 9).
    if skill_id not in node_ids:
        raise GoalTemplatesError(
            f"{where} names skill {skill_id!r}, which the committed seed does not carry; a target "
            "resolves to the reviewed catalogue or it is refused (PRD US-24, ADR-014 decision 9)."
        )
    # Membership is wider than a target may be: the seed holds concepts too, and both
    # `GoalTarget.skill_id` and `PathStep.skill_id` are `SkillId`, so a concept accepted here
    # would be refused later, when a goal was derived from a template that loaded cleanly.
    if not skill_id.startswith(_SKILL_PREFIX):
        raise GoalTemplatesError(
            f"{where} names {skill_id!r}, which is not a skill; a goal target is a skill, so a "
            "concept cannot become a goal target or a path step."
        )
    named = f"{where} ({skill_id})"
    return TemplateTarget(
        skill_id=skill_id,
        priority=_priority(payload["priority"], named),
        depth=_text(payload["depth"], f"{named} depth"),
        rationale=_no_link(payload["rationale"], f"{named} rationale"),
        provenance=_target_provenance(payload["provenance"], skill_id, node_ids, named),
    )


def _targets(
    value: object, slug: str, node_ids: Collection[str], where: str
) -> tuple[TemplateTarget, ...]:
    """Validate one template's target list, refusing a count or a repeat the card forbids.

    Args:
        value: Parsed `targets` value of one template.
        slug: Slug of the template, for the refusal message.
        node_ids: Canonical seed identifiers the targets may name.
        where: Template description, so a refusal names the template.

    Returns:
        Every validated target, sorted by canonical skill identifier.

    Raises:
        GoalTemplatesError: If the list is not a JSON array, carries fewer than `MIN_TARGETS` or
            more than `MAX_TARGETS` targets, repeats a skill within the template, or carries no
            essential target.
    """
    if not isinstance(value, list):
        raise GoalTemplatesError(f"{where} targets must be a JSON array of target objects.")
    raw_targets = tuple(cast(list[object], value))
    # The count is checked before any target is parsed, so an oversized or empty template is
    # refused for the reason a reviewer must fix rather than for whichever field came first.
    if not MIN_TARGETS <= len(raw_targets) <= MAX_TARGETS:
        raise GoalTemplatesError(
            f"{where} ({slug}) carries {len(raw_targets)} targets; a template carries between "
            f"{MIN_TARGETS} and {MAX_TARGETS}, so it describes a goal rather than a whole syllabus "
            "or a single skill."
        )
    validated = tuple(
        _target(raw, node_ids, f"{where} target {position}")
        for position, raw in enumerate(raw_targets)
    )
    # A template states one target per skill: a second one would leave two priorities or two depths
    # for one skill, and the gap could not say which it derives from.
    seen: set[str] = set()
    for target in validated:
        if target.skill_id in seen:
            raise GoalTemplatesError(
                f"{where} ({slug}) repeats target {target.skill_id}; a template states one target "
                "per skill, so the priority and depth it requires are unambiguous."
            )
        seen.add(target.skill_id)
    # Essential is what makes a template prescriptive rather than a reading list, so a template with
    # none describes a goal nothing is required for.
    if not any(target.priority is RequirementPriority.ESSENTIAL for target in validated):
        raise GoalTemplatesError(
            f"{where} ({slug}) carries no essential target; a goal template states at least one "
            "skill the goal cannot be prepared for without."
        )
    return tuple(sorted(validated, key=lambda target: target.skill_id))


def _template(value: object, position: int, node_ids: Collection[str]) -> GoalTemplate:
    """Validate one template object into the frozen template model.

    Args:
        value: Parsed template object at this position in the document.
        position: Zero-based position, so a refusal can name a template before any field parses.
        node_ids: Canonical seed identifiers the template may reference.

    Returns:
        The validated template, with its targets sorted.

    Raises:
        GoalTemplatesError: If the object does not carry exactly the template keys, or if a field is
            blank, linked, outside its vocabulary or inconsistent with the document version.
    """
    where = f"template {position}"
    payload = _object(value, where)
    _keys_exactly(payload, _TEMPLATE_KEYS, where)
    slug = _slug(payload["slug"], where)
    named = f"{where} {slug!r}"
    document_version = payload["document_version"]
    # A template is authored against the document that carries it, so a template pinned to another
    # version is a copy-paste defect that would let two reviewed versions read as one.
    if (
        not isinstance(document_version, int)
        or isinstance(document_version, bool)
        or document_version != GOAL_TEMPLATES_VERSION
    ):
        raise GoalTemplatesError(
            f"{named} declares document_version {document_version!r}, but "
            f"{GOAL_TEMPLATES_FILENAME} holds version {GOAL_TEMPLATES_VERSION}; a template is "
            "authored against the document version that carries it."
        )
    return GoalTemplate(
        slug=slug,
        type=_template_type(payload["type"], named),
        title=_no_link(payload["title"], f"{named} title"),
        summary=_no_link(payload["summary"], f"{named} summary"),
        document_version=document_version,
        provenance=_template_provenance(payload["provenance"], slug, node_ids, named),
        targets=_targets(payload["targets"], slug, node_ids, named),
    )


def _header(payload: dict[str, object]) -> tuple[int, int, KnowledgeStatus, tuple[object, ...]]:
    """Validate the document header and return the values the templates are built from.

    Args:
        payload: Parsed document object.

    Returns:
        The document version, the seed version, the review status and the raw template list, so the
        caller validates templates only after the header is known to be sound.

    Raises:
        GoalTemplatesError: If a key is missing or unknown, the document marker or version is not
            one this loader supports, the seed version is not the committed one, the review status
            is outside the reviewed set, or the header text is blank or linked.
    """
    _keys_exactly(payload, _DOCUMENT_KEYS, "the template document")
    document = _text(payload["document"], "the template document marker")
    # The marker, the version and the seed version are checked before any template is read, so a
    # document for another purpose, or one authored against a seed this checkout does not hold, is
    # refused for its header rather than for a field deep inside it.
    if document != GOAL_TEMPLATES_DOCUMENT:
        raise GoalTemplatesError(
            f"document {document!r} is not {GOAL_TEMPLATES_DOCUMENT!r}; another committed JSON "
            "file cannot load as the reviewed goal templates."
        )
    version = payload["version"]
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version != GOAL_TEMPLATES_VERSION
    ):
        raise GoalTemplatesError(
            f"the template document declares version {version!r}, but {GOAL_TEMPLATES_FILENAME} "
            f"supports version {GOAL_TEMPLATES_VERSION}; a new document version gets its own file "
            "and loader version."
        )
    seed_version = payload["seed_version"]
    if not isinstance(seed_version, int) or isinstance(seed_version, bool):
        raise GoalTemplatesError(f"seed_version {seed_version!r} is not an integer seed version.")
    if seed_version != SEED_VERSION:
        raise GoalTemplatesError(
            f"the templates are authored against seed version {seed_version}, but the committed "
            f"seed is version {SEED_VERSION}; re-author or re-review them against the seed they "
            "name."
        )
    raw_status = _text(payload["review_status"], "the template review_status")
    try:
        review_status = KnowledgeStatus(raw_status)
    except ValueError as exc:
        raise GoalTemplatesError(
            f"review_status {raw_status!r} is not in the review vocabulary; a document is one of "
            f"{', '.join(member.value for member in KnowledgeStatus)}."
        ) from exc
    # The review vocabulary is wider than the statuses that may publish knowledge, so a proposal or
    # a rejection is refused here rather than shown as a reviewed template set.
    if review_status not in _DOCUMENT_STATUSES:
        raise GoalTemplatesError(
            f"review_status {raw_status!r} cannot publish the templates; a reviewed document is "
            f"{KnowledgeStatus.ACCEPTED.value} or {KnowledgeStatus.PENDING_REVIEW.value}."
        )
    _no_link(payload["comment"], "the template comment")
    _no_link(payload["change_note"], "the template change_note")
    templates = payload["templates"]
    if not isinstance(templates, list):
        raise GoalTemplatesError("templates must be a JSON array of template objects.")
    return version, seed_version, review_status, tuple(cast(list[object], templates))


def _ordered_templates(validated: tuple[GoalTemplate, ...]) -> tuple[GoalTemplate, ...]:
    """Require one template per slug, then order the templates deterministically.

    Args:
        validated: Every template of the document, in the order the file lists them.

    Returns:
        The templates sorted by `(type, slug)`, which is the order the document exposes.

    Raises:
        GoalTemplatesError: If two templates share a slug, because a goal that named the slug would
            then have two reviewed answers and the one it received would depend on file order.
    """
    slugs: set[str] = set()
    for template in validated:
        # A slug is what a goal references, so two templates under one slug would make the answer
        # depend on file order; the first template parsed is therefore not preferred.
        if template.slug in slugs:
            raise GoalTemplatesError(
                f"template slug {template.slug!r} appears twice; a slug names exactly one reviewed "
                "template, and a goal references it by that slug."
            )
        slugs.add(template.slug)
    return tuple(sorted(validated, key=GoalTemplate.sort_key))


def load_goal_templates(payload: bytes, *, node_ids: Collection[str]) -> GoalTemplateDocument:
    """Load one goal template document from the bytes it was committed as.

    Parsing takes the bytes rather than a path so the caller, not the loader, decides what is read:
    the committed document, a copy under review, or a deliberately mutated probe. Nothing is
    written, nothing is cached and no global state changes, so loading the same bytes twice — in one
    process or two — produces equal documents and equal digests. LF and CRLF both parse, and neither
    changes the result, because the document is derived from parsed values.

    Args:
        payload: The document's bytes, as stored.
        node_ids: Canonical seed identifiers a target or a template basis may reference. An
            identifier outside this collection is refused.

    Returns:
        The ordered, read-only document with its templates sorted by `(type, slug)` and each
        template's targets sorted by `skill_id`.

    Raises:
        GoalTemplatesError: If the bytes are not UTF-8 JSON, the header is not the exact reviewed
            header, a template or target carries an unknown or blank field, a slug, goal type,
            priority or basis is outside its vocabulary, a target count is out of range, a slug or
            target is repeated, a template carries no essential target, or a title, summary or
            rationale carries a link.
    """
    try:
        parsed: object = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise GoalTemplatesError(f"the committed goal templates are not valid JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise GoalTemplatesError(f"the committed goal templates are not UTF-8 text: {exc}") from exc
    document = _object(parsed, "the template document")
    version, seed_version, review_status, raw_templates = _header(document)
    # Templates are validated before they are sorted, so a refusal names the position in the file a
    # reviewer is looking at rather than a position in the derived order.
    validated = tuple(
        _template(raw, position, node_ids) for position, raw in enumerate(raw_templates)
    )
    # The slug check and the sort are one step, so a duplicate slug is refused before the document
    # is exposed and the surviving order never depends on how the file listed the templates.
    ordered = _ordered_templates(validated)
    return GoalTemplateDocument(
        version=version,
        seed_version=seed_version,
        review_status=review_status,
        templates=ordered,
    )


def load_committed_goal_templates(*, node_ids: Collection[str]) -> GoalTemplateDocument:
    """Load the goal template document committed beside the `roleward.engine` package.

    Reads exactly one file, `goal_templates.v1.json`, for reading only, and writes nothing back to
    it. The document is not cached at module level, so a reviewer can compare two loads and see the
    committed data rather than a value kept alive from an earlier call.

    Args:
        node_ids: Canonical seed identifiers the templates may reference, normally
            `load_committed_seed().by_id`.

    Returns:
        The ordered, read-only document of the committed templates.

    Raises:
        GoalTemplatesError: If the committed document is missing, unreadable or invalid, in which
            case the repository is broken and must be fixed rather than papered over.
    """
    resource = files("roleward.engine").joinpath(GOAL_TEMPLATES_FILENAME)
    try:
        payload = resource.read_bytes()
    except OSError as exc:
        # A missing or unreadable committed document is a broken repository, so it is reported as
        # one refusal rather than as a bare `OSError` that names no document.
        raise GoalTemplatesError(
            f"the committed goal templates {GOAL_TEMPLATES_FILENAME} could not be read: {exc}"
        ) from exc
    return load_goal_templates(payload, node_ids=node_ids)
