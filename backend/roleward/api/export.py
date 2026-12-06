"""The Obsidian export wire documents and the seam its render and download routes use.

I4.06 renders one deterministic `obsidian.md` from an approved plan version: the eight curriculum
sections, the appendices, the source manifest, the anonymised master prompt and every warning it
raised. The card owns no route and is not bound to the application, so this module states what the
transport says on the wire and the protocol the mount card implements over storage. It defines no
route and mounts nothing, so importing it has no side effect and `create_app` still exposes no
export path. The one framework type it names is the request its accessor reads `app.state` from.

**Render, then download.** A render is a write of derived state: the artefact is filed under its
`(plan_id, plan_version)` key so a later download returns the note the learner actually generated
instead of re-rendering a document that may have moved on. The render route therefore takes an
`Idempotency-Key` like every other I2–I4 write, and the download route returns the stored note.
A missing export is a typed `NOT_FOUND` from the surface, never a 200 with an empty file: a client
that downloads before rendering is told to render, not handed a plausible-looking blank note.

**The stored note is the artefact, so the wire has no envelope for the download.** The download
answers the Markdown bytes with `text/markdown; charset=utf-8` and an attachment filename derived
from the stored document's own approved plan version. That filename is deliberately built from a
server-owned, version-shaped value only: it carries no journey title, no employer, no source title,
no locator and no learner identifier, so a downloaded file cannot disclose private data in the
directory it is saved to. The render response carries the engine's own `JourneyExport` document —
Markdown, sections, appendices, manifest, prompt, warnings and content hash — because that is the
value the caller asked the engine to produce.

**Nothing private is exported by the transport.** The route never asks for submitted answer text:
`include_submitted_answers` is not a member of the request body and the surface renders the default
export, which names each attempt, activity, assistance level and rubric version but never the
learner's answer. The engine's privacy rules — no locator in the manifest, only sources linked to an
objective, metadata redaction with a warning — apply unchanged, because this module adds no field to
the export contract.

**A refusal is typed.** A plan version that is absent or belongs to another journey is
`NotFoundFailure`; a version that moved on or a document projecting another version is
`STALE_VERSION`; a version still in draft is `POLICY_REJECTED`; an export over its byte budget is
`PAYLOAD_TOO_LARGE`. Nothing is returned for any of them, so no truncated file can look complete.
"""

from __future__ import annotations

from typing import Final, Literal, Protocol, cast, runtime_checkable

from fastapi import Request
from pydantic import field_validator

from roleward.engine.contracts.base import ContentHash, DerivedMarkdown, StrictModel
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.export import JourneyExport
from roleward.engine.contracts.ids import PlanId, RunId
from roleward.engine.contracts.scope import Scope

#: Name the composed export surface is stored under on `app.state`.
EXPORT_SURFACE_ATTRIBUTE: Final[str] = "export_surface"

#: Safe text an application without a composed surface reports at start-up rather than per request.
MISSING_EXPORT_SURFACE_MESSAGE: Final[str] = (
    "this application holds no export surface; the mount card composes the storage-backed "
    "implementation onto app.state before the export router is included"
)

#: Media type the download route answers with; the artefact is UTF-8 Markdown, never a binary blob.
EXPORT_MEDIA_TYPE: Final[str] = "text/markdown"

#: Filename prefix every downloaded note carries, before its approved plan version.
#:
#: The name is built from a fixed word and a positive integer only. A title, a journey identifier,
#: an employer or a learner address never enters it, so the file a browser saves discloses nothing
#: about the person or the posting it belongs to.
EXPORT_FILENAME_PREFIX: Final[str] = "journey-export-plan-v"

#: Suffix of the exported note, matching the artefact's own file name in the Obsidian vault.
EXPORT_FILENAME_SUFFIX: Final[str] = ".md"

#: Largest JSON body one export render accepts, in bytes.
#:
#: A render request states one optional version and nothing else, so 4 KiB covers the JSON envelope,
#: escaping and whitespace with room to spare while keeping the read bounded.
MAX_EXPORT_BODY_BYTES: Final[int] = 4 * 1024


class ExportRenderBody(StrictModel):
    """One export render request: which approved plan version to render.

    The model carries no owner, journey, plan, run or replay-key member. The scope comes from the
    session and the path and the key from the `Idempotency-Key` header, and the plan identifier is
    resolved from the journey's own active pointer rather than from a caller value.

    Attributes:
        plan_version: Exact approved plan version to render, or `None` for the journey's active
            version. Pinning it lets a caller render the version they are reading instead of a
            newer one that replaced it.
        include_submitted_answers: Always false. The transport does not offer answer text in a
            portable file: Engine Spec §12 lists "unnecessary personal data" among what an export
            avoids, so the flag is refused rather than trusted to a client that may carry it by
            accident.
    """

    plan_version: RecordVersion | None = None
    include_submitted_answers: Literal[False] = False

    @field_validator("plan_version", mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: object) -> object:
        """Refuse a boolean where a plan version belongs.

        Args:
            value: Candidate version exactly as the request body carried it.

        Returns:
            The value unchanged, for the version field to validate.

        Raises:
            ValueError: If the value is a boolean, because `true` would otherwise be read as the
                approved plan version one.
        """
        if isinstance(value, bool):
            raise ValueError("a record version is a positive integer")
        return value


