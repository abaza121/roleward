"""Dev-only fixture routes: the frozen scenario list and one scenario's typed inputs.

Plan section 8 makes both routes dev-only, and the gate is the application's, not the route's:
`create_app` includes this router only when `ROLEWARD_ENV=dev`, so outside `dev` the two paths do
not exist at all. A request to them reaches the framework's unknown-route handler and receives the
failure envelope with `NOT_FOUND` — the same body, status and headers as any other missing
resource — so a response never hints that a hidden route exists. Filtering inside the handler would
still leave the path in the routing table and in the OpenAPI document of every environment; not
registering it leaves no trace.

Two data rules keep this surface honest.

**The list is metadata only.** It carries each scenario's directory name, a digest of the file
identities its manifest froze, and the synthetic marker. Never fixture text, never a gold-label
value, never a filesystem path: the body of a metadata route is not a place a scenario's job advert
or a reviewer's annotation can leak into a screenshot, a log or a cache.

**The fetch reads through D1's loader.** `discover_scenarios` and `load_scenario` are the only way a
scenario is read: they validate the manifest shape, reject unsafe paths, prove the file set and
verify every hash before decoding a byte. This module does not re-open a fixture file, does not
build a scenario path and does not recompute a file hash, so a route can never serve bytes the
loader did not verify. A scenario the loader reports as drifted is a repository defect, not a
client error: the `FixtureError` propagates to the catch-all handler, which logs it and returns
`INTERNAL`, rather than being flattened into a plausible-looking 404.

**The success envelope shares the failure envelope's discriminant.** Each route answers with
`status` + `result` + `schema_version`, the member set F1's `FailureEnvelope` uses, so a browser
reads one discriminant — `complete` or `failed` — and then the typed `result`. The result member is
typed by the route's own envelope rather than by the engine's `OperationResult`, whose payload is an
open JSON object: a free-form payload would force the generated client to assert the shape it just
received, while a typed envelope lets `frontend/src/api/client.ts` return the generated type and
prove the envelope before unwrapping it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Path
from pydantic import Field, JsonValue, StringConstraints

from roleward.api.errors import FailureEnvelope
from roleward.dev.fixtures import (
    SHA256_PATTERN,
    ScenarioInputs,
    ScenarioManifest,
    discover_scenarios,
    load_scenario,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.journey import JourneyConstraints
from roleward.engine.runtime.errors import NotFoundFailure

#: Prefix every route in this module carries. The browser client builds the same path.
ROUTER_PREFIX: Final[str] = "/api/v1/dev"

#: Shape a scenario identifier must have before the loader is asked about it.
#:
#: It narrows only what can reach the loader: one path segment, lowercase, no separator and no
#: leading dot. The loader remains the authority on whether an identifier names a scenario, so this
#: rule can be relaxed here without weakening path safety. A value that does not match fails
#: request validation and becomes `INVALID_DOCUMENT` with a `field` detail, never a 500.
SCENARIO_ID_PATTERN: Final[str] = r"^[a-z0-9][a-z0-9._-]{0,63}$"

#: Text and shape of the identifier a client supplies in the fetch-one path.
type ScenarioIdPath = Annotated[str, Path(pattern=SCENARIO_ID_PATTERN)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=["dev"])


class DevScenarioSummary(StrictModel):
    """Metadata of one frozen scenario; carries no fixture content and no filesystem path.

    Attributes:
        scenario_id: Scenario directory name under `evaluations/scenarios`, which the manifest
            itself does not record.
        manifest_sha256: Lowercase hex SHA-256 over the canonical file identities of the validated
            manifest, so two builds of the same frozen set report the same value and a changed
            fixture changes it. It is derived, never read from the file system.
        synthetic: Always `True`; the loader rejects a manifest that does not declare the literal.
    """

    scenario_id: Annotated[str, StringConstraints(pattern=SCENARIO_ID_PATTERN)]
    manifest_sha256: Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
    synthetic: Literal[True] = True


class DevFixtureFile(StrictModel):
    """Identity of one verified fixture file, exactly as the scenario manifest froze it.

    Attributes:
        path: Canonical scenario-relative POSIX path the manifest keys the file by, for example
            `job.txt` or `sources/request-idempotency.md`.
        bytes: Exact stored length in bytes, not a character count.
        sha256: Lowercase hex SHA-256 of the stored bytes.
    """

    path: Annotated[str, StringConstraints(min_length=1)]
    bytes: int = Field(ge=0)
    sha256: Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]


class DevFixturesResult(StrictModel):
    """Payload of the fixture-list route.

    Attributes:
        scenarios: One metadata entry per scenario directory, sorted by identifier. The list is
            not a closed set in the document: a scenario added to the frozen tree appears here
            without a code change.
    """

    scenarios: tuple[DevScenarioSummary, ...]


class DevFixtureResult(StrictModel):
    """Payload of the fetch-one route: identity, verified file set and the loader's typed inputs.

    The payload mirrors what `ScenarioInputs` offers today and is extended deliberately when the
    loader gains an input; it is not a second manifest, so the file set is reported separately and
    a file with no typed slot is still named in `unknown_entries`.

    Attributes:
        scenario_id: Scenario directory name.
        manifest_sha256: Identity digest, identical to the value the list route reports.
        synthetic: Always `True`.
        files: Every verified fixture file of the scenario, sorted by path.
        job_text: `job.txt`, or `None`. Untrusted advert text: an instruction inside it stays data.
        candidate_text: `candidate.txt`, or `None`. Untrusted self-report text.
        constraints: `constraints.json` as the journey contract, or `None` when the file is absent
            or carries another representation.
        constraints_note: Why `constraints` is set or `None`, in one sentence.
        answers: Assessment answer text keyed by file name without its suffix.
        sources: Source passage text keyed by file name without its suffix.
        pack: Parsed `pack.json`, or `None`.
        review_corrections: Parsed `review-corrections.json`, or `None`.
        unknown_entries: Manifest entries the loader reports without a typed slot.
    """

    scenario_id: Annotated[str, StringConstraints(pattern=SCENARIO_ID_PATTERN)]
    manifest_sha256: Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
    synthetic: Literal[True] = True
    files: tuple[DevFixtureFile, ...]
    job_text: str | None
    candidate_text: str | None
    constraints: JourneyConstraints | None
    constraints_note: str
    answers: dict[str, str]
    sources: dict[str, str]
    pack: JsonValue | None
    review_corrections: JsonValue | None
    unknown_entries: tuple[str, ...]


class DevSuccessEnvelope(StrictModel):
    """Shared discriminant of a dev route's success document.

    Attributes:
        status: Always `complete`. A client reads one field to decide between this shape and the
            failure envelope, whose `status` is `failed`.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE


