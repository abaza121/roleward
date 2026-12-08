"""I3.09 acceptance tests for the unmounted notebook router and its transport contract.

These tests build a minimal authenticated application around `roleward.api.routes.notebook.router`,
a `NotebookSurface` implementation that answers from synthetic documents and a stub of the I3.10
`NotebookAdmissionService`. Nothing here needs the mount card's storage adapters, the real factory
or a sign-in. Each test proves one item of the card:

* **Unmounted but complete.** The router serves all seven paths on a locally constructed
  application, every route publishes its own response model, and importing the real factory exposes
  no notebook path in its routes or in the generated OpenAPI document — mounting stays the mount
  card's single decision.
* **Scope and CSRF before body.** A foreign journey, a missing session and a missing CSRF token are
  each refused for a body that is not even JSON, and neither the surface nor the admission service
  records a call. The same bytes on the caller's own journey are `INVALID_DOCUMENT`, which is the
  positive control proving the body gate exists and runs *after* scope.
* **Bounded bodies.** A pack or selection body past its cap and a body of another declared media
  type are the typed `PAYLOAD_TOO_LARGE`/`UNSUPPORTED_MEDIA_TYPE` refusals, and neither reaches the
  surface. Each JSON write route's cap and each preview route's cap are asserted from its constant.
* **Typed errors only.** `STALE_VERSION`, `NOT_FOUND`, `INVALID_DOCUMENT`, `POLICY_REJECTED` and
  the source ports' refusals reach the client with the statuses the central mapper assigns, in the
  shared failure envelope, with no route-local body and no second copy of the shape.
* **Preview before commit.** A text preview returns the editable text and its hash and writes
  nothing; a confirmation names the preview and echoes the hash, and the receipt carries metadata,
  lineage and the rebuild only. A PDF or URL refusal is the port's typed refusal and stores
  nothing.
* **No private content in logs.** The suite captures every log record while private preview text
  and a notebook reason cross the routes and asserts that none of their sentinels appears.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the identifiers, journeys and documents are invented, and no test opens a
socket, calls a provider or touches a real CV. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, JOURNEYS, OWNERS, SESSIONS
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.api.app import create_app
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.composition import CompositionError, build_fixture_research, compose_i2_i4
from roleward.api.errors import register_error_handlers
from roleward.api.intake import PasteFallback
from roleward.api.middleware import add_http_middleware
from roleward.api.notebook import (
    MAX_NOTEBOOK_BODY_BYTES,
    MAX_NOTEBOOK_PDF_BODY_BYTES,
    MAX_NOTEBOOK_SOURCE_BODY_BYTES,
    NOTEBOOK_ADMISSION_ATTRIBUTE,
    NOTEBOOK_SURFACE_ATTRIBUTE,
    NotebookAdmissionService,
    NotebookDocument,
    NotebookMaterialOutcome,
    NotebookNoteBody,
    NotebookPdfPreviewRequest,
    NotebookSelectionBody,
    NotebookSelectionResult,
    NotebookSourceReceipt,
    NotebookSourceView,
    NotebookSurface,
    NotebookTextPreviewRequest,
    NotebookUrlPreviewRequest,
    PackPreparationResult,
    PackPrepareBody,
    PackSourceView,
    PassageExcerpt,
)
from roleward.api.routes import notebook
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.enums import CoverageState, ErrorCode, OperationStatus
from roleward.engine.contracts.ids import (
    ActivityId,
    JourneyId,
    NoteId,
    ObjectiveId,
    PackId,
    PlanId,
    RunId,
    SourceId,
    SpanId,
)
from roleward.engine.contracts.notebook import (
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    NotebookNoteList,
    NotebookNoteVersion,
    NotebookSelectionRevision,
    ResearchRun,
    SourceAuthority,
    SourceEvaluation,
    SourceEvaluationDecision,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageRebuildReceipt
from roleward.engine.ports.pdf_preview import PdfPreviewError, PreviewRefusal
from roleward.engine.ports.source_acquisition import AcquisitionRefusal
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure, ValidationFailure
from roleward.engine.runtime.facade import OperationOptions
from roleward.engine.runtime.notebook import (
    FIXTURE_RESEARCH_PROVIDER,
    NotebookConfirmation,
    NotebookMaterial,
    NotebookPreview,
    PackResearch,
    PackResearchRequest,
    PackResearchResult,
)
from roleward.engine.runtime.operation_registry import (
    PREPARE_SOURCE_PACK,
    PrepareSourcePackPayload,
)

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "notebook@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-000000000101"
STRANGER_JOURNEY: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-000000000102"
UNKNOWN_JOURNEY: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-0000000001ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000111"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000112"
LEARNER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000121"
STRANGER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000122"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-notebook-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-notebook-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf-token"

#: Documents these fixtures pin: the plan, activity, objective, pack, source and passage.
PLAN: Final[PlanId] = "plan:0190f3a0-9000-7000-8000-000000000201"
ACTIVITY: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000202"
OBJECTIVE: Final[ObjectiveId] = "objective:synthetic-notebook"
PACK: Final[PackId] = "pack:0190f3a0-9000-7000-8000-000000000203"
SOURCE: Final[SourceId] = "source:0190f3a0-9000-7000-8000-000000000204"
SPAN: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000205"
FOREIGN_SPAN: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000215"
UNKNOWN_SPAN: Final[SpanId] = "span:0190f3a0-9000-7000-8000-0000000002ff"
RUN: Final[str] = "run:0190f3a0-9000-7000-8000-000000000206"
NOTE: Final[str] = "note:0190f3a0-9000-7000-8000-000000000207"
RUBRIC: Final[str] = "rubric:synthetic-notebook"

#: Replay keys inside the documented 8..128 character URL-safe set.
CONFIRM_KEY: Final[str] = "synthetic-notebook.confirm.1"

#: A body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"text": '

#: A body member a request must never be able to set, used to prove the models refuse unknown keys.
FORBIDDEN_MEMBER: Final[str] = "owner_id"

#: Text that would appear in the response or a log if private content leaked.
PRIVATE_SOURCE_SENTINEL: Final[str] = "synthetic-private-source-never-logged"
REASON_SENTINEL: Final[str] = "synthetic-reason-never-logged"
SUBMITTED_MESSAGE: Final[str] = "synthetic-submitted-never-logged"

#: The stored excerpt a citation read answers with, and the locator the stored row records.
PASSAGE_TEXT: Final[str] = "A synthetic stored excerpt the citation quotes exactly."
FOREIGN_PASSAGE_TEXT: Final[str] = "An excerpt only another journey's index holds."
PASSAGE_LOCATOR: Final[str] = "Synthetic source, paragraph 4"

#: Request header a confirmation must carry.
IDEMPOTENCY_HEADER: Final[str] = "Idempotency-Key"

#: Correlation header the failure renderer always sets; it differs per request, so a comparison of
#: two refusals excludes it while comparing every other header.
REQUEST_ID_HEADER: Final[str] = "X-Request-Id"


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns."""

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def write_headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one JSON notebook write.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        headers = {"Content-Type": "application/json", **self.headers(csrf=csrf)}
        return headers


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


