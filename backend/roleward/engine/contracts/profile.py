"""Reviewed candidate profile versions, experience claims and learner corrections.

IDD §3.2 defines `CandidateProfileVersion` as the reviewed baseline of a candidate's own claims,
built from source references, experience claims and the corrections the learner made. The profile
stays a *claim* record: IDD §5.1 separates a résumé's documented experience from assessed ability,
and PRD §5 rule 2 says documented experience "can seed an assumption of familiarity or priority, but
is not equivalent to observed ability". Nothing here records proficiency, and no field could: a
profile version names skills a candidate claims and sources that claim, nothing more.

Corrections are embedded rather than given their own identifier. D-04 defines no instance prefix for
a correction, and inventing one is the same grammar decision already escalated as F-03, so a
correction is identified by its position inside an immutable profile version. Engine Spec §5.1 says
"User correction creates a new reviewed version", which is what the `version` field and the
`reviewed_at` timestamp record: the correction is the audit trail of intent, and the corrected
content lives in the next version.

The record carries no owner field. IDD §5.1 lists `owner_id` and `journey_id` among the fields
evidence and profile records carry, but plan §5 makes scope runtime-owned: the authenticated
invocation supplies `Scope` and payload JSON never does. A profile cannot therefore claim to belong
to somebody else.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .base import StrictModel
from .envelope import RecordVersion
from .ids import ExperienceId, PersistedId, ProfileId, SkillId, SourceId, TechnologyId

#: Context one experience happened in, for example a project type (IDD §3.2 Experience "context").
#:
#: Deliberately an unenumerated non-empty string, following the B2 precedent for fields whose values
#: no specification enumerates: employee-free descriptive text is untrusted data, not a vocabulary,
#: and freezing one here would be an invented closed enum rather than a contract invariant.
ExperienceContext = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One claimed responsibility of an experience (IDD §3.2 "claimed responsibility").
#:
#: Unenumerated for the same reason as `ExperienceContext`; the specification names a free-text
#: claim, and its truth is the review's problem, not the schema's.
ClaimedResponsibility = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Why a learner corrected, confirmed or removed a mapping (Engine Spec §3.1 "correction history").
CorrectionNote = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class CorrectionKind(StrEnum):
    """What a learner did to one mapping or claim (PRD US-06 acceptance criteria).

    Attributes:
        CONFIRM: The learner confirmed a proposed mapping as it stands.
        CORRECT: The learner replaced a proposed mapping with their own wording or target.
        REMOVE: The learner removed a proposed mapping.
    """

    CONFIRM = "confirm"  # PRD §4 US-06 "confirm, correct or remove a mapping".
    CORRECT = "correct"  # PRD §4 US-06.
    REMOVE = "remove"  # PRD §4 US-06.


class ProfileCorrection(StrictModel):
    """One recorded learner correction inside a profile version.

    A correction is self-report, and IDD §5.1 lists "Candidate correction" as evidence that "Does
    not directly establish competence". It therefore changes what the candidate claims, never what
    the candidate has demonstrated; only an accepted assessment can do that (IDD §5.2).

    There is no `id` field: D-04 has no prefix for a correction, and this record is embedded in an
    immutable `CandidateProfileVersion`, so (profile version, position) identifies it.

    Attributes:
        kind: Whether the learner confirmed, corrected or removed the mapping.
        target_id: D-04 identifier of what was corrected — a canonical entity, a requirement or
            another persisted record the mapping referred to.
        note: The learner's own reason, retained for the next plan version (PRD US-06).
        corrected_at: When the learner made the correction; must carry a timezone.
    """

    kind: CorrectionKind
    target_id: PersistedId
    note: CorrectionNote
    corrected_at: AwareDatetime


class Experience(StrictModel):
    """One work or project experience claim with the sources that support it.

    IDD §3.2 keeps `Experience` a claim: "Work or project experience claim" with "context, claimed
    responsibility, source ref". IDD §3.3's `HAS_EXPERIENCE` edge requires "Source attribution", so
    at least one source is mandatory rather than optional; an unattributed claim is exactly the
    self-report that must never read as proof.

    Attributes:
        id: `experience:<uuid7>` instance identifier (D-04).
        context: Where the work happened, in the learner's or reviewer's words.
        claimed_responsibility: What the learner says they did there.
        source_ids: Sources the claim is attributed to, at least one (IDD §3.3).
        claimed_skill_ids: Canonical skills the claim is about (Engine Spec §3.1 Experience "claimed
            skills"). A claim about a skill is not an assessment of it (IDD §5.1).
        technology_ids: Canonical technologies the experience used. IDD §3.3 allows
            `USES_TECHNOLOGY` from a Skill or an Experience, and this is the field that edge reads.
    """

    id: ExperienceId
    context: ExperienceContext
    claimed_responsibility: ClaimedResponsibility
    source_ids: tuple[SourceId, ...] = Field(min_length=1)
    claimed_skill_ids: tuple[SkillId, ...] = ()
    technology_ids: tuple[TechnologyId, ...] = ()


class CandidateProfileVersion(StrictModel):
    """One reviewed, immutable baseline version of a candidate's claims.

    Attributes:
        id: `profile:<uuid7>` instance identifier; a correction creates a new version, not a new
            profile (Engine Spec §5.1).
        version: Monotonic record version assigned by the commit that stored this baseline.
        source_ids: Sources the baseline was extracted from — a CV snapshot, a pasted text. PRD
            US-03 allows a pasted upload; Engine Spec §5.1 permits missing profile input only for a
            plan labelled as generic, so an empty tuple is representable and the label is the
            plan's responsibility (I2).
        experiences: Experience claims of this version (IDD §3.3 `HAS_EXPERIENCE`).
        claimed_skill_ids: Skills the candidate claims, independent of any one experience
            (Engine Spec §3.1 "claimed skills").
        corrections: Learner corrections applied to this version, in the order they were made.
        reviewed_at: When a human accepted this baseline. IDD §3.2 calls the record the "reviewed
            baseline", so an unreviewed extraction is a proposal and is not this type.
    """

    id: ProfileId
    version: RecordVersion
    source_ids: tuple[SourceId, ...] = ()
    experiences: tuple[Experience, ...] = ()
    claimed_skill_ids: tuple[SkillId, ...] = ()
    corrections: tuple[ProfileCorrection, ...] = ()
    reviewed_at: AwareDatetime

    @model_validator(mode="after")
    def _experience_identifiers_are_unique(self) -> Self:
        """Require each experience claim to appear once in one profile version.

        Returns:
            The validated profile version unchanged.

        Raises:
            ValueError: If two experiences share an identifier, which would make `HAS_EXPERIENCE`
                ambiguous and let one claim silently overwrite another in a projection.
        """
        identifiers = [experience.id for experience in self.experiences]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError(
                "a profile version lists each experience once: two claims share an experience "
                "identifier, and IDD §3.2 gives an experience claim one stable identity."
            )
        return self