class DevFixturesEnvelope(DevSuccessEnvelope):
    """Success document of the fixture-list route.

    Attributes:
        result: The scenario metadata list.
    """

    result: DevFixturesResult


class DevFixtureEnvelope(DevSuccessEnvelope):
    """Success document of the fetch-one route.

    Attributes:
        result: One scenario's identity, file set and typed inputs.
    """

    result: DevFixtureResult


def manifest_identity_sha256(manifest: ScenarioManifest) -> str:
    """Return a stable digest over the file identities one validated manifest froze.

    Args:
        manifest: Manifest the loader already validated against `scenario.v1.json` and proved
            against the files on disk.

    Returns:
        Lowercase hex SHA-256 of the canonical JSON of `{"files": ..., "synthetic": ...}`: UTF-8,
        sorted keys, no insignificant whitespace. It hashes the recorded identities, never the file
        bytes, so it adds identity to an already-verified set instead of performing a second hash
        check the loader already owns.

    Notes:
        `notes` and `created_at` are excluded on purpose: a reviewer note is prose, and a reworded
        note must not look like changed fixture content to a client that pinned a digest.
    """
    identity = {
        "files": {
            path: {"bytes": entry.bytes, "sha256": entry.sha256}
            for path, entry in manifest.files.items()
        },
        "synthetic": manifest.synthetic,
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _summary(inputs: ScenarioInputs) -> DevScenarioSummary:
    """Reduce one loaded scenario to the metadata the list route may expose.

    Args:
        inputs: Typed inputs of a scenario the loader verified.

    Returns:
        Identity, manifest digest and synthetic marker; no text, annotation value or path.
    """
    return DevScenarioSummary(
        scenario_id=inputs.scenario_id,
        manifest_sha256=manifest_identity_sha256(inputs.manifest),
        synthetic=inputs.manifest.synthetic,
    )


def _files(inputs: ScenarioInputs) -> tuple[DevFixtureFile, ...]:
    """Report the verified file set of one scenario, sorted by path.

    Args:
        inputs: Typed inputs of a scenario the loader verified.

    Returns:
        One entry per manifest file. The set is read from the manifest rather than from a fixed
        list here, so a fixture file added to a reviewed manifest is reported without a code change.
    """
    return tuple(
        DevFixtureFile(path=path, bytes=entry.bytes, sha256=entry.sha256)
        for path, entry in sorted(inputs.manifest.files.items())
    )


def _typed_result(inputs: ScenarioInputs) -> DevFixtureResult:
    """Build the fetch-one payload from one loaded scenario.

    Args:
        inputs: Typed inputs of a scenario the loader verified.

    Returns:
        The scenario's identity, verified file set and typed inputs. Every content value comes
        from the loader's own fields, so the route cannot serve bytes that were not hashed.
    """
    return DevFixtureResult(
        scenario_id=inputs.scenario_id,
        manifest_sha256=manifest_identity_sha256(inputs.manifest),
        synthetic=inputs.manifest.synthetic,
        files=_files(inputs),
        job_text=inputs.job_text,
        candidate_text=inputs.candidate_text,
        constraints=inputs.constraints,
        constraints_note=inputs.constraints_note,
        answers=dict(inputs.answers),
        sources=dict(inputs.sources),
        pack=inputs.pack,
        review_corrections=inputs.review_corrections,
        unknown_entries=inputs.unknown_entries,
    )


@router.get(
    "/fixtures",
    response_model=DevFixturesEnvelope,
    operation_id="listDevFixtures",
    summary="List the frozen evaluation scenarios (dev only)",
    description=(
        "Scenario identities, manifest digests and the synthetic marker. Served only when "
        "ROLEWARD_ENV=dev; the route is absent otherwise."
    ),
)
def list_fixtures() -> DevFixturesEnvelope:
    """Report metadata for every frozen scenario under this checkout's evaluations root.

    Returns:
        The scenario metadata list in identifier order. Each scenario is loaded so its manifest is
        validated and its hashes are proved before any metadata is reported.

    Raises:
        FixtureError: If a scenario drifted from its manifest. That is a repository defect, so it
            reaches the catch-all handler and becomes a logged `INTERNAL` failure rather than a
            quietly shortened list.
    """
    return DevFixturesEnvelope(
        result=DevFixturesResult(
            scenarios=tuple(_summary(load_scenario(name)) for name in discover_scenarios())
        )
    )


@router.get(
    "/fixtures/{scenario_id}",
    response_model=DevFixtureEnvelope,
    operation_id="getDevFixture",
    summary="Read one frozen evaluation scenario (dev only)",
    description=(
        "Identity, verified file set and typed inputs of one scenario, read through the fixture "
        "loader. Served only when ROLEWARD_ENV=dev; the route is absent otherwise."
    ),
    responses={
        404: {
            "model": FailureEnvelope,
            "description": "No scenario with that identifier, in the standard failure envelope.",
        },
        # The route narrows its identifier with a pattern, so FastAPI would document its default
        # `HTTPValidationError` body. The application maps a rejected request to the failure
        # envelope instead (`INVALID_DOCUMENT` with a `field` detail), so the document says that and
        # the framework's `detail` schema is not published as if the API returned it.
        422: {
            "model": FailureEnvelope,
            "description": "The scenario identifier does not match the documented pattern.",
        },
    },
)
def get_fixture(scenario_id: ScenarioIdPath) -> DevFixtureEnvelope:
    """Read one frozen scenario through D1's loader and return its typed inputs.

    Args:
        scenario_id: Scenario directory name; already narrowed by `SCENARIO_ID_PATTERN`.

    Returns:
        The scenario's identity, verified file set and typed inputs.

    Raises:
        NotFoundFailure: If no scenario directory has that name. It is the same failure any other
            missing record produces, so the response cannot be used to tell a hidden scenario from
            an absent one.
        FixtureError: If the scenario drifted from its manifest; a repository defect, rendered as
            `INTERNAL` by the catch-all handler.
    """
    if scenario_id not in discover_scenarios():
        raise NotFoundFailure()
    return DevFixtureEnvelope(result=_typed_result(load_scenario(scenario_id)))
