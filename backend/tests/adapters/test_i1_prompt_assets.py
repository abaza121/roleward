"""Registration of the analyst prompt assets in the default exact-key scripted manifest.

`I1.15` registers the assets `I1.11` and `I1.12` committed — the `analyse-job` and
`analyse-candidate` prompts with their synthetic `backend-01` responses — in the one shared
`prompts/manifest.json`. This module is the gate for that registration:

* **Exact keys.** Both tasks resolve from the committed tree through the default manifest, by
  `(task, prompt_version, output_schema, call_index)`, with no test-local override, wildcard,
  default response or nearby version. A key that is not registered raises the adapter's explicit
  `MissingFixtureError`; nothing falls back to another entry.
* **Version binding.** The manifest metadata states the binding the entries carry: prompt version
  `v3`, the output schema identity, the analysis policy the analyst task pins, and the frozen
  `backend-01` fixture scenario. The shared entry shape is unchanged, so an entry carries only
  identifiers, a version, a relative response path and optional recorded usage.
* **Recoverable limitation.** An unsupported input — a job advert or CV that is not `backend-01` —
  keeps its saved source and ends as the typed, recorded `INVALID_MODEL_OUTPUT` failure rather than
  a fabricated answer. The scripted adapter reads call index 0 on a fresh `generate` call, so a
  semantic repair cannot yet be proven through this manifest; that known limitation is recorded
  here and in the manifest, no fabricated index-1 response is added, and the stub-gateway evidence
  from I1.08 stays the repair proof.

Every fixture is synthetic, the committed prompt and response files are read but never written, and
the suite's autouse network guard stays in force, so no provider is called.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Final, cast

import pytest

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.scripted import (
    PROMPTS_ROOT,
    ManifestEntry,
    MissingFixtureError,
    PromptManifest,
    ScriptedGateway,
    load_prompt_manifest,
)
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import GenerationLimits, ModelGatewayError
from roleward.engine.runtime import candidate_analysis, job_analysis
from roleward.engine.runtime.extraction import (
    ExtractionCommitRequest,
    ExtractionRun,
    ExtractionRunner,
)
from roleward.engine.runtime.input_text import CapturedSource, PrivateInputText

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Frozen scenario whose synthetic advert and CV every registered analyst response quotes.
SCENARIO: Final[str] = "backend-01"

#: Job analyst task slug and output schema name, taken from the contract that owns them.
JOB_TASK: Final[str] = job_analysis.TASK
JOB_SCHEMA: Final[str] = job_analysis.JobAnalystProposal.__name__

#: Candidate analyst task slug and output schema name, taken from the contract that owns them.
CANDIDATE_TASK: Final[str] = candidate_analysis.CANDIDATE_TASK
CANDIDATE_SCHEMA: Final[str] = candidate_analysis.CandidateAnalystProposal.__name__

#: Prompt version the manifest binds to both analyst entries: `v3` is the current binding, and the
#: `v1` and `v2` entries stay registered and readable beside it.
PROMPT_VERSION: Final[str] = "v3"

#: Reviewed catalog version the committed seed document and the stored catalog both carry. The
#: analyst attempts here prove manifest registration and resolution, so they pin the version without
#: attaching the gateway's membership rule.
CATALOG_VERSION: Final[int] = 1

#: The earlier analyst prompt version, kept registered so `v1` assets stay readable.
EARLIER_PROMPT_VERSION: Final[str] = "v1"

#: Response path the manifest registers for the job analyst, relative to the prompt tree.
JOB_RESPONSE: Final[str] = f"tasks/{JOB_TASK}/{PROMPT_VERSION}/response-backend-01.json"

#: Response path the manifest registers for the candidate analyst, relative to the prompt tree.
CANDIDATE_RESPONSE: Final[str] = f"tasks/{CANDIDATE_TASK}/{PROMPT_VERSION}/response-backend-01.json"

#: Snapshot identifier the committed job response quotes.
JOB_SNAPSHOT_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: Snapshot identifier the committed candidate response was written against.
CANDIDATE_SNAPSHOT_ID: Final[str] = "source:0190f3a0-4444-7000-8000-000000000001"

#: Snapshot identifier for an arbitrary advert that has no recorded response.
UNREGISTERED_JOB_SNAPSHOT_ID: Final[str] = "source:0190f3a0-5555-7000-8000-000000000001"

#: Snapshot identifier for an arbitrary CV that has no recorded response.
UNREGISTERED_CV_SNAPSHOT_ID: Final[str] = "source:0190f3a0-5555-7000-8000-000000000002"

#: An advert the fixture set never recorded a response for. It is synthetic and quotes nothing.
ARBITRARY_JOB_TEXT: Final[str] = (
    "We are hiring a data analyst for a synthetic team. The role reports to the head of data and "
    "covers dashboarding for internal stakeholders."
)

#: A CV the fixture set never recorded a response for. It is synthetic and quotes nothing.
ARBITRARY_CV_TEXT: Final[str] = (
    "Synthetic fixture - invented candidate. Not a real person or CV.\n"
    "\n"
    "Experience\n"
    "- Warehouse coordinator at a synthetic depot, 2021-2024.\n"
)

#: Owner and journey every attempt is scoped to; it is a runtime argument, never payload text.
SCOPE: Final[Scope] = Scope(
    owner_id="owner-synthetic",
    journey_id="journey:0190f3a0-3333-7000-8000-00000000000b",
)

#: Instant the injected clock starts from; one second per read keeps durations exact.
START: Final[datetime] = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

#: Per-call budget for a direct gateway call; the offline adapter never tokenises a fixture.
GATEWAY_LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=256, max_context_tokens=2048
)


def _entry(task: str, output_schema: str) -> ManifestEntry:
    """Return the one committed manifest entry for a task and its output schema.

    Args:
        task: Prompt task slug the entry resolves.
        output_schema: Output schema name the entry answers.

    Returns:
        The registered entry, loaded from the default manifest root.

    Raises:
        AssertionError: If the default manifest does not hold exactly one matching entry. A missing
            registration is a defect of this card, so the test fails loudly instead of raising a
            `KeyError` that would read like a broken test.
    """
    matches = [
        entry
        for entry in load_prompt_manifest().entries
        if entry.task == task
        and entry.output_schema == output_schema
        and entry.prompt_version == PROMPT_VERSION
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"expected one manifest entry for {task}/{PROMPT_VERSION}/{output_schema}, "
            f"found {len(matches)}"
        )
    return matches[0]


def _response_document(relative: str) -> dict[str, object]:
    """Read one registered response file as the JSON object a proposal model validates.

    Args:
        relative: Response path relative to the prompt tree, exactly as the manifest records it.

    Returns:
        The parsed object, read from the committed tree rather than from a test-local copy.

    Raises:
        AssertionError: If the registered file is not a JSON object, which no analyst response may
            be.
    """
    loaded: object = json.loads((PROMPTS_ROOT / relative).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise AssertionError(f"{relative} must hold a JSON object")
    return cast("dict[str, object]", loaded)


def _job_text() -> str:
    """Return the frozen scenario's job advert through the repository's scenario loader.

    Returns:
        The exact advert text the committed job response quotes.

    Raises:
        AssertionError: If the scenario carries no job text, because the fixture this registration
            depends on is then broken rather than absent by design.
    """
    text = load_scenario(SCENARIO).job_text
    assert text is not None, f"{SCENARIO} must carry a job text fixture"
    return text


def _candidate_text() -> str:
    """Return the frozen scenario's candidate text through the repository's scenario loader.

    Returns:
        The exact CV text the committed candidate response quotes.

    Raises:
        AssertionError: If the scenario carries no candidate text, because the fixture this
            registration depends on is then broken rather than absent by design.
    """
    text = load_scenario(SCENARIO).candidate_text
    assert text is not None, f"{SCENARIO} must carry a candidate text fixture"
    return text


def _captured_job(text: str | None = None, *, source_id: str = JOB_SNAPSHOT_ID) -> CapturedSource:
    """Capture a job advert as the immutable snapshot an attempt is pinned to.

    Args:
        text: Advert text to capture; `None` means the frozen `backend-01` job text.
        source_id: Application-issued `source:<uuid7>` identifier to bind.

    Returns:
        The captured source, normalised and hashed exactly as the store would keep it.
    """
    return CapturedSource.bind(
        source_id=source_id,
        version=1,
        private_input=PrivateInputText.capture(
            kind="job_text", raw=_job_text() if text is None else text
        ),
    )


def _captured_candidate(
    text: str | None = None, *, source_id: str = CANDIDATE_SNAPSHOT_ID
) -> CapturedSource:
    """Capture a CV as the immutable snapshot an attempt is pinned to.

    Args:
        text: CV text to capture; `None` means the frozen `backend-01` candidate text.
        source_id: Application-issued `source:<uuid7>` identifier to bind.

    Returns:
        The captured source, normalised and hashed exactly as the store would keep it.
    """
    return CapturedSource.bind(
        source_id=source_id,
        version=1,
        private_input=PrivateInputText.capture(
            kind="candidate_cv", raw=_candidate_text() if text is None else text
        ),
    )


class _SteppedClock:
    """Deterministic clock that advances one second per read, so a duration is exact.

    Attributes:
        _next: Instant the next read returns.
    """

    def __init__(self) -> None:
        """Start the clock at the fixture instant."""
        self._next: datetime = START

    def __call__(self) -> datetime:
        """Return the next instant and advance the clock one second.

        Returns:
            The fixture instant this read belongs to.
        """
        self._next += timedelta(seconds=1)
        return self._next


class _RunIds:
    """Deterministic `run:<uuid7>` source, so every recorded run identifier is reproducible.

    Attributes:
        _next: Sequence number of the next identifier.
    """

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self._next: int = 0

    def __call__(self) -> RunId:
        """Mint the next run identifier.

        Returns:
            A lowercase UUIDv7 carrying this fixture's sequence number in its last group.
        """
        self._next += 1
        return f"run:0190f3a0-2222-7000-8000-{self._next:012x}"


class _RecordingCommitter:
    """Commit-boundary double that records every prepared run and analysis.

    Attributes:
        requests: One `(scope, request)` pair per commit, in call order.
    """

    def __init__(self) -> None:
        """Start with no recorded commit."""
        self.requests: list[tuple[Scope, ExtractionCommitRequest]] = []

    def commit_extraction(self, scope: Scope, request: ExtractionCommitRequest) -> None:
        """Record one commit request without writing anything.

        Args:
            scope: Authorisation scope the commit was filtered on.
            request: Prepared run row and, on success, the validated proposal.
        """
        self.requests.append((scope, request))

    @property
    def runs(self) -> list[ExtractionRun]:
        """Return the recorded run rows in commit order.

        Returns:
            One run per commit request.
        """
        return [request.run for _, request in self.requests]

    @property
    def analyses(self) -> list[StrictModel | None]:
        """Return the analysis each commit stored, `None` for a failed attempt.

        Returns:
            One entry per commit request, in commit order.
        """
        return [request.analysis for _, request in self.requests]


def _runner(gateway: ScriptedGateway) -> tuple[ExtractionRunner, _RecordingCommitter]:
    """Build a runner over one gateway with deterministic provenance.

    Args:
        gateway: Model gateway the attempt generates through.

    Returns:
        The runner and the committer that records what it commits.
    """
    committer = _RecordingCommitter()
    runner = ExtractionRunner(
        gateway=gateway,
        committer=committer,
        new_run_id=_RunIds(),
        clock=_SteppedClock(),
    )
    return runner, committer


def test_the_default_manifest_registers_both_analyst_responses() -> None:
    """Both analyst tasks resolve from the committed tree at the exact key this card registers."""
    job = _entry(JOB_TASK, JOB_SCHEMA)
    candidate = _entry(CANDIDATE_TASK, CANDIDATE_SCHEMA)

    assert job.key == (JOB_TASK, PROMPT_VERSION, JOB_SCHEMA, 0)
    assert candidate.key == (CANDIDATE_TASK, PROMPT_VERSION, CANDIDATE_SCHEMA, 0)
    assert JOB_TASK == "analyse-job"
    assert CANDIDATE_TASK == "analyse-candidate"
    # The default root is the committed tree inside this checkout, so the resolution below needs no
    # test-local prompt tree or manifest copy.
    assert PROMPTS_ROOT.is_relative_to(BACKEND_ROOT)
    assert job.response_file == JOB_RESPONSE
    assert candidate.response_file == CANDIDATE_RESPONSE
    for entry, path in ((job, JOB_RESPONSE), (candidate, CANDIDATE_RESPONSE)):
        assert path == f"tasks/{entry.task}/{entry.prompt_version}/response-backend-01.json"
        assert (PROMPTS_ROOT / path).is_file(), path
        prompt_path = PROMPTS_ROOT / "tasks" / entry.task / entry.prompt_version / "prompt.md"
        assert prompt_path.is_file(), prompt_path
        # The response files hold model output only, so no usage was recorded and the gateway must
        # report it as unknown rather than as zero (T30).
        assert entry.usage is None


def test_the_earlier_analyst_entries_stay_registered_and_readable() -> None:
    """Both `v1` entries keep their assets beside the current binding, unchanged by this card."""
    earlier = [
        entry
        for entry in load_prompt_manifest().entries
        if entry.task in {JOB_TASK, CANDIDATE_TASK}
        and entry.prompt_version == EARLIER_PROMPT_VERSION
    ]

    assert {entry.key for entry in earlier} == {
        (JOB_TASK, EARLIER_PROMPT_VERSION, JOB_SCHEMA, 0),
        (CANDIDATE_TASK, EARLIER_PROMPT_VERSION, CANDIDATE_SCHEMA, 0),
    }
    for entry in earlier:
        response_path = PROMPTS_ROOT / entry.response_file
        prompt_path = PROMPTS_ROOT / "tasks" / entry.task / entry.prompt_version / "prompt.md"
        assert response_path.is_file(), response_path
        assert prompt_path.is_file(), prompt_path
        # The earlier responses are still the documents the earlier proposal model accepted: the
        # job response carries no skill field at all, and the candidate response carries the free
        # skill label the earlier contract asked for rather than a canonical identifier.
        document = json.dumps(_response_document(entry.response_file))
        assert "skill:" not in document
        if entry.task == JOB_TASK:
            assert "skill" not in document
            # The earlier job contract asked the model for the snapshot identifier in every span.
            # That asset is frozen, so it still says so; only the current response below quotes by
            # offsets and text alone.
            assert '"snapshot_id"' in document


def test_the_registered_job_response_names_no_snapshot() -> None:
    """The current job response quotes offsets and text only, so any identifier verifies."""
    document = _response_document(JOB_RESPONSE)
    requirements = cast("list[object]", document["requirements"])
    spans = [
        span
        for requirement in requirements
        for span in cast("list[object]", cast("dict[str, object]", requirement)["spans"])
    ]

    assert "snapshot_id" not in json.dumps(document)
    assert "source:" not in json.dumps(document)
    assert len(spans) == 3
    # The span object is closed to the three citable fields: the engine supplies the identity.
    assert all(
        set(cast("dict[str, object]", span)) == {"start", "end", "excerpt"} for span in spans
    )


def test_the_manifest_metadata_binds_the_prompt_schema_policy_and_scenario() -> None:
    """The shared metadata states the version binding the two analyst entries rely on."""
    description = load_prompt_manifest().description

    for required in (
        "Prompt version v3 is the current binding",
        "stay registered and readable",
        "backend-01",
        JOB_SCHEMA,
        CANDIDATE_SCHEMA,
        "analysis-policy-v1",
        JOB_RESPONSE,
        CANDIDATE_RESPONSE,
        "usage stays unknown",
        "never an in-place edit",
        "call index 1",
    ):
        assert required in description, required


def test_the_shared_manifest_shape_stays_closed() -> None:
    """Registration adds entries only, so an entry carries identifiers, a version and a path."""
    assert set(ManifestEntry.model_fields) == {
        "task",
        "prompt_version",
        "output_schema",
        "call_index",
        "response_file",
        "usage",
    }
    assert set(PromptManifest.model_fields) == {"manifest_version", "description", "entries"}

    manifest = load_prompt_manifest()
    keys = [entry.key for entry in manifest.entries]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)
    for entry in manifest.entries:
        # A response path is relative to the prompt tree; an absolute or escaping path is refused
        # when the entry is validated, and every committed entry lives under `tasks/`.
        assert PurePosixPath(entry.response_file).parts[0] == "tasks"


def test_the_default_gateway_resolves_the_registered_job_response() -> None:
    """The job task resolves by task, prompt version, schema and call index with no override."""
    gateway = ScriptedGateway(prompt_version=PROMPT_VERSION)

    result = gateway.generate(
        JOB_TASK, _job_text(), job_analysis.JobAnalystProposal, GATEWAY_LIMITS
    )

    assert result.prompt_version == PROMPT_VERSION
    assert result.model_version == SCRIPTED_CAPABILITIES.model
    assert result.repairs == 0
    assert result.usage == Usage(unknown=True)
    assert result.output == job_analysis.JobAnalystProposal.model_validate(
        _response_document(JOB_RESPONSE)
    )


def test_the_default_gateway_resolves_the_registered_candidate_response() -> None:
    """The candidate task resolves through the same default manifest and pinned version."""
    gateway = ScriptedGateway(prompt_version=PROMPT_VERSION)

    result = gateway.generate(
        CANDIDATE_TASK,
        _candidate_text(),
        candidate_analysis.CandidateAnalystProposal,
        GATEWAY_LIMITS,
    )

    assert result.prompt_version == PROMPT_VERSION
    assert result.model_version == SCRIPTED_CAPABILITIES.model
    assert result.repairs == 0
    assert result.usage == Usage(unknown=True)
    assert result.output == candidate_analysis.CandidateAnalystProposal.model_validate(
        _response_document(CANDIDATE_RESPONSE)
    )


def test_the_registered_job_response_commits_a_reviewable_analysis() -> None:
    """The committed job response reaches the runner through the default manifest and commits."""
    captured = _captured_job()
    runner, committer = _runner(ScriptedGateway(prompt_version=PROMPT_VERSION))

    analysis = job_analysis.analyse_job(
        runner,
        SCOPE,
        job=captured,
        catalog_version=CATALOG_VERSION,
        idempotency_key="synthetic-i1-15-job",
    )

    assert [requirement.text for requirement in analysis.requirements] == [
        "Design reliable HTTP APIs that other teams can depend on.",
        "C# experience required: our services are written in C# on .NET.",
        "Experience with distributed systems is desirable, not essential.",
        "Retried write requests should be handled idempotently.",
    ]
    assert analysis.prompt_version == PROMPT_VERSION
    assert analysis.output_schema_name == JOB_SCHEMA
    assert analysis.policy_version == job_analysis.POLICY_VERSION == "analysis-policy-v1"
    assert analysis.usage == Usage(unknown=True)
    assert [run.status for run in committer.runs] == ["complete"]
    assert committer.runs[0].prompt_version == PROMPT_VERSION
    assert isinstance(committer.analyses[0], job_analysis.JobAnalystProposal)
    # The analysis reads its capture and never rewrites it.
    assert captured.text.text == _job_text()


def test_the_registered_candidate_response_commits_a_reviewable_analysis() -> None:
    """The committed candidate response reaches the runner through the default manifest."""
    captured = _captured_candidate()
    runner, committer = _runner(ScriptedGateway(prompt_version=PROMPT_VERSION))

    analysis = candidate_analysis.analyse_candidate(
        runner,
        SCOPE,
        captured,
        catalog_version=CATALOG_VERSION,
        idempotency_key="synthetic-i1-15-candidate",
    )

    assert len(analysis.findings) == 9
    assert analysis.extraction.prompt_version == PROMPT_VERSION
    assert analysis.extraction.output_schema_name == CANDIDATE_SCHEMA
    assert analysis.extraction.policy_version == candidate_analysis.ANALYSIS_POLICY_VERSION
    assert analysis.extraction.usage == Usage(unknown=True)
    assert [run.status for run in committer.runs] == ["complete"]
    assert committer.runs[0].prompt_version == PROMPT_VERSION
    assert isinstance(committer.analyses[0], candidate_analysis.CandidateAnalystProposal)
    assert captured.text.text == _candidate_text()


@pytest.mark.parametrize(
    ("task", "output_schema", "prompt_version"),
    [
        ("analyse-cover-letter", job_analysis.JobAnalystProposal, PROMPT_VERSION),
        (JOB_TASK, candidate_analysis.CandidateAnalystProposal, PROMPT_VERSION),
        (CANDIDATE_TASK, job_analysis.JobAnalystProposal, PROMPT_VERSION),
        (JOB_TASK, job_analysis.JobAnalystProposal, "v4"),
        (CANDIDATE_TASK, candidate_analysis.CandidateAnalystProposal, "v5"),
    ],
)
def test_an_unregistered_key_raises_the_explicit_missing_fixture_error(
    task: str, output_schema: type[StrictModel], prompt_version: str
) -> None:
    """No wildcard, other schema or nearby prompt version answers a key that is not registered."""
    gateway = ScriptedGateway(prompt_version=prompt_version)

    with pytest.raises(MissingFixtureError) as caught:
        gateway.generate(task, _job_text(), output_schema, GATEWAY_LIMITS)

    message = str(caught.value)
    assert f"task={task!r}" in message
    assert f"prompt_version={prompt_version!r}" in message
    assert f"output_schema={output_schema.__name__!r}" in message
    assert "call_index=0" in message


def test_a_registered_entry_without_its_response_file_fails_explicitly(tmp_path: Path) -> None:
    """A manifest pointing at a missing response fails as a fixture defect, not as model text."""
    root = tmp_path / "prompts"
    shutil.copytree(PROMPTS_ROOT, root)
    (root / JOB_RESPONSE).unlink()

    gateway = ScriptedGateway(prompts_root=root, prompt_version=PROMPT_VERSION)
    with pytest.raises(MissingFixtureError) as caught:
        gateway.generate(JOB_TASK, _job_text(), job_analysis.JobAnalystProposal, GATEWAY_LIMITS)

    message = str(caught.value)
    assert "missing response file" in message
    assert Path(JOB_RESPONSE).name in message
    assert f"task={JOB_TASK!r}" in message


def test_the_repair_index_is_deliberately_unregistered_and_never_borrowed(
    tmp_path: Path,
) -> None:
    """Only call index 0 is registered, and an index is part of the key rather than a hint.

    The scripted adapter restarts call indexing at 0 on every fresh `generate` call, so a semantic
    repair cannot be proven through this manifest yet. That known limitation is recorded in the
    manifest description and here; the repair path stays proven by the I1.08 stub gateway, and no
    fabricated call index 1 response is registered.
    """
    registered_repairs = [
        entry.key
        for entry in load_prompt_manifest().entries
        if entry.task in {JOB_TASK, CANDIDATE_TASK} and entry.call_index != 0
    ]
    assert registered_repairs == []

    # A tree that registers only the repair index answers the first attempt with the explicit
    # missing-fixture error instead of lending the index-1 response to index 0.
    root = tmp_path / "prompts"
    version_directory = root / "tasks" / JOB_TASK / PROMPT_VERSION
    version_directory.mkdir(parents=True)
    shutil.copyfile(
        PROMPTS_ROOT / "tasks" / JOB_TASK / PROMPT_VERSION / "prompt.md",
        version_directory / "prompt.md",
    )
    shutil.copyfile(PROMPTS_ROOT / JOB_RESPONSE, version_directory / "response-repair.json")
    document: dict[str, object] = {
        "manifest_version": 1,
        "description": "Test-local manifest registering only the repair call index.",
        "entries": [
            {
                "task": JOB_TASK,
                "prompt_version": PROMPT_VERSION,
                "output_schema": JOB_SCHEMA,
                "call_index": 1,
                "response_file": f"tasks/{JOB_TASK}/{PROMPT_VERSION}/response-repair.json",
            }
        ],
    }
    (root / "manifest.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    gateway = ScriptedGateway(prompts_root=root, prompt_version=PROMPT_VERSION)
    with pytest.raises(MissingFixtureError) as caught:
        gateway.generate(JOB_TASK, _job_text(), job_analysis.JobAnalystProposal, GATEWAY_LIMITS)

    assert "call_index=0" in str(caught.value)


def test_an_unsupported_job_advert_fails_recoverably_and_keeps_the_source() -> None:
    """An advert with no recorded response is refused, and its saved text is never rewritten."""
    captured = _captured_job(ARBITRARY_JOB_TEXT, source_id=UNREGISTERED_JOB_SNAPSHOT_ID)
    saved_hash = captured.content_hash
    runner, committer = _runner(ScriptedGateway(prompt_version=PROMPT_VERSION))

    with pytest.raises(ModelGatewayError) as caught:
        job_analysis.analyse_job(
            runner,
            SCOPE,
            job=captured,
            catalog_version=CATALOG_VERSION,
            idempotency_key="synthetic-i1-15-unsupported-job",
        )

    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert caught.value.details["attempts"] == 2
    assert caught.value.details["failure_kind"] == "business_rule"
    # The failed attempt is recorded and no analysis is stored: nothing fabricated is returned.
    assert [run.status for run in committer.runs] == ["failed"]
    assert committer.runs[0].error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert committer.analyses == [None]
    assert captured.text.text == ARBITRARY_JOB_TEXT
    assert captured.content_hash == saved_hash
    assert ARBITRARY_JOB_TEXT not in str(caught.value)


def test_an_unsupported_cv_fails_recoverably_and_keeps_the_source() -> None:
    """A CV with no recorded response is refused, and its saved text is never rewritten."""
    captured = _captured_candidate(ARBITRARY_CV_TEXT, source_id=UNREGISTERED_CV_SNAPSHOT_ID)
    saved_hash = captured.content_hash
    runner, committer = _runner(ScriptedGateway(prompt_version=PROMPT_VERSION))

    with pytest.raises(ModelGatewayError) as caught:
        candidate_analysis.analyse_candidate(
            runner,
            SCOPE,
            captured,
            catalog_version=CATALOG_VERSION,
            idempotency_key="synthetic-i1-15-unsupported-candidate",
        )

    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert caught.value.details["attempts"] == 2
    assert caught.value.details["failure_kind"] == "business_rule"
    assert [run.status for run in committer.runs] == ["failed"]
    assert committer.runs[0].error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert committer.analyses == [None]
    assert captured.text.text == ARBITRARY_CV_TEXT
    assert captured.content_hash == saved_hash
    assert ARBITRARY_CV_TEXT not in str(caught.value)