class ExportRenderResult(StrictModel):
    """The committed artefact `export_journey` returns.

    Attributes:
        run_id: Operation run that rendered and filed the export, or the original run on a replay.
        export: The engine's export document: Markdown, the eight sections, the three appendices,
            the metadata-only source manifest, the anonymised master prompt, every warning and the
            content hash of the Markdown it returns.
        replayed: True when this call returned the artefact its replay key already committed, so
            nothing was rendered or written again.
    """

    run_id: RunId
    export: JourneyExport
    replayed: bool


class StoredExport(StrictModel):
    """One filed note, as the download route reads it.

    The document is deliberately narrow: a download needs the bytes, the version that names the
    file and the hash that lets a client detect a changed artefact. The sections, manifest, prompt
    and warnings are already inside the Markdown, so re-listing them here would give two
    representations of one file the chance to disagree.

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the note renders.
        plan_version: Exact approved plan version the note was rendered for.
        markdown: The complete stored `obsidian.md` document.
        content_hash: SHA-256 of that Markdown, so a client can compare it with the render receipt.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    markdown: DerivedMarkdown
    content_hash: ContentHash


def export_filename(plan_version: RecordVersion) -> str:
    """Return the attachment filename one downloaded note carries.

    Args:
        plan_version: Approved plan version the stored note was rendered for, already a positive
            integer validated by its model.

    Returns:
        The filename, for example `journey-export-plan-v1.md`. Only a fixed word and the version
        enter it, so no private value can be disclosed in a saved file's name.
    """
    return f"{EXPORT_FILENAME_PREFIX}{plan_version}{EXPORT_FILENAME_SUFFIX}"


@runtime_checkable
class ExportSurface(Protocol):
    """The export render and the stored-note read the transport calls (X.10 implements this).

    Both methods take the caller's `Scope` first and apply it inside the statement or commit they
    run, so a plan version belonging to another owner or journey is the identical `NotFoundFailure`
    an absent one raises. Neither method takes an owner, a journey or a replay key from a body.

    Every refusal is a typed `RolewardError`, so the one central error mapper renders each status,
    and no route invents an envelope.
    """

    def render(
        self,
        scope: Scope,
        *,
        plan_version: RecordVersion | None,
        replay_key: str,
    ) -> ExportRenderResult:
        """Render one approved plan version's note and file it under its version.

        The implementation reads the plan document, the approved plan, the manifest entries, the
        book companion, the accepted evidence and the attempts inside the caller's scope, calls the
        engine's `export_journey`, and files the result under `(plan_id, version)` with the
        repository's own commit path. A key that already committed this render returns the stored
        receipt and renders nothing again.

        Args:
            scope: Owner and journey the export belongs to; the journey must be set.
            plan_version: Exact approved plan version to render, or `None` for the active one.
            replay_key: `Idempotency-Key` value that makes the render replayable.

        Returns:
            The committed export document with the run that produced it, and whether this call
            replayed a commit.

        Raises:
            NotFoundFailure: If the journey, the plan version or a record the document needs is not
                visible in the scope, identical to an absent one.
            ConflictFailure: `STALE_VERSION` when the document projects another plan or version,
                because a rendered note is never shown under a version the learner did not approve,
                or `IDEMPOTENCY_CONFLICT` when the key already committed a different request.
            ValidationFailure: `POLICY_REJECTED` when the named version is not approved, or
                `PAYLOAD_TOO_LARGE` when the assembled Markdown is over its byte budget.
            InvalidDocumentFailure: If a stored plan or document no longer decodes, or its content
                hash disagrees with the Markdown it carries.
        """
        ...

    def stored(self, scope: Scope, plan_version: RecordVersion | None) -> StoredExport:
        """Read the note filed for one approved plan version, or the active version.

        Args:
            scope: Owner and journey the export belongs to; the journey must be set.
            plan_version: Exact approved plan version whose note is read, or `None` for the active
                one.

        Returns:
            The stored note with the version that names the download and its content hash.

        Raises:
            NotFoundFailure: If no note is filed for that version, or the journey or version is not
                visible in the scope. A missing export and a foreign one answer identically, and
                neither answers with an empty file.
            InvalidDocumentFailure: If the stored note no longer decodes or its hash disagrees with
                the Markdown it carries.
        """
        ...


def application_export_surface(request: Request) -> ExportSurface:
    """Return the export surface the application was composed with.

    Args:
        request: Request being handled. X.10 stores the composed surface on `app.state` beside the
            engine, so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's export surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check because `ExportSurface` is
        a structural protocol: a runtime check would assert method names, not their contracts, and
        would still let a wrong implementation through. A test application installs its own
        implementation on the same attribute and this accessor serves it unchanged.
    """
    surface: object = getattr(request.app.state, EXPORT_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_EXPORT_SURFACE_MESSAGE)
    return cast("ExportSurface", surface)


__all__ = [
    "EXPORT_FILENAME_PREFIX",
    "EXPORT_FILENAME_SUFFIX",
    "EXPORT_MEDIA_TYPE",
    "EXPORT_SURFACE_ATTRIBUTE",
    "MAX_EXPORT_BODY_BYTES",
    "ExportRenderBody",
    "ExportRenderResult",
    "ExportSurface",
    "StoredExport",
    "application_export_surface",
    "export_filename",
]