def _snapshot(*, title: str = "Synthetic note") -> SourceSnapshot:
    """Build one synthetic private notebook source snapshot.

    Args:
        title: Display title the snapshot records.

    Returns:
        The metadata-only snapshot with a journey-private visibility.
    """
    return SourceSnapshot(
        id=SOURCE,
        version=1,
        kind="notebook_upload",
        title=title,
        publisher=None,
        locator="paste:notebook-note",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash="a" * 64,
        fetched_at=SEEDED_AT,
        applicability="synthetic-web-front-end",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _pack(status: LessonSourcePackStatus = LessonSourcePackStatus.READY) -> LessonSourcePack:
    """Build one synthetic immutable source pack.

    Args:
        status: Closed pack status the fixture reports.

    Returns:
        A one-facet pack that selects the synthetic private source.
    """
    return LessonSourcePack(
        id=PACK,
        version=1,
        activity_id=ACTIVITY,
        objective_id=OBJECTIVE,
        objective_version=1,
        selected_snapshot_ids=(SOURCE,),
        coverage=CoverageReport(
            facets=(
                CoverageFacet(
                    facet="synthetic facet",
                    status=CoverageState.COVERED,
                    passage_ids=(SPAN,),
                ),
            )
        ),
        policy_version="synthetic-policy-v1",
        status=status,
    )


def _evaluation() -> SourceEvaluation:
    """Build the reviewed evaluation of the synthetic snapshot.

    Returns:
        An accepted secondary source with a recorded licence review.
    """
    return SourceEvaluation(
        snapshot_id=SOURCE,
        authority=SourceAuthority.SECONDARY,
        relevance="It explains the synthetic objective.",
        licence_review_evidence="Synthetic permission recorded by the fixture.",
        decision=SourceEvaluationDecision.ACCEPTED,
        reasons=("It is the only synthetic source the fixture holds.",),
    )


def _pack_source() -> PackSourceView:
    """Build one prepared-pack source view.

    Returns:
        The stored, excerpt-available source view of the synthetic snapshot.
    """
    return PackSourceView(
        snapshot=_snapshot(),
        evaluation=_evaluation(),
        stored=True,
        excerpt_available=True,
    )


def _preparation(*, reused: bool = False) -> PackPreparationResult:
    """Build one pack-preparation result.

    Args:
        reused: Whether the fixture reports a reused pack.

    Returns:
        The result with the synthetic pack and its one source.
    """
    return PackPreparationResult(
        pack=_pack(),
        activity_id=ACTIVITY,
        sources=(_pack_source(),),
        reused=reused,
        researched=not reused,
        research_run=None
        if reused
        else ResearchRun(
            id=RUN,
            objective_id=OBJECTIVE,
            objective_version=1,
            queries=("synthetic public query",),
            public_scope="synthetic public scope",
            provider="fixture",
            coverage_before=_pack().coverage,
            coverage_after=_pack().coverage,
        ),
        library_source_count=1,
    )


def _notebook_document() -> NotebookDocument:
    """Build the journey's synthetic notebook document.

    Returns:
        One selected source at notebook version 1.
    """
    return NotebookDocument(
        notebook=LearningNotebook(
            journey_id=LEARNER_JOURNEY,
            plan_id=PLAN,
            plan_version=1,
            selected_snapshot_ids=(SOURCE,),
            excluded_snapshot_ids=(),
            active_packs=(),
        ),
        version=1,
        sources=(
            NotebookSourceView(
                snapshot=_snapshot(),
                selected=True,
                excluded=False,
                available=True,
            ),
        ),
    )


def _selection(
    *, version: int = 2, reason: str = "Synthetic selection reason."
) -> NotebookSelectionResult:
    """Build one committed selection revision.

    Args:
        version: Notebook version the revision produced.
        reason: Learner-facing reason the revision records.

    Returns:
        The revision and the selection it produced.
    """
    notebook = LearningNotebook(
        journey_id=LEARNER_JOURNEY,
        plan_id=PLAN,
        plan_version=1,
        selected_snapshot_ids=(SOURCE,),
        excluded_snapshot_ids=(),
        active_packs=(),
    )
    return NotebookSelectionResult(
        revision=NotebookSelectionRevision(
            journey_id=LEARNER_JOURNEY,
            plan_id=PLAN,
            plan_version=1,
            notebook_version=version,
            previous_version=version - 1,
            selected_snapshot_ids=(SOURCE,),
            excluded_snapshot_ids=(),
            active_packs=(),
            reason=reason,
        ),
        notebook=notebook,
        version=version,
    )


def _preview(*, text: str = "Synthetic private note") -> NotebookPreview:
    """Build one resolved preview of the synthetic note.

    Args:
        text: Text the preview carries.

    Returns:
        The preview with a SHA-256 the confirmation can echo.
    """
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return NotebookPreview(
        preview_id="preview:0190f3a0-9000-7000-8000-000000000301",
        material=NotebookMaterial.TEXT,
        text=text,
        content_hash=digest,
        locator="paste:notebook-note",
        title="Synthetic note",
        applicability="synthetic-web-front-end",
    )


def _receipt(*, text: str = "Synthetic private note") -> NotebookSourceReceipt:
    """Build one committed-source receipt.

    Args:
        text: Text the receipt's hash describes.

    Returns:
        The metadata-and-lineage-only receipt the route renders.
    """
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return NotebookSourceReceipt(
        source_id=SOURCE,
        version=1,
        kind="notebook_upload",
        title="Synthetic note",
        locator="paste:notebook-note",
        applicability="synthetic-web-front-end",
        content_hash=digest,
        byte_count=len(text.encode("utf-8")),
        created_at=SEEDED_AT,
        replayed=False,
        preview_id="preview:0190f3a0-9000-7000-8000-000000000301",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
        lineage=CapturedPreviewLineage(
            preview_content_hash=digest,
            edited=False,
            page_locators_retained=False,
        ),
        index=PassageRebuildReceipt(
            source_count=1,
            written=1,
            updated=0,
            unchanged=0,
            removed=0,
            expected_digest="b" * 64,
            stored_digest="b" * 64,
        ),
    )


def _excerpt(*, text: str = PASSAGE_TEXT, span: SpanId = SPAN) -> PassageExcerpt:
    """Build one stored citation passage exactly as the derived index would hold it.

    Args:
        text: The excerpt the stored row holds.
        span: `span:<uuid7>` identifier the row carries.

    Returns:
        The excerpt document whose hash describes the text it carries, so a test can compare the
        answered excerpt with the text it asked for rather than with a placeholder.
    """
    return PassageExcerpt(
        span_id=span,
        snapshot_id=SOURCE,
        source_version=1,
        locator=PASSAGE_LOCATOR,
        text=text,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        created_at=SEEDED_AT,
    )


class _Surface:
    """A `NotebookSurface` over synthetic documents that records what the transport asked for.

    Every read filters on the caller's journey, so a document of another journey is the identical
    `NotFoundFailure` an absent one raises. A test may script a typed error on any operation.

    Attributes:
        journey: Journey the fixture documents belong to.
        calls: Port calls the transport made, in order, with the scope it passed.
        passages: The stored passages the fixture journey's index holds, by `span:` identifier.
        foreign_passages: Passages the fixture index holds for another journey. They are stored and
            indexed, and this scope cannot see them, which is how one read models both a foreign and
            an absent row.
        stale_version: When set, a selection is refused as stale with both versions.
        prepare_error: Error `prepare_pack` raises instead of answering, when set.
        notebook_error: Error `read_notebook` raises instead of answering, when set.
        pack_requests: Every validated pack body the transport passed, in order, so a test can
            prove which members reached the surface.
    """

    def __init__(self) -> None:
        """Seed the surface with the owner's synthetic documents."""
        self.journey: str = LEARNER_JOURNEY
        self.calls: list[tuple[str, Scope]] = []
        self.passages: dict[str, PassageExcerpt] = {SPAN: _excerpt()}
        self.foreign_passages: dict[str, PassageExcerpt] = {
            FOREIGN_SPAN: _excerpt(text=FOREIGN_PASSAGE_TEXT, span=FOREIGN_SPAN)
        }
        self.stale_version: int | None = None
        self.prepare_error: Exception | None = None
        self.notebook_error: Exception | None = None
        self.pack_requests: list[PackPrepareBody] = []
        self.note_requests: list[tuple[NoteId | None, NotebookNoteBody]] = []

    def _require(self, scope: Scope) -> None:
        """Refuse a scope that names another journey.

        Args:
            scope: Owner and journey the request proved.

        Raises:
            NotFoundFailure: If the journey is not the fixture journey.
        """
        if scope.journey_id != self.journey:
            raise NotFoundFailure()

    def prepare_pack(
        self, scope: Scope, activity_id: ActivityId, request: PackPrepareBody
    ) -> PackPreparationResult:
        """Answer one pack preparation inside the caller's journey.

        Args:
            scope: Owner and journey the pack belongs to.
            activity_id: Activity the path names.
            request: The validated pack request.

        Returns:
            The synthetic prepared pack.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        self.pack_requests.append(request)
        self.calls.append(("prepare_pack", scope))
        self._require(scope)
        if self.prepare_error is not None:
            raise self.prepare_error
        if activity_id != ACTIVITY:
            raise NotFoundFailure()
        return _preparation()

    def read_notebook(self, scope: Scope) -> NotebookDocument:
        """Answer the notebook read inside the caller's journey.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            The synthetic notebook document.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        self.calls.append(("read_notebook", scope))
        self._require(scope)
        if self.notebook_error is not None:
            raise self.notebook_error
        return _notebook_document()

    def select_sources(
        self, scope: Scope, request: NotebookSelectionBody
    ) -> NotebookSelectionResult:
        """Answer one selection revision inside the caller's journey.

        Args:
            scope: Owner and journey the notebook belongs to.
            request: The validated revision.

        Returns:
            The committed synthetic revision.

        Raises:
            ConflictFailure: `STALE_VERSION` when a stale version is scripted, with both versions
                and nothing written.
        """
        self.calls.append(("select_sources", scope))
        self._require(scope)
        if self.stale_version is not None:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the notebook moved on from the version this revision states; nothing was written.",
                details={
                    "expected_version": self.stale_version - 1,
                    "actual_version": self.stale_version,
                },
                retryable=True,
            )
        return _selection(reason=request.reason)

    def read_passage(self, scope: Scope, span_id: SpanId) -> PassageExcerpt:
        """Answer one stored passage read inside the caller's journey.

        Args:
            scope: Owner and journey to read inside.
            span_id: `span:<uuid7>` passage the citation names.

        Returns:
            The stored excerpt this fixture journey's index holds for that passage.

        Raises:
            NotFoundFailure: If the fixture journey holds no such passage. The passages stored for
                another journey are held in `foreign_passages` and answered with the same failure,
                exactly as the real store's scope predicate hides them.
        """
        self.calls.append(("read_passage", scope))
        self._require(scope)
        excerpt = self.passages.get(span_id)
        if excerpt is None:
            raise NotFoundFailure()
        return excerpt

    def save_note(
        self, scope: Scope, note_id: NoteId | None, request: NotebookNoteBody
    ) -> NotebookNoteVersion:
        """Answer one note save inside the caller's journey.

        Args:
            scope: Owner and journey the note belongs to.
            note_id: The note the request rewrites, or `None` to create one.
            request: The validated note body.

        Returns:
            The stored synthetic note, at version 1 for a create and at the next version for an
            update.
        """
        self.calls.append(("save_note", scope))
        self.note_requests.append((note_id, request))
        self._require(scope)
        version = 1 if note_id is None else 2
        return NotebookNoteVersion(
            id=NOTE if note_id is None else note_id,
            text=request.text,
            source_id=request.source_id,
            objective_id=request.objective_id,
            version=version,
        )

    def list_notes(self, scope: Scope) -> NotebookNoteList:
        """Answer the journey's note listing.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            One synthetic note that is never evidence, newest first.
        """
        self.calls.append(("list_notes", scope))
        self._require(scope)
        return NotebookNoteList(
            document_version=1,
            notes=(NotebookNoteVersion(id=NOTE, text="Synthetic private note", version=1),),
        )


