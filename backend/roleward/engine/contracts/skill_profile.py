"""The owner-scoped, versioned skill profile and its closed self-reported level vocabulary.

ADR-014 §3 and ADR-015 §3 make the skill profile the one durable onboarding record that outlives a
single goal: a learner records the skills they already have with a self-assessed level, and the
learner keeps that record when they abandon the rail before a journey exists. Two records carry it
here — `ProfileSkill` is one skill with one self-reported level inside an immutable version, and
`SkillProfileVersion` is that version with its corrections and timestamp.

Three rules are the contract and none of them is negotiable:

* **A self-report is never evidence.** `SelfReportedLevel` is a starting point and a priority hint
  only. It never satisfies a prerequisite, never removes a path step and never appears as a
  projected skill state (D-26; ADR-014 §3). IDD §5.1 lists self-reported knowledge among the
  claims that "does not directly establish competence", so this module carries no `EvidenceId`, no
  `SkillState` and no proficiency score: a document that added one would be a contract version
  event, not a field.
* **The owner comes from `Scope`, never from the payload.** Plan §5 makes scope runtime-owned, so
  this version names no `owner_id` and no `journey_id`. A profile therefore cannot claim to belong
  to somebody else, and account deletion reaches it while journey deletion deliberately does not
  (ADR-014 consequences). The `IdFactory` port mints no profile identifier either: a profile is
  identified by its owner and its version.
* **The record is immutable and versioned.** A correction writes a new version; it never edits the
  one a plan, path or gap was derived from. `version` is monotonic per owner and assigned by the
  commit that stored the version, so an older profile version stays exactly what a learner reviewed.

`ProfileSkill.note` and each entry of `corrections` are bounded learner-written text: a note
explains a level and a correction records why a mapping changed. Neither is a credential field — no
certificate number, no account handle, no identity document — and neither is copied into a derived
projection, because a projection cites the version rather than the payload.

Nothing here reads a clock, selects an identifier or performs I/O; the caller's clock supplies
`updated_at`, exactly as `CandidateProfileVersion` receives `reviewed_at`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, StringConstraints, model_validator

from .base import StrictModel
from .envelope import RecordVersion
from .ids import ExperienceId, SkillId

#: Maximum length of one bounded piece of learner-written profile text.
#:
#: A note explains a level and a correction explains a change; both are short by contract, so a
#: pasted CV or a message thread cannot become a profile payload.
PROFILE_TEXT_MAX_LENGTH: Final[int] = 500

#: One bounded piece of learner-written text: the optional note on a skill, or one correction.
LearnerNote = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=PROFILE_TEXT_MAX_LENGTH,
        strip_whitespace=True,
    ),
]


class SelfReportedLevel(StrEnum):
    """The closed vocabulary of a learner's own assessment of one skill (ADR-014 §3; D-26).

    The four members are ADR-014 §3's list and the plan §7.1 table's: `never`, `basics`,
    `project_use`, `regular_use`. None of them is a proficiency level, a score or a grade, and none
    of them is evidence: `regular_use` does not demonstrate competency any more than `never` denies
    it. A self-report sets the starting point and the priority of a target, which is why the
    vocabulary stops at "how have you used this" rather than at "how good are you".

    Attributes:
        NEVER: No exposure to the skill; the learner has not used it at all.
        BASICS: Familiar with the concepts, without having built anything with them.
        PROJECT_USE: Used it in at least one project, so the learner has practical exposure.
        REGULAR_USE: Uses it routinely, for example professionally or in ongoing work.
    """

    NEVER = "never"  # ADR-014 §3; plan §7.1.
    BASICS = "basics"  # ADR-014 §3; plan §7.1.
    PROJECT_USE = "project_use"  # ADR-014 §3; plan §7.1.
    REGULAR_USE = "regular_use"  # ADR-014 §3; plan §7.1.


class ProfileSkill(StrictModel):
    """One skill the learner has, with their own level and the experience claims behind it.

    Attributes:
        skill_id: Canonical skill the learner is describing. It must already exist in the reviewed
            catalogue: a self-report never mints canonical knowledge (ADR-014 §9).
        level: Closed self-reported level (see `SelfReportedLevel`). It is a starting point, never
            evidence and never a projected skill state.
        experience_ids: Source-backed `Experience` records from the reviewed
            `CandidateProfileVersion` that the learner says support this skill, each once. An
            experience claim is still a claim (IDD §5.1), so citing one labels the self-report with
            its support without turning it into assessment evidence.
        note: The learner's own explanation of the level, bounded and never a credential.
    """

    skill_id: SkillId
    level: SelfReportedLevel
    experience_ids: tuple[ExperienceId, ...] = ()
    note: LearnerNote | None = None

    @model_validator(mode="after")
    def _experience_claims_are_listed_once(self) -> Self:
        """Require each experience claim to be cited once, so a level is weighted once.

        Returns:
            The validated skill unchanged.

        Raises:
            ValueError: If the same experience identifier appears twice. IDD §3.2 gives an
                experience claim one stable identity, and a repeated citation would read as two
                pieces of support for one claim.
        """
        identifiers = list(self.experience_ids)
        if len(set(identifiers)) != len(identifiers):
            raise ValueError(
                "a profile skill cites each experience claim once: IDD §3.2 gives an experience "
                "claim one identity, and a repeated citation would state support the learner does "
                "not have."
            )
        return self


class SkillProfileVersion(StrictModel):
    """One immutable version of the owner's self-reported skill profile (ADR-015 §3; D-26).

    The owner is the authenticated `Scope` of the invocation, never a field of this payload, and the
    record is versioned rather than edited: a later answer writes a new version, so a plan, a path
    or a gap derived from version 2 keeps reading version 2 (ADR-004; ADR-014 §3).

    Attributes:
        version: Monotonic version of this profile for its owner, assigned by the commit that stored
            it. A stale expected version is what `STALE_VERSION` (D-06) exists for at commit time.
        skills: The learner's skills, each listed once, in the canonical order the contract states
            (ascending `skill_id`) so two versions of the same claims compare equal.
        corrections: The learner's own corrections, each a bounded statement of what they changed
            and why. It is an audit trail of intent, not a copy of the corrected payload: the
            corrected content lives in the next version, exactly as `CandidateProfileVersion` keeps
            its corrections.
        updated_at: When the learner saved this version, with a timezone; supplied by the caller's
            injected clock rather than read here.
    """

    version: RecordVersion
    skills: tuple[ProfileSkill, ...] = ()
    corrections: tuple[LearnerNote, ...] = ()
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def _skills_are_unique_and_canonically_ordered(self) -> Self:
        """Require one record per skill, in ascending identifier order.

        Returns:
            The validated profile version unchanged.

        Raises:
            ValueError: If a skill is listed twice or the list is not in canonical order. A repeated
                skill would make the profile's own answer to "what level is this skill" ambiguous,
                and a fixed order keeps two versions of the same claims byte-comparable without
                making a reorder read as a content change.
        """
        identifiers = [skill.skill_id for skill in self.skills]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError(
                "a skill profile lists each skill once: two records for one skill would leave the "
                "learner's own level for that skill undefined (ADR-014 §3)."
            )
        # Canonical order, not the order the learner happened to answer in: the version is the
        # record a goal, a path and a gap pin, so the same claims must serialise identically.
        if identifiers != sorted(identifiers):
            raise ValueError(
                "a skill profile lists its skills in ascending skill_id order; the runtime writes "
                "the canonical order so two versions carrying the same claims compare equal and a "
                "reordered save is not a new answer (ADR-014 §3)."
            )
        return self