class _Admission(NotebookAdmissionService):
    """A stand-in for the I3.10 admission service, with the same preview and commit contract.

    It carries no registry, parser or store, so a preview writes nothing and a confirmation returns
    a synthetic receipt. The class subclasses the real service because the application dependency
    proves the bound object is that service; it overrides every method a route calls.

    Attributes:
        calls: Service calls the transport made, in order, with the scope it passed.
        previews: Preview each preview call answers.
        pdf_requests: The validated PDF preview request each PDF call received, in order.
        receipt: Receipt each confirmation answers.
        url_fallback: When set, a URL preview raises this fallback's typed refusal.
        pdf_fallback: When set, a PDF preview raises this fallback's typed refusal.
        confirm_error: Error `confirm` raises instead of answering, when set.
    """

    def __init__(self) -> None:
        """Seed the stub without any parser, store or registry."""
        self.calls: list[tuple[str, Scope]] = []
        self.previews: NotebookPreview = _preview(text=PRIVATE_SOURCE_SENTINEL)
        self.pdf_requests: list[NotebookPdfPreviewRequest] = []
        self.receipt: NotebookSourceReceipt = _receipt(text=PRIVATE_SOURCE_SENTINEL)
        self.url_fallback: PasteFallback | None = None
        self.pdf_fallback: PasteFallback | None = None
        self.confirm_error: Exception | None = None

    def _require(self, scope: Scope) -> None:
        """Refuse a scope that names another journey.

        Args:
            scope: Owner and journey the request proved.

        Raises:
            NotFoundFailure: If the journey is not the fixture journey.
        """
        if scope.journey_id != LEARNER_JOURNEY:
            raise NotFoundFailure()

    def preview_text(self, scope: Scope, request: NotebookTextPreviewRequest) -> NotebookPreview:
        """Answer one text preview without storing anything.

        Args:
            scope: Owner and journey the request proved.
            request: The validated text request.

        Returns:
            The editable synthetic preview.
        """
        self.calls.append(("preview_text", scope))
        self._require(scope)
        del request
        return self.previews

    def preview_pdf(
        self, scope: Scope, request: NotebookPdfPreviewRequest
    ) -> NotebookMaterialOutcome:
        """Answer one PDF preview without storing anything.

        Args:
            scope: Owner and journey the request proved.
            request: The validated PDF request.

        Returns:
            The editable synthetic preview, or the scripted fallback.

        Raises:
            Exception: The fallback's typed refusal is raised by the route, not here.
        """
        self.calls.append(("preview_pdf", scope))
        self._require(scope)
        self.pdf_requests.append(request)
        return self.previews if self.pdf_fallback is None else self.pdf_fallback

    def preview_url(
        self, scope: Scope, request: NotebookUrlPreviewRequest
    ) -> NotebookMaterialOutcome:
        """Answer one URL preview without storing anything.

        Args:
            scope: Owner and journey the request proved.
            request: The validated URL request.

        Returns:
            The editable synthetic preview, or the scripted fallback.
        """
        self.calls.append(("preview_url", scope))
        self._require(scope)
        del request
        return self.previews if self.url_fallback is None else self.url_fallback

    def confirm(self, scope: Scope, confirmation: NotebookConfirmation) -> NotebookSourceReceipt:
        """Answer one confirmation with the synthetic committed receipt.

        Args:
            scope: Owner and journey the request proved.
            confirmation: The preview handle, hash and replay key.

        Returns:
            The synthetic receipt.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        self.calls.append(("confirm", scope))
        self._require(scope)
        del confirmation
        if self.confirm_error is not None:
            raise self.confirm_error
        return self.receipt


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surface, its admission stub and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    surface: _Surface
    admission: _Admission
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(
    engine: Engine,
    settings: Settings,
    surface: NotebookSurface,
    admission: NotebookAdmissionService,
) -> FastAPI:
    """Build the minimal application these tests drive.

    The application carries exactly what the router depends on — the engine, the sign-in throttle
    the session dependency requires, a request-ID/logging/telemetry stack, the failure-envelope
    handlers, one bound notebook surface and the admission stub — and the notebook router alone.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.
        surface: The notebook surface the application serves.
        admission: The admission service the preview and confirmation routes use.

    Returns:
        The configured application.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, NOTEBOOK_SURFACE_ATTRIBUTE, surface)
    setattr(application.state, NOTEBOOK_ADMISSION_ATTRIBUTE, admission)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(notebook.router)
    return application


def _seed_account(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic notebook journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager releases the engine's file handle, so on Windows the
        temporary directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    surface = _Surface()
    admission = _Admission()
    application = _build_app(engine, settings, surface, admission)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                surface=surface,
                admission=admission,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the notebook routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _prepare_path(journey: str, activity: str = ACTIVITY) -> str:
    """Build the pack-preparation path of one journey and activity.

    Args:
        journey: Journey the activity belongs to.
        activity: Activity the path names.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/activities/{activity}/prepare"


def _notebook_path(journey: str) -> str:
    """Build the notebook read path of one journey.

    Args:
        journey: Journey to read.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/notebook"


def _selection_path(journey: str) -> str:
    """Build the notebook selection path of one journey.

    Args:
        journey: Journey whose selection is written.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/selection"


def _text_preview_path(journey: str) -> str:
    """Build the text-preview path of one journey.

    Args:
        journey: Journey the preview belongs to.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources/preview/text"


def _url_preview_path(journey: str) -> str:
    """Build the URL-preview path of one journey.

    Args:
        journey: Journey the preview belongs to.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources/preview/url"


def _pdf_preview_path(journey: str) -> str:
    """Build the PDF-preview path of one journey.

    Args:
        journey: Journey the preview belongs to.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources/preview/pdf"


def _confirm_path(journey: str) -> str:
    """Build the confirmation path of one journey.

    Args:
        journey: Journey the source belongs to.

    Returns:
        The request path.
    """
    return f"{_notebook_path(journey)}/sources"


def _passage_path(journey: str, span: str = SPAN) -> str:
    """Build the citation passage read path of one journey.

    Args:
        journey: Journey whose passage index is read.
        span: `span:<uuid7>` passage the path names.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/passages/{span}"


def _notes_path(journey: str) -> str:
    """Build the private note collection path of one journey.

    Args:
        journey: Journey whose notes are read or created.

    Returns:
        The request path. The collection serves the listing read and the create write, so one path
        appears twice in a route table with two methods.
    """
    return f"/api/v1/journeys/{journey}/notes"


def _note_path(journey: str, note: str = NOTE) -> str:
    """Build the private note path of one journey and one note.

    Args:
        journey: Journey the note belongs to.
        note: `note:<uuid7>` note the path names.

    Returns:
        The request path of the update write.
    """
    return f"/api/v1/journeys/{journey}/notes/{note}"


def _pack_body(**overrides: object) -> dict[str, object]:
    """Build one pack-preparation body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "plan_id": PLAN,
        "plan_version": 1,
        "objective_id": OBJECTIVE,
    }
    body.update(overrides)
    return body


def _selection_body(**overrides: object) -> dict[str, object]:
    """Build one notebook selection body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "plan_id": PLAN,
        "plan_version": 1,
        "reason": REASON_SENTINEL,
        "expected_notebook_version": 1,
        "selected_snapshot_ids": [SOURCE],
        "excluded_snapshot_ids": [],
    }
    body.update(overrides)
    return body


def _text_preview_body(**overrides: object) -> dict[str, object]:
    """Build one text-preview body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "text": PRIVATE_SOURCE_SENTINEL,
        "locator": "paste:notebook-note",
        "title": "Synthetic note",
        "applicability": "synthetic-web-front-end",
    }
    body.update(overrides)
    return body


def _url_preview_body(**overrides: object) -> dict[str, object]:
    """Build one URL-preview body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "url": "https://example.test/synthetic-note",
        "title": "Synthetic note",
        "applicability": "synthetic-web-front-end",
    }
    body.update(overrides)
    return body


def _comparison(response: httpx.Response) -> tuple[int, object, dict[str, str]]:
    """Return what two refusals must agree on: status, envelope and headers but the request ID.

    Args:
        response: One refusal to compare.

    Returns:
        The status, the parsed envelope and the headers with the per-request correlation value
        removed.
    """
    headers = {
        name.lower(): value
        for name, value in response.headers.items()
        if name.lower() != REQUEST_ID_HEADER.lower()
    }
    return response.status_code, response.json(), headers


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure envelope.

    Args:
        response: A response the central mapper rendered.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(response.json()["result"]["code"])


def test_router_is_complete_and_the_factory_mounts_every_notebook_path(
    tmp_path: Path,
) -> None:
    """Prove the router serves every path and that the real factory mounts all of them."""
    route_paths = sorted(
        route.path for route in notebook.router.routes if isinstance(route, APIRoute)
    )
    assert route_paths == sorted(
        [
            _prepare_path("{journey_id}", "{activity_id}"),
            _notebook_path("{journey_id}"),
            _selection_path("{journey_id}"),
            _text_preview_path("{journey_id}"),
            _url_preview_path("{journey_id}"),
            _pdf_preview_path("{journey_id}"),
            _confirm_path("{journey_id}"),
            _passage_path("{journey_id}", "{span_id}"),
            _notes_path("{journey_id}"),
            _notes_path("{journey_id}"),
            _note_path("{journey_id}", "{note_id}"),
        ]
    )
    for route in notebook.router.routes:
        if isinstance(route, APIRoute):
            assert route.response_model is not None
            assert route.operation_id is not None

    settings = _settings(tmp_path / "notebook-mounted.sqlite3")
    application = create_app(settings)
    try:
        document = application.openapi()
        published = set(cast("dict[str, object]", document["paths"]))
        expected = {route.path for route in notebook.router.routes if isinstance(route, APIRoute)}
        assert published & expected == expected
    finally:
        application.state.engine.dispose()


def test_foreign_and_unknown_journeys_are_denied_before_the_body_is_decoded(
    harness: _Harness,
) -> None:
    """Prove scope precedes the body for a foreign, an unknown and a missing journey."""
    stranger = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={**STRANGER.write_headers(), "Content-Type": "application/json"},
    )
    unknown = harness.client.post(
        _text_preview_path(UNKNOWN_JOURNEY),
        content=MALFORMED_BODY,
        headers={**LEARNER.write_headers(), "Content-Type": "application/json"},
    )
    assert _comparison(stranger) == _comparison(unknown)
    assert _error_code(stranger) is ErrorCode.NOT_FOUND
    assert harness.admission.calls == []

    missing = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 401
    assert _error_code(missing) is ErrorCode.UNAUTHENTICATED
    assert harness.admission.calls == []

    no_csrf = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", **LEARNER.headers(csrf=False)},
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.admission.calls == []

    foreign_write = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=STRANGER.write_headers(),
    )
    unknown_write = harness.client.put(
        _selection_path(UNKNOWN_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(),
    )
    assert _comparison(foreign_write) == _comparison(unknown_write)
    assert _error_code(foreign_write) is ErrorCode.NOT_FOUND
    assert harness.surface.calls == []

    malformed = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(),
    )
    assert malformed.status_code == 422
    assert _error_code(malformed) is ErrorCode.INVALID_DOCUMENT
    assert harness.admission.calls == []


def test_write_body_bounds_and_media_type_are_typed_refusals(harness: _Harness) -> None:
    """Prove an oversize or wrongly declared write body never reaches the surface."""
    oversized = b"{" + b"a" * (MAX_NOTEBOOK_BODY_BYTES + 1) + b"}"
    response = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        content=oversized,
        headers=LEARNER.write_headers(),
    )
    assert response.status_code == 413
    assert _error_code(response) is ErrorCode.PAYLOAD_TOO_LARGE
    assert response.json()["result"]["details"]["limit"] == MAX_NOTEBOOK_BODY_BYTES
    assert harness.surface.calls == []

    wrong_type = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        content=b"anything",
        headers={
            "Content-Type": "text/plain",
            **LEARNER.headers(),
        },
    )
    assert wrong_type.status_code == 415
    assert _error_code(wrong_type) is ErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert harness.surface.calls == []

    oversized_preview = b"{" + b"a" * (MAX_NOTEBOOK_SOURCE_BODY_BYTES + 1) + b"}"
    preview = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        content=oversized_preview,
        headers=LEARNER.write_headers(),
    )
    assert preview.status_code == 413
    assert _error_code(preview) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.admission.calls == []

    oversized_pack = b"{" + b"a" * (MAX_NOTEBOOK_BODY_BYTES + 1) + b"}"
    pack = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        content=oversized_pack,
        headers=LEARNER.write_headers(),
    )
    assert pack.status_code == 413
    assert _error_code(pack) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.surface.calls == []

    oversized_url = b"{" + b"a" * (MAX_NOTEBOOK_SOURCE_BODY_BYTES + 1) + b"}"
    url = harness.client.post(
        _url_preview_path(LEARNER_JOURNEY),
        content=oversized_url,
        headers=LEARNER.write_headers(),
    )
    assert url.status_code == 413
    assert _error_code(url) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.admission.calls == []

    oversized_confirmation = b"{" + b"a" * (MAX_NOTEBOOK_BODY_BYTES + 1) + b"}"
    confirmation = harness.client.post(
        _confirm_path(LEARNER_JOURNEY),
        content=oversized_confirmation,
        headers={**LEARNER.write_headers(), IDEMPOTENCY_HEADER: CONFIRM_KEY},
    )
    assert confirmation.status_code == 413
    assert _error_code(confirmation) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.admission.calls == []

    oversized_pdf = b"x" * (MAX_NOTEBOOK_PDF_BODY_BYTES + 1)
    pdf = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY)
        + "?locator=upload%3Anote.pdf&title=Note&applicability=synthetic",
        content=oversized_pdf,
        headers={
            "Content-Type": "application/pdf",
            **LEARNER.headers(),
        },
    )
    assert pdf.status_code == 413
    assert _error_code(pdf) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.admission.calls == []


def test_pack_preparation_returns_coverage_and_research_provenance(harness: _Harness) -> None:
    """Prove the pack route publishes its closed status, coverage and source cards."""
    response = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(),
        headers=LEARNER.write_headers(),
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["operation"] == "prepare_source_pack"
    assert body["status"] == OperationStatus.COMPLETE.value
    result = body["result"]
    assert result["pack"]["status"] == LessonSourcePackStatus.READY.value
    assert result["pack"]["version"] == 1
    assert result["pack"]["selected_snapshot_ids"] == [SOURCE]
    assert result["activity_id"] == ACTIVITY
    assert result["reused"] is False
    assert result["researched"] is True
    assert result["sources"][0]["snapshot"]["id"] == SOURCE
    assert result["sources"][0]["snapshot"]["visibility"] == SourceVisibility.JOURNEY_PRIVATE.value
    assert result["sources"][0]["excerpt_available"] is True
    assert any(call[0] == "prepare_pack" for call in harness.surface.calls)
    prepared_scope = next(scope for name, scope in harness.surface.calls if name == "prepare_pack")
    assert prepared_scope == Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)

    forbidden = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json={**_pack_body(), FORBIDDEN_MEMBER: LEARNER_OWNER},
        headers=LEARNER.write_headers(),
    )
    assert forbidden.status_code == 422
    assert _error_code(forbidden) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.surface.calls) == 1


def test_the_pack_route_carries_the_research_again_request_to_the_surface(
    harness: _Harness,
) -> None:
    """Prove `research_again` is a typed request member the route hands to the notebook surface."""
    default = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(),
        headers=LEARNER.write_headers(),
    )
    assert default.status_code == 200
    assert harness.surface.pack_requests[0].research_again is False

    forced = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(research_again=True),
        headers=LEARNER.write_headers(),
    )
    assert forced.status_code == 200
    assert forced.json()["result"]["reused"] is False
    assert harness.surface.pack_requests[1].research_again is True

    mistyped = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(research_again="yes"),
        headers=LEARNER.write_headers(),
    )
    assert mistyped.status_code == 422
    assert _error_code(mistyped) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.surface.pack_requests) == 2


def test_notebook_read_lists_the_selected_source_without_text(harness: _Harness) -> None:
    """Prove the notebook read returns the versioned selection and no stored text."""
    response = harness.client.get(_notebook_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()["result"]
    assert result["version"] == 1
    assert result["notebook"]["plan_id"] == PLAN
    assert result["notebook"]["selected_snapshot_ids"] == [SOURCE]
    assert result["sources"][0]["snapshot"]["id"] == SOURCE
    assert result["sources"][0]["selected"] is True
    assert result["sources"][0]["excluded"] is False
    assert result["sources"][0]["snapshot"]["title"] == "Synthetic note"
    assert "text" not in result["sources"][0]

    stranger = harness.client.get(_notebook_path(STRANGER_JOURNEY), headers=STRANGER.headers())
    unknown = harness.client.get(_notebook_path(UNKNOWN_JOURNEY), headers=LEARNER.headers())
    assert _comparison(stranger) == _comparison(unknown)
    assert _error_code(stranger) is ErrorCode.NOT_FOUND


def test_selection_write_commits_one_revision_and_refuses_a_stale_version(
    harness: _Harness,
) -> None:
    """Prove the versioned selection commits and that a moved-on version is refused."""
    response = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        json=_selection_body(),
        headers=LEARNER.write_headers(),
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()["result"]
    assert result["version"] == 2
    assert result["revision"]["notebook_version"] == 2
    assert result["revision"]["previous_version"] == 1
    assert result["notebook"]["selected_snapshot_ids"] == [SOURCE]
    assert harness.surface.calls[-1][0] == "select_sources"

    contradictory = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        json=_selection_body(
            selected_snapshot_ids=[SOURCE],
            excluded_snapshot_ids=[SOURCE],
        ),
        headers=LEARNER.write_headers(),
    )
    assert contradictory.status_code == 422
    assert _error_code(contradictory) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.surface.calls) == 1

    harness.surface.stale_version = 7
    stale = harness.client.put(
        _selection_path(LEARNER_JOURNEY),
        json=_selection_body(expected_notebook_version=6),
        headers=LEARNER.write_headers(),
    )
    assert stale.status_code == 409
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    assert stale.json()["result"]["details"]["expected_version"] == 6
    assert stale.json()["result"]["details"]["actual_version"] == 7
    assert len(harness.surface.calls) == 2


def test_private_source_text_is_previewed_and_confirmed(harness: _Harness) -> None:
    """Prove a preview writes nothing and a confirmation commits exactly one bound preview."""
    preview = harness.client.post(
        _text_preview_path(LEARNER_JOURNEY),
        json=_text_preview_body(),
        headers=LEARNER.write_headers(),
    )
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "no-store"
    result = preview.json()["result"]
    assert result["preview_id"] == "preview:0190f3a0-9000-7000-8000-000000000301"
    assert result["text"] == PRIVATE_SOURCE_SENTINEL
    assert result["material"] == "text"
    assert len(result["content_hash"]) == 64
    assert harness.admission.calls[-1][0] == "preview_text"

    missing_key = harness.client.post(
        _confirm_path(LEARNER_JOURNEY),
        json={**result, "preview_id": result["preview_id"], "content_hash": result["content_hash"]},
        headers=LEARNER.write_headers(),
    )
    assert missing_key.status_code == 422
    assert _error_code(missing_key) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.admission.calls) == 1

    confirmation = {"preview_id": result["preview_id"], "content_hash": result["content_hash"]}
    committed = harness.client.post(
        _confirm_path(LEARNER_JOURNEY),
        json=confirmation,
        headers={**LEARNER.write_headers(), IDEMPOTENCY_HEADER: CONFIRM_KEY},
    )
    assert committed.status_code == 201
    assert committed.headers["cache-control"] == "no-store"
    receipt = committed.json()["result"]
    assert receipt["source_id"] == SOURCE
    assert receipt["visibility"] == SourceVisibility.JOURNEY_PRIVATE.value
    assert receipt["content_hash"] == result["content_hash"]
    assert receipt["index"]["current"] is True
    assert "text" not in receipt
    assert harness.admission.calls[-1][0] == "confirm"

    harness.admission.confirm_error = ConflictFailure(
        ErrorCode.IDEMPOTENCY_CONFLICT,
        "this preview was already confirmed under another replay key.",
        details={"operation": "admit_notebook_source"},
    )
    conflict = harness.client.post(
        _confirm_path(LEARNER_JOURNEY),
        json=confirmation,
        headers={**LEARNER.write_headers(), IDEMPOTENCY_HEADER: CONFIRM_KEY},
    )
    assert conflict.status_code == 409
    assert _error_code(conflict) is ErrorCode.IDEMPOTENCY_CONFLICT
    assert "operation" in conflict.json()["result"]["details"]


def test_private_source_pdf_and_url_refusals_are_the_ports_typed_errors(
    harness: _Harness,
) -> None:
    """Prove a refused PDF or URL is a typed port refusal and stores nothing."""
    harness.admission.pdf_fallback = PasteFallback(
        reason=PreviewRefusal.MALICIOUS,
        code=ErrorCode.POLICY_REJECTED,
        message="the document did not pass the synthetic scan.",
        retryable=False,
    )
    response = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY)
        + "?locator=upload%3Anote.pdf&title=Note&applicability=synthetic",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    assert response.status_code == 422
    assert _error_code(response) is ErrorCode.POLICY_REJECTED
    assert "request_id" not in response.json()["result"]["message"].lower()
    assert harness.admission.calls[-1][0] == "preview_pdf"

    harness.admission.url_fallback = PasteFallback(
        reason=AcquisitionRefusal.BLOCKED,
        code=ErrorCode.SOURCE_UNAVAILABLE,
        message="the synthetic source is recorded as unreadable.",
        retryable=False,
    )
    url = harness.client.post(
        _url_preview_path(LEARNER_JOURNEY),
        json=_url_preview_body(),
        headers=LEARNER.write_headers(),
    )
    assert url.status_code == 503
    assert _error_code(url) is ErrorCode.SOURCE_UNAVAILABLE
    assert harness.admission.calls[-1][0] == "preview_url"

    missing_metadata = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY) + "?locator=upload%3Anote.pdf",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    assert missing_metadata.status_code == 422
    assert _error_code(missing_metadata) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.admission.calls) == 2


def test_typed_surface_refusals_stay_in_the_shared_envelope(harness: _Harness) -> None:
    """Prove a surface refusal is rendered once by the central mapper with no route text."""
    harness.surface.prepare_error = ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        "the synthetic objective cannot be served by this pack.",
        details={"field": "objective_id"},
    )
    response = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(),
        headers=LEARNER.write_headers(),
    )
    assert response.status_code == 422
    body = response.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == ErrorCode.INVALID_DOCUMENT.value
    assert body["result"]["details"] == {"field": "objective_id"}
    assert "Traceback" not in response.text
    assert "synthetic-submitted-never-logged" not in response.text

    harness.surface.prepare_error = PdfPreviewError(
        PreviewRefusal.SCAN_UNAVAILABLE,
        "the synthetic scanner is unavailable; nothing was stored.",
    )
    response = harness.client.post(
        _prepare_path(LEARNER_JOURNEY),
        json=_pack_body(),
        headers=LEARNER.write_headers(),
    )
    assert response.status_code == 503
    assert _error_code(response) is ErrorCode.SOURCE_UNAVAILABLE


def test_no_private_content_reaches_a_log_record(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove neither preview text, a revision reason nor a submitted value reaches a log."""
    with caplog.at_level(logging.DEBUG):
        preview = harness.client.post(
            _text_preview_path(LEARNER_JOURNEY),
            json=_text_preview_body(text=PRIVATE_SOURCE_SENTINEL),
            headers=LEARNER.write_headers(),
        )
        assert preview.status_code == 200
        assert PRIVATE_SOURCE_SENTINEL in preview.text

        selection = harness.client.put(
            _selection_path(LEARNER_JOURNEY),
            json=_selection_body(reason=REASON_SENTINEL),
            headers=LEARNER.write_headers(),
        )
        assert selection.status_code == 200
        assert REASON_SENTINEL in selection.text

        malformed = harness.client.put(
            _selection_path(LEARNER_JOURNEY),
            content=SUBMITTED_MESSAGE.encode("utf-8"),
            headers=LEARNER.write_headers(),
        )
        assert malformed.status_code == 422

    rendered = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    for sentinel in (PRIVATE_SOURCE_SENTINEL, REASON_SENTINEL, SUBMITTED_MESSAGE):
        assert sentinel not in rendered


class _RecordingResearch:
    """Fixture research adapter double that records every request it is asked to answer."""

    def __init__(self, inner: PackResearch) -> None:
        """Wrap the committed adapter and start with an empty request log.

        Args:
            inner: Adapter every recorded request is answered by.
        """
        self._inner = inner
        self.calls: list[PackResearchRequest] = []

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Record the request and answer it with the wrapped adapter.

        Args:
            request: Public research request the composition built.

        Returns:
            The wrapped adapter's result.
        """
        self.calls.append(request)
        return self._inner.research(request)


def test_the_composition_seam_supplies_the_committed_fixture_adapter(
    migrated_db_path: Path,
) -> None:
    """Prove a caller can supply the corpus adapter and the composition exposes it."""
    adapter = build_fixture_research()
    settings = _settings(migrated_db_path)
    clock = SEEDED_AT

    def _new_run_id() -> RunId:
        """Return one fixed run identifier so composing reads no clock or UUID source."""
        return cast("RunId", "run:0190f3a0-9000-7000-8000-0000000002aa")

    engine = create_sqlite_engine(migrated_db_path)
    try:
        composed = compose_i2_i4(
            settings=settings,
            engine=engine,
            gateway=ScriptedGateway(),
            clock=lambda: clock,
            new_run_id=_new_run_id,
            fixture_research=adapter,
        )
        assert isinstance(adapter, PackResearch)
        assert adapter.provider == FIXTURE_RESEARCH_PROVIDER
        assert adapter.sources
        assert composed.services.fixture_research is adapter
        # The seam stays explicit: a composition given no adapter still holds none, so the route
        # wiring can decide exactly where its corpus comes from rather than inheriting a surprise.
        bare = compose_i2_i4(
            settings=settings,
            engine=engine,
            gateway=ScriptedGateway(),
            clock=lambda: clock,
            new_run_id=_new_run_id,
        )
        assert bare.services.fixture_research is None
    finally:
        engine.dispose()


def test_a_foreign_or_unknown_journey_never_reaches_fixture_research(
    migrated_db_path: Path,
) -> None:
    """Prove scope resolution refuses both journeys identically before research is asked."""
    adapter = _RecordingResearch(build_fixture_research())
    settings = _settings(migrated_db_path)
    engine = create_sqlite_engine(migrated_db_path)
    try:
        composed = compose_i2_i4(
            settings=settings,
            engine=engine,
            gateway=ScriptedGateway(),
            clock=lambda: SEEDED_AT,
            new_run_id=lambda: cast("RunId", "run:0190f3a0-9000-7000-8000-0000000002bb"),
            fixture_research=adapter,
        )
        payload = PrepareSourcePackPayload(
            replay_key="pack-fixture.0001",
            plan_id=PLAN,
            plan_version=1,
            activity_id=ACTIVITY,
        )
        scopes = (
            Scope(owner_id=STRANGER_OWNER, journey_id=STRANGER_JOURNEY),
            Scope(owner_id=LEARNER_OWNER, journey_id=UNKNOWN_JOURNEY),
        )
        refusals: list[tuple[ErrorCode, str, object]] = []
        for scope in scopes:
            with pytest.raises(NotFoundFailure) as refused:
                composed.composition.facade.execute(
                    PREPARE_SOURCE_PACK, scope, payload, OperationOptions()
                )
            refusals.append((refused.value.code, refused.value.message, refused.value.details))
        assert refusals[0] == refusals[1]
        assert refusals[0][0] is ErrorCode.NOT_FOUND
        assert adapter.calls == []
    finally:
        engine.dispose()


def test_building_the_fixture_adapter_refuses_a_broken_corpus(tmp_path: Path) -> None:
    """Prove a broken corpus fails while composing instead of answering from nothing."""
    with pytest.raises(CompositionError):
        build_fixture_research(root=tmp_path)


def test_pdf_preview_reads_the_metadata_the_contract_publishes(harness: _Harness) -> None:
    """Prove the four published query values reach the port, with the publisher when it is known."""
    query = (
        "locator=upload%3Anote.pdf"
        "&title=Synthetic+PDF"
        "&applicability=synthetic-web-front-end"
        "&publisher=Synthetic+Publisher"
    )
    response = harness.client.post(
        f"{_pdf_preview_path(LEARNER_JOURNEY)}?{query}",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["result"]["preview_id"].startswith("preview:")
    request = harness.admission.pdf_requests[-1]
    assert request.locator == "upload:note.pdf"
    assert request.title == "Synthetic PDF"
    assert request.applicability == "synthetic-web-front-end"
    assert request.publisher == "Synthetic Publisher"


def test_pdf_preview_accepts_a_source_that_names_no_publisher(harness: _Harness) -> None:
    """Prove the optional publisher the document publishes is genuinely optional at runtime."""
    response = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY)
        + "?locator=upload%3Anote.pdf&title=Synthetic+PDF&applicability=synthetic-web-front-end",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    assert response.status_code == 200
    assert harness.admission.pdf_requests[-1].publisher is None


def test_pdf_preview_refuses_metadata_outside_the_published_bounds(harness: _Harness) -> None:
    """Prove a missing required value and an over-long one are the same typed refusal."""
    missing = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY) + "?locator=upload%3Anote.pdf&applicability=synthetic",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    overlong = harness.client.post(
        _pdf_preview_path(LEARNER_JOURNEY)
        + f"?locator=upload%3Anote.pdf&applicability=synthetic&title={'x' * 201}",
        content=b"%PDF-1.7",
        headers={"Content-Type": "application/pdf", **LEARNER.headers()},
    )
    for refused in (missing, overlong):
        assert refused.status_code == 422
        assert _error_code(refused) is ErrorCode.INVALID_DOCUMENT
    assert _comparison(missing) == _comparison(overlong)
    # The metadata gate runs before the body is handed to the port, so the port was asked nothing.
    assert harness.admission.pdf_requests == []


def test_the_passage_read_returns_the_exact_stored_excerpt(harness: _Harness) -> None:
    """Prove a citation read answers the stored excerpt itself, with no second derivation."""
    response = harness.client.get(_passage_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()["result"]
    assert result["span_id"] == SPAN
    assert result["snapshot_id"] == SOURCE
    assert result["source_version"] == 1
    assert result["locator"] == PASSAGE_LOCATOR
    assert result["text"] == PASSAGE_TEXT
    assert result["content_hash"] == hashlib.sha256(PASSAGE_TEXT.encode("utf-8")).hexdigest()
    assert result["created_at"] == SEEDED_AT.isoformat().replace("+00:00", "Z")
    assert harness.surface.calls[-1][0] == "read_passage"


def test_another_journeys_passage_and_an_unknown_one_are_one_answer(harness: _Harness) -> None:
    """Prove a foreign passage, an absent span and a foreign journey are indistinguishable."""
    foreign_span = harness.client.get(
        _passage_path(LEARNER_JOURNEY, FOREIGN_SPAN), headers=LEARNER.headers()
    )
    unknown_span = harness.client.get(
        _passage_path(LEARNER_JOURNEY, UNKNOWN_SPAN), headers=LEARNER.headers()
    )
    foreign_journey = harness.client.get(
        _passage_path(STRANGER_JOURNEY, SPAN), headers=LEARNER.headers()
    )
    for refused in (foreign_span, unknown_span, foreign_journey):
        assert refused.status_code == 404
        assert _error_code(refused) is ErrorCode.NOT_FOUND
    assert foreign_span.content == unknown_span.content == foreign_journey.content
    assert _comparison(foreign_span) == _comparison(unknown_span)
    assert _comparison(foreign_span) == _comparison(foreign_journey)
    assert FOREIGN_PASSAGE_TEXT not in foreign_span.text
    assert str(harness.surface.foreign_passages[FOREIGN_SPAN].span_id) not in foreign_span.text


def test_the_passage_read_never_answers_without_a_session(harness: _Harness) -> None:
    """Prove the read is authenticated before it reaches the index."""
    refused = harness.client.get(_passage_path(LEARNER_JOURNEY))
    assert refused.status_code == 401
    assert _error_code(refused) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.calls == []
